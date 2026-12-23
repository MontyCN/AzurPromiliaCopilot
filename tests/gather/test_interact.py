"""
The 采集 rows of the interaction list and the toast of what was gathered, on captures of the world HUD
(everything but the menu button, the rows and the toast is masked).
"""
import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from module.base.button import ClickButton
from module.config.config import Config
from module.ocr.ocr import BoxedResult
from tasks.gather import interact
from tasks.gather.interact import (SPAWNER_ITEMS, GatherInteract, GatherRow, known_names, name_match, node_names,
                                   node_row, row_names, row_unknown, rows_alike, toast_amount)
from tasks.gather.keywords import GatherItem
from tasks.map.route.extra import load_explore_extra
from tasks.map.route.planner import RouteStop
from tasks.map.route.target import select_targets
from tests.sim import SimDevice


def stop_of(object_id, plane=100000, **kwargs):
    targets = select_targets(plane, **kwargs)
    target = next(t for t in targets if t.object_id == object_id)
    return RouteStop(position=target.position, kind=target.kind, object_id=target.object_id, target=target)


def rows_of(main):
    return [(row.kind, row.name) for row in main.gather_rows()]


def test_node_names():
    # The name is in every language of the item, the row is read in the language of the game
    names = node_names(stop_of(400680, items=[GatherItem.find('岚灵花')]))
    assert names[0] == '岚灵花' and len(names) == 2
    assert node_names(stop_of(401032, categories=['stone']))[0] == '尘石'
    # A tree yields two items
    assert {'纤维', '软木'} <= set(node_names(stop_of(400534, categories=['tree'])))
    assert node_names(RouteStop(position=(0., 0.), kind='via')) == []
    # Wild eggs: 神秘的蛋？？ on the row
    assert node_names(stop_of(600540, categories=['kibo_egg'])) [:2] == ['神秘的蛋', '奇波蛋']


def test_row_names():
    # 派派树 gives 普通派派: three rows of it in range, none named after the item
    stop = stop_of(5900083, plane=101000, categories=['crop'])
    assert '派派树' in row_names(stop) and 'ペペツリー' in row_names(stop) and '派派树' not in node_names(stop)
    rows = [GatherRow(button=ClickButton((786, y, 882, y + 26)), kind='pick', name=name)
            for y, name in ((303, '灌木'), (352, '派派树'), (401, '派派树'))]
    assert node_row(rows, row_names(stop), kind='crop') is rows[1]
    # Two trees of one kind in range: the only axe row is not needed any more
    stop = stop_of(400527, categories=['tree'])
    rows = [GatherRow(button=ClickButton((786, y, 882, y + 26)), kind='chop', name='悠荡树') for y in (352, 401)]
    assert node_row(rows, row_names(stop), kind='tree') is rows[0]
    # Every name belongs to a node of the game data
    assert {int(spawner) for spawner in load_explore_extra()['node_rows']} <= set(SPAWNER_ITEMS)


def test_names_and_amounts():
    # The row shows the plant, the item has a quality prefix
    assert name_match('狼椒', ['普通狼椒']) and name_match('岚灵花', ['岚灵花'])
    assert not name_match('椒', ['普通狼椒']) and not name_match('灌木', ['岚灵花'])
    assert (toast_amount('尘石x10'), toast_amount('岚灵花x1'), toast_amount('岚灵花'), toast_amount('软木 X 3')) \
        == (10, 1, 1, 3)


@pytest.mark.parametrize('text, name', [
    # As the OCR model read them on the JP client
    ('夕力豆', '普通のタカ豆'), ('ペペッリー', 'ペペツリー'), ('エイジル', 'エイプル'), ('ム-ンベリー', 'ムーンベリー'),
    ('ムーンベリーム', 'ムーンベリー'), ('タカ豆', '普通のタカ豆'), ('狼椒', '普通狼椒'),
])
def test_misread_names(text, name):
    assert name_match(text, [name])


@pytest.mark.parametrize('text, name', [
    # The name of another node, however near
    ('チシキ', '赤チシキ'), ('ユースベリー', 'ムーンベリー'), ('低木', 'ペペツリー'), ('', '普通狼椒'),
])
def test_names_of_others(text, name):
    assert not name_match(text, [name])


def test_every_name_is_its_own():
    # No name of the game data is taken for another one
    names = known_names()
    assert len(names) > 100
    assert all(name_match(name, [name]) for name in names)
    assert not [(a, b) for a in names for b in names if a != b and name_match(a, [b])]


def test_row_unknown():
    def row(name, kind='pick'):
        return GatherRow(button=ClickButton((786, 352, 882, 378)), kind=kind, name=name)

    strange = row('謎草木花')
    assert row_unknown([row('狼椒'), strange], kind='flower') is strange
    # Another plant, a bush, a row of another tool or without a name say nothing about the node
    assert row_unknown([row('狼椒'), row('灌木'), row('低木'), row('謎草木花', 'hit'), row('')], kind='flower') is None


class Node(SimDevice):
    """A 尘石 whose row shows from another stance only, whose tap can open the page of a facility"""
    frames = {name: image_load(f'collection/{name}.webp')
              for name in ('gather/row_stone', 'gather/toast_stone', 'gather/no_rows', 'home/cook_idle',
                           'home/building')}

    def __init__(self, clock, state='gather/no_rows', tap='gather/toast_stone', close='gather/no_rows'):
        self.state = state
        self.tap = tap
        self.close = close
        super().__init__(clock)

    def render(self):
        return self.frames[self.state]

    def on_click(self, button):
        if self.state == 'gather/row_stone':
            self.state = self.tap
        elif button.name in ('MENU_CLOSE', 'MENU_BACK'):
            self.state = self.close


class TestGatherLoop:
    STOP = dict(object_id=401032, categories=['stone'])

    def gather(self, device, shown_at=0):
        main = GatherInteract(Config('template'), device=device)
        looks = []

        def look_again(stop, look):
            looks.append(look)
            if look == shown_at:
                device.state = 'gather/row_stone'
            return True

        main.gather_look_again = look_again
        return main.gather_interact(stop_of(**self.STOP)), looks

    def test_done(self, clock):
        assert self.gather(Node(clock, state='gather/row_stone')) == ('done', [])

    def test_no_reward_seen(self, clock):
        # The row goes away with the tap and nothing is received: not counted (12-22, 3 stones and 3 eggs)
        device = Node(clock, state='gather/row_stone', tap='gather/no_rows')
        assert self.gather(device) == ('skip', [])
        assert len(device.clicks) == 1

    def test_row_from_another_stance(self, clock):
        assert self.gather(Node(clock), shown_at=1) == ('done', [1])

    def test_nothing_there(self, clock):
        # Somebody took it: no failure
        device = Node(clock)
        assert self.gather(device) == ('skip', [1])
        assert device.clicks == []

    def test_cannot_walk(self, clock):
        main = GatherInteract(Config('template'), device=Node(clock))
        assert main.gather_interact(stop_of(**self.STOP)) == 'skip'

    @pytest.mark.parametrize('page, button', [('home/cook_idle', 'MENU_CLOSE'), ('home/building', 'MENU_BACK')])
    def test_page_of_a_facility(self, clock, page, button):
        device = Node(clock, state='gather/row_stone', tap=page)
        assert self.gather(device) == ('failed', [])
        assert [click.name for click in device.clicks][1:] == [button]

    def test_more_than_one_tap(self, clock):
        # #65: on the JP client the row of a stone stays after the first drops
        class Hard(Node):
            def __init__(self, clock, times):
                self.times = times
                super().__init__(clock, state='gather/row_stone')

            def on_click(self, button):
                super().on_click(button)
                self.shown = self.clock.now

            def render(self):
                if self.state == 'gather/toast_stone' and self.clock.now - self.shown > .5:
                    self.state = 'gather/row_stone' if len(self.clicks) < self.times else 'gather/no_rows'
                return super().render()

        # Two taps for two, never more than GATHER_TAPS: what it gave counts
        for times, taps in ((1, 1), (2, 2), (9, GatherInteract.GATHER_TAPS)):
            device = Hard(clock, times)
            assert self.gather(device) == ('done', [])
            assert len(device.clicks) == taps


class TestEggText:
    def gather(self, clock, monkeypatch, text, looks=0):
        device = Node(clock)
        main = GatherInteract(Config('template'), device=device)
        monkeypatch.setattr(GatherInteract, 'GATHER_EGG_LOOKS', looks)
        main.gather_look_again = lambda stop, look: True
        reads = []

        def read(image):
            reads.append(clock.now)
            return [BoxedResult((800, 350, 900, 378), text, 0.9)]

        monkeypatch.setattr(interact.OCR_EGG_ROW, 'detect_and_ocr', read)
        return main.gather_interact(stop_of(600540, categories=['kibo_egg'])), reads, device.clicks

    def test_once_a_look(self, clock, monkeypatch):
        # Read on every frame before: 174 reads for 32 nests on 12-22
        result, reads, clicks = self.gather(clock, monkeypatch, '395m', looks=2)
        assert result == 'skip' and len(reads) == 3 and not clicks

    def test_found_by_text(self, clock, monkeypatch):
        # The icon does not match: the row is tapped by its text, and again while it stays
        result, reads, clicks = self.gather(clock, monkeypatch, '神秘的蛋？？')
        assert result == 'failed' and len(clicks) == GatherInteract.GATHER_TAPS
        assert len(reads) == GatherInteract.GATHER_TAPS + 1


def test_rows_alike():
    def row(kind, name):
        return GatherRow(button=ClickButton((786, 352, 882, 378)), kind=kind, name=name)

    rows = [row('chop', '悠荡树'), row('chop', '悠荡树'), row('pick', '灌木'), row('hit', '尘石')]
    assert rows_alike(rows, rows[0], []) == rows[:2]
    # Misread the second time
    assert rows_alike([row('chop', 'ペペッリー')], row('chop', 'ペペツリー'), ['ペペツリー'])


def test_tool_row():
    def row(kind, name, y):
        return GatherRow(button=ClickButton((786, y, 882, y + 26)), kind=kind, name=name)

    rows = [row('pick', '狼椒', 303), row('chop', '悠荡树', 352), row('hit', '星辉矿', 401)]
    # A node without any name takes the only row of its tool; a flower has no such fallback
    assert node_row(rows, [], kind='tree') is rows[1]
    assert node_row(rows, [], kind='ore') is rows[2]
    assert node_row([row('hit', '坐石', 364)], ['尘石', '片塵石'], kind='stone') is not None
    # The row of another node is not taken: 12-22 02:57, 焰光石矿 next to a 尘石
    assert node_row([row('hit', '焰光石矿', 364)], ['尘石', '片塵石'], kind='stone') is None
    assert node_row(rows, ['软木', '纤维'], kind='tree') is None
    assert node_row(rows, ['岚灵花'], kind='flower') is None
    assert node_row(rows + [row('chop', '悠荡树', 450)], ['软木', '纤维'], kind='tree') is None


class TestRows:
    @image('gather/rows_three.webp')
    def test_three(self, main: GatherInteract):
        assert main.is_in_main()
        rows = main.gather_rows()
        assert [(row.kind, row.name) for row in rows] == [('pick', '狼椒'), ('pick', '岚灵花'), ('pick', '狼椒')]
        # The node's row is the middle one, 49 px a row; the tap goes to its name
        row = node_row(rows, ['岚灵花'])
        assert row is rows[1] and tuple(row.button.area) == (786, 352, 882, 378)
        assert [tuple(r.button.area)[1] for r in rows] == [303, 352, 401]
        assert not main.gather_toast(['岚灵花'])

    @image('gather/toast_flower.webp')
    def test_toast_flower(self, main: GatherInteract):
        # The 岚灵花 row is gone with the tap, the other two moved to the middle, the toast shows
        assert rows_of(main) == [('pick', '狼椒'), ('pick', '狼椒')]
        assert main.gather_toast(['岚灵花']) and not main.gather_toast(['尘石'])

    @image('gather/row_stone.webp')
    def test_stone(self, main: GatherInteract):
        assert rows_of(main) == [('hit', '尘石')]

    @image('gather/toast_stone.webp')
    def test_toast_stone(self, main: GatherInteract):
        # After the swings: 尘石x10
        assert rows_of(main) == [] and main.gather_toast(['尘石'])

    @image('gather/row_bush.webp')
    def test_bush(self, main: GatherInteract):
        # 灌木 has the hand icon too, it is not a node
        rows = main.gather_rows()
        assert [(row.kind, row.name) for row in rows] == [('pick', '灌木')]
        assert node_row(rows, ['岚灵花']) is None

    @image('gather/row_night.webp')
    def test_night(self, main: GatherInteract):
        assert rows_of(main) == [('pick', '岚灵花')]

    @image('gather/no_rows.webp')
    def test_none(self, main: GatherInteract):
        assert main.is_in_main() and rows_of(main) == [] and not main.gather_toast(['软木', '纤维'])

    @image('gather/row_tree.webp')
    def test_tree(self, main: GatherInteract):
        # The axe row of a tree is named after the tree, next to a 灌木
        rows = main.gather_rows()
        assert [(row.kind, row.name) for row in rows] == [('pick', '灌木'), ('chop', '悠荡树')]
        assert node_row(rows, row_names(stop_of(400527, categories=['tree'])), kind='tree') is rows[1]

    @image('gather/row_ore.webp')
    def test_ore(self, main: GatherInteract):
        rows = main.gather_rows()
        assert [(row.kind, row.name) for row in rows] == [('hit', '星辉矿')]
        assert node_row(rows, row_names(stop_of(1300911, categories=['ore'])), kind='ore') is rows[0]

    @image('gather/rows_crop.webp')
    def test_crops(self, main: GatherInteract):
        # Three 普通新月薯 in range, their rows say 新月薯
        rows = main.gather_rows()
        assert [(row.kind, row.name) for row in rows] == [('pick', '新月薯')] * 3
        assert node_row(rows, ['普通新月薯'], kind='crop') is rows[0]

    @image('gather/toast_tree.webp')
    def test_toast_tree(self, main: GatherInteract):
        assert main.gather_toast(['软木', '纤维']) and toast_amount(main.gather_toast_text) == 6

    @image('gather/toast_crystal.webp')
    def test_toast_crystal(self, main: GatherInteract):
        # The drops of a 星辉矿 are 细碎的星结之辉
        assert main.gather_toast(['星结之辉']) and toast_amount(main.gather_toast_text) == 8
