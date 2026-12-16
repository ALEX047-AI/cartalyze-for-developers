"""Сегментация растровой карты на «куски» (кандидаты объектов) для классификации.

Конвейер:
1. сглаживание (медиана + билатеральный фильтр), перевод в Lab;
2. оценка цвета бумаги и локальной подсветки, адаптивный порог переднего плана (цвет + тёмный штрих);
3. цветовые слои — автоматическая кластеризация Lab (пики гистограммы + k-средние);
4. по каждому слою: закрытие 3x3 (сшивает разрывы от линий сетки/подписей), связные компоненты;
5. разложение смешанных компонент «площадной блок + линии» (дом, касающийся дороги того же цвета):
   морфологическое открытие эллипсом диаметром ≈ 2·(тонкая ширина)+3 отделяет толстые части от тонких;
6. для каждого куска — геометрические дескрипторы (cv_features.shape_descriptors), цвет, контекст слоя.

Классы кускам присваивает :mod:`cartalyze.cv_classify`.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .cv_features import (
    colour_layers,
    delta_e,
    estimate_paper,
    foreground_mask,
    local_background,
    paper_like,
    shape_descriptors,
    smooth_rgb,
    to_lab,
)


@dataclass
class Piece:
    """Кандидат объекта: маска в вырезке bbox и признаки."""
    x: int
    y: int
    mask: np.ndarray            # bool h×w (вырезка)
    layer: int
    kind: str                   # 'whole' | 'blob' | 'thin'
    shape: dict = field(default_factory=dict)
    colour: dict = field(default_factory=dict)

    @property
    def bbox(self) -> list[int]:
        return [self.x, self.y, int(self.mask.shape[1]), int(self.mask.shape[0])]

    @property
    def pixels(self) -> int:
        return int(self.mask.sum())


@dataclass
class Segmentation:
    shape: tuple[int, int]
    paper: np.ndarray
    sigma: tuple[float, float]
    fg_threshold: dict
    fg: np.ndarray
    centres: np.ndarray
    layer_stats: list[dict]
    pieces: list[Piece]


def _components(m8: np.ndarray, min_pixels: int):
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m8, connectivity=8)
    for i in range(1, n):
        x, y, w, h, a = (int(v) for v in stats[i])
        if a < min_pixels:
            continue
        yield x, y, (lab[y:y + h, x:x + w] == i)


def _decompose(comp: np.ndarray, min_pixels: int) -> list[tuple[str, np.ndarray]]:
    """Разделение компоненты на толстые блоки и тонкие линии, если ширина штриха сильно неоднородна."""
    m8 = comp.astype(np.uint8)
    area = int(m8.sum())
    if area < 6 * min_pixels:
        return [('whole', comp)]
    dt = cv2.distanceTransform(np.pad(m8, 1), cv2.DIST_L2, 3)[1:-1, 1:-1]
    ridge = (dt >= cv2.dilate(dt, np.ones((3, 3), np.uint8)) - 1e-3) & comp
    rv = dt[ridge]
    if len(rv) < 10:
        return [('whole', comp)]
    thin_w = float(np.percentile(rv, 30))
    thick_w = float(np.percentile(rv, 95))
    if thick_w < 2.2 * thin_w + 1.5 or thin_w > 12:
        return [('whole', comp)]
    k = int(2 * round(thin_w) + 3)
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    blob = cv2.morphologyEx(np.pad(m8, k), cv2.MORPH_OPEN, ker)[k:-k, k:-k].astype(bool)
    if blob.sum() < min_pixels or blob.sum() > 0.97 * area:
        return [('whole', comp)]
    grown = cv2.dilate(blob.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool) & comp
    thin = comp & ~grown
    out: list[tuple[str, np.ndarray]] = []
    for kind, mm in (('blob', grown), ('thin', thin)):
        n, lab, stats, _ = cv2.connectedComponentsWithStats(mm.astype(np.uint8), connectivity=8)
        for i in range(1, n):
            if stats[i, 4] < min_pixels:
                continue
            out.append((kind, lab == i))
    if len([o for o in out if o[0] == 'thin']) == 0:
        return [('whole', comp)]
    return out


def segment(rgb: np.ndarray, valid: np.ndarray | None = None, min_pixels: int = 20,
            max_pieces: int = 20000) -> Segmentation:
    """Разбиение RGB uint8 HxWx3 на куски-кандидаты с признаками."""
    img = np.asarray(rgb)
    H, W = img.shape[:2]
    lab_s = to_lab(smooth_rgb(img))
    paper, sigma_l, sigma_ab = estimate_paper(lab_s, valid)
    bg = local_background(lab_s, paper, paper_like(lab_s, paper, sigma_l, sigma_ab), valid)
    fg, fg_thr = foreground_mask(lab_s, bg, sigma_l, sigma_ab, valid)
    labels, centres = colour_layers(lab_s, fg, min_count=max(30, min_pixels))
    de_bg = delta_e(lab_s, bg)
    pieces: list[Piece] = []
    layer_stats: list[dict] = []
    k3 = np.ones((3, 3), np.uint8)
    for k in range(len(centres)):
        m = (labels == k)
        if valid is not None:
            m &= np.asarray(valid, bool)
        m8 = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_CLOSE, k3)
        if valid is not None:
            m8 &= np.asarray(valid, np.uint8)
        start = len(pieces)
        for x, y, comp in _components(m8, min_pixels):
            for kind, sub in _decompose(comp, min_pixels):
                ys, xs = np.nonzero(sub)
                y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
                crop = sub[y0:y1, x0:x1]
                pieces.append(Piece(x + int(x0), y + int(y0), crop, k, kind))
            if len(pieces) >= max_pieces:
                break
        lp = pieces[start:]
        cov = float(sum(p.pixels for p in lp)) / float(H * W)
        layer_stats.append({'layer': k, 'lab': centres[k].tolist(), 'coverage': cov, 'pieces': len(lp)})
        if len(pieces) >= max_pieces:
            break
    # признаки кусков
    for p in pieces:
        p.shape = shape_descriptors(np.pad(p.mask, 1))
        sl = (slice(p.y, p.y + p.mask.shape[0]), slice(p.x, p.x + p.mask.shape[1]))
        px = lab_s[sl][p.mask]
        bgp = bg[sl][p.mask]
        mean = px.mean(0)
        dlab = mean - bgp.mean(0)
        chroma = float(np.hypot(mean[1], mean[2]))
        p.colour = {'L': float(mean[0]), 'a': float(mean[1]), 'b': float(mean[2]), 'chroma': chroma,
                    'dL': float(dlab[0]), 'da': float(dlab[1]), 'db': float(dlab[2]),
                    'de': float(de_bg[sl][p.mask].mean()), 'std': float(px.std(0).mean()),
                    'border': float(p.x == 0 or p.y == 0 or p.x + p.mask.shape[1] >= W
                                    or p.y + p.mask.shape[0] >= H)}
    # контекст слоя
    by_layer: dict[int, list[Piece]] = {}
    for p in pieces:
        by_layer.setdefault(p.layer, []).append(p)
    for st in layer_stats:
        lp = by_layer.get(st['layer'], [])
        if lp:
            areas = np.array([q.pixels for q in lp], float)
            lin = np.array([q.shape.get('length_ratio', 0) > 8 for q in lp], float)
            st['linear_share'] = float((areas * lin).sum() / areas.sum())
            st['median_log_area'] = float(np.median(np.log10(areas)))
        else:
            st['linear_share'] = 0.0
            st['median_log_area'] = 0.0
    return Segmentation((H, W), paper, (sigma_l, sigma_ab), fg_thr, fg, centres, layer_stats, pieces)
