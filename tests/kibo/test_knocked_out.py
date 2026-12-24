"""
A kibo that knocks her out of star-link mode every time: three tries in a row, then it is left alone. Under the throw
button lies the attack button of the world HUD, each try risks a hit at it.
"""
from types import SimpleNamespace

import pytest

import tasks.kibo.catch as catch
from module.config.config import Config
from tasks.kibo.catch import ENTER_SECONDS, KNOCK_OUTS, KiboCatchUI
from tasks.kibo.kibo import KiboCatch
from tasks.kibo.special_catch import CALM_SECONDS, SpecialKiboCatch
from tests.kibo.test_farm import StubFarmKibo
from tests.kibo.test_special import MARKER, Catcher


class Screen:
    """Star-link mode shows for so many screenshots after it opened, then she is hit"""
    frame_time = None
    image = None

    def __init__(self, looks):
        self.looks = looks
        self.left = 0
        self.log = []

    def screenshot(self):
        self.left = max(self.left - 1, 0)
        return self.image

    def touch_send(self, builder):
        self.log += [command[0] for command in builder.commands if command[0] in 'du']
        builder.clear()

    def __getattr__(self, name):
        if name.startswith('_') or name == 'touch_down_on':
            raise AttributeError(name)
        return lambda *args, **kwargs: None


class Hud:
    """catch() with its own aim, only what is read from the picture is replaced"""

    def hud_init(self, looks):
        self.device = Screen(looks)
        self.opened = 0
        self.cards = SimpleNamespace(count=25, index=0)

    def is_in_starlink(self):
        return self.device.left > 0

    def is_in_main(self):
        return self.device.left <= 0

    def handle_starlink_enter(self):
        self.opened += 1
        self.device.left = self.device.looks
        return True

    def starlink_card_set(self, **kwargs):
        return self.cards

    def appear(self, *args, **kwargs):
        return False

    def is_target_locked(self):
        return False

    def handle_get_pet(self):
        return False

    def handle_catch_notice(self):
        return False

    def is_kibo_box_full_toast(self):
        return False


class Player(Hud, KiboCatchUI):
    def __init__(self, looks):
        self.hud_init(looks)


@pytest.mark.parametrize('looks, touches', [
    # Hit before the press: none. Between the frame and the press, and in the middle of the aim: up again
    (2, []), (3, ['d', 'u']), (5, ['d', 'u']),
])
def test_catch_counts_them(looks, touches):
    main = Player(looks)
    for count in (1, 2, 3):
        assert main.catch(card='blue') == 'none'
        assert main.knocked_out == count
    assert main.device.log == touches * 3 and main.opened == 3


def test_knocked_out_while_the_cards_are_read():
    # The cards are fine, only this kibo is over
    main = Player(3)

    def hidden(**kwargs):
        main.device.left = 0
        raise catch._CardSelectionUnconfirmed

    main.starlink_card_set = hidden
    assert main.catch(card='blue') == 'none' and main.knocked_out == 1
    assert main.device.log == []


def test_an_aim_that_finds_nothing_ends_the_row():
    main = Player(1000)
    main.knocked_out = 2
    main.starlink_aim = lambda **kwargs: False
    main.handle_starlink_exit = lambda: setattr(main.device, 'left', 0)
    assert main.catch(card='blue') == 'none' and main.knocked_out == 0


def test_the_hunt_goes_on():
    class Hunter(Hud, KiboCatch):
        def __init__(self):
            self.config = Config('template')
            self.config.KiboCatch.Card = 'blue'
            self.kibo_log = None
            self.kibo_caught = 0
            self.kibo_sighted = {'plate_y': 400}
            self.hud_init(3)

        def kibo_look(self, **kwargs):
            return 0.

        def kibo_approach(self, *args, **kwargs):
            return 0

        def _kibo_spot_has_aggro_bar(self):
            return False

        def kibo_follower_away(self):
            pass

    main = Hunter()
    main.minimap = SimpleNamespace(plane=1, position=(0., 0.))
    main.knocked_out = 2
    # Of an earlier spot: does not count here. No KiboHuntOver, the next spot is tried
    assert main.kibo_try_here(None) == 0
    assert main.opened == KNOCK_OUTS


class Special(Catcher):
    """Knocks her out every time"""
    calm = True

    def __init__(self, name):
        super().__init__(Config('template'), name, ['none'] * 50)
        self.actions = []

    def special_throw(self, **kwargs):
        self.knocked_out += 1
        return super().special_throw(**kwargs)

    def special_escape(self):
        self.log.append('escape')

    def special_calm(self):
        self.log.append('calm')
        return self.calm

    def rare_calmed(self):
        self.log.append('back')

    def rare_count(self, plane):
        pass

    def special_report(self, status, kind, action, plane=None):
        self.actions.append(action[0])


def test_a_special_kibo_is_left():
    main = Special('异色小浮蝶')
    main.config.SpecialKibo.OffColor = 'catch'
    assert main.special_run(None) == 'left' and main.marker is MARKER
    assert '打断' in main.actions[-1]
    # Nor did she walk round it, nothing was in between
    assert main.log == ['throw0'] * KNOCK_OUTS + ['escape']
    assert not any(main.around)


@pytest.mark.parametrize('calm, log', [
    (True, ['throw60'] * KNOCK_OUTS + ['escape', 'calm', 'back'] + ['throw60'] * KNOCK_OUTS + ['escape']),
    (False, ['throw60'] * KNOCK_OUTS + ['escape', 'calm']),
])
def test_a_rare_kibo_gets_a_second_round(calm, log):
    main = Special('云伊欧')
    main.config.SpecialKibo.Rare = 'weaken'
    main.config.SpecialKibo.RareRate = 60
    main.calm = calm
    assert main.rare_run((0., 0.)) == 'left'
    assert main.log == log and '打断' in main.actions[-1]


def test_calm(clock):
    # The fight goes on for some looks, then nothing tells of one for CALM_SECONDS
    now = [0.]

    class Waiter(SpecialKiboCatch):
        fights = 10.

        def __init__(self):
            pass

        def loop(self, timeout=0, **kwargs):
            end = now[0] + timeout
            while now[0] < end:
                yield
                now[0] += 1
                clock.tick(1)

        def is_in_main(self):
            return True

        def is_special_hidden(self):
            return now[0] < self.fights

        def is_auto_fighting(self):
            return now[0] == 5

        def joystick_hold(self, **kwargs):
            touched.append(now[0])

    touched = []
    main = Waiter()
    assert main.special_calm() and 10 + CALM_SECONDS <= now[0] <= 12 + CALM_SECONDS
    # A touch of the stick ends native auto battle, which would hit it
    assert touched == [5]
    main.fights = 1e9
    assert not main.special_calm()


def test_the_farm_leaves_the_spot(tmp_path):
    main = StubFarmKibo(tmp_path)

    def knocked(spot, **kwargs):
        main.wild_calls.append((spot.key, main.now[0]))
        main.knocked_out += 1
        return 'none'

    main.farm_wild_spot = knocked
    main.kibo_farm('嘟噜', count=5, method='wild_only', max_wait=60, now_fn=lambda: main.now[0],
                   sleep_fn=lambda s: main.now.__setitem__(0, main.now[0] + s))
    keys = [key for key, _ in main.wild_calls]
    assert keys and max(keys.count(key) for key in keys) == KNOCK_OUTS


class SlowToOpen(Player):
    """Star-link mode opens 1.5 to 2 s after the click, the toast takes .7 s to read, a click before that closes it"""

    def __init__(self, now, opens):
        super().__init__(1000)
        self.interval_timer = {}
        self.now, self.opens, self.clicks, self.open = now, opens, [], False
        self.device.click = lambda button: self.clicks.append(now[0])
        self.device.screenshot = self.shot

    def shot(self):
        self.now[0] += .3
        self.open = len(self.clicks) == 1 and self.now[0] - self.clicks[0] >= self.opens
        return None

    def is_in_starlink(self):
        return self.open

    def is_in_main(self):
        return not self.open

    handle_starlink_enter = KiboCatchUI.handle_starlink_enter

    def is_kibo_box_full_toast(self):
        self.now[0] += .7
        return False

    def starlink_aim(self, **kwargs):
        self.aimed = True
        self.aim_low_rate = self.aim_full = self.aim_knocked = False
        return False

    def handle_starlink_exit(self):
        self.opens = 1e9
        return True


@pytest.mark.parametrize('opens', [.5, 1.2, 1.6, 1.9, 2.5])
def test_no_click_while_the_mode_opens(monkeypatch, opens):
    """Live 12-24: two of five tries were ended by the second click, and counted as knocked out"""
    now = [1000.]
    monkeypatch.setattr('time.time', lambda: now[0])
    main = SlowToOpen(now, opens)
    assert main.catch(card='blue') == 'none'
    assert len(main.clicks) == 1 and main.aimed and not main.knocked_out


def test_the_button_is_clicked_again_if_nothing_opens(monkeypatch):
    now = [1000.]
    monkeypatch.setattr('time.time', lambda: now[0])
    main = SlowToOpen(now, 1e9)
    assert main.catch(card='blue') == 'refused'
    assert len(main.clicks) >= 2 and min(b - a for a, b in zip(main.clicks, main.clicks[1:])) >= ENTER_SECONDS
