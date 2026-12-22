"""Завершение сеанса Windows / закрытие установщиком (Restart Manager): открытые вопросы не блокируют выход,
несохранённая работа уходит в автосохранение, окно закрывается."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

try:
    from PySide6.QtCore import QSettings, QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox
    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@unittest.skipUnless(HAVE_QT, 'PySide6 не установлен')
class SessionEndTests(unittest.TestCase):
    def setUp(self) -> None:
        from cartalyze.gui.main_window import MainWindow
        self.app = QApplication.instance() or QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.w = MainWindow(settings=QSettings(str(Path(self.tmp.name) / 's.ini'), QSettings.Format.IniFormat))
        self.w.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.w.close()
        self.w.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_open_question_is_closed_and_window_closes(self) -> None:
        """Модальный вопрос (как «Восстановление после сбоя» при запуске) закрывается отменой, окно закрывается."""
        answers = []
        QTimer.singleShot(50, self.w.on_session_end)
        box = QMessageBox(self.w)
        box.setWindowTitle('Восстановление после сбоя')
        later = box.addButton('Позже', QMessageBox.ButtonRole.RejectRole)
        box.addButton('Восстановить', QMessageBox.ButtonRole.AcceptRole)
        box.exec()                                  # возвращается только после закрытия вопроса
        answers.append(box.clickedButton() in (None, later))
        for _ in range(20):
            self.app.processEvents()
        self.assertTrue(self.w.session_ending)
        self.assertEqual(answers, [True])
        self.assertFalse(self.w.isVisible())

    def test_dirty_project_goes_to_autosave_without_question(self) -> None:
        self.w.project.dirty = True
        with mock.patch.object(self.w, '_autosave') as autosave, \
                mock.patch.object(QMessageBox, 'question', side_effect=AssertionError('вопрос задан')):
            self.w.on_session_end()
            autosave.assert_called_once()
            self.assertTrue(self.w.confirm_discard())

    @unittest.skipUnless(sys.platform == 'win32', 'сообщения Windows')
    def test_native_query_end_session_triggers_shutdown(self) -> None:
        import ctypes.wintypes
        msg = ctypes.wintypes.MSG()
        msg.message = 0x0011                        # WM_QUERYENDSESSION
        msg.lParam = 1                              # ENDSESSION_CLOSEAPP (Restart Manager)
        from PySide6.QtCore import QByteArray
        from shiboken6 import VoidPtr
        self.w.nativeEvent(QByteArray(b'windows_generic_MSG'), VoidPtr(ctypes.addressof(msg)))
        for _ in range(20):
            self.app.processEvents()
        self.assertTrue(self.w.session_ending)


if __name__ == '__main__':
    unittest.main()
