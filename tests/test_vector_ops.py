"""Векторные операции (ТЗ §6): фильтр, выбор, пересечение, буфер, индекс, таблица, измерения."""
import math
import unittest

from shapely.geometry import LineString, Point, Polygon, box

from cartalyze.geo import transform_coords
from cartalyze.io_vector import Feature, FeatureSet
from cartalyze.vector_ops import (
    SpatialIndex,
    VectorOpError,
    attribute_table,
    buffer,
    filter_by_attribute,
    intersect,
    measure,
    select_by_bbox,
    select_by_point,
)


def grid(crs='EPSG:32637') -> FeatureSet:
    feats = []
    for i in range(10):
        feats.append(Feature(box(i * 100, 0, i * 100 + 50, 50), {'n': i, 'класс': 'здание' if i % 2 else 'дорога'}, i))
    return FeatureSet(feats, crs)


class FilterSelectTests(unittest.TestCase):
    def test_filter_operators(self):
        fs = grid()
        self.assertEqual(len(filter_by_attribute(fs, {'field': 'n', 'op': '>=', 'value': 7}).features), 3)
        self.assertEqual(len(filter_by_attribute(fs, {'field': 'класс', 'op': '==', 'value': 'здание'}).features), 5)
        self.assertEqual(len(filter_by_attribute(fs, {'field': 'класс', 'op': 'contains', 'value': 'ДОР'}).features), 5)
        self.assertEqual(len(filter_by_attribute(fs, {'field': 'n', 'op': 'in', 'value': [1, 2, 99]}).features), 2)
        self.assertEqual(len(fs.features), 10, 'исходный набор не изменяется')
        with self.assertRaises(VectorOpError):
            filter_by_attribute(fs, {'field': 'нет', 'op': '==', 'value': 1})
        with self.assertRaises(VectorOpError):
            filter_by_attribute(fs, {'field': 'n', 'op': 'exec', 'value': 1})

    def test_spatial_index_selection(self):
        fs = grid()
        self.assertEqual(select_by_bbox(fs, (90, -10, 260, 10)), [1, 2])
        self.assertEqual(select_by_point(fs, 325, 25), [3])
        self.assertEqual(select_by_point(fs, 75, 25), [])
        self.assertEqual(select_by_point(fs, 75, 25, tolerance=30), [0, 1])
        idx = SpatialIndex(fs)
        self.assertEqual(idx.nearest(990, 25), 9)
        with self.assertRaises(VectorOpError):
            idx.query_bbox((10, 0, 0, 10))

    def test_intersect(self):
        fs = grid()
        out = intersect(fs, box(25, 0, 125, 50))
        self.assertEqual([f.id for f in out.features], [0, 1])
        self.assertAlmostEqual(sum(f.geometry.area for f in out.features), 25 * 50 * 2)
        self.assertEqual(out.features[0].properties['класс'], 'дорога')

    def test_attribute_table(self):
        cols, rows = attribute_table(grid())
        self.assertEqual(cols, ['id', 'геометрия', 'n', 'класс'])
        self.assertEqual(rows[3], [3, 'Polygon', 3, 'здание'])


class BufferMeasureTests(unittest.TestCase):
    def test_buffer_projected_known_area(self):
        fs = FeatureSet([Feature(Point(500000, 6000000), {})], 'EPSG:32637')
        out, w = buffer(fs, 100.0, resolution=64)
        self.assertAlmostEqual(out.features[0].geometry.area, math.pi * 100 ** 2, delta=math.pi * 100 ** 2 * 0.002)
        self.assertTrue(w)

    def test_buffer_geographic_in_metres(self):
        fs = FeatureSet([Feature(Point(37.6173, 55.7558), {'имя': 'Кремль'})], 'EPSG:4326')
        out, _ = buffer(fs, 1000.0, resolution=64)
        g = out.features[0].geometry
        m = measure(g, 'EPSG:4326')
        self.assertAlmostEqual(m.area, math.pi * 1000 ** 2, delta=math.pi * 1000 ** 2 * 0.005)
        self.assertEqual(m.area_units, 'м²')
        # северная точка буфера ~ в 1000 м от центра
        north = max(g.exterior.coords, key=lambda c: c[1])
        self.assertAlmostEqual(measure(LineString([(37.6173, 55.7558), north]), 'EPSG:4326').length, 1000, delta=2)
        self.assertEqual(out.features[0].properties, {'имя': 'Кремль'})

    def test_buffer_without_crs_conditional_units(self):
        fs = FeatureSet([Feature(Point(10, 10), {})], None)
        out, w = buffer(fs, 5.0)
        self.assertIn('условных единицах', w[0])
        self.assertIsNone(out.crs)

    def test_measure_known_geometry(self):
        # квадрат 1 км x 1 км в UTM
        sq = box(500000, 6000000, 501000, 6001000)
        m = measure(sq, 'EPSG:32637')
        self.assertAlmostEqual(m.area, 1e6)
        self.assertAlmostEqual(m.length, 4000)
        # тот же квадрат в WGS 84 — геодезическая площадь близка к 1 км² (масштаб UTM ~0.9996)
        corners = transform_coords([(500000, 6000000), (501000, 6000000), (501000, 6001000), (500000, 6001000)],
                                   'EPSG:32637', 'EPSG:4326')
        g = measure(Polygon(corners), 'EPSG:4326')
        self.assertAlmostEqual(g.area, 1e6 / 0.9996 ** 2, delta=1e6 * 0.002)
        # один градус долготы на экваторе ~ 111 319.49 м (WGS 84)
        self.assertAlmostEqual(measure(LineString([(0, 0), (1, 0)]), 'EPSG:4326').length, 111319.49, delta=0.1)
        u = measure(box(0, 0, 2, 3), None)
        self.assertEqual((u.area, u.length), (6.0, 10.0))
        self.assertIn('усл', u.area_units)
        with self.assertRaises(VectorOpError):
            measure(Polygon([(0, 0), (1, 1), (1, 0), (0, 1)]), 'EPSG:32637')


if __name__ == '__main__':
    unittest.main()
