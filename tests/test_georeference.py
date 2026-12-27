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


class GeoreferenceModels22Tests(unittest.TestCase):
    """2.2: проективная модель, полином 2-й степени, автоматический выбор, пересчёт скана, узлы сетки."""

    def setUp(self):
        g = np.stack(np.meshgrid(np.linspace(20, 980, 4), np.linspace(30, 770, 4)), -1).reshape(-1, 2)
        self.px = g + np.random.default_rng(3).uniform(-15, 15, g.shape)
        self.h = np.array([[2.0, 0.05, 400000.0], [0.03, -2.0, 3700000.0], [2e-6, 1e-6, 1.0]])

    def proj(self, p):
        u = np.c_[np.asarray(p) + 0.5, np.ones(len(p))] @ self.h.T
        return u[:, :2] / u[:, 2:]

    def test_projective_recovers_homography(self):
        from cartalyze.georeference import PointTransform
        w = self.proj(self.px)
        s = solve(self.px, w, 'EPSG:26712', 'projective')
        self.assertEqual(s['model'], 'projective')
        self.assertLess(s['rmse'], 1e-4)
        self.assertLess(s['loo_rmse'], 1e-4)
        t = PointTransform.fit(self.px, w, 'projective')
        np.testing.assert_allclose(t.pixel_to_xy([[500, 400]]), self.proj([[500, 400]]), atol=1e-4)
        self.assertGreater(solve(self.px, w, 'EPSG:26712', 'affine')['loo_rmse'], 1.0)

    def test_poly2_recovers_quadratic(self):
        x, y = self.px[:, 0] + 0.5, self.px[:, 1] + 0.5
        w = np.c_[400000 + 2 * x + 1e-4 * x * y, 3700000 - 2 * y + 2e-4 * x * x]
        s = solve(self.px, w, None, 'poly2')
        self.assertLess(s['loo_rmse'], 1e-5)

    def test_auto_prefers_simple_model_without_gain(self):
        w = GeoRef((2.0, 0.1, 400000.0, 0.05, -2.0, 3700000.0), None).pixel_to_xy(self.px)
        w = w + np.random.default_rng(5).normal(0, 0.5, w.shape)
        self.assertEqual(solve(self.px, w, None, 'auto')['model'], 'affine')
        s = solve(self.px, self.proj(self.px), None, 'auto')
        self.assertEqual(s['model'], 'projective')
        self.assertEqual(set(s['model_scores']), {'affine', 'projective', 'poly2'})

    def test_auto_with_four_points_is_affine_and_warns(self):
        s = solve(self.px[[0, 3, 12, 15]], self.proj(self.px[[0, 3, 12, 15]]), None, 'auto')
        self.assertEqual(s['model'], 'affine')
        self.assertTrue(any('экстраполяцией' in w for w in s.get('warnings', [])))

    def test_minimum_points_per_model(self):
        from cartalyze.geo import GeoError
        with self.assertRaises(GeoError):
            solve(self.px[:5], self.proj(self.px[:5]), None, 'poly2')

    def test_warp_geotiff_places_pixels_by_model(self):
        from cartalyze.georeference import write_result
        w = self.proj(self.px)
        img = np.full((800, 1000, 3), 255, np.uint8)
        img[395:406, 595:606] = 60                                  # тёмный квадрат с центром (600, 400)
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'scan.png'
            Image.fromarray(img).save(src)
            s = solve(self.px, w, 'EPSG:26712', 'projective')
            out = write_result(src, Path(d) / 'warp.tif', s)
            r = load_raster(out)
            a = np.asarray(r.array)[..., 0].astype(float)
            c0, r0 = np.round(r.geo.xy_to_pixel(self.proj([[600, 400]]))[0]).astype(int)
            win = a[r0 - 25:r0 + 26, c0 - 25:c0 + 26]                # окно вокруг ожидаемого места
            rows, cols = np.nonzero(win < 130)
            self.assertGreater(len(rows), 15)
            self.assertLess(np.hypot(cols.mean() - 25, rows.mean() - 25), 1.0)
            self.assertEqual(a[0, 0], 0)                              # вне скана — 0 (nodata)

    def test_graticule_nodes_and_snap(self):
        from cartalyze.georeference import graticule_nodes, node_directions, snap_node
        corners_ll = np.array([[-112.0, 33.5], [-111.75, 33.5], [-112.0, 33.25], [-111.75, 33.25]])
        geo = GeoRef((0.25 / 900, 0, -112.0 - 50 * 0.25 / 900, 0, -0.25 / 900, 33.5 + 50 * 0.25 / 900), None)
        corners_px = geo.xy_to_pixel(corners_ll)
        nodes = graticule_nodes(corners_px, corners_ll, 5 / 60)
        kinds = [n['kind'] for n in nodes]
        self.assertEqual(len(nodes), 12)
        self.assertEqual(kinds.count('in'), 4)
        self.assertEqual(sorted(k for k in kinds if k != 'in'), ['E', 'E', 'N', 'N', 'S', 'S', 'W', 'W'])
        img = np.full((1000, 1000), 220.0)
        true = geo.xy_to_pixel(np.array([[-112 + 5 / 60, 33.5 - 5 / 60]]))[0] + (3.0, -2.0)   # линии смещены от прогноза
        img[:, int(round(true[0]))] = 40
        img[int(round(true[1])), :] = 40
        node = next(n for n in nodes if np.allclose(n['lonlat'], (-112 + 5 / 60, 33.5 - 5 / 60)))
        self.assertEqual(node['kind'], 'in')
        p = snap_node(img, node, *node_directions(corners_px, corners_ll, node['lonlat']))
        self.assertIsNotNone(p)
        np.testing.assert_allclose(p, np.round(true), atol=0.3)
        self.assertIsNone(snap_node(np.full((1000, 1000), 220.0), node,
                                    *node_directions(corners_px, corners_ll, node['lonlat'])))

    def test_cli_model_and_nodes(self):
        import contextlib
        import io
        import json

        from cartalyze.cli import main
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'scan.png'
            Image.fromarray(np.full((800, 1000, 3), 200, np.uint8)).save(src)
            w = self.proj(self.px)
            lines = ['col;row;x;y'] + [f'{a:.3f};{b:.3f};{c:.3f};{e:.3f}' for (a, b), (c, e) in zip(self.px, w)]
            (Path(d) / 'g.csv').write_text('\n'.join(lines), encoding='utf-8')
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main(['georeference', '--input', str(src), '--gcps', str(Path(d) / 'g.csv'),
                             '--crs', 'EPSG:26712', '--model', 'auto', '--output', str(Path(d) / 'o.tif')])
            self.assertEqual(code, 0)
            out = json.loads(buf.getvalue())
            self.assertEqual(out['model'], 'projective')
            self.assertTrue(Path(out['output']).is_file())
            ll = ['col;row;lon;lat', '10;10;-112;33,5', '990;10;-111,75;33,5', '10;790;-112;33,25', '990;790;-111,75;33,25']
            (Path(d) / 'c.csv').write_text('\n'.join(ll), encoding='utf-8')
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = main(['georeference', '--input', str(src), '--gcps', str(Path(d) / 'c.csv'),
                             '--crs', 'EPSG:4267', '--nodes-step', '5'])
            self.assertEqual(code, 0)
            out = json.loads(buf.getvalue())
            self.assertEqual(len(out['nodes']), 12)
            self.assertFalse(any(n['snapped'] for n in out['nodes']))      # на пустом скане линий нет
