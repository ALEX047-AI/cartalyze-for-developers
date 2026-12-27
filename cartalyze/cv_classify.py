"""Классификация кусков сегментации и сборка объектов (метод ``cv-pipeline``).

Классификатор — случайный лес небольших деревьев решений, реализованный на NumPy (гистограммный
поиск порогов, критерий Джини, бутстрэп, сбалансированные веса классов). Обучение — скриптом
``tools/train_cv.py`` на синтетических картах обучающего генератора :mod:`cartalyze.cv_synth`
(фиксированный seed); параметры поставляются в :mod:`cartalyze.cv_model_data` (≈ сотни КБ).
Оценка качества выполняется на НЕЗАВИСИМЫХ данных (другой генератор, демо, реальные карты) —
см. docs/CV_METHODS.md.

Признаки куска: геометрия (площадь, прямоугольность, выпуклость, компактность, вытянутость,
ширина штриха и её однородность, прямолинейность, дыры), цвет в Lab относительно локальной бумаги,
контекст цветового слоя (покрытие, число кусков, доля линейных кусков).
"""
from __future__ import annotations

import base64
import io
import math

import cv2
import numpy as np

from .cv_features import skeleton_polylines, zhang_suen
from .cv_segment import Segmentation, segment
from .i18n import tr

LABELS = ('building', 'road', 'water', 'forest', 'other')
METHOD = 'cv-pipeline'

FEATURES = (
    'log_area', 'log_area_frac', 'rectangularity', 'solidity', 'compactness', 'log_elongation',
    'log_width_mean', 'width_cv', 'width_ratio', 'log_length_ratio', 'straightness', 'holes',
    'log_n_holes', 'bbox_fill', 'L', 'a', 'b', 'chroma', 'dL', 'da', 'db', 'de', 'colour_std',
    'hue_cos', 'hue_sin', 'border', 'layer_log_cov', 'layer_log_pieces', 'layer_linear_share',
    'layer_median_log_area', 'kind_blob', 'kind_thin',
)


def piece_features(seg: Segmentation) -> np.ndarray:
    """Матрица признаков N×len(FEATURES) для кусков сегментации."""
    H, W = seg.shape
    stats = {s['layer']: s for s in seg.layer_stats}
    rows = []
    for p in seg.pieces:
        s, c = p.shape, p.colour
        st = stats.get(p.layer, {})
        a = max(s.get('area', p.pixels), 1.0)
        chroma = c['chroma']
        hw = min(1.0, chroma / 10.0)
        hc = c['a'] / chroma * hw if chroma > 1e-6 else 0.0
        hs = c['b'] / chroma * hw if chroma > 1e-6 else 0.0
        h, w = p.mask.shape
        rows.append([
            math.log10(a), math.log10(a / (H * W)), s.get('rectangularity', 0.0), s.get('solidity', 0.0),
            s.get('compactness', 0.0), math.log10(max(s.get('elongation', 1.0), 1.0)),
            math.log10(max(s.get('width_mean', 1.0), 0.5)), s.get('width_cv', 0.0), s.get('width_ratio', 1.0),
            math.log10(max(s.get('length_ratio', 1.0), 0.1)), s.get('straightness', 0.0), s.get('holes', 0.0),
            math.log1p(s.get('n_holes', 0.0)), a / float(h * w), c['L'], c['a'], c['b'], chroma,
            c['dL'], c['da'], c['db'], c['de'], c['std'], hc, hs, c['border'],
            math.log10(max(st.get('coverage', 0.0), 1e-6)), math.log1p(st.get('pieces', 0)),
            st.get('linear_share', 0.0), st.get('median_log_area', 0.0),
            float(p.kind == 'blob'), float(p.kind == 'thin'),
        ])
    return np.asarray(rows, np.float32).reshape(-1, len(FEATURES))


def piece_labels(seg: Segmentation, truth: dict[str, np.ndarray], min_share: float = 0.5) -> np.ndarray:
    """Метка куска для обучения: класс эталона, покрывающий ≥ min_share его пикселей, иначе 'other'."""
    out = np.full(len(seg.pieces), LABELS.index('other'), np.int64)
    for i, p in enumerate(seg.pieces):
        sl = (slice(p.y, p.y + p.mask.shape[0]), slice(p.x, p.x + p.mask.shape[1]))
        n = max(p.pixels, 1)
        best, share = None, 0.0
        for cls, m in truth.items():
            if cls not in LABELS:
                continue
            sh = float(np.asarray(m[sl], bool)[p.mask].sum()) / n
            if sh > share:
                best, share = cls, sh
        if best is not None and share >= min_share:
            out[i] = LABELS.index(best)
    return out


# ---- случайный лес на NumPy -----------------------------------------------------------------------

class RandomForest:
    """Случайный лес (классификация). Гистограммный поиск порогов по квантильным границам признаков."""

    def __init__(self, n_trees: int = 40, max_depth: int = 10, min_leaf: int = 4, max_features: int | None = None,
                 n_bins: int = 48, seed: int = 0):
        self.n_trees, self.max_depth, self.min_leaf = n_trees, max_depth, min_leaf
        self.max_features, self.n_bins, self.seed = max_features, n_bins, seed
        self.n_classes = 0
        self.feat = self.thr = self.left = self.right = self.value = self.roots = None

    # обучение
    def fit(self, X: np.ndarray, y: np.ndarray, n_classes: int | None = None) -> RandomForest:
        X = np.asarray(X, np.float32)
        y = np.asarray(y, np.int64)
        n, F = X.shape
        C = self.n_classes = int(n_classes or (y.max() + 1))
        rng = np.random.default_rng(self.seed)
        edges = []
        Xb = np.empty((n, F), np.int32)
        for f in range(F):
            e = np.unique(np.quantile(X[:, f], np.linspace(0, 1, self.n_bins + 1)[1:-1]))
            edges.append(e.astype(np.float32))
            Xb[:, f] = np.searchsorted(e, X[:, f], side='left')
        nb = self.n_bins
        cw = np.bincount(y, minlength=C).astype(np.float64)
        cw = np.where(cw > 0, n / (C * np.maximum(cw, 1)), 0.0)
        mtry = self.max_features or max(1, int(round(math.sqrt(F))))
        feats, thrs, lefts, rights, vals, roots = [], [], [], [], [], []
        for _t in range(self.n_trees):
            boot = rng.integers(0, n, n)
            roots.append(len(feats))
            stack = [(boot, 0, len(feats))]
            feats.append(-1)
            thrs.append(0.0)
            lefts.append(-1)
            rights.append(-1)
            vals.append(None)
            while stack:
                idx, depth, node = stack.pop()
                ys = y[idx]
                w = cw[ys]
                tot = np.bincount(ys, weights=w, minlength=C)
                vals[node] = (tot / max(tot.sum(), 1e-12)).astype(np.float32)
                if depth >= self.max_depth or len(idx) < 2 * self.min_leaf or (tot > 0).sum() <= 1:
                    continue
                parent = tot.sum() - (tot * tot).sum() / max(tot.sum(), 1e-12)
                best = (0.0, -1, -1)
                for f in rng.choice(F, mtry, replace=False):
                    xb = Xb[idx, f]
                    hw = np.bincount(xb * C + ys, weights=w, minlength=nb * C).reshape(nb, C)
                    hn = np.bincount(xb, minlength=nb)
                    cl = np.cumsum(hw, 0)[:-1]
                    nl = np.cumsum(hn)[:-1]
                    cr = tot - cl
                    nr = len(idx) - nl
                    sl, sr = cl.sum(1), cr.sum(1)
                    with np.errstate(divide='ignore', invalid='ignore'):
                        g = (sl - (cl * cl).sum(1) / np.maximum(sl, 1e-12)) + (sr - (cr * cr).sum(1) / np.maximum(sr, 1e-12))
                    ok = (nl >= self.min_leaf) & (nr >= self.min_leaf)
                    if not ok.any():
                        continue
                    g = np.where(ok, g, np.inf)
                    b = int(np.argmin(g))
                    gain = parent - g[b]
                    if gain > best[0] + 1e-9:
                        best = (gain, int(f), b)
                gain, f, b = best
                if f < 0 or b >= len(edges[f]):
                    continue
                go_left = Xb[idx, f] <= b
                li, ri = len(feats), len(feats) + 1
                feats[node], thrs[node], lefts[node], rights[node] = f, float(edges[f][b]), li, ri
                for _ in range(2):
                    feats.append(-1)
                    thrs.append(0.0)
                    lefts.append(-1)
                    rights.append(-1)
                    vals.append(None)
                stack.append((idx[go_left], depth + 1, li))
                stack.append((idx[~go_left], depth + 1, ri))
        self.feat = np.asarray(feats, np.int16)
        self.thr = np.asarray(thrs, np.float32)
        self.left = np.asarray(lefts, np.int32)
        self.right = np.asarray(rights, np.int32)
        self.value = np.asarray(vals, np.float32)
        self.roots = np.asarray(roots, np.int32)
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        X = np.asarray(X, np.float32)
        out = np.zeros((len(X), self.n_classes), np.float64)
        if not len(X):
            return out
        rows = np.arange(len(X))
        for r in self.roots:
            node = np.full(len(X), r, np.int64)
            for _ in range(64):
                f = self.feat[node]
                inner = f >= 0
                if not inner.any():
                    break
                fi = np.where(inner, f, 0)
                go_left = X[rows, fi] <= self.thr[node]
                nxt = np.where(go_left, self.left[node], self.right[node])
                node = np.where(inner, nxt, node)
            out += self.value[node]
        return out / len(self.roots)

    # сериализация
    def to_bytes(self) -> bytes:
        buf = io.BytesIO()
        np.savez_compressed(buf, feat=self.feat, thr=self.thr, left=self.left, right=self.right,
                            value=self.value.astype(np.float16), roots=self.roots,
                            n_classes=np.int32(self.n_classes))
        return buf.getvalue()

    @classmethod
    def from_bytes(cls, data: bytes) -> RandomForest:
        z = np.load(io.BytesIO(data))
        m = cls()
        m.feat, m.thr, m.left, m.right = z['feat'], z['thr'], z['left'], z['right']
        m.value, m.roots, m.n_classes = z['value'].astype(np.float32), z['roots'], int(z['n_classes'])
        return m


_MODEL: RandomForest | None = None


def load_model() -> RandomForest:
    """Поставляемая модель (cartalyze/cv_model_data.py, сгенерирован tools/train_cv.py)."""
    global _MODEL
    if _MODEL is None:
        from . import cv_model_data as md
        if tuple(md.FEATURES) != FEATURES or tuple(md.LABELS) != LABELS:
            raise RuntimeError(tr('Параметры модели не соответствуют набору признаков: переобучите tools/train_cv.py'))
        _MODEL = RandomForest.from_bytes(base64.b64decode(md.MODEL_B64))
    return _MODEL


def model_info() -> dict:
    from . import cv_model_data as md
    return dict(md.INFO)


# ---- сборка объектов ---------------------------------------------------------------------------------

def _polygon(comp: np.ndarray, ox: int, oy: int) -> dict | None:
    """GeoJSON Polygon (с дырами) связной области в пиксельных координатах исходного изображения."""
    m8 = np.ascontiguousarray(comp.astype(np.uint8))
    cnts, _ = cv2.findContours(m8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None
    outer = max(cnts, key=cv2.contourArea)
    ring = [[float(px + ox), float(py + oy)] for px, py in outer.reshape(-1, 2)]
    if len(ring) < 3:
        return None
    ring.append(ring[0])
    filled = np.zeros_like(m8)
    cv2.fillPoly(filled, [outer], 1)
    holes_m = (filled.astype(bool) & ~comp).astype(np.uint8)
    rings = [ring]
    if holes_m.any():
        hc, _ = cv2.findContours(holes_m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for h in hc:
            if cv2.contourArea(h) < 4 or len(h) < 3:
                continue
            hr = [[float(px + ox), float(py + oy)] for px, py in h.reshape(-1, 2)]
            hr.append(hr[0])
            rings.append(hr)
    return {'type': 'Polygon', 'coordinates': rings}


def _fill_foreground_holes(mask: np.ndarray, fillable: np.ndarray, share: float = 0.5) -> np.ndarray:
    """Заполнить дыры площадного объекта, если они состоят в основном из переднего плана, не занятого
    другими классами (тёмное ядро здания с ореолом антиалиасинга, подписи и горизонтали внутри
    заливки). Дыры-«бумага» (дворы, острова) сохраняются."""
    inv = (mask == 0).astype(np.uint8)
    n, lab = cv2.connectedComponents(inv, connectivity=4)
    if n <= 2:
        return mask
    border = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
    tot = np.bincount(lab.ravel(), minlength=n)
    fil = np.bincount(lab.ravel(), weights=np.asarray(fillable, bool).ravel().astype(np.float64), minlength=n)
    ok = fil >= share * np.maximum(tot, 1)
    ok[0] = False
    ok[border] = False
    out = mask.copy()
    out[ok[lab] & (inv > 0)] = 1
    return out


TILE = 2048
HALO = 160
TILE_LIMIT = 3000 * 3000


def _classify_into(img: np.ndarray, valid, seg_min: int, mdl: RandomForest, cmap: np.ndarray,
                   pmap: np.ndarray, fg: np.ndarray) -> None:
    """Сегментация и классификация кусков одного изображения/тайла: карта классов (-1 — нет),
    вероятность выбранного класса и маска переднего плана."""
    seg = segment(img, valid, min_pixels=seg_min)
    fg[:] = seg.fg
    if not seg.pieces:
        return
    P = mdl.predict_proba(piece_features(seg))
    ci = P.argmax(1)
    for i, p in enumerate(seg.pieces):
        if ci[i] >= 4:
            continue
        sl = (slice(p.y, p.y + p.mask.shape[0]), slice(p.x, p.x + p.mask.shape[1]))
        better = p.mask & (P[i, ci[i]] > pmap[sl])
        cmap[sl][better] = ci[i]
        pmap[sl][better] = P[i, ci[i]]


def detect(rgb: np.ndarray, classes: list[str] | None = None, min_pixels: int = 20,
           valid: np.ndarray | None = None, model: RandomForest | None = None,
           centerlines: bool = True) -> list[dict]:
    """Распознавание объектов: сегментация → классификация кусков → объединение по классам.

    Возвращает записи в формате semantics.detect_objects (без 'id'); для дорог дополнительно
    'centerline' — GeoJSON MultiLineString осевых линий (скелет Чжана–Суня, упрощённый).
    """
    img = np.asarray(rgb)
    H, W = img.shape[:2]
    wanted = list(classes) if classes else list(LABELS[:4])
    mdl = model or load_model()
    seg_min = max(4, min(int(min_pixels), 12))
    cmap = np.full((H, W), -1, np.int8)
    pmap = np.zeros((H, W), np.float32)
    fg = np.zeros((H, W), bool)
    if H * W <= TILE_LIMIT:
        _classify_into(img, valid, seg_min, mdl, cmap, pmap, fg)
    else:  # большие сканы — тайлы с перекрытием (ядро тайла пишется в общий результат)
        for y0 in range(0, H, TILE):
            for x0 in range(0, W, TILE):
                ya, xa = max(0, y0 - HALO), max(0, x0 - HALO)
                yb, xb = min(H, y0 + TILE + HALO), min(W, x0 + TILE + HALO)
                c = np.full((yb - ya, xb - xa), -1, np.int8)
                pr = np.zeros(c.shape, np.float32)
                f = np.zeros(c.shape, bool)
                _classify_into(img[ya:yb, xa:xb], None if valid is None else np.asarray(valid)[ya:yb, xa:xb],
                               seg_min, mdl, c, pr, f)
                cy, cx = y0 - ya, x0 - xa
                hh, ww = min(TILE, H - y0), min(TILE, W - x0)
                cmap[y0:y0 + hh, x0:x0 + ww] = c[cy:cy + hh, cx:cx + ww]
                pmap[y0:y0 + hh, x0:x0 + ww] = pr[cy:cy + hh, cx:cx + ww]
                fg[y0:y0 + hh, x0:x0 + ww] = f[cy:cy + hh, cx:cx + ww]
    items: list[dict] = []
    k3 = np.ones((3, 3), np.uint8)
    masks: dict[str, np.ndarray] = {}
    probs: dict[str, np.ndarray] = {}
    for ci, cls in enumerate(LABELS[:4]):
        m = cmap == ci
        if m.any():
            masks[cls] = m.astype(np.uint8)
            probs[cls] = np.where(m, pmap, 0).astype(np.float32)
    claimed = np.zeros((H, W), bool)
    for m in masks.values():
        claimed |= m.astype(bool)
    for cls, mask in masks.items():
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k3)
        if cls != 'road':
            mask = _fill_foreground_holes(mask, fg & ~(claimed & ~mask.astype(bool)))
        masks[cls] = mask
    for cls in wanted:
        if cls not in masks:
            continue
        mask, prob = masks[cls], probs[cls]
        if valid is not None:
            mask &= np.asarray(valid, np.uint8)
        n, lab, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        for j in range(1, n):
            x, y, w, h, area = (int(v) for v in stats[j])
            if area < min_pixels:
                continue
            comp = lab[y:y + h, x:x + w] == j
            geom = _polygon(comp, x, y)
            if geom is None:
                continue
            pv = prob[y:y + h, x:x + w][comp]
            pv = pv[pv > 0]
            item = {'class': cls, 'bbox': [x, y, w, h], 'pixels': area,
                    'confidence': round(float(pv.mean()) if len(pv) else 0.0, 4),
                    'geometry': geom, 'method': METHOD}
            if cls == 'road' and centerlines:
                sk = zhang_suen(comp, max_iter=200)
                lines = skeleton_polylines(sk, min_length=3, epsilon=1.0)
                lines = [[[px + x, py + y] for px, py in ln] for ln in lines if len(ln) >= 2]
                if lines:
                    item['centerline'] = {'type': 'MultiLineString', 'coordinates': lines}
            items.append(item)
    return items
