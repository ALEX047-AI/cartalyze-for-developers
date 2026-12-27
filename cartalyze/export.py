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
from PIL import Image, ImageDraw, ImageFont, PngImagePlugin
from shapely.geometry import Polygon

from .analysis import AnalysisResult, change_heatmap
from .geo import GeoError
from .i18n import N_, language, tr
from .io_raster import load_raster, save_geotiff, save_jpeg, save_png
from .io_vector import Feature, FeatureSet, load_geojson, save_geojson

EXPORT_FORMATS = ('png', 'jpeg', 'geotiff', 'geojson', 'csv', 'json', 'html', 'difference', 'heatmap')
EXPORT_EXT = {'png': 'png', 'jpeg': 'jpg', 'geotiff': 'tif', 'geojson': 'geojson', 'csv': 'csv',
              'json': 'json', 'html': 'html', 'difference': 'png', 'heatmap': 'png'}
EXPORT_LABELS = {'png': N_('Изображение PNG (наложение различий)'), 'jpeg': N_('Изображение JPEG'),
                 'geotiff': N_('GeoTIFF (маска различий)'), 'geojson': N_('GeoJSON (контуры различий)'),
                 'csv': N_('CSV (таблица областей)'), 'json': N_('JSON (метаданные)'), 'html': N_('HTML-отчёт'),
                 'difference': N_('Карта модуля различия (PNG со шкалой)'),
                 'heatmap': N_('Тепловая карта различий (PNG со шкалой)')}
HEATMAP_SIGMA_PX = 15.0
OUTSIDE_RGB = (200, 200, 200)        # вне области сравнения
LEGEND_H = 64
LEGEND_MIN_W = 320


class ExportError(RuntimeError):
    """Ошибка экспорта или проверки записанного файла."""


def overlay_image(base_rgb: np.ndarray, changes: np.ndarray, alpha: float = 0.55) -> np.ndarray:
    out = base_rgb.astype(np.float64).copy()
    red = np.array([230, 40, 40], dtype=np.float64)
    out[changes] = out[changes] * (1 - alpha) + red * alpha
    return out.astype(np.uint8)


GEOJSON_MAX_CONTOURS = 100_000      # больше — GeoJSON непригоден для ГИС, а построение идёт десятки минут


def changes_polygons(result: AnalysisResult, min_pixels: int = 1, max_contours: int = GEOJSON_MAX_CONTOURS,
                     cancel=None) -> list[Polygon]:
    """Контуры областей различий в координатах CRS эталона (нужна геопривязка).

    ``min_pixels`` — отбросить области меньшей площади (внешние контуры и дыры); ``max_contours`` — предел числа
    контуров после отбора: при превышении ExportError с рекомендацией (дефект 6 полевых испытаний: 568 тыс. контуров
    не экспортировались за 25 мин). ``cancel`` — CancelToken (проверяется по ходу)."""
    if result.georef is None or result.georef.crs is None:
        raise GeoError(tr('Эталон не геореферирован: экспорт GeoJSON координат невозможен'))
    mask = result.changes.astype(np.uint8)
    contours, hierarchy = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    polygons: list[Polygon] = []
    if hierarchy is None:
        return polygons
    h = hierarchy[0]
    if min_pixels > 1:
        keep = np.array([cv2.contourArea(c) + 0.5 * len(c) + 1 >= min_pixels for c in contours])
    else:
        keep = np.ones(len(contours), bool)
    n = int(keep.sum())
    if n > max_contours:
        raise ExportError(tr('Слишком много контуров для GeoJSON: {n} (предел {max_contours}). Увеличьте '
                             'минимальную площадь области, используйте метод robust или экспорт маски GeoTIFF',
                             n=n, max_contours=max_contours))
    for i, cnt in enumerate(contours):
        if cancel is not None and i % 2000 == 0:
            cancel.check()
        if h[i][3] != -1 or not keep[i]:
            continue
        holes = []
        child = h[i][2]
        while child != -1:
            if len(contours[child]) >= 3 and keep[child]:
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
        raise ExportError(tr('Формат экспорта: {formats}', formats=EXPORT_FORMATS))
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
                raise ExportError(tr('Проверка чтения GeoTIFF: данные не совпадают'))
            if result.georef is not None and (back.geo is None or back.geo.crs != result.georef.crs or
                                               not np.allclose(back.geo.transform, result.georef.transform)):
                raise ExportError(tr('Проверка чтения GeoTIFF: привязка не совпадает'))
            check = {'verified': True, 'georeferenced': back.geo is not None}
    elif fmt == 'geojson':
        polys = changes_polygons(result)
        feats = [Feature(g, {'id': i + 1, 'pixels_note': tr('контур области различий')}, i + 1)
                 for i, g in enumerate(polys)]
        fs = FeatureSet(feats, result.georef.crs)
        save_geojson(p, fs)
        if verify:
            back = load_geojson(p)
            if len(back.features) != len(feats):
                raise ExportError(tr('Проверка чтения GeoJSON: число объектов не совпадает'))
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
                raise ExportError(tr('Проверка чтения CSV: число строк не совпадает'))
            check = {'verified': True, 'rows': len(rows) - 1}
    elif fmt == 'json':
        payload = {**meta, 'regions': result.regions}
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        if verify:
            if json.loads(p.read_text(encoding='utf-8'))['changes_sha256'] != meta['changes_sha256']:
                raise ExportError(tr('Проверка чтения JSON: контрольная сумма не совпадает'))
            check = {'verified': True}
    elif fmt in ('difference', 'heatmap'):
        image, info = (difference_image(result, reference_rgb) if fmt == 'difference'
                       else heatmap_image(result, reference_rgb))
        canvas = add_color_legend(image, info['colormap'], info['vmin'], info['vmax'], info['title'])
        save_scaled_png(p, canvas, {**info, 'changes_sha256': meta['changes_sha256'],
                                    'image_height': image.shape[0], 'image_width': image.shape[1]})
        if verify:
            check = _verify_scaled_png(p, canvas, image.shape, meta['changes_sha256'])
    else:
        p.write_text(build_html(result, overlay, meta), encoding='utf-8')
        if verify:
            text = p.read_text(encoding='utf-8')
            if meta['changes_sha256'] not in text:
                raise ExportError(tr('Проверка чтения HTML: метаданные отсутствуют'))
            check = {'verified': True}
    return {'path': str(p), 'format': fmt, 'bytes': p.stat().st_size, 'check': check}


def _comparison_domain(result: AnalysisResult) -> np.ndarray:
    domain = np.asarray(result.overlap, bool).copy()
    roi = getattr(result, 'roi', None)
    if roi is not None:
        x0, y0, x1, y1 = roi
        keep = np.zeros_like(domain)
        keep[int(np.floor(y0)):int(np.ceil(y1)), int(np.floor(x0)):int(np.ceil(x1))] = True
        domain &= keep
    return domain


def difference_map(result: AnalysisResult, reference_rgb: np.ndarray) -> np.ndarray:
    """uint8 HxW модуль различия; для результатов без поля ``difference`` (старые проекты) — max|a−b|."""
    diff = getattr(result, 'difference', None)
    domain = _comparison_domain(result)
    if diff is not None:
        return np.asarray(diff, np.uint8)
    ref = np.asarray(reference_rgb, np.uint8)
    reg = np.asarray(result.registered, np.uint8)
    if ref.shape != reg.shape:
        raise ExportError(tr('Размер эталона не совпадает с результатом: карту различия построить нельзя'))
    d = cv2.absdiff(ref, reg)
    d = d.max(axis=2) if d.ndim == 3 else d
    d[~domain] = 0
    return d


def _colorize(values01: np.ndarray, colormap: int) -> np.ndarray:
    u8 = np.clip(np.round(values01 * 255.0), 0, 255).astype(np.uint8)
    return cv2.cvtColor(cv2.applyColorMap(u8, colormap), cv2.COLOR_BGR2RGB)


def difference_image(result: AnalysisResult, reference_rgb: np.ndarray) -> tuple[np.ndarray, dict]:
    """RGB-изображение модуля различия (палитра inferno 0..255); серое — вне области сравнения."""
    d = difference_map(result, reference_rgb)
    rgb = _colorize(d.astype(np.float32) / 255.0, cv2.COLORMAP_INFERNO)
    rgb[~_comparison_domain(result)] = OUTSIDE_RGB
    return rgb, {'kind': 'difference', 'colormap': cv2.COLORMAP_INFERNO, 'vmin': 0.0, 'vmax': 255.0,
                 'title': tr('Модуль различия (уровни 0–255); серое — вне сравнения'),
                 'method': result.params.method}


def heatmap_image(result: AnalysisResult, reference_rgb: np.ndarray,
                  sigma_px: float = HEATMAP_SIGMA_PX) -> tuple[np.ndarray, dict]:
    """Тепловая карта плотности различий поверх полутонового эталона; шкала 0..максимум плотности."""
    heat = change_heatmap(result.changes, sigma_px)
    vmax = float(heat.max())
    scaled = heat / vmax if vmax > 0 else heat
    color = _colorize(scaled, cv2.COLORMAP_TURBO).astype(np.float32)
    ref = np.asarray(reference_rgb, np.uint8)
    gray = cv2.cvtColor(ref, cv2.COLOR_RGB2GRAY) if ref.ndim == 3 else ref
    base = np.repeat(gray[..., None], 3, axis=2).astype(np.float32)
    alpha = np.clip(scaled * 1.5, 0, 0.8)[..., None]       # слабые значения прозрачнее
    out = np.round(base * (1 - alpha) + color * alpha).astype(np.uint8)
    out[~_comparison_domain(result)] = OUTSIDE_RGB
    return out, {'kind': 'heatmap', 'colormap': cv2.COLORMAP_TURBO, 'vmin': 0.0, 'vmax': vmax,
                 'sigma_px': float(sigma_px),
                 'title': tr('Плотность различий (доля пикселей, σ = {sigma_px:g} px)', sigma_px=sigma_px)}


def _font(size: int):
    try:
        import matplotlib
        return ImageFont.truetype(str(Path(matplotlib.get_data_path()) / 'fonts' / 'ttf' / 'DejaVuSans.ttf'), size)
    except Exception:  # noqa: BLE001 — шрифт с кириллицей необязателен
        try:
            return ImageFont.load_default(size=size)
        except Exception:  # noqa: BLE001
            return ImageFont.load_default()


def add_color_legend(image: np.ndarray, colormap: int, vmin: float, vmax: float, title: str) -> np.ndarray:
    """Добавить под изображением цветовую шкалу с подписями. Изображение остаётся в левом верхнем углу."""
    h, w = image.shape[:2]
    cw = max(w, LEGEND_MIN_W)
    canvas = np.full((h + LEGEND_H, cw, 3), 255, np.uint8)
    canvas[:h, :w] = image
    x0, x1 = 10, cw - 10
    ramp = _colorize(np.linspace(0, 1, x1 - x0, dtype=np.float32)[None, :], colormap)
    canvas[h + 22:h + 38, x0:x1] = ramp
    pil = Image.fromarray(canvas)
    draw = ImageDraw.Draw(pil)
    font = _font(11)
    draw.text((x0, h + 4), title, fill=(0, 0, 0), font=font)
    draw.rectangle([x0 - 1, h + 21, x1, h + 38], outline=(0, 0, 0))
    span = vmax - vmin
    for i in range(5):
        frac = i / 4
        x = int(round(x0 + frac * (x1 - x0 - 1)))
        draw.line([(x, h + 38), (x, h + 42)], fill=(0, 0, 0))
        value = vmin + frac * span
        label = f'{value:.0f}' if span >= 10 else f'{value:.3f}'
        tw = draw.textlength(label, font=font)
        draw.text((min(max(0, x - tw / 2), cw - tw), h + 44), label, fill=(0, 0, 0), font=font)
    return np.asarray(pil).copy()


def save_scaled_png(path: Path, canvas: np.ndarray, info: dict) -> None:
    meta = PngImagePlugin.PngInfo()
    plain = {k: v for k, v in info.items() if k != 'colormap'}
    meta.add_itxt('cartalyze', json.dumps(_plain(plain), ensure_ascii=False))
    Image.fromarray(canvas).save(path, format='PNG', pnginfo=meta)


def _verify_scaled_png(path: Path, canvas: np.ndarray, image_shape, digest: str) -> dict:
    with Image.open(path) as im:
        arr = np.asarray(im.convert('RGB'))
        text = im.text.get('cartalyze') if hasattr(im, 'text') else None
    if arr.shape != canvas.shape or not np.array_equal(arr, canvas):
        raise ExportError(tr('Проверка чтения PNG: пиксели карты/шкалы не совпадают'))
    try:
        info = json.loads(text or '')
    except ValueError as exc:
        raise ExportError(tr('Проверка чтения PNG: метаданные шкалы отсутствуют')) from exc
    if info.get('changes_sha256') != digest or [info.get('image_height'), info.get('image_width')] != \
            [int(image_shape[0]), int(image_shape[1])]:
        raise ExportError(tr('Проверка чтения PNG: метаданные шкалы не совпадают'))
    return {'verified': True, 'shape': list(arr.shape), 'image_shape': [int(image_shape[0]), int(image_shape[1])],
            'scale': [info['vmin'], info['vmax']]}


def _plain(obj):
    return json.loads(json.dumps(obj, default=float, allow_nan=False))


def _verify_image(path: Path, shape, exact=None) -> dict:
    with Image.open(path) as im:
        arr = np.asarray(im.convert('RGB'))
    if arr.shape != tuple(shape):
        raise ExportError(tr('Проверка чтения изображения: размер не совпадает'))
    if exact is not None and not np.array_equal(arr, exact):
        raise ExportError(tr('Проверка чтения PNG: пиксели не совпадают'))
    return {'verified': True, 'shape': list(arr.shape)}


def build_html(result: AnalysisResult, overlay: np.ndarray, meta: dict) -> str:
    buf = io.BytesIO()
    Image.fromarray(overlay).save(buf, format='PNG')
    img = base64.b64encode(buf.getvalue()).decode('ascii')
    s = result.statistics
    esc = html.escape
    rows = ''.join(f'<tr><td>{esc(str(k))}</td><td>{esc(str(v))}</td></tr>' for k, v in [
        (tr('Версия Cartalyze'), meta['cartalyze_version']), (tr('Движок'), meta['engine']),
        (tr('Регистрация'), result.params.registration), (tr('Метод сравнения'), result.params.method),
        (tr('Порог'), result.params.threshold), (tr('RMSE подгонки, пикс.'), f'{result.fit_rmse_px:.4f}'),
        (tr('RMSE на независимых точках, пикс.'),
         result.validation_rmse_px if result.validation_rmse_px is not None else tr('не задано')),
        (tr('Пикселей перекрытия'), s['overlap_pixels']), (tr('Пикселей различий'), s['changed_pixels']),
        (tr('Областей'), s['regions']), (tr('SHA-256 маски'), meta['changes_sha256'])])
    warns = ''.join(f'<li>{esc(w)}</li>' for w in result.warnings)
    title = esc(tr('Отчёт Cartalyze'))
    return (f'<!doctype html><html lang="{language()}"><meta charset="utf-8"><title>{title}</title>'
            '<style>body{font:14px sans-serif;max-width:960px;margin:2em auto}td{padding:2px 10px;'
            f'border-bottom:1px solid #ccc}}img{{max-width:100%}}</style><h1>{title}</h1>'
            f'<p><b>{esc(meta["disclaimer"])}</b></p><img alt="{esc(tr("Различия"))}" '
            f'src="data:image/png;base64,{img}">'
            f'<table>{rows}</table><h2>{esc(tr("Предупреждения"))}</h2><ul>{warns}</ul>'
            f'<p>{esc(s["method_note"])}</p></html>')


def export_rois(project, result: AnalysisResult | None, fmt: str, path: str | Path) -> dict:
    """Экспорт областей интереса. GeoJSON — только при геопривязке эталона; CSV — пиксели и статистика."""
    from shapely.geometry import box
    rows = project.roi_statistics(result)
    if not rows:
        raise ExportError(tr('В проекте нет областей интереса'))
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
                raise ExportError(tr('Проверка чтения CSV: число строк не совпадает'))
    elif fmt == 'geojson':
        ref = project.layer_by_role('reference')
        geo = project.georef_of(ref.id) if ref is not None else None
        if geo is None or geo.crs is None:
            raise GeoError(tr('Эталон не геореферирован: GeoJSON областей невозможен, используйте CSV'))
        feats = []
        for r in rows:
            xy = geo.pixel_to_xy([[r['x'] - 0.5, r['y'] - 0.5], [r['x'] + r['w'] - 0.5, r['y'] + r['h'] - 0.5]])
            props = {k: r[k] for k in ('id', 'text', 'changed_pixels', 'changed_fraction')}
            feats.append(Feature(box(*xy.min(axis=0), *xy.max(axis=0)), props, r['id']))
        save_geojson(p, FeatureSet(feats, geo.crs))
        if len(load_geojson(p).features) != len(rows):
            raise ExportError(tr('Проверка чтения GeoJSON: число объектов не совпадает'))
    else:
        raise ExportError(tr("Формат: 'geojson' или 'csv'"))
    return {'path': str(p), 'format': fmt, 'rois': len(rows)}
