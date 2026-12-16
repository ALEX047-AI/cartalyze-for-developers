import unittest

import numpy as np

from cartalyze.engines import QGISEngine


class TestQGIS(unittest.TestCase):
    def setUp(self):
        try:
            self.engine = QGISEngine()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        self.a = np.arange(12*16*3,dtype=np.uint8).reshape(12,16,3)
        self.points = np.array([[0,0],[15,0],[0,11],[15,11]],dtype=float)
    def test_identity(self):
        r = self.engine.analyze(self.a,self.a,self.points,self.points,validation=(self.points,self.points))
        np.testing.assert_array_equal(r.registered,self.a)
        self.assertTrue(r.overlap.all())
        self.assertFalse(r.changes.any())
        self.assertLess(r.validation_rmse_px,1e-8)
    def test_translation(self):
        b = np.zeros_like(self.a); b[:,2:] = self.a[:,:-2]
        r = self.engine.analyze(self.a,b,self.points+[2,0],self.points)
        np.testing.assert_array_equal(r.registered[:,:-2],self.a[:,:-2])
        self.assertFalse(r.overlap[:,-2:].any())
        self.assertFalse(r.changes.any())
    def test_degenerate(self):
        with self.assertRaises(ValueError):
            self.engine.analyze(self.a,self.a,[[0,0],[1,0],[2,0]],[[0,0],[1,0],[2,0]])


class TestEngineConsistency(unittest.TestCase):
    """Независимые движки на нескольких преобразованиях. Измеряется расхождение; эквивалентность не утверждается."""

    CASES = {
        'сдвиг': lambda: (np.array([[1, 0, 7.0], [0, 1, -4.0]])),
        'поворот 4° + масштаб 1.03': lambda: np.hstack([
            __import__('cv2').getRotationMatrix2D((240, 160), 4, 1.03)[:, :2],
            __import__('cv2').getRotationMatrix2D((240, 160), 4, 1.03)[:, 2:]]),
        'афинное (сдвиг по x)': lambda: np.array([[1, 0.05, 3.0], [0.0, 1, 2.0]]),
    }

    def setUp(self):
        try:
            import cv2  # noqa: F401
        except ImportError:
            self.skipTest('В интерпретаторе QGIS нет OpenCV: сверка Native/QGIS выполняется межпроцессно '
                          '(tests.test_qgis_runner.test_ct35_transforms_within_tolerances)')
        from cartalyze.engines import NativeEngine
        try:
            self.q = QGISEngine()
        except RuntimeError as exc:
            self.skipTest(str(exc))
        self.n = NativeEngine()

    def test_native_vs_qgis_on_transforms(self):
        import cv2

        from cartalyze.demo import make_pair
        ref, mov0, _, _ = make_pair()
        h, w = ref.shape[:2]
        grid = np.array([[40, 30], [440, 30], [40, 290], [440, 290], [240, 160], [120, 220]], float)
        report = []
        for name, mk in self.CASES.items():
            m = mk()
            moving = cv2.warpAffine(mov0, m, (w, h), flags=cv2.INTER_LINEAR)
            src = (np.hstack([grid, np.ones((len(grid), 1))]) @ m.T)       # точки на совмещаемой карте
            a = self.n.analyze(ref, moving, src, grid, threshold=30)
            b = self.q.analyze(ref, moving, src, grid, threshold=30)
            both = a.overlap & b.overlap
            dis = float((a.overlap != b.overlap).mean())
            diff = np.abs(a.registered.astype(int) - b.registered.astype(int)).max(axis=2)
            mean_diff = float(diff[both].mean())
            inter, union = int((a.changes & b.changes).sum()), int((a.changes | b.changes).sum())
            iou = inter / union if union else 1.0
            report.append((name, dis, mean_diff, iou, int(a.changes.sum()), int(b.changes.sum())))
            self.assertLess(dis, 0.03, name)                 # перекрытия различаются на единицы процентов (край)
        for row in report:
            print('[Native vs QGIS] {}: расхождение перекрытия {:.4f}, средн. |Δ| регистрации {:.2f}, IoU масок {:.3f} '
                  '(пикс. Native={}, QGIS={})'.format(*row))


if __name__ == '__main__':
    unittest.main()
