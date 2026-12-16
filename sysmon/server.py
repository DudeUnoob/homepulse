import json
import queue
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .store import RANGES

ROOT = Path(__file__).resolve().parents[1]
STATIC = {'/':('index.html','text/html'), '/app.js':('app.js','text/javascript'),
          '/style.css':('style.css','text/css')}


class Handler(BaseHTTPRequestHandler):
    def reply(self, data, mime='application/json', code=200):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        app = self.server.app
        if url.path in STATIC:
            name,mime = STATIC[url.path]
            return self.reply((ROOT/'web'/name).read_bytes(),mime)
        if url.path == '/api/stream':
            return self.stream(app)
        with app.lock:
            if url.path == '/api/state':
                data = app.state()
            elif url.path == '/api/history':
                name = parse_qs(url.query).get('range',['1h'])[0]
                if name != '1h' and name not in RANGES:
                    return self.send_error(400)
                data = app.store.history(name)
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
        if self.headers.get('X-Sysmon-Action') != 'off':
            return self.send_error(403)
        self.reply({},code=202)
        self.wfile.flush()
        subprocess.run(['systemd-run','--user','--collect','--no-block',ROOT/'bin/sysmon','off'],check=True)


def server(app, port):
    http = ThreadingHTTPServer(('127.0.0.1',port), Handler)
    http.app = app
    return http
