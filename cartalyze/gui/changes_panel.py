"""Панель «Изменения»: список областей изменений результата, класс, площадь, статус проверки, миниатюры A/B.

Области — связные компоненты маски различий последнего анализа (это различия пикселей, а не подтверждённые
изменения местности). Статус проверки (подтверждено / отклонено / исправить) хранится в проекте:
``project.extra['change_review'] = {ключ_области: статус}``; ключ — bbox области «x,y,w,h».
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..i18n import N_, tr

STATUSES = (('confirmed', N_('Подтверждено')), ('rejected', N_('Отклонено')), ('fix', N_('Исправить')))
STATUS_TITLES = dict(STATUSES)
DEFAULT_CLASS = N_('изменение')
REVIEW_KEY = 'change_review'


def _pixmap(rgb: np.ndarray) -> QPixmap:
    a = np.ascontiguousarray(np.asarray(rgb)[..., :3].astype(np.uint8))
    h, w = a.shape[:2]
    return QPixmap.fromImage(QImage(a.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy())


def crop_with_box(rgb: np.ndarray | None, bbox, pad: int = 12) -> np.ndarray | None:
    """Фрагмент изображения вокруг bbox [x, y, w, h] с рамкой области (жёлтая, 1 пикс)."""
    if rgb is None:
        return None
    img = np.asarray(rgb)
    if img.ndim == 2:
        img = np.dstack([img] * 3)
    img = img[..., :3]
    if img.dtype != np.uint8:
        img = np.clip(img, 0, 255).astype(np.uint8)
    H, W = img.shape[:2]
    x, y, w, h = (int(v) for v in bbox)
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
    if x1 <= x0 or y1 <= y0:
        return None
    out = img[y0:y1, x0:x1].copy()
    bx0, by0 = x - x0, y - y0
    bx1, by1 = min(out.shape[1] - 1, bx0 + w), min(out.shape[0] - 1, by0 + h)
    colour = np.array([255, 214, 0], np.uint8)
    out[by0, bx0:bx1 + 1] = colour
    out[by1, bx0:bx1 + 1] = colour
    out[by0:by1 + 1, bx0] = colour
    out[by0:by1 + 1, bx1] = colour
    return out


class ChangesPanel(QWidget):
    select_change = Signal(int)          # индекс области в списке (0..N-1); bbox — region(index)['bbox']
    zoom_requested = Signal(list)        # bbox [x, y, w, h] в пикселях эталона для приближения карты
    changed = Signal()                   # изменён статус проверки (проект «грязный»)

    COLS = [N_('№'), N_('Класс'), N_('Площадь'), N_('Статус')]

    def __init__(self, project=None, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.result = None
        self.regions: list[dict] = []
        self.reference_rgb: np.ndarray | None = None
        self.registered_rgb: np.ndarray | None = None
        self.filter = QComboBox()
        self.filter.addItem(tr('Все области'), '')
        self.filter.addItem(tr('Не проверено'), 'none')
        for key, title in STATUSES:
            self.filter.addItem(tr(title), key)
        self.filter.currentIndexChanged.connect(self._render)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in self.COLS])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._selected)
        self.status_buttons: dict[str, QPushButton] = {}
        row = QGridLayout()                       # 2×2: помещается в правую панель при 1366 пикс.
        row.setHorizontalSpacing(6)
        row.setVerticalSpacing(6)
        for i, (key, title) in enumerate(STATUSES):
            b = QPushButton(tr(title))
            b.clicked.connect(lambda _c=False, k=key: self.set_status(self.current_index(), k))
            self.status_buttons[key] = b
            row.addWidget(b, i // 2, i % 2)
        self.reset_btn = QPushButton(tr('Сбросить'))
        self.reset_btn.setToolTip(tr('Снять статус проверки выбранной области'))
        self.reset_btn.clicked.connect(lambda: self.set_status(self.current_index(), None))
        n = len(STATUSES)
        row.addWidget(self.reset_btn, n // 2, n % 2)
        self.zoom_btn = QPushButton(tr('Показать на карте'))
        self.zoom_btn.clicked.connect(self._zoom)
        self.thumb_a, self.thumb_b = QLabel('A'), QLabel('B')
        for lab in (self.thumb_a, self.thumb_b):
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lab.setMinimumSize(120, 100)
            lab.setObjectName('muted')
        thumbs = QHBoxLayout()
        for title, lab in ((tr('Эпоха A (эталон)'), self.thumb_a), (tr('Эпоха B (совмещённая)'), self.thumb_b)):
            box = QVBoxLayout()
            cap = QLabel(title)
            cap.setObjectName('muted')
            box.addWidget(cap)
            box.addWidget(lab, 1)
            thumbs.addLayout(box)
        self.details = QLabel('')
        self.details.setWordWrap(True)
        self.summary = QLabel(tr('Нет результата: выполните анализ.'))
        self.summary.setObjectName('muted')
        self.summary.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.addWidget(self.filter)
        lay.addWidget(self.table, 1)
        lay.addLayout(row)
        lay.addWidget(self.zoom_btn)
        lay.addLayout(thumbs)
        lay.addWidget(self.details)
        lay.addWidget(self.summary)
        self._rows: list[int] = []
        self._sync_buttons()

    # ---- данные ------------------------------------------------------------
    def set_result(self, project, result, reference_rgb: np.ndarray | None = None) -> None:
        """Показать области изменений результата. reference_rgb — эталон (иначе читается из проекта)."""
        from ..objects import change_regions
        self.project, self.result = project, result
        self.regions = []
        self.reference_rgb = reference_rgb
        self.registered_rgb = None
        if result is None or getattr(result, 'changes', None) is None:
            self.summary.setText(tr('Нет результата: выполните анализ.'))
            self._render()
            return
        min_px = max(1, int(getattr(result.params, 'min_area', 1) or 1))
        self.regions = change_regions(result.changes, result.georef, min_pixels=min_px)
        classes = self._semantic_classes(result.changes.shape)
        for reg, cls in zip(self.regions, classes, strict=True):
            reg['class'] = cls
        self.registered_rgb = getattr(result, 'registered', None)
        if self.reference_rgb is None:
            self.reference_rgb = self._load_reference()
        self._render()

    def _load_reference(self) -> np.ndarray | None:
        if self.project is None:
            return None
        layer = self.project.layer_by_role('reference')
        if layer is None or not layer.exists():
            return None
        try:
            from ..io_raster import RasterData, to_rgb_u8
            data = self.project.get_data(layer.id)
            return to_rgb_u8(data) if isinstance(data, RasterData) else None
        except Exception:  # noqa: BLE001 — без миниатюры панель продолжает работать
            return None

    def _semantic_classes(self, shape) -> list[str | None]:
        """Классы из слоя объектов (студия «Объекты»), если он построен на эталоне в тех же пикселях."""
        none = [None] * len(self.regions)
        if self.project is None or not self.regions:
            return none
        saved = self.project.extra.get('objects_editor') or {}
        ref = self.project.layer_by_role('reference')
        if not saved or ref is None or saved.get('raster_layer') != ref.id:
            return none
        try:
            from ..editing import AnnotationEditor
            from ..semantics import region_classes
            objs = AnnotationEditor.from_dict(saved).effective_objects()
            return region_classes(self.regions, objs, shape)
        except Exception:  # noqa: BLE001 — повреждённый слой объектов: классы не назначаются
            return none

    def has_semantics(self) -> bool:
        return any(r.get('class') for r in self.regions)

    def region(self, index: int) -> dict:
        return self.regions[index]

    def review(self) -> dict:
        if self.project is None:
            return {}
        rv = self.project.extra.get(REVIEW_KEY)
        if not isinstance(rv, dict):
            rv = {}
        return rv

    def status_of(self, index: int) -> str | None:
        return self.review().get(self.regions[index]['key'])

    def set_status(self, index: int, status: str | None) -> None:
        """Записать статус проверки области в project.extra['change_review'] (None — снять)."""
        if self.project is None or not 0 <= index < len(self.regions):
            return
        if status is not None and status not in STATUS_TITLES:
            raise ValueError(tr('Статус: {statuses}', statuses=tuple(STATUS_TITLES)))
        rv = dict(self.review())
        key = self.regions[index]['key']
        if status is None:
            rv.pop(key, None)
        else:
            rv[key] = status
        self.project.extra[REVIEW_KEY] = rv
        self.project.dirty = True
        self._render(keep=index)
        self.changed.emit()

    # ---- показ ---------------------------------------------------------------
    def _area_text(self, reg: dict) -> str:
        from ..statistics import format_area, format_number
        if reg.get('area_m2') is not None:
            return format_area(reg['area_m2'])
        return tr('{value} пикс.', value=format_number(reg['pixels']))

    def _class_text(self, reg: dict) -> str:
        from ..semantics import CLASS_TITLES_RU
        cls = reg.get('class')
        return tr(CLASS_TITLES_RU.get(cls, cls)) if cls else tr(DEFAULT_CLASS)

    def _render(self, *_a, keep: int | None = None) -> None:
        if keep is None:
            keep = self.current_index()
        flt = self.filter.currentData()
        rv = self.review()
        self._rows = []
        for i, reg in enumerate(self.regions):
            st = rv.get(reg['key'])
            if (flt == 'none' and st is not None) or (flt and flt != 'none' and st != flt):
                continue
            self._rows.append(i)
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._rows))
        for r, i in enumerate(self._rows):
            reg = self.regions[i]
            st = rv.get(reg['key'])
            for c, text in enumerate((str(reg['id']), self._class_text(reg), self._area_text(reg),
                                      tr(STATUS_TITLES.get(st, N_('не проверено'))))):
                self.table.setItem(r, c, QTableWidgetItem(text))
        if keep in self._rows:
            self.table.selectRow(self._rows.index(keep))
        self.table.blockSignals(False)
        if self.result is not None:
            counts = {k: sum(1 for reg in self.regions if rv.get(reg['key']) == k) for k, _ in STATUSES}
            note = '' if self.has_semantics() else \
                ' ' + tr('Классы не определены: постройте объекты на эталоне в студии «Объекты».')
            self.summary.setText(tr('Областей: {n}; подтверждено {confirmed}, отклонено {rejected}, исправить {fix}. '
                                    'Это различия пикселей, а не подтверждённые изменения местности.',
                                    n=len(self.regions), confirmed=counts['confirmed'],
                                    rejected=counts['rejected'], fix=counts['fix']) + note)
        self._show_details()
        self._sync_buttons()

    def current_index(self) -> int:
        r = self.table.currentRow()
        sel = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if sel:
            r = sel[0].row()
        return self._rows[r] if 0 <= r < len(self._rows) else -1

    def select(self, index: int) -> None:
        """Выбрать область по индексу (например, по щелчку на карте)."""
        if index in self._rows:
            self.table.selectRow(self._rows.index(index))

    def _selected(self) -> None:
        i = self.current_index()
        self._show_details()
        self._sync_buttons()
        if i >= 0:
            self.select_change.emit(i)

    def _zoom(self) -> None:
        i = self.current_index()
        if i >= 0:
            self.zoom_requested.emit(list(self.regions[i]['bbox']))

    def _show_details(self) -> None:
        i = self.current_index()
        if i < 0:
            self.details.setText('')
            for lab, t in ((self.thumb_a, 'A'), (self.thumb_b, 'B')):
                lab.setPixmap(QPixmap())
                lab.setText(t)
            return
        reg = self.regions[i]
        x, y, w, h = reg['bbox']
        self.details.setText(tr('Область №{id}: {cls}, площадь {area}; рамка x {x}, y {y}, {w}×{h} пикс; '
                                'вершин контура {n}.', id=reg['id'], cls=self._class_text(reg),
                                area=self._area_text(reg), x=x, y=y, w=w, h=h, n=len(reg['polygon'])))
        for lab, img in ((self.thumb_a, self.reference_rgb), (self.thumb_b, self.registered_rgb)):
            crop = crop_with_box(img, reg['bbox'])
            if crop is None:
                lab.setPixmap(QPixmap())
                lab.setText(tr('нет изображения'))
            else:
                lab.setPixmap(_pixmap(crop).scaled(160, 130, Qt.AspectRatioMode.KeepAspectRatio,
                                                   Qt.TransformationMode.SmoothTransformation))

    def _sync_buttons(self) -> None:
        ok = self.current_index() >= 0 and self.project is not None
        for b in (*self.status_buttons.values(), self.reset_btn, self.zoom_btn):
            b.setEnabled(ok)
            if not ok:
                b.setToolTip(tr('Выберите область изменений в таблице'))
                b.setProperty('selectionHint', True)
            elif b.property('selectionHint'):
                b.setToolTip('')
                b.setProperty('selectionHint', False)
