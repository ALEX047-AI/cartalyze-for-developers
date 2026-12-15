"""CT-15 / CT-25: правки пользователя отдельно от предсказания, undo/redo, сохранение, раздельный экспорт."""
import json
import tempfile
import unittest
from pathlib import Path

from cartalyze.editing import AnnotationEditor, EditError


def sq(x, y, s=4):
    return {'type': 'Polygon', 'coordinates': [[[x, y], [x + s, y], [x + s, y + s], [x, y + s], [x, y]]]}


PRED = [{'id': 1, 'class': 'building', 'geometry': sq(0, 0), 'confidence': 0.7},
        {'id': 2, 'class': 'water', 'geometry': sq(10, 10), 'confidence': 0.9},
        {'id': 3, 'class': 'road', 'geometry': sq(20, 0), 'confidence': 0.4}]


class EditingTests(unittest.TestCase):
    def test_prediction_immutable_and_edits_separate(self):
        ed = AnnotationEditor(PRED)
        ed.change_class(1, 'forest')
        ed.edit_geometry(2, sq(10, 10, 6))
        ed.reject(3)
        ed.add({'class': 'building', 'geometry': sq(30, 30)}, target='new1')
        self.assertEqual(ed.predictions, PRED)                 # исходник не изменился
        eff = {str(o['id']): o for o in ed.effective_objects()}
        self.assertEqual(eff['1']['class'], 'forest')
        self.assertEqual(eff['2']['geometry'], sq(10, 10, 6))
        self.assertNotIn('3', eff)
        self.assertEqual(eff['new1']['origin'], 'user')
        self.assertEqual(len(ed.edits), 4)
        e = ed.edits[0]
        self.assertEqual((e['action'], e['source_object'], e['data']['previous']), ('change_class', '1', 'building'))
        self.assertIn('time', e)

    def test_undo_redo(self):
        ed = AnnotationEditor(PRED)
        ed.change_class(1, 'forest')
        ed.delete(2)
        ed.undo()
        self.assertIn('2', {str(o['id']) for o in ed.effective_objects()})
        ed.undo()
        self.assertEqual(ed.effective_objects()[0]['class'], 'building')
        self.assertIsNone(ed.undo())
        ed.redo()
        self.assertEqual(ed.effective_objects()[0]['class'], 'forest')
        ed.accept(3)                       # новая правка очищает redo
        self.assertFalse(ed.can_redo)

    def test_invalid_geometry_rejected(self):
        ed = AnnotationEditor(PRED)
        bow = {'type': 'Polygon', 'coordinates': [[[0, 0], [4, 4], [4, 0], [0, 4], [0, 0]]]}
        with self.assertRaises(EditError):
            ed.edit_geometry(1, bow)
        with self.assertRaises(EditError):
            ed.edit_geometry(1, {'type': 'Polygon', 'coordinates': [[[0, 0], [1, 1], [2, 2], [0, 0]]]})
        with self.assertRaises(EditError):
            ed.change_class(99, 'x')
        self.assertEqual(ed.edits, [])

    def test_serialization_and_separate_export(self):
        ed = AnnotationEditor(PRED, source='detect_objects')
        ed.change_class(1, 'forest')
        ed.edit_geometry(1, sq(0, 0, 8))
        ed.undo()
        restored = AnnotationEditor.from_dict(json.loads(json.dumps(ed.to_dict())))
        self.assertEqual(restored.effective_objects(), ed.effective_objects())
        self.assertTrue(restored.can_redo)
        with tempfile.TemporaryDirectory() as tmp:
            a = restored.export_geojson(Path(tmp) / 'прогноз.geojson', 'prediction')
            b = restored.export_geojson(Path(tmp) / 'исправлено.geojson', 'corrected')
            fa = json.loads(a.read_text(encoding='utf-8'))
            fb = json.loads(b.read_text(encoding='utf-8'))
        self.assertEqual(fa['features'][0]['properties']['class'], 'building')
        self.assertEqual(fb['features'][0]['properties']['class'], 'forest')
        self.assertEqual(len(fa['features']), 3)

    def test_statistics_per_layer(self):
        ed = AnnotationEditor(PRED)
        ed.delete(3)
        ed.change_class(2, 'building')
        s0, s1 = ed.statistics('prediction'), ed.statistics('corrected')
        self.assertEqual(s0['total'], 3)
        self.assertEqual(s1['classes']['building'], {'count': 2, 'area': 16.0 + 16.0})
        with self.assertRaises(EditError):
            ed.statistics('other')

    def test_duplicate_ids(self):
        with self.assertRaises(EditError):
            AnnotationEditor([{'id': 1, 'geometry': sq(0, 0)}, {'id': 1, 'geometry': sq(0, 0)}])


if __name__ == '__main__':
    unittest.main()
