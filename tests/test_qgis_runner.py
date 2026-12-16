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
        self.assertEqual(rep['status'], 'VERIFIED', rep.get('metrics'))

    @unittest.skipUnless(STATUS.available, 'QGIS не установлен: ' + STATUS.reason)
    def test_ct35_transforms_within_tolerances(self):
        """CT-35: те же входы в Native (OpenCV) и в процессе QGIS (GDAL) — допуски DEFAULT_TOLERANCES, не ослаблены."""
        import cv2
        import numpy as np
        ref, mov0, _, _ = make_pair()
        h, w = ref.shape[:2]
        grid = np.array([[40, 30], [440, 30], [40, 290], [440, 290], [240, 160], [120, 220]], float)
        cases = {'сдвиг': np.array([[1, 0, 6.0], [0, 1, -4.0]]),
                 'поворот 4° и масштаб 1.03': cv2.getRotationMatrix2D((240, 160), 4, 1.03),
                 'аффинное со скосом': np.array([[1, 0.05, 3.0], [0.0, 1, 2.0]])}
        for name, m in cases.items():
            moving = cv2.warpAffine(mov0, m, (w, h), flags=cv2.INTER_LINEAR)
            src = np.hstack([grid, np.ones((len(grid), 1))]) @ m.T
            rep = compare_native_qgis({'reference': ref, 'moving': moving, 'source_points': src, 'target_points': grid,
                                       'threshold': 30}, status=STATUS)
            with self.subTest(name):
                self.assertEqual(rep['qgis_result']['backend'], 'qgis')
                self.assertEqual(rep['status'], 'VERIFIED', rep['metrics'])
                print(f"[CT-35] {name}: {rep['metrics']}")


if __name__ == '__main__':
    unittest.main()
