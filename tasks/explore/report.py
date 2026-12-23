"""
Open-world exploration visual map renderer & structured progress summary.

Generates high-contrast annotated regional maps (新芽山谷 / 弗利斯城邦 / 夏露露村) directly from
`RouteRecord` + `assets/map/<plane>/objects.json` + `explore_extra.json` + the game map texture,
showing collected vs remaining 星律 / 乌咪 / 景观点 / 书籍 / 地图解谜 / 宝箱 / 野外奇波蛋 at a glance.

CLI:
    PYTHONPATH=. python -m tasks.explore.report --config apc --out log/explore
"""
import argparse
import json
import math
import os
import time
from dataclasses import asdict, dataclass
from typing import Dict, Iterable, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from alasio.logger import logger

from module.base.imread import imwrite
from tasks.explore.collectibles import (
    COLLECTIBLE_EXPLORE_EXP,
    COLLECTIBLE_PLANES,
    PUZZLE_OBJECT_KINDS,
    estimate_explore_level,
    estimate_oculus_level,
)
from tasks.map.keywords import MapPlane, Teleport
from tasks.map.resource.resource import load_map
from tasks.map.route.extra import reborn_egg_targets, scenic_targets
from tasks.map.route.record import RouteRecord
from tasks.map.route.target import select_targets

# Display order, Chinese labels, and vivid RGB pin colors for remaining targets
REPORT_CATEGORIES = (
    ('astraxiom', '星律', (255, 214, 70)),
    ('wumi', '乌咪', (120, 235, 130)),
    ('scenic', '景观点', (72, 218, 255)),
    ('readable', '书籍', (255, 165, 78)),
    ('puzzle', '解谜', (196, 130, 255)),
    ('chest', '宝箱', (255, 102, 118)),
    ('kibo_egg', '奇波蛋', (245, 245, 255)),
)

COLOR_DONE_DOT = (54, 214, 152)
COLOR_DONE_RING = (18, 72, 54)
COLOR_TELEPORT = (70, 226, 255)
COLOR_UNREACHABLE = (130, 138, 155)

_FONT_CANDIDATES = (
    '/root/.local/share/fonts/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
    '/System/Library/Fonts/PingFang.ttc',
    'C:/Windows/Fonts/msyh.ttc',
)


def _load_font(size: int):
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


@dataclass
class CategoryStats:
    category: str
    label: str
    done: int
    available: int
    unreachable: int
    total: int

    @property
    def pct(self) -> float:
        return round(100.0 * self.done / self.total, 1) if self.total else 100.0


@dataclass
class PlaneReport:
    plane: int
    name: str
    categories: Dict[str, CategoryStats]
    explore_exp_earned: int
    explore_level_est: int
    oculus_level_est: int
    core_done: int
    core_total: int

    @property
    def core_pct(self) -> float:
        return round(100.0 * self.core_done / self.core_total, 1) if self.core_total else 100.0

    def to_dict(self) -> dict:
        return {
            'plane': self.plane,
            'name': self.name,
            'core_done': self.core_done,
            'core_total': self.core_total,
            'core_pct': self.core_pct,
            'explore_exp_earned': self.explore_exp_earned,
            'explore_level_est': self.explore_level_est,
            'oculus_level_est': self.oculus_level_est,
            'categories': {
                k: {**asdict(v), 'pct': v.pct}
                for k, v in self.categories.items()
            },
        }


def plane_category_targets(plane: int) -> Dict[str, list]:
    """
    Collect all authoritative exploration targets on `plane` grouped by report category.
    """
    pid = MapPlane.find(plane).id
    out = {}
    for cat in ('astraxiom', 'wumi', 'readable', 'chest'):
        out[cat] = list(select_targets(pid, categories=[cat]))
    out['scenic'] = list(scenic_targets(pid))
    out['puzzle'] = list(select_targets(pid, categories=list(PUZZLE_OBJECT_KINDS)))
    eggs = list(select_targets(pid, categories=['kibo_egg'])) + list(reborn_egg_targets(pid))
    out['kibo_egg'] = eggs
    return out


def collect_plane_report(plane: int, record: RouteRecord) -> PlaneReport:
    """
    Compute per-category harvest statistics and estimated regional EXP/shrine milestones for `plane`.
    """
    plane_obj = MapPlane.find(plane)
    pid = plane_obj.id
    grouped = plane_category_targets(pid)
    stats: Dict[str, CategoryStats] = {}
    exp_earned = 0
    core_done = 0
    core_total = 0
    for cat, label, _ in REPORT_CATEGORIES:
        targets = grouped.get(cat, [])
        if not targets:
            continue
        summary = record.summary(targets)
        done_n = summary['known']
        st = CategoryStats(
            category=cat,
            label=label,
            done=done_n,
            available=summary['available'],
            unreachable=summary['unreachable'],
            total=len(targets),
        )
        stats[cat] = st
        exp_earned += done_n * COLLECTIBLE_EXPLORE_EXP.get(cat, 0)
        if cat in ('astraxiom', 'wumi', 'scenic', 'readable'):
            core_done += done_n
            core_total += len(targets)

    astr_done = stats['astraxiom'].done if 'astraxiom' in stats else 0
    return PlaneReport(
        plane=pid,
        name=plane_obj.cn,
        categories=stats,
        explore_exp_earned=exp_earned,
        explore_level_est=estimate_explore_level(pid, exp_earned),
        oculus_level_est=estimate_oculus_level(pid, astr_done),
        core_done=core_done,
        core_total=core_total,
    )


def _draw_pin(img: np.ndarray, cx: int, cy: int, cat: str, color: Tuple[int, int, int], r: int = 6):
    """Draw a high-contrast shape-coded pin for a remaining collectible."""
    outline = (18, 22, 30)
    if cat == 'astraxiom':
        # 4-point star
        pts = np.array([
            [cx, cy - r - 3], [cx + r // 2, cy - r // 2],
            [cx + r + 3, cy], [cx + r // 2, cy + r // 2],
            [cx, cy + r + 3], [cx - r // 2, cy + r // 2],
            [cx - r - 3, cy], [cx - r // 2, cy - r // 2],
        ], dtype=np.int32)
        cv2.fillPoly(img, [pts], color, lineType=cv2.LINE_AA)
        cv2.polylines(img, [pts], True, outline, 1, lineType=cv2.LINE_AA)
    elif cat in ('scenic', 'chest'):
        pts = np.array([
            [cx, cy - r - 1], [cx + r + 1, cy], [cx, cy + r + 1], [cx - r - 1, cy],
        ], dtype=np.int32)
        cv2.fillPoly(img, [pts], color, lineType=cv2.LINE_AA)
        cv2.polylines(img, [pts], True, outline, 1, lineType=cv2.LINE_AA)
    elif cat == 'puzzle':
        pts = np.array([
            [cx, cy - r - 1], [cx + r + 1, cy + r], [cx - r - 1, cy + r],
        ], dtype=np.int32)
        cv2.fillPoly(img, [pts], color, lineType=cv2.LINE_AA)
        cv2.polylines(img, [pts], True, outline, 1, lineType=cv2.LINE_AA)
    elif cat == 'readable':
        cv2.rectangle(img, (cx - r + 1, cy - r + 1), (cx + r - 1, cy + r - 1), color, -1, lineType=cv2.LINE_AA)
        cv2.rectangle(img, (cx - r + 1, cy - r + 1), (cx + r - 1, cy + r - 1), outline, 1, lineType=cv2.LINE_AA)
    else:
        cv2.circle(img, (cx, cy), r, color, -1, lineType=cv2.LINE_AA)
        cv2.circle(img, (cx, cy), r, outline, 1, lineType=cv2.LINE_AA)


def render_explore_map(
    plane: int,
    record: RouteRecord,
    width: int = 1600,
    categories: Optional[Iterable[str]] = None,
) -> Tuple[np.ndarray, PlaneReport]:
    """
    Render an annotated exploration map (RGB uint8) for `plane` showing collected vs remaining
    collectibles over the official game map texture.
    """
    report = collect_plane_report(plane, record)
    pid = report.plane
    grouped = plane_category_targets(pid)
    cat_filter = set(categories) if categories is not None else {c for c, _, _ in REPORT_CATEGORIES}

    map_img = load_map(pid)
    tex = map_img.image
    th, tw = tex.shape[:2]

    # Collect image coordinates of all plotted objects + teleports to compute a clean crop window
    all_pts: List[Tuple[float, float]] = []
    for cat, targets in grouped.items():
        if cat not in cat_filter:
            continue
        for t in targets:
            all_pts.append(map_img.world_to_image(*t.position))
    teleports = [
        tp for tp in Teleport.instances.values()
        if not tp.is_gate and tp.landing and tp.arrival_plane_id == pid
    ]
    for tp in teleports:
        all_pts.append(map_img.world_to_image(*tp.landing))

    if all_pts:
        us = [p[0] for p in all_pts]
        vs = [p[1] for p in all_pts]
        pad_x = max(80.0, (max(us) - min(us)) * 0.08)
        pad_y = max(80.0, (max(vs) - min(vs)) * 0.08)
        x0 = max(0, int(math.floor(min(us) - pad_x)))
        x1 = min(tw, int(math.ceil(max(us) + pad_x)))
        y0 = max(0, int(math.floor(min(vs) - pad_y)))
        y1 = min(th, int(math.ceil(max(vs) + pad_y)))
    else:
        x0, y0, x1, y1 = 0, 0, tw, th

    crop = tex[y0:y1, x0:x1]
    cw, ch = max(1, x1 - x0), max(1, y1 - y0)
    scale = width / float(cw)
    map_h = max(320, int(round(ch * scale)))
    resized = cv2.resize(crop, (width, map_h), interpolation=cv2.INTER_AREA)
    # Subtle dimming so bright pins and emerald done markers pop with high legibility
    canvas_map = (resized.astype(np.float32) * 0.62).astype(np.uint8)

    def to_px(pos):
        u, v = map_img.world_to_image(*pos)
        return int(round((u - x0) * scale)), int(round((v - y0) * scale))

    # 1. Draw teleports first (underneath collectible pins)
    for tp in teleports:
        px, py = to_px(tp.landing)
        if 0 <= px < width and 0 <= py < map_h:
            cv2.rectangle(canvas_map, (px - 5, py - 5), (px + 5, py + 5), COLOR_TELEPORT, 2, lineType=cv2.LINE_AA)

    # 2. Draw collected targets (translucent emerald dots)
    done_layer = canvas_map.copy()
    for cat, _, _ in REPORT_CATEGORIES:
        if cat not in cat_filter:
            continue
        for t in grouped.get(cat, []):
            entry = record.entries.get(t.key, {})
            if entry.get('taken'):
                px, py = to_px(t.position)
                if 0 <= px < width and 0 <= py < map_h:
                    cv2.circle(done_layer, (px, py), 5, COLOR_DONE_DOT, -1, lineType=cv2.LINE_AA)
                    cv2.circle(done_layer, (px, py), 5, COLOR_DONE_RING, 1, lineType=cv2.LINE_AA)
    cv2.addWeighted(done_layer, 0.85, canvas_map, 0.15, 0.0, dst=canvas_map)

    # 3. Draw remaining targets on top with distinct category colors & shapes
    color_lookup = {cat: col for cat, _, col in REPORT_CATEGORIES}
    for cat in ('kibo_egg', 'chest', 'puzzle', 'readable', 'scenic', 'wumi', 'astraxiom'):
        if cat not in cat_filter:
            continue
        col = color_lookup[cat]
        for t in grouped.get(cat, []):
            entry = record.entries.get(t.key, {})
            if entry.get('taken'):
                continue
            px, py = to_px(t.position)
            if 0 <= px < width and 0 <= py < map_h:
                pin_col = COLOR_UNREACHABLE if entry.get('status') == 'unreachable' else col
                _draw_pin(canvas_map, px, py, cat, pin_col, r=5 if cat in ('kibo_egg', 'puzzle') else 6)

    # 4. Compose header HUD + footer legend via PIL for razor-sharp CJK text
    header_h = 84
    footer_h = 56
    full = np.full((header_h + map_h + footer_h, width, 3), (15, 20, 30), dtype=np.uint8)
    full[header_h:header_h + map_h, :] = canvas_map
    pil_img = Image.fromarray(full)
    draw = ImageDraw.Draw(pil_img)

    font_title = _load_font(28)
    font_sub = _load_font(18)
    font_leg = _load_font(16)

    title_txt = (
        f'APC 大世界探索进度 · {report.name}   '
        f'核心收集 {report.core_done}/{report.core_total} ({report.core_pct:.1f}%)'
    )
    draw.text((24, 14), title_txt, fill=(242, 248, 255), font=font_title)

    parts = []
    for cat, label, _ in REPORT_CATEGORIES:
        st = report.categories.get(cat)
        if st:
            parts.append(f'{label} {st.done}/{st.total}')
    sub_txt = '  |  '.join(parts)
    draw.text((24, 50), sub_txt, fill=(168, 206, 232), font=font_sub)

    # Right-aligned timestamp / EXP badge
    stamp = f'探索经验≈{report.explore_exp_earned}  ·  {time.strftime("%Y-%m-%d %H:%M")}'
    draw.text((max(width - 370, 620), 18), stamp, fill=(130, 224, 210), font=font_sub)

    # Footer legend
    fy = header_h + map_h + 18
    lx = 24
    legend_items = [('已收割', COLOR_DONE_DOT)] + [
        (f'待收·{label}', col) for cat, label, col in REPORT_CATEGORIES if cat in report.categories
    ] + [('传送点', COLOR_TELEPORT)]
    for label, col in legend_items:
        draw.ellipse((lx, fy + 2, lx + 14, fy + 16), fill=col, outline=(25, 32, 44))
        draw.text((lx + 20, fy - 1), label, fill=(215, 226, 238), font=font_leg)
        lx += 26 + len(label) * 16 + 18

    return np.asarray(pil_img), report


def export_explore_report(
    config_name: str = 'apc',
    out_dir: str = 'log/explore',
    planes: Iterable[int] = COLLECTIBLE_PLANES,
    width: int = 1600,
) -> dict:
    """
    Export per-plane annotated PNG maps and a unified JSON summary for `config_name`.
    """
    os.makedirs(out_dir, exist_ok=True)
    record = RouteRecord.for_config(config_name)
    summary = {
        'config': config_name,
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'planes': {},
        'files': {},
    }
    for plane in planes:
        pid = MapPlane.find(plane).id
        try:
            img, rep = render_explore_map(pid, record, width=width)
        except FileNotFoundError:
            rep = collect_plane_report(pid, record)
            summary['planes'][str(pid)] = rep.to_dict()
            continue
        png_path = os.path.join(out_dir, f'{config_name}_{pid}.png')
        imwrite(png_path, cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
        summary['planes'][str(pid)] = rep.to_dict()
        summary['files'][str(pid)] = png_path
        logger.info(f'ExploreReport: wrote {png_path} ({rep.name} core {rep.core_done}/{rep.core_total})')

    json_path = os.path.join(out_dir, f'{config_name}_summary.json')
    with open(json_path, 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    summary['summary_file'] = json_path
    return summary


def main():
    parser = argparse.ArgumentParser(description='Render open-world exploration progress maps')
    parser.add_argument('--config', default='apc')
    parser.add_argument('--out', default='log/explore')
    parser.add_argument('--width', type=int, default=1600)
    args = parser.parse_args()
    res = export_explore_report(config_name=args.config, out_dir=args.out, width=args.width)
    for pid, pdata in res['planes'].items():
        cats = ', '.join(f"{v['label']}:{v['done']}/{v['total']}" for v in pdata['categories'].values())
        print(f"{pdata['name']}({pid}) core={pdata['core_done']}/{pdata['core_total']} ({pdata['core_pct']}%) | {cats}")
    print(f"Summary: {res['summary_file']}")


if __name__ == '__main__':
    main()
