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

import numpy as np
from pyproj import CRS, Geod, Transformer
from pyproj.exceptions import CRSError
from shapely.geometry.base import BaseGeometry


class GeoError(ValueError):
    """Ошибка геопривязки или геовычислений."""


def parse_crs(value: str | int | CRS | None) -> CRS:
    if value is None:
        raise GeoError('CRS не задана')
    try:
        return CRS.from_user_input(value)
    except CRSError as exc:
        raise GeoError(f'Неизвестная система координат: {value!r}') from exc


@dataclass(frozen=True)
class GeoRef:
    """Привязка растра: аффинное преобразование угловой пиксельной сетки и CRS."""

    transform: tuple[float, float, float, float, float, float]
    crs: str | None = None

    def __post_init__(self) -> None:
        t = np.asarray(self.transform, dtype=float)
        if t.shape != (6,) or not np.isfinite(t).all():
            raise GeoError('Некорректное аффинное преобразование привязки')
        if abs(t[0] * t[4] - t[1] * t[3]) < 1e-18:
            raise GeoError('Привязка вырождена (нулевой размер пикселя)')
        if self.crs is not None:
            parse_crs(self.crs)

    @classmethod
    def from_bounds(cls, west: float, south: float, east: float, north: float,
                    width: int, height: int, crs: str | None = None) -> GeoRef:
        if width <= 0 or height <= 0 or east <= west or north <= south:
            raise GeoError('Некорректные границы или размер растра')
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
        raise GeoError('Ожидаются конечные координаты Nx2')
    return p


def transform_coords(points, src_crs, dst_crs) -> np.ndarray:
    """Преобразовать координаты между CRS (порядок осей x/y = lon/lat, easting/northing)."""
    p = _points(points)
    tr = Transformer.from_crs(parse_crs(src_crs), parse_crs(dst_crs), always_xy=True)
    x, y = tr.transform(p[:, 0], p[:, 1])
    out = np.column_stack([x, y])
    if not np.isfinite(out).all():
        raise GeoError('Точки вне области определения преобразования CRS')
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
        raise GeoError('Не удалось определить единицы CRS') from exc
    return float(factor)


def distance_m(p1, p2, crs) -> float:
    """Расстояние между двумя точками в метрах (геодезическое для географических CRS)."""
    c = parse_crs(crs)
    a, b = _points(p1)[0], _points(p2)[0]
    if c.is_geographic:
        if abs(a[1]) > 90 or abs(b[1]) > 90:
            raise GeoError('Широта вне диапазона [-90, 90]')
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
        raise GeoError('Площадь определена только для непустых полигонов')
    if not geometry.is_valid:
        raise GeoError('Невалидная геометрия')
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
