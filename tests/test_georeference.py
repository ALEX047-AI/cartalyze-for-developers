"""Привязка скана по опорным точкам (2.1): восстановление известной привязки, невязки, LOO, GeoTIFF."""
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from cartalyze.geo import GeoRef
from cartalyze.georeference import solve, worst_point, write_geotiff
from cartalyze.io_raster import load_raster


class GeoreferenceTests(unittest.TestCase):
    def setUp(self):
        self.true = GeoRef((2.0, 0.1, 400000.0, 0.05, -2.0, 3700000.0), 'EPSG:26712')
        self.px = np.array([[10, 12], [480, 15], [470, 300], [20, 310], [250, 160], [100, 220]], float)
        self.world = self.true.pixel_to_xy(self.px)

    def test_exact_points_recover_transform(self):
        s = solve(self.px, self.world, 'EPSG:26712')
        np.testing.assert_allclose(s['georef'].transform, self.true.transform, atol=1e-6)
        self.assertLess(s['rmse'], 1e-6)
        self.assertLess(s['loo_rmse'], 1e-6)

    def test_bad_point_found_by_leave_one_out(self):
        w = self.world.copy()
        w[4] += (30.0, -25.0)                                  # ошибка оператора 39 м
        s = solve(self.px, w, 'EPSG:26712')
        self.assertEqual(worst_point(s), 4)
        self.assertGreater(s['loo'][4], 30)
        self.assertGreater(s['loo_rmse'], s['rmse'])

    def test_three_points_no_loo(self):
        s = solve(self.px[:3], self.world[:3], None)
        self.assertIsNone(s['loo'])
        self.assertEqual(s['points'], 3)

    def test_write_geotiff_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'scan.png'
            Image.fromarray((np.random.default_rng(1).random((320, 500, 3)) * 255).astype(np.uint8)).save(src)
            s = solve(self.px, self.world, 'EPSG:26712')
            out = write_geotiff(src, Path(d) / 'scan_geo.tif', s['georef'])
            r = load_raster(out)
            self.assertEqual(r.geo.crs, 'EPSG:26712')
            self.assertEqual(r.array.shape[:2], (320, 500))
            with self.assertRaises(ValueError):
                write_geotiff(src, src, s['georef'])


if __name__ == '__main__':
    unittest.main()


class GeoreferenceCliTests(unittest.TestCase):
    def test_cli_georeference(self):
        import contextlib
        import io
        import json

        from cartalyze.cli import main
        true = GeoRef((2.0, 0.0, 400000.0, 0.0, -2.0, 3700000.0), 'EPSG:26712')
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'scan.png'
            Image.fromarray(np.full((100, 120, 3), 180, np.uint8)).save(src)
            lines = ['col;row;x;y']
            for x, y in ((5, 5), (110, 6), (100, 90), (8, 95)):
                wx, wy = true.pixel_to_xy([[x, y]])[0]
                lines.append(f'{x};{y};{wx};{wy}'.replace('.', ','))
            (Path(d) / 'g.csv').write_text('\n'.join(lines), encoding='utf-8')
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main(['georeference', '--input', str(src), '--gcps', str(Path(d) / 'g.csv'),
                             '--crs', 'EPSG:26712', '--output', str(Path(d) / 'o.tif')])
            self.assertEqual(code, 0)
            out = json.loads(buf.getvalue())
            self.assertEqual(out['points'], 4)
            self.assertLess(out['loo_rmse'], 1e-6)
            self.assertEqual(load_raster(Path(d) / 'o.tif').geo.crs, 'EPSG:26712')
