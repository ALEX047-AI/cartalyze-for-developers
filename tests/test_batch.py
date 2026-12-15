"""Пакетные операции: изоляция ошибок, отмена, повтор упавших (ТЗ §18)."""
import tempfile
import threading
import time
import unittest
from pathlib import Path

import cv2

from cartalyze.analysis import AnalysisParams
from cartalyze.batch import Batch, BatchError, run_pair_batch
from cartalyze.demo import make_pair


class BatchTests(unittest.TestCase):
    def test_pair_batch_with_corrupted_input(self):
        ref, mov, src, dst = make_pair()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            cv2.imwrite(str(d / 'a.png'), ref[:, :, ::-1])
            cv2.imwrite(str(d / 'b.png'), mov[:, :, ::-1])
            (d / 'broken.png').write_bytes(b'\x89PNG\r\n\x1a\nnot really a png')
            pairs = [{'name': 'ok', 'reference': d / 'a.png', 'moving': d / 'b.png',
                      'source_points': src, 'target_points': dst},
                     {'name': 'bad', 'reference': d / 'a.png', 'moving': d / 'broken.png',
                      'source_points': src, 'target_points': dst},
                     {'name': 'ok2', 'reference': d / 'b.png', 'moving': d / 'a.png',
                      'source_points': src, 'target_points': dst}]
            s = run_pair_batch(pairs, AnalysisParams(), d / 'out', timeout=120)
            states = {i['name']: i['state'] for i in s['items']}
            self.assertEqual(states, {'ok': 'succeeded', 'bad': 'failed', 'ok2': 'succeeded'})
            self.assertTrue((d / 'out' / 'ok' / 'changes.png').is_file())
            self.assertTrue((d / 'out' / 'batch_summary.json').is_file())
            self.assertIn('Error', [i for i in s['items'] if i['name'] == 'bad'][0]['error'])

    def test_cancel_item_and_whole_batch(self):
        b = Batch(max_parallel=1)
        started = threading.Event()

        def slow(cancel, progress):
            started.set()
            for _ in range(200):
                cancel.check()
                time.sleep(0.01)
            return 'done'
        x = b.add('slow', slow)
        y = b.add('next', lambda c, p: 'never')
        b.start()
        started.wait(5)
        b.cancel()
        b.wait(10)
        self.assertEqual(x.state, 'cancelled')
        self.assertEqual(y.state, 'cancelled')
        self.assertIsNone(x.result)

    def test_retry_only_failed(self):
        calls = {'flaky': 0, 'good': 0}

        def flaky(c, p):
            calls['flaky'] += 1
            if calls['flaky'] == 1:
                raise OSError('временный сбой')
            return 1

        def good(c, p):
            calls['good'] += 1
            return 2
        b = Batch(max_parallel=2)
        f, g = b.add('flaky', flaky), b.add('good', good)
        s = b.run(10)
        self.assertEqual(s['counts']['failed'], 1)
        s = b.retry_failed(10)
        self.assertEqual(s['counts']['succeeded'], 2)
        self.assertEqual(calls, {'flaky': 2, 'good': 1})
        self.assertEqual(f.attempts, 2)
        self.assertEqual(g.result, 2)

    def test_memory_budget_serializes(self):
        b = Batch(max_parallel=3, memory_budget=100)
        active, peak = [0], [0]
        lock = threading.Lock()

        def job(c, p):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.05)
            with lock:
                active[0] -= 1
        for i in range(3):
            b.add(f'j{i}', job, memory_bytes=80)
        b.run(10)
        self.assertEqual(peak[0], 1)
        with self.assertRaises(BatchError):
            b.add('x', job, kind='unknown')


if __name__ == '__main__':
    unittest.main()
