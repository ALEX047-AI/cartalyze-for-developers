"""Отслеживание объектов между эпохами (multi-epoch tracking).

Эпоха: {'id', 'date' (ГГГГ[-ММ[-ДД]]), 'crs', 'objects': [{'id', 'class', 'geometry' (GeoJSON), ...}]}.
Все эпохи должны быть в одной CRS (или все без CRS — пиксельный режим одной сетки).

Сопоставление в каждой паре соседних эпох (после сортировки по дате):
* кандидаты — объекты одного класса; геометрии предыдущей эпохи расширяются на допуск регистрации;
* ребро «перекрытие»: IoU ≥ iou_threshold ИЛИ пересечение/меньшая площадь ≥ 0.5 (для split/merge);
* ребро «близость»: нет перекрытия, но расстояние центроидов ≤ max_distance + допуск;
* компоненты двудольного графа дают события: 1–1 продолжение (area_changed / geometry_changed /
  unchanged / moved), 1–0 disappeared, 0–1 appeared, 1–N split, N–1 merge, прочее — ambiguous.
Неоднозначные соответствия не принуждаются: событие ambiguous хранит кандидатов, пока пользователь не
подтвердит связь через :func:`confirm_link`.
"""
from __future__ import annotations

import copy
from collections import defaultdict

from shapely.geometry import shape

from .i18n import tr

EVENT_TYPES = ('unchanged', 'moved', 'area_changed', 'geometry_changed', 'appeared', 'disappeared',
               'split', 'merge', 'ambiguous', 'confirmed_link')


def _date_key(epoch: dict):
    from .project import parse_date
    d = parse_date(str(epoch.get('date', '')))
    if d is None:
        raise ValueError(tr('Эпоха {id}: дата должна быть ГГГГ[-ММ[-ДД]]', id=epoch.get('id')))
    return d


def _prep(objects: list[dict]) -> list[dict]:
    out = []
    for o in objects:
        g = shape(o['geometry'])
        if g.is_empty or not g.is_valid:
            raise ValueError(tr('Объект {id}: пустая или невалидная геометрия', id=o.get('id')))
        out.append({'id': str(o['id']), 'class': o.get('class'), 'geom': g})
    return out


def _match_pair(a_objs, b_objs, iou_threshold, max_distance, tol, area_tolerance):
    edges: dict[tuple[str, str], dict] = {}
    for a in a_objs:
        ga = a['geom'].buffer(tol) if tol > 0 else a['geom']
        for b in b_objs:
            if a['class'] != b['class']:
                continue
            gb = b['geom']
            inter = ga.intersection(gb).area if ga.intersects(gb) else 0.0
            if inter > 0:
                iou = inter / ga.union(gb).area
                cover = inter / min(ga.area, gb.area) if min(ga.area, gb.area) > 0 else 0.0
                if iou >= iou_threshold or cover >= 0.5:
                    # допуск регистрации (буфер) нужен только для поиска кандидатов; сходство формы для
                    # классификации считается по исходным геометриям — иначе буфер занижает IoU тонких объектов
                    # (дорог) и неизменный объект попадает в geometry_changed (найдено независимой проверкой CT-23)
                    ra = a['geom']
                    raw_inter = ra.intersection(gb).area if ra.intersects(gb) else 0.0
                    raw_iou = raw_inter / ra.union(gb).area if raw_inter > 0 else 0.0
                    edges[(a['id'], b['id'])] = {'kind': 'overlap', 'iou': iou, 'cover': cover, 'shape_iou': raw_iou}
                    continue
            dist = a['geom'].centroid.distance(gb.centroid)
            if dist <= max_distance + tol:
                edges[(a['id'], b['id'])] = {'kind': 'distance', 'iou': 0.0, 'distance': dist}
    # компоненты графа
    adj: dict[str, set[str]] = defaultdict(set)
    for (ai, bi) in edges:
        adj['a:' + ai].add('b:' + bi)
        adj['b:' + bi].add('a:' + ai)
    nodes = ['a:' + o['id'] for o in a_objs] + ['b:' + o['id'] for o in b_objs]
    seen: set[str] = set()
    A = {o['id']: o for o in a_objs}
    B = {o['id']: o for o in b_objs}
    events, links = [], []
    for start in nodes:
        if start in seen:
            continue
        comp, stack = [], [start]
        while stack:
            n = stack.pop()
            if n in seen:
                continue
            seen.add(n)
            comp.append(n)
            stack.extend(adj[n] - seen)
        aa = sorted(n[2:] for n in comp if n.startswith('a:'))
        bb = sorted(n[2:] for n in comp if n.startswith('b:'))
        ce = {k: v for k, v in edges.items() if k[0] in aa and k[1] in bb}
        cls = (A[aa[0]] if aa else B[bb[0]])['class']
        if aa and not bb:
            events.append({'type': 'disappeared', 'a': aa, 'b': [], 'class': cls, 'confidence': 1.0})
        elif bb and not aa:
            events.append({'type': 'appeared', 'a': [], 'b': bb, 'class': cls, 'confidence': 1.0})
        elif len(aa) == 1 and len(bb) == 1:
            e = ce[(aa[0], bb[0])]
            ga, gb = A[aa[0]]['geom'], B[bb[0]]['geom']
            rel = (gb.area - ga.area) / ga.area if ga.area else 0.0
            if e['kind'] == 'distance':
                etype, conf = 'moved', max(0.1, 1.0 - e['distance'] / (max_distance + tol + 1e-9)) * 0.7
            elif abs(rel) > area_tolerance:
                etype, conf = 'area_changed', e['iou']
            elif e.get('shape_iou', e['iou']) < 0.8:
                etype, conf = 'geometry_changed', e.get('shape_iou', e['iou'])
            else:
                etype, conf = 'unchanged', e.get('shape_iou', e['iou'])
            events.append({'type': etype, 'a': aa, 'b': bb, 'class': cls, 'confidence': round(float(conf), 4),
                           'area_a': ga.area, 'area_b': gb.area, 'area_change_rel': round(rel, 4)})
            links.append({'a': aa[0], 'b': bb[0], 'confidence': round(float(conf), 4), 'manual': False})
        elif all(v['kind'] == 'overlap' for v in ce.values()) and (len(aa) == 1 or len(bb) == 1):
            if len(aa) == 1:
                ga = A[aa[0]]['geom']
                covered = sum(ga.intersection(B[b]['geom']).area for b in bb) / ga.area
                events.append({'type': 'split', 'a': aa, 'b': bb, 'class': cls,
                               'confidence': round(float(min(1.0, covered)), 4)})
                links += [{'a': aa[0], 'b': b, 'confidence': round(float(min(1.0, covered)), 4), 'manual': False}
                          for b in bb]
            else:
                gb = B[bb[0]]['geom']
                covered = sum(gb.intersection(A[a]['geom']).area for a in aa) / gb.area
                events.append({'type': 'merge', 'a': aa, 'b': bb, 'class': cls,
                               'confidence': round(float(min(1.0, covered)), 4)})
                links += [{'a': a, 'b': bb[0], 'confidence': round(float(min(1.0, covered)), 4), 'manual': False}
                          for a in aa]
        else:
            n = max(len(aa), len(bb))
            events.append({'type': 'ambiguous', 'a': aa, 'b': bb, 'class': cls, 'confidence': round(1.0 / n, 4),
                           'candidates': [{'a': k[0], 'b': k[1], **{x: round(float(y), 4) for x, y in v.items()
                                                                    if x != 'kind'}, 'kind': v['kind']}
                                          for k, v in ce.items()]})
    return events, links


def track_objects(epochs: list[dict], iou_threshold: float = 0.3, max_distance: float = 10.0,
                  registration_tolerance_px: float = 1.0, area_tolerance: float = 0.1) -> dict:
    """Сопоставить объекты последовательных эпох. Требуется ≥2 эпох в одной CRS."""
    if len(epochs) < 2:
        raise ValueError(tr('Для отслеживания нужны как минимум две эпохи'))
    if not 0 < iou_threshold <= 1 or max_distance < 0 or registration_tolerance_px < 0:
        raise ValueError(tr('Параметры: 0<iou_threshold<=1, max_distance>=0, допуск>=0'))
    crs = {e.get('crs') for e in epochs}
    if len(crs) > 1:
        raise ValueError(tr('Эпохи в разных CRS: {crs}; приведите к общей системе координат', crs=sorted(map(str, crs))))
    ordered = sorted(epochs, key=_date_key)
    ids = [str(e['id']) for e in ordered]
    if len(set(ids)) != len(ids):
        raise ValueError(tr('Идентификаторы эпох должны быть уникальны'))
    prepared = {str(e['id']): _prep(e.get('objects', [])) for e in ordered}
    pairs = []
    for ea, eb in zip(ordered, ordered[1:]):
        events, links = _match_pair(prepared[str(ea['id'])], prepared[str(eb['id'])], iou_threshold,
                                    max_distance, registration_tolerance_px, area_tolerance)
        pairs.append({'a': str(ea['id']), 'b': str(eb['id']), 'date_a': ea['date'], 'date_b': eb['date'],
                      'events': events, 'links': links})
    return {'epochs': [{'id': str(e['id']), 'date': e['date'], 'count': len(e.get('objects', []))}
                       for e in ordered],
            'crs': next(iter(crs)), 'pairs': pairs,
            'params': {'iou_threshold': iou_threshold, 'max_distance': max_distance,
                       'registration_tolerance_px': registration_tolerance_px, 'area_tolerance': area_tolerance}}


def compare_interval(epochs: list[dict], a_id: str, b_id: str, **kwargs) -> dict:
    """Произвольный интервал A/B (не обязательно соседние эпохи)."""
    sel = [e for e in epochs if str(e['id']) in (str(a_id), str(b_id))]
    if len(sel) != 2:
        raise ValueError(tr('Эпохи A и B не найдены'))
    return track_objects(sel, **kwargs)


def confirm_link(result: dict, pair_index: int, a_id: str, b_id: str) -> dict:
    """Ручное подтверждение соответствия для неоднозначного события. Возвращает новую копию результата."""
    out = copy.deepcopy(result)
    try:
        pair = out['pairs'][pair_index]
    except (IndexError, KeyError) as exc:
        raise ValueError(tr('Пара эпох не найдена')) from exc
    a_id, b_id = str(a_id), str(b_id)
    for ev in pair['events']:
        if ev['type'] == 'ambiguous' and a_id in ev['a'] and b_id in ev['b']:
            ev['a'] = [x for x in ev['a'] if x != a_id]
            ev['b'] = [x for x in ev['b'] if x != b_id]
            ev['candidates'] = [c for c in ev.get('candidates', []) if c['a'] != a_id and c['b'] != b_id]
            pair['events'].append({'type': 'confirmed_link', 'a': [a_id], 'b': [b_id], 'class': ev['class'],
                                   'confidence': 1.0, 'manual': True})
            pair['links'].append({'a': a_id, 'b': b_id, 'confidence': 1.0, 'manual': True})
            if not ev['a'] and not ev['b']:
                pair['events'].remove(ev)
            elif not ev['candidates']:
                ev['type'] = 'disappeared' if ev['a'] and not ev['b'] else 'appeared' if ev['b'] and not ev['a'] \
                    else 'ambiguous'
            return out
    raise ValueError(tr('Нет неоднозначного события с такими объектами'))


def dynamics_table(epochs: list[dict]) -> list[dict]:
    """Таблица динамики: число и суммарная площадь объектов каждого класса по эпохам (в единицах CRS²/px²)."""
    rows = []
    for e in sorted(epochs, key=_date_key):
        per: dict[str, dict] = defaultdict(lambda: {'count': 0, 'area': 0.0})
        for o in e.get('objects', []):
            per[str(o.get('class'))]['count'] += 1
            per[str(o.get('class'))]['area'] += float(shape(o['geometry']).area)
        for cls, v in sorted(per.items()):
            rows.append({'epoch': str(e['id']), 'date': e['date'], 'class': cls, **v})
    return rows


def event_summary(result: dict) -> list[dict]:
    """Количество событий каждого типа по каждой паре эпох."""
    out = []
    for p in result['pairs']:
        counts = {t: 0 for t in EVENT_TYPES}
        for ev in p['events']:
            counts[ev['type']] += 1
        out.append({'a': p['a'], 'b': p['b'], **counts})
    return out
