"""Просмотр карты: панорамирование, масштаб, координаты, точки, наложение маски."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsEllipseItem, QGraphicsScene, QGraphicsView


def array_to_pixmap(array: np.ndarray) -> QPixmap:
    a = np.ascontiguousarray(array)
    if a.dtype != np.uint8:
        raise ValueError('Для показа ожидается uint8')
    if a.ndim == 2:
        img = QImage(a.data, a.shape[1], a.shape[0], a.strides[0], QImage.Format.Format_Grayscale8)
    else:
        img = QImage(a.data, a.shape[1], a.shape[0], a.strides[0], QImage.Format.Format_RGB888)
    return QPixmap.fromImage(img.copy())


def mask_to_pixmap(mask: np.ndarray, color=(230, 40, 40), alpha=140) -> QPixmap:
    h, w = mask.shape
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[mask] = (*color, alpha)
    img = QImage(rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(img.copy())


class MapView(QGraphicsView):
    """Одиночная карта; точка сцены = пиксельные координаты изображения."""

    cursor_moved = Signal(float, float)
    clicked = Signal(float, float)
    view_changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform)
        self.setMouseTracking(True)
        self.pick_mode = False
        self._base = None
        self._overlay = None
        self._markers: list = []
        self._notes: list = []
        self._empty_text = 'Нет данных'
        self._press = None
        self._user_zoomed = False
        self._shapes: list = []

    def set_empty_text(self, text: str) -> None:
        self._empty_text = text
        self.viewport().update()

    def has_image(self) -> bool:
        return self._base is not None

    def set_image(self, array: np.ndarray | None, fit: bool = True) -> None:
        self.scene().clear()
        self._base = self._overlay = None
        self._markers = []
        self._notes = []
        self._shapes = []
        if array is None:
            self.viewport().update()
            return
        self._base = self.scene().addPixmap(array_to_pixmap(array))
        self._base.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.setSceneRect(QRectF(self._base.pixmap().rect()))
        if fit:
            self._user_zoomed = False
            self.fit()

    def set_overlay(self, mask: np.ndarray | None, opacity: float = 1.0) -> None:
        if self._overlay is not None:
            self.scene().removeItem(self._overlay)
            self._overlay = None
        if mask is not None and self._base is not None:
            self._overlay = self.scene().addPixmap(mask_to_pixmap(mask))
            self._overlay.setOpacity(opacity)
            self._overlay.setZValue(5)

    def set_opacity(self, opacity: float) -> None:
        if self._base is not None:
            self._base.setOpacity(opacity)

    def set_markers(self, points: list[tuple[float, float]], labels: list[str] | None = None,
                    color: str = '#ffcc00', notes: bool = False) -> None:
        store = self._notes if notes else self._markers
        for item in store:
            self.scene().removeItem(item)
        store.clear()
        for i, (x, y) in enumerate(points):
            dot = QGraphicsEllipseItem(-4, -4, 8, 8)
            dot.setPos(x + 0.5, y + 0.5)
            dot.setBrush(QBrush(QColor(color)))
            dot.setPen(QPen(QColor('#000000'), 1))
            dot.setFlag(dot.GraphicsItemFlag.ItemIgnoresTransformations)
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
            r = self.scene().addRect(QRectF(x, y, w, h), QPen(QColor(color), 2), QBrush(Qt.BrushStyle.NoBrush))
            pen = r.pen()
            pen.setCosmetic(True)
            r.setPen(pen)
            r.setZValue(8)
            self._shapes.append(r)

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

    def wheelEvent(self, event) -> None:
        if self._base is None:
            return
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        current = self.transform().m11()
        if not 0.02 < current * factor < 64:
            return
        self._user_zoomed = True
        self.scale(factor, factor)
        self.view_changed.emit()

    def mouseMoveEvent(self, event) -> None:
        super().mouseMoveEvent(event)
        if self._base is not None:
            p = self.mapToScene(event.position().toPoint())
            self.cursor_moved.emit(p.x() - 0.5, p.y() - 0.5)
            if event.buttons():
                self._user_zoomed = True
                self.view_changed.emit()

    def mousePressEvent(self, event) -> None:
        self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        if (self.pick_mode and self._base is not None and event.button() == Qt.MouseButton.LeftButton
                and self._press is not None
                and (event.position().toPoint() - self._press).manhattanLength() < 4):
            p = self.mapToScene(event.position().toPoint())
            r = self.sceneRect()
            if r.contains(p):
                self.clicked.emit(p.x() - 0.5, p.y() - 0.5)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._base is None:
            painter = QPainter(self.viewport())
            painter.setPen(QColor('#929ca9'))
            painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, self._empty_text)
