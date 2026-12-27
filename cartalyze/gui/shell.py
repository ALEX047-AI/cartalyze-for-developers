"""Оболочка Concept D: верхняя панель (продукт, проект, рабочие пространства, «Вычислить»), строка инструментов,
сворачиваемые боковые панели с «рельсом», шкала эпох под картой, стартовый экран, контекстные панели.

Каждая кнопка выполняет реальное действие главного окна (обработчики передаются из MainWindow); если функция
недоступна — кнопка отключается с подсказкой-причиной.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QImageReader, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..i18n import N_, tr
from .icons import icon, mark_pixmap
from .layouts import ElidedLabel, PageScroll, ResponsiveRow, fresh_minimum_width, set_available
from .theme import PALETTES

COMPACT_WIDTH = 1600          # как @media (max-width:1600px) в макете


def _styled(w: QWidget, name: str) -> QWidget:
    w.setObjectName(name)
    w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    return w


def _label(text: str = '', name: str = '', tip: str = '') -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    if tip:
        lab.setToolTip(tip)
    return lab


def _vline() -> QFrame:
    f = QFrame()
    f.setObjectName('vline')
    f.setFixedSize(1, 22)
    return f


def _repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


# =============================================================================== верхняя панель

class _FlowStep(QWidget):
    """Шаг «Порядок работы»: предпочтительная ширина — по самому длинному слову, чтобы перенос строк не резал слова."""

    def set_texts(self, title: QLabel, text: QLabel) -> None:
        self._title, self._text = title, text

    def sizeHint(self) -> QSize:  # noqa: N802 — переопределение Qt
        base = super().sizeHint()
        t = getattr(self, '_title', None)
        if t is None:
            return base
        m = self.layout().contentsMargins()
        words = [t.fontMetrics().horizontalAdvance(t.text())]
        words += [self._text.fontMetrics().horizontalAdvance(w) for w in self._text.text().split()]
        w = max(max(words) + m.left() + m.right() + 4, 96)
        h = self.layout().heightForWidth(w) if self.layout().hasHeightForWidth() else base.height()
        return QSize(w, max(h, base.height() if h <= 0 else h))


class ProjectBlock(QFrame):
    """Имя проекта и состояние сохранения; щелчок — меню проекта."""

    clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        _styled(self, 'projblock')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 10, 0)
        lay.setSpacing(8)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.name = ElidedLabel('', min_chars=6)
        f = self.name.font()
        f.setBold(True)
        self.name.setFont(f)
        self.name.setMaximumWidth(320)
        row = QHBoxLayout()
        row.setSpacing(5)
        self.dot = QLabel()
        self.dot.setObjectName('envdot')
        self.state = QLabel('')
        self.state.setObjectName('muted')
        row.addWidget(self.dot)
        row.addWidget(self.state)
        row.addStretch(1)
        col.addWidget(self.name)
        col.addLayout(row)
        lay.addLayout(col)
        self.chev = QLabel()
        lay.addWidget(self.chev)
        self.setToolTip(tr('Проект: сохранить, сохранить как, к списку проектов'))

    def set_project(self, name: str, saved_at: str | None, dirty: bool) -> None:
        self.name.setText(name)              # ElidedLabel: сокращение по ширине, полный текст — в подсказке
        if dirty:
            self.state.setText(tr('Не сохранено'))
        elif saved_at:
            self.state.setText(tr('Сохранено {saved_at}', saved_at=saved_at))
        else:
            self.state.setText(tr('Не сохранено') if not saved_at else '')
        self.dot.setProperty('warn', bool(dirty or not saved_at))
        _repolish(self.dot)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class HeaderBar(QWidget):
    """Уровень 1: продукт, проект, рабочие пространства, главное действие и служебные кнопки."""

    ws_selected = Signal(str)

    def __init__(self, workspaces: list[tuple[str, str, str, str]], more: list[tuple[str, str, str, str]]) -> None:
        super().__init__()
        _styled(self, 'topbar')
        self.setFixedHeight(46)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 8, 0)
        lay.setSpacing(0)
        self.mark = QLabel()
        self.mark.setFixedSize(24, 24)
        self.brand = _label('Cartalyze', 'brand')
        lay.addWidget(self.mark)
        lay.addSpacing(6)
        lay.addWidget(self.brand)
        lay.addSpacing(8)
        self.crumb = _label(tr('Проекты'), 'crumb')
        lay.addWidget(self.crumb)
        self.project = ProjectBlock()
        lay.addWidget(self.project)
        lay.addSpacing(6)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.ws_buttons: dict[str, QToolButton] = {}
        self._ws_icons: dict[str, str] = {}
        self.ws_box = QWidget()
        self.ws_box.setStyleSheet('background: transparent;')
        wl = QHBoxLayout(self.ws_box)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(0)
        for key, title, ic, tip in workspaces:
            b = QToolButton()
            b.setObjectName('wstab')
            b.setText(title)
            b.setToolTip(tip)
            b.setCheckable(True)
            b.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setIconSize(QSize(15, 15))
            b.clicked.connect(lambda _=False, k=key: self.ws_selected.emit(k))
            self.group.addButton(b)
            wl.addWidget(b)
            self.ws_buttons[key] = b
            self._ws_icons[key] = ic
        self.more = QToolButton()
        self.more.setObjectName('wstab')
        self.more.setText(tr('Ещё'))
        self.more.setCheckable(True)
        self.more.setToolTip(tr('Объекты, Эпохи, AI Center, Пакет'))
        self.more.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.more_menu = QMenu(self.more)
        self.more_actions: dict[str, QAction] = {}
        self._more_titles = {}
        for key, title, ic, tip in more:
            act = self.more_menu.addAction(title)
            act.setToolTip(tip)
            act.triggered.connect(lambda _=False, k=key: self.ws_selected.emit(k))
            self.more_actions[key] = act
            self._more_titles[key] = title
            self._ws_icons[key] = ic
        self.more.setMenu(self.more_menu)
        wl.addWidget(self.more)
        lay.addWidget(self.ws_box, 1)
        self.spacer = QWidget()
        self.spacer.setStyleSheet('background: transparent;')
        self.spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        lay.addWidget(self.spacer, 1)
        lay.addSpacing(8)
        self.compute = QToolButton()
        self.compute.setObjectName('compute')
        self.compute.setText(tr('Вычислить'))
        self.compute.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.compute.setIconSize(QSize(14, 14))
        self.compute.setMinimumHeight(30)
        lay.addWidget(self.compute)
        lay.addSpacing(8)
        self.icon_buttons: dict[str, QToolButton] = {}
        for key, ic, tip in (('history', 'history', tr('История анализов · Ctrl+H')),
                             ('export', 'exportI', tr('Экспорт результатов · Ctrl+E')),
                             ('assistant', 'chat', tr('Помощник (AI Center) · Ctrl+J')),
                             ('settings', 'gear', tr('Настройки · Ctrl+,')),
                             ('theme', 'sun', tr('Светлая тема')),
                             ('menu', 'menu', tr('Меню: все команды (файл, правка, вид, данные, анализ, справка)'))):
            b = QToolButton()
            b.setObjectName('iconbtn')
            b.setToolTip(tip)
            b.setIconSize(QSize(17, 17))
            b.setFixedSize(32, 32)
            lay.addWidget(b)
            self.icon_buttons[key] = b
            self._ws_icons['btn_' + key] = ic
        self.icon_buttons['menu'].setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._compact = None
        self.set_start_mode(True)

    def set_theme(self, name: str) -> None:
        pal = PALETTES[name]
        self.mark.setPixmap(mark_pixmap(pal['accent'], pal['onaccent'], 24))
        for key, b in self.ws_buttons.items():
            b.setIcon(icon(self._ws_icons[key], pal['mute'], 15))
        self.more.setIcon(icon('more', pal['mute'], 15))
        self.compute.setIcon(icon('play', pal['onaccent'], 14))
        for key, b in self.icon_buttons.items():
            ic = ('sun' if name == 'dark' else 'moon') if key == 'theme' else self._ws_icons['btn_' + key]
            b.setIcon(icon(ic, pal['dim'], 17))
        self.icon_buttons['theme'].setToolTip(tr('Светлая тема') if name == 'dark' else tr('Тёмная тема'))
        self.project.chev.setPixmap(icon('chevD', pal['mute'], 14).pixmap(14, 14))

    def set_start_mode(self, start: bool) -> None:
        """На стартовом экране — только продукт, «Проекты», настройки и тема (как S01)."""
        self.crumb.setVisible(start)
        for w in (self.project, self.ws_box, self.compute, self.icon_buttons['history'],
                  self.icon_buttons['export'], self.icon_buttons['assistant']):
            w.setVisible(not start)
        self.spacer.setVisible(start)
        self._adapt()

    def set_current(self, key: str) -> None:
        self._current = key if (key in self.ws_buttons or key in self.more_actions) else None
        if key in self.ws_buttons:
            self.ws_buttons[key].setChecked(True)
            self.more.setChecked(False)
            self.more.setText(tr('Ещё'))
        elif key in self.more_actions:
            self.group.setExclusive(False)
            for b in self.ws_buttons.values():
                b.setChecked(False)
            self.group.setExclusive(True)
            self.more.setChecked(True)
            self.more.setText(self._more_titles[key])
        self._adapt()

    def current(self) -> str | None:
        """Ключ текущего пространства (включая пространства меню «Ещё»)."""
        cur = getattr(self, '_current', None)
        if cur is not None:
            return cur
        for k, b in self.ws_buttons.items():
            if b.isChecked():
                return k
        return None

    def set_compact(self, compact: bool) -> None:
        """1366: вкладки без иконок, кнопки уплотнены (как @media max-width:1600px)."""
        if compact == self._compact:
            return
        self._compact = compact
        self.project.name.setMaximumWidth(220 if compact else 320)
        self._adapt()

    def _apply_level(self, level: int) -> None:
        """0 — вкладки с иконкой и текстом; 1 — только текст (1366); 2 — только иконки, название в подсказке."""
        style = (Qt.ToolButtonStyle.ToolButtonTextBesideIcon, Qt.ToolButtonStyle.ToolButtonTextOnly,
                 Qt.ToolButtonStyle.ToolButtonIconOnly)[level]
        for b in list(self.ws_buttons.values()) + [self.more]:
            if b.toolButtonStyle() != style:
                b.setToolButtonStyle(style)

    def _adapt(self) -> None:
        """Подобрать самый подробный вид вкладок, который помещается по ширине (масштаб 125–200 %, узкое окно)."""
        if getattr(self, '_adapting', False):
            return
        self._adapting = True
        try:
            for level in range(1 if self._compact else 0, 3):
                self._apply_level(level)
                if fresh_minimum_width(self) <= self.width():
                    break
        finally:
            self._adapting = False

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._adapt()


# =============================================================================== строка инструментов

class ToolRow(QWidget):
    """Уровень 2: инструменты рабочего пространства, режимы сравнения, переключатели панелей."""

    def __init__(self) -> None:
        super().__init__()
        _styled(self, 'toolrow')
        self.setFixedHeight(42)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(3)
        self.caption = _label('', 'wscap')
        lay.addWidget(self.caption)
        self.tools_box = QHBoxLayout()
        self.tools_box.setSpacing(2)
        lay.addLayout(self.tools_box)
        self.sep1 = _vline()
        lay.addSpacing(4)
        lay.addWidget(self.sep1)
        lay.addSpacing(4)
        self.seg = QFrame()
        self.seg.setObjectName('seg')
        sl = QHBoxLayout(self.seg)
        sl.setContentsMargins(2, 2, 2, 2)
        sl.setSpacing(2)
        self.seg_box = sl
        lay.addWidget(self.seg)
        self.view_seg = QFrame()
        self.view_seg.setObjectName('seg')
        vl = QHBoxLayout(self.view_seg)
        vl.setContentsMargins(2, 2, 2, 2)
        vl.setSpacing(2)
        self.view_box = vl
        lay.addWidget(self.view_seg)
        self.view_seg.hide()
        # «Камера» 3D-сцены (Concept D: Перспектива · P, Сверху · T, Низкий угол · L) — только в пространстве 3D
        self.cam_seg = QFrame()
        self.cam_seg.setObjectName('seg')
        cl = QHBoxLayout(self.cam_seg)
        cl.setContentsMargins(2, 2, 2, 2)
        cl.setSpacing(2)
        self.cam_box = cl
        lay.addWidget(self.cam_seg)
        self.cam_seg.hide()
        self.extra_box = QHBoxLayout()
        self.extra_box.setSpacing(6)
        lay.addSpacing(6)
        lay.addLayout(self.extra_box)
        lay.addStretch(1)
        self.panel_box = QHBoxLayout()
        self.panel_box.setSpacing(2)
        lay.addLayout(self.panel_box)
        self.tool_buttons: dict[str, QToolButton] = {}
        self.mode_buttons: dict[str, QToolButton] = {}
        self.view_buttons: dict[str, QToolButton] = {}
        self.cam_buttons: dict[str, QToolButton] = {}
        self.panel_buttons: dict[str, QToolButton] = {}

    @staticmethod
    def _button(action: QAction, name: str) -> QToolButton:
        b = QToolButton()
        b.setObjectName(name)
        b.setDefaultAction(action)
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setIconSize(QSize(15, 15))
        b.setMinimumHeight(30 if name == 'tool' else 26)
        return b

    def add_tool(self, key: str, action: QAction) -> QToolButton:
        b = self._button(action, 'tool')
        self.tools_box.addWidget(b)
        self.tool_buttons[key] = b
        return b

    def add_mode(self, key: str, action: QAction) -> QToolButton:
        b = self._button(action, 'segbtn')
        self.seg_box.addWidget(b)
        self.mode_buttons[key] = b
        return b

    def add_view(self, key: str, action: QAction) -> QToolButton:
        b = self._button(action, 'segbtn')
        self.view_box.addWidget(b)
        self.view_buttons[key] = b
        return b

    def add_camera(self, key: str, action: QAction) -> QToolButton:
        b = self._button(action, 'segbtn')
        self.cam_box.addWidget(b)
        self.cam_buttons[key] = b
        return b

    def add_panel_toggle(self, key: str, action: QAction) -> QToolButton:
        b = self._button(action, 'paneltoggle')
        self.panel_box.addWidget(b)
        self.panel_buttons[key] = b
        return b

    def set_tools_visible(self, keys) -> None:
        keys = set(keys)
        for k, b in self.tool_buttons.items():
            b.setVisible(k in keys)
        self._adapt()

    def set_modes_visible(self, on: bool) -> None:
        self.seg.setVisible(on)
        self.sep1.setVisible(on)
        self._adapt()

    def set_compact(self, compact: bool) -> None:
        self._compact = compact
        self._adapt()

    def _apply_level(self, level: int) -> None:
        """0 — всё с подписями; 1 — без подписи пространства, переключатели панелей иконками (1366);
        2 — режимы сравнения иконками; 3 — и инструменты иконками (подписи — в подсказках действий)."""
        self.caption.setVisible(level == 0)
        text = Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        only = Qt.ToolButtonStyle.ToolButtonIconOnly
        for group, from_level in ((self.panel_buttons, 1), (self.mode_buttons, 2), (self.view_buttons, 2),
                                  (self.cam_buttons, 2),
                                  (self.tool_buttons, 3)):
            style = only if level >= from_level else text
            for b in group.values():
                if b.toolButtonStyle() != style:
                    b.setToolButtonStyle(style)

    def _adapt(self) -> None:
        if getattr(self, '_adapting', False):
            return
        self._adapting = True
        try:
            for level in range(1 if getattr(self, '_compact', False) else 0, 4):
                self._apply_level(level)
                if fresh_minimum_width(self) <= self.width():
                    break
        finally:
            self._adapting = False

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._adapt()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._adapt()


# =============================================================================== боковые панели

class VerticalLabel(QWidget):
    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text
        self.color = QColor('#8c96a0')
        self.setFixedWidth(20)
        self.setMinimumHeight(QLabel(text).fontMetrics().horizontalAdvance(text) + 16)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setPen(self.color)
        f = p.font()
        f.setBold(True)
        f.setPointSizeF(max(7.5, f.pointSizeF() - 0.5))
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 106)
        p.setFont(f)
        p.translate(self.width() / 2 + 4, self.height() - 4)
        p.rotate(-90)
        p.drawText(0, 0, self.text.upper())


class Rail(QWidget):
    """Свёрнутая панель: узкая полоса с кнопкой «показать» и вертикальной подписью."""

    show_requested = Signal()

    def __init__(self, text: str, tip: str, side: str) -> None:
        super().__init__()
        _styled(self, 'rail')
        self.side = side
        self.setFixedWidth(36)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 6)
        lay.setSpacing(4)
        self.button = QToolButton()
        self.button.setObjectName('railbtn')
        self.button.setToolTip(tip)
        self.button.setIconSize(QSize(16, 16))
        self.button.clicked.connect(self.show_requested)
        self.label = VerticalLabel(text)
        self.label.setToolTip(tip)
        lay.addWidget(self.button, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.label, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addStretch(1)

    def mousePressEvent(self, event) -> None:
        self.show_requested.emit()
        super().mousePressEvent(event)

    def set_theme(self, pal: dict) -> None:
        self.button.setIcon(icon('panelL' if self.side == 'left' else 'panelR', pal['dim'], 16))
        self.label.color = QColor(pal['mute'])
        self.label.update()


class SidePanel(QWidget):
    """Боковая панель: заголовок (иконка, название, свернуть) и страницы по ключам."""

    visibility_changed = Signal(bool)
    collapse_requested = Signal()
    page_changed = Signal(str)

    def __init__(self, side: str, collapse_tip: str) -> None:
        super().__init__()
        _styled(self, 'sidepanel')
        self.side = side
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = _styled(QWidget(), 'phd')
        head.setFixedHeight(38)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(12, 0, 4, 0)
        hl.setSpacing(8)
        self.head_icon = QLabel()
        self.title = _label('', 'phdtitle')
        self.head_extra = QHBoxLayout()
        self.collapse = QToolButton()
        self.collapse.setObjectName('railbtn')
        self.collapse.setToolTip(collapse_tip)
        self.collapse.setIconSize(QSize(15, 15))
        self.collapse.clicked.connect(self.collapse_requested)
        hl.addWidget(self.head_icon)
        hl.addWidget(self.title, 1)
        hl.addLayout(self.head_extra)
        hl.addWidget(self.collapse)
        self.head = head
        lay.addWidget(head)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.pages: dict[str, tuple[QWidget, str, str]] = {}
        self._holders: dict[str, QWidget] = {}
        self._base_min = 0
        self._key = ''
        self._pal = PALETTES['dark']

    def add_page(self, key: str, widget: QWidget, title: str, ic: str, scroll: bool | None = None) -> None:
        """Страница панели; у правой панели — в вертикальной прокрутке (PageScroll), чтобы при 125–200 % и малой
        высоте окна виджеты не накладывались, а панель не сжималась уже содержимого."""
        self.pages[key] = (widget, title, ic)
        holder = PageScroll(widget) if (self.side == 'right' if scroll is None else scroll) else widget
        self._holders[key] = holder
        self.stack.addWidget(holder)
        if not self._key:
            self.set_page(key)

    def page_holder(self, key: str) -> QWidget | None:
        return self._holders.get(key)

    def set_page(self, key: str) -> None:
        if key not in self.pages:
            return
        widget, title, ic = self.pages[key]
        self.stack.setCurrentWidget(self._holders.get(key, widget))
        self._sync_min_width()
        self.title.setText(title)
        self.head_icon.setPixmap(icon(ic, self._pal['accent'], 15).pixmap(15, 15))
        changed = key != self._key
        self._key = key
        if changed:
            self.page_changed.emit(key)

    def current_key(self) -> str:
        return self._key

    def setMinimumWidth(self, w: int) -> None:  # noqa: N802 — базовый минимум; фактический — не уже страницы
        self._base_min = w
        self._sync_min_width()

    def _sync_min_width(self) -> None:
        holder = self.stack.currentWidget()
        need = holder.minimumSizeHint().width() if holder is not None else 0
        if holder is not None:
            need = max(need, holder.minimumWidth())
        QWidget.setMinimumWidth(self, max(self._base_min, need))

    def event(self, e) -> bool:
        if e.type() == QEvent.Type.LayoutRequest:
            self._sync_min_width()
        return super().event(e)

    def set_theme(self, pal: dict) -> None:
        self._pal = pal
        self.collapse.setIcon(icon('chevL' if self.side == 'left' else 'chevR', pal['dim'], 15))
        if self._key:
            self.set_page(self._key)

    def setVisible(self, visible: bool) -> None:  # noqa: N802 — переопределение Qt
        was = not self.isHidden()
        super().setVisible(visible)
        if was != visible:
            self.visibility_changed.emit(visible)


# =============================================================================== шкала эпох

class EpochTrack(QWidget):
    """Ось лет: отметки датированных слоёв, эпохи A/B (карточки над осью, годы под осью), Δ лет."""

    epoch_menu = Signal(str, QPointF)          # layer_id, глобальная точка

    def __init__(self) -> None:
        super().__init__()
        self.entries: list[dict] = []
        self.pal = PALETTES['dark']
        self.setMinimumHeight(56)
        self.setMouseTracking(True)
        self._marks: list[tuple[float, str]] = []
        self.card_rects: list = []

    def set_entries(self, entries: list[dict]) -> None:
        self.entries = sorted(entries, key=lambda e: e['year'])
        self.update()

    def _range(self) -> tuple[float, float]:
        years = [e['year'] for e in self.entries]
        lo, hi = min(years), max(years)
        span = max(hi - lo, 10.0)
        step = 10 if span <= 80 else 20 if span <= 160 else 50
        lo = math.floor((lo - span * 0.08) / step) * step
        hi = math.ceil((hi + span * 0.08) / step) * step
        return lo, hi

    def paintEvent(self, _e) -> None:
        pal = self.pal
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        if not self.entries:
            p.setPen(QColor(pal['mute']))
            p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter,
                       tr('Нет датированных слоёв: укажите даты источников (Журнал → Временная шкала)'))
            return
        lo, hi = self._range()
        x0, x1 = 20.0, w - 20.0
        axis_y = 33.0

        def X(y: float) -> float:
            return x0 + (y - lo) / max(1e-9, hi - lo) * (x1 - x0)

        p.setPen(QPen(QColor(pal['line2']), 1))
        p.drawLine(QPointF(x0, axis_y), QPointF(x1, axis_y))
        step = 10 if hi - lo <= 90 else 20 if hi - lo <= 180 else 50
        mono = QFont('JetBrains Mono')
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSizeF(7.5)
        p.setFont(mono)
        # подписи лет не должны сливаться (узкая шкала при 125–200 %): шаг подписей растёт до 10/20/50/100… лет
        label_w = p.fontMetrics().horizontalAdvance('0000') + 6
        px_per_year = (x1 - x0) / max(1e-9, hi - lo)
        for cand in (10, 20, 50, 100, 200, 500, 1000):
            if cand >= step and cand * px_per_year >= label_w:
                step = cand
                break
        else:
            step = 1000
        y = math.ceil(lo / step) * step
        while y <= hi + 1e-6:
            x = X(y)
            p.setPen(QPen(QColor(pal['line2']), 1))
            p.drawLine(QPointF(x, axis_y + 2), QPointF(x, axis_y + 5))
            p.setPen(QColor(pal['mute']))
            p.drawText(QRectF(x - 20, axis_y + 6, 40, 14), Qt.AlignmentFlag.AlignCenter, f'{int(y)}')
            y += step
        a = next((e for e in self.entries if e.get('ep') == 'a'), None)
        b = next((e for e in self.entries if e.get('ep') == 'b'), None)
        if a and b:
            xa, xb = sorted((X(a['year']), X(b['year'])))
            from PySide6.QtGui import QLinearGradient
            g = QLinearGradient(xa, 0, xb, 0)
            ca, cb = QColor(pal['ep_a']), QColor(pal['ep_b'])
            ca.setAlpha(150)
            cb.setAlpha(150)
            g.setColorAt(0, ca if X(a['year']) <= X(b['year']) else cb)
            g.setColorAt(1, cb if X(a['year']) <= X(b['year']) else ca)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(QRectF(xa, axis_y - 2, xb - xa, 5), 2, 2)
        self._marks = []
        for e in self.entries:
            x = X(e['year'])
            color = QColor(pal['ep_a'] if e.get('ep') == 'a' else pal['ep_b'] if e.get('ep') == 'b' else pal['mute'])
            p.setPen(QPen(color, 2))
            p.setBrush(QColor(pal['bg']))
            p.drawEllipse(QPointF(x, axis_y), 3.5, 3.5)
            self._marks.append((x, e['layer_id']))
        # карточки эпох над осью, привязанные внутренним краем к году; при сближении — без наложения
        ui = QFont(self.font())
        ui.setPointSizeF(8)
        p.setFont(mono)
        dtxt = tr('Δ {years:.0f} лет', years=abs(b['year'] - a['year'])) if a and b else ''
        dw = p.fontMetrics().horizontalAdvance(dtxt) + 12 if dtxt else 0
        p.setFont(ui)
        fm = p.fontMetrics()
        cards = []
        for e, letter in ((a, 'A'), (b, 'B')):
            if not e:
                continue
            text = f'{e["label"]}'
            tw = min(fm.horizontalAdvance(text), 180)
            x = X(e['year'])
            other = b if letter == 'A' else a
            left_side = other is not None and X(other['year']) > x
            cards.append({'e': e, 'letter': letter, 'text': text, 'tw': tw, 'x': x, 'left': left_side})
        for c in cards:
            cw = 34 + c['tw']
            cx = c['x'] - 8 if c['left'] else c['x'] - cw + 8
            c['cx'] = max(2.0, min(w - cw - 2, cx))
        show_delta = bool(dtxt)
        if len(cards) == 2:
            lc, rc = sorted(cards, key=lambda c: c['x'])   # порядок карточек = порядок лет на оси
            gap = 6.0
            need = lc['cx'] + 34 + lc['tw'] + gap + (dw + gap if dtxt else 0)
            if need > rc['cx']:                     # карточки сталкиваются: делим ширину и укорачиваем подписи
                mid = (lc['x'] + rc['x']) / 2
                room = dw / 2 + gap if dtxt else gap / 2
                lc_right, rc_left = mid - room, mid + room
                lc['tw'] = max(28.0, min(lc['tw'], lc_right - 34 - max(2.0, lc['cx'])))
                lc['cx'] = max(2.0, min(lc['cx'], lc_right - 34 - lc['tw']))
                rc['cx'] = max(rc['cx'], rc_left)
                rc['tw'] = max(28.0, min(rc['tw'], w - 2 - 34 - rc['cx']))
                if lc['cx'] + 34 + lc['tw'] + gap > rc['cx']:
                    show_delta = False
                    rc['cx'] = lc['cx'] + 34 + lc['tw'] + gap
                    rc['tw'] = max(20.0, min(rc['tw'], w - 2 - 34 - rc['cx']))
        for c in cards:
            cx, tw, letter = c['cx'], c['tw'], c['letter']
            cw = 34 + tw
            rect = QRectF(cx, 4, cw, 20)
            p.setPen(QPen(QColor(pal['accent_line']), 1))
            p.setBrush(QColor(pal['accent_soft']))
            p.drawRoundedRect(rect, 4, 4)
            badge = QRectF(cx + 3, 7, 16, 14)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal['ep_a'] if letter == 'A' else pal['ep_b']))
            p.drawRoundedRect(badge, 3, 3)
            p.setPen(QColor(pal['on_ep_a'] if letter == 'A' else pal['onaccent']))
            bf = QFont(ui)
            bf.setBold(True)
            p.setFont(bf)
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, letter)
            p.setFont(ui)
            p.setPen(QColor(pal['text']))
            p.drawText(QRectF(cx + 24, 4, tw + 4, 20), Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(c['text'], Qt.TextElideMode.ElideRight, int(tw)))
        self.card_rects = [QRectF(c['cx'], 4, 34 + c['tw'], 20) for c in cards]
        # подписи карточек могут сокращаться многоточием — полный текст эпох A/B всегда в подсказке
        tip = '\n'.join([f"{c['letter']}: {c['text']}" for c in cards] + ([dtxt] if dtxt else []))
        if tip != self.toolTip():
            self.setToolTip(tip)
        if show_delta:
            lc_end = min((c['cx'] + 34 + c['tw'] for c in cards), default=0)
            rc_start = max((c['cx'] for c in cards), default=w)
            mid = (lc_end + rc_start) / 2 if len(cards) == 2 else (X(a['year']) + X(b['year'])) / 2
            p.setFont(mono)
            p.setPen(QColor(pal['dim']))
            p.fillRect(QRectF(mid - dw / 2, 8, dw, 14), QColor(pal['bg']))
            p.drawText(QRectF(mid - dw / 2, 8, dw, 14), Qt.AlignmentFlag.AlignCenter, dtxt)

    def mousePressEvent(self, event) -> None:
        x = event.position().x()
        best = min(self._marks, key=lambda m: abs(m[0] - x), default=None)
        if best is not None and abs(best[0] - x) <= 10:
            self.epoch_menu.emit(best[1], self.mapToGlobal(event.position()))
        super().mousePressEvent(event)


class EpochStrip(QWidget):
    """Полоса «Эпохи» под картой: пара A/B, ось лет, A⇄B, «+ Эпоха»."""

    swap_requested = Signal()
    add_requested = Signal()
    epoch_chosen = Signal(str, str)        # 'a'|'b', layer_id

    def __init__(self) -> None:
        super().__init__()
        _styled(self, 'epochstrip')
        self.setFixedHeight(58)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QWidget()
        head.setStyleSheet('background: transparent;')
        head.setFixedWidth(132)
        hl = QVBoxLayout(head)
        hl.setContentsMargins(12, 8, 8, 8)
        hl.setSpacing(1)
        cap = _label(tr('ЭПОХИ'), 'cap')
        self.pair = QLabel('—')
        f = self.pair.font()
        f.setBold(True)
        self.pair.setFont(f)
        hl.addWidget(cap)
        hl.addWidget(self.pair)
        lay.addWidget(head)
        sep = QFrame()
        sep.setObjectName('hline')
        sep.setFixedWidth(1)
        lay.addWidget(sep)
        self.track = EpochTrack()
        self.track.epoch_menu.connect(self._menu)
        lay.addWidget(self.track, 1)
        sep2 = QFrame()
        sep2.setObjectName('hline')
        sep2.setFixedWidth(1)
        lay.addWidget(sep2)
        right = QHBoxLayout()
        right.setContentsMargins(10, 0, 10, 0)
        right.setSpacing(6)
        self.swap = QPushButton('A⇄B')
        self.swap.setObjectName('sbtn')
        self.swap.setToolTip(tr('Поменять эпохи A и B местами (роли эталона и совмещаемой, контрольные точки)'))
        self.swap.clicked.connect(self.swap_requested)
        self.add = QPushButton(tr('+ Эпоха'))
        self.add.setObjectName('sbtn')
        self.add.setToolTip(tr('Импорт карты новой эпохи · Ctrl+I'))
        self.add.clicked.connect(self.add_requested)
        right.addWidget(self.swap)
        right.addWidget(self.add)
        lay.addLayout(right)
        self._layers: dict[str, str] = {}

    def set_theme(self, pal: dict) -> None:
        self.track.pal = pal
        self.track.update()

    def set_data(self, entries: list[dict], pair_text: str, can_swap: bool, layer_names: dict[str, str]) -> None:
        self.track.set_entries(entries)
        self.pair.setText(pair_text)
        self.swap.setEnabled(can_swap)
        self._layers = layer_names

    def _menu(self, layer_id: str, pos: QPointF) -> None:
        m = QMenu(self)
        name = self._layers.get(layer_id, layer_id)
        m.addAction(tr('Сделать эпохой A: {name}', name=name), lambda: self.epoch_chosen.emit('a', layer_id))
        m.addAction(tr('Сделать эпохой B: {name}', name=name), lambda: self.epoch_chosen.emit('b', layer_id))
        m.popup(pos.toPoint())


# =============================================================================== стартовый экран

def recent_info(path: str) -> dict:
    """Сведения о недавнем проекте из файла .czproj без загрузки данных: имя, эпохи, CRS, слои, превью."""
    p = Path(path)
    info = {'path': str(p), 'name': p.stem, 'epochs': '—', 'crs': '—', 'layers': 0, 'runs': 0,
            'modified': time.strftime(tr('%d.%m.%Y %H:%M'), time.localtime(p.stat().st_mtime)) if p.exists() else '—',
            'mtime': p.stat().st_mtime if p.exists() else 0.0, 'preview': None, 'ok': True}
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        info['ok'] = False
        info['epochs'] = tr('файл не читается')
        return info
    layers = data.get('layers', []) or []
    info['name'] = data.get('name') or p.stem
    info['layers'] = len(layers)
    info['runs'] = len(data.get('runs', []) or [])
    by_id = {x.get('id'): x for x in layers}
    ep = data.get('epochs') or {}
    years = []
    for k in ('a', 'b'):
        lay = by_id.get(ep.get(k))
        if lay is not None:
            years.append(f'{k.upper()} {lay.get("date") or "?"}')
    if years:
        info['epochs'] = ' · '.join(years)
    else:
        dates = sorted({x.get('date') for x in layers if x.get('date')})
        info['epochs'] = f'{dates[0]}–{dates[-1]}' if len(dates) > 1 else (dates[0] if dates else '—')
    extra = data.get('extra') or {}
    crs = extra.get('crs') if isinstance(extra, dict) else None
    if not crs:
        crs = next((x.get('info', {}).get('crs') for x in layers if x.get('kind') == 'vector'
                    and x.get('info', {}).get('crs')), None)
    info['crs'] = crs or '—'
    raster = next((x for x in layers if x.get('role') == 'reference'),
                  next((x for x in layers if x.get('kind') == 'raster'), None))
    if raster is not None:
        rp = Path(raster.get('path', ''))
        if not rp.is_absolute():
            rp = (p.parent / rp).resolve()
        info['preview'] = str(rp)
    return info


def preview_pixmap(path: str | None, w: int, h: int) -> QPixmap | None:
    if not path or not Path(path).is_file():
        return None
    reader = QImageReader(path)
    size = reader.size()
    if size.isValid() and size.width() > 0:
        k = max(w / size.width(), h / size.height())
        reader.setScaledSize(QSize(max(1, int(size.width() * k)), max(1, int(size.height() * k))))
    img = reader.read()
    if img.isNull():
        return None
    pm = QPixmap.fromImage(img)
    x = max(0, (pm.width() - w) // 2)
    y = max(0, (pm.height() - h) // 2)
    return pm.copy(x, y, min(w, pm.width()), min(h, pm.height()))


class StartScreen(QWidget):
    """S01: действия и среда слева, недавние проекты с поиском в центре, превью проекта справа."""

    open_requested = Signal(str)
    reveal_requested = Signal(str)

    FLOW = ((N_('Импорт'), N_('Растры, GeoTIFF, GeoJSON с метаданными')),
            (N_('Нормализация'), N_('Приведение CRS, разрешения и атрибутов')),
            (N_('Регистрация'), N_('Контрольные точки или SIFT/ORB')),
            (N_('Анализ'), N_('Различия, объекты, статистика')),
            (N_('Проверка'), N_('Метрики качества и ручная проверка')),
            (N_('Экспорт'), N_('Слои, таблицы и метаданные запуска')))

    def __init__(self, actions: list[tuple[str, str, str, object, bool]], version: str) -> None:
        super().__init__()
        self.setObjectName('startpage')
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        # ---- левая колонка
        left = _styled(QWidget(), 'sxl')
        self.left = left
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        act = QVBoxLayout()
        act.setContentsMargins(14, 16, 14, 16)
        act.setSpacing(6)
        self.buttons: dict[str, QPushButton] = {}
        for key, text, tip, fn, primary in actions:
            b = QPushButton(text)
            b.setProperty('primary', primary)
            b.setProperty('startaction', True)
            b.setMinimumHeight(34)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, f=fn: f())
            act.addWidget(b)
            self.buttons[key] = b
        ll.addLayout(act)
        ll.addWidget(self._hline())
        env = QVBoxLayout()
        env.setContentsMargins(14, 14, 14, 14)
        env.setSpacing(8)
        env.addWidget(_label(tr('СРЕДА'), 'cap'))
        self.env_grid = QGridLayout()
        self.env_grid.setHorizontalSpacing(9)
        self.env_grid.setVerticalSpacing(7)
        env.addLayout(self.env_grid)
        self.env_note = _label(tr('Ручные функции работают без помощника и без сети.'), 'muted')
        self.env_note.setWordWrap(True)
        env.addWidget(self.env_note)
        ll.addLayout(env)
        ll.addStretch(1)
        ll.addWidget(self._hline())
        foot = QVBoxLayout()
        foot.setContentsMargins(14, 10, 14, 12)
        foot.setSpacing(2)
        v = _label(f'Cartalyze {version}', 'mono')
        foot.addWidget(v)
        keep = _label(tr('Исходные данные не изменяются'), 'muted')
        keep.setWordWrap(True)                    # шрифты Linux шире: 212 < 215 пикс. без переноса
        foot.addWidget(keep)
        ll.addLayout(foot)
        lay.addWidget(left)
        lay.addWidget(self._vsep())
        # ---- центр: недавние проекты
        center = _styled(QWidget(), 'sxc')
        cl = QVBoxLayout(center)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        head = QWidget()
        head.setFixedHeight(52)
        head.setStyleSheet('background: transparent;')
        hl = QHBoxLayout(head)
        hl.setContentsMargins(18, 0, 18, 0)
        hl.setSpacing(10)
        t = _label(tr('Недавние проекты'), 'h2')
        self.count_tag = _label('0', 'tag')
        self.count_tag.setFixedHeight(20)
        self.count_tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr('Поиск по названию или пути'))
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(260)
        self.search.textChanged.connect(self._filter)
        hl.addWidget(t)
        hl.addWidget(self.count_tag)
        hl.addStretch(1)
        hl.addWidget(self.search)
        cl.addWidget(head)
        cl.addWidget(self._hline())
        self.table = QTableWidget(0, 4)
        self.table.setObjectName('recent')
        self.table.setHorizontalHeaderLabels([tr('Проект'), tr('Эпохи'), 'CRS', tr('Изменён')])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c, wdt in ((1, 150), (2, 110), (3, 120)):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(c, wdt)
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._selected)
        self.table.cellDoubleClicked.connect(lambda r, _c: self._open_row(r))
        cl.addWidget(self.table, 1)
        self.recent_box = QVBoxLayout()           # состояние «пусто» (совместимость: recent_box)
        self.recent_box.setContentsMargins(18, 8, 18, 0)
        cl.addLayout(self.recent_box)
        self.recent_spacer = QWidget()            # занимает место таблицы, когда список пуст
        cl.addWidget(self.recent_spacer, 1)
        note = _label(tr('Двойной щелчок — открыть проект. Проект хранит ссылки на исходные файлы, их контрольные '
                      'суммы, CRS и историю вычислений.'), 'muted')
        note.setWordWrap(True)
        note.setContentsMargins(18, 10, 18, 10)
        cl.addWidget(note)
        cl.addWidget(self._hline())
        flow = QVBoxLayout()
        flow.setContentsMargins(18, 14, 18, 16)
        flow.setSpacing(14)
        flow.addWidget(_label(tr('ПОРЯДОК РАБОТЫ'), 'cap'))
        # шаги переносятся на следующую строку, если не помещаются (узкое окно, крупный масштаб, шрифты Linux)
        steps = ResponsiveRow(spacing=0)
        for i, (title, text) in enumerate(self.FLOW, 1):
            title, text = tr(title), tr(text)
            st = _styled(_FlowStep(), 'flowstep')
            st.setProperty('first', i == 1)
            sl = QVBoxLayout(st)
            sl.setContentsMargins(0, 6, 12, 4)
            sl.setSpacing(2)
            sl.addWidget(_label(f'{i}', 'flownum'))
            b = QLabel(title)
            fb = b.font()
            fb.setBold(True)
            b.setFont(fb)
            sl.addWidget(b)
            d = _label(text, 'muted')
            d.setWordWrap(True)
            sl.addWidget(d)
            sl.addStretch(1)                       # содержимое шага — к верху строки
            st.set_texts(b, d)
            steps.addWidget(st)
        flow.addLayout(steps)
        cl.addLayout(flow)
        lay.addWidget(center, 1)
        lay.addWidget(self._vsep())
        # ---- правая колонка: превью
        right = _styled(QWidget(), 'sxr')
        self.right = right
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        self.preview = _label('', 'preview')
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedHeight(220)
        rl.addWidget(self.preview)
        info = QVBoxLayout()
        info.setContentsMargins(14, 14, 14, 10)
        info.setSpacing(3)
        self.pv_name = _label('', 'h2')
        self.pv_name.setWordWrap(True)
        self.pv_path = _label('', 'muted')
        self.pv_path.setWordWrap(True)
        info.addWidget(self.pv_name)
        info.addWidget(self.pv_path)
        rl.addLayout(info)
        kv = QGridLayout()
        kv.setContentsMargins(14, 0, 14, 0)
        kv.setVerticalSpacing(6)
        self.pv_kv: dict[str, QLabel] = {}
        for i, k in enumerate((N_('Эпохи'), N_('Слоёв'), N_('CRS проекта'), N_('Запусков в истории'), N_('Изменён'))):
            kv.addWidget(_label(tr(k), 'muted'), i, 0)
            v = _label('—', 'mono')
            kv.addWidget(v, i, 1)
            self.pv_kv[k] = v
        kv.setColumnStretch(1, 1)
        rl.addLayout(kv)
        rl.addStretch(1)
        rl.addWidget(self._hline())
        btns = QHBoxLayout()
        btns.setContentsMargins(12, 10, 12, 10)
        btns.setSpacing(6)
        self.folder_btn = QPushButton(tr('Показать в папке'))
        self.open_btn = QPushButton(tr('Открыть'))
        self.open_btn.setProperty('primary', True)
        self.folder_btn.clicked.connect(lambda: self._current() and self.reveal_requested.emit(self._current()))
        self.open_btn.clicked.connect(lambda: self._current() and self.open_requested.emit(self._current()))
        btns.addWidget(self.folder_btn, 1)
        btns.addWidget(self.open_btn, 1)
        rl.addLayout(btns)
        lay.addWidget(right)
        self.items: list[dict] = []
        self.set_compact(False)

    @staticmethod
    def _hline() -> QFrame:
        f = QFrame()
        f.setObjectName('hline')
        f.setFixedHeight(1)
        return f

    @staticmethod
    def _vsep() -> QFrame:
        f = QFrame()
        f.setObjectName('hline')
        f.setFixedWidth(1)
        return f

    def set_compact(self, compact: bool) -> None:
        self.left.setFixedWidth(240 if compact else 280)
        self.right.setFixedWidth(320 if compact else 380)
        self.preview.setFixedHeight(180 if compact else 220)
        self.table.setColumnHidden(2, compact)
        self.search.setFixedWidth(220 if compact else 260)

    def set_env(self, rows: list[tuple[str, str, str, str]]) -> None:
        """rows: (состояние 'ok'|'off'|'warn', название, значение, подсказка)."""
        while self.env_grid.count():
            w = self.env_grid.takeAt(0).widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for i, (state, name, value, tip) in enumerate(rows):
            dot = QLabel()
            dot.setObjectName('envdot')
            dot.setProperty('off', state == 'off')
            dot.setProperty('warn', state == 'warn')
            n = QLabel(name)
            n.setToolTip(tip)
            v = _label(value, 'muted')
            v.setToolTip(tip)
            self.env_grid.addWidget(dot, i, 0, Qt.AlignmentFlag.AlignVCenter)
            self.env_grid.addWidget(n, i, 1)
            self.env_grid.addWidget(v, i, 2, Qt.AlignmentFlag.AlignRight)
        self.env_grid.setColumnStretch(1, 1)

    def env_text(self) -> str:
        out = []
        for i in range(self.env_grid.count()):
            w = self.env_grid.itemAt(i).widget()
            if isinstance(w, QLabel) and w.text():
                out.append(w.text())
        return ' '.join(out)

    def set_recent(self, items: list[dict]) -> None:
        self.items = items
        self.count_tag.setText(str(len(items)))
        self.table.setRowCount(len(items))
        for r, it in enumerate(items):
            name = QTableWidgetItem(f'{it["name"]}\n{it["path"]}')
            name.setToolTip(it['path'])
            name.setData(Qt.ItemDataRole.UserRole, it['path'])
            self.table.setItem(r, 0, name)
            for c, key in ((1, 'epochs'), (2, 'crs'), (3, 'modified')):
                cell = QTableWidgetItem(str(it[key]))
                cell.setToolTip(str(it[key]))
                self.table.setItem(r, c, cell)
        self.table.setVisible(bool(items))
        self.recent_spacer.setVisible(not items)
        if items:
            self.table.selectRow(0)
        else:
            self._show(None)
        self._filter(self.search.text())

    def _filter(self, text: str) -> None:
        t = text.strip().lower()
        for r, it in enumerate(self.items):
            self.table.setRowHidden(r, bool(t) and t not in (it['name'] + ' ' + it['path']).lower())

    def _current(self) -> str | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        return self.items[rows[0].row()]['path']

    def _selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        self._show(self.items[rows[0].row()] if rows else None)

    def _open_row(self, row: int) -> None:
        if 0 <= row < len(self.items):
            self.open_requested.emit(self.items[row]['path'])

    def _show(self, it: dict | None) -> None:
        self.open_btn.setEnabled(it is not None and it['ok'])
        self.folder_btn.setEnabled(it is not None)
        if it is None:
            self.preview.setPixmap(QPixmap())
            self.preview.setText(tr('Проект не выбран'))
            self.pv_name.setText('')
            self.pv_path.setText('')
            for v in self.pv_kv.values():
                v.setText('—')
            return
        pm = preview_pixmap(it.get('preview'), max(200, self.right.width() or 380), self.preview.height())
        if pm is not None:
            self.preview.setPixmap(pm)
        else:
            self.preview.setPixmap(QPixmap())
            self.preview.setText(tr('Предпросмотр недоступен'))
        self.pv_name.setText(it['name'])
        self.pv_path.setText(it['path'])
        for k, key in ((N_('Эпохи'), 'epochs'), (N_('Слоёв'), 'layers'), (N_('CRS проекта'), 'crs'),
                       (N_('Запусков в истории'), 'runs'), (N_('Изменён'), 'modified')):
            self.pv_kv[k].setText(str(it[key]))


# =============================================================================== контекстные панели

class LayerInfoPanel(QWidget):
    """«Свойства слоя» (Данные): источник, отображение, происхождение. Только реальные сведения проекта."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.project = None
        self.layer_id: str | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)
        self.name = _label('', 'h2')
        self.name.setWordWrap(True)
        self.sub = _label('', 'muted')
        lay.addWidget(self.name)
        lay.addWidget(self.sub)
        lay.addSpacing(4)
        lay.addWidget(_label(tr('ИСТОЧНИК'), 'cap'))
        self.src = QGridLayout()
        self.src.setVerticalSpacing(4)
        self.src.setHorizontalSpacing(10)
        lay.addLayout(self.src)
        lay.addSpacing(6)
        self.disp_cap = _label(tr('ОТОБРАЖЕНИЕ'), 'cap')
        lay.addWidget(self.disp_cap)
        row = QHBoxLayout()
        self.op_label = _label(tr('Непрозрачность'), 'muted')
        self.opacity = QSlider(Qt.Orientation.Horizontal)
        self.opacity.setRange(0, 100)
        self.op_value = _label('', 'mono')
        self.op_value.setFixedWidth(40)
        row.addWidget(self.op_label)
        row.addWidget(self.opacity, 1)
        row.addWidget(self.op_value)
        lay.addLayout(row)
        self.visible = QCheckBox(tr('Видимость на карте'))
        lay.addWidget(self.visible)
        lay.addSpacing(6)
        lay.addWidget(_label(tr('ПРОИСХОЖДЕНИЕ'), 'cap'))
        self.runs = QListWidget()
        self.runs.setMaximumHeight(150)
        lay.addWidget(self.runs)
        lay.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll)
        self.opacity.valueChanged.connect(self._opacity)
        self.visible.toggled.connect(self._visible)
        self._guard = False

    def set_layer(self, project, layer_id: str | None) -> None:
        self.project, self.layer_id = project, layer_id
        self._guard = True
        while self.src.count():
            w = self.src.takeAt(0).widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        layer = None
        if project is not None and layer_id:
            try:
                layer = project.layer(layer_id)
            except Exception:  # noqa: BLE001 — слой удалён
                layer = None
        rows: list[tuple[str, str]] = []
        if layer is None:
            self.name.setText(project.name if project is not None else '')
            self.sub.setText(tr('Выберите слой в списке слева, чтобы увидеть источник и отображение'))
            if project is not None:
                rows = [(tr('Слоёв'), str(len(project.layers))), (tr('Запусков'), str(len(project.runs))),
                        (tr('Файл проекта'), Path(project.path).name if project.path else tr('не сохранён'))]
            for w in (self.disp_cap, self.op_label, self.opacity, self.op_value, self.visible):
                w.setVisible(False)
        else:
            self.name.setText(layer.name)
            self.sub.setText(tr('Источник и отображение слоя'))
            role = {'reference': tr('эталон (эпоха A)'), 'moving': tr('совмещаемая (эпоха B)'), 'dem': tr('модель высот'),
                    'truth': tr('эталонная разметка')}.get(layer.role, tr('без роли'))
            info = layer.info or {}
            if layer.kind == 'raster':
                typ = tr('Растр · каналов {n}', n=info.get('bands', '?'))
                size = tr('{width} × {height} пикс', width=info.get('width', '?'), height=info.get('height', '?'))
            else:
                typ = (tr('Вектор · {attributes}', attributes=', '.join(info.get('attributes', [])[:3]))
                       if info.get('attributes') else tr('Вектор'))
                size = tr('объектов {n}', n=info.get('features', '?'))
            rows = [(tr('Файл'), Path(layer.path).name), (tr('Тип'), typ), (tr('Размер'), size), (tr('Роль'), role),
                    (tr('Дата материала'), layer.date or tr('не указана')),
                    (tr('Контрольная сумма'), f'sha256 {layer.sha256[:4]}…{layer.sha256[-4:]}' if layer.sha256 else '—')]
            if info.get('crs'):
                rows.append(('CRS', str(info['crs'])))
            for w in (self.disp_cap, self.op_label, self.opacity, self.op_value, self.visible):
                w.setVisible(True)
            self.opacity.setValue(int(round(layer.opacity * 100)))
            self.op_value.setText(f'{int(round(layer.opacity * 100))} %')
            self.visible.setChecked(layer.visible)
        for i, (k, v) in enumerate(rows):
            self.src.addWidget(_label(k, 'muted'), i, 0)
            lab = _label(v, 'mono')
            lab.setToolTip(v)
            lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.src.addWidget(lab, i, 1)
        self.src.setColumnStretch(1, 1)
        self.runs.clear()
        if project is not None:
            for r in reversed(project.runs[-12:]):
                st = getattr(r, 'statistics', {}) or {}
                txt = tr('готово · {id} · {created}', id=r.id, created=getattr(r, 'created', ''))
                if st.get('changed_pixels') is not None:
                    txt += tr(' · различий {n} пикс', n=st['changed_pixels'])
                self.runs.addItem(txt)
            if not project.runs:
                self.runs.addItem(tr('Запусков анализа пока нет'))
        self._guard = False

    def _opacity(self, v: int) -> None:
        self.op_value.setText(f'{v} %')
        if self._guard or self.project is None or not self.layer_id:
            return
        self.project.set_opacity(self.layer_id, v / 100)
        self.changed.emit()

    def _visible(self, on: bool) -> None:
        if self._guard or self.project is None or not self.layer_id:
            return
        self.project.set_visible(self.layer_id, on)
        self.changed.emit()


class Scene3DPanel(QWidget):
    """Параметры 3D: что именно показывается (текстура, рельеф, маска) и пересборка сцены."""

    rebuild = Signal()

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)
        lay.addWidget(_label(tr('СЦЕНА'), 'cap'))
        grid = QGridLayout()
        grid.setVerticalSpacing(5)
        self.values: dict[str, QLabel] = {}
        for i, k in enumerate((N_('Текстура'), N_('Рельеф (DEM)'), N_('Маска различий'))):
            grid.addWidget(_label(tr(k), 'muted'), i, 0)
            v = _label('—', 'mono')
            v.setWordWrap(True)
            grid.addWidget(v, i, 1)
            self.values[k] = v
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        self.note = _label(tr('Без слоя DEM рельеф не выдумывается: показывается плоская карта.'), 'muted')
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        b = QPushButton(tr('Построить сцену'))
        b.setProperty('primary', True)
        b.clicked.connect(self.rebuild)
        lay.addWidget(b)
        hint = _label(tr('Перетаскивание — вращение, колесо — дистанция; пресеты камеры — в окне 3D.'), 'muted')
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch(1)

    def set_state(self, texture: str, dem: str, mask: str) -> None:
        self.values[N_('Текстура')].setText(texture)
        self.values[N_('Рельеф (DEM)')].setText(dem)
        self.values[N_('Маска различий')].setText(mask)


class ResearchSidePanel(QWidget):
    """Исследования: сохранённые в проект результаты экспериментов и научный отчёт HTML."""

    save_requested = Signal()
    report_requested = Signal(list)

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)
        lay.addWidget(_label(tr('РЕЗУЛЬТАТЫ В ПРОЕКТЕ'), 'cap'))
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        lay.addWidget(self.list, 1)
        self.status = _label('', 'muted')
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.save = QPushButton(tr('Сохранить текущий результат в проект'))
        self.save.clicked.connect(self.save_requested)
        self.report = QPushButton(tr('Научный отчёт HTML…'))
        self.report.clicked.connect(lambda: self.report_requested.emit(
            [i.data(Qt.ItemDataRole.UserRole) for i in self.list.selectedItems()]))
        lay.addWidget(self.save)
        lay.addWidget(self.report)
        self.records: list[dict] = []

    def set_records(self, records: list[dict] | None, available: bool, reason: str = '') -> None:
        from PySide6.QtWidgets import QListWidgetItem
        self.list.clear()
        self.records = records or []
        for rec in self.records:
            title = rec.get('title') or rec.get('key') or rec.get('experiment') or rec.get('id', '')
            it = QListWidgetItem(f'{title} · {rec.get("time") or rec.get("created") or ""}'.strip(' ·'))
            it.setData(Qt.ItemDataRole.UserRole, rec.get('id'))
            self.list.addItem(it)
        set_available(self.save, available, reason or tr('Нет результата эксперимента'))
        set_available(self.report, available and bool(self.records),
                      (reason or tr('Нет результата эксперимента')) if not available
                      else tr('В проекте нет сохранённых результатов экспериментов'))
        if not available:
            self.status.setText(reason)
        elif not self.records:
            self.status.setText(tr('Сохранённых результатов нет: запустите эксперимент и сохраните его в проект.'))
        else:
            self.status.setText(tr('Сохранено результатов: {n}. Выделите строки для отчёта.', n=len(self.records)))
