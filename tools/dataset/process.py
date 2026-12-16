"""Обработка исходных файлов Cartalyze Research Dataset 1.0 -> processed/ (идемпотентно).

Запуск в окружении приложения (numpy, opencv, pyproj, shapely, tifffile):
    python tools/dataset/process.py [--root DIR] [--only PRODUCT[,PRODUCT...]] [--force]

Продукты (см. PRODUCTS ниже):
* usgs_*      — лист USGS HTMC: декодирование JPEG-in-TIFF (OpenCV/libtiff), перепроецирование из
                пользовательской проекции листа (TM/поликоническая, NAD27) в NAD27 / UTM (EPSG:267xx)
                на общую для района сетку 2,5 м, маска вне рамки листа (NoData = 0, значения
                изображения приведены к ≥ 1), GeoTIFF DEFLATE с кодом EPSG — читается Cartalyze.
* dem_*       — Copernicus DEM GLO-30: декодирование (predictor 3) во вспомогательном окружении
                venv_data (tifffile + imagecodecs), вырезка по району (EPSG:4326) и пересчёт на сетку
                карт района (EPSG:267xx, 30 м) с преобразованием датума WGS 84 -> NAD27 (pyproj).
* s2_*        — Sentinel-2 L2A: окно 4 канала (как загружено) и RGB uint8 с растяжкой 1–99 %.
* osm_*       — Overpass JSON -> GeoJSON (EPSG:4326).
* ne_*        — Natural Earth: Shapefile (чтение — cartalyze.io_adapters) -> GeoJSON, обрезка по региону.
Журнал обработки — processed/processing_log.json (параметры, версии библиотек, операции pyproj).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (DATA_VENV_PYTHON, DEFAULT_ROOT, geokeys_dict, page_affine, read_json,  # noqa: E402
                    sha256_file, usgs_proj4, utc_now, write_geotiff, write_json)
from sources import AREAS, SOURCES, by_id  # noqa: E402

MAP_RES = 2.5        # м, общая сетка листов района
DEM_RES = 30.0       # м, DEM на сетке района
NE_REGION = (-125.0, 31.0, -108.0, 38.0)   # юго-запад США: оба района с запасом


# --------------------------------------------------------------------------- сетки
def area_grid(area_key: str, res: float) -> dict:
    """Сетка в NAD27 / UTM, охватывающая рамку квадрангла (с привязкой к кратным res)."""
    from pyproj import Transformer
    a = AREAS[area_key]
    t = Transformer.from_crs('EPSG:4267', f'EPSG:{a["epsg_utm_nad27"]}', always_xy=True)
    ring = neatline_lonlat(area_key)
    x, y = t.transform(ring[:, 0], ring[:, 1])
    x0, x1 = np.floor(x.min() / res) * res, np.ceil(x.max() / res) * res
    y0, y1 = np.floor(y.min() / res) * res, np.ceil(y.max() / res) * res
    return {'epsg': a['epsg_utm_nad27'], 'res': res, 'x0': float(x0), 'y1': float(y1),
            'width': int(round((x1 - x0) / res)), 'height': int(round((y1 - y0) / res)),
            'transform': (res, 0.0, float(x0), 0.0, -res, float(y1))}


def neatline_lonlat(area_key: str, n: int = 64) -> np.ndarray:
    w, s, e, nn = AREAS[area_key]['bbox_nad27']
    t = np.linspace(0, 1, n, endpoint=False)
    edges = [np.c_[w + (e - w) * t, np.full(n, nn)], np.c_[np.full(n, e), nn - (nn - s) * t],
             np.c_[e - (e - w) * t, np.full(n, s)], np.c_[np.full(n, w), s + (nn - s) * t]]
    return np.vstack(edges)


def _coarse_map(grid: dict, fn, step: int = 8) -> tuple[np.ndarray, np.ndarray]:
    """Вычислить fn(X, Y)->(col, row) в узлах через step пикселей и интерполировать (cv2.remap)."""
    import cv2
    w, h, res = grid['width'], grid['height'], grid['res']
    cs = np.arange(0, w + step, step, dtype=np.float64)
    rs = np.arange(0, h + step, step, dtype=np.float64)
    cc, rr = np.meshgrid(cs, rs)
    X = grid['x0'] + (cc + 0.5) * res
    Y = grid['y1'] - (rr + 0.5) * res
    mx, my = fn(X.ravel(), Y.ravel())
    mx = mx.reshape(cc.shape).astype(np.float32)
    my = my.reshape(cc.shape).astype(np.float32)
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32) / step, np.arange(h, dtype=np.float32) / step)
    full_x = cv2.remap(mx, gx, gy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    full_y = cv2.remap(my, gx, gy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return full_x, full_y


def _neatline_mask(area_key: str, grid: dict) -> np.ndarray:
    import cv2
    from pyproj import Transformer
    t = Transformer.from_crs('EPSG:4267', f'EPSG:{grid["epsg"]}', always_xy=True)
    ring = neatline_lonlat(area_key, 256)
    x, y = t.transform(ring[:, 0], ring[:, 1])
    px = (np.asarray(x) - grid['x0']) / grid['res'] - 0.5
    py = (grid['y1'] - np.asarray(y)) / grid['res'] - 0.5
    mask = np.zeros((grid['height'], grid['width']), np.uint8)
    pts = np.round(np.c_[px, py] * 16).astype(np.int32)  # субпиксельная точность (shift=4)
    cv2.fillPoly(mask, [pts], 1, lineType=cv2.LINE_8, shift=4)
    return mask.astype(bool)


# --------------------------------------------------------------------------- USGS
def process_usgs(src: dict, root: Path, out: Path) -> dict:
    import cv2
    import tifffile
    from pyproj import Transformer
    raw = root / src['raw']
    with tifffile.TiffFile(raw) as tf:
        page = tf.pages[0]
        gk = geokeys_dict(page)
        aff = page_affine(page)
        src_shape = (int(page.imagelength), int(page.imagewidth))
        compression = page.compression.name
    proj = usgs_proj4(gk)
    bgr = cv2.imread(str(raw), cv2.IMREAD_COLOR)
    if bgr is None or bgr.shape[:2] != src_shape:
        raise RuntimeError(f'OpenCV не прочитал {raw.name}')
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    del bgr
    a, b, c, d, e, f = aff
    if abs(b) > 1e-12 or abs(d) > 1e-12:
        raise RuntimeError('Поворот в привязке листа не поддерживается')
    grid = area_grid(src['area'], MAP_RES)
    zone = AREAS[src['area']]['utm_zone']
    # NAD27 / UTM -> проекция листа (оба на эллипсоиде Clarke 1866, без смены датума)
    t = Transformer.from_crs(f'+proj=utm +zone={zone} +ellps=clrk66 +units=m +no_defs', proj, always_xy=True)

    def fn(X, Y):
        sx, sy = t.transform(X, Y)
        return (np.asarray(sx) - c) / a - 0.5, (np.asarray(sy) - f) / e - 0.5

    mx, my = _coarse_map(grid, fn)
    np.maximum(rgb, 1, out=rgb)                        # 0 зарезервирован под NoData
    warped = cv2.remap(rgb, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    mask = _neatline_mask(src['area'], grid)
    warped[~mask] = 0
    write_geotiff(out, warped, grid['transform'], grid['epsg'], nodata=0)
    return {'steps': [
        f'декодирование JPEG-in-TIFF ({compression}, YCbCr) через OpenCV {cv2.__version__} (libtiff)',
        f'исходная CRS листа (GeoKeys, CRS 32767 user-defined): {proj}',
        f'исходная привязка (угол пикселя): {list(aff)}; размер {src_shape[1]}x{src_shape[0]}',
        f'перепроецирование в EPSG:{grid["epsg"]} (NAD27 / UTM {zone}N), шаг {MAP_RES} м, '
        'билинейная интерполяция (cv2.remap; координаты в узлах через 8 пикс. pyproj, между узлами — билинейно)',
        'значения 0 заменены на 1; пиксели вне рамки листа (7,5′ в NAD27) и вне скана = 0 (NoData)',
        'запись GeoTIFF: PixelScale+Tiepoint, GeoKeys EPSG, GDAL_NODATA=0, DEFLATE, тайлы 512'],
        'grid': grid, 'source_proj4': proj, 'source_size': [src_shape[1], src_shape[0]]}


# --------------------------------------------------------------------------- DEM
def datum_transformer(root: Path, src: str, dst: str):
    """Явный выбор лучшей операции pyproj (с сеткой NADCON us_noaa_conus.tif из raw/proj_grids)."""
    import pyproj
    from pyproj.transformer import TransformerGroup
    grids = root / 'raw' / 'proj_grids'
    if grids.is_dir() and str(grids) not in pyproj.datadir.get_user_data_dir() and             str(grids) not in pyproj.datadir.get_data_dir():
        pyproj.datadir.append_data_dir(str(grids))
    g = TransformerGroup(src, dst, always_xy=True)
    if not g.transformers:
        raise RuntimeError(f'Нет доступной операции {src} -> {dst}')
    return g.transformers[0]


def _decode_with_data_venv(raw: Path, tmp: Path) -> tuple[np.ndarray, dict]:
    out = tmp / 'dem.npy'
    cmd = [str(DATA_VENV_PYTHON), '-I', str(HERE / 'decode_tiff.py'), str(raw), str(out)]
    subprocess.run(cmd, check=True)
    meta = json.loads(Path(str(out) + '.json').read_text(encoding='utf-8'))
    return np.load(out), meta


def process_dem(src: dict, root: Path, out_ll: Path, out_utm: Path) -> dict:
    import cv2
    from pyproj import Transformer
    raw = root / src['raw']
    with tempfile.TemporaryDirectory() as td:
        dem, meta = _decode_with_data_venv(raw, Path(td))
    tags = meta['tags']
    sx, sy = tags['33550'][:2]
    _, _, _, tx, ty, _ = tags['33922'][:6]
    keys = tags['34735']
    raster_type = 1
    for i in range(4, 4 + 4 * keys[3], 4):
        if keys[i] == 1025:
            raster_type = keys[i + 3]
    # PixelIsPoint (2): тайпойнт — центр пикселя; переводим в угол
    cx0 = tx - (0.5 * sx if raster_type == 2 else 0.0)
    cy0 = ty + (0.5 * sy if raster_type == 2 else 0.0)
    area = AREAS[src['area']]
    w, s, e, n = area['bbox_nad27']
    m = 0.02
    c0 = int(np.floor((w - m - cx0) / sx))
    c1 = int(np.ceil((e + m - cx0) / sx))
    r0 = int(np.floor((cy0 - (n + m)) / sy))
    r1 = int(np.ceil((cy0 - (s - m)) / sy))
    c0, r0, c1, r1 = max(c0, 0), max(r0, 0), min(c1, dem.shape[1]), min(r1, dem.shape[0])
    crop = np.ascontiguousarray(dem[r0:r1, c0:c1].astype(np.float32))
    t_ll = (sx, 0.0, cx0 + c0 * sx, 0.0, -sy, cy0 - r0 * sy)
    write_geotiff(out_ll, crop, t_ll, 4326, geographic=True)
    # пересчёт на сетку района (NAD27 / UTM), 30 м
    grid = area_grid(src['area'], DEM_RES)
    t = datum_transformer(root, f'EPSG:{grid["epsg"]}', 'EPSG:4326')

    def fn(X, Y):
        lon, lat = t.transform(X, Y)
        return (np.asarray(lon) - t_ll[2]) / sx - 0.5, (t_ll[5] - np.asarray(lat)) / sy - 0.5

    mx, my = _coarse_map(grid, fn, step=4)
    op_desc = f'{t.description} (точность по EPSG: {t.accuracy} м)'
    # граница = NaN: билинейная интерполяция у края покрытия даёт NaN, а не смесь высот с -9999
    utm = cv2.remap(crop, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=float('nan'))
    utm = np.where(np.isfinite(utm), utm, -9999.0)
    write_geotiff(out_utm, utm.astype(np.float32), grid['transform'], grid['epsg'], nodata=-9999)
    return {'steps': [
        f'декодирование COG (DEFLATE, predictor 3) в venv_data (tifffile+imagecodecs), тип растра GTRasterType={raster_type}'
        + (' (PixelIsPoint: привязка сдвинута на ½ пикселя к углу)' if raster_type == 2 else ''),
        f'вырезка EPSG:4326 по рамке района ± {m}°: строки {r0}:{r1}, столбцы {c0}:{c1}; float32, без NoData',
        f'пересчёт на сетку EPSG:{grid["epsg"]} шаг {DEM_RES} м, билинейно; операция pyproj: {op_desc}',
        'запись GeoTIFF DEFLATE (UTM-версия: NoData = -9999 вне покрытия; пиксели, интерполируемые с участием области вне покрытия, — тоже NoData)'],
        'grid': grid, 'pyproj_operation': op_desc,
        'nodata_fraction_utm': float((utm == -9999).mean()),
        'pyproj_accuracy_m': getattr(t, 'accuracy', None)}


# --------------------------------------------------------------------------- Sentinel-2
def process_s2(src: dict, root: Path, out_rgb: Path) -> dict:
    import tifffile
    raw = root / src['raw']
    with tifffile.TiffFile(raw) as tf:
        page = tf.pages[0]
        arr = page.asarray()
        aff = page_affine(page)
    valid = (arr != 0).all(axis=2)
    rgb = np.zeros(arr.shape[:2] + (3,), np.uint8)
    lims = {}
    for i, bi in enumerate((2, 1, 0)):   # B04, B03, B02
        band = arr[:, :, bi].astype(np.float32)
        lo, hi = np.percentile(band[valid], [1, 99])
        lims[['red', 'green', 'blue'][i]] = [float(lo), float(hi)]
        rgb[:, :, i] = np.clip((band - lo) / max(hi - lo, 1) * 254 + 1, 1, 255).astype(np.uint8)
    rgb[~valid] = 0
    write_geotiff(out_rgb, rgb, aff, AREAS[src['area']]['epsg_utm_wgs84'], nodata=0)
    return {'steps': ['истинные цвета: B04/B03/B02, линейная растяжка 1–99 перцентиль на канал -> 1..255',
                      'NoData = 0 (пиксели, где хотя бы один канал = 0)', 'GeoTIFF DEFLATE, EPSG:32612'],
            'stretch_dn': lims, 'valid_fraction': float(valid.mean())}


# --------------------------------------------------------------------------- OSM
def overpass_to_geojson(raw: Path, layer: str) -> dict:
    from shapely.geometry import LineString, MultiPolygon, Point, Polygon, mapping
    from shapely.ops import polygonize, unary_union
    data = json.loads(raw.read_text(encoding='utf-8'))
    feats = []
    area_layers = {'water', 'buildings'}
    for el in data['elements']:
        tags = el.get('tags', {})
        geom = None
        if el['type'] == 'node' and 'lat' in el:
            geom = Point(el['lon'], el['lat'])
        elif el['type'] == 'way' and el.get('geometry'):
            pts = [(p['lon'], p['lat']) for p in el['geometry']]
            closed = len(pts) >= 4 and pts[0] == pts[-1]
            is_area = closed and (layer in area_layers and 'waterway' not in tags or tags.get('area') == 'yes')
            if layer == 'water' and 'waterway' in tags and tags['waterway'] in ('riverbank', 'dock'):
                is_area = closed
            geom = Polygon(pts) if is_area else (LineString(pts) if len(pts) >= 2 else None)
        elif el['type'] == 'relation':
            lines = []
            for mem in el.get('members', []):
                if mem.get('type') == 'way' and mem.get('geometry') and mem.get('role', 'outer') in ('outer', ''):
                    lines.append(LineString([(p['lon'], p['lat']) for p in mem['geometry']]))
            polys = list(polygonize(unary_union(lines))) if lines else []
            if polys:
                geom = MultiPolygon(polys) if len(polys) > 1 else polys[0]
        if geom is None or geom.is_empty:
            continue
        if not geom.is_valid:
            geom = geom.buffer(0)
            if geom.is_empty:
                continue
        props = {'osm_id': f'{el["type"]}/{el["id"]}'}
        for k in ('name', 'highway', 'building', 'natural', 'water', 'waterway', 'landuse', 'ref', 'surface',
                  'start_date', 'building:levels'):
            if k in tags:
                props[k] = tags[k]
        feats.append({'type': 'Feature', 'id': props['osm_id'], 'properties': props, 'geometry': mapping(geom)})
    return {'type': 'FeatureCollection', 'features': feats,
            'osm_base': data.get('osm3s', {}).get('timestamp_osm_base'),
            'attribution': '© OpenStreetMap contributors, ODbL 1.0'}


# --------------------------------------------------------------------------- Natural Earth
def process_ne(src: dict, root: Path, out: Path) -> dict:
    from shapely.geometry import box, mapping
    sys.path.insert(0, str(HERE.parent.parent))       # корень репозитория: cartalyze.io_adapters
    from cartalyze.io_adapters import load_shapefile
    raw = root / src['raw']
    region = box(*NE_REGION)
    with tempfile.TemporaryDirectory() as td:
        with zipfile.ZipFile(raw) as z:
            names = [nm for nm in z.namelist() if not nm.endswith('/') and '..' not in nm and not nm.startswith('/')]
            z.extractall(td, members=names)
        shp = next(Path(td).rglob('*.shp'))
        fs = load_shapefile(shp, crs='EPSG:4326', strict=False)
    feats = []
    for i, ft in enumerate(fs.features):
        g = ft.geometry
        if g is None or g.is_empty or not g.intersects(region):
            continue
        g = g.intersection(region)
        if g.is_empty:
            continue
        props = {k: v for k, v in (ft.properties or {}).items()
                 if isinstance(v, (str, int, float, bool)) or v is None}
        props = {k: (None if isinstance(v, float) and not np.isfinite(v) else v) for k, v in props.items()}
        feats.append({'type': 'Feature', 'id': i, 'properties': props, 'geometry': mapping(g)})
    write_json(out, {'type': 'FeatureCollection', 'features': feats,
                     'attribution': 'Made with Natural Earth (public domain)'})
    return {'steps': [f'распаковка ZIP, чтение Shapefile через cartalyze.io_adapters.load_shapefile (CRS EPSG:4326)',
                      f'обрезка по прямоугольнику {list(NE_REGION)} (lon/lat), запись GeoJSON'],
            'features': len(feats), 'features_total': len(fs.features)}


# --------------------------------------------------------------------------- реестр продуктов
def products() -> list[dict]:
    out = []
    for s in SOURCES:
        if s['id'].startswith('usgs_'):
            out.append({'id': s['id'] + '_utm', 'from': [s['id']], 'kind': 'raster',
                        'path': f'processed/{s["area"]}/{s["id"]}_nad27utm_2p5m.tif', 'fn': 'usgs'})
        elif s['id'].startswith('commons_'):
            out.append({'id': s['id'] + '_scan', 'from': [s['id']], 'kind': 'raster', 'path': s['raw'],
                        'fn': 'identity'})
        elif s['id'].startswith('copdem_'):
            out.append({'id': 'dem_tempe_wgs84', 'from': [s['id']], 'kind': 'raster',
                        'path': 'processed/tempe/copdem_glo30_tempe_wgs84.tif', 'fn': 'dem'})
            out.append({'id': 'dem_tempe_utm30', 'from': [s['id']], 'kind': 'raster',
                        'path': 'processed/tempe/copdem_glo30_tempe_nad27utm_30m.tif', 'fn': 'dem'})
        elif s['id'].startswith('s2_'):
            out.append({'id': s['id'] + '_4band', 'from': [s['id']], 'kind': 'raster', 'path': s['raw'],
                        'fn': 'identity'})
            out.append({'id': s['id'] + '_rgb', 'from': [s['id']], 'kind': 'raster',
                        'path': f'processed/{s["area"]}/{s["id"]}_rgb_wgs84utm_10m.tif', 'fn': 's2'})
        elif s['id'].startswith('osm_'):
            out.append({'id': s['id'], 'from': [s['id']], 'kind': 'vector',
                        'path': f'processed/{s["area"]}/{s["id"]}.geojson', 'fn': 'osm'})
        elif s['id'].startswith('ne_'):
            out.append({'id': s['id'], 'from': [s['id']], 'kind': 'vector',
                        'path': f'processed/context/{s["id"]}_southwest_us.geojson', 'fn': 'ne'})
    return out


def run_product(p: dict, root: Path, log: dict) -> dict:
    src = by_id(p['from'][0])
    out = root / p['path']
    out.parent.mkdir(parents=True, exist_ok=True)
    if p['fn'] == 'identity':
        return {'steps': ['без изменений: используется исходный файл']}
    if p['fn'] == 'usgs':
        return process_usgs(src, root, out)
    if p['fn'] == 'dem':
        ll = root / 'processed/tempe/copdem_glo30_tempe_wgs84.tif'
        utm = root / 'processed/tempe/copdem_glo30_tempe_nad27utm_30m.tif'
        if p['id'] == 'dem_tempe_utm30' and 'dem_tempe_wgs84' in log and utm.is_file():
            return log['dem_tempe_wgs84']
        return process_dem(src, root, ll, utm)
    if p['fn'] == 's2':
        return process_s2(src, root, out)
    if p['fn'] == 'osm':
        gj = overpass_to_geojson(root / src['raw'], src['layer'])
        write_json(out, gj)
        return {'steps': ['Overpass JSON (out geom) -> GeoJSON EPSG:4326 (shapely): узлы -> Point, '
                          'замкнутые линии зданий/водоёмов -> Polygon, прочие линии -> LineString, '
                          'мультиполигоны -> MultiPolygon (полигонизация внешних колец)', 'некорректные полигоны: buffer(0)'],
                'features': len(gj['features']), 'osm_base': gj['osm_base']}
    if p['fn'] == 'ne':
        return process_ne(src, root, out)
    raise ValueError(p['fn'])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', type=Path, default=DEFAULT_ROOT)
    ap.add_argument('--only', help='id продуктов через запятую')
    ap.add_argument('--force', action='store_true', help='пересоздать даже если исходник не менялся')
    a = ap.parse_args(argv)
    root = a.root
    log_path = root / 'processed' / 'processing_log.json'
    log = read_json(log_path, {}) or {}
    only = set(a.only.split(',')) if a.only else None
    failures = 0
    for p in products():
        if only and p['id'] not in only:
            continue
        raw_ok = all((root / by_id(i)['raw']).is_file() for i in p['from'])
        if not raw_ok:
            print(f'[{p["id"]}] пропуск: нет исходного файла (запустите fetch.py)')
            failures += 1
            continue
        src_sha = {i: sha256_file(root / by_id(i)['raw']) for i in p['from']}
        prev = log.get(p['id'], {})
        out = root / p['path']
        if not a.force and out.is_file() and prev.get('source_sha256') == src_sha and \
                prev.get('sha256') == sha256_file(out):
            print(f'[{p["id"]}] актуален')
            continue
        print(f'[{p["id"]}] обработка…')
        try:
            info = run_product(p, root, log)
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f'  ОШИБКА: {type(exc).__name__}: {exc}')
            continue
        info = dict(info)
        info.update({'processed': utc_now(), 'source_sha256': src_sha, 'sha256': sha256_file(out),
                     'path': p['path'], 'script': 'tools/dataset/process.py'})
        log[p['id']] = info
        write_json(log_path, log)
        print(f'  -> {p["path"]} ({out.stat().st_size / 1e6:.1f} МБ)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
