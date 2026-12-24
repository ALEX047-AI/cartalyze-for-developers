"""Простой режим 2.1 (offscreen): стартовый экран, мастер, шаги 1–5, отчёт HTML/PDF, переключение в эксперта."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox

    from cartalyze.gui.main_window import MainWindow
    HAVE_QT = True
except ImportError:                                         # pragma: no cover
    HAVE_QT = False

from cartalyze.geo import GeoRef
from cartalyze.io_raster import save_geotiff

from .helpers import write_pair


def wait_for(cond, timeout=60.0):
    app = QApplication.instance()
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def write_georef_pair(folder: Path):
    """Две GeoTIFF одной территории со сдвигом окна; на B добавлен квадрат 30×30 пикс (= 30×30 м)."""
    rng = np.random.default_rng(11)
    big = (rng.random((260, 300, 3)) * 70 + 90).astype(np.uint8)
    a = big[0:220, 0:260].copy()
    b = big[20:240, 30:290].copy()
    b[80:110, 100:130] = (250, 40, 40)
    folder.mkdir(parents=True, exist_ok=True)
    ga = GeoRef((1.0, 0.0, 400000.0, 0.0, -1.0, 6100000.0), 'EPSG:32637')
    gb = GeoRef((1.0, 0.0, 400030.0, 0.0, -1.0, 6099980.0), 'EPSG:32637')
    save_geotiff(folder / 'karta_1975.tif', a, ga)
    save_geotiff(folder / 'karta_2000.tif', b, gb)
    return folder / 'karta_1975.tif', folder / 'karta_2000.tif'


@unittest.skipUnless(HAVE_QT, 'PySide6/Qt недоступен')
class GuidedBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.settings = QSettings(str(self.dir / 's.ini'), QSettings.Format.IniFormat)
        self.win = MainWindow(settings=self.settings)
        self.win.resize(1366, 768)
        self.win.show()
        self.app.processEvents()

    def tearDown(self):
        th = self.win.thread
        if th is not None and th.isRunning():
            th.cancel()
            th.wait(5000)
        self.win.project.dirty = False
        self.win.close()
        self.tmp.cleanup()


class GuidedStartTests(GuidedBase):
    def test_default_is_simple_with_welcome(self):
        w = self.win
        self.assertEqual(w.ui_mode, 'simple')
        self.assertIs(w.stack.currentWidget(), w.welcome)
        self.assertFalse(w.header.isVisible())
        self.assertFalse(w.step_rail.isVisible())
        self.assertEqual(w.theme_name, 'light')
        self.assertEqual(set(w.welcome.actions), {'compare', 'open', 'demo'})

    def test_theme_stylesheet_is_on_window_not_application(self):
        """2.1: таблица стилей приложения перерисовывала все окна процесса (смена темы 11–22 с)."""
        from cartalyze.gui.theme import stylesheet
        w = self.win
        w.apply_theme('dark')
        self.assertEqual(self.app.styleSheet(), '')
        self.assertEqual(w.styleSheet(), stylesheet('dark'))
        w.apply_theme('light')
        self.assertEqual(w.styleSheet(), stylesheet('light'))
        from PySide6.QtGui import QPalette
        from PySide6.QtWidgets import QToolTip

        from cartalyze.gui.theme import PALETTES
        self.assertEqual(QToolTip.palette().color(QPalette.ColorRole.ToolTipBase).name(),
                         PALETTES['light']['panel'].lower())

    def test_expert_setting_keeps_concept_d(self):
        s = QSettings(str(self.dir / 'e.ini'), QSettings.Format.IniFormat)
        s.setValue('ui/mode', 'expert')
        w = MainWindow(settings=s)
        try:
            self.assertEqual(w.ui_mode, 'expert')
            self.assertIs(w.stack.currentWidget(), w.start)
            self.assertEqual(w.theme_name, 'dark')
        finally:
            w.close()


class GuidedFlowTests(GuidedBase):
    def test_wizard_georef_run_report_and_expert_toggle(self):
        w, g = self.win, self.win.guided
        a, b = write_georef_pair(self.dir / 'maps')
        self.assertTrue(g.compare_wizard({'a': str(a), 'b': str(b), 'year_a': '', 'year_b': '', 'run_now': True}))
        self.assertIs(w.stack.currentWidget(), w.workspace)
        self.assertTrue(w.step_rail.isVisible())
        self.assertFalse(w.left_panel.isVisible())
        self.assertEqual(w.right_panel.current_key(), 'guide')
        p = w.project
        self.assertEqual(p.layer_by_role('reference').date, '1975')       # год из имени файла
        self.assertEqual(p.layer_by_role('moving').date, '2000')
        self.assertEqual(w.registration.mode.currentData(), 'georef')     # обе карты с привязкой
        g._refresh_align()
        self.assertIn('Выбрано «По координатам»', g.panel.align.recommend.text())
        self.assertFalse(g.panel.compare.status.text().startswith('Сначала выберите'))   # карты выбраны
        w.registration.mode.setCurrentIndex(w.registration.mode.findData('orb'))
        g._refresh_align()
        self.assertIn('«По координатам» обычно точнее', g.panel.align.recommend.text())  # не противоречит выбору
        w.registration.mode.setCurrentIndex(w.registration.mode.findData('georef'))
        self.assertTrue(wait_for(lambda: p.last_result is not None and g.step == 3), 'анализ не завершился')
        res = p.last_result
        self.assertEqual(res.params.registration, 'georef')
        np.testing.assert_allclose(res.matrix[:2, 2], [30, 20], atol=1e-6)
        self.assertGreaterEqual(res.statistics['regions'], 1)
        big = res.regions[0]
        x, y, bw, bh = big['bbox_px']                                    # квадрат 100+30, 80+20 в координатах A
        self.assertLessEqual(abs(x - 130) + abs(y - 100), 2)
        self.assertLessEqual(abs(bw - 30) + abs(bh - 30), 4)
        ch = g.panel.changes
        self.assertTrue(ch.body.isVisibleTo(g.panel))
        self.assertEqual(ch.big['regions'].text(), str(res.statistics['regions']))
        self.assertIn('м²', ch.big['area'].text())
        g.show_view('heatmap')
        self.assertEqual(w.res_mode.currentData(), 'heatmap')
        g.show_view('swipe')
        self.assertEqual(w.view_mode, 'slider')
        g._focus_region(ch.regions.item(0))
        # шаг 5: отчёты
        g.go(4)
        html = g.save_report('html', str(self.dir / 'r.html'))
        pdf = g.save_report('pdf', str(self.dir / 'r.pdf'))
        self.assertTrue(html.read_text(encoding='utf-8').count('data:image/png;base64,') == 4)
        self.assertTrue(pdf.read_bytes().startswith(b'%PDF'))
        # изображения считаются по объектам PDF (без внешних пакетов: в Linux-сборке нет pymupdf); текст — pymupdf
        self.assertGreaterEqual(pdf.read_bytes().count(b'/Subtype /Image'), 4)
        try:
            import pymupdf
        except ImportError:
            pymupdf = None
        text = ''
        if pymupdf is not None:
            with pymupdf.open(str(pdf)) as doc:
                text = ''.join(pg.get_text() for pg in doc)
                self.assertGreaterEqual(sum(len(pg.get_images()) for pg in doc), 4)
        if pymupdf is not None and self.app.platformName() != 'offscreen':  # у offscreen нет шрифтов: текст — квадраты
            self.assertIn('Сравнение карт', text)
            self.assertIn(res.metadata['changes_sha256'][:16], text.replace('\n', ''))
        self.assertEqual(g.rail.done, {0, 1, 2, 3, 4})
        # эксперт и обратно: проект и результат те же
        w.set_ui_mode('expert')
        self.assertTrue(w.header.isVisible())
        self.assertFalse(w.step_rail.isVisible())
        self.assertNotEqual(w.right_panel.current_key(), 'guide')
        self.assertIs(w.project.last_result, res)
        w.set_ui_mode('simple')
        self.assertEqual(g.step, 3)
        self.assertEqual(self.settings.value('ui/mode'), 'simple')

    def test_png_pair_manual_points_step(self):
        w, g = self.win, self.win.guided
        ref, mov, src, dst, *_ = write_pair(self.dir / 'm')
        self.assertTrue(g.compare_wizard({'a': str(ref), 'b': str(mov), 'run_now': False}))
        self.assertEqual(g.step, 1)
        self.assertFalse(g.panel.align.options['georef'].isEnabled())     # нет привязки — нет «по координатам»
        self.assertIn(w.registration.mode.currentData(), ('orb', 'sift'))
        self.assertEqual(w.comparison.method.currentData(), 'robust')     # без привязки — «разные издания»
        g.panel.align.options['manual'].setChecked(True)
        self.assertEqual(w.registration.mode.currentData(), 'manual')
        self.assertTrue(g.panel.align.manual_box.isVisibleTo(g.panel))
        g.panel.align.pick.setChecked(True)
        self.assertTrue(w.registration.pick.isChecked())
        self.assertEqual(w.right_panel.current_key(), 'guide')
        g.panel.align.pick.setChecked(False)
        w.project.set_points(src.tolist(), dst.tolist())
        w.registration.load_from_project()
        g.refresh()
        self.assertIn(f'Пар точек: {len(src)}', g.panel.align.count.text())
        g._undo_point()
        self.assertIn(f'Пар точек: {len(src) - 1}', g.panel.align.count.text())
        g.go(2)
        g.panel.compare.kinds['same'].setChecked(True)
        self.assertEqual(w.comparison.method.currentData(), 'refined')
        g.panel.compare.sens.setValue(5)
        self.assertEqual(w.comparison.threshold.value(), 10.0)
        g.run()
        self.assertTrue(wait_for(lambda: w.project.last_result is not None and g.step == 3))
        self.assertEqual(w.project.last_result.params.registration, 'manual')

    def test_georeferenced_scan_goes_to_free_slot(self):
        """Кнопка «Привязать скан…» на шаге 1; записанный GeoTIFF занимает свободную ячейку A/B."""
        w, g = self.win, self.win.guided
        a, b = write_georef_pair(self.dir / 'g')
        self.assertTrue(g.compare_wizard({'a': str(a), 'b': str(b), 'run_now': False}))
        g.go(0)
        self.assertTrue(g.panel.maps.georef.isVisibleTo(g.panel))
        w.project.remove_layer(w.project.layer_by_role('moving').id)
        w._add_georeferenced(str(b))
        self.assertIsNotNone(w.project.layer_by_role('moving'))
        self.assertEqual(w.project.layer_by_role('moving').name.split('.')[0], 'karta_2000')

    def test_wizard_validation(self):
        from cartalyze.gui.guided import CompareWizard
        ref, _mov, *_ = write_pair(self.dir / 'v')
        dlg = CompareWizard(self.win)
        dlg.paths[0].setText(str(ref))
        dlg.paths[1].setText(str(ref))
        dlg._accept()
        self.assertIn('один и тот же', dlg.error.text())
        self.assertTrue(dlg.georef[0] is False)

    def test_failed_auto_registration_explained(self):
        w, g = self.win, self.win.guided
        from PIL import Image
        for name, v in (('a.png', 128), ('b.png', 100)):
            Image.fromarray(np.full((120, 140, 3), v, np.uint8)).save(self.dir / name)   # нет признаков
        g.compare_wizard({'a': str(self.dir / 'a.png'), 'b': str(self.dir / 'b.png'), 'run_now': False})
        g.go(2)
        with mock.patch.object(QMessageBox, 'warning'):
            g.run()
            wait_for(lambda: not (w.thread is not None and w.thread.isRunning()), 30)
            self.app.processEvents()
        self.assertIsNone(w.project.last_result)
        self.assertIn('шаге 2', g.panel.compare.status.text())


if __name__ == '__main__':
    unittest.main()
