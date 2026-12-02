"""A small local log, so a problem can be reported with more than a video.

Everything stays on this computer: ``$XDG_STATE_HOME/echotype/echotype.log``
(errors, tracebacks and what EchoType decided, never song or artist names),
plus ``crash.log`` for hard crashes (faulthandler). "Copy debug info" in the
settings puts a summary and the end of the log on the clipboard; nothing is
sent anywhere.
"""
import faulthandler
import logging
import logging.handlers
import os
import sys
import threading
from pathlib import Path

LOGGER = logging.getLogger('echotype')
MAX_BYTES = 512 * 1024
_state = {'running': None, 'crashed_before': False, 'fault': None}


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
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s',
                                           '%Y-%m-%d %H:%M:%S'))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False

    # A marker that is removed on a clean exit: if it is still there at the
    # next start, the last run ended in a crash (or was killed).
    marker = folder / 'running'
    _state['crashed_before'] = marker.exists()
    try:
        marker.write_text(str(os.getpid()))
        _state['running'] = marker
    except OSError:
        _state['running'] = True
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
    return '\n'.join(out)
