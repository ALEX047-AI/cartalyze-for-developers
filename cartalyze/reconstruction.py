"""Историческая реконструкция состояния объектов на произвольный год — по трекам объектов между эпохами.

Основание — датированные векторные слои проекта (объекты с атрибутом ``class``/``type``), сопоставленные
:func:`cartalyze.tracking.track_objects`. Модель вероятностная и простая (не обученная):

* год совпадает с эпохой — объекты этой эпохи как есть (mode ``observed``, доверие 1.0 — наблюдение);
* год между эпохами A < t < B (mode ``interpolation``), T = B − A:
  - объект есть в обеих эпохах (продолжение 1–1) — существует с высоким доверием (0.95 без изменений,
    0.9 при изменении формы/площади/положения); геометрия НЕ интерполируется, а берётся из ближайшей по
    времени эпохи; вероятность того, что форма к году t уже/ещё такая, — ``geometry_confidence`` =
    max(t − A, B − t) / T при равномерно распределённом моменте изменения;
  - объект появился между эпохами (есть только в B) — доверие (t − A) / T; исчез (есть только в A) —
    (B − t) / T: доверие убывает с удалением от эпохи, где объект наблюдался;
  - разделение/слияние/неоднозначность — берутся объекты ближайшей стороны с доверием max(t − A, B − t) / T
    (для неоднозначных дополнительно × доверие сопоставления);
* год вне диапазона эпох (mode ``extrapolation``) — объекты ближайшей крайней эпохи с явно низким доверием
  0.3·exp(−d/τ) (d — удаление в годах, τ — медианный интервал между эпохами): это допущение о неизменности,
  а не прогноз.

Доверие — эвристическая оценка правдоподобия при равномерном времени событий, а не калиброванная вероятность.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from .i18n import N_, tr

RECON_GROUP = N_('Реконструкции')
EXTRAPOLATION_MAX_CONFIDENCE = 0.3
PERSIST_UNCHANGED = 0.95
PERSIST_CHANGED = 0.9


def _years(date: str) -> float:
    from .forecast import _to_years
    return _to_years(date)


def epochs_from_project(project) -> list[dict]:
    """Эпохи трекинга из датированных векторных слоёв проекта (кроме самих реконструкций)."""
    from .io_vector import load_geojson
    from .project import parse_date
    out = []
    for x in project.layers:
        if x.kind != 'vector' or not x.date or parse_date(x.date) is None:
            continue
        if x.group == RECON_GROUP or (x.info or {}).get('reconstruction'):
            continue
        if not x.exists():
            continue
        fs = load_geojson(x.path)
        objs = []
        for i, f in enumerate(fs.features):
            props = dict(f.properties or {})
            cls = props.get('class') or props.get('type') or 'object'
            objs.append({'id': str(props.get('id', i)), 'class': str(cls),
                         'geometry': f.geometry.__geo_interface__, 'properties': props})
        out.append({'id': x.id, 'date': x.date, 'crs': fs.crs, 'objects': objs, 'layer': x.name})
    return sorted(out, key=lambda e: _years(e['date']))


def _feature(obj: dict, epoch: dict, confidence: float, status: str, **extra) -> dict:
    props = {k: v for k, v in (obj.get('properties') or {}).items() if k not in ('confidence',)}
    props.update({'id': obj['id'], 'class': obj.get('class'), 'status': status,
                  'source_epoch': epoch['id'], 'source_date': epoch['date'],
                  'confidence': round(float(confidence), 4), **extra})
    return {'type': 'Feature', 'properties': props, 'geometry': obj['geometry']}


def reconstruct(project, year: int, epochs: list[dict] | None = None, min_confidence: float = 0.0,
                **track_kwargs) -> dict:
    """Реконструкция на год ``year``. ``epochs`` — готовые эпохи трекинга (иначе из проекта).

    Возвращает {'year', 'mode', 'features' (GeoJSON Feature), 'confidence' (по признаку), 'basis'
    (эпохи-основания), 'method', 'crs', 'warnings', 'extrapolation'}.
    """
    from .tracking import track_objects
    if isinstance(year, bool) or not isinstance(year, int):
        raise ValueError(tr('Год реконструкции — целое число'))
    eps = epochs if epochs is not None else epochs_from_project(project)
    eps = sorted(eps, key=lambda e: _years(str(e['date'])))
    if len(eps) < 2:
        raise ValueError(tr('Для реконструкции нужны не менее двух датированных векторных слоёв (эпох) с '
                            'объектами одной системы координат'))
    times = [_years(str(e['date'])) for e in eps]
    if len(set(times)) != len(times):
        raise ValueError(tr('Даты эпох совпадают: уточните даты слоёв'))
    t = float(year)
    by_epoch = {str(e['id']): {str(o['id']): o for o in e.get('objects', [])} for e in eps}
    crs = eps[0].get('crs')
    warnings: list[str] = []
    synthetic = bool(isinstance(getattr(project, 'extra', None), dict) and
                     (project.extra.get('demo') or {}).get('synthetic'))
    if synthetic:
        warnings.append(tr('Основание — синтетические демонстрационные данные'))
    feats: list[dict] = []

    def basis(*idx):
        return [{'id': str(eps[i]['id']), 'date': str(eps[i]['date']), 'layer': eps[i].get('layer', '')}
                for i in idx]

    exact = [i for i, ti in enumerate(times) if abs(ti - t) < 1e-9]
    if exact:
        i = exact[0]
        e = eps[i]
        feats = [_feature(o, e, 1.0, 'observed') for o in by_epoch[str(e['id'])].values()]
        mode, bas = 'observed', basis(i)
        method = (tr('Наблюдение: объекты эпохи {date} без изменений (год совпадает с датой эпохи). Доверие 1.0 '
                     'означает «наблюдено в источнике», а не безошибочность оцифровки.', date=e["date"]))
    elif t < times[0] or t > times[-1]:
        i = 0 if t < times[0] else len(eps) - 1
        e = eps[i]
        d = abs(t - times[i])
        tau = float(sorted(b - a for a, b in zip(times, times[1:]))[(len(times) - 1) // 2])
        conf = EXTRAPOLATION_MAX_CONFIDENCE * math.exp(-d / max(tau, 1e-6))
        feats = [_feature(o, e, conf, 'extrapolated', extrapolation_years=round(d, 3))
                 for o in by_epoch[str(e['id'])].values()]
        mode, bas = 'extrapolation', basis(i)
        side = tr('раньше первой') if t < times[0] else tr('позже последней')
        method = (tr('ЭКСТРАПОЛЯЦИЯ: год {year} {side} эпохи ({date}, удаление {d:.1f} лет). Принято допущение о '
                     'неизменности состава объектов ближайшей эпохи; доверие низкое: {max_conf}·exp(−d/τ), τ = '
                     '{tau:.1f} лет (медианный интервал эпох). Это не прогноз и не наблюдение.',
                     year=year, side=side, date=e["date"], d=d, max_conf=EXTRAPOLATION_MAX_CONFIDENCE, tau=tau))
        warnings.append(tr('Год вне диапазона эпох: результат — экстраполяция с низким доверием'))
    else:
        i = max(k for k, ti in enumerate(times) if ti < t)
        ea, eb = eps[i], eps[i + 1]
        ta, tb = times[i], times[i + 1]
        span = tb - ta
        w_after, w_before = (t - ta) / span, (tb - t) / span        # «уже произошло» / «ещё не произошло»
        near_b = (t - ta) > (tb - t)
        p_near = max(w_after, w_before)
        tracks = track_objects([{k: v for k, v in e.items() if k != 'layer'} for e in (ea, eb)], **track_kwargs)
        A, B = by_epoch[str(ea['id'])], by_epoch[str(eb['id'])]
        for ev in tracks['pairs'][0]['events']:
            et = ev['type']
            if et in ('unchanged', 'moved', 'area_changed', 'geometry_changed', 'confirmed_link'):
                a_obj, b_obj = A[ev['a'][0]], B[ev['b'][0]]
                obj, src = (b_obj, eb) if near_b else (a_obj, ea)
                conf = PERSIST_UNCHANGED if et == 'unchanged' else PERSIST_CHANGED
                feats.append(_feature(obj, src, conf, 'persistent', change_event=et,
                                      linked_ids=[a_obj['id'], b_obj['id']],
                                      geometry_confidence=round(1.0 if et == 'unchanged' else p_near, 4)))
            elif et == 'appeared':
                for oid in ev['b']:
                    feats.append(_feature(B[oid], eb, w_after, 'appeared_between', change_event=et))
            elif et == 'disappeared':
                for oid in ev['a']:
                    feats.append(_feature(A[oid], ea, w_before, 'disappeared_between', change_event=et))
            else:                                   # split / merge / ambiguous
                ids, objs, src = (ev['b'], B, eb) if near_b else (ev['a'], A, ea)
                conf = p_near * (float(ev.get('confidence', 1.0)) if et == 'ambiguous' else 1.0)
                for oid in ids:
                    feats.append(_feature(objs[oid], src, conf, f'{et}_between', change_event=et,
                                          related_a=list(ev['a']), related_b=list(ev['b'])))
        mode, bas = 'interpolation', basis(i, i + 1)
        method = (tr('Интерполяция между эпохами {date_a} и {date_b} по трекам объектов (tracking.track_objects). '
                     'Объекты обеих эпох — существуют (доверие 0.95/0.9), геометрия взята из ближайшей эпохи (не '
                     'интерполирована). Появившиеся/исчезнувшие — доверие линейно убывает с удалением от эпохи '
                     'наблюдения ((t−A)/T и (B−t)/T, равномерное время события). Разделения/слияния — состояние '
                     'ближайшей эпохи с доверием max(t−A, B−t)/T. Эвристика, не калиброванная вероятность.',
                     date_a=ea["date"], date_b=eb["date"]))
        n_amb = sum(1 for ev in tracks['pairs'][0]['events'] if ev['type'] == 'ambiguous')
        if n_amb:
            warnings.append(tr('Неоднозначных сопоставлений: {n_amb}; их доверие снижено', n_amb=n_amb))
    feats = [f for f in feats if f['properties']['confidence'] >= min_confidence]
    return {'year': year, 'mode': mode, 'extrapolation': mode == 'extrapolation', 'features': feats,
            'confidence': [f['properties']['confidence'] for f in feats], 'basis': bas, 'method': method,
            'crs': crs, 'warnings': warnings, 'synthetic': synthetic}


def save_layer(project, recon: dict, path: str | Path, add_to_project: bool = False):
    """Записать реконструкцию в GeoJSON (доверие — атрибут confidence, метаданные — в корне коллекции).

    ``add_to_project=True`` — добавить файл слоем проекта в группу «Реконструкции» (не используется как эпоха).
    Возвращает путь к файлу или (путь, слой) при добавлении в проект.
    """
    from .io_vector import UNKNOWN_CRS_MEMBER, load_geojson
    p = Path(path).expanduser().resolve()
    if p.suffix.lower() not in ('.geojson', '.json'):
        p = p.with_suffix('.geojson')
    fc: dict = {'type': 'FeatureCollection', 'name': f'reconstruction_{recon["year"]}',
                'features': recon['features'],
                'cartalyze_reconstruction': {'year': recon['year'], 'mode': recon['mode'], 'method': recon['method'],
                                             'basis': recon['basis'], 'warnings': recon.get('warnings', []),
                                             'synthetic': recon.get('synthetic', False)}}
    crs = recon.get('crs')
    if crs is None:
        fc[UNKNOWN_CRS_MEMBER] = True
    elif str(crs).upper() not in ('EPSG:4326', 'OGC:CRS84'):
        fc['crs'] = {'type': 'name', 'properties': {'name': str(crs)}}
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + '.tmp')
    tmp.write_text(json.dumps(fc, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    tmp.replace(p)
    load_geojson(p)                                  # проверка: файл читается обратно
    if not add_to_project:
        return p
    label = tr('экстраполяция') if recon['mode'] == 'extrapolation' else tr('реконструкция')
    layer = project.add_layer(p, f'{label.capitalize()} {recon["year"]}', 'other')
    layer.group = RECON_GROUP
    layer.info['reconstruction'] = {'year': recon['year'], 'mode': recon['mode']}
    return p, layer
