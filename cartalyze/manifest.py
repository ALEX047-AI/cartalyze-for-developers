"""Воспроизводимый исследовательский эксперимент по manifest (CT-09, CT-18, CT-32, E2E-09).

Manifest (JSON) фиксирует ДО запуска: хеши входов, seed, методы, параметры, число повторов, эталон и допуски.
При сохранении manifest «замораживается»: вычисляется SHA-256 его содержимого (``frozen_sha256``). Любое
изменение (в том числе допусков) после фиксации обнаруживается при запуске и приводит к ошибке; изменить
допуски через ``update_tolerances`` можно только пока нет ни одного запуска.

Все методы запускаются на одних и тех же входах. Без эталонной маски точность (IoU, F1, …) не выводится —
только число изменённых пикселей, покрытие и время. Пиковый RSS — пик процесса (psutil), а не отдельного метода.
"""
from __future__ import annotations

import csv
import hashlib
import json
import time
from pathlib import Path

import numpy as np

from .contracts import environment_info, new_id, now_iso
from .i18n import tr

FORMAT = 'cartalyze-experiment'
VERSION = 1
DEFAULT_TOLERANCES = {'iou_abs': 1e-9, 'changed_pixels_rel': 0.0, 'fit_rmse_abs_px': 1e-6}


class ManifestError(ValueError):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _content_hash(m: dict) -> str:
    body = {k: v for k, v in m.items() if k not in ('frozen_sha256', 'frozen_at')}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def available_methods() -> list[str]:
    from .analysis import METHODS
    return list(METHODS)


def hardware_info() -> dict:
    info = environment_info()
    try:
        import psutil
        info['ram_total_bytes'] = int(psutil.virtual_memory().total)
    except Exception:  # noqa: BLE001
        pass
    return info


def peak_rss_bytes() -> int | None:
    try:
        import psutil
        mi = psutil.Process().memory_info()
        return int(getattr(mi, 'peak_wset', 0) or getattr(mi, 'rss', 0))
    except Exception:  # noqa: BLE001
        try:
            import resource
            return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024
        except Exception:  # noqa: BLE001
            return None


def write_synthetic_inputs(folder: str | Path, case: str = 'translation', seed: int = 42) -> dict:
    """Записать синтетический случай cartalyze.experiments.make_case в PNG/JSON (СИНТЕТИКА, не реальные карты)."""
    import cv2

    from .experiments import make_case
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    ref, mov, src, dst, (vsrc, vdst), (truth, valid) = make_case(case, seed)
    paths = {}
    for name, arr in (('reference', ref), ('moving', mov)):
        p = folder / f'{name}.png'
        cv2.imwrite(str(p), arr[:, :, ::-1])
        paths[name] = p
    for name, arr in (('truth', truth), ('domain', valid)):
        p = folder / f'{name}.png'
        cv2.imwrite(str(p), arr.astype(np.uint8) * 255)
        paths[name] = p
    points = {'source': np.asarray(src).tolist(), 'target': np.asarray(dst).tolist(),
              'validation_source': np.asarray(vsrc).tolist(), 'validation_target': np.asarray(vdst).tolist()}
    return {'paths': paths, 'points': points, 'synthetic': True, 'case': case, 'seed': seed}


def create_manifest(name: str, reference: str | Path, moving: str | Path, base: str | Path, *,
                    truth: str | Path | None = None, domain: str | Path | None = None,
                    points: dict | None = None, methods: list[str] | None = None, params: dict | None = None,
                    repeats: int = 2, seed: int = 17, tolerances: dict | None = None,
                    data_kind: str = 'synthetic', notes: str = '') -> dict:
    """Описание эксперимента; пути хранятся относительно каталога manifest ``base``."""
    base = Path(base).resolve()
    all_methods = available_methods()
    methods = list(methods or all_methods)
    bad = [m for m in methods if m not in all_methods]
    if bad:
        raise ManifestError(tr('Неизвестные методы: {bad}', bad=bad))
    if repeats < 1 or repeats > 100:
        raise ManifestError('repeats: 1..100')
    if data_kind not in ('synthetic', 'real'):
        raise ManifestError("data_kind: 'synthetic' | 'real'")
    inputs = {}
    for key, p in (('reference', reference), ('moving', moving), ('truth', truth), ('domain', domain)):
        if p is None:
            continue
        p = Path(p).resolve()
        if not p.is_file():
            raise ManifestError(tr('Вход не найден: {name}', name=p.name))
        try:
            rel = p.relative_to(base).as_posix()
        except ValueError:
            rel = str(p)
        inputs[key] = {'path': rel, 'sha256': _sha256(p), 'size': p.stat().st_size}
    tol = dict(DEFAULT_TOLERANCES)
    tol.update(tolerances or {})
    return {'format': FORMAT, 'version': VERSION, 'id': new_id('exp-'), 'name': name, 'created': now_iso(),
            'data_kind': data_kind, 'notes': notes, 'seed': int(seed), 'repeats': int(repeats),
            'methods': methods, 'params': dict(params or {}), 'inputs': inputs, 'points': points or {},
            'tolerances': tol, 'environment': hardware_info()}


def save_manifest(manifest: dict, path: str | Path) -> Path:
    """Зафиксировать (заморозить) и записать manifest."""
    m = dict(manifest)
    m['frozen_at'] = now_iso()
    m['frozen_sha256'] = _content_hash(m)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(p)
    return p


def load_manifest(path: str | Path) -> dict:
    p = Path(path)
    try:
        m = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ManifestError(tr('Manifest не читается: {exc}', exc=exc)) from exc
    if m.get('format') != FORMAT:
        raise ManifestError(tr('Файл не является manifest эксперимента Cartalyze'))
    if not m.get('frozen_sha256'):
        raise ManifestError(tr('Manifest не зафиксирован'))
    if _content_hash(m) != m['frozen_sha256']:
        raise ManifestError(tr('Manifest изменён после фиксации (параметры или допуски); запуск запрещён'))
    return m


def _runs_dir(path: Path) -> Path:
    return path.parent / 'runs'


def update_tolerances(path: str | Path, tolerances: dict) -> Path:
    """Изменить допуски можно только до первого запуска."""
    p = Path(path)
    m = load_manifest(p)
    if _runs_dir(p).is_dir() and any(_runs_dir(p).iterdir()):
        raise ManifestError(tr('Допуски нельзя менять после запуска эксперимента'))
    m['tolerances'] = {**m['tolerances'], **tolerances}
    return save_manifest(m, p)


def _read_mask(path: Path) -> np.ndarray:
    import cv2
    arr = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if arr is None:
        raise ManifestError(tr('Маска не читается: {name}', name=path.name))
    return arr > 127


def _read_rgb(path: Path) -> np.ndarray:
    from .io_raster import load_raster, to_rgb_u8
    return to_rgb_u8(load_raster(path))


def run_manifest(path: str | Path, cancel=None, progress=None) -> dict:
    """Выполнить все методы × повторы; каждый запуск сохраняется в ``runs/<run_id>/``."""
    import cv2

    from .analysis import AnalysisParams, nodata_kwargs, run_analysis
    from .metrics import mask_metrics
    p = Path(path).resolve()
    m = load_manifest(p)
    base = p.parent
    files = {}
    for key, rec in m['inputs'].items():
        f = Path(rec['path'])
        f = f if f.is_absolute() else base / f
        if not f.is_file():
            raise ManifestError(tr('Вход {key} отсутствует: {name}', key=key, name=f.name))
        if _sha256(f) != rec['sha256']:
            raise ManifestError(tr('Хеш входа {key} не совпадает с manifest', key=key))
        files[key] = f
    from .io_raster import load_raster, to_rgb_u8
    ref_data, mov_data = load_raster(files['reference']), load_raster(files['moving'])
    ref, mov = to_rgb_u8(ref_data), to_rgb_u8(mov_data)
    truth = _read_mask(files['truth']) if 'truth' in files else None
    domain = _read_mask(files['domain']) if 'domain' in files else None
    pts = m.get('points') or {}
    src, dst = pts.get('source'), pts.get('target')
    validation = None
    if pts.get('validation_source') and pts.get('validation_target'):
        validation = (np.asarray(pts['validation_source'], float), np.asarray(pts['validation_target'], float))
    run_id = time.strftime('%Y%m%d-%H%M%S-') + new_id()[:4]
    out = _runs_dir(p) / run_id
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    total = len(m['methods']) * m['repeats']
    k = 0
    for method in m['methods']:
        for rep in range(m['repeats']):
            if cancel is not None:
                cancel.check()
            params = AnalysisParams.from_dict({**m['params'], 'method': method, 'seed': m['seed']})
            t0 = time.perf_counter()
            res = run_analysis(ref, mov, params,
                               np.asarray(src, float) if src is not None else None,
                               np.asarray(dst, float) if dst is not None else None,
                               validation=validation, **nodata_kwargs(params, ref_data, mov_data))
            dt = time.perf_counter() - t0
            row = {'method': method, 'repeat': rep, 'seed': m['seed'], 'wall_seconds': dt,
                   'changed_pixels': res.statistics['changed_pixels'],
                   'coverage': res.statistics['overlap_pixels'] / res.overlap.size,
                   'fit_rmse_px': res.fit_rmse_px, 'holdout_rmse_px': res.validation_rmse_px,
                   'changes_sha256': res.metadata['changes_sha256'], 'peak_rss_bytes': peak_rss_bytes(),
                   'python_peak_allocated_bytes': res.statistics.get('python_peak_allocated_bytes')}
            if truth is not None:
                dom = res.overlap if domain is None else (res.overlap & domain)
                mm = mask_metrics(res.changes, truth, dom)
                row.update({k2: mm[k2] for k2 in ('iou', 'dice', 'precision', 'recall', 'f1', 'mae', 'fp', 'fn', 'tp')})
            rows.append(row)
            if rep == 0:
                cv2.imwrite(str(out / f'{method}_changes.png'), res.changes.astype(np.uint8) * 255)
            k += 1
            if progress is not None:
                progress(k / total, f'{method} #{rep + 1}')
    result = {'manifest_id': m['id'], 'manifest_sha256': m['frozen_sha256'], 'run_id': run_id,
              'finished': now_iso(), 'environment': hardware_info(), 'data_kind': m['data_kind'],
              'has_truth': truth is not None, 'rows': rows,
              'note': (tr('Точность не выводится: эталон отсутствует') if truth is None else
                       tr('Метрики по эталонной маске внутри области перекрытия (и области domain, если задана)'))}
    (out / 'results.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, default=float),
                                      encoding='utf-8')
    _write_csv(out / 'results.csv', rows)
    (out / 'report.md').write_text(report_markdown(m, result), encoding='utf-8')
    result['directory'] = str(out)
    return result


def _write_csv(path: Path, rows: list[dict]) -> None:
    keys = sorted({k for r in rows for k in r}, key=lambda k: (k not in ('method', 'repeat'), k))
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def _fmt(v) -> str:
    if v is None:
        return '—'
    if isinstance(v, float):
        return f'{v:.4f}'
    return str(v)


def report_markdown(m: dict, result: dict) -> str:
    lines = [tr('# Эксперимент «{name}»', name=m["name"]), '',
             tr('- manifest: `{id}`, SHA-256 `{frozen_sha256}` (зафиксирован {when})',
                id=m["id"], frozen_sha256=m["frozen_sha256"], when=m.get("frozen_at")),
             tr('- запуск: `{run_id}`, данные: **{kind}**',
                run_id=result["run_id"], kind=tr('синтетика') if m["data_kind"] == "synthetic" else tr('реальные')),
             tr('- seed {seed}, повторов {repeats}, методы: {methods}',
                seed=m["seed"], repeats=m["repeats"], methods=", ".join(m["methods"])),
             tr('- допуски (до запуска): `{tolerances}`',
                tolerances=json.dumps(m["tolerances"], ensure_ascii=False)),
             tr('- среда: Python {python}, {platform}',
                python=result["environment"].get("python"), platform=result["environment"].get("platform")),
             f'- {result["note"]}', '']
    cols = ['method', 'repeat', 'changed_pixels', 'coverage', 'fit_rmse_px', 'holdout_rmse_px', 'wall_seconds']
    if result['has_truth']:
        cols += ['iou', 'dice', 'precision', 'recall', 'f1', 'mae', 'fp']
    lines.append('| ' + ' | '.join(cols) + ' |')
    lines.append('|' + '---|' * len(cols))
    for r in result['rows']:
        lines.append('| ' + ' | '.join(_fmt(r.get(c)) for c in cols) + ' |')
    lines += ['', tr('Пиковый RSS — пик процесса, а не отдельного метода. Различия пикселей не равны изменениям '
                     'территории.')]
    return '\n'.join(lines) + '\n'


def compare_results(previous: dict, current: dict, tolerances: dict) -> dict:
    """Сравнить два запуска одного manifest по методам и повторам в пределах допусков."""
    prev = {(r['method'], r['repeat']): r for r in previous['rows']}
    checks, ok = [], True
    for r in current['rows']:
        key = (r['method'], r['repeat'])
        p = prev.get(key)
        if p is None:
            checks.append({'method': key[0], 'repeat': key[1], 'ok': False, 'reason': tr('нет в предыдущем запуске')})
            ok = False
            continue
        c = {'method': key[0], 'repeat': key[1], 'same_mask_hash': p['changes_sha256'] == r['changes_sha256']}
        den = max(1, p['changed_pixels'])
        c['changed_pixels_rel_diff'] = abs(r['changed_pixels'] - p['changed_pixels']) / den
        good = c['changed_pixels_rel_diff'] <= tolerances.get('changed_pixels_rel', 0.0)
        if p.get('fit_rmse_px') is not None and r.get('fit_rmse_px') is not None:
            c['fit_rmse_abs_diff'] = abs(p['fit_rmse_px'] - r['fit_rmse_px'])
            good &= c['fit_rmse_abs_diff'] <= tolerances.get('fit_rmse_abs_px', 0.0)
        if p.get('iou') is not None and r.get('iou') is not None:
            c['iou_abs_diff'] = abs(p['iou'] - r['iou'])
            good &= c['iou_abs_diff'] <= tolerances.get('iou_abs', 0.0)
        c['ok'] = bool(good)
        ok &= c['ok']
        checks.append(c)
    return {'ok': bool(ok), 'checks': checks}


def replay(path: str | Path, previous_run: str | Path | None = None) -> dict:
    """Повторить эксперимент из manifest и сравнить с сохранённым запуском (по умолчанию — первым)."""
    p = Path(path).resolve()
    m = load_manifest(p)
    runs = sorted(d for d in _runs_dir(p).iterdir() if (d / 'results.json').is_file()) if _runs_dir(p).is_dir() else []
    if previous_run is None:
        if not runs:
            raise ManifestError(tr('Нет сохранённого запуска для сравнения'))
        prev_dir = runs[0]
    else:
        prev_dir = Path(previous_run)
    previous = json.loads((prev_dir / 'results.json').read_text(encoding='utf-8'))
    if previous.get('manifest_sha256') != m['frozen_sha256']:
        raise ManifestError(tr('Сохранённый запуск относится к другому manifest'))
    current = run_manifest(p)
    cmp = compare_results(previous, current, m['tolerances'])
    out = {'manifest_id': m['id'], 'previous_run': previous['run_id'], 'replay_run': current['run_id'],
           'tolerances': m['tolerances'], **cmp}
    Path(current['directory'], 'replay_check.json').write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                                              encoding='utf-8')
    return out
