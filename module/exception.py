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
    'GameBugError',
    'GameMaintenanceError',
    'GameNotRunningError',
    'GamePageUnknownError',
    'GameStuckError',
    'GameTooManyClickError',
    'NeedPlayerError',
    'RequestHumanTakeover',
    'ScriptError',
    'TaskStop',
    'session_terminated',
]
