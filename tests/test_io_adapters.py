"""Адаптеры векторных форматов и каталог источников (ТЗ §6; CT-01, CT-02, CT-03, CT-21)."""
import json
import math
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from shapely.geometry import LineString, MultiPoint, Point, Polygon

from cartalyze.geo import GeoRef, transform_coords
from cartalyze.io_adapters import describe_source, load_vector, save_vector
from cartalyze.io_raster import load_raster, save_geotiff
from cartalyze.io_vector import Feature, FeatureSet, VectorError

ATTRS = [{'имя': 'Дом культуры', 'этажи': 3, 'площадь': 1250.5, 'жилой': False},
         {'имя': 'Школа №1', 'этажи': 4, 'площадь': 980.25, 'жилой': True}]


def polygons(crs='EPSG:4326') -> FeatureSet:
    hole = [(37.61, 55.751), (37.611, 55.751), (37.611, 55.752), (37.61, 55.752)]
    return FeatureSet([
        Feature(Polygon([(37.6, 55.75), (37.62, 55.75), (37.62, 55.76), (37.6, 55.76)], [hole]), dict(ATTRS[0]), 1),
        Feature(Polygon([(37.63, 55.75), (37.64, 55.75), (37.64, 55.755)]), dict(ATTRS[1]), 2)], crs)


def points(crs='EPSG:4326') -> FeatureSet:
    return FeatureSet([Feature(Point(37.6173, 55.7558), dict(ATTRS[0])),
                       Feature(Point(30.3141, 59.9386), dict(ATTRS[1]))], crs)


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()) / 'Проект с пробелами'
        self.dir.mkdir()

    def tearDown(self):
        shutil.rmtree(self.dir.parent, ignore_errors=True)


class GeoJSONTests(TempDirCase):
    def test_ct01_geojson_roundtrip_without_loss(self):
        """CT-01: объекты и атрибуты прочитаны без потерь (включая кириллицу и типы)."""
        p = self.dir / 'здания.geojson'
        save_vector(p, polygons())
        fs = load_vector(p)
        self.assertEqual(fs.crs, 'EPSG:4326')
        self.assertEqual([f.properties for f in fs.features], ATTRS)
        self.assertEqual([f.id for f in fs.features], [1, 2])
        self.assertTrue(fs.features[0].geometry.equals(polygons().features[0].geometry))

    def test_ct02_invalid_geometry_detected_and_described(self):
        """CT-02: «бабочка» (самопересечение) обнаружена и описана."""
        p = self.dir / 'bad.geojson'
        p.write_text(json.dumps({'type': 'FeatureCollection', 'features': [{'type': 'Feature', 'id': 7,
                     'properties': {}, 'geometry': {'type': 'Polygon',
                     'coordinates': [[[0, 0], [1, 1], [1, 0], [0, 1], [0, 0]]]}}]}), encoding='utf-8')
        with self.assertRaises(VectorError) as cm:
            load_vector(p)
        self.assertIn('Self-intersection', str(cm.exception))
        self.assertIn('id=7', cm.exception.issues[0])
        lenient = load_vector(p, strict=False)
        self.assertEqual(len(lenient.features), 0)
        self.assertEqual(len(lenient.issues), 1)

    def test_unknown_crs_preserved_as_none(self):
        p = self.dir / 'pix.geojson'
        w = save_vector(p, points(crs=None))
        self.assertTrue(any('CRS неизвестна' in x for x in w))
        self.assertIsNone(load_vector(p).crs)

    def test_overwrite_requires_confirmation(self):
        p = self.dir / 'a.geojson'
        save_vector(p, points())
        with self.assertRaises(VectorError):
            save_vector(p, points())
        save_vector(p, points(), overwrite=True)

    def test_unavailable_directory_refused(self):
        with self.assertRaises(VectorError) as cm:
            save_vector(self.dir / 'нет такого' / 'x.geojson', points())
        self.assertIn('Каталог недоступен', str(cm.exception))


class CRSControlTests(unittest.TestCase):
    def test_ct03_epsg4326_to_3857_control_values(self):
        """CT-03: контроль по независимой формуле сферического Меркатора (R = 6378137 м)."""
        lon, lat = 37.6173, 55.7558
        r = 6378137.0
        ex = r * math.radians(lon)
        ey = r * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
        got = transform_coords((lon, lat), 'EPSG:4326', 'EPSG:3857')[0]
        self.assertAlmostEqual(got[0], ex, delta=0.01)
        self.assertAlmostEqual(got[1], ey, delta=0.01)
        self.assertAlmostEqual(got[0], 4187538.68, delta=0.5)
        self.assertAlmostEqual(got[1], 7509955.14, delta=0.5)
        back = transform_coords(got, 'EPSG:3857', 'EPSG:4326')[0]
        self.assertAlmostEqual(back[0], lon, places=9)
        self.assertAlmostEqual(back[1], lat, places=9)


class CSVTests(TempDirCase):
    def test_csv_semicolon_decimal_comma_without_crs(self):
        p = self.dir / 'точки.csv'
        p.write_text('Название;Долгота;Широта\nКремль;37,6173;55,7558\nЭрмитаж;30,3141;59,9386\n', encoding='cp1251')
        fs = load_vector(p)
        self.assertIsNone(fs.crs, 'неизвестная CRS не должна назначаться автоматически')
        self.assertTrue(any('CRS не задана' in x for x in fs.issues))
        self.assertAlmostEqual(fs.features[0].geometry.x, 37.6173)
        self.assertEqual(fs.features[1].properties['Название'], 'Эрмитаж')
        self.assertEqual(load_vector(p, crs='EPSG:4326').crs, 'EPSG:4326')

    def test_csv_roundtrip_points_and_wkt(self):
        p = self.dir / 'p.csv'
        w = save_vector(p, points())
        self.assertTrue(any('CRS' in x for x in w))
        fs = load_vector(p, crs='EPSG:4326')
        self.assertEqual([f.properties['имя'] for f in fs.features], ['Дом культуры', 'Школа №1'])
        self.assertEqual(fs.features[1].properties['этажи'], '4')       # CSV: типы -> строки
        self.assertAlmostEqual(fs.features[1].geometry.y, 59.9386)
        q = self.dir / 'poly.csv'
        save_vector(q, polygons())
        fs2 = load_vector(q, crs='EPSG:4326')
        self.assertTrue(fs2.features[0].geometry.equals(polygons().features[0].geometry))

    def test_csv_corrupted(self):
        p = self.dir / 'bad.csv'
        p.write_text('x,y,name\n1,2,a\nабв,3,b\n', encoding='utf-8')
        with self.assertRaises(VectorError):
            load_vector(p)
        self.assertEqual(len(load_vector(p, strict=False).features), 1)
        q = self.dir / 'nocoords.csv'
        q.write_text('a,b\n1,2\n', encoding='utf-8')
        with self.assertRaises(VectorError):
            load_vector(q)


class KMLTests(TempDirCase):
    def test_kml_roundtrip_with_reprojection(self):
        p = self.dir / 'объекты.kml'
        fs3857 = FeatureSet([Feature(Point(*transform_coords((37.6173, 55.7558), 'EPSG:4326', 'EPSG:3857')[0]),
                                     {'name': 'Кремль', 'класс': 'музей'})], 'EPSG:3857')
        w = save_vector(p, fs3857)
        self.assertTrue(any('перепроецированы' in x for x in w))
        fs = load_vector(p)
        self.assertEqual(fs.crs, 'EPSG:4326')
        self.assertAlmostEqual(fs.features[0].geometry.x, 37.6173, places=7)
        self.assertEqual(fs.features[0].properties, {'name': 'Кремль', 'класс': 'музей'})

    def test_kml_polygon_holes_and_attributes_as_text(self):
        p = self.dir / 'poly.kml'
        w = save_vector(p, polygons())
        self.assertTrue(any('как текст' in x for x in w))
        fs = load_vector(p)
        self.assertEqual(fs.features[0].properties['этажи'], '3')
        self.assertEqual(len(fs.features[0].geometry.interiors), 1)
        self.assertTrue(fs.features[0].geometry.equals(polygons().features[0].geometry))

    def test_kml_doctype_rejected_and_corrupted(self):
        p = self.dir / 'xxe.kml'
        p.write_text('<?xml version="1.0"?><!DOCTYPE k [<!ENTITY e SYSTEM "file:///c:/x">]><kml>&e;</kml>',
                     encoding='utf-8')
        with self.assertRaises(VectorError) as cm:
            load_vector(p)
        self.assertIn('DOCTYPE', str(cm.exception))
        q = self.dir / 'broken.kml'
        q.write_text('<kml><Document><Placemark>', encoding='utf-8')
        with self.assertRaises(VectorError):
            load_vector(q)

    def test_kml_unknown_crs_refused(self):
        with self.assertRaises(VectorError):
            save_vector(self.dir / 'x.kml', points(crs=None))


class ShapefileTests(TempDirCase):
    def test_shapefile_polygon_roundtrip(self):
        p = self.dir / 'здания.shp'
        w = save_vector(p, polygons())
        self.assertTrue(any('«площадь» сокращено' in x for x in w))
        for sfx in ('.shx', '.dbf', '.prj', '.cpg'):
            self.assertTrue(p.with_suffix(sfx).is_file(), sfx)
        fs = load_vector(p)
        self.assertEqual(fs.crs, 'EPSG:4326')
        # «площадь» = 14 байт UTF-8 > 10: имя поля сокращается (предупреждение при записи)
        expected = [{('площа' if k == 'площадь' else k): v for k, v in a.items()} for a in ATTRS]
        self.assertEqual([f.properties for f in fs.features], expected)
        for a, b in zip(fs.features, polygons().features, strict=True):
            self.assertTrue(a.geometry.equals(b.geometry))
        self.assertEqual(len(fs.features[0].geometry.interiors), 1)

    def test_shapefile_points_lines_projected(self):
        p = self.dir / 'pts.shp'
        save_vector(p, FeatureSet([Feature(Point(500000, 6000000), {'n': 1}),
                                   Feature(MultiPoint([(1, 2), (3, 4)]), {'n': 2})], 'EPSG:32637'))
        fs = load_vector(p)
        self.assertEqual(fs.crs, 'EPSG:32637')
        self.assertEqual(fs.features[1].geometry.geom_type, 'MultiPoint')
        q = self.dir / 'lines.shp'
        save_vector(q, FeatureSet([Feature(LineString([(0, 0), (1, 1), (2, 0)]), {'улица': 'М-11'})], None))
        fs2 = load_vector(q, strict=True)
        self.assertIsNone(fs2.crs)
        self.assertEqual(fs2.features[0].properties['улица'], 'М-11')
        self.assertTrue(fs2.features[0].geometry.equals(LineString([(0, 0), (1, 1), (2, 0)])))

    def test_shapefile_long_field_name_warned(self):
        fs = FeatureSet([Feature(Point(0, 0), {'очень_длинное_имя_поля': 'x'})], 'EPSG:4326')
        w = save_vector(self.dir / 'long.shp', fs)
        self.assertTrue(any('сокращено' in x for x in w))

    def test_shapefile_mixed_types_refused(self):
        fs = FeatureSet([Feature(Point(0, 0), {}), Feature(LineString([(0, 0), (1, 1)]), {})], 'EPSG:4326')
        with self.assertRaises(VectorError):
            save_vector(self.dir / 'mix.shp', fs)

    def test_shapefile_corrupted(self):
        p = self.dir / 'c.shp'
        save_vector(p, polygons())
        data = p.read_bytes()
        p.write_bytes(data[:len(data) - 40])          # обрезанный файл
        with self.assertRaises(VectorError):
            load_vector(p)
        p.write_bytes(b'\x00' * 120)                  # неверная сигнатура
        with self.assertRaises(VectorError):
            load_vector(p)
        q = self.dir / 'nodbf.shp'
        save_vector(q, polygons())
        os.remove(q.with_suffix('.dbf'))
        with self.assertRaises(VectorError):
            load_vector(q)


class GeoPackageTests(TempDirCase):
    def test_gpkg_roundtrip_types_and_crs(self):
        p = self.dir / 'данные.gpkg'
        save_vector(p, polygons())
        fs = load_vector(p)
        self.assertEqual(fs.crs, 'EPSG:4326')
        self.assertEqual([f.properties for f in fs.features], ATTRS)
        self.assertIsInstance(fs.features[1].properties['жилой'], bool)
        self.assertTrue(fs.features[0].geometry.equals(polygons().features[0].geometry))

    def test_gpkg_projected_and_unknown_crs(self):
        p = self.dir / 'utm.gpkg'
        save_vector(p, FeatureSet([Feature(Point(500000, 6000000), {'a': 'б'})], 'EPSG:32637'))
        self.assertEqual(load_vector(p).crs, 'EPSG:32637')
        q = self.dir / 'none.gpkg'
        save_vector(q, points(crs=None))
        self.assertIsNone(load_vector(q).crs)

    def test_gpkg_source_not_modified_and_corrupted(self):
        p = self.dir / 'ro.gpkg'
        save_vector(p, points())
        before = p.read_bytes()
        load_vector(p)
        self.assertEqual(p.read_bytes(), before)
        bad = self.dir / 'bad.gpkg'
        bad.write_bytes(b'not a sqlite database at all' * 10)
        with self.assertRaises(VectorError):
            load_vector(bad)
        trunc = self.dir / 'trunc.gpkg'
        trunc.write_bytes(before[:200])
        with self.assertRaises(VectorError):
            load_vector(trunc)


class GeoTIFFTests(TempDirCase):
    def test_ct21_geotiff_crs_nodata_coordinates_reopen(self):
        """CT-21: GeoTIFF с CRS и NoData; контроль координат; запись и повторное открытие."""
        arr = np.arange(100 * 80, dtype=np.float32).reshape(80, 100)
        arr[:5, :5] = -9999
        geo = GeoRef.from_bounds(500000, 6000000, 501000, 6000800, 100, 80, 'EPSG:32637')
        p = self.dir / 'рельеф.tif'
        save_geotiff(p, arr, geo, nodata=-9999)
        r = load_raster(p)
        self.assertEqual(r.geo.crs, 'EPSG:32637')
        self.assertEqual(r.nodata, -9999)
        self.assertEqual(int((~r.valid_mask()).sum()), 25)
        np.testing.assert_allclose(r.geo.pixel_to_xy([[0, 0]])[0], [500005, 6000795])   # центр пикселя 10 м
        np.testing.assert_allclose(r.geo.pixel_to_xy([[99, 79]])[0], [500995, 6000005])
        q = self.dir / 'копия.tif'
        save_geotiff(q, r.array, r.geo, r.nodata)
        r2 = load_raster(q)
        self.assertEqual(r2.geo, r.geo)
        self.assertEqual(r2.nodata, -9999)
        np.testing.assert_array_equal(r2.array, arr)
        info = describe_source(p)
        self.assertEqual(info['crs'], 'EPSG:32637')
        self.assertEqual(info['nodata'], -9999)
        self.assertEqual(info['extent'], [500000.0, 6000000.0, 501000.0, 6000800.0])
        self.assertEqual(info['errors'], [])


class DescribeSourceTests(TempDirCase):
    def test_describe_vector_and_errors_never_raise(self):
        p = self.dir / 'v.gpkg'
        save_vector(p, polygons())
        info = describe_source(p)
        self.assertEqual(info['type'], 'vector')
        self.assertEqual(info['features'], 2)
        self.assertEqual(info['crs'], 'EPSG:4326')
        self.assertEqual(len(info['sha256']), 64)
        self.assertIn('имя', info['attributes'])
        bad = self.dir / 'bad.tif'
        bad.write_bytes(b'garbage')
        self.assertTrue(describe_source(bad)['errors'])
        self.assertTrue(describe_source(self.dir / 'нет.shp')['errors'])
        odd = self.dir / 'x.xyz'
        odd.write_text('1')
        self.assertTrue(describe_source(odd)['errors'])
        png = self.dir / 'p.png'
        from PIL import Image
        Image.fromarray(np.zeros((4, 4, 3), np.uint8)).save(png)
        pi = describe_source(png)
        self.assertIsNone(pi['crs'])
        self.assertTrue(any('без геопривязки' in w for w in pi['warnings']))


if __name__ == '__main__':
    unittest.main()
