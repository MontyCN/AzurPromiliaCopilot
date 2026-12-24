"""Unit tests for all 27 open-world minigame solver types and the T07/14/16/18/24/35/41 engines."""
import numpy as np
import pytest

from tasks.explore.minigames import solvers_extra as mg33
from tasks.explore.minigames.data import load_minigames, minigame_specs
from tasks.explore.minigames.runner import MINIGAME_EASY_TO_HARD_TIERS, WorldMinigames


def test_all_27_minigame_types_have_registered_solvers():
    raw = load_minigames()
    all_types = sorted(int(k) for k in raw['type_summary'])
    assert len(all_types) == 27
    wm = WorldMinigames.__new__(WorldMinigames)
    for ptype in all_types:
        assert wm.solver_for_type(ptype) is not None, f'Missing solver for type T{ptype:02d}'
    tiered = sorted(t for tier in MINIGAME_EASY_TO_HARD_TIERS for t in tier)
    assert tiered == all_types


def test_t14_hamiltonian_visits_all_27_states_without_repeat():
    seq = mg33.T14_PILLAR_HAMILTONIAN
    assert len(seq) == 26
    state = [0, 0, 0]
    seen = {tuple(state)}
    for ring_idx in seq:
        assert ring_idx in (0, 1, 2)
        state[ring_idx] = (state[ring_idx] + 1) % 3
        seen.add(tuple(state))
    assert len(seen) == 27

    t14_specs = minigame_specs(types=[14])
    assert len(t14_specs) == 7
    for sp in t14_specs:
        cids = mg33.parse_t14_child_ids(sp)
        assert len(cids) == 3
        for cid in cids:
            cspec = mg33.child_playable_spec(sp, cid)
            assert cspec is not None and cspec.id == cid


def test_t07_and_t16_predictive_drop_lead_and_carrier_tracking():
    t07_specs = minigame_specs(types=[7])
    assert len(t07_specs) == 1 and t07_specs[0].parsed_params().get('IsActiveJenga') == '1'

    img0 = np.full((720, 1280, 3), 40, dtype=np.uint8)
    img1 = img0.copy()
    img0[140:210, 560:590] = (210, 180, 110)
    img1[140:210, 585:615] = (210, 180, 110)
    cx = mg33.detect_t16_carrier_x(img0, img1)
    assert cx is not None and 565 <= cx <= 610

    assert mg33.should_drop_t16_block([(0.0, 575.0), (0.10, 600.0)], x_tower=640.0, lead_s=0.16, tol_px=15.0)
    assert not mg33.should_drop_t16_block([(0.0, 635.0), (0.10, 660.0)], x_tower=640.0, lead_s=0.16, tol_px=15.0)


def test_t18_music_chart_resolution_and_chord_grouping():
    music_db = load_minigames()['music']
    jenga_notes = mg33.resolve_music_chart(music_db, 'Jenga_BPM102')
    assert len(jenga_notes) == 66
    beat_notes = mg33.resolve_music_chart(music_db, 'P3_BeatGame_T_115')
    assert len(beat_notes) == 75

    chords = mg33.group_music_chords([
        (1.000, 1, 0.0),
        (1.020, 2, 0.0),
        (2.500, 3, 0.8),
    ])
    assert len(chords) == 2
    assert chords[0] == (1.0, True, True, 0.0)
    assert chords[1] == (2.5, True, True, 0.8)


def test_t24_yellow_patch_and_green_leaf_decoy_never_trigger_blind_attacks(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from assets.explore.asset import MG_CHALLENGE_CHECK, MG_EXIT
    from tasks.explore.minigames import runner
    from tasks.map.world.world import FAILED

    img = np.full((720, 1280, 3), 50, dtype=np.uint8)
    img[340:380, 460:500] = (245, 205, 80)
    img[345:375, 765:795] = (240, 200, 80)
    img[320:352, 758:802] = (70, 200, 65)
    spec = minigame_specs(types=[24])[0]
    sign = spec.object_world_pos(spec.objects_by_tag('entry')[0])
    ui = WorldMinigames.__new__(WorldMinigames)
    ui.device = SimpleNamespace(click=Mock(), image=img)
    ui.loop = lambda **kw: range(4)
    ui._mg_dismount = Mock()
    ui._mg_move_to = Mock(return_value=True)
    ui._mg_diag = Mock()
    ui._mg_claim_all_rewards = Mock()
    ui.is_in_main = lambda: True
    ui.is_field_combat = lambda: False
    ui.field_special_kibo = lambda: None
    ui.field_kibo_plates = lambda: []
    ui.minimap = SimpleNamespace(update=lambda *a, **k: SimpleNamespace(
        position=sign[:2], similarity=.96, inlier=.67))
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **kw: ('阅读', 'sign'))
    for hud in (False, True):
        ui.appear = lambda b: hud and b in (MG_CHALLENGE_CHECK, MG_EXIT)
        assert ui.solve_t24_pot_whack_wumi(spec) == FAILED
        ui.device.click.assert_called_once_with('sign')
        ui.device.click.reset_mock()
    ui._mg_diag.assert_called_once_with(spec, 'mole_hud')
    ui._mg_claim_all_rewards.assert_not_called()


def test_t35_lianliankan_two_bend_and_outer_border_solver():
    grid = [
        [1, 2, 3, 1],
        [4, 5, 5, 4],
        [2, 3, 0, 0],
    ]
    moves = mg33.solve_lianliankan_board(grid)
    assert len(moves) == 5

    t35_specs = minigame_specs(types=[35])
    assert len(t35_specs) == 5
    dims = {(s.id, int(s.parsed_params()['boardWidth']), int(s.parsed_params()['boardHeight'])) for s in t35_specs}
    assert (20280, 11, 8) in dims


def test_t41_white_sheep_detector_rejects_brown_distractors():
    img = np.full((720, 1280, 3), (75, 115, 65), dtype=np.uint8)
    img[335:365, 482:518] = (242, 244, 240)
    img[330:370, 740:780] = (145, 95, 55)
    img[330:370, 880:920] = (135, 138, 142)

    hits = mg33.detect_t41_white_sheep_blobs(img)
    assert len(hits) == 1
    assert abs(hits[0][0] - 500) <= 4 and abs(hits[0][1] - 350) <= 4


def test_mg_open_chest_at_never_falsely_marks_done_when_indicator_present(monkeypatch):
    from types import SimpleNamespace
    from tasks.chest.indicator import ChestIndicator
    from tasks.map.world.world import DONE, FAILED

    spec = minigame_specs(types=[12])[0]
    wm = WorldMinigames.__new__(WorldMinigames)
    wm.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
    wm.minimap = SimpleNamespace(position=(spec.pos[0], spec.pos[1]))
    wm._mg_move_to = lambda *a, **kw: True
    wm._mg_dismount = lambda: None
    wm.interact_until_gone = lambda *a, **kw: False
    wm.harvest_nearby_chests = lambda **kw: 0
    wm.interact_row = lambda *a, **kw: None

    # Unopened chest indicator right overhead -> delegates to chest_open (never false DONE!)
    monkeypatch.setattr(
        'tasks.chest.indicator.chest_indicators',
        lambda _: [ChestIndicator((640, 137), 8, 'up')],
    )
    delegated = []
    wm.chest_open = lambda stop: delegated.append(stop.target.height) or FAILED
    assert wm._mg_open_chest_at(spec, spec.pos) == FAILED
    assert delegated == [spec.pos[2]]

    wm.chest_open = lambda stop: DONE
    assert wm._mg_open_chest_at(spec, spec.pos) == FAILED

    def verified_open(stop):
        wm.chest_count += 1
        return DONE

    wm.chest_open = verified_open
    assert wm._mg_open_chest_at(spec, spec.pos) == DONE
    assert wm.chest_count == 1

    # Zero chest indicator and zero chest prompt at spot (unspawned reward chest!) -> MUST return FAILED, never DONE
    monkeypatch.setattr('tasks.chest.indicator.chest_indicators', lambda _: [])
    assert wm._mg_open_chest_at(spec, spec.pos) == FAILED


def test_t06_wind_chime_runs_on_foot_up_hillside_and_rejects_unopened_chest(monkeypatch):
    from types import SimpleNamespace
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.world.world import DONE, FAILED

    spec = minigame_spec(10169)
    assert spec is not None and spec.type == 6

    wm = WorldMinigames.__new__(WorldMinigames)
    clicked = []
    moves = []
    wm.device = SimpleNamespace(
        image=np.zeros((720, 1280, 3), dtype=np.uint8),
        click=lambda btn: clicked.append(getattr(btn, 'name', str(btn))),
    )
    wm.minimap = SimpleNamespace(position=(spec.pos[0], spec.pos[1]))
    wm._mg_dismount = lambda: None
    wm._mg_settle = lambda _s=1.0: None
    wm._mg_trigger_prompt = lambda *_a, **_kw: None
    wm._mg_is_challenge_hud = lambda: True
    wm._aim_at_puzzle_target = lambda *_a, **_kw: clicked.append('aim_kibo')
    wm._mg_target_above_ground = lambda *_a, **_kw: 0.25
    wm.is_in_main = lambda: True
    wm._mg_move_to = lambda _p, pos, allow_fly=True, **_kw: moves.append((pos, allow_fly)) or True
    wm.interact_until_gone = lambda *_a, **_kw: False
    wm.harvest_nearby_chests = lambda **_kw: 0
    monkeypatch.setattr('tasks.chest.indicator.chest_indicators', lambda _: [])

    # Unspawned 50030 chest must return FAILED (never false-positive DONE!)
    assert wm.solve_t06_wind_chime(spec) == FAILED
    assert 'aim_kibo' in clicked
    assert 'FIGHT_KIBO' in clicked
    # Hillside trail (`above_ground=0.25m`) runs every node including 6021400 `des` on foot (`allow_fly=False`)
    assert all(not fly for _pos, fly in moves[:-1])

    # When 50030 chest spawns and opens, returns DONE and increments chest_count
    wm.interact_until_gone = lambda *_a, **_kw: True
    assert wm.solve_t06_wind_chime(spec) == DONE
    assert wm.chest_count == 1


@pytest.mark.usefixtures('slow_looks')
def test_t02_clicks_challenge_start_drawer_and_never_enters_goto_on_unclosed_modal(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from tasks.base import popup as popup_mod
    from tasks.explore.minigames import race
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.world.world import DONE, FAILED

    spec = minigame_spec(10053)
    assert spec is not None and spec.type == 2

    wm = WorldMinigames.__new__(WorldMinigames)
    clicked = []
    state = {'in_main': True, 'drawer': False}
    wm.device = SimpleNamespace(
        image=np.zeros((720, 1280, 3), dtype=np.uint8),
        click=lambda btn: (
            clicked.append(btn.name),
            state.__setitem__('in_main', True) if btn.name == 'MINIGAME_START_BUTTON' else None,
        ),
        screenshot=lambda: None,
        stuck_record_clear=lambda: None,
    )
    wm.minimap = SimpleNamespace(position=(spec.pos[0], spec.pos[1]), set_plane=lambda *_a, **_kw: None)
    wm.is_in_main = lambda: state['in_main']
    wm.appear = lambda _btn: False
    wm._mg_settle = lambda _s=1.0: None
    wm._mg_dismount = lambda: None
    wm.camera_set = lambda *_a, **_kw: None
    wm.mount_set = lambda val: clicked.append(f'mount_{val}') or True
    wm._mg_safe_exit = lambda: clicked.append('safe_exit') or True
    wm._mg_claim_all_rewards = lambda _sp, require_chest=True: DONE
    wm.collectible_flight_enabled = lambda _p: False
    wm.goto_no_chest_detour = lambda _wp: True
    points = [spec.object_world_pos(o)[:2] for o in spec.objects_by_tag('point')]
    wm.loop = lambda **kw: range(20)
    wm._mg_is_challenge_hud = lambda: 'MINIGAME_START_BUTTON' in clicked and bool(points)
    wm.minimap.update = lambda *_a, **_kw: SimpleNamespace(
        position=points.pop(0) if 'mount_True' in clicked else spec.pos[:2], camera=30,
        similarity=.95, inlier=.8, local=True
    )
    wm.device.screenshot_interval_set = lambda *_a: None
    wm.is_mounted = lambda: 'mount_True' in clicked
    wm.match_white = lambda *a, **kw: False
    wm.joystick = nullcontext(SimpleNamespace(steer=lambda *a, **kw: None))

    def _fake_trigger(_sp, keywords=(), wait_s=3.5):
        state['in_main'] = False
        state['drawer'] = True
        return '坐骑挑战'

    wm._mg_trigger_prompt = _fake_trigger
    monkeypatch.setattr(popup_mod.OCR_MINIGAME_REWARD, 'ocr_single_line', lambda _img: '奖动条30s内收')
    monkeypatch.setattr(popup_mod.OCR_MINIGAME_START, 'ocr_single_line', lambda _img: '开始')
    monkeypatch.setattr(race.OCR_SEEDS, 'ocr_single_line', lambda _: (13 - len(points), len(points), 13))

    # Case 1: Drawer opens -> clicks MINIGAME_START_BUTTON -> returns to main HUD -> mounts & finishes race!
    assert wm.solve_t02_mount_race(spec) == DONE
    assert 'MINIGAME_START_BUTTON' in clicked
    assert 'mount_True' in clicked

    # Case 2: Unrecognized blocking overlay stays open -> exits safely with FAILED instead of 60s GameStuckError!
    clicked.clear()
    monkeypatch.setattr(popup_mod.OCR_MINIGAME_REWARD, 'ocr_single_line', lambda _img: '')
    monkeypatch.setattr(popup_mod.OCR_MINIGAME_START, 'ocr_single_line', lambda _img: '')
    assert wm.solve_t02_mount_race(spec) == FAILED
    assert 'safe_exit' in clicked
    assert 'mount_True' not in clicked


def test_t29_rejects_an_egg_even_when_it_is_the_only_named_interaction(monkeypatch):
    from types import SimpleNamespace
    from tasks.explore.minigames.runner import OCR_MG_INTERACT
    from tasks.explore.minigames.stronghold import _treasure_row

    question = SimpleNamespace(ocr_text='???', center=(810, 364), button='treasure')
    egg = SimpleNamespace(ocr_text='神秘的蛋??', center=(820, 364), button='egg')
    for rows in ([egg], [question, egg], [egg, question], []):
        monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda image, value=rows: value)
        assert _treasure_row(None) is None
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda image: [question])
    assert _treasure_row(None) == (124, 'treasure')


def test_collect_minigame_verifies_chestless_minimap_icon_and_suppresses_fly_shortcut():
    from types import SimpleNamespace
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.route.planner import RouteStop
    from tasks.map.route.target import RouteTarget
    from tasks.map.world.world import DONE, FAILED

    spec = minigame_spec(62097)
    assert spec is not None and spec.type == 38
    tgt = RouteTarget(
        position=(spec.pos[0], spec.pos[1]),
        kind='minigame',
        object_id=9462097,
        spawner=38,
        plane=spec.plane,
        height=spec.pos[2],
        region=spec.region,
        ref=spec.id,
    )
    stop = RouteStop(position=tgt.position, kind='minigame', target=tgt)

    wm = WorldMinigames.__new__(WorldMinigames)
    wm.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
    wm.minimap = SimpleNamespace(position=(spec.pos[0] + 1.0, spec.pos[1] + 1.0))
    wm.chest_count = 0
    wm.is_in_main = lambda: True
    wm.solver_for_type = lambda _t: (lambda _sp: DONE)

    # With no reward, an unreadable marker cannot prove a clear. Stats must follow the final outcome.
    outcomes = []
    wm._mg_stats_record = lambda spec, res: outcomes.append(res)
    wm._verify_minimap_icon_cleared = lambda s: (s is stop) and False
    assert wm.collect_minigame(stop) == FAILED
    wm._verify_minimap_icon_cleared = lambda s: True if s is stop else False
    assert wm.collect_minigame(stop) == DONE
    wm._verify_minimap_icon_cleared = lambda s: None
    assert wm.collect_minigame(stop) == FAILED
    assert outcomes == [FAILED, DONE, FAILED]

    # 2. `_mg_move_to(..., allow_fly=False, speed='run')` disables `NAV_FLY` during `goto_no_chest_detour`
    #    and bypasses slow `speed='walk'` `_nudge_goto` on 4..8m flower-trail sprints.
    wm.NAV_FLY = True
    wm.nav_flying = False
    wm._mg_target_above_ground = lambda *_a: 0.0
    wm.collectible_flight_enabled = lambda _p: True
    seen_nav_fly = []
    nudge_called = []
    wm._nudge_goto = lambda wp: (nudge_called.append(wp) or True)
    wm.goto_no_chest_detour = lambda wp: (seen_nav_fly.append((wm.NAV_FLY, wp.speed)) or True)
    wm.minimap.position = (0.0, 0.0)
    assert wm._mg_move_to(100000, (6.5, 0.0, 100.0), threshold=1.0, allow_fly=False, speed='run') is True
    assert nudge_called == []
    assert seen_nav_fly == [(False, 'run')]
    assert wm.NAV_FLY is True


def test_t06_wind_chime_kibo_trigger_and_runner_method_signatures():
    import ast
    import inspect
    from pathlib import Path
    from types import SimpleNamespace
    from tasks.combat.field import FIGHT_KIBO
    from tasks.explore.minigames import runner as runner_mod
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.world.world import DONE

    # 1. Static AST signature audit across every `self.<method>(...)` call in `tasks/explore/minigames/runner.py`.
    src = Path(runner_mod.__file__).read_text(encoding='utf-8')
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id == 'self':
                mname = node.func.attr
                fn = getattr(WorldMinigames, mname, None)
                assert fn is not None, f'Missing method on WorldMinigames at line {node.lineno}: self.{mname}'
                sig = inspect.signature(fn)
                has_star = any(isinstance(a, ast.Starred) for a in node.args)
                has_dstar = any(k.arg is None for k in node.keywords)
                if not has_star and not has_dstar:
                    pos_args = [object()] + [object() for _ in node.args]
                    kw_args = {k.arg: object() for k in node.keywords if k.arg is not None}
                    sig.bind(*pos_args, **kw_args)

    # 2. `solve_t06_wind_chime` (`pl=10169`) summons follower, aims 1-arg `stop` at `6021220`, clicks `FIGHT_KIBO`,
    #    and sprints the full `flc`/`des` flower trail without `TypeError`.
    spec = minigame_spec(10169)
    assert spec is not None and spec.type == 6
    wm = WorldMinigames.__new__(WorldMinigames)
    clicked = []
    aimed = []
    wm.device = SimpleNamespace(
        image=np.zeros((720, 1280, 3), dtype=np.uint8),
        click=lambda btn: clicked.append(btn),
    )
    wm._mg_dismount = lambda: None
    wm.follower_set = lambda state: clicked.append(('follower', state))
    wm._mg_move_to = lambda *_a, **_kw: True
    wm._mg_trigger_prompt = lambda *_a, **_kw: None
    wm._mg_is_challenge_hud = lambda: True
    wm._aim_at_puzzle_target = lambda stop: aimed.append(stop.position)
    wm._mg_settle = lambda _s=1.0: None
    wm.is_in_main = lambda: True
    wm._mg_target_above_ground = lambda *_a: 0.0
    wm._mg_claim_all_rewards = lambda _sp, require_chest=True: DONE

    assert wm.solve_t06_wind_chime(spec) == DONE
    assert ('follower', True) in clicked
    assert FIGHT_KIBO in clicked
    assert len(aimed) == 1


def test_t21_scenic_challenge_cycles_to_valid_18064_camera_and_verifies_close(monkeypatch):
    from types import SimpleNamespace
    from tasks.explore.minigames import runner as runner_mod
    from tasks.explore.minigames.data import _all_specs_index, minigame_spec
    from tasks.map.world.world import DONE, FAILED

    # 1. Every single T21 instance in `minigames.json` selects a valid `18064` camera (never `18060` slot 1).
    _by_plane, by_id = _all_specs_index()
    t21_specs = [s for s in by_id.values() if s.type == 21]
    assert len(t21_specs) == 10
    for s in t21_specs:
        cams = [o for o in s.objects if o.tag == '1' or o.spawner in (18060, 18064)]
        valid = runner_mod.t21_valid_camera_indices(s)
        assert valid, f'PL={s.id} returned empty camera indices'
        for idx1 in valid:
            assert cams[idx1 - 1].spawner == 18064, f'PL={s.id} chose invalid camera slot {idx1}'

    # 2. `PL=10149` has cameras `[18060, 18060, 18064]` -> switches 1 -> 2 -> 3 (`2x SCENIC_VIEW_NEXT`),
    #    snaps `SCENIC_SHUTTER`, closes `pagePhotoPreview`, and verifies `pagePhotographPlayable` auto-closed.
    spec = minigame_spec(10149)
    assert spec is not None and runner_mod.t21_valid_camera_indices(spec) == [3]

    state = {'view': 1, 'in_main': False, 'preview': False, 'viewfinder': True}
    clicks = []
    wm = WorldMinigames.__new__(WorldMinigames)
    wm.device = SimpleNamespace(
        image=np.zeros((720, 1280, 3), dtype=np.uint8),
        click=lambda btn: clicks.append(btn),
        drag=lambda p1, p2, name='': clicks.append((name, p1, p2)),
        key_back=lambda: None,
    )
    wm._mg_move_to = lambda *_a, **_kw: True
    wm._mg_dismount = lambda: None
    wm._mg_trigger_prompt = lambda *_a, **_kw: '开启挑战'
    wm._mg_dismiss_intro = lambda **_kw: None
    wm._mg_settle = lambda _s=1.0: None
    wm.loop = lambda timeout=9.0: iter([0])
    wm.is_in_main = lambda: state['in_main']
    wm._mg_claim_all_rewards = lambda _sp, require_chest=False: DONE
    wm._mg_safe_exit = lambda: state.__setitem__('in_main', True) or True

    def _on_click(btn):
        clicks.append(btn)
        if btn == runner_mod.SCENIC_VIEW_NEXT:
            state['view'] = (state['view'] % 3) + 1
        elif btn == runner_mod.SCENIC_SHUTTER:
            state['preview'] = True
            state['viewfinder'] = False

    wm.device.click = _on_click
    wm.appear = lambda asset: asset is runner_mod.MG_PHOTO_FOUND and state['view'] == 3
    monkeypatch.setattr(runner_mod, 'is_scenic_camera_shutter', lambda _img: state['viewfinder'])
    monkeypatch.setattr(
        runner_mod.OCR_SCENIC_VIEW,
        'ocr_single_line',
        lambda _img: f'视角0{state["view"]}' if state['viewfinder'] else '',
    )

    def _on_key_back():
        if state['preview']:
            state['preview'] = False
            if state['view'] == 3:
                # Valid 18064 target hit -> `ProtoPlayableEnd` closes `pagePhotographPlayable` back to `page_main`
                state['in_main'] = True
            else:
                state['viewfinder'] = True

    wm.device.key_back = _on_key_back
    assert wm.solve_t21_scenic_challenge(spec) == DONE
    assert clicks.count(runner_mod.SCENIC_VIEW_NEXT) == 2
    assert clicks.count(runner_mod.SCENIC_SHUTTER) == 1

    # 3. If `isInTarget` never locks on (`pagePhotographPlayable` stays open after closing preview), returns FAILED.
    state = {'view': 1, 'in_main': False, 'preview': False, 'viewfinder': True}
    wm.device.key_back = lambda: (
        state.__setitem__('preview', False),
        state.__setitem__('viewfinder', True),
    )
    assert wm.solve_t21_scenic_challenge(spec) == FAILED


def test_t17_sacred_chest_unseals_6021400_lock_and_rejects_zero_open_chest_shortcut(monkeypatch):
    from types import SimpleNamespace
    from tasks.chest.indicator import ChestIndicator
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.world.world import DONE, FAILED

    spec = minigame_spec(62056)
    assert spec is not None and spec.type == 17
    events = []
    wm = WorldMinigames.__new__(WorldMinigames)
    wm.chest_count = 0
    wm.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
    wm.minimap = SimpleNamespace(position=(spec.pos[0], spec.pos[1]))
    wm._mg_dismount = lambda: None
    wm._mg_move_to = lambda *_a, **_kw: True
    wm._mg_settle = lambda _s=1.0: None
    wm._mg_dismiss_intro = lambda **_kw: None
    wm.is_in_main = lambda: True
    wm.field_special_kibo = lambda: None
    wm._mg_trigger_prompt = lambda _sp, keywords=(), wait_s=5.0: (
        events.append(('lock', '调查' in tuple(keywords), wait_s)) or '调查'
    )
    wm.field_fight = lambda **_kw: (events.append('fight') or 'win')
    wm._mg_claim_all_rewards = lambda _sp, require_chest=True: (events.append('claim') or DONE)

    assert wm.solve_t17_sacred_chest(spec) == DONE
    assert events == [('lock', True, 5.0), 'fight', 'claim']

    # Real inherited `chest_open` returning DONE without incrementing `chest_count` (neighbor/opened-before shortcut)
    # must NOT be credited as a newly opened minigame reward chest.
    wm2 = WorldMinigames.__new__(WorldMinigames)
    wm2.chest_count = 0
    wm2.CHEST_ROW_WAIT = 0.5
    wm2.CHEST_TAPS = 1
    wm2.CHEST_RETAP = 0.5
    wm2.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
    wm2.minimap = SimpleNamespace(position=(spec.pos[0], spec.pos[1]))
    wm2._mg_move_to = lambda *_a, **_kw: True
    wm2._mg_dismount = lambda: None
    wm2.interact_until_gone = lambda *_a, **_kw: False
    wm2.harvest_nearby_chests = lambda **_kw: 0
    monkeypatch.setattr(
        'tasks.chest.indicator.chest_indicators',
        lambda _s: [ChestIndicator((1052, 388), 5, 'right')],
    )
    monkeypatch.setattr(WorldMinigames, 'chest_open', lambda self, _stop: DONE)
    assert wm2._mg_open_chest_at(spec, spec.pos) == FAILED
    assert wm2.chest_count == 0


def test_t06_and_t11_batch_continuous_sprint_and_elevated_platform_fly_guard():
    from types import SimpleNamespace
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.route.walk import load_walk
    from tasks.map.world.world import DONE

    # 1. Elevated platform T17 PL=62061 (215.18, -292.50, y=161.46) above y=144.3m ground reports >14m above_ground
    #    even though it has an upper NavMesh polygon, and `_mg_move_to` does not treat `['stuck']` as `True`.
    spec_t17 = minigame_spec(62061)
    assert spec_t17 is not None
    wm = WorldMinigames.__new__(WorldMinigames)
    wm.nav_walk = lambda plane=None: load_walk(100000)
    above = wm._mg_target_above_ground(100000, spec_t17.pos[0], spec_t17.pos[1], spec_t17.pos[2])
    assert above is not None and above > 14.0

    wm.device = SimpleNamespace(image=None)
    wm.minimap = SimpleNamespace(position=(212.8, -292.7))
    wm.nav_height = 144.4
    wm.collectible_flight_enabled = lambda _p: True
    wm._goto_fly = lambda *_a, **_kw: ['stuck']
    ground_calls = []
    wm.goto_no_chest_detour = lambda wp: (ground_calls.append(wp) or True)
    assert wm._mg_move_to(100000, spec_t17.pos, threshold=1.2, allow_fly=True) is True
    assert len(ground_calls) == 1

    # 2. T06 PL=10113 batches its 15 ground flower/destination checkpoints into one continuous multi-waypoint sprint
    #    and T11 PL=12072 follows its curved intermediate 30060 -> 6040730 checkpoints before claiming 50030.
    for pl_id, solver_name, min_batch in ((10113, 'solve_t06_wind_chime', 14), (12072, 'solve_t11_pointing_grass', 3)):
        sp = minigame_spec(pl_id)
        assert sp is not None
        runner = WorldMinigames.__new__(WorldMinigames)
        runner.device = SimpleNamespace(image=None, click=lambda *_a, **_kw: None)
        runner.minimap = SimpleNamespace(position=(sp.pos[0], sp.pos[1]))
        runner.NAV_FLY = True
        runner._mg_dismount = lambda: None
        runner._mg_settle = lambda _s=1.0: None
        runner._mg_trigger_prompt = lambda *_a, **_kw: None
        runner._mg_is_challenge_hud = lambda: True
        runner._mg_target_above_ground = lambda *_a, **_kw: 0.0
        runner._mg_move_to = lambda *_a, **_kw: True
        runner.is_in_main = lambda: True
        batches = []
        runner.goto_no_chest_detour = lambda wps: (batches.append(wps) or True)
        runner._mg_claim_all_rewards = lambda _sp, require_chest=True: DONE
        assert getattr(runner, solver_name)(sp) == DONE
        assert any(isinstance(b, list) and len(b) >= min_batch for b in batches)


def test_t11_does_not_follow_a_trail_when_the_grass_never_answered():
    from types import SimpleNamespace

    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.world.world import FAILED

    sp = minigame_spec(12072)
    runner = WorldMinigames.__new__(WorldMinigames)
    runner.device = SimpleNamespace(image=None, click=lambda *_a, **_kw: None)
    runner.NAV_FLY = True
    runner._mg_dismount = lambda: None
    runner._mg_settle = lambda _s=1.0: None
    runner._mg_trigger_prompt = lambda *_a, **_kw: None
    runner._mg_is_challenge_hud = lambda: False
    runner._mg_diag = lambda *_a, **_kw: None
    runner._t21_face_beam = lambda *_a, **_kw: None
    moves = []
    runner._mg_move_to = lambda *a, **kw: moves.append(a[1]) or True
    runner.is_in_main = lambda: True
    assert runner.solve_t11_pointing_grass(sp) == FAILED
    # Only the grass itself is visited (twice: approach and the closer retry), never the trail nodes.
    grass = sp.object_world_pos(sp.objects_by_spawner(6021150)[0])
    assert moves == [grass, grass]


def test_sacred_chest_hud_text_and_no_guardian_chamber_never_sprints_off_cliff():
    from types import SimpleNamespace
    from tasks.chest.chest import CHEST_INTERACTIONS
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.interact import interact_ocr
    from tasks.map.world.world import DONE

    # 1. `world_blueprint:300208` (`50040 神圣宝箱`) and `300200` (`木制宝箱`) map cleanly to `'开启宝箱'`
    ocr = interact_ocr(CHEST_INTERACTIONS)
    assert ocr.after_process('神圣宝箱') == '开启宝箱'
    assert ocr.after_process('木制宝箱') == '开启宝箱'

    # 2. When already standing ON TOP of an elevated T17 platform (`here_y == ty`), `_mg_move_to` does NOT re-trigger
    #    `_goto_fly` just because lower ground exists 17m below.
    spec_62061 = minigame_spec(62061)
    assert spec_62061 is not None
    wm_top = WorldMinigames.__new__(WorldMinigames)
    wm_top.device = SimpleNamespace(image=None)
    wm_top.minimap = SimpleNamespace(position=(spec_62061.pos[0], spec_62061.pos[1]))
    wm_top.nav_height = spec_62061.pos[2]
    fly_calls = []
    wm_top._goto_fly = lambda *_a, **_kw: (fly_calls.append(True) or ['arrive'])
    assert wm_top._mg_move_to(100000, spec_62061.pos, threshold=1.0, allow_fly=True) is True
    assert fly_calls == []

    # 3. In an unlocked chamber with 0 guardians (`PL=62056`), `solve_t17_sacred_chest` does NOT invoke inherited
    #    `field_fight` (preventing 25m `WALK_SPIRAL` sprints out of the chamber) and opens `50040` on foot.
    spec_62056 = minigame_spec(62056)
    assert spec_62056 is not None
    wm_ch = WorldMinigames.__new__(WorldMinigames)
    wm_ch.chest_count = 0
    wm_ch.device = SimpleNamespace(image=None)
    wm_ch.minimap = SimpleNamespace(position=(spec_62056.pos[0], spec_62056.pos[1]))
    wm_ch._mg_dismount = lambda: None
    wm_ch._mg_move_to = lambda *_a, **_kw: True
    wm_ch._mg_settle = lambda _s=1.0: None
    wm_ch._mg_dismiss_intro = lambda **_kw: None
    wm_ch.is_in_main = lambda: True
    wm_ch.field_special_kibo = lambda: None
    wm_ch._mg_trigger_prompt = lambda *_a, **_kw: '调查'
    wm_ch._mg_claim_all_rewards = lambda _sp, require_chest=True: DONE
    assert wm_ch.solve_t17_sacred_chest(spec_62056) == DONE

    # 4. `T01 pl=62099` (`str_stone_sequence='stone1,stone2,stone3,stone4'`) activates `btn_tar` and visits all 4
    #    stones in exact sequence before claiming `50040 神圣宝箱`.
    spec_62099 = minigame_spec(62099)
    assert spec_62099 is not None and spec_62099.type == 1
    visited_t01 = []
    wm_t01 = WorldMinigames.__new__(WorldMinigames)
    wm_t01.device = SimpleNamespace(image=None)
    wm_t01._mg_dismount = lambda: None
    wm_t01._mg_settle = lambda _s=1.0: None
    wm_t01.is_in_main = lambda: True
    wm_t01._mg_move_to = lambda _pl, pos, **_kw: (visited_t01.append(pos[:2]) or True)
    wm_t01._mg_trigger_prompt = lambda *_a, **_kw: '调查'
    wm_t01._mg_claim_all_rewards = lambda _sp, require_chest=True: DONE
    assert wm_t01.solve_t01_wind_chest(spec_62099) == DONE
    assert len(visited_t01) == 5


def test_t06_ignores_off_trail_6021400_and_locked_energy_door_fast_skips(monkeypatch):
    from types import SimpleNamespace
    from tasks.chest.chest import ChestOpen
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.route.planner import RouteStop
    from tasks.map.route.target import RouteTarget
    from tasks.map.world.world import DONE, FAILED

    # 1. `T06 pl=10114` (`FlowerTriggerMelody` = 15 notes = 15 `6021140` flowers) must NOT sprint 40m backward
    #    to off-trail blueprint controller `6021400` (`(7.7, 732.9)`).
    spec_10114 = minigame_spec(10114)
    assert spec_10114 is not None and spec_10114.type == 6
    sprinted = []
    wm = WorldMinigames.__new__(WorldMinigames)
    wm.device = SimpleNamespace(image=None)
    wm._mg_dismount = lambda: None
    wm._mg_settle = lambda _s=1.0: None
    wm.is_in_main = lambda: True
    wm._mg_move_to = lambda *_a, **_kw: True
    wm._mg_trigger_prompt = lambda *_a, **_kw: '调查'
    wm._mg_target_above_ground = lambda *_a: 0.0
    wm._mg_sprint_batch = lambda _pl, batch, **_kw: sprinted.extend(pos[:2] for pos, _th in batch) or True
    wm._mg_claim_all_rewards = lambda _sp, require_chest=False: DONE
    assert wm.solve_t06_wind_chime(spec_10114) == DONE
    assert len(sprinted) == 15
    assert all(abs(x - 7.7) > 1.5 or abs(z - 732.9) > 1.5 for x, z in sprinted)

    # 2. `_t17_wait_for_spawned_guardians` ignores colored bars while a non-main QTE overlay (`pageQTECircle`) is open.
    wm_qte = WorldMinigames.__new__(WorldMinigames)
    wm_qte.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
    wm_qte.is_in_main = lambda: False
    wm_qte.field_special_kibo = lambda: None
    wm_qte.loop = lambda timeout=5.0: iter([0, 1])
    assert wm_qte._t17_wait_for_spawned_guardians(wait_s=0.0) is False

    # 3. `T17 pl=62055` (`object_id=9462055`, gated by energy door `3600024`) fast-skips when `3600024` failed unlock.
    spec_62055 = minigame_spec(62055)
    assert spec_62055 is not None
    tgt = RouteTarget(
        position=(spec_62055.pos[0], spec_62055.pos[1]),
        kind='minigame',
        object_id=9462055,
        spawner=17,
        plane=100000,
        height=spec_62055.pos[2],
        region=spec_62055.region,
        ref=62055,
    )
    stop = RouteStop(position=tgt.position, kind='minigame', target=tgt)
    wm_ed = WorldMinigames.__new__(WorldMinigames)
    wm_ed._energy_doors_unlocked = set()
    wm_ed._energy_doors_failed_until = {(100000, 3600024): 1e18}
    wm_ed._ensure_energy_door_unlocked = lambda *_a, **_kw: False
    assert ChestOpen.is_stop_blocked_by_energy_door(wm_ed, stop) is True
    assert wm_ed.collect_minigame(stop) == FAILED









def test_t31_shell_game_checks_the_tracked_crate_without_opening_the_abandon_dialog():
    """The actual 重新挑战 control opens 放弃挑战, so it must never be used to enumerate crates."""
    from types import SimpleNamespace
    from tasks.explore.minigames.wumi_shuffle import ordered_crates

    spec = minigame_specs(types=[31])[0]
    wm = WorldMinigames.__new__(WorldMinigames)
    opened = []
    intervals = []
    wm.device = SimpleNamespace(screenshot_interval_set=lambda *args: intervals.append(args))
    wm._mg_dismount = lambda: None
    wm._mg_trigger_prompt = lambda *a, **k: '深藏器中·乌咪'
    wm.is_in_main = lambda: True
    wm._t31_wait_shuffle_end = lambda *a, **k: True
    wm._mg_settle = lambda *a, **k: None
    wm._t31_slot = 1
    wm._t31_try_crate = lambda sp, pos: opened.append(pos) or False
    assert wm.solve_t31_hidden_wumi_photo(spec) == 'failed'
    assert opened == [ordered_crates(spec)[1]]
    assert intervals == [(0.1,), ()]
    wm._t31_slot = None
    assert wm.solve_t31_hidden_wumi_photo(spec) == 'failed'
    assert len(opened) == 1
    wm._t31_slot = 3
    wm._t31_try_crate = lambda sp, pos: opened.append(pos) or True
    assert wm.solve_t31_hidden_wumi_photo(spec) == 'done'
    assert opened[1] == ordered_crates(spec)[3]


def test_t31_wait_shuffle_end_bails_the_moment_the_hud_drops_instead_of_waiting_for_the_deadline():
    """A wrong-crate dialog (or any early end) must be caught on the next poll, not only at the timeout."""
    spec = minigame_specs(types=[31])[0]
    wm = WorldMinigames.__new__(WorldMinigames)
    actives = iter([True, True, False])
    wm._t31_is_active = lambda: next(actives, False)
    wm.is_in_main = lambda: True
    polls = []
    wm.loop = lambda timeout=None: (polls.append(1) for _ in range(10))

    assert wm._t31_wait_shuffle_end(spec) is False
    # Bailed on the 3rd poll (the drop), never ran the other 7 queued-up polls.
    assert len(polls) == 3


def test_t31_wait_shuffle_end_never_seeing_the_hud_also_fails_without_looping_forever():
    spec = minigame_specs(types=[31])[0]
    wm = WorldMinigames.__new__(WorldMinigames)
    wm._t31_is_active = lambda: False
    wm.is_in_main = lambda: True
    wm.loop = lambda timeout=None: iter(range(5))

    assert wm._t31_wait_shuffle_end(spec) is False


def test_t31_wait_shuffle_end_returns_true_once_the_shuffle_timer_elapses_while_the_hud_stays_up(monkeypatch):
    from unittest.mock import MagicMock

    import tasks.explore.minigames.runner as mg_runner

    spec = minigame_specs(types=[31])[0]
    wm = WorldMinigames.__new__(WorldMinigames)
    wm._t31_is_active = lambda: True
    wm.is_in_main = lambda: True
    wm.loop = lambda timeout=None: iter(range(3))
    fake_timer = MagicMock()
    fake_timer.start.return_value = fake_timer
    fake_timer.reached.return_value = True
    monkeypatch.setattr(mg_runner, 'Timer', lambda *a, **k: fake_timer)

    assert wm._t31_wait_shuffle_end(spec) is True


def _stub_safe_exit_device(monkeypatch, rows, clicked):
    """Common `_mg_safe_exit` rig: stuck overlay, a confirm-looking button template, and fixed OCR rows."""
    from types import SimpleNamespace

    import tasks.explore.minigames.runner as mg_runner

    wm = WorldMinigames.__new__(WorldMinigames)
    wm.is_in_main = lambda: False
    wm.close_overlay_to_main = lambda **_kw: False
    wm.ui_goto_main = lambda: None
    wm.appear = lambda asset: asset is mg_runner.POPUP_CONFIRM
    wm.appear_then_click = lambda asset: clicked.append(('template', asset)) or True
    wm.device = SimpleNamespace(
        image=np.zeros((720, 1280, 3), dtype=np.uint8),
        key_back=lambda: None,
        click=lambda btn, **_kw: clicked.append(('click', btn)),
    )
    wm._mg_settle = lambda *_a, **_kw: None
    monkeypatch.setattr(mg_runner.OCR_MG_DIALOG, 'detect_and_ocr', lambda _img: rows)
    return wm


def test_mg_safe_exit_never_confirms_a_return_to_login_dialog_only_cancels_it(monkeypatch):
    """
    A stuck overlay-close retry must never click Confirm on a dialog that actually means
    "log the account out to the login screen", even though it reuses the generic 确认/退出 button text of a
    harmless "exit this challenge" prompt (2026-12-10: this exact dialog logged a live account out).
    """
    from types import SimpleNamespace

    cancel_btn, confirm_btn = object(), object()
    rows = [
        SimpleNamespace(ocr_text='退出游戏', button=object()),
        SimpleNamespace(ocr_text='是否确认返回登录界面?', button=object()),
        SimpleNamespace(ocr_text='取消', button=cancel_btn),
        SimpleNamespace(ocr_text='确认', button=confirm_btn),
    ]
    clicked = []
    wm = _stub_safe_exit_device(monkeypatch, rows, clicked)

    assert wm._mg_safe_exit() is False
    assert ('click', cancel_btn) in clicked
    assert ('click', confirm_btn) not in clicked
    assert not any(kind == 'template' for kind, _ in clicked)


def test_mg_safe_exit_requires_positive_challenge_evidence(monkeypatch):
    from types import SimpleNamespace

    for body in ('', '确认', '是否继续', '退出登录', '退出挑战并购买体力'):
        clicked = []
        rows = [SimpleNamespace(ocr_text=body, button=object())] if body else []
        wm = _stub_safe_exit_device(monkeypatch, rows, clicked)
        assert wm._mg_safe_exit() is False
        assert clicked == []


def test_mg_safe_exit_still_confirms_an_ordinary_exit_challenge_dialog(monkeypatch):
    """A plain "退出挑战 / 是否放弃本次挑战?" prompt is unrelated to the login dialog and still auto-confirms."""
    from types import SimpleNamespace

    import tasks.explore.minigames.runner as mg_runner

    confirm_btn = object()
    rows = [
        SimpleNamespace(ocr_text='退出挑战', button=object()),
        SimpleNamespace(ocr_text='是否放弃本次挑战?', button=object()),
        SimpleNamespace(ocr_text='取消', button=object()),
        SimpleNamespace(ocr_text='确定', button=confirm_btn),
    ]
    clicked = []
    wm = _stub_safe_exit_device(monkeypatch, rows, clicked)
    state = {'in_main': False}
    wm.is_in_main = lambda: state['in_main']

    def _confirm(asset):
        clicked.append(('template', asset))
        state['in_main'] = True
        return True

    wm.appear_then_click = _confirm

    assert wm._mg_safe_exit() is True
    assert ('template', mg_runner.POPUP_CONFIRM) in clicked


def test_t06_rechecks_for_the_prompt_after_the_qikbo_throw_actually_makes_it_appear():
    """
    All 18 T06 instances are `tag='qikbo'`: the proximity/camera prompt never fires on its own, the sprite
    only raises its '调查' prompt once the follower Kibo lands on it (2026-12-11 live capture). The throw
    must be followed by one more trigger check, not just a settle-and-hope.
    """
    from types import SimpleNamespace

    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.world.world import DONE

    spec = minigame_spec(10098)
    assert spec is not None and spec.type == 6
    starter = spec.objects_by_spawner(6021220)[0]
    assert starter.tag == 'qikbo'

    wm = WorldMinigames.__new__(WorldMinigames)
    wm.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8), click=lambda _btn: None)
    wm.minimap = SimpleNamespace(position=(spec.pos[0], spec.pos[1]))
    wm._mg_dismount = lambda: None
    wm._mg_settle = lambda _s=1.0: None
    wm._mg_move_to = lambda *_a, **_kw: True
    wm._mg_target_above_ground = lambda *_a, **_kw: 0.0
    wm._aim_at_puzzle_target = lambda *_a, **_kw: None
    wm.is_in_main = lambda: True
    wm._mg_claim_all_rewards = lambda _sp, require_chest=True: DONE

    # First two calls are the proximity attempts before and after stepping closer; only the 3rd call,
    # made after the Kibo throw, is allowed to answer.
    calls = []

    def _trigger(_sp, keywords=(), wait_s=0.0):
        calls.append(wait_s)
        return '调查' if len(calls) == 3 else None

    wm._mg_trigger_prompt = _trigger

    assert wm.solve_t06_wind_chime(spec) == DONE
    assert len(calls) == 3


def test_t06_fails_fast_without_sprinting_a_trail_that_never_started():
    """If the Kibo throw also gets no answer and the challenge HUD never came up, give up immediately."""
    from types import SimpleNamespace

    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.world.world import FAILED

    spec = minigame_spec(10098)
    wm = WorldMinigames.__new__(WorldMinigames)
    wm.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8), click=lambda _btn: None)
    wm.minimap = SimpleNamespace(position=(spec.pos[0], spec.pos[1]))
    wm._mg_dismount = lambda: None
    wm._mg_settle = lambda _s=1.0: None
    wm._mg_move_to = lambda *_a, **_kw: True
    wm._aim_at_puzzle_target = lambda *_a, **_kw: None
    wm._mg_trigger_prompt = lambda *_a, **_kw: None
    wm._mg_is_challenge_hud = lambda: False
    wm.is_in_main = lambda: True
    wm._mg_diag = lambda *_a, **_kw: None
    sprinted = []
    wm._mg_sprint_batch = lambda *a, **k: sprinted.append(1)
    wm._mg_claim_all_rewards = lambda *_a, **_kw: 'unreachable'

    assert wm.solve_t06_wind_chime(spec) == FAILED
    assert not sprinted


def test_collect_minigame_catches_click_spam_and_fails_only_that_stop(monkeypatch):
    """A single stuck minigame (GameTooManyClickError) must fail just its stop, never kill the whole task."""
    from types import SimpleNamespace

    from alasio.base.exception import GameTooManyClickError
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.world.world import FAILED

    spec = minigame_spec(10147)  # a real T21 playable
    wm = WorldMinigames.__new__(WorldMinigames)
    cleared = []
    wm.device = SimpleNamespace(
        image=np.zeros((720, 1280, 3), dtype=np.uint8),
        click_record_clear=lambda: cleared.append(1),
    )
    wm.chest_count = 0
    wm.is_in_main = lambda: True
    wm._mg_diag = lambda *_a, **_kw: None
    wm.is_stop_blocked_by_energy_door = lambda _s: False
    def _raising_solver(_spec):
        raise GameTooManyClickError('spam')

    wm.solver_for_type = lambda _t: _raising_solver

    stop = SimpleNamespace(
        target=SimpleNamespace(ref=spec.id, plane=spec.plane, region=spec.region, key='minigame:10147'),
        position=(spec.pos[0], spec.pos[1]),
        kind='minigame',
    )
    # Must return FAILED (not raise) and have cleared the click record.
    assert wm.collect_minigame(stop) == FAILED
    assert cleared
