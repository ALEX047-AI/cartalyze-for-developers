"""Заголовок карты Concept D (строка над каждой картой): эпоха A/B, год, название, CRS, синхронизация, масштаб.

Над картой нет плавающих панелей: масштаб, синхронизация, легенда и прозрачность/шторка — в этой строке.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QToolButton, QWidget

from ..i18n import language, tr
from .icons import icon
from .layouts import ElidedLabel, fresh_minimum_width


def scale_denominator(pixel_size_m: float | None, zoom: float, dpi: float = 96.0) -> int | None:
    """Знаменатель масштаба 1:N для экрана: N = метров на экранный пиксель / метров на дюйм·dpi."""
    if not pixel_size_m or pixel_size_m <= 0 or zoom <= 0:
        return None
    metres_per_screen_px = pixel_size_m / zoom
    return int(round(metres_per_screen_px / (0.0254 / dpi)))


def format_scale(n: int | None) -> str:
    if n is None:
        return ''
    for step in (1, 5, 10, 50, 100, 500, 1000, 5000):          # «круглые» значения читаются легче
        if n < step * 20:
            n = int(round(n / step) * step) or step
            break
    else:
        n = int(round(n / 10000) * 10000)
    digits = f'{n:,}'
    return '1:' + (digits.replace(',', ' ') if language() == 'ru' else digits)


class MapHeader(QWidget):
    zoom_in = Signal()
    zoom_out = Signal()
    fit = Signal()
    sync_toggled = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName('pbar')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(30)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 4, 0)
        lay.setSpacing(8)
        self.badge = QLabel('A')
        self.badge.setObjectName('epA')
        self.year = QLabel('')
        self.year.setObjectName('mono')
        f = self.year.font()
        f.setBold(True)
        self.year.setFont(f)
        # название и CRS сокращаются по ширине (полный текст — в подсказке), CRS при нехватке места исчезает
        self.title = ElidedLabel('', mode=Qt.TextElideMode.ElideMiddle, min_chars=4)
        self.title.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.title.setMaximumWidth(240)
        self.crs = ElidedLabel('', min_chars=0)
        self.crs.setObjectName('crs')
        for w in (self.badge, self.year, self.title, self.crs):
            lay.addWidget(w)
        self.extra = QHBoxLayout()                       # легенда / прозрачность / шторка — по режиму
        self.extra.setSpacing(8)
        lay.addLayout(self.extra)
        lay.addStretch(1)
        self.sync = QToolButton()
        self.sync.setObjectName('chip')
        self.sync.setText(tr('Синхронно'))
        self.sync.setCheckable(True)
        self.sync.setChecked(True)
        self.sync.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.sync.setToolTip(tr('Синхронный масштаб и центр двух карт'))
        self.sync.toggled.connect(self.sync_toggled)
        lay.addWidget(self.sync)
        self.btn_out = self._zb('zout', tr('Уменьшить · −'), self.zoom_out)
        self.scale = QLabel('')
        self.scale.setObjectName('scale')
        self.scale.setToolTip(tr('Масштаб экрана при 96 dpi; вычисляется только при известной геопривязке'))
        self.btn_in = self._zb('zin', tr('Увеличить · +'), self.zoom_in)
        self.btn_fit = self._zb('fit', tr('Весь экстент · Home'), self.fit)
        for w in (self.btn_out, self.scale, self.btn_in, self.btn_fit):
            lay.addWidget(w)
        self._icon_keys = [(self.btn_out, 'zout'), (self.btn_in, 'zin'), (self.btn_fit, 'fit'), (self.sync, 'link')]

    def _zb(self, key: str, tip: str, signal) -> QToolButton:
        b = QToolButton()
        b.setObjectName('zoombtn')
        b.setToolTip(tip)
        b.setIconSize(QSize(15, 15))
        b.clicked.connect(lambda _=False: signal.emit())
        return b

    def set_theme(self, pal: dict) -> None:
        for b, key in self._icon_keys:
            b.setIcon(icon('fit' if key == 'fit' else key, pal['accent'] if b is self.sync else pal['dim'], 15))
        self.sync.setIconSize(QSize(13, 13))

    def set_epoch(self, letter: str, kind: str) -> None:
        """kind: 'a' | 'b' | 'r' (результат)."""
        self.badge.setText(letter)
        self.badge.setObjectName({'a': 'epA', 'b': 'epB'}.get(kind, 'epR'))
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)

    def set_info(self, year: str, title: str, crs: str = '') -> None:
        self.year.setText(year)
        self.year.setVisible(bool(year))
        self.title.setText(title)
        self.crs.setText(crs)
        self.crs.setVisible(bool(crs))
        self._adapt()

    def set_scale_text(self, text: str) -> None:
        self.scale.setText(text)
        # ширина — по шрифту после применения стилей (моноширинный 11px): иначе подпись сжимается раскладкой
        self.scale.ensurePolished()
        m = self.scale.contentsMargins()
        self.scale.setMinimumWidth(self.scale.fontMetrics().horizontalAdvance(text) + m.left() + m.right() + 10
                                   if text else 0)
        self.scale.setVisible(bool(text))
        self._adapt()

    def _adapt(self) -> None:
        """Узкая карта (две карты рядом при 125–200 %): «Синхронно» — только значком, затем скрываются кнопки
        «−/+» (масштаб остаётся колесом мыши и клавишами −/+, «Весь экстент» — всегда на месте), затем — подпись
        масштаба (не обрезается, а переносится в строку состояния и подсказку)."""
        if getattr(self, '_adapting', False) or self.width() <= 0:
            return
        self._adapting = True
        try:
            for level in range(4):
                self.sync.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if level == 0
                                             else Qt.ToolButtonStyle.ToolButtonIconOnly)
                for b in (self.btn_out, self.btn_in):
                    b.setVisible(level < 2)
                # уровень 3: масштаб убирается из заголовка (он есть в строке состояния и в подсказке «Весь экстент»)
                self.scale.setVisible(bool(self.scale.text()) and level < 3)
                self.btn_fit.setToolTip(tr('Весь экстент · Home') + ('\n' + tr('Масштаб {scale}', scale=self.scale.text())
                                                                    if level == 3 and self.scale.text() else ''))
                self.layout().setSpacing((8, 6, 4, 4)[level])
                if fresh_minimum_width(self) <= self.width():
                    break
        finally:
            self._adapting = False

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._adapt()

    def add_extra(self, widget: QWidget) -> None:
        self.extra.addWidget(widget)
        self._adapt()
