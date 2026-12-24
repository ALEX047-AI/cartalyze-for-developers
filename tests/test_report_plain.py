"""Понятный отчёт 2.1: сводка простым языком, форматы чисел и самодостаточный HTML."""
import tempfile
import unittest
from pathlib import Path

import numpy as np

from cartalyze.analysis import AnalysisParams, run_analysis
from cartalyze.geo import GeoRef
from cartalyze.report import alignment_quality, fmt_area, fmt_pct, plain_summary, save_report


def _result(change=True):
    rng = np.random.default_rng(5)
    ref = (rng.random((80, 90, 3)) * 50 + 100).astype(np.uint8)
    mov = ref.copy()
    if change:
        mov[10:30, 20:45] = 250
    geo = GeoRef((2.0, 0.0, 500000.0, 0.0, -2.0, 6000000.0), 'EPSG:32637')
    return ref, run_analysis(ref, mov, AnalysisParams(registration='georef'), reference_geo=geo, moving_geo=geo)


class FormatTests(unittest.TestCase):
    def test_area_units(self):
        self.assertEqual(fmt_area(None), '—')
        self.assertEqual(fmt_area(950), '950 м²')
        self.assertEqual(fmt_area(25_000), '2,50 га')
        self.assertEqual(fmt_area(3_400_000), '3,40 км²')

    def test_percent(self):
        self.assertEqual(fmt_pct(None), '—')
        self.assertEqual(fmt_pct(0.123), '12,3 %')
        self.assertEqual(fmt_pct(0.0004), '0,04 %')


class SummaryTests(unittest.TestCase):
    def test_summary_counts_come_from_result(self):
        _ref, res = _result()
        s = plain_summary(res)
        self.assertEqual(s['regions'], res.statistics['regions'])
        self.assertEqual(s['regions'], 1)
        self.assertAlmostEqual(res.statistics['changed_area_m2'], 20 * 25 * 4.0)
        self.assertEqual(s['area_text'], '2 000 м²')
        self.assertIn('1 область', s['headline'])
        self.assertEqual(s['quality_level'], 'unknown')        # по координатам — RMSE не оцениваем

    def test_specks_below_min_area_counted_like_expert_panel(self):
        """2.1: простой режим считал 102 области, список режима эксперта — 34 (без пятен меньше min_area)."""
        import dataclasses

        import numpy as np

        from cartalyze.objects import change_regions
        _ref, res = _result()
        mask = np.array(res.changes, dtype=bool)
        mask[2, 2] = mask[5, 40] = True                          # два пятна по 1 пикселю
        from cartalyze.analysis import find_regions
        regs = find_regions(mask, res.georef)
        stats = {**res.statistics, 'regions': regs.total, 'regions_truncated': False}
        r = dataclasses.replace(res, changes=mask, regions=list(regs), statistics=stats)
        s = plain_summary(r)
        expert = change_regions(mask, r.georef, min_pixels=r.params.min_area)
        self.assertEqual(regs.total, 3)
        self.assertEqual(s['regions'], len(expert))
        self.assertEqual(s['regions'], 1)
        self.assertTrue(any('мелких пятна' in t for t in s['tips']), s['tips'])

    def test_no_change(self):
        _ref, res = _result(change=False)
        s = plain_summary(res)
        self.assertEqual(s['headline'], 'Изменений не найдено.')

    def test_quality_levels_by_rmse(self):
        _ref, res = _result()
        import dataclasses
        for rmse, level in ((0.8, 'good'), (2.5, 'fair'), (7.0, 'poor')):
            r = dataclasses.replace(res, params=dataclasses.replace(res.params, registration='manual'),
                                    fit_rmse_px=rmse, validation_rmse_px=None)
            self.assertEqual(alignment_quality(r)[0], level)


class HtmlTests(unittest.TestCase):
    def test_report_written_and_verified(self):
        ref, res = _result()
        with tempfile.TemporaryDirectory() as d:
            p = save_report(Path(d) / 'r.html', res, ref, names=('Лист 1', 'Лист 2'), years=('1975', '2000'))
            text = p.read_text(encoding='utf-8')
        self.assertEqual(text.count('data:image/png;base64,'), 4)
        self.assertIn('Карта A · 1975 — Лист 1', text)
        self.assertIn('по координатам', text)
        self.assertIn(res.metadata['changes_sha256'], text)


if __name__ == '__main__':
    unittest.main()
