"""Полный цикл анализа: регистрация -> маска перекрытия -> маска различий -> статистика.

Результат — различия пикселей между двумя изображениями после совмещения.
Это не подтверждённые изменения местности: условные обозначения, обновления
стиля карты и ошибки совмещения также создают различия.

Область сравнения (домен) = геометрическое перекрытие ∩ валидные данные обеих карт (NoData исключается,
если ``params.use_nodata``) ∩ ОИ (``params.roi``, если задана). Различия вне домена не сообщаются,
доля изменений считается относительно домена.
"""
from __future__ import annotations

import gc
import hashlib
import itertools
import math
import tempfile
import time
import tracemalloc
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import cv2
import numpy as np

from . import __version__
from .adaptive import adaptive_mask
from .engines import NativeEngine, QGISEngine
from .geo import GeoRef, pixel_area_m2
from .i18n import N_, tr
from .interpolation import matched_mask
from .refinement import refined_mask
from .tasks import CancelToken, ProgressFn, noop_progress

METHODS = ('baseline', 'refined', 'matched', 'adaptive', 'robust')
REGISTRATIONS = ('manual', 'orb', 'sift', 'saved', 'georef')
ENGINES = ('native', 'qgis')
TRANSFORM_MODELS = ('affine', 'homography')
TILED_MODES = ('auto', 'off', 'on')
MIN_POINTS = {'affine': 3, 'homography': 4}
RECOMMENDED_POINTS = {'affine': 6, 'homography': 8}
RANSAC_MAX_SAMPLES = 2000

METHOD_NOTES = {
    'baseline': N_('Базовая попиксельная разность в области перекрытия.'),
    'refined': N_('P4.3: подавление малых остаточных различий (медиана, локальное сопоставление, min_area).'),
    'matched': N_('P4.4 (экспериментально): компенсация билинейной интерполяции; проверено на синтетике.'),
    'adaptive': N_('P4.5 (экспериментально): порог по оценке остаточного шума; слабоконтрастные изменения могут '
                   'теряться.'),
    'robust': N_('2.0: признаки, не зависящие от перестановки каналов, робастная нормализация яркости, допуск '
                 'сдвига, порог Otsu с нижней границей; малые объекты (< 5 px) могут теряться.'),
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
    transform_model: str = 'affine'
    manual_robust: bool = False
    robust_threshold: float = 3.0
    tiled: str = 'auto'
    use_nodata: bool = True
    roi: list | None = None

    def validate(self) -> None:
        if self.registration not in REGISTRATIONS:
            raise ValueError(tr('Режим регистрации: {modes}', modes=REGISTRATIONS))
        if self.method not in METHODS:
            raise ValueError(tr('Метод сравнения: {methods}', methods=METHODS))
        from .photometric import MODES as PHOTO_MODES
        if self.photometric not in PHOTO_MODES:
            raise ValueError(tr('Нормализация яркости: {modes}', modes=PHOTO_MODES))
        if self.engine not in ENGINES:
            raise ValueError(tr('Движок: {engines}', engines=ENGINES))
        if not np.isfinite(self.threshold) or not 0 <= self.threshold <= 255:
            raise ValueError(tr('Порог должен быть числом от 0 до 255'))
        if self.engine == 'qgis' and self.registration != 'manual':
            raise ValueError(tr('QGIS-движок поддерживает только ручную регистрацию'))
        if self.transform_model not in TRANSFORM_MODELS:
            raise ValueError(tr('Модель преобразования: {models}', models=TRANSFORM_MODELS))
        if self.transform_model == 'homography' and self.engine == 'qgis':
            raise ValueError(tr('QGIS-движок поддерживает только affine-преобразование'))
        if self.transform_model == 'homography' and self.method in ('matched', 'adaptive'):
            raise ValueError(tr('Метод «{method}» моделирует только affine-интерполяцию; для homography '
                                'используйте baseline, refined или robust', method=self.method))
        try:
            rt = float(self.robust_threshold)
        except (TypeError, ValueError):
            rt = float('nan')
        if not np.isfinite(rt) or rt <= 0:
            raise ValueError(tr('Порог отбраковки опорных точек должен быть положительным числом (пиксели)'))
        if self.tiled not in TILED_MODES:
            raise ValueError(tr('Блочный режим: {modes}', modes=TILED_MODES))
        if self.roi is not None:
            _roi_values(self.roi)

    def to_dict(self) -> dict:
        d = asdict(self)
        if d['roi'] is not None:
            d['roi'] = [float(v) for v in d['roi']]
        return d

    @classmethod
    def from_dict(cls, data: dict) -> AnalysisParams:
        """Обратная совместимость: неизвестные ключи игнорируются, отсутствующие/None — по умолчанию."""
        known = {k: v for k, v in (data or {}).items() if k in cls.__dataclass_fields__}
        for key in [k for k, v in known.items() if v is None and k != 'roi']:
            known.pop(key)
        if known.get('roi') is not None:
            known['roi'] = list(known['roi'])
        for key in ('manual_robust', 'use_nodata'):
            if key in known:
                known[key] = bool(known[key])
        return cls(**known)


def _roi_values(roi) -> tuple[float, float, float, float]:
    try:
        vals = [float(v) for v in roi]
    except (TypeError, ValueError) as exc:
        raise ValueError(tr('ОИ задаётся списком [x0, y0, x1, y1] в пикселях эталона')) from exc
    if len(vals) != 4 or not np.isfinite(vals).all():
        raise ValueError(tr('ОИ задаётся списком из 4 конечных чисел [x0, y0, x1, y1]'))
    x0, y0, x1, y1 = vals
    if x1 <= x0 or y1 <= y0:
        raise ValueError(tr('ОИ пуста: нужно x1 > x0 и y1 > y0'))
    return x0, y0, x1, y1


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
    difference: np.ndarray | None = None      # uint8 HxW модуль различия после регистрации (0 вне домена)
    gcp_inliers: list[bool] | None = None     # ручные точки: True — точка использована в подгонке
    used_tiled: bool = False
    transform_model: str = 'affine'
    roi: list | None = None                   # фактическая ОИ [x0, y0, x1, y1] (после обрезки по кадру)


def engine_status() -> dict:
    """Фактическая доступность движков; QGIS не подменяется Native."""
    out = {'native': {'available': True}}
    try:
        QGISEngine()
        out['qgis'] = {'available': True}
    except RuntimeError as exc:
        out['qgis'] = {'available': False, 'reason': str(exc)}
    return out


class RegionList(list):
    """Список областей; ``total`` — всего связных областей, ``truncated`` — список усечён до ``limit``."""
    total: int = 0
    truncated: bool = False


def find_regions(changes: np.ndarray, georef: GeoRef | None = None, limit: int = 200) -> RegionList:
    """Связные области различий, по убыванию площади (в пикселях и, если возможно, в м²); не более ``limit``."""
    count, _, stats, centroids = cv2.connectedComponentsWithStats(changes.astype(np.uint8), connectivity=8)
    order = sorted(range(1, count), key=lambda i: -int(stats[i, cv2.CC_STAT_AREA]))[:limit]
    regions = RegionList()
    regions.total = count - 1
    regions.truncated = count - 1 > len(order)
    for rank, i in enumerate(order, 1):
        x, y, w, h, area = (int(v) for v in stats[i])
        item = {'id': rank, 'pixels': area, 'bbox_px': [x, y, w, h],
                'centroid_px': [float(centroids[i][0]), float(centroids[i][1])]}
        area_m2 = pixel_area_m2(georef, area)
        if area_m2 is not None:
            item['area_m2'] = area_m2
        regions.append(item)
    return regions


def change_heatmap(mask: np.ndarray, sigma_px: float = 15.0) -> np.ndarray:
    """Тепловая карта плотности различий: гауссово сглаживание маски, float32 0..1.

    Значение — взвешенная (гаусс, σ = ``sigma_px``) доля пикселей различий в окрестности; это
    визуализация концентрации различий, а не вероятность изменения.
    """
    m = np.asarray(mask)
    if m.ndim != 2 or not m.size:
        raise ValueError(tr('Маска должна быть непустым двумерным массивом'))
    try:
        sigma = float(sigma_px)
    except (TypeError, ValueError) as exc:
        raise ValueError(tr('sigma_px должно быть положительным числом')) from exc
    if not np.isfinite(sigma) or sigma <= 0:
        raise ValueError(tr('sigma_px должно быть положительным числом'))
    out = cv2.GaussianBlur((m != 0).astype(np.float32), (0, 0), sigma, borderType=cv2.BORDER_REFLECT)
    return np.clip(out, 0.0, 1.0).astype(np.float32)


BYTES_PER_PIXEL = 84        # baseline; см. METHOD_BYTES_PER_PIXEL
# Пик рабочего набора сверх входных растров, байт на пиксель (среднее эталона и совмещаемого), измерено на реальном
# листе USGS 26 Мпикс (Tests/perf/memory_estimate.py, rc.3): baseline/refined 81, matched 88, adaptive 104, robust 38;
# регистрация ORB/SIFT пик не повышает. Округлено вверх ~4 %. Прежняя оценка (60 по синтетике) занижала пик в 1,35–1,7
# раза для реальных карт с большим числом областей — дефект 16 полевых испытаний.
# Подсказка, не критерий: на реальных листах USGS разных изданий попиксельные методы отмечали 25–32 % площади, в т.ч.
# 25,9 % на контрольной паре без изменений местности (Tests/realworld, дефект 10); robust — 4–15 %.
HIGH_DIFF_HINT_FRACTION = 0.20
METHOD_BYTES_PER_PIXEL = {'baseline': 84, 'refined': 84, 'matched': 92, 'adaptive': 108, 'robust': 40}
TILED_BYTES_PER_REF_PIXEL = 24    # блочный режим: эталон, совмещённое, маски, разность, метки областей
TILED_BYTES_PER_MOVING_PIXEL = 6
TILED_MAX_BUDGET = 256 * 2**20
DEFAULT_MEMORY_LIMIT = 4 * 2**30


def estimate_memory_bytes(reference: np.ndarray, moving: np.ndarray, method: str = 'baseline') -> int:
    """Оценка пика памяти монолитного анализа сверх входных растров (эмпирическая, по методу)."""
    bpp = METHOD_BYTES_PER_PIXEL.get(method, max(METHOD_BYTES_PER_PIXEL.values()))
    return int((reference.shape[0] * reference.shape[1] + moving.shape[0] * moving.shape[1]) / 2 * bpp)


def estimate_tiled_memory_bytes(reference: np.ndarray, moving: np.ndarray) -> int:
    """Оценка памяти блочного режима без буфера полосы (полные растры и маски остаются в памяти)."""
    return int(reference.shape[0] * reference.shape[1] * TILED_BYTES_PER_REF_PIXEL
               + moving.shape[0] * moving.shape[1] * TILED_BYTES_PER_MOVING_PIXEL)


def _validate_images(reference: np.ndarray, moving: np.ndarray) -> None:
    for name, im in ((tr('эталон'), reference), (tr('совмещаемое'), moving)):
        if im.dtype != np.uint8 or im.ndim != 3 or im.shape[2] != 3 or not im.size:
            raise ValueError(tr('Изображение «{name}» должно быть непустым RGB uint8 (HxWx3)', name=name))


def _pairs(source_points, target_points) -> tuple[np.ndarray, np.ndarray]:
    try:
        src = np.asarray(source_points, dtype=np.float64)
        dst = np.asarray(target_points, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError(tr('Опорные точки должны быть числовыми массивами Nx2')) from exc
    if src.ndim != 2 or src.shape[1:] != (2,) or src.shape != dst.shape:
        raise ValueError(tr('Опорные точки: ожидаются два массива Nx2 одинаковой длины'))
    if not np.isfinite(src).all() or not np.isfinite(dst).all():
        raise ValueError(tr('Координаты опорных точек должны быть конечными числами'))
    return src, dst


def _fit(src: np.ndarray, dst: np.ndarray, model: str) -> np.ndarray:
    from . import registration2 as r2
    if model == 'affine':
        return r2._fit_affine(src, dst)
    return r2._fit_homography(src, dst)


def _residuals(matrix, src, dst) -> np.ndarray:
    from . import registration2 as r2
    try:
        return np.sqrt(((r2.apply(matrix, src) - dst) ** 2).sum(axis=1))
    except r2.RegistrationError:
        return np.full(len(src), np.inf)


def robust_gcp_inliers(source_points, target_points, model: str = 'affine', threshold: float = 3.0,
                       seed: int = 17) -> np.ndarray:
    """RANSAC по набору ручных опорных точек: булева маска inliers (невязка ≤ ``threshold`` px).

    Минимальные выборки (3 точки для affine, 4 для homography) перебираются полностью, если их не
    больше ``RANSAC_MAX_SAMPLES``, иначе выбираются случайно с ``seed`` (воспроизводимо). Лучший
    консенсус (больше inliers, затем меньше суммарная невязка) уточняется МНК по inliers.
    """
    if model not in MIN_POINTS:
        raise ValueError(tr('Модель преобразования: {models}', models=TRANSFORM_MODELS))
    src, dst = _pairs(source_points, target_points)
    k = MIN_POINTS[model]
    n = len(src)
    if n < k:
        raise ValueError(tr('Для модели {model} нужно не менее {k} пар точек (задано {n})', model=model, k=k, n=n))
    if n == k:
        return np.ones(n, bool)
    if math.comb(n, k) <= RANSAC_MAX_SAMPLES:
        samples = itertools.combinations(range(n), k)
    else:
        rng = np.random.default_rng(seed)
        samples = (tuple(rng.choice(n, size=k, replace=False)) for _ in range(RANSAC_MAX_SAMPLES))
    best, best_key = None, None
    for idx in samples:
        idx = list(idx)
        try:
            m = _fit(src[idx], dst[idx], model)
        except ValueError:
            continue
        res = _residuals(m, src, dst)
        inl = res <= threshold
        key = (int(inl.sum()), -float(res[inl].sum()))
        if best_key is None or key > best_key:
            best, best_key = inl, key
    if best is None or best.sum() < k:
        raise ValueError(tr('Робастная оценка не нашла согласованного набора опорных точек: проверьте точки или '
                            'увеличьте порог отбраковки'))
    for _ in range(3):                      # уточнение МНК по всем inliers
        try:
            m = _fit(src[best], dst[best], model)
        except ValueError:
            break
        new = _residuals(m, src, dst) <= threshold
        if new.sum() < k or np.array_equal(new, best):
            break
        best = new
    return best


def _validation_rmse(matrix, validation) -> float | None:
    if validation is None:
        return None
    from . import registration2 as r2
    try:
        src, dst = (np.asarray(x, dtype=np.float64) for x in validation)
    except (TypeError, ValueError) as exc:
        raise ValueError(tr('Неверные независимые контрольные точки')) from exc
    if src.shape != dst.shape or src.ndim != 2 or src.shape[1] != 2 or not len(src) \
            or not np.isfinite(src).all() or not np.isfinite(dst).all():
        raise ValueError(tr('Неверные независимые контрольные точки'))
    return r2.rmse(matrix, src, dst)


def _saved_matrix(saved_matrix) -> np.ndarray:
    if saved_matrix is None:
        raise ValueError(tr('Режим «saved»: сохранённое преобразование не задано'))
    try:
        m = np.asarray(saved_matrix, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError(tr('Сохранённое преобразование должно быть числовой матрицей 3x3')) from exc
    if m.size == 9:
        m = m.reshape(3, 3)
    elif m.size == 6:
        m = m.reshape(2, 3)
    else:
        raise ValueError(tr('Сохранённое преобразование должно быть матрицей 3x3 (или affine 2x3)'))
    if not np.isfinite(m).all():
        raise ValueError(tr('Сохранённое преобразование содержит нечисловые значения'))
    if m.shape == (3, 3):
        if abs(m[2, 2]) < 1e-12:
            raise ValueError(tr('Сохранённое преобразование вырождено (h33 = 0)'))
        m = m / m[2, 2]
        if abs(m[2, 0]) < 1e-12 and abs(m[2, 1]) < 1e-12:
            m = m[:2].copy()                 # affine в однородной записи
        elif abs(np.linalg.det(m)) < 1e-12:
            raise ValueError(tr('Сохранённое преобразование вырождено'))
    if m.shape == (2, 3) and abs(np.linalg.det(m[:, :2])) < 1e-12:
        raise ValueError(tr('Сохранённое преобразование вырождено'))
    return m


def _roi_slices(roi, shape, warnings: list[str]) -> tuple[list, tuple[slice, slice]]:
    x0, y0, x1, y1 = _roi_values(roi)
    h, w = shape[:2]
    cx0, cy0, cx1, cy1 = max(0.0, x0), max(0.0, y0), min(float(w), x1), min(float(h), y1)
    c0, r0 = int(math.floor(cx0)), int(math.floor(cy0))
    c1, r1 = int(math.ceil(cx1)), int(math.ceil(cy1))
    if c1 <= c0 or r1 <= r0 or cx1 <= cx0 or cy1 <= cy0:
        raise ValueError(tr('ОИ [{x0:g}, {y0:g}, {x1:g}, {y1:g}] вне кадра эталона {w}x{h}',
                            x0=x0, y0=y0, x1=x1, y1=y1, w=w, h=h))
    if (cx0, cy0, cx1, cy1) != (x0, y0, x1, y1):
        warnings.append(tr('ОИ обрезана по кадру эталона до [{cx0:g}, {cy0:g}, {cx1:g}, {cy1:g}]',
                           cx0=cx0, cy0=cy0, cx1=cx1, cy1=cy1))
    return [cx0, cy0, cx1, cy1], (slice(r0, r1), slice(c0, c1))


def _valid_mask(mask, shape, name: str) -> np.ndarray:
    m = np.asarray(mask)
    if m.shape != tuple(shape[:2]):
        raise ValueError(tr('Маска NoData «{name}» {shape} не совпадает с размером растра {raster_shape}',
                            name=name, shape=m.shape, raster_shape=tuple(shape[:2])))
    return m.astype(bool)


def _abs_difference(reference: np.ndarray, registered: np.ndarray, domain: np.ndarray) -> np.ndarray:
    d = cv2.absdiff(reference, registered).max(axis=2)
    d[~domain] = 0
    return d


def _homography_warnings(matrix, moving_shape, reference_shape) -> list[str]:
    """Диагностика homography средствами registration2: деформация, перспектива, перекрытие."""
    from . import registration2 as r2
    out = []
    dfm = r2.deformation(matrix)
    if not (1 / r2.MAX_SCALE <= dfm['scale_min'] and dfm['scale_max'] <= r2.MAX_SCALE)             or dfm['anisotropy'] > r2.MAX_ANISOTROPY:
        out.append(tr('Homography: экстремальная деформация (масштаб/скос за пределами допустимого) — проверьте '
                      'точки'))
    if dfm['reflection']:
        out.append(tr('Homography содержит зеркальное отражение: проверьте порядок точек'))
    if max(abs(v) for v in dfm.get('perspective', [0.0])) > r2.MAX_PERSPECTIVE:
        out.append(tr('Сильная перспективная составляющая homography: оценка может быть неустойчивой'))
    ov = r2.overlap_fraction(matrix, moving_shape, reference_shape)
    if 0 < ov < r2.MIN_OVERLAP:
        out.append(tr('Малое перекрытие после homography ({ov:.0%} кадра эталона)', ov=ov))
    return out


@dataclass
class _Registration:
    engine: str
    matrix: np.ndarray
    fit_rmse: float
    validation_rmse: float | None
    registered: np.ndarray
    overlap: np.ndarray
    changes: np.ndarray | None          # базовая маска от движка (ручная affine-регистрация)
    model: str
    auto_info: dict = field(default_factory=dict)
    gcp_inliers: list[bool] | None = None
    used_src: np.ndarray | None = None
    used_dst: np.ndarray | None = None


def _register(reference, moving, params: AnalysisParams, source_points, target_points, validation,
              saved_matrix, warnings: list[str], cancel: CancelToken) -> _Registration:
    from . import registration2 as r2
    model = params.transform_model
    if params.registration == 'saved':
        if params.engine != 'native':
            raise ValueError(tr('Сохранённое преобразование применяется только в Native'))
        m = _saved_matrix(saved_matrix)
        kind = 'affine' if m.shape == (2, 3) else 'homography'
        if kind == 'homography':
            warnings.extend(_homography_warnings(m, moving.shape, reference.shape))
        if kind != model:
            warnings.append(tr('Сохранённое преобразование имеет вид {kind}; параметр модели «{model}» не '
                               'применяется', kind=kind, model=model))
        registered, overlap = r2.warp(moving, m, reference.shape)
        fit = 0.0
        used_src = used_dst = None
        if source_points is not None and target_points is not None:
            used_src, used_dst = _pairs(source_points, target_points)
            if len(used_src):
                fit = r2.rmse(m, used_src, used_dst)
                warnings.append(tr('Сохранённое преобразование: RMSE вычислена по текущим опорным точкам (в '
                                   'оценке они не участвовали)'))
        if used_src is None or not len(used_src):
            used_src = used_dst = None
            warnings.append(tr('Сохранённое преобразование применено без опорных точек: RMSE подгонки не '
                               'определена (указано 0)'))
        return _Registration('native', m, float(fit), _validation_rmse(m, validation), registered, overlap,
                             None, kind, used_src=used_src, used_dst=used_dst)
    if params.registration == 'manual':
        if source_points is None or target_points is None:
            raise ValueError(tr('Для ручной регистрации нужны контрольные точки'))
        src, dst = _pairs(source_points, target_points)
        need = MIN_POINTS[model]
        if len(src) < need:
            raise ValueError(tr('Для модели {model} нужно не менее {need} пар опорных точек (задано {n})',
                                model=model, need=need, n=len(src)))
        inliers = np.ones(len(src), bool)
        if params.manual_robust:
            if len(src) <= need:
                warnings.append(tr('Робастная отбраковка невозможна: точек {n} — минимум для {model}',
                                   n=len(src), model=model))
            else:
                inliers = robust_gcp_inliers(src, dst, model, float(params.robust_threshold), params.seed)
                rejected = [i + 1 for i in np.flatnonzero(~inliers)]
                if rejected:
                    warnings.append(tr('Отклонены как выбросы опорные точки № {numbers} (нумерация с 1; невязка > '
                                       '{robust_threshold:g} px); в подгонке использовано {used} из {n}',
                                       numbers=", ".join(map(str, rejected)),
                                       robust_threshold=params.robust_threshold, used=int(inliers.sum()), n=len(src)))
        fsrc, fdst = src[inliers], dst[inliers]
        n = len(fsrc)
        col = r2.collinearity_ratio(fsrc)
        if col < 1e-9:
            raise ValueError(tr('Опорные точки вырождены или коллинеарны'))
        if col < r2.COLLINEAR_RATIO:
            warnings.append(tr('Опорные точки почти коллинеарны (σmin/σmax={col:.3f}): оценка неустойчива', col=col))
        if n == need:
            warnings.append(tr('Ровно {n} точки: модель {model} определена точно, RMSE подгонки = 0 не '
                               'информативна; добавьте точки', n=n, model=model))
        elif n < RECOMMENDED_POINTS[model]:
            warnings.append(tr('Мало опорных точек для {model} ({n}); рекомендуется не менее {recommended}',
                               model=model, n=n, recommended=RECOMMENDED_POINTS[model]))
        cancel.check()
        if model == 'affine':
            if params.engine == 'native':
                # базовая маска нужна только методу baseline; для остальных её расчёт лишь задерживал отмену (CT-17)
                out = NativeEngine().analyze(reference, moving, fsrc, fdst, validation=validation,
                                             threshold=params.threshold,
                                             compute_changes=params.method == 'baseline')
            else:
                out = QGISEngine().analyze(reference, moving, fsrc, fdst, validation=validation,
                                           threshold=params.threshold)
            return _Registration(out.engine, np.asarray(out.matrix, float), float(out.fit_rmse_px),
                                 out.validation_rmse_px, out.registered, out.overlap, out.changes, 'affine',
                                 gcp_inliers=inliers.tolist(), used_src=src, used_dst=dst)
        m = r2._fit_homography(fsrc, fdst)
        warnings.extend(_homography_warnings(m, moving.shape, reference.shape))
        registered, overlap = r2.warp(moving, m, reference.shape)
        return _Registration('native', m, float(r2.rmse(m, fsrc, fdst)), _validation_rmse(m, validation),
                             registered, overlap, None, 'homography', gcp_inliers=inliers.tolist(),
                             used_src=src, used_dst=dst)
    # автоматическая регистрация (ORB/SIFT)
    if params.engine != 'native':
        raise ValueError(tr('Автоматическая регистрация доступна только в Native'))
    from .automatic import automatic_affine
    auto = automatic_affine(reference, moving, method=params.registration.upper(),
                            max_features=params.max_features, ratio=params.ratio,
                            reprojection_threshold=params.reprojection_threshold,
                            validation=validation, seed=params.seed)
    cancel.check()
    if model == 'affine':
        registered, overlap = r2.warp(moving, auto.matrix, reference.shape)
        info = {'auto_inliers': int(auto.inliers.sum()), 'auto_matches': int(auto.matches)}
        return _Registration('native', np.asarray(auto.matrix, float), float(auto.inlier_rmse_px),
                             auto.validation_rmse_px, registered, overlap, None, 'affine', info)
    src, dst = auto.source_points, auto.target_points
    if len(src) < 4:
        raise ValueError(tr('Для homography нужно не менее 4 соответствий (найдено {n})', n=len(src)))
    cv2.setRNGSeed(int(params.seed))
    m, mask = cv2.findHomography(src, dst, cv2.RANSAC, float(params.reprojection_threshold),
                                 maxIters=5000, confidence=0.995)
    if m is None or mask is None or int(mask.sum()) < 4:
        raise ValueError(tr('RANSAC не смог оценить homography по автоматическим соответствиям'))
    inl = mask.reshape(-1).astype(bool)
    m = np.asarray(m, float) / m[2, 2]
    if abs(np.linalg.det(m)) < 1e-12:
        raise ValueError(tr('Homography вырождена'))
    n_in = int(inl.sum())
    if n_in < RECOMMENDED_POINTS['homography']:
        warnings.append(tr('Мало inliers для homography ({n_in} < {recommended}); оценка ненадёжна — проверьте '
                           'результат по независимым точкам или используйте affine',
                           n_in=n_in, recommended=RECOMMENDED_POINTS["homography"]))
    warnings.extend(_homography_warnings(m, moving.shape, reference.shape))
    registered, overlap = r2.warp(moving, m, reference.shape)
    info = {'auto_inliers': n_in, 'auto_matches': int(auto.matches)}
    return _Registration('native', m, float(r2.rmse(m, src[inl], dst[inl])), _validation_rmse(m, validation),
                         registered, overlap, None, 'homography', info)


def nodata_kwargs(params: AnalysisParams, reference_data, moving_data) -> dict:
    """Маски NoData растров (RasterData) для run_analysis — единое правило для GUI, CLI, пакета и manifest.

    Маска передаётся, только если ``params.use_nodata`` и у растра задано NoData."""
    kw = {}
    if getattr(params, 'use_nodata', False):
        for name, d in (('reference_valid', reference_data), ('moving_valid', moving_data)):
            if getattr(d, 'nodata', None) is not None and callable(getattr(d, 'valid_mask', None)):
                kw[name] = d.valid_mask()
    return kw


def project_saved_matrix(project) -> np.ndarray | None:
    """Сохранённая матрица 3×3 проекта (``extra['saved_transform']['matrix']``, формат GUI) или None."""
    st = (getattr(project, 'extra', None) or {}).get('saved_transform') or {}
    vals = st.get('matrix')
    if not vals or len(vals) != 9:
        return None
    return np.asarray(vals, float).reshape(3, 3)


def run_analysis(reference: np.ndarray, moving: np.ndarray, params: AnalysisParams,
                 source_points=None, target_points=None, validation=None,
                 reference_geo: GeoRef | None = None, cancel: CancelToken | None = None,
                 progress: ProgressFn = noop_progress,
                 memory_limit: int = DEFAULT_MEMORY_LIMIT, reference_valid=None, moving_valid=None,
                 saved_matrix=None, moving_geo: GeoRef | None = None) -> AnalysisResult:
    """Выполнить анализ. Вход не изменяется. Движок QGIS при недоступности даёт ошибку.

    ``reference_valid``/``moving_valid`` — булевы маски валидных данных (False = NoData) размера
    соответствующего растра; учитываются при ``params.use_nodata``. ``saved_matrix`` — матрица 3x3
    (moving -> reference) для ``registration='saved'``; для ``registration='georef'`` матрица строится по
    геопривязке ``reference_geo`` и ``moving_geo`` (карты с привязкой — «совмещение по координатам"). Если оценка памяти превышает ``memory_limit``,
    при ``params.tiled != 'off'`` сравнение выполняется блочно (``cartalyze.tiled``).
    """
    params.validate()
    cancel = cancel or CancelToken()
    _validate_images(reference, moving)
    need = estimate_memory_bytes(reference, moving, params.method)
    over = need > memory_limit
    if over and params.tiled == 'off':
        raise ValueError(tr('Для анализа нужно примерно {need:.2f} ГиБ памяти (лимит {limit:.2f} ГиБ); уменьшите '
                            'растры или включите блочный режим', need=need / 2**30, limit=memory_limit / 2**30))
    use_tiled = params.tiled == 'on' or (params.tiled == 'auto' and over)
    tiled_budget = 0
    if use_tiled:
        from .tiled import BYTES_PER_PIXEL_WORK, MIN_ROWS, TILED_METHODS
        if params.method not in TILED_METHODS:
            raise ValueError(tr('Блочный режим поддерживает только методы {methods}; метод «{method}» требует '
                                'монолитной обработки', methods=TILED_METHODS, method=params.method)
                             + (tr(' (нужно примерно {need:.2f} ГиБ памяти)', need=need / 2**30) if over else ''))
        if params.engine != 'native':
            raise ValueError(tr('Блочный режим доступен только в движке Native'))
        base = estimate_tiled_memory_bytes(reference, moving)
        min_strip = MIN_ROWS * reference.shape[1] * BYTES_PER_PIXEL_WORK
        if base + min_strip > memory_limit:
            raise ValueError(tr('Для анализа нужно примерно {need:.2f} ГиБ памяти; даже в блочном режиме — не '
                                'менее {minimum:.2f} ГиБ (лимит {limit:.2f} ГиБ); уменьшите растры',
                                need=need / 2**30, minimum=(base + min_strip) / 2**30, limit=memory_limit / 2**30))
        tiled_budget = int(min(TILED_MAX_BUDGET, max(min_strip, memory_limit - base)))
    warnings: list[str] = []
    if params.photometric != 'none':
        from .photometric import normalize_to_reference
        moving = normalize_to_reference(moving, reference, params.photometric)
        warnings.append(tr('Применена нормализация яркости/контраста; различия оформления (знаки, шрифты) она не '
                           'устраняет'))
    if use_tiled:
        warnings.append(tr('Блочный режим: сравнение выполнено полосами') +
                        (tr(' (оценка монолитного режима {need:.2f} ГиБ > лимита {limit:.2f} ГиБ)',
                            need=need / 2**30, limit=memory_limit / 2**30)
                         if over else ''))
    started = time.perf_counter()
    roi = None
    roi_pixels = 0
    tracemalloc.start()
    try:
        progress(0.05, tr('Регистрация'))
        cancel.check()
        if params.registration == 'georef':
            from .geo import alignment_matrix
            if reference_geo is None or moving_geo is None:
                raise ValueError(tr('Совмещение по координатам: у обеих карт должна быть геопривязка'))
            geo_m, _kind = alignment_matrix(moving_geo, reference_geo, (moving.shape[1], moving.shape[0]))
            reg = _register(reference, moving, replace(params, registration='saved',
                                                       transform_model='affine' if _kind == 'affine' else 'homography'),
                            source_points, target_points, validation, geo_m, [], cancel)
            warnings.append(tr('Совмещение по координатам (геопривязке карт): точность определяется точностью их '
                               'привязки'))
        else:
            reg = _register(reference, moving, params, source_points, target_points, validation, saved_matrix,
                            warnings, cancel)
        cancel.check()
        progress(0.5, tr('Область сравнения'))
        h, w = reference.shape[:2]
        geom_overlap = np.asarray(reg.overlap, bool)
        domain = geom_overlap.copy()
        nodata_excluded = 0
        nodata_used = False
        if reference_valid is not None or moving_valid is not None:
            if params.use_nodata:
                nodata_used = True
                if reference_valid is not None:
                    domain &= _valid_mask(reference_valid, reference.shape, tr('эталон'))
                if moving_valid is not None:
                    from .registration2 import warp
                    mv = _valid_mask(moving_valid, moving.shape, tr('совмещаемое')).astype(np.uint8)
                    warped, inside = warp(mv, reg.matrix, reference.shape, 'nearest')
                    domain &= (warped > 0) & inside
                nodata_excluded = int(geom_overlap.sum() - domain.sum())
            else:
                warnings.append(tr('Маски NoData переданы, но их учёт отключён (use_nodata=False)'))
        overlap = domain.copy()                 # перекрытие валидных данных
        if params.roi is not None:
            roi, (rs, cs) = _roi_slices(params.roi, reference.shape, warnings)
            roi_pixels = (rs.stop - rs.start) * (cs.stop - cs.start)
            roi_mask = np.zeros((h, w), bool)
            roi_mask[rs, cs] = True
            domain &= roi_mask
        cancel.check()
        progress(0.6, tr('Сравнение: {method}', method=params.method))
        cancel.check()
        diag: dict = {}
        difference = None
        if use_tiled:
            changes, difference, diag = _tiled_compare(reference, reg.registered, domain, params, tiled_budget,
                                                      cancel, progress)
        elif params.method == 'baseline':
            if reg.changes is not None:
                changes = np.asarray(reg.changes, bool) & domain
            else:
                from .comparison import difference_mask
                changes = difference_mask(reference, reg.registered, domain, params.threshold)
        elif params.method == 'refined':
            changes = refined_mask(reference, reg.registered, domain, params.threshold,
                                   params.radius, params.min_area)
        elif params.method == 'matched':
            changes = matched_mask(reference, reg.registered, domain, reg.matrix,
                                   moving.shape[:2], params.threshold)
        elif params.method == 'adaptive':
            changes, diag = adaptive_mask(reference, reg.registered, domain, reg.matrix,
                                          moving.shape[:2], params.threshold)
        else:
            from .change2 import robust_change
            rob = robust_change(reference, reg.registered, domain, params.threshold,
                                int(params.radius), int(params.min_area), check=cancel.check)
            changes, diag = rob.mask, rob.diagnostics
            difference = np.where(domain, rob.difference, 0).astype(np.uint8)
        changes = np.asarray(changes, bool) & domain
        if difference is None:
            difference = _abs_difference(reference, reg.registered, domain)
        cancel.check()
        progress(0.85, tr('Статистика'))
        overlap_px = int(overlap.sum())
        compared_px = int(domain.sum())
        if int(geom_overlap.sum()) == 0:
            warnings.append(tr('Области не перекрываются: сравнение невозможно'))
        elif overlap_px < 0.5 * overlap.size:
            warnings.append(tr('Перекрытие меньше 50% кадра эталона'))
        if nodata_excluded:
            warnings.append(tr('Исключено NoData: {nodata_excluded} пикселей перекрытия',
                               nodata_excluded=nodata_excluded))
        if roi is not None and compared_px == 0:
            warnings.append(tr('ОИ не пересекается с областью перекрытия: сравнение в ОИ невозможно'))
        if validation is None:
            warnings.append(tr('Независимые контрольные точки не заданы: RMSE подгонки не является оценкой '
                               'точности'))
        regions = find_regions(changes, reference_geo)
        if regions.truncated:
            warnings.append(tr('Областей различий {total}; в таблицу включены {n} крупнейших',
                               total=regions.total, n=len(regions)))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    changed = int(changes.sum())
    if compared_px and changed / compared_px > HIGH_DIFF_HINT_FRACTION and params.method != 'robust':
        warnings.append(tr('Различия занимают {share:.0%} области сравнения: вероятно, это условные знаки, шрифты '
                           'и оформление разных изданий, а не изменения местности. Для карт разных изданий '
                           'используйте метод robust с фотометрической нормализацией histogram и проверьте '
                           'результат на контрольной паре без изменений', share=changed / compared_px))
    stats = {
        'overlap_pixels': overlap_px, 'changed_pixels': changed,
        'compared_pixels': compared_px,
        'changed_fraction_of_overlap': (changed / compared_px) if compared_px else None,
        'fraction_basis': tr('ОИ ∩ перекрытие') if roi is not None else tr('перекрытие'),
        'nodata_excluded_pixels': nodata_excluded,
        'regions': regions.total, 'regions_listed': len(regions), 'regions_truncated': regions.truncated,
        'wall_seconds': time.perf_counter() - started,
        'python_peak_allocated_bytes': int(peak),
        'memory_note': tr('tracemalloc учитывает только выделения Python/NumPy, не полный RSS'),
        'diagnostics': diag, 'method_note': tr(METHOD_NOTES[params.method]),
        'transform_model': reg.model, 'used_tiled': bool(use_tiled),
    }
    if roi is not None:
        stats['roi'] = roi
        stats['roi_pixels'] = int(roi_pixels)
    area = pixel_area_m2(reference_geo, changed)
    if area is not None:
        stats['changed_area_m2'] = area
        stats['compared_area_m2'] = pixel_area_m2(reference_geo, compared_px)
    elif reference_geo is None:
        warnings.append(tr('Эталон не геореферирован: площади и расстояния не вычисляются'))
    progress(1.0, tr('Готово'))
    digest = hashlib.sha256(changes.tobytes()).hexdigest()
    manual_like = params.registration in ('manual', 'saved', 'georef')
    meta = {'cartalyze_version': __version__, 'params': params.to_dict(), 'engine': reg.engine,
            'matrix': np.asarray(reg.matrix).tolist(), 'changes_sha256': digest,
            'transform_model': reg.model, 'used_tiled': bool(use_tiled),
            'source_points': reg.used_src.tolist() if manual_like and reg.used_src is not None else None,
            'target_points': reg.used_dst.tolist() if manual_like and reg.used_dst is not None else None,
            'gcp_inliers': reg.gcp_inliers,
            'rejected_gcp_indices': ([i for i, ok in enumerate(reg.gcp_inliers) if not ok]
                                     if reg.gcp_inliers is not None else None),
            'auto_inliers': reg.auto_info.get('auto_inliers'),
            'auto_matches': reg.auto_info.get('auto_matches'),
            'nodata_used': nodata_used, 'roi': roi,
            'fit_rmse_defined': not (params.registration in ('saved', 'georef') and reg.used_src is None),
            'disclaimer': tr('Различия пикселей не равны подтверждённым изменениям территории.')}
    return AnalysisResult(params, np.asarray(reg.matrix, float), reg.registered, overlap,
                          changes, float(reg.fit_rmse), reg.validation_rmse,
                          stats, meta, reference_geo, warnings, regions,
                          difference=difference, gcp_inliers=reg.gcp_inliers, used_tiled=bool(use_tiled),
                          transform_model=reg.model, roi=roi)


def _tiled_compare(reference, registered, domain, params: AnalysisParams, budget: int,
                   cancel: CancelToken, progress: ProgressFn):
    """Сравнение полосами через cartalyze.tiled; маска загружается в память, временные файлы удаляются."""
    from .tiled import tiled_difference

    def sub(fraction, msg):
        progress(0.6 + 0.25 * float(fraction), tr('Блочное сравнение: {msg}', msg=msg))
    with tempfile.TemporaryDirectory(prefix='cartalyze_run_', ignore_cleanup_errors=True) as d:
        tiled = tiled_difference(reference, registered, domain, params.method, params.threshold, budget_bytes=budget,
                              radius=int(params.radius), min_area=int(params.min_area),
                              out_path=Path(d) / 'mask.npy', temp_dir=d, cancel=cancel, progress=sub,
                              with_difference=True)
        changes = np.array(tiled.mask, dtype=bool)
        difference = tiled.difference
        diag = {'method': params.method, 'tiled': {'strip_rows': tiled.strip_rows, 'strips': tiled.strips,
                                                    'halo': tiled.halo, 'budget_bytes': int(budget),
                                                    'seconds': tiled.seconds}}
        if params.method == 'robust':
            diag.update(effective_threshold=float(tiled.threshold), otsu_threshold=float(tiled.otsu))
        del tiled
        gc.collect()                        # закрыть memmap до удаления каталога (Windows)
    return changes, difference, diag


def map_points(points, matrix) -> np.ndarray:
    """Применить affine 2x3 или homography 3x3 к точкам Nx2."""
    from .registration2 import apply
    return apply(matrix, points)
