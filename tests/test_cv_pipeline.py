"""Модульные тесты конвейера компьютерного зрения (cartalyze/cv_*.py). Детерминированы, быстрые.

Качество распознавания здесь проверяется только на простых синтетических сценах, построенных в самом
тесте; независимая оценка — Tests/cv/eval_cv.py (CV_EVAL.md)."""
import math
import unittest

import cv2
import numpy as np

from cartalyze.cv_classify import FEATURES, LABELS, RandomForest, detect, load_model, model_info, piece_features
from cartalyze.cv_features import (
    colour_layers,
    estimate_paper,
    lab_to_rgb,
    line_response,
    shape_descriptors,
    skeleton_polylines,
    to_lab,
    zhang_suen,
)
from cartalyze.cv_segment import segment
from cartalyze.semantics import detect_objects, evaluate_detection, resolve_method


def _scene(building_rgb, road_rgb, seed=3, size=256):
    """Сцена с заданной символикой зданий/дорог: 6 прямоугольных зданий, две дороги, озеро, лес."""
    rng = np.random.default_rng(seed)
    img = np.full((size, size, 3), (240, 236, 222), np.uint8)
    truth = {c: np.zeros((size, size), np.uint8) for c in ('building', 'road', 'water', 'forest')}

    def put(cls, fn, col):
        m = np.zeros((size, size), np.uint8)
        fn(m)
        for c in truth:
            truth[c][m > 0] = 0
        truth[cls] |= m
        img[m > 0] = col
    put('forest', lambda m: cv2.fillPoly(m, [np.array([[140, 150], [250, 160], [245, 250], [150, 240]])], 1),
        (70, 140, 70))
    put('water', lambda m: cv2.ellipse(m, (60, 200), (45, 30), 10, 0, 360, 1, -1), (80, 130, 210))
    put('road', lambda m: cv2.line(m, (0, 110), (255, 125), 1, 6), road_rgb)
    put('road', lambda m: cv2.line(m, (120, 0), (128, 118), 1, 6), road_rgb)
    for x, y in ((15, 20), (50, 25), (160, 30), (200, 60), (20, 70), (170, 80)):
        w, h = int(rng.integers(14, 24)), int(rng.integers(12, 20))
        put('building', lambda m, x=x, y=y, w=w, h=h: cv2.rectangle(m, (x, y), (x + w, y + h), 1, -1), building_rgb)
    img = np.clip(img + rng.normal(0, 3, img.shape), 0, 255).astype(np.uint8)
    return img, {c: m.astype(bool) for c, m in truth.items()}


class FeatureTests(unittest.TestCase):
    def test_lab_roundtrip(self):
        rgb = np.array([[[10, 200, 30], [250, 250, 250]]], np.uint8)
        back = lab_to_rgb(to_lab(rgb))
        self.assertLessEqual(int(np.abs(back.astype(int) - rgb).max()), 1)

    def test_paper_estimate_ignores_large_objects(self):
        img = np.full((100, 100, 3), (238, 232, 214), np.uint8)
        img[:, :40] = (60, 130, 70)              # 40 % покрыто лесом
        paper, sl, sab = estimate_paper(to_lab(img))
        self.assertLess(float(np.linalg.norm(paper - to_lab(np.uint8([[[238, 232, 214]]]))[0, 0])), 2.0)
        self.assertLess(sl, 1.0)

    def test_colour_layers_count(self):
        img = np.zeros((60, 90, 3), np.uint8)
        img[:, :30] = (200, 50, 40)
        img[:, 30:60] = (40, 60, 200)
        img[:, 60:] = (50, 50, 50)
        lab = to_lab(img)
        labels, centres = colour_layers(lab, np.ones(img.shape[:2], bool))
        self.assertEqual(len(centres), 3)
        self.assertEqual(len(np.unique(labels[:, :30])), 1)
        self.assertNotEqual(labels[0, 0], labels[0, 45])

    def test_zhang_suen_and_polylines(self):
        m = np.zeros((40, 80), bool)
        m[18:23, 5:75] = True
        sk = zhang_suen(m)
        self.assertLessEqual(int(sk.sum(axis=0)[10:70].max()), 1)       # толщина скелета 1 пиксель
        lines = skeleton_polylines(sk)
        self.assertEqual(len(lines), 1)
        xs = [p[0] for p in lines[0]]
        self.assertGreater(max(xs) - min(xs), 55)
        L = np.zeros((50, 50), bool)
        L[5:45, 10:14] = True
        L[41:45, 10:45] = True
        segs = skeleton_polylines(zhang_suen(L), epsilon=1.5)
        total = sum(len(s) for s in segs)
        self.assertLessEqual(total, 6)                                    # Г-образная ось — 3–4 вершины

    def test_line_response_keeps_lines_drops_blobs(self):
        m = np.zeros((100, 100), np.uint8)
        cv2.line(m, (5, 90), (95, 20), 1, 3)
        m[10:16, 10:16] = 1
        lines, _ = line_response(m, 21)
        self.assertGreater(lines[m.astype(bool)].mean(), 0.3)
        self.assertEqual(int(lines[10:16, 10:16].sum()), 0)

    def test_shape_descriptors(self):
        r = np.zeros((40, 100), np.uint8)
        r[10:20, 10:90] = 1
        d = shape_descriptors(r)
        self.assertGreater(d['rectangularity'], 0.95)
        self.assertAlmostEqual(d['elongation'], 8.0, delta=1.0)
        self.assertAlmostEqual(d['width_median'], 10.0, delta=3.0)
        c = np.zeros((80, 80), np.uint8)
        cv2.circle(c, (40, 40), 30, 1, -1)
        dc = shape_descriptors(c)
        self.assertGreater(dc['compactness'], 0.8)
        self.assertLess(dc['elongation'], 1.1)
        self.assertAlmostEqual(dc['rectangularity'], math.pi / 4, delta=0.05)
        ring = c.copy()
        cv2.circle(ring, (40, 40), 15, 0, -1)
        self.assertGreater(shape_descriptors(ring)['holes'], 0.2)


class ForestTests(unittest.TestCase):
    def test_fit_predict_serialize(self):
        rng = np.random.default_rng(0)
        X = rng.normal(0, 1, (600, 4)).astype(np.float32)
        y = (X[:, 0] + 0.5 * X[:, 1] > 0).astype(int) + 2 * (X[:, 2] > 1)
        rf = RandomForest(n_trees=10, max_depth=6, seed=1).fit(X[:400], y[:400], 4)
        acc = (rf.predict_proba(X[400:]).argmax(1) == y[400:]).mean()
        self.assertGreater(acc, 0.85)
        rf2 = RandomForest.from_bytes(rf.to_bytes())
        np.testing.assert_allclose(rf.predict_proba(X[400:]), rf2.predict_proba(X[400:]), atol=1e-3)
        rf3 = RandomForest(n_trees=10, max_depth=6, seed=1).fit(X[:400], y[:400], 4)
        np.testing.assert_array_equal(rf.feat, rf3.feat)                   # детерминированность по seed

    def test_shipped_model_matches_features(self):
        m = load_model()
        self.assertEqual(m.n_classes, len(LABELS))
        self.assertIn('trained_on', model_info())
        self.assertIn('cv_synth', model_info()['trained_on'])


class PipelineTests(unittest.TestCase):
    def test_segmentation_pieces_and_features(self):
        img, _ = _scene((150, 70, 60), (90, 90, 90))
        seg = segment(img)
        self.assertGreaterEqual(len(seg.pieces), 9)
        X = piece_features(seg)
        self.assertEqual(X.shape, (len(seg.pieces), len(FEATURES)))
        self.assertTrue(np.isfinite(X).all())

    def test_symbology_invariance(self):
        """Одна и та же сцена в двух конвенциях (коричневые здания/серые дороги и серые здания/оранжевые
        дороги): pipeline различает здания и дороги по форме в обоих случаях, classic — только во второй."""
        for b, r in (((150, 70, 60), (90, 90, 90)), ((110, 110, 110), (240, 160, 40))):
            img, truth = _scene(b, r)
            rep = evaluate_detection(detect_objects(img, method='pipeline'), truth)
            for cls in ('building', 'road', 'water', 'forest'):
                self.assertGreater(rep['classes'][cls]['pixel']['iou'], 0.8, (b, r, cls, rep['classes'][cls]))
        img, truth = _scene((150, 70, 60), (90, 90, 90))
        rep = evaluate_detection(detect_objects(img, method='classic'), truth)
        self.assertLess(rep['classes']['building']['pixel']['iou'], 0.1)   # известное ограничение classic

    def test_road_centerline_and_record_contract(self):
        img, _ = _scene((150, 70, 60), (90, 90, 90))
        objs = detect(img)
        roads = [o for o in objs if o['class'] == 'road']
        self.assertTrue(roads)
        self.assertTrue(any('centerline' in o for o in roads))
        cl = next(o['centerline'] for o in roads if 'centerline' in o)
        self.assertEqual(cl['type'], 'MultiLineString')
        for o in objs:
            self.assertEqual(o['method'], 'cv-pipeline')
            self.assertTrue(0 <= o['confidence'] <= 1)

    def test_valid_mask_respected(self):
        img, _ = _scene((150, 70, 60), (90, 90, 90))
        valid = np.zeros(img.shape[:2], bool)
        valid[:, :128] = True
        objs = detect_objects(img, method='pipeline', valid=valid)
        self.assertTrue(objs)
        for o in objs:
            x, y, w, h = o['bbox']
            self.assertLessEqual(x + w, 128)
        self.assertEqual(detect_objects(img, method='pipeline', valid=np.zeros_like(valid)), [])

    def test_tiled_processing_large_images(self):
        """Большие сканы обрабатываются тайлами с перекрытием; результат близок к обработке целиком."""
        from cartalyze import cv_classify as cc
        img, truth = _scene((150, 70, 60), (90, 90, 90))
        old = (cc.TILE, cc.HALO, cc.TILE_LIMIT)
        try:
            cc.TILE, cc.HALO, cc.TILE_LIMIT = 128, 48, 0
            tiled = evaluate_detection(cc.detect(img), truth)
        finally:
            cc.TILE, cc.HALO, cc.TILE_LIMIT = old
        for cls in ('water', 'forest', 'road'):
            self.assertGreater(tiled['classes'][cls]['pixel']['iou'], 0.7, (cls, tiled['classes'][cls]))

    def test_method_resolution(self):
        self.assertEqual(resolve_method('classic'), 'heuristic-color')
        self.assertEqual(resolve_method('PIPELINE'), 'cv-pipeline')
        with self.assertRaises(ValueError):
            resolve_method('yolo')

    def test_blank_image(self):
        img = np.full((64, 64, 3), 235, np.uint8)
        self.assertEqual(detect_objects(img, method='pipeline'), [])


if __name__ == '__main__':
    unittest.main()
