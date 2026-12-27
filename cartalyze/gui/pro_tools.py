"""Профессиональные инструменты 2.1 (режим эксперта): привязка скана по опорным точкам, оценка точности."""
from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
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

from ..i18n import N_, tr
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

    COLS = [N_('№'), N_('X скана, пикс'), N_('Y скана, пикс'), N_('X / долгота'), N_('Y / широта'), N_('Невязка'), N_('Без точки')]
    added = Signal(str)                      # путь записанного GeoTIFF (для «Добавить в проект»)

    def __init__(self, parent=None, path: str | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr('Привязка скана по опорным точкам'))
        self.resize(1180, 720)
        self.path: str | None = None
        self.solution: dict | None = None
        self.view = MapView()
        self.view.set_empty_text(tr('Откройте скан карты (PNG, JPEG, TIFF)'))
        self.view.pick_mode = True
        self.view.clicked.connect(self._clicked)
        open_b = QPushButton(tr('Открыть скан…'))
        open_b.clicked.connect(self.open_scan)
        self.file_label = _muted('')
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(open_b)
        ll.addWidget(self.file_label)
        ll.addWidget(self.view, 1)
        ll.addWidget(_muted(tr('Щёлкните по скану в узнаваемой точке (перекрестие сетки, угол рамки, перекрёсток), '
                            'затем введите её координаты в таблицу. Нужно не меньше 3 точек; для оценки точности — '
                            'не меньше 4, лучше 6–10 по всему листу; на листах с сеткой градусов — «Узлы сетки…».')))
        self.crs = QLineEdit('EPSG:4326')
        self.model = QComboBox()
        for key in ('auto', 'affine', 'projective', 'poly2'):
            from ..georeference import MODEL_NAMES
            self.model.addItem({'auto': tr('Авто — по ошибке «без точки»')}.get(key, tr(MODEL_NAMES[key]).capitalize()), key)
        self.model.setToolTip(tr('Аффинное — сдвиг, поворот, масштаб и перекос; проективное — ещё и перспектива '
                              'съёмки листа (≥ 4 точек); полином 2-й степени — плавная деформация бумаги (≥ 6 точек). '
                              'Авто выбирает модель по ошибке на точках, не участвовавших в подгонке; сложные модели '
                              'участвуют в выборе только при 7 и 10 точках и больше.'))
        self.model.currentIndexChanged.connect(lambda *_: self._solve(quiet=True))
        self.crs.setToolTip(tr('CRS координат опорных точек: EPSG:4326 — градусы WGS 84, EPSG:4267 — NAD27, '
                            'EPSG:32637 — UTM 37N и т. п.'))
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in self.COLS])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.cellChanged.connect(self._cell_changed)
        dele = QPushButton(tr('Удалить точку'))
        dele.clicked.connect(self.delete_selected)
        self.nodes_btn = QPushButton(tr('Узлы сетки…'))
        self.nodes_btn.setToolTip(tr('Добавить узлы сетки градусов (засечки рамки и перекрестия) между уже '
                                  'поставленными точками с координатами долгота/широта, например углами рамки'))
        self.nodes_btn.clicked.connect(lambda: self.add_graticule_nodes())
        self.confirm_btn = QPushButton(tr('Узел проверен'))
        self.confirm_btn.setToolTip(tr('Снять пометку «?» с выбранных узлов: положение проверено на скане. '
                                    'Узлы с «?» в привязке не участвуют'))
        self.confirm_btn.clicked.connect(self.confirm_selected)
        self.summary = QLabel('')
        self.summary.setWordWrap(True)
        self.save_btn = QPushButton(tr('Сохранить GeoTIFF…'))
        self.save_btn.setProperty('primary', True)
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(lambda: self.save())
        self.add_project = QCheckBox(tr('Добавить результат в проект'))
        self.add_project.setChecked(True)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        form.addRow(tr('CRS координат'), self.crs)
        form.addRow(tr('Модель'), self.model)
        rl.addLayout(form)
        rl.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(dele)
        row.addWidget(self.nodes_btn)
        row.addWidget(self.confirm_btn)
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
            path, _ = QFileDialog.getOpenFileName(self, tr('Скан карты'), '',
                                                  tr('Изображения (*.png *.jpg *.jpeg *.tif *.tiff)'))
        if not path:
            return False
        from ..io_raster import load_raster, to_rgb_u8
        try:
            r = load_raster(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, tr('Скан'), tr('Файл не читается: {exc}', exc=exc))
            return False
        self.path = str(path)
        self.view.set_image(to_rgb_u8(r))
        h, w = r.array.shape[:2]
        self.file_label.setText(tr('{name} · {w}×{h} пикс', name=Path(path).name, w=w, h=h) +
                                (tr(' · уже есть привязка (будет заменена в новом файле)') if r.geo else ''))
        return True

    def _clicked(self, x: float, y: float) -> None:
        if self.path is None:
            return
        self.add_point(x, y)

    def add_point(self, x: float, y: float, wx: float | None = None, wy: float | None = None,
                  check: bool = False, solve: bool = True) -> int:
        """Добавить точку; ``check`` — узел поставлен по прогнозу и требует проверки (помечается в столбце №)."""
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
        self.table.item(r, 0).setData(Qt.ItemDataRole.UserRole, bool(check))
        self._renumber()
        self.table.blockSignals(False)
        self._markers()
        if wx is None:
            self.table.setCurrentCell(r, 3)
            self.table.editItem(self.table.item(r, 3))
        elif solve:
            self._solve(quiet=True)
        return r

    def _cell_changed(self, row: int, col: int) -> None:
        if col in (1, 2) and self.table.item(row, 0) is not None:      # пиксельные координаты исправлены вручную
            self.table.item(row, 0).setData(Qt.ItemDataRole.UserRole, False)
            self.table.blockSignals(True)
            self._renumber()
            self.table.blockSignals(False)
            self._markers()
        self._solve(quiet=True)

    def confirm_selected(self) -> None:
        self.table.blockSignals(True)
        for r in {i.row() for i in self.table.selectedIndexes()}:
            self.table.item(r, 0).setData(Qt.ItemDataRole.UserRole, False)
        self._renumber()
        self.table.blockSignals(False)
        self._markers()
        self._solve(quiet=True)

    def _renumber(self) -> None:
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            check = bool(it.data(Qt.ItemDataRole.UserRole))
            it.setText(f'{r + 1} ?' if check else str(r + 1))
            it.setToolTip(tr('Узел поставлен по прогнозу и в привязке не участвует: проверьте положение на скане '
                          '(исправьте X/Y или нажмите «Узел проверен»)') if check else '')

    def add_graticule_nodes(self, step_minutes: float | None = None) -> int:
        """Узлы сетки градусов между точками с координатами долгота/широта; возвращает число добавленных."""
        from ..geo import parse_crs
        from ..georeference import graticule_nodes, node_directions, snap_node
        px, world, _ = self.points()
        try:
            geographic = parse_crs(self.crs.text().strip()).is_geographic
        except Exception:  # noqa: BLE001
            geographic = False
        if self.path is None or len(px) < 3 or not geographic:
            msg = (tr('Нужны скан и не меньше 3 точек с координатами долгота/широта (CRS в градусах, например '
                   'EPSG:4267 для листов USGS), лучше — 4 угла рамки.'))
            self.summary.setText(msg)
            return 0
        if step_minutes is None:
            from PySide6.QtWidgets import QInputDialog
            step_minutes, ok = QInputDialog.getDouble(self, tr('Узлы сетки'), tr('Шаг сетки, угловых минут '
                                                      '(на листах 15′ — обычно 5′, на листах 7,5′ — 2,5′):'),
                                                      5.0, 0.1, 60.0, 2)
            if not ok:
                return 0
        try:
            nodes = [n for n in graticule_nodes(px, world, step_minutes / 60.0) if n['kind'] != 'corner']
        except Exception as exc:  # noqa: BLE001
            self.summary.setText(tr('Узлы не построены: {exc}', exc=exc))
            return 0
        from ..io_raster import load_raster
        arr = load_raster(self.path).array
        gray = arr.mean(axis=2) if arr.ndim == 3 else arr
        snapped = 0
        for n in nodes:
            ex, ey = node_directions(px, world, n['lonlat'])
            p = snap_node(gray, n, ex, ey)
            snapped += p is not None
            x, y = p if p is not None else n['pixel']
            self.add_point(x, y, round(n['lonlat'][0], 9), round(n['lonlat'][1], 9), check=p is None, solve=False)
        s = self._solve(quiet=True)
        self.summary.setText(self.summary.text() + (tr(
            '\nДобавлено узлов сетки: {n}; уточнено по линиям скана — {snapped}. Узлы с «?» поставлены по '
            'прогнозу и в привязке не участвуют, пока вы их не проверите. Уточнённые узлы тоже проверьте: '
            'уточнение может ошибиться на соседней линии (дорога, горизонталь); начните с точки с наибольшей '
            'ошибкой «без точки».', n=len(nodes), snapped=snapped) if s is not None else ''))
        return len(nodes)

    def delete_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)
        self._renumber()
        self._markers()
        self._solve(quiet=True)

    def points(self) -> tuple[list, list, list[int]]:
        px, world, rows = [], [], []
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0) is not None and self.table.item(r, 0).data(Qt.ItemDataRole.UserRole):
                continue                                   # узел по прогнозу, не проверен
            try:
                vals = [float(self.table.item(r, c).text().replace(',', '.')) for c in (1, 2, 3, 4)]
            except (ValueError, AttributeError):
                continue
            px.append(vals[:2])
            world.append(vals[2:])
            rows.append(r)
        return px, world, rows

    def _markers(self) -> None:
        pts, labels = [], []
        for r in range(self.table.rowCount()):
            try:
                pts.append((float(self.table.item(r, 1).text()), float(self.table.item(r, 2).text())))
                labels.append(self.table.item(r, 0).text())
            except (ValueError, AttributeError):
                pass
        self.view.set_markers(pts, labels)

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
            self.summary.setText(tr('Точек с координатами: {n} — нужно не меньше 3.', n=len(px)))
            return None
        try:
            s = solve(px, world, self.crs.text().strip() or None, self.model.currentData() or 'affine')
        except Exception as exc:  # noqa: BLE001
            self.summary.setText(tr('Привязка не построена: {exc}', exc=exc))
            if not quiet:
                QMessageBox.warning(self, tr('Привязка'), str(exc))
            return None
        units = _units(self.crs.text())
        m = s.get('metres')                    # координаты в градусах — ошибки показываются в метрах
        res = m['residuals'] if m else [v[2] for v in s['residuals']]
        loo = (m['loo'] if m else s['loo']) or None
        eu, dg = (tr('м'), 1) if m else (units, 4)
        for i, r in enumerate(rows):
            self.table.item(r, 5).setText(_num(res[i], dg))
            if loo:
                self.table.item(r, 6).setText(_num(loo[i], dg))
        sx, sy = s['pixel_size']
        from ..georeference import MODEL_NAMES
        model_txt = tr(MODEL_NAMES[s['model']])
        if s.get('model_scores'):
            scores = ', '.join(f'{tr(MODEL_NAMES[k])} {_num(v, dg)}' for k, v in s['model_scores'].items())
            model_txt = tr('{model} (ошибка без точки: {scores} {units})', model=model_txt, scores=scores, units=eu)
        rmse = m['rmse'] if m else s['rmse']
        txt = tr('Модель: {model}\nТочек: {n} · RMSE подгонки {rmse} {eu} · размер пикселя {sx} × {sy} {units}',
                 model=model_txt, n=s['points'], rmse=_num(rmse, dg), eu=eu, sx=_num(sx, 6), sy=_num(sy, 6),
                 units=units)
        if s['loo_rmse'] is not None:
            w = worst_point(s)
            loo_rmse = m['loo_rmse'] if m else s['loo_rmse']
            txt += tr('\nОшибка на точках, не участвовавших в подгонке (без одной точки): RMSE {rmse} {eu}; '
                      'худшая — точка № {n}.', rmse=_num(loo_rmse, dg), eu=eu, n=rows[w] + 1)
        else:
            txt += tr('\nДля оценки точности нужно больше точек, чем минимум модели (при минимуме невязки нулевые).')
        for wmsg in s.get('warnings', []):
            txt += '\n⚠ ' + wmsg
        self.summary.setText(txt)
        self.solution = s
        self.save_btn.setEnabled(self.path is not None)
        return s

    def save(self, out: str | None = None) -> Path | None:
        from ..georeference import write_result
        s = self.solution or self._solve()
        if s is None or self.path is None:
            return None
        if not out:
            out, _ = QFileDialog.getSaveFileName(self, tr('Сохранить GeoTIFF'), str(Path(self.path).with_name(
                Path(self.path).stem + '_georef.tif')), 'GeoTIFF (*.tif *.tiff)')
        if not out:
            return None
        try:
            p = write_result(self.path, out, s)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, tr('Привязка'), tr('GeoTIFF не записан: {exc}', exc=exc))
            return None
        self.summary.setText(self.summary.text() + tr('\nЗаписано и проверено чтением: {p}', p=p))
        if self.add_project.isChecked():
            self.added.emit(str(p))
        return p


def _units(crs: str) -> str:
    try:
        from ..geo import parse_crs
        c = parse_crs(crs.strip())
        return '°' if c.is_geographic else tr('м')
    except Exception:  # noqa: BLE001
        return tr('ед.')


# ============================================================================== оценка точности
class AccuracyDialog(QDialog):
    """Оценка точности текущего результата по эталону (маска или векторный слой)."""

    def __init__(self, parent=None, result=None, georef=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr('Оценка точности по эталону'))
        self.setMinimumWidth(620)
        self.result = result
        self.georef = georef
        self.report: dict | None = None
        self.ref_path = QLineEdit()
        self.ref_path.setPlaceholderText(tr('Маска (PNG/TIFF того же размера) или вектор (GeoJSON, SHP, GPKG, KML)'))
        browse = QPushButton(tr('Обзор…'))
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.ref_path, 1)
        row.addWidget(browse)
        self.attr = QLineEdit()
        self.attr.setPlaceholderText(tr('необязательно, например change'))
        self.value = QLineEdit()
        self.value.setPlaceholderText(tr('значение, например 1'))
        self.line_w = QSpinBox()
        self.line_w.setRange(1, 50)
        self.line_w.setValue(3)
        self.line_w.setSuffix(tr(' пикс'))
        self.block = QSpinBox()
        self.block.setRange(1, 200)
        self.block.setValue(1)
        self.block.setSuffix(tr(' пикс'))
        self.block.setToolTip(tr('1 — по пикселям; N — по блокам N×N (допуск на расхождение эталона и карты)'))
        self.share = QDoubleSpinBox()
        self.share.setRange(0, 100)
        self.share.setValue(10)
        self.share.setSuffix(' %')
        self.share.setToolTip(tr('Блок считается изменённым, если в нём не меньше этой доли изменённых пикселей'))
        form = QFormLayout()
        form.addRow(tr('Эталон'), row)
        form.addRow(tr('Атрибут объекта'), self.attr)
        form.addRow(tr('Значение атрибута'), self.value)
        form.addRow(tr('Ширина линий эталона'), self.line_w)
        form.addRow(tr('Размер блока'), self.block)
        form.addRow(tr('Доля в блоке'), self.share)
        self.run_btn = QPushButton(tr('Оценить'))
        self.run_btn.setProperty('primary', True)
        self.run_btn.clicked.connect(lambda: self.run())
        self.summary = QLabel('')
        self.summary.setWordWrap(True)
        self.matrix = QTableWidget(2, 2)
        self.matrix.setHorizontalHeaderLabels([tr('результат: нет'), tr('результат: изменение')])
        self.matrix.setVerticalHeaderLabels([tr('эталон: нет'), tr('эталон: изменение')])
        self.matrix.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.matrix.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.matrix.setMaximumHeight(110)
        self.save_btn = QPushButton(tr('Сохранить отчёт (CSV/JSON)…'))
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(lambda: self.save())
        lay = QVBoxLayout(self)
        lay.addWidget(_muted(tr('Сравнение маски изменений текущего результата с независимым эталоном: матрица '
                             'ошибок, общая точность (OA) с 95 % интервалом Уилсона, κ Коэна, точность (P), '
                             'полнота (R), F1, IoU. Область сравнения — перекрытие карт.')))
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
        close = QPushButton(tr('Закрыть'))
        close.clicked.connect(self.accept)
        b2.addWidget(close)
        lay.addLayout(b2)
        if result is None:
            self.summary.setText(tr('Нет результата анализа: сначала выполните сравнение карт.'))
            self.run_btn.setEnabled(False)

    def _browse(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, tr('Эталон'), '', tr('Эталон (*.png *.tif *.tiff *.geojson *.json *.shp '
                                                             '*.gpkg *.kml);;Все файлы (*)'))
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
            self.summary.setText(tr('Оценка не выполнена: {exc}', exc=exc))
            return None
        lo, hi = rep['oa_ci95']
        basis = tr('По пикселям') if rep['block'] == 1 else tr('По блокам {n}×{n}', n=rep['block'])
        self.summary.setText(tr(
            '{basis} (n = {n}): OA {oa} (95 % ДИ {lo}–{hi}), κ {kappa}\n'
            'Изменения: P {p} · R {r} · F1 {f1} · IoU {iou}\n'
            'Доля изменений: в эталоне {ref}, в результате {pred}',
            basis=basis, n=rep['n'], oa=_num(rep['overall_accuracy']), lo=_num(lo), hi=_num(hi),
            kappa=_num(rep['kappa']), p=_num(rep['precision']), r=_num(rep['recall']), f1=_num(rep['f1']),
            iou=_num(rep['iou']), ref=_num(rep['ref_fraction']), pred=_num(rep['pred_fraction'])))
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
            path, _ = QFileDialog.getSaveFileName(self, tr('Отчёт точности'), 'accuracy.csv', 'CSV (*.csv);;JSON (*.json)')
        if not path:
            return None
        return write_report(self.report, path)
