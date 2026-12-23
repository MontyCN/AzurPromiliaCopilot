"""
A step of the main story that the script cannot do is parked: remembered with its reason next to the saved position
(config/<config>.story.json, 'parked') and left to the player. It is no failure of the task, and it is not tried
again until

- the story stands somewhere else (the player did the step by hand),
- the player ticks 再试一次 (StoryQuest.TryAgain),
- this version of the script does that kind of step better (STEP_REVISION is higher than the one parked with).

A try is counted before it starts and kept in the file too: a try that ends in a restart of the game counts, the step
is not started over and over.
"""
from dataclasses import dataclass

from module.base.lang import game_lang
from tasks.story.keywords import Quest, QuestStep, QuestTarget
from tasks.story.tracker import text_count

# Tries of a step before it is parked, whatever ended them, restarts of the game included
STEP_TRIES = 2
# Tries of a story dungeon she got into
DUNGEON_TRIES = 1
# Raise the number of a kind of step (objective.FORMS) when the script learns to do it: steps of it parked by an
# older version are tried again by themselves
STEP_REVISION = {}
# Reasons that another try right away does not change
REASONS_AT_ONCE = ('level', 'items', 'craft', 'choice', 'unread')
# Reason -> what the player reads, CN and EN
REASONS = {
    'level': ('需要更高的星识等级，升级后自动继续', 'a higher account level is needed, it goes on by itself then'),
    'items': ('要交付的物品不够，备齐并交付后自动继续', 'items to hand in are missing, hand them in by hand'),
    'craft': ('需要制作物品，需要手动完成', 'something has to be crafted, please do it by hand'),
    'fight': ('战斗没打过，需要手动完成', 'the fight was lost, please do it by hand'),
    'dungeon': ('剧情副本，需要手动完成', 'a story dungeon, please do it by hand'),
    'puzzle': ('解谜或小游戏，需要手动完成', 'a puzzle or mini-game, please do it by hand'),
    'choice': ('需要你自己选择', 'a choice that is yours to make'),
    'gated': ('前面的区域还没开放或走不过去，需要手动完成', 'the way there is still closed, please do it by hand'),
    'follow': ('跟随没有完成，需要手动完成', 'following the character failed, please do it by hand'),
    'outside': ('进不去目标所在的地方，需要手动完成', 'the place could not be entered, please do it by hand'),
    'scene': ('停在没见过的画面，需要手动完成', 'an unknown screen came up, please do it by hand'),
    'stuck': ('画面卡住，需要手动完成', 'the game got stuck, please do it by hand'),
    'unread': ('这一步不在现有的游戏数据里，需要手动完成或等更新', 'a step unknown to this version, do it by hand'),
    'no progress': ('试过了但没有进展，需要手动完成', 'tried without progress, please do it by hand'),
}
# Kinds of steps that tell more than "no progress"
FORM_REASONS = {
    'dungeon': 'dungeon',
    'minigame': 'puzzle',
    'switch': 'puzzle',
    'kibo_skill': 'puzzle',
    'interact': 'puzzle',
    'fight': 'fight',
}


@dataclass
class ParkedStep:
    quest: int
    target: int = 0
    # The count of the line, "1/4": a step of several parts moves on within one target
    count: str = ''
    # A key of REASONS, '' while the step still has tries left
    reason: str = ''
    form: str = ''
    revision: int = 0
    tries: int = 0

    def is_at(self, state):
        """
        Args:
            state (QuestState):

        Returns:
            bool: If the story still stands at this step
        """
        return (self.quest, self.target, self.count) == step_key(state)

    def is_outdated(self):
        """
        Returns:
            bool: If this version of the script knows this kind of step better than the one that parked it
        """
        return STEP_REVISION.get(self.form, 0) > self.revision


def step_key(state):
    """
    Returns:
        tuple: (quest id, target id, count) of where the story stands; inside a story dungeon, of the step that
            enters it: the tries of a dungeon are counted as one step
    """
    quest = state.quest
    if quest.parent and quest.parent_keyword is not None:
        # Out of the dungeon the tracker shows the step that enters it
        step = QuestStep.instances.get(quest.parent_step)
        return quest.parent, step.targets[0] if step is not None and step.targets else 0, ''
    count = text_count(state.text)
    return (state.quest.id, state.target.id if state.target is not None else 0,
            f'{count[0]}/{count[1]}' if count is not None else '')


def step_place(quest, target):
    """
    Args:
        quest (Quest):
        target (QuestTarget | None):

    Returns:
        tuple[Quest, int]: The quest the player sees in the quest log and the number of the step in it, 0 if unknown.
            A part of a story dungeon is the step of the quest that enters it
    """
    step = target.step if target is not None else 0
    if quest.parent and Quest.instances.get(quest.parent) is not None:
        quest, step = Quest.instances[quest.parent], quest.parent_step
    return quest, quest.steps.index(step) + 1 if step in quest.steps else 0


def parked_reason(blocker, form, dungeon=False):
    """
    Args:
        blocker (str): StoryQuest.story_blocker, '' if the step just did not move on
        form (str): Name of the step's objective form
        dungeon (bool): If the step is played inside a story dungeon

    Returns:
        str: A key of REASONS
    """
    if blocker in ('', 'no progress', 'scene', 'stuck') and form in FORM_REASONS:
        return FORM_REASONS[form]
    if dungeon and blocker in ('', 'no progress', 'scene', 'stuck'):
        return 'dungeon'
    return blocker if blocker in REASONS else 'no progress'


def place_text(quest, target):
    """
    Args:
        quest (Quest):
        target (QuestTarget | None):

    Returns:
        tuple[str, str]: 《风起前夕》第 37 步「寻找融冬湖出没的雷冠牦」, CN and EN wording
    """
    line = target.text(game_lang()) if target is not None else ''
    quest, number = step_place(quest, target)
    name = quest.text(game_lang())
    return (
        f'《{name}》' + (f'第 {number} 步' if number else '') + (f'「{line}」' if line else ''),
        f'"{name}"' + (f' step {number}' if number else '') + (f' ({line})' if line else ''),
    )


def parked_text(parked):
    """
    Args:
        parked (ParkedStep):

    Returns:
        tuple[str, str]: Where the story stopped and what to do by hand, CN and EN
    """
    quest = Quest.instances.get(parked.quest)
    cn, en = REASONS.get(parked.reason, REASONS['no progress'])
    if quest is None:
        return f'主线停下了：{cn}', f'Main story stopped: {en}'
    place_cn, place_en = place_text(quest, QuestTarget.instances.get(parked.target))
    return f'主线停在{place_cn}：{cn}', f'Main story stopped at {place_en}: {en}'
