"""Обучение распознавания на примерах пользователя (2.1): выбор кусков по точкам, обучение, примеры из правок."""
import unittest

import numpy as np

from cartalyze import cv_examples
from cartalyze.cv_classify import detect
from cartalyze.cv_segment import segment
from cartalyze.cv_synth import make_training_map


class CvExamplesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = make_training_map(5, (320, 320))

    def _points(self, k=6, seed=1):
        rng = np.random.default_rng(seed)
        pts = []
        for c, m in self.d['truth'].items():
            ys, xs = np.nonzero(m)
            if len(ys):
                for j in rng.choice(len(ys), min(k, len(ys)), replace=False):
                    pts.append((xs[j], ys[j], c))
        return pts

    def test_pick_pieces_maps_points_to_pieces(self):
        seg = segment(self.d['image'], min_pixels=12)
        picked = cv_examples.pick_pieces(seg, self._points())
        self.assertGreater(len(picked), 3)
        self.assertTrue(all(0 <= i < len(seg.pieces) for i, _ in picked))
        self.assertEqual(cv_examples.pick_pieces(seg, [(-5, -5, 'road')]), [])
        with self.assertRaises(ValueError):
            cv_examples.pick_pieces(seg, [(1, 1, 'дом')])

    def test_train_and_detect_with_user_model(self):
        X, y = cv_examples.example_data(self.d['image'], self._points())
        model = cv_examples.train(X, y, trees=8)
        items = detect(self.d['image'], model=model)
        self.assertTrue(items)
        self.assertTrue({it['class'] for it in items} <= {'building', 'road', 'water', 'forest'})

    def test_train_needs_two_classes(self):
        with self.assertRaises(ValueError):
            cv_examples.train(np.zeros((0, 3), np.float32), np.zeros(0, np.int64))
        with self.assertRaises(ValueError):
            cv_examples.train(np.zeros((2, 3), np.float32), np.array([1, 1]))

    def test_examples_from_reviewed_objects(self):
        sq = {'type': 'Polygon', 'coordinates': [[[10, 10], [30, 10], [30, 30], [10, 30], [10, 10]]]}
        objs = [{'class': 'building', 'status': 'accepted', 'geometry': sq},
                {'class': 'road', 'status': 'rejected', 'geometry': sq},
                {'class': 'water', 'status': 'predicted', 'geometry': sq}]
        pts = cv_examples.examples_from_objects(objs, (50, 50), per_object=5)
        self.assertEqual(sorted({c for *_, c in pts}), ['building', 'other'])
        self.assertTrue(all(10 <= x <= 30 and 10 <= y <= 30 for x, y, _ in pts))


if __name__ == '__main__':
    unittest.main()
