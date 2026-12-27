"""Регистрация растров по опорным точкам без изменения исходных данных."""
from dataclasses import dataclass

import numpy as np

from .i18n import tr


@dataclass(frozen=True)
class RegistrationResult:
    matrix: np.ndarray
    rmse: float
    point_count: int


def estimate_affine(source_points, target_points) -> RegistrationResult:
    """Оценить affine-преобразование source -> target по >=3 точкам.

    RMSE относится к точкам подгонки, не к независимой валидации.
    """
    source = np.asarray(source_points, dtype=np.float64)
    target = np.asarray(target_points, dtype=np.float64)
    if source.ndim != 2 or source.shape[1] != 2 or source.shape != target.shape or len(source) < 3:
        raise ValueError(tr('Требуются не менее трёх соответствующих пар точек Nx2'))
    if not np.isfinite(source).all() or not np.isfinite(target).all():
        raise ValueError(tr('Координаты должны быть конечными числами'))
    design = np.column_stack([source, np.ones(len(source))])
    if np.linalg.matrix_rank(design) != 3:
        raise ValueError(tr('Опорные точки вырождены или коллинеарны'))
    coefficients, *_ = np.linalg.lstsq(design, target, rcond=None)
    if np.linalg.matrix_rank(coefficients[:2]) != 2:
        raise ValueError(tr('Преобразование вырождено'))
    predicted = design @ coefficients
    rmse = float(np.sqrt(np.mean(np.sum((predicted - target) ** 2, axis=1))))
    return RegistrationResult(coefficients.T, rmse, len(source))


def transform_points(points, matrix):
    points = np.asarray(points, dtype=np.float64)
    matrix = np.asarray(matrix, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 2 or matrix.shape != (2, 3):
        raise ValueError(tr('Ожидаются точки Nx2 и affine-матрица 2x3'))
    return np.column_stack([points, np.ones(len(points))]) @ matrix.T
