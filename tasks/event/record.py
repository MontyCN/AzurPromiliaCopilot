"""
What APC knows about the limited-time events of an account, config/<config>.events.json through ConfigFile:

    {"version": 1, "events": {"10001": {"end": 1799092740, "seen": 1797900000, "delivered": [101, 102]}}}

`end` is read off the countdown of the event page, `seen` is when. The page decides what is done, `delivered` only tells
the other tasks which items they may use again. Events with stages (tasks/event/stage.py) also keep the last visit:
{"day": "2026-12-22", "bonus": 0, "tab": true}, the bonus claims left on that game day and if the event was there. Its
shop (tasks/event/shop.py): {"shop_seen": "2026-12-22", "shop_plan": [[1001515, 10]]}, the first visit and its list,
"shop_locked": [1001513], locked goods the points are kept for, "shop_told": [1001513], those the player was told of.
"""
from datetime import datetime, timedelta, timezone

from alasio.base.timer import getnow

from module.base.lang import game_lang
from module.config.config_file import ConfigFile
from tasks.event.keywords import EventDelivery

# (start, end) of events as announced, UTC+8, by client: used until the page gives the real end
ANNOUNCED = {
    # Read off its page on 2026-12-22
    10001: {'cn': (None, '2027-01-05 03:59'), 'jp': (None, '2027-01-05 03:59')},
    # JP: 12-24 05:00 to 01-05 04:59 JST. The CN start is not announced, taken as the same moment
    30001: {'cn': ('2026-12-24 04:00', '2027-01-05 03:59'), 'jp': ('2026-12-24 04:00', '2027-01-05 03:59')},
}
SERVER_TZ = timezone(timedelta(hours=8))
# Items of an event are kept this long before it starts
KEEP_BEFORE = timedelta(days=7)


def server_time(text):
    return datetime.strptime(text, '%Y-%m-%d %H:%M').replace(tzinfo=SERVER_TZ)


def event_file(config):
    return ConfigFile(config, 'events')


def event_records(config):
    """
    Returns:
        dict[str, dict]: Event id to its record, {} without a file
    """
    file = event_file(config)
    if config.is_template_config or not file.exists():
        return {}
    return file.load().get('events', {})


def event_record_set(config, event, **values):
    """
    Args:
        config (Config):
        event (int): Event id
        **values: Fields of its record to replace
    """
    if config.is_template_config:
        return
    records = event_records(config)
    records.setdefault(str(event), {}).update(values)
    event_file(config).save({'events': records})


def event_window(config, event, lang=None):
    """
    Args:
        config (Config):
        event (int): Event id
        lang (str): Client, default the connected one

    Returns:
        tuple[datetime | None, datetime | None]: Start and end, None where not known
    """
    start, end = ANNOUNCED.get(event, {}).get(lang or game_lang(), (None, None))
    start, end = start and server_time(start), end and server_time(end)
    seen = event_records(config).get(str(event), {}).get('end')
    if seen:
        end = datetime.fromtimestamp(seen, tz=SERVER_TZ)
    return start, end


def event_keep(config, now=None):
    """
    Items the running or coming events ask for, other tasks leave them in the bag.

    Args:
        config (Config):
        now (datetime): Default now

    Returns:
        dict[tuple[str, int], int]: (table, id) -> amount, any quality. {} when nothing is to be kept
    """
    now = now or getnow()
    records = event_records(config)
    keep = {}
    for delivery in EventDelivery.instances.values():
        start, end = event_window(config, delivery.event)
        # Without an end nobody has seen or announced it: nothing is kept for good
        if end is None or now > end or start is not None and now < start - KEEP_BEFORE:
            continue
        if delivery.id in records.get(str(delivery.event), {}).get('delivered', ()):
            continue
        for table, ident, amount in delivery.items:
            keep[(table, ident)] = keep.get((table, ident), 0) + amount
    return keep
