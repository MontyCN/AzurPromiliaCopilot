import time
from types import SimpleNamespace

import pytest

from alasio.testing.screenshot import image

from assets.map.control.asset import (
    MOUNT_ROULETTE_CHECK,
    MOUNT_ROULETTE_SNACK,
    SNACK_BAG_CHECK,
    SNACK_BAG_CLOSE,
    SNACK_BAG_ONEKEY,
)
from tasks.base.popup import MOUNT_ROULETTE_DISMISS
from tasks.base.ui import UI
from tasks.map.control.control import MapControl
from tasks.map.control.snack import (
    MOUNT_ROULETTE_HOLD_BUTTON,
    OCR_SNACK_AUTO_THRESHOLD,
    OCR_SNACK_BAG_TOTAL,
    SNACK_BAG_THRESHOLD_PLUS,
    MountSnackMixin,
)
from tasks.map.control.waypoint import Waypoint


class _FakeFeedHarness(MountSnackMixin):
    def __init__(self, frames, enable=True, threshold=30, skip_raw=True):
        self.frames = list(frames)
        self.idx = 0
        self.clicks = []
        self.long_clicks = []
        self.counts = {}
        settings = {'Enable': enable, 'SatietyThreshold': threshold, 'SkipIfOnlyRaw': skip_raw}
        self.config = SimpleNamespace(cross_get=lambda task, group, arg, default: {
            ('WorldExplore', 'MountFeed'): settings}[task, group][arg])
        self.joystick = SimpleNamespace(
            release=lambda: None,
            fly_vertical_release=lambda: None,
        )
        self.device = SimpleNamespace(
            image=object(),
            click=self._on_click,
            long_click=self._on_long_click,
        )

    @property
    def current(self):
        return self.frames[min(self.idx, len(self.frames) - 1)]

    def _advance(self):
        if self.idx + 1 < len(self.frames):
            self.idx += 1

    def _on_click(self, btn):
        name = getattr(btn, 'name', str(btn))
        self.clicks.append(name)
        self._advance()

    def _on_long_click(self, btn, duration=(1, 1.2)):
        name = getattr(btn, 'name', str(btn))
        self.long_clicks.append((name, duration))
        self._advance()

    def loop(self, timeout=None):
        for _ in range(40):
            yield

    def appear(self, asset, **kwargs):
        return asset in self.current.get('assets', set())

    def appear_then_click(self, asset, interval=0):
        if self.appear(asset):
            self._on_click(asset)
            return True
        return False

    def click_interval(self, btn, interval=0):
        self._on_click(btn)
        return True

    def is_in_main(self, interval=0):
        return bool(self.current.get('in_main', False))

    def is_mount_available(self):
        return bool(self.current.get('mount_avail', True))

    def ui_additional(self):
        return False

    def ui_goto_main(self):
        self.clicks.append('UI_GOTO_MAIN')

    def _nav_count(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1


class TestMountSnackScreenshots:
    @image('map/control/mount_roulette.webp')
    def test_mount_roulette_templates_and_popup_dismiss(self, main: UI):
        assert main.appear(MOUNT_ROULETTE_CHECK)
        assert main.appear(MOUNT_ROULETTE_SNACK)
        # Roulette overlay blocks character locomotion, so is_in_main() must be False
        assert not main.is_in_main()

        main._feeding_mount_snack = True
        assert not main.handle_mount_snack_overlay(interval=0)

        clicked = []
        main._feeding_mount_snack = False
        main.device.click = lambda btn, **kw: clicked.append(getattr(btn, 'name', str(btn)))
        assert main.handle_mount_snack_overlay(interval=0)
        assert clicked == [MOUNT_ROULETTE_DISMISS.name]

    @image('map/control/mount_snack_bag.webp')
    def test_snack_bag_templates_and_ocr_readers(self, main: UI):
        assert main.appear(SNACK_BAG_CHECK)
        assert main.appear(SNACK_BAG_ONEKEY)
        assert main.appear(SNACK_BAG_CLOSE)
        assert not main.is_in_main()

        assert OCR_SNACK_BAG_TOTAL.ocr_single_line(main.device.image) == 0
        assert OCR_SNACK_AUTO_THRESHOLD.ocr_single_line(main.device.image) == 31
        gains = MountSnackMixin._read_snack_row_gains(main.device.image)
        assert 38 in gains and 25 in gains and max(gains) == 38

        clicked = []
        main._feeding_mount_snack = False
        main.device.click = lambda btn, **kw: clicked.append(getattr(btn, 'name', str(btn)))
        assert main.handle_mount_snack_overlay(interval=0)
        assert clicked == [SNACK_BAG_CLOSE.name]


class TestMountSatietyDashAndFeed:
    def test_mount_can_dash_suppresses_sprint_below_ten_percent_satiety(self):
        mc = MapControl.__new__(MapControl)
        mc.config = SimpleNamespace(cross_get=lambda task, group, arg, default: default)
        mc.nav_flying = True
        mc.mount_dash_ready = lambda: True

        mc.mount_satiety = lambda: 0.0
        assert mc.mount_can_dash() is False
        assert mc._nav_mount_dash_due(Waypoint((100.0, 0.0)), (0.0, 0.0)) is False

        mc.mount_satiety = lambda: 0.09
        assert mc.mount_can_dash() is False

        mc.mount_satiety = lambda: 0.10
        assert mc.mount_can_dash() is True
        assert mc._nav_mount_dash_due(Waypoint((100.0, 0.0)), (0.0, 0.0)) is True

        mc.mount_satiety = lambda: None
        assert mc.mount_can_dash() is True

    def test_ensure_mount_fed_happy_path_stocks_bag_and_closes_overlays(self, monkeypatch):
        frames = [
            {'in_main': True, 'mount_avail': True, 'assets': set()},
            {'in_main': False, 'assets': {MOUNT_ROULETTE_CHECK, MOUNT_ROULETTE_SNACK}},
            {'in_main': False, 'assets': {SNACK_BAG_CHECK, SNACK_BAG_ONEKEY, SNACK_BAG_CLOSE},
             'total': 0, 'auto': 31, 'gains': [38, 25, 4]},
            {'in_main': False, 'assets': {SNACK_BAG_CHECK, SNACK_BAG_ONEKEY, SNACK_BAG_CLOSE},
             'total': 9120, 'auto': 31, 'gains': [25, 4]},
            {'in_main': False, 'assets': {MOUNT_ROULETTE_CHECK}},
            {'in_main': True, 'assets': set()},
        ]
        harness = _FakeFeedHarness(frames, enable=True, threshold=30, skip_raw=True)
        monkeypatch.setattr(OCR_SNACK_BAG_TOTAL, 'ocr_single_line', lambda _img: harness.current.get('total', 0))
        monkeypatch.setattr(OCR_SNACK_AUTO_THRESHOLD, 'ocr_single_line', lambda _img: harness.current.get('auto', 31))
        monkeypatch.setattr(harness, '_read_snack_row_gains', lambda _img: harness.current.get('gains', []))

        assert harness.ensure_mount_fed() is True
        assert [name for name, _ in harness.long_clicks] == [MOUNT_ROULETTE_HOLD_BUTTON.name]
        assert harness.clicks == [
            MOUNT_ROULETTE_SNACK.name,
            SNACK_BAG_ONEKEY.name,
            SNACK_BAG_CLOSE.name,
            MOUNT_ROULETTE_DISMISS.name,
        ]
        assert harness.counts.get('mount_feed') == 1
        assert harness._nav_mount_feed_cooldown_until > time.time() + 20.0

    @pytest.mark.usefixtures('slow_looks')
    def test_ensure_mount_fed_preserves_raw_ingredients_when_skip_if_only_raw_enabled(self, monkeypatch):
        frames = [
            {'in_main': True, 'mount_avail': True, 'assets': set()},
            {'in_main': False, 'assets': {MOUNT_ROULETTE_CHECK, MOUNT_ROULETTE_SNACK}},
            # Two consecutive reads confirm only +4 / +2 raw materials exist (no cooked dishes >= 10)
            {'in_main': False, 'assets': {SNACK_BAG_CHECK, SNACK_BAG_ONEKEY, SNACK_BAG_CLOSE},
             'total': 0, 'auto': 31, 'gains': [4, 2]},
            {'in_main': True, 'assets': set()},
        ]
        harness = _FakeFeedHarness(frames, enable=True, threshold=30, skip_raw=True)
        monkeypatch.setattr(OCR_SNACK_BAG_TOTAL, 'ocr_single_line', lambda _img: harness.current.get('total', 0))
        monkeypatch.setattr(OCR_SNACK_AUTO_THRESHOLD, 'ocr_single_line', lambda _img: harness.current.get('auto', 31))
        monkeypatch.setattr(harness, '_read_snack_row_gains', lambda _img: harness.current.get('gains', []))

        assert harness.ensure_mount_fed() is False
        assert SNACK_BAG_ONEKEY.name not in harness.clicks
        assert SNACK_BAG_CLOSE.name in harness.clicks
        assert harness._nav_mount_feed_cooldown_until > time.time() + 500.0

    def test_ensure_mount_fed_respects_disabled_toggle_and_raises_low_auto_threshold(self, monkeypatch):
        disabled = _FakeFeedHarness([{'in_main': True, 'mount_avail': True, 'assets': set()}], enable=False)
        assert disabled.ensure_mount_fed() is False
        assert disabled.long_clicks == []
        assert disabled.clicks == []

        frames = [
            {'in_main': True, 'mount_avail': True, 'assets': set()},
            {'in_main': False, 'assets': {MOUNT_ROULETTE_CHECK, MOUNT_ROULETTE_SNACK}},
            {'in_main': False, 'assets': {SNACK_BAG_CHECK, SNACK_BAG_ONEKEY, SNACK_BAG_CLOSE},
             'total': 0, 'auto': 20, 'gains': [25]},
            {'in_main': False, 'assets': {SNACK_BAG_CHECK, SNACK_BAG_ONEKEY, SNACK_BAG_CLOSE},
             'total': 0, 'auto': 31, 'gains': [25]},
            {'in_main': False, 'assets': {SNACK_BAG_CHECK, SNACK_BAG_ONEKEY, SNACK_BAG_CLOSE},
             'total': 4600, 'auto': 31, 'gains': []},
            {'in_main': True, 'assets': set()},
        ]
        harness = _FakeFeedHarness(frames, enable=True, threshold=30, skip_raw=True)
        monkeypatch.setattr(OCR_SNACK_BAG_TOTAL, 'ocr_single_line', lambda _img: harness.current.get('total', 0))
        monkeypatch.setattr(OCR_SNACK_AUTO_THRESHOLD, 'ocr_single_line', lambda _img: harness.current.get('auto', 31))
        monkeypatch.setattr(harness, '_read_snack_row_gains', lambda _img: harness.current.get('gains', []))

        assert harness.ensure_mount_fed() is True
        assert SNACK_BAG_THRESHOLD_PLUS.name in harness.clicks
        assert SNACK_BAG_ONEKEY.name in harness.clicks

    @image('map/control/hud_on_foot.webp')
    def test_nav_link_drop_syncs_live_minimap_camera_after_dismount(self, main: MapControl):
        from tasks.map.route.navmesh import LinkPoint

        seen_cameras = []
        seen_steers = []

        class Joystick:
            camera = 0.

            def steer(self, b, run=False):
                seen_cameras.append(self.camera)
                seen_steers.append((round(b), run))

            def jump(self):
                pass

            def release(self):
                pass

        class State:
            position = (500.0, -131.3)
            rotation = 170.
            camera = 176.

        class Tracker:
            position = (500.3, -127.1)
            camera = 176.

            def update(self, _img, rotation=False):
                return State()

        # Simulate stale map_camera=292 left over before dismount while live minimap cone is C:176
        main.map_camera = 292.
        main.nav_riding = False
        main.__dict__['minimap'] = Tracker()
        main.__dict__['joystick'] = Joystick()
        main.device.screenshot = lambda: main.device.image
        main.LINK_HOLD = {'drop': 0.1}
        main.LINK_SETTLE = 0.05

        assert main.nav_link('drop', LinkPoint(499.2, -127.8, 'drop', -4.6), (500.0, -131.3)) == 'over'
        assert seen_cameras[0] == 176.
        assert main.map_camera == 176.

    def test_full_speed_spire_cap_and_mounted_via_orbit_damping(self):
        from tasks.map.control.control import MountMotion
        from tasks.map.control.waypoint import GotoController

        mc = MapControl.__new__(MapControl)
        mc.device = SimpleNamespace(is_cloud_web=True)
        tuning = mc._nav_flight_tuning()
        # At full 8.0 m/s fed flight speed on CloudWeb, 0.61s * 8.0 = 4.88m carry must not be clipped at 3.3m
        lead = min(tuning['spire_cap_m'], tuning['spire_lead_s'] * 8.0)
        assert 4.7 <= lead <= 5.1

        ctrl = GotoController(Waypoint((39.8, -718.2), speed='run'), end=False, camera=330., motion=MountMotion)
        cmd1 = ctrl.step((40.1, -725.0), 0.0)
        assert cmd1.action == 'steer' and cmd1.run is True
        # 4.8m east of the via and past it: no turn at this speed reaches it, brake and start again
        assert ctrl.step((44.3, -717.8), 0.4).action == 'release'


