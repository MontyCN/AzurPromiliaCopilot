"""
What a run of Grow spends, compared with what it spent before the run was made faster.

spent.json was written by the code of 2026-12-23 before that (commit 78dbe510): the account of that morning, whose
raises are those of the production log of 05:21-05:37, and random ones. Every tap that gives something away has to be
the same, in the same order, and the account the same afterwards.

    APC_SPENT_WRITE=1 pytest tests/grow/test_spent.py      only where another spending is meant
"""
import json
import os

import pytest

from tasks.grow.grow import Seen
from tests.grow.account_sim import grow_on, grow_run, morning, random_account

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'spent.json')
SEEDS = 60


def accounts():
    return {'morning': morning, **{f'random {seed}': lambda seed=seed: random_account(seed) for seed in range(SEEDS)}}


def spent_of(clock, monkeypatch, account, **screen):
    """What the run gave away in its order, the account after it, and what it noted as short"""
    main, sim = grow_on(clock, monkeypatch, account)
    for key, value in screen.items():
        setattr(sim, key, value)
    uni = account.uni
    grow_run(main)
    assert sim.wrong == []
    # The log books every 尤尼 that left the account
    assert main.spending.uni == uni - account.uni
    return {'spent': sim.spent, 'after': account.summary(), 'short': sorted(main.short)}, sim


@pytest.mark.skipif(not os.environ.get('APC_SPENT_WRITE'), reason='writes the file the other tests compare with')
def test_write(clock, monkeypatch):
    out = {}
    for name, account in accounts().items():
        with monkeypatch.context() as patch:
            out[name] = spent_of(clock, patch, account())[0]
    with open(FILE, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))


@pytest.fixture(scope='module')
def expected():
    with open(FILE, encoding='utf-8') as f:
        return json.load(f)


@pytest.mark.parametrize('name', accounts())
def test_same(clock, monkeypatch, expected, name):
    result, _ = spent_of(clock, monkeypatch, accounts()[name]())
    for key, value in expected[name].items():
        assert result[key] == value, key


SOME = ['morning', *(f'random {seed}' for seed in range(0, SEEDS, 5))]


@pytest.mark.parametrize('name', SOME)
@pytest.mark.parametrize('screen', [
    # '231' for 2/31: the counts of the materials say nothing, the red ones do
    {'blur': True},
    # No ring found on the roster: every character is selected and read
    {'no_ring': True},
    # A tap in the middle of ten is not taken: the rest one by one
    {'lost': {4}},
    # The tab shows the pieces of the member before for a while after the ring moved (review of 12-23: 1.6 s was enough
    # to raise the piece of another one)
    {'follow': 1.3}, {'follow': 1.6}, {'follow': 2.0},
], ids=['blur', 'no ring', 'lost tap', 'tab 1.3 s late', 'tab 1.6 s late', 'tab 2 s late'])
def test_same_on_a_bad_screen(clock, monkeypatch, expected, name, screen):
    result, _ = spent_of(clock, monkeypatch, accounts()[name](), **screen)
    for key, value in expected[name].items():
        assert result[key] == value, key


def test_faster(clock, monkeypatch):
    # 651 s before
    start = clock.now
    _, sim = spent_of(clock, monkeypatch, morning())
    assert clock.now - start < 450
    assert sim.reads < 660


def test_last_level_is_in_the_log(clock, monkeypatch):
    # Above 1,000,000 尤尼 the pill is abbreviated: the last level of a piece was missing in the log
    main, _ = grow_on(clock, monkeypatch, morning())
    grow_run(main)
    assert any('row 2 slot 5: Lv10 -> Lv12, 0 exp, 19000 尤尼' in change for change in main.spending.changes)


def test_equip_forgets_what_was_worn(clock, monkeypatch):
    # 一键装备 moves pieces and 灵子 between the members: what was read before it is read again
    main, _ = grow_on(clock, monkeypatch, morning())
    main.seen[0] = Seen(soul=((80, 80, 0, 0), None))
    main.gear_worn[0] = ('源千代', ())
    monkeypatch.setattr(main, 'gear_equip', lambda row: row == 0)
    monkeypatch.setattr(main, 'gear_worn_read', lambda row: None)
    monkeypatch.setattr(main, 'grow_gear_guide', lambda rows, player_level: None)
    main.grow_team_gear(55)
    assert main.gear_worn == {}
    assert main.seen[0].soul is None
    assert main.raised == {0}


@pytest.mark.parametrize('tap', range(1, 40, 3))
def test_same_with_a_lost_tap_on_the_roster(clock, monkeypatch, expected, tap):
    # 12-23 05:36: the tap on 枫糖 Lv34 was not taken, the Lv70 selected before was read as her and raised instead
    result, sim = spent_of(clock, monkeypatch, morning(), roster_lost={tap})
    for key, value in expected['morning'].items():
        assert result[key] == value, key


def test_no_character_in_the_row(clock, monkeypatch):
    account = morning()
    del account.who[5:]
    main, sim = grow_on(clock, monkeypatch, account)
    main.character_enter()
    assert main.character_select(4)[0] == 70
    assert main.character_select(5) == (0, 0, 0)


def test_daily_level_up_of_another_character(clock, monkeypatch):
    # The level read before is not the one on the panel: nothing is given
    main, sim = grow_on(clock, monkeypatch, morning())
    main.character_enter()
    main.seen.update({row: Seen(level=(70, 0)) for row in range(3)})
    monkeypatch.setattr(main, 'character_pick', lambda row: setattr(sim, 'row', 6))
    main.grow_daily_hero(56)
    assert sim.spent == []


@pytest.mark.parametrize('name', accounts())
def test_tab_far_behind(clock, monkeypatch, name):
    # 3 s late: a piece or a 灵子 may stay where it is, none of another member is raised. Not true at 4 s: what a member
    # wears is then itself read from the page of the one before, and the comparison agrees with it
    main, sim = grow_on(clock, monkeypatch, accounts()[name]())
    sim.follow = 3.
    grow_run(main)
    assert [wrong for wrong in sim.wrong if wrong.startswith(('gear', 'soul'))] == []
