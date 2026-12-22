from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/codex'

# Codex detail page: the green check of 星结奖励已全部领取完成, all star-link rewards of the species paid
CODEX_STAR_DONE = Asset(
    path=_path_, name='CODEX_STAR_DONE',
    template=lambda: (
        Template(
            area=(870, 504, 898, 531), color=(105, 137, 119)
            # source='~codex_star_done.webp'
        ),
    )
)
# The 「NO.」 of a card label on the strip of cards under a codex detail page, one match a card
CODEX_STRIP_NO = Asset(
    path=_path_, name='CODEX_STRIP_NO',
    search=(130, 572, 1045, 602),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(188, 579, 215, 595), color=(218, 213, 204)
            # source='~codex_strip.webp'
        ),
    )
)
