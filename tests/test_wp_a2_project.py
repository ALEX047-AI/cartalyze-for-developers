"""WP A2: группы слоёв, явная миграция формата, Undo добавления/удаления слоя, параметров и эпох,
восстановление после сбоя (включая несохранённые проекты)."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from cartalyze.analysis import AnalysisParams
from cartalyze.events import get_bus
from cartalyze.project import PROJECT_VERSION, Project, ProjectError, migrate_data
from cartalyze.project_ops import (
    UndoStack,
    autosave,
    autosave_path,
    find_recoverable,
    load_recovered,
    recover,
    save_with_backup,
    snapshot,
)


def _png(path: Path, seed: int) -> Path:
    rng = np.random.default_rng(seed)
    Image.fromarray(rng.integers(0, 255, (30, 40, 3), dtype=np.uint8)).save(path)
    return path


def _touch_later(path: Path, seconds: float) -> None:
    st = path.stat()
    os.utime(path, (st.st_atime + seconds, st.st_mtime + seconds))


class ProjectA2Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix='cz a2 '))
        self.proj = Project('Проект A2')
        self.a = self.proj.add_layer(_png(self.tmp / 'карта 1900.png', 1), role='reference')
        self.b = self.proj.add_layer(_png(self.tmp / 'карта 1950.png', 2), role='moving')

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


class GroupAndMigrationTests(ProjectA2Base):
    def test_group_persisted(self) -> None:
        self.proj.set_group(self.a.id, 'Топографические карты')
        path = self.proj.save(self.tmp / 'g.czproj')
        data = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(data['version'], PROJECT_VERSION)
        self.assertEqual(data['layers'][0]['group'], 'Топографические карты')
        loaded = Project.load(path)
        self.assertEqual(loaded.layer(self.a.id).group, 'Топографические карты')
        self.assertEqual(loaded.layer(self.b.id).group, '')
        self.assertEqual(loaded.applied_migrations, [])
        with self.assertRaises(ProjectError):
            self.proj.set_group(self.a.id, 'x' * 81)

    def test_v1_file_migrated_and_recorded_on_save(self) -> None:
        path = self.proj.save(self.tmp / 'old.czproj')
        data = json.loads(path.read_text(encoding='utf-8'))
        data['version'] = 1
        for key in ('epochs', 'extra'):
            data.pop(key)
        for layer in data['layers']:
            layer.pop('date')
            layer.pop('group')
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        proj = Project.load(path)
        self.assertEqual(proj.loaded_version, 1)
        self.assertEqual([(m['from'], m['to']) for m in proj.applied_migrations], [(1, 2), (2, 3)])
        self.assertTrue(all(m['changes'] for m in proj.applied_migrations))
        self.assertEqual(proj.extra, {})                     # старый тест формата 1 не нарушен
        self.assertEqual(proj.layer(self.a.id).group, '')
        self.assertEqual(proj.layer(self.a.id).date, '')
        proj.save()
        saved = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(saved['version'], PROJECT_VERSION)
        self.assertEqual([(m['from'], m['to']) for m in saved['extra']['migrations']], [(1, 2), (2, 3)])
        self.assertEqual(proj.applied_migrations, [])
        again = Project.load(path)
        self.assertEqual(again.applied_migrations, [])        # повторной миграции нет
        self.assertEqual(len(again.extra['migrations']), 2)

    def test_v2_file_and_newer_version(self) -> None:
        raw = {'version': 2, 'layers': [{'id': 'x'}]}
        out, applied = migrate_data(raw)
        self.assertEqual(out['version'], 3)
        self.assertEqual(out['layers'][0]['group'], '')
        self.assertNotIn('group', raw['layers'][0])           # исходный словарь не изменён
        self.assertEqual([(m['from'], m['to']) for m in applied], [(2, 3)])
        path = self.proj.save(self.tmp / 'new.czproj')
        data = json.loads(path.read_text(encoding='utf-8'))
        data['version'] = PROJECT_VERSION + 1
        path.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaises(ProjectError):
            Project.load(path)

    def test_layer_events_published(self) -> None:
        seen = []
        bus = get_bus()
        tok = bus.subscribe('*', lambda topic, **kw: seen.append((topic, kw.get('layer_id'), kw.get('project'))))
        try:
            c = self.proj.add_layer(_png(self.tmp / 'c.png', 3))
            self.proj.remove_layer(c.id)
        finally:
            bus.unsubscribe(tok)
        mine = [(t, lid) for t, lid, p in seen if p is self.proj]
        self.assertIn(('layer.added', c.id), mine)
        self.assertIn(('layer.removed', c.id), mine)
        self.assertIn('project.changed', [t for t, _ in mine])


class ResultPersistenceTests(ProjectA2Base):
    def _result(self):
        from cartalyze.analysis import run_analysis
        from cartalyze.io_raster import to_rgb_u8
        pts = [[2.0, 2.0], [37.0, 2.0], [2.0, 27.0], [37.0, 27.0]]
        return run_analysis(to_rgb_u8(self.proj.get_data(self.a.id)), to_rgb_u8(self.proj.get_data(self.b.id)),
                            AnalysisParams(), pts, pts)

    def test_new_result_fields_roundtrip(self):
        res = self._result()
        if res.difference is None:
            res.difference = np.zeros(res.changes.shape, np.uint8)
        res.gcp_inliers = [True, True, False, True]
        res.used_tiled = True
        res.transform_model = 'homography'
        res.roi = [1, 2, 30, 25]
        self.proj.save(self.tmp / 'res.czproj')
        rec = self.proj.store_result(res)
        loaded = Project.load(self.proj.save()).load_result(rec.id)
        np.testing.assert_array_equal(loaded.difference, res.difference)
        self.assertEqual((loaded.gcp_inliers, loaded.used_tiled, loaded.transform_model, loaded.roi),
                         ([True, True, False, True], True, 'homography', [1.0, 2.0, 30.0, 25.0]))

    def test_old_result_without_new_fields(self):
        self.proj.save(self.tmp / 'old.czproj')
        rec = self.proj.store_result(self._result())
        folder = self.proj.results_dir() / rec.directory
        with np.load(folder / 'result.npz') as z:
            old = {k: z[k] for k in ('registered', 'overlap', 'changes', 'matrix')}
        np.savez_compressed(folder / 'result.npz', **old)
        meta = json.loads((folder / 'meta.json').read_text(encoding='utf-8'))
        for k in ('gcp_inliers', 'used_tiled', 'transform_model', 'roi'):
            meta.pop(k)
        (folder / 'meta.json').write_text(json.dumps(meta), encoding='utf-8')
        loaded = Project.load(self.proj.save()).load_result(rec.id)
        self.assertEqual((loaded.difference, loaded.gcp_inliers, loaded.used_tiled, loaded.transform_model,
                          loaded.roi), (None, None, False, 'affine', None))


class UndoTests(ProjectA2Base):
    def test_undo_added_layer_removes_it_and_redo_restores(self) -> None:
        stack = UndoStack()
        c = stack.add_layer(self.proj, _png(self.tmp / 'c.png', 3), 'Новый слой')
        self.assertEqual(len(self.proj.layers), 3)
        self.assertEqual(stack.undo(self.proj), 'Добавление слоя')
        self.assertEqual([x.id for x in self.proj.layers], [self.a.id, self.b.id])
        stack.redo(self.proj)
        self.assertEqual(self.proj.layer(c.id).name, 'Новый слой')

    def test_gui_style_push_after_add(self) -> None:
        stack = UndoStack()
        before = snapshot(self.proj)
        self.proj.add_layer(_png(self.tmp / 'd.png', 4))
        stack.push('Слои', before)
        stack.undo(self.proj)
        self.assertEqual(len(self.proj.layers), 2)

    def test_undo_removed_layer_restores_full_record(self) -> None:
        self.proj.set_group(self.b.id, 'Группа')
        self.proj.set_date(self.b.id, '1950')
        self.proj.set_epochs(self.a.id, self.b.id)
        stack = UndoStack()
        stack.remove_layer(self.proj, self.b.id)
        self.assertEqual(len(self.proj.layers), 1)
        stack.undo(self.proj)
        restored = self.proj.layer(self.b.id)
        self.assertEqual((restored.group, restored.date, restored.role, restored.sha256),
                         ('Группа', '1950', 'moving', self.b.sha256))
        self.assertEqual([x.id for x in self.proj.layers], [self.a.id, self.b.id])
        self.assertEqual(self.proj.epochs, {'a': self.a.id, 'b': self.b.id})
        self.assertIsNotNone(self.proj.get_data(self.b.id))

    def test_undo_params_and_epochs(self) -> None:
        stack = UndoStack()
        stack.set_params(self.proj, AnalysisParams(method='refined', threshold=33))
        stack.set_epochs(self.proj, self.b.id, self.a.id)
        self.assertEqual(stack.undo(self.proj), 'Эпохи')
        self.assertEqual(self.proj.epochs, {'a': None, 'b': None})
        self.assertEqual(self.proj.params.method, 'refined')
        self.assertEqual(stack.undo(self.proj), 'Параметры анализа')
        self.assertEqual(self.proj.params.to_dict(), AnalysisParams().to_dict())
        stack.redo(self.proj)
        self.assertEqual(self.proj.params.threshold, 33)

    def test_failed_operation_not_recorded(self) -> None:
        stack = UndoStack()
        with self.assertRaises(ProjectError):
            stack.set_epochs(self.proj, 'нет-такого', None)
        self.assertFalse(stack.can_undo())


class RecoveryTests(ProjectA2Base):
    def test_auto_prefers_newer_autosave(self) -> None:
        path = save_with_backup(self.proj, self.tmp / 'p.czproj')
        self.proj.rename_layer(self.a.id, 'Правка после сохранения')
        auto = autosave(self.proj)
        _touch_later(auto, 5)
        rec = load_recovered(path)                            # файл исправен, но автосохранение новее
        self.assertEqual(rec.layer(self.a.id).name, 'Правка после сохранения')
        self.assertEqual(rec.recovered_from, 'autosave')
        self.assertTrue(rec.dirty)
        _touch_later(path, 10)                                 # теперь файл новее — берётся он
        rec2 = load_recovered(path)
        self.assertEqual(rec2.recovered_from, 'project')
        self.assertEqual(rec2.layer(self.a.id).name, 'карта 1900')
        with self.assertRaises(ProjectError):
            load_recovered(path, 'nonsense')

    def test_find_and_recover_saved_and_untitled(self) -> None:
        path = save_with_backup(self.proj, self.tmp / 'p.czproj')
        self.proj.add_annotation('note', (1, 1, 0, 0), 'несохранённая заметка')
        _touch_later(autosave(self.proj), 5)
        untitled = Project('Без имени')
        untitled.add_layer(_png(self.tmp / 'u.png', 9))
        adir = self.tmp / 'appdata' / 'autosave'
        upath = autosave(untitled, adir)
        stale = self.tmp / 'stale.czproj'
        save_with_backup(self.proj, stale)
        autosave(Project.load(stale))
        _touch_later(stale, 30)                                # автосохранение старше файла — не предлагается
        found = find_recoverable([path, stale], autosave_dirs=[adir])
        self.assertEqual(len(found), 2)
        keys = {'project_path', 'autosave_path', 'autosave_mtime', 'project_mtime', 'untitled'}
        self.assertTrue(all(set(e) >= keys for e in found))
        saved = next(e for e in found if not e['untitled'])
        self.assertEqual(Path(saved['project_path']), path.resolve())
        self.assertGreater(saved['autosave_mtime'], saved['project_mtime'])
        rec = recover(saved)
        self.assertEqual(rec.annotations[-1]['text'], 'несохранённая заметка')
        self.assertEqual(rec.path, path.resolve())
        un = next(e for e in found if e['untitled'])
        self.assertEqual(Path(un['autosave_path']), upath.resolve())
        self.assertIsNone(un['project_mtime'])
        rec_u = recover(un)
        self.assertIsNone(rec_u.path)
        self.assertTrue(rec_u.dirty)
        self.assertEqual(rec_u.missing_files(), [])          # относительные пути от каталога автосохранения
        # каталог проектов тоже принимается; повреждённый файл с автосохранением предлагается
        path.write_text('{broken', encoding='utf-8')
        by_dir = find_recoverable([self.tmp], autosave_dirs=[])
        self.assertIn(str(path.resolve()), [e['project_path'] for e in by_dir])
        self.assertTrue(autosave_path(path).is_file())

    def test_default_dirs_used_when_not_given(self) -> None:
        from cartalyze import project_ops
        adir = self.tmp / 'default'
        autosave(Project('x'), adir)
        orig = project_ops.default_autosave_dirs
        project_ops.default_autosave_dirs = lambda: [adir]
        try:
            self.assertEqual(len(find_recoverable()), 1)
        finally:
            project_ops.default_autosave_dirs = orig
        self.assertTrue(all(isinstance(d, Path) for d in orig()))


if __name__ == '__main__':
    unittest.main()
