import sqlite3
import time
from collections import deque
from statistics import fmean

from .alerts import ONE_SHOT, RULES

FIELDS = 'cpu_avg cpu_max mem_used_avg swap_used_avg load1 root_free c_free net_rx_bps net_tx_bps disk_r_bps disk_w_bps'.split()
HOUR = 3600
DAY = 24*HOUR
RANGES = {'1h':3600, '24h':86400, '7d':604800, '30d':2592000}


def minute(ts):
    return int(ts)//60*60


def point(s):
    free = {d['mount']:d['free'] for d in s['disks']}
    values = [s['cpu']['total'], s['cpu']['total'], s['mem']['used'], s['mem']['swap_used'],
              s['load'][0], free.get('/'), free.get('/mnt/c')]
    for group, keys in [('net',('rx_bps','tx_bps')), ('diskio',('read_bps','write_bps'))]:
        values.extend(sum(r[k] for r in s[group]) for k in keys)
    return dict(ts=s['ts'], **dict(zip(FIELDS, values)))


def aggregate(rows, ts):
    result = dict(ts=ts)
    for key in FIELDS:
        values = [r[key] for r in rows if r[key] is not None]
        result[key] = (max(values) if key == 'cpu_max' else fmean(values)) if values else None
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


def uptime(rows, events, now):
    end = minute(now)+60
    segments = []
    events = iter(events)
    event = next(events, None)
    previous = None
    for start, stop in zip(rows, rows[1:]+[end]):
        if segments and segments[-1]['kind']=='up':
            segments[-1]['end'] = start+60
        else:
            segments.append(dict(start=start,end=start+60,kind='up'))
        if stop > start+60:
            while event and event[0] < start+60:
                previous = event[1]
                event = next(events,None)
            segments.append(dict(start=start+60,end=stop,kind='paused' if previous=='stop' else 'down'))
    result = {}
    for name, seconds in RANGES.items():
        counts = dict(up=0,down=0,paused=0)
        for s in segments:
            counts[s['kind']] += max(0,s['end']-max(s['start'],end-seconds))
        total = counts['up']+counts['down']
        result[name] = counts['up']*100/total if total else None
    result['segments'] = [dict(s,start=max(s['start'],end-604800)) for s in segments if s['end']>end-604800]
    return result


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(f"""
            PRAGMA journal_mode=WAL;
            PRAGMA journal_size_limit=1048576;
            CREATE TABLE IF NOT EXISTS hours(ts INTEGER PRIMARY KEY, {','.join(FIELDS)},
                up_min INTEGER, down_min INTEGER, paused_min INTEGER);
            CREATE TABLE IF NOT EXISTS minutes(ts INTEGER PRIMARY KEY, {','.join(FIELDS)});
            CREATE TABLE IF NOT EXISTS events(ts REAL, kind TEXT, detail TEXT);
            CREATE INDEX IF NOT EXISTS event_time ON events(ts);
            CREATE INDEX IF NOT EXISTS lifecycle ON events(ts) WHERE kind IN ('start','stop');
            CREATE INDEX IF NOT EXISTS alert_time ON events(ts) WHERE kind IN ('alert_fire','alert_resolve');
        """)
        migrating = self.db.execute('PRAGMA user_version').fetchone()[0] < 2
        if migrating:
            self._migrate_alerts()
        self.ring = deque(maxlen=3600)
        self.batch = []
        self.prune_at = None
        self.started = time.time()
        last = self.db.execute('SELECT max(ts) FROM minutes').fetchone()[0]
        event = self.db.execute("SELECT kind FROM events WHERE kind IN ('start','stop') ORDER BY ts DESC LIMIT 1").fetchone()
        self.gap = 0
        if last is not None and (not event or event[0]!='stop'):
            self.gap = max(0,minute(self.started)-last-60)
        self.flush(compact=migrating)
        self.event('start')

    def event(self, kind, detail=''):
        with self.db:
            self.db.execute('INSERT INTO events VALUES(?,?,?)',(time.time(),kind,detail))

    def add(self, sample):
        row = point(sample)
        if self.batch and minute(row['ts']) != minute(self.batch[0]['ts']):
            self.flush()
        self.batch.append(row)
        self.ring.append(row)
        while self.ring[0]['ts'] < row['ts']-RANGES['1h']:
            self.ring.popleft()

    def _lifecycle(self, start, end):
        previous = self.db.execute("""SELECT ts,kind FROM events WHERE kind IN ('start','stop')
            AND ts<? ORDER BY ts DESC LIMIT 1""",(start,)).fetchone()
        if previous:
            yield previous
        yield from self.db.execute("""SELECT ts,kind FROM events WHERE kind IN ('start','stop')
            AND ts>=? AND ts<? ORDER BY ts,rowid""",(start,end))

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
            rows = self.db.execute('SELECT * FROM minutes WHERE ts>=? AND ts<?',(ts,ts+HOUR)).fetchall()
            row = rollup(rows,self._lifecycle(ts,ts+HOUR),ts,first)
            self.db.execute('INSERT OR REPLACE INTO hours VALUES('+','.join('?' for _ in row)+')',tuple(row.values()))

    def flush(self, *, compact=False):
        now = int(time.time())
        hour = now//HOUR*HOUR
        prune = self.prune_at is None or hour >= self.prune_at
        with self.db:
            if self.batch:
                row = aggregate(self.batch,minute(self.batch[0]['ts']))
                self.db.execute('INSERT OR REPLACE INTO minutes VALUES('+','.join('?' for _ in row)+')',tuple(row.values()))
            self._rollup(hour)
            if prune:
                self.db.execute("""DELETE FROM minutes WHERE ts<? AND EXISTS
                    (SELECT 1 FROM hours WHERE hours.ts=minutes.ts-minutes.ts%3600)""",(now-2*DAY,))
                self.db.execute('DELETE FROM hours WHERE ts<?',(hour-60*DAY,))
                self.db.execute('DELETE FROM events WHERE ts<?',(now-30*DAY,))
        self.batch.clear()
        if prune:
            if compact and self.db.execute('PRAGMA freelist_count').fetchone()[0] > 0:
                self.db.execute('VACUUM')
            self.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            self.prune_at = hour+HOUR

    def history(self, name, previous=False):
        seconds = RANGES[name]
        shift = seconds if previous else 0
        end = time.time()-shift
        start = end-seconds
        if name == '1h' and not previous:
            rows = (r for r in self.ring if r['ts'] >= start)
        else:
            rows = self.db.execute('SELECT * FROM minutes WHERE ts>=? AND ts<? ORDER BY ts', (start,end))
        width = seconds/900
        buckets = {}
        for row in rows:
            buckets.setdefault(int((row['ts']-start)/width),[]).append(row)
        return [aggregate(group,group[0]['ts']+shift) for group in buckets.values()]

    def _migrate_alerts(self):
        ids = {r.title:r.id for r in RULES if r.id not in ONE_SHOT}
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

    def alert(self, kind, item):
        with self.db:
            self.db.execute('INSERT INTO events VALUES(?,?,?)',(time.time(),kind,item['title']+' · '+item['detail']))
            if item['id'] not in ONE_SHOT:
                self._update_alert(kind,item)

    def open_alerts(self):
        return [dict(r) for r in self.db.execute('SELECT * FROM open_alerts')]

    def summary(self):
        rows = [r[0] for r in self.db.execute('SELECT ts FROM minutes ORDER BY ts')]
        if self.batch and (not rows or rows[-1]!=minute(self.batch[0]['ts'])):
            rows.append(minute(self.batch[0]['ts']))
        events = self.db.execute('SELECT ts,kind FROM events ORDER BY ts')
        result = uptime(rows, events, self.ring[-1]["ts"] if self.ring else time.time())
        result['monitor_s'] = time.time()-self.started
        return result

    def alerts(self):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM events WHERE kind IN ('alert_fire','alert_resolve') ORDER BY ts DESC LIMIT 100")]
