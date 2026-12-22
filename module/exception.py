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


class GameMaintenanceError(GameNotRunningError):
    """
    The servers are down for maintenance: nothing is wrong here, the restart is tried again later
    """
    pass


class FieldCombatBlockedError(GameStuckError):
    """
    A fight in the open world that could not be left keeps the menu shut: only a restart of the game ends it
    """
    pass


class BrowserInUseError(GameNotRunningError):
    """
    Another running APC plays in the cloud game browser of this config: it is not closed, the start is tried again later
    """
    pass


# In what the client says when it refuses the login (12-17: 《云·蓝色星原》目前正在维护更新中，星临者暂时将无法登录游戏)
MAINTENANCE_WORDS = ('维护', 'メンテナンス')


def session_terminated(prefix, message):
    """
    Args:
        prefix (str): Which client
        message (str): What it says

    Returns:
        GameNotRunningError: To raise, GameMaintenanceError if the message is about a maintenance
    """
    message = str(message or '')
    cls = GameMaintenanceError if any(word in message for word in MAINTENANCE_WORDS) else GameNotRunningError
    return cls(f'{prefix}: {message}')


__all__ = [
    'BrowserInUseError',
    'EmulatorNotRunningError',
    'FieldCombatBlockedError',
    'GameBugError',
    'GameMaintenanceError',
    'GameNotRunningError',
    'GamePageUnknownError',
    'GameStuckError',
    'GameTooManyClickError',
    'RequestHumanTakeover',
    'ScriptError',
    'TaskStop',
    'session_terminated',
]
