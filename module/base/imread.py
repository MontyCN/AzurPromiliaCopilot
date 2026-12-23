import os

import cv2
import numpy as np


def imread(file, flags=cv2.IMREAD_COLOR):
    """
    cv2.imread for any path: on Windows OpenCV cannot open a file below a folder with letters outside the system's own
    set, APC in C:/Users/管理员/Desktop had no map (a player's report, 12-23).

    Args:
        file (str | os.PathLike):
        flags (int): cv2.IMREAD_*

    Returns:
        np.ndarray | None: As cv2.imread, None if there is no such file or it is no image
    """
    try:
        with open(file, 'rb') as f:
            data = np.frombuffer(f.read(), dtype=np.uint8)
    except OSError:
        return None
    if not data.size:
        return None
    return cv2.imdecode(data, flags)


def imwrite(file, image, params=()):
    """
    cv2.imwrite for any path, the format is that of the extension.

    Args:
        file (str | os.PathLike):
        image (np.ndarray): BGR, BGRA or grey
        params (list[int]): cv2.IMWRITE_*
    """
    _, data = cv2.imencode(os.path.splitext(file)[1], image, list(params))
    with open(file, 'wb') as f:
        f.write(data.tobytes())
