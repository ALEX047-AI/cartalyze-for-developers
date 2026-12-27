"""Cartalyze 3D Preview: базовая интерактивная визуализация (программный рендер, без OpenGL).

Показывает карту как текстурированную плоскость в перспективе (вращение, приближение,
сброс вида, маска различий). При наличии DEM строится ограниченная сетка высот
(не более 128x128 ячеек) с вертикальным масштабом. Без DEM рельеф не выдумывается:
показывается плоская карта. Визуализация ориентировочная; географическая точность
3D не проверялась. Модуль не зависит от Qt: интерфейс виджета — в gui/preview3d_widget.py.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import cv2
import numpy as np

from .export import overlay_image
from .i18n import N_, tr

MAX_GRID = 128
BACKGROUND = (21, 24, 29)


class PreviewError(ValueError):
    """Некорректные данные для 3D-просмотра."""


@dataclass(frozen=True)
class Camera:
    yaw: float = -25.0       # градусы, вращение вокруг вертикальной оси
    pitch: float = 50.0      # градусы, наклон от вертикали вниз (90 — вид сверху)
    distance: float = 2.2    # в долях высоты карты
    vertical_scale: float = 1.0
    pan_x: float = 0.0       # смещение в плоскости экрана, в долях высоты карты
    pan_y: float = 0.0

    def clamped(self) -> Camera:
        return replace(self, pitch=float(np.clip(self.pitch, 5, 90)), distance=float(np.clip(self.distance, 0.6, 8)),
                       yaw=float(((self.yaw + 180) % 360) - 180),
                       vertical_scale=float(np.clip(self.vertical_scale, 0, 10)),
                       pan_x=float(np.clip(self.pan_x, -2, 2)), pan_y=float(np.clip(self.pan_y, -2, 2)))


DEFAULT_CAMERA = Camera()

# Предустановки камеры (vertical_scale сохраняется от текущего вида)
CAMERA_PRESETS: dict[str, tuple[str, Camera]] = {
    'perspective': (N_('Перспектива'), DEFAULT_CAMERA),
    'top': (N_('Сверху'), Camera(yaw=0.0, pitch=90.0, distance=2.2)),
    'low': (N_('Низкий угол'), Camera(yaw=-35.0, pitch=16.0, distance=1.7)),
}


def preset_camera(name: str, current: Camera | None = None) -> Camera:
    """Камера предустановки name; масштаб высот берётся из current (если задан)."""
    if name not in CAMERA_PRESETS:
        raise PreviewError(tr('Предустановка камеры: {presets}', presets=tuple(CAMERA_PRESETS)))
    cam = CAMERA_PRESETS[name][1]
    return replace(cam, vertical_scale=current.vertical_scale) if current is not None else cam


def dem_summary(dem: np.ndarray | None, source: str | None = None, units: str | None = None) -> dict:
    """Сведения о DEM для показа: источник, размер, мин/макс высоты, единицы; без DEM — плоский режим."""
    if dem is None:
        return {'flat': True, 'text': tr('Плоский режим: нет данных высот')}
    d = np.asarray(dem, dtype=np.float64)
    finite = np.isfinite(d)
    if d.ndim != 2 or not finite.any():
        return {'flat': True, 'text': tr('Плоский режим: DEM не содержит пригодных высот')}
    lo, hi = float(d[finite].min()), float(d[finite].max())
    out = {'flat': False, 'source': source or tr('не указан'), 'width': int(d.shape[1]), 'height': int(d.shape[0]),
           'min': lo, 'max': hi, 'units': units or tr('не указаны в источнике'),
           'nodata_fraction': float(1 - finite.mean())}
    out['text'] = (tr('DEM: {source}; {width}×{height} ячеек; высоты {lo:.6g}…{hi:.6g} ({units})',
                      source=out["source"], width=out["width"], height=out["height"], lo=lo, hi=hi, units=out["units"])
                   + (tr('; без значения {nodata_fraction:.1%}',
                         nodata_fraction=out["nodata_fraction"]) if out['nodata_fraction'] else ''))
    return out


def _rotation(cam: Camera) -> np.ndarray:
    # наклон на -(90 - pitch): камера над плоскостью с южной стороны, высота уходит вверх экрана (при +p камера
    # оказывалась под плоскостью и холмы выглядели ямами — дефект 5 полевых испытаний)
    y, p = np.radians(cam.yaw), -np.radians(90 - cam.pitch)
    rz = np.array([[np.cos(y), -np.sin(y), 0], [np.sin(y), np.cos(y), 0], [0, 0, 1]])
    rx = np.array([[1, 0, 0], [0, np.cos(p), -np.sin(p)], [0, np.sin(p), np.cos(p)]])
    return rx @ rz


def _project(points: np.ndarray, cam: Camera, size: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """Мировые точки (N,3) -> экранные (N,2) и расстояние до камеры (N,). Камера смотрит в начало координат."""
    w, h = size
    p = points @ _rotation(cam).T
    p[:, 0] += cam.pan_x
    p[:, 1] += cam.pan_y
    z_cam = np.maximum(cam.distance - p[:, 2], 0.05)
    focal = 0.6 * min(w, h) * cam.distance
    return np.column_stack([w / 2 + focal * p[:, 0] / z_cam, h / 2 - focal * p[:, 1] / z_cam]), z_cam


def prepare_heights(dem: np.ndarray, shape: tuple[int, int], nodata: float | None = None) -> np.ndarray:
    """Привести DEM к размеру карты и нормировать в [0, 1]; NaN/NoData -> минимум."""
    d = np.asarray(dem, dtype=np.float64)
    if d.ndim != 2 or not d.size:
        raise PreviewError(tr('DEM должен быть одноканальным растром'))
    if nodata is not None and not np.isnan(nodata):
        d = np.where(d == nodata, np.nan, d)            # NoData (−9999 и т.п.) не участвует в нормировке
    finite = np.isfinite(d)
    if not finite.any():
        raise PreviewError(tr('DEM не содержит конечных значений'))
    lo, hi = float(d[finite].min()), float(d[finite].max())
    d = np.where(finite, d, lo)
    if d.shape != shape:
        d = cv2.resize(d, (shape[1], shape[0]), interpolation=cv2.INTER_LINEAR)
    return np.zeros(shape) if hi <= lo else (d - lo) / (hi - lo)


def render(texture: np.ndarray, size: tuple[int, int] = (800, 560), camera: Camera = DEFAULT_CAMERA,
           mask: np.ndarray | None = None, heights: np.ndarray | None = None) -> np.ndarray:
    """Нарисовать сцену. `heights` — нормированные [0,1] той же формы, что и texture (или None)."""
    tex = np.asarray(texture)
    if tex.dtype != np.uint8 or tex.ndim != 3 or tex.shape[2] != 3 or min(tex.shape[:2]) < 2:
        raise PreviewError(tr('Ожидается RGB uint8 текстура не меньше 2x2'))
    w, h = size
    if w < 16 or h < 16:
        raise PreviewError(tr('Слишком малый размер кадра'))
    cam = camera.clamped()
    if mask is not None:
        if mask.shape != tex.shape[:2]:
            raise PreviewError(tr('Маска и карта должны быть одного размера'))
        tex = overlay_image(tex, np.asarray(mask, dtype=bool))
    if heights is not None and heights.shape != tex.shape[:2]:
        raise PreviewError(tr('Высоты и карта должны быть одного размера'))
    H, W = tex.shape[:2]
    aspect = W / H
    canvas = np.full((h, w, 3), BACKGROUND, np.uint8)
    corners = np.array([[-aspect / 2, 0.5, 0], [aspect / 2, 0.5, 0], [aspect / 2, -0.5, 0], [-aspect / 2, -0.5, 0]])
    _draw_grid(canvas, cam, size, aspect)
    if heights is None:
        scr, _ = _project(corners, cam, size)
        src = np.float32([[0, 0], [W, 0], [W, H], [0, H]])
        m = cv2.getPerspectiveTransform(src, scr.astype(np.float32))
        warped = cv2.warpPerspective(tex, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        covered = cv2.warpPerspective(np.full((H, W), 255, np.uint8), m, (w, h), flags=cv2.INTER_NEAREST)
        canvas[covered > 0] = warped[covered > 0]
        return canvas
    n = min(MAX_GRID, W, H)
    gx = np.linspace(0, W - 1, n + 1)
    gy = np.linspace(0, H - 1, n + 1)
    hv = cv2.resize(heights.astype(np.float32), (n + 1, n + 1), interpolation=cv2.INTER_AREA)
    xs = (gx / (W - 1) - 0.5) * aspect
    ys = (0.5 - gy / (H - 1))
    X, Y = np.meshgrid(xs, ys)
    Z = hv * 0.25 * cam.vertical_scale
    pts = np.column_stack([X.ravel(), Y.ravel(), Z.ravel()])
    scr, depth = _project(pts, cam, size)
    scr = scr.reshape(n + 1, n + 1, 2)
    depth = depth.reshape(n + 1, n + 1)
    cx = ((gx[:-1] + gx[1:]) / 2).astype(int)
    cy = ((gy[:-1] + gy[1:]) / 2).astype(int)
    colors = tex[np.ix_(cy, cx)].astype(np.float64)
    dzdx, dzdy = np.gradient(Z)
    normal = np.dstack([-dzdx * n, -dzdy * n, np.full_like(Z, 1.0)])
    normal /= np.linalg.norm(normal, axis=2, keepdims=True)
    light = np.array([-0.4, 0.5, 0.75])
    light /= np.linalg.norm(light)
    shade = np.clip(0.45 + 0.65 * (normal @ light)[:n, :n], 0.25, 1.2)
    colors = np.clip(colors * shade[..., None], 0, 255).astype(np.uint8)
    cell_depth = (depth[:-1, :-1] + depth[1:, :-1] + depth[:-1, 1:] + depth[1:, 1:]) / 4
    for idx in np.argsort(-cell_depth, axis=None):          # дальние ячейки рисуются первыми
        i, j = divmod(int(idx), n)
        quad = np.array([scr[i, j], scr[i, j + 1], scr[i + 1, j + 1], scr[i + 1, j]])
        cv2.fillConvexPoly(canvas, np.round(quad).astype(np.int32), tuple(int(c) for c in colors[i, j]))
    return canvas


def _draw_grid(canvas: np.ndarray, cam: Camera, size: tuple[int, int], aspect: float) -> None:
    """Аккуратная сетка на плоскости основания (с небольшим выходом за карту)."""
    ext_x, ext_y, steps = aspect * 0.75, 0.75, 10
    color = (48, 54, 64)
    for t in np.linspace(-1, 1, steps + 1):
        for a, b in (([t * ext_x, -ext_y, -0.002], [t * ext_x, ext_y, -0.002]),
                     ([-ext_x, t * ext_y, -0.002], [ext_x, t * ext_y, -0.002])):
            s, _ = _project(np.array([a, b]), cam, size)
            cv2.line(canvas, tuple(int(v) for v in s[0]), tuple(int(v) for v in s[1]), color, 1, cv2.LINE_AA)
