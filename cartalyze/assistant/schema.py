"""Минимальная строгая проверка аргументов инструментов по JSON-схеме."""
from __future__ import annotations

import re

from ..i18n import tr


class ValidationError(ValueError):
    """Аргументы не соответствуют схеме инструмента."""


_TYPES = {'string': str, 'integer': int, 'number': (int, float), 'boolean': bool,
          'object': dict, 'array': list}


def validate(value, schema: dict, path: str = 'args'):
    t = schema.get('type')
    if t:
        py = _TYPES[t]
        ok = isinstance(value, py) and not (t in ('integer', 'number') and isinstance(value, bool))
        if not ok:
            raise ValidationError(tr('{path}: ожидается {t}', path=path, t=t))
    if 'enum' in schema and value not in schema['enum']:
        raise ValidationError(tr('{path}: допустимые значения {values}', path=path, values=schema['enum']))
    if t in ('integer', 'number'):
        if 'minimum' in schema and value < schema['minimum']:
            raise ValidationError(tr('{path}: меньше {limit}', path=path, limit=schema['minimum']))
        if 'maximum' in schema and value > schema['maximum']:
            raise ValidationError(tr('{path}: больше {limit}', path=path, limit=schema['maximum']))
        if isinstance(value, float) and value != value:
            raise ValidationError(tr('{path}: NaN недопустим', path=path))
    if t == 'string':
        if len(value) > schema.get('maxLength', 500):
            raise ValidationError(tr('{path}: слишком длинная строка', path=path))
        if 'pattern' in schema and not re.fullmatch(schema['pattern'], value):
            raise ValidationError(tr('{path}: недопустимый формат', path=path))
    if t == 'object':
        props = schema.get('properties', {})
        for req in schema.get('required', []):
            if req not in value:
                raise ValidationError(tr('{path}.{req}: обязательное поле', path=path, req=req))
        extra = set(value) - set(props)
        if extra:
            raise ValidationError(tr('{path}: неизвестные поля {fields}', path=path, fields=sorted(extra)))
        for k, v in value.items():
            validate(v, props[k], f'{path}.{k}')
    return value
