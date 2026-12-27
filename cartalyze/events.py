"""Шина событий Cartalyze (без Qt): лёгкая публикация/подписка между ядром, заданиями и интерфейсом.

Темы: 'project.changed', 'layer.added', 'layer.removed', 'run.finished', 'job.updated', 'ai.message'
(допускаются и другие строки). Подписчик ``'*'`` получает все события.

Потокобезопасность: подписка/отписка/публикация защищены блокировкой; подписчики вызываются синхронно
в потоке публикатора ВНЕ блокировки (подписчик может публиковать и отписываться). Исключение подписчика
записывается в журнал и не прерывает доставку остальным и не возвращается публикатору.
GUI-подписчики сами переносят обработку в GUI-поток (например, через сигнал Qt).
"""
from __future__ import annotations

import itertools
import logging
import threading
from collections.abc import Callable

from .i18n import tr

TOPICS = ('project.changed', 'layer.added', 'layer.removed', 'run.finished', 'job.updated', 'ai.message')
WILDCARD = '*'

_log = logging.getLogger('cartalyze.events')

Subscriber = Callable[..., None]


class EventBus:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._subs: dict[int, tuple[str, Subscriber]] = {}
        self._ids = itertools.count(1)
        self.errors = 0                      # число исключений подписчиков (для диагностики)

    def subscribe(self, topic: str, fn: Subscriber) -> int:
        """Подписать ``fn(topic=..., **payload)`` на тему; возвращает токен для отписки."""
        if not callable(fn):
            raise TypeError(tr('Подписчик должен быть вызываемым объектом'))
        topic = str(topic)
        if not topic:
            raise ValueError(tr('Пустая тема события'))
        with self._lock:
            token = next(self._ids)
            self._subs[token] = (topic, fn)
        return token

    def unsubscribe(self, token: int) -> bool:
        with self._lock:
            return self._subs.pop(token, None) is not None

    def subscribers(self, topic: str | None = None) -> int:
        with self._lock:
            return sum(1 for t, _ in self._subs.values() if topic is None or t == topic)

    def publish(self, topic: str, **payload) -> int:
        """Доставить событие; возвращает число подписчиков, обработавших его без ошибки."""
        with self._lock:
            targets = [fn for t, fn in self._subs.values() if t == topic or t == WILDCARD]
        delivered = 0
        for fn in targets:
            try:
                fn(topic=topic, **payload)
                delivered += 1
            except Exception:  # noqa: BLE001 — сбой подписчика не ломает публикатора
                with self._lock:
                    self.errors += 1
                _log.exception('Ошибка обработчика события %s', topic)
        return delivered

    def clear(self) -> None:
        with self._lock:
            self._subs.clear()


_bus: EventBus | None = None
_bus_lock = threading.Lock()


def get_bus() -> EventBus:
    global _bus
    if _bus is None:
        with _bus_lock:
            if _bus is None:
                _bus = EventBus()
    return _bus


def publish(topic: str, **payload) -> int:
    """Опубликовать в общей шине; никогда не возбуждает исключений (удобно для ядра)."""
    try:
        return get_bus().publish(topic, **payload)
    except Exception:  # noqa: BLE001
        _log.exception('Публикация события %s не удалась', topic)
        return 0
