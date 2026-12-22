"""Дефект 10: при большой доле различий попиксельный метод подсказывает robust + histogram (условные знаки изданий)."""
import unittest

import numpy as np

from cartalyze.analysis import AnalysisParams, run_analysis


class SymbologyHintTests(unittest.TestCase):
    def test_hint_for_massive_differences(self):
        rng = np.random.default_rng(1)
        ref = rng.integers(0, 255, (120, 160, 3), dtype=np.uint8)
        mov = rng.integers(0, 255, (120, 160, 3), dtype=np.uint8)
        p = AnalysisParams.from_dict({'method': 'baseline', 'registration': 'saved'})
        res = run_analysis(ref, mov, p, saved_matrix=np.eye(3))
        self.assertTrue(any('robust' in w and 'histogram' in w for w in res.warnings), res.warnings)

    def test_no_hint_for_small_change(self):
        ref = np.full((120, 160, 3), 200, np.uint8)
        mov = ref.copy()
        mov[10:20, 10:20] = 20
        p = AnalysisParams.from_dict({'method': 'baseline', 'registration': 'saved'})
        res = run_analysis(ref, mov, p, saved_matrix=np.eye(3))
        self.assertFalse(any('histogram' in w for w in res.warnings))


if __name__ == '__main__':
    unittest.main()
