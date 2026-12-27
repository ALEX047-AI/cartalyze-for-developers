"""Геопривязка, преобразование координат, расстояния и площади.

Пиксельные координаты никогда не выдаются за географические: без CRS и
аффинной привязки функции возвращают ошибку, а не приближение.
Конвенция: пиксель (col, row) — это положение его центра в системе пикселей;
угол верхнего левого пикселя имеет координату (-0.5, -0.5).
Преобразование хранится как ``(a, b, c, d, e, f)``:
``x = a*col + b*row + c``, ``y = d*col + e*row + f`` для угловой системы.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from pyproj import CRS, Geod, Transformer
from pyproj.exceptions import CRSError
from shapely.geometry.base import BaseGeometry

from .i18n import tr


class GeoError(ValueError):
    """Ошибка геопривязки или геовычислений."""


def parse_crs(value: str | int | CRS | None) -> CRS:
    if value is None:
        raise GeoError(tr('CRS не задана'))
    try:
        return CRS.from_user_input(value)
    except CRSError as exc:
        raise GeoError(tr('Неизвестная система координат: {value!r}', value=value)) from exc


@dataclass(frozen=True)
class GeoRef:
    """Привязка растра: аффинное преобразование угловой пиксельной сетки и CRS."""

    transform: tuple[float, float, float, float, float, float]
    crs: str | None = None

    def __post_init__(self) -> None:
        t = np.asarray(self.transform, dtype=float)
        if t.shape != (6,) or not np.isfinite(t).all():
            raise GeoError(tr('Некорректное аффинное преобразование привязки'))
        if abs(t[0] * t[4] - t[1] * t[3]) < 1e-18:
            raise GeoError(tr('Привязка вырождена (нулевой размер пикселя)'))
        if self.crs is not None:
            parse_crs(self.crs)

    @classmethod
    def from_bounds(cls, west: float, south: float, east: float, north: float,
                    width: int, height: int, crs: str | None = None) -> GeoRef:
        if width <= 0 or height <= 0 or east <= west or north <= south:
            raise GeoError(tr('Некорректные границы или размер растра'))
        return cls(((east - west) / width, 0.0, west, 0.0, -(north - south) / height, north), crs)

    def pixel_to_xy(self, points) -> np.ndarray:
        """Центры пикселей (col, row) -> координаты CRS."""
        p = _points(points) + 0.5
        a, b, c, d, e, f = self.transform
        return np.column_stack([a * p[:, 0] + b * p[:, 1] + c, d * p[:, 0] + e * p[:, 1] + f])

    def xy_to_pixel(self, points) -> np.ndarray:
        p = _points(points)
        a, b, c, d, e, f = self.transform
        inv = np.linalg.inv([[a, b], [d, e]])
        return (p - [c, f]) @ inv.T - 0.5

    def bounds(self, width: int, height: int) -> tuple[float, float, float, float]:
        corners = self.pixel_to_xy([[-.5, -.5], [width - .5, -.5], [-.5, height - .5], [width - .5, height - .5]])
        return (float(corners[:, 0].min()), float(corners[:, 1].min()),
                float(corners[:, 0].max()), float(corners[:, 1].max()))

    @property
    def pixel_size(self) -> tuple[float, float]:
        a, b, _, d, e, _ = self.transform
        return float(np.hypot(a, d)), float(np.hypot(b, e))


def _points(points) -> np.ndarray:
    p = np.asarray(points, dtype=float)
    if p.ndim == 1 and p.shape[0] == 2:
        p = p[None, :]
    if p.ndim != 2 or p.shape[1] != 2 or not np.isfinite(p).all():
        raise GeoError(tr('Ожидаются конечные координаты Nx2'))
    return p


def transform_coords(points, src_crs, dst_crs) -> np.ndarray:
    """Преобразовать координаты между CRS (порядок осей x/y = lon/lat, easting/northing)."""
    p = _points(points)
    transformer = Transformer.from_crs(parse_crs(src_crs), parse_crs(dst_crs), always_xy=True)
    x, y = transformer.transform(p[:, 0], p[:, 1])
    out = np.column_stack([x, y])
    if not np.isfinite(out).all():
        raise GeoError(tr('Точки вне области определения преобразования CRS'))
    return out


def _geod_for(crs: CRS) -> Geod:
    ellps = crs.ellipsoid.name if crs.ellipsoid else 'WGS84'
    try:
        return Geod(ellps=ellps.replace(' ', ''))
    except Exception:
        return Geod(ellps='WGS84')


def _unit_factor(crs: CRS) -> float:
    """Множитель перевода линейной единицы CRS в метры."""
    try:
        factor = crs.axis_info[0].unit_conversion_factor
    except (IndexError, AttributeError) as exc:
        raise GeoError(tr('Не удалось определить единицы CRS')) from exc
    return float(factor)


def distance_m(p1, p2, crs) -> float:
    """Расстояние между двумя точками в метрах (геодезическое для географических CRS)."""
    c = parse_crs(crs)
    a, b = _points(p1)[0], _points(p2)[0]
    if c.is_geographic:
        if abs(a[1]) > 90 or abs(b[1]) > 90:
            raise GeoError(tr('Широта вне диапазона [-90, 90]'))
        _, _, dist = _geod_for(c).inv(a[0], a[1], b[0], b[1])
        return float(dist)
    return float(np.hypot(*(a - b)) * _unit_factor(c))


def area_m2(geometry: BaseGeometry, crs) -> float:
    """Площадь полигона в м². Географические CRS — геодезическая площадь на эллипсоиде.

    Для проекционных CRS площадь плоская (искажения проекции не компенсируются):
    для точных оценок на больших территориях используйте равновеликую проекцию.
    """
    c = parse_crs(crs)
    if geometry.is_empty or geometry.geom_type not in ('Polygon', 'MultiPolygon'):
        raise GeoError(tr('Площадь определена только для непустых полигонов'))
    if not geometry.is_valid:
        raise GeoError(tr('Невалидная геометрия'))
    if c.is_geographic:
        area, _ = _geod_for(c).geometry_area_perimeter(geometry)
        return float(abs(area))
    return float(geometry.area * _unit_factor(c) ** 2)


def pixel_area_m2(georef: GeoRef | None, pixels: int) -> float | None:
    """Площадь `pixels` пикселей в м² или None, если привязка не позволяет её оценить."""
    if georef is None or georef.crs is None:
        return None
    c = parse_crs(georef.crs)
    sx, sy = georef.pixel_size
    if c.is_geographic:
        return None  # размер пикселя в градусах зависит от широты: считайте по полигонам
    return float(pixels * sx * sy * _unit_factor(c) ** 2)


MAX_REPROJECT_PIXELS = 200_000_000
_REMAP_DTYPES = (np.uint8, np.uint16, np.int16, np.float32, np.float64)


def _densified_edges(width: int, height: int, n: int = 33) -> np.ndarray:
    """Точки по периметру растра (угловая система пикселей, т.е. координаты центров со сдвигом -0.5)."""
    t = np.linspace(0.0, 1.0, n)
    xs, ys = -0.5 + t * width, -0.5 + t * height
    top = np.column_stack([xs, np.full(n, -0.5)])
    bottom = np.column_stack([xs, np.full(n, height - 0.5)])
    left = np.column_stack([np.full(n, -0.5), ys])
    right = np.column_stack([np.full(n, width - 0.5), ys])
    return np.vstack([top, bottom, left, right])


def reproject_raster(array: np.ndarray, georef: GeoRef, dst_crs, resolution: float | tuple | None = None,
                     interpolation: str = 'bilinear', nodata: float | None = None,
                     return_mask: bool = False):
    """Перепроецировать растр в ``dst_crs``: (array, GeoRef) [, маска валидности].

    Выходная сетка — северная ориентация (без поворота), охватывает перепроецированный контур исходного
    растра. Для каждого центра выходного пикселя вычисляется точка исходной CRS (pyproj) и пиксель
    исходного растра; значения берутся ``cv2.remap`` (``nearest`` или ``bilinear``). Пиксели вне
    исходного растра или вне области определения CRS заполняются ``nodata`` (по умолчанию 0 для
    целых типов и NaN для вещественных). ``resolution`` — размер пикселя в единицах ``dst_crs``
    (число или (sx, sy)); по умолчанию сохраняется число пикселей исходного растра.
    """
    if georef is None or georef.crs is None:
        raise GeoError(tr('Для перепроецирования нужна привязка растра с CRS'))
    if interpolation not in ('nearest', 'bilinear'):
        raise GeoError(tr("Интерполяция: 'nearest' или 'bilinear'"))
    a = np.asarray(array)
    if a.ndim not in (2, 3) or a.shape[0] < 1 or a.shape[1] < 1:
        raise GeoError(tr('Ожидается растр HxW или HxWxC'))
    src_crs, dst = parse_crs(georef.crs), parse_crs(dst_crs)
    h, w = a.shape[:2]
    fwd = Transformer.from_crs(src_crs, dst, always_xy=True)
    edge = georef.pixel_to_xy(_densified_edges(w, h))
    ex, ey = fwd.transform(edge[:, 0], edge[:, 1])
    ex, ey = np.asarray(ex, float), np.asarray(ey, float)
    ok = np.isfinite(ex) & np.isfinite(ey)
    if ok.sum() < 3:
        raise GeoError(tr('Растр вне области определения целевой CRS'))
    west, east, south, north = ex[ok].min(), ex[ok].max(), ey[ok].min(), ey[ok].max()
    if resolution is None:
        res_x = res_y = float(np.sqrt((east - west) * (north - south) / (w * h)))
    else:
        r = np.atleast_1d(np.asarray(resolution, float))
        res_x, res_y = (float(r[0]), float(r[0])) if r.size == 1 else (float(r[0]), float(r[1]))
    if not (np.isfinite(res_x) and np.isfinite(res_y)) or res_x <= 0 or res_y <= 0:
        raise GeoError(tr('Разрешение должно быть положительным числом'))
    ow = max(1, int(np.ceil((east - west) / res_x - 1e-9)))
    oh = max(1, int(np.ceil((north - south) / res_y - 1e-9)))
    if ow * oh > MAX_REPROJECT_PIXELS:
        raise GeoError(tr('Результат перепроецирования слишком велик ({ow}x{oh}); увеличьте разрешение',
                          ow=ow, oh=oh))
    epsg = dst.to_epsg()
    out_geo = GeoRef((res_x, 0.0, float(west), 0.0, -res_y, float(north)), f'EPSG:{epsg}' if epsg else dst.to_wkt())
    inv = Transformer.from_crs(dst, src_crs, always_xy=True)
    a_, b_, c_, d_, e_, f_ = georef.transform
    inv_lin = np.linalg.inv([[a_, b_], [d_, e_]])
    map_x = np.empty((oh, ow), np.float32)
    map_y = np.empty((oh, ow), np.float32)
    cols = np.arange(ow, dtype=np.float64)
    step = max(1, 2_000_000 // ow)
    for r0 in range(0, oh, step):
        r1 = min(oh, r0 + step)
        cc, rr = np.meshgrid(cols, np.arange(r0, r1, dtype=np.float64))
        x = res_x * (cc + 0.5) + west
        y = north - res_y * (rr + 0.5)
        sx, sy = inv.transform(x.ravel(), y.ravel())
        sx, sy = np.asarray(sx, float), np.asarray(sy, float)
        bad = ~(np.isfinite(sx) & np.isfinite(sy))
        sx[bad], sy[bad] = -1e9, -1e9
        px = (np.column_stack([sx - c_, sy - f_]) @ inv_lin.T) - 0.5
        map_x[r0:r1] = px[:, 0].reshape(r1 - r0, ow)
        map_y[r0:r1] = px[:, 1].reshape(r1 - r0, ow)
    valid = (map_x >= -0.5) & (map_x <= w - 0.5) & (map_y >= -0.5) & (map_y <= h - 0.5)
    if nodata is None:
        nodata = float('nan') if np.issubdtype(a.dtype, np.floating) else 0
    elif not np.issubdtype(a.dtype, np.floating) and not np.isfinite(nodata):
        raise GeoError(tr('NoData NaN/Inf недопустим для целочисленного растра'))
    flag = cv2.INTER_NEAREST if interpolation == 'nearest' else cv2.INTER_LINEAR
    work = a.astype(np.uint8) if a.dtype == bool else a
    if work.dtype.type in _REMAP_DTYPES:
        remap_src, cast_back = work, None
    else:
        remap_src, cast_back = work.astype(np.float64), work.dtype
    channels = [remap_src] if remap_src.ndim == 2 else [remap_src[..., i] for i in range(remap_src.shape[2])]
    # BORDER_REPLICATE: у кромки билинейная интерполяция не смешивается с NoData; вне растра — маска valid
    planes = [cv2.remap(np.ascontiguousarray(ch), map_x, map_y, flag, borderMode=cv2.BORDER_REPLICATE)
              for ch in channels]
    out = planes[0] if remap_src.ndim == 2 else np.dstack(planes)
    if cast_back is not None:
        out = np.round(out).astype(cast_back) if np.issubdtype(cast_back, np.integer) else out.astype(cast_back)
    if a.dtype == bool:
        out = out.astype(bool)
    out = out.copy()
    out[~valid] = nodata
    return (out, out_geo, valid) if return_mask else (out, out_geo)


def georef_from_gcps(pixel_pts, world_pts, crs) -> tuple[GeoRef, float]:
    """Привязка по опорным точкам: МНК-аффинное преобразование пиксель -> мир и RMSE в единицах карты.

    ``pixel_pts`` — центры пикселей (col, row), ``world_pts`` — координаты в ``crs`` (x, y). Нужно ≥ 3
    не коллинеарных точек; при ровно 3 RMSE = 0 и не характеризует точность.
    """
    p, q = _points(pixel_pts), _points(world_pts)
    if p.shape != q.shape:
        raise GeoError(tr('Число пиксельных и мировых точек должно совпадать'))
    if len(p) < 3:
        raise GeoError(tr('Для привязки нужно не менее 3 опорных точек (задано {n})', n=len(p)))
    design = np.column_stack([p + 0.5, np.ones(len(p))])     # угловая система пикселей
    if np.linalg.matrix_rank(design) < 3:
        raise GeoError(tr('Опорные точки коллинеарны: привязка не определена'))
    coef, *_ = np.linalg.lstsq(design, q, rcond=None)
    (a, d), (b, e), (c, f) = coef
    georef = GeoRef((float(a), float(b), float(c), float(d), float(e), float(f)),
                    None if crs is None else str(crs))
    pred = georef.pixel_to_xy(p)
    rmse = float(np.sqrt(np.mean(np.sum((pred - q) ** 2, axis=1))))
    return georef, rmse


def alignment_matrix(moving_geo: GeoRef, reference_geo: GeoRef, moving_size: tuple[int, int],
                     samples: int = 9) -> tuple[np.ndarray, str]:
    """Матрица 3x3 «пиксель совмещаемой → пиксель эталона» по геопривязке обеих карт.

    ``moving_size`` — (ширина, высота) совмещаемой карты. При одинаковой CRS преобразование точное (affine).
    При разных CRS по сетке ``samples``×``samples`` точек подбирается homography (МНК); возвращается также
    модель ('affine' | 'homography'). Нужны CRS у обеих карт либо у обеих их отсутствие (общая система).
    """
    if (moving_geo.crs is None) != (reference_geo.crs is None):
        raise GeoError(tr('Совмещение по координатам: CRS задана только у одной из карт'))
    w, h = int(moving_size[0]), int(moving_size[1])
    if w <= 0 or h <= 0:
        raise GeoError(tr('Некорректный размер карты'))
    same = moving_geo.crs is None or parse_crs(moving_geo.crs) == parse_crs(reference_geo.crs)
    if same:
        def to_h(geo: GeoRef) -> np.ndarray:
            a, b, c, d, e, f = geo.transform
            # центр пикселя: xy = A @ (p + 0.5) + t
            m = np.array([[a, b, c + 0.5 * (a + b)], [d, e, f + 0.5 * (d + e)], [0, 0, 1]], float)
            return m
        m = np.linalg.inv(to_h(reference_geo)) @ to_h(moving_geo)
        return m / m[2, 2], 'affine'
    xs, ys = np.meshgrid(np.linspace(0, w - 1, samples), np.linspace(0, h - 1, samples))
    src = np.column_stack([xs.ravel(), ys.ravel()])
    world = transform_coords(moving_geo.pixel_to_xy(src), moving_geo.crs, reference_geo.crs)
    dst = reference_geo.xy_to_pixel(world)
    import cv2
    m, _ = cv2.findHomography(src.astype(np.float64), dst.astype(np.float64), 0)
    if m is None or not np.isfinite(m).all():
        raise GeoError(tr('Не удалось построить преобразование по координатам'))
    return m / m[2, 2], 'homography'
