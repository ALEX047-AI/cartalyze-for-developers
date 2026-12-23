"""GUI-тесты в offscreen-режиме (без дисплея). Пропускаются, если Qt недоступен."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox

    from cartalyze.gui.main_window import MainWindow
    from cartalyze.gui.workers import TaskThread
    HAVE_QT = True
except ImportError as exc:                                  # pragma: no cover
    HAVE_QT = False
    QT_ERROR = str(exc)

from cartalyze.project import Project

from .helpers import write_pair


def wait_for(cond, timeout=30.0):
    app = QApplication.instance()
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


@unittest.skipUnless(HAVE_QT, 'PySide6/Qt недоступен')
class GuiBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ref, self.mov, self.src, self.dst, *_ = write_pair(self.dir / 'm')
        self.settings = QSettings(str(self.dir / 's.ini'), QSettings.Format.IniFormat)
        self.settings.setValue('ui/mode', 'expert')  # тест интерфейса эксперта (Concept D); простой режим — test_guided_ui
        self.win = MainWindow(settings=self.settings)

    def tearDown(self):
        self.win.project.dirty = False
        self.win.close()
        self.tmp.cleanup()

    def load_demo(self):
        p = Project('GUI')
        p.add_layer(self.ref, 'Эталон', 'reference')
        p.add_layer(self.mov, 'Совмещаемая', 'moving')
        p.set_points(self.src.tolist(), self.dst.tolist())
        self.win.project = p
        self.win._rebuild_project_state()


@unittest.skipUnless(HAVE_QT, 'PySide6/Qt недоступен')
class GuiTests(GuiBase):
    def test_empty_state_start_page(self):
        self.assertIs(self.win.stack.currentWidget(), self.win.start)
        self.assertFalse(self.win.view_ref.has_image())
        self.assertIn('Cartalyze', self.win.windowTitle())

    def test_full_analysis_through_gui_and_result_views(self):
        self.load_demo()
        self.assertTrue(self.win.view_ref.has_image() and self.win.view_mov.has_image())
        self.win.run_analysis_clicked()
        self.assertTrue(wait_for(lambda: self.win.project.last_result is not None))
        res = self.win.project.last_result
        self.assertEqual(res.statistics['changed_pixels'], 3111)
        self.assertTrue(self.win.view_res.has_image())
        for i in range(self.win.res_mode.count()):
            self.win.res_mode.setCurrentIndex(i)
            self.assertTrue(self.win.view_res.has_image())
        self.assertIn('различия пикселей', self.win.comparison.output.toPlainText())
        self.assertTrue(self.win.comparison.run.isEnabled())

    def test_cancel_analysis_keeps_ui_responsive_and_files_intact(self):
        self.load_demo()
        before = self.ref.read_bytes()
        slow = threading.Event()

        def job(token, progress):
            while not token.cancelled:
                slow.wait(0.01)
            token.check()
        self.win.thread = TaskThread(job, self.win)
        self.win.thread.cancelled.connect(lambda: self.win._analysis_ended('Анализ отменён'))
        self.win.comparison.set_running(True)
        self.win.thread.start()
        self.assertTrue(wait_for(lambda: self.win.thread.isRunning(), 5))
        self.assertFalse(self.win.comparison.run.isEnabled())
        self.win.cancel_analysis()
        self.assertTrue(wait_for(lambda: self.win.comparison.run.isEnabled()))
        self.assertIn('отменён', self.win.comparison.output.toPlainText())
        self.assertEqual(self.ref.read_bytes(), before)
        self.assertIsNone(self.win.project.last_result)

    def test_failed_analysis_shows_error(self):
        self.load_demo()
        self.win.registration.clear()
        with mock.patch.object(QMessageBox, 'warning') as warn:
            self.win.run_analysis_clicked()
        warn.assert_called_once()
        self.assertIn('трёх', warn.call_args[0][2])

    def test_unsaved_changes_prompt(self):
        self.load_demo()
        self.assertTrue(self.win.project.dirty)
        with mock.patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Cancel) as q:
            self.assertFalse(self.win.confirm_discard())
        q.assert_called_once()
        with mock.patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Discard):
            self.assertTrue(self.win.confirm_discard())
        self.win.project.dirty = False
        self.assertTrue(self.win.confirm_discard())

    def test_layer_panel_visibility_role_opacity_order(self):
        self.load_demo()
        lp, p = self.win.layers, self.win.project
        lp.tree.topLevelItem(1).setSelected(True)
        lp._opacity_changed(40)
        self.assertEqual(p.layers[1].opacity, 0.4)
        lp._role_chosen(lp.role.findData('other'))
        self.assertEqual(p.layers[1].role, 'other')
        self.assertFalse(self.win.view_mov.has_image())
        lp._move(-1)
        self.assertEqual(p.layers[0].name, 'Совмещаемая')

    def test_registration_panel_point_flow_and_editing(self):
        self.load_demo()
        rp = self.win.registration
        rp.clear()
        self.assertEqual(len(self.win.project.registration['source']), 0)
        rp.on_reference_click(1, 1)
        self.assertIn('Сначала', rp.status.text())
        rp.on_moving_click(10, 20)
        rp.on_reference_click(11, 22)
        self.assertEqual(self.win.project.registration['source'], [[10.0, 20.0]])
        self.assertEqual(self.win.project.registration['target'], [[11.0, 22.0]])
        rp.table.item(0, 1).setText('abc')
        self.assertIn('числами', rp.status.text())
        rp.table.item(0, 1).setText('12.5')
        self.assertEqual(self.win.project.registration['source'], [[12.5, 20.0]])
        rp.table.selectRow(0)
        rp.delete_selected()
        self.assertEqual(self.win.project.registration['source'], [])

    def test_qgis_unavailable_is_disclosed(self):
        item = self.win.registration.engine.model().item(1)
        self.assertFalse(item.isEnabled())
        self.assertIn('недоступен', self.win.registration.engine.itemText(1))

    def test_assistant_unconfigured_state_and_settings_dialog(self):
        from cartalyze.gui.dialogs import AssistantSettingsDialog
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch('cartalyze.assistant.keystore._keyring', return_value=None), \
                mock.patch.dict('cartalyze.assistant.keystore._session_keys', {}, clear=True):
            self.win.refresh_assistant_state()
            ap = self.win.assistant_panel
            self.assertIn('ИИ не настроен', ap.status.text())
            self.assertFalse(ap.send.isEnabled())
            self.win.ask_assistant('привет')                      # не уходит в сеть, объясняет причину
            self.assertIn('ИИ не настроен', ap.history.toPlainText())
            dlg = AssistantSettingsDialog(self.settings)
            titles = [dlg.provider.itemText(i) for i in range(dlg.provider.count())]
            self.assertEqual(titles, ['Mistral', 'Groq', 'OpenRouter', 'Ollama (локально)', 'Custom API'])
            dlg.provider.setCurrentIndex(dlg.provider.findData('ollama'))
            self.assertEqual(dlg.url.text(), 'http://localhost:11434/v1')
            self.assertFalse(dlg.key.isEnabled())
            dlg.provider.setCurrentIndex(dlg.provider.findData('groq'))
            self.assertEqual(dlg.model.text(), 'llama-3.3-70b-versatile')
            self.assertTrue(dlg.key.isEnabled())
            self.assertFalse(dlg.consent.isChecked())
            dlg.key.setText('test-key-not-real')
            dlg.consent.setChecked(True)
            dlg.timeout.setValue(45)
            dlg._accept()
            self.assertEqual(dlg.config.provider, 'groq')
            self.assertEqual(dlg.config.timeout, 45.0)
            self.settings.sync()
            self.assertNotIn('test-key-not-real', Path(self.settings.fileName()).read_text(encoding='utf-8'))
            self.win.config = dlg.config
            self.win.refresh_assistant_state()
            self.assertTrue(self.win.assistant_panel.send.isEnabled())
            self.assertIn('Groq', self.win.assistant_panel.status.text())
        self.assertTrue(self.win.stack is not None)

    def test_layouts_and_themes_at_supported_resolutions(self):
        self.load_demo()
        self.win.apply_theme('light')
        for w, h in ((1366, 768), (1920, 1080)):
            self.win.resize(w, h)
            self.win.show()
            self.app.processEvents()
            img = self.win.grab()
            self.assertEqual((img.width(), img.height()), (w, h))
            central = self.win.stack.geometry()
            self.assertGreater(central.width(), 300)
            self.assertGreater(central.height(), 300)
        self.win.apply_theme('dark')

    def test_research_panel_shows_the_experiment_that_was_actually_run(self):
        """Регрессия по скриншоту 08_research: выбран «Стресс-тест», а показывался результат бенчмарка."""
        rp = self.win.research
        rp.repeats.setValue(1)
        rp.which.setCurrentIndex(rp.which.findData('stress'))
        self.win.run_research('benchmark')                 # запущен другой эксперимент, чем выбран в списке
        self.assertFalse(rp.run.isEnabled())
        self.assertTrue(wait_for(lambda: rp.run.isEnabled(), 90))
        self.assertIn('Бенчмарк движков', rp.header.text())        # заголовок берётся из результата, не из списка
        self.assertNotIn('Стресс', rp.header.text())
        self.assertEqual(rp.table.columnCount(), 6)
        self.assertEqual(rp.table.item(0, 0).text(), 'native')
        self.assertIn('Синтетические', rp.header.text())
        rp.which.setCurrentIndex(rp.which.findData('refinement'))
        self.win.run_research(rp.which.currentData())
        self.assertTrue(wait_for(lambda: rp.run.isEnabled() and 'Уточнение' in rp.header.text(), 90))
        self.assertTrue(rp.export.isEnabled())


@unittest.skipUnless(HAVE_QT, 'PySide6/Qt недоступен')
class GuiFeatureTests(GuiBase):
    """История анализов, области интереса и заметки."""

    def test_history_list_open_and_repeat(self):
        self.load_demo()
        self.win.run_analysis_clicked()
        self.assertTrue(wait_for(lambda: self.win.project.last_result is not None))
        self.assertEqual(self.win.comparison.history.count(), 1)
        self.assertIn('manual/baseline', self.win.comparison.history.item(0).text())
        self.win.project.last_result = None
        self.win.comparison.history.setCurrentRow(0)
        self.win.comparison.open_run.click()
        self.assertEqual(self.win.project.last_result.statistics['changed_pixels'], 3111)
        self.win.comparison.method.setCurrentIndex(self.win.comparison.method.findData('refined'))
        self.win.comparison.history.setCurrentRow(0)
        self.win.comparison.repeat_run.click()
        self.assertTrue(wait_for(lambda: self.win.comparison.history.count() == 2))
        self.assertEqual(self.win.comparison.method.currentData(), 'baseline')   # восстановлены параметры запуска

    def test_roi_and_notes_by_clicks_and_delete(self):
        self.load_demo()
        ap = self.win.annotations
        ap.text.setText('участок А')
        ap.roi_btn.setChecked(True)
        self.assertTrue(self.win.view_ref.pick_mode)
        self.assertFalse(self.win.view_mov.pick_mode)
        self.win._ref_clicked(200, 60)
        self.assertEqual(len(self.win.project.annotations), 0)
        self.win._ref_clicked(300, 140)
        roi = self.win.project.annotations[0]
        self.assertEqual((roi['kind'], roi['text']), ('roi', 'участок А'))
        self.assertEqual(roi['rect'][2:], [100.0, 80.0])
        ap.note_btn.setChecked(True)
        self.assertFalse(ap.roi_btn.isChecked())
        self.win._ref_clicked(10, 10)
        self.assertEqual(len(self.win.project.annotations), 2)
        self.assertEqual(ap.list.count(), 2)
        ap.list.setCurrentRow(0)
        ap.delete.click()
        self.assertEqual(len(self.win.project.annotations), 1)

    def test_switch_between_2d_and_3d_keeps_data(self):
        self.load_demo()
        self.win.run_analysis_clicked()
        self.assertTrue(wait_for(lambda: self.win.project.last_result is not None))
        self.win.tabs.setCurrentIndex(2)
        pv = self.win.preview3d
        self.assertIsNotNone(pv.texture)
        self.assertEqual(int(pv.mask.sum()), 3111)
        self.assertIsNone(pv.heights)                         # DEM нет: рельеф не выдумывается
        self.assertIn('плоская карта', pv.note.text())
        self.win.tabs.setCurrentIndex(0)
        self.assertTrue(self.win.view_ref.has_image())
        self.win.tabs.setCurrentIndex(2)
        self.assertFalse(pv.grab().toImage().isNull())
