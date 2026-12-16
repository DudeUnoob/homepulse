import logging
import urllib.request
from pathlib import Path
from typing import NamedTuple


class Rule(NamedTuple):
    id: str
    title: str
    check: object
    for_seconds: int
    severity: str = 'high'


def disk(mount):
    def check(s):
        for d in s['disks']:
            if d['mount']==mount:
                free = d['free']/d['total']
                return free < .1, f'{free:.1%} free'
        return False, ''
    return check


def failed(s):
    units = sum(s.get('failed_units',{}).values(),[])
    return bool(units), ', '.join(units)


def missing(s):
    names = [w['name'] for w in s.get('watched',[]) if not w['up']]
    return bool(names), ', '.join(names)


RULES = [
    Rule('c_drive_low','Windows C: low space',disk('/mnt/c'),0),
    Rule('root_low','Linux low space',disk('/'),0),
    Rule('mem_high','Memory high',lambda s: (s['mem']['available'] < .1*s['mem']['total'],'Under 10% available'),300),
    Rule('swap_high','Swap high',lambda s: (s['mem']['swap_used'] > .8*s['mem']['swap_total'],'Over 80% used'),300),
    Rule('cpu_high','CPU high',lambda s: (s['cpu']['total'] > 95,'Over 95% used'),600),
    Rule('failed_units','Failed units',failed,60),
    Rule('watched_down','Process missing',missing,60),
    Rule('oom','Out of memory',lambda s: (s['oom'],'Kernel killed a process'),0),
    Rule('back_online','Back online',lambda s: (s['gap']>120,f"Offline for {s['gap']//60} minutes"),0),
]


class Alerts:
    def __init__(self, rules=RULES):
        self.rules = rules
        self.pending = {}
        self.firing = {}

    def restore(self, open_):
        for rule in self.rules:
            if rule.title in open_ and rule.id not in ('oom','back_online'):
                since, detail = open_[rule.title]
                self.firing[rule.id] = dict(id=rule.id,title=rule.title,detail=detail,since=since,severity=rule.severity)

    def evaluate(self, state, now):
        changes = []
        for rule in self.rules:
            key = rule.id
            active, detail = rule.check(state)
            if active and key in self.firing:
                self.firing[key]['detail'] = detail
            elif active:
                since = self.pending.setdefault(key,now)
                if now-since >= rule.for_seconds:
                    del self.pending[key]
                    item = dict(id=key,title=rule.title,detail=detail,since=since,severity=rule.severity)
                    self.firing[key] = item
                    changes.append(('alert_fire', item))
            if not active or key in ('oom','back_online'):
                self.pending.pop(key,None)
                if key in self.firing:
                    changes.append(('alert_resolve', self.firing.pop(key)))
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
