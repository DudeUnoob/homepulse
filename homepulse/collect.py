import json
import logging
import os
import platform
import pwd
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import NamedTuple

PROC = Path('/proc')
HZ = os.sysconf('SC_CLK_TCK')
PAGE = os.sysconf('SC_PAGE_SIZE')


def command(*args):
    return subprocess.check_output(args, text=True, errors='replace', timeout=15).splitlines()


def memory(text):
    m = {k[:-1]: int(v)*1024 for k, v, *_ in map(str.split, text.splitlines())}
    return dict(total=m['MemTotal'], available=m['MemAvailable'],
                used=m['MemTotal']-m['MemAvailable'], cached=m['Cached'],
                buffers=m['Buffers'], swap_total=m['SwapTotal'],
                swap_used=m['SwapTotal']-m['SwapFree'])


def cpu_rows(text):
    return [list(map(int, row.split()[1:9])) for row in text.splitlines() if row.startswith('cpu')]


def cpu_percent(rows, old):
    cores = []
    for i, row in enumerate(rows):
        delta = [a-b for a, b in zip(row, old[i] if i < len(old) else row)]
        scale = 100/max(1, sum(delta))
        cores.append(round((sum(delta)-delta[3]-delta[4])*scale, 2))
        if i == 0:
            wait, steal = delta[4]*scale, delta[7]*scale
    return dict(total=cores[0], per_core=cores[1:], iowait=wait, steal=steal)


def pressure(name):
    try:
        return float((PROC/'pressure'/name).read_text().split()[1].split('=')[1])
    except (OSError, IndexError, ValueError):
        return None


def network(text):
    return {name.strip(): list(map(int, values.split()))
            for name, values in (line.split(':') for line in text.splitlines()[2:])}


def disk_stats(text):
    return {r[2]: (int(r[5])*512, int(r[9])*512) for r in map(str.split, text.splitlines())
            if not r[2].startswith(('ram', 'loop')) and (Path('/sys/block')/r[2]).exists()}


VIRTUAL = set("""tmpfs devtmpfs overlay squashfs proc sysfs cgroup cgroup2 devpts rootfs
    ramfs autofs debugfs securityfs tracefs pstore efivarfs bpf rpc_pipefs nfsd binfmt_misc
    fusectl fuse.portal fuse.gvfsd-fuse mqueue configfs hugetlbfs nsfs selinuxfs""".split())


def mounts(text, wsl):
    for line in text.splitlines():
        source, path, kind, *_ = line.split()
        mount = re.sub(r'\\([0-7]{3})',lambda m: chr(int(m[1],8)),path)
        if kind in VIRTUAL or source in ('none','drivers') or mount.startswith('/snap/'):
            continue
        if wsl and (mount=='/init' or mount.startswith(('/usr/lib/wsl/','/mnt/wslg','/usr/src/'))):
            continue
        label = 'Windows C:' if wsl and mount=='/mnt/c' else None
        yield dict(mount=mount,label=label)


def disks(configured=None):
    automatic = configured is None
    if automatic:
        wsl = 'microsoft' in (PROC/'version').read_text().lower()
        configured = mounts((PROC/'self/mounts').read_text(errors='replace'),wsl)
    result = []
    seen = set()
    for entry in configured:
        mount = entry['mount']
        try:
            device = os.stat(mount).st_dev
            if device in seen:
                continue
            total, used, free = shutil.disk_usage(mount)
        except OSError:
            continue
        if automatic and total < 1024**3:
            continue
        seen.add(device)
        label = entry.get('label') or ('System' if mount=='/' else mount)
        result.append(dict(mount=mount,label=label,total=total,used=used,free=free))
    return result


class Fast:
    def __init__(self):
        self.previous = self.read()

    def read(self):
        return (time.monotonic(), time.process_time(), cpu_rows((PROC/'stat').read_text()),
                network((PROC/'net/dev').read_text()), disk_stats((PROC/'diskstats').read_text()))

    def __call__(self):
        then, cost, cores, net, io = self.previous
        self.previous = self.read()
        now, current, rows, interfaces, devices = self.previous
        elapsed = now-then

        def rate(values, old, index):
            return round(max(0, values[index]-old[index])/elapsed)

        return dict(ts=time.time(), cpu=cpu_percent(rows, cores), load=os.getloadavg(),
                    mem=memory((PROC/'meminfo').read_text()),
                    psi={k: pressure(k) for k in ('cpu', 'memory', 'io')},
                    net=[dict(iface=k, rx_bps=rate(v, net.get(k,v), 0),
                              tx_bps=rate(v, net.get(k,v), 8), rx_err=v[2], tx_err=v[10],
                              drops=v[3]+v[11]) for k,v in interfaces.items()],
                    diskio=[dict(dev=k, read_bps=rate(v, io.get(k,v), 0),
                                 write_bps=rate(v, io.get(k,v), 1)) for k,v in devices.items()],
                    self=dict(cpu_pct=100*(current-cost)/elapsed,
                              rss=int((PROC/'self/statm').read_text().split()[1])*PAGE))


def processes():
    for path in PROC.iterdir():
        if not path.name.isdigit():
            continue
        try:
            name, _, tail = (path/'stat').read_text(errors='replace').rpartition(')')
            fields = tail.split()
            yield path, name.split('(', 1)[1], fields
        except OSError:
            continue


class Top:
    def __init__(self):
        self.previous = {}
        self.then = time.monotonic()

    def __call__(self):
        now = time.monotonic()
        current, rows = {}, []
        for path, name, fields in processes():
            key = (path.name, fields[19])
            ticks = current[key] = int(fields[11])+int(fields[12])
            cpu = (ticks-self.previous.get(key,ticks))*100/HZ/(now-self.then)
            rows.append(dict(pid=int(path.name), name=name, cpu_pct=cpu, rss=int(fields[21])*PAGE))
        self.previous, self.then = current, now
        cpu, mem = [sorted(rows, key=lambda r: r[k], reverse=True)[:10] for k in ('cpu_pct','rss')]
        for row in cpu+mem:
            path = PROC/str(row['pid'])
            try:
                row.update(user=pwd.getpwuid(path.stat().st_uid).pw_name,
                           cmdline=(path/'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace'))
            except (OSError, KeyError):
                row.update(user='?', cmdline='')
        return dict(procs_top_cpu=cpu, procs_top_mem=mem)


def info():
    ips = ' '.join(command('hostname','-I')).split()
    uptime = float((PROC/'uptime').read_text().split()[0])
    model = next((r.split(':',1)[1].strip() for r in (PROC/'cpuinfo').read_text().splitlines()
                  if r.startswith('model name')), platform.machine())
    return dict(hostname=platform.node(), os=platform.freedesktop_os_release()['PRETTY_NAME'],
                kernel=platform.release(), cpu_model=model, ips=ips, uptime_s=uptime,
                boot_time=time.time()-uptime, tailscale_ip=next((ip for ip in ips if ip.startswith('100.')),None))


def services(names):
    system = {}
    for scope in ('system','user'):
        system[scope] = [r.split()[0] for r in command('systemctl','--'+scope,'--failed',
                                                       '--plain','--no-legend','--no-pager') if r.strip()]
    machine = info()
    found = {}
    for path, name, fields in processes():
        if name in names and fields[0] != 'Z':
            found.setdefault(name, (int(path.name), machine['boot_time']+int(fields[19])/HZ))
    return dict(info=machine, failed_units=system,
                watched=[dict(name=n,up=n in found,pid=found.get(n,(None,None))[0],
                              since=found.get(n,(None,None))[1]) for n in names])


def connections():
    ports = []
    for line in command('ss','-lntupH'):
        row = line.split(maxsplit=6)
        addr, port = row[4].rsplit(':',1)
        ports.append(dict(proto=row[0], addr=addr, port=int(port),
                          process=row[6].split('"')[1] if len(row)>6 and '"' in row[6] else ''))
    return dict(listening=ports, sessions=command('who'))


def updates():
    check = '/usr/lib/update-notifier/apt-check'
    if os.path.exists(check):
        result = subprocess.run([check], capture_output=True, text=True, timeout=180, check=True)
        return int(result.stderr.split(';')[0])
    if not shutil.which('apt'):
        return None
    result = subprocess.check_output(['apt','list','--upgradable'], text=True, timeout=180)
    return sum('/' in line for line in result.splitlines())


def journal(errors):
    with subprocess.Popen(['journalctl','-f','-p','err','-o','json','-n','50'],
                          stdout=subprocess.PIPE, text=True) as proc:
        for line in proc.stdout:
            entry = json.loads(line)
            errors.append(dict(ts=int(entry['__REALTIME_TIMESTAMP'])/1e6,
                               unit=entry.get('_SYSTEMD_UNIT', entry.get('SYSLOG_IDENTIFIER','')),
                               message=str(entry.get('MESSAGE',''))[:4096]))


class Collector(NamedTuple):
    name: str
    interval_viewing: int
    interval_idle: int | None
    fn: object

    def interval(self, viewing):
        return self.interval_viewing if viewing else self.interval_idle


def collectors(config, publish):
    def apt():
        try:
            publish('apt', dict(apt_upgradable=updates()))
        except (OSError, ValueError, subprocess.SubprocessError):
            logging.exception('apt check')

    return [
        Collector('disks',5,60,lambda: disks(config.get('disks'))),
        Collector('services',15,30,lambda: services(config.get("watched",[]))),
        Collector('processes',3,None,Top()),
        Collector('connections',10,None,connections),
        Collector('apt',21600,21600,lambda: threading.Thread(target=apt,daemon=True).start()),
        Collector('sample',1,10,Fast()),
    ]


def schedule(registry, viewing, wake, publish):
    last = {}
    while True:
        wake.clear()
        active = viewing()
        delay = 60
        for collector in registry:
            name = collector.name
            interval = collector.interval(active)
            if interval is None:
                continue
            now = time.monotonic()
            if now >= last.get(name, -float('inf')) + interval:
                last[name] = now
                try:
                    data = collector.fn()
                    if data is not None:
                        if name=='sample':
                            data['interval'] = interval
                        publish(name, data)
                except Exception:
                    logging.exception('collector %s', name)
            delay = min(delay, last[name]+interval-time.monotonic())
        wake.wait(delay)
