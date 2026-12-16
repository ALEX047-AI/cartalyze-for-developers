"""Полевые испытания (дефект 8): CLI analyze учитывает NoData и сохранённую матрицу так же, как GUI."""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from cartalyze.analysis import AnalysisParams, nodata_kwargs, project_saved_matrix
from cartalyze.io_raster import RasterData


class NodataKwargsTests(unittest.TestCase):
    def test_masks_only_with_nodata_and_flag(self):
        a = np.zeros((4, 5, 3), np.uint8)
        a[0] = 7
        with_nd, without = RasterData(a, nodata=7), RasterData(a.copy())
        kw = nodata_kwargs(AnalysisParams(), with_nd, without)
        self.assertEqual(set(kw), {'reference_valid'})
        self.assertFalse(kw['reference_valid'][0].any())
        self.assertTrue(kw['reference_valid'][1:].all())
        self.assertEqual(nodata_kwargs(AnalysisParams.from_dict({'use_nodata': False}), with_nd, with_nd), {})

    def test_saved_matrix_from_project_extra(self):
        class P:
            extra = {'saved_transform': {'matrix': [1, 0, 2, 0, 1, 3, 0, 0, 1]}}
        self.assertTrue(np.allclose(project_saved_matrix(P()), [[1, 0, 2], [0, 1, 3], [0, 0, 1]]))
        P.extra = {}
        self.assertIsNone(project_saved_matrix(P()))


class CliSavedModeTests(unittest.TestCase):
    def test_cli_analyze_saved_mode_uses_project_matrix(self):
        import contextlib
        import io

        from cartalyze import cli
        from cartalyze.demo import make_pair
        from cartalyze.project import Project
        ref, mov, _, _ = make_pair()
        with tempfile.TemporaryDirectory() as d:
            import cv2
            for name, img in (('r.png', ref), ('m.png', mov)):
                cv2.imwrite(str(Path(d) / name), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
            proj = Project('t')
            proj.add_layer(str(Path(d) / 'r.png'), role='reference')
            proj.add_layer(str(Path(d) / 'm.png'), role='moving')
            p = proj.params.to_dict()
            p['registration'] = 'saved'
            proj.set_params(AnalysisParams.from_dict(p))
            proj.extra['saved_transform'] = {'matrix': [1, 0, 0, 0, 1, 0, 0, 0, 1]}
            path = Path(d) / 't.czproj'
            proj.save(path)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = cli.main(['analyze', '--project', str(path)])
            out = json.loads(buf.getvalue())
            self.assertEqual(code, 0, out)
            self.assertIn('run_id', out)


if __name__ == '__main__':
    unittest.main()
