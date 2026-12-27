"""Типизированные контракты Cartalyze 2.0 (не зависят от Qt).

Цепочка: UI -> Project Manager -> AnalysisJob -> backend (GIS/Comparison/CV) -> Results Storage -> UI.
AI-помощник вызывает те же сервисы через реестр инструментов и получает идентификатор результата.

Контракты — простые dataclass с ``to_dict``/``from_dict``; существующие классы RC.4 (Layer, AnalysisParams,
AnalysisResult из ``analysis``) сохранены, а здесь описаны обобщённые записи для хранения и обмена.
"""
from __future__ import annotations

import hashlib
import json
import platform
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from enum import Enum
from typing import Any

from . import __version__
from .i18n import tr
from .tasks import Cancelled, CancelToken


def new_id(prefix: str = '') -> str:
    return f'{prefix}{uuid.uuid4().hex[:12]}'


def now_iso() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%S')


class _Record:
    """Сериализация dataclass без потери неизвестных полей нет: лишние ключи игнорируются."""

    def to_dict(self) -> dict:
        return asdict(self)  # type: ignore[call-overload]

    @classmethod
    def from_dict(cls, data: dict):
        names = {f.name for f in fields(cls)}  # type: ignore[arg-type]
        return cls(**{k: v for k, v in dict(data).items() if k in names})


@dataclass
class Source(_Record):
    """Исходный файл (только чтение). Хеш позволяет проверить relink."""
    id: str
    path: str
    sha256: str
    size: int
    kind: str                      # raster | vector
    crs: str | None = None
    license: str = ''
    origin: str = ''


@dataclass
class MapLayer(_Record):
    id: str
    name: str
    source_id: str
    role: str = 'other'
    visible: bool = True
    opacity: float = 1.0
    style: dict = field(default_factory=dict)   # стиль не меняет исходные данные


@dataclass
class Epoch(_Record):
    id: str
    layer_id: str
    date: str                      # ГГГГ[-ММ[-ДД]]
    date_uncertainty_years: float = 0.0
    source: str = ''
    note: str = ''


@dataclass
class ROI(_Record):
    id: str
    geometry: dict                 # GeoJSON-геометрия в пикселях эталона или в CRS
    crs: str | None = None
    name: str = ''


@dataclass
class GCP(_Record):
    """Опорная точка: source (совмещаемая карта) -> target (эталон). role: fit | holdout."""
    id: str
    sx: float
    sy: float
    tx: float
    ty: float
    enabled: bool = True
    role: str = 'fit'


@dataclass
class Transform(_Record):
    kind: str                      # affine | homography
    matrix: list                   # 2x3 или 3x3
    direction: str = 'moving->reference'
    interpolation: str = 'bilinear'
    fit_rmse_px: float | None = None
    holdout_rmse_px: float | None = None
    residuals_px: list = field(default_factory=list)


class JobState(str, Enum):
    QUEUED = 'queued'
    RUNNING = 'running'
    SUCCEEDED = 'succeeded'
    FAILED = 'failed'
    CANCELLED = 'cancelled'


TERMINAL = {JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED}


@dataclass
class JobResult(_Record):
    """Обобщённая запись результата (AnalysisResult контракта 2.0)."""
    id: str
    job_id: str
    kind: str
    artifacts: dict = field(default_factory=dict)      # имя -> относительный путь / значение
    crs: str | None = None
    units: str = 'px'
    warnings: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    provenance: dict = field(default_factory=dict)
    created: str = field(default_factory=now_iso)
    hashes: dict = field(default_factory=dict)


@dataclass
class Annotation(_Record):
    id: str
    kind: str                      # point | line | polygon | label | roi | note
    geometry: dict
    text: str = ''
    category: str = ''
    created: str = field(default_factory=now_iso)


@dataclass
class Experiment(_Record):
    id: str
    name: str
    algorithms: list
    parameters: dict
    repeats: int = 1
    seed: int = 17
    backend: str = 'native'
    inputs: dict = field(default_factory=dict)          # имя -> sha256
    tolerances: dict = field(default_factory=dict)      # фиксируются ДО финального теста


@dataclass
class ProviderProfile(_Record):
    id: str
    provider: str
    endpoint: str
    model: str
    key_ref: str = ''              # имя переменной окружения / запись keyring; сам ключ не хранится
    timeout: float = 60.0
    temperature: float = 0.2
    max_tokens: int = 1024
    context_limit: int = 16000
    max_tool_calls: int = 8


def environment_info() -> dict:
    import numpy
    info = {'app_version': __version__, 'python': platform.python_version(), 'platform': platform.platform(),
            'machine': platform.machine(), 'processor': platform.processor() or '', 'numpy': numpy.__version__}
    try:
        import cv2
        info['opencv'] = cv2.__version__
    except ImportError:
        pass
    try:
        import os
        info['cpu_count'] = os.cpu_count()
    except Exception:  # noqa: BLE001
        pass
    return info


def stable_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


@dataclass
class AnalysisJob:
    """Задание анализа. Переходы: queued -> running -> succeeded|failed|cancelled (атомарно)."""
    type: str
    inputs: dict = field(default_factory=dict)
    params: dict = field(default_factory=dict)
    backend: str = 'native'
    algorithm_version: str = __version__
    seed: int = 17
    id: str = field(default_factory=lambda: new_id('job-'))
    state: JobState = JobState.QUEUED
    progress: float = 0.0
    message: str = ''
    error: str = ''
    created: str = field(default_factory=now_iso)
    started: str = ''
    finished: str = ''
    result_id: str = ''
    cancel_token: CancelToken = field(default_factory=CancelToken, repr=False, compare=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def to_dict(self) -> dict:
        return {'id': self.id, 'type': self.type, 'inputs': self.inputs, 'params': self.params,
                'backend': self.backend, 'algorithm_version': self.algorithm_version, 'seed': self.seed,
                'state': self.state.value, 'progress': self.progress, 'message': self.message,
                'error': self.error, 'created': self.created, 'started': self.started,
                'finished': self.finished, 'result_id': self.result_id}

    def _transition(self, new: JobState, allowed: set[JobState]) -> bool:
        with self._lock:
            if self.state not in allowed:
                return False
            self.state = new
            if new == JobState.RUNNING:
                self.started = now_iso()
            if new in TERMINAL:
                self.finished = now_iso()
            return True

    def cancel(self) -> None:
        self.cancel_token.cancel()
        self._transition(JobState.CANCELLED, {JobState.QUEUED})

    def set_progress(self, fraction: float, message: str = '') -> None:
        self.progress = float(min(1.0, max(0.0, fraction)))
        self.message = str(message)[:200]


JobFunc = Callable[[AnalysisJob, CancelToken, Callable[[float, str], None]], Any]


def _register_job(job: AnalysisJob):
    """Зарегистрировать задание в общем реестре (cartalyze.jobs); сбой реестра не мешает заданию."""
    try:
        from .jobs import JobRegistry
        return JobRegistry.instance().start(job.type, 'analysis-job', cancel_token=job.cancel_token,
                                            job_id=job.id)
    except Exception:  # noqa: BLE001
        return None


class JobRunner:
    """Исполнитель заданий: отдельный поток на задание, ограничение параллелизма, хранение результатов.

    Отменённое задание никогда не получает состояние succeeded, даже если функция успела вернуть значение.
    """

    def __init__(self, max_parallel: int = 2) -> None:
        self.jobs: dict[str, AnalysisJob] = {}
        self.results: dict[str, Any] = {}
        self._sem = threading.Semaphore(max(1, int(max_parallel)))
        self._threads: dict[str, threading.Thread] = {}

    def submit(self, job: AnalysisJob, func: JobFunc, on_done: Callable[[AnalysisJob], None] | None = None,
               wait: bool = False) -> AnalysisJob:
        self.jobs[job.id] = job

        def body() -> None:
            with self._sem:
                if not job._transition(JobState.RUNNING, {JobState.QUEUED}):
                    if on_done:
                        on_done(job)
                    return
                handle = _register_job(job)

                def progress(fraction: float, message: str = '') -> None:
                    job.set_progress(fraction, message)
                    if handle is not None:
                        handle.update(job.progress, job.message)

                try:
                    value = func(job, job.cancel_token, progress)
                    if job.cancel_token.cancelled:
                        raise Cancelled(tr('Операция отменена'))
                except Cancelled:
                    job._transition(JobState.CANCELLED, {JobState.RUNNING})
                except Exception as exc:  # noqa: BLE001 — ошибка изолирована в задании
                    job.error = f'{type(exc).__name__}: {exc}'
                    job._transition(JobState.FAILED, {JobState.RUNNING})
                else:
                    rid = new_id('res-')
                    self.results[rid] = value
                    job.result_id = rid
                    job.progress = 1.0
                    if not job._transition(JobState.SUCCEEDED, {JobState.RUNNING}):
                        self.results.pop(rid, None)
                        job.result_id = ''
                if handle is not None:
                    handle.finish(job.state == JobState.SUCCEEDED, job.error or job.message,
                                  status=job.state.value if job.state in TERMINAL else 'failed')
            if on_done:
                on_done(job)

        if wait:
            body()
        else:
            t = threading.Thread(target=body, name=job.id, daemon=True)
            self._threads[job.id] = t
            t.start()
        return job

    def wait(self, job_id: str, timeout: float | None = None) -> AnalysisJob:
        t = self._threads.get(job_id)
        if t is not None:
            t.join(timeout)
        return self.jobs[job_id]

    def cancel(self, job_id: str) -> None:
        self.jobs[job_id].cancel()

    def result(self, job_id: str) -> Any:
        job = self.jobs[job_id]
        if job.state != JobState.SUCCEEDED:
            raise RuntimeError(tr('Задание {job_id} не завершилось успешно: {state}', job_id=job_id, state=job.state.value))
        return self.results[job.result_id]
