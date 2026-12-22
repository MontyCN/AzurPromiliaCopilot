from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/event/stage'

# 前往查看 on the tab of 祖灵战歌 of the events page, leads to its stages
EVENT_GOTO_STAGE = Asset(
    path=_path_, name='EVENT_GOTO_STAGE',
    button=(880, 612, 1175, 640),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(996, 614, 1062, 637), color=(171, 112, 112)
            # source='~event_hub_zuling.webp'
        ),
        Template(
            lang='jp', area=(1012, 614, 1048, 636), color=(178, 122, 122)
            # source='~jp_event_hub_stage_tab.webp'
        ),
    )
)
# Title 指引之路, the rewards for stars and clears of 祖灵战歌
EVENT_ROAD_CHECK = Asset(
    path=_path_, name='EVENT_ROAD_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(76, 28, 164, 51), color=(172, 126, 126)
            # source='~event_road.webp'
        ),
        Template(
            lang='jp', area=(76, 27, 165, 51), color=(178, 132, 131)
            # source='~jp_event_road.webp'
        ),
    )
)
# Icon of 指引之路 at the bottom of the stage page of 祖灵战歌, its rewards are behind it
EVENT_STAGE_CHECK = Asset(
    path=_path_, name='EVENT_STAGE_CHECK',
    button=(45, 636, 255, 668),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(66, 634, 102, 668), color=(110, 87, 76)
            # source='~event_stage_after.webp'
        ),
    )
)
