"""Импорт и экспорт GeoJSON с проверкой геометрии (shapely)."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from shapely.geometry import mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.validation import explain_validity

from .geo import GeoError, parse_crs
from .i18n import tr


class VectorError(ValueError):
    """Ошибка импорта векторных данных; сообщение перечисляет проблемные объекты."""

    def __init__(self, message: str, issues: list[str] | None = None):
        super().__init__(message)
        self.issues = issues or []


@dataclass
class Feature:
    geometry: BaseGeometry
    properties: dict
    id: object = None


@dataclass
class FeatureSet:
    features: list[Feature]
    crs: str | None = 'EPSG:4326'      # None — CRS неизвестна (не назначается автоматически)
    source: str | None = None
    issues: list[str] = field(default_factory=list)

    def bounds(self) -> tuple[float, float, float, float] | None:
        boxes = [f.geometry.bounds for f in self.features if not f.geometry.is_empty]
        if not boxes:
            return None
        return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes))

    def attribute_names(self) -> list[str]:
        names: dict[str, None] = {}
        for f in self.features:
            names.update(dict.fromkeys(f.properties))
        return list(names)


def _coords_finite(obj) -> bool:
    if isinstance(obj, (int, float)):
        return math.isfinite(obj)
    return all(_coords_finite(x) for x in obj)


def _crs_from_member(member) -> str:
    if not member:
        return 'EPSG:4326'
    try:
        name = member['properties']['name']
        return parse_crs(name).to_string()
    except (KeyError, TypeError, GeoError) as exc:
        raise VectorError(tr('Не удалось распознать CRS GeoJSON: {member!r}', member=member)) from exc


UNKNOWN_CRS_MEMBER = 'x-cartalyze-crs-unknown'   # явная пометка «CRS неизвестна» (иначе GeoJSON = WGS 84)


def parse_geojson(text: str, source: str | None = None, strict: bool = True) -> FeatureSet:
    try:
        data = json.loads(text, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    except ValueError as exc:
        raise VectorError(tr('Некорректный JSON: {exc}', exc=exc)) from exc
    if not isinstance(data, dict) or 'type' not in data:
        raise VectorError(tr('Документ не является GeoJSON (нет поля type)'))
    kind = data['type']
    if kind == 'FeatureCollection':
        raw = data.get('features')
        if not isinstance(raw, list):
            raise VectorError(tr('FeatureCollection без списка features'))
    elif kind == 'Feature':
        raw = [data]
    else:
        raw = [{'type': 'Feature', 'geometry': data, 'properties': {}}]
    crs: str | None = _crs_from_member(data.get('crs'))
    if data.get(UNKNOWN_CRS_MEMBER) is True and not data.get('crs'):
        crs = None
    features: list[Feature] = []
    issues: list[str] = []
    for i, item in enumerate(raw):
        label = tr('объект #{i}', i=i) + (f' (id={item["id"]})' if isinstance(item, dict) and 'id' in item else '')
        try:
            geom_json = item['geometry']
            if geom_json is None:
                issues.append(tr('{label}: геометрия отсутствует (null)', label=label))
                continue
            if not _coords_finite(geom_json.get('coordinates', [])) if 'coordinates' in geom_json else False:
                issues.append(tr('{label}: координаты содержат NaN/Inf', label=label))
                continue
            geom = shape(geom_json)
        except (KeyError, TypeError, ValueError, AttributeError, GeoError) as exc:
            issues.append(tr('{label}: невозможно построить геометрию ({exc})', label=label, exc=exc))
            continue
        if geom.is_empty:
            issues.append(tr('{label}: пустая геометрия', label=label))
            continue
        if not geom.is_valid:
            issues.append(tr('{label}: невалидная геометрия — {reason}', label=label, reason=explain_validity(geom)))
            continue
        props = item.get('properties') or {}
        if not isinstance(props, dict):
            issues.append(tr('{label}: properties должны быть объектом', label=label))
            continue
        features.append(Feature(geom, dict(props), item.get('id')))
    if issues and strict:
        raise VectorError(tr('Найдено проблем в геометрии: {n}. ', n=len(issues)) + '; '.join(issues[:5]), issues)
    return FeatureSet(features, crs, source, issues)


MAX_GEOJSON_BYTES = 200 * 2**20       # защита от файлов, исчерпывающих память при разборе


def load_geojson(path: str | Path, strict: bool = True) -> FeatureSet:
    p = Path(path)
    if not p.is_file():
        raise VectorError(tr('Файл не найден: {name}', name=p.name))
    if p.stat().st_size > MAX_GEOJSON_BYTES:
        raise VectorError(tr('Файл {name} слишком велик ({size:.0f} МиБ; предел {limit} МиБ)',
                             name=p.name, size=p.stat().st_size / 2**20, limit=MAX_GEOJSON_BYTES // 2**20))
    try:
        text = p.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as exc:
        raise VectorError(tr('Не удалось прочитать {name}: {exc}', name=p.name, exc=exc)) from exc
    return parse_geojson(text, str(p), strict)


def feature_set_to_dict(fs: FeatureSet) -> dict:
    out: dict = {'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', **({'id': f.id} if f.id is not None else {}),
         'properties': f.properties, 'geometry': mapping(f.geometry)} for f in fs.features]}
    if fs.crs is None:
        out[UNKNOWN_CRS_MEMBER] = True
    elif fs.crs.upper() not in ('EPSG:4326', 'OGC:CRS84'):
        out['crs'] = {'type': 'name', 'properties': {'name': fs.crs}}
    return out


def save_geojson(path: str | Path, fs: FeatureSet) -> None:
    Path(path).write_text(json.dumps(feature_set_to_dict(fs), ensure_ascii=False, allow_nan=False),
                          encoding='utf-8')
