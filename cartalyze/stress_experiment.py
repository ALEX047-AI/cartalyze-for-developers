"""Independent synthetic stress cases; fixed parameters, no truth-based tuning."""
import argparse
import json
import platform
import time
from pathlib import Path

import cv2
import numpy as np

from .adaptive import adaptive_mask
from .comparison import difference_mask
from .demo import make_pair
from .engines import NativeEngine
from .interpolation import matched_mask
from .refinement import refined_mask

# angle, scale, noise standard deviation, change type
CASES = {
    'clean': (0, 1, 0, 'normal'),
    'rotation_5': (5, 1, 0, 'normal'),
    'rotation_25': (25, 1, 0, 'normal'),
    'scale_70': (0, .7, 0, 'normal'),
    'scale_120': (0, 1.2, 0, 'normal'),
    'noise_4': (0, 1, 4, 'normal'),
    'noise_12': (0, 1, 12, 'normal'),
    'combined': (17, .8, 8, 'normal'),
    'small': (0, 1, 0, 'small'),
    'weak': (0, 1, 8, 'weak'),
    'unchanged': (0, 1, 8, 'none'),
    'unchanged_combined': (17, .8, 8, 'none'),
}


def make_stress_case(name, seed):
    angle, scale, noise, kind = CASES[name]
    a, changed, _, _ = make_pair()
    if kind != 'normal':
        changed = a.copy()
        if kind == 'small':
            changed[100:102, 220:222] = 30
        elif kind == 'weak':
            changed[75:126, 215:276] = 218
    h, w = a.shape[:2]
    forward = cv2.getRotationMatrix2D((w / 2, h / 2), angle, scale)
    b = cv2.warpAffine(changed, forward, (w, h))
    if noise:
        rng = np.random.default_rng(seed)
        b = np.clip(np.rint(b.astype(float) + rng.normal(0, noise, b.shape)), 0, 255).astype(np.uint8)
    fit = np.array([[180, 110], [300, 110], [180, 210], [300, 210]], float)
    check = np.array([[200, 140], [270, 180], [240, 160]], float)
    def project(points):
        return points @ forward[:, :2].T + forward[:, 2]
    support = cv2.warpAffine(np.ones((h, w), np.float32), forward, (w, h))
    support = cv2.warpAffine(support, cv2.invertAffineTransform(forward), (w, h))
    valid = cv2.erode((support >= 1 - 1e-6).astype(np.uint8), np.ones((5, 5), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0).astype(bool)
    return a, b, project(fit), fit, (project(check), check), np.any(a != changed, axis=2), valid


def score(pred, truth, domain):
    if pred.shape != truth.shape or truth.shape != domain.shape:
        raise ValueError('Mask shapes differ')
    pred, truth = pred.astype(bool) & domain, truth.astype(bool) & domain
    tp = int((pred & truth).sum())
    fp = int((pred & ~truth).sum())
    fn = int((~pred & truth).sum())
    tn = int(domain.sum()) - tp - fp - fn
    return {'tp': tp, 'fp': fp, 'fn': fn, 'tn': tn,
            'iou': tp / (tp + fp + fn) if tp + fp + fn else None,
            'recall': tp / (tp + fn) if tp + fn else None,
            'false_positive_rate': fp / (fp + tn) if fp + tn else None}


def evaluate(seeds=(101, 202, 303), repeats=3):
    if repeats < 1 or not seeds:
        raise ValueError('Positive repeats and at least one seed required')
    rows = []
    for name in CASES:
        for seed in seeds:
            a, b, src, dst, validation, truth, valid = make_stress_case(name, seed)
            r = NativeEngine().analyze(a, b, src, dst, validation=validation)
            domain = valid & r.overlap
            methods = {
                'baseline': lambda: difference_mask(a, r.registered, r.overlap),
                'refined': lambda: refined_mask(a, r.registered, r.overlap),
                'matched': lambda: matched_mask(a, r.registered, r.overlap, r.matrix, b.shape[:2]),
                'adaptive': lambda: adaptive_mask(a, r.registered, r.overlap, r.matrix, b.shape[:2])[0],
            }
            row = {'case': name, 'seed': seed, 'evaluated_pixels': int(domain.sum()), 'rmse': r.validation_rmse_px, 'methods': {}}
            for method, fn in methods.items():
                times = []
                for _ in range(repeats):
                    start = time.perf_counter()
                    mask = fn()
                    times.append(time.perf_counter() - start)
                row['methods'][method] = dict(score(mask, truth, domain), median_seconds=float(np.median(times)))
            rows.append(row)
    return {'python': platform.python_version(), 'platform': platform.platform(), 'numpy': np.__version__, 'opencv': cv2.__version__, 'cases': CASES, 'seeds': list(seeds), 'repeats': repeats, 'rows': rows}


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--output', default='results/stress_p46.json')
    args = parser.parse_args()
    report = evaluate(repeats=args.repeats)
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')


if __name__ == '__main__':
    run()
