"""CT-24: блочная обработка совпадает с монолитным эталоном; отмена удаляет незавершённые файлы; NoData; швы."""
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from cartalyze.tasks import Cancelled, CancelToken
from cartalyze.tiled import choose_rows, monolithic_difference, tiled_difference


def _pair(h=403, w=357, seed=0):
    rng = np.random.default_rng(seed)
    a = np.full((h, w, 3), 240, np.uint8)
    for _ in range(40):
        x, y = rng.integers(0, w - 30), rng.integers(0, h - 30)
        cv2.rectangle(a, (int(x), int(y)), (int(x) + 20, int(y) + 15), tuple(int(v) for v in rng.integers(0, 255, 3)), -1)
    b = a.copy()
    cv2.rectangle(b, (100, 30), (140, 380), (20, 20, 200), -1)     # объект пересекает много полос
    b = np.clip(b + rng.normal(0, 6, b.shape), 0, 255).astype(np.uint8)
    v = np.ones((h, w), bool)
    v[:, :20] = False
    v[200:230, 150:250] = False                                     # NoData внутри
    return a, b, v


class TiledTests(unittest.TestCase):
    def test_equal_to_monolithic(self):
        a, b, v = _pair()
        for method in ('baseline', 'robust'):
            mono = monolithic_difference(a, b, v, method)
            for rows in (32, 41, 100, 403):
                r = tiled_difference(a, b, v, method, rows=rows)
                np.testing.assert_array_equal(np.asarray(r.mask), mono, f'{method} rows={rows}')
                self.assertGreater(r.strips, 0)

    def test_min_area_across_seams(self):
        a = np.full((128, 64, 3), 200, np.uint8)
        b = a.copy()
        b[30:34, 10, :] = 0          # вертикальная линия 4 px длиной пересекает шов на y=32 (площадь 4 < 9)
        b[60:70, 20:22, :] = 0       # 20 px через шов на y=64
        v = np.ones((128, 64), bool)
        mono = monolithic_difference(a, b, v, 'robust', min_area=9)
        r = tiled_difference(a, b, v, 'robust', rows=32, min_area=9)
        np.testing.assert_array_equal(np.asarray(r.mask), mono)

    def test_nodata_and_memmap_input(self):
        a, b, v = _pair(200, 150, 2)
        with tempfile.TemporaryDirectory() as d:
            ma = np.lib.format.open_memmap(Path(d) / 'a.npy', 'w+', np.uint8, a.shape)
            ma[:] = a
            ma.flush()
            ro = np.load(Path(d) / 'a.npy', mmap_mode='r')
            out = Path(d) / 'mask.npy'
            r = tiled_difference(ro, b, v, 'baseline', rows=40, out_path=out)
            self.assertTrue(out.exists())
            self.assertFalse(np.asarray(r.mask)[~v].any())
            del r, ro, ma

    def test_cancel_removes_partial_outputs(self):
        a, b, v = _pair()
        token = CancelToken()
        calls = []

        def progress(f, m):
            calls.append(f)
            if len(calls) == 3:
                token.cancel()
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / 'mask.npy'
            with self.assertRaises(Cancelled):
                tiled_difference(a, b, v, 'robust', rows=32, out_path=out, temp_dir=d, cancel=token, progress=progress)
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_choose_rows_budget(self):
        self.assertEqual(choose_rows(1000, 1, 5), 32)
        self.assertGreater(choose_rows(1000, 512 * 2**20), choose_rows(1000, 64 * 2**20))
        with self.assertRaises(ValueError):
            tiled_difference(np.zeros((4, 4, 3), np.uint8), np.zeros((4, 4, 3), np.uint8), np.ones((4, 4), bool), 'matched')


if __name__ == '__main__':
    unittest.main()
