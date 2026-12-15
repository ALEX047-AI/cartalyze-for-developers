"""CT-05/CT-13 (§9 ТЗ): сравнение методов поиска изменений на СИНТЕТИЧЕСКИХ картах с эталонными масками.

Все данные синтетические (генератор ниже); реальные исторические карты не используются.
Пороги и параметры зафиксированы в FIXED до измерения и не подбираются по результатам.
Разработка метода robust велась на seed=DEV_SEEDS; итоговые цифры считаются на отдельных EVAL_SEEDS.

Запуск: python tools/bench_change.py [--out C:/Engineering/Cartalyze/Tests/change_bench]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cartalyze.adaptive import adaptive_mask  # noqa: E402
from cartalyze.change2 import robust_change  # noqa: E402
from cartalyze.comparison import difference_mask  # noqa: E402
from cartalyze.interpolation import matched_mask  # noqa: E402
from cartalyze.metrics import mask_metrics  # noqa: E402
from cartalyze.refinement import refined_mask  # noqa: E402

FIXED = {'threshold': 20.0, 'radius': 1, 'min_area': 9}      # = значения по умолчанию AnalysisParams
METHODS = ('baseline', 'refined', 'matched', 'adaptive', 'robust')
DEV_SEEDS = (0, 1)
EVAL_SEEDS = (101, 202, 303)
SCENARIOS = ('no_change', 'small_changes', 'low_contrast', 'noise_no_change', 'noise_changes',
             'brightness_contrast', 'channel_permutation', 'symbology', 'subpixel_shift')
H, W = 360, 480


def _hatch(img, x0, y0, x1, y1, color, step=6):
    for k in range(-(y1 - y0), x1 - x0, step):
        cv2.line(img, (x0 + k, y0), (x0 + k + (y1 - y0), y1), color, 1)


def base_map(rng: np.random.Generator) -> tuple[np.ndarray, dict]:
    """Синтетическая «топографическая» карта: фон, вода, лес (штриховка), дороги, здания, подписи."""
    img = np.full((H, W, 3), (242, 238, 228), np.uint8)
    wx = int(rng.integers(20, 120))
    cv2.ellipse(img, (wx + 60, 280), (80, 45), 0, 0, 360, (150, 190, 225), -1)        # вода
    fx, fy = int(rng.integers(260, 330)), int(rng.integers(20, 60))
    forest = (fx, fy, fx + 120, fy + 90)
    cv2.rectangle(img, forest[:2], forest[2:], (205, 228, 200), -1)
    _hatch(img, *forest, (90, 140, 90))                                                 # штриховка леса
    for _ in range(3):                                                                  # дороги
        y = int(rng.integers(40, 330))
        cv2.line(img, (0, y), (W - 1, y + int(rng.integers(-30, 30))), (120, 120, 120), 5)
    for _ in range(int(rng.integers(12, 18))):                                          # здания
        x, y = int(rng.integers(10, W - 40)), int(rng.integers(10, H - 40))
        s = int(rng.integers(10, 22))
        cv2.rectangle(img, (x, y), (x + s, y + s), (150, 110, 95), -1)
    cv2.putText(img, 'Река', (wx + 30, 285), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (40, 70, 140), 1, cv2.LINE_AA)
    return img, {'forest': forest}


def _changes(img, rng, n=4, size=(10, 24), contrast=None):
    """Добавить n новых «зданий»; вернуть изменённую копию и эталонную маску."""
    out = img.copy()
    truth = np.zeros(img.shape[:2], bool)
    for _ in range(n):
        x, y = int(rng.integers(20, W - 50)), int(rng.integers(20, H - 50))
        s = int(rng.integers(*size))
        if contrast is None:
            color = (60, 60, 160)
        else:
            local = img[y:y + s, x:x + s].reshape(-1, 3).mean(axis=0)
            color = tuple(int(np.clip(v - contrast, 0, 255)) for v in local)
        cv2.rectangle(out, (x, y), (x + s - 1, y + s - 1), color, -1)
        m = np.zeros_like(truth)
        m[y:y + s, x:x + s] = True
        truth |= m & (np.abs(out.astype(int) - img.astype(int)).max(axis=2) > 0)
    return out, truth


def scenario(name: str, seed: int):
    """-> reference, registered, overlap, matrix, moving_shape, truth (все синтетические)."""
    rng = np.random.default_rng(seed)
    ref, info = base_map(rng)
    ident = np.array([[1, 0, 0], [0, 1, 0]], float)
    ov = np.ones((H, W), bool)
    truth = np.zeros((H, W), bool)
    mov = ref.copy()
    if name == 'no_change':
        pass
    elif name == 'small_changes':
        mov, truth = _changes(ref, rng, n=5, size=(5, 9))
    elif name == 'low_contrast':
        mov, truth = _changes(ref, rng, n=4, contrast=35)
    elif name == 'noise_no_change':
        mov = np.clip(ref + rng.normal(0, 8, ref.shape), 0, 255).astype(np.uint8)
    elif name == 'noise_changes':
        mov, truth = _changes(ref, rng)
        mov = np.clip(mov + rng.normal(0, 8, ref.shape), 0, 255).astype(np.uint8)
    elif name == 'brightness_contrast':
        mov, truth = _changes(ref, rng)
        mov = np.clip(0.8 * mov.astype(float) + 35, 0, 255).astype(np.uint8)
    elif name == 'channel_permutation':
        mov, truth = _changes(ref, rng)
        mov = np.ascontiguousarray(mov[..., ::-1])
    elif name == 'symbology':
        # Другие условные знаки: лес без штриховки (сплошная заливка близкой яркости), иной шрифт подписи.
        mov, truth = _changes(ref, rng)
        x0, y0, x1, y1 = info['forest']
        cv2.rectangle(mov, (x0, y0), (x1, y1), (185, 215, 180), -1)
        cv2.putText(mov, 'Река', (30, 30), cv2.FONT_HERSHEY_COMPLEX_SMALL, 0.6, (40, 70, 140), 1, cv2.LINE_AA)
        cv2.putText(ref, 'Река', (30, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (40, 70, 140), 1, cv2.LINE_AA)
    elif name == 'subpixel_shift':
        changed, truth = _changes(ref, rng)
        shift = np.array([[1, 0, 0.5], [0, 1, 0.5]], float)
        moving = cv2.warpAffine(changed, shift, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        inv = cv2.invertAffineTransform(shift)
        reg = cv2.warpAffine(moving, inv, (W, H), flags=cv2.INTER_LINEAR)
        ov = cv2.warpAffine(np.ones((H, W), np.uint8), inv, (W, H), flags=cv2.INTER_NEAREST) > 0
        return ref, reg, ov, inv, (H, W), truth & ov
    else:
        raise ValueError(name)
    return ref, mov, ov, ident, (H, W), truth


def run_method(method, ref, reg, ov, matrix, mshape):
    t, r, a = FIXED['threshold'], FIXED['radius'], FIXED['min_area']
    if method == 'baseline':
        return difference_mask(ref, reg, ov, t)
    if method == 'refined':
        return refined_mask(ref, reg, ov, t, r, a)
    if method == 'matched':
        return matched_mask(ref, reg, ov, matrix, mshape, t)
    if method == 'adaptive':
        return adaptive_mask(ref, reg, ov, matrix, mshape, t)[0]
    if method == 'robust':
        return robust_change(ref, reg, ov, t, r, a, with_polygons=False).mask
    raise ValueError(method)


def evaluate(seeds=EVAL_SEEDS) -> dict:
    rows = []
    for name in SCENARIOS:
        for seed in seeds:
            ref, reg, ov, m, shape, truth = scenario(name, seed)
            negatives = int((ov & ~truth).sum())
            for method in METHODS:
                t0 = time.perf_counter()
                pred = run_method(method, ref, reg, ov, m, shape) & ov
                mm = mask_metrics(pred, truth, ov)
                rows.append({'scenario': name, 'seed': seed, 'method': method,
                             'truth_pixels': int(truth.sum()), 'predicted_pixels': int(pred.sum()),
                             'iou': mm['iou'], 'dice': mm['dice'], 'precision': mm['precision'],
                             'recall': mm['recall'], 'f1': mm['f1'], 'fp': mm['fp'],
                             'fp_rate': mm['fp'] / negatives if negatives else None,
                             'seconds': time.perf_counter() - t0})
    return {'synthetic': True, 'fixed_params': FIXED, 'seeds': list(seeds), 'rows': rows,
            'summary': summarize(rows)}


def _mean(vals):
    vals = [v for v in vals if v is not None]
    return float(np.mean(vals)) if vals else None


def summarize(rows) -> dict:
    out = {}
    for name in SCENARIOS:
        out[name] = {}
        for method in METHODS:
            sel = [r for r in rows if r['scenario'] == name and r['method'] == method]
            out[name][method] = {k: _mean([r[k] for r in sel]) for k in ('iou', 'f1', 'precision', 'recall', 'fp_rate')}
    return out


def to_markdown(rep: dict) -> str:
    lines = ['# CT-05 / CT-13 — сравнение методов поиска изменений (СИНТЕТИКА)', '',
             f"Параметры фиксированы до измерения: {rep['fixed_params']}; seeds оценки: {rep['seeds']}.",
             'Средние по seeds. IoU/F1 при пустом эталоне не определены (—); для таких сценариев смотрите FP-rate.', '',
             '| Сценарий | Метод | IoU | F1 | Precision | Recall | FP-rate |', '|---|---|---|---|---|---|---|']

    def f(v, pct=False):
        if v is None:
            return '—'
        return f'{v * 100:.2f} %' if pct else f'{v:.3f}'
    for name, methods in rep['summary'].items():
        for method, m in methods.items():
            lines.append(f"| {name} | {method} | {f(m['iou'])} | {f(m['f1'])} | {f(m['precision'])} | "
                         f"{f(m['recall'])} | {f(m['fp_rate'], True)} |")
    lines += ['', 'Ограничения: данные синтетические; генератор и сценарии известны разработчику метода robust',
              '(разработка на отдельных seeds, оценка — на других). Реальная точность на исторических картах не измерена.']
    return '\n'.join(lines) + '\n'


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default='C:/Engineering/Cartalyze/Tests/change_bench')
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rep = evaluate()
    (out / 'change_bench.json').write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding='utf-8')
    (out / 'change_bench.md').write_text(to_markdown(rep), encoding='utf-8')
    print(to_markdown(rep))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
