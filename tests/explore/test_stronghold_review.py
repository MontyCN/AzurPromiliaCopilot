"""Recheck a stalled T29 encounter only at the measured position of a nearby guard."""
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.combat.enemy import EnemyBar
from tasks.explore.minigames import camps, stronghold
from tasks.map.world.world import FAILED, SKIP
from tests.explore.test_stronghold import _scene


def _guard(monkeypatch, pid=20090):
    ui, spec, fix, _ = _scene(monkeypatch, pid)
    spawns = [spec.object_world_pos(o) for o in spec.objects_by_tag('monster')]
    fix.position = (-43.81, 1178.61) if pid == 20090 else (679.22, -58.55)
    fix.camera = 107.
    ui.is_mounted.return_value = ui.is_flying.return_value = False
    ui.is_combo.return_value = True
    ui.nav_flight_clear_of_gates.return_value = True
    monkeypatch.setattr(stronghold, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(stronghold, '_nest_path', Mock(return_value=True))
    monkeypatch.setattr(stronghold, 'progress', lambda *args: (2, 0))
    monkeypatch.setattr(stronghold, 'enemy_bars', lambda _: [EnemyBar(605, 202, 70, 5)])
    monkeypatch.setattr(camps, '_close_plate', lambda _: False)
    return ui, spec, fix, spawns


@pytest.mark.parametrize('bad', [
    'frozen', 'stale', 'low', 'distant', 'ambiguous', 'gate', 'lost', 'drift', 'no_bars', 'far_bar', 'top_bar',
    'single_bar', 'idle', 'wild', 'special', 'close', 'regressed', 'treasure', 'single_clear', 'advanced', None,
])
def test_20090_one_local_recheck_never_acts_or_claims(monkeypatch, bad):
    ui, spec, fix, spawns = _guard(monkeypatch)
    if bad == 'low':
        stronghold._nest_path.return_value = False
    if bad == 'gate':
        ui.nav_flight_clear_of_gates.return_value = False
    if bad == 'ambiguous':
        spawns[0] = (*fix.position, spawns[0][2])
    if bad == 'distant':
        fix.position = (-37.14, 1195.95)
    if bad == 'idle':
        ui.is_combo.return_value = False
    if bad == 'close':
        monkeypatch.setattr(camps, '_close_plate', lambda image: bool(image[120, 240, 0]))

    def frames(**kw):
        for i in range(2):
            ui.device.image[120:280, 240:420] = 15 if bad == 'frozen' else i * 75
            if i:
                if bad == 'stale':
                    fix.local = False
                if bad == 'lost':
                    fix.position = None
                if bad == 'drift':
                    fix.position = (-43.81, 1177.72)
                if bad == 'wild':
                    ui.field_kibo_plates.return_value = [object()]
                if bad == 'special':
                    ui.field_special_kibo.return_value = 'special'
            if bad in ('no_bars', 'idle') or (bad == 'single_bar' and i):
                monkeypatch.setattr(stronghold, 'enemy_bars', lambda _: [])
            if bad in ('far_bar', 'top_bar'):
                bar = EnemyBar(605, 201 if bad == 'far_bar' else 55, 70, 3)
                monkeypatch.setattr(stronghold, 'enemy_bars', lambda _: [bar])
            if bad == 'advanced' or (bad == 'single_clear' and i):
                monkeypatch.setattr(stronghold, 'progress', lambda *a: (3, 0))
            if bad == 'regressed':
                monkeypatch.setattr(stronghold, 'progress', lambda *a: (1, 0))
            if bad == 'treasure':
                monkeypatch.setattr(stronghold, 'progress', lambda *a: (3, 1))
            yield None

    ui.loop.side_effect = frames
    expected = {None: 'active', 'advanced': 'advanced', 'wild': SKIP, 'special': SKIP, 'close': SKIP}
    result = stronghold._watch_local_guard(ui, spec, spawns, fix, 2, time.monotonic() + 30.)
    assert result == expected.get(bad, FAILED)
    ui.field_fight.assert_not_called()
    ui._mg_move_to.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('case', ['progress', 'stalled', 'distant', 'repeated', 'regressed', 'avoid', 'jp'])
def test_20322_stalled_count_limits_only_the_current_search(monkeypatch, case):
    ui, spec, fix, _ = _guard(monkeypatch, 20322)
    ui.field_fight.return_value = 'timeout'
    # Short encounters: none of these bouts ends with the fight still on screen
    monkeypatch.setattr(stronghold, '_fight_on', lambda ui, spec=None: False)
    if case == 'jp':
        monkeypatch.setattr(stronghold, 'game_lang', lambda: 'jp')

    def frames(**kw):
        for i in range(2 if kw.get('timeout') == 6. else 14):
            ui.device.image[120:280, 240:420] = 15 if case == 'repeated' else i * 12
            if ui.field_fight.call_count >= 3 and case == 'distant':
                fix.position = (675.9, -83.3)
            if ui.field_fight.call_count >= 3 and case == 'avoid':
                ui.field_fight.return_value = 'avoid'
            yield None

    def state(*a):
        n = ui.field_fight.call_count
        if case == 'progress':
            return min(2, n // 3), 0
        if case == 'regressed':
            return int(n < 1), 0
        return 0, 0

    ui.loop.side_effect = frames
    monkeypatch.setattr(stronghold, 'progress', state)
    monkeypatch.setattr(stronghold, '_claim', Mock())
    assert stronghold.clear_stronghold(ui, spec) == (SKIP if case == 'avoid' else FAILED)
    expected = {'progress': 7, 'stalled': 4, 'distant': 3, 'repeated': 3, 'regressed': 1, 'avoid': 4, 'jp': 7}
    assert ui.field_fight.call_count == expected[case]
    if case in ('stalled', 'avoid'):
        assert ui.field_fight.call_args.kwargs == {'provoke': False, 'timeout': 7., 'shiny_action': 'abort'}
    ui._mg_move_to.assert_not_called()
    stronghold._claim.assert_not_called()
    ui.device.click.assert_not_called()


@pytest.mark.parametrize('live', [True, False])
def test_live_bouts_do_not_count_toward_the_bound(monkeypatch, live):
    # PL20092 12-16 16:31:54: the third 24 s bout ended at combo 471, the squad at full HP, and the three-bout
    # bound left the visit. Bouts ending with the fight still on screen don't count, up to LIVE_BOUTS of them.
    ui, spec, fix, _ = _guard(monkeypatch, 20322)
    ui.field_fight.return_value = 'timeout'
    monkeypatch.setattr(stronghold, '_fight_on', lambda ui, spec=None: live)

    def frames(**kw):
        for i in range(2 if kw.get('timeout') == 6. else 40):
            ui.device.image[120:280, 240:420] = i * 6
            yield None

    ui.loop.side_effect = frames
    monkeypatch.setattr(stronghold, 'progress', lambda *a: (0, 0))
    monkeypatch.setattr(stronghold, '_claim', Mock())
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    bouts = ui.field_fight.call_count
    assert bouts >= 3 + stronghold.LIVE_BOUTS if live else bouts <= 4
    stronghold._claim.assert_not_called()


def test_20090_far_remaining_spawn_does_not_authorise_a_ridge_crossing(monkeypatch):
    ui, spec, fix, _ = _guard(monkeypatch)
    clock = SimpleNamespace(now=0.)
    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(stronghold, 'enemy_bars', lambda _: [])
    ui.is_combo.return_value = False
    fix.position = (-37.14, 1195.95)

    def frames(**kw):
        for clock.now in (0., 1., 5., 6., 12., 13., 17., 18., 24., 25., 30.):
            yield None

    def move(plane, target, **kw):
        fix.position = target[:2]
        return True

    ui.loop.side_effect = frames
    ui._mg_move_to.side_effect = move
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    assert ui._mg_move_to.call_count == 2
    ui.field_fight.assert_not_called()
    ui.device.click.assert_not_called()



@pytest.mark.claim_retries
@pytest.mark.parametrize('result', ['win', 'avoid'])
def test_an_attacker_at_the_nest_after_all_groups_is_fought_then_claimed(monkeypatch, result):
    # PL20091 12-16 20:31:53: 3/3, back at the nest an attacker engaged and the claim was left.
    from tasks.explore.minigames import stronghold_edge

    ui, spec, fix, _ = _scene(monkeypatch)
    monkeypatch.setattr(stronghold, 'game_lang', lambda: 'cn')
    ui.loop.side_effect = lambda **kw: range(12)
    claims = iter([FAILED, 'done'])
    monkeypatch.setattr(stronghold, '_claim', Mock(side_effect=lambda *a: next(claims)))
    monkeypatch.setattr(stronghold, '_combat', lambda ui: True)
    bout = Mock(return_value=result)
    monkeypatch.setattr(stronghold_edge, 'plain_bout', bout)
    assert stronghold.clear_stronghold(ui, spec) == ('done' if result == 'win' else SKIP)
    bout.assert_called_once()
    assert stronghold._claim.call_count == (2 if result == 'win' else 1)


def test_a_missing_hud_logs_minutes_since_the_last_visit(monkeypatch, caplog):
    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.route.record import RouteRecord

    spec = minigame_spec(11025)
    record = RouteRecord.__new__(RouteRecord)
    record.entries = {spec.to_route_target().key: {'status': 'failed', 'time': time.time() - 125 * 60, 'fails': 2}}
    lines = []
    monkeypatch.setattr(stronghold.logger, 'warning', lines.append)
    stronghold._log_missing_hud(SimpleNamespace(_active_route_record=record), spec)
    assert lines == ['T29 pl=11025: no challenge HUD, route record: last visit failed 125 min ago (2 fails in a row)']
    stronghold._log_missing_hud(SimpleNamespace(), spec)
    assert lines[-1] == 'T29 pl=11025: no challenge HUD, no earlier visit on record'


@pytest.mark.parametrize('point', [(640., 360.), None])
def test_a_missing_hud_looks_at_the_challenge_on_the_big_map(monkeypatch, point):
    from tasks.explore.minigames.data import minigame_spec

    spec = minigame_spec(11025)
    ui = Mock()
    ui.minimap.position = (-74.8, 559.0)
    ui.bigmap_plane_set.return_value = True
    ui.bigmap_goto.return_value = point
    ui.loop.side_effect = lambda **kw: range(2)
    ui.bigmap_title.return_value = '奇波群落'
    stronghold.peek_bigmap(ui, spec)
    ui.bigmap_goto.assert_called_once()
    assert ui.bigmap_goto.call_args.args[0] == spec.pos[:2]
    if point:
        assert [c.args[0] for c in ui.capture.call_args_list] == ['bigmap_marker_11025', 'bigmap_detail_11025']
        ui.device.click.assert_called_once()
    else:
        ui.device.click.assert_not_called()
    ui.ui_goto_main.assert_called_once()


def test_a_cut_in_off_the_main_page_does_not_end_the_visit(monkeypatch):
    # PL20091 12-16 22:34:00: an ultimate's dark cut-in at 1/3 read as off the main page and ended the visit.
    ui, spec, fix, _ = _scene(monkeypatch)
    monkeypatch.setattr(stronghold, 'game_lang', lambda: 'cn')
    ui.loop.side_effect = lambda **kw: range(12)
    pages = iter([False, False])
    ui.is_in_main.side_effect = lambda: next(pages, True)
    monkeypatch.setattr(stronghold, '_claim', Mock(return_value='done'))
    assert stronghold.clear_stronghold(ui, spec) == 'done'


def test_a_page_away_for_long_ends_the_visit(monkeypatch):
    ui, spec, fix, _ = _scene(monkeypatch)
    monkeypatch.setattr(stronghold, 'game_lang', lambda: 'cn')
    clock = SimpleNamespace(now=0.)

    def frames(**kw):
        for clock.now in range(0, 24, 2):
            yield None

    ui.loop.side_effect = frames
    monkeypatch.setattr(stronghold, 'time', SimpleNamespace(monotonic=lambda: clock.now, time=time.time))
    ui.is_in_main.return_value = False
    monkeypatch.setattr(stronghold, '_claim', Mock(return_value='done'))
    assert stronghold.clear_stronghold(ui, spec) == FAILED
    stronghold._claim.assert_not_called()





@pytest.mark.claim_retries
@pytest.mark.parametrize('case', [
    # Not safety stops: the claim goes ahead after flying back to the nest
    'no_fix', 'off_pad', 'height', 'stuck', 'drift', 'forbid_fly_walk',
    # Real stops end the claim
    'special', 'plate', 'popup', 'range', 'no_hud',
])
def test_claim_after_the_clear_retries_every_non_safety_refusal(monkeypatch, case):
    # 12-19 PL20320 reached 2/2 three times and lost the claim to a different refusal each time.
    from tasks.explore.minigames import camps, stronghold_edge
    from tasks.explore.minigames.data import minigame_spec

    spec = minigame_spec(20320)
    target = spec.object_world_pos(spec.objects_by_spawner(6040908, 6040909)[0])
    point = stronghold.approach_point(target, stronghold._other_interactions(spec, target))
    away = {'no_fix': point[:2], 'off_pad': (371.6, -93.39), 'height': (339.35, -108.26),
            'stuck': (target[0] + 4.3, target[1]), 'drift': (386.65, -130.66),
            'forbid_fly_walk': (target[0] + 10., target[1]), 'range': (target[0] + 90., target[1])}
    fix = SimpleNamespace(position=away.get(case, (target[0] + 6., target[1])), plane=spec.plane, local=True,
                          similarity=.95, inlier=.7)
    ui = Mock()
    ui.minimap.update.return_value = fix
    ui.nav_height_here.return_value = target[2]
    ui.is_in_main.return_value = True
    ui.appear.side_effect = lambda button, **kw: case == 'popup' and button == stronghold.POPUP_CONFIRM
    ui._mg_is_challenge_hud.return_value = case != 'no_hud'
    if case == 'forbid_fly_walk':
        monkeypatch.setattr(type(spec), 'forbid_fly', property(lambda self: True), raising=False)
    monkeypatch.setattr(camps, '_protected', lambda ui: case in ('special',))
    monkeypatch.setattr(camps, '_close_plate', lambda image: case == 'plate')
    monkeypatch.setattr(stronghold, '_combat', lambda ui: case == 'drift' and not bout.called)
    monkeypatch.setattr(stronghold, '_objectives', lambda *a: None if case == 'no_hud' else (2, 0))
    bout = Mock(return_value='win')
    monkeypatch.setattr(stronghold_edge, 'plain_bout', bout)
    claims = iter([FAILED, 'done'])
    monkeypatch.setattr(stronghold, '_claim', Mock(side_effect=lambda *a: next(claims)))

    def move(plane, point, **kw):
        fix.position = point[:2]
        return True

    ui._mg_move_to.side_effect = move
    result = stronghold.claim_cleared(ui, spec, target, 2)
    stops = {'special': SKIP, 'plate': SKIP, 'popup': FAILED, 'range': FAILED, 'no_hud': FAILED}
    assert result == stops.get(case, 'done')
    assert stronghold._claim.call_count == (1 if case in stops else 2)
    assert bout.called is (case == 'drift')
    moves = [c.kwargs.get('allow_fly') for c in ui._mg_move_to.call_args_list]
    if case in ('off_pad', 'height', 'stuck', 'drift'):
        assert moves == [True]
    elif case == 'forbid_fly_walk':
        assert moves == [False]
    elif case in ('no_fix', 'special', 'plate', 'popup', 'range'):
        assert moves == []


@pytest.mark.claim_retries
@pytest.mark.parametrize('bad', ['special', 'plate', 'close'])
def test_the_nest_attacker_fight_is_the_guarded_plain_bout(monkeypatch, bad):
    # 12-19: the fight against an attacker at a cleared nest goes through plain_bout, so a special kibo, a wild kibo
    # plate or a close plate seen during it ends it at once ('avoid' -> SKIP); a wild kibo is never attacked.
    from tasks.explore.minigames import camps, stronghold_edge
    from tasks.explore.minigames.data import minigame_spec

    spec = minigame_spec(20320)
    target = spec.object_world_pos(spec.objects_by_spawner(6040908, 6040909)[0])
    fix = SimpleNamespace(position=target[:2], plane=spec.plane, local=True)
    ui = Mock()
    ui._mg_provoked = False
    ui.minimap.observer = None
    ui.minimap.update.side_effect = lambda image, rotation=False: (
        ui.minimap.observer(image, fix) if ui.minimap.observer else None) or fix
    ui.is_in_main.return_value = True
    ui.appear.return_value = False
    ui.field_special_kibo.return_value = None
    ui.field_kibo_plates.return_value = []
    state = SimpleNamespace(fighting=False)
    monkeypatch.setattr(camps, '_close_plate', lambda image: state.fighting and bad == 'close')
    monkeypatch.setattr(stronghold_edge, '_close_plate', lambda image: state.fighting and bad == 'close')
    monkeypatch.setattr(stronghold, '_combat', lambda ui: True)
    monkeypatch.setattr(stronghold, '_claim', Mock(return_value=FAILED))

    def fight(**kw):
        state.fighting = True
        if bad == 'special':
            ui.field_special_kibo.return_value = ('special',)
        elif bad == 'plate':
            ui.field_kibo_plates.return_value = [object()]
        ui.minimap.update(ui.device.image, rotation=False)
        pytest.fail('the bout went on past the guard')

    ui.field_fight.side_effect = fight
    assert stronghold.claim_cleared(ui, spec, target, 2) == SKIP
    assert ui.field_fight.call_count == 1 and ui._mg_provoked is False


@pytest.mark.parametrize('pid,live', [(20094, True), (20093, True), (20256, True), (11018, False)])
def test_a_combo_without_a_readable_bar_is_a_live_fight_at_the_bird_nests(monkeypatch, pid, live):
    # PL20094 12-19 22:12: the Lv.61 bird overhead took criticals (combo 88) with its bar above enemy_bars' reach.
    from tasks.explore.minigames.data import minigame_spec

    ui = Mock()
    ui.is_field_combat.return_value = False
    ui.is_combo.return_value = True
    monkeypatch.setattr(stronghold, 'enemy_bars', lambda image: [])
    assert stronghold._fight_on(ui, minigame_spec(pid)) is live


def test_11025_bank_fights_then_the_ordinary_approach_carry_the_visit_to_the_claim(monkeypatch):
    # 12-20 04:41 replay: HUD back after the reset, the bird broke three bank views, the first bank fight left 1/2.
    # Nothing in between may end the visit: bank fights at 0/0, then the ordinary approach to the lower group, then
    # the claim after the clear.
    from tasks.explore.minigames import stronghold_bank, stronghold_edge

    ui, spec, fix, _ = _scene(monkeypatch, 11025)
    monkeypatch.setattr(stronghold, 'game_lang', lambda: 'cn')
    lower, upper = [spec.object_world_pos(o) for o in spec.objects_by_tag('monster')]
    fix.position = (-74.19, 559.01)
    ui.loop.side_effect = lambda **kw: range(80)
    observe = Mock(return_value=FAILED)
    monkeypatch.setattr(stronghold_bank, 'observe_upper_guard', observe)
    fights = Mock(return_value='timeout')
    monkeypatch.setattr(stronghold_edge, 'plain_bout', fights)
    moves = []

    def move(plane, point, **kw):
        moves.append((point[:2], kw.get('allow_fly')))
        return True

    ui._mg_move_to.side_effect = move

    def state(*a):
        if moves:
            return 2, 0
        return (1, 0) if fights.call_count else (0, 0)

    monkeypatch.setattr(stronghold, 'progress', lambda *a, **k: state())
    monkeypatch.setattr(stronghold, '_objectives', lambda *a: state())
    monkeypatch.setattr(stronghold, 'claim_cleared', Mock(return_value='done'))
    assert stronghold.clear_stronghold(ui, spec) == 'done'
    assert observe.call_count == stronghold.BANK_LOOKS + 1
    assert fights.call_count == 1
    assert moves and moves[0][0] == lower[:2]
    assert stronghold.VISIT_SECONDS[11025] == 420.


@pytest.mark.parametrize('reading,special,expected', [
    ('confirmed', None, 'result'), ('confirmed', 'rare marker within 40 m', SKIP), ('empty', None, None),
])
def test_11017_passive_member_star_link_after_tags_and_the_special_scan(monkeypatch, reading, special, expected):
    # 12-20: PL11017's last group is passive (24001, property 2020). A star-link only on a confirmed species-500001
    # tag, after the special-kibo scan, the objective read before and after.
    from tasks.explore.minigames import camp_catch, stronghold_catch
    from tasks.explore.minigames.camp_labels import CONFIRMED, EMPTY, Reading
    from tasks.explore.minigames.data import minigame_spec

    spec = minigame_spec(11017)
    guard = spec.object_world_pos(spec.objects_by_tag('monster')[3])
    tags = Reading(CONFIRMED, ((500001, 20, 640, 300, 24),)) if reading == 'confirmed' else Reading(EMPTY)
    monkeypatch.setattr(camp_catch, 'read_guards', lambda ui, reader, timeout=None, corridor=None: tags)
    monkeypatch.setattr(camp_catch, 'special_near', lambda ui, spec, guard: special)
    states = iter([(3, 0), (4, 0)])
    monkeypatch.setattr(stronghold, '_objectives', lambda *a: next(states))
    ui = Mock()
    ui.config.cross_get = lambda task, group, arg, default: {('KiboCatch', 'CardReserve'): 30}[task, arg]
    ui.catch.return_value = 'caught'
    result = stronghold_catch.catch_passive_member(ui, spec, guard, 4)
    if expected == 'result':
        assert result == ('caught', (3, 0), (4, 0))
        ui.catch.assert_called_once_with(card='cheapest', reserve=30, throws=camp_catch.THROWS, step_up=False)
    else:
        assert result == expected
        ui.catch.assert_not_called()
