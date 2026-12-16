"""WP B2: чистые функции — форматирование чисел, измерения, слияние/разделение объектов, области изменений."""
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from cartalyze.editing import AnnotationEditor, EditError, bisect_line, merge_geometries, split_geometry
from cartalyze.geo import GeoRef
from cartalyze.objects import change_regions
from cartalyze.preview3d import CAMERA_PRESETS, Camera, PreviewError, dem_summary, preset_camera
from cartalyze.semantics import region_classes, summarize_evaluation, truth_masks
from cartalyze.statistics import (
    format_area,
    format_fraction,
    format_length,
    format_number,
    format_quantity,
    measure_area,
    measure_azimuth,
    measure_distance,
)

NB = ' '


def rect(x, y, w, h):
    return {'type': 'Polygon', 'coordinates': [[[x, y], [x + w, y], [x + w, y + h], [x, y + h], [x, y]]]}


class FormatTests(unittest.TestCase):
    def test_numbers_without_exponent_and_with_separators(self):
        self.assertEqual(format_number(123456), f'123{NB}456')
        self.assertEqual(format_number(1234567.891, 2), f'1{NB}234{NB}567,89')
        self.assertEqual(format_number(2.5e5), f'250{NB}000')
        self.assertNotIn('e', format_number(1.23e8))
        self.assertEqual(format_number(None), '—')
        self.assertEqual(format_number(float('nan')), '—')
        self.assertEqual(format_number(0.5), '0,5')

    def test_area_units(self):
        self.assertEqual(format_area(250), f'250{NB}м²')
        self.assertEqual(format_area(25_000), f'2,5{NB}га')
        self.assertEqual(format_area(3_450_000), f'3,45{NB}км²')
        self.assertNotIn('m2', format_quantity(10, 'm2'))
        self.assertEqual(format_length(1500), f'1,5{NB}км')
        self.assertEqual(format_length(12), f'12{NB}м')
        self.assertEqual(format_fraction(0.125), f'12,5{NB}%')
        self.assertIn('пикс.', format_quantity(42, 'px'))


class MeasureTests(unittest.TestCase):
    def test_pixels_without_georef(self):
        d = measure_distance([[0, 0], [3, 4], [3, 10]])
        self.assertEqual((d['value'], d['unit']), (11.0, 'px'))
        a = measure_area([[0, 0], [10, 0], [10, 5], [0, 5]])
        self.assertEqual((a['value'], a['perimeter'], a['unit']), (50.0, 30.0, 'px2'))
        self.assertAlmostEqual(measure_azimuth([0, 0], [0, -5])['value'], 0.0)     # вверх
        self.assertAlmostEqual(measure_azimuth([0, 0], [5, 0])['value'], 90.0)     # вправо
        self.assertAlmostEqual(measure_azimuth([0, 0], [0, 5])['value'], 180.0)
        with self.assertRaises(ValueError):
            measure_distance([[0, 0]])
        with self.assertRaises(ValueError):
            measure_area([[0, 0], [1, 1]])

    def test_geodesic_projected_crs(self):
        geo = GeoRef.from_bounds(500000, 6200000, 501000, 6201000, 100, 100, 'EPSG:32637')   # 10 м/пикс
        d = measure_distance([[0, 50], [100, 50]], geo)
        self.assertEqual(d['unit'], 'm')
        self.assertAlmostEqual(d['value'], 1000.0, delta=3.0)        # геодезическое ≈ плоскому на 1 км
        a = measure_area([[0, 0], [100, 0], [100, 100], [0, 100]], geo)
        self.assertAlmostEqual(a['value'], 1e6, delta=1e6 * 0.005)
        az = measure_azimuth([50, 100], [50, 0], geo)                 # на север по сетке UTM
        self.assertLess(min(az['value'], 360 - az['value']), 2.0)

    def test_geodesic_geographic_crs(self):
        geo = GeoRef.from_bounds(30.0, 50.0, 31.0, 51.0, 100, 100, 'EPSG:4326')
        d = measure_distance([[0, 100], [0, 0]], geo)                 # 1° по меридиану ≈ 111 км
        self.assertAlmostEqual(d['value'], 111_200, delta=600)
        az = measure_azimuth([0, 50], [100, 50], geo)                 # на восток
        self.assertAlmostEqual(az['value'], 90.0, delta=1.0)


class EditingMergeSplitTests(unittest.TestCase):
    def make(self):
        return AnnotationEditor([
            {'id': 'a', 'class': 'building', 'geometry': rect(0, 0, 10, 10), 'confidence': 0.9},
            {'id': 'b', 'class': 'building', 'geometry': rect(10, 0, 10, 10), 'confidence': 0.7},
            {'id': 'c', 'class': 'water', 'geometry': rect(50, 50, 5, 5)},
            {'id': 'd', 'class': 'forest', 'geometry': {'type': 'MultiPolygon', 'coordinates': [
                rect(100, 0, 5, 5)['coordinates'], rect(120, 0, 5, 5)['coordinates']]}}], source='test')

    def test_merge_same_class_undo_redo_and_roundtrip(self):
        ed = self.make()
        e = ed.merge(['a', 'b'])
        objs = {o['id']: o for o in ed.effective_objects()}
        self.assertNotIn('a', objs)
        merged = objs[e['target']]
        self.assertEqual(merged['status'], 'merged')
        self.assertEqual(merged['class'], 'building')
        self.assertEqual(merged['geometry']['type'], 'Polygon')
        self.assertEqual(merged['confidence'], 0.7)
        self.assertEqual(len(ed.predictions), 4)                     # предсказание не меняется
        ed2 = AnnotationEditor.from_dict(ed.to_dict())
        self.assertEqual({o['id'] for o in ed2.effective_objects()}, set(objs))
        ed.undo()
        self.assertIn('a', {o['id'] for o in ed.effective_objects()})
        ed.redo()
        self.assertNotIn('a', {o['id'] for o in ed.effective_objects()})

    def test_merge_rejects_different_classes_and_single(self):
        ed = self.make()
        with self.assertRaises(EditError):
            ed.merge(['a', 'c'])
        with self.assertRaises(EditError):
            ed.merge(['a'])
        with self.assertRaises(EditError):
            ed.merge(['a', 'zzz'])
        self.assertFalse(ed.edits)

    def test_split_parts_and_by_line(self):
        ed = self.make()
        e = ed.split('d')
        ids = {o['id'] for o in ed.effective_objects()}
        self.assertTrue({'d.1', 'd.2'} <= ids)
        self.assertNotIn('d', ids)
        with self.assertRaises(EditError):
            ed.split('c')                                            # связный объект без линии
        e2 = ed.split('a', bisect_line(rect(0, 0, 10, 10)))
        parts = e2['data']['parts']
        self.assertEqual(len(parts), 2)
        areas = sorted(p['pixels'] for p in parts)
        self.assertEqual(areas, [50, 50])
        ed.undo()
        ed.undo()
        self.assertEqual({o['id'] for o in ed.effective_objects()}, {'a', 'b', 'c', 'd'})
        self.assertEqual(e['action'], 'split')

    def test_geometry_helpers(self):
        self.assertEqual(merge_geometries([rect(0, 0, 2, 2), rect(5, 5, 2, 2)])['type'], 'MultiPolygon')
        with self.assertRaises(EditError):
            split_geometry(rect(0, 0, 10, 10), [[20, -5], [20, 15]])     # линия мимо объекта
        line = bisect_line(rect(0, 0, 40, 10))                          # длинная ось — X, разрез вертикальный
        self.assertAlmostEqual(line[0][0], 20.0, places=6)
        self.assertAlmostEqual(line[1][0], 20.0, places=6)


class RegionsAndSemanticsTests(unittest.TestCase):
    def test_change_regions_polygons_and_area(self):
        m = np.zeros((60, 80), bool)
        m[10:20, 10:30] = True        # 200 px
        m[40:45, 50:55] = True        # 25 px
        regs = change_regions(m)
        self.assertEqual([r['pixels'] for r in regs], [200, 25])
        self.assertEqual(regs[0]['bbox'], [10, 10, 20, 10])
        self.assertEqual(regs[0]['key'], '10,10,20,10')
        self.assertIsNone(regs[0]['area_m2'])
        self.assertGreaterEqual(len(regs[0]['polygon']), 4)
        geo = GeoRef.from_bounds(500000, 6200000, 500400, 6200300, 80, 60, 'EPSG:32637')   # 5 м/пикс
        self.assertAlmostEqual(change_regions(m, geo)[0]['area_m2'], 200 * 25)
        self.assertEqual(len(change_regions(m, min_pixels=30)), 1)

    def test_region_classes_from_objects(self):
        m = np.zeros((60, 80), bool)
        m[10:20, 10:30] = True
        m[40:45, 50:55] = True
        regs = change_regions(m)
        objs = [{'id': 1, 'class': 'building', 'geometry': rect(8, 8, 25, 15)}]
        self.assertEqual(region_classes(regs, objs, m.shape), ['building', None])

    def test_truth_masks_and_summary(self):
        with tempfile.TemporaryDirectory() as d:
            mk = np.zeros((20, 30), np.uint8)
            mk[2:5, 2:5] = 255
            Image.fromarray(mk).save(Path(d) / '1950_building.png')
            got = truth_masks(d, '1950', (20, 30))
            self.assertEqual(list(got), ['building'])
            self.assertEqual(int(got['building'].sum()), 9)
            self.assertEqual(truth_masks(d, '1950', (10, 10)), {})       # другой размер — не используется
            self.assertEqual(truth_masks(d, '2000'), {})
        rep = {'classes': {'building': {'pixel': {'iou': 0.5}, 'object': {'f1': None}}}}
        self.assertEqual(summarize_evaluation(rep)['mean_pixel_iou'], 0.5)


class Preview3DHelpersTests(unittest.TestCase):
    def test_presets_and_dem_summary(self):
        self.assertEqual(set(CAMERA_PRESETS), {'perspective', 'top', 'low'})
        cam = preset_camera('top', Camera(vertical_scale=3.0))
        self.assertEqual((cam.pitch, cam.vertical_scale), (90.0, 3.0))
        self.assertLess(preset_camera('low').pitch, 30)
        with self.assertRaises(PreviewError):
            preset_camera('nope')
        self.assertTrue(dem_summary(None)['flat'])
        self.assertIn('Плоский режим: нет данных высот', dem_summary(None)['text'])
        dem = np.array([[100.0, 120.0], [np.nan, 150.0]])
        s = dem_summary(dem, 'dem.tif', 'м')
        self.assertEqual((s['min'], s['max'], s['width'], s['height'], s['units']), (100.0, 150.0, 2, 2, 'м'))
        self.assertIn('dem.tif', s['text'])
        self.assertIn('не указаны', dem_summary(dem)['units'])


if __name__ == '__main__':
    unittest.main()
