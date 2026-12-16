"""WP A2: историческая реконструкция по трекам объектов на синтетическом демонстрационном проекте."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from cartalyze.demo_project import build_demo_project
from cartalyze.io_vector import load_geojson
from cartalyze.reconstruction import RECON_GROUP, epochs_from_project, reconstruct, save_layer


def _by_id(recon: dict) -> dict:
    return {f['properties']['id']: f['properties'] for f in recon['features']}


class ReconstructionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='cz recon '))
        cls.proj = build_demo_project(cls.tmp / 'demo')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_epochs_from_demo(self):
        eps = epochs_from_project(self.proj)
        self.assertEqual([e['date'] for e in eps], ['1950', '1975', '2000'])
        self.assertEqual(eps[0]['crs'], 'EPSG:32637')

    def test_observed_year(self):
        r = reconstruct(self.proj, 1975)
        self.assertEqual(r['mode'], 'observed')
        self.assertEqual(set(_by_id(r)), {'B1', 'B2', 'L1', 'R1', 'F1'})
        self.assertEqual(set(r['confidence']), {1.0})
        self.assertEqual([b['date'] for b in r['basis']], ['1975'])
        self.assertTrue(r['synthetic'])

    def test_interpolation_between_epochs(self):
        r = reconstruct(self.proj, 1960)
        self.assertEqual(r['mode'], 'interpolation')
        self.assertFalse(r['extrapolation'])
        self.assertEqual([b['date'] for b in r['basis']], ['1950', '1975'])
        p = _by_id(r)
        self.assertEqual(len(r['confidence']), len(r['features']))
        self.assertEqual((p['B1']['status'], p['B1']['confidence']), ('persistent', 0.95))     # без изменений
        self.assertEqual(p['L1']['change_event'], 'area_changed')
        self.assertGreaterEqual(p['L1']['confidence'], 0.85)                                 # есть в обеих эпохах
        self.assertEqual(p['L1']['source_date'], '1950')                                     # ближайшая эпоха
        self.assertAlmostEqual(p['L1']['geometry_confidence'], 0.6)
        self.assertEqual(p['B2']['status'], 'appeared_between')
        self.assertAlmostEqual(p['B2']['confidence'], 0.4)                                   # (1960-1950)/25
        later = _by_id(reconstruct(self.proj, 1970))
        self.assertGreater(later['B2']['confidence'], p['B2']['confidence'])                 # ближе к 1975
        self.assertIn('ближайшей эпохи', r['method'])
        self.assertIn('не интерполирована', r['method'])

    def test_split_and_disappearance(self):
        p = _by_id(reconstruct(self.proj, 1990))
        self.assertEqual({p['B1a']['status'], p['B1b']['status']}, {'split_between'})       # ближе к 2000
        self.assertAlmostEqual(p['B1a']['confidence'], 0.6)
        self.assertNotIn('B1', p)
        self.assertEqual(p['B2']['status'], 'disappeared_between')
        self.assertAlmostEqual(p['B2']['confidence'], 0.4)                                   # (2000-1990)/25
        early = _by_id(reconstruct(self.proj, 1980))
        self.assertIn('B1', early)                                                          # ближе к 1975
        self.assertGreater(early['B2']['confidence'], p['B2']['confidence'])

    def test_extrapolation_marked_low_confidence(self):
        for year, basis in ((2030, '2000'), (1900, '1950')):
            r = reconstruct(self.proj, year)
            self.assertEqual(r['mode'], 'extrapolation')
            self.assertTrue(r['extrapolation'])
            self.assertIn('ЭКСТРАПОЛЯЦИЯ', r['method'])
            self.assertEqual([b['date'] for b in r['basis']], [basis])
            self.assertTrue(all(c <= 0.3 for c in r['confidence']))
            self.assertTrue(r['warnings'])
        self.assertGreater(reconstruct(self.proj, 2005)['confidence'][0], reconstruct(self.proj, 2050)['confidence'][0])

    def test_min_confidence_and_validation(self):
        r = reconstruct(self.proj, 1960, min_confidence=0.5)
        self.assertNotIn('B2', _by_id(r))
        with self.assertRaises(ValueError):
            reconstruct(self.proj, 1960.5)
        with self.assertRaises(ValueError):
            reconstruct(self.proj, 1960, epochs=[])

    def test_save_layer_geojson_and_not_used_as_epoch(self):
        r = reconstruct(self.proj, 1960)
        out = save_layer(self.proj, r, self.tmp / 'out' / 'recon_1960.json')
        data = json.loads(out.read_text(encoding='utf-8'))
        self.assertEqual(data['type'], 'FeatureCollection')
        self.assertEqual(data['cartalyze_reconstruction']['mode'], 'interpolation')
        fs = load_geojson(out)
        self.assertEqual(fs.crs, 'EPSG:32637')
        self.assertEqual(len(fs.features), len(r['features']))
        self.assertIn('confidence', fs.features[0].properties)
        n = len(self.proj.layers)
        path, layer = save_layer(self.proj, r, self.tmp / 'out' / 'recon_1960b.geojson', add_to_project=True)
        try:
            self.assertEqual(len(self.proj.layers), n + 1)
            self.assertEqual(layer.group, RECON_GROUP)
            layer.date = '1960'                    # даже с датой реконструкция не становится эпохой
            self.assertEqual(len(epochs_from_project(self.proj)), 3)
        finally:
            self.proj.remove_layer(layer.id)


if __name__ == '__main__':
    unittest.main()
