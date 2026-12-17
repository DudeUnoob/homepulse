import unittest
from homepulse.collect import memory, network, cpu_rows, cpu_percent


class Parsers(unittest.TestCase):
    def test_memory(self):
        m = memory("""MemTotal: 100 kB
MemAvailable: 30 kB
Cached: 12 kB
Buffers: 3 kB
SwapTotal: 50 kB
SwapFree: 40 kB""")
        self.assertEqual((m['used'],m['swap_used']), (71680,10240))

    def test_cpu(self):
        rows = cpu_rows("cpu 30 0 10 50 10 0 0 0 1 0\ncpu0 1 0 0 3 0 0 0 0\nintr 1")
        cpu = cpu_percent(rows, [[0]*8]*2)
        self.assertEqual((cpu['total'],cpu['per_core'],cpu['iowait']), (40,[25],10))

    def test_net(self):
        self.assertEqual(network("header\nheader\n eth0: 10 2 3")['eth0'], [10,2,3])
