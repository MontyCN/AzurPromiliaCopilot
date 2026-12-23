from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/combat/finish'

# Chest popup: the title 打开宝箱
CHEST_CHECK = Asset(
    path=_path_, name='CHEST_CHECK',
    template=lambda: (
        Template(
            area=(177, 148, 261, 176), color=(192, 192, 191)
            # source='~daily_silver_retry_progress.webp'
        ),
        Template(
            lang='jp', area=(176, 147, 296, 175), color=(185, 185, 184)
            # source='~jp_chestpop.webp'
        ),
    )
)
# Chest popup: 领取结算, claims the chest for stamina
CHEST_CLAIM = Asset(
    path=_path_, name='CHEST_CLAIM',
    button=(867, 513, 1117, 553),
    template=lambda: (
        Template(
            area=(966, 519, 1046, 547), color=(99, 101, 101)
            # source='~daily_silver_retry_progress.webp'
        ),
        Template(
            lang='jp', area=(964, 520, 1044, 546), color=(113, 114, 114)
            # source='~jp_chestpop.webp'
        ),
    )
)
# Chest popup: 不领取结算, leaves without the reward and costs nothing
CHEST_DECLINE = Asset(
    path=_path_, name='CHEST_DECLINE',
    button=(650, 513, 851, 553),
    template=lambda: (
        Template(
            area=(708, 520, 806, 547), color=(104, 104, 105)
            # source='~daily_silver_retry_progress.webp'
        ),
        Template(
            lang='jp', area=(716, 519, 797, 546), color=(115, 116, 117)
            # source='~jp_chestpop.webp'
        ),
    )
)
# Crisis MVP page: the gold letters MVP, opaque, no text of a language. The nickname of the player is under them
CRISIS_MVP = Asset(
    path=_path_, name='CRISIS_MVP',
    search=(890, 302, 1108, 382),
    match=Template.match_template_luma,
    similarity=0.75,
    template=lambda: (
        Template(
            area=(902, 312, 1096, 372), color=(174, 153, 116)
            # source='~mvp.webp'
        ),
    )
)
# Crisis score and result pages: the small MVP at the left, the nickname of the player is under it
CRISIS_MVP_SMALL = Asset(
    path=_path_, name='CRISIS_MVP_SMALL',
    search=(122, 211, 236, 263),
    match=Template.match_template_luma,
    similarity=0.75,
    template=lambda: (
        Template(
            area=(132, 221, 226, 253), color=(146, 125, 89)
            # source='~result.webp'
        ),
    )
)
# Crisis result page: the yellow 返回
CRISIS_RESULT_BACK = Asset(
    path=_path_, name='CRISIS_RESULT_BACK',
    button=(1022, 628, 1235, 667),
    template=lambda: (
        Template(
            area=(1107, 633, 1150, 662), color=(216, 186, 96)
            # source='~crisis_reward_exit.webp'
        ),
        Template(
            lang='jp', area=(1105, 633, 1149, 661), color=(215, 186, 96)
            # source='~jp_crisis_result.webp'
        ),
    )
)
# Crisis MVP / score / result pages: the 战斗统计 button at the top right
CRISIS_STATISTICS = Asset(
    path=_path_, name='CRISIS_STATISTICS',
    match=Template.match_template_luma,
    similarity=0.75,
    template=lambda: (
        Template(
            area=(1160, 88, 1226, 113), color=(49, 49, 42)
            # source='~crisis_final.webp'
        ),
        Template(
            lang='jp', area=(1158, 87, 1226, 112), color=(58, 51, 46)
            # source='~jp_crisis_result.webp'
        ),
    )
)
# Defeat page: the title CHALLENGE FAILED
DEFEAT_CHECK = Asset(
    path=_path_, name='DEFEAT_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(390, 138, 890, 191), color=(42, 48, 59)
            # source='~daily_silver_auto_result.webp'
        ),
    )
)
# Defeat page: 退出挑战
DEFEAT_EXIT = Asset(
    path=_path_, name='DEFEAT_EXIT',
    button=(312, 557, 600, 597),
    template=lambda: (
        Template(
            area=(420, 563, 491, 588), color=(99, 100, 102)
            # source='~daily_silver_auto_result.webp'
        ),
        Template(
            lang='jp', area=(423, 564, 511, 589), color=(101, 103, 104)
            # source='~jp_defeat.webp'
        ),
    )
)
# Open-world defeat page: centered 复苏 button (no 退出挑战 / 再次挑战)
DEFEAT_REVIVE = Asset(
    path=_path_, name='DEFEAT_REVIVE',
    button=(482, 557, 766, 597),
    template=lambda: (
        Template(
            area=(607, 564, 647, 587), color=(201, 202, 198)
            # source='~world_defeat_revive.webp'
        ),
        Template(
            lang='jp', area=(605, 562, 648, 589), color=(204, 205, 201)
            # source='~jp_defeat_world.webp'
        ),
    )
)
# Result page of 主线委托: 再次挑战, between 返回 and 下一关
MAIN_RESULT_AGAIN = Asset(
    path=_path_, name='MAIN_RESULT_AGAIN',
    button=(849, 648, 1003, 687),
    match=Template.match_template_luma,
    similarity=0.75,
    template=lambda: (
        Template(
            area=(887, 658, 961, 677), color=(119, 120, 122)
            # source='~mq2_stuck.webp'
        ),
        Template(
            lang='jp', area=(892, 653, 955, 681), color=(102, 104, 105)
            # source='~jp_main_result.webp'
        ),
    )
)
# Result page of 主线委托: 返回, left of 再次挑战 and 下一关
MAIN_RESULT_BACK = Asset(
    path=_path_, name='MAIN_RESULT_BACK',
    button=(667, 648, 823, 687),
    match=Template.match_template_luma,
    similarity=0.75,
    template=lambda: (
        Template(
            area=(729, 658, 766, 677), color=(125, 126, 127)
            # source='~mq2_stuck.webp'
        ),
        Template(
            lang='jp', area=(723, 652, 770, 683), color=(86, 87, 89)
            # source='~jp_main_result.webp'
        ),
    )
)
# Result page: 再次挑战, run the same stage again
RESULT_AGAIN = Asset(
    path=_path_, name='RESULT_AGAIN',
    search=(1035, 645, 1175, 690),
    button=(979, 647, 1193, 687),
    similarity=0.75,
    template=lambda: (
        Template(
            area=(1046, 654, 1127, 681), color=(95, 96, 98)
            # source='~daily_silver_settlement.webp'
        ),
        Template(
            lang='jp', area=(1053, 653, 1117, 680), color=(104, 105, 107)
            # source='~jp_result.webp'
        ),
    )
)
# Result page: 返回, back to the catalog
RESULT_BACK = Asset(
    path=_path_, name='RESULT_BACK',
    search=(775, 645, 870, 690),
    button=(695, 647, 908, 687),
    similarity=0.75,
    template=lambda: (
        Template(
            area=(783, 657, 821, 677), color=(119, 121, 122)
            # source='~daily_silver_settlement.webp'
        ),
        Template(
            lang='jp', area=(778, 652, 823, 681), color=(90, 91, 94)
            # source='~jp_result.webp'
        ),
    )
)
