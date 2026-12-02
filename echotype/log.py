"""A small local log, so a problem can be reported with more than a video.

Everything stays on this computer: ``$XDG_STATE_HOME/echotype/echotype.log``
(errors, tracebacks and what EchoType decided, never song or artist names),
plus ``crash.log`` for hard crashes (faulthandler). "Copy debug info" in the
settings puts a summary and the end of the log on the clipboard; nothing is
sent anywhere.
"""
import faulthandler
import fcntl
import logging
import logging.handlers
import os
import re
import sys
import threading
from pathlib import Path

LOGGER = logging.getLogger('echotype')
MAX_BYTES = 512 * 1024
_state = {'running': None, 'crashed_before': False, 'fault': None, 'lock': None}


QUOTED_PATH = re.compile(r"""(['"])(?:file://|~/|/)[^'"\n]*\1""")
ROOTS = r'(?:file://|(?:/home|/media|/mnt|/run/media|/srv|/tmp|~)/)'
# A media or lyrics file path, which may contain spaces: up to its extension.
MEDIA_PATH = re.compile(ROOTS + r"[^\n'\"]*?\.(?:mp3|flac|ogg|oga|opus|m4a|aac|wav|wma|aiff?|mka|webm|mp4|"
                        r"e?lrc|ttml|srt)\b", re.I)
BARE_PATH = re.compile(r"""(?<![\w'"/])""" + ROOTS + r"""[^\s'"]*[^\s'":,.;)]""")
URL = re.compile(r"""\b(https?://[^/\s'"]+)[^\s'"]*""")
LYRICS_FILE = re.compile(r'\bfile [^\n]*?\.(?:e?lrc|ttml|ya?ml|json|txt|srt)\b', re.I)  # 'file <name>' sources


def scrub(text):
    """Text safe to share: no song file names or paths, no URLs beyond the
    host, the home folder as ~. Python source paths stay (as ~/...) so
    tracebacks are still useful."""
    home = str(Path.home())

    def quoted(match):
        whole = match.group(0)
        inner = whole[1:-1]
        return whole if inner.endswith('.py') else whole[0] + '<path>' + whole[0]

    def bare(match):
        path = match.group(0)
        return path if path.endswith('.py') else '<path>'
    text = QUOTED_PATH.sub(quoted, str(text))
    text = MEDIA_PATH.sub('<path>', text)
    text = BARE_PATH.sub(bare, text)
    text = URL.sub(r'\1/…', text)
    text = LYRICS_FILE.sub('file', text)
    if len(home) > 1:
        text = text.replace(home, '~')
    return text


class _Scrubbing(logging.Formatter):
    def format(self, record):
        return scrub(super().format(record))


def state_dir():
    value = os.environ.get('XDG_STATE_HOME')
    base = Path(value) if value and os.path.isabs(value) else Path.home() / '.local/state'
    return base / 'echotype'


def log_path():
    return state_dir() / 'echotype.log'


def setup(version=''):
    """Start logging to the file and catch uncaught errors. Safe to call twice."""
    if _state['running']:
        return
    folder = state_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(log_path(), maxBytes=MAX_BYTES, backupCount=1,
                                                       encoding='utf-8')
    except OSError:
        handler = logging.StreamHandler()
    handler.setFormatter(_Scrubbing('%(asctime)s %(levelname)s %(name)s: %(message)s',
                                           '%Y-%m-%d %H:%M:%S'))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False

    # A marker that is removed on a clean exit: if it is still there at the
    # next start, the last run ended in a crash (or was killed). The running
    # instance holds a lock on it, so a second start (which only hands over
    # to the first) neither reports a crash nor removes the marker.
    marker = folder / 'running'
    _state['running'] = True
    try:
        existed = marker.exists() and marker.stat().st_size > 0
        lock = os.open(marker, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(lock)
            existed = False      # another EchoType is running
        else:
            os.ftruncate(lock, 0)
            os.write(lock, str(os.getpid()).encode())
            _state['lock'], _state['running'] = lock, marker
        _state['crashed_before'] = existed
    except OSError:
        pass
    try:
        crash = folder / 'crash.log'
        if crash.exists() and crash.stat().st_size > 64 * 1024:
            crash.unlink()
        _state['fault'] = open(crash, 'a', encoding='utf-8')
        faulthandler.enable(_state['fault'])
    except OSError:
        pass

    previous = sys.excepthook

    def excepthook(kind, value, tb):
        LOGGER.error('uncaught error', exc_info=(kind, value, tb))
        previous(kind, value, tb)
    sys.excepthook = excepthook

    def thread_hook(args):
        if args.exc_type is not SystemExit:
            LOGGER.error('uncaught error in thread %s', getattr(args.thread, 'name', '?'),
                         exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
    threading.excepthook = thread_hook
    LOGGER.info('EchoType %s started (Python %s)', version, sys.version.split()[0])
    if _state['crashed_before']:
        LOGGER.warning('the previous run did not close cleanly')


def crashed_before():
    return _state['crashed_before']


def finish():
    """Clean exit: remove the running marker."""
    marker = _state['running']
    if isinstance(marker, Path):
        try:
            marker.unlink()
        except OSError:
            pass
    if _state.get('lock') is not None:
        os.close(_state['lock'])
        _state['lock'] = None
    _state['running'] = None
    LOGGER.info('closed')


def tail(lines=80):
    """The last lines of the log (and of crash.log if it has anything)."""
    out = []
    for path in (state_dir() / 'crash.log', log_path()):
        try:
            text = path.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            continue
        if text:
            out.append('--- %s (last %d lines)' % (path.name, min(lines, len(text))))
            out.extend(text[-lines:])
    return scrub('\n'.join(out))
