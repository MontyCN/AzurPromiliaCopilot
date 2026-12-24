"""
The decoded video frame of the cloud game as the page hands it over (`grabRaw` in cloud_patch.py), made an RGB image.

A PNG of the <video> element cost about 0.6 s on a busy machine without a GPU: read back from the GPU process, packed,
carried as 2 MB of text and unpacked. The decoder had the same pixels in memory all the time.
"""
import json
from functools import lru_cache

import cv2
import numpy as np

# Weights of red and blue in the luma of the colour matrices a stream names, as VideoColorSpace.matrix calls them
LUMA_WEIGHTS = {
    'bt709': (0.2126, 0.0722),
    'bt470bg': (0.299, 0.114),
    'smpte170m': (0.299, 0.114),
}
# Primaries whose colours the page shows as they are. It converts those of the others (bt470bg, bt2020)
SRGB_PRIMARIES = ('bt709', 'smpte170m')


class RawFrameError(ValueError):
    """The frame is of a kind that is not converted here. The PNG of the page shows it all the same."""


@lru_cache(maxsize=8)
def yuv_matrix(name, full_range):
    """
    Args:
        name (str): Colour matrix of the stream
        full_range (bool): Luma from 0 to 255, not from 16 to 235

    Returns:
        np.ndarray: 3x4, from (Y, U, V, 1) to (R, G, B)
    """
    if name not in LUMA_WEIGHTS:
        raise RawFrameError(f'colour matrix {name}')
    red, blue = LUMA_WEIGHTS[name]
    green = 1 - red - blue
    luma, chroma, black = (1., 1., 0.) if full_range else (255 / 219, 255 / 224, 16.)
    matrix = np.array([
        [luma, 0, 2 * (1 - red) * chroma, 0],
        [luma, -2 * blue * (1 - blue) / green * chroma, -2 * red * (1 - red) / green * chroma, 0],
        [luma, 2 * (1 - blue) * chroma, 0, 0],
    ])
    matrix[:, 3] = -matrix[:, 0] * black - (matrix[:, 1] + matrix[:, 2]) * 128
    return matrix.astype(np.float32)


def split_frame(data):
    """
    Args:
        data (bytes): One line of JSON, then the pixels

    Returns:
        tuple[dict, np.ndarray]: What the page says about the frame, and its bytes
    """
    end = data.find(b'\n', 0, 4096)
    if end < 0:
        raise RawFrameError('no header')
    try:
        meta = json.loads(data[:end])
    except ValueError as e:
        raise RawFrameError('broken header') from e
    pixels = np.frombuffer(data, dtype=np.uint8, offset=end + 1)
    if len(pixels) != meta['bytes']:
        raise RawFrameError(f'{len(pixels)} bytes of {meta["bytes"]}')
    return meta, pixels


def frame_to_rgb(meta, pixels):
    """
    Args:
        meta (dict): format, w, h, layout, primaries, matrix, full
        pixels (np.ndarray): The planes of the frame

    Returns:
        np.ndarray: RGB image, the same as a canvas of the page makes of it but for 2 of 255
    """
    if meta['primaries'] not in SRGB_PRIMARIES:
        raise RawFrameError(f'primaries {meta["primaries"]}')
    matrix = yuv_matrix(meta['matrix'], bool(meta['full']))
    width, height = meta['w'], meta['h']
    half = ((width + 1) // 2, (height + 1) // 2)

    def plane(index, columns, rows):
        try:
            offset, stride = meta['layout'][index]
        except IndexError as e:
            raise RawFrameError(f'no plane {index}') from e
        # The last row may end with its pixels, without the rest of the stride
        size = stride * (rows - 1) + columns
        view = pixels[offset:offset + size]
        if offset < 0 or stride < columns or len(view) != size:
            raise RawFrameError(f'plane {index} is not within the frame')
        return np.lib.stride_tricks.as_strided(view, (rows, columns), (stride, 1), writeable=False)

    if meta['format'] == 'I420':
        chroma = [plane(1, *half), plane(2, *half)]
    elif meta['format'] == 'NV12':
        both = plane(1, half[0] * 2, half[1])
        chroma = cv2.split(np.ascontiguousarray(both).reshape(half[1], half[0], 2))
    else:
        raise RawFrameError(f'pixel format {meta["format"]}')
    chroma = [cv2.resize(np.ascontiguousarray(p), (width, height), interpolation=cv2.INTER_LINEAR) for p in chroma]
    yuv = cv2.merge([np.ascontiguousarray(plane(0, width, height)), *chroma])
    return cv2.transform(yuv, matrix)
