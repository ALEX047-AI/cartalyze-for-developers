"""Воспроизводимый эксперимент по manifest (CT-09, CT-18, CT-32, E2E-09)."""
import json
import tempfile
import unittest
from pathlib import Path

from cartalyze.manifest import (
    ManifestError,
    create_manifest,
    load_manifest,
    replay,
    run_manifest,
    save_manifest,
    update_tolerances,
    write_synthetic_inputs,
)


class ManifestTests(unittest.TestCase):
    def _make(self, d: Path, **kw):
        inp = write_synthetic_inputs(d / 'inputs', 'translation', 42)
        p = inp['paths']
        m = create_manifest('тест', p['reference'], p['moving'], d, truth=p['truth'], domain=p['domain'],
                            points=inp['points'], methods=['baseline', 'refined'], repeats=2, **kw)
        return save_manifest(m, d / 'manifest.json')

    def test_run_and_replay_within_tolerances(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            mp = self._make(d)
            r1 = run_manifest(mp)
            self.assertEqual(len(r1['rows']), 4)
            self.assertIsNotNone(r1['rows'][0]['iou'])
            self.assertTrue((Path(r1['directory']) / 'report.md').is_file())
            rep = replay(mp)
            self.assertTrue(rep['ok'], rep)
            self.assertTrue(all(c['same_mask_hash'] for c in rep['checks']))

    def test_tolerances_frozen_after_run(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            mp = self._make(d)
            update_tolerances(mp, {'iou_abs': 0.01})      # до запуска — можно
            run_manifest(mp)
            with self.assertRaises(ManifestError):
                update_tolerances(mp, {'iou_abs': 0.5})
            m = json.loads(mp.read_text(encoding='utf-8'))
            m['tolerances']['iou_abs'] = 0.5                 # ручная правка файла
            mp.write_text(json.dumps(m), encoding='utf-8')
            with self.assertRaises(ManifestError):
                load_manifest(mp)

    def test_input_hash_checked_and_no_truth_no_accuracy(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            inp = write_synthetic_inputs(d / 'inputs', 'identity', 1)
            p = inp['paths']
            m = create_manifest('без эталона', p['reference'], p['moving'], d, points=inp['points'],
                                methods=['baseline'], repeats=1)
            mp = save_manifest(m, d / 'm.json')
            r = run_manifest(mp)
            self.assertFalse(r['has_truth'])
            self.assertNotIn('iou', r['rows'][0])
            p['moving'].write_bytes(p['reference'].read_bytes())
            with self.assertRaises(ManifestError):
                run_manifest(mp)


if __name__ == '__main__':
    unittest.main()
