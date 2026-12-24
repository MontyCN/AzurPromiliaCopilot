from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/explore'

# 探索度 sub-region panel fixed category header (奇波解谜 / 探索挑战)
EXPLORE_PANEL_CHECK = Asset(
    path=_path_, name='EXPLORE_PANEL_CHECK',
    search=(795, 200, 1000, 245),
    template=lambda: (
        Template(
            area=(808, 212, 986, 233), color=(222, 219, 210)
            # source='~c1_explore.webp'
        ),
        Template(
            lang='jp', area=(797, 211, 880, 231), color=(217, 213, 204)
            # source='~jp_explore.webp'
        ),
    )
)
# Top of a shaded barrel above the fence at dusk
MG_BOWLING_DUSK_RIM = Asset(
    path=_path_, name='MG_BOWLING_DUSK_RIM',
    search=(80, 250, 1230, 480),
    match=Template.match_template_luma,
    similarity=0.83,
    template=lambda: (
        Template(
            area=(634, 316, 680, 344), color=(73, 85, 89)
            # source='~bowling_dusk_masked.webp'
        ),
    )
)
# Top of a shaded barrel partially obscured by tall grass
MG_BOWLING_GRASS_RIM = Asset(
    path=_path_, name='MG_BOWLING_GRASS_RIM',
    search=(80, 250, 1230, 480),
    match=Template.match_template_luma,
    similarity=0.83,
    template=lambda: (
        Template(
            area=(422, 318, 466, 348), color=(55, 68, 73)
            # source='~bowling_grass_masked.webp'
        ),
    )
)
# T19 abandon challenge button in the rolling armadillo dialog
MG_BOWLING_LEAVE = Asset(
    path=_path_, name='MG_BOWLING_LEAVE',
    search=(838, 435, 948, 488),
    button=(840, 452, 933, 471),
    match=Template.match_template_luma,
    similarity=0.9,
    template=lambda: (
        Template(
            area=(848, 447, 932, 476), color=(94, 96, 96)
            # source='~bowling_leave_masked.webp'
        ),
    )
)
# T19 challenge dialog title after pressing the exit icon
MG_BOWLING_LEAVE_CHECK = Asset(
    path=_path_, name='MG_BOWLING_LEAVE_CHECK',
    search=(291, 255, 381, 296),
    match=Template.match_template_luma,
    similarity=0.9,
    template=lambda: (
        Template(
            area=(302, 263, 372, 286), color=(191, 195, 195)
            # source='~bowling_leave_masked.webp'
        ),
    )
)
# Rolling armadillo transformation control
MG_BOWLING_ROLL = Asset(
    path=_path_, name='MG_BOWLING_ROLL',
    search=(1080, 535, 1230, 684),
    match=Template.match_template_color,
    similarity=0.8,
    template=lambda: (
        Template(
            area=(1100, 557, 1210, 665), color=(245, 192, 162)
            # source='~bowling_masked.webp'
        ),
    )
)
# Upper half of a barrel by day from the launch, 15.2 m from the camera (bowling_view.py scales it)
MG_BOWLING_TOP_DAY = Asset(
    path=_path_, name='MG_BOWLING_TOP_DAY',
    search=(40, 230, 1240, 520),
    match=Template.match_template_luma,
    similarity=0.42,
    template=lambda: (
        Template(
            area=(627, 324, 674, 351), color=(148, 140, 107)
            # source='~bowling_top_day_masked.webp'
        ),
    )
)
# The same barrel by night
MG_BOWLING_TOP_NIGHT = Asset(
    path=_path_, name='MG_BOWLING_TOP_NIGHT',
    search=(40, 230, 1240, 520),
    match=Template.match_template_luma,
    similarity=0.42,
    template=lambda: (
        Template(
            area=(611, 324, 658, 351), color=(67, 86, 95)
            # source='~bowling_top_night_masked.webp'
        ),
    )
)
# 挑战目标 top-left HUD header during an active open-world challenge
MG_CHALLENGE_CHECK = Asset(
    path=_path_, name='MG_CHALLENGE_CHECK',
    search=(16, 86, 120, 128),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(26, 96, 102, 118), color=(125, 155, 173)
            # source='~T19_pl12036_2_ui.webp'
        ),
    )
)
# PL20406 score star on the sunlit bank
MG_CLOUD_BANK_STAR = Asset(
    path=_path_, name='MG_CLOUD_BANK_STAR',
    search=(25, 120, 1255, 563),
    match=Template.match_template_luma,
    similarity=0.8,
    template=lambda: (
        Template(
            area=(524, 228, 542, 246), color=(224, 185, 141)
            # source='~cloud_bank_star_masked.webp'
        ),
    )
)
# T41 target portrait next to the live count
MG_CLOUD_COUNTER = Asset(
    path=_path_, name='MG_CLOUD_COUNTER',
    search=(977, 12, 1084, 116),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(996, 28, 1066, 99), color=(213, 203, 195)
            # source='~cloud_play_masked.webp'
        ),
    )
)
# 咩嗷仔 beside a cloud, never a scoring target
MG_CLOUD_DECOY = Asset(
    path=_path_, name='MG_CLOUD_DECOY',
    search=(838, 398, 1085, 486),
    match=Template.match_template_luma,
    similarity=0.84,
    template=lambda: (
        Template(
            area=(915, 432, 966, 464), color=(168, 159, 144)
            # source='~cloud_decoy_masked.webp'
        ),
    )
)
# PL20406 distant curled horn
MG_CLOUD_DISTANT_HORN = Asset(
    path=_path_, name='MG_CLOUD_DISTANT_HORN',
    search=(697, 376, 814, 472),
    match=Template.match_template_luma,
    similarity=0.93,
    template=lambda: (
        Template(
            area=(739, 406, 766, 430), color=(122, 118, 122)
            # source='~cloud_distant_masked.webp'
        ),
    )
)
# PL20406 distant side view
MG_CLOUD_DISTANT_PROFILE = Asset(
    path=_path_, name='MG_CLOUD_DISTANT_PROFILE',
    search=(975, 320, 1090, 400),
    match=Template.match_template_luma,
    similarity=0.93,
    template=lambda: (
        Template(
            area=(1010, 347, 1030, 371), color=(113, 110, 110)
            # source='~cloud_distant_profile_masked.webp'
        ),
    )
)
# PL20406 tiny distant horn
MG_CLOUD_DISTANT_SMALL = Asset(
    path=_path_, name='MG_CLOUD_DISTANT_SMALL',
    search=(381, 265, 497, 370),
    match=Template.match_template_luma,
    similarity=0.93,
    template=lambda: (
        Template(
            area=(431, 307, 450, 324), color=(108, 103, 99)
            # source='~cloud_distant_small_masked.webp'
        ),
    )
)
# 浮云 curled horn, scaled by the rail camera
MG_CLOUD_HORN = Asset(
    path=_path_, name='MG_CLOUD_HORN',
    search=(575, 275, 714, 401),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(615, 316, 670, 365), color=(195, 172, 158)
            # source='~cloud_features_masked.webp'
        ),
    )
)
# 浮云 face surrounded by wool, frontal view
MG_CLOUD_MUZZLE = Asset(
    path=_path_, name='MG_CLOUD_MUZZLE',
    search=(461, 264, 562, 354),
    match=Template.match_template_luma,
    similarity=0.9,
    template=lambda: (
        Template(
            area=(500, 295, 536, 326), color=(164, 148, 144)
            # source='~cloud_features_masked.webp'
        ),
    )
)
# PL20405 upward-facing ram and woolly tail
MG_CLOUD_OVERHEAD_BACK = Asset(
    path=_path_, name='MG_CLOUD_OVERHEAD_BACK',
    search=(558, 284, 681, 410),
    match=Template.match_template_luma,
    similarity=0.94,
    template=lambda: (
        Template(
            area=(586, 308, 656, 392), color=(124, 116, 110)
            # source='~cloud_overhead_masked.webp'
        ),
    )
)
# PL20405 floating ram from above, facing left
MG_CLOUD_OVERHEAD_LEFT = Asset(
    path=_path_, name='MG_CLOUD_OVERHEAD_LEFT',
    search=(455, 113, 585, 213),
    match=Template.match_template_luma,
    similarity=0.94,
    template=lambda: (
        Template(
            area=(481, 138, 562, 191), color=(106, 99, 100)
            # source='~cloud_overhead_masked.webp'
        ),
    )
)
# PL20405 rear view with both horns
MG_CLOUD_OVERHEAD_REAR = Asset(
    path=_path_, name='MG_CLOUD_OVERHEAD_REAR',
    search=(719, 124, 824, 228),
    match=Template.match_template_luma,
    similarity=0.94,
    template=lambda: (
        Template(
            area=(732, 149, 785, 206), color=(126, 117, 118)
            # source='~cloud_overhead_masked.webp'
        ),
    )
)
# PL20405 floating ram in profile
MG_CLOUD_OVERHEAD_RIGHT = Asset(
    path=_path_, name='MG_CLOUD_OVERHEAD_RIGHT',
    search=(896, 243, 1069, 360),
    match=Template.match_template_luma,
    similarity=0.94,
    template=lambda: (
        Template(
            area=(931, 273, 1037, 335), color=(129, 122, 117)
            # source='~cloud_overhead_masked.webp'
        ),
    )
)
# PL20405 side view against shaded cloud
MG_CLOUD_OVERHEAD_SIDE = Asset(
    path=_path_, name='MG_CLOUD_OVERHEAD_SIDE',
    search=(315, 191, 468, 309),
    match=Template.match_template_luma,
    similarity=0.94,
    template=lambda: (
        Template(
            area=(343, 214, 439, 281), color=(122, 117, 116)
            # source='~cloud_overhead_side_masked.webp'
        ),
    )
)
# PL20405 tail and horn from above
MG_CLOUD_OVERHEAD_TAIL = Asset(
    path=_path_, name='MG_CLOUD_OVERHEAD_TAIL',
    search=(878, 145, 1001, 254),
    match=Template.match_template_luma,
    similarity=0.94,
    template=lambda: (
        Template(
            area=(899, 173, 976, 232), color=(126, 117, 105)
            # source='~cloud_overhead_masked.webp'
        ),
    )
)
# 挑战已暂停
MG_CLOUD_PAUSED = Asset(
    path=_path_, name='MG_CLOUD_PAUSED',
    search=(568, 318, 710, 389),
    match=Template.match_template_luma,
    similarity=0.87,
    template=lambda: (
        Template(
            area=(596, 342, 683, 361), color=(196, 196, 199)
            # source='~cloud_pause_masked.webp'
        ),
    )
)
# 浮云 horn seen edge-on
MG_CLOUD_PROFILE = Asset(
    path=_path_, name='MG_CLOUD_PROFILE',
    search=(589, 381, 698, 481),
    match=Template.match_template_luma,
    similarity=0.87,
    template=lambda: (
        Template(
            area=(631, 428, 660, 462), color=(177, 159, 143)
            # source='~cloud_profile_masked.webp'
        ),
    )
)
# Cloud summary exit, left of the restart button
MG_CLOUD_RESULT_EXIT = Asset(
    path=_path_, name='MG_CLOUD_RESULT_EXIT',
    search=(342, 538, 428, 630),
    button=(425, 570, 540, 596),
    match=Template.match_template_luma,
    similarity=0.87,
    template=lambda: (
        Template(
            area=(363, 555, 409, 611), color=(144, 152, 182)
            # source='~cloud_result_masked.webp'
        ),
    )
)
# 浮云 portrait beside the final fraction
MG_CLOUD_RESULT_FACE = Asset(
    path=_path_, name='MG_CLOUD_RESULT_FACE',
    search=(452, 413, 559, 521),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(478, 431, 546, 503), color=(208, 198, 189)
            # source='~cloud_result_masked.webp'
        ),
    )
)
# Checked gold chest on the completion panels at PL20404 and PL20406
MG_CLOUD_RESULT_GOLD = Asset(
    path=_path_, name='MG_CLOUD_RESULT_GOLD',
    search=(689, 405, 727, 437),
    match=Template.match_template_luma,
    similarity=0.9,
    template=lambda: (
        Template(
            area=(694, 409, 722, 432), color=(132, 160, 119)
            # source='~cloud_gold_masked.webp'
        ),
        Template(
            frame=2, area=(694, 409, 722, 432), color=(172, 183, 122)
            # source='~cloud_river_check_masked.webp'
        ),
    )
)
# PL20404 illuminated rightmost star
MG_CLOUD_RESULT_THREE = Asset(
    path=_path_, name='MG_CLOUD_RESULT_THREE',
    search=(682, 94, 795, 190),
    match=Template.match_template_luma,
    similarity=0.95,
    template=lambda: (
        Template(
            area=(699, 110, 778, 183), color=(159, 145, 93)
            # source='~cloud_gold_masked.webp'
        ),
    )
)
# 继续挑战
MG_CLOUD_RESUME = Asset(
    path=_path_, name='MG_CLOUD_RESUME',
    search=(827, 436, 943, 488),
    match=Template.match_template_luma,
    similarity=0.87,
    template=lambda: (
        Template(
            area=(849, 449, 925, 474), color=(107, 108, 109)
            # source='~cloud_pause_masked.webp'
        ),
    )
)
# Exit icon visible after the count-in
MG_CLOUD_RUNNING = Asset(
    path=_path_, name='MG_CLOUD_RUNNING',
    search=(18, 15, 76, 71),
    match=Template.match_template_luma,
    similarity=0.87,
    template=lambda: (
        Template(
            area=(30, 27, 63, 59), color=(171, 158, 148)
            # source='~cloud_play_masked.webp'
        ),
    )
)
# PL20406 curled horn seen from the side
MG_CLOUD_SIDE_CURL = Asset(
    path=_path_, name='MG_CLOUD_SIDE_CURL',
    search=(44, 335, 299, 515),
    match=Template.match_template_luma,
    similarity=0.9,
    template=lambda: (
        Template(
            area=(82, 408, 131, 452), color=(147, 144, 148)
            # source='~cloud_side_curl_masked.webp'
        ),
    )
)
MG_DRAWER_CHECKED = Asset(
    path=_path_, name='MG_DRAWER_CHECKED',
    search=(820, 269, 865, 470),
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(835, 308, 851, 324), color=(168, 190, 172)
            # source='~drawer_checked_masked.webp'
        ),
    )
)
MG_DRAWER_GOLD = Asset(
    path=_path_, name='MG_DRAWER_GOLD',
    search=(804, 275, 859, 354),
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(818, 316, 848, 340), color=(218, 191, 153)
            # source='~mg_drawer_masked.webp'
        ),
        Template(
            lang='jp', area=(818, 327, 848, 351), color=(210, 188, 148)
            # source='~jp_mg_drawer.webp'
        ),
    )
)
MG_DRAWER_HEADER_JP = Asset(
    path=_path_, name='MG_DRAWER_HEADER_JP',
    search=(780, 240, 960, 400),
    template=lambda: (
        Template(
            lang='jp', area=(800, 292, 870, 316), color=(218, 219, 211)
            # source='~jp_mg_drawer.webp'
        ),
    )
)
MG_DRAWER_SILVER = Asset(
    path=_path_, name='MG_DRAWER_SILVER',
    search=(804, 317, 859, 396),
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(818, 348, 848, 372), color=(174, 175, 185)
            # source='~mg_drawer_masked.webp'
        ),
        Template(
            lang='jp', area=(818, 359, 848, 383), color=(179, 180, 182)
            # source='~jp_mg_drawer.webp'
        ),
    )
)
MG_DRAWER_START = Asset(
    path=_path_, name='MG_DRAWER_START',
    search=(954, 642, 1052, 694),
    button=(948, 651, 1059, 679),
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(978, 655, 1026, 681), color=(102, 103, 105)
            # source='~mg_drawer_masked.webp'
        ),
        Template(
            lang='jp', area=(978, 655, 1026, 681), color=(116, 118, 119)
            # source='~jp_mg_drawer.webp'
        ),
    )
)
# Top-left exit button inside an active open-world minigame HUD
MG_EXIT = Asset(
    path=_path_, name='MG_EXIT',
    search=(16, 16, 68, 68),
    button=(20, 22, 64, 66),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(26, 26, 58, 58), color=(133, 171, 199)
            # source='~T19_pl12036_2_ui.webp'
        ),
    )
)
# 嘟噜回巢 score panel between the two count boxes, unaffected by the grass behind the left HUD
MG_HERD_SCORE_PANEL = Asset(
    path=_path_, name='MG_HERD_SCORE_PANEL',
    search=(600, 80, 680, 180),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(620, 95, 660, 165), color=(204, 189, 174)
            # source='~watch_5816005064.webp'
        ),
    )
)
MG_LINK_RESULT_EXIT = Asset(
    path=_path_, name='MG_LINK_RESULT_EXIT',
    search=(347, 546, 433, 625),
    button=(420, 568, 545, 598),
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(362, 555, 414, 610), color=(164, 166, 192)
            # source='~link_result_masked.webp'
        ),
    )
)
MG_LINK_RESULT_HEADER = Asset(
    path=_path_, name='MG_LINK_RESULT_HEADER',
    search=(548, 172, 735, 221),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(557, 185, 720, 207), color=(113, 129, 140)
            # source='~link_result_masked.webp'
        ),
    )
)
MG_LINK_RESULT_THREE = Asset(
    path=_path_, name='MG_LINK_RESULT_THREE',
    search=(683, 100, 793, 190),
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(699, 112, 775, 181), color=(222, 189, 113)
            # source='~link_result_masked.webp'
        ),
    )
)
MG_MUSIC_BLUE = Asset(
    path=_path_, name='MG_MUSIC_BLUE',
    search=(146, 565, 247, 670),
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(163, 588, 232, 655), color=(166, 211, 250)
            # source='~music_notes_masked.webp'
        ),
    )
)
MG_MUSIC_BLUE_HELD = Asset(
    path=_path_, name='MG_MUSIC_BLUE_HELD',
    search=(146, 565, 247, 670),
    match=Template.match_template_color,
    similarity=0.78,
    template=lambda: (
        Template(
            area=(163, 588, 232, 655), color=(203, 227, 250)
            # source='~music_held_masked.webp'
        ),
    )
)
MG_MUSIC_END = Asset(
    path=_path_, name='MG_MUSIC_END',
    search=(323, 580, 467, 635),
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(350, 590, 445, 620), color=(87, 88, 90)
            # source='~music_pause_masked.webp'
        ),
    )
)
MG_MUSIC_PINK = Asset(
    path=_path_, name='MG_MUSIC_PINK',
    search=(1025, 565, 1128, 670),
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(1042, 588, 1108, 655), color=(251, 191, 211)
            # source='~music_notes_masked.webp'
        ),
    )
)
MG_MUSIC_PINK_HELD = Asset(
    path=_path_, name='MG_MUSIC_PINK_HELD',
    search=(1025, 565, 1128, 670),
    match=Template.match_template_color,
    similarity=0.78,
    template=lambda: (
        Template(
            area=(1042, 588, 1108, 655), color=(250, 217, 228)
            # source='~music_held_masked.webp'
        ),
    )
)
MG_MUSIC_RESULT_CHECK = Asset(
    path=_path_, name='MG_MUSIC_RESULT_CHECK',
    search=(543, 449, 667, 598),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(558, 462, 648, 580), color=(207, 213, 199)
            # source='~music_result_masked.webp'
        ),
    )
)
MG_MUSIC_RESULT_END = Asset(
    path=_path_, name='MG_MUSIC_RESULT_END',
    search=(390, 630, 520, 682),
    button=(352, 642, 550, 667),
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(403, 642, 503, 669), color=(104, 105, 107)
            # source='~music_result_masked.webp'
        ),
    )
)
MG_MUSIC_RESUME = Asset(
    path=_path_, name='MG_MUSIC_RESUME',
    search=(816, 580, 950, 635),
    match=Template.match_template_color,
    template=lambda: (
        Template(
            area=(836, 590, 928, 620), color=(220, 191, 99)
            # source='~music_pause_masked.webp'
        ),
    )
)
# 寻觅潜影 target framed, 发现乌咪了！
MG_PHOTO_FOUND = Asset(
    path=_path_, name='MG_PHOTO_FOUND',
    search=(605, 137, 734, 179),
    match=Template.match_template_color,
    similarity=0.8,
    template=lambda: (
        Template(
            area=(615, 144, 723, 171), color=(228, 242, 234)
            # source='~photo_found_masked.webp'
        ),
    )
)
# Photo challenge target lock ring
MG_PHOTO_LOCK = Asset(
    path=_path_, name='MG_PHOTO_LOCK',
    search=(605, 325, 675, 395),
    match=Template.match_template_luma,
    similarity=0.73,
    template=lambda: (
        Template(
            area=(610, 330, 670, 390), color=(71, 95, 102)
            # source='~photo_reticle_masked.webp'
        ),
    )
)
MG_PHOTO_RIVER_CRATE = Asset(
    path=_path_, name='MG_PHOTO_RIVER_CRATE',
    search=(400, 245, 922, 632),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(636, 482, 654, 501), color=(47, 51, 41)
            # source='~river_masked.webp'
        ),
    )
)
# Single crystal reward icon at the finish of a mount race
MG_RACE_CRYSTAL = Asset(
    path=_path_, name='MG_RACE_CRYSTAL',
    search=(604, 339, 676, 413),
    match=Template.match_template_luma,
    similarity=0.9,
    template=lambda: (
        Template(
            area=(612, 347, 668, 405), color=(217, 169, 165)
            # source='~mg_race_crystal_masked.webp'
        ),
    )
)
# T28 second objective label excluding checkmark and live counter
MG_RESCUE_ESCORT = Asset(
    path=_path_, name='MG_RESCUE_ESCORT',
    search=(49, 274, 154, 306),
    match=Template.match_template_luma,
    similarity=0.84,
    template=lambda: (
        Template(
            area=(54, 279, 149, 301), color=(130, 120, 137)
            # source='~rescue_hud_masked.webp'
        ),
    )
)
# T28 first objective label excluding checkmark and live counter
MG_RESCUE_GOAL = Asset(
    path=_path_, name='MG_RESCUE_GOAL',
    search=(49, 245, 115, 277),
    match=Template.match_template_luma,
    similarity=0.84,
    template=lambda: (
        Template(
            area=(54, 250, 110, 272), color=(129, 117, 140)
            # source='~rescue_hud_masked.webp'
        ),
    )
)
# 重新挑战 top-left HUD button during an active open-world challenge
MG_RESTART = Asset(
    path=_path_, name='MG_RESTART',
    search=(16, 182, 130, 224),
    button=(20, 186, 126, 218),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(27, 192, 117, 214), color=(103, 164, 182)
            # source='~T19_pl12036_2_ui.webp'
        ),
    )
)
MG_STRONGHOLD_TREASURE = Asset(
    path=_path_, name='MG_STRONGHOLD_TREASURE',
    search=(48, 276, 142, 308),
    match=Template.match_template_luma,
    similarity=0.78,
    template=lambda: (
        Template(
            area=(54, 282, 136, 302), color=(79, 87, 80)
            # source='~stronghold_treasure_masked.webp'
        ),
        Template(
            lang='jp', area=(54, 288, 190, 305), search=(42, 276, 202, 317), color=(121, 124, 131)
            # source='~jp_stronghold_hud.webp'
        ),
    )
)
# 挑战目标 left HUD header below minimap during an active open-world challenge
MG_SUBMAP_CHALLENGE_CHECK = Asset(
    path=_path_, name='MG_SUBMAP_CHALLENGE_CHECK',
    search=(16, 210, 120, 256),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(26, 221, 102, 244), color=(100, 118, 112)
            # source='~T31_pl20242_f47.webp'
        ),
        Template(
            lang='jp', area=(26, 222, 102, 246), color=(150, 154, 155)
            # source='~jp_mg_active.webp'
        ),
    )
)
# 重新挑战 left HUD button below minimap during an active open-world challenge
MG_SUBMAP_RESTART = Asset(
    path=_path_, name='MG_SUBMAP_RESTART',
    search=(16, 282, 130, 324),
    button=(54, 296, 109, 308),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(27, 292, 117, 314), color=(63, 106, 108)
            # source='~T31_pl20242_f47.webp'
        ),
        Template(
            lang='jp', area=(27, 292, 117, 314), color=(121, 134, 114)
            # source='~jp_mg_active.webp'
        ),
    )
)
# T08 prompt to abandon the current unfinished challenge
MG_TILE_RESET_BODY = Asset(
    path=_path_, name='MG_TILE_RESET_BODY',
    search=(554, 337, 728, 377),
    match=Template.match_template_luma,
    similarity=0.9,
    template=lambda: (
        Template(
            area=(563, 345, 719, 369), color=(203, 203, 206)
            # source='~tile_retry_masked.webp'
        ),
    )
)
# T08 abandon title after using the tile board restart control
MG_TILE_RESET_CHECK = Asset(
    path=_path_, name='MG_TILE_RESET_CHECK',
    search=(291, 255, 381, 296),
    match=Template.match_template_luma,
    similarity=0.9,
    template=lambda: (
        Template(
            area=(302, 263, 372, 286), color=(192, 196, 197)
            # source='~tile_retry_masked.webp'
        ),
    )
)
MG_TOTEM_TITLE = Asset(
    path=_path_, name='MG_TOTEM_TITLE',
    search=(910, 47, 1111, 108),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(935, 60, 1086, 86), color=(173, 182, 187)
            # source='~drawer_checked_masked.webp'
        ),
        Template(
            lang='jp', area=(860, 60, 1162, 88), search=(848, 48, 1174, 100), color=(183, 195, 201)
            # source='~jp_mg_drawer_ladder.webp'
        ),
    )
)
