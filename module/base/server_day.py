"""
The game day and the game week, whatever the clock of the computer says.

Every server of the game runs on one clock, UTC+8, JP included (module/config/server.py). The day starts at 04:00, the
week on Monday at 04:00. State that counts per day or per week is saved with these keys, never with the local date: on a
computer in another time zone the local date changes hours before or after the reset.
"""
from datetime import datetime, timedelta, timezone

SERVER_TZ = timezone(timedelta(hours=8))
RESET_HOUR = 4


def server_now(now=None):
    """
    Args:
        now (datetime | float): An aware datetime or a unix time, None for the present

    Returns:
        datetime: On the clock of the server

    Raises:
        ValueError: On a naive datetime, it does not say which clock it was read from
    """
    if now is None:
        return datetime.now(SERVER_TZ)
    if isinstance(now, (int, float)):
        return datetime.fromtimestamp(now, SERVER_TZ)
    if now.tzinfo is None:
        raise ValueError(f'A naive datetime has no server time: {now}')
    return now.astimezone(SERVER_TZ)


def server_date(now=None):
    """
    Returns:
        date: The game day
    """
    return (server_now(now) - timedelta(hours=RESET_HOUR)).date()


def server_day(now=None):
    """
    Returns:
        str: The game day, 'YYYY-MM-DD'
    """
    return server_date(now).isoformat()


def server_week(now=None):
    """
    Returns:
        str: Monday of the game week, 'YYYY-MM-DD'
    """
    day = server_date(now)
    return (day - timedelta(days=day.weekday())).isoformat()
