"""Панель «Измерения»: инструменты расстояния, площади и азимута, журнал измерений, копирование и
сохранение измерения аннотацией проекта.

Вычисления — чистые функции :func:`cartalyze.statistics.measure_distance`, :func:`measure_area`,
:func:`measure_azimuth` (геодезически через pyproj.Geod при известной CRS, иначе в пикселях); здесь они
переэкспортированы для удобства.
"""
from __future__ import annotations

import time

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..i18n import N_, tr
from ..statistics import format_quantity, measure_area, measure_azimuth, measure_distance
from .layouts import ResponsiveRow

__all__ = ['MeasurePanel', 'measure', 'measure_area', 'measure_azimuth', 'measure_distance']

KIND_TITLES = {'distance': N_('Расстояние'), 'area': N_('Площадь'), 'azimuth': N_('Азимут')}
MIN_POINTS = {'distance': 2, 'area': 3, 'azimuth': 2}


def measure(kind: str, points, georef=None) -> dict:
    """Измерение по точкам (непрерывные пиксельные координаты эталона)."""
    if kind == 'distance':
        return measure_distance(points, georef)
    if kind == 'area':
        return measure_area(points, georef)
    if kind == 'azimuth':
        pts = list(points)
        if len(pts) < 2:
            raise ValueError(tr('Для азимута нужны две точки'))
        return measure_azimuth(pts[0], pts[-1], georef)
    raise ValueError(tr('Вид измерения: {kinds}', kinds=tuple(KIND_TITLES)))


class MeasurePanel(QWidget):
    request_tool = Signal(object)          # 'distance' | 'area' | 'azimuth' | None (снять инструмент)
    save_as_annotation = Signal(dict)      # созданная аннотация проекта

    COLS = [N_('№'), N_('Тип'), N_('Значение'), N_('Точек'), N_('Метод')]

    def __init__(self, project=None, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.records: list[dict] = []
        self.active: str | None = None
        self.tool_buttons: dict[str, QPushButton] = {}
        tools = ResponsiveRow()
        for key, title in KIND_TITLES.items():
            b = QPushButton(tr(title))
            b.setCheckable(True)
            b.setToolTip({'distance': tr('Щелчки по карте: вершины ломаной; двойной щелчок — завершить'),
                          'area': tr('Щелчки по карте: вершины многоугольника (≥ 3); двойной щелчок — завершить'),
                          'azimuth': tr('Два щелчка: начало и конец направления')}[key])
            b.clicked.connect(lambda checked, k=key: self.set_tool(k if checked else None))
            self.tool_buttons[key] = b
            tools.addWidget(b)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in self.COLS])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # значения («78,56 га; периметр 3,56 км») — целиком; в узкой панели — горизонтальная прокрутка
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._sync_buttons)
        self.copy_btn = QPushButton(tr('Копировать'))
        self.copy_btn.setToolTip(tr('Копировать выбранные измерения (или весь журнал) в буфер обмена'))
        self.copy_btn.clicked.connect(self.copy)
        self.save_btn = QPushButton(tr('Сохранить как аннотацию'))
        self.save_btn.clicked.connect(self.save_selected)
        self.clear_btn = QPushButton(tr('Очистить журнал'))
        self.clear_btn.clicked.connect(self.clear)
        self.status = QLabel(tr('Выберите инструмент и отметьте точки на эталоне.'))
        self.status.setObjectName('muted')
        self.status.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.addLayout(tools)
        lay.addWidget(self.table, 1)
        row = ResponsiveRow()
        for b in (self.copy_btn, self.save_btn, self.clear_btn):
            row.addWidget(b)
        lay.addLayout(row)
        lay.addWidget(self.status)
        self._sync_buttons()

    def set_project(self, project) -> None:
        """Связать панель с проектом (аннотации сохраняются в него); журнал измерений очищается."""
        self.project = project
        self.clear()

    # ---- инструменты ---------------------------------------------------------
    def set_tool(self, kind: str | None) -> None:
        """Включить инструмент (или снять при None) и сообщить окну через request_tool."""
        if kind is not None and kind not in KIND_TITLES:
            raise ValueError(tr('Инструмент: {kinds}', kinds=tuple(KIND_TITLES)))
        self.active = kind
        for k, b in self.tool_buttons.items():
            b.blockSignals(True)
            b.setChecked(k == kind)
            b.blockSignals(False)
        self.status.setText(tr('Инструмент снят.') if kind is None else
                            tr('{title}: отметьте не менее {n} точек на эталоне.', title=tr(KIND_TITLES[kind]),
                               n=MIN_POINTS[kind]))
        self.request_tool.emit(kind)

    # ---- журнал --------------------------------------------------------------
    def add_measurement(self, kind: str, points, value: float, unit: str, method: str = '', **extra) -> dict:
        """Добавить измерение в журнал. points — пиксельные координаты эталона [[x, y], ...]."""
        if kind not in KIND_TITLES:
            raise ValueError(tr('Вид измерения: {kinds}', kinds=tuple(KIND_TITLES)))
        rec = {'id': len(self.records) + 1, 'kind': kind, 'points': [[float(x), float(y)] for x, y in points],
               'value': float(value), 'unit': unit, 'method': method, 'time': time.strftime('%Y-%m-%dT%H:%M:%S')}
        rec.update(extra)
        self.records.append(rec)
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c, text in enumerate((str(rec['id']), tr(KIND_TITLES[kind]), self.value_text(rec),
                                  str(len(rec['points'])), tr(method))):
            self.table.setItem(r, c, QTableWidgetItem(text))
        self.table.selectRow(r)
        self.status.setText(f'{tr(KIND_TITLES[kind])}: {self.value_text(rec)}')
        self._sync_buttons()
        return rec

    def measure_points(self, kind: str, points, georef=None) -> dict:
        """Вычислить измерение по точкам и добавить его в журнал (для обработчика щелчков по карте)."""
        m = measure(kind, points, georef)
        extra = {k: v for k, v in m.items() if k not in ('kind', 'value', 'unit', 'method')}
        return self.add_measurement(kind, points, m['value'], m['unit'], m['method'], **extra)

    @staticmethod
    def value_text(rec: dict) -> str:
        text = format_quantity(rec['value'], rec['unit'])
        if rec['kind'] == 'area' and rec.get('perimeter') is not None:
            text = tr('{base}; периметр {value}', base=text,
                      value=format_quantity(rec['perimeter'], rec.get('perimeter_unit', '')))
        if rec['kind'] == 'azimuth' and rec.get('distance') is not None:
            text = tr('{base}; длина {value}', base=text,
                      value=format_quantity(rec['distance'], rec.get('distance_unit', '')))
        return text

    def selected_records(self) -> list[dict]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.records[r] for r in rows if 0 <= r < len(self.records)]

    def as_text(self, records: list[dict] | None = None) -> str:
        recs = self.records if records is None else records
        lines = ['\t'.join([tr(c) for c in self.COLS] + [tr('Точки (пикс.)')])]
        for rec in recs:
            pts = '; '.join(f'{x:.1f} {y:.1f}' for x, y in rec['points'])
            lines.append('\t'.join([str(rec['id']), tr(KIND_TITLES[rec['kind']]), self.value_text(rec),
                                    str(len(rec['points'])), tr(rec['method']), pts]))
        return '\n'.join(lines)

    def copy(self) -> str:
        recs = self.selected_records() or self.records
        if not recs:
            self.status.setText(tr('Журнал пуст: копировать нечего.'))
            return ''
        text = self.as_text(recs)
        QApplication.clipboard().setText(text)
        self.status.setText(tr('Скопировано измерений: {n}', n=len(recs)))
        return text

    def save_selected(self) -> list[dict]:
        """Сохранить выбранные измерения аннотациями проекта: площадь — область интереса (охватывающий
        прямоугольник), расстояние и азимут — заметка в первой точке. Текст содержит значение."""
        recs = self.selected_records()
        if not recs:
            self.status.setText(tr('Выберите измерение в журнале.'))
            return []
        if self.project is None:
            self.status.setText(tr('Нет открытого проекта: аннотации сохранить некуда.'))
            return []
        out = []
        for rec in recs:
            text = f'{tr(KIND_TITLES[rec["kind"]])}: {self.value_text(rec)}'
            xs = [p[0] for p in rec['points']]
            ys = [p[1] for p in rec['points']]
            if rec['kind'] == 'area' and max(xs) > min(xs) and max(ys) > min(ys):
                ann = self.project.add_annotation('roi', (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)), text)
            else:
                ann = self.project.add_annotation('note', (xs[0], ys[0], 0, 0), text)
            rec['annotation_id'] = ann['id']
            out.append(ann)
            self.save_as_annotation.emit(ann)
        self.status.setText(tr('Сохранено аннотаций: {n}', n=len(out)))
        return out

    def clear(self) -> None:
        self.records = []
        self.table.setRowCount(0)
        self.status.setText(tr('Журнал очищен.'))
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.copy_btn.setEnabled(bool(self.records))
        self.clear_btn.setEnabled(bool(self.records))
        self.save_btn.setEnabled(bool(self.selected_records()) and self.project is not None)
