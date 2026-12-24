"""
Web Cloud Game (`https://azurpromilia.manjuu.com/cloudgame`) Device implementation.

Drives the official cloud game in a local Chromium/Edge browser over CDP with:
- `-clientPlatform=android -inputMode=touch -safeArea=0.000,0.000,1.000,1.000` injected into
  `index-*.js` before Manjuu's MD5 signer runs -> native Android touch UI at exact 1280x720.
- Welink Web SDK switched to `envType: 'mobile'` -> 10-finger `OP_MAPPING_DEV_TOUCH` multi-touch,
  fully compatible with APC's `TouchBuilder`, `Joystick`, `CombatController`, and `KiboCatch`.
- Zero ADB dependency: no emulator, no adb server, no MaaTouch push required.
- Persistent browser profile under `config/cloud_profile/<config_name>/` for long-lived login credentials.
"""
import base64
import collections
import json
import re
import threading
import time

import cv2
import numpy as np

from alasio.backend.worker.bridge import BackendBridge
from alasio.base.exception import TaskStop
from alasio.base.op.rng import random_rectangle_point
from alasio.base.timer import Timer
from alasio.device.base import DeviceBase
from alasio.ext.cache import cached_property
from alasio.logger import logger

from module.base.button import get_button
from module.device.browser import (
    ChromiumProcess,
    cloud_profile_dir,
    is_profile_in_use,
    resolve_browser_candidates,
    write_session_meta,
)
from module.device.cloud_cdp import CDPClient, CDPClosedError, CDPError
from module.device.cloud_frame import RawFrameError, frame_to_rgb, split_frame
from module.device.cloud_patch import (
    APC_RUNTIME_JS,
    CLOUDGAME_INDEX_JS_PATTERN,
    mask_uid,
    patch_cloudgame_js,
    resolve_cloudgame_url,
)
from module.device.control import TouchBuilder, drag_wait, ensure_int, ensure_time, insert_swipe, point2str
from module.device.device import StuckAndClickMixin
from module.device.screenshot import SCREEN_SIZE, limit_in
from module.exception import (
    NOTICE_LENGTH, BrowserInUseError, GameMaintenanceError, GameNotRunningError, NeedPlayerError, server_notice,
    session_terminated)

# HTTP response headers that must be stripped when fulfilling a modified Fetch response body
_STRIP_RESPONSE_HEADERS = frozenset({
    'content-encoding',
    'content-length',
    'transfer-encoding',
    'connection',
})

# Buttons clicked in the cloud game lobby to dismiss announcements or start the stream
_LOBBY_DISMISS_LABELS = ('立即领取', '知道了', '我知道了')
_LOBBY_START_LABELS = (
    '云试玩', '秒玩', '开始云游戏', '进入云游戏', '继续云游戏',
    '开始游戏', '启动游戏', '立即畅玩', '进入游戏',
)
_LOBBY_FORBIDDEN_WORDS = ('下载', '安装', '客户端', '预下载', '充值', '购买', '支付', '开通', '大会员', '礼包')
_NODE_CONFIRM_LABELS = ('确认', '确定', '进入游戏')
# WebRTC attaches a 2x2 placeholder track before the first real H.264/HEVC keyframe decodes;
# require at least 320x180 before treating the video stream as live.
MIN_CLOUD_VIDEO_SIZE = (320, 180)
# Seconds after which the last decoded frame is no longer taken for what the game shows. A stream that stands still
# is looked at through the <video> element then, as the page shows it
RAW_FRAME_AGE = 1.0
# A click on a picture older than this many seconds is told in the log: a picture is 0.1 s old when it is given, at
# most 1.1 s (live 12-24, 3,748 of them), the rest is what the task took to read it
CLICK_LATE = 2.0
# Answers of grabRaw() that pass by themselves. Any other one for RAW_FRAME_REFUSED seconds and RAW_FRAME_TRIES looks
# in a row and this browser is not asked again: a frame that is fetched and cannot be used costs more than the PNG
# alone. The seconds are for a page that is being replaced, it answers with errors
RAW_FRAME_PASSING = (
    'no bridge', 'no video', 'no track', 'another track', 'the track is muted', 'the track ended', 'no frame yet',
    'no new frame', 'the size changes')
RAW_FRAME_TRIES = 3
RAW_FRAME_REFUSED = 10.
# Seconds for node choice and connection once there is no queue, in a queue that stands still, and in a queue at all:
# leaving the page gives the place in the queue away, after a maintenance the queue may be longer than any patience
STREAM_WAIT = 180.
QUEUE_WAIT = 900.
QUEUE_LIMIT = 3 * 3600.
_QUEUE_TEXT = re.compile('排队中|正在排队|当前排队|预计等待|预计排队')


def is_queueing(st):
    """
    Args:
        st (dict): window.__apcBridge.status()

    Returns:
        bool: If the page waits for a free machine. Seen without a queue: queueStatus IDLE, then SUCCESS, and no
            queueMinutes. No queue was met yet, so any of its three signs counts.
    """
    if st.get('hasVideo') or st.get('connectionState') in ('connecting', 'connected'):
        return False
    minutes = st.get('queueMinutes')
    if isinstance(minutes, (int, float)) and minutes > 0:
        return True
    status = str(st.get('queueStatus') or '').upper()
    # Not 排队 alone: a lobby may advertise 免排队
    return 'QUEU' in status or 'WAIT' in status or bool(_QUEUE_TEXT.search(str(st.get('bodyText') or '')))


def _parse_touch_commands(commands: list[str]) -> list[tuple]:
    """
    Parse MaaTouch-format TouchBuilder commands into execution segments:
    either `('batch', [(kind, contact, x, y), ...])` or `('wait', ms)`.
    """
    segments: list[tuple] = []
    batch: list[tuple] = []

    def flush():
        if batch:
            segments.append(('batch', list(batch)))
            batch.clear()

    for raw in commands:
        line = raw.strip()
        if not line:
            continue
        parts = line.split()
        op = parts[0]
        if op == 'd' and len(parts) >= 4:
            batch.append(('d', int(parts[1]), int(parts[2]), int(parts[3])))
        elif op == 'm' and len(parts) >= 4:
            batch.append(('m', int(parts[1]), int(parts[2]), int(parts[3])))
        elif op == 'u' and len(parts) >= 2:
            batch.append(('u', int(parts[1])))
        elif op == 'c':
            flush()
        elif op == 'w' and len(parts) >= 2:
            flush()
            ms = int(parts[1])
            if ms > 0:
                segments.append(('wait', ms))
    flush()
    return segments


def queue_place(st):
    """
    Args:
        st (dict): window.__apcBridge.status()

    Returns:
        tuple: What the page says of the place in the queue, another one if the queue moved
    """
    return st.get('queueStatus'), st.get('queueMinutes'), tuple(re.findall(r'\d+', str(st.get('bodyText') or '')))


class CloudWebDevice(StuckAndClickMixin, DeviceBase):
    """
    Device driver for 《云·蓝色星原》 Web Cloud Game over CDP.
    Implements the full APC Device API (screenshot, TouchBuilder multi-touch, click/swipe/drag,
    text input / IME, key_back, app_start/stop/is_running, stuck & click guards, preview).
    """

    is_cloud_web = True
    package = 'cloud.manjuu.promilia'
    orientation = 0

    def __init__(self, config):
        super().__init__(config)
        self.detect_record = set()
        self.click_record = collections.deque(maxlen=30)
        self.stuck_timer = Timer(60, count=60).start()
        self.stuck_timer_long = Timer(300, count=300).start()
        self._browser_candidates = resolve_browser_candidates(getattr(config, 'CloudGame_BrowserPath', 'auto'))
        self._browser_path = self._browser_candidates[0]
        self._profile_dir = cloud_profile_dir(config.config_name)
        self.provider, self.target_url = resolve_cloudgame_url(
            getattr(config, 'CloudGame_Provider', 'official'),
            getattr(config, 'CloudGame_CustomUrl', ''),
        )
        if self.provider == 'custom':
            self.package = 'cloud.custom.promilia'
        else:
            self.package = 'cloud.manjuu.promilia'
        self._browser: ChromiumProcess | None = None
        self._cdp: CDPClient | None = None
        self._cdp_lock = threading.Lock()
        self._patch_status: dict[str, bool] = {}
        self._screen_size_checked = False
        self._screen_black_checked = False
        self._screenshot_interval = Timer(0.1)
        # What was logged about the frames of this browser, each once
        self._frame_notes: set[str] = set()
        # Runs while the raw frame is refused for a reason that does not pass by itself, and what came of it
        self._raw_refused = Timer(RAW_FRAME_REFUSED, count=RAW_FRAME_TRIES - 1)
        self._raw_over = False
        # time.time() when the page got the frame of the last capture, or when it was asked for its PNG
        self._frame_time = 0.
        # (image, time) of the last captures: a fight by hand captures in a thread, which is ahead of the screenshot
        self._frame_times = collections.deque(maxlen=4)
        self._image_time = 0.
        self._screenshot_mime = 'image/png'
        self._screenshot_quality = 1.0
        self.serial = f'cloud_web:{config.config_name or "apc"}'
        logger.attr('Platform', 'cloud_web')
        logger.attr('CloudProvider', f'{self.provider} ({self.target_url})')
        logger.attr('Browser', self._browser_path)
        logger.attr('ProfileDir', self._profile_dir)
        self.screenshot_interval_set()

    @property
    def browser_path(self) -> str:
        return self._browser_path

    @property
    def profile_dir(self) -> str:
        return self._profile_dir

    @cached_property
    def touch(self) -> TouchBuilder:
        return TouchBuilder(self)

    """
    Browser & CDP session management
    """

    def _ensure_browser(self) -> CDPClient:
        with self._cdp_lock:
            if (
                self._browser is not None
                and self._browser.is_alive()
                and self._cdp is not None
                and self._cdp.is_connected
            ):
                return self._cdp

            self._close_browser_locked()

            headless = bool(getattr(self.config, 'CloudGame_Headless', True))
            candidates = list(self._browser_candidates) or [self._browser_path]
            last_err: Exception | None = None
            browser: ChromiumProcess | None = None
            ws_url = ''
            for idx, bpath in enumerate(candidates):
                candidate = ChromiumProcess(
                    browser_path=bpath,
                    profile_dir=self._profile_dir,
                    headless=headless,
                    width=SCREEN_SIZE[0],
                    height=SCREEN_SIZE[1],
                )
                try:
                    ws_url = candidate.start(timeout=25.0)
                    browser = candidate
                    self._browser_path = bpath
                    break
                except BrowserInUseError:
                    # Another browser would meet the same profile
                    raise
                except Exception as e:
                    last_err = e
                    logger.warning(f'CloudWeb browser launch failed ({bpath}): {type(e).__name__}: {e}')
                    if idx + 1 < len(candidates):
                        logger.info(f'Retrying CloudWeb with fallback browser: {candidates[idx + 1]}')
            if browser is None:
                # No fault of a task: the scheduler tries the restart again later, see module/pause.py
                raise GameNotRunningError(f'Cloud game browser did not start: {last_err}') from last_err
            self._browser = browser
            self._frame_notes = set()
            self._raw_refused.clear()
            self._raw_over = False
            try:
                self._cdp = CDPClient(ws_url, connect_timeout=10.0)
                self._setup_cdp_locked(self._cdp)
            except Exception as e:
                self._close_browser_locked()
                raise GameNotRunningError(f'Cloud game browser does not answer: {type(e).__name__}: {e}') from e
            return self._cdp

    def browser_in_use(self) -> bool:
        """Whether another running APC still uses the browser of this config, see BrowserInUseError"""
        return is_profile_in_use(self._profile_dir)

    def _setup_cdp_locked(self, cdp: CDPClient) -> None:
        cdp.call('Page.enable')
        cdp.call('Runtime.enable')
        cdp.call(
            'Emulation.setDeviceMetricsOverride',
            {
                'width': SCREEN_SIZE[0],
                'height': SCREEN_SIZE[1],
                'deviceScaleFactor': 1,
                'mobile': False,
            },
        )
        cdp.call('Page.addScriptToEvaluateOnNewDocument', {'source': APC_RUNTIME_JS})
        cdp.on('Fetch.requestPaused', self._on_fetch_paused)
        cdp.call(
            'Fetch.enable',
            {
                'patterns': [
                    {
                        'urlPattern': CLOUDGAME_INDEX_JS_PATTERN,
                        'requestStage': 'Response',
                    }
                ]
            },
        )

    def _on_fetch_paused(self, params: dict) -> None:
        cdp = self._cdp
        req_id = params.get('requestId')
        if cdp is None or not req_id:
            return
        url = params.get('request', {}).get('url', '')
        status_code = params.get('responseStatusCode', 200)
        raw_headers = params.get('responseHeaders') or []
        try:
            body_res = cdp.call('Fetch.getResponseBody', {'requestId': req_id}, timeout=15.0)
            body_str = body_res.get('body', '')
            if body_res.get('base64Encoded'):
                body_str = base64.b64decode(body_str).decode('utf-8', errors='replace')
            patched, patch_status = patch_cloudgame_js(body_str)
            self._patch_status = patch_status
            logger.info(f'CloudWeb JS patched ({url.rsplit("/", 1)[-1]}): {patch_status}')
            if not (patch_status.get('cmdline') and patch_status.get('mobile')):
                logger.warning(f'CloudWeb JS patch incomplete: {patch_status}')
            headers = [
                h for h in raw_headers
                if str(h.get('name', '')).lower() not in _STRIP_RESPONSE_HEADERS
            ]
            headers.append({'name': 'content-type', 'value': 'application/javascript; charset=utf-8'})
            cdp.call(
                'Fetch.fulfillRequest',
                {
                    'requestId': req_id,
                    'responseCode': status_code,
                    'responseHeaders': headers,
                    'body': base64.b64encode(patched.encode('utf-8')).decode('ascii'),
                },
                timeout=15.0,
            )
        except Exception as e:
            logger.warning(f'CloudWeb Fetch patch failed on {url}: {type(e).__name__}: {e}')
            try:
                cdp.call('Fetch.continueResponse', {'requestId': req_id}, timeout=5.0)
            except Exception:
                try:
                    cdp.call('Fetch.continueRequest', {'requestId': req_id}, timeout=5.0)
                except Exception:
                    pass

    def _close_browser_locked(self) -> None:
        cdp = self._cdp
        browser = self._browser
        self._cdp = None
        self._browser = None
        closed_via_cdp = False
        if cdp is not None:
            try:
                if cdp.is_connected:
                    cdp.call('Browser.close', timeout=2.5)
                    closed_via_cdp = True
            except Exception:
                pass
            try:
                cdp.close()
            except Exception:
                pass
        if browser is not None:
            try:
                if closed_via_cdp and browser.proc is not None:
                    try:
                        browser.proc.wait(timeout=2.5)
                    except Exception:
                        pass
                browser.stop(graceful_cdp=not closed_via_cdp)
            except Exception:
                pass

    def _eval(self, expr: str, await_promise: bool = False, timeout: float = 15.0):
        cdp = self._cdp
        if cdp is None or not cdp.is_connected:
            raise GameNotRunningError('Cloud game browser is not connected')
        try:
            return cdp.evaluate(expr, await_promise=await_promise, timeout=timeout)
        except (CDPClosedError, TimeoutError, CDPError) as e:
            raise GameNotRunningError(f'Cloud game CDP call failed: {e}') from e

    def _ensure_bridge(self) -> None:
        self._eval(APC_RUNTIME_JS)

    def _apply_user_prefs(self, uid: str = '') -> None:
        quality = str(getattr(self.config, 'CloudGame_Quality', 'raw') or 'raw')
        fps = str(getattr(self.config, 'CloudGame_Fps', '30') or '30')
        if quality not in ('raw', 'uhd', 'hd', 'sd'):
            quality = 'uhd'
        if fps not in ('30', '60'):
            fps = '30'
        pref = json.dumps({'quality': quality, 'fps': fps, 'networkOverlay': 'off'})
        keys = ['mj_cloud_user_pref_guest']
        if uid:
            keys.append(f'mj_cloud_user_pref_{uid}')
        js = ';'.join(
            f'localStorage.setItem({json.dumps(k)}, {json.dumps(pref)})'
            for k in keys
        )
        self._eval(js)

    def _check_provider_cookie_auth(self) -> tuple[bool, str]:
        """Inspect browser cookies via CDP (custom cloud game pages have no APC-readable token)."""
        cdp = self._cdp
        if cdp is None or not cdp.is_connected:
            return False, ''
        try:
            res = cdp.call('Network.getCookies', timeout=5.0)
            cookies = res.get('cookies') or []
        except Exception:
            return False, ''
        if self.provider == 'custom':
            return bool(cookies), 'custom_user'
        return False, ''

    def _sync_session_meta(self, st: dict | None) -> dict:
        if not isinstance(st, dict):
            return {'logged_in': False, 'provider': self.provider}
        has_token = bool(st.get('hasToken'))
        uid = str(st.get('uid') or '')
        if not has_token and self.provider == 'custom':
            cookie_ok, cookie_uid = self._check_provider_cookie_auth()
            if cookie_ok:
                has_token = True
                uid = uid or cookie_uid
        if (not has_token and not st.get('hasVideo')) or st.get('sessionTerminateCode') == 401:
            meta = {'logged_in': False, 'provider': self.provider, 'browser_path': self._browser_path}
            write_session_meta(self.config.config_name, meta)
            return meta

        card = st.get('unlimitedCard') or {}
        t_info = st.get('time') or {}
        rem_ms = card.get('unlimitedCardRemainingMillis') or card.get('remainingMillis') or 0
        try:
            unlimited_days = round(float(rem_ms) / 86400000.0, 1) if rem_ms else 0.0
        except (TypeError, ValueError):
            unlimited_days = 0.0
        meta = {
            'logged_in': True,
            'provider': self.provider,
            'uid_masked': mask_uid(uid) if uid else self.provider,
            'unlimited_card': bool(card.get('unlimitedCardEffective') or card.get('effective')),
            'unlimited_days': unlimited_days,
            'free_minutes': int(
                t_info.get('freeTime') or t_info.get('freeMinutesBalance') or t_info.get('freeMinutes') or 0
            ),
            'paid_minutes': int(
                t_info.get('paidTime') or t_info.get('paidMinutesBalance') or t_info.get('paidMinutes') or 0
            ),
            'browser_path': self._browser_path,
        }
        write_session_meta(self.config.config_name, meta)
        return meta

    def _click_dom_text(
        self,
        labels: tuple[str, ...],
        exact: bool = False,
        forbid: tuple[str, ...] = _LOBBY_FORBIDDEN_WORDS,
    ) -> str | None:
        js = f"""(() => {{
            const labels = {json.dumps(list(labels), ensure_ascii=False)};
            const exact = {json.dumps(exact)};
            const forbid = {json.dumps(list(forbid), ensure_ascii=False)};
            const nodes = Array.from(document.querySelectorAll('button, [role="button"], a, div, span'));
            for (const label of labels) {{
                for (const el of nodes) {{
                    const txt = (el.innerText || '').trim();
                    if (!txt) continue;
                    if (forbid.some(bad => txt.includes(bad))) continue;
                    const match = exact
                        ? txt === label
                        : (txt === label || (txt.length <= label.length + 8 && txt.includes(label)));
                    if (!match) continue;
                    const rect = el.getBoundingClientRect();
                    if (rect.width < 10 || rect.height < 10) continue;
                    const style = getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') continue;
                    el.click();
                    return label;
                }}
            }}
            return null;
        }})()"""
        return self._eval(js)

    """
    AppControl interface
    """

    def get_cloud_status(self) -> dict:
        if not self.app_process_alive() or self._cdp is None or not self._cdp.is_connected:
            return {'browser_running': False, 'hasVideo': False}
        try:
            self._ensure_bridge()
            st = self._eval('window.__apcBridge.status()')
            if isinstance(st, dict):
                st['browser_running'] = True
                return st
        except Exception:
            pass
        return {'browser_running': True, 'hasVideo': False}

    def app_process_alive(self) -> bool:
        return self._browser is not None and self._browser.is_alive()

    def app_current(self) -> str:
        return self.package if self.app_is_running() else ''

    def app_is_running(self) -> bool:
        if not self.app_process_alive() or self._cdp is None or not self._cdp.is_connected:
            return False
        try:
            st = self._eval('window.__apcBridge ? window.__apcBridge.status() : null', timeout=5.0)
        except Exception:
            return False
        if not isinstance(st, dict):
            return False
        if st.get('sessionTerminated') or st.get('fatalError'):
            return False
        vw, vh = int(st.get('videoWidth') or 0), int(st.get('videoHeight') or 0)
        return bool(st.get('hasVideo')) and vw >= MIN_CLOUD_VIDEO_SIZE[0] and vh >= MIN_CLOUD_VIDEO_SIZE[1]

    def _is_lobby_loaded(self, st) -> bool:
        """
        Args:
            st (dict): window.__apcBridge.status() after the wait for the lobby

        Returns:
            bool: False on the error page of the browser, or on a page without any text and video
        """
        if not isinstance(st, dict) or str(st.get('url') or '').startswith(('chrome-error:', 'about:')):
            return False
        return bool(st.get('hasToken') or st.get('hasVideo') or str(st.get('bodyText') or '').strip())

    def app_start(self) -> None:
        logger.hr('CloudWeb app start', level=2)
        cdp = self._ensure_browser()
        cdp.call(
            'Emulation.setDeviceMetricsOverride',
            {
                'width': SCREEN_SIZE[0],
                'height': SCREEN_SIZE[1],
                'deviceScaleFactor': 1,
                'mobile': False,
            },
        )

        # If already streaming cleanly at 1280x720, keep the active stream
        if self.app_is_running():
            logger.info('CloudWeb stream is already active')
            self.stuck_record_clear()
            self.click_record_clear()
            return

        logger.info(f'Navigating to {self.target_url} (provider={self.provider})')
        cdp.call('Page.navigate', {'url': self.target_url})

        # Wait for lobby to mount and verify persistent credentials
        deadline = time.monotonic() + 30.0
        st = None
        while time.monotonic() < deadline:
            time.sleep(0.6)
            try:
                self._ensure_bridge()
                st = self._eval('window.__apcBridge.status()')
            except Exception:
                continue
            if not isinstance(st, dict):
                continue
            body = st.get('bodyText', '')
            if st.get('sessionTerminateCode') == 401:
                self._sync_session_meta(st)
                raise NeedPlayerError('cloud_login', '云游戏登录凭证已过期，请在 APC 的「云游戏登录」中重新登录')
            if st.get('hasVideo') or any(lbl in body for lbl in _LOBBY_START_LABELS):
                break
            if (
                any(kw in body for kw in ('手机号登录', '验证码登录', '密码登录', '扫码登录', '请登录'))
                and not st.get('hasToken')
                and not self._check_provider_cookie_auth()[0]
            ):
                self._sync_session_meta(st)
                raise NeedPlayerError('cloud_login', '云游戏尚未登录，请在 APC 的「云游戏登录」中完成登录后再启动')

        if not self._is_lobby_loaded(st):
            # No network or a page that is being replaced: that says nothing about the login
            page = (st.get('url'), str(st.get('bodyText') or '')[:80]) if isinstance(st, dict) else None
            raise GameNotRunningError(f'CloudWeb lobby did not load: {page}')
        cookie_authed, _ = self._check_provider_cookie_auth()
        if not isinstance(st, dict) or (
            not st.get('hasToken') and not cookie_authed and not st.get('hasVideo')
        ):
            self._sync_session_meta(st)
            raise NeedPlayerError('cloud_login', '云游戏尚未登录或登录已过期，请在 APC 的「云游戏登录」中完成登录')

        # Persist user summary metadata and apply quality/fps preferences before launching stream
        meta = self._sync_session_meta(st)
        logger.attr('CloudUID', meta.get('uid_masked', ''))
        if meta.get('unlimited_card'):
            logger.attr('UnlimitedCard', f'{meta.get("unlimited_days", 0)}d')
        logger.attr('CloudMinutes', f'free={meta.get("free_minutes", 0)}, paid={meta.get("paid_minutes", 0)}')
        if self.provider == 'official':
            self._apply_user_prefs(st.get('uid', ''))

        # Dismiss any lobby notice/daily-checkin modal before starting
        for _ in range(3):
            clicked = self._click_dom_text(_LOBBY_DISMISS_LABELS, exact=True)
            if not clicked:
                break
            logger.info(f'CloudWeb lobby dismissed: {clicked}')
            time.sleep(0.6)

        # Click 开始游戏 / 云试玩 (skip if direct cloud stream URL already started streaming video)
        if not st.get('hasVideo'):
            started = self._click_dom_text(_LOBBY_START_LABELS, exact=False)
            if not started:
                body = st.get('bodyText') or ''
                if isinstance(server_notice(body[:NOTICE_LENGTH]), GameMaintenanceError):
                    raise GameMaintenanceError(f'CloudWeb lobby is closed: {body[:NOTICE_LENGTH]!r}')
                raise GameNotRunningError(f'CloudWeb lobby start button not found: {body[:NOTICE_LENGTH]!r}')
            logger.info(f'CloudWeb clicked launch button: {started}')

        # Wait through node selection / queue / WebRTC negotiation until <video> streams 1280x720
        queue_limit = time.monotonic() + QUEUE_LIMIT
        queue_deadline = time.monotonic() + QUEUE_WAIT
        place = None
        stream_deadline = time.monotonic() + STREAM_WAIT
        last_log = 0.0
        connected_since: float | None = None
        recovered_once = False
        while time.monotonic() < stream_deadline:
            time.sleep(1.0)
            if BackendBridge().scheduler_stopping.is_set():
                # A queue is long, the stop of the player does not wait for its end
                raise TaskStop('CloudWeb start given up, the scheduler is stopping')
            self._ensure_bridge()
            st = self._eval('window.__apcBridge.status()')
            if not isinstance(st, dict):
                continue
            if st.get('sessionTerminateCode') == 401:
                self._sync_session_meta(st)
                raise NeedPlayerError('cloud_login', '云游戏登录凭证已过期，请在 APC 的「云游戏登录」中重新登录')
            if st.get('sessionTerminated') or st.get('fatalError'):
                msg = st.get('sessionTerminateMsg') or st.get('fatalError') or 'session terminated'
                raise session_terminated('CloudWeb session terminated', msg)
            body = st.get('bodyText', '')
            if '选择节点' in body or '确认节点' in body:
                self._click_dom_text(_NODE_CONFIRM_LABELS, exact=True)
            vw, vh = int(st.get('videoWidth') or 0), int(st.get('videoHeight') or 0)
            if st.get('hasVideo') and vw >= MIN_CLOUD_VIDEO_SIZE[0] and vh >= MIN_CLOUD_VIDEO_SIZE[1]:
                logger.info(
                    f'CloudWeb stream live: {vw}x{vh} '
                    f'(rtc={st.get("rtcType")}, codec={st.get("codecType")}, '
                    f'tag={st.get("videoTag")}, session={st.get("sessionId")})'
                )
                self._eval('window.__apcBridge.ensureStyle()')
                self._sync_session_meta(st)
                self._screen_size_checked = False
                self._screen_black_checked = False
                self.stuck_record_clear()
                self.click_record_clear()
                return
            now = time.monotonic()
            if is_queueing(st):
                if queue_place(st) != place:
                    place = queue_place(st)
                    queue_deadline = min(now + QUEUE_WAIT, queue_limit)
                if now < queue_deadline:
                    # The time to connect starts when the queue is over
                    stream_deadline = now + STREAM_WAIT
            if st.get('connectionState') == 'connected':
                if connected_since is None:
                    connected_since = now
                stalled_s = now - connected_since
                if stalled_s >= 20.0 and not recovered_once:
                    recovered_once = True
                    rec = self._eval('window.__apcBridge.recoverStream()')
                    logger.warning(
                        f'CloudWeb connected {stalled_s:.0f}s with video={vw}x{vh} '
                        f'(rtc={st.get("rtcType")}, codec={st.get("codecType")}, tag={st.get("videoTag")}), '
                        f'recoverStream -> {rec}'
                    )
                elif stalled_s >= 55.0:
                    raise GameNotRunningError(
                        f'CloudWeb video stalled after {stalled_s:.0f}s connected '
                        f'(video={vw}x{vh}, tag={st.get("videoTag")}, rs={st.get("readyState")}, '
                        f'rtc={st.get("rtcType")}, codec={st.get("codecType")}, '
                        f'vReady={st.get("videoReady")}, vis={st.get("visibilityState")})'
                    )
            else:
                connected_since = None
            if now - last_log >= 10.0:
                last_log = now
                stats = st.get('streamStats') or {}
                logger.info(
                    f'CloudWeb waiting for stream: status={st.get("queueStatus")} '
                    f'queue_min={st.get("queueMinutes")} conn={st.get("connectionState")} '
                    f'video={vw}x{vh} tag={st.get("videoTag")} rs={st.get("readyState")} '
                    f'src={st.get("hasSrcObject")} paused={st.get("videoPaused")} '
                    f'rtc={st.get("rtcType")} codec={st.get("codecType")} '
                    f'vReady={st.get("videoReady")} fps={stats.get("decodeFps", 0)}/{stats.get("renderFps", 0)} '
                    f'vis={st.get("visibilityState")}'
                )

        raise GameNotRunningError('Timed out waiting for CloudWeb video stream')

    def app_stop(self) -> None:
        logger.info('CloudWeb app stop')
        if self._cdp is not None and self._cdp.is_connected:
            try:
                self._eval('window.__apcBridge && window.__apcBridge.releaseAll()', timeout=3.0)
            except Exception:
                pass
            try:
                res = self._eval(
                    """(async () => {
                        if (typeof window.__apcCleanExit === 'function') {
                            await window.__apcCleanExit();
                            return 'cleanExit';
                        }
                        if (window.__apcWlcg && typeof window.__apcWlcg.exitGame === 'function') {
                            window.__apcWlcg.exitGame();
                            return 'wlcgExit';
                        }
                        return 'none';
                    })()""",
                    await_promise=True,
                    timeout=8.0,
                )
                logger.info(f'CloudWeb exit hook: {res}')
                time.sleep(0.8)
            except Exception as e:
                logger.warning(f'CloudWeb clean exit note: {e}')
        with self._cdp_lock:
            self._close_browser_locked()
        self.stuck_record_clear()
        self.click_record_clear()

    def reconnect(self) -> None:
        """Reset any dead or stale browser session; RestartGame handles launching the cloud stream."""
        logger.info('CloudWeb reconnect')
        if self.app_process_alive():
            self.app_stop()

    def adb_reconnect(self) -> None:
        """Alias kept so tasks like RestartDevice work identically on ADB and CloudWeb."""
        self.reconnect()

    def on_idle(self) -> None:
        if self._cdp is not None and self._cdp.is_connected:
            try:
                self._eval('window.__apcBridge && window.__apcBridge.releaseAll()', timeout=3.0)
            except Exception:
                pass
        if getattr(self.config, 'CloudGame_IdleExit', True) and self.app_process_alive():
            logger.info('CloudWeb idle: closing cloud session to save cloud time')
            self.app_stop()
        super().on_idle()

    """
    Screenshot interface
    """

    @property
    def frame_time(self) -> float | None:
        return self._image_time or None

    def _frame_note(self, text: str, warn: bool = False) -> None:
        if text not in self._frame_notes:
            self._frame_notes.add(text)
            (logger.warning if warn else logger.info)(text)

    @staticmethod
    def _to_screen_size(image: np.ndarray) -> np.ndarray:
        """Normalize the 16:9 tiers of the stream (e.g. 854x480 / 1600x900 / 1920x1080) to 1280x720"""
        height, width = image.shape[:2]
        if (width, height) == SCREEN_SIZE or abs(width / height - SCREEN_SIZE[0] / SCREEN_SIZE[1]) >= 0.06:
            return image
        interpolation = cv2.INTER_AREA if width > SCREEN_SIZE[0] else cv2.INTER_LINEAR
        return cv2.resize(image, SCREEN_SIZE, interpolation=interpolation)

    def _raw_frame(self) -> np.ndarray | None:
        """
        The newest frame of the decoder, without the detour of a PNG. Sets `_frame_time`.

        Returns:
            np.ndarray | None: RGB image, None if the page has no such frame: the <video> element is looked at then
        """
        if self._raw_over:
            return None
        cdp = self._cdp
        before = time.time()
        try:
            data = cdp.evaluate_blob(
                f'window.__apcBridge ? window.__apcBridge.grabRaw({RAW_FRAME_AGE * 1000:.0f}) : "no bridge"',
                timeout=10.0,
            )
            if not isinstance(data, bytes):
                raise RawFrameError(data)
            after = time.time()
            meta, pixels = split_frame(data)
            image = self._to_screen_size(frame_to_rgb(meta, pixels))
        except (CDPClosedError, TimeoutError) as e:
            raise GameNotRunningError(f'Cloud game CDP call failed: {e}') from e
        except (RawFrameError, CDPError, RuntimeError) as e:
            # The first frame of a stream is late, that is no news
            self._frame_note(f'CloudWeb frame through PNG: {e}', warn=str(e) != 'no frame yet')
            if str(e) not in RAW_FRAME_PASSING:
                if self._raw_refused.start().reached():
                    self._raw_over = True
                    self._frame_note('CloudWeb frames only through PNG until the browser is started again', warn=True)
                    # Nobody reads the frames any more, the page need not copy them
                    self._eval('window.__apcBridge ? window.__apcBridge.endRaw() : null')
            return None
        self._raw_refused.clear()
        # The page runs on the clock of this computer, but nothing relies on it: the page looked between the two
        age = meta['age'] / 1000
        self._frame_time = limit_in(meta['at'] / 1000, before - age, after - age)
        self._frame_note(
            f'CloudWeb frames from the decoder: {meta["format"]} {meta["w"]}x{meta["h"]} {meta["matrix"]} '
            f'{"full" if meta["full"] else "limited"}')
        return image

    def screenshot_method(self) -> np.ndarray:
        image = self._capture()
        self._frame_times.append((image, self._frame_time))
        return image

    def _capture(self) -> np.ndarray:
        """
        Capture one 1280x720 RGB frame of the game video (zero web overlays): from the decoder, or as a PNG of
        `#WelinkGameVideo` where that is not possible.
        """
        if not self.app_process_alive() or self._cdp is None or not self._cdp.is_connected:
            raise GameNotRunningError('Cloud game is not running')

        image = self._raw_frame()
        if image is not None:
            return image

        for attempt in range(2):
            self._frame_time = time.time()
            mime_js = json.dumps(self._screenshot_mime)
            frame = self._eval(
                f'window.__apcBridge ? window.__apcBridge.grabFrame({mime_js}, {self._screenshot_quality}) : null',
                timeout=10.0,
            )
            if isinstance(frame, dict) and frame.get('b64'):
                raw = base64.b64decode(frame['b64'])
                img = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
                if img is None:
                    raise GameNotRunningError('Failed to decode CloudWeb video frame')
                cv2.cvtColor(img, cv2.COLOR_BGR2RGB, dst=img)
                h, w = img.shape[:2]
                if w >= MIN_CLOUD_VIDEO_SIZE[0] and h >= MIN_CLOUD_VIDEO_SIZE[1]:
                    return self._to_screen_size(img)
                logger.warning(f'CloudWeb ignoring pre-keyframe placeholder frame ({w}x{h}), waiting for keyframe...')

            # Check whether Welink is temporarily warming up keyframe, reconnecting, or terminated
            st = self._eval('window.__apcBridge ? window.__apcBridge.status() : null', timeout=5.0)
            if isinstance(st, dict):
                if st.get('sessionTerminateCode') == 401:
                    self._sync_session_meta(st)
                    raise NeedPlayerError('cloud_login', '云游戏登录凭证已过期或账号在别处登录，请重新登录')
                if st.get('sessionTerminated') or st.get('fatalError'):
                    msg = st.get('sessionTerminateMsg') or st.get('fatalError') or 'session terminated'
                    raise session_terminated('CloudWeb session terminated', msg)
                vw, vh = int(st.get('videoWidth') or 0), int(st.get('videoHeight') or 0)
                warming_up = (
                    st.get('isReconnecting')
                    or st.get('isPlaying')
                    or st.get('videoReady')
                    or (0 < vw < MIN_CLOUD_VIDEO_SIZE[0])
                    or (0 < vh < MIN_CLOUD_VIDEO_SIZE[1])
                )
                if warming_up and attempt == 0:
                    logger.warning(
                        f'CloudWeb stream warming up/reconnecting (video={vw}x{vh}, '
                        f'conn={st.get("connectionState")}), waiting up to 15s for real keyframe...'
                    )
                    wait_end = time.monotonic() + 15.0
                    while time.monotonic() < wait_end:
                        time.sleep(0.5)
                        st2 = self._eval('window.__apcBridge ? window.__apcBridge.status() : null', timeout=5.0)
                        if isinstance(st2, dict):
                            w2, h2 = int(st2.get('videoWidth') or 0), int(st2.get('videoHeight') or 0)
                            if st2.get('hasVideo') and w2 >= MIN_CLOUD_VIDEO_SIZE[0] and h2 >= MIN_CLOUD_VIDEO_SIZE[1]:
                                break
                    continue
            raise GameNotRunningError('CloudWeb video frame unavailable')

        raise GameNotRunningError('CloudWeb video stream did not recover')

    def screenshot(self) -> np.ndarray:
        self.stuck_record_check()
        self._screenshot_interval.wait()
        self._screenshot_interval.reset()

        for _ in range(2):
            image = self.screenshot_method()
            if self.check_screen_size(image) and self.check_screen_black(image):
                break

        self.image = image
        self._image_time = next((t for frame, t in list(self._frame_times) if frame is image), self._frame_time)
        self._on_new_screenshot()
        self.screenshot_deque_append(image)
        self.backend_send_preview()
        return self.image

    def screenshot_interval_set(self, interval=None):
        if interval is None:
            origin = self.config.Optimization_ScreenshotInterval
            interval = limit_in(origin, 0.1, 0.3)
            if interval != origin:
                logger.warning(f'Optimization.ScreenshotInterval {origin} is revised to {interval}')
                self.config.Optimization_ScreenshotInterval = interval
        elif interval == 'combat':
            origin = self.config.Optimization_CombatScreenshotInterval
            interval = limit_in(origin, 0.3, 1.0)
            if interval != origin:
                logger.warning(f'Optimization.CombatScreenshotInterval {origin} is revised to {interval}')
                self.config.Optimization_CombatScreenshotInterval = interval
        elif isinstance(interval, (int, float)):
            pass
        else:
            logger.warning(f'Unknown screenshot interval: {interval}')
            raise ValueError(f'Unknown screenshot interval: {interval}')

        if interval != self._screenshot_interval.limit:
            logger.info(f'Screenshot interval set to {interval}s')
            self._screenshot_interval.limit = interval

    def check_screen_size(self, image) -> bool:
        if self._screen_size_checked:
            return True
        height, width = image.shape[:2]
        logger.attr('Screen_size', f'{width}x{height}')
        if (width, height) == SCREEN_SIZE:
            self._screen_size_checked = True
            return True
        if width < MIN_CLOUD_VIDEO_SIZE[0] or height < MIN_CLOUD_VIDEO_SIZE[1]:
            logger.warning(f'CloudWeb transient placeholder frame ({width}x{height}), retrying screenshot')
            return False
        logger.critical(f'CloudWeb resolution mismatch: {width}x{height}, expected {SCREEN_SIZE[0]}x{SCREEN_SIZE[1]}')
        raise NeedPlayerError('resolution', f'CloudWeb resolution mismatch: {width}x{height}')

    def check_screen_black(self, image) -> bool:
        if self._screen_black_checked:
            return True
        color = cv2.mean(image)[:3]
        if sum(color) < 1:
            logger.warning('Received a pure black screenshot from CloudWeb')
            self._screen_black_checked = True
            return False
        self._screen_black_checked = True
        return True

    """
    Touch / Control / Input interface
    """

    def touch_send(self, builder: TouchBuilder) -> None:
        segments = _parse_touch_commands(builder.commands)
        builder.clear()
        if not segments:
            return
        for kind, payload in segments:
            if kind == 'batch':
                self._eval(f'window.__apcBridge.dispatchBatch({json.dumps(payload)})', timeout=5.0)
            elif kind == 'wait':
                time.sleep(payload / 1000.0)

    @staticmethod
    def _touch_mark(button, margin=3) -> dict:
        """
        Args:
            button (Button): Looked for where it matched last
            margin (int): px around that place
        """
        first = button.templates[0].button
        dx, dy = button.button[0] - first[0], button.button[1] - first[1]
        templates = []
        for t in button.templates:
            h, w = t.image_luma.shape[:2]
            templates.append({
                'x': int(t.area[0] + dx), 'y': int(t.area[1] + dy), 'w': w, 'h': h,
                'luma': base64.b64encode(np.ascontiguousarray(t.image_luma).tobytes()).decode(),
            })
        return {'similarity': min(t.similarity for t in button.templates), 'margin': margin, 'templates': templates}

    def touch_down_on(self, x, y, button, off=None, contact=0) -> bool:
        """
        Put a finger down only if the page sees `button` in the video right then. Live 12-23, six touches: sent 95 to
        255 ms after the frame, 402 to 871 ms after the screenshot was begun; the way of the picture and of the touch
        through the stream comes on top. Less, not nothing: what changes in between is not seen. Only here, a touch
        over ADB or the native cloud client has no such look. A stream that stands still gets no touch.

        Args:
            x, y: Where
            button: Matched on the last screenshot, no touch without it in the video, at the same place
            off: The page takes the finger up by itself when this shows on two frames in a row
            contact (int):

        Returns:
            bool: If the finger is down
        """
        args = [int(contact), int(x), int(y), self._touch_mark(get_button(button)),
                self._touch_mark(get_button(off)) if off is not None else None]
        res = self._eval(f'window.__apcBridge.guardedDown({", ".join(json.dumps(a) for a in args)})',
                         await_promise=True, timeout=8.0) or {}
        gap = res.get('gap')
        logger.info(f'Touch on {button} in the video: {"down" if res.get("down") else "not sent"}, '
                    f'similarity {res.get("similarity") or 0:.2f}'
                    + (f', {gap:.0f} ms after the frame' if gap is not None else '')
                    + ('' if res.get('fresh') else ', no new frame'))
        return bool(res.get('down'))

    def maatouch_send(self, builder: TouchBuilder) -> None:
        """Compatibility alias for any code calling maatouch_send directly."""
        self.touch_send(builder)

    def maatouch_release(self) -> None:
        if self._cdp is not None and self._cdp.is_connected:
            try:
                self._eval('window.__apcBridge && window.__apcBridge.releaseAll()', timeout=3.0)
            except Exception:
                pass

    def recover_input_stream(self) -> str:
        """Attempt in-place Welink DataChannel/WebRTC reconnect when game stream stops responding to touch."""
        if self._cdp is None or not self._cdp.is_connected:
            return 'disconnected'
        try:
            self._eval('window.__apcBridge && window.__apcBridge.releaseAll()', timeout=3.0)
            res = self._eval('window.__apcBridge ? window.__apcBridge.recoverStream() : "no_bridge"', timeout=5.0)
            logger.info(f'CloudWeb recover_input_stream: {res}')
            return str(res)
        except Exception as e:
            logger.warning(f'CloudWeb recover_input_stream failed: {e}')
            return 'error'

    def click(self, button, control_check=True) -> None:
        button = get_button(button)
        if control_check:
            self.handle_control_check(button)
        x, y = random_rectangle_point(button.button)
        x, y = ensure_int(x, y)
        logger.info('Click %s @ %s' % (point2str(x, y), button))
        # The taps of multi_click() are not judged by the picture before them
        if control_check and self.frame_time and time.time() - self.frame_time > CLICK_LATE:
            logger.info(f'Late click: {button} was seen {time.time() - self.frame_time:.1f}s ago')
        builder = self.touch
        builder.down(x, y).commit().wait(50).up().commit()
        builder.send()

    def multi_click(self, button, n, interval=(0.1, 0.2)) -> None:
        button = get_button(button)
        self.handle_control_check(button)
        click_timer = Timer(0.1)
        for _ in range(n):
            remain = ensure_time(interval) - click_timer.current_time()
            if remain > 0:
                time.sleep(remain)
            click_timer.reset()
            self.click(button, control_check=False)

    def long_click(self, button, duration=(1, 1.2)) -> None:
        button = get_button(button)
        self.handle_control_check(button)
        x, y = random_rectangle_point(button.button)
        x, y = ensure_int(x, y)
        duration = ensure_time(duration)
        logger.info('Click %s @ %s %ss' % (point2str(x, y), button, duration))
        builder = self.touch
        builder.down(x, y).commit().wait(int(duration * 1000)).up().commit()
        builder.send()

    def swipe_timed(self, p1, p2, duration: float = 0.2) -> None:
        """Smooth linear drag over exact duration (replaces `adb shell input swipe` on CloudWeb)."""
        p1 = ensure_int(*p1)
        p2 = ensure_int(*p2)
        duration = max(float(duration), 0.05)
        steps = max(int(duration / 0.016), 4)
        step_ms = max(int(round(duration * 1000 / steps)), 8)
        builder = self.touch
        builder.down(*p1).commit().wait(step_ms)
        for i in range(1, steps + 1):
            nx = int(round(p1[0] + (p2[0] - p1[0]) * i / steps))
            ny = int(round(p1[1] + (p2[1] - p1[1]) * i / steps))
            builder.move(nx, ny).commit().wait(step_ms)
        builder.up().commit()
        builder.send()

    def swipe_adb(self, p1, p2, duration: float = 0.2) -> None:
        """Compatibility alias for callers expecting timed swipe."""
        self.swipe_timed(p1, p2, duration)

    def swipe(self, p1, p2, duration=(0.1, 0.2), name='SWIPE', distance_check=True) -> None:
        self.handle_control_check(name)
        p1, p2 = ensure_int(*p1), ensure_int(*p2)
        duration = ensure_time(duration)
        logger.info('Swipe %s -> %s, %s' % (point2str(*p1), point2str(*p2), duration))
        if distance_check and np.linalg.norm(np.subtract(p1, p2)) < 10:
            logger.info('Swipe distance < 10px, dropped')
            return
        points = insert_swipe(p0=p1, p3=p2)
        builder = self.touch
        builder.down(*points[0]).commit().wait(10)
        for point in points[1:]:
            builder.move(*point).commit().wait(10)
        builder.up().commit()
        builder.send()

    def swipe_vector(
        self,
        vector,
        box=(123, 159, 1175, 628),
        random_range=(0, 0, 0, 0),
        padding=15,
        duration=(0.1, 0.2),
        name='SWIPE',
        distance_check=True,
    ) -> None:
        vector = np.array(vector)
        vector += random_rectangle_point(random_range)
        box = np.array(box) + np.append(np.abs(vector) + padding, -np.abs(vector) - padding) / 2
        box = box.astype(int)
        if box[2] <= box[0]:
            box[0] = box[2] = (box[0] + box[2]) // 2
        if box[3] <= box[1]:
            box[1] = box[3] = (box[1] + box[3]) // 2
        center = np.array(random_rectangle_point(box))
        start_point = center - vector / 2
        end_point = start_point + vector
        self.swipe(start_point, end_point, duration=duration, name=name, distance_check=distance_check)

    def drag(self, p1, p2, point_random=(-10, -10, 10, 10), name='DRAG', slow=False) -> None:
        self.handle_control_check(name)
        p1, p2 = ensure_int(*p1), ensure_int(*p2)
        logger.info('Drag %s -> %s' % (point2str(*p1), point2str(*p2)))
        p1_r = np.array(p1) - random_rectangle_point(point_random)
        p2_r = np.array(p2) - random_rectangle_point(point_random)
        points = insert_swipe(p0=p1_r, p3=p2_r, speed=20)
        wait = drag_wait(points, slow=slow)
        builder = self.touch
        builder.down(*points[0]).commit().wait(wait)
        for point in points[1:]:
            builder.move(*point).commit().wait(wait)
        builder.move(*p2_r).commit().wait(140)
        builder.move(*p2_r).commit().wait(140)
        builder.up().commit()
        builder.send()

    def is_ime_shown(self) -> bool:
        try:
            return bool(self._eval('window.__apcBridge ? window.__apcBridge.imeOpen() : false', timeout=5.0))
        except Exception:
            return False

    def input_text(self, text, name='INPUT_TEXT', clear=True) -> None:
        self.handle_control_check(name)
        logger.info(f'Input text (CloudWeb): {text}')
        text_js = json.dumps(str(text))
        clear_js = json.dumps(bool(clear))
        ok = self._eval(
            f'window.__apcBridge ? window.__apcBridge.inputText({text_js}, {clear_js}) : false',
            await_promise=True,
            timeout=6.0,
        )
        if not ok:
            logger.warning('CloudWeb inputText bridge returned False')

    def key_back(self, name='KEY_BACK') -> None:
        self.handle_control_check(name)
        logger.info('Key BACK (CloudWeb ESC)')
        self._eval('window.__apcBridge && window.__apcBridge.keyBack()', timeout=5.0)
