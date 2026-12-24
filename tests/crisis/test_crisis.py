from datetime import date

import numpy as np
import pytest
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from module.exception import GameStuckError
from module.ocr.ocr import BoxedResult
from tasks.combat import stage_route, tiers
from tasks.combat.tiers import TierMemory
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


class StageList(SimDevice):
    """The ten stages of tier V, eight are shown, each drawn as a dark mark of its own width"""
    start = 0
    # Rows a drag moves the list by
    step = 4
    selected = None

    def render(self):
        image = np.full((720, 1280, 3), 240, dtype=np.uint8)
        for i in range(8):
            image[165 + 60 * i:180 + 60 * i, 200:290] = 40
            image[172 + 60 * i, 200] = self.start + i
        return image

    def on_drag(self, p1, p2):
        step = self.step if p2[1] < p1[1] else -self.step
        self.start = min(max(self.start + step, 0), 2)

    def on_click(self, button):
        self.selected = self.start + (button.area[1] - 140) // 60


class TestStageList:
    @pytest.fixture
    def main(self, clock, monkeypatch):
        stages = sorted([stage for stage in CrisisStage.all() if stage.difficulty == 5 and stage.kind == 'regular'],
                        key=lambda stage: stage.id)
        main = Crisis(Config('template'), device=StageList(clock))
        device = main.device

        main.reads = 0

        class ListOcr:
            def __init__(self, area, name=''):
                pass

            def ocr_multi_lines(self, images):
                main.reads += 1
                # The number of the stage is the darkness of the first pixel of its mark
                return [(stages[int(image[13, 10, 0])].cn + '……', 0.9) for image in images]

            def detect_and_ocr(self, image):
                if device.selected is None:
                    return []
                return [BoxedResult((800, 90, 1000, 120), stages[device.selected].cn, 0.9)]
        monkeypatch.setattr('tasks.crisis.crisis.Ocr', ListOcr)
        main.stages = stages
        return main

    @pytest.mark.parametrize('step', [1, 4])
    def test_all_read(self, main, step):
        main.device.step = step
        assert list(main.crisis_rows(5)) == main.stages
        # Back at the start of the list
        assert main.device.start == 0

    def test_missing_is_named(self, main, monkeypatch):
        """A stage that is not found is never silent, and the last row ends the search"""
        warnings = []
        monkeypatch.setattr('tasks.crisis.crisis.logger.warning', lambda text: warnings.append(text))
        lost = main.stages[4]
        main.stages[4] = main.stages[3]
        assert lost not in main.crisis_rows(5)
        assert warnings == [f"Crisis stages of V: read 9 of 10, missing ['{lost.cn.strip()}']"]
        assert len(main.device.drags) == 4

    def test_not_in_the_list(self, main):
        stage = CrisisStage.find('CrisisStage_10401')
        assert not main.crisis_stage_set(stage)
        assert main.device.clicks == []
        assert len(main.device.drags) <= 5

    @pytest.mark.parametrize('index', [0, 2, 7, 9])
    @pytest.mark.parametrize('start', [0, 2])
    def test_select(self, main, index, start):
        main.device.start = start
        assert main.crisis_stage_set(main.stages[index])
        assert main.device.selected == index

    @pytest.mark.parametrize('index,reads,drags', [(0, 0, 0), (7, 0, 0), (9, 2, 1)])
    def test_select_after_reading(self, main, index, reads, drags):
        """12-23: 13 to 27 s for a stage, the rows just read were read again"""
        main.crisis_rows(5)
        main.reads = 0
        main.device.drags.clear()
        assert main.crisis_stage_set(main.stages[index])
        assert main.device.selected == index
        assert (main.reads, len(main.device.drags), len(main.device.clicks)) == (reads, drags, 1)

    def test_select_above(self, main):
        """The numbers of the rows tell the direction, not to the end of the list first"""
        main.device.start = 2
        assert main.crisis_stage_set(main.stages[0])
        assert len(main.device.drags) == 1

    def test_place_is_wrong(self, main):
        """A remembered row that selects another stage: the rows are read again"""
        main.crisis_rows(5)
        main.crisis_places = {main.stages[0]: main.crisis_places[main.stages[3]]}
        assert main.crisis_stage_set(main.stages[0])
        assert main.device.selected == 0
        assert len(main.device.clicks) == 2

    def test_list_of_the_tier_before(self, main):
        """The tier is selected while the list still shows the stages of the last one"""
        stages = main.stages[:]
        main.stages[:] = sorted([stage for stage in CrisisStage.all() if stage.difficulty == 6
                                 and stage.kind == 'regular'], key=lambda stage: stage.id)
        read = main.crisis_rows_read

        def late():
            rows = read()
            main.stages[:] = stages
            return rows
        main.crisis_rows_read = late
        assert list(main.crisis_rows(5)) == stages


def test_exclamation_marks():
    from tasks.crisis.crisis import normalize_name
    assert normalize_name('锤子啊！！！') == normalize_name('锤子啊!!!…')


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

    reads = 0

    def crisis_tiers(self):
        self.reads += 1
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

    def test_read_once(self, clock):
        """12-23: 6 to 8 s for a tier, most of it three readings of the column"""
        main = self.make(clock)
        for tier in ('II', 'V', 'V', 'III'):
            assert main.crisis_tier_set(tier)
            assert main.device.selected == tier
        assert main.reads == 1
        assert len(main.device.clicks) == 3

    def test_column_moved(self, clock):
        """A badge between the places that were read is no tier"""
        from alasio.base.image.imfile import image_load

        from module.base.button import get_button
        from assets.crisis.page.asset import CRISIS_TIER_SELECTED
        import os
        main = Crisis(Config('template'), device=ScreenshotDevice(image_load(
            os.path.join(os.path.dirname(__file__), '../../collection/crisis/catalog_tier3.webp'))))
        assert main.crisis_tier_selected() == 'III'
        y = get_button(CRISIS_TIER_SELECTED).area[1] - 26
        for shift, selected in ((0, 'III'), (23, None), (40, None)):
            tiers = {tier: BoxedResult((30, y + shift + 97 * i - 20, 88, y + shift + 97 * i + 20), tier, 0.9)
                     for i, tier in enumerate(('III', 'IV'))}
            assert main.crisis_tier_selected(tiers) == selected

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
    # The stages of 620 are any stages with a walk here, those of 637 the ones whose way is not proven
    monkeypatch.setattr(stage_route, 'UNPROVEN', {637})
    return state


@pytest.fixture
def memory(monkeypatch, tmp_path):
    out = TierMemory(Config('template'), folder=str(tmp_path))
    monkeypatch.setattr('tasks.crisis.crisis.TierMemory', lambda config: out)
    return out


def test_unproven_scenes():
    # 10402 on 12-23: she fell on the way to the third place. 10509, 10609: no fight there yet
    unproven = {stage.id for stage in CrisisStage.all() if stage_route.StageRoute.unproven(stage.dungeon_id)}
    assert unproven == {10101, 10201, 10302, 10402, 10501, 10601, 10304, 10404, 10506, 10606, 10509, 10609}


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

    @pytest.mark.parametrize('stage', ['auto', 'CrisisStage_10403'])
    def test_a_claim_counts_though_the_way_back_fails(self, day, monkeypatch, stage):
        # 12-24: the key was claimed, then the game was stuck. The run after the restart has none to spend
        main = StubCrisis({4: {10403: True}}, keys=9)
        main.config.Crisis.Stage, main.config.Crisis.KeyUse = stage, 'fixed'
        main.config.Crisis.DailyRuns = 1

        def combat(cost, limit=0, reserve=0, claim=True):
            main.combat_claimed = 1
            raise GameStuckError('Wait too long')
        monkeypatch.setattr(main, 'combat', combat)
        with pytest.raises(GameStuckError):
            main.run()
        assert main.config.CrisisRunsToday.Value == 1
        monkeypatch.setattr(main, 'combat', lambda **kwargs: pytest.fail('a second key'))
        main.run()

    def test_first_clears_then_the_rest(self, day):
        main = StubCrisis({6: {10601: False, 10602: False, 10603: True}}, keys=9)
        main.run()
        # 4 runs today: the two stages never cleared, then the others
        assert main.runs == [(10601, 1), (10602, 1), (10601, 2)]
        assert main.config.CrisisRunsToday.Value == 4
        assert main.delays == [{'server_update': True}]

    def test_stages_without_a_walk_first(self, day):
        # The order of the list on 12-23
        main = StubCrisis({5: {10501: False, 10502: False, 10503: False, 10504: False, 10506: False}}, keys=10)
        main.config.Crisis.KeyUse, main.config.Crisis.DailyRuns = 'fixed', 5
        main.run()
        assert [stage for stage, _ in main.runs][:4] == [10503, 10504, 10501, 10502]

    def test_unproven_way(self, day):
        # 10506, 10606, 10404: the way to their second place is over boulders, no fight walked it yet
        main = StubCrisis({6: {10606: False, 10602: False}}, keys=9)
        main.run()
        assert main.runs[0] == (10602, 1)
        assert not [stage for stage, _ in main.runs if stage == 10606]
        # Nothing else on the tier: the one below, not given up as lost
        main = StubCrisis({6: {10606: False}, 5: {10501: True}}, keys=9)
        main.run()
        assert main.runs == [(10501, 4)]
        # Cleared before, it is not farmed either: a stall pays nothing, the tier below does
        main = StubCrisis({6: {10606: True, 10603: True}}, keys=9)
        main.run()
        assert main.runs == [(10603, 4)]
        main = StubCrisis({6: {10606: True}, 5: {10506: True}, 4: {10403: True}}, keys=9)
        main.run()
        assert main.runs == [(10403, 4)]
        main = StubCrisis({6: {10606: True}}, keys=9)
        main.run()
        assert main.runs == [] and main.delays == [{'server_update': True}]

    def test_only_proven_stages_of_the_list(self, day, monkeypatch, memory):
        monkeypatch.setattr(stage_route, 'UNPROVEN', {620, 637})
        rows = {tier: {stage.id: False for stage in CrisisStage.all()
                       if stage.kind == 'regular' and stage.difficulty == tier} for tier in range(1, 7)}
        main = StubCrisis(rows, keys=10)
        main.config.Crisis.KeyUse = 'fixed'
        main.config.Crisis.LowerFirstClears = True
        main.run()
        fought = [CrisisStage.find(f'CrisisStage_{stage}') for stage, _ in main.runs]
        assert fought and not [stage for stage in fought if stage_route.StageRoute.unproven(stage.dungeon_id)]
        left_out = memory.unproven['crisis']['stages']
        assert '外围清扫' in left_out and '别怪我没拦着' in left_out

    def test_unproven_way_by_hand(self, day, monkeypatch):
        # The player's own choice is played, with one line that says so
        monkeypatch.setattr(stage_route, 'UNPROVEN', {620, 637})
        lines = []
        monkeypatch.setattr('tasks.crisis.crisis.logger.warning', lines.append)
        for stage, warned in ((10402, 1), (10403, 0)):
            main = StubCrisis({4: {stage: False}}, keys=9)
            main.config.Crisis.Stage = f'CrisisStage_{stage}'
            main.run()
            assert [ident for ident, _ in main.runs] == [stage]
            assert len([line for line in lines if '实战走通过' in line]) == warned
            lines.clear()

    def test_unproven_way_below(self, day):
        main = StubCrisis({6: {10601: True}, 4: {10404: False}}, keys=9)
        main.config.Crisis.LowerFirstClears = True
        main.run()
        assert main.runs == [(10601, 4)]

    def test_first_clears_below_off(self, day):
        main = StubCrisis({6: {10601: True}, 5: {10501: False}}, keys=9)
        main.run()
        assert main.runs == [(10601, 4)]

    def test_cleared_tier_not_opened_again(self, day, tmp_path, monkeypatch):
        memory = TierMemory(Config('template'), folder=str(tmp_path))
        monkeypatch.setattr('tasks.crisis.crisis.TierMemory', lambda config: memory)
        looked = []

        class Counted(StubCrisis):
            def crisis_rows(self, tier):
                looked.append(tier)
                return super().crisis_rows(tier)

        rows = {6: {10601: True}, 2: {10201: True, 10202: True}, 1: {10101: True}}
        for _ in range(2):
            main = Counted(rows, keys=6)
            main.config.Crisis.LowerFirstClears = True
            main.run()
        # Tier II is cleared as a whole. I shows one of its two stages: looked at again
        assert looked == [6, 5, 4, 3, 2, 1, 6, 5, 4, 3, 1]
        assert not memory.cleared('crisis', 2, 3)

    def test_first_clears_below_before_repeats(self, day):
        main = StubCrisis({6: {10601: True}, 5: {10501: True}, 4: {10401: True, 10402: False},
                           3: {10301: False}}, keys=9)
        main.config.Crisis.LowerFirstClears = True
        main.run()
        assert main.runs == [(10402, 1), (10301, 1), (10601, 2)]

    def test_first_clear_below_lost(self, day):
        # It is left out, the tier above is not given up
        main = StubCrisis({6: {10601: True}, 4: {10402: False}}, keys=6)
        main.config.Crisis.LowerFirstClears = True
        fight = main.combat

        def combat(cost, limit=0, **kwargs):
            main.lose = 4 if main.crisis_stage.id == 10402 else 9
            return fight(cost, limit=limit, **kwargs)

        main.combat = combat
        main.run()
        assert main.runs == [(10402, 0), (10601, 1)]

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
