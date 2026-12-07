"""Самопроверка установленной сборки: ядро, CRS, экспорт и (если есть) создание окна."""
from __future__ import annotations

import tempfile
from pathlib import Path


def run(gui: bool = True) -> list[str]:
    from . import __version__
    from .analysis import AnalysisParams, run_analysis
    from .demo import make_pair
    from .export import export_result
    from .geo import GeoRef, transform_coords

    lines = [f'Cartalyze {__version__}']
    ref, mov, src, dst = make_pair()
    geo = GeoRef.from_bounds(30, 50, 30.48, 50.32, 480, 320, 'EPSG:4326')
    res = run_analysis(ref, mov, AnalysisParams(method='refined'), src, dst, reference_geo=geo)
    assert res.statistics['changed_pixels'] > 0
    lines.append(f'анализ: различий {res.statistics["changed_pixels"]} пикс.')
    x, y = transform_coords([[30.0, 50.0]], 'EPSG:4326', 'EPSG:3857')[0]
    assert abs(x - 3339584.72) < 0.1 and abs(y - 6446275.84) < 0.1
    lines.append('CRS: EPSG:4326 -> EPSG:3857 корректно')
    with tempfile.TemporaryDirectory() as d:
        for fmt, ext in (('png', 'png'), ('geotiff', 'tif'), ('geojson', 'geojson'), ('html', 'html')):
            assert export_result(res, ref, fmt, Path(d) / f'o.{ext}')['check']['verified']
    lines.append('экспорт PNG/GeoTIFF/GeoJSON/HTML с проверкой чтения: OK')
    if gui:
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication

        from .gui.main_window import MainWindow
        app = QApplication.instance() or QApplication([])
        win = MainWindow()
        assert all(not a.icon().isNull() for a in win.tool_actions.values()), 'SVG-иконки не загрузились (QtSvg)'
        assert not win.logo_label.pixmap().isNull()
        from .gui.main_window import docs_file
        win.close()
        del app
        lines.append('интерфейс: окно создано, SVG-иконки загружены')
        lines.append('руководство в сборке: ' + ('есть' if docs_file() else 'нет (откроется страница проекта)'))
    return lines
