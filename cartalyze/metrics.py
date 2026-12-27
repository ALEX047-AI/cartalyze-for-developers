"""Метрики качества масок и совмещения. Все знаменатели равны нулю -> None (не 0 и не 1)."""
from __future__ import annotations

import numpy as np

from .i18n import tr


def _ratio(num: float, den: float) -> float | None:
    return float(num / den) if den else None


def mask_metrics(predicted, truth, domain=None) -> dict:
    """Precision/Recall/F1/Dice/IoU/MAE бинарных масок внутри области `domain`."""
    p = np.asarray(predicted, dtype=bool)
    t = np.asarray(truth, dtype=bool)
    if p.shape != t.shape or p.ndim != 2 or not p.size:
        raise ValueError(tr('Маски должны быть двумерными и одного размера'))
    d = np.ones_like(p) if domain is None else np.asarray(domain, dtype=bool)
    if d.shape != p.shape:
        raise ValueError(tr('Область оценки не совпадает по размеру с масками'))
    if not d.any():
        raise ValueError(tr('Область оценки пуста'))
    p, t = p & d, t & d
    tp = int((p & t).sum())
    fp = int((p & ~t).sum())
    fn = int((~p & t).sum())
    n = int(d.sum())
    precision, recall = _ratio(tp, tp + fp), _ratio(tp, tp + fn)
    f1 = _ratio(2 * tp, 2 * tp + fp + fn)
    return {'tp': tp, 'fp': fp, 'fn': fn, 'tn': n - tp - fp - fn, 'evaluated_pixels': n,
            'precision': precision, 'recall': recall, 'f1': f1, 'dice': f1,
            'iou': _ratio(tp, tp + fp + fn), 'mae': float((fp + fn) / n)}


def point_rmse(predicted, expected) -> float:
    a, b = np.asarray(predicted, dtype=float), np.asarray(expected, dtype=float)
    if a.shape != b.shape or a.ndim != 2 or a.shape[1] != 2 or not len(a):
        raise ValueError(tr('Ожидаются непустые массивы точек Nx2 одинаковой формы'))
    return float(np.sqrt(np.mean(np.sum((a - b) ** 2, axis=1))))


def object_metrics(predicted, truth, min_iou: float = 0.3, min_pixels: int = 1) -> dict:
    """Объектные Precision/Recall/F1 (CT-06/CT-14): связные компоненты масок сопоставляются жадно по IoU >= min_iou.

    Это метрика обнаружения объектов-областей изменений, а не семантического распознавания зданий/дорог.
    """
    import cv2
    p = np.asarray(predicted, dtype=bool)
    t = np.asarray(truth, dtype=bool)
    if p.shape != t.shape or p.ndim != 2 or not p.size:
        raise ValueError(tr('Маски должны быть двумерными и одного размера'))
    if not 0 < min_iou <= 1:
        raise ValueError(tr('min_iou должен быть в (0, 1]'))

    def comps(m):
        n, lab = cv2.connectedComponents(m.astype(np.uint8), connectivity=8)
        return [lab == i for i in range(1, n) if int((lab == i).sum()) >= min_pixels]
    pc, tc = comps(p), comps(t)
    pairs = []
    for i, a in enumerate(pc):
        for j, b in enumerate(tc):
            inter = int((a & b).sum())
            if inter:
                pairs.append((inter / int((a | b).sum()), i, j))
    used_p, used_t, tp = set(), set(), 0
    for iou, i, j in sorted(pairs, reverse=True):
        if iou >= min_iou and i not in used_p and j not in used_t:
            used_p.add(i)
            used_t.add(j)
            tp += 1
    fp, fn = len(pc) - tp, len(tc) - tp
    return {'objects_predicted': len(pc), 'objects_truth': len(tc), 'tp': tp, 'fp': fp, 'fn': fn,
            'precision': _ratio(tp, tp + fp), 'recall': _ratio(tp, tp + fn), 'f1': _ratio(2 * tp, 2 * tp + fp + fn),
            'min_iou': min_iou}
