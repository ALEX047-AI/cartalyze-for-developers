"""Валидируемый реестр инструментов AI Center.

Каждый инструмент — вызов реального сервиса Cartalyze с JSON-схемой аргументов, диапазонами, типом результата и
уровнем доступа: ``read`` (только чтение), ``compute`` (вычисление через AnalysisJob, проект не меняется, кроме
истории запусков) и ``modify`` (изменение проекта/файлов — только после подтверждения пользователя).

Запрещено: произвольный shell/Python, файлы вне каталога проекта, произвольная сеть, ключи. Имена слоёв,
содержимое файлов и результаты — недоверенные данные. Изменяющий инструмент с уже выполненным ``request_id``
повторно не исполняется (защита от повтора после сетевого сбоя).
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .. import __version__
from ..analysis import METHODS
from ..assistant.schema import ValidationError, validate
from ..contracts import AnalysisJob, JobRunner, JobState
from ..geo import GeoError
from ..i18n import N_, tr
from ..io_raster import RasterData, to_rgb_u8
from ..project import Project, ProjectError
from ..tasks import Cancelled, CancelToken

MAX_RESULT_CHARS = 6000
LAYER_ID = {'type': 'string', 'pattern': r'[0-9a-f]{8}'}
ACCESS_LEVELS = ('read', 'compute', 'modify')


class ToolError(RuntimeError):
    """Инструмент отклонил или не смог выполнить команду."""


@dataclass
class ToolContext:
    project: Project
    root: Path | None = None                      # каталог проекта: граница файловых операций
    confirm: Callable[[str], bool] = lambda _m: False
    cancel: CancelToken | None = None
    runner: JobRunner = field(default_factory=lambda: JobRunner(max_parallel=1))
    executed: dict[str, dict] = field(default_factory=dict)   # request_id -> результат modify-инструмента
    results: dict[str, dict] = field(default_factory=dict)    # result_id -> краткая запись

    def project_root(self) -> Path:
        if self.root is not None:
            return Path(self.root).resolve()
        if self.project.path is None:
            raise ToolError(tr('Проект не сохранён: каталог проекта не определён'))
        return self.project.path.parent.resolve()


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    func: Callable[[ToolContext, dict, CancelToken], dict]
    access: str = 'read'
    result_type: str = 'object'
    errors: str = 'ToolError -> {"ok": false, "error": текст}; исключения не выходят за реестр'  # i18n: skip

    def spec(self) -> dict:
        return {'type': 'function', 'function': {
            'name': self.name, 'description': tr('{desc} [доступ: {access}; результат: {result}]',
                                                 desc=tr(self.description), access=self.access,
                                                 result=self.result_type),
            'parameters': self.parameters}}


def _obj(props: dict | None = None, required: list[str] | None = None) -> dict:
    return {'type': 'object', 'properties': props or {}, 'required': required or []}


def safe_path(ctx: ToolContext, name: str) -> Path:
    """Путь внутри каталога проекта; абсолютные пути, диски и '..' отклоняются."""
    raw = str(name)
    p = Path(raw)
    # '\' и ':' — разделители путей Windows: правило одинаково на всех ОС (на Linux '..\x' иначе был бы
    # допустимым именем файла, а проект с ним — непереносимым; найдено сборкой в Ubuntu)
    parts = raw.replace('\\', '/').split('/')
    if (not raw or p.is_absolute() or p.drive or raw.startswith(('/', '\\')) or '..' in p.parts or '..' in parts
            or ':' in raw):
        raise ToolError(tr('Путь вне каталога проекта запрещён'))
    root = ctx.project_root()
    target = (root / p).resolve()
    if target != root and root not in target.parents:
        raise ToolError(tr('Путь вне каталога проекта запрещён'))
    return target


def _raster(ctx: ToolContext, layer_id: str) -> RasterData:
    data = ctx.project.get_data(layer_id)
    if not isinstance(data, RasterData):
        raise ToolError(tr('Слой не является растром'))
    return data


def _ref_mov(ctx):
    ref, mov = ctx.project.layer_by_role('reference'), ctx.project.layer_by_role('moving')
    if ref is None or mov is None:
        raise ToolError(tr('Назначьте слои с ролями reference и moving'))
    return ref, mov


def _plain(o):
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, Path):
        return o.name
    raise TypeError(type(o).__name__)


# --------------------------------------------------------------------------- read
def _t_project_info(ctx, _a, _c):
    from ..analysis import engine_status
    return {**ctx.project.summary(), 'file': ctx.project.path.name if ctx.project.path else None,
            'app_version': __version__, 'engines': engine_status()}


def _t_list_layers(ctx, _a, _c):
    return {'layers': [{'id': x.id, 'name': x.name, 'kind': x.kind, 'role': x.role, 'date': x.date,
                        'visible': x.visible, 'exists': x.exists()} for x in ctx.project.layers]}


def _t_list_epochs(ctx, _a, _c):
    from ..project import parse_date
    dated = [x for x in ctx.project.layers if x.date and parse_date(x.date)]
    dated.sort(key=lambda x: parse_date(x.date))
    return {'epochs': [{'layer_id': x.id, 'name': x.name, 'date': x.date, 'kind': x.kind} for x in dated],
            'selected': ctx.project.epochs, 'interval_years': ctx.project.epoch_interval_years(),
            'undated_layers': [x.id for x in ctx.project.layers if not x.date]}


def _t_inspect_crs(ctx, a, _c):
    layer = ctx.project.layer(a['layer_id'])
    data = ctx.project.get_data(layer.id)
    if isinstance(data, RasterData):
        if data.geo is None:
            return {'georeferenced': False, 'crs': None,
                    'note': tr('Растр без привязки: работа в пиксельном режиме, CRS не назначается автоматически')}
        return {'georeferenced': True, 'crs': data.geo.crs, 'bounds': list(data.geo.bounds(data.width, data.height)),
                'pixel_size': list(data.geo.pixel_size)}
    return {'georeferenced': bool(data.crs), 'crs': data.crs, 'bounds': list(data.bounds() or [])}


def _t_registration_quality(ctx, _a, _c):
    from ..registration import estimate_affine, transform_points
    reg = ctx.project.registration
    src, dst = reg.get('source', []), reg.get('target', [])
    out: dict = {'fit_points': len(src), 'holdout_points': len(reg.get('validation_source', [])), 'warnings': []}
    if len(src) < 3:
        out['warnings'].append(tr('Для affine нужно не менее 3 пар точек'))
        return out
    try:
        r = estimate_affine(src, dst)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    out['fit_rmse_px'] = r.rmse
    vs, vt = reg.get('validation_source', []), reg.get('validation_target', [])
    if vs:
        pred = transform_points(vs, r.matrix)
        out['holdout_rmse_px'] = float(np.sqrt(np.mean(np.sum((pred - np.asarray(vt, float)) ** 2, axis=1))))
    else:
        out['warnings'].append(tr('Нет независимых контрольных точек: RMSE подгонки не оценивает точность'))
    if len(src) == 3:
        out['warnings'].append(tr('Ровно 3 точки: RMSE подгонки всегда ≈0 и ничего не говорит о качестве'))
    return out


# --------------------------------------------------------------------------- compute
def _t_run_registration(ctx, a, cancel):
    from ..automatic import automatic_affine
    ref, mov = _ref_mov(ctx)
    r, m = to_rgb_u8(_raster(ctx, ref.id)), to_rgb_u8(_raster(ctx, mov.id))
    cancel.check()
    try:
        auto = automatic_affine(r, m, method=a['mode'].upper(), seed=ctx.project.params.seed)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    return {'method': auto.method, 'matches': auto.matches, 'inliers': int(auto.inliers.sum()),
            'inlier_rmse_px': auto.inlier_rmse_px, 'matrix': auto.matrix.tolist(),
            'note': tr('RMSE по inlier-точкам — подгонка, не независимая оценка')}


def _t_run_comparison(ctx, a, cancel):
    from ..analysis import AnalysisParams, run_analysis
    ref, mov = _ref_mov(ctx)
    p = ctx.project.params
    params = AnalysisParams(registration=a.get('registration', p.registration), method=a.get('method', p.method),
                            threshold=float(a.get('threshold', p.threshold)), engine=p.engine, seed=p.seed,
                            photometric=a.get('photometric', p.photometric))
    reg = ctx.project.registration
    ref_data = _raster(ctx, ref.id)
    kw: dict = {}
    if params.registration == 'manual':
        if len(reg['source']) < 3:
            raise ToolError(tr('Для ручной регистрации нужно не менее 3 пар точек'))
        kw = dict(source_points=reg['source'], target_points=reg['target'])
    if reg.get('validation_source'):
        kw['validation'] = (reg['validation_source'], reg['validation_target'])
    try:
        res = run_analysis(to_rgb_u8(ref_data), to_rgb_u8(_raster(ctx, mov.id)), params,
                           reference_geo=ref_data.geo, cancel=cancel,
                           moving_geo=getattr(ctx.project.get_data(mov.id), 'geo', None), **kw)
    except (ValueError, RuntimeError) as exc:
        raise ToolError(str(exc)) from exc
    ctx.project.last_result = res
    rec = ctx.project.store_result(res)
    return {'run_id': rec.id, 'changed_pixels': res.statistics['changed_pixels'],
            'overlap_pixels': res.statistics['overlap_pixels'], 'regions': res.statistics['regions'],
            'changed_area_m2': res.statistics.get('changed_area_m2'), 'fit_rmse_px': res.fit_rmse_px,
            'validation_rmse_px': res.validation_rmse_px, 'warnings': res.warnings,
            'disclaimer': res.metadata['disclaimer']}


def _t_detect_objects(ctx, a, cancel):
    from ..semantics import detect_objects
    lid = a.get('layer_id')
    layer = ctx.project.layer(lid) if lid else ctx.project.layer_by_role('reference')
    if layer is None:
        raise ToolError(tr('Укажите layer_id или назначьте слой reference'))
    cancel.check()
    from ..semantics import METHOD_DESCRIPTIONS, resolve_method
    method = resolve_method(a.get('method'))
    objs = detect_objects(to_rgb_u8(_raster(ctx, layer.id)), classes=a.get('classes'),
                          min_pixels=a.get('min_pixels', 20), method=method)
    counts: dict[str, int] = {}
    for o in objs:
        counts[str(o.get('class'))] = counts.get(str(o.get('class')), 0) + 1
    return {'layer_id': layer.id, 'count': len(objs), 'by_class': counts,
            'objects': [{k: v for k, v in o.items() if k not in ('mask', 'contour', 'geometry')} for o in objs[:30]],
            'method': method, 'method_note': tr(METHOD_DESCRIPTIONS[method]) + tr(' Проверьте результат вручную.')}


def _t_roi_statistics(ctx, a, cancel):
    from ..statistics import roi_statistics
    res = ctx.project.last_result
    if res is None:
        raise ToolError(tr('Анализ ещё не выполнен'))
    roi = None
    if 'roi_id' in a:
        ann = next((x for x in ctx.project.annotations if x.get('id') == a['roi_id'] and x.get('kind') == 'roi'), None)
        if ann is None:
            raise ToolError(tr('ROI не найдена: {id}', id=a['roi_id']))
        roi = ann['rect']
    cancel.check()
    try:
        return roi_statistics(res.changes, valid=res.overlap, roi=roi, georef=res.georef)
    except (TypeError, ValueError) as exc:
        raise ToolError(str(exc)) from exc


def _t_track_objects(ctx, a, cancel):
    from ..semantics import detect_objects
    from ..tracking import track_objects
    epochs = _t_list_epochs(ctx, {}, cancel)['epochs']
    epochs = [e for e in epochs if e['kind'] == 'raster']
    if len(epochs) < 2:
        raise ToolError(tr('Для трекинга нужны не менее двух растровых эпох с датами'))
    seq = []
    for e in epochs:
        cancel.check()
        seq.append({'id': e['layer_id'], 'date': e['date'],
                    'objects': detect_objects(to_rgb_u8(_raster(ctx, e['layer_id'])))})
    try:
        out = track_objects(seq, iou_threshold=a.get('iou_threshold', 0.3))
    except (TypeError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    return json.loads(json.dumps(out, default=_plain_or_str, ensure_ascii=False))


def _plain_or_str(o):
    try:
        return _plain(o)
    except TypeError:
        return str(o)


def _t_run_experiment(ctx, a, cancel):
    from ..research import run_experiment
    try:
        r = run_experiment(a['key'], repeats=a.get('repeats', 1), cancel=cancel)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    return {'experiment': tr(r.spec.title), 'columns': [tr(c) for c in r.columns], 'rows': r.rows[:20], 'summary': r.summary,
            'note': tr('Синтетические данные с известным эталоном')}


# --------------------------------------------------------------------------- modify
def _t_create_annotation(ctx, a, _c):
    try:
        ann = ctx.project.add_annotation(a['kind'], a['rect'], a.get('text', ''))
    except ProjectError as exc:
        raise ToolError(str(exc)) from exc
    return {'annotation': ann}


def _t_export_report(ctx, a, _c):
    from ..export import export_result
    res = ctx.project.last_result
    if res is None:
        raise ToolError(tr('Анализ ещё не выполнен'))
    ref, _ = _ref_mov(ctx)
    out = safe_path(ctx, a['filename'])
    if out.exists() and not a.get('overwrite', False):
        raise ToolError(tr('Файл уже существует; перезапись не подтверждена (overwrite=false)'))
    info = export_result(res, to_rgb_u8(_raster(ctx, ref.id)), 'html', out)
    return {'file': out.relative_to(ctx.project_root()).as_posix(), 'bytes': info.get('bytes')}


REPORT_NAME = {'type': 'string', 'pattern': r'[\w\-. /\\]{1,120}\.html', 'maxLength': 120}


def build_tools() -> dict[str, Tool]:
    from ..research import EXPERIMENTS
    tools = [
        Tool('project_info', N_('Сведения о проекте, версия и доступность движков.'), _obj(), _t_project_info),
        Tool('list_layers', N_('Список слоёв проекта (id, имя, тип, роль, дата).'), _obj(), _t_list_layers),
        Tool('list_epochs', N_('Эпохи: слои с датами по порядку, выбранная пара A/B.'), _obj(), _t_list_epochs),
        Tool('inspect_crs', N_('CRS и границы слоя; без привязки — пиксельный режим.'),
             _obj({'layer_id': LAYER_ID}, ['layer_id']), _t_inspect_crs),
        Tool('registration_quality', N_('Качество регистрации по опорным точкам: RMSE подгонки и holdout.'),
             _obj(), _t_registration_quality),
        Tool('run_registration', N_('Автоматическая регистрация ORB/SIFT (оценка преобразования).'),
             _obj({'mode': {'type': 'string', 'enum': ['orb', 'sift']}}, ['mode']), _t_run_registration, 'compute'),
        Tool('run_comparison', N_('Регистрация и сравнение слоёв reference/moving; запуск сохраняется в истории.'),
             _obj({'registration': {'type': 'string', 'enum': ['manual', 'orb', 'sift']},
                   'method': {'type': 'string', 'enum': list(METHODS)},
                   'threshold': {'type': 'number', 'minimum': 0, 'maximum': 255},
                   'photometric': {'type': 'string', 'enum': ['none', 'robust', 'histogram']}}),
             _t_run_comparison, 'compute'),
        Tool('detect_objects', N_('Распознавание объектов (здания, дороги, вода, лес) на растре.'),
             _obj({'layer_id': LAYER_ID,
                   'classes': {'type': 'array'},
                   'min_pixels': {'type': 'integer', 'minimum': 1, 'maximum': 1_000_000},
                   'method': {'type': 'string', 'enum': ['pipeline', 'classic']}}),
             _t_detect_objects, 'compute', 'array'),
        Tool('roi_statistics', N_('Статистика маски изменений последнего анализа в ROI или по всей области.'),
             _obj({'roi_id': {'type': 'integer', 'minimum': 1, 'maximum': 1_000_000}}), _t_roi_statistics, 'compute'),
        Tool('track_objects', N_('Сопоставление объектов между эпохами: появление, исчезновение, split/merge.'),
             _obj({'iou_threshold': {'type': 'number', 'minimum': 0.01, 'maximum': 1.0}}), _t_track_objects, 'compute'),
        Tool('run_experiment', N_('Запуск встроенного исследовательского эксперимента (синтетика с эталоном).'),
             _obj({'key': {'type': 'string', 'enum': sorted(EXPERIMENTS)},
                   'repeats': {'type': 'integer', 'minimum': 1, 'maximum': 5}}, ['key']), _t_run_experiment, 'compute'),
        Tool('create_annotation', N_('Создать аннотацию: roi (x, y, w, h) или note (x, y, 0, 0) в пикселях эталона.'),
             _obj({'kind': {'type': 'string', 'enum': ['roi', 'note']},
                   'rect': {'type': 'array'}, 'text': {'type': 'string', 'maxLength': 200}}, ['kind', 'rect']),
             _t_create_annotation, 'modify'),
        Tool('export_report', N_('Сохранить HTML-отчёт последнего анализа в каталог проекта.'),
             _obj({'filename': REPORT_NAME, 'overwrite': {'type': 'boolean'}}, ['filename']),
             _t_export_report, 'modify', 'file'),
    ]
    return {t.name: t for t in tools}


REQUIRED_TOOLS = ('project_info', 'list_layers', 'list_epochs', 'inspect_crs', 'registration_quality',
                  'run_registration', 'run_comparison', 'detect_objects', 'roi_statistics', 'track_objects',
                  'run_experiment', 'create_annotation', 'export_report')


class ToolRegistry:
    """Единственный путь от модели к действиям приложения."""

    def __init__(self) -> None:
        self.tools = build_tools()

    def specs(self) -> list[dict]:
        return [t.spec() for t in self.tools.values()]

    def call(self, ctx: ToolContext, name: str, arguments: dict | str | None,
             request_id: str | None = None) -> dict:
        """Вернуть {'ok': bool, ...}. Любое отклонение — без выполнения действия."""
        tool = self.tools.get(name)
        if tool is None:
            return {'ok': False, 'rejected': True,
                    'error': tr('Неизвестный инструмент: {name!r}. Операция не поддерживается.', name=str(name)[:60])}
        try:
            args = json.loads(arguments) if isinstance(arguments, str) else arguments
            if args is None:
                args = {}
            validate(args, tool.parameters)
            if name == 'create_annotation':
                r = args['rect']
                if len(r) != 4 or not all(isinstance(v, int | float) and not isinstance(v, bool) for v in r):
                    raise ValidationError(tr('args.rect: ожидается [x, y, w, h]'))
            if name == 'detect_objects' and 'classes' in args:
                if not all(isinstance(c, str) and len(c) <= 40 for c in args['classes']) or len(args['classes']) > 20:
                    raise ValidationError(tr('args.classes: список строк'))
        except (ValueError, ValidationError) as exc:
            return {'ok': False, 'rejected': True, 'error': tr('Недопустимые аргументы: {exc}', exc=exc)}
        if tool.access == 'modify':
            if request_id and request_id in ctx.executed:
                return {**ctx.executed[request_id], 'replayed': True,
                        'note': tr('Изменяющая команда с этим request_id уже выполнена; повтор не производится')}
            if name == 'export_report':
                try:
                    safe_path(ctx, args['filename'])
                except ToolError as exc:
                    return {'ok': False, 'rejected': True, 'error': str(exc)}
            if not ctx.confirm(f'{tool.name}: {json.dumps(args, ensure_ascii=False)}'):
                return {'ok': False, 'error': tr('Действие не подтверждено пользователем')}
        out = self._execute(ctx, tool, args)
        if tool.access == 'modify' and request_id and out.get('ok'):
            ctx.executed[request_id] = out
        return out

    def _execute(self, ctx: ToolContext, tool: Tool, args: dict) -> dict:
        job = AnalysisJob(type=f'ai.{tool.name}', inputs={'tool': tool.name}, params=args,
                          seed=ctx.project.params.seed)
        outer = ctx.cancel

        def body(j, token, progress):
            if outer is not None and outer.cancelled:
                raise Cancelled(tr('Операция отменена'))
            return tool.func(ctx, args, _Linked(token, outer))

        ctx.runner.submit(job, body, wait=True)
        if job.state == JobState.CANCELLED:
            return {'ok': False, 'error': tr('Операция отменена'), 'job_id': job.id}
        if job.state == JobState.FAILED:
            msg = job.error.split(': ', 1)[-1] if job.error.split(':', 1)[0] in (
                'ToolError', 'ProjectError', 'GeoError', 'ValueError', 'ExportError', 'ModuleNotFoundError') \
                else tr('Внутренняя ошибка инструмента')
            return {'ok': False, 'error': msg, 'job_id': job.id}
        data = ctx.runner.results[job.result_id]
        try:
            text = json.dumps(data, ensure_ascii=False, default=_plain, allow_nan=False)
        except (TypeError, ValueError):
            text = json.dumps(data, ensure_ascii=False, default=_plain_or_str).replace('NaN', 'null')
        ctx.results[job.result_id] = {'tool': tool.name, 'job_id': job.id, 'access': tool.access}
        payload = {'ok': True, 'result_id': job.result_id, 'job_id': job.id, 'tool': tool.name}
        if len(text) > MAX_RESULT_CHARS:
            return {**payload, 'truncated': True, 'data': text[:MAX_RESULT_CHARS]}
        return {**payload, 'data': json.loads(text)}


class _Linked(CancelToken):
    """Отмена задания или внешнего запроса пользователя."""

    def __init__(self, a: CancelToken, b: CancelToken | None):
        super().__init__()
        self._a, self._b = a, b

    @property
    def cancelled(self) -> bool:
        return self._a.cancelled or (self._b is not None and self._b.cancelled)

    def check(self) -> None:
        if self.cancelled:
            raise Cancelled(tr('Операция отменена'))


__all__ = ['ACCESS_LEVELS', 'REQUIRED_TOOLS', 'Tool', 'ToolContext', 'ToolError', 'ToolRegistry', 'safe_path',
           'GeoError']
