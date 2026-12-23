"""APC in a folder with Chinese letters: OpenCV cannot open files there on Windows, module/base/imread.py can."""
import ast
import shutil
from pathlib import Path

import cv2
import numpy as np
from alasio.ext import env

from module.base.imread import imread, imwrite

TEXTURE = Path(str(env.PROJECT_ROOT)) / 'assets/map/bigmap/texture/100000.webp'


def test_map_below_a_chinese_folder(tmp_path):
    folder = tmp_path / '管理员' / 'デスクトップ'
    folder.mkdir(parents=True)
    file = folder / '100000.webp'
    shutil.copy(TEXTURE, file)
    image = imread(file, cv2.IMREAD_GRAYSCALE)
    assert image is not None and np.array_equal(image, imread(TEXTURE, cv2.IMREAD_GRAYSCALE))

    imwrite(folder / '图.png', image[:50, :80])
    assert np.array_equal(imread(str(folder / '图.png'), cv2.IMREAD_GRAYSCALE), image[:50, :80])


def test_as_opencv_reads(tmp_path):
    file = tmp_path / 'a.png'
    imwrite(file, np.random.default_rng(0).integers(0, 255, (20, 30, 4), dtype=np.uint8))
    for flags in (cv2.IMREAD_COLOR, cv2.IMREAD_GRAYSCALE, cv2.IMREAD_UNCHANGED):
        assert np.array_equal(imread(file, flags), cv2.imread(str(file), flags))
    assert np.array_equal(imread(file), cv2.imread(str(file)))


def test_no_image(tmp_path):
    empty, text = tmp_path / 'empty.webp', tmp_path / 'text.webp'
    empty.write_bytes(b'')
    text.write_bytes(b'no image')
    assert imread(tmp_path / 'missing.webp') is None and imread(empty) is None and imread(text) is None


def test_no_other_reader():
    found = []
    for base in ('module', 'tasks'):
        for file in sorted((Path(str(env.PROJECT_ROOT)) / base).rglob('*.py')):
            for node in ast.walk(ast.parse(file.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Attribute) and node.attr in ('imread', 'imwrite') \
                        and isinstance(node.value, ast.Name) and node.value.id == 'cv2':
                    found.append(f'{file.name}:{node.lineno}')
    assert not found, f'module.base.imread instead: {found}'
