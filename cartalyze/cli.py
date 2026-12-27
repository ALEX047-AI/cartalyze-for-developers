"""Командная строка Cartalyze. Дополняет GUI, не заменяет его.

Подкоманды (коды выхода: 0 — успех, 1 — ошибка выполнения, 2 — неверные аргументы,
3 — проверка/воспроизведение не прошли допуски, 4 — функция недоступна в этой среде):

  cartalyze-cli selftest                     самопроверка ядра (и окна, если есть графика)
  cartalyze-cli demo --output DIR            создать демонстрационный проект (синтетика)
  cartalyze-cli analyze --project P.czproj [--export F [--format FMT]]   анализ пары эталон/совмещаемая
  cartalyze-cli batch --pairs pairs.json --output DIR
  cartalyze-cli replay --manifest manifest.json
  cartalyze-cli info --project P.czproj      сводка проекта (JSON)
  cartalyze-cli engines                      доступность Native/QGIS
  cartalyze-cli manifest-create --output M.json (--synthetic CASE | --reference R --moving M) [...]
  cartalyze-cli research --experiment NAME [--repeats N] [--report out.html] [--json out.json] [--project P]
  cartalyze-cli reproject --input in.tif --output out.tif --dst-crs EPSG:XXXX [--resolution R]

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
SUBCOMMANDS = ('selftest', 'demo', 'analyze', 'batch', 'replay', 'run', 'info', 'engines', 'manifest-create', 'research',
               'reproject', 'georeference')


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
    from .analysis import AnalysisParams, nodata_kwargs, project_saved_matrix, run_analysis
    from .export import EXPORT_FORMATS, export_result
    from .io_raster import RasterData, to_rgb_u8
    from .project import Project
    from .project_ops import save_with_backup
    fmt = None
    if a.format and not a.export:
        _print({'error': '--format задаётся вместе с --export'})
        return EXIT_USAGE
    if a.export:
        if a.format:
            fmt = a.format.lower()
            if fmt not in EXPORT_FORMATS:
                _print({'error': f'--format: один из {", ".join(EXPORT_FORMATS)}'})
                return EXIT_USAGE
        else:
            fmt = Path(a.export).suffix.lower().lstrip('.')
            fmt = {'tif': 'geotiff', 'tiff': 'geotiff', 'jpg': 'jpeg', 'htm': 'html'}.get(fmt, fmt)
            if fmt not in EXPORT_FORMATS or fmt in ('difference', 'heatmap'):
                _print({'error': 'Формат экспорта определяется расширением --export (.png .jpg .tif .geojson '
                                 '.csv .json .html) или явно --format (' + ', '.join(EXPORT_FORMATS) + ')'})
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
    kw = nodata_kwargs(params, r, m)              # как в GUI: NoData исключается, сохранённая матрица применяется
    if params.registration == 'saved':
        saved = project_saved_matrix(proj)
        if saved is None:
            raise ValueError('Режим «saved»: в проекте нет сохранённого преобразования (extra.saved_transform)')
        kw['saved_matrix'] = saved
    res = run_analysis(to_rgb_u8(r), to_rgb_u8(m), params, reg['source'] or None, reg['target'] or None, val, r.geo,
                       moving_geo=m.geo, **kw)
    rec = proj.store_result(res)
    save_with_backup(proj)
    out = {'run_id': rec.id, 'statistics': {k: v for k, v in res.statistics.items() if k != 'diagnostics'},
           'warnings': res.warnings}
    if fmt:
        out['export'] = export_result(res, to_rgb_u8(r), fmt, a.export)['check']
    if a.accuracy:
        from .accuracy import assess_result, load_reference_mask, write_report
        ref_mask = load_reference_mask(a.accuracy, res.changes.shape, r.geo)
        acc = assess_result(res, ref_mask, a.accuracy_block)
        out['accuracy'] = {k: acc[k] for k in ('basis', 'block', 'n', 'overall_accuracy', 'oa_ci95', 'kappa',
                                               'precision', 'recall', 'f1', 'iou', 'matrix')}
        if a.accuracy_report:
            out['accuracy']['report'] = str(write_report(acc, a.accuracy_report))
    _print(out)
    return EXIT_OK


def _cmd_georeference(a) -> int:
    """Привязка скана по опорным точкам из CSV (col;row;x;y или через запятую) → новый GeoTIFF."""
    import csv

    from .georeference import solve, worst_point, write_result
    text = Path(a.gcps).read_text(encoding='utf-8-sig')
    dialect = ';' if text.count(';') > text.count(',') else ','
    px, world = [], []
    for row in csv.reader(text.splitlines(), delimiter=dialect):
        try:
            vals = [float(v.replace(',', '.')) if dialect == ';' else float(v) for v in row[:4]]
        except ValueError:
            continue                                   # заголовок или пустая строка
        if len(vals) == 4:
            px.append(vals[:2])
            world.append(vals[2:])
    if a.nodes_step:
        return _georeference_nodes(a, px, world)
    sol = solve(px, world, a.crs, a.model)
    out = {'model': sol['model'], 'model_scores': sol['model_scores'],
           'points': sol['points'], 'rmse': sol['rmse'], 'loo_rmse': sol['loo_rmse'],
           'worst_point': (worst_point(sol) or 0) + 1, 'pixel_size': sol['pixel_size'],
           'residuals': [round(v[2], 6) for v in sol['residuals']], 'warnings': sol.get('warnings', [])}
    if sol.get('metres'):
        out['metres'] = {'rmse': sol['metres']['rmse'], 'loo_rmse': sol['metres']['loo_rmse']}
    if a.output:
        out['output'] = str(write_result(a.input, a.output, sol))
    _print(out)
    return EXIT_OK


def _georeference_nodes(a, px, world) -> int:
    """Узлы сетки градусов между точками (долгота/широта): прогноз и уточнение по линиям скана; точки не добавляются."""
    from .geo import parse_crs
    from .georeference import graticule_nodes, node_directions, snap_node
    from .io_raster import load_raster
    if not parse_crs(a.crs).is_geographic:
        _print({'error': '--nodes-step: координаты точек должны быть в градусах (например, EPSG:4267)'})
        return EXIT_USAGE
    arr = load_raster(a.input).array
    gray = arr.mean(axis=2) if arr.ndim == 3 else arr
    nodes = []
    for n in graticule_nodes(px, world, a.nodes_step / 60.0):
        if n['kind'] == 'corner':
            continue
        p = snap_node(gray, n, *node_directions(px, world, n['lonlat']))
        nodes.append({'lon': n['lonlat'][0], 'lat': n['lonlat'][1], 'kind': n['kind'],
                      'col': round((p or n['pixel'])[0], 2), 'row': round((p or n['pixel'])[1], 2),
                      'snapped': p is not None})
    _print({'nodes': nodes, 'note': 'Проверьте каждый узел на скане, прежде чем добавлять его в опорные точки'})
    return EXIT_OK


def _cmd_batch(a) -> int:
    from . import batch
    from .analysis import AnalysisParams
    pairs = json.loads(Path(a.pairs).read_text(encoding='utf-8'))
    d = json.loads(a.params) if a.params else {}
    if not isinstance(d, dict):
        _print({'error': '--params: ожидается JSON-объект'})
        return EXIT_USAGE
    d = {**d, 'method': a.method or d.get('method', 'baseline')}
    if a.registration:
        d['registration'] = a.registration
    params = AnalysisParams.from_dict(d)
    summary = batch.run_pair_batch(pairs, params, a.output)
    _print(summary)
    counts = summary.get('counts', {}) if isinstance(summary, dict) else {}
    failed = counts.get('failed', 0) + counts.get('cancelled', 0)
    return EXIT_ERROR if failed else EXIT_OK


def _cmd_run_manifest(a) -> int:
    from . import manifest
    report = manifest.run_manifest(a.manifest)
    _print(report)
    return EXIT_OK


def _cmd_replay(a) -> int:
    from . import manifest
    report = manifest.replay(a.manifest)
    _print(report)
    ok = report.get('ok', report.get('within_tolerance', False)) if isinstance(report, dict) else bool(report)
    return EXIT_OK if ok else EXIT_TOLERANCE


def _cmd_manifest_create(a) -> int:
    from . import manifest
    out = Path(a.output).expanduser().resolve()
    base = out.parent
    points = None
    if a.synthetic:
        if a.reference or a.moving:
            _print({'error': '--synthetic нельзя сочетать с --reference/--moving'})
            return EXIT_USAGE
        syn = manifest.write_synthetic_inputs(base / 'inputs', a.synthetic, a.seed)
        paths = syn['paths']
        reference, moving = paths['reference'], paths['moving']
        truth, domain = paths.get('truth'), paths.get('domain')
        points = syn['points']
        data_kind = 'synthetic'
    else:
        if not (a.reference and a.moving):
            _print({'error': 'Нужны --reference и --moving либо --synthetic CASE'})
            return EXIT_USAGE
        reference, moving, truth, domain = a.reference, a.moving, a.truth, a.domain
        data_kind = a.data_kind
    if a.points:
        points = json.loads(Path(a.points).read_text(encoding='utf-8'))
        if not isinstance(points, dict):
            _print({'error': '--points: ожидается JSON-объект {"source": [...], "target": [...]}'})
            return EXIT_USAGE
    try:
        params = json.loads(a.params) if a.params else {}
    except ValueError:
        _print({'error': '--params: некорректный JSON'})
        return EXIT_USAGE
    if not isinstance(params, dict):
        _print({'error': '--params: ожидается JSON-объект'})
        return EXIT_USAGE
    methods = [m.strip() for m in a.methods.split(',') if m.strip()] if a.methods else None
    tolerances = json.loads(a.tolerances) if a.tolerances else None
    m = manifest.create_manifest(a.name, reference, moving, base, truth=truth, domain=domain, points=points,
                                 methods=methods, params=params, repeats=a.repeats, seed=a.seed,
                                 tolerances=tolerances, data_kind=data_kind, notes=a.notes)
    path = manifest.save_manifest(m, out)
    saved = manifest.load_manifest(path)
    _print({'manifest': str(path), 'id': saved['id'], 'frozen_sha256': saved['frozen_sha256'],
            'methods': saved['methods'], 'repeats': saved['repeats'], 'seed': saved['seed'],
            'data_kind': saved['data_kind'], 'inputs': {k: v['sha256'] for k, v in saved['inputs'].items()}})
    return EXIT_OK


def _cmd_research(a) -> int:
    from . import research
    if a.experiment not in research.EXPERIMENTS:
        _print({'error': f'Неизвестный эксперимент: {a.experiment}; доступны: {", ".join(research.EXPERIMENTS)}'})
        return EXIT_USAGE
    if not 1 <= a.repeats <= 10:
        _print({'error': 'Число повторов: от 1 до 10'})
        return EXIT_USAGE
    result = research.run_experiment(a.experiment, a.repeats)
    out: dict = {'experiment': result.spec.key, 'title': result.spec.title, 'repeats': result.repeats,
                 'rows': len(result.rows), 'summary': result.summary, 'data': research.DATA_NOTE}
    if a.report:
        out['report'] = str(research.export_report_html([result], a.report))
    if a.json:
        out['json'] = str(research.export_research(result, a.json, 'json'))
    if a.project:
        from .project import Project
        from .project_ops import save_with_backup
        proj = Project.load(a.project)
        out['saved_result_id'] = research.save_result(proj, result)
        save_with_backup(proj)
    _print(out)
    return EXIT_OK


def _cmd_reproject(a) -> int:
    from . import geo
    fn = getattr(geo, 'reproject_raster', None)
    if fn is None:
        _print({'error': 'Перепроецирование недоступно: в этой сборке нет geo.reproject_raster'})
        return EXIT_UNAVAILABLE
    from .io_raster import load_raster, save_geotiff
    data = load_raster(a.input)
    if data.geo is None:
        _print({'error': f'У растра нет географической привязки: {Path(a.input).name}'})
        return EXIT_ERROR
    array, georef = fn(data.array, data.geo, a.dst_crs, a.resolution)
    out = Path(a.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    save_geotiff(out, array, georef)
    check = load_raster(out)
    _print({'output': str(out), 'crs': getattr(georef, 'crs', None), 'width': int(check.array.shape[1]),
            'height': int(check.array.shape[0])})
    return EXIT_OK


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
    if argv and argv[0] in ('-h', '--help'):
        _build_parser().print_help()
        print('\nБез подкоманды действует режим совместимости RC.4 (--reference --moving --points --demo '
              '--engine); справка по нему: cartalyze-cli --legacy-help')
        return EXIT_OK
    if argv and argv[0] == '--legacy-help':
        argv = ['--help']
    if not argv or argv[0] not in SUBCOMMANDS:
        try:
            legacy_run(argv)
            return EXIT_OK
        except SystemExit as exc:
            return int(exc.code or 0)
    p = _build_parser()
    try:
        args = p.parse_args(argv)
    except SystemExit as exc:
        return EXIT_USAGE if exc.code else EXIT_OK
    handler = {'selftest': _cmd_selftest, 'demo': _cmd_demo, 'info': _cmd_info, 'engines': _cmd_engines,
               'analyze': _cmd_analyze, 'batch': _cmd_batch, 'replay': _cmd_replay, 'run': _cmd_run_manifest,
               'manifest-create': _cmd_manifest_create, 'research': _cmd_research,
               'reproject': _cmd_reproject, 'georeference': _cmd_georeference}[args.cmd]
    try:
        return handler(args)
    except (ImportError, ModuleNotFoundError) as exc:
        _print({'error': f'Функция недоступна: {exc}'})
        return EXIT_UNAVAILABLE
    except Exception as exc:  # noqa: BLE001 — CLI сообщает ошибку и код выхода, не трассировку
        _print({'error': f'{type(exc).__name__}: {exc}'})
        return EXIT_ERROR


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='cartalyze-cli', description='Cartalyze 2.1 — командная строка')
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
    s.add_argument('--export', help='файл результата; формат — по расширению или --format')
    s.add_argument('--format', help='формат экспорта явно (в т.ч. difference, heatmap — PNG со шкалой)')
    s.add_argument('--accuracy', metavar='REF', help='эталон изменений (маска PNG/TIFF или вектор) для оценки точности')
    s.add_argument('--accuracy-block', type=int, default=1, help='оценка по блокам N×N пикс. (1 — по пикселям)')
    s.add_argument('--accuracy-report', help='CSV/JSON отчёт точности')
    s = sub.add_parser('batch', help='пакетный анализ пар файлов')
    s.add_argument('--pairs', required=True, help='JSON: [{"name", "reference", "moving", "source_points"?, "target_points"?}]')
    s.add_argument('--output', required=True)
    s.add_argument('--method')
    s.add_argument('--registration', choices=['manual', 'orb', 'sift', 'georef'],
                   help='регистрация для всех пар (по умолчанию manual — нужны точки в --pairs)')
    s.add_argument('--params', help='JSON-объект параметров AnalysisParams')
    s = sub.add_parser('replay', help='повторить manifest и сравнить с сохранённым запуском')
    s.add_argument('--manifest', required=True)
    s = sub.add_parser('run', help='выполнить manifest эксперимента (все методы × повторы)')
    s.add_argument('--manifest', required=True)
    s = sub.add_parser('manifest-create', help='создать и зафиксировать manifest эксперимента')
    s.add_argument('--output', required=True, help='путь manifest.json (пути входов — относительно его каталога)')
    s.add_argument('--name', default='Эксперимент Cartalyze')
    s.add_argument('--synthetic', metavar='CASE', help='сгенерировать синтетические входы (experiments.make_case)')
    s.add_argument('--reference')
    s.add_argument('--moving')
    s.add_argument('--truth')
    s.add_argument('--domain')
    s.add_argument('--points', help='JSON: {"source", "target", "validation_source"?, "validation_target"?}')
    s.add_argument('--methods', help='через запятую; по умолчанию все')
    s.add_argument('--params', help='JSON-объект параметров AnalysisParams')
    s.add_argument('--tolerances', help='JSON-объект допусков')
    s.add_argument('--repeats', type=int, default=2)
    s.add_argument('--seed', type=int, default=17)
    s.add_argument('--data-kind', choices=['synthetic', 'real'], default='real')
    s.add_argument('--notes', default='')
    s = sub.add_parser('research', help='исследовательский эксперимент и научный отчёт')
    s.add_argument('--experiment', required=True, help='stress, benchmark, interpolation, adaptive, photometric, '
                                                       'refinement')
    s.add_argument('--repeats', type=int, default=1)
    s.add_argument('--report', help='HTML-отчёт (самодостаточный)')
    s.add_argument('--json', help='полный отчёт JSON')
    s.add_argument('--project', help='сохранить результат в проект (extra.research)')
    s = sub.add_parser('reproject', help='перепроецировать растр в другую CRS')
    s.add_argument('--input', required=True)
    s.add_argument('--output', required=True)
    s.add_argument('--dst-crs', required=True)
    s.add_argument('--resolution', type=float)
    s = sub.add_parser('georeference', help='привязать скан по опорным точкам (CSV: col, row, x, y)')
    s.add_argument('--input', required=True)
    s.add_argument('--gcps', required=True)
    s.add_argument('--crs', required=True, help='CRS координат точек, например EPSG:4267')
    s.add_argument('--output', help='новый GeoTIFF (без него — только диагностика)')
    s.add_argument('--model', default='affine', choices=['affine', 'projective', 'poly2', 'auto'],
                   help='модель привязки (по умолчанию affine; auto — выбор по ошибке «без одной точки»)')
    s.add_argument('--nodes-step', type=float, metavar='МИН',
                   help='вывести узлы сетки градусов с шагом в угловых минутах (прогноз и уточнение), без привязки')
    return p


def run(argv=None):
    """Совместимость с RC.4 (``cartalyze.cli.run``)."""
    return legacy_run(argv)


if __name__ == '__main__':
    sys.exit(main())
