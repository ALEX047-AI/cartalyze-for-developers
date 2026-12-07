import unittest
from unittest.mock import patch

from cartalyze.benchmark import benchmark
from cartalyze.demo import make_pair
from cartalyze.engines import NativeEngine


class TestBenchmark(unittest.TestCase):
    def test_unavailable(self):
        with patch('cartalyze.benchmark.QGISEngine', side_effect=RuntimeError('missing')):
            r = benchmark(*make_pair(), repeats=2)
        self.assertEqual(r['engines']['native']['status'], 'ok')
        self.assertEqual(len(r['engines']['native']['wall_seconds']), 2)
        self.assertEqual(r['engines']['qgis']['status'], 'unavailable')
        self.assertIsNone(r['comparison'])

    def test_comparison_contract(self):
        # Test double only: not evidence of GDAL correctness.
        with patch('cartalyze.benchmark.QGISEngine', NativeEngine):
            r = benchmark(*make_pair(), repeats=1)
        self.assertEqual(r['comparison']['change_mask_iou'], 1)
        self.assertEqual(r['comparison']['registered_mae'], 0)

    def test_invalid_repeats(self):
        with self.assertRaises(ValueError):
            benchmark(*make_pair(), repeats=0)

    def test_engine_error(self):
        with patch('cartalyze.benchmark.QGISEngine') as factory:
            factory.return_value.analyze.side_effect = ValueError('failure')
            r = benchmark(*make_pair(), repeats=1)
        self.assertEqual(r['engines']['qgis']['status'], 'error')
        self.assertIsNone(r['comparison'])
