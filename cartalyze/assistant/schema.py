"""Минимальная строгая проверка аргументов инструментов по JSON-схеме."""
from __future__ import annotations

import re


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
            raise ValidationError(f'{path}: ожидается {t}')
    if 'enum' in schema and value not in schema['enum']:
        raise ValidationError(f'{path}: допустимые значения {schema["enum"]}')
    if t in ('integer', 'number'):
        if 'minimum' in schema and value < schema['minimum']:
            raise ValidationError(f'{path}: меньше {schema["minimum"]}')
        if 'maximum' in schema and value > schema['maximum']:
            raise ValidationError(f'{path}: больше {schema["maximum"]}')
        if isinstance(value, float) and value != value:
            raise ValidationError(f'{path}: NaN недопустим')
    if t == 'string':
        if len(value) > schema.get('maxLength', 500):
            raise ValidationError(f'{path}: слишком длинная строка')
        if 'pattern' in schema and not re.fullmatch(schema['pattern'], value):
            raise ValidationError(f'{path}: недопустимый формат')
    if t == 'object':
        props = schema.get('properties', {})
        for req in schema.get('required', []):
            if req not in value:
                raise ValidationError(f'{path}.{req}: обязательное поле')
        extra = set(value) - set(props)
        if extra:
            raise ValidationError(f'{path}: неизвестные поля {sorted(extra)}')
        for k, v in value.items():
            validate(v, props[k], f'{path}.{k}')
    return value
