"""Регистрация карт 2.0: набор GCP, affine/homography, раздельные RMSE подгонки и независимого контроля.

Математика. Преобразование T оценивается методом наименьших квадратов только по точкам роли ``fit``.
RMSE = sqrt(mean(||T(p) - q||²)) считается отдельно по ``fit`` (оптимистично: это точки подгонки)
и по ``holdout`` (независимый контроль). Homography (8 степеней свободы, DLT с нормализацией Хартли)
допускается при ≥ 4 точках подгонки и выбирается в режиме ``auto`` только если её holdout-RMSE
заметно лучше affine (иначе — лишние степени свободы без обоснования).

Диагностика: число точек, коллинеарность (отношение сингулярных чисел центрированного облака),
вырожденность матрицы, доля inliers (автоматическая регистрация), доля перекрытия, экстремальные
деформации (масштаб, отношение сингулярных чисел линейной части, перспективные коэффициенты).
Исходные изображения не изменяются.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .contracts import GCP, Transform, new_id
from .i18n import tr

KINDS = ('affine', 'homography')
# Пороговые значения диагностики (зафиксированы заранее, не подбираются по результатам).
COLLINEAR_RATIO = 0.02          # σ_min/σ_max облака точек ниже порога -> почти коллинеарны
MAX_SCALE = 8.0                 # масштаб линейной части вне [1/8, 8] -> экстремальная деформация
MAX_ANISOTROPY = 4.0            # σ_max/σ_min линейной части
MAX_PERSPECTIVE = 1e-3          # |h31|,|h32| после нормировки
GOOD_RMSE_PX = 2.0              # holdout RMSE выше -> рекомендовать ручную правку
MIN_INLIER_RATIO = 0.25
MIN_OVERLAP = 0.3


class RegistrationError(ValueError):
    """Невозможно оценить преобразование по заданным данным."""


class GCPSet:
    """Изменяемый набор опорных точек (source = совмещаемая карта, target = эталон)."""

    def __init__(self, points: list[GCP] | None = None) -> None:
        self.points: list[GCP] = list(points or [])

    def __len__(self) -> int:
        return len(self.points)

    def add(self, sx: float, sy: float, tx: float, ty: float, role: str = 'fit', enabled: bool = True) -> GCP:
        if role not in ('fit', 'holdout'):
            raise RegistrationError(tr("Роль точки: 'fit' или 'holdout'"))
        vals = [float(v) for v in (sx, sy, tx, ty)]
        if not np.isfinite(vals).all():
            raise RegistrationError(tr('Координаты точки должны быть конечными'))
        p = GCP(new_id('gcp-'), *vals, enabled=enabled, role=role)
        self.points.append(p)
        return p

    def get(self, gid: str) -> GCP:
        for p in self.points:
            if p.id == gid:
                return p
        raise RegistrationError(tr('Точка не найдена: {gid}', gid=gid))

    def move(self, gid: str, sx: float | None = None, sy: float | None = None,
             tx: float | None = None, ty: float | None = None) -> GCP:
        p = self.get(gid)
        for name, val in (('sx', sx), ('sy', sy), ('tx', tx), ('ty', ty)):
            if val is not None:
                if not np.isfinite(float(val)):
                    raise RegistrationError(tr('Координаты точки должны быть конечными'))
                setattr(p, name, float(val))
        return p

    def remove(self, gid: str) -> None:
        self.points.remove(self.get(gid))

    def set_enabled(self, gid: str, enabled: bool) -> None:
        self.get(gid).enabled = bool(enabled)

    def set_role(self, gid: str, role: str) -> None:
        if role not in ('fit', 'holdout'):
            raise RegistrationError(tr("Роль точки: 'fit' или 'holdout'"))
        self.get(gid).role = role

    def arrays(self, role: str) -> tuple[np.ndarray, np.ndarray]:
        sel = [p for p in self.points if p.enabled and p.role == role]
        src = np.array([[p.sx, p.sy] for p in sel], dtype=np.float64).reshape(-1, 2)
        dst = np.array([[p.tx, p.ty] for p in sel], dtype=np.float64).reshape(-1, 2)
        return src, dst

    @classmethod
    def from_arrays(cls, source, target, holdout_source=(), holdout_target=()) -> GCPSet:
        s = cls()
        for (a, b), (c, d) in zip(np.asarray(source, float).reshape(-1, 2), np.asarray(target, float).reshape(-1, 2)):
            s.add(a, b, c, d, 'fit')
        for (a, b), (c, d) in zip(np.asarray(holdout_source, float).reshape(-1, 2),
                                  np.asarray(holdout_target, float).reshape(-1, 2)):
            s.add(a, b, c, d, 'holdout')
        return s

    def split_holdout(self, fraction: float, seed: int = 17) -> None:
        """Случайно (с seed) перевести долю включённых fit-точек в holdout; минимум 3 точки остаются fit."""
        if not 0 <= fraction < 1:
            raise RegistrationError(tr('Доля holdout должна быть в [0, 1)'))
        fit = [p for p in self.points if p.enabled and p.role == 'fit']
        k = min(int(round(len(fit) * fraction)), max(0, len(fit) - 3))
        rng = np.random.default_rng(seed)
        for i in rng.choice(len(fit), size=k, replace=False) if k else []:
            fit[int(i)].role = 'holdout'

    def to_list(self) -> list[dict]:
        return [p.to_dict() for p in self.points]

    @classmethod
    def from_list(cls, items) -> GCPSet:
        return cls([GCP.from_dict(x) for x in items])


def apply(matrix: np.ndarray, points) -> np.ndarray:
    """T(p) для affine 2x3 или homography 3x3."""
    m = np.asarray(matrix, dtype=np.float64)
    p = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    h = np.column_stack([p, np.ones(len(p))])
    if m.shape == (2, 3):
        return h @ m.T
    if m.shape == (3, 3):
        q = h @ m.T
        w = q[:, 2:3]
        if np.any(np.abs(w) < 1e-12):
            raise RegistrationError(tr('Точка уходит в бесконечность при перспективном преобразовании'))
        return q[:, :2] / w
    raise RegistrationError(tr('Матрица должна быть 2x3 или 3x3'))


def rmse(matrix, src, dst) -> float | None:
    src, dst = np.asarray(src, float).reshape(-1, 2), np.asarray(dst, float).reshape(-1, 2)
    if not len(src):
        return None
    return float(np.sqrt(np.mean(np.sum((apply(matrix, src) - dst) ** 2, axis=1))))


def collinearity_ratio(points) -> float:
    """σ_min/σ_max центрированного облака точек: 0 — все на одной прямой, 1 — изотропно."""
    p = np.asarray(points, float).reshape(-1, 2)
    if len(p) < 2:
        return 0.0
    s = np.linalg.svd(p - p.mean(axis=0), compute_uv=False)
    return float(s[-1] / s[0]) if s[0] > 1e-12 else 0.0


def _fit_affine(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    design = np.column_stack([src, np.ones(len(src))])
    if np.linalg.matrix_rank(design) < 3:
        raise RegistrationError(tr('Опорные точки вырождены или коллинеарны'))
    coef, *_ = np.linalg.lstsq(design, dst, rcond=None)
    m = coef.T
    if abs(np.linalg.det(m[:, :2])) < 1e-10:
        raise RegistrationError(tr('Преобразование вырождено'))
    return m


def _normalizer(p: np.ndarray) -> np.ndarray:
    c = p.mean(axis=0)
    d = np.sqrt(((p - c) ** 2).sum(axis=1)).mean()
    s = np.sqrt(2) / d if d > 1e-12 else 1.0
    return np.array([[s, 0, -s * c[0]], [0, s, -s * c[1]], [0, 0, 1]])


def _fit_homography(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """DLT с нормализацией Хартли (наименьшие квадраты алгебраической ошибки)."""
    if len(src) < 4:
        raise RegistrationError(tr('Для homography нужно не менее 4 точек подгонки'))
    ts, td = _normalizer(src), _normalizer(dst)
    a = (np.column_stack([src, np.ones(len(src))]) @ ts.T)
    b = (np.column_stack([dst, np.ones(len(dst))]) @ td.T)
    rows = []
    for (x, y, _), (u, v, _) in zip(a, b):
        rows.append([-x, -y, -1, 0, 0, 0, u * x, u * y, u])
        rows.append([0, 0, 0, -x, -y, -1, v * x, v * y, v])
    _, s, vt = np.linalg.svd(np.asarray(rows))
    h = vt[-1].reshape(3, 3)
    h = np.linalg.inv(td) @ h @ ts
    if abs(h[2, 2]) < 1e-12 or abs(np.linalg.det(h)) < 1e-12:
        raise RegistrationError(tr('Homography вырождена'))
    return h / h[2, 2]


def deformation(matrix) -> dict:
    """Параметры линейной части: масштабы (сингулярные числа), анизотропия, перспектива."""
    m = np.asarray(matrix, float)
    lin = m[:2, :2] if m.shape == (2, 3) else (m[:2, :2] - np.outer(m[:2, 2], m[2, :2])) / m[2, 2]
    s = np.linalg.svd(lin, compute_uv=False)
    out = {'scale_max': float(s[0]), 'scale_min': float(s[1]),
           'anisotropy': float(s[0] / s[1]) if s[1] > 1e-12 else float('inf'),
           'rotation_deg': float(np.degrees(np.arctan2(lin[1, 0], lin[0, 0]))),
           'reflection': bool(np.linalg.det(lin) < 0)}
    if m.shape == (3, 3):
        out['perspective'] = [float(m[2, 0]), float(m[2, 1])]
    return out


@dataclass
class RegistrationReport:
    transform: Transform
    matrix: np.ndarray
    diagnostics: dict
    warnings: list[str] = field(default_factory=list)
    recommend_manual: bool = False

    @property
    def fit_rmse_px(self) -> float | None:
        return self.transform.fit_rmse_px

    @property
    def holdout_rmse_px(self) -> float | None:
        return self.transform.holdout_rmse_px


def _diagnose(matrix, fit_src, fit_dst, hold_src, hold_dst, moving_shape=None, reference_shape=None,
              inlier_ratio=None) -> tuple[dict, list[str], bool]:
    warnings: list[str] = []
    bad = False
    col = collinearity_ratio(fit_src)
    dfm = deformation(matrix)
    diag = {'fit_points': int(len(fit_src)), 'holdout_points': int(len(hold_src)),
            'collinearity_ratio': col, 'deformation': dfm, 'inlier_ratio': inlier_ratio}
    if col < COLLINEAR_RATIO:
        warnings.append(tr('Точки подгонки почти коллинеарны (σmin/σmax={col:.3f}): оценка неустойчива', col=col))
        bad = True
    if not (1 / MAX_SCALE <= dfm['scale_min'] and dfm['scale_max'] <= MAX_SCALE) or dfm['anisotropy'] > MAX_ANISOTROPY:
        warnings.append(tr('Экстремальная деформация (масштаб/скос за пределами допустимого)'))
        bad = True
    if dfm['reflection']:
        warnings.append(tr('Преобразование содержит зеркальное отражение: проверьте порядок точек'))
        bad = True
    if 'perspective' in dfm and max(abs(v) for v in dfm['perspective']) > MAX_PERSPECTIVE:
        warnings.append(tr('Сильная перспективная составляющая homography'))
        bad = True
    if inlier_ratio is not None and inlier_ratio < MIN_INLIER_RATIO:
        warnings.append(tr('Низкая доля inliers RANSAC ({inlier_ratio:.0%})', inlier_ratio=inlier_ratio))
        bad = True
    if moving_shape is not None and reference_shape is not None:
        ov = overlap_fraction(matrix, moving_shape, reference_shape)
        diag['overlap_fraction'] = ov
        if ov == 0:
            warnings.append(tr('Изображения не перекрываются после преобразования'))
            bad = True
        elif ov < MIN_OVERLAP:
            warnings.append(tr('Малое перекрытие ({ov:.0%} кадра эталона)', ov=ov))
            bad = True
    if not len(hold_src):
        warnings.append(tr('Нет независимых контрольных точек: RMSE подгонки не оценивает точность'))
    elif rmse(matrix, hold_src, hold_dst) > GOOD_RMSE_PX:
        bad = True
        warnings.append(tr('Ошибка на независимых точках выше {limit} px', limit=GOOD_RMSE_PX))
    if len(fit_src) == 3 and np.asarray(matrix).shape == (2, 3):
        warnings.append(tr('Ровно 3 точки: affine определена точно, RMSE подгонки = 0 не информативен'))
    if bad:
        warnings.append(tr('Рекомендуется ручная правка опорных точек'))
    return diag, warnings, bad


def estimate(gcps: GCPSet, kind: str = 'affine', moving_shape=None, reference_shape=None) -> RegistrationReport:
    """Оценить преобразование по включённым fit-точкам; kind: affine | homography | auto."""
    if kind not in (*KINDS, 'auto'):
        raise RegistrationError(tr('Тип преобразования: {kinds} или auto', kinds=KINDS))
    fs, fd = gcps.arrays('fit')
    hs, hd = gcps.arrays('holdout')
    if len(fs) < 3:
        raise RegistrationError(tr('Недостаточно точек подгонки: {n} (нужно ≥ 3)', n=len(fs)))
    if collinearity_ratio(fs) < 1e-9:
        raise RegistrationError(tr('Опорные точки вырождены или коллинеарны'))
    chosen = kind
    reason = ''
    if kind == 'auto':
        aff = _fit_affine(fs, fd)
        chosen, reason = 'affine', tr('по умолчанию affine')
        if len(fs) >= 4 and len(hs) >= 2:
            try:
                hom = _fit_homography(fs, fd)
                ra, rh = rmse(aff, hs, hd), rmse(hom, hs, hd)
                if rh < 0.8 * ra:            # homography должна заметно улучшать независимый контроль
                    chosen = 'homography'
                    reason = f'homography: holdout {rh:.3f} px < 0.8 × affine {ra:.3f} px'
                else:
                    reason = tr('affine: homography не улучшает holdout ({rh:.3f} vs {ra:.3f} px)', rh=rh, ra=ra)
            except RegistrationError:
                pass
    m = _fit_affine(fs, fd) if chosen == 'affine' else _fit_homography(fs, fd)
    residuals = (apply(m, fs) - fd)
    t = Transform(chosen, np.asarray(m).tolist(), fit_rmse_px=rmse(m, fs, fd), holdout_rmse_px=rmse(m, hs, hd),
                  residuals_px=[float(v) for v in np.sqrt((residuals ** 2).sum(axis=1))])
    diag, warns, bad = _diagnose(m, fs, fd, hs, hd, moving_shape, reference_shape)
    diag['kind_reason'] = reason
    return RegistrationReport(t, np.asarray(m), diag, warns, bad)


def warp(moving: np.ndarray, matrix, reference_shape, interpolation: str = 'bilinear') -> tuple[np.ndarray, np.ndarray]:
    """Перенести moving на сетку эталона. Возвращает (изображение, маска валидности)."""
    h, w = int(reference_shape[0]), int(reference_shape[1])
    flag = {'nearest': cv2.INTER_NEAREST, 'bilinear': cv2.INTER_LINEAR, 'bicubic': cv2.INTER_CUBIC}[interpolation]
    m = np.asarray(matrix, float)
    src = np.asarray(moving)
    support = np.ones(src.shape[:2], np.uint8)
    if m.shape == (2, 3):
        out = cv2.warpAffine(src, m, (w, h), flags=flag)
        valid = cv2.warpAffine(support, m, (w, h), flags=cv2.INTER_NEAREST) > 0
    else:
        out = cv2.warpPerspective(src, m, (w, h), flags=flag)
        valid = cv2.warpPerspective(support, m, (w, h), flags=cv2.INTER_NEAREST) > 0
    return out, valid


def overlap_fraction(matrix, moving_shape, reference_shape) -> float:
    """Доля кадра эталона, покрытая преобразованным кадром moving (по полигонам углов)."""
    from shapely.geometry import Polygon, box
    mh, mw = moving_shape[:2]
    corners = np.array([[0, 0], [mw, 0], [mw, mh], [0, mh]], float)
    try:
        poly = Polygon(apply(matrix, corners))
    except RegistrationError:
        return 0.0
    if not poly.is_valid:
        poly = poly.buffer(0)
    frame = box(0, 0, reference_shape[1], reference_shape[0])
    return float(poly.intersection(frame).area / frame.area)


def auto_register(reference: np.ndarray, moving: np.ndarray, method: str = 'ORB', seed: int = 17,
                  holdout_fraction: float = 0.2, max_features: int = 3500, ratio: float = 0.75,
                  reprojection_threshold: float = 3.0, validation=None) -> RegistrationReport:
    """Автоматическая регистрация SIFT/ORB + RANSAC с независимым контролем.

    Inliers RANSAC (из cartalyze.automatic) делятся случайно (seed) на fit и holdout; affine
    переоценивается только по fit-части, holdout-RMSE измеряется на неиспользованных соответствиях.
    Если передан ``validation`` (ручные независимые точки), их RMSE записывается отдельно.
    """
    from .automatic import automatic_affine
    auto = automatic_affine(reference, moving, method=method, max_features=max_features, ratio=ratio,
                            reprojection_threshold=reprojection_threshold, seed=seed)
    src = auto.source_points[auto.inliers]
    dst = auto.target_points[auto.inliers]
    gcps = GCPSet.from_arrays(src, dst)
    gcps.split_holdout(holdout_fraction, seed)
    rep = estimate(gcps, 'affine', moving.shape, reference.shape)
    ratio_in = float(auto.inliers.sum() / max(1, auto.matches))
    diag, warns, bad = _diagnose(rep.matrix, *gcps.arrays('fit'), *gcps.arrays('holdout'),
                                 moving.shape, reference.shape, ratio_in)
    diag.update(method=auto.method, matches=int(auto.matches), inliers=int(auto.inliers.sum()),
                ransac_inlier_rmse_px=float(auto.inlier_rmse_px))
    if validation is not None:
        vs, vd = (np.asarray(x, float) for x in validation)
        diag['manual_validation_rmse_px'] = rmse(rep.matrix, vs, vd)
        if diag['manual_validation_rmse_px'] > GOOD_RMSE_PX:
            bad = True
            warns.append(tr('Ошибка на ручных контрольных точках выше допустимой; рекомендуется ручная правка'))
    rep.diagnostics, rep.warnings, rep.recommend_manual = diag, warns, bad
    return rep
