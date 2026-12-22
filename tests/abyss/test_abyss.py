import pytest
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotNotProvided

from assets.abyss.page.asset import ABYSS_PRESET_CHECK, ABYSS_START
from tasks.abyss.abyss import ABYSS_SAVE_EXIT, Abyss, AbyssOverToday, card_numeral
from tasks.abyss.keywords import AbyssMode, AbyssStage
from tasks.base.page import (
    page_abyss, page_abyss_prepare, page_abyss_rewards, page_abyss_stages, page_commission_star, page_crisis,
)

SULIU = AbyssMode.find(1)


class TestAbyssPages:
    @image('abyss/hub_star.webp')
    def test_hub(self, main: Abyss):
        # 星协集会: the 日渡尘影 card next to 危机讨伐, it reads 塑流圜影 0层 since the owner's story push
        assert main.ui_get_current_page() == page_commission_star
        assert not main.ui_page_appear(page_crisis)

    @image('abyss/modes.webp')
    def test_modes(self, main: Abyss):
        # The mode page: 塑流圜影 0/21 open, 恒溯圜影 locked, 汐变圜影 0/21 locked with its reset timer
        assert main.ui_get_current_page() == page_abyss
        # The label of 塑流圜影 at the bottom left
        label = main.abyss_mode_label(SULIU)
        assert label.box[0] < 400 and label.box[1] > 450
        assert not main.is_abyss_mode_locked()
        # Clicked only once a second read finds it at the same place (the ring turns in)
        with pytest.raises(ScreenshotNotProvided):
            main.abyss_mode_enter(SULIU)
        assert not main.device.clicks

    @image('abyss/stages.webp')
    def test_stages(self, main: Abyss):
        # 塑流圜影 never cleared: I open, II-V locked (V cut at the right edge), 0/21 stars
        assert main.ui_get_current_page() == page_abyss_stages
        assert main.abyss_stars() == 0
        cards = main.abyss_cards(SULIU)
        assert sorted(cards) == [1, 2, 3, 4, 5]
        assert cards[1].locked is False
        assert cards[2].locked and cards[3].locked and cards[4].locked
        assert cards[5].locked is None
        # The card art of I, above its label
        assert 230 < cards[1].button.area[0] < 300

    @image('abyss/stages_end.webp')
    def test_stages_end(self, main: Abyss):
        # Dragged to the end: III-VII, all locked
        cards = main.abyss_cards(SULIU)
        assert sorted(cards) == [3, 4, 5, 6, 7]
        assert all(card.locked for card in cards.values())

    @image('abyss/stage_empty_team.webp')
    def test_stage_panel(self, main: Abyss):
        # 塑流圜影I: 星沙颂痕 迅岚, Lv.40 冰灵偶, three goals, the team of the stage empty
        assert main.ui_get_current_page() == page_abyss_prepare
        assert main.appear(ABYSS_START)
        assert not main.appear(ABYSS_PRESET_CHECK)
        with pytest.raises(ScreenshotNotProvided):
            main.abyss_team_fill(preset=1)
        # The team is empty: 预设编队 opens the presets
        assert main.device.clicks[-1].name == 'ABYSS_PRESET'

    @image('abyss/presets.webp')
    def test_presets(self, main: Abyss):
        # 预设编队 over the panel: 01 第一小队 (Lv.60 / 54 / 51), 02-04 empty
        assert main.appear(ABYSS_PRESET_CHECK)
        with pytest.raises(ScreenshotNotProvided):
            main.abyss_team_fill(preset=1)
        click = main.device.clicks[-1]
        assert click.name == 'ABYSS_PRESET_1'
        # The check mark at the top right of the row of 01
        assert 480 < click.area[0] < 510 and 120 < click.area[1] < 145

    @image('abyss/rewards.webp')
    def test_rewards(self, main: Abyss):
        # 奖励馈赠 of 塑流圜影: 获得3颗星星 (0/3) ... all 进行中
        assert main.ui_get_current_page() == page_abyss_rewards

    @image('abyss/modes_locked_toast.webp')
    def test_locked_toast(self, main: Abyss):
        # A tap on 恒溯圜影: 需要通关上一难度才能解锁, the mode page stays
        assert main.ui_get_current_page() == page_abyss
        assert main.is_abyss_mode_locked()


class TestAbyssData:
    def test_numerals(self):
        # OCR of the card labels (live 12-04): II comes as I, III as IⅢ
        assert card_numeral('塑流圜影I', SULIU) == 1
        assert card_numeral('塑流園影IV', SULIU) == 4
        assert card_numeral('塑流圆影VI', SULIU) == 6
        assert card_numeral('塑流圜影VII', SULIU) == 7
        assert card_numeral('塑流園影IⅢ', SULIU) is None
        assert card_numeral('塑流圜', SULIU) is None
        assert card_numeral('恒溯圜影II', SULIU) is None
        assert card_numeral('塑流圜影Ⅱ', SULIU) == 2

    def test_stages(self):
        # abbys_level and their dungeons: 塑流 one team Lv.40-70, 5 min; 恒溯 two teams Lv.60-80, 10 min
        assert SULIU.cn == '塑流圜影' and SULIU.teams == 1
        assert SULIU.milestones == (3, 6, 9, 12, 15, 18, 21)
        levels = [AbyssStage.find(i).level for i in SULIU.stages]
        assert levels == [40, 45, 50, 55, 60, 65, 70]
        first = AbyssStage.find(SULIU.stages[0])
        assert (first.index, first.time_limit, first.stamina) == (1, 300, 20)
        assert first.stars == ('击败所有敌人', '无人倒地', '剩余时间大于3分钟')
        hengsu = AbyssMode.find(2)
        assert hengsu.teams == 2 and hengsu.unlock == '13111#10007'
        assert [AbyssStage.find(i).level for i in hengsu.stages] == [60, 65, 68, 70, 72, 75, 80]


class TestAbyssCleared:
    @image('abyss/stages_cleared1.webp')
    def test_stages_cleared(self, main: Abyss):
        # 塑流圜影I won by hand in 12 s with all goals: 3 gold stars, its box gold with a red badge, II unlocked,
        # 3/21 stars and the badge of 奖励馈赠
        cards = main.abyss_cards(SULIU)
        assert cards[1].stars == 3 and cards[1].box
        assert cards[2].locked is False and cards[2].stars == 0 and not cards[2].box
        assert cards[3].locked and cards[3].stars == 0
        # V is cut at the right edge, its stars are on screen
        assert cards[5].locked is None and cards[5].stars == 0
        assert main.abyss_stars() == 3
        with pytest.raises(ScreenshotNotProvided):
            main.abyss_rewards_claim()
        assert main.device.clicks[-1].name == 'ABYSS_STAGES_CHECK'

    @image('abyss/stages.webp')
    def test_no_rewards(self, main: Abyss):
        assert main.abyss_rewards_claim() == 0
        assert not any(card.box for card in main.abyss_cards(SULIU).values())

    @image('abyss/rewards_ready.webp')
    def test_rewards_ready(self, main: Abyss):
        # 获得3颗星星 (3/3) 领取, the others 进行中
        assert main.ui_get_current_page() == page_abyss_rewards

    @image('abyss/result_won.webp')
    def test_result(self, main: Abyss):
        # BATTLE RESULTS, TRIAL COMPLETED, S, TIME 0:12, the three goals with gold stars, 返回 / 下一关
        assert main.combat_execute_end() is True
        assert main.handle_combat_result() and main.handle_combat_result()
        assert main.abyss_result_time == 12
        assert main.device.clicks[-1].name == 'ABYSS_RESULT_BACK'

    @image('abyss/hud_start.webp')
    def test_hud(self, main: Abyss):
        # 塑流圜影I 第1间: the door, 挑战目标, 前往调查 0/1; no auto toggle, no damage row
        assert main.is_combat_executing()
        assert main.is_combat_approach()
        assert main.combat_execute_end() is None

    @image('abyss/buff_popup.webp')
    def test_buff_popup(self, main: Abyss):
        # 星沙颂痕：迅岚 when the fight begins, 点击任意处关闭
        assert not main.is_combat_executing()
        assert main.handle_combat_popup()


class TestAbyssHudJp:
    @image('abyss/jp_fight_hud.webp')
    def test_hud_not_result(self, main: Abyss):
        # A fight going on is no BATTLE RESULTS: its 返回 alone ends a fight on the cloud stream
        assert main.combat_execute_end() is None


class TestAbyssResult2:
    @image('abyss/result_won2.webp')
    def test_result2(self, main: Abyss):
        # 塑流圜影II won by hand in 24 s, another member's art behind TRIAL COMPLETED
        assert main.combat_execute_end() is True


class TestAbyssLater:
    @image('abyss/defeat.webp')
    def test_defeat(self, main: Abyss):
        # 塑流圜影VII lost on its 5 min timer: DUEL DEFEAT, 退出挑战 / 重新挑战; the kibo duel has the same title
        assert main.combat_execute_end() is False
        with pytest.raises(ScreenshotNotProvided):
            main.combat_defeat_exit(skip_first_screenshot=True)
        assert main.device.clicks[-1].name == 'DEFEAT_EXIT'

    @image('abyss/stages_two_stars.webp')
    def test_two_stars(self, main: Abyss):
        # After V: II-IV three stars, V two (no 剩余时间大于3分钟 in 161 s), VI open; claimed boxes show a check
        cards = main.abyss_cards(SULIU)
        assert {i: c.stars for i, c in cards.items()} == {2: 3, 3: 3, 4: 3, 5: 2, 6: 0}
        assert not any(c.box for c in cards.values())
        assert cards[6].locked is False
        assert main.abyss_stars() == 14
        assert not main.abyss_rewards_ready()

    @image('abyss/stages_after_loss.webp')
    def test_after_loss(self, main: Abyss):
        # Back from DUEL DEFEAT of VII: III-VII, 16/21, VII open without stars
        cards = main.abyss_cards(SULIU)
        assert {i: c.stars for i, c in cards.items()} == {3: 3, 4: 3, 5: 2, 6: 2, 7: 0}
        assert cards[7].locked is False
        assert main.abyss_stars() == 16


class TestAbyssIndoors:
    def test_end_outdoors(self, monkeypatch):
        # Indoors at the end (the frames are World's tests): out through World.world_leave_indoors(); outdoors: stay
        import numpy as np
        from alasio.testing.screenshot_device import ScreenshotDevice
        from module.config.config import Config
        from tasks.map.world.world import World
        calls = []
        monkeypatch.setattr(World, 'ui_goto_main', lambda self: None)
        monkeypatch.setattr(Abyss, 'ui_goto_main', lambda self: None)
        monkeypatch.setattr(World, 'world_leave_indoors',
                            lambda self, plane=None, position=None: calls.append('out') or True)
        abyss = Abyss(config=Config('template', task='Abyss'),
                      device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        abyss.device.screenshot = lambda: abyss.device.image
        for indoors, moved in ((True, True), (False, False)):
            monkeypatch.setattr(World, 'is_indoors', lambda self, indoors=indoors: indoors)
            assert abyss.abyss_end_outdoors() is moved
        assert calls == ['out']


class TestAbyssResultTime:
    @image('abyss/result_won2.webp')
    def test_result_time(self, main: Abyss):
        # TIME: 0:24 on BATTLE RESULTS of II, read twice the same before 返回
        assert main.handle_combat_result()
        assert main.abyss_result_time is None
        assert not main.device.clicks
        assert main.handle_combat_result()
        assert main.abyss_result_time == 24
        assert main.device.clicks[-1].name == 'ABYSS_RESULT_BACK'


@image('abyss/resumed_room_approach.webp')
def test_resumed_room_is_fought_on_the_way_to_page_abyss(main: Abyss, monkeypatch):
    """12-21: after 挑战再开 the game loads into the room saved (前往调查 0/1); page_abyss never shows on the way, so
    ui_goto(page_abyss) waited until GameStuckError every 9 min. The room is fought from ui_additional now."""
    fought = []
    monkeypatch.setattr(main, 'abyss_resume_fight', lambda: fought.append(True))
    main.abyss_resumed = True
    assert main.is_combat_executing()
    assert main.ui_additional() is True
    assert fought == [True]
    # without a resume the stage HUD is left to the rest of ui_additional
    fought.clear()
    main.abyss_resumed = False
    main.ui_additional()
    assert fought == []


@image('abyss/resume_prompt_lost_today.webp')
def test_resume_prompt_after_a_loss_ends_the_day(main: Abyss, clock, monkeypatch):
    """12-21 14:19: the resumed stage was lost, on the way to page_abyss the question of the stage in progress was
    closed and 日渡尘影 tapped again, until GameTooManyClickError. The question after a loss ends the run of the day."""
    clicks = []
    monkeypatch.setattr(main.device, 'click', lambda button: clicks.append(str(button)))
    monkeypatch.setattr(Abyss, 'abyss_tries_left', lambda self: 0)
    with pytest.raises(AbyssOverToday):
        main.ui_additional()
    assert clicks == ['ABYSS_DIALOG_CLOSE']
    assert main.abyss_resumed is False
    # the question is still on screen while it closes: no second tap, no second end
    assert main.handle_abyss_resume() is True
    assert clicks == ['ABYSS_DIALOG_CLOSE']
    # with tries left the stage goes on
    monkeypatch.setattr(Abyss, 'abyss_tries_left', lambda self: 3)
    main.config.Abyss.Misses = ''
    main.interval_clear(ABYSS_SAVE_EXIT)
    assert main.handle_abyss_resume() is True
    assert clicks == ['ABYSS_DIALOG_CLOSE', 'ABYSS_SAVE_EXIT']
    assert main.abyss_resumed is True
    # The question names the stage and the room: 恒溯圜影VII·第2间
    stage, room = main._abyss_saved
    assert (stage.id, room) == (20007, 1)


@image('abyss/resume_prompt_lost_today.webp')
def test_resume_prompt_of_a_lost_stage_is_given_up(main: Abyss, clock, monkeypatch):
    """恒溯 VII was resumed in its lost room on 12-21 and 12-22, with the team and the rest of the clock of 12-19"""
    monkeypatch.setattr(Abyss, 'abyss_tries_left', lambda self: 3)
    main.config.Abyss.Misses = '10007:4:76:2026-12-19;20007:1:76:2026-12-19'
    monkeypatch.setattr(Abyss, 'abyss_give_up', True)
    assert main.handle_abyss_resume() is True
    assert [str(b) for b in main.device.clicks] == ['ABYSS_GIVE_UP']
    assert main.abyss_resumed is False
    # Another stage was lost, not this one
    main.config.Abyss.Misses = '10007:4:76:2026-12-19'
    main.interval_clear(ABYSS_SAVE_EXIT)
    assert main.handle_abyss_resume() is True
    assert str(main.device.clicks[-1]) == 'ABYSS_SAVE_EXIT'


@image('abyss/resume_prompt_lost_today.webp')
def test_give_up_is_off_until_seen_live(main: Abyss, clock, monkeypatch):
    """放弃挑战 is not clicked: a stage lost on an earlier day goes on, one lost today waits for tomorrow"""
    from module.base.server_day import server_day
    monkeypatch.setattr(Abyss, 'abyss_tries_left', lambda self: 3)
    main.config.Abyss.Misses = '20007:1:76:2026-12-19'
    assert main.handle_abyss_resume() is True
    assert [str(b) for b in main.device.clicks] == ['ABYSS_SAVE_EXIT']
    main.config.Abyss.Misses = f'20007:2:76:{server_day()}'
    main.interval_clear(ABYSS_SAVE_EXIT)
    with pytest.raises(AbyssOverToday):
        main.handle_abyss_resume()
    assert str(main.device.clicks[-1]) == 'ABYSS_DIALOG_CLOSE'


@pytest.mark.parametrize('text, stage, room', [
    ('当前进度：恒溯圜影VII·第2间', 20007, 1),
    ('当前进度:恒溯圆影Ⅶ.第2间', 20007, 1),
    ('当前进度：塑流圜影V·第1间', 10005, 0),
    ('現在の進行度：悠久の円環Ⅰ·第2室', 20001, 1),
    ('当前进度：', None, 0),
])
def test_saved_stage(text, stage, room):
    from tasks.abyss.abyss import parse_saved_stage
    got, got_room = parse_saved_stage(text)
    assert (got.id if got else None, got_room) == (stage, room)


def test_teams_change_rooms_after_a_miss(monkeypatch):
    """The order of the two teams that gained nothing is not tried twice in a row"""
    import numpy as np
    from alasio.testing.screenshot_device import ScreenshotDevice
    from module.config.config import Config
    from tasks.abyss.keywords import AbyssStage
    main = Abyss(config=Config('template', task='Abyss'),
                 device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
    stage = AbyssStage.find(20007)
    main.abyss_pair = (4, 3)
    main.abyss_pair_names = (('源千代', '兰香子', '星临者'), ('末音', '涂山小玉', '莉莉'))
    main.config.Abyss.Misses = ''
    order = main.abyss_pair_order(stage)
    main.config.Abyss.Misses = '20007:1:76:2026-12-19'
    assert main.abyss_pair_order(stage) == order[::-1]
    main.config.Abyss.Misses = '20007:2:76:2026-12-19'
    assert main.abyss_pair_order(stage) == order


def test_stages_of_one_team_take_the_active_squad(monkeypatch):
    """塑流 VII kept its team of early December while the active squad was ten levels stronger (12-19)"""
    import numpy as np
    from alasio.testing.screenshot_device import ScreenshotDevice
    from module.config.config import Config
    from tasks.abyss.keywords import AbyssStage
    main = Abyss(config=Config('template', task='Abyss'),
                 device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
    fills = []
    monkeypatch.setattr(main, 'abyss_team_fill',
                        lambda preset, force=False, **kwargs: fills.append((preset, force)) or True)
    stage = AbyssStage.find(10007)
    monkeypatch.setattr('tasks.tool.team.abyss_first_preset', lambda name: 4)
    main.abyss_teams_fill(stage)
    main.abyss_teams_fill(stage)
    # Set once a run, then kept
    assert fills == [(4, True), (4, False)]
    # Presets: only an empty team is filled
    fills.clear()
    main.config.Abyss.Teams = 'preset'
    main.config.Abyss.Preset = 2
    main.abyss_teams_fill(stage)
    assert fills == [(2, False)]


def test_run_ends_when_the_day_is_over(monkeypatch):
    """AbyssOverToday raised on the way to page_abyss: the run ends where the big map opens and waits for tomorrow"""
    import numpy as np
    from alasio.testing.screenshot_device import ScreenshotDevice
    from module.config.config import Config
    main = Abyss(config=Config('template', task='Abyss'),
                 device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
    calls = []
    monkeypatch.setattr(main, 'combat_leftover', lambda skip_first_screenshot=True: False)
    monkeypatch.setattr(main, 'abyss_modes_to_run', lambda: [AbyssMode.find(1), AbyssMode.find(2)])
    monkeypatch.setattr(type(main.config.AbyssLossesToday), 'update', lambda self: None)
    monkeypatch.setattr(type(main.config.AbyssRetriesToday), 'update', lambda self: None)
    main.config.AbyssLossesToday.Value = 0

    def ui_ensure(page, skip_first_screenshot=True):
        calls.append(str(page))
        raise AbyssOverToday

    monkeypatch.setattr(main, 'ui_ensure', ui_ensure)
    monkeypatch.setattr(main, 'abyss_end_outdoors', lambda: calls.append('outdoors'))
    monkeypatch.setattr(main.config, 'task_delay', lambda **kwargs: calls.append(kwargs))
    main.run()
    assert calls == ['page_abyss', 'outdoors', {'server_update': True}]
