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
    def test_ct13_recolored_symbols_false_positive_share_is_reported(self):
        """Те же объекты другого цвета/оттенка: доля ложных изменений измеряется для методов (не утверждается нулевой)."""
        ref, _, s, d = make_pair()
        mov = ref.copy()
        mov = np.clip(mov.astype(np.int16) * 0.85 + 12, 0, 255).astype(np.uint8)   # иная заливка/контраст
        out = {}
        for method in ('baseline', 'refined', 'adaptive'):
            res = run_analysis(ref, mov, AnalysisParams(method=method), s, d)
            out[method] = float(res.changes.astype(bool).mean())
        for v in out.values():
            self.assertTrue(0.0 <= v <= 1.0)
        print('[CT-13] доля ложных изменений при изменении контраста:', {k: round(v, 4) for k, v in out.items()})
        # Ограничение зафиксировано честно: при изменении контраста/заливки методы дают много ложных изменений.
        # Устойчивость к иной символике (CT-13) в rc.3 — PARTIAL, см. REQUIREMENTS_MATRIX.
        self.assertGreater(max(out.values()), 0.0)


if __name__ == '__main__':
    unittest.main()
