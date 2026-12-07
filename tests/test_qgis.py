import unittest

import numpy as np

from cartalyze.engines import QGISEngine


class TestQGIS(unittest.TestCase):
    def setUp(self):
        try:
            self.engine = QGISEngine()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        self.a = np.arange(12*16*3,dtype=np.uint8).reshape(12,16,3)
        self.points = np.array([[0,0],[15,0],[0,11],[15,11]],dtype=float)
    def test_identity(self):
        r = self.engine.analyze(self.a,self.a,self.points,self.points,validation=(self.points,self.points))
        np.testing.assert_array_equal(r.registered,self.a)
        self.assertTrue(r.overlap.all())
        self.assertFalse(r.changes.any())
        self.assertLess(r.validation_rmse_px,1e-8)
    def test_translation(self):
        b = np.zeros_like(self.a); b[:,2:] = self.a[:,:-2]
        r = self.engine.analyze(self.a,b,self.points+[2,0],self.points)
        np.testing.assert_array_equal(r.registered[:,:-2],self.a[:,:-2])
        self.assertFalse(r.overlap[:,-2:].any())
        self.assertFalse(r.changes.any())
    def test_degenerate(self):
        with self.assertRaises(ValueError):
            self.engine.analyze(self.a,self.a,[[0,0],[1,0],[2,0]],[[0,0],[1,0],[2,0]])
