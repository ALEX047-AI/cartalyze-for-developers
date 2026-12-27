"""Реестр фоновых заданий (единый для приложения): что выполняется, прогресс, итог, отмена.

``JobRegistry.instance()`` — потокобезопасный синглтон. ``reg.start(name, kind)`` возвращает
:class:`JobHandle`; ``handle.update(progress, message)``, ``handle.finish(ok, message)``,
``handle.cancel_token``. Каждое изменение публикуется в шину событий как ``'job.updated'`` с ``job=<словарь>``.
Хранятся все активные задания и не более ``keep_finished`` последних завершённых.
"""
from __future__ import annotations

import itertools
import threading
import time

from .events import publish
from .i18n import tr
from .tasks import CancelToken

STATUSES = ('running', 'succeeded', 'failed', 'cancelled')


def _now() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%S')


class JobHandle:
    def __init__(self, registry: JobRegistry, job_id: str, name: str, kind: str,
                 cancel_token: CancelToken | None = None) -> None:
        self._reg = registry
        self.id = job_id
        self.name = name
        self.kind = kind
        self.cancel_token = cancel_token or CancelToken()
        self.status = 'running'
        self.progress = 0.0
        self.message = ''
        self.started = _now()
        self.finished = ''

    @property
    def done(self) -> bool:
        return self.status != 'running'

    def to_dict(self) -> dict:
        return {'id': self.id, 'name': self.name, 'kind': self.kind, 'status': self.status,
                'progress': self.progress, 'message': self.message, 'started': self.started,
                'finished': self.finished}

    def update(self, progress: float | None = None, message: str | None = None) -> None:
        with self._reg._lock:
            if self.done:
                return
            if progress is not None:
                self.progress = float(min(1.0, max(0.0, float(progress))))
            if message is not None:
                self.message = str(message)[:200]
            snap = self.to_dict()
        publish('job.updated', job=snap)

    def finish(self, ok: bool = True, message: str = '', status: str | None = None) -> None:
        """Завершить задание. ``status`` явно: 'succeeded'|'failed'|'cancelled' (иначе по ``ok``)."""
        if status is not None and status not in STATUSES[1:]:
            raise ValueError(tr('Статус завершения: {statuses}', statuses=STATUSES[1:]))
        with self._reg._lock:
            if self.done:
                return
            if status is None:
                status = 'cancelled' if self.cancel_token.cancelled else ('succeeded' if ok else 'failed')
            self.status = status
            if status == 'succeeded':
                self.progress = 1.0
            if message:
                self.message = str(message)[:200]
            self.finished = _now()
            snap = self.to_dict()
            self._reg._trim()
        publish('job.updated', job=snap)

    def cancel(self) -> None:
        """Запросить отмену: исполнитель увидит ``cancel_token`` и завершит задание статусом cancelled."""
        self.cancel_token.cancel()
        with self._reg._lock:
            snap = self.to_dict()
        publish('job.updated', job={**snap, 'cancel_requested': True})


class JobRegistry:
    _instance: JobRegistry | None = None
    _instance_lock = threading.Lock()

    def __init__(self, keep_finished: int = 200) -> None:
        self._lock = threading.RLock()
        self._jobs: dict[str, JobHandle] = {}
        self._ids = itertools.count(1)
        self.keep_finished = max(0, int(keep_finished))

    @classmethod
    def instance(cls) -> JobRegistry:
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def start(self, name: str, kind: str = 'task', cancel_token: CancelToken | None = None,
              job_id: str | None = None) -> JobHandle:
        with self._lock:
            jid = str(job_id) if job_id else f'job{next(self._ids):05d}'
            if jid in self._jobs and not self._jobs[jid].done:
                raise ValueError(tr('Задание уже выполняется: {jid}', jid=jid))
            h = JobHandle(self, jid, str(name)[:200], str(kind)[:60], cancel_token)
            self._jobs.pop(jid, None)
            self._jobs[jid] = h          # порядок словаря — порядок запуска
            snap = h.to_dict()
        publish('job.updated', job=snap)
        return h

    def get(self, job_id: str) -> JobHandle | None:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel(self, job_id: str) -> bool:
        h = self.get(job_id)
        if h is None or h.done:
            return False
        h.cancel()
        return True

    def list(self, active_only: bool = False) -> list[dict]:
        with self._lock:
            return [h.to_dict() for h in self._jobs.values() if not (active_only and h.done)]

    def active(self) -> list[dict]:
        return self.list(active_only=True)

    def clear_finished(self) -> int:
        with self._lock:
            done = [k for k, h in self._jobs.items() if h.done]
            for k in done:
                del self._jobs[k]
            return len(done)

    def _trim(self) -> None:
        done = [k for k, h in self._jobs.items() if h.done]
        for k in done[:max(0, len(done) - self.keep_finished)]:
            del self._jobs[k]
