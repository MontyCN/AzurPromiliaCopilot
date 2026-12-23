"""The two low lids can block the first cave seed. Opening them never proves a perfect result."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from assets.explore.asset import MG_RACE_CRYSTAL
from module.config.config_file import ConfigFile
from tasks.chest.indicator import ChestIndicator
from tasks.explore.minigames import chick_rewards as cave
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.rewards import has_pending_gold
from tasks.explore.minigames.runner import OCR_MG_INTERACT
from tasks.map.keywords import WorldInteraction_23
from tasks.map.route.record import RouteRecord
from tasks.map.route.walk import load_walk


@pytest.fixture
def scene(monkeypatch, tmp_path):
    spec = minigame_spec(10105)
    ui = Mock()
    ui.chest_count = 0
    ui._active_route_record = RouteRecord(ConfigFile('apc', 'route', folder=str(tmp_path)))
    ui._active_route_record.failed(spec.to_route_target())
    ui.minimap.position = cave._STAND
    fix = SimpleNamespace(plane=100000, position=cave._STAND, local=True, camera=218.9, similarity=.944, inlier=.76)
    ui.minimap.update.return_value = fix
    ui.nav_height_here.return_value = 130.17
    ui.nav_walk.return_value = load_walk(100000)
    ui.joystick.is_down = False
    ui.is_in_main.return_value = ui.is_hp_bar.return_value = True
    ui.hp_ratio.return_value = 1.
    for fn in (ui._mg_is_challenge_hud, ui.is_world_dead, ui.is_flying, ui.is_mounted, ui.is_field_locked_on,
               ui.is_auto_fighting, ui.is_combo, ui.is_field_combat, ui.nav_gate_at):
        fn.return_value = False
    state = SimpleNamespace(ids='01', event=None, frames=[], covered=False, frozen=False, text='宝箱')

    def frames(**kw):
        for i, pair in enumerate(state.frames):
            state.ids, state.event = pair
            image = np.zeros((720, 1280, 3), dtype=np.uint8)
            image[270:380, 420:560] = 0 if state.frozen else 80 * (i % 2)
            ui.device.image = image
            yield i

    def markers(_):
        pts = [(600, 356), (830, 347)] if state.covered else [(620, 352), (848, 348)]
        return [ChestIndicator(pts[int(k)], 2) for k in state.ids]

    def rows(_):
        ys = {0: (), 1: (364,), 2: (340, 390)}[len(state.ids)]
        return [SimpleNamespace(center=(809, y), button=y, matched_keyword=WorldInteraction_23, score=.99,
                                ocr_text='?' if state.covered and y == 340 else state.text) for y in ys]

    ui.loop.side_effect = frames
    ui.appear.side_effect = lambda button: button is state.event
    ui.interact_rows.side_effect = lambda _: [r for r in rows(None) if r.ocr_text == '宝箱']
    monkeypatch.setattr(cave, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(cave, '_protected', lambda _: False)
    monkeypatch.setattr(cave, '_close_plate', lambda _: False)
    monkeypatch.setattr(cave, 'enemy_bars', lambda _: [])
    monkeypatch.setattr(cave, '_saddle_colour', lambda _: 'white')
    monkeypatch.setattr(cave, 'linked_lid', lambda *args: False)
    monkeypatch.setattr(cave, 'chest_indicators', markers)
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', rows)
    monkeypatch.setattr(cave.OCR_RACE_CRYSTALS, 'ocr_single_line', lambda _: '10')
    monkeypatch.setattr(cave.OCR_CAVE_DROPS, 'detect_and_ocr', lambda _: [
        SimpleNamespace(ocr_text=state.event, score=.99)] if isinstance(state.event, str) else [])
    return ui, spec, state, fix


@pytest.mark.parametrize('first', [0, 1])
def test_two_actual_drops_in_either_order_are_only_two_lower_chests(scene, first):
    ui, spec, state, _ = scene
    drops = ['尤尼 ×100', MG_RACE_CRYSTAL]
    other = str(1-first)
    state.frames = ([('01', None)] * 2 + [(other, drops[first])] * 2 + [(other, None)] * 4
                    + [('', drops[1-first])] * 2 + [('', None)] * 2)
    assert cave.clear_lower_lids(ui, spec)
    assert [c.args for c in ui.device.click.call_args_list] == [(390,), (364,)]
    assert ui.chest_count == 2 and not has_pending_gold(ui, spec)
    record = RouteRecord(ui._active_route_record.file)
    entry = record.entries[spec.to_route_target().key]
    assert entry['rewards'] == {'opened': 2} and entry['status'] == 'failed' and not entry.get('taken')
    ui._mg_move_to.assert_not_called()


@pytest.mark.parametrize('bad', [
    'rooftop', 'no_height', 'low_fix', 'turn', 'near_gold', 'rare', 'close', 'locked', 'enemy', 'riding',
    'challenge', 'wrong_row', 'frozen', 'stale_reward', 'popup', 'unknown_drop', 'marker_count', 'shift',
    'unread', 'invalid', 'new_image', 'lost_hp', 'covered', 'plate', 'single',
])
def test_no_input_without_two_matched_ground_views(scene, monkeypatch, bad):
    ui, spec, state, fix = scene
    state.frames = [('01', None)] * 3
    if bad == 'rooftop':
        ui.nav_height_here.return_value = 185.02
    if bad == 'no_height':
        ui.nav_height_here.return_value = None
    if bad == 'low_fix':
        fix.inlier = .55
    if bad == 'turn':
        fix.camera = 246.
    if bad == 'near_gold':
        fix.position = (186., -474.)
    if bad == 'rare':
        monkeypatch.setattr(cave, '_protected', lambda _: True)
    if bad == 'close':
        monkeypatch.setattr(cave, '_close_plate', lambda _: True)
    if bad == 'locked':
        ui.is_field_locked_on.return_value = True
    if bad == 'enemy':
        monkeypatch.setattr(cave, 'enemy_bars', lambda _: [object()])
    if bad == 'riding':
        ui.is_mounted.return_value = True
    if bad == 'challenge':
        ui._mg_is_challenge_hud.return_value = True
    if bad == 'wrong_row':
        state.text = '对话'
    if bad == 'frozen':
        state.frozen = True
    if bad in ('stale_reward', 'popup', 'unknown_drop'):
        events = {'stale_reward': MG_RACE_CRYSTAL, 'popup': POPUP_CONFIRM, 'unknown_drop': GET_REWARD}
        state.frames[1] = '01', events[bad]
    if bad in ('marker_count', 'shift', 'unread', 'invalid'):
        icons = [ChestIndicator((620, 352), 2)]
        if bad != 'marker_count':
            icons.append(ChestIndicator((780 if bad == 'shift' else 848, 348), 0 if bad == 'unread' else 2,
                                        'left' if bad == 'invalid' else ''))
        monkeypatch.setattr(cave, 'chest_indicators', lambda _: icons)
    if bad == 'new_image':
        monkeypatch.setattr(cave, '_protected', lambda _: setattr(ui.device, 'image', None))
    if bad == 'lost_hp':
        ui.hp_ratio.side_effect = [1., 1., 1., .95, .95]
    if bad == 'covered':
        state.covered = True
        fix.camera = 227.3
    if bad == 'plate':
        ui.is_field_combat.return_value = True
    if bad == 'single':
        state.frames.pop()
        state.frames.pop()
    assert not cave.clear_lower_lids(ui, spec)
    assert ui.joystick.camera_turn.call_count == int(bad == 'covered')
    ui.device.click.assert_not_called()
    assert ui.chest_count == 0


@pytest.mark.parametrize('bad', ['no_drop', 'no_loss', 'new_icon', 'wrong_quantity', 'gold', 'popup', 'one_clear'])
def test_do_not_retry_an_ambiguous_opening(scene, monkeypatch, bad):
    ui, spec, state, _ = scene
    event = {'no_drop': None, 'wrong_quantity': '尤尼×400', 'gold': MG_RACE_CRYSTAL,
             'popup': POPUP_CONFIRM}.get(bad, '尤尼×100')
    monkeypatch.setattr(cave.OCR_RACE_CRYSTALS, 'ocr_single_line', lambda _: '15')
    before = '0' if bad == 'new_icon' else '01'
    after = '01' if bad == 'no_loss' else '1'
    state.frames = [(before, None)] * 2 + [(after, event)] + [(after, None)] * (1 if bad == 'one_clear' else 4)
    assert not cave.clear_lower_lids(ui, spec)
    ui.device.click.assert_called_once()
    assert not ui.chest_count
    assert 'rewards' not in ui._active_route_record.entries[spec.to_route_target().key]


def test_218_degree_arrival_clears_the_occlusion_but_cannot_click_either_old_row(scene, monkeypatch):
    ui, spec, state, fix = scene
    fix.camera = 218.
    state.frames = [('01', None)] * 2
    lower = SimpleNamespace(ocr_text='宝箱', score=1., matched_keyword=WorldInteraction_23, center=(809, 390))
    partial = SimpleNamespace(ocr_text='宝', score=.99, center=(802, 340))
    labels = iter([[lower], [partial, lower]])
    ui.interact_rows.side_effect = lambda _: [lower]
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda _: next(labels))
    monkeypatch.setattr(cave, 'chest_indicators', lambda _: [
        ChestIndicator((824.5, 352.), 2), ChestIndicator((602.5, 356.), 2)])
    assert not cave.clear_lower_lids(ui, spec)
    ui.joystick.camera_turn.assert_called_once_with(-17.)
    ui.device.click.assert_not_called()
    assert ui.chest_count == 0


@pytest.mark.parametrize('bad', [
    None, 'gold', 'wrong_meter', 'low_confidence', 'other_action', 'shift', 'wrong_lid', 'zero', 'single',
])
def test_050215_one_and_two_metre_discs_must_match_their_own_lids(scene, monkeypatch, bad):
    ui, spec, state, fix = scene
    fix.position = ui.minimap.position = cave._CLOSE
    if bad == 'gold':
        fix.position = (186.34, -474.42)
    fix.camera, fix.inlier = 221.3, .79
    state.frames = [('01', None)] * (1 if bad == 'single' else 2)
    icons = [ChestIndicator((634, 376), 1), ChestIndicator((912, 373), 2)]
    if bad == 'wrong_lid':
        icons[0].distance = 2
    if bad == 'zero':
        icons[0].distance = 0
    monkeypatch.setattr(cave, 'chest_indicators', lambda _: icons)
    read = OCR_MG_INTERACT.detect_and_ocr
    meter = SimpleNamespace(ocr_text={'wrong_meter': '1m', 'other_action': '交谈'}.get(bad, '2m'),
                            score=.85 if bad == 'low_confidence' else 1.,
                            center=(901, 395) if bad == 'shift' else (911, 395))
    monkeypatch.setattr(OCR_MG_INTERACT, 'detect_and_ocr', lambda image: read(image)+[meter])
    assert not cave.clear_lower_lids(ui, spec)
    if bad is None:
        ui.device.click.assert_called_once_with(390)
    else:
        ui.device.click.assert_not_called()
    assert not ui.chest_count


def test_inapplicable_layout_and_prior_gold_are_left_alone(scene):
    ui, spec, _, _ = scene
    assert cave.clear_lower_lids(ui, replace(spec, objects=spec.objects[:-1]))
    ui._active_route_record.entries[spec.to_route_target().key]['rewards'] = {'gold': True}
    assert cave.clear_lower_lids(ui, spec)
    ui.loop.assert_not_called()
    ui.device.click.assert_not_called()
