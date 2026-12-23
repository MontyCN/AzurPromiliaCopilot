from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/grow/gear'

# 装备强化, the level-up page of a piece of gear: the title
GEAR_ENHANCE_CHECK = Asset(
    path=_path_, name='GEAR_ENHANCE_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(76, 27, 163, 52), color=(162, 163, 165)
            # source='~v43_armor_enhance.webp'
        ),
        Template(
            lang='jp', area=(71, 22, 168, 54), color=(165, 168, 169)
            # source='~jp_gear_enhance.webp'
        ),
    )
)
# 装备强化: the text 强化 on the yellow button
GEAR_ENHANCE_CONFIRM = Asset(
    path=_path_, name='GEAR_ENHANCE_CONFIRM',
    button=(990, 600, 1215, 645),
    template=lambda: (
        Template(
            area=(1078, 610, 1122, 636), color=(200, 170, 88)
            # source='~v43_armor_enhance.webp'
        ),
        Template(
            lang='jp', area=(1074, 606, 1127, 638), color=(211, 180, 94)
            # source='~jp_gear_enhance.webp'
        ),
    )
)
# Characters, tab 装备: the text 一键装备 on the yellow button (equips the best gear and 灵子 of the bag)
GEAR_ONE_KEY = Asset(
    path=_path_, name='GEAR_ONE_KEY',
    button=(1043, 535, 1212, 567),
    template=lambda: (
        Template(
            area=(1076, 543, 1134, 563), color=(226, 197, 102)
            # source='~v28_moyin_before.webp'
        ),
        Template(
            lang='jp', area=(1094, 541, 1159, 564), color=(216, 186, 96)
            # source='~jp_gear_tab.webp'
        ),
    )
)
# 装备强化: 快速强化 not ticked (an empty circle)
GEAR_QUICK_OFF = Asset(
    path=_path_, name='GEAR_QUICK_OFF',
    template=lambda: (
        Template(
            area=(1124, 447, 1218, 469), color=(219, 219, 217)
            # source='~v43_armor_enhance.webp'
        ),
        Template(
            lang='jp', area=(1090, 446, 1114, 468), color=(232, 232, 230)
            # source='~jp_gear_enhance.webp'
        ),
    )
)
# 装备强化: 快速强化 ticked (an orange check)
GEAR_QUICK_ON = Asset(
    path=_path_, name='GEAR_QUICK_ON',
    template=lambda: (
        Template(
            area=(1124, 447, 1218, 469), color=(245, 229, 207)
            # source='~v44_quick_enhance.webp'
        ),
        Template(
            lang='jp', area=(1090, 446, 1114, 468), color=(247, 236, 221)
            # source='~jp_gear_quick_on.webp'
        ),
    )
)
# The confirm of 一键赐予: 取消
STAR_CANCEL = Asset(
    path=_path_, name='STAR_CANCEL',
    button=(742, 603, 898, 635),
    template=lambda: (
        Template(
            area=(804, 610, 836, 629), color=(107, 108, 109)
            # source='~r01_after_error.webp'
        ),
        Template(
            lang='jp', area=(749, 607, 859, 632), color=(83, 83, 84)
            # source='~jp_star_confirm.webp'
        ),
    )
)
# The confirm of 一键赐予: its button 一键赐予
STAR_CONFIRM = Asset(
    path=_path_, name='STAR_CONFIRM',
    button=(962, 603, 1160, 635),
    template=lambda: (
        Template(
            area=(1030, 609, 1092, 629), color=(95, 97, 96)
            # source='~r01_after_error.webp'
        ),
        Template(
            lang='jp', area=(1028, 605, 1093, 630), color=(88, 90, 89)
            # source='~jp_star_confirm.webp'
        ),
    )
)
# The confirm of 一键赐予: 完成星赐将消耗以下道具，是否进行一键星赐 (the runes, their effect and the cost)
STAR_CONFIRM_CHECK = Asset(
    path=_path_, name='STAR_CONFIRM_CHECK',
    template=lambda: (
        Template(
            area=(505, 184, 700, 202), color=(203, 204, 205)
            # source='~r01_after_error.webp'
        ),
        Template(
            lang='jp', area=(500, 173, 761, 195), color=(216, 217, 217)
            # source='~jp_star_confirm.webp'
        ),
    )
)
# Characters, tab 星赐: the text 一键赐予 on the yellow button (gives every rune that can be given)
STAR_ONE_KEY = Asset(
    path=_path_, name='STAR_ONE_KEY',
    button=(1013, 585, 1225, 622),
    template=lambda: (
        Template(
            area=(1082, 593, 1160, 614), color=(211, 182, 94)
            # source='~v50_star_current.webp'
        ),
        Template(
            lang='jp', area=(1078, 590, 1158, 616), color=(215, 186, 96)
            # source='~jp_star_char2.webp'
        ),
    )
)
# 星赐: the 临阶度 over the runes, white over the scene: matched by its white shape (match_template_white), CN and JP alike
STAR_RANK_1 = Asset(
    path=_path_, name='STAR_RANK_1',
    template=lambda: (
        Template(
            area=(878, 77, 942, 105), color=(63, 96, 88)
            # source='~star_rank_ready.webp'
        ),
    )
)
STAR_RANK_10 = Asset(
    path=_path_, name='STAR_RANK_10',
    template=lambda: (
        Template(
            area=(864, 77, 956, 105), color=(197, 171, 147)
            # source='~star_rank_preview_10.webp'
        ),
    )
)
STAR_RANK_11 = Asset(
    path=_path_, name='STAR_RANK_11',
    template=lambda: (
        Template(
            area=(864, 77, 956, 105), color=(200, 175, 154)
            # source='~star_rank_preview_11.webp'
        ),
    )
)
STAR_RANK_12 = Asset(
    path=_path_, name='STAR_RANK_12',
    template=lambda: (
        Template(
            area=(864, 77, 956, 105), color=(203, 180, 160)
            # source='~star_rank_preview_12.webp'
        ),
    )
)
STAR_RANK_2 = Asset(
    path=_path_, name='STAR_RANK_2',
    template=lambda: (
        Template(
            area=(878, 77, 942, 105), color=(82, 109, 130)
            # source='~star_rank_reward.webp'
        ),
    )
)
STAR_RANK_3 = Asset(
    path=_path_, name='STAR_RANK_3',
    template=lambda: (
        Template(
            area=(878, 77, 942, 105), color=(196, 177, 161)
            # source='~star_tab.webp'
        ),
    )
)
STAR_RANK_4 = Asset(
    path=_path_, name='STAR_RANK_4',
    template=lambda: (
        Template(
            area=(878, 77, 942, 105), color=(115, 121, 140)
            # source='~star_tab_partial.webp'
        ),
    )
)
STAR_RANK_5 = Asset(
    path=_path_, name='STAR_RANK_5',
    template=lambda: (
        Template(
            area=(878, 77, 942, 105), color=(102, 146, 214)
            # source='~star_tab_full.webp'
        ),
    )
)
STAR_RANK_6 = Asset(
    path=_path_, name='STAR_RANK_6',
    template=lambda: (
        Template(
            area=(864, 77, 956, 105), color=(200, 177, 155)
            # source='~star_rank_preview_6.webp'
        ),
    )
)
STAR_RANK_7 = Asset(
    path=_path_, name='STAR_RANK_7',
    template=lambda: (
        Template(
            area=(864, 77, 956, 105), color=(204, 182, 162)
            # source='~star_rank_preview_7.webp'
        ),
    )
)
STAR_RANK_8 = Asset(
    path=_path_, name='STAR_RANK_8',
    template=lambda: (
        Template(
            area=(864, 77, 956, 105), color=(205, 184, 166)
            # source='~star_rank_preview_8.webp'
        ),
    )
)
STAR_RANK_9 = Asset(
    path=_path_, name='STAR_RANK_9',
    template=lambda: (
        Template(
            area=(864, 77, 956, 105), color=(200, 175, 154)
            # source='~star_rank_preview_9.webp'
        ),
    )
)
STAR_RANK_UP = Asset(
    path=_path_, name='STAR_RANK_UP',
    button=(1013, 585, 1225, 622),
    template=lambda: (
        Template(
            area=(1097, 592, 1139, 614), color=(211, 181, 93)
            # source='~200311_star_lan_before.webp'
        ),
    )
)
STAR_RANK_UP_CANCEL = Asset(
    path=_path_, name='STAR_RANK_UP_CANCEL',
    template=lambda: (
        Template(
            area=(1154, 213, 1178, 236), color=(86, 86, 90)
            # source='~200406_rankup_dialog_2.webp'
        ),
    )
)
STAR_RANK_UP_CHECK = Asset(
    path=_path_, name='STAR_RANK_UP_CHECK',
    template=lambda: (
        Template(
            area=(167, 232, 246, 254), color=(168, 173, 175)
            # source='~200406_rankup_dialog_2.webp'
        ),
    )
)
STAR_RANK_UP_CONFIRM = Asset(
    path=_path_, name='STAR_RANK_UP_CONFIRM',
    button=(965, 522, 1140, 544),
    template=lambda: (
        Template(
            area=(1034, 522, 1072, 543), color=(108, 110, 112)
            # source='~200406_rankup_dialog_2.webp'
        ),
    )
)
# The result of 一键赐予: LEVEL UP of the rune, 技能提升 / 属性提升, closed by a tap below
STAR_RESULT = Asset(
    path=_path_, name='STAR_RESULT',
    template=lambda: (
        Template(
            area=(606, 300, 674, 320), color=(188, 189, 192)
            # source='~r04_stuck3.webp'
        ),
        Template(
            lang='jp', area=(596, 186, 684, 206), color=(81, 158, 183)
            # source='~jp_star_result.webp'
        ),
        Template(
            frame=2, area=(606, 299, 674, 318), color=(189, 190, 192)
            # source='~200426_rankup_result_3.webp'
        ),
    )
)
STAR_REWARD_READY = Asset(
    path=_path_, name='STAR_REWARD_READY',
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(693, 593, 746, 612), color=(217, 193, 135)
            # source='~200453_star_lan_II.webp'
        ),
    )
)
# Characters: the tab 星赐 selected, a white pill
STAR_TAB_ON = Asset(
    path=_path_, name='STAR_TAB_ON',
    template=lambda: (
        Template(
            area=(238, 660, 300, 684), color=(217, 221, 226)
            # source='~v50_star_current.webp'
        ),
        Template(
            lang='jp', area=(245, 660, 308, 685), color=(218, 222, 226)
            # source='~ch_star.webp'
        ),
    )
)
