"""Базовая разностная маска только в допустимой области покрытия."""
import numpy as np

from .i18n import tr


def difference_mask(reference, registered, overlap_mask, threshold=20):
    """Вернуть boolean-маску пиксельных различий, не географических изменений."""
    a = np.asarray(reference)
    b = np.asarray(registered)
    overlap = np.asarray(overlap_mask, dtype=bool)
    if not a.size or not b.size or a.shape != b.shape or a.ndim not in (2, 3) or overlap.shape != a.shape[:2]:
        raise ValueError(tr('Размеры изображений или overlap_mask несовместимы'))
    if not np.issubdtype(a.dtype, np.number) or not np.issubdtype(b.dtype, np.number):
        raise ValueError(tr('Изображения должны содержать числовые значения'))
    if threshold < 0 or not np.isfinite(threshold):
        raise ValueError(tr('Порог должен быть неотрицательным конечным числом'))
    if not np.isfinite(a).all() or not np.isfinite(b).all():
        raise ValueError(tr("Изображения содержат NaN или Inf"))
    delta = np.abs(a.astype(np.float64) - b.astype(np.float64))
    changed = np.any(delta > threshold, axis=2) if a.ndim == 3 else delta > threshold
    return changed & overlap
