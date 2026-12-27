"""Векторные операции над FeatureSet: фильтрация, выбор, пересечение, буфер, индекс, таблица, измерения.

Единицы: для географических CRS расстояния и площади считаются геодезически (эллипсоид CRS), буфер
строится в локальной азимутальной равнопромежуточной проекции (AEQD) с центром в объекте; для
проекционных CRS — в единицах CRS с переводом в метры; без CRS — только в условных единицах с
явной пометкой. Исходный набор не изменяется: функции возвращают новые объекты.
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

import shapely
from pyproj import CRS, Transformer
from shapely import STRtree
from shapely.geometry import Point, box
from shapely.geometry.base import BaseGeometry

from .geo import _geod_for, _unit_factor, parse_crs
from .i18n import N_, tr
from .io_vector import Feature, FeatureSet

UNITS_CONDITIONAL = N_('усл. ед.')
_OPS = ('==', '!=', '<', '<=', '>', '>=', 'contains', 'in')


class VectorOpError(ValueError):
    """Ошибка параметров векторной операции."""


def _copy(fs: FeatureSet, features: list[Feature], extra_issues: Iterable[str] = ()) -> FeatureSet:
    return FeatureSet(features, fs.crs, fs.source, list(fs.issues) + list(extra_issues))


def _match(value, op: str, target) -> bool:
    if op == 'contains':
        return value is not None and str(target).lower() in str(value).lower()
    if op == 'in':
        if not isinstance(target, (list, tuple, set)):
            raise VectorOpError(tr("Для оператора 'in' значение должно быть списком"))
        return value in target
    if op == '==':
        return value == target
    if op == '!=':
        return value != target
    if value is None:
        return False
    try:
        a, b = (float(value), float(target)) if not (isinstance(value, str) and isinstance(target, str)) \
            else (value, target)
    except (TypeError, ValueError):
        return False
    return {'<': a < b, '<=': a <= b, '>': a > b, '>=': a >= b}[op]


def filter_by_attribute(fs: FeatureSet, expr: dict) -> FeatureSet:
    """expr = {'field': имя, 'op': один из ==,!=,<,<=,>,>=,contains,in, 'value': значение}."""
    if not isinstance(expr, dict) or not {'field', 'op', 'value'} <= set(expr):
        raise VectorOpError(tr("Выражение фильтра: {'field', 'op', 'value'}"))
    op = expr['op']
    if op not in _OPS:
        raise VectorOpError(tr('Оператор фильтра: {ops}', ops=_OPS))
    name = expr['field']
    if fs.features and name not in fs.attribute_names():
        raise VectorOpError(tr('Атрибут не найден: {name}', name=name))
    return _copy(fs, [f for f in fs.features if _match(f.properties.get(name), op, expr['value'])])


class SpatialIndex:
    """Пространственный индекс (shapely STRtree) по геометриям набора."""

    def __init__(self, fs: FeatureSet) -> None:
        self.fs = fs
        self.tree = STRtree([f.geometry for f in fs.features])

    def query_bbox(self, bbox: tuple[float, float, float, float]) -> list[int]:
        minx, miny, maxx, maxy = bbox
        if not (minx <= maxx and miny <= maxy):
            raise VectorOpError(tr('Некорректный прямоугольник (min > max)'))
        return sorted(int(i) for i in self.tree.query(box(minx, miny, maxx, maxy), predicate='intersects'))

    def query_point(self, x: float, y: float, tolerance: float = 0.0) -> list[int]:
        if tolerance < 0 or not math.isfinite(tolerance):
            raise VectorOpError(tr('Допуск должен быть неотрицательным числом'))
        g = Point(x, y)
        if tolerance > 0:
            return sorted(int(i) for i in self.tree.query(g, predicate='dwithin', distance=tolerance))
        return sorted(int(i) for i in self.tree.query(g, predicate='intersects'))

    def nearest(self, x: float, y: float) -> int | None:
        if not self.fs.features:
            return None
        return int(self.tree.nearest(Point(x, y)))


def select_by_bbox(fs: FeatureSet, bbox: tuple[float, float, float, float]) -> list[int]:
    """Индексы объектов, пересекающих прямоугольник (в координатах CRS набора)."""
    return SpatialIndex(fs).query_bbox(bbox)


def select_by_point(fs: FeatureSet, x: float, y: float, tolerance: float = 0.0) -> list[int]:
    """Индексы объектов под точкой (допуск — в единицах CRS набора)."""
    return SpatialIndex(fs).query_point(x, y, tolerance)


def intersect(fs: FeatureSet, geometry: BaseGeometry) -> FeatureSet:
    """Пересечение каждого объекта с геометрией (в той же CRS); пустые результаты отбрасываются."""
    if geometry is None or geometry.is_empty or not geometry.is_valid:
        raise VectorOpError(tr('Геометрия пересечения пуста или невалидна'))
    idx = SpatialIndex(fs).tree.query(geometry, predicate='intersects')
    out = []
    for i in sorted(int(j) for j in idx):
        f = fs.features[i]
        g = f.geometry.intersection(geometry)
        if not g.is_empty:
            out.append(Feature(g, dict(f.properties), f.id))
    return _copy(fs, out)


def _aeqd_for(geom: BaseGeometry, crs: CRS) -> tuple[Transformer, Transformer]:
    c = geom.centroid
    local = CRS.from_proj4(f'+proj=aeqd +lat_0={c.y} +lon_0={c.x} +datum=WGS84 +units=m +no_defs')
    fwd = Transformer.from_crs(crs, local, always_xy=True)
    inv = Transformer.from_crs(local, crs, always_xy=True)
    return fwd, inv


def buffer(fs: FeatureSet, distance_m: float, resolution: int = 16) -> tuple[FeatureSet, list[str]]:
    """Буфер на расстояние в метрах. Без CRS — в условных единицах с предупреждением."""
    if not math.isfinite(distance_m):
        raise VectorOpError(tr('Расстояние буфера должно быть конечным числом'))
    warnings: list[str] = []
    out: list[Feature] = []
    if fs.crs is None:
        warnings.append(tr('CRS неизвестна: буфер построен в условных единицах ({distance_m} {units}), а не в '
                           'метрах', distance_m=distance_m, units=tr(UNITS_CONDITIONAL)))
        out = [Feature(f.geometry.buffer(distance_m, resolution), dict(f.properties), f.id) for f in fs.features]
        return _copy(fs, out, warnings), warnings
    crs = parse_crs(fs.crs)
    if crs.is_geographic:
        for f in fs.features:
            fwd, inv = _aeqd_for(f.geometry, crs)
            local = shapely.transform(f.geometry, fwd.transform, interleaved=False).buffer(distance_m, resolution)
            out.append(Feature(shapely.transform(local, inv.transform, interleaved=False), dict(f.properties), f.id))
        warnings.append(tr('Буфер построен в локальной равнопромежуточной проекции (AEQD) каждого объекта'))
    else:
        factor = _unit_factor(crs)
        d = distance_m / factor
        out = [Feature(f.geometry.buffer(d, resolution), dict(f.properties), f.id) for f in fs.features]
        warnings.append(tr('Буфер построен в плоской проекции CRS; искажения проекции не компенсируются'))
    return _copy(fs, out, warnings), warnings


def attribute_table(fs: FeatureSet) -> tuple[list[str], list[list]]:
    """Таблица атрибутов: колонки (id, геометрия, атрибуты...) и строки."""
    names = fs.attribute_names()
    columns = ['id', tr('геометрия'), *names]
    rows = [[f.id if f.id is not None else i, f.geometry.geom_type, *[f.properties.get(n) for n in names]]
            for i, f in enumerate(fs.features)]
    return columns, rows


@dataclass(frozen=True)
class Measurement:
    length: float
    area: float
    length_units: str
    area_units: str
    method: str


def measure(geometry: BaseGeometry, crs: str | None) -> Measurement:
    """Длина (периметр для полигонов) и площадь. Географическая CRS — геодезически на эллипсоиде."""
    if geometry is None or geometry.is_empty:
        raise VectorOpError(tr('Пустая геометрия'))
    if not geometry.is_valid:
        raise VectorOpError(tr('Невалидная геометрия'))
    if crs is None:
        return Measurement(float(geometry.length), float(geometry.area), tr(UNITS_CONDITIONAL),
                           f'{tr(UNITS_CONDITIONAL)}²', tr('плоско, без CRS'))
    c = parse_crs(crs)
    if c.is_geographic:
        geod = _geod_for(c)
        if geometry.geom_type in ('Polygon', 'MultiPolygon'):
            area, perim = geod.geometry_area_perimeter(geometry)
            return Measurement(float(perim), float(abs(area)), tr('м'), tr('м²'), tr('геодезически'))
        return Measurement(float(geod.geometry_length(geometry)), 0.0, tr('м'), tr('м²'), tr('геодезически'))
    f = _unit_factor(c)
    return Measurement(float(geometry.length * f), float(geometry.area * f * f), tr('м'), tr('м²'), tr('плоско в проекции CRS'))
