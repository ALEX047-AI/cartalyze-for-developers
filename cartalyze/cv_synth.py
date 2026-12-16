"""ОБУЧАЮЩИЙ генератор синтетических карт для классификатора cv-pipeline.

Только для обучения (tools/train_cv.py). Оценка качества на нём НЕ выполняется: для оценки служат
независимый генератор в C:/Engineering/Cartalyze/Tests/cv (другой код, другие стили и искажения),
демонстрационный проект (отдельная строка отчёта) и реальные карты.

Символика выбирается случайно для каждой карты из широкого распределения картографических
конвенций в пространстве LCh (L — светлота, C — насыщенность, h — тон Lab):
вода — голубые/синие тона; лес/растительность — зелёные; здания — серые/чёрные ИЛИ тёплые
(красно-коричневые, оранжевые, розовые); дороги — серые/чёрные, тёплые (красные, оранжевые, жёлтые)
или с тёмной обводкой. Здания и дороги могут иметь одинаковый тон — различать их приходится по форме.
Формы: повёрнутые прямоугольники и Г-образные здания (в 30 % карт — «посёлок» из мелких зданий 3–9 пикс.), ломаные и изогнутые дороги/реки, многоугольные
лесные массивы, озёра. Помехи: подписи, сетка, горизонтали, значки. Искажения: размытие, шум,
неравномерная подсветка, JPEG.
"""
from __future__ import annotations

import math
import string

import cv2
import numpy as np

from .cv_features import delta_e, lab_to_rgb

TRAIN_NAMESPACE = 1


def _lch(L, C, h):
    return np.array([L, C * math.cos(math.radians(h)), C * math.sin(math.radians(h))], np.float32)


def _style(rng: np.random.Generator) -> dict:
    """Случайная символика: Lab-цвета классов + варианты оформления."""
    for _ in range(200):
        paper = np.array([rng.uniform(85, 97), rng.uniform(-3, 4), rng.uniform(-2, 18)], np.float32)
        water = _lch(rng.uniform(45, 90), rng.uniform(8, 55), rng.uniform(190, 290))
        forest = _lch(rng.uniform(35, 90), rng.uniform(10, 55), rng.uniform(105, 170))
        bm = rng.choice(['grey', 'warm', 'pink', 'pastel'], p=[0.35, 0.38, 0.12, 0.15])
        if bm == 'grey':
            building = _lch(rng.uniform(10, 70), rng.uniform(0, 6), rng.uniform(0, 360))
        elif bm == 'warm':
            building = _lch(rng.uniform(25, 72), rng.uniform(15, 55), rng.uniform(10, 85))
        elif bm == 'pink':
            building = _lch(rng.uniform(45, 80), rng.uniform(10, 40), rng.uniform(-20, 10))
        else:  # светлые серо-бежевые заливки современных карт
            building = _lch(rng.uniform(65, 85), rng.uniform(3, 15), rng.uniform(20, 90))
        rm = rng.choice(['dark', 'warm', 'cased'], p=[0.4, 0.4, 0.2])
        if rm == 'dark':
            road = _lch(rng.uniform(10, 65), rng.uniform(0, 6), rng.uniform(0, 360))
            casing = None
        elif rm == 'warm':
            road = _lch(rng.uniform(45, 85), rng.uniform(30, 80), rng.uniform(25, 100))
            casing = None
        else:
            road = _lch(rng.uniform(65, 90), rng.uniform(30, 75), rng.uniform(40, 100))
            casing = _lch(rng.uniform(10, 45), rng.uniform(0, 8), rng.uniform(0, 360))
        cols = {'paper': paper, 'water': water, 'forest': forest, 'building': building, 'road': road}
        keys = list(cols)
        if all(float(delta_e(cols[a], cols[b])) >= (10 if a == 'paper' else 12)
               for i, a in enumerate(keys) for b in keys[i + 1:]):
            rgb = {k: tuple(int(v) for v in lab_to_rgb(c)) for k, c in cols.items()}
            return {'rgb': rgb, 'casing': None if casing is None else tuple(int(v) for v in lab_to_rgb(casing)),
                    'outline': {c: bool(rng.random() < 0.2) for c in ('water', 'forest', 'building')},
                    'edge': bool(rng.random() < 0.3),
                    'building_mode': str(bm), 'road_mode': str(rm)}
    raise RuntimeError('не удалось подобрать палитру')


def _radial(rng, cx, cy, r, n=None, rough=0.35):
    n = n or int(rng.integers(7, 14))
    ang = np.sort(rng.uniform(0, 2 * np.pi, n))
    rad = r * (1 - rough + rough * rng.random(n))
    return np.stack([cx + rad * np.cos(ang), cy + 0.6 * rad * np.sin(ang) / 0.6], 1).astype(np.int32)


def _walk(rng, size, step, n, start=None, heading=None, turn=0.35):
    H, W = size
    x, y = start if start is not None else (rng.uniform(0, W), rng.uniform(0, H))
    a = heading if heading is not None else rng.uniform(0, 2 * np.pi)
    pts = [(x, y)]
    for _ in range(n):
        a += rng.normal(0, turn)
        x, y = x + step * math.cos(a), y + step * math.sin(a)
        pts.append((x, y))
    return np.array(pts, np.int32)


def make_training_map(seed: int, size: tuple[int, int] | None = None) -> dict:
    """Синтетическая карта для ОБУЧЕНИЯ: {'image', 'truth', 'style', 'seed'}."""
    rng = np.random.default_rng([TRAIN_NAMESPACE, int(seed)])
    H, W = size or (int(rng.integers(300, 460)), int(rng.integers(300, 460)))
    s = float(rng.uniform(0.6, 1.8))
    st = _style(rng)
    col = st['rgb']
    img = np.empty((H, W, 3), np.uint8)
    img[:] = col['paper']
    truth = {c: np.zeros((H, W), np.uint8) for c in ('building', 'road', 'water', 'forest')}

    def paint(cls, draw_fn, colour, outline=False):
        layer = np.zeros((H, W), np.uint8)
        draw_fn(layer)
        m = layer.astype(bool)
        for c in truth:
            truth[c][m] = 0
        truth[cls][m] = 1
        if outline:
            tint = tuple(int(round(0.45 * a + 0.55 * b)) for a, b in zip(colour, col['paper'], strict=True))
            img[m] = tint
            edge = m & ~cv2.erode(layer, np.ones((3, 3), np.uint8)).astype(bool)
            if rng.random() < 0.5:
                edge = m & ~cv2.erode(layer, np.ones((5, 5), np.uint8)).astype(bool)
            img[edge] = colour
        else:
            img[m] = colour
            if st['edge'] and cls == 'building':
                edge = m & ~cv2.erode(layer, np.ones((3, 3), np.uint8)).astype(bool)
                img[edge] = tuple(int(0.8 * v) for v in colour)

    # лес
    for _ in range(int(rng.integers(0, 4))):
        cx, cy, r = rng.uniform(0, W), rng.uniform(0, H), rng.uniform(30, 110) * s
        if rng.random() < 0.3:
            box = cv2.boxPoints(((cx, cy), (2 * r, r * rng.uniform(0.5, 1.5)), rng.uniform(0, 90))).astype(np.int32)
            pts = box
        else:
            pts = _radial(rng, cx, cy, r)
        paint('forest', lambda m, p=pts: cv2.fillPoly(m, [p], 1), col['forest'], st['outline']['forest'])
    # вода: озёра и реки
    for _ in range(int(rng.integers(0, 3))):
        cx, cy, r = rng.uniform(0, W), rng.uniform(0, H), rng.uniform(20, 80) * s
        if rng.random() < 0.5:
            axes = (int(r), int(r * rng.uniform(0.4, 1.0)))
            tilt = rng.uniform(0, 180)
            fn = (lambda m, c=(int(cx), int(cy)), a=axes, t=tilt: cv2.ellipse(m, c, a, t, 0, 360, 1, -1))
        else:
            pts = _radial(rng, cx, cy, r, rough=0.25)
            fn = (lambda m, p=pts: cv2.fillPoly(m, [p], 1))
        paint('water', fn, col['water'], st['outline']['water'])
    if rng.random() < 0.45:
        pts = _walk(rng, (H, W), 25 * s, int(rng.integers(8, 30)), turn=0.3)
        wd = max(2, int(rng.uniform(3, 14) * s))
        paint('water', lambda m, p=pts, t=wd: cv2.polylines(m, [p], False, 1, t), col['water'])
    # дороги (сеть)
    roads = []
    for _ in range(int(rng.integers(1, 6))):
        if roads and rng.random() < 0.5:
            base = roads[int(rng.integers(0, len(roads)))]
            st_pt = tuple(base[int(rng.integers(0, len(base)))])
        else:
            st_pt = None
        if rng.random() < 0.4:
            pts = _walk(rng, (H, W), 40 * s, int(rng.integers(3, 15)), start=st_pt, turn=0.02)
        else:
            pts = _walk(rng, (H, W), 20 * s, int(rng.integers(5, 30)), start=st_pt, turn=0.25)
        roads.append(pts)
        wd = max(1, int(round(rng.uniform(2, 12) * s)))
        if st['casing'] is not None:
            cw = wd + 2 * int(rng.integers(1, 3))
            paint('road', lambda m, p=pts, t=cw: cv2.polylines(m, [p], False, 1, t), st['casing'])
            inner = np.zeros((H, W), np.uint8)
            cv2.polylines(inner, [pts], False, 1, wd)
            img[inner.astype(bool)] = col['road']
        else:
            paint('road', lambda m, p=pts, t=wd: cv2.polylines(m, [p], False, 1, t), col['road'])
    # здания
    # «посёлок»: много мелких зданий-квадратиков (конвенция топокарт: здания 3–9 пикс. на скане)
    small = bool(rng.random() < 0.3)
    n_b = int(rng.integers(20, 70)) if small else int(rng.integers(3, 30))
    placed, tries = 0, 0
    while placed < n_b and tries < 800:
        tries += 1
        bw, bh = (rng.uniform(3, 9), rng.uniform(3, 9)) if small else (rng.uniform(5, 40) * s, rng.uniform(5, 40) * s)
        if roads and rng.random() < 0.5:
            r = roads[int(rng.integers(0, len(roads)))]
            i = int(rng.integers(0, len(r) - 1))
            (x0, y0), (x1, y1) = r[i], r[i + 1]
            t = rng.random()
            ang = math.atan2(y1 - y0, x1 - x0)
            off = rng.choice([-1, 1]) * (max(bw, bh) / 2 + rng.uniform(6, 14) * s)
            cx = x0 + t * (x1 - x0) - math.sin(ang) * off
            cy = y0 + t * (y1 - y0) + math.cos(ang) * off
            deg = math.degrees(ang)
        else:
            cx, cy, deg = rng.uniform(0, W), rng.uniform(0, H), rng.uniform(0, 180)
        box = np.zeros((H, W), np.uint8)
        cv2.fillPoly(box, [cv2.boxPoints(((cx, cy), (bw, bh), deg)).astype(np.int32)], 1)
        if rng.random() < 0.25:  # Г-образное
            a = math.radians(deg)
            ex = (cx + math.cos(a) * bw / 2, cy + math.sin(a) * bw / 2)
            cv2.fillPoly(box, [cv2.boxPoints((ex, (bw * 0.5, bh * 1.6), deg)).astype(np.int32)], 1)
        grown = cv2.dilate(box, np.ones((5, 5), np.uint8)).astype(bool)
        if (grown & (truth['building'] | truth['road']).astype(bool)).any() or box.sum() < 12:
            continue
        paint('building', lambda m, b=box: np.copyto(m, b), col['building'], st['outline']['building'])
        placed += 1
    # помехи (не объекты эталона): подписи, сетка, горизонтали, значки
    dark = tuple(int(v) for v in lab_to_rgb(_lch(rng.uniform(5, 45), rng.uniform(0, 10), rng.uniform(0, 360))))
    for _ in range(int(rng.integers(0, 14))):
        txt = ''.join(rng.choice(list(string.ascii_letters + string.digits), int(rng.integers(2, 10))))
        colour = dark if rng.random() < 0.6 else (col['water'] if rng.random() < 0.5 else col['building'])
        font = int(rng.choice([cv2.FONT_HERSHEY_SIMPLEX, cv2.FONT_HERSHEY_PLAIN, cv2.FONT_HERSHEY_DUPLEX,
                               cv2.FONT_HERSHEY_COMPLEX, cv2.FONT_ITALIC | cv2.FONT_HERSHEY_SIMPLEX]))
        cv2.putText(img, txt, (int(rng.uniform(0, W - 40)), int(rng.uniform(10, H))), font,
                    float(rng.uniform(0.3, 0.9)), colour, int(rng.integers(1, 3)), cv2.LINE_AA)
    if rng.random() < 0.5:
        gc = tuple(int(v) for v in lab_to_rgb(_lch(rng.uniform(40, 85), rng.uniform(0, 15), rng.uniform(0, 360))))
        step = int(rng.uniform(60, 160))
        x0, y0 = int(rng.integers(0, step)), int(rng.integers(0, step))
        for x in range(x0, W, step):
            img[:, x] = gc
        if rng.random() < 0.7:
            for y in range(y0, H, step):
                img[y, :] = gc
    if rng.random() < 0.4:
        cc = tuple(int(v) for v in lab_to_rgb(_lch(rng.uniform(40, 70), rng.uniform(15, 40), rng.uniform(40, 80))))
        for _ in range(int(rng.integers(2, 8))):
            pts = _walk(rng, (H, W), 15, int(rng.integers(10, 40)), turn=0.3)
            cv2.polylines(img, [pts], False, cc, 1, cv2.LINE_AA)
    for _ in range(int(rng.integers(0, 12))):
        p = (int(rng.uniform(0, W)), int(rng.uniform(0, H)))
        if rng.random() < 0.5:
            cv2.circle(img, p, int(rng.integers(2, 5)), dark, -1 if rng.random() < 0.5 else 1)
        else:
            cv2.drawMarker(img, p, dark, cv2.MARKER_CROSS, int(rng.integers(5, 11)), 1)
    # искажения сканирования
    f = img.astype(np.float32)
    sig = rng.uniform(0, 1.0)
    if sig > 0.2:
        f = cv2.GaussianBlur(f, (0, 0), sig)
    g = rng.uniform(0, 0.15)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    a = rng.uniform(0, 2 * np.pi)
    ramp = (np.cos(a) * xx / W + np.sin(a) * yy / H)
    ramp = (ramp - ramp.min()) / max(float(np.ptp(ramp)), 1e-6)
    f *= (1.0 - g * ramp)[..., None]
    f += rng.normal(0, rng.uniform(0, 10), f.shape)
    img = np.clip(f, 0, 255).astype(np.uint8)
    if rng.random() < 0.5:
        ok, enc = cv2.imencode('.jpg', img[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, int(rng.integers(50, 96))])
        img = cv2.imdecode(enc, cv2.IMREAD_COLOR)[..., ::-1].copy()
    return {'image': img, 'truth': {c: m.astype(bool) for c, m in truth.items()},
            'style': {k: v for k, v in st.items() if k != 'rgb'} | {'rgb': st['rgb']}, 'seed': seed, 'scale': s}
