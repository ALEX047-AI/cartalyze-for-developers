"""Низкоуровневые операции компьютерного зрения для распознавания объектов карты (пакет «pipeline»).

Только NumPy + OpenCV (без cv2.ml/contrib): цветовое пространство Lab, оценка цвета «бумаги» и
неравномерной подсветки, адаптивный порог переднего плана, кластеризация цветовых слоёв (пики
гистограммы Lab + уточнение k-средних), скелетизация Чжана–Суня, извлечение осевых полилиний,
ориентированные морфологические открытия линейными элементами, геометрические дескрипторы формы.

Все функции детерминированы (нет случайности) и работают в пиксельной системе координат
(x — столбец, y — строка).
"""
from __future__ import annotations

import math

import cv2
import numpy as np

# ---- цвет --------------------------------------------------------------------------------------


def to_lab(rgb: np.ndarray) -> np.ndarray:
    """RGB uint8 -> CIE Lab float32 (L 0..100, a/b примерно -128..127)."""
    return cv2.cvtColor(np.ascontiguousarray(rgb).astype(np.float32) / 255.0, cv2.COLOR_RGB2Lab)


def lab_to_rgb(lab) -> np.ndarray:
    """Lab -> RGB uint8 для одного цвета или массива HxWx3."""
    arr = np.asarray(lab, np.float32)
    shp = arr.shape
    rgb = cv2.cvtColor(arr.reshape(-1, 1, 3), cv2.COLOR_Lab2RGB).reshape(shp)
    return np.clip(np.round(rgb * 255.0), 0, 255).astype(np.uint8)


def delta_e(lab: np.ndarray, ref) -> np.ndarray:
    """Евклидово расстояние в Lab (ΔE*76) между изображением/массивом и цветом или полем цветов."""
    d = np.asarray(lab, np.float32) - np.asarray(ref, np.float32)
    return np.sqrt((d * d).sum(axis=-1))


def smooth_rgb(rgb: np.ndarray) -> np.ndarray:
    """Подавление шума сканирования с сохранением границ: медиана 3x3 + билатеральный фильтр."""
    m = cv2.medianBlur(np.ascontiguousarray(rgb), 3)
    return cv2.bilateralFilter(m, 5, 24, 5)


def estimate_paper(lab: np.ndarray, valid: np.ndarray | None = None) -> tuple[np.ndarray, float, float]:
    """Цвет «бумаги» (фона) и разброс его шума отдельно по светлоте и цветности.

    Берутся самые населённые ячейки гистограммы Lab (шаг 4); из ячеек с численностью не менее
    четверти максимальной выбирается самая светлая (бумага карт светлая). Цвет уточняется медианой
    пикселей в радиусе ΔE 10. Возвращает (Lab-цвет, sigma_L, sigma_ab) — робастные СКО |ΔL| и
    цветового расстояния Δab пикселей бумаги. Разделение важно: текстура бумаги и неравномерная
    подсветка меняют в основном светлоту, а светлые картографические заливки (тинты) — цветность.
    """
    px = lab.reshape(-1, 3)
    if valid is not None:
        px = px[np.asarray(valid, bool).reshape(-1)]
    if len(px) == 0:
        return np.array([95.0, 0.0, 5.0], np.float32), 2.0, 1.0
    step = max(1, len(px) // 400000)
    sub = px[::step]
    q = np.floor((sub + [0.0, 128.0, 128.0]) / 4.0).astype(np.int32)
    q = np.clip(q, 0, 63)
    key = (q[:, 0] * 64 + q[:, 1]) * 64 + q[:, 2]
    cnt = np.bincount(key, minlength=64 ** 3)
    top = np.argsort(cnt)[::-1][:12]
    top = top[cnt[top] >= 0.25 * cnt[top[0]]]
    lvals = top // (64 * 64)
    best = top[int(np.argmax(lvals))]
    centre = np.array([best // 4096, (best // 64) % 64, best % 64], np.float32) * 4.0 + 2.0 - [0.0, 128.0, 128.0]
    near = sub[delta_e(sub, centre) < 10.0]
    paper = np.median(near, axis=0).astype(np.float32) if len(near) else centre.astype(np.float32)
    d = sub - paper
    dl = np.abs(d[:, 0])
    dab = np.hypot(d[:, 1], d[:, 2])
    core = (dl < 12.0) & (dab < 8.0)
    sl = float(1.4826 * np.median(dl[core])) if core.any() else 2.0
    sab = float(1.4826 * np.median(dab[core])) if core.any() else 1.0
    return paper, max(sl, 0.5), max(sab, 0.3)


def paper_like(lab: np.ndarray, ref, sigma_l: float, sigma_ab: float) -> np.ndarray:
    """Пиксели, похожие на бумагу по светлоте И цветности (пороги из шума бумаги)."""
    d = np.asarray(lab, np.float32) - np.asarray(ref, np.float32)
    return (np.abs(d[..., 0]) < float(np.clip(3.0 * sigma_l + 3.0, 5.0, 16.0))) &         (np.hypot(d[..., 1], d[..., 2]) < float(np.clip(3.0 * sigma_ab + 2.0, 3.0, 9.0)))


def local_background(lab: np.ndarray, paper: np.ndarray, paper_mask: np.ndarray,
                     valid: np.ndarray | None = None) -> np.ndarray:
    """Локальный цвет бумаги (компенсация неравномерной подсветки/пожелтения скана).

    Нормированная свёртка: размытие пикселей бумаги (paper_mask), делённое на размытие маски;
    вычисляется на уменьшенной копии. Там, где бумаги рядом нет, — глобальный цвет бумаги.
    """
    h, w = lab.shape[:2]
    pm = np.asarray(paper_mask, np.float32)
    if valid is not None:
        pm = pm * np.asarray(valid, np.float32)
    scale = min(1.0, 256.0 / max(h, w))
    sw, sh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    small_lab = cv2.resize(lab * pm[..., None], (sw, sh), interpolation=cv2.INTER_AREA)
    small_m = cv2.resize(pm, (sw, sh), interpolation=cv2.INTER_AREA)
    sig = max(2.0, max(sw, sh) / 10.0)
    num = cv2.GaussianBlur(small_lab, (0, 0), sig)
    den = cv2.GaussianBlur(small_m, (0, 0), sig)
    ok = den > 0.05
    out = np.empty_like(num)
    out[:] = paper
    out[ok] = num[ok] / den[ok][:, None]
    wgt = np.clip(den / 0.2, 0.0, 1.0)[..., None]
    out = wgt * out + (1.0 - wgt) * paper
    return cv2.resize(out, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)


def foreground_mask(lab_s: np.ndarray, background: np.ndarray, sigma_l: float, sigma_ab: float,
                    valid: np.ndarray | None = None) -> tuple[np.ndarray, dict]:
    """Передний план относительно локальной бумаги — адаптивные пороги, выведенные из шума бумаги:
    отличие по светлоте |ΔL| > t_L, ИЛИ по цветности Δab > t_ab (светлые тинты воды/леса), ИЛИ тёмный
    штрих (адаптивный порог по L: темнее среднего окна 15x15 — тонкие линии и подписи)."""
    d = lab_s - background
    dl = np.abs(d[..., 0])
    dab = np.hypot(d[..., 1], d[..., 2])
    t_l = float(np.clip(3.5 * sigma_l + 4.0, 7.0, 20.0))
    t_ab = float(np.clip(3.5 * sigma_ab + 3.0, 5.0, 12.0))
    fg = (dl > t_l) | (dab > t_ab)
    L = np.ascontiguousarray(lab_s[..., 0])
    local = cv2.blur(L, (15, 15))
    fg |= (L < local - max(8.0, 3.0 * sigma_l)) & (dl > 0.6 * t_l)
    if valid is not None:
        fg &= np.asarray(valid, bool)
    return fg, {'t_l': t_l, 't_ab': t_ab}


def _box3d(h: np.ndarray) -> np.ndarray:
    p = np.pad(h, 1)
    out = np.zeros_like(h)
    s0, s1, s2 = h.shape
    for i in range(3):
        for j in range(3):
            for k in range(3):
                out += p[i:i + s0, j:j + s1, k:k + s2]
    return out


def _max3d(h: np.ndarray) -> np.ndarray:
    p = np.pad(h, 1, constant_values=-1)
    out = np.full_like(h, -1)
    s0, s1, s2 = h.shape
    for i in range(3):
        for j in range(3):
            for k in range(3):
                np.maximum(out, p[i:i + s0, j:j + s1, k:k + s2], out=out)
    return out


def colour_layers(lab_s: np.ndarray, fg: np.ndarray, min_count: int = 30, merge_de: float = 11.0,
                  max_layers: int = 16, max_de: float = 22.0) -> tuple[np.ndarray, np.ndarray]:
    """Кластеризация пикселей переднего плана на цветовые слои.

    Число кластеров определяется автоматически: локальные максимумы сглаженной 3D-гистограммы Lab
    (шаг 4), подавление близких пиков (ΔE < merge_de), затем 6 итераций k-средних (Ллойд) с этими
    центрами. Пиксели дальше max_de от ближайшего центра не относятся ни к одному слою (-1:
    антиалиасинг на границах, смешанные цвета). Возвращает (метки HxW int32, центры Kx3 Lab).
    """
    labels = np.full(fg.shape, -1, np.int32)
    px = lab_s[fg]
    if len(px) < min_count:
        return labels, np.zeros((0, 3), np.float32)
    off = np.array([0.0, 128.0, 128.0], np.float32)
    q = np.clip(np.floor((px + off) / 4.0).astype(np.int32), 0, 63)
    hist = np.zeros((26, 64, 64), np.float32)
    np.add.at(hist, (np.minimum(q[:, 0], 25), q[:, 1], q[:, 2]), 1.0)
    hs = _box3d(hist)
    peaks = np.argwhere((hs == _max3d(hs)) & (hs >= max(min_count, 0.002 * len(px))))
    if not len(peaks):
        peaks = np.argwhere(hs == hs.max())[:1]
    order = np.argsort(-hs[tuple(peaks.T)])
    centres: list[np.ndarray] = []
    for idx in order:
        c = peaks[idx].astype(np.float32) * 4.0 + 2.0 - off
        if all(float(np.linalg.norm(c - o)) >= merge_de for o in centres):
            centres.append(c)
        if len(centres) >= max_layers:
            break
    C = np.array(centres, np.float32)
    step = max(1, len(px) // 200000)
    sub = px[::step]
    for _ in range(6):
        d = np.sqrt(((sub[:, None, :] - C[None]) ** 2).sum(-1))
        a = d.argmin(1)
        near = d[np.arange(len(sub)), a] < max_de * 1.5
        newC = C.copy()
        for k in range(len(C)):
            sel = (a == k) & near
            if sel.sum() >= 5:
                newC[k] = sub[sel].mean(0)
        if np.abs(newC - C).max() < 0.25:
            C = newC
            break
        C = newC
    # пустые кластеры (дубликаты пиков на «плато» гистограммы) отбрасываются, близкие — сливаются
    d = np.sqrt(((sub[:, None, :] - C[None]) ** 2).sum(-1))
    support = np.bincount(d.argmin(1), minlength=len(C))
    keep: list[int] = []
    for k in np.argsort(-support):
        if support[k] < max(3, min_count // max(step, 1) // 4):
            continue
        if all(float(np.linalg.norm(C[k] - C[j])) >= merge_de * 0.6 for j in keep):
            keep.append(k)
    C = C[sorted(keep)] if keep else C[:1]
    best = np.full(len(px), -1, np.int32)
    bestd = np.full(len(px), np.inf, np.float32)
    for k in range(len(C)):
        dk = delta_e(px, C[k])
        upd = dk < bestd
        bestd[upd] = dk[upd]
        best[upd] = k
    best[bestd > max_de] = -1
    labels[fg] = best
    return labels, C


# ---- морфология и линейные структуры ----------------------------------------------------------------

def line_kernel(length: int, angle_deg: float) -> np.ndarray:
    """Линейный структурирующий элемент длины length под углом angle_deg (0° — горизонталь)."""
    length = max(3, int(length) | 1)
    k = np.zeros((length, length), np.uint8)
    c = length // 2
    dx, dy = math.cos(math.radians(angle_deg)), -math.sin(math.radians(angle_deg))
    p1 = (int(round(c - dx * c)), int(round(c - dy * c)))
    p2 = (int(round(c + dx * c)), int(round(c + dy * c)))
    cv2.line(k, p1, p2, 1, 1)
    return k


def line_response(mask: np.ndarray, length: int, n_angles: int = 12) -> tuple[np.ndarray, np.ndarray]:
    """Морфологические открытия линейными элементами под n_angles углами.

    Возвращает (линейная маска = объединение открытий, индекс угла с откликом). Пиксель остаётся, если
    через него проходит отрезок длины length целиком внутри маски, — так выделяются линейные объекты
    (дороги, реки) и отсекаются короткие штрихи (буквы подписей, значки).
    """
    m8 = np.asarray(mask, np.uint8)
    out = np.zeros(m8.shape, bool)
    ang = np.full(m8.shape, -1, np.int16)
    for i in range(n_angles):
        o = cv2.morphologyEx(m8, cv2.MORPH_OPEN, line_kernel(length, 180.0 * i / n_angles)).astype(bool)
        ang[o & ~out] = i
        out |= o
    return out, ang


def zhang_suen(mask: np.ndarray, max_iter: int = 500) -> np.ndarray:
    """Скелетизация (утончение) Чжана–Суня, векторизованная на NumPy (замена cv2.ximgproc.thinning)."""
    img = np.pad(np.asarray(mask, bool).astype(np.uint8), 1)
    for _ in range(max_iter):
        changed = False
        for step in (0, 1):
            P = img
            p2, p3, p4 = P[:-2, 1:-1], P[:-2, 2:], P[1:-1, 2:]
            p5, p6, p7 = P[2:, 2:], P[2:, 1:-1], P[2:, :-2]
            p8, p9 = P[1:-1, :-2], P[:-2, :-2]
            B = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
            seq = (p2, p3, p4, p5, p6, p7, p8, p9, p2)
            A = sum(((seq[i] == 0) & (seq[i + 1] == 1)).astype(np.uint8) for i in range(8))
            cond = (P[1:-1, 1:-1] == 1) & (B >= 2) & (B <= 6) & (A == 1)
            if step == 0:
                cond &= ((p2 * p4 * p6) == 0) & ((p4 * p6 * p8) == 0)
            else:
                cond &= ((p2 * p4 * p8) == 0) & ((p2 * p6 * p8) == 0)
            if cond.any():
                img[1:-1, 1:-1][cond] = 0
                changed = True
        if not changed:
            break
    return img[1:-1, 1:-1].astype(bool)


_NB = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))


def skeleton_polylines(skel: np.ndarray, min_length: int = 3, epsilon: float = 1.0) -> list[list[list[float]]]:
    """Полилинии осевых линий по скелету: трассировка между концевыми точками и узлами (степень ≠ 2),
    отдельные замкнутые петли; упрощение Дугласа–Пейкера (epsilon, пикс.). Координаты [x, y]."""
    sk = np.asarray(skel, bool)
    pts = set(zip(*np.nonzero(sk), strict=True))
    if not pts:
        return []
    deg = cv2.filter2D(sk.astype(np.uint8), -1, np.ones((3, 3), np.float32), borderType=cv2.BORDER_CONSTANT)
    deg = deg.astype(np.int32) - sk.astype(np.int32)

    def nbrs(p):
        r, c = p
        return [(r + dr, c + dc) for dr, dc in _NB if (r + dr, c + dc) in pts]

    nodes = {p for p in pts if deg[p] != 2}
    used: set[tuple] = set()
    lines: list[list[tuple]] = []

    def walk(start, nxt):
        path = [start, nxt]
        used.add(frozenset((start, nxt)))
        prev, cur = start, nxt
        while cur not in nodes:
            cand = [n for n in nbrs(cur) if n != prev and frozenset((cur, n)) not in used]
            if not cand:
                break
            # предпочитаем 4-соседей, чтобы не срезать углы
            cand.sort(key=lambda n: abs(n[0] - cur[0]) + abs(n[1] - cur[1]))
            nx = cand[0]
            used.add(frozenset((cur, nx)))
            prev, cur = cur, nx
            path.append(cur)
            if cur == start:
                break
        return path

    for n in sorted(nodes):
        for nb in nbrs(n):
            if frozenset((n, nb)) not in used:
                lines.append(walk(n, nb))
    for p in sorted(pts):  # петли без узлов
        if p in nodes:
            continue
        for nb in nbrs(p):
            if frozenset((p, nb)) not in used:
                nodes.add(p)
                lines.append(walk(p, nb))
                nodes.discard(p)
    out = []
    for path in lines:
        if len(path) < min_length:
            continue
        arr = np.array([[c, r] for r, c in path], np.float32).reshape(-1, 1, 2)
        simp = cv2.approxPolyDP(arr, epsilon, False).reshape(-1, 2)
        out.append([[float(x), float(y)] for x, y in simp])
    return out


# ---- дескрипторы формы ---------------------------------------------------------------------------

def shape_descriptors(comp: np.ndarray) -> dict:
    """Геометрические признаки связной области (bool-маска, обычно вырезка по bbox с полем 1 пикс.).

    area, perimeter, rectangularity (A / площадь минимального повёрнутого прямоугольника), solidity
    (A / выпуклая оболочка), compactness (4πA/P²), elongation (длинная/короткая сторона мин. прямоугольника),
    orientation (град., 0..180), width_mean/width_cv/width_ratio (ширина штриха по преобразованию
    расстояния на гребне), length_ratio (оценка длины/ширины P/2 / w), straightness (длинная сторона
    прямоугольника / длина по периметру), holes (доля дыр), n_holes, extent (A / bbox).
    """
    m8 = np.ascontiguousarray(np.asarray(comp, np.uint8))
    area = float(m8.sum())
    cnts, hier = cv2.findContours(m8, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if not cnts or area <= 0:
        return {}
    outer = [c for i, c in enumerate(cnts) if hier[0][i][3] < 0]
    holes = [c for i, c in enumerate(cnts) if hier[0][i][3] >= 0]
    main = max(outer, key=cv2.contourArea)
    perim = float(sum(cv2.arcLength(c, True) for c in outer)) + float(sum(cv2.arcLength(c, True) for c in holes))
    perim = max(perim, 1.0)
    allpts = np.vstack(outer)
    (cx, cy), (rw, rh), ang = cv2.minAreaRect(allpts)
    rw, rh = max(rw, 1.0), max(rh, 1.0)
    long_, short = max(rw, rh), min(rw, rh)
    orientation = float(ang if rw >= rh else ang + 90.0) % 180.0
    hull = cv2.convexHull(allpts)
    hull_a = max(float(cv2.contourArea(hull)), 1.0)
    hole_a = float(sum(cv2.contourArea(c) for c in holes))
    filled = area + hole_a
    dt = cv2.distanceTransform(np.pad(m8, 1), cv2.DIST_L2, 3)[1:-1, 1:-1]
    ridge = (dt >= cv2.dilate(dt, np.ones((3, 3), np.uint8)) - 1e-3) & (m8 > 0)
    rv = dt[ridge]
    if not len(rv):
        rv = dt[m8 > 0]
    wmean = float(2.0 * rv.mean())
    wmed = float(2.0 * np.median(rv))
    wcv = float(rv.std() / max(rv.mean(), 1e-6))
    wmax = float(2.0 * rv.max())
    h, w = m8.shape
    return {
        'area': area, 'perimeter': perim,
        'rectangularity': min(1.0, area / (rw * rh)) if len(outer) else 0.0,
        'solidity': min(1.0, area / hull_a),
        'compactness': min(1.0, 4.0 * math.pi * area / (perim * perim)),
        'elongation': long_ / short, 'orientation': orientation,
        'width_mean': wmean, 'width_median': wmed, 'width_cv': wcv, 'width_ratio': wmax / max(wmed, 1.0),
        'length_ratio': (perim / 2.0) / max(wmean, 1.0),
        'straightness': min(1.0, long_ / max(perim / 2.0, 1.0)),
        'holes': hole_a / max(filled, 1.0), 'n_holes': float(len(holes)),
        'extent': area / float(max(h * w, 1)), 'main_area': float(cv2.contourArea(main)),
    }
