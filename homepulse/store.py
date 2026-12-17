import sqlite3
import time
from collections import deque
from datetime import datetime, timedelta
from statistics import fmean

from .alerts import ONE_SHOT, RULES

FIELDS = 'cpu_avg cpu_max mem_used_avg swap_used_avg load1 net_rx_bps net_tx_bps disk_r_bps disk_w_bps'.split()
HOUR = 3600
DAY = 24*HOUR
RANGES = {'1h':3600, '24h':86400, '7d':604800, '30d':2592000}


def minute(ts):
    return int(ts)//60*60


def point(s):
    disks = {d['mount']:dict(free=d['free'],total=d['total']) for d in s['disks']}
    values = [s['cpu']['total'], s['cpu']['total'], s['mem']['used'], s['mem']['swap_used'],
              s['load'][0]]
    for group, keys in [('net',('rx_bps','tx_bps')), ('diskio',('read_bps','write_bps'))]:
        values.extend(sum(r[k] for r in s[group]) for k in keys)
    return dict(ts=s['ts'], disks=disks, **dict(zip(FIELDS, values)))


def aggregate(rows, ts):
    result = dict(ts=ts)
    for key in FIELDS:
        values = [r[key] for r in rows if r[key] is not None]
        result[key] = (max(values) if key == 'cpu_max' else fmean(values)) if values else None
    disks = {}
    for row in rows:
        for mount,reading in row.get('disks',{}).items():
            disks.setdefault(mount,[]).append(reading)
    result['disks'] = {}
    for mount,readings in disks.items():
        totals = [d['total'] for d in readings if d['total'] is not None]
        result['disks'][mount] = dict(free=fmean(d['free'] for d in readings),
                                      total=fmean(totals) if totals else None)
    return result


def minute_states(timestamps, events, start, end):
    events = iter(events)
    event = next(events,None)
    gap = 'down'
    for ts in range(start,end,60):
        while event and event[0] < ts:
            gap = 'paused' if event[1]=='stop' else 'down'
            event = next(events,None)
        yield ts, 'up' if ts in timestamps else gap


def rollup(rows, events, hour, first_sample):
    row = aggregate(rows,hour)
    row.update(up_min=0,down_min=0,paused_min=0)
    timestamps = {r['ts'] for r in rows}
    for ts,kind in minute_states(timestamps,events,max(hour,first_sample),hour+HOUR):
        row[kind+'_min'] += 1
    return row


def uptime(rows, events, now, hours=()):
    end = minute(now)+60
    segments = []

    def append(start, stop, kind):
        if segments and segments[-1]['kind']==kind and segments[-1]['end']==start:
            segments[-1]['end'] = stop
        else:
            segments.append(dict(start=start,end=stop,kind=kind))

    # Older hours retain counts, but not the order of changes inside an hour.
    for row in hours:
        stop = row['ts']+HOUR
        start = stop-60*(row['up_min']+row['down_min']+row['paused_min'])
        for kind in ('up','down','paused'):
            duration = 60*row[kind+'_min']
            if duration:
                append(start,start+duration,kind)
                start += duration
    start = hours[-1]['ts']+HOUR if hours else min(rows,default=end)
    for ts,kind in minute_states(rows,events,start,end):
        append(ts,ts+60,kind)

    result = {}
    hour = int(now)//HOUR*HOUR
    for name, seconds in RANGES.items():
        window = (hour if name in ('7d','30d') else end)-seconds
        counts = dict(up=0,down=0,paused=0)
        for s in segments:
            counts[s['kind']] += max(0,s['end']-max(s['start'],window))
        total = counts['up']+counts['down']
        result[name] = counts['up']*100/total if total else None
    result['segments'] = [dict(s,start=max(s['start'],hour-7*DAY)) for s in segments if s['end']>hour-7*DAY]

    today = datetime.fromtimestamp(now).replace(hour=0,minute=0,second=0,microsecond=0)
    days = []
    index = 0
    for offset in range(29,-1,-1):
        day = today-timedelta(days=offset)
        start, stop = int(day.timestamp()), int((day+timedelta(days=1)).timestamp())
        counts = dict(date=day.date().isoformat(),day=start,up=0,down=0,paused=0)
        while index < len(segments) and segments[index]['start'] < stop:
            s = segments[index]
            counts[s['kind']] += max(0,min(stop,s['end'])-max(start,s['start']))//60
            if s['end'] > stop:
                break
            index += 1
        days.append(counts)
    result['days'] = days
    return result


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(f"""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=10;
            PRAGMA journal_size_limit=65536;
            CREATE TABLE IF NOT EXISTS hours(ts INTEGER PRIMARY KEY, {','.join(FIELDS)},
                up_min INTEGER, down_min INTEGER, paused_min INTEGER);
            CREATE TABLE IF NOT EXISTS minutes(ts INTEGER PRIMARY KEY, {','.join(FIELDS)});
            CREATE TABLE IF NOT EXISTS events(ts REAL, kind TEXT, detail TEXT);
            CREATE INDEX IF NOT EXISTS event_time ON events(ts);
            CREATE INDEX IF NOT EXISTS lifecycle ON events(ts) WHERE kind IN ('start','stop');
            CREATE INDEX IF NOT EXISTS alert_time ON events(ts) WHERE kind IN ('alert_fire','alert_resolve');
        """)
        version = self.db.execute('PRAGMA user_version').fetchone()[0]
        if version < 2:
            self._migrate_alerts()
        if version < 3:
            self._migrate_disks()
        self.ring = deque(maxlen=3600)
        self.batch = []
        self.retry_at = 0
        self.prune_at = None
        self.started = time.time()
        last = self.db.execute('SELECT max(ts) FROM minutes').fetchone()[0]
        event = self.db.execute("SELECT kind FROM events WHERE kind IN ('start','stop') ORDER BY ts DESC LIMIT 1").fetchone()
        self.gap = 0
        if last is not None and (not event or event[0]!='stop'):
            self.gap = max(0,minute(self.started)-last-60)
        self.flush(compact=version < 3)
        self.event('start')

    def event(self, kind, detail=''):
        with self.db:
            self.db.execute('INSERT INTO events VALUES(?,?,?)',(time.time(),kind,detail))

    def add(self, sample):
        row = point(sample)
        self.batch.append(row)
        if self.ring and row['ts'] < self.ring[-1]['ts']-5:
            self.ring.clear()
        self.ring.append(dict(row,interval=sample.get('interval',1)))
        while self.ring[0]['ts'] < row['ts']-RANGES['1h']:
            self.ring.popleft()
        if minute(row['ts']) != minute(self.batch[0]['ts']) and time.monotonic() >= self.retry_at:
            try:
                self.flush(keep=minute(row['ts']))
            except Exception:
                self.retry_at = time.monotonic()+60
                raise

    def _pending(self):
        groups = {}
        for row in self.batch:
            groups.setdefault(minute(row['ts']),[]).append(row)
        return groups

    def _lifecycle(self, start, end):
        previous = self.db.execute("""SELECT ts,kind FROM events WHERE kind IN ('start','stop')
            AND ts<? ORDER BY ts DESC LIMIT 1""",(start,)).fetchone()
        if previous:
            yield previous
        elif self.db.execute('SELECT 1 FROM hours WHERE ts=? AND paused_min=60',(start-HOUR,)).fetchone():
            # A long shutdown can outlive the stop event's retention window.
            yield start-1,'stop'
        yield from self.db.execute("""SELECT ts,kind FROM events WHERE kind IN ('start','stop')
            AND ts>=? AND ts<? ORDER BY ts,rowid""",(start,end))

    def _migrate_disks(self):
        with self.db:
            self.db.execute('BEGIN')
            for table in ('minutes','hours'):
                self.db.execute(f"""CREATE TABLE disk_{table}(
                    ts INTEGER, mount TEXT, free INTEGER, total INTEGER,
                    PRIMARY KEY(ts,mount)) WITHOUT ROWID""")
                columns = {r[1] for r in self.db.execute(f'PRAGMA table_info({table})')}
                for field,mount in [('root_free','/'),('c_free','/mnt/c')]:
                    if field in columns:
                        self.db.execute(f"""INSERT INTO disk_{table}(ts,mount,free)
                            SELECT ts,?,{field} FROM {table} WHERE {field} IS NOT NULL""",(mount,))
                        self.db.execute(f'ALTER TABLE {table} DROP COLUMN {field}')
            self.db.execute("UPDATE open_alerts SET id='disk_low:/',title='System low space' WHERE id='root_low'")
            self.db.execute("UPDATE open_alerts SET id='disk_low:/mnt/c' WHERE id='c_drive_low'")
            self.db.execute('PRAGMA user_version=3')

    def _read(self,table,start,end):
        fields = 'ts,'+','.join(FIELDS)
        if table=='hours':
            fields += ',up_min AS minutes'
        rows = {r['ts']:dict(r,disks={}) for r in self.db.execute(
            f'SELECT {fields} FROM {table} WHERE ts>=? AND ts<? ORDER BY ts',(start,end))}
        for ts,mount,free,total in self.db.execute(
                f'SELECT * FROM disk_{table} WHERE ts>=? AND ts<?',(start,end)):
            rows[ts]['disks'][mount] = dict(free=free,total=total)
        return rows

    def _save(self,table,row):
        disks = row.pop('disks')
        self.db.execute(f'INSERT OR REPLACE INTO {table} VALUES('+','.join('?' for _ in row)+')',tuple(row.values()))
        self.db.execute(f'DELETE FROM disk_{table} WHERE ts=?',(row['ts'],))
        self.db.executemany(f'INSERT INTO disk_{table} VALUES(?,?,?,?)',
            ((row['ts'],mount,d['free'],d['total']) for mount,d in disks.items()))

    def _write_hour(self, ts, first):
        rows = self._read('minutes',ts,ts+HOUR).values()
        row = rollup(rows,self._lifecycle(ts,ts+HOUR),ts,first)
        self._save('hours',row)

    def _rollup(self, hour):
        last = self.db.execute('SELECT max(ts) FROM hours').fetchone()[0]
        if last is None:
            first = self.db.execute('SELECT min(ts) FROM minutes').fetchone()[0]
            if first is None:
                return
        else:
            first = last+HOUR
        start = max(first//HOUR*HOUR,hour-60*DAY)
        for ts in range(start,hour,HOUR):
            self._write_hour(ts,first)

    def _write(self, groups, cutoff, hour, prune, now):
        with self.db:
            for stamp, samples in groups.items():
                if stamp < cutoff:
                    continue
                row = aggregate(samples,stamp)
                self._save('minutes',row)
                ts = stamp//HOUR*HOUR
                old = self.db.execute('SELECT up_min+down_min+paused_min FROM hours WHERE ts=?',(ts,)).fetchone()
                if old:
                    first = min(row['ts'], ts+HOUR-60*old[0])
                    self._write_hour(ts,first)
            self._rollup(hour)
            if prune:
                self.db.execute('DELETE FROM minutes WHERE ts<?',(hour-60*DAY,))
                self.db.execute("""DELETE FROM minutes WHERE ts<? AND EXISTS
                    (SELECT 1 FROM hours WHERE hours.ts=minutes.ts-minutes.ts%3600)""",(hour-2*DAY,))
                self.db.execute('DELETE FROM hours WHERE ts<?',(hour-60*DAY,))
                self.db.execute("""DELETE FROM disk_minutes WHERE ts<? AND
                    NOT EXISTS (SELECT 1 FROM minutes WHERE minutes.ts=disk_minutes.ts)""",(hour-2*DAY,))
                self.db.execute('DELETE FROM disk_hours WHERE ts<?',(hour-60*DAY,))
                self.db.execute('DELETE FROM events WHERE ts<?',(now-30*DAY,))

    def flush(self, *, compact=False, keep=None):
        now = int(time.time())
        hour = now//HOUR*HOUR
        prune = self.prune_at is None or hour >= self.prune_at
        groups = self._pending()
        current = groups.pop(keep,[])
        cutoff = max(hour,(self.prune_at or 0)-HOUR)-2*DAY
        try:
            self._write(groups,cutoff,hour,prune,now)
        except Exception:
            self.batch = [aggregate(rows,stamp) for stamp,rows in sorted(groups.items()) if stamp >= cutoff]+current
            raise
        self.batch = current
        if prune:
            if compact and self.db.execute('PRAGMA freelist_count').fetchone()[0] > 0:
                self.db.execute('VACUUM')
            self.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            self.prune_at = hour+HOUR

    def history(self, name, previous=False):
        seconds = RANGES[name]
        shift = seconds if previous else 0
        now = time.time()
        if name in ('7d','30d'):
            end = int(now)//HOUR*HOUR-shift
            start = end-seconds
            rows = self._read('hours',start,end)
            points = [dict(row,ts=ts+shift) for ts,row in rows.items() if row['minutes']]
            if not previous:
                hour = end
                partial = self._read('minutes',hour,minute(now)+60)
                for ts, samples in self._pending().items():
                    if hour <= ts <= now:
                        partial[ts] = aggregate(samples,ts)
                if partial:
                    points.append(dict(aggregate(partial.values(),hour),minutes=len(partial)))
            return points
        if name == '1h' and not previous:
            rows = [r for r in self.ring if now-seconds <= r['ts'] <= now]
            groups = []
            group = []
            for row in rows:
                if (not group or len(group)==4 or row['interval']!=group[0]['interval']
                        or row['ts']-group[-1]['ts']>2.5):
                    group = []
                    groups.append(group)
                group.append(row)
            return [dict(aggregate(g,g[0]['ts']),spacing=len(g)*g[0]['interval']) for g in groups]
        end = minute(now)-shift
        start = end-seconds
        rows = self._read('minutes',start,end).values()
        width = 120 if name=='24h' else 60
        buckets = {}
        for row in rows:
            buckets.setdefault((row['ts']-start)//width,[]).append(row)
        return [dict(aggregate(group,group[0]['ts']+shift),minutes=len(group)) for group in buckets.values()]

    def _migrate_alerts(self):
        ids = {r.title:r.id for r in RULES if r.id not in ONE_SHOT}
        ids.update({'Linux low space':'root_low','Windows C: low space':'c_drive_low'})
        with self.db:
            self.db.execute('BEGIN')
            self.db.execute('CREATE TABLE open_alerts(id TEXT PRIMARY KEY, title TEXT, detail TEXT, since REAL)')
            events = self.db.execute("SELECT ts,kind,detail FROM events WHERE kind LIKE 'alert_%' ORDER BY ts,rowid")
            for ts, kind, detail in events:
                title, _, text = detail.partition(' · ')
                if title in ids:
                    self._update_alert(kind,dict(id=ids[title],title=title,detail=text,since=ts))
            self.db.execute('PRAGMA user_version=2')

    def _update_alert(self, kind, item):
        if kind=='alert_fire':
            self.db.execute('INSERT OR REPLACE INTO open_alerts VALUES(:id,:title,:detail,:since)',item)
        else:
            self.db.execute('DELETE FROM open_alerts WHERE id=?',(item['id'],))

    def alert(self, kind, item, ts=None):
        with self.db:
            self.db.execute('INSERT INTO events VALUES(?,?,?)',(time.time() if ts is None else ts,kind,item['title']+' · '+item['detail']))
            if item['id'] not in ONE_SHOT:
                self._update_alert(kind,item)

    def open_alerts(self):
        return [dict(r) for r in self.db.execute('SELECT * FROM open_alerts')]

    def summary(self):
        now = self.ring[-1]['ts'] if self.ring else time.time()
        end = minute(now)+60
        split = (end-2*DAY)//HOUR*HOUR
        hours = self.db.execute("""SELECT ts,up_min,down_min,paused_min FROM hours
            WHERE ts>=? AND ts<? ORDER BY ts""",(int(now)//HOUR*HOUR-30*DAY,split)).fetchall()
        rows = {r[0] for r in self.db.execute('SELECT ts FROM minutes WHERE ts>=? AND ts<?',(split,end))}
        rows.update(ts for ts in self._pending() if split <= ts < end)
        result = uptime(rows,self._lifecycle(split,end),now,hours)
        result['monitor_s'] = time.time()-self.started
        return result

    def alerts(self):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM events WHERE kind IN ('alert_fire','alert_resolve') ORDER BY ts DESC LIMIT 100")]
