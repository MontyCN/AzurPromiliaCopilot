import typing as t

import alasio.config.alasio.group_export as a
import msgspec as m
import typing_extensions as e


# This file was auto-generated, do not modify it manually. To generate:
# ``` python -m module.config.gen ```

LITERAL_StoryQuest_Scenes = t.Literal['skip', 'auto']


class StoryQuest(a.GroupBase):
    Status: str = ''
    TryAgain: bool = False
    Scenes: LITERAL_StoryQuest_Scenes = 'skip'
    TimeLimit: e.Annotated[int, m.Meta(ge=5, le=240)] = 30


class SideQuest(a.GroupBase):
    EventQuest: bool = True
    TimeLimit: e.Annotated[int, m.Meta(ge=5, le=240)] = 30
