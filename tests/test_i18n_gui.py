"""Английский режим: отчёт и окно программы без русского текста; смена языка без перезапуска."""
from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path

import numpy as np

from cartalyze import i18n
from cartalyze.analysis import AnalysisParams, run_analysis
from cartalyze.geo import GeoRef
from cartalyze.report import fmt_area, fmt_pct, save_report

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import (
        QAbstractButton,
        QApplication,
        QComboBox,
        QGroupBox,
        QLabel,
        QLineEdit,
        QTabWidget,
        QWidget,
    )

    from cartalyze.gui.main_window import MainWindow, active_window
    HAVE_QT = True
except ImportError:                                          # pragma: no cover
    HAVE_QT = False

CYR = re.compile('[А-Яа-яЁё]')
ALLOWED = {'Русский'}          # название языка в списке выбора пишется на самом языке


def _result():
    rng = np.random.default_rng(5)
    ref = (rng.random((80, 90, 3)) * 50 + 100).astype(np.uint8)
    mov = ref.copy()
    mov[10:30, 20:45] = 250
    geo = GeoRef((2.0, 0.0, 500000.0, 0.0, -2.0, 6000000.0), 'EPSG:32637')
    return ref, run_analysis(ref, mov, AnalysisParams(registration='georef'), reference_geo=geo, moving_geo=geo)


class EnglishReportTests(unittest.TestCase):
    def setUp(self) -> None:
        i18n.set_language('en')

    def tearDown(self) -> None:
        i18n.set_language('ru')

    def test_number_formats(self) -> None:
        self.assertEqual(fmt_area(950), '950 m²')
        self.assertEqual(fmt_area(25_000), '2.50 ha')
        self.assertEqual(fmt_area(3_400_000), '3.40 km²')
        self.assertEqual(fmt_pct(0.123), '12.3 %')

    def test_report_has_no_russian(self) -> None:
        ref, res = _result()
        with tempfile.TemporaryDirectory() as d:
            p = save_report(Path(d) / 'r.html', res, ref, names=('Sheet 1', 'Sheet 2'), years=('1975', '2000'))
            text = p.read_text(encoding='utf-8')
        self.assertIn('<html lang="en">', text)
        self.assertIn('Map A · 1975 — Sheet 1', text)
        self.assertIn('by coordinates', text)
        found = sorted(set(re.findall(r'[^<>]{0,30}[А-Яа-яЁё]+[^<>]{0,30}', text)))
        self.assertFalse(found, f'русский текст в английском отчёте: {found[:10]}')


def _visible_texts(root: QWidget) -> list[tuple[str, str]]:
    """Русские подписи окна; имена слоёв проекта — данные пользователя, они не проверяются."""
    names = {la.name for la in getattr(getattr(root, 'project', None), 'layers', [])}
    out: list[tuple[str, str]] = []
    widgets = [root] + root.findChildren(QWidget)
    for w in widgets:
        texts = [w.windowTitle(), w.toolTip()]
        if isinstance(w, (QLabel, QAbstractButton)):
            texts.append(w.text())
        if isinstance(w, QGroupBox):
            texts.append(w.title())
        if isinstance(w, QLineEdit):
            texts.append(w.placeholderText())
        if isinstance(w, QComboBox):
            texts += [w.itemText(i) for i in range(w.count())]
        if isinstance(w, QTabWidget):
            texts += [w.tabText(i) for i in range(w.count())]
        for a in QWidget.actions(w):
            texts += [a.text(), a.toolTip()]
        out += [(type(w).__name__ + ':' + w.objectName(), t) for t in texts if t and CYR.search(t)
                and t not in ALLOWED and not any(n and n in t for n in names)]
    return out


@unittest.skipUnless(HAVE_QT, 'PySide6/Qt недоступен')
class LanguageSwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = QSettings(str(Path(self.tmp.name) / 's.ini'), QSettings.Format.IniFormat)

    def tearDown(self) -> None:
        w = active_window()
        if w is not None:
            w.project.dirty = False
            w._handed_over = True
            w.close()
        i18n.set_language('ru')
        self.tmp.cleanup()

    def _switch(self, mode: str) -> tuple[MainWindow, MainWindow]:
        self.settings.setValue('ui/mode', mode)
        win = MainWindow(settings=self.settings)
        win.project.dirty = True                      # несохранённые изменения должны пережить смену языка
        project = win.project
        new = win.switch_language('en')
        self.app.processEvents()
        self.assertIsNotNone(new)
        self.assertIs(new.project, project)
        self.assertTrue(new.project.dirty)
        self.assertIs(active_window(), new)
        self.assertFalse(win.isVisible())
        new.project.dirty = False
        new.make_demo()                               # демо-проект открывается уже в английском окне
        self.app.processEvents()
        return win, new

    def test_expert_window_has_no_russian_after_switch(self) -> None:
        _old, new = self._switch('expert')
        bad = _visible_texts(new)
        self.assertFalse(bad, f'{len(bad)} русских подписей в английском окне: {bad[:15]}')

    def test_simple_mode_has_no_russian_and_switches_back(self) -> None:
        _old, new = self._switch('simple')
        bad = _visible_texts(new)
        self.assertFalse(bad, f'{len(bad)} русских подписей в английском простом режиме: {bad[:15]}')
        back = new.switch_language('ru')
        self.app.processEvents()
        self.assertEqual(i18n.language(), 'ru')
        self.assertTrue(any(CYR.search(t) for _, t in [('', back.windowTitle())] + [('', a.text()) for a in
                                                                                    back.findChildren(QLabel)]))


if __name__ == '__main__':
    unittest.main()
