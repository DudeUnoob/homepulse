import unittest
from unittest.mock import patch
from sysmon.store import aggregate, FIELDS, Store, uptime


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
            db.db.executemany('INSERT INTO minutes VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                ((end-i*60, *([i]*len(FIELDS))) for i in range(1440)))
        points = db.history('24h')
        self.assertLessEqual(len(points),900)
        self.assertEqual(max(p['cpu_max'] for p in points),1439)

    def test_new_minute_before_next_tick_is_not_downtime(self):
        db = Store(':memory:')
        self.addCleanup(db.db.close)
        db.ring.append({'ts':119})
        db.batch.append(db.ring[-1])
        with patch('sysmon.store.time.time',return_value=121):
            self.assertEqual(db.summary()['24h'],100)


class HourlyStorage(unittest.TestCase):
    def setUp(self):
        self.now = 0
        clock = patch('sysmon.store.time.time',new=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.store = Store(':memory:')
        self.db = self.store.db
        self.addCleanup(self.db.close)

    def test_rollup_ignores_before_first_sample_and_tracks_events_inside_gaps(self):
        from sysmon.store import rollup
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
            self.assertEqual(migrated.open_alerts()[0]['id'],'cpu_high')
            self.assertEqual(migrated.alerts(),[])
            self.assertEqual(migrated.db.execute('SELECT count(*) FROM minutes').fetchone()[0],0)
            self.assertEqual(migrated.db.execute('SELECT sum(paused_min) FROM hours').fetchone()[0],40*1440-1)
            self.assertEqual(migrated.db.execute('SELECT cpu_avg FROM hours WHERE ts=0').fetchone()[0],42)
