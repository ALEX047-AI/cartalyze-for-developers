"""Единые контракты для геоядер; неподдерживаемые операции не подменяются."""
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from .comparison import difference_mask
from .i18n import tr
from .registration import estimate_affine


@dataclass
class AnalysisOutput:
    engine: str
    matrix: np.ndarray
    fit_rmse_px: float
    validation_rmse_px: float | None
    registered: np.ndarray
    overlap: np.ndarray
    changes: np.ndarray

class GeoEngine(Protocol):
    name: str
    def analyze(self, reference, moving, source_points, target_points, validation=None, threshold=20) -> AnalysisOutput: ...

class NativeEngine:
    name = 'native'
    def analyze(self, reference, moving, source_points, target_points, validation=None, threshold=20,
                compute_changes=True):
        """``compute_changes=False`` пропускает базовую маску изменений (не нужна методам, кроме baseline)."""
        import cv2

        from .registration import transform_points
        reference = np.asarray(reference)
        moving = np.asarray(moving)
        if not reference.size or not moving.size or reference.ndim != 3 or moving.ndim != 3 or reference.shape[2] != 3 or moving.shape[2] != 3:
            raise ValueError(tr('Ожидаются RGB-изображения HxWx3'))
        result = estimate_affine(source_points, target_points)
        h, w = reference.shape[:2]
        registered = cv2.warpAffine(moving, result.matrix, (w,h), flags=cv2.INTER_LINEAR)
        support = np.ones(moving.shape[:2], dtype=np.uint8)
        overlap = cv2.warpAffine(support, result.matrix, (w,h), flags=cv2.INTER_NEAREST) > 0
        validation_rmse = None
        if validation is not None:
            src, dst = validation
            predicted = transform_points(src, result.matrix)
            dst = np.asarray(dst, dtype=float)
            if predicted.shape != dst.shape or len(dst)==0 or not np.isfinite(predicted).all() or not np.isfinite(dst).all():
                raise ValueError(tr('Неверные независимые контрольные точки'))
            validation_rmse = float(np.sqrt(np.mean(np.sum((predicted-dst)**2, axis=1))))
        changes = difference_mask(reference, registered, overlap, threshold) if compute_changes else None
        return AnalysisOutput(self.name, result.matrix, result.rmse, validation_rmse, registered, overlap, changes)

    def analyze_auto(self, reference, moving, method='ORB', threshold=20, validation=None):
        """Автоматическая регистрация с протоколом качества."""
        import cv2

        from .automatic import automatic_affine
        auto=automatic_affine(reference,moving,method=method,validation=validation)
        h,w=reference.shape[:2]
        registered=cv2.warpAffine(moving,auto.matrix,(w,h))
        support=np.ones(moving.shape[:2],dtype=np.uint8)
        overlap=cv2.warpAffine(support,auto.matrix,(w,h),flags=cv2.INTER_NEAREST)>0
        changes=difference_mask(reference,registered,overlap,threshold)
        output=AnalysisOutput(self.name,auto.matrix,auto.inlier_rmse_px,
                              auto.validation_rmse_px,registered,overlap,changes)
        return output,auto

class QGISEngine:
    name = 'qgis'
    def __init__(self):
        try:
            import qgis.core  # noqa: F401  (проверка наличия PyQGIS)
            from osgeo import gdal
        except ImportError as exc:
            raise RuntimeError(tr('Требуется окружение QGIS с PyQGIS и GDAL.')) from exc
        self.gdal = gdal

    def analyze(self, reference, moving, source_points, target_points, validation=None, threshold=20):
        from .qgis_backend import analyze_gdal
        return analyze_gdal(self.gdal, reference, moving, source_points, target_points, validation, threshold)
