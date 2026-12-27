"""Боковые панели: слои, регистрация, сравнение, исследования, помощник."""
from __future__ import annotations

import json
import time

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..analysis import METHOD_NOTES, METHODS, engine_status
from ..i18n import N_, num, tr
from ..project import ROLES, Project, ProjectError
from .icons import icon
from .layouts import PageScroll, ResponsiveRow, adaptive_form, responsive_row, set_available

ROLE_TITLES = {'reference': N_('Эталон'), 'moving': N_('Совмещаемая'), 'truth': N_('Эталон изменений'),
               'dem': N_('Модель высот (DEM)'), 'other': N_('Прочее')}
ROLE_SHORT = {'reference': N_('Эталон'), 'moving': N_('Совмещ.'), 'truth': N_('Истина'), 'dem': 'DEM', 'other': '—'}
METHOD_TITLES = {'baseline': N_('Базовый'), 'refined': N_('Уточнённый (P4.3)'),
                 'matched': N_('Компенсация интерполяции (P4.4, эксперим.)'),
                 'adaptive': N_('Адаптивный (P4.5, эксперим.)'),
                 'robust': N_('Устойчивый (2.0)')}
EXPORT_TITLES = {'png': N_('PNG — наложение'), 'jpeg': N_('JPEG — наложение'), 'geotiff': N_('GeoTIFF — маска'),
                 'geojson': N_('GeoJSON — области'), 'csv': N_('CSV — области'), 'json': N_('JSON — полный отчёт'),
                 'html': N_('HTML — отчёт'), 'difference': N_('PNG — карта различий'),
                 'heatmap': N_('PNG — тепловая карта')}
TRANSFORM_MODELS = (('affine', N_('Аффинная · 6')), ('homography', N_('Проективная · 8')))

GROUP_A, GROUP_B = N_('Карта A'), N_('Карта B')
GROUP_VECTOR, GROUP_RESULTS, GROUP_OTHER = N_('Векторные данные'), N_('Результаты'), N_('Прочие данные')


def hbox(*widgets) -> ResponsiveRow:
    """Ряд кнопок панели: в одну строку, а при нехватке ширины (125–200 %, узкая панель) — с переносом."""
    return responsive_row(*widgets)


def menu_button(title: str, items, slot) -> QToolButton:
    """Кнопка с выпадающим меню (вместо выпадающих списков, работавших как кнопки).

    items: [(текст, ключ)]; выбор пункта вызывает slot(ключ).
    """
    btn = QToolButton()
    btn.setText(title)
    btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    menu = QMenu(btn)
    for text, key in items:
        act = menu.addAction(text)
        act.setData(key)
        act.triggered.connect(lambda _c=False, k=key: slot(k))
    btn.setMenu(menu)
    return btn


def _year(date: str) -> str:
    text = str(date or '').strip()
    return text[:4] if len(text) >= 4 and text[:4].isdigit() else ''


def layer_group(project: Project, layer) -> str:
    """Группа слоя в панели: Layer.group, если задана; иначе по роли/эпохе/типу."""
    custom = str(getattr(layer, 'group', '') or '').strip()
    if custom:
        return custom
    year = _year(layer.date)
    epochs = getattr(project, 'epochs', {}) or {}
    if layer.kind == 'vector':
        return tr(GROUP_VECTOR)
    if layer.role == 'reference' or (epochs.get('a') == layer.id and layer.role == 'other'):
        return tr(GROUP_A) + (f' · {year}' if year else '')
    if layer.role == 'moving' or (epochs.get('b') == layer.id and layer.role == 'other'):
        return tr(GROUP_B) + (f' · {year}' if year else '')
    if layer.role == 'truth' or (layer.info or {}).get('derived'):
        return tr(GROUP_RESULTS)
    if year:
        return tr('Эпоха · {year}', year=year)
    return tr(GROUP_OTHER)


def _group_rank(name: str) -> int:
    if name.startswith(tr(GROUP_A)):
        return 0
    if name.startswith(tr(GROUP_B)):
        return 1
    if name.startswith(tr('Эпоха')):
        return 2
    if name == tr(GROUP_VECTOR):
        return 4
    if name == tr(GROUP_RESULTS):
        return 5
    if name == tr(GROUP_OTHER):
        return 6
    return 3                                    # пользовательские группы


def grouped_layers(project: Project) -> list[tuple[str, list]]:
    """[(группа, [слои в порядке проекта])] в порядке: A, B, эпохи, свои, векторы, результаты, прочее."""
    groups: dict[str, list] = {}
    for layer in project.layers:
        groups.setdefault(layer_group(project, layer), []).append(layer)
    order = {name: i for i, name in enumerate(groups)}
    return sorted(groups.items(), key=lambda kv: (_group_rank(kv[0]), order[kv[0]]))


def _short_sha(sha: str) -> str:
    return f'sha256 {sha[:4]}…{sha[-4:]}' if sha else tr('не вычислена')


class _LayerTree(QTreeWidget):
    """Дерево слоёв с группами. Группы — верхний уровень, слои — дочерние элементы."""

    def __init__(self, panel: LayerPanel) -> None:
        super().__init__()
        self._panel = panel

    def layer_items(self) -> list[QTreeWidgetItem]:
        """Элементы слоёв в порядке проекта (без заголовков групп)."""
        by_id = {}
        root = self.invisibleRootItem()
        for g in range(root.childCount()):
            grp = root.child(g)
            for c in range(grp.childCount()):
                it = grp.child(c)
                by_id[it.data(0, Qt.ItemDataRole.UserRole)] = it
        return [by_id[x.id] for x in self._panel.project.layers if x.id in by_id]

    def topLevelItem(self, index: int):              # noqa: N802 — совместимость с прежним плоским списком
        """Совместимость: index-й СЛОЙ в порядке проекта (заголовки групп не считаются).

        Заголовки групп доступны через invisibleRootItem().child(i).
        """
        items = self.layer_items()
        return items[index] if 0 <= index < len(items) else None


class LayerPanel(QWidget):
    changed = Signal()          # состав, видимость, порядок или роль
    add_raster = Signal()
    add_vector = Signal()

    icon_color = '#8b95a3'

    def __init__(self, project: Project, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.tree = _LayerTree(self)
        self.tree.setHeaderLabels([tr('Слой'), tr('Роль'), tr('Непр.')])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        # растягивается имя слоя; растяжение последнего столбца (по умолчанию в QTreeView) при скрытых «Роль/Непр.»
        # раздувало столбец имени шире видимой области — имена срезались без многоточия
        self.tree.header().setStretchLastSection(False)
        for col, width in ((1, 62), (2, 40)):
            self.tree.header().setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.tree.header().resizeSection(col, width)
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(10)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        self.role = QComboBox()
        for r in ROLES:
            self.role.addItem(tr(ROLE_TITLES[r]), r)
        self.role.activated.connect(self._role_chosen)
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.opacity.setValue(100)
        self.opacity.valueChanged.connect(self._opacity_changed)
        self.info = QLabel('')
        self.info.setObjectName('muted')
        self.info.setWordWrap(True)
        # компактные кнопки (помещаются в панель шириной 200 пикс.): «Добавить» с меню, убрать, выше, ниже
        row = QHBoxLayout()
        row.setSpacing(4)
        self.add_btn = QToolButton()
        self.add_btn.setText(tr('Добавить'))
        self.add_btn.setToolTip(tr('Добавить слой: растровая карта или GeoJSON'))
        self.add_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        add_menu = QMenu(self.add_btn)
        add_menu.addAction(tr('Растровая карта…'), self.add_raster.emit)
        add_menu.addAction(tr('Векторы GeoJSON…'), self.add_vector.emit)
        self.add_btn.setMenu(add_menu)
        row.addWidget(self.add_btn)
        row.addStretch(1)
        buttons = {
            N_('Карта…'): (self.add_raster.emit, N_('Добавить растровую карту'), None),
            'GeoJSON…': (self.add_vector.emit, N_('Добавить векторы GeoJSON'), None),
            N_('Убрать'): (self._remove, N_('Убрать выбранный слой из проекта (файл на диске не удаляется)'), 'x'),
            '▲': (lambda: self._move(-1), '', None), '▼': (lambda: self._move(1), '', None)}
        self.buttons = {}
        for title, (fn, tip, ic) in buttons.items():
            b = QToolButton()
            b.setText('' if ic else tr(title))
            if ic:
                b.setIcon(icon(ic, self.icon_color, 16))
            b.setToolTip(tr(tip or title))
            # ширина — по тексту и шрифту системы (на Linux DejaVu «▲» шире: 28 < 32 пикс. — сборка в Ubuntu)
            b.setFixedHeight(26)                  # ширина — по sizeHint после применения стиля и шрифта
            b.setMinimumWidth(28)
            b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            b.clicked.connect(fn)
            self.buttons[title] = b
            if title in (N_('Карта…'), 'GeoJSON…'):
                b.hide()                          # доступны через меню «Добавить»; объекты оставлены для совместимости
            else:
                row.addWidget(b)
        self.buttons['▲'].setToolTip(tr('Выше внутри группы (на границе группы — выше в порядке отрисовки)'))
        self.buttons['▼'].setToolTip(tr('Ниже внутри группы (на границе группы — ниже в порядке отрисовки)'))
        form = adaptive_form()
        form.addRow(tr('Роль'), self.role)
        form.addRow(tr('Непрозрачность'), self.opacity)
        # свойства выбранного слоя
        self.props: dict[str, QLabel] = {}
        props = adaptive_form()
        for key, title in (('source', N_('Источник')), ('crs', 'CRS'), ('size', N_('Размер')), ('extent', N_('Охват')),
                           ('sha256', N_('Контрольная сумма'))):
            lab = QLabel('—')
            lab.setWordWrap(True)
            lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.props[key] = lab
            props.addRow(tr(title), lab)
        self.meta_btn = QPushButton(tr('Метаданные…'))
        self.meta_btn.clicked.connect(self.show_metadata)
        head = QLabel(tr('СВОЙСТВА СЛОЯ'))
        head.setObjectName('panelhead')
        lay = QVBoxLayout(self)
        lay.addWidget(self.tree, 1)
        lay.addLayout(row)
        lay.addLayout(form)
        lay.addWidget(head)
        lay.addLayout(props)
        lay.addWidget(self.meta_btn)
        lay.addWidget(self.info)
        self._details = [head, self.meta_btn, self.info, *self.props.values()]
        self._props_form = props
        self.refresh()

    NARROW_WIDTH = 300

    def resizeEvent(self, event) -> None:
        """В узкой панели столбцы «Роль»/«Непр.» скрываются, чтобы имя слоя читалось целиком
        (роль видна в названии группы, роль и непрозрачность — в подсказке и под списком)."""
        super().resizeEvent(event)
        narrow = self.width() < self.NARROW_WIDTH
        for col in (1, 2):
            if self.tree.isColumnHidden(col) != narrow:
                self.tree.setColumnHidden(col, narrow)

    def set_details_visible(self, on: bool) -> None:
        """Скрыть блок «Свойства слоя» (в оболочке 2.0 свойства показываются в правой панели)."""
        for w in self._details:
            w.setVisible(on)
        for i in range(self._props_form.rowCount()):
            lab = self._props_form.itemAt(i, QFormLayout.ItemRole.LabelRole)
            if lab is not None and lab.widget() is not None:
                lab.widget().setVisible(on)

    def selected_id(self) -> str | None:
        items = self.tree.selectedItems()
        return items[0].data(0, Qt.ItemDataRole.UserRole) if items else None

    def refresh(self) -> None:
        keep = self.selected_id()
        self.tree.blockSignals(True)
        self.tree.clear()
        bold = QFont()
        bold.setBold(True)
        for name, layers in grouped_layers(self.project):
            grp = QTreeWidgetItem([f'{name}  ({len(layers)})', '', ''])
            grp.setFlags(Qt.ItemFlag.ItemIsEnabled)
            grp.setFont(0, bold)
            grp.setData(0, Qt.ItemDataRole.UserRole, None)
            grp.setData(0, Qt.ItemDataRole.UserRole + 1, name)
            grp.setToolTip(0, name)
            self.tree.addTopLevelItem(grp)
            grp.setFirstColumnSpanned(True)               # имя группы — на всю ширину, без «…»
            for layer in layers:
                it = QTreeWidgetItem([layer.name + ('' if layer.exists() else tr('  (нет файла)')),
                                      tr(ROLE_SHORT.get(layer.role, layer.role)), f'{round(layer.opacity * 100)}%'])
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(0, Qt.CheckState.Checked if layer.visible else Qt.CheckState.Unchecked)
                it.setData(0, Qt.ItemDataRole.UserRole, layer.id)
                it.setIcon(0, icon('raster' if layer.kind == 'raster' else 'vector', self.icon_color, 16))
                it.setToolTip(0, f'{layer.name} · {tr(ROLE_SHORT.get(layer.role, layer.role))} · {round(layer.opacity * 100)}%\n'
                                 f'{layer.path}\n' + tr('Флажок — видимость слоя'))
                grp.addChild(it)
                if layer.id == keep:
                    it.setSelected(True)
            grp.setExpanded(True)
        self.tree.blockSignals(False)
        self._selection_changed()

    def group_names(self) -> list[str]:
        return [name for name, _ in grouped_layers(self.project)]

    def _item_changed(self, item, _col) -> None:
        lid = item.data(0, Qt.ItemDataRole.UserRole)
        if lid is None:
            return
        self.project.set_visible(lid, item.checkState(0) == Qt.CheckState.Checked)
        self.changed.emit()

    def _selection_changed(self) -> None:
        lid = self.selected_id()
        self.role.setEnabled(lid is not None)
        self.opacity.setEnabled(lid is not None)
        self.meta_btn.setEnabled(lid is not None)
        for key in (N_('Убрать'), '▲', '▼'):
            set_available(self.buttons[key], lid is not None, tr('Выберите слой в списке'))
        if lid is None:
            self.info.setText(tr('Выберите слой'))
            for lab in self.props.values():
                lab.setText('—')
            return
        layer = self.project.layer(lid)
        self.role.setCurrentIndex(ROLES.index(layer.role))
        self.opacity.blockSignals(True)
        self.opacity.setValue(round(layer.opacity * 100))
        self.opacity.blockSignals(False)
        self.info.setText(tr('Группа: {group}', group=layer_group(self.project, layer)))
        for key, value in self.layer_properties(lid).items():
            if key in self.props:
                self.props[key].setText(value)
        self.props['sha256'].setToolTip(layer.sha256 or '')
        self.props['source'].setToolTip(layer.path)

    def layer_properties(self, layer_id: str) -> dict[str, str]:
        """Свойства слоя для показа: источник, CRS, размер, охват, контрольная сумма (строки)."""
        from pathlib import Path

        from ..statistics import format_number
        layer = self.project.layer(layer_id)
        info = layer.info or {}
        out = {'source': Path(layer.path).name + ('' if layer.exists() else tr(' — файл не найден')),
               'crs': tr('не задана'), 'size': '—', 'extent': '—', 'sha256': _short_sha(layer.sha256)}
        if layer.kind == 'raster':
            w, h = info.get('width'), info.get('height')
            if w and h:
                out['size'] = tr('{w} × {h} пикс · каналов {bands}', w=format_number(w), h=format_number(h),
                                 bands=info.get('bands', '?'))
            geo = None
            if layer.exists():
                try:
                    geo = self.project.georef_of(layer.id)
                except (ProjectError, OSError, ValueError):
                    geo = None
            if geo is not None:
                out['crs'] = geo.crs or tr('не задана (есть только аффинная привязка)')
                if w and h:
                    b = geo.bounds(int(w), int(h))
                    out['extent'] = ', '.join(f'{v:.6g}' for v in b) + ' (W, S, E, N)'
                    sx, sy = geo.pixel_size
                    out['size'] += tr(' · пиксель {sx:.4g}×{sy:.4g}', sx=sx, sy=sy)
            else:
                out['extent'] = tr('нет привязки (пиксельные координаты)')
        else:
            out['crs'] = info.get('crs') or tr('не задана')
            out['size'] = tr('объектов: {n}', n=format_number(info.get('features', 0)))
            if layer.exists():
                try:
                    data = self.project.get_data(layer.id)
                    bounds = [f.geometry.bounds for f in data.features if f.geometry is not None]
                    if bounds:
                        out['extent'] = ', '.join(f'{v:.6g}' for v in (min(b[0] for b in bounds), min(b[1] for b in bounds),
                                                                       max(b[2] for b in bounds), max(b[3] for b in bounds)))
                except Exception:  # noqa: BLE001 — охват необязателен, ошибки чтения видны в каталоге источников
                    out['extent'] = tr('не удалось прочитать')
        return out

    def metadata_text(self, layer_id: str) -> str:
        layer = self.project.layer(layer_id)
        data = {tr('Имя'): layer.name, tr('Файл'): layer.path,
                tr('Тип'): tr('растр') if layer.kind == 'raster' else tr('вектор'),
                tr('Роль'): tr(ROLE_TITLES.get(layer.role, layer.role)),
                tr('Группа'): layer_group(self.project, layer),
                tr('Дата материала'): layer.date or tr('не указана'), tr('Размер файла, байт'): layer.size,
                'SHA-256': layer.sha256 or tr('не вычислена'), tr('Видимость'): layer.visible,
                tr('Непрозрачность'): layer.opacity, tr('Сведения источника'): layer.info}
        data.update({tr('Свойство: {name}', name=k): v for k, v in self.layer_properties(layer_id).items()})
        return json.dumps(data, ensure_ascii=False, indent=2, default=str)

    def show_metadata(self) -> None:
        lid = self.selected_id()
        if lid is None:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(tr('Метаданные слоя'))
        dlg.resize(560, 420)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setPlainText(self.metadata_text(lid))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(dlg.reject)
        lay = QVBoxLayout(dlg)
        lay.addWidget(text)
        lay.addWidget(bb)
        self._meta_dialog = dlg
        dlg.open()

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
            for it in self.tree.selectedItems():
                it.setText(2, f'{value}%')
            self.changed.emit()

    def _remove(self) -> None:
        lid = self.selected_id()
        if lid:
            self.project.remove_layer(lid)
            self.refresh()
            self.changed.emit()

    def _move(self, delta: int) -> None:
        """Сдвиг внутри группы: к соседнему слою той же группы; на границе группы — на одну позицию в общем
        порядке отрисовки (группы — способ показа, порядок проекта задаёт порядок отрисовки)."""
        lid = self.selected_id()
        if not lid:
            return
        layers = self.project.layers
        layer = self.project.layer(lid)
        idx = layers.index(layer)
        group = layer_group(self.project, layer)
        rng = range(idx - 1, -1, -1) if delta < 0 else range(idx + 1, len(layers))
        target = next((i for i in rng if layer_group(self.project, layers[i]) == group), None)
        if target is None:
            target = idx + (1 if delta > 0 else -1)
        if not 0 <= target < len(layers) or target == idx:
            return
        self.project.move_layer(lid, target)
        self.refresh()
        self.changed.emit()


class ResidualBars(QWidget):
    """Остаточная ошибка каждой пары точек: полосы, отбракованные RANSAC — красным."""

    def __init__(self) -> None:
        super().__init__()
        self.items: list[tuple[str, float, bool, bool]] = []   # подпись, ошибка, принята, контрольная
        self.theme = 'dark'
        self.setMinimumHeight(60)

    def set_items(self, items) -> None:
        self.items = list(items)
        self.setMinimumHeight(max(60, 16 * len(self.items) + 10))
        self.update()

    def paintEvent(self, _e) -> None:
        from .theme import PALETTES
        pal = PALETTES.get(self.theme, PALETTES['dark'])
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.setPen(QColor(pal['dim']))
        if not self.items:
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, tr('Ошибки пар появятся после анализа'))
            return
        top = max(e for _, e, _, _ in self.items) or 1.0
        for i, (label, err, ok, control) in enumerate(self.items):
            y = 4 + i * 16
            p.setPen(QColor(pal['dim']))
            p.drawText(QRectF(2, y, 44, 14), Qt.AlignmentFlag.AlignLeft, label)
            bw = (w - 110) * err / top
            colour = pal['err'] if not ok else (pal['blue'] if control else pal['accent'])
            p.fillRect(QRectF(48, y + 3, max(1.0, bw), 9), QColor(colour))
            p.setPen(QColor(pal['text']))
            p.drawText(QRectF(52 + bw, y, 60, 14), Qt.AlignmentFlag.AlignLeft,
                       f'{err:.2f}' + ('' if ok else ' ✕'))


class RegistrationPanel(QWidget):
    points_changed = Signal()
    pick_toggled = Signal(bool)
    transform_saved = Signal()

    COLS = [N_('Тип'), N_('Совм. X'), N_('Совм. Y'), N_('Эт. X'), N_('Эт. Y'), N_('Ошибка')]

    def __init__(self, project: Project, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.last_matrix = None
        self.last_inliers: list[bool] | None = None
        # полный список режимов (для совместимости: main_window читает mode.currentData())
        self.mode = QComboBox()
        self.mode.addItem(tr('Ручная (контрольные точки)'), 'manual')
        self.mode.addItem(tr('Автоматическая ORB + RANSAC'), 'orb')
        self.mode.addItem(tr('Автоматическая SIFT + RANSAC'), 'sift')
        self.mode.addItem(tr('Сохранённое преобразование'), 'saved')
        self.mode.addItem(tr('По координатам (геопривязка карт)'), 'georef')
        self.mode.hide()
        self.mode.currentIndexChanged.connect(self._mode_changed)
        # сегментированный переключатель Ручная / Авто
        self.seg_manual = QPushButton(tr('Ручная'))
        self.seg_auto = QPushButton(tr('Авто (ORB/SIFT)'))
        self.seg_georef = QPushButton(tr('По координатам'))
        self.seg_georef.setToolTip(tr('Карты с геопривязкой совмещаются по их координатам, без опорных точек'))
        self.segments = QButtonGroup(self)
        for i, b in enumerate((self.seg_manual, self.seg_auto, self.seg_georef)):
            b.setCheckable(True)
            b.setProperty('segment', True)
            self.segments.addButton(b, i)
        self.seg_manual.setChecked(True)
        self.seg_manual.clicked.connect(lambda: self._set_mode('manual'))
        self.seg_auto.clicked.connect(lambda: self._set_mode(self.detector.currentData()))
        self.seg_georef.clicked.connect(lambda: self._set_mode('georef'))
        self.detector = QComboBox()
        self.detector.addItem('ORB + RANSAC', 'orb')
        self.detector.addItem('SIFT + RANSAC', 'sift')
        self.detector.activated.connect(lambda _i: self._set_mode(self.detector.currentData()))
        self.engine = QComboBox()
        status = engine_status()
        self.engine.addItem('Native (OpenCV)', 'native')
        self.engine.addItem('QGIS/GDAL' + ('' if status['qgis']['available'] else tr(' — недоступен')), 'qgis')
        if not status['qgis']['available']:
            self.engine.model().item(1).setEnabled(False)
            self.engine.setToolTip(status['qgis']['reason'])
        self.transform_model = QComboBox()
        for key, title in TRANSFORM_MODELS:
            self.transform_model.addItem(tr(title), key)
        self.transform_model.setToolTip(tr('Аффинная — 6 параметров (сдвиг, поворот, масштаб, перекос); '
                                           'проективная — 8 параметров, нужно ≥ 4 пар точек'))
        self.robust = QCheckBox(tr('Отбраковка выбросов (RANSAC)'))
        self.robust_threshold = QDoubleSpinBox()
        self.robust_threshold.setRange(0.1, 100.0)
        self.robust_threshold.setDecimals(1)
        self.robust_threshold.setSuffix(tr(' пикс'))
        self.robust_threshold.setValue(3.0)
        self.robust_threshold.setToolTip(tr('Порог невязки, при превышении которого пара считается выбросом'))
        self.robust.toggled.connect(self.robust_threshold.setEnabled)
        self.preview_outliers = QPushButton(tr('Проверить выбросы'))
        self.preview_outliers.setToolTip(tr('RANSAC по текущим основным парам без запуска анализа'))
        self.preview_outliers.clicked.connect(self.check_outliers)
        self.robust_threshold.setEnabled(False)
        self.pick = QPushButton(tr('Добавить пару точек'))
        self.pick.setCheckable(True)
        self.pick.toggled.connect(self.pick_toggled)
        self.validation = QCheckBox(tr('Новая пара — независимая контрольная'))
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in self.COLS])
        # столбцы по содержимому (координаты не сокращаются до «20.…»); в узкой панели — горизонтальная прокрутка
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeaderItem(5).setToolTip(tr('Ошибка пары в пикселях: для основных — подгонка, для контрольных — независимая'))
        self.table.cellChanged.connect(self._cell_changed)
        self.delete = QPushButton(tr('Удалить выбранные'))
        self.delete.clicked.connect(self.delete_selected)
        # Concept D/S04a: «Удалить выбранную пару · Del»; клавиша действует, только пока панель регистрации видна
        self.delete.setShortcut(QKeySequence(QKeySequence.StandardKey.Delete))
        self.delete.setToolTip(tr('Удалить выбранные пары точек · Del'))
        self.clear_btn = QPushButton(tr('Очистить'))
        self.clear_btn.clicked.connect(self.clear)
        # метрики
        self.metrics: dict[str, QLabel] = {}
        grid = QGridLayout()
        for i, (key, title) in enumerate((('pairs', N_('Пар точек')), ('accepted', N_('Принято')),
                                          ('rmse_px', N_('RMSE, пикс')), ('rmse_m', N_('RMSE, м')))):
            cap = QLabel(tr(title))
            cap.setObjectName('muted')
            val = QLabel('—')
            val.setObjectName('kv')
            self.metrics[key] = val
            grid.addWidget(cap, 0, i)
            grid.addWidget(val, 1, i)
        self.bars = ResidualBars()
        self.save_btn = QPushButton(tr('Сохранить преобразование'))
        self.save_btn.clicked.connect(self.save_transform)
        self.apply_btn = QPushButton(tr('Применить сохранённое'))
        self.apply_btn.clicked.connect(self.apply_saved)
        self.status = QLabel('')
        self.status.setObjectName('muted')
        self.status.setWordWrap(True)
        self.auto_note = QLabel(tr('Пары точек находятся автоматически (детектор + RANSAC); '
                                   'контрольные точки ручного режима не используются.'))
        self.auto_note.setObjectName('muted')
        self.auto_note.setWordWrap(True)
        self.saved_note = QLabel('')
        self.saved_note.setObjectName('muted')
        self.saved_note.setWordWrap(True)
        form = adaptive_form()
        self._detector_label = QLabel(tr('Детектор'))
        form.addRow(self._detector_label, self.detector)
        form.addRow(tr('Модель'), self.transform_model)
        form.addRow(tr('Движок'), self.engine)
        robust_row = hbox(self.robust, self.robust_threshold, self.preview_outliers)
        lay = QVBoxLayout(self)
        lay.addLayout(hbox(self.seg_manual, self.seg_auto, self.seg_georef))
        lay.addWidget(self.mode)
        lay.addLayout(form)
        lay.addWidget(self.auto_note)
        lay.addWidget(self.saved_note)
        lay.addLayout(robust_row)
        lay.addWidget(self.pick)
        lay.addWidget(self.validation)
        lay.addWidget(self.table, 1)
        lay.addLayout(hbox(self.delete, self.clear_btn))
        lay.addLayout(grid)
        lay.addWidget(self.bars)
        lay.addLayout(hbox(self.save_btn, self.apply_btn))
        lay.addWidget(self.status)
        self._manual_widgets = [self.robust, self.robust_threshold, self.preview_outliers, self.pick, self.validation, self.table,
                                self.delete, self.clear_btn, self.bars]
        self.pending: tuple[float, float] | None = None
        self.load_from_project()
        self._mode_changed()

    # ---- режим ------------------------------------------------------------
    def _set_mode(self, key: str) -> None:
        self.mode.setCurrentIndex(max(0, self.mode.findData(key)))

    def current_mode(self) -> str:
        return self.mode.currentData()

    def _mode_changed(self, *_a) -> None:
        key = self.mode.currentData()
        manual, auto = key == 'manual', key in ('orb', 'sift')
        self.segments.setExclusive(False)
        self.seg_manual.setChecked(manual)
        self.seg_auto.setChecked(auto)
        self.seg_georef.setChecked(key == 'georef')
        self.segments.setExclusive(True)
        if auto:
            self.detector.setCurrentIndex(max(0, self.detector.findData(key)))
        for w in self._manual_widgets:
            w.setVisible(manual)
        self.detector.setVisible(auto)
        self._detector_label.setVisible(auto)
        self.auto_note.setVisible(auto)
        self.saved_note.setVisible(key in ('saved', 'georef'))
        if key == 'georef':
            self.saved_note.setText(tr('Карты совмещаются по их геопривязке (координатам). Нужна привязка у обеих карт; '
                                       'точность определяется точностью привязки.'))
        if key == 'saved':
            st = self.project.extra.get('saved_transform') or {}
            self.saved_note.setText(tr('Используется сохранённое преобразование ({model}, сохранено {created}). '
                                       'Переключите «Ручная»/«Авто», чтобы снова вычислять регистрацию.',
                                       model=st.get('model', '?'), created=st.get('created', '?')))
        if not manual and self.pick.isChecked():
            self.pick.setChecked(False)

    # ---- параметры для AnalysisParams --------------------------------------
    def params_overrides(self) -> dict:
        return {'transform_model': self.transform_model.currentData(), 'manual_robust': self.robust.isChecked(),
                'robust_threshold': float(self.robust_threshold.value())}

    def apply_to_params(self, params):
        """Новый AnalysisParams с полями регистрации, которые поддерживает ядро (параметры неизменяемы —
        используйте возвращённое значение)."""
        import dataclasses
        fields = getattr(type(params), '__dataclass_fields__', {})
        known = {k: v for k, v in self.params_overrides().items() if k in fields}
        return dataclasses.replace(params, **known) if known else params

    def load_from_project(self) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        reg = self.project.registration
        for kind, s, t in (('main', reg['source'], reg['target']),
                           ('control', reg['validation_source'], reg['validation_target'])):
            for a, b in zip(s, t, strict=True):
                self._append(kind, a, b)
        self.table.blockSignals(False)
        prm = self.project.params
        self.transform_model.setCurrentIndex(max(0, self.transform_model.findData(getattr(prm, 'transform_model', 'affine'))))
        self.robust.setChecked(bool(getattr(prm, 'manual_robust', False)))
        self.robust_threshold.setValue(float(getattr(prm, 'robust_threshold', 3.0)))
        self.last_matrix, self.last_inliers = None, None
        self.bars.set_items([])
        for lab in self.metrics.values():
            lab.setText('—')
        self._update_status()

    def _append(self, kind: str, a, b) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        it = QTableWidgetItem(tr('контрольная') if kind == 'control' else tr('основная'))
        it.setData(Qt.ItemDataRole.UserRole, kind)           # тип пары — по данным, а не по показанному тексту
        it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(r, 0, it)
        for c, v in enumerate([*a, *b], 1):
            self.table.setItem(r, c, QTableWidgetItem(f'{v:.2f}'))
        res = QTableWidgetItem('—')
        res.setFlags(res.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(r, 5, res)

    def _is_control(self, row: int) -> bool:
        return self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) == 'control'

    @staticmethod
    def _metres_per_pixel(georef) -> float | None:
        if georef is None or not getattr(georef, 'crs', None):
            return None
        try:
            from ..geo import _unit_factor, parse_crs
            crs = parse_crs(georef.crs)
            if crs.is_geographic:
                return None
            sx, sy = georef.pixel_size
            return float((sx + sy) / 2 * _unit_factor(crs))
        except Exception:  # noqa: BLE001 — без единиц CRS RMSE в метрах не показывается
            return None

    def show_residuals(self, matrix, inliers=None, georef=None) -> None:
        """Ошибка каждой пары после последнего анализа: расстояние между образом точки и эталонной точкой.
        Для «основных» пар это ошибка подгонки (не оценка точности), для «контрольных» — независимая ошибка.
        inliers — флаги RANSAC для основных пар (AnalysisResult.gcp_inliers); отбракованные показаны красным."""
        import numpy as np

        from ..analysis import map_points
        last = getattr(self.project, 'last_result', None)
        if last is not None and last.matrix is matrix:
            inliers = inliers if inliers is not None else getattr(last, 'gcp_inliers', None)
            georef = georef if georef is not None else last.georef
        if matrix is None:
            return
        self.last_matrix = np.asarray(matrix, float)
        self.last_inliers = list(inliers) if inliers is not None else None
        if not self.table.rowCount():
            self._update_metrics([], georef)
            return
        self.table.blockSignals(True)
        items, main_k = [], 0
        for r in range(self.table.rowCount()):
            try:
                v = [float(self.table.item(r, c).text().replace(',', '.')) for c in range(1, 5)]
            except (ValueError, AttributeError):
                continue
            err = float(np.hypot(*(map_points([v[:2]], matrix)[0] - np.asarray(v[2:]))))
            independent = self._is_control(r)
            ok = True
            if not independent:
                if self.last_inliers is not None and main_k < len(self.last_inliers):
                    ok = bool(self.last_inliers[main_k])
                main_k += 1
            self.table.item(r, 5).setText(f'{err:.3f}' + ('' if ok else tr(' (выброс)')))
            self.table.item(r, 5).setForeground(QColor('#e5484d') if not ok else QColor())
            self.table.item(r, 5).setToolTip(tr('контрольная пара: независимая ошибка') if independent
                                             else tr('основная пара: ошибка подгонки, не оценка точности')
                                             + ('' if ok else tr('; отбракована RANSAC')))
            items.append((f'{tr("К") if independent else tr("№")}{r + 1}', err, ok, independent))
        self.table.blockSignals(False)
        self.bars.set_items(items)
        self._update_metrics(items, georef)

    def _update_metrics(self, items, georef) -> None:
        import numpy as np
        main = [(e, ok) for _, e, ok, control in items if not control]
        accepted = [e for e, ok in main if ok]
        self.metrics['pairs'].setText(str(len(main)))
        self.metrics['accepted'].setText(tr('{ok} из {total}', ok=len(accepted), total=len(main)) if main else '—')
        rmse = float(np.sqrt(np.mean(np.square(accepted)))) if accepted else None
        self.metrics['rmse_px'].setText('—' if rmse is None else num(rmse, 3))
        mpp = self._metres_per_pixel(georef)
        self.metrics['rmse_m'].setText('—' if rmse is None or mpp is None else num(rmse * mpp, 2))
        self.metrics['rmse_m'].setToolTip('' if mpp is not None else tr('Нет проекционной привязки эталона: RMSE в метрах не вычисляется'))

    def show_result(self, result) -> None:
        """Метрики регистрации по результату анализа (ручной режим — с невязками каждой пары)."""
        if result is None:
            return
        if result.params.registration == 'manual':
            self.show_residuals(result.matrix, getattr(result, 'gcp_inliers', None), result.georef)
            return
        import numpy as np
        self.last_matrix = np.asarray(result.matrix, float)
        inl = getattr(result, 'gcp_inliers', None)
        n = len(inl) if inl is not None else result.metadata.get('matches') if isinstance(result.metadata, dict) else None
        self.metrics['pairs'].setText('—' if n is None else str(n))
        self.metrics['accepted'].setText(tr('{ok} из {total}', ok=sum(map(bool, inl)), total=len(inl)) if inl else '—')
        self.metrics['rmse_px'].setText(num(result.fit_rmse_px, 3))
        mpp = self._metres_per_pixel(result.georef)
        self.metrics['rmse_m'].setText('—' if mpp is None else num(result.fit_rmse_px * mpp, 2))

    def check_outliers(self) -> list[bool] | None:
        """Предпросмотр отбраковки: analysis.robust_gcp_inliers по основным парам таблицы."""
        from .. import analysis
        if not hasattr(analysis, 'robust_gcp_inliers'):
            self.status.setText(tr('Эта версия ядра не поддерживает проверку выбросов.'))
            return None
        try:
            src, dst, _vs, _vt = self.collect()
            mask = analysis.robust_gcp_inliers(src, dst, self.transform_model.currentData(),
                                               float(self.robust_threshold.value()))
        except ValueError as exc:
            self.status.setText(tr('Проверка выбросов: {error}', error=exc))
            return None
        flags = [bool(v) for v in mask]
        bad = [i + 1 for i, ok in enumerate(flags) if not ok]
        if bad:
            self.status.setText(tr('Принято {ok} из {total} основных пар; выбросы: пары № {numbers}.',
                                   ok=sum(flags), total=len(flags), numbers=', '.join(map(str, bad))))
        else:
            self.status.setText(tr('Принято {ok} из {total} основных пар; выбросов нет.', ok=sum(flags), total=len(flags)))
        self.metrics['accepted'].setText(tr('{ok} из {total}', ok=sum(flags), total=len(flags)))
        return flags

    # ---- сохранённое преобразование ----------------------------------------
    def save_transform(self) -> bool:
        """Сохранить матрицу последней регистрации в project.extra['saved_transform']."""
        import numpy as np
        matrix = self.last_matrix
        last = getattr(self.project, 'last_result', None)
        if matrix is None and last is not None:
            matrix = last.matrix
        if matrix is None:
            self.status.setText(tr('Нет преобразования для сохранения: сначала выполните анализ.'))
            return False
        m = np.asarray(matrix, float)
        if m.shape == (2, 3):
            m = np.vstack([m, [0.0, 0.0, 1.0]])
        if m.shape != (3, 3) or not np.isfinite(m).all():
            self.status.setText(tr('Преобразование некорректно и не сохранено.'))
            return False
        model = getattr(last, 'transform_model', None) if last is not None else None
        model = model or self.transform_model.currentData()
        self.project.extra['saved_transform'] = {
            'matrix': [float(v) for v in m.ravel()], 'model': model,
            'created': time.strftime('%Y-%m-%dT%H:%M:%S'),
            'fit_rmse_px': float(last.fit_rmse_px) if last is not None else None}
        self.project.dirty = True
        self.status.setText(tr('Преобразование сохранено в проекте (модель: {model}).', model=model))
        self.transform_saved.emit()
        return True

    def saved_matrix(self):
        """Сохранённая матрица 3×3 (numpy) или None — для run_analysis(saved_matrix=...)."""
        import numpy as np
        st = self.project.extra.get('saved_transform') or {}
        vals = st.get('matrix')
        if not vals or len(vals) != 9:
            return None
        return np.asarray(vals, float).reshape(3, 3)

    def apply_saved(self) -> bool:
        """Переключить регистрацию в режим 'saved' (используется сохранённая матрица)."""
        if self.saved_matrix() is None:
            self.status.setText(tr('В проекте нет сохранённого преобразования: нажмите «Сохранить преобразование» '
                                   'после успешной регистрации.'))
            return False
        from .. import analysis
        if 'saved' not in getattr(analysis, 'REGISTRATIONS', ()):
            self.status.setText(tr('Эта версия ядра анализа не поддерживает режим «сохранённое преобразование».'))
            return False
        self._set_mode('saved')
        self.status.setText(tr('Регистрация будет выполнена сохранённым преобразованием.'))
        return True

    # ---- точки -------------------------------------------------------------
    def collect(self):
        main_s, main_t, val_s, val_t = [], [], [], []
        for r in range(self.table.rowCount()):
            try:
                v = [float(self.table.item(r, c).text().replace(',', '.')) for c in range(1, 5)]
            except (ValueError, AttributeError):
                raise ValueError(tr('Строка {row}: координаты должны быть числами', row=r + 1)) from None
            (val_s if self._is_control(r) else main_s).append(v[:2])
            (val_t if self._is_control(r) else main_t).append(v[2:])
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
        need = 4 if self.transform_model.currentData() == 'homography' else 3
        self.status.setText(tr('Основных пар: {main} (нужно ≥ {need}); контрольных: {control}. '
                               'Только основные точки участвуют в подгонке.',
                               main=len(s['source']), need=need, control=len(s['validation_source'])))
        if self.metrics['pairs'].text() in ('—', ''):
            self.metrics['pairs'].setText(str(len(s['source'])))

    def on_moving_click(self, x: float, y: float) -> None:
        self.pending = (x, y)
        self.status.setText(tr('Совмещаемая: ({x:.1f}, {y:.1f}). Теперь отметьте то же место на эталоне.', x=x, y=y))

    def on_reference_click(self, x: float, y: float) -> None:
        if self.pending is None:
            self.status.setText(tr('Сначала отметьте точку на совмещаемой карте'))
            return
        self.table.blockSignals(True)
        self._append('control' if self.validation.isChecked() else 'main', self.pending, (x, y))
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

    TILED = (('auto', N_('Авто')), ('off', N_('Выкл')), ('on', N_('Вкл')))

    def __init__(self, project: Project, parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.roi: list[float] | None = None          # [x0, y0, x1, y1] в пикселях эталона
        self.method = QComboBox()
        for m in METHODS:
            self.method.addItem(tr(METHOD_TITLES[m]), m)
        self.method.currentIndexChanged.connect(self._note)
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(0, 255)
        self.threshold.setValue(project.params.threshold)
        self.photometric = QComboBox()
        for key, title in (('none', N_('Нет (как в прежних версиях)')), ('robust', N_('Яркость/контраст (робастная)')),
                           ('histogram', N_('Сопоставление гистограмм'))):
            self.photometric.addItem(tr(title), key)
        self.photometric.setToolTip(tr('Выравнивает глобальные различия яркости и контраста карт (CT-13). '
                                       'Различия оформления — знаки, шрифты, палитра — не устраняются.'))
        self.tiled = QComboBox()
        for key, title in self.TILED:
            self.tiled.addItem(tr(title), key)
        self.tiled.setToolTip(tr('Блочная обработка больших растров: «Авто» включает её при нехватке памяти'))
        self.use_nodata = QCheckBox(tr('Учитывать NoData'))
        self.use_nodata.setChecked(True)
        self.use_nodata.setToolTip(tr('Пиксели NoData исключаются из сравнения и из знаменателя статистики'))
        self.roi_only = QCheckBox(tr('Только выбранная ОИ'))
        self.roi_only.toggled.connect(self._roi_toggled)
        self.roi_label = QLabel(tr('Область интереса не выбрана'))
        self.roi_label.setObjectName('muted')
        self.roi_label.setWordWrap(True)
        self.note = QLabel('')
        self.note.setObjectName('muted')
        self.note.setWordWrap(True)
        self.run = QPushButton(tr('Выполнить анализ'))
        self.run.setProperty('primary', True)
        self.run.clicked.connect(self.run_requested)
        self.cancel = QPushButton(tr('Отмена'))
        self.cancel.setEnabled(False)
        self.cancel.clicked.connect(self.cancel_requested)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(True)
        self.progress.setObjectName('labeled')          # высота под подпись «Ожидание» / этап
        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.history = QListWidget()
        self.history.setMaximumHeight(110)
        self.history.setToolTip(tr('История анализов проекта'))
        self.open_run = QPushButton(tr('Показать'))
        self.open_run.clicked.connect(lambda: self._emit_run(self.open_requested))
        self.repeat_run = QPushButton(tr('Повторить с этими параметрами'))
        self.repeat_run.clicked.connect(lambda: self._emit_run(self.repeat_requested))
        from .. import export as export_mod
        labels = {**EXPORT_TITLES, **getattr(export_mod, 'EXPORT_LABELS', {})}
        self.export = menu_button(tr('Экспорт результата ▾'),
                                  [(tr(labels.get(f, f.upper())), f) for f in export_mod.EXPORT_FORMATS], self._export)
        form = adaptive_form()
        form.addRow(tr('Метод'), self.method)
        form.addRow(tr('Порог (0–255)'), self.threshold)
        form.addRow(tr('Нормализация'), self.photometric)
        form.addRow(tr('Блочная обработка'), self.tiled)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.use_nodata)
        lay.addWidget(self.roi_only)
        lay.addWidget(self.roi_label)
        lay.addWidget(self.note)
        lay.addLayout(hbox(self.run, self.cancel))
        lay.addWidget(self.progress)
        lay.addWidget(self.output, 1)
        lay.addWidget(QLabel(tr('История анализов')))
        lay.addWidget(self.history)
        lay.addLayout(hbox(self.open_run, self.repeat_run))
        lay.addWidget(self.export)
        self.set_idle(tr('Пустой результат: загрузите карты и выполните анализ.'))
        self._note()
        self.cancel.setToolTip(tr('Доступно во время выполнения анализа'))
        self.history.currentItemChanged.connect(lambda *_a: self._sync_run_buttons())
        self._sync_run_buttons()

    # ---- параметры -----------------------------------------------------------
    def set_roi(self, rect) -> None:
        """Выбранная область интереса [x0, y0, x1, y1] в пикселях эталона (None — снять выбор)."""
        if rect is None:
            self.roi = None
            self.roi_label.setText(tr('Область интереса не выбрана'))
            return
        x0, y0, x1, y1 = (float(v) for v in rect)
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            raise ValueError(tr('Область интереса должна иметь ненулевой размер'))
        self.roi = [x0, y0, x1, y1]
        self.roi_label.setText(tr('ОИ: x {x0:.0f}–{x1:.0f}, y {y0:.0f}–{y1:.0f} пикс', x0=x0, x1=x1, y0=y0, y1=y1))

    def _project_roi(self) -> list[float] | None:
        """Последняя область интереса проекта (аннотация roi [x, y, w, h]) в формате [x0, y0, x1, y1]."""
        rois = [a for a in getattr(self.project, 'annotations', []) if a.get('kind') == 'roi']
        if not rois:
            return None
        x, y, w, h = (float(v) for v in rois[-1]['rect'])
        return [x, y, x + w, y + h]

    def _roi_toggled(self, on: bool) -> None:
        if on and self.roi is None:
            rect = self._project_roi()
            if rect is None:
                self.roi_label.setText(tr('Нет области интереса: выделите её на эталоне (панель «Аннотации»).'))
                self.roi_only.blockSignals(True)
                self.roi_only.setChecked(False)
                self.roi_only.blockSignals(False)
                return
            self.set_roi(rect)

    def params_overrides(self) -> dict:
        return {'tiled': self.tiled.currentData(), 'use_nodata': self.use_nodata.isChecked(),
                'roi': list(self.roi) if (self.roi_only.isChecked() and self.roi) else None}

    def apply_to_params(self, params):
        """Новый AnalysisParams с tiled/use_nodata/roi (только поля, которые поддерживает ядро)."""
        import dataclasses
        fields = getattr(type(params), '__dataclass_fields__', {})
        known = {k: v for k, v in self.params_overrides().items() if k in fields}
        return dataclasses.replace(params, **known) if known else params

    def load_from_project(self) -> None:
        prm = self.project.params
        self.tiled.setCurrentIndex(max(0, self.tiled.findData(getattr(prm, 'tiled', 'auto'))))
        self.use_nodata.setChecked(bool(getattr(prm, 'use_nodata', True)))
        roi = getattr(prm, 'roi', None)
        self.roi_only.blockSignals(True)
        if roi:
            self.set_roi(roi)
            self.roi_only.setChecked(True)
        else:
            self.set_roi(None)
            self.roi_only.setChecked(False)
        self.roi_only.blockSignals(False)

    def refresh_history(self) -> None:
        self.history.clear()
        for rec in reversed(self.project.runs):
            st = rec.statistics
            text = tr('{created}  {registration}/{method}  порог {threshold:g}  различий {changed}',
                      created=rec.created.replace('T', ' '), registration=rec.params.get('registration'),
                      method=rec.params.get('method'), threshold=rec.params.get('threshold'),
                      changed=st.get('changed_pixels', '?'))
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, rec.id)
            item.setToolTip(text)
            self.history.addItem(item)
        self._sync_run_buttons()

    def _emit_run(self, signal) -> None:
        item = self.history.currentItem()
        if item is not None:
            signal.emit(item.data(Qt.ItemDataRole.UserRole))

    def _note(self) -> None:
        self.note.setText(tr(METHOD_NOTES[self.method.currentData()]))

    def _export(self, fmt: str) -> None:
        if fmt:
            self.export_requested.emit(fmt)

    def set_running(self, running: bool) -> None:
        self.run.setEnabled(not running)
        self.run.setToolTip(tr('Анализ уже выполняется') if running else '')
        self.cancel.setEnabled(running)
        self.cancel.setToolTip('' if running else tr('Доступно во время выполнения анализа'))
        self.export.setEnabled(not running)
        self.export.setToolTip(tr('Дождитесь завершения анализа') if running else '')

    def _sync_run_buttons(self) -> None:
        """«Показать» и «Повторить» работают с выбранным запуском — без выбора отключены с причиной."""
        on = self.history.currentItem() is not None
        for b in (self.open_run, self.repeat_run):
            b.setEnabled(on)
            b.setToolTip('' if on else tr('Выберите запуск в списке «История анализов»'))

    def set_progress(self, fraction: float, message: str) -> None:
        self.progress.setValue(int(fraction * 100))
        self.progress.setFormat(f'{message}  %p%')

    def set_idle(self, text: str) -> None:
        self.progress.setValue(0)
        self.progress.setFormat(tr('Ожидание'))
        self.output.setPlainText(text)

    def show_result(self, result) -> None:
        from ..statistics import format_area, format_fraction, format_number
        s = result.statistics
        frac = s['changed_fraction_of_overlap']
        lines = [tr('Метод: {method}; регистрация: {registration}',
                    method=tr(METHOD_TITLES[result.params.method]), registration=result.params.registration),
                 tr('RMSE подгонки: {v:.3f} пикс.', v=result.fit_rmse_px),
                 tr('RMSE на независимых точках: {v:.3f} пикс.', v=result.validation_rmse_px)
                 if result.validation_rmse_px is not None else tr('RMSE на независимых точках: не задан'),
                 tr('Перекрытие: {overlap} пикс.; различий: {changed}', overlap=format_number(s['overlap_pixels']),
                    changed=format_number(s['changed_pixels']))
                 + (tr(' ({share} перекрытия)', share=format_fraction(frac, 2)) if frac is not None else ''),
                 tr('Областей: {regions}; время: {seconds:.2f} с', regions=format_number(s['regions']),
                    seconds=s['wall_seconds'])]
        if 'changed_area_m2' in s:
            lines.append(tr('Площадь различий: {area}', area=format_area(s['changed_area_m2'])))
        if getattr(result, 'used_tiled', False):
            lines.append(tr('Обработка выполнена по блокам (большой растр).'))
        if getattr(result, 'roi', None):
            lines.append(tr('Анализ ограничен областью интереса: {roi}', roi=', '.join(f'{v:.0f}' for v in result.roi)))
        lines.append('')
        lines += [tr('Внимание: {warning}', warning=w) for w in result.warnings]
        lines.append(tr('Красные области — различия пикселей, а не подтверждённые изменения местности.'))
        self.output.setPlainText('\n'.join(lines))


class ResearchChart(QWidget):
    """Столбчатая диаграмма среднего значения главной метрики по методам — только по реальному результату."""

    PREFERRED = ('IoU', N_('Доля ложных различий'), N_('медиана, с'))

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
        keys = [i for i, c in enumerate(cols) if c in (N_('Метод'), N_('Движок'), N_('Нормализация'))]
        groups: dict[str, list[float]] = {}
        for row in result.rows:
            try:
                v = float(row[mi])
            except (TypeError, ValueError):
                continue
            groups.setdefault(' / '.join(tr(str(row[k])) for k in keys) or tr('все'), []).append(v)
        self.bars = [(k, sum(v) / len(v)) for k, v in groups.items()]
        self.metric_title = tr('{column} (среднее по строкам таблицы)', column=tr(cols[mi]))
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
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, tr('График появится после выполнения эксперимента'))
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


# Параметры экспериментов, которые реально принимают функции evaluate()/benchmark() (имя, подпись, по умолчанию).
EXPERIMENT_PARAMS: dict[str, list[tuple[str, str, object]]] = {
    'stress': [('seeds', N_('Seed (через запятую)'), '101, 202, 303')],
    'benchmark': [('threshold', N_('Порог различий (0–255)'), 20)],
    'interpolation': [('seed', 'Seed', 42)],
    'adaptive': [('seed', 'Seed', 42)],
    'refinement': [('seed', 'Seed', 42)],
    'photometric': [],
}


def _parse_seeds(value) -> tuple[int, ...]:
    if isinstance(value, (list, tuple)):
        seeds = tuple(int(v) for v in value)
    else:
        seeds = tuple(int(v) for v in str(value).replace(';', ',').split(',') if v.strip())
    if not seeds:
        raise ValueError(tr('Укажите хотя бы один seed'))
    return seeds


def normalize_experiment_params(key: str, params: dict | None) -> dict:
    """Проверенные параметры эксперимента (только известные ключи, правильные типы)."""
    out = {}
    for name, _title, default in EXPERIMENT_PARAMS.get(key, []):
        value = (params or {}).get(name, default)
        if name == 'seeds':
            out[name] = list(_parse_seeds(value))
        elif name == 'threshold':
            v = float(value)
            if not 0 <= v <= 255:
                raise ValueError(tr('Порог: от 0 до 255'))
            out[name] = v
        else:
            out[name] = int(value)
    return out


def run_experiment_with_params(key: str, repeats: int, params: dict | None = None, cancel=None):
    """Запуск эксперимента с изменёнными параметрами (seed / порог); с параметрами по умолчанию —
    ровно research.run_experiment. Параметры записываются в meta['params'] результата."""
    import dataclasses
    import importlib
    import platform

    import cv2
    import numpy as np

    from .. import __version__, research
    from ..tasks import CancelToken
    cancel = cancel or CancelToken()
    params = normalize_experiment_params(key, params)
    defaults = normalize_experiment_params(key, {})
    if params == defaults:
        res = research.run_experiment(key, repeats, cancel)
        res.meta.setdefault('params', params)
        return res
    if not isinstance(repeats, int) or not 1 <= repeats <= 10:
        raise ValueError(tr('Число повторов: от 1 до 10'))
    spec = research.EXPERIMENTS[key]
    started = time.strftime('%Y-%m-%dT%H:%M:%S')
    cancel.check()
    if key == 'stress':
        seeds = tuple(params['seeds'])
        report = importlib.import_module('cartalyze.stress_experiment').evaluate(seeds=seeds, repeats=repeats)
        cols = [N_('Сценарий'), 'seed', N_('Метод'), 'TP', 'FP', 'FN', 'IoU', 'Recall', N_('доля FP'), N_('время, с')]
        f = research._fmt
        rows = [[r['case'], r['seed'], m, d['tp'], d['fp'], d['fn'], f(d['iou']), f(d['recall']),
                 f(d['false_positive_rate']), f(d['median_seconds'])]
                for r in report['rows'] for m, d in r['methods'].items()]
        summary = research._summ_iou([[r[0], r[2], r[6]] for r in rows])
        spec = dataclasses.replace(spec, seeds=', '.join(map(str, seeds)))
    elif key == 'benchmark':
        from ..benchmark import benchmark
        from ..demo import make_pair
        report = benchmark(*make_pair(), threshold=params['threshold'], repeats=repeats)
        f = research._fmt
        cols = [N_('Движок'), N_('Статус'), N_('медиана, с'), N_('RMSE подгонки, пикс.'), N_('пикс. различий'), N_('Причина')]
        rows = [[n, e['status'], f(e.get('median_seconds')), f(e.get('fit_rmse_px')), e.get('changed_pixels'),
                 e.get('reason', '')] for n, e in report['engines'].items()]
        summary = [tr('Порог различий изменён: {threshold:g} (по умолчанию 20).', threshold=params['threshold'])]
    elif key in ('interpolation', 'adaptive', 'refinement'):
        mod = importlib.import_module(f'cartalyze.{key}_experiment')
        report = mod.evaluate(seed=params['seed'], repeats=repeats)
        cols, rows = research._flatten_cases(report, ['baseline', 'refined', 'matched', 'adaptive'])
        summary = research._summ_iou(rows)
        spec = dataclasses.replace(spec, seeds=str(params['seed']))
    else:
        raise ValueError(tr('У эксперимента «{title}» нет настраиваемых параметров', title=tr(spec.title)))
    cancel.check()
    meta = {'cartalyze_version': __version__, 'started': started, 'python': platform.python_version(),
            'numpy': np.__version__, 'opencv': cv2.__version__, 'repeats': repeats, 'params': params,
            'reproducibility': tr('Параметры изменены пользователем: {params}; фиксированные seed; '
                                  'времена зависят от оборудования.', params=json.dumps(params, ensure_ascii=False))}
    return research.ResearchResult(spec, repeats, cols, rows, summary, report, meta)


class ResearchPanel(QWidget):
    run_requested = Signal(str)
    cancel_requested = Signal()
    export_requested = Signal(str)

    def __init__(self, parent=None, project: Project | None = None) -> None:
        super().__init__(parent)
        from ..research import EXPERIMENTS
        self.specs = EXPERIMENTS
        self.project = project
        self.thread = None
        self.which = QComboBox()
        for key, spec in EXPERIMENTS.items():
            self.which.addItem(tr(spec.title), key)
        self.which.currentIndexChanged.connect(self._describe)
        self.repeats = QDoubleSpinBox()
        self.repeats.setDecimals(0)
        self.repeats.setRange(1, 10)
        self.repeats.setValue(3)
        self.param_box = QWidget()
        self.param_form = QFormLayout(self.param_box)
        self.param_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.param_form.setContentsMargins(0, 0, 0, 0)
        self.param_widgets: dict[str, QWidget] = {}
        self.desc = QLabel('')
        self.desc.setWordWrap(True)
        self.desc.setObjectName('muted')
        self.run = QPushButton(tr('Запустить'))
        self.run.setProperty('primary', True)
        self.run.clicked.connect(self._run_clicked)
        self.cancel = QPushButton(tr('Отмена'))
        set_available(self.cancel, False, tr('Доступно во время выполнения эксперимента'))
        self.cancel.clicked.connect(self._cancel_clicked)
        self.new_btn = QPushButton(tr('Новый эксперимент'))
        self.new_btn.clicked.connect(self.new_experiment)
        self.header = QLabel(tr('Эксперимент не запускался.'))
        self.header.setWordWrap(True)
        self.table = QTableWidget(0, 0)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.summary = QTextEdit()
        self.summary.setReadOnly(True)
        self.export = menu_button(tr('Экспорт результата ▾'), [(tr('Таблица CSV'), 'csv'),
                                                               (tr('Полный отчёт JSON (с параметрами и версиями)'), 'json')],
                                  self._export)
        set_available(self.export, False, tr('Нет результата: запустите эксперимент'))
        self.saved = QListWidget()
        self.saved.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.saved.setToolTip(tr('Сохранённые в проекте результаты экспериментов'))
        self.saved.currentRowChanged.connect(self._saved_selected)
        self.report_btn = QPushButton(tr('Отчёт HTML…'))
        self.report_btn.clicked.connect(self.export_report)
        self.saved_note = QLabel('')
        self.saved_note.setObjectName('muted')
        self.saved_note.setWordWrap(True)
        self.result = None
        self._saved_entries: list[dict] = []
        form = adaptive_form()
        form.addRow(tr('Эксперимент'), self.which)
        form.addRow(tr('Повторов'), self.repeats)
        self.chart = ResearchChart()
        left_w = QWidget()                         # слева — настройка и пояснения, справа — таблица и график
        left = QVBoxLayout(left_w)
        left.setContentsMargins(0, 0, 0, 0)
        left.addLayout(form)
        left.addWidget(self.param_box)
        left.addWidget(self.desc)
        left.addLayout(hbox(self.run, self.cancel))
        left.addWidget(self.new_btn)
        left.addWidget(self.header)
        left.addWidget(self.summary, 1)
        left.addWidget(self.export)
        head = QLabel(tr('СОХРАНЁННЫЕ РЕЗУЛЬТАТЫ'))
        head.setObjectName('panelhead')
        left.addWidget(head)
        left.addWidget(self.saved)
        left.addWidget(self.report_btn)
        left.addWidget(self.saved_note)
        right = QVBoxLayout()
        right.addWidget(self.table, 3)
        right.addWidget(self.chart, 2)
        lay = QHBoxLayout(self)
        lay.addWidget(PageScroll(left_w), 2)       # при нехватке высоты — прокрутка, а не наложение
        lay.addLayout(right, 5)
        self._describe()
        self.refresh_saved()

    # ---- параметры ---------------------------------------------------------
    def _describe(self) -> None:
        key = self.which.currentData()
        spec = self.specs[key]
        self.desc.setText(tr('{description}\nАлгоритм: {algorithm}. Данные: синтетические.',
                             description=tr(spec.description), algorithm=tr(spec.algorithm)))
        while self.param_form.rowCount():
            self.param_form.removeRow(0)
        self.param_widgets = {}
        params = EXPERIMENT_PARAMS.get(key, [])
        for name, title, default in params:
            if name == 'seeds':
                w = QLineEdit(str(default))
            elif name == 'threshold':
                w = QDoubleSpinBox()
                w.setRange(0, 255)
                w.setValue(float(default))
            else:
                w = QDoubleSpinBox()
                w.setDecimals(0)
                w.setRange(0, 2**31 - 1)
                w.setValue(int(default))
            self.param_widgets[name] = w
            self.param_form.addRow(tr(title), w)
        if not params:
            lab = QLabel(tr('Настраиваемых параметров нет: seed фиксирован (1000 + номер повтора).'))
            lab.setObjectName('muted')
            lab.setWordWrap(True)
            self.param_form.addRow(lab)

    def experiment_params(self) -> dict:
        """Текущие значения параметров выбранного эксперимента (проверенные)."""
        raw = {}
        for name, w in self.param_widgets.items():
            raw[name] = w.text() if isinstance(w, QLineEdit) else w.value()
        return normalize_experiment_params(self.which.currentData(), raw)

    def set_experiment_params(self, params: dict) -> None:
        for name, value in params.items():
            w = self.param_widgets.get(name)
            if isinstance(w, QLineEdit):
                w.setText(', '.join(map(str, value)) if isinstance(value, (list, tuple)) else str(value))
            elif w is not None:
                w.setValue(float(value))

    def params_are_default(self) -> bool:
        key = self.which.currentData()
        try:
            return self.experiment_params() == normalize_experiment_params(key, {})
        except ValueError:
            return False

    def make_job(self, key: str | None = None):
        """Функция задачи (token, progress) -> ResearchResult с текущими повторами и параметрами."""
        key = key or self.which.currentData()
        repeats = int(self.repeats.value())
        params = self.experiment_params() if key == self.which.currentData() else {}

        def job(token, _progress):
            return run_experiment_with_params(key, repeats, params, token)
        return job

    # ---- запуск ------------------------------------------------------------
    def _run_clicked(self) -> None:
        key = self.which.currentData()
        try:
            params = self.experiment_params()
        except ValueError as exc:
            self.show_message(tr('Параметры: {params}', params=exc))
            return
        if params == normalize_experiment_params(key, {}):
            self.run_requested.emit(key)            # стандартный путь главного окна
            return
        from .workers import TaskThread  # изменённые параметры выполняет сама панель
        if self.thread is not None and self.thread.isRunning():
            return
        self.thread = TaskThread(self.make_job(key), self)
        self.thread.succeeded.connect(self._own_done)
        self.thread.failed.connect(lambda m: (self.set_running(False), self.show_message(tr('Ошибка: {error}', error=m))))
        self.thread.cancelled.connect(lambda: (self.set_running(False), self.show_message(tr('Эксперимент отменён'))))
        self.set_running(True)
        self.thread.start()

    def _own_done(self, result) -> None:
        self.set_running(False)
        self.show_result(result)

    def _cancel_clicked(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            self.thread.cancel()
        self.cancel_requested.emit()

    def new_experiment(self) -> None:
        """Сбросить показанный результат и параметры к значениям по умолчанию."""
        self.result = None
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        self.summary.clear()
        self.chart.clear()
        set_available(self.export, False, tr('Нет результата: запустите эксперимент'))
        self.repeats.setValue(3)
        self._describe()
        self.header.setText(tr('Новый эксперимент: выберите эксперимент, задайте параметры и нажмите «Запустить».'))
        self.which.setFocus()

    def _export(self, fmt: str) -> None:
        if fmt:
            self.export_requested.emit(fmt)

    def set_running(self, running: bool) -> None:
        set_available(self.run, not running, tr('Эксперимент уже выполняется'))
        set_available(self.cancel, running, tr('Доступно во время выполнения эксперимента'))
        self.which.setEnabled(not running)
        set_available(self.new_btn, not running, tr('Дождитесь завершения или отмените эксперимент'))
        if running:
            self.header.setText(tr('Выполняется: {name}…', name=self.which.currentText()))

    def show_message(self, text: str) -> None:
        self.header.setText(text)

    def show_result(self, result) -> None:
        """Показывает именно тот эксперимент, который был выполнен (заголовок берётся из результата)."""
        self.result = result
        params = (result.meta or {}).get('params')
        self.header.setText(result.header() + ('\n' + tr('Параметры: {params}', params=json.dumps(params, ensure_ascii=False))
                                               if params else ''))
        self.table.setColumnCount(len(result.columns))
        self.table.setHorizontalHeaderLabels([tr(c) for c in result.columns])
        self.table.setRowCount(len(result.rows))
        for r, row in enumerate(result.rows):
            for c, v in enumerate(row):
                self.table.setItem(r, c, QTableWidgetItem('—' if v is None else tr(str(v))))
        self.table.resizeColumnsToContents()
        self.summary.setPlainText('\n'.join(result.summary) + '\n' + result.meta['reproducibility'])
        self.chart.set_result(result)
        set_available(self.export, True)
        self.persist_result(result)

    # ---- сохранённые результаты ---------------------------------------------
    def set_project(self, project: Project | None) -> None:
        self.project = project
        self.refresh_saved()

    def persist_result(self, result) -> str | None:
        """Сохранить результат в проект (research.save_result), если проект и API доступны."""
        from .. import research
        if self.project is None or not hasattr(research, 'save_result'):
            self.saved_note.setText(tr('Результат не сохранён: панель не связана с проектом.') if self.project is None
                                    else tr('Результат не сохранён: эта версия ядра не поддерживает сохранение.'))
            return None
        try:
            rid = research.save_result(self.project, result)
        except Exception as exc:  # noqa: BLE001 — ошибка сохранения не должна терять показанный результат
            self.saved_note.setText(tr('Результат не сохранён: {error}', error=exc))
            return None
        self.refresh_saved()
        self.saved_note.setText(tr('Результат сохранён в проекте: {id}', id=rid))
        return rid

    def refresh_saved(self) -> None:
        from .. import research
        self.saved.clear()
        self._saved_entries = []
        if self.project is not None and hasattr(research, 'list_results'):
            try:
                self._saved_entries = list(research.list_results(self.project))
            except Exception as exc:  # noqa: BLE001
                self.saved_note.setText(tr('Список результатов недоступен: {error}', error=exc))
        for e in self._saved_entries:
            title = e.get('title') or e.get('experiment') or e.get('key') or e.get('id', '?')
            when = str(e.get('saved') or e.get('created') or e.get('started') or e.get('time') or '').replace('T', ' ')[:16]
            item = QListWidgetItem(f'{when}  {title}'.strip())
            item.setData(Qt.ItemDataRole.UserRole, e.get('id'))
            self.saved.addItem(item)
        has_api = hasattr(research, 'export_report_html')
        set_available(self.report_btn, has_api and (bool(self._saved_entries) or self.result is not None),
                      tr('Эта версия ядра не формирует HTML-отчёт') if not has_api
                      else tr('Нет результатов для отчёта: выполните эксперимент или сохраните результат'))

    def _saved_selected(self, row: int) -> None:
        if 0 <= row < len(self._saved_entries):
            e = self._saved_entries[row]
            self.summary.setPlainText(json.dumps({k: v for k, v in e.items() if k not in ('rows', 'report')},
                                                 ensure_ascii=False, indent=1, default=str)[:4000])

    def selected_saved(self) -> list[dict]:
        rows = sorted({self.saved.row(i) for i in self.saved.selectedItems()})
        return [self._saved_entries[r] for r in rows if 0 <= r < len(self._saved_entries)]

    def export_report(self, path=None):
        """HTML-отчёт по выбранным сохранённым результатам (или по всем/текущему)."""
        from .. import research
        if not hasattr(research, 'export_report_html'):
            self.saved_note.setText(tr('Эта версия ядра не формирует HTML-отчёт.'))
            return None
        results = self.selected_saved() or list(self._saved_entries) or ([self.result] if self.result else [])
        if not results:
            self.saved_note.setText(tr('Нет результатов для отчёта: выполните эксперимент.'))
            return None
        if path is None:
            from PySide6.QtWidgets import QFileDialog
            path, _ = QFileDialog.getSaveFileName(self, tr('Научный отчёт'), 'research_report.html', 'HTML (*.html)')
            if not path:
                return None
        try:
            out = research.export_report_html(results, path)
        except Exception as exc:  # noqa: BLE001
            self.saved_note.setText(tr('Отчёт не создан: {error}', error=exc))
            return None
        self.saved_note.setText(tr('Отчёт сохранён: {path}', path=out))
        return out


class AssistantPanel(QWidget):
    send_requested = Signal(str)
    cancel_requested = Signal()
    settings_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.history = QTextEdit()
        self.history.setReadOnly(True)
        self.history.setPlaceholderText(tr('История диалога. Помощник вызывает только встроенные инструменты.'))
        self.input = QLineEdit()
        self.input.setPlaceholderText(tr('Например: сколько слоёв в проекте?'))
        self.input.returnPressed.connect(self._send)
        self.send = QPushButton(tr('Отправить'))
        self.send.setProperty('primary', True)
        self.send.clicked.connect(self._send)
        self.cancel = QPushButton(tr('Отмена'))
        self.cancel.setEnabled(False)
        self.cancel.clicked.connect(self.cancel_requested)
        self.settings = QPushButton(tr('Настройки…'))
        self.settings.clicked.connect(self.settings_requested)
        self.status = QLabel(tr('Не подключён'))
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
            self.append(tr('Вы'), text)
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
        self.roi_btn = QPushButton(tr('Выделить область интереса (2 угла на эталоне)'))
        self.roi_btn.setCheckable(True)
        self.roi_btn.toggled.connect(self.roi_requested)
        self.note_btn = QPushButton(tr('Поставить заметку (клик на эталоне)'))
        self.note_btn.setCheckable(True)
        self.note_btn.toggled.connect(self.note_requested)
        self.text = QLineEdit()
        self.text.setPlaceholderText(tr('Текст заметки или название области'))
        self.list = QListWidget()
        self.delete = QPushButton(tr('Удалить выбранное'))
        self.delete.clicked.connect(self._delete)
        self.export = menu_button(tr('Экспорт областей интереса ▾'), [(tr('GeoJSON (нужна привязка эталона)'), 'geojson'),
                                                                     (tr('CSV (пиксели и статистика)'), 'csv')], self._export)
        lay = QVBoxLayout(self)
        lay.addWidget(self.text)
        lay.addWidget(self.roi_btn)
        lay.addWidget(self.note_btn)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.delete)
        lay.addWidget(self.export)
        self.list.currentItemChanged.connect(lambda *_a: self._sync_delete())
        self.refresh()

    def _sync_delete(self) -> None:
        set_available(self.delete, self.list.currentItem() is not None, tr('Выберите область или заметку в списке'))

    def refresh(self) -> None:
        self.list.clear()
        for a in self.project.annotations:
            kind = tr('Область') if a['kind'] == 'roi' else tr('Заметка')
            where = ', '.join(f'{v:.0f}' for v in a['rect'])
            item = QListWidgetItem(f'{kind} #{a["id"]}: {a["text"] or tr("без названия")} [{where}]')
            item.setData(Qt.ItemDataRole.UserRole, a['id'])
            item.setToolTip(item.text())
            self.list.addItem(item)
        self._sync_delete()

    def _delete(self) -> None:
        item = self.list.currentItem()
        if item is not None:
            self.project.remove_annotation(item.data(Qt.ItemDataRole.UserRole))
            self.refresh()
            self.changed.emit()

    def _export(self, fmt: str) -> None:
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
        self.use_native = QPushButton(tr('Использовать Native'))
        self.use_qgis = QPushButton(tr('Использовать QGIS/GDAL'))
        self.use_native.clicked.connect(lambda: self.engine_selected.emit('native'))
        self.use_qgis.clicked.connect(lambda: self.engine_selected.emit('qgis'))
        self.note = QLabel(tr('Движки независимы: Native — OpenCV/NumPy; QGIS/GDAL — GDAL-деформация. '
                              'QGIS не входит в переносимую сборку и подключается из установленной среды QGIS. '
                              'Результаты двух движков не объявляются эквивалентными без отдельного сравнения.'))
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
        self.native.setText(tr('Доступен. OpenCV {cv}, NumPy {np}.', cv=cv2.__version__, np=numpy.__version__)
                            + (tr('  Активный.') if active == 'native' else ''))
        q = status['qgis']
        if q['available']:
            try:
                from osgeo import gdal
                from qgis.core import Qgis
                ver = f'QGIS {Qgis.version()}, GDAL {gdal.__version__}'
            except Exception:            # noqa: BLE001 — версия необязательна
                ver = tr('версия не определена')
            self.qgis.setText(tr('Доступен. {version}.', version=ver) + (tr('  Активный.') if active == 'qgis' else ''))
        else:
            self.qgis.setText(tr('Недоступен: {reason} Native продолжает работать без QGIS.', reason=q['reason']))
        self.use_native.setEnabled(active != 'native')
        self.use_native.setToolTip(tr('Native уже активный движок') if active == 'native' else '')
        self.use_qgis.setEnabled(q['available'] and active != 'qgis')
        self.use_qgis.setToolTip(tr('QGIS/GDAL недоступен: {reason}', reason=q['reason']) if not q['available']
                                 else (tr('QGIS/GDAL уже активный движок') if active == 'qgis' else ''))
