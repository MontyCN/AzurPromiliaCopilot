"""
Minimal, thread-safe Chrome DevTools Protocol (CDP) client built on stdlib socket + wsproto.
Requires zero third-party browser automation packages; wsproto is already pinned in requirements.txt.
"""
import base64
import json
import queue
import socket
import threading
import urllib.parse

from wsproto import ConnectionType, WSConnection
from wsproto.events import (
    AcceptConnection,
    BytesMessage,
    CloseConnection,
    Ping,
    RejectConnection,
    Request,
    TextMessage,
)

from alasio.logger import logger


class CDPError(RuntimeError):
    """Error returned by the Chromium DevTools Protocol."""

    def __init__(self, method: str, code: int | None, message: str):
        self.method = method
        self.code = code
        super().__init__(f'CDP {method} failed ({code}): {message}')


class CDPClosedError(ConnectionError):
    """Raised when a CDP call is interrupted because the WebSocket closed."""


class _PendingCall:
    __slots__ = ('event', 'result', 'error')

    def __init__(self):
        self.event = threading.Event()
        self.result = None
        self.error = None


class CDPClient:
    """
    Synchronous thread-safe CDP client with asynchronous event dispatch.

    - A reader thread decodes incoming WebSocket frames and resolves pending command futures.
    - Events (e.g. `Fetch.requestPaused`) are dispatched on a separate event worker thread so
      event handlers may freely invoke `cdp.call(...)` without deadlocking the reader loop.
    """

    def __init__(self, ws_url: str, connect_timeout: float = 10.0):
        self.ws_url = ws_url
        self._sock: socket.socket | None = None
        self._ws: WSConnection | None = None
        self._send_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._next_id = 0
        self._pending: dict[int, _PendingCall] = {}
        self._handlers: dict[str, list] = {}
        self._event_queue: queue.Queue = queue.Queue()
        self._closed = False
        self._reader_thread: threading.Thread | None = None
        self._event_thread: threading.Thread | None = None

        self._connect(connect_timeout)

    def _connect(self, timeout: float) -> None:
        parsed = urllib.parse.urlparse(self.ws_url)
        host = parsed.hostname or '127.0.0.1'
        if host.lower() == 'localhost':
            # Avoid Windows 2s IPv6 (::1) connect stall when Chromium only binds 127.0.0.1
            host = '127.0.0.1'
        port = parsed.port or (443 if parsed.scheme == 'wss' else 80)
        target = parsed.path or '/'
        if parsed.query:
            target = f'{target}?{parsed.query}'

        sock = socket.create_connection((host, port), timeout=timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        ws = WSConnection(ConnectionType.CLIENT)
        handshake = ws.send(Request(host=f'{host}:{port}', target=target))
        sock.sendall(handshake)

        accepted = False
        while not accepted:
            chunk = sock.recv(65536)
            if not chunk:
                sock.close()
                raise CDPClosedError(f'CDP handshake EOF on {self.ws_url}')
            ws.receive_data(chunk)
            for event in ws.events():
                if isinstance(event, AcceptConnection):
                    accepted = True
                elif isinstance(event, RejectConnection):
                    sock.close()
                    raise ConnectionError(f'CDP WebSocket rejected: HTTP {event.status_code}')

        # Short socket timeout so reader thread wakes periodically to observe close()
        sock.settimeout(0.5)
        self._sock = sock
        self._ws = ws

        self._reader_thread = threading.Thread(target=self._reader_loop, name='cdp-reader', daemon=True)
        self._event_thread = threading.Thread(target=self._event_loop, name='cdp-events', daemon=True)
        self._reader_thread.start()
        self._event_thread.start()

    @property
    def is_connected(self) -> bool:
        return not self._closed and self._sock is not None

    def on(self, method: str, handler) -> None:
        with self._state_lock:
            self._handlers.setdefault(method, []).append(handler)

    def off(self, method: str, handler=None) -> None:
        with self._state_lock:
            if handler is None:
                self._handlers.pop(method, None)
            elif method in self._handlers:
                self._handlers[method] = [h for h in self._handlers[method] if h is not handler]

    def _send_raw(self, event) -> None:
        with self._send_lock:
            if self._closed or self._sock is None or self._ws is None:
                raise CDPClosedError('CDP connection is closed')
            data = self._ws.send(event)
            if data:
                self._sock.sendall(data)

    def call(self, method: str, params: dict | None = None, timeout: float = 15.0) -> dict:
        if self._closed:
            raise CDPClosedError(f'CDP closed before {method}')

        pending = _PendingCall()
        with self._state_lock:
            self._next_id += 1
            cmd_id = self._next_id
            self._pending[cmd_id] = pending

        payload = {'id': cmd_id, 'method': method}
        if params:
            payload['params'] = params

        try:
            self._send_raw(TextMessage(data=json.dumps(payload)))
        except Exception as e:
            with self._state_lock:
                self._pending.pop(cmd_id, None)
            raise CDPClosedError(f'CDP send failed on {method}: {e}') from e

        if not pending.event.wait(timeout=timeout):
            with self._state_lock:
                self._pending.pop(cmd_id, None)
            raise TimeoutError(f'CDP {method} timed out after {timeout}s')

        if pending.error is not None:
            err = pending.error
            if isinstance(err, Exception):
                raise err
            raise CDPError(method, err.get('code'), err.get('message', str(err)))
        return pending.result if pending.result is not None else {}

    def post(self, method: str, params: dict) -> None:
        """
        Send a command nobody waits for. Its answer is thrown away, also when it is an error.
        """
        with self._state_lock:
            self._next_id += 1
            cmd_id = self._next_id
        try:
            self._send_raw(TextMessage(data=json.dumps({'id': cmd_id, 'method': method, 'params': params})))
        except Exception as e:
            raise CDPClosedError(f'CDP send failed on {method}: {e}') from e

    @staticmethod
    def _raise_js_exception(res: dict) -> None:
        if 'exceptionDetails' in res:
            details = res['exceptionDetails']
            desc = (
                details.get('exception', {}).get('description')
                or details.get('text')
                or str(details)
            )
            raise RuntimeError(f'JS exception: {desc}')

    def evaluate_blob(self, expression: str, timeout: float = 15.0):
        """
        Evaluate a JS expression that gives a Blob, for data too big for `evaluate`: the inspector takes its time to
        pass a string of megabytes, the bytes of a Blob come through the IO domain.

        Returns:
            bytes | Any: Content of the blob, or the value if it is something else
        """
        res = self.call('Runtime.evaluate', {'expression': expression, 'awaitPromise': True}, timeout=timeout)
        self._raise_js_exception(res)
        result = res.get('result', {})
        object_id = result.get('objectId')
        if object_id is None:
            return result.get('value')
        try:
            if result.get('className') != 'Blob':
                raise RuntimeError(f'No blob but {result.get("className")}')
            handle = 'blob:' + self.call('IO.resolveBlob', {'objectId': object_id}, timeout=timeout)['uuid']
            chunks = []
            try:
                while True:
                    res = self.call('IO.read', {'handle': handle, 'size': 1 << 24}, timeout=timeout)
                    data = res.get('data', '')
                    chunks.append(base64.b64decode(data) if res.get('base64Encoded') else data.encode())
                    if res.get('eof') or not data:
                        break
            finally:
                self.post('IO.close', {'handle': handle})
            return chunks[0] if len(chunks) == 1 else b''.join(chunks)
        finally:
            self.post('Runtime.releaseObject', {'objectId': object_id})

    def evaluate(self, expression: str, await_promise: bool = False, timeout: float = 15.0):
        """
        Evaluate a JS expression and return its JSON-serializable value (returnByValue=True).
        """
        res = self.call(
            'Runtime.evaluate',
            {
                'expression': expression,
                'returnByValue': True,
                'awaitPromise': await_promise,
            },
            timeout=timeout,
        )
        self._raise_js_exception(res)
        return res.get('result', {}).get('value')

    def _reader_loop(self) -> None:
        text_buf: list[str] = []
        try:
            while not self._closed:
                sock = self._sock
                if sock is None:
                    break
                try:
                    chunk = sock.recv(1 << 20)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break

                self._ws.receive_data(chunk)
                for event in self._ws.events():
                    if isinstance(event, TextMessage):
                        text_buf.append(event.data)
                        if event.message_finished:
                            raw = ''.join(text_buf)
                            text_buf.clear()
                            self._handle_message(raw)
                    elif isinstance(event, BytesMessage):
                        pass
                    elif isinstance(event, Ping):
                        try:
                            self._send_raw(event.response())
                        except Exception:
                            pass
                    elif isinstance(event, CloseConnection):
                        return
        except Exception as e:
            if not self._closed:
                logger.warning(f'CDP reader loop error: {type(e).__name__}: {e}')
        finally:
            self._mark_closed()

    def _handle_message(self, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return

        if 'id' in msg:
            cmd_id = msg['id']
            with self._state_lock:
                pending = self._pending.pop(cmd_id, None)
            if pending is not None:
                if 'error' in msg:
                    pending.error = msg['error']
                else:
                    pending.result = msg.get('result', {})
                pending.event.set()
            return

        method = msg.get('method')
        if method:
            self._event_queue.put((method, msg.get('params', {})))

    def _event_loop(self) -> None:
        while True:
            item = self._event_queue.get()
            if item is None:
                return
            method, params = item
            with self._state_lock:
                handlers = list(self._handlers.get(method, ()))
            for handler in handlers:
                try:
                    handler(params)
                except Exception as e:
                    logger.warning(f'CDP event handler error ({method}): {type(e).__name__}: {e}')

    def _mark_closed(self) -> None:
        with self._state_lock:
            if self._closed:
                return
            self._closed = True
            pending_list = list(self._pending.values())
            self._pending.clear()
        for pending in pending_list:
            pending.error = CDPClosedError('CDP connection closed')
            pending.event.set()
        self._event_queue.put(None)
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def close(self) -> None:
        if not self._closed and self._sock is not None and self._ws is not None:
            try:
                self._send_raw(CloseConnection(code=1000))
            except Exception:
                pass
        self._mark_closed()
