"""
The side quests (长路余音) of the quest log: whether a quest is in it, and which one is tracked.

The log opens at the top of the list with the tracked quest first and selected (live 12-23): a pin at the left of its
row, and a yellow pin over the tab. With none tracked the first row has a diamond, and its panel the button 追踪目标.
One side quest is tracked at a time, tracking another one takes its place.

A task that tracks a quest (a visit to a duel master, SideQuest, WorldTrial) notes the player's before and puts it back:

    with self.track_hold():
        self.track_player(names)        # once a quest of the task is about to be tracked
        ...

The note is one for all tasks (TrackedNote). It is never written over, and stays until the quest is tracked again, the
player has chosen another one, or two runs did not find it in the quest log. After an error the scheduler acts on
(SCHEDULER_ERRORS) the page is left alone, the next run puts the quest back.
"""
import difflib
from contextlib import contextmanager
from functools import lru_cache
from types import SimpleNamespace

import cv2

from alasio.base.image.imfile import crop
from alasio.logger import logger

from assets.story.quest.asset import QUEST_TAB_SIDE_TRACKED, QUEST_TRACK_TARGET, QUEST_TRACKED_ROW
from module.base.button import ClickButton
from module.base.words import has_any_word
from module.config.config_file import ConfigFile
from module.exception import SCHEDULER_ERRORS
from module.ocr.keyword import normalize
from module.ocr.ocr import Ocr
from module.ui.draggable_list import DragList
from tasks.base.page import page_quest
from tasks.base.ui import UI
from tasks.story.journal import JOURNAL_EMPTY, OCR_JOURNAL_EMPTY, QUEST_TAB

# The list of side quests in the quest log, and the screens of it read at most
JOURNAL_AREA = (85, 84, 380, 572)
# Two of its 8 rows at least are on the views before and after a drag
JOURNAL_LIST = DragList('JOURNAL_LIST', area=JOURNAL_AREA, drag_vector=(0.55, 0.65))
OCR_JOURNAL_LIST = Ocr(JOURNAL_AREA, name='OCR_JOURNAL_LIST')
# Mean difference of two looks at a list that stands still: 0.1 at most live (12-23), 8 after one pixel
JOURNAL_STILL = 1.
JOURNAL_SCREENS = 20
# px from row to row, read 58 to 66 live (12-23). The map stands 20 under the name
JOURNAL_ROW = 61
# The other way, from an end of the list. The game takes 35 to 160 px less than the finger goes (live 12-23), 130 px of
# it moved the list by 17
JOURNAL_BACK = DragList('JOURNAL_BACK', area=JOURNAL_AREA, drag_vector=(0.4, 0.45))
# px between two readings of a row that stands still
JOURNAL_SAME = 12
# Ratio from which a line of the list is the name of a quest: a character misread is no other quest
JOURNAL_SIMILAR = 0.8
# The pin of the first row of the list is above this y
JOURNAL_TOP = 130
# Name and map of the quest selected, on the bar of its panel
OCR_JOURNAL_PANEL = Ocr((470, 110, 1210, 138), name='OCR_JOURNAL_PANEL')
# 取消追踪 of the tracked quest, where another one has 追踪目标
TRACK_CANCEL = ClickButton((984, 500, 1174, 533), name='TRACK_CANCEL')
# From the pin of the tracked quest to the line of its name: x of the line, y from the top of the pin
TRACKED_NAME = (84, 385, -9, 13)
# config/<config name>.tracked.json, see TrackedNote
TRACKED_FILE = 'tracked'
# Runs in a row that read the quest log without the noted quest before the note is dropped: a row may be misread
TRACKED_MISSED = 2


def quests_listed(texts, quests):
    """
    Args:
        texts (list[str]): Lines of the quest log
        quests (tuple[str, ...]): quest_names()

    Returns:
        bool: If one of them is one of the quests
    """
    return any(name_in(normalize(name), normalize(text)) for text in texts for name in quests)


def name_in(name, text):
    """
    Returns:
        bool: If the name is in the text, a character of it may be misread
    """
    if name in text:
        return True
    parts = [text[i:i + len(name)] for i in range(max(len(text) - len(name), 0) + 1)]
    return any(difflib.SequenceMatcher(None, name, part, autojunk=False).ratio() >= JOURNAL_SIMILAR for part in parts)


def edits(name, text, tail=False):
    """
    Args:
        name (str):
        text (str):
        tail (bool): If more text may follow the name

    Returns:
        int: Characters misread, missed or too many from the name to the text
    """
    row = list(range(len(text) + 1))
    for i, a in enumerate(name, 1):
        last, row = row, [i]
        for j, b in enumerate(text, 1):
            row.append(min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (a != b)))
    return min(row) if tail else row[-1]


@lru_cache(maxsize=1)
def quest_table():
    """
    Returns:
        dict[str, frozenset[int]]: Normalised name in each language -> ids of the quests of that name
    """
    from tasks.story.keywords import Quest
    table = {}
    for quest in Quest.instances.values():
        for name in quest.keywords():
            table.setdefault(name, set()).add(quest.id)
    return {name: frozenset(ids) for name, ids in table.items()}


@lru_cache(maxsize=512)
def quests_of(text, tail=False):
    """
    The quests a line may be: the names of the game with the fewest characters wrong, one of five at most.

    Args:
        text (str): Normalised line
        tail (bool): If the map of the quest follows its name

    Returns:
        tuple[frozenset[int], ...]: Ids by name. One if the line is told, several if it may be ·一 as well as ·二, none
            if it is no quest of this data
    """
    best, found = None, []
    for name, ids in quest_table().items():
        allowed = 0 if len(name) < 3 else max(len(name) // 5, 1)
        if len(name) - len(text) > allowed or not tail and len(text) - len(name) > allowed:
            continue
        wrong = edits(name, text, tail)
        if wrong > allowed or best is not None and wrong > best:
            continue
        if wrong != best:
            best, found = wrong, []
        found.append((name, ids))
    if tail and found:
        # A name that goes on is the longer one: 宝石之争 and 宝石之争·二
        longest = max(len(name) for name, _ in found)
        found = [(name, ids) for name, ids in found if len(name) == longest]
    return tuple(ids for _, ids in found)


def same_quest(name, text, tail=False):
    """
    Args:
        name (str): Name of one quest, as the data or the quest log has it
        text (str): A line of the quest log
        tail (bool): If the map of the quest follows its name

    Returns:
        bool | None: None if the line does not tell, it may be the quest or another one
    """
    name, text = normalize(name), normalize(text)
    if not name or not text:
        return False
    a, b = quests_of(name), quests_of(text, tail)
    if len(a) == 1 and len(b) == 1:
        return bool(a[0] & b[0])
    if name == text or tail and text.startswith(name):
        # Newer than the data
        return True
    if not a:
        return None if edits(name, text, tail) <= max(len(name) // 5, 1) else False
    return None if any(x & y for x in a for y in b) else False


def is_quest(wanted, text, tail=False):
    """
    Args:
        wanted (str | tuple[str, ...]): Name of one quest, or names in each language: of one quest, or of a series
            without its number, of which one quest is in the log at a time (quest_names() of the duel masters)
        text (str): A line of the quest log
        tail (bool): If the map of the quest follows its name

    Returns:
        bool | None: None if the line does not tell
    """
    if isinstance(wanted, str):
        return same_quest(wanted, text, tail)
    known = [name for name in wanted if normalize(name) in quest_table()]
    if not known:
        return quests_listed([text], wanted)
    results = [same_quest(name, text, tail) for name in known]
    return True if True in results else None if None in results else False


def same_look(before, look):
    """
    Args:
        before (np.ndarray | None):
        look (np.ndarray):

    Returns:
        bool: If nothing moved between two looks at the list
    """
    return before is not None and float(cv2.absdiff(before, look).mean()) < JOURNAL_STILL


def names_missed(tops):
    """
    Args:
        tops (list[int]): Upper edges of the lines of the list on a screen

    Returns:
        bool: If the name of a row was not read, between two rows or at the top. Not seen: a last row missed as a whole
    """
    rows = []
    for top in sorted(tops):
        if not rows or top - rows[-1] > JOURNAL_ROW / 2:
            rows.append(top)
    gaps = [b - a for a, b in zip(rows, rows[1:])]
    # The first line is a map, 41 to the next name, and there is room for its name above it
    first = bool(gaps) and gaps[0] < JOURNAL_ROW - 14 and rows[0] >= JOURNAL_AREA[1] + 20
    return first or any(gap > JOURNAL_ROW + 12 for gap in gaps)


def rows_moved(before, after):
    """
    Args:
        before (list[tuple[str, tuple]]): (text, box) of the lines of the list on a screen
        after (list[tuple[str, tuple]]): Those after a drag

    Returns:
        int | None: px the list went on, negative if back. None if no row is on both, one between them may have been
            missed. A row is two lines, its name and its map: a map alone is on many rows
    """
    def tops(rows):
        texts = [normalize(text) for text, _ in rows]
        return {pair: int(box[1]) for pair, (_, box) in zip(zip(texts, texts[1:]), rows)}
    before, after = tops(before), tops(after)
    moved = sorted(before[pair] - top for pair, top in after.items() if pair in before)
    return moved[len(moved) // 2] if moved else None


def name_told(tracked):
    """
    Args:
        tracked (str): Name of the tracked quest as read, '' for none

    Returns:
        bool: If it can be put back later. Not if it may be more than one quest (·一 read as a dash)
    """
    if len(quests_of(normalize(tracked))) > 1:
        logger.warning(f'Side quest tracked now: {tracked} may be more than one quest, it could not be put back')
        return False
    return True


class TrackedNote:
    """
    The side quest the player had tracked before a task tracked another one. One note for all tasks: the quest that a
    task left tracked must not be taken for the player's by the next one.
    """

    def __init__(self, file):
        """
        Args:
            file (ConfigFile):
        """
        self.file = file
        data = file.load() if file.exists() else {}
        # '' if the player tracked none, None if there is nothing to put back
        self.name = data.get('name')
        # Names of each quest the tasks tracked since
        self.ours = [tuple(names) for names in data.get('ours', [])]
        # Runs in a row that did not find it in the quest log
        self.missed = int(data.get('missed', 0))

    def add(self, tracked, names):
        """
        Args:
            tracked (str): The quest tracked now, the player's if there is no note yet. An open note is kept
            names (tuple[str, ...]): Names of the quest a task is about to track
        """
        if self.name is None:
            self.name, self.ours, self.missed = tracked, [], 0
        names = tuple(name for name in names if name)
        if names not in self.ours:
            self.ours.append(names)
        self.save()

    def is_ours(self, tracked):
        """
        Returns:
            bool: If a task tracked it, or may have: a line that never tells must not keep the note open for ever
        """
        return any(is_quest(names, tracked) is not False for names in self.ours)

    def miss(self):
        """The whole quest log was read without the quest"""
        self.missed += 1
        if self.missed >= TRACKED_MISSED:
            self.clear()
        else:
            self.save()

    def clear(self):
        self.name, self.ours, self.missed = None, [], 0
        self.save()

    def save(self):
        self.file.save({'name': self.name, 'ours': self.ours, 'missed': self.missed})


class SideJournal(UI):
    # If the tracked quest was looked at in this run, see track_player()
    track_looked = False
    # If a quest done in this run was the player's, see track_finished()
    track_done = False
    # (text, box) of the lines of the list as read last
    journal_rows = ()

    def journal_side(self):
        """
        Pages:
            in: Any
            out: page_quest, tab side
        """
        self.ui_ensure(page_quest)
        QUEST_TAB.set('side', main=self)

    def journal_screen(self):
        """
        Returns:
            list[str] | None: Lines of the list of side quests once it stands still (`journal_rows` with their boxes),
                [] if the tab says it is empty, None if neither was read

        Pages:
            in: page_quest, tab side
        """
        before = None
        for _ in self.loop(timeout=12):
            look = crop(self.device.image, JOURNAL_AREA, copy=True)
            if not same_look(before, look):
                before = look
                continue
            rows = [(row.ocr_text, row.box) for row in OCR_JOURNAL_LIST.detect_and_ocr(self.device.image)]
            if names_missed([box[1] for _, box in rows]):
                logger.info('Quest log: a name was not read, another look')
                continue
            if rows:
                self.journal_rows = rows
                return [text for text, _ in rows]
            if has_any_word(OCR_JOURNAL_EMPTY.ocr_single_line(self.device.image), *JOURNAL_EMPTY):
                return []
        return None

    def journal_drag(self, forward):
        """
        Move the list on by most of a screen and read it. A drag that does nothing is the end, or one the game did not
        take, or a picture that hangs: it is the end if the list goes back and comes to the same place again.

        Args:
            forward (bool): False towards the top

        Returns:
            str: 'on' with other rows read, 'end' at the end of the list or its top, 'still' if the list does not move
                either way, '' if it was not read

        Pages:
            in: page_quest, tab side
            out: page_quest, tab side
        """
        rows = self.journal_rows
        if JOURNAL_LIST.drag(self, forward=forward):
            return 'on' if self.journal_screen() else ''
        if rows[-1][1][3] < JOURNAL_AREA[3] - JOURNAL_ROW:
            # Room for one more row under the last one: the list is no longer than the screen
            return 'still'
        for _ in range(2):
            # A busy host loses drags in a row
            back = JOURNAL_BACK.drag(self, forward=not forward)
            if JOURNAL_LIST.drag(self, forward=forward) or back:
                break
        else:
            return 'still'
        if not self.journal_screen():
            return ''
        moved = rows_moved(rows, self.journal_rows)
        return 'end' if moved is not None and abs(moved) <= JOURNAL_SAME else 'on'

    def journal_read(self, find=()):
        """
        Read the names of the side quests in the quest log, from the top to the end of the list. No answer if a row may
        have been missed: "not in the log" is a word to the player.

        Args:
            find (str | tuple[str, ...]): is_quest(), the reading ends on the screen that shows it

        Returns:
            list[str] | None: Every line of the list, or the ones up to the quest. None if it was not read as a whole

        Pages:
            in: Any
            out: page_quest, tab side
        """
        self.journal_side()
        lines = texts = self.journal_screen()
        if not texts:
            return texts
        ways = ['top', 'end']
        if any(row.area[1] < JOURNAL_TOP for row in self.match_multi(QUEST_TRACKED_ROW, search=None)):
            # The tracked quest is the first one
            ways.pop(0)
        moves = False
        for way in ways:
            forward = way == 'end'
            for _ in range(JOURNAL_SCREENS):
                if find and any(is_quest(find, text) for text in texts):
                    return lines if forward else texts
                rows = self.journal_rows
                state = self.journal_drag(forward)
                if state == 'still' and not moves:
                    # All of it is on one screen
                    return lines
                if state == 'on' and forward and rows_moved(rows, self.journal_rows) is None:
                    # Two drags at once, the first one came late: back by one
                    JOURNAL_LIST.drag(self, forward=False)
                    if not self.journal_screen() or rows_moved(rows, self.journal_rows) is None:
                        logger.warning('Quest log: the list went on by more than a screen')
                        return None
                if state not in ('on', 'end'):
                    logger.warning(f'Quest log: the {way} of the list was not reached')
                    return None
                moves = True
                texts = [text for text, _ in self.journal_rows]
                lines = lines + texts if forward else texts
                if state == 'end':
                    break
            else:
                logger.warning(f'Quest log: the {way} of the list was not reached')
                return None
        return lines

    def journal_tracked_look(self):
        """
        Returns:
            str | None: Name of the tracked side quest, '' if none is, None if this look does not tell

        Pages:
            in: page_quest, tab side, just opened
        """
        for row in self.match_multi(QUEST_TRACKED_ROW, search=None):
            x1, x2, up, down = TRACKED_NAME
            area = (x1, row.area[1] + up, x2, row.area[1] + down)
            return Ocr(area, name='OCR_JOURNAL_TRACKED').ocr_single_line(self.device.image) or None
        if not self.appear(QUEST_TAB_SIDE_TRACKED) and (self.appear(QUEST_TRACK_TARGET) or has_any_word(
                OCR_JOURNAL_EMPTY.ocr_single_line(self.device.image), *JOURNAL_EMPTY)):
            return ''
        return None

    def journal_tracked(self):
        """
        Returns:
            str | None: Name of the tracked side quest, '' if none is, None if not read

        Pages:
            in: Any
            out: page_quest, tab side, at the top of the list
        """
        # Opened anew, it stands on the tracked quest
        self.ui_goto_main()
        self.journal_side()
        last = None
        for _ in self.loop(timeout=8):
            name = self.journal_tracked_look()
            if name is not None and name == last:
                logger.attr('SideTracked', name or 'none')
                return name
            last = name
        logger.warning('Quest log: the tracked side quest was not read')
        return None

    def track(self, wanted):
        """
        Track a side quest, whatever was tracked before.

        Args:
            wanted (str | tuple[str, ...]): is_quest()

        Returns:
            bool | None: If it is tracked, read from the log opened anew. None if it is not in the log

        Pages:
            in: Any
            out: page_quest, tab side
        """
        listed = self.journal_read(wanted)
        if listed is None:
            return False
        box = next((box for text, box in self.journal_rows if is_quest(wanted, text)), None)
        if not listed or box is None:
            # A line that may be it is no proof
            return False if any(is_quest(wanted, text) is None for text in listed) else None
        row = ClickButton(box, name='JOURNAL_ROW')
        clicked = False
        for _ in self.loop(timeout=15):
            if clicked and not self.ui_page_appear(page_quest):
                # The big map opens on the quest
                break
            # Its panel, not the one of the quest selected before
            if is_quest(wanted, OCR_JOURNAL_PANEL.ocr_single_line(self.device.image), tail=True):
                if self.appear_then_click(QUEST_TRACK_TARGET, interval=3):
                    clicked = True
            elif not clicked and self.click_interval(row, interval=3):
                continue
        tracked = self.journal_tracked()
        return bool(tracked) and is_quest(wanted, tracked) is True

    def untrack(self):
        """
        Track no side quest.

        Returns:
            bool: If none is tracked, read from the log opened anew

        Pages:
            in: page_quest, tab side, just opened: the tracked quest is selected
            out: page_quest, tab side
        """
        for _ in self.loop(timeout=10):
            if self.appear(QUEST_TRACK_TARGET):
                break
            if self.appear(QUEST_TRACKED_ROW):
                self.click_interval(TRACK_CANCEL, interval=3)
        return self.journal_tracked() == ''

    def track_note(self):
        """
        Returns:
            TrackedNote: As it is in the file now
        """
        return TrackedNote(ConfigFile(self.config, TRACKED_FILE))

    def track_begin(self, tracked, names):
        """
        Track the quest of a visit. The player's is noted before, track_end() puts it back. No visit if a note is still
        open, it is never written over, or if the name read may be more than one quest (·一 read as a dash).

        Args:
            tracked (str): journal_tracked()
            names (tuple[str, ...]): Names of the quest

        Returns:
            bool: If it is tracked

        Pages:
            in: Any
            out: page_quest, tab side
        """
        note = self.track_note()
        if note.name is not None:
            logger.warning(f'Side quest tracked before: {note.name or "none"}, still to be put back')
            return False
        if is_quest(names, tracked) is True:
            return True
        if not name_told(tracked):
            return False
        note.add(tracked, names)
        return bool(self.track(names))

    def track_player(self, names):
        """
        Note the side quest the player tracks before a task tracks one of its own, for a task that goes on without a
        note if it can not be read. Inside track_hold().

        Args:
            names (tuple[str, ...]): Names of the quest about to be tracked

        Pages:
            in: Any
            out: Any
        """
        note = self.track_note()
        if note.name is not None:
            # Dropped in the middle of the run by track_finished() it is not made anew: a quest of the run is tracked
            self.track_looked = True
            note.add(note.name, names)
            return
        if self.track_looked:
            # Not read before the first quest of the run: a quest of the run is tracked now
            return
        self.track_looked = True
        tracked = self.journal_tracked()
        if tracked is None or not name_told(tracked):
            logger.warning('The side quest tracked now was not read, it can not be put back after the run')
            return
        note.add(tracked, names)

    def track_finished(self, names):
        """
        A quest left the tracker and was not in the whole quest log after it. If it is the player's, that is the first
        of the two readings that drop the note, track_end() of the same run may be the second.

        Args:
            names (tuple[str, ...]): Names of the quest
        """
        note = self.track_note()
        if note.name and is_quest(names, note.name) is True:
            self.track_done = True
            note.miss()

    @contextmanager
    def track_hold(self):
        """
        A run that tracks quests of its own. The player's is put back at the end, one left by a run before at the start.

        Yields:
            SimpleNamespace: Set `leave` to end on the page as it is, the next run puts the quest back then

        Pages:
            in: Any
            out: page_main if the tracked quest was changed
        """
        self.track_looked = self.track_done = False
        self.track_end(later=True)
        hold = SimpleNamespace(leave=False)
        try:
            yield hold
        except SCHEDULER_ERRORS:
            # The page is what the scheduler looks at and saves: nothing is touched
            raise
        except Exception:
            self.track_end_after_error()
            raise
        if not hold.leave:
            self.track_end()

    def track_end_after_error(self):
        try:
            self.track_end()
        except Exception as e:
            # The first error is the one to raise
            logger.warning(f'After the error: {e!r}')

    def track_end(self, later=False):
        """
        Put back the quest the player had tracked. If that fails it stays noted, for the start of the next run.
        Not for the way out of an error the scheduler acts on (SCHEDULER_ERRORS): the page is left as it is then.

        Args:
            later (bool): In a later run. A quest that no task tracked was chosen by the player since and stays

        Pages:
            in: Any
            out: page_main, or as it was if nothing is noted
        """
        note = self.track_note()
        if note.name is None:
            return
        name = note.name or 'none'
        self.device.stuck_record_clear()
        self.device.click_record_clear()
        try:
            done = self.track_restore(note, later)
            if done:
                note.clear()
            elif done is None and (later or self.track_done):
                # Done by the player meanwhile, or a row not seen: two runs have to say so
                note.miss()
            self.ui_goto_main()
        except SCHEDULER_ERRORS:
            raise
        except Exception as e:
            logger.warning(f'Side quest tracked before: {e!r}')
        if note.name is None:
            logger.info(f'Side quest tracked before: {name}, settled')
        else:
            logger.warning(f'Side quest tracked before: {name}, not put back, tried again in the next run')

    def track_restore(self, note, later=False):
        """
        Args:
            note (TrackedNote):
            later (bool): See track_end()

        Returns:
            bool | None: If the quest is tracked again, or the player chose another one. None if it is not in the log
        """
        tracked = self.journal_tracked()
        if tracked is None:
            return False
        if tracked == note.name or note.name and tracked and same_quest(note.name, tracked):
            return True
        if later and tracked and not note.is_ours(tracked):
            logger.info(f'{tracked} is tracked since, it stays')
            return True
        if not note.name:
            return self.untrack()
        result = self.track(note.name)
        if result is None:
            logger.warning(f'{note.name} is not in the quest log')
        return result
