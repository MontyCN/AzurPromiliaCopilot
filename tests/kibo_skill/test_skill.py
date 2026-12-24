import numpy as np
import pytest
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from assets.kibo_skill.asset import CODEX_DETAIL_CHECK
from assets.team.asset import KIBO_PICK_CHECK
from module.config.config import Config
from module.config.config_file import ConfigFile
from tasks.combat.field import ring_fill
from tasks.kibo_skill.plan import SkillProgress, SkillRecord, band_rate, choose, goals, parse_counter
from tasks.kibo_skill.skill import (
    KIBO_SKILL_RING, KiboSkill, parse_survey_exp, resolve_species, skill_task_checked, skill_text_two_lines,
    species_by_name)
from tasks.kibo_skill.survey import LEVEL_EXP, LEVEL_UNI, SKILL_SPECIES, SKILL_TIERS, TASK_EXP
from tasks.tool.team import KIBO_NEXT, KIBO_PREV
from tests.jp_util import jp

BLACK = np.zeros((720, 1280, 3), dtype=np.uint8)


class TestSurvey:
    def test_tables(self):
        assert SKILL_TIERS == (3, 10, 15, 25, 50)
        assert TASK_EXP == 10
        # the 18 tasks of a species are exactly the exp of the 10 levels
        assert sum(LEVEL_EXP) == 180
        assert LEVEL_UNI[1] == 800 and LEVEL_UNI[-1] == 8000
        assert len(SKILL_SPECIES) == 216 and 500001 in SKILL_SPECIES

    def test_band_rate(self):
        assert band_rate(10) == (800 / 10 + 1200 / 10 + 1600 / 10) / 3
        assert band_rate(30) > band_rate(20) > band_rate(10)
        # the top level pays nothing more
        assert band_rate(0) == 0.


class TestCounter:
    def test_slash(self):
        assert parse_counter('0/3') == (0, 3)
        assert parse_counter('3/10') == (3, 10)
        assert parse_counter('24/25') == (24, 25)

    def test_slash_as_one(self):
        # 2/3 read as 213 (live 12-18), 0/3 as 013
        assert parse_counter('213') == (2, 3)
        assert parse_counter('013') == (0, 3)
        assert parse_counter('7110') == (7, 10)
        # the JP client, 0/3 as 073
        assert parse_counter('073') == (0, 3)

    def test_not_a_counter(self):
        # the text of a finished chain, 累计释放…技能50次 without a counter
        assert parse_counter('50次') is None
        assert parse_counter('能50次') is None
        assert parse_counter('') is None
        # not a tier of the chain
        assert parse_counter('3/7') is None
        assert parse_counter('9/3') is None

    def test_survey_exp(self):
        assert parse_survey_exp('下一等级(10/30)') == (10, 30)
        assert parse_survey_exp('下一等级（0/10）') == (0, 10)
        assert parse_survey_exp('下一等级') is None


class TestProgress:
    def test_cast(self):
        p = SkillProgress(species=500357, casts=2, tier=3)
        p.cast()
        assert (p.casts, p.tier, p.done) == (3, 10, False)
        p.cast(47)
        assert p.done and p.tier == 50

    def test_priority(self):
        cheap = SkillProgress(species=1, casts=0, tier=3, need=10, read=True)
        nearly = SkillProgress(species=2, casts=9, tier=10, need=10, read=True)
        far = SkillProgress(species=3, casts=25, tier=50, need=30, read=True)
        assert nearly.priority > cheap.priority > far.priority
        assert not SkillProgress(species=4, done=True).worth
        assert not SkillProgress(species=5, need=0).worth

    def test_choose(self, tmp_path):
        record = SkillRecord(ConfigFile('apc', 'kiboskill', folder=str(tmp_path)))
        record.set(SkillProgress(species=10, casts=0, tier=3, need=30, read=True))
        record.set(SkillProgress(species=11, casts=10, tier=15, need=10, read=True))
        record.set(SkillProgress(species=12, done=True, read=True))
        record.set(SkillProgress(species=13, casts=2, tier=3, need=10, read=True))
        # 14 was never read: assumed at 0/3 of the lowest band
        targets = choose(record, [10, 11, 12, 13, 14])
        assert [p.species for p in targets] == [13, 10, 14]
        assert not targets[2].read
        # on through 3/10 and 10/15, not 15/25
        assert goals(targets) == {13: 13, 10: 15, 14: 15}
        assert goals([SkillProgress(species=1, casts=12, tier=15)]) == {1: 3}
        assert goals([SkillProgress(species=1, casts=20, tier=25)]) == {1: 5}
        assert goals([SkillProgress(species=1, casts=30, tier=50)]) == {1: 20}
        # only kibo at hand
        assert [p.species for p in choose(record, [11, 12])] == [11]

    def test_record(self, tmp_path):
        file = ConfigFile('apc', 'kiboskill', folder=str(tmp_path))
        record = SkillRecord(file)
        record.set(SkillProgress(species=500357, casts=3, tier=10, exp=10, need=20, read=True))
        record.spend('2026-12-18', 100)
        record.spend('2026-12-18', 50)
        record.save()
        again = SkillRecord(file)
        assert again.get(500357).casts == 3 and again.get(500357).need == 20
        assert again.spent('2026-12-18') == 150 and again.spent('2026-12-19') == 0
        assert not again.get(500001).read


class TestNames:
    def test_species_by_name(self):
        table = species_by_name()
        assert table['雷灵苞'] == 500164
        # two cards of one name, the kibo list cannot tell which
        assert '苗鸡' not in table

    def test_resolve(self):
        table = species_by_name()
        assert resolve_species('伶牙狼', table) == 500092
        assert resolve_species('伶牙娘', table) == 500092
        assert resolve_species('家园中', table) is None
        assert resolve_species('', table) is None


class TestDetail:
    @image('kibo_skill/detail_0of3.webp')
    def test_zero(self, main: KiboSkill):
        assert main.appear(CODEX_DETAIL_CHECK)
        p = main.skill_detail_read(500262)
        assert (p.casts, p.tier, p.done, p.exp, p.need) == (0, 3, False, 0, 10)

    @image('kibo_skill/detail_2of3.webp')
    def test_two(self, main: KiboSkill):
        p = main.skill_detail_read(500164)
        assert (p.casts, p.tier, p.done) == (2, 3, False)

    @image('kibo_skill/detail_3of10_two_lines.webp')
    def test_two_lines(self, main: KiboSkill):
        assert skill_text_two_lines(main.device.image)
        p = main.skill_detail_read(500357)
        assert (p.casts, p.tier, p.done, p.exp, p.need) == (3, 10, False, 10, 20)

    @image('kibo_skill/detail_done_two_lines.webp')
    def test_done(self, main: KiboSkill):
        assert skill_task_checked(main.device.image)
        p = main.skill_detail_read(500816)
        assert p.done and (p.exp, p.need) == (10, 30)

    @image('kibo_skill/codex_cards.webp')
    def test_cards_not_detail(self, main: KiboSkill):
        assert not main.appear(CODEX_DETAIL_CHECK)


class TestStage:
    @image('kibo_skill/stage_kibo_ready.webp')
    def test_ready(self, main: KiboSkill):
        center, radius = KIBO_SKILL_RING
        assert ring_fill(main.device.image, center, radius) > 0.9
        # The protagonist (slot 3) on the field, 1 and 2 at the side
        assert main.team_side_slots() == [1, 2]

    @image('kibo_skill/stage_kibo_charging.webp')
    def test_charging(self, main: KiboSkill):
        center, radius = KIBO_SKILL_RING
        assert ring_fill(main.device.image, center, radius) < 0.5


class TestPreset:
    @image('kibo_skill/squad_list_bottom.webp')
    def test_rows_bottom(self, main: KiboSkill):
        rows = main.skill_preset_rows()
        assert sorted(rows) == [8, 9, 10] and rows[10] > rows[9] > rows[8]

    @image('kibo_skill/squad_list_top.webp')
    def test_rows_top(self, main: KiboSkill):
        # the level labels of the cards (Lv.70) are no rows
        assert sorted(main.skill_preset_rows()) == [1, 2, 3, 4]


class TestKiboList:
    @image('kibo_skill/kibo_list_slot1_empty.webp')
    def test_slot_empty(self, main: KiboSkill):
        # a second tap on the kibo of a slot took it off (live 12-19)
        assert main.appear(KIBO_PICK_CHECK)
        assert [main.skill_kibo_slot_empty(slot) for slot in (1, 2, 3)] == [True, True, False]

    @image('kibo_skill/kibo_list_house10.webp')
    def test_house_with_two_digits(self, main: KiboSkill):
        # the template of 奇波小屋 has no number, 奇波小屋10号 is the kibo list too
        assert main.appear(KIBO_PICK_CHECK)
        assert main.team_kibo_page() == 10
        assert [main.skill_kibo_slot_empty(slot) for slot in (1, 2, 3)] == [True, True, False]

    @image('kibo_skill/kibo_list_house10.webp')
    def test_scan_walks_the_houses(self, main: KiboSkill, monkeypatch):
        # 12-21 14:42: the scan called team_kibo_flip() without the house on show, TypeError after the first house
        # (hidden by the restore of the squad, which stood in 编队's question until GameStuckError)
        state = {'house': 1}
        flips = []

        def flip(arrow, current):
            flips.append(current)
            # three houses, the arrow of the last goes round to the first
            state['house'] = current + 1 if current < 3 else 1
            return state['house']

        monkeypatch.setattr(main, 'team_kibo_open', lambda slot: True)
        monkeypatch.setattr(main, 'team_kibo_goto', lambda page: True)
        monkeypatch.setattr(main, 'team_kibo_page', lambda: state['house'])
        monkeypatch.setattr(main, 'team_kibo_flip', flip)
        found = main.skill_kibo_scan()
        assert flips == [1, 2, 3]
        assert found and all(spot[0] == 1 for spot in found.values())

    @image('kibo_skill/kibo_list_house10.webp')
    def test_the_last_house_has_no_arrow(self, main: KiboSkill, monkeypatch):
        assert main.team_kibo_arrow(KIBO_NEXT) and main.team_kibo_arrow(KIBO_PREV)
        x1, y1, x2, y2 = KIBO_NEXT.area
        main.device.image = main.device.image.copy()
        main.device.image[y1:y2, x1:x2] = 166
        assert not main.team_kibo_arrow(KIBO_NEXT)
        monkeypatch.setattr(main, 'team_kibo_open', lambda slot: True)
        monkeypatch.setattr(main, 'team_kibo_goto', lambda page: True)
        monkeypatch.setattr(main, 'team_kibo_page', lambda: 80)
        monkeypatch.setattr(main, 'team_kibo_flip', lambda arrow, current: pytest.fail('tapped without an arrow'))
        assert main.skill_kibo_scan()


class TestLeave:
    @image('team/leave_preset_unset.webp')
    def test_leave_team_with_preset_unset(self, main: KiboSkill, monkeypatch):
        # 12-21 14:42 stuck frame: 编队 left from preset 10 asks 当前队伍预设尚未启用，您要直接退出吗？, nothing
        # answered it on the way to page_main. 确认 leaves, the active preset stays.
        clicks = []
        monkeypatch.setattr(main.device, 'click', lambda button: clicks.append(str(button)))
        assert main.ui_additional() is True
        assert clicks == ['POPUP_CONFIRM']

    @pytest.mark.usefixtures(jp.__name__)
    @image('team/jp_leave_preset_unset.webp')
    def test_leave_team_with_preset_unset_jp(self, main: KiboSkill, monkeypatch):
        # JP 12-21: 現在のチームプリセットはまだ出撃チームに設定されていません。… answered the same way
        clicks = []
        monkeypatch.setattr(main.device, 'click', lambda button: clicks.append(str(button)))
        assert main.ui_additional() is True
        assert clicks == ['POPUP_CONFIRM']


class TestRefused:
    @pytest.fixture
    def field(self, monkeypatch, tmp_path):
        """12-23 08:00:47: 编队 refused right after KiboCatch, 战斗中不可调整编队"""
        main = KiboSkill(Config('template', task='KiboSkill'), device=ScreenshotDevice(BLACK))
        main.steps, main.delays = [], []
        # Looks for a fight until it is over; None: it never is
        main.fight = 1
        record = SkillRecord(ConfigFile('apc', 'kiboskill', folder=str(tmp_path)))
        monkeypatch.setattr(SkillRecord, 'for_config', classmethod(lambda cls, name: record))
        monkeypatch.setattr(main, 'team_land', lambda: main.steps.append('land') or True)

        def leave(seconds=40, clear_frames=3, *, check_challenge=False, fight=False):
            assert fight
            main.steps.append('challenge' if check_challenge else 'leave')
            if check_challenge and main.fight:
                main.fight = 0
            return True

        def goto():
            main.steps.append('team')
            return main.fight == 0

        monkeypatch.setattr(main, 'field_leave_combat', leave)
        monkeypatch.setattr(main, 'team_goto', goto)
        monkeypatch.setattr(main, 'codex_claim', lambda: True)
        monkeypatch.setattr(main, 'skill_team_restore', lambda: True)
        monkeypatch.setattr(main.config, 'task_delay', lambda **kwargs: main.delays.append(kwargs))
        main.record = record
        return main

    def test_out_of_the_fight_first(self, field):
        field.fight = 0
        assert field.skill_team_goto()
        assert field.steps == ['land', 'leave', 'team']
        assert not field.skill_team_refused

    def test_enemies_behind_the_camera(self, field):
        assert field.skill_team_goto()
        assert field.steps == ['land', 'leave', 'team', 'land', 'challenge', 'team']
        assert not field.skill_team_refused

    def test_comes_back_three_times_a_day(self, field):
        field.fight = None
        for _ in range(4):
            field.run()
        assert field.delays == [{'minute': 30, 'server_update': True}] * 3 + [{'server_update': True}]
        # kept over a restart, new the next day
        assert SkillRecord(field.record.file).retries == 3
        assert field.record.retry('2099-01-01') and field.record.retries == 1

    def test_a_run_that_was_not_refused_waits_for_the_next_day(self, field, monkeypatch):
        monkeypatch.setattr(field, 'skill_batches', lambda *args: None)
        field.run()
        assert field.delays == [{'server_update': True}]


class TestStageBack:
    @pytest.fixture
    def stage(self, monkeypatch):
        """12-24 05:45: the stage left into the world, the catalog did not open again"""
        main = KiboSkill(Config('template', task='KiboSkill'), device=ScreenshotDevice(BLACK))
        main.steps, main.ready, main.selected = [], [], True
        # The page may come late: one look per screenshot
        monkeypatch.setattr(main, 'loop', lambda **kwargs: iter(range(3)))
        monkeypatch.setattr(main, 'is_combat_ready', lambda: main.ready.pop(0) if main.ready else False)
        monkeypatch.setattr(main, 'ui_ensure', lambda page: main.steps.append(page.name))
        monkeypatch.setattr(main, 'dungeon_stage_set', lambda stage: main.steps.append('stage') or main.selected)
        monkeypatch.setattr(main, 'dungeon_difficulty_set', lambda stage, name: main.steps.append(name) or 1)
        return main

    def test_casts_go_on_after_the_world(self, stage, monkeypatch):
        """The visit after the world casts too, a stage that cannot be selected ends the casts"""
        # the catalog of the start, of the second visit only once it is opened
        stage.ready = [True]
        monkeypatch.setattr(stage.device, 'screenshot', lambda: BLACK)
        monkeypatch.setattr(stage, 'combat_prepare', lambda: stage.steps.append('enter') or True)
        monkeypatch.setattr(stage, 'skill_on_field', lambda slot: True)
        monkeypatch.setattr(stage, 'skill_cast', lambda: True)
        monkeypatch.setattr(stage, 'skill_stage_leave', lambda: stage.steps.append('leave'))
        done = stage.skill_cast_run({500110: 1}, {500110: 2}, deadline=float('inf'))
        assert done == {500110: 2}
        entered = ['page_dungeon_daily', 'stage', 'I']
        assert stage.steps == [*entered, 'enter', 'leave', *entered, 'enter', 'leave']

    def test_stage_not_found_again(self, stage, monkeypatch):
        stage.selected = False
        monkeypatch.setattr(stage, 'combat_prepare', lambda: pytest.fail('no stage to enter'))
        assert stage.skill_cast_run({500110: 1}, {500110: 2}, deadline=float('inf')) == {}


class TestBatchTime:
    @pytest.fixture
    def batches(self, monkeypatch, tmp_path):
        main = KiboSkill(Config('template', task='KiboSkill'), device=ScreenshotDevice(BLACK))
        main.casts = 0
        main.now = 1000.
        monkeypatch.setattr('tasks.kibo_skill.skill.time.time', lambda: main.now)
        targets = [SkillProgress(species=500110, read=True)]
        monkeypatch.setattr('tasks.kibo_skill.skill.choose', lambda record, at_hand: targets)
        for name in ('skill_team_open', 'skill_team_members', 'team_confirm', 'team_squad_activate', 'skill_kibo_set',
                     'ui_goto_main'):
            monkeypatch.setattr(main, name, lambda *args: True)

        def scan():
            main.now += 90
            return {500110: (1, 0, 0)}

        def cast(slots, wanted, deadline):
            main.casts += 1
            main.now += 400
            return {500110: 3}

        monkeypatch.setattr(main, 'skill_kibo_scan', scan)
        monkeypatch.setattr(main, 'skill_cast_run', cast)
        main.record = SkillRecord(ConfigFile('apc', 'kiboskill', folder=str(tmp_path)))
        return main

    def test_no_batch_for_one_visit(self, batches):
        """250 s left after the first batch: the changes would take most of it"""
        batches.skill_batches(batches.record, 10, 1000. + 740, '2026-12-24')
        assert batches.casts == 1

    def test_next_batch(self, batches):
        batches.skill_batches(batches.record, 10, 1000. + 1100, '2026-12-24')
        assert batches.casts == 2

    def test_first_batch_after_the_scan(self, batches):
        """The scan is done, its batch is not given up for the time the scan took"""
        batches.skill_batches(batches.record, 10, 1000. + 310, '2026-12-24')
        assert batches.casts == 1
