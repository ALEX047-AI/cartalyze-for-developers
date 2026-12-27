"""Испытание привязки 2.2 на листах USGS Mesa 1915 и Downey 1927 кодом программы (cartalyze.georeference).

Опорные точки — 4 угла рамки (Research Dataset 1.0); проверочные — эталонные узлы сетки градусов
(tools/georef/ref_nodes_<лист>.json, build_reference.py). Ошибки — метры UTM (NAD27); раздел E — то же
в географических координатах листа (EPSG:4267), ошибки в метрах на местности.
  A. Модели по 4 углам → ошибка на всех узлах (узлы в подгонке не участвуют) и прежняя оценка LOO по углам.
  B. Модели по точкам рамки (углы + засечки) → ошибка на внутренних узлах (только Mesa).
  C. Все точки: LOO для каждой модели и вложенная проверка режима «авто» (выбор модели без проверяемой точки).
  D. Автоматическое уточнение узлов (snap_node) от прогноза по 4 углам: сколько узлов уточнено и расхождение
     с эталоном в пикселях; узлы, которые не уточнены, остаются на проверку человеку.

    python tools/georef/evaluate_graticule.py          # печать и results/georef_graticule_eval.json
"""
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from pyproj import Transformer

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from cartalyze.georeference import (  # noqa: E402
    MODELS,
    PointTransform,
    _norm,
    choose_model,
    graticule_nodes,
    node_directions,
    snap_node,
    solve,
)
from tools.dataset.common import DEFAULT_ROOT  # noqa: E402

Image.MAX_IMAGE_PIXELS = None
R = str(DEFAULT_ROOT) + '/'
HERE = Path(__file__).resolve().parent
UTM = {'mesa_1915': 'EPSG:26712', 'downey_1927': 'EPSG:26711'}


def rms(v):
    v = np.asarray(v, float)
    return float(np.sqrt(np.mean(v ** 2))) if len(v) else None


def err(t, p, q):
    return np.hypot(*(t.pixel_to_xy(p) - q).T)


def main(name):
    d = json.load(open(R + f'annotations/commons_{name}_neatline_gcps.json', encoding='utf-8'))
    cpx = np.array([p['pixel'] for p in d['points']], float)
    cll = np.array([p['lonlat'] for p in d['points']], float)
    ref = json.load(open(HERE / f'ref_nodes_{name}.json', encoding='utf-8'))['points']
    npx = np.array([p['pixel'] for p in ref], float)
    nll = np.array([p['lonlat'] for p in ref], float)
    kinds = np.array([p['kind'] for p in ref])
    tr = Transformer.from_crs('EPSG:4267', UTM[name], always_xy=True)
    cw = np.array(tr.transform(*cll.T)).T
    nw = np.array(tr.transform(*nll.T)).T
    out = {'sheet': name, 'corners': 4, 'nodes': len(ref), 'A': {}, 'B': {}, 'C': {}, 'D': {}}
    old = solve(cpx, cw, UTM[name])
    out['A']['loo_corners_affine'] = old['loo_rmse']
    for m in ('affine', 'projective'):
        e = err(PointTransform.fit(cpx, cw, m), npx, nw)
        out['A'][m] = {'rms': rms(e), 'max': float(e.max()), 'n': len(e)}
    inner = kinds == 'in'
    if inner.any():
        bp, bw = np.r_[cpx, npx[~inner]], np.r_[cw, nw[~inner]]
        for m in MODELS:
            e = err(PointTransform.fit(bp, bw, m), npx[inner], nw[inner])
            out['B'][m] = {'rms': rms(e), 'max': float(e.max()), 'n': int(inner.sum()), 'fit_points': len(bp)}
    P, W = np.r_[cpx, npx], np.r_[cw, nw]
    for m in MODELS:
        s = solve(P, W, UTM[name], m)
        out['C'][m] = {'fit_rms': s['rmse'], 'loo_rms': s['loo_rmse'], 'loo_max': float(np.nanmax(s['loo']))}
    nested, picks = [], []
    for i in range(len(P)):
        k = np.arange(len(P)) != i
        m, _ = choose_model(P[k], W[k])
        picks.append(m)
        nested.append(err(PointTransform.fit(P[k], W[k], m), P[i:i + 1], W[i:i + 1])[0])
    full_pick, scores = choose_model(P, W)
    out['C']['auto'] = {'chosen_all_points': full_pick, 'scores': scores, 'nested_loo_rms': rms(nested),
                        'nested_loo_max': float(np.max(nested)),
                        'picks': {m: picks.count(m) for m in set(picks)}}
    # D
    gray = np.asarray(Image.open(R + d['image']).convert('L'), np.float32)
    refmap = {tuple(np.round(p['lonlat'], 4)): np.array(p['pixel']) for p in ref}
    nodes = graticule_nodes(cpx, cll, 5 / 60)
    snapped = []
    for nd in nodes:
        ex, ey = node_directions(cpx, cll, nd['lonlat'])
        r = snap_node(gray, nd, ex, ey)
        key = tuple(np.round(nd['lonlat'], 4))
        snapped.append({'lonlat': nd['lonlat'], 'kind': nd['kind'], 'snapped': r is not None,
                        'ref': key in refmap,
                        'diff_px': None if (r is None or key not in refmap) else float(np.hypot(*(np.array(r) - refmap[key])))})
    out['D'] = {'nodes_total': len(nodes), 'snapped': sum(s['snapped'] for s in snapped),
                'snapped_with_ref': [s['diff_px'] for s in snapped if s['diff_px'] is not None],
                'snapped_without_ref': sum(1 for s in snapped if s['snapped'] and not s['ref']), 'detail': snapped}
    # E: географические координаты листа
    E = {'loo_corners_affine': solve(cpx, cll, 'EPSG:4267')['metres']['loo_rmse']}
    for m in ('affine', 'projective'):
        e = _norm(PointTransform.fit(cpx, cll, m).pixel_to_xy(npx) - nll, nll[:, 1])
        E[f'A_{m}'] = {'rms': rms(e), 'max': float(e.max())}
    L = np.r_[cll, nll]
    for m in MODELS:
        s = solve(P, L, 'EPSG:4267', m)
        E[f'C_{m}'] = {'loo_rms': s['metres']['loo_rmse'], 'loo_max': float(np.nanmax(s['metres']['loo']))}
    nested = []
    for i in range(len(P)):
        k = np.arange(len(P)) != i
        m, _ = choose_model(P[k], L[k], L[k, 1])
        nested.append(_norm(PointTransform.fit(P[k], L[k], m).pixel_to_xy(P[i:i + 1]) - L[i:i + 1], L[i:i + 1, 1])[0])
    E['C_auto'] = {'chosen_all_points': choose_model(P, L, L[:, 1])[0], 'nested_loo_rms': rms(nested)}
    out['E'] = E
    return out


def show(o):
    print(f"== {o['sheet']}: углов 4, эталонных узлов {o['nodes']}")
    print(f"  прежняя оценка: LOO по 4 углам (аффинная) {o['A']['loo_corners_affine']:.1f} м")
    for m, v in o['A'].items():
        if isinstance(v, dict):
            print(f"  A {m:10s} по 4 углам → узлы: СКО {v['rms']:.1f} м, макс {v['max']:.1f} м (n={v['n']})")
    for m, v in o['B'].items():
        print(f"  B {m:10s} по рамке ({v['fit_points']}) → внутренние: СКО {v['rms']:.1f} м, макс {v['max']:.1f} м (n={v['n']})")
    for m in MODELS:
        v = o['C'][m]
        print(f"  C {m:10s} все точки: подгонка {v['fit_rms']:.1f} м, LOO {v['loo_rms']:.1f} м, макс {v['loo_max']:.1f} м")
    a = o['C']['auto']
    print(f"  C auto: по всем точкам выбрано {a['chosen_all_points']}; вложенная LOO {a['nested_loo_rms']:.1f} м, "
          f"макс {a['nested_loo_max']:.1f} м; выборы {a['picks']}")
    D = o['D']
    print(f"  D уточнение: узлов {D['nodes_total']}, уточнено {D['snapped']}, из них с эталоном "
          f"{len(D['snapped_with_ref'])}: расхождение {np.round(D['snapped_with_ref'], 2).tolist()} пикс; "
          f"уточнено без эталона {D['snapped_without_ref']}")
    E = o['E']
    print(f"  E (EPSG:4267): LOO по 4 углам {E['loo_corners_affine']:.1f} м; по 4 углам → узлы: аффинная "
          f"{E['A_affine']['rms']:.1f} м, проективная {E['A_projective']['rms']:.1f} м; LOO все точки: "
          + ', '.join(f"{m} {E['C_' + m]['loo_rms']:.1f}" for m in MODELS)
          + f" м; авто ({E['C_auto']['chosen_all_points']}) вложенная {E['C_auto']['nested_loo_rms']:.1f} м")


if __name__ == '__main__':
    res = [main(n) for n in (sys.argv[1:] or ['mesa_1915', 'downey_1927'])]
    for o in res:
        show(o)
    (ROOT / 'results').mkdir(exist_ok=True)
    json.dump(res, open(ROOT / 'results' / 'georef_graticule_eval.json', 'w', encoding='utf-8'), ensure_ascii=False,
              indent=1, default=float)
