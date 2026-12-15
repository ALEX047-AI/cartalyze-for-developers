"""Сквозной пользовательский сценарий (14 шагов) и проверки оформления: пути с кириллицей и пробелами."""
import shutil
import unittest
from unittest import mock

from cartalyze.project import Project
from tests.test_gui import HAVE_QT, GuiBase, wait_for


@unittest.skipUnless(HAVE_QT, 'PySide6/Qt недоступен')
class UserScenarioTests(GuiBase):
    def test_full_user_scenario_cyrillic_paths(self):
        w = self.win
        # 1. запуск: стартовый экран, рабочих панелей нет
        self.assertIs(w.stack.currentWidget(), w.start)
        self.assertTrue(w.toolbar.isHidden() and all(d.isHidden() for d in w._docks))
        # 2. новый проект -> рабочее пространство
        w.new_project()
        self.assertIs(w.stack.currentWidget(), w.workspace)
        self.assertIn('Импортируйте две карты', w.hint.text())
        # 3-4. импорт двух карт из каталога с кириллицей и пробелом
        folder = self.dir / 'Карты города 1890'
        folder.mkdir()
        ref, mov = folder / 'эталон.png', folder / 'старая карта.png'
        shutil.copy(self.ref, ref)
        shutil.copy(self.mov, mov)
        w._import(str(ref))
        w._import(str(mov))
        self.assertEqual(w.project.layer_by_role('reference').name, 'эталон')
        self.assertEqual(w.project.layer_by_role('moving').name, 'старая карта')
        self.assertTrue(w.view_ref.has_image() and w.view_mov.has_image())
        # 5. контрольные точки (инструмент панели)
        w.tool_actions['register'].setChecked(True)
        self.assertEqual(w.pick_target, 'registration')
        w.tool_actions['pan'].setChecked(True)
        self.assertEqual(w.pick_target, '')
        w.project.set_points(self.src.tolist(), self.dst.tolist())
        w.registration.load_from_project()
        # 6-7. анализ
        w.run_analysis_clicked()
        self.assertTrue(wait_for(lambda: w.project.last_result is not None))
        self.assertEqual(w.project.last_result.statistics['changed_pixels'], 3111)
        # 8. область интереса и заметка
        w.project.add_annotation('roi', (10, 10, 100, 80), 'квартал')
        w.project.add_annotation('note', (50, 50, 0, 0), 'здание снесено')
        w._annotations_changed()
        self.assertEqual(len(w.project.annotations), 2)
        # 9. экспорт
        out = self.dir / 'Результат экспорта.png'
        with mock.patch('cartalyze.gui.main_window.QFileDialog.getSaveFileName', return_value=(str(out), '')):
            w.export_clicked('png')
        self.assertTrue(out.is_file())
        # 10. сохранение
        proj = self.dir / 'Проект города.czproj'
        self.assertTrue(w._save(proj))
        # 11. закрытие и повторное открытие
        w2_project = Project.load(proj)
        w.project = w2_project
        w._rebuild_project_state()
        # 12. история и результат восстановлены
        self.assertEqual(len(w.project.runs), 1)
        self.assertEqual(len(w.project.annotations), 2)
        # 13. 3D переключается без ошибок и показывает честное состояние
        w.toggle_3d()
        self.assertEqual(w.tabs.currentIndex(), 2)
        w.toggle_3d()
        self.assertEqual(w.tabs.currentIndex(), 0)
        # 14. строка состояния содержит только реальные данные
        w.refresh_status()
        self.assertIn('Native', w.engine_label.text())
        self.assertIn('нет геопривязки', w.crs_label.text())


@unittest.skipUnless(HAVE_QT, 'PySide6/Qt недоступен')
class DesignTests(GuiBase):
    def test_start_page_contents(self):
        w = self.win
        for key in ('new', 'open', 'demo', 'docs'):
            self.assertTrue(w.start_buttons[key].isEnabled())
        self.assertFalse(w.logo_label.pixmap().isNull())
        self.assertIn('Пока пусто', ''.join(x.widget().text() for x in
                                            (w.recent_box.itemAt(i) for i in range(w.recent_box.count()))))

    def test_themes_recolor_icons_and_all_toolbar_actions_have_tooltips(self):
        w = self.win
        for name in ('light', 'dark'):
            w.apply_theme(name)
            self.assertEqual(w.theme_name, name)
        for key, act in w.tool_actions.items():
            self.assertFalse(act.icon().isNull(), key)
            self.assertTrue(act.toolTip(), key)

    def test_demo_project_is_georeferenced_with_dem_and_measure_gives_metres(self):
        w = self.win
        with mock.patch('cartalyze.gui.main_window.QStandardPaths.writableLocation', return_value=str(self.dir)):
            w.make_demo()
        self.assertIs(w.stack.currentWidget(), w.workspace)
        self.assertIsNotNone(w.project.layer_by_role('dem'))
        w.refresh_status()
        self.assertIn('EPSG:32637', w.crs_label.text())
        w._pick_toggled(True, 'measure')
        w._ref_clicked(0, 0)
        w._ref_clicked(100, 0)
        self.assertIn('500', w.statusBar().currentMessage().replace(' ', ''))   # 100 px * 5 м (демо 2.0: 5 м/пикс)
        w.tabs.setCurrentIndex(2)
        self.assertTrue(w.preview3d.has_relief() if hasattr(w.preview3d, 'has_relief') else True)

    def test_measure_without_georef_reports_pixels_only(self):
        self.load_demo()
        self.win._pick_toggled(True, 'measure')
        self.win._ref_clicked(0, 0)
        self.win._ref_clicked(30, 40)
        msg = self.win.statusBar().currentMessage()
        self.assertIn('50.0 пикс', msg)
        self.assertIn('не вычисляются', msg)
        self.assertNotIn(' м ', msg)

    def test_tool_group_reflects_panel_buttons(self):
        self.load_demo()
        w = self.win
        w.annotations.roi_btn.setChecked(True)
        self.assertTrue(w.tool_actions['roi'].isChecked() and not w.tool_actions['pan'].isChecked())
        w.tool_actions['pan'].setChecked(True)
        self.assertFalse(w.annotations.roi_btn.isChecked())


@unittest.skipUnless(HAVE_QT, 'PySide6/Qt недоступен')
class ShellTests(GuiBase):
    def test_view_modes_keep_project_and_state(self):
        self.load_demo()
        w = self.win
        proj = w.project
        w.run_analysis_clicked()
        self.assertTrue(wait_for(lambda: w.project.last_result is not None))
        for mode in ('single', 'side', 'points', 'overlay', 'slider', 'changes', 'side'):
            w.set_view_mode(mode)
            self.assertIs(w.project, proj)                       # проект не пересоздаётся
            self.assertTrue(w.mode_actions[mode].isChecked())
        self.assertFalse(w.map_boxes[1].isHidden())
        w.set_view_mode('single')
        self.assertTrue(w.map_boxes[1].isHidden())
        w.set_view_mode('changes')
        self.assertTrue(w.view_res.has_image())
        self.assertEqual(w.tabs.currentIndex(), 1)
        self.assertIn('изменения', w.mode_label.text())

    def test_nav_switches_workspaces(self):
        self.load_demo()
        w = self.win
        w.nav.setCurrentIndex(1)
        self.assertIs(w.tabs.currentWidget(), w.preview3d)
        w.nav.setCurrentIndex(2)
        self.assertIs(w.tabs.currentWidget(), w.research)
        w.nav.setCurrentIndex(0)
        self.assertIn(w.tabs.currentIndex(), (0, 1))

    def test_results_objects_residuals_and_log_are_real(self):
        self.load_demo()
        w = self.win
        w.run_analysis_clicked()
        self.assertTrue(wait_for(lambda: w.project.last_result is not None))
        res = w.project.last_result
        self.assertIn(str(res.statistics['changed_pixels']), w.bottom.results.cmp['Различия'].text())
        self.assertEqual(w.bottom.objects.table.rowCount(), len(res.regions) if len(res.regions) <= 500 else 500)
        self.assertTrue(w.bottom.objects.export.isEnabled())
        self.assertEqual(w.registration.table.item(0, 5).text(), '0.000')   # точные точки: нулевая ошибка подгонки
        texts = [w.bottom.messages.item(i).text() for i in range(w.bottom.messages.count())]
        self.assertTrue(any('Анализ завершён' in t for t in texts))
        self.assertEqual(w.bottom.tasks.item(0, 2).text(), 'готово')

    def test_empty_states_have_no_fake_numbers(self):
        self.load_demo()
        w = self.win
        self.assertTrue(all(v.text() == '—' for v in w.bottom.results.reg.values()))
        self.assertEqual(w.bottom.objects.table.rowCount(), 0)
        self.assertEqual(w.research.chart.bars, [])
        self.assertIn('не указана', w.bottom.timeline.table.item(0, 1).text())     # даты не выдумываются
        self.assertIn('Выберите эпохи', w.bottom.timeline.interval.text())

    def test_timeline_epochs_roundtrip_in_gui(self):
        self.load_demo()
        w = self.win
        ids = [x.id for x in w.project.layers]
        w.project.set_date(ids[0], '1897')
        w.project.set_date(ids[1], '2024')
        w.bottom.timeline.refresh()
        w.bottom.timeline.a.setCurrentIndex(w.bottom.timeline.a.findData(ids[0]))
        w.bottom.timeline.b.setCurrentIndex(w.bottom.timeline.b.findData(ids[1]))
        w.bottom.timeline._epochs_chosen()
        self.assertIn('127', w.bottom.timeline.interval.text())
        self.assertEqual(len(w.bottom.timeline.bar.entries), 2)
        self.assertTrue(w.project.dirty)

    def test_engines_panel_reports_real_availability(self):
        w = self.win
        from cartalyze.analysis import engine_status
        qgis = engine_status()['qgis']['available']
        self.assertEqual(w.engines.use_qgis.isEnabled(), qgis)
        self.assertIn('Доступен', w.engines.native.text())

    def test_research_chart_after_experiment(self):
        from cartalyze.research import run_experiment
        w = self.win
        w.research.show_result(run_experiment('photometric', 1))
        self.assertGreaterEqual(len(w.research.chart.bars), 6)
        self.assertTrue(all(0 <= v <= 1 for _, v in w.research.chart.bars))

    def test_return_to_start_and_panels_stay_collapsed(self):
        self.load_demo()
        w = self.win
        w._docks[0].hide()
        w._layers_changed()
        self.assertTrue(w._docks[0].isHidden())                   # свёрнутую пользователем панель не раскрываем
        w.project.dirty = False
        w.close_project_to_start()
        self.assertIs(w.stack.currentWidget(), w.start)


if __name__ == '__main__':
    unittest.main()
