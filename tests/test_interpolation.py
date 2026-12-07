import unittest

import numpy as np

from cartalyze.engines import NativeEngine
from cartalyze.experiments import make_case
from cartalyze.interpolation import matched_mask


class InterpolationTests(unittest.TestCase):
    def test_identity(self):
        a,b,s,t,v,_ = make_case('identity')
        r = NativeEngine().analyze(a,b,s,t,validation=v)
        np.testing.assert_array_equal(matched_mask(a,r.registered,r.overlap,r.matrix,b.shape[:2]), r.changes)

    def test_rotation_and_scale(self):
        for case in ('rotation','scale'):
            with self.subTest(case=case):
                a,b,s,t,v,(truth,valid) = make_case(case)
                r = NativeEngine().analyze(a,b,s,t,validation=v)
                mask = matched_mask(a,r.registered,r.overlap,r.matrix,b.shape[:2])
                domain = valid & r.overlap
                self.assertLess((mask & domain & ~truth).sum(), (r.changes & domain & ~truth).sum())
                self.assertGreater((mask & domain & truth).sum(), .9*(truth & domain).sum())
                self.assertFalse((mask & ~r.overlap).any())

    def test_invalid_matrix(self):
        a = np.zeros((8,8,3), np.uint8)
        with self.assertRaises(ValueError):
            matched_mask(a,a,np.ones((8,8),bool),np.zeros((2,3)),(8,8))

    def test_invalid_shape(self):
        a = np.zeros((8,8,3), np.uint8)
        with self.assertRaises(ValueError):
            matched_mask(a,a,np.ones((8,8),bool),np.eye(2,3),(0,8))
