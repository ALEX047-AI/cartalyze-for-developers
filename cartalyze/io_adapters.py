"""Адаптеры векторных форматов: CSV координат, KML, Shapefile, GeoPackage (+ GeoJSON).

Все адаптеры читают данные в ``FeatureSet``/``Feature`` из :mod:`cartalyze.io_vector`.
Принципы:

* исходные файлы только читаются (GeoPackage открывается в режиме ``mode=ro``);
* неизвестная CRS не назначается автоматически: ``FeatureSet.crs = None`` и предупреждение в ``issues``;
* порядок осей всегда x/y (долгота/широта, восток/север);
* запись — во временный файл и ``os.replace``; существующий файл перезаписывается только при ``overwrite=True``;
* при записи возвращается список предупреждений о потере свойств формата.

Shapefile и GeoPackage реализованы собственными минимальными кодеками (без GDAL): поддержаны
Point/MultiPoint, PolyLine, Polygon (с отверстиями), типы полей DBF C/N/F/L/D.
"""
from __future__ import annotations

import csv
import datetime
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import struct
import xml.etree.ElementTree as ET
from pathlib import Path

import shapely
from pyproj import CRS
from pyproj.enums import WktVersion
from pyproj.exceptions import CRSError
from shapely import wkb as shapely_wkb
from shapely import wkt as shapely_wkt
from shapely.geometry import (
    GeometryCollection,
    LinearRing,
    LineString,
    MultiLineString,
    MultiPoint,
    MultiPolygon,
    Point,
    Polygon,
)
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient
from shapely.validation import explain_validity

from .geo import GeoError, parse_crs
from .i18n import tr
from .io_vector import Feature, FeatureSet, VectorError, feature_set_to_dict, load_geojson

MAX_VECTOR_BYTES = 200 * 2**20
VECTOR_FORMATS = {'.geojson': 'GeoJSON', '.json': 'GeoJSON', '.csv': 'CSV', '.kml': 'KML',
                  '.shp': 'Shapefile', '.gpkg': 'GeoPackage'}

# ----------------------------------------------------------------- общие проверки


def _check_file(p: Path) -> None:
    if not p.is_file():
        raise VectorError(tr('Файл не найден: {name}', name=p.name))
    size = p.stat().st_size
    if size == 0:
        raise VectorError(tr('Файл пуст: {name}', name=p.name))
    if size > MAX_VECTOR_BYTES:
        raise VectorError(tr('Файл {name} слишком велик ({size:.0f} МиБ; предел {limit} МиБ)',
                             name=p.name, size=size / 2**20, limit=MAX_VECTOR_BYTES // 2**20))


def _validate(features: list[tuple[BaseGeometry | None, dict, object]], label_prefix: str,
              strict: bool, report_missing: bool = True) -> tuple[list[Feature], list[str]]:
    """Проверить геометрии так же, как parse_geojson: пустые/невалидные — в issues."""
    out: list[Feature] = []
    issues: list[str] = []
    for i, (geom, props, fid) in enumerate(features):
        label = f'{label_prefix} #{i}' + (f' (id={fid})' if fid is not None else '')
        if geom is None:
            if report_missing:
                issues.append(tr('{label}: геометрия отсутствует', label=label))
            continue
        if geom.is_empty:
            issues.append(tr('{label}: пустая геометрия', label=label))
            continue
        coords_ok = all(math.isfinite(v) for v in geom.bounds)
        if not coords_ok:
            issues.append(tr('{label}: координаты содержат NaN/Inf', label=label))
            continue
        if not geom.is_valid:
            issues.append(tr('{label}: невалидная геометрия — {reason}', label=label, reason=explain_validity(geom)))
            continue
        out.append(Feature(geom, props, fid))
    if issues and strict:
        raise VectorError(tr('Найдено проблем в геометрии: {n}. ', n=len(issues)) + '; '.join(issues[:5]), issues)
    return out, issues


def _crs_to_text(crs: CRS) -> str:
    epsg = crs.to_epsg(min_confidence=70)
    return f'EPSG:{epsg}' if epsg else crs.to_wkt()


def _resolve_crs(file_crs: str | None, given: str | None, issues: list[str]) -> str | None:
    """CRS из файла имеет приоритет; параметр используется, только если в файле CRS нет."""
    if given is not None:
        try:
            given = _crs_to_text(parse_crs(given))
        except GeoError as exc:
            raise VectorError(str(exc)) from exc
    if file_crs is not None:
        if given is not None and given != file_crs:
            issues.append(tr('Указанная CRS {given} отличается от CRS файла {file_crs}; использована CRS файла',
                             given=given, file_crs=file_crs))
        return file_crs
    if given is None:
        issues.append(tr('CRS не задана в файле и не указана: координаты в условных единицах, CRS не назначена'))
    return given


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    tmp = target.with_name(target.name + '.tmp')
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()


def _prepare_target(path: str | Path, overwrite: bool) -> Path:
    p = Path(path)
    if not p.parent.is_dir():
        raise VectorError(tr('Каталог недоступен: {parent}', parent=p.parent))
    if p.exists() and not overwrite:
        raise VectorError(tr('Файл уже существует: {name} (подтвердите перезапись)', name=p.name))
    if not os.access(p.parent, os.W_OK):
        raise VectorError(tr('Нет прав на запись в каталог: {parent}', parent=p.parent))
    return p


def _scalar(value, warnings: list[str], field_name: str):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    msg = tr('Атрибут «{field_name}»: составное значение записано как JSON-строка', field_name=field_name)
    if msg not in warnings:
        warnings.append(msg)
    return json.dumps(value, ensure_ascii=False)


# ----------------------------------------------------------------- CSV

_X_NAMES = ('x', 'lon', 'lng', 'long', 'longitude', 'долгота', 'easting')  # i18n: skip
_Y_NAMES = ('y', 'lat', 'latitude', 'широта', 'northing')  # i18n: skip
_WKT_NAMES = ('wkt', 'geometry', 'geom', 'геометрия')  # i18n: skip


def _read_text(p: Path) -> str:
    raw = p.read_bytes()
    for enc in ('utf-8-sig', 'cp1251'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise VectorError(tr('Не удалось определить кодировку {name} (ожидается UTF-8 или CP1251)', name=p.name))


def _num(text: str, decimal_comma: bool) -> float:
    t = text.strip().replace(' ', '').replace(' ', '')
    if decimal_comma:
        t = t.replace(',', '.')
    v = float(t)
    if not math.isfinite(v):
        raise ValueError(tr('не конечное число'))
    return v


def load_csv(path: str | Path, crs: str | None = None, strict: bool = True) -> FeatureSet:
    """CSV с колонками x/y (lon/lat, долгота/широта) или WKT. CRS не назначается без параметра."""
    p = Path(path)
    _check_file(p)
    text = _read_text(p)
    first = text.splitlines()[0] if text.strip() else ''
    if not first:
        raise VectorError(tr('CSV без заголовка: {name}', name=p.name))
    delim = max((';', ',', '\t'), key=first.count)
    if first.count(delim) == 0:
        raise VectorError(tr('CSV {name}: не найден разделитель колонок (, ; или табуляция)', name=p.name))
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    except csv.Error as exc:
        raise VectorError(tr('CSV {name} повреждён: {exc}', name=p.name, exc=exc)) from exc
    header = [h.strip() for h in rows[0]]
    low = [h.lower() for h in header]
    xi = next((low.index(n) for n in _X_NAMES if n in low), None)
    yi = next((low.index(n) for n in _Y_NAMES if n in low), None)
    wi = next((low.index(n) for n in _WKT_NAMES if n in low), None)
    if (xi is None or yi is None) and wi is None:
        raise VectorError(tr('CSV {name}: нет колонок координат (x/y, lon/lat, долгота/широта) или WKT',
                             name=p.name))
    geo_cols = {xi, yi} if xi is not None and yi is not None else {wi}
    raw: list[tuple[BaseGeometry | None, dict, object]] = []
    issues: list[str] = []
    for n, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue
        if len(row) != len(header):
            issues.append(tr('строка {n}: число колонок {got} вместо {expected}',
                             n=n, got=len(row), expected=len(header)))
            raw.append((None, {}, n))
            continue
        try:
            if xi is not None and yi is not None:
                geom: BaseGeometry | None = Point(_num(row[xi], delim == ';'), _num(row[yi], delim == ';'))
            else:
                geom = shapely_wkt.loads(row[wi])
        except Exception as exc:  # noqa: BLE001 — любая ошибка разбора строки описывается
            issues.append(tr('строка {n}: некорректные координаты ({exc})', n=n, exc=exc))
            raw.append((None, {}, n))
            continue
        props = {header[i]: row[i] for i in range(len(header)) if i not in geo_cols}
        raw.append((geom, props, None))
    # строки без геометрии уже описаны при разборе
    features, gi = _validate(raw, tr('строка'), strict=False, report_missing=False)
    issues = list(dict.fromkeys(issues + gi))
    if issues and strict:
        raise VectorError(tr('Найдено проблем в CSV: {n}. ', n=len(issues)) + '; '.join(issues[:5]), issues)
    issues.append(tr('CSV: типы атрибутов прочитаны как строки'))
    out_crs = _resolve_crs(None, crs, issues)
    return FeatureSet(features, out_crs, str(p), issues)


def _csv_bytes(fs: FeatureSet, warnings: list[str]) -> bytes:
    names = fs.attribute_names()
    points = bool(fs.features) and all(f.geometry.geom_type == 'Point' for f in fs.features)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=',', lineterminator='\n')
    w.writerow((['x', 'y'] if points else ['wkt']) + names)
    for f in fs.features:
        g = [repr(f.geometry.x), repr(f.geometry.y)] if points else [f.geometry.wkt]
        vals = []
        for n in names:
            v = _scalar(f.properties.get(n), warnings, n)
            vals.append('' if v is None else str(v))
        w.writerow(g + vals)
    warnings.append(tr('CSV не хранит CRS и типы атрибутов')
                    + (tr(' (CRS {crs} укажите при чтении)', crs=fs.crs) if fs.crs else ''))
    return buf.getvalue().encode('utf-8-sig')


# ----------------------------------------------------------------- KML

_KML_NS = 'http://www.opengis.net/kml/2.2'


def _local(tag: str) -> str:
    return tag.rsplit('}', 1)[-1]


def _kml_coords(text: str | None) -> list[tuple[float, float]]:
    pts = []
    for token in (text or '').split():
        parts = token.split(',')
        if len(parts) < 2:
            raise ValueError(tr('координата «{token}»', token=token))
        pts.append((float(parts[0]), float(parts[1])))
    return pts


def _kml_child(el: ET.Element, name: str) -> ET.Element | None:
    return next((c for c in el if _local(c.tag) == name), None)


def _kml_geometry(el: ET.Element) -> BaseGeometry:
    kind = _local(el.tag)
    if kind == 'Point':
        return Point(_kml_coords(_kml_child(el, 'coordinates').text)[0])  # type: ignore[union-attr]
    if kind == 'LineString':
        return LineString(_kml_coords(_kml_child(el, 'coordinates').text))  # type: ignore[union-attr]
    if kind == 'LinearRing':
        return Polygon(_kml_coords(_kml_child(el, 'coordinates').text))  # type: ignore[union-attr]
    if kind == 'Polygon':
        outer = None
        holes = []
        for c in el:
            nm = _local(c.tag)
            if nm in ('outerBoundaryIs', 'innerBoundaryIs'):
                ring = _kml_child(c, 'LinearRing')
                if ring is None:
                    raise ValueError(tr('граница без LinearRing'))
                coords = _kml_coords(_kml_child(ring, 'coordinates').text)  # type: ignore[union-attr]
                if nm == 'outerBoundaryIs':
                    outer = coords
                else:
                    holes.append(coords)
        if outer is None:
            raise ValueError(tr('полигон без внешней границы'))
        return Polygon(outer, holes)
    if kind == 'MultiGeometry':
        parts = [_kml_geometry(c) for c in el if _local(c.tag) in _KML_GEOMS]
        types = {g.geom_type for g in parts}
        if types == {'Point'}:
            return MultiPoint(parts)
        if types == {'LineString'}:
            return MultiLineString(parts)
        if types == {'Polygon'}:
            return MultiPolygon(parts)
        return GeometryCollection(parts)
    raise ValueError(tr('неподдерживаемая геометрия KML {kind}', kind=kind))


_KML_GEOMS = ('Point', 'LineString', 'LinearRing', 'Polygon', 'MultiGeometry')


def load_kml(path: str | Path, crs: str | None = None, strict: bool = True) -> FeatureSet:
    """KML (WGS 84). DOCTYPE/ENTITY отклоняются (защита от XXE и «бомб» сущностей)."""
    p = Path(path)
    _check_file(p)
    data = p.read_bytes()
    if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise VectorError(tr('KML {name} содержит DOCTYPE/ENTITY — отклонено по соображениям безопасности',
                             name=p.name))
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise VectorError(tr('KML {name} повреждён: {exc}', name=p.name, exc=exc)) from exc
    raw: list[tuple[BaseGeometry | None, dict, object]] = []
    issues: list[str] = []
    for pm in (e for e in root.iter() if _local(e.tag) == 'Placemark'):
        props: dict = {}
        name = _kml_child(pm, 'name')
        if name is not None and name.text is not None:
            props['name'] = name.text
        desc = _kml_child(pm, 'description')
        if desc is not None and desc.text is not None:
            props['description'] = desc.text
        ext = _kml_child(pm, 'ExtendedData')
        if ext is not None:
            for d in ext.iter():
                if _local(d.tag) == 'Data' and d.get('name'):
                    v = _kml_child(d, 'value')
                    props[d.get('name')] = v.text if v is not None else None
                elif _local(d.tag) == 'SimpleData' and d.get('name'):
                    props[d.get('name')] = d.text
        geom_el = next((c for c in pm if _local(c.tag) in _KML_GEOMS), None)
        geom = None
        if geom_el is not None:
            try:
                geom = _kml_geometry(geom_el)
            except (ValueError, TypeError, AttributeError, IndexError) as exc:
                issues.append(tr('Placemark «{name}»: некорректная геометрия ({exc})',
                                 name=props.get("name", ""), exc=exc))
                raw.append((None, props, pm.get('id')))
                continue
        raw.append((geom, props, pm.get('id')))
    features, gi = _validate(raw, 'Placemark', strict=False)
    issues = list(dict.fromkeys(issues + gi))
    if issues and strict:
        raise VectorError(tr('Найдено проблем в KML: {n}. ', n=len(issues)) + '; '.join(issues[:5]), issues)
    if crs is not None and _crs_to_text(parse_crs(crs)) != 'EPSG:4326':
        issues.append(tr('KML всегда в WGS 84 (EPSG:4326); указанная CRS проигнорирована'))
    return FeatureSet(features, 'EPSG:4326', str(p), issues)


def _to_wgs84(fs: FeatureSet, warnings: list[str], fmt: str) -> list[BaseGeometry]:
    if fs.crs is None:
        raise VectorError(tr('{fmt} требует WGS 84, а CRS набора неизвестна — запись невозможна', fmt=fmt))
    target = parse_crs('EPSG:4326')
    if parse_crs(fs.crs).equals(target, ignore_axis_order=True):
        return [f.geometry for f in fs.features]
    warnings.append(tr('{fmt}: координаты перепроецированы из {crs} в EPSG:4326', fmt=fmt, crs=fs.crs))
    from pyproj import Transformer
    transformer = Transformer.from_crs(parse_crs(fs.crs), target, always_xy=True)
    return [shapely.transform(f.geometry, transformer.transform, interleaved=False) for f in fs.features]


def _kml_geom_el(parent: ET.Element, g: BaseGeometry) -> None:
    def coords(seq) -> str:
        return ' '.join(f'{x!r},{y!r}' for x, y, *_ in seq)
    t = g.geom_type
    if t == 'Point':
        el = ET.SubElement(parent, 'Point')
        ET.SubElement(el, 'coordinates').text = coords(g.coords)
    elif t == 'LineString':
        el = ET.SubElement(parent, 'LineString')
        ET.SubElement(el, 'coordinates').text = coords(g.coords)
    elif t == 'Polygon':
        el = ET.SubElement(parent, 'Polygon')
        ob = ET.SubElement(ET.SubElement(el, 'outerBoundaryIs'), 'LinearRing')
        ET.SubElement(ob, 'coordinates').text = coords(g.exterior.coords)
        for hole in g.interiors:
            ib = ET.SubElement(ET.SubElement(el, 'innerBoundaryIs'), 'LinearRing')
            ET.SubElement(ib, 'coordinates').text = coords(hole.coords)
    else:
        el = ET.SubElement(parent, 'MultiGeometry')
        for part in g.geoms:
            _kml_geom_el(el, part)


def _kml_bytes(fs: FeatureSet, warnings: list[str]) -> bytes:
    geoms = _to_wgs84(fs, warnings, 'KML')
    root = ET.Element('kml', xmlns=_KML_NS)
    doc = ET.SubElement(root, 'Document')
    typed = False
    for f, g in zip(fs.features, geoms, strict=True):
        pm = ET.SubElement(doc, 'Placemark')
        if f.id is not None:
            pm.set('id', str(f.id))
        props = dict(f.properties)
        if 'name' in props and props['name'] is not None:
            ET.SubElement(pm, 'name').text = str(props.pop('name'))
        if 'description' in props and props['description'] is not None:
            ET.SubElement(pm, 'description').text = str(props.pop('description'))
        if props:
            ext = ET.SubElement(pm, 'ExtendedData')
            for k, v in props.items():
                v = _scalar(v, warnings, k)
                if v is not None and not isinstance(v, str):
                    typed = True
                d = ET.SubElement(ext, 'Data', name=str(k))
                ET.SubElement(d, 'value').text = '' if v is None else str(v)
        _kml_geom_el(pm, g)
    if typed:
        warnings.append(tr('KML хранит атрибуты как текст: числовые и логические типы при чтении станут строками'))
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding='utf-8')


# ----------------------------------------------------------------- Shapefile

_SHP_NULL, _SHP_POINT, _SHP_LINE, _SHP_POLY, _SHP_MPOINT = 0, 1, 3, 5, 8
_SHP_BASE = {0: 0, 1: 1, 3: 3, 5: 5, 8: 8, 11: 1, 13: 3, 15: 5, 18: 8, 21: 1, 23: 3, 25: 5, 28: 8}


def _shp_rings_to_polygon(rings: list[list[tuple[float, float]]]) -> BaseGeometry:
    """Внешние кольца — по часовой стрелке, отверстия — против (спецификация ESRI)."""
    outers: list[list] = []
    holes: list[list] = []
    for r in rings:
        if len(r) < 4:
            raise ValueError(tr('кольцо полигона короче 4 точек'))
        (holes if LinearRing(r).is_ccw else outers).append(r)
    if not outers:                         # нестандартный файл: все кольца CCW — считаем их внешними
        outers, holes = holes, []
    polys = [[o, []] for o in outers]
    for h in holes:
        hp = Polygon(h)
        owner = next((pp for pp in polys if Polygon(pp[0]).contains(hp.representative_point())), None)
        if owner is None:
            polys.append([h, []])
        else:
            owner[1].append(h)
    result = [Polygon(o, hs) for o, hs in polys]
    return result[0] if len(result) == 1 else MultiPolygon(result)


def _shp_parse_record(content: bytes) -> BaseGeometry | None:
    st = struct.unpack_from('<i', content, 0)[0]
    base = _SHP_BASE.get(st)
    if base is None:
        raise ValueError(tr('неподдерживаемый тип фигуры {st}', st=st))
    if base == _SHP_NULL:
        return None
    if base == _SHP_POINT:
        x, y = struct.unpack_from('<2d', content, 4)
        return Point(x, y)
    if base == _SHP_MPOINT:
        n = struct.unpack_from('<i', content, 36)[0]
        if n < 0 or 40 + 16 * n > len(content):
            raise ValueError(tr('некорректное число точек'))
        pts = struct.unpack_from(f'<{2 * n}d', content, 40)
        return MultiPoint([(pts[2 * i], pts[2 * i + 1]) for i in range(n)])
    nparts, npts = struct.unpack_from('<2i', content, 36)
    if nparts <= 0 or npts <= 0 or 44 + 4 * nparts + 16 * npts > len(content):
        raise ValueError(tr('некорректное число частей/точек'))
    parts = list(struct.unpack_from(f'<{nparts}i', content, 44))
    off = 44 + 4 * nparts
    flat = struct.unpack_from(f'<{2 * npts}d', content, off)
    pts = [(flat[2 * i], flat[2 * i + 1]) for i in range(npts)]
    bounds = parts + [npts]
    if any(b < 0 or b > npts for b in bounds) or bounds != sorted(bounds):
        raise ValueError(tr('некорректные индексы частей'))
    chunks = [pts[bounds[i]:bounds[i + 1]] for i in range(nparts)]
    if base == _SHP_LINE:
        lines = [LineString(c) for c in chunks]
        return lines[0] if len(lines) == 1 else MultiLineString(lines)
    return _shp_rings_to_polygon(chunks)


def _dbf_read(path: Path, encoding: str) -> tuple[list[str], list[dict]]:
    data = path.read_bytes()
    if len(data) < 33:
        raise ValueError(tr('DBF повреждён (слишком короткий)'))
    nrec, hlen, rlen = struct.unpack_from('<IHH', data, 4)
    if hlen > len(data) or hlen < 33:
        raise ValueError(tr('DBF повреждён (заголовок)'))
    fields = []
    pos = 32
    while pos + 32 <= hlen and data[pos] != 0x0D:
        name = data[pos:pos + 11].split(b'\x00', 1)[0].decode(encoding, errors='replace').strip()
        ftype = chr(data[pos + 11])
        flen, fdec = data[pos + 16], data[pos + 17]
        fields.append((name, ftype, flen, fdec))
        pos += 32
    if sum(f[2] for f in fields) + 1 != rlen:
        raise ValueError(tr('DBF повреждён (длина записи не совпадает с полями)'))
    if hlen + nrec * rlen > len(data):
        raise ValueError(tr('DBF повреждён (обрезан)'))
    rows = []
    for r in range(nrec):
        off = hlen + r * rlen
        rec = data[off:off + rlen]
        row: dict = {}
        p = 1
        for name, ftype, flen, fdec in fields:
            raw = rec[p:p + flen]
            p += flen
            text = raw.decode(encoding, errors='replace').strip()
            if ftype in ('N', 'F'):
                if not text or set(text) <= {'*'}:
                    row[name] = None
                elif ftype == 'N' and fdec == 0 and re.fullmatch(r'[-+]?\d+', text):
                    row[name] = int(text)
                else:
                    row[name] = float(text)
            elif ftype == 'L':
                row[name] = True if text[:1] in ('T', 't', 'Y', 'y') else False if text[:1] in ('F', 'f', 'N', 'n') else None
            elif ftype == 'D':
                row[name] = f'{text[:4]}-{text[4:6]}-{text[6:8]}' if len(text) == 8 and text.isdigit() else None
            else:
                row[name] = text if text else None
        rows.append(row)
    return [f[0] for f in fields], rows


def _shp_encoding(base: Path) -> str:
    cpg = base.with_suffix('.cpg')
    if cpg.is_file():
        name = cpg.read_text(encoding='ascii', errors='ignore').strip().lower()
        aliases = {'utf-8': 'utf-8', 'utf8': 'utf-8', '1251': 'cp1251', 'cp1251': 'cp1251',
                   'windows-1251': 'cp1251', 'ansi 1251': 'cp1251'}
        if name in aliases:
            return aliases[name]
        try:
            import codecs
            return codecs.lookup(name).name
        except LookupError:
            pass
    return 'utf-8'


def load_shapefile(path: str | Path, crs: str | None = None, strict: bool = True) -> FeatureSet:
    p = Path(path)
    _check_file(p)
    dbf = p.with_suffix('.dbf')
    if not dbf.is_file():
        raise VectorError(tr('Для {name} не найден файл атрибутов .dbf', name=p.name))
    issues: list[str] = []
    enc = _shp_encoding(p)
    try:
        data = p.read_bytes()
        if len(data) < 100 or struct.unpack_from('>i', data, 0)[0] != 9994:
            raise ValueError(tr('неверная сигнатура .shp'))
        try:
            _, rows = _dbf_read(dbf, enc)
        except UnicodeDecodeError:
            _, rows = _dbf_read(dbf, 'cp1251')
            issues.append(tr('DBF прочитан в CP1251'))
        raw: list[tuple[BaseGeometry | None, dict, object]] = []
        pos, n = 100, 0
        while pos + 8 <= len(data):
            _, clen = struct.unpack_from('>2i', data, pos)
            content = data[pos + 8:pos + 8 + 2 * clen]
            if clen < 2 or len(content) != 2 * clen:
                raise ValueError(tr('запись #{n} обрезана', n=n))
            try:
                geom = _shp_parse_record(content)
            except (ValueError, struct.error) as exc:
                issues.append(tr('фигура #{n}: {exc}', n=n, exc=exc))
                geom = None
            raw.append((geom, rows[n] if n < len(rows) else {}, n))
            pos += 8 + 2 * clen
            n += 1
        if n != len(rows):
            issues.append(tr('число фигур ({n}) не совпадает с числом записей DBF ({records})',
                             n=n, records=len(rows)))
    except (ValueError, struct.error, OSError) as exc:
        raise VectorError(tr('Shapefile {name} повреждён: {exc}', name=p.name, exc=exc)) from exc
    features, gi = _validate(raw, tr('фигура'), strict=False)
    issues = list(dict.fromkeys(issues + gi))
    if issues and strict:
        raise VectorError(tr('Найдено проблем в Shapefile: {n}. ', n=len(issues)) + '; '.join(issues[:5]), issues)
    file_crs = None
    prj = p.with_suffix('.prj')
    if prj.is_file():
        try:
            file_crs = _crs_to_text(CRS.from_wkt(prj.read_text(encoding='utf-8', errors='replace')))
        except CRSError:
            issues.append(tr('Файл .prj не распознан: CRS не назначена'))
    return FeatureSet(features, _resolve_crs(file_crs, crs, issues), str(p), issues)


def _dbf_fields(fs: FeatureSet, enc: str, warnings: list[str]) -> list[tuple[str, str, str, int, int]]:
    """(исходное имя, имя в DBF, тип, длина, знаки после запятой)."""
    out = []
    used: set[str] = set()
    for name in fs.attribute_names():
        vals = [f.properties.get(name) for f in fs.features if f.properties.get(name) is not None]
        b = str(name).encode(enc)[:10]
        short = b.decode(enc, errors='ignore')
        i = 1
        while not short or short.lower() in used:
            suffix = f'_{i}'
            short = str(name).encode(enc)[:10 - len(suffix)].decode(enc, errors='ignore') + suffix
            i += 1
        used.add(short.lower())
        if short != name:
            warnings.append(tr('Shapefile: имя поля «{name}» сокращено до «{short}» (предел 10 байт)',
                               name=name, short=short))
        if vals and all(isinstance(v, bool) for v in vals):
            out.append((name, short, 'L', 1, 0))
        elif vals and all(isinstance(v, int) and not isinstance(v, bool) for v in vals):
            out.append((name, short, 'N', 18, 0))
        elif vals and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
            out.append((name, short, 'F', 19, 11))
            warnings.append(tr('Shapefile: поле «{name}» записано с 11 знаками после запятой', name=name))
        else:
            if any(not isinstance(v, str) for v in vals):
                warnings.append(tr('Shapefile: поле «{name}» со смешанными типами записано как текст', name=name))
            width = max([len(str(_scalar(v, warnings, name)).encode(enc)) for v in vals] + [1])
            if width > 254:
                warnings.append(tr('Shapefile: значения поля «{name}» обрезаны до 254 байт', name=name))
            out.append((name, short, 'C', min(254, width), 0))
    return out


def _shp_record(g: BaseGeometry | None) -> tuple[int, bytes, tuple[float, float, float, float] | None]:
    if g is None:
        return _SHP_NULL, struct.pack('<i', 0), None
    t = g.geom_type
    if t == 'Point':
        return _SHP_POINT, struct.pack('<i2d', 1, g.x, g.y), (g.x, g.y, g.x, g.y)
    box = g.bounds
    if t == 'MultiPoint':
        pts = [c for p in g.geoms for c in p.coords[0][:2]]
        return _SHP_MPOINT, struct.pack(f'<i4di{len(pts)}d', 8, *box, len(g.geoms), *pts), box
    if t in ('LineString', 'MultiLineString'):
        parts = [list(x.coords) for x in (g.geoms if t.startswith('Multi') else [g])]
        st = _SHP_LINE
    elif t in ('Polygon', 'MultiPolygon'):
        parts = []
        for poly in (g.geoms if t.startswith('Multi') else [g]):
            po = orient(poly, sign=-1.0)               # внешнее кольцо — по часовой стрелке
            parts.append(list(po.exterior.coords))
            parts.extend(list(h.coords) for h in po.interiors)
        st = _SHP_POLY
    else:
        raise VectorError(tr('Shapefile не поддерживает геометрию {t}', t=t))
    idx, pts = [], []
    for part in parts:
        idx.append(len(pts) // 2)
        for c in part:
            pts.extend(c[:2])
    body = struct.pack(f'<i4d2i{len(idx)}i{len(pts)}d', st, *box, len(idx), len(pts) // 2, *idx, *pts)
    return st, body, box


def _shp_bytes(fs: FeatureSet, warnings: list[str]) -> dict[str, bytes]:
    types = {_SHP_BASE_FOR.get(f.geometry.geom_type) for f in fs.features}
    if None in types:
        raise VectorError(tr('Shapefile не поддерживает GeometryCollection'))
    if _SHP_POINT in types and _SHP_MPOINT in types:
        types = {_SHP_MPOINT}
    if len(types) > 1:
        raise VectorError(tr('Shapefile хранит один тип геометрии; в наборе смешаны точки, линии и полигоны'))
    shape_type = types.pop() if types else _SHP_NULL
    enc = 'utf-8'
    fields = _dbf_fields(fs, enc, warnings)
    recs = []
    for f in fs.features:
        g = f.geometry
        if shape_type == _SHP_MPOINT and g.geom_type == 'Point':
            g = MultiPoint([g])
        recs.append(_shp_record(g))
    boxes = [r[2] for r in recs if r[2] is not None]
    bbox = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes),
            max(b[3] for b in boxes)) if boxes else (0.0, 0.0, 0.0, 0.0)
    shp = bytearray()
    shx = bytearray()
    offset = 50
    for i, (_, body, _) in enumerate(recs, start=1):
        words = len(body) // 2
        shp += struct.pack('>2i', i, words) + body
        shx += struct.pack('>2i', offset, words)
        offset += 4 + words

    def header(length_words: int) -> bytes:
        return (struct.pack('>7i', 9994, 0, 0, 0, 0, 0, length_words) + struct.pack('<2i', 1000, shape_type)
                + struct.pack('<8d', *bbox, 0.0, 0.0, 0.0, 0.0))
    out = {'.shp': header(50 + len(shp) // 2) + bytes(shp), '.shx': header(50 + len(shx) // 2) + bytes(shx)}
    # DBF
    today = datetime.date.today()
    rlen = 1 + sum(f[3] for f in fields)
    hlen = 32 + 32 * len(fields) + 1
    dbf = bytearray(struct.pack('<4BIHH20x', 3, today.year - 1900, today.month, today.day,
                                len(fs.features), hlen, rlen))
    for _, short, ftype, flen, fdec in fields:
        dbf += short.encode(enc).ljust(11, b'\x00') + ftype.encode('ascii') + b'\x00' * 4 + \
            bytes([flen, fdec]) + b'\x00' * 14
    dbf += b'\x0d'
    for f in fs.features:
        dbf += b' '
        for name, _, ftype, flen, fdec in fields:
            v = f.properties.get(name)
            if v is None:
                cell = b'' if ftype != 'L' else b'?'
            elif ftype == 'L':
                cell = b'T' if v else b'F'
            elif ftype == 'N':
                cell = str(int(v)).encode('ascii')
            elif ftype == 'F':
                cell = f'{float(v):.{fdec}f}'.encode('ascii')
            else:
                cell = str(_scalar(v, warnings, name)).encode(enc)[:flen]
            if len(cell) > flen:
                raise VectorError(tr('Значение поля «{name}» не помещается в {flen} символов DBF',
                                     name=name, flen=flen))
            dbf += cell.rjust(flen) if ftype in ('N', 'F') else cell.ljust(flen)
    dbf += b'\x1a'
    out['.dbf'] = bytes(dbf)
    out['.cpg'] = b'UTF-8'
    if fs.crs is not None:
        out['.prj'] = parse_crs(fs.crs).to_wkt(WktVersion.WKT1_ESRI).encode('utf-8')
    else:
        warnings.append(tr('Shapefile записан без .prj: CRS неизвестна'))
    if any(f.id is not None for f in fs.features):
        warnings.append(tr('Shapefile не хранит идентификаторы объектов (id) — при чтении используются номера '
                           'записей'))
    return out


_SHP_BASE_FOR = {'Point': _SHP_POINT, 'MultiPoint': _SHP_MPOINT, 'LineString': _SHP_LINE,
                 'MultiLineString': _SHP_LINE, 'Polygon': _SHP_POLY, 'MultiPolygon': _SHP_POLY}


# ----------------------------------------------------------------- GeoPackage

_GPKG_ENVELOPE = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}


def _gpkg_blob_to_geom(blob: bytes) -> BaseGeometry | None:
    if blob is None:
        return None
    if len(blob) < 8 or blob[:2] != b'GP':
        raise ValueError(tr('геометрия не в формате GeoPackage (нет «GP»)'))
    flags = blob[3]
    env = _GPKG_ENVELOPE.get((flags >> 1) & 0x07)
    if env is None:
        raise ValueError(tr('неверный тип оболочки геометрии'))
    if flags & 0x10:
        return None                                 # пустая геометрия
    return shapely_wkb.loads(bytes(blob[8 + env:]))


def _geom_to_gpkg_blob(g: BaseGeometry, srs_id: int) -> bytes:
    minx, miny, maxx, maxy = g.bounds
    return b'GP' + bytes([0, 0b00000011]) + struct.pack('<i4d', srs_id, minx, maxx, miny, maxy) + \
        shapely_wkb.dumps(g)


def _qi(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def load_gpkg(path: str | Path, crs: str | None = None, strict: bool = True, layer: str | None = None) -> FeatureSet:
    p = Path(path)
    _check_file(p)
    with p.open('rb') as fh:
        if fh.read(16) != b'SQLite format 3\x00':
            raise VectorError(tr('{name} не является GeoPackage (неверная сигнатура SQLite)', name=p.name))
    issues: list[str] = []
    read_errors: list[str] = []
    try:
        con = sqlite3.connect(p.resolve().as_uri() + '?mode=ro', uri=True)
    except sqlite3.Error as exc:
        raise VectorError(tr('GeoPackage {name} не открывается: {exc}', name=p.name, exc=exc)) from exc
    try:
        cur = con.cursor()
        layers = [r[0] for r in cur.execute(
            "SELECT table_name FROM gpkg_contents WHERE data_type='features' ORDER BY table_name")]
        if not layers:
            raise VectorError(tr('В {name} нет векторных слоёв', name=p.name))
        table = layer or layers[0]
        if table not in layers:
            raise VectorError(tr('Слой «{table}» не найден; доступны: {layers}',
                                 table=table, layers=", ".join(layers)))
        if len(layers) > 1 and layer is None:
            issues.append(tr('В файле {n} слоя; прочитан «{table}»', n=len(layers), table=table))
        gc = cur.execute('SELECT column_name, srs_id FROM gpkg_geometry_columns WHERE table_name=?',
                         (table,)).fetchone()
        if gc is None:
            raise VectorError(tr('Для слоя «{table}» нет записи в gpkg_geometry_columns', table=table))
        gcol, srs_id = gc
        file_crs = None
        srs = cur.execute('SELECT organization, organization_coordsys_id, definition FROM gpkg_spatial_ref_sys '
                          'WHERE srs_id=?', (srs_id,)).fetchone()
        if srs is not None and srs_id not in (-1, 0):
            org, code, definition = srs
            try:
                file_crs = f'EPSG:{int(code)}' if str(org).upper() == 'EPSG' else _crs_to_text(CRS.from_wkt(definition))
            except (CRSError, ValueError, TypeError):
                issues.append(tr('CRS слоя GeoPackage не распознана и не назначена'))
        cols = cur.execute(f'PRAGMA table_info({_qi(table)})').fetchall()
        pk = next((c[1] for c in cols if c[5]), None)
        attr_cols = [(c[1], str(c[2]).upper()) for c in cols if c[1] not in (gcol, pk)]
        sel = ', '.join(_qi(c) for c in [pk or 'rowid', gcol] + [a[0] for a in attr_cols])
        raw: list[tuple[BaseGeometry | None, dict, object]] = []
        for row in cur.execute(f'SELECT {sel} FROM {_qi(table)}'):
            fid, blob = row[0], row[1]
            props = {}
            for (name, ctype), v in zip(attr_cols, row[2:], strict=True):
                props[name] = bool(v) if ctype == 'BOOLEAN' and v is not None else v
            try:
                geom = _gpkg_blob_to_geom(blob)
            except Exception as exc:  # noqa: BLE001 — ошибка конкретной геометрии описывается
                read_errors.append(tr('объект fid={fid}: геометрия не читается ({exc})', fid=fid, exc=exc))
                issues.append(read_errors[-1])
                raw.append((None, props, fid))
                continue
            raw.append((geom, props, fid))
    except sqlite3.Error as exc:
        raise VectorError(tr('GeoPackage {name} повреждён: {exc}', name=p.name, exc=exc)) from exc
    finally:
        con.close()
    features, gi = _validate(raw, tr('объект'), strict=False)
    bad = list(dict.fromkeys(read_errors + gi))
    issues = list(dict.fromkeys(issues + gi))
    if bad and strict:
        raise VectorError(tr('Найдено проблем в GeoPackage: {n}. ', n=len(bad)) + '; '.join(bad[:5]), bad)
    return FeatureSet(features, _resolve_crs(file_crs, crs, issues), str(p), issues)


def _gpkg_write(target: Path, fs: FeatureSet, warnings: list[str], table: str = 'features') -> None:
    con = sqlite3.connect(str(target))
    try:
        cur = con.cursor()
        cur.execute('PRAGMA application_id = 1196444487')     # 'GPKG'
        cur.execute('PRAGMA user_version = 10400')
        cur.execute('CREATE TABLE gpkg_spatial_ref_sys (srs_name TEXT NOT NULL, srs_id INTEGER PRIMARY KEY, '
                    'organization TEXT NOT NULL, organization_coordsys_id INTEGER NOT NULL, '
                    'definition TEXT NOT NULL, description TEXT)')
        cur.executemany('INSERT INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,?)', [
            ('Undefined cartesian SRS', -1, 'NONE', -1, 'undefined', 'undefined cartesian coordinate reference system'),
            ('Undefined geographic SRS', 0, 'NONE', 0, 'undefined', 'undefined geographic coordinate reference system'),
            ('WGS 84 geodetic', 4326, 'EPSG', 4326, parse_crs('EPSG:4326').to_wkt(WktVersion.WKT1_GDAL),
             'longitude/latitude coordinates in decimal degrees on the WGS 84 spheroid')])
        srs_id = -1
        if fs.crs is not None:
            c = parse_crs(fs.crs)
            epsg = c.to_epsg(min_confidence=70)
            if epsg is None:
                srs_id = 100000
                cur.execute('INSERT INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,?)',
                            (c.name, srs_id, 'NONE', srs_id, c.to_wkt(WktVersion.WKT1_GDAL), ''))
            else:
                srs_id = epsg
                if epsg != 4326:
                    cur.execute('INSERT INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,?)',
                                (c.name, epsg, 'EPSG', epsg, c.to_wkt(WktVersion.WKT1_GDAL), ''))
        else:
            warnings.append(tr('GeoPackage: CRS неизвестна, использована «Undefined cartesian SRS» (srs_id=-1)'))
        cur.execute('CREATE TABLE gpkg_contents (table_name TEXT NOT NULL PRIMARY KEY, data_type TEXT NOT NULL, '
                    'identifier TEXT UNIQUE, description TEXT DEFAULT \'\', last_change DATETIME NOT NULL, '
                    'min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE, srs_id INTEGER)')
        cur.execute('CREATE TABLE gpkg_geometry_columns (table_name TEXT NOT NULL, column_name TEXT NOT NULL, '
                    'geometry_type_name TEXT NOT NULL, srs_id INTEGER NOT NULL, z TINYINT NOT NULL, '
                    'm TINYINT NOT NULL, CONSTRAINT pk_geom_cols PRIMARY KEY (table_name, column_name))')
        names = [n for n in fs.attribute_names() if str(n).lower() not in ('fid', 'geom')]
        for n in fs.attribute_names():
            if n not in names:
                warnings.append(tr('GeoPackage: атрибут «{n}» конфликтует со служебной колонкой и пропущен', n=n))
        coldefs = []
        for n in names:
            vals = [f.properties.get(n) for f in fs.features if f.properties.get(n) is not None]
            if vals and all(isinstance(v, bool) for v in vals):
                t = 'BOOLEAN'
            elif vals and all(isinstance(v, int) and not isinstance(v, bool) for v in vals):
                t = 'INTEGER'
            elif vals and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
                t = 'REAL'
            else:
                t = 'TEXT'
            coldefs.append((n, t))
        cur.execute(f'CREATE TABLE {_qi(table)} (fid INTEGER PRIMARY KEY AUTOINCREMENT, geom GEOMETRY'
                    + ''.join(f', {_qi(n)} {t}' for n, t in coldefs) + ')')
        placeholders = ','.join('?' * (1 + len(coldefs)))
        for f in fs.features:
            vals = []
            for n, t in coldefs:
                v = f.properties.get(n)
                if t == 'TEXT' and v is not None and not isinstance(v, str):
                    v = str(_scalar(v, warnings, n))
                vals.append(v)
            cur.execute(f'INSERT INTO {_qi(table)} (geom' + ''.join(f', {_qi(n)}' for n, _ in coldefs)
                        + f') VALUES ({placeholders})', [_geom_to_gpkg_blob(f.geometry, srs_id), *vals])
        bounds = fs.bounds() or (None, None, None, None)
        cur.execute('INSERT INTO gpkg_contents VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (table, 'features', table, '', datetime.datetime.now(datetime.UTC).strftime('%Y-%m-%dT%H:%M:%S.000Z'),
                     *bounds, srs_id))
        cur.execute('INSERT INTO gpkg_geometry_columns VALUES (?,?,?,?,?,?)', (table, 'geom', 'GEOMETRY', srs_id, 0, 0))
        con.commit()
    finally:
        con.close()
    if any(f.id is not None for f in fs.features):
        warnings.append(tr('GeoPackage: исходные id объектов заменены автоматическими fid'))


# ----------------------------------------------------------------- единый интерфейс


def load_vector(path: str | Path, crs: str | None = None, strict: bool = True) -> FeatureSet:
    """Прочитать векторный файл по расширению (.geojson/.json/.csv/.kml/.shp/.gpkg)."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in ('.geojson', '.json'):
        fs = load_geojson(p, strict)
        if crs is not None:
            given = _crs_to_text(parse_crs(crs))
            if fs.crs is None:
                fs.crs = given
            elif given != fs.crs:
                fs.issues.append(tr('Указанная CRS {given} отличается от CRS файла {crs}; использована CRS файла',
                                    given=given, crs=fs.crs))
        return fs
    loaders = {'.csv': load_csv, '.kml': load_kml, '.shp': load_shapefile, '.gpkg': load_gpkg}
    if ext not in loaders:
        raise VectorError(tr('Неподдерживаемый векторный формат: {ext}', ext=ext or tr('(без расширения)')))
    return loaders[ext](p, crs=crs, strict=strict)


def save_vector(path: str | Path, fs: FeatureSet, overwrite: bool = False) -> list[str]:
    """Записать набор в формат по расширению. Возвращает предупреждения о потере свойств формата."""
    p = _prepare_target(path, overwrite)
    ext = p.suffix.lower()
    warnings: list[str] = []
    try:
        if ext in ('.geojson', '.json'):
            if fs.crs is None:
                warnings.append(tr('GeoJSON: CRS неизвестна — записана служебная пометка, стандартные программы '
                                   'будут трактовать координаты как WGS 84'))
            elif parse_crs(fs.crs).to_epsg() != 4326:
                warnings.append(tr('GeoJSON (RFC 7946) предполагает WGS 84; CRS записана устаревшим членом «crs»'))
            props_fixed = FeatureSet([Feature(f.geometry, {k: _scalar(v, warnings, k) if not isinstance(v, (dict, list))
                                                           else v for k, v in f.properties.items()}, f.id)
                                      for f in fs.features], fs.crs, fs.source, list(fs.issues))
            data = json.dumps(feature_set_to_dict(props_fixed), ensure_ascii=False, allow_nan=False).encode('utf-8')
            _atomic_write_bytes(p, data)
        elif ext == '.csv':
            _atomic_write_bytes(p, _csv_bytes(fs, warnings))
        elif ext == '.kml':
            _atomic_write_bytes(p, _kml_bytes(fs, warnings))
        elif ext == '.shp':
            parts = _shp_bytes(fs, warnings)
            for sfx in ('.shx', '.dbf', '.prj', '.cpg'):
                sib = p.with_suffix(sfx)
                if sib.exists() and not overwrite:
                    raise VectorError(tr('Файл уже существует: {name} (подтвердите перезапись)', name=sib.name))
            if '.prj' not in parts and p.with_suffix('.prj').exists():
                p.with_suffix('.prj').unlink()           # старая CRS не должна «прилипнуть» к новым данным
            for sfx, data in parts.items():
                _atomic_write_bytes(p.with_suffix(sfx), data)
        elif ext == '.gpkg':
            tmp = p.with_name(p.name + '.tmp')
            if tmp.exists():
                tmp.unlink()
            try:
                _gpkg_write(tmp, fs, warnings)
                os.replace(tmp, p)
            finally:
                if tmp.exists():
                    tmp.unlink()
        else:
            raise VectorError(tr('Запись в формат {ext} не поддерживается', ext=ext or tr('(без расширения)')))
    except OSError as exc:
        raise VectorError(tr('Не удалось записать {name}: {exc}', name=p.name, exc=exc)) from exc
    except (GeoError, ValueError, sqlite3.Error) as exc:
        if isinstance(exc, VectorError):
            raise
        raise VectorError(tr('Не удалось записать {name}: {exc}', name=p.name, exc=exc)) from exc
    return list(dict.fromkeys(warnings))


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def describe_source(path: str | Path) -> dict:
    """Сведения для каталога источников. Никогда не бросает исключений: ошибки — в поле ``errors``."""
    p = Path(path)
    info: dict = {'path': str(p), 'name': p.name, 'type': None, 'format': None, 'size': None, 'sha256': None,
                  'crs': None, 'extent': None, 'nodata': None, 'modified': None, 'attributes': [],
                  'features': None, 'width': None, 'height': None, 'bands': None, 'warnings': [], 'errors': []}
    try:
        if not p.is_file():
            info['errors'].append(tr('Файл не найден'))
            return info
        st = p.stat()
        info['size'] = st.st_size
        info['modified'] = datetime.datetime.fromtimestamp(st.st_mtime).strftime('%Y-%m-%dT%H:%M:%S')
        info['sha256'] = _sha256(p)
        ext = p.suffix.lower()
        from .io_raster import RASTER_EXTENSIONS
        if ext in RASTER_EXTENSIONS:
            info['type'] = 'raster'
            info['format'] = ext.lstrip('.').upper()
            _describe_raster(p, info)
        elif ext in VECTOR_FORMATS:
            info['type'] = 'vector'
            info['format'] = VECTOR_FORMATS[ext]
            fs = load_vector(p, strict=False)
            info['crs'] = fs.crs
            info['extent'] = list(fs.bounds()) if fs.bounds() else None
            info['features'] = len(fs.features)
            info['attributes'] = fs.attribute_names()
            info['warnings'] = list(fs.issues)
        else:
            info['errors'].append(tr('Неподдерживаемый формат: {ext}', ext=ext or tr('(без расширения)')))
    except Exception as exc:  # noqa: BLE001 — каталог показывает ошибку, а не падает
        info['errors'].append(str(exc) or type(exc).__name__)
    return info


def _describe_raster(p: Path, info: dict) -> None:
    from .io_raster import _TAG_NODATA, _georef_from_tags, raster_info
    meta = raster_info(p)
    info.update(width=meta['width'], height=meta['height'], bands=meta['bands'])
    if p.suffix.lower() in ('.tif', '.tiff'):
        import tifffile
        with tifffile.TiffFile(p) as tf:
            page = tf.pages[0]
            geo, notes = _georef_from_tags(page.tags, int(page.imagewidth), int(page.imagelength))
            info['warnings'].extend(notes)
            if _TAG_NODATA in page.tags:
                try:
                    info['nodata'] = float(str(page.tags[_TAG_NODATA].value).strip('\x00 '))
                except ValueError:
                    info['warnings'].append(tr('Значение NoData не распознано'))
        if geo is not None:
            info['crs'] = geo.crs
            info['extent'] = list(geo.bounds(meta['width'], meta['height']))
    if info['crs'] is None:
        info['warnings'].append(tr('Растр без геопривязки: измерения только в пикселях'))
