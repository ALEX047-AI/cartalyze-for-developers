"""Главный сценарий через реальные элементы интерфейса: демо → регистрация → вычисление → проверка → экспорт.

Все шаги выполняются нажатием тех же кнопок, что у пользователя (стартовый экран, вкладки пространств,
«Вычислить», кнопки проверки области, значок экспорта в шапке); модальный диалог экспорта открывается
настоящим обработчиком, в нём выбирается папка и запускается фоновая запись файлов.
Плюс программный аудит команд и кнопок (control_audit): нет «немых» элементов и исключений.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QAbstractButton, QApplication, QDialog
    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _wait(app, thread, timeout: float = 180.0) -> None:
    t0 = time.monotonic()
    while thread is not None and thread.isRunning() and time.monotonic() - t0 < timeout:
        app.processEvents()
        time.sleep(0.01)
    for _ in range(20):
        app.processEvents()


@unittest.skipUnless(HAVE_QT, 'PySide6 не установлен')
class MainScenarioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_demo_register_compute_review_export(self) -> None:
        from cartalyze.gui import main_window as mw
        from cartalyze.gui.main_window import MainWindow
        app = self.app
        settings = QSettings(str(self.dir / 's.ini'), QSettings.Format.IniFormat)
        settings.setValue('ui/mode', 'expert')  # тест интерфейса эксперта (Concept D); простой режим — test_guided_ui
        win = MainWindow(settings=settings)
        win.resize(1366, 768)
        win.show()
        app.processEvents()
        # 1. Демо — кнопкой стартового экрана (папка демо — во временном каталоге теста)
        paths = mock.Mock()
        paths.writableLocation.return_value = str(self.dir)
        paths.StandardLocation = mw.QStandardPaths.StandardLocation
        demo = [b for b in win.stack.currentWidget().findChildren(QAbstractButton)
                if b.text() == 'Открыть демо-проект' and b.isVisible()]
        self.assertTrue(demo, 'на стартовом экране нет кнопки демо-проекта')
        with mock.patch.object(mw, 'QStandardPaths', paths), mock.patch.object(win, 'confirm_discard', return_value=True):
            demo[0].click()
        app.processEvents()
        self.assertIs(win.stack.currentWidget(), win.workspace)
        self.assertTrue(Path(win.project.path).resolve().is_relative_to(Path(self.dir).resolve()))  # 8.3-имена TEMP на Windows
        # 2–3. Регистрация и вычисление — вкладка «Регистрация», кнопка «Вычислить» (F5)
        win.header.ws_buttons['reg'].click()
        self.assertEqual(win.ws, 'reg')
        self.assertTrue(win.header.compute.isEnabled())
        with mock.patch.object(mw.QMessageBox, 'warning') as warn:
            win.header.compute.click()
            app.processEvents()
            self.assertFalse(warn.called, warn.call_args)
        _wait(app, win.thread)
        res = win.project.last_result
        self.assertIsNotNone(res, 'анализ не дал результата')
        self.assertTrue(win.project.runs, 'запуск не записан в историю')
        # 4. Проверка изменений — вкладка «Изменения», выбрать область, «Подтверждено»
        win.header.ws_buttons['chg'].click()
        cp = win.changes_panel
        self.assertIsNotNone(cp)
        self.assertGreater(len(cp.regions), 0, 'нет областей изменений для проверки')
        cp.table.selectRow(0)
        app.processEvents()
        btn = cp.status_buttons['confirmed']
        self.assertTrue(btn.isEnabled())
        btn.click()
        self.assertIn('confirmed', set(cp.review().values()))
        # 5. Экспорт — значок шапки (Ctrl+E) открывает диалог; папка, запуск, файлы на диске
        out = self.dir / 'export'
        reports = []

        def fake_exec(dlg):
            dlg.folder.setText(str(out))
            dlg.start()
            _wait(app, dlg.thread)
            reports.append(dlg.last_report)
            return QDialog.DialogCode.Accepted
        with mock.patch.object(QDialog, 'exec', fake_exec):
            win.header.icon_buttons['export'].click()
        self.assertTrue(reports and reports[0], 'диалог экспорта не открылся или не записал файлы')
        rep = reports[0]
        self.assertEqual(rep['errors'], [])
        self.assertTrue(rep['files'])
        for f in rep['files']:
            self.assertTrue(Path(f).is_file(), f)
        win.blink_timer.stop()
        win.project.dirty = False
        win.close()


@unittest.skipUnless(HAVE_QT, 'PySide6 не установлен')
class ObjectsMethodTest(unittest.TestCase):
    """Студия «Объекты»: выбор метода из semantics.METHODS, фоновый запуск с отменой, источник = фактический метод."""

    def test_method_selector_and_editor_source(self) -> None:
        from cartalyze.demo_project import build_demo_project
        from cartalyze.gui.studios import ObjectsStudio
        from cartalyze.semantics import DEFAULT_METHOD, METHOD_CLASSIC, METHODS
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            proj = build_demo_project(Path(tmp) / 'demo')
            st = ObjectsStudio(proj)
            st.set_project(proj)
            keys = [st.method.itemData(i) for i in range(st.method.count())]
            self.assertEqual(keys, list(METHODS))
            self.assertEqual(st.method.currentData(), DEFAULT_METHOD)
            self.assertFalse(st.cancel_btn.isEnabled())
            self.assertTrue(st.cancel_btn.toolTip())
            self.assertNotIn('эвристика', st.run_btn.text().lower())
            st.method.setCurrentIndex(st.method.findData(METHOD_CLASSIC))
            self.assertIn('heuristic-color', st.method_note.text())
            st.run()
            self.assertTrue(st.cancel_btn.isEnabled())
            self.assertFalse(st.run_btn.isEnabled())
            _wait(app, st.thread, timeout=300)
            self.assertTrue(st.run_btn.isEnabled())
            self.assertIsNotNone(st.editor)
            self.assertEqual(st.editor.source, METHOD_CLASSIC)
            self.assertIn('Эвристика HSV', st.status.text())


@unittest.skipUnless(HAVE_QT, 'PySide6 не установлен')
class ControlAuditTest(unittest.TestCase):
    """Каждая команда меню/горячая клавиша и каждая кнопка пространств: действие или причина недоступности."""

    # состояние уже совпадает с целевым — действие корректно ничего не меняет (проверено вручную, см. CONCEPT_D_AUDIT.md)
    IDEMPOTENT = ('Тёмная тема', 'Рабочее пространство › Данные', 'Пространство 1', '«Выбор»', '«Одна»',
                  '«Таблицы»', '[data] Данные', 'Вписать карты в окно', 'Весь экстент', 'Перспектива',
                  'Очистить измерения на карте', 'Построить сцену', 'Сбросить вид')

    def test_no_silent_controls(self) -> None:
        from cartalyze.gui import control_audit
        QApplication.instance() or QApplication([])
        res = control_audit.run()
        bad = []
        for kind in ('actions', 'buttons'):
            for r in res[kind]:
                if r['status'] in ('error', 'no-handler'):
                    bad.append(f"{r['status']}: {r['control']} {r.get('errors')}")
                elif r['status'] == 'disabled' and not r.get('reason'):
                    bad.append(f"отключено без причины: {r['control']}")
                elif r['status'] == 'no-effect' and not any(k in r['control'] for k in self.IDEMPOTENT):
                    bad.append(f"нет эффекта: {r['control']}")
        self.assertEqual(bad, [], '\n'.join(bad))
        self.assertGreater(len(res['actions']), 80)
        self.assertGreater(len(res['buttons']), 80)


if __name__ == '__main__':
    unittest.main()
