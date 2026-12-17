import json
import queue
import re
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .store import RANGES

ROOT = Path(__file__).resolve().parents[1]
STATIC = {'/':('index.html','text/html'), '/app.js':('app.js','text/javascript'),
          '/style.css':('style.css','text/css'),
          '/manifest.webmanifest':('manifest.webmanifest','application/manifest+json')}

MIME = {'.js':'text/javascript', '.woff2':'font/woff2', '.png':'image/png', '.svg':'image/svg+xml'}


def allowed_hosts(config, previous=()):
    hosts = {'localhost','127.0.0.1'}
    hosts.update(host.lower() for host in config.get('allowed_hosts',[]))
    try:
        status = subprocess.check_output(['tailscale','status','--json'],timeout=3,stderr=subprocess.DEVNULL)
        name = json.loads(status)['Self']['DNSName']
        if isinstance(name,str) and name.rstrip('.'):
            hosts.add(name.rstrip('.').lower())
            return hosts
    except (OSError,subprocess.SubprocessError,ValueError,KeyError,TypeError):
        pass
    return hosts.union(previous)


class Handler(BaseHTTPRequestHandler):
    def parse_request(self):
        if not super().parse_request():
            return False
        hosts = self.headers.get_all('Host',[])
        host = re.fullmatch(r'([a-zA-Z0-9.-]+)(?::[0-9]+)?',hosts[0]) if len(hosts)==1 else None
        if host and host[1].lower() not in self.server.allowed_hosts:
            self.server.refresh_hosts()
        if not host or host[1].lower() not in self.server.allowed_hosts:
            self.reply(b'',code=421)
            return False
        return True

    def reply(self, data, mime='application/json', code=200):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        binary = mime in ('font/woff2','image/png')
        self.send_header('Content-Type',mime if binary else mime+'; charset=utf-8')
        self.send_header('Content-Length',str(len(body)))
        cache = {'font/woff2':31536000,'image/png':86400,'image/svg+xml':86400}.get(mime)
        self.send_header('Cache-Control',f'public, max-age={cache}' if cache else 'no-store')
        self.send_header('Content-Security-Policy',"default-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        app = self.server.app
        if url.path in STATIC:
            name,mime = STATIC[url.path]
            return self.reply((ROOT/'web'/name).read_bytes(),mime)
        if re.fullmatch(r'/(js/[a-z-]+\.js|fonts/[a-z-]+\.woff2|icons/[a-z0-9-]+\.(?:png|svg))', url.path):
            path = ROOT/'web'/url.path[1:]
            if not path.is_file():
                return self.send_error(404)
            return self.reply(path.read_bytes(), MIME[path.suffix])
        if url.path == '/api/stream':
            return self.stream(app)
        with app.lock:
            if url.path == '/api/state':
                data = app.state()
            elif url.path == '/api/history':
                query = parse_qs(url.query)
                name = query.get('range',['1h'])[0]
                if name not in RANGES:
                    return self.send_error(400)
                data = app.store.history(name, previous=query.get('period')==['previous'])
            else:
                return self.send_error(404)
        self.reply(data)

    def stream(self, app):
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.send_header('Cache-Control','no-cache')
        self.end_headers()
        self.connection.settimeout(10)
        messages = queue.Queue(32)
        with app.lock:
            app.clients.add(messages)
            app.wake.set()
        try:
            while True:
                try:
                    payload = messages.get(timeout=15)
                except queue.Empty:
                    payload = b': heartbeat\n\n'
                self.wfile.write(payload)
        except OSError:
            pass
        finally:
            with app.lock:
                app.clients.remove(messages)
                app.wake.set()

    def do_POST(self):
        if self.path != '/api/off':
            return self.send_error(404)
        if self.headers.get('X-Homepulse-Action') != 'off':
            return self.send_error(403)
        self.reply({},code=202)
        self.wfile.flush()
        subprocess.run(['systemd-run','--user','--collect','--no-block',ROOT/'bin/homepulse','off'],check=True)


class Server(ThreadingHTTPServer):
    allowed_hosts = frozenset()

    def refresh_hosts(self, force=False):
        now = time.monotonic()
        if force or now-self.hosts_checked >= 60:
            self.hosts_checked = now
            self.allowed_hosts = allowed_hosts(self.app.config,self.allowed_hosts)


def server(app, port):
    http = Server((app.config.get('bind','127.0.0.1'),port), Handler)
    http.app = app
    http.refresh_hosts(force=True)
    return http
