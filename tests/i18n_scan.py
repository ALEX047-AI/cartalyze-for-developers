"""Разбор исходников для проверки перевода: русские строки вне tr(), строки-ключи tr()/plural().

Используется тестом ``tests/test_i18n.py`` и инструментом ``tools/i18n/status.py``.

Строка с кириллицей допустима без tr(), если это:
* строка документации модуля, класса или функции;
* аргумент вызова журнала (``log.info(...)``, ``logger.warning(...)``, ``setup_logging().info(...)``);
* строка на строке исходника с пометкой ``# i18n: skip`` (данные, а не текст интерфейса: например,
  русские ключевые слова для разбора запроса пользователя);
* модуль из ``EXCLUDED`` — инструменты разработчика и командная строка (их язык — русский, см. KNOWN_LIMITATIONS).
"""
from __future__ import annotations

import ast
import re
import string
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'cartalyze'
CYR = re.compile('[А-Яа-яЁё]')
TR_FUNCS = {'tr', 'tr_lang', 'plural', 'N_'}
LOG_METHODS = {'debug', 'info', 'warning', 'warn', 'error', 'exception', 'critical', 'log'}
SKIP_MARK = '# i18n: skip'
EXCLUDED = {
    'cli.py': 'командная строка: вывод для сценариев, язык — русский',
    'selftest.py': 'протокол самопроверки для разработчика',
    'cv_model_data.py': 'данные обученной модели',
    'gui/ui_audit.py': 'инструмент проверки вёрстки',
    'gui/control_audit.py': 'инструмент аудита органов управления',
    'gui/screens.py': 'инструмент снимков экрана',
}


def modules() -> list[Path]:
    out = []
    for p in sorted(PKG.rglob('*.py')):
        rel = p.relative_to(PKG).as_posix()
        if rel not in EXCLUDED:
            out.append(p)
    return out


def catalog_name(path: Path) -> str:
    """Имя файла словаря для модуля: cartalyze/gui/main_window.py → gui.main_window.json."""
    return '.'.join(path.relative_to(PKG).with_suffix('').parts) + '.json'


def _func_name(call: ast.Call) -> str:
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ''


def _is_log_call(call: ast.Call) -> bool:
    f = call.func
    if not (isinstance(f, ast.Attribute) and f.attr in LOG_METHODS):
        return False
    recv = ast.unparse(f.value).lower()
    return 'log' in recv


def _docstrings(tree: ast.AST) -> set[int]:
    ids = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body:
            first = n.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                ids.add(id(first.value))
    return ids


def analyse(path: Path) -> tuple[list[tuple[int, str]], list[tuple[int, str, str]]]:
    """(непереведённые русские строки [(строка, текст)], ключи перевода [(строка, функция, текст)])."""
    src = path.read_text(encoding='utf-8')
    lines = src.splitlines()
    tree = ast.parse(src)
    docs = _docstrings(tree)
    allowed: set[int] = set(docs)
    keys: list[tuple[int, str, str]] = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        name = _func_name(n)
        if name in TR_FUNCS:
            args = n.args[1:] if name in ('tr_lang', 'plural') else n.args[:1]
            for a in args:
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    keys.append((a.lineno, name, a.value))
                    allowed.add(id(a))
        elif _is_log_call(n):
            for sub in ast.walk(n):
                allowed.add(id(sub))
    bad: list[tuple[int, str]] = []
    seen_joined: set[int] = set()
    for n in ast.walk(tree):          # обход в ширину: f-строка раньше своих частей
        if isinstance(n, ast.JoinedStr):
            if id(n) in allowed:
                continue
            for v in n.values:
                seen_joined.add(id(v))
            text = ''.join(v.value for v in n.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
            if CYR.search(text) and SKIP_MARK not in lines[n.lineno - 1]:
                bad.append((n.lineno, ast.unparse(n)))
        elif isinstance(n, ast.Constant) and isinstance(n.value, str):
            if id(n) in allowed or id(n) in seen_joined or not CYR.search(n.value):
                continue
            if SKIP_MARK in lines[n.lineno - 1] or (n.end_lineno and SKIP_MARK in lines[n.end_lineno - 1]):
                continue
            bad.append((n.lineno, n.value))
    return sorted(bad), keys


def fields(text: str) -> set[str]:
    """Имена подстановок {name} в строке формата (пустое множество, если строка не формат)."""
    try:
        return {f for _, f, _, _ in string.Formatter().parse(text) if f is not None}
    except ValueError:
        return {'<ошибка формата>'}
