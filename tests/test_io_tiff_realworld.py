"""Полевые испытания: PixelIsPoint (дефект 3), CRS 32767 (дефект 2), 4-й канал без альфы (дефект 13), чтение
TIFF со сжатием, которому tifffile нужен imagecodecs (дефект 1) — запасной путь через libtiff OpenCV."""
import tempfile
import unittest
from pathlib import Path

import numpy as np
import tifffile

from cartalyze.io_raster import load_raster


def _geokeys(*entries):
    keys = [1, 1, 0, len(entries)]
    for k in entries:
        keys += list(k)
    return (34735, 'H', len(keys), keys, False)


class TiffRealWorldTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, arr, keys, extrasamples=None, compression=None, predictor=None):
        p = self.dir / name
        tags = [(33550, 'd', 3, (1.0, 1.0, 0.0), False), (33922, 'd', 6, (0, 0, 0, 100.0, 200.0, 0), False), keys]
        kw = {}
        if extrasamples is not None:
            kw['extrasamples'] = extrasamples
        tifffile.imwrite(p, arr, extratags=tags, photometric='rgb' if arr.ndim == 3 else 'minisblack',
                         compression=compression, predictor=predictor, **kw)
        return p

    def test_pixel_is_point_shift(self):
        p = self._write('pt.tif', np.zeros((4, 4), np.float32),
                        _geokeys((1024, 0, 1, 2), (1025, 0, 1, 2), (2048, 0, 1, 4326)))
        r = load_raster(p)
        self.assertAlmostEqual(r.geo.transform[2], 99.5)
        self.assertAlmostEqual(r.geo.transform[5], 200.5)

    def test_pixel_is_area_unchanged(self):
        p = self._write('ar.tif', np.zeros((4, 4), np.float32), _geokeys((1025, 0, 1, 1), (2048, 0, 1, 4326)))
        self.assertAlmostEqual(load_raster(p).geo.transform[2], 100.0)

    def test_user_defined_crs_keeps_transform(self):
        p = self._write('ud.tif', np.zeros((4, 4), np.uint8), _geokeys((3072, 0, 1, 32767)))
        r = load_raster(p)
        self.assertIsNotNone(r.geo)
        self.assertIsNone(r.geo.crs)
        self.assertTrue(any('32767' in n for n in r.notes))

    def test_fourth_band_kept_when_not_alpha(self):
        a = np.random.default_rng(0).integers(0, 255, (5, 6, 4), dtype=np.uint8)
        r = load_raster(self._write('nir.tif', a, _geokeys((3072, 0, 1, 32612)), extrasamples=[0]))
        self.assertEqual(r.array.shape[2], 4)
        r = load_raster(self._write('alpha.tif', a, _geokeys((3072, 0, 1, 32612)), extrasamples=[2]))
        self.assertEqual(r.array.shape[2], 3)

    def test_libtiff_fallback_when_tifffile_cannot_decode(self):
        """tifffile без imagecodecs не декодирует JPEG/predictor 3 — пиксели читаются через libtiff OpenCV."""
        from unittest import mock
        img = np.zeros((16, 24, 3), np.uint8)
        img[:, :12] = (200, 40, 30)
        img[:, 12:] = (20, 160, 220)
        p = self._write('rgb.tif', img, _geokeys((2048, 0, 1, 4326)))
        dem = np.linspace(300, 480, 16 * 16, dtype=np.float32).reshape(16, 16)
        q = self._write('dem.tif', dem, _geokeys((2048, 0, 1, 4326)))
        err = ValueError("<COMPRESSION.JPEG: 7> requires the 'imagecodecs' package")
        with mock.patch.object(tifffile.TiffPage, 'asarray', side_effect=err):
            r, d = load_raster(p), load_raster(q)
        self.assertTrue(np.array_equal(r.array, img))          # порядок каналов RGB сохранён
        self.assertTrue(np.allclose(d.array, dem))
        self.assertIsNotNone(r.geo)
        self.assertTrue(any('libtiff' in n for n in r.notes))


if __name__ == '__main__':
    unittest.main()
