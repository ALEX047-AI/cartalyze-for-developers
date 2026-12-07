import unittest

import numpy as np

from cartalyze.adaptive import adaptive_mask
from cartalyze.engines import NativeEngine
from cartalyze.experiments import make_case
from cartalyze.interpolation import matched_mask


class AdaptiveTests(unittest.TestCase):
    def run_case(self, name):
        a,b,s,t,v,(truth,valid) = make_case(name)
        r = NativeEngine().analyze(a,b,s,t,validation=v)
        mask, info = adaptive_mask(a,r.registered,r.overlap,r.matrix,b.shape[:2])
        self.assertFalse((mask & ~r.overlap).any())
        return a,b,r,mask,info,truth & valid & r.overlap,valid & r.overlap

    def test_clean_cases(self):
        for name in ('identity','translation','rotation','scale','partial_overlap'):
            with self.subTest(name=name):
                a,b,r,mask,info,_,_ = self.run_case(name)
                self.assertEqual(info['effective_threshold'],20)
                np.testing.assert_array_equal(mask,matched_mask(a,r.registered,r.overlap,r.matrix,b.shape[:2]))

    def test_noise(self):
        _,_,r,mask,info,truth,domain = self.run_case('noise')
        self.assertGreater(info['effective_threshold'],20)
        self.assertLess((mask & domain & ~truth).sum(),(r.changes & domain & ~truth).sum())
        self.assertGreater((mask & truth).sum(),.95*truth.sum())

    def test_empty_overlap(self):
        a=np.zeros((20,20,3),np.uint8)
        mask,info=adaptive_mask(a,a,np.zeros((20,20),bool),np.eye(2,3),(20,20))
        self.assertFalse(mask.any())
        self.assertIsNone(info['noise_sigma'])

    def test_invalid_inputs(self):
        a=np.zeros((20,20,3),np.uint8)
        for matrix,trigger in [(np.zeros((2,3)),3),(np.eye(2,3),-1)]:
            with self.assertRaises(ValueError):
                adaptive_mask(a,a,np.ones((20,20),bool),matrix,(20,20),noise_trigger=trigger)

    def test_no_mutation(self):
        a,b,s,t,v,_=make_case('noise')
        r=NativeEngine().analyze(a,b,s,t,validation=v)
        copies=[x.copy() for x in (a,r.registered,r.overlap,r.matrix)]
        adaptive_mask(a,r.registered,r.overlap,r.matrix,b.shape[:2])
        for x,y in zip((a,r.registered,r.overlap,r.matrix),copies):
            np.testing.assert_array_equal(x,y)
