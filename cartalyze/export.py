"""Экспорт результатов анализа с проверкой повторного чтения и метаданными."""
from __future__ import annotations

import base64
import csv
import html
import io
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from shapely.geometry import Polygon

from .analysis import AnalysisResult
from .geo import GeoError
from .io_raster import load_raster, save_geotiff, save_jpeg, save_png
from .io_vector import Feature, FeatureSet, load_geojson, save_geojson

EXPORT_FORMATS = ('png', 'jpeg', 'geotiff', 'geojson', 'csv', 'json', 'html')
EXPORT_EXT = {'png': 'png', 'jpeg': 'jpg', 'geotiff': 'tif', 'geojson': 'geojson', 'csv': 'csv',
              'json': 'json', 'html': 'html'}


class ExportError(RuntimeError):
    """Ошибка экспорта или проверки записанного файла."""


def overlay_image(base_rgb: np.ndarray, changes: np.ndarray, alpha: float = 0.55) -> np.ndarray:
    out = base_rgb.astype(np.float64).copy()
    red = np.array([230, 40, 40], dtype=np.float64)
    out[changes] = out[changes] * (1 - alpha) + red * alpha
    return out.astype(np.uint8)


def changes_polygons(result: AnalysisResult, min_pixels: int = 1) -> list[Polygon]:
    """Контуры областей различий в координатах CRS эталона (нужна геопривязка)."""
    if result.georef is None or result.georef.crs is None:
        raise GeoError('Эталон не геореферирован: экспорт GeoJSON координат невозможен')
    mask = result.changes.astype(np.uint8)
    contours, hierarchy = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    polygons: list[Polygon] = []
    if hierarchy is None:
        return polygons
    h = hierarchy[0]
    for i, cnt in enumerate(contours):
        if h[i][3] != -1:
            continue
        holes = []
        child = h[i][2]
        while child != -1:
            if len(contours[child]) >= 3:
                holes.append(_ring(contours[child], result))
            child = h[child][0]
        if len(cnt) < 3:
            continue
        poly = Polygon(_ring(cnt, result), holes)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if not poly.is_empty:
            polygons.append(poly)
    return polygons


def _ring(contour, result: AnalysisResult):
    pts = contour.reshape(-1, 2).astype(float)
    # контур проходит по центрам пикселей; расширяем до границ пикселей на 0.5
    c = pts.mean(axis=0)
    pts = pts + np.sign(pts - c) * 0.5
    return result.georef.pixel_to_xy(pts)


def export_result(result: AnalysisResult, reference_rgb: np.ndarray, fmt: str, path: str | Path,
                  verify: bool = True) -> dict:
    """Записать результат и (по умолчанию) прочитать обратно для проверки."""
    fmt = fmt.lower()
    if fmt not in EXPORT_FORMATS:
        raise ExportError(f'Формат экспорта: {EXPORT_FORMATS}')
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    meta = {**result.metadata, 'statistics': _plain(result.statistics),
            'fit_rmse_px': result.fit_rmse_px, 'validation_rmse_px': result.validation_rmse_px,
            'warnings': result.warnings}
    overlay = overlay_image(reference_rgb, result.changes)
    check: dict = {}
    if fmt == 'png':
        save_png(p, overlay)
        if verify:
            check = _verify_image(p, overlay.shape, exact=overlay)
    elif fmt == 'jpeg':
        save_jpeg(p, overlay)
        if verify:
            check = _verify_image(p, overlay.shape)
    elif fmt == 'geotiff':
        mask = (result.changes.astype(np.uint8)) * 255
        save_geotiff(p, mask, result.georef, nodata=None)
        if verify:
            back = load_raster(p)
            if not np.array_equal(back.array, mask):
                raise ExportError('Проверка чтения GeoTIFF: данные не совпадают')
            if result.georef is not None and (back.geo is None or back.geo.crs != result.georef.crs or
                                               not np.allclose(back.geo.transform, result.georef.transform)):
                raise ExportError('Проверка чтения GeoTIFF: привязка не совпадает')
            check = {'verified': True, 'georeferenced': back.geo is not None}
    elif fmt == 'geojson':
        polys = changes_polygons(result)
        feats = [Feature(g, {'id': i + 1, 'pixels_note': 'контур области различий'}, i + 1)
                 for i, g in enumerate(polys)]
        fs = FeatureSet(feats, result.georef.crs)
        save_geojson(p, fs)
        if verify:
            back = load_geojson(p)
            if len(back.features) != len(feats):
                raise ExportError('Проверка чтения GeoJSON: число объектов не совпадает')
            check = {'verified': True, 'features': len(back.features)}
    elif fmt == 'csv':
        with p.open('w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['id', 'pixels', 'bbox_x', 'bbox_y', 'bbox_w', 'bbox_h',
                        'centroid_x', 'centroid_y', 'area_m2'])
            for r in result.regions:
                w.writerow([r['id'], r['pixels'], *r['bbox_px'], *r['centroid_px'],
                            r.get('area_m2', '')])
        if verify:
            with p.open(encoding='utf-8') as f:
                rows = list(csv.reader(f))
            if len(rows) - 1 != len(result.regions):
                raise ExportError('Проверка чтения CSV: число строк не совпадает')
            check = {'verified': True, 'rows': len(rows) - 1}
    elif fmt == 'json':
        payload = {**meta, 'regions': result.regions}
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        if verify:
            if json.loads(p.read_text(encoding='utf-8'))['changes_sha256'] != meta['changes_sha256']:
                raise ExportError('Проверка чтения JSON: контрольная сумма не совпадает')
            check = {'verified': True}
    else:
        p.write_text(build_html(result, overlay, meta), encoding='utf-8')
        if verify:
            text = p.read_text(encoding='utf-8')
            if meta['changes_sha256'] not in text:
                raise ExportError('Проверка чтения HTML: метаданные отсутствуют')
            check = {'verified': True}
    return {'path': str(p), 'format': fmt, 'bytes': p.stat().st_size, 'check': check}


def _plain(obj):
    return json.loads(json.dumps(obj, default=float, allow_nan=False))


def _verify_image(path: Path, shape, exact=None) -> dict:
    with Image.open(path) as im:
        arr = np.asarray(im.convert('RGB'))
    if arr.shape != tuple(shape):
        raise ExportError('Проверка чтения изображения: размер не совпадает')
    if exact is not None and not np.array_equal(arr, exact):
        raise ExportError('Проверка чтения PNG: пиксели не совпадают')
    return {'verified': True, 'shape': list(arr.shape)}


def build_html(result: AnalysisResult, overlay: np.ndarray, meta: dict) -> str:
    buf = io.BytesIO()
    Image.fromarray(overlay).save(buf, format='PNG')
    img = base64.b64encode(buf.getvalue()).decode('ascii')
    s = result.statistics
    esc = html.escape
    rows = ''.join(f'<tr><td>{esc(str(k))}</td><td>{esc(str(v))}</td></tr>' for k, v in [
        ('Версия Cartalyze', meta['cartalyze_version']), ('Движок', meta['engine']),
        ('Регистрация', result.params.registration), ('Метод сравнения', result.params.method),
        ('Порог', result.params.threshold), ('RMSE подгонки, пикс.', f'{result.fit_rmse_px:.4f}'),
        ('RMSE на независимых точках, пикс.', result.validation_rmse_px if result.validation_rmse_px is not None else 'не задано'),
        ('Пикселей перекрытия', s['overlap_pixels']), ('Пикселей различий', s['changed_pixels']),
        ('Областей', s['regions']), ('SHA-256 маски', meta['changes_sha256'])])
    warns = ''.join(f'<li>{esc(w)}</li>' for w in result.warnings)
    return (f'<!doctype html><html lang="ru"><meta charset="utf-8"><title>Отчёт Cartalyze</title>'
            '<style>body{font:14px sans-serif;max-width:960px;margin:2em auto}td{padding:2px 10px;'
            'border-bottom:1px solid #ccc}img{max-width:100%}</style><h1>Отчёт Cartalyze</h1>'
            f'<p><b>{esc(meta["disclaimer"])}</b></p><img alt="Различия" src="data:image/png;base64,{img}">'
            f'<table>{rows}</table><h2>Предупреждения</h2><ul>{warns}</ul>'
            f'<p>{esc(s["method_note"])}</p></html>')


def export_rois(project, result: AnalysisResult | None, fmt: str, path: str | Path) -> dict:
    """Экспорт областей интереса. GeoJSON — только при геопривязке эталона; CSV — пиксели и статистика."""
    from shapely.geometry import box
    rows = project.roi_statistics(result)
    if not rows:
        raise ExportError('В проекте нет областей интереса')
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if fmt == 'csv':
        with p.open('w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['id', 'text', 'x', 'y', 'w', 'h', 'overlap_pixels', 'changed_pixels', 'changed_fraction'])
            for r in rows:
                w.writerow([r['id'], r['text'], r['x'], r['y'], r['w'], r['h'], r['pixels'], r['changed_pixels'],
                            r['changed_fraction']])
        with p.open(encoding='utf-8') as f:
            if len(list(csv.reader(f))) - 1 != len(rows):
                raise ExportError('Проверка чтения CSV: число строк не совпадает')
    elif fmt == 'geojson':
        ref = project.layer_by_role('reference')
        geo = project.georef_of(ref.id) if ref is not None else None
        if geo is None or geo.crs is None:
            raise GeoError('Эталон не геореферирован: GeoJSON областей невозможен, используйте CSV')
        feats = []
        for r in rows:
            xy = geo.pixel_to_xy([[r['x'] - 0.5, r['y'] - 0.5], [r['x'] + r['w'] - 0.5, r['y'] + r['h'] - 0.5]])
            props = {k: r[k] for k in ('id', 'text', 'changed_pixels', 'changed_fraction')}
            feats.append(Feature(box(*xy.min(axis=0), *xy.max(axis=0)), props, r['id']))
        save_geojson(p, FeatureSet(feats, geo.crs))
        if len(load_geojson(p).features) != len(rows):
            raise ExportError('Проверка чтения GeoJSON: число объектов не совпадает')
    else:
        raise ExportError("Формат: 'geojson' или 'csv'")
    return {'path': str(p), 'format': fmt, 'rois': len(rows)}
