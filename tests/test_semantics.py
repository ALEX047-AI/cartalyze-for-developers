"""CT-06 / CT-14: выделение объектов и метрики. ВНИМАНИЕ: только СИНТЕТИКА (synthetic=True) —
проверка протокола и регрессии эвристики, не реальная валидация распознавания."""
import unittest

import numpy as np
from shapely.geometry import Point

from cartalyze.io_vector import Feature, FeatureSet
from cartalyze.semantics import (
    CLASSES,
    DEFAULT_METHOD,
    classes_from_attributes,
    detect_objects,
    evaluate_detection,
    make_labeled_synthetic,
    rasterize,
)


class SemanticsTests(unittest.TestCase):
    def test_attribute_classes(self):
        fs = FeatureSet([Feature(Point(0, 0), {'building': 'yes'}, 1),
                         Feature(Point(1, 1), {'highway': 'primary'}, 2),
                         Feature(Point(2, 2), {'категория': 'Лес'}, 3),
                         Feature(Point(3, 3), {'name': 'x'}, 4)])
        out = classes_from_attributes(fs)
        self.assertEqual([o['class'] for o in out], ['building', 'road', 'forest', None])
        self.assertIn('reason', out[3])

    def test_detection_record_contract(self):
        d = make_labeled_synthetic(1)
        self.assertTrue(d['synthetic'])
        # поле method сообщает фактически применённый метод: по умолчанию DEFAULT_METHOD,
        # исходная эвристика доступна явно как method='classic' (heuristic-color)
        for method, expected in ((None, DEFAULT_METHOD), ('classic', 'heuristic-color'), ('pipeline', 'cv-pipeline')):
            objs = detect_objects(d['image'], method=method)
            self.assertTrue(objs)
            self.assertEqual(sorted(o['id'] for o in objs), list(range(1, len(objs) + 1)))
            for o in objs:
                self.assertEqual(set(o) >= {'id', 'class', 'bbox', 'pixels', 'confidence', 'geometry', 'method'}, True)
                self.assertEqual(o['method'], expected)
                self.assertIn(o['class'], CLASSES)
                self.assertTrue(0 <= o['confidence'] <= 1)
                self.assertEqual(o['geometry']['type'], 'Polygon')

    def test_ct14_metrics_on_synthetic_with_noise_and_distractors(self):
        # пороги заданы до измерения: pixel F1 >= 0.9 и object F1 >= 0.8 для каждого класса
        for method in ('classic', 'pipeline'):
            for seed in (1, 2, 3):
                d = make_labeled_synthetic(seed, noise=12, distractors=True)
                rep = evaluate_detection(detect_objects(d['image'], method=method), d['truth'])
                self.assertIn('mAP', rep['protocol'])
                for cls in CLASSES:
                    c = rep['classes'][cls]
                    self.assertGreaterEqual(c['pixel']['f1'], 0.9, (method, seed, cls, c))
                    self.assertGreaterEqual(c['object']['f1'], 0.8, (method, seed, cls, c))

    def test_ct06_false_positives_counted(self):
        d = make_labeled_synthetic(2)
        fake = [{'class': 'building', 'geometry': {'type': 'Polygon', 'coordinates': [
            [[0, 250], [5, 250], [5, 255], [0, 255], [0, 250]]]}}]
        rep = evaluate_detection(fake, {'building': d['truth']['building']})
        b = rep['classes']['building']
        self.assertEqual(b['pixel']['tp'], 0)
        self.assertGreater(b['pixel']['fp'], 0)
        self.assertEqual(b['object']['fp'], 1)
        self.assertEqual(b['object']['recall'], 0.0)

    def test_valid_mask_and_class_filter(self):
        d = make_labeled_synthetic(1)
        valid = np.zeros(d['image'].shape[:2], bool)
        self.assertEqual(detect_objects(d['image'], valid=valid), [])
        for method in ('classic', 'pipeline'):
            self.assertEqual(detect_objects(d['image'], valid=valid, method=method), [])
            only = detect_objects(d['image'], classes=['water'], method=method)
            self.assertTrue(only)
            self.assertTrue(all(o['class'] == 'water' for o in only))
        with self.assertRaises(ValueError):
            detect_objects(d['image'], method='unknown')
        with self.assertRaises(ValueError):
            detect_objects(d['image'], classes=['airport'])
        with self.assertRaises(ValueError):
            detect_objects(np.zeros((5, 5), np.uint8))

    def test_rasterize_roundtrip(self):
        sq = {'class': 'water', 'geometry': {'type': 'Polygon', 'coordinates': [[[2, 2], [7, 2], [7, 7], [2, 7], [2, 2]]]}}
        m = rasterize([sq], (10, 10))
        self.assertEqual(int(m.sum()), 36)


if __name__ == '__main__':
    unittest.main()
