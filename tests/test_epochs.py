"""Временная шкала: даты слоёв, эпохи A/B, интервал, миграция проектов формата 1."""
import json
import tempfile
import unittest
from pathlib import Path

from cartalyze.project import Project, ProjectError, parse_date

from .helpers import write_pair


class EpochTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ref, self.mov, self.src, self.dst, *_ = write_pair(self.dir / 'm')
        self.p = Project('T')
        self.a = self.p.add_layer(self.mov, 'старая', 'moving')
        self.b = self.p.add_layer(self.ref, 'новая', 'reference')

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_date(self):
        self.assertIsNotNone(parse_date('1897'))
        self.assertIsNotNone(parse_date('1897-05'))
        self.assertIsNotNone(parse_date('2024-02-29'))
        for bad in ('18', '2024-13', '2023-02-29', 'abc', '2024/01/01', ''):
            self.assertIsNone(parse_date(bad), bad)

    def test_no_dates_no_interval(self):
        self.p.set_epochs(self.a.id, self.b.id)
        self.assertIsNone(self.p.epoch_interval_years())     # демонстрационные даты не выдумываются

    def test_interval_and_roundtrip(self):
        self.p.set_date(self.a.id, '1897')
        self.p.set_date(self.b.id, '2024-06-01')
        self.p.set_epochs(self.a.id, self.b.id)
        self.assertAlmostEqual(self.p.epoch_interval_years(), 127.4, delta=0.2)
        f = self.p.save(self.dir / 'e.czproj')
        q = Project.load(f)
        self.assertEqual(q.layer(self.a.id).date, '1897')
        self.assertEqual(q.epochs, {'a': self.a.id, 'b': self.b.id})

    def test_invalid_date_and_unknown_layer(self):
        with self.assertRaises(ProjectError):
            self.p.set_date(self.a.id, '31.12.1897')
        with self.assertRaises(ProjectError):
            self.p.set_epochs('нет-такого', None)

    def test_rename_layer(self):
        self.p.rename_layer(self.a.id, 'Лист 4')
        self.assertEqual(self.p.layer(self.a.id).name, 'Лист 4')
        with self.assertRaises(ProjectError):
            self.p.rename_layer(self.a.id, '  ')

    def test_load_project_format_1(self):
        f = self.p.save(self.dir / 'old.czproj')
        data = json.loads(f.read_text(encoding='utf-8'))
        data['version'] = 1
        data.pop('epochs')
        for layer in data['layers']:
            layer.pop('date')
        f.write_text(json.dumps(data), encoding='utf-8')
        q = Project.load(f)
        self.assertEqual(q.epochs, {'a': None, 'b': None})
        self.assertEqual(q.layer(self.a.id).date, '')

    def test_newer_format_refused(self):
        f = self.p.save(self.dir / 'new.czproj')
        data = json.loads(f.read_text(encoding='utf-8'))
        data['version'] = 99
        f.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaises(ProjectError):
            Project.load(f)


if __name__ == '__main__':
    unittest.main()


class SizeLimitTests(unittest.TestCase):
    def test_oversized_project_and_geojson_refused(self):
        from unittest import mock

        from cartalyze import io_vector, project
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'big.czproj'
            f.write_text('{}', encoding='utf-8')
            with mock.patch.object(project, 'MAX_PROJECT_BYTES', 1):
                with self.assertRaises(ProjectError):
                    Project.load(f)
            g = Path(d) / 'big.geojson'
            g.write_text('{"type":"FeatureCollection","features":[]}', encoding='utf-8')
            with mock.patch.object(io_vector, 'MAX_GEOJSON_BYTES', 5), self.assertRaises(io_vector.VectorError):
                io_vector.load_geojson(g)
