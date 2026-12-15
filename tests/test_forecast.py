"""CT-20: прогноз по временному ряду — хронологическое разделение, сравнение с naive, отказ."""
import unittest

import numpy as np

from cartalyze.forecast import ForecastRefusal, forecast_series


class ForecastTests(unittest.TestCase):
    def test_trend_beats_naive_on_future_holdout(self):
        years = list(range(1950, 2010, 5))                       # 12 эпох
        rng = np.random.default_rng(3)
        values = [2.0 * (y - 1950) + 10 + rng.normal(0, 1) for y in years]
        r = forecast_series([str(y) for y in years], values, horizon=2, holdout=3)
        self.assertEqual(r['mode'], 'experimental')
        self.assertEqual(r['split'], {'train': 9, 'holdout': 3, 'train_until': 1990.0, 'holdout_from': 1995.0})
        self.assertLess(r['models']['linear']['mae'], r['models']['naive']['mae'])
        self.assertEqual(r['model'], 'linear')
        self.assertAlmostEqual(r['forecast'][0]['t'], 2010.0)
        self.assertAlmostEqual(r['forecast'][0]['value'], 130, delta=5)
        self.assertLess(r['forecast'][0]['low'], r['forecast'][0]['value'])
        self.assertTrue(any('причинность' in w for w in r['warnings']))

    def test_no_leakage_unsorted_input(self):
        years = [2000, 1990, 1980, 2010, 1970]
        r = forecast_series(years, [5, 4, 3, 6, 2], holdout=1)
        self.assertEqual(r['split']['holdout_from'], 2010.0)

    def test_flat_series_prefers_naive(self):
        r = forecast_series([1, 2, 3, 4, 5, 6], [7, 7, 7, 7, 7, 7], holdout=2)
        self.assertEqual(r['model'], 'naive')

    def test_refusals(self):
        with self.assertRaises(ForecastRefusal) as cm:
            forecast_series(['1950', '1970', '1990'], [1, 2, 3])
        self.assertIn('Недостаточно эпох', cm.exception.reason)
        with self.assertRaises(ForecastRefusal):
            forecast_series(['1950', '1950', '1970', '1990'], [1, 2, 3, 4])
        with self.assertRaises(ForecastRefusal):
            forecast_series(['1950', 'потом', '1970', '1990'], [1, 2, 3, 4])
        with self.assertRaises(ForecastRefusal):
            forecast_series([1, 2, 3, 4], [1, float('nan'), 3, 4])
        with self.assertRaises(ForecastRefusal):
            forecast_series([1, 2, 3, 4], [1, 2, 3, 4], holdout=2)


if __name__ == '__main__':
    unittest.main()
