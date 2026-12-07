import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from cartalyze.analysis import AnalysisParams, run_analysis
from cartalyze.demo import make_pair
from cartalyze.export import EXPORT_EXT, EXPORT_FORMATS, ExportError, export_result
from cartalyze.geo import GeoError, GeoRef
from cartalyze.io_raster import load_raster
from cartalyze.io_vector import load_geojson


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.ref, self.mov, src, dst = make_pair()
        self.geo = GeoRef.from_bounds(500000, 5500000, 504800, 5503200, 480, 320, 'EPSG:32637')
        self.res = run_analysis(self.ref, self.mov, AnalysisParams(), src, dst, reference_geo=self.geo)
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_all_formats_written_and_verified_by_reading_back(self):
        for fmt in EXPORT_FORMATS:
            info = export_result(self.res, self.ref, fmt, self.dir / f'out.{EXPORT_EXT[fmt]}')
            self.assertTrue(info['check']['verified'], fmt)
            self.assertGreater(info['bytes'], 0)

    def test_geotiff_keeps_georeference_and_mask(self):
        export_result(self.res, self.ref, 'geotiff', self.dir / 'm.tif')
        back = load_raster(self.dir / 'm.tif')
        self.assertEqual(back.geo.crs, 'EPSG:32637')
        self.assertEqual(int((back.array > 0).sum()), self.res.statistics['changed_pixels'])

    def test_geojson_area_matches_pixel_area(self):
        export_result(self.res, self.ref, 'geojson', self.dir / 'c.geojson')
        fs = load_geojson(self.dir / 'c.geojson')
        self.assertEqual(fs.crs, 'EPSG:32637')
        area = sum(f.geometry.area for f in fs.features)
        self.assertAlmostEqual(area, self.res.statistics['changed_pixels'] * 100.0, delta=1e-6)   # 10 м x 10 м

    def test_geojson_refused_without_georeference(self):
        res = run_analysis(self.ref, self.mov, AnalysisParams(), *make_pair()[2:])
        with self.assertRaises(GeoError):
            export_result(res, self.ref, 'geojson', self.dir / 'x.geojson')

    def test_json_metadata_and_disclaimer(self):
        export_result(self.res, self.ref, 'json', self.dir / 'm.json')
        data = json.loads((self.dir / 'm.json').read_text(encoding='utf-8'))
        for key in ('cartalyze_version', 'params', 'matrix', 'changes_sha256', 'disclaimer', 'statistics'):
            self.assertIn(key, data)
        self.assertIn('не равны', data['disclaimer'])
        self.assertTrue(np.isfinite(data['fit_rmse_px']))

    def test_unknown_format(self):
        with self.assertRaises(ExportError):
            export_result(self.res, self.ref, 'bmp', self.dir / 'x')


if __name__ == '__main__':
    unittest.main()
