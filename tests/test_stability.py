import unittest
from types import SimpleNamespace

import numpy as np

from cartalyze.automatic import automatic_affine
from cartalyze.engines import NativeEngine
from cartalyze.registration import estimate_affine
from cartalyze.result_metadata import capture_metadata


class StabilityTests(unittest.TestCase):
    def test_degenerate_target(self):
        with self.assertRaises(ValueError):
            estimate_affine([[0,0],[1,0],[0,1]], [[0,0],[1,0],[2,0]])
    def test_empty_manual_image(self):
        with self.assertRaises(ValueError):
            NativeEngine().analyze(np.zeros((0,2,3),np.uint8),np.zeros((2,2,3),np.uint8),[],[])
    def test_empty_auto_image(self):
        with self.assertRaises(ValueError):
            automatic_affine(np.zeros((0,2,3),np.uint8),np.zeros((2,2,3),np.uint8))
    def test_manual_snapshot(self):
        pts=[[1,2]]
        report=capture_metadata(20,pts,pts)
        pts[0][0]=9
        self.assertEqual(report['source_points'],[[1.,2.]])
    def test_auto_snapshot(self):
        auto=SimpleNamespace(source_points=np.array([[1,2],[3,4]]),target_points=np.array([[5,6],[7,8]]),inliers=np.array([True,False]))
        report=capture_metadata(20,[],[],auto)
        self.assertEqual(report['source_points'],[[1.,2.]])
        self.assertEqual(report['target_points'],[[5.,6.]])
