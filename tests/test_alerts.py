import unittest
from sysmon.alerts import Alerts, Rule, request


class Rules(unittest.TestCase):
    def test_transitions(self):
        a = Alerts([Rule('hot','Hot',lambda x:(x,'detail'),60)])
        self.assertEqual(a.evaluate(True,0),[])
        self.assertIn('hot',a.pending)
        self.assertEqual(a.evaluate(False,20),[])
        self.assertEqual(a.evaluate(True,30),[])
        self.assertEqual(a.evaluate(True,89),[])
        self.assertEqual(a.evaluate(True,90)[0][0],'alert_fire')
        self.assertEqual(a.evaluate(True,91),[])
        self.assertEqual(a.evaluate(False,92)[0][0],'alert_resolve')
        self.assertFalse(a.firing)

    def test_one_shot(self):
        a = Alerts([Rule('oom','OOM',lambda x:(True,'kill'),0)])
        self.assertEqual([k for k,_ in a.evaluate({},1)],['alert_fire','alert_resolve'])

    def test_request(self):
        for kind, priority in [('alert_fire','high'),('alert_resolve','default')]:
            req = request(dict(ntfy_url='https://example.org',ntfy_topic='topic'),kind,
                          dict(title='Disk',detail='low',severity='high'))
            self.assertEqual((req.full_url,req.get_method(),req.data),('https://example.org/topic','POST',b'low'))
            self.assertEqual(req.headers['Priority'],priority)
            self.assertIn('Disk',req.headers['Title'])
            self.assertIn('Tags',req.headers)

    def test_current_detail_without_duplicate_notifications(self):
        a = Alerts([Rule('low','Low',lambda x:(True,x),0)])
        a.evaluate('9% free',0)
        self.assertEqual(a.evaluate('8% free',1),[])
        self.assertEqual(a.firing['low']['detail'],'8% free')

    def test_restart_keeps_firing_alerts_quiet_until_they_resolve(self):
        import tempfile
        from pathlib import Path
        from sysmon.store import Store
        path = Path(tempfile.mkdtemp())/'db'
        rule = Rule('low','Low',lambda x:(x,'9% free'),0)
        first = Store(path)
        for kind, item in Alerts([rule]).evaluate(True,0):
            first.event(kind,item['title']+' · '+item['detail'])
        again = Alerts([rule])
        again.restore(Store(path).firing())
        self.assertEqual(again.evaluate(True,1),[])
        self.assertEqual([k for k,_ in again.evaluate(False,2)],['alert_resolve'])
