"""Просмотр карты: панорамирование, масштаб, координаты, точки, слои, наложения сравнения, шторка, легенда.

Точка сцены = пиксельные координаты базового изображения (эталона). Все дополнительные слои (растры с
известным преобразованием, векторы, маски, геометрия измерений, невязки контрольных точек) рисуются в этих
же координатах. Шторка и мерцание переключают только видимость/обрезку верхнего изображения — без пересчёта
пикселей на каждое движение ползунка.
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTransform,
)
from PySide6.QtWidgets import QGraphicsEllipseItem, QGraphicsItem, QGraphicsRectItem, QGraphicsScene, QGraphicsView

from ..i18n import tr


def array_to_pixmap(array: np.ndarray) -> QPixmap:
    a = np.ascontiguousarray(array)
    if a.dtype != np.uint8:
        raise ValueError(tr('Для показа ожидается uint8'))
    if a.ndim == 2:
        img = QImage(a.data, a.shape[1], a.shape[0], a.strides[0], QImage.Format.Format_Grayscale8)
    elif a.shape[2] == 4:
        img = QImage(a.data, a.shape[1], a.shape[0], a.strides[0], QImage.Format.Format_RGBA8888)
    else:
        img = QImage(a.data, a.shape[1], a.shape[0], a.strides[0], QImage.Format.Format_RGB888)
    return QPixmap.fromImage(img.copy())


def mask_to_pixmap(mask: np.ndarray, color=(230, 40, 40), alpha=140) -> QPixmap:
    h, w = mask.shape
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[mask.astype(bool)] = (*color, alpha)
    img = QImage(rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(img.copy())


# Шкала «тепловой карты» изменений: прозрачный → жёлтый → оранжевый → красный (значения 0..1)
HEAT_STOPS = ((0.0, (255, 230, 90, 0)), (0.15, (255, 214, 70, 90)), (0.5, (255, 140, 40, 170)),
              (1.0, (220, 30, 40, 220)))


def heat_rgba(heat: np.ndarray) -> np.ndarray:
    """Плотность изменений 0..1 → RGBA uint8 по шкале HEAT_STOPS (нулевые значения прозрачны)."""
    h = np.clip(np.nan_to_num(heat.astype(np.float32)), 0.0, 1.0)
    xs = [s[0] for s in HEAT_STOPS]
    out = np.zeros((*h.shape, 4), np.uint8)
    for c in range(4):
        out[..., c] = np.interp(h, xs, [s[1][c] for s in HEAT_STOPS]).astype(np.uint8)
    return out


def contours_path(mask: np.ndarray, min_pixels: int = 4) -> QPainterPath:
    """Контуры связных областей маски (OpenCV) как путь в пиксельных координатах."""
    import cv2
    path = QPainterPath()
    m = np.ascontiguousarray(mask.astype(np.uint8))
    contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for c in contours:
        if len(c) < 2 or cv2.contourArea(c) < min_pixels:
            continue
        pts = c.reshape(-1, 2)
        path.moveTo(float(pts[0][0]) + 0.5, float(pts[0][1]) + 0.5)
        for x, y in pts[1:]:
            path.lineTo(float(x) + 0.5, float(y) + 0.5)
        path.closeSubpath()
    return path


def geometry_to_path(geom, to_px) -> tuple[QPainterPath, list[tuple[float, float]]]:
    """Геометрия shapely → (путь линий/полигонов, список точек) в пиксельных координатах; ``to_px(Nx2) -> Nx2``."""
    path = QPainterPath()
    points: list[tuple[float, float]] = []

    def ring(coords, close: bool) -> None:
        arr = np.asarray(coords, dtype=float)
        if arr.ndim != 2 or len(arr) == 0:
            return
        px = np.asarray(to_px(arr[:, :2]), dtype=float)
        if not np.all(np.isfinite(px)):
            return
        path.moveTo(px[0][0], px[0][1])
        for x, y in px[1:]:
            path.lineTo(x, y)
        if close:
            path.closeSubpath()

    def walk(g) -> None:
        if g.is_empty:
            return
        t = g.geom_type
        if t == 'Polygon':
            ring(g.exterior.coords, True)
            for hole in g.interiors:
                ring(hole.coords, True)
        elif t in ('LineString', 'LinearRing'):
            ring(g.coords, False)
        elif t == 'Point':
            px = np.asarray(to_px(np.array([[g.x, g.y]])), dtype=float)
            if np.all(np.isfinite(px)):
                points.append((float(px[0][0]), float(px[0][1])))
        else:                                       # Multi* и GeometryCollection
            for part in getattr(g, 'geoms', []):
                walk(part)

    walk(geom)
    return path, points


def _cosmetic(color, width: float = 1.5, style=Qt.PenStyle.SolidLine) -> QPen:
    pen = QPen(QColor(color), width)
    pen.setCosmetic(True)
    pen.setStyle(style)
    return pen


class MapView(QGraphicsView):
    """Одиночная карта; точка сцены = пиксельные координаты изображения."""

    cursor_moved = Signal(float, float)
    clicked = Signal(float, float)
    double_clicked = Signal(float, float)
    view_changed = Signal()
    swipe_moved = Signal(float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        self.setMouseTracking(True)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self._pick_mode = False
        self._empty_text = tr('Нет данных')
        self._press = None
        self._dbl = False
        self._user_zoomed = False
        self._legend: dict | None = None
        self._swipe_drag = False
        self.accent = '#2cc9ad'
        self._reset_items()

    def _reset_items(self) -> None:
        self._base = self._overlay = None
        self._markers: list = []
        self._notes: list = []
        self._shapes: list = []
        self._extra: list = []           # дополнительные растровые слои
        self._vectors: list = []
        self._measure: list = []
        self._residuals: list = []
        self._selection = None
        self._contours = None
        self._top = None                 # верхнее изображение сравнения (наложение/шторка/мерцание)
        self._top_clip = None
        self._top_mode = ''
        self._top_t = 0.5

    # ---- режим кликов --------------------------------------------------
    @property
    def pick_mode(self) -> bool:
        return self._pick_mode

    @pick_mode.setter
    def pick_mode(self, on: bool) -> None:
        self._pick_mode = bool(on)
        self.viewport().setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.OpenHandCursor)

    def set_empty_text(self, text: str) -> None:
        self._empty_text = text
        self.viewport().update()

    def has_image(self) -> bool:
        return self._base is not None

    def image_size(self) -> tuple[int, int]:
        if self._base is None:
            return 0, 0
        r = self._base.pixmap().rect()
        return r.width(), r.height()

    # ---- базовое изображение и наложения ----------------------------------
    def set_image(self, array: np.ndarray | None, fit: bool = True) -> None:
        self.scene().clear()
        self._reset_items()
        if array is None:
            self.viewport().update()
            return
        self._base = self.scene().addPixmap(array_to_pixmap(array))
        self._base.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.setSceneRect(QRectF(self._base.pixmap().rect()))
        if fit:
            self._user_zoomed = False
            self.fit()
        self.viewport().update()

    def _drop_overlay(self) -> None:
        if self._overlay is not None:
            self.scene().removeItem(self._overlay)
            self._overlay = None

    def set_overlay(self, mask: np.ndarray | None, opacity: float = 1.0, color=(230, 40, 40)) -> None:
        self._drop_overlay()
        if mask is not None and self._base is not None:
            self._overlay = self.scene().addPixmap(mask_to_pixmap(mask, color))
            self._overlay.setOpacity(opacity)
            self._overlay.setZValue(5)

    def set_overlay_rgba(self, rgba: np.ndarray | None, opacity: float = 1.0) -> None:
        """Цветное наложение RGBA (тепловая карта, классы) поверх базового изображения."""
        self._drop_overlay()
        if rgba is not None and self._base is not None:
            self._overlay = self.scene().addPixmap(array_to_pixmap(rgba))
            self._overlay.setOpacity(opacity)
            self._overlay.setZValue(5)

    def has_overlay(self) -> bool:
        return self._overlay is not None

    def set_opacity(self, opacity: float) -> None:
        if self._base is not None:
            self._base.setOpacity(opacity)

    def set_extra_rasters(self, items: list[tuple[np.ndarray, QTransform | None, float, float]]) -> None:
        """Дополнительные растровые слои: (изображение, преобразование в пиксели базы, непрозрачность, z)."""
        for it in self._extra:
            self.scene().removeItem(it)
        self._extra = []
        if self._base is None:
            return
        for array, xf, opacity, z in items:
            it = self.scene().addPixmap(array_to_pixmap(array))
            it.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
            if xf is not None:
                it.setTransform(xf)
            it.setOpacity(opacity)
            it.setZValue(z)
            self._extra.append(it)

    def extra_count(self) -> int:
        return len(self._extra)

    # ---- сравнение: верхнее изображение ------------------------------------
    def set_top(self, array: np.ndarray | None, mode: str = 'blend', t: float = 0.5) -> None:
        """Верхнее изображение того же размера: 'blend' (прозрачность t), 'swipe' (B правее x=t·w), 'blink'."""
        for it in (self._top_clip, self._top):
            if it is not None and it.scene() is self.scene() and it.parentItem() is None:
                self.scene().removeItem(it)
        self._top = self._top_clip = None
        self._top_mode = mode if array is not None else ''
        if array is None or self._base is None:
            self.viewport().update()
            return
        pm = array_to_pixmap(array)
        if mode == 'swipe':
            clip = QGraphicsRectItem()
            clip.setPen(QPen(Qt.PenStyle.NoPen))
            clip.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            clip.setFlag(QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape, True)
            clip.setZValue(3)
            self.scene().addItem(clip)
            top = self.scene().addPixmap(pm)
            top.setParentItem(clip)
            self._top_clip = clip
        else:
            top = self.scene().addPixmap(pm)
            top.setZValue(3)
        top.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._top = top
        self.set_top_param(t)

    def top_mode(self) -> str:
        return self._top_mode

    def top_param(self) -> float:
        return self._top_t

    def set_top_param(self, t: float) -> None:
        self._top_t = float(min(1.0, max(0.0, t)))
        if self._top is None:
            return
        if self._top_mode == 'swipe' and self._top_clip is not None:
            w, h = self.image_size()
            x = self._top_t * w
            self._top_clip.setRect(QRectF(x, 0, max(0.0, w - x), h))
        elif self._top_mode == 'blend':
            self._top.setOpacity(self._top_t)
        self.viewport().update()

    def set_top_visible(self, visible: bool) -> None:
        if self._top is not None:
            self._top.setVisible(visible)

    def top_visible(self) -> bool:
        return self._top is not None and self._top.isVisible()

    def swipe_x_view(self) -> float | None:
        if self._top_mode != 'swipe' or self._base is None:
            return None
        w, _ = self.image_size()
        return float(self.mapFromScene(QPointF(self._top_t * w, 0)).x())

    # ---- точки, области, векторы, измерения ----------------------------------
    def set_markers(self, points: list[tuple[float, float]], labels: list[str] | None = None,
                    color: str = '#ffcc00', notes: bool = False, bad: list[bool] | None = None) -> None:
        store = self._notes if notes else self._markers
        for item in store:
            self.scene().removeItem(item)
        store.clear()
        for i, (x, y) in enumerate(points):
            dot = QGraphicsEllipseItem(-4.5, -4.5, 9, 9)
            dot.setPos(x + 0.5, y + 0.5)
            c = '#ff6b7a' if bad and i < len(bad) and bad[i] else color
            dot.setBrush(QBrush(QColor(c)))
            dot.setPen(QPen(QColor('#0d0f12'), 1.2))
            dot.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            dot.setZValue(10)
            dot.setToolTip(labels[i] if labels else str(i + 1))
            self.scene().addItem(dot)
            store.append(dot)

    def set_shapes(self, rects: list[tuple[float, float, float, float]], color: str = '#ff9f1c') -> None:
        """Прямоугольные области интереса в пиксельных координатах (x, y, w, h)."""
        for item in self._shapes:
            self.scene().removeItem(item)
        self._shapes = []
        for x, y, w, h in rects:
            r = self.scene().addRect(QRectF(x, y, w, h), _cosmetic(color, 2), QBrush(Qt.BrushStyle.NoBrush))
            r.setZValue(8)
            self._shapes.append(r)

    def set_vectors(self, items: list[dict]) -> None:
        """Векторные слои: {'path': QPainterPath, 'points': [(x, y)], 'color', 'opacity', 'selected', 'name'}."""
        for it in self._vectors:
            self.scene().removeItem(it)
        self._vectors = []
        if self._base is None:
            return
        for i, v in enumerate(items):
            color = QColor(v.get('color', '#4cb2ff'))
            width = 2.6 if v.get('selected') else 1.4
            z = 6 + i * 0.01 + (0.5 if v.get('selected') else 0)
            if not v['path'].isEmpty():
                fill = QColor(color)
                fill.setAlpha(46 if v.get('fill', True) else 0)
                it = self.scene().addPath(v['path'], _cosmetic(color, width), QBrush(fill))
                it.setOpacity(v.get('opacity', 1.0))
                it.setZValue(z)
                it.setToolTip(v.get('name', ''))
                self._vectors.append(it)
            for x, y in v.get('points', []):
                dot = QGraphicsEllipseItem(-3.5, -3.5, 7, 7)
                dot.setPos(x, y)
                dot.setBrush(QBrush(color))
                dot.setPen(QPen(QColor('#0d0f12'), 1))
                dot.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
                dot.setOpacity(v.get('opacity', 1.0))
                dot.setZValue(z)
                self.scene().addItem(dot)
                self._vectors.append(dot)

    def vector_count(self) -> int:
        return len(self._vectors)

    def set_measure(self, points: list[tuple[float, float]], closed: bool = False, color: str | None = None,
                    done: list[tuple[list, bool]] | None = None) -> None:
        """Геометрия измерения: текущая ломаная/полигон и завершённые измерения (точки, замкнуто)."""
        for it in self._measure:
            self.scene().removeItem(it)
        self._measure = []
        color = color or self.accent
        for pts, cl, current in [*((p, c, False) for p, c in (done or [])), (points, closed, True)]:
            if not pts:
                continue
            path = QPainterPath(QPointF(pts[0][0] + 0.5, pts[0][1] + 0.5))
            for x, y in pts[1:]:
                path.lineTo(x + 0.5, y + 0.5)
            if cl and len(pts) > 2:
                path.closeSubpath()
            fill = QColor(color)
            fill.setAlpha(40 if cl else 0)
            style = Qt.PenStyle.SolidLine if current else Qt.PenStyle.DashLine
            it = self.scene().addPath(path, _cosmetic(color, 2, style), QBrush(fill))
            it.setZValue(12)
            self._measure.append(it)
            for x, y in pts:
                dot = QGraphicsEllipseItem(-3, -3, 6, 6)
                dot.setPos(x + 0.5, y + 0.5)
                dot.setBrush(QBrush(QColor('#ffffff')))
                dot.setPen(QPen(QColor(color), 1.5))
                dot.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
                dot.setZValue(12.5)
                self.scene().addItem(dot)
                self._measure.append(dot)

    def measure_items(self) -> int:
        return len(self._measure)

    def set_residuals(self, vectors: list[tuple[float, float, float, float, bool]], color: str = '#ffb547',
                      bad_color: str = '#ff6b7a') -> None:
        """Векторы невязок контрольных точек (x0, y0, x1, y1, отклонена) — уже масштабированные."""
        for it in self._residuals:
            self.scene().removeItem(it)
        self._residuals = []
        for x0, y0, x1, y1, bad in vectors:
            path = QPainterPath(QPointF(x0, y0))
            path.lineTo(x1, y1)
            it = self.scene().addPath(path, _cosmetic(bad_color if bad else color, 2))
            it.setZValue(11)
            self._residuals.append(it)

    def residual_count(self) -> int:
        return len(self._residuals)

    def set_selection(self, path: QPainterPath | None, color: str | None = None) -> None:
        if self._selection is not None:
            self.scene().removeItem(self._selection)
            self._selection = None
        if path is not None and not path.isEmpty() and self._base is not None:
            c = QColor(color or self.accent)
            fill = QColor(c)
            fill.setAlpha(60)
            self._selection = self.scene().addPath(path, _cosmetic(c, 3), QBrush(fill))
            self._selection.setZValue(13)

    def has_selection(self) -> bool:
        return self._selection is not None

    def set_contours(self, path: QPainterPath | None, color: str = '#ff8c42') -> None:
        if self._contours is not None:
            self.scene().removeItem(self._contours)
            self._contours = None
        if path is not None and not path.isEmpty() and self._base is not None:
            self._contours = self.scene().addPath(path, _cosmetic(color, 1.6))
            self._contours.setZValue(7)

    def has_contours(self) -> bool:
        return self._contours is not None

    def set_legend(self, items: list[tuple[str, str]] | None, title: str = '', gradient: bool = False) -> None:
        """Легенда в углу карты: [(цвет, подпись)]; gradient=True — цветовая шкала по цветам items."""
        self._legend = {'items': items, 'title': title, 'gradient': gradient} if items else None
        self.viewport().update()

    def legend(self) -> dict | None:
        return self._legend

    # ---- масштаб -------------------------------------------------------
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._base is not None and not self._user_zoomed:
            self.fit()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._base is not None and not self._user_zoomed:
            self.fit()

    def fit(self) -> None:
        if self._base is not None:
            self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
            self.view_changed.emit()

    def zoom(self, factor: float) -> None:
        if self._base is None:
            return
        current = self.transform().m11()
        if not 0.02 < current * factor < 64:
            return
        self._user_zoomed = True
        self.scale(factor, factor)
        self.view_changed.emit()

    def center_state(self) -> tuple[QPointF, float]:
        return self.mapToScene(self.viewport().rect().center()), self.transform().m11()

    def apply_state(self, center: QPointF, scale: float) -> None:
        if self._base is None:
            return
        self.blockSignals(True)
        self.resetTransform()
        self.scale(scale, scale)
        self.centerOn(center)
        self.blockSignals(False)
        self.viewport().update()

    def wheelEvent(self, event) -> None:
        if self._base is None:
            return
        self.zoom(1.25 if event.angleDelta().y() > 0 else 0.8)

    # ---- мышь ----------------------------------------------------------
    def _near_swipe(self, x: float) -> bool:
        sx = self.swipe_x_view()
        return sx is not None and abs(x - sx) <= 12

    def drag_swipe_to(self, view_x: float) -> float:
        """Переместить шторку в точку окна просмотра (x в пикселях виджета); возвращает долю 0..1."""
        w, _ = self.image_size()
        p = self.mapToScene(int(view_x), 0)
        t = float(min(1.0, max(0.0, p.x() / max(1, w))))
        self.set_top_param(t)
        self.swipe_moved.emit(t)
        return t

    def mouseMoveEvent(self, event) -> None:
        if self._swipe_drag:
            self.drag_swipe_to(event.position().x())
            return
        super().mouseMoveEvent(event)
        if self._base is not None:
            if self._top_mode == 'swipe' and not event.buttons():
                self.viewport().setCursor(Qt.CursorShape.SplitHCursor if self._near_swipe(event.position().x())
                                          else (Qt.CursorShape.CrossCursor if self._pick_mode
                                                else Qt.CursorShape.OpenHandCursor))
            p = self.mapToScene(event.position().toPoint())
            self.cursor_moved.emit(p.x() - 0.5, p.y() - 0.5)
            if event.buttons():
                self._user_zoomed = True
                self.view_changed.emit()

    def mousePressEvent(self, event) -> None:
        if (event.button() == Qt.MouseButton.LeftButton and self._base is not None
                and self._near_swipe(event.position().x())):
            self._swipe_drag = True
            return
        self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if self._base is not None and event.button() == Qt.MouseButton.LeftButton and self._pick_mode:
            self._dbl = True
            p = self.mapToScene(event.position().toPoint())
            if self.sceneRect().contains(p):
                self.double_clicked.emit(p.x() - 0.5, p.y() - 0.5)
            return
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._swipe_drag:
            self._swipe_drag = False
            return
        super().mouseReleaseEvent(event)
        if self._dbl:                         # отпускание после двойного щелчка — не новая вершина
            self._dbl = False
            return
        if (self._pick_mode and self._base is not None and event.button() == Qt.MouseButton.LeftButton
                and self._press is not None
                and (event.position().toPoint() - self._press).manhattanLength() < 4):
            p = self.mapToScene(event.position().toPoint())
            if self.sceneRect().contains(p):
                self.clicked.emit(p.x() - 0.5, p.y() - 0.5)
        if self._pick_mode:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)

    # ---- отрисовка поверх карты ------------------------------------------
    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._base is None:
            painter.setPen(QColor('#8c96a0'))
            painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, self._empty_text)
            return
        sx = self.swipe_x_view()
        if sx is not None:
            h = self.viewport().height()
            painter.setPen(QPen(QColor(0, 0, 0, 90), 4))
            painter.drawLine(QPointF(sx, 0), QPointF(sx, h))
            painter.setPen(QPen(QColor(self.accent), 2))
            painter.drawLine(QPointF(sx, 0), QPointF(sx, h))
            painter.setBrush(QColor(self.accent))
            painter.setPen(Qt.PenStyle.NoPen)
            cy = h / 2
            painter.drawEllipse(QPointF(sx, cy), 14, 14)
            painter.setPen(QPen(QColor('#03241e'), 1.8))
            for d in (-1, 1):
                painter.drawLine(QPointF(sx + d * 3, cy - 4), QPointF(sx + d * 7, cy))
                painter.drawLine(QPointF(sx + d * 7, cy), QPointF(sx + d * 3, cy + 4))
        if self._legend:
            self._paint_legend(painter)

    def _paint_legend(self, p: QPainter) -> None:
        lg = self._legend
        items = lg['items']
        fm = p.fontMetrics()
        pad, row = 8, max(16, fm.height() + 3)
        title = lg.get('title') or ''
        bf = QFont(p.font())
        bf.setBold(True)
        tw = QFontMetrics(bf).horizontalAdvance(title) + 4
        if lg.get('gradient'):
            width = max(170, tw + 2 * pad)
            height = pad * 2 + (row if title else 0) + 12 + row
        else:
            width = max([fm.horizontalAdvance(t) + 18 for _, t in items] + [tw]) + 2 * pad + 4
            height = pad * 2 + row * len(items) + (row if title else 0)
        width = min(width, max(120, self.viewport().width() - 20))
        x0, y0 = 10, self.viewport().height() - height - 10
        p.setPen(QPen(QColor(0, 0, 0, 60), 1))
        p.setBrush(QColor(15, 17, 20, 225))
        p.drawRoundedRect(QRectF(x0, y0, width, height), 4, 4)
        p.setPen(QColor('#e9ecef'))
        y = y0 + pad
        if title:
            f = p.font()
            f.setBold(True)
            p.setFont(f)
            p.drawText(QRectF(x0 + pad, y, width - 2 * pad, row), Qt.AlignmentFlag.AlignVCenter, title)
            f.setBold(False)
            p.setFont(f)
            y += row
        if lg.get('gradient'):
            g = QLinearGradient(x0 + pad, 0, x0 + width - pad, 0)
            for i, (c, _t) in enumerate(items):
                g.setColorAt(i / max(1, len(items) - 1), QColor(c))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(g))
            p.drawRect(QRectF(x0 + pad, y, width - 2 * pad, 10))
            p.setPen(QColor('#e9ecef'))
            p.drawText(QRectF(x0 + pad, y + 12, width - 2 * pad, row), Qt.AlignmentFlag.AlignLeft, items[0][1])
            p.drawText(QRectF(x0 + pad, y + 12, width - 2 * pad, row), Qt.AlignmentFlag.AlignRight, items[-1][1])
            return
        for color, text in items:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(x0 + pad, y + (row - 10) / 2, 10, 10), 2, 2)
            p.setPen(QColor('#e9ecef'))
            p.drawText(QRectF(x0 + pad + 18, y, width - 2 * pad - 18, row), Qt.AlignmentFlag.AlignVCenter, text)
            y += row
