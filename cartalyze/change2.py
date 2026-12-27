"""Устойчивое сравнение карт (метод ``robust``, Cartalyze 2.0).

Конвейер (монолитный эталон; блочная версия — ``cartalyze.tiled``):

1. Общая сетка: ``registered`` уже перенесён на сетку эталона; ``valid`` исключает NoData и неперекрытие.
2. Признаки, инвариантные к перестановке каналов: средняя яркость I = (R+G+B)/3 и насыщенность
   C = max(R,G,B) − min(R,G,B). Обе величины не меняются при перестановке каналов.
3. Шумоподавление: медианный фильтр 5×5 (подавляет импульсный и гауссов шум, частично — штриховку).
4. Нормализация: робастная линейная модель a ≈ k·b + c для каждого признака, оценённая IRLS с весами
   Тьюки по совместной гистограмме 256×256 (валидная область). Неизменённое большинство пикселей
   определяет модель, изменённое меньшинство получает нулевой вес — в отличие от CDF-сопоставления,
   которое «растягивает» шкалу при наличии реальных изменений. Устраняет линейные изменения
   яркости/контраста; нелинейную гамму — только приближённо.
5. Разность: симметричный локальный минимум |a − b| в окне (2r+1)² — допуск остаточной ошибки
   регистрации/интерполяции порядка r пикселей. d = max(d_I, d_C).
6. Адаптивный порог: Otsu по гистограмме d в валидной области, ограниченный снизу порогом
   пользователя (floor) и сверху 3·floor; при отсутствии изменений Otsu не опускается ниже floor.
7. Морфология: открытие 3×3, затем удаление связных областей меньше ``min_area``.
8. Векторизация: внешние контуры -> shapely-полигоны в пикселях эталона.

Неопределённость — доля пикселей маски, у которых d лежит в пределах ±20 % от порога.
Ограничения: пиксельное различие не равно территориальному изменению; изменения, не меняющие ни
яркость, ни насыщенность (например, смена оттенка при равной яркости и насыщенности), не обнаруживаются;
смена условных знаков с изменением яркости остаётся различием.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .i18n import tr

MEDIAN_K = 5
UNCERTAINTY_BAND = 0.2
OPEN_K = 3


@dataclass
class RobustResult:
    mask: np.ndarray            # итоговая маска (bool)
    raw_mask: np.ndarray        # до морфологии и min_area (bool)
    difference: np.ndarray      # d (uint8)
    threshold: float
    otsu: float
    uncertainty: float | None
    params: dict
    polygons: list = field(default_factory=list)

    @property
    def diagnostics(self) -> dict:
        return {'method': 'robust', 'effective_threshold': float(self.threshold), 'otsu_threshold': float(self.otsu),
                'uncertainty_fraction': self.uncertainty, 'raw_pixels': int(self.raw_mask.sum()),
                'final_pixels': int(self.mask.sum()), 'polygons': len(self.polygons), 'params': dict(self.params)}


def features(rgb: np.ndarray) -> np.ndarray:
    """HxWx3 uint8 -> HxWx2 uint8: (средняя яркость, насыщенность max−min); инвариантно к перестановке каналов."""
    a = np.asarray(rgb)
    if a.ndim == 2:
        a = a[..., None]
    a16 = a.astype(np.uint16)
    mean = (a16.sum(axis=2) // a.shape[2]).astype(np.uint8)   # целочисленно: бит-в-бит воспроизводимо
    chroma = (a.max(axis=2) - a.min(axis=2)).astype(np.uint8)
    return np.dstack([mean, chroma])


def denoise(feat: np.ndarray) -> np.ndarray:
    return np.dstack([cv2.medianBlur(np.ascontiguousarray(feat[..., c]), MEDIAN_K) for c in range(feat.shape[2])])


BAND_ROWS = 256          # высота полосы для поэтапной обработки с проверкой отмены (результат бит-в-бит)


def _noop() -> None:
    return None


def features_banded(rgb: np.ndarray, check=_noop, band: int = BAND_ROWS) -> np.ndarray:
    """То же, что ``denoise(features(rgb))``, но полосами по строкам с вызовом ``check`` между полосами.

    Медианный фильтр считается с перекрытием MEDIAN_K//2 строк, поэтому результат бит-в-бит равен монолитному.
    """
    a = np.asarray(rgb)
    h = a.shape[0]
    halo = MEDIAN_K // 2
    feat = np.empty(a.shape[:2] + (2,), np.uint8)
    for s in range(0, h, band):
        feat[s:s + band] = features(a[s:s + band])
        check()
    out = np.empty_like(feat)
    for s in range(0, h, band):
        e = min(h, s + band)
        s0, e0 = max(0, s - halo), min(h, e + halo)
        blk = denoise(feat[s0:e0])
        out[s:e] = blk[s - s0:s - s0 + (e - s)]
        check()
    return out


def local_min_diff_banded(a: np.ndarray, b: np.ndarray, radius: int, check=_noop, band: int = BAND_ROWS) -> np.ndarray:
    """То же, что ``local_min_diff``, полосами по строкам с проверкой отмены; результат бит-в-бит."""
    h, w = a.shape
    if radius == 0:
        return local_min_diff(a, b, 0)
    out = np.empty((h, w), np.uint8)

    def one_way(x, y, s, e):
        xs = x[s:e].astype(np.int16)
        s0, e0 = max(0, s - radius), min(h, e + radius)
        ys = y[s0:e0].astype(np.int16)
        p = np.pad(ys, ((radius - (s - s0), radius - (e0 - e)), (radius, radius)), mode='edge')
        hb = e - s
        best = np.full((hb, w), 255, np.int16)
        for dy in range(2 * radius + 1):
            for dx in range(2 * radius + 1):
                np.minimum(best, np.abs(xs - p[dy:dy + hb, dx:dx + w]), out=best)
        return best
    for s in range(0, h, band):
        e = min(h, s + band)
        out[s:e] = np.maximum(one_way(a, b, s, e), one_way(b, a, s, e)).astype(np.uint8)
        check()
    return out


def histogram(values: np.ndarray, valid: np.ndarray) -> np.ndarray:
    return np.bincount(values[valid].ravel(), minlength=256).astype(np.float64)


def joint_histogram(fa: np.ndarray, fb: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Совместная гистограмма 256×256: [значение b, значение a] по валидным пикселям."""
    idx = fb[valid].astype(np.int64) * 256 + fa[valid].astype(np.int64)
    return np.bincount(idx.ravel(), minlength=65536).reshape(256, 256).astype(np.float64)


ROBUST_C = 12.0          # масштаб Тьюки (уровни яркости), фиксирован
IRLS_ITERS = 12


def robust_linear_lut(joint: np.ndarray) -> tuple[np.ndarray, dict]:
    """IRLS (Tukey biweight) для a ≈ k·b + c по совместной гистограмме; LUT b -> a."""
    total = joint.sum()
    ident = np.arange(256, dtype=np.uint8)
    if total == 0:
        return ident, {'k': 1.0, 'c': 0.0, 'fitted': False}
    bb, aa = np.nonzero(joint)
    cnt = joint[bb, aa]
    x, y = bb.astype(np.float64), aa.astype(np.float64)
    w = cnt.copy()
    k, c = 1.0, 0.0
    for _ in range(IRLS_ITERS):
        sw = w.sum()
        if sw <= 0:
            break
        mx, my = (w * x).sum() / sw, (w * y).sum() / sw
        vx = (w * (x - mx) ** 2).sum()
        k = ((w * (x - mx) * (y - my)).sum() / vx) if vx > 1e-9 else 1.0
        k = float(np.clip(k, 0.25, 4.0))
        c = float(my - k * mx)
        r = y - (k * x + c)
        u = np.clip(np.abs(r) / ROBUST_C, 0, 1)
        w = cnt * (1 - u ** 2) ** 2
    lut = np.clip(np.round(k * np.arange(256) + c), 0, 255).astype(np.uint8)
    return lut, {'k': k, 'c': c, 'fitted': True}


def local_min_diff(a: np.ndarray, b: np.ndarray, radius: int) -> np.ndarray:
    """Симметричный локальный минимум |a−b| по сдвигам в окне радиуса r (края — повтор граничных пикселей)."""
    h, w = a.shape

    def one_way(x, y):
        x = x.astype(np.int16)
        p = np.pad(y.astype(np.int16), radius, mode='edge')
        best = np.full((h, w), 255, np.int16)
        for dy in range(2 * radius + 1):
            for dx in range(2 * radius + 1):
                np.minimum(best, np.abs(x - p[dy:dy + h, dx:dx + w]), out=best)
        return best
    if radius == 0:
        return np.abs(a.astype(np.int16) - b.astype(np.int16)).astype(np.uint8)
    return np.maximum(one_way(a, b), one_way(b, a)).astype(np.uint8)


def otsu_from_hist(hist: np.ndarray) -> float:
    """Порог Otsu по гистограмме 0..255 (максимум межклассовой дисперсии)."""
    total = hist.sum()
    if total == 0:
        return 0.0
    bins = np.arange(256, dtype=np.float64)
    w0 = np.cumsum(hist)
    w1 = total - w0
    m0 = np.cumsum(hist * bins)
    mt = m0[-1]
    with np.errstate(divide='ignore', invalid='ignore'):
        between = (mt * w0 / total - m0) ** 2 / (w0 * w1)
    between[~np.isfinite(between)] = -1
    return float(np.argmax(between))


def effective_threshold(otsu: float, floor: float) -> float:
    return float(min(max(otsu, floor), 3.0 * floor)) if floor > 0 else float(otsu)


def remove_small(mask: np.ndarray, min_area: int) -> np.ndarray:
    if min_area <= 1:
        return mask.astype(bool)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    keep = stats[:, cv2.CC_STAT_AREA] >= min_area
    keep[0] = False
    return keep[labels]


def open3(mask: np.ndarray) -> np.ndarray:
    k = np.ones((OPEN_K, OPEN_K), np.uint8)
    return cv2.dilate(cv2.erode(mask.astype(np.uint8), k), k).astype(bool)


def vectorize(mask: np.ndarray, min_area: int = 1, limit: int = 5000) -> list:
    """Внешние контуры маски -> shapely Polygon (пиксели эталона, ось y вниз)."""
    from shapely.geometry import Polygon
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    polys = []
    for c in contours:
        if len(c) < 3:
            continue
        p = Polygon(c.reshape(-1, 2).astype(float))
        if not p.is_valid:
            p = p.buffer(0)
        if p.area >= max(0, min_area - 1):
            polys.append(p)
        if len(polys) >= limit:
            break
    return polys


def validate(reference, registered, valid, threshold, radius, min_area) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    a, b = np.asarray(reference), np.asarray(registered)
    v = np.asarray(valid, dtype=bool)
    if a.dtype != np.uint8 or b.dtype != np.uint8 or a.shape != b.shape or not a.size or a.ndim not in (2, 3):
        raise ValueError(tr('Ожидаются непустые uint8-изображения одинакового размера'))
    if v.shape != a.shape[:2]:
        raise ValueError(tr('Маска валидности не совпадает по размеру с изображениями'))
    if not np.isfinite(threshold) or not 0 <= threshold <= 255:
        raise ValueError(tr('Порог должен быть от 0 до 255'))
    if not isinstance(radius, (int, np.integer)) or not 0 <= radius <= 5:
        raise ValueError(tr('Радиус должен быть целым 0..5'))
    if not isinstance(min_area, (int, np.integer)) or min_area < 1:
        raise ValueError(tr('min_area должно быть целым ≥ 1'))
    return a, b, v


def robust_change(reference, registered, valid, threshold: float = 20.0, radius: int = 1, min_area: int = 9,
                  with_polygons: bool = True, check=None) -> RobustResult:
    """Монолитная реализация метода robust (эталон для блочной версии).

    ``check`` — необязательная функция без аргументов (например, ``CancelToken.check``): вызывается между
    этапами и прерывает расчёт исключением, чтобы отмена срабатывала внутри метода, а не только после него.
    """
    check = check or (lambda: None)
    a, b, v = validate(reference, registered, valid, threshold, radius, min_area)
    fa = features_banded(a, check)
    fb = features_banded(b, check)
    diffs, models = [], []
    for c in range(2):
        lut, model = robust_linear_lut(joint_histogram(fa[..., c], fb[..., c], v))
        models.append(model)
        check()
        diffs.append(local_min_diff_banded(fa[..., c], lut[fb[..., c]], radius, check))
    d = np.maximum(diffs[0], diffs[1])
    otsu = otsu_from_hist(histogram(d, v))
    t = effective_threshold(otsu, float(threshold))
    raw = (d > t) & v
    mask = remove_small(open3(raw) & v, int(min_area))
    check()
    unc = None
    if mask.any():
        near = np.abs(d[mask].astype(np.float64) - t) <= UNCERTAINTY_BAND * max(t, 1.0)
        unc = float(near.mean())
    polys = vectorize(mask, int(min_area)) if with_polygons else []
    params = {'threshold_floor': float(threshold), 'radius': int(radius), 'min_area': int(min_area),
              'median_kernel': MEDIAN_K, 'open_kernel': OPEN_K, 'features': ['mean_rgb', 'chroma_max_min'],
              'normalization': 'robust_linear_irls_tukey', 'normalization_models': models}
    return RobustResult(mask, raw, d, t, otsu, unc, params, polys)
