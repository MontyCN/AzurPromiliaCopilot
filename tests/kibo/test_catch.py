from alasio.testing.screenshot import image
import numpy as np
import pytest

from assets.kibo.catch.asset import STARLINK_ENTER, STARLINK_EXIT, STARLINK_SUCCESS

from module.base.button import get_button
from module.device.device import StuckAndClickMixin
from module.exception import GameTooManyClickError
from tasks.base.page import page_get_pet, page_main, page_starlink
from tasks.kibo.catch import CardSlot, KiboCatchUI, boss_aim_sweep, card_family
from tasks.kibo.keywords import KiboSpecies

# The cards of the account the screenshots were taken on, weakest first:
# 奇特 (green) 73, 珍贵 (blue) 7, 出众 (blue, framed) 10, purple 4, gold 5
COLUMN = [('green', 73), ('blue', 7), ('blue', 10), ('purple', 4), ('gold', 5)]


def column(main):
    slots = main.starlink_cards()
    return [(slot.family, slot.count) for slot in slots], [slot.index for slot in slots if slot.selected]


class TestStarlinkMode:
    @image('kibo/starlink_day.webp')
    def test_day(self, main: KiboCatchUI):
        assert main.is_in_starlink()
        assert not main.is_in_main()
        assert main.ui_get_current_page() == page_starlink
        assert not main.is_target_locked()
        assert main.starlink_rate() == 0
        assert column(main) == (COLUMN, [0])

    @image('kibo/starlink_night.webp')
    def test_night(self, main: KiboCatchUI):
        assert main.is_in_starlink()
        assert main.ui_get_current_page() == page_starlink
        assert not main.is_target_locked()
        assert column(main) == (COLUMN, [0])

    @image('kibo/starlink_card2.webp')
    def test_second_card_selected(self, main: KiboCatchUI):
        # The selected card is drawn bigger, the cards before it move up
        assert main.is_in_starlink()
        assert column(main) == (COLUMN, [1])

    @image('kibo/starlink_bright.webp')
    def test_bright_scene(self, main: KiboCatchUI):
        # The white fur of the mount behind the translucent buttons: the card column tells
        assert main.is_in_starlink()
        assert main.ui_get_current_page() == page_starlink
        assert main.handle_starlink_exit()
        assert [button.name for button in main.device.clicks] == ['STARLINK_EXIT']

    @image('kibo/starlink_mounted.webp')
    def test_mounted(self, main: KiboCatchUI):
        # Riding a mount the throw button sits further left, a kibo is near the crosshair
        assert main.is_in_starlink()
        assert main.ui_get_current_page() == page_starlink
        assert column(main) == ([('green', 73), ('blue', 7), ('blue', 10), ('purple', 4), ('gold', 5)], [0])

    @image('kibo/world_catch_notice.webp')
    def test_catch_notice(self, main: KiboCatchUI):
        # A kibo of a species caught before: no showcase, the notice on the world HUD
        assert main.is_in_main()
        assert main.handle_catch_notice()
        assert main.caught_kibo == KiboSpecies.find('嘟噜')

    @image('kibo/world_after_catch.webp')
    def test_world(self, main: KiboCatchUI):
        # The world HUD after a catch, with the 新发现 notice of the new species
        assert not main.is_in_starlink()
        assert main.is_in_main()
        assert main.ui_get_current_page() == page_main


class TestTarget:
    @image('kibo/starlink_locked_day.webp')
    def test_locked(self, main: KiboCatchUI):
        assert main.is_target_locked()
        assert main.is_target_aimed()
        assert main.starlink_rate() == 100

    @image('kibo/starlink_locked_held.webp')
    def test_locked_aiming(self, main: KiboCatchUI):
        # While the throw button is held its glyph follows the finger, the column stays
        assert main.is_in_starlink()
        assert main.is_target_locked()
        assert main.is_target_aimed()
        assert main.starlink_rate() == 100
        assert column(main) == (COLUMN, [0])

    @image('kibo/starlink_selected_progress.webp')
    def test_selected_progress_row(self, main: KiboCatchUI):
        # Night, a species caught before: the orange 奇波星结进度 row 5/5 pushes the bonus rows down
        assert main.is_in_starlink()
        assert main.is_target_locked()
        assert main.is_target_aimed()
        assert main.starlink_rate() == 64.2

    @image('kibo/starlink_lock_fading.webp')
    def test_fading(self, main: KiboCatchUI):
        # The crosshair left the kibo (behind a tree), the rate fades to grey: no throw here
        assert not main.is_target_locked()
        assert not main.is_target_aimed()
        assert main.starlink_rate() == 0


class TestCardChoice:
    @image('kibo/starlink_day.webp')
    def test_cheapest(self, main: KiboCatchUI):
        slots = main.starlink_cards()
        assert main.card_choose(slots).index == 0
        assert main.card_choose(slots, reserve=72).index == 0
        # 73 green cards kept, the next card above the reserve is the weakest blue one
        assert main.card_choose(slots, reserve=73) is None
        assert main.card_choose(slots, reserve=6).index == 0

    @image('kibo/starlink_day.webp')
    def test_family(self, main: KiboCatchUI):
        slots = main.starlink_cards()
        assert main.card_choose(slots, card='blue').index == 1
        assert main.card_choose(slots, card='blue', reserve=7).index == 2
        assert main.card_choose(slots, card='gold').index == 4
        assert main.card_choose(slots, card='gold', reserve=5) is None
        assert main.card_choose(slots, card='white') is None

    @image('kibo/starlink_day.webp')
    def test_boss_choice_and_chromatic_excluded(self, main: KiboCatchUI):
        slots = main.starlink_cards()
        # 'boss' chooses purple before gold
        assert main.card_choose(slots, card='boss', reserve=3).family == 'purple'
        # When purple hits reserve=4, falls back to gold (count=5 > 4)
        assert main.card_choose(slots, card='boss', reserve=4).family == 'gold'
        # Both purple (4) and gold (5) <= reserve=5 -> None
        assert main.card_choose(slots, card='boss', reserve=5) is None

        # Chromatic (`1000091`) and unknown slots must NEVER be chosen by any mode
        chromatic = CardSlot(index=9, family='chromatic', count=99, selected=False, button=None)
        unknown = CardSlot(index=10, family='', count=99, selected=False, button=None)
        assert main.card_choose([chromatic, unknown], card='cheapest', reserve=0) is None
        assert main.card_choose([chromatic, unknown], card='boss', reserve=0) is None
        assert main.card_choose([chromatic, unknown], card=('purple', 'gold'), reserve=0) is None

    def test_card_family_detects_chromatic_pastel(self):
        # Simulate 1000091 幻彩的星结卡 pastel highlight pixels (magenta/cyan/gold/blue blend)
        img = np.zeros((100, 100, 3), dtype=np.uint8)
        img[:, :] = (110, 140, 220)       # Base cyan-blue hue ~105
        img[:35, :] = (240, 175, 225)     # Pastel pink highlight
        img[35:65, :] = (235, 215, 160)   # Pale gold highlight
        assert card_family(img, (10, 10, 90, 90)) == 'chromatic'


class TestGetPet:
    @image('kibo/get_pet.webp')
    def test_get_pet(self, main: KiboCatchUI):
        assert main.is_get_pet()
        assert not main.is_in_starlink()
        assert main.ui_get_current_page() == page_get_pet
        assert main.handle_get_pet()
        assert main.caught_kibo == KiboSpecies.find('嘟噜')
        assert [button.name for button in main.device.clicks] == ['GET_PET_CLOSE']


class TestSuccess:
    @image('kibo/world_starlink_success.webp')
    def test_banner(self, main: KiboCatchUI):
        # Riding a mount, a kibo caught before: the StarLink banner on the world HUD, no showcase follows
        assert main.appear(STARLINK_SUCCESS)
        assert main.is_in_main()
        assert not main.is_in_starlink()

    @image('kibo/starlink_locked_day.webp')
    def test_no_banner(self, main: KiboCatchUI):
        assert not main.appear(STARLINK_SUCCESS)

    # In star-link mode the banner plays in the middle of the screen, larger and over the scene (live 12-20: two camp
    # butterflies caught at 96 / 100 % read as "not caught" without it)
    @image('kibo/starlink_banner_in_mode.webp')
    def test_banner_in_starlink(self, main: KiboCatchUI):
        assert main.appear(STARLINK_SUCCESS)

    @image('kibo/starlink_banner_in_mode2.webp')
    def test_banner_in_starlink_2(self, main: KiboCatchUI):
        assert main.appear(STARLINK_SUCCESS)

    # The banner rises over the kibo, anywhere on the screen, and plays on the world HUD after star-link closes
    # (live 12-21: 14 catches read as missed)
    @image('kibo/starlink_banner_in_mode3.webp')
    def test_banner_in_starlink_high(self, main: KiboCatchUI):
        assert main.appear(STARLINK_SUCCESS)

    @image('kibo/starlink_banner_064146.webp')
    def test_banner_in_starlink_forest(self, main: KiboCatchUI):
        assert main.appear(STARLINK_SUCCESS)

    @image('kibo/starlink_banner_062947.webp')
    def test_banner_world_dark(self, main: KiboCatchUI):
        assert main.appear(STARLINK_SUCCESS)

    @image('kibo/starlink_banner_064918.webp')
    def test_banner_world_water(self, main: KiboCatchUI):
        assert main.appear(STARLINK_SUCCESS)

    @image('kibo/starlink_butterfly_locked.webp')
    def test_no_banner_butterfly_locked(self, main: KiboCatchUI):
        assert not main.appear(STARLINK_SUCCESS)


class TestSweep:
    def test_one_stroke(self):
        from tasks.kibo.catch import aim_sweep
        points = list(aim_sweep())
        # Continuous 3-elevation stroke covering horizon (0), ground (+24), and uphill/tall (-24)
        assert points[0] == (0, 0)
        assert max(p[0] for p in points) == 210 and min(p[0] for p in points) == -300
        assert {p[1] for p in points} == {-24, 0, 24}
        assert points[-1] == (0, 0)
        steps = [abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in zip(points, points[1:])]
        assert max(steps) <= 32

    def test_boss_aim_sweep(self):
        points = list(boss_aim_sweep())
        assert points[0] == (0, -18)
        assert max(p[0] for p in points) <= 210 and min(p[0] for p in points) >= -300
        assert {p[1] for p in points} == {-18, 0, 24}
        assert 12 < len(points) <= 45

    def test_wild_fly_sweep_and_glare_rejection(self):
        from types import SimpleNamespace
        from tasks.kibo.catch import wild_fly_sweep

        pts = list(wild_fly_sweep())
        assert pts[0] == (0, -35)
        assert {p[1] for p in pts} == {-60, -35, 0, 22}
        assert pts[-1] == (0, 0)

        # card_choose with min_index steps up through non-boss tiers (white/green/blue) ONLY, NEVER purple/gold
        slots = [
            CardSlot(index=0, family='green', count=50, selected=True, button=None),
            CardSlot(index=1, family='green', count=30, selected=False, button=None),
            CardSlot(index=2, family='blue', count=29, selected=False, button=None),
            CardSlot(index=3, family='purple', count=19, selected=False, button=None),
            CardSlot(index=4, family='gold', count=4, selected=False, button=None),
        ]
        assert KiboCatchUI.card_choose(slots, card='cheapest', reserve=5, min_index=1).index == 1
        assert KiboCatchUI.card_choose(slots, card='cheapest', reserve=5, min_index=2).index == 2
        assert KiboCatchUI.card_choose(slots, card='cheapest', reserve=5, min_index=3) is None

        # Bright solid-white sky in RATE_AREA must NOT trigger is_target_locked()
        sky = np.full((720, 1280, 3), 255, dtype=np.uint8)
        ui = KiboCatchUI.__new__(KiboCatchUI)
        ui.device = SimpleNamespace(image=sky)
        assert ui.is_target_locked() is False

        # starlink_aim() must NOT throw on 0.0% rate without LOCK_BONUS
        class _DummyHold:
            def __init__(self):
                self.offset = (0, 0)
                self.released = False
                self.cancelled = False

            def release(self):
                self.released = True

            def cancel(self):
                self.cancelled = True

        hold = _DummyHold()

        class _GlareStub(KiboCatchUI):
            def aim_probe(self, h, offset, settle=None):
                return False

            def __init__(self):
                self.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))

            def aim_hold(self):
                return hold

            def aim_lock_still(self, h):
                return True

            def starlink_rate(self):
                return 0.0

            def appear(self, button, *args, **kwargs):
                return False

        glare = _GlareStub()
        assert glare.starlink_aim() is False
        assert hold.cancelled is True and hold.released is False


class _StubTimer:
    """Deterministic frame-driven Timer replacement for catch() loop unit tests."""

    def __init__(self, limit, count=0):
        self.limit = limit
        self._ticks = 0
        self._started = False

    def start(self):
        if not self._started:
            self._started = True
            self._ticks = 0
        return self

    def reset(self):
        self._started = True
        self._ticks = 0
        return self

    def clear(self):
        self._started = False
        self._ticks = 0
        return self

    def started(self):
        return self._started

    def reached(self):
        if not self._started:
            return False
        self._ticks += 1
        # Map real seconds to deterministic tick counts so throw_timer(3) < settle_timer(7) < miss_timer(8)
        return self._ticks >= int(self.limit)


class _StubStock:
    def __init__(self, counts):
        self.counts = dict(counts)
        self.saved = 0

    def set_card(self, card_id, count):
        self.counts[card_id] = count

    def consume(self, card_id, amount=1):
        self.counts[card_id] = max(0, self.counts.get(card_id, 0) - amount)

    def save(self):
        self.saved += 1


class _StubRecord:
    def __init__(self):
        self.counts = {}

    def count(self, species):
        return self.counts.get(species.id)

    def set(self, species, count):
        self.counts[species.id] = count

    def caught(self, species):
        self.counts[species.id] = self.counts.get(species.id, 0) + 1

    def save(self):
        pass


class _StubCatchUI(KiboCatchUI):
    def __init__(self, *, aim_rate=100.0, card_counts=(25, 24), locked_seq=(), notice_species=None, progress=None):
        self.progress = progress
        self._record = _StubRecord()
        self.in_starlink = True
        self.aim_rate_val = aim_rate
        self.card_counts = list(card_counts)
        self.count_calls = 0
        self.locked_seq = list(locked_seq)
        self.locked_idx = 0
        self.notice_species = notice_species
        self.notice_calls = 0
        self.exit_calls = 0
        self.kibo_sighted = {'plate_y': 340, 'bearing': 120, 'runs': 0}
        self._last_slot_cards = {2: 1000083}
        self._stock = _StubStock({1000083: self.card_counts[0]})
        self.aim_offsets = []
        self.device = StuckAndClickMixin()
        self.device.click_record_clear()

    def loop(self, skip_first=True):
        for i in range(60):
            yield i

    def is_in_main(self):
        return not self.in_starlink

    def is_in_starlink(self):
        return self.in_starlink

    def handle_get_pet(self, interval=3):
        return False

    def appear(self, button, *args, **kwargs):
        return False

    def handle_catch_notice(self):
        self.notice_calls += 1
        if not self.in_starlink and self.notice_species is not None:
            self.caught_kibo = self.notice_species
            return True
        return False

    def handle_starlink_exit(self):
        self.exit_calls += 1
        self.in_starlink = False
        return True

    def is_target_locked(self):
        if self.locked_idx < len(self.locked_seq):
            val = self.locked_seq[self.locked_idx]
            self.locked_idx += 1
            return val
        return False

    def starlink_card_set(self, card='cheapest', reserve=0, skip_first_screenshot=True):
        return CardSlot(index=2, family='blue', count=self.card_counts[0], selected=True, button=None)

    def starlink_card_count(self):
        idx = min(self.count_calls + 1, len(self.card_counts) - 1)
        self.count_calls += 1
        return self.card_counts[idx]

    def starlink_aim(self, sweep=None, centre=False, offset=(0, 0), use_plates=True, **kwargs):
        self.aim_offsets.append(offset)
        self.aim_last = None
        self.aim_progress = self.progress
        goal = kwargs.get('goal')
        self.aim_full = goal is not None and self.progress is not None and self.progress >= goal
        if self.aim_full:
            return False
        self.aim_how = 'sweep'
        self.aim_rate = self.aim_rate_val
        return True

    def kibo_card_stock(self):
        return self._stock

    def kibo_catch_record(self):
        return self._record

    def kibo_codex_add(self, species):
        self.codex_added = species


class _SlowCatchUI(_StubCatchUI):
    """On a slow host: the star-link button and its X take two taps each. `opens` False: star-link stays closed"""
    opens = True

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.in_starlink = False
        self.taps = 0

    def tap(self, button, opened):
        self.device.handle_control_check(get_button(button))
        self.taps += 1
        if self.taps % 2 == 0:
            self.in_starlink = opened
        return True

    def handle_starlink_enter(self):
        return self.tap(STARLINK_ENTER, self.opens)

    def handle_starlink_exit(self):
        return self.tap(STARLINK_EXIT, False)

    def is_kibo_box_full_toast(self):
        return False

    def starlink_aim(self, **kwargs):
        # No kibo under the crosshair
        self.aim_low_rate = self.aim_full = False
        return False


class TestClickRecord:
    @pytest.fixture(autouse=True)
    def timers(self, monkeypatch):
        monkeypatch.setattr('tasks.kibo.catch.Timer', _StubTimer)

    def test_many_catches_at_one_place(self):
        ui = _SlowCatchUI()
        for _ in range(15):
            assert ui.catch(card='blue', reserve=5, throws=3) == 'none'
        assert ui.taps == 60 and not ui.device.click_record

    def test_starlink_that_does_not_open(self):
        ui = _SlowCatchUI()
        ui.opens = False
        with pytest.raises(GameTooManyClickError):
            for _ in range(15):
                assert ui.catch(card='blue', reserve=5, throws=3) == 'refused'


class TestCatchCardConsumption:
    def test_100pct_card_consumed_is_caught_and_reads_notice_on_main(self, monkeypatch):
        import tasks.kibo.catch as catch_mod
        monkeypatch.setattr(catch_mod, 'Timer', _StubTimer)
        species = KiboSpecies.find('嘟噜')
        ui = _StubCatchUI(aim_rate=100.0, card_counts=(25, 24), notice_species=species)
        res = ui.catch(card='blue', reserve=5, throws=3)
        assert res == 'caught'
        assert ui.exit_calls == 1
        assert ui.notice_calls >= 1
        assert ui.caught_kibo == species
        assert len(ui.throws_log) == 1
        assert ui.throws_log[0]['result'] == 'caught'
        # Stock must be synced once to 24 (not double-decremented to 23)
        assert ui._stock.counts[1000083] == 24
        assert ui._stock.saved == 1

    def test_goal_keeps_the_card(self, monkeypatch):
        import tasks.kibo.catch as catch_mod
        monkeypatch.setattr(catch_mod, 'Timer', _StubTimer)
        ui = _StubCatchUI(progress=5)
        assert ui.catch(card='blue', reserve=5, throws=3, goal=5) == 'full'
        assert ui.throws_log == [] and ui._stock.counts[1000083] == 25

    @pytest.mark.parametrize('progress, goal, count', [(0, 1, 1), (3, 5, 4), (5, None, 6), (None, 5, 1)])
    def test_catch_counts(self, monkeypatch, progress, goal, count):
        import tasks.kibo.catch as catch_mod
        monkeypatch.setattr(catch_mod, 'Timer', _StubTimer)
        species = KiboSpecies.find('嘟噜')
        ui = _StubCatchUI(notice_species=species, progress=progress)
        assert ui.catch(card='blue', reserve=5, throws=3, goal=goal) == 'caught'
        assert ui._record.count(species) == count
        assert ui.codex_added == species

    def test_low_rate_card_consumed_remains_hit_failed_or_escaped(self, monkeypatch):
        import tasks.kibo.catch as catch_mod
        monkeypatch.setattr(catch_mod, 'Timer', _StubTimer)
        ui = _StubCatchUI(aim_rate=48.2, card_counts=(25, 24))
        res = ui.catch(card='blue', reserve=5, throws=3, stop_on_escape=True)
        assert res == 'escaped'
        assert len(ui.throws_log) == 1
        assert ui.throws_log[0]['result'] == 'hit_failed'
        assert ui._stock.counts[1000083] == 24

    def test_inflight_miss_refunding_after_throw_timer_is_not_false_catch(self, monkeypatch):
        import tasks.kibo.catch as catch_mod
        monkeypatch.setattr(catch_mod, 'Timer', _StubTimer)
        # Locked stays True -> throw_timer(3) fires before settle_timer(7).
        # First card count read sees 22 (in-flight), second read after settle sees 23 (refunded).
        ui = _StubCatchUI(
            aim_rate=100.0,
            card_counts=(23, 22, 23),
            locked_seq=[True] * 20,
        )
        res = ui.catch(card='blue', reserve=5, throws=1)
        assert res == 'missed'
        assert len(ui.throws_log) == 1
        assert ui.throws_log[0]['result'] == 'miss_refunded'
        assert ui._stock.counts[1000083] == 23

    def test_retry_aim_uses_half_offset_ahead(self):
        class _DummyHold:
            def __init__(self):
                self.offset = (0, 0)
                self.released = False
                self.cancelled = False

            def release(self):
                self.released = True

            def cancel(self):
                self.cancelled = True

            cancel_x = cancel

        hold = _DummyHold()
        probed = []

        class _AimStub(KiboCatchUI):
            def __init__(self):
                pass

            def aim_hold(self):
                return hold

            def aim_probe(self, h, pt, settle=None):
                probed.append(pt)
                h.offset = pt
                return True

            def starlink_rate(self):
                return 100.0

            def starlink_progress(self):
                return self.progress

        ui = _AimStub()
        ui.progress = 5
        assert ui.starlink_aim(offset=(0, 28), goal=5) is False
        assert ui.aim_full and hold.cancelled and not hold.released
        probed.clear()
        ui.progress = 4
        assert ui.starlink_aim(offset=(0, 28), goal=5)
        assert not ui.aim_full
        assert probed == [(0, 14)]
        assert ui.aim_how == 'ahead+offset'
        assert hold.released is True

    def test_catch_notice_dynamic_ocr_offset(self, monkeypatch):
        import tasks.kibo.catch as catch_mod
        from types import SimpleNamespace

        seen_areas = []

        class _FakeOcr:
            def __init__(self, area, name=''):
                seen_areas.append(area)

            def ocr_single_line(self, img):
                return '嘟噜'

        monkeypatch.setattr(catch_mod, 'Ocr', _FakeOcr)
        monkeypatch.setattr('module.base.base.get_button', lambda btn: SimpleNamespace(button=(65, 454, 150, 490)))

        class _NoticeStub(KiboCatchUI):
            def __init__(self):
                self.caught_kibo = None
                self.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))

            def appear(self, button, *args, **kwargs):
                return True

        ui = _NoticeStub()
        assert ui.handle_catch_notice() is True
        assert ui.caught_kibo == KiboSpecies.find('嘟噜')
        # Shifted by dx=+10, dy=+10 from base (110, 382, 350, 410)
        assert seen_areas == [(120, 392, 360, 420)]

    def test_aim_find_keeps_lock_without_plate_drift_and_recovers_on_retry(self):
        class _DummyHold:
            def __init__(self):
                self.offset = (0, 0)
                self.moves = []
                self.released = False

            def move(self, pt, wait=0):
                self.offset = pt
                self.moves.append(pt)

            def release(self):
                self.released = True

            def cancel(self):
                pass

        # 1. On offset=(0, 0), aim_find lock throws immediately without letting aim_plate drift camera away
        hold1 = _DummyHold()
        plate_called = []

        class _SweepKeepStub(KiboCatchUI):
            def __init__(self):
                pass

            def aim_hold(self):
                return hold1

            def aim_lock_still(self, h):
                return h.offset == (102, 24)

            def aim_nudge(self, h):
                return False

            def aim_plate(self, h, offset=(0, 0)):
                plate_called.append((h.offset, offset))
                h.move((300, 0))
                return False

            def aim_find(self, h, sweep=None):
                h.move((102, 24))
                return True

            def starlink_rate(self):
                return 100.0

            def starlink_progress(self):
                return None

        ui1 = _SweepKeepStub()
        assert ui1.starlink_aim(offset=(0, 0))
        assert ui1.aim_how == 'sweep'
        # Only tried pre-sweep at (0, 0), never after aim_find locked at (102, 24)
        assert plate_called == [((0, 0), (0, 0))]
        assert hold1.offset == (102, 24)

        # 2. On retry offset!=(0, 0), if aim_plate drifts and fails, restore found_offset before final lock check
        plate_called.clear()
        hold2 = _DummyHold()

        class _SweepRecoverStub(_SweepKeepStub):
            def aim_hold(self):
                return hold2

            def aim_probe(self, h, pt, settle=None):
                return False

        ui2 = _SweepRecoverStub()
        assert ui2.starlink_aim(offset=(0, 14))
        assert ui2.aim_how == 'sweep'
        assert plate_called == [((0, 0), (0, 14)), ((102, 24), (0, 14))]
        assert hold2.offset == (102, 24)
        assert hold2.moves[-1] == (102, 24)


class TestStarlinkCardScrollAndBoxFull:
    def _make_slots(self, specs, selected_idx=0):
        from module.base.button import ClickButton
        return [
            CardSlot(
                index=i,
                family=fam,
                count=cnt,
                selected=(i == selected_idx),
                button=ClickButton((20, 100 + i * 70, 80, 160 + i * 70), name=f'CARD_SLOT_{i}'),
            )
            for i, (fam, cnt) in enumerate(specs)
        ]

    def test_starlink_card_set_truncated_viewport_scrolls_to_purple_without_zeroing(self, tmp_path, monkeypatch):
        from types import SimpleNamespace
        import tasks.kibo.catch as catch_mod
        from module.config.config_file import ConfigFile
        from tasks.kibo.stock import CardStockRecord

        swipes = []

        class _FakeBuilder:
            def __init__(self, device, contact=0):
                self.ops = []

            def down(self, x, y):
                self.ops.append(('down', x, y))
                return self

            def move(self, x, y):
                self.ops.append(('move', x, y))
                return self

            def up(self):
                self.ops.append(('up',))
                return self

            def commit(self):
                return self

            def wait(self, ms):
                return self

            def send(self):
                swipes.append(self.ops)

        monkeypatch.setattr(catch_mod, 'TouchBuilder', _FakeBuilder)
        monkeypatch.setattr(catch_mod, 'Timer', _StubTimer)

        top5 = [('white', 10), ('green', 50), ('green', 12), ('blue', 7), ('blue', 9)]
        scrolled5 = [('green', 12), ('blue', 7), ('blue', 9), ('purple', 15), ('gold', 8)]

        class _ScrollStub(KiboCatchUI):
            def __init__(self, stock_record, frames):
                self._stock = stock_record
                self._frames = list(frames)
                self.clicks = []
                self.device = SimpleNamespace(
                    image=np.zeros((720, 1280, 3), dtype=np.uint8),
                    click=lambda btn: self.clicks.append(btn.name),
                )

            def loop(self, skip_first=True):
                for i in range(20):
                    yield i

            def kibo_card_stock(self):
                return self._stock

            def starlink_cards(self):
                return self._frames.pop(0) if len(self._frames) > 1 else self._frames[0]

            def get_interval_timer(self, button, interval=2):
                return SimpleNamespace(reached=lambda: True)

            def interval_reset(self, button, interval=2):
                pass

        # Case A: Prior stock knows purple=15, gold=8; top 5 slots hide them -> must NOT zero & must scroll and pick
        stock_a = CardStockRecord(ConfigFile('a', 'cards', folder=str(tmp_path)))
        stock_a.update_counts({1000001: 10, 1000002: 50, 1000004: 15, 1000005: 8}, full=False, now=100)
        ui_a = _ScrollStub(
            stock_a,
            [
                self._make_slots(top5, selected_idx=0),
                self._make_slots(scrolled5, selected_idx=0),
                self._make_slots(scrolled5, selected_idx=3),
            ],
        )
        chosen = ui_a.starlink_card_set(card='boss', reserve=5)
        assert chosen is not None and chosen.family == 'purple' and chosen.count == 15
        assert len(swipes) == 1
        assert ui_a.clicks == ['CARD_SLOT_3']
        # White & green weak scrolled off top were preserved, purple & gold preserved/updated
        assert stock_a.count(1000001) == 10
        assert stock_a.count(1000002) == 50
        assert stock_a.count(1000004) == 15
        assert stock_a.count(1000005) == 8

        # Case B: Fresh empty stock -> truncated top 5 must NOT block scroll after update_slots makes stock.known=True
        swipes.clear()
        stock_b = CardStockRecord(ConfigFile('b', 'cards', folder=str(tmp_path)))
        assert not stock_b.known
        ui_b = _ScrollStub(
            stock_b,
            [
                self._make_slots(top5, selected_idx=0),
                self._make_slots(scrolled5, selected_idx=3),
            ],
        )
        chosen_b = ui_b.starlink_card_set(card='boss', reserve=5)
        assert chosen_b is not None and chosen_b.family == 'purple' and chosen_b.count == 15
        assert len(swipes) == 1

        # Case C: Truly no purple/gold (column unchanged after scroll -> sig == last_sig) -> zeros unseen higher tiers
        swipes.clear()
        stock_c = CardStockRecord(ConfigFile('c', 'cards', folder=str(tmp_path)))
        stock_c.set_card(1000004, 9, now=100)
        stock_c.set_card(1000005, 7, now=100)
        ui_c = _ScrollStub(stock_c, [self._make_slots(top5, selected_idx=0)])
        assert ui_c.starlink_card_set(card='boss', reserve=5) is None
        assert len(swipes) == 1
        assert stock_c.count(1000004) == 0
        assert stock_c.count(1000005) == 0
        assert stock_c.count(1000001) == 10

    def test_catch_box_full_toast_returns_box_full_immediately(self, monkeypatch):
        from types import SimpleNamespace
        import tasks.kibo.catch as catch_mod
        from module.ocr.ocr import BoxedResult

        monkeypatch.setattr(catch_mod, 'Timer', _StubTimer)

        toast_text = ['奇波小屋已满，无法星结']

        class _FakeOcr:
            def __init__(self, area, name=''):
                self.area = area

            def detect_and_ocr(self, img):
                return [BoxedResult((440, 110, 840, 140), toast_text[0], 0.98)]

        monkeypatch.setattr(catch_mod, 'Ocr', _FakeOcr)

        class _BoxFullStub(KiboCatchUI):
            def __init__(self):
                self.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))
                self.enter_clicks = 0

            def loop(self, skip_first=True):
                for i in range(30):
                    yield i

            def is_in_main(self):
                return True

            def is_in_starlink(self):
                return False

            def handle_get_pet(self, interval=3):
                return False

            def handle_catch_notice(self):
                return False

            def appear(self, button, *args, **kwargs):
                return False

            def handle_starlink_enter(self, interval=3):
                self.enter_clicks += 1
                return True

        stub = _BoxFullStub()
        assert stub.catch(card='cheapest', reserve=5) == 'box_full'
        assert stub.enter_clicks == 1

        # Also detects '整理奇波小屋' variant
        toast_text[0] = '奇波小屋已满，请前往整理奇波小屋'
        stub2 = _BoxFullStub()
        assert stub2.catch(card='boss', reserve=5, boss=True) == 'box_full'

    def test_handle_get_pet_clicks_without_close_template_match(self, monkeypatch):
        """Bug R3-1: bright new-species showcase can wash out translucent GET_PET_CLOSE text; must still click."""
        from types import SimpleNamespace
        import tasks.kibo.catch as catch_mod

        clicks = []
        reset_called = []

        class _FakeTimer:
            def __init__(self):
                self._ready = True

            def reached(self):
                return self._ready

            def reset(self):
                self._ready = False
                reset_called.append(True)

        timer = _FakeTimer()

        class _GetPetStub(KiboCatchUI):
            def __init__(self):
                self.caught_kibo = None
                self.device = SimpleNamespace(
                    image=np.zeros((720, 1280, 3), dtype=np.uint8),
                    click=lambda btn: clicks.append(btn.name),
                )

            def is_get_pet(self):
                return True

            def appear(self, button, *args, **kwargs):
                return False

            def get_interval_timer(self, button, interval=3, renew=False):
                return timer

        monkeypatch.setattr(catch_mod.OCR_GET_PET_NAME, 'ocr_single_line', lambda img: '噼啪丁NEW')
        stub = _GetPetStub()
        assert stub.handle_get_pet(interval=3) is True
        assert stub.caught_kibo == KiboSpecies.find('噼啪丁')
        assert clicks == ['GET_PET_CLOSE']
        assert len(reset_called) == 1
        # Second call before interval elapses must NOT double-click
        assert stub.handle_get_pet(interval=3) is True
        assert clicks == ['GET_PET_CLOSE']

    def test_starlink_card_set_ignores_animation_flicker_and_preserves_stock(self, tmp_path, monkeypatch):
        """Bug R3-2: mid-animation 4-slot drops and click-ripple colour flashes must NOT corrupt CardStockRecord."""
        from types import SimpleNamespace
        import tasks.kibo.catch as catch_mod
        from module.config.config_file import ConfigFile
        from tasks.kibo.stock import CardStockRecord

        monkeypatch.setattr(catch_mod, 'Timer', _StubTimer)
        stock = CardStockRecord(ConfigFile('flicker', 'cards', folder=str(tmp_path)))
        stock.update_counts(
            {1000002: 48, 1000007: 29, 1000003: 0, 1000008: 29, 1000004: 19, 1000006: 2, 1000005: 4, 1000091: 1},
            full=False,
            now=100,
        )

        # Replay the exact Round-3 animation flicker sequence when stepping up from slot 0 to slot 1
        full5 = [('green', 48), ('green', 29), ('blue', 29), ('purple', 19), ('purple', 2)]
        ripple5 = [('green', 47), ('blue', 29), ('blue', 29), ('purple', 19), ('purple', 2)]
        frames = [
            # 1. Transient 2-slot Star-link fade-in frame
            self._make_slots([('green', 48), ('green', 29)], selected_idx=0),
            # 2. Normal 5-slot frame with slot 0 selected -> clicks slot 1
            self._make_slots(full5, selected_idx=0),
            # 3. Click-ripple colour flash: slot 1 briefly misread as blue (two blues!)
            self._make_slots(ripple5, selected_idx=0),
            # 4. Mid-animation 4-slot drop (slot 1 vanishes!)
            self._make_slots([('green', 48), ('blue', 29), ('purple', 19), ('purple', 2)], selected_idx=0),
            # 5. Settled 5-slot frame with slot 1 selected
            self._make_slots(full5, selected_idx=1),
        ]

        class _FlickerStub(KiboCatchUI):
            def __init__(self):
                self._frames = list(frames)
                self.clicks = []
                self.device = SimpleNamespace(
                    image=np.zeros((720, 1280, 3), dtype=np.uint8),
                    click=lambda btn: self.clicks.append(btn.name),
                )

            def loop(self, skip_first=True):
                for i in range(20):
                    yield i

            def kibo_card_stock(self):
                return stock

            def starlink_cards(self):
                return self._frames.pop(0) if len(self._frames) > 1 else self._frames[0]

            def get_interval_timer(self, button, interval=2):
                return SimpleNamespace(reached=lambda: True)

            def interval_reset(self, button, interval=2):
                pass

        stub = _FlickerStub()
        chosen = stub.starlink_card_set(card='cheapest', reserve=5, min_index=1)
        assert chosen is not None and chosen.index == 1 and chosen.family == 'green' and chosen.count == 29
        # Gold (1000005=4), strong blue (1000008=29), weak blue (1000003=0), and chromatic (1000091=1) MUST be intact!
        assert stock.count(1000003) == 0
        assert stock.count(1000008) == 29
        assert stock.count(1000005) == 4
        assert stock.count(1000006) == 2
        assert stock.count(1000091) == 1

    def test_plateless_obstructed_miss_refunded_sidesteps_inside_starlink(self, monkeypatch):
        """Bug R3-3: 2 consecutive miss_refunded throws sidestep +/-85 deg to clear solid bushes."""
        from types import SimpleNamespace
        import tasks.kibo.catch as catch_mod
        from tasks.kibo.catch import AIM_PATTERN_FLY

        monkeypatch.setattr(catch_mod, 'Timer', _StubTimer)
        holds = []

        class _FlyCatchStub(_StubCatchUI):
            def __init__(self):
                super().__init__(aim_rate=51.7, card_counts=(27, 27, 27, 27, 27, 27))
                self.joystick = SimpleNamespace(camera=120, hold=lambda b, s, run=False: holds.append((b, s, run)))

            def starlink_card_set(self, card='cheapest', reserve=0, skip_first_screenshot=True, min_index=0):
                return CardSlot(index=min_index, family='green', count=27, selected=True, button=None)

        stub = _FlyCatchStub()
        res = stub.catch(card='cheapest', reserve=5, throws=5, use_plates=False, card_min_index=1)
        assert res == 'missed'
        assert stub.last_card_min_index == 1
        # Sidesteps after throws 2 and 4 (NOT after throw 1): +85 deg (205), then -85 deg (35)
        assert holds == [(205, 0.7, False), (35, 0.7, False)]
        assert stub.aim_offsets == list(AIM_PATTERN_FLY[:5])

    def test_five_tier_card_step_up_from_zero_rate_white_to_framed_blue(self, monkeypatch):
        """Lv.53 wild kibos show 0.0% on white and <25% on both green tiers; cheapest steps all 4 times to slot 4."""
        from types import SimpleNamespace
        import tasks.kibo.catch as catch_mod

        monkeypatch.setattr(catch_mod, 'Timer', _StubTimer)
        # 5 non-boss slots: 0=white (0.0%), 1=green1 (0.7%), 2=green2 (12.0%), 3=blue1 (21.0%), 4=blue2 (82.0%)
        rates_by_slot = {0: 0.0, 1: 0.7, 2: 12.0, 3: 21.0, 4: 100.0}
        fams = ('white', 'green', 'green', 'blue', 'blue')
        selected_indices = []

        class _StepUpStub(_StubCatchUI):
            def __init__(self):
                super().__init__(aim_rate=100.0, card_counts=(172, 171))
                self.cur_slot = 0
                self.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8),
                                              click_record_remove=lambda button: None)

            def appear(self, button, *args, **kwargs):
                return button is catch_mod.LOCK_BONUS

            def starlink_card_set(self, card='cheapest', reserve=0, skip_first_screenshot=True, min_index=0):
                self.cur_slot = min_index
                selected_indices.append(min_index)
                return CardSlot(index=min_index, family=fams[min_index], count=172, selected=True, button=None)

            def starlink_aim(self, sweep=None, centre=False, offset=(0, 0), use_plates=True, min_rate=0.0, **kwargs):
                rate = rates_by_slot[self.cur_slot]
                self.aim_rate = rate
                self.aim_low_rate = False
                has_bonus = self.appear(catch_mod.LOCK_BONUS)
                if min_rate > 0 and (0 < rate < min_rate or (rate <= 0 and has_bonus)):
                    self.aim_low_rate = True
                    return False
                self.aim_how = 'sweep'
                return True

        stub = _StepUpStub()
        assert stub.catch(card='cheapest', reserve=5, throws=3) == 'caught'
        assert selected_indices == [0, 1, 2, 3, 4]
        assert stub.last_card_min_index == 4
        assert len(stub.throws_log) == 1 and stub.throws_log[0]['rate'] == 100.0
        # The guarded camps keep the cheapest card above the reserve: no step-up, any rate is thrown at.
        selected_indices.clear()
        min_rates = []
        stub = _StepUpStub()
        aim = stub.starlink_aim
        stub.starlink_aim = lambda **kwargs: min_rates.append(kwargs.get('min_rate', 0.)) or aim(**kwargs)
        stub.catch(card='cheapest', reserve=5, throws=1, step_up=False)
        assert selected_indices == [0] and min_rates == [0.]
        assert len(stub.throws_log) == 1 and stub.throws_log[0]['rate'] == 0.0


class TestCatchJP:
    @image('kibo/jp_starlink_success.webp')
    def test_starlink_banner(self, main: KiboCatchUI):
        # the banner is mostly a picture (STARLINK ribbon), it matches on the JP client as is
        from assets.kibo.catch.asset import STARLINK_SUCCESS
        from module.base.lang import set_game_lang
        set_game_lang('jp')
        try:
            assert main.appear(STARLINK_SUCCESS) is True
        finally:
            set_game_lang('cn')


class TestShowcaseJP:
    @image('kibo/jp_showcase.webp')
    def test_showcase_of_a_new_kibo(self, main: KiboCatchUI):
        from assets.home.hatch.asset import SHOWCASE_CLOSE
        from assets.kibo.catch.asset import GET_PET_CHECK, GET_PET_CLOSE
        from module.base.lang import set_game_lang
        set_game_lang('jp')
        try:
            assert main.is_get_pet() is True
            assert main.appear(GET_PET_CLOSE) is True
            assert main.appear(SHOWCASE_CLOSE) is True
            assert main.appear(GET_PET_CHECK) is True
        finally:
            set_game_lang('cn')
