"""Выполнение длительных задач вне GUI-потока с отменой и обработкой ошибок."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QThread, Signal

from ..tasks import Cancelled, CancelToken


class TaskThread(QThread):
    progress = Signal(float, str)
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, func: Callable, parent=None) -> None:
        """`func(cancel: CancelToken, progress: Callable)` -> результат."""
        super().__init__(parent)
        self._func = func
        self.token = CancelToken()

    def run(self) -> None:
        if self._func is None:
            return
        try:
            result = self._func(self.token, lambda f, m: self.progress.emit(float(f), str(m)))
        except Cancelled:
            self.cancelled.emit()
        except Exception as exc:                     # показываем пользователю, а не роняем процесс
            self.failed.emit(f'{type(exc).__name__}: {exc}' if not str(exc) else str(exc))
        else:
            if self.token.cancelled:
                self.cancelled.emit()
            else:
                self.succeeded.emit(result)
        finally:
            # замыкание задачи держит проект, растры и результат; поток остаётся дочерним объектом окна —
            # без сброса каждый цикл «открыть–анализ–закрыть» удерживал ~300 МБ (профиль rc.3)
            self._func = None

    def cancel(self) -> None:
        self.token.cancel()
