import json
import logging
import queue
import signal
import sys
import threading
import time
import tomllib
from collections import deque
from pathlib import Path

from .alerts import Alerts, notify, oom_count
from .collect import journal, schedule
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
        self.unsaved = deque()
        self.snapshot = dict(apt_upgradable=None,procs_top_cpu=[],procs_top_mem=[],listening=[],sessions=[])
        self.oom = oom_count()
        self.ready = threading.Event()

    def send(self):
        while True:
            notify(self.config,*self.notifications.get())

    def state(self):
        return dict(sample=self.sample,snapshot=self.snapshot.copy(),alerts=list(self.alerts.firing.values()),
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
        logging.exception('Storage failure')
        self.errors.append(dict(ts=time.time(),unit='sysmon',message=f'Storage failure: {error}'))

    def persist(self):
        while self.unsaved:
            kind,item,ts = self.unsaved[0]
            try:
                self.store.alert(kind,item,ts)
            except Exception as error:
                self.storage_error(error)
                break
            self.unsaved.popleft()

    def publish(self, name, data):
        with self.lock:
            if name=='disks':
                self.disks = data
            elif name=='sample':
                self.sample = dict(data,disks=self.disks or [])
                count = oom_count()
                oom = count > self.oom
                self.oom = count
                state = dict(data,**self.snapshot,oom=oom,gap=self.store.gap)
                if self.disks is not None:
                    state['disks'] = self.disks
                self.store.gap = 0
                for kind,item in self.alerts.evaluate(state,data['ts']):
                    self.unsaved.append((kind,item,data['ts']))
                    self.broadcast('alert',dict(kind=kind,**item))
                    if self.config.get('notifications',True):
                        self.notifications.put((kind,item))
                self.broadcast('sample',self.sample)
                self.ready.set()
                self.persist()
                try:
                    if oom:
                        self.store.event('oom',str(count))
                    self.store.add(self.sample)
                except Exception as error:
                    self.storage_error(error)
            else:
                self.snapshot.update(data)
                self.broadcast('snapshot',data)


def main():
    home = Path.home()
    config = tomllib.loads((home/'.config/sysmon/config.toml').read_text())
    if sys.argv[1:]==['test-alert']:
        ok = notify(config,'alert_fire',dict(title='Test',detail='Notifications are working',severity='high'))
        sys.exit(0 if ok else 1)
    folder = home/'.local/share/sysmon'
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    app = Monitor(config,folder/'sysmon.db')
    http = server(app,config['port'])
    stop = threading.Event()
    signal.signal(signal.SIGTERM,lambda *_: stop.set())
    for fn,args in [(journal,(app.errors,)), (app.send,()),
                    (schedule,(config['watched'],lambda: bool(app.clients),app.wake,app.publish))]:
        threading.Thread(target=fn,args=args,daemon=True).start()
    app.ready.wait(5)
    threading.Thread(target=http.serve_forever,daemon=True).start()
    stop.wait()
    with app.lock:
        app.persist()
        app.store.flush()
        app.store.event('stop')


if __name__=='__main__':
    main()
