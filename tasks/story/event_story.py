"""
The quests of an event. Two ways lead to them:

- Tab 活动任务 of the quest log lists some (栗栗花的大计划 401002). They run in the SideQuest task, before the side
  quests.
- The quest an event opens after (game_events guideTaskId: 开幕，狩猎盛典！ 900001) is in no log. The page of the event
  asks "是否立即前往？", which names no cost, and 确认 loads a story dungeon at once (JP live 12-22). The dungeon has a
  quest of the same name (type 11, its parent is the event's quest), whose steps are on the HUD in there: walk to two
  markers, a story, then the page of the event opens by itself. The EventSim task starts it.
"""
from dataclasses import replace

from alasio.logger import logger

from tasks.base.page import page_event_sim, page_main
from tasks.story.keywords import Quest
from tasks.story.side_story import SideQuest, SideQuestRun, SideQuestSkipStore, side_quest_state

EVENT_QUEST_TAB = 4
EVENT_QUEST_TYPE = 4
# 「星冕杯」 大赛 opens the ranked kibo duels against other players, which are for the player
PLAYER_EVENT_QUESTS = frozenset({403002})
# Seconds the story dungeon takes to load after 确认 (40 on JP), and the page of the event after its last story
EVENT_SCENE_LOAD = 150
EVENT_PAGE_WAIT = 20


def is_event_quest(quest, inside=False):
    """
    Args:
        quest (Quest):
        inside (bool): A part of one inside its story dungeon

    Returns:
        bool: If it is a quest of tab 活动任务, whatever its type: 「星冕杯」 大赛 is a side quest by type
    """
    return quest.tab == EVENT_QUEST_TAB and (quest.type == 11) == inside


def match_event_quest(name, inside=False):
    """
    Args:
        name (str): A quest name as read
        inside (bool): Read inside a story dungeon

    Returns:
        Quest | None:
    """
    return Quest.find_ocr(name, candidates=[
        q for q in Quest.instances.values() if q.cn and is_event_quest(q, inside)])


def event_quest_state(entry, inside=False):
    """
    Args:
        entry (TrackerEntry):
        inside (bool): Read inside a story dungeon

    Returns:
        QuestState | None: None if the entry is no quest of tab 活动任务
    """
    quest = match_event_quest(entry.name, inside)
    if quest is None:
        return None
    state = side_quest_state(entry, quest=quest)
    if state.target is None or state.target.quest == quest.id:
        return state
    # 前往冒险公会 is the line of the quest and of the first step inside
    target = next((t for t in quest.target_keywords if t.cn == state.target.cn), None)
    return replace(state, quest=quest, target=target, candidates=(target,) if target is not None else ())


def event_opening_part(quest):
    """
    Args:
        quest (Quest | None): The quest an event opens after

    Returns:
        Quest | None: Its part inside the story dungeon, None if the data has none
    """
    if quest is None:
        return None
    return next((q for q in Quest.instances.values() if q.parent == quest.id and is_event_quest(q, inside=True)), None)


class EventQuest(SideQuest):
    """
    Pages:
        in: Any
        out: page_main
    """
    quest_type = EVENT_QUEST_TYPE
    side_tab = 'event'

    def side_match(self, name):
        return match_event_quest(name)

    def side_state(self, entry):
        return event_quest_state(entry, inside=self.is_story_dungeon())

    def side_is_active(self, quest):
        return super().side_is_active(quest) or quest.parent == self.side_active_quest.id

    def is_story_over(self):
        # Not a scene to tap through: its buttons start a run
        return self.ui_page_appear(page_event_sim)

    def story_state(self):
        if self.is_story_over():
            return None
        if not self.is_story_dungeon():
            self.ui_ensure(page_main)
        return self.story_tracker()

    def journal_side_list(self, skip_first_screenshot=True):
        found = super().journal_side_list(skip_first_screenshot=skip_first_screenshot)
        for quest in found:
            if quest.id in PLAYER_EVENT_QUESTS:
                self.event_quest_tell(quest)
        return [quest for quest in found if quest.id not in PLAYER_EVENT_QUESTS]

    def event_quest_tell(self, quest):
        """
        Tells the player once that a quest of the log is left to them.
        """
        from module.notify import notify_lang, send, text
        store = SideQuestSkipStore(self.config)
        if quest.id in store.told:
            return
        logger.info(f'Event quest {quest.cn} ({quest.id}) is for the player')
        store.told.append(quest.id)
        store.save()
        lang = notify_lang(self.config)
        title = text(lang, f'活动任务「{quest.cn}」留给你', f'Event quest 「{quest.cn}」 is left to you')
        send(self.config, 'need_you', title, [
            text(lang, '它开启与其他玩家的排位对决，APC 不会代打，也不会再提醒',
                 'It opens the ranked duels against other players. APC does not play them, this is the only reminder')])

    def event_opening_run(self, quest, deadline):
        """
        Plays the quest an event opens after, once its question was confirmed.

        Args:
            quest (Quest): 900001
            deadline (Timer | float): See time_up(). The dungeon is played to its end, only a stop ends it early

        Returns:
            bool: If it was played to its end. The event tells if it is open now

        Pages:
            in: the loading of the story dungeon
            out: page_event_sim, or page_main
        """
        logger.hr(f'Event opening {quest.cn}', level=1)
        self.side_begin(quest)
        for _ in self.loop(timeout=EVENT_SCENE_LOAD):
            if self.is_story_dungeon():
                break
            if self.is_story_over():
                return True
            self.ui_additional()
        else:
            logger.warning('Event opening: the story dungeon did not load')
            self.story_capture('event_opening_load')
            return False
        run = SideQuestRun()
        store = SideQuestSkipStore(self.config)
        outcome = self.side_play(quest, self.story_state(), deadline, store, run)
        logger.attr('EventOpening', f'{outcome}, {run}')
        if self.is_story_dungeon():
            # Its door is the way out of one that can not be played
            self.story_leave()
            return False
        if outcome != 'retry':
            return False
        # The world shows for some seconds before the page of the event
        for _ in self.loop(timeout=EVENT_PAGE_WAIT):
            if self.is_story_over():
                break
            self.ui_additional()
        return True
