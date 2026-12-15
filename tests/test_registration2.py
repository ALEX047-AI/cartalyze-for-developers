"""CT-04, CT-11, CT-12: регистрация 2.0 (GCP, affine/homography, fit/holdout, диагностика). Данные синтетические."""
import unittest

import cv2
import numpy as np

from cartalyze.demo import make_pair
from cartalyze.registration2 import (
    GCPSet,
    RegistrationError,
    apply,
    auto_register,
    collinearity_ratio,
    estimate,
    overlap_fraction,
    rmse,
    warp,
)


def _grid(n=5, w=400, h=300):
    xs, ys = np.meshgrid(np.linspace(20, w - 20, n), np.linspace(20, h - 20, n))
    return np.column_stack([xs.ravel(), ys.ravel()])


def _affine(angle=0.0, scale=1.0, tx=0.0, ty=0.0, shear=0.0):
    a = np.radians(angle)
    lin = scale * np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]]) @ np.array([[1, shear], [0, 1]])
    return np.column_stack([lin, [tx, ty]])


def _set_from(m, pts, holdout_every=4, noise=0.0, seed=0):
    rng = np.random.default_rng(seed)
    dst = apply(m, pts) + rng.normal(0, noise, pts.shape) if noise else apply(m, pts)
    g = GCPSet()
    for i, (s, d) in enumerate(zip(pts, dst)):
        g.add(*s, *d, role='holdout' if i % holdout_every == 0 else 'fit')
    return g


class GCPSetTests(unittest.TestCase):
    def test_edit_operations(self):
        g = GCPSet()
        p = g.add(1, 2, 3, 4)
        g.move(p.id, sx=10)
        self.assertEqual(g.get(p.id).sx, 10)
        g.set_enabled(p.id, False)
        self.assertEqual(len(g.arrays('fit')[0]), 0)
        g.set_role(p.id, 'holdout')
        g.set_enabled(p.id, True)
        self.assertEqual(len(g.arrays('holdout')[0]), 1)
        g.remove(p.id)
        self.assertEqual(len(g), 0)
        with self.assertRaises(RegistrationError):
            g.add(float('nan'), 0, 0, 0)
        restored = GCPSet.from_list(GCPSet.from_arrays([[0, 0]], [[1, 1]]).to_list())
        self.assertEqual(len(restored), 1)

    def test_split_holdout_deterministic(self):
        a = GCPSet.from_arrays(_grid(), _grid())
        b = GCPSet.from_arrays(_grid(), _grid())
        a.split_holdout(0.3, seed=5)
        b.split_holdout(0.3, seed=5)
        self.assertEqual([p.role for p in a.points], [p.role for p in b.points])
        self.assertGreater(len(a.arrays('holdout')[0]), 0)


class KnownTransformTests(unittest.TestCase):
    """CT-04/CT-11: известные сдвиг, поворот, масштаб, комбинированная деформация."""

    def check(self, m, kind='affine'):
        rep = estimate(_set_from(m, _grid()), kind, (300, 400), (300, 400))
        self.assertLess(rep.fit_rmse_px, 1e-6)
        self.assertLess(rep.holdout_rmse_px, 1e-6)
        np.testing.assert_allclose(rep.matrix[:2], np.asarray(m)[:2] / (np.asarray(m)[2, 2] if np.asarray(m).shape == (3, 3) else 1), atol=1e-6)
        return rep

    def test_shift(self):
        self.check(_affine(tx=12.5, ty=-7))

    def test_rotation(self):
        rep = self.check(_affine(angle=7, tx=20))
        self.assertAlmostEqual(rep.diagnostics['deformation']['rotation_deg'], 7, places=5)

    def test_scale(self):
        rep = self.check(_affine(scale=1.6))
        self.assertAlmostEqual(rep.diagnostics['deformation']['scale_max'], 1.6, places=6)

    def test_combined(self):
        self.check(_affine(angle=-4, scale=0.8, tx=30, ty=11, shear=0.05))

    def test_homography_auto_choice(self):
        h = np.array([[1.02, 0.03, 5], [0.01, 0.98, -3], [2e-4, 1e-4, 1]])
        g = _set_from(h, _grid(6), holdout_every=3)
        rep = estimate(g, 'auto')
        self.assertEqual(rep.transform.kind, 'homography')
        self.assertLess(rep.holdout_rmse_px, 1e-6)
        aff = estimate(_set_from(_affine(angle=3, tx=4), _grid(6), holdout_every=3, noise=0.3), 'auto')
        self.assertEqual(aff.transform.kind, 'affine')       # homography не обоснована

    def test_rmse_definition_with_noise(self):
        m = _affine(angle=2, tx=5)
        g = _set_from(m, _grid(7), noise=1.0, seed=3)
        rep = estimate(g)
        fs, fd = g.arrays('fit')
        hs, hd = g.arrays('holdout')
        manual = float(np.sqrt(np.mean(np.sum((apply(rep.matrix, hs) - hd) ** 2, axis=1))))
        self.assertAlmostEqual(rep.holdout_rmse_px, manual, places=9)
        self.assertAlmostEqual(rep.fit_rmse_px, rmse(rep.matrix, fs, fd), places=9)
        self.assertEqual(len(rep.transform.residuals_px), len(fs))
        self.assertGreater(rep.holdout_rmse_px, 0.5)


class FailureTests(unittest.TestCase):
    def test_too_few_points(self):
        with self.assertRaises(RegistrationError):
            estimate(GCPSet.from_arrays([[0, 0], [1, 1]], [[0, 0], [1, 1]]))
        with self.assertRaises(RegistrationError):
            estimate(GCPSet.from_arrays(_grid(2)[:3], _grid(2)[:3]), 'homography')

    def test_collinear(self):
        pts = np.column_stack([np.arange(6) * 10.0, np.arange(6) * 5.0])
        self.assertLess(collinearity_ratio(pts), 1e-9)
        with self.assertRaises(RegistrationError):
            estimate(GCPSet.from_arrays(pts, pts))
        near = pts + np.array([[0, 0], [0, 0.05], [0, 0], [0, -0.05], [0, 0], [0, 0.02]])
        rep = estimate(GCPSet.from_arrays(near, near))
        self.assertTrue(rep.recommend_manual)
        self.assertTrue(any('коллинеар' in w for w in rep.warnings))

    def test_no_overlap(self):
        m = _affine(tx=5000)
        rep = estimate(_set_from(m, _grid()), 'affine', (300, 400), (300, 400))
        self.assertEqual(rep.diagnostics['overlap_fraction'], 0.0)
        self.assertTrue(rep.recommend_manual)
        self.assertEqual(overlap_fraction(_affine(), (300, 400), (300, 400)), 1.0)

    def test_outlier_detected_on_holdout(self):
        m = _affine(angle=1, tx=3)
        g = _set_from(m, _grid(6), holdout_every=5)
        bad = [p for p in g.points if p.role == 'fit'][0]
        g.move(bad.id, tx=bad.tx + 40)                # выброс в точках подгонки
        rep = estimate(g)
        self.assertGreater(rep.holdout_rmse_px, 2.0)
        self.assertTrue(rep.recommend_manual)
        g.set_enabled(bad.id, False)                  # ручное исправление: отключить выброс
        self.assertLess(estimate(g).holdout_rmse_px, 1e-6)

    def test_extreme_deformation_and_reflection(self):
        rep = estimate(_set_from(_affine(scale=20), _grid()))
        self.assertTrue(rep.recommend_manual)
        refl = np.array([[-1, 0, 400], [0, 1, 0]], float)
        rep = estimate(_set_from(refl, _grid()))
        self.assertTrue(any('отражение' in w for w in rep.warnings))

    def test_warp_validity_mask(self):
        img = np.full((50, 60, 3), 200, np.uint8)
        out, valid = warp(img, _affine(tx=10), (50, 60))
        self.assertFalse(valid[:, :10].any())
        self.assertTrue(valid[:, 11:].all())
        out_h, valid_h = warp(img, np.vstack([_affine(tx=10), [0, 0, 1]]), (50, 60))
        np.testing.assert_array_equal(valid, valid_h)


class AutomaticTests(unittest.TestCase):
    """CT-12: SIFT и ORB против ручного метода на независимых точках (синтетика, известная деформация)."""

    def setUp(self):
        ref, _, _, _ = make_pair()
        rng = np.random.default_rng(4)
        for _ in range(60):                           # текстура для детекторов признаков
            x, y = int(rng.integers(0, 470)), int(rng.integers(0, 310))
            cv2.circle(ref, (x, y), int(rng.integers(2, 6)), tuple(int(v) for v in rng.integers(0, 255, 3)), -1)
        self.ref = ref
        self.true = _affine(angle=3, scale=0.9, tx=25, ty=10)   # reference -> moving
        self.moving = cv2.warpAffine(ref, self.true, (480, 320))
        inv = cv2.invertAffineTransform(self.true)             # moving -> reference (истина)
        hs = np.array([[100, 80], [300, 200], [400, 60], [60, 260], [250, 150]], float)  # точки на moving
        self.hold = (hs, apply(inv, hs))

    def test_sift_orb_manual_on_independent_points(self):
        results = {}
        for method in ('ORB', 'SIFT'):
            rep = auto_register(self.ref, self.moving, method=method, seed=17, validation=self.hold)
            results[method] = rep.diagnostics['manual_validation_rmse_px']
            self.assertIsNotNone(rep.holdout_rmse_px)
            self.assertGreater(rep.diagnostics['inliers'], 10)
        inv = cv2.invertAffineTransform(self.true)
        src = _grid(4, 450, 300)
        g = GCPSet.from_arrays(src, apply(inv, src) + np.random.default_rng(1).normal(0, 0.5, src.shape))
        manual = rmse(estimate(g).matrix, *self.hold)
        results['manual'] = manual
        for name, value in results.items():
            self.assertLess(value, 2.0, f'{name}: {value}')

    def test_auto_reproducible(self):
        a = auto_register(self.ref, self.moving, 'ORB', seed=3)
        b = auto_register(self.ref, self.moving, 'ORB', seed=3)
        np.testing.assert_array_equal(a.matrix, b.matrix)


if __name__ == '__main__':
    unittest.main()
