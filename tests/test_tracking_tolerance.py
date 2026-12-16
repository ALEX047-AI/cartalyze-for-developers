"""Независимая проверка CT-23: допуск регистрации не должен превращать неизменный тонкий объект в geometry_changed."""
import unittest

from shapely import affinity
from shapely.geometry import box, mapping

from cartalyze.tracking import track_objects


def _ep(eid, date, objs):
    return {'id': eid, 'date': date, 'crs': None,
            'objects': [{'id': i, 'class': c, 'geometry': mapping(g)} for i, c, g in objs]}


class ThinObjectToleranceTests(unittest.TestCase):
    def test_unchanged_thin_road_with_subpixel_jitter(self):
        road = affinity.rotate(box(0, 0, 70, 6), 33, origin='centroid')
        res = track_objects([_ep('A', '1950', [('r', 'road', road)]),
                             _ep('B', '1975', [('r2', 'road', affinity.translate(road, 0.25, -0.2))])])
        ev = res['pairs'][0]['events']
        self.assertEqual([e['type'] for e in ev], ['unchanged'])
        self.assertGreater(ev[0]['confidence'], 0.8)

    def test_reshaped_building_is_geometry_changed(self):
        b = box(0, 0, 40, 20)                       # та же площадь, другая форма (IoU 0.33)
        res = track_objects([_ep('A', '1950', [('h', 'building', b)]),
                             _ep('B', '1975', [('h2', 'building', box(10, -10, 30, 30))])])
        self.assertEqual([e['type'] for e in res['pairs'][0]['events']], ['geometry_changed'])


if __name__ == '__main__':
    unittest.main()
