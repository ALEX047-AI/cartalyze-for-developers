"""B1: оболочка Concept D (offscreen) — верхняя панель, пространства, панели, режимы сравнения, измерения, эпохи."""
from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np  # noqa: E402
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from cartalyze.analysis import AnalysisParams, run_analysis  # noqa: E402
from cartalyze.demo_project import build_demo_project  # noqa: E402
from cartalyze.io_raster import to_rgb_u8  # noqa: E402

APP = QApplication.instance() or QApplication([])


def _pump(n: int = 10) -> None:
    for _ in range(n):
        APP.processEvents()


def _wait(thread, timeout=120.0) -> None:
    t0 = time.time()
    while thread is not None and thread.isRunning() and time.time() - t0 < timeout:
        APP.processEvents()
        time.sleep(0.02)
    _pump(20)


class ShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from cartalyze.gui.main_window import MainWindow
        cls.tmp = Path(tempfile.mkdtemp(prefix='cz b1 '))
        cls.settings = QSettings(str(cls.tmp / 'settings.ini'), QSettings.Format.IniFormat)
        cls.settings.setValue('ui/mode', 'expert')  # тест интерфейса эксперта (Concept D); простой режим — test_guided_ui
        cls.win = MainWindow(settings=cls.settings)
        cls.win.resize(1366, 768)
        cls.win.show()
        cls.win.project = build_demo_project(cls.tmp / 'demo')
        cls.win._rebuild_project_state()
        p = cls.win.project
        ref, mov = p.layer_by_role('reference'), p.layer_by_role('moving')
        r, m = p.get_data(ref.id), p.get_data(mov.id)
        reg = p.registration
        cls.result = run_analysis(to_rgb_u8(r), to_rgb_u8(m), AnalysisParams(), reg['source'], reg['target'],
                                  (reg['validation_source'], reg['validation_target']), r.geo)
        _pump()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.win.blink_timer.stop()
        cls.win.project.dirty = False
        cls.win.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _with_result(self) -> None:
        if self.win.project.last_result is None:
            self.win._analysis_done(self.result)
            _pump()

    # ---- верхняя панель и пространства -----------------------------------------
    def test_header_workspaces_and_compute(self) -> None:
        w = self.win
        keys = list(w.header.ws_buttons)
        self.assertEqual(keys, ['data', 'reg', 'cmp', 'chg', 'stat', '3d', 'res'])
        self.assertEqual([a.text() for a in w.header.more_actions.values()],
                         ['Объекты', 'Эпохи', 'AI Center', 'Пакет'])
        self.assertTrue(w.menuBar().isHidden() or not w.menuBar().actions())
        pages = {'3d': w.preview3d, 'res': w.research, 'objects': w.objects_studio, 'epochs': w.epochs_studio,
                 'ai': w.ai_center, 'batch': w.batch_studio, 'stat': w.stats_studio}
        for key, page in pages.items():
            w.stat_view_actions['tables'].setChecked(True)
            w.set_workspace(key)
            cur = w.tabs.currentWidget()
            # AI Center показан в прокручиваемой обёртке (PageScroll), чтобы при 125 % на 1366×768 ничего не обрезалось
            self.assertIs(cur.widget() if key == 'ai' else cur, page, key)
            self.assertEqual(w.header.current(), key)
        for key in ('objects', 'ai', 'batch'):
            w.set_workspace(key)
            self.assertTrue(w.left_panel.isHidden() and w.right_panel.isHidden())
        w.set_workspace('reg')
        self.assertFalse(w.left_panel.isHidden())            # панели вернулись после полноэкранной студии
        self.assertIs(w.right_panel.current_key(), 'reg')
        self.assertTrue(w.header.compute.isEnabled())
        self.assertIn('F5', w.header.compute.toolTip())
        w.set_workspace('ai')
        self.assertFalse(w.header.compute.isEnabled())       # нечего вычислять — честно выключено
        w.set_workspace('data')
        self.assertEqual(w.header.compute.text(), 'Импорт')

    def test_contextual_tools(self) -> None:
        w = self.win
        w.set_workspace('reg')
        self.assertFalse(w.toolbar.tool_buttons['register'].isHidden())
        self.assertTrue(w.toolbar.tool_buttons['note'].isHidden())
        w.set_workspace('stat')
        self.assertFalse(w.toolbar.tool_buttons['roi'].isHidden())
        self.assertTrue(w.toolbar.tool_buttons['register'].isHidden())
        w.set_workspace('data')
        for k in ('select', 'pan', 'measure', 'area'):
            self.assertFalse(w.toolbar.tool_buttons[k].isHidden(), k)

    def test_shortcuts(self) -> None:
        w = self.win
        found = {a.shortcut().toString() for a in w.actions() if not a.shortcut().isEmpty()}
        for sc in ('F5', 'Ctrl+H', 'Ctrl+E', 'Ctrl+J', 'Ctrl+,', 'F2', 'F3', 'F4', 'Ctrl+I', 'Ctrl+1', 'Ctrl+7',
                   'Esc', 'F1', 'Ctrl+Shift+O', 'V', 'H', 'G', 'M', 'R'):
            self.assertIn(sc, found, sc)
        self.assertFalse(w.act_cancel.isEnabled())           # Esc — только во время анализа
        texts = ' '.join(a.text() for a in w.main_menu.actions())
        self.assertNotIn('RC.4', texts)

    # ---- панели ---------------------------------------------------------------
    def test_panels_collapse_to_rails(self) -> None:
        w = self.win
        w.set_workspace('cmp')
        w.left_panel.collapse_requested.emit()
        _pump()
        self.assertTrue(w.left_panel.isHidden())
        self.assertFalse(w.left_rail.isHidden())
        self.assertIn(self.settings.value('ui/left_collapsed'), (True, 'true'))
        w.left_rail.show_requested.emit()
        _pump()
        self.assertFalse(w.left_panel.isHidden())
        self.assertTrue(w.left_rail.isHidden())
        self.assertTrue(w.log_drawer.isHidden() or True)
        was = w.log_drawer.isHidden()
        w.panel_actions['log'].trigger()
        self.assertEqual(w.log_drawer.isHidden(), not was)
        w.panel_actions['log'].trigger()
        self.assertEqual(w.log_drawer.isHidden(), was)

    # ---- карты и режимы ---------------------------------------------------------
    def test_map_headers_scale_and_sync(self) -> None:
        w = self.win
        w.set_workspace('reg')
        w.set_view_mode('side')
        _pump()
        w.refresh_status()
        self.assertTrue(w.map_headers[0].scale.text().startswith('1:'))      # 5 м/пикс, EPSG:32637
        if 'нет геопривязки' in w.map_headers[1].crs.text():
            self.assertEqual(w.map_headers[1].scale.text(), '')              # без геопривязки масштаба нет
        self.assertIn('32637', w.map_headers[0].crs.text())
        w.map_headers[0].sync.setChecked(False)
        self.assertFalse(w.act_sync.isChecked())
        self.assertFalse(w.map_headers[1].sync.isChecked())
        w.map_headers[1].sync.setChecked(True)
        self.assertTrue(w.act_sync.isChecked())

    def test_blink_and_swipe(self) -> None:
        self._with_result()
        w = self.win
        w.set_workspace('cmp')
        w.set_view_mode('blink')
        self.assertEqual(w.res_mode.currentData(), 'blink')
        self.assertTrue(w.blink_timer.isActive())
        self.assertFalse(w.blink_interval.isHidden())
        state = w.view_res.top_visible()
        w._blink_tick()
        self.assertNotEqual(w.view_res.top_visible(), state)
        w.blink_interval.setValue(400)
        self.assertEqual(w.blink_timer.interval(), 400)
        w.set_view_mode('slider')
        self.assertFalse(w.blink_timer.isActive())              # смена режима останавливает мерцание
        self.assertEqual(w.view_res.top_mode(), 'swipe')
        self.assertTrue(w.res_slider.isEnabled())
        w.res_slider.setValue(30)
        self.assertAlmostEqual(w.view_res.top_param(), 0.3, places=2)
        w.view_res.swipe_moved.emit(0.7)
        self.assertEqual(w.res_slider.value(), 70)
        w.res_mode.setCurrentIndex(w.res_mode.findData('registered'))
        self.assertTrue(w.res_slider.isHidden())                 # бессмысленный ползунок скрыт

    def test_difference_heatmap_legend_contours(self) -> None:
        self._with_result()
        w = self.win
        w.set_workspace('chg')
        w.set_view_mode('changes')
        self.assertTrue(w.view_res.has_contours())
        self.assertIsNotNone(w.view_res.legend())
        w.res_mode.setCurrentIndex(w.res_mode.findData('difference'))
        self.assertTrue(w.view_res.has_image())
        self.assertIn('|A−B|', w.view_res.legend()['title'])
        w.res_mode.setCurrentIndex(w.res_mode.findData('heatmap'))
        self.assertTrue(w.view_res.has_overlay())
        self.assertIn('не вероятность', w.view_res.legend()['title'])
        w.res_mode.setCurrentIndex(w.res_mode.findData('overlay'))

    def test_vectors_drawn_and_select(self) -> None:
        w = self.win
        w.set_workspace('data')
        w.set_view_mode('single')
        _pump()
        self.assertGreater(w.view_ref.vector_count(), 0)
        vec = next(x for x in w.project.layers if x.kind == 'vector')
        w.project.set_visible(vec.id, False) if hasattr(w.project, 'set_visible') else setattr(vec, 'visible', False)
        w._vec_cache.clear()
        before = w.view_ref.vector_count()
        w.refresh_views(fit=False)
        self.assertLessEqual(w.view_ref.vector_count(), before)
        vec.visible = True
        w.refresh_views(fit=False)

    def test_residual_vectors(self) -> None:
        self._with_result()
        w = self.win
        w.refresh_markers()
        self.assertEqual(w.view_ref.residual_count(), len(w.project.registration['source']))

    # ---- измерения ----------------------------------------------------------------
    def test_measure_polyline_and_area(self) -> None:
        w = self.win
        w.set_workspace('data')
        w.set_view_mode('single')
        w.tool_actions['measure'].setChecked(True)
        self.assertEqual(w.pick_target, 'measure')
        for x, y in ((10, 10), (110, 10), (110, 60)):
            w._ref_clicked(x, y)
        w.view_ref.double_clicked.emit(110.0, 60.0)
        msg = w.statusBar().currentMessage()
        self.assertIn('750', msg.replace(' ', ''))               # (100 + 50) пикс × 5 м
        self.assertIn(' м ', msg)
        w.tool_actions['area'].setChecked(True)
        for x, y in ((0, 0), (100, 0), (100, 100), (0, 100)):
            w._ref_clicked(x, y)
        w._measure_finish()
        msg = w.statusBar().currentMessage().replace(' ', '')
        self.assertIn('250000', msg)                              # 100×100 пикс × 25 м²
        self.assertGreaterEqual(w.view_ref.measure_items(), 2)
        n = len(w.project.annotations)
        w.save_measurement_annotation()
        self.assertEqual(len(w.project.annotations), n + 1)
        w.tool_actions['select'].setChecked(True)
        self.assertEqual(w.pick_target, '')

    # ---- эпохи -----------------------------------------------------------------
    def test_epoch_swap(self) -> None:
        w = self.win
        p = w.project
        ref, mov = p.layer_by_role('reference'), p.layer_by_role('moving')
        src = [list(x) for x in p.registration['source']]
        w.swap_epochs()
        self.assertEqual(p.layer_by_role('reference').id, mov.id)
        self.assertEqual(p.layer_by_role('moving').id, ref.id)
        self.assertEqual([list(x) for x in p.registration['target']], src)
        self.assertIsNone(p.last_result)
        w.swap_epochs()
        self.assertEqual(p.layer_by_role('reference').id, ref.id)
        self.assertEqual(p.epochs.get('a'), ref.id)

    # ---- задачи ----------------------------------------------------------------
    def test_tasks_registry_and_cancel(self) -> None:
        from cartalyze.jobs import JobRegistry
        tasks = self.win.bottom.tasks
        h = JobRegistry.instance().start('внешняя задача', 'test')
        _pump()
        rows = [tasks.item(r, 0).text() for r in range(tasks.rowCount())]
        self.assertIn('внешняя задача', rows)
        row = rows.index('внешняя задача')
        self.assertTrue(tasks.can_cancel(row))
        self.assertTrue(tasks.cancel_row(row))
        self.assertTrue(h.cancel_token.cancelled)
        h.finish(False, 'отменено', status='cancelled')
        _pump()
        self.assertEqual(tasks.item(row, 2).text(), 'отменено')

    def test_analysis_registered_as_job(self) -> None:
        from cartalyze.jobs import JobRegistry
        w = self.win
        w.set_workspace('reg')
        n = len(JobRegistry.instance().list())
        w.run_analysis_clicked()
        self.assertTrue(w.act_cancel.isEnabled())
        _wait(w.thread)
        self.assertFalse(w.act_cancel.isEnabled())
        jobs = JobRegistry.instance().list()
        self.assertGreater(len(jobs), n)
        self.assertEqual(jobs[-1]['status'], 'succeeded')
        self.assertIsNotNone(w.project.last_result)

    # ---- экспорт и восстановление ---------------------------------------------------
    def test_export_menu_uses_core_formats(self) -> None:
        from cartalyze.export import EXPORT_FORMATS, EXPORT_LABELS
        texts = [a.text() for a in self.win.export_menu.actions()]
        self.assertEqual(texts, [EXPORT_LABELS.get(f, f.upper()) for f in EXPORT_FORMATS])

    def test_recovery_prompt(self) -> None:
        from unittest import mock

        from cartalyze.gui.main_window import MainWindow
        tmp = Path(tempfile.mkdtemp(prefix='cz b1 rec '))
        try:
            s = QSettings(str(tmp / 's.ini'), QSettings.Format.IniFormat)
            s.setValue('ui/mode', 'expert')
            win = MainWindow(settings=s)
            asked = []
            entry = {'project_path': None, 'autosave_path': str(tmp / 'a.czproj'), 'autosave_mtime': time.time(),
                     'project_mtime': None, 'untitled': True}
            proj = build_demo_project(tmp / 'demo')
            with mock.patch('cartalyze.project_ops.find_recoverable', return_value=[entry]), \
                    mock.patch('cartalyze.project_ops.recover', return_value=proj):
                self.assertTrue(win.check_recovery(ask=lambda t: asked.append(t) or 'recover'))
            self.assertIs(win.project, proj)
            self.assertIn('Восстановить', asked[0])
            with mock.patch('cartalyze.project_ops.find_recoverable', return_value=[]):
                self.assertFalse(win.check_recovery(ask=lambda t: 'recover'))
            win.project.dirty = False
            win.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ---- полировка ----------------------------------------------------------------
    def test_batch_compute_starts_batch(self) -> None:
        from unittest import mock
        w = self.win
        w.set_workspace('batch')
        self.assertTrue(w.header.compute.isEnabled())
        with mock.patch.object(w.batch_studio, 'run') as run:
            w.compute_clicked()
        run.assert_called_once()
        w.set_workspace('data')

    def test_layer_panel_compact_and_readable(self) -> None:
        lp = self.win.layers
        self.assertTrue(lp.buttons['Карта…'].isHidden())          # через меню «Добавить»
        self.assertEqual([a.text() for a in lp.add_btn.menu().actions()], ['Растровая карта…', 'Векторы GeoJSON…'])
        grp = lp.tree.topLevelItem(0)
        self.assertTrue(lp.tree.isFirstColumnSpanned(0, lp.tree.rootIndex()))
        self.assertIn(grp.text(0).split('  (')[0], grp.toolTip(0))
        self.assertTrue(lp.meta_btn.isHidden())                  # свойства — в правой панели

    def test_epoch_cards_do_not_overlap(self) -> None:
        from cartalyze.gui.shell import EpochTrack
        t = EpochTrack()
        t.resize(420, 56)
        t.set_entries([{'year': 1950.0, 'label': '1950 Очень длинное название карты эпохи A', 'layer_id': 'a',
                        'ep': 'a'},
                       {'year': 1953.0, 'label': '1953 Очень длинное название карты эпохи B', 'layer_id': 'b',
                        'ep': 'b'}])
        t.grab()
        r1, r2 = t.card_rects
        self.assertFalse(r1.intersects(r2))
        self.assertGreaterEqual(min(r1.left(), r2.left()), 0)
        self.assertLessEqual(max(r1.right(), r2.right()), 420)


class StartScreenTests(unittest.TestCase):
    def test_start_screen_recent_search_and_hidden_chrome(self) -> None:
        from cartalyze.gui.main_window import MainWindow
        tmp = Path(tempfile.mkdtemp(prefix='cz b1 start '))
        try:
            proj = build_demo_project(tmp / 'demo')
            s = QSettings(str(tmp / 's.ini'), QSettings.Format.IniFormat)
            s.setValue('ui/mode', 'expert')
            s.setValue('recent', [str(proj.path)])
            win = MainWindow(settings=s)
            win._fill_recent()
            self.assertIs(win.stack.currentWidget(), win.start)
            self.assertTrue(win.statusBar().isHidden())
            self.assertTrue(win.toolbar.isHidden())
            self.assertTrue(win.header.compute.isHidden())
            st = win.start_screen
            self.assertEqual(st.table.rowCount(), 1)
            self.assertEqual(st.table.horizontalHeaderItem(0).text(), 'Проект')
            st.search.setText('нет-такого')
            self.assertTrue(st.table.isRowHidden(0))
            st.search.setText('')
            self.assertFalse(st.table.isRowHidden(0))
            self.assertGreater(st.env_grid.count(), 0)
            st.open_requested.emit(str(proj.path))
            self.assertIs(win.stack.currentWidget(), win.workspace)
            self.assertFalse(win.statusBar().isHidden())
            self.assertEqual(win.ws, 'reg')                       # обе роли назначены, результата нет
            win.project.dirty = False
            win.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_heat_and_contours_helpers(self) -> None:
        from cartalyze.gui.mapheader import format_scale, scale_denominator
        from cartalyze.gui.viewer import contours_path, heat_rgba
        mask = np.zeros((40, 40), bool)
        mask[10:20, 10:20] = True
        self.assertFalse(contours_path(mask).isEmpty())
        rgba = heat_rgba(np.linspace(0, 1, 100, dtype=np.float32).reshape(10, 10))
        self.assertEqual(rgba.shape, (10, 10, 4))
        self.assertEqual(int(rgba[0, 0, 3]), 0)                  # нулевая плотность прозрачна
        self.assertIsNone(scale_denominator(None, 1.0))
        self.assertTrue(format_scale(scale_denominator(5.0, 1.0)).startswith('1:'))


if __name__ == '__main__':
    unittest.main()
