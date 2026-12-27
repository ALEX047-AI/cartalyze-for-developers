"""Обнаружение QGIS и выполнение QGIS/GDAL backend в отдельном процессе.

QGIS — независимый дополнительный движок. Его Python (обычно 3.12 в QGIS 3.40/4.x) несовместим с Python
приложения, поэтому вычисление выполняется отдельным процессом интерпретатора QGIS: вход и выход передаются
через NPZ/JSON во временном каталоге. Native никогда не подставляется вместо QGIS: при отсутствии QGIS
возвращается статус ``unavailable`` с причиной, а сравнение CT-35 — ``BLOCKED``.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .i18n import language, tr

PACKAGE_ROOT = Path(__file__).resolve().parent.parent      # каталог, содержащий пакет cartalyze
PROBE = ('import sys, json\n'
         'out = {"python": sys.version.split()[0]}\n'
         'try:\n'
         '    from qgis.core import Qgis; out["qgis"] = Qgis.version()\n'
         'except Exception as e: out["qgis_error"] = repr(e)\n'
         'try:\n'
         '    from osgeo import gdal; out["gdal"] = gdal.__version__\n'
         'except Exception as e: out["gdal_error"] = repr(e)\n'
         'try:\n'
         '    import numpy; out["numpy"] = numpy.__version__\n'
         'except Exception as e: out["numpy_error"] = repr(e)\n'
         'print("CARTALYZE_PROBE " + json.dumps(out))\n')

WORKER = '''import json, sys
from pathlib import Path
work = Path(sys.argv[1]); sys.path.insert(0, sys.argv[2])
import numpy as np
from osgeo import gdal
from cartalyze.qgis_backend import analyze_gdal
from cartalyze import i18n; i18n.set_language(sys.argv[3])
d = np.load(work / "input.npz")
val = (d["vsrc"], d["vdst"]) if "vsrc" in d.files else None
out = analyze_gdal(gdal, d["reference"], d["moving"], d["src"], d["dst"], val, float(d["threshold"]))
np.savez_compressed(work / "output.npz", matrix=out.matrix, registered=out.registered,
                    overlap=out.overlap, changes=out.changes)
(work / "output.json").write_text(json.dumps({"engine": out.engine, "fit_rmse_px": out.fit_rmse_px,
    "validation_rmse_px": out.validation_rmse_px, "gdal": gdal.__version__}), encoding="utf-8")
'''


class QGISUnavailable(RuntimeError):
    pass


@dataclass
class QGISStatus:
    available: bool
    reason: str = ''
    python: str = ''               # команда интерпретатора QGIS (для отображения)
    command: list = field(default_factory=list)
    root: str = ''
    versions: dict = field(default_factory=dict)
    searched: list = field(default_factory=list)
    env: dict = field(default_factory=dict)   # переменные окружения процесса QGIS (окружение conda-forge)

    def to_dict(self) -> dict:
        return asdict(self)


def _conda_root(path: Path) -> Path | None:
    """Корень окружения conda-forge с QGIS для пути env, env/Library или env/Library/bin (None — не conda)."""
    for base in (path, path.parent, path.parent.parent):
        if (base / 'python.exe').is_file() and (base / 'Library' / 'python' / 'qgis').is_dir():
            return base
        if (base / 'bin' / 'python3').is_file() and (base / 'share' / 'qgis' / 'python' / 'qgis').is_dir():
            return base
    return None


def conda_environment(root) -> dict:
    """Переменные окружения, эквивалентные «conda activate» для QGIS из conda-forge (система не изменяется)."""
    root = Path(root)
    if os.name == 'nt':
        lib = root / 'Library'
        paths = [root, lib / 'mingw-w64' / 'bin', lib / 'usr' / 'bin', lib / 'bin', root / 'Scripts', root / 'bin']
        pypath, share, prefix = lib / 'python', lib / 'share', lib
    else:
        paths = [root / 'bin']
        pypath, share, prefix = root / 'share' / 'qgis' / 'python', root / 'share', root
    return {'PATH': os.pathsep.join(str(x) for x in paths) + os.pathsep + os.environ.get('PATH', ''),
            'PYTHONPATH': str(pypath), 'QGIS_PREFIX_PATH': str(prefix), 'CONDA_PREFIX': str(root),
            'GDAL_DATA': str(share / 'gdal'), 'PROJ_DATA': str(share / 'proj'), 'PROJ_LIB': str(share / 'proj'),
            'QT_QPA_PLATFORM': 'offscreen'}


def _child_env(extra: dict) -> dict | None:
    if not extra:
        return None
    env = {k: v for k, v in os.environ.items() if k not in ('PYTHONHOME', 'PYTHONPATH')}
    env.update(extra)
    return env


def _conda_candidates() -> list[tuple[str, list[str], dict]]:
    """Окружения conda-forge с QGIS: CARTALYZE_QGIS_ENV, QGIS_PREFIX_PATH, qgis_process в PATH."""
    found: list[Path] = []
    hints = [os.environ.get('CARTALYZE_QGIS_ENV', ''), os.environ.get('QGIS_PREFIX_PATH', '')]
    qp = shutil.which('qgis_process')
    if qp:
        hints.append(str(Path(qp).parent))
    for h in hints:
        if h:
            c = _conda_root(Path(h))
            if c and c not in found:
                found.append(c)
    return [(str(c), [str(c / 'python.exe' if os.name == 'nt' else c / 'bin' / 'python3')], conda_environment(c))
            for c in found]


def _candidates() -> list[tuple[str, list[str]]]:
    """(корень, команда python) — кандидаты интерпретатора QGIS (OSGeo4W, установщик QGIS, Linux)."""
    out: list[tuple[str, list[str]]] = []
    roots: list[str] = []
    if os.environ.get('QGIS_PREFIX_PATH'):
        roots.append(os.environ['QGIS_PREFIX_PATH'])
    if os.name == 'nt':
        for pat in (r'C:\OSGeo4W*', r'C:\Program Files\QGIS*', r'C:\Program Files (x86)\QGIS*'):
            roots += sorted(glob.glob(pat), reverse=True)
        for r in roots:
            rp = Path(r)
            for base in (rp, rp.parent.parent):         # QGIS_PREFIX_PATH часто указывает на apps\qgis
                for bat in ('python-qgis.bat', 'python-qgis-ltr.bat'):
                    f = base / 'bin' / bat
                    if f.is_file():
                        out.append((str(base), ['cmd', '/c', str(f)]))
        qp = shutil.which('qgis_process-qgis.bat') or shutil.which('qgis_process')
        if qp:
            for bat in ('python-qgis.bat', 'python-qgis-ltr.bat'):
                f = Path(qp).parent / bat
                if f.is_file():
                    out.append((str(Path(qp).parent.parent), ['cmd', '/c', str(f)]))
    else:
        qp = shutil.which('qgis_process') or ('/usr/bin/qgis_process' if Path('/usr/bin/qgis_process').exists() else None)
        if qp or Path('/usr/share/qgis').exists() or roots:
            for py in ('/usr/bin/python3', shutil.which('python3') or ''):
                if py and Path(py).exists():
                    out.append((roots[0] if roots else '/usr', [py]))
    seen, uniq = set(), []
    for root, cmd in out:
        key = tuple(cmd)
        if key not in seen:
            seen.add(key)
            uniq.append((root, cmd))
    return uniq


def _searched() -> list[str]:
    if os.name == 'nt':
        return ['CARTALYZE_QGIS_ENV (conda-forge)', 'QGIS_PREFIX_PATH', r'C:\OSGeo4W*\bin\python-qgis*.bat', r'C:\Program Files\QGIS*\bin\python-qgis*.bat',
                'PATH: qgis_process']
    return ['QGIS_PREFIX_PATH', 'PATH: qgis_process', '/usr/bin/qgis_process', '/usr/bin/python3 + import qgis']


def detect(timeout: float = 60.0) -> QGISStatus:
    """Найти интерпретатор QGIS и проверить импорт qgis.core и osgeo.gdal. Никогда не бросает исключение."""
    cands = _conda_candidates() + [(root, cmd, {}) for root, cmd in _candidates()]
    if not cands:
        return QGISStatus(False, tr('QGIS не найден: нет установки QGIS/OSGeo4W и qgis_process в PATH'),
                          searched=_searched())
    reasons = []
    for root, cmd, extra in cands:
        try:
            proc = subprocess.run([*cmd, '-c', PROBE], capture_output=True, text=True, timeout=timeout,
                                  encoding='utf-8', errors='replace', env=_child_env(extra))
        except (OSError, subprocess.TimeoutExpired) as exc:
            reasons.append(f'{cmd[-1]}: {exc}')
            continue
        line = next((x for x in proc.stdout.splitlines() if x.startswith('CARTALYZE_PROBE ')), None)
        if line is None:
            reasons.append(tr('{cmd}: нет ответа проверки (код {code})', cmd=cmd[-1], code=proc.returncode))
            continue
        info = json.loads(line[len('CARTALYZE_PROBE '):])
        if 'qgis' in info and 'gdal' in info and 'numpy' in info:
            return QGISStatus(True, '', ' '.join(cmd), cmd, root, info, _searched(), dict(extra))
        reasons.append(f'{cmd[-1]}: ' + '; '.join(f'{k}={v}' for k, v in info.items() if k.endswith('_error')))
    return QGISStatus(False, tr('QGIS найден, но окружение неработоспособно: ') + ' | '.join(reasons),
                      searched=_searched())


def run_qgis_analysis(status: QGISStatus, reference, moving, source_points, target_points,
                      validation=None, threshold: float = 20.0, timeout: float = 600.0) -> dict:
    """Выполнить cartalyze.qgis_backend в процессе QGIS. Результат помечен фактическим backend='qgis'."""
    if not status.available:
        raise QGISUnavailable(status.reason or tr('QGIS недоступен'))
    with tempfile.TemporaryDirectory(prefix='cartalyze-qgis-') as tmp:
        work = Path(tmp)
        arrays = {'reference': np.asarray(reference, np.uint8), 'moving': np.asarray(moving, np.uint8),
                  'src': np.asarray(source_points, float), 'dst': np.asarray(target_points, float),
                  'threshold': np.asarray(float(threshold))}
        if validation is not None:
            arrays['vsrc'], arrays['vdst'] = (np.asarray(v, float) for v in validation)
        np.savez(work / 'input.npz', **arrays)
        script = work / 'worker.py'
        script.write_text(WORKER, encoding='utf-8')
        cmd = list(status.command)
        proc = subprocess.run([*cmd, str(script), str(work), str(PACKAGE_ROOT), language()], capture_output=True,
                              text=True, timeout=timeout, encoding='utf-8', errors='replace',
                              env=_child_env(status.env))
        if proc.returncode != 0 or not (work / 'output.npz').is_file():
            raise RuntimeError(tr('Процесс QGIS завершился с ошибкой ({code}): {err}', code=proc.returncode,
                                  err=proc.stderr[-800:]))
        out = dict(np.load(work / 'output.npz'))
        meta = json.loads((work / 'output.json').read_text(encoding='utf-8'))
    return {'backend': 'qgis', **meta, **out}


def _iou(a, b) -> float | None:
    a, b = np.asarray(a, bool), np.asarray(b, bool)
    u = int((a | b).sum())
    return None if u == 0 else float((a & b).sum() / u)


DEFAULT_TOLERANCES = {'mask_iou_min': 0.9, 'matrix_abs_max': 0.05, 'fit_rmse_abs_max_px': 0.05}


def compare_native_qgis(inputs: dict, tolerances: dict | None = None, status: QGISStatus | None = None) -> dict:
    """CT-35: Native и QGIS на одинаковых входах с заранее документированными допусками.

    inputs: {'reference', 'moving', 'source_points', 'target_points', 'validation'?, 'threshold'?}.
    """
    from .engines import NativeEngine
    tol = {**DEFAULT_TOLERANCES, **(tolerances or {})}
    status = status or detect()
    native = NativeEngine().analyze(inputs['reference'], inputs['moving'], inputs['source_points'],
                                    inputs['target_points'], inputs.get('validation'), inputs.get('threshold', 20))
    report = {'test': 'CT-35', 'tolerances': tol, 'qgis': status.to_dict(),
              'native': {'backend': native.engine, 'fit_rmse_px': native.fit_rmse_px,
                         'changed_pixels': int(native.changes.sum())}}
    if not status.available:
        report.update(status='BLOCKED', reason=status.reason)
        return report
    q = run_qgis_analysis(status, inputs['reference'], inputs['moving'], inputs['source_points'],
                          inputs['target_points'], inputs.get('validation'), inputs.get('threshold', 20))
    metrics = {'mask_iou': _iou(native.changes, q['changes']),
               'overlap_iou': _iou(native.overlap, q['overlap']),
               'matrix_abs_max': float(np.max(np.abs(np.asarray(native.matrix) - np.asarray(q['matrix'])))),
               'fit_rmse_abs_diff_px': abs(native.fit_rmse_px - q['fit_rmse_px'])}
    ok = ((metrics['mask_iou'] or 0) >= tol['mask_iou_min'] and metrics['matrix_abs_max'] <= tol['matrix_abs_max']
          and metrics['fit_rmse_abs_diff_px'] <= tol['fit_rmse_abs_max_px'])
    report.update(status='VERIFIED' if ok else 'FAILED', metrics=metrics,
                  qgis_result={'backend': q['backend'], 'gdal': q.get('gdal'), 'fit_rmse_px': q['fit_rmse_px'],
                               'changed_pixels': int(np.asarray(q['changes']).sum())})
    return report


if __name__ == '__main__':                      # диагностика: python -m cartalyze.qgis_runner
    print(json.dumps(detect().to_dict(), ensure_ascii=False, indent=2))
    sys.exit(0)
