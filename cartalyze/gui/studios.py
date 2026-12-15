"""Рабочие пространства Cartalyze 2.0: Объекты, Эпохи, Статистика, Пакет, каталог источников, сетевые карты.

Вычисления выполняются в TaskThread (вне GUI-потока) функциями ядра; страницы только показывают результат.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..io_raster import RasterData, to_rgb_u8
from ..project import Project, ProjectError, parse_date
from .workers import TaskThread

CLASS_TITLES = {'building': 'Здания', 'road': 'Дороги', 'water': 'Вода', 'forest': 'Лес'}
CLASS_COLORS = {'building': (219, 98, 104), 'road': (229, 173, 84), 'water': (91, 143, 214), 'forest': (99, 184, 122)}
EVENT_TITLES = {'unchanged': 'без изменений', 'appeared': 'появление', 'disappeared': 'исчезновение', 'area_changed': 'изменение площади',
                'geometry_changed': 'изменение геометрии', 'moved': 'смещение', 'split': 'разделение',
                'merge': 'слияние', 'ambiguous': 'неоднозначно', 'confirmed_link': 'подтверждено вручную'}


def rgb_to_pixmap(rgb: np.ndarray) -> QPixmap:
    a = np.ascontiguousarray(rgb[..., :3].astype(np.uint8))
    h, w = a.shape[:2]
    img = QImage(a.data, w, h, 3 * w, QImage.Format.Format_RGB888)
    return QPixmap.fromImage(img.copy())


def _head(text: str) -> QLabel:
    lab = QLabel(text.upper())
    lab.setObjectName('panelhead')
    return lab


def _muted(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName('muted')
    lab.setWordWrap(True)
    return lab


def _table(columns: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.verticalHeader().hide()
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return t


def _fill(t: QTableWidget, rows: list[list]) -> None:
    t.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if isinstance(v, float):
                v = f'{v:.4g}'
            t.setItem(r, c, QTableWidgetItem('—' if v is None else str(v)))


class ImagePane(QLabel):
    """Предпросмотр растра с масштабированием по размеру панели."""

    def __init__(self, empty: str) -> None:
        super().__init__(empty)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(260, 200)
        self.setObjectName('muted')
        self._pix: QPixmap | None = None
        self._empty = empty

    def set_rgb(self, rgb: np.ndarray | None) -> None:
        self._pix = None if rgb is None else rgb_to_pixmap(rgb)
        self._rescale()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._rescale()

    def _rescale(self) -> None:
        if self._pix is None:
            self.setPixmap(QPixmap())
            self.setText(self._empty)
            return
        self.setPixmap(self._pix.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))


def _compact(v: float) -> str:
    """Короткая подпись оси: 1.8 млн, 450 тыс., 12.5."""
    a = abs(v)
    if a >= 1e6:
        return f'{v / 1e6:.3g} млн'
    if a >= 1e4:
        return f'{v / 1e3:.3g} тыс.'
    return f'{v:.3g}'


class LineChart(QWidget):
    """Линейный график рядов по эпохам (значения — только из расчёта)."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(170)
        self.series: dict[str, list[tuple[float, float]]] = {}
        self.forecast: list[tuple[float, float]] = []
        self.title = ''
        self.theme = 'dark'

    def set_series(self, series: dict[str, list[tuple[float, float]]], title: str,
                   forecast: list[tuple[float, float]] | None = None) -> None:
        self.series, self.title, self.forecast = series, title, forecast or []
        self.update()

    def paintEvent(self, _e) -> None:
        from .theme import PALETTES
        pal = PALETTES.get(self.theme, PALETTES['dark'])
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        p.setPen(QColor(pal['dim']))
        pts = [pt for s in self.series.values() for pt in s] + self.forecast
        if not pts:
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, 'График появится после расчёта динамики')
            return
        p.drawText(QRectF(8, 2, w - 16, 16), Qt.AlignmentFlag.AlignLeft, self.title)
        xs = [x for x, _ in pts]
        ys = [y for _, y in pts]
        x0, x1 = min(xs), max(xs) if max(xs) > min(xs) else min(xs) + 1
        y1 = max(ys) * 1.1 or 1.0
        L, T, R, B = 64, 22, 12, 26

        def map_pt(x, y):
            return L + (x - x0) / (x1 - x0) * (w - L - R), h - B - y / y1 * (h - T - B)
        p.setPen(QColor(pal['line2']))
        p.drawLine(L, h - B, w - R, h - B)
        p.drawLine(L, T, L, h - B)
        p.setPen(QColor(pal['dim']))
        p.drawText(QRectF(0, T - 6, L - 4, 14), Qt.AlignmentFlag.AlignRight, _compact(y1))
        p.drawText(QRectF(0, h - B - 8, L - 4, 14), Qt.AlignmentFlag.AlignRight, '0')
        for x in sorted(set(xs)):
            px, _ = map_pt(x, 0)
            p.drawText(QRectF(px - 30, h - B + 4, 60, 14), Qt.AlignmentFlag.AlignCenter, f'{x:.0f}')
        palette = [pal['accent'], pal['warn'], pal['blue'], pal['violet'], pal['err'], pal['ok']]
        for i, (name, s) in enumerate(self.series.items()):
            col = QColor(palette[i % len(palette)])
            p.setPen(QPen(col, 2))
            sp = [map_pt(x, y) for x, y in sorted(s)]
            for a, b in zip(sp, sp[1:]):
                p.drawLine(int(a[0]), int(a[1]), int(b[0]), int(b[1]))
            for x, y in sp:
                p.drawEllipse(int(x) - 3, int(y) - 3, 6, 6)
            p.drawText(QRectF(w - 150, T + 14 * i, 140, 14), Qt.AlignmentFlag.AlignRight, name)
        if self.forecast:
            p.setPen(QPen(QColor(pal['dim']), 1, Qt.PenStyle.DashLine))
            fp = [map_pt(x, y) for x, y in self.forecast]
            for a, b in zip(fp, fp[1:]):
                p.drawLine(int(a[0]), int(a[1]), int(b[0]), int(b[1]))


# ------------------------------------------------------------------------------------------------
class ObjectsStudio(QWidget):
    """Семантика и редактор разметки: эвристическое распознавание, правки отдельно от предсказания."""

    log = Signal(str, str)
    changed = Signal()

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project
        self.editor = None
        self.rgb: np.ndarray | None = None
        self.thread: TaskThread | None = None
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.addWidget(_head('Распознавание объектов'))
        self.layer = QComboBox()
        form = QFormLayout()
        form.addRow('Растровый слой', self.layer)
        self.class_boxes = {}
        for k, t in CLASS_TITLES.items():
            cb = QCheckBox(t)
            cb.setChecked(True)
            cb.toggled.connect(self.refresh_table)
            self.class_boxes[k] = cb
            ll.addWidget(cb)
        self.conf = QSlider(Qt.Orientation.Horizontal)
        self.conf.setRange(0, 100)
        self.conf.setValue(0)
        self.conf.valueChanged.connect(self.refresh_table)
        self.min_px = QSpinBox()
        self.min_px.setRange(1, 100000)
        self.min_px.setValue(40)
        form.addRow('Мин. confidence', self.conf)
        form.addRow('Мин. площадь, пикс.', self.min_px)
        ll.addLayout(form)
        self.run_btn = QPushButton('Распознать (эвристика)')
        self.run_btn.setProperty('primary', True)
        self.run_btn.clicked.connect(self.run)
        ll.addWidget(self.run_btn)
        ll.addWidget(_muted('Метод — эвристика по цвету и форме (heuristic-color), не обученная модель. '
                            'Подходит для плоских картографических заливок; результат требует проверки.'))
        ll.addWidget(_head('Редактор'))
        self.new_class = QComboBox()
        for k, t in CLASS_TITLES.items():
            self.new_class.addItem(t, k)
        b_cls = QPushButton('Сменить класс')
        b_cls.clicked.connect(lambda: self._edit('change_class'))
        ll.addLayout(_row(self.new_class, b_cls))
        b_acc, b_rej, b_del = QPushButton('Принять'), QPushButton('Отклонить'), QPushButton('Удалить')
        b_acc.clicked.connect(lambda: self._edit('accept'))
        b_rej.clicked.connect(lambda: self._edit('reject'))
        b_del.clicked.connect(lambda: self._edit('delete'))
        ll.addLayout(_row(b_acc, b_rej, b_del))
        self.b_undo, self.b_redo = QPushButton('Отменить правку'), QPushButton('Повторить')
        self.b_undo.clicked.connect(self.undo)
        self.b_redo.clicked.connect(self.redo)
        ll.addLayout(_row(self.b_undo, self.b_redo))
        b_ep, b_ec = QPushButton('Экспорт предсказания…'), QPushButton('Экспорт исправленного…')
        b_ep.clicked.connect(lambda: self.export('prediction'))
        b_ec.clicked.connect(lambda: self.export('corrected'))
        ll.addLayout(_row(b_ep, b_ec))
        ll.addWidget(_head('История правок'))
        self.history = QListWidget()
        ll.addWidget(self.history, 1)
        self.status = _muted('Выберите растровый слой и запустите распознавание.')
        ll.addWidget(self.status)

        right = QSplitter(Qt.Orientation.Vertical)
        self.preview = ImagePane('Предпросмотр появится после распознавания')
        right.addWidget(self.preview)
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addWidget(_head('Объекты (итоговый слой = предсказание + правки)'))
        self.table = _table(['ID', 'Класс', 'Площадь, пикс.', 'Confidence', 'Статус', 'Источник'])
        self.table.itemSelectionChanged.connect(self._draw)
        bl.addWidget(self.table)
        right.addWidget(box)
        split = QSplitter()
        left.setMinimumWidth(270)
        left.setMaximumWidth(360)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)
        self._sync_buttons()

    def set_project(self, project: Project) -> None:
        self.project = project
        self.layer.clear()
        for x in project.layers:
            if x.kind == 'raster' and x.role != 'dem':
                self.layer.addItem(f'{x.name} {x.date}'.strip(), x.id)
        self.editor = None
        saved = project.extra.get('objects_editor')
        if saved:
            try:
                from ..editing import AnnotationEditor
                self.editor = AnnotationEditor.from_dict(saved)
                idx = self.layer.findData(saved.get('raster_layer'))
                if idx >= 0:
                    self.layer.setCurrentIndex(idx)
                self._load_rgb()
            except Exception as exc:  # noqa: BLE001 — повреждённые данные редактора не ломают проект
                self.log.emit('warn', f'Слой правок не восстановлен: {exc}')
                self.editor = None
        self.refresh_table()

    def _load_rgb(self) -> None:
        lid = self.layer.currentData()
        self.rgb = None
        if lid:
            data = self.project.get_data(lid)
            if isinstance(data, RasterData):
                self.rgb = to_rgb_u8(data)

    def run(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            return
        try:
            self._load_rgb()
        except ProjectError as exc:
            QMessageBox.warning(self, 'Объекты', str(exc))
            return
        if self.rgb is None:
            QMessageBox.information(self, 'Объекты', 'Выберите растровый слой.')
            return
        rgb, minpx = self.rgb, self.min_px.value()

        def job(token, progress):
            from ..semantics import detect_objects
            progress(0.1, 'Распознавание')
            return detect_objects(rgb, None, minpx)
        self.thread = TaskThread(job, self)
        self.thread.succeeded.connect(self._done)
        self.thread.failed.connect(lambda m: (self.status.setText(f'Ошибка: {m}'), self.run_btn.setEnabled(True)))
        self.thread.cancelled.connect(lambda: self.run_btn.setEnabled(True))
        self.run_btn.setEnabled(False)
        self.status.setText('Распознавание выполняется…')
        self.thread.start()

    def _done(self, objects: list) -> None:
        from ..editing import AnnotationEditor
        self.run_btn.setEnabled(True)
        self.editor = AnnotationEditor(objects, source='heuristic-color', layer_id=None)
        self._persist()
        self.status.setText(f'Найдено объектов: {len(objects)} (эвристика). Правки хранятся отдельно.')
        self.log.emit('info', f'Распознавание (эвристика): объектов {len(objects)}')
        self.refresh_table()

    def _persist(self) -> None:
        if self.editor is not None:
            d = self.editor.to_dict()
            d['raster_layer'] = self.layer.currentData()
            self.project.extra['objects_editor'] = d
            self.project.dirty = True
            self.changed.emit()

    def _visible(self) -> list[dict]:
        if self.editor is None:
            return []
        classes = {k for k, cb in self.class_boxes.items() if cb.isChecked()}
        thr = self.conf.value() / 100
        return [o for o in self.editor.effective_objects(include_rejected=True)
                if o.get('class') in classes and float(o.get('confidence', 1.0)) >= thr]

    def refresh_table(self) -> None:
        rows = []
        self._rows = self._visible()
        for o in self._rows:
            rows.append([o['id'], CLASS_TITLES.get(o.get('class'), o.get('class')), o.get('pixels'),
                         float(o.get('confidence', 1.0)), o.get('status'), o.get('origin')])
        _fill(self.table, rows)
        self.history.clear()
        if self.editor is not None:
            for e in self.editor.edits:
                self.history.addItem(f'{e.get("time", "")[:19]}  {e["action"]} → {e["target"]}')
        self._sync_buttons()
        self._draw()

    def _selected(self) -> str | None:
        r = self.table.currentRow()
        return str(self._rows[r]['id']) if 0 <= r < len(getattr(self, '_rows', [])) else None

    def _edit(self, action: str) -> None:
        oid = self._selected()
        if self.editor is None or oid is None:
            QMessageBox.information(self, 'Редактор', 'Выберите объект в таблице.')
            return
        try:
            if action == 'change_class':
                self.editor.change_class(oid, self.new_class.currentData())
            else:
                getattr(self.editor, action)(oid)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, 'Редактор', str(exc))
            return
        self._persist()
        self.refresh_table()

    def undo(self) -> None:
        if self.editor is not None and self.editor.can_undo:
            self.editor.undo()
            self._persist()
            self.refresh_table()

    def redo(self) -> None:
        if self.editor is not None and self.editor.can_redo:
            self.editor.redo()
            self._persist()
            self.refresh_table()

    def _sync_buttons(self) -> None:
        self.b_undo.setEnabled(bool(self.editor and self.editor.can_undo))
        self.b_redo.setEnabled(bool(self.editor and self.editor.can_redo))

    def export(self, which: str) -> None:
        if self.editor is None:
            QMessageBox.information(self, 'Экспорт', 'Нет данных: выполните распознавание.')
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Экспорт объектов', f'objects_{which}.geojson', 'GeoJSON (*.geojson)')
        if not path:
            return
        try:
            self.editor.export_geojson(path, which=which)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, 'Экспорт', str(exc))
            return
        self.log.emit('info', f'Экспорт объектов ({which}): {Path(path).name}')

    def _draw(self) -> None:
        if self.rgb is None:
            self.preview.set_rgb(None)
            return
        import cv2
        img = self.rgb.copy()
        sel = self._selected()
        for o in getattr(self, '_rows', []):
            try:
                ring = np.round(np.array(o['geometry']['coordinates'][0])).astype(np.int32)
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            col = CLASS_COLORS.get(o.get('class'), (255, 255, 255))
            if o.get('status') == 'rejected':
                col = (128, 128, 128)
            cv2.polylines(img, [ring], True, (0, 255, 255) if str(o['id']) == sel else col,
                          3 if str(o['id']) == sel else 2)
        self.preview.set_rgb(img)


def _row(*widgets) -> QHBoxLayout:
    r = QHBoxLayout()
    r.setContentsMargins(0, 0, 0, 0)
    for w in widgets:
        r.addWidget(w)
    return r


# ------------------------------------------------------------------------------------------------
class EpochsStudio(QWidget):
    """Multi-Epoch: даты, A/B, воспроизведение, трекинг объектов, динамика и экспериментальный прогноз."""

    log = Signal(str, str)
    changed = Signal()

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project
        self.result: dict | None = None
        self.epochs_data: list[dict] = []
        self.thread: TaskThread | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(900)
        self.timer.timeout.connect(self._step)
        self._play_index = 0
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.addWidget(_head('Эпохи проекта'))
        self.table = _table(['Дата', 'Слой', 'Тип', 'Источник'])
        self.table.itemSelectionChanged.connect(self._show_selected)
        ll.addWidget(self.table, 1)
        self.a, self.b = QComboBox(), QComboBox()
        form = QFormLayout()
        form.addRow('Эпоха A', self.a)
        form.addRow('Эпоха B', self.b)
        ll.addLayout(form)
        b_swap, b_save = QPushButton('A ⇄ B'), QPushButton('Сохранить пару A/B')
        b_swap.clicked.connect(self.swap)
        b_save.clicked.connect(self.save_pair)
        ll.addLayout(_row(b_swap, b_save))
        self.play = QPushButton('▶ Воспроизвести')
        self.play.setCheckable(True)
        self.play.toggled.connect(self.toggle_play)
        ll.addWidget(self.play)
        ll.addWidget(_head('Трекинг объектов'))
        self.iou = QDoubleSpinBox()
        self.iou.setRange(0.05, 1.0)
        self.iou.setSingleStep(0.05)
        self.iou.setValue(0.3)
        self.dist = QDoubleSpinBox()
        self.dist.setRange(0, 1e6)
        self.dist.setValue(30.0)
        f2 = QFormLayout()
        f2.addRow('Порог IoU', self.iou)
        f2.addRow('Макс. смещение (ед. CRS)', self.dist)
        ll.addLayout(f2)
        self.track_btn = QPushButton('Отследить объекты по эпохам')
        self.track_btn.setProperty('primary', True)
        self.track_btn.clicked.connect(self.track)
        ll.addWidget(self.track_btn)
        self.confirm_btn = QPushButton('Подтвердить выбранную неоднозначную связь')
        self.confirm_btn.clicked.connect(self.confirm)
        ll.addWidget(self.confirm_btn)
        self.fc_btn = QPushButton('Прогноз площади (эксперимент.)')
        self.fc_btn.clicked.connect(self.forecast)
        ll.addWidget(self.fc_btn)
        self.status = _muted('Источники объектов: векторные слои с датой (атрибут class). '
                             'Без векторов объекты выделяются эвристикой из растров эпох.')
        ll.addWidget(self.status)
        right = QSplitter(Qt.Orientation.Vertical)
        self.preview = ImagePane('Выберите растровую эпоху')
        right.addWidget(self.preview)
        ev = QWidget()
        el = QVBoxLayout(ev)
        el.setContentsMargins(0, 0, 0, 0)
        el.addWidget(_head('События между эпохами'))
        self.events = _table(['Пара', 'Событие', 'Класс', 'Объекты A', 'Объекты B', 'Confidence'])
        el.addWidget(self.events)
        right.addWidget(ev)
        self.chart = LineChart()
        right.addWidget(self.chart)
        split = QSplitter()
        left.setMinimumWidth(280)
        left.setMaximumWidth(380)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

    def set_project(self, project: Project) -> None:
        self.project = project
        self.result = None
        self.refresh()

    def dated_layers(self):
        items = [x for x in self.project.layers if x.date and parse_date(x.date)]
        return sorted(items, key=lambda x: (parse_date(x.date), x.kind))

    def refresh(self) -> None:
        layers = self.dated_layers()
        _fill(self.table, [[x.date, x.name, 'растр' if x.kind == 'raster' else 'вектор',
                            Path(x.path).name] for x in layers])
        self._layers = layers
        for combo, key in ((self.a, 'a'), (self.b, 'b')):
            combo.blockSignals(True)
            combo.clear()
            for x in layers:
                if x.kind == 'raster':
                    combo.addItem(f'{x.date} · {x.name}', x.id)
            idx = combo.findData(self.project.epochs.get(key))
            if idx >= 0:
                combo.setCurrentIndex(idx)
            combo.blockSignals(False)
        self._render_events()

    def swap(self) -> None:
        ia, ib = self.a.currentIndex(), self.b.currentIndex()
        self.a.setCurrentIndex(ib)
        self.b.setCurrentIndex(ia)

    def save_pair(self) -> None:
        a, b = self.a.currentData(), self.b.currentData()
        if not a or not b or a == b:
            QMessageBox.information(self, 'Эпохи', 'Выберите две разные растровые эпохи.')
            return
        self.project.set_epochs(a, b)
        self.changed.emit()
        self.log.emit('info', f'Пара эпох сохранена: {self.a.currentText()} → {self.b.currentText()}')

    def _show_layer(self, layer) -> None:
        try:
            data = self.project.get_data(layer.id)
        except ProjectError as exc:
            self.preview.set_rgb(None)
            self.status.setText(str(exc))
            return
        if isinstance(data, RasterData):
            self.preview.set_rgb(to_rgb_u8(data))

    def _show_selected(self) -> None:
        r = self.table.currentRow()
        if 0 <= r < len(self._layers) and self._layers[r].kind == 'raster':
            self._show_layer(self._layers[r])

    def toggle_play(self, on: bool) -> None:
        self.play.setText('■ Остановить' if on else '▶ Воспроизвести')
        if on:
            self._play_index = 0
            self.timer.start()
        else:
            self.timer.stop()

    def _step(self) -> None:
        rasters = [x for x in getattr(self, '_layers', []) if x.kind == 'raster']
        if not rasters:
            self.play.setChecked(False)
            return
        layer = rasters[self._play_index % len(rasters)]
        self._show_layer(layer)
        self.status.setText(f'Эпоха {layer.date}: {layer.name}')
        self._play_index += 1

    def _epochs_for_tracking(self) -> list[dict]:
        from ..io_vector import load_geojson
        out = []
        vectors = [x for x in self.dated_layers() if x.kind == 'vector']
        if len(vectors) >= 2:
            for x in vectors:
                fs = load_geojson(x.path)
                objs = []
                for i, f in enumerate(fs.features):
                    cls = (f.properties or {}).get('class') or (f.properties or {}).get('type') or 'object'
                    objs.append({'id': str((f.properties or {}).get('id', i)), 'class': str(cls),
                                 'geometry': f.geometry.__geo_interface__})
                out.append({'id': x.date, 'date': x.date, 'crs': fs.crs, 'objects': objs, 'layer': x.name})
            return out
        from ..semantics import detect_objects
        for x in self.dated_layers():
            if x.kind != 'raster':
                continue
            data = self.project.get_data(x.id)
            if isinstance(data, RasterData):
                objs = detect_objects(to_rgb_u8(data), None, 40)
                out.append({'id': x.date, 'date': x.date, 'crs': None, 'objects': objs, 'layer': x.name})
        return out

    def track(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            return
        iou, dist = self.iou.value(), self.dist.value()

        def job(token, progress):
            from ..tracking import dynamics_table, track_objects
            progress(0.1, 'Подготовка эпох')
            epochs = self._epochs_for_tracking()
            token.check()
            res = track_objects(epochs, iou_threshold=iou, max_distance=dist)
            return {'result': res, 'dynamics': dynamics_table(epochs), 'epochs': epochs}
        self.thread = TaskThread(job, self)
        self.thread.succeeded.connect(self._tracked)
        self.thread.failed.connect(lambda m: (self.status.setText(f'Трекинг: {m}'), self.track_btn.setEnabled(True)))
        self.track_btn.setEnabled(False)
        self.status.setText('Трекинг выполняется…')
        self.thread.start()

    def _tracked(self, out: dict) -> None:
        self.track_btn.setEnabled(True)
        self.result = out['result']
        self.dynamics = out['dynamics']
        self.epochs_data = out['epochs']
        self.project.extra['tracking'] = {'result': self.result, 'dynamics': self.dynamics}
        self.project.dirty = True
        self.changed.emit()
        n = sum(len(p['events']) for p in self.result['pairs'])
        self.status.setText(f'Эпох: {len(self.result["epochs"])}, событий: {n}. CRS: {self.result.get("crs") or "нет (пиксели)"}')
        self.log.emit('info', f'Трекинг: эпох {len(self.result["epochs"])}, событий {n}')
        self._render_events()

    def _render_events(self) -> None:
        res = self.result or (self.project.extra.get('tracking') or {}).get('result')
        dyn = getattr(self, 'dynamics', None) or (self.project.extra.get('tracking') or {}).get('dynamics')
        rows, self._event_index = [], []
        if res:
            for pi, p in enumerate(res['pairs']):
                for ev in p['events']:
                    rows.append([f'{p["date_a"]}→{p["date_b"]}', EVENT_TITLES.get(ev['type'], ev['type']),
                                 CLASS_TITLES.get(ev.get('class'), ev.get('class')), ', '.join(map(str, ev.get('a', []))),
                                 ', '.join(map(str, ev.get('b', []))), float(ev.get('confidence', 0))])
                    self._event_index.append((pi, ev))
        _fill(self.events, rows)
        series: dict[str, list[tuple[float, float]]] = {}
        for r in dyn or []:
            d = parse_date(str(r['date']))
            if d is not None:
                series.setdefault(CLASS_TITLES.get(r['class'], r['class']), []).append((d.year, float(r['area'])))
        self.chart.set_series(series, 'Суммарная площадь по классам (ед. CRS² или пикс²)')

    def confirm(self) -> None:
        r = self.events.currentRow()
        if self.result is None or not (0 <= r < len(self._event_index)):
            QMessageBox.information(self, 'Трекинг', 'Выберите неоднозначное событие в таблице.')
            return
        pi, ev = self._event_index[r]
        if ev['type'] != 'ambiguous' or not ev.get('candidates'):
            QMessageBox.information(self, 'Трекинг', 'Подтверждать можно только неоднозначные связи.')
            return
        cand = max(ev['candidates'], key=lambda c: c.get('iou', 0))
        from ..tracking import confirm_link
        self.result = confirm_link(self.result, pi, cand['a'], cand['b'])
        self.project.extra['tracking'] = {'result': self.result, 'dynamics': getattr(self, 'dynamics', [])}
        self.project.dirty = True
        self.changed.emit()
        self.log.emit('info', f'Связь подтверждена вручную: {cand["a"]} → {cand["b"]}')
        self._render_events()

    def forecast(self) -> None:
        dyn = getattr(self, 'dynamics', None) or (self.project.extra.get('tracking') or {}).get('dynamics') or []
        from ..forecast import ForecastRefusal, forecast_series
        by_cls: dict[str, list] = {}
        for r in dyn:
            by_cls.setdefault(r['class'], []).append((str(r['date']), float(r['area'])))
        if not by_cls:
            QMessageBox.information(self, 'Прогноз', 'Сначала выполните трекинг: нужен ряд значений по эпохам.')
            return
        msgs = []
        for cls, pts in by_cls.items():
            pts.sort()
            try:
                fc = forecast_series([d for d, _ in pts], [v for _, v in pts], horizon=1)
                msgs.append(f'{CLASS_TITLES.get(cls, cls)}: прогноз {fc}')
            except ForecastRefusal as exc:
                msgs.append(f'{CLASS_TITLES.get(cls, cls)}: прогноз не строится — {exc}')
        text = '\n'.join(msgs)
        self.log.emit('info', 'Прогноз (эксперимент): ' + text.replace('\n', '; ')[:300])
        QMessageBox.information(self, 'Прогноз (экспериментальный режим)',
                                text[:3000] + '\n\nКорреляция не доказывает причинность.')


# ------------------------------------------------------------------------------------------------
class StatsStudio(QWidget):
    """Статистика по ROI и кластеры областей изменений последнего анализа."""

    log = Signal(str, str)

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project
        self.rows: list[dict] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        top = QHBoxLayout()
        self.calc = QPushButton('Рассчитать статистику')
        self.calc.setProperty('primary', True)
        self.calc.clicked.connect(self.compute)
        self.eps = QDoubleSpinBox()
        self.eps.setRange(1, 1e6)
        self.eps.setValue(60)
        self.mins = QSpinBox()
        self.mins.setRange(1, 1000)
        self.mins.setValue(2)
        b_csv, b_gj = QPushButton('Экспорт CSV…'), QPushButton('Экспорт GeoJSON центроидов…')
        b_csv.clicked.connect(self.export_csv)
        b_gj.clicked.connect(self.export_geojson)
        for w in (self.calc, QLabel('DBSCAN eps, пикс.'), self.eps, QLabel('min_samples'), self.mins, b_csv, b_gj):
            top.addWidget(w)
        top.addStretch(1)
        lay.addLayout(top)
        lay.addWidget(_head('Области интереса (знаменатель — валидная площадь ROI без NoData)'))
        self.table = _table(['ROI', 'Знаменатель', 'Изменено', 'Доля', 'Площадь', 'Единицы', 'Объектов',
                             'Плотность', 'Предупреждения'])
        lay.addWidget(self.table, 2)
        lay.addWidget(_head('Кластеры областей изменений (DBSCAN, seed фиксирован)'))
        self.clusters = _table(['Кластер', 'Областей', 'Центр X', 'Центр Y'])
        lay.addWidget(self.clusters, 1)
        self.status = _muted('Нужен результат анализа (Анализ → Выполнить анализ).')
        lay.addWidget(self.status)

    def set_project(self, project: Project) -> None:
        self.project = project
        self.rows = []
        _fill(self.table, [])
        _fill(self.clusters, [])

    def compute(self) -> None:
        from ..statistics import dbscan, roi_statistics
        res = self.project.last_result
        if res is None:
            QMessageBox.information(self, 'Статистика', 'Нет результата анализа: выполните сравнение карт.')
            return
        rois = [('Вся область перекрытия', None)] + [
            (a.get('text') or f'ROI {a["id"]}', [float(v) for v in a['rect']])
            for a in self.project.annotations if a.get('kind') == 'roi']
        self.rows = []
        for name, roi in rois:
            st = roi_statistics(res.changes, res.overlap, roi, res.georef)
            st['roi'] = name
            self.rows.append(st)
        _fill(self.table, [[r['roi'], r.get('denominator_pixels', r.get('valid_pixels')), r.get('mask_pixels'),
                            r.get('fraction'), r.get('area'), r.get('units'), r.get('objects'),
                            r.get('density'), '; '.join(r.get('warnings', []))] for r in self.rows])
        cents = np.array([reg['centroid_px'] for reg in res.regions]) if res.regions else np.zeros((0, 2))
        rows = []
        if len(cents):
            cl = dbscan(cents, self.eps.value(), self.mins.value(), seed=0)
            labels = np.asarray(cl['labels'])
            for k in sorted(set(labels.tolist())):
                pts = cents[labels == k]
                rows.append(['шум' if k < 0 else k, len(pts), float(pts[:, 0].mean()), float(pts[:, 1].mean())])
        _fill(self.clusters, rows)
        self.status.setText(f'Рассчитано по запуску с порогом {res.params.threshold:g}; областей изменений: '
                            f'{len(res.regions)}. Пиксельные различия — не подтверждённые изменения местности.')
        self.log.emit('info', f'Статистика: ROI {len(self.rows)}, кластеров {len(rows)}')

    def export_csv(self) -> None:
        if not self.rows:
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Экспорт статистики', 'statistics.csv', 'CSV (*.csv)')
        if path:
            from ..statistics import export_statistics_csv
            flat = [{k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
                     for k, v in r.items()} for r in self.rows]
            export_statistics_csv(flat, path)
            self.log.emit('info', f'Статистика сохранена: {Path(path).name}')

    def export_geojson(self) -> None:
        res = self.project.last_result
        if res is None or not res.regions:
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Экспорт центроидов', 'regions.geojson', 'GeoJSON (*.geojson)')
        if path:
            from ..statistics import export_points_geojson
            pts = [r['centroid_px'] for r in res.regions]
            if res.georef is not None:
                pts = res.georef.pixel_to_xy(pts).tolist()
            export_points_geojson(pts, path, [{'id': r['id'], 'pixels': r['pixels']} for r in res.regions],
                                  crs=res.georef.crs if res.georef is not None else None)
            self.log.emit('info', f'Центроиды сохранены: {Path(path).name}')


# ------------------------------------------------------------------------------------------------
def _pair_memory_estimate(pair: dict) -> int:
    """Грубая оценка памяти пары: ~12 байт на пиксель на два растра (RGB, маски, промежуточные массивы)."""
    from PIL import Image
    total = 0
    for key in ('reference', 'moving'):
        try:
            with Image.open(pair[key]) as im:
                total += im.width * im.height * 12
        except Exception:  # noqa: BLE001 — неизвестный формат: оценка по размеру файла
            try:
                total += Path(pair[key]).stat().st_size * 8
            except OSError:
                pass
    return total


class BatchStudio(QWidget):
    """Пакетная обработка пар карт: очередь, индивидуальный прогресс, отмена, повтор ошибок."""

    log = Signal(str, str)

    def __init__(self) -> None:
        super().__init__()
        self.pairs: list[dict] = []
        self.batch = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        top = QHBoxLayout()
        b_add, b_run, b_cancel, b_retry, b_clear = (QPushButton('Добавить пару…'), QPushButton('Запустить пакет'),
                                                    QPushButton('Отменить'), QPushButton('Повторить ошибки'),
                                                    QPushButton('Очистить'))
        b_run.setProperty('primary', True)
        b_add.clicked.connect(self.add_pair)
        b_run.clicked.connect(self.run)
        b_cancel.clicked.connect(self.cancel)
        b_retry.clicked.connect(self.retry)
        b_clear.clicked.connect(self.clear)
        self.method = QComboBox()
        from ..analysis import METHODS
        for m in METHODS:
            self.method.addItem(m, m)
        for w in (b_add, QLabel('Метод'), self.method, b_run, b_cancel, b_retry, b_clear):
            top.addWidget(w)
        top.addStretch(1)
        lay.addLayout(top)
        self.table = _table(['Имя', 'Эталон', 'Совмещаемая', 'Состояние', 'Прогресс', 'Ошибка'])
        lay.addWidget(self.table, 1)
        self.status = _muted('Каждая пара анализируется независимо; ошибка одной пары не останавливает пакет. '
                             'Регистрация пар — тождественная (по углам), если точки не заданы.')
        lay.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self._poll)
        self.out_dir: Path | None = None

    def add_pair(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, 'Выберите эталон и совмещаемую карту (2 файла)', '',
                                                'Растры (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)')
        if len(files) != 2:
            if files:
                QMessageBox.information(self, 'Пакет', 'Выберите ровно два файла: эталон и совмещаемую карту.')
            return
        self.pairs.append({'name': f'pair_{len(self.pairs) + 1:02d}', 'reference': files[0], 'moving': files[1]})
        self._render()

    def clear(self) -> None:
        self.pairs, self.batch = [], None
        self._render()

    def _render(self) -> None:
        items = {it.name: it for it in self.batch.items} if self.batch else {}
        rows = []
        for p in self.pairs:
            it = items.get(p['name'])
            sm = it.summary() if it else {}
            rows.append([p['name'], Path(p['reference']).name, Path(p['moving']).name,
                         sm.get('state', 'не запущено'), f'{sm.get("progress", 0) * 100:.0f}%', sm.get('error', '')])
        _fill(self.table, rows)

    def run(self) -> None:
        if not self.pairs:
            QMessageBox.information(self, 'Пакет', 'Добавьте хотя бы одну пару карт.')
            return
        out = QFileDialog.getExistingDirectory(self, 'Каталог результатов пакета')
        if not out:
            return
        self.out_dir = Path(out)
        from ..analysis import AnalysisParams
        from ..batch import Batch, pair_func
        params = AnalysisParams(method=self.method.currentData())
        # Лимит памяти из настроек (ГиБ) ограничивает одновременные задачи пакета
        from PySide6.QtCore import QSettings
        limit_gib = float(QSettings('Cartalyze', 'Cartalyze').value('memory_limit_gib', 4.0))
        self.batch = Batch('Пакет из интерфейса', max_parallel=2, memory_budget=int(max(0.5, limit_gib) * 2**30))
        for p in self.pairs:
            self.batch.add(p['name'], pair_func(p, params, self.out_dir), 'pair', _pair_memory_estimate(p))
        self.batch.start()
        self.timer.start()
        self.log.emit('info', f'Пакет запущен: пар {len(self.pairs)}')

    def _poll(self) -> None:
        self._render()
        if self.batch is not None and all(it.job is not None and it.state in ('succeeded', 'failed', 'cancelled')
                                          for it in self.batch.items):
            self.timer.stop()
            s = self.batch.save_summary(self.out_dir / 'batch_summary.json') if self.out_dir else None
            c = self.batch.summary()['counts']
            self.status.setText(f'Пакет завершён: успешно {c["succeeded"]}, ошибок {c["failed"]}, '
                                f'отменено {c["cancelled"]}. Сводка: {s.name if s else "—"}')
            self.log.emit('info', self.status.text())

    def cancel(self) -> None:
        if self.batch is not None:
            self.batch.cancel()

    def retry(self) -> None:
        if self.batch is not None:
            self.batch.retry_failed()
            self.timer.start()


# ------------------------------------------------------------------------------------------------
class SourceCatalogDialog(QDialog):
    """Каталог источников: размер, CRS, extent, NoData, дата, атрибуты, ошибки (только чтение)."""

    def __init__(self, project: Project, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle('Каталог источников')
        self.resize(980, 420)
        from ..io_adapters import describe_source
        lay = QVBoxLayout(self)
        t = _table(['Слой', 'Тип', 'Размер, байт', 'CRS', 'Extent', 'NoData', 'Дата файла', 'Атрибуты / объекты',
                    'Ошибки'])
        rows = []
        for x in project.layers:
            d = describe_source(x.path)
            ext = d.get('extent')
            rows.append([x.name, d.get('type'), d.get('size'), d.get('crs') or 'не задана',
                         ', '.join(f'{v:.6g}' for v in ext) if ext else '—', d.get('nodata'),
                         d.get('modified') or d.get('date'), ', '.join(d.get('attributes') or [])
                         or d.get('features') or '', '; '.join(d.get('errors') or [])])
        _fill(t, rows)
        lay.addWidget(t)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class TileSourceDialog(QDialog):
    """Сетевая карта (XYZ/WMS/WMTS): атрибуция и лицензия обязательны; сеть не обязательна для работы."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle('Сетевая карта')
        self.resize(620, 360)
        lay = QFormLayout(self)
        self.kind = QComboBox()
        for k in ('xyz', 'wms', 'wmts'):
            self.kind.addItem(k.upper(), k)
        self.url = QLineEdit('http://127.0.0.1:8080/{z}/{x}/{y}.png')
        self.layer = QLineEdit('')
        self.attr = QLineEdit('')
        self.license = QLineEdit('')
        self.bbox = QLineEdit('37.60, 55.74, 37.64, 55.76')
        self.zoom = QSpinBox()
        self.zoom.setRange(0, 19)
        self.zoom.setValue(14)
        self.cache = QCheckBox('Кэш разрешён условиями источника')
        lay.addRow('Тип', self.kind)
        lay.addRow('URL / шаблон', self.url)
        lay.addRow('Слой (WMS/WMTS)', self.layer)
        lay.addRow('Атрибуция *', self.attr)
        lay.addRow('Лицензия / условия *', self.license)
        lay.addRow('Охват lon/lat (W,S,E,N)', self.bbox)
        lay.addRow('Масштаб (zoom)', self.zoom)
        lay.addRow('', self.cache)
        lay.addRow(_muted('Платные и закрытые источники не поддерживаются. При отсутствии сети показывается ошибка, '
                          'остальные функции работают.'))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)

    def values(self) -> dict:
        bbox = [float(v) for v in self.bbox.text().replace(';', ',').split(',')]
        return {'kind': self.kind.currentData(), 'url': self.url.text().strip(), 'layer': self.layer.text().strip(),
                'attribution': self.attr.text().strip(), 'license': self.license.text().strip(), 'bbox': bbox,
                'zoom': self.zoom.value(), 'cache': self.cache.isChecked()}
