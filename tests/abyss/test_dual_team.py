from datetime import datetime
from unittest.mock import MagicMock

import numpy as np
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from assets.abyss.page.asset import ABYSS_PRESET, ABYSS_PRESET_CHECK, ABYSS_START
from module.config.config import Config
from tasks.abyss import abyss as abyss_module
from tasks.abyss.abyss import (
    ABYSS_MODE_IDS,
    TEAM_SLOTS,
    TEAM_SLOTS_DUAL,
    Abyss,
    AbyssCard,
    abyss_direct_pass_floors,
    abyss_direct_pass_skip,
    abyss_mode_registry,
    abyss_mode_stages,
    abyss_pick_buff,
    abyss_stage_metadata,
    parse_abyss_room_index,
)
from tasks.abyss.keywords import AbyssBuff, AbyssMode, AbyssStage

MODE_1 = AbyssMode.find(1)
MODE_2 = AbyssMode.find(2)
MODE_3 = AbyssMode.find(3)
SEASON_1_NOW = datetime(2026, 12, 5, 12, 0)
SEASON_2_NOW = datetime(2026, 12, 25, 12, 0)
OFF_SEASON_NOW = datetime(2027, 2, 1, 12, 0)


class DualTeamStubAbyss(Abyss):
    """
    Device-free multi-mode Abyss test harness supporting Modes 1, 2, and 3,
    dual-team preset tracking, and direct-pass floor simulation.
    """

    def __init__(self, mode_stars, mode_results, locked_modes=(), now=SEASON_1_NOW):
        super().__init__(
            config=Config('template', task='Abyss'),
            device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)),
        )
        self.mode_stars = {m: list(s) for m, s in mode_stars.items()}
        self.mode_results = {m: dict(r) for m, r in mode_results.items()}
        self.locked_modes = set(locked_modes)
        self.now = now
        self.entered_modes = []
        self.fights = []
        self.team_fills = []
        self.buff_hooks = []
        self._active_mode = None
        self._active_index = None

    def abyss_modes_to_run(self, now=None):
        return super().abyss_modes_to_run(now=self.now if now is None else now)

    def abyss_mode_enter(self, mode, skip_first_screenshot=True):
        self.entered_modes.append(mode.id)
        if mode.id in self.locked_modes:
            return False
        self._active_mode = mode.id
        return True

    def abyss_cards_all(self, mode, skip_first_screenshot=True):
        stars = self.mode_stars[mode.id]
        return {
            idx: AbyssCard(index=idx, label=(0, 0, 0, 0), locked=st is None, stars=st or 0)
            for idx, st in enumerate(stars, start=1)
        }

    def abyss_stars(self):
        return sum(s or 0 for s in self.mode_stars[self._active_mode])

    def abyss_stage_open(self, mode, index, skip_first_screenshot=True):
        self._active_index = index
        stages = {s.index: s for s in abyss_mode_stages(mode, now=self.now)}
        self._abyss_stage = stages[index]
        self.combat_enemies = stages[index].rooms[0].enemy_elements
        return True

    def abyss_team_fill(self, preset, skip_first_screenshot=True, team_index=1, teams=1, force=False):
        self.team_fills.append((self._active_mode, self._active_index, team_index, teams, preset))
        return True

    def abyss_buff_choose(self, stage, room_index=0, team_elements=(), click=False):
        chosen = super().abyss_buff_choose(stage, room_index=room_index, team_elements=team_elements, click=click)
        if chosen is not None:
            self.buff_hooks.append((stage.id, room_index, chosen.id))
        return chosen

    def abyss_fight(self):
        mode_id, idx = self._active_mode, self._active_index
        got = self.mode_results.get(mode_id, {}).get(idx, 0)
        self.fights.append((mode_id, idx, got))
        if not got:
            return False
        stars = self.mode_stars[mode_id]
        stars[idx - 1] = max(stars[idx - 1] or 0, got)
        if idx < len(stars) and stars[idx] is None:
            stars[idx] = 0
        return True

    def abyss_boxes_claim(self, mode, skip_first_screenshot=True):
        return 0

    def abyss_rewards_claim(self, skip_first_screenshot=True):
        return 0

    def combat_leftover(self, skip_first_screenshot=True):
        return False

    def ui_ensure(self, destination, skip_first_screenshot=True):
        return False

    def abyss_end_outdoors(self):
        return False


def _prepare_stub(stub, monkeypatch):
    for group in (stub.config.AbyssLossesToday, stub.config.AbyssRetriesToday):
        monkeypatch.setattr(type(group), 'update', lambda self: None)
    monkeypatch.setattr(stub.config, 'task_delay', lambda **kwargs: None)
    monkeypatch.setattr(abyss_module, 'server_day', lambda now=None: '2026-12-05')
    stub.config.Abyss.Misses = ''
    stub.config.Abyss.Preset = 1
    stub.config.Abyss.SecondPreset = 2
    stub.config.Abyss.Teams = "preset"
    stub.config.GrowTeamLevel.Value = 60
    return stub


class TestModeRegistryAndMetadata:
    def test_registry_covers_all_three_modes(self):
        reg = abyss_mode_registry(now=SEASON_1_NOW)
        assert tuple(reg.keys()) == ABYSS_MODE_IDS == (1, 2, 3)

        m1, m2, m3 = reg[1], reg[2], reg[3]
        assert (m1.name, m1.teams, m1.is_dual_team, m1.rotating, m1.unlock_stage_id) == (
            '塑流圜影', 1, False, False, None,
        )
        assert (m2.name, m2.teams, m2.is_dual_team, m2.rotating, m2.unlock_stage_id) == (
            '恒溯圜影', 2, True, False, 10007,
        )
        assert (m3.name, m3.teams, m3.is_dual_team, m3.rotating, m3.unlock_stage_id) == (
            '汐变圜影', 2, True, True, 20007,
        )
        assert m3.direct_pass == ((7, 4), (6, 3))
        assert m3.rotation_id == 1
        assert len(m1.stage_ids) == len(m2.stage_ids) == len(m3.stage_ids) == 7
        assert m3.stage_ids[0] == 101001 and m3.active

    def test_mode3_rotation_2_and_off_season(self):
        reg2 = abyss_mode_registry(now=SEASON_2_NOW)
        assert reg2[3].active and reg2[3].rotation_id == 2
        assert reg2[3].stage_ids[0] == 101101

        off = abyss_mode_registry(now=OFF_SEASON_NOW)
        assert not off[3].active and off[3].rotation_id is None and off[3].stage_ids == ()
        assert off[1].active and off[2].active

    def test_stage_metadata_single_and_dual_team(self):
        s1 = abyss_stage_metadata(AbyssStage.find(10001))
        assert not s1['is_dual_team'] and s1['teams'] == 1 and len(s1['rooms']) == 1
        assert not s1['has_buff_choice'] and s1['time_limit'] == 300

        s2 = abyss_stage_metadata(AbyssStage.find(20001))
        assert s2['is_dual_team'] and s2['teams'] == 2 and len(s2['rooms']) == 2
        assert s2['rooms'][0]['dungeon_id'] == 34830 and s2['rooms'][1]['dungeon_id'] == 34840
        assert not s2['has_buff_choice'] and s2['time_limit'] == 600

        s3 = abyss_stage_metadata(AbyssStage.find(101001))
        assert s3['is_dual_team'] and s3['teams'] == 2 and len(s3['rooms']) == 2
        assert s3['has_buff_choice']
        assert s3['rooms'][0]['buff_choices'] == (2101001, 2101002, 2101003)


class TestDualTeamSetup:
    def _make_abyss(self):
        abyss = Abyss(
            config=Config('template', task='Abyss'),
            device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)),
        )
        abyss.config.Abyss.Preset = 1
        abyss.config.Abyss.SecondPreset = 2
        abyss.config.Abyss.Teams = "preset"
        abyss.device.screenshot = lambda: abyss.device.image
        return abyss

    def test_team_slots_areas(self):
        abyss = self._make_abyss()
        assert abyss.abyss_team_slots_area(1, teams=1) == TEAM_SLOTS
        assert abyss.abyss_team_slots_area(1, teams=2) == TEAM_SLOTS_DUAL[0]
        assert abyss.abyss_team_slots_area(2, teams=2) == TEAM_SLOTS_DUAL[1]

    def test_auto_teams_set_both_while_one_is_empty(self, monkeypatch):
        abyss = self._make_abyss()
        abyss.config.Abyss.Teams = 'auto'
        calls = []
        monkeypatch.setattr(abyss, 'abyss_team_fill',
                            lambda preset, team_index=1, teams=1, force=False, **kw: calls.append(
                                (preset, team_index, force)) or True)
        empty = {1: 0, 2: 3}
        monkeypatch.setattr(abyss, 'abyss_team_empty_count', lambda team_index=1, teams=1: empty[team_index])
        # 恒溯 II: room 1 recommends earth / water, room 2 thunder (末音)
        stage2 = AbyssStage.find(20002)
        abyss.abyss_pair = (4, 3)
        abyss.abyss_pair_names = (('源千代', '兰香子', '星临者'), ('末音', '涂山小玉', '莉莉'))
        assert abyss.abyss_teams_fill(stage2) is True
        assert calls == [(4, 1, True), (3, 2, True)]
        # Both set in this order already: kept
        calls.clear()
        empty[2] = 0
        assert abyss.abyss_teams_fill(stage2) is True
        assert calls == []
        # 恒溯 III: room 1 recommends wind, the wind team goes there
        stage3 = AbyssStage.find(20003)
        assert abyss.abyss_teams_fill(stage3) is True
        assert calls == [(3, 1, True), (4, 2, True)]
        # 恒溯 IV (light | water): neither team fits better, the teams on the stage stay
        calls.clear()
        assert abyss.abyss_teams_fill(AbyssStage.find(20004)) is True
        assert calls == []
        # A new run sets both on its first stage, even when both have members
        abyss.abyss_pair_applied = None
        assert abyss.abyss_teams_fill(stage3) is True
        assert calls == [(3, 1, True), (4, 2, True)]

    def test_auto_without_a_plan_goes_as_presets(self, monkeypatch):
        # Teams=auto on an account where TeamSet never planned the squads: the teams of the stage, empty ones from
        # Abyss.Preset / Abyss.SecondPreset, nothing forced
        abyss = self._make_abyss()
        abyss.config.Abyss.Teams = 'auto'
        abyss.abyss_pair = None
        empty = {1: 3, 2: 3}
        calls = []

        def fill(preset, team_index=1, teams=1, force=False, **kw):
            if empty[team_index] == 3 or force:
                calls.append((preset, team_index, force))
                empty[team_index] = 0
            return True

        monkeypatch.setattr(abyss, 'abyss_team_fill', fill)
        monkeypatch.setattr(abyss, 'abyss_team_empty_count', lambda team_index=1, teams=1: empty[team_index])
        stage2 = AbyssStage.find(20002)
        assert abyss.abyss_teams_fill(stage2) is True
        assert calls == [(1, 1, False), (2, 2, False)]
        # Team 1 set by the player, team 2 empty: only team 2
        calls.clear()
        empty.update({1: 1, 2: 3})
        assert abyss.abyss_teams_fill(stage2) is True
        assert calls == [(2, 2, False)]
        # Both full: kept
        calls.clear()
        empty.update({1: 0, 2: 0})
        assert abyss.abyss_teams_fill(stage2) is True
        assert calls == []
        assert abyss.abyss_pair_applied is None

    def test_auto_plans_two_teams_only_after_teamset(self, monkeypatch):
        from tasks.tool import team as team_module
        abyss = self._make_abyss()
        planned = {'planned': []}
        monkeypatch.setattr(team_module, 'team_file', lambda name: MagicMock(load=lambda: planned))
        assert abyss.abyss_pair_wanted() is False
        planned['planned'] = [['涂山小玉', '米砂', '枫糖'], ['末音', '兰香子', '莉莉']]
        assert abyss.abyss_pair_wanted() is True
        # A preview of TeamSet (DryRun) saves no squads, the combat preset is not APC's yet
        monkeypatch.setattr(abyss.config, 'cross_get', lambda task, group, arg, default=None: arg == 'DryRun')
        assert abyss.abyss_pair_wanted() is False

    def test_dual_team_fills_preset_and_second_preset_only_when_empty(self, monkeypatch):
        abyss = self._make_abyss()
        stage2 = AbyssStage.find(20001)
        events = []

        # Track empty counts per team: both start empty (3), preset application fills them to 0
        empty_state = {1: 3, 2: 3}
        selected_team = {'cur': 1}
        preset_open = {'open': False}

        monkeypatch.setattr(abyss, 'abyss_team_empty_count', lambda team_index=1, teams=1: empty_state[team_index])

        def fake_select(team_index, teams=2, skip_first_screenshot=True):
            selected_team['cur'] = team_index
            events.append(('select', team_index))
            return True

        monkeypatch.setattr(abyss, 'abyss_team_select', fake_select)
        monkeypatch.setattr(
            abyss, 'appear',
            lambda asset, **kw: (preset_open['open'] if asset is ABYSS_PRESET_CHECK else not preset_open['open']),
        )

        def fake_appear_click(asset, **kw):
            if asset is ABYSS_PRESET and not preset_open['open']:
                preset_open['open'] = True
                events.append(('open_preset', selected_team['cur']))
                return True
            if preset_open['open'] and asset is not ABYSS_PRESET:
                preset_open['open'] = False
                events.append(('close_preset', selected_team['cur']))
                return True
            return False

        monkeypatch.setattr(abyss, 'appear_then_click', fake_appear_click)

        # Fake preset OCR returning rows 01 and 02
        class _FakeBox:
            def __init__(self, text, y):
                self.ocr_text = text
                self.box = (50, y, 100, y + 20)

        class _FakeOcr:
            def __init__(self, *a, **kw):
                pass

            def detect_and_ocr(self, img):
                return [_FakeBox('01 /DETAIL', 130), _FakeBox('02 /DETAIL', 280)]

        monkeypatch.setattr(abyss_module, 'Ocr', _FakeOcr)

        def fake_click(btn):
            events.append(('click', btn.name, selected_team['cur']))
            if btn.name.startswith('ABYSS_PRESET_'):
                empty_state[selected_team['cur']] = 0

        abyss.device.click = fake_click

        assert abyss.abyss_teams_fill(stage2) is True
        assert ('select', 1) in events
        assert ('click', 'ABYSS_PRESET_1', 1) in events
        assert ('select', 2) in events
        assert ('click', 'ABYSS_PRESET_2', 2) in events
        assert empty_state == {1: 0, 2: 0}

    def test_never_overwrites_user_customized_team(self, monkeypatch):
        abyss = self._make_abyss()
        stage2 = AbyssStage.find(20001)
        filled_calls = []

        # Case 1: Team 1 customized (1 empty = 2 members set), Team 2 empty (3 empty)
        empty_state = {1: 1, 2: 3}
        monkeypatch.setattr(abyss, 'abyss_team_empty_count', lambda team_index=1, teams=1: empty_state[team_index])
        monkeypatch.setattr(abyss, 'abyss_team_select', lambda team_index, teams=2, skip_first_screenshot=True: True)

        def spy_appear_click(asset, **kw):
            filled_calls.append(asset.name)
            empty_state[2] = 0
            return True

        monkeypatch.setattr(abyss, 'appear', lambda asset, **kw: asset is ABYSS_START)
        monkeypatch.setattr(abyss, 'appear_then_click', spy_appear_click)

        assert abyss.abyss_teams_fill(stage2) is True
        # Only Team 2 opened ABYSS_PRESET; Team 1 was NEVER touched
        assert filled_calls == ['ABYSS_PRESET']

        # Case 2: Both teams customized (neither has 3 empty slots) -> ZERO clicks
        filled_calls.clear()
        empty_state = {1: 0, 2: 2}
        assert abyss.abyss_teams_fill(stage2) is True
        assert filled_calls == []

    @image('abyss/modes.webp')
    def test_modes_page_ocr_finds_all_three_modes(self, main: Abyss):
        for mode in (MODE_1, MODE_2, MODE_3):
            label = main.abyss_mode_label(mode)
            assert label is not None, f'Expected OCR label for {mode.cn}'


class TestDirectPassAndBuffChoice:
    def test_direct_pass_skip_rules_from_game_data(self):
        assert abyss_direct_pass_skip(MODE_3, 7) == 4
        assert abyss_direct_pass_skip(MODE_3, 6) == 3
        assert abyss_direct_pass_skip(MODE_3, 5) == 0
        assert abyss_direct_pass_skip(MODE_1, 7) == 0
        assert abyss_direct_pass_skip(MODE_2, 7) == 0

    def test_direct_pass_floor_recognition(self):
        stages = abyss_mode_stages(MODE_3, now=SEASON_1_NOW)
        # 4 floors skipped (I-IV 3-starred, V open 0-star, VI-VII locked)
        cards_4 = {
            1: AbyssCard(1, (0, 0, 0, 0), locked=False, stars=3),
            2: AbyssCard(2, (0, 0, 0, 0), locked=False, stars=3),
            3: AbyssCard(3, (0, 0, 0, 0), locked=False, stars=3),
            4: AbyssCard(4, (0, 0, 0, 0), locked=False, stars=3),
            5: AbyssCard(5, (0, 0, 0, 0), locked=False, stars=0),
            6: AbyssCard(6, (0, 0, 0, 0), locked=True, stars=0),
            7: AbyssCard(7, (0, 0, 0, 0), locked=True, stars=0),
        }
        assert abyss_direct_pass_floors(cards_4, stages, MODE_3) == [1, 2, 3, 4]
        assert abyss_direct_pass_floors(cards_4, abyss_mode_stages(MODE_1), MODE_1) == []

        # 3 floors skipped (I-III 3-starred, IV open 0-star)
        cards_3 = dict(cards_4)
        cards_3[4] = AbyssCard(4, (0, 0, 0, 0), locked=False, stars=0)
        cards_3[5] = AbyssCard(5, (0, 0, 0, 0), locked=True, stars=0)
        assert abyss_direct_pass_floors(cards_3, stages, MODE_3) == [1, 2, 3]

    def test_mode3_direct_pass_run_starts_at_stage_5(self, monkeypatch):
        stub = _prepare_stub(
            DualTeamStubAbyss(
                mode_stars={3: [3, 3, 3, 3, 0, None, None]},
                mode_results={3: {5: 3, 6: 3, 7: 0}},
                now=SEASON_1_NOW,
            ),
            monkeypatch,
        )
        res = stub.abyss_mode_run(MODE_3, now=SEASON_1_NOW)
        assert res['entered'] is True
        assert res['skipped_floors'] == [1, 2, 3, 4]
        # Skipped I-IV completely; fought V, VI, then lost VII
        assert stub.fights == [(3, 5, 3), (3, 6, 3), (3, 7, 0)]
        # Dual-team fills used Preset=1 for Team 1 and SecondPreset=2 for Team 2 on every stage
        assert stub.team_fills[:2] == [(3, 5, 1, 2, 1), (3, 5, 2, 2, 2)]
        # Buff choices were planned for both rooms of each Mode 3 stage
        assert len(stub.buff_hooks) == 6

    def test_buff_choice_selection_and_ui_hook(self, monkeypatch):
        s1 = AbyssStage.find(10001)
        assert abyss_pick_buff(s1, room_index=0) is None

        s3 = AbyssStage.find(101001)
        picked = abyss_pick_buff(s3, room_index=0)
        assert isinstance(picked, AbyssBuff)
        assert picked.id in s3.rooms[0].buff_choices

        # UI click hook selects matching buff card and confirms
        abyss = Abyss(
            config=Config('template', task='Abyss'),
            device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)),
        )
        clicks = []
        abyss.device.click = lambda btn: clicks.append(btn.name)

        class _FakeResult:
            def __init__(self, text):
                self.ocr_text = text
                self.button = MagicMock(name=f'BUFF_{text}')
                self.button.name = f'BUFF_{text}'

        class _FakeOcr:
            def __init__(self, *a, **kw):
                pass

            def detect_and_ocr(self, img):
                return [_FakeResult(picked.cn)]

        monkeypatch.setattr(abyss_module, 'Ocr', _FakeOcr)
        chosen = abyss.abyss_buff_choose(s3, room_index=0, click=True)
        assert chosen == picked
        assert clicks == [f'BUFF_{picked.cn}', 'ABYSS_BUFF_CONFIRM']


class TestMultiModeAndRoomTransition:
    def test_room_index_parse_and_transition_resets_team_learner(self, monkeypatch):
        assert parse_abyss_room_index('塑流圜影V 第1间') == 0
        assert parse_abyss_room_index('恒溯圜影I 第2间') == 1
        assert parse_abyss_room_index('挑战目标') is None

        abyss = Abyss(
            config=Config('template', task='Abyss'),
            device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)),
        )
        stage = AbyssStage.find(20001)
        abyss._abyss_stage = stage
        abyss._abyss_room_index = 0
        abyss.combat_enemies = stage.rooms[0].enemy_elements
        abyss.combat_manual = True
        reset_calls = []
        monkeypatch.setattr(
            abyss, 'control_reset',
            lambda keep_team=False, record_ocr=None: reset_calls.append(keep_team),
        )

        # Simulate loading gap (hud=False) followed by Room 2 HUD returning
        abyss.combat_progress_update(hud=False)
        monkeypatch.setattr(abyss, 'abyss_room_index', lambda: 1)
        abyss.combat_progress_update(hud=True)

        assert abyss._abyss_room_index == 1
        assert abyss.combat_enemies == stage.rooms[1].enemy_elements
        assert reset_calls == [False]  # TeamLearner reset cleanly for Team 2!

    def test_run_progresses_across_all_three_modes_when_unlocked(self, monkeypatch):
        stub = _prepare_stub(
            DualTeamStubAbyss(
                mode_stars={
                    1: [3, 3, 3, 3, 3, 3, 3],
                    2: [3, 3, 3, 3, 3, 3, 0],
                    3: [3, 3, 3, 3, 0, None, None],
                },
                mode_results={
                    2: {7: 3},
                    3: {5: 3, 6: 3, 7: 3},
                },
                now=SEASON_1_NOW,
            ),
            monkeypatch,
        )
        stub.run()
        assert stub.entered_modes == [1, 2, 3]
        assert stub.fights == [(2, 7, 3), (3, 5, 3), (3, 6, 3), (3, 7, 3)]
        # Mode 1 dashboard AbyssStars remains 21 (never overwritten to 0 by Mode 2/3)
        assert stub.config.AbyssStars.Value == 21

    @staticmethod
    def _auto_run(monkeypatch, planned):
        from tasks.tool import team as team_module
        stub = _prepare_stub(
            DualTeamStubAbyss(
                mode_stars={1: [3] * 7, 2: [3, 3, 3, 3, 3, 3, 0]},
                mode_results={2: {7: 3}},
                now=OFF_SEASON_NOW,
            ),
            monkeypatch,
        )
        stub.config.Abyss.Teams = 'auto'
        monkeypatch.setattr(team_module, 'team_planned', lambda name: planned)
        plans = []

        def plan():
            plans.append(1)
            stub.abyss_pair = (4, 3)
            stub.abyss_pair_names = (('源千代', '兰香子', '星临者'), ('末音', '涂山小玉', '莉莉'))
            return True

        monkeypatch.setattr(stub, 'abyss_pair_plan', plan)
        monkeypatch.setattr(stub, 'abyss_team_empty_count', lambda team_index=1, teams=1: 3)
        stub.run()
        return stub, plans

    def test_run_auto_without_teamset_fights_with_presets(self, monkeypatch):
        stub, plans = self._auto_run(monkeypatch, planned=False)
        assert plans == []
        assert stub.fights == [(2, 7, 3)]
        assert stub.team_fills == [(2, 7, 1, 2, 1), (2, 7, 2, 2, 2)]

    def test_run_auto_with_teamset_plans_two_teams(self, monkeypatch):
        stub, plans = self._auto_run(monkeypatch, planned=True)
        assert plans == [1]
        assert stub.fights == [(2, 7, 3)]
        # 恒溯 VII: room 1 recommends wind, the wind team (preset 03) goes there
        assert [fill[-1] for fill in stub.team_fills] == [3, 4]

    def test_run_stops_after_mode1_when_stage_7_not_cleared(self, monkeypatch):
        stub = _prepare_stub(
            DualTeamStubAbyss(
                mode_stars={
                    1: [3, 3, 3, 3, 2, 2, 0],
                    2: [0, None, None, None, None, None, None],
                    3: [0, None, None, None, None, None, None],
                },
                mode_results={1: {7: 0}},
                now=SEASON_1_NOW,
            ),
            monkeypatch,
        )
        stub.run()
        assert stub.entered_modes == [1]
        # VII lost, then the star retries of V and VI: three fights without a gain end the day
        assert stub.fights == [(1, 7, 0), (1, 5, 0), (1, 6, 0)]
        assert stub.config.AbyssLossesToday.Value == 3

    def test_run_skips_mode3_during_off_season(self, monkeypatch):
        stub = _prepare_stub(
            DualTeamStubAbyss(
                mode_stars={
                    1: [3] * 7,
                    2: [3] * 7,
                },
                mode_results={},
                now=OFF_SEASON_NOW,
            ),
            monkeypatch,
        )
        stub.run()
        assert stub.entered_modes == [1, 2]
        assert stub.abyss_mode_run(MODE_3, now=OFF_SEASON_NOW)['reason'] == 'inactive'
