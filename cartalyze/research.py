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
from .tasks import CancelToken

DATA_NOTE = 'Синтетические данные с известным эталоном; на реальных картах метод не оценивался.'


@dataclass(frozen=True)
class ExperimentSpec:
    key: str
    title: str
    algorithm: str
    description: str
    seeds: str


EXPERIMENTS: dict[str, ExperimentSpec] = {s.key: s for s in (
    ExperimentSpec('stress', 'Стресс-испытания (P4.6)', 'baseline, refined, matched, adaptive',
                   '12 сценариев (смещение, поворот, масштаб, шум, слабый контраст, без изменений) × 3 seed; '
                   'ручная регистрация по точным точкам.', '101, 202, 303'),
    ExperimentSpec('benchmark', 'Бенчмарк движков', 'Native (OpenCV) и QGIS/GDAL, ручная регистрация',
                   'Демонстрационная пара 480×320: время, RMSE, маски; QGIS при недоступности не заменяется.', 'нет (детерминировано)'),
    ExperimentSpec('interpolation', 'Компенсация интерполяции (P4.4)', 'baseline, refined, matched',
                   'Сравнение метода matched с базовым при известной билинейной интерполяции.', '42'),
    ExperimentSpec('adaptive', 'Адаптивный метод (P4.5)', 'baseline, refined, matched, adaptive',
                   'Адаптивный порог по оценке остаточного шума; эталон только для оценки.', '42'),
    ExperimentSpec('photometric', 'Яркость, контраст и палитра (CT-13)', 'нормализация none/robust/histogram × baseline/adaptive',
                   'Доля ложных различий при глобальных изменениях яркости, контраста, канальной палитры и шуме на карте '
                   'без реальных изменений. Точные аффинные модели — оптимистичный случай.', '1000 + номер повтора'),
    ExperimentSpec('refinement', 'Уточнение маски (P4.3)', 'baseline, refined',
                   'Подавление малых остаточных различий медианой и минимальной площадью.', '42'),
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
        return (f'{self.spec.title}\nАлгоритм: {self.spec.algorithm}\nПовторов: {self.repeats}; seed: {self.spec.seeds}\n'
                f'Данные: {DATA_NOTE}')


def _fmt(v):
    return round(v, 4) if isinstance(v, float) else v


def _flatten_cases(report: dict, methods: list[str]) -> tuple[list[str], list[list]]:
    cols = ['Сценарий', 'Метод', 'IoU', 'ложные пиксели (FP)', 'пропущенные (FN)', 'время, с']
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
    return [f'Простое среднее IoU ({m}): {np.mean(v):.4f} по {len(v)} строкам таблицы (строки без IoU пропущены; не равно усреднению в отчёте P4.6)' for m, v in by.items()]


def _photometric(repeats: int, cancel: CancelToken):
    """Карта без реальных изменений + глобальное искажение; все найденные различия — ложные."""
    from .analysis import AnalysisParams, run_analysis
    from .demo import make_pair
    ref, _, src, dst = make_pair()
    scen = {
        'контраст 0.85x+12': lambda a, g: np.clip(a.astype(np.int16) * 0.85 + 12, 0, 255).astype(np.uint8),
        'яркость ×0.7': lambda a, g: (a * 0.7).astype(np.uint8),
        'сдвиг яркости +25': lambda a, g: np.clip(a.astype(np.int16) + 25, 0, 255).astype(np.uint8),
        'шум σ=6': lambda a, g: np.clip(a + g.normal(0, 6, a.shape), 0, 255).astype(np.uint8),
        'перестановка каналов': lambda a, g: a[..., ::-1].copy(),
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
                    rows.append([name, method, mode, seed, fp, _fmt(time.perf_counter() - t0)])
                    report.append({'scenario': name, 'method': method, 'photometric': mode, 'seed': seed, 'fp_fraction': fp})
    cols = ['Сценарий', 'Метод', 'Нормализация', 'seed', 'Доля ложных различий', 'время, с']
    for r in rows:
        r[4] = round(r[4], 5)
    return cols, rows, {'rows': report}


def run_experiment(key: str, repeats: int = 3, cancel: CancelToken | None = None) -> ResearchResult:
    if key not in EXPERIMENTS:
        raise ValueError(f'Неизвестный эксперимент: {key}')
    if not isinstance(repeats, int) or not 1 <= repeats <= 10:
        raise ValueError('Число повторов: от 1 до 10')
    cancel = cancel or CancelToken()
    spec = EXPERIMENTS[key]
    started = time.strftime('%Y-%m-%dT%H:%M:%S')
    cancel.check()
    if key == 'stress':
        report = importlib.import_module('cartalyze.stress_experiment').evaluate(repeats=repeats)
        cols = ['Сценарий', 'seed', 'Метод', 'TP', 'FP', 'FN', 'IoU', 'Recall', 'доля FP', 'время, с']
        rows = [[r['case'], r['seed'], m, d['tp'], d['fp'], d['fn'], _fmt(d['iou']), _fmt(d['recall']),
                 _fmt(d['false_positive_rate']), _fmt(d['median_seconds'])]
                for r in report['rows'] for m, d in r['methods'].items()]
        summary = _summ_iou([[r[0], r[2], r[6]] for r in rows])
    elif key == 'benchmark':
        from .benchmark import benchmark
        from .demo import make_pair
        report = benchmark(*make_pair(), repeats=repeats)
        cols = ['Движок', 'Статус', 'медиана, с', 'RMSE подгонки, пикс.', 'пикс. различий', 'Причина']
        rows = [[n, e['status'], _fmt(e.get('median_seconds')), _fmt(e.get('fit_rmse_px')), e.get('changed_pixels'),
                 e.get('reason', '')] for n, e in report['engines'].items()]
        c = report.get('comparison')
        summary = ([f'Сравнение движков на одной паре: IoU масок {c["change_mask_iou"]}, расхождение перекрытия '
                    f'{c["overlap_disagreement_pixels"]} пикс. Это один синтетический случай и не доказывает эквивалентность.']
                   if c else ['QGIS недоступен: сравнение движков не выполнялось.'])
    elif key == 'photometric':
        cols, rows, report = _photometric(repeats, cancel)
        worst = {}
        for r in rows:
            worst.setdefault((r[1], r[2]), []).append(r[4])
        summary = [f'{k[0]} / нормализация {k[1]}: средняя доля ложных различий {sum(v) / len(v) * 100:.2f} %'
                   for k, v in worst.items()]
        summary.append('Перестановка каналов нормализацией не исправляется и может ухудшаться: оформление карты — отдельная задача.')
    else:
        mod = importlib.import_module(f'cartalyze.{key}_experiment')
        report = mod.evaluate(repeats=repeats)
        methods = ['baseline', 'refined', 'matched', 'adaptive']
        cols, rows = _flatten_cases(report, methods)
        summary = _summ_iou(rows)
    cancel.check()
    meta = {'cartalyze_version': __version__, 'started': started, 'python': platform.python_version(),
            'numpy': np.__version__, 'opencv': cv2.__version__, 'repeats': repeats,
            'reproducibility': 'Фиксированные seed; времена зависят от оборудования.'}
    return ResearchResult(spec, repeats, cols, rows, summary, report, meta)


def export_research(result: ResearchResult, path: str | Path, fmt: str) -> Path:
    """Сохранить таблицу (CSV) или полный отчёт с метаданными (JSON); результат читается обратно."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if fmt == 'csv':
        with p.open('w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(result.columns)
            w.writerows(result.rows)
        with p.open(encoding='utf-8') as f:
            assert len(list(csv.reader(f))) == len(result.rows) + 1
    elif fmt == 'json':
        payload = {'experiment': result.spec.key, 'title': result.spec.title, 'algorithm': result.spec.algorithm,
                   'data': DATA_NOTE, 'meta': result.meta, 'summary': result.summary, 'report': result.report}
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=float, allow_nan=False), encoding='utf-8')
        assert json.loads(p.read_text(encoding='utf-8'))['experiment'] == result.spec.key
    else:
        raise ValueError("Формат: 'csv' или 'json'")
    return p


Runner = Callable[[str, int], ResearchResult]
