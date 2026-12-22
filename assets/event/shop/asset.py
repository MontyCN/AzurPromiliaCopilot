from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/event/shop'

# Title 星光商店, the shop of 祖灵战歌. The icon beside it is the one of the 商城
EVENT_SHOP_CHECK = Asset(
    path=_path_, name='EVENT_SHOP_CHECK',
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(78, 28, 163, 51), color=(107, 112, 121)
            # source='~ev_shop_top.webp'
        ),
        Template(
            lang='jp', area=(76, 27, 206, 52), color=(103, 108, 117)
            # source='~jp_event_shop.webp'
        ),
    )
)
