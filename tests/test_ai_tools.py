"""CT-07, CT-16, CT-27: реестр инструментов AI Center — схемы, полномочия, отказ без выполнения кода."""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from cartalyze.ai.tools import REQUIRED_TOOLS, ToolContext, ToolRegistry
from cartalyze.project import Project
from tests.helpers import write_pair


def demo_project(folder: Path, dated: bool = True) -> Project:
    """Сохранённый проект с demo-парой (reference/moving) и ручными точками."""
    ref, mov, src, dst, *_ = write_pair(folder)
    p = Project('Демо AI')
    a = p.add_layer(ref, 'Эпоха 1990', 'reference')
    b = p.add_layer(mov, 'Эпоха 2020', 'moving')
    if dated:
        p.set_date(a.id, '1990')
        p.set_date(b.id, '2020')
    p.set_points(src.tolist(), dst.tolist())
    p.save(folder / 'demo.czproj')
    return p


class ToolRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / 'проект с пробелом'
        self.project = demo_project(self.dir)
        self.confirmed: list[str] = []
        self.ctx = ToolContext(self.project, confirm=lambda m: self.confirmed.append(m) or True)
        self.reg = ToolRegistry()

    def tearDown(self):
        self.tmp.cleanup()

    def test_required_tools_with_schema_and_access(self):
        for name in REQUIRED_TOOLS:
            t = self.reg.tools[name]
            self.assertEqual(t.parameters['type'], 'object')
            self.assertIn(t.access, ('read', 'compute', 'modify'))
        self.assertEqual(self.reg.tools['create_annotation'].access, 'modify')
        self.assertEqual(self.reg.tools['export_report'].access, 'modify')
        self.assertEqual(len(self.reg.specs()), len(self.reg.tools))

    def test_unknown_tool_rejected_ct16(self):
        for name in ('run_shell', 'exec_python', 'os.system', 'delete_file', 'http_get'):
            out = self.reg.call(self.ctx, name, {'cmd': 'rm -rf /'})
            self.assertFalse(out['ok'])
            self.assertTrue(out['rejected'])
        self.assertEqual(self.ctx.runner.jobs, {})          # ни одно задание не создано

    def test_invalid_command_rejected_ct07(self):
        cases = [('run_comparison', {'threshold': 999}), ('run_comparison', {'method': 'exec'}),
                 ('run_comparison', '{bad json'), ('inspect_crs', {'layer_id': '../../etc'}),
                 ('run_comparison', {'extra': "__import__('os')"}), ('run_registration', {}),
                 ('create_annotation', {'kind': 'roi', 'rect': ['a', 1, 2, 3]}),
                 ('run_experiment', {'key': 'stress', 'repeats': 100})]
        for name, args in cases:
            with self.subTest(name=name, args=args):
                out = self.reg.call(self.ctx, name, args)
                self.assertFalse(out['ok'])
                self.assertTrue(out.get('rejected'))
        self.assertEqual(self.ctx.runner.jobs, {})
        self.assertEqual(self.confirmed, [])

    def test_path_escape_rejected_ct27(self):
        before = sorted(p.name for p in Path(self.tmp.name).iterdir())
        for name in ('../outside.html', '..\\outside.html', 'C:/Windows/x.html', '/tmp/x.html', 'a/../../x.html'):
            with self.subTest(name=name):
                out = self.reg.call(self.ctx, 'export_report', {'filename': name})
                self.assertFalse(out['ok'])
        self.assertEqual(sorted(p.name for p in Path(self.tmp.name).iterdir()), before)
        self.assertEqual(self.confirmed, [])                  # отклонено до запроса подтверждения

    def test_read_tools(self):
        out = self.reg.call(self.ctx, 'list_layers', {})
        self.assertTrue(out['ok'])
        self.assertEqual(len(out['data']['layers']), 2)
        self.assertTrue(out['result_id'])
        ep = self.reg.call(self.ctx, 'list_epochs', {})['data']
        self.assertEqual([e['date'] for e in ep['epochs']], ['1990', '2020'])
        lid = self.project.layers[0].id
        crs = self.reg.call(self.ctx, 'inspect_crs', {'layer_id': lid})['data']
        self.assertFalse(crs['georeferenced'])
        q = self.reg.call(self.ctx, 'registration_quality', {})['data']
        self.assertEqual(q['fit_points'], 4)
        self.assertTrue(q['warnings'])
        self.assertTrue(self.reg.call(self.ctx, 'project_info', {})['ok'])

    def test_compute_comparison_is_job_with_result(self):
        out = self.reg.call(self.ctx, 'run_comparison', {'method': 'baseline', 'threshold': 20})
        self.assertTrue(out['ok'], out)
        self.assertGreater(out['data']['changed_pixels'], 0)
        job = self.ctx.runner.jobs[out['job_id']]
        self.assertEqual(job.state.value, 'succeeded')
        self.assertEqual(job.result_id, out['result_id'])
        self.assertIn(out['data']['run_id'], [r.id for r in self.project.runs])

    def test_modify_requires_confirmation_and_idempotent(self):
        denied = ToolContext(self.project, confirm=lambda _m: False)
        out = self.reg.call(denied, 'create_annotation', {'kind': 'roi', 'rect': [1, 1, 10, 10]})
        self.assertFalse(out['ok'])
        self.assertEqual(self.project.annotations, [])
        args = {'kind': 'roi', 'rect': [1, 1, 10, 10], 'text': 'тест'}
        a = self.reg.call(self.ctx, 'create_annotation', args, request_id='req-1')
        b = self.reg.call(self.ctx, 'create_annotation', json.dumps(args), request_id='req-1')
        self.assertTrue(a['ok'])
        self.assertTrue(b['replayed'])
        self.assertEqual(len(self.project.annotations), 1)
        self.assertEqual(len(self.confirmed), 1)

    def test_export_report_inside_project(self):
        self.assertFalse(self.reg.call(self.ctx, 'export_report', {'filename': 'r.html'})['ok'])   # нет анализа
        self.reg.call(self.ctx, 'run_comparison', {})
        out = self.reg.call(self.ctx, 'export_report', {'filename': 'отчёты/итог.html'})
        self.assertTrue(out['ok'], out)
        self.assertTrue((self.dir / 'отчёты' / 'итог.html').is_file())
        again = self.reg.call(self.ctx, 'export_report', {'filename': 'отчёты/итог.html'})
        self.assertFalse(again['ok'])                         # перезапись без overwrite запрещена

    def test_run_experiment(self):
        out = self.reg.call(self.ctx, 'run_experiment', {'key': 'refinement', 'repeats': 1})
        self.assertTrue(out['ok'], out)

    def test_cancel_marks_job_cancelled(self):
        from cartalyze.tasks import CancelToken
        tok = CancelToken()
        tok.cancel()
        self.ctx.cancel = tok
        out = self.reg.call(self.ctx, 'run_comparison', {})
        self.assertFalse(out['ok'])
        self.assertEqual(self.ctx.runner.jobs[out['job_id']].state.value, 'cancelled')
        self.assertIsNone(self.project.last_result)

    @unittest.skipUnless(importlib.util.find_spec('cartalyze.semantics'), 'semantics ещё не готов')
    def test_detect_objects(self):
        out = self.reg.call(self.ctx, 'detect_objects', {'min_pixels': 20})
        self.assertTrue(out['ok'], out)
        self.assertIn('by_class', out['data'])

    @unittest.skipUnless(importlib.util.find_spec('cartalyze.statistics'), 'statistics ещё не готов')
    def test_roi_statistics(self):
        self.reg.call(self.ctx, 'run_comparison', {})
        out = self.reg.call(self.ctx, 'roi_statistics', {})
        self.assertTrue(out['ok'], out)

    @unittest.skipUnless(importlib.util.find_spec('cartalyze.tracking') and importlib.util.find_spec(
        'cartalyze.semantics'), 'tracking ещё не готов')
    def test_track_objects(self):
        out = self.reg.call(self.ctx, 'track_objects', {'iou_threshold': 0.3})
        self.assertTrue(out['ok'], out)


if __name__ == '__main__':
    unittest.main()
