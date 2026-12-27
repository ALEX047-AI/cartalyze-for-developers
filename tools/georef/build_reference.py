"""Эталонные узлы сетки градусов (проверочные точки привязки) для листов Mesa 1915 и Downey 1927.

Метод — как у углов рамки в Research Dataset 1.0: по увеличенным фрагментам вручную определяется, какая линия
образует узел и где она примерно проходит (подсказка: смещение от прогноза по 4 углам, сторона засечки); затем
поиск минимума яркости поперёк линии в окне ±3 пикс. с субпиксельной параболой. Узлы, где линия не видна или
неоднозначна (городская застройка, засечка пересекается с горизонталями), не размечаются. Каждый узел проверен
по увеличенному фрагменту с отметкой найденного положения.

    python tools/georef/build_reference.py            # пишет tools/georef/ref_nodes_<лист>.json
Каталог набора данных — переменная CARTALYZE_DATASET_DIR (по умолчанию как в tools/dataset/common.py).
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cartalyze.georeference import node_directions  # noqa: E402
from tools.dataset.common import DEFAULT_ROOT  # noqa: E402

Image.MAX_IMAGE_PIXELS = None
HERE = Path(__file__).resolve().parent
S5 = 5 / 60
# (долгота, широта, вид узла, подсказка dx, dy в пикселях вдоль востока/юга, сторона засечки: +1 внутрь листа)
HINTS = {
    'mesa_1915': [
        (-112 + S5, 33.25, 'S', 0, 0, 1), (-112 + 2 * S5, 33.25, 'S', 3, 0, 1),
        (-112 + S5, 33.5, 'N', 0, 0, 1), (-112 + 2 * S5, 33.5, 'N', 0, 0, 1),
        (-112, 33.25 + S5, 'W', 0, 0, 1), (-112, 33.25 + 2 * S5, 'W', 0, 0, 1),
        (-111.75, 33.25 + S5, 'E', 0, 0, 1), (-111.75, 33.25 + 2 * S5, 'E', 0, 0, 1),
        (-112 + S5, 33.25 + S5, 'in', 0, 0, 0), (-112 + 2 * S5, 33.25 + S5, 'in', 0, 0, 0),
        (-112 + S5, 33.25 + 2 * S5, 'in', 0, 0, 0),
        # (-112 + 2*S5, 33.25 + 2*S5) — кварталы города Меса, линия сетки не видна
    ],
    'downey_1927': [
        (-118.25 + S5, 33.75, 'S', -5.5, -2, 1), (-118.25 + 2 * S5, 33.75, 'S', -2, -1, 1),
        (-118.25 + S5, 34.0, 'N', -2.6, 1, 1), (-118.25 + 2 * S5, 34.0, 'N', -4.4, 0, 1),
        (-118.25, 33.75 + S5, 'W', 0, 1, 1), (-118.25, 33.75 + 2 * S5, 'W', 0, 0, 1),
        (-118.0, 33.75 + S5, 'E', 0, 0, 1),
        # (-118.0, 33.75 + 2*S5) — засечка сливается с горизонталями; внутренних крестов на листе нет
    ],
}


def line_offset(patch, radius, ring=5):
    prof = np.median(patch, axis=0)
    n, c = len(prof), len(prof) // 2
    score = np.full(n, np.inf)
    score[ring:n - ring] = prof[ring:n - ring] - 0.5 * (prof[:n - 2 * ring] + prof[2 * ring:])
    lo, hi = c - radius, c + radius + 1
    idx = lo + int(np.argmin(score[lo:hi]))
    if not np.isfinite(score[idx]) or score[idx] >= 0:
        return None
    a, b, cc = score[idx - 1], score[idx], score[idx + 1]
    den = a - 2 * b + cc
    return idx - c + (0.5 * (a - cc) / den if np.isfinite(a) and np.isfinite(cc) and den > 0 else 0.0)


def refine(img, corners_px, corners_ll, lon, lat, kind, dx, dy, side, radius=3):
    from cartalyze.georeference import graticule_nodes
    pred = next(n['pixel'] for n in graticule_nodes(corners_px, corners_ll, S5)
                if np.allclose(n['lonlat'], (lon, lat), atol=1e-6))
    ex, ey = node_directions(corners_px, corners_ll, (lon, lat))
    ex, ey = ex / np.linalg.norm(ex), ey / np.linalg.norm(ey)
    c = np.asarray(pred) + dx * ex + dy * ey

    def sample(e1, e2, s, t):
        ss, tt = np.meshgrid(s, t)
        return cv2.remap(img, (c[0] + ss * e1[0] + tt * e2[0]).astype(np.float32),
                         (c[1] + ss * e1[1] + tt * e2[1]).astype(np.float32), cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_REPLICATE)
    s = np.arange(-30, 31, dtype=float)
    band = np.r_[np.arange(-30, -6), np.arange(7, 31)].astype(float)
    tick = np.arange(2, 9, dtype=float)
    inward = {'S': -1, 'N': 1, 'W': 1, 'E': -1}
    if kind == 'in':
        a, b = line_offset(sample(ex, ey, s, band), radius), line_offset(sample(ey, ex, s, band), radius)
    elif kind in ('N', 'S'):
        a = line_offset(sample(ex, ey, s, inward[kind] * side * tick), radius)
        b = line_offset(sample(ey, ex, s, band), radius, ring=6)
    else:
        b = line_offset(sample(ey, ex, s, inward[kind] * side * tick), radius)
        a = line_offset(sample(ex, ey, s, band), radius, ring=6)
    return None if a is None or b is None else c + a * ex + b * ey


def main(name, root=DEFAULT_ROOT):
    d = json.load(open(Path(root) / f'annotations/commons_{name}_neatline_gcps.json', encoding='utf-8'))
    cpx = np.array([p['pixel'] for p in d['points']], float)
    cll = np.array([p['lonlat'] for p in d['points']], float)
    img = np.asarray(Image.open(Path(root) / d['image']).convert('L'), np.float32)
    pts = []
    for lon, lat, kind, dx, dy, side in HINTS[name]:
        p = refine(img, cpx, cll, lon, lat, kind, dx, dy, side)
        if p is not None:
            pts.append({'id': f'{kind}_{lon:.4f}_{lat:.4f}', 'kind': kind, 'pixel': [round(float(v), 2) for v in p],
                        'lonlat': [round(lon, 6), round(lat, 6)]})
    json.dump({'image': d['image'], 'sheet': d['sheet'], 'crs_lonlat': d['crs_lonlat'],
               'method': 'Ручная подсказка линии по увеличенным фрагментам + поиск минимума яркости ±3 пикс. '
                         '(tools/georef/build_reference.py); каждый узел проверен визуально',
               'points': pts}, open(HERE / f'ref_nodes_{name}.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return pts


if __name__ == '__main__':
    for n in HINTS:
        print(n, len(main(n)), 'узлов')
