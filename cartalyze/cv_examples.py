"""Обучение распознавания на примерах пользователя (метод ``cv-examples``).

Пользователь отмечает на своей карте несколько точек каждого класса (здание, дорога, вода, лес) и
точки «прочее» — то, что объектом НЕ является (горизонтали, подписи, сетка, значки). Каждая точка
указывает кусок сегментации этой карты; по признакам этих кусков обучается случайный лес
(:class:`cartalyze.cv_classify.RandomForest`). Опционально добавляются куски поставляемого обучающего
набора (синтетика) — как фон; примеры пользователя имеют больший вес.

Это классическое машинное обучение с учителем (как «обучающие выборки» в ГИС), не нейросеть.
Качество зависит от числа и разнообразия примеров; оценка — Tests/cv/eval_examples.py.
"""
from __future__ import annotations

import numpy as np

from .cv_classify import LABELS, RandomForest, piece_features
from .cv_segment import Segmentation, segment
from .i18n import tr

CLASSES = LABELS                      # building, road, water, forest, other
SEARCH_RADIUS = 4                     # пикс.: точка рядом с куском (тонкие линии) считается попавшей


def piece_index_map(seg: Segmentation) -> np.ndarray:
    """Карта H×W номеров кусков (-1 — нет куска); при перекрытии — меньший кусок (точнее)."""
    H, W = seg.shape
    idx = np.full((H, W), -1, np.int32)
    order = sorted(range(len(seg.pieces)), key=lambda i: -seg.pieces[i].pixels)
    for i in order:
        p = seg.pieces[i]
        sl = (slice(p.y, p.y + p.mask.shape[0]), slice(p.x, p.x + p.mask.shape[1]))
        idx[sl][p.mask] = i
    return idx


def pick_pieces(seg: Segmentation, points, radius: int = SEARCH_RADIUS) -> list[tuple[int, int]]:
    """[(номер куска, класс)] для точек [(x, y, класс)]; точки без куска рядом пропускаются, дубли — нет."""
    idx = piece_index_map(seg)
    H, W = idx.shape
    out: dict[int, int] = {}
    for x, y, cls in points:
        if cls not in CLASSES:
            raise ValueError(tr('Класс примера: {classes}', classes=CLASSES))
        xi, yi = int(round(x)), int(round(y))
        if not (0 <= xi < W and 0 <= yi < H):
            continue
        i = int(idx[yi, xi])
        if i < 0:
            y0, y1 = max(0, yi - radius), min(H, yi + radius + 1)
            x0, x1 = max(0, xi - radius), min(W, xi + radius + 1)
            win = idx[y0:y1, x0:x1]
            ys, xs = np.nonzero(win >= 0)
            if not len(ys):
                continue
            d = (ys + y0 - yi) ** 2 + (xs + x0 - xi) ** 2
            j = int(np.argmin(d))
            i = int(win[ys[j], xs[j]])
        out[i] = CLASSES.index(cls)
    return sorted(out.items())


def example_data(rgb: np.ndarray, points, valid=None, min_pixels: int = 12):
    """Признаки и метки кусков, на которые указывают точки примеров."""
    seg = segment(rgb, valid, min_pixels=min_pixels)
    picked = pick_pieces(seg, points)
    if not picked:
        return np.zeros((0, 0), np.float32), np.zeros(0, np.int64)
    F = piece_features(seg)
    ids = [i for i, _ in picked]
    return F[ids].astype(np.float32), np.array([c for _, c in picked], np.int64)


def train(X: np.ndarray, y: np.ndarray, background: tuple[np.ndarray, np.ndarray] | None = None,
          weight: int = 20, trees: int = 30, seed: int = 17) -> RandomForest:
    """Лес по примерам пользователя (+ фон обучающего набора; примеры повторяются ``weight`` раз)."""
    if len(y) == 0:
        raise ValueError(tr('Нет примеров: отметьте на карте хотя бы по одному объекту каждого класса'))
    present = sorted(set(int(v) for v in y))
    if len(present) < 2:
        raise ValueError(tr('Нужны примеры хотя бы двух классов (например, «дорога» и «прочее»)'))
    Xs, ys = [np.repeat(X, weight, axis=0)], [np.repeat(y, weight)]
    if background is not None and len(background[1]):
        Xs.append(background[0])
        ys.append(background[1])
    Xa, ya = np.vstack(Xs).astype(np.float32), np.concatenate(ys)
    rf = RandomForest(n_trees=trees, max_depth=12, min_leaf=2, seed=seed)
    return rf.fit(Xa, ya, len(LABELS))


REVIEWED = ('accepted', 'edited', 'added', 'merged', 'split')


def examples_from_objects(objects: list[dict], shape: tuple[int, int], per_object: int = 12,
                          seed: int = 0) -> list[tuple[float, float, str]]:
    """Точки-примеры из проверенных пользователем объектов редактора разметки.

    Принятые/исправленные/добавленные объекты дают примеры своего класса, отклонённые — класса «прочее»
    (это то, что метод ошибочно принял за объект). Непросмотренные предсказания не используются.
    """
    import cv2
    rng = np.random.default_rng(seed)
    H, W = shape
    pts: list[tuple[float, float, str]] = []
    for o in objects:
        st = o.get('status')
        if st == 'rejected':
            cls = 'other'
        elif st in REVIEWED and o.get('class') in CLASSES:
            cls = o['class']
        else:
            continue
        g = o.get('geometry') or {}
        try:
            polys = [g['coordinates']] if g['type'] == 'Polygon' else g['coordinates']
        except (KeyError, TypeError):
            continue
        m = np.zeros((H, W), np.uint8)
        for pl in polys:
            if pl:
                cv2.fillPoly(m, [np.round(np.asarray(pl[0], float)).astype(np.int32)], 1)
                for hole in pl[1:]:
                    cv2.fillPoly(m, [np.round(np.asarray(hole, float)).astype(np.int32)], 0)
        ys, xs = np.nonzero(m)
        if not len(ys):
            continue
        for j in rng.choice(len(ys), min(per_object, len(ys)), replace=False):
            pts.append((float(xs[j]), float(ys[j]), cls))
    return pts


_BACKGROUND: tuple[np.ndarray, np.ndarray] | None = None


def background(n: int = 8000, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """Фон обучения: куски синтетических обучающих карт (cv_synth, seeds 0, 1, …), как в tools/train_cv.py; кэш."""
    global _BACKGROUND
    if _BACKGROUND is None:
        from .cv_classify import piece_labels
        from .cv_synth import make_training_map
        Xs, ys = [], []
        total, s = 0, 0
        while total < n and s < 200:
            d = make_training_map(s)
            seg = segment(d['image'], min_pixels=12)
            Xs.append(piece_features(seg))
            ys.append(piece_labels(seg, d['truth']))
            total += len(ys[-1])
            s += 1
        X, y = np.vstack(Xs), np.concatenate(ys)
        if len(y) > n:
            sel = np.random.default_rng(seed).choice(len(y), n, replace=False)
            X, y = X[sel], y[sel]
        _BACKGROUND = (X.astype(np.float32), y.astype(np.int64))
    return _BACKGROUND
