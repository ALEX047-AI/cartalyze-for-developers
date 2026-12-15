"""Боковые панели: слои, регистрация, сравнение, исследования, помощник."""
from __future__ import annotations

import json

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..analysis import METHOD_NOTES, METHODS, engine_status
from ..project import ROLES, Project
from .icons import icon

ROLE_TITLES = {'reference': 'Эталон', 'moving': 'Совмещаемая', 'truth': 'Эталон изменений', 'dem': 'Модель высот (DEM)', 'other': 'Прочее'}
ROLE_SHORT = {'reference': 'Эталон', 'moving': 'Совмещ.', 'truth': 'Истина', 'dem': 'DEM', 'other': '—'}
METHOD_TITLES = {'baseline': 'Базовый', 'refined': 'Уточнённый (P4.3)',
                 'matched': 'Компенсация интерполяции (P4.4, эксперим.)',
                 'adaptive': 'Адаптивный (P4.5, эксперим.)',
                 'robust': 'Устойчивый (2.0)'}


def hbox(*widgets) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    for w in widgets:
        row.addWidget(w)
    return row


class LayerPanel(QWidget):
    changed = Signal()          # состав, видимость, порядок или роль
    add_raster = Signal()
    add_vector = Signal()

    icon_color = '#8b95a3'

    def __init__(self, project: Project, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(['Слой', 'Роль'])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.tree.header().resizeSection(1, 64)
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(0)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        self.role = QComboBox()
        for r in ROLES:
            self.role.addItem(ROLE_TITLES[r], r)
        self.role.activated.connect(self._role_chosen)
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setValue(100)
        self.opacity.valueChanged.connect(self._opacity_changed)
        self.info = QLabel('')
        self.info.setObjectName('muted')
        self.info.setWordWrap(True)
        buttons = {
            'Карта…': self.add_raster.emit, 'GeoJSON…': self.add_vector.emit,
            'Убрать': self._remove, '▲': lambda: self._move(-1), '▼': lambda: self._move(1)}
        row = QHBoxLayout()
        self.buttons = {}
        for title, fn in buttons.items():
            b = QPushButton(title)
            b.clicked.connect(fn)
            row.addWidget(b)
            self.buttons[title] = b
        form = QFormLayout()
        form.addRow('Роль', self.role)
        form.addRow('Непрозрачность', self.opacity)
        lay = QVBoxLayout(self)
        lay.addWidget(self.tree, 1)
        lay.addLayout(row)
        lay.addLayout(form)
        lay.addWidget(self.info)
        self.refresh()

    def selected_id(self) -> str | None:
        items = self.tree.selectedItems()
        return items[0].data(0, Qt.ItemDataRole.UserRole) if items else None

    def refresh(self) -> None:
        keep = self.selected_id()
        self.tree.blockSignals(True)
        self.tree.clear()
        for layer in self.project.layers:
            it = QTreeWidgetItem([layer.name + ('' if layer.exists() else '  (нет файла)'),
                                  ROLE_SHORT[layer.role]])
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(0, Qt.CheckState.Checked if layer.visible else Qt.CheckState.Unchecked)
            it.setData(0, Qt.ItemDataRole.UserRole, layer.id)
            it.setIcon(0, icon('raster' if layer.kind == 'raster' else 'vector', self.icon_color, 16))
            it.setToolTip(0, layer.path)
            self.tree.addTopLevelItem(it)
            if layer.id == keep:
                it.setSelected(True)
        self.tree.blockSignals(False)
        self._selection_changed()

    def _item_changed(self, item, _col) -> None:
        self.project.set_visible(item.data(0, Qt.ItemDataRole.UserRole),
                                 item.checkState(0) == Qt.CheckState.Checked)
        self.changed.emit()

    def _selection_changed(self) -> None:
        lid = self.selected_id()
        self.role.setEnabled(lid is not None)
        self.opacity.setEnabled(lid is not None)
        if lid is None:
            self.info.setText('Выберите слой')
            return
        layer = self.project.layer(lid)
        self.role.setCurrentIndex(ROLES.index(layer.role))
        self.opacity.blockSignals(True)
        self.opacity.setValue(round(layer.opacity * 100))
        self.opacity.blockSignals(False)
        self.info.setText(json.dumps(layer.info, ensure_ascii=False)[:300] + f'\n{layer.path}')

    def _role_chosen(self, index: int) -> None:
        lid = self.selected_id()
        if lid:
            self.project.set_role(lid, self.role.itemData(index))
            self.refresh()
            self.changed.emit()

    def _opacity_changed(self, value: int) -> None:
        lid = self.selected_id()
        if lid:
            self.project.set_opacity(lid, value / 100)
            self.changed.emit()

    def _remove(self) -> None:
        lid = self.selected_id()
        if lid:
            self.project.remove_layer(lid)
            self.refresh()
            self.changed.emit()

    def _move(self, delta: int) -> None:
        lid = self.selected_id()
        if lid:
            idx = self.project.layers.index(self.project.layer(lid))
            self.project.move_layer(lid, idx + delta)
            self.refresh()
            self.changed.emit()


class RegistrationPanel(QWidget):
    points_changed = Signal()
    pick_toggled = Signal(bool)

    COLS = ['Тип', 'Совм. X', 'Совм. Y', 'Эт. X', 'Эт. Y', 'Ошибка']

    def __init__(self, project: Project, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.mode = QComboBox()
        self.mode.addItem('Ручная (контрольные точки)', 'manual')
        self.mode.addItem('Автоматическая ORB + RANSAC', 'orb')
        self.mode.addItem('Автоматическая SIFT + RANSAC', 'sift')
        self.engine = QComboBox()
        status = engine_status()
        self.engine.addItem('Native (OpenCV)', 'native')
        self.engine.addItem('QGIS/GDAL' + ('' if status['qgis']['available'] else ' — недоступен'), 'qgis')
        if not status['qgis']['available']:
            self.engine.model().item(1).setEnabled(False)
            self.engine.setToolTip(status['qgis']['reason'])
        self.pick = QPushButton('Добавить пару точек')
        self.pick.setCheckable(True)
        self.pick.toggled.connect(self.pick_toggled)
        self.validation = QCheckBox('Новая пара — независимая контрольная')
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeaderItem(5).setToolTip('Ошибка пары в пикселях: для основных — подгонка, для контрольных — независимая')
        self.table.cellChanged.connect(self._cell_changed)
        self.delete = QPushButton('Удалить выбранные')
        self.delete.clicked.connect(self.delete_selected)
        clear = QPushButton('Очистить')
        clear.clicked.connect(self.clear)
        self.status = QLabel('')
        self.status.setObjectName('muted')
        self.status.setWordWrap(True)
        form = QFormLayout()
        form.addRow('Режим', self.mode)
        form.addRow('Движок', self.engine)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.pick)
        lay.addWidget(self.validation)
        lay.addWidget(self.table, 1)
        lay.addLayout(hbox(self.delete, clear))
        lay.addWidget(self.status)
        self.pending: tuple[float, float] | None = None
        self.load_from_project()

    def load_from_project(self) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        reg = self.project.registration
        for kind, s, t in (('основная', reg['source'], reg['target']),
                           ('контрольная', reg['validation_source'], reg['validation_target'])):
            for a, b in zip(s, t, strict=True):
                self._append(kind, a, b)
        self.table.blockSignals(False)
        self._update_status()

    def _append(self, kind: str, a, b) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        it = QTableWidgetItem(kind)
        it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(r, 0, it)
        for c, v in enumerate([*a, *b], 1):
            self.table.setItem(r, c, QTableWidgetItem(f'{v:.2f}'))
        res = QTableWidgetItem('—')
        res.setFlags(res.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(r, 5, res)

    def show_residuals(self, matrix) -> None:
        """Ошибка каждой пары после последнего анализа: расстояние между образом точки и эталонной точкой.
        Для «основных» пар это ошибка подгонки (не оценка точности), для «контрольных» — независимая ошибка."""
        import numpy as np

        from ..analysis import map_points
        if matrix is None or not self.table.rowCount():
            return
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            try:
                v = [float(self.table.item(r, c).text().replace(',', '.')) for c in range(1, 5)]
            except (ValueError, AttributeError):
                continue
            err = float(np.hypot(*(map_points([v[:2]], matrix)[0] - np.asarray(v[2:]))))
            self.table.item(r, 5).setText(f'{err:.3f}')
            independent = self.table.item(r, 0).text() == 'контрольная'
            self.table.item(r, 5).setToolTip('контрольная пара: независимая ошибка' if independent
                                             else 'основная пара: ошибка подгонки, не оценка точности')
        self.table.blockSignals(False)

    def collect(self):
        main_s, main_t, val_s, val_t = [], [], [], []
        for r in range(self.table.rowCount()):
            try:
                v = [float(self.table.item(r, c).text().replace(',', '.')) for c in range(1, 5)]
            except (ValueError, AttributeError):
                raise ValueError(f'Строка {r + 1}: координаты должны быть числами') from None
            (val_s if self.table.item(r, 0).text() == 'контрольная' else main_s).append(v[:2])
            (val_t if self.table.item(r, 0).text() == 'контрольная' else main_t).append(v[2:])
        return main_s, main_t, val_s, val_t

    def _sync(self) -> None:
        try:
            self.project.set_points(*self.collect())
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self._update_status()
        self.points_changed.emit()

    def _cell_changed(self, *_a) -> None:
        self._sync()

    def _update_status(self) -> None:
        s = self.project.registration
        self.status.setText(f'Основных пар: {len(s["source"])} (нужно ≥ 3); контрольных: '
                            f'{len(s["validation_source"])}. Только основные точки участвуют в подгонке.')

    def on_moving_click(self, x: float, y: float) -> None:
        self.pending = (x, y)
        self.status.setText(f'Совмещаемая: ({x:.1f}, {y:.1f}). Теперь отметьте то же место на эталоне.')

    def on_reference_click(self, x: float, y: float) -> None:
        if self.pending is None:
            self.status.setText('Сначала отметьте точку на совмещаемой карте')
            return
        self.table.blockSignals(True)
        self._append('контрольная' if self.validation.isChecked() else 'основная', self.pending, (x, y))
        self.table.blockSignals(False)
        self.pending = None
        self._sync()

    def cancel_pending(self) -> None:
        self.pending = None
        self._update_status()

    def delete_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)
        self._sync()

    def clear(self) -> None:
        self.table.setRowCount(0)
        self._sync()


class ComparisonPanel(QWidget):
    run_requested = Signal()
    cancel_requested = Signal()
    export_requested = Signal(str)
    open_requested = Signal(str)
    repeat_requested = Signal(str)

    def __init__(self, project: Project, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.method = QComboBox()
        for m in METHODS:
            self.method.addItem(METHOD_TITLES[m], m)
        self.method.currentIndexChanged.connect(self._note)
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(0, 255)
        self.threshold.setValue(project.params.threshold)
        self.photometric = QComboBox()
        for key, title in (('none', 'Нет (как в прежних версиях)'), ('robust', 'Яркость/контраст (робастная)'),
                           ('histogram', 'Сопоставление гистограмм')):
            self.photometric.addItem(title, key)
        self.photometric.setToolTip('Выравнивает глобальные различия яркости и контраста карт (CT-13). '
                                    'Различия оформления — знаки, шрифты, палитра — не устраняются.')
        self.note = QLabel('')
        self.note.setObjectName('muted')
        self.note.setWordWrap(True)
        self.run = QPushButton('Выполнить анализ')
        self.run.setProperty('primary', True)
        self.run.clicked.connect(self.run_requested)
        self.cancel = QPushButton('Отмена')
        self.cancel.setEnabled(False)
        self.cancel.clicked.connect(self.cancel_requested)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(True)
        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.history = QListWidget()
        self.history.setMaximumHeight(110)
        self.history.setToolTip('История анализов проекта')
        self.open_run = QPushButton('Показать')
        self.open_run.clicked.connect(lambda: self._emit_run(self.open_requested))
        self.repeat_run = QPushButton('Повторить с этими параметрами')
        self.repeat_run.clicked.connect(lambda: self._emit_run(self.repeat_requested))
        self.export = QComboBox()
        self.export.addItem('Экспорт…', '')
        for f in ('png', 'jpeg', 'geotiff', 'geojson', 'csv', 'json', 'html'):
            self.export.addItem(f.upper(), f)
        self.export.activated.connect(self._export)
        form = QFormLayout()
        form.addRow('Метод', self.method)
        form.addRow('Порог (0–255)', self.threshold)
        form.addRow('Нормализация', self.photometric)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.note)
        lay.addLayout(hbox(self.run, self.cancel))
        lay.addWidget(self.progress)
        lay.addWidget(self.output, 1)
        lay.addWidget(QLabel('История анализов'))
        lay.addWidget(self.history)
        lay.addLayout(hbox(self.open_run, self.repeat_run))
        lay.addWidget(self.export)
        self.set_idle('Пустой результат: загрузите карты и выполните анализ.')
        self._note()

    def refresh_history(self) -> None:
        self.history.clear()
        for rec in reversed(self.project.runs):
            st = rec.statistics
            text = (f'{rec.created.replace("T", " ")}  {rec.params.get("registration")}/{rec.params.get("method")}'
                    f'  порог {rec.params.get("threshold"):g}  различий {st.get("changed_pixels", "?")}')
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, rec.id)
            self.history.addItem(item)

    def _emit_run(self, signal) -> None:
        item = self.history.currentItem()
        if item is not None:
            signal.emit(item.data(Qt.ItemDataRole.UserRole))

    def _note(self) -> None:
        self.note.setText(METHOD_NOTES[self.method.currentData()])

    def _export(self, index: int) -> None:
        fmt = self.export.itemData(index)
        self.export.setCurrentIndex(0)
        if fmt:
            self.export_requested.emit(fmt)

    def set_running(self, running: bool) -> None:
        self.run.setEnabled(not running)
        self.cancel.setEnabled(running)
        self.export.setEnabled(not running)

    def set_progress(self, fraction: float, message: str) -> None:
        self.progress.setValue(int(fraction * 100))
        self.progress.setFormat(f'{message}  %p%')

    def set_idle(self, text: str) -> None:
        self.progress.setValue(0)
        self.progress.setFormat('Ожидание')
        self.output.setPlainText(text)

    def show_result(self, result) -> None:
        s = result.statistics
        frac = s['changed_fraction_of_overlap']
        lines = [f'Метод: {METHOD_TITLES[result.params.method]}; регистрация: {result.params.registration}',
                 f'RMSE подгонки: {result.fit_rmse_px:.3f} пикс.',
                 'RMSE на независимых точках: ' + (f'{result.validation_rmse_px:.3f} пикс.'
                                                    if result.validation_rmse_px is not None else 'не задан'),
                 f'Перекрытие: {s["overlap_pixels"]} пикс.; различий: {s["changed_pixels"]}'
                 + (f' ({frac:.2%} перекрытия)' if frac is not None else ''),
                 f'Областей: {s["regions"]}; время: {s["wall_seconds"]:.2f} с']
        if 'changed_area_m2' in s:
            lines.append(f'Площадь различий: {s["changed_area_m2"]:.1f} м²')
        lines.append('')
        lines += [f'⚠ {w}' for w in result.warnings]
        lines.append('Красные области — различия пикселей, а не подтверждённые изменения местности.')
        self.output.setPlainText('\n'.join(lines))


class ResearchChart(QWidget):
    """Столбчатая диаграмма среднего значения главной метрики по методам — только по реальному результату."""

    PREFERRED = ('IoU', 'Доля ложных различий', 'медиана, с')

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(150)
        self.bars: list[tuple[str, float]] = []
        self.metric_title = ''
        self.theme = 'dark'

    def clear(self) -> None:
        self.bars, self.metric_title = [], ''
        self.update()

    def set_result(self, result) -> None:
        cols = result.columns
        mi = next((i for p in self.PREFERRED for i, c in enumerate(cols) if c == p), None)
        if mi is None:
            self.clear()
            return
        keys = [i for i, c in enumerate(cols) if c in ('Метод', 'Движок', 'Нормализация')]
        groups: dict[str, list[float]] = {}
        for row in result.rows:
            try:
                v = float(row[mi])
            except (TypeError, ValueError):
                continue
            groups.setdefault(' / '.join(str(row[k]) for k in keys) or 'все', []).append(v)
        self.bars = [(k, sum(v) / len(v)) for k, v in groups.items()]
        self.metric_title = f'{cols[mi]} (среднее по строкам таблицы)'
        self.update()

    def paintEvent(self, _e) -> None:
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QPainter

        from .theme import PALETTES
        pal = PALETTES[self.theme]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        p.setPen(QColor(pal['dim']))
        if not self.bars:
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, 'График появится после выполнения эксперимента')
            return
        p.drawText(QRectF(8, 2, w - 16, 16), Qt.AlignmentFlag.AlignLeft, self.metric_title)
        top = max(v for _, v in self.bars) or 1.0
        n = len(self.bars)
        slot = (w - 16) / n
        for i, (label, v) in enumerate(self.bars):
            bh = (h - 52) * v / top
            x = 8 + i * slot + slot * 0.15
            p.fillRect(QRectF(x, h - 28 - bh, slot * 0.7, bh), QColor(pal['accent']))
            p.setPen(QColor(pal['text']))
            p.drawText(QRectF(x - slot * 0.15, h - 28 - bh - 14, slot, 14), Qt.AlignmentFlag.AlignCenter, f'{v:.3g}')
            p.setPen(QColor(pal['dim']))
            p.drawText(QRectF(8 + i * slot, h - 26, slot, 24), Qt.AlignmentFlag.AlignHCenter | Qt.TextFlag.TextWordWrap, label)


class ResearchPanel(QWidget):
    run_requested = Signal(str)
    cancel_requested = Signal()
    export_requested = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        from ..research import EXPERIMENTS
        self.specs = EXPERIMENTS
        self.which = QComboBox()
        for key, spec in EXPERIMENTS.items():
            self.which.addItem(spec.title, key)
        self.which.currentIndexChanged.connect(self._describe)
        self.repeats = QDoubleSpinBox()
        self.repeats.setDecimals(0)
        self.repeats.setRange(1, 10)
        self.repeats.setValue(3)
        self.desc = QLabel('')
        self.desc.setWordWrap(True)
        self.desc.setObjectName('muted')
        self.run = QPushButton('Запустить')
        self.run.setProperty('primary', True)
        self.run.clicked.connect(lambda: self.run_requested.emit(self.which.currentData()))
        self.cancel = QPushButton('Отмена')
        self.cancel.setEnabled(False)
        self.cancel.clicked.connect(self.cancel_requested)
        self.header = QLabel('Эксперимент не запускался.')
        self.header.setWordWrap(True)
        self.table = QTableWidget(0, 0)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.summary = QTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setMaximumHeight(90)
        self.export = QComboBox()
        self.export.addItem('Экспорт результата…', '')
        self.export.addItem('Таблица CSV', 'csv')
        self.export.addItem('Полный отчёт JSON (с параметрами и версиями)', 'json')
        self.export.activated.connect(self._export)
        self.export.setEnabled(False)
        self.result = None
        form = QFormLayout()
        form.addRow('Эксперимент', self.which)
        form.addRow('Повторов', self.repeats)
        self.chart = ResearchChart()
        self.summary.setMaximumHeight(16777215)
        left = QVBoxLayout()                       # слева — настройка и пояснения, справа — таблица и график
        left.addLayout(form)
        left.addWidget(self.desc)
        left.addLayout(hbox(self.run, self.cancel))
        left.addWidget(self.header)
        left.addWidget(self.summary, 1)
        left.addWidget(self.export)
        right = QVBoxLayout()
        right.addWidget(self.table, 3)
        right.addWidget(self.chart, 2)
        lay = QHBoxLayout(self)
        lay.addLayout(left, 2)
        lay.addLayout(right, 5)
        self._describe()

    def _describe(self) -> None:
        spec = self.specs[self.which.currentData()]
        self.desc.setText(f'{spec.description}\nАлгоритм: {spec.algorithm}. Данные: синтетические.')

    def _export(self, index: int) -> None:
        fmt = self.export.itemData(index)
        self.export.setCurrentIndex(0)
        if fmt:
            self.export_requested.emit(fmt)

    def set_running(self, running: bool) -> None:
        self.run.setEnabled(not running)
        self.cancel.setEnabled(running)
        self.which.setEnabled(not running)
        if running:
            self.header.setText(f'Выполняется: {self.which.currentText()}…')

    def show_message(self, text: str) -> None:
        self.header.setText(text)

    def show_result(self, result) -> None:
        """Показывает именно тот эксперимент, который был выполнен (заголовок берётся из результата)."""
        self.result = result
        self.header.setText(result.header())
        self.table.setColumnCount(len(result.columns))
        self.table.setHorizontalHeaderLabels(result.columns)
        self.table.setRowCount(len(result.rows))
        for r, row in enumerate(result.rows):
            for c, v in enumerate(row):
                self.table.setItem(r, c, QTableWidgetItem('—' if v is None else str(v)))
        self.table.resizeColumnsToContents()
        self.summary.setPlainText('\n'.join(result.summary) + '\n' + result.meta['reproducibility'])
        self.chart.set_result(result)
        self.export.setEnabled(True)


class AssistantPanel(QWidget):
    send_requested = Signal(str)
    cancel_requested = Signal()
    settings_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.history = QTextEdit()
        self.history.setReadOnly(True)
        self.history.setPlaceholderText('История диалога. Помощник вызывает только встроенные инструменты.')
        self.input = QLineEdit()
        self.input.setPlaceholderText('Например: сколько слоёв в проекте?')
        self.input.returnPressed.connect(self._send)
        self.send = QPushButton('Отправить')
        self.send.setProperty('primary', True)
        self.send.clicked.connect(self._send)
        self.cancel = QPushButton('Отмена')
        self.cancel.setEnabled(False)
        self.cancel.clicked.connect(self.cancel_requested)
        self.settings = QPushButton('Настройки…')
        self.settings.clicked.connect(self.settings_requested)
        self.status = QLabel('Не подключён')
        self.status.setObjectName('muted')
        self.status.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        lay = QVBoxLayout(self)
        lay.addWidget(self.history, 1)
        lay.addWidget(self.progress)
        lay.addWidget(self.input)
        lay.addLayout(hbox(self.send, self.cancel, self.settings))
        lay.addWidget(self.status)

    def _send(self) -> None:
        text = self.input.text().strip()
        if text:
            self.input.clear()
            self.append('Вы', text)
            self.send_requested.emit(text)

    def append(self, who: str, text: str) -> None:
        self.history.append(f'<b>{who}:</b> {text.replace("<", "&lt;").replace(chr(10), "<br>")}')

    def set_configured(self, ok: bool) -> None:
        """Без настроенного ИИ отправка недоступна; подсказка ведёт к настройкам."""
        self._configured = ok
        self.send.setEnabled(ok)
        self.input.setEnabled(ok)
        self.settings.setProperty('primary', not ok)
        self.settings.style().unpolish(self.settings)
        self.settings.style().polish(self.settings)

    def set_busy(self, busy: bool) -> None:
        ok = getattr(self, '_configured', True)
        self.send.setEnabled(ok and not busy)
        self.input.setEnabled(ok and not busy)
        self.cancel.setEnabled(busy)
        self.progress.setVisible(busy)


class AnnotationPanel(QWidget):
    """Области интереса и заметки; хранятся в проекте, координаты — пиксели эталона."""

    roi_requested = Signal(bool)
    note_requested = Signal(bool)
    changed = Signal()
    export_requested = Signal(str)

    def __init__(self, project: Project, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.roi_btn = QPushButton('Выделить область интереса (2 угла на эталоне)')
        self.roi_btn.setCheckable(True)
        self.roi_btn.toggled.connect(self.roi_requested)
        self.note_btn = QPushButton('Поставить заметку (клик на эталоне)')
        self.note_btn.setCheckable(True)
        self.note_btn.toggled.connect(self.note_requested)
        self.text = QLineEdit()
        self.text.setPlaceholderText('Текст заметки или название области')
        self.list = QListWidget()
        self.delete = QPushButton('Удалить выбранное')
        self.delete.clicked.connect(self._delete)
        self.export = QComboBox()
        self.export.addItem('Экспорт областей интереса…', '')
        self.export.addItem('GeoJSON (нужна привязка эталона)', 'geojson')
        self.export.addItem('CSV (пиксели и статистика)', 'csv')
        self.export.activated.connect(self._export)
        lay = QVBoxLayout(self)
        lay.addWidget(self.text)
        lay.addWidget(self.roi_btn)
        lay.addWidget(self.note_btn)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.delete)
        lay.addWidget(self.export)
        self.refresh()

    def refresh(self) -> None:
        self.list.clear()
        for a in self.project.annotations:
            kind = 'Область' if a['kind'] == 'roi' else 'Заметка'
            where = ', '.join(f'{v:.0f}' for v in a['rect'])
            item = QListWidgetItem(f'{kind} #{a["id"]}: {a["text"] or "без названия"} [{where}]')
            item.setData(Qt.ItemDataRole.UserRole, a['id'])
            self.list.addItem(item)

    def _delete(self) -> None:
        item = self.list.currentItem()
        if item is not None:
            self.project.remove_annotation(item.data(Qt.ItemDataRole.UserRole))
            self.refresh()
            self.changed.emit()

    def _export(self, index: int) -> None:
        fmt = self.export.itemData(index)
        self.export.setCurrentIndex(0)
        if fmt:
            self.export_requested.emit(fmt)


class EnginesPanel(QWidget):
    """Фактическое состояние вычислительных движков; выбор движка синхронизирован с вкладкой регистрации."""
    engine_selected = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.native = QLabel('')
        self.qgis = QLabel('')
        for w in (self.native, self.qgis):
            w.setWordWrap(True)
        self.use_native = QPushButton('Использовать Native')
        self.use_qgis = QPushButton('Использовать QGIS/GDAL')
        self.use_native.clicked.connect(lambda: self.engine_selected.emit('native'))
        self.use_qgis.clicked.connect(lambda: self.engine_selected.emit('qgis'))
        self.note = QLabel('Движки независимы: Native — OpenCV/NumPy; QGIS/GDAL — GDAL-деформация. '
                           'QGIS не входит в переносимую сборку и подключается из установленной среды QGIS. '
                           'Результаты двух движков не объявляются эквивалентными без отдельного сравнения.')
        self.note.setWordWrap(True)
        self.note.setObjectName('muted')
        lay = QVBoxLayout(self)
        for title, w, b in (('NATIVE', self.native, self.use_native), ('QGIS / GDAL', self.qgis, self.use_qgis)):
            h = QLabel(title)
            h.setObjectName('kv')
            lay.addWidget(h)
            lay.addWidget(w)
            lay.addWidget(b)
        lay.addWidget(self.note)
        lay.addStretch(1)
        self.refresh('native')

    def refresh(self, active: str) -> None:
        import cv2
        import numpy
        status = engine_status()
        self.native.setText(f'Доступен. OpenCV {cv2.__version__}, NumPy {numpy.__version__}.'
                            + ('  Активный.' if active == 'native' else ''))
        q = status['qgis']
        if q['available']:
            try:
                from osgeo import gdal
                from qgis.core import Qgis
                ver = f'QGIS {Qgis.version()}, GDAL {gdal.__version__}'
            except Exception:            # noqa: BLE001 — версия необязательна
                ver = 'версия не определена'
            self.qgis.setText(f'Доступен. {ver}.' + ('  Активный.' if active == 'qgis' else ''))
        else:
            self.qgis.setText(f'Недоступен: {q["reason"]} Native продолжает работать без QGIS.')
        self.use_qgis.setEnabled(q['available'])
        self.use_native.setEnabled(active != 'native')
        self.use_qgis.setEnabled(q['available'] and active != 'qgis')
