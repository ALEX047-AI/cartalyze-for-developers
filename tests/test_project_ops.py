"""Проекты 2.0: перенос в каталог с кириллицей, восстановление после сбоя, Undo/Redo, архив, relink (CT-22)."""
from __future__ import annotations

import shutil
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

from cartalyze.contracts import AnalysisJob, JobRunner, JobState
from cartalyze.project import Project, ProjectError
from cartalyze.project_ops import (
    UndoStack,
    autosave,
    export_archive,
    find_relink_candidates,
    import_archive,
    load_recovered,
    recovery_candidates,
    relink_checked,
    save_with_backup,
)
from cartalyze.tasks import Cancelled


def _png(path: Path, seed: int) -> Path:
    rng = np.random.default_rng(seed)
    Image.fromarray(rng.integers(0, 255, (40, 60, 3), dtype=np.uint8)).save(path)
    return path


class ProjectOpsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix='cz ops '))
        self.src = self.tmp / 'Исходные карты'
        self.src.mkdir()
        self.proj = Project('Проект Тест')
        self.a = self.proj.add_layer(_png(self.src / 'карта 1900.png', 1), role='reference')
        self.b = self.proj.add_layer(_png(self.src / 'карта 1950.png', 2), role='moving')

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_move_to_cyrillic_dir_and_open_without_absolute_paths(self) -> None:
        saved = save_with_backup(self.proj, self.tmp / 'Проект' / 'исследование.czproj', consolidate=True)
        text = saved.read_text(encoding='utf-8')
        self.assertNotIn(str(self.tmp), text)              # в файле нет абсолютных путей
        moved = self.tmp / 'Перенос с пробелами' / 'Папка'
        moved.parent.mkdir()
        shutil.copytree(saved.parent, moved)
        proj = Project.load(moved / 'исследование.czproj')
        self.assertEqual(proj.missing_files(), [])
        self.assertEqual(len(proj.layers), 2)

    def test_backup_and_recovery_after_interrupted_write(self) -> None:
        path = save_with_backup(self.proj, self.tmp / 'p.czproj')
        self.proj.rename_layer(self.a.id, 'Эталон 1900')
        save_with_backup(self.proj)
        self.assertTrue(path.with_name('p.czproj.bak').is_file())
        # имитация прерванной записи: основной файл обрезан, остался .tmp
        path.write_text('{"format": "cartalyze-pro', encoding='utf-8')
        path.with_name('p.czproj.tmp').write_text('{', encoding='utf-8')
        cand = recovery_candidates(path)
        self.assertFalse(cand['project_ok'])
        self.assertIsNotNone(cand['backup'])
        self.assertIsNotNone(cand['interrupted_tmp'])
        rec = load_recovered(path)
        self.assertTrue(rec.dirty)
        self.assertEqual(len(rec.layers), 2)
        self.assertEqual(rec.missing_files(), [])

    def test_autosave_preferred_over_backup(self) -> None:
        path = save_with_backup(self.proj, self.tmp / 'p.czproj')
        self.proj.add_annotation('note', (1, 2, 0, 0), 'Заметка после сохранения')
        time.sleep(0.05)
        autosave(self.proj)
        path.write_bytes(b'\x00\x01')
        rec = load_recovered(path)
        self.assertEqual(rec.annotations[-1]['text'], 'Заметка после сохранения')

    def test_old_project_format1_opens(self) -> None:
        path = self.proj.save(self.tmp / 'old.czproj')
        import json
        data = json.loads(path.read_text(encoding='utf-8'))
        data['version'] = 1
        for key in ('epochs', 'extra'):
            data.pop(key, None)
        for layer in data['layers']:
            layer.pop('date', None)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        proj = Project.load(path)
        self.assertEqual(proj.epochs, {'a': None, 'b': None})
        self.assertEqual(proj.extra, {})

    def test_undo_redo_edit(self) -> None:
        stack = UndoStack()
        stack.record(self.proj, 'Переименование')
        self.proj.rename_layer(self.a.id, 'Новое имя')
        stack.record(self.proj, 'Аннотация')
        self.proj.add_annotation('roi', (0, 0, 5, 5), 'ROI')
        self.assertEqual(stack.undo(self.proj), 'Аннотация')
        self.assertEqual(self.proj.annotations, [])
        self.assertEqual(stack.undo(self.proj), 'Переименование')
        self.assertEqual(self.proj.layer(self.a.id).name, 'карта 1900')
        stack.redo(self.proj)
        self.assertEqual(self.proj.layer(self.a.id).name, 'Новое имя')
        with self.assertRaises(ProjectError):
            UndoStack().undo(self.proj)

    def test_archive_roundtrip_and_tamper_detection(self) -> None:
        save_with_backup(self.proj, self.tmp / 'arch' / 'проект.czproj')
        pkg = export_archive(self.proj, self.tmp / 'перенос.czpkg')
        proj = import_archive(pkg, self.tmp / 'распаковано')
        self.assertEqual(proj.missing_files(), [])
        self.assertEqual({x.sha256 for x in proj.layers}, {self.a.sha256, self.b.sha256})
        with self.assertRaises(ProjectError):
            export_archive(self.proj, pkg)                    # без overwrite
        bad = self.tmp / 'evil.czpkg'
        with zipfile.ZipFile(bad, 'w') as z:
            z.writestr('../escape.txt', 'x')
        with self.assertRaises(ProjectError):
            import_archive(bad, self.tmp / 'evil_out')
        broken = self.tmp / 'broken.czpkg'
        broken.write_bytes(b'PK\x03\x04garbage')
        with self.assertRaises(ProjectError):
            import_archive(broken, self.tmp / 'broken_out')

    def test_relink_by_hash_keeps_layer(self) -> None:
        save_with_backup(self.proj, self.tmp / 'r' / 'p.czproj')
        moved = self.tmp / 'новое место'
        moved.mkdir()
        for f in self.src.iterdir():
            shutil.move(str(f), moved / f.name)
        proj = Project.load(self.tmp / 'r' / 'p.czproj')
        self.assertEqual(len(proj.missing_files()), 2)
        found = find_relink_candidates(proj, moved)
        self.assertEqual(set(found), {self.a.id, self.b.id})
        with self.assertRaises(ProjectError):            # чужой файл не подставляется молча
            relink_checked(proj, self.a.id, found[self.b.id])
        for lid, path in found.items():
            self.assertTrue(relink_checked(proj, lid, path))
        self.assertEqual(proj.missing_files(), [])


class JobContractTests(unittest.TestCase):
    def test_states_and_atomic_cancel(self) -> None:
        runner = JobRunner(max_parallel=1)
        ok = runner.submit(AnalysisJob('demo'), lambda j, c, p: 42, wait=True)
        self.assertEqual(ok.state, JobState.SUCCEEDED)
        self.assertEqual(runner.result(ok.id), 42)

        def slow(job, cancel, progress):
            for i in range(200):
                cancel.check()
                progress(i / 200, 'шаг')
                time.sleep(0.005)
            return 'done'
        job = runner.submit(AnalysisJob('slow'), slow)
        time.sleep(0.05)
        job.cancel()
        runner.wait(job.id, 5)
        self.assertEqual(job.state, JobState.CANCELLED)
        self.assertEqual(job.result_id, '')
        with self.assertRaises(RuntimeError):
            runner.result(job.id)

        def late(job, cancel, progress):        # вернула значение, но отмена уже запрошена
            cancel.cancel()
            return 'stale'
        j2 = runner.submit(AnalysisJob('late'), late, wait=True)
        self.assertEqual(j2.state, JobState.CANCELLED)

        def boom(job, cancel, progress):
            raise ValueError('сломано')
        j3 = runner.submit(AnalysisJob('boom'), boom, wait=True)
        self.assertEqual(j3.state, JobState.FAILED)
        self.assertIn('сломано', j3.error)
        self.assertEqual(j3.to_dict()['state'], 'failed')

    def test_cancelled_exception_maps_to_cancelled(self) -> None:
        def f(job, cancel, progress):
            raise Cancelled('x')
        j = JobRunner().submit(AnalysisJob('c'), f, wait=True)
        self.assertEqual(j.state, JobState.CANCELLED)


if __name__ == '__main__':
    unittest.main()
