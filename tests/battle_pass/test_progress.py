import pytest
from alasio.testing.screenshot import image

from tasks.battle_pass.progress import BattlePassProgress
from tests.jp_util import jp


class TestTaskCards:
    @image('battle_pass/task_weekly_progress.webp')
    def test_progress(self, main: BattlePassProgress):
        # The weekly tab at its start: the cards still to do, with their progress
        cards = [(c.task.name, c.current, c.total, c.claimed) for c in main.battle_pass_task_cards('weekly')]
        assert cards[:2] == [('BattlePassTask_1001203', 0, 5, False), ('BattlePassTask_1001205', 2, 5, False)]
        assert len(cards) == 3

    @image('battle_pass/task_weekly_mid.webp')
    def test_claimed(self, main: BattlePassProgress):
        # Claimed cards have no progress, 已领取 under them; the cards cut at the edges are left out
        cards = {c.task.name: c for c in main.battle_pass_task_cards('weekly')}
        assert set(cards) == {'BattlePassTask_1001204', 'BattlePassTask_1001206'}
        assert cards['BattlePassTask_1001204'].claimed and cards['BattlePassTask_1001204'].done

    @image('battle_pass/task_weekly_claimed.webp')
    def test_special_kibo(self, main: BattlePassProgress):
        # 挑战或星结3只特异体奇波 claimed in a week without field fights: 危机讨伐 bosses count
        cards = {c.task.name: c for c in main.battle_pass_task_cards('weekly')}
        assert cards['BattlePassTask_1001211'].claimed

    @pytest.mark.usefixtures(jp.__name__)
    @image('battle_pass/jp_task_daily.webp')
    def test_claimable_jp(self, main: BattlePassProgress):
        # 受け取る under the first two: done, they show no progress
        cards = [(c.task.cn, c.current, c.total, c.done) for c in main.battle_pass_task_cards('daily')]
        assert cards == [('登录游戏', 1, 1, True), ('消耗100点原初之流', 100, 100, True),
                         ('日常活跃度达到100', 0, 100, False)]


class TestTaskCardPairing:
    @image('battle_pass/task_weekly_progress.webp')
    def test_pairing_by_card(self, main: BattlePassProgress, monkeypatch):
        # The OCR gives its texts in no set order: titles and progress are paired by the card they sit in
        from module.ocr.ocr import Ocr
        detect = Ocr.detect_and_ocr
        monkeypatch.setattr(Ocr, 'detect_and_ocr', lambda self, image, **kwargs: detect(self, image, **kwargs)[::-1])
        cards = {c.task.name: (c.current, c.total) for c in main.battle_pass_task_cards('weekly')}
        assert cards['BattlePassTask_1001203'] == (0, 5)
        assert cards['BattlePassTask_1001205'] == (2, 5)


class TestDragViews:
    def test_drags_inside_the_lists(self):
        # Drags that start or end outside a list's scroll view move nothing (live 12-03 23:37-23:41: the 游记 row
        # dragged from the art on its right, the 主线委托 cards from the chapter art on their left)
        from tasks.battle_pass.progress import TASK_CARD_LIST
        from tasks.dungeon.dungeon import DUNGEON_CARD_LIST
        from tasks.dungeon.main_quest import MAIN_QUEST_CARD_LIST
        views = {
            # x1, y1, x2, y2 of the cards measured on the captures of task_weekly_*, main_quest, dungeon/catalog
            TASK_CARD_LIST: (320, 440, 740, 560),
            MAIN_QUEST_CARD_LIST: (650, 150, 1240, 540),
            DUNGEON_CARD_LIST: (40, 160, 710, 560),
        }
        for drag_list, (x1, y1, x2, y2) in views.items():
            for forward in (True, False):
                for _ in range(200):
                    for x, y in drag_list.drag_points(forward):
                        assert x1 <= x <= x2 and y1 <= y <= y2, (drag_list, x, y)


def test_progress_read_whole_row(clock, monkeypatch):
    # The weekly tab of 游记 at three scroll positions (captures), moved only by drags inside the card row
    import cv2
    from module.config.config import Config
    from tests.sim import SimDevice
    from tasks.battle_pass.progress import TASK_CARD_LIST

    frames = [cv2.cvtColor(cv2.imread(f'collection/battle_pass/{name}.webp'), cv2.COLOR_BGR2RGB)
              for name in ('task_weekly_progress', 'task_weekly_mid', 'task_weekly_claimed')]
    x1, y1, x2, y2 = TASK_CARD_LIST.area

    class Row(SimDevice):
        position = 1
        outside = 0

        def render(self):
            return frames[self.position]

        def on_drag(self, p1, p2):
            if not all(x1 <= x <= x2 and y1 <= y <= y2 for x, y in (p1, p2)):
                # On the art or the tabs: nothing moves
                self.outside += 1
                return
            step = 1 if p2[0] < p1[0] else -1
            self.position = min(max(self.position + step, 0), len(frames) - 1)

        def click_record_clear(self):
            pass

    device = Row(clock)
    main = BattlePassProgress(config=Config('template', task='BattlePass'), device=device)
    # Already on the weekly tab
    monkeypatch.setattr(type(main), 'ui_ensure', lambda self, destination, skip_first_screenshot=True: None)
    from tasks.battle_pass import progress
    monkeypatch.setattr(progress.BATTLE_PASS_TAB, 'set', lambda state, main: True)

    def tab_set(state, main):
        # A tab opens its row at the first card, Switch.set() ends on a screenshot of it
        device.position = 0
        main.device.screenshot()
        return True

    monkeypatch.setattr(progress.BATTLE_PASS_TASK_TAB, 'set', tab_set)
    cards = main.battle_pass_progress('weekly')
    names = {task.name for task in cards}
    assert {'BattlePassTask_1001203', 'BattlePassTask_1001205', 'BattlePassTask_1001204',
            'BattlePassTask_1001206', 'BattlePassTask_1001211'} <= names
    assert device.outside == 0
    # From the first card (the tab opened anew) to the end: two drags that do not move there
    assert all(p2[0] < p1[0] for p1, p2 in device.drags)
    assert len(device.drags) <= 5
