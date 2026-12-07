"""Deterministic synthetic manual-registration experiments with independent truth."""
import argparse
import json
from pathlib import Path

import cv2
import numpy as np

from .benchmark import benchmark
from .demo import make_pair

CASES = ('identity', 'translation', 'rotation', 'scale', 'noise', 'partial_overlap')


def make_case(name, seed=42):
    if name not in CASES:
        raise ValueError('Unknown experiment')
    reference, changed, _, _ = make_pair()
    h, w = reference.shape[:2]
    forward = cv2.getRotationMatrix2D((w/2, h/2), 0, 1)
    if name == 'translation':
        forward[:, 2] += [24, -18]
    elif name == 'rotation':
        forward = cv2.getRotationMatrix2D((w/2, h/2), 12, 1)
    elif name == 'scale':
        forward = cv2.getRotationMatrix2D((w/2, h/2), 0, 0.85)
    elif name == 'partial_overlap':
        forward[:, 2] += [140, 65]
    moving = cv2.warpAffine(changed, forward, (w, h))
    if name == 'noise':
        rng = np.random.default_rng(seed)
        moving = np.clip(moving.astype(float) + rng.normal(0, 8, moving.shape), 0, 255).astype(np.uint8)
    # Fit and validation points are distinct, inside both images.
    target = np.array([[30,30],[250,30],[30,180],[250,180]], float)
    check = np.array([[100,80],[180,120],[210,160]], float)
    project = lambda pts: pts @ forward[:, :2].T + forward[:, 2]
    # Exclude resampling boundaries from the truth evaluation domain.
    support = cv2.warpAffine(np.ones((h,w), np.uint8), forward, (w,h))
    valid = cv2.warpAffine(support, cv2.invertAffineTransform(forward), (w,h), flags=cv2.INTER_NEAREST)
    valid = cv2.erode(valid, np.ones((5,5), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0).astype(bool)
    truth = np.any(reference != changed, axis=2)
    return reference, moving, project(target), target, (project(check), check), (truth, valid)


def run(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repeats', type=int, default=3)
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--output', default='results/experiments.json')
    args = p.parse_args(argv)
    reports = {}
    for name in CASES:
        a,b,src,dst,validation,truth = make_case(name,args.seed)
        reports[name] = benchmark(a,b,src,dst,validation=validation,truth=truth,repeats=args.repeats)
    report = {'seed': args.seed, 'registration': 'manual', 'cases': reports}
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    return report

if __name__ == '__main__':
    run()
