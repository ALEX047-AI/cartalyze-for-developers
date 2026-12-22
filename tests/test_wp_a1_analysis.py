"""WP A1: homography, робастные GCP, NoData, ОИ, блочный режим, сохранённое преобразование, тепловая карта."""
import unittest

import cv2
import numpy as np

from cartalyze.analysis import (
    AnalysisParams,
    change_heatmap,
    estimate_memory_bytes,
    map_points,
    robust_gcp_inliers,
    run_analysis,
)
from cartalyze.demo import make_pair
from cartalyze.geo import GeoRef
from cartalyze.registration2 import apply
from cartalyze.tasks import Cancelled, CancelToken

H_TRUE = np.array([[1.02, 0.03, 5.0], [-0.02, 0.98, -3.0], [6e-5, -4e-5, 1.0]])   # moving -> reference


def textured(h=400, w=600, seed=3):
    rng = np.random.default_rng(seed)
    base = cv2.GaussianBlur(rng.integers(0, 255, (h, w, 3), dtype=np.uint8), (0, 0), 2)
    for _ in range(40):
        cv2.circle(base, (int(rng.integers(20, w - 20)), int(rng.integers(20, h - 20))), int(rng.integers(5, 25)),
                   tuple(int(c) for c in rng.integers(0, 255, 3)), -1)
    return base


def grid_points(w, h, nx=4, ny=3, margin=30):
    xs, ys = np.linspace(margin, w - margin, nx), np.linspace(margin, h - margin, ny)
    return np.array([[x, y] for y in ys for x in xs], float)


def interior(shape, margin=8):
    m = np.zeros(shape[:2], bool)
    m[margin:-margin, margin:-margin] = True
    return m


class ParamsTests(unittest.TestCase):
    def test_defaults_and_backward_compatible_from_dict(self):
        p = AnalysisParams()
        self.assertEqual((p.transform_model, p.manual_robust, p.robust_threshold, p.tiled, p.use_nodata, p.roi),
                         ('affine', False, 3.0, 'auto', True, None))
        old = {'registration': 'orb', 'method': 'robust', 'threshold': 25.0, 'unknown_future_key': 1}
        q = AnalysisParams.from_dict(old)
        self.assertEqual((q.registration, q.method, q.threshold, q.transform_model), ('orb', 'robust', 25.0, 'affine'))
        r = AnalysisParams(transform_model='homography', manual_robust=True, roi=[1, 2, 30, 40], tiled='on')
        back = AnalysisParams.from_dict(r.to_dict())
        self.assertEqual(back, r)
        self.assertEqual(AnalysisParams.from_dict({'roi': (1, 2, 3, 4)}).roi, [1, 2, 3, 4])
        self.assertEqual(AnalysisParams.from_dict({'tiled': None, 'roi': None}).tiled, 'auto')

    def test_validation(self):
        bad = [dict(transform_model='spline'), dict(tiled='maybe'), dict(robust_threshold=0),
               dict(robust_threshold=float('nan')), dict(roi=[0, 0, 0, 10]), dict(roi=[0, 0, 10]),
               dict(roi=[0, 0, float('inf'), 5]), dict(transform_model='homography', method='matched'),
               dict(transform_model='homography', method='adaptive'), dict(registration='saved', engine='qgis'),
               dict(transform_model='homography', engine='qgis')]
        for kw in bad:
            with self.assertRaises(ValueError, msg=str(kw)):
                AnalysisParams(**kw).validate()
        AnalysisParams(registration='saved').validate()


class HomographyTests(unittest.TestCase):
    def setUp(self):
        self.ref = textured()
        self.mov = cv2.warpPerspective(self.ref, np.linalg.inv(H_TRUE), (600, 400))
        self.dst = grid_points(600, 400)
        self.src = apply(np.linalg.inv(H_TRUE), self.dst)

    def test_manual_homography_exact_and_better_than_affine(self):
        hold_dst = np.array([[100.0, 350.0], [500.0, 60.0], [300.0, 200.0]])
        hold_src = apply(np.linalg.inv(H_TRUE), hold_dst)
        rh = run_analysis(self.ref, self.mov, AnalysisParams(transform_model='homography'), self.src, self.dst,
                          validation=(hold_src, hold_dst))
        ra = run_analysis(self.ref, self.mov, AnalysisParams(), self.src, self.dst, validation=(hold_src, hold_dst))
        self.assertEqual(rh.transform_model, 'homography')
        self.assertEqual(rh.matrix.shape, (3, 3))
        np.testing.assert_allclose(rh.matrix, H_TRUE, atol=1e-6)
        self.assertLess(rh.fit_rmse_px, 1e-6)
        self.assertLess(rh.validation_rmse_px, 1e-6)
        self.assertGreater(ra.fit_rmse_px, 0.5)
        dom = interior(self.ref.shape, 12) & rh.overlap
        self.assertLess((rh.changes & dom).sum(), (ra.changes & dom).sum())
        self.assertLess((rh.changes & dom).sum(), 0.5 * (ra.changes & dom).sum())
        self.assertLess((rh.changes & dom).sum() / dom.sum(), 0.03)      # остаток — двойная интерполяция
        np.testing.assert_allclose(map_points(self.src[:2], rh.matrix), self.dst[:2], atol=1e-6)

    def test_too_few_points_for_homography(self):
        p = AnalysisParams(transform_model='homography')
        four, six = [0, 3, 8, 11], [0, 3, 8, 11, 5, 6]
        with self.assertRaisesRegex(ValueError, 'не менее 4'):
            run_analysis(self.ref, self.mov, p, self.src[four[:3]], self.dst[four[:3]])
        with self.assertRaisesRegex(ValueError, 'коллинеарны'):
            run_analysis(self.ref, self.mov, p, self.src[:4], self.dst[:4])     # первый ряд сетки
        res = run_analysis(self.ref, self.mov, p, self.src[four], self.dst[four])
        self.assertTrue(any('Ровно 4' in w for w in res.warnings))
        res = run_analysis(self.ref, self.mov, p, self.src[six], self.dst[six])
        self.assertTrue(any('рекомендуется не менее 8' in w for w in res.warnings))

    def test_automatic_homography(self):
        hold_dst = np.array([[100.0, 350.0], [500.0, 60.0], [300.0, 200.0], [80.0, 80.0]])
        hold_src = apply(np.linalg.inv(H_TRUE), hold_dst)
        for mode in ('orb', 'sift'):
            res = run_analysis(self.ref, self.mov, AnalysisParams(registration=mode, transform_model='homography'),
                               validation=(hold_src, hold_dst))
            self.assertEqual(res.transform_model, 'homography', mode)
            self.assertEqual(res.matrix.shape, (3, 3))
            self.assertLess(res.validation_rmse_px, 1.5, mode)
            self.assertGreaterEqual(res.metadata['auto_inliers'], 8)
            self.assertIsNone(res.gcp_inliers)

    def test_robust_manual_rejects_outliers(self):
        bad = self.dst.copy()
        bad[2] += [40, 0]
        bad[7] -= [0, 25]
        for model in ('affine', 'homography'):
            p = AnalysisParams(transform_model=model, manual_robust=True,
                               robust_threshold=3.0 if model == 'homography' else 8.0)
            res = run_analysis(self.ref, self.mov, p, self.src, bad)
            self.assertEqual([i for i, ok in enumerate(res.gcp_inliers) if not ok], [2, 7], model)
            self.assertEqual(res.metadata['rejected_gcp_indices'], [2, 7])
            self.assertTrue(any('№ 3, 8' in w for w in res.warnings), res.warnings)
        # без робастности выбросы портят подгонку
        plain = run_analysis(self.ref, self.mov, AnalysisParams(transform_model='homography'), self.src, bad)
        self.assertGreater(plain.fit_rmse_px, 3.0)
        self.assertEqual(plain.gcp_inliers, [True] * len(bad))
        self.assertLess(res.fit_rmse_px, 1e-6)

    def test_robust_inliers_function(self):
        src = grid_points(600, 400, 5, 4)
        dst = src * 1.1 + [3, -2]
        dst[5] += 30
        inl = robust_gcp_inliers(src, dst, 'affine', 1.0)
        self.assertEqual(np.flatnonzero(~inl).tolist(), [5])
        np.testing.assert_array_equal(robust_gcp_inliers(src, dst, 'affine', 1.0),
                                      robust_gcp_inliers(src, dst, 'affine', 1.0))
        with self.assertRaises(ValueError):
            robust_gcp_inliers(src[:2], dst[:2])
        many_src = np.vstack([src] * 3) + np.arange(60)[:, None] * 0.37   # > RANSAC_MAX_SAMPLES комбинаций
        many_dst = many_src * 1.1 + [3, -2]
        many_dst[10] += 50
        self.assertEqual(np.flatnonzero(~robust_gcp_inliers(many_src, many_dst, 'homography', 1.0, seed=1)).tolist(),
                         [10])

    def test_robust_with_minimum_points_warns(self):
        idx = [0, 3, 8]
        res = run_analysis(self.ref, self.mov, AnalysisParams(manual_robust=True), self.src[idx], self.dst[idx])
        self.assertTrue(any('Робастная отбраковка невозможна' in w for w in res.warnings))


class DomainTests(unittest.TestCase):
    def setUp(self):
        self.ref, self.mov, self.src, self.dst = make_pair()

    def test_nodata_masks_exclude_changes(self):
        ref_valid = np.ones((320, 480), bool)
        ref_valid[:, 240:] = False                        # правая половина эталона — NoData
        mov_valid = np.ones((320, 480), bool)
        mov_valid[90:110, :] = False                      # полоса NoData на совмещаемой
        base = run_analysis(self.ref, self.mov, AnalysisParams(), self.src, self.dst)
        res = run_analysis(self.ref, self.mov, AnalysisParams(), self.src, self.dst,
                           reference_valid=ref_valid, moving_valid=mov_valid)
        self.assertFalse(res.changes[:, 240:].any())
        self.assertFalse(res.changes[90:110].any())
        self.assertTrue(res.changes.any())                # часть объекта 215..239 видна
        self.assertLess(res.changes.sum(), base.changes.sum())
        self.assertFalse(res.overlap[:, 240:].any())
        self.assertGreater(res.statistics['nodata_excluded_pixels'], 0)
        self.assertEqual(res.statistics['overlap_pixels'], int(res.overlap.sum()))
        self.assertEqual(int(res.difference[:, 240:].max()), 0)
        off = run_analysis(self.ref, self.mov, AnalysisParams(use_nodata=False), self.src, self.dst,
                           reference_valid=ref_valid, moving_valid=mov_valid)
        np.testing.assert_array_equal(off.changes, base.changes)
        self.assertTrue(any('use_nodata=False' in w for w in off.warnings))
        with self.assertRaisesRegex(ValueError, 'NoData'):
            run_analysis(self.ref, self.mov, AnalysisParams(), self.src, self.dst, reference_valid=ref_valid[:10])

    def test_nodata_works_for_all_methods(self):
        ref_valid = np.ones((320, 480), bool)
        ref_valid[:, 240:] = False
        for method in ('baseline', 'refined', 'matched', 'adaptive', 'robust'):
            res = run_analysis(self.ref, self.mov, AnalysisParams(method=method), self.src, self.dst,
                               reference_valid=ref_valid)
            self.assertFalse(res.changes[:, 240:].any(), method)
            self.assertEqual(res.difference.shape, (320, 480))
            self.assertEqual(res.difference.dtype, np.uint8)

    def test_roi_restricts_changes_and_statistics(self):
        geo = GeoRef.from_bounds(500000, 5500000, 504800, 5503200, 480, 320, 'EPSG:32637')
        full = run_analysis(self.ref, self.mov, AnalysisParams(), self.src, self.dst, reference_geo=geo)
        roi = [200, 60, 300, 140]
        res = run_analysis(self.ref, self.mov, AnalysisParams(roi=roi), self.src, self.dst, reference_geo=geo)
        self.assertEqual(res.roi, [200.0, 60.0, 300.0, 140.0])
        self.assertEqual(res.statistics['compared_pixels'], 100 * 80)
        self.assertEqual(res.statistics['changed_pixels'], int(full.changes[60:140, 200:300].sum()))
        self.assertAlmostEqual(res.statistics['changed_fraction_of_overlap'],
                               full.changes[60:140, 200:300].sum() / 8000)
        self.assertFalse(res.changes[:, :200].any() or res.changes[:60].any())
        self.assertAlmostEqual(res.statistics['compared_area_m2'], 8000 * 100.0)
        self.assertEqual(res.metadata['roi'], res.roi)
        # частично вне кадра — обрезка с предупреждением; полностью вне — ошибка
        part = run_analysis(self.ref, self.mov, AnalysisParams(roi=[400, 300, 900, 900]), self.src, self.dst)
        self.assertEqual(part.roi, [400.0, 300.0, 480.0, 320.0])
        self.assertTrue(any('ОИ обрезана' in w for w in part.warnings))
        with self.assertRaisesRegex(ValueError, 'вне кадра'):
            run_analysis(self.ref, self.mov, AnalysisParams(roi=[500, 0, 600, 10]), self.src, self.dst)

    def test_roi_with_robust_method(self):
        res = run_analysis(self.ref, self.mov, AnalysisParams(method='robust', roi=[200, 60, 300, 140]),
                           self.src, self.dst)
        self.assertTrue(res.changes.any())
        self.assertFalse(res.changes[:, :200].any())


class TiledTests(unittest.TestCase):
    def setUp(self):
        self.ref, self.mov, self.src, self.dst = make_pair()

    def test_tiled_on_equals_monolithic(self):
        nod = np.ones((320, 480), bool)
        nod[:30] = False
        for method in ('baseline', 'robust'):
            mono = run_analysis(self.ref, self.mov, AnalysisParams(method=method, tiled='off'), self.src, self.dst,
                                reference_valid=nod)
            tiled = run_analysis(self.ref, self.mov, AnalysisParams(method=method, tiled='on'), self.src, self.dst,
                                 reference_valid=nod)
            self.assertFalse(mono.used_tiled)
            self.assertTrue(tiled.used_tiled)
            np.testing.assert_array_equal(tiled.changes, mono.changes, method)
            np.testing.assert_array_equal(tiled.difference, mono.difference, method)
            np.testing.assert_array_equal(tiled.overlap, mono.overlap)
            np.testing.assert_allclose(tiled.matrix, mono.matrix)
            self.assertEqual(tiled.statistics['changed_pixels'], mono.statistics['changed_pixels'])
            self.assertEqual(tiled.metadata['changes_sha256'], mono.metadata['changes_sha256'])
            self.assertEqual(tiled.regions, mono.regions)
            self.assertTrue(tiled.statistics['used_tiled'])

    def test_auto_switches_to_tiled_over_memory_limit(self):
        limit = 6 * 2**20                     # оценка зависит от метода (baseline — наибольшая из блочных)
        self.assertGreater(estimate_memory_bytes(self.ref, self.mov), limit)
        res = run_analysis(self.ref, self.mov, AnalysisParams(method='baseline'), self.src, self.dst,
                           memory_limit=limit)
        self.assertTrue(res.used_tiled)
        self.assertGreater(res.statistics['diagnostics']['tiled']['strips'], 1)
        mono = run_analysis(self.ref, self.mov, AnalysisParams(method='baseline'), self.src, self.dst)
        self.assertFalse(mono.used_tiled)
        np.testing.assert_array_equal(res.changes, mono.changes)
        with self.assertRaisesRegex(ValueError, 'памяти'):
            run_analysis(self.ref, self.mov, AnalysisParams(tiled='off'), self.src, self.dst, memory_limit=limit)

    def test_unsupported_method_in_tiled_mode(self):
        with self.assertRaisesRegex(ValueError, 'Блочный режим поддерживает только'):
            run_analysis(self.ref, self.mov, AnalysisParams(method='refined', tiled='on'), self.src, self.dst)
        with self.assertRaisesRegex(ValueError, 'Блочный режим поддерживает только'):
            run_analysis(self.ref, self.mov, AnalysisParams(method='matched'), self.src, self.dst,
                         memory_limit=6 * 2**20)

    def test_tiled_cancel(self):
        token = CancelToken()

        def progress(fraction, _msg):
            if fraction > 0.65:
                token.cancel()
        with self.assertRaises(Cancelled):
            run_analysis(self.ref, self.mov, AnalysisParams(method='robust', tiled='on'), self.src, self.dst,
                         cancel=token, progress=progress, memory_limit=6 * 2**20)


class SavedAndMiscTests(unittest.TestCase):
    def setUp(self):
        self.ref, self.mov, self.src, self.dst = make_pair()

    def test_saved_matrix_applied_directly(self):
        shift = np.array([[1, 0, 7.0], [0, 1, -4.0]])
        moved = cv2.warpAffine(self.ref, shift, (480, 320))
        inv = np.vstack([cv2.invertAffineTransform(shift), [0, 0, 1]])
        res = run_analysis(self.ref, moved, AnalysisParams(registration='saved'), saved_matrix=inv)
        manual = run_analysis(self.ref, moved, AnalysisParams(), self.src + [7, -4], self.src)
        np.testing.assert_allclose(res.matrix, inv[:2])
        self.assertEqual(res.transform_model, 'affine')
        np.testing.assert_array_equal(res.changes, manual.changes)
        self.assertFalse(res.metadata['fit_rmse_defined'])
        self.assertTrue(any('без опорных точек' in w for w in res.warnings))
        with_pts = run_analysis(self.ref, moved, AnalysisParams(registration='saved'), self.src + [7, -4], self.src,
                                saved_matrix=inv.ravel().tolist())
        self.assertLess(with_pts.fit_rmse_px, 1e-9)
        hom = run_analysis(self.ref, self.mov, AnalysisParams(registration='saved'), saved_matrix=H_TRUE)
        self.assertEqual(hom.transform_model, 'homography')
        np.testing.assert_allclose(hom.matrix, H_TRUE)

    def test_saved_matrix_errors(self):
        for bad in (None, np.zeros((3, 3)), [[1, 2], [3, 4]], np.full((3, 3), np.nan), np.diag([1.0, 0.0, 1.0])):
            with self.assertRaises(ValueError, msg=str(bad)):
                run_analysis(self.ref, self.mov, AnalysisParams(registration='saved'), saved_matrix=bad)

    def test_difference_present_for_all_methods(self):
        for method in ('baseline', 'refined', 'matched', 'adaptive', 'robust'):
            res = run_analysis(self.ref, self.mov, AnalysisParams(method=method), self.src, self.dst)
            self.assertEqual(res.difference.dtype, np.uint8)
            self.assertEqual(res.difference.shape, (320, 480))
            self.assertGreater(int(res.difference[100, 245]), 50, method)   # внутри изменённого прямоугольника
            self.assertEqual(int(res.difference[20, 20]), 0, method)

    def test_change_heatmap(self):
        m = np.zeros((100, 120), bool)
        m[40:60, 50:70] = True
        heat = change_heatmap(m, 5.0)
        self.assertEqual(heat.dtype, np.float32)
        self.assertEqual(heat.shape, m.shape)
        self.assertGreaterEqual(float(heat.min()), 0.0)
        self.assertLessEqual(float(heat.max()), 1.0)
        self.assertGreater(heat[50, 60], 0.8)
        self.assertLess(heat[5, 5], 1e-3)
        np.testing.assert_array_equal(change_heatmap(np.zeros((5, 5), bool)), np.zeros((5, 5), np.float32))
        for bad in (dict(mask=np.zeros(5)), dict(mask=m, sigma_px=0), dict(mask=m, sigma_px=float('nan'))):
            with self.assertRaises(ValueError):
                change_heatmap(**bad)

    def test_progress_monotonic_and_cancel_between_stages(self):
        seen = []
        run_analysis(self.ref, self.mov, AnalysisParams(method='robust', roi=[0, 0, 300, 300]), self.src, self.dst,
                     progress=lambda f, m: seen.append(f))
        self.assertEqual(seen, sorted(seen))
        self.assertEqual(seen[-1], 1.0)
        for stop_at in (0.5, 0.6):
            token = CancelToken()

            def progress(fraction, _msg, stop_at=stop_at, token=token):
                if fraction >= stop_at:
                    token.cancel()
            with self.assertRaises(Cancelled):
                run_analysis(self.ref, self.mov, AnalysisParams(transform_model='homography'), self.src, self.dst,
                             cancel=token, progress=progress)


if __name__ == '__main__':
    unittest.main()
