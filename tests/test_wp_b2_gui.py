"""WP B2: панели и студии (offscreen): слои с группами, регистрация, сравнение, изменения, измерения,
объекты (слияние/разделение, измеренная точность), статистика, эпохи (прогноз, реконструкция), исследования, 3D."""
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:                                  # pragma: no cover
    HAVE_QT = False

from cartalyze.analysis import AnalysisParams, run_analysis
from cartalyze.demo import make_pair
from cartalyze.project import Project

from .helpers import write_pair


def _wait(thread, timeout=120.0):
    app = QApplication.instance()
    end = time.time() + timeout
    while thread is not None and thread.isRunning() and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    for _ in range(20):
        app.processEvents()


_DEMO_DIR = None


def demo_project():
    """Демонстрационный проект (строится один раз на модуль, затем загружается заново)."""
    global _DEMO_DIR
    from cartalyze.demo_project import build_demo_project
    if _DEMO_DIR is None:
        _DEMO_DIR = Path(tempfile.mkdtemp(prefix='cz_b2_'))
        build_demo_project(_DEMO_DIR)
    return Project.load(_DEMO_DIR / 'Cartalyze_Demo.czproj')


def tearDownModule():
    if _DEMO_DIR is not None:
        shutil.rmtree(_DEMO_DIR, ignore_errors=True)


@unittest.skipUnless(HAVE_QT, 'PySide6/Qt недоступен')
class B2Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def pair_project(self):
        ref, mov, src, dst, *_ = write_pair(self.dir / 'm')
        p = Project('B2')
        p.add_layer(ref, 'Эталон', 'reference')
        p.add_layer(mov, 'Совмещаемая', 'moving')
        p.set_points(src.tolist(), dst.tolist())
        return p, src, dst

    @staticmethod
    def analysis():
        ref, mov, src, dst = make_pair()
        return run_analysis(ref, mov, AnalysisParams(), src, dst), ref


class LayerPanelTests(B2Base):
    def test_groups_properties_and_move_within_group(self):
        from cartalyze.gui.panels import LayerPanel, layer_group
        p = demo_project()
        lp = LayerPanel(p)
        names = lp.group_names()
        self.assertEqual(names[0], 'Карта A · 1950')
        self.assertEqual(names[1], 'Карта B · 2000')
        self.assertIn('Векторные данные', names)
        self.assertIn('Эпоха · 1975', names)
        root = lp.tree.invisibleRootItem()
        self.assertEqual(root.childCount(), len(names))
        vec = [x for x in p.layers if x.kind == 'vector']
        # своя группа (Layer.group) имеет приоритет
        p.set_group(vec[0].id, 'Мои слои')
        self.assertEqual(layer_group(p, vec[0]), 'Мои слои')
        p.set_group(vec[0].id, '')
        lp.refresh()
        # свойства эталона: CRS, размер, охват, контрольная сумма
        ref = p.layer_by_role('reference')
        props = lp.layer_properties(ref.id)
        self.assertIn('32637', props['crs'])
        self.assertIn('пикс', props['size'])
        self.assertIn('W, S, E, N', props['extent'])
        self.assertTrue(props['sha256'].startswith('sha256 '))
        self.assertIn(ref.sha256, lp.metadata_text(ref.id))
        # видимость флажком (глаз) и непрозрачность
        item = next(it for it in lp.tree.layer_items() if it.data(0, 0x0100) == ref.id)
        item.setCheckState(0, item.checkState(0).__class__.Unchecked)
        self.assertFalse(p.layer(ref.id).visible)
        item.setSelected(True)
        lp._opacity_changed(35)
        self.assertEqual(p.layer(ref.id).opacity, 0.35)
        # ▲ внутри группы: последний вектор встаёт перед предыдущим вектором, а не перед DEM
        last = vec[-1]
        lp.tree.clearSelection()
        next(it for it in lp.tree.layer_items() if it.data(0, 0x0100) == last.id).setSelected(True)
        order_before = [x.id for x in p.layers if x.kind == 'vector']
        lp._move(-1)
        order_after = [x.id for x in p.layers if x.kind == 'vector']
        self.assertEqual(order_after, order_before[:-2] + [order_before[-1], order_before[-2]])
        self.assertEqual(lp.selected_id(), last.id)
        # совместимость: topLevelItem(i) — i-й слой проекта
        self.assertEqual(lp.tree.topLevelItem(0).data(0, 0x0100), p.layers[0].id)
        lp.tree.clearSelection()
        next(it for it in lp.tree.layer_items() if it.data(0, 0x0100) == ref.id).setSelected(True)
        lp.show_metadata()
        from PySide6.QtWidgets import QTextEdit
        self.assertIn(ref.sha256, lp._meta_dialog.findChild(QTextEdit).toPlainText())
        lp._meta_dialog.close()


class RegistrationPanelTests(B2Base):
    def test_segmented_modes_params_metrics_and_saved_transform(self):
        from cartalyze.gui.panels import RegistrationPanel
        p, src, dst = self.pair_project()
        rp = RegistrationPanel(p)
        rp.show()
        self.assertTrue(rp.seg_manual.isChecked())
        self.assertTrue(rp.table.isVisible())
        rp.seg_auto.click()
        self.assertEqual(rp.mode.currentData(), 'orb')
        self.assertFalse(rp.table.isVisible())
        self.assertTrue(rp.detector.isVisible())
        rp.detector.setCurrentIndex(rp.detector.findData('sift'))
        rp.detector.activated.emit(rp.detector.currentIndex())
        self.assertEqual(rp.mode.currentData(), 'sift')
        rp.seg_manual.click()
        self.assertEqual(rp.mode.currentData(), 'manual')
        rp.transform_model.setCurrentIndex(rp.transform_model.findData('homography'))
        rp.robust.setChecked(True)
        rp.robust_threshold.setValue(2.5)
        params = rp.apply_to_params(AnalysisParams())
        self.assertEqual(rp.params_overrides(), {'transform_model': 'homography', 'manual_robust': True,
                                                 'robust_threshold': 2.5})
        for k, v in rp.params_overrides().items():
            if k in AnalysisParams.__dataclass_fields__:
                self.assertEqual(getattr(params, k), v)
        self.assertNotIn('transform_model_x', vars(params))
        # сохранение без результата — честный отказ
        self.assertFalse(rp.save_transform())
        self.assertIn('выполните анализ', rp.status.text())
        self.assertFalse(rp.apply_saved())
        res, _ = self.analysis()
        p.last_result = res
        rp.show_residuals(res.matrix)
        self.assertEqual(len(rp.bars.items), rp.table.rowCount())
        self.assertEqual(rp.metrics['pairs'].text(), str(len(src)))
        self.assertNotEqual(rp.metrics['rmse_px'].text(), '—')
        self.assertEqual(rp.metrics['rmse_m'].text(), '—')          # нет привязки — RMSE в метрах не выдумывается
        # отбракованная пара показывается красным (✕)
        inl = [True] * len(src)
        inl[0] = False
        rp.show_residuals(res.matrix, inl)
        self.assertFalse(rp.bars.items[0][2])
        self.assertIn('выброс', rp.table.item(0, 5).text())
        self.assertIn(f'{len(src) - 1} из {len(src)}', rp.metrics['accepted'].text())
        self.assertTrue(rp.save_transform())
        st = p.extra['saved_transform']
        self.assertEqual(len(st['matrix']), 9)
        self.assertIn(st['model'], ('affine', 'homography'))
        np.testing.assert_allclose(rp.saved_matrix()[:2], np.asarray(res.matrix)[:2], atol=1e-9)
        from cartalyze import analysis
        if 'saved' in analysis.REGISTRATIONS:
            self.assertTrue(rp.apply_saved())
            self.assertEqual(rp.mode.currentData(), 'saved')
            self.assertTrue(rp.saved_note.isVisible())
            self.assertFalse(rp.seg_manual.isChecked() or rp.seg_auto.isChecked())

    def test_outlier_preview(self):
        from cartalyze import analysis
        from cartalyze.gui.panels import RegistrationPanel
        if not hasattr(analysis, 'robust_gcp_inliers'):
            self.skipTest('robust_gcp_inliers ещё нет в ядре')
        p, src, dst = self.pair_project()
        s, t = src.tolist(), dst.tolist()
        s.append([10.0, 10.0])
        t.append([300.0, 200.0])                       # грубый выброс
        p.set_points(s, t)
        rp = RegistrationPanel(p)
        rp.transform_model.setCurrentIndex(rp.transform_model.findData('affine'))
        flags = rp.check_outliers()
        self.assertFalse(flags[-1])
        self.assertIn('выбросы', rp.status.text())


class ComparisonPanelTests(B2Base):
    def test_options_roi_and_export_menu(self):
        from cartalyze.gui.panels import ComparisonPanel
        p, *_ = self.pair_project()
        cp = ComparisonPanel(p)
        self.assertEqual(cp.params_overrides(), {'tiled': 'auto', 'use_nodata': True, 'roi': None})
        cp.tiled.setCurrentIndex(cp.tiled.findData('on'))
        cp.use_nodata.setChecked(False)
        # флажок ОИ без выбранной области и без ОИ проекта не включается
        cp.roi_only.setChecked(True)
        self.assertFalse(cp.roi_only.isChecked())
        p.add_annotation('roi', (10, 20, 100, 50), 'участок')
        cp.roi_only.setChecked(True)
        self.assertEqual(cp.roi, [10.0, 20.0, 110.0, 70.0])
        cp.set_roi([200, 100, 50, 10])                 # порядок углов нормализуется
        self.assertEqual(cp.params_overrides(), {'tiled': 'on', 'use_nodata': False, 'roi': [50.0, 10.0, 200.0, 100.0]})
        params = cp.apply_to_params(AnalysisParams())
        for k, v in cp.params_overrides().items():
            if k in AnalysisParams.__dataclass_fields__:
                self.assertEqual(getattr(params, k), v)
        with self.assertRaises(ValueError):
            cp.set_roi([0, 0, 0, 10])
        # экспорт — кнопка с меню, а не выпадающий список
        from cartalyze.export import EXPORT_FORMATS
        acts = cp.export.menu().actions()
        self.assertEqual([a.data() for a in acts], list(EXPORT_FORMATS))
        got = []
        cp.export_requested.connect(got.append)
        acts[-1].trigger()
        self.assertEqual(got, [EXPORT_FORMATS[-1]])
        cp.set_running(True)
        self.assertFalse(cp.export.isEnabled())


class ChangesPanelTests(B2Base):
    def test_regions_status_persist_select_and_thumbs(self):
        from cartalyze.gui.changes_panel import ChangesPanel
        p, *_ = self.pair_project()
        res, ref = self.analysis()
        cp = ChangesPanel()
        cp.set_result(p, res, ref)
        self.assertGreater(len(cp.regions), 0)
        self.assertEqual(cp.table.rowCount(), len(cp.regions))
        self.assertEqual(cp.table.item(0, 1).text(), 'изменение')          # семантики нет
        self.assertIn('пикс', cp.table.item(0, 2).text())                  # нет привязки — площадь в пикселях
        got, zoom = [], []
        cp.select_change.connect(got.append)
        cp.zoom_requested.connect(zoom.append)
        cp.table.selectRow(0)
        self.assertEqual(got[-1], 0)
        self.assertIsNotNone(cp.thumb_a.pixmap())
        self.assertFalse(cp.thumb_a.pixmap().isNull())
        self.assertFalse(cp.thumb_b.pixmap().isNull())
        cp.zoom_btn.click()
        self.assertEqual(zoom[-1], cp.region(0)['bbox'])
        cp.status_buttons['confirmed'].click()
        key = cp.region(0)['key']
        self.assertEqual(p.extra['change_review'][key], 'confirmed')
        self.assertEqual(cp.table.item(0, 3).text(), 'Подтверждено')
        self.assertTrue(p.dirty)
        cp.filter.setCurrentIndex(cp.filter.findData('none'))
        self.assertEqual(cp.table.rowCount(), len(cp.regions) - 1)
        cp.filter.setCurrentIndex(0)
        # статус переживает повторный показ того же результата
        cp2 = ChangesPanel()
        cp2.set_result(p, res, ref)
        self.assertEqual(cp2.status_of(0), 'confirmed')
        cp2.table.selectRow(0)
        cp2.reset_btn.click()
        self.assertNotIn(key, p.extra['change_review'])

    def test_semantic_class_from_objects_layer(self):
        from cartalyze.editing import AnnotationEditor
        from cartalyze.gui.changes_panel import ChangesPanel
        p, *_ = self.pair_project()
        res, ref = self.analysis()
        cp = ChangesPanel()
        cp.set_result(p, res, ref)
        x, y, w, h = cp.region(0)['bbox']
        poly = {'type': 'Polygon', 'coordinates': [[[x - 1, y - 1], [x + w + 1, y - 1], [x + w + 1, y + h + 1],
                                                     [x - 1, y + h + 1], [x - 1, y - 1]]]}
        ed = AnnotationEditor([{'id': 1, 'class': 'water', 'geometry': poly}])
        p.extra['objects_editor'] = dict(ed.to_dict(), raster_layer=p.layer_by_role('reference').id)
        cp.set_result(p, res, ref)
        self.assertEqual(cp.region(0)['class'], 'water')
        self.assertEqual(cp.table.item(0, 1).text(), 'Вода')


class MeasurePanelTests(B2Base):
    def test_tools_log_copy_and_annotation(self):
        from cartalyze.gui.measure_panel import MeasurePanel
        p = Project('M')
        mp = MeasurePanel(p)
        tools = []
        mp.request_tool.connect(tools.append)
        mp.tool_buttons['distance'].click()
        mp.tool_buttons['area'].click()
        mp.tool_buttons['area'].click()                # повторный щелчок снимает инструмент
        self.assertEqual(tools, ['distance', 'area', None])
        rec = mp.measure_points('distance', [[0, 0], [30, 40]])
        self.assertEqual((rec['value'], rec['unit']), (50.0, 'px'))
        rec2 = mp.measure_points('area', [[0, 0], [10, 0], [10, 10], [0, 10]])
        self.assertIn('периметр', mp.value_text(rec2))
        mp.add_measurement('azimuth', [[0, 0], [1, 0]], 90.0, 'deg', 'тест')
        self.assertEqual(mp.table.rowCount(), 3)
        mp.table.clearSelection()
        text = mp.copy()
        self.assertEqual(QApplication.clipboard().text(), text)
        self.assertEqual(len(text.splitlines()), 4)
        saved = []
        mp.save_as_annotation.connect(saved.append)
        mp.table.selectRow(1)
        anns = mp.save_selected()
        self.assertEqual(anns[0]['kind'], 'roi')
        self.assertEqual(anns[0]['rect'], [0.0, 0.0, 10.0, 10.0])
        self.assertIn('Площадь', anns[0]['text'])
        mp.table.selectRow(0)
        self.assertEqual(mp.save_selected()[0]['kind'], 'note')
        self.assertEqual(len(p.annotations), 2)
        self.assertEqual(len(saved), 2)
        mp.clear()
        self.assertEqual(mp.table.rowCount(), 0)
        self.assertFalse(mp.copy_btn.isEnabled())


class ObjectsStudioTests(B2Base):
    def test_merge_split_undo_and_measured_accuracy(self):
        from cartalyze.gui.studios import ObjectsStudio
        p = demo_project()
        st = ObjectsStudio(p)
        st.set_project(p)
        ref = p.layer_by_role('reference')
        st.layer.setCurrentIndex(st.layer.findData(ref.id))
        st.run()
        _wait(st.thread)
        self.assertIsNotNone(st.editor)
        self.assertIsNotNone(st.accuracy_report)                     # у демо есть эталон truth/
        self.assertIn('IoU', st.accuracy.text())
        self.assertIn('синтетические', st.accuracy.text())
        # разделение пополам
        n_before = len(st.editor.effective_objects(include_rejected=True))
        st.table.clearSelection()
        st.table.selectRow(0)
        oid = str(st._rows[0]['id'])
        self.assertTrue(st.split_selected(True))
        self.assertEqual(st.editor.edits[-1]['action'], 'split')
        self.assertEqual(len(st.editor.effective_objects(include_rejected=True)), n_before + 1)
        self.assertIn('разделение', st.history.item(st.history.count() - 1).text())
        self.assertIn('objects_editor', p.extra)
        # слияние двух частей (один класс) обратно в один объект
        parts = [i for i, o in enumerate(st._rows) if str(o.get('split_from')) == oid]
        self.assertEqual(len(parts), 2)
        st.table.clearSelection()
        from PySide6.QtCore import QItemSelectionModel
        for r in parts:
            st.table.selectionModel().select(st.table.model().index(r, 0),
                                             QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        self.assertTrue(st.merge_selected())
        self.assertEqual(st.editor.edits[-1]['action'], 'merge')
        self.assertEqual(len(st.editor.effective_objects(include_rejected=True)), n_before)
        st.undo()
        st.undo()
        self.assertFalse(st.editor.edits)
        self.assertEqual(len(st.editor.effective_objects(include_rejected=True)), n_before)
        # точность скана 1975 не измеряется: эталон в другой системе пикселей
        scan = next(x for x in p.layers if x.date == '1975' and x.kind == 'raster')
        st.layer.setCurrentIndex(st.layer.findData(scan.id))
        st._load_rgb()
        st.update_accuracy()
        self.assertIsNone(st.accuracy_report)
        self.assertIn('не измерена', st.accuracy.text())

    def test_learn_from_user_edits(self):
        """2.1: проверенные объекты становятся примерами; слой распознаётся моделью пользователя."""
        from cartalyze.gui.studios import ObjectsStudio
        p = demo_project()
        st = ObjectsStudio(p)
        st.set_project(p)
        ref = p.layer_by_role('reference')
        st.layer.setCurrentIndex(st.layer.findData(ref.id))
        self.assertFalse(st.b_learn.isEnabled())
        st.run()
        _wait(st.thread)
        objs = st.editor.effective_objects()
        by_cls = {}
        for o in objs:
            by_cls.setdefault(o['class'], o)
        self.assertGreaterEqual(len(by_cls), 2)
        cls = list(by_cls)
        st.editor.accept(by_cls[cls[0]]['id'])
        st.editor.reject(by_cls[cls[1]]['id'])
        st.refresh_table()
        self.assertTrue(st.b_learn.isEnabled())
        self.assertTrue(st.learn_from_edits())
        _wait(st.thread, 300)
        self.assertEqual(st.editor.source, 'cv-examples')
        self.assertTrue(st.editor.effective_objects())
        pts = p.extra['cv_examples']['points']
        self.assertEqual({c for *_, c in pts}, {cls[0], 'other'})
        self.assertIn('накоплено примеров: ' + str(len(pts)), st.examples_note.text())
        st.forget_examples()
        self.assertNotIn('cv_examples', p.extra)

    def test_accuracy_not_measured_without_truth(self):
        from cartalyze.gui.studios import ObjectsStudio
        p, *_ = self.pair_project()
        st = ObjectsStudio(p)
        st.set_project(p)
        st.run()
        _wait(st.thread)
        self.assertIn('не измерена', st.accuracy.text())


class StatsStudioTests(B2Base):
    def test_cards_classes_and_formatting(self):
        from cartalyze.gui.studios import StatsStudio
        p = demo_project()
        ss = StatsStudio(p)
        cards = ss.cards
        self.assertEqual(len(cards), 1)
        c = cards[0]
        self.assertAlmostEqual(c['area_m2'], 160 * 120 * 25.0)        # 5 м/пикс
        self.assertAlmostEqual(c['perimeter_m'], 2 * (160 + 120) * 5.0)
        self.assertIsNone(c['built_share'])                         # объекты не распознаны — нет данных
        self.assertIn('Нет данных', ss.classes_note.text())
        p.extra['tracking'] = {'result': {'crs': 'EPSG:32637'}, 'dynamics': [
            {'date': '1950', 'class': 'building', 'area': 220000.0},
            {'date': '1975', 'class': 'building', 'area': 250000.0},
            {'date': '2000', 'class': 'building', 'area': 330000.0},
            {'date': '1950', 'class': 'water', 'area': 1.2e6},
            {'date': '2000', 'class': 'water', 'area': 0.9e6}]}
        ss.set_project(p)
        rows = {r['class']: r for r in ss.class_rows}
        self.assertEqual(rows['building']['delta'], 110000.0)
        self.assertAlmostEqual(rows['water']['delta_pct'], -25.0)
        texts = [ss.classes.item(r, c).text() for r in range(ss.classes.rowCount()) for c in range(5)]
        self.assertTrue(any('га' in t for t in texts))
        self.assertTrue(any('км²' in t for t in texts))
        self.assertFalse(any('e+' in t or 'm2' in t for t in texts))
        # статистика по результату: м², проценты, без экспоненты
        res, _ = self.analysis()
        p.last_result = res
        ss.compute()
        cells = [ss.table.item(r, c).text() for r in range(ss.table.rowCount()) for c in range(7)]
        self.assertFalse(any('e+' in t or 'm2' in t for t in cells))
        self.assertTrue(any('%' in t for t in cells))


class EpochsStudioTests(B2Base):
    def test_forecast_saved_table_and_reconstruction_layer(self):
        from cartalyze.gui.studios import EpochsStudio
        p = demo_project()
        es = EpochsStudio(p)
        es.set_project(p)
        es.dynamics = [{'date': str(y), 'class': 'building', 'area': 100.0 + 10 * i}
                       for i, y in enumerate((1950, 1960, 1970, 1980, 1990))]
        es.dynamics.append({'date': '1950', 'class': 'water', 'area': 5.0})
        rows = es.forecast()
        self.assertTrue(any(r['class'] == 'Здания' and r['value'] is not None for r in rows))
        self.assertTrue(any('не строится' in r['status'] for r in rows))
        self.assertGreater(es.fc_table.rowCount(), 0)
        from cartalyze import forecast
        if hasattr(forecast, 'list_forecasts'):
            self.assertEqual(len(forecast.list_forecasts(p)), 1)
            es2 = EpochsStudio(p)
            es2.set_project(p)
            self.assertGreater(es2.fc_table.rowCount(), 0)           # сохранённые прогнозы видны после загрузки
        try:
            from cartalyze import reconstruction  # noqa: F401
        except ImportError:
            self.skipTest('модуль реконструкции ещё не готов')
        recon = es.reconstruct_year(1960)
        self.assertEqual(recon['year'], 1960)
        self.assertEqual(es.recon_table.rowCount(), len(recon['features']))
        self.assertGreater(es.recon_table.rowCount(), 0)
        self.assertTrue(es.recon_save.isEnabled())
        n = len(p.layers)
        layer = es.save_reconstruction(self.dir / 'recon_1960.geojson')
        self.assertEqual(len(p.layers), n + 1)
        self.assertEqual(layer.kind, 'vector')
        self.assertTrue(Path(layer.path).is_file())


class ResearchPanelTests(B2Base):
    def test_parameters_saved_results_and_report(self):
        from cartalyze import research
        from cartalyze.gui.panels import ResearchPanel, run_experiment_with_params
        p = Project('R')
        rp = ResearchPanel(project=p)
        rp.which.setCurrentIndex(rp.which.findData('refinement'))
        self.assertIn('seed', rp.param_widgets)
        self.assertTrue(rp.params_are_default())
        rp.set_experiment_params({'seed': 7})
        self.assertEqual(rp.experiment_params(), {'seed': 7})
        self.assertFalse(rp.params_are_default())
        rp.repeats.setValue(1)
        rp.run.click()                                   # изменённые параметры выполняет сама панель
        _wait(rp.thread)
        self.assertIsNotNone(rp.result)
        self.assertEqual(rp.result.meta['params'], {'seed': 7})
        self.assertIn('"seed": 7', rp.header.text())
        if hasattr(research, 'list_results'):
            self.assertEqual(rp.saved.count(), 1)
            self.assertEqual(len(research.list_results(p)), 1)
            out = rp.export_report(self.dir / 'report.html')
            self.assertTrue(Path(out).is_file())
            self.assertIn('<html', Path(out).read_text(encoding='utf-8'))
        rp.new_experiment()
        self.assertIsNone(rp.result)
        self.assertEqual(rp.table.rowCount(), 0)
        self.assertTrue(rp.params_are_default())
        rp.which.setCurrentIndex(rp.which.findData('stress'))
        rp.param_widgets['seeds'].setText('1, x')
        with self.assertRaises(ValueError):
            rp.experiment_params()
        rp.which.setCurrentIndex(rp.which.findData('photometric'))
        self.assertEqual(rp.experiment_params(), {})
        r = run_experiment_with_params('benchmark', 1, {'threshold': 30})
        self.assertEqual(r.meta['params'], {'threshold': 30.0})
        self.assertEqual(r.columns[0], 'Движок')


class Preview3DTests(B2Base):
    def test_presets_dem_info_and_snapshot(self):
        from cartalyze.gui.preview3d_widget import Preview3DWidget
        w = Preview3DWidget()
        w.resize(700, 520)
        w.show()
        tex = make_pair()[0]
        w.set_data(tex, None, None)
        self.assertIn('Плоский режим: нет данных высот', w.dem_info.text())
        self.assertIn('плоская карта', w.note.text())
        w.preset_buttons['top'].click()
        self.assertEqual(w.camera.pitch, 90.0)
        self.assertEqual(w.tilt.value(), 90)
        w.preset_buttons['low'].click()
        self.assertLess(w.camera.pitch, 30)
        dem = np.linspace(120, 180, 320 * 480).reshape(320, 480)
        w.set_data(tex, np.zeros(tex.shape[:2], bool), dem, dem_source='dem.tif', dem_units='м')
        self.assertIn('dem.tif', w.dem_info.text())
        self.assertIn('120', w.dem_info.text())
        self.assertIn('180', w.dem_info.text())
        self.assertTrue(w.show_mask.isChecked())
        out = w.save_snapshot(self.dir / 'shot', size=(320, 240))
        self.assertEqual(out.suffix, '.png')
        from PIL import Image
        with Image.open(out) as im:
            self.assertEqual(im.size, (320, 240))
        self.assertFalse(w.grab().toImage().isNull())


if __name__ == '__main__':
    unittest.main()
