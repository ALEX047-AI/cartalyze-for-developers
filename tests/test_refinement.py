import unittest

import numpy as np

from cartalyze.refinement import refined_mask
from cartalyze.refinement_experiment import evaluate


class TestRefinement(unittest.TestCase):
    def test_identical(self):
        a = np.zeros((20,20,3), np.uint8)
        self.assertFalse(refined_mask(a,a,np.ones((20,20),bool)).any())
    def test_overlap(self):
        a = np.zeros((20,20,3), np.uint8)
        valid = np.zeros((20,20),bool); valid[5:15,5:15] = True
        result = refined_mask(a,255-a,valid)
        np.testing.assert_array_equal(result,valid)
    def test_invalid(self):
        a = np.zeros((20,20,3), np.uint8)
        with self.assertRaises(ValueError): refined_mask(a,a,np.ones((20,20),bool),radius=-1)
    def test_small_change_loss(self):
        a = np.zeros((20,20,3), np.uint8); b = a.copy(); b[10,10] = 255
        self.assertFalse(refined_mask(a,b,np.ones((20,20),bool)).any())
    def test_noise(self):
        row = evaluate(repeats=1)['cases']['noise']
        self.assertGreater(row['refined']['iou'],row['baseline']['iou'])
