"""Импорт и экспорт растров: PNG, JPEG, TIFF, GeoTIFF. Исходные файлы не изменяются."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import tifffile
from PIL import Image

from .geo import GeoError, GeoRef, parse_crs
from .i18n import tr

RASTER_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.tif', '.tiff'}
MAX_PIXELS_DEFAULT = 120_000_000  # ~ 360 МБ для RGB uint8; больше — отказ с понятной ошибкой

_TAG_PIXEL_SCALE, _TAG_TIEPOINT, _TAG_TRANSFORM = 33550, 33922, 34264
_TAG_GEOKEYS, _TAG_NODATA = 34735, 42113
Image.MAX_IMAGE_PIXELS = None  # лимит задаём сами (max_pixels), а не предупреждением Pillow


class RasterError(ValueError):
    """Ошибка чтения или записи растра."""


@dataclass
class RasterData:
    array: np.ndarray                 # HxW или HxWxC
    geo: GeoRef | None = None
    nodata: float | None = None
    source: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def height(self) -> int:
        return int(self.array.shape[0])

    @property
    def width(self) -> int:
        return int(self.array.shape[1])

    @property
    def bands(self) -> int:
        return 1 if self.array.ndim == 2 else int(self.array.shape[2])

    def valid_mask(self) -> np.ndarray:
        """Маска пикселей без NoData (для многоканальных — хотя бы один канал отличен)."""
        if self.nodata is None:
            return np.ones(self.array.shape[:2], dtype=bool)
        eq = self.array == self.nodata if not np.isnan(self.nodata) else np.isnan(self.array)
        return ~(eq.all(axis=2) if self.array.ndim == 3 else eq)

    def metadata(self) -> dict:
        info = {'width': self.width, 'height': self.height, 'bands': self.bands,
                'dtype': str(self.array.dtype), 'nodata': self.nodata,
                'crs': self.geo.crs if self.geo else None,
                'georeferenced': self.geo is not None}
        if self.geo is not None:
            info['bounds'] = list(self.geo.bounds(self.width, self.height))
            info['pixel_size'] = list(self.geo.pixel_size)
        return info


def _georef_from_tags(tags, width: int, height: int) -> tuple[GeoRef | None, list[str]]:
    notes: list[str] = []
    def val(code):
        return tags[code].value if code in tags else None
    keys = val(_TAG_GEOKEYS)
    epsg = None
    pixel_is_point = False
    if keys is not None:
        keys = list(keys)
        for i in range(4, 4 + 4 * int(keys[3]), 4):
            if keys[i] in (2048, 3072) and keys[i + 1] == 0:
                epsg = int(keys[i + 3])
            if keys[i] == 1025 and keys[i + 1] == 0 and int(keys[i + 3]) == 2:     # GTRasterTypeGeoKey = PixelIsPoint
                pixel_is_point = True
    transform = None
    matrix, scale, tie = val(_TAG_TRANSFORM), val(_TAG_PIXEL_SCALE), val(_TAG_TIEPOINT)
    if matrix is not None and len(matrix) == 16:
        m = list(matrix)
        transform = (m[0], m[1], m[3], m[4], m[5], m[7])
    elif scale is not None and tie is not None and len(tie) >= 6:
        sx, sy = scale[0], scale[1]
        i, j, _, x, y, _ = tie[:6]
        transform = (sx, 0.0, x - i * sx, 0.0, -sy, y + j * sy)
    if transform is None:
        return None, notes
    if pixel_is_point:
        # координаты относятся к центру пикселя — перейти к углу (как GDAL); иначе сдвиг на полпикселя
        a, b, c, d, e, f = transform
        transform = (a, b, c - 0.5 * a - 0.5 * b, d, e, f - 0.5 * d - 0.5 * e)
        notes.append(tr('PixelIsPoint: привязка смещена на полпикселя к углу пикселя'))
    if epsg == 32767:
        notes.append(tr('CRS задана пользовательскими параметрами GeoTIFF (код 32767) и не распознана; привязка '
                        'сохранена без CRS — задайте систему координат слоя вручную'))
        epsg = None
    try:
        crs = f'EPSG:{epsg}' if epsg else None
        if crs is None and not any('32767' in n for n in notes):
            notes.append(tr('GeoTIFF содержит привязку, но CRS не распознана (поддерживается EPSG)'))
        return GeoRef(transform, crs), notes
    except GeoError as exc:
        notes.append(tr('Привязка проигнорирована: {exc}', exc=exc))
        return None, notes


def raster_info(path: str | Path) -> dict:
    """Быстро прочитать размеры без загрузки пикселей."""
    p = Path(path)
    if p.suffix.lower() in {'.tif', '.tiff'}:
        with tifffile.TiffFile(p) as tf:
            page = tf.pages[0]
            return {'width': int(page.imagewidth), 'height': int(page.imagelength),
                    'bands': int(page.samplesperpixel), 'dtype': str(page.dtype)}
    with Image.open(p) as im:
        return {'width': im.width, 'height': im.height, 'bands': len(im.getbands()), 'dtype': 'uint8'}


def load_raster(path: str | Path, max_pixels: int = MAX_PIXELS_DEFAULT) -> RasterData:
    p = Path(path)
    if not p.is_file():
        raise RasterError(tr('Файл не найден: {name}', name=p.name))
    ext = p.suffix.lower()
    if ext not in RASTER_EXTENSIONS:
        raise RasterError(tr('Неподдерживаемый формат растра: {ext}', ext=ext or tr('(без расширения)')))
    if p.stat().st_size == 0:
        raise RasterError(tr('Файл пуст: {name}', name=p.name))
    try:
        info = raster_info(p)
    except Exception as exc:
        raise RasterError(tr('Файл повреждён или не является изображением: {name} ({exc})', name=p.name, exc=exc)) from exc
    if info['width'] * info['height'] > max_pixels:
        raise RasterError(
            tr('Растр {width}x{height} превышает лимит {max_pixels} пикселей; уменьшите размер или увеличьте '
               'лимит в настройках', width=info["width"], height=info["height"], max_pixels=max_pixels))
    if info['width'] < 2 or info['height'] < 2:
        raise RasterError(tr('Размер растра должен быть не менее 2x2 пикселей'))
    try:
        if ext in {'.tif', '.tiff'}:
            return _load_tiff(p)
        with Image.open(p) as im:
            im.load()
            if im.mode in ('P', 'PA', '1', 'LA', 'RGBA', 'CMYK', 'I;16', 'I', 'F'):
                notes = [tr('Режим {mode} приведён к RGB/L', mode=im.mode)]
                if im.mode in ('I;16', 'I', 'F'):
                    arr = np.asarray(im)
                    return RasterData(arr, source=str(p), notes=[tr('16/32-битный растр сохранён без изменения '
                                                                    'глубины')])
                im = im.convert('RGB' if im.mode != '1' else 'L')
            else:
                notes = []
            geo = None
            if world_file_path(p).is_file():
                try:
                    geo = read_world_file(world_file_path(p))
                    notes.append(tr('Привязка прочитана из world-файла') +
                                 ('' if geo.crs else tr(' (CRS не задана: нет .prj или он не распознан)')))
                except (GeoError, RasterError) as exc:
                    notes.append(tr('World-файл проигнорирован: {exc}', exc=exc))
            return RasterData(np.asarray(im).copy(), geo, source=str(p), notes=notes)
    except RasterError:
        raise
    except Exception as exc:
        raise RasterError(tr('Не удалось прочитать {name}: {exc}', name=p.name, exc=exc)) from exc


def _cv2_tiff_fallback(p: Path, exc: Exception) -> np.ndarray:
    """Прочитать пиксели TIFF через libtiff в составе OpenCV (JPEG-in-TIFF USGS, predictor 3 Copernicus DEM)."""
    import cv2
    try:
        prev = cv2.utils.logging.getLogLevel()
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)   # неизвестные GeoTIFF-теги — не ошибка
    except AttributeError:
        prev = None
    try:
        a = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
    finally:
        if prev is not None:
            cv2.utils.logging.setLogLevel(prev)
    if a is None:
        raise RasterError(tr('Не удалось декодировать TIFF {name}: {exc}', name=p.name, exc=exc)) from exc
    if a.ndim == 3 and a.shape[2] == 3:
        a = cv2.cvtColor(a, cv2.COLOR_BGR2RGB)
    elif a.ndim == 3 and a.shape[2] == 4:
        a = cv2.cvtColor(a, cv2.COLOR_BGRA2RGBA)
    return a


def _load_tiff(p: Path) -> RasterData:
    with tifffile.TiffFile(p) as tf:
        page = tf.pages[0]
        geo, notes = _georef_from_tags(page.tags, int(page.imagewidth), int(page.imagelength))
        try:
            arr = page.asarray()
        except Exception as exc:          # noqa: BLE001 — сжатие, которому нужен imagecodecs (JPEG, predictor 3 …)
            arr = _cv2_tiff_fallback(p, exc)
            notes.append(tr('Пиксели прочитаны через libtiff (OpenCV): ') + str(page.compression.name if hasattr(
                page.compression, 'name') else page.compression))
        extra = page.tags[338].value if 338 in page.tags else ()   # ExtraSamples
        extra = tuple(extra) if isinstance(extra, (tuple, list)) else (extra,)
        nodata = None
        if _TAG_NODATA in page.tags:
            try:
                nodata = float(str(page.tags[_TAG_NODATA].value).strip('\x00 '))
            except ValueError:
                notes.append(tr('Значение NoData не распознано'))
    if arr.ndim == 3 and arr.shape[0] in (1, 3, 4) and arr.shape[0] < arr.shape[2]:
        arr = np.moveaxis(arr, 0, -1)
    if arr.ndim == 3 and arr.shape[2] == 1:
        arr = arr[:, :, 0]
    if arr.ndim == 3 and arr.shape[2] == 4:
        if extra and int(extra[-1]) in (1, 2):               # ассоциированная/неассоциированная альфа
            arr = arr[:, :, :3]
            notes.append(tr('Альфа-канал отброшен'))
        else:                                                # UNSPECIFIED (напр. NIR Sentinel-2) — данные
            notes.append(tr('4-й канал сохранён (ExtraSamples не альфа); для отображения используются каналы 1–3'))
    if arr.ndim == 3 and arr.shape[2] == 2:
        arr = arr[:, :, 0]
    return RasterData(np.ascontiguousarray(arr), geo, nodata, str(p), notes)


def to_rgb_u8(data: RasterData | np.ndarray) -> np.ndarray:
    """Привести растр к RGB uint8 для визуализации и сравнения (с линейной нормировкой)."""
    a = data.array if isinstance(data, RasterData) else np.asarray(data)
    if a.ndim == 3 and a.shape[2] > 3:
        a = a[:, :, :3]
    if a.dtype != np.uint8:
        a = a.astype(np.float64)
        finite = np.isfinite(a)
        if not finite.any():
            raise RasterError(tr('Растр не содержит конечных значений'))
        lo, hi = float(a[finite].min()), float(a[finite].max())
        a = np.zeros_like(a) if hi <= lo else np.clip((np.nan_to_num(a, nan=lo) - lo) / (hi - lo) * 255, 0, 255)
        a = a.astype(np.uint8)
    if a.ndim == 2:
        a = np.stack([a] * 3, axis=-1)
    if a.ndim != 3 or a.shape[2] != 3:
        raise RasterError(tr('Не удалось привести растр к RGB'))
    return np.ascontiguousarray(a)


def save_png(path: str | Path, array: np.ndarray) -> None:
    Image.fromarray(np.asarray(array, dtype=np.uint8)).save(path, format='PNG')


def save_jpeg(path: str | Path, array: np.ndarray, quality: int = 92) -> None:
    a = np.asarray(array, dtype=np.uint8)
    if a.ndim == 2:
        a = np.stack([a] * 3, axis=-1)
    Image.fromarray(a).save(path, format='JPEG', quality=quality)


def save_geotiff(path: str | Path, array: np.ndarray, geo: GeoRef | None = None,
                 nodata: float | None = None) -> None:
    """Записать TIFF; при наличии привязки — GeoTIFF (ModelTransformation + GeoKeys)."""
    a = np.ascontiguousarray(array)
    extra = []
    if geo is not None:
        t = geo.transform
        extra.append((_TAG_TRANSFORM, 'd', 16, [t[0], t[1], 0, t[2], t[3], t[4], 0, t[5],
                                                0, 0, 1, 0, 0, 0, 0, 1], True))
        if geo.crs:
            crs = parse_crs(geo.crs)
            epsg = crs.to_epsg()
            if epsg is None:
                raise RasterError(tr('Для записи GeoTIFF нужна CRS с кодом EPSG'))
            model = 2 if crs.is_geographic else 1
            code = 2048 if crs.is_geographic else 3072
            keys = [1, 1, 0, 3, 1024, 0, 1, model, 1025, 0, 1, 1, code, 0, 1, epsg]
            extra.append((_TAG_GEOKEYS, 'H', len(keys), keys, True))
    if nodata is not None:
        extra.append((_TAG_NODATA, 's', 0, str(nodata) + '\x00', True))
    photometric = 'rgb' if a.ndim == 3 and a.shape[2] == 3 else 'minisblack'
    tifffile.imwrite(path, a, photometric=photometric, extratags=extra, compression='deflate')


WORLD_FILE_EXT = {'.png': '.pgw', '.jpg': '.jgw', '.jpeg': '.jgw', '.tif': '.tfw', '.tiff': '.tfw'}


def world_file_path(image_path: str | Path) -> Path:
    """Путь world-файла: .pgw/.jgw/.tfw; для прочих расширений — первая и последняя буква + 'w'."""
    p = Path(image_path)
    ext = p.suffix.lower()
    if ext in WORLD_FILE_EXT:
        return p.with_suffix(WORLD_FILE_EXT[ext])
    if len(ext) >= 3:
        return p.with_suffix(f'.{ext[1]}{ext[-1]}w')
    return p.with_suffix('.wld')


def write_world_file(image_path: str | Path, georef: GeoRef, write_prj: bool = True) -> Path:
    """Записать world-файл (6 строк: A, D, B, E, C, F; C/F — центр верхнего левого пикселя).

    При ``write_prj`` и заданной CRS рядом пишется .prj (WKT ESRI). Возвращает путь world-файла.
    """
    if georef is None:
        raise RasterError(tr('Нет привязки для записи world-файла'))
    a, b, c, d, e, f = (float(v) for v in georef.transform)
    lines = [a, d, b, e, c + 0.5 * a + 0.5 * b, f + 0.5 * d + 0.5 * e]
    out = world_file_path(image_path)
    out.write_text(''.join(f'{v:.12f}\n' for v in lines), encoding='ascii')
    back = read_world_file(out, georef.crs)
    if not np.allclose(back.transform, georef.transform, rtol=1e-9, atol=1e-6):
        raise RasterError(tr('Проверка world-файла: значения не совпадают после чтения'))
    if write_prj and georef.crs:
        crs = parse_crs(georef.crs)
        try:
            wkt = crs.to_wkt('WKT1_ESRI')
        except Exception:  # noqa: BLE001 — не все CRS выражаются в ESRI WKT
            wkt = None
        if wkt:
            Path(image_path).with_suffix('.prj').write_text(wkt, encoding='utf-8')
    return out


def read_world_file(path: str | Path, crs: str | None = None) -> GeoRef:
    """Прочитать world-файл; CRS — из аргумента или из соседнего .prj (если распознаётся)."""
    p = Path(path)
    try:
        vals = [float(x) for x in p.read_text(encoding='ascii', errors='replace').split()]
    except ValueError as exc:
        raise RasterError(tr('World-файл повреждён: {name}', name=p.name)) from exc
    if len(vals) != 6:
        raise RasterError(tr('World-файл должен содержать 6 чисел: {name}', name=p.name))
    a, d, b, e, cx, cy = vals
    if crs is None:
        prj = p.with_suffix('.prj')
        if prj.is_file():
            try:
                c = parse_crs(prj.read_text(encoding='utf-8', errors='replace'))
                epsg = c.to_epsg()
                crs = f'EPSG:{epsg}' if epsg else c.to_wkt()
            except GeoError:
                crs = None
    return GeoRef((a, b, cx - 0.5 * a - 0.5 * b, d, e, cy - 0.5 * d - 0.5 * e), crs)
