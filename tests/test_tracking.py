"""Три эпохи с известными событиями (CT-23, ядро tracking): появление, исчезновение, рост, split, merge,
неоднозначность и ручное подтверждение."""
import unittest

from cartalyze.tracking import compare_interval, confirm_link, dynamics_table, event_summary, track_objects


def box(x, y, w, h):
    return {'type': 'Polygon', 'coordinates': [[[x, y], [x + w, y], [x + w, y + h], [x, y + h], [x, y]]]}


def o(i, cls, g):
    return {'id': i, 'class': cls, 'geometry': g}


E1 = {'id': 'e1', 'date': '1950', 'crs': None, 'objects': [
    o('a', 'building', box(0, 0, 10, 10)),        # растёт в e2
    o('b', 'building', box(50, 0, 10, 10)),       # исчезает в e2
    o('c', 'forest', box(0, 50, 40, 20)),         # делится в e2
    o('d', 'water', box(100, 100, 10, 10)),       # без изменений
]}
E2 = {'id': 'e2', 'date': '1970-06', 'crs': None, 'objects': [
    o('a2', 'building', box(0, 0, 14, 14)),
    o('c1', 'forest', box(0, 50, 18, 20)), o('c2', 'forest', box(22, 50, 18, 20)),
    o('d2', 'water', box(100, 100, 10, 10)),
    o('n', 'building', box(80, 80, 6, 6)),        # появляется
]}
E3 = {'id': 'e3', 'date': '1990', 'crs': None, 'objects': [
    o('a3', 'building', box(0, 0, 14, 14)),
    o('c3', 'forest', box(0, 50, 40, 20)),        # слияние c1+c2
    o('d3', 'water', box(100, 100, 10, 10)),
    o('n3', 'building', box(84, 80, 6, 6)), o('n4', 'building', box(78, 80, 6, 6)),  # неоднозначно
]}


def types(pair):
    return sorted(e['type'] for e in pair['events'])


class TrackingTests(unittest.TestCase):
    def test_three_epochs_known_events(self):
        r = track_objects([E3, E1, E2], registration_tolerance_px=0.0, max_distance=8)   # порядок по дате
        self.assertEqual([e['id'] for e in r['epochs']], ['e1', 'e2', 'e3'])
        p1, p2 = r['pairs']
        self.assertEqual(types(p1), ['appeared', 'area_changed', 'disappeared', 'split', 'unchanged'])
        split = next(e for e in p1['events'] if e['type'] == 'split')
        self.assertEqual((split['a'], split['b']), (['c'], ['c1', 'c2']))
        self.assertIn('merge', types(p2))
        merge = next(e for e in p2['events'] if e['type'] == 'merge')
        self.assertEqual(merge['a'], ['c1', 'c2'])
        amb = next(e for e in p2['events'] if e['type'] == 'ambiguous')
        self.assertEqual((amb['a'], amb['b']), (['n'], ['n3', 'n4']))
        self.assertFalse(any(link['a'] == 'n' for link in p2['links']))   # не принуждаем

    def test_manual_confirmation(self):
        r = track_objects([E1, E2, E3], registration_tolerance_px=0.0, max_distance=8)
        r2 = confirm_link(r, 1, 'n', 'n4')
        p = r2['pairs'][1]
        self.assertTrue(any(lk == {'a': 'n', 'b': 'n4', 'confidence': 1.0, 'manual': True} for lk in p['links']))
        self.assertIn('appeared', types(p))       # n3 остаётся «появившимся»
        self.assertIn('ambiguous', types(r['pairs'][1]))   # исходный результат не изменён
        with self.assertRaises(ValueError):
            confirm_link(r, 0, 'a', 'zzz')

    def test_interval_and_dynamics(self):
        r = compare_interval([E1, E2, E3], 'e1', 'e3', registration_tolerance_px=0.0, max_distance=8)
        self.assertEqual(len(r['pairs']), 1)
        self.assertIn('unchanged', types(r['pairs'][0]))
        rows = dynamics_table([E1, E2, E3])
        forest = [x for x in rows if x['class'] == 'forest']
        self.assertEqual([x['count'] for x in forest], [1, 2, 1])
        self.assertEqual(event_summary(r)[0]['a'], 'e1')

    def test_registration_tolerance(self):
        a = {'id': 'x', 'date': '2000', 'crs': None, 'objects': [o('p', 'building', box(0, 0, 4, 4))]}
        b = {'id': 'y', 'date': '2001', 'crs': None, 'objects': [o('q', 'building', box(3, 0, 4, 4))]}
        r0 = track_objects([a, b], registration_tolerance_px=0.0, max_distance=0.0)
        self.assertEqual(types(r0['pairs'][0]), ['appeared', 'disappeared'])
        r1 = track_objects([a, b], registration_tolerance_px=3.0, max_distance=0.0)
        self.assertNotIn('appeared', types(r1['pairs'][0]))

    def test_validation(self):
        with self.assertRaises(ValueError):
            track_objects([E1])
        bad = dict(E2, crs='EPSG:3857')
        with self.assertRaises(ValueError):
            track_objects([E1, bad])
        with self.assertRaises(ValueError):
            track_objects([E1, dict(E2, date='когда-то')])


if __name__ == '__main__':
    unittest.main()
