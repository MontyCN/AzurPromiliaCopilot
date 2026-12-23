import os
from types import SimpleNamespace

import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.base.timer import Timer
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from module.base.lang import set_game_lang
from module.config.config import Config
from module.exception import GuideWaitsError
from tasks.base import guide
from tasks.base.guide import find_waiting_guide, guide_spot, guide_stars, is_answered, is_dimmed, read_guide
from tasks.base.page import Page, page_event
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
    assert is_dimmed(frame)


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
    'home/produce_furnace_bronze.webp', 'battle_pass/jp_task_daily.webp', 'dungeon/catalog.webp',
    'event/jp_event_stages.webp'])
def test_no_guide_on_other_screens(name):
    frame = frame_of(name)
    assert not any(guide_spot(frame, star) for star in guide_stars(frame))
    assert find_waiting_guide(frame) == ''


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
    '接下来我们再看看出货箱', '接下来我们再看看订单看板', '点击按涨幅进行排序',
    '次は出荷箱を見てみましょう', '上昇率順に並べ替えを押してください',
    '点击退出耕作模式', '点击进入耕作模式', '点击切换操控角色', '点击释放奇波技能', '点击星之旅录按钮',
    '点击进行合击', '点击角色按钮', '点击进入升级状态', '点击可以快速选择升级道具', '点击编队按钮', '点击进行编队',
    '选择忒拉拉', '点击返回按钮', '点击退出按钮', '这里这里', '点击释放星决技', '长按打开坐骑轮盘',
    '点击编辑坐骑轮盘', '点击将奇波放入坐骑轮盘中', '点击关闭按钮', '点击奇波进行骑乘', '点击查看奇波',
    '点击因子突变按钮', '点击打开地图', '点击地图等级按钮', '点击奇波按钮', '点击喂食按钮', '点击源脉页签',
    '点击委托按钮', '点击日常委托', '点击武备获取页签', '点击一键选择', '选择奇波', '点击坐骑零食袋按钮',
    '点击周常活跃', '点击打开区域探索度', '点击查看探索度奖励', '点击主菜单按钮', '点击家园中枢按钮',
    '点击奇波管理按钮', '派驻带有伐木天赋的奇波吧', '点击星协集会页签', '点击日渡尘影按钮', '点击心得按钮',
    '点击工业按钮', '点击编辑快捷背包', '点击危机讨伐', '点击编辑奇波网格', '点击一键装配奇波网格', '点击关闭',
    '点击时间调整按钮', '请选择这位对决者', '点击这里可以查看当前地区的地区等级', '点击活跃按钮', '点击奇波羁绊按钮',
    '終了を押して畑仕事モードを終了', '押して畑仕事モードに切り替える', '星旅の記録ボタンを押してください',
    'イベントボタンを押してください', 'キャラクターボタンを押してください', '押すとレベルアップ状態に入ります',
    '押すとレベルアップアイテムを素早く選択できます', 'こっちこっち', '長押しでマウントホイールを開きます',
    '押してマウントホイールを編集する', '押してキボをマウントホイールに追加する', '閉じるボタンを押してください',
    'キボをタップして騎乗', 'マップを押して開く', 'マップレベルボタンを押してください', 'キボボタンを押してください',
    '餌やりボタンを押してください', '全選択タブを押してください', '依頼ボタンを押してください',
    'デイリー依頼を押してください', '装備品の獲得タブを押してください', '全選択をタップ', 'キボを選択',
    '週間活躍度を押してください', 'エリア探索度を押して開く', '押して探索度報酬を確認',
    '星協集会タブを押してください', '日渡の塵影ボタンを押してください', '心得ボタンを押してください',
    'メインメニューボタンを押してください', '工業ボタンを押してください', 'タップしてショートカットバッグを編集する',
    '危機討伐を押してください', '押してキボグリッドを編集する', 'キボグリッドの一括装備を押してください',
    '閉じるを押してください', 'ゲーム内時間設定ボタンを押してください', 'このファイターを選択してみよう',
    'このファイターの選択を解除', 'ここを押すといまいる場所のエリアレベルを確認できる',
    'キボの絆ボタンを押してください', 'キボを確認をタップ', '因子変異ボタンをタップ',
    '押して操作するキャラクターを切り替えます', '押してキボスキルを発動', '押して協力攻撃を発動してください',
    '押して星極スキルを発動', 'マウントおやつ袋ボタンを押してください', '農園本部ボタンを押してください',
    'キボ管理ボタンを押す', '伐採の才能を持つキボを派遣しよう',
]
LEFT = [
    '点击观测', '点击观测一次', '点击确认按钮',  '点击奇特的星结卡配方',
    '点击MAX按钮', '点击开始生产按钮', '点击一键添加按钮', '点击主线委托', '点击开始委托', '点击模式选择按钮',
    '点击多人模式试试看',
    # The first card of the list, whatever it is
    '免费送你一批货物试试完成一次地区订单吧', '这次送你一些货物试试卖出它们获取闪亮的硬币吧',
    '正好这批货物在涨价赶快卖出多赚一些闪亮的硬币吧',
    '今回はただで荷物をあげちゃいますエリアオーダーを1件達成してみましょう',
    '今回の商品はこちらで用意してあります売却して輝くコインを獲得してみましょう',
    'ちょうどこの商品が値上がりしていますね売却して輝くコインを集めましょう',
    # Guides that are switched off today
    '把道具放入快捷背包中就可以在需要的时候快速使用啦', '点击一键装备', '一括装備を押してください',
    '点击骑上风剪鹰', 'スカイホークに騎乗をタップ',
    '选择金麦种子',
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
def test_steps_that_cost_something_are_left(text):
    assert not is_answered(text)


def test_confirm_needs_the_roulette_before():
    assert is_answered('点击确认按钮', '点击将奇波放入坐骑轮盘中')
    assert is_answered('確認ボタンを押してください', '押してキボをマウントホイールに追加する')
    assert not is_answered('点击确认按钮', '正好这批货物在涨价赶快卖出多赚一些闪亮的硬币吧')
    assert not is_answered('点击确认按钮', '点击一键选择')


@pytest.fixture
def player(monkeypatch):
    """A UI under a guide that says `player.text`"""
    main = UI(Config('template'), device=ScreenshotDevice(frame_of('kiboduel/map_guide_deselect.webp')))
    main.text = '点击观测一次'
    main.touched = touches(main, monkeypatch)
    monkeypatch.setattr(guide, 'read_guide', lambda image: main.text and (main.text, (248, 135, 260, 147)) or None)
    return main


class TestLeftToThePlayer:
    def test_told_with_the_text_of_the_guide(self, player):
        player._guide_state['wait'] = Timer(0.05)
        assert not player.handle_guide_spot()
        # not at once: the text is still written, a hint goes by itself
        player._guide_state['wait'].reset()
        assert not player.handle_guide_spot()
        player._guide_state['wait'].limit = -1
        with pytest.raises(GuideWaitsError, match='点击观测一次'):
            player.handle_guide_spot()
        assert player.touched == []

    def test_gone_meanwhile(self, player):
        assert not player.handle_guide_spot()
        player._guide_state['wait'].limit = -1
        text, player.text = player.text, ''
        assert not player.handle_guide_spot()
        player.text = text
        assert not player.handle_guide_spot()

    def test_hint_over_a_bright_screen_stops_nothing(self, player, monkeypatch):
        monkeypatch.setattr(guide, 'is_dimmed', lambda image: False)
        player._guide_state['wait'].limit = -1
        for _ in range(3):
            assert not player.handle_guide_spot()

    def test_step_without_effect(self, player):
        player.text = '点击角色按钮'
        player._guide_state['wait'].limit = -1
        for _ in range(guide.GUIDE_SPOT_TRIES):
            player.interval_timer.clear()
            assert player.handle_guide_spot()
        player.interval_timer.clear()
        assert not player.handle_guide_spot()
        with pytest.raises(GuideWaitsError):
            player.handle_guide_spot()
        assert [how for how, _ in player.touched] == ['click', 'forget'] * guide.GUIDE_SPOT_TRIES

    @pytest.mark.parametrize('enable', (True, False))
    def test_snack_bag_follows_the_setting(self, player, monkeypatch, enable):
        player.text = '点击一键添加按钮'
        monkeypatch.setattr(player.config, 'cross_get', lambda *path, **_: enable, raising=False)
        assert player.handle_guide_spot() is enable

    def test_stuck_task(self, monkeypatch):
        frame = frame_of('kiboduel/lesson_first_guide.webp')
        assert find_waiting_guide(frame) == '点击选择首发奇波'
        # the rescue answers this one
        assert find_waiting_guide(frame_of('map/mount_roulette_guide.webp')) == ''
        assert find_waiting_guide(None) == ''

    @pytest.mark.parametrize('lang, name, text', [
        ('cn', 'sim_first_60002', '点击启行'), ('jp', 'jp_sim_first_60002', '旅立ちを押して')])
    def test_page_that_can_not_be_closed(self, monkeypatch, lang, name, text):
        """
        The way off a page whose X a guide locks says so after a few taps. The UID on the screen kept it from that
        (CN live 12-23: 26 taps, GameTooManyClickError)
        """
        class Clock:
            now = 1000.

            def __call__(self):
                self.now += 0.3
                return self.now

        frame = frame_of(f'event/sim/{name}.webp')
        # As bright as the UID is on a dimmed page
        frame[700:712, 20:230:6] = 230
        set_game_lang(lang)
        try:
            main = UI(Config('template', task='Alas'), device=ScreenshotDevice(frame))
            taps = []

            def tap(button, **_):
                taps.append(str(button))
                assert len(taps) <= 6

            monkeypatch.setattr(main.device, 'click', tap)
            monkeypatch.setattr(main.device, 'screenshot', lambda: frame)
            monkeypatch.setattr('alasio.base.timer.time.perf_counter', Clock())
            with pytest.raises(GuideWaitsError, match=text):
                main.ui_goto(page_event)
            assert set(taps) == {'SIM_HUB_CLOSE'}
            assert text in find_waiting_guide(frame)
        finally:
            Page.clear_connection()
            set_game_lang('cn')

    def test_look_at_a_game_the_player_works_on(self):
        assert guide.guide_on_screen(frame_of('kiboduel/lesson_first_guide.webp')) == '点击选择首发奇波'
        assert '坐骑轮盘' in guide.guide_on_screen(frame_of('map/mount_roulette_guide.webp'))
        assert guide.guide_on_screen(None) == ''


class TestLoopsUnderAGuide:
    def test_every_loop_starts_its_time_anew(self, player):
        player.text = '点击角色按钮'
        seen = []
        for outer in player.loop(timeout=20):
            for inner in player.loop(timeout=5):
                before = outer.timeout._start, inner.timeout._start
                assert player.handle_guide_spot()
                seen += [outer.timeout._start > before[0], inner.timeout._start > before[1]]
                break
            assert player._loop_timeouts == [outer.timeout]
            break
        assert seen == [True, True] and player._loop_timeouts == []

    def test_next_step_keeps_its_page(self, player, monkeypatch):
        player.text = '长按打开坐骑轮盘'
        assert player.handle_guide_spot()
        assert player.guide_running()
        monkeypatch.setattr(player, 'handle_guide', lambda: False)
        monkeypatch.setattr(player, 'handle_mount_snack_overlay', lambda: pytest.fail('closed under the guide'))
        assert not player.ui_additional()

    @pytest.mark.parametrize('name', [
        'event/jp_event_guide1.webp', 'event/jp_event_guide2.webp', 'event/jp_event_guide3.webp',
        'event/jp_event_guide4.webp', 'kiboduel/lesson_bubble.webp', 'kiboduel/jp_duel_guide_next.webp'])
    def test_talk_goes_on_with_a_tap(self, name, monkeypatch):
        # The event page and the duel lessons have the same bubble
        main = UI(Config('template'), device=ScreenshotDevice(frame_of(name)))
        out = touches(main, monkeypatch)
        for _ in range(guide.GUIDE_BUBBLE_LIMIT):
            main.interval_timer.clear()
            main.guide_timer_look.clear()
            assert main.handle_guide()
        assert [how for how, _ in out] == ['click', 'forget'] * guide.GUIDE_BUBBLE_LIMIT
        # A bubble that does not go on runs into the guard against repeated clicks
        main.interval_timer.clear()
        main.guide_timer_look.clear()
        assert main.handle_guide()
        assert out[-1][0] == 'click'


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

    def test_sale_stops_at_the_goods(self, player):
        # guides 30057 and 30081 take the first card after the sort, that may be goods of the player
        for player.text in ('接下来我们再看看出货箱', '点击按涨幅进行排序'):
            assert answer(player)
        touched = list(player.touched)
        for player.text in ('这次送你一些货物试试卖出它们获取闪亮的硬币吧',
                            '正好这批货物在涨价赶快卖出多赚一些闪亮的硬币吧', '点击确认按钮'):
            assert not answer(player)
        assert player.touched == touched

    @pytest.mark.parametrize('dimmed', (True, False))
    def test_hint_of_a_fight_is_no_step(self, player, monkeypatch, dimmed):
        # guide 30117 shows the text of a forced step without its mask
        monkeypatch.setattr(guide, 'is_dimmed', lambda image: dimmed)
        player.text = '点击释放奇波技能'
        assert answer(player) is dimmed

    def test_limit_holds_for_a_text_read_differently(self, player, monkeypatch):
        for n in range(guide.GUIDE_SPOT_TRIES):
            player.text = '点击角色按钮' + '一二三四五六'[n]
            assert answer(player)
        player.text = '点击角色按钮'
        assert not answer(player)
        # the same word at another button is another step
        monkeypatch.setattr(guide, 'read_guide', lambda image: (player.text, (600, 400, 640, 440)))
        assert answer(player)

    def test_setup_is_logged_once(self, player, monkeypatch):
        said = []
        monkeypatch.setattr(guide.logger, 'info', said.append)
        for player.text in ('选择忒拉拉', '选择忒拉拉', '点击角色按钮'):
            assert answer(player)
        assert [line for line in said if 'Set up' in line] == [
            'Set up by the guide of the game: 忒拉拉 joins the squad']

    def test_confirm_long_after_the_roulette(self, player):
        player.text = '点击将奇波放入坐骑轮盘中'
        assert answer(player)
        player._guide_state['after'].limit = -1
        player.text = '点击确认按钮'
        assert not answer(player)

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


@pytest.fixture
def waiting(player, monkeypatch):
    """`player` under 点击观测一次 that lets the game offer its skip: state 0 guide, 1 skip shown, 2 question, 3 gone"""
    player.state, player.looks, player.pressed = 0, 0, []
    player.offer = 3
    now = [100.]
    monkeypatch.setattr('alasio.base.timer.time.perf_counter', lambda: now[0])

    def screenshot():
        now[0] += 2
        player.looks += 1
        if player.state == 0 and player.looks >= player.offer:
            player.state = 1

    def click(button):
        player.pressed.append(str(button))
        player.state = {'GUIDE_SKIP': 2, 'POPUP_CONFIRM': 3}[str(button)]

    monkeypatch.setattr(player.device, 'screenshot', screenshot)
    monkeypatch.setattr(player.device, 'stuck_record_clear', lambda: None, raising=False)
    monkeypatch.setattr(player.device, 'click', click)
    monkeypatch.setattr(
        guide, 'read_guide', lambda image: (player.text, (248, 135, 260, 147)) if player.state < 2 else None)
    monkeypatch.setattr(guide, 'OCR_GUIDE_SKIP', SimpleNamespace(
        ocr_single_line=lambda image: '跳过引导' if player.state == 1 else ''))
    monkeypatch.setattr(
        player, 'dialog_text', lambda: '您好像遇到了什么问题，是否跳过当前引导？' if player.state == 2 else '')
    monkeypatch.setattr(player, 'appear_then_click', lambda button, interval: click(button.name))
    monkeypatch.setattr(player.config.ErrorHandling, 'FirstVisitGuide', 'skip')
    return player


class TestSkipOfTheGame:
    def run(self, main):
        assert not main.handle_guide_spot()
        main._guide_state['wait'].limit = -1
        return main.handle_guide_spot()

    def test_skip(self, waiting):
        assert self.run(waiting)
        assert waiting.pressed == ['GUIDE_SKIP', 'POPUP_CONFIRM']

    def test_not_offered(self, waiting):
        waiting.offer = 10_000
        with pytest.raises(GuideWaitsError, match='点击观测一次'):
            self.run(waiting)
        assert waiting.pressed == [] and waiting.looks * 2 >= guide.GUIDE_SKIP_WAIT

    @pytest.mark.parametrize('text', ('点击选择首发奇波', '点击一个没见过的按钮'))
    def test_only_guides_left_to_the_player(self, waiting, text):
        waiting.text = text
        with pytest.raises(GuideWaitsError):
            self.run(waiting)
        assert waiting.pressed == [] and waiting.looks == 0

    def test_default_is_to_stop(self, waiting, monkeypatch):
        assert Config('template').ErrorHandling.FirstVisitGuide == 'stop'
        monkeypatch.setattr(waiting.config.ErrorHandling, 'FirstVisitGuide', 'stop')
        with pytest.raises(GuideWaitsError):
            self.run(waiting)
        assert waiting.looks == 0

    def test_player_goes_on_meanwhile(self, waiting, monkeypatch):
        waiting.offer = 10_000
        monkeypatch.setattr(guide, 'read_guide', lambda image: (
            '点击角色按钮' if waiting.looks > 4 else waiting.text, (248, 135, 260, 147)))
        assert self.run(waiting)
        assert waiting.pressed == []

    def test_every_guide_with_a_price_is_on_the_list(self):
        # The game offers no skip in a duel lesson, 点击购买 is of an event APC does not open
        rest = [text for text in LEFT if text != '点击购买' and not guide.has_any_word(text, *guide.GUIDE_LEFT_WORDS)]
        assert not [text for text in rest if any(word in text for word in (
            '货物', '荷物', '商品', '确认', '確認', '观测', '観測', '生产', '生産', 'MAX', '开始委托', '依頼',
            '购买', '購入', '配方', 'レシピ'))]
