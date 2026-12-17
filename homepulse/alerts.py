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


def disk_rule(mount, label):
    def check(s):
        for d in s['disks']:
            if d['mount']==mount:
                if not d['total']:
                    raise ValueError(f'Unknown capacity for {mount}')
                free = d['free']/d['total']
                return free < .1, f'{free:.1%} free'
        return False, 'Mount removed'
    def clear(s):
        return all(d['mount']!=mount or (d['total'] and d['free']/d['total'] >= .11) for d in s['disks'])
    return Rule('disk_low:'+mount,label+' low space',check,0,clear)


def memory(s):
    available = s['mem']['available']/s['mem']['total']
    return available < .1, f'{available:.1%} available'


def swap(s):
    if not s['mem']['swap_total']:
        return False, 'Swap disabled'
    used = s['mem']['swap_used']/s['mem']['swap_total']
    return used > .8, f'{used:.1%} used'


def failed(s):
    units = [f'{scope}:{name}' for scope,names in s['failed_units'].items() for name in names]
    return frozenset(units), ', '.join(units) or 'No failed units'


def missing(s):
    names = [w['name'] for w in s['watched'] if not w['up']]
    return frozenset(names), ', '.join(names) or 'All processes running'


ONE_SHOT = {'oom','back_online'}

RULES = [
    Rule('mem_high','Memory high',memory,300,
         lambda s: s['mem']['available'] > .12*s['mem']['total']),
    Rule('swap_high','Swap high',swap,300,
         lambda s: not s['mem']['swap_total'] or s['mem']['swap_used'] < .75*s['mem']['swap_total']),
    Rule('cpu_high','CPU high',lambda s: (s['cpu']['total'] > 95,f"{s['cpu']['total']:.1f}% used"),600,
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
    members: frozenset = frozenset()


class Alerts:
    def __init__(self, rules=RULES):
        self.rules = list(rules)
        self.status = {r.id:Status() for r in rules}
        self.unknown_since = {}
        self.logged = set()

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
            if key.startswith('disk_low:') and key not in rules:
                rule = disk_rule(key.split(':',1)[1],item['title'].removesuffix(' low space'))
                self.rules.append(rule)
                rules[key] = rule
            if key in rules and key not in ONE_SHOT:
                members = frozenset(item['detail'].split(', ')) if not rules[key].clear else frozenset()
                if key=='failed_units':
                    members = frozenset(m if ':' in m else 'system:'+m for m in members)
                self.status[key] = Status('firing',item['since'],dict(item,severity=rules[key].severity,phase='firing'),members)

    def evaluate(self, state, now):
        changes = []
        if isinstance(state,dict):
            for entry in state.get('disks',[]):
                mount = entry['mount']
                key = 'disk_low:'+mount
                if key not in self.status:
                    self.rules.append(disk_rule(mount,entry.get('label',mount)))
                    self.status[key] = Status()
        for rule in self.rules:
            key = rule.id
            try:
                self._evaluate(rule,state,now,changes)
            except Exception:
                if key not in self.logged:
                    logging.exception('Alert rule %s unavailable',key)
                    self.logged.add(key)
                if self.status[key].phase in ('pending','clearing'):
                    self.unknown_since.setdefault(key,now)
        if isinstance(state,dict) and 'disks' in state:
            present = {'disk_low:'+d['mount'] for d in state['disks']}
            for key in tuple(self.status):
                if key.startswith('disk_low:') and key not in present and self.status[key].phase=='ok':
                    del self.status[key]
            self.rules = [r for r in self.rules if r.id in self.status]
        return changes

    def _evaluate(self, rule, state, now, changes):
        key = rule.id
        status = self.status[key]
        active, detail = rule.check(state)
        recovered = not active and (not rule.clear or rule.clear(state))
        if key in self.unknown_since:
            status = status._replace(since=status.since+now-self.unknown_since.pop(key))
        members = active if isinstance(active,frozenset) else frozenset()
        if status.phase in ('ok','pending'):
            if not active:
                self.status[key] = Status()
                return
            since = status.since if status.phase=='pending' else now
            if now-since < rule.for_seconds:
                self.status[key] = Status('pending',since)
                return
            item = dict(id=key,title=rule.title,detail=detail,since=since,severity=rule.severity,phase='firing')
            changes.append(('alert_fire',item))
            if key in ONE_SHOT:
                changes.append(('alert_resolve',item))
                self.status[key] = Status()
            else:
                self.status[key] = Status('firing',now,item,members)
            return

        if members:
            members |= status.members
            detail = ', '.join(sorted(members))
        item = dict(status.item,detail=detail,phase='clearing' if recovered else 'firing')
        if not recovered:
            if members - status.members:
                changes.append(('alert_fire',item))
            self.status[key] = Status('firing',now,item,members)
        else:
            since = status.since if status.phase=='clearing' else now
            if now-since < rule.clear_seconds:
                self.status[key] = Status('clearing',since,item,status.members)
            else:
                changes.append(('alert_resolve',item))
                self.status[key] = Status()


def oom_count():
    return next((int(r.split()[1]) for r in Path('/proc/vmstat').read_text().splitlines()
                 if r.startswith('oom_kill ')),0)


def request(config, kind, item):
    firing = kind=='alert_fire'
    headers = {'Title': ('homepulse: ' if firing else 'Resolved: ')+item['title'],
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
