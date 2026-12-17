import logging
import urllib.request
from pathlib import Path
from typing import Callable, Literal, NamedTuple


class Rule(NamedTuple):
    id: str
    title: str
    check: Callable
    for_seconds: int
    clear: Callable | None = None
    clear_seconds: int = 600
    severity: str = 'high'


def disk(mount):
    def check(s):
        for d in s['disks']:
            if d['mount']==mount:
                free = d['free']/d['total']
                return free < .1, f'{free:.1%} free'
        return False, ''
    def clear(s):
        return any(d['mount']==mount and d['free']/d['total'] >= .11 for d in s['disks'])
    return check, clear


def failed(s):
    units = sum(s.get('failed_units',{}).values(),[])
    return bool(units), ', '.join(units)


def missing(s):
    names = [w['name'] for w in s.get('watched',[]) if not w['up']]
    return bool(names), ', '.join(names)


c_drive, c_clear = disk('/mnt/c')
root, root_clear = disk('/')
ONE_SHOT = {'oom','back_online'}

RULES = [
    Rule('c_drive_low','Windows C: low space',c_drive,0,c_clear),
    Rule('root_low','Linux low space',root,0,root_clear),
    Rule('mem_high','Memory high',lambda s: (s['mem']['available'] < .1*s['mem']['total'],'Under 10% available'),300,
         lambda s: s['mem']['available'] > .12*s['mem']['total']),
    Rule('swap_high','Swap high',lambda s: (s['mem']['swap_used'] > .8*s['mem']['swap_total'],'Over 80% used'),300,
         lambda s: s['mem']['swap_used'] < .75*s['mem']['swap_total']),
    Rule('cpu_high','CPU high',lambda s: (s['cpu']['total'] > 95,'Over 95% used'),600,
         lambda s: s['cpu']['total'] < 90),
    Rule('failed_units','Failed units',failed,60),
    Rule('watched_down','Process missing',missing,60),
    Rule('oom','Out of memory',lambda s: (s['oom'],'Kernel killed a process'),0),
    Rule('back_online','Back online',lambda s: (s['gap']>120,f"Offline for {s['gap']//60} minutes"),0),
]


class Status(NamedTuple):
    phase: Literal['ok','pending','firing','clearing'] = 'ok'
    since: float = 0
    item: dict | None = None


class Alerts:
    def __init__(self, rules=RULES):
        self.rules = rules
        self.status = {r.id:Status() for r in rules}

    @property
    def pending(self):
        return [key for key,s in self.status.items() if s.phase=='pending']

    @property
    def firing(self):
        return {key:s.item for key,s in self.status.items() if s.phase in ('firing','clearing')}

    def restore(self, items):
        rules = {r.id:r for r in self.rules}
        for item in items:
            key = item['id']
            if key in rules and key not in ONE_SHOT:
                self.status[key] = Status('firing',item['since'],dict(item,severity=rules[key].severity))

    def evaluate(self, state, now):
        changes = []
        for rule in self.rules:
            key = rule.id
            status = self.status[key]
            active, detail = rule.check(state)
            if status.phase in ('ok','pending'):
                if not active:
                    self.status[key] = Status()
                    continue
                since = status.since if status.phase=='pending' else now
                if now-since < rule.for_seconds:
                    self.status[key] = Status('pending',since)
                    continue
                item = dict(id=key,title=rule.title,detail=detail,since=since,severity=rule.severity)
                changes.append(('alert_fire',item))
                if key in ONE_SHOT:
                    changes.append(('alert_resolve',item))
                    self.status[key] = Status()
                else:
                    self.status[key] = Status('firing',now,item)
                continue

            item = status.item
            if active:
                self.status[key] = Status('firing',now,dict(item,detail=detail))
            elif rule.clear and not rule.clear(state):
                self.status[key] = Status('firing',now,item)
            else:
                since = status.since if status.phase=='clearing' else now
                if now-since < rule.clear_seconds:
                    self.status[key] = Status('clearing',since,item)
                else:
                    changes.append(('alert_resolve',item))
                    self.status[key] = Status()
        return changes


def oom_count():
    return next((int(r.split()[1]) for r in Path('/proc/vmstat').read_text().splitlines()
                 if r.startswith('oom_kill ')),0)


def request(config, kind, item):
    firing = kind=='alert_fire'
    headers = {'Title': ('sysmon: ' if firing else 'Resolved: ')+item['title'],
               'Priority': item['severity'] if firing else 'default',
               'Tags': 'warning' if firing else 'white_check_mark'}
    return urllib.request.Request(config['ntfy_url'].rstrip('/')+'/'+config['ntfy_topic'],
                                  item['detail'].encode(), headers)


def notify(config, kind, item):
    try:
        with urllib.request.urlopen(request(config,kind,item),timeout=5):
            return True
    except Exception as error:
        logging.error('Notification failed (%s)',type(error).__name__)
        return False
