"""Вёрстка при масштабах Windows 100/125/150/200 %: нет обрезанного текста, выхода за границы и наложений.

Каждый масштаб — отдельный процесс (масштаб Qt задаётся до создания QApplication), процессы идут параллельно.
Проверяются все состояния screens.PAGES и диалоги в тёмной теме на самом тесном логическом размере каждого
масштаба (полная матрица с обеими темами и снимками — ``python -m cartalyze.gui.ui_audit --matrix DIR``).

Дефекты вёрстки, принадлежащие другим пакетам работ (ui_audit.FOREIGN_OWNERS, сейчас — gui/ai_center.py, E6),
не скрываются: они печатаются и проверяются отдельным тестом, который можно включить
``CARTALYZE_UI_STRICT=1``.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    import PySide6  # noqa: F401
    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# самый тесный логический размер каждого масштаба (= физические 1366×768, 1920×1080, 2560×1440)
CASES = ((1.0, (1366, 768)), (1.25, (1093, 614)), (1.5, (1280, 720)), (2.0, (1280, 720)))


def _fmt(issues: list[dict]) -> str:
    return '\n'.join(f"  [{i['tag']}] {i['state']}: {i['kind']} {i['widget']} «{i['text']}» {i['detail']}"
                     for i in issues[:60])


@unittest.skipUnless(HAVE_QT, 'PySide6 не установлен')
class UiScalingMatrixTest(unittest.TestCase):
    data: list[dict] = []
    error: Exception | None = None

    @classmethod
    def setUpClass(cls) -> None:
        from cartalyze.gui import ui_audit
        backend = os.environ.get('CARTALYZE_UI_AUDIT_BACKEND') or None
        tmp = Path(tempfile.mkdtemp(prefix='cz-uiscale-'))

        def one(case):
            scale, size = case
            return ui_audit.run_scale_subprocess(scale, [size], ['dark'], tmp / f'audit_{scale:g}.json',
                                                 quick=True, dialogs=True, backend=backend, timeout=900)
        try:
            with ThreadPoolExecutor(max_workers=len(CASES)) as ex:
                cls.data = list(ex.map(one, CASES))
        except Exception as exc:  # noqa: BLE001
            cls.error = exc

    def _issues(self, foreign: bool) -> list[dict]:
        if self.error is not None:
            self.fail(f'аудит не выполнен: {self.error}')
        out = []
        for d in self.data:
            for r in d['results']:
                for i in r['issues']:
                    if bool(i.get('owner')) == foreign:
                        out.append({**i, 'tag': r['tag'], 'state': r['page']})
        return out

    def test_all_scales_ran(self) -> None:
        if self.error is not None:
            self.fail(f'аудит не выполнен: {self.error}')
        self.assertEqual(sorted(round(d['scale'], 2) for d in self.data), [1.0, 1.25, 1.5, 2.0])
        from cartalyze.gui import screens, ui_audit
        pages = {r['page'] for d in self.data for r in d['results']}
        expected = {p[0] for p in screens.PAGES} | set(ui_audit.DIALOGS)
        self.assertEqual(expected - pages, set(), 'не все состояния проверены')

    def test_no_clipping_overlap_or_obscured_text(self) -> None:
        own = self._issues(foreign=False)
        self.assertEqual(own, [], 'дефекты вёрстки:\n' + _fmt(own))

    def test_foreign_modules_reported(self) -> None:
        other = self._issues(foreign=True)
        if other:
            print(f'\n[ui_scaling] дефекты вёрстки других пакетов работ ({len(other)}):\n' + _fmt(other))
        if os.environ.get('CARTALYZE_UI_STRICT') == '1':
            self.assertEqual(other, [], _fmt(other))


@unittest.skipUnless(HAVE_QT, 'PySide6 не установлен')
class ResponsiveWidgetsTest(unittest.TestCase):
    """Модульные проверки примитивов адаптивной вёрстки (без подпроцессов)."""

    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_responsive_row_wraps_instead_of_clipping(self) -> None:
        from PySide6.QtWidgets import QPushButton, QWidget

        from cartalyze.gui.layouts import ResponsiveRow
        host = QWidget()
        row = ResponsiveRow(host)
        buttons = [QPushButton(t) for t in ('Сохранить преобразование', 'Применить сохранённое', 'Удалить')]
        for b in buttons:
            row.addWidget(b)
        widest = max(b.sizeHint().width() for b in buttons)
        self.assertLessEqual(row.minimumSize().width(), widest + 2 * row.contentsMargins().left() + 1)
        host.resize(widest + 10, row.heightForWidth(widest + 10))
        host.show()
        self.app.processEvents()
        for b in buttons:
            self.assertGreaterEqual(b.width(), b.sizeHint().width(), b.text())
        tops = {b.y() for b in buttons}
        self.assertGreater(len(tops), 1, 'узкая строка должна переноситься')
        self.assertGreater(row.heightForWidth(widest + 10), row.heightForWidth(2000))
        host.close()

    def test_elided_label_keeps_full_text_in_tooltip(self) -> None:
        from cartalyze.gui.layouts import ElidedLabel
        text = 'Очень длинное название проекта, которое не помещается в заголовок окна'
        lab = ElidedLabel(text, min_chars=4)
        lab.resize(80, 20)
        lab.show()
        self.app.processEvents()
        self.assertEqual(lab.text(), text)
        self.assertNotEqual(lab.shownText(), text)
        self.assertTrue(lab.property('elided'))
        self.assertIn(text, lab.toolTip())
        lab.resize(lab.sizeHint().width() + 20, 20)
        self.app.processEvents()
        self.assertEqual(lab.shownText(), text)
        self.assertFalse(lab.property('elided'))
        lab.close()

    def test_set_available_gives_reason(self) -> None:
        from PySide6.QtWidgets import QPushButton

        from cartalyze.gui.layouts import set_available
        b = QPushButton('Удалить')
        b.setToolTip('Удалить выбранное')
        set_available(b, False, 'Выберите строку')
        self.assertFalse(b.isEnabled())
        self.assertIn('Выберите строку', b.toolTip())
        set_available(b, True, 'Выберите строку')
        self.assertTrue(b.isEnabled())
        self.assertEqual(b.toolTip(), 'Удалить выбранное')


if __name__ == '__main__':
    unittest.main()
