"""Пакетные операции: очередь карт, пар эпох и экспериментов поверх AnalysisJob/JobRunner.

Свойства:
* у каждого элемента собственные состояние, прогресс и ошибка; сбой элемента не прерывает пакет;
* ограничен параллелизм (семафор JobRunner) и суммарный бюджет памяти одновременно выполняемых элементов;
* отмена всего пакета или отдельного элемента; повтор только упавших/отменённых элементов;
* сводка JSON для отчёта.
"""
from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .contracts import AnalysisJob, JobRunner, JobState, new_id, now_iso
from .i18n import tr
from .tasks import Cancelled, CancelToken

ItemFunc = Callable[[CancelToken, Callable[[float, str], None]], Any]


class BatchError(RuntimeError):
    """Ошибка конфигурации пакета."""


@dataclass
class BatchItem:
    name: str
    kind: str                          # map | pair | experiment
    func: ItemFunc
    memory_bytes: int = 0
    id: str = field(default_factory=lambda: new_id('item-'))
    attempts: int = 0
    job: AnalysisJob | None = None
    result: Any = None

    @property
    def state(self) -> str:
        return self.job.state.value if self.job else JobState.QUEUED.value

    def summary(self) -> dict:
        j = self.job
        return {'id': self.id, 'name': self.name, 'kind': self.kind, 'state': self.state,
                'progress': j.progress if j else 0.0, 'message': j.message if j else '',
                'error': j.error if j else '', 'attempts': self.attempts,
                'memory_bytes': int(self.memory_bytes),
                'started': j.started if j else '', 'finished': j.finished if j else ''}


class _MemoryBudget:
    """Суммарный бюджет памяти одновременно выполняемых элементов."""

    def __init__(self, limit: int) -> None:
        self.limit = int(limit)
        self.used = 0
        self._cv = threading.Condition()

    def acquire(self, amount: int, cancel: CancelToken) -> None:
        amount = min(int(amount), self.limit)      # элемент больше бюджета выполняется в одиночку
        with self._cv:
            while self.used + amount > self.limit:
                cancel.check()
                self._cv.wait(0.05)
            self.used += amount

    def release(self, amount: int) -> None:
        with self._cv:
            self.used -= min(int(amount), self.limit)
            self._cv.notify_all()


class Batch:
    def __init__(self, name: str | None = None, max_parallel: int = 2, memory_budget: int = 2 * 2**30) -> None:
        if max_parallel < 1:
            raise BatchError(tr('max_parallel должен быть >= 1'))
        if memory_budget <= 0:
            raise BatchError(tr('Бюджет памяти должен быть положительным'))
        self.id = new_id('batch-')
        self.name = tr('Пакет') if name is None else name
        self.items: list[BatchItem] = []
        self.runner = JobRunner(max_parallel)
        self.budget = _MemoryBudget(memory_budget)
        self.created = now_iso()
        self._cancelled = False

    def add(self, name: str, func: ItemFunc, kind: str = 'map', memory_bytes: int = 0) -> BatchItem:
        if kind not in ('map', 'pair', 'experiment'):
            raise BatchError(tr('Тип элемента: map | pair | experiment'))
        item = BatchItem(name, kind, func, max(0, int(memory_bytes)))
        self.items.append(item)
        return item

    def item(self, item_id: str) -> BatchItem:
        for it in self.items:
            if it.id == item_id:
                return it
        raise BatchError(tr('Элемент не найден: {item_id}', item_id=item_id))

    def _submit(self, item: BatchItem) -> None:
        item.attempts += 1
        item.result = None
        job = AnalysisJob(type=f'batch:{item.kind}', inputs={'item': item.name}, params={'batch': self.id})
        item.job = job

        def body(_job: AnalysisJob, cancel: CancelToken, progress):
            self.budget.acquire(item.memory_bytes, cancel)
            try:
                cancel.check()
                return item.func(cancel, progress)
            finally:
                self.budget.release(item.memory_bytes)

        def done(j: AnalysisJob) -> None:
            if j.state == JobState.SUCCEEDED:
                item.result = self.runner.results.get(j.result_id)

        if self._cancelled:
            job.cancel()
        self.runner.submit(job, body, on_done=done)

    def start(self) -> None:
        self._cancelled = False
        for it in self.items:
            if it.job is None:
                self._submit(it)

    def wait(self, timeout: float | None = None) -> None:
        deadline = None if timeout is None else time.monotonic() + timeout
        for it in self.items:
            if it.job is None:
                continue
            left = None if deadline is None else max(0.0, deadline - time.monotonic())
            self.runner.wait(it.job.id, left)

    def run(self, timeout: float | None = None) -> dict:
        self.start()
        self.wait(timeout)
        return self.summary()

    def cancel(self, item_id: str | None = None) -> None:
        targets = self.items if item_id is None else [self.item(item_id)]
        if item_id is None:
            self._cancelled = True
        for it in targets:
            if it.job is not None:
                it.job.cancel()

    def retry_failed(self, timeout: float | None = None) -> dict:
        """Повторить только элементы в состоянии failed/cancelled; успешные не пересчитываются."""
        self._cancelled = False
        todo = [it for it in self.items if it.job is not None and it.job.state in (JobState.FAILED, JobState.CANCELLED)]
        for it in todo:
            self._submit(it)
        for it in todo:
            self.runner.wait(it.job.id, timeout)
        return self.summary()

    def summary(self) -> dict:
        states = [it.state for it in self.items]
        return {'id': self.id, 'name': self.name, 'created': self.created,
                'total': len(self.items),
                'counts': {s: states.count(s) for s in ('queued', 'running', 'succeeded', 'failed', 'cancelled')},
                'items': [it.summary() for it in self.items]}

    def save_summary(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.summary(), ensure_ascii=False, indent=2), encoding='utf-8')
        return p


def _load_rgb(path: str | Path) -> np.ndarray:
    from .io_raster import load_raster, to_rgb_u8
    return to_rgb_u8(load_raster(path))


def pair_func(pair: dict, params, out: Path):
    """Функция элемента пакета: реальный анализ одной пары файлов с записью маски и meta.json."""
    import cv2

    from .analysis import run_analysis
    out = Path(out)

    def func(cancel: CancelToken, progress):
        progress(0.02, tr('Чтение'))
        from .analysis import nodata_kwargs
        from .io_raster import load_raster, to_rgb_u8
        rd, md = load_raster(pair['reference']), load_raster(pair['moving'])
        ref, mov = to_rgb_u8(rd), to_rgb_u8(md)
        cancel.check()
        res = run_analysis(ref, mov, params, pair.get('source_points'), pair.get('target_points'),
                           reference_geo=rd.geo, cancel=cancel, progress=progress, moving_geo=md.geo,
                           **nodata_kwargs(params, rd, md))
        folder = out / str(pair['name'])
        folder.mkdir(parents=True, exist_ok=True)
        ok, buf = cv2.imencode('.png', res.changes.astype(np.uint8) * 255)
        if not ok:
            raise RuntimeError(tr('Не удалось закодировать маску'))
        (folder / 'changes.png').write_bytes(buf.tobytes())
        meta = {'statistics': {k: v for k, v in res.statistics.items() if k != 'diagnostics'},
                'fit_rmse_px': res.fit_rmse_px, 'warnings': res.warnings,
                'changes_sha256': res.metadata.get('changes_sha256'), 'params': params.to_dict()}
        (folder / 'meta.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2, default=str),
                                          encoding='utf-8')
        return meta
    return func


def run_pair_batch(pairs: list[dict], params, out_dir: str | Path, max_parallel: int = 2,
                   memory_budget: int = 2 * 2**30, timeout: float | None = None) -> dict:
    """Реальный анализ (cartalyze.analysis.run_analysis) для каждой пары файлов.

    pairs: [{'name', 'reference', 'moving', 'source_points'?, 'target_points'?}]. Для каждой успешной пары в
    ``out_dir/<name>/`` пишутся маска изменений (PNG) и meta.json; сводка — ``out_dir/batch_summary.json``.
    """

    from .analysis import estimate_memory_bytes
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    batch = Batch(tr('Пакет пар'), max_parallel=max_parallel, memory_budget=memory_budget)

    for pair in pairs:
        mem = 0
        try:
            from .io_raster import raster_info
            ia, ib = raster_info(pair['reference']), raster_info(pair['moving'])
            mem = estimate_memory_bytes(np.empty((ia['height'], ia['width'], 0)), np.empty((ib['height'], ib['width'], 0)), params.method)
        except Exception:      # noqa: BLE001 — повреждённый вход обнаружится при выполнении элемента
            mem = 0
        batch.add(str(pair['name']), pair_func(pair, params, out), 'pair', mem)
    batch.run(timeout)
    batch.save_summary(out / 'batch_summary.json')
    return batch.summary()


__all__ = ['Batch', 'BatchError', 'BatchItem', 'Cancelled', 'pair_func', 'run_pair_batch']
