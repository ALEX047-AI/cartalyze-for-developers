import argparse
import json
import time
import tracemalloc
from pathlib import Path

import numpy as np
from PIL import Image

from .demo import make_pair
from .engines import NativeEngine, QGISEngine


def run(argv=None):
    p = argparse.ArgumentParser(description='Cartalyze: регистрация и сравнение растров')
    p.add_argument('--reference')
    p.add_argument('--moving')
    p.add_argument('--points', help='JSON: {"source": [[x,y],...], "target": [[x,y],...]}')
    p.add_argument('--demo', action='store_true')
    p.add_argument('--engine', choices=['native','qgis'], default='native')
    p.add_argument('--threshold', type=float, default=20)
    p.add_argument('--output', default='results')
    args = p.parse_args(argv)
    if args.demo:
        ref, moving, src, dst = make_pair()
    else:
        if not all([args.reference,args.moving,args.points]):
            p.error('Нужны --reference, --moving и --points либо --demo')
        ref = np.array(Image.open(args.reference).convert('RGB'))
        moving = np.array(Image.open(args.moving).convert('RGB'))
        data = json.loads(Path(args.points).read_text(encoding='utf-8'))
        src, dst = data['source'], data['target']
    engine = NativeEngine() if args.engine=='native' else QGISEngine()
    tracemalloc.start()
    t0=time.perf_counter()
    output=engine.analyze(ref,moving,src,dst,threshold=args.threshold)
    elapsed=time.perf_counter()-t0
    _, peak=tracemalloc.get_traced_memory()
    tracemalloc.stop()
    folder=Path(args.output);folder.mkdir(parents=True,exist_ok=True)
    Image.fromarray(output.registered).save(folder/'registered.png')
    Image.fromarray((output.changes*255).astype('uint8')).save(folder/'changes.png')
    Image.fromarray((output.overlap*255).astype('uint8')).save(folder/'overlap.png')
    report={'engine':output.engine,'fit_rmse_px':output.fit_rmse_px,'validation_rmse_px':output.validation_rmse_px,'changed_pixels':int(output.changes.sum()),'overlap_pixels':int(output.overlap.sum()),'wall_seconds':elapsed,'python_peak_allocated_bytes':peak,'memory_note':'tracemalloc не измеряет полный RSS процесса','matrix':output.matrix.tolist()}
    (folder/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return report

if __name__=='__main__':
    run()
