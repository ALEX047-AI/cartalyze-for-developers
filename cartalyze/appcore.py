"""Ядро приложения: журналирование, перехват необработанных исключений, каталоги пользователя.

Журнал не содержит ключей API, текстов запросов к ИИ и содержимого карт: пишутся уровни, события и
сообщения об ошибках. Пути файлов пользователя в журнал не попадают, кроме имён файлов в сообщениях ошибок.
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import sys
import threading
import traceback
from pathlib import Path

LOG_NAME = 'cartalyze'
_installed = False
logging.getLogger(LOG_NAME).addHandler(logging.NullHandler())   # без настройки сообщения не выводятся на stderr


def user_data_dir() -> Path:
    """Каталог данных приложения (Windows: %APPDATA%, иначе XDG_DATA_HOME/~/.local/share)."""
    if os.name == 'nt':
        base = Path(os.environ.get('APPDATA') or Path.home() / 'AppData' / 'Roaming')
    else:
        base = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
    return base / 'Cartalyze'


def log_file() -> Path:
    return user_data_dir() / 'logs' / 'cartalyze.log'


def setup_logging(path: Path | None = None) -> logging.Logger:
    logger = logging.getLogger(LOG_NAME)
    if any(not isinstance(h, logging.NullHandler) for h in logger.handlers):
        return logger
    logger.setLevel(logging.INFO)
    try:
        target = path or log_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = logging.handlers.RotatingFileHandler(
            target, maxBytes=512_000, backupCount=3, encoding='utf-8')
    except OSError:                         # каталог недоступен: журнал только в памяти, приложение работает
        handler = logging.NullHandler()
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logger.addHandler(handler)
    return logger


def install_exception_hooks(on_error=None) -> None:
    """Необработанные исключения (главный и рабочие потоки) пишутся в журнал и не роняют интерфейс молча."""
    global _installed
    log = setup_logging()

    def report(exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        log.error('Необработанное исключение: %s', ''.join(traceback.format_exception(exc_type, exc, tb)))
        if on_error is not None:
            try:
                on_error(f'{exc_type.__name__}: {exc}')
            except Exception:               # noqa: BLE001 — обработчик ошибок не должен порождать новые
                pass

    sys.excepthook = report
    threading.excepthook = lambda a: report(a.exc_type, a.exc_value, a.exc_traceback)
    _installed = True
