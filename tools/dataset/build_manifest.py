"""Сборка и проверка MANIFEST.json, PROVENANCE.md, LICENSES.md, SHA256SUMS.txt набора данных.

    python tools/dataset/build_manifest.py [--root DIR]            # собрать (после fetch.py и process.py)
    python tools/dataset/build_manifest.py [--root DIR] --verify   # сверить SHA-256 всех файлов с MANIFEST.json

Сведения берутся из sources.py (издатель, лицензия, атрибуция, условия распространения),
raw/fetch_log.json (дата загрузки, URL, байтовые диапазоны), processed/processing_log.json (шаги обработки)
и из самих файлов (размер, SHA-256, CRS, разрешение, охват).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import DEFAULT_ROOT, geokeys_dict, page_affine, read_json, sha256_file, utc_now, write_json  # noqa: E402
from process import products  # noqa: E402
from sources import AREAS, SOURCES, by_id, overpass_query  # noqa: E402

DATASET = 'Cartalyze Research Dataset 1.0'
REDIST_RU = {'allowed': 'можно включать в пакет поставки',
             'allowed_with_conditions': 'можно включать в пакет поставки при соблюдении условий лицензии',
             'reference_only': 'только ссылка на источник (не включать в пакет)'}


def raster_info(path: Path) -> dict:
    info: dict = {'format': path.suffix.lower().lstrip('.')}
    if path.suffix.lower() in ('.tif', '.tiff'):
        import tifffile
        from pyproj import CRS, Transformer
        with tifffile.TiffFile(path) as tf:
            p = tf.pages[0]
            info.update({'width': int(p.imagewidth), 'height': int(p.imagelength), 'bands': int(p.samplesperpixel),
                         'dtype': str(p.dtype), 'compression': p.compression.name})
            if 33922 in p.tags or 34264 in p.tags:
                a, b, c, d, e, f = page_affine(p)
                gk = geokeys_dict(p) if 34735 in p.tags else {}
                epsg = gk.get(3072) if gk.get(3072) not in (None, 32767) else gk.get(2048)
                if gk.get(1025) == 2:
                    c, f = c - a / 2, f - e / 2      # PixelIsPoint -> угол
                w, h = info['width'], info['height']
                xs, ys = [c, c + a * w], [f, f + e * h]
                info.update({'crs': f'EPSG:{epsg}' if epsg and epsg != 32767 else 'user-defined (GeoKey 32767)',
                             'resolution': [abs(a), abs(e)],
                             'bbox_native': [min(xs), min(ys), max(xs), max(ys)]})
                if epsg and epsg != 32767:
                    crs = CRS.from_epsg(epsg)
                    info['resolution_unit'] = 'degree' if crs.is_geographic else 'metre'
                    if not crs.is_geographic:
                        t = Transformer.from_crs(crs, 'EPSG:4326', always_xy=True)
                        lon, lat = t.transform([xs[0], xs[1], xs[0], xs[1]], [ys[0], ys[0], ys[1], ys[1]])
                        info['bbox_lonlat_approx'] = [min(lon), min(lat), max(lon), max(lat)]
                    else:
                        info['bbox_lonlat_approx'] = info['bbox_native']
            if 42113 in p.tags:
                info['nodata'] = str(p.tags[42113].value).strip('\x00 ')
    else:
        from PIL import Image
        with Image.open(path) as im:
            info.update({'width': im.width, 'height': im.height, 'bands': len(im.getbands()), 'dtype': 'uint8',
                         'crs': None, 'georeferenced': False})
    return info


def vector_info(path: Path) -> dict:
    gj = json.loads(path.read_text(encoding='utf-8'))
    xs, ys, kinds = [], [], {}

    def walk(c):
        if isinstance(c, (list, tuple)) and c and isinstance(c[0], (int, float)):
            xs.append(c[0])
            ys.append(c[1])
        elif isinstance(c, (list, tuple)):
            for v in c:
                walk(v)
    for ft in gj['features']:
        g = ft.get('geometry') or {}
        kinds[g.get('type')] = kinds.get(g.get('type'), 0) + 1
        walk(g.get('coordinates', []))
    return {'format': 'geojson', 'crs': 'EPSG:4326', 'features': len(gj['features']), 'geometry_types': kinds,
            'bbox_lonlat': [min(xs), min(ys), max(xs), max(ys)] if xs else None,
            'osm_base': gj.get('osm_base')}


def build(root: Path) -> dict:
    flog = read_json(root / 'raw' / 'fetch_log.json', {}) or {}
    plog = read_json(root / 'processed' / 'processing_log.json', {}) or {}
    srcs = []
    for s in SOURCES:
        raw = root / s['raw']
        if not raw.is_file():
            print(f'  нет файла {s["raw"]} — источник пропущен')
            continue
        fl = flog.get(s['id'], {})
        entry = {k: v for k, v in s.items() if k not in ('raw',)}
        entry['raw'] = {'path': s['raw'], 'bytes': raw.stat().st_size, 'sha256': sha256_file(raw)}
        entry['retrieved_utc'] = fl.get('retrieved')
        if s['kind'] == 'overpass':
            entry['query'] = overpass_query(s['area'], s['layer'])
            entry['osm_base'] = fl.get('osm_base')
            entry['dynamic'] = True
        if s['kind'] == 's2_window':
            meta = read_json(raw.with_suffix('.fetch.json'), {}) or {}
            entry['stac_items'] = meta.get('items')
            entry['window_utm'] = meta.get('window_utm')
            entry['bytes_transferred'] = sum(e['bytes'] for e in meta.get('cog_reads', []))
            entry['cog_requests'] = sum(e['requests'] for e in meta.get('cog_reads', []))
            entry['cog_assets'] = [e['url'] for e in meta.get('cog_reads', [])]
        entry['redistribution_ru'] = REDIST_RU[s['redistribution']]
        srcs.append(entry)
    prods = []
    for p in products():
        path = root / p['path']
        if not path.is_file():
            continue
        src = by_id(p['from'][0])
        info = raster_info(path) if p['kind'] == 'raster' else vector_info(path)
        pl = plog.get(p['id'], {})
        prods.append({'id': p['id'], 'path': p['path'], 'kind': p['kind'], 'derived_from': p['from'],
                      'area': src['area'], 'map_date': src['map_date'], 'edition': src['edition'],
                      'bytes': path.stat().st_size, 'sha256': sha256_file(path), **info,
                      'processing': pl.get('steps', []), 'processed_utc': pl.get('processed'),
                      'license': src['license'], 'attribution': src['attribution'],
                      'redistribution': src['redistribution'],
                      'redistribution_ru': REDIST_RU[src['redistribution']]})
    anns = []
    for f in sorted((root / 'annotations').glob('*.json')):
        d = json.loads(f.read_text(encoding='utf-8'))
        anns.append({'path': f'annotations/{f.name}', 'bytes': f.stat().st_size, 'sha256': sha256_file(f),
                     'image': d.get('image'), 'points': len(d.get('points', [])), 'license': d.get('license')})
    return {'dataset': DATASET, 'format': 'cartalyze-research-dataset-manifest', 'version': 1,
            'created_utc': utc_now(), 'root': '.', 'areas': AREAS,
            'tools': ['tools/dataset/fetch.py', 'tools/dataset/process.py', 'tools/dataset/build_manifest.py',
                      'tools/dataset/decode_tiff.py (venv_data: tifffile+imagecodecs)'],
            'sources': srcs, 'products': prods, 'annotations': anns,
            'totals': {'sources_bytes': sum(s['raw']['bytes'] for s in srcs),
                       'products_bytes': sum(p['bytes'] for p in prods if not p['path'].startswith('raw/'))}}


def write_docs(root: Path, m: dict) -> None:
    L = [f'# PROVENANCE — {DATASET}', '',
         f'Сформировано `tools/dataset/build_manifest.py` {m["created_utc"]}. Машиночитаемая версия — `MANIFEST.json`.',
         'Время — UTC. Пути — относительно корня набора.', '', '## Исходные файлы (raw/)', '']
    for s in m['sources']:
        L += [f'### {s["id"]}', '',
              f'- Название: {s["title"]}', f'- Издатель: {s["publisher"]}',
              f'- Дата карты / снимка: {s["map_date"]}; издание: {s["edition"]}',
              f'- Источник: {s.get("url") or s.get("stac")}' + (f' (страница: {s["page"]})' if s.get('page') else ''),
              f'- Получено: {s.get("retrieved_utc")}', f'- Файл: `{s["raw"]["path"]}`, ' + f'{s["raw"]["bytes"]:,} байт'.replace(',', ' '),
              f'- SHA-256: `{s["raw"]["sha256"]}`', f'- Формат: {s["format"]}',
              f'- Лицензия: {s["license"]}', f'- Атрибуция: {s["attribution"]}',
              f'- Распространение: **{s["redistribution_ru"]}**']
        if s.get('query'):
            L.append(f'- Запрос Overpass: `{s["query"]}`; срез OSM: {s.get("osm_base")}')
        if s.get('stac_items'):
            L.append(f'- Сцены STAC: {", ".join(i["id"] + " (облачность " + format(i["cloud_cover"], ".2f") + " %)" for i in s["stac_items"])}; '
                     f'окно UTM {s.get("window_utm")}; передано {s.get("bytes_transferred", 0) / 1e6:.1f} МБ '
                     f'за {s.get("cog_requests")} HTTP Range-запросов')
        if s.get('notes'):
            L.append(f'- Примечание: {s["notes"]}')
        L.append('')
    L += ['## Производные файлы (processed/ и используемые как есть)', '']
    for p in m['products']:
        bbox = p.get('bbox_native') or p.get('bbox_lonlat')
        L += [f'### {p["id"]}', '', f'- Файл: `{p["path"]}`, ' + f'{p["bytes"]:,} байт'.replace(',', ' '),
              f'- SHA-256: `{p["sha256"]}`', f'- Из: {", ".join(p["derived_from"])}; дата: {p["map_date"]}',
              f'- Формат: {p.get("format")}' + (f', {p.get("width")}×{p.get("height")}×{p.get("bands")} {p.get("dtype")}'
                                                if p['kind'] == 'raster' else f', объектов: {p.get("features")}'),
              f'- CRS: {p.get("crs")}' + (f'; разрешение: {p["resolution"][0]:g} {p.get("resolution_unit", "")}'
                                         if p.get('resolution') else ''),
              f'- Охват: {[round(v, 6) for v in bbox] if bbox else "—"}' + (f'; NoData: {p["nodata"]}' if p.get('nodata') else ''),
              f'- Лицензия: {p["license"]}; распространение: **{p["redistribution_ru"]}**']
        if p['processing']:
            L.append('- Обработка:')
            L += [f'  {i + 1}. {st}' for i, st in enumerate(p['processing'])]
        L.append('')
    L += ['## Разметка (annotations/)', '']
    for a in m['annotations']:
        L.append(f'- `{a["path"]}` — опорные точки для `{a["image"]}` ({a["points"]} шт.), {a["license"]}, SHA-256 `{a["sha256"]}`')
    (root / 'PROVENANCE.md').write_text('\n'.join(L) + '\n', encoding='utf-8')

    groups: dict = {}
    for s in m['sources']:
        groups.setdefault((s['license'], s['attribution'], s['redistribution']), []).append(s['id'])
    T = [f'# LICENSES — {DATASET}', '',
         'Сводка условий распространения. Решение «можно включать в пакет поставки» означает, что лицензия источника '
         'разрешает воспроизведение и распространение копий; условия (атрибуция, share-alike) обязательны. '
         'Производные файлы наследуют условия исходных.', '',
         '| Источники | Лицензия | Распространение | Обязательная атрибуция |', '|---|---|---|---|']
    for (lic, attr, red), ids in groups.items():
        T.append(f'| {", ".join(ids)} | {lic} | {REDIST_RU[red]} | {attr} |')
    T += ['', '## Особые условия', '',
          '- **OpenStreetMap (ODbL 1.0)**: файлы `raw/osm/*`, `processed/*/osm_*.geojson` — распространять только под ODbL 1.0 '
          'с атрибуцией «© OpenStreetMap contributors»; изменённые/производные базы данных — под той же лицензией '
          '(share-alike). Результаты анализа (изображения, отчёты) — «Produced Work» с атрибуцией.',
          '- **Copernicus Sentinel-2**: «Contains modified Copernicus Sentinel data 2024»; использование и распространение '
          'свободны (Copernicus Sentinel Data Terms and Conditions).',
          '- **Copernicus DEM GLO-30 Public**: свободное использование и распространение при сохранении уведомления '
          '«© DLR e.V. 2010–2014 and © Airbus Defence and Space GmbH 2014–2018 provided under COPERNICUS by the European '
          'Union and ESA; all rights reserved». Перед публикацией сверить с актуальным текстом лицензии (registry.opendata.aws/copernicus-dem).',
          '- **USGS HTMC, NADCON, сканы USGS из PCL/Commons, Natural Earth**: общественное достояние; атрибуция желательна '
          '(в Commons указана как необязательная). Штампы и пометки на сканах (File Copy, Long Beach State College и др.) — '
          'часть исторического экземпляра, а не знак ограничения прав.',
          '- **Разметка `annotations/*`, скрипты `tools/dataset/*`**: создано в рамках Cartalyze; разметка — CC0 1.0.',
          '', '## Только по ссылке', '',
          'В версии 1.0 все включённые файлы допускают распространение. Источники, которые рассматривались, но не включены '
          '(David Rumsey Map Collection — CC BY-NC-SA; Library of Congress — сайт закрыт проверкой Cloudflare для '
          'автоматических клиентов), в набор не входят и могут быть указаны только ссылкой.', '']
    (root / 'LICENSES.md').write_text('\n'.join(T) + '\n', encoding='utf-8')
    sums = [f'{s["raw"]["sha256"]}  {s["raw"]["path"]}' for s in m['sources']]
    sums += [f'{p["sha256"]}  {p["path"]}' for p in m['products'] if not p['path'].startswith('raw/')]
    sums += [f'{a["sha256"]}  {a["path"]}' for a in m['annotations']]
    (root / 'SHA256SUMS.txt').write_text('\n'.join(sums) + '\n', encoding='utf-8')


def verify(root: Path) -> int:
    m = read_json(root / 'MANIFEST.json')
    if not m:
        print('MANIFEST.json не найден')
        return 1
    bad = 0
    items = [(s['raw']['path'], s['raw']['sha256'], s.get('dynamic')) for s in m['sources']]
    items += [(p['path'], p['sha256'], False) for p in m['products']]
    items += [(a['path'], a['sha256'], False) for a in m['annotations']]
    for path, digest, dyn in items:
        f = root / path
        if not f.is_file():
            print(f'НЕТ ФАЙЛА: {path}')
            bad += 1
        elif sha256_file(f) != digest:
            print(f'SHA-256 НЕ СОВПАДАЕТ: {path}' + (' (живой источник OSM — ожидаемо после обновления)' if dyn else ''))
            bad += 0 if dyn else 1
    print(f'Проверено файлов: {len(items)}; ошибок: {bad}')
    return 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', type=Path, default=DEFAULT_ROOT)
    ap.add_argument('--verify', action='store_true')
    a = ap.parse_args(argv)
    if a.verify:
        return verify(a.root)
    m = build(a.root)
    write_json(a.root / 'MANIFEST.json', m)
    write_docs(a.root, m)
    print(f'MANIFEST.json: источников {len(m["sources"])}, продуктов {len(m["products"])}, '
          f'разметки {len(m["annotations"])}; {m["totals"]}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
