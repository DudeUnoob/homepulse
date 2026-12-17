import unittest
from types import SimpleNamespace
from unittest.mock import patch
from homepulse.collect import disks, memory, network, cpu_rows, cpu_percent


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


class Mounts(unittest.TestCase):
    def collect(self,text,version='Linux',configured=None):
        def device(path):
            return SimpleNamespace(st_dev={'/copy':'/'}.get(path,path))
        def usage(path):
            return (100 if path=='/boot' else 2**30,50,50)
        with patch('homepulse.collect.PROC') as proc, \
             patch('homepulse.collect.os.stat',side_effect=device), \
             patch('homepulse.collect.shutil.disk_usage',side_effect=usage):
            proc.__truediv__.return_value.read_text.side_effect = [version,text]
            return [(d['mount'],d['label']) for d in disks(configured)]

    def test_pi(self):
        text = """/dev/mmcblk0p2 / ext4 rw 0 0
/dev/mmcblk0p1 /boot vfat rw 0 0
tmpfs /run tmpfs rw 0 0
/dev/sda1 /media/backup ext4 rw 0 0"""
        self.assertEqual(self.collect(text),[('/','System'),('/media/backup','/media/backup')])

    def test_vm(self):
        text = r"""/dev/vda1 / xfs rw 0 0
/dev/vda1 /copy xfs rw 0 0
overlay /containers overlay rw 0 0
/dev/loop0 /snap/pkg squashfs ro 0 0
/dev/vdb1 /data\040disk ext4 rw 0 0"""
        self.assertEqual(self.collect(text),[('/','System'),('/data disk','/data disk')])

    def test_wsl(self):
        text = r"""/dev/sdb /usr/src/headers ext4 rw 0 0
drivers /usr/lib/wsl/drivers 9p rw 0 0
/dev/sdc / ext4 rw 0 0
/dev/sdc /mnt/wslg/distro ext4 rw 0 0
none /other 9p rw 0 0
C:\134 /mnt/c 9p rw 0 0"""
        self.assertEqual(self.collect(text,'Linux Microsoft'),[('/','System'),('/mnt/c','Windows C:')])

    def test_override(self):
        self.assertEqual(self.collect('',configured=[dict(mount='/boot',label='Boot')]),[('/boot','Boot')])
