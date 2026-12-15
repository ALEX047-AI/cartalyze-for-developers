"""Командная строка Cartalyze. Дополняет GUI, не заменяет его.

Подкоманды (коды выхода: 0 — успех, 1 — ошибка выполнения, 2 — неверные аргументы,
3 — проверка/воспроизведение не прошли допуски, 4 — функция недоступна в этой среде):

  cartalyze-cli selftest                     самопроверка ядра (и окна, если есть графика)
  cartalyze-cli demo --output DIR            создать демонстрационный проект (синтетика)
  cartalyze-cli analyze --project P.czproj   анализ пары эталон/совмещаемая проекта
  cartalyze-cli batch --pairs pairs.json --output DIR
  cartalyze-cli replay --manifest manifest.json
  cartalyze-cli info --project P.czproj      сводка проекта (JSON)
  cartalyze-cli engines                      доступность Native/QGIS

Совместимость с RC.4: вызов без подкоманды (--demo/--reference/--moving/--points) работает как раньше.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import tracemalloc
from pathlib import Path

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_TOLERANCE, EXIT_UNAVAILABLE = 0, 1, 2, 3, 4
SUBCOMMANDS = ('selftest', 'demo', 'analyze', 'batch', 'replay', 'info', 'engines')


def _print(obj) -> None:
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    if sys.stdout is not None:
        try:
            print(text)
        except UnicodeEncodeError:
            sys.stdout.buffer.write((text + '\n').encode('utf-8'))


def legacy_run(argv=None):
    """Режим RC.4: анализ пары файлов или демонстрационной пары."""
    import numpy as np
    from PIL import Image

    from .demo import make_pair
    from .engines import NativeEngine, QGISEngine
    p = argparse.ArgumentParser(description='Cartalyze: регистрация и сравнение растров')
    p.add_argument('--reference')
    p.add_argument('--moving')
    p.add_argument('--points', help='JSON: {"source": [[x,y],...], "target": [[x,y],...]}')
    p.add_argument('--demo', action='store_true')
    p.add_argument('--engine', choices=['native', 'qgis'], default='native')
    p.add_argument('--threshold', type=float, default=20)
    p.add_argument('--output', default='results')
    args = p.parse_args(argv)
    if args.demo:
        ref, moving, src, dst = make_pair()
    else:
        if not all([args.reference, args.moving, args.points]):
            p.error('Нужны --reference, --moving и --points либо --demo')
        ref = np.array(Image.open(args.reference).convert('RGB'))
        moving = np.array(Image.open(args.moving).convert('RGB'))
        data = json.loads(Path(args.points).read_text(encoding='utf-8'))
        src, dst = data['source'], data['target']
    engine = NativeEngine() if args.engine == 'native' else QGISEngine()
    tracemalloc.start()
    t0 = time.perf_counter()
    output = engine.analyze(ref, moving, src, dst, threshold=args.threshold)
    elapsed = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    folder = Path(args.output)
    folder.mkdir(parents=True, exist_ok=True)
    Image.fromarray(output.registered).save(folder / 'registered.png')
    Image.fromarray((output.changes * 255).astype('uint8')).save(folder / 'changes.png')
    Image.fromarray((output.overlap * 255).astype('uint8')).save(folder / 'overlap.png')
    report = {'engine': output.engine, 'fit_rmse_px': output.fit_rmse_px,
              'validation_rmse_px': output.validation_rmse_px, 'changed_pixels': int(output.changes.sum()),
              'overlap_pixels': int(output.overlap.sum()), 'wall_seconds': elapsed,
              'python_peak_allocated_bytes': peak, 'memory_note': 'tracemalloc не измеряет полный RSS процесса',
              'matrix': output.matrix.tolist()}
    (folder / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    _print(report)
    return report


def _cmd_selftest(a) -> int:
    from .selftest import run
    lines = run(gui=not a.no_gui)
    _print('\n'.join(lines))
    return EXIT_OK


def _cmd_demo(a) -> int:
    from .demo_project import build_demo_project
    proj = build_demo_project(a.output, overwrite=a.overwrite)
    _print({'project': str(proj.path), 'layers': len(proj.layers), 'synthetic': True})
    return EXIT_OK


def _cmd_info(a) -> int:
    from .project import Project
    proj = Project.load(a.project)
    info = proj.summary()
    info['layers_detail'] = [{'id': x.id, 'name': x.name, 'kind': x.kind, 'role': x.role, 'date': x.date,
                              'exists': x.exists()} for x in proj.layers]
    _print(info)
    return EXIT_OK


def _cmd_engines(_a) -> int:
    from .analysis import engine_status
    _print(engine_status())
    return EXIT_OK


def _cmd_analyze(a) -> int:
    from .analysis import AnalysisParams, run_analysis
    from .export import export_result
    from .io_raster import RasterData, to_rgb_u8
    from .project import Project
    from .project_ops import save_with_backup
    fmt = None
    if a.export:
        fmt = Path(a.export).suffix.lower().lstrip('.')
        fmt = {'tif': 'geotiff', 'tiff': 'geotiff', 'jpg': 'jpeg', 'htm': 'html'}.get(fmt, fmt)
        if fmt not in ('png', 'jpeg', 'geotiff', 'geojson', 'csv', 'json', 'html'):
            _print({'error': 'Формат экспорта определяется расширением --export: '
                             '.png .jpg .tif .geojson .csv .json .html'})
            return EXIT_USAGE
    proj = Project.load(a.project)
    ref, mov = proj.layer_by_role('reference'), proj.layer_by_role('moving')
    if ref is None or mov is None:
        raise ValueError('В проекте нет слоёв с ролями «Эталон» и «Совмещаемая»')
    params = AnalysisParams.from_dict({**proj.params.to_dict(), **({'method': a.method} if a.method else {}),
                                       **({'threshold': a.threshold} if a.threshold is not None else {})})
    r, m = proj.get_data(ref.id), proj.get_data(mov.id)
    if not isinstance(r, RasterData) or not isinstance(m, RasterData):
        raise ValueError('Для анализа нужны растровые слои')
    reg = proj.registration
    val = (reg['validation_source'], reg['validation_target']) if reg.get('validation_source') else None
    res = run_analysis(to_rgb_u8(r), to_rgb_u8(m), params, reg['source'] or None, reg['target'] or None, val, r.geo)
    rec = proj.store_result(res)
    save_with_backup(proj)
    out = {'run_id': rec.id, 'statistics': {k: v for k, v in res.statistics.items() if k != 'diagnostics'},
           'warnings': res.warnings}
    if fmt:
        out['export'] = export_result(res, to_rgb_u8(r), fmt, a.export)['check']
    _print(out)
    return EXIT_OK


def _cmd_batch(a) -> int:
    from . import batch
    from .analysis import AnalysisParams
    pairs = json.loads(Path(a.pairs).read_text(encoding='utf-8'))
    params = AnalysisParams(method=a.method or 'baseline')
    summary = batch.run_pair_batch(pairs, params, a.output)
    _print(summary)
    counts = summary.get('counts', {}) if isinstance(summary, dict) else {}
    failed = counts.get('failed', 0) + counts.get('cancelled', 0)
    return EXIT_ERROR if failed else EXIT_OK


def _cmd_replay(a) -> int:
    from . import manifest
    report = manifest.replay(a.manifest)
    _print(report)
    ok = report.get('ok', report.get('within_tolerance', False)) if isinstance(report, dict) else bool(report)
    return EXIT_OK if ok else EXIT_TOLERANCE


def _utf8_when_redirected() -> None:
    """При выводе в канал/файл пишем UTF-8 (а не кодовую страницу ANSI), в консоли Windows — как есть."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and not stream.isatty():
                stream.reconfigure(encoding='utf-8')
        except (AttributeError, OSError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _utf8_when_redirected()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in SUBCOMMANDS:
        try:
            legacy_run(argv)
            return EXIT_OK
        except SystemExit as exc:
            return int(exc.code or 0)
    p = argparse.ArgumentParser(prog='cartalyze-cli', description='Cartalyze 2.0 — командная строка')
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('selftest')
    s.add_argument('--no-gui', action='store_true')
    s = sub.add_parser('demo')
    s.add_argument('--output', required=True)
    s.add_argument('--overwrite', action='store_true')
    s = sub.add_parser('info')
    s.add_argument('--project', required=True)
    sub.add_parser('engines')
    s = sub.add_parser('analyze')
    s.add_argument('--project', required=True)
    s.add_argument('--method')
    s.add_argument('--threshold', type=float)
    s.add_argument('--export')
    s = sub.add_parser('batch')
    s.add_argument('--pairs', required=True, help='JSON: [{"name", "reference", "moving", "source_points"?, "target_points"?}]')
    s.add_argument('--output', required=True)
    s.add_argument('--method')
    s = sub.add_parser('replay')
    s.add_argument('--manifest', required=True)
    try:
        args = p.parse_args(argv)
    except SystemExit as exc:
        return EXIT_USAGE if exc.code else EXIT_OK
    handler = {'selftest': _cmd_selftest, 'demo': _cmd_demo, 'info': _cmd_info, 'engines': _cmd_engines,
               'analyze': _cmd_analyze, 'batch': _cmd_batch, 'replay': _cmd_replay}[args.cmd]
    try:
        return handler(args)
    except (ImportError, ModuleNotFoundError) as exc:
        _print({'error': f'Функция недоступна: {exc}'})
        return EXIT_UNAVAILABLE
    except Exception as exc:  # noqa: BLE001 — CLI сообщает ошибку и код выхода, не трассировку
        _print({'error': f'{type(exc).__name__}: {exc}'})
        return EXIT_ERROR


def run(argv=None):
    """Совместимость с RC.4 (``cartalyze.cli.run``)."""
    return legacy_run(argv)


if __name__ == '__main__':
    sys.exit(main())
