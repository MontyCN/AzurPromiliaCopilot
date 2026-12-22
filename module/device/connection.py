import base64
import re
import socket
import time
from functools import wraps

from alasio.adb.protocol.const import (
    AdbAuthKeyInvalid,
    AdbAuthKeyMissing,
    AdbAuthRejected,
    AdbConnectionClosed,
    AdbConnectionFailed,
    AdbConnectionTimeout,
    AdbMessageInvalid,
    AdbStreamClosed,
    AdbStreamTimeout,
)
from alasio.adb.protocol.tcp import AdbTCP
from alasio.device.base import DeviceBase
from alasio.ext.cache import cached_property
from alasio.logger import logger

from module.exception import EmulatorNotRunningError, NeedPlayerError, RequestHumanTakeover

RETRY_TRIES = 5
# Errors that a reconnect may fix
ADB_RETRY_ERRORS = (
    AdbConnectionClosed, AdbConnectionTimeout, AdbConnectionFailed,
    AdbStreamTimeout, AdbMessageInvalid, ConnectionError, socket.timeout, TimeoutError,
)
# Local adbd ports of the common emulators, in the order they are probed when Serial is "auto"
KNOWN_PORTS = (
    # MuMu Player 12, 16384 + 32 * n
    16384, 16416, 16448, 16480,
    # MuMu Player 6
    7555,
    # LDPlayer / BlueStacks / redroid, 5555 + 2 * n
    5555, 5557, 5559, 5561,
    # NoxPlayer
    62001, 62025, 62026,
    # MEmu
    21503, 21513,
)


def retry_sleep(trial):
    # First trial
    if trial == 0:
        return 0
    # Failed once, fast retry
    elif trial == 1:
        return 0
    # Failed twice
    elif trial == 2:
        return 1
    # Failed more
    else:
        return 3


def retry(func):
    @wraps(func)
    def retry_wrapper(self, *args, **kwargs):
        """
        Args:
            self (Connection):
        """
        for trial in range(RETRY_TRIES):
            try:
                if trial:
                    time.sleep(retry_sleep(trial))
                    self.adb_reconnect()
                return func(self, *args, **kwargs)
            except RequestHumanTakeover:
                raise
            except EmulatorNotRunningError:
                raise
            except ADB_RETRY_ERRORS as e:
                logger.warning(f'{func.__name__}() failed: {type(e).__name__}: {e}')
        logger.critical(f'Retry {func.__name__}() failed')
        raise EmulatorNotRunningError(f'Device {self.serial} is not responding')

    return retry_wrapper


def revise_serial(serial):
    """
    Tolerate the common typos of a serial

    Args:
        serial (str):

    Returns:
        str:
    """
    serial = str(serial).strip()
    serial = serial.replace('。', '.').replace('，', '.').replace(',', '.').replace('：', ':')
    serial = serial.replace(' ', '')
    # 127.0.0.1.16384 -> 127.0.0.1:16384
    res = re.fullmatch(r'(\d+\.\d+\.\d+\.\d+)\.(\d+)', serial)
    if res:
        serial = f'{res.group(1)}:{res.group(2)}'
    # 16384 -> 127.0.0.1:16384
    if serial.isdigit():
        serial = f'127.0.0.1:{serial}'
    # emulator-5554 -> 127.0.0.1:5555
    res = re.fullmatch(r'emulator-(\d+)', serial)
    if res:
        serial = f'127.0.0.1:{int(res.group(1)) + 1}'
    return serial


def port_open(host, port, timeout=0.3):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class Connection(DeviceBase):
    """
    A direct TCP connection to the adbd of the device, no adb server involved.
    So APC never fights with the adb of an emulator over the adb server.
    """
    # Package of the game, set by the device class
    package: str

    def __init__(self, config):
        super().__init__(config)
        self.serial = self.resolve_serial(self.config.Emulator_Serial)
        logger.attr('Serial', self.serial)
        self.adb_connect()

    """
    Serial
    """

    def resolve_serial(self, serial):
        """
        Args:
            serial (str): Serial in user config

        Returns:
            str: host:port
        """
        serial = revise_serial(serial)
        if serial and serial != 'auto':
            if not re.fullmatch(r'[^:\s]+:\d{1,5}', serial):
                raise NeedPlayerError(
                    'bad_serial', f'Serial "{serial}" is not supported, APC connects to the device over TCP, '
                                  f'please use "host:port", e.g. "127.0.0.1:16384"')
            return serial

        logger.info('Serial is "auto", searching local devices')
        candidates = []
        # Emulators installed on this computer, found by Alasio (Windows only)
        try:
            from alasio.device.search.search import EmulatorSearch
            for found_serial in EmulatorSearch().all_emulator_serials:
                found_serial = revise_serial(found_serial)
                if re.fullmatch(r'127\.0\.0\.1:\d{1,5}', found_serial):
                    candidates.append(int(found_serial.rpartition(':')[2]))
        except Exception as e:
            logger.warning(f'Emulator search failed: {type(e).__name__}: {e}')
        for port in KNOWN_PORTS:
            if port not in candidates:
                candidates.append(port)
        found = [port for port in candidates if port_open('127.0.0.1', port)]
        logger.attr('LocalDevices', found)
        if len(found) == 1:
            serial = f'127.0.0.1:{found[0]}'
            # Save, so a second emulator started later does not change the device of this config
            self.config.Emulator_Serial = serial
            return serial
        if not found:
            raise NeedPlayerError('no_device', 'No device found, please start your emulator and set Emulator.Serial')
        raise NeedPlayerError(
            'several_devices', f'Multiple devices found: {found}, please set Emulator.Serial to one of them')

    @cached_property
    def host_port(self):
        host, _, port = self.serial.rpartition(':')
        return host, int(port)

    """
    Connection
    """

    @cached_property
    def adb(self) -> AdbTCP:
        host, port = self.host_port
        return AdbTCP(host=host, port=port)

    def adb_connect(self):
        """
        Raises:
            EmulatorNotRunningError: If the device does not answer
            RequestHumanTakeover: If the device refused the adb key
        """
        for trial in range(3):
            try:
                self.adb.connect()
                return True
            except (AdbAuthRejected, AdbAuthKeyMissing, AdbAuthKeyInvalid) as e:
                logger.error(e)
                raise NeedPlayerError(
                    'adb_rejected', f'Device {self.serial} rejected the adb key, '
                                    f'please allow USB debugging of this computer on the device')
            except ADB_RETRY_ERRORS + (OSError,) as e:
                logger.warning(f'Failed to connect {self.serial}: {type(e).__name__}: {e}')
                time.sleep(1 + trial)
        raise EmulatorNotRunningError(f'Unable to connect to {self.serial}')

    def adb_disconnect(self):
        try:
            self.adb.disconnect()
        except Exception as e:
            logger.warning(f'Failed to disconnect {self.serial}: {type(e).__name__}: {e}')

    def adb_reconnect(self):
        logger.info(f'Reconnect {self.serial}')
        self.adb_disconnect()
        self.adb_connect()

    """
    Commands
    """

    @retry
    def adb_shell(self, cmd, timeout=20):
        """
        Run a command and get its output as text

        Args:
            cmd (str | list[str]):
            timeout (int | float):

        Returns:
            str: stdout of the command
        """
        if not isinstance(cmd, str):
            cmd = ' '.join(cmd)
        result = self.adb.shell(cmd, timeout=timeout)
        return result.stdout.decode('utf-8', errors='replace')

    @retry
    def adb_exec_out(self, cmd, timeout=20):
        """
        Run a command and get its raw output, the bytes are never touched by a pty

        Args:
            cmd (str):
            timeout (int | float):

        Returns:
            bytes:
        """
        try:
            with self.adb.open_stream(f'exec:{cmd}') as stream:
                return stream.recv_until_close(timeout=timeout)
        except AdbStreamClosed:
            # exec service is missing on very old devices
            with self.adb.open_stream(f'shell:{cmd}') as stream:
                return stream.recv_until_close(timeout=timeout)

    def adb_shell_stream(self, cmd):
        """
        Start a long-lived command, the caller owns the stream and must close it

        Args:
            cmd (str):

        Returns:
            AdbStreamTCP:
        """
        return self.adb.open_stream(f'shell:{cmd}')

    def adb_push(self, data, remote, mode='755'):
        """
        Write a small file onto the device.
        The files APC pushes are a few KB, they go through the shell in base64 chunks.

        Args:
            data (bytes):
            remote (str): Remote filepath
            mode (str):
        """
        logger.info(f'Push {len(data)} bytes to {remote}')
        self.adb_shell(f'rm -f {remote}')
        chunk = 45000
        for start in range(0, len(data), chunk):
            text = base64.b64encode(data[start:start + chunk]).decode()
            self.adb_shell(f'echo {text} | base64 -d >> {remote}')
        self.adb_shell(f'chmod {mode} {remote}')
        size = self.adb_shell(f'stat -c %s {remote}').strip()
        if size != str(len(data)):
            raise RequestHumanTakeover(f'Failed to push {remote}, expect {len(data)} bytes but got "{size}"')

    """
    Device info
    """

    @cached_property
    def sdk_ver(self):
        return self.adb.sdk_ver

    def get_orientation(self):
        """
        Rotation of the display, 0 for the natural orientation

        Returns:
            int: 0, 1, 2, 3
        """
        output = self.adb_shell('dumpsys display | grep -E "mCurrentOrientation|orientation="')
        for pattern in (r'mCurrentOrientation=(\d)', r'orientation=(\d)'):
            res = re.search(pattern, output)
            if res:
                self.orientation = int(res.group(1))
                return self.orientation
        logger.warning('Unable to get orientation, assume 0')
        self.orientation = 0
        return 0

    orientation = 0
