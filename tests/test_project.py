import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from cartalyze.analysis import AnalysisParams, run_analysis
from cartalyze.io_raster import to_rgb_u8
from cartalyze.project import Project, ProjectError

from .helpers import GEOJSON_OK, write_json, write_pair


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ref, self.mov, self.src, self.dst, *_ = write_pair(self.dir / 'maps')

    def tearDown(self):
        self.tmp.cleanup()

    def make(self) -> Project:
        p = Project('Тест')
        p.add_layer(self.ref, 'Эталон', 'reference')
        p.add_layer(self.mov, 'Новая', 'moving')
        p.add_layer(write_json(self.dir / 'maps' / 'v.geojson', GEOJSON_OK))
        p.set_points(self.src.tolist(), self.dst.tolist())
        return p

    def test_save_load_restores_layers_params_points(self):
        p = self.make()
        p.set_visible(p.layers[1].id, False)
        p.set_opacity(p.layers[0].id, 0.4)
        p.set_params(AnalysisParams(method='refined', threshold=33))
        path = p.save(self.dir / 'proj')
        self.assertFalse(p.dirty)
        q = Project.load(path)
        self.assertEqual([x.name for x in q.layers], ['Эталон', 'Новая', 'v'])
        self.assertFalse(q.layers[1].visible)
        self.assertEqual(q.layers[0].opacity, 0.4)
        self.assertEqual(q.params.method, 'refined')
        self.assertEqual(q.registration['source'], self.src.tolist())
        self.assertEqual(q.layer_by_role('reference').name, 'Эталон')

    def test_dirty_flag(self):
        p = self.make()
        self.assertTrue(p.dirty)
        p.save(self.dir / 'p')
        p.set_opacity(p.layers[0].id, 0.5)
        self.assertTrue(p.dirty)

    def test_project_folder_is_portable(self):
        p = self.make()
        p.save(self.dir / 'work' / 'proj', consolidate=True)
        moved = self.dir / 'moved'
        shutil.copytree(self.dir / 'work', moved)
        shutil.rmtree(self.dir / 'work')
        shutil.rmtree(self.dir / 'maps')
        q = Project.load(moved / 'proj.czproj')
        self.assertEqual(q.missing_files(), [])
        self.assertEqual(q.get_data(q.layer_by_role('reference').id).array.shape, (320, 480, 3))

    def test_missing_file_detected_and_relinked(self):
        p = self.make()
        path = p.save(self.dir / 'p')
        backup = self.dir / 'backup.png'
        shutil.move(self.ref, backup)
        q = Project.load(path)
        missing = q.missing_files()
        self.assertEqual([m.role for m in missing], ['reference'])
        with self.assertRaises(ProjectError):
            q.get_data(missing[0].id)
        q.relink(missing[0].id, backup)
        self.assertEqual(q.missing_files(), [])

    def test_source_files_never_modified_and_changes_detected(self):
        before = self.ref.read_bytes()
        p = self.make()
        res = run_analysis(to_rgb_u8(p.get_data(p.layers[0].id)), to_rgb_u8(p.get_data(p.layers[1].id)),
                           AnalysisParams(), self.src, self.dst)
        p.save(self.dir / 'p')
        p.store_result(res)
        self.assertEqual(self.ref.read_bytes(), before)
        self.assertEqual(p.modified_files(), [])
        self.ref.write_bytes(before + b'x')
        self.assertEqual([x.role for x in p.modified_files()], ['reference'])

    def test_ct18_rerun_restores_params_and_matches_result(self):
        p = self.make()
        path = p.save(self.dir / 'p')
        ref, mov = (to_rgb_u8(p.get_data(p.layers[i].id)) for i in (0, 1))
        params = AnalysisParams(method='refined', threshold=25)
        first = run_analysis(ref, mov, params, self.src, self.dst)
        p.set_params(params)
        rec = p.store_result(first)
        p.save()
        q = Project.load(path)
        restored = q.load_result(rec.id)
        self.assertEqual(restored.params, params)
        np.testing.assert_array_equal(restored.changes, first.changes)
        again = run_analysis(ref, mov, restored.params, q.registration['source'], q.registration['target'])
        self.assertEqual(again.metadata['changes_sha256'], first.metadata['changes_sha256'])

    def test_layer_ops_and_errors(self):
        p = self.make()
        ids = [x.id for x in p.layers]
        p.move_layer(ids[2], 0)
        self.assertEqual(p.layers[0].id, ids[2])
        with self.assertRaises(ProjectError):
            p.set_opacity(ids[0], 1.5)
        with self.assertRaises(ProjectError):
            p.layer('nope')
        with self.assertRaises(ProjectError):
            p.add_layer(self.dir / 'x.txt')
        (self.dir / 'broken.geojson').write_text('{', encoding='utf-8')
        with self.assertRaises(ProjectError):
            p.add_layer(self.dir / 'broken.geojson')
        p.remove_layer(ids[2])
        self.assertEqual(len(p.layers), 2)
        with self.assertRaises(ProjectError):
            p.set_points([[0, 0]], [])

    def test_corrupt_project_files(self):
        for text in ('{', '[]', json.dumps({'format': 'other'}),
                     json.dumps({'format': 'cartalyze-project', 'version': 99, 'name': 'x', 'layers': []}),
                     json.dumps({'format': 'cartalyze-project', 'version': 1, 'name': 'x'})):
            f = self.dir / 'bad.czproj'
            f.write_text(text, encoding='utf-8')
            with self.assertRaises(ProjectError, msg=text):
                Project.load(f)


if __name__ == '__main__':
    unittest.main()


class AnnotationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        ref, mov, self.src, self.dst, *_ = write_pair(self.dir / 'm', georef=True)
        self.p = Project('A')
        self.p.add_layer(ref, 'Эталон', 'reference')
        self.p.add_layer(mov, 'Новая', 'moving')
        self.p.set_points(self.src.tolist(), self.dst.tolist())

    def tearDown(self):
        self.tmp.cleanup()

    def test_annotations_saved_with_project_and_validated(self):
        self.p.add_annotation('roi', (200, 60, 100, 80), 'участок')
        self.p.add_annotation('note', (10, 10, 0, 0), 'точка')
        for bad in (('roi', (1, 1, 0, 5)), ('x', (1, 1, 1, 1)), ('roi', (float('nan'), 0, 1, 1)), ('roi', (1, 2, 3))):
            with self.assertRaises(ProjectError):
                self.p.add_annotation(*bad)
        path = self.p.save(self.dir / 'p')
        q = Project.load(path)
        self.assertEqual([a['kind'] for a in q.annotations], ['roi', 'note'])
        self.assertEqual(q.annotations[0]['text'], 'участок')
        q.remove_annotation(1)
        self.assertEqual(len(q.annotations), 1)
        with self.assertRaises(ProjectError):
            q.remove_annotation(99)

    def test_roi_statistics_and_export(self):
        from cartalyze.export import export_rois
        ref = to_rgb_u8(self.p.get_data(self.p.layers[0].id))
        mov = to_rgb_u8(self.p.get_data(self.p.layers[1].id))
        res = run_analysis(ref, mov, AnalysisParams(), self.src, self.dst)
        self.p.add_annotation('roi', (200, 60, 100, 80), 'с изменением')
        self.p.add_annotation('roi', (0, 0, 50, 50), 'без изменений')
        stats = self.p.roi_statistics(res)
        self.assertEqual(stats[0]['changed_pixels'], 3111)
        self.assertEqual(stats[1]['changed_pixels'], 0)
        info = export_rois(self.p, res, 'csv', self.dir / 'r.csv')
        self.assertEqual(info['rois'], 2)
        export_rois(self.p, res, 'geojson', self.dir / 'r.geojson')
        from cartalyze.io_vector import load_geojson
        fs = load_geojson(self.dir / 'r.geojson')
        self.assertEqual(fs.crs, 'EPSG:4326')
        self.assertAlmostEqual(fs.features[1].geometry.bounds[0], 30.0, places=6)    # левый край эталона

    def test_history_in_memory_then_flushed_on_save(self):
        ref = to_rgb_u8(self.p.get_data(self.p.layers[0].id))
        mov = to_rgb_u8(self.p.get_data(self.p.layers[1].id))
        res = run_analysis(ref, mov, AnalysisParams(), self.src, self.dst)
        rec = self.p.store_result(res)                     # проект ещё не сохранён
        self.assertEqual(self.p.load_result(rec.id).statistics['changed_pixels'], 3111)
        path = self.p.save(self.dir / 'p')
        q = Project.load(path)
        self.assertEqual(q.load_result(rec.id).statistics['changed_pixels'], 3111)
