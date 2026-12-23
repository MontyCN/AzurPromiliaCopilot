from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/story/quest'

# The round X of the hand-in panel of a quest, closes it without handing in
HANDIN_CLOSE = Asset(
    path=_path_, name='HANDIN_CLOSE',
    button=(1216, 20, 1258, 62),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1220, 24, 1254, 58), color=(155, 158, 157)
            # source='~st07_talk2_2.webp'
        ),
    )
)
# 提交 of the hand-in panel of a quest (task_target deliverText), the items asked above it with their counts
HANDIN_SUBMIT = Asset(
    path=_path_, name='HANDIN_SUBMIT',
    button=(832, 648, 1188, 692),
    template=lambda: (
        Template(
            area=(986, 656, 1034, 682), color=(105, 106, 107)
            # source='~st07_talk2_2.webp'
        ),
    )
)
# Title 任务 of the quest log, the note icon and its text, the same on every tab
QUEST_CHECK = Asset(
    path=_path_, name='QUEST_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(40, 20, 122, 58), color=(151, 168, 170)
            # source='~menu_quest_log.webp'
        ),
        Template(
            lang='jp', area=(33, 18, 168, 58), color=(140, 159, 163)
            # source='~page_quest.webp'
        ),
    )
)
# 查看目标 of the main quest on tab 星之旅谣
QUEST_GOTO_TARGET = Asset(
    path=_path_, name='QUEST_GOTO_TARGET',
    button=(832, 492, 1184, 530),
    template=lambda: (
        Template(
            area=(970, 499, 1056, 523), color=(184, 185, 183)
            # source='~menu_quest_log.webp'
        ),
    )
)
# 前往 of the quest panel on the big map, which a tap on the HUD tracker opens; far from the target's map it asks 当前并未身处「X」，是否传送至附近?
QUEST_PANEL_GOTO = Asset(
    path=_path_, name='QUEST_PANEL_GOTO',
    search=(1030, 620, 1120, 690),
    button=(895, 632, 1254, 678),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1055, 644, 1094, 665), color=(112, 113, 114)
            # source='~l4_05_tracker_tap.webp'
        ),
        Template(
            lang='jp', area=(950, 641, 1010, 669), search=(938, 629, 1022, 681), color=(84, 86, 88)
            # source='~jp_quest_panel.webp'
        ),
    )
)
# Tab 活动任务 of the quest log selected: the icon in the dark pill, the same in each language. Not selected it is the
# round icon at x 893, whichever tab is
QUEST_TAB_EVENT = Asset(
    path=_path_, name='QUEST_TAB_EVENT',
    button=(875, 632, 911, 668),
    template=lambda: (
        Template(
            area=(742, 635, 773, 666), color=(107, 106, 105)
            # source='~quest_event.webp'
        ),
    )
)
# Tab 星之旅谣 of the quest log selected, its label in the dark pill. Not selected it is the round icon at x 398
QUEST_TAB_MAIN = Asset(
    path=_path_, name='QUEST_TAB_MAIN',
    button=(380, 632, 416, 668),
    template=lambda: (
        Template(
            area=(440, 638, 516, 662), color=(111, 111, 110)
            # source='~menu_quest_log.webp'
        ),
        Template(
            lang='jp', area=(438, 635, 518, 663), color=(110, 109, 108)
            # source='~page_quest.webp'
        ),
    )
)
# Tab 长路余音 of the quest log selected, its label in the dark pill. From tab 星之旅谣 it is the icon at x 775
QUEST_TAB_SIDE = Asset(
    path=_path_, name='QUEST_TAB_SIDE',
    button=(757, 632, 793, 668),
    template=lambda: (
        Template(
            area=(676, 638, 750, 662), color=(113, 113, 112)
            # source='~menu_quest_log_tab3.webp'
        ),
        Template(
            lang='jp', area=(664, 636, 760, 662), color=(115, 114, 113)
            # source='~jp_quest_side.webp'
        ),
    )
)
# The yellow pin over tab 长路余音 while it is selected: a quest of the tab is tracked
QUEST_TAB_SIDE_TRACKED = Asset(
    path=_path_, name='QUEST_TAB_SIDE_TRACKED',
    search=(676, 585, 713, 626),
    template=lambda: (
        Template(
            area=(686, 595, 703, 616), color=(238, 213, 143)
            # source='~q_log1_01.webp'
        ),
    )
)
# The pin of the tracked quest in its selected row on tab 长路余音, a quest not tracked shows a diamond there
QUEST_TRACKED_ROW = Asset(
    path=_path_, name='QUEST_TRACKED_ROW',
    search=(44, 84, 84, 572),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(54, 97, 70, 118), color=(188, 189, 193)
            # source='~q_log1_01.webp'
        ),
    )
)
# 追踪目标 of the quest selected on tab 长路余音
QUEST_TRACK_TARGET = Asset(
    path=_path_, name='QUEST_TRACK_TARGET',
    button=(974, 498, 1184, 535),
    template=lambda: (
        Template(
            area=(1040, 504, 1118, 528), color=(107, 108, 109)
            # source='~menu_quest_log_tab3.webp'
        ),
        Template(
            lang='jp', area=(1029, 503, 1161, 528), color=(91, 91, 93)
            # source='~jp_quest_untracked.webp'
        ),
    )
)
