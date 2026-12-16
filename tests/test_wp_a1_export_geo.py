"""WP A1: экспорт карты различий/тепловой карты, перепроецирование, привязка по GCP, world-файлы."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from cartalyze.analysis import AnalysisParams, run_analysis
from cartalyze.demo import make_pair
from cartalyze.export import EXPORT_EXT, EXPORT_FORMATS, EXPORT_LABELS, ExportError, difference_map, export_result
from cartalyze.geo import GeoError, GeoRef, georef_from_gcps, reproject_raster, transform_coords
from cartalyze.io_raster import load_raster, read_world_file, save_png, world_file_path, write_world_file

UTM = GeoRef.from_bounds(500000, 5500000, 504800, 5503200, 480, 320, 'EPSG:32637')   # 10 м/пикс


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.ref, self.mov, src, dst = make_pair()
        self.res = run_analysis(self.ref, self.mov, AnalysisParams(), src, dst, reference_geo=UTM)
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_formats_registered(self):
        for fmt in ('difference', 'heatmap'):
            self.assertIn(fmt, EXPORT_FORMATS)
            self.assertEqual(EXPORT_EXT[fmt], 'png')
        self.assertEqual(set(EXPORT_LABELS), set(EXPORT_FORMATS))

    def test_difference_and_heatmap_png_with_scale(self):
        for fmt in ('difference', 'heatmap'):
            path = self.dir / f'{fmt}.png'
            info = export_result(self.res, self.ref, fmt, path)
            self.assertTrue(info['check']['verified'])
            self.assertEqual(info['check']['image_shape'], [320, 480])
            with Image.open(path) as im:
                arr = np.asarray(im.convert('RGB'))
                meta = json.loads(im.text['cartalyze'])
            self.assertGreater(arr.shape[0], 320)                 # под картой — цветовая шкала
            self.assertEqual(meta['kind'], fmt)
            self.assertEqual(meta['changes_sha256'], self.res.metadata['changes_sha256'])
            legend = arr[320:]
            self.assertGreater(len(np.unique(legend.reshape(-1, 3), axis=0)), 50)   # градиент шкалы
        with Image.open(self.dir / 'difference.png') as im:
            arr = np.asarray(im.convert('RGB'))
        changed = arr[100, 245].astype(int)                         # внутри изменённого прямоугольника
        same = arr[20, 20].astype(int)
        self.assertGreater(changed.sum(), same.sum() + 100)
        with Image.open(self.dir / 'heatmap.png') as im:
            meta = json.loads(im.text['cartalyze'])
        self.assertGreater(meta['vmax'], 0.5)
        self.assertLessEqual(meta['vmax'], 1.0)

    def test_outside_domain_is_gray_and_narrow_image(self):
        res = run_analysis(self.ref, self.mov, AnalysisParams(roi=[200, 60, 300, 140]), *make_pair()[2:])
        export_result(res, self.ref, 'difference', self.dir / 'd.png')
        with Image.open(self.dir / 'd.png') as im:
            arr = np.asarray(im.convert('RGB'))
        self.assertEqual(tuple(arr[10, 10]), (200, 200, 200))
        small_ref = self.ref[:40, :60].copy()
        res2 = run_analysis(small_ref, small_ref, AnalysisParams(), [[0, 0], [59, 0], [0, 39]], [[0, 0], [59, 0], [0, 39]])
        info = export_result(res2, small_ref, 'heatmap', self.dir / 'small.png')
        self.assertTrue(info['check']['verified'])
        self.assertEqual(info['check']['scale'], [0.0, 0.0])

    def test_difference_fallback_for_results_without_field(self):
        old = replace(self.res, difference=None)        # результат из старого проекта
        np.testing.assert_array_equal(difference_map(old, self.ref), self.res.difference)
        self.assertTrue(export_result(old, self.ref, 'difference', self.dir / 'o.png')['check']['verified'])
        with self.assertRaises(ExportError):
            difference_map(old, self.ref[:10])

    def test_verification_detects_corruption(self):
        from cartalyze import export as ex
        canvas = np.zeros((10, 10, 3), np.uint8)
        ex.save_scaled_png(self.dir / 'c.png', canvas, {'vmin': 0, 'vmax': 1, 'changes_sha256': 'x',
                                                        'image_height': 5, 'image_width': 10})
        with self.assertRaises(ExportError):
            ex._verify_scaled_png(self.dir / 'c.png', canvas + 1, (5, 10), 'x')
        with self.assertRaises(ExportError):
            ex._verify_scaled_png(self.dir / 'c.png', canvas, (5, 10), 'другой')


class ReprojectTests(unittest.TestCase):
    def test_utm_wgs84_round_trip(self):
        yy, xx = np.mgrid[0:320, 0:480].astype(np.float32)
        field = (100 + 50 * np.sin(xx / 40.0) + 40 * np.cos(yy / 30.0)).astype(np.float32)
        ll, ll_geo, valid = reproject_raster(field, UTM, 'EPSG:4326', return_mask=True)
        self.assertEqual(ll_geo.crs, 'EPSG:4326')
        self.assertTrue(np.isnan(ll[~valid]).all())
        self.assertGreater(valid.mean(), 0.9)
        # геометрия: точка эталона попадает в ожидаемый пиксель
        pts = np.array([[100.0, 100.0], [300.0, 200.0], [400.0, 30.0]])
        lonlat = transform_coords(UTM.pixel_to_xy(pts), 'EPSG:32637', 'EPSG:4326')
        pix = ll_geo.xy_to_pixel(lonlat)
        for (c, r), (oc, orow) in zip(pix, pts):
            self.assertAlmostEqual(float(ll[int(round(r)), int(round(c))]), float(field[int(orow), int(oc)]), delta=3.0)
        back, back_geo = reproject_raster(ll, ll_geo, 'EPSG:32637', resolution=10.0)
        self.assertEqual(back_geo.crs, 'EPSG:32637')
        self.assertEqual(back_geo.pixel_size, (10.0, 10.0))
        # выборка обратно на сетку исходного растра
        src_px = back_geo.xy_to_pixel(UTM.pixel_to_xy(np.column_stack([xx.ravel(), yy.ravel()])))
        mx = src_px[:, 0].reshape(320, 480).astype(np.float32)
        my = src_px[:, 1].reshape(320, 480).astype(np.float32)
        rt = cv2.remap(back, mx, my, cv2.INTER_LINEAR, borderValue=np.nan)
        inner = np.zeros((320, 480), bool)
        inner[5:-5, 5:-5] = True
        ok = inner & np.isfinite(rt)
        self.assertGreater(ok.mean(), 0.9)
        self.assertLess(float(np.abs(rt[ok] - field[ok]).max()), 4.0)
        self.assertLess(float(np.abs(rt[ok] - field[ok]).mean()), 0.5)

    def test_nearest_preserves_classes_and_types(self):
        cls = np.zeros((320, 480), np.uint8)
        cls[100:200, 150:300] = 7
        out, geo = reproject_raster(cls, UTM, 'EPSG:4326', interpolation='nearest')
        self.assertEqual(out.dtype, np.uint8)
        self.assertEqual(set(np.unique(out).tolist()) - {0, 7}, set())
        rgb = np.dstack([cls, cls, cls])
        out3, _ = reproject_raster(rgb, UTM, 'EPSG:4326', interpolation='nearest', nodata=255)
        self.assertEqual(out3.shape[2], 3)
        self.assertIn(255, np.unique(out3))
        i32 = cls.astype(np.int32) * 1000
        o32, _ = reproject_raster(i32, UTM, 'EPSG:3857', interpolation='nearest')
        self.assertEqual(o32.dtype, np.int32)
        self.assertEqual(set(np.unique(o32).tolist()) - {0, 7000}, set())
        b, _ = reproject_raster(cls > 0, UTM, 'EPSG:3857', interpolation='nearest')
        self.assertEqual(b.dtype, bool)

    def test_errors(self):
        a = np.zeros((10, 10), np.uint8)
        with self.assertRaises(GeoError):
            reproject_raster(a, GeoRef((1, 0, 0, 0, -1, 10)), 'EPSG:4326')        # без CRS
        g = GeoRef((1, 0, 0, 0, -1, 10), 'EPSG:32637')
        with self.assertRaises(GeoError):
            reproject_raster(a, g, 'EPSG:4326', interpolation='cubic')
        with self.assertRaises(GeoError):
            reproject_raster(a, g, 'EPSG:4326', resolution=-1)
        with self.assertRaises(GeoError):
            reproject_raster(a, g, 'EPSG:4326', nodata=float('nan'))
        with self.assertRaises(GeoError):
            reproject_raster(a, g, 'не CRS')


class GeorefTests(unittest.TestCase):
    def test_georef_from_gcps_exact_and_noisy(self):
        pix = np.array([[0, 0], [479, 0], [0, 319], [479, 319], [240, 160]], float)
        world = UTM.pixel_to_xy(pix)
        geo, rmse = georef_from_gcps(pix, world, 'EPSG:32637')
        np.testing.assert_allclose(geo.transform, UTM.transform, atol=1e-6)
        self.assertLess(rmse, 1e-6)
        self.assertEqual(geo.crs, 'EPSG:32637')
        noisy = world + np.array([[3, 0], [0, -3], [-3, 0], [0, 3], [0, 0]])
        _, rmse2 = georef_from_gcps(pix, noisy, 'EPSG:32637')
        self.assertGreater(rmse2, 1.0)
        self.assertLess(rmse2, 3.0)
        rot = GeoRef((8.0, 2.0, 1000.0, 1.5, -9.0, 2000.0), None)
        g2, r2 = georef_from_gcps(pix, rot.pixel_to_xy(pix), None)
        np.testing.assert_allclose(g2.transform, rot.transform, atol=1e-6)

    def test_georef_from_gcps_errors(self):
        with self.assertRaises(GeoError):
            georef_from_gcps([[0, 0], [1, 1]], [[0, 0], [1, 1]], 'EPSG:32637')
        with self.assertRaises(GeoError):
            georef_from_gcps([[0, 0], [1, 1], [2, 2]], [[0, 0], [1, 1], [2, 2]], 'EPSG:32637')
        with self.assertRaises(GeoError):
            georef_from_gcps([[0, 0], [1, 0], [0, 1]], [[0, 0], [1, 0]], 'EPSG:32637')
        with self.assertRaises(GeoError):
            georef_from_gcps([[0, 0], [10, 0], [0, 10]], [[0, 0], [10, 0], [0, 10]], 'не CRS')


class WorldFileTests(unittest.TestCase):
    def test_extensions_and_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for name, ext in (('a.png', '.pgw'), ('b.jpg', '.jgw'), ('c.jpeg', '.jgw'), ('d.tif', '.tfw'),
                              ('e.tiff', '.tfw')):
                self.assertEqual(world_file_path(d / name).suffix, ext)
            self.assertEqual(world_file_path(d / 'f.bmp').suffix, '.bpw')
            img = np.zeros((320, 480, 3), np.uint8)
            save_png(d / 'map.png', img)
            wf = write_world_file(d / 'map.png', UTM)
            self.assertEqual(wf.name, 'map.pgw')
            lines = [float(v) for v in wf.read_text().split()]
            self.assertEqual(lines, [10.0, 0.0, 0.0, -10.0, 500005.0, 5503195.0])   # центр верхнего левого пикселя
            self.assertTrue((d / 'map.prj').is_file())
            back = read_world_file(wf)
            self.assertEqual(back.crs, 'EPSG:32637')
            np.testing.assert_allclose(back.transform, UTM.transform)
            loaded = load_raster(d / 'map.png')
            self.assertEqual(loaded.geo.crs, 'EPSG:32637')
            np.testing.assert_allclose(loaded.geo.transform, UTM.transform)
            rot = GeoRef((8.0, 2.0, 1000.0, 1.5, -9.0, 2000.0), None)
            np.testing.assert_allclose(read_world_file(write_world_file(d / 'r.jpg', rot)).transform, rot.transform)
            self.assertFalse((d / 'r.prj').exists())
            (d / 'bad.pgw').write_text('1 2 3')
            save_png(d / 'bad.png', img)
            self.assertIsNone(load_raster(d / 'bad.png').geo)
            self.assertTrue(any('World-файл' in n for n in load_raster(d / 'bad.png').notes))


if __name__ == '__main__':
    unittest.main()
