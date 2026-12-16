"""CT-17: поэтапная (полосовая) обработка robust с проверкой отмены даёт бит-в-бит тот же результат."""
import time
import unittest

import numpy as np

from cartalyze import change2


class BandedEqualityTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        self.a = rng.integers(0, 256, (101, 67, 3), dtype=np.uint8)
        self.b = rng.integers(0, 256, (101, 67, 3), dtype=np.uint8)

    def test_features_banded_equal(self):
        ref = change2.denoise(change2.features(self.a))
        for band in (1, 2, 7, 50, 101, 512):
            np.testing.assert_array_equal(change2.features_banded(self.a, band=band), ref)

    def test_local_min_diff_banded_equal(self):
        fa, fb = self.a[..., 0], self.b[..., 1]
        for r in (0, 1, 2, 3):
            ref = change2.local_min_diff(fa, fb, r)
            for band in (1, 3, 10, 101, 512):
                np.testing.assert_array_equal(change2.local_min_diff_banded(fa, fb, r, band=band), ref)

    def test_robust_change_checks_often(self):
        rng = np.random.default_rng(3)
        a = rng.integers(0, 256, (1300, 200, 3), dtype=np.uint8)
        b = a.copy()
        b[100:300, 50:120] = 30
        calls = []
        res = change2.robust_change(a, b, np.ones(a.shape[:2], bool), check=lambda: calls.append(time.perf_counter()))
        self.assertGreaterEqual(len(calls), 12)       # не менее одной проверки на полосу каждого этапа
        self.assertTrue(res.mask[150:250, 60:110].all())

    def test_cancel_inside_robust(self):
        class Stop(Exception):
            pass
        n = {'k': 0}

        def check():
            n['k'] += 1
            if n['k'] == 3:
                raise Stop
        with self.assertRaises(Stop):
            change2.robust_change(self.a, self.b, np.ones(self.a.shape[:2], bool), check=check)


if __name__ == '__main__':
    unittest.main()
