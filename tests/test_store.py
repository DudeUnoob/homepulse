import unittest
from unittest.mock import patch
from homepulse.store import aggregate, FIELDS, Store, uptime


class Storage(unittest.TestCase):
    def test_aggregate(self):
        result = aggregate([dict.fromkeys(FIELDS,x) for x in (2,4)],60)
        self.assertEqual((result['cpu_avg'],result['cpu_max'],result['net_rx_bps']), (3,4,3))

    def test_gaps(self):
        result = uptime([0,120,240], [(50,'stop'),(120,'start')],250)
        self.assertEqual([s['kind'] for s in result['segments']],['up','paused','up','down','up'])
        self.assertEqual(result['24h'],75)

    def test_window(self):
        self.assertEqual(uptime([0,86400], [],86400)['24h'],100/1440)

    def test_disk_history_is_bounded_and_preserves_peaks(self):
        db = Store(':memory:')
        self.addCleanup(db.db.close)
        end = int(db.started)//60*60
        with db.db:
            db.db.executemany('INSERT INTO minutes VALUES (?,?,?,?,?,?,?,?,?,?)',
                ((end-i*60, *([i]*len(FIELDS))) for i in range(1440)))
        points = db.history('24h')
        self.assertLessEqual(len(points),900)
        self.assertEqual(max(p['cpu_max'] for p in points),1439)

    def test_new_minute_before_next_tick_is_not_downtime(self):
        db = Store(':memory:')
        self.addCleanup(db.db.close)
        db.ring.append({'ts':119})
        db.batch.append(db.ring[-1])
        with patch('homepulse.store.time.time',return_value=121):
            self.assertEqual(db.summary()['24h'],100)


class HourlyStorage(unittest.TestCase):
    def setUp(self):
        self.now = 0
        for name in ('time','monotonic'):
            clock = patch('homepulse.store.time.'+name,new=lambda: self.now)
            clock.start()
            self.addCleanup(clock.stop)
        self.store = Store(':memory:')
        self.db = self.store.db
        self.addCleanup(self.db.close)

    def sample(self, ts, value=10):
        return dict(ts=ts,cpu=dict(total=value),mem=dict(used=1,swap_used=0),
                    load=[1],disks=[],net=[],diskio=[])

    def test_failed_flush_retries_each_minute_without_downtime(self):
        self.store.add(self.sample(0))
        with patch.object(self.store,'flush',side_effect=OSError('full')):
            for self.now in (60,120):
                with self.assertRaises(OSError):
                    self.store.add(self.sample(self.now,self.now))
        self.assertEqual([p['ts'] for p in self.store.history('1h')],[0,60,120])
        self.assertEqual(self.store.summary()['24h'],100)
        self.now = 121
        self.store.add(self.sample(121,20))
        self.store.flush()
        self.assertEqual([tuple(r) for r in self.db.execute('SELECT ts,cpu_avg FROM minutes ORDER BY ts')],
                         [(0,10),(60,60),(120,70)])

    def test_failed_flushes_keep_a_bounded_backlog(self):
        failures = 0
        def fail(*args, **kwargs):
            nonlocal failures
            failures += 1
            raise OSError('disk full')
        with patch.object(self.store,'_write',side_effect=fail):
            for self.now in range(0,3*3600):
                try:
                    self.store.add(self.sample(self.now))
                except OSError:
                    pass
        self.assertLessEqual(len(self.store.batch),3*60+60)
        self.assertLessEqual(failures,3*60+1)
        self.now += 1
        self.store.add(self.sample(self.now))
        self.store.flush()
        self.assertEqual(self.db.execute('SELECT count(*) FROM minutes').fetchone()[0],3*60+1)

    def test_archived_hour_discards_late_minute(self):
        self.db.executemany('INSERT INTO minutes(ts,cpu_avg) VALUES(?,20)',[(0,),(60,)])
        self.now = 51*3600
        self.store.flush()
        self.store.add(self.sample(120,90))
        self.store.flush()
        self.assertEqual(tuple(self.db.execute('SELECT cpu_avg,up_min FROM hours WHERE ts=0').fetchone()),(20,2))
        self.assertEqual(self.db.execute('SELECT count(*) FROM minutes').fetchone()[0],0)

    def test_clock_rewind_starts_new_ring(self):
        for ts in (40,35,29):
            self.store.add(self.sample(ts))
        self.now = 60
        self.assertEqual([p['ts'] for p in self.store.history('1h')],[29])

    def test_rollup_ignores_before_first_sample_and_tracks_events_inside_gaps(self):
        from homepulse.store import rollup
        rows = [dict(ts=ts,**dict.fromkeys(FIELDS,value)) for ts,value in [(600,3),(660,5)]]
        row = rollup(rows,[(700,'stop'),(901,'start')],0,600)
        self.assertEqual((row['cpu_avg'],row['cpu_max']),(4,5))
        self.assertEqual((row['up_min'],row['down_min'],row['paused_min']),(2,44,4))

    def test_catch_up_after_stop_then_crash_and_repeat(self):
        self.db.execute('INSERT INTO minutes(ts) VALUES(0)')
        self.now = 30
        self.store.event('stop')
        self.now = 3*3600
        self.store.event('start')
        self.db.execute('INSERT INTO minutes(ts) VALUES(?)',(self.now,))
        self.now = 6*3600
        def counts():
            self.store.flush()
            return [tuple(r) for r in self.db.execute('SELECT up_min,down_min,paused_min FROM hours ORDER BY ts')]
        first = counts()
        self.assertEqual(first,[(1,0,59),(0,0,60),(0,0,60),(1,59,0),(0,60,0),(0,60,0)])
        self.assertEqual(counts(),first)

    def test_unrolled_minutes_survive_prune(self):
        self.db.executemany('INSERT INTO minutes(ts) VALUES(?)',[(0,),(3600,)])
        self.db.execute('INSERT INTO hours(ts) VALUES(3600)')
        self.now = 50*3600
        self.store.flush()
        self.assertEqual([r[0] for r in self.db.execute('SELECT ts FROM minutes')],[0])

    def test_startup_migrates_existing_minutes_and_open_alerts(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import sqlite3
        with TemporaryDirectory() as folder:
            path = Path(folder)/'db'
            db = sqlite3.connect(path)
            db.executescript(f"""
                CREATE TABLE minutes(ts INTEGER PRIMARY KEY, {','.join(FIELDS)});
                CREATE TABLE events(ts REAL, kind TEXT, detail TEXT);
                INSERT INTO minutes(ts,cpu_avg) VALUES(0,42);
                INSERT INTO events VALUES(0,'alert_fire','CPU high · Over 95% used');
                INSERT INTO events VALUES(1,'stop','');
            """)
            db.close()
            self.now = 40*86400
            migrated = Store(path)
            self.addCleanup(migrated.db.close)
            self.assertEqual(migrated.gap,0)
            self.assertEqual(migrated.summary()['days'][-2]['paused'],1440)
            self.assertEqual(migrated.open_alerts()[0]['id'],'cpu_high')
            self.assertEqual(migrated.alerts(),[])
            self.assertEqual(migrated.db.execute('SELECT count(*) FROM minutes').fetchone()[0],0)
            self.assertEqual(migrated.db.execute('SELECT sum(paused_min) FROM hours').fetchone()[0],40*1440-1)
            self.assertEqual(migrated.db.execute('SELECT cpu_avg FROM hours WHERE ts=0').fetchone()[0],42)

    def test_long_ranges_include_stored_hours_and_current_partial_hour(self):
        self.now = 31*86400+120
        hour = self.now-120
        self.db.executemany('INSERT INTO minutes(ts,cpu_avg,cpu_max) VALUES(?,?,?)',
            [(0,1,1),(hour-8*86400,2,3),(hour-3*86400,4,5),(hour,6,9)])
        self.store.flush()
        self.store.batch.append(dict(ts=hour+60,**dict.fromkeys(FIELDS,8)))
        for name, expected in [('7d',[(4,5),(7,9)]),('30d',[(2,3),(4,5),(7,9)])]:
            points = self.store.history(name)
            self.assertEqual([(p['cpu_avg'],p['cpu_max']) for p in points],expected)
            self.assertEqual(points[-1]['ts'],hour)
            self.assertEqual([p['minutes'] for p in points],[1]*(len(expected)-1)+[2])
            self.assertEqual(set(points[-1]),{'ts','minutes','disks',*FIELDS})

    def test_previous_month_shifts_only_preceding_hours(self):
        month = 30*86400
        self.now = 2*month
        self.db.executemany('INSERT INTO minutes(ts,cpu_avg) VALUES(?,?)',
            [(0,1),(month-3600,2),(month,3),(self.now-3600,4)])
        self.store.flush()
        previous = self.store.history('30d',previous=True)
        self.assertEqual([(p['ts'],p['cpu_avg']) for p in previous],[(month,1),(self.now-3600,2)])
        self.assertEqual([p['minutes'] for p in previous],[1,1])
        self.assertEqual(set(previous[0]),{'ts','minutes','disks',*FIELDS})

    def test_daily_minutes_and_uptime_across_tiers(self):
        import datetime
        today = int(datetime.datetime(2026,1,15).timestamp())
        self.now = today-3*86400
        self.db.execute('INSERT INTO minutes(ts) VALUES(?)',(self.now,))
        self.now += 10
        self.store.event('stop')
        self.now = today-60
        self.store.event('start')
        self.now = today+60
        self.db.execute('INSERT INTO minutes(ts) VALUES(?)',(self.now,))
        self.store.flush()
        summary = self.store.summary()
        self.assertEqual(len(summary['days']),30)
        self.assertEqual(summary['days'][-1],dict(date='2026-01-15',day=today,up=1,down=1,paused=0))
        self.assertEqual(summary['days'][-2],dict(date='2026-01-14',day=today-86400,up=0,down=0,paused=1440))
        self.assertEqual(summary['days'][-4],dict(date='2026-01-12',day=today-3*86400,up=1,down=0,paused=1439))
        self.assertEqual(summary['24h'],50)
        for name in ['7d','30d']:
            self.assertAlmostEqual(summary[name],200/3)

    def test_whole_hour_uptime_boundaries(self):
        day = 86400
        for name,days in [('7d',7),('30d',30)]:
            hours = [dict(ts=0,up_min=30,down_min=30,paused_min=0)]
            result = uptime([],[],days*day+1800,hours)
            self.assertAlmostEqual(result[name],3000/(days*1440+31))
            if days==7:
                self.assertEqual(result['segments'][0],dict(start=0,end=1800,kind='up'))

    def test_adjacent_history_hours_mid_hour(self):
        self.now = 60*86400+1800
        end = self.now-1800
        for name,span in [('7d',7*86400),('30d',30*86400)]:
            self.db.execute('DELETE FROM hours')
            self.db.executemany('INSERT INTO hours(ts,cpu_avg,up_min) VALUES(?,?,60)',
                                [(end-2*span,1),(end-span-3600,2),(end-span,3),(end-3600,4)])
            self.assertEqual([r['cpu_avg'] for r in self.store.history(name,True)],[1,2])
            self.assertEqual([r['cpu_avg'] for r in self.store.history(name)],[3,4])

    def test_equal_minute_buckets_preserve_mean(self):
        self.now = 2*86400+12
        self.db.executemany('INSERT INTO minutes(ts,cpu_avg) VALUES(?,?)',
                            [(i*60,100 if i%8==1 else 0) for i in range(2880)])
        for previous in (False,True):
            points = self.store.history('24h',previous)
            self.assertEqual(len(points),720)
            self.assertEqual(sum(r['cpu_avg'] for r in points)/len(points),12.5)
        self.assertEqual(len(self.store.history('1h',True)),60)

    def test_sparse_buckets_keep_minute_weights(self):
        self.now = 2*86400
        self.db.executemany('INSERT INTO minutes(ts,cpu_avg) VALUES(?,?)',[(0,0),(60,0),(120,90)])
        points = self.store.history('24h',True)
        self.assertEqual([(p['cpu_avg'],p['minutes']) for p in points],[(0,2),(90,1)])

    def test_whole_live_buckets(self):
        self.now = 3600
        self.store.ring.extend(dict(ts=i*0.999,interval=1,**dict.fromkeys(FIELDS,i)) for i in range(3600))
        points = self.store.history('1h')
        self.assertEqual(len(points),900)
        self.assertEqual([p['cpu_avg'] for p in points[:2]],[1.5,5.5])

    def test_clock_step_updates_hour_before_pruning(self):
        self.db.execute('INSERT INTO minutes(ts,cpu_avg) VALUES(600,20)')
        self.now = 3600
        self.store.flush()
        self.now = 660
        self.store.batch.append(dict(ts=660,**dict.fromkeys(FIELDS,40)))
        self.store.flush()
        for self.now in (720,51*3600):
            self.store.flush()
            row = self.db.execute('SELECT cpu_avg,up_min,down_min FROM hours WHERE ts=0').fetchone()
            self.assertEqual(tuple(row),(30,2,48))
        self.assertEqual(self.db.execute('SELECT count(*) FROM minutes').fetchone()[0],0)

    def test_expired_unrolled_minutes_are_pruned(self):
        self.db.execute('INSERT INTO minutes(ts) VALUES(0)')
        self.now = 61*86400
        self.store.flush()
        self.assertEqual(self.db.execute('SELECT count(*) FROM minutes').fetchone()[0],0)

    def test_live_spacing_changes_between_idle_and_viewing(self):
        self.now = 60
        sample = dict(cpu=dict(total=10),mem=dict(used=1,swap_used=0),
                      load=[1],disks=[],net=[],diskio=[])
        for ts in (0,10.1,20.2):
            self.store.add(dict(sample,ts=ts,interval=10))
        for ts in range(21,27):
            self.store.add(dict(sample,ts=ts,interval=1))
        self.assertEqual([(r['ts'],r['spacing']) for r in self.store.history('1h')],
                         [(0,10),(10.1,10),(20.2,10),(21,4),(25,2)])

    def test_disk_tiers_and_previous_periods(self):
        for self.now in (0,60,3600):
            self.store.add(dict(self.sample(self.now),disks=[
                dict(mount='/data',free=100+self.now,total=5000)]))
        self.now = 7200
        self.store.flush()
        self.assertEqual(self.store.history('7d')[0]['disks']['/data'],dict(free=130,total=5000))
        self.assertEqual(self.store.history('1h',True)[0]['disks']['/data']['free'],100)
        self.now = 2*86400
        self.assertEqual(self.store.history('24h',True)[0]['disks']['/data']['free'],130)
        self.now = 8*86400
        self.store.flush()
        self.assertEqual(self.store.history('7d',True)[0]['disks']['/data']['free'],130)
        self.assertEqual(self.db.execute('SELECT count(*) FROM disk_minutes').fetchone()[0],0)
        self.now = 61*86400
        self.store.flush()
        self.assertEqual(self.db.execute('SELECT count(*) FROM disk_hours').fetchone()[0],0)

    def test_migrate_disk_columns_and_incidents_once(self):
        import sqlite3
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            path = Path(folder)/'db'
            old = sqlite3.connect(path)
            old.executescript(f"""
                PRAGMA user_version=2;
                CREATE TABLE minutes(ts INTEGER PRIMARY KEY,{','.join(FIELDS)},root_free,c_free);
                CREATE TABLE hours(ts INTEGER PRIMARY KEY,{','.join(FIELDS)},root_free,c_free,up_min,down_min,paused_min);
                CREATE TABLE open_alerts(id TEXT PRIMARY KEY,title TEXT,detail TEXT,since REAL);
                INSERT INTO open_alerts VALUES('root_low','Linux low space','9%',1),
                    ('c_drive_low','Windows C: low space','8%',2);
                INSERT INTO minutes(ts,root_free,c_free) VALUES(3600,20,NULL);
                INSERT INTO hours(ts,root_free,c_free,up_min,down_min,paused_min) VALUES(0,30,40,60,0,0);
            """)
            old.close()
            self.now = 3660
            for _ in range(2):
                store = Store(path)
                try:
                    self.assertEqual(store.history('24h')[0]['disks'],{'/':dict(free=20,total=None)})
                    self.assertEqual(store.history('7d')[0]['disks']['/mnt/c']['free'],40)
                    self.assertEqual({a['id']:a['since'] for a in store.open_alerts()},
                                     {'disk_low:/':1,'disk_low:/mnt/c':2})
                    self.assertEqual(store.db.execute('PRAGMA user_version').fetchone()[0],3)
                finally:
                    store.db.close()
