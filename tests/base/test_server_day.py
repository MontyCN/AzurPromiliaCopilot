from datetime import datetime, timedelta, timezone

import pytest

from module.base.server_day import SERVER_TZ, server_day, server_week


def cn(*args):
    return datetime(*args, tzinfo=SERVER_TZ)


def test_day_starts_at_four():
    assert server_day(cn(2026, 12, 22, 3, 59)) == '2026-12-21'
    assert server_day(cn(2026, 12, 22, 4, 0)) == '2026-12-22'


def test_week_starts_on_monday_at_four():
    # 2026-12-21 is a Monday
    assert server_week(cn(2026, 12, 21, 3, 59)) == '2026-12-14'
    assert server_week(cn(2026, 12, 21, 4, 0)) == '2026-12-21'
    assert server_week(cn(2026, 12, 27, 23, 0)) == '2026-12-21'


@pytest.mark.parametrize('hours', [-8, 0, 9])
def test_the_zone_of_the_computer_does_not_matter(hours):
    zone = timezone(timedelta(hours=hours))
    before, after = cn(2026, 12, 22, 3, 59), cn(2026, 12, 22, 4, 0)
    assert server_day(before.astimezone(zone)) == '2026-12-21'
    assert server_day(after.astimezone(zone)) == '2026-12-22'
    assert server_day(after.timestamp()) == '2026-12-22'


def test_naive_time_is_refused():
    with pytest.raises(ValueError):
        server_day(datetime(2026, 12, 22, 4, 0))
