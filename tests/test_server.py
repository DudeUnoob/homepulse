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

    def test_off_requires_header(self):
        with patch('sysmon.server.subprocess.run') as run:
            self.conn.request('POST', '/api/off')
            self.assertEqual(self.conn.getresponse().status, 403)
            run.assert_not_called()

    def test_no_remote_start(self):
        self.conn.request('POST', '/api/on')
        self.assertEqual(self.conn.getresponse().status, 404)
