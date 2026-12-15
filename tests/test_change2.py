"""CT-05, CT-13: метод robust на синтетических эталонных масках (СИНТЕТИКА, не реальная валидация)."""
import importlib.util
import unittest
from pathlib import Path

import numpy as np

from cartalyze.analysis import METHODS, AnalysisParams, run_analysis
from cartalyze.change2 import features, joint_histogram, otsu_from_hist, robust_change, robust_linear_lut
from cartalyze.demo import make_pair
from cartalyze.metrics import mask_metrics

_spec = importlib.util.spec_from_file_location('bench_change', Path(__file__).resolve().parents[1] / 'tools' / 'bench_change.py')
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


class RobustUnitTests(unittest.TestCase):
    def test_features_channel_permutation_invariant(self):
        rng = np.random.default_rng(0)
        img = rng.integers(0, 256, (20, 30, 3), dtype=np.uint8)
        np.testing.assert_array_equal(features(img), features(img[..., [2, 0, 1]]))

    def test_linear_normalization_recovers_model(self):
        rng = np.random.default_rng(1)
        a = rng.integers(20, 200, (100, 100), dtype=np.uint8)
        b = np.clip(np.round(0.8 * a + 30), 0, 255).astype(np.uint8)
        b[:10, :10] = 255                              # меньшинство изменённых пикселей
        lut, model = robust_linear_lut(joint_histogram(a, b, np.ones(a.shape, bool)))
        self.assertAlmostEqual(model['k'], 1 / 0.8, delta=0.02)
        self.assertLessEqual(np.abs(lut[b[10:, 10:]].astype(int) - a[10:, 10:]).max(), 2)

    def test_otsu_bimodal(self):
        hist = np.zeros(256)
        hist[10] = 1000
        hist[200] = 100
        self.assertTrue(10 <= otsu_from_hist(hist) < 200)

    def test_nodata_excluded_and_outputs(self):
        ref, mov, _, _ = make_pair()
        valid = np.ones(ref.shape[:2], bool)
        valid[:, 240:] = False
        r = robust_change(ref, mov, valid)
        self.assertFalse(r.mask[:, 240:].any())
        self.assertTrue(r.raw_mask.any())
        self.assertGreaterEqual(r.threshold, 20.0)
        self.assertIn('normalization_models', r.params)
        self.assertGreaterEqual(len(r.polygons), 1)
        with self.assertRaises(ValueError):
            robust_change(ref, mov, valid, threshold=300)

    def test_cancel_checked_between_stages(self):
        """CT-17: отмена срабатывает внутри метода robust, а не только после него."""
        ref, mov, _, _ = make_pair()
        calls = []

        class Stop(Exception):
            pass

        def check():
            calls.append(1)
            if len(calls) == 2:
                raise Stop
        with self.assertRaises(Stop):
            robust_change(ref, mov, np.ones(ref.shape[:2], bool), check=check)
        self.assertEqual(len(calls), 2)

    def test_registered_in_analysis(self):
        self.assertIn('robust', METHODS)
        ref, mov, s, t = make_pair()
        res = run_analysis(ref, mov, AnalysisParams(method='robust'), s, t)
        self.assertEqual(res.statistics['diagnostics']['method'], 'robust')
        self.assertGreater(res.statistics['changed_pixels'], 0)


class SyntheticBenchmarkTests(unittest.TestCase):
    """Пороги приёмки зафиксированы до измерения; данные — синтетика tools/bench_change.py (eval seeds)."""

    def metrics(self, scenario, method='robust', seed=101):
        ref, reg, ov, m, shape, truth = bench.scenario(scenario, seed)
        pred = bench.run_method(method, ref, reg, ov, m, shape) & ov
        return mask_metrics(pred, truth, ov), int((ov & ~truth).sum())

    def test_ct05_against_reference_mask(self):
        mm, _ = self.metrics('noise_changes')
        self.assertGreater(mm['iou'], 0.8)

    def test_ct13_false_positives_separately(self):
        for scen in ('brightness_contrast', 'channel_permutation', 'noise_no_change', 'subpixel_shift'):
            mm, neg = self.metrics(scen)
            self.assertLess(mm['fp'] / neg, 0.005, scen)
        base, neg = self.metrics('channel_permutation', 'baseline')
        self.assertGreater(base['fp'] / neg, 0.01)      # baseline даёт ложные изменения — отмечено отдельно

    def test_no_change_zero(self):
        mm, _ = self.metrics('no_change')
        self.assertEqual(mm['fp'], 0)


if __name__ == '__main__':
    unittest.main()
