from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/combat/lock'

# The white star in a red glow on what is locked on, the same size at any distance
LOCK_STAR = Asset(
    path=_path_, name='LOCK_STAR',
    similarity=0.8,
    template=lambda: (
        Template(
            area=(779, 387, 802, 410), color=(124, 79, 79)
            # source='~lock_dark.webp'
        ),
        Template(
            frame=2, area=(451, 439, 474, 462), color=(188, 136, 132)
            # source='~lock_day.webp'
        ),
        Template(
            frame=3, area=(466, 260, 489, 283), color=(164, 118, 138)
            # source='~lock_blue.webp'
        ),
    )
)
