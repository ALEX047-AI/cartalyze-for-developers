"""Геометрический анализ маски различий: связные области и их характеристики.

ВАЖНО: это геометрия маски, а не семантическое распознавание. Область не является «зданием» или «дорогой»:
такой вывод требует размеченных данных и модели распознавания (CT-14), которых в Cartalyze нет.
"""
from __future__ import annotations

import csv
from pathlib import Path

import cv2
import numpy as np

from .geo import GeoRef, distance_m, pixel_area_m2
from .i18n import tr

COLUMNS = ['id', 'pixels', 'area_m2', 'bbox_x', 'bbox_y', 'bbox_w', 'bbox_h', 'centroid_x', 'centroid_y',
           'perimeter_px', 'compactness', 'elongation', 'solidity', 'nearest_neighbour', 'nearest_unit', 'roi_ids']


def analyze_objects(changes: np.ndarray, georef: GeoRef | None = None, rois=(), min_pixels: int = 1,
                    limit: int = 1000) -> list[dict]:
    """Характеристики связных областей маски (8-связность), по убыванию площади.

    compactness = 4πA/P² (1 — круг), elongation = отношение осей эквивалентного эллипса (≥1),
    solidity = A / площадь выпуклой оболочки. Площадь в м² и расстояния в м — только при геопривязке с CRS.
    rois: аннотации kind='roi' с rect=[x, y, w, h] в пикселях эталона.
    """
    mask = np.asarray(changes, dtype=bool)
    if mask.ndim != 2:
        raise ValueError(tr('Маска должна быть двумерной'))
    n, labels, stats, cents = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    order = [i for i in sorted(range(1, n), key=lambda i: -int(stats[i, cv2.CC_STAT_AREA]))
             if stats[i, cv2.CC_STAT_AREA] >= min_pixels][:limit]
    roi_rects = [(a['id'], a['rect']) for a in rois if a.get('kind') == 'roi']
    items: list[dict] = []
    for rank, i in enumerate(order, 1):
        x, y, w, h, area = (int(v) for v in stats[i])
        comp = (labels[y:y + h, x:x + w] == i).astype(np.uint8)
        cnts, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        cnt = max(cnts, key=cv2.contourArea)
        perim = float(cv2.arcLength(cnt, True))
        hull_area = float(cv2.contourArea(cv2.convexHull(cnt))) or float(area)
        elong = 1.0
        if len(cnt) >= 5:
            (_, _), (ma, mi), _ = cv2.fitEllipse(cnt)
            elong = float(max(ma, mi) / max(min(ma, mi), 1e-9))
        cx, cy = float(cents[i][0]), float(cents[i][1])
        item = {'id': rank, 'pixels': area, 'bbox': [x, y, w, h], 'centroid': [cx, cy], 'perimeter_px': perim,
                'compactness': float(min(1.0, 4 * np.pi * area / perim ** 2)) if perim > 0 else None,
                'elongation': elong, 'solidity': float(min(1.0, area / hull_area)),
                'roi_ids': [rid for rid, (rx, ry, rw, rh) in roi_rects if rx <= cx <= rx + rw and ry <= cy <= ry + rh]}
        a_m2 = pixel_area_m2(georef, area)
        item['area_m2'] = a_m2
        items.append(item)
    _nearest(items, georef)
    return items


def _nearest(items: list[dict], georef: GeoRef | None) -> None:
    pts = np.array([it['centroid'] for it in items], float)
    for k, it in enumerate(items):
        it['nearest_neighbour'] = it['nearest_unit'] = None
        if len(items) < 2:
            continue
        d = np.hypot(*(pts - pts[k]).T)
        d[k] = np.inf
        j = int(np.argmin(d))
        if georef is not None and georef.crs:
            p = georef.pixel_to_xy([pts[k] - 0.5, pts[j] - 0.5])     # центр масс уже в системе центров пикселей
            it['nearest_neighbour'], it['nearest_unit'] = distance_m(p[0], p[1], georef.crs), tr('м')
        else:
            it['nearest_neighbour'], it['nearest_unit'] = float(d[j]), tr('пикс.')


def export_objects_csv(items: list[dict], path: str | Path) -> Path:
    """CSV (UTF-8 с BOM для Excel); пустые значения — нет данных (например, нет геопривязки)."""
    p = Path(path)
    with p.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f, delimiter=';')
        w.writerow(COLUMNS)
        for it in items:
            b, c = it['bbox'], it['centroid']
            w.writerow([it['id'], it['pixels'], '' if it['area_m2'] is None else f'{it["area_m2"]:.3f}', *b,
                        f'{c[0]:.2f}', f'{c[1]:.2f}', f'{it["perimeter_px"]:.2f}',
                        '' if it['compactness'] is None else f'{it["compactness"]:.4f}', f'{it["elongation"]:.3f}',
                        f'{it["solidity"]:.4f}',
                        '' if it['nearest_neighbour'] is None else f'{it["nearest_neighbour"]:.3f}',
                        it['nearest_unit'] or '', ','.join(map(str, it['roi_ids']))])
    if not p.is_file() or p.stat().st_size == 0:
        raise OSError(tr('CSV не записан'))
    return p


def change_regions(changes: np.ndarray, georef: GeoRef | None = None, min_pixels: int = 1,
                   limit: int = 500, simplify_px: float = 1.0) -> list[dict]:
    """Области изменений как полигоны: связные компоненты маски (8-связность), по убыванию площади.

    Возвращает id (1..N), bbox [x, y, w, h], centroid, pixels, area_m2 (None без проекционной CRS),
    key (стабильный ключ по bbox — для хранения статуса проверки) и polygon (внешний контур в пикселях,
    упрощённый Дугласом–Пейкером с допуском simplify_px).
    """
    mask = np.asarray(changes, dtype=bool)
    if mask.ndim != 2:
        raise ValueError(tr('Маска должна быть двумерной'))
    n, labels, stats, cents = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    order = [i for i in sorted(range(1, n), key=lambda i: -int(stats[i, cv2.CC_STAT_AREA]))
             if stats[i, cv2.CC_STAT_AREA] >= min_pixels][:limit]
    out: list[dict] = []
    for rank, i in enumerate(order, 1):
        x, y, w, h, area = (int(v) for v in stats[i])
        comp = (labels[y:y + h, x:x + w] == i).astype(np.uint8)
        cnts, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cnt = max(cnts, key=cv2.contourArea)
        if simplify_px > 0 and len(cnt) > 8:
            cnt = cv2.approxPolyDP(cnt, simplify_px, True)
        ring = (cnt.reshape(-1, 2) + [x, y]).astype(float).tolist()
        if len(ring) < 3:                        # одиночный пиксель/линия: контур по границам bbox
            ring = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
        out.append({'id': rank, 'key': f'{x},{y},{w},{h}', 'bbox': [x, y, w, h],
                    'centroid': [float(cents[i][0]), float(cents[i][1])], 'pixels': area,
                    'area_m2': pixel_area_m2(georef, area), 'polygon': ring})
    return out
