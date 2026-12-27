"""Привязка скана карты по опорным точкам: модели, невязки, проверка «без одной точки», запись GeoTIFF.

Опорная точка — пиксель скана (col, row) и координаты на местности (x, y) в выбранной CRS (например,
перекрестие сетки, угол рамки листа с подписанными координатами или точка, снятая с привязанной карты).

Модели преобразования «пиксель → местность»:
  * ``affine`` — аффинное (МНК, ≥ 3 точек); результат пишется как GeoTIFF без пересчёта пикселей;
  * ``projective`` — проективное (≥ 4 точек): учитывает перспективу съёмки листа;
  * ``poly2`` — полином 2-й степени (≥ 6 точек): плавная деформация бумаги;
  * ``auto`` — выбор по ошибке «без одной точки» (см. :func:`choose_model`).
Для неаффинных моделей скан пересчитывается на регулярную сетку в CRS точек (новый GeoTIFF).

Для каждой точки сообщается невязка; если точек больше минимума модели — ошибка «без одной точки»
(leave-one-out): привязка строится без точки и измеряется её отклонение. Для точки на краю набора (например,
угла рамки при четырёх угловых точках) это экстраполяция, и оценка получается завышенной; надёжнее добавить
точки внутри листа — узлы сетки градусов (:func:`graticule_nodes`, :func:`snap_node`).

Исходный файл не изменяется.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .geo import GeoError, GeoRef, georef_from_gcps, parse_crs
from .i18n import N_, tr

MODELS = ('affine', 'projective', 'poly2')
MODEL_NAMES = {'affine': N_('аффинное'), 'projective': N_('проективное'), 'poly2': N_('полином 2-й степени'),
               'auto': N_('авто')}
MIN_POINTS = {'affine': 3, 'projective': 4, 'poly2': 6}
# Сколько точек нужно, чтобы модель участвовала в автоматическом выборе: не меньше трёх избыточных точек
# сверх минимума модели (иначе проверка «без одной точки» почти целиком экстраполяция).
AUTO_POINTS = {'affine': 4, 'projective': 7, 'poly2': 10}
AUTO_GAIN = 0.10                    # более сложная модель выбирается, если её LOO меньше хотя бы на 10 %


def _poly_terms(p: np.ndarray, degree: int) -> np.ndarray:
    x, y = p[:, 0], p[:, 1]
    return np.column_stack([x ** (i - j) * y ** j for i in range(degree + 1) for j in range(i + 1)])


def _dlt(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    rows = []
    for (x, y), (u, v) in zip(src, dst):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y, -u])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y, -v])
    _, sv, vt = np.linalg.svd(np.asarray(rows, float))
    if len(sv) < 8 or sv[7] < 1e-9 * sv[0]:
        raise GeoError(tr('Опорные точки вырождены (три на одной прямой): проективная модель не определена'))
    return vt[-1].reshape(3, 3)


@dataclass
class PointTransform:
    """Преобразование «точка (col, row) → координаты CRS» с нормировкой для устойчивости.

    ``offset`` — сдвиг входа: 0,5 для центров пикселей (угловая система пикселей, как в GeoRef), 0 — без сдвига.
    """
    model: str
    p_center: np.ndarray
    p_scale: float
    q_center: np.ndarray
    q_scale: float
    coef: np.ndarray
    offset: float = 0.5

    @classmethod
    def fit(cls, pixel_pts, world_pts, model: str, offset: float = 0.5) -> PointTransform:
        if model not in MODELS:
            raise GeoError(tr('Неизвестная модель привязки: {model}', model=model))
        p = np.asarray(pixel_pts, float) + offset
        q = np.asarray(world_pts, float)
        if p.shape != q.shape or p.ndim != 2 or p.shape[1] != 2:
            raise GeoError(tr('Число пиксельных и мировых точек должно совпадать'))
        if len(p) < MIN_POINTS[model]:
            raise GeoError(tr('Для модели «{model}» нужно не менее {need} точек (задано {n})',
                              model=tr(MODEL_NAMES[model]), need=MIN_POINTS[model], n=len(p)))
        pc, qc = p.mean(0), q.mean(0)
        ps = float(np.abs(p - pc).max()) or 1.0
        qs = float(np.abs(q - qc).max()) or 1.0
        pn, qn = (p - pc) / ps, (q - qc) / qs
        if model == 'projective':
            coef = _dlt(pn, qn)
        else:
            a = _poly_terms(pn, 1 if model == 'affine' else 2)
            if np.linalg.matrix_rank(a, tol=1e-9) < a.shape[1]:
                raise GeoError(tr('Опорные точки вырождены (коллинеарны или слишком близки): модель не определена'))
            coef, *_ = np.linalg.lstsq(a, qn, rcond=None)
        return cls(model, pc, ps, qc, qs, coef, offset)

    def pixel_to_xy(self, points) -> np.ndarray:
        """Точки (col, row) → координаты CRS."""
        pn = (np.atleast_2d(np.asarray(points, float)) + self.offset - self.p_center) / self.p_scale
        if self.model == 'projective':
            u = np.column_stack([pn, np.ones(len(pn))]) @ self.coef.T
            qn = u[:, :2] / u[:, 2:]
        else:
            qn = _poly_terms(pn, 1 if self.model == 'affine' else 2) @ self.coef
        return qn * self.q_scale + self.q_center

    def affine_approx(self, width: int, height: int, crs) -> GeoRef:
        """Аффинное приближение по сетке точек листа (для размера пикселя)."""
        g = np.stack(np.meshgrid(np.linspace(0, width - 1, 9), np.linspace(0, height - 1, 9)), -1).reshape(-1, 2)
        geo, _ = georef_from_gcps(g, self.pixel_to_xy(g), crs)
        return geo


def _norm(d: np.ndarray, lat=None) -> np.ndarray:
    """Длина отклонений; для градусов (lat задана) — в метрах по местному масштабу (сфера R = 6 371 км)."""
    d = np.atleast_2d(d)
    if lat is None:
        return np.hypot(d[:, 0], d[:, 1])
    k = np.pi / 180 * 6371008.8
    return np.hypot(d[:, 0] * k * np.cos(np.radians(lat)), d[:, 1] * k)


def _loo(p: np.ndarray, q: np.ndarray, model: str, lat=None) -> list[float]:
    out = []
    for i in range(len(p)):
        keep = np.arange(len(p)) != i
        try:
            t = PointTransform.fit(p[keep], q[keep], model)
        except GeoError:
            out.append(float('nan'))
            continue
        out.append(float(_norm(t.pixel_to_xy(p[i:i + 1])[0] - q[i], None if lat is None else lat[i])[0]))
    return out


def _rms(v) -> float | None:
    v = [x for x in v if np.isfinite(x)]
    return float(np.sqrt(np.mean(np.square(v)))) if v else None


def choose_model(pixel_pts, world_pts, lat=None) -> tuple[str, dict]:
    """Выбор модели по ошибке «без одной точки» среди моделей, для которых точек достаточно (AUTO_POINTS).

    Начиная с аффинной, более сложная модель принимается, только если её LOO RMSE меньше текущей хотя бы на
    AUTO_GAIN. Возвращает (модель, {модель: LOO RMSE}). LOO выбранной модели после выбора немного
    оптимистичен; честная оценка всей процедуры — вложенная проверка (см. отчёт об испытаниях).
    """
    p, q = np.asarray(pixel_pts, float), np.asarray(world_pts, float)
    scores: dict[str, float | None] = {}
    best = 'affine'
    for m in MODELS:
        if len(p) < AUTO_POINTS[m]:
            continue
        scores[m] = _rms(_loo(p, q, m, lat))
        if m != 'affine' and scores[m] is not None and scores.get(best) is not None and \
                scores[m] < (1 - AUTO_GAIN) * scores[best]:
            best = m
    return best, scores


def solve(pixel_pts, world_pts, crs, model: str = 'affine') -> dict:
    """Привязка и диагностика: модель, RMSE подгонки, невязки по точкам, ошибки «без одной точки»."""
    p = np.asarray(pixel_pts, float)
    q = np.asarray(world_pts, float)
    geographic = crs is not None and parse_crs(crs).is_geographic
    if len(p) < 3:
        raise GeoError(tr('Для привязки нужно не менее 3 опорных точек (задано {n})', n=len(p)))
    scores = None
    if model == 'auto':
        model, scores = choose_model(p, q, q[:, 1] if geographic else None)
    geo, _ = georef_from_gcps(p, q, crs)           # аффинная привязка (для неаффинных — размер пикселя)
    t = PointTransform.fit(p, q, model)
    res = t.pixel_to_xy(p) - q
    out = {'georef': geo, 'transform': t, 'model': model, 'model_scores': scores,
           'rmse': float(np.sqrt(np.mean(np.sum(res ** 2, axis=1)))),
           'residuals': [[float(dx), float(dy), float(np.hypot(dx, dy))] for dx, dy in res],
           'loo': None, 'loo_rmse': None, 'pixel_size': geo.pixel_size, 'points': int(len(p)),
           'metres': None}
    if len(p) > MIN_POINTS[model]:
        loo = _loo(p, q, model)
        out['loo'] = loo
        out['loo_rmse'] = _rms(loo)
    if geographic:                      # градусы: те же оценки в метрах на местности (для понятной точности)
        rm = _norm(res, q[:, 1])
        loo_m = _loo(p, q, model, q[:, 1]) if out['loo'] is not None else None
        out['metres'] = {'rmse': _rms(rm), 'residuals': [float(v) for v in rm], 'loo': loo_m,
                         'loo_rmse': _rms(loo_m) if loo_m else None}
    sx, sy = geo.pixel_size
    if not (0.1 < sx / sy < 10):
        out.setdefault('warnings', []).append(tr('Размер пикселя по осям различается более чем в 10 раз: '
                                                 'проверьте точки'))
    if out['loo'] is not None and len(p) < AUTO_POINTS[model] + (2 if model == 'affine' else 0):
        out.setdefault('warnings', []).append(
            tr('Точек мало: каждая точка оценивается экстраполяцией по остальным, поэтому ошибка «без точки» '
               'завышена. Добавьте точки внутри листа, например узлы сетки градусов.'))
    return out


def worst_point(sol: dict) -> int | None:
    """Номер точки с наибольшей ошибкой «без одной точки» (или невязкой, если LOO нет)."""
    vals = sol['loo'] if sol.get('loo') else [r[2] for r in sol['residuals']]
    if not vals or not np.isfinite(vals).any():
        return None
    return int(np.nanargmax(vals))


def write_geotiff(src_path: str | Path, out_path: str | Path, georef: GeoRef) -> Path:
    """Новый GeoTIFF: пиксели исходного скана и аффинная привязка; проверяется чтением (CRS и преобразование)."""
    from .io_raster import load_raster, save_geotiff
    src, out = Path(src_path), Path(out_path)
    if src.resolve() == out.resolve():
        raise ValueError(tr('Результат нельзя записать поверх исходного файла'))
    r = load_raster(src)
    save_geotiff(out, np.asarray(r.array), georef)
    _check_written(out, georef)
    return out


def _check_written(out: Path, georef: GeoRef) -> None:
    from .io_raster import load_raster
    back = load_raster(out)
    if back.geo is None or not np.allclose(back.geo.transform, georef.transform, rtol=0, atol=1e-6) or \
            (georef.crs and str(back.geo.crs) != str(georef.crs)):
        raise OSError(tr('Проверка чтения GeoTIFF: привязка не совпала'))


def _inverse(t: PointTransform, width: int, height: int):
    """Обратное преобразование «мир → центр пикселя»: точное для проективной модели, иначе полином 3-й степени
    по плотной сетке. Возвращает (функцию, максимальную ошибку на сетке в пикселях)."""
    g = np.stack(np.meshgrid(np.linspace(-0.5, width - 0.5, 41), np.linspace(-0.5, height - 0.5, 41)),
                 -1).reshape(-1, 2)
    w = t.pixel_to_xy(g)
    if t.model == 'projective':
        hinv = np.linalg.inv(t.coef)

        def inv(world: np.ndarray) -> np.ndarray:
            qn = (world - t.q_center) / t.q_scale
            u = np.column_stack([qn, np.ones(len(qn))]) @ hinv.T
            return u[:, :2] / u[:, 2:] * t.p_scale + t.p_center - t.offset
    else:
        wc = w.mean(0)
        ws = float(np.abs(w - wc).max()) or 1.0
        coef, *_ = np.linalg.lstsq(_poly_terms((w - wc) / ws, 3), g, rcond=None)

        def inv(world: np.ndarray) -> np.ndarray:
            return _poly_terms((world - wc) / ws, 3) @ coef
    return inv, float(np.abs(inv(w) - g).max())


def warp_geotiff(src_path: str | Path, out_path: str | Path, sol: dict, chunk: int = 512) -> Path:
    """Пересчитать скан на регулярную сетку CRS по неаффинной модели и записать GeoTIFF (вне скана — 0)."""
    import cv2

    from .io_raster import load_raster, save_geotiff
    src, out = Path(src_path), Path(out_path)
    if src.resolve() == out.resolve():
        raise ValueError(tr('Результат нельзя записать поверх исходного файла'))
    t: PointTransform = sol['transform']
    crs = sol['georef'].crs
    arr = np.ascontiguousarray(np.asarray(load_raster(src).array))
    h, w = arr.shape[:2]
    px = float(np.sqrt(np.prod(t.affine_approx(w, h, crs).pixel_size)))
    k = np.linspace(0, 1, 50)
    edge = np.concatenate([np.column_stack([k * w, 0 * k]), np.column_stack([k * w, 0 * k + h]),
                           np.column_stack([0 * k, k * h]), np.column_stack([0 * k + w, k * h])]) - 0.5
    we = t.pixel_to_xy(edge)
    west, north = float(we[:, 0].min()), float(we[:, 1].max())
    ow = int(np.ceil((we[:, 0].max() - west) / px))
    oh = int(np.ceil((north - we[:, 1].min()) / px))
    if ow * oh > 4 * w * h + 1_000_000:
        raise GeoError(tr('Пересчёт даёт растр намного больше исходного: проверьте точки и модель'))
    inv, inv_err = _inverse(t, w, h)
    if inv_err > 0.25:
        raise GeoError(tr('Обратное преобразование неточно ({inv_err:.2f} пикс): модель слишком искривлена',
                          inv_err=inv_err))
    geo = GeoRef((px, 0.0, west, 0.0, -px, north), crs)
    # Обратное отображение считается на грубой сетке (шаг STEP пикселей) и интерполируется билинейно: модели
    # гладкие, ошибка интерполяции проверяется по контрольным точкам и не превышает 0,05 пикс.
    step = 8
    gc = np.arange(0, ow + step, step, dtype=float)
    gr = np.arange(0, oh + step, step, dtype=float)
    gcc, grr = np.meshgrid(gc + 0.5, gr + 0.5)
    coarse = inv(np.column_stack([west + gcc.ravel() * px, north - grr.ravel() * px])).reshape(len(gr), len(gc), 2)
    cmx = np.ascontiguousarray(coarse[..., 0], np.float32)
    cmy = np.ascontiguousarray(coarse[..., 1], np.float32)
    rng = np.random.default_rng(0)
    chk = np.column_stack([rng.uniform(0, ow - 1, 200), rng.uniform(0, oh - 1, 200)])
    exact = inv(np.column_stack([west + (chk[:, 0] + 0.5) * px, north - (chk[:, 1] + 0.5) * px]))
    approx = np.column_stack([cv2.remap(m, (chk[:, 0] / step).astype(np.float32)[None, :],
                                        (chk[:, 1] / step).astype(np.float32)[None, :], cv2.INTER_LINEAR)[0]
                              for m in (cmx, cmy)])
    if np.abs(approx - exact).max() > 0.05:
        raise GeoError(tr('Интерполяция обратного преобразования неточна: модель слишком искривлена'))
    res = np.zeros((oh, ow) + arr.shape[2:], arr.dtype)
    fc = (np.arange(ow, dtype=np.float32) / step)
    for y0 in range(0, oh, chunk):
        fr = np.arange(y0, min(oh, y0 + chunk), dtype=np.float32) / step
        qx, qy = np.meshgrid(fc, fr)
        mx = cv2.remap(cmx, qx, qy, cv2.INTER_LINEAR)
        my = cv2.remap(cmy, qx, qy, cv2.INTER_LINEAR)
        res[y0:y0 + len(fr)] = cv2.remap(arr, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                                         borderValue=0)
    save_geotiff(out, res, geo, nodata=0)
    _check_written(out, geo)
    return out


def write_result(src_path: str | Path, out_path: str | Path, sol: dict) -> Path:
    """GeoTIFF по решению :func:`solve`: аффинная модель — без пересчёта, остальные — пересчёт пикселей."""
    if sol.get('model', 'affine') == 'affine':
        return write_geotiff(src_path, out_path, sol['georef'])
    return warp_geotiff(src_path, out_path, sol)


# ------------------------------------------------------------------------------------- узлы сетки градусов
def _lonlat_model(pixel_pts, lonlat_pts) -> PointTransform:
    p = np.asarray(pixel_pts, float)
    return PointTransform.fit(np.asarray(lonlat_pts, float), p, 'projective' if len(p) >= 4 else 'affine', offset=0)


def graticule_nodes(pixel_pts, lonlat_pts, step_deg: float) -> list[dict]:
    """Узлы сетки градусов внутри охвата точек с шагом ``step_deg`` и их прогноз на скане.

    Точки — углы рамки (или другие точки) с координатами долгота/широта. Прогноз — проективная модель при
    ≥ 4 точках, иначе аффинная. Узлы, совпадающие с заданными точками, пропускаются. ``kind``: 'in' — внутренний
    узел, 'N'/'S'/'W'/'E' — узел на стороне охвата (засечка рамки), 'corner' — угол охвата.
    """
    ll = np.asarray(lonlat_pts, float)
    if step_deg <= 0:
        raise GeoError(tr('Шаг сетки должен быть положительным'))
    t = _lonlat_model(pixel_pts, ll)
    lon0, lon1 = ll[:, 0].min(), ll[:, 0].max()
    lat0, lat1 = ll[:, 1].min(), ll[:, 1].max()
    eps = 1e-6
    lons = np.arange(np.ceil(lon0 / step_deg - eps), np.floor(lon1 / step_deg + eps) + 1) * step_deg
    lats = np.arange(np.ceil(lat0 / step_deg - eps), np.floor(lat1 / step_deg + eps) + 1) * step_deg
    if len(lons) * len(lats) > 400:
        raise GeoError(tr('Слишком много узлов: увеличьте шаг сетки'))
    tol = step_deg * 1e-3
    out = []
    for la in lats[::-1]:
        for lo in lons:
            if np.any(np.hypot(ll[:, 0] - lo, ll[:, 1] - la) < tol):
                continue
            side = [k for k, c in (('S', abs(la - lat0) < tol), ('N', abs(la - lat1) < tol),
                                   ('W', abs(lo - lon0) < tol), ('E', abs(lo - lon1) < tol)) if c]
            pred = t.pixel_to_xy([[lo, la]])[0]
            out.append({'lonlat': (float(lo), float(la)), 'pixel': (float(pred[0]), float(pred[1])),
                        'kind': side[0] if len(side) == 1 else ('corner' if side else 'in')})
    return out


def node_directions(pixel_pts, lonlat_pts, lonlat) -> tuple[np.ndarray, np.ndarray]:
    """Направления на восток и на юг на скане в точке ``lonlat`` (векторы в пикселях)."""
    t = _lonlat_model(pixel_pts, lonlat_pts)
    d = 1e-4
    lo, la = lonlat
    c = t.pixel_to_xy([[lo, la]])[0]
    return t.pixel_to_xy([[lo + d, la]])[0] - c, t.pixel_to_xy([[lo, la - d]])[0] - c


def _line_offset(patch: np.ndarray, radius: int, ring: int = 5):
    """Смещение тонкой тёмной линии по оси столбцов (медиана по строкам); None — линия не видна уверенно."""
    prof = np.median(patch, axis=0)
    n, c = len(prof), len(prof) // 2
    score = np.full(n, np.inf)
    score[ring:n - ring] = prof[ring:n - ring] - 0.5 * (prof[:n - 2 * ring] + prof[2 * ring:])
    lo, hi = c - radius, c + radius + 1
    idx = lo + int(np.argmin(score[lo:hi]))
    best = score[idx]
    fin = score[np.isfinite(score)]
    noise = float(np.median(np.abs(fin - np.median(fin)))) * 1.4826 + 1e-6
    if not np.isfinite(best) or best >= 0 or -best < 6 * noise or -best < 8 or idx in (lo, hi - 1):
        return None
    sub = 0.0
    a, cc = score[idx - 1], score[idx + 1]
    if np.isfinite(a) and np.isfinite(cc) and (a - 2 * best + cc) > 0:
        sub = 0.5 * (a - cc) / (a - 2 * best + cc)
    return idx - c + sub


def snap_node(gray: np.ndarray, node: dict, east_dir, south_dir, radius: int = 12) -> tuple[float, float] | None:
    """Уточнить положение узла по тонким тёмным линиям рядом с прогнозом.

    ``gray`` — яркость скана; ``east_dir``/``south_dir`` — направления на скане на восток и на юг. Внутренний
    узел — пересечение двух линий сетки; узел на стороне — засечка поперёк рамки (ищется по обе стороны рамки;
    если найдены обе и они не совпадают — узел не уточняется) и сама рамка. Возвращает (col, row) или None,
    если линии не видны уверенно: тогда узел остаётся в прогнозе и его нужно проверить вручную.
    """
    import cv2
    ex = np.asarray(east_dir, float)
    ey = np.asarray(south_dir, float)
    ex, ey = ex / np.linalg.norm(ex), ey / np.linalg.norm(ey)
    p0 = np.asarray(node['pixel'], float)
    img = np.ascontiguousarray(gray, np.float32)

    def sample(e1, e2, s, t):
        ss, tt = np.meshgrid(s, t)
        mx = (p0[0] + ss * e1[0] + tt * e2[0]).astype(np.float32)
        my = (p0[1] + ss * e1[1] + tt * e2[1]).astype(np.float32)
        return cv2.remap(img, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    def tick(e1, e2, inward):
        found = [v for v in (_line_offset(sample(e1, e2, s, sg * ticks), radius) for sg in (inward, -inward))
                 if v is not None]
        if len(found) == 2 and abs(found[0] - found[1]) >= 1.5:
            return None
        return found[0] if found else None

    half, gap = 40, 7
    s = np.arange(-half, half + 1, dtype=float)
    band = np.r_[np.arange(-half, -gap), np.arange(gap + 1, half + 1)].astype(float)
    ticks = np.arange(2, 9, dtype=float)
    kind = node.get('kind', 'in')
    if kind == 'in':
        ds = _line_offset(sample(ex, ey, s, band), radius)
        dt = _line_offset(sample(ey, ex, s, band), radius)
    elif kind in ('N', 'S'):
        ds = tick(ex, ey, 1.0 if kind == 'N' else -1.0)
        dt = _line_offset(sample(ey, ex, s, band), radius, ring=6)
    elif kind in ('W', 'E'):
        dt = tick(ey, ex, 1.0 if kind == 'W' else -1.0)
        ds = _line_offset(sample(ex, ey, s, band), radius, ring=6)
    else:
        return None
    if ds is None or dt is None:
        return None
    p = p0 + ds * ex + dt * ey
    return float(p[0]), float(p[1])
