"""
One training sim of an event, from assets/event/sim/<event id>.json (dev_tools/event_sim_extract.py).
"""
import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from alasio.ext.cache import cached_property

from module.base.words import new_kanji
from module.ocr.keyword import normalize

FOLDER = Path(__file__).parents[3] / 'assets/event/sim'

# Kinds of an effect (GROWUP_EVENT_TYPE of the client)
STAMINA_ADD, STAMINA_CUT = 1, 2
ATTR_ADD, ATTR_CUT = 3, 4
MOOD_ADD, MOOD_CUT = 5, 6
STATUS = 10
BOND = 13
HERO = 14
TRAIN_GAIN = 15
DICE_ADD, DICE_CUT = 16, 17
FAIL_RATE = 23
TRAIN_STAMINA = 24
BOND_GAIN = 25
OUTING_GAIN = 26
REST_GAIN = 27
TRIAL_GAIN = 28
EVENT = 29
AFTER_DAYS, AFTER_TRAINS = 30, 31
MONEY_ADD, MONEY_CUT = 32, 33
DEBT_PHASE, DEBT_DAYS = 34, 35
SHOP_PRICE, TRAIN_PRICE = 36, 37
MONEY_GAIN = 38
GOODS = 39
WANTED = 41
# A mark for a check passed in a hunt: counter, 1, how many
MARK = 43
TRAIN_EXP = 49
ONE_OF = 50


def _numbered(table):
    return {int(k): v for k, v in table.items()}


# Similarity of the text of a guide to its step
GUIDE_LIKE = 0.75
# Of one that buys, all of its text counts, and nothing may stand before or after it
GUIDE_BUYS_LIKE = 0.9
# 点击修行按钮, 修行ボタンを押してください: what every step says
GUIDE_FRAME = re.compile(r'^点击|(を押して(ください|みて|みよう)?|ボタン|按钮)')


def guide_core(text):
    """
    Returns:
        str: What a step is about, 修行
    """
    return GUIDE_FRAME.sub('', normalize(new_kanji(text)))


class SimData:
    """
    The rules of one sim. Rows stay plain dicts, their fields are described in the generator.
    """
    _cache = {}

    def __init__(self, ident):
        with open(FOLDER / f'{ident}.json', encoding='utf-8') as f:
            data = json.load(f)
        self.id = data['id']
        self.name = data['name']
        self.days = data['days']
        self.actions = data['actions']
        self.outings = data['outings']
        self.stamina, self.stamina_max = data['stamina']
        self.mood = data['mood']
        self.fail_factor, self.great_factor = data['modifiers']
        self.dice = data['dice']
        self.map = data['map']
        self.endless = data['endless']
        self.growth = data['growth']
        self.attrs = [a['id'] for a in data['attrs']]
        self.attr_names = {a['id']: a for a in data['attrs']}
        self.rates = data['rates']
        self.ranks = data['ranks']
        self.moods = data['moods']
        self.trains = _numbered(data['trains'])
        self.rests = data['rests']
        self.triggers = data['triggers']
        self.starts = data['starts']
        self.ends = _numbered(data['ends'])
        self.trials = _numbered(data['trials'])
        self.assists = _numbered(data['assists'])
        self.status = _numbered(data['status'])
        self.events = _numbered(data['events'])
        self.options = _numbered(data['options'])
        self.labels = data['labels']
        self.kinds = _numbered(data['kinds'])
        self.goods = _numbered(data['goods'])
        self.slots = data['slots']
        self.missions = data['missions']
        self.guides = _numbered(data['guides'])
        self.effects = _numbered(data['effects'])

    @classmethod
    def all_ids(cls):
        return sorted(int(p.stem) for p in FOLDER.glob('*.json') if p.stem.isdigit())

    @classmethod
    def load(cls, ident):
        if ident not in cls._cache:
            cls._cache[ident] = cls(ident)
        return cls._cache[ident]

    @cached_property
    def has_money(self):
        """If a training costs money"""
        return any(level['money'] for levels in self.trains.values() for level in levels)

    """
    Grades
    """

    def rate(self, value):
        """
        Returns:
            int: Grade of an attribute, 1 for D
        """
        return sum(value >= row[0] for row in self.rates)

    def rank(self, attrs):
        """
        Args:
            attrs (dict[int, int]):

        Returns:
            int: 境界 of the sum of the attributes, 1 is the lowest
        """
        return sum(sum(attrs.values()) >= row[0] for row in self.ranks)

    def goal(self, end):
        """
        Returns:
            tuple[int, int] | None: Attribute and the value an ending asks for
        """
        needs = self.ends[end]['needs']
        if 'attr' not in needs:
            return None
        return needs['attr'], self.rates[needs['grade'] - 1][0]

    def marks(self, marks, effects):
        """
        A check passed in a hunt leaves a mark, and its last options ask for a number of them.

        Args:
            marks (tuple[tuple[int, int], ...]): Counter -> how many so far in the event
            effects (list[int]):

        Returns:
            tuple[tuple[int, int], ...]:
        """
        found = dict(marks)
        for kind, parts in (self.effects[i] for i in effects if i in self.effects):
            if kind == MARK:
                found[parts[0][0]] = found.get(parts[0][0], 0) + parts[0][-1]
        return tuple(sorted(found.items()))

    def condition(self, option):
        return [int(v) for v in self.options[option]['cond'].split('#') if v]

    def conditions(self, event):
        """
        Returns:
            list[list[int]]: Conditions of the options of an event
        """
        return [cond for i in self.event_options(event) if (cond := self.condition(i))] if event in self.events else []

    def is_open(self, option, marks):
        """
        Args:
            option (int):
            marks (tuple): From marks()

        Returns:
            bool: If an option can be chosen, 80027#60002#20#2#3 for two to three marks of counter 20
        """
        cond = self.condition(option)
        return not cond or cond[3] <= dict(marks).get(cond[2], 0) <= cond[4]

    def price(self, ident):
        """
        Returns:
            int: Of an article, its instalment after the next trial counted in. Seen on day 4: 内金 400, 残金 600 ×1期
                for a debt of [600, 2] in the table
        """
        goods = self.goods[ident]
        return goods['cost'] + sum(part[0] for part in goods['debt'] if part)

    """
    Texts on the screen
    """

    @staticmethod
    def match(text, rows, field='name', threshold=0.6):
        """
        Args:
            text (str): Text read off the screen
            rows (dict[int, dict]): Rows with a name in both languages

        Returns:
            int | None: Key of the row the text is, None if none is like it
        """
        text = normalize(new_kanji(text))
        if not text:
            return None
        best, score = None, threshold
        for key, row in rows.items():
            for lang in ('cn', 'jp'):
                name = normalize(new_kanji(row[field][lang]))
                if not name:
                    continue
                if name == text:
                    return key
                ratio = SequenceMatcher(None, name, text, autojunk=False).ratio()
                if ratio > score:
                    best, score = key, ratio
        return best

    def match_guide(self, text):
        """
        The sentence round it is most of a short step (点击确认, 確定を押してください), so the rest of it has to be the
        same as well.

        Args:
            text (str): Of a forced guide

        Returns:
            int | None: Id of the step
        """
        if self.match(text, self.guides, threshold=GUIDE_LIKE) is None:
            return None
        cores = {ident: {'name': {lang: guide_core(name) for lang, name in row['name'].items()}}
                 for ident, row in self.guides.items()}
        return self.match(guide_core(text), cores, threshold=GUIDE_LIKE)

    def is_guide(self, text, ident):
        """
        Args:
            text (str): Of a forced guide
            ident (int): A step

        Returns:
            bool: If it is the whole text of this step, but for a letter of a long one that was misread
        """
        text = normalize(new_kanji(text))
        names = (normalize(new_kanji(name)) for name in self.guides[ident]['name'].values())
        return any(name and abs(len(name) - len(text)) <= 1
                   and SequenceMatcher(None, name, text, autojunk=False).ratio() >= GUIDE_BUYS_LIKE for name in names)

    def event_options(self, event):
        """
        Args:
            event (int | None):

        Returns:
            dict[int, dict]: Options of an event, of all of them if it is not known
        """
        if event not in self.events:
            return self.options
        return {i: self.options[i] for picks in self.events[event]['choices'].values() for i in picks}

    @staticmethod
    def match_option(text, rows, threshold=0.6):
        """
        An option on the screen is its name, a check 【name dice】 and its description.

        Returns:
            int | None:
        """
        text = normalize(new_kanji(text))
        best, score = None, threshold
        for key, row in rows.items():
            for lang in ('cn', 'jp'):
                name = normalize(new_kanji(row['name'][lang] + row['desc'][lang]))
                ratio = SequenceMatcher(None, name, text, autojunk=False).ratio() if name else 0
                if ratio > score:
                    best, score = key, ratio
        return best

    @staticmethod
    def match_label(text, labels):
        """
        Args:
            text (str): Normalised text of the outing map
            labels (Iterable[str]): Normalised labels

        Returns:
            bool: If it is a label of an event, one character may be wrong or missing
        """
        if text in labels:
            return True
        return len(text) > 2 and any(
            abs(len(label) - len(text)) <= 1 and SequenceMatcher(None, label, text, autojunk=False).ratio() > 0.72
            for label in labels)
