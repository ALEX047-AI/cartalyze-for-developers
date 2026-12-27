"""Единая система перевода интерфейса и отчётов.

Исходный язык строк — русский: сама русская строка служит ключом. Переводы лежат в
``cartalyze/locale/<язык>/*.json`` (по файлу на модуль: ``{"русская строка": "перевод"}``) и
объединяются при первом обращении. Нет перевода — возвращается русская строка (тест
``tests/test_i18n.py`` требует, чтобы для всех строк интерфейса перевод был).

Использование::

    from .i18n import tr, plural
    label.setText(tr('Открыть проект'))
    tr('Найдено {n} областей', n=5)           # подстановка — через str.format после перевода
    plural(n, 'точка', 'точки', 'точек')      # формы русского; в английском — перевод формы «одна»/«много»
    TITLES = {'manual': N_('по точкам')}      # константа: только пометка, перевод — tr(TITLES[k]) при показе

Язык выбирается при запуске (настройка ``language``) и меняется функцией :func:`set_language`;
окна, построенные до смены, перестраивает сам интерфейс. Строки, которые вычисляются при импорте
модуля (константы), нужно переводить в месте показа, а не в константе.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

LANGUAGES = {'ru': 'Русский', 'en': 'English'}   # i18n: skip — названия языков на самих языках
DEFAULT = 'ru'
LOCALE_DIR = Path(__file__).resolve().parent / 'locale'

_lang = DEFAULT
_catalogs: dict[str, dict[str, str]] = {}
_modules: dict[str, dict[str, dict[str, str]]] = {}


def language() -> str:
    """Текущий язык интерфейса: 'ru' или 'en'."""
    return _lang


def set_language(lang: str | None) -> str:
    """Установить язык; неизвестное значение — русский. Возвращает установленный язык."""
    global _lang
    _lang = lang if lang in LANGUAGES else DEFAULT
    return _lang


def _load(lang: str) -> None:
    per: dict[str, dict[str, str]] = {}
    merged: dict[str, str] = {}
    folder = LOCALE_DIR / lang
    if folder.is_dir():
        for f in sorted(folder.glob('*.json')):
            data = json.loads(f.read_text(encoding='utf-8'))
            per['cartalyze.' + f.stem] = data
            merged.update(data)
    _modules[lang] = per
    _catalogs[lang] = merged


def catalog(lang: str) -> dict[str, str]:
    """Объединённый словарь перевода для языка (загружается один раз)."""
    if lang not in _catalogs:
        _load(lang)
    return _catalogs[lang]


def reload() -> None:
    """Сбросить загруженные словари (для тестов и инструментов)."""
    _catalogs.clear()
    _modules.clear()


def _caller_module(depth: int) -> str:
    try:
        return sys._getframe(depth + 1).f_globals.get('__name__', '')
    except ValueError:                       # pragma: no cover — стек короче ожидаемого
        return ''


def _lookup(lang: str, text: str, module: str) -> str:
    """Перевод: сначала словарь модуля, из которого вызван перевод (одно русское слово может значить разное
    в разных окнах — «Вид» как меню и как столбец), затем общий словарь (константы из других модулей)."""
    if lang == DEFAULT:
        return text
    if lang not in _catalogs:
        _load(lang)
    own = _modules[lang].get(module)
    if own is not None and text in own:
        return own[text]
    return _catalogs[lang].get(text, text)


def tr(text: str, /, **kw) -> str:
    """Перевод строки на текущий язык; при ``kw`` — подстановка через ``str.format``."""
    if _lang != DEFAULT:
        text = _lookup(_lang, text, _caller_module(1))
    return text.format(**kw) if kw else text


def N_(text: str) -> str:  # noqa: N802 — общепринятое имя пометки (gettext)
    """Пометить строку как ключ перевода, не переводя её (константы модуля: перевод — в месте показа
    через ``tr(константа)``)."""
    return text


def tr_lang(lang: str, text: str, /, **kw) -> str:
    """Перевод на указанный язык без смены текущего (отчёт на другом языке)."""
    text = _lookup(lang, text, _caller_module(1))
    return text.format(**kw) if kw else text


def ru_plural_form(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n)) % 100
    if 11 <= n <= 14:
        return many
    return {1: one, 2: few, 3: few, 4: few}.get(n % 10, many)


def plural(n: int, one: str, few: str, many: str) -> str:
    """Форма слова для числа ``n``. По-русски — одна из трёх форм; по-английски — перевод формы
    ``one`` для 1 и формы ``many`` для остальных чисел."""
    if _lang == DEFAULT:
        return ru_plural_form(n, one, few, many)
    return _lookup(_lang, one if abs(int(n)) == 1 else many, _caller_module(1))


def num(x: float, digits: int = 1) -> str:
    """Число с ``digits`` знаками после запятой: по-русски десятичная запятая, по-английски точка."""
    s = f'{x:.{digits}f}'
    return s.replace('.', ',') if _lang == DEFAULT else s


def decimal_sep() -> str:
    return ',' if _lang == DEFAULT else '.'
