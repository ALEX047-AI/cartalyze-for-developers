"""Прогноз временного ряда по эпохам — ЭКСПЕРИМЕНТАЛЬНЫЙ режим.

Протокол:
1. Точки сортируются по дате; последние ``holdout`` точек — будущий тест, модель их не видит (нет утечки).
2. Модели: naive (последнее значение обучающей части) и линейный тренд (МНК по десятичным годам).
3. Ошибка — MAE на holdout для каждой модели; выбирается модель с меньшей MAE.
4. Итоговый прогноз: выбранная модель, переобученная на всех точках; интервал ±1.96·σ ошибок holdout
   (грубая оценка при малых выборках, не калиброванный доверительный интервал).
При недостатке точек возбуждается :class:`ForecastRefusal` с причиной — фиктивный прогноз не строится.
Корреляция во времени не доказывает причинность.
"""
from __future__ import annotations

import datetime as _dt

import numpy as np

from .i18n import tr


class ForecastRefusal(ValueError):
    """Прогноз не построен; ``reason`` объясняет почему."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _to_years(d) -> float:
    if isinstance(d, (int, float, np.integer, np.floating)):
        return float(d)
    if isinstance(d, _dt.date):
        dd = d
    else:
        from .project import parse_date
        dd = parse_date(str(d))
        if dd is None:
            raise ForecastRefusal(tr('Нераспознанная дата: {d!r}', d=d))
    start = _dt.date(dd.year, 1, 1)
    days = (_dt.date(dd.year + 1, 1, 1) - start).days
    return dd.year + (dd - start).days / days


def _fit(kind: str, x: np.ndarray, y: np.ndarray):
    if kind == 'naive':
        last = float(y[-1])
        return lambda q: np.full(len(np.atleast_1d(q)), last)
    k, b = np.polyfit(x, y, 1)
    return lambda q: k * np.atleast_1d(q) + b


def forecast_series(dates, values, horizon: int = 1, min_points: int = 4, holdout: int | None = None) -> dict:
    """Прогноз на ``horizon`` шагов вперёд (шаг — медианный интервал между эпохами)."""
    if horizon < 1:
        raise ForecastRefusal(tr('Горизонт прогноза должен быть ≥ 1'))
    if len(dates) != len(values):
        raise ForecastRefusal(tr('Число дат и значений не совпадает'))
    x = np.array([_to_years(d) for d in dates], float)
    y = np.asarray(values, float)
    if not (np.isfinite(x).all() and np.isfinite(y).all()):
        raise ForecastRefusal(tr('Ряд содержит нечисловые значения'))
    n = len(x)
    if n < min_points:
        raise ForecastRefusal(tr('Недостаточно эпох: {n} < {min_points}. Прогноз не строится, нужен ряд большей длины для '
                              'проверки на будущем holdout', n=n, min_points=min_points))
    order = np.argsort(x, kind='stable')
    x, y = x[order], y[order]
    if len(np.unique(x)) != n:
        raise ForecastRefusal(tr('Повторяющиеся даты: уточните даты эпох'))
    h = holdout if holdout is not None else max(1, n // 4)
    if h < 1 or n - h < 3:
        raise ForecastRefusal(tr('Для обучения нужно ≥3 точек до holdout (n={n}, holdout={h})', n=n, h=h))
    xtr, ytr, xte, yte = x[:-h], y[:-h], x[-h:], y[-h:]
    if not xtr.max() < xte.min():  # хронологическое разделение без утечки
        raise ForecastRefusal(tr("Нарушен хронологический порядок разбиения"))
    models = {}
    for kind in ('naive', 'linear'):
        f = _fit(kind, xtr, ytr)
        err = f(xte) - yte
        models[kind] = {'mae': float(np.abs(err).mean()), 'holdout_errors': err.tolist()}
    best = min(models, key=lambda k: (models[k]['mae'], k != 'naive'))   # при равенстве — более простая
    step = float(np.median(np.diff(x)))
    future_x = x[-1] + step * np.arange(1, horizon + 1)
    f_all = _fit(best, x, y)
    pred = f_all(future_x)
    sigma = float(np.std(models[best]['holdout_errors'], ddof=0)) if h > 1 else abs(models[best]['holdout_errors'][0])
    half = 1.96 * sigma
    return {'mode': 'experimental', 'model': best, 'models': models,
            'split': {'train': int(n - h), 'holdout': int(h), 'train_until': float(xtr.max()),
                      'holdout_from': float(xte.min())},
            'forecast': [{'t': float(t), 'value': float(v), 'low': float(v - half), 'high': float(v + half)}
                         for t, v in zip(future_x, pred)],
            'step_years': step,
            'warnings': [tr('Экспериментальный режим: интервал — грубая оценка по ошибкам holdout'),
                         tr('Корреляция во времени не доказывает причинность')]}


MAX_STORED_FORECASTS = 50


def save_forecast(project, forecast_result: dict, label: str = '', metric: str = '') -> str:
    """Сохранить прогноз в ``project.extra['forecasts']`` вместе с интервалом неопределённости; вернуть id.

    Принимается результат :func:`forecast_series`; каждая точка обязана иметь границы ``low``/``high``
    (прогноз без интервала не сохраняется).
    """
    import copy
    import time
    import uuid
    if not isinstance(forecast_result, dict) or not isinstance(forecast_result.get('forecast'), list) \
            or not forecast_result['forecast']:
        raise ValueError(tr('Ожидается результат forecast_series с непустым списком forecast'))
    points = []
    for pt in forecast_result['forecast']:
        try:
            t, v, lo, hi = (float(pt[k]) for k in ('t', 'value', 'low', 'high'))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(tr('Точка прогноза должна содержать t, value, low, high')) from exc
        if not all(np.isfinite([t, v, lo, hi])) or not lo <= v <= hi:
            raise ValueError(tr('Интервал прогноза некорректен: нужно low ≤ value ≤ high'))
        points.append({'t': t, 'value': v, 'low': lo, 'high': hi})
    rec = {'id': 'fc-' + uuid.uuid4().hex[:10], 'saved': time.strftime('%Y-%m-%dT%H:%M:%S'),
           'label': str(label)[:200], 'metric': str(metric)[:120],
           'mode': forecast_result.get('mode', 'experimental'), 'model': forecast_result.get('model'),
           'forecast': points,
           'interval': {'method': tr('±1.96·σ ошибок holdout'), 'calibrated': False,
                        'note': tr('грубая оценка неопределённости при малых выборках')},
           'models': copy.deepcopy(forecast_result.get('models', {})),
           'split': copy.deepcopy(forecast_result.get('split', {})),
           'step_years': forecast_result.get('step_years'),
           'warnings': list(forecast_result.get('warnings', []))}
    import json
    json.dumps(rec, ensure_ascii=False, allow_nan=False)
    store = project.extra.get('forecasts')
    if not isinstance(store, list):
        store = []
    store.append(rec)
    project.extra['forecasts'] = store[-MAX_STORED_FORECASTS:]
    project.dirty = True
    try:
        from .events import publish
        publish('project.changed', project=project, reason='forecast.saved', forecast_id=rec['id'])
    except Exception:  # noqa: BLE001
        pass
    return rec['id']


def list_forecasts(project) -> list[dict]:
    """Сохранённые прогнозы проекта (копии, от старых к новым)."""
    import copy
    store = project.extra.get('forecasts') if isinstance(getattr(project, 'extra', None), dict) else None
    return [copy.deepcopy(r) for r in store if isinstance(r, dict)] if isinstance(store, list) else []
