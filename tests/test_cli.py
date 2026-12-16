"""CLI cartalyze-cli: каждая подкоманда через cli.main([...]) и коды выхода 0/1/2/3/4."""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cartalyze import cli


def run_cli(*args: str) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        code = cli.main(list(args))
    return code, buf.getvalue()


def as_json(text: str):
    return json.loads(text)


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='cz cli '))
        code, out = run_cli('demo', '--output', str(cls.tmp / 'demo'))
        assert code == 0, out
        cls.project = Path(as_json(out)['project'])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_subcommand_list_complete(self):
        for name in ('selftest', 'demo', 'analyze', 'batch', 'replay', 'info', 'engines', 'manifest-create',
                     'research', 'reproject'):
            self.assertIn(name, cli.SUBCOMMANDS)

    def test_demo_and_info(self):
        code, out = run_cli('demo', '--output', str(self.tmp / 'demo'))      # уже есть — открывается
        self.assertEqual(code, 0)
        self.assertTrue(as_json(out)['synthetic'])
        code, out = run_cli('info', '--project', str(self.project))
        self.assertEqual(code, 0)
        info = as_json(out)
        self.assertEqual(len(info['layers_detail']), 7)
        self.assertTrue(all(x['exists'] for x in info['layers_detail']))
        code, out = run_cli('info', '--project', str(self.tmp / 'нет.czproj'))
        self.assertEqual(code, 1)
        self.assertIn('error', as_json(out))
        self.assertEqual(run_cli('info')[0], 2)                                # нет обязательного аргумента

    def test_engines(self):
        code, out = run_cli('engines')
        self.assertEqual(code, 0)
        self.assertTrue(as_json(out))

    def test_selftest_lightest_path(self):
        code, out = run_cli('selftest', '--no-gui')
        self.assertEqual(code, 0)
        self.assertIn('Cartalyze', out)

    def test_analyze_and_bad_export(self):
        copy = self.tmp / 'analyze'
        shutil.copytree(self.project.parent, copy)
        proj = copy / self.project.name
        code, out = run_cli('analyze', '--project', str(proj), '--method', 'baseline',
                            '--export', str(copy / 'res.json'))
        self.assertEqual(code, 0, out)
        res = as_json(out)
        self.assertGreater(res['statistics']['changed_pixels'], 0)
        self.assertTrue((copy / 'res.json').is_file())
        self.assertEqual(run_cli('analyze', '--project', str(proj), '--export', str(copy / 'x.xyz'))[0], 2)
        for fmt in ('difference', 'heatmap'):
            target = copy / f'{fmt}.png'
            code, out = run_cli('analyze', '--project', str(proj), '--export', str(target), '--format', fmt)
            self.assertEqual(code, 0, out)
            self.assertTrue(target.is_file())
            self.assertIn('export', as_json(out))
        self.assertEqual(run_cli('analyze', '--project', str(proj), '--export', str(copy / 'q.png'),
                                 '--format', 'magic')[0], 2)
        self.assertEqual(run_cli('analyze', '--project', str(proj), '--format', 'heatmap')[0], 2)

    def test_batch(self):
        data = self.project.parent / 'data'
        pairs = [{'name': 'p1', 'reference': str(data / 'map_1950.tif'), 'moving': str(data / 'map_2000.tif'),
                  'source_points': [[20, 20], [620, 20], [20, 430], [620, 430]],
                  'target_points': [[20, 20], [620, 20], [20, 430], [620, 430]]}]
        pf = self.tmp / 'pairs.json'
        pf.write_text(json.dumps(pairs), encoding='utf-8')
        code, out = run_cli('batch', '--pairs', str(pf), '--output', str(self.tmp / 'batch'))
        self.assertEqual(code, 0, out)
        bad = [{'name': 'broken', 'reference': str(self.tmp / 'нет.png'), 'moving': str(self.tmp / 'нет2.png')}]
        pf.write_text(json.dumps(bad), encoding='utf-8')
        self.assertEqual(run_cli('batch', '--pairs', str(pf), '--output', str(self.tmp / 'batch2'))[0], 1)

    def test_manifest_create_run_and_replay(self):
        mdir = self.tmp / 'manifest'
        code, out = run_cli('manifest-create', '--output', str(mdir / 'm.json'), '--synthetic', 'translation',
                            '--methods', 'baseline', '--repeats', '1', '--seed', '5', '--name', 'Тест CLI')
        self.assertEqual(code, 0, out)
        info = as_json(out)
        self.assertEqual((info['methods'], info['repeats'], info['seed'], info['data_kind']),
                         (['baseline'], 1, 5, 'synthetic'))
        self.assertEqual(set(info['inputs']), {'reference', 'moving', 'truth', 'domain'})
        from cartalyze import manifest
        m = manifest.load_manifest(mdir / 'm.json')
        self.assertEqual(m['frozen_sha256'], info['frozen_sha256'])
        self.assertEqual(m['inputs']['reference']['path'], 'inputs/reference.png')     # относительный путь
        # replay без сохранённого запуска — ошибка выполнения
        self.assertEqual(run_cli('replay', '--manifest', str(mdir / 'm.json'))[0], 1)
        manifest.run_manifest(mdir / 'm.json')
        code, out = run_cli('replay', '--manifest', str(mdir / 'm.json'))
        self.assertEqual(code, 0, out)
        self.assertTrue(as_json(out)['ok'])
        with mock.patch('cartalyze.manifest.replay', return_value={'ok': False}):
            self.assertEqual(run_cli('replay', '--manifest', str(mdir / 'm.json'))[0], 3)
        # файлы пользователя: относительно каталога manifest
        own = self.tmp / 'own'
        code, out = run_cli('manifest-create', '--output', str(own / 'm.json'),
                            '--reference', str(mdir / 'inputs' / 'reference.png'),
                            '--moving', str(mdir / 'inputs' / 'moving.png'), '--params', '{"threshold": 25}',
                            '--methods', 'baseline,refined')
        self.assertEqual(code, 0, out)
        self.assertEqual(as_json(out)['data_kind'], 'real')
        self.assertEqual(manifest.load_manifest(own / 'm.json')['params'], {'threshold': 25})
        for bad in (['manifest-create', '--output', str(own / 'x.json')],
                    ['manifest-create', '--output', str(own / 'x.json'), '--synthetic', 'translation',
                     '--reference', 'a.png'],
                    ['manifest-create', '--output', str(own / 'x.json'), '--synthetic', 'translation',
                     '--params', '{oops'],
                    ['manifest-create']):
            self.assertEqual(run_cli(*bad)[0], 2, bad)
        self.assertEqual(run_cli('manifest-create', '--output', str(own / 'y.json'), '--synthetic', 'nope')[0], 1)
        self.assertEqual(run_cli('manifest-create', '--output', str(own / 'z.json'), '--synthetic', 'translation',
                                 '--methods', 'magic')[0], 1)

    def test_research_report(self):
        copy = self.tmp / 'research'
        shutil.copytree(self.project.parent, copy)
        proj = copy / self.project.name
        report = self.tmp / 'отчёт.html'
        code, out = run_cli('research', '--experiment', 'refinement', '--repeats', '1', '--report', str(report),
                            '--json', str(self.tmp / 'r.json'), '--project', str(proj))
        self.assertEqual(code, 0, out)
        res = as_json(out)
        self.assertEqual(res['experiment'], 'refinement')
        html = report.read_text(encoding='utf-8')
        self.assertIn('<svg', html)
        self.assertIn('Методика', html)
        from cartalyze.project import Project
        from cartalyze.research import list_results
        self.assertEqual([r['id'] for r in list_results(Project.load(proj))], [res['saved_result_id']])
        self.assertEqual(run_cli('research', '--experiment', 'nope')[0], 2)
        self.assertEqual(run_cli('research', '--experiment', 'refinement', '--repeats', '0')[0], 2)
        self.assertEqual(run_cli('research')[0], 2)

    def test_reproject_available_or_exit4(self):
        from cartalyze import geo
        src = self.project.parent / 'data' / 'map_1950.tif'
        out = self.tmp / 'reproj.tif'
        args = ('reproject', '--input', str(src), '--output', str(out), '--dst-crs', 'EPSG:4326')
        if hasattr(geo, 'reproject_raster'):
            code, text = run_cli(*args)
            self.assertEqual(code, 0, text)
            self.assertTrue(out.is_file())
        with mock.patch.object(geo, 'reproject_raster', None, create=True):
            code, text = run_cli(*args)
        self.assertEqual(code, 4)
        self.assertIn('reproject_raster', as_json(text)['error'])
        self.assertEqual(run_cli('reproject', '--input', str(src))[0], 2)

    def test_reproject_uses_a1_function_contract(self):
        """Контракт A1: reproject_raster(array, georef, dst_crs, resolution) -> (array, GeoRef)."""
        from cartalyze import geo
        calls = []

        def fake(array, georef, dst_crs, resolution=None):
            calls.append((array.shape, dst_crs, resolution))
            return array, georef
        src = self.project.parent / 'data' / 'map_1950.tif'
        with mock.patch.object(geo, 'reproject_raster', fake, create=True):
            code, text = run_cli('reproject', '--input', str(src), '--output', str(self.tmp / 'same.tif'),
                                 '--dst-crs', 'EPSG:32637', '--resolution', '10')
        self.assertEqual(code, 0, text)
        self.assertEqual(calls[0][1:], ('EPSG:32637', 10.0))
        self.assertEqual(as_json(text)['width'], 640)
        png = self.project.parent / 'data' / 'map_1975_scan.png'          # без привязки — ошибка выполнения
        with mock.patch.object(geo, 'reproject_raster', fake, create=True):
            self.assertEqual(run_cli('reproject', '--input', str(png), '--output', str(self.tmp / 'n.tif'),
                                     '--dst-crs', 'EPSG:4326')[0], 1)

    def test_import_error_maps_to_exit4(self):
        with mock.patch('cartalyze.analysis.engine_status', side_effect=ImportError('нет модуля')):
            self.assertEqual(run_cli('engines')[0], 4)


if __name__ == '__main__':
    unittest.main()
