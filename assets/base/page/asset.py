from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/base/page'

# The loading screen in a fight: the logo of the house below a picture that changes, it fades in and out
LOADING_HOUSE = Asset(
    path=_path_, name='LOADING_HOUSE',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(556, 592, 724, 648), color=(231, 226, 221)
            # source='~loading_house.webp'
        ),
    )
)
# The loading screen before a kibo page: the white emblem on the dark band
LOADING_KIBO = Asset(
    path=_path_, name='LOADING_KIBO',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(572, 300, 692, 460), color=(126, 126, 128)
            # source='~jp_loading_kibo.webp'
        ),
    )
)
# The white loading screen with clouds: the left arc of the ring around the kibo, which change
LOADING_SKY = Asset(
    path=_path_, name='LOADING_SKY',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(478, 300, 508, 420), color=(232, 251, 253)
            # source='~jp_loading_sky.webp'
        ),
    )
)
# World HUD: the chat icon at the bottom left, on its own dark disc
MAIN_CHAT = Asset(
    path=_path_, name='MAIN_CHAT',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(54, 630, 85, 659), color=(123, 127, 119)
            # source='~hud_world.webp'
        ),
    )
)
# World HUD: the gift icon of the top right row, opens the activity page
MAIN_GOTO_ACTIVITY = Asset(
    path=_path_, name='MAIN_GOTO_ACTIVITY',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1013, 37, 1044, 69), color=(158, 179, 188)
            # source='~hud_world.webp'
        ),
    )
)
# World HUD: the spiral icon at the top left, opens the main menu. The area avoids the red badge
MAIN_GOTO_MENU = Asset(
    path=_path_, name='MAIN_GOTO_MENU',
    button=(45, 27, 83, 64),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(45, 38, 74, 64), color=(167, 174, 180)
            # source='~hud_world.webp'
        ),
    )
)
# The return arrow at the top right of sub pages, the same spot as MENU_CLOSE or a bit lower left
MENU_BACK = Asset(
    path=_path_, name='MENU_BACK',
    search=(1185, 10, 1265, 78),
    button=(1216, 18, 1257, 58),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1222, 24, 1251, 52), color=(105, 126, 101)
            # source='~home_hub_kibo_manage.webp'
        ),
        Template(
            frame=2, area=(1222, 24, 1251, 52), color=(199, 201, 197)
            # source='~1e5c8a29966877a51fc5c748e666ebecf4f3e9d81d50ad2303f4c9cb3c791dfc.webp'
        ),
        Template(
            frame=3, area=(1222, 24, 1251, 52), color=(225, 230, 228)
            # source='~9ed0cc7744cca9a8ce81de84d4c1bd88e23e8f42e0067e0e136e2dd195f23c9b.webp'
        ),
        Template(
            frame=4, area=(1222, 24, 1251, 52), color=(233, 230, 222)
            # source='~3568c2185afe8ea477696e610f20ec92ef23a2b3a2463b4a29a0bd6481f9938e.webp'
        ),
    )
)
# Main menu: the label of the commission entry
MENU_CHECK = Asset(
    path=_path_, name='MENU_CHECK',
    match=Template.match_template_luma,
    similarity=0.78,
    template=lambda: (
        Template(
            area=(1060, 522, 1120, 550), color=(66, 68, 70)
            # source='~c3cbaeb8774cb4777a8239b506c78c50d65fc50afbee1411b9a00a9238db1438.webp'
        ),
        Template(
            lang='jp', area=(1060, 522, 1120, 550), color=(72, 74, 76)
            # source='~jp_menu.webp'
        ),
    )
)
# The X at the top right of the main menu and of most full screen pages
MENU_CLOSE = Asset(
    path=_path_, name='MENU_CLOSE',
    button=(1218, 18, 1257, 57),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1224, 24, 1251, 51), color=(92, 92, 90)
            # source='~c3cbaeb8774cb4777a8239b506c78c50d65fc50afbee1411b9a00a9238db1438.webp'
        ),
    )
)
