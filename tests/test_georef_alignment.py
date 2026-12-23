"""Совмещение по координатам (registration='georef'): матрица по геопривязке и анализ без опорных точек."""
import unittest

import numpy as np

from cartalyze.analysis import AnalysisParams, run_analysis
from cartalyze.geo import GeoError, GeoRef, alignment_matrix, transform_coords
from cartalyze.registration2 import apply


class AlignmentMatrixTests(unittest.TestCase):
    def test_same_crs_shift_and_scale(self):
        ref = GeoRef((2.0, 0.0, 1000.0, 0.0, -2.0, 5000.0), 'EPSG:32637')
        mov = GeoRef((4.0, 0.0, 1040.0, 0.0, -4.0, 4980.0), 'EPSG:32637')
        m, kind = alignment_matrix(mov, ref, (50, 40))
        self.assertEqual(kind, 'affine')
        pts = np.array([[0, 0], [10, 7], [49, 39]], float)
        expect = ref.xy_to_pixel(mov.pixel_to_xy(pts))
        np.testing.assert_allclose(apply(m, pts), expect, atol=1e-9)

    def test_identity_for_same_grid(self):
        g = GeoRef((2.5, 0.0, 400000.0, 0.0, -2.5, 3700000.0), 'EPSG:26712')
        m, _ = alignment_matrix(g, g, (100, 80))
        np.testing.assert_allclose(m, np.eye(3), atol=1e-12)

    def test_different_crs_homography(self):
        ref = GeoRef((10.0, 0.0, 400000.0, 0.0, -10.0, 3700000.0), 'EPSG:32612')
        lon0, lat0 = transform_coords([[400000.0, 3700000.0]], 'EPSG:32612', 'EPSG:4326')[0]
        mov = GeoRef((1e-4, 0.0, lon0 + 0.002, 0.0, -1e-4, lat0 - 0.002), 'EPSG:4326')
        m, kind = alignment_matrix(mov, ref, (60, 60))
        self.assertEqual(kind, 'homography')
        pts = np.array([[5, 5], [30, 45], [55, 10]], float)
        expect = ref.xy_to_pixel(transform_coords(mov.pixel_to_xy(pts), 'EPSG:4326', 'EPSG:32612'))
        np.testing.assert_allclose(apply(m, pts), expect, atol=0.05)

    def test_crs_only_on_one_map(self):
        with self.assertRaises(GeoError):
            alignment_matrix(GeoRef((1, 0, 0, 0, -1, 0), None), GeoRef((1, 0, 0, 0, -1, 0), 'EPSG:3857'), (5, 5))


class GeorefAnalysisTests(unittest.TestCase):
    def test_run_analysis_georef_finds_change_without_points(self):
        rng = np.random.default_rng(3)
        big = (rng.random((140, 160, 3)) * 60 + 100).astype(np.uint8)
        ref_img = big[10:110, 10:130].copy()                 # эталон — окно (10, 10)
        mov_img = big[30:130, 25:145].copy()                 # совмещаемая — окно (25, 30)
        mov_img[40:60, 40:60] = 250                         # изменение в совмещаемой
        ref_geo = GeoRef((1.0, 0.0, 10.0, 0.0, -1.0, -10.0), 'EPSG:3857')
        mov_geo = GeoRef((1.0, 0.0, 25.0, 0.0, -1.0, -30.0), 'EPSG:3857')
        res = run_analysis(ref_img, mov_img, AnalysisParams(registration='georef', method='baseline'),
                           reference_geo=ref_geo, moving_geo=mov_geo)
        np.testing.assert_allclose(res.matrix[:2, 2], [15, 20], atol=1e-9)
        self.assertEqual(res.params.registration, 'georef')
        changed = np.argwhere(res.changes)
        self.assertGreater(len(changed), 300)
        r0, c0 = changed.min(axis=0)
        self.assertEqual((int(r0), int(c0)), (60, 55))      # 40+20 строк, 40+15 столбцов
        self.assertTrue(any('по координатам' in w for w in res.warnings))

    def test_georef_needs_both_georefs(self):
        img = np.zeros((20, 20, 3), np.uint8)
        with self.assertRaises(ValueError):
            run_analysis(img, img, AnalysisParams(registration='georef'), reference_geo=None, moving_geo=None)


if __name__ == '__main__':
    unittest.main()
