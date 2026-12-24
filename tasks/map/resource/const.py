"""
Geometry of the minimap and the camera on the world HUD, 1280x720.
"""

# Focal length of the camera in px, on the world HUD, in fights and while catching: 60 degrees over the 720 px of
# height, 91.5 across the 1280. Measured 12-24 on 24 pairs of frames of 10 recordings between which the view turned:
# median 625, the far scenery fits within 0.9 px with it and within 3.3 px with the 70 degrees across used before
CAMERA_FOCAL = 623.5
# Metres the camera is behind the character: a marker near her is farther to the side for her than on the screen. The
# directions of a chest 18 to 39 m away fit best with 3 to 6 (22 places, 12-24), the herd of 嘟噜回巢 with 5.25
CAMERA_BACK = 5.

# Centre of the minimap disc, the player arrow is drawn here
MINIMAP_CENTER = (132, 114)
# Where the player is on the minimap, from the centre of pixel MINIMAP_CENTER, in pixels: fitted on 5 teleport
# landing points of the tables on 2 maps (新芽山谷 and the turned 夏露露村), std 0.16 / 0.09 px
MINIMAP_CENTER_OFFSET = (0.65, -0.79)
# Radius of the rim, the thin white circle
MINIMAP_RADIUS = 77
# Radius of the disc used for localisation: beyond it the map fades out towards the rim and the
# 3D scene behind the translucent disc takes over
POSITION_RADIUS = 64
# Radius around the centre hidden by the player arrow
ARROW_RADIUS = 11
# Width of the view cone of the camera on the minimap, degrees
CONE_WIDTH = 90
