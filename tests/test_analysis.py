import time
import tracemalloc
import unittest

import cv2
import numpy as np

from cartalyze.analysis import AnalysisParams, engine_status, run_analysis
from cartalyze.demo import make_pair
from cartalyze.geo import GeoRef
from cartalyze.metrics import mask_metrics, point_rmse
from cartalyze.tasks import Cancelled, CancelToken

from .helpers import noisy


def truth_for_demo():
    """Эталонная маска демонстрационной пары: известный прямоугольник 215..275 x 75..125."""
    t = np.zeros((320, 480), bool)
    t[75:126, 215:276] = True
    return t


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.ref, self.mov, self.src, self.dst = make_pair()

    def test_ct04_registration_error_measured_in_pixels_and_meters(self):
        shift = np.array([[1, 0, 7.0], [0, 1, -4.0]])
        moved = cv2.warpAffine(self.ref, shift, (480, 320))
        src = np.array([[20, 20], [400, 40], [60, 280], [380, 300], [200, 150]], float)
        dst = src + [7, -4]
        res = run_analysis(self.ref, moved, AnalysisParams(registration='manual'), dst, src,
                           validation=(dst[:2] + 1, src[:2] + 1), reference_geo=None)
        self.assertLess(res.fit_rmse_px, 1e-6)
        self.assertAlmostEqual(res.validation_rmse_px, 0.0, places=6)  # независимые точки согласованы
        geo = GeoRef.from_bounds(500000, 5500000, 504800, 5503200, 480, 320, 'EPSG:32637')  # 10 м/пикс
        res_g = run_analysis(self.ref, moved, AnalysisParams(), dst, src, reference_geo=geo)
        self.assertAlmostEqual(res_g.fit_rmse_px * 10.0, 0.0, places=4)   # ошибка в метрах = px * размер пикселя
        self.assertIn('changed_area_m2', res_g.statistics)

    def test_ct05_ct06_changes_vs_labelled_truth(self):
        truth = truth_for_demo()
        for method in ('baseline', 'refined', 'matched', 'adaptive'):
            res = run_analysis(self.ref, self.mov, AnalysisParams(method=method), self.src, self.dst)
            m = mask_metrics(res.changes, truth, res.overlap)
            self.assertGreater(m['f1'], 0.95, method)
            self.assertGreater(m['precision'], 0.95, method)
            self.assertGreater(m['recall'], 0.95, method)

    def test_metrics_edge_cases(self):
        z = np.zeros((4, 4), bool)
        m = mask_metrics(z, z)
        self.assertIsNone(m['precision'])
        self.assertIsNone(m['iou'])
        one = np.zeros((2, 2), bool)
        one[0, 0] = True
        m = mask_metrics(one, one)
        self.assertEqual((m['precision'], m['recall'], m['f1'], m['iou']), (1.0, 1.0, 1.0, 1.0))
        with self.assertRaises(ValueError):
            mask_metrics(z, z[:2])
        with self.assertRaises(ValueError):
            mask_metrics(z, z, np.zeros((4, 4), bool))
        self.assertAlmostEqual(point_rmse([[0, 0], [3, 4]], [[0, 0], [0, 0]]), np.sqrt(12.5))

    def test_ct09_repeatability_fixed_seed(self):
        hashes = {run_analysis(self.ref, self.mov, AnalysisParams(registration='orb', seed=5)
                               ).metadata['changes_sha256'] for _ in range(3)}
        self.assertEqual(len(hashes), 1)

    def test_ct12_orb_sift_scale_and_reprojection_error(self):
        rng = np.random.default_rng(3)
        base = cv2.GaussianBlur(rng.integers(0, 255, (400, 600, 3), dtype=np.uint8), (0, 0), 2)
        for _ in range(30):
            cv2.circle(base, tuple(int(v) for v in rng.integers(20, 380, 2) * [1.5, 1]), int(rng.integers(5, 25)),
                       tuple(int(c) for c in rng.integers(0, 255, 3)), -1)
        m = cv2.getRotationMatrix2D((300, 200), 0, 0.8)           # другой масштаб 0.8
        small = cv2.warpAffine(base, m, (600, 400))
        pts = np.array([[100, 100], [500, 120], [300, 300], [120, 330], [480, 330]], float)
        moving_pts = np.column_stack([pts, np.ones(5)]) @ m.T      # те же места на совмещаемой карте
        out = {}
        for mode in ('orb', 'sift'):
            res = run_analysis(base, small, AnalysisParams(registration=mode, seed=1),
                               validation=(moving_pts, pts))
            out[mode] = res.validation_rmse_px
            self.assertIsNotNone(res.validation_rmse_px)
            self.assertLess(res.validation_rmse_px, 3.0, mode)
        self.assertEqual(set(out), {'orb', 'sift'})

    def test_ct13_false_positives_from_style_changes_measured(self):
        """Различия легенды (тон/шум) без изменений местности дают ложноположительные пиксели."""
        styled = noisy(self.ref, 6.0, 1)
        res = run_analysis(self.ref, styled, AnalysisParams(method='baseline', threshold=20), self.src, self.dst)
        m = mask_metrics(res.changes, np.zeros((320, 480), bool), res.overlap)
        self.assertEqual(m['tp'], 0)
        self.assertEqual(m['fp'], int(res.changes.sum()))
        res2 = run_analysis(self.ref, noisy(self.ref, 25.0, 2), AnalysisParams(method='baseline', threshold=20),
                            self.src, self.dst)
        self.assertGreater(res2.changes.sum(), res.changes.sum())

    def test_ct17_cancel(self):
        token = CancelToken()
        token.cancel()
        before = (self.ref.copy(), self.mov.copy())
        with self.assertRaises(Cancelled):
            run_analysis(self.ref, self.mov, AnalysisParams(), self.src, self.dst, cancel=token)
        np.testing.assert_array_equal(self.ref, before[0])
        np.testing.assert_array_equal(self.mov, before[1])

    def test_ct17_cancel_mid_run_through_progress(self):
        token = CancelToken()
        def progress(fraction, _msg):
            if fraction >= 0.6:
                token.cancel()
        with self.assertRaises(Cancelled):
            run_analysis(self.ref, self.mov, AnalysisParams(), self.src, self.dst, cancel=token, progress=progress)

    def test_memory_guard_rejects_oversized_input_before_allocation(self):
        with self.assertRaisesRegex(ValueError, 'памяти'):
            run_analysis(self.ref, self.mov, AnalysisParams(), self.src, self.dst, memory_limit=1000)

    def test_degenerate_inputs(self):
        collinear = np.array([[0, 0], [10, 10], [20, 20]], float)
        with self.assertRaises(ValueError):
            run_analysis(self.ref, self.mov, AnalysisParams(), collinear, collinear)
        with self.assertRaises(ValueError):
            run_analysis(self.ref, self.mov, AnalysisParams(), self.src[:2], self.dst[:2])
        with self.assertRaises(ValueError):
            run_analysis(self.ref, self.mov, AnalysisParams(registration='manual'))
        with self.assertRaises(ValueError):
            run_analysis(self.ref, np.zeros((0, 0, 3), np.uint8), AnalysisParams(), self.src, self.dst)
        with self.assertRaises(ValueError):
            run_analysis(self.ref, self.mov, AnalysisParams(threshold=-1), self.src, self.dst)
        with self.assertRaises(ValueError):    # ORB на пустом изображении: недостаточно признаков
            run_analysis(np.zeros((100, 100, 3), np.uint8), np.zeros((100, 100, 3), np.uint8),
                         AnalysisParams(registration='orb'))

    def test_qgis_is_not_silently_replaced_by_native(self):
        status = engine_status()
        if not status['qgis']['available']:
            with self.assertRaisesRegex(RuntimeError, 'QGIS'):
                run_analysis(self.ref, self.mov, AnalysisParams(engine='qgis'), self.src, self.dst)
        with self.assertRaises(ValueError):
            run_analysis(self.ref, self.mov, AnalysisParams(engine='qgis', registration='orb'))

    def test_no_overlap_is_reported(self):
        far = np.array([[10000, 10000], [10100, 10000], [10000, 10100], [10100, 10100]], float)
        res = run_analysis(self.ref, self.mov, AnalysisParams(), far[:, :], self.dst)
        self.assertEqual(res.statistics['overlap_pixels'], 0)
        self.assertTrue(any('не перекрываются' in w for w in res.warnings))

    def test_ct10_ct19_load_time_and_memory_recorded(self):
        """Нагрузка: крупный растр (~24 Мпикс) — время и пиковая память Python/NumPy записываются."""
        big = np.tile(self.ref, (12, 10, 1))               # 3840 x 4800
        moving = big.copy()
        moving[1000:1200, 1000:1300] = 0
        pts = np.array([[0, 0], [4799, 0], [0, 3839], [4799, 3839]], float)
        t = time.perf_counter()
        tracemalloc.start()
        res = run_analysis(big, moving, AnalysisParams(), pts, pts)
        tracemalloc.stop()
        elapsed = time.perf_counter() - t
        self.assertEqual(res.statistics['changed_pixels'] > 0, True)
        self.assertGreater(res.statistics['python_peak_allocated_bytes'], 0)
        self.assertLess(elapsed, 120)
        print(f'\n[CT-10/19] {big.shape[1]}x{big.shape[0]}: {elapsed:.2f} с, '
              f'пик tracemalloc {res.statistics["python_peak_allocated_bytes"] / 2**20:.0f} МиБ')


if __name__ == '__main__':
    unittest.main()
