"""Статистика ROI: контрольные геометрии, известные количества, пустая ROI, нет CRS, экспорт."""
import csv
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from cartalyze.geo import GeoRef
from cartalyze.statistics import (
    dbscan,
    distance_summary,
    export_points_geojson,
    export_statistics_csv,
    kmeans,
    roi_statistics,
    series_by_epoch,
)


def mask_with_squares():
    m = np.zeros((100, 100), bool)
    m[10:20, 10:20] = True      # 100 px
    m[50:55, 50:60] = True      # 50 px
    m[80:82, 80:82] = True      # 4 px
    return m


class StatisticsTests(unittest.TestCase):
    def test_known_counts_without_crs(self):
        s = roi_statistics(mask_with_squares())
        self.assertEqual((s['objects'], s['mask_pixels'], s['denominator_pixels']), (3, 154, 10000))
        self.assertAlmostEqual(s['fraction'], 0.0154)
        self.assertEqual(s['units'], 'px')
        self.assertTrue(any('CRS' in w for w in s['warnings']))

    def test_projected_crs_area(self):
        geo = GeoRef((2.0, 0, 0, 0, -2.0, 0), 'EPSG:3857')     # пиксель 2×2 м
        s = roi_statistics(mask_with_squares(), roi=[0, 0, 30, 30], georef=geo)
        self.assertEqual(s['units'], 'm2')
        self.assertAlmostEqual(s['area'], 400.0)
        self.assertAlmostEqual(s['valid_area'], 3600.0)
        self.assertAlmostEqual(s['density'], 1 / 0.0036)

    def test_polygon_roi_nodata_and_valid(self):
        m = mask_with_squares()
        nd = np.zeros_like(m)
        nd[10:15, :] = True
        roi = {'type': 'Polygon', 'coordinates': [[[0, 0], [40, 0], [40, 40], [0, 40], [0, 0]]]}
        s = roi_statistics(m, roi=roi, nodata_mask=nd)
        self.assertEqual(s['mask_pixels'], 50)
        self.assertGreater(s['nodata_pixels_excluded'], 0)
        valid = np.zeros_like(m)
        s2 = roi_statistics(m, valid=valid)
        self.assertIsNone(s2['fraction'])
        self.assertIn('Пустая ROI', s2['warnings'][0])

    def test_empty_roi(self):
        s = roi_statistics(mask_with_squares(), roi=[500, 500, 10, 10])
        self.assertEqual(s['denominator_pixels'], 0)
        self.assertIsNone(s['fraction'])
        s = roi_statistics(mask_with_squares(), roi=[0, 0, 0, 10])
        self.assertIsNone(s['fraction'])

    def test_clusters_deterministic(self):
        rng = np.random.default_rng(0)
        pts = np.vstack([rng.normal((0, 0), 0.3, (20, 2)), rng.normal((10, 10), 0.3, (20, 2)), [[50, 50]]])
        a, b = dbscan(pts, 1.5, 3, seed=1), dbscan(pts, 1.5, 3, seed=99)
        self.assertEqual((a['clusters'], a['noise']), (2, 1))
        self.assertEqual(a['labels'], b['labels'])
        k1, k2 = kmeans(pts[:40], 2, seed=5), kmeans(pts[:40], 2, seed=5)
        self.assertEqual(k1, k2)
        self.assertEqual(len(set(k1['labels'][:20])), 1)
        d = distance_summary([[0, 0], [3, 4], [10, 0]])
        self.assertAlmostEqual(d['min_nn'], 5.0)
        self.assertIsNone(distance_summary([[0, 0]])['mean_nn'])

    def test_series_and_export(self):
        recs = [{'date': '1990', 'area': 3, 'class': 'лес'}, {'date': '1950', 'area': 1, 'class': 'лес'},
                {'date': 'нет', 'area': 9, 'class': 'лес'}]
        s = series_by_epoch(recs, group_key='class')
        self.assertEqual(s['лес'], {'dates': ['1950', '1990'], 'values': [1.0, 3.0]})
        with tempfile.TemporaryDirectory() as tmp:
            p = export_statistics_csv([{'класс': 'лес', 'площадь': 1.5}], Path(tmp) / 'стат.csv')
            with p.open(encoding='utf-8-sig') as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(rows[0]['класс'], 'лес')
            g = export_points_geojson([[1, 2]], Path(tmp) / 'точки.geojson', [{'имя': 'А'}], 'EPSG:3857')
            fc = json.loads(g.read_text(encoding='utf-8'))
            self.assertEqual(fc['features'][0]['properties']['имя'], 'А')


if __name__ == '__main__':
    unittest.main()
