"""Адаптивная вёрстка для масштабов Windows 100–200 % и узких окон (1366×768 при 125 % = 1093×614 логических).

* :class:`ResponsiveRow` — ряд виджетов, который при нехватке ширины переносится на следующие строки (кнопки
  «Сохранить преобразование | Применить сохранённое» встают друг под другом, а не обрезаются).
* :class:`ElidedLabel` — однострочная надпись, которая при нехватке места сокращается многоточием и показывает
  полный текст в подсказке (единственный допустимый способ «обрезать» текст в интерфейсе).
* :class:`PageScroll` — страница боковой панели в области прокрутки: при нехватке высоты появляется вертикальная
  прокрутка вместо наложения виджетов; минимальная ширина равна минимальной ширине содержимого.
* :func:`enable_header_tips` — подсказки с полным текстом заголовков столбцов (Qt сокращает их многоточием).
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFormLayout,
    QFrame,
    QHeaderView,
    QLabel,
    QLayout,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QToolTip,
    QWidget,
)


class ResponsiveRow(QLayout):
    """Ряд с переносом: элементы идут в одну строку, пока помещаются по sizeHint, иначе — на следующую.

    В каждой строке свободная ширина делится так, чтобы элементы были как можно более равными, но не уже своего
    sizeHint (как у QHBoxLayout с кнопками). Высота строки — максимальная высота элемента.
    """

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items = []
        self._hspace = spacing
        self._vspace = spacing
        self.setContentsMargins(0, 0, 0, 0)

    # --- интерфейс QLayout
    def addItem(self, item) -> None:  # noqa: N802 — переопределение Qt
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, apply=True)

    def _visible(self):
        return [it for it in self._items if not it.isEmpty()]

    def sizeHint(self) -> QSize:  # noqa: N802
        items = self._visible()
        m = self.contentsMargins()
        if not items:
            return QSize(0, 0)
        w = sum(it.sizeHint().width() for it in items) + self._hspace * (len(items) - 1)
        h = max(it.sizeHint().height() for it in items)
        return QSize(w + m.left() + m.right(), h + m.top() + m.bottom())

    def minimumSize(self) -> QSize:  # noqa: N802
        items = self._visible()
        m = self.contentsMargins()
        if not items:
            return QSize(0, 0)
        # ни один элемент не сжимается уже своего sizeHint: текст кнопок не обрезается
        w = max(max(it.sizeHint().width(), it.minimumSize().width()) for it in items)
        h = max(it.sizeHint().height() for it in items)
        return QSize(w + m.left() + m.right(), h + m.top() + m.bottom())

    def _rows(self, width: int) -> list[list]:
        rows: list[list] = []
        cur: list = []
        used = 0
        for it in self._visible():
            hint = it.sizeHint().width()
            need = hint if not cur else used + self._hspace + hint
            if cur and need > width:
                rows.append(cur)
                cur, used = [it], hint
            else:
                cur.append(it)
                used = need
        if cur:
            rows.append(cur)
        return rows

    @staticmethod
    def _widths(row: list, width: int, space: int) -> list[int]:
        hints = [it.sizeHint().width() for it in row]
        growable = [bool(it.expandingDirections() & Qt.Orientation.Horizontal)
                    or (it.widget() is not None
                        and it.widget().sizePolicy().horizontalPolicy() != QSizePolicy.Policy.Fixed)
                    for it in row]
        maxes = [it.maximumSize().width() for it in row]
        free = width - sum(hints) - space * (len(row) - 1)
        widths = list(hints)
        if free > 0 and any(growable):
            # «водозаполнение»: выравниваем ширины снизу вверх, не превышая maximumSize
            idx = [i for i, g in enumerate(growable) if g]
            while free > 0 and idx:
                low = min(widths[i] for i in idx)
                lows = [i for i in idx if widths[i] == low]
                higher = [widths[i] for i in idx if widths[i] > low]
                step = min((min(higher) - low) if higher else free, free // len(lows) or 1)
                for i in lows:
                    add = min(step, maxes[i] - widths[i], free)
                    widths[i] += max(0, add)
                    free -= max(0, add)
                idx = [i for i in idx if widths[i] < maxes[i]]
                if step <= 0:
                    break
        return [min(w, width) for w in widths]

    def _do_layout(self, rect: QRect, apply: bool) -> int:
        m = self.contentsMargins()
        r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        y = r.y()
        rows = self._rows(r.width())
        for n, row in enumerate(rows):
            widths = self._widths(row, r.width(), self._hspace)
            h = max(it.heightForWidth(w) if it.hasHeightForWidth() else it.sizeHint().height()
                    for it, w in zip(row, widths, strict=True))
            if apply:
                x = r.x()
                for it, w in zip(row, widths, strict=True):
                    ih = h if it.widget() is None or it.widget().sizePolicy().verticalPolicy() != \
                        QSizePolicy.Policy.Fixed else it.sizeHint().height()
                    it.setGeometry(QRect(QPoint(x, y + (h - ih) // 2), QSize(w, ih)))
                    x += w + self._hspace
            y += h + (self._vspace if n < len(rows) - 1 else 0)
        return y - rect.y() + m.bottom()


def responsive_row(*widgets, spacing: int = 6) -> ResponsiveRow:
    row = ResponsiveRow(spacing=spacing)
    for w in widgets:
        row.addWidget(w)
    return row


class ElidedLabel(QLabel):
    """Однострочная надпись с сокращением «…» по ширине и полным текстом в подсказке.

    min_chars — сколько символов остаётся видно в самом узком состоянии (0 — надпись может сжаться до нуля).
    """

    def __init__(self, text: str = '', parent: QWidget | None = None, mode=Qt.TextElideMode.ElideRight,
                 min_chars: int = 4, tooltip: str = '') -> None:
        super().__init__(parent)
        self._full = ''
        self._mode = mode
        self._min_chars = min_chars
        self._base_tip = tooltip
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.setProperty('elided', False)
        self.setText(text)

    def fullText(self) -> str:  # noqa: N802 — стиль Qt
        return self._full

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = text or ''
        self.updateGeometry()
        self._elide()

    def text(self) -> str:
        """Полный текст (как у обычной QLabel); показанный — shownText()."""
        return self._full

    def shownText(self) -> str:  # noqa: N802
        return QLabel.text(self)

    def setToolTip(self, tip: str) -> None:  # noqa: N802
        self._base_tip = tip or ''
        self._elide()

    def _content_width(self) -> int:
        m = self.contentsMargins()
        return self.width() - m.left() - m.right() - 2 * self.margin()

    def _elide(self) -> None:
        fm = self.fontMetrics()
        avail = self._content_width()
        shown = self._full
        if self._full and fm.horizontalAdvance(self._full) > avail:
            shown = fm.elidedText(self._full, self._mode, max(0, avail))
        elided = shown != self._full
        QLabel.setText(self, shown)
        self.setProperty('elided', elided)
        tip = self._base_tip
        if elided and self._full not in tip:
            tip = self._full + (f'\n{tip}' if tip else '')
        QLabel.setToolTip(self, tip)

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = self.fontMetrics()
        m = self.contentsMargins()
        extra = m.left() + m.right() + 2 * self.margin()
        h = super().sizeHint().height()
        return QSize(fm.horizontalAdvance(self._full) + extra + 1, h)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        fm = self.fontMetrics()
        m = self.contentsMargins()
        extra = m.left() + m.right() + 2 * self.margin()
        if self._min_chars <= 0 or not self._full:
            w = 0
        else:
            w = min(fm.horizontalAdvance(self._full[:self._min_chars] + '…'), fm.horizontalAdvance(self._full)) + extra + 1
        return QSize(w, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._elide()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._elide()


class PageScroll(QScrollArea):
    """Страница боковой панели в вертикальной прокрутке (без горизонтальной).

    Минимальная ширина = минимальная ширина содержимого + полоса прокрутки: панель не сжимается уже, чем нужно
    тексту, а нехватка высоты (125–200 % на 768 строках) даёт прокрутку, а не наложение виджетов.
    """

    def __init__(self, page: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.page = page
        self.setObjectName('pagescroll')
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setWidget(page)
        page.installEventFilter(self)
        self._sync_min()

    def _sync_min(self) -> None:
        sb = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        need = self.page.minimumSizeHint().width()
        if self.page.minimumWidth() > need:
            need = self.page.minimumWidth()
        self.setMinimumWidth(max(0, need) + sb + 2)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.page and event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Show):
            self._sync_min()
        return super().eventFilter(obj, event)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.page.sizeHint()


class _HeaderTips(QObject):
    """Подсказка над заголовком столбца/строки: полный текст (Qt сокращает заголовки многоточием) и, если задана,
    собственная подсказка модели (ToolTipRole)."""

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.ToolTip:
            header = obj.parent()
            if isinstance(header, QHeaderView) and header.model() is not None:
                idx = header.logicalIndexAt(event.pos())
                if idx >= 0:
                    model = header.model()
                    text = str(model.headerData(idx, header.orientation(), Qt.ItemDataRole.DisplayRole) or '')
                    tip = str(model.headerData(idx, header.orientation(), Qt.ItemDataRole.ToolTipRole) or '')
                    if tip and tip != text:
                        full = tip if (not text or text in tip) else text + '\n' + tip
                    else:
                        full = text
                    if full:
                        QToolTip.showText(event.globalPos(), full, header)
                        return True
        return False


class _CellTips(QObject):
    """Подсказка над ячейкой таблицы/дерева: если текст не помещается в ячейку и у ячейки нет своей подсказки,
    показывается полный текст (Qt рисует такие ячейки с многоточием)."""

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.ToolTip:
            view = obj.parent()
            if isinstance(view, QAbstractItemView):
                idx = view.indexAt(event.pos())
                if idx.isValid() and not idx.data(Qt.ItemDataRole.ToolTipRole):
                    text = str(idx.data(Qt.ItemDataRole.DisplayRole) or '')
                    rect = view.visualRect(idx)
                    if text and view.fontMetrics().horizontalAdvance(text.splitlines()[0]) + 8 > rect.width():
                        QToolTip.showText(event.globalPos(), text, view)
                        return True
        return False


_TIPS: dict[str, QObject] = {}


def enable_header_tips(root: QWidget) -> None:
    """Всем заголовкам и ячейкам таблиц/деревьев внутри root — подсказка с полным текстом, если Qt сократил его
    многоточием (свойство fulltips=True у заголовка и представления; проверяется ui_audit)."""
    if not _TIPS:
        _TIPS['header'] = _HeaderTips()
        _TIPS['cell'] = _CellTips()
    views = root.findChildren(QAbstractItemView)
    if isinstance(root, QAbstractItemView):
        views.append(root)
    for v in views:
        if v.property('fulltips'):
            continue
        key = 'header' if isinstance(v, QHeaderView) else 'cell'
        v.viewport().installEventFilter(_TIPS[key])
        v.setProperty('fulltips', True)


def adaptive_form() -> QFormLayout:
    """QFormLayout, у которого поле переносится под подпись, если в строке не хватает места (узкая панель)."""
    form = QFormLayout()
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    return form


def fresh_minimum_width(widget: QWidget) -> int:
    """Минимальная ширина компоновки widget сразу после смены стиля/видимости дочерних виджетов.

    Qt кэширует размеры вложенных контейнеров до обработки отложенного LayoutRequest; здесь кэш сбрасывается
    снизу вверх, чтобы адаптивные панели могли сразу проверить, помещается ли вариант вёрстки.
    """
    lay = widget.layout()
    if lay is None:
        return widget.minimumSizeHint().width()
    for child in widget.findChildren(QWidget):
        cl = child.layout()
        if cl is not None and not child.isWindow():
            cl.invalidate()
    for child in widget.findChildren(QWidget):
        if not child.isWindow():
            child.updateGeometry()
    lay.invalidate()
    return lay.minimumSize().width()


def set_available(widget: QWidget, on: bool, reason: str = '') -> None:
    """Включить/отключить элемент; у отключённого подсказка — причина (нет «немых» неактивных кнопок).

    Собственная подсказка элемента запоминается при первом вызове и возвращается, когда он снова доступен.
    """
    if widget.property('base_tip') is None:
        widget.setProperty('base_tip', widget.toolTip())
    base = widget.property('base_tip') or ''
    widget.setEnabled(on)
    widget.setToolTip(base if on or not reason else (f'{reason}\n{base}' if base else reason))
