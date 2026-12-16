"""Нижняя панель рабочего пространства (Concept D): результаты, сообщения, задачи, временная шкала."""
from __future__ import annotations

import time

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..project import Project, parse_date
from .theme import PALETTES

LEVEL_KEYS = {'ok': 'ok', 'warn': 'warn', 'err': 'err', 'info': 'blue'}
LEVEL_TITLES = {'ok': 'успех', 'warn': 'предупр.', 'err': 'ошибка', 'info': 'инфо'}


def _kv_grid(rows: list[str]) -> tuple[QGridLayout, dict[str, QLabel]]:
    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setVerticalSpacing(1)
    values = {}
    for i, key in enumerate(rows):
        k = QLabel(key)
        k.setObjectName('kv')
        v = QLabel('—')
        v.setObjectName('mono')
        v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        grid.addWidget(k, i, 0)
        grid.addWidget(v, i, 1)
        values[key] = v
    grid.setColumnStretch(1, 1)
    return grid, values


class ResultsTab(QWidget):
    REG = ['Алгоритм', 'Совпадений / достоверных', 'RMSE подгонки', 'RMSE независимый', 'Время', 'Память Python (пик)']
    CMP = ['Метод', 'Порог', 'Нормализация', 'Различия', 'Площадь различий', 'Перекрытие', 'Областей', 'Движок']

    def __init__(self) -> None:
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(18)
        self.titles = {}
        for title, rows, attr in (('Регистрация', self.REG, 'reg'), ('Различия пикселей', self.CMP, 'cmp')):
            col = QVBoxLayout()
            head = QLabel(title.upper())
            head.setObjectName('kv')
            self.titles[attr] = head
            col.addWidget(head)
            grid, vals = _kv_grid(rows)
            setattr(self, attr, vals)
            col.addLayout(grid)
            col.addStretch(1)
            lay.addLayout(col, 1)
        note = QVBoxLayout()
        h = QLabel('ИНТЕРПРЕТАЦИЯ')
        h.setObjectName('kv')
        self.note = QLabel('')
        self.note.setWordWrap(True)
        self.note.setObjectName('warn')
        note.addWidget(h)
        note.addWidget(self.note)
        note.addStretch(1)
        lay.addLayout(note, 1)
        self.clear()

    def clear(self) -> None:
        for v in (*self.reg.values(), *self.cmp.values()):
            v.setText('—')
        self.note.setText('Результата пока нет: выполните анализ. Маска различий показывает различия пикселей, '
                          'а не подтверждённые изменения местности.')

    def show_result(self, r) -> None:
        st, meta, p = r.statistics, r.metadata, r.params
        self.reg['Алгоритм'].setText({'manual': 'ручная, контрольные точки'}.get(p.registration, p.registration.upper()))
        m, inl = meta.get('auto_matches'), meta.get('auto_inliers')
        self.reg['Совпадений / достоверных'].setText('—' if m is None else f'{m} / {inl}')
        self.reg['RMSE подгонки'].setText(f'{r.fit_rmse_px:.3f} пикс.')
        self.reg['RMSE независимый'].setText('не задан' if r.validation_rmse_px is None
                                             else f'{r.validation_rmse_px:.3f} пикс.')
        self.reg['Время'].setText(f'{st["wall_seconds"]:.2f} с')
        self.reg['Память Python (пик)'].setText(f'{st["python_peak_allocated_bytes"] / 2**20:.0f} МиБ')
        frac = st.get('changed_fraction_of_overlap')
        self.cmp['Метод'].setText(p.method)
        self.cmp['Порог'].setText(f'{p.threshold:g}')
        self.cmp['Нормализация'].setText(p.photometric)
        self.cmp['Различия'].setText('—' if frac is None else f'{st["changed_pixels"]} пикс. ({frac * 100:.2f} %)')
        area = st.get('changed_area_m2')
        self.cmp['Площадь различий'].setText(f'{area:,.0f} м²'.replace(',', ' ') if area is not None else 'нет геопривязки')
        total = r.overlap.size
        self.cmp['Перекрытие'].setText(f'{st["overlap_pixels"] / total * 100:.1f} % кадра')
        self.cmp['Областей'].setText(str(st['regions']))
        self.cmp['Движок'].setText({'native': 'Native', 'qgis': 'QGIS/GDAL'}.get(meta.get('engine'), str(meta.get('engine'))))
        lines = ['Маска показывает различия пикселей, а не подтверждённые изменения местности.']
        lines += list(r.warnings)
        self.note.setText('\n'.join(lines))


class MessagesTab(QListWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.theme = 'dark'

    def add(self, level: str, text: str) -> None:
        item = QListWidgetItem(f'{time.strftime("%H:%M:%S")}  [{LEVEL_TITLES.get(level, level)}]  {text}')
        item.setForeground(QColor(PALETTES[self.theme][LEVEL_KEYS.get(level, 'blue')]))
        self.addItem(item)
        if self.count() > 500:
            self.takeItem(0)
        self.scrollToBottom()


STATUS_TITLES = {'running': 'выполняется', 'succeeded': 'готово', 'failed': 'ошибка', 'cancelled': 'отменено'}


class TasksTab(QTableWidget):
    """Задачи: все задания приложения (cartalyze.jobs.JobRegistry через шину событий) и запуски этого окна.

    Если реестра/шины ещё нет, вкладка работает как прежде: строки добавляет само окно (start/progress/finish).
    Событие 'job.updated' может прийти из рабочего потока — оно переносится в GUI-поток сигналом Qt.
    """

    job_event = Signal(dict)

    def __init__(self) -> None:
        super().__init__(0, 4)
        self.setHorizontalHeaderLabels(['Задача', 'Ход', 'Состояние', 'Время'])
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.setColumnWidth(1, 140)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(24)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.empty = True
        self._rows: dict[str, int] = {}          # id задания реестра -> строка
        self._handles: dict[int, object] = {}    # строка -> JobHandle (задания, запущенные этим окном)
        self._started: dict[int, float] = {}
        self._pending_row: int | None = None
        self._token = None
        self.job_event.connect(self._on_job)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self.setToolTip('Правый щелчок по выполняющейся задаче — «Отменить задачу»')
        self.attach()

    def job_id(self, row: int) -> str | None:
        for jid, r in self._rows.items():
            if r == row:
                return jid
        return None

    def can_cancel(self, row: int) -> bool:
        item = self.item(row, 2) if 0 <= row < self.rowCount() else None
        return item is not None and item.text() == 'выполняется' and (
            row in self._handles or self.job_id(row) is not None)

    def cancel_row(self, row: int) -> bool:
        """Отменить задание строки через его JobHandle / JobRegistry (исполнитель видит cancel_token)."""
        if not self.can_cancel(row):
            return False
        h = self._handles.get(row)
        if h is not None:
            h.cancel()
            return True
        try:
            from ..jobs import JobRegistry
            return bool(JobRegistry.instance().cancel(self.job_id(row)))
        except Exception:  # noqa: BLE001
            return False

    def _context_menu(self, pos) -> None:
        from PySide6.QtWidgets import QMenu
        row = self.rowAt(pos.y())
        m = QMenu(self)
        act = m.addAction('Отменить задачу', lambda: self.cancel_row(row))
        act.setEnabled(self.can_cancel(row))
        m.popup(self.viewport().mapToGlobal(pos))

    # ---- реестр заданий ------------------------------------------------
    def attach(self) -> bool:
        """Подписаться на 'job.updated'; False — шины нет (прежнее поведение)."""
        if self._token is not None:
            return True
        try:
            from ..events import get_bus
        except ImportError:
            return False
        sig = self.job_event

        def deliver(topic=None, job=None, **_kw):
            if isinstance(job, dict):
                try:
                    sig.emit(dict(job))
                except RuntimeError:            # окно уже уничтожено
                    pass
        self._token = get_bus().subscribe('job.updated', deliver)
        return True

    def detach(self) -> None:
        if self._token is None:
            return
        try:
            from ..events import get_bus
            get_bus().unsubscribe(self._token)
        except ImportError:
            pass
        self._token = None

    def registry_available(self) -> bool:
        try:
            from ..jobs import JobRegistry  # noqa: F401
        except ImportError:
            return False
        return True

    def _on_job(self, job: dict) -> None:
        jid = str(job.get('id', ''))
        if not jid:
            return
        row = self._rows.get(jid)
        if row is None:
            if self._pending_row is not None:           # событие start() задания этого окна
                row = self._pending_row
                self._pending_row = None
            else:
                row = self._new_row(str(job.get('name') or jid))
            self._rows[jid] = row
        self.item(row, 0).setToolTip(f'{jid} · {job.get("kind", "")}')
        self._set_progress(row, float(job.get('progress') or 0.0))
        status = STATUS_TITLES.get(str(job.get('status')), str(job.get('status') or ''))
        msg = str(job.get('message') or '')
        self.item(row, 2).setText(status)
        self.item(row, 2).setToolTip(msg)
        if job.get('status') != 'running':
            self._finish_time(row)

    # ---- строки --------------------------------------------------------
    def _new_row(self, label: str) -> int:
        import time as _t
        row = self.rowCount()
        self.insertRow(row)
        self.setItem(row, 0, QTableWidgetItem(label))
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setTextVisible(False)
        self.setCellWidget(row, 1, bar)
        self.setItem(row, 2, QTableWidgetItem('выполняется'))
        self.setItem(row, 3, QTableWidgetItem(''))
        self._started[row] = _t.time()
        self.empty = False
        self.scrollToBottom()
        return row

    def _set_progress(self, row: int, frac: float) -> None:
        if 0 <= row < self.rowCount():
            self.cellWidget(row, 1).setValue(int(max(0.0, min(1.0, frac)) * 100))

    def _finish_time(self, row: int) -> None:
        import time as _t
        t0 = self._started.get(row)
        if t0 is not None and self.item(row, 3) is not None:
            self.item(row, 3).setText(f'{_t.time() - t0:.1f} с')

    def start(self, label: str, kind: str = 'analysis', cancel_token=None) -> int:
        row = self._new_row(label)
        if self.registry_available():
            try:
                from ..jobs import JobRegistry
                self._pending_row = row
                self._handles[row] = JobRegistry.instance().start(label, kind, cancel_token=cancel_token)
            except Exception:  # noqa: BLE001 — реестр не должен ломать запуск анализа
                self._handles.pop(row, None)
            finally:
                self._pending_row = None
            h = self._handles.get(row)
            if h is not None:
                self._rows.setdefault(str(getattr(h, 'id', '')), row)
        return row

    def handle(self, row: int):
        return self._handles.get(row)

    def progress(self, row: int, frac: float, message: str | None = None) -> None:
        self._set_progress(row, frac)
        h = self._handles.get(row)
        if h is not None:
            try:
                h.update(frac, message)
            except Exception:  # noqa: BLE001
                pass

    def finish(self, row: int, status: str) -> None:
        if 0 <= row < self.rowCount():
            if status == 'готово':
                self.cellWidget(row, 1).setValue(100)
            h = self._handles.pop(row, None)
            if h is not None:
                code = {'готово': 'succeeded', 'отменено': 'cancelled'}.get(status, 'failed')
                try:
                    h.finish(ok=code == 'succeeded', message=status, status=code)
                except Exception:  # noqa: BLE001
                    pass
            self.item(row, 2).setText(status)
            self._finish_time(row)


class TimelineBar(QWidget):
    """Ось дат: отметки датированных слоёв; эпохи A и B выделены. Только реальные даты проекта."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(54)
        self.entries: list[tuple[float, str, str]] = []     # (год в долях, подпись, 'a'|'b'|'')
        self.theme = 'dark'

    def set_entries(self, entries) -> None:
        self.entries = entries
        self.update()

    def paintEvent(self, _e) -> None:
        pal = PALETTES[self.theme]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width() - 40, self.height()
        y = h // 2
        if not self.entries:
            p.setPen(QColor(pal['mute']))
            p.drawText(QRectF(0, 0, self.width(), h), Qt.AlignmentFlag.AlignCenter,
                       'Нет датированных слоёв: укажите даты источников в таблице справа')
            return
        p.setPen(QPen(QColor(pal['line2']), 2))
        p.drawLine(20, y, 20 + w, y)
        lo, hi = min(e[0] for e in self.entries), max(e[0] for e in self.entries)
        span = (hi - lo) or 1.0
        for i, (yr, label, ep) in enumerate(sorted(self.entries)):
            x = 20 + (0.5 * w if hi == lo else (yr - lo) / span * w)
            color = QColor(pal['accent'] if ep == 'a' else pal['blue'] if ep == 'b' else pal['mute'])
            p.setPen(QPen(QColor(pal['panel']), 1))
            p.setBrush(color)
            p.drawEllipse(QRectF(x - 5, y - 5, 10, 10))
            p.setPen(QColor(pal['text'] if ep else pal['dim']))
            top = i % 2 == 0
            tag = f'{label}' + (f' · эпоха {ep.upper()}' if ep else '')
            p.drawText(QRectF(x - 70, 2 if top else y + 8, 140, y - 10), Qt.AlignmentFlag.AlignCenter
                       | (Qt.AlignmentFlag.AlignBottom if top else Qt.AlignmentFlag.AlignTop), tag)


class TimelineTab(QWidget):
    changed = Signal()

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project
        self.bar = TimelineBar()
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(['Слой', 'Дата источника', 'Эпоха'])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.a = QComboBox()
        self.b = QComboBox()
        self.interval = QLabel('')
        self.interval.setObjectName('muted')
        for c in (self.a, self.b):
            c.setMinimumWidth(150)
            c.activated.connect(self._epochs_chosen)
        self.hint = QLabel('Дата: ГГГГ, ГГГГ-ММ или ГГГГ-ММ-ДД. Эпохи привязаны к слоям проекта и сохраняются в проекте.')
        self.hint.setObjectName('muted')
        self._guard = False
        right = QVBoxLayout()
        row = QHBoxLayout()
        row.addWidget(QLabel('Эпоха A'))
        row.addWidget(self.a)
        row.addWidget(QLabel('Эпоха B'))
        row.addWidget(self.b)
        row.addStretch(1)
        right.addLayout(row)
        right.addWidget(self.interval)
        right.addWidget(self.hint)
        right.addStretch(1)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        left = QVBoxLayout()
        left.addWidget(self.bar)
        left.addLayout(right)
        lay.addLayout(left, 3)
        lay.addWidget(self.table, 2)
        self.table.cellDoubleClicked.connect(self._edit_date)

    def refresh(self) -> None:
        proj = self.project
        self._guard = True
        rasters = [x for x in proj.layers if x.kind == 'raster']
        self.table.setRowCount(len(rasters))
        for i, layer in enumerate(rasters):
            ep = 'A' if proj.epochs.get('a') == layer.id else 'B' if proj.epochs.get('b') == layer.id else ''
            for j, text in enumerate((layer.name, layer.date or 'не указана', ep)):
                it = QTableWidgetItem(text)
                it.setData(Qt.ItemDataRole.UserRole, layer.id)
                self.table.setItem(i, j, it)
        for combo, key in ((self.a, 'a'), (self.b, 'b')):
            combo.clear()
            combo.addItem('— не выбрана —', None)
            for layer in rasters:
                combo.addItem(layer.name + (f' ({layer.date})' if layer.date else ''), layer.id)
            combo.setCurrentIndex(max(0, combo.findData(proj.epochs.get(key))))
        entries = []
        for layer in rasters:
            d = parse_date(layer.date) if layer.date else None
            if d is not None:
                ep = 'a' if proj.epochs.get('a') == layer.id else 'b' if proj.epochs.get('b') == layer.id else ''
                entries.append((d.year + (d.timetuple().tm_yday - 1) / 366, f'{layer.name}, {layer.date}', ep))
        self.bar.set_entries(entries)
        years = proj.epoch_interval_years()
        a, b = proj.epochs.get('a'), proj.epochs.get('b')
        if years is not None:
            self.interval.setText(f'Интервал между эпохами A и B: {years:.1f} лет')
        elif a and b:
            self.interval.setText('Интервал не определён: у одной из эпох не указана дата')
        else:
            self.interval.setText('Выберите эпохи A и B (слои проекта), чтобы увидеть интервал')
        self._guard = False

    def _epochs_chosen(self, _i=0) -> None:
        if self._guard:
            return
        self.project.set_epochs(self.a.currentData(), self.b.currentData())
        self.refresh()
        self.changed.emit()

    def _edit_date(self, row: int, _col: int) -> None:
        item = self.table.item(row, 0)
        if item is None:
            return
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        lid = item.data(Qt.ItemDataRole.UserRole)
        cur = self.project.layer(lid).date
        text, ok = QInputDialog.getText(self, 'Дата источника', 'ГГГГ, ГГГГ-ММ или ГГГГ-ММ-ДД (пусто — снять):',
                                        QLineEdit.EchoMode.Normal, cur)
        if not ok:
            return
        try:
            self.project.set_date(lid, text)
        except ValueError as exc:
            QMessageBox.warning(self, 'Дата источника', str(exc))
            return
        self.refresh()
        self.changed.emit()


class ObjectsTab(QWidget):
    export_requested = Signal()

    HEAD = ['№', 'Пикс.', 'Площадь, м²', 'Центр x, y', 'Компактность', 'Вытянутость', 'Ближайший', 'ROI']

    def __init__(self) -> None:
        super().__init__()
        from PySide6.QtWidgets import QPushButton
        self.table = QTableWidget(0, len(self.HEAD))
        self.table.setHorizontalHeaderLabels(self.HEAD)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.info = QLabel('')
        self.info.setObjectName('muted')
        self.info.setWordWrap(True)
        self.export = QPushButton('Экспорт CSV…')
        self.export.clicked.connect(self.export_requested)
        self.export.setEnabled(False)
        side = QVBoxLayout()
        side.addWidget(self.info)
        side.addWidget(self.export)
        side.addStretch(1)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.addWidget(self.table, 3)
        lay.addLayout(side, 1)
        self.set_objects([], False, False)

    def set_objects(self, items: list[dict], has_result: bool, has_geo: bool) -> None:
        self.table.setRowCount(len(items))
        for r, o in enumerate(items):
            cells = [o['id'], o['pixels'], '—' if o['area_m2'] is None else f'{o["area_m2"]:,.0f}'.replace(',', ' '),
                     f'{o["centroid"][0]:.0f}, {o["centroid"][1]:.0f}',
                     '—' if o['compactness'] is None else f'{o["compactness"]:.2f}', f'{o["elongation"]:.2f}',
                     '—' if o['nearest_neighbour'] is None else f'{o["nearest_neighbour"]:.1f} {o["nearest_unit"]}',
                     ','.join(map(str, o['roi_ids'])) or '—']
            for c, v in enumerate(cells):
                self.table.setItem(r, c, QTableWidgetItem(str(v)))
        self.export.setEnabled(bool(items))
        if not has_result:
            self.info.setText('Областей пока нет: выполните анализ.')
        else:
            self.info.setText(f'Связных областей маски: {len(items)}. Это геометрия маски, а не распознанные здания или '
                              'дороги. ' + ('' if has_geo else 'Нет геопривязки: площади в м² не вычисляются.'))


class BottomPanel(QTabWidget):
    """«Журнал» (F3): сообщения и задачи, а также сводка результата, области различий и временная шкала."""

    TAB_MESSAGES, TAB_TASKS, TAB_RESULTS, TAB_OBJECTS, TAB_TIMELINE = range(5)

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.results = ResultsTab()
        self.messages = MessagesTab()
        self.tasks = TasksTab()
        self.timeline = TimelineTab(project)
        self.objects = ObjectsTab()
        for w, title in ((self.messages, 'Сообщения'), (self.tasks, 'Задачи'), (self.results, 'Результаты'),
                         (self.objects, 'Области различий'), (self.timeline, 'Временная шкала')):
            self.addTab(w, title)
        from PySide6.QtWidgets import QSizePolicy
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)   # высота задаётся панелью, не вкладкой

    def set_theme(self, name: str) -> None:
        self.messages.theme = self.timeline.bar.theme = name
        self.timeline.bar.update()
