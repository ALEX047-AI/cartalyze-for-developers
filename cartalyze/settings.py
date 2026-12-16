"""Пользовательские настройки Cartalyze поверх QSettings('Cartalyze', 'Cartalyze').

Единая точка чтения/записи для всего приложения: ``get(key, default)``, ``set(key, value)`` и типизированные
помощники (``engine_default()``, ``memory_limit_bytes()`` …). Имена ключей совпадают с уже используемыми в коде
('theme', 'engine_default', 'memory_limit_gib', 'assistant/...', 'ai/...').

Ключи API здесь НЕ хранятся — только в ``cartalyze.assistant.keystore`` (системное хранилище или память сеанса).
Без PySide6 (CLI) используется хранилище в памяти: значения по умолчанию, изменения живут до конца процесса.
"""
from __future__ import annotations

from pathlib import Path

ORG = APP = 'Cartalyze'

# Ключ -> значение по умолчанию (тип значения по умолчанию задаёт приведение типа при чтении из QSettings).
DEFAULTS: dict[str, object] = {
    'theme': 'dark',                       # dark | light
    'language': 'ru',                      # доступен только русский интерфейс
    'ui_scale': 'auto',                    # auto | 1.0 | 1.25 | 1.5 (применяется при запуске)
    'default_crs': 'EPSG:4326',            # CRS новых проектов
    'coord_format': 'decimal',             # decimal | dms | projected
    'engine_default': 'native',            # native | qgis
    'memory_limit_gib': 4.0,
    'tiled_default': 'auto',               # auto | off | on
    'paths/projects': '',                  # пусто — Документы/Cartalyze
}
ENGINES = ('native', 'qgis')
TILED_MODES = ('auto', 'off', 'on')
COORD_FORMATS = ('decimal', 'dms', 'projected')
UI_SCALES = ('auto', '1.0', '1.25', '1.5')

_store = None


class _MemoryStore:
    """Замена QSettings без Qt: тот же минимальный интерфейс value/setValue/remove/sync."""

    def __init__(self) -> None:
        self._data: dict[str, object] = {}

    def value(self, key: str, default=None, type=None):  # noqa: A002 — совместимость с сигнатурой QSettings
        return self._data.get(key, default)

    def setValue(self, key: str, value) -> None:  # noqa: N802
        self._data[key] = value

    def remove(self, key: str) -> None:
        self._data.pop(key, None)

    def contains(self, key: str) -> bool:
        return key in self._data

    def sync(self) -> None:
        pass


def store():
    """Текущее хранилище: заданное через ``use_store`` или QSettings('Cartalyze', 'Cartalyze')."""
    global _store
    if _store is None:
        try:
            from PySide6.QtCore import QSettings
            _store = QSettings(ORG, APP)
        except ImportError:                  # CLI без Qt
            _store = _MemoryStore()
    return _store


def use_store(settings) -> None:
    """Подменить хранилище (тесты, окно с собственным QSettings). ``None`` — вернуть стандартное."""
    global _store
    _store = settings


def _coerce(value, default):
    if value is None:
        return default
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ('true', '1', 'yes', 'on')
    if isinstance(default, int) and not isinstance(default, bool):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default
    if isinstance(default, float):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default
    if isinstance(default, str):
        return str(value)
    return value


def get(key: str, default=None):
    """Значение настройки; тип приводится к типу ``default`` (или значения из DEFAULTS)."""
    if default is None:
        default = DEFAULTS.get(key)
    return _coerce(store().value(key, default), default)


def set(key: str, value) -> None:  # noqa: A001 — имя из согласованного API (settings.set)
    store().setValue(key, value)


def sync() -> None:
    s = store()
    if hasattr(s, 'sync'):
        s.sync()


# ---------------------------------------------------------------- типизированные помощники

def theme() -> str:
    t = get('theme')
    return t if t in ('dark', 'light') else 'dark'


def engine_default() -> str:
    e = get('engine_default')
    return e if e in ENGINES else 'native'


def memory_limit_gib() -> float:
    v = get('memory_limit_gib')
    return min(64.0, max(0.25, float(v)))


def memory_limit_bytes() -> int:
    return int(memory_limit_gib() * 2 ** 30)


def tiled_default() -> str:
    t = get('tiled_default')
    return t if t in TILED_MODES else 'auto'


def default_crs() -> str:
    return get('default_crs') or 'EPSG:4326'


def coord_format() -> str:
    f = get('coord_format')
    return f if f in COORD_FORMATS else 'decimal'


def ui_scale() -> str:
    s = get('ui_scale')
    return s if s in UI_SCALES else 'auto'


def apply_ui_scale_env() -> None:
    """Вызвать ДО создания QApplication: масштаб интерфейса через QT_SCALE_FACTOR (если не задан вручную)."""
    import os
    s = ui_scale()
    if s != 'auto' and not os.environ.get('QT_SCALE_FACTOR'):
        os.environ['QT_SCALE_FACTOR'] = s


def projects_dir() -> Path:
    p = get('paths/projects')
    return Path(p) if p else Path.home() / 'Documents' / 'Cartalyze'


def data_paths() -> dict[str, Path]:
    """Каталоги данных приложения (фактически используемые программой)."""
    from .appcore import log_file, user_data_dir
    data = user_data_dir()
    autosave = data / 'autosave'
    try:
        from PySide6.QtCore import QStandardPaths
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
        if base:
            autosave = Path(base) / 'autosave'
        cache_base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
        cache = Path(cache_base) if cache_base else data / 'cache'
    except ImportError:
        cache = data / 'cache'
    return {'projects': projects_dir(), 'data': data, 'autosave': autosave, 'cache': cache,
            'logs': log_file().parent}


def as_dict() -> dict:
    """Все известные настройки (без ключей API) — для диагностики."""
    return {k: get(k) for k in DEFAULTS}


__all__ = ['DEFAULTS', 'apply_ui_scale_env', 'as_dict', 'coord_format', 'data_paths', 'default_crs',
           'engine_default', 'get', 'memory_limit_bytes', 'memory_limit_gib', 'projects_dir', 'set', 'store',
           'theme', 'tiled_default', 'ui_scale', 'use_store']
