"""Замеры производительности Cartalyze (Native). Результаты — JSON; значения зависят от оборудования.

Запуск: QT_QPA_PLATFORM=offscreen python tools/measure_performance.py [выходной.json]
"""
from __future__ import annotations

import json
import os
import platform
import resource
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from cartalyze import __version__  # noqa: E402
from cartalyze.analysis import AnalysisParams, run_analysis  # noqa: E402
from cartalyze.export import export_result  # noqa: E402
from cartalyze.io_raster import load_raster, save_png, to_rgb_u8  # noqa: E402


def rss_mib() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0      # Linux: КиБ


def make(w: int, h: int, seed: int = 5):
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), 240, np.uint8)
    for _ in range(max(20, w * h // 20000)):
        x, y = int(rng.integers(0, w - 40)), int(rng.integers(0, h - 40))
        cv2.rectangle(img, (x, y), (x + int(rng.integers(8, 40)), y + int(rng.integers(8, 40))),
                      tuple(int(v) for v in rng.integers(20, 200, 3)), -1)
    return img


def timed(fn, repeats=3):
    ts = []
    for _ in range(repeats):
        t = time.perf_counter()
        out = fn()
        ts.append(time.perf_counter() - t)
    return float(np.median(ts)), out


def main() -> None:
    report: dict = {'version': __version__, 'python': platform.python_version(), 'platform': platform.platform(),
                    'cpu_count': os.cpu_count(), 'note': 'Синтетические растры; один хост; времена — медианы.'}
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from cartalyze.gui.main_window import MainWindow
    from cartalyze.gui.viewer import MapView
    t0 = time.perf_counter()
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as d:
        win = MainWindow(settings=QSettings(str(Path(d) / 's.ini'), QSettings.Format.IniFormat))
        win.show()
        app.processEvents()
        report['startup_window_seconds'] = round(time.perf_counter() - t0, 3)
        win.close()
        rows = []
        for w, h in ((1000, 700), (2000, 1400), (4000, 2800), (6000, 4200)):
            ref = make(w, h)
            mov = ref.copy()
            cv2.rectangle(mov, (w // 3, h // 3), (w // 3 + w // 10, h // 3 + h // 12), (200, 30, 30), -1)
            pts = np.array([[0, 0], [w - 1, 0], [0, h - 1], [w - 1, h - 1]], float)
            path = Path(d) / f'r{w}.png'
            save_png(path, ref)
            row = {'size': f'{w}x{h}', 'megapixels': round(w * h / 1e6, 1)}
            row['import_seconds'], data = timed(lambda: load_raster(path), 2)
            rgb = to_rgb_u8(data)
            view = MapView()
            row['display_seconds'], _ = timed(lambda: view.set_image(rgb), 2)
            before = rss_mib()
            row['compare_manual_seconds'], res = timed(
                lambda: run_analysis(ref, mov, AnalysisParams(method='baseline'), pts, pts), 2)
            row['compare_adaptive_seconds'], _ = timed(
                lambda: run_analysis(ref, mov, AnalysisParams(method='adaptive'), pts, pts), 1)
            row['rss_peak_mib_after'] = round(rss_mib(), 0)
            row['rss_growth_mib'] = round(rss_mib() - before, 0)
            row['export_png_seconds'], _ = timed(lambda: export_result(res, ref, 'png', Path(d) / 'o.png'), 1)
            row['changed_pixels'] = res.statistics['changed_pixels']
            rows.append(row)
            print(row, flush=True)
        report['rasters'] = rows
        small = make(1000, 700)
        mv = np.roll(small, (6, 9), axis=(0, 1))
        report['auto_registration_orb_seconds'], _ = timed(
            lambda: run_analysis(small, mv, AnalysisParams(registration='orb', method='baseline')), 2)
        from cartalyze.preview3d import prepare_heights, render
        yy, xx = np.mgrid[0:200, 0:300].astype(np.float32)
        dem = 100 + 30 * np.sin(xx / 25) * np.cos(yy / 20)
        tex = small[:200, :300]
        try:
            report['render3d_seconds'], _ = timed(lambda: render(tex, (800, 560), heights=prepare_heights(dem, tex.shape[:2])), 3)
        except Exception as exc:                  # noqa: BLE001 — замер необязателен
            report['render3d_note'] = f'не измерено: {exc}'
    report['rss_peak_mib_total'] = round(rss_mib(), 0)
    out = Path(sys.argv[1] if len(sys.argv) > 1 else 'performance.json')
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('записано', out)


if __name__ == '__main__':
    main()
