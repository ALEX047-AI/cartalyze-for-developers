"""Блочная (полосовая) обработка больших растров: baseline и robust без загрузки всего растра.

Блок — горизонтальная полоса на всю ширину; высота выбирается по бюджету RAM. Локальные фильтры
читают полосу с перекрытием (halo) и записывают только её внутреннюю часть, поэтому результат совпадает
с монолитным эталоном бит-в-бит (проверяется тестами и tools/bench_tiled.py).

Глобальные шаги вычисляются отдельными проходами, а не по блоку:
  * совместные гистограммы признаков для робастной линейной нормализации (проход 1);
  * гистограмма разности для порога Otsu (проход 2);
  * связные области для min_area — разметка по полосам и объединение меток через границы (union-find).

Промежуточные и итоговые массивы пишутся в numpy.memmap во временном каталоге; при отмене или ошибке
незавершённые файлы удаляются. Входы могут быть np.memmap — читаются только нужные строки.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import change2 as c2
from .comparison import difference_mask
from .i18n import tr
from .tasks import CancelToken, ProgressFn, noop_progress

BYTES_PER_PIXEL_WORK = 96      # консервативная оценка рабочих буферов robust на пиксель полосы
MIN_ROWS = 32
TILED_METHODS = ('baseline', 'robust')


@dataclass
class TiledResult:
    mask: np.ndarray           # np.memmap (bool) в out_path или ndarray
    path: Path | None
    threshold: float
    otsu: float | None
    strip_rows: int
    strips: int
    halo: int
    seconds: float
    stats: dict = field(default_factory=dict)
    difference: np.ndarray | None = None   # uint8 HxW модуль различия (при with_difference=True)


def choose_rows(width: int, budget_bytes: int, halo: int = 0) -> int:
    """Высота полосы по бюджету памяти (не меньше MIN_ROWS + 2·halo)."""
    if width <= 0 or budget_bytes <= 0:
        raise ValueError(tr('Ширина и бюджет памяти должны быть положительными'))
    rows = int(budget_bytes // (width * BYTES_PER_PIXEL_WORK)) - 2 * halo
    return max(MIN_ROWS, rows)


def _strips(height: int, rows: int):
    for y0 in range(0, height, rows):
        yield y0, min(height, y0 + rows)


class _Temp:
    """Временные memmap-файлы; удаляются при ошибке/отмене, итоговый — передаётся вызывающему."""

    def __init__(self, directory: str | Path | None) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix='cartalyze_tiled_', dir=directory))

    def array(self, name: str, shape, dtype) -> np.memmap:
        return np.lib.format.open_memmap(self.dir / f'{name}.npy', mode='w+', dtype=dtype, shape=tuple(shape))

    def cleanup(self, keep: Path | None = None) -> None:
        for p in self.dir.glob('*'):
            if keep is None or p.resolve() != keep.resolve():
                try:
                    p.unlink()
                except OSError:
                    pass
        if keep is None:
            shutil.rmtree(self.dir, ignore_errors=True)


def _valid_rows(valid, y0, y1):
    return np.asarray(valid[y0:y1], dtype=bool)


def _cc_filter(mask: np.memmap, min_area: int, rows: int, tmp: _Temp, cancel: CancelToken) -> None:
    """Удалить связные (8-связность) области площадью < min_area, обрабатывая маску полосами."""
    h, w = mask.shape
    labels = tmp.array('labels', (h, w), np.int32)
    parent: list[int] = [0]
    areas: list[int] = [0]

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    offset = 0
    prev_last = None
    for y0, y1 in _strips(h, rows):
        cancel.check()
        n, lab, stats, _ = cv2.connectedComponentsWithStats(np.asarray(mask[y0:y1], np.uint8), connectivity=8)
        lab = lab.astype(np.int32)
        glob = np.where(lab > 0, lab + offset, 0).astype(np.int32)
        parent.extend(range(offset + 1, offset + n))
        areas.extend(int(a) for a in stats[1:, cv2.CC_STAT_AREA])
        if prev_last is not None:
            first = glob[0]
            for dx in (-1, 0, 1):          # 8-связность через границу полос
                a = prev_last[max(0, -dx):w - max(0, dx)]
                b = first[max(0, dx):w - max(0, -dx)]
                both = (a > 0) & (b > 0)
                for la, lb in set(zip(a[both].tolist(), b[both].tolist())):
                    ra, rb = find(la), find(lb)
                    if ra != rb:
                        parent[max(ra, rb)] = min(ra, rb)
        labels[y0:y1] = glob
        prev_last = glob[-1].copy()
        offset += n - 1
    total = np.zeros(offset + 1, np.int64)
    roots = np.array([find(i) for i in range(offset + 1)], np.int64)
    np.add.at(total, roots, np.asarray(areas, np.int64))
    keep = total[roots] >= min_area
    keep[0] = False
    for y0, y1 in _strips(h, rows):
        cancel.check()
        mask[y0:y1] = keep[np.asarray(labels[y0:y1])]
    del labels


def tiled_difference(reference, moving_registered, valid, method: str = 'baseline', threshold: float = 20.0,
                     budget_bytes: int = 256 * 2**20, radius: int = 1, min_area: int = 9,
                     out_path: str | Path | None = None, temp_dir: str | Path | None = None,
                     cancel: CancelToken | None = None, progress: ProgressFn = noop_progress,
                     rows: int | None = None, with_difference: bool = False) -> TiledResult:
    """Маска различий по полосам. Результат — memmap .npy в ``out_path`` (или во временном каталоге).

    ``rows`` задаёт высоту полосы явно (для тестов); иначе она выбирается по ``budget_bytes``.
    ``with_difference`` — дополнительно вернуть карту модуля различия (uint8 HxW в памяти; вне ``valid`` — 0):
    для baseline — максимум |a−b| по каналам, для robust — признаковая разность d (как в ``change2``).
    """
    if method not in TILED_METHODS:
        raise ValueError(tr('Блочный режим поддерживает методы: {methods}', methods=TILED_METHODS))
    cancel = cancel or CancelToken()
    ref, mov = reference, moving_registered
    if ref.shape != mov.shape or ref.dtype != np.uint8 or mov.dtype != np.uint8 or ref.ndim != 3:
        raise ValueError(tr('Ожидаются uint8 HxWx3 одинакового размера'))
    if tuple(valid.shape) != tuple(ref.shape[:2]):
        raise ValueError(tr('Маска валидности не совпадает по размеру'))
    if method == 'robust':
        c2.validate(np.zeros((1, 1, 3), np.uint8), np.zeros((1, 1, 3), np.uint8), np.ones((1, 1), bool),
                    threshold, radius, min_area)
    h, w = ref.shape[:2]
    halo = (c2.MEDIAN_K // 2) + radius + c2.OPEN_K if method == 'robust' else 0
    rows = int(rows) if rows else choose_rows(w, budget_bytes, halo)
    started = time.perf_counter()
    tmp = _Temp(temp_dir)
    final = Path(out_path) if out_path else tmp.dir / 'mask.npy'
    strips = list(_strips(h, rows))
    error: BaseException | None = None
    dmap = np.zeros((h, w), np.uint8) if with_difference else None
    try:
        if method == 'baseline':
            t, otsu = _baseline_passes(ref, mov, valid, final, strips, threshold, cancel, progress, dmap)
        else:
            t, otsu = _robust_passes(ref, mov, valid, final, strips, threshold, radius, min_area, rows,
                                     tmp, cancel, progress, dmap)
    except BaseException as exc:  # noqa: BLE001 — освобождаем memmap и удаляем незавершённые файлы
        error = exc.with_traceback(None)
    import gc
    gc.collect()                       # закрыть memmap промежуточных файлов (Windows блокирует удаление)
    if error is not None:
        tmp.cleanup()
        if out_path and final.exists():
            try:
                os.remove(final)
            except OSError:
                pass
        raise error
    tmp.cleanup(keep=final if final.parent == tmp.dir else None)
    if final.parent != tmp.dir:
        shutil.rmtree(tmp.dir, ignore_errors=True)
    mask = np.load(final, mmap_mode='r')
    return TiledResult(mask, final, t, otsu, rows, len(strips), halo, time.perf_counter() - started,
                       difference=dmap)


def _baseline_passes(ref, mov, valid, final, strips, threshold, cancel, progress, dmap=None):
    h, w = ref.shape[:2]
    mask = np.lib.format.open_memmap(final, mode='w+', dtype=bool, shape=(h, w))
    for i, (y0, y1) in enumerate(strips):
        cancel.check()
        a, b, v = np.asarray(ref[y0:y1]), np.asarray(mov[y0:y1]), _valid_rows(valid, y0, y1)
        mask[y0:y1] = difference_mask(a, b, v, threshold)
        if dmap is not None:
            dmap[y0:y1] = np.where(v, cv2.absdiff(a, b).max(axis=2), 0)
        progress((i + 1) / len(strips), tr('Блок {i}/{n}', i=i + 1, n=len(strips)))
    mask.flush()
    return float(threshold), None


def _robust_passes(ref, mov, valid, final, strips, threshold, radius, min_area, rows, tmp, cancel, progress,
                   dmap=None):
    h, w = ref.shape[:2]
    # --- проход 1: признаки + медиана (halo = MEDIAN_K//2), глобальные гистограммы
    hm = c2.MEDIAN_K // 2
    feat = tmp.array('feat', (h, w, 4), np.uint8)
    joint = np.zeros((2, 256, 256))
    n_total = 4 * len(strips)
    step = 0
    for y0, y1 in strips:
        cancel.check()
        a0, a1 = max(0, y0 - hm), min(h, y1 + hm)
        fa = c2.denoise(c2.features(np.asarray(ref[a0:a1])))[y0 - a0:y1 - a0]
        fb = c2.denoise(c2.features(np.asarray(mov[a0:a1])))[y0 - a0:y1 - a0]
        v = _valid_rows(valid, y0, y1)
        for c in range(2):
            joint[c] += c2.joint_histogram(fa[..., c], fb[..., c], v)
        feat[y0:y1, :, :2] = fa
        feat[y0:y1, :, 2:] = fb
        step += 1
        progress(step / n_total, tr('Признаки и гистограммы'))
    luts = [c2.robust_linear_lut(joint[c])[0] for c in range(2)]
    # --- проход 2: разность с локальным минимумом (halo = radius), гистограмма для Otsu
    diff = tmp.array('diff', (h, w), np.uint8)
    hist_d = np.zeros(256)
    for y0, y1 in strips:
        cancel.check()
        a0, a1 = max(0, y0 - radius), min(h, y1 + radius)
        block = np.array(feat[a0:a1])
        ds = [c2.local_min_diff(block[..., c], luts[c][block[..., 2 + c]], radius) for c in range(2)]
        d = np.maximum(ds[0], ds[1])[y0 - a0:y1 - a0]
        diff[y0:y1] = d
        vd = _valid_rows(valid, y0, y1)
        hist_d += c2.histogram(d, vd)
        if dmap is not None:
            dmap[y0:y1] = np.where(vd, d, 0)
        step += 1
        progress(step / n_total, tr('Разность'))
    otsu = c2.otsu_from_hist(hist_d)
    t = c2.effective_threshold(otsu, float(threshold))
    # --- проход 3: порог + открытие 3×3 (halo = OPEN_K)
    mask = np.lib.format.open_memmap(final, mode='w+', dtype=bool, shape=(h, w))
    ho = c2.OPEN_K
    for y0, y1 in strips:
        cancel.check()
        a0, a1 = max(0, y0 - ho), min(h, y1 + ho)
        v = _valid_rows(valid, a0, a1)
        raw = (np.array(diff[a0:a1]) > t) & v
        mask[y0:y1] = (c2.open3(raw) & v)[y0 - a0:y1 - a0]
        step += 1
        progress(step / n_total, tr('Порог и морфология'))
    # --- проход 4: min_area по глобальным связным областям
    _cc_filter(mask, int(min_area), rows, tmp, cancel)
    progress(1.0, tr('Готово'))
    mask.flush()
    return t, otsu


def monolithic_difference(reference, moving_registered, valid, method: str = 'baseline', threshold: float = 20.0,
                          radius: int = 1, min_area: int = 9) -> np.ndarray:
    """Монолитный эталон для сравнения с блочной обработкой."""
    if method == 'baseline':
        return difference_mask(np.asarray(reference), np.asarray(moving_registered), np.asarray(valid, bool), threshold)
    if method == 'robust':
        return c2.robust_change(np.asarray(reference), np.asarray(moving_registered), np.asarray(valid, bool),
                                threshold, radius, min_area, with_polygons=False).mask
    raise ValueError(tr('Метод: {methods}', methods=TILED_METHODS))
