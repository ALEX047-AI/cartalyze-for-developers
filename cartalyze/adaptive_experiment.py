"""Comparison of baseline, refined, resampling-matched and adaptive masks on identical registered images."""
import argparse
import json
import time
from pathlib import Path

import numpy as np

from .adaptive import adaptive_mask
from .comparison import difference_mask
from .engines import NativeEngine
from .experiments import CASES, make_case
from .interpolation import matched_mask
from .refinement import refined_mask


def evaluate(seed=42, repeats=3):
    if repeats < 1:
        raise ValueError('repeats must be positive')
    report = {'seed': seed, 'repeats': repeats, 'engine': 'native', 'threshold': 20, 'radius': 1, 'min_area': 9, 'cases': {}}
    for name in CASES:
        a,b,s,t,v,(truth,valid) = make_case(name, seed)
        r = NativeEngine().analyze(a,b,s,t,validation=v)
        moving_shape = b.shape[:2]
        domain = valid & r.overlap
        actual = truth & domain
        row = {'evaluated_pixels': int(domain.sum()), 'validation_rmse_px': r.validation_rmse_px}
        for method, fn in [('baseline',difference_mask),('refined',refined_mask),('matched',lambda a,b,o,t: matched_mask(a,b,o,r.matrix, moving_shape, t)), ('adaptive', lambda a,b,o,t: adaptive_mask(a,b,o,r.matrix,moving_shape,t)[0])]:
            times = []
            for _ in range(repeats):
                start = time.perf_counter()
                mask = fn(a,r.registered,r.overlap,20)
                times.append(time.perf_counter()-start)
            pred = mask & domain
            union = pred | actual
            row[method] = {'iou': float((pred & actual).sum()/union.sum()) if union.any() else None, 'fp': int((pred & ~actual).sum()), 'fn': int((actual & ~pred).sum()), 'median_seconds': float(np.median(times))}
        row['adaptive_diagnostics'] = adaptive_mask(a,r.registered,r.overlap,r.matrix,moving_shape,20)[1]
        report['cases'][name] = row
    return report


def run():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--repeats', type=int, default=3)
    p.add_argument('--output', default='results/adaptive.json')
    args = p.parse_args()
    report = evaluate(args.seed,args.repeats)
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf-8')
    print(json.dumps(report,indent=2,allow_nan=False))

if __name__ == '__main__':
    run()
