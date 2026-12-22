"""Дефект 16: оценка памяти не ниже пика, измеренного на реальном листе 26 Мпикс (Tests/perf/memory_estimate_before.txt)."""
import unittest

import numpy as np

from cartalyze.analysis import METHODS, estimate_memory_bytes

MEASURED_GIB = {'baseline': 1.98, 'refined': 1.98, 'matched': 2.15, 'adaptive': 2.55, 'robust': 0.92}


class MemoryEstimateTests(unittest.TestCase):
    def test_not_below_measured_peak(self):
        a = np.empty((5600, 4687, 0))               # 26 248 600 пикс. — лист USGS Tempe
        for m in METHODS:
            self.assertGreaterEqual(estimate_memory_bytes(a, a, m) / 2**30, MEASURED_GIB[m], m)
            self.assertLess(estimate_memory_bytes(a, a, m) / 2**30, MEASURED_GIB[m] * 1.15, m)   # не завышена грубо


if __name__ == '__main__':
    unittest.main()
