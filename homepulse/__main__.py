import json
import logging
import platform
import queue
import signal
import sys
import threading
import time
import tomllib
from collections import deque
from pathlib import Path

from .alerts import Alerts, notify, oom_count
from .collect import collectors, journal, schedule
from .server import server
from .store import Store


class Monitor:
    def __init__(self, config, path):
        self.config = config
        self.store = Store(path)
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.clients = set()
        self.errors = deque(maxlen=200)
        self.alerts = Alerts()
        self.alerts.restore(self.store.open_alerts())
        self.notifications = queue.Queue()
        self.sample = {}
        self.disks = None
        self.unsaved = deque(maxlen=500)
        self.storage_failures = {}
        self.collectors = collectors(config.get('watched',[]),self.publish)
        self.started = time.monotonic()
        self.last_success = {}
        self.snapshots = {}
        try:
            self.oom = oom_count()
        except OSError:
            self.oom = 0
        self.ready = threading.Event()

    def send(self):
        while True:
            notify(self.config,*self.notifications.get())

    def stale(self):
        now = time.monotonic()
        stale = []
        for collector in self.collectors:
            interval = collector.interval(bool(self.clients))
            last = self.last_success.get(collector.name,self.started)
            if interval and now-last > 3*interval:
                stale.append(collector.name)
        return stale

    def state(self):
        snapshot = dict(apt_upgradable=None,procs_top_cpu=[],procs_top_mem=[],listening=[],sessions=[])
        for fields in self.snapshots.values():
            snapshot.update(fields)
        return dict(name=self.config.get("name") or platform.node(),sample=self.sample,snapshot=snapshot,stale=self.stale(),alerts=list(self.alerts.firing.values()),
                    pending=self.alerts.pending,uptime=self.store.summary(),errors=list(self.errors),
                    history=self.store.alerts(),oom_kills=self.oom)

    def broadcast(self, event, data):
        if not self.clients:
            return
        payload = f'event: {event}\ndata: {json.dumps(data)}\n\n'.encode()
        for client in self.clients:
            try:
                client.put_nowait(payload)
            except queue.Full:
                pass

    def storage_error(self, error):
        now = time.monotonic()
        message = f'Storage failure: {error}'
        self.storage_failures = {m:t for m,t in self.storage_failures.items() if now-t < 60}
        if message not in self.storage_failures:
            self.storage_failures[message] = now
            logging.exception('Storage failure')
            self.errors.append(dict(ts=time.time(),unit='homepulse',message=message))

    def persist(self, limit=50):
        for _ in range(min(limit,len(self.unsaved))):
            kind,item,ts = self.unsaved[0]
            try:
                self.store.alert(kind,item,ts)
            except Exception as error:
                self.storage_error(error)
                break
            self.unsaved.popleft()

    def publish(self, name, data):
        with self.lock:
            self.last_success[name] = time.monotonic()
            if name=='disks':
                self.disks = data
            elif name=='sample':
                self.sample = dict(data,disks=self.disks or [])
                try:
                    self.store.add(self.sample)
                except Exception as error:
                    self.storage_error(error)
                self.broadcast('sample',self.sample)
                self.ready.set()
                try:
                    count = oom_count()
                except OSError:
                    count = self.oom
                oom = count > self.oom
                self.oom = count
                state = dict(data,oom=oom,gap=self.store.gap)
                stale = self.stale()
                for source, fields in self.snapshots.items():
                    if source not in stale:
                        state.update(fields)
                if self.disks is not None and 'disks' not in stale:
                    state['disks'] = self.disks
                self.store.gap = 0
                for kind,item in self.alerts.evaluate(state,data['ts']):
                    if len(self.unsaved)==self.unsaved.maxlen:
                        dropped,old,ts = self.unsaved[0]
                        logging.error('Dropping unsaved %s for %s at %s',dropped,old['id'],ts)
                    self.unsaved.append((kind,item,data['ts']))
                    self.broadcast('alert',dict(kind=kind,**item))
                    if self.config.get('notifications',True):
                        self.notifications.put((kind,item))
                self.persist()
                if oom:
                    try:
                        self.store.event('oom',str(count))
                    except Exception as error:
                        self.storage_error(error)
            else:
                self.snapshots[name] = data
                self.broadcast('snapshot',data)


def main():
    home = Path.home()
    config = tomllib.loads((home/'.config/homepulse/config.toml').read_text())
    if sys.argv[1:]==['test-alert']:
        ok = notify(config,'alert_fire',dict(title='Test',detail='Notifications are working',severity='high'))
        sys.exit(0 if ok else 1)
    folder = home/'.local/share/homepulse'
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    app = Monitor(config,folder/'homepulse.db')
    http = server(app,config.get('port',8787))
    stop = threading.Event()
    signal.signal(signal.SIGTERM,lambda *_: stop.set())
    for fn,args in [(journal,(app.errors,)), (app.send,()),
                    (schedule,(app.collectors,lambda: bool(app.clients),app.wake,app.publish))]:
        threading.Thread(target=fn,args=args,daemon=True).start()
    app.ready.wait(5)
    threading.Thread(target=http.serve_forever,daemon=True).start()
    stop.wait()
    with app.lock:
        app.persist(limit=len(app.unsaved))
        try:
            app.store.flush()
        except Exception as error:
            app.storage_error(error)
        try:
            app.store.event('stop')
        except Exception as error:
            app.storage_error(error)


if __name__=='__main__':
    main()
