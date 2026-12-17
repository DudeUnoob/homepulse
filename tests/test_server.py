import http.client
import json
import threading
import unittest
from unittest.mock import patch

from homepulse.__main__ import Monitor
from homepulse.collect import Fast
from homepulse.server import server


class Routes(unittest.TestCase):
    def setUp(self):
        self.app = Monitor({'notifications': False,'allowed_hosts':['proxy.test']}, ':memory:')
        self.addCleanup(self.app.store.db.close)
        self.app.publish('sample', Fast()())
        with patch('homepulse.server.subprocess.check_output',return_value=b'{"Self":{"DNSName":"laptop.tail.net."}}'):
            listener = server(self.app, 0)
        self.listener = listener
        self.addCleanup(listener.server_close)
        threading.Thread(target=listener.serve_forever, args=(.01,), daemon=True).start()
        self.addCleanup(listener.shutdown)
        self.conn = http.client.HTTPConnection(*listener.server_address, timeout=2)
        self.addCleanup(self.conn.close)

    def test_sample_survives_evaluator_failure(self):
        import queue
        client = queue.Queue()
        self.app.clients.add(client)
        sample = Fast()()
        with patch.object(self.app.alerts,'evaluate',side_effect=RuntimeError()), self.assertRaises(RuntimeError):
            self.app.publish('sample',sample)
        self.assertIn(b'event: sample',client.get_nowait())
        self.assertEqual(self.app.store.ring[-1]['ts'],sample['ts'])
        self.assertEqual(self.app.store.batch[-1]['ts'],sample['ts'])

    def test_stale_collectors_pause_alerts(self):
        sample = Fast()()
        with patch('homepulse.__main__.time.monotonic') as clock:
            clock.return_value = 0
            self.app.publish('services',dict(failed_units={'user':['x']},watched=[]))
            self.app.publish('disks',[dict(mount='/',free=5,total=100)])
            self.app.publish('sample',sample)
            self.app.publish('disks',[dict(mount='/',free=50,total=100)])
            self.app.publish('sample',dict(sample,ts=sample['ts']+1))
            clock.return_value = 601
            self.app.publish('sample',dict(sample,ts=sample['ts']+601))
            self.conn.request('GET','/api/state')
            state = json.load(self.conn.getresponse())
            self.assertEqual(set(state['stale']),{'disks','services'})
            self.assertIn('failed_units',state['pending'])
            self.assertIn('disk_low:/',[a['id'] for a in state['alerts']])
            self.app.publish('disks',[])
            self.assertEqual(self.app.state()['stale'],['services'])

    def test_storage_error_throttle(self):
        with patch('homepulse.__main__.time.monotonic') as clock, self.assertLogs(level='ERROR'):
            for clock.return_value, message in [(0,'full'),(1,'locked'),(59,'full'),(60,'full')]:
                self.app.storage_error(OSError(message))
        self.assertEqual([e['message'] for e in self.app.errors],
                         ['Storage failure: '+s for s in ('full','locked','full')])

    def test_bounded_alert_retry(self):
        sample = Fast()()
        changes = [('alert_fire',dict(id=str(i),title='Test',detail=str(i),since=0)) for i in range(502)]
        with patch.object(self.app.alerts,'evaluate',return_value=changes), \
             patch.object(self.app.store,'alert',side_effect=OSError('full')), self.assertLogs() as logs:
            self.app.publish('sample',sample)
        self.assertEqual(len(self.app.unsaved),500)
        self.assertEqual(sum('drop' in text.lower() for text in logs.output),2)
        self.app.persist()
        self.assertEqual([e['id'] for e in self.app.store.open_alerts()],[str(i) for i in range(2,52)])

    def test_live_history(self):
        self.conn.request('GET', '/api/history?range=1h')
        response = self.conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.load(response)[0]['ts'], self.app.sample['ts'])

    def test_previous_history_shifts_only_the_preceding_window(self):
        db = self.app.store.db
        now = 3 * 86400
        for name, seconds in [('1h',3600), ('24h',86400)]:
            with self.subTest(name=name), patch('homepulse.store.time.time', return_value=now):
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
        self.conn.request('GET', '/icons/../homepulse/server.py')
        response = self.conn.getresponse(); response.read()
        self.assertEqual(response.status, 404)

    def test_off_requires_header(self):
        with patch('homepulse.server.subprocess.run') as run:
            self.conn.request('POST', '/api/off')
            self.assertEqual(self.conn.getresponse().status, 403)
            run.assert_not_called()

    def test_no_remote_start(self):
        self.conn.request('POST', '/api/on')
        self.assertEqual(self.conn.getresponse().status, 404)

    def test_allowed_hosts(self):
        for host in ('localhost','127.0.0.1:8787','Laptop.Tail.Net','laptop.tail.net:8443','proxy.test'):
            with self.subTest(host=host):
                self.conn.request('GET','/api/state',headers={'Host':host})
                response = self.conn.getresponse()
                response.read()
                self.assertEqual(response.status,200)

    @patch('homepulse.server.subprocess.run')
    def test_disallowed_hosts_never_stop_monitor(self, run):
        for method,path in [('GET','/api/state'),('GET','/'),('POST','/api/off')]:
            for host in ('evil.example','localhost@evil.example','localhost:80@evil.example','laptop.tail.net.evil',''):
                with self.subTest(method=method,host=host):
                    self.conn.request(method,path,headers={'Host':host,'X-Homepulse-Action':'off'})
                    response = self.conn.getresponse()
                    self.assertEqual((response.status,response.read()),(421,b''))
        run.assert_not_called()

    def test_allowed_post(self):
        called = threading.Event()
        with patch('homepulse.server.subprocess.run',side_effect=lambda *a,**kw: called.set()):
            self.conn.request('POST','/api/off',headers={'Host':'laptop.tail.net:8443','X-Homepulse-Action':'off'})
            response = self.conn.getresponse()
            response.read()
            self.assertEqual(response.status,202)
            self.assertTrue(called.wait(1))

    def test_tailnet_name_learned_after_late_tailscale_start(self):
        app = Monitor({'notifications': False}, ':memory:')
        self.addCleanup(app.store.db.close)
        app.publish('sample', Fast()())
        with patch('homepulse.server.subprocess.check_output',side_effect=FileNotFoundError()):
            listener = server(app, 0)
        self.addCleanup(listener.server_close)
        threading.Thread(target=listener.serve_forever, args=(.01,), daemon=True).start()
        self.addCleanup(listener.shutdown)
        conn = http.client.HTTPConnection(*listener.server_address, timeout=2)
        self.addCleanup(conn.close)
        def get():
            conn.request('GET','/api/state',headers={'Host':'late.tail.net'})
            response = conn.getresponse(); response.read()
            return response.status
        late = b'{"Self":{"DNSName":"late.tail.net."}}'
        with patch('homepulse.server.subprocess.check_output',return_value=late) as check:
            self.assertEqual(get(),421)
            check.assert_not_called()
            listener.hosts_checked -= 60
            self.assertEqual(get(),200)
            self.assertEqual(check.call_count,1)

    def test_tailnet_name_survives_failure_until_renamed(self):
        with patch('homepulse.server.subprocess.check_output',side_effect=[
                OSError(),b'{"Self":{"DNSName":""}}',b'{"Self":{"DNSName":"new.tail.net."}}']):
            for host in ['laptop.tail.net','laptop.tail.net','new.tail.net']:
                self.listener.refresh_hosts(force=True)
                self.conn.request('GET','/api/state',headers={'Host':host})
                response = self.conn.getresponse()
                response.read()
                self.assertEqual(response.status,200)
            self.assertNotIn('laptop.tail.net',self.listener.allowed_hosts)

    def test_tailnet_discovery_failure(self):
        import subprocess
        for error in (FileNotFoundError(),subprocess.TimeoutExpired('tailscale',3),ValueError()):
            with patch('homepulse.server.subprocess.check_output',side_effect=error):
                listener = server(self.app,0)
                self.addCleanup(listener.server_close)
                self.assertEqual(listener.allowed_hosts,{'localhost','127.0.0.1','proxy.test'})

    def test_oom_kills_since_boot(self):
        with patch('homepulse.__main__.oom_count',return_value=47):
            self.app.publish('sample',Fast()())
        self.conn.request('GET','/api/state')
        self.assertEqual(json.load(self.conn.getresponse())['oom_kills'],47)

    def test_unknown_range(self):
        self.conn.request('GET','/api/history?range=2y')
        self.assertEqual(self.conn.getresponse().status,400)

    def test_javascript_modules(self):
        self.conn.request('GET','/js/ui.js')
        response = self.conn.getresponse()
        self.assertEqual(response.status,200)
        self.assertEqual(response.headers.get_content_type(),'text/javascript')
        self.assertTrue(response.read())
        self.conn.request('GET','/js/nope.js')
        self.assertEqual(self.conn.getresponse().status,404)
