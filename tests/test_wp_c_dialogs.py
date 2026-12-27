"""WP-C: настройки (cartalyze.settings, SettingsDialog), новый проект, импорт, история и экспорт (offscreen)."""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from cartalyze import settings as cz  # noqa: E402
from cartalyze.analysis import AnalysisParams, run_analysis  # noqa: E402
from cartalyze.geo import GeoRef  # noqa: E402
from cartalyze.project import Project  # noqa: E402

from .helpers import GEOJSON_OK, write_json, write_pair  # noqa: E402

APP = QApplication.instance() or QApplication([])


def wait_thread(thread, timeout=120.0) -> None:
    t0 = time.time()
    while thread is not None and thread.isRunning() and time.time() - t0 < timeout:
        APP.processEvents()
        time.sleep(0.02)
    for _ in range(20):
        APP.processEvents()


def make_project(folder: Path, runs: int = 2) -> Project:
    ref_p, mov_p, src, dst, ref, mov = write_pair(folder / 'data', georef=True)
    p = Project('Тест экспорта')
    p.add_layer(ref_p, 'Карта 1897', 'reference')
    p.add_layer(mov_p, 'Карта 2024', 'moving')
    p.set_points(src.tolist(), dst.tolist())
    p.add_annotation('roi', (60, 50, 160, 120), 'Квартал')
    p.save(folder / 'proj.czproj')
    geo = GeoRef.from_bounds(30.0, 50.0, 30.48, 50.32, 480, 320, 'EPSG:4326')
    for i in range(runs):
        res = run_analysis(ref, mov, AnalysisParams(threshold=30 + 10 * i), src, dst, reference_geo=geo)
        p.store_result(res)
        p.last_result = res
    return p


class SettingsModuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = QSettings(str(Path(self.tmp.name) / 's.ini'), QSettings.Format.IniFormat)
        cz.use_store(self.s)

    def tearDown(self):
        cz.use_store(None)
        self.tmp.cleanup()

    def test_defaults_and_existing_keys(self):
        self.assertEqual(cz.engine_default(), 'native')
        self.assertEqual(cz.memory_limit_bytes(), 4 * 2 ** 30)
        self.s.setValue('memory_limit_gib', 2.5)               # ключ, который уже пишет главное окно
        self.s.setValue('engine_default', 'qgis')
        self.assertEqual(cz.memory_limit_bytes(), int(2.5 * 2 ** 30))
        self.assertEqual(cz.engine_default(), 'qgis')
        self.s.setValue('engine_default', 'нечто')
        self.assertEqual(cz.engine_default(), 'native')

    def test_get_set_coerces_types(self):
        cz.set('flag', True)
        self.s.sync()
        s2 = QSettings(self.s.fileName(), QSettings.Format.IniFormat)
        cz.use_store(s2)
        self.assertIs(cz.get('flag', False), True)
        self.assertEqual(cz.get('memory_limit_gib'), 4.0)
        cz.set('x', '7')
        self.assertEqual(cz.get('x', 0), 7)
        self.assertEqual(set(cz.data_paths()), {'projects', 'data', 'autosave', 'cache', 'logs'})


class SettingsDialogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = QSettings(str(Path(self.tmp.name) / 's.ini'), QSettings.Format.IniFormat)
        cz.use_store(self.s)

    def tearDown(self):
        cz.use_store(None)
        self.tmp.cleanup()

    def test_seven_sections_persist_and_no_jargon(self):
        from cartalyze.gui.dialogs import SECTIONS, SettingsDialog
        dlg = SettingsDialog(self.s, 'dark')
        self.assertEqual(dlg.nav.count(), 7)
        self.assertEqual([dlg.nav.item(i).text() for i in range(7)], list(SECTIONS))
        self.assertEqual(dlg.pages.count(), 7)
        dlg._theme.setCurrentIndex(dlg._theme.findData('light'))
        dlg._memory.setValue(2.0)
        dlg._tiled.setCurrentIndex(dlg._tiled.findData('on'))
        dlg._scale.setCurrentIndex(dlg._scale.findData('1.25'))
        dlg._coord.setCurrentIndex(dlg._coord.findData('dms'))
        dlg._crs.setText('EPSG:32637')
        dlg.path_edits['projects'].setText(str(Path(self.tmp.name) / 'projects'))
        self.assertTrue(dlg.save())
        self.assertEqual(cz.theme(), 'light')
        self.assertEqual(cz.memory_limit_bytes(), 2 * 2 ** 30)
        self.assertEqual(cz.tiled_default(), 'on')
        self.assertEqual(cz.ui_scale(), '1.25')
        self.assertEqual(cz.coord_format(), 'dms')
        self.assertEqual(cz.default_crs(), 'EPSG:32637')
        self.assertEqual(cz.projects_dir(), Path(self.tmp.name) / 'projects')
        self.assertEqual(dlg.theme(), 'light')
        # жаргон убран из всех текстов окна
        from PySide6.QtWidgets import QAbstractButton, QLabel
        texts = [w.text() for w in dlg.findChildren(QLabel)] + [w.text() for w in dlg.findChildren(QAbstractButton)]
        joined = ' '.join(texts)
        self.assertNotIn('RC.4', joined)
        self.assertNotIn('BLOCKED', joined)
        self.assertIn('Язык меняется сразу', joined)
        self.assertEqual([dlg._language.itemData(i) for i in range(dlg._language.count())], ['ru', 'en'])
        dlg._language.setCurrentIndex(dlg._language.findData('en'))
        self.assertTrue(dlg.save())
        self.assertEqual(cz.get('language'), 'en')

    def test_invalid_crs_blocks_save(self):
        from cartalyze.gui.dialogs import SettingsDialog
        dlg = SettingsDialog(self.s)
        dlg._crs.setText('EPSG:99999999')
        self.assertFalse(dlg.save())
        self.assertEqual(dlg.nav.currentRow(), 1)

    def test_cv_models_are_honest_and_diagnostics_export(self):
        from cartalyze.gui.dialogs import SettingsDialog
        dlg = SettingsDialog(self.s)
        kinds = [dlg.models_table.item(r, 2).text() for r in range(dlg.models_table.rowCount())]
        self.assertTrue(any('не обученная модель' in k for k in kinds))
        from cartalyze.semantics import METHODS
        names = [dlg.models_table.item(r, 0).text() for r in range(dlg.models_table.rowCount())]
        for key in METHODS:                              # одна строка на каждый метод распознавания ядра
            self.assertEqual(sum(f'({key})' in n for n in names), 1, key)
        self.assertFalse(any('Цветовая сегментация' in n for n in names))
        out = dlg.export_diagnostics(Path(self.tmp.name) / 'diag.json', check_qgis=False)
        data = json.loads(out.read_text(encoding='utf-8'))
        self.assertIn('cartalyze', data)
        self.assertIn('memory_limit_gib', data['settings'])

    def test_assistant_section_saves_profile_without_key(self):
        from cartalyze.gui.dialogs import SettingsDialog
        with mock.patch('cartalyze.assistant.keystore._keyring', return_value=None), \
                mock.patch.dict('cartalyze.assistant.keystore._session_keys', {}, clear=True):
            dlg = SettingsDialog(self.s, section='Помощник ИИ')
            self.assertEqual(dlg.nav.currentRow(), 4)
            a = dlg.assistant
            a.provider.setCurrentIndex(a.provider.findData('groq'))
            a.key.setText('test-key-not-real')
            a.consent.setChecked(True)
            self.assertTrue(dlg.save())
            self.assertEqual(dlg.assistant_config.provider, 'groq')
            self.s.sync()
            self.assertNotIn('test-key-not-real', Path(self.s.fileName()).read_text(encoding='utf-8'))
            self.assertEqual(str(self.s.value('assistant/provider')), 'groq')


class NewProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_validation_and_create(self):
        from cartalyze.gui.dialogs2 import NewProjectDialog, create_project
        dlg = NewProjectDialog(default_folder=self.dir / 'p', default_crs='EPSG:4326')
        dlg.name.setText('')
        self.assertIn('название', dlg.validate())
        dlg.name.setText('Дельта Волги')
        dlg.crs.setText('не CRS')
        self.assertIsNotNone(dlg.validate())
        dlg.crs.setText('EPSG:32639')
        self.assertIsNone(dlg.validate())
        dlg.description.setPlainText('Сопоставление 1897 и 2024')
        dlg._finish(True)
        spec = dlg.result_dict
        self.assertEqual(spec['crs'], 'EPSG:32639')
        self.assertTrue(spec['add_data'])
        proj = create_project(spec)
        self.assertTrue(Path(spec['path']).is_file())
        back = Project.load(spec['path'])
        self.assertEqual(back.extra.get('crs'), 'EPSG:32639')
        self.assertEqual(back.name, 'Дельта Волги')
        self.assertEqual(proj.extra['description'], 'Сопоставление 1897 и 2024')
        dlg2 = NewProjectDialog(default_folder=self.dir / 'p')
        dlg2.name.setText('Дельта Волги')
        self.assertIn('уже есть', dlg2.validate())
        dlg2.no_crs.setChecked(True)
        dlg2.name.setText('Без привязки')
        self.assertIsNone(dlg2.validate())
        self.assertIsNone(dlg2.values()['crs'])


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ref, self.mov, *_ = write_pair(self.dir / 'm', georef=True)
        self.vec = write_json(self.dir / 'roads_1950.geojson', GEOJSON_OK)
        self.bad = self.dir / 'broken.tif'
        self.bad.write_bytes(b'not a tiff')

    def tearDown(self):
        self.tmp.cleanup()

    def test_table_checks_specs_and_apply(self):
        from cartalyze.gui.dialogs2 import ImportDialog, apply_import
        proj = Project('Импорт')
        proj.extra['crs'] = 'EPSG:4326'
        dlg = ImportDialog(proj)
        self.assertEqual(dlg.add_files([self.ref, self.mov, self.vec, self.bad, self.ref]), 4)   # дубликат пропущен
        self.assertEqual(dlg.table.rowCount(), 4)
        self.assertEqual(dlg._cell_data(0, 6), 'reference')
        self.assertEqual(dlg._cell_data(1, 6), 'moving')
        self.assertEqual(dlg._cell_data(2, 4), 'vector')
        self.assertEqual(dlg._cell_data(2, 5), '1950')                     # год из имени файла
        self.assertEqual(dlg._cell_data(0, 7), 'EPSG:4326')                # CRS из файла
        self.assertEqual(dlg.table.item(3, 3).text(), 'Ошибка')
        dlg.table.cellWidget(0, 5).setText('1897')
        dlg.table.cellWidget(1, 5).setText('2024-05')
        dlg.table.selectRow(0)
        checks = [dlg.checks.item(i).text() for i in range(dlg.checks.count())]
        self.assertTrue(any('Файл читается' in c for c in checks))
        self.assertTrue(any('CRS известна' in c for c in checks))
        self.assertTrue(any('лимита памяти' in c for c in checks))
        specs = dlg.specs()
        self.assertEqual(len(specs), 3)                                    # файл с ошибкой исключён
        self.assertEqual(specs[0]['epoch'], 'E1897')
        self.assertEqual(specs[1]['year'], 2024)
        dlg.table.cellWidget(1, 5).setText('20-24')
        self.assertEqual(len(dlg.specs()), 2)                              # неверная дата — ошибка
        dlg.table.cellWidget(1, 5).setText('2024-05')
        errors = apply_import(proj, dlg.specs())
        self.assertEqual(errors, [])
        self.assertEqual(len(proj.layers), 3)
        self.assertEqual(proj.layer_by_role('reference').date, '1897')
        self.assertEqual(proj.layer_by_role('moving').date, '2024-05')
        self.assertEqual(proj.epochs['a'], proj.layer_by_role('reference').id)
        self.assertEqual([e['id'] for e in proj.extra['epochs']], ['E1897', 'E2024', 'E1950'])
        self.assertEqual(apply_import(proj, [{'path': str(self.bad), 'kind': 'raster', 'role': 'other'}])[0][:10],
                         'broken.tif')

    def test_contract_argument_order_and_drop(self):
        from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
        from PySide6.QtGui import QDropEvent
        from PySide6.QtWidgets import QWidget

        from cartalyze.gui.dialogs2 import ImportDialog
        parent = QWidget()
        proj = Project('x')
        dlg = ImportDialog(parent, proj)                                   # порядок из контракта (parent, project)
        self.assertIs(dlg.project, proj)
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(str(self.mov))])
        ev = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, md, Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier)
        dlg.dropEvent(ev)
        self.assertEqual(dlg.table.rowCount(), 1)


class HistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.proj = make_project(Path(cls.tmp.name), runs=2)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_table_filter_signals_and_compare(self):
        from cartalyze.gui.dialogs2 import HistoryDialog
        from cartalyze.project_ops import UndoStack
        stack = UndoStack()
        stack.record(self.proj, 'Переименование слоя')
        dlg = HistoryDialog(self.proj, undo_stack=stack)
        self.assertEqual(dlg.table.rowCount(), 2)
        last, first = self.proj.runs[1].id, self.proj.runs[0].id
        self.assertEqual(dlg.visible_run_ids(), [last, first])            # новые сверху
        self.assertIn('Параметры', dlg.details.toPlainText())
        self.assertIn('Карта 1897', dlg.details.toPlainText())
        dlg.search.setText(first[-4:])
        self.assertEqual(dlg.visible_run_ids(), [first])
        dlg.search.setText('нет такого')
        self.assertEqual(dlg.table.rowCount(), 0)
        dlg.search.setText('')
        dlg.table.selectRow(0)
        rows = dlg.compare_with_previous()
        thr = next(r for r in rows if r['key'] == 'threshold')
        self.assertEqual((thr['previous'], thr['current'], thr['delta']), (30, 40, 10))
        self.assertTrue(thr['changed'])
        self.assertGreater(dlg.diff.rowCount(), 3)
        got = []
        dlg.open_run.connect(got.append)
        dlg.repeat_run.connect(lambda rid: got.append('repeat:' + rid))
        dlg._open()
        dlg._repeat()
        self.assertEqual(got, [last, 'repeat:' + last])
        self.assertIn('Переименование слоя', dlg.undo_list.item(0).text())
        dlg.table.selectRow(1)
        self.assertFalse(dlg.compare_btn.isEnabled())
        statuses = [dlg.status.itemData(i) for i in range(dlg.status.count())]
        self.assertEqual(statuses, ['', 'Готово', 'Требует проверки', 'Отменено'])


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.proj = make_project(cls.dir, runs=2)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_items_planned_files_and_background_export(self):
        from cartalyze.gui.dialogs2 import ExportDialog
        out = self.dir / 'out'
        dlg = ExportDialog(self.proj, self.proj.last_result, roi=[60, 50, 220, 170])
        keys = dlg.item_keys()
        self.assertIn('result', keys)
        self.assertIn(f'run:{self.proj.runs[0].id}', keys)
        for k in ('contours', 'objects', 'statistics', 'rois'):
            self.assertIn(k, keys)
        dlg.folder.setText(str(out))
        dlg.prefix.setText('t')
        dlg.set_checked('result', True, 'geotiff')
        dlg.set_checked('contours', True, 'shp')
        dlg.set_checked('objects', True, 'csv')
        dlg.set_checked('statistics', True, 'json')
        dlg.set_checked('rois', True, 'csv')
        dlg.set_checked(f'run:{self.proj.runs[0].id}', True, 'png')
        planned = dlg.planned_files()
        for name in ('t_result.tif', 't_contours.shp', 't_contours.dbf', 't_objects.csv', 't_statistics.json',
                     't_rois.csv', f't_run_{self.proj.runs[0].id}.png', 't_metadata.json'):
            self.assertIn(name, planned)
        self.assertEqual(dlg.planned.count(), len(planned))
        from cartalyze.gui.dialogs2 import reprojection_available
        self.assertEqual(dlg.crs.isEnabled(), reprojection_available())
        got = []
        dlg.exported.connect(got.append)
        dlg.start()
        wait_thread(dlg.thread)
        rep = dlg.last_report
        self.assertIsNotNone(rep)
        self.assertEqual(rep['errors'], [])
        names = {Path(f).name for f in rep['files']}
        for name in ('t_result.tif', 't_contours.shp', 't_objects.csv', 't_statistics.json', 't_metadata.json'):
            self.assertIn(name, names)
            self.assertTrue((out / name).is_file())
        meta = json.loads((out / 't_metadata.json').read_text(encoding='utf-8'))
        self.assertEqual(meta['format'], 'cartalyze-export-metadata')
        self.assertTrue(all(i['sha256'] for i in meta['inputs']))
        run_item = next(i for i in meta['items'] if i['item'].startswith('run:'))
        self.assertEqual(run_item['run_id'], self.proj.runs[0].id)
        self.assertIn('threshold', run_item['params'])
        self.assertTrue(got and got[0] == rep['files'])

    def test_area_crop_keeps_georef_and_disabled_items(self):
        from cartalyze.export import EXPORT_FORMATS
        from cartalyze.gui.dialogs2 import ExportDialog, apply_area, perform_export
        from cartalyze.io_raster import load_raster
        res = self.proj.last_result
        crop, _ = apply_area(res, None, [60, 50, 220, 170])
        self.assertEqual(crop.changes.shape, (120, 160))
        self.assertTrue(abs(crop.georef.pixel_to_xy([[0, 0]])[0][0] - res.georef.pixel_to_xy([[60, 50]])[0][0])
                        < 1e-9)
        self.assertEqual(crop.statistics['changed_pixels'], int(res.changes[50:170, 60:220].sum()))
        rep = perform_export(self.proj, {'folder': str(self.dir / 'roi'), 'prefix': 'r', 'area': [60, 50, 220, 170],
                                         'items': [('result', 'geotiff')], 'metadata': False}, res)
        self.assertEqual(rep['errors'], [])
        back = load_raster(rep['files'][0])
        self.assertEqual(back.array.shape[:2], (120, 160))
        # проект без результата: элементы честно недоступны
        empty = Project('Пусто')
        dlg = ExportDialog(empty)
        with self.assertRaises(ValueError):
            dlg.set_checked('contours', True)
        self.assertEqual(dlg.selected_items(), [])
        self.assertFalse(dlg.run_btn.isEnabled())
        self.assertGreaterEqual(len(EXPORT_FORMATS), 7)

    def test_reprojected_export_when_available(self):
        from cartalyze.gui.dialogs2 import perform_export, reprojection_available
        from cartalyze.io_raster import load_raster
        from cartalyze.io_vector import load_geojson
        if not reprojection_available():
            self.skipTest('geo.reproject_raster отсутствует: выбор CRS в окне выключен')
        rep = perform_export(self.proj, {'folder': str(self.dir / 'rp'), 'prefix': 'p', 'crs': 'EPSG:3857',
                                         'items': [('result', 'geotiff'), ('contours', 'geojson')],
                                         'metadata': True}, self.proj.last_result)
        self.assertEqual(rep['errors'], [])
        back = load_raster(self.dir / 'rp' / 'p_result.tif')
        self.assertEqual(back.geo.crs, 'EPSG:3857')
        self.assertGreater(int((back.array > 0).sum()), 0)
        self.assertGreater(len(load_geojson(self.dir / 'rp' / 'p_contours.geojson').features), 0)

    def test_research_results_exported_as_html(self):
        from cartalyze import research
        from cartalyze.gui.dialogs2 import ExportDialog
        if not hasattr(research, 'list_results'):
            self.skipTest('research.list_results отсутствует')
        proj = make_project(self.dir / 'rs', runs=1)
        proj.extra['research'] = [{'id': 'r1', 'experiment': 'demo', 'title': 'Опыт', 'columns': ['метод', 'IoU'],
                                   'rows': [['baseline', 0.5]], 'summary': [], 'meta': {}}]
        dlg = ExportDialog(proj, proj.last_result)
        self.assertIn('research:r1', dlg.item_keys())
        dlg.folder.setText(str(self.dir / 'rs_out'))
        dlg.prefix.setText('x')
        for k, _f in dlg.selected_items():
            dlg.set_checked(k, False)
        dlg.set_checked('research:r1', True, 'html')
        self.assertIn('Изображение PNG', ' '.join(dlg.items_table.cellWidget(0, 2).itemText(i)
                                                    for i in range(dlg.items_table.cellWidget(0, 2).count())))
        dlg.start()
        wait_thread(dlg.thread)
        self.assertEqual(dlg.last_report['errors'], [])
        self.assertTrue((self.dir / 'rs_out' / 'x_research_r1.html').is_file())


if __name__ == '__main__':
    unittest.main()
