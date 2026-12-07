"""Paired manual-registration benchmark; no fallback between engines."""
import argparse
import json
import time
from pathlib import Path

import numpy as np

from .demo import make_pair
from .engines import NativeEngine, QGISEngine


def benchmark(reference, moving, source, target, validation=None, threshold=20, repeats=3, truth=None):
    if not isinstance(repeats, int) or repeats < 1:
        raise ValueError('repeats must be a positive integer')
    a, b = np.asarray(reference), np.asarray(moving)
    for image in (a, b):
        if image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8 or not image.size:
            raise ValueError('Expected nonempty RGB uint8 images')
    if not np.isfinite(threshold) or threshold < 0:
        raise ValueError('Invalid threshold')
    if truth is not None:
        expected, valid = (np.asarray(x, dtype=bool) for x in truth)
        if expected.shape != a.shape[:2] or valid.shape != a.shape[:2] or not valid.any():
            raise ValueError("Invalid ground truth")
    report = {'threshold': threshold, 'repeats': repeats, 'reference_shape': list(a.shape), 'moving_shape': list(b.shape), 'engines': {}, 'comparison': None}
    outputs = {}
    for name, factory in [('native', NativeEngine), ('qgis', QGISEngine)]:
        try:
            engine = factory()
        except RuntimeError as exc:
            report['engines'][name] = {'status': 'unavailable', 'reason': str(exc)}
            continue
        times = []
        try:
            for _ in range(repeats):
                start = time.perf_counter()
                result = engine.analyze(a.copy(), b.copy(), source, target, validation=validation, threshold=threshold)
                times.append(time.perf_counter() - start)
            outputs[name] = result
            report['engines'][name] = {'status': 'ok', 'wall_seconds': times, 'median_seconds': float(np.median(times)), 'fit_rmse_px': result.fit_rmse_px, 'validation_rmse_px': result.validation_rmse_px, 'matrix': result.matrix.tolist(), 'overlap_pixels': int(result.overlap.sum()), 'changed_pixels': int(result.changes.sum())}
            if truth is not None:
                domain = valid & result.overlap
                pred = result.changes & domain
                actual = expected & domain
                union = pred | actual
                report['engines'][name]['ground_truth'] = {
                    'evaluated_pixels': int(domain.sum()),
                    'coverage': float(domain.sum()/valid.sum()),
                    'iou': float((pred & actual).sum()/union.sum()) if union.any() else None,
                    'false_positive_pixels': int((pred & ~actual).sum()),
                    'false_negative_pixels': int((actual & ~pred).sum())}
        except Exception as exc:
            report['engines'][name] = {'status': 'error', 'reason': str(exc), 'completed_runs': len(times)}
    if len(outputs) == 2:
        n, q = outputs['native'], outputs['qgis']
        common = n.overlap & q.overlap
        union = (n.changes | q.changes) & common
        intersection = (n.changes & q.changes) & common
        report['comparison'] = {'common_overlap_pixels': int(common.sum()), 'overlap_disagreement_pixels': int(np.count_nonzero(n.overlap != q.overlap)), 'change_mask_iou': float(intersection.sum()/union.sum()) if union.any() else None, 'registered_mae': float(np.abs(n.registered.astype(float)-q.registered.astype(float))[common].mean()) if common.any() else None}
    return report


def run(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repeats', type=int, default=3)
    p.add_argument('--threshold', type=float, default=20)
    p.add_argument('--output', default='benchmark.json')
    args = p.parse_args(argv)
    report = benchmark(*make_pair(), threshold=args.threshold, repeats=args.repeats)
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return report

if __name__ == '__main__':
    run()
