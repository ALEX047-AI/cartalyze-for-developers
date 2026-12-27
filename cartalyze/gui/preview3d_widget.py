"""Виджет 3D Preview: вращение мышью, колесо — приближение, двойной щелчок — сброс вида."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget

from ..i18n import tr
from ..preview3d import CAMERA_PRESETS, Camera, PreviewError, dem_summary, prepare_heights, preset_camera, render
from .layouts import ResponsiveRow


class Preview3DWidget(QWidget):
    status = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.camera = Camera()
        self.texture: np.ndarray | None = None
        self.mask: np.ndarray | None = None
        self.heights: np.ndarray | None = None
        self._image: QImage | None = None
        self._buffer: np.ndarray | None = None
        self._last = None
        self._message = tr('Нет данных: назначьте слою роль «Эталон»')
        self.setMinimumSize(320, 240)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.show_mask = QCheckBox(tr('Маска различий'))
        self.show_mask.setChecked(True)
        self.show_mask.toggled.connect(self.redraw)
        self.tilt = QSlider(Qt.Orientation.Horizontal)
        self.tilt.setRange(5, 90)
        self.tilt.setValue(int(self.camera.pitch))
        self.tilt.valueChanged.connect(self._tilt_changed)
        self.vscale = QSlider(Qt.Orientation.Horizontal)
        self.vscale.setRange(0, 100)
        self.vscale.setValue(10)
        self.vscale.valueChanged.connect(self._vscale_changed)
        self.reset_btn = QPushButton(tr('Сбросить вид'))
        self.reset_btn.clicked.connect(self.reset_view)
        self.preset_buttons: dict[str, QPushButton] = {}
        presets = ResponsiveRow()                  # при нехватке ширины — перенос, а не обрезка подписей
        for key, (title, _cam) in CAMERA_PRESETS.items():
            b = QPushButton(tr(title))
            b.clicked.connect(lambda _c=False, k=key: self.apply_preset(k))
            self.preset_buttons[key] = b
            presets.addWidget(b)
        self.snapshot_btn = QPushButton(tr('Снимок…'))
        self.snapshot_btn.setToolTip(tr('Сохранить текущий вид в PNG'))
        self.snapshot_btn.clicked.connect(self._snapshot_clicked)
        presets.addWidget(self.snapshot_btn)
        for b in [*self.preset_buttons.values(), self.snapshot_btn]:
            b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.dem_info = QLabel(tr('Плоский режим: нет данных высот'))
        self.dem_info.setObjectName('muted')
        self.dem_info.setWordWrap(True)
        self.dem: dict = {'flat': True, 'text': tr('Плоский режим: нет данных высот')}
        self.note = QLabel('')
        self.note.setObjectName('muted')
        self.note.setWordWrap(True)
        bar = ResponsiveRow()
        bar.addWidget(self.show_mask)
        for cap, slider in ((tr('Наклон'), self.tilt), (tr('Вертикальный масштаб'), self.vscale)):
            pair = QWidget()                           # подпись и ползунок переносятся вместе
            pl = QHBoxLayout(pair)
            pl.setContentsMargins(0, 0, 0, 0)
            pl.addWidget(QLabel(cap))
            slider.setMinimumWidth(90)
            pl.addWidget(slider, 1)
            bar.addWidget(pair)
        bar.addWidget(self.reset_btn)
        self.show_mask.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.reset_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.canvas = QWidget()
        lay = QVBoxLayout(self)
        lay.addLayout(bar)
        lay.addLayout(presets)
        lay.addWidget(self.dem_info)
        lay.addWidget(self.note)
        lay.addStretch(0)
        self.setLayout(lay)
        self._top = 130

    def set_data(self, texture: np.ndarray | None, mask: np.ndarray | None = None,
                 dem: np.ndarray | None = None, dem_source: str | None = None, dem_units: str | None = None) -> None:
        """dem_source/dem_units — имя файла DEM и единицы высот (если известны) для строки сведений."""
        self.texture, self.mask = texture, mask
        self.heights = None
        notes = []
        if texture is None:
            self._message = tr('Нет данных: назначьте слою роль «Эталон»')
        elif dem is not None:
            try:
                self.heights = prepare_heights(dem, texture.shape[:2])
                notes.append(tr('DEM приведён к размеру карты; точность 3D не проверялась, масштаб высот условный.'))
            except PreviewError as exc:
                notes.append(tr('DEM не использован: {exc}', exc=exc))
        else:
            notes.append(tr('DEM не назначен: показана плоская карта (рельеф не выдумывается).'))
        self.dem = dem_summary(dem if self.heights is not None else None, dem_source, dem_units)
        if dem is not None and self.heights is None:
            self.dem['text'] = tr('Плоский режим: данные высот не пригодны (см. пояснение ниже)')
        self.dem_info.setText(self.dem['text'])
        self.vscale.setEnabled(self.heights is not None)
        self.note.setText(' '.join(notes))
        self.redraw()

    def apply_preset(self, name: str) -> None:
        """Камера «Перспектива» / «Сверху» / «Низкий угол» (масштаб высот сохраняется)."""
        self.camera = preset_camera(name, self.camera).clamped()
        self.tilt.blockSignals(True)
        self.tilt.setValue(int(self.camera.pitch))
        self.tilt.blockSignals(False)
        self.redraw()

    def snapshot(self, size: tuple[int, int] | None = None) -> np.ndarray:
        """Кадр текущего вида (RGB uint8) — того же содержания, что на экране."""
        if self.texture is None:
            raise PreviewError(tr('Нет данных для снимка: назначьте слою роль «Эталон»'))
        size = size or (max(self.width(), 320), max(self.height() - self._top, 240))
        mask = self.mask if self.show_mask.isChecked() else None
        return render(self.texture, size, self.camera, mask, self.heights)

    def save_snapshot(self, path, size: tuple[int, int] | None = None):
        """Сохранить снимок в PNG; возвращает путь. Файл проверяется чтением."""
        from pathlib import Path

        from PIL import Image
        p = Path(path)
        if p.suffix.lower() != '.png':
            p = p.with_suffix('.png')
        frame = self.snapshot(size)
        Image.fromarray(frame).save(p, format='PNG')
        with Image.open(p) as im:
            if im.size != (frame.shape[1], frame.shape[0]):
                raise OSError(tr('Снимок записан некорректно'))
        self.status.emit(tr('Снимок 3D сохранён: {p}', p=p))
        return p

    def _snapshot_clicked(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        if self.texture is None:
            QMessageBox.information(self, '3D', tr('Нет данных для снимка: назначьте слою роль «Эталон».'))
            return
        path, _ = QFileDialog.getSaveFileName(self, tr('Снимок 3D'), 'cartalyze_3d.png', 'PNG (*.png)')
        if not path:
            return
        try:
            out = self.save_snapshot(path)
        except (OSError, PreviewError) as exc:
            QMessageBox.warning(self, '3D', tr('Снимок не сохранён: {exc}', exc=exc))
            return
        self.note.setText(tr('Снимок сохранён: {out}', out=out))

    def _vscale_changed(self, value: int) -> None:
        self.camera = replace(self.camera, vertical_scale=value / 10)
        self.redraw()

    def _tilt_changed(self, value: int) -> None:
        if abs(self.camera.pitch - value) >= 1:
            self.camera = replace(self.camera, pitch=float(value))
            self.redraw()

    def reset_view(self) -> None:
        self.camera = Camera(vertical_scale=self.vscale.value() / 10)
        self.tilt.blockSignals(True)
        self.tilt.setValue(int(self.camera.pitch))
        self.tilt.blockSignals(False)
        self.redraw()

    def redraw(self, *_a) -> None:
        self._image = None
        self.update()

    def _frame(self) -> QImage | None:
        if self.texture is None:
            return None
        size = (max(self.width(), 16), max(self.height() - self._top, 16))
        if self._image is None or self._image.size().toTuple() != size:
            try:
                mask = self.mask if self.show_mask.isChecked() else None
                self._buffer = np.ascontiguousarray(render(self.texture, size, self.camera, mask, self.heights))
            except PreviewError as exc:
                self._message = str(exc)
                return None
            self._image = QImage(self._buffer.data, size[0], size[1], size[0] * 3, QImage.Format.Format_RGB888)
        return self._image

    def _update_top(self) -> None:
        """Кадр рисуется под панелью управления: верх кадра — под последней строкой пояснений."""
        bottom = max(w.geometry().bottom() for w in (self.note, self.dem_info, self.snapshot_btn) if w.isVisible())             if self.isVisible() else 0
        top = max(70, bottom + 6)
        if top != self._top:
            self._top = top
            self._image = None

    def paintEvent(self, _event) -> None:
        self._update_top()
        p = QPainter(self)
        frame = self._frame()
        if frame is None:
            p.setPen(QColor('#929ca9'))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._message)
            return
        p.drawImage(0, self._top, frame)
        p.setPen(QColor('#e3e7ed'))
        legend = [tr('Красный: различия пикселей (не подтверждённые изменения)')] if self.mask is not None and \
            self.show_mask.isChecked() else []
        legend.append(tr('Вращение: левая кнопка; перемещение: правая; масштаб: колесо; сброс: двойной щелчок'))
        for i, text in enumerate(legend):
            p.drawText(10, self._top + 18 + 16 * i, text)

    def mousePressEvent(self, event) -> None:
        self._drag = event.position()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseReleaseEvent(self, _event) -> None:
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseMoveEvent(self, event) -> None:
        if getattr(self, '_drag', None) is None:
            return
        d = event.position() - self._drag
        self._drag = event.position()
        c = self.camera
        if event.buttons() & Qt.MouseButton.LeftButton:            # вращение
            self.camera = replace(c, yaw=c.yaw + d.x() * 0.4, pitch=c.pitch + d.y() * 0.3).clamped()
            self.tilt.blockSignals(True)
            self.tilt.setValue(int(self.camera.pitch))
            self.tilt.blockSignals(False)
        elif event.buttons() & (Qt.MouseButton.RightButton | Qt.MouseButton.MiddleButton):   # перемещение
            scale = 0.6 * min(self.width(), max(self.height() - self._top, 1))
            self.camera = replace(c, pan_x=c.pan_x + d.x() / scale, pan_y=c.pan_y - d.y() / scale).clamped()
        else:
            return
        self.redraw()

    def wheelEvent(self, event) -> None:
        c = self.camera
        factor = 0.9 if event.angleDelta().y() > 0 else 1.1
        self.camera = replace(c, distance=c.distance * factor).clamped()
        self.redraw()

    def mouseDoubleClickEvent(self, _event) -> None:
        self.reset_view()
