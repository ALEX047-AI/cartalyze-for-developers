import unittest

import numpy as np

from cartalyze.comparison import difference_mask
from cartalyze.registration import estimate_affine, transform_points


class TestCore(unittest.TestCase):
    def test_affine(self):
        source = [[0, 0], [1, 0], [0, 1], [2, 2]]
        target = [[5, -3], [7, -3], [5, 0], [9, 3]]
        result = estimate_affine(source, target)
        np.testing.assert_allclose(transform_points([[3, 4]], result.matrix), [[11, 9]], atol=1e-10)
        self.assertLess(result.rmse, 1e-10)

    def test_collinear(self):
        with self.assertRaises(ValueError):
            estimate_affine([[0, 0], [1, 1], [2, 2]], [[0, 0], [1, 1], [2, 2]])

    def test_difference_overlap(self):
        a = np.zeros((2, 2), dtype=np.uint8)
        b = np.array([[50, 50], [0, 0]], dtype=np.uint8)
        overlap = np.array([[True, False], [True, True]])
        np.testing.assert_array_equal(difference_mask(a, b, overlap, 20), [[True, False], [False, False]])


if __name__ == '__main__':
    unittest.main()
