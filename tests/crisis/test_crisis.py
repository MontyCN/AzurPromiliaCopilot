from datetime import date

import numpy as np
import pytest
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from module.ocr.ocr import BoxedResult
from tasks.combat import tiers
from tasks.base.page import page_crisis
from tasks.crisis.crisis import ROMAN, TIER_CLICKS, Crisis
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


@pytest.mark.parametrize('column,tiers', [
    # 12-22 23:00, V selected: the dots between III and IV were clicked for I
    ([('II', 132), ('Ⅲ', 229), ('1', 275), ('IV', 326), ('V', 415), ('VI', 520)],
     {'II': 132, 'III': 229, 'IV': 326, 'V': 415, 'VI': 520}),
    ([('I', 155), ('II', 252), ('1', 301), ('Ⅲ', 349), ('IV', 446), ('V', 546)],
     {'I': 155, 'II': 252, 'III': 349, 'IV': 446, 'V': 546}),
    ([('I', 155), ('II', 252), ('Ⅲ', 349), ('V', 446), ('IV', 446), ('V', 546)],
     {'I': 155, 'II': 252, 'III': 349, 'IV': 446, 'V': 546}),
    ([('LV.20', 180), ('中', 300)], {}),
])
def test_tiers_read(monkeypatch, clock, column, tiers):
    class ColumnOcr:
        def __init__(self, area, name=''):
            pass

        def detect_and_ocr(self, image):
            return [BoxedResult((30, y - 20, 88, y + 20), text, 0.9) for text, y in column]
    monkeypatch.setattr('tasks.crisis.crisis.Ocr', ColumnOcr)
    read = Crisis(Config('template'), device=SimDevice(clock)).crisis_tiers()
    assert {tier: result.center[1] for tier, result in read.items()} == tiers


class TierColumn(SimDevice):
    """The column at its top shows I to V, at its end II to VI, 97 px apart. The first screens are a page that opens."""
    opening = 0
    top = False
    selected = 'VI'
    dead = False

    def on_click(self, button):
        if not self.dead:
            self.selected = button.name.split('_')[-1]

    def on_drag(self, p1, p2):
        self.top = p2[1] > p1[1]


class ColumnCrisis(Crisis):
    def places(self):
        first = 1 if self.device.top else 2
        return {ROMAN[first + i]: (155 if self.device.top else 132) + 97 * i for i in range(5)}

    def crisis_tiers(self):
        if self.device.opening > 0:
            self.device.opening -= 1
            return {}
        return {tier: BoxedResult((30, y - 20, 88, y + 20), tier, 0.9) for tier, y in self.places().items()}

    def crisis_tier_selected(self, tiers=None):
        # The badge is behind the dark corner at the end of the page
        y = self.places().get(self.device.selected)
        return self.device.selected if y is not None and y < 530 and not self.device.opening else None


class TestTierSet:
    def make(self, clock, **state):
        device = TierColumn(clock)
        for key, value in state.items():
            setattr(device, key, value)
        return ColumnCrisis(Config('template'), device=device)

    def test_page_opening(self, clock):
        """12-22: a drag on the page that was not there yet moved the column to its top"""
        main = self.make(clock, opening=3)
        assert main.crisis_tier_set('V')
        assert main.device.drags == []
        assert [button.name for button in main.device.clicks] == ['CRISIS_TIER_V']

    def test_bottom_of_the_page(self, clock):
        """12-22: V was clicked 15 times, that it was selected could not be seen"""
        main = self.make(clock, top=True, selected='I')
        assert main.crisis_tier_set('V')
        assert not main.device.top
        assert len(main.device.clicks) == 1

    @pytest.mark.parametrize('tier', ROMAN[1:])
    @pytest.mark.parametrize('top', [True, False])
    def test_every_tier(self, clock, tier, top):
        main = self.make(clock, top=top, selected='III')
        assert main.crisis_tier_set(tier)
        assert main.device.selected == tier

    def test_dead_button(self, clock):
        main = self.make(clock, dead=True)
        assert not main.crisis_tier_set('IV')
        assert len(main.device.clicks) == TIER_CLICKS
        # They do not count for a later button
        assert main.device.records_removed == ['CRISIS_TIER_IV']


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
