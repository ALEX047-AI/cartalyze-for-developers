"""Сетевые карты XYZ/WMS/WMTS на локальном тестовом сервере; отсутствие сети (ТЗ §18)."""
import socket
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np

from cartalyze.tiles import (
    PRESETS,
    TileClient,
    TileError,
    TileSource,
    build_url,
    lonlat_to_tile,
    tile_to_lonlat,
    tiles_for_bbox,
)


def _png(color):
    im = np.zeros((256, 256, 3), np.uint8)
    im[:] = color
    return cv2.imencode('.png', im)[1].tobytes()


class _Handler(BaseHTTPRequestHandler):
    hits = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        _Handler.hits.append(self.path)
        u = urllib.parse.urlsplit(self.path)
        if u.path.startswith('/xyz/'):
            z, x, y = (int(v.split('.')[0]) for v in u.path.split('/')[2:5])
            body = _png((x * 40 % 255, y * 40 % 255, z * 10))
        elif u.path == '/wms':
            q = dict(urllib.parse.parse_qsl(u.query))
            if q.get('REQUEST') != 'GetMap':
                self.send_error(400)
                return
            body = _png((0, 128, 255))
        elif u.path == '/redirect':
            self.send_response(302)
            self.send_header('Location', 'http://example.invalid/x.png')
            self.end_headers()
            return
        elif u.path == '/html':
            body = b'<html>not a tile</html>'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'image/png')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        cls.base = f'http://127.0.0.1:{cls.srv.server_address[1]}'
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def xyz(self, **kw):
        return TileSource('Тест XYZ', 'xyz', self.base + '/xyz/{z}/{x}/{y}.png', '© тест', 'CC0',
                          rate_limit_per_s=kw.pop('rate', 50), **kw)

    def test_tile_math(self):
        x, y = lonlat_to_tile(0, 0, 1)
        self.assertAlmostEqual(x, 1.0)
        self.assertAlmostEqual(y, 1.0)
        lon, lat = tile_to_lonlat(*lonlat_to_tile(37.6, 55.75, 10), 10)
        self.assertAlmostEqual(lon, 37.6, 6)
        self.assertAlmostEqual(lat, 55.75, 6)
        self.assertEqual(len(tiles_for_bbox(-1, -1, 1, 1, 1)), 4)

    def test_validation(self):
        with self.assertRaises(TileError):
            TileSource('a', 'xyz', 'ftp://x/{z}/{x}/{y}', 'a', 'b').validate()
        with self.assertRaises(TileError):
            TileSource('a', 'xyz', 'https://x/{z}/{x}/{y}', '', 'b').validate()
        with self.assertRaises(TileError):
            TileSource('a', 'xyz', 'https://x/{z}/{x}/{y}', 'a', 'b', paid=True).validate()
        PRESETS['osm'].validate()
        self.assertIn('OpenStreetMap', PRESETS['osm'].attribution)

    def test_wms_and_wmts_urls(self):
        w = TileSource('w', 'wms', self.base + '/wms', 'a', 'b', layer='L', crs='EPSG:4326')
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(build_url(w, 1, 0, 0)).query))
        self.assertEqual(q['VERSION'], '1.3.0')
        s, wl, n, e = (float(v) for v in q['BBOX'].split(','))
        self.assertAlmostEqual(wl, -180)      # порядок осей lat,lon
        self.assertAlmostEqual(s, 0, 6)
        t = TileSource('t', 'wmts', self.base + '/wmts', 'a', 'b', layer='L', tile_matrix_set='GoogleMapsCompatible')
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(build_url(t, 3, 2, 5)).query))
        self.assertEqual((q['TILEMATRIX'], q['TILEROW'], q['TILECOL']), ('3', '5', '2'))

    def test_xyz_mosaic_with_attribution(self):
        m = TileClient(self.xyz()).mosaic(-10, -10, 10, 10, 2)
        self.assertEqual(m['image'].shape, (512, 512, 3))
        self.assertEqual(m['metadata']['attribution'], '© тест')
        self.assertEqual(m['metadata']['license'], 'CC0')
        self.assertFalse(m['errors'])

    def test_wms_getmap(self):
        src = TileSource('w', 'wms', self.base + '/wms', 'a', 'b', layer='L', rate_limit_per_s=50)
        self.assertEqual(TileClient(src).tile(1, 0, 0)[0, 0].tolist(), [255, 128, 0])

    def test_cache_allowed_and_forbidden(self):
        with tempfile.TemporaryDirectory() as d:
            _Handler.hits.clear()
            c = TileClient(self.xyz(allowed_cache=True), cache_dir=Path(d))
            c.tile(3, 1, 1)
            c.tile(3, 1, 1)
            self.assertEqual(len(_Handler.hits), 1)
            self.assertEqual(c.stats['cache_hits'], 1)
            _Handler.hits.clear()
            c2 = TileClient(self.xyz(allowed_cache=False), cache_dir=Path(d) / 'no')
            c2.tile(3, 1, 1)
            c2.tile(3, 1, 1)
            self.assertEqual(len(_Handler.hits), 2)
            self.assertFalse((Path(d) / 'no').exists())

    def test_rate_limit(self):
        c = TileClient(self.xyz(rate=5))
        t0 = time.monotonic()
        for i in range(4):
            c.tile(3, i, 0)
        self.assertGreaterEqual(time.monotonic() - t0, 0.55)

    def test_offline_and_bad_responses(self):
        s = socket.socket()
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
        s.close()
        src = TileSource('off', 'xyz', f'http://127.0.0.1:{port}/{{z}}/{{x}}/{{y}}.png', 'a', 'b', timeout=2)
        with self.assertRaises(TileError) as cm:
            TileClient(src).mosaic(-1, -1, 1, 1, 1)
        self.assertEqual(cm.exception.kind, 'offline')
        bad = TileSource('h', 'xyz', self.base + '/html?z={z}&x={x}&y={y}', 'a', 'b', rate_limit_per_s=50)
        with self.assertRaises(TileError) as cm:
            TileClient(bad).tile(1, 0, 0)
        self.assertEqual(cm.exception.kind, 'decode')
        red = TileSource('r', 'xyz', self.base + '/redirect?z={z}&x={x}&y={y}', 'a', 'b', rate_limit_per_s=50)
        with self.assertRaises(TileError) as cm:
            TileClient(red).tile(1, 0, 0)
        self.assertEqual(cm.exception.kind, 'http')


if __name__ == '__main__':
    unittest.main()
