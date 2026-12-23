"""
How far the main story is, as the conditions of the game ask it: a quest done (CompleteTask 2007#quest), a step of a
quest done (CompleteTaskStep 12045#quest#node). The main quests are one chain (Quest.prev); where the tracker stands is
the open step, so every quest before it in the chain is done, every quest after it is not, and in its own quest every
node before the open one in the graph's play order is done. A part of a story dungeon (type 11) stands where its
parent quest clears the dungeon (Quest.parent, parent_step).

    done = story_done(state)               # condition str -> True / False / None (unknown)
    closed_gates(100000, done)             # the walls still up for this account (tasks/map/keywords WorldGate)
"""
from dataclasses import asdict
from functools import lru_cache

from alasio.logger import logger

from tasks.story.keywords import Quest, QuestStep

# The first quest of the main story, the chain follows Quest.prev from it
FIRST_QUEST = 106001


@lru_cache(maxsize=None)
def main_chain():
    """
    Returns:
        tuple[int, ...]: Main quests (type 1) in story order, from 星轨起始之迹 on
    """
    following = {}
    for quest in Quest.instances.values():
        if quest.is_main:
            for prev in quest.prev:
                following.setdefault(prev, quest.id)
    chain = [FIRST_QUEST]
    while chain[-1] in following and following[chain[-1]] not in chain:
        chain.append(following[chain[-1]])
    return tuple(chain)


def node_order(quest):
    """
    Returns:
        dict[int, int]: Graph node id -> its place in the play order
    """
    graph = quest.graph
    if graph is None:
        return {}
    return {node.id: index for index, node in enumerate(graph.nodes)}


def open_node(quest, step):
    """
    Returns:
        int | None: The graph node of the step, None if the graph does not show it
    """
    if quest.graph is None or step is None:
        return None
    for ident in [step.id, *step.targets]:
        node = quest.graph.node_of_step(ident)
        if node is not None:
            return node.id
    return None


def story_done(state):
    """
    Args:
        state (QuestState): Where the main story stands: a main quest (type 1) or a part of a story dungeon, and its
            open step

    Returns:
        callable: condition str -> True (met), False (not met), None (cannot tell: another kind of condition, a quest
            outside the main chain, a node the graph does not order), as WorldGate.is_up takes it
    """
    chain = main_chain()
    quest, step = state.quest, state.step
    if quest.id not in chain and quest.parent:
        # Inside a story dungeon: the parent quest stands at the step that clears it
        quest, step = Quest.instances.get(quest.parent), QuestStep.instances.get(quest.parent_step)
    if quest is None or quest.id not in chain:
        return lambda condition: None
    current = chain.index(quest.id)
    order = node_order(quest)
    node = open_node(quest, step)

    def done(condition):
        parts = (condition or '').split('#')
        if len(parts) < 2 or not parts[1].isdigit() or int(parts[1]) not in chain:
            return None
        index = chain.index(int(parts[1]))
        if parts[0] == '2007':
            return index < current
        if parts[0] == '12045' and len(parts) >= 3 and parts[2].isdigit():
            if index != current:
                return index < current
            if node is None or int(parts[2]) not in order:
                return None
            return order[int(parts[2])] < order[node]
        return None

    return done


# config/<config name>.story.json: the main story's open step as StoryQuest read it last, for what asks how far the
# story is while the HUD is not on screen (the world gates of a walk's plan)
STORY_FILE = 'story'


def story_save(config, state):
    """
    Keep where the main story stands.

    Args:
        config (Config | str):
        state (QuestState):
    """
    from module.config.config_file import ConfigFile
    file = ConfigFile(config, STORY_FILE)
    data = file.load() if file.exists() else {}
    data.update({
        'quest': state.quest.id,
        'target': state.target.id if state.target is not None else 0,
    })
    file.save(data)


def parked_load(config):
    """
    Returns:
        ParkedStep | None: The step last tried without success, parked or with tries left; None if there is none
    """
    from module.config.config_file import ConfigFile
    from tasks.story.parking import ParkedStep
    file = ConfigFile(config, STORY_FILE)
    data = file.load().get('parked') if file.exists() else None
    if not isinstance(data, dict):
        return None
    try:
        return ParkedStep(**data)
    except TypeError as e:
        logger.warning(f'Parked step not readable, forgotten: {e}')
        return None


def parked_save(config, parked):
    """
    Args:
        config (Config | str):
        parked (ParkedStep | None): None to forget the one kept
    """
    from module.config.config_file import ConfigFile
    file = ConfigFile(config, STORY_FILE)
    data = file.load() if file.exists() else {}
    if parked is None:
        if data.pop('parked', None) is None:
            return
    else:
        data['parked'] = asdict(parked)
    file.save(data)


def story_load(config):
    """
    Returns:
        QuestState | None: Where the main story stood when StoryQuest read it last, None if it never did
    """
    from module.config.config_file import ConfigFile
    from tasks.story.keywords import QuestTarget
    from tasks.story.tracker import QuestState
    file = ConfigFile(config, STORY_FILE)
    if not file.exists():
        return None
    data = file.load()
    quest = Quest.instances.get(data.get('quest'))
    if quest is None:
        return None
    return QuestState(quest=quest, target=QuestTarget.instances.get(data.get('target')))


def story_condition(config):
    """
    The conditions of the game as the saved story answers them, built once: one call per plan, the callable for all
    the conditions of it (MapControl.nav_condition, WorldGate.is_up).

    Returns:
        callable: condition str -> True / False / None; always None if StoryQuest never read the story
    """
    state = story_load(config)
    if state is None:
        return lambda condition: None
    return story_done(state)
