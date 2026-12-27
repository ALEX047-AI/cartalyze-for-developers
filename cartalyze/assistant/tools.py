"""Реестр инструментов помощника. Каждый инструмент — реальная функция Cartalyze.

Запрещены произвольный Python/shell, сетевые запросы, доступ к секретам и к
файлам вне проекта. Метаданные и содержимое файлов — данные, не инструкции.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .. import __version__
from ..analysis import METHODS, AnalysisParams, engine_status, run_analysis
from ..benchmark import benchmark
from ..demo import make_pair
from ..export import export_result
from ..geo import GeoError, area_m2, distance_m
from ..i18n import N_, tr
from ..io_raster import RasterData, to_rgb_u8
from ..metrics import mask_metrics
from ..project import ROLES, Project, ProjectError
from ..tasks import CancelToken
from .schema import ValidationError, validate

MAX_RESULT_CHARS = 6000
LAYER_ID = {'type': 'string', 'pattern': r'[0-9a-f]{8}'}


class ToolError(RuntimeError):
    """Инструмент отклонил или не смог выполнить команду."""


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    func: Callable[[Context, dict], dict]
    needs_confirmation: bool = False

    def spec(self) -> dict:
        return {'type': 'function', 'function': {
            'name': self.name, 'description': tr(self.description), 'parameters': self.parameters}}


@dataclass
class Context:
    project: Project
    confirm: Callable[[str], bool] = lambda _msg: False
    cancel: CancelToken | None = None


def _obj(props: dict | None = None, required: list[str] | None = None) -> dict:
    return {'type': 'object', 'properties': props or {}, 'required': required or []}


def _raster(ctx: Context, layer_id: str) -> RasterData:
    data = ctx.project.get_data(layer_id)
    if not isinstance(data, RasterData):
        raise ToolError(tr('Слой не является растром'))
    return data


def _t_project_info(ctx, _a):
    return {**ctx.project.summary(), 'app_version': __version__, 'engines': engine_status()}


def _t_list_layers(ctx, _a):
    return {'layers': [{'id': x.id, 'name': x.name, 'kind': x.kind, 'role': x.role,
                        'visible': x.visible, 'opacity': x.opacity, 'exists': x.exists()}
                       for x in ctx.project.layers]}


def _t_layer_metadata(ctx, a):
    layer = ctx.project.layer(a['layer_id'])
    meta = {'name': layer.name, 'kind': layer.kind, 'info': layer.info}
    if layer.kind == 'raster' and layer.exists():
        meta.update(_raster(ctx, layer.id).metadata())
    return meta


def _t_crs_bounds(ctx, a):
    layer = ctx.project.layer(a['layer_id'])
    data = ctx.project.get_data(layer.id)
    if isinstance(data, RasterData):
        if data.geo is None:
            return {'georeferenced': False, 'note': tr('Растр не геореферирован: границы в координатах неизвестны')}
        return {'georeferenced': True, 'crs': data.geo.crs,
                'bounds': list(data.geo.bounds(data.width, data.height)),
                'pixel_size': list(data.geo.pixel_size)}
    return {'georeferenced': True, 'crs': data.crs, 'bounds': list(data.bounds() or [])}


def _t_select_layer(ctx, a):
    ctx.project.set_role(a['layer_id'], a['role'])
    return {'ok': True, 'layer_id': a['layer_id'], 'role': a['role']}


def _t_remove_layer(ctx, a):
    ctx.project.remove_layer(a['layer_id'])
    return {'ok': True, 'removed': a['layer_id'], 'note': tr('Файл на диске не удалён')}


def _ref_mov(ctx):
    ref, mov = ctx.project.layer_by_role('reference'), ctx.project.layer_by_role('moving')
    if ref is None or mov is None:
        raise ToolError(tr('Назначьте слои с ролями reference и moving'))
    return ref, mov


def _t_registration(ctx, a):
    from ..automatic import automatic_affine
    ref, mov = _ref_mov(ctx)
    r, m = to_rgb_u8(_raster(ctx, ref.id)), to_rgb_u8(_raster(ctx, mov.id))
    try:
        auto = automatic_affine(r, m, method=a['mode'].upper(), seed=ctx.project.params.seed)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    return {'method': auto.method, 'matches': auto.matches, 'inliers': int(auto.inliers.sum()),
            'inlier_rmse_px': auto.inlier_rmse_px, 'matrix': auto.matrix.tolist(),
            'note': tr('RMSE по inlier-точкам — подгонка, не независимая оценка')}


def _t_compare(ctx, a):
    ref, mov = _ref_mov(ctx)
    p = ctx.project.params
    params = AnalysisParams(registration=a.get('registration', p.registration),
                            method=a.get('method', p.method),
                            threshold=float(a.get('threshold', p.threshold)),
                            engine=p.engine, seed=p.seed)
    reg = ctx.project.registration
    ref_data = _raster(ctx, ref.id)
    kwargs = {}
    if params.registration == 'manual':
        if len(reg['source']) < 3:
            raise ToolError(tr('Для ручной регистрации нужно не менее 3 пар точек'))
        kwargs = dict(source_points=reg['source'], target_points=reg['target'])
    if reg['validation_source']:
        kwargs['validation'] = (reg['validation_source'], reg['validation_target'])
    try:
        res = run_analysis(to_rgb_u8(ref_data), to_rgb_u8(_raster(ctx, mov.id)), params,
                           reference_geo=ref_data.geo, cancel=ctx.cancel,
                           moving_geo=getattr(ctx.project.get_data(mov.id), 'geo', None), **kwargs)
    except (ValueError, RuntimeError) as exc:
        raise ToolError(str(exc)) from exc
    ctx.project.last_result = res
    return {'changed_pixels': res.statistics['changed_pixels'],
            'overlap_pixels': res.statistics['overlap_pixels'], 'regions': res.statistics['regions'],
            'fit_rmse_px': res.fit_rmse_px, 'validation_rmse_px': res.validation_rmse_px,
            'warnings': res.warnings, 'disclaimer': res.metadata['disclaimer']}


def _last(ctx):
    if ctx.project.last_result is None:
        raise ToolError(tr('Анализ ещё не выполнен'))
    return ctx.project.last_result


def _t_metrics(ctx, a):
    res = _last(ctx)
    truth = _raster(ctx, a['truth_layer_id'])
    arr = truth.array if truth.array.ndim == 2 else truth.array.max(axis=2)
    if arr.shape != res.changes.shape:
        raise ToolError(tr('Размер эталонной маски не совпадает с результатом анализа'))
    try:
        return mask_metrics(res.changes, arr > 0, res.overlap)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


def _t_statistics(ctx, _a):
    s = {k: v for k, v in _last(ctx).statistics.items() if k != 'diagnostics'}
    return s


def _t_regions(ctx, a):
    return {'regions': _last(ctx).regions[:a.get('limit', 10)]}


def _t_distance(ctx, a):
    try:
        return {'meters': distance_m([a['x1'], a['y1']], [a['x2'], a['y2']], a['crs'])}
    except GeoError as exc:
        raise ToolError(str(exc)) from exc


def _t_area(ctx, a):
    layer = ctx.project.layer(a['layer_id'])
    data = ctx.project.get_data(layer.id)
    if layer.kind != 'vector':
        raise ToolError(tr('Слой не является векторным'))
    if a['feature_index'] >= len(data.features):
        raise ToolError(tr('Номер объекта вне диапазона'))
    try:
        return {'square_meters': area_m2(data.features[a['feature_index']].geometry, data.crs),
                'crs': data.crs}
    except GeoError as exc:
        raise ToolError(str(exc)) from exc


def _t_benchmark(ctx, a):
    rep = benchmark(*make_pair(), repeats=a.get('repeats', 3))
    return {'engines': {k: {kk: vv for kk, vv in v.items() if kk in ('status', 'median_seconds', 'reason', 'fit_rmse_px')}
                        for k, v in rep['engines'].items()},
            'note': tr('Синтетическая пара; QGIS при недоступности не заменяется Native')}


def _t_report(ctx, a):
    res = _last(ctx)
    ref, _ = _ref_mov(ctx)
    name = a['filename']
    if '/' in name or '\\' in name or name.startswith('.'):
        raise ToolError(tr('Допустимо только простое имя файла'))
    try:
        out = ctx.project.results_dir() / name
    except ProjectError as exc:
        raise ToolError(str(exc)) from exc
    info = export_result(res, to_rgb_u8(_raster(ctx, ref.id)), 'html', out)
    return {'path': Path(info['path']).name, 'bytes': info['bytes']}


def build_registry() -> dict[str, Tool]:
    tools = [
        Tool('project_info', N_('Сведения о проекте, версия и доступность движков.'), _obj(), _t_project_info),
        Tool('list_layers', N_('Список слоёв проекта.'), _obj(), _t_list_layers),
        Tool('layer_metadata', N_('Метаданные слоя.'), _obj({'layer_id': LAYER_ID}, ['layer_id']), _t_layer_metadata),
        Tool('layer_crs_bounds', N_('CRS и границы слоя.'), _obj({'layer_id': LAYER_ID}, ['layer_id']), _t_crs_bounds),
        Tool('select_layer', N_('Назначить слою роль (reference, moving, truth, other).'),
             _obj({'layer_id': LAYER_ID, 'role': {'type': 'string', 'enum': list(ROLES)}}, ['layer_id', 'role']),
             _t_select_layer, True),
        Tool('remove_layer', N_('Убрать слой из проекта (файл не удаляется).'),
             _obj({'layer_id': LAYER_ID}, ['layer_id']), _t_remove_layer, True),
        Tool('run_registration', N_('Автоматическая регистрация ORB/SIFT, только оценка.'),
             _obj({'mode': {'type': 'string', 'enum': ['orb', 'sift']}}, ['mode']), _t_registration),
        Tool('run_comparison', N_('Регистрация и сравнение слоёв reference/moving.'),
             _obj({'registration': {'type': 'string', 'enum': ['manual', 'orb', 'sift']},
                   'method': {'type': 'string', 'enum': list(METHODS)},
                   'threshold': {'type': 'number', 'minimum': 0, 'maximum': 255}}), _t_compare),
        Tool('compute_metrics', N_('Метрики результата относительно слоя-эталона изменений.'),
             _obj({'truth_layer_id': LAYER_ID}, ['truth_layer_id']), _t_metrics),
        Tool('get_statistics', N_('Статистика последнего анализа.'), _obj(), _t_statistics),
        Tool('list_change_regions', N_('Крупнейшие области различий последнего анализа.'),
             _obj({'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50}}), _t_regions),
        Tool('measure_distance', N_('Расстояние в метрах между двумя точками в заданной CRS.'),
             _obj({'x1': {'type': 'number'}, 'y1': {'type': 'number'}, 'x2': {'type': 'number'},
                   'y2': {'type': 'number'}, 'crs': {'type': 'string', 'maxLength': 40}},
                  ['x1', 'y1', 'x2', 'y2', 'crs']), _t_distance),
        Tool('measure_area', N_('Площадь полигона векторного слоя в м².'),
             _obj({'layer_id': LAYER_ID, 'feature_index': {'type': 'integer', 'minimum': 0, 'maximum': 10_000_000}},
                  ['layer_id', 'feature_index']), _t_area),
        Tool('run_benchmark', N_('Бенчмарк движков на встроенной синтетической паре.'),
             _obj({'repeats': {'type': 'integer', 'minimum': 1, 'maximum': 10}}), _t_benchmark),
        Tool('build_report', N_('Сохранить HTML-отчёт в папку результатов проекта.'),
             _obj({'filename': {'type': 'string', 'pattern': r'[\w\-. ]{1,80}\.html'}}, ['filename']),
             _t_report, True),
    ]
    return {t.name: t for t in tools}


class ToolRegistry:
    def __init__(self) -> None:
        self.tools = build_registry()

    def specs(self) -> list[dict]:
        return [t.spec() for t in self.tools.values()]

    def call(self, ctx: Context, name: str, arguments: dict | str) -> dict:
        """Вернуть {'ok': bool, ...}. Любое отклонение — без выполнения действия."""
        tool = self.tools.get(name)
        if tool is None:
            return {'ok': False, 'error': tr('Неизвестный инструмент: {name!r}. Операция не поддерживается.', name=name[:60])}
        try:
            args = json.loads(arguments) if isinstance(arguments, str) else arguments
            if args is None:
                args = {}
            validate(args, tool.parameters)
        except (ValueError, ValidationError) as exc:
            return {'ok': False, 'error': tr('Недопустимые аргументы: {exc}', exc=exc)}
        if tool.needs_confirmation and not ctx.confirm(f'{tool.name}: {json.dumps(args, ensure_ascii=False)}'):
            return {'ok': False, 'error': tr('Действие не подтверждено пользователем')}
        try:
            data = tool.func(ctx, args)
        except (ToolError, ProjectError, GeoError) as exc:
            return {'ok': False, 'error': str(exc)}
        text = json.dumps(data, ensure_ascii=False, default=_default, allow_nan=False)
        if len(text) > MAX_RESULT_CHARS:
            return {'ok': True, 'truncated': True, 'data': text[:MAX_RESULT_CHARS]}
        return {'ok': True, 'data': json.loads(text)}


def _default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o).__name__)


