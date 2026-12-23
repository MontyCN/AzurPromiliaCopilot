from types import SimpleNamespace

import numpy as np
import pytest
from alasio.testing.screenshot import image

from assets.settings.asset import (
    SETTINGS_ADAPTIVE_OFF,
    SETTINGS_BOSS_INTRO_LABEL,
    SETTINGS_BOSS_INTRO_OFF,
    SETTINGS_DAMAGE_NUM_OFF,
    SETTINGS_GOTO_GRAPHICS,
    SETTINGS_GOTO_OTHER,
    SETTINGS_GRAPHICS_ON,
    SETTINGS_MINIMAP_LOCK_DIR,
    SETTINGS_MINIMAP_LOCK_LABEL,
    SETTINGS_OTHER_ON,
    SETTINGS_QUALITY_PERF,
)
from module.base.button import get_button
from module.base.lang import set_game_lang
from module.device.device import StuckAndClickMixin
from tasks.base.ui import UI
from tasks.tool import game_settings as gs_mod
from tasks.tool.game_settings import GameSettings, device_settings_fingerprint, ensure_game_settings_calibrated_once


class TestSettingsTemplates:
    @image('settings/settings_graphics.webp')
    def test_graphics_tab_templates(self, main: UI):
        assert main.appear(SETTINGS_GRAPHICS_ON) is True
        assert main.appear(SETTINGS_QUALITY_PERF) is True
        assert main.appear(SETTINGS_ADAPTIVE_OFF) is True
        assert main.appear(SETTINGS_DAMAGE_NUM_OFF) is True
        assert main.appear(SETTINGS_GOTO_OTHER) is True

    @image('settings/settings_other_top.webp')
    def test_other_tab_top_templates(self, main: UI):
        assert main.appear(SETTINGS_OTHER_ON) is True
        assert main.appear(SETTINGS_GOTO_GRAPHICS) is True
        assert main.appear(SETTINGS_BOSS_INTRO_LABEL) is True
        assert main.appear(SETTINGS_BOSS_INTRO_OFF) is True

    @image('settings/settings_other_bottom.webp')
    def test_other_tab_scrolled_templates(self, main: UI):
        assert main.appear(SETTINGS_OTHER_ON) is True
        assert main.appear(SETTINGS_MINIMAP_LOCK_LABEL) is True
        assert main.appear(SETTINGS_MINIMAP_LOCK_DIR) is True


def test_game_settings_dropdown_calibration_and_cloud_skip(monkeypatch):
    gs = GameSettings.__new__(GameSettings)
    clicked = []
    state = {'perf': False, 'adaptive': True}
    gs.config = SimpleNamespace(config_name='apc')
    gs.device = SimpleNamespace(
        image=np.zeros((720, 1280, 3), dtype=np.uint8),
        is_cloud_web=False,
        serial='127.0.0.1:16384',
        package='com.manjuu.promilia',
        click=lambda btn: (
            clicked.append(btn.name),
            state.__setitem__('perf', True) if btn.name == 'OPT_PERF' else None,
        ),
    )

    def _appear(asset, interval=0, similarity=None):
        if asset in (SETTINGS_GOTO_GRAPHICS, SETTINGS_GRAPHICS_ON):
            return True
        if asset is SETTINGS_QUALITY_PERF:
            return state['perf']
        if asset is SETTINGS_ADAPTIVE_OFF:
            return state['adaptive']
        return False

    gs.appear = _appear
    gs.appear_then_click = lambda asset, interval=0: False
    gs.click_interval = lambda btn, interval=0: clicked.append(btn.name) or True
    gs.loop = lambda timeout=10.0: iter(range(6))

    opt_btn = SimpleNamespace(name='OPT_PERF')
    monkeypatch.setattr(
        gs_mod.OCR_SETTINGS_DROPDOWN,
        'detect_and_ocr',
        lambda _img: [SimpleNamespace(ocr_text='高', button=SimpleNamespace(name='OPT_HIGH')),
                      SimpleNamespace(ocr_text='性能', button=opt_btn)],
    )

    res = gs._calibrate_graphics_tab(hide_damage=False)
    assert res == {'graphics_performance': True, 'adaptive_graphics_off': True}
    assert 'SETTINGS_QUALITY_DROPDOWN' in clicked
    assert 'OPT_PERF' in clicked

    # CloudWeb: 图像 tab absent -> skips cleanly without error
    gs.appear = lambda *_a, **_kw: False
    assert gs._calibrate_graphics_tab(hide_damage=False) == {}


def card(settings):
    """A config of another task, with the settings of the card 游戏设置一键校准"""
    def cross_get(task, group, arg, default=None):
        assert (task, group) == ('GameSettings', 'GameSettings')
        return settings.get(arg, default)
    return SimpleNamespace(config_name='apc', cross_get=cross_get)


def test_auto_calibrate_runs_once_per_device_fingerprint(monkeypatch, tmp_path):
    orig_state_file = gs_mod.settings_state_file
    monkeypatch.setattr(gs_mod, 'settings_state_file', lambda name: orig_state_file(name, folder=str(tmp_path)))
    calls = []

    def _fake_calibrate(self, **_kw):
        calls.append(1)
        fp = device_settings_fingerprint(self.config, self.device)
        st_file = gs_mod.settings_state_file(self.config.config_name)
        data = st_file.load()
        calibrated = dict(data.get('calibrated', {}))
        calibrated[fp] = {'time': 1, 'results': {'minimap_lock_dir': True}}
        data['calibrated'] = calibrated
        st_file.save(data)
        return {'minimap_lock_dir': True}

    monkeypatch.setattr(GameSettings, 'calibrate_in_game_settings', _fake_calibrate)

    settings = {'AutoCalibrate': True}
    ui = SimpleNamespace(
        config=card(settings),
        device=SimpleNamespace(
            is_cloud_web=False,
            serial='127.0.0.1:16384',
            package='com.manjuu.promilia',
            stuck_record_add=lambda _b: None,
            swipe=lambda *_a, **_kw: None,
        ),
        ui_goto_main=lambda: None,
    )

    assert ensure_game_settings_calibrated_once(ui) is True
    assert len(calls) == 1
    # Second login on the same device takes zero UI calibration calls. The first one after an update from a version
    # that did not write the options down stands for the present ones
    assert ensure_game_settings_calibrated_once(ui) is False
    assert ensure_game_settings_calibrated_once(ui) is False
    assert len(calls) == 1

    # An option changed on the card is applied at the next login, not only by a run of the tool by hand
    settings['HideDamageNumbers'] = True
    assert ensure_game_settings_calibrated_once(ui) is True
    assert len(calls) == 2


def test_calibration_writes_down_its_options(monkeypatch, tmp_path):
    orig_state_file = gs_mod.settings_state_file
    monkeypatch.setattr(gs_mod, 'settings_state_file', lambda name: orig_state_file(name, folder=str(tmp_path)))
    gs = object.__new__(GameSettings)
    gs.config = SimpleNamespace(config_name='apc')
    gs.device = SimpleNamespace(is_cloud_web=False, serial='s', package='p')
    gs.ui_ensure = lambda *_a, **_kw: None
    gs.appear = lambda *_a, **_kw: True
    gs._calibrate_graphics_tab = lambda **_kw: {'a': True}
    gs._calibrate_other_tab = lambda **_kw: {'b': True}
    gs.calibrate_in_game_settings(hide_damage=True, return_to_main=False)
    done, = gs_mod.settings_state_file('apc').load()['calibrated'].values()
    assert done['options'] == {'HideDamageNumbers': True, 'DisableBossIntro': True, 'LockMinimapDirection': True}


def test_auto_calibrate_gives_up_after_repeated_partial_results(monkeypatch, tmp_path):
    """A row the stream never shows must not cost a settings walk at every login."""
    orig_state_file = gs_mod.settings_state_file
    monkeypatch.setattr(gs_mod, 'settings_state_file', lambda name: orig_state_file(name, folder=str(tmp_path)))
    calls = []

    def _partial(self, **_kw):
        calls.append(1)
        fp = device_settings_fingerprint(self.config, self.device)
        st_file = gs_mod.settings_state_file(self.config.config_name)
        data = st_file.load()
        attempts = dict(data.get('attempts', {}))
        attempts[fp] = int(attempts.get(fp, 0)) + 1
        data['attempts'] = attempts
        st_file.save(data)
        return {'boss_intro_off': True, 'minimap_lock_dir': False}

    monkeypatch.setattr(GameSettings, 'calibrate_in_game_settings', _partial)
    ui = SimpleNamespace(
        config=card({'AutoCalibrate': True}),
        device=SimpleNamespace(
            is_cloud_web=True,
            serial='cloud',
            package='com.manjuu.promilia',
            stuck_record_add=lambda _b: None,
            swipe=lambda *_a, **_kw: None,
        ),
        ui_goto_main=lambda: None,
    )
    for _ in range(5):
        ensure_game_settings_calibrated_once(ui)
    assert len(calls) == gs_mod.AUTO_CALIBRATE_MAX_ATTEMPTS


def test_stuck_mixin_logs_near_miss_watched_template_hint(monkeypatch):
    from alasio.logger import logger

    class _DummyStuckDevice(StuckAndClickMixin):
        def __init__(self):
            self.detect_record = set()
            self._detect_assets = {}
            self.image = np.full((720, 1280, 3), 120, dtype=np.uint8)

    dev = _DummyStuckDevice()
    # Create a synthetic 24x24 gradient template and embed a slightly perturbed (~0.78 sim) copy in dev.image
    grad = np.tile(np.linspace(40, 220, 24, dtype=np.uint8), (24, 1))
    tmpl_rgb = np.stack([grad, grad, grad], axis=-1)
    noisy = grad.copy()
    noisy[:8, :] = 180
    dev.image[100:124, 200:224] = np.stack([noisy, noisy, noisy], axis=-1)

    fake_tmpl = SimpleNamespace(
        image=tmpl_rgb,
        image_luma=grad,
        get_search=lambda _s: (180, 80, 250, 150),
    )
    fake_asset_obj = type('FakeAsset', (), {
        'templates': (fake_tmpl,),
        'search': (180, 80, 250, 150),
        '__str__': lambda self: 'FAKE_NEAR_MISS',
    })()

    warnings = []
    monkeypatch.setattr(logger, 'warning', lambda msg: warnings.append(str(msg)))
    dev.stuck_record_add(fake_asset_obj)
    # Also register a real Button(Asset) to exercise real TemplateState.search resolution
    from alasio.base.image.imfile import image_load
    from module.base.button import get_button

    real_btn = get_button(SETTINGS_QUALITY_PERF)
    gfx_shot = image_load('collection/settings/settings_graphics.webp').copy()
    # Slightly perturb the 性能 area so it scores ~0.78 near-miss
    x1, y1, x2, y2 = real_btn.area
    gfx_shot[y1:y1 + 8, x1:x2] = 245
    dev2 = _DummyStuckDevice()
    dev2.image = gfx_shot
    dev2.stuck_record_add(real_btn)

    dev._log_near_miss_templates()
    dev2._log_near_miss_templates()
    assert any('FAKE_NEAR_MISS=' in w for w in warnings)
    assert any('SETTINGS_QUALITY_PERF=' in w for w in warnings)
    assert any('Graphics Quality = Performance' in w for w in warnings)


class TestSettingsTemplatesJP:
    """The JP client: same layout, its own words (パフォーマンス / OFF / 非表示 / 閉じる / 方向固定)."""

    @pytest.fixture(autouse=True)
    def jp(self):
        set_game_lang('jp')
        yield
        set_game_lang('cn')

    @image('settings/jp_graphics_set.webp')
    def test_graphics_tab_calibrated(self, main: UI):
        assert main.appear(SETTINGS_GRAPHICS_ON) is True
        assert main.appear(SETTINGS_QUALITY_PERF) is True
        assert main.appear(SETTINGS_ADAPTIVE_OFF) is True
        assert main.appear(SETTINGS_DAMAGE_NUM_OFF) is True
        assert main.appear(SETTINGS_GOTO_OTHER) is True

    @image('settings/jp_graphics_default.webp')
    def test_graphics_tab_default_is_not_calibrated(self, main: UI):
        assert main.appear(SETTINGS_GRAPHICS_ON) is True
        assert main.appear(SETTINGS_QUALITY_PERF) is False
        assert main.appear(SETTINGS_ADAPTIVE_OFF) is False
        assert main.appear(SETTINGS_DAMAGE_NUM_OFF) is False

    @image('settings/jp_other_top_off.webp')
    def test_other_tab_boss_intro_off(self, main: UI):
        assert main.appear(SETTINGS_OTHER_ON) is True
        assert main.appear(SETTINGS_GOTO_GRAPHICS) is True
        assert main.appear(SETTINGS_BOSS_INTRO_LABEL) is True
        assert main.appear(SETTINGS_BOSS_INTRO_OFF) is True

    @image('settings/jp_other_top_on.webp')
    def test_other_tab_boss_intro_on_is_not_off(self, main: UI):
        assert main.appear(SETTINGS_BOSS_INTRO_LABEL) is True
        # other rows of the page show a selected 閉じる too, only the boss intro row counts
        row = get_button(SETTINGS_BOSS_INTRO_LABEL).area
        search = (970, row[1] - 12, 1090, row[3] + 12)
        assert not get_button(SETTINGS_BOSS_INTRO_OFF).match(main.device.image, search=search)

    @image('settings/jp_other_bottom.webp')
    def test_other_tab_minimap_lock(self, main: UI):
        assert main.appear(SETTINGS_OTHER_ON) is True
        assert main.appear(SETTINGS_MINIMAP_LOCK_LABEL) is True
        assert main.appear(SETTINGS_MINIMAP_LOCK_DIR) is True

    def test_option_words_follow_the_language(self):
        assert gs_mod.option_words('性能', 'パフォーマンス') == ('パフォーマンス',)
        set_game_lang('cn')
        assert gs_mod.option_words('性能', 'パフォーマンス') == ('性能',)
