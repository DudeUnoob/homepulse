import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from homepulse.alerts import Alerts, RULES, Rule, request, disk_rule
from homepulse.store import Store


class Rules(unittest.TestCase):
    def test_rule_exception_is_unknown_and_logged_once(self):
        a = Alerts([Rule('broken','Broken',lambda s:(1/s,'bad'),0),
                    Rule('ok','OK',lambda s:(True,'hot'),0)])
        with self.assertLogs(level='ERROR') as logs:
            self.assertEqual([item['id'] for _,item in a.evaluate(0,0)],['ok'])
            self.assertEqual(a.evaluate(0,1),[])
        self.assertEqual(len(logs.records),1)
        self.assertIn('broken',logs.output[0])

    def test_each_mount_fires_and_restores_independently(self):
        a = Alerts([])
        state = dict(disks=[dict(mount=m,free=9,total=100,label=m) for m in ('/','/data')])
        self.assertEqual([i['id'] for _,i in a.evaluate(state,0)],['disk_low:/','disk_low:/data'])
        restored = Alerts([])
        restored.restore(a.firing.values())
        self.assertEqual(restored.evaluate(state,1),[])
        state['disks'][1]['free'] = 11
        restored.evaluate(state,2)
        self.assertEqual(restored.evaluate(state,602)[0][1]['id'],'disk_low:/data')
        self.assertEqual(list(restored.firing),['disk_low:/'])

    def test_zero_disk_total_preserves_alert(self):
        a = Alerts([])
        a.evaluate(dict(disks=[dict(mount='/',free=1,total=100)]),0)
        for ts in (1,601):
            self.assertEqual(a.evaluate(dict(disks=[dict(mount='/',free=0,total=0)]),ts),[])
        self.assertEqual(a.firing['disk_low:/']['phase'],'firing')

    def test_incident_members_survive_partial_recovery_and_restart(self):
        store = Store(':memory:')
        self.addCleanup(store.db.close)
        for key in ('watched_down','failed_units'):
            rules = [r for r in RULES if r.id==key]
            a = Alerts(rules)
            def tick(ts,names):
                state = dict(failed_units={'system':['x'] if 'a' in names else [],
                                           'user':['x'] if 'b' in names else []},
                             watched=[dict(name=n,up=False) for n in names])
                changes = a.evaluate(state,ts)
                for change in changes:
                    store.alert(*change)
                return [kind for kind,_ in changes]
            tick(0,'a')
            self.assertEqual(tick(60,'a'),['alert_fire'])
            self.assertEqual(tick(61,'b'),['alert_fire'])
            self.assertEqual(tick(62,'a'),[])
            a = Alerts(rules)
            a.restore(store.open_alerts())
            detail = 'system:x, user:x' if key=='failed_units' else 'a, b'
            self.assertEqual(a.firing[key]['detail'],detail)
            self.assertEqual(tick(63,'b'),[])
            tick(64,'')
            self.assertEqual(tick(664,''),['alert_resolve'])
            tick(665,'a')
            self.assertEqual(tick(725,'a'),['alert_fire'])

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
        alerts = Alerts([])

        def tick(free, now):
            state = dict(disks=[dict(mount='/mnt/c',free=free,total=1000)])
            return [k for k,_ in alerts.evaluate(state,now)]

        changes = [k for i in range(10) for k in tick(96 if i%2==0 else 104,i*700)]
        self.assertEqual(changes,['alert_fire'])
        for free, now in [(110,7000),(96,7599),(110,7600),(104,8199),(110,8200),(110,8799)]:
            self.assertEqual(tick(free,now),[])
            self.assertIn('disk_low:/mnt/c',alerts.firing)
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
            with patch('homepulse.store.time.time',return_value=0):
                first = Store(path)
                for kind, item in Alerts([rule]).evaluate(True,0):
                    first.alert(kind,item)
                self.assertEqual(len(first.alerts()),1)
                first.db.close()
            with patch('homepulse.store.time.time',return_value=40*86400):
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

    def test_unknown_observations_preserve_status(self):
        a = Alerts()
        state = dict(failed_units={'system':['x']},watched=[dict(name='y',up=False)],cpu=dict(total=99))
        a.evaluate(state,0)
        for now in (10,700):
            before = a.status.copy()
            self.assertEqual(a.evaluate({},now),[])
            self.assertEqual(a.status,before)
        self.assertEqual(a.evaluate(state,701),[])
        self.assertEqual(set(a.pending),{'failed_units','watched_down','cpu_high'})

    def test_new_members_fire_including_during_recovery(self):
        for key in ('failed_units','watched_down'):
            a = Alerts([next(r for r in RULES if r.id==key)])
            def tick(ts,names):
                return a.evaluate(dict(failed_units={'system':names},
                                       watched=[dict(name=n,up=False) for n in names]),ts)
            tick(0,['a'])
            tick(60,['a'])
            expected = 'system:a, system:b' if key=='failed_units' else 'a, b'
            self.assertEqual(tick(61,['a','b'])[0][1]['detail'],expected)
            self.assertEqual(tick(62,['b','a']),[])
            tick(63,[])
            self.assertEqual(tick(64,['a']),[])
            tick(65,[])
            self.assertEqual(tick(66,['c'])[0][0],'alert_fire')

    def test_recovery_reading_and_phase(self):
        a = Alerts([])
        def tick(ts,free):
            return a.evaluate(dict(disks=[dict(mount='/',free=free,total=1000)]),ts)
        tick(0,90)
        self.assertEqual(tick(1,104),[])
        self.assertEqual(a.firing['disk_low:/']['detail'],'10.4% free')
        self.assertEqual(a.firing['disk_low:/']['phase'],'firing')
        tick(2,120)
        self.assertEqual(a.firing['disk_low:/']['phase'],'clearing')
        self.assertEqual(a.firing['disk_low:/']['detail'],'12.0% free')
        self.assertEqual(tick(602,140)[0][1]['detail'],'14.0% free')

    def test_removed_disk_and_disabled_swap_resolve(self):
        a = Alerts([next(r for r in RULES if r.id=='swap_high'),disk_rule('/','System')])
        a.restore([dict(id=r.id,title=r.title,detail='low',since=0) for r in a.rules])
        state = dict(disks=[],mem=dict(swap_total=0,swap_used=0))
        self.assertEqual(a.evaluate(state,1),[])
        self.assertEqual([k for k,_ in a.evaluate(state,601)],['alert_resolve']*2)

    @patch('homepulse.__main__.oom_count',return_value=0)
    def test_storage_failures_do_not_drop_or_repeat_alerts(self, count):
        import queue
        from homepulse.__main__ import Monitor
        from homepulse.collect import Fast
        app = Monitor({},':memory:')
        self.addCleanup(app.store.db.close)
        app.alerts = Alerts([Rule('hot','Hot',lambda s:(True,'hot'),0)])
        client = queue.Queue()
        app.clients.add(client)
        sample = Fast()()
        with patch.object(app.store,'add',side_effect=OSError('full')), \
             patch.object(app.store,'alert',side_effect=OSError('full')), self.assertLogs(level='ERROR'):
            app.publish('sample',sample)
        self.assertTrue(app.ready.is_set())
        self.assertEqual(app.errors[-1]['unit'],'homepulse')
        self.assertIn(b'event: sample',client.get_nowait())
        self.assertIn(b'alert_fire',client.get_nowait())
        self.assertEqual(app.notifications.get_nowait()[0],'alert_fire')
        self.assertEqual(app.store.alerts(),[])
        for i in (1,2):
            app.publish('sample',dict(sample,ts=sample['ts']+i))
        self.assertTrue(app.notifications.empty())
        self.assertEqual([e['kind'] for e in app.store.alerts()],['alert_fire'])
        self.assertEqual(app.store.open_alerts()[0]['id'],'hot')

    def test_reactivation_while_clearing_is_quiet(self):
        alerts = Alerts([Rule('hot','Hot',lambda x:(x,'detail'),0)])
        alerts.evaluate(True,0)
        alerts.evaluate(False,1)
        self.assertEqual(alerts.evaluate(True,10),[])
        self.assertEqual(alerts.firing['hot']['phase'],'firing')

    def test_one_shot_fires_twice_without_open_alert(self):
        store = Store(':memory:')
        self.addCleanup(store.db.close)
        alerts = Alerts([r for r in RULES if r.id=='oom'])
        for ts in (1,2):
            events = alerts.evaluate(dict(oom=True),ts)
            self.assertEqual([k for k,_ in events],['alert_fire','alert_resolve'])
            for kind,item in events:
                store.alert(kind,item)
                self.assertEqual(store.open_alerts(),[])


class FinalPass(unittest.TestCase):
    def test_oom_read_failure_keeps_rules_running(self):
        from homepulse.__main__ import Monitor
        from homepulse.collect import Fast
        app = Monitor({'notifications': False},':memory:')
        self.addCleanup(app.store.db.close)
        app.alerts = Alerts([Rule('hot','Hot',lambda s:(True,'hot'),0)])
        with patch('homepulse.__main__.oom_count',side_effect=OSError('gone')):
            app.publish('sample',Fast()())
        self.assertIn('hot',app.alerts.firing)

    def test_legacy_unit_names_restore_with_scope(self):
        a = Alerts([r for r in RULES if r.id=='failed_units'])
        a.restore([dict(id='failed_units',title='Failed units',detail='x.service',since=0)])
        state = dict(failed_units=dict(system=['x.service'],user=[]))
        self.assertEqual(a.evaluate(state,1),[])
