import csv
import json
import tempfile
import unittest
from pathlib import Path

from cartalyze.research import DATA_NOTE, EXPERIMENTS, export_research, run_experiment
from cartalyze.tasks import Cancelled, CancelToken


class ResearchTests(unittest.TestCase):
    def test_registry_matches_executed_experiment(self):
        for key in ('benchmark', 'refinement'):
            r = run_experiment(key, 1)
            self.assertEqual(r.spec.key, key)
            self.assertIn(EXPERIMENTS[key].title, r.header())
            self.assertIn('Синтетические', r.header())
            self.assertGreater(len(r.rows), 0)
            self.assertTrue(all(len(row) == len(r.columns) for row in r.rows))

    def test_reproducible_metrics_and_export_roundtrip(self):
        a, b = run_experiment('refinement', 1), run_experiment('refinement', 1)
        strip = lambda r: [row[:5] for row in r.rows]        # без времени
        self.assertEqual(strip(a), strip(b))
        with tempfile.TemporaryDirectory() as d:
            export_research(a, Path(d) / 'r.csv', 'csv')
            with (Path(d) / 'r.csv').open(encoding='utf-8') as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[0], a.columns)
            self.assertEqual(len(rows) - 1, len(a.rows))
            export_research(a, Path(d) / 'r.json', 'json')
            data = json.loads((Path(d) / 'r.json').read_text(encoding='utf-8'))
            self.assertEqual((data['experiment'], data['data']), ('refinement', DATA_NOTE))
            self.assertIn('opencv', data['meta'])
            with self.assertRaises(ValueError):
                export_research(a, Path(d) / 'x', 'xlsx')

    def test_benchmark_without_qgis_is_stated_not_faked(self):
        r = run_experiment('benchmark', 1)
        names = {row[0]: row for row in r.rows}
        self.assertEqual(names['native'][1], 'ok')
        if names['qgis'][1] != 'ok':
            self.assertEqual(names['qgis'][1], 'unavailable')
            self.assertIn('QGIS', r.summary[0])

    def test_validation_and_cancel(self):
        for bad in (('nope', 1), ('benchmark', 0), ('benchmark', 11)):
            with self.assertRaises(ValueError):
                run_experiment(*bad)
        tok = CancelToken()
        tok.cancel()
        with self.assertRaises(Cancelled):
            run_experiment('benchmark', 1, tok)


if __name__ == '__main__':
    unittest.main()
