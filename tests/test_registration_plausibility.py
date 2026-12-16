"""Полевые испытания (дефект 12): авто-регистрация не должна принимать вырожденную модель с «идеальным» RMSE."""
import unittest

import numpy as np

from cartalyze.automatic import check_plausible

SHAPE = (1000, 1200)
GOOD_PTS = np.array([[50, 60], [1100, 80], [1150, 900], [80, 950], [600, 500], [300, 700], [900, 300], [700, 850]], float)


class PlausibilityTests(unittest.TestCase):
    def test_good_similarity_accepted(self):
        check_plausible(np.array([[1.01, 0.02, 3.0], [-0.02, 0.99, -2.0]]), GOOD_PTS, SHAPE, SHAPE)

    def test_three_inliers_rejected(self):
        with self.assertRaisesRegex(ValueError, 'инлайеров'):
            check_plausible(np.eye(2, 3), GOOD_PTS[:3], SHAPE, SHAPE)

    def test_clustered_inliers_rejected(self):
        pts = 500 + np.random.default_rng(0).uniform(0, 20, (30, 2))
        with self.assertRaisesRegex(ValueError, 'малом участке'):
            check_plausible(np.eye(2, 3), pts, SHAPE, SHAPE)

    def test_field_trial_matrix_rejected(self):
        m = np.array([[0.147, 0.462, 686.6], [-11.43, -2.50, 35920]])     # Los Alamitos 1950/1964, ORB, rc.3 до исправления
        with self.assertRaises(ValueError):
            check_plausible(m, GOOD_PTS, SHAPE, SHAPE)

    def test_reflection_and_no_overlap_rejected(self):
        with self.assertRaises(ValueError):
            check_plausible(np.array([[-1.0, 0, 1200], [0, 1, 0]]), GOOD_PTS, SHAPE, SHAPE)
        with self.assertRaisesRegex(ValueError, 'перекрывает'):
            check_plausible(np.array([[1.0, 0, 5000], [0, 1, 0]]), GOOD_PTS, SHAPE, SHAPE)


if __name__ == '__main__':
    unittest.main()
