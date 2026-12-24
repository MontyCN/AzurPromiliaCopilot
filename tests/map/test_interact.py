import re
from dataclasses import dataclass

import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from module.config.config import Config
from module.ocr.keyword import Keyword
from tasks.map.interact import WorldInteract, hud_patterns, interact_ocr
from tests.sim import SimDevice


@dataclass(repr=False, eq=False)
class Interaction(Keyword):
    """Rows of world_interact with their ids and texts, as the generated WorldInteraction keywords have them"""


TALK = Interaction(id=1, name='Interaction_1', cn='对话', en='', jp='話しかける')
CHEST = Interaction(id=23, name='Interaction_23', cn='开启宝箱', en='', jp='宝箱を開ける')
CHEST_24 = Interaction(id=24, name='Interaction_24', cn='开启宝箱', en='', jp='宝箱を開ける')
ACTIVATE = Interaction(id=31, name='Interaction_31', cn='激活星脉节点', en='', jp='星脈ノードを活性化')
DUEL = Interaction(id=34, name='Interaction_34', cn='奇波对决·{0}', en='', jp='キボファイト・{0}')
DUEL_35 = Interaction(id=35, name='Interaction_35', cn='奇波对决·{0}', en='', jp='キボファイト・{0}')
SHOP = Interaction(id=1011, name='Interaction_1011', cn='特殊兑换', en='', jp='特殊交換')
DUEL_CENTRE = Interaction(id=1996, name='Interaction_1996', cn='奇波对决中心', en='', jp='')
DUEL_LEVEL = Interaction(id=1997, name='Interaction_1997', cn='奇波对决地区等级', en='', jp='')


def center(button):
    x1, y1, x2, y2 = button.button
    return (x1 + x2) // 2, (y1 + y2) // 2


class TestHudTexts:
    def test_name(self):
        pattern, = hud_patterns(DUEL)
        assert re.fullmatch(pattern, '奇波对决·燎焰')
        # The dot misread or not read
        assert re.fullmatch(pattern, '奇波对决.燎焰') and re.fullmatch(pattern, '奇波对决燎焰')
        # Other interactions are no names
        assert not re.fullmatch(pattern, '奇波对决中心') and not re.fullmatch(pattern, '奇波对决地区等级')
        assert not re.fullmatch(pattern, '奇波对决·')

    def test_after_process(self):
        ocr = interact_ocr([DUEL, CHEST, SHOP])
        assert ocr.after_process('奇波对决·燎焰') == '奇波对决·{0}'
        assert ocr.after_process('宝箱') == '开启宝箱'
        # The chests of a blueprint by their material, the names of the words table in both languages
        for row in ('木制宝箱', '铁质宝箱', '暗黑宝箱', '打开宝箱', '木製の宝箱', '鉄の宝箱', '金の宝箱', '聖なる宝箱'):
            assert ocr.after_process(row) == '开启宝箱', row
        assert ocr.after_process('特殊兑换') == '特殊兑换'
        assert ocr.after_process('奇波对决中心') == '奇波对决中心'
        assert hud_patterns(SHOP) == []


class TestRows:
    @image('codex/chief_rows.webp')
    def test_shop(self, main: WorldInteract):
        # Next to the 村长: 特殊兑换 and his name (the talk row)
        rows = main.interact_rows([SHOP, TALK, ACTIVATE])
        assert [r.matched_keyword for r in rows] == [SHOP]
        x, y = center(main.interact_row(SHOP))
        assert 760 <= x <= 900 and 325 <= y <= 355
        assert main.interact_row(ACTIVATE) is None

    @image('chest/row.webp')
    def test_chest(self, main: WorldInteract):
        x, y = center(main.interact_row(CHEST))
        assert 780 <= x <= 840 and 350 <= y <= 380
        # Another id of the same text
        assert main.interact_row(CHEST_24) is not None

    @image('kiboduel/world_duelist.webp')
    def test_duelist(self, main: WorldInteract):
        x, y = center(main.interact_row([DUEL, DUEL_35]))
        assert 780 <= x <= 900 and 350 <= y <= 380
        assert main.interact_row(DUEL_CENTRE) is None

    @image('gather/rows_three.webp')
    def test_gather_rows(self, main: WorldInteract):
        # Plants are named after themselves, no interaction text
        assert main.interact_rows([CHEST, SHOP, ACTIVATE, DUEL]) == []

    @image('base/world_day.webp')
    def test_none(self, main: WorldInteract):
        assert main.interact_row(CHEST) is None


class Chest(SimDevice):
    """A field chest: its row until it opens after `taps_needed` taps; the reward popup after it with `popup`"""
    frames = {name: image_load(f'collection/{name}.webp')
              for name in ('chest/row', 'chest/opened', 'base/popup_get_reward', 'base/world_day')}

    def __init__(self, clock, taps_needed=1, popup=False, there=True):
        self.taps_needed = taps_needed
        self.popup = popup
        self.state = 'row' if there else 'none'
        super().__init__(clock)

    def render(self):
        return self.frames[{'row': 'chest/row', 'opened': 'chest/opened', 'reward': 'base/popup_get_reward',
                            'none': 'base/world_day'}[self.state]]

    def on_click(self, button):
        if self.state == 'row':
            self.taps_needed -= 1
            if self.taps_needed <= 0:
                self.state = 'reward' if self.popup else 'opened'
        elif self.state == 'reward':
            self.state = 'opened'


def world(device):
    return WorldInteract(Config('template'), device=device)


class TestUntilGone:
    def test_opened(self, clock):
        device = Chest(clock)
        assert world(device).interact_until_gone(CHEST)
        assert len(device.clicks) == 1 and device.state == 'opened'

    def test_reward_popup(self, clock):
        # The reward of the chest goes to ui_additional, then the world HUD without the row
        device = Chest(clock, popup=True)
        assert world(device).interact_until_gone(CHEST)
        assert device.state == 'opened'
        assert len(device.clicks) == 2

    def test_tapped_again(self, clock):
        # The first tap was lost: tapped again after `retap`
        device = Chest(clock, taps_needed=2)
        assert world(device).interact_until_gone(CHEST)
        assert len(device.clicks) == 2

    def test_stays(self, clock):
        device = Chest(clock, taps_needed=10)
        assert not world(device).interact_until_gone(CHEST, taps=3)
        assert len(device.clicks) == 3

    def test_not_there(self, clock):
        device = Chest(clock, there=False)
        start = clock.now
        assert not world(device).interact_until_gone(CHEST, wait=3)
        assert device.clicks == []
        assert clock.now - start >= 3

    @pytest.mark.parametrize('back', [0., 1.5])
    @pytest.mark.parametrize('pages, opened, clicks', [
        # The tap after the page opens the chest
        (1, True, ['page', 'MENU_CLOSE', 'chest']),
        # Its row opens the page every time: not done, and not for ever
        (9, False, ['page', 'MENU_CLOSE', 'page', 'MENU_CLOSE']),
    ])
    def test_page_of_a_facility(self, clock, back, pages, opened, clicks):
        """The tap hits something next to it and opens a page nothing closes by itself; the row is `back` later"""
        class Facility(Chest):
            frames = {**Chest.frames, 'page': image_load('collection/home/cook_idle.webp')}
            pages_left = pages
            closed_at = 0.
            log = []

            def render(self):
                if self.state == 'page':
                    return self.frames['page']
                if self.state == 'row' and self.clock.now - self.closed_at < back:
                    return self.frames['base/world_day']
                return super().render()

            def on_click(self, button):
                if self.state == 'page':
                    self.state, self.closed_at = 'row', self.clock.now
                    self.log.append(button.name)
                elif self.pages_left:
                    self.pages_left -= 1
                    self.state = 'page'
                    self.log.append('page')
                else:
                    self.state = 'opened'
                    self.log.append('chest')

        device = Facility(clock)
        device.log = []
        assert world(device).interact_until_gone(CHEST) is opened
        assert device.log == clicks and device.state == ('opened' if opened else 'row')
