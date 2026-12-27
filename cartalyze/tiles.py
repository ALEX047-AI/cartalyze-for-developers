"""Сетевые карты XYZ / WMS / WMTS без обязательной сети.

Правила: только http/https; атрибуция и лицензия обязательны и попадают в метаданные результата; платные или
закрытые источники отклоняются; timeout и ограничение частоты (token bucket); дисковый кэш — только если его
разрешает лицензия источника (``allowed_cache``), с ограничением размера; отсутствие сети даёт понятную ошибку
``TileError(kind='offline')`` без падения приложения. Авторизационные заголовки не передаются.

Математика Web Mercator (EPSG:3857, «slippy map»):
x = (lon + 180) / 360 · 2^z;  y = (1 − ln(tan φ + sec φ) / π) / 2 · 2^z.
"""
from __future__ import annotations

import hashlib
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .i18n import N_, tr

KINDS = ('xyz', 'wms', 'wmts')
MAX_TILE_BYTES = 4 * 2**20
MAX_TILE_SIDE = 4096
MAX_TILES_PER_REQUEST = 256
MERCATOR_MAX_LAT = 85.0511287798066
USER_AGENT = 'Cartalyze/2.0 (desktop GIS research tool)'


class TileError(RuntimeError):
    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind          # invalid | offline | http | decode | limit


@dataclass
class TileSource:
    name: str
    kind: str
    url_template: str
    attribution: str
    license: str
    max_zoom: int = 19
    allowed_cache: bool = False
    rate_limit_per_s: float = 2.0
    timeout: float = 10.0
    layer: str = ''               # WMS LAYERS / WMTS LAYER
    crs: str = 'EPSG:3857'        # WMS CRS
    tile_matrix_set: str = ''     # WMTS
    image_format: str = 'image/png'
    paid: bool = False
    restricted: bool = False
    usage_policy: str = ''
    notes: str = ''

    def validate(self) -> None:
        if self.kind not in KINDS:
            raise TileError('invalid', tr('Тип источника: {kinds}', kinds=KINDS))
        scheme = urllib.parse.urlsplit(self.url_template.replace('{', '').replace('}', '')).scheme
        if scheme not in ('http', 'https'):
            raise TileError('invalid', tr('Разрешены только адреса http/https'))
        if not self.attribution.strip():
            raise TileError('invalid', tr('Не указана атрибуция источника'))
        if not self.license.strip():
            raise TileError('invalid', tr('Не указана лицензия источника'))
        if self.paid or self.restricted:
            raise TileError('invalid', tr('Платные и закрытые источники не загружаются'))
        if not 0 <= self.max_zoom <= 24:
            raise TileError('invalid', tr('max_zoom должен быть 0..24'))
        if not 0 < self.rate_limit_per_s <= 50:
            raise TileError('invalid', tr('rate_limit_per_s должен быть в (0, 50]'))
        if not 0 < self.timeout <= 120:
            raise TileError('invalid', tr('timeout должен быть в (0, 120] с'))
        if self.kind == 'xyz' and not all(k in self.url_template for k in ('{z}', '{x}', '{y}')):
            raise TileError('invalid', tr('Шаблон XYZ должен содержать {z}, {x}, {y}'))
        if self.kind in ('wms', 'wmts') and not self.layer:
            raise TileError('invalid', tr('Для WMS/WMTS нужен слой'))
        if self.kind == 'wmts' and not self.tile_matrix_set:
            raise TileError('invalid', tr('Для WMTS нужен TileMatrixSet'))

    def to_dict(self) -> dict:
        return asdict(self)


# Встроенные пресеты: только описания, сеть не нужна до явного запроса пользователя.
PRESETS: dict[str, TileSource] = {
    'osm': TileSource(
        'OpenStreetMap Standard', 'xyz', 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
        N_('© участники OpenStreetMap'), N_('ODbL 1.0 (данные); тайлы — по Tile Usage Policy OSMF'),
        max_zoom=19, allowed_cache=True, rate_limit_per_s=1.0,
        usage_policy='https://operations.osmfoundation.org/policies/tiles/',
        notes=N_('Только интерактивный просмотр малыми объёмами; массовая загрузка запрещена политикой; '
                 'обязателен корректный User-Agent и видимая атрибуция.')),
}


# ---- математика тайлов -------------------------------------------------
def lonlat_to_tile(lon: float, lat: float, z: int) -> tuple[float, float]:
    lat = max(-MERCATOR_MAX_LAT, min(MERCATOR_MAX_LAT, lat))
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    r = math.radians(lat)
    y = (1.0 - math.log(math.tan(r) + 1.0 / math.cos(r)) / math.pi) / 2.0 * n
    return x, y


def tile_to_lonlat(x: float, y: float, z: int) -> tuple[float, float]:
    n = 2 ** z
    lon = x / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lon, lat


def tiles_for_bbox(west: float, south: float, east: float, north: float, z: int) -> list[tuple[int, int, int]]:
    if not (west < east and south < north):
        raise TileError('invalid', tr('Некорректный bbox'))
    x0, y0 = lonlat_to_tile(west, north, z)
    x1, y1 = lonlat_to_tile(east, south, z)
    n = 2 ** z
    xs = range(max(0, int(math.floor(x0))), min(n - 1, int(math.floor(x1 - 1e-9))) + 1)
    ys = range(max(0, int(math.floor(y0))), min(n - 1, int(math.floor(y1 - 1e-9))) + 1)
    tiles = [(z, x, y) for y in ys for x in xs]
    if len(tiles) > MAX_TILES_PER_REQUEST:
        raise TileError('limit', tr('Запрошено {n} тайлов (лимит {limit}); уменьшите масштаб',
                                    n=len(tiles), limit=MAX_TILES_PER_REQUEST))
    return tiles


def tile_bounds_3857(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """Границы тайла в метрах EPSG:3857 (minx, miny, maxx, maxy)."""
    half = 20037508.342789244
    size = 2 * half / 2 ** z
    minx = -half + x * size
    maxy = half - y * size
    return minx, maxy - size, minx + size, maxy


def build_url(src: TileSource, z: int, x: int, y: int, size: int = 256) -> str:
    src.validate()
    if z > src.max_zoom or z < 0:
        raise TileError('invalid', tr('Масштаб {z} вне 0..{max_zoom}', z=z, max_zoom=src.max_zoom))
    if src.kind == 'xyz':
        return src.url_template.replace('{z}', str(z)).replace('{x}', str(x)).replace('{y}', str(y))
    if src.kind == 'wms':
        if src.crs.upper() == 'EPSG:4326':
            # WMS 1.3.0 + EPSG:4326: порядок осей широта, долгота (BBOX=minlat,minlon,maxlat,maxlon)
            west, north = tile_to_lonlat(x, y, z)
            east, south = tile_to_lonlat(x + 1, y + 1, z)
            bbox = f'{south},{west},{north},{east}'
        elif src.crs.upper() == 'EPSG:3857':
            bbox = ','.join(repr(v) for v in tile_bounds_3857(z, x, y))
        else:
            raise TileError('invalid', tr('WMS: поддерживаются CRS EPSG:3857 и EPSG:4326'))
        q = {'SERVICE': 'WMS', 'VERSION': '1.3.0', 'REQUEST': 'GetMap', 'LAYERS': src.layer, 'STYLES': '',
             'CRS': src.crs, 'BBOX': bbox, 'WIDTH': size, 'HEIGHT': size, 'FORMAT': src.image_format}
    else:
        q = {'SERVICE': 'WMTS', 'VERSION': '1.0.0', 'REQUEST': 'GetTile', 'LAYER': src.layer, 'STYLE': 'default',
             'TILEMATRIXSET': src.tile_matrix_set, 'TILEMATRIX': z, 'TILEROW': y, 'TILECOL': x,
             'FORMAT': src.image_format}
    sep = '&' if '?' in src.url_template else '?'
    return src.url_template + sep + urllib.parse.urlencode(q)


# ---- клиент ---------------------------------------------------------------
class TokenBucket:
    def __init__(self, rate: float, burst: int = 1) -> None:
        self.rate = float(rate)
        self.capacity = max(1, int(burst))
        self.tokens = float(self.capacity)
        self.t = time.monotonic()
        self._lock = threading.Lock()

    def take(self) -> float:
        """Взять токен, при необходимости подождав; возвращает время ожидания."""
        with self._lock:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.t) * self.rate)
            self.t = now
            wait = 0.0 if self.tokens >= 1 else (1 - self.tokens) / self.rate
            if wait:
                time.sleep(wait)
                self.t = time.monotonic()
                self.tokens = 1.0
            self.tokens -= 1
            return wait


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):      # переход на другой origin не выполняется
        return None


def decode_image(data: bytes) -> np.ndarray:
    import cv2
    if len(data) > MAX_TILE_BYTES:
        raise TileError('limit', tr('Тайл больше допустимого размера'))
    if not (data[:8] == b'\x89PNG\r\n\x1a\n' or data[:3] == b'\xff\xd8\xff'):
        raise TileError('decode', tr('Ответ не является изображением PNG/JPEG'))
    arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if arr is None:
        raise TileError('decode', tr('Не удалось декодировать изображение'))
    if max(arr.shape[:2]) > MAX_TILE_SIDE:
        raise TileError('limit', tr('Слишком большое изображение тайла'))
    return arr[:, :, ::-1].copy()     # BGR -> RGB


@dataclass
class TileClient:
    source: TileSource
    cache_dir: Path | None = None
    cache_limit_bytes: int = 64 * 2**20
    stats: dict = field(default_factory=lambda: {'requests': 0, 'cache_hits': 0, 'throttle_wait_s': 0.0})

    def __post_init__(self) -> None:
        self.source.validate()
        self._bucket = TokenBucket(self.source.rate_limit_per_s)
        self._opener = urllib.request.build_opener(_NoRedirect)
        if self.cache_dir is not None and not self.source.allowed_cache:
            self.cache_dir = None             # лицензия не разрешает кэш

    def _cache_path(self, url: str) -> Path | None:
        if self.cache_dir is None:
            return None
        return Path(self.cache_dir) / (hashlib.sha256(url.encode()).hexdigest() + '.tile')

    def _trim_cache(self) -> None:
        files = sorted(Path(self.cache_dir).glob('*.tile'), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        while files and total > self.cache_limit_bytes:
            p = files.pop(0)
            total -= p.stat().st_size
            p.unlink(missing_ok=True)

    def fetch_bytes(self, url: str) -> bytes:
        cp = self._cache_path(url)
        if cp is not None and cp.is_file():
            self.stats['cache_hits'] += 1
            return cp.read_bytes()
        self.stats['throttle_wait_s'] += self._bucket.take()
        self.stats['requests'] += 1
        req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
        try:
            with self._opener.open(req, timeout=self.source.timeout) as resp:
                status = getattr(resp, 'status', 200)
                if status != 200:
                    raise TileError('http', f'HTTP {status}')
                data = resp.read(MAX_TILE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raise TileError('http', tr('Сервер ответил HTTP {code}', code=exc.code)) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise TileError('offline', tr('Сетевой источник недоступен (нет сети или сервер не отвечает): {reason}',
                                          reason=getattr(exc, "reason", exc))) from exc
        if len(data) > MAX_TILE_BYTES:
            raise TileError('limit', tr('Тайл больше допустимого размера'))
        if cp is not None:
            cp.parent.mkdir(parents=True, exist_ok=True)
            tmp = cp.with_suffix('.part')
            tmp.write_bytes(data)
            tmp.replace(cp)
            self._trim_cache()
        return data

    def tile(self, z: int, x: int, y: int) -> np.ndarray:
        return decode_image(self.fetch_bytes(build_url(self.source, z, x, y)))

    def mosaic(self, west: float, south: float, east: float, north: float, z: int, cancel=None) -> dict:
        """Мозаика тайлов bbox. Ошибочные тайлы не роняют сборку: они отмечаются и заполняются нулями."""
        tiles = tiles_for_bbox(west, south, east, north, z)
        xs = sorted({t[1] for t in tiles})
        ys = sorted({t[2] for t in tiles})
        images, errors, size = {}, [], None
        for (zz, x, y) in tiles:
            if cancel is not None:
                cancel.check()
            try:
                im = self.tile(zz, x, y)
                size = size or im.shape[0]
                images[(x, y)] = im
            except TileError as exc:
                if exc.kind in ('offline',) and not images:
                    raise
                errors.append({'tile': [zz, x, y], 'error': str(exc)})
        size = size or 256
        out = np.zeros((len(ys) * size, len(xs) * size, 3), np.uint8)
        for (x, y), im in images.items():
            if im.shape[:2] != (size, size):
                import cv2
                im = cv2.resize(im, (size, size), interpolation=cv2.INTER_NEAREST)
            r, c = ys.index(y), xs.index(x)
            out[r * size:(r + 1) * size, c * size:(c + 1) * size] = im
        minx, _, _, maxy = tile_bounds_3857(z, xs[0], ys[0])
        _, miny, maxx, _ = tile_bounds_3857(z, xs[-1], ys[-1])
        return {'image': out, 'crs': 'EPSG:3857', 'bounds': [minx, miny, maxx, maxy], 'zoom': z,
                'tiles': len(tiles), 'errors': errors,
                'metadata': {'source': self.source.name, 'kind': self.source.kind,
                             'attribution': self.source.attribution, 'license': self.source.license,
                             'usage_policy': self.source.usage_policy, 'cached': self.cache_dir is not None,
                             'retrieved': time.strftime('%Y-%m-%dT%H:%M:%S')}}
