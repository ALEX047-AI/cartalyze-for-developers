"""Обучение классификатора кусков для метода cv-pipeline (cartalyze/cv_classify.py).

Данные: ТОЛЬКО обучающий генератор cartalyze.cv_synth.make_training_map (seed 0..N-1, пространство
имён TRAIN_NAMESPACE=1). Демонстрационный проект, make_labeled_synthetic, независимый генератор
Tests/cv и реальные карты в обучении НЕ используются.

Запуск из корня репозитория:
    python tools/train_cv.py --maps 400 --seed 20261216
Результат: cartalyze/cv_model_data.py (модель в base64 + метаданные обучения).
Внутренняя проверка: последние 15 % карт обучающего генератора отложены (отчёт печатается; это
не независимая оценка — она в Tests/cv/eval_cv.py).
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _one(seed: int):
    from cartalyze.cv_classify import piece_features, piece_labels
    from cartalyze.cv_segment import segment
    from cartalyze.cv_synth import make_training_map
    d = make_training_map(seed)
    seg = segment(d['image'], min_pixels=12)
    return seed, piece_features(seg), piece_labels(seg, d['truth']), np.array([p.pixels for p in seg.pieces])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--maps', type=int, default=400)
    ap.add_argument('--seed', type=int, default=20261216, help='seed леса (бутстрэп, выбор признаков)')
    ap.add_argument('--trees', type=int, default=40)
    ap.add_argument('--depth', type=int, default=12)
    ap.add_argument('--min-leaf', type=int, default=3)
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--out', default=str(ROOT / 'cartalyze' / 'cv_model_data.py'))
    a = ap.parse_args(argv)
    from cartalyze.cv_classify import FEATURES, LABELS, RandomForest
    t0 = time.time()
    with ProcessPoolExecutor(a.workers) as ex:
        res = sorted(ex.map(_one, range(a.maps)), key=lambda r: r[0])
    n_val = max(1, int(round(0.15 * a.maps)))
    tr, va = res[:-n_val], res[-n_val:]
    X = np.vstack([r[1] for r in tr])
    y = np.concatenate([r[2] for r in tr])
    print(f'данные: {len(tr)} карт, {len(X)} кусков, классы {np.bincount(y, minlength=len(LABELS)).tolist()}, '
          f'{time.time() - t0:.1f} c')
    rf = RandomForest(n_trees=a.trees, max_depth=a.depth, min_leaf=a.min_leaf, seed=a.seed).fit(X, y, len(LABELS))
    print(f'обучение: узлов {len(rf.feat)}, {time.time() - t0:.1f} c')
    Xv = np.vstack([r[1] for r in va])
    yv = np.concatenate([r[2] for r in va])
    wv = np.concatenate([r[3] for r in va]).astype(float)
    pv = rf.predict_proba(Xv).argmax(1)
    acc = float((pv == yv).mean())
    wacc = float(((pv == yv) * wv).sum() / wv.sum())
    per = {}
    for k, name in enumerate(LABELS):
        tp = float(((pv == k) & (yv == k)) @ wv)
        fp = float(((pv == k) & (yv != k)) @ wv)
        fn = float(((pv != k) & (yv == k)) @ wv)
        per[name] = round(2 * tp / max(2 * tp + fp + fn, 1e-9), 4)
    print(f'внутренняя проверка (отложенные карты обучающего генератора): точность кусков {acc:.3f}, '
          f'взвешенная по пикселям {wacc:.3f}, F1 по пикселям кусков {per}')
    blob = rf.to_bytes()
    info = {'trained_on': f'cartalyze.cv_synth.make_training_map seeds 0..{len(tr) - 1}',
            'internal_validation': f'seeds {len(tr)}..{a.maps - 1}: piece acc {acc:.3f}, pixel-weighted {wacc:.3f}',
            'internal_f1': per, 'pieces': int(len(X)), 'forest_seed': a.seed, 'trees': a.trees,
            'max_depth': a.depth, 'min_leaf': a.min_leaf, 'nodes': int(len(rf.feat)),
            'numpy': np.__version__}
    b64 = base64.b64encode(blob).decode('ascii')
    lines = [f'"{b64[i:i + 100]}"' for i in range(0, len(b64), 100)]
    src = ('"""СГЕНЕРИРОВАНО tools/train_cv.py — не редактировать вручную.\n\n'
           'Параметры случайного леса метода cv-pipeline (np.savez_compressed, base64).\n"""\n'
           f'FEATURES = {tuple(FEATURES)!r}\nLABELS = {tuple(LABELS)!r}\n'
           f'INFO = {json.dumps(info, ensure_ascii=False)}\n'
           'MODEL_B64 = (\n    ' + '\n    '.join(lines) + '\n)\n')
    Path(a.out).write_text(src, 'utf-8')
    print(f'записано {a.out}: {len(blob) / 1024:.0f} КБ модели, {len(src) / 1024:.0f} КБ исходника')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
