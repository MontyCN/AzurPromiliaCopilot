from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/kibo/box'

# A card over 奇波小屋 (快速选择, 放生确认): the compass before its title, the button is the X of the card
BOX_DIALOG_CHECK = Asset(
    path=_path_, name='BOX_DIALOG_CHECK',
    button=(1222, 104, 1256, 138),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(38, 112, 80, 162), color=(223, 223, 221)
            # source='~jp_release_confirm.webp'
        ),
    )
)
# The 放生 mode of 奇波小屋: the round X that ends it. 喂食 lies there outside of it
RELEASE_MODE_CHECK = Asset(
    path=_path_, name='RELEASE_MODE_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1194, 652, 1230, 688), color=(139, 142, 140)
            # source='~jp_release_mode.webp'
        ),
    )
)
# 放生确认: 取消, left of 确认. The card 快速选择 has 重置 at the same place
RELEASE_PAGE_CANCEL = Asset(
    path=_path_, name='RELEASE_PAGE_CANCEL',
    button=(744, 624, 840, 642),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(702, 622, 738, 658), color=(90, 89, 89)
            # source='~jp_release_confirm.webp'
        ),
    )
)
# 放生确认: the arrow from the kibo to what they give
RELEASE_PAGE_CHECK = Asset(
    path=_path_, name='RELEASE_PAGE_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(612, 350, 646, 384), color=(219, 219, 219)
            # source='~jp_release_confirm.webp'
        ),
    )
)
