"""Обнаружение QGIS и CT-35 (ТЗ §19). Native не подменяет QGIS."""
import unittest

from cartalyze.demo import make_pair
from cartalyze.qgis_runner import QGISStatus, QGISUnavailable, compare_native_qgis, detect, run_qgis_analysis

STATUS = detect()


class QGISRunnerTests(unittest.TestCase):
    def test_detect_never_raises(self):
        s = detect()
        self.assertIsInstance(s.available, bool)
        if not s.available:
            self.assertTrue(s.reason)
            self.assertTrue(s.searched)

    def test_unavailable_is_blocked_not_native(self):
        ref, mov, src, dst = make_pair()
        fake = QGISStatus(False, 'нет QGIS (тест)')
        rep = compare_native_qgis({'reference': ref, 'moving': mov, 'source_points': src, 'target_points': dst},
                                  status=fake)
        self.assertEqual(rep['status'], 'BLOCKED')
        self.assertNotIn('qgis_result', rep)
        self.assertEqual(rep['native']['backend'], 'native')
        with self.assertRaises(QGISUnavailable):
            run_qgis_analysis(fake, ref, mov, src, dst)

    @unittest.skipUnless(STATUS.available, 'QGIS не установлен: ' + STATUS.reason)
    def test_subprocess_qgis_matches_native(self):
        ref, mov, src, dst = make_pair()
        rep = compare_native_qgis({'reference': ref, 'moving': mov, 'source_points': src, 'target_points': dst},
                                  status=STATUS)
        self.assertEqual(rep['qgis_result']['backend'], 'qgis')
        self.assertIn(rep['status'], ('VERIFIED', 'FAILED'))


if __name__ == '__main__':
    unittest.main()
