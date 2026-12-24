"""Привязка скана карты по опорным точкам (2.1): невязки, проверка «без одной точки», запись GeoTIFF.

Опорная точка — пиксель скана (col, row) и координаты на местности (x, y) в выбранной CRS (например,
перекрестие сетки, угол рамки листа с подписанными координатами или точка, снятая с привязанной карты).
Преобразование — аффинное (МНК, ≥ 3 точек). Для каждой точки сообщается невязка; при ≥ 4 точках —
ошибка «без одной точки» (leave-one-out): привязка строится без точки и измеряется её отклонение. Это
честная оценка точности на точках, не участвовавших в подгонке.

Исходный файл не изменяется: результат — новый GeoTIFF (пиксели скана + привязка + CRS).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .geo import GeoError, GeoRef, georef_from_gcps, parse_crs


def solve(pixel_pts, world_pts, crs) -> dict:
    """Привязка и диагностика: georef, RMSE подгонки, невязки по точкам, ошибки «без одной точки»."""
    p = np.asarray(pixel_pts, float)
    q = np.asarray(world_pts, float)
    if crs is not None:
        parse_crs(crs)
    geo, rmse = georef_from_gcps(p, q, crs)
    res = geo.pixel_to_xy(p) - q
    out = {'georef': geo, 'rmse': rmse, 'residuals': [[float(dx), float(dy), float(np.hypot(dx, dy))]
                                                      for dx, dy in res],
           'loo': None, 'loo_rmse': None, 'pixel_size': geo.pixel_size, 'points': int(len(p))}
    if len(p) >= 4:
        loo = []
        for i in range(len(p)):
            keep = np.arange(len(p)) != i
            try:
                g, _ = georef_from_gcps(p[keep], q[keep], crs)
            except GeoError:
                loo.append(float('nan'))
                continue
            d = g.pixel_to_xy(p[i:i + 1])[0] - q[i]
            loo.append(float(np.hypot(*d)))
        out['loo'] = loo
        finite = [v for v in loo if np.isfinite(v)]
        out['loo_rmse'] = float(np.sqrt(np.mean(np.square(finite)))) if finite else None
    sx, sy = geo.pixel_size
    if not (0.1 < sx / sy < 10):
        out.setdefault('warnings', []).append('Размер пикселя по осям различается более чем в 10 раз: проверьте точки')
    return out


def worst_point(sol: dict) -> int | None:
    """Номер точки с наибольшей ошибкой «без одной точки» (или невязкой при < 4 точках)."""
    vals = sol['loo'] if sol.get('loo') else [r[2] for r in sol['residuals']]
    if not vals:
        return None
    return int(np.nanargmax(vals))


def write_geotiff(src_path: str | Path, out_path: str | Path, georef: GeoRef) -> Path:
    """Новый GeoTIFF: пиксели исходного скана и привязка; проверяется чтением (CRS и преобразование)."""
    from .io_raster import load_raster, save_geotiff
    src, out = Path(src_path), Path(out_path)
    if src.resolve() == out.resolve():
        raise ValueError('Результат нельзя записать поверх исходного файла')
    r = load_raster(src)
    arr = np.asarray(r.array)
    save_geotiff(out, arr, georef)
    back = load_raster(out)
    if back.geo is None or not np.allclose(back.geo.transform, georef.transform, rtol=0, atol=1e-6) or \
            (georef.crs and str(back.geo.crs) != str(georef.crs)):
        raise OSError('Проверка чтения GeoTIFF: привязка не совпала')
    return out
