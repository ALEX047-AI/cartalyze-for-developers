"""Оценка точности результата по эталону (2.1): матрица ошибок, OA, κ Коэна, P/R/F1/IoU, доверительные интервалы.

Эталон — маска (PNG/TIFF того же размера) или векторный слой (GeoJSON/Shapefile/GeoPackage…), который
растеризуется на сетку результата по геопривязке. Поддерживается сравнение по пикселям и по блокам
(«допуск»): блок N×N считается изменённым, если в нём есть хотя бы ``min_share`` изменённых пикселей —
так оценивают результаты, когда эталон и карта расходятся на несколько пикселей.

Все числа вычисляются по предоставленным данным; ничего не подбирается. Доверительный интервал OA —
интервал Уилсона (95 %); κ — по формуле Коэна для матрицы ошибок.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import cv2
import numpy as np

from .i18n import tr

Z95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    if n <= 0:
        return (float('nan'), float('nan'))
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, c - h), min(1.0, c + h))


def _blocks(mask: np.ndarray, domain: np.ndarray, block: int, min_share: float) -> tuple[np.ndarray, np.ndarray]:
    H, W = mask.shape
    hb, wb = -(-H // block), -(-W // block)
    pad = np.zeros((hb * block, wb * block), np.float32)
    dom = np.zeros_like(pad)
    pad[:H, :W] = mask & domain
    dom[:H, :W] = domain
    s = pad.reshape(hb, block, wb, block).sum(axis=(1, 3))
    d = dom.reshape(hb, block, wb, block).sum(axis=(1, 3))
    valid = d >= 0.5 * block * block
    return (s >= np.maximum(1.0, min_share * d)) & valid, valid


def confusion(pred_labels: np.ndarray, ref_labels: np.ndarray, classes: list[str],
              domain: np.ndarray | None = None) -> dict:
    """Многоклассовая матрица ошибок (строки — эталон, столбцы — результат), OA, κ, точности по классам."""
    p = np.asarray(pred_labels).ravel()
    r = np.asarray(ref_labels).ravel()
    if p.shape != r.shape:
        raise ValueError(tr('Размеры результата и эталона не совпадают'))
    if domain is not None:
        keep = np.asarray(domain, bool).ravel()
        p, r = p[keep], r[keep]
    k = len(classes)
    ok = (p >= 0) & (p < k) & (r >= 0) & (r < k)
    m = np.bincount(r[ok] * k + p[ok], minlength=k * k).reshape(k, k).astype(np.int64)
    n = int(m.sum())
    diag = int(np.trace(m))
    oa = diag / n if n else float('nan')
    pe = float((m.sum(0) * m.sum(1)).sum()) / (n * n) if n else float('nan')
    kappa = (oa - pe) / (1 - pe) if n and pe < 1 else float('nan')
    per = {}
    for i, c in enumerate(classes):
        tp = int(m[i, i])
        fp = int(m[:, i].sum() - tp)
        fn = int(m[i, :].sum() - tp)
        prec = tp / (tp + fp) if tp + fp else float('nan')
        rec = tp / (tp + fn) if tp + fn else float('nan')
        f1 = 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else float('nan')
        iou = tp / (tp + fp + fn) if tp + fp + fn else float('nan')
        per[c] = {'tp': tp, 'fp': fp, 'fn': fn, 'precision': prec, 'recall': rec, 'f1': f1, 'iou': iou,
                  'users_accuracy': prec, 'producers_accuracy': rec}
    return {'classes': list(classes), 'matrix': m.tolist(), 'n': n, 'overall_accuracy': oa,
            'oa_ci95': wilson(diag, n), 'kappa': kappa, 'per_class': per}


def binary(pred: np.ndarray, ref: np.ndarray, domain: np.ndarray | None = None, block: int = 1,
           min_share: float = 0.0) -> dict:
    """Оценка бинарной маски изменений (класс «изменение» / «нет»); ``block`` > 1 — оценка по блокам."""
    pred = np.asarray(pred, bool)
    ref = np.asarray(ref, bool)
    if pred.shape != ref.shape:
        raise ValueError(tr('Размеры результата {result_shape} и эталона {ref_shape} не совпадают',
                            result_shape=pred.shape, ref_shape=ref.shape))
    dom = np.ones(pred.shape, bool) if domain is None else np.asarray(domain, bool)
    if block > 1:
        pb, valid = _blocks(pred, dom, block, min_share)
        rb, _ = _blocks(ref, dom, block, min_share)
        pred, ref, dom = pb, rb, valid
    classes = [tr('нет изменений'), tr('изменение')]
    out = confusion(pred.astype(np.int64), ref.astype(np.int64), classes, dom)
    ch = out['per_class'][classes[1]]
    out.update(basis=tr('блоки') if block > 1 else tr('пиксели'), block=int(block), min_share=float(min_share),
               precision=ch['precision'], recall=ch['recall'], f1=ch['f1'], iou=ch['iou'],
               ref_fraction=float(ref[dom].mean()) if dom.any() else float('nan'),
               pred_fraction=float(pred[dom].mean()) if dom.any() else float('nan'))
    return out


def load_reference_mask(path: str | Path, shape: tuple[int, int], georef=None, line_width_px: int = 3,
                        attribute: str | None = None, value=None) -> np.ndarray:
    """Эталон на сетке результата: растровая маска (ненулевые пиксели) или векторный слой.

    Для вектора нужна геопривязка результата (``georef``), если координаты слоя не пиксельные; линии
    растеризуются шириной ``line_width_px``. ``attribute``/``value`` — отбор объектов по атрибуту.
    """
    p = Path(path)
    H, W = shape
    ext = p.suffix.lower()
    if ext in ('.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp'):
        from .io_raster import load_raster
        r = load_raster(p)
        a = np.asarray(r.array)
        m = (a.max(axis=2) if a.ndim == 3 else a) > 0
        if m.shape != (H, W):
            raise ValueError(tr('Размер маски эталона {mask_size} не совпадает с результатом {result_size}',
                                mask_size=m.shape[::-1], result_size=(W, H)))
        return m
    from .io_adapters import load_vector
    fs = load_vector(p)
    out = np.zeros((H, W), np.uint8)
    transformer = None
    if georef is not None:
        if fs.crs and georef.crs and fs.crs != georef.crs:
            from pyproj import Transformer

            from .geo import parse_crs
            transformer = Transformer.from_crs(parse_crs(fs.crs), parse_crs(georef.crs), always_xy=True)

    def px(coords) -> np.ndarray:
        c = np.asarray(coords, float).reshape(-1, 2)[:, :2]
        if georef is None:
            return np.round(c).astype(np.int32)
        if transformer is not None:
            x, y = transformer.transform(c[:, 0], c[:, 1])
            c = np.column_stack([x, y])
        return np.round(georef.xy_to_pixel(c)).astype(np.int32)

    def draw(g) -> None:
        t = g.geom_type
        if t == 'Polygon':
            cv2.fillPoly(out, [px(g.exterior.coords)], 1)
            for hole in g.interiors:
                cv2.fillPoly(out, [px(hole.coords)], 0)
        elif t in ('LineString', 'LinearRing'):
            cv2.polylines(out, [px(g.coords)], False, 1, max(1, int(line_width_px)))
        elif t == 'Point':
            q = px(g.coords)[0]
            cv2.circle(out, (int(q[0]), int(q[1])), max(1, int(line_width_px)), 1, -1)
        elif hasattr(g, 'geoms'):
            for sub in g.geoms:
                draw(sub)

    n = 0
    for f in fs.features:
        if attribute and str(f.properties.get(attribute)) != str(value):
            continue
        if f.geometry is not None and not f.geometry.is_empty:
            draw(f.geometry)
            n += 1
    if n == 0:
        raise ValueError(tr('В эталоне нет подходящих объектов'))
    return out.astype(bool)


def assess_result(result, reference: np.ndarray, block: int = 1, min_share: float = 0.0) -> dict:
    """Оценка результата анализа Cartalyze по эталонной маске (область — перекрытие карт)."""
    domain = np.asarray(result.overlap, bool)
    rep = binary(result.changes, reference, domain, block, min_share)
    rep['run'] = {'registration': result.params.registration, 'method': result.params.method,
                  'threshold': result.params.threshold,
                  'changes_sha256': (result.metadata or {}).get('changes_sha256')}
    return rep


def write_report(rep: dict, path: str | Path) -> Path:
    """CSV (матрица и показатели) или JSON — по расширению; проверяется чтением."""
    p = Path(path)
    if p.suffix.lower() == '.json':
        p.write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=float), encoding='utf-8')
        json.loads(p.read_text(encoding='utf-8'))
        return p
    with p.open('w', newline='', encoding='utf-8-sig') as fh:
        w = csv.writer(fh, delimiter=';')
        w.writerow([tr('Показатель'), tr('Значение')])
        for k in ('basis', 'block', 'n', 'overall_accuracy', 'kappa', 'precision', 'recall', 'f1', 'iou',
                  'ref_fraction', 'pred_fraction'):
            if k in rep:
                w.writerow([k, rep[k]])
        lo, hi = rep['oa_ci95']
        w.writerow(['oa_ci95', f'{lo:.6f}–{hi:.6f}'])
        w.writerow([])
        w.writerow([tr('эталон \\ результат'), *rep['classes']])
        for c, row in zip(rep['classes'], rep['matrix']):
            w.writerow([c, *row])
    with p.open(encoding='utf-8-sig') as fh:
        if 'overall_accuracy' not in fh.read():
            raise OSError(tr('Проверка чтения отчёта точности не пройдена'))
    return p
