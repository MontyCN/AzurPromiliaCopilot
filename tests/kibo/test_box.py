from types import SimpleNamespace

import numpy as np
import pytest

from module.config.config import Config
from module.config.config_file import ConfigFile
from tasks.kibo import box as box_module
from tasks.kibo.box import KiboBox, species_named
from tasks.kibo.box_inspector import KiboBoxInspector
from tasks.kibo.box_record import BoxRecord
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.release import needed_families
from tests.kibo.test_box_inspector import BoxSim, SimBox, plain
from tests.sim import SimDevice

WOLF = KiboSpecies.find('迅狼').id


class HouseSim(BoxSim):
    """Several houses of kibo; `self.kibo` is the one on screen"""

    def __init__(self, clock, houses, monkeypatch, **kwargs):
        self.houses, self.house = None, 1
        super().__init__(clock, {}, monkeypatch=monkeypatch, **kwargs)
        self.houses = {n: {slot: list(p) for slot, p in rows.items()} for n, rows in houses.items()}
        self.scores = {}
        self.locks = []
        self.confirmed = 0
        for module in ('tasks.kibo.box_inspector.', 'tasks.kibo.box.'):
            monkeypatch.setattr(module + 'box_occupied_slots', lambda img: sorted(self.kibo))
            monkeypatch.setattr(module + 'kibo_slot_is_locked', lambda img, r, c: (self.house, r, c) in self.locks)
            monkeypatch.setattr(module + 'kibo_slot_score', lambda img, r, c: self.score(r, c))
            monkeypatch.setattr(module + 'kibo_slot_has_crown', lambda img, r, c: False)
            monkeypatch.setattr(module + 'kibo_slot_has_pill', lambda img, r, c: (r, c) in self.pills)
            monkeypatch.setattr(module + 'kibo_slot_release_status', lambda img, r, c: self.pills.get((r, c), ''))
        monkeypatch.setattr('tasks.kibo.box_inspector.kibo_panel_score',
                            lambda img: self.score(*self.shown) if self.shown else 0)

    @property
    def kibo(self):
        return self.houses[self.house] if self.houses else {}

    @kibo.setter
    def kibo(self, value):
        pass

    def score(self, row, col):
        return self.scores.get((self.house, row, col), 1000 + 10 * row + col)


class Box(SimBox, KiboBox):
    def box_index(self):
        return self.device.house

    def box_turn(self, button, index):
        self.device.house += 1 if button.name == 'KIBO_BOX_NEXT' else -1
        self.device.shown = self.device.selected = None
        return self.device.house

    def box_fill_scan(self):
        return {n: len(rows) for n, rows in self.device.houses.items()}

    def box_lock_current(self):
        self.device.locks.append((self.device.house, *self.device.selected))
        return True

    def handle_popup_confirm(self, interval=2):
        self.device.confirmed += 1
        return super().handle_popup_confirm(interval)

    def ui_ensure(self, page):
        pass

    def ui_goto_main(self):
        pass


@pytest.fixture
def make(clock, monkeypatch, tmp_path):
    def go(houses, families=(), **settings):
        device = HouseSim(clock, houses, monkeypatch)
        monkeypatch.setattr('tasks.kibo.box_inspector.OCR_RELEASE_DIALOG', SimpleNamespace(
            detect_and_ocr=lambda image: [SimpleNamespace(ocr_text=device.dialog_text)]))
        config = Config('template')
        monkeypatch.setattr(type(config), 'task_delay', lambda self, **kw: None, raising=False)
        monkeypatch.setattr(BoxRecord, 'for_config',
                            classmethod(lambda cls, c: cls(ConfigFile('apc', 'kibo_box', folder=str(tmp_path)))))
        monkeypatch.setattr(box_module, 'needed_families', lambda c: None if families is None else frozenset(families))
        for key, value in {'ReservePerSpecies': 1, **settings}.items():
            setattr(config.KiboBox, key, value)
        main = Box(config, device=device)
        main.device.screenshot()
        return main
    return go


def row(count, **changes):
    return {(0, c): [plain(**changes)] for c in range(count)}


def count(main):
    return sum(len(rows) for rows in main.device.houses.values())


class TestInventory:
    def test_houses_are_spread_over_the_runs(self, make):
        main = make({1: row(2), 2: row(1), 3: {}}, BoxPages=1)
        main.run()
        record = BoxRecord.for_config(main.config)
        assert set(record.times) == {1} and len(record.kibo) == 2
        main.run()
        main.run()
        record = BoxRecord.for_config(main.config)
        assert set(record.times) == {1, 2, 3} and len(record.kibo) == 3
        reads = len(main.device.reads)
        main.run()
        assert len(main.device.reads) == reads, 'no house is due'

    def test_a_known_score_is_not_read_again(self, make):
        main = make({1: row(3)})
        main.run()
        record = BoxRecord.for_config(main.config)
        record.times[1] = 0
        record.save()
        main.device.reads.clear()
        main.device.scores[1, 0, 2] = 2222
        main.run()
        assert main.device.reads == [(0, 2)]

    def test_valuable_kibo_are_locked_and_plain_ones_are_not(self, make):
        shiny = plain(species_name='异色迅狼', is_shiny=True)
        main = make({1: {(0, 0): [plain()], (0, 1): [shiny], (0, 2): [plain()]}})
        main.run()
        assert main.device.locks == [(1, 0, 1)]
        assert main.config.KiboBoxValuable.Value == 1
        main = make({1: {(0, 0): [plain(is_shiny=True)]}}, AutoLockPrecious=False)
        main.run()
        assert main.device.locks == []


class TestStrategy:
    def test_off_never_opens_the_release_mode(self, make):
        main = make({1: row(5)})
        main.box_release_open = lambda: pytest.fail('放生 opened')
        main.run()
        assert count(main) == 5

    def test_preview_never_releases(self, make):
        main = make({1: row(5)}, ReleaseMode='preview')
        main.box_safe_release = lambda *a, **kw: pytest.fail('released')
        for _ in range(3):
            main.run()
        assert count(main) == 5 and main.device.confirmed == 0

    def test_the_first_run_of_new_settings_only_lists(self, make):
        main = make({1: row(5)}, ReleaseMode='always', ReleasePerRun=2)
        main.run()
        assert count(main) == 5
        main.run()
        assert count(main) == 3
        main.config.KiboBox.ReleaseGrade = 'A'
        main.run()
        assert count(main) == 3
        # off and on again is a new start
        main.config.KiboBox.ReleaseMode = 'off'
        main.run()
        main.config.KiboBox.ReleaseMode = 'always'
        main.run()
        assert count(main) == 3
        main.run()
        main.run()
        assert count(main) == 1, 'one of the species stays'
        assert len(BoxRecord.for_config(main.config).gone) == 4

    def test_the_old_switch_becomes_a_preview(self, make):
        main = make({1: row(5)}, AutoRelease=True)
        for _ in range(3):
            main.run()
        assert count(main) == 5
        assert main.config.KiboBox.ReleaseMode == 'preview' and not main.config.KiboBox.AutoRelease

    def test_only_a_nearly_full_box(self, make):
        main = make({1: row(5)}, ReleaseMode='nearly_full')
        for _ in range(3):
            main.run()
        assert count(main) == 5

    def test_not_before_every_house_was_seen(self, make):
        main = make({1: row(3), 2: row(3)}, ReleaseMode='always', BoxPages=1)
        main.run()
        assert not main.config.KiboBox.ReleasePreviewed
        main.run()
        assert main.config.KiboBox.ReleasePreviewed and count(main) == 6

    @pytest.mark.parametrize('pill', ['出战中', '编队中', '骑乘中', '家园中', '特殊', '?'])
    def test_a_pill_keeps_the_kibo(self, make, pill):
        main = make({1: row(3)}, ReleaseMode='always')
        main.device.pills = {(0, 0): pill, (0, 1): pill}
        for _ in range(3):
            main.run()
        assert {(0, 0), (0, 1)} <= set(main.device.houses[1])

    def test_a_read_that_differs_keeps_the_kibo(self, make):
        first = [plain(), plain(level=3)]
        main = make({1: {(0, 0): first, (0, 1): [plain()], (0, 2): [plain()]}}, ReleaseMode='always')
        main.run()
        assert BoxRecord.for_config(main.config).at(1, 0, 0).reads == 1

    def test_needed_species_and_no_plan(self, make):
        for families in ([WOLF], None):
            main = make({1: row(4)}, families=families, ReleaseMode='always')
            for _ in range(3):
                main.run()
            assert count(main) == 4

    def test_a_name_that_is_no_kibo_stops_the_release(self, make):
        assert species_named('迅狼，没有这只\n') == (frozenset([WOLF]), ['没有这只'])
        main = make({1: row(4)}, ReleaseMode='always', ReleaseKeepSpecies='没有这只')
        for _ in range(3):
            main.run()
        assert count(main) == 4


def test_needed_families_of_the_plan(monkeypatch):
    goal = SimpleNamespace(species_id=WOLF, current_species_id=0)
    monkeypatch.setattr('tasks.kibo.release.kibo_plan_load', lambda c: SimpleNamespace(goals=[goal]))
    assert WOLF in needed_families('template')
    monkeypatch.setattr('tasks.kibo.release.kibo_plan_load', lambda c: SimpleNamespace(goals=[]))
    assert needed_families('template') is None


def test_the_number_of_a_box_that_fades_in_is_not_believed(clock, monkeypatch):
    # 12-22: 01 read as 2 twice while the page came up
    class Fading(SimDevice):
        frames = 0

        def render(self):
            self.frames += 1
            return np.full((720, 1280, 3), max(200 - 20 * self.frames, 100), np.uint8)

    main = object.__new__(KiboBoxInspector)
    main.device = Fading(clock)
    main.box_index = lambda: 2 if main.device.image[0, 0, 0] > 100 else 1
    assert main.box_index_still() == 1


def test_another_house_on_screen_is_not_recorded(clock, monkeypatch, tmp_path):
    main = Box(config=Config('template'), device=HouseSim(clock, {1: {(0, 0): [plain()]}, 2: {}}, monkeypatch))
    main.device.screenshot()
    record = BoxRecord(ConfigFile('apc', 'kibo_box', folder=str(tmp_path)))
    assert main.box_house_look(1, record, False) and len(record.houses[1]) == 1
    assert not main.box_house_look(2, record, False) and 2 not in record.houses


@pytest.mark.parametrize('boxes', [20, 80])
def test_the_number_of_boxes_is_seen_not_assumed(boxes, monkeypatch):
    main = object.__new__(KiboBoxInspector)
    state = {'box': 3}
    main.device = SimpleNamespace(image=None, screenshot=lambda: None)
    main.box_index_still = lambda: state['box']

    def turn(button, index):
        state['box'] = (state['box'] - 1 + (1 if button.name == 'KIBO_BOX_NEXT' else -1)) % boxes + 1
        return state['box']

    main.box_turn = turn
    monkeypatch.setattr('tasks.kibo.box_inspector.box_occupied_slots', lambda image: [(0, 0)])
    assert main.box_fill_scan() == {n: 1 for n in range(1, boxes + 1)}
