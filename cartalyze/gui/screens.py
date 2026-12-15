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

PAGES = [('start', None), ('map_side', 0), ('result_overlay', 'overlay'), ('result_changes', 'changes'),
         ('registration', 'points'), ('3d', 1), ('research', 2), ('objects', 3), ('epochs', 4),
         ('statistics', 5), ('ai_center', 6), ('batch', 7)]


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


def capture(out_dir: str | Path, sizes=((1366, 768), (1920, 1080)), themes=('dark', 'light')) -> list[dict]:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from ..analysis import AnalysisParams, run_analysis
    from ..demo_project import build_demo_project
    from ..io_raster import to_rgb_u8
    from .main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='cz-screens-'))
    settings = QSettings(str(work / 'settings.ini'), QSettings.Format.IniFormat)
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
    ai = win.ai_center
    ai.provider.setCurrentIndex(ai.provider.findData('offline'))
    for q in ('покажи слои', 'качество регистрации'):
        ai.input.setText(q)
        ai.send()
        _wait_thread(app, ai.thread)
    # Research Studio: реальный запуск эксперимента тем же путём, что и кнопка «Запустить»
    rs = win.research
    idx = rs.which.findData('photometric')
    rs.which.setCurrentIndex(idx if idx >= 0 else 0)
    rs.repeats.setValue(1)
    win.run_research(rs.which.currentData())
    _wait_thread(app, win.research_thread, timeout=300.0)
    for theme in themes:
        win.apply_theme(theme)
        for w, h in sizes:
            win.resize(w, h)
            _pump(app, 0.2)
            for page, target in PAGES[1:]:
                if isinstance(target, str):
                    win.nav.setCurrentIndex(0)
                    win.set_view_mode(target)
                else:
                    win.nav.setCurrentIndex(target)
                    if target == 0:
                        win.set_view_mode('side')
                _pump(app, 0.35)
                name = f'{w}x{h}_{theme}_{page}.png'
                win.grab().save(str(out / name))
                shots.append({'file': name, 'page': page, 'theme': theme, 'size': [w, h]})
    win.nav.setCurrentIndex(0)
    proj.dirty = False
    win.close()
    meta = {'generator': 'Cartalyze --screenshots (QWidget.grab реального окна)', 'data': 'синтетический демо-проект',
            'shots': shots, 'device_pixel_ratio': app.devicePixelRatio(),
            'platform': app.platformName(), 'time': time.strftime('%Y-%m-%dT%H:%M:%S')}
    (out / 'screenshots.json').write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding='utf-8')
    return shots
