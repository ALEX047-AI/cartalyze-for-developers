"""WP A2: шина событий и реестр заданий (потокобезопасность, изоляция ошибок, интеграция с JobRunner)."""
from __future__ import annotations

import threading
import unittest

from cartalyze.contracts import AnalysisJob, JobRunner, JobState
from cartalyze.events import EventBus, get_bus
from cartalyze.jobs import JobRegistry
from cartalyze.tasks import Cancelled


class EventBusTests(unittest.TestCase):
    def test_subscribe_publish_unsubscribe(self):
        bus = EventBus()
        got = []
        tok = bus.subscribe('layer.added', lambda topic, **kw: got.append((topic, kw)))
        star = bus.subscribe('*', lambda topic, **kw: got.append(('*', topic)))
        self.assertEqual(bus.publish('layer.added', layer_id='x'), 2)
        self.assertEqual(bus.publish('run.finished'), 1)
        self.assertEqual(got, [('layer.added', {'layer_id': 'x'}), ('*', 'layer.added'), ('*', 'run.finished')])
        self.assertTrue(bus.unsubscribe(tok))
        self.assertFalse(bus.unsubscribe(tok))
        bus.unsubscribe(star)
        self.assertEqual(bus.publish('layer.added'), 0)
        with self.assertRaises(TypeError):
            bus.subscribe('x', 'не функция')

    def test_subscriber_exception_logged_not_propagated(self):
        bus = EventBus()
        got = []

        def bad(topic, **kw):
            raise RuntimeError('сбой подписчика')
        bus.subscribe('project.changed', bad)
        bus.subscribe('project.changed', lambda topic, **kw: got.append(kw['reason']))
        with self.assertLogs('cartalyze.events', level='ERROR'):
            delivered = bus.publish('project.changed', reason='test')
        self.assertEqual((delivered, got, bus.errors), (1, ['test'], 1))

    def test_thread_safety_and_reentrancy(self):
        bus = EventBus()
        counter = []
        lock = threading.Lock()

        def sub(topic, **kw):
            with lock:
                counter.append(1)
        tokens = [bus.subscribe('ai.message', sub) for _ in range(5)]

        def worker():
            for _ in range(200):
                bus.publish('ai.message', text='x')
        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(counter), 4 * 200 * 5)
        # подписчик может отписаться во время доставки
        once = []

        def self_removing(topic, **kw):
            once.append(1)
            bus.unsubscribe(tok2)
        tok2 = bus.subscribe('ai.message', self_removing)
        bus.publish('ai.message')
        bus.publish('ai.message')
        self.assertEqual(len(once), 1)
        for t in tokens:
            bus.unsubscribe(t)

    def test_global_bus_singleton(self):
        self.assertIs(get_bus(), get_bus())


class JobRegistryTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.tok = get_bus().subscribe('job.updated', lambda topic, **kw: self.events.append(kw['job']))

    def tearDown(self):
        get_bus().unsubscribe(self.tok)

    def test_lifecycle_and_events(self):
        reg = JobRegistry()
        h = reg.start('Импорт карты', 'import')
        h.update(0.5, 'половина')
        h.update(7, None)                        # прогресс ограничивается 0..1
        h.finish(True, 'готово')
        h.update(0.1, 'после завершения')        # игнорируется
        rows = reg.list()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(set(row), {'id', 'name', 'kind', 'status', 'progress', 'message', 'started', 'finished'})
        self.assertEqual((row['status'], row['progress'], row['message']), ('succeeded', 1.0, 'готово'))
        mine = [e for e in self.events if e['id'] == h.id]
        self.assertEqual([e['status'] for e in mine], ['running', 'running', 'running', 'succeeded'])
        self.assertEqual(mine[1]['progress'], 0.5)

    def test_cancel_and_failure(self):
        reg = JobRegistry(keep_finished=1)
        a = reg.start('A', 'analysis')
        self.assertTrue(reg.cancel(a.id))
        self.assertTrue(a.cancel_token.cancelled)
        a.finish(True)
        self.assertEqual(reg.get(a.id).status, 'cancelled')
        b = reg.start('B', 'analysis')
        b.finish(False, 'ошибка')
        self.assertEqual([r['id'] for r in reg.list()], [b.id])       # хранится 1 завершённое
        self.assertEqual(reg.list()[0]['status'], 'failed')
        self.assertFalse(reg.cancel(b.id))
        c = reg.start('C', 'x')
        self.assertEqual([r['id'] for r in reg.active()], [c.id])
        with self.assertRaises(ValueError):
            c.finish(status='странный')

    def test_singleton_and_concurrency(self):
        self.assertIs(JobRegistry.instance(), JobRegistry.instance())
        reg = JobRegistry(keep_finished=1000)

        def worker(n):
            for i in range(50):
                h = reg.start(f'{n}-{i}', 'stress')
                h.update(0.5, '')
                h.finish(True)
        threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        rows = reg.list()
        self.assertEqual(len(rows), 200)
        self.assertEqual(len({r['id'] for r in rows}), 200)
        self.assertTrue(all(r['status'] == 'succeeded' for r in rows))

    def test_job_runner_registers_jobs(self):
        reg = JobRegistry.instance()

        def ok(job, cancel, progress):
            progress(0.4, 'шаг')
            return 42

        def boom(job, cancel, progress):
            raise RuntimeError('сломалось')

        def cancelled(job, cancel, progress):
            raise Cancelled('стоп')
        runner = JobRunner()
        j1 = runner.submit(AnalysisJob('comparison'), ok, wait=True)
        j2 = runner.submit(AnalysisJob('comparison'), boom, wait=True)
        j3 = runner.submit(AnalysisJob('comparison'), cancelled, wait=True)
        self.assertEqual(j1.state, JobState.SUCCEEDED)
        self.assertEqual(runner.result(j1.id), 42)
        self.assertEqual(reg.get(j1.id).status, 'succeeded')
        self.assertEqual(reg.get(j2.id).status, 'failed')
        self.assertIn('сломалось', reg.get(j2.id).message)
        self.assertEqual(reg.get(j3.id).status, 'cancelled')
        self.assertIn(0.4, [e['progress'] for e in self.events if e['id'] == j1.id])
        self.assertEqual(reg.get(j1.id).kind, 'analysis-job')
        self.assertIs(reg.get(j1.id).cancel_token, j1.cancel_token)


if __name__ == '__main__':
    unittest.main()


class RunFinishedEventTests(unittest.TestCase):
    def test_store_result_publishes_run_finished(self):
        import numpy as np

        from cartalyze.analysis import AnalysisParams, run_analysis
        from cartalyze.events import get_bus
        from cartalyze.project import Project
        rng = np.random.default_rng(1)
        ref = rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)
        mov = ref.copy()
        mov[10:20, 10:20] = 255
        pts = [[5, 5], [58, 6], [6, 58], [57, 57]]
        res = run_analysis(ref, mov, AnalysisParams(), source_points=pts, target_points=pts)
        got = []
        tok = get_bus().subscribe('run.finished', lambda **p: got.append(p.get('run_id')))
        try:
            rec = Project().store_result(res)
        finally:
            get_bus().unsubscribe(tok)
        self.assertEqual(got, [rec.id])
