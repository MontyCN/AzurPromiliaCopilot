"""
StoryQuest: advance the main story 星之旅谣 unattended, as a player does.

A player looks at the quest tracker of the HUD, follows the marker of the quest, does what the step asks, skips the
dialogues, and moves the game clock on when a step waits for a time of day. StoryQuest does the same, one step at a
time, reading the screen before every step (re-entrant: it works from wherever the story stands):

1. Where the story stands: the HUD tracker (tasks/story/tracker.py), the quest log when the HUD does not show the
   main quest (tasks/story/journal.py). The read is checked against the data: the name must be a main quest
   (Quest, type 1) and the line a target of it (QuestTarget); an unreadable step is never acted on.
2. What the step asks: the objective of its node in the client's quest graph (tasks/story/objective.py), one small
   handler per form: talk / go to / fight / hand in at a place, a dish cooked at home (tasks/story/craft.py).
3. A time window ("(在10点到14点继续)"): the clock is moved on to it (tasks/story/game_time.py).
4. The target: the NPC, the enemies or the place of the objective; where the data has none, the big map 查看目标
   opens; go there with World.world_goto (teleport to the best landing, walk, ride, fights on the way).
5. At the target: tap the quest's row (task_target btnDesc) and play what follows: dialogues and cutscenes skipped,
   fights fought (FieldCombat), the hand-in page filled when the items are there.
6. The tracker again: another step = advanced. A step that does not move after STORY_STEP_TRIES tries is a blocker
   for this run (a mini-game, a fight that is lost, items missing): logged with a masked capture, the run ends.

Never: premium currency, stamina, gacha, 放生, team or settings changes; no dialog is confirmed unless it is one of
the quest's own (是否传送至目标附近？, the skip question, 确认提交 of a hand-in).
"""
import math
import os
import re
import time
from dataclasses import dataclass, field, replace

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.map.bigmap.asset import BIGMAP_GOTO_WORLD
from assets.story.quest.asset import HANDIN_CLOSE, HANDIN_SUBMIT, QUEST_GOTO_TARGET, QUEST_PANEL_GOTO
from module.base.button import ClickButton
from module.ocr.keyword import normalize
from module.ocr.ocr import Ocr
from module.turns import TurnLimit, time_up
from tasks.base.page import page_main
from tasks.combat.field import FieldCombat, FieldWorldGuard
from tasks.map.control.waypoint import Waypoint
from tasks.map.interact import INTERACT_AREA
from tasks.map.keywords import MapPlane
from tasks.map.route.walk import load_walk
from tasks.map.world.world import World
from tasks.story.craft import StoryCraft, have_item
from tasks.story.game_time import GameTime, window_hour
from tasks.story.journal import QuestJournal
from tasks.story.marker import TRACKER_AREA, minimap_stars, quest_marker, star_world, tracker_image
from tasks.story.objective import form_name, next_goal, objective_goal, step_door, step_objectives, xz
from tasks.story.progress import story_load, story_save
from tasks.story.side_quests import SIDE_QUEST_TYPE, classify_step, plan_side_quests
from tasks.story.tracker import OCR_TRACKER, TimeWindow, quest_state, text_count, tracker_entries

# Tries of a step in one run before it counts as blocked
STORY_STEP_TRIES = 2
# Seconds at a target: the row, the dialogue, a fight, until the step moves on
STORY_ACT_TIMEOUT = 180
# Seconds the HUD stays quiet (no row, no fight, the same step) before the target counts as done with
STORY_SETTLE = 4
# Metres from the target that count as there: the rows of the quest show within a few metres (talk 3 m)
STORY_ARRIVE = 2.5
# No row at the target: steps towards its marker within this range, of this many seconds, at most this many times
STORY_NUDGE_RANGE = 4
STORY_NUDGE_SECONDS = 0.35
STORY_NUDGES = 2
# Texts of the HUD rows that mean nothing to tap, task_target btnDesc
NO_BUTTON = ('', '-')
# Forms of objectives StoryQuest leaves: a 星识等级 gate. Mini-games and game-status checks (净化…的苏亚化) are tried
# through the row of their target as a player would; one that does not move is a blocker by STORY_STEP_TRIES
BLOCKER_FORMS = ('level',)
# Following an NPC: seconds without getting near it before giving up, metres to keep from it (its tree walks while
# the player is within MoveStart#4 m), seconds of one walk to its marker
FOLLOW_WAIT = 90
FOLLOW_NEAR = 4
FOLLOW_LEG = 30
# Following along the NPC's path: metres behind the point it is at, metres from there that count as there, metres
# of disagreement between the marker's distance and a point's that still places the NPC there
FOLLOW_BEHIND = 3
FOLLOW_ARRIVE = 2.
FOLLOW_SLACK = 2.
# Metres a second an NPC walks at most, degrees off the view a held star is behind her, seconds of a whole follow
FOLLOW_NPC_SPEED = 3.
FOLLOW_BEHIND_BEARING = 120
FOLLOW_TIMEOUT = 480
# Metres an NPC placed by the minimap has to move between two looks to count as walking on, metres from it the walk
# to it stops at (within its MoveStart#4 for sure)
FOLLOW_MOVED = 2.
FOLLOW_CLOSE = 2.5
# Walking to the HUD marker: metres to it that count as there (the step's row ends the walk before: 进入庄园 showed
# at 2 m, live 12-04), seconds at most, seconds without the distance falling that count as a stall, stalls before
# giving up
MARKER_ARRIVE = 1
# A marker farther than this after the walk to the data's point: the target is on there
MARKER_FAR = 10
MARKER_TIMEOUT = 150
MARKER_STALL = 4
MARKER_STALLS = 3
# Seconds of a step when the star is not seen
MARKER_LOST_STEP = 0.6
# Metres to the star within which a row of the step read in part ends the walk
MARKER_ROW_NEAR = 5
# Degrees of the camera turn that brings a star held over the quest tracker into the view
MARKER_TURN_SMALL = 30
# The row of a door or a staircase inside a house: 前往 moves her through (live 12-04: on the gallery of 弗利斯领主家
# the hall was 24 m below, the walk at its star went nowhere while 前往 showed)
DOOR_ROW = '前往'

# The rows of the HUD, one per interaction in range
OCR_STORY_ROWS = Ocr(INTERACT_AREA, name='OCR_STORY_ROWS')
# The message of the dialog 提示
OCR_POPUP_TEXT = Ocr((300, 316, 1000, 404), name='OCR_POPUP_TEXT')
# Dialogs of a quest that are confirmed: the game's own free teleport near the target (words notice_task_goto),
# 是否传送至目标附近？, and 当前并未身处「弗利斯领主家」，是否传送至附近? of the quest panel's 前往 away from
# the target's map (live 12-04)
QUEST_DIALOGS = ('是否传送至目标附近', '是否传送至附近')
# The counts under the item cards of the hand-in panel, "0/1"
OCR_HANDIN_COUNTS = Ocr((830, 560, 1190, 606), name='OCR_HANDIN_COUNTS')
COUNT = re.compile(r'(\d+)\s*/\s*(\d+)')
# The line a companion says at the bottom while walking (story_convenient type 3, 下插)
OCR_STORY_LINE = Ocr((240, 566, 1040, 602), name='OCR_STORY_LINE')
# What the companion says at an area the story has not opened yet: 露米 at 迹影崖谷 (air wall and poison until
# 歧路分途 / 圣树的职责), story_convenient 111001 呜哇…那边看起来很不妙，我们还是…不要过去吧… and 111002
# 不去那边，不去那边，我不想去嘛！星临者…！
GATE_WARNINGS = ('看起来很不妙', '不去那边')
# Seconds between two reads of that line during a walk
GATE_INTERVAL = 2
# Seconds for the way in through the quest panel: the tap, the panel, the teleport and its loading
STORY_ENTER_TIMEOUT = 40
# A screen that is not the world HUD and that no popup handler takes, on a walk or at the target: a cutscene or a
# dialogue whose SKIP does not show (live 12-04: the walk to 讨论下一步旅程 waited 60 s on one until GameStuckError).
# After this many seconds it is played as a player does, a tap on its dialogue line every this many seconds, given
# up after this long
STORY_SCENE_WAIT = 8
STORY_SCENE_TAP = 4
STORY_SCENE_TIMEOUT = 120
STORY_SCENE_LINE = ClickButton((440, 560, 840, 640), name='STORY_SCENE_LINE')
# Mean brightness below which the screen is a loading screen (black, the loading kibo in a corner): no taps
STORY_SCENE_DARK = 12


class StoryScene(Exception):
    """A scene that keeps the world HUD away did not end"""
    pass


class StoryGated(Exception):
    """A walk of the story ran into an area the story has not opened yet"""


@dataclass
class StoryRun:
    """What a run did, for the log and the dashboard"""
    steps: int = 0
    # Quests completed in the run
    quests: list = field(default_factory=list)
    # Target name -> why it did not move
    blocked: dict = field(default_factory=dict)
    # Why the run ended: 'time', 'blocked', 'no_quest', 'unread'
    end: str = ''
    # The place without a map the character is left in (弗利斯领主家), '' if outside
    indoors: str = ''
    started: float = field(default_factory=time.time)

    def __str__(self):
        minutes = (time.time() - self.started) / 60
        text = f'StoryRun(steps={self.steps}, quests={self.quests}, {minutes:.1f} min'
        if self.blocked:
            text += f', blocked={self.blocked}'
        if self.end:
            text += f', end={self.end}'
        if self.indoors:
            text += f', indoors={self.indoors}'
        return text + ')'


def path_densify(points, step=1.):
    """
    Args:
        points (list[tuple[float, float]]): A path, (x, z)
        step (float): Metres between two points out

    Returns:
        list[tuple[float, float]]: The path a point every `step` metres, its ends kept
    """
    if not points:
        return []
    out = [points[0]]
    for a, b in zip(points, points[1:]):
        length = math.dist(a, b)
        count = int(length // step)
        for k in range(1, count + 1):
            t = k * step / length
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
        if out[-1] != b:
            out.append(b)
    return out


def follow_point(path, here, distance, start=0, slack=FOLLOW_SLACK):
    """
    Where an NPC that walks its path stands: it only goes forward, so the first point from where it was on whose
    distance from the player is the marker's.

    Args:
        path (list[tuple[float, float]]): Its path, a point a metre
        here (tuple[float, float]): The player
        distance (float): Metres to the NPC on the HUD marker
        start (int): Index it was at last
        slack (float): Metres of disagreement that still place it there

    Returns:
        int: Index on the path, the best fit if none is within the slack
    """
    best, error_best = start, math.inf
    for index in range(start, len(path)):
        error = abs(math.dist(here, path[index]) - distance)
        if error <= slack:
            return index
        if error < error_best:
            best, error_best = index, error
    return best


def marker_over_tracker(marker):
    """
    Returns:
        bool: If the star is drawn over the quest tracker of the HUD, its distance among the tracker's text
    """
    x1, y1, x2, y2 = TRACKER_AREA
    x, y = marker.point
    return x <= x2 + 40 and y1 - 40 <= y <= y2


def scene_goto(quest, target):
    """
    Args:
        quest (Quest):
        target (QuestTarget):

    Returns:
        int: The plane a go-to-a-place step (form 16400 with a scene) takes her to, 0 for other steps
    """
    objectives = step_objectives(quest, target.step_keyword, target)
    if objectives and form_name(objectives[0].form) == 'goto' and objectives[0].scene_plane:
        return objectives[0].scene_plane
    return 0


def row_matches(text, button):
    """
    Args:
        text (str): OCR of a HUD row
        button (str): task_target btnDesc

    Returns:
        bool: If the row is the target's: the same text, the OCR may drop a mark
    """
    text, button = normalize(text), normalize(button)
    if not text or not button:
        return False
    return text == button or (len(button) >= 2 and button in text)


class StoryQuest(FieldWorldGuard, StoryCraft, GameTime, QuestJournal, FieldCombat, World):
    """
    Pages:
        in: Any
        out: page_main
    """
    # Why the step at hand cannot go on, set by the handlers: 'items' (a hand-in without the items), 'fight' (the
    # team had to retreat); '' when nothing stopped it
    story_blocker = ''
    # The hand-in counts read last, a decision needs two equal reads (the panel slides in)
    _handin_last = None
    # Between two reads of the companion's line during a walk
    _gate_timer = None
    # Where the main story stands, the step being done: what the walls of the world ask for
    story_progress = None
    # The place without a map of the last step done in one (MapPlane), None after steps outside
    story_indoors = None
    # The step at hand is tried again: its walks start from a landing
    story_retry = False

    @property
    def WORLD_LEAVE_INDOORS(self):
        """
        World leaves a place without a map through the homestead when it needs a position (nav). Not for a step in
        there: it walks to the quest's marker inside; a step outside leaves as every World task does.
        """
        return self.story_indoors is None

    """
    Walking: an area not opened yet
    """

    def is_story_gated(self):
        """
        Returns:
            bool: If the companion says the area ahead is not to be entered yet (a gate of the story)
        """
        if self._gate_timer is None:
            self._gate_timer = Timer(GATE_INTERVAL)
        if not self._gate_timer.reached():
            return False
        self._gate_timer.reset()
        text = OCR_STORY_LINE.ocr_single_line(self.device.image)
        return any(warning in text for warning in GATE_WARNINGS)

    def handle_story_gated(self):
        raise StoryGated('is_story_gated')

    def world_hud_interrupts(self):
        # The companion's line is read on the world HUD only
        return super().world_hud_interrupts() + [(self.is_story_gated, self.handle_story_gated)]

    """
    Scenes on the way
    """

    @cached_property
    def _scene_timer(self):
        # Since the world HUD went away
        return Timer(STORY_SCENE_WAIT)

    def is_story_scene(self):
        """
        Returns:
            bool: If the world HUD has been away for STORY_SCENE_WAIT seconds: a scene the popups did not end
        """
        if self.is_in_main():
            self._scene_timer.clear()
            return False
        if not self._scene_timer.started():
            self._scene_timer.start()
        return self._scene_timer.reached()

    def handle_story_scene(self):
        """
        Play a scene that keeps the world HUD away: the popups (SKIP, 剧情梗概), else a tap on its dialogue line
        every STORY_SCENE_TAP seconds, as a player advances one. One masked capture of it for the record.

        Returns:
            bool: True once the world HUD is back

        Raises:
            StoryScene: If it is not back within STORY_SCENE_TIMEOUT
        """
        logger.info('Story scene: the world HUD is away')
        idle = Timer(STORY_SCENE_TAP).start()
        kept = False
        for _ in self.loop(timeout=STORY_SCENE_TIMEOUT):
            if self.is_in_main():
                self._scene_timer.clear()
                return True
            if self.ui_additional():
                idle.reset()
                continue
            if self.device.image.mean() < STORY_SCENE_DARK:
                # a loading screen between two places (the quest moving her out of 弗利斯领主家): it ends by itself
                idle.reset()
                continue
            if idle.reached():
                if not kept:
                    self.story_capture('scene')
                    kept = True
                logger.info('Story scene: tap the line')
                # one spot tapped on purpose until the timeout, not a click loop
                self.device.click_record_remove(STORY_SCENE_LINE)
                self.device.click(STORY_SCENE_LINE)
                idle.reset()
        logger.warning('Story scene: the world HUD did not come back')
        raise StoryScene('handle_story_scene')

    def world_interrupts(self):
        # Checked on every frame of a walk, before the HUD
        return super().world_interrupts() + [(self.is_story_scene, self.handle_story_scene)]

    def story_goto(self, plane, position, threshold, height=None):
        """
        World.world_goto, not into an area the story has not opened yet (a wall of WorldGate still up for where the
        story stands), ended by the companion's warning at one: the step is gated, not yet.

        Args:
            plane (int):
            position (tuple[float, float]): World (x, z)
            threshold (float): Metres that count as there
            height (float): World y of the place when the data has it: the walk stays on its mesh layer (the
                灯炭矿场 entrance 90 m under the cliff over it)

        Returns:
            bool: If arrived
        """
        # The gates as the saved story answers them (MapControl.nav_condition)
        gate = self.nav_gate_at(plane, position)
        if gate is not None:
            logger.warning(f'Story walk: ({position[0]:.1f}, {position[1]:.1f}) is behind {gate}, '
                           f'open at {gate.opens_at}')
            self.story_blocker = 'gated'
            return False
        try:
            if self.story_retry and self.teleport_nearest(plane, position) is not None:
                # The step's walk got stuck the try before: from the landing nearest to the place this time (a walk on
                # from there is often stuck again; she may stand on another layer, live 12-04: on the cliff 90 m over
                # the 灯炭矿场 entrance, no way down from where she stood)
                logger.info('Story walk: again from the nearest landing')
            return self.world_goto(plane, position, threshold=threshold, height=height)
        except StoryGated:
            logger.warning('Story walk: the companion says the area ahead is not open yet')
            self.story_capture('gated')
            self.story_blocker = 'gated'
            return False
        except StoryScene:
            self.story_capture('scene_stuck')
            self.story_blocker = 'scene'
            return False

    """
    Where the story stands
    """

    def story_tracker(self, skip_first_screenshot=True):
        """
        The main quest on the HUD tracker, read until two reads agree.

        Returns:
            QuestState | None: None if the tracker shows no main quest

        Pages:
            in: page_main
        """
        last = None
        misses = 0
        timeout = Timer(8, count=8).start()
        for _ in self.loop(skip_first=skip_first_screenshot):
            if timeout.reached():
                logger.warning('Quest tracker not readable')
                return None
            if not self.is_in_main():
                if self.ui_additional():
                    continue
                continue
            image = tracker_image(self.device.image)
            entries = tracker_entries(image, OCR_TRACKER.detect_and_ocr(image))
            state = None
            # The gold entry of 星之旅谣 first; a story part inside a dungeon may be drawn in another colour
            for entry in sorted(entries, key=lambda e: not e.is_main_colour):
                state = quest_state(entry, main=True)
                if state is not None:
                    break
            if state is None:
                misses += 1
                if misses >= 2:
                    logger.info(f'No main quest on the tracker: {entries}')
                    return None
                continue
            misses = 0
            if state.target is None and not state.text:
                # The step's line between two steps: the old one faded out, the next not in yet (live 12-04 at the
                # end of the 小麦穗 follow, read twice and taken as a step not in the data)
                last = None
                continue
            if state.same(last):
                state = self.story_resolve(state)
                logger.attr('StoryTracker', state)
                return state
            last = state

    def story_resolve(self, state):
        """
        A line the quest shows for several steps (前往庄园 for 10201026 and 10201027): the story only moves on, so not
        a step before the one read last; of the rest, the one whose place lies as far as the HUD marker says (the
        marker is the game's own open target). Live 12-04: 10201026 was done and the marker on 10201027's door, the
        same line read as no progress.

        Args:
            state (QuestState): A stable read of the tracker

        Returns:
            QuestState: With the target chosen
        """
        candidates = list(state.candidates)
        if len(candidates) < 2:
            return state
        last = self.story_progress or story_load(self.config)
        if last is not None and last.target is not None and last.quest == state.quest:
            order = [t.id for t in state.quest.target_keywords]
            if last.target.id in order:
                done = order.index(last.target.id)
                later = [t for t in candidates if order.index(t.id) >= done]
                candidates = later or candidates
        if len(candidates) > 1 and any(scene_goto(state.quest, t) for t in candidates):
            # 跟随小麦穗游览弗利斯城 is the line of 10201514 (go to 弗利斯城邦, the quest moves her out of the manor)
            # and 10201515 (the follow): on that plane already, the go-to is done (live 12-04)
            found = self.world_position()
            if found is not None:
                there = [t for t in candidates if scene_goto(state.quest, t) == found[0].id]
                if there and len(there) < len(candidates):
                    logger.info(f'Story line {state.text}: on {found[0].cn} already, {[t.name for t in there]} done')
                    candidates = [t for t in candidates if t not in there]
        if len(candidates) > 1:
            marker = quest_marker(self.device.image)
            here = self.minimap.update(self.device.image).position if self.minimap.plane else None
            if marker is not None and marker.distance and here is not None:
                def error(target):
                    objectives = step_objectives(state.quest, target.step_keyword, target)
                    goal = objective_goal(objectives[0]) if objectives else None
                    if goal is None or goal.plane != self.minimap.plane:
                        return math.inf
                    return abs(math.dist(here, goal.position) - marker.distance)

                candidates.sort(key=error)
        if candidates[0] != state.target:
            logger.info(f'Story line {state.text}: {candidates[0].name} of {[t.name for t in state.candidates]}')
            state = replace(state, target=candidates[0])
        return state

    def story_state(self):
        """
        Where the main story stands: the HUD tracker, the quest log if the HUD does not show it.

        Returns:
            QuestState | None: None if there is no main quest now

        Pages:
            in: Any
            out: page_main
        """
        self.ui_ensure(page_main)
        state = self.story_tracker()
        if state is None or state.target is None:
            journal = self.journal_main()
            self.ui_goto_main()
            if journal is not None and (state is None or journal.target is not None):
                state = journal
        if state is not None and state.target is not None:
            story_save(self.config, state)
            # the world gates of the walks answer from the new step
            cached_property.pop(self, 'nav_story')
        return state

    """
    Time of day
    """

    def story_time(self, window):
        """
        Move the clock into the window of a step.

        Args:
            window (TimeWindow):

        Returns:
            bool: If the clock was moved, False if it is in the window already or could not be set

        Pages:
            in: Any
            out: page_main
        """
        from tasks.base.page import page_time
        self.ui_ensure(page_time)
        read = self.game_time_read()
        if read is None:
            self.ui_goto_main()
            return False
        hour = window_hour(window, read[0])
        if hour is None:
            logger.info(f'Game time {read[0]:.2f} is in the window {window}')
            self.ui_goto_main()
            return False
        done = self.game_time_set(hour)
        self.ui_goto_main()
        return done

    """
    At the target
    """

    # A row of the step read only in part on the last story_row(), the walk stops there (live 12-04: 摩 of 查看摩空球
    # while running past it)
    _row_part = False
    # The row 前往 of a door or a staircase seen on the last story_row()
    _door_row = None

    def story_row(self, state):
        """
        Returns:
            ClickButton | None: The HUD row of the step's targets, None if none is in range

        Pages:
            in: page_main
        """
        self._row_part = False
        self._door_row = None
        step = state.step
        if step is None:
            return None
        buttons = [t.button for t in step.quest_keyword.target_keywords
                   if t.step == step.id and t.button not in NO_BUTTON]
        # A story dungeon's entrance is a door of the data: its row is the door's (传送), not the step's line
        door = next(filter(None, (step_door(o) for o in step_objectives(state.quest, step, state.target))), None)
        if door is not None:
            buttons.append(door.action)
        if not buttons:
            return None
        for result in OCR_STORY_ROWS.detect_and_ocr(self.device.image):
            text = normalize(result.ocr_text)
            if text == DOOR_ROW:
                self._door_row = ClickButton(result.box, name='STORY_DOOR')
            for button in buttons:
                if row_matches(result.ocr_text, button):
                    return ClickButton(result.box, name=f'STORY_ROW_{button}')
                if text and not text[-1].isdigit() and text in normalize(button):
                    self._row_part = True
        return None

    def story_tracker_box(self, state):
        """
        Returns:
            tuple | None: Area of the quest's name in the HUD tracker, None if it is not there
        """
        image = tracker_image(self.device.image)
        for entry in tracker_entries(image, OCR_TRACKER.detect_and_ocr(image)):
            read = quest_state(entry)
            if read is not None and read.quest == state.quest and entry.box:
                return entry.box
        return None

    def story_enter(self, state, skip_first_screenshot=True):
        """
        To the map of the step's target, from another one, as a player does (live 12-04): a tap on the quest in the
        HUD tracker opens the big map on its target with the quest's panel, its 前往 asks 当前并未身处
        「弗利斯领主家」，是否传送至附近? and 确认 teleports her there for free: into a house, near an NPC to follow.

        Returns:
            bool: If the world HUD came back after the teleport

        Pages:
            in: page_main
            out: page_main
        """
        logger.hr(f'Story enter {state.target.cn if state.target else state.text}', level=3)
        teleported = False
        timeout = Timer(STORY_ENTER_TIMEOUT).start()
        for _ in self.loop(skip_first=skip_first_screenshot):
            if timeout.reached():
                break
            if self.is_in_main():
                if teleported:
                    logger.info('Story enter: in')
                    return True
                box = self.story_tracker_box(state)
                if box is not None:
                    self.click_interval(ClickButton(box, name='STORY_TRACKER_QUEST'), interval=3)
                continue
            if self.handle_quest_popup():
                teleported = True
                continue
            if self.appear_then_click(QUEST_PANEL_GOTO, interval=3):
                continue
            if self.ui_additional():
                continue
        logger.warning('Story enter: the quest panel did not take her in')
        self.ui_goto_main()
        return False

    def handle_quest_popup(self, interval=2):
        """
        The dialog 提示 of a quest that APC answers: 是否传送至目标附近？ / 是否传送至附近? is confirmed, the game
        teleports near the target for free. Any other 提示 is left to the caller.

        Returns:
            bool: If clicked
        """
        if not self.appear(POPUP_CONFIRM):
            return False
        text = ''.join(r.ocr_text for r in OCR_POPUP_TEXT.detect_and_ocr(self.device.image))
        if any(dialog in text for dialog in QUEST_DIALOGS):
            if self.appear_then_click(POPUP_CONFIRM, interval=interval):
                logger.info(f'Quest dialog: {text}, confirm')
                return True
        return False

    def handin_counts(self):
        """
        Returns:
            list[tuple[int, int]]: (have, need) of every item the hand-in panel asks for

        Pages:
            in: the hand-in panel
        """
        out = []
        for result in OCR_HANDIN_COUNTS.detect_and_ocr(self.device.image):
            matched = COUNT.search(result.ocr_text)
            if matched is not None:
                out.append((int(matched.group(1)), int(matched.group(2))))
        return out

    def handle_hand_in(self, interval=3):
        """
        The hand-in panel of a quest (提交, task_target deliverText): submit when every item asked is there, the same
        read twice; close it otherwise, the step is blocked on the items.

        Returns:
            bool: If handled
        """
        if not self.appear(HANDIN_SUBMIT):
            self._handin_last = None
            return False
        counts = self.handin_counts()
        if not counts or counts != self._handin_last:
            self._handin_last = counts
            return True
        if all(have >= need for have, need in counts):
            if self.appear_then_click(HANDIN_SUBMIT, interval=interval):
                logger.info(f'Hand in: {counts}')
            return True
        logger.warning(f'Hand in: items missing {counts}')
        self.story_blocker = 'items'
        self.appear_then_click(HANDIN_CLOSE, interval=interval)
        return True

    def story_act(self, state, fight=False, nudge=True, skip_first_screenshot=True):
        """
        At the target of a step: tap its row, play what follows (dialogues and cutscenes skipped by ui_additional,
        fights by FieldCombat), until the HUD stays quiet.

        Args:
            state (QuestState):
            fight (bool): The step is a fight: the enemies of the quest stand there, provoke them if they do not come
            nudge (bool): Step towards a near marker when no row shows (not by an NPC that is followed)

        Returns:
            bool: If the row was tapped or a fight fought

        Pages:
            in: page_main, at the target
            out: page_main
        """
        logger.hr(f'Story act {state}', level=3)
        acted = False
        nudges = 0
        settle = Timer(STORY_SETTLE, count=4)
        timeout = Timer(STORY_ACT_TIMEOUT).start()
        for _ in self.loop(skip_first=skip_first_screenshot):
            if timeout.reached():
                logger.warning('Story act timeout')
                break
            if not self.is_in_main():
                settle.clear()
                if self.handle_hand_in():
                    acted = True
                    continue
                if self.handle_quest_popup():
                    continue
                if self.ui_additional():
                    continue
                if self.is_story_scene():
                    try:
                        self.handle_story_scene()
                    except StoryScene:
                        self.story_capture('scene_stuck')
                        self.story_blocker = 'scene'
                        break
                    acted = True
                continue
            if self.is_world_combat():
                settle.clear()
                if self.field_fight() in ('retreat', 'unproven'):
                    self.story_blocker = 'fight'
                    break
                acted = True
                continue
            if self.story_blocker:
                break
            if fight:
                # Quest enemies that do not come by themselves: provoked, never with a kibo plate in sight or a special
                # kibo near (the owner's rule, FieldCombat.field_fight)
                fight = False
                if self.field_fight(provoke=True) in ('retreat', 'unproven'):
                    self.story_blocker = 'fight'
                    break
                acted = True
                continue
            row = self.story_row(state)
            if row is not None:
                settle.clear()
                if self.click_interval(row, interval=3):
                    acted = True
                continue
            if nudge and not acted and nudges < STORY_NUDGES and self.story_nudge():
                # Next to the target and no row: an interaction shows only towards it (live 12-04: 进入庄园 at
                # the manor door after a step to it), face it and look again
                nudges += 1
                settle.clear()
                continue
            settle.start()
            if settle.reached():
                break
        return acted

    def story_nudge(self):
        """
        Step towards the quest's marker when it is right there, to face it.

        Returns:
            bool: If stepped
        """
        marker = quest_marker(self.device.image)
        if marker is None or marker.distance is None or marker.distance > STORY_NUDGE_RANGE:
            return False
        logger.info(f'Story: face the target, {marker}')
        joystick = self.joystick
        joystick.camera = 0.
        joystick.hold(marker.bearing, STORY_NUDGE_SECONDS)
        return True

    """
    The run
    """

    def story_capture(self, name):
        """
        Keep the screen of a step APC could not do, UID and nickname masked: log/story/<name>_<time>.webp
        """
        from alasio.base.image.imfile import image_save
        from alasio.ext import env
        from module.main import privacy_mask
        folder = os.path.join(str(env.PROJECT_ROOT), 'log', 'story')
        os.makedirs(folder, exist_ok=True)
        file = os.path.join(folder, f'{name}_{time.strftime("%Y%m%d_%H%M%S")}.webp')
        image_save(file, privacy_mask(self.device.image))
        logger.warning(f'Story capture: {file}')

    def story_classify_step(self, state):
        """
        Classify the current step with the side-quest step classifier so ``StoryQuest``
        can recognize safe steps vs blocked steps (photography, kibo duel, dungeons, etc.).
        """
        return classify_step(state.quest, state.step, state.target)

    @staticmethod
    def story_side_quest_plan(completed_quests, player_level=99, safe_only=True):
        """
        Return prioritized unlocked ``长路余音`` (type=2) side quests for unattended runs.
        """
        return plan_side_quests(completed_quests, player_level=player_level, safe_only=safe_only)

    def story_step(self, state):
        """
        One try of the current step.

        Args:
            state (QuestState):

        Pages:
            in: Any
            out: page_main
        """
        logger.hr(f'Story step {state}', level=2)
        if state.quest.parent:
            logger.attr('StoryPart', f'{state.quest.cn} of {state.quest.parent_keyword.cn}, '
                                     f'step {state.quest.parent_step}')
        self.story_progress = state
        if state.quest.type == SIDE_QUEST_TYPE:
            classification = self.story_classify_step(state)
            logger.attr(
                'SideQuestStep',
                f'{classification.step_type} safe={classification.auto_safe}'
                + (f' blocker={classification.blocker_reason}' if classification.blocker_reason else ''),
            )
            if not classification.auto_safe:
                reason = classification.blocker_reason or classification.step_type
                target_name = state.target.cn if state.target is not None else state.quest.cn
                logger.warning(f'Side quest step {target_name} blocked cleanly: {reason}')
                self.story_blocker = reason
                return
        objectives = step_objectives(state.quest, state.step, state.target)
        objective = objectives[0] if objectives else None
        form = form_name(objective.form) if objective is not None else 'unknown'
        if objective is not None:
            logger.attr('StoryObjective', f'{form} {objective.kind} {objective.condition}')
        # The hours of the step: the HUD's suffix, the graph's window when the suffix is cut off
        window = state.window
        if window is None and objective is not None and objective.time:
            window = TimeWindow(int(objective.time[0]), int(objective.time[1]), 1 if objective.next_day else 0)
        if window is not None and self.story_time(window):
            return
        if form in BLOCKER_FORMS:
            logger.warning(f'Story step {state.target.cn}: {form} is not handled yet')
            self.story_blocker = form
            return
        if form == 'condition':
            item = have_item(objective.condition)
            if item is None or not self.story_cook(*item):
                self.story_blocker = 'craft'
            self.ui_goto_main()
            return
        if form in ('follow', 'chase'):
            self.story_follow(state, objective)
            return
        goal = self.story_goal(objectives)
        self.story_indoors = MapPlane.find(goal.plane) if goal is not None and load_walk(goal.plane) is None else None
        if goal is not None and load_walk(goal.plane) is None:
            plane = MapPlane.find(goal.plane)
            # She is outside when the tracker says 前往弗利斯领主家 under the step or the minimap places her (production
            # 12-04: the other tasks had taken her out): in through the quest panel's teleport
            outside = bool(state.goto) and MapPlane.find_ocr(state.goto) == plane
            if outside or self.world_locate(timeout=2) is not None:
                logger.info(f'Story step {state.target.cn} is inside {plane.cn}, the character is outside')
                if not self.story_enter(state):
                    self.story_blocker = 'outside'
                    return
        if goal is not None and load_walk(goal.plane) is None:
            # A place without a world map (弗利斯领主家, inside a house): no minimap fix, no big map to ask (live
            # 12-04: the minimap was tapped 12 times for it); the HUD's marker shows the way there
            logger.info(f'Story step in {goal.plane}, a place without a map: walk to the marker')
            self.story_walk_marker(state, doors=True)
        elif goal is not None and goal.kind != 'landing':
            self.story_goto(goal.plane, goal.position, threshold=goal.radius, height=goal.height)
        elif objective is not None and not objective.plane and not objective.landing_plane:
            # A part of the quest inside a story dungeon (no world map): to the marker of the HUD; the quest log is
            # closed during special story parts (ui_task_block_tips)
            logger.info('Story step inside a story scene, walk to the marker')
            self.story_walk_marker(state)
        elif goal is not None:
            # Only the game's landing is known: there, then the marker of the HUD shows the rest; the big map where
            # it does not show (the target on another map, under a roof)
            self.story_goto(goal.plane, goal.position, threshold=goal.radius, height=goal.height)
            if not self.story_blocker and not self.story_walk_marker(state):
                self.story_target_goto(state)
        else:
            self.story_target_goto(state)
        if self.story_blocker:
            return
        # The game's marker has the last word: the data's point of a go-to may be where the way starts (live 12-04:
        # 前往庄园 at (157.8, 1093.9), the marker 42 m on, at the manor)
        self.device.screenshot()
        marker = quest_marker(self.device.image) if self.is_in_main() else None
        if marker is not None and marker.distance > MARKER_FAR and form != 'fight':
            # The step may be done on approach and the next one shows the same line (寻找莉莉 x3): read again, the
            # marker's distance picks the step, whose place the walk then plans to (a marker walk has no way
            # round walls: live 12-04 it stalled on a wall 41 m from 莉莉)
            new = self.story_tracker()
            if new is not None and not new.same(state):
                logger.info(f'Story step moved on to {new}')
                return
            logger.info(f'Story step: the marker is {marker.distance} m on, walk to it')
            self.story_walk_marker(state)
        elif marker is not None and marker.distance > STORY_NUDGE_RANGE and form != 'fight':
            # A few metres on: the NPC stands near its place in the data, not on it (live 12-04: 小麦穗 7 m on at
            # 游览中央广场, her row out of reach, the step ran its tries). Its star on the minimap places it, the walk
            # grid's way gets there (a straight walk stalled at a railing, the NPC on the terrace below)
            logger.info(f'Story step: the marker is {marker.distance} m on, walk to it')
            target = self.story_minimap_target(goal.plane, marker) \
                if goal is not None and load_walk(goal.plane) is not None else None
            if target is not None:
                self.world_goto(goal.plane, target, threshold=STORY_ARRIVE)
            else:
                self.story_walk_marker(state, arrive=STORY_ARRIVE)
        self.story_act(state, fight=form == 'fight')

    def story_target_goto(self, state):
        """
        Go where the big map shows the target (查看目标), for a step the data has no place for.
        """
        target = self.story_target(state)
        if target is not None:
            plane, position = target
            self.story_goto(plane, position, threshold=STORY_ARRIVE)

    def story_follow(self, state, objective):
        """
        A follow step (跟随米蒂, 带驮驮龙回去, 前往领主宅邸): the NPC walks its path (its behaviour tree's
        world_path_node) only while the player keeps up with it (live 12-04: walked ahead to the path's end alone,
        驮驮龙 stayed 40 m behind and the step did not move; the same at 前往领主宅邸). Keep near it as a player does:
        run to its marker on the HUD whenever it gets farther than FOLLOW_NEAR, stand by it while it walks on, until
        the step moves on. Only without a marker, walk the path in the data once, or to where it ends.

        Args:
            state (QuestState):
            objective (QuestObjective):
        """
        logger.info(f'Story follow {state.target.cn}')
        if state.goto:
            # 前往<map> under the step: the NPC waits on another map (the other tasks took her away, live 12-04:
            # 新芽山谷 under 跟随小麦穗游览弗利斯城); the quest panel's teleport puts her near it
            logger.info(f'Story follow: the NPC is on {state.goto}')
            if not self.story_enter(state):
                self.story_blocker = 'follow'
                return
        timer = Timer(FOLLOW_WAIT).start()
        # the whole follow, the waits reset by progress included
        limit = Timer(FOLLOW_TIMEOUT).start()
        pathed = False
        # The NPC's path in the data, a point a metre, how far along it the NPC was seen last and when
        path = path_densify([xz(p) for p in objective.path_points]) \
            if objective.path_points and objective.plane and load_walk(objective.plane) is not None else []
        along, seen = 0, 0.
        last_npc, closest = None, None
        while not timer.reached() and not limit.reached():
            new = self.story_tracker()
            if new is None or (new.target is not None and not new.same(state)):
                return
            self.device.screenshot()
            marker = quest_marker(self.device.image) if self.is_in_main() else None
            if marker is not None and marker.distance and (closest is None or marker.distance < closest - FOLLOW_MOVED):
                # Closer to it is progress too: a long walk to it outlasts the wait (live 12-04: 97 s across
                # 弗利斯城 to 小麦穗, 11 m from her when the wait ran out)
                closest = marker.distance
                timer.reset()
            if marker is not None and marker.distance > FOLLOW_NEAR and objective.plane \
                    and load_walk(objective.plane) is not None:
                # Its star on the minimap is where it stands: walk the walk grid's way there (stairs, the levels of
                # 弗利斯城), it walks on when she comes near
                npc = self.story_minimap_target(objective.plane, marker)
                if npc is not None:
                    logger.info(f'Story follow: the NPC at ({npc[0]:.1f}, {npc[1]:.1f}), {marker.distance} m off')
                    if last_npc is None or math.dist(npc, last_npc) > FOLLOW_MOVED:
                        timer.reset()
                    last_npc = npc
                    self.world_goto(objective.plane, npc, threshold=FOLLOW_CLOSE)
                    if self.story_blocker:
                        return
                    continue
            if path and marker is not None and marker.distance > FOLLOW_NEAR:
                # Where on its path the NPC is: the first point from the last one on that lies as far from her as
                # the marker says; walk the walk grid's way (stairs, the levels of 弗利斯城: a straight walk at the
                # star went into a corner, live 12-04) to a few metres behind it
                # the big map when the minimap has no fix: after the quest panel's teleport its plane is the old
                # map's (live 12-04: 新芽山谷 -> 弗利斯城邦, the follow fell back to a straight walk into a wall)
                here = self.world_locate(timeout=2) or self.world_position()
                if here is not None and here[0].id == objective.plane:
                    now = time.time()
                    if marker.held and abs(marker.bearing) > FOLLOW_BEHIND_BEARING:
                        # Behind her: she went past it (live 12-04: run ahead of 小麦穗 to the end of her path),
                        # back from where she is on the path
                        mine = min(range(len(path)), key=lambda i: math.dist(path[i], here[1]))
                        found = follow_point(path[mine::-1], here[1], marker.distance)
                        npc = mine - found
                    else:
                        # It walks a few metres a second at most: not farther on than that since it was seen
                        end = len(path) if not seen else along + int(FOLLOW_NPC_SPEED * (now - seen)) + 1
                        npc = follow_point(path[:end], here[1], marker.distance, start=min(along, end - 1))
                    if npc > along:
                        timer.reset()
                    along, seen = npc, now
                    behind = path[max(along - FOLLOW_BEHIND, 0)]
                    logger.info(f'Story follow: the NPC at {along} m of its path, {marker.distance} m off')
                    self.world_goto(objective.plane, behind, threshold=FOLLOW_ARRIVE)
                    if self.story_blocker:
                        return
                    continue
            if marker is None:
                if pathed:
                    break
                # No marker: the path in the data, or where it ends
                pathed = True
                if objective.path_points and objective.plane:
                    self.story_follow_path(objective)
                else:
                    goal = next_goal(state.quest, state.step)
                    if goal is None:
                        break
                    self.story_goto(goal.plane, goal.position, threshold=goal.radius, height=goal.height)
                if self.story_blocker:
                    return
                continue
            if not marker.distance or marker.distance > FOLLOW_NEAR:
                self.story_walk_marker(state, arrive=FOLLOW_NEAR, timeout=FOLLOW_LEG, run=True)
                continue
            # By its side: its row may start the walk (带驮驮龙回去), dialogues on the way; it walks on meanwhile.
            # Not walking on, a step towards it: it starts when the player is within its few metres (live 12-04:
            # 小麦穗 stopped on the way to 冒险公会 with the player 4 m behind; 3 m off on the left, the follow walked
            # to a marker it was at, again and again, until GameStuckError). Standing by it is no stuck screen
            self.device.stuck_record_clear()
            if self.story_act(state):
                timer.reset()
        if not self.story_wait_step(state, FOLLOW_NEAR * 5):
            logger.warning(f'Story follow {state.target.cn}: the step does not move on')
            self.story_blocker = 'follow'

    def story_minimap_target(self, plane, marker):
        """
        Where the step's target stands, from its star on the minimap (within the minimap's reach; the HUD marker
        tells how far, which picks the star of several).

        Args:
            plane (int): The target's map, she has to be on it
            marker (QuestMarker): The HUD marker of this frame

        Returns:
            tuple[float, float] | None: World (x, z), None if no star within the rim or no fix
        """
        here = self.world_locate(timeout=2) or self.world_position()
        if here is None or here[0].id != plane:
            return None
        stars = [star for star in minimap_stars(self.device.image) if not star.held]
        if not stars or self.minimap.map is None:
            return None
        px_per_m = self.minimap.map.px_per_m
        star = min(stars, key=lambda st: abs(math.hypot(*st.offset) / px_per_m - marker.distance))
        return star_world(self.minimap, star)

    def story_follow_path(self, objective):
        """
        Walk the NPC's path from the point nearest to the character, at a walk: the NPC starts when the player
        comes near (its tree: MoveStart#4) and walks ahead.

        Returns:
            bool: If the walk got to the end
        """
        here = self.world_position()
        if here is None or here[0].id != objective.plane:
            logger.warning('Story follow: not on the map of the path')
            return False
        points = [xz(p) for p in objective.path_points]
        start = min(range(len(points)), key=lambda i: math.dist(points[i], here[1]))
        checks = [check for check, _ in self.world_interrupts()]
        waypoints = [Waypoint(p, speed='walk', expected_end=checks) for p in points[start:]]
        results = self.goto(*waypoints)
        return bool(results) and results[-1] == 'arrive'

    def story_walk_marker(self, state, arrive=MARKER_ARRIVE, timeout=MARKER_TIMEOUT, run=False, doors=False):
        """
        Walk to the main quest's marker on the HUD, steering at it as a player does: for a target the data has no
        world position for (a step inside a story dungeon, a target only near the game's landing).

        Args:
            state (QuestState):
            arrive (float): Metres to the marker that count as there
            timeout (float): Seconds
            run (bool): Run all the way, else walk the last 15 m
            doors (bool): Inside a house: take a door or a staircase (前往) when the walk gets no closer

        Returns:
            bool: If the marker came within `arrive` or the step's row showed; False if no marker is drawn, the walk
                stalled or ran out of time

        Pages:
            in: page_main
            out: page_main
        """
        logger.hr('Story walk to the marker', level=3)
        joystick = self.joystick
        lost = 0
        stalls = 0
        best = None
        last = None
        stall = Timer(MARKER_STALL)
        with joystick:
            for _ in self.loop(timeout=timeout):
                if not self.is_in_main():
                    joystick.release()
                    if self.ui_additional():
                        continue
                    if self.is_story_scene():
                        try:
                            self.handle_story_scene()
                        except StoryScene:
                            self.story_capture('scene_stuck')
                            self.story_blocker = 'scene'
                            return False
                    continue
                if self.story_row(state) is not None:
                    logger.info('Story marker walk: the row of the step shows')
                    return True
                if self._row_part and last is not None and 0 < last.distance <= MARKER_ROW_NEAR:
                    # by the target with a row of the step read in part: stop there, the act reads it whole
                    logger.info('Story marker walk: a row of the step shows in part')
                    joystick.release()
                    return True
                marker = quest_marker(self.device.image)
                if marker is None:
                    lost += 1
                    if lost >= 3:
                        joystick.release()
                        logger.info('Story marker walk: no marker')
                        return False
                    # Hidden: under the 待机中 banner of an idle character (live 12-04, a star held low in the
                    # middle), behind a pillar. A step wakes her and moves the view: where the star was, else ahead
                    joystick.camera = 0.
                    joystick.hold(last.bearing if last is not None else 0., MARKER_LOST_STEP)
                    continue
                lost = 0
                last = marker
                logger.attr('StoryMarker', marker)
                if marker.distance and marker.distance <= arrive:
                    return True
                if marker.held and marker_over_tracker(marker):
                    # Held over the quest tracker: its distance is read into the tracker's text and back (0 m, 88 m,
                    # live 12-04 following 小麦穗 into a corner). A small turn brings it into the view; a turn at its
                    # bearing overshoots (86 degree drags took the star from the left edge to the right and back)
                    joystick.release()
                    joystick.camera_turn(-MARKER_TURN_SMALL if marker.side == 'left' else MARKER_TURN_SMALL)
                    continue
                # Screen angles: the joystick pushes relative to the view, at a held star too, to its side or back
                joystick.camera = 0.
                joystick.steer(marker.bearing, run=run or marker.distance > 15)
                if marker.distance and (best is None or marker.distance < best - 1):
                    best = marker.distance
                    stall.reset()
                    continue
                if not stall.started():
                    stall.reset()
                if stall.reached():
                    if doors and self._door_row is not None:
                        logger.info('Story marker walk: no closer, take the door')
                        joystick.release()
                        self.device.click(self._door_row)
                        doors = False
                        stall.reset()
                        continue
                    stalls += 1
                    if stalls > MARKER_STALLS:
                        logger.warning(f'Story marker walk stalled at {marker}')
                        return False
                    logger.info('Story marker walk: no closer, jump and go round')
                    joystick.jump()
                    joystick.steer(marker.bearing + (60 if stalls % 2 else -60), run=True)
                    stall.reset()
        logger.warning('Story marker walk timeout')
        return False

    def story_wait_step(self, state, timeout):
        """
        Wait on the world HUD until the tracker shows another step, the dialogues and cutscenes in between handled.

        Returns:
            bool: If the step moved on within the timeout
        """
        logger.info(f'Story wait for {state.target.cn} to move on, {timeout}s')
        timer = Timer(timeout).start()
        while not timer.reached():
            self.device.stuck_record_clear()
            new = self.story_tracker()
            if new is None or not new.same(state):
                return True
        return False

    def story_goal(self, objectives):
        """
        Where the open step's objective is, from the quest graph.

        Args:
            objectives (list[QuestObjective]): Of the step's node, its own first

        Returns:
            StoryGoal | None:
        """
        for objective in objectives:
            goal = objective_goal(objective)
            if goal is not None:
                logger.attr('StoryGoal', f'{form_name(objective.form)} {objective.kind}: {goal}')
                return goal
        return None

    def story_target(self, state):
        """
        Where the step's target is: 查看目标 of the quest log opens the big map on the target, as a player looks it up.
        A target far away may be answered with the game's 是否传送至目标附近？ instead, confirmed: the character is
        then near it.

        Args:
            state (QuestState):

        Returns:
            tuple[MapPlane, tuple[float, float]] | None: Map and world (x, z), None if the game teleported near it or
                the big map did not show it

        Pages:
            in: Any
            out: page_main
        """
        logger.hr('Story target', level=3)
        self.journal_main()
        opened = False
        timeout = Timer(10, count=10).start()
        for _ in self.loop():
            if timeout.reached():
                logger.warning('Story target: 查看目标 opened nothing')
                break
            if self.appear(BIGMAP_GOTO_WORLD):
                opened = True
                break
            if self.handle_quest_popup():
                # Teleported near the target, the loading screen and the HUD follow
                self.ui_ensure(page_main)
                return None
            if self.appear_then_click(QUEST_GOTO_TARGET, interval=3):
                continue
        if not opened:
            self.ui_goto_main()
            return None
        plane = self.bigmap_plane_read()
        view = None
        last = None
        for _ in self.loop(timeout=10):
            view = self.bigmap_locate(prior=last, labels=last is None)
            # The map may still be moving to the target, two readings must agree
            if view is not None and last is not None and \
                    math.dist(view.origin, last.origin) <= 2:
                break
            last = view
        else:
            view = None
        self.ui_goto_main()
        if plane is None or view is None:
            logger.warning('Story target: big map not localised')
            return None
        position = view.centre
        logger.attr('StoryTarget', f'{plane.cn} ({position[0]:.1f}, {position[1]:.1f})')
        return plane, position

    def story_run(self, deadline):
        """
        Advance the main story step by step until the time is up, a step is blocked or there is no main quest.

        Returns:
            StoryRun:
        """
        logger.hr('Story run', level=1)
        run = StoryRun()
        tries = {}
        state = self.story_state()
        while 1:
            if state is None:
                run.end = 'no_quest'
                break
            if state.target is None:
                logger.warning(f'Story step not in the data: {state}')
                self.story_capture('unread')
                run.end = 'unread'
                break
            if time_up(deadline):
                run.end = 'time'
                break
            # a count that went up (0/4 -> 1/4) is a new try of the same target
            key = (state.target.id, text_count(state.text))
            if tries.get(key, 0) >= STORY_STEP_TRIES or self.story_blocker:
                run.blocked[state.target.cn] = self.story_blocker or 'no progress'
                self.story_capture(f'blocked_{state.target.name}')
                run.end = 'blocked'
                break
            tries[key] = tries.get(key, 0) + 1
            self.story_retry = tries[key] > 1
            self.story_blocker = ''
            self.story_step(state)
            new = self.story_state()
            if new is not None and new.same(state):
                continue
            run.steps += 1
            # A main quest done: the next one, or none; entering a story dungeon shows its part, not a new quest
            if state.quest.is_main and (new is None or (new.quest.is_main and new.quest != state.quest)):
                run.quests.append(state.quest.cn)
            logger.info(f'Story advanced: {state} -> {new}')
            state = new
        if self.story_indoors is not None and self.world_locate(timeout=2) is None:
            # No map there: the next World task takes her out first (nav's recovery), say where she was left
            plane = self.story_indoors
            run.indoors = plane.cn
            target = f'{state.target.cn} ({state.target.id})' if state is not None and state.target else 'its step'
            logger.warning(f'Story: the character is left indoors in {plane.cn} ({plane.id}) at {target}, '
                           f'the next World task takes her out')
        logger.attr('StoryRun', run)
        return run

    @alasio_task('StoryQuest')
    def run(self):
        deadline = TurnLimit(self.config, self.config.StoryQuest.TimeLimit * 60).start()
        run = self.story_run(deadline)
        self.ui_goto_main()
        if run.steps:
            self.config.task_call('DailyQuest')
            self.config.task_call('BattlePass')
        if run.end == 'time':
            # More to do: go on after the other tasks had their turn
            self.config.task_delay(minute=30)
        else:
            # Blocked or nothing to do: a level, the daily reset or a stronger team may open it
            self.config.task_delay(server_update=True)
