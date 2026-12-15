"""GUI 2.0 (offscreen): новые рабочие пространства на демо-проекте, Undo/Redo, AI Center Offline (CT-08, CT-28)."""
from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from cartalyze.demo_project import build_demo_project  # noqa: E402

APP = QApplication.instance() or QApplication([])


def _wait(thread, timeout=60.0) -> None:
    t0 = time.time()
    while thread is not None and thread.isRunning() and time.time() - t0 < timeout:
        APP.processEvents()
        time.sleep(0.02)
    for _ in range(20):
        APP.processEvents()


class Gui2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from cartalyze.gui.main_window import MainWindow
        cls.tmp = Path(tempfile.mkdtemp(prefix='cz gui2 демо '))
        cls.settings = QSettings(str(cls.tmp / 'settings.ini'), QSettings.Format.IniFormat)
        cls.win = MainWindow(settings=cls.settings)
        cls.win.project = build_demo_project(cls.tmp / 'demo')
        cls.win._rebuild_project_state()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.project.dirty = False
        cls.win.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_all_workspaces_open(self) -> None:
        for i in range(self.win.nav.count()):
            self.win.nav.setCurrentIndex(i)
            APP.processEvents()
            self.assertEqual(self.win.nav.currentIndex(), i)   # подсветка навигации совпадает с открытой страницей
        self.assertEqual(self.win.nav.count(), 8)
        self.win.nav.setCurrentIndex(0)

    def test_objects_detect_edit_undo(self) -> None:
        st = self.win.objects_studio
        st.run()
        _wait(st.thread)
        self.assertIsNotNone(st.editor)
        self.assertGreater(len(st.editor.predictions), 0)
        st.table.selectRow(0)
        st._edit('reject')
        self.assertEqual(st.editor.effective_objects(include_rejected=True)[0]['status'], 'rejected')
        st.undo()
        self.assertFalse(st.editor.edits)
        self.assertIn('objects_editor', self.win.project.extra)

    def test_epochs_tracking_three_epochs(self) -> None:
        st = self.win.epochs_studio
        st.refresh()
        self.assertGreaterEqual(len(st.dated_layers()), 3)
        st.track()
        _wait(st.thread)
        self.assertIsNotNone(st.result)
        types = {ev['type'] for p in st.result['pairs'] for ev in p['events']}
        self.assertIn('appeared', types)
        self.assertGreater(st.events.rowCount(), 0)

    def test_undo_redo_layer_rename(self) -> None:
        win = self.win
        layer = win.project.layers[0]
        old = layer.name
        win.project.rename_layer(layer.id, 'Переименовано')
        win._layers_changed()
        self.assertTrue(win.undo_stack.can_undo())
        win.undo_clicked()
        self.assertEqual(win.project.layer(layer.id).name, old)
        win.redo_clicked()
        self.assertEqual(win.project.layer(layer.id).name, 'Переименовано')

    def test_ai_center_offline_runs_real_tool(self) -> None:
        ai = self.win.ai_center
        ai.provider.setCurrentIndex(ai.provider.findData('offline'))
        ai.input.setText('покажи слои')
        ai.send()
        _wait(ai.thread)
        self.assertGreater(ai.cards.count(), 0)
        self.assertIn('list_layers', ai.cards.item(0).text())

    def test_ai_center_cloud_without_key_does_not_break_manual(self) -> None:
        ai = self.win.ai_center
        ai.provider.setCurrentIndex(ai.provider.findData('mistral'))
        os.environ.pop('MISTRAL_API_KEY', None)
        ai.input.setText('привет')
        ai.send()
        _wait(ai.thread)
        html = ai.chat.toHtml()
        self.assertTrue('Ошибка' in html or 'no_key' in html or 'ключ' in html.lower())
        # ручная функция работает без AI (CT-08)
        import numpy as np

        from cartalyze.statistics import roi_statistics
        self.assertEqual(roi_statistics(np.ones((4, 4), bool))['mask_pixels'], 16)
        ai.provider.setCurrentIndex(ai.provider.findData('offline'))


if __name__ == '__main__':
    unittest.main()
