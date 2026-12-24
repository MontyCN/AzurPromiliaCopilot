"""
What the kibo duel challenges went like: config/<config name>.duel.json.

A stage lost twice with the same deck is parked: it is not tried again until the deck is stronger (the levels of the
duel deck read at a later duel add up to more) or a week has passed (kibo level up meanwhile). Won stages are not
kept, the duel map marks them itself.

A duelist who was not reached is not a lost duel: he is looked for again on the next day, once a week after
ABSENT_TRIES times, and at once with an APC that walks to duelists better (WALK_VERSION).

The side quest that opens a region level may be the player's to go on with (KiboDuel.duel_master): not in the quest log
yet, behind another quest, a choice in its dialogue, another duel in his row. That is no absence of its master, `left`
keeps it with the reason.

A duel lesson that was started LESSON_TRIES times and not cleared is tried again after a week, then after two, four and
eight, and at once with an APC that plays lessons better (LESSON_VERSION).

    record = DuelRecord.for_config(self.config)
    if not record.parked(stage, now):
        ...
    record.lost(stage, power, now)
"""
import time

from module.config.config_file import ConfigFile

# Losses with the same deck before a stage is parked
LOSSES_PARK = 2
# A parked stage is tried again after this many seconds anyway
PARK_SECONDS = 7 * 86400
# Deck power older files recorded for a duelist not found, as if he had been lost to
ABSENT_POWER = 10 ** 6
# Runs in a row that did not reach a duelist before he is looked for once a week only
ABSENT_TRIES = 3
# Seconds until a duelist not reached is looked for again: less than a day, the runs start after 04:00
ABSENT_SECONDS = 20 * 3600
# Seconds until a side quest left to the player is looked at again: whether it is there costs a look at the quest log.
# A page not known may have been a notice of the network, the first time it waits a day only
# 'over': nothing the player has to do, its level is the last one with duelists (Master.final)
LEFT_SECONDS = {'unstarted': ABSENT_SECONDS, 'other': ABSENT_SECONDS, 'stage': ABSENT_SECONDS,
                'choice': PARK_SECONDS, 'unknown': PARK_SECONDS,
                'over': PARK_SECONDS}
# Raise it when the way to the duelists changes (KiboDuel.duel_reach, World.world_goto): everyone is looked for again.
# 1: the height of a duelist is kept to (赫露娅 on her bridge)
# 2: 赫露娅 is walked to over the middle of the ramp of her bridge
# 3: one who walks is waited for at one place (莱拉伊), the quest of a master is tracked for the visit (忒拉拉)
WALK_VERSION = 3
# Starts of a duel lesson before it waits, and the days it waits then, twice as long after each further start
LESSON_TRIES = 2
LESSON_DAYS = 7
LESSON_DAYS_MAX = 56
# Raise it when the lessons are played better (KiboDuel.duel_play with lesson=True): each is tried again at once.
# Records from before have no version, some of their starts were lost to guide steps fixed since (v0.3.84)
# 2: 点击替换奇波 of 属性克制 is answered on CN too, and so is a touch without a template of its own
LESSON_VERSION = 2


class DuelRecord:
    def __init__(self, file):
        """
        Args:
            file (ConfigFile):
        """
        self.file = file
        data = file.load()
        # Stage id -> [losses, deck power at the last loss, unix time of the last loss]
        self.losses = {int(k): list(v) for k, v in data.get('losses', {}).items() if v[1] < ABSENT_POWER}
        # Stage id -> [runs in a row he was not reached, unix time of the last one, WALK_VERSION of it]
        self.absences = {int(k): list(v) for k, v in data.get('absences', {}).items()}
        # kibo_duel id of a side quest, or the quest's id if no visit to a master plays it -> [unix time, reason of
        # LEFT_SECONDS, times in a row] it was left to the player
        self.left = {int(k): list(v) for k, v in data.get('left', {}).items()}
        # Names of the duelists that held the region level up at the last look, for the player
        self.blocked = [str(name) for name in data.get('blocked', [])]
        # Names of the side quests that open the next region level, for the player
        self.quests = [str(name) for name in data.get('quests', [])]
        # Sum of the levels of the last duel deck read
        self.power = int(data.get('power', 0))
        # The 4 duel lessons of 入门训练 are cleared and their chest claimed: they are not looked at again
        self.lessons = bool(data.get('lessons', False))
        # Duel lesson card name -> times started, counted before each start: a lesson that crashes the game
        # (属性克制 lost the cloud stream at the same drag three times, 12-17) is not started again and again
        self.lesson_tries = {str(k): int(v) for k, v in data.get('lesson_tries', {}).items()}
        # Duel lesson card name -> [unix time of the last start, LESSON_VERSION of it]
        self.lesson_times = {str(k): list(v) for k, v in data.get('lesson_times', {}).items()}

    @classmethod
    def for_config(cls, config):
        return cls(ConfigFile(config, 'duel'))

    def save(self):
        self.file.save({'losses': {str(k): v for k, v in self.losses.items()},
                        'absences': {str(k): v for k, v in self.absences.items()},
                        'left': {str(k): v for k, v in self.left.items()},
                        'blocked': self.blocked, 'quests': self.quests, 'power': self.power,
                        'lessons': self.lessons, 'lesson_tries': self.lesson_tries,
                        'lesson_times': self.lesson_times})

    def parked(self, stage, now=None):
        """
        Args:
            stage (DuelStage | int):
            now (float): Unix time

        Returns:
            bool: If the stage waits for a stronger deck
        """
        entry = self.losses.get(getattr(stage, 'id', stage))
        if entry is None or entry[0] < LOSSES_PARK:
            return False
        now = time.time() if now is None else now
        return self.power <= entry[1] and now - entry[2] < PARK_SECONDS

    def away(self, stage, now=None):
        """
        Args:
            stage (DuelStage | int):
            now (float): Unix time

        Returns:
            bool: If he was not reached, or his quest left to the player, a short while ago: not looked for now
        """
        now = time.time() if now is None else now
        left = self.left.get(getattr(stage, 'id', stage))
        if left is not None:
            once = left[1] == 'unknown' and left[2] < 2
            if now - left[0] < (ABSENT_SECONDS if once else LEFT_SECONDS.get(left[1], ABSENT_SECONDS)):
                return True
        entry = self.absences.get(getattr(stage, 'id', stage))
        if entry is None or entry[2] != WALK_VERSION:
            return False
        return now - entry[1] < (PARK_SECONDS if entry[0] >= ABSENT_TRIES else ABSENT_SECONDS)

    def deck(self, power):
        """
        Args:
            power (int): Sum of the levels of the duel deck just read
        """
        if power > 0:
            self.power = power
            self.save()

    def lost(self, stage, power, now=None):
        stage = getattr(stage, 'id', stage)
        now = time.time() if now is None else now
        losses, old, _ = self.losses.get(stage, [0, 0, 0])
        # A stronger deck starts counting again
        losses = losses + 1 if power <= old else 1
        self.losses[stage] = [losses, power, int(now)]
        self.save()

    def absent(self, stage, now=None):
        """
        The duelist was not reached where the data and the duel map put him: no duel, so no loss
        """
        stage = getattr(stage, 'id', stage)
        now = time.time() if now is None else now
        tries, _, version = self.absences.get(stage, [0, 0, WALK_VERSION])
        self.absences[stage] = [tries + 1 if version == WALK_VERSION else 1, int(now), WALK_VERSION]
        self.save()

    def left_to_player(self, stage, reason, now=None, before=None):
        """
        Args:
            stage (int): kibo_duel id of the duel of a side quest
            reason (str): LEFT_SECONDS
            now (float): Unix time
            before (list): Entry of `left` from before the visit, reached() takes it out
        """
        before = before or self.left.get(stage)
        times = before[2] + 1 if before and before[1] == reason else 1
        self.left[stage] = [int(time.time() if now is None else now), reason, times]
        self.save()

    def reached(self, stage):
        stage = getattr(stage, 'id', stage)
        if [entries.pop(stage, None) for entries in (self.absences, self.left)] != [None, None]:
            self.save()

    def blocked_set(self, names, quests=(), opened=()):
        """
        Args:
            names (list[str]): Duelists that hold a region level up
            quests (list[str]): Side quests that open the next level
            opened (Iterable[int]): kibo_duel ids of the quests whose level was seen to be open, `left` drops them
        """
        left = {stage: entry for stage, entry in self.left.items() if stage not in opened}
        if (list(names), list(quests), left) != (self.blocked, self.quests, self.left):
            self.blocked, self.quests, self.left = list(names), list(quests), left
            self.save()

    def lesson_wait(self, name, now=None):
        """
        Args:
            name (str): Duel lesson card name
            now (float): Unix time

        Returns:
            float: Seconds until the lesson is due, 0 if it is
        """
        tries = self.lesson_tries.get(name, 0)
        last, version = self.lesson_times.get(name, [0, 0])
        if tries < LESSON_TRIES or version != LESSON_VERSION:
            return 0
        now = time.time() if now is None else now
        days = min(LESSON_DAYS * 2 ** (tries - LESSON_TRIES), LESSON_DAYS_MAX)
        return max(last + days * 86400 - now, 0)

    def lesson_next(self, names, now=None):
        """
        The lesson to start: the ones never started first, then one started before, one of these a day. A start may
        crash the game, and the run after a crash must not go on to crash it with the next lesson.

        Args:
            names (list[str]): Card names of the lessons not cleared
            now (float): Unix time

        Returns:
            str | None:
        """
        now = time.time() if now is None else now
        for name in names:
            if not self.lesson_tries.get(name, 0):
                return name
        if any(self.lesson_tries.get(name, 0) > 1 and now - last < ABSENT_SECONDS
               for name, (last, _) in self.lesson_times.items()):
            return None
        return next((name for name in names if not self.lesson_wait(name, now)), None)

    def lesson_start(self, name, now=None):
        self.lesson_tries[name] = self.lesson_tries.get(name, 0) + 1
        self.lesson_times[name] = [int(time.time() if now is None else now), LESSON_VERSION]
        self.save()

    def lessons_done(self):
        self.lessons = True
        self.save()

    def won(self, stage):
        if self.losses.pop(getattr(stage, 'id', stage), None) is not None:
            self.save()
