import unittest
from sysmon.store import aggregate, FIELDS, uptime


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
