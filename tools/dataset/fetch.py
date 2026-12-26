"""Загрузка исходных файлов Cartalyze Research Dataset 1.0 (идемпотентно, со сверкой SHA-256).

Запуск (окружение приложения, нужны numpy и tifffile):
    python tools/dataset/fetch.py [--root DIR] [--only ID[,ID...]] [--refresh-dynamic]

* Если в MANIFEST.json уже есть SHA-256 исходного файла, загруженный файл сверяется с ним.
  Для статичных источников (USGS, Commons, Natural Earth, Copernicus) несовпадение — ошибка.
* OSM (Overpass) — живые данные: существующий снимок не перезагружается без --refresh-dynamic;
  при перезагрузке контрольная сумма закономерно меняется и фиксируется заново.
* Запросы последовательные, с паузой; User-Agent нейтральный, без личных данных.
* Журнал загрузки (время, URL, байтовые диапазоны COG) — raw/fetch_log.json.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    DEFAULT_ROOT,
    RangeFile,
    download,
    http_bytes,
    http_json,
    read_json,
    sha256_file,
    utc_now,
    write_geotiff,
    write_json,
)
from sources import AREAS, SOURCES, overpass_query  # noqa: E402


def manifest_raw_sha(root: Path) -> dict:
    m = read_json(root / 'MANIFEST.json', {}) or {}
    return {it['id']: it.get('raw', {}).get('sha256') for it in m.get('sources', [])}


def fetch_overpass(src: dict, dest: Path, refresh: bool) -> dict:
    if dest.is_file() and not refresh:
        return {'path': str(dest), 'sha256': sha256_file(dest), 'skipped': True}
    q = overpass_query(src['area'], src['layer'])
    body = http_bytes(src['url'], data=urllib.parse.urlencode({'data': q}).encode(),
                      headers={'Content-Type': 'application/x-www-form-urlencoded'}, timeout=300)
    data = json.loads(body)
    if 'elements' not in data:
        raise RuntimeError(f'Overpass: неожиданный ответ для {src["id"]}')
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(body)
    time.sleep(5)  # Overpass: не более одного запроса одновременно, с паузой
    return {'path': str(dest), 'sha256': sha256_file(dest), 'skipped': False, 'query': q,
            'osm_base': data.get('osm3s', {}).get('timestamp_osm_base'), 'elements': len(data['elements'])}


def _window_bbox_utm(area: dict, margin_m: float = 250.0) -> tuple[float, float, float, float]:
    from pyproj import Transformer
    t = Transformer.from_crs('EPSG:4267', f'EPSG:{area["epsg_utm_wgs84"]}', always_xy=True)
    w, s, e, n = area['bbox_nad27']
    xs, ys = [], []
    for lon in (w, (w + e) / 2, e):
        for lat in (s, (s + n) / 2, n):
            x, y = t.transform(lon, lat)
            xs.append(x)
            ys.append(y)
    return min(xs) - margin_m, min(ys) - margin_m, max(xs) + margin_m, max(ys) + margin_m


def _read_cog_window(url: str, x0: float, y0: float, x1: float, y1: float, log: list):
    """Прочитать окно [x0,x1]x[y0,y1] (м) из COG по HTTP Range; вернуть (массив, origin_x, origin_y, res)."""
    import numpy as np
    import tifffile
    rf = RangeFile(url)
    with tifffile.TiffFile(rf) as tf:
        page = tf.pages[0]
        sx = page.tags[33550].value[0]
        _, _, _, ox, oy, _ = page.tags[33922].value[:6]
        c0, c1 = int(np.floor((x0 - ox) / sx)), int(np.ceil((x1 - ox) / sx))
        r0, r1 = int(np.floor((oy - y1) / sx)), int(np.ceil((oy - y0) / sx))
        c0, r0 = max(c0, 0), max(r0, 0)
        c1, r1 = min(c1, page.imagewidth), min(r1, page.imagelength)
        out = np.zeros((max(r1 - r0, 0), max(c1 - c0, 0)), page.dtype)
        tw, th = page.tilewidth, page.tilelength
        ntx = (page.imagewidth + tw - 1) // tw
        fh = tf.filehandle
        for ty in range(r0 // th, (r1 - 1) // th + 1 if r1 > r0 else 0):
            for tx in range(c0 // tw, (c1 - 1) // tw + 1 if c1 > c0 else 0):
                idx = ty * ntx + tx
                fh.seek(page.dataoffsets[idx])
                data = fh.read(page.databytecounts[idx])
                tile = page.decode(data, idx)[0].reshape(th, tw)
                ys0, xs0 = ty * th, tx * tw
                a0, a1 = max(r0, ys0), min(r1, ys0 + th)
                b0, b1 = max(c0, xs0), min(c1, xs0 + tw)
                out[a0 - r0:a1 - r0, b0 - c0:b1 - c0] = tile[a0 - ys0:a1 - ys0, b0 - xs0:b1 - xs0]
    log.append({'url': url, 'requests': rf.requests, 'bytes': rf.bytes_read, 'ranges': rf.ranges})
    return out, ox + c0 * sx, oy - r0 * sx, sx


def fetch_s2_window(src: dict, dest: Path, root: Path) -> dict:
    import numpy as np
    if dest.is_file():
        return {'path': str(dest), 'sha256': sha256_file(dest), 'skipped': True}
    area = AREAS[src['area']]
    x0, y0, x1, y1 = _window_bbox_utm(area)
    res = 10.0
    x0, y0 = np.floor(x0 / res) * res, np.floor(y0 / res) * res
    x1, y1 = np.ceil(x1 / res) * res, np.ceil(y1 / res) * res
    w, h = int(round((x1 - x0) / res)), int(round((y1 - y0) / res))
    stack = np.zeros((h, w, len(src['bands'])), np.uint16)
    log, items_meta = [], []
    for item_id in src['items']:
        item = http_json(f'{src["stac"]}/collections/{src["collection"]}/items/{item_id}')
        epsg = item['properties'].get('proj:epsg') or int(str(item['properties'].get('proj:code', '0')).split(':')[-1])
        if epsg != area['epsg_utm_wgs84']:
            raise RuntimeError(f'{item_id}: CRS EPSG:{epsg}, ожидалась EPSG:{area["epsg_utm_wgs84"]}')
        items_meta.append({'id': item_id, 'datetime': item['properties']['datetime'],
                           'cloud_cover': item['properties'].get('eo:cloud_cover'),
                           'self': f'{src["stac"]}/collections/{src["collection"]}/items/{item_id}'})
        for bi, (key, _band) in enumerate(src["bands"].items()):
            href = item['assets'][key]['href']
            arr, ox, oy, sx = _read_cog_window(href, x0, y0, x1, y1, log)
            if arr.size == 0:
                continue
            if abs(sx - res) > 1e-9:
                raise RuntimeError(f'{href}: разрешение {sx} м, ожидалось {res}')
            c, r = int(round((ox - x0) / res)), int(round((y1 - oy) / res))
            sub = stack[r:r + arr.shape[0], c:c + arr.shape[1], bi]
            hh, ww = sub.shape
            part = arr[:hh, :ww]
            # мозаика: заполняем только пустые (0 = NoData в L2A) пиксели
            np.copyto(sub, part, where=(sub == 0) & (part != 0))
    dest.parent.mkdir(parents=True, exist_ok=True)
    write_geotiff(dest, stack, (res, 0.0, x0, 0.0, -res, y1), area['epsg_utm_wgs84'], nodata=0)
    write_json(dest.with_suffix('.fetch.json'), {'items': items_meta, 'window_utm': [x0, y0, x1, y1],
                                                 'cog_reads': log, 'retrieved': utc_now()})
    return {'path': str(dest), 'sha256': sha256_file(dest), 'skipped': False,
            'bytes_transferred': sum(e['bytes'] for e in log), 'items': items_meta}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', type=Path, default=DEFAULT_ROOT)
    ap.add_argument('--only', help='список id через запятую')
    ap.add_argument('--refresh-dynamic', action='store_true', help='перезагрузить живые источники (OSM)')
    a = ap.parse_args(argv)
    root: Path = a.root
    known = manifest_raw_sha(root)
    only = set(a.only.split(',')) if a.only else None
    log_path = root / 'raw' / 'fetch_log.json'
    log = read_json(log_path, {}) or {}
    failures = 0
    for src in SOURCES:
        if only and src['id'] not in only:
            continue
        dest = root / src['raw']
        print(f'[{src["id"]}] {src.get("url") or src.get("stac")}')
        try:
            if src['kind'] == 'http':
                r = download(src['url'], dest, known.get(src['id']))
            elif src['kind'] == 'overpass':
                r = fetch_overpass(src, dest, a.refresh_dynamic)
            elif src['kind'] == 's2_window':
                r = fetch_s2_window(src, dest, root)
            else:
                raise ValueError(src['kind'])
        except Exception as exc:  # noqa: BLE001 — продолжаем остальные источники, ошибку сообщаем
            failures += 1
            print(f'  ОШИБКА: {type(exc).__name__}: {exc}')
            continue
        print(f'  {"есть, SHA-256 совпадает" if r["skipped"] else "загружен"}: {r["sha256"][:16]}…')
        if not r['skipped'] or src['id'] not in log:
            entry = {k: v for k, v in r.items() if k not in ('path', 'skipped')}
            if r['skipped']:  # файл получен ранее: время — по дате изменения файла
                from datetime import datetime, timezone
                mtime = datetime.fromtimestamp(dest.stat().st_mtime, timezone.utc).replace(microsecond=0)
                entry['retrieved'] = log.get(src['id'], {}).get('retrieved') or mtime.isoformat().replace('+00:00', 'Z')
            else:
                entry['retrieved'] = utc_now()
            entry['url'] = src.get('url') or src.get('stac')
            log[src['id']] = entry
        write_json(log_path, log)
    print('Готово' + (f', ошибок: {failures}' if failures else ''))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
