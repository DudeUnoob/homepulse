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
