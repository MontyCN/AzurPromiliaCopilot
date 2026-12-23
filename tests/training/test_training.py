import pytest
from alasio.testing.screenshot import image

from assets.training.asset import TRAINING_START, TRAINING_TAB_BATTLE, TRAINING_TAB_HERO
from module.base.button import ClickButton
from tasks.base.page import page_training
from tasks.training import training
from tasks.training.keywords import TrainingLesson
from tasks.training.training import Training


class TestTrainingPage:
    @image('training/battle_tab.webp')
    def test_battle_tab(self, main: Training):
        assert main.ui_page_appear(page_training)
        assert main.appear(TRAINING_TAB_BATTLE) and not main.appear(TRAINING_TAB_HERO)
        cards = main.training_cards(1)
        assert sorted(lesson.id for lesson in cards) == [201, 202, 203, 204, 205]
        # The card of 入场技/留场技 is the first, its art above its name
        x1, y1, x2, y2 = cards[TrainingLesson.find(201)].area
        assert x1 < 340 and y1 < 360
        assert not main.training_chest_ready()

    @image('training/hero_tab.webp')
    def test_hero_tab(self, main: Training):
        assert main.ui_page_appear(page_training)
        assert main.appear(TRAINING_TAB_HERO) and not main.appear(TRAINING_TAB_BATTLE)

    @image('training/lesson_start.webp')
    def test_lesson_start(self, main: Training):
        assert main.appear(TRAINING_START)
        assert main.is_combat_ready()


class TestLessons:
    def test_data(self):
        battle = sorted((x for x in TrainingLesson.instances.values() if x.group == 1), key=lambda x: x.sort)
        assert [x.cn for x in battle] == ['入场技/留场技', '元素克制', '印记超限', '闪避反制', '星结合击']
        assert TrainingLesson.find(201).team == (1107001, 1199003)


class TestTrainingCleared:
    @image('training/battle_cleared_chest.webp')
    def test_cleared_and_chest(self, main: Training):
        # Live 12-17: three lessons cleared (CLEAR ribbons), the chest glowing at 3/3
        cards = main.training_cards(1)
        assert {lesson.id: card.cleared for lesson, card in cards.items()} == {
            201: True, 202: True, 203: True, 204: False, 205: False}
        assert main.training_chest_ready()


class TestFails:
    def test_week(self):
        from tasks.training.training import dump_fails, fail_waits, parse_fails
        fails = parse_fails('204:2026-12-17;bad;205:')
        assert fails == {204: '2026-12-17', 205: ''}
        assert fail_waits(fails[204], '2026-12-20') and not fail_waits(fails[204], '2026-12-24')
        assert not fail_waits(fails[205], '2026-12-20')
        assert dump_fails({205: '2026-12-18', 204: '2026-12-17'}) == '204:2026-12-17;205:2026-12-18'


class TestHeroTab:
    @image('training/hero_cleared.webp')
    def test_cleared_cards(self, main: Training):
        # Live 12-18 after the third sweep: CLEAR under 米蒂 / 芃芃 / 寒悠悠, not under the three left
        cards = {lesson.cn: card.cleared for lesson, card in main.training_hero_cards().items()}
        assert cards == {'米蒂': True, '忒拉拉': False, '西芙莉雅': False, '莉莉': False, '芃芃': True, '寒悠悠': True}

    @image('training/hero_first_clear.webp')
    def test_first_clear(self, main: Training):
        cards = {lesson.cn: card.cleared for lesson, card in main.training_hero_cards().items()}
        assert cards['涂山小玉'] and not cards['卡塔露']
        assert main.training_chest_ready()

    def test_alike_names(self):
        from tasks.training.training import match_hero_name
        candidates = [x for x in TrainingLesson.instances.values() if x.group == 2]
        assert match_hero_name('源干代', candidates).cn == '源千代'
        assert match_hero_name('3709首', candidates) is None


class TestHeroClearColours:
    @image('training/hero_cleared_beige.webp')
    def test_beige_and_red(self, main: Training):
        cards = {lesson.cn: card.cleared for lesson, card in main.training_hero_cards().items()}
        assert cards == {
            '源千代': True, '诺诺': True, '卡塔露': True, '涂山小玉': True, '姬瑟贝露': True, '法兰塔': True,
        }

    @image('training/hero_cleared_yellow.webp')
    def test_yellow(self, main: Training):
        cards = {lesson.cn: card.cleared for lesson, card in main.training_hero_cards().items()}
        # 米砂 on a yellow card; 红宝石 not cleared; 枫糖 cut by the edge (read again after a drag)
        assert cards['米砂'] and cards['阿比'] and cards['佩佩'] and not cards['红宝石']


class HeroRow:
    """
    The row of 角色训练 as the production log of 12-23 read it, 07:49:35 to 07:50:20: 378 s and 71 reads of it with
    nothing to play
    """
    VIEWS = (
        ('源干代', '卡塔露', '姬瑟贝露', '诺诺', '涂山小玉', '法兰塔'),
        ('璐璐卡', '夏儿', '姬瑟贝露', '法兰塔', '末音', '阿比'),
        ('兰香子', '璐璐卡', '米砂', 'J7R', '红宝石', '阿比', '佩佩'),
        ('兰香子', '枫糖', '艾妮丝', 'JTOA', 'JT电BE', 'JYa', '红宝石', '佩佩', '星临者'),
        ('艾妮丝', '忒拉拉', '莉莉', 'J782', '了T电58', '3', '米蒂', '西芙莉雅', '星临者'),
        ('忒拉拉', '莉莉', '寒悠悠', 'JTO', 'JTA', '芃芃', '西芙莉雅', '米蒂'),
    )
    # Not finished on 12-18 and 12-19
    LEFT = ('红宝石', '艾妮丝', '西芙莉雅')

    def __init__(self, main, monkeypatch, left=LEFT):
        self.at, self.reads, self.left = 3, 0, left
        self.pages, self.played = [], []
        self.battle_reads = 0
        # Drags the game does not take, by their number
        self.drags, self.lost = 0, ()
        monkeypatch.setattr(main, 'training_hero_cards', self.cards)
        monkeypatch.setattr(main, 'training_cards', self.battle)
        monkeypatch.setattr(training.HERO_CARD_LIST, '_drag', self.drag)
        monkeypatch.setattr(main, 'loop', lambda skip_first=True, timeout=None: range(40))
        monkeypatch.setattr(main, 'training_tab_set', self.pages.append)
        monkeypatch.setattr(main, 'training_chest', lambda: 0)
        monkeypatch.setattr(main, 'ui_ensure', lambda page: None)
        monkeypatch.setattr(main, 'combat_leftover', lambda: False)
        monkeypatch.setattr(main, 'training_lesson', lambda lesson, card: self.played.append(lesson.cn) or True)
        monkeypatch.setattr(main.config, 'task_delay', lambda **kwargs: None)
        monkeypatch.setattr(main.device, 'screenshot', lambda: main.device.image)
        monkeypatch.setattr(main.device, 'click_record_clear', lambda: None, raising=False)
        monkeypatch.setattr(main.device, 'click_record_pop', lambda button: None, raising=False)

    def cards(self):
        self.reads += 1
        out = {}
        for i, text in enumerate(self.VIEWS[self.at]):
            lesson = training.match_hero_name(text, training.lessons_of(2))
            if lesson is not None:
                out[lesson] = ClickButton((700 + 60 * i, 430, 740 + 60 * i, 450), name=lesson.cn)
                out[lesson].cleared = lesson.cn not in self.left
        return out

    def battle(self, group):
        self.battle_reads += 1
        out = {lesson: ClickButton((300, 300, 360, 360), name=lesson.cn) for lesson in training.lessons_of(1)}
        for lesson, card in out.items():
            card.cleared = lesson.cn != '闪避反制'
        return out

    def drag(self, main, p1, p2, slow=False):
        at = self.at
        self.drags += 1
        if self.drags - 1 in self.lost:
            return None
        self.at = min(max(at + (1 if p1[0] > p2[0] else -1), 0), len(self.VIEWS) - 1)
        return 0 if self.at != at else None


def lesson_id(cn):
    return next(x.id for x in TrainingLesson.instances.values() if x.cn == cn)


@pytest.fixture
def today(monkeypatch):
    day = ['2026-12-23']
    monkeypatch.setattr(training, 'server_day', lambda: day[0])
    return day


@pytest.fixture
def waiting():
    """Training.Fails of the production log"""
    return ';'.join(f'{lesson_id(cn)}:{day}' for cn, day in (
        ('闪避反制', '2026-12-18'), ('红宝石', '2026-12-18'), ('艾妮丝', '2026-12-19'), ('西芙莉雅', '2026-12-18')))


class TestNothingOpen:
    @image('training/hero_tab.webp')
    def test_one_read_then_no_page(self, main: Training, monkeypatch, today, waiting):
        row = HeroRow(main, monkeypatch)
        main.config.Training.Fails, main.config.Training.Done = waiting, ''
        main.run()
        # to the end of the row and back, every place once
        assert row.reads <= 12 and row.battle_reads == 1 and row.played == []
        assert row.pages == [1, 2]
        day, done = training.parse_done(main.config.Training.Done, today[0])
        assert day == '2026-12-23' and len(done) == 4 + 20
        assert main.config.Training.Fails == waiting
        # the next day nothing is opened at all
        today[0] = '2026-12-24'
        row.reads, row.pages = 0, []
        main.run()
        assert row.reads == 0 and row.pages == []

    @image('training/hero_tab.webp')
    def test_a_lesson_whose_week_is_over_is_played(self, main: Training, monkeypatch, today, waiting):
        row = HeroRow(main, monkeypatch)
        main.config.Training.Fails, main.config.Training.Done = waiting, ''
        main.run()
        today[0] = '2026-12-25'
        row.pages = []
        main.run()
        assert row.played == ['闪避反制', '红宝石', '西芙莉雅']
        # finished by the player meanwhile: its ribbon ends the wait
        row.left, row.played = (), []
        main.run()
        assert '红宝石' not in row.played and str(lesson_id('红宝石')) not in main.config.Training.Fails

    @image('training/hero_tab.webp')
    def test_new_lesson_and_new_client(self, main: Training, monkeypatch, today, waiting):
        row = HeroRow(main, monkeypatch, left=(*HeroRow.LEFT, '寒悠悠'))
        everything = {x.id for group in (1, 2) for x in training.lessons_of(group)}
        main.config.Training.Fails = waiting
        # a character that is not in the record is looked for, and only until it is found
        main.config.Training.Done = training.dump_done('2026-12-20', everything - {lesson_id('寒悠悠')})
        main.run()
        assert row.played == ['寒悠悠'] and row.pages[0] == 2 and row.battle_reads == 0
        # the look is a week old, or the record was dropped after a maintenance: the page is read again
        for done, day in ((training.dump_done('2026-12-16', everything), '2026-12-23'), ('', '2026-12-23')):
            main.config.Training.Done = done
            row.battle_reads = 0
            main.run()
            assert row.battle_reads and main.config.Training.Done.startswith(day)

    @image('training/hero_tab.webp')
    def test_character_without_a_card(self, main: Training, monkeypatch, today, waiting):
        # A character the server does not have yet: read the whole row once, not every day
        row = HeroRow(main, monkeypatch)
        monkeypatch.setattr(HeroRow, 'VIEWS', tuple(tuple(x for x in v if x != '莉莉') for v in HeroRow.VIEWS))
        main.config.Training.Fails, main.config.Training.Done = waiting, ''
        main.run()
        assert lesson_id('莉莉') in training.parse_done(main.config.Training.Done, today[0])[1]
        row.reads = 0
        main.run()
        assert row.reads == 0

    @image('training/hero_tab.webp')
    def test_a_lost_drag_is_no_end_of_the_row(self, main: Training, monkeypatch):
        wanted = [TrainingLesson.find(lesson_id(cn)) for cn in ('源千代', '寒悠悠')]
        for start in range(len(HeroRow.VIEWS)):
            for lost in range(8):
                row = HeroRow(main, monkeypatch)
                row.at, row.lost = start, (lost,)
                seen, _ = main.training_hero_scan(wanted)
                assert all(lesson in seen for lesson in wanted), (start, lost)

    def test_done(self):
        assert training.parse_done('2026-12-20:201;x;203', '2026-12-23') == ('2026-12-20', {201, 203})
        assert training.parse_done('2026-12-16:201', '2026-12-23') == ('2026-12-23', set())
        assert training.parse_done('', '2026-12-23') == ('2026-12-23', set())
        # one 星临者 for the two avatars
        assert [x.cn for x in training.lessons_of(2)].count('星临者') == 1
