"""Полный цикл анализа: регистрация -> маска перекрытия -> маска различий -> статистика.

Результат — различия пикселей между двумя изображениями после совмещения.
Это не подтверждённые изменения местности: условные обозначения, обновления
стиля карты и ошибки совмещения также создают различия.
"""
from __future__ import annotations

import hashlib
import time
import tracemalloc
from dataclasses import asdict, dataclass, field

import cv2
import numpy as np

from . import __version__
from .adaptive import adaptive_mask
from .engines import NativeEngine, QGISEngine
from .geo import GeoRef, pixel_area_m2
from .interpolation import matched_mask
from .refinement import refined_mask
from .registration import transform_points
from .tasks import CancelToken, ProgressFn, noop_progress

METHODS = ('baseline', 'refined', 'matched', 'adaptive', 'robust')
REGISTRATIONS = ('manual', 'orb', 'sift')
ENGINES = ('native', 'qgis')

METHOD_NOTES = {
    'baseline': 'Базовая попиксельная разность в области перекрытия.',
    'refined': 'P4.3: подавление малых остаточных различий (медиана, локальное сопоставление, min_area).',
    'matched': 'P4.4 (экспериментально): компенсация билинейной интерполяции; проверено на синтетике.',
    'adaptive': 'P4.5 (экспериментально): порог по оценке остаточного шума; слабоконтрастные изменения могут теряться.',
    'robust': '2.0: признаки, не зависящие от перестановки каналов, робастная нормализация яркости, '
              'допуск сдвига, порог Otsu с нижней границей; малые объекты (< 5 px) могут теряться.',
}


@dataclass(frozen=True)
class AnalysisParams:
    registration: str = 'manual'
    method: str = 'baseline'
    threshold: float = 20.0
    engine: str = 'native'
    seed: int = 17
    max_features: int = 3500
    ratio: float = 0.75
    reprojection_threshold: float = 3.0
    min_area: int = 9
    radius: int = 1
    photometric: str = 'none'

    def validate(self) -> None:
        if self.registration not in REGISTRATIONS:
            raise ValueError(f'Режим регистрации: {REGISTRATIONS}')
        if self.method not in METHODS:
            raise ValueError(f'Метод сравнения: {METHODS}')
        from .photometric import MODES as PHOTO_MODES
        if self.photometric not in PHOTO_MODES:
            raise ValueError(f'Нормализация яркости: {PHOTO_MODES}')
        if self.engine not in ENGINES:
            raise ValueError(f'Движок: {ENGINES}')
        if not np.isfinite(self.threshold) or not 0 <= self.threshold <= 255:
            raise ValueError('Порог должен быть числом от 0 до 255')
        if self.engine == 'qgis' and self.registration != 'manual':
            raise ValueError('QGIS-движок поддерживает только ручную регистрацию')

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> AnalysisParams:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)


@dataclass
class AnalysisResult:
    params: AnalysisParams
    matrix: np.ndarray
    registered: np.ndarray
    overlap: np.ndarray
    changes: np.ndarray
    fit_rmse_px: float
    validation_rmse_px: float | None
    statistics: dict
    metadata: dict
    georef: GeoRef | None = None
    warnings: list[str] = field(default_factory=list)
    regions: list[dict] = field(default_factory=list)


def engine_status() -> dict:
    """Фактическая доступность движков; QGIS не подменяется Native."""
    out = {'native': {'available': True}}
    try:
        QGISEngine()
        out['qgis'] = {'available': True}
    except RuntimeError as exc:
        out['qgis'] = {'available': False, 'reason': str(exc)}
    return out


def find_regions(changes: np.ndarray, georef: GeoRef | None = None, limit: int = 200) -> list[dict]:
    """Связные области различий, по убыванию площади (в пикселях и, если возможно, в м²)."""
    count, _, stats, centroids = cv2.connectedComponentsWithStats(changes.astype(np.uint8), connectivity=8)
    order = sorted(range(1, count), key=lambda i: -int(stats[i, cv2.CC_STAT_AREA]))[:limit]
    regions = []
    for rank, i in enumerate(order, 1):
        x, y, w, h, area = (int(v) for v in stats[i])
        item = {'id': rank, 'pixels': area, 'bbox_px': [x, y, w, h],
                'centroid_px': [float(centroids[i][0]), float(centroids[i][1])]}
        area_m2 = pixel_area_m2(georef, area)
        if area_m2 is not None:
            item['area_m2'] = area_m2
        regions.append(item)
    return regions


BYTES_PER_PIXEL = 60        # измерено на 3-48 Мпикс: ~58 байт/пикс. пика RSS для RGB-пары
DEFAULT_MEMORY_LIMIT = 4 * 2**30


def estimate_memory_bytes(reference: np.ndarray, moving: np.ndarray) -> int:
    """Оценка пика памяти анализа (эмпирическая; блочная обработка не реализована)."""
    return int((reference.shape[0] * reference.shape[1] + moving.shape[0] * moving.shape[1]) / 2 * BYTES_PER_PIXEL)


def _validate_images(reference: np.ndarray, moving: np.ndarray) -> None:
    for name, im in (('эталон', reference), ('совмещаемое', moving)):
        if im.dtype != np.uint8 or im.ndim != 3 or im.shape[2] != 3 or not im.size:
            raise ValueError(f'Изображение «{name}» должно быть непустым RGB uint8 (HxWx3)')


def run_analysis(reference: np.ndarray, moving: np.ndarray, params: AnalysisParams,
                 source_points=None, target_points=None, validation=None,
                 reference_geo: GeoRef | None = None, cancel: CancelToken | None = None,
                 progress: ProgressFn = noop_progress,
                 memory_limit: int = DEFAULT_MEMORY_LIMIT) -> AnalysisResult:
    """Выполнить анализ. Вход не изменяется. Движок QGIS при недоступности даёт ошибку."""
    params.validate()
    cancel = cancel or CancelToken()
    _validate_images(reference, moving)
    need = estimate_memory_bytes(reference, moving)
    if need > memory_limit:
        raise ValueError(f'Для анализа нужно примерно {need / 2**30:.1f} ГиБ памяти (лимит {memory_limit / 2**30:.1f} ГиБ); '
                         'уменьшите растры или используйте блочный режим (cartalyze.tiled) для сравнения больших растров')
    warnings: list[str] = []
    if params.photometric != 'none':
        from .photometric import normalize_to_reference
        moving = normalize_to_reference(moving, reference, params.photometric)
        warnings.append('Применена нормализация яркости/контраста; различия оформления (знаки, шрифты) она не устраняет')
    started = time.perf_counter()
    tracemalloc.start()
    try:
        progress(0.05, 'Регистрация')
        cancel.check()
        if params.registration == 'manual':
            if source_points is None or target_points is None:
                raise ValueError('Для ручной регистрации нужны контрольные точки')
            engine = NativeEngine() if params.engine == 'native' else QGISEngine()
            out = engine.analyze(reference, moving, source_points, target_points,
                                 validation=validation, threshold=params.threshold)
            auto = None
        else:
            if params.engine != 'native':
                raise ValueError('Автоматическая регистрация доступна только в Native')
            from .automatic import automatic_affine
            auto = automatic_affine(reference, moving, method=params.registration.upper(),
                                    max_features=params.max_features, ratio=params.ratio,
                                    reprojection_threshold=params.reprojection_threshold,
                                    validation=validation, seed=params.seed)
            cancel.check()
            h, w = reference.shape[:2]
            registered = cv2.warpAffine(moving, auto.matrix, (w, h), flags=cv2.INTER_LINEAR)
            overlap = cv2.warpAffine(np.ones(moving.shape[:2], np.uint8), auto.matrix, (w, h),
                                     flags=cv2.INTER_NEAREST) > 0
            from .comparison import difference_mask
            from .engines import AnalysisOutput
            out = AnalysisOutput('native', auto.matrix, auto.inlier_rmse_px, auto.validation_rmse_px,
                                 registered, overlap,
                                 difference_mask(reference, registered, overlap, params.threshold))
        cancel.check()
        progress(0.6, f'Сравнение: {params.method}')
        changes, diag = out.changes, {}
        if params.method == 'refined':
            changes = refined_mask(reference, out.registered, out.overlap, params.threshold,
                                   params.radius, params.min_area)
        elif params.method == 'matched':
            changes = matched_mask(reference, out.registered, out.overlap, out.matrix,
                                   moving.shape[:2], params.threshold)
        elif params.method == 'adaptive':
            changes, diag = adaptive_mask(reference, out.registered, out.overlap, out.matrix,
                                          moving.shape[:2], params.threshold)
        elif params.method == 'robust':
            from .change2 import robust_change
            rob = robust_change(reference, out.registered, out.overlap, params.threshold,
                                int(params.radius), int(params.min_area), check=cancel.check)
            changes, diag = rob.mask, rob.diagnostics
        cancel.check()
        progress(0.85, 'Статистика')
        overlap_px = int(out.overlap.sum())
        if overlap_px == 0:
            warnings.append('Области не перекрываются: сравнение невозможно')
        elif overlap_px < 0.5 * out.overlap.size:
            warnings.append('Перекрытие меньше 50% кадра эталона')
        if validation is None:
            warnings.append('Независимые контрольные точки не заданы: RMSE подгонки не является оценкой точности')
        regions = find_regions(changes & out.overlap, reference_geo)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    changed = int((changes & out.overlap).sum())
    stats = {
        'overlap_pixels': overlap_px, 'changed_pixels': changed,
        'changed_fraction_of_overlap': (changed / overlap_px) if overlap_px else None,
        'regions': len(regions), 'wall_seconds': time.perf_counter() - started,
        'python_peak_allocated_bytes': int(peak),
        'memory_note': 'tracemalloc учитывает только выделения Python/NumPy, не полный RSS',
        'diagnostics': diag, 'method_note': METHOD_NOTES[params.method],
    }
    area = pixel_area_m2(reference_geo, changed)
    if area is not None:
        stats['changed_area_m2'] = area
    elif reference_geo is None:
        warnings.append('Эталон не геореферирован: площади и расстояния не вычисляются')
    progress(1.0, 'Готово')
    digest = hashlib.sha256((changes & out.overlap).tobytes()).hexdigest()
    meta = {'cartalyze_version': __version__, 'params': params.to_dict(), 'engine': out.engine,
            'matrix': np.asarray(out.matrix).tolist(), 'changes_sha256': digest,
            'source_points': None if auto is not None or source_points is None else np.asarray(source_points, float).tolist(),
            'target_points': None if auto is not None or target_points is None else np.asarray(target_points, float).tolist(),
            'auto_inliers': int(auto.inliers.sum()) if auto is not None else None,
            'auto_matches': int(auto.matches) if auto is not None else None,
            'disclaimer': 'Различия пикселей не равны подтверждённым изменениям территории.'}
    return AnalysisResult(params, np.asarray(out.matrix, float), out.registered, out.overlap,
                          changes & out.overlap, float(out.fit_rmse_px), out.validation_rmse_px,
                          stats, meta, reference_geo, warnings, regions)


def map_points(points, matrix) -> np.ndarray:
    return transform_points(points, matrix)
