"""Редактор разметки: неизменяемый слой предсказаний + отдельный слой пользовательских правок.

Исходное предсказание никогда не изменяется: все действия пользователя записываются как правки
(id, время, действие, ссылка на исходный объект, данные). Итоговая («исправленная») версия вычисляется
применением правок к копии предсказания. Undo/Redo перемещают правки между активным списком и стеком
повтора; новая правка очищает стек повтора.
"""
from __future__ import annotations

import copy
import json
import time
import uuid
from pathlib import Path

from shapely.geometry import shape

ACTIONS = ('change_class', 'edit_geometry', 'add', 'delete', 'accept', 'reject')


class EditError(ValueError):
    """Недопустимая правка (неизвестный объект, невалидная геометрия, неизвестное действие)."""


def validate_geometry(geometry: dict) -> None:
    """Геометрия GeoJSON: валидна по shapely; у площадных объектов площадь > 0."""
    try:
        g = shape(geometry)
    except Exception as exc:  # noqa: BLE001 — любая ошибка разбора означает невалидную геометрию
        raise EditError(f'Некорректная геометрия: {exc}') from exc
    if g.is_empty:
        raise EditError('Пустая геометрия')
    if not g.is_valid:
        from shapely.validation import explain_validity
        raise EditError(f'Невалидная геометрия: {explain_validity(g)}')
    if g.geom_type in ('Polygon', 'MultiPolygon') and g.area <= 0:
        raise EditError('Площадь полигона должна быть больше нуля')


class AnnotationEditor:
    def __init__(self, predictions: list[dict], source: str = '', layer_id: str | None = None) -> None:
        self._pred = tuple(copy.deepcopy(list(predictions)))
        ids = [o.get('id') for o in self._pred]
        if any(i is None for i in ids) or len(set(map(str, ids))) != len(ids):
            raise EditError('У объектов предсказания должны быть уникальные id')
        self.source = source
        self.layer_id = layer_id or uuid.uuid4().hex[:8]
        self.edits: list[dict] = []
        self._redo: list[dict] = []

    # ---- доступ -------------------------------------------------------------
    @property
    def predictions(self) -> list[dict]:
        """Копия исходного предсказания (изменения копии не влияют на редактор)."""
        return copy.deepcopy(list(self._pred))

    def _current(self) -> dict[str, dict]:
        objs = {str(o['id']): dict(copy.deepcopy(o), status='predicted', origin='prediction') for o in self._pred}
        for e in self.edits:
            t, a = e['target'], e['action']
            if a == 'add':
                objs[t] = dict(copy.deepcopy(e['data']['object']), id=t, status='added', origin='user')
                continue
            obj = objs.get(t)
            if obj is None:
                continue
            if a == 'change_class':
                obj['class'] = e['data']['class']
                obj['status'] = 'edited'
            elif a == 'edit_geometry':
                obj['geometry'] = copy.deepcopy(e['data']['geometry'])
                obj['status'] = 'edited'
            elif a == 'delete':
                objs.pop(t)
            elif a == 'accept':
                obj['status'] = 'accepted'
            elif a == 'reject':
                obj['status'] = 'rejected'
            obj.setdefault('edit_ids', []).append(e['id'])
        return objs

    def effective_objects(self, include_rejected: bool = False) -> list[dict]:
        """Итоговые объекты: предсказание с применёнными правками (отклонённые по умолчанию исключены)."""
        return [o for o in self._current().values() if include_rejected or o['status'] != 'rejected']

    # ---- правки -------------------------------------------------------------
    def apply(self, action: str, target: str | int | None = None, **data) -> dict:
        if action not in ACTIONS:
            raise EditError(f'Действие: {ACTIONS}')
        cur = self._current()
        if action == 'add':
            obj = data.get('object')
            if not isinstance(obj, dict) or 'geometry' not in obj:
                raise EditError('Для добавления нужен объект с геометрией')
            validate_geometry(obj['geometry'])
            target = str(target) if target is not None else f'u-{uuid.uuid4().hex[:8]}'
            if target in cur:
                raise EditError(f'Объект уже существует: {target}')
            data = {'object': copy.deepcopy(obj)}
        else:
            target = str(target)
            if target not in cur:
                raise EditError(f'Объект не найден: {target}')
            if action == 'change_class':
                cls = str(data.get('class', '')).strip()
                if not cls:
                    raise EditError('Не указан класс')
                data = {'class': cls, 'previous': cur[target].get('class')}
            elif action == 'edit_geometry':
                validate_geometry(data.get('geometry'))
                data = {'geometry': copy.deepcopy(data['geometry'])}
            else:
                data = {}
        source_ref = target if any(str(o['id']) == target for o in self._pred) else None
        edit = {'id': uuid.uuid4().hex[:10], 'time': time.strftime('%Y-%m-%dT%H:%M:%S'), 'action': action,
                'target': target, 'source_object': source_ref, 'data': data}
        self.edits.append(edit)
        self._redo.clear()
        return edit

    def change_class(self, target, cls: str) -> dict:
        return self.apply('change_class', target, **{'class': cls})

    def edit_geometry(self, target, geometry: dict) -> dict:
        return self.apply('edit_geometry', target, geometry=geometry)

    def add(self, obj: dict, target=None) -> dict:
        return self.apply('add', target, object=obj)

    def delete(self, target) -> dict:
        return self.apply('delete', target)

    def accept(self, target) -> dict:
        return self.apply('accept', target)

    def reject(self, target) -> dict:
        return self.apply('reject', target)

    @property
    def can_undo(self) -> bool:
        return bool(self.edits)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> dict | None:
        if not self.edits:
            return None
        e = self.edits.pop()
        self._redo.append(e)
        return e

    def redo(self) -> dict | None:
        if not self._redo:
            return None
        e = self._redo.pop()
        self.edits.append(e)
        return e

    # ---- статистика ---------------------------------------------------------
    def statistics(self, which: str = 'corrected') -> dict:
        """Количество и площадь (единицы координат геометрии; для пиксельной разметки — px²) по классам."""
        objs = self.predictions if which == 'prediction' else self.effective_objects() if which == 'corrected' \
            else None
        if objs is None:
            raise EditError("which: 'prediction' или 'corrected'")
        out: dict[str, dict] = {}
        for o in objs:
            c = out.setdefault(str(o.get('class')), {'count': 0, 'area': 0.0})
            c['count'] += 1
            try:
                c['area'] += float(shape(o['geometry']).area)
            except Exception:  # noqa: BLE001
                pass
        return {'layer': which, 'classes': out, 'total': sum(v['count'] for v in out.values())}

    # ---- сериализация и экспорт ---------------------------------------------
    def to_dict(self) -> dict:
        return {'layer_id': self.layer_id, 'source': self.source, 'predictions': self.predictions,
                'edits': copy.deepcopy(self.edits), 'redo': copy.deepcopy(self._redo)}

    @classmethod
    def from_dict(cls, data: dict) -> AnnotationEditor:
        ed = cls(data.get('predictions', []), data.get('source', ''), data.get('layer_id'))
        for e in data.get('edits', []):
            if e.get('action') not in ACTIONS:
                raise EditError(f'Неизвестное действие в проекте: {e.get("action")}')
            ed.edits.append(copy.deepcopy(e))
        ed._redo = copy.deepcopy(data.get('redo', []))
        return ed

    @staticmethod
    def _fc(objs: list[dict], layer: str, crs: str | None) -> dict:
        feats = []
        for o in objs:
            props = {k: v for k, v in o.items() if k not in ('geometry',)}
            props['layer'] = layer
            feats.append({'type': 'Feature', 'id': o.get('id'), 'geometry': o['geometry'], 'properties': props})
        fc: dict = {'type': 'FeatureCollection', 'features': feats}
        if crs:
            fc['crs'] = {'type': 'name', 'properties': {'name': crs}}
        return fc

    def export_geojson(self, path: str | Path, which: str = 'corrected', crs: str | None = None) -> Path:
        """Экспорт исходного предсказания (which='prediction') или исправленной версии ('corrected')."""
        if which == 'prediction':
            objs = self.predictions
        elif which == 'corrected':
            objs = self.effective_objects()
        else:
            raise EditError("which: 'prediction' или 'corrected'")
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + '.tmp')
        tmp.write_text(json.dumps(self._fc(objs, which, crs), ensure_ascii=False, indent=1), encoding='utf-8')
        tmp.replace(p)
        return p
