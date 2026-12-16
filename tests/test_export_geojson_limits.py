"""Полевые испытания (дефект 6): GeoJSON-экспорт ограничен по числу контуров и фильтрует мелкие области."""
import unittest
from types import SimpleNamespace

import numpy as np

from cartalyze.export import ExportError, changes_polygons
from cartalyze.geo import GeoRef

GEO = GeoRef((2.5, 0, 500000, 0, -2.5, 3700000), 'EPSG:26912')


class GeoJsonLimitTests(unittest.TestCase):
    def test_too_many_contours_rejected_with_advice(self):
        m = np.zeros((200, 200), bool)
        m[::4, ::4] = True                       # 2500 отдельных пикселей
        with self.assertRaisesRegex(ExportError, 'Слишком много контуров'):
            changes_polygons(SimpleNamespace(changes=m, georef=GEO), max_contours=1000)

    def test_min_pixels_drops_small_regions(self):
        m = np.zeros((100, 100), bool)
        m[10:30, 10:30] = True                   # 400 пикс.
        m[60:63, 60:63] = True                   # 9 пикс.
        r = SimpleNamespace(changes=m, georef=GEO)
        self.assertEqual(len(changes_polygons(r)), 2)
        self.assertEqual(len(changes_polygons(r, min_pixels=20)), 1)


if __name__ == '__main__':
    unittest.main()
