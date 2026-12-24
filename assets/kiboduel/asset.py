from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/kiboduel'

# The duel map shows 弗利斯城邦, its emblem at the bottom right opens the list of areas
DUEL_AREA_FLORIS = Asset(
    path=_path_, name='DUEL_AREA_FLORIS',
    search=(1175, 602, 1245, 665),
    similarity=0.75,
    template=lambda: (
        Template(
            area=(1185, 612, 1235, 655), color=(164, 164, 138)
            # source='~f1_map2_closed.webp'
        ),
    )
)
# 弗利斯城邦 in the list of areas of the duel map
DUEL_AREA_FLORIS_GOTO = Asset(
    path=_path_, name='DUEL_AREA_FLORIS_GOTO',
    search=(1135, 40, 1220, 700),
    similarity=0.75,
    template=lambda: (
        Template(
            area=(1150, 222, 1200, 266), color=(166, 165, 139)
            # source='~f1_area2.webp'
        ),
    )
)
# The duel map shows 新芽山谷, its emblem at the bottom right opens the list of areas
DUEL_AREA_SPROUT = Asset(
    path=_path_, name='DUEL_AREA_SPROUT',
    search=(1175, 602, 1245, 665),
    similarity=0.75,
    template=lambda: (
        Template(
            area=(1185, 612, 1235, 655), color=(143, 170, 165)
            # source='~f1_area_sprout.webp'
        ),
    )
)
# 新芽山谷 in the list of areas of the duel map
DUEL_AREA_SPROUT_GOTO = Asset(
    path=_path_, name='DUEL_AREA_SPROUT_GOTO',
    search=(1135, 40, 1220, 700),
    similarity=0.75,
    template=lambda: (
        Template(
            area=(1150, 68, 1200, 112), color=(146, 171, 166)
            # source='~f1_area2.webp'
        ),
    )
)
# The duel map shows 夏露露村, its emblem at the bottom right opens the list of areas
DUEL_AREA_VILLAGE = Asset(
    path=_path_, name='DUEL_AREA_VILLAGE',
    search=(1175, 602, 1245, 665),
    similarity=0.75,
    template=lambda: (
        Template(
            area=(1185, 612, 1235, 655), color=(153, 157, 111)
            # source='~f1_area_shalulu.webp'
        ),
    )
)
# 夏露露村 in the list of areas of the duel map
DUEL_AREA_VILLAGE_GOTO = Asset(
    path=_path_, name='DUEL_AREA_VILLAGE_GOTO',
    search=(1135, 40, 1220, 700),
    similarity=0.75,
    template=lambda: (
        Template(
            area=(1150, 384, 1200, 428), color=(158, 159, 116)
            # source='~f1_area2.webp'
        ),
    )
)
# The padlock of the duel auto battle, locked below the region level III
DUEL_AUTO_LOCKED = Asset(
    path=_path_, name='DUEL_AUTO_LOCKED',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1187, 22, 1215, 52), color=(64, 61, 61)
            # source='~k11_battle_full.webp'
        ),
    )
)
# The minus at the upper right of a kibo card of the box that is in the duel team
DUEL_CARD_IN = Asset(
    path=_path_, name='DUEL_CARD_IN',
    search=(28, 90, 425, 640),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(105, 99, 128, 121), color=(225, 216, 206)
            # source='~k02_editor.webp'
        ),
    )
)
# Title 奇波对决中心 (tabs 地区挑战 / 多人对决)
DUEL_CENTER_CHECK = Asset(
    path=_path_, name='DUEL_CENTER_CHECK',
    template=lambda: (
        Template(
            area=(80, 27, 205, 51), color=(173, 171, 190)
            # source='~c02_center.webp'
        ),
        Template(
            lang='jp', area=(79, 29, 289, 47), color=(171, 167, 187)
            # source='~jp_duel_center.webp'
        ),
    )
)
# Title 奇波对决 of the duel prep page and of its team editor
DUEL_CHECK = Asset(
    path=_path_, name='DUEL_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(78, 28, 163, 51), color=(116, 103, 110)
            # source='~k08_saved.webp'
        ),
        Template(
            lang='jp', area=(74, 26, 207, 54), color=(78, 58, 69)
            # source='~jp_duel_prep.webp'
        ),
    )
)
# DUEL DEFEAT, the result page of a lost or given up duel
DUEL_DEFEAT = Asset(
    path=_path_, name='DUEL_DEFEAT',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(449, 139, 829, 173), color=(58, 66, 73)
            # source='~k14_after_exit.webp'
        ),
    )
)
# 阵容编辑 at the bottom right of the duel prep page, opens the team editor
DUEL_EDIT = Asset(
    path=_path_, name='DUEL_EDIT',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1193, 652, 1252, 702), color=(117, 118, 130)
            # source='~k08_saved.webp'
        ),
        Template(
            lang='jp', area=(1190, 648, 1256, 704), color=(110, 111, 131)
            # source='~jp_duel_prep.webp'
        ),
    )
)
# The X of 放弃 / 諦める on the question 是否保存和应用当前设置？ of the duel team editor. The other button saves
DUEL_EDITOR_GIVE_UP = Asset(
    path=_path_, name='DUEL_EDITOR_GIVE_UP',
    button=(600, 450, 680, 474),
    template=lambda: (
        Template(
            area=(546, 449, 575, 477), color=(98, 97, 97)
            # source='~jp_deck_question.webp'
        ),
    )
)
# 保存修改 of the duel team editor
DUEL_EDITOR_SAVE = Asset(
    path=_path_, name='DUEL_EDITOR_SAVE',
    button=(978, 660, 1255, 694),
    template=lambda: (
        Template(
            area=(1081, 668, 1150, 686), color=(119, 120, 122)
            # source='~k07_dragged2.webp'
        ),
        Template(
            lang='jp', area=(1066, 662, 1164, 692), color=(91, 93, 95)
            # source='~jp_duel_editor.webp'
        ),
    )
)
# 退出挑战 of the duel result page, back to the world
DUEL_EXIT = Asset(
    path=_path_, name='DUEL_EXIT',
    button=(370, 560, 645, 594),
    template=lambda: (
        Template(
            area=(474, 567, 538, 584), color=(129, 130, 131)
            # source='~k14_after_exit.webp'
        ),
        Template(
            lang='jp', area=(458, 560, 551, 590), color=(90, 92, 94)
            # source='~jp_ac_68efe770.webp'
        ),
    )
)
# 选择首发奇波 under the cards before a duel, the first kibo is the one tapped (10 s countdown)
DUEL_FIRST = Asset(
    path=_path_, name='DUEL_FIRST',
    template=lambda: (
        Template(
            area=(590, 661, 690, 680), color=(122, 123, 125)
            # source='~b07_pre.webp'
        ),
        Template(
            lang='jp', area=(583, 661, 696, 680), color=(123, 125, 126)
            # source='~jp_duel_first.webp'
        ),
    )
)
# 是否放弃对决？ of the dialog the pause button opens
DUEL_FORFEIT_CHECK = Asset(
    path=_path_, name='DUEL_FORFEIT_CHECK',
    template=lambda: (
        Template(
            area=(581, 347, 687, 366), color=(180, 184, 184)
            # source='~k12_pause.webp'
        ),
        Template(
            lang='jp', area=(546, 344, 728, 370), color=(201, 203, 203)
            # source='~jp_duel_forfeit.webp'
        ),
    )
)
# 放弃对决, the right button of the dialog 是否放弃对决？
DUEL_FORFEIT_CONFIRM = Asset(
    path=_path_, name='DUEL_FORFEIT_CONFIRM',
    button=(765, 447, 990, 477),
    template=lambda: (
        Template(
            area=(852, 452, 924, 471), color=(118, 120, 120)
            # source='~k12_pause.webp'
        ),
        Template(
            lang='jp', area=(812, 448, 962, 474), color=(101, 103, 101)
            # source='~jp_duel_forfeit.webp'
        ),
    )
)
# Card 奇波对决中心 of the 委托 tab 星协集会
DUEL_GOTO_CENTER = Asset(
    path=_path_, name='DUEL_GOTO_CENTER',
    template=lambda: (
        Template(
            area=(830, 142, 948, 162), color=(214, 217, 210)
            # source='~c01_star.webp'
        ),
    )
)
# 推荐训练家 of the card of 地区挑战, opens the duel map with the next duelist to beat
DUEL_GOTO_MAP = Asset(
    path=_path_, name='DUEL_GOTO_MAP',
    button=(700, 200, 1190, 590),
    template=lambda: (
        Template(
            area=(1071, 565, 1189, 588), color=(173, 187, 213)
            # source='~c02_center.webp'
        ),
        Template(
            lang='jp', area=(1096, 562, 1189, 588), color=(156, 173, 205)
            # source='~jp_duel_center.webp'
        ),
    )
)
# Head of the white arrow of the guide over the card to drag
DUEL_GUIDE_ARROW = Asset(
    path=_path_, name='DUEL_GUIDE_ARROW',
    search=(240, 400, 1060, 520),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(393, 445, 414, 464), color=(202, 176, 159)
            # source='~g17_b5.webp'
        ),
        Template(
            frame=2, area=(454, 424, 475, 443), color=(214, 186, 165)
            # source='~jp_duel_guide_drag.webp'
        ),
    )
)
# 请拖拽奇波至部署区域进行奇波部署, the guide of a duel lesson asking to drag the card its arrow points at
DUEL_GUIDE_DRAG = Asset(
    path=_path_, name='DUEL_GUIDE_DRAG',
    template=lambda: (
        Template(
            area=(478, 166, 798, 190), color=(155, 178, 212)
            # source='~g17_b5.webp'
        ),
        Template(
            lang='jp', area=(407, 165, 864, 189), color=(135, 153, 180)
            # source='~jp_duel_guide_drag.webp'
        ),
    )
)
# 点击选择首发奇波, the guide of a duel lesson pointing at 选择首发奇波
DUEL_GUIDE_FIRST = Asset(
    path=_path_, name='DUEL_GUIDE_FIRST',
    template=lambda: (
        Template(
            area=(576, 566, 704, 586), color=(209, 217, 228)
            # source='~g17_o06.webp'
        ),
        Template(
            lang='jp', area=(527, 546, 752, 566), color=(190, 199, 209)
            # source='~jp_duel_guide_first.webp'
        ),
    )
)
# Blue chevron at the bottom right of a guide bubble of a duel lesson (入门训练), a press goes on
DUEL_GUIDE_NEXT = Asset(
    path=_path_, name='DUEL_GUIDE_NEXT',
    search=(400, 250, 1100, 480),
    template=lambda: (
        Template(
            area=(744, 366, 784, 394), color=(233, 233, 235)
            # source='~g17_l1_mid.webp'
        ),
        Template(
            frame=2, area=(760, 372, 781, 390), color=(224, 230, 233)
            # source='~jp_duel_guide_next.webp'
        ),
    )
)
# キボ入れ替えを押してください, the guide of a duel lesson pointing at the kibo on the field to replace (JP 12-18; its CN text not seen yet)
DUEL_GUIDE_REPLACE = Asset(
    path=_path_, name='DUEL_GUIDE_REPLACE',
    search=(200, 300, 1080, 460),
    template=lambda: (
        Template(
            lang='jp', area=(385, 378, 610, 396), color=(190, 197, 205)
            # source='~jp_duel_guide_replace.webp'
        ),
    )
)
# The arrows between the two levels of the page 新芽山谷Ⅳ 等级提升, after the quest of a region level of the kibo duels. No text: CN and JP. A tap on the blank area closes it
DUEL_LEVEL_UP = Asset(
    path=_path_, name='DUEL_LEVEL_UP',
    search=(800, 400, 980, 448),
    template=lambda: (
        Template(
            area=(871, 408, 906, 440), color=(224, 228, 236)
            # source='~q_page1_115.webp'
        ),
    )
)
# Title 奇波对决 with its compass icon of the duel map (the map shows through it, luma only; the big map has the same icon with 冒险地图)
DUEL_MAP_CHECK = Asset(
    path=_path_, name='DUEL_MAP_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(41, 24, 162, 50), color=(97, 130, 139)
            # source='~c03_map.webp'
        ),
        Template(
            frame=2, area=(41, 24, 162, 50), color=(182, 188, 168)
            # source='~d2_now4.webp'
        ),
        Template(
            lang='jp', area=(41, 26, 206, 52), color=(78, 120, 119)
            # source='~jp_duel_map.webp'
        ),
    )
)
# 奇波对决 map tutorial (first visit): 请取消选择这位对决者, the bubble right of the selected duelist; only a tap on that duelist goes on
DUEL_MAP_GUIDE_DESELECT = Asset(
    path=_path_, name='DUEL_MAP_GUIDE_DESELECT',
    search=(300, 90, 560, 440),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(346, 130, 508, 152), color=(188, 197, 205)
            # source='~map_guide_deselect.webp'
        ),
    )
)
# Green check right of the level of a duelist of the duel map list, the duelist is beaten
DUEL_MAP_WON = Asset(
    path=_path_, name='DUEL_MAP_WON',
    search=(200, 105, 285, 420),
    template=lambda: (
        Template(
            area=(252, 121, 276, 139), color=(188, 184, 165)
            # source='~c03_map.webp'
        ),
    )
)
# Pause II at the top right of a duel, opens the dialog 放弃对决
DUEL_PAUSE = Asset(
    path=_path_, name='DUEL_PAUSE',
    button=(1230, 18, 1270, 58),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1236, 22, 1264, 52), color=(96, 83, 94)
            # source='~k11_battle_full.webp'
        ),
    )
)
# Title 地区等级 of the region level panel of the duel map
DUEL_REGION_CHECK = Asset(
    path=_path_, name='DUEL_REGION_CHECK',
    template=lambda: (
        Template(
            area=(978, 57, 1075, 80), color=(185, 181, 176)
            # source='~d3_region.webp'
        ),
    )
)
# 领取, the yellow button of the region level panel once the level is reached (尚未达成 before)
DUEL_REGION_CLAIM = Asset(
    path=_path_, name='DUEL_REGION_CLAIM',
    template=lambda: (
        Template(
            area=(1003, 655, 1048, 676), color=(187, 160, 83)
            # source='~d3_region.webp'
        ),
    )
)
# Red dot on the region level emblem of the duel map (no duelist selected), a level reward to claim; the emblem opens 地区等级
DUEL_REGION_DOT = Asset(
    path=_path_, name='DUEL_REGION_DOT',
    button=(1150, 105, 1235, 195),
    template=lambda: (
        Template(
            area=(1223, 93, 1238, 108), color=(181, 127, 113)
            # source='~d3_map_closed.webp'
        ),
    )
)
# A bright diamond of the own bar of a duel, one per kibo card still in hand
DUEL_RESERVE = Asset(
    path=_path_, name='DUEL_RESERVE',
    search=(190, 50, 600, 90),
    template=lambda: (
        Template(
            area=(284, 58, 306, 80), color=(100, 137, 175)
            # source='~b02_now.webp'
        ),
    )
)
# A dim diamond of the own bar of a duel, one per kibo defeated
DUEL_RESERVE_DEAD = Asset(
    path=_path_, name='DUEL_RESERVE_DEAD',
    search=(190, 50, 600, 90),
    template=lambda: (
        Template(
            area=(497, 58, 519, 80), color=(85, 96, 121)
            # source='~b07_070.webp'
        ),
    )
)
# 重新挑战 of the defeat page, the same duel again without walking
DUEL_RETRY = Asset(
    path=_path_, name='DUEL_RETRY',
    template=lambda: (
        Template(
            area=(818, 568, 882, 585), color=(189, 162, 84)
            # source='~b05_result.webp'
        ),
        Template(
            lang='jp', area=(824, 567, 875, 585), color=(184, 157, 80)
            # source='~jp_duel_defeat.webp'
        ),
    )
)
# The icon of an interaction row 奇波对决·<name> on the world HUD, the rows are in one column.
# 0.75 while the row fades in, 0.6 at most elsewhere
DUEL_ROW = Asset(
    path=_path_, name='DUEL_ROW',
    search=(738, 110, 780, 620),
    match=Template.match_template_luma,
    similarity=0.7,
    template=lambda: (
        Template(
            area=(746, 352, 770, 378), color=(172, 183, 206)
            # source='~world_duelist.webp'
        ),
    )
)
# The + of an empty slot of the duel team in the editor
DUEL_SLOT_EMPTY = Asset(
    path=_path_, name='DUEL_SLOT_EMPTY',
    search=(715, 150, 1262, 585),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1039, 460, 1076, 498), color=(188, 187, 206)
            # source='~k02_editor.webp'
        ),
    )
)
# 开始对决, the yellow button of the prep page once the team has 8 kibo (编成8只奇波开启对决 before)
DUEL_START = Asset(
    path=_path_, name='DUEL_START',
    button=(505, 664, 782, 698),
    template=lambda: (
        Template(
            area=(606, 668, 680, 691), color=(213, 183, 95)
            # source='~k08_saved.webp'
        ),
        Template(
            lang='jp', area=(598, 666, 684, 692), color=(218, 189, 98)
            # source='~jp_duel_start.webp'
        ),
    )
)
# Duel prep bottom button text 编成8只奇波开启对决 when squad has < 8 kibo
DUEL_TEAM_SHORT = Asset(
    path=_path_, name='DUEL_TEAM_SHORT',
    search=(480, 660, 800, 700),
    template=lambda: (
        Template(
            area=(578, 671, 706, 690), color=(154, 178, 214)
            # source='~prep_team_short.webp'
        ),
        Template(
            lang='jp', area=(506, 670, 774, 694), color=(158, 181, 215)
            # source='~jp_duel_prep.webp'
        ),
    )
)
# DUEL VICTORY, the result page of a won duel
DUEL_VICTORY = Asset(
    path=_path_, name='DUEL_VICTORY',
    template=lambda: (
        Template(
            area=(820, 55, 1125, 100), color=(130, 137, 125)
            # source='~b08_now.webp'
        ),
        Template(
            frame=2, area=(820, 55, 1125, 100), color=(166, 135, 91)
            # source='~g17_l1_done.webp'
        ),
    )
)
# 退出挑战 of the victory page, back to the world
DUEL_VICTORY_EXIT = Asset(
    path=_path_, name='DUEL_VICTORY_EXIT',
    search=(900, 640, 1220, 700),
    template=lambda: (
        Template(
            area=(1088, 660, 1146, 678), color=(109, 110, 112)
            # source='~b08_now.webp'
        ),
        Template(
            frame=2, area=(994, 660, 1052, 678), color=(135, 134, 137)
            # source='~g17_l1_done.webp'
        ),
        Template(
            lang='jp', area=(972, 658, 1072, 678), color=(137, 136, 137)
            # source='~jp_duel_victory.webp'
        ),
        Template(
            lang='jp', frame=2, area=(1079, 657, 1155, 676), color=(106, 107, 109)
            # source='~jp_duel_victory2.webp'
        ),
    )
)
# The chest of 入门训练 glowing gold, its reward can be claimed
LESSON_CHEST = Asset(
    path=_path_, name='LESSON_CHEST',
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(34, 546, 92, 600), color=(237, 217, 168)
            # source='~g17_final_tab.webp'
        ),
        Template(
            frame=2, area=(34, 546, 92, 600), color=(237, 217, 168)
            # source='~g17_tab_after.webp'
        ),
    )
)
# CLEAR badge under the name of a duel lesson cleared
LESSON_CLEAR = Asset(
    path=_path_, name='LESSON_CLEAR',
    search=(180, 505, 1120, 565),
    template=lambda: (
        Template(
            area=(296, 520, 340, 545), color=(239, 210, 161)
            # source='~g17_final_tab.webp'
        ),
        Template(
            frame=2, area=(300, 526, 342, 549), color=(238, 208, 160)
            # source='~jp_lesson_tab_two.webp'
        ),
    )
)
# 属性克制, name of the second duel lesson
LESSON_ELEMENT = Asset(
    path=_path_, name='LESSON_ELEMENT',
    search=(180, 470, 1120, 520),
    template=lambda: (
        Template(
            area=(426, 487, 487, 503), color=(186, 181, 173)
            # source='~g17_duel_tab.webp'
        ),
        Template(
            lang='jp', area=(426, 485, 484, 501), color=(200, 186, 178)
            # source='~jp_training_kibo.webp'
        ),
    )
)
# 入场技, name of the third duel lesson
LESSON_ENTRY = Asset(
    path=_path_, name='LESSON_ENTRY',
    search=(180, 470, 1120, 520),
    template=lambda: (
        Template(
            area=(575, 487, 622, 503), color=(196, 192, 185)
            # source='~g17_duel_tab.webp'
        ),
        Template(
            lang='jp', area=(562, 485, 630, 502), color=(209, 199, 191)
            # source='~jp_training_kibo.webp'
        ),
    )
)
# 星脉共鸣, name of the fourth duel lesson
LESSON_RESONANCE = Asset(
    path=_path_, name='LESSON_RESONANCE',
    search=(180, 470, 1120, 520),
    template=lambda: (
        Template(
            area=(711, 487, 774, 503), color=(189, 184, 178)
            # source='~g17_duel_tab.webp'
        ),
        Template(
            lang='jp', area=(712, 485, 768, 501), color=(196, 183, 174)
            # source='~jp_training_kibo.webp'
        ),
    )
)
# 奇波定位, name of the first duel lesson of 入门训练
LESSON_ROLE = Asset(
    path=_path_, name='LESSON_ROLE',
    search=(180, 470, 1120, 520),
    template=lambda: (
        Template(
            area=(283, 487, 344, 503), color=(190, 186, 179)
            # source='~g17_duel_tab.webp'
        ),
        Template(
            lang='jp', area=(270, 485, 350, 501), color=(218, 210, 201)
            # source='~jp_training_kibo.webp'
        ),
    )
)
# 奇波对决训练, the tab of 入门训练 with the 4 duel lessons
LESSON_TAB = Asset(
    path=_path_, name='LESSON_TAB',
    template=lambda: (
        Template(
            area=(876, 669, 992, 689), color=(189, 189, 181)
            # source='~g17_train.webp'
        ),
        Template(
            lang='jp', area=(872, 666, 992, 689), color=(217, 217, 210)
            # source='~jp_training_hero.webp'
        ),
    )
)
