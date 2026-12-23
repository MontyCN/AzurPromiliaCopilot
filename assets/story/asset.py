from alasio.assets.template import Asset, Template


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m dev_tools.button_extract ```

_path_ = 'assets/story'

# AUTO at the top right of a story dialogue or cutscene, next to SKIP
STORY_AUTO = Asset(
    path=_path_, name='STORY_AUTO',
    button=(1029, 20, 1135, 60),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1046, 30, 1120, 50), color=(83, 93, 114)
            # source='~6633a359fcbbac2c421888a228f8afdf7ae3b4e0b677a00b23c54909f2c7adad.webp'
        ),
        Template(
            lang='jp', area=(1046, 30, 1120, 50), color=(123, 119, 115)
            # source='~jp_story_dialog.webp'
        ),
    )
)
# Hide-UI eye at the top left of a story dialogue, a cutscene or a narration
STORY_HIDE = Asset(
    path=_path_, name='STORY_HIDE',
    search=(10, 10, 90, 75),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(30, 26, 64, 52), color=(58, 72, 85)
            # source='~st02_dialogue.webp'
        ),
    )
)
# Icon of a line to choose in a dialogue, one per choice on the right
STORY_OPTION = Asset(
    path=_path_, name='STORY_OPTION',
    search=(800, 120, 900, 600),
    template=lambda: (
        Template(
            area=(838, 353, 864, 373), color=(182, 192, 211)
            # source='~172915_a25_talk_a.webp'
        ),
    )
)
# Unticked checkbox 本次登录不再提示 of the skip dialog, only the circle takes the tap, its label does not
STORY_REMIND_OFF = Asset(
    path=_path_, name='STORY_REMIND_OFF',
    button=(562, 366, 578, 381),
    similarity=0.92,
    template=lambda: (
        Template(
            area=(561, 364, 579, 382), color=(207, 207, 206)
            # source='~st03_after_skip_2.webp'
        ),
        Template(
            lang='jp', area=(509, 365, 529, 383), color=(209, 209, 208),
            # the checkbox of this template where it was cut (a match elsewhere moves it)
            button=(507, 363, 531, 385)
            # source='~jp_story_skip_q.webp'
        ),
    )
)
# Ticked checkbox 本次登录不再提示 of the skip dialog
STORY_REMIND_ON = Asset(
    path=_path_, name='STORY_REMIND_ON',
    similarity=0.92,
    template=lambda: (
        Template(
            area=(561, 364, 579, 382), color=(196, 196, 196)
            # source='~st05_ticked2.webp'
        ),
        Template(
            lang='jp', area=(509, 365, 529, 383), color=(200, 200, 199)
            # source='~jp_story_skip_on.webp'
        ),
    )
)
# SKIP at the top right of a story dialogue or cutscene
STORY_SKIP = Asset(
    path=_path_, name='STORY_SKIP',
    button=(1149, 20, 1256, 60),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(1166, 28, 1237, 51), color=(86, 93, 100)
            # source='~6633a359fcbbac2c421888a228f8afdf7ae3b4e0b677a00b23c54909f2c7adad.webp'
        ),
        Template(
            lang='jp', area=(1166, 28, 1237, 51), color=(102, 99, 88)
            # source='~jp_story_dialog.webp'
        ),
    )
)
# 是否确认跳过本段剧情？ of the dialog 提示 that SKIP opens
STORY_SKIP_QUESTION = Asset(
    path=_path_, name='STORY_SKIP_QUESTION',
    template=lambda: (
        Template(
            area=(672, 334, 842, 353), color=(193, 194, 196)
            # source='~st03_after_skip_2.webp'
        ),
        Template(
            lang='jp', area=(520, 334, 760, 354), color=(213, 214, 214)
            # source='~jp_story_skip_q.webp'
        ),
    )
)
# 剧情梗概, the title of the synopsis card a chapter shows after SKIP (继续观看 / 跳过剧情)
STORY_SUMMARY_CHECK = Asset(
    path=_path_, name='STORY_SUMMARY_CHECK',
    search=(560, 170, 720, 240),
    match=Template.match_template_luma,
    template=lambda: (
        Template(
            area=(586, 191, 694, 216), color=(96, 96, 97)
            # source='~l3_02_unknown_after_skip.webp'
        ),
    )
)
