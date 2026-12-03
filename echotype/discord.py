"""Discord status (optional, off by default): "Listening to <song>" in the
user's Discord profile, through the Discord app's local IPC socket.

Needs an application ID from discord.com/developers (the application's name
is what Discord shows as the activity). Song titles and artists go to Discord;
nothing else does, and none of it is logged. A background thread does the
socket work; while Discord is closed it quietly retries.
"""
import json
import logging
import os
import socket
import struct
import threading
import time
import uuid

log = logging.getLogger(__name__)

MIN_GAP = 4.5     # Discord accepts about 5 status changes per 20 seconds
RETRY = 30.0      # seconds between connection attempts while Discord is closed
SUBDIRS = ('', 'app/com.discordapp.Discord', 'app/com.discordapp.DiscordCanary',
           'app/dev.vencord.Vesktop', '.flatpak/dev.vencord.Vesktop/xdg-run',
           '.flatpak/com.discordapp.Discord/xdg-run', 'snap.discord', 'snap.discord-canary')


def socket_paths(env=None):
    env = os.environ if env is None else env
    bases = [env.get(k) for k in ('XDG_RUNTIME_DIR', 'TMPDIR', 'TMP', 'TEMP')] + ['/tmp']
    paths = []
    for base in bases:
        if not base:
            continue
        for sub in SUBDIRS:
            for n in range(10):
                path = os.path.join(base, sub, 'discord-ipc-%d' % n)
                if path not in paths:
                    paths.append(path)
    return paths


def frame(op, payload):
    data = json.dumps(payload).encode()
    return struct.pack('<II', op, len(data)) + data


def text(value, limit=128):
    """Discord wants 2..128 characters in each text field."""
    value = ' '.join(str(value or '').split())
    if len(value) > limit:
        value = value[:limit - 1] + '…'
    if len(value) == 1:
        value += '\u2800'  # a blank Braille cell: visible as space, counts as a character
    return value


def activity(title, artist, line=None, position=None, duration=None, now=None):
    """The status for a playing song (a dict for SET_ACTIVITY)."""
    out = {'type': 2}  # "Listening to"
    details = text(title)
    if details:
        out['details'] = details
    state = text(line) or text(('by ' + artist) if artist else '')
    if state:
        out['state'] = state
    if position is not None and duration:
        start = round((now if now is not None else time.time()) - position)
        out['timestamps'] = {'start': start * 1000, 'end': round(start + duration) * 1000}
    return out


class Presence:
    def __init__(self, app_id, paths=None):
        self.app_id = str(app_id)
        self.paths = paths
        self.wanted = None
        self.changed = False
        self.running = True
        self.connected = False
        self.cond = threading.Condition()
        self.thread = threading.Thread(target=self._run, daemon=True, name='discord-status')
        self.thread.start()

    def set(self, wanted):
        """The status to show (None clears it). Repeats of the same status cost nothing."""
        with self.cond:
            if wanted != self.wanted:
                self.wanted, self.changed = wanted, True
                self.cond.notify()

    def stop(self, wait=1.0):
        with self.cond:
            self.running = False
            self.cond.notify()
        self.thread.join(wait)

    # --- background thread ---------------------------------------------------
    def _run(self):
        sock, sent_at, failed_at = None, 0.0, None
        while True:
            with self.cond:
                while self.running and not self.changed:
                    self.cond.wait()
                if not self.running:
                    break
            if sock is None and failed_at is not None:
                with self.cond:  # Discord closed: try again later, or sooner on stop()
                    self.cond.wait(max(0.0, failed_at + RETRY - time.monotonic()))
                    if not self.running:
                        break
            gap = sent_at + MIN_GAP - time.monotonic()
            if gap > 0:
                with self.cond:
                    self.cond.wait(gap)
                    if not self.running:
                        break
            with self.cond:
                wanted, self.changed = self.wanted, False
            if sock is None:
                sock = self._connect()
                if sock is None:
                    failed_at = time.monotonic()
                    with self.cond:
                        self.changed = True
                    continue
                failed_at = None
            try:
                self._send(sock, wanted)
                sent_at = time.monotonic()
            except (OSError, ValueError):
                self._close(sock)
                sock, failed_at = None, time.monotonic()
                with self.cond:
                    self.changed = True
        if sock is not None:
            try:
                self._send(sock, None)
            except (OSError, ValueError):
                pass
            self._close(sock)

    def _connect(self):
        for path in self.paths if self.paths is not None else socket_paths():
            if not os.path.exists(path):
                continue
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(5)
            try:
                sock.connect(path)
                sock.sendall(frame(0, {'v': 1, 'client_id': self.app_id}))
                op, data = self._receive(sock)
            except (OSError, ValueError):
                sock.close()
                continue
            if op == 1 and data.get('evt') == 'READY':
                self.connected = True
                log.info('Discord status connected')
                return sock
            sock.close()
            log.warning('Discord refused the status connection (code %s): check the application ID',
                        data.get('code'))
            return None
        return None

    def _close(self, sock):
        self.connected = False
        try:
            sock.close()
        except OSError:
            pass

    @staticmethod
    def _receive(sock):
        def exactly(size):
            data = b''
            while len(data) < size:
                chunk = sock.recv(size - len(data))
                if not chunk:
                    raise OSError('Discord closed the connection')
                data += chunk
            return data
        op, size = struct.unpack('<II', exactly(8))
        if size > 1 << 20:
            raise ValueError('oversized reply')
        return op, json.loads(exactly(size) or b'{}')

    def _send(self, sock, wanted):
        args = {'pid': os.getpid()}
        if wanted is not None:
            args['activity'] = wanted
        sock.sendall(frame(1, {'cmd': 'SET_ACTIVITY', 'args': args, 'nonce': str(uuid.uuid4())}))
        op, data = self._receive(sock)
        if op == 2:
            raise OSError('Discord closed the connection')
        if data.get('evt') == 'ERROR':
            log.warning('Discord did not accept the status (code %s)', (data.get('data') or {}).get('code'))
