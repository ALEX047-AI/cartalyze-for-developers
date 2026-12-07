import unittest

import numpy as np

from cartalyze.benchmark import benchmark
from cartalyze.experiments import CASES, make_case


class TestExperiments(unittest.TestCase):
    def test_cases(self):
        for name in CASES:
            with self.subTest(name=name):
                a,b,s,t,v,truth = make_case(name)
                r = benchmark(a,b,s,t,validation=v,truth=truth,repeats=1)['engines']['native']
                self.assertEqual(r['status'], 'ok')
                self.assertLess(r['validation_rmse_px'], 1e-8)
                self.assertGreater(r['ground_truth']['iou'], .5)
                self.assertGreater(r['ground_truth']['coverage'], .99)
    def test_seed(self):
        np.testing.assert_array_equal(make_case('noise')[1], make_case('noise')[1])
    def test_partial(self):
        self.assertLess(make_case('partial_overlap')[-1][1].mean(), .8)
    def test_unknown(self):
        with self.assertRaises(ValueError): make_case('unknown')
    def test_invalid_truth(self):
        a,b,s,t,v,_ = make_case('identity')
        with self.assertRaises(ValueError): benchmark(a,b,s,t,truth=(np.zeros((2,2)),np.zeros((2,2))))
