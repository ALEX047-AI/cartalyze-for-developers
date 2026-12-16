import os
import unittest

import numpy as np

from cartalyze.demo import make_pair
from cartalyze.preview3d import BACKGROUND, Camera, PreviewError, prepare_heights, render


class Preview3DTests(unittest.TestCase):
    def setUp(self):
        self.tex = make_pair()[0]
        self.mask = np.zeros(self.tex.shape[:2], bool)
        self.mask[75:126, 215:276] = True

    def test_flat_plane_renders_map_and_mask(self):
        img = render(self.tex, (640, 480), Camera(yaw=0, pitch=90), mask=self.mask)
        self.assertEqual(img.shape, (480, 640, 3))
        bg = np.array(BACKGROUND)
        covered = (np.abs(img.astype(int) - bg).sum(axis=2) > 30)
        self.assertGreater(covered.mean(), 0.3)
        red = (img[:, :, 0] > 200) & (img[:, :, 1] < 150) & (img[:, :, 2] < 150)
        self.assertGreater(red.sum(), 200)                  # маска различий видна

    def test_camera_rotation_changes_image_and_reset_is_deterministic(self):
        a = render(self.tex, (400, 300), Camera())
        b = render(self.tex, (400, 300), Camera(yaw=40, pitch=30))
        self.assertGreater(np.abs(a.astype(int) - b.astype(int)).mean(), 1.0)
        np.testing.assert_array_equal(a, render(self.tex, (400, 300), Camera()))

    def test_zoom_enlarges_map(self):
        def coverage(d):
            img = render(self.tex, (400, 300), Camera(distance=d))
            return (np.abs(img.astype(int) - np.array(BACKGROUND)).sum(axis=2) > 30).mean()
        self.assertGreater(coverage(1.4), coverage(3.0))

    def test_dem_mesh_is_bounded_and_vertical_scale_changes_view(self):
        yy, xx = np.mgrid[0:320, 0:480]
        dem = (np.sin(xx / 40.0) + np.cos(yy / 30.0)).astype(np.float32)
        h = prepare_heights(dem, self.tex.shape[:2])
        self.assertEqual((h.min(), h.max()), (0.0, 1.0))
        flat = render(self.tex, (400, 300), Camera(vertical_scale=0), heights=h)
        tall = render(self.tex, (400, 300), Camera(vertical_scale=8), heights=h)
        self.assertGreater(np.abs(flat.astype(int) - tall.astype(int)).mean(), 0.5)

    def test_invalid_inputs(self):
        with self.assertRaises(PreviewError):
            render(np.zeros((1, 1, 3), np.uint8))
        with self.assertRaises(PreviewError):
            render(self.tex, mask=np.zeros((2, 2), bool))
        with self.assertRaises(PreviewError):
            render(self.tex, heights=np.zeros((2, 2)))
        with self.assertRaises(PreviewError):
            prepare_heights(np.full((4, 4), np.nan), (4, 4))
        with self.assertRaises(PreviewError):
            render(self.tex, (4, 4))


@unittest.skipUnless(os.environ.get('QT_QPA_PLATFORM') == 'offscreen' or os.environ.get('DISPLAY'), 'нет Qt-платформы')
class WidgetTests(unittest.TestCase):
    def test_widget_without_and_with_data(self):
        from PySide6.QtWidgets import QApplication

        from cartalyze.gui.preview3d_widget import Preview3DWidget
        app = QApplication.instance() or QApplication([])
        w = Preview3DWidget()
        w.resize(700, 500)
        empty = w.grab().toImage()
        self.assertFalse(empty.isNull())
        tex = make_pair()[0]
        w.set_data(tex, None, None)
        self.assertIn('плоская карта', w.note.text())
        self.assertFalse(w.vscale.isEnabled())
        before = w.camera
        w.camera = Camera(yaw=30, pitch=40)
        w.reset_view()
        self.assertEqual(w.camera.yaw, before.yaw)
        w.set_data(tex, None, np.random.default_rng(1).random((320, 480)))
        self.assertTrue(w.vscale.isEnabled())
        self.assertFalse(w.grab().toImage().isNull())
        del app


if __name__ == '__main__':
    unittest.main()


@unittest.skipUnless(os.environ.get('QT_QPA_PLATFORM') == 'offscreen' or os.environ.get('DISPLAY'), 'нет Qt-платформы')
class WidgetInteractionTests(unittest.TestCase):
    def test_rotate_zoom_pan_tilt_reset_and_2d_3d_switch(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QMouseEvent, QWheelEvent
        from PySide6.QtWidgets import QApplication

        from cartalyze.gui.preview3d_widget import Preview3DWidget
        app = QApplication.instance() or QApplication([])
        w = Preview3DWidget()
        w.resize(700, 500)
        w.set_data(make_pair()[0])
        c0 = w.camera

        def mouse(kind, pos, button, buttons):
            return QMouseEvent(kind, QPointF(*pos), QPointF(*pos), button, buttons, Qt.KeyboardModifier.NoModifier)
        T = QMouseEvent.Type
        w.mousePressEvent(mouse(T.MouseButtonPress, (100, 100), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton))
        w.mouseMoveEvent(mouse(T.MouseMove, (150, 130), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton))
        self.assertNotEqual(w.camera.yaw, c0.yaw)                      # вращение
        self.assertEqual(w.tilt.value(), int(w.camera.pitch))
        p0 = (w.camera.pan_x, w.camera.pan_y)
        w.mouseMoveEvent(mouse(T.MouseMove, (180, 150), Qt.MouseButton.NoButton, Qt.MouseButton.RightButton))
        self.assertNotEqual((w.camera.pan_x, w.camera.pan_y), p0)      # перемещение
        d0 = w.camera.distance
        w.wheelEvent(QWheelEvent(QPointF(50, 50), QPointF(50, 50), QPoint(0, 0),
                                 QPoint(0, 120), Qt.MouseButton.NoButton,
                                 Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
        self.assertLess(w.camera.distance, d0)                         # приближение
        w.tilt.setValue(80)
        self.assertEqual(w.camera.pitch, 80.0)                         # наклон камеры
        w.reset_view()
        self.assertEqual((w.camera.yaw, w.camera.pan_x, w.camera.distance), (c0.yaw, 0.0, c0.distance))
        del app


class FieldTrialRegressionTests(unittest.TestCase):
    """Полевые испытания rc.3: дефекты 5 (холм как яма) и 4 (NoData DEM)."""

    def test_hill_rises_above_plane(self):
        import numpy as np

        from cartalyze.preview3d import _project, preset_camera
        for name in ('low', 'perspective'):
            cam = preset_camera(name)
            base, top = _project(np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.25]]), cam, (400, 300))[0]
            self.assertLess(top[1], base[1] - 5, name)        # вершина выше основания на экране

    def test_south_edge_nearer_than_north(self):
        import numpy as np

        from cartalyze.preview3d import Camera, _project
        _, depth = _project(np.array([[0.0, -0.5, 0.0], [0.0, 0.5, 0.0]]), Camera(yaw=0.0, pitch=30.0), (400, 300))
        self.assertLess(depth[0], depth[1])

    def test_nodata_excluded_from_normalisation(self):
        import numpy as np

        from cartalyze.preview3d import prepare_heights
        dem = np.full((20, 20), 400.0)
        dem[5:15, 5:15] = 480.0
        dem[0, :] = -9999.0
        h = prepare_heights(dem, (20, 20), nodata=-9999.0)
        self.assertAlmostEqual(float(h[10, 10]), 1.0)
        self.assertAlmostEqual(float(h[2, 2]), 0.0)
