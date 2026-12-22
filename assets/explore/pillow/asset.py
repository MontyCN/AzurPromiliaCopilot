from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/explore/pillow'

# At most three fallen cushions for the gold chest on CN
MG_PILLOW_GOLD = Asset(
    path=_path_, name='MG_PILLOW_GOLD',
    search=(846, 294, 1019, 329),
    match=Template.match_template_luma,
    similarity=0.9,
    template=lambda: (
        Template(
            area=(855, 300, 1009, 322), color=(183, 186, 186)
            # source='~pillow_preview_masked.webp'
        ),
    )
)
# Pillow stacking preview title on CN
MG_PILLOW_TITLE = Asset(
    path=_path_, name='MG_PILLOW_TITLE',
    search=(935, 50, 1088, 95),
    match=Template.match_template_luma,
    similarity=0.9,
    template=lambda: (
        Template(
            area=(946, 60, 1077, 85), color=(167, 171, 175)
            # source='~pillow_preview_masked.webp'
        ),
    )
)
