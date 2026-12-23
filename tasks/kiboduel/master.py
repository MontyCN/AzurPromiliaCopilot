"""
强者对决: the side quests that open a region level (DuelArea.quest): talk to a master, win a duel against him, talk to
him again. All of it happens at one place with rows of the quest's own, so the row the master shows tells the step.

The quest log tells if the quest is there at all. The visit tracks it and puts the player's quest back
(tasks/story/side_journal.py): 忒拉拉 was not at her place while it was not tracked (12-23), and by the data tracking is
what places her. Her step has the action (1400) that all steps with characters of their own have, the entry of
群星的试炼·二 among them that showed only while tracked, and none of the time of day.
Nothing is spent or claimed. The dialogues a row of the quest opens (Master.first, Master.last) are skipped with their
answers, which are two ways to say a line (story_text) and are recorded nowhere. In any other dialogue a choice that is
open ends the visit, as a page that is not known does.

    master = master_of(gate)            # Master or None: a quest of another shape is the player's (弗利斯 Ⅸ)
    self.duel_master(master, record)    # KiboDuel
"""
import re
from dataclasses import dataclass
from typing import Tuple

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD, GUIDE_CARD_CHECK
from assets.kiboduel.asset import DUEL_EDIT, DUEL_EXIT, DUEL_LEVEL_UP, DUEL_VICTORY_EXIT
from assets.story.asset import STORY_AUTO, STORY_HIDE, STORY_OPTION, STORY_SKIP, STORY_SKIP_QUESTION
from module.base.button import ClickButton
from module.base.words import variants
from module.ocr.keyword import normalize
from module.ocr.ocr import Digit, Ocr
from tasks.kiboduel.duel import ROW_OPEN, KiboDuelUI
from tasks.kiboduel.plan import gate_final
from tasks.map.interact import INTERACT_AREA
from tasks.map.world.world import World
from tasks.story.side_journal import SideJournal

OCR_MASTER_ROWS = Ocr(INTERACT_AREA, name='OCR_MASTER_ROWS')
# The row of a duel by the name of its duelist (world_interact 34). 忒拉拉 showed it instead of the text of the step,
# 与忒拉拉进行奇波对决 (live 12-23)
MASTER_NAME_ROW = ('奇波对决·{}', 'キボファイト・{}')
# 推荐等级 on the prep page
OCR_MASTER_LEVEL = Digit((722, 630, 772, 654), name='OCR_MASTER_LEVEL')
# Condition of an objective that a won duel meets: '50002|<kibo_duel id>'
DUEL_CONDITION = '50002|'
# Seconds on the world HUD without a row of the quest until the master has nothing (more) to say, and after a won duel,
# when a talk has to follow
MASTER_SETTLE = 5
MASTER_AFTER_DUEL = 20
# Seconds of a page nothing here knows until the visit ends, mean brightness below which it is a loading screen
MASTER_UNKNOWN = 30
MASTER_DARK = 12
# Seconds between two taps on a line that has no SKIP
MASTER_LINE = 3
# Where a line is tapped, below the answers of a dialogue (StoryQuest does the same)
MASTER_LINE_AREA = ClickButton((440, 560, 840, 640), name='MASTER_LINE')
# Seconds SKIP is given to go past the open answers of a dialogue of the quest
MASTER_ANSWER = 12
# Seconds a talk may take
MASTER_TALK_TIMEOUT = 90
# Rows played at most in one visit: a talk, the duel, a talk, and one of them again. Taps on one until it is given up
MASTER_ROWS = 4
MASTER_TAPS = 4


@dataclass(frozen=True)
class Master:
    """A side quest of the shape talk, duel, talk with one NPC"""
    quest: int
    cn: str
    # kibo_duel id of the duel
    stage: int
    plane: int
    position: Tuple[float, float]
    height: float
    # Texts of the rows that talk, and of the row that opens the duel
    talk: Tuple[str, ...]
    duel: Tuple[str, ...]
    # The row of the duel by his name, and recommended levels of his other duels with the same row (村长: two
    # commissions and one of another side quest)
    named: Tuple[str, ...] = ()
    levels: Tuple[int, ...] = ()
    # Names of the quest in the log without its number (one of a region is open at a time), and of the quests of others
    # that have a row of the same text (忒拉拉 has 了解奇波对决 in 奇波对决地区等级, too)
    names: Tuple[str, ...] = ()
    others: Tuple[str, ...] = ()
    # Story ids of the talk before the duel and of the one after it
    first: Tuple[int, ...] = ()
    last: Tuple[int, ...] = ()
    # No duelists at the level it opens (Ⅹ): the duel map stays where it is, only the quest log tells if it is done
    final: bool = False

    def __str__(self):
        return f'Master({self.cn}, duel {self.stage})'


def row_texts(target):
    """
    Args:
        target (QuestTarget):

    Returns:
        tuple[str, ...]: Texts the row of a target may have, the JP one is a word of the game or the target's own line
    """
    texts = variants(target.button)
    if target.jp and normalize(target.button) == normalize(target.cn):
        texts += (target.jp,)
    return texts


def quest_names(quest):
    """
    Returns:
        tuple[str, ...]: 新芽山谷强者对决, 芽吹の谷の強者対決
    """
    return tuple(re.split('[·・]', name)[0] for name in (quest.cn, quest.jp) if name)


def step_stories(quest):
    """
    Args:
        quest (Quest):

    Returns:
        list[tuple[int, ...]]: Story ids that end each step, in the order of the steps. The order and not the node a
            step names: the last one of 弗利斯强者对决·三 names node 4, its dialogue is at node 3
    """
    nodes = {node.id: node for node in quest.graph.nodes}
    node = next(node for node in quest.graph.nodes if node.type == 'start')
    out = []
    while node.next and len(out) < len(nodes):
        node = nodes[node.next[0]]
        if node.type == 'step':
            out.append(tuple(action.story for action in node.after if action.story))
    return out


def master_of(gate):
    """
    Args:
        gate (DuelArea): A region level whose next level waits for its quest

    Returns:
        Master | None: None if the quest is not a talk, one duel and a talk at one place outdoors
    """
    from tasks.map.route.walk import load_walk
    from tasks.kiboduel.keywords import DuelArea, DuelQuestStage, DuelStage
    from tasks.story.keywords import Quest, QuestTarget
    from tasks.story.objective import form_name, step_objectives
    quest = Quest.find(gate.quest)
    talk, duel, stages, places = [], [], set(), set()
    first, last = (), ()
    stories = step_stories(quest)
    if len(stories) != len(quest.target_keywords):
        return None
    for target, story in zip(quest.target_keywords, stories):
        for objective in step_objectives(quest, target.step_keyword, target)[:1]:
            places.add((objective.plane, tuple(objective.position)))
            if objective.condition.startswith(DUEL_CONDITION):
                stages.add(int(objective.condition.removeprefix(DUEL_CONDITION)))
                duel += row_texts(target)
            elif form_name(objective.form) == 'talk':
                talk += row_texts(target)
                if stages:
                    last += story
                else:
                    first += story
            else:
                return None
    if len(stages) != 1 or len(places) != 1:
        return None
    (plane, (x, y, z)), = places
    if load_walk(plane) is None:
        return None
    gates = {area.quest for area in DuelArea.instances.values()}
    others = {t.quest for t in QuestTarget.instances.values()
              if t.quest not in gates and any(normalize(t.button) == normalize(text) for text in talk + duel)}
    stage = DuelQuestStage.find(stages.pop())
    return Master(quest=quest.id, cn=quest.cn, stage=stage.id, plane=plane, position=(x, z), height=y,
                  talk=tuple(dict.fromkeys(talk)), duel=tuple(dict.fromkeys(duel)), names=quest_names(quest),
                  others=tuple(name for other in sorted(others) for name in quest_names(Quest.find(other))),
                  named=tuple(row.format(name) for row, name in zip(MASTER_NAME_ROW, (stage.cn, stage.jp)) if name),
                  levels=tuple(s.recommend_level for cls in (DuelStage, DuelQuestStage) for s in cls.instances.values()
                               if s.cn == stage.cn and s is not stage),
                  first=first, last=last,
                  final=gate_final(gate))


def master_row(rows, master, won=False):
    """
    Args:
        rows (list[tuple[str, tuple]]): (text, box) of the rows on the HUD
        master (Master):
        won (bool): If the duel is won: the row by his name may stay, the talk comes

    Returns:
        tuple[str, tuple] | None: ('talk' or 'duel', box) of the row of his quest, None for any other row he has
    """
    for kind, texts in (('duel', master.duel), ('talk', master.talk)):
        for text, box in rows:
            if any(normalize(t) in normalize(text) for t in texts):
                return kind, box
    # After the texts of the quest, which tell the step
    for text, box in () if won else rows:
        if any(normalize(text).endswith(normalize(t)) for t in master.named):
            return 'duel', box
    return None


class DuelMaster(SideJournal, KiboDuelUI, World):
    # Why a visit ended on a page that is left alone: 'choice' (an answer of the player's) or 'unknown'
    master_left = ''
    # If the duel of the visit is won
    master_won = False
    # If a dialogue was skipped since master_skip_take()
    master_skipped = False
    # Runs while answers of a dialogue of the quest are open
    master_answer = Timer(MASTER_ANSWER, count=4)
    # From a line without SKIP to the tap on it
    master_line = Timer(MASTER_LINE, count=2)

    def master_skip_take(self):
        """
        Returns:
            bool: If a dialogue was skipped since the last call
        """
        skipped, self.master_skipped = self.master_skipped, False
        return skipped

    @staticmethod
    def master_skip_log(master, *talks):
        """
        One line for a dialogue that was skipped.

        Args:
            master (Master):
            *talks (tuple[int, ...]): Story ids of the talk it was, of each one it may have been, none if it is not of
                the quest
        """
        ids = ' or '.join(', '.join(str(story) for story in talk) for talk in talks)
        logger.info(f'{master.cn}: skipped dialogue {ids or "that is not of the quest"}')

    def master_row_read(self, master):
        """
        Returns:
            tuple[str, ClickButton] | None: 'talk' or 'duel', and the row of the quest in range

        Pages:
            in: page_main
        """
        rows = [(r.ocr_text, r.box) for r in OCR_MASTER_ROWS.detect_and_ocr(self.device.image)]
        found = master_row(rows, master, won=self.master_won)
        if found is None:
            return None
        kind, box = found
        return kind, ClickButton(box, name=f'DUEL_MASTER_{kind.upper()}')

    def master_other_stage(self, master):
        """
        Returns:
            bool: If the duel that opened is another one of his, by its recommended level

        Pages:
            in: page_duel_prep
        """
        return bool(master.levels) and OCR_MASTER_LEVEL.ocr_single_line(self.device.image) in master.levels

    def master_page(self, unknown, own=False):
        """
        A look at a page other than the world HUD during a visit: dialogues are skipped, what a quest gives and guide
        cards are closed, the result page of a duel is left. No question is confirmed.

        Args:
            unknown (Timer): Runs while the page is not known
            own (bool): If a dialogue is one of the quest's, its answers are skipped, too

        Returns:
            bool: False if the visit ends here (`master_left`), the page is not to be touched
        """
        dialogue = self.appear(STORY_SKIP) or self.appear(STORY_AUTO) or self.appear(STORY_HIDE)
        if dialogue and self.match_multi(STORY_OPTION, search=None):
            # Before SKIP, which would go past it
            self.master_answer.start()
            if not own or self.master_answer.reached():
                logger.warning('The dialogue asks for an answer of the player')
                self.master_left = 'choice'
                return False
        else:
            self.master_answer.clear()
        if self.handle_story_skip():
            self.master_skipped = True
            unknown.clear()
            return True
        if dialogue and not self.appear(STORY_SKIP) and not self.appear(STORY_SKIP_QUESTION):
            # A line of a dialogue without SKIP, or its buttons come in: a tap goes on, not on an open answer
            self.master_line.start()
            if self.master_line.reached() and not self.master_answer.started():
                self.device.click_record_remove(MASTER_LINE_AREA)
                self.device.click(MASTER_LINE_AREA)
                self.master_line.reset()
            return self.master_known(unknown)
        self.master_line.clear()
        if self.handle_reward() or self.handle_guide_card() or self.handle_duel_level_up() \
                or self.appear(DUEL_LEVEL_UP) \
                or self.appear_then_click(DUEL_VICTORY_EXIT, interval=3) \
                or self.appear_then_click(DUEL_EXIT, interval=3) \
                or self.appear(STORY_SKIP_QUESTION) or self.appear(GET_REWARD) \
                or self.appear(GUIDE_CARD_CHECK) or self.device.image.mean() < MASTER_DARK:
            unknown.clear()
            return True
        return self.master_known(unknown)

    def master_known(self, unknown):
        """
        A look at a page that nothing goes on with.

        Returns:
            bool: False if it stands too long, the visit ends
        """
        unknown.start()
        if unknown.reached():
            logger.warning('A page that is not known, the visit ends')
            self.master_left = 'unknown'
            return False
        return True

    def master_row_wait(self, master, seconds=MASTER_SETTLE, own=False):
        """
        Args:
            master (Master):
            seconds (int): Seconds on the world HUD to wait for a row, the pages before it are played
            own (bool): If a dialogue that comes up is still one of the quest's

        Returns:
            str: 'talk' or 'duel', the row of the quest he shows, '' if none or the visit ends (`master_left`)

        Pages:
            in: page_main next to the master, a dialogue, or the result page of a duel
            out: page_main
        """
        self.master_left = ''
        self.master_answer = Timer(MASTER_ANSWER, count=4)
        self.master_line = Timer(MASTER_LINE, count=2)
        settle = Timer(seconds, count=2)
        unknown = Timer(MASTER_UNKNOWN, count=5)
        for _ in self.loop(timeout=MASTER_TALK_TIMEOUT):
            if not self.is_in_main():
                settle.clear()
                if not self.master_page(unknown, own):
                    return ''
                continue
            unknown.clear()
            row = self.master_row_read(master)
            if row is not None:
                return row[0]
            settle.start()
            if settle.reached():
                return ''
        # Pages that came and went for all that time
        self.master_left = 'unknown'
        return ''

    def master_tap(self, master, kind):
        """
        Tap the row of the quest and play the dialogue that follows.

        Args:
            master (Master):
            kind (str): 'talk' or 'duel'

        Returns:
            str: 'prep' if the prep page of a duel opened, 'talk' if a dialogue was played and the world HUD is back,
                '' if not or the visit ends (`master_left`)

        Pages:
            in: page_main, next to the master
            out: page_duel_prep or page_main
        """
        self.master_left = ''
        self.master_answer = Timer(MASTER_ANSWER, count=4)
        self.master_line = Timer(MASTER_LINE, count=2)
        taps = 0
        talked = False
        settle = Timer(MASTER_SETTLE, count=3)
        unknown = Timer(MASTER_UNKNOWN, count=5)
        for _ in self.loop(timeout=MASTER_TALK_TIMEOUT):
            if self.appear(DUEL_EDIT):
                return 'prep'
            if not self.is_in_main():
                settle.clear()
                talked = talked or taps > 0
                # What opens after the tap is the dialogue of the row, the one of the duel has none
                if not self.master_page(unknown, own=taps > 0 and kind == 'talk'):
                    return ''
                continue
            unknown.clear()
            row = self.master_row_read(master)
            if talked and (row is None or row[0] != kind):
                # A next step shows, or none
                return 'talk'
            if row is not None and row[0] == kind:
                settle.clear()
                if self.click_interval(row[1], interval=3):
                    taps += 1
                    # The row goes with the tap, the page may take its time
                    settle = Timer(ROW_OPEN, count=3)
                    if taps > MASTER_TAPS:
                        break
                continue
            settle.start()
            if settle.reached():
                break
        if not self.is_in_main():
            self.master_left = 'unknown'
        logger.warning(f'{master.cn}: the {kind} did not go on')
        return ''
