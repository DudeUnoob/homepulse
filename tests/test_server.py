import http.client
import json
import threading
import unittest
from unittest.mock import patch

from sysmon.__main__ import Monitor
from sysmon.collect import Fast
from sysmon.server import server


class Routes(unittest.TestCase):
    def setUp(self):
        self.app = Monitor({'notifications': False}, ':memory:')
        self.addCleanup(self.app.store.db.close)
        self.app.publish('sample', Fast()())
        listener = server(self.app, 0)
        self.addCleanup(listener.server_close)
        threading.Thread(target=listener.serve_forever, args=(.01,), daemon=True).start()
        self.addCleanup(listener.shutdown)
        self.conn = http.client.HTTPConnection(*listener.server_address, timeout=2)
        self.addCleanup(self.conn.close)

    def test_live_history(self):
        self.conn.request('GET', '/api/history?range=1h')
        response = self.conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.load(response)[0]['ts'], self.app.sample['ts'])

    def test_previous_history_shifts_only_the_preceding_window(self):
        db = self.app.store.db
        now = 3 * 86400
        for name, seconds in [('1h',3600), ('24h',86400)]:
            with self.subTest(name=name), patch('sysmon.store.time.time', return_value=now):
                db.execute('DELETE FROM minutes')
                db.executemany('INSERT INTO minutes(ts,cpu_avg) VALUES (?,?)',
                    [(now-offset,offset) for offset in (2*seconds+60,2*seconds,seconds+60,seconds,60)])
                self.conn.request('GET', f'/api/history?range={name}&period=previous')
                response = self.conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual([(p['ts'],p['cpu_avg']) for p in json.load(response)],
                                 [(now-seconds,2*seconds),(now-60,seconds+60)])

    def test_font_cache(self):
        self.conn.request('GET', '/fonts/geist.woff2')
        response = self.conn.getresponse()
        self.assertEqual(response.getheader('Content-Type'), 'font/woff2')
        self.assertIn('max-age=31536000', response.getheader('Cache-Control'))
        self.assertTrue(response.read().startswith(b'wOF2'))

    def test_home_screen_assets(self):
        for path, mime, magic in [('/icons/apple-touch-icon.png','image/png',b'\x89PNG'),
                                  ('/icons/favicon.svg','image/svg+xml; charset=utf-8',b'<svg'),
                                  ('/manifest.webmanifest','application/manifest+json; charset=utf-8',b'{')]:
            self.conn.request('GET', path)
            response = self.conn.getresponse()
            self.assertEqual((response.status, response.getheader('Content-Type')), (200, mime))
            self.assertTrue(response.read().startswith(magic))
        self.conn.request('GET', '/icons/../sysmon/server.py')
        response = self.conn.getresponse(); response.read()
        self.assertEqual(response.status, 404)

    def test_off_requires_header(self):
        with patch('sysmon.server.subprocess.run') as run:
            self.conn.request('POST', '/api/off')
            self.assertEqual(self.conn.getresponse().status, 403)
            run.assert_not_called()

    def test_no_remote_start(self):
        self.conn.request('POST', '/api/on')
        self.assertEqual(self.conn.getresponse().status, 404)
