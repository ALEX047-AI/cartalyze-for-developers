import unittest

import numpy as np

from cartalyze.comparison import difference_mask
from cartalyze.engines import NativeEngine
from cartalyze.stress_experiment import CASES, make_stress_case, score


class StressTests(unittest.TestCase):
    def test_empty_truth(self):
        a = np.zeros((3, 3), bool)
        result = score(a, a, ~a)
        self.assertIsNone(result['iou'])
        self.assertEqual(result['false_positive_rate'], 0)

    def test_false_positive(self):
        a = np.zeros((3, 3), bool)
        b = a.copy(); b[0, 0] = True
        self.assertEqual(score(b, a, ~a)['fp'], 1)

    def test_reproducibility(self):
        x = make_stress_case('combined', 101)
        y = make_stress_case('combined', 101)
        np.testing.assert_array_equal(x[1], y[1])
        self.assertFalse(np.array_equal(x[1], make_stress_case('combined', 202)[1]))

    def test_registration(self):
        for name in CASES:
            with self.subTest(name=name):
                a,b,s,t,v,truth,valid = make_stress_case(name, 101)
                r = NativeEngine().analyze(a,b,s,t,validation=v)
                self.assertLess(r.validation_rmse_px, 1e-8)
                self.assertTrue((valid & r.overlap).any())

    def test_invalid_images(self):
        for a in (np.empty((0, 2)), np.array([[np.nan]]), np.array([[np.inf]])):
            with self.assertRaises(ValueError):
                difference_mask(a, a, np.ones(a.shape, bool))

    def test_domain_exclusion(self):
        a = np.ones((2, 2), bool)
        self.assertEqual(score(a, ~a, ~a)['fp'], 0)
