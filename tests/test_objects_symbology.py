"""CT-06/CT-14 (объектные метрики на синтетике) и CT-13 (ложные срабатывания при другой символике)."""
import unittest

import numpy as np

from cartalyze.analysis import AnalysisParams, run_analysis
from cartalyze.demo import make_pair
from cartalyze.metrics import object_metrics


class ObjectMetricsTests(unittest.TestCase):
    def test_perfect_partial_and_empty(self):
        t = np.zeros((60, 60), bool)
        t[5:15, 5:15] = True
        t[30:45, 30:45] = True
        m = object_metrics(t, t)
        self.assertEqual((m['tp'], m['fp'], m['fn'], m['precision'], m['recall']), (2, 0, 0, 1.0, 1.0))
        p = np.zeros_like(t)
        p[5:15, 5:15] = True
        p[50:55, 50:55] = True                       # ложный объект; один истинный пропущен
        m = object_metrics(p, t)
        self.assertEqual((m['tp'], m['fp'], m['fn']), (1, 1, 1))
        self.assertAlmostEqual(m['f1'], 0.5)
        e = object_metrics(np.zeros_like(t), np.zeros_like(t))
        self.assertIsNone(e['precision'])            # 0/0 не превращается в 0 или 1

    def test_validation(self):
        with self.assertRaises(ValueError):
            object_metrics(np.zeros((3, 3), bool), np.zeros((4, 4), bool))
        with self.assertRaises(ValueError):
            object_metrics(np.zeros((3, 3), bool), np.zeros((3, 3), bool), min_iou=0)

    def test_ct06_on_synthetic_pair(self):
        ref, mov, s, d = make_pair()
        res = run_analysis(ref, mov, AnalysisParams(method='refined'), s, d)
        truth = np.zeros(ref.shape[:2], bool)
        truth[75:125, 215:275] = True                # добавленный на «современной» карте квадрат
        m = object_metrics(res.changes.astype(bool), truth)
        self.assertEqual(m['objects_truth'], 1)
        self.assertEqual(m['tp'], 1)                 # результат фиксируется как измерение на синтетике


class SymbologyFalsePositiveTests(unittest.TestCase):
    """CT-13: глобальные различия яркости/контраста. Синтетика с точной аффинной моделью — оптимистичный случай."""

    @staticmethod
    def _fp(ref, mov, s, d, method, photometric):
        r = run_analysis(ref, mov, AnalysisParams(method=method, photometric=photometric), s, d)
        return float(r.changes.astype(bool).mean())

    def test_ct13_contrast_change_without_and_with_normalization(self):
        ref, _, s, d = make_pair()
        mov = np.clip(ref.astype(np.int16) * 0.85 + 12, 0, 255).astype(np.uint8)
        for method in ('baseline', 'refined', 'adaptive'):
            raw = self._fp(ref, mov, s, d, method, 'none')
            self.assertGreater(raw, 0.5, 'без нормализации методы принимают смену контраста за изменения (известное ограничение)')
            for mode in ('robust', 'histogram'):
                self.assertLess(self._fp(ref, mov, s, d, method, mode), 0.01)

    def test_normalization_does_not_hide_real_change(self):
        ref, mov, s, d = make_pair()
        mov = np.clip(mov.astype(np.int16) * 0.85 + 12, 0, 255).astype(np.uint8)
        res = run_analysis(ref, mov, AnalysisParams(photometric='robust'), s, d)
        truth = np.zeros(ref.shape[:2], bool)
        truth[75:125, 215:275] = True
        self.assertGreater(res.changes[75:125, 215:275].mean(), 0.9)
        self.assertEqual(object_metrics(res.changes.astype(bool), truth)['tp'], 1)

    def test_channel_permutation_is_not_solved(self):
        """Перестановка каналов (иная палитра): нормализация не помогает — фиксируем как ограничение, не скрываем."""
        ref, _, s, d = make_pair()
        mov = ref[..., ::-1].copy()
        none = self._fp(ref, mov, s, d, 'baseline', 'none')
        robust = self._fp(ref, mov, s, d, 'baseline', 'robust')
        print(f'[CT-13] перестановка каналов: без нормализации {none:.3f}, robust {robust:.3f}')
        self.assertGreater(robust, 0.0)

    def test_invalid_mode_rejected(self):
        with self.assertRaises(ValueError):
            AnalysisParams(photometric='magic').validate()


if __name__ == '__main__':
    unittest.main()
