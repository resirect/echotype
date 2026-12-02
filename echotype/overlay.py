"""The captions as a web page, for an OBS browser source.

EchoType decides what to show, as in the window; the page only draws it (a
canvas port of ui/render.py) on a transparent background. Messages go out
over Server-Sent Events only when something changes, each with a clock (the
lyric position at a wall-clock time, the rate, playing or not) that the page
runs on in between, so the karaoke sweep stays smooth with few messages.

Privacy: the server listens on 127.0.0.1 only, answers only requests whose
Host is this computer (so a web page cannot reach it through DNS
rebinding), sends no CORS headers (other sites cannot read it), and sends
no song titles: only the words on screen. Requests are not logged.
"""
import json
import logging
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger('echotype.overlay')

DEFAULT_PORT = 47280
DATA = Path(__file__).resolve().parent / 'data'
PAGE = DATA / 'overlay.html'
FONT = DATA / 'fonts' / 'EchoTypeDisplay.ttf'
KEEPALIVE = 15        # seconds between comments that keep idle connections open
QUEUE = 32            # messages waiting per page before old ones are dropped
DRIFT = .04           # seconds the page's clock may be off before it is re-sent
RESYNC = 5.0          # re-send the clock at least this often while playing
HEADERS = {
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'Content-Security-Policy': "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                               "font-src 'self'; connect-src 'self'; img-src 'self' data:",
}


def address(port):
    return 'http://127.0.0.1:%d/' % port


class OverlayServer:
    """A small HTTP server in its own threads. ``publish`` is thread-safe."""

    def __init__(self, port=DEFAULT_PORT):
        self.port = port
        self.httpd = None
        self.thread = None
        self.clients = set()
        self.lock = threading.Lock()
        self.latest = None

    @property
    def running(self):
        return self.httpd is not None

    def start(self):
        """'' when listening, else why not (the port is taken, …)."""
        if self.httpd:
            return ''
        try:
            self.httpd = _Server(('127.0.0.1', self.port), _Handler)
        except OSError as error:
            log.warning('overlay: cannot listen on port %d: %s', self.port, error.strerror or error)
            return error.strerror or str(error)
        self.httpd.overlay = self
        if not self.port:
            self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, name='overlay', daemon=True)
        self.thread.start()
        log.info('overlay listening on port %d', self.port)
        return ''

    def stop(self):
        httpd, self.httpd = self.httpd, None
        if not httpd:
            return
        with self.lock:
            clients = list(self.clients)
            self.clients.clear()
        for client in clients:
            _offer(client, None)      # ends that page's event stream
        httpd.shutdown()
        httpd.server_close()
        log.info('overlay stopped')

    def publish(self, message):
        text = json.dumps(message, ensure_ascii=False, separators=(',', ':'))
        with self.lock:
            self.latest = text
            clients = list(self.clients)
        for client in clients:
            _offer(client, text)

    def connected(self):
        with self.lock:
            return len(self.clients)

    def _subscribe(self):
        client = queue.Queue(QUEUE)
        with self.lock:
            self.clients.add(client)
            latest = self.latest
        if latest:
            _offer(client, latest)
        return client

    def _unsubscribe(self, client):
        with self.lock:
            self.clients.discard(client)


def _offer(client, item):
    """Queue without blocking; a page that falls behind loses its oldest messages."""
    while True:
        try:
            client.put_nowait(item)
            return
        except queue.Full:
            try:
                client.get_nowait()
            except queue.Empty:
                pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _Handler(BaseHTTPRequestHandler):
    server_version = 'EchoType'
    sys_version = ''
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):   # never log what pages ask for
        pass

    def allowed(self):
        port = self.server.overlay.port
        host = (self.headers.get('Host') or '').strip().lower()
        return host in ('127.0.0.1:%d' % port, 'localhost:%d' % port, '[::1]:%d' % port)

    def send(self, status, body=b'', kind='text/plain; charset=utf-8'):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        for name, value in HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.allowed():
            self.send(403, b'forbidden\n')
            return
        path = self.path.split('?', 1)[0]
        if path in ('/', '/index.html'):
            self.send(200, PAGE.read_bytes(), 'text/html; charset=utf-8')
        elif path == '/font.ttf':
            self.send(200, FONT.read_bytes(), 'font/ttf')
        elif path == '/state':
            latest = self.server.overlay.latest or '{}'
            self.send(200, latest.encode(), 'application/json')
        elif path == '/events':
            self.events()
        elif path == '/favicon.ico':
            self.send(204)
        else:
            self.send(404, b'not found\n')

    def events(self):
        overlay = self.server.overlay
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.close_connection = True
        client = overlay._subscribe()
        try:
            self.wfile.write(b'retry: 2000\n\n')
            self.wfile.flush()
            while True:
                try:
                    item = client.get(timeout=KEEPALIVE)
                except queue.Empty:
                    self.wfile.write(b': still here\n\n')
                    self.wfile.flush()
                    continue
                if item is None:
                    return
                self.wfile.write(b'data: ' + item.encode() + b'\n\n')
                self.wfile.flush()
        except OSError:
            pass   # the page went away
        finally:
            overlay._unsubscribe(client)


class Feed:
    """Decides when the page needs a message: when what it shows changes, when
    play/pause or the rate changes, or when its clock would drift."""

    def __init__(self, server):
        self.server = server
        self.content = None
        self.clock = None
        self.sent = 0.0

    def update(self, content, position, playing, rate=1.0, now=None):
        now = time.time() if now is None else now
        rate = rate or 1.0
        need = content != self.content or self.clock is None
        if not need:
            base, at, was_playing, was_rate = self.clock
            predicted = base + (now - at) * was_rate if was_playing else base
            need = (playing != was_playing or rate != was_rate or abs(predicted - position) > DRIFT
                    or (playing and now - self.sent > RESYNC))
        if not need:
            return False
        self.content = content
        self.clock = (position, now, playing, rate)
        self.sent = now
        self.server.publish(dict(content, clock={'position': round(position, 3), 'at': round(now, 3),
                                                 'playing': bool(playing), 'rate': rate}))
        return True
