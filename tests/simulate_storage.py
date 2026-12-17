"""Run from the repo root with python3 tests/simulate_storage.py."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from homepulse.store import DAY, Store


def sample(ts, n):
    return dict(ts=ts,cpu=dict(total=(n%1000)/10),
                mem=dict(used=3_000_000_000+n*123,swap_used=123_000_000+n*37),
                load=[(n%500)/100],
                disks=[dict(mount='/',total=10**12,free=750_000_000_000-n*100),
                       dict(mount='/data',total=10**12,free=500_000_000_000-n*20),
                       dict(mount='/mnt/c',total=250_000_000_000,free=29_000_000_000-n*30)],
                net=[dict(rx_bps=n*3.2,tx_bps=n*1.7)],
                diskio=[dict(read_bps=n*4.7,write_bps=n*2.3)])


def simulate(folder):
    path = Path(folder)/'homepulse.db'
    wal = Path(str(path)+'-wal')
    start = now = 20_000*DAY
    peak = 0
    with patch('homepulse.store.time.time',new=lambda: now):
        store = Store(path)
        for n in range(60*1440):
            now = start+n*60
            store.add(sample(now,n))
            if n%1440 == 10:
                item = dict(id='cpu_high',title='CPU high',detail='Over 95% used',since=now-600)
                store.alert('alert_fire',item)
            if n%1440 == 20:
                store.alert('alert_resolve',item)
            peak = max(peak,path.stat().st_size+wal.stat().st_size)
        now = start+60*DAY
        store.flush()
        db_size, wal_size = path.stat().st_size, wal.stat().st_size
        counts = {table:store.db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                  for table in ('minutes','hours','disk_minutes','disk_hours','events','open_alerts')}
        assert store.db.execute('SELECT sum(up_min) FROM hours').fetchone()[0] == 60*1440
        assert counts == dict(minutes=2880,hours=1440,disk_minutes=8640,disk_hours=4320,events=60,open_alerts=0)
        assert peak <= 1_000_000, peak
        print('60 days, 86400 minutes, one fire and resolve per day')
        print(f'db={db_size} wal={wal_size} total={db_size+wal_size} peak={peak} bytes')
        print(' '.join(f'{k}={v}' for k,v in counts.items()))
        store.db.close()


if __name__=='__main__':
    with TemporaryDirectory() as folder:
        simulate(folder)
