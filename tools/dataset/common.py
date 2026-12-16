"""Общие функции инструментов набора данных Cartalyze Research Dataset 1.0.

Только стандартная библиотека + numpy/tifffile (есть в рабочем окружении приложения).
Сетевые запросы — urllib с нейтральным User-Agent без личных данных; запросы выполняются
последовательно, с паузой между ними (вежливое использование открытых сервисов).
"""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

USER_AGENT = 'CartalyzeResearchDataset/1.0 (open-data research script; urllib)'
DEFAULT_ROOT = Path(os.environ.get('CARTALYZE_DATASET_DIR',
                                   r'C:\Engineering\Cartalyze\Workspace\Research_Dataset_1.0'))
DATA_VENV_PYTHON = Path(os.environ.get('CARTALYZE_DATA_PYTHON',
                                       r'C:\Engineering\Cartalyze\Workspace\venv_data\Scripts\python.exe'))
REQUEST_PAUSE_S = 1.0


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _request(url: str, data: bytes | None = None, headers: dict | None = None, method: str | None = None):
    hdr = {'User-Agent': USER_AGENT}
    hdr.update(headers or {})
    return urllib.request.Request(url, data=data, headers=hdr, method=method)


def http_bytes(url: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 300,
               retries: int = 3) -> bytes:
    last = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(_request(url, data, headers), timeout=timeout) as r:
                body = r.read()
            time.sleep(REQUEST_PAUSE_S)
            return body
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.IncompleteRead) as exc:
            last = exc
            code = getattr(exc, 'code', None)
            if code in (400, 401, 403, 404):
                raise
            time.sleep(30 * (attempt + 1))  # 429/5xx/сеть — подождать и повторить
    raise RuntimeError(f'Не удалось получить {url}: {last}')


def http_json(url: str, payload: dict | None = None, timeout: int = 120):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {'Content-Type': 'application/json'} if payload is not None else None
    return json.loads(http_bytes(url, data, headers, timeout))


def download(url: str, dest: Path, expected_sha256: str | None = None, timeout: int = 600) -> dict:
    """Скачать файл (идемпотентно). Если файл есть и SHA-256 совпадает (или не задан) — пропуск."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        digest = sha256_file(dest)
        if expected_sha256 is None or digest == expected_sha256:
            return {'path': str(dest), 'sha256': digest, 'skipped': True}
        print(f'  контрольная сумма не совпала, перезагрузка: {dest.name}')
    tmp = dest.with_suffix(dest.suffix + '.part')
    with urllib.request.urlopen(_request(url), timeout=timeout) as r, open(tmp, 'wb') as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    time.sleep(REQUEST_PAUSE_S)
    digest = sha256_file(tmp)
    if expected_sha256 and digest != expected_sha256:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f'SHA-256 не совпадает для {url}: {digest} != {expected_sha256}')
    os.replace(tmp, dest)
    return {'path': str(dest), 'sha256': digest, 'skipped': False}


class RangeFile(io.RawIOBase):
    """Файл только для чтения поверх HTTP Range (для чтения окна из Cloud Optimized GeoTIFF)."""

    def __init__(self, url: str, block: int = 1 << 16):
        super().__init__()
        self.url, self.pos, self.block = url, 0, block
        self.requests, self.bytes_read, self.ranges = 0, 0, []
        self._buf, self._buf_start = None, 0
        with urllib.request.urlopen(_request(url, method='HEAD'), timeout=60) as r:
            self.size = int(r.headers['Content-Length'])

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        self.pos = offset if whence == 0 else (self.pos + offset if whence == 1 else self.size + offset)
        return self.pos

    def read(self, n=-1):
        if n is None or n < 0:
            n = self.size - self.pos
        n = min(n, self.size - self.pos)
        if n <= 0:
            return b''
        # маленькие чтения (заголовок, IFD) — из буфера упреждающего чтения, чтобы не плодить запросы
        if self._buf is not None and self._buf_start <= self.pos and self.pos + n <= self._buf_start + len(self._buf):
            off = self.pos - self._buf_start
            self.pos += n
            return self._buf[off:off + n]
        if n < self.block:
            start, end = self.pos, min(self.pos + self.block, self.size) - 1
            body = http_bytes(self.url, headers={'Range': f'bytes={start}-{end}'}, timeout=300)
            self.ranges.append([start, end])
            self.requests += 1
            self.bytes_read += len(body)
            self._buf, self._buf_start = body, start
            self.pos += n
            return body[:n]
        end = self.pos + n - 1
        body = http_bytes(self.url, headers={'Range': f'bytes={self.pos}-{end}'}, timeout=300)
        self.ranges.append([self.pos, end])
        self.requests += 1
        self.bytes_read += len(body)
        self.pos += len(body)
        return body

    def readinto(self, b):
        d = self.read(len(b))
        b[:len(d)] = d
        return len(d)


# --- GeoTIFF -------------------------------------------------------------------------------------

def geokeys_dict(page) -> dict:
    """GeoKeyDirectory -> {key: value} (значения из double/ascii параметров подставлены)."""
    tags = page.tags
    keys = list(tags[34735].value)
    doubles = list(tags[34736].value) if 34736 in tags else []
    ascii_ = tags[34737].value if 34737 in tags else ''
    out = {}
    for i in range(4, 4 + 4 * keys[3], 4):
        key, loc, count, off = keys[i:i + 4]
        if loc == 0:
            out[key] = off
        elif loc == 34736:
            out[key] = doubles[off] if count == 1 else doubles[off:off + count]
        elif loc == 34737:
            out[key] = ascii_[off:off + count].rstrip('|')
    return out


def usgs_proj4(gk: dict) -> str:
    """PROJ-строка для пользовательской проекции листов USGS HTMC (CRS 32767, датум NAD27).

    Поддерживаются CT_TransverseMercator (1), CT_LambertConfConic_2SP (8), CT_Polyconic (22).
    Эллипсоид Clarke 1866 без сдвига датума: целевая система — тоже NAD27 (EPSG:267xx),
    поэтому перепроецирование выполняется в пределах одного датума.
    """
    if gk.get(2048) != 4267 and 'NAD27' not in str(gk.get(2049, '')):
        raise ValueError(f'Ожидался датум NAD27, получено: {gk.get(2048)} / {gk.get(2049)}')
    ct = gk.get(3075)
    if ct == 1:
        return (f'+proj=tmerc +lat_0={gk.get(3081, 0.0)} +lon_0={gk[3080]} +k={gk.get(3092, 1.0)} '
                f'+x_0={gk.get(3082, 0.0)} +y_0={gk.get(3083, 0.0)} +ellps=clrk66 +units=m +no_defs')
    if ct == 22:
        return (f'+proj=poly +lat_0={gk.get(3081, 0.0)} +lon_0={gk[3080]} '
                f'+x_0={gk.get(3082, 0.0)} +y_0={gk.get(3083, 0.0)} +ellps=clrk66 +units=m +no_defs')
    if ct == 8:
        return (f'+proj=lcc +lat_1={gk[3078]} +lat_2={gk[3079]} +lat_0={gk.get(3085, 0.0)} '
                f'+lon_0={gk[3084]} +x_0={gk.get(3086, 0.0)} +y_0={gk.get(3087, 0.0)} '
                '+ellps=clrk66 +units=m +no_defs')
    raise ValueError(f'Неподдерживаемый тип проекции GeoTIFF: CT={ct}')


def page_affine(page) -> tuple:
    """Аффинная привязка (a, b, c, d, e, f) угла пикселя из PixelScale+Tiepoint или ModelTransformation."""
    tags = page.tags
    if 34264 in tags:
        m = list(tags[34264].value)
        return (m[0], m[1], m[3], m[4], m[5], m[7])
    sx, sy = tags[33550].value[:2]
    i, j, _, x, y, _ = tags[33922].value[:6]
    return (sx, 0.0, x - i * sx, 0.0, -sy, y + j * sy)


def write_geotiff(path: str | Path, array, transform: tuple, epsg: int, geographic: bool = False,
                  nodata: float | None = None, compression: str = 'deflate') -> None:
    """Записать GeoTIFF в северной ориентации: PixelScale + Tiepoint, GeoKeys с кодом EPSG."""
    import numpy as np
    import tifffile
    a, b, c, d, e, f = transform
    if abs(b) > 1e-12 or abs(d) > 1e-12 or e >= 0:
        raise ValueError('Ожидается привязка в северной ориентации без поворота')
    arr = np.ascontiguousarray(array)
    keys = [1, 1, 0, 3,
            1024, 0, 1, 2 if geographic else 1,
            1025, 0, 1, 1,                     # RasterPixelIsArea
            2048 if geographic else 3072, 0, 1, int(epsg)]
    extra = [(33550, 'd', 3, [a, -e, 0.0], True),
             (33922, 'd', 6, [0.0, 0.0, 0.0, c, f, 0.0], True),
             (34735, 'H', len(keys), keys, True)]
    if nodata is not None:
        extra.append((42113, 's', 0, f'{nodata:g}\x00', True))
    photometric = 'rgb' if arr.ndim == 3 and arr.shape[2] == 3 else 'minisblack'
    planar = 'contig' if arr.ndim == 3 else None
    tmp = Path(str(path) + '.part')
    tifffile.imwrite(tmp, arr, photometric=photometric, planarconfig=planar, extratags=extra,
                     compression=compression, tile=(512, 512) if min(arr.shape[:2]) > 1024 else None,
                     metadata=None)
    os.replace(tmp, path)


def write_json(path: str | Path, obj) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + '.part')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    os.replace(tmp, p)


def read_json(path: str | Path, default=None):
    p = Path(path)
    if not p.is_file():
        return default
    return json.loads(p.read_text(encoding='utf-8'))
