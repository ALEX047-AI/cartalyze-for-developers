"""WP A2: результаты экспериментов и прогнозы в проекте, научный HTML-отчёт."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

import numpy as np

from cartalyze import __version__
from cartalyze.forecast import forecast_series, list_forecasts, save_forecast
from cartalyze.project import Project
from cartalyze.research import (
    DATA_NOTE,
    export_report_html,
    list_results,
    result_record,
    run_experiment,
    save_result,
)


class ResearchStorageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_experiment('refinement', 1)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_save_and_list_roundtrip_through_project_file(self):
        proj = Project('Исследование')
        rid = save_result(proj, self.result)
        self.assertTrue(proj.dirty)
        self.assertTrue(rid.startswith('rs-'))
        path = proj.save(self.dir / 'r.czproj')
        loaded = Project.load(path)
        res = list_results(loaded)
        self.assertEqual(len(res), 1)
        r = res[0]
        self.assertEqual((r['id'], r['experiment'], r['repeats']), (rid, 'refinement', 1))
        self.assertEqual(r['columns'], self.result.columns)
        self.assertEqual(len(r['rows']), len(self.result.rows))
        self.assertEqual(r['seeds'], self.result.spec.seeds)
        self.assertTrue(r['synthetic'])
        self.assertEqual(r['data_note'], DATA_NOTE)
        self.assertEqual(r['methodology'], self.result.spec.description)
        list_results(loaded)[0]['rows'].clear()                         # возвращаются копии
        self.assertTrue(list_results(loaded)[0]['rows'])
        self.assertEqual(list_results(Project('пусто')), [])

    def test_html_report_is_self_contained(self):
        proj = Project('x')
        save_result(proj, self.result)
        stored = list_results(proj)
        out = export_report_html([self.result, stored[0]], self.dir / 'отчёт' / 'report.html')
        html = out.read_text(encoding='utf-8')
        self.assertTrue(html.startswith('<!DOCTYPE html>'))
        for needle in (self.result.spec.title, self.result.spec.description, 'Методика', 'Seed',
                       self.result.spec.seeds, __version__, 'Ограничения', 'Синтетические данные', '<svg',
                       'Таблица метрик', 'IoU'):
            self.assertIn(needle, html)
        self.assertEqual(html.count('<svg'), 2)
        self.assertIsNone(re.search(r'<(script|link)\b', html))       # без внешних ресурсов
        self.assertIsNone(re.search(r'(src|href)="https?://', html))
        first = self.result.rows[0][2]
        if isinstance(first, float):
            self.assertIn(f'{first:.4g}', html)
        with self.assertRaises(ValueError):
            export_report_html([], self.dir / 'empty.html')

    def test_manifest_like_result_and_escaping(self):
        rec = {'manifest_id': 'exp-1', 'data_kind': 'real', 'run_id': 'r1', 'environment': {'python': '3.13'},
               'input_hashes': {'reference': 'ab' * 32},
               'rows': [{'method': 'baseline', 'repeat': 0, 'seed': 17, 'iou': 0.5, 'changed_pixels': 10},
                        {'method': '<b>refined</b>', 'repeat': 0, 'seed': 17, 'iou': float('nan'),
                         'changed_pixels': 12}]}
        norm = result_record(rec)
        self.assertFalse(norm['synthetic'])
        self.assertIsNone(norm['rows'][1][norm['columns'].index('iou')])   # NaN -> null
        html = export_report_html([rec], self.dir / 'm.html').read_text(encoding='utf-8')
        self.assertIn('ab' * 32, html)
        self.assertIn('&lt;b&gt;refined&lt;/b&gt;', html)
        self.assertNotIn('<b>refined</b>', html)
        self.assertNotIn('Синтетические данные с известным эталоном; на реальных', html.split('<h2>Содержание')[0])
        with self.assertRaises(ValueError):
            result_record({'что-то': 1})


class ForecastStorageTests(unittest.TestCase):
    def test_save_and_list_with_interval(self):
        years = list(range(1950, 2010, 5))
        rng = np.random.default_rng(1)
        fc = forecast_series([str(y) for y in years], [2.0 * y + rng.normal(0, 1) for y in years], horizon=2)
        proj = Project('Прогноз')
        fid = save_forecast(proj, fc, label='Площадь застройки', metric='м²')
        with tempfile.TemporaryDirectory() as d:
            loaded = Project.load(proj.save(Path(d) / 'f.czproj'))
        items = list_forecasts(loaded)
        self.assertEqual(len(items), 1)
        f = items[0]
        self.assertEqual((f['id'], f['label'], f['model'], f['mode']), (fid, 'Площадь застройки', fc['model'],
                                                                         'experimental'))
        self.assertEqual(len(f['forecast']), 2)
        for pt in f['forecast']:
            self.assertLessEqual(pt['low'], pt['value'])
            self.assertLessEqual(pt['value'], pt['high'])
        self.assertFalse(f['interval']['calibrated'])
        self.assertTrue(any('причинность' in w for w in f['warnings']))
        json.dumps(f)
        for bad in ({}, {'forecast': []}, {'forecast': [{'t': 1, 'value': 2}]},
                    {'forecast': [{'t': 1, 'value': 5, 'low': 6, 'high': 7}]}):
            with self.assertRaises(ValueError):
                save_forecast(proj, bad)
        self.assertEqual(len(list_forecasts(proj)), 1)


if __name__ == '__main__':
    unittest.main()
