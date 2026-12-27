"""Отмена и прогресс длительных задач (вне GUI-потока)."""
from __future__ import annotations

import threading
from collections.abc import Callable

from .i18n import tr


class Cancelled(Exception):
    """Операция отменена пользователем."""


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            raise Cancelled(tr('Операция отменена'))


ProgressFn = Callable[[float, str], None]


def noop_progress(_fraction: float, _message: str) -> None:
    return None
