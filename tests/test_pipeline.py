import unittest

import numpy as np

from cartalyze.demo import make_pair
from cartalyze.engines import NativeEngine


class TestPipeline(unittest.TestCase):
    def test_synthetic_change(self):
        a,b,src,dst=make_pair()
        result=NativeEngine().analyze(a,b,src,dst)
        self.assertLess(result.fit_rmse_px,1e-8)
        self.assertGreater(result.changes.sum(),1000)
        self.assertTrue(result.overlap.all())
    def test_shift_registration(self):
        a,b,src,dst=make_pair()
        moved=np.zeros_like(b)
        moved[:,10:]=b[:,:-10]
        result=NativeEngine().analyze(a,moved,src+np.array([10,0]),dst)
        self.assertLess(result.fit_rmse_px,1e-8)
        self.assertFalse(result.overlap[:, -1].all())
    def test_validation(self):
        a,b,src,dst=make_pair()
        result=NativeEngine().analyze(a,b,src,dst,validation=(src,dst))
        self.assertLess(result.validation_rmse_px,1e-8)
