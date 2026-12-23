"""
A kibo that knocks her out of star-link mode every time: three tries in a row, then it is left alone. Under the throw
button lies the attack button of the world HUD, each try risks a hit at it.
"""
from types import SimpleNamespace

import pytest

import tasks.kibo.catch as catch
from module.config.config import Config
from tasks.kibo.catch import KNOCK_OUTS, KiboCatchUI
from tasks.kibo.kibo import KiboCatch
from tests.kibo.test_farm import StubFarmKibo
from tests.kibo.test_special import MARKER, Catcher


class Screen:
    """Star-link mode shows for so many screenshots after it opened, then she is hit"""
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


def test_a_special_kibo_is_left():
    main = Catcher(Config('template'), '异色小浮蝶', ['none'] * 50)
    main.config.SpecialKibo.OffColor = 'catch'
    throw = main.special_throw

    def knocked(**kwargs):
        main.knocked_out += 1
        return throw(**kwargs)

    main.special_throw = knocked
    main.special_escape = lambda: main.log.append('escape')
    assert main.special_run(None) == 'left' and main.marker is MARKER
    # Nor did she walk round it, nothing was in between
    assert main.log == ['throw0'] * KNOCK_OUTS + ['escape']
    assert not any(main.around)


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
