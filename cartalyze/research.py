"""Реестр исследовательских экспериментов: что запускается, с какими параметрами, как показать итог.

Все эксперименты используют синтетические данные с известным эталоном; реальных карт среди них нет.
Результаты не подгоняются: пороги фиксированы в коде экспериментов P4.x.
"""
from __future__ import annotations

import csv
import importlib
import json
import platform
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import __version__
from .i18n import N_, language, tr
from .tasks import CancelToken

DATA_NOTE = N_('Синтетические данные с известным эталоном; на реальных картах метод не оценивался.')


@dataclass(frozen=True)
class ExperimentSpec:
    key: str
    title: str
    algorithm: str
    description: str
    seeds: str


EXPERIMENTS: dict[str, ExperimentSpec] = {s.key: s for s in (
    ExperimentSpec('stress', N_('Стресс-испытания (P4.6)'), 'baseline, refined, matched, adaptive',
                   N_('12 сценариев (смещение, поворот, масштаб, шум, слабый контраст, без изменений) × 3 seed; '
                   'ручная регистрация по точным точкам.'), '101, 202, 303'),
    ExperimentSpec('benchmark', N_('Бенчмарк движков'), N_('Native (OpenCV) и QGIS/GDAL, ручная регистрация'),
                   N_('Демонстрационная пара 480×320: время, RMSE, маски; QGIS при недоступности не заменяется.'), N_('нет (детерминировано)')),
    ExperimentSpec('interpolation', N_('Компенсация интерполяции (P4.4)'), 'baseline, refined, matched',
                   N_('Сравнение метода matched с базовым при известной билинейной интерполяции.'), '42'),
    ExperimentSpec('adaptive', N_('Адаптивный метод (P4.5)'), 'baseline, refined, matched, adaptive',
                   N_('Адаптивный порог по оценке остаточного шума; эталон только для оценки.'), '42'),
    ExperimentSpec('photometric', N_('Яркость, контраст и палитра (CT-13)'), N_('нормализация none/robust/histogram × baseline/adaptive'),
                   N_('Доля ложных различий при глобальных изменениях яркости, контраста, канальной палитры и шуме на карте '
                   'без реальных изменений. Точные аффинные модели — оптимистичный случай.'), N_('1000 + номер повтора')),
    ExperimentSpec('refinement', N_('Уточнение маски (P4.3)'), 'baseline, refined',
                   N_('Подавление малых остаточных различий медианой и минимальной площадью.'), '42'),
)}


@dataclass
class ResearchResult:
    spec: ExperimentSpec
    repeats: int
    columns: list[str]
    rows: list[list]
    summary: list[str]
    report: dict
    meta: dict = field(default_factory=dict)

    def header(self) -> str:
        return tr('{title}\nАлгоритм: {algorithm}\nПовторов: {repeats}; seed: {seeds}\nДанные: {data}',
                  title=tr(self.spec.title), algorithm=tr(self.spec.algorithm), repeats=self.repeats,
                  seeds=tr(self.spec.seeds), data=tr(DATA_NOTE))


def _fmt(v):
    return round(v, 4) if isinstance(v, float) else v


def _flatten_cases(report: dict, methods: list[str]) -> tuple[list[str], list[list]]:
    cols = [N_('Сценарий'), N_('Метод'), 'IoU', N_('ложные пиксели (FP)'), N_('пропущенные (FN)'), N_('время, с')]
    rows = []
    for case, data in report['cases'].items():
        for m in methods:
            if m in data:
                d = data[m]
                rows.append([case, m, _fmt(d.get('iou')), d.get('fp'), d.get('fn'), _fmt(d.get('median_seconds'))])
    return cols, rows


def _summ_iou(rows: list[list], method_col: int = 1, iou_col: int = 2) -> list[str]:
    by: dict[str, list[float]] = {}
    for r in rows:
        if r[iou_col] is not None:
            by.setdefault(r[method_col], []).append(r[iou_col])
    return [tr('Простое среднее IoU ({m}): {v:.4f} по {n} строкам таблицы (строки без IoU пропущены; '
               'не равно усреднению в отчёте P4.6)', m=m, v=np.mean(v), n=len(v)) for m, v in by.items()]


def _photometric(repeats: int, cancel: CancelToken):
    """Карта без реальных изменений + глобальное искажение; все найденные различия — ложные."""
    from .analysis import AnalysisParams, run_analysis
    from .demo import make_pair
    ref, _, src, dst = make_pair()
    scen = {
        N_('контраст 0.85x+12'): lambda a, g: np.clip(a.astype(np.int16) * 0.85 + 12, 0, 255).astype(np.uint8),
        N_('яркость ×0.7'): lambda a, g: (a * 0.7).astype(np.uint8),
        N_('сдвиг яркости +25'): lambda a, g: np.clip(a.astype(np.int16) + 25, 0, 255).astype(np.uint8),
        N_('шум σ=6'): lambda a, g: np.clip(a + g.normal(0, 6, a.shape), 0, 255).astype(np.uint8),
        N_('перестановка каналов'): lambda a, g: a[..., ::-1].copy(),
    }
    rows, report = [], []
    for name, f in scen.items():
        for rep in range(repeats):
            seed = 1000 + rep
            mov = f(ref, np.random.default_rng(seed))
            for method in ('baseline', 'adaptive'):
                for mode in ('none', 'robust', 'histogram'):
                    cancel.check()
                    t0 = time.perf_counter()
                    r = run_analysis(ref, mov, AnalysisParams(method=method, photometric=mode), src, dst)
                    fp = float(r.changes.astype(bool).mean())
                    rows.append([tr(name), method, mode, seed, fp, _fmt(time.perf_counter() - t0)])
                    report.append({'scenario': tr(name), 'method': method, 'photometric': mode, 'seed': seed, 'fp_fraction': fp})
    cols = [N_('Сценарий'), N_('Метод'), N_('Нормализация'), 'seed', N_('Доля ложных различий'), N_('время, с')]
    for r in rows:
        r[4] = round(r[4], 5)
    return cols, rows, {'rows': report}


def run_experiment(key: str, repeats: int = 3, cancel: CancelToken | None = None) -> ResearchResult:
    if key not in EXPERIMENTS:
        raise ValueError(tr('Неизвестный эксперимент: {key}', key=key))
    if not isinstance(repeats, int) or not 1 <= repeats <= 10:
        raise ValueError(tr('Число повторов: от 1 до 10'))
    cancel = cancel or CancelToken()
    spec = EXPERIMENTS[key]
    started = time.strftime('%Y-%m-%dT%H:%M:%S')
    cancel.check()
    if key == 'stress':
        report = importlib.import_module('cartalyze.stress_experiment').evaluate(repeats=repeats)
        cols = [N_('Сценарий'), 'seed', N_('Метод'), 'TP', 'FP', 'FN', 'IoU', 'Recall', N_('доля FP'), N_('время, с')]
        rows = [[r['case'], r['seed'], m, d['tp'], d['fp'], d['fn'], _fmt(d['iou']), _fmt(d['recall']),
                 _fmt(d['false_positive_rate']), _fmt(d['median_seconds'])]
                for r in report['rows'] for m, d in r['methods'].items()]
        summary = _summ_iou([[r[0], r[2], r[6]] for r in rows])
    elif key == 'benchmark':
        from .benchmark import benchmark
        from .demo import make_pair
        report = benchmark(*make_pair(), repeats=repeats)
        cols = [N_('Движок'), N_('Статус'), N_('медиана, с'), N_('RMSE подгонки, пикс.'), N_('пикс. различий'), N_('Причина')]
        rows = [[n, e['status'], _fmt(e.get('median_seconds')), _fmt(e.get('fit_rmse_px')), e.get('changed_pixels'),
                 e.get('reason', '')] for n, e in report['engines'].items()]
        c = report.get('comparison')
        summary = ([tr('Сравнение движков на одной паре: IoU масок {iou}, расхождение перекрытия {px} пикс. '
                       'Это один синтетический случай и не доказывает эквивалентность.',
                       iou=c['change_mask_iou'], px=c['overlap_disagreement_pixels'])]
                   if c else [tr('QGIS недоступен: сравнение движков не выполнялось.')])
    elif key == 'photometric':
        cols, rows, report = _photometric(repeats, cancel)
        worst = {}
        for r in rows:
            worst.setdefault((r[1], r[2]), []).append(r[4])
        summary = [tr('{method} / нормализация {mode}: средняя доля ложных различий {v:.2f} %',
                      method=k[0], mode=k[1], v=sum(v) / len(v) * 100)
                   for k, v in worst.items()]
        summary.append(tr('Перестановка каналов нормализацией не исправляется и может ухудшаться: оформление карты — отдельная задача.'))
    else:
        mod = importlib.import_module(f'cartalyze.{key}_experiment')
        report = mod.evaluate(repeats=repeats)
        methods = ['baseline', 'refined', 'matched', 'adaptive']
        cols, rows = _flatten_cases(report, methods)
        summary = _summ_iou(rows)
    cancel.check()
    meta = {'cartalyze_version': __version__, 'started': started, 'python': platform.python_version(),
            'numpy': np.__version__, 'opencv': cv2.__version__, 'repeats': repeats,
            'reproducibility': tr('Фиксированные seed; времена зависят от оборудования.')}
    return ResearchResult(spec, repeats, cols, rows, summary, report, meta)


def export_research(result: ResearchResult, path: str | Path, fmt: str) -> Path:
    """Сохранить таблицу (CSV) или полный отчёт с метаданными (JSON); результат читается обратно."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if fmt == 'csv':
        with p.open('w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow([tr(c) for c in result.columns])
            w.writerows(result.rows)
        with p.open(encoding='utf-8') as f:
            assert len(list(csv.reader(f))) == len(result.rows) + 1
    elif fmt == 'json':
        payload = {'experiment': result.spec.key, 'title': tr(result.spec.title), 'algorithm': tr(result.spec.algorithm),
                   'data': tr(DATA_NOTE), 'meta': result.meta, 'summary': result.summary, 'report': result.report}
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=float, allow_nan=False), encoding='utf-8')
        assert json.loads(p.read_text(encoding='utf-8'))['experiment'] == result.spec.key
    else:
        raise ValueError(tr("Формат: 'csv' или 'json'"))
    return p


Runner = Callable[[str, int], ResearchResult]


# ---- хранение результатов в проекте и научный HTML-отчёт ---------------------------------------

MAX_STORED_RESULTS = 50
MAX_STORED_ROWS = 2000
_METRIC_PREFERENCE = ('IoU', 'iou', N_('Доля ложных различий'), 'f1', N_('медиана, с'), 'changed_pixels', N_('время, с'),
                      'wall_seconds')
_GROUP_PREFERENCE = (N_('Метод'), 'method', N_('Движок'))


def _jsonable(v):
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        f = float(v)
        return f if np.isfinite(f) else None
    if isinstance(v, float) and not np.isfinite(v):
        return None
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    return v


def result_record(result) -> dict:
    """Нормализованная запись результата: ResearchResult, запись проекта или итог manifest.run_manifest."""
    if isinstance(result, ResearchResult):
        spec = result.spec
        rec = {'experiment': spec.key, 'title': tr(spec.title), 'algorithm': tr(spec.algorithm),
               'methodology': tr(spec.description), 'seeds': tr(spec.seeds), 'repeats': result.repeats,
               'parameters': {'repeats': result.repeats, 'algorithm': tr(spec.algorithm)},
               'columns': list(result.columns), 'rows': [list(r) for r in result.rows],
               'summary': list(result.summary), 'meta': dict(result.meta), 'synthetic': True,
               'data_note': tr(DATA_NOTE), 'input_hashes': {}}
    elif isinstance(result, dict) and 'columns' in result and 'rows' in result:
        rec = dict(result)
    elif isinstance(result, dict) and 'manifest_id' in result and isinstance(result.get('rows'), list):
        rows = result['rows']
        cols = sorted({k for r in rows for k in r}, key=lambda k: (k not in ('method', 'repeat'), k))
        synthetic = result.get('data_kind', 'synthetic') == 'synthetic'
        rec = {'experiment': f'manifest:{result["manifest_id"]}', 'title': result.get('name') or
               tr('Эксперимент по manifest {id}', id=result['manifest_id']), 'algorithm': ', '.join(
                   sorted({str(r.get('method')) for r in rows})),
               'methodology': tr('Воспроизводимый эксперимент по зафиксированному manifest: одинаковые входы для всех '
                                 'методов, фиксированный seed. ') + str(result.get('note', '')),
               'seeds': ', '.join(sorted({str(r.get('seed')) for r in rows})),
               'repeats': len({r.get('repeat') for r in rows}), 'parameters': result.get('params', {}),
               'columns': cols, 'rows': [[r.get(c) for c in cols] for r in rows], 'summary': [],
               'meta': {'environment': result.get('environment', {}), 'run_id': result.get('run_id'),
                        'manifest_sha256': result.get('manifest_sha256'), 'finished': result.get('finished')},
               'synthetic': synthetic, 'data_note': tr(DATA_NOTE) if synthetic else tr('Реальные данные (manifest)'),
               'input_hashes': result.get('input_hashes', {})}
    else:
        raise ValueError(tr('Ожидается ResearchResult, запись результата или итог manifest'))
    rec.setdefault('summary', [])
    rec.setdefault('meta', {})
    rec.setdefault('parameters', {})
    rec.setdefault('input_hashes', {})
    rec.setdefault('synthetic', True)
    rec.setdefault('data_note', tr(DATA_NOTE) if rec['synthetic'] else '')
    return _jsonable(rec)


def save_result(project, result) -> str:
    """Сохранить результат эксперимента в ``project.extra['research']``; возвращает id записи.

    Хранятся таблица (не более MAX_STORED_ROWS строк), сводка, методика, seed и метаданные среды;
    в проекте — не более MAX_STORED_RESULTS последних записей.
    """
    import uuid
    rec = result_record(result)
    rows = rec.get('rows', [])
    if len(rows) > MAX_STORED_ROWS:
        rec['rows'] = rows[:MAX_STORED_ROWS]
        rec['rows_truncated'] = len(rows)
    rec['id'] = 'rs-' + uuid.uuid4().hex[:10]
    rec['saved'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    rec['cartalyze_version'] = rec.get('meta', {}).get('cartalyze_version', __version__)
    json.dumps(rec, ensure_ascii=False, allow_nan=False)        # запись должна сохраняться в .czproj
    store = project.extra.get('research')
    if not isinstance(store, list):
        store = []
    store.append(rec)
    project.extra['research'] = store[-MAX_STORED_RESULTS:]
    project.dirty = True
    try:
        from .events import publish
        publish('project.changed', project=project, reason='research.saved', result_id=rec['id'])
    except Exception:  # noqa: BLE001
        pass
    return rec['id']


def list_results(project) -> list[dict]:
    """Сохранённые в проекте результаты экспериментов (копии записей, от старых к новым)."""
    import copy
    store = project.extra.get('research') if isinstance(getattr(project, 'extra', None), dict) else None
    return [copy.deepcopy(r) for r in store if isinstance(r, dict)] if isinstance(store, list) else []


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float, np.integer, np.floating)) and np.isfinite(float(v)):
        return float(v)
    return None


def _chart_data(rec: dict) -> tuple[str, str, list[tuple[str, float, int]]] | None:
    """(группирующий столбец, метрика, [(группа, среднее, n)]) для диаграммы; None — нечего строить."""
    cols, rows = rec.get('columns') or [], rec.get('rows') or []
    if not cols or not rows:
        return None
    numeric = [i for i, _ in enumerate(cols) if any(_num(r[i]) is not None for r in rows if i < len(r))]
    if not numeric:
        return None
    metric = next((cols.index(c) for c in _METRIC_PREFERENCE if c in cols and cols.index(c) in numeric), numeric[0])
    group = next((cols.index(c) for c in _GROUP_PREFERENCE if c in cols), None)
    if group is None:
        group = next((i for i in range(len(cols)) if i not in numeric), None)
    agg: dict[str, list[float]] = {}
    for r in rows:
        if metric >= len(r) or _num(r[metric]) is None:
            continue
        key = str(r[group]) if group is not None and group < len(r) else tr('все')
        agg.setdefault(key, []).append(_num(r[metric]))
    if not agg:
        return None
    return (cols[group] if group is not None else '', cols[metric],
            [(k, float(np.mean(v)), len(v)) for k, v in list(agg.items())[:24]])


def svg_bar_chart(title: str, data: list[tuple[str, float, int]], width: int = 640) -> str:
    """Горизонтальная столбчатая диаграмма (встроенный SVG, без внешних ресурсов)."""
    from html import escape
    bar_h, gap, left, top = 22, 8, 200, 34
    height = top + len(data) * (bar_h + gap) + 16
    vmax = max((abs(v) for _, v, _ in data), default=1.0) or 1.0
    span = width - left - 90
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" role="img" '
             f'aria-label="{escape(title)}" viewBox="0 0 {width} {height}">',
             f'<text x="4" y="18" font-size="13" font-weight="600" fill="#1f2933">{escape(title)}</text>']
    for i, (label, value, n) in enumerate(data):
        y = top + i * (bar_h + gap)
        w = max(1.0, abs(value) / vmax * span)
        parts.append(f'<text x="{left - 8}" y="{y + bar_h * 0.7:.1f}" font-size="12" text-anchor="end" '
                     f'fill="#3e4c59">{escape(label[:30])}</text>')
        parts.append(f'<rect x="{left}" y="{y}" width="{w:.1f}" height="{bar_h}" rx="3" fill="#3b6ea5">'
                     f'<title>{escape(label)}: {value:.4g} (n={n})</title></rect>')
        parts.append(f'<text x="{left + w + 6:.1f}" y="{y + bar_h * 0.7:.1f}" font-size="12" fill="#1f2933">'
                     f'{value:.4g}</text>')
    parts.append('</svg>')
    return ''.join(parts)


def _cell(v) -> str:
    from html import escape
    if v is None:
        return '—'
    if isinstance(v, float):
        return f'{v:.4g}'
    return escape(str(v))


def export_report_html(results: list, path: str | Path, title: str = N_('Научный отчёт Cartalyze')) -> Path:
    """Самодостаточный HTML-отчёт: методика, параметры, seed, хеши входов, таблицы метрик, SVG-диаграммы,
    ограничения (синтетические данные помечаются явно). Внешних ресурсов (CSS/JS/шрифтов) нет."""
    from html import escape
    recs = [result_record(r) for r in results]
    if not recs:
        raise ValueError(tr('Нет результатов для отчёта'))
    title = tr(title)
    now = time.strftime('%Y-%m-%d %H:%M')
    css = ('body{font-family:Segoe UI,Arial,sans-serif;max-width:980px;margin:24px auto;color:#1f2933;'
           'line-height:1.45;padding:0 16px}h1{font-size:24px}h2{font-size:19px;border-bottom:1px solid #cbd2d9;'
           'padding-bottom:4px;margin-top:32px}h3{font-size:15px}table{border-collapse:collapse;font-size:12.5px;'
           'margin:8px 0}td,th{border:1px solid #cbd2d9;padding:3px 7px;text-align:left}th{background:#f0f4f8}'
           '.note{background:#fff8e1;border-left:4px solid #f0b429;padding:8px 12px}.meta{color:#52606d;'
           'font-size:13px}code{font-size:12px}')
    out = ['<!DOCTYPE html>', f'<html lang="{language()}"><head><meta charset="utf-8">',
           f'<title>{escape(title)}</title><style>{css}</style></head><body>',
           f'<h1>{escape(title)}</h1>',
           '<p class="meta">' + tr('Дата: {date} · Cartalyze {version} · экспериментов: {n}', date=escape(now),
                                  version=escape(__version__), n=len(recs)) + '</p>']
    if any(r.get('synthetic') for r in recs):
        out.append('<p class="note"><b>' + tr('Ограничения.') + f'</b> {escape(tr(DATA_NOTE))} '
                   + tr('Метрики характеризуют поведение методов на модельных искажениях и не являются валидацией '
                        'на реальных исторических картах.') + '</p>')
    out.append('<h2>' + tr('Содержание') + '</h2><ol>' + ''.join(
        f'<li><a href="#exp{i}">{escape(str(r.get("title", r.get("experiment"))))}</a></li>'
        for i, r in enumerate(recs, 1)) + '</ol>')
    for i, r in enumerate(recs, 1):
        meta = r.get('meta', {})
        out.append(f'<h2 id="exp{i}">{i}. {escape(str(r.get("title", r.get("experiment"))))}</h2>')
        out.append('<h3>' + tr('Методика') + '</h3>')
        out.append(f'<p>{escape(str(r.get("methodology", "")))}</p>')
        out.append('<p>' + tr('Алгоритмы: {names}', names=escape(str(r.get('algorithm', '')))) + '</p>')
        out.append('<h3>' + tr('Параметры и воспроизводимость') + '</h3><table>')
        params = {tr('Эксперимент'): r.get('experiment'), tr('Повторов'): r.get('repeats'), 'Seed': r.get('seeds'),
                  **{tr('Параметр: {k}', k=k): v for k, v in (r.get('parameters') or {}).items()},
                  **{k: v for k, v in meta.items() if not isinstance(v, (dict, list))}}
        env = meta.get('environment')
        if isinstance(env, dict):
            params.update({tr('Среда: {k}', k=k): v for k, v in env.items()})
        out += [f'<tr><th>{escape(str(k))}</th><td>{_cell(v)}</td></tr>' for k, v in params.items()]
        out.append('</table>')
        hashes = r.get('input_hashes') or {}
        if hashes:
            out.append('<h3>' + tr('Входные данные (SHA-256)') + '</h3><table>' + ''.join(
                f'<tr><th>{escape(str(k))}</th><td><code>{escape(str(v))}</code></td></tr>'
                for k, v in hashes.items()) + '</table>')
        else:
            out.append('<p class="meta">' + tr('Хеши входов: не применимо — входы генерируются детерминированно '
                                               'по seed внутри эксперимента.') + '</p>')
        if r.get('summary'):
            out.append('<h3>' + tr('Итоги') + '</h3><ul>' + ''.join(f'<li>{escape(str(s))}</li>' for s in r['summary']) + '</ul>')
        chart = _chart_data(r)
        if chart is not None:
            gcol, mcol, data = chart
            cap = (tr('{metric}: среднее по «{group}»', metric=tr(mcol), group=tr(gcol)) if gcol
                   else tr('{metric}: среднее', metric=tr(mcol)))
            out.append('<h3>' + tr('Диаграмма') + '</h3>' + svg_bar_chart(cap, data))
        cols, rows = r.get('columns') or [], r.get('rows') or []
        out.append('<h3>' + tr('Таблица метрик ({n} строк)', n=len(rows)) + '</h3><table><tr>'
                   + ''.join(f'<th>{escape(tr(str(c)))}</th>' for c in cols) + '</tr>')
        out += ['<tr>' + ''.join(f'<td>{_cell(v)}</td>' for v in row) + '</tr>' for row in rows]
        out.append('</table>')
        if r.get('rows_truncated'):
            out.append('<p class="meta">' + tr('Таблица сокращена: исходно {n} строк.', n=r['rows_truncated']) + '</p>')
        out.append('<p class="meta">' + tr('Данные: {note}', note=escape(str(r.get('data_note', '')))) + '</p>')
    out.append('<h2>' + tr('Общие ограничения') + '</h2><ul><li>'
               + tr('Различия пикселей не равны подтверждённым изменениям территории.') + '</li><li>'
               + tr('Времена выполнения зависят от оборудования и не воспроизводятся точно.') + '</li><li>'
               + tr('Средние в диаграммах — простые средние по строкам таблицы.') + '</li></ul>')
    out.append('</body></html>')
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_text('\n'.join(out), encoding='utf-8')
    tmp.replace(p)
    return p
