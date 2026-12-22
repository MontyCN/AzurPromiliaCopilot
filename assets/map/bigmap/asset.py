from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/map/bigmap'

# Big map detail panel: the pin at the left of the bar with the map name
BIGMAP_DETAIL_CHECK = Asset(
    path=_path_, name='BIGMAP_DETAIL_CHECK',
    template=lambda: (
        Template(
            area=(908, 82, 942, 108), color=(96, 90, 76)
            # source='~s1_node_wolf.webp'
        ),
        Template(
            frame=2, area=(908, 82, 942, 108), color=(95, 90, 78)
            # source='~detail_emulator.webp'
        ),
    )
)
# Big map right-side 探索度 compass badge
BIGMAP_EXPLORE = Asset(
    path=_path_, name='BIGMAP_EXPLORE',
    search=(1190, 460, 1255, 522),
    button=(1196, 466, 1248, 518),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1205, 474, 1239, 507), color=(136, 132, 106)
            # source='~open.webp'
        ),
    )
)
# Big map: the 世界地图 button at the bottom right, hidden while a marker detail is open
BIGMAP_GOTO_WORLD = Asset(
    path=_path_, name='BIGMAP_GOTO_WORLD',
    button=(1112, 664, 1250, 700),
    template=lambda: (
        Template(
            area=(1141, 667, 1221, 693), color=(113, 106, 91)
            # source='~s1_open1.webp'
        ),
        Template(
            lang='jp', area=(1117, 669, 1246, 695), color=(80, 74, 65)
            # source='~page_bigmap.webp'
        ),
    )
)
# Big map: title 标记点 of the panel to place a marker of one's own, opened by a tap on the empty map
BIGMAP_MARK_CHECK = Asset(
    path=_path_, name='BIGMAP_MARK_CHECK',
    template=lambda: (
        Template(
            area=(903, 44, 976, 70), color=(195, 187, 172)
            # source='~s2_mark_panel.webp'
        ),
        Template(
            lang='jp', area=(902, 40, 1002, 68), color=(215, 210, 198)
            # source='~jp_bigmap_marker.webp'
        ),
    )
)
# Big map top-center plane header: 新芽山谷
BIGMAP_PLANE_100000 = Asset(
    path=_path_, name='BIGMAP_PLANE_100000',
    search=(570, 24, 706, 66),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(586, 32, 690, 58), color=(114, 123, 91)
            # source='~open.webp'
        ),
        Template(
            lang='jp', area=(590, 32, 692, 58), color=(94, 111, 79)
            # source='~jp_bigmap_100000.webp'
        ),
    )
)
# Big map top-center plane header: 弗利斯城邦
BIGMAP_PLANE_101000 = Asset(
    path=_path_, name='BIGMAP_PLANE_101000',
    search=(564, 24, 716, 66),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(576, 32, 704, 58), color=(190, 183, 164)
            # source='~fris_zoom15.webp'
        ),
        Template(
            lang='jp', area=(550, 29, 727, 61), search=(538, 17, 739, 73), color=(115, 129, 92)
            # source='~jp_bigmap_101000.webp'
        ),
    )
)
# Big map top-center plane header: 夏露露村
BIGMAP_PLANE_200000 = Asset(
    path=_path_, name='BIGMAP_PLANE_200000',
    search=(570, 24, 706, 66),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(586, 32, 690, 58), color=(177, 173, 155)
            # source='~village.webp'
        ),
        Template(
            lang='jp', area=(561, 28, 704, 62), search=(549, 16, 716, 74), color=(152, 151, 132)
            # source='~jp_bigmap_200000.webp'
        ),
    )
)
# Big map top-center plane header: 家园
BIGMAP_PLANE_HOME = Asset(
    path=_path_, name='BIGMAP_PLANE_HOME',
    search=(595, 24, 683, 66),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(610, 32, 668, 58), color=(112, 130, 111)
            # source='~home.webp'
        ),
        Template(
            lang='jp', area=(610, 27, 668, 63), color=(94, 112, 90)
            # source='~page_bigmap.webp'
        ),
    )
)
# The notice of a 珍迹 kibo of this map on the big map, by its icon: the words are the client's language
BIGMAP_RARE_CARD = Asset(
    path=_path_, name='BIGMAP_RARE_CARD',
    search=(978, 460, 1040, 524),
    template=lambda: (
        Template(
            area=(988, 470, 1030, 512), color=(124, 136, 125)
            # source='~rare_card_map.webp'
        ),
    )
)
# Big map detail of an activated teleport: the 传送 button
BIGMAP_TELEPORT = Asset(
    path=_path_, name='BIGMAP_TELEPORT',
    button=(905, 636, 1245, 674),
    template=lambda: (
        Template(
            area=(1052, 643, 1097, 667), color=(96, 97, 99)
            # source='~s1_node_wolf.webp'
        ),
        Template(
            lang='jp', area=(1046, 644, 1104, 666), color=(80, 82, 84)
            # source='~jp_bm.webp'
        ),
    )
)
# Big map detail: the 追踪 button, shown instead of 传送 by a teleport that is not activated yet
BIGMAP_TRACK = Asset(
    path=_path_, name='BIGMAP_TRACK',
    button=(905, 636, 1245, 674),
    template=lambda: (
        Template(
            area=(1052, 643, 1097, 667), color=(102, 103, 105)
            # source='~s1_node_locked.webp'
        ),
        Template(
            lang='jp', area=(1145, 640, 1189, 668), color=(95, 97, 99)
            # source='~jp_marker_untracked.webp'
        ),
    )
)
# Big map detail of a tracked node: 取消追踪 instead of 追踪
BIGMAP_UNTRACK = Asset(
    path=_path_, name='BIGMAP_UNTRACK',
    button=(905, 636, 1245, 674),
    template=lambda: (
        Template(
            area=(1038, 644, 1110, 664), color=(124, 125, 127)
            # source='~track_detail_after_1000003.webp'
        ),
        Template(
            lang='jp', area=(1128, 640, 1206, 667), color=(102, 103, 105)
            # source='~jp_marker_tracked.webp'
        ),
    )
)
# Big map: the star knob of the zoom slider, at the middle when the map opens
BIGMAP_ZOOM_KNOB = Asset(
    path=_path_, name='BIGMAP_ZOOM_KNOB',
    search=(478, 640, 802, 682),
    template=lambda: (
        Template(
            area=(628, 650, 652, 672), color=(118, 136, 105)
            # source='~s1_open1.webp'
        ),
    )
)
# World map: the return arrow at the top right, back to the big map
WORLDMAP_BACK = Asset(
    path=_path_, name='WORLDMAP_BACK',
    button=(1215, 16, 1259, 60),
    template=lambda: (
        Template(
            area=(1223, 24, 1251, 52), color=(209, 192, 168)
            # source='~s1_world.webp'
        ),
    )
)
# World map: the compass rose at the bottom right
WORLDMAP_CHECK = Asset(
    path=_path_, name='WORLDMAP_CHECK',
    template=lambda: (
        Template(
            area=(1170, 612, 1262, 700), color=(178, 167, 142)
            # source='~s1_world.webp'
        ),
    )
)
