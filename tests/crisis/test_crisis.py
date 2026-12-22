from datetime import date

import numpy as np
import pytest
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from tasks.combat import tiers
from tasks.base.page import page_crisis
from tasks.crisis.crisis import ROMAN, Crisis
from tasks.crisis.keywords import CrisisStage
from tests.sim import SimDevice


class TestCrisis:
    @image('crisis/catalog_tier3.webp')
    def test_tier3(self, main: Crisis):
        assert main.ui_page_appear(page_crisis)
        assert main.crisis_tier_selected() == 'III'
        assert 'II' in main.crisis_tiers()
        main.crisis_stage = CrisisStage.find('CrisisStage_10302')
        assert main.crisis_stage_set(main.crisis_stage)
        assert main.ticket_get() == 10

    @image('crisis/catalog.webp')
    def test_tier2(self, main: Crisis):
        assert main.crisis_tier_selected() == 'II'
        main.crisis_stage = CrisisStage.find('CrisisStage_10201')
        assert main.ticket_get() == 8


def test_normalize_tier():
    from tasks.crisis.crisis import normalize_tier
    # VI was not in the list: the column said VI and no tier was selected (12-21 05:36)
    for text, tier in (('VI', 'VI'), ('Ⅵ', 'VI'), ('V', 'V'), ('Ⅳ', 'IV'), ('1', 'I'), ('l', 'I'), ('Ⅱ', 'II'),
                       ('1I', 'II'), ('L V.70', ''), ('', '')):
        assert normalize_tier(text) == tier, text


class Column(SimDevice):
    """The tier column of the frame, a drag moves nothing: two tiers are open, the others show a lock"""

    def render(self):
        return self.frame


def test_top(clock):
    import os

    from alasio.base.image.imfile import image_load
    Column.frame = image_load(os.path.join(os.path.dirname(__file__), '../../collection/crisis/catalog_tier3.webp'))
    device = Column(clock)
    assert Crisis(Config('template'), device=device).crisis_top() == 3
    assert len(device.drags) == 2
    # No click on a lock
    assert device.clicks == []


def test_rows(clock):
    """A stage without its first clear has a grey disc, a cleared one its grade"""
    import os

    from alasio.base.image.imfile import image_load
    frame = image_load(os.path.join(os.path.dirname(__file__), '../../collection/crisis/catalog_tier3.webp'))
    device = type('Still', (SimDevice,), {'render': lambda self: frame})(clock)
    rows = Crisis(Config('template'), device=device).crisis_rows(3)
    assert [(stage.cn, done) for stage, done in rows.items()] == [
        ('顺路帮个忙', False), ('猪王争霸', False), ('好机会', False), ('我踩错地方了', False), ('迷幻之舞', True)]


class StubCrisis(Crisis):
    """`rows` of {tier: {stage: cleared}}, tiers above `unlocked` are not on the column, those from `lose` are lost"""

    def __init__(self, rows, keys=5, surprise=0, unlocked=6, lose=9):
        super().__init__(Config('template', task='Crisis'), device=ScreenshotDevice(
            np.zeros((720, 1280, 3), dtype=np.uint8)))
        self.rows = {tier: {CrisisStage.find(f'CrisisStage_{ident}'): done for ident, done in row.items()}
                     for tier, row in rows.items()}
        self.keys = {411: keys, 412: surprise}
        self.unlocked, self.lose = unlocked, lose
        self.runs = []
        self.delays = []
        self.config.task_delay = lambda **kwargs: self.delays.append(kwargs)

    def combat_leftover(self, skip_first_screenshot=True):
        return False

    def ui_ensure(self, destination, skip_first_screenshot=True):
        pass

    def combat_call_quests(self):
        pass

    def ticket_get(self, where='top', currency=None, skip_first_screenshot=True):
        if currency == 412:
            self.config.CrisisKeySurprise.set(self.keys[412])
        return self.keys[currency]

    def crisis_top(self):
        return self.unlocked

    def crisis_tier_set(self, tier, skip_first_screenshot=True):
        return ROMAN.index(tier) <= self.unlocked

    def crisis_stage_set(self, stage, skip_first_screenshot=True):
        return True

    def crisis_rows(self, tier):
        return self.rows.get(tier, {})

    def combat(self, cost, limit=0, reserve=0, claim=True):
        stage = self.crisis_stage
        won = stage.difficulty < self.lose
        self.combat_result = 'won' if won else 'lost'
        self.combat_defeated = not won
        kind = 412 if stage.kind == 'surprise' else 411
        self.combat_claimed = min(limit or 99, self.keys[kind]) if won else 0
        self.keys[kind] -= self.combat_claimed
        if won and stage in self.rows.get(stage.difficulty, {}):
            self.rows[stage.difficulty][stage] = True
        self.runs.append((stage.id, self.combat_claimed))
        return self.combat_claimed


@pytest.fixture
def day(monkeypatch):
    state = {'day': '2026-12-22'}  # a Tuesday: 6 days left in the week
    monkeypatch.setattr('tasks.crisis.crisis.server_date', lambda: date.fromisoformat(state['day']))
    monkeypatch.setattr(tiers, 'server_day', lambda: state['day'])
    monkeypatch.setattr(type(Config('template', task='Crisis').CrisisRunsToday), 'update', lambda self: None)
    return state


class TestAuto:
    def test_defaults(self, day):
        main = StubCrisis({})
        assert (main.config.Crisis.Stage, main.config.Crisis.KeyUse) == ('auto', 'auto')

    @pytest.mark.parametrize('date,keys,today,runs', [
        ('2026-12-21', 5, 0, 1),   # Monday, one for each day while they last
        ('2026-12-21', 10, 0, 4),
        ('2026-12-22', 9, 0, 4),
        ('2026-12-22', 3, 0, 1),
        ('2026-12-22', 3, 1, 0),   # the key of today is used
        ('2026-12-27', 6, 0, 6),   # Sunday: the 5 keys of Monday would be lost over 10
        ('2026-12-27', 0, 0, 0),
    ])
    def test_runs(self, day, date, keys, today, runs):
        day['day'] = date
        main = StubCrisis({})
        main.config.CrisisRunsToday.Value = today
        assert main.crisis_runs_auto(keys) == runs

    def test_first_clears_then_the_rest(self, day):
        main = StubCrisis({6: {10601: False, 10602: False, 10603: True}}, keys=9)
        main.run()
        # 4 runs today: the two stages never cleared, then the others
        assert main.runs == [(10601, 1), (10602, 1), (10601, 2)]
        assert main.config.CrisisRunsToday.Value == 4
        assert main.delays == [{'server_update': True}]

    def test_a_tier_lower_after_a_loss(self, day):
        main = StubCrisis({6: {10601: False}, 5: {10501: False}, 4: {10401: True}}, keys=8, lose=5)
        main.run()
        assert main.runs == [(10601, 0), (10501, 0), (10401, 3)]

    def test_first_clear_lost_beside_a_won_stage(self, day):
        # The tier is won already: only the new stage is left out
        main = StubCrisis({6: {10601: False, 10602: True}}, keys=6)
        fight = main.combat

        def combat(cost, limit=0, **kwargs):
            main.lose = 6 if main.crisis_stage.id == 10601 else 9
            return fight(cost, limit=limit, **kwargs)

        main.combat = combat
        main.run()
        assert main.runs == [(10601, 0), (10602, 1)]

    def test_locked_tier(self, day):
        main = StubCrisis({6: {10601: False}, 5: {10501: True}}, keys=6, unlocked=5)
        main.run()
        assert main.runs == [(10501, 1)]

    def test_nothing_unlocked_read(self, day):
        main = StubCrisis({6: {10601: False}}, keys=6, unlocked=0)
        main.run()
        assert main.runs == []
        assert main.delays == [{'minute': 60, 'server_update': True}]

    @pytest.mark.parametrize('stage', ['auto', 'CrisisStage_10201'])
    def test_keys_not_read(self, day, stage):
        # Unknown is not 0: the keys of a Sunday would be lost
        main = StubCrisis({6: {10601: True}}, keys=None)
        main.config.Crisis.Stage = stage
        main.run()
        assert main.runs == []
        assert main.delays == [{'minute': 60, 'server_update': True}]

    def test_one_loss_at_a_won_tier(self, day):
        # The tier has a cleared stage: one lost fight does not give it up, two do
        main = StubCrisis({6: {10601: True}, 5: {10501: True}}, keys=6, lose=6)
        main.run()
        assert main.runs == [(10601, 0), (10601, 0), (10501, 1)]

    def test_surprise(self, day):
        main = StubCrisis({6: {20601: False, 10601: True}, 5: {10501: True}}, keys=6, surprise=2)
        main.run()
        assert main.runs == [(20601, 1), (10601, 1)]
        # A key is left and a surprise stage opens while playing: another look today
        assert main.delays == [{'minute': 360, 'server_update': True}]

    def test_fixed_runs(self, day):
        main = StubCrisis({6: {10601: True}}, keys=9)
        main.config.Crisis.KeyUse = 'fixed'
        main.config.Crisis.DailyRuns = 2
        main.run()
        assert main.runs == [(10601, 2)]

    def test_chosen_stage(self, day):
        main = StubCrisis({}, keys=9)
        main.config.Crisis.Stage = 'CrisisStage_10201'
        main.run()
        assert main.runs == [(10201, 4)]
