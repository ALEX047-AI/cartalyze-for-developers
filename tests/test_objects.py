"""Анализ объектов: геометрия связных областей маски (не семантическое распознавание)."""
import tempfile
import unittest
from pathlib import Path

import numpy as np

from cartalyze.geo import GeoRef
from cartalyze.objects import COLUMNS, analyze_objects, export_objects_csv


def mask():
    m = np.zeros((100, 120), bool)
    m[10:30, 10:50] = True            # прямоугольник 20x40 = 800
    yy, xx = np.mgrid[0:100, 0:120]
    m[((yy - 70) ** 2 + (xx - 80) ** 2) <= 15 ** 2] = True     # круг r=15
    m[90, 5] = True                   # один пиксель
    return m


class ObjectTests(unittest.TestCase):
    def test_counts_areas_and_shape(self):
        it = analyze_objects(mask())
        self.assertEqual(len(it), 3)
        self.assertEqual(it[0]['pixels'], 800)                   # сортировка по убыванию площади
        rect = next(o for o in it if o['pixels'] == 800)
        circle = next(o for o in it if 650 < o['pixels'] < 750)
        self.assertGreater(circle['compactness'], 0.85)          # круг компактнее
        self.assertLess(rect['compactness'], circle['compactness'])
        self.assertAlmostEqual(rect['solidity'], 1.0, places=2)
        self.assertGreater(rect['elongation'], 1.5)
        self.assertLess(circle['elongation'], 1.2)
        self.assertEqual(rect['bbox'], [10, 10, 40, 20])

    def test_no_georef_no_metres(self):
        it = analyze_objects(mask())
        self.assertTrue(all(o['area_m2'] is None for o in it))
        self.assertTrue(all(o['nearest_unit'] == 'пикс.' for o in it))

    def test_with_georef_metres(self):
        geo = GeoRef.from_bounds(500000, 6000000, 500000 + 4 * 120, 6000000 + 4 * 100, 120, 100, 'EPSG:32637')
        it = analyze_objects(mask(), geo)
        rect = next(o for o in it if o['pixels'] == 800)
        self.assertAlmostEqual(rect['area_m2'], 800 * 16, delta=1)
        self.assertEqual(rect['nearest_unit'], 'м')

    def test_roi_membership_and_min_pixels(self):
        rois = [{'id': 7, 'kind': 'roi', 'rect': [0, 0, 60, 40]}, {'id': 8, 'kind': 'note', 'rect': [0, 0, 5, 5]}]
        it = analyze_objects(mask(), rois=rois, min_pixels=2)
        self.assertEqual(len(it), 2)
        self.assertEqual(next(o for o in it if o['pixels'] == 800)['roi_ids'], [7])

    def test_empty_and_invalid(self):
        self.assertEqual(analyze_objects(np.zeros((5, 5), bool)), [])
        with self.assertRaises(ValueError):
            analyze_objects(np.zeros((5, 5, 3), bool))

    def test_csv(self):
        with tempfile.TemporaryDirectory() as d:
            p = export_objects_csv(analyze_objects(mask()), Path(d) / 'о.csv')
            lines = p.read_text(encoding='utf-8-sig').splitlines()
            self.assertEqual(lines[0].split(';'), COLUMNS)
            self.assertEqual(len(lines), 4)


if __name__ == '__main__':
    unittest.main()
