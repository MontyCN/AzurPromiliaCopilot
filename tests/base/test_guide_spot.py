import os
from types import SimpleNamespace

import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from tasks.base import guide
from tasks.base.guide import guide_spot, guide_stars, is_answered, read_guide
from tasks.base.ui import UI
from tasks.kiboduel.kiboduel import KiboDuel
from tasks.map.control.control import MapControl

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def touches(main, monkeypatch):
    out = []
    monkeypatch.setattr(main.device, 'click_record_remove', lambda b: out.append(('forget', b)), raising=False)
    monkeypatch.setattr(main.device, 'click', lambda b: out.append(('click', b)))
    monkeypatch.setattr(main.device, 'long_click', lambda b, **_: out.append(('hold', b)), raising=False)
    return out


class TestGuideSpot:
    @image('map/mount_roulette_guide.webp')
    def test_mount_roulette_is_held(self, main: UI, monkeypatch):
        # Another player's WorldTrial 12-22: 长按打开坐骑轮盘, the walk waited under it until GameStuckError
        out = touches(main, monkeypatch)
        assert not main.is_in_main()
        assert main.ui_additional()
        (how, button), (forgotten, _) = out
        assert forgotten == 'forget'
        assert how == 'hold'
        # the mount button
        assert abs((button.area[0] + button.area[2]) / 2 - 68) <= 8
        assert abs((button.area[1] + button.area[3]) / 2 - 566) <= 8

    @image('kiboduel/map_guide_deselect.webp')
    def test_duelist_is_tapped(self, main: KiboDuel, monkeypatch):
        # Another player's KiboDuel 12-22: the last step of the tutorial came up while the map was being left
        out = touches(main, monkeypatch)
        assert main.ui_additional()
        (how, button), (forgotten, _) = out
        assert forgotten == 'forget'
        assert how == 'click'
        assert 130 <= button.area[0] < button.area[2] <= 285
        assert 118 <= button.area[1] < button.area[3] <= 165

    @image('kiboduel/map_tier1.webp')
    def test_no_guide(self, main: KiboDuel):
        assert read_guide(main.device.image) is None


class TestGuideSpotSides:
    def test_the_button_is_on_the_side_of_the_star(self):
        area = (500, 300, 740, 380)
        for star, way in (((500, 340), (-1, 0)), ((740, 340), (1, 0)), ((620, 300), (0, -1)), ((620, 380), (0, 1))):
            frame = np.full((720, 1280, 3), 60, dtype=np.uint8)
            frame[area[1]:area[3], area[0]:area[2]] = 250
            x, y = star
            bubble, target = guide_spot(frame, (x - 11, y - 11, x + 12, y + 12))
            assert bubble == area
            assert (target[0] + 6, target[1] + 6) == (x + way[0] * 57, y + way[1] * 57)

    def test_no_bubble(self):
        assert guide_spot(np.full((720, 1280, 3), 60, dtype=np.uint8), (600, 300, 623, 323)) is None


def frame_of(name):
    return image_load(os.path.join(ROOT, 'collection', name))


@pytest.mark.parametrize('name, text, box', [
    # left of the bubble
    ('map/mount_roulette_guide.webp', '长按打开坐骑轮盘', (45, 545, 90, 590)),
    ('kiboduel/map_guide_deselect.webp', '请取消选择这位对决者', (130, 118, 285, 165)),
    ('trial/guide_map_level.webp', '点击地图等级按钮', (40, 122, 275, 164)),
    # below it
    ('kiboduel/lesson_first_guide.webp', '点击选择首发奇波', (496, 649, 784, 690)),
    ('kiboduel/jp_duel_guide_first.webp', '先発キボを選択を押してください', (496, 649, 784, 690)),
    ('kiboduel/jp_duel_guide_replace.webp', 'キボ入れ替えを押してください', (420, 470, 575, 625)),
])
def test_forced_touch_is_read(name, text, box):
    frame = frame_of(name)
    said, target = read_guide(frame)
    # A kana alone on the second line gets a stray character
    assert said.startswith(text) and len(said) <= len(text) + 1
    assert box[0] <= target[0] < target[2] <= box[2] and box[1] <= target[1] < target[3] <= box[3]


@pytest.mark.parametrize('turns', range(4))
def test_star_on_every_side(turns):
    # No frame has a bubble under its button yet
    frame = frame_of('map/mount_roulette_guide.webp')[360:720, 0:360]
    canvas = np.zeros((720, 1280, 3), dtype=np.uint8)
    canvas[180:540, 460:820] = np.rot90(frame, turns)
    star = guide_stars(canvas)[0]
    middle = np.array([(star[0] + star[2]) / 2 - 640, (star[1] + star[3]) / 2 - 360])
    # In the crop the star is at (125, 208), the button left of it
    x, y = 125 - 180, 208 - 180
    for _ in range(turns):
        x, y = y, -x
    assert np.abs(middle - (x, y)).max() <= 3


@pytest.mark.parametrize('name', [
    'map/control/hud_on_foot.webp', 'map/control/hud_riding.webp', 'gather/row_night.webp', 'base/menu_more.webp',
    'home/produce_furnace_bronze.webp', 'battle_pass/task_weekly_mid.webp', 'dungeon/catalog.webp',
    'combat/hub_star.webp'])
def test_no_guide_on_other_screens(name):
    frame = frame_of(name)
    assert not any(guide_spot(frame, star) for star in guide_stars(frame))


def test_small_button_is_met_in_its_middle():
    frame = np.full((720, 1280, 3), 60, dtype=np.uint8)
    frame[300:380, 500:740] = 250
    # A lit button of 30 px, 26 px left of the star: white line, teal glow round it
    frame[322:358, 440:478] = (100, 160, 155)
    frame[324:356, 443:475] = 255
    frame[326:354, 445:473] = (120, 100, 80)
    _, target = guide_spot(frame, (489, 329, 512, 352))
    assert abs((target[0] + target[2]) / 2 - 459) <= 3


# Forced steps of the client, guide_words 12-22: CN and JP
ANSWERED = [
    '长按打开坐骑轮盘', '点击编辑坐骑轮盘', '点击将奇波放入坐骑轮盘中', '点击关闭按钮', '点击奇波进行骑乘',
    '点击坐骑零食袋按钮', '点击打开地图', '点击地图等级按钮', '点击打开区域探索度', '点击查看探索度奖励',
    '请选择这位对决者', '请取消选择这位对决者', '点击这里可以查看当前地区的地区等级',
    '長押しでマウントホイールを開きます', '押してマウントホイールを編集する',
    '押してキボをマウントホイールに追加する', '閉じるボタンを押してください', 'キボをタップして騎乗',
    'マウントおやつ袋ボタンを押してください', 'マップを押して開く', 'マップレベルボタンを押してください',
    'エリア探索度を押して開く', '押して探索度報酬を確認', 'このファイターを選択してみよう',
    'このファイターの選択を解除', 'ここを押すといまいる場所のエリアレベルを確認できる',
]
LEFT = [
    '点击角色按钮', '点击喂食按钮', '点击一键装配奇波网格', '选择忒拉拉', 'キャラクターボタンを押してください',
    '点击观测', '点击观测一次', '点击确认按钮', '免费送你一批货物试试完成一次地区订单吧', '点击奇特的星结卡配方',
    '点击MAX按钮', '点击开始生产按钮', '点击一键添加按钮', '点击主线委托', '点击开始委托', '点击模式选择按钮',
    '点击多人模式试试看', '接下来我们再看看出货箱', '点击按涨幅进行排序',
    '这次送你一些货物试试卖出它们获取闪亮的硬币吧', '正好这批货物在涨价赶快卖出多赚一些闪亮的硬币吧', '选择金麦种子',
    '点击MAX', '点击全部购买', '点击入住', '点击展开菜单', '点击普通的星结卡配方',
    '我这里有很多宝贝都是星临者需要的哦进来看看吧', '这次是新客优惠就不收费啦', '点击购买', '点击选择首发奇波',
    '点击替换奇波', '尝试制作一个波波饼吧', '点击一键放入按钮', '観測を押してください', '1回観測を押してください',
    '確認ボタンを押してください', 'MAXボタンをタップ', '生産開始ボタンをタップ', '一括追加ボタンを押す',
    'メインストーリー依頼を押してください', '依頼を開始を押してください', 'モード選択ボタンを押してください',
    'マルチモードを押してみよう', 'すべて購入を押してください', '金麦の種を選択', '先発キボを選択を押してください',
    'キボ入れ替えを押してください', '入居を押してください', 'メニューを押して開く',
    '普通のステラカードのレシピを押してください', '今回は無料ですよ新規のお客さまへのサービスです',
]


@pytest.mark.parametrize('text', ANSWERED)
def test_steps_that_cost_nothing_are_answered(text):
    assert is_answered(text)


@pytest.mark.parametrize('text', LEFT)
def test_other_guides_are_left(text):
    assert not is_answered(text)


def test_confirm_needs_the_roulette_before():
    assert is_answered('点击确认按钮', '点击将奇波放入坐骑轮盘中')
    assert is_answered('確認ボタンを押してください', '押してキボをマウントホイールに追加する')
    assert not is_answered('点击确认按钮', '正好这批货物在涨价赶快卖出多赚一些闪亮的硬币吧')


@pytest.fixture
def player(monkeypatch):
    """A UI under a guide that says `player.text`"""
    main = UI(Config('template'), device=ScreenshotDevice(frame_of('kiboduel/map_guide_deselect.webp')))
    main.text = '点击观测一次'
    main.touched = touches(main, monkeypatch)
    monkeypatch.setattr(guide, 'read_guide', lambda image: main.text and (main.text, (248, 135, 260, 147)) or None)
    return main


def answer(main):
    main.interval_timer.clear()
    main.guide_timer_look.clear()
    return main.handle_guide_spot()


class TestSteps:
    def test_mount_roulette_to_its_end(self, player):
        # guide 30030 of the client: 确认 stays the only one that needs the step before
        steps = ['长按打开坐骑轮盘', '点击编辑坐骑轮盘', '点击将奇波放入坐骑轮盘中', '点击确认按钮', '点击确认按钮',
                 '点击关闭按钮', '点击奇波进行骑乘']
        for player.text in steps:
            assert answer(player)
        assert [how for how, _ in player.touched if how != 'forget'] == ['hold'] + ['click'] * 6

    def test_confirm_of_a_sale(self, player):
        for player.text in ('正好这批货物在涨价赶快卖出多赚一些闪亮的硬币吧', '点击确认按钮'):
            assert not answer(player)
        assert player.touched == []

    def test_confirm_long_after_the_roulette(self, player):
        player.text = '点击将奇波放入坐骑轮盘中'
        assert answer(player)
        player._guide_state['after'].limit = -1
        player.text = '点击确认按钮'
        assert not answer(player)

    def test_step_without_effect(self, player):
        player.text = '点击关闭按钮'
        assert [answer(player) for _ in range(guide.GUIDE_SPOT_TRIES + 2)] == [True] * 6 + [False] * 2
        assert [how for how, _ in player.touched] == ['click', 'forget'] * guide.GUIDE_SPOT_TRIES

    @pytest.mark.parametrize('enable', (True, False))
    def test_snack_bag_follows_the_setting(self, player, monkeypatch, enable):
        player.text = '点击一键添加按钮'
        monkeypatch.setattr(player.config, 'cross_get', lambda *path, **_: enable, raising=False)
        assert answer(player) is enable

    def test_next_step_keeps_its_page(self, player, monkeypatch):
        player.text = '长按打开坐骑轮盘'
        assert answer(player)
        assert player.guide_running()
        monkeypatch.setattr(player, 'handle_mount_snack_overlay', lambda: pytest.fail('closed under the guide'))
        assert not player.ui_additional()

    def test_mount_waits_for_the_end_of_the_guide(self, player, monkeypatch):
        now = [0.]
        state = {'ride': False}
        control = MapControl(player.config, device=player.device)
        monkeypatch.setattr('tasks.map.control.control.time.time', lambda: now[0])

        def screenshot():
            now[0] += 1

        def additional():
            # The guide takes longer than the button has
            state['ride'] = now[0] > control.MOUNT_TIMEOUT * 2
            return True

        control.device.screenshot = screenshot
        for name, value in {
            'joystick': SimpleNamespace(release=lambda: None, tap=lambda button: None), 'ui_additional': additional,
            'is_in_main': lambda: state['ride'], 'guide_running': lambda: not state['ride'],
            'is_mount_available': lambda: True, 'is_mounted': lambda: state['ride'],
            '_nav_should_feed_mount': lambda: False, 'is_flying': lambda: False,
            '_nav_sync_speed_max': lambda motion: None, '_nav_count': lambda name: None,
        }.items():
            monkeypatch.setitem(control.__dict__, name, value)
        assert control.mount_set(True)
