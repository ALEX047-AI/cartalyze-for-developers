"""Статистика по областям интереса, расстояния, кластеризация и ряды динамики.

Принципы:
* статистика считается только по ВАЛИДНОЙ области: ROI ∩ valid ∩ ¬NoData; знаменатель доли указан явно;
* площадь в м² — только при привязке с проекционной CRS (см. :func:`cartalyze.geo.pixel_area_m2`), иначе px;
* пустая ROI или отсутствие CRS дают результат с предупреждениями, а не исключение;
* кластеризация детерминирована при фиксированном seed (параметры возвращаются вместе с результатом).
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import cv2
import numpy as np

from .geo import GeoRef, pixel_area_m2
from .i18n import language, tr


def _roi_mask(roi, shape: tuple[int, int]) -> np.ndarray:
    h, w = shape
    m = np.zeros((h, w), np.uint8)
    if roi is None:
        m[:] = 1
    elif isinstance(roi, dict):
        geom = roi.get('geometry', roi)
        if geom.get('type') != 'Polygon':
            raise ValueError(tr('ROI-полигон: GeoJSON Polygon в пикселях'))
        cv2.fillPoly(m, [np.round(np.asarray(geom['coordinates'][0], float)).astype(np.int32)], 1)
        for hole in geom['coordinates'][1:]:
            cv2.fillPoly(m, [np.round(np.asarray(hole, float)).astype(np.int32)], 0)
    else:
        x, y, rw, rh = (float(v) for v in roi)
        if rw <= 0 or rh <= 0:
            return m.astype(bool)
        x0, y0 = max(0, int(round(x))), max(0, int(round(y)))
        x1, y1 = min(w, int(round(x + rw))), min(h, int(round(y + rh)))
        if x1 > x0 and y1 > y0:
            m[y0:y1, x0:x1] = 1
    return m.astype(bool)


def roi_statistics(mask: np.ndarray, valid: np.ndarray | None = None, roi=None, georef: GeoRef | None = None,
                   nodata_mask: np.ndarray | None = None, min_object_pixels: int = 1) -> dict:
    """Доля, площадь, число объектов и плотность маски внутри ROI.

    roi: None (весь растр), прямоугольник [x, y, w, h] в пикселях или GeoJSON Polygon в пикселях.
    """
    m = np.asarray(mask, dtype=bool)
    if m.ndim != 2:
        raise ValueError(tr('Маска должна быть двумерной'))
    warnings: list[str] = []
    region = _roi_mask(roi, m.shape)
    if valid is not None:
        valid = np.asarray(valid, dtype=bool)
        if valid.shape != m.shape:
            raise ValueError(tr('valid не совпадает по размеру с маской'))
        region &= valid
    nodata_px = 0
    if nodata_mask is not None:
        nd = np.asarray(nodata_mask, dtype=bool)
        if nd.shape != m.shape:
            raise ValueError(tr('nodata_mask не совпадает по размеру с маской'))
        nodata_px = int((region & nd).sum())
        region &= ~nd
    denom = int(region.sum())
    hit = m & region
    changed = int(hit.sum())
    n, _, stats, cents = cv2.connectedComponentsWithStats(hit.astype(np.uint8), connectivity=8)
    keep = [i for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] >= min_object_pixels]
    out = {'denominator_pixels': denom, 'denominator': 'ROI ∩ valid ∩ ¬NoData', 'nodata_pixels_excluded': nodata_px,
           'mask_pixels': changed, 'fraction': (changed / denom) if denom else None, 'objects': len(keep),
           'units': 'px', 'area': float(changed), 'valid_area': float(denom), 'density': None,
           'density_units': None, 'warnings': warnings,
           'centroids_px': [[float(cents[i][0]), float(cents[i][1])] for i in keep]}
    if denom == 0:
        warnings.append(tr('Пустая ROI: нет валидных пикселей (ROI вне растра, NoData или неперекрытие)'))
        return out
    px_m2 = pixel_area_m2(georef, 1)
    if px_m2 is None:
        warnings.append(tr('Нет проекционной CRS: площади в пикселях, плотность на 10⁶ px (условные единицы)'))
        out['density'] = len(keep) / denom * 1e6
        out['density_units'] = 'objects/10^6 px'
    else:
        out.update(units='m2', area=changed * px_m2, valid_area=denom * px_m2,
                   density=len(keep) / (denom * px_m2 / 1e6), density_units='objects/km2')
    return out


def nearest_neighbour_distances(points) -> np.ndarray:
    """Расстояние от каждой точки до ближайшей другой (в единицах координат); для <2 точек — пусто."""
    p = np.asarray(points, float).reshape(-1, 2)
    if len(p) < 2:
        return np.zeros(0)
    d = np.sqrt(((p[:, None, :] - p[None, :, :]) ** 2).sum(-1))
    np.fill_diagonal(d, np.inf)
    return d.min(axis=1)


def distance_summary(points, unit: str = 'px') -> dict:
    d = nearest_neighbour_distances(points)
    if not len(d):
        return {'count': int(len(np.asarray(points).reshape(-1, 2))), 'unit': unit, 'mean_nn': None,
                'median_nn': None, 'min_nn': None, 'max_nn': None}
    return {'count': len(d), 'unit': unit, 'mean_nn': float(d.mean()), 'median_nn': float(np.median(d)),
            'min_nn': float(d.min()), 'max_nn': float(d.max())}


def dbscan(points, eps: float, min_samples: int = 3, seed: int = 0) -> dict:
    """DBSCAN (собственная реализация, O(n²)). Метки: -1 — шум; нумерация кластеров по порядку обхода,
    который задаётся перестановкой с seed (результат детерминирован при фиксированном seed)."""
    p = np.asarray(points, float).reshape(-1, 2)
    if eps <= 0 or min_samples < 1:
        raise ValueError('eps > 0, min_samples >= 1')
    n = len(p)
    labels = np.full(n, -2, int)   # -2 — не посещена
    if n == 0:
        return {'labels': [], 'clusters': 0, 'noise': 0, 'params': {'eps': eps, 'min_samples': min_samples,
                                                                       'seed': seed}}
    d = np.sqrt(((p[:, None, :] - p[None, :, :]) ** 2).sum(-1))
    neigh = [np.flatnonzero(d[i] <= eps) for i in range(n)]
    order = np.random.default_rng(seed).permutation(n)
    cid = 0
    for i in order:
        if labels[i] != -2:
            continue
        if len(neigh[i]) < min_samples:
            labels[i] = -1
            continue
        labels[i] = cid
        queue = list(neigh[i])
        while queue:
            j = queue.pop()
            if labels[j] == -1:
                labels[j] = cid
            if labels[j] != -2:
                continue
            labels[j] = cid
            if len(neigh[j]) >= min_samples:
                queue.extend(neigh[j])
        cid += 1
    labels[labels == -2] = -1
    # каноническая нумерация: по минимальному индексу точки в кластере (не зависит от seed)
    remap, nxt = {}, 0
    for lab in labels:
        if lab >= 0 and lab not in remap:
            remap[lab] = nxt
            nxt += 1
    labels = np.array([remap.get(lab, -1) for lab in labels])
    return {'labels': labels.tolist(), 'clusters': nxt, 'noise': int((labels == -1).sum()),
            'params': {'eps': eps, 'min_samples': min_samples, 'seed': seed}}


def kmeans(points, k: int, seed: int = 0, iterations: int = 100) -> dict:
    """k-means с инициализацией k-means++ (seed фиксирует результат)."""
    p = np.asarray(points, float).reshape(-1, 2)
    if not 1 <= k <= len(p):
        raise ValueError(tr('1 <= k <= числа точек'))
    rng = np.random.default_rng(seed)
    centers = [p[rng.integers(len(p))]]
    for _ in range(1, k):
        d2 = np.min([((p - c) ** 2).sum(1) for c in centers], axis=0)
        centers.append(p[rng.choice(len(p), p=d2 / d2.sum())] if d2.sum() > 0 else p[rng.integers(len(p))])
    c = np.array(centers)
    labels = np.zeros(len(p), int)
    n_iter = 0
    for _ in range(iterations):
        n_iter += 1
        labels = np.argmin(((p[:, None, :] - c[None]) ** 2).sum(-1), axis=1)
        new = np.array([p[labels == j].mean(0) if (labels == j).any() else c[j] for j in range(k)])
        if np.allclose(new, c):
            break
        c = new
    inertia = float(((p - c[labels]) ** 2).sum())
    return {'labels': labels.tolist(), 'centers': c.tolist(), 'inertia': inertia, 'iterations': n_iter,
            'params': {'k': k, 'seed': seed}}


def series_by_epoch(records: list[dict], value_key: str = 'area', date_key: str = 'date',
                    group_key: str | None = None) -> dict:
    """Ряды динамики для графиков: {группа: {'dates': [...], 'values': [...]}} в хронологическом порядке."""
    from .project import parse_date
    groups: dict[str, list[tuple]] = {}
    for r in records:
        d = parse_date(str(r.get(date_key, '')))
        if d is None:
            continue
        g = str(r.get(group_key)) if group_key else 'all'
        groups.setdefault(g, []).append((d, str(r[date_key]), float(r[value_key])))
    out = {}
    for g, items in groups.items():
        items.sort()
        out[g] = {'dates': [i[1] for i in items], 'values': [i[2] for i in items]}
    return out


def export_statistics_csv(rows: list[dict], path: str | Path) -> Path:
    """CSV в UTF-8 с BOM (корректно открывается в Excel с кириллицей)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    cols: dict[str, None] = {}
    for r in rows:
        cols.update(dict.fromkeys(r))
    tmp = p.with_name(p.name + '.tmp')
    with tmp.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=list(cols))
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
                        for k, v in r.items()})
    tmp.replace(p)
    return p


def export_points_geojson(points, path: str | Path, properties: list[dict] | None = None,
                          crs: str | None = None) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    pts = np.asarray(points, float).reshape(-1, 2)
    props = properties or [{} for _ in pts]
    fc: dict = {'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [float(x), float(y)]},
         'properties': dict(pr)} for (x, y), pr in zip(pts, props)]}
    if crs:
        fc['crs'] = {'type': 'name', 'properties': {'name': crs}}
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_text(json.dumps(fc, ensure_ascii=False), encoding='utf-8')
    tmp.replace(p)
    return p


# ---- человекочитаемые числа и единицы ---------------------------------------------------------------
NBSP = ' '


def format_number(value, digits: int = 2) -> str:
    """Число без экспоненты. По-русски: пробел как разделитель тысяч, запятая как десятичный знак;
    по-английски: запятая между тысячами, десятичная точка.

    Пустое/нечисловое значение -> «—». Незначащие нули дробной части отбрасываются.
    """
    try:
        v = float(value)
    except (TypeError, ValueError):
        return '—'
    if not np.isfinite(v):
        return '—'
    if float(v).is_integer() and abs(v) < 1e15:
        text = f'{int(round(v)):,}'
    else:
        text = f'{v:,.{max(0, digits)}f}'
        if '.' in text:
            text = text.rstrip('0').rstrip('.')
    if language() != 'ru':
        return text
    return text.replace(',', NBSP).replace('.', ',')


def _percent() -> str:
    return f'{NBSP}%' if language() == 'ru' else '%'


def format_area(m2, digits: int = 2) -> str:
    """Площадь в м²: до 1 га — м², до 1 км² — га, иначе км²."""
    try:
        v = float(m2)
    except (TypeError, ValueError):
        return '—'
    if not np.isfinite(v):
        return '—'
    a = abs(v)
    if a < 1e4:
        return f'{format_number(v, 1)}{NBSP}' + tr('м²')
    if a < 1e6:
        return f'{format_number(v / 1e4, digits)}{NBSP}' + tr('га')
    return f'{format_number(v / 1e6, digits)}{NBSP}' + tr('км²')


def format_length(m, digits: int = 2) -> str:
    """Длина в метрах: до 1 км — м, иначе км."""
    try:
        v = float(m)
    except (TypeError, ValueError):
        return '—'
    if not np.isfinite(v):
        return '—'
    if abs(v) < 1000:
        return f'{format_number(v, 1)}{NBSP}' + tr('м')
    return f'{format_number(v / 1000, digits)}{NBSP}' + tr('км')


def format_quantity(value, unit: str, digits: int = 2) -> str:
    """Значение с единицей; 'm2'/'м²' и 'm'/'м' переводятся в удобный масштаб, пиксели подписываются по-русски."""
    if unit in ('m2', 'м²'):  # i18n: skip
        return format_area(value, digits)
    if unit in ('m', 'м'):  # i18n: skip
        return format_length(value, digits)
    if unit in ('px', 'пикс.', 'px2', 'пикс.²'):  # i18n: skip
        return f'{format_number(value, 1)}{NBSP}' + tr('пикс.') + ('²' if unit in ('px2', 'пикс.²') else '')  # i18n: skip
    if unit in ('deg', '°'):
        return f'{format_number(value, 1)}°'
    if unit in ('%',):
        return f'{format_number(value, 1)}{_percent()}'
    return f'{format_number(value, digits)}{NBSP}{unit}'.rstrip()


def format_fraction(value, digits: int = 1) -> str:
    """Доля 0..1 как проценты «12,5 %»."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return '—'
    return f'{format_number(v * 100, digits)}{_percent()}' if np.isfinite(v) else '—'


# ---- измерения: расстояние, площадь, азимут -------------------------------------------------------
def _lonlat(points_px, georef: GeoRef) -> np.ndarray:
    """Непрерывные пиксельные координаты (как у щелчков по карте) -> долгота/широта WGS84."""
    from .geo import parse_crs, transform_coords
    p = np.asarray(points_px, float).reshape(-1, 2)
    xy = georef.pixel_to_xy(p - 0.5)               # pixel_to_xy ждёт центры пикселей
    crs = parse_crs(georef.crs)
    if crs.is_geographic:
        return xy
    return transform_coords(xy, crs, 'EPSG:4326')


def _geodesic_ok(georef: GeoRef | None) -> bool:
    return georef is not None and bool(getattr(georef, 'crs', None))


def _geod():
    from pyproj import Geod
    return Geod(ellps='WGS84')


def measure_distance(points, georef: GeoRef | None = None) -> dict:
    """Длина ломаной. При привязке с CRS — геодезическая (pyproj.Geod, WGS84) в метрах, иначе в пикселях."""
    p = np.asarray(points, float).reshape(-1, 2)
    if len(p) < 2 or not np.isfinite(p).all():
        raise ValueError(tr('Для расстояния нужны минимум две точки'))
    if _geodesic_ok(georef):
        ll = _lonlat(p, georef)
        value = float(_geod().line_length(ll[:, 0], ll[:, 1]))
        return {'kind': 'distance', 'value': value, 'unit': 'm', 'method': tr('геодезическое (WGS84)')}
    value = float(np.hypot(*np.diff(p, axis=0).T).sum())
    return {'kind': 'distance', 'value': value, 'unit': 'px', 'method': tr('пиксели (нет привязки)')}


def measure_area(points, georef: GeoRef | None = None) -> dict:
    """Площадь и периметр многоугольника (≥3 вершины). Геодезически в м² при привязке, иначе пикс.²."""
    p = np.asarray(points, float).reshape(-1, 2)
    if len(p) < 3 or not np.isfinite(p).all():
        raise ValueError(tr('Для площади нужны минимум три точки'))
    if _geodesic_ok(georef):
        ll = _lonlat(p, georef)
        area, perim = _geod().polygon_area_perimeter(ll[:, 0], ll[:, 1])
        return {'kind': 'area', 'value': float(abs(area)), 'unit': 'm2', 'perimeter': float(perim),
                'perimeter_unit': 'm', 'method': tr('геодезическое (WGS84)')}
    x, y = p[:, 0], p[:, 1]
    area = 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))
    closed = np.vstack([p, p[:1]])
    perim = float(np.hypot(*np.diff(closed, axis=0).T).sum())
    return {'kind': 'area', 'value': area, 'unit': 'px2', 'perimeter': perim, 'perimeter_unit': 'px',
            'method': tr('пиксели (нет привязки)')}


def measure_azimuth(p1, p2, georef: GeoRef | None = None) -> dict:
    """Азимут из p1 на p2 в градусах [0, 360) по часовой стрелке от севера.

    При привязке — геодезический прямой азимут; без привязки — от верха изображения (условный «север»).
    """
    a, b = np.asarray(p1, float).reshape(2), np.asarray(p2, float).reshape(2)
    if np.allclose(a, b):
        raise ValueError(tr('Точки азимута совпадают'))
    if _geodesic_ok(georef):
        ll = _lonlat([a, b], georef)
        az, _, dist = _geod().inv(ll[0, 0], ll[0, 1], ll[1, 0], ll[1, 1])
        return {'kind': 'azimuth', 'value': float(az % 360.0), 'unit': 'deg', 'distance': float(dist),
                'distance_unit': 'm', 'method': tr('геодезический (WGS84), от истинного севера')}
    d = b - a
    az = float(np.degrees(np.arctan2(d[0], -d[1])) % 360.0)
    return {'kind': 'azimuth', 'value': az, 'unit': 'deg', 'distance': float(np.hypot(*d)), 'distance_unit': 'px',
            'method': tr('пиксели: 0° — вверх изображения (условно)')}
