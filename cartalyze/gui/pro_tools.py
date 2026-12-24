"""Профессиональные инструменты 2.1 (режим эксперта): привязка скана по опорным точкам, оценка точности."""
from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .viewer import MapView


def _muted(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName('muted')
    lab.setWordWrap(True)
    return lab


def _num(v, d: int = 3) -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return '—'
    return f'{v:.{d}f}'


# ============================================================================== привязка скана
class GeoreferenceDialog(QDialog):
    """Привязка скана: щелчок по скану ставит опорную точку, координаты на местности вводятся в таблицу.

    Показываются невязки и ошибки «без одной точки»; результат — новый GeoTIFF (исходник не меняется).
    """

    COLS = ['№', 'X скана, пикс', 'Y скана, пикс', 'X / долгота', 'Y / широта', 'Невязка', 'Без точки']
    added = Signal(str)                      # путь записанного GeoTIFF (для «Добавить в проект»)

    def __init__(self, parent=None, path: str | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle('Привязка скана по опорным точкам')
        self.resize(1180, 720)
        self.path: str | None = None
        self.solution: dict | None = None
        self.view = MapView()
        self.view.set_empty_text('Откройте скан карты (PNG, JPEG, TIFF)')
        self.view.pick_mode = True
        self.view.clicked.connect(self._clicked)
        open_b = QPushButton('Открыть скан…')
        open_b.clicked.connect(self.open_scan)
        self.file_label = _muted('')
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(open_b)
        ll.addWidget(self.file_label)
        ll.addWidget(self.view, 1)
        ll.addWidget(_muted('Щёлкните по скану в узнаваемой точке (перекрестие сетки, угол рамки, перекрёсток), '
                            'затем введите её координаты в таблицу. Нужно не меньше 3 точек; для оценки точности — '
                            'не меньше 4, лучше 6–10 по всему листу.'))
        self.crs = QLineEdit('EPSG:4326')
        self.crs.setToolTip('CRS координат опорных точек: EPSG:4326 — градусы WGS 84, EPSG:4267 — NAD27, '
                            'EPSG:32637 — UTM 37N и т. п.')
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.cellChanged.connect(lambda *_: self._solve(quiet=True))
        dele = QPushButton('Удалить точку')
        dele.clicked.connect(self.delete_selected)
        self.summary = QLabel('')
        self.summary.setWordWrap(True)
        self.save_btn = QPushButton('Сохранить GeoTIFF…')
        self.save_btn.setProperty('primary', True)
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(lambda: self.save())
        self.add_project = QCheckBox('Добавить результат в проект')
        self.add_project.setChecked(True)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        form.addRow('CRS координат', self.crs)
        rl.addLayout(form)
        rl.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(dele)
        row.addStretch(1)
        rl.addLayout(row)
        rl.addWidget(self.summary)
        row2 = QHBoxLayout()
        row2.addWidget(self.add_project)
        row2.addStretch(1)
        row2.addWidget(self.save_btn)
        rl.addLayout(row2)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        lay = QVBoxLayout(self)
        lay.addWidget(split, 1)
        self.crs.editingFinished.connect(lambda: self._solve(quiet=True))
        if path:
            self.open_scan(path)

    def open_scan(self, path: str | None = None) -> bool:
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, 'Скан карты', '',
                                                  'Изображения (*.png *.jpg *.jpeg *.tif *.tiff)')
        if not path:
            return False
        from ..io_raster import load_raster, to_rgb_u8
        try:
            r = load_raster(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, 'Скан', f'Файл не читается: {exc}')
            return False
        self.path = str(path)
        self.view.set_image(to_rgb_u8(r))
        h, w = r.array.shape[:2]
        self.file_label.setText(f'{Path(path).name} · {w}×{h} пикс' +
                                (' · уже есть привязка (будет заменена в новом файле)' if r.geo else ''))
        return True

    def _clicked(self, x: float, y: float) -> None:
        if self.path is None:
            return
        self.add_point(x, y)

    def add_point(self, x: float, y: float, wx: float | None = None, wy: float | None = None) -> int:
        self.table.blockSignals(True)
        r = self.table.rowCount()
        self.table.insertRow(r)
        vals = [str(r + 1), f'{x:.2f}', f'{y:.2f}', '' if wx is None else repr(float(wx)),
                '' if wy is None else repr(float(wy)), '', '']
        for c, v in enumerate(vals):
            it = QTableWidgetItem(v)
            if c in (0, 5, 6):
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(r, c, it)
        self.table.blockSignals(False)
        self._markers()
        if wx is None:
            self.table.setCurrentCell(r, 3)
            self.table.editItem(self.table.item(r, 3))
        else:
            self._solve(quiet=True)
        return r

    def delete_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setText(str(r + 1))
        self._markers()
        self._solve(quiet=True)

    def points(self) -> tuple[list, list, list[int]]:
        px, world, rows = [], [], []
        for r in range(self.table.rowCount()):
            try:
                vals = [float(self.table.item(r, c).text().replace(',', '.')) for c in (1, 2, 3, 4)]
            except (ValueError, AttributeError):
                continue
            px.append(vals[:2])
            world.append(vals[2:])
            rows.append(r)
        return px, world, rows

    def _markers(self) -> None:
        pts = []
        for r in range(self.table.rowCount()):
            try:
                pts.append((float(self.table.item(r, 1).text()), float(self.table.item(r, 2).text())))
            except (ValueError, AttributeError):
                pass
        self.view.set_markers(pts, [str(i + 1) for i in range(len(pts))])

    def _solve(self, quiet: bool = False) -> dict | None:
        if getattr(self, '_solving', False):
            return self.solution
        self._solving = True
        self.table.blockSignals(True)
        try:
            return self._solve_inner(quiet)
        finally:
            self.table.blockSignals(False)
            self._solving = False

    def _solve_inner(self, quiet: bool) -> dict | None:
        from ..georeference import solve, worst_point
        px, world, rows = self.points()
        self.solution = None
        self.save_btn.setEnabled(False)
        for r in range(self.table.rowCount()):
            for c in (5, 6):
                if self.table.item(r, c):
                    self.table.item(r, c).setText('')
        if len(px) < 3:
            self.summary.setText(f'Точек с координатами: {len(px)} — нужно не меньше 3.')
            return None
        try:
            s = solve(px, world, self.crs.text().strip() or None)
        except Exception as exc:  # noqa: BLE001
            self.summary.setText(f'Привязка не построена: {exc}')
            if not quiet:
                QMessageBox.warning(self, 'Привязка', str(exc))
            return None
        for i, r in enumerate(rows):
            self.table.item(r, 5).setText(_num(s['residuals'][i][2], 4))
            if s['loo']:
                self.table.item(r, 6).setText(_num(s['loo'][i], 4))
        units = _units(self.crs.text())
        sx, sy = s['pixel_size']
        txt = (f'Точек: {s["points"]} · RMSE подгонки {_num(s["rmse"], 4)} {units} · размер пикселя '
               f'{_num(sx, 6)} × {_num(sy, 6)} {units}')
        if s['loo_rmse'] is not None:
            w = worst_point(s)
            txt += (f'\nОшибка на точках, не участвовавших в подгонке (без одной точки): RMSE {_num(s["loo_rmse"], 4)} '
                    f'{units}; худшая — точка № {rows[w] + 1}.')
            if s['points'] < 6:
                txt += (' При малом числе точек каждая точка оценивается экстраполяцией по остальным, поэтому '
                        'ошибка может быть завышена; для надёжной оценки поставьте 6–10 точек по всему листу.')
        else:
            txt += '\nДля оценки точности нужно не меньше 4 точек (при 3 точках RMSE = 0 ничего не говорит).'
        for wmsg in s.get('warnings', []):
            txt += '\n⚠ ' + wmsg
        self.summary.setText(txt)
        self.solution = s
        self.save_btn.setEnabled(self.path is not None)
        return s

    def save(self, out: str | None = None) -> Path | None:
        from ..georeference import write_geotiff
        s = self.solution or self._solve()
        if s is None or self.path is None:
            return None
        if not out:
            out, _ = QFileDialog.getSaveFileName(self, 'Сохранить GeoTIFF', str(Path(self.path).with_name(
                Path(self.path).stem + '_georef.tif')), 'GeoTIFF (*.tif *.tiff)')
        if not out:
            return None
        try:
            p = write_geotiff(self.path, out, s['georef'])
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, 'Привязка', f'GeoTIFF не записан: {exc}')
            return None
        self.summary.setText(self.summary.text() + f'\nЗаписано и проверено чтением: {p}')
        if self.add_project.isChecked():
            self.added.emit(str(p))
        return p


def _units(crs: str) -> str:
    try:
        from ..geo import parse_crs
        c = parse_crs(crs.strip())
        return '°' if c.is_geographic else 'м'
    except Exception:  # noqa: BLE001
        return 'ед.'


# ============================================================================== оценка точности
class AccuracyDialog(QDialog):
    """Оценка точности текущего результата по эталону (маска или векторный слой)."""

    def __init__(self, parent=None, result=None, georef=None) -> None:
        super().__init__(parent)
        self.setWindowTitle('Оценка точности по эталону')
        self.setMinimumWidth(620)
        self.result = result
        self.georef = georef
        self.report: dict | None = None
        self.ref_path = QLineEdit()
        self.ref_path.setPlaceholderText('Маска (PNG/TIFF того же размера) или вектор (GeoJSON, SHP, GPKG, KML)')
        browse = QPushButton('Обзор…')
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.ref_path, 1)
        row.addWidget(browse)
        self.attr = QLineEdit()
        self.attr.setPlaceholderText('необязательно, например change')
        self.value = QLineEdit()
        self.value.setPlaceholderText('значение, например 1')
        self.line_w = QSpinBox()
        self.line_w.setRange(1, 50)
        self.line_w.setValue(3)
        self.line_w.setSuffix(' пикс')
        self.block = QSpinBox()
        self.block.setRange(1, 200)
        self.block.setValue(1)
        self.block.setSuffix(' пикс')
        self.block.setToolTip('1 — по пикселям; N — по блокам N×N (допуск на расхождение эталона и карты)')
        self.share = QDoubleSpinBox()
        self.share.setRange(0, 100)
        self.share.setValue(10)
        self.share.setSuffix(' %')
        self.share.setToolTip('Блок считается изменённым, если в нём не меньше этой доли изменённых пикселей')
        form = QFormLayout()
        form.addRow('Эталон', row)
        form.addRow('Атрибут объекта', self.attr)
        form.addRow('Значение атрибута', self.value)
        form.addRow('Ширина линий эталона', self.line_w)
        form.addRow('Размер блока', self.block)
        form.addRow('Доля в блоке', self.share)
        self.run_btn = QPushButton('Оценить')
        self.run_btn.setProperty('primary', True)
        self.run_btn.clicked.connect(lambda: self.run())
        self.summary = QLabel('')
        self.summary.setWordWrap(True)
        self.matrix = QTableWidget(2, 2)
        self.matrix.setHorizontalHeaderLabels(['результат: нет', 'результат: изменение'])
        self.matrix.setVerticalHeaderLabels(['эталон: нет', 'эталон: изменение'])
        self.matrix.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.matrix.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.matrix.setMaximumHeight(110)
        self.save_btn = QPushButton('Сохранить отчёт (CSV/JSON)…')
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(lambda: self.save())
        lay = QVBoxLayout(self)
        lay.addWidget(_muted('Сравнение маски изменений текущего результата с независимым эталоном: матрица '
                             'ошибок, общая точность (OA) с 95 % интервалом Уилсона, κ Коэна, точность (P), '
                             'полнота (R), F1, IoU. Область сравнения — перекрытие карт.'))
        lay.addLayout(form)
        b = QHBoxLayout()
        b.addStretch(1)
        b.addWidget(self.run_btn)
        lay.addLayout(b)
        lay.addWidget(self.summary)
        lay.addWidget(self.matrix)
        b2 = QHBoxLayout()
        b2.addStretch(1)
        b2.addWidget(self.save_btn)
        close = QPushButton('Закрыть')
        close.clicked.connect(self.accept)
        b2.addWidget(close)
        lay.addLayout(b2)
        if result is None:
            self.summary.setText('Нет результата анализа: сначала выполните сравнение карт.')
            self.run_btn.setEnabled(False)

    def _browse(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, 'Эталон', '', 'Эталон (*.png *.tif *.tiff *.geojson *.json *.shp '
                                                             '*.gpkg *.kml);;Все файлы (*)')
        if p:
            self.ref_path.setText(p)

    def run(self) -> dict | None:
        from ..accuracy import assess_result, load_reference_mask
        if self.result is None:
            return None
        try:
            ref = load_reference_mask(self.ref_path.text().strip(), self.result.changes.shape, self.georef,
                                      self.line_w.value(), self.attr.text().strip() or None,
                                      self.value.text().strip() or None)
            rep = assess_result(self.result, ref, self.block.value(), self.share.value() / 100)
        except Exception as exc:  # noqa: BLE001
            self.summary.setText(f'Оценка не выполнена: {exc}')
            return None
        lo, hi = rep['oa_ci95']
        basis = 'По пикселям' if rep['block'] == 1 else f"По блокам {rep['block']}×{rep['block']}"
        self.summary.setText(
            f'{basis} (n = {rep["n"]}): '
            f'OA {_num(rep["overall_accuracy"])} (95 % ДИ {_num(lo)}–{_num(hi)}), κ {_num(rep["kappa"])}\n'
            f'Изменения: P {_num(rep["precision"])} · R {_num(rep["recall"])} · F1 {_num(rep["f1"])} · '
            f'IoU {_num(rep["iou"])}\nДоля изменений: в эталоне {_num(rep["ref_fraction"])}, '
            f'в результате {_num(rep["pred_fraction"])}')
        for i, row in enumerate(rep['matrix']):
            for j, v in enumerate(row):
                self.matrix.setItem(i, j, QTableWidgetItem(str(v)))
        self.report = rep
        self.save_btn.setEnabled(True)
        return rep

    def save(self, path: str | None = None) -> Path | None:
        from ..accuracy import write_report
        if self.report is None:
            return None
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, 'Отчёт точности', 'accuracy.csv', 'CSV (*.csv);;JSON (*.json)')
        if not path:
            return None
        return write_report(self.report, path)
