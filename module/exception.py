from alasio.base.exception import (
    EmulatorNotRunningError,
    GameBugError,
    GameNotRunningError,
    GamePageUnknownError,
    GameStuckError,
    GameTooManyClickError,
    RequestHumanTakeover,
    ScriptError,
    TaskStop,
)


# What the scheduler acts on (restart, wait, stop). An `except Exception` round a side job that may fail, a report or
# a read, lets these through first: with the game gone or stuck there is nothing to go on with
SCHEDULER_ERRORS = (
    EmulatorNotRunningError,
    GameBugError,
    GameNotRunningError,
    GamePageUnknownError,
    GameStuckError,
    GameTooManyClickError,
    RequestHumanTakeover,
    TaskStop,
)


class GameMaintenanceError(GameNotRunningError):
    """
    The servers are down for maintenance: nothing is wrong here, the restart is tried again later
    """
    pass


class GameUpdateError(GameNotRunningError):
    """
    The client wants an update: a restart brings most of them, a new version of the app only the player can install
    """
    pass


class OtherDeviceError(GameNotRunningError):
    """
    The account logged in on another device: the player plays there, and a restart at once would throw them out
    """
    pass


class FieldCombatBlockedError(GameStuckError):
    """
    A fight in the open world that could not be left keeps the menu shut: only a restart of the game ends it
    """
    pass


class GuideWaitsError(GameStuckError):
    """
    A guide of the game asks for something only the player decides (a pull, a purchase, a craft) and takes no other
    touch. The text of the exception is what the guide says
    """
    pass


class BrowserInUseError(GameNotRunningError):
    """
    Another running APC plays in the cloud game browser of this config: it is not closed, the start is tried again later
    """
    pass


class NeedPlayerError(RequestHumanTakeover):
    """
    Only the player can go on from here. `key` names the case, module/explain.py says what happened and what to do
    """

    def __init__(self, key, detail=''):
        """
        Args:
            key (str): Key of module.explain.EXPLAIN
            detail (str): For the log, e.g. the size of the screen
        """
        super().__init__(detail or key)
        self.key = key


# In what the client says when it refuses the login (12-17: 《云·蓝色星原》目前正在维护更新中，星临者暂时将无法登录游戏)
MAINTENANCE_WORDS = ('维护', 'メンテナンス')
# What the game itself says in a dialog, words and errorCode tables. Whole phrases: an announcement of the next
# maintenance has 维护 in it too
MAINTENANCE_OVER = ('维护更新完成', 'メンテナンスが完了')
MAINTENANCE_NOW = (
    '服务器正在维护', '服务器维护中', '正在维护更新', '服务器尚未准备',
    'メンテナンス中です', 'サーバーの準備が完了していません')
UPDATE_WORDS = (
    '重启游戏完成更新', '请手动重启游戏',
    'アップデートを完了するには', '再起動し更新を完了', '手動でゲームを再起動')
DISCONNECT_WORDS = ('断开连接', '重新登录', '接続が切断', '再度ログイン')
# The reason of a lost connection, errorCode table: 该账号已在其它设备上登录, 重复登录; words table: 你被挤掉了 (the JP
# client says only 接続が切断されました there)
OTHER_DEVICE_WORDS = (
    '已在其它设备上登录', '已在其他设备上登录', '重复登录', '你被挤掉了',
    '他のデバイスでログイン', '重複ログイン')
# The game reports abnormal behaviour of the client: 客户端行为检测异常 断开连接, 客户端作弊 (errorCode table). No
# cut to recover from: APC stops and the player looks. Whole phrases, 您已断开连接 alone is a lost connection
CLIENT_CHECK_WORDS = (
    '客户端行为检测异常', '客户端作弊', '客户端加速',
    'クライアントの動作に異常が検出', 'クライアントの不正行為が検出', 'クライアントの加速が検出')
# The account is banned, with its UID, the time and the reason in the long text: no start changes that
BAN_WORDS = ('您的账号已被封禁', 'アカウントは利用停止されています')
BAN_TEXTS = ('已被封禁', '利用が停止されています')
# A dialog is one or two lines, an announcement is a page
NOTICE_LENGTH = 100


def _report_of_the_game(text):
    """
    Args:
        text (str): Without spaces

    Returns:
        NeedPlayerError: If the game reports the client or the account, None if not
    """
    if any(word in text for word in CLIENT_CHECK_WORDS) and len(text) <= NOTICE_LENGTH:
        return NeedPlayerError('client_check', text)
    if any(word in text for word in BAN_WORDS) or text.strip('。.') in BAN_TEXTS:
        return NeedPlayerError('account_banned')
    return None


def server_notice(text):
    """
    Args:
        text (str): Text of a dialog of the game

    Returns:
        GameNotRunningError | NeedPlayerError: To raise if the dialog says that the game can not go on:
            NeedPlayerError if the game reports the client or a ban, OtherDeviceError, GameMaintenanceError,
            GameUpdateError, or GameNotRunningError if the connection is gone; None for any other text
    """
    text = ''.join(str(text or '').split())
    report = _report_of_the_game(text)
    if report is not None:
        return report
    if not text or len(text) > NOTICE_LENGTH:
        return None
    if any(word in text for word in OTHER_DEVICE_WORDS):
        return OtherDeviceError(text)
    if any(word in text for word in MAINTENANCE_OVER):
        return GameNotRunningError(text)
    if any(word in text for word in MAINTENANCE_NOW):
        return GameMaintenanceError(text)
    if any(word in text for word in UPDATE_WORDS):
        return GameUpdateError(text)
    if any(word in text for word in DISCONNECT_WORDS):
        return GameNotRunningError(text)
    return None


def session_terminated(prefix, message):
    """
    Args:
        prefix (str): Which client
        message (str): What it says

    Returns:
        GameNotRunningError | NeedPlayerError: To raise, GameMaintenanceError if the message is about a maintenance,
            OtherDeviceError if the account logged in elsewhere, NeedPlayerError if the game reports the client
    """
    message = str(message or '')
    report = _report_of_the_game(''.join(message.split()))
    if report is not None:
        return report
    if any(word in message for word in OTHER_DEVICE_WORDS):
        cls = OtherDeviceError
    elif any(word in message for word in MAINTENANCE_WORDS):
        cls = GameMaintenanceError
    else:
        cls = GameNotRunningError
    return cls(f'{prefix}: {message}')


__all__ = [
    'SCHEDULER_ERRORS',
    'BrowserInUseError',
    'EmulatorNotRunningError',
    'FieldCombatBlockedError',
    'GameBugError',
    'GameMaintenanceError',
    'GameNotRunningError',
    'GamePageUnknownError',
    'GameStuckError',
    'GameTooManyClickError',
    'GameUpdateError',
    'GuideWaitsError',
    'NeedPlayerError',
    'OtherDeviceError',
    'RequestHumanTakeover',
    'ScriptError',
    'TaskStop',
    'server_notice',
    'session_terminated',
]
