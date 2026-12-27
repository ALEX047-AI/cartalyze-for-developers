"""Рабочие пространства Cartalyze 2.0: Объекты, Эпохи, Статистика, Пакет, каталог источников, сетевые карты.

Вычисления выполняются в TaskThread (вне GUI-потока) функциями ядра; страницы только показывают результат.
"""
from __future__ import annotations

import json
import time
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
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..i18n import N_, decimal_sep, num, tr
from ..io_raster import RasterData, to_rgb_u8
from ..project import Project, ProjectError, parse_date
from .layouts import PageScroll, ResponsiveRow, adaptive_form, enable_header_tips, responsive_row, set_available
from .workers import TaskThread

CLASS_TITLES = {'building': N_('Здания'), 'road': N_('Дороги'), 'water': N_('Вода'), 'forest': N_('Лес')}
# короткие названия методов распознавания (ключи — semantics.METHODS)
METHOD_TITLES = {'cv-pipeline': N_('Конвейер CV'), 'heuristic-color': N_('Эвристика HSV'),
                 'cv-examples': N_('Обучен на ваших примерах')}
CLASS_COLORS = {'building': (219, 98, 104), 'road': (229, 173, 84), 'water': (91, 143, 214), 'forest': (99, 184, 122)}
EDIT_TITLES = {'change_class': N_('смена класса'), 'edit_geometry': N_('правка геометрии'), 'add': N_('добавление'),
               'delete': N_('удаление'), 'accept': N_('принят'), 'reject': N_('отклонён'), 'merge': N_('слияние'), 'split': N_('разделение')}
EVENT_TITLES = {'unchanged': N_('без изменений'), 'appeared': N_('появление'), 'disappeared': N_('исчезновение'), 'area_changed': N_('изменение площади'),
                'geometry_changed': N_('изменение геометрии'), 'moved': N_('смещение'), 'split': N_('разделение'),
                'merge': N_('слияние'), 'ambiguous': N_('неоднозначно'), 'confirmed_link': N_('подтверждено вручную')}


def _dec(v, digits: int = 2) -> str:
    """Дробное число с десятичной запятой; None -> «—»."""
    return '—' if v is None else num(float(v), digits)


def rgb_to_pixmap(rgb: np.ndarray) -> QPixmap:
    a = np.ascontiguousarray(rgb[..., :3].astype(np.uint8))
    h, w = a.shape[:2]
    img = QImage(a.data, w, h, 3 * w, QImage.Format.Format_RGB888)
    return QPixmap.fromImage(img.copy())


def _head(text: str) -> QLabel:
    lab = QLabel(text.upper())
    lab.setObjectName('panelhead')
    lab.setWordWrap(True)          # длинный заголовок раздела переносится, а не раздвигает узкую страницу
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
    # столбцы по содержимому, остаток ширины — последнему; не помещается — горизонтальная прокрутка
    # (а не «20.…» без подсказки при 125–200 % и узком окне)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    return t


def _fill(t: QTableWidget, rows: list[list]) -> None:
    t.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if isinstance(v, float):
                v = f'{v:.4g}'
            item = QTableWidgetItem('—' if v is None else str(v))
            item.setToolTip(item.text())             # полный текст, если столбец всё же сузили вручную
            t.setItem(r, c, item)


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
        return tr('{v:.3g} млн', v=v / 1e6)
    if a >= 1e4:
        return tr('{v:.3g} тыс.', v=v / 1e3)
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
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, tr('График появится после расчёта динамики'))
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
    """Семантика и редактор разметки: распознавание объектов (конвейер CV или эвристика), правки отдельно."""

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
        ll.addWidget(_head(tr('Распознавание объектов')))
        self.layer = QComboBox()
        from ..semantics import DEFAULT_METHOD, METHOD_DESCRIPTIONS, METHODS
        self.method = QComboBox()
        for key in METHODS:
            self.method.addItem(tr(METHOD_TITLES.get(key, key)), key)
            self.method.setItemData(self.method.count() - 1, tr(METHODS[key]), Qt.ItemDataRole.ToolTipRole)
        self.method.setCurrentIndex(max(0, self.method.findData(DEFAULT_METHOD)))
        self._method_desc = METHOD_DESCRIPTIONS
        form = adaptive_form()
        form.addRow(tr('Растровый слой'), self.layer)
        form.addRow(tr('Метод'), self.method)
        self.class_boxes = {}
        for k, t in CLASS_TITLES.items():
            cb = QCheckBox(tr(t))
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
        form.addRow(tr('Мин. confidence'), self.conf)
        form.addRow(tr('Мин. площадь, пикс.'), self.min_px)
        ll.addLayout(form)
        self.run_btn = QPushButton(tr('Распознать'))
        self.run_btn.setProperty('primary', True)
        self.run_btn.clicked.connect(self.run)
        self.cancel_btn = QPushButton(tr('Отмена'))
        self.cancel_btn.clicked.connect(self.cancel)
        set_available(self.cancel_btn, False, tr('Распознавание не выполняется'))
        ll.addLayout(_row(self.run_btn, self.cancel_btn))
        # крупный лист обрабатывается минутами: индикатор занятости и время, ядро не сообщает долю выполнения
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        ll.addWidget(self.progress)
        self._busy_timer = QTimer(self)
        self._busy_timer.setInterval(1000)
        self._busy_timer.timeout.connect(self._tick)
        self.method_note = _muted('')
        ll.addWidget(self.method_note)
        self.method.currentIndexChanged.connect(self._method_changed)
        self._method_changed()
        self.accuracy = _muted(tr('Точность не измерена: выполните распознавание.'))
        self.accuracy.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        ll.addWidget(self.accuracy)
        ll.addWidget(_head(tr('Редактор')))
        self.new_class = QComboBox()
        for k, t in CLASS_TITLES.items():
            self.new_class.addItem(tr(t), k)
        b_cls = QPushButton(tr('Сменить класс'))
        b_cls.clicked.connect(lambda: self._edit('change_class'))
        ll.addLayout(_row(self.new_class, b_cls))
        b_acc, b_rej, b_del = QPushButton(tr('Принять')), QPushButton(tr('Отклонить')), QPushButton(tr('Удалить'))
        b_acc.clicked.connect(lambda: self._edit('accept'))
        b_rej.clicked.connect(lambda: self._edit('reject'))
        b_del.clicked.connect(lambda: self._edit('delete'))
        ll.addLayout(_row(b_acc, b_rej, b_del))
        self.b_merge = QPushButton(tr('Слить выбранные'))
        self.b_merge.setToolTip(tr('Объединить выделенные объекты одного класса (shapely union); отменяется'))
        self.b_merge.clicked.connect(self.merge_selected)
        self.b_split_parts = QPushButton(tr('На части'))
        self.b_split_parts.setToolTip(tr('Разделить многочастный объект на связные части; отменяется'))
        self.b_split_parts.clicked.connect(lambda: self.split_selected(False))
        self.b_split_half = QPushButton(tr('Пополам'))
        self.b_split_half.setToolTip(tr('Разрезать объект линией через центр поперёк длинной оси; отменяется'))
        self.b_split_half.clicked.connect(lambda: self.split_selected(True))
        ll.addLayout(_row(self.b_merge, self.b_split_parts, self.b_split_half))
        self.b_undo, self.b_redo = QPushButton(tr('Отменить правку')), QPushButton(tr('Повторить'))
        self.b_undo.clicked.connect(self.undo)
        self.b_redo.clicked.connect(self.redo)
        ll.addLayout(_row(self.b_undo, self.b_redo))
        ll.addWidget(_head(tr('Обучение на ваших правках')))
        ll.addWidget(_muted(tr('Исправьте класс неверных объектов, отклоните ложные (например, горизонтали, '
                               'принятые за дороги) и примите верные. Затем дообучите: правки станут примерами '
                               'для этой карты, и слой будет распознан заново. Примеры накапливаются.')))
        self.b_learn = QPushButton(tr('Дообучить по моим правкам'))
        self.b_learn.clicked.connect(self.learn_from_edits)
        self.b_forget = QPushButton(tr('Сбросить примеры'))
        self.b_forget.clicked.connect(self.forget_examples)
        ll.addLayout(_row(self.b_learn, self.b_forget))
        self.examples_note = _muted('')
        ll.addWidget(self.examples_note)
        b_ep, b_ec = QPushButton(tr('Экспорт предсказания…')), QPushButton(tr('Экспорт исправленного…'))
        b_ep.clicked.connect(lambda: self.export('prediction'))
        b_ec.clicked.connect(lambda: self.export('corrected'))
        ll.addLayout(_row(b_ep, b_ec))
        ll.addWidget(_head(tr('История правок')))
        self.history = QListWidget()
        ll.addWidget(self.history, 1)
        self.status = _muted(tr('Выберите растровый слой и запустите распознавание.'))
        ll.addWidget(self.status)

        right = QSplitter(Qt.Orientation.Vertical)
        self.preview = ImagePane(tr('Предпросмотр появится после распознавания'))
        right.addWidget(self.preview)
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addWidget(_head(tr('Объекты (итоговый слой = предсказание + правки)')))
        self.table = _table(['ID', tr('Класс'), tr('Площадь, пикс.'), 'Confidence', tr('Статус'), tr('Источник')])
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.itemSelectionChanged.connect(self._draw)
        bl.addWidget(self.table)
        right.addWidget(box)
        split = QSplitter()
        left.setMinimumWidth(270)
        self.left_scroll = PageScroll(left)          # при 125–200 % и 768 строках — прокрутка, а не наложение
        self.left_scroll.setMaximumWidth(380)
        split.addWidget(self.left_scroll)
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
                self.log.emit('warn', tr('Слой правок не восстановлен: {error}', error=exc))
                self.editor = None
        self.refresh_table()
        self.update_accuracy()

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
            QMessageBox.warning(self, tr('Объекты'), str(exc))
            return
        if self.rgb is None:
            QMessageBox.information(self, tr('Объекты'), tr('Выберите растровый слой.'))
            return
        rgb, minpx, method = self.rgb, self.min_px.value(), self.method.currentData()

        def job(token, progress):
            from ..semantics import detect_objects
            progress(0.0, tr('Распознавание'))
            return detect_objects(rgb, None, minpx, method=method)
        self.thread = TaskThread(job, self)
        self.thread.succeeded.connect(self._done)
        self.thread.failed.connect(lambda m: self._ended(tr('Ошибка: {message}', message=m)))
        self.thread.cancelled.connect(lambda: self._ended(tr('Распознавание отменено, результат отброшен.')))
        self._running_method = method
        self._started = time.monotonic()
        self._set_running(True)
        self.status.setText(tr('Распознавание выполняется: {method}…', method=self.method.currentText()))
        self.log.emit('info', tr('Распознавание запущено: {method}, {width}×{height} пикс.',
                                 method=self.method.currentText(), width=rgb.shape[1], height=rgb.shape[0]))
        self.thread.start()

    def cancel(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            self.thread.cancel()
            self.status.setText(tr('Отмена: результат текущего распознавания будет отброшен…'))

    def _method_changed(self) -> None:
        key = self.method.currentData()
        desc = tr(self._method_desc.get(key, ''))
        self.method_note.setText(tr('Метод — {desc}', desc=desc[0].lower() + desc[1:]) if desc else '')
        self.method.setToolTip(desc)

    def _tick(self) -> None:
        sec = int(time.monotonic() - getattr(self, '_started', time.monotonic()))
        self.status.setText(tr('Распознавание выполняется: {method} · {minutes}:{seconds:02d}',
                               method=tr(METHOD_TITLES.get(self._running_method, self._running_method)),
                               minutes=sec // 60, seconds=sec % 60))

    def _set_running(self, running: bool) -> None:
        set_available(self.run_btn, not running, tr('Распознавание уже выполняется'))
        set_available(self.cancel_btn, running, tr('Распознавание не выполняется'))
        self.method.setEnabled(not running)
        self.progress.setVisible(running)
        if running:
            self._busy_timer.start()
        else:
            self._busy_timer.stop()

    def _ended(self, text: str) -> None:
        self._set_running(False)
        self.status.setText(text)

    def _done(self, objects: list) -> None:
        from ..editing import AnnotationEditor
        from ..semantics import METHODS
        self._set_running(False)
        method = (objects[0].get('method') if objects else None) or getattr(self, '_running_method', '')
        title = tr(METHOD_TITLES.get(method, method))
        self.editor = AnnotationEditor(objects, source=method, layer_id=None)
        self._persist()
        self.status.setText(tr('Найдено объектов: {n} ({title}). Правки хранятся отдельно.', n=len(objects), title=title))
        self.status.setToolTip(tr(METHODS.get(method, '')))
        self.log.emit('info', tr('Распознавание ({title}): объектов {n}', title=title, n=len(objects)))
        self.refresh_table()
        self.update_accuracy()

    # ---- измеренная точность ----------------------------------------------------
    def _truth_dir(self):
        return None if self.project.path is None else Path(self.project.path).parent / 'truth'

    def update_accuracy(self) -> dict | None:
        """Точность метода по эталонной разметке проекта (truth/<дата>_<класс>.png), если она есть.

        Оценивается исходное предсказание (не правки пользователя). Без эталона — честное «не измерена».
        """
        from ..semantics import evaluate_detection, summarize_evaluation, truth_masks
        self.accuracy_report = None
        if self.editor is None or self.rgb is None:
            self.accuracy.setText(tr('Точность не измерена: выполните распознавание.'))
            return None
        lid = self.layer.currentData()
        layer = next((x for x in self.project.layers if x.id == lid), None)
        folder = self._truth_dir()
        date = layer.date if layer is not None else ''
        if folder is None or not folder.is_dir() or not date:
            self.accuracy.setText(tr('Точность не измерена: в проекте нет эталонной разметки '
                                     '(папка truth/ с масками «<дата>_<класс>.png») для этого слоя.'))
            return None
        if (folder / f'transform_{date}.json').is_file():
            self.accuracy.setText(tr('Точность не измерена: эталон этого слоя задан в другой системе пикселей '
                                     '(скан с известным сдвигом/поворотом), прямое сравнение было бы некорректным.'))
            return None
        masks = truth_masks(folder, date, self.rgb.shape[:2])
        if not masks:
            self.accuracy.setText(tr('Точность не измерена: нет масок эталона для даты {date}.', date=date))
            return None
        report = evaluate_detection(self.editor.predictions, masks)
        self.accuracy_report = report
        summ = summarize_evaluation(report)
        lines = []
        for cls, r in report['classes'].items():
            iou, f1 = r['pixel'].get('iou'), r['object'].get('f1')
            lines.append(tr('{title}: IoU {iou}, F1 объектов {f1} ({predicted} предск. / {truth} эт.)',
                            title=tr(CLASS_TITLES.get(cls, cls)), iou=_dec(iou), f1=_dec(f1),
                            predicted=r['object']['predicted'], truth=r['object']['truth']))
        synthetic = bool((self.project.extra.get('demo') or {}).get('synthetic'))
        mean_iou = summ['mean_pixel_iou']
        if synthetic:
            head = tr('Измеренная точность (эталон truth/, {date}, синтетические данные демо — не валидация '
                      'на реальных картах): средний IoU {iou}', date=date, iou=_dec(mean_iou))
        else:
            head = tr('Измеренная точность (эталон truth/, {date}): средний IoU {iou}', date=date, iou=_dec(mean_iou))
        text = head + '\n' + '\n'.join(lines)
        self.accuracy.setText(text.replace('.', ',') if decimal_sep() == ',' else text)
        return report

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
            rows.append([o['id'], tr(CLASS_TITLES.get(o.get('class'), o.get('class'))), o.get('pixels'),
                         float(o.get('confidence', 1.0)), o.get('status'), o.get('origin')])
        _fill(self.table, rows)
        self.history.clear()
        if self.editor is not None:
            for e in self.editor.edits:
                self.history.addItem(f'{e.get("time", "")[:19]}  {tr(EDIT_TITLES.get(e["action"], e["action"]))} → {e["target"]}')
        self._sync_buttons()
        self._draw()

    def _selected(self) -> str | None:
        r = self.table.currentRow()
        return str(self._rows[r]['id']) if 0 <= r < len(getattr(self, '_rows', [])) else None

    def _selected_ids(self) -> list[str]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [str(self._rows[r]['id']) for r in rows if 0 <= r < len(getattr(self, '_rows', []))]

    def merge_selected(self) -> bool:
        ids = self._selected_ids()
        if self.editor is None or len(ids) < 2:
            QMessageBox.information(self, tr('Редактор'), tr('Выделите в таблице два или более объекта одного класса.'))
            return False
        try:
            e = self.editor.merge(ids)
        except Exception as exc:  # noqa: BLE001 — EditError и ошибки геометрии показываются пользователю
            QMessageBox.warning(self, tr('Редактор'), str(exc))
            return False
        self._persist()
        self.refresh_table()
        self.log.emit('info', tr('Объекты слиты: {ids} → {target}', ids=', '.join(ids), target=e['target']))
        return True

    def split_selected(self, by_line: bool) -> bool:
        from ..editing import bisect_line
        oid = self._selected()
        if self.editor is None or oid is None:
            QMessageBox.information(self, tr('Редактор'), tr('Выберите объект в таблице.'))
            return False
        try:
            obj = next(o for o in self.editor.effective_objects(include_rejected=True) if str(o['id']) == oid)
            e = self.editor.split(oid, bisect_line(obj['geometry']) if by_line else None)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, tr('Редактор'), str(exc))
            return False
        self._persist()
        self.refresh_table()
        self.log.emit('info', tr('Объект {oid} разделён на {n} части', oid=oid, n=len(e['data']['parts'])))
        return True

    def _edit(self, action: str) -> None:
        oid = self._selected()
        if self.editor is None or oid is None:
            QMessageBox.information(self, tr('Редактор'), tr('Выберите объект в таблице.'))
            return
        try:
            if action == 'change_class':
                self.editor.change_class(oid, self.new_class.currentData())
            else:
                getattr(self.editor, action)(oid)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, tr('Редактор'), str(exc))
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
        no_ed = tr('Сначала выполните распознавание объектов')
        set_available(self.b_undo, bool(self.editor and self.editor.can_undo),
                      no_ed if self.editor is None else tr('Нет правок для отмены'))
        set_available(self.b_redo, bool(self.editor and self.editor.can_redo),
                      no_ed if self.editor is None else tr('Нет отменённых правок'))
        for b in (self.b_merge, self.b_split_parts, self.b_split_half):
            set_available(b, self.editor is not None, no_ed)
        reviewed = self._reviewed_count()
        set_available(self.b_learn, reviewed > 0, no_ed if self.editor is None else
                      tr('Нет проверенных объектов: примите, исправьте или отклоните хотя бы несколько'))
        stored = len(self._stored_examples())
        set_available(self.b_forget, stored > 0, tr('Примеров нет'))
        self.examples_note.setText(tr('Проверено объектов: {reviewed}; накоплено примеров: {stored}.',
                                      reviewed=reviewed, stored=stored))

    # ---- обучение на правках (cv-examples) ---------------------------------------
    def _reviewed_count(self) -> int:
        if self.editor is None:
            return 0
        from ..cv_examples import REVIEWED
        return sum(1 for o in self.editor.effective_objects(include_rejected=True)
                   if o.get('status') in REVIEWED or o.get('status') == 'rejected')

    def _stored_examples(self) -> list:
        d = self.project.extra.get('cv_examples') or {}
        return list(d.get('points', [])) if d.get('raster_layer') == self.layer.currentData() else []

    def forget_examples(self) -> None:
        self.project.extra.pop('cv_examples', None)
        self.project.dirty = True
        self.changed.emit()
        self.log.emit('info', tr('Примеры для обучения сброшены'))
        self._sync_buttons()

    def learn_from_edits(self) -> bool:
        if self.thread is not None and self.thread.isRunning():
            return False
        if self.editor is None or self.rgb is None:
            return False
        from ..cv_examples import examples_from_objects
        new = examples_from_objects(self.editor.effective_objects(include_rejected=True), self.rgb.shape[:2])
        pts = self._stored_examples() + [list(p) for p in new]
        if len({c for *_, c in pts}) < 2:
            QMessageBox.information(self, tr('Обучение'), tr('Нужны примеры хотя бы двух классов: например, примите '
                                                         'верные дороги и отклоните ложные.'))
            return False
        self.project.extra['cv_examples'] = {'raster_layer': self.layer.currentData(), 'points': pts}
        self.project.dirty = True
        rgb, minpx = self.rgb, self.min_px.value()

        def job(token, progress):
            from ..cv_classify import detect
            from ..cv_examples import background, example_data, train
            progress(0.0, tr('Обучение'))
            X, y = example_data(rgb, [tuple(p) for p in pts])
            model = train(X, y, background())
            items = detect(rgb, None, minpx, model=model)
            for k, it in enumerate(items, 1):
                it['id'] = k
                it['method'] = 'cv-examples'
            return items
        self.thread = TaskThread(job, self)
        self.thread.succeeded.connect(self._done)
        self.thread.failed.connect(lambda m: self._ended(tr('Ошибка обучения: {message}', message=m)))
        self.thread.cancelled.connect(lambda: self._ended(tr('Обучение отменено.')))
        self._running_method = 'cv-examples'
        self._started = time.monotonic()
        self._set_running(True)
        self.status.setText(tr('Обучение на {n} примерах и распознавание…', n=len(pts)))
        self.log.emit('info', tr('Дообучение по правкам: примеров {n}', n=len(pts)))
        self.thread.start()
        return True

    def export(self, which: str) -> None:
        if self.editor is None:
            QMessageBox.information(self, tr('Экспорт'), tr('Нет данных: выполните распознавание.'))
            return
        path, _ = QFileDialog.getSaveFileName(self, tr('Экспорт объектов'), f'objects_{which}.geojson', 'GeoJSON (*.geojson)')
        if not path:
            return
        try:
            self.editor.export_geojson(path, which=which)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, tr('Экспорт'), str(exc))
            return
        self.log.emit('info', tr('Экспорт объектов ({which}): {name}', which=which, name=Path(path).name))

    def _draw(self) -> None:
        if self.rgb is None:
            self.preview.set_rgb(None)
            return
        import cv2
        img = self.rgb.copy()
        sel = set(self._selected_ids())
        for o in getattr(self, '_rows', []):
            try:
                g = o['geometry']
                polys = [g['coordinates']] if g['type'] == 'Polygon' else g['coordinates']
                rings = [np.round(np.array(pl[0])).astype(np.int32) for pl in polys]
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            col = CLASS_COLORS.get(o.get('class'), (255, 255, 255))
            if o.get('status') == 'rejected':
                col = (128, 128, 128)
            cv2.polylines(img, rings, True, (0, 255, 255) if str(o['id']) in sel else col,
                          3 if str(o['id']) in sel else 2)
            cl = o.get('centerline')                 # осевые линии дорог (cv-pipeline) — тонкой белой линией
            if isinstance(cl, dict) and o.get('status') != 'rejected':
                try:
                    lines = [cl['coordinates']] if cl['type'] == 'LineString' else cl['coordinates']
                    pts = [np.round(np.array(ln)).astype(np.int32) for ln in lines if len(ln) >= 2]
                except (KeyError, TypeError, ValueError):
                    pts = []
                if pts:
                    cv2.polylines(img, pts, False, (255, 255, 255), 1)
        self.preview.set_rgb(img)


def _row(*widgets) -> ResponsiveRow:
    """Ряд кнопок с переносом при нехватке ширины (масштаб 125–200 %)."""
    return responsive_row(*widgets)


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
        ll.addWidget(_head(tr('Эпохи проекта')))
        self.table = _table([tr('Дата'), tr('Слой'), tr('Тип'), tr('Источник')])
        self.table.itemSelectionChanged.connect(self._show_selected)
        ll.addWidget(self.table, 1)
        self.a, self.b = QComboBox(), QComboBox()
        form = adaptive_form()
        form.addRow(tr('Эпоха A'), self.a)
        form.addRow(tr('Эпоха B'), self.b)
        ll.addLayout(form)
        b_swap, b_save = QPushButton('A ⇄ B'), QPushButton(tr('Сохранить пару A/B'))
        b_swap.clicked.connect(self.swap)
        b_save.clicked.connect(self.save_pair)
        ll.addLayout(_row(b_swap, b_save))
        self.play = QPushButton(tr('▶ Воспроизвести'))
        self.play.setCheckable(True)
        self.play.toggled.connect(self.toggle_play)
        ll.addWidget(self.play)
        ll.addWidget(_head(tr('Трекинг объектов')))
        self.iou = QDoubleSpinBox()
        self.iou.setRange(0.05, 1.0)
        self.iou.setSingleStep(0.05)
        self.iou.setValue(0.3)
        self.dist = QDoubleSpinBox()
        self.dist.setRange(0, 1e6)
        self.dist.setValue(30.0)
        f2 = adaptive_form()
        f2.addRow(tr('Порог IoU'), self.iou)
        f2.addRow(tr('Макс. смещение (ед. CRS)'), self.dist)
        ll.addLayout(f2)
        self.track_btn = QPushButton(tr('Отследить объекты по эпохам'))
        self.track_btn.setProperty('primary', True)
        self.track_btn.clicked.connect(self.track)
        ll.addWidget(self.track_btn)
        self.confirm_btn = QPushButton(tr('Подтвердить связь'))
        self.confirm_btn.setToolTip(tr('Подтвердить выбранную в таблице событий неоднозначную связь объектов'))
        self.confirm_btn.clicked.connect(self.confirm)
        ll.addWidget(self.confirm_btn)
        self.fc_btn = QPushButton(tr('Прогноз площади (эксперимент.)'))
        self.fc_btn.clicked.connect(self.forecast)
        ll.addWidget(self.fc_btn)
        ll.addWidget(_head(tr('Историческая реконструкция')))
        self.recon_year = QSpinBox()
        self.recon_year.setRange(1, 2200)
        self.recon_year.setValue(1960)
        self.recon_btn = QPushButton(tr('Реконструировать'))
        self.recon_btn.clicked.connect(self.reconstruct_clicked)
        ll.addLayout(_row(QLabel(tr('Год')), self.recon_year, self.recon_btn))
        self.recon_save = QPushButton(tr('Сохранить слоем…'))
        set_available(self.recon_save, False, tr('Сначала выполните реконструкцию на выбранный год'))
        self.recon_save.clicked.connect(self.save_reconstruction_clicked)
        ll.addWidget(self.recon_save)
        self.status = _muted(tr('Источники объектов: векторные слои с датой (атрибут class). '
                                'Без векторов объекты выделяются распознаванием из растров эпох (метод по умолчанию — конвейер CV).'))
        ll.addWidget(self.status)
        right = QSplitter(Qt.Orientation.Vertical)
        self.preview = ImagePane(tr('Выберите растровую эпоху'))
        right.addWidget(self.preview)
        ev = QWidget()
        el = QVBoxLayout(ev)
        el.setContentsMargins(0, 0, 0, 0)
        el.addWidget(_head(tr('События между эпохами')))
        self.events = _table([tr('Пара'), tr('Событие'), tr('Класс'), tr('Объекты A'), tr('Объекты B'), 'Confidence'])
        el.addWidget(self.events)
        right.addWidget(ev)
        self.chart = LineChart()
        right.addWidget(self.chart)
        from PySide6.QtWidgets import QTabWidget
        self.out_tabs = QTabWidget()
        self.fc_table = _table([tr('Класс'), tr('Модель'), tr('Год'), tr('Прогноз'), tr('Интервал (95 %)'), 'MAE holdout', tr('Статус')])
        self.recon_table = _table([tr('Объект'), tr('Класс'), tr('Статус'), tr('Доверие'), tr('Эпоха-основание')])
        self.recon_info = _muted(tr('Реконструкция не выполнялась.'))
        rbox = QWidget()
        rl = QVBoxLayout(rbox)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.recon_info)
        rl.addWidget(self.recon_table, 1)
        self.out_tabs.addTab(self.fc_table, tr('Прогноз'))
        self.out_tabs.addTab(rbox, tr('Реконструкция'))
        right.addWidget(self.out_tabs)
        self.recon: dict | None = None
        self.recon_thread: TaskThread | None = None
        split = QSplitter()
        left.setMinimumWidth(280)
        self.left_scroll = PageScroll(left)          # при 125–200 % и 768 строках — прокрутка, а не наложение
        self.left_scroll.setMaximumWidth(400)
        split.addWidget(self.left_scroll)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

    def set_project(self, project: Project) -> None:
        self.project = project
        self.result = None
        self.recon = None
        set_available(self.recon_save, False, tr('Сначала выполните реконструкцию на выбранный год'))
        _fill(self.recon_table, [])
        self.recon_info.setText(tr('Реконструкция не выполнялась.'))
        self.refresh()
        self._render_saved_forecasts()

    def dated_layers(self):
        items = [x for x in self.project.layers if x.date and parse_date(x.date)]
        return sorted(items, key=lambda x: (parse_date(x.date), x.kind))

    def refresh(self) -> None:
        layers = self.dated_layers()
        _fill(self.table, [[x.date, x.name, tr('растр') if x.kind == 'raster' else tr('вектор'),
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
            QMessageBox.information(self, tr('Эпохи'), tr('Выберите две разные растровые эпохи.'))
            return
        self.project.set_epochs(a, b)
        self.changed.emit()
        self.log.emit('info', tr('Пара эпох сохранена: {a} → {b}', a=self.a.currentText(), b=self.b.currentText()))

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
        self.play.setText(tr('■ Остановить') if on else tr('▶ Воспроизвести'))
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
        self.status.setText(tr('Эпоха {date}: {name}', date=layer.date, name=layer.name))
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
            progress(0.1, tr('Подготовка эпох'))
            epochs = self._epochs_for_tracking()
            token.check()
            res = track_objects(epochs, iou_threshold=iou, max_distance=dist)
            return {'result': res, 'dynamics': dynamics_table(epochs), 'epochs': epochs}
        self.thread = TaskThread(job, self)
        self.thread.succeeded.connect(self._tracked)
        self.thread.failed.connect(lambda m: (self.status.setText(tr('Трекинг: {message}', message=m)), self.track_btn.setEnabled(True)))
        self.track_btn.setEnabled(False)
        self.status.setText(tr('Трекинг выполняется…'))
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
        self.status.setText(tr('Эпох: {epochs}, событий: {n}. CRS: {crs}', epochs=len(self.result['epochs']), n=n,
                               crs=self.result.get('crs') or tr('нет (пиксели)')))
        self.log.emit('info', tr('Трекинг: эпох {epochs}, событий {n}', epochs=len(self.result['epochs']), n=n))
        self._render_events()

    def _render_events(self) -> None:
        res = self.result or (self.project.extra.get('tracking') or {}).get('result')
        dyn = getattr(self, 'dynamics', None) or (self.project.extra.get('tracking') or {}).get('dynamics')
        rows, self._event_index = [], []
        if res:
            for pi, p in enumerate(res['pairs']):
                for ev in p['events']:
                    rows.append([f'{p["date_a"]}→{p["date_b"]}', tr(EVENT_TITLES.get(ev['type'], ev['type'])),
                                 tr(CLASS_TITLES.get(ev.get('class'), ev.get('class'))), ', '.join(map(str, ev.get('a', []))),
                                 ', '.join(map(str, ev.get('b', []))), float(ev.get('confidence', 0))])
                    self._event_index.append((pi, ev))
        _fill(self.events, rows)
        series: dict[str, list[tuple[float, float]]] = {}
        for r in dyn or []:
            d = parse_date(str(r['date']))
            if d is not None:
                series.setdefault(tr(CLASS_TITLES.get(r['class'], r['class'])), []).append((d.year, float(r['area'])))
        self.chart.set_series(series, tr('Суммарная площадь по классам (ед. CRS² или пикс²)'))

    def confirm(self) -> None:
        r = self.events.currentRow()
        if self.result is None or not (0 <= r < len(self._event_index)):
            QMessageBox.information(self, tr('Трекинг'), tr('Выберите неоднозначное событие в таблице.'))
            return
        pi, ev = self._event_index[r]
        if ev['type'] != 'ambiguous' or not ev.get('candidates'):
            QMessageBox.information(self, tr('Трекинг'), tr('Подтверждать можно только неоднозначные связи.'))
            return
        cand = max(ev['candidates'], key=lambda c: c.get('iou', 0))
        from ..tracking import confirm_link
        self.result = confirm_link(self.result, pi, cand['a'], cand['b'])
        self.project.extra['tracking'] = {'result': self.result, 'dynamics': getattr(self, 'dynamics', [])}
        self.project.dirty = True
        self.changed.emit()
        self.log.emit('info', tr('Связь подтверждена вручную: {a} → {b}', a=cand['a'], b=cand['b']))
        self._render_events()

    def forecast(self) -> list[dict]:
        """Экспериментальный прогноз площади по классам; результаты сохраняются в проект и показываются в таблице."""
        dyn = getattr(self, 'dynamics', None) or (self.project.extra.get('tracking') or {}).get('dynamics') or []
        from .. import forecast as fc_mod
        by_cls: dict[str, list] = {}
        for r in dyn:
            by_cls.setdefault(r['class'], []).append((str(r['date']), float(r['area'])))
        if not by_cls:
            QMessageBox.information(self, tr('Прогноз'), tr('Сначала выполните трекинг: нужен ряд значений по эпохам.'))
            return []
        rows, saved = [], 0
        can_save = hasattr(fc_mod, 'save_forecast')
        for cls, pts in by_cls.items():
            pts.sort()
            title = tr(CLASS_TITLES.get(cls, cls))
            try:
                fc = fc_mod.forecast_series([d for d, _ in pts], [v for _, v in pts], horizon=1)
            except fc_mod.ForecastRefusal as exc:
                rows.append({'class': title, 'model': '—', 't': None, 'value': None, 'low': None, 'high': None,
                             'mae': None, 'status': tr('не строится: {error}', error=exc)})
                continue
            status = tr('не сохранён (ядро не поддерживает)')
            if can_save:
                try:
                    fc_mod.save_forecast(self.project, fc, label=tr('Площадь: {title}', title=title), metric=f'area:{cls}')
                    saved += 1
                    status = tr('сохранён в проекте')
                except ValueError as exc:
                    status = tr('не сохранён: {error}', error=exc)
            for pt in fc['forecast']:
                rows.append({'class': title, 'model': fc['model'], 't': pt['t'], 'value': pt['value'], 'low': pt['low'],
                             'high': pt['high'], 'mae': fc['models'][fc['model']]['mae'], 'status': status})
        self._show_forecast_rows(rows)
        self.out_tabs.setCurrentIndex(0)
        if saved:
            self.changed.emit()
        self.log.emit('info', tr('Прогноз (эксперимент): классов {classes}, сохранено {saved}. '
                                 'Корреляция не доказывает причинность.', classes=len(by_cls), saved=saved))
        self.status.setText(tr('Прогноз экспериментальный: интервал — грубая оценка по ошибкам holdout; '
                               'корреляция не доказывает причинность.'))
        return rows

    def _show_forecast_rows(self, rows: list[dict]) -> None:
        from ..statistics import format_number
        _fill(self.fc_table, [[r['class'], r['model'], '—' if r['t'] is None else num(r['t'], 1),
                               format_number(r['value'], 0) if r['value'] is not None else '—',
                               f'{format_number(r["low"], 0)} … {format_number(r["high"], 0)}' if r['low'] is not None else '—',
                               format_number(r['mae'], 1) if r['mae'] is not None else '—', r['status']] for r in rows])

    def _render_saved_forecasts(self) -> None:
        from .. import forecast as fc_mod
        if not hasattr(fc_mod, 'list_forecasts'):
            return
        rows = []
        for rec in fc_mod.list_forecasts(self.project):
            mae = (rec.get('models') or {}).get(rec.get('model'), {}).get('mae')
            for pt in rec.get('forecast', []):
                rows.append({'class': rec.get('label') or rec.get('metric') or '—', 'model': rec.get('model') or '—',
                             't': pt['t'], 'value': pt['value'], 'low': pt['low'], 'high': pt['high'], 'mae': mae,
                             'status': tr('сохранён {date}', date=str(rec.get('saved', '')).replace('T', ' '))})
        self._show_forecast_rows(rows)

    # ---- историческая реконструкция -------------------------------------------
    def reconstruct_year(self, year: int) -> dict:
        """Реконструкция состояния объектов на год (cartalyze.reconstruction); показывает таблицу."""
        try:
            from .. import reconstruction
        except ImportError as exc:
            raise RuntimeError(tr('Модуль реконструкции недоступен в этой версии')) from exc
        recon = reconstruction.reconstruct(self.project, int(year))
        self.show_reconstruction(recon)
        return recon

    def show_reconstruction(self, recon: dict) -> None:
        self.recon = recon
        rows = []
        for f, conf in zip(recon.get('features', []), recon.get('confidence', []), strict=False):
            pr = f.get('properties') or {}
            rows.append([pr.get('id', '—'), tr(CLASS_TITLES.get(pr.get('class'), pr.get('class'))), pr.get('status', '—'),
                         num(float(conf), 2), pr.get('source_date') or pr.get('source_epoch') or '—'])
        _fill(self.recon_table, rows)
        basis = ', '.join(str(b.get('date', b.get('id', b))) if isinstance(b, dict) else str(b)
                          for b in recon.get('basis', []))
        warn = '; '.join(recon.get('warnings', []))
        self.recon_info.setText(tr('{year}: объектов {n}; режим {mode}; основание: {basis}. Метод: {method}. '
                                   'Доверие — эвристическая оценка, не калиброванная вероятность.',
                                   year=recon.get('year'), n=len(rows), mode=recon.get('mode', '—'),
                                   basis=basis or '—', method=recon.get('method', '—'))
                                + (tr(' — внимание: {warnings}', warnings=warn) if warn else ''))
        set_available(self.recon_save, bool(rows), tr('Реконструкция не дала объектов на этот год'))
        self.out_tabs.setCurrentIndex(1)

    def reconstruct_clicked(self) -> None:
        if self.recon_thread is not None and self.recon_thread.isRunning():
            return
        year, project = self.recon_year.value(), self.project

        def job(token, progress):
            from .. import reconstruction
            progress(0.1, tr('Реконструкция'))
            return reconstruction.reconstruct(project, int(year))
        self.recon_thread = TaskThread(job, self)
        self.recon_thread.succeeded.connect(self._recon_done)
        self.recon_thread.failed.connect(self._recon_failed)
        self.recon_btn.setEnabled(False)
        self.recon_info.setText(tr('Реконструкция на {year} год выполняется…', year=year))
        self.recon_thread.start()

    def _recon_done(self, recon: dict) -> None:
        self.recon_btn.setEnabled(True)
        self.show_reconstruction(recon)
        self.log.emit('info', tr('Реконструкция на {year}: объектов {n}', year=recon.get('year'),
                                 n=len(recon.get('features', []))))

    def _recon_failed(self, message: str) -> None:
        self.recon_btn.setEnabled(True)
        self.recon_info.setText(tr('Реконструкция не выполнена: {message}', message=message))

    def save_reconstruction(self, path) -> object:
        """Записать реконструкцию в GeoJSON и добавить векторным слоем проекта. Возвращает слой."""
        import inspect

        from .. import reconstruction
        if self.recon is None:
            raise RuntimeError(tr('Нет реконструкции: выполните её для выбранного года'))
        if 'add_to_project' in inspect.signature(reconstruction.save_layer).parameters:
            _p, layer = reconstruction.save_layer(self.project, self.recon, path, add_to_project=True)
        else:
            out = reconstruction.save_layer(self.project, self.recon, path)
            layer = self.project.add_layer(out, tr('Реконструкция {year}', year=self.recon['year']), 'other')
        self.project.dirty = True
        self.changed.emit()
        self.log.emit('info', tr('Реконструкция {year} сохранена слоем: {name}', year=self.recon['year'], name=layer.name))
        return layer

    def save_reconstruction_clicked(self) -> None:
        if self.recon is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr('Сохранить реконструкцию'), f'reconstruction_{self.recon["year"]}.geojson',
                                              'GeoJSON (*.geojson)')
        if not path:
            return
        try:
            layer = self.save_reconstruction(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, tr('Реконструкция'), str(exc))
            return
        self.recon_info.setText(tr('Сохранено слоем «{layer}»: {file}', layer=layer.name, file=Path(layer.path).name))


# ------------------------------------------------------------------------------------------------
DENSITY_UNITS = {'objects/km2': N_('объектов/км²'), 'objects/10^6 px': N_('объектов на 1 млн пикс.')}


def _area_text(value, units: str) -> str:
    from ..statistics import format_area, format_number
    if value is None:
        return '—'
    if units in ('m2', 'м²'):  # i18n: skip
        return format_area(value)
    return tr('{value} пикс.', value=format_number(value, 1))


class StatCard(QWidget):
    """Карточка ОИ: название и пары «показатель — значение»."""

    def __init__(self, title: str, values: list[tuple[str, str]], note: str = '') -> None:
        super().__init__()
        self.setObjectName('card')
        self.setMinimumWidth(180)
        self.setMaximumWidth(300)
        self.values = dict(values)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        head = QLabel(title)
        head.setObjectName('kv')
        lay.addWidget(head)
        for k, v in values:
            row = QHBoxLayout()
            cap = QLabel(k)
            cap.setObjectName('muted')
            val = QLabel(v)
            val.setAlignment(Qt.AlignmentFlag.AlignRight)
            row.addWidget(cap)
            row.addWidget(val, 1)
            lay.addLayout(row)
        if note:
            lay.addWidget(_muted(note))


class StatsStudio(QWidget):
    """Статистика по ROI, структура классов A/B и кластеры областей изменений последнего анализа."""

    log = Signal(str, str)

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project
        self.rows: list[dict] = []
        self.cards: list[dict] = []
        self.class_rows: list[dict] = []
        body = QWidget()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(PageScroll(body))          # нехватка высоты (125–200 %) — прокрутка, а не наложение
        lay = QVBoxLayout(body)
        lay.setContentsMargins(8, 8, 8, 8)
        top = ResponsiveRow()
        self.calc = QPushButton(tr('Рассчитать статистику'))
        self.calc.setProperty('primary', True)
        self.calc.clicked.connect(self.compute)
        self.eps = QDoubleSpinBox()
        self.eps.setRange(1, 1e6)
        self.eps.setValue(60)
        self.mins = QSpinBox()
        self.mins.setRange(1, 1000)
        self.mins.setValue(2)
        b_csv, b_gj = QPushButton(tr('Экспорт CSV…')), QPushButton(tr('Экспорт GeoJSON центроидов…'))
        b_csv.clicked.connect(self.export_csv)
        b_gj.clicked.connect(self.export_geojson)
        top.addWidget(self.calc)
        for cap, field in ((tr('DBSCAN eps, пикс.'), self.eps), ('min_samples', self.mins)):
            pair = QWidget()                        # подпись и поле переносятся вместе
            pl = QHBoxLayout(pair)
            pl.setContentsMargins(0, 0, 0, 0)
            pl.addWidget(QLabel(cap))
            pl.addWidget(field)
            pair.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
            top.addWidget(pair)
        for b in (b_csv, b_gj):
            b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            top.addWidget(b)
        self.calc.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        lay.addLayout(top)
        lay.addWidget(_head(tr('Области интереса')))
        self.cards_box = ResponsiveRow()           # карточки ОИ переносятся на следующую строку
        cards_w = QWidget()
        cards_w.setLayout(self.cards_box)
        lay.addWidget(cards_w)
        lay.addWidget(_head(tr('Изменения в областях интереса (знаменатель — валидная площадь ROI без NoData)')))
        self.table = _table(['ROI', tr('Знаменатель'), tr('Изменено'), tr('Доля'), tr('Площадь изменений'), tr('Объектов'),
                             tr('Плотность'), tr('Предупреждения')])
        lay.addWidget(self.table, 2)
        lay.addWidget(_head(tr('Структура классов: эпоха A и эпоха B')))
        self.classes = _table([tr('Класс'), 'A', 'B', 'Δ', 'Δ, %'])
        lay.addWidget(self.classes, 1)
        self.classes_note = _muted('')
        lay.addWidget(self.classes_note)
        lay.addWidget(_head(tr('Кластеры областей изменений (DBSCAN, seed фиксирован)')))
        self.clusters = _table([tr('Кластер'), tr('Областей'), tr('Центр X, пикс.'), tr('Центр Y, пикс.')])
        lay.addWidget(self.clusters, 1)
        self.status = _muted(tr('Нужен результат анализа (Анализ → Выполнить анализ).'))
        lay.addWidget(self.status)
        self.refresh_cards()
        self.refresh_classes()

    def set_project(self, project: Project) -> None:
        self.project = project
        self.rows = []
        _fill(self.table, [])
        _fill(self.clusters, [])
        self.refresh_cards()
        self.refresh_classes()

    # ---- карточки ОИ ------------------------------------------------------------
    def _georef(self):
        res = self.project.last_result
        if res is not None and res.georef is not None:
            return res.georef
        ref = self.project.layer_by_role('reference')
        if ref is None or not ref.exists() or ref.kind != 'raster':
            return None
        try:
            return self.project.georef_of(ref.id)
        except (ProjectError, OSError, ValueError):
            return None

    def _building_mask(self, shape):
        """Маска зданий из слоя объектов, построенного на эталоне (иначе None — данных нет)."""
        saved = self.project.extra.get('objects_editor') or {}
        ref = self.project.layer_by_role('reference')
        if not saved or ref is None or saved.get('raster_layer') != ref.id or shape is None:
            return None
        try:
            from ..editing import AnnotationEditor
            from ..semantics import rasterize
            objs = AnnotationEditor.from_dict(saved).effective_objects()
            return rasterize(objs, shape, 'building')
        except Exception:  # noqa: BLE001
            return None

    def roi_cards(self) -> list[dict]:
        """Площадь, периметр и доля застройки по каждой ОИ проекта (значения None — нет данных)."""
        from ..geo import _unit_factor, parse_crs, pixel_area_m2
        geo = self._georef()
        m_per_px = None
        if geo is not None and geo.crs:
            try:
                crs = parse_crs(geo.crs)
                if not crs.is_geographic:
                    m_per_px = sum(geo.pixel_size) / 2 * _unit_factor(crs)
            except Exception:  # noqa: BLE001
                m_per_px = None
        ref = self.project.layer_by_role('reference')
        shape = None
        if ref is not None and (ref.info or {}).get('height'):
            shape = (int(ref.info['height']), int(ref.info['width']))
        buildings = self._building_mask(shape)
        out = []
        for a in self.project.annotations:
            if a.get('kind') != 'roi':
                continue
            x, y, w, h = (float(v) for v in a['rect'])
            px = w * h
            card = {'id': a['id'], 'name': a.get('text') or tr('ОИ {id}', id=a['id']), 'pixels': px,
                    'area_m2': pixel_area_m2(geo, px), 'perimeter_m': None if m_per_px is None else 2 * (w + h) * m_per_px,
                    'perimeter_px': 2 * (w + h), 'built_share': None}
            if buildings is not None:
                H, W = buildings.shape
                x0, y0 = max(0, int(round(x))), max(0, int(round(y)))
                x1, y1 = min(W, int(round(x + w))), min(H, int(round(y + h)))
                if x1 > x0 and y1 > y0:
                    card['built_share'] = float(buildings[y0:y1, x0:x1].mean())
            out.append(card)
        return out

    def refresh_cards(self) -> None:
        from ..statistics import format_fraction, format_length, format_number
        while self.cards_box.count():
            item = self.cards_box.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()                # не рисуется до фактического удаления
                item.widget().deleteLater()
        self.cards = self.roi_cards()
        if not self.cards:
            self.cards_box.addWidget(_muted(tr('Областей интереса нет: выделите их на эталоне (панель «Аннотации»).')))
            return
        for c in self.cards:
            area = _area_text(c['area_m2'], 'm2') if c['area_m2'] is not None else \
                tr('{value} пикс.', value=format_number(c['pixels']))
            perim = format_length(c['perimeter_m']) if c['perimeter_m'] is not None else \
                tr('{value} пикс.', value=format_number(c['perimeter_px'], 1))
            built = format_fraction(c['built_share']) if c['built_share'] is not None else tr('нет данных')
            note = '' if c['built_share'] is not None else tr('Доля застройки — после распознавания объектов на эталоне.')
            self.cards_box.addWidget(StatCard(c['name'], [(tr('Площадь'), area), (tr('Периметр'), perim),
                                                          (tr('Доля застройки'), built)], note))

    # ---- структура классов A/B -------------------------------------------------
    def class_structure(self) -> tuple[list[dict], str]:
        """Площади классов в эпохах A и B из ряда динамики трекинга; (строки, пояснение)."""
        tracking = self.project.extra.get('tracking') or {}
        dyn = tracking.get('dynamics') or []
        if not dyn:
            return [], tr('Нет данных по классам: выполните трекинг объектов в студии «Эпохи».')
        dates = sorted({str(r['date']) for r in dyn}, key=lambda d: parse_date(d) or d)
        date_a, date_b = dates[0], dates[-1]
        for key, var in (('a', 'date_a'), ('b', 'date_b')):
            lid = self.project.epochs.get(key)
            layer = next((x for x in self.project.layers if x.id == lid), None)
            if layer is not None and layer.date in dates:
                if var == 'date_a':
                    date_a = layer.date
                else:
                    date_b = layer.date
        if date_a == date_b:
            return [], tr('Для сравнения нужны две разные эпохи в ряду динамики.')
        area = {(str(r['date']), r['class']): float(r['area']) for r in dyn}
        rows = []
        for cls in sorted({r['class'] for r in dyn}):
            a, b = area.get((date_a, cls), 0.0), area.get((date_b, cls), 0.0)
            rows.append({'class': cls, 'a': a, 'b': b, 'delta': b - a, 'delta_pct': (b - a) / a * 100 if a else None})
        crs = (tracking.get('result') or {}).get('crs')
        metric = False
        if crs:
            try:
                from ..geo import _unit_factor, parse_crs
                c = parse_crs(crs)
                metric = not c.is_geographic and abs(_unit_factor(c) - 1.0) < 1e-9
            except Exception:  # noqa: BLE001
                metric = False
        self._class_units = 'm2' if metric else ('crs' if crs else 'px')
        unit_note = {'m2': tr('площади в м² (CRS в метрах)'), 'crs': tr('площади в квадратных единицах {crs}', crs=crs),
                     'px': tr('площади в пикс.² (нет CRS)')}[self._class_units]
        return rows, tr('Эпоха A: {date_a}, эпоха B: {date_b}; {units}. Источник — объекты трекинга.',
                        date_a=date_a, date_b=date_b, units=unit_note)

    def refresh_classes(self) -> None:
        from ..statistics import format_area, format_number
        self._class_units = 'px'
        self.class_rows, note = self.class_structure()

        def fmt(v):
            if self._class_units == 'm2':
                return format_area(v)
            text = format_number(v, 1)
            return tr('{value} пикс.²', value=text) if self._class_units == 'px' else text
        rows = []
        for r in self.class_rows:
            sign = '+' if r['delta'] > 0 else ''
            rows.append([tr(CLASS_TITLES.get(r['class'], r['class'])), fmt(r['a']), fmt(r['b']),
                         sign + fmt(r['delta']) if r['delta'] >= 0 else '−' + fmt(-r['delta']),
                         '—' if r['delta_pct'] is None else f'{sign}{format_number(r["delta_pct"], 1)} %'])
        _fill(self.classes, rows)
        self.classes_note.setText(note)

    # ---- расчёт ---------------------------------------------------------------
    def compute(self) -> None:
        from ..statistics import dbscan, format_fraction, format_number, roi_statistics
        self.refresh_cards()
        self.refresh_classes()
        res = self.project.last_result
        if res is None:
            QMessageBox.information(self, tr('Статистика'), tr('Нет результата анализа: выполните сравнение карт.'))
            return
        rois = [(tr('Вся область перекрытия'), None)] + [
            (a.get('text') or f'ROI {a["id"]}', [float(v) for v in a['rect']])
            for a in self.project.annotations if a.get('kind') == 'roi']
        self.rows = []
        for name, roi in rois:
            st = roi_statistics(res.changes, res.overlap, roi, res.georef)
            st['roi'] = name
            self.rows.append(st)
        _fill(self.table, [[r['roi'], tr('{value} пикс.', value=format_number(r.get('denominator_pixels'))),
                            tr('{value} пикс.', value=format_number(r.get('mask_pixels'))), format_fraction(r.get('fraction'), 2),
                            _area_text(r.get('area'), r.get('units')), format_number(r.get('objects')),
                            '—' if r.get('density') is None else
                            f'{format_number(r["density"], 2)} {tr(DENSITY_UNITS.get(r.get("density_units"), r.get("density_units")))}',
                            '; '.join(r.get('warnings', []))] for r in self.rows])
        cents = np.array([reg['centroid_px'] for reg in res.regions]) if res.regions else np.zeros((0, 2))
        rows = []
        if len(cents):
            cl = dbscan(cents, self.eps.value(), self.mins.value(), seed=0)
            labels = np.asarray(cl['labels'])
            for k in sorted(set(labels.tolist())):
                pts = cents[labels == k]
                rows.append([tr('шум') if k < 0 else str(k), format_number(len(pts)), format_number(float(pts[:, 0].mean()), 1),
                             format_number(float(pts[:, 1].mean()), 1)])
        _fill(self.clusters, rows)
        self.status.setText(tr('Рассчитано по запуску с порогом {threshold:g}; областей изменений: {n}. '
                               'Пиксельные различия — не подтверждённые изменения местности.',
                               threshold=res.params.threshold, n=format_number(len(res.regions))))
        self.log.emit('info', tr('Статистика: ROI {rois}, кластеров {clusters}', rois=len(self.rows), clusters=len(rows)))

    def export_csv(self) -> None:
        if not self.rows:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr('Экспорт статистики'), 'statistics.csv', 'CSV (*.csv)')
        if path:
            from ..statistics import export_statistics_csv
            flat = [{k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
                     for k, v in r.items()} for r in self.rows]
            export_statistics_csv(flat, path)
            self.log.emit('info', tr('Статистика сохранена: {name}', name=Path(path).name))

    def export_geojson(self) -> None:
        res = self.project.last_result
        if res is None or not res.regions:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr('Экспорт центроидов'), 'regions.geojson', 'GeoJSON (*.geojson)')
        if path:
            from ..statistics import export_points_geojson
            pts = [r['centroid_px'] for r in res.regions]
            if res.georef is not None:
                pts = res.georef.pixel_to_xy(pts).tolist()
            export_points_geojson(pts, path, [{'id': r['id'], 'pixels': r['pixels']} for r in res.regions],
                                  crs=res.georef.crs if res.georef is not None else None)
            self.log.emit('info', tr('Центроиды сохранены: {name}', name=Path(path).name))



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
        top = ResponsiveRow()                      # при нехватке ширины кнопки переносятся
        b_add, b_run, b_cancel, b_retry, b_clear = (QPushButton(tr('Добавить пару…')), QPushButton(tr('Запустить пакет')),
                                                    QPushButton(tr('Отмена')), QPushButton(tr('Повторить ошибки')),
                                                    QPushButton(tr('Очистить')))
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
        pair = QWidget()
        pl = QHBoxLayout(pair)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.addWidget(QLabel(tr('Метод')))
        pl.addWidget(self.method)
        for w in (b_add, pair, b_run, b_cancel, b_retry, b_clear):
            w.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
            top.addWidget(w)
        self.b_run, self.b_cancel, self.b_retry, self.b_clear = b_run, b_cancel, b_retry, b_clear
        lay.addLayout(top)
        self.table = _table([tr('Имя'), tr('Эталон'), tr('Совмещаемая'), tr('Состояние'), tr('Прогресс'), tr('Ошибка')])
        lay.addWidget(self.table, 1)
        self.status = _muted(tr('Каждая пара анализируется независимо; ошибка одной пары не останавливает пакет. '
                                'Регистрация пар — тождественная (по углам), если точки не заданы.'))
        lay.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self._poll)
        self.out_dir: Path | None = None
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        """Нет фиктивных кнопок: недоступное действие отключено, причина — в подсказке."""
        running = self.batch is not None and self.timer.isActive()
        failed = self.batch is not None and any(it.state == 'failed' for it in self.batch.items)
        for b, on, why in ((self.b_run, bool(self.pairs) and not running,
                            tr('Добавьте хотя бы одну пару карт') if not self.pairs else tr('Пакет уже выполняется')),
                           (self.b_cancel, running, tr('Пакет не выполняется')),
                           (self.b_retry, failed and not running, tr('Нет пар с ошибкой')),
                           (self.b_clear, bool(self.pairs) and not running,
                            tr('Очередь пуста') if not self.pairs else tr('Дождитесь завершения или отмените пакет'))):
            b.setEnabled(on)
            b.setToolTip('' if on else why)

    def add_pair(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, tr('Выберите эталон и совмещаемую карту (2 файла)'), '',
                                                tr('Растры (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)'))
        if len(files) != 2:
            if files:
                QMessageBox.information(self, tr('Пакет'), tr('Выберите ровно два файла: эталон и совмещаемую карту.'))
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
                         sm.get('state', tr('не запущено')), f'{sm.get("progress", 0) * 100:.0f}%', sm.get('error', '')])
        _fill(self.table, rows)
        self._sync_buttons()

    def run(self) -> None:
        if not self.pairs:
            QMessageBox.information(self, tr('Пакет'), tr('Добавьте хотя бы одну пару карт.'))
            return
        out = QFileDialog.getExistingDirectory(self, tr('Каталог результатов пакета'))
        if not out:
            return
        self.out_dir = Path(out)
        from ..analysis import AnalysisParams
        from ..batch import Batch, pair_func
        params = AnalysisParams(method=self.method.currentData())
        # Лимит памяти из настроек (ГиБ) ограничивает одновременные задачи пакета
        from PySide6.QtCore import QSettings
        limit_gib = float(QSettings('Cartalyze', 'Cartalyze').value('memory_limit_gib', 4.0))
        self.batch = Batch(tr('Пакет из интерфейса'), max_parallel=2, memory_budget=int(max(0.5, limit_gib) * 2**30))
        for p in self.pairs:
            self.batch.add(p['name'], pair_func(p, params, self.out_dir), 'pair', _pair_memory_estimate(p))
        self.batch.start()
        self.timer.start()
        self._sync_buttons()
        self.log.emit('info', tr('Пакет запущен: пар {n}', n=len(self.pairs)))

    def _poll(self) -> None:
        self._render()
        if self.batch is not None and all(it.job is not None and it.state in ('succeeded', 'failed', 'cancelled')
                                          for it in self.batch.items):
            self.timer.stop()
            self._sync_buttons()
            s = self.batch.save_summary(self.out_dir / 'batch_summary.json') if self.out_dir else None
            c = self.batch.summary()['counts']
            self.status.setText(tr('Пакет завершён: успешно {succeeded}, ошибок {failed}, отменено {cancelled}. '
                                   'Сводка: {summary}', succeeded=c['succeeded'], failed=c['failed'],
                                   cancelled=c['cancelled'], summary=s.name if s else '—'))
            self.log.emit('info', self.status.text())

    def cancel(self) -> None:
        if self.batch is not None:
            self.batch.cancel()

    def retry(self) -> None:
        if self.batch is not None:
            self.batch.retry_failed()
            self.timer.start()
            self._sync_buttons()


# ------------------------------------------------------------------------------------------------
class SourceCatalogDialog(QDialog):
    """Каталог источников: размер, CRS, extent, NoData, дата, атрибуты, ошибки (только чтение)."""

    def __init__(self, project: Project, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr('Каталог источников'))
        self.resize(980, 420)
        from ..io_adapters import describe_source
        lay = QVBoxLayout(self)
        t = _table([tr('Слой'), tr('Тип'), tr('Размер, байт'), 'CRS', 'Extent', 'NoData', tr('Дата файла'), tr('Атрибуты / объекты'),
                    tr('Ошибки')])
        rows = []
        for x in project.layers:
            d = describe_source(x.path)
            ext = d.get('extent')
            rows.append([x.name, d.get('type'), d.get('size'), d.get('crs') or tr('не задана'),
                         ', '.join(f'{v:.6g}' for v in ext) if ext else '—', d.get('nodata'),
                         d.get('modified') or d.get('date'), ', '.join(d.get('attributes') or [])
                         or d.get('features') or '', '; '.join(d.get('errors') or [])])
        _fill(t, rows)
        lay.addWidget(t)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        enable_header_tips(self)          # полный текст заголовков столбцов — в подсказке



class TileSourceDialog(QDialog):
    """Сетевая карта (XYZ/WMS/WMTS): атрибуция и лицензия обязательны; сеть не обязательна для работы."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr('Сетевая карта'))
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
        self.cache = QCheckBox(tr('Кэш разрешён условиями источника'))
        lay.addRow(tr('Тип'), self.kind)
        lay.addRow(tr('URL / шаблон'), self.url)
        lay.addRow(tr('Слой (WMS/WMTS)'), self.layer)
        lay.addRow(tr('Атрибуция *'), self.attr)
        lay.addRow(tr('Лицензия / условия *'), self.license)
        lay.addRow(tr('Охват lon/lat (W,S,E,N)'), self.bbox)
        lay.addRow(tr('Масштаб (zoom)'), self.zoom)
        lay.addRow('', self.cache)
        lay.addRow(_muted(tr('Платные и закрытые источники не поддерживаются. При отсутствии сети показывается ошибка, '
                             'остальные функции работают.')))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)
        enable_header_tips(self)          # полный текст заголовков столбцов — в подсказке


    def values(self) -> dict:
        bbox = [float(v) for v in self.bbox.text().replace(';', ',').split(',')]
        return {'kind': self.kind.currentData(), 'url': self.url.text().strip(), 'layer': self.layer.text().strip(),
                'attribution': self.attr.text().strip(), 'license': self.license.text().strip(), 'bbox': bbox,
                'zoom': self.zoom.value(), 'cache': self.cache.isChecked()}
