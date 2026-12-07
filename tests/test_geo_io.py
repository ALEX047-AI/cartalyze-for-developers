import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image
from shapely.geometry import box

from cartalyze.geo import GeoError, GeoRef, area_m2, distance_m, transform_coords
from cartalyze.io_raster import RasterError, load_raster, save_geotiff, to_rgb_u8
from cartalyze.io_vector import VectorError, load_geojson, parse_geojson

from .helpers import GEOJSON_OK, write_json


class VectorTests(unittest.TestCase):
    def test_ct01_import_valid_geojson_without_loss(self):
        with tempfile.TemporaryDirectory() as d:
            fs = load_geojson(write_json(Path(d) / 'a.geojson', GEOJSON_OK))
        self.assertEqual(len(fs.features), 2)
        self.assertEqual(fs.features[0].properties, {'name': 'Дом', 'floors': 5})
        self.assertEqual(fs.features[0].geometry.geom_type, 'Polygon')
        self.assertEqual(fs.crs, 'EPSG:4326')

    def test_ct02_invalid_geometry_detected_and_described(self):
        bad = {'type': 'FeatureCollection', 'features': [
            {'type': 'Feature', 'properties': {}, 'geometry': {
                'type': 'Polygon', 'coordinates': [[[0, 0], [1, 1], [1, 0], [0, 1], [0, 0]]]}}]}
        with self.assertRaises(VectorError) as cm:
            parse_geojson(json.dumps(bad))
        self.assertIn('Self-intersection', str(cm.exception))
        self.assertIn('объект #0', cm.exception.issues[0])

    def test_non_strict_keeps_valid_and_reports_rest(self):
        data = json.loads(json.dumps(GEOJSON_OK))
        data['features'].append({'type': 'Feature', 'properties': {}, 'geometry': None})
        fs = parse_geojson(json.dumps(data), strict=False)
        self.assertEqual(len(fs.features), 2)
        self.assertEqual(len(fs.issues), 1)

    def test_broken_inputs(self):
        for text in ('{', '[]', '{"type": "FeatureCollection"}', '{"type":"Point","coordinates":[NaN,1]}'):
            with self.assertRaises(VectorError, msg=text):
                parse_geojson(text)

    def test_legacy_crs_member(self):
        data = {**GEOJSON_OK, 'crs': {'type': 'name', 'properties': {'name': 'urn:ogc:def:crs:EPSG::3857'}}}
        self.assertEqual(parse_geojson(json.dumps(data)).crs, 'EPSG:3857')


class GeoTests(unittest.TestCase):
    def test_ct03_crs_transform_matches_reference_values(self):
        out = transform_coords([[30.0, 50.0]], 'EPSG:4326', 'EPSG:3857')[0]
        # x = R * lambda, R = 6378137 м (формула Web Mercator)
        self.assertAlmostEqual(out[0], 6378137 * np.radians(30.0), places=4)
        self.assertAlmostEqual(out[1], 6446275.841, places=2)
        back = transform_coords([out], 'EPSG:3857', 'EPSG:4326')[0]
        np.testing.assert_allclose(back, [30.0, 50.0], atol=1e-9)

    def test_unknown_or_missing_crs(self):
        with self.assertRaises(GeoError):
            transform_coords([[0, 0]], 'EPSG:999999', 'EPSG:4326')
        with self.assertRaises(GeoError):
            distance_m([0, 0], [1, 1], None)

    def test_distance_and_area_units(self):
        self.assertAlmostEqual(distance_m([37.6173, 55.7558], [30.3351, 59.9343], 'EPSG:4326') / 1000, 634.6, delta=0.5)
        self.assertAlmostEqual(distance_m([0, 0], [300, 400], 'EPSG:32637'), 500.0)
        self.assertAlmostEqual(area_m2(box(0, 0, 100, 50), 'EPSG:32637'), 5000.0)
        self.assertAlmostEqual(area_m2(box(0, 0, 1, 1), 'EPSG:4326') / 1e6, 12308.8, delta=1.0)
        with self.assertRaises(GeoError):
            area_m2(box(0, 0, 1, 1).boundary, 'EPSG:4326')

    def test_georef_pixel_roundtrip(self):
        g = GeoRef.from_bounds(10, 20, 14, 22, 400, 200, 'EPSG:4326')
        xy = g.pixel_to_xy([[0, 0], [399, 199]])
        np.testing.assert_allclose(xy, [[10.005, 21.995], [13.995, 20.005]])
        np.testing.assert_allclose(g.xy_to_pixel(xy), [[0, 0], [399, 199]], atol=1e-9)
        self.assertEqual(g.bounds(400, 200), (10.0, 20.0, 14.0, 22.0))
        with self.assertRaises(GeoError):
            GeoRef((0, 0, 0, 0, 0, 0))


class RasterTests(unittest.TestCase):
    def test_geotiff_roundtrip_preserves_data_crs_and_nodata(self):
        arr = (np.arange(60 * 80 * 3) % 251).astype(np.uint8).reshape(60, 80, 3)
        geo = GeoRef.from_bounds(500000, 5500000, 500800, 5500600, 80, 60, 'EPSG:32637')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'x.tif'
            save_geotiff(p, arr, geo, nodata=0)
            back = load_raster(p)
        np.testing.assert_array_equal(back.array, arr)
        self.assertEqual(back.geo.crs, 'EPSG:32637')
        np.testing.assert_allclose(back.geo.transform, geo.transform)
        self.assertEqual(back.nodata, 0.0)

    def test_nodata_mask(self):
        arr = np.zeros((4, 4), np.uint8)
        arr[1:3, 1:3] = 9
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'n.tif'
            save_geotiff(p, arr, None, nodata=0)
            self.assertEqual(int(load_raster(p).valid_mask().sum()), 4)

    def test_png_jpeg_and_float_normalisation(self):
        with tempfile.TemporaryDirectory() as d:
            for ext in ('png', 'jpg'):
                Image.fromarray(np.full((8, 9, 3), 100, np.uint8)).save(Path(d) / f'a.{ext}')
                self.assertEqual(load_raster(Path(d) / f'a.{ext}').array.shape, (8, 9, 3))
        rgb = to_rgb_u8(np.linspace(100, 200, 16, dtype=np.float32).reshape(4, 4))
        self.assertEqual((rgb.min(), rgb.max(), rgb.shape), (0, 255, (4, 4, 3)))

    def test_bad_rasters_rejected_with_clear_errors(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / 'bad.png').write_bytes(b'not an image')
            (d / 'empty.png').write_bytes(b'')
            (d / 'x.bmp').write_bytes(b'BM')
            Image.fromarray(np.zeros((50, 50, 3), np.uint8)).save(d / 'ok.png')
            for name in ('bad.png', 'empty.png', 'x.bmp', 'missing.png'):
                with self.assertRaises(RasterError, msg=name):
                    load_raster(d / name)
            with self.assertRaisesRegex(RasterError, 'лимит'):
                load_raster(d / 'ok.png', max_pixels=100)


if __name__ == '__main__':
    unittest.main()
