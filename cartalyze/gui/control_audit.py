"""Аудит органов управления на демо-проекте: каждое действие меню/сочетание и каждая кнопка либо делает что-то
наблюдаемое, либо отключена с подсказкой-причиной (нет «фиктивных» элементов).

Запуск::

    python -m cartalyze.gui.control_audit --json out.json

Модальные окна не блокируют проверку: QDialog.exec, QMessageBox, QFileDialog, QInputDialog, QMenu.exec и
QDesktopServices.openUrl подменяются записью «что было бы показано» (выбор файла — «Отмена»). Наблюдаемый эффект —
изменение пространства/вида/страницы/панелей/темы/состояния проекта, новое сообщение журнала или строки состояния,
открытый диалог, окно сообщения, выбор файла, запуск потока. Исключения в обработчиках перехватываются.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path
from unittest import mock


def _pump(app, seconds: float = 0.15) -> None:
    from PySide6.QtCore import QCoreApplication, QEvent
    t0 = time.time()
    while time.time() - t0 < seconds:
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        time.sleep(0.005)


class Recorder:
    """Подмены модальных окон: записывают показанное и возвращают «Отмена/Нет»."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def patches(self):
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMenu, QMessageBox
        rec = self.events

        def dlg_exec(d, *a, **k):
            rec.append(f'диалог {type(d).__name__} «{d.windowTitle()}»')
            return 0

        def mbox(kind):
            def f(*a, **k):
                text = next((str(x) for x in a[1:3] if isinstance(x, str)), '')
                rec.append(f'сообщение {kind}: {text[:60]}')
                return QMessageBox.StandardButton.No if kind == 'question' else QMessageBox.StandardButton.Ok
            return f

        def files(kind, ret):
            def f(*a, **k):
                rec.append(f'выбор файла ({kind})')
                return ret
            return f

        def menu_exec(m, *a, **k):
            rec.append(f'меню ({len(m.actions())} пунктов)')
            return None

        def open_url(url):
            rec.append(f'открытие {url.toString()[:60]}')
            return True

        return [mock.patch.object(QDialog, 'exec', dlg_exec),
                mock.patch.object(QMessageBox, 'question', mbox('question')),
                mock.patch.object(QMessageBox, 'information', mbox('information')),
                mock.patch.object(QMessageBox, 'warning', mbox('warning')),
                mock.patch.object(QMessageBox, 'critical', mbox('critical')),
                mock.patch.object(QMessageBox, 'exec', lambda m, *a, **k: (rec.append(f'сообщение «{m.text()[:60]}»'),
                                                                          QMessageBox.StandardButton.Cancel)[1]),
                mock.patch.object(QFileDialog, 'getOpenFileName', files('открыть', ('', ''))),
                mock.patch.object(QFileDialog, 'getOpenFileNames', files('открыть', ([], ''))),
                mock.patch.object(QFileDialog, 'getSaveFileName', files('сохранить', ('', ''))),
                mock.patch.object(QFileDialog, 'getExistingDirectory', files('папка', '')),
                mock.patch.object(QInputDialog, 'getText', lambda *a, **k: (rec.append('ввод текста'), ('', False))[1]),
                mock.patch.object(QInputDialog, 'getItem', lambda *a, **k: (rec.append('выбор из списка'), ('', False))[1]),
                mock.patch.object(QMenu, 'exec', menu_exec),
                mock.patch.object(QMenu, 'popup', lambda m, *a, **k: rec.append(f'меню ({len(m.actions())} пунктов)')),
                mock.patch.object(QDesktopServices, 'openUrl', open_url)]


def snapshot(win) -> dict:
    """Наблюдаемое состояние окна."""
    from PySide6.QtWidgets import QApplication
    tw = win.tabs.currentIndex() if hasattr(win, 'tabs') else -1
    s = {'ws': win.ws, 'stack': win.stack.currentIndex(), 'tab': tw, 'view': getattr(win, 'view_mode', None),
         'right': (win.right_panel.isVisible(), win.right_panel.current_key()), 'left': win.left_panel.isVisible(),
         'log': win.log_drawer.isVisible(), 'bottom_tab': win.bottom.currentIndex(), 'theme': win.theme_name,
         'msgs': win.bottom.messages.count(), 'status': win.statusBar().currentMessage(),
         'dirty': win.project.dirty, 'layers': len(win.project.layers), 'ann': len(win.project.annotations),
         'tool': getattr(win, 'nav_tool', None), 'sync': win.act_sync.isChecked(),
         'threads': sum(1 for t in (win.thread, win.assist_thread, win.research_thread) if t is not None and
                        t.isRunning()),
         'zoom': tuple(round(v.transform().m11(), 4) for v in (win.view_ref, win.view_mov, win.view_res)),
         'measure': len(getattr(win, '_measure_done', [])) + len(getattr(win, '_measure_pts', [])),
         'focus': type(QApplication.focusWidget()).__name__ if QApplication.focusWidget() else '',
         'reg_mode': win.registration.mode.currentData(), 'undo': win.act_undo.isEnabled()}
    # видимая обратная связь интерфейса: тексты надписей, строки таблиц, выбор в списках, вкладки, 3D-камера
    from PySide6.QtWidgets import QComboBox, QLabel, QTableWidget, QTabWidget
    vis = [w for w in win.findChildren(QLabel) if w.isVisible()]
    s['labels'] = hash(tuple(w.text() for w in vis))
    s['tables'] = tuple(t.rowCount() for t in win.findChildren(QTableWidget) if t.isVisible())
    s['combos'] = tuple(c.currentIndex() for c in win.findChildren(QComboBox) if c.isVisible())
    s['tabs'] = tuple(t.currentIndex() for t in win.findChildren(QTabWidget) if t.isVisible())
    cam = getattr(getattr(win, 'preview3d', None), 'camera', None)
    s['camera'] = repr(cam)
    return s


def _diff(a: dict, b: dict) -> list[str]:
    return [f'{k}: {a[k]!r} → {b[k]!r}' for k in a if a[k] != b[k]]


def _all_actions(win) -> list:
    from PySide6.QtGui import QAction
    seen, out = set(), []

    def walk(menu, path):
        for act in menu.actions():
            if act.isSeparator():
                continue
            if act.menu() is not None:
                seen.add(id(act))
                walk(act.menu(), path + [act.text()])
                continue
            if id(act) not in seen:
                seen.add(id(act))
                out.append((' › '.join(path + [act.text().replace('&', '')]), act))

    walk(win.main_menu, ['Меню'])
    for act in win.findChildren(QAction):
        if id(act) not in seen and not act.isSeparator() and act.text() and act.menu() is None:
            seen.add(id(act))
            out.append((f'Действие «{act.text()}» {act.shortcut().toString()}'.strip(), act))
    return out


SKIP_ACTIONS = ('Выход',)          # закрывает окно — проверяется отдельно (closeEvent с вопросом о сохранении)


def _restore(win, app, proj) -> None:
    """Команды вроде «К списку проектов» закрывают проект: следующие проверяются снова на демо-проекте."""
    if proj is None:
        return
    if win.project is not proj or win.stack.currentWidget() is not win.workspace:
        win.project = proj
        win._rebuild_project_state()
        win._enter_workspace()
        _pump(app, 0.2)


def audit_actions(win, app, proj=None) -> list[dict]:
    rows = []
    rec = Recorder()
    errors: list[str] = []
    old_hook = sys.excepthook
    sys.excepthook = lambda t, v, tb: errors.append(''.join(traceback.format_exception(t, v, tb))[-600:])
    try:
        patches = rec.patches()
        for p in patches:
            p.start()
        try:
            for name, act in _all_actions(win):
                entry = {'control': name, 'shortcut': act.shortcut().toString(), 'enabled': act.isEnabled()}
                if not act.isEnabled():
                    tip = act.toolTip()
                    entry['status'] = 'disabled'
                    entry['reason'] = tip if tip and tip != act.text().replace('&', '') else ''
                    rows.append(entry)
                    continue
                if any(name.endswith(s) for s in SKIP_ACTIONS):
                    entry['status'] = 'skipped'
                    rows.append(entry)
                    continue
                _restore(win, app, proj)
                win.set_workspace('data', force=True)
                _pump(app, 0.05)
                before = snapshot(win)
                checked = act.isChecked()
                rec.events.clear()
                errors.clear()
                try:
                    act.trigger()
                except Exception:  # noqa: BLE001
                    errors.append(traceback.format_exc()[-600:])
                _pump(app, 0.2)
                _wait_threads(win, app)
                after = snapshot(win)
                effects = _diff(before, after) + list(rec.events)
                if act.isCheckable() and act.isChecked() != checked:
                    effects.append('переключено')
                entry['effects'] = effects[:6]
                entry['errors'] = list(errors)
                entry['status'] = 'error' if errors else ('ok' if effects else 'no-effect')
                rows.append(entry)
                if act.isCheckable() and act.isChecked() != checked:
                    act.trigger()                    # вернуть
                    _pump(app, 0.05)
                if win.stack.currentWidget() is not win.workspace:
                    win._enter_workspace()
        finally:
            for p in patches:
                p.stop()
    finally:
        sys.excepthook = old_hook
    return rows


def _wait_threads(win, app, timeout: float = 60.0) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        threads = [win.thread, win.assist_thread, win.research_thread,
                   getattr(win.objects_studio, 'thread', None), getattr(win.epochs_studio, 'thread', None),
                   getattr(win.epochs_studio, 'recon_thread', None)]
        if not any(t is not None and t.isRunning() for t in threads):
            break
        _pump(app, 0.05)
    _pump(app, 0.05)


def _has_handler(b) -> bool:
    from PySide6.QtCore import SIGNAL
    from PySide6.QtWidgets import QToolButton
    if isinstance(b, QToolButton) and (b.defaultAction() is not None or b.menu() is not None):
        return True
    if hasattr(b, 'menu') and callable(b.menu) and b.menu() is not None:
        return True
    for sig in ('clicked()', 'clicked(bool)', 'toggled(bool)', 'pressed()', 'released()'):
        if b.receivers(SIGNAL(sig)) > 0:
            return True
    group = b.group()
    if group is not None:
        for sig in ('buttonClicked(QAbstractButton*)', 'idClicked(int)', 'buttonToggled(QAbstractButton*,bool)',
                    'idToggled(int,bool)'):
            if group.receivers(SIGNAL(sig)) > 0:
                return True
    return False


def audit_buttons(win, app, proj=None) -> list[dict]:
    """Кнопки всех страниц: включённая — с обработчиком (флажки/переключатели — это параметры и проверяются по
    чтению состояния не здесь); отключённая — с подсказкой-причиной. Затем каждая включённая кнопка нажимается."""
    from PySide6.QtWidgets import QCheckBox, QPushButton, QRadioButton, QToolButton
    rows = []
    rec = Recorder()
    errors: list[str] = []
    pages = [('data', 'data'), ('reg', 'reg'), ('cmp', 'cmp'), ('chg', 'chg'), ('stat', 'stat'), ('3d', '3d'),
             ('res', 'res'), ('objects', None), ('epochs', None), ('batch', None)]
    old_hook = sys.excepthook
    sys.excepthook = lambda t, v, tb: errors.append(''.join(traceback.format_exception(t, v, tb))[-600:])
    patches = rec.patches()
    for p in patches:
        p.start()
    seen = set()
    try:
        for ws, _panel in pages:
            _restore(win, app, proj)
            win.set_workspace(ws, force=True)
            win.left_panel.show()
            if ws not in ('objects', 'epochs', 'batch'):
                win.right_panel.show()
            _pump(app, 0.15)
            buttons = [b for b in win.findChildren(QPushButton) + win.findChildren(QToolButton)
                       if b.isVisible() and b.window() is win]
            for b in buttons:
                if id(b) in seen or isinstance(b, (QCheckBox, QRadioButton)):
                    continue
                seen.add(id(b))
                text = (b.text() or b.toolTip() or b.objectName() or type(b).__name__).replace('&', '')
                if b.parent() is not None and type(b.parent()).__name__ in ('QTabBar', 'QScrollBar') \
                        or b.objectName().startswith('qt_'):
                    continue
                entry = {'control': f'[{ws}] {text[:70]}', 'enabled': b.isEnabled()}
                if not b.isEnabled():
                    entry['status'] = 'disabled'
                    entry['reason'] = b.toolTip()
                    rows.append(entry)
                    continue
                if not _has_handler(b):
                    entry['status'] = 'no-handler'
                    rows.append(entry)
                    continue
                if isinstance(b, QToolButton) and b.defaultAction() is not None:
                    entry['status'] = 'action'          # проверено в audit_actions
                    rows.append(entry)
                    continue
                _restore(win, app, proj)
                if not b.isVisible():
                    win.set_workspace(ws, force=True)
                    _pump(app, 0.1)
                before = snapshot(win)
                rec.events.clear()
                errors.clear()
                was = b.isChecked()
                try:
                    if isinstance(b, QToolButton) and b.menu() is not None and \
                            b.popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup:
                        rec.events.append(f'меню ({len(b.menu().actions())} пунктов)')
                    else:
                        b.click()
                except Exception:  # noqa: BLE001
                    errors.append(traceback.format_exc()[-600:])
                _pump(app, 0.2)
                _wait_threads(win, app)
                after = snapshot(win)
                effects = _diff(before, after) + list(rec.events)
                if b.isCheckable() and b.isChecked() != was:
                    effects.append('переключено')
                    b.click()
                    _pump(app, 0.05)
                entry['effects'] = effects[:6]
                entry['errors'] = list(errors)
                entry['status'] = 'error' if errors else ('ok' if effects else 'no-effect')
                rows.append(entry)
                if win.stack.currentWidget() is not win.workspace:
                    win._enter_workspace()
                if win.ws != ws:
                    win.set_workspace(ws, force=True)
                    _pump(app, 0.05)
    finally:
        for p in patches:
            p.stop()
        sys.excepthook = old_hook
    return rows


def run(json_path: str | None = None) -> dict:
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QApplication

    from . import screens
    from .main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    work = Path(tempfile.mkdtemp(prefix='cz-ctlaudit-'))
    win = MainWindow(settings=QSettings(str(work / 's.ini'), QSettings.Format.IniFormat))
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    win.resize(1366, 768)
    win.show()
    _pump(app, 0.2)
    proj = screens.prepare_demo(win, app, work, research=False, ai=False)
    win._enter_workspace()
    _pump(app, 0.3)
    actions = audit_actions(win, app, proj)
    buttons = audit_buttons(win, app, proj)
    win.blink_timer.stop()
    win.project.dirty = False
    win.close()
    res = {'actions': actions, 'buttons': buttons}
    if json_path:
        Path(json_path).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding='utf-8')
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='python -m cartalyze.gui.control_audit')
    ap.add_argument('--json')
    a = ap.parse_args(argv)
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    res = run(a.json)
    for kind in ('actions', 'buttons'):
        bad = [r for r in res[kind] if r['status'] in ('error', 'no-effect', 'no-handler')
               or (r['status'] == 'disabled' and not r.get('reason'))]
        print(f'{kind}: всего {len(res[kind])}, требуют внимания {len(bad)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
