"""
Grey images of the map textures, what the big map is matched against (tasks/map/bigmap/view.py).

    python -m tasks.map.bigmap.generate --data /path/to/AzurPromiliaData/apc [--plane 100000 --plane 101000]
    python -m tasks.map.bigmap.generate --textures /path/to/exported/minimap

`--data` is the APC projection of AzurPromiliaData, its map_textures.json lists the minimap textures
(kind 'tile' with row / col for the tiled maps, 'map' for a single picture). `--textures` is a folder of
textures exported from the client, tex_miniMap_<plane>_<row>_<col>.png or tex_miniMap_<plane>.png.
Tiles: row 0 = north, col 0 = west.

The output is assets/map/bigmap/texture/<plane>.webp: grey, 0.25 px per declared map px (2048 px for the
8192 px maps of 新芽山谷 and 弗利斯城邦), lossy WebP, matching does not see the compression; and
texture.json with the source textures and their sha256.

With `--data`, assets/map/bigmap/markers.json gets the static markers of the planes (world_markers of the
projection: world_filter_mark rows placed in a scene): {plane: [[marker id, MapMarkerType id, x, z], ...]}.
"""
import argparse
import hashlib
import json
import os
import re
import sys

import cv2
import numpy as np

from module.base.imread import imread, imwrite

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
OUTPUT = os.path.join(ROOT, 'assets', 'map', 'bigmap', 'texture')
# Image px per declared map px (world_area.mapSize)
IMAGE_SCALE = 0.25
WEBP_QUALITY = 90
PLANES = (100000, 101000, 200000, 701001)


def sha256(file):
    with open(file, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def find_exported(folder, plane):
    """
    Returns:
        dict: {(row, col): (file, name)} of a tiled map, or {(): (file, name)} of a single picture
    """
    tiles = {}
    single = None
    regex_tile = re.compile(rf'tex_miniMap_{plane}_(\d+)_(\d+)\.(png|webp)$')
    regex_single = re.compile(rf'tex_miniMap_{plane}\.(png|webp)$')
    for path, _, files in os.walk(folder):
        for file in sorted(files):
            res = regex_tile.match(file)
            if res:
                tiles[(int(res.group(1)), int(res.group(2)))] = (os.path.join(path, file), file)
                continue
            if regex_single.match(file) and single is None:
                single = (os.path.join(path, file), file)
    if tiles:
        return tiles
    if single:
        return {(): single}
    return {}


def find_projection(folder, plane):
    """
    Returns:
        dict: {(row, col): (file, asset path)} of a tiled map, or {(): (file, asset path)} of a single picture
    """
    with open(os.path.join(folder, 'map_textures.json'), encoding='utf-8') as f:
        rows = json.load(f)
    tiles = {}
    single = None
    for row in rows:
        if row.get('plane') != plane:
            continue
        file = os.path.join(folder, row['file'])
        if row['kind'] == 'tile':
            tiles[(row['row'], row['col'])] = (file, row['asset_path'])
        elif row['kind'] == 'map' and single is None:
            single = (file, row['asset_path'])
    if tiles:
        return tiles
    if single:
        return {(): single}
    return {}


def static_markers(folder, planes):
    """
    Returns:
        dict: {plane id (str): [[marker id, MapMarkerType id, x, z], ...]}, sorted by marker id
    """
    with open(os.path.join(folder, 'world_markers.json'), encoding='utf-8') as f:
        rows = json.load(f)
    out = {}
    for row in rows:
        if row.get('template') or row.get('plane') not in planes or not row.get('position'):
            continue
        x, _, z = row['position']
        out.setdefault(str(row['plane']), []).append([int(row['id']), int(row['type']), round(x, 2), round(z, 2)])
    return {plane: sorted(markers) for plane, markers in sorted(out.items())}


def load_rgb(file):
    image = imread(file, cv2.IMREAD_UNCHANGED)
    if image is None:
        raise FileNotFoundError(file)
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
    return cv2.cvtColor(image[:, :, :3], cv2.COLOR_BGR2RGB)


def generate(plane, textures):
    """
    Args:
        plane (MapPlane):
        textures (dict): From find_exported() or find_projection()

    Returns:
        dict: Record of texture.json
    """
    if not textures:
        raise FileNotFoundError(f'No texture of {plane}')
    width, height = plane.texture_size
    # image px per decoded texture px
    scale = IMAGE_SCALE * plane.map_size[0] / width
    out_w, out_h = int(round(width * scale)), int(round(height * scale))

    if () in textures:
        file, _ = textures[()]
        image = load_rgb(file)
        if image.shape[1] != width or image.shape[0] != height:
            raise ValueError(f'{file} is {image.shape[1]}x{image.shape[0]}, expected {width}x{height}')
        image = cv2.resize(image, (out_w, out_h), interpolation=cv2.INTER_AREA)
    else:
        rows, cols, cell = plane.tiles
        if len(textures) != rows * cols:
            raise ValueError(f'{plane} has {rows}x{cols} tiles, found {len(textures)}')
        out_cell = int(round(cell * scale))
        image = np.zeros((rows * out_cell, cols * out_cell, 3), dtype=np.uint8)
        for (row, col), (file, _) in textures.items():
            tile = cv2.resize(load_rgb(file), (out_cell, out_cell), interpolation=cv2.INTER_AREA)
            image[row * out_cell:(row + 1) * out_cell, col * out_cell:(col + 1) * out_cell] = tile

    grey = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    os.makedirs(OUTPUT, exist_ok=True)
    output = os.path.join(OUTPUT, f'{plane.id}.webp')
    imwrite(output, grey, [cv2.IMWRITE_WEBP_QUALITY, WEBP_QUALITY])
    print(f'{plane} {plane.cn}: {len(textures)} texture(s) -> {output} {grey.shape[1]}x{grey.shape[0]}')
    return {
        'plane': plane.id,
        'file': f'{plane.id}.webp',
        'size': [grey.shape[1], grey.shape[0]],
        'image_scale': scale,
        'source': [
            {'texture': os.path.basename(name), 'sha256': sha256(file)}
            for _, (file, name) in sorted(textures.items())
        ],
    }


def main():
    parser = argparse.ArgumentParser(prog='python -m tasks.map.bigmap.generate')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--data', help='APC projection of AzurPromiliaData, the folder of map_textures.json')
    source.add_argument('--textures', help='folder of minimap textures exported from the client')
    parser.add_argument('--plane', type=int, action='append', default=[], help='plane id, repeatable')
    args = parser.parse_args()

    sys.path.insert(0, ROOT)
    from tasks.map.keywords import MapPlane

    index_file = os.path.join(OUTPUT, 'texture.json')
    index = {}
    if os.path.exists(index_file):
        with open(index_file, encoding='utf-8') as f:
            index = {row['plane']: row for row in json.load(f)}
    for plane in args.plane or PLANES:
        if args.data:
            textures = find_projection(args.data, plane)
        else:
            textures = find_exported(args.textures, plane)
        index[plane] = generate(MapPlane.find(plane), textures)
    with open(index_file, 'w', encoding='utf-8') as f:
        json.dump([index[k] for k in sorted(index)], f, ensure_ascii=False, indent=1)
        f.write('\n')
    if args.data:
        markers = static_markers(args.data, set(index))
        file = os.path.join(os.path.dirname(OUTPUT), 'markers.json')
        with open(file, 'w', encoding='utf-8') as f:
            f.write('{\n' + ',\n'.join(
                f' "{plane}": [\n' + ',\n'.join(f'  {json.dumps(m)}' for m in rows) + '\n ]'
                for plane, rows in markers.items()) + '\n}\n')
        print(f'{file}: {sum(len(v) for v in markers.values())} static markers')


if __name__ == '__main__':
    main()
