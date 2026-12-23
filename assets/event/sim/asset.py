from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/event/sim'

# Arrow back of 追忆 in 花会缘结之约
SIM_BACK = Asset(
    path=_path_, name='SIM_BACK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1218, 20, 1254, 54), color=(226, 217, 222)
            # source='~022445_60001_err.webp'
        ),
    )
)
# Door on the button that leaves the card of an event
SIM_CARD_LEAVE = Asset(
    path=_path_, name='SIM_CARD_LEAVE',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1155, 655, 1177, 679), color=(190, 198, 158)
            # source='~jp_sim_d2pin0.webp'
        ),
        Template(
            frame=2, area=(1155, 612, 1177, 636), color=(155, 158, 185)
            # source='~jp_sim_gl_end.webp'
        ),
    )
)
# -1 on the button that starts an event of the outing map
SIM_CARD_START = Asset(
    path=_path_, name='SIM_CARD_START',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1141, 594, 1186, 617), color=(130, 152, 195)
            # source='~jp_sim_d2pin0.webp'
        ),
        Template(
            frame=2, area=(1141, 538, 1186, 561), color=(183, 100, 111)
            # source='~jp_sim_gl_end.webp'
        ),
    )
)
# Coin in front of the money of a run of 刃鸣, in its shops and in 冒险者工会
SIM_COIN = Asset(
    path=_path_, name='SIM_COIN',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1004, 27, 1030, 50), color=(173, 174, 176)
            # source='~004741_r_shop.webp'
        ),
    )
)
# BEGINS on the card of a new day
SIM_DAY_CHECK = Asset(
    path=_path_, name='SIM_DAY_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(812, 108, 900, 148), color=(225, 222, 228)
            # source='~jp_sim_d2d0.webp'
        ),
        Template(
            frame=2, area=(865, 108, 950, 150), color=(112, 125, 140)
            # source='~jp_sim_k1.webp'
        ),
    )
)
# Sign of 提前体验, the dialog of an event whose quests are not done
SIM_EARLY_CHECK = Asset(
    path=_path_, name='SIM_EARLY_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(38, 118, 78, 158), color=(218, 217, 218)
            # source='~022555_60002_enter.webp'
        ),
    )
)
# Star of 前往结局 where the ending of a run is chosen
SIM_ENDING_GO = Asset(
    path=_path_, name='SIM_ENDING_GO',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(736, 634, 778, 664), color=(119, 126, 169)
            # source='~015552_u.webp'
        ),
        Template(
            frame=2, area=(736, 634, 778, 664), color=(135, 158, 200)
            # source='~065125_end3.webp'
        ),
    )
)
# Ornament of the button that takes the ending shown for the endless trial
SIM_ENDLESS_APPLY = Asset(
    path=_path_, name='SIM_ENDLESS_APPLY',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1184, 655, 1220, 685), color=(172, 178, 119)
            # source='~194247_trial.webp'
        ),
        Template(
            frame=2, area=(1146, 654, 1176, 684), color=(207, 124, 129)
            # source='~044159_en.webp'
        ),
    )
)
# Arrow of the endless trial of a sim, begins it
SIM_ENDLESS_GO = Asset(
    path=_path_, name='SIM_ENDLESS_GO',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1186, 624, 1238, 676), color=(138, 102, 113)
            # source='~234251_an1.webp'
        ),
        Template(
            frame=2, area=(1184, 634, 1234, 684), color=(179, 183, 214)
            # source='~033505_e60001.webp'
        ),
    )
)
SIM_ENDLESS_RESULT = Asset(
    path=_path_, name='SIM_ENDLESS_RESULT',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(604, 104, 944, 154), color=(151, 121, 84)
            # source='~jp_sim_endless.webp'
        ),
        Template(
            frame=2, area=(606, 118, 760, 154), color=(167, 143, 112)
            # source='~034156_er.webp'
        ),
    )
)
SIM_END_CHECK = Asset(
    path=_path_, name='SIM_END_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(600, 82, 627, 106), color=(187, 122, 130)
            # source='~jp_sim_end.webp'
        ),
        Template(
            frame=2, area=(548, 493, 570, 515), color=(248, 206, 214)
            # source='~072946_after.webp'
        ),
    )
)
# Left end of the red button of an article in the shops of 刃鸣, the same in every language
SIM_GOODS_BUY = Asset(
    path=_path_, name='SIM_GOODS_BUY',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(682, 241, 732, 270), color=(180, 116, 124)
            # source='~jp_sim_shop3.webp'
        ),
    )
)
# List icon in the title of 冒险者工会, the vouchers for hunts of 刃鸣
SIM_GUILD_CHECK = Asset(
    path=_path_, name='SIM_GUILD_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(42, 26, 70, 52), color=(154, 157, 158)
            # source='~jp_sim_guild.webp'
        ),
    )
)
# Right end of 选择 of a supporter that is not in the team, it turns white once it is
SIM_HELPER_FREE = Asset(
    path=_path_, name='SIM_HELPER_FREE',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1176, 507, 1204, 528), color=(128, 153, 196)
            # source='~jp_sim_team_60001.webp'
        ),
        Template(
            frame=2, area=(1152, 516, 1182, 540), color=(203, 127, 124)
            # source='~032842_team08.webp'
        ),
    )
)
# Icon of the tasks at the bottom left of the page of the sim
SIM_HUB_CHECK = Asset(
    path=_path_, name='SIM_HUB_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(136, 648, 168, 680), color=(171, 175, 202)
            # source='~jp_sim_lv7.webp'
        ),
        Template(
            frame=2, area=(136, 648, 168, 680), color=(150, 140, 152)
            # source='~jp_sim_ha0.webp'
        ),
    )
)
# X below the arrow of the page of a sim, drops the run in progress
SIM_HUB_RUNNING = Asset(
    path=_path_, name='SIM_HUB_RUNNING',
    search=(920, 545, 977, 634),
    match=Template.match_template_luma,
    similarity=0.65,
    template=lambda: (
        Template(
            area=(930, 587, 967, 624), color=(230, 219, 221)
            # source='~jp_sim_hubrun.webp'
        ),
    )
)
# Arrow of 游历结束 at the bottom right of the outing map
SIM_OUTING_CHECK = Asset(
    path=_path_, name='SIM_OUTING_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1216, 638, 1247, 670), color=(138, 123, 125)
            # source='~jp_sim_d2map.webp'
        ),
        Template(
            frame=2, area=(1223, 638, 1255, 670), color=(190, 133, 134)
            # source='~jp_sim_k2.webp'
        ),
    )
)
# Seal beside the title of an event of the outing map, on its card and its text
SIM_PANEL_CHECK = Asset(
    path=_path_, name='SIM_PANEL_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(984, 128, 1003, 151), color=(214, 179, 186)
            # source='~jp_sim_ev.webp'
        ),
        Template(
            frame=2, area=(978, 124, 992, 143), color=(212, 183, 182)
            # source='~jp_sim_m2.webp'
        ),
        Template(
            frame=3, area=(975, 40, 1045, 115), color=(145, 124, 134)
            # source='~jp_sim_hunt.webp'
        ),
    )
)
# The same coin behind the price of an article, 2: on the button of a voucher
SIM_PRICE_COIN = Asset(
    path=_path_, name='SIM_PRICE_COIN',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(601, 285, 617, 301), color=(159, 162, 174)
            # source='~004741_r_shop.webp'
        ),
        Template(
            frame=2, area=(1163, 640, 1187, 663), color=(185, 151, 155)
            # source='~231229_r_guild.webp'
        ),
    )
)
# BATTLE RESULTS of a trial of the run
SIM_RESULT_CHECK = Asset(
    path=_path_, name='SIM_RESULT_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(600, 70, 948, 118), color=(150, 132, 111)
            # source='~jp_sim_skip7.webp'
        ),
        Template(
            frame=2, area=(600, 70, 948, 118), color=(149, 120, 84)
            # source='~jp_sim_result2.webp'
        ),
    )
)
# Icon of the supporters at the bottom left of the run page, 花会 and 刃鸣
SIM_RUN_CHECK = Asset(
    path=_path_, name='SIM_RUN_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(148, 630, 188, 668), color=(245, 193, 208)
            # source='~jp_sim_d3_3.webp'
        ),
        Template(
            frame=2, area=(224, 628, 268, 668), color=(172, 111, 115)
            # source='~jp_sim_gi_end.webp'
        ),
    )
)
# Door on the button that leaves the shops of a run
SIM_SHOP_LEAVE = Asset(
    path=_path_, name='SIM_SHOP_LEAVE',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1156, 647, 1180, 672), color=(146, 149, 179)
            # source='~jp_sim_gn_end.webp'
        ),
    )
)
SIM_SOUL_SKIP = Asset(
    path=_path_, name='SIM_SOUL_SKIP',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1222, 22, 1258, 58), color=(140, 141, 138)
            # source='~jp_sim_soul.webp'
        ),
    )
)
# Ornament on the button below a direction that starts the run
SIM_START_CONFIRM = Asset(
    path=_path_, name='SIM_START_CONFIRM',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(808, 558, 840, 584), color=(149, 169, 204)
            # source='~jp_sim_policy3.webp'
        ),
        Template(
            frame=2, area=(506, 586, 544, 614), color=(199, 109, 118)
            # source='~jp_sim_hc0.webp'
        ),
    )
)
# X of the list of supporters for the first team
SIM_TEAM_CLOSE = Asset(
    path=_path_, name='SIM_TEAM_CLOSE',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1199, 51, 1229, 82), color=(190, 190, 187)
            # source='~jp_sim_team.webp'
        ),
        Template(
            frame=2, area=(1180, 66, 1212, 98), color=(149, 150, 149)
            # source='~jp_sim_team2.webp'
        ),
    )
)
# Ring on the button that takes a supporter into the first team
SIM_TEAM_PICK = Asset(
    path=_path_, name='SIM_TEAM_PICK',
    search=(1165, 120, 1215, 625),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1180, 452, 1198, 472), color=(128, 154, 197)
            # source='~jp_sim_team.webp'
        ),
    )
)
# Ornament on the button below the text of an event: 确定 with an option chosen, 结束 after the last text
SIM_TEXT_BUTTON = Asset(
    path=_path_, name='SIM_TEXT_BUTTON',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1162, 656, 1202, 676), color=(136, 154, 196)
            # source='~jp_sim_fan_sel.webp'
        ),
        Template(
            frame=2, area=(1158, 654, 1202, 680), color=(119, 122, 156)
            # source='~jp_sim_n4.webp'
        ),
    )
)
# Arrow below the text of an event, a tap goes on
SIM_TEXT_NEXT = Asset(
    path=_path_, name='SIM_TEXT_NEXT',
    search=(995, 630, 1032, 680),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1002, 645, 1024, 666), color=(215, 208, 188)
            # source='~jp_sim_fan_c.webp'
        ),
    )
)
# SP left of the gauge of the training page
SIM_TRAIN_CHECK = Asset(
    path=_path_, name='SIM_TRAIN_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(318, 64, 343, 80), color=(121, 136, 159)
            # source='~jp_sim_d3bn_3.webp'
        ),
        Template(
            frame=2, area=(381, 64, 404, 80), color=(193, 189, 200)
            # source='~jp_sim_j0.webp'
        ),
    )
)
# Skip of a trial whose three goals were reached before, right of its button
SIM_TRIAL_SKIP = Asset(
    path=_path_, name='SIM_TRIAL_SKIP',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1198, 540, 1219, 576), color=(227, 215, 210)
            # source='~jp_sim_ex3.webp'
        ),
        Template(
            frame=2, area=(1119, 544, 1141, 574), color=(212, 202, 198)
            # source='~023642_r_trial.webp'
        ),
    )
)
# Round button of the trial on its day
SIM_TRIAL_START = Asset(
    path=_path_, name='SIM_TRIAL_START',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1078, 482, 1126, 532), color=(232, 217, 214)
            # source='~jp_sim_ex3.webp'
        ),
        Template(
            frame=2, area=(1000, 486, 1048, 526), color=(190, 176, 152)
            # source='~jp_sim_w1exam.webp'
        ),
    )
)
# Line below the title of the page with the team of a trial, before its fight
SIM_TRIAL_TEAM = Asset(
    path=_path_, name='SIM_TRIAL_TEAM',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(184, 195, 262, 211), color=(144, 60, 50)
            # source='~jp_sim_w1c.webp'
        ),
    )
)
