"""Дефект 11: поиск признаков по фрагментам полного разрешения даёт ту же регистрацию, что и по целому листу."""
import unittest
from unittest import mock

import cv2
import numpy as np

import cartalyze.automatic as auto


class TiledFeatureTests(unittest.TestCase):
    def test_tiled_matches_whole_image(self):
        rng = np.random.default_rng(3)
        g = cv2.GaussianBlur((rng.random((700, 900)) * 255).astype(np.uint8), (0, 0), 2.0)
        ref = cv2.cvtColor(cv2.equalizeHist(g), cv2.COLOR_GRAY2RGB)
        h, w = ref.shape[:2]
        m = np.array([[1, 0, 7.0], [0, 1, -5.0]])
        mov = cv2.warpAffine(ref, np.linalg.inv(np.vstack([m, [0, 0, 1]]))[:2], (w, h))
        whole = auto.automatic_affine(ref, mov, 'SIFT')
        with mock.patch.object(auto, 'TILED_ABOVE_PX', 10_000), mock.patch.object(auto, 'TILE_CORE', 300):
            pts, desc = auto.detect_features(cv2.cvtColor(ref, cv2.COLOR_RGB2GRAY), 'SIFT', 3500)
            tiled = auto.automatic_affine(ref, mov, 'SIFT')
        self.assertEqual(len(pts), len(desc))
        self.assertTrue(np.allclose(whole.matrix[:, 2], m[:, 2], atol=0.5))
        self.assertTrue(np.allclose(tiled.matrix[:, 2], m[:, 2], atol=0.5))


if __name__ == '__main__':
    unittest.main()
