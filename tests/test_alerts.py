import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sysmon.alerts import Alerts, RULES, Rule, request
from sysmon.store import Store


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
        self.assertEqual(a.evaluate(False,92),[])
        self.assertEqual(a.evaluate(False,691),[])
        self.assertEqual(a.evaluate(False,692)[0][0],'alert_resolve')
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

    def test_disk_flapping_and_interrupted_recovery(self):
        alerts = Alerts([next(r for r in RULES if r.id=='c_drive_low')])

        def tick(free, now):
            state = dict(disks=[dict(mount='/mnt/c',free=free,total=1000)])
            return [k for k,_ in alerts.evaluate(state,now)]

        changes = [k for i in range(10) for k in tick(96 if i%2==0 else 104,i*700)]
        self.assertEqual(changes,['alert_fire'])
        for free, now in [(110,7000),(96,7599),(110,7600),(104,8199),(110,8200),(110,8799)]:
            self.assertEqual(tick(free,now),[])
            self.assertIn('c_drive_low',alerts.firing)
        self.assertEqual(tick(110,8800),['alert_resolve'])

    def test_clear_thresholds(self):
        rules = {r.id:r for r in RULES}
        for key, field, limit, clear in [('mem_high','available',12,13), ('swap_high','swap_used',75,74),
                                         ('cpu_high','total',90,89)]:
            def state(value):
                return dict(cpu=dict(total=value),mem={'total':100,'swap_total':100,field:value})
            with self.subTest(key=key):
                self.assertFalse(rules[key].clear(state(limit)))
                self.assertTrue(rules[key].clear(state(clear)))

    def test_restart_keeps_firing_alerts_quiet_after_event_pruning(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'db'
            rule = Rule('low','Low',lambda x:(x,'9% free'),0)
            with patch('sysmon.store.time.time',return_value=0):
                first = Store(path)
                for kind, item in Alerts([rule]).evaluate(True,0):
                    first.alert(kind,item)
                self.assertEqual(len(first.alerts()),1)
                first.db.close()
            with patch('sysmon.store.time.time',return_value=40*86400):
                second = Store(path)
            self.assertEqual(second.alerts(),[])
            again = Alerts([rule])
            again.restore(second.open_alerts())
            self.assertEqual(again.evaluate(True,1),[])
            self.assertEqual(again.evaluate(False,2),[])
            changes = again.evaluate(False,602)
            self.assertEqual([k for k,_ in changes],['alert_resolve'])
            second.alert(*changes[0])
            self.assertEqual(second.open_alerts(),[])
            second.db.close()
