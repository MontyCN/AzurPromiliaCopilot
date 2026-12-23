import pytest
from alasio.testing.screenshot import image

from tasks.home.home import Home
from tasks.home.labour import tile_center
from tasks.home.ranch import (
    GUIDE_RANCH_SPECIES, RanchKibo, RanchRecord, kibo_value, mine_on_ranch, order_sizes, plan_guide, plan_ranch,
    protect_snapshot, protect_text, ranch_goods, ranch_policy, ranch_protected, ranch_removable, ranch_wants,
    species_products, tile_species)
from tasks.kibo.keywords import KiboSpecies

PARTS = ('common_item', 302017)
CORE = ('common_item', 302028)
FLUID = ('common_item', 302011)
FUR = ('common_item', 302012)
MILK = ('common_item', 308010)


def species(name):
    return next(s.id for s in KiboSpecies.instances.values() if s.cn == name)


def kibo(name, box=0):
    return RanchKibo(species(name), box, (0, 0))


class TestData:
    def test_products(self):
        # 秋日守望者 (机偶族) makes 磨损部件 and 恒定核心, one every 12 minutes each
        products = species_products()[species('秋日守望者')]
        assert set(products) == {PARTS, CORE}
        assert round(products[PARTS]) == 120
        # 加多利: 兽灵之角, 细密软绒 and milk
        assert MILK in species_products()[species('加多利')]
        assert PARTS in ranch_goods() and order_sizes()[PARTS] > 0

    def test_wants(self):
        # Planner short of 星质原液, the board read 118 磨损部件 (an order asks up to order_sizes()), milk never read
        wants = ranch_wants({FLUID: 213}, {PARTS: 15}, {PARTS: 118, FUR: 12404})
        assert wants[FLUID] == 213
        assert wants[PARTS] == 15 + order_sizes()[PARTS] - 118
        assert FUR not in wants and MILK not in wants


class TestPlan:
    def test_fill(self):
        wants = {PARTS: 64, FLUID: 781, ('common_item', 302026): 289}
        candidates = [kibo('秋日守望者'), kibo('加多利'), kibo('水灵偶'), kibo('叶冠驼'), kibo('目绒兔')]
        plan = plan_ranch(wants, [], candidates, free=18)
        names = [k.name for k in plan.add]
        # one kibo of each wanted good, nothing for the goods nobody wants
        assert '秋日守望者' in names and '水灵偶' in names and '加多利' not in names
        assert len([n for n in names if n in ('叶冠驼', '目绒兔')]) == 1
        assert not plan.left and not plan.remove

    def test_covered(self):
        # a 机偶族 kibo on the ranch already makes the parts
        plan = plan_ranch({PARTS: 64}, [kibo('秋日守望者')], [kibo('暗夜守望者')], free=5)
        assert plan.add == []

    def test_full_swap(self):
        # no free place: the kibo APC put there that makes nothing wanted makes way, the owner's stays
        mine = kibo('加多利')
        owner = kibo('火花雀')
        ranch = [owner, mine]
        removable = ranch_removable(ranch, 'mine_only', [mine.species])
        plan = plan_ranch({PARTS: 64}, ranch, [kibo('秋日守望者')], free=0, removable=removable)
        assert plan.remove == [mine] and [k.name for k in plan.add] == ['秋日守望者']
        removable = ranch_removable(ranch, 'mine_only')
        plan = plan_ranch({PARTS: 64}, ranch, [kibo('秋日守望者')], free=0, removable=removable)
        assert plan.remove == [] and plan.add == []

    def test_value(self):
        assert kibo_value(species('秋日守望者'), {PARTS: 50}) == 50
        assert kibo_value(species('加多利'), {PARTS: 50}) == 0

    def test_record_due(self, tmp_path):
        from module.config.config import Config
        record = RanchRecord(Config('template', task='Home'))
        assert not record.due({}, 18, False)
        assert record.due({PARTS: 50}, 18, False)
        record.wants = RanchRecord.signature({PARTS: 50})
        record.day = '2000-01-01'
        assert record.due({PARTS: 50}, 18, False)
        assert not record.due({PARTS: 50}, 0, False)
        # full, but a kibo may make way under the policy: once a day
        assert record.due({PARTS: 50}, 0, True)
        # other goods wanted: at once
        assert record.due({FLUID: 50}, 0, False)


class TestPolicy:
    def test_policy(self):
        # auto keeps what each mode did before: APC's own in normal mode, free places only in the coin guide
        assert ranch_policy('auto', guide=False) == 'mine_only'
        assert ranch_policy('auto', guide=True) == 'empty_only'
        for policy in ('empty_only', 'mine_only', 'any'):
            assert ranch_policy(policy, guide=False) == ranch_policy(policy, guide=True) == policy

    def test_empty_only(self):
        mine = kibo('加多利')
        ranch = [kibo('火花雀'), mine]
        assert ranch_removable(ranch, 'empty_only', [mine.species]) == []
        plan = plan_ranch({PARTS: 64}, ranch, [kibo('秋日守望者')], free=0, removable=[])
        assert plan.add == [] and plan.remove == []
        # a free place is still filled
        plan = plan_ranch({PARTS: 64}, ranch, [kibo('秋日守望者')], free=1, removable=[])
        assert [k.name for k in plan.add] == ['秋日守望者'] and plan.remove == []

    def test_any(self):
        owner = kibo('火花雀')
        ranch = [owner, kibo('秋日守望者')]
        removable = ranch_removable(ranch, 'any')
        assert owner in removable
        # the player's 火花雀 makes nothing wanted and makes way; the 秋日守望者 makes the parts and stays
        plan = plan_ranch({PARTS: 64, FLUID: 500}, ranch, [kibo('叶冠驼')], free=0, removable=removable)
        assert plan.remove == [owner] and [k.name for k in plan.add] == ['叶冠驼']
        # kept: never
        removable = ranch_removable(ranch, 'any', protected={owner.species: None})
        assert owner not in removable
        plan = plan_ranch({PARTS: 64, FLUID: 500}, ranch, [kibo('叶冠驼')], free=0, removable=removable)
        assert plan.remove == [] and plan.add == []

    def test_shared_species(self):
        # 3 加多利 kept, 4 on the ranch, 2 of them put there by APC
        ranch = [kibo('加多利', box) for box in range(4)]
        ident = species('加多利')
        kept = {ident: 3}
        assert ranch_removable(ranch, 'mine_only', [ident, ident], kept) == ranch[3:]
        assert ranch_removable(ranch, 'any', [], kept) == ranch[3:]
        # APC's own, none kept beyond the count
        assert ranch_removable(ranch, 'mine_only', [ident, ident], {}) == ranch[2:]
        assert ranch_removable(ranch, 'mine_only', [ident], {ident: 1}) == ranch[3:]
        # every one kept
        assert ranch_removable(ranch, 'any', [ident] * 4, {ident: None}) == []
        assert ranch_removable(ranch, 'any', [], {ident: 4}) == []

    def test_mine_on_ranch(self):
        ident = species('加多利')
        # the player took one of APC's two off by hand
        assert mine_on_ranch([ident, ident], [kibo('加多利')]) == [ident]
        assert mine_on_ranch([ident], []) == []

    def test_guide(self):
        guide = [RanchKibo(s, 0, (0, 0)) for s in sorted(GUIDE_RANCH_SPECIES)[:2]]
        other = kibo('火花雀')
        on_guide = RanchKibo(sorted(GUIDE_RANCH_SPECIES)[2], 0, (0, 0))
        ranch = [other, on_guide]
        # empty_only (auto in the guide): the free places only
        plan = plan_guide(guide, 1, ranch_removable(ranch, 'empty_only'))
        assert plan.add == guide[:1] and plan.remove == []
        plan = plan_guide(guide, 0, ranch_removable(ranch, 'empty_only'))
        assert plan.add == [] and plan.remove == []
        # any: the other kibo makes way for a guide kibo, a guide kibo on the ranch stays
        plan = plan_guide(guide, 0, ranch_removable(ranch, 'any'))
        assert plan.remove == [other] and plan.add == guide[:1]
        plan = plan_guide(guide, 0, ranch_removable(ranch, 'any', protected={other.species: 1}))
        assert plan.remove == [] and plan.add == []
        # mine_only: only if APC put it there
        assert plan_guide(guide, 0, ranch_removable(ranch, 'mine_only', [])).remove == []
        assert plan_guide(guide, 0, ranch_removable(ranch, 'mine_only', [other.species])).remove == [other]


class TestProtect:
    def test_parse(self):
        ident = species('加多利')
        assert ranch_protected('') == {}
        assert ranch_protected('加多利') == {ident: None}
        assert ranch_protected('加多利 x2\n火花雀×1') == {ident: 2, species('火花雀'): 1}
        assert ranch_protected('加多利*2，加多利 x3、没有这种奇波') == {ident: 3}
        # every one above a count
        assert ranch_protected('加多利 x2\n加多利') == {ident: None}
        # by id
        assert ranch_protected(str(ident)) == {ident: None}

    def test_snapshot(self):
        ranch = [kibo('加多利'), kibo('加多利'), kibo('火花雀')]
        kept = protect_snapshot({}, ranch)
        assert kept == {species('加多利'): 2, species('火花雀'): 1}
        assert ranch_protected(protect_text(kept)) == kept
        # merged with what the player typed: the larger count, every one above any
        kept = protect_snapshot({species('加多利'): 5, species('火花雀'): None}, ranch)
        assert kept == {species('加多利'): 5, species('火花雀'): None}
        # an empty ranch keeps nothing new
        assert protect_snapshot({}, []) == {}


def ranch_home(ranch, candidates, used, total, guide=False, replace='auto', keep=False, protected=''):
    """
    A Home whose ranch page answers from lists: the taps change the count, nothing on a device. The tests patch
    RANCH_GRID_DRAG.drag_to_start.
    """
    from module.config.config import Config
    from tasks.home.home import Home as H
    home = H.__new__(H)
    home.config = Config('template', task='Home')
    home.config.Home.CoinGuide = guide
    home.config.HomeRanch.Replace = replace
    home.config.HomeRanch.KeepCurrent = keep
    home.config.HomeRanch.Protected = protected
    home.hub_chips = {'pasture': total - used}
    home.taps = []
    state = {'used': used}
    home.ranch_wants = lambda: {PARTS: 64, FLUID: 500}
    home.ui_ensure = lambda page: None
    home.wait_until_stable = lambda button: None
    home.ranch_pool = lambda: (state['used'], total)
    home.ranch_scan = lambda useful, on=True: (
        list(ranch) if on else [], [k for k in candidates if k.species in useful])
    home.ranch_goto = lambda kibo, box: box
    home.ranch_card = lambda: KiboSpecies.find(home.taps[-1][0].species)

    def tap(kibo, change):
        home.taps.append((kibo, change))
        state['used'] += change
        return True

    home.ranch_tap = tap
    return home


class TestRun:
    def test_keep_current(self, monkeypatch):
        from tasks.home import ranch as module
        monkeypatch.setattr(module.RANCH_GRID_DRAG, 'drag_to_start', lambda main: None)
        ranch = [kibo('加多利'), kibo('加多利'), kibo('火花雀')]
        # full ranch, nothing may make way: still read once to keep them, then the toggle turns off
        home = ranch_home(ranch, [kibo('秋日守望者')], used=3, total=3, replace='empty_only', keep=True)
        assert home.ranch() == 0
        assert home.taps == []
        assert home.config.HomeRanch.KeepCurrent is False
        assert ranch_protected(home.config.HomeRanch.Protected) == {species('加多利'): 2, species('火花雀'): 1}
        # kept, so `any` takes none of them off afterwards
        home = ranch_home(ranch, [kibo('秋日守望者'), kibo('叶冠驼')], used=3, total=3, replace='any',
                          protected=home.config.HomeRanch.Protected)
        assert home.ranch() == 0 and home.taps == []

    def test_keep_empty(self, monkeypatch):
        from tasks.home import ranch as module
        monkeypatch.setattr(module.RANCH_GRID_DRAG, 'drag_to_start', lambda main: None)
        home = ranch_home([], [kibo('秋日守望者')], used=0, total=2, replace='empty_only', keep=True)
        assert home.ranch() == 1
        assert home.config.HomeRanch.KeepCurrent is False
        assert home.config.HomeRanch.Protected == ''
        assert [(k.name, c) for k, c in home.taps] == [('秋日守望者', 1)]

    def test_any_full(self, monkeypatch):
        from tasks.home import ranch as module
        monkeypatch.setattr(module.RANCH_GRID_DRAG, 'drag_to_start', lambda main: None)
        owner = kibo('火花雀')
        home = ranch_home([owner, kibo('秋日守望者')], [kibo('叶冠驼')], used=2, total=2, replace='any')
        assert home.ranch() == 1
        assert [(k.name, c) for k, c in home.taps] == [('火花雀', -1), ('叶冠驼', 1)]
        # auto in normal mode is mine_only: the player's 火花雀 stays, nothing to do on a full ranch
        home = ranch_home([owner, kibo('秋日守望者')], [kibo('叶冠驼')], used=2, total=2)
        assert home.ranch() == 0 and home.taps == []

    def test_guide_auto(self, monkeypatch):
        from tasks.home import ranch as module
        monkeypatch.setattr(module.RANCH_GRID_DRAG, 'drag_to_start', lambda main: None)
        guide = [RanchKibo(s, 0, (0, 0)) for s in sorted(GUIDE_RANCH_SPECIES)[:2]]
        # auto in the guide: a full ranch is left alone, as before
        home = ranch_home([kibo('火花雀')], guide, used=1, total=1, guide=True)
        assert home.ranch() == 0 and home.taps == []
        # a free place is filled without a look at who is there
        home = ranch_home([kibo('火花雀')], guide, used=1, total=2, guide=True)
        assert home.ranch() == 1 and home.taps == [(guide[0], 1)]
        home = ranch_home([kibo('火花雀')], guide, used=1, total=1, guide=True, replace='any')
        assert home.ranch() == 1
        assert [(k.name, c) for k, c in home.taps] == [('火花雀', -1), (guide[0].name, 1)]


class TestPage:
    @image('home/ranch_manage.webp')
    def test_grid(self, main: Home):
        assert main.ranch_pool() == (12, 30)
        # the 加多利 on the ranch, the 苗鸡 and the 火花雀 free
        assert species('加多利') in tile_species(main.device.image, 263, 192, species_products())
        assert species('苗鸡') in tile_species(main.device.image, 71, 192, species_products())
        main.ranch_wanted = {('common_item', 302020): 100}
        on_ranch, free = main.ranch_tiles('top', [species('火花雀'), species('苗鸡'), species('加多利')])
        assert (((263, 192), species('加多利')) in on_ranch)
        assert ((359, 386), species('火花雀')) in free
        # the tagged ones (骑乘小队, 解谜小队, 派驻中) are never free
        assert all(tile[1] != 289 or tile[0] != 71 for tile, _ in free)

    @image('home/ranch_manage.webp')
    def test_tags_of_the_wanted_only(self, main: Home, monkeypatch):
        asked = []
        monkeypatch.setattr(main, 'ranch_tile_busy', lambda x, top: asked.append((x, top)))
        main.ranch_wanted = {('common_item', 302020): 100}
        on_ranch, free = main.ranch_tiles('top', [species('火花雀')], on=False)
        assert on_ranch == [] and ((359, 386), species('火花雀')) in free
        assert len(asked) == len(free) <= 3

    @pytest.mark.parametrize('file', ['ranch_manage', 'jp_ranch_manage'])
    def test_shortlist(self, monkeypatch, file):
        # half the size first finds the same kibo as all 216 sprites at full size
        from alasio.base.image.imfile import image_load
        image = image_load(f'collection/home/{file}.webp')
        tiles = [tile_center(row, column) for row in range(2) for column in range(4)]
        short = [tile_species(image, x, top, species_products()) for x, top in tiles]
        monkeypatch.setattr('tasks.home.ranch.SPRITE_SHORTLIST', 999)
        assert short == [tile_species(image, x, top, species_products()) for x, top in tiles]
        assert any(short)

    @image('home/ranch_card.webp')
    def test_card(self, main: Home):
        assert main.ranch_card().cn == '火花雀'
        assert main.ranch_pool() == (13, 30)


class TestTap:
    def test_tap_leaves_the_click_record(self, clock):
        """
        12-21 04:52: 13 kibo put on the ranch left 13 RANCH_IN in the click record, the first drag of the tech tree
        after them raised GameTooManyClickError. A tap that changed the count is taken out of the record.
        """
        from module.config.config import Config
        from tests.sim import SimDevice
        device = SimDevice(clock)
        home = Home(Config('template', task='Home'), device=device)
        state = {'used': 12}
        home.ranch_pool = lambda: (state['used'], 30)
        device.on_click = lambda button: state.update(used=state['used'] + 1)
        assert home.ranch_tap(kibo('苗鸡'), 1) is True
        assert [str(b) for b in device.clicks] == ['RANCH_IN']
        assert device.records_removed == ['RANCH_IN']
        # a tap that changed nothing stays in the record
        device.on_click = lambda button: None
        assert home.ranch_tap(kibo('苗鸡'), 1) is False
        assert device.records_removed == ['RANCH_IN']


@pytest.mark.parametrize('boxes, readable, seen', [(20, True, 20), (80, True, 80), (20, False, 20)])
def test_scan_goes_round_all_boxes(monkeypatch, boxes, readable, seen):
    home = Home.__new__(Home)
    state = {'box': 0, 'turns': 0}
    monkeypatch.setattr('tasks.home.ranch.RANCH_GRID_DRAG.drag', lambda main: False)
    home.ranch_box = lambda: f'奇波小屋{state["box"] + 1}号' if readable else ''

    def turn():
        state['box'] = (state['box'] + 1) % boxes
        state['turns'] += 1

    home.ranch_box_next = turn
    home.ranch_tiles = lambda view, wanted, on=True: ([], [((0, 0), state['box'])] if view == 'top' else [])
    _, free = home.ranch_scan([])
    assert [k.box for k in free] == list(range(seen)) and state['box'] == 0
    state['turns'] = 0
    # backwards goes on round to the first box
    assert home.ranch_goto(free[3], 5) == 3 and state['turns'] == seen - 2


def test_the_end_of_a_box_is_bounded(monkeypatch):
    # A list that always says it moved must not hold the task
    drags = []
    monkeypatch.setattr('tasks.home.ranch.RANCH_GRID_DRAG.drag', lambda main: not drags.append(1))
    Home.__new__(Home).ranch_box_end()
    assert len(drags) <= 2
