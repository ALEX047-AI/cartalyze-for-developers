"""Оценка точности (2.1): матрица ошибок, OA/κ по известным примерам, блоки, вектор-эталон по геопривязке."""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from cartalyze.accuracy import binary, confusion, load_reference_mask, wilson, write_report
from cartalyze.geo import GeoRef


class ConfusionTests(unittest.TestCase):
    def test_known_matrix_kappa(self):
        # классический пример: эталон/результат 2 класса, матрица [[20,5],[10,15]]
        ref = np.array([0] * 25 + [1] * 25)
        pred = np.array([0] * 20 + [1] * 5 + [0] * 10 + [1] * 15)
        r = confusion(pred, ref, ['a', 'b'])
        self.assertEqual(r['matrix'], [[20, 5], [10, 15]])
        self.assertAlmostEqual(r['overall_accuracy'], 0.7)
        # pe = (30*25 + 20*25) / 50² = 0.5 → κ = 0.4
        self.assertAlmostEqual(r['kappa'], 0.4)
        self.assertAlmostEqual(r['per_class']['b']['precision'], 15 / 20)
        self.assertAlmostEqual(r['per_class']['b']['recall'], 15 / 25)

    def test_wilson(self):
        lo, hi = wilson(70, 100)
        self.assertAlmostEqual(lo, 0.6041, places=3)
        self.assertAlmostEqual(hi, 0.7811, places=3)

    def test_perfect_and_domain(self):
        m = np.zeros((10, 10), bool)
        m[2:5, 2:5] = True
        r = binary(m, m)
        self.assertEqual(r['f1'], 1.0)
        self.assertEqual(r['kappa'], 1.0)
        dom = np.zeros((10, 10), bool)
        dom[:, :5] = True
        r2 = binary(m, np.zeros_like(m), dom)
        self.assertEqual(r2['n'], 50)

    def test_blocks_tolerate_shift(self):
        ref = np.zeros((40, 40), bool)
        ref[10:20, 10:20] = True
        pred = np.roll(ref, 2, axis=1)                      # сдвиг на 2 пикс.
        px = binary(pred, ref)
        bl = binary(pred, ref, block=10, min_share=0.3)       # блок «изменён», если ≥ 30 % пикселей
        self.assertLess(px['iou'], 0.7)
        self.assertGreater(bl['iou'], px['iou'])
        self.assertEqual(bl['basis'], 'блоки')


class ReferenceTests(unittest.TestCase):
    def test_vector_reference_rasterized_by_georef(self):
        geo = GeoRef((10.0, 0.0, 500000.0, 0.0, -10.0, 6000000.0), 'EPSG:32637')
        poly = [[500100.0, 5999900.0], [500200.0, 5999900.0], [500200.0, 5999800.0], [500100.0, 5999800.0],
                [500100.0, 5999900.0]]
        gj = {'type': 'FeatureCollection', 'crs': {'type': 'name', 'properties': {'name': 'EPSG:32637'}},
              'features': [{'type': 'Feature', 'properties': {'k': 'x'},
                            'geometry': {'type': 'Polygon', 'coordinates': [poly]}}]}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'ref.geojson'
            p.write_text(json.dumps(gj), encoding='utf-8')
            m = load_reference_mask(p, (40, 40), geo)
            ys, xs = np.nonzero(m)
            self.assertEqual((xs.min(), ys.min()), (10, 10))
            self.assertTrue(9 <= xs.max() - xs.min() <= 11)
            rep = binary(m, m)
            out = write_report(rep, Path(d) / 'acc.csv')
            self.assertIn('overall_accuracy', out.read_text(encoding='utf-8-sig'))
            with self.assertRaises(ValueError):
                load_reference_mask(p, (40, 40), geo, attribute='k', value='нет')


if __name__ == '__main__':
    unittest.main()


try:
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:                                         # pragma: no cover
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, 'PySide6 не установлен')
class ProToolDialogsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_accuracy_dialog_on_result(self):
        from cartalyze.analysis import AnalysisParams, run_analysis
        from cartalyze.gui.pro_tools import AccuracyDialog
        rng = np.random.default_rng(2)
        a = (rng.random((60, 80, 3)) * 50 + 100).astype(np.uint8)
        b = a.copy()
        b[10:30, 10:40] = 250
        geo = GeoRef((1.0, 0.0, 0.0, 0.0, -1.0, 0.0), 'EPSG:3857')
        res = run_analysis(a, b, AnalysisParams(registration='georef'), reference_geo=geo, moving_geo=geo)
        ref = np.zeros((60, 80), np.uint8)
        ref[10:30, 10:40] = 255
        with tempfile.TemporaryDirectory() as d:
            from PIL import Image
            Image.fromarray(ref).save(Path(d) / 'ref.png')
            dlg = AccuracyDialog(None, res, geo)
            dlg.ref_path.setText(str(Path(d) / 'ref.png'))
            rep = dlg.run()
            self.assertIsNotNone(rep)
            self.assertGreater(rep['f1'], 0.95)
            self.assertIn('κ', dlg.summary.text())
            self.assertTrue(dlg.summary.text().startswith(('По пикселям', 'По блокам')), dlg.summary.text())
            out = dlg.save(str(Path(d) / 'a.json'))
            self.assertTrue(out.is_file())

    def test_georeference_dialog_points_and_save(self):
        from PIL import Image

        from cartalyze.gui.pro_tools import GeoreferenceDialog
        from cartalyze.io_raster import load_raster
        true = GeoRef((2.0, 0.0, 400000.0, 0.0, -2.0, 3700000.0), 'EPSG:26712')
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'scan.png'
            Image.fromarray(np.full((200, 300, 3), 200, np.uint8)).save(src)
            dlg = GeoreferenceDialog(None, str(src))
            dlg.crs.setText('EPSG:26712')
            for x, y in ((10, 10), (290, 12), (280, 190), (15, 185), (150, 100)):
                wx, wy = true.pixel_to_xy([[x, y]])[0]
                dlg.add_point(x, y, wx, wy)
            self.assertIsNotNone(dlg.solution)
            self.assertLess(dlg.solution['loo_rmse'], 1e-6)
            out = dlg.save(str(Path(d) / 'scan_geo.tif'))
            self.assertEqual(load_raster(out).geo.crs, 'EPSG:26712')

    def test_georeference_dialog_graticule_nodes_and_models(self):
        from PIL import Image

        from cartalyze.gui.pro_tools import GeoreferenceDialog
        from cartalyze.io_raster import load_raster
        geo = GeoRef((0.25 / 900, 0, -112.0 - 50 * 0.25 / 900, 0, -0.25 / 900, 33.5 + 50 * 0.25 / 900), None)
        img = np.full((1000, 1000, 3), 225, np.uint8)
        for k in range(1, 3):                                   # линии сетки 5′ (внутренние узлы)
            c, r = geo.xy_to_pixel([[-112 + k * 5 / 60, 33.5 - k * 5 / 60]])[0].round().astype(int)
            img[:, c] = 30
            img[r, :] = 30
        corners = [(-112.0, 33.5), (-111.75, 33.5), (-112.0, 33.25), (-111.75, 33.25)]
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'sheet.png'
            Image.fromarray(img).save(src)
            dlg = GeoreferenceDialog(None, str(src))
            dlg.crs.setText('EPSG:4267')
            for lon, lat in corners:
                x, y = geo.xy_to_pixel([[lon, lat]])[0]
                dlg.add_point(x, y, lon, lat)
            self.assertEqual(dlg.solution['model'], 'affine')               # авто при 4 точках
            self.assertEqual(dlg.add_graticule_nodes(5.0), 12)
            self.assertEqual(dlg.table.rowCount(), 16)
            marks = [dlg.table.item(r, 0).text() for r in range(16)]
            self.assertTrue(any(m.endswith('?') for m in marks))           # засечек на синтетике нет — прогноз
            self.assertIn('Добавлено узлов сетки: 12', dlg.summary.text())
            unchecked = sum(m.endswith('?') for m in marks)
            self.assertEqual(dlg.solution['points'], 16 - unchecked)        # узлы с «?» в привязке не участвуют
            r = marks.index(next(m for m in marks if m.endswith('?')))
            dlg.table.selectRow(r)
            dlg.confirm_selected()
            self.assertEqual(dlg.solution['points'], 17 - unchecked)
            self.assertFalse(dlg.table.item(r, 0).text().endswith('?'))
            dlg.model.setCurrentIndex(dlg.model.findData('projective'))
            self.assertEqual(dlg.solution['model'], 'projective')
            out = dlg.save(str(Path(d) / 'sheet_geo.tif'))
            self.assertEqual(load_raster(out).geo.crs, 'EPSG:4267')
            dlg.table.selectRow(15)
            dlg.delete_selected()
            self.assertEqual(dlg.table.rowCount(), 15)
