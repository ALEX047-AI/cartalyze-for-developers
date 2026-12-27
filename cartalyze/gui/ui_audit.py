"""Проверка вёрстки при масштабах Windows 100/125/150/200 %: обрезка текста, выход за границы, наложения.

Запуск одного масштаба (масштаб задаётся ДО создания QApplication, поэтому — отдельный процесс)::

    python -m cartalyze.gui.ui_audit --scale 1.25 --size 1536x864 --theme dark --json out.json [--shots DIR]

Полная матрица снимков с отчётом UI_SCALING_REPORT.md::

    python -m cartalyze.gui.ui_audit --matrix C:/…/Tests/ui_scaling

Как воспроизводится масштаб Windows (см. ``scale_env``):

* ``native`` (по умолчанию на Windows): платформа ``windows`` с ``QT_ENABLE_HIGHDPI_SCALING=0`` (масштаб монитора
  не подмешивается), ``QT_FONT_DPI=96`` (логический DPI как у Qt 6 при любом масштабе) и ``QT_SCALE_FACTOR=f``;
  окна не показываются на экране (``WA_DontShowOnScreen``). Получается то же, что у exe на мониторе с масштабом f:
  devicePixelRatio = f, шрифты растеризуются DirectWrite в физических пикселях — ширины строк совпадают с реальным
  запуском на 125 % (проверено: «Сохранить преобразование» 154 px логических и там, и там; offscreen даёт 152).
* ``offscreen``: ``QT_QPA_PLATFORM=offscreen`` + ``QT_SCALE_FACTOR=f`` — переносимо (CI без дисплея), но шрифты
  растеризует FreeType, строки на ~1–2 % уже, чем на Windows; поэтому детектор использует запас ``SLACK_PX``.

Ограничения: не воспроизводятся системный шрифт, отличный от Golos Text/Segoe UI (если на машине их нет), смешанный
DPI нескольких мониторов и перемещение окна между ними; нативные диалоги ОС (выбор файла) не проверяются;
текст, который виджет рисует сам в paintEvent (шкала эпох, подписи на карте, 3D-сцена), детектору не виден —
такие места проверяются по снимкам матрицы (так найдено и исправлено слияние подписей лет на шкале эпох).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCALES = (1.0, 1.25, 1.5, 2.0)
# логические размеры окна, помещающиеся на физические экраны (физический размер / масштаб)
MATRIX_SIZES = {
    1.0: ((1366, 768), (1920, 1080)),
    1.25: ((1093, 614), (1536, 864), (1920, 1080)),     # 1366×768 и 1920×1080 при 125 %; 1920×1080 — снимок rc.2
    1.5: ((1280, 720), (1706, 960)),                     # 1920×1080 и 2560×1440 при 150 %
    2.0: ((1280, 720), (1920, 1080)),                    # 2560×1440 и 3840×2160 при 200 %
}
PHYSICAL = {(1.0, 1366, 768): '1366×768', (1.0, 1920, 1080): '1920×1080', (1.25, 1093, 614): '1366×768',
            (1.25, 1536, 864): '1920×1080', (1.25, 1920, 1080): '2400×1350 (окно rc.2)',
            (1.5, 1280, 720): '1920×1080', (1.5, 1706, 960): '2560×1440', (2.0, 1280, 720): '2560×1440',
            (2.0, 1920, 1080): '3840×2160'}
SLACK_PX = 2          # допуск округления (логические пиксели)
DIALOGS = ('dlg_new_project', 'dlg_import', 'dlg_history', 'dlg_export', 'dlg_settings', 'dlg_about')


def scale_env(scale: float, backend: str | None = None) -> dict:
    """Переменные окружения дочернего процесса для масштаба ``scale``."""
    env = dict(os.environ)
    backend = backend or ('native' if sys.platform == 'win32' else 'offscreen')
    for k in ('QT_SCREEN_SCALE_FACTORS', 'QT_SCALE_FACTOR', 'QT_ENABLE_HIGHDPI_SCALING', 'QT_FONT_DPI'):
        env.pop(k, None)
    env['QT_SCALE_FACTOR'] = f'{scale:g}'
    env['PYTHONIOENCODING'] = 'utf-8'
    if backend == 'native':
        env.pop('QT_QPA_PLATFORM', None)
        env['QT_ENABLE_HIGHDPI_SCALING'] = '0'
        env['QT_FONT_DPI'] = '96'
    else:
        env['QT_QPA_PLATFORM'] = 'offscreen'
        if sys.platform == 'win32':
            env.setdefault('QT_QPA_FONTDIR', 'C:/Windows/Fonts')
    env['CARTALYZE_UI_AUDIT_BACKEND'] = backend
    return env


# =============================================================================== детектор

def _name(w) -> str:
    parts = []
    cur = w
    while cur is not None and len(parts) < 4:
        n = cur.objectName() or type(cur).__name__
        parts.append(n)
        cur = cur.parentWidget()
    return '/'.join(reversed(parts))


# модули, вёрстка которых принадлежит другим пакетам работ (их дефекты передаются владельцу, а не скрываются)
FOREIGN_OWNERS = {'AICenter': 'E6 (gui/ai_center.py)'}


def _owner(w) -> str:
    cur = w
    while cur is not None:
        owner = FOREIGN_OWNERS.get(type(cur).__name__)
        if owner:
            return owner
        cur = cur.parentWidget()
    return ''


def _no_hscroll(w) -> bool:
    """Виджет в прокручиваемой области, у которой не видна горизонтальная полоса прокрутки."""
    from PySide6.QtWidgets import QAbstractScrollArea
    cur = w.parentWidget()
    while cur is not None:
        p = cur.parentWidget()
        if isinstance(p, QAbstractScrollArea) and p.viewport() is cur:
            return not p.horizontalScrollBar().isVisible()
        cur = p
    return False


def _in_scroll_area(w) -> bool:
    from PySide6.QtWidgets import QAbstractScrollArea
    cur = w.parentWidget()
    while cur is not None:
        p = cur.parentWidget()
        if isinstance(p, QAbstractScrollArea) and p.viewport() is cur:
            return True
        cur = p
    return False


def _layout_widgets(layout) -> list:
    out = []
    if layout is None:
        return out
    for i in range(layout.count()):
        it = layout.itemAt(i)
        if it.widget() is not None:
            out.append(it.widget())
        elif it.layout() is not None:
            out.extend(_layout_widgets(it.layout()))
    return out


def _text_of(w) -> str:
    from PySide6.QtWidgets import QAbstractButton, QLabel, QToolButton
    if isinstance(w, QLabel):
        if w.pixmap() is not None and not w.pixmap().isNull():
            return ''
        return w.text()
    if isinstance(w, QToolButton):
        if w.toolButtonStyle() == w.toolButtonStyle().ToolButtonIconOnly and not w.icon().isNull():
            return ''
        return w.text()
    if isinstance(w, QAbstractButton):
        return w.text()
    return ''


def _plain(text: str) -> str:
    import re
    return re.sub(r'<[^>]+>', '', text).replace('&nbsp;', ' ').replace('&&', '&')


def audit_widget_tree(root, state: str = '') -> list[dict]:
    """Обойти видимые виджеты окна ``root`` и вернуть список проблем вёрстки.

    Проверки: кнопка/флажок/переключатель/надпись уже своего sizeHint (текст обрезан); перенос строк не помещается
    по высоте или одно слово длиннее ширины; поле списка обрезает текущий текст; заголовок столбца таблицы обрезан;
    текстовый виджет частично закрыт родителем или соседом (вне областей прокрутки); соседние виджеты одного
    компоновщика перекрываются. Намеренно сокращённый текст (с «…») допустим только с подсказкой (toolTip).
    """
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import (
        QAbstractButton,
        QCheckBox,
        QComboBox,
        QHeaderView,
        QLabel,
        QPushButton,
        QRadioButton,
        QStyle,
        QStyleOptionComboBox,
        QTabBar,
        QTableWidget,
        QToolButton,
        QTreeWidget,
        QWidget,
    )
    issues: list[dict] = []

    def add(w, kind: str, detail: str, text: str = '') -> None:
        issues.append({'state': state, 'widget': _name(w), 'class': type(w).__name__, 'kind': kind,
                       'text': text[:80], 'detail': detail, 'tooltip': bool(w.toolTip()), 'owner': _owner(w)})

    widgets = [w for w in root.findChildren(QWidget) if w.isVisible() and w.window() is root]
    for w in widgets:
        if w.visibleRegion().isEmpty():
            continue
        width, height = w.width(), w.height()
        text = _text_of(w)
        if isinstance(w, (QPushButton, QCheckBox, QRadioButton, QToolButton)) and text:
            need = w.sizeHint().width()
            if width < need - SLACK_PX:
                add(w, 'clipped', f'ширина {width} < нужной {need}', text)
            elif height < w.fontMetrics().height() - SLACK_PX:
                add(w, 'clipped-v', f'высота {height} < строки {w.fontMetrics().height()}', text)
        elif isinstance(w, QLabel) and text.strip() and hasattr(w, 'shownText'):
            # ElidedLabel: сокращается сама; допустимо только с полным текстом в подсказке
            if w.property('elided') and text not in w.toolTip():
                add(w, 'elided-no-tip', 'сокращённый текст без подсказки', text)
        elif isinstance(w, QLabel) and text.strip():
            plain = _plain(text)
            if w.wordWrap():
                hfw = w.heightForWidth(width)
                if hfw > 0 and height < hfw - SLACK_PX:
                    add(w, 'clipped-v', f'перенос: высота {height} < нужной {hfw} при ширине {width}', plain)
                words = [x for x in plain.replace('\n', ' ').split(' ') if x]
                longest = max((w.fontMetrics().horizontalAdvance(x) for x in words), default=0)
                cm = w.contentsMargins()
                avail = width - cm.left() - cm.right() - 2 * w.margin() - 2 * max(0, w.indent())
                if longest > avail + SLACK_PX:
                    add(w, 'clipped', f'слово шире надписи: {longest} > {avail}', plain)
            else:
                need = w.sizeHint().width()
                if width < need - SLACK_PX:
                    add(w, 'clipped', f'ширина {width} < нужной {need}', plain)
                elif height < w.fontMetrics().height() - SLACK_PX - 2:
                    add(w, 'clipped-v', f'высота {height} < строки {w.fontMetrics().height()}', plain)
        elif isinstance(w, QComboBox) and not w.isEditable() and w.currentText():
            opt = QStyleOptionComboBox()
            opt.initFrom(w)
            opt.currentText = w.currentText()
            opt.frame = True
            field = w.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, opt,
                                             QStyle.SubControl.SC_ComboBoxEditField, w)
            iw = w.iconSize().width() + 4 if not w.itemIcon(w.currentIndex()).isNull() else 0
            need = w.fontMetrics().horizontalAdvance(w.currentText()) + iw
            if field.width() + SLACK_PX < need and w.currentText() not in w.toolTip():
                add(w, 'combo-elided', f'поле {field.width()} < текста {need}', w.currentText())
        elif isinstance(w, QHeaderView) and w.orientation().name == 'Horizontal':
            model = w.model()
            if model is None:
                continue
            fm = w.fontMetrics()
            for i in range(w.count()):
                if w.isSectionHidden(i) or w.sectionSize(i) <= 0:
                    continue
                t = str(model.headerData(i, w.orientation()) or '')
                if not t:
                    continue
                need = fm.horizontalAdvance(t) + 8
                pos = w.sectionViewportPosition(i)
                if pos > w.viewport().width() or pos + w.sectionSize(i) < 0:
                    continue
                if w.sectionSize(i) + SLACK_PX < need:
                    tip = model.headerData(i, w.orientation(), 3) or w.property('fulltips')
                    if not tip:
                        add(w, 'header-clipped', f'столбец {i} «{t}»: {w.sectionSize(i)} < {need}', t)
        elif isinstance(w, (QTableWidget, QTreeWidget)):
            # столбцы шире видимой области без горизонтальной полосы: текст срезается без «…» и без прокрутки
            head = w.horizontalHeader() if isinstance(w, QTableWidget) else w.header()
            if not w.horizontalScrollBar().isVisible() and head.length() > w.viewport().width() + SLACK_PX:
                add(w, 'view-cut', f'столбцы {head.length()} > видимой ширины {w.viewport().width()}, '
                                   'прокрутки нет', '')
            if not w.property('fulltips'):
                issues.extend(_view_cells(w, state))
        elif isinstance(w, QTabBar):
            for i in range(w.count()):
                t = w.tabText(i)
                r = w.tabRect(i)
                if t and r.width() and r.width() + SLACK_PX < w.fontMetrics().horizontalAdvance(t) + 8 \
                        and not w.tabToolTip(i):
                    add(w, 'clipped', f'вкладка {i}: {r.width()}', t)
        # частично закрыт родителем/соседом (вне областей прокрутки)
        if text and isinstance(w, (QAbstractButton, QLabel)) and not _in_scroll_area(w):
            vis = w.visibleRegion().boundingRect()
            if vis.width() < width - SLACK_PX or vis.height() < min(height, w.fontMetrics().height()) - SLACK_PX:
                add(w, 'obscured', f'видно {vis.width()}×{vis.height()} из {width}×{height}', _plain(text))
        elif text and isinstance(w, (QAbstractButton, QLabel, QComboBox)) and _no_hscroll(w):
            # в прокручиваемой области без горизонтальной полосы срезанное по ширине уже не увидеть прокруткой
            vis = w.visibleRegion().boundingRect()
            if not vis.isEmpty() and vis.width() < width - SLACK_PX:
                add(w, 'cut-h', f'по ширине видно {vis.width()} из {width} (горизонтальной прокрутки нет)',
                    _plain(text))
    # наложение соседей одного компоновщика
    seen = set()
    for parent in [root] + widgets:
        lay = parent.layout()
        if lay is None or id(parent) in seen:
            continue
        seen.add(id(parent))
        kids = [k for k in _layout_widgets(lay) if k.isVisible() and k.parentWidget() is parent]
        for i, a in enumerate(kids):
            ga = a.geometry()
            for b in kids[i + 1:]:
                inter = ga.intersected(b.geometry())
                if isinstance(inter, QRect) and inter.width() > SLACK_PX and inter.height() > SLACK_PX:
                    issues.append({'state': state, 'widget': f'{_name(a)} ∩ {_name(b)}', 'class': 'overlap',
                                   'kind': 'overlap', 'text': (_text_of(a) or _text_of(b))[:80],
                                   'detail': f'наложение {inter.width()}×{inter.height()}', 'tooltip': False,
                                   'owner': _owner(parent)})
    return issues


def _view_cells(view, state: str) -> list[dict]:
    """Видимые ячейки таблицы/дерева, текст которых не помещается в столбец и не имеет подсказки."""
    from PySide6.QtWidgets import QTableWidget
    out: list[dict] = []
    fm = view.fontMetrics()
    vp = view.viewport().rect()
    if isinstance(view, QTableWidget):
        cells = ((view.item(r, c), r, c) for r in range(view.rowCount()) for c in range(view.columnCount())
                 if not view.isRowHidden(r) and not view.isColumnHidden(c))
        for item, r, c in cells:
            if item is None or not item.text():
                continue
            rect = view.visualItemRect(item)
            if not rect.intersects(vp) or view.indexWidget(view.model().index(r, c)) is not None:
                continue
            icon = 20 if not item.icon().isNull() else 0
            need = fm.horizontalAdvance(item.text().splitlines()[0]) + 8 + icon
            if rect.width() + SLACK_PX < need and not item.toolTip():
                out.append({'state': state, 'widget': _name(view), 'class': 'QTableWidget', 'kind': 'cell-elided',
                            'text': item.text()[:80], 'detail': f'ячейка {r},{c}: {rect.width()} < {need}',
                            'tooltip': False})
    else:
        it = view.topLevelItem(0)
        while it is not None:
            rect = view.visualItemRect(it)
            if rect.intersects(vp):
                for c in range(view.columnCount()):
                    t = it.text(c)
                    if not t or it.toolTip(c) or view.isColumnHidden(c):
                        continue
                    cr = view.visualRect(view.indexFromItem(it, c))
                    parent = it.parent()
                    row = parent.indexOfChild(it) if parent is not None else view.indexOfTopLevelItem(it)
                    pidx = view.indexFromItem(parent) if parent is not None else view.rootIndex()
                    if c == 0 and view.isFirstColumnSpanned(row, pidx):
                        cr.setRight(vp.right())
                    if cr.width() <= 0:
                        continue
                    icon = view.iconSize().width() + 6 if not it.icon(c).isNull() else 0
                    need = fm.horizontalAdvance(t) + 8 + icon
                    right = cr.right()
                    if right - cr.left() + SLACK_PX < need:
                        out.append({'state': state, 'widget': _name(view), 'class': 'QTreeWidget',
                                    'kind': 'cell-elided', 'text': t[:80],
                                    'detail': f'строка «{t[:20]}»: {right - cr.left()} < {need}', 'tooltip': False})
            it = view.itemBelow(it)
    return out


# =============================================================================== состояния

def _pump(app, seconds: float) -> None:
    from PySide6.QtCore import QCoreApplication, QEvent
    t0 = time.time()
    while time.time() - t0 < seconds:
        app.processEvents()
        # без exec() отложенное удаление (deleteLater) не выполняется — делаем это как цикл событий приложения
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        time.sleep(0.005)


def _audit_dialogs(win, app, state_prefix: str, shots: Path | None, tag: str) -> list[dict]:
    """Открыть диалоги реальными командами окна; exec заменяется немодальным показом и проверкой."""
    from unittest import mock

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog
    issues: list[dict] = []
    current = {'name': ''}

    def fake_exec(dlg):
        dlg.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        dlg.show()
        _pump(app, 0.15)
        # Qt ограничивает начальный размер окна 2/3 экрана; «экран» здесь — реальный монитор машины теста / масштаб,
        # а не моделируемый. Поэтому размер диалога — по его sizeHint (с учётом переноса строк), в пределах окна.
        lay = dlg.layout()
        w = min(max(dlg.width(), dlg.sizeHint().width()), win.width())
        h = lay.totalHeightForWidth(w) if lay is not None and lay.hasHeightForWidth() else dlg.sizeHint().height()
        dlg.resize(w, min(max(h, dlg.minimumHeight()), max(win.height(), dlg.minimumHeight())))
        _pump(app, 0.1)
        if dlg.width() > win.width() or dlg.height() > win.height():
            issues.append({'state': current['name'], 'widget': type(dlg).__name__, 'class': type(dlg).__name__,
                           'kind': 'too-big', 'text': dlg.windowTitle(),
                           'detail': f'диалог {dlg.width()}×{dlg.height()} больше окна {win.width()}×{win.height()}',
                           'tooltip': False})
        issues.extend(audit_widget_tree(dlg, current['name']))
        if shots is not None:
            dlg.grab().save(str(shots / f'{tag}_{current["name"]}.png'))
        dlg.reject()
        dlg.close()
        return 0

    openers = {'dlg_new_project': win.new_project_dialog, 'dlg_import': win.import_data_dialog,
               'dlg_history': win.open_history, 'dlg_export': win.open_export, 'dlg_settings': win.open_settings,
               'dlg_about': lambda: win._act_about() if hasattr(win, '_act_about') else _about(win)}
    with mock.patch.object(QDialog, 'exec', fake_exec), \
            mock.patch.object(win, 'confirm_discard', lambda *a, **k: True):
        for name in DIALOGS:
            current['name'] = f'{state_prefix}{name}'
            openers[name]()
    return issues


def _about(win) -> None:
    from .dialogs import AboutDialog
    AboutDialog(win).exec()


def run_audit(sizes, themes, shots_dir: str | None = None, quick: bool = True, dialogs: bool = True,
              pages: list[str] | None = None) -> dict:
    """Текущий процесс (масштаб уже задан окружением): все состояния screens.PAGES × размеры × темы."""
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QApplication

    from . import screens
    from .main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    work = Path(tempfile.mkdtemp(prefix='cz-uiaudit-'))
    settings = QSettings(str(work / 'settings.ini'), QSettings.Format.IniFormat)
    settings.setValue('ui/mode', 'expert')          # «start» — экран эксперта; простой режим — страницы simple_*
    win = MainWindow(settings=settings)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    shots = Path(shots_dir) if shots_dir else None
    if shots is not None:
        shots.mkdir(parents=True, exist_ok=True)
    scale = app.devicePixelRatio()
    results: list[dict] = []
    want = set(pages) if pages else None

    def check(tag: str, page: str) -> None:
        iss = audit_widget_tree(win, page)
        if shots is not None:
            win.grab().save(str(shots / f'{tag}_{page}.png'))
        results.append({'page': page, 'tag': tag, 'issues': iss})

    for theme in themes:
        win.apply_theme(theme)
        for w, h in sizes:
            win.resize(w, h)
            win.show()
            _pump(app, 0.2)
            if want is None or 'start' in want:
                check(f'{scale:g}x_{w}x{h}_{theme}', 'start')
    screens.prepare_demo(win, app, work, research=not quick, ai=not quick)
    win._enter_workspace()
    for theme in themes:
        win.apply_theme(theme)
        for w, h in sizes:
            win.resize(w, h)
            _pump(app, 0.2)
            tag = f'{scale:g}x_{w}x{h}_{theme}'
            for page, ws, target in screens.PAGES[1:]:
                if want is not None and page not in want:
                    continue
                screens._show(win, ws, target)
                _pump(app, 0.35)               # отложенные таймеры (вписать карту, масштаб) и LayoutRequest
                check(tag, page)
            if dialogs and (want is None or want & set(DIALOGS)):
                screens._show(win, 'chg', 'changes')
                iss = _audit_dialogs(win, app, '', shots, tag)
                by: dict[str, list] = {}
                for i in iss:
                    by.setdefault(i['state'], []).append(i)
                for name in DIALOGS:
                    results.append({'page': name, 'tag': tag, 'issues': by.get(name, [])})
    win.blink_timer.stop()
    win.project.dirty = False
    win.close()
    return {'scale': scale, 'platform': app.platformName(),
            'backend': os.environ.get('CARTALYZE_UI_AUDIT_BACKEND', app.platformName()),
            'sizes': [list(s) for s in sizes], 'themes': list(themes), 'results': results}


# =============================================================================== матрица и отчёт

def run_scale_subprocess(scale: float, sizes, themes, json_path: Path, shots_dir: Path | None = None,
                         quick: bool = True, dialogs: bool = True, backend: str | None = None,
                         pages: list[str] | None = None, timeout: float = 1800, lang: str = 'ru') -> dict:
    cmd = [sys.executable, '-m', 'cartalyze.gui.ui_audit', '--scale', f'{scale:g}', '--json', str(json_path),
           '--size', ','.join(f'{w}x{h}' for w, h in sizes), '--theme', ','.join(themes), '--lang', lang]
    if shots_dir is not None:
        cmd += ['--shots', str(shots_dir)]
    if not quick:
        cmd.append('--full')
    if not dialogs:
        cmd.append('--no-dialogs')
    if pages:
        cmd += ['--pages', ','.join(pages)]
    root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(cmd, env=scale_env(scale, backend), cwd=str(root), capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=timeout)
    if proc.returncode != 0 or not json_path.exists():
        raise RuntimeError(f'ui_audit scale={scale}: код {proc.returncode}\n{proc.stdout[-3000:]}\n{proc.stderr[-3000:]}')
    return json.loads(json_path.read_text(encoding='utf-8'))


def write_report(data: list[dict], out: Path, method_note: str = '') -> Path:
    pages: list[str] = []
    cols: list[tuple[str, str]] = []
    cell: dict[tuple[str, str], list] = {}
    for d in data:
        for r in d['results']:
            if r['page'] not in pages:
                pages.append(r['page'])
            sc, size, theme = r['tag'].split('_')
            col = (f'{sc} {size}', theme)
            if col not in cols:
                cols.append(col)
            cell.setdefault((r['page'], f'{sc} {size}'), []).extend(r['issues'])
    colnames = list(dict.fromkeys(c[0] for c in cols))
    total = sum(1 for v in cell.values() for i in v if not i.get('owner'))
    foreign = sum(1 for v in cell.values() for i in v if i.get('owner'))
    lines = ['# UI_SCALING_REPORT — Cartalyze, масштабы Windows 100/125/150/200 %', '',
             f'Сформировано: {time.strftime("%Y-%m-%d %H:%M")} · `python -m cartalyze.gui.ui_audit --matrix`', '',
             '## Метод', '', method_note or (__doc__ or '').split('Как воспроизводится')[1].split('Ограничения')[0]
             .strip(), '', 'Ограничения: ' + (__doc__ or '').split('Ограничения:')[1].strip(), '',
             '## Размеры окна (логические пиксели → физический экран)', '']
    for d in data:
        for w, h in d['sizes']:
            phys = PHYSICAL.get((float(d['scale']), w, h), '—')
            lines.append(f'* масштаб {d["scale"]:g} ({int(d["scale"] * 100)} %): окно {w}×{h} → экран {phys}; '
                         f'платформа `{d["platform"]}`, способ `{d["backend"]}`; темы: {", ".join(d["themes"])}')
    lines += ['', f'## Матрица (OK — проблем нет; число — количество найденных проблем в обеих темах) · всего: {total}'
              + (f'; ещё {foreign} — в модулях других пакетов работ (отмечены «+N чуж.»)' if foreign else ''),
              '', '| Состояние | ' + ' | '.join(colnames) + ' |', '|---|' + '---|' * len(colnames)]
    for p in pages:
        row = []
        for c in colnames:
            v = cell.get((p, c))
            own = [i for i in v or [] if not i.get('owner')]
            other = len(v or []) - len(own)
            txt = '—' if v is None else ('OK' if not own else f'**{len(own)}**')
            row.append(txt + (f' +{other} чуж.' if other else ''))
        lines.append(f'| {p} | ' + ' | '.join(row) + ' |')
    lines += ['', '## Найденные проблемы', '']
    if not total:
        lines.append('В модулях пакета E5 проблем не найдено: ни один текст не обрезан без подсказки, виджеты не '
                     'выходят за границы и не перекрываются.' + (' Ниже — дефекты модулей других пакетов работ '
                                                                 '(переданы владельцам, не скрыты).' if foreign else ''))
    for (p, c), v in cell.items():
        for i in v:
            who = f' · владелец {i["owner"]}' if i.get('owner') else ''
            lines.append(f'* `{p}` · {c} · {i["kind"]} · {i["widget"]} · «{i["text"]}» — {i["detail"]}{who}')
    lines += ['', 'Снимки: `<масштаб>x_<ширина>x<высота>_<тема>_<состояние>.png` (физические пиксели = логические × '
              'масштаб).', '']
    path = out / 'UI_SCALING_REPORT.md'
    path.write_text('\n'.join(lines), encoding='utf-8')
    return path


def run_matrix(out: str | Path, themes=('dark', 'light'), quick: bool = False, backend: str | None = None,
               lang: str = 'ru') -> Path:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    from concurrent.futures import ThreadPoolExecutor

    def one(scale):
        d = run_scale_subprocess(scale, MATRIX_SIZES[scale], themes, out / f'audit_{scale:g}.json', shots_dir=out,
                                 quick=quick, backend=backend, timeout=3600, lang=lang)
        print(f'масштаб {scale:g}: проблем {sum(len(r["issues"]) for r in d["results"])}', flush=True)
        return d
    with ThreadPoolExecutor(max_workers=len(SCALES)) as ex:      # масштабы — независимые процессы
        data = list(ex.map(one, SCALES))
    return write_report(data, out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog='python -m cartalyze.gui.ui_audit')
    ap.add_argument('--matrix', help='каталог для полной матрицы снимков и UI_SCALING_REPORT.md')
    ap.add_argument('--scale', type=float, default=None)
    ap.add_argument('--size', default='1366x768')
    ap.add_argument('--theme', default='dark')
    ap.add_argument('--json')
    ap.add_argument('--shots')
    ap.add_argument('--pages')
    ap.add_argument('--full', action='store_true', help='с запуском эксперимента и AI Center (дольше)')
    ap.add_argument('--no-dialogs', action='store_true')
    ap.add_argument('--backend', choices=('native', 'offscreen'))
    ap.add_argument('--lang', default='ru', choices=('ru', 'en'), help='язык интерфейса для проверки')
    a = ap.parse_args(argv)
    from ..i18n import set_language
    set_language(a.lang)
    if a.matrix:
        print(run_matrix(a.matrix, quick=not a.full, backend=a.backend, lang=a.lang))
        return 0
    if a.scale is not None and 'PySide6.QtWidgets' not in sys.modules \
            and os.environ.get('QT_SCALE_FACTOR') != f'{a.scale:g}':
        env = scale_env(a.scale, a.backend)    # запуск вручную: окружение масштаба до создания QApplication
        os.environ.clear()
        os.environ.update(env)
    sizes = [tuple(int(x) for x in s.split('x')) for s in a.size.split(',')]
    res = run_audit(sizes, a.theme.split(','), a.shots, quick=not a.full, dialogs=not a.no_dialogs,
                    pages=a.pages.split(',') if a.pages else None)
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if a.json:
        Path(a.json).write_text(text, encoding='utf-8')
    n = sum(len(r['issues']) for r in res['results'])
    print(f'масштаб {res["scale"]:g}: состояний {len(res["results"])}, проблем {n}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
