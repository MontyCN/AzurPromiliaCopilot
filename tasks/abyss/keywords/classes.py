import re
from dataclasses import dataclass
from datetime import datetime
from typing import List, NamedTuple, Optional, Tuple

from module.base.server_day import SERVER_TZ
from module.ocr.keyword import Keyword

# 13111 AbbysLevelPass: '13111#<stage>' = that stage passed
REGEX_PASSED = re.compile(r'(?<!\d)13111#(\d+)')


def _server_time(text) -> datetime:
    """Times of the game's tables are server time"""
    return datetime.strptime(text, '%Y-%m-%d %H:%M:%S').replace(tzinfo=SERVER_TZ)


def _now(now=None) -> datetime:
    """`now` as an aware datetime, the current time if None; a naive datetime is taken as server time"""
    if now is None:
        return datetime.now(SERVER_TZ)
    return now if now.tzinfo else now.replace(tzinfo=SERVER_TZ)


class AbyssRoom(NamedTuple):
    """A room of a stage (第{0}间), fought by one team"""
    dungeon_id: int
    # 怪物等级 of the room (dungeon.diffType)
    level: int
    # Seconds to clear the room (the 2901 PlayableClearTime term of dungeon.failCondition), 0 if none
    time_limit: int
    # 消耗体力 of the dungeon (needPower) as the table has it. Not charged: 日渡尘影 costs no stamina (live 12-04,
    # seven fights, the stamina only rose by its regeneration)
    stamina: int
    # Elements the page recommends for the room's team (推荐属性): 1 火 2 风 3 地 4 木 5 冰 6 水 7 雷 8 光 9 暗
    elements: Tuple[int, ...]
    # AbyssBuff ids the team picks one from (可选buff组, 汐变圜影), () if none
    buff_choices: Tuple[int, ...] = ()
    # Elements of the room's enemies (Element / element_type ids: 1 火 ... 9 暗, 0 无属性), the boss first: boss,
    # elite, normal (enemy.enemyType), the room's boss preview first among its type, then the room's order; no repeats
    enemy_elements: Tuple[int, ...] = ()
    # Enemy id of the room's boss: the first boss / elite, else the previewed one; 0 if none
    boss: int = 0


class AbyssStarTask(NamedTuple):
    """A star of a stage: the game's condition and its text"""
    # '3006#99999' clear the stage, '3006#<s>' clear within <s> seconds of the room's time, '60007#0#1' nobody down
    condition: str
    # Text on the page, e.g. '剩余时间大于3分钟'
    text: str


@dataclass(repr=False, eq=False)
class AbyssMode(Keyword):
    """
    A mode of 日渡尘影: 塑流圜影 (1), 恒溯圜影 (2), 汐变圜影 (3), whose stages change with the rotation (AbyssRotation).
    The system itself opens with system_unlock 1700 (2007#107016, 请继续推进主线任务).
    """

    # 1: a fixed list of stages, 2: the stages of the current rotation (abbys_mode.type)
    type: int
    # Teams its stages take (the most of them): 塑流圜影 1, 恒溯圜影 2, 汐变圜影 2
    teams: int
    # AbyssStage ids in order, () for the rotating mode: see `rotations` and stage_keywords()
    stages: Tuple[int, ...]
    # AbyssRotation ids of the rotating mode, () for a fixed mode
    rotations: Tuple[int, ...]
    # AbyssMilestone group of its stars, 0 for the rotating mode (each rotation has its own)
    milestone_group: int
    # Stars of its milestones, e.g. (3, 6, 9, 12, 15, 18, 21); () for the rotating mode (AbyssRotation.milestones)
    milestones: Tuple[int, ...]
    # Raw open condition, e.g. '13111#10007' = AbyssStage_10007 passed; '' = open with the system
    unlock: str = ''
    # The rotating mode: ((best, skip), ...), the best first. A new rotation passes `skip` stages with three stars
    # for a player whose best three-star count of a past rotation is `best` (abbys_direct_pass)
    direct_pass: Tuple[Tuple[int, int], ...] = ()

    @property
    def rotating(self) -> bool:
        return self.type == 2

    @property
    def unlock_stage(self) -> Optional['AbyssStage']:
        """The stage to pass to open the mode, None if none"""
        found = REGEX_PASSED.search(self.unlock)
        return AbyssStage.find(int(found.group(1))) if found else None

    def rotation(self, now=None) -> Optional['AbyssRotation']:
        """The rotation of the rotating mode at `now`, None for a fixed mode or between rotations"""
        return AbyssRotation.current(now) if self.rotating else None

    def stage_keywords(self, now=None) -> List['AbyssStage']:
        """Stages in order: the mode's own, or those of the rotation at `now` (none between rotations)"""
        if self.rotating:
            rotation = self.rotation(now)
            return rotation.stage_keywords if rotation is not None else []
        return [AbyssStage.find(i) for i in self.stages]

    def milestone_keywords(self, now=None) -> List['AbyssMilestone']:
        """Star milestones of the mode, of the rotation at `now` for the rotating mode, fewest stars first"""
        if self.rotating:
            rotation = self.rotation(now)
            return AbyssMilestone.of(rotation.milestone_group) if rotation is not None else []
        return AbyssMilestone.of(self.milestone_group)

    def skip(self, best) -> int:
        """Stages a new rotation passes with three stars for a past best of `best` three-star stages"""
        for top, skip in self.direct_pass:
            if best >= top:
                return skip
        return 0


@dataclass(repr=False, eq=False)
class AbyssStage(Keyword):
    """A stage of 日渡尘影, e.g. 塑流圜影Ⅲ: a room per team, its stars and its first-clear reward"""

    mode: int
    # Place in its mode's (or rotation's) unlock chain, 1 .. 7: the numeral of its name
    index: int
    # AbyssRotation id, 0 for the fixed modes and for 汐变圜影 stages no rotation lists (30001 .. 30007)
    rotation: int
    # Teams it takes, a room each
    teams: int
    rooms: Tuple[AbyssRoom, ...]
    # 星数上限
    max_stars: int
    # The stars' conditions and texts, see `stars` for the texts
    star_tasks: Tuple[AbyssStarTask, ...]
    # 关卡首通奖励: ((table, id, amount), ...)
    first_clear: Tuple[tuple, ...]
    # Raw open condition: '13111#<stage>' = the previous stage passed, '' for the first one
    unlock: str = ''
    # AbyssBuff id of the stage's environment buff (关卡环境buff), 0 if none (汐变圜影: the rotation's)
    environment_buff: int = 0

    @property
    def mode_keyword(self) -> AbyssMode:
        return AbyssMode.find(self.mode)

    @property
    def rotation_keyword(self) -> Optional['AbyssRotation']:
        return AbyssRotation.find(self.rotation) if self.rotation else None

    @property
    def previous(self) -> Optional['AbyssStage']:
        """The stage to pass before this one, None for the first"""
        found = REGEX_PASSED.search(self.unlock)
        return AbyssStage.find(int(found.group(1))) if found else None

    @property
    def dungeons(self) -> Tuple[int, ...]:
        """Dungeon ids of its rooms, in order"""
        return tuple(room.dungeon_id for room in self.rooms)

    @property
    def levels(self) -> Tuple[int, ...]:
        """Monster levels of its rooms, in order"""
        return tuple(room.level for room in self.rooms)

    @property
    def level(self) -> int:
        """Highest monster level of its rooms (the first room's in every stage of this client)"""
        return max(self.levels, default=0)

    @property
    def time_limit(self) -> int:
        """Seconds of its first room, the rooms of a stage share it"""
        return self.rooms[0].time_limit if self.rooms else 0

    @property
    def stamina(self) -> int:
        """消耗体力 of its first room (needPower) as the table has it; not charged, 日渡尘影 costs no stamina"""
        return self.rooms[0].stamina if self.rooms else 0

    @property
    def stars(self) -> Tuple[str, ...]:
        """Texts of its stars, e.g. ('击败所有敌人', '无人倒地', '剩余时间大于3分钟')"""
        return tuple(task.text for task in self.star_tasks)


@dataclass(repr=False, eq=False)
class AbyssMilestone(Keyword):
    """A star milestone of a mode or rotation (奖励馈赠), named as the page names it: 获得9颗星星"""

    # Group of the mode (AbyssMode.milestone_group) or rotation (AbyssRotation.milestone_group)
    group: int
    # Stars it needs
    stars: int
    # ((table, id, amount), ...)
    reward: Tuple[tuple, ...]

    @classmethod
    def of(cls, group) -> List['AbyssMilestone']:
        """Milestones of a group, fewest stars first"""
        return sorted((m for m in cls.instances.values() if m.group == group), key=lambda m: (m.stars, m.id))


@dataclass(repr=False, eq=False)
class AbyssRotation(Keyword):
    """A period of 汐变圜影: when it runs (server time), its stages, its star group and its environment buff"""

    # Server time, e.g. '2026-11-26 04:00:00'
    start: str
    end: str
    # AbyssStage ids in order
    stages: Tuple[int, ...]
    milestone_group: int
    # Stars of its milestones, e.g. (3, 6, ..., 21)
    milestones: Tuple[int, ...]
    # AbyssBuff id of the period's environment buff (周期环境buff), 0 if none
    environment_buff: int = 0

    @property
    def start_time(self) -> datetime:
        return _server_time(self.start)

    @property
    def end_time(self) -> datetime:
        return _server_time(self.end)

    def active(self, now=None) -> bool:
        """
        Args:
            now (datetime): Aware, or naive in server time; None for now
        """
        return self.start_time <= _now(now) < self.end_time

    @property
    def stage_keywords(self) -> List['AbyssStage']:
        return [AbyssStage.find(i) for i in self.stages]

    @classmethod
    def current(cls, now=None) -> Optional['AbyssRotation']:
        """The rotation running at `now`, None between rotations (the page shows 汐变之契关闭)"""
        for rotation in cls.instances.values():
            if rotation.active(now):
                return rotation
        return None


@dataclass(repr=False, eq=False)
class AbyssBuff(Keyword):
    """A buff of 日渡尘影: the environment buff of a stage or rotation, or one a team picks (可选buff组)"""

    # Text on the stage page (关卡准备) and on the choice page (buff选择界面), with the game's <color> tags
    desc: str
    desc_choice: str


@dataclass(repr=False, eq=False)
class AbyssText(Keyword):
    """A text of the 日渡尘影 pages from the game's words table, e.g. 需要通关上一难度才能解锁; {0} is a number"""

    # Title of the words row, e.g. 'notice_ui_abyys_3'
    key: str

    def pattern(self, lang='cn') -> re.Pattern:
        """The text as a regular expression, each {n} a number group, e.g. 获得{0}颗星星 -> 获得(\\d+)颗星星"""
        parts = re.split(r'\{\d+\}', self.text(lang))
        return re.compile(r'(\d+)'.join(re.escape(part) for part in parts))
