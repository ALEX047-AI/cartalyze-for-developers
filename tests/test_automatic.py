import unittest

import cv2
import numpy as np

from cartalyze.automatic import automatic_affine
from cartalyze.engines import NativeEngine


def sample():
    rng=np.random.default_rng(13)
    image=rng.integers(0,256,(420,520,3),dtype=np.uint8)
    image=cv2.GaussianBlur(image,(3,3),0)
    transform=np.array([[1,0,12],[0,1,8]],dtype=np.float64)
    moving=cv2.warpAffine(image,transform,(520,420))
    return image,moving

class TestAutomatic(unittest.TestCase):
    def test_orb_translation(self):
        ref,moving=sample()
        result=automatic_affine(ref,moving,'ORB')
        self.assertGreater(int(result.inliers.sum()),20)
        self.assertAlmostEqual(result.matrix[0,2],-12,delta=1.5)
        self.assertAlmostEqual(result.matrix[1,2],-8,delta=1.5)
    def test_sift_translation(self):
        ref,moving=sample()
        result=automatic_affine(ref,moving,'SIFT')
        self.assertAlmostEqual(result.matrix[0,2],-12,delta=1)
        self.assertAlmostEqual(result.matrix[1,2],-8,delta=1)
    def test_pipeline(self):
        ref,moving=sample()
        output,metadata=NativeEngine().analyze_auto(ref,moving)
        self.assertEqual(output.changes.shape,ref.shape[:2])
        self.assertEqual(metadata.method,'ORB')
    def test_no_features(self):
        blank=np.zeros((120,120,3),dtype=np.uint8)
        with self.assertRaises(ValueError): automatic_affine(blank,blank)
    def test_invalid_method(self):
        blank=np.zeros((120,120,3),dtype=np.uint8)
        with self.assertRaises(ValueError): automatic_affine(blank,blank,method='BAD')
