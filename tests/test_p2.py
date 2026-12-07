import unittest

import numpy as np

from cartalyze.demo import make_pair
from cartalyze.engines import NativeEngine


class TestP2(unittest.TestCase):
    def test_affine_registration_with_shift(self):
        a,b,src,dst=make_pair()
        shifted=np.zeros_like(b)
        shifted[12:,18:]=b[:-12,:-18]
        result=NativeEngine().analyze(a,shifted,src+np.array([18,12]),dst)
        self.assertLess(result.fit_rmse_px,1e-8)
        self.assertFalse(result.overlap.all())
        self.assertGreater(int(result.changes.sum()),100)
    def test_incorrect_points(self):
        a,b,src,dst=make_pair()
        with self.assertRaises(ValueError):
            NativeEngine().analyze(a,b,[[1,1],[2,2],[3,3]],[[1,1],[2,2],[3,3]])
