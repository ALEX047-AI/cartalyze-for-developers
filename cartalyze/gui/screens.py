"""Снимки экранов реального приложения (режим ``Cartalyze.exe --screenshots КАТАЛОГ``).

Окно MainWindow создаётся как при обычном запуске, открывается демонстрационный проект (синтетика),
выполняются реальные операции (анализ, распознавание, трекинг, запрос AI Center в режиме Offline),
затем рендер окна сохраняется в PNG для каждой темы и разрешения. Это не макеты: пиксели получены
отрисовкой виджетов приложения (QWidget.grab).
"""
from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

# (имя снимка, пространство, режим вида или действие); имена «map_side», «result_*», … сохранены для отчётов 1.x
PAGES = [('start', None, None), ('data', 'data', 'single'), ('registration', 'reg', 'points'),
         ('map_side', 'reg', 'side'), ('compare_swipe', 'cmp', 'slider'), ('compare_blink', 'cmp', 'blink'),
         ('result_overlay', 'cmp', 'overlay'), ('result_changes', 'chg', 'changes'),
         ('changes_difference', 'chg', 'res:difference'), ('changes_heatmap', 'chg', 'res:heatmap'),
         ('measure_area', 'data', 'measure'), ('journal', 'chg', 'journal'), ('panels_collapsed', 'cmp', 'collapsed'),
         ('statistics', 'stat', None), ('statistics_map', 'stat', 'stat_map'), ('3d', '3d', None),
         ('research', 'res', None), ('objects', 'objects', None), ('epochs', 'epochs', None),
         ('ai_center', 'ai', None), ('batch', 'batch', None),
         # простой режим 2.1: шаги 1–5 и стартовый экран
         ('simple_maps', 'simple', '0'), ('simple_align', 'simple', '1'), ('simple_compare', 'simple', '2'),
         ('simple_changes', 'simple', '3'), ('simple_report', 'simple', '4'), ('simple_welcome', 'simple', 'welcome')]
SIMPLE_PAGES = tuple(p[0] for p in PAGES if p[1] == 'simple')


def _show(win, ws: str, target: str | None) -> None:
    """Привести окно в состояние снимка реальными командами интерфейса."""
    if ws == 'simple':
        win.log_drawer.hide()
        if target == 'welcome':
            win.set_ui_mode('simple')
            win._leave_workspace()
            return
        if win.stack.currentWidget() is not win.workspace:
            win._enter_workspace()
        win.set_ui_mode('simple')
        win.guided.go(int(target))
        return
    if win.ui_mode != 'expert':
        win.set_ui_mode('expert')
    if win.stack.currentWidget() is not win.workspace:
        win._enter_workspace()
    win.left_panel.show()
    win.right_panel.show()
    win.log_drawer.hide()
    win.tool_actions['select'].setChecked(True)
    win.clear_measurements()
    if ws == 'stat':
        win.stat_view_actions['map' if target == 'stat_map' else 'tables'].setChecked(True)
    win.set_workspace(ws, force=True)
    if target is None or target == 'stat_map':
        return
    if target.startswith('res:'):
        win.set_view_mode('changes')
        win.res_mode.setCurrentIndex(win.res_mode.findData(target[4:]))
    elif target == 'measure':
        win.set_view_mode('single')
        win.tool_actions['area'].setChecked(True)
        for x, y in ((80, 90), (260, 70), (300, 240), (120, 260)):
            win._ref_clicked(x, y)
        win._measure_finish()
        win.tool_actions['measure'].setChecked(True)
        for x, y in ((60, 330), (330, 320)):
            win._ref_clicked(x, y)
    elif target == 'journal':
        win.set_view_mode('changes')
        win._toggle_dock(win.log_drawer)
    elif target == 'collapsed':
        win.set_view_mode('slider')
        win.left_panel.hide()
        win.right_panel.hide()
    else:
        win.set_view_mode(target)


def _pump(app, seconds: float = 0.3) -> None:
    t0 = time.time()
    while time.time() - t0 < seconds:
        app.processEvents()
        time.sleep(0.01)


def _wait_thread(app, thread, timeout: float = 120.0) -> None:
    t0 = time.time()
    while thread is not None and thread.isRunning() and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.02)
    _pump(app, 0.2)


def prepare_demo(win, app, work: Path, research: bool = True, ai: bool = True):
    """Открыть демо-проект и выполнить реальные операции (анализ, объекты, трекинг, статистика, AI, эксперимент).

    research/ai=False — быстрый режим для автотестов вёрстки (страницы остаются, но без результатов этих шагов).
    """
    from ..analysis import AnalysisParams, run_analysis
    from ..demo_project import build_demo_project
    from ..io_raster import to_rgb_u8

    proj = build_demo_project(work / 'Демо проект')
    win.project = proj
    win._rebuild_project_state()
    ref, mov = proj.layer_by_role('reference'), proj.layer_by_role('moving')
    r, m = proj.get_data(ref.id), proj.get_data(mov.id)
    res = run_analysis(to_rgb_u8(r), to_rgb_u8(m), AnalysisParams(method='robust'), proj.registration['source'],
                       proj.registration['target'], (proj.registration['validation_source'],
                                                     proj.registration['validation_target']), r.geo)
    win._analysis_done(res)
    win.objects_studio.run()
    _wait_thread(app, win.objects_studio.thread)
    win.epochs_studio.track()
    _wait_thread(app, win.epochs_studio.thread)
    win.stats_studio.compute()
    win.epochs_studio.table.selectRow(0)
    if ai:
        ai_ = win.ai_center
        ai_.provider.setCurrentIndex(ai_.provider.findData('offline'))
        for q in ('покажи слои', 'качество регистрации'):
            ai_.input.setText(q)
            ai_.send()
            _wait_thread(app, ai_.thread)
    if research:
        # Research Studio: реальный запуск эксперимента тем же путём, что и кнопка «Запустить»
        rs = win.research
        idx = rs.which.findData('photometric')
        rs.which.setCurrentIndex(idx if idx >= 0 else 0)
        rs.repeats.setValue(1)
        win.run_research(rs.which.currentData())
        _wait_thread(app, win.research_thread, timeout=300.0)
    return proj


def capture(out_dir: str | Path, sizes=((1366, 768), (1920, 1080)), themes=('dark', 'light')) -> list[dict]:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from .main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='cz-screens-'))
    settings = QSettings(str(work / 'settings.ini'), QSettings.Format.IniFormat)
    settings.setValue('ui/mode', 'expert')          # снимки 1.x/2.0 — режим эксперта; простой — страницы simple_*
    win = MainWindow(settings=settings)
    shots: list[dict] = []
    # стартовый экран
    for theme in themes:
        win.apply_theme(theme)
        for w, h in sizes:
            win.resize(w, h)
            win.show()
            _pump(app)
            name = f'{w}x{h}_{theme}_start.png'
            win.grab().save(str(out / name))
            shots.append({'file': name, 'page': 'start', 'theme': theme, 'size': [w, h]})
    proj = prepare_demo(win, app, work)
    for theme in themes:
        win.apply_theme(theme)
        for w, h in sizes:
            win.resize(w, h)
            _pump(app, 0.2)
            for page, ws, target in PAGES[1:]:
                _show(win, ws, target)
                _pump(app, 0.35)
                name = f'{w}x{h}_{theme}_{page}.png'
                win.grab().save(str(out / name))
                shots.append({'file': name, 'page': page, 'theme': theme, 'size': [w, h]})
    win.blink_timer.stop()
    win.left_panel.show()
    win.right_panel.show()
    win.nav.setCurrentIndex(0)
    proj.dirty = False
    win.close()
    meta = {'generator': 'Cartalyze --screenshots (QWidget.grab реального окна)', 'data': 'синтетический демо-проект',
            'shots': shots, 'device_pixel_ratio': app.devicePixelRatio(),
            'platform': app.platformName(), 'time': time.strftime('%Y-%m-%dT%H:%M:%S')}
    (out / 'screenshots.json').write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding='utf-8')
    return shots
