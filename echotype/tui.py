"""EchoType in the terminal (`echotype` typed alone in one, or `--terminal`): the synced lyrics drawn
right in the terminal window, like cava, instead of opening a window.

It follows the same players and reads the same lyrics library and settings as
the window, so lyrics found or word-timed there show here too. It does not
time lyrics itself (the window does that); lyrics it finds online are saved to
the library like the window's. No GTK is loaded, so it also works over SSH.
"""
import bisect
import logging
import os
import shutil
import signal
import sys
import termios
import threading
import tty
import unicodedata

from gi.repository import GLib

from . import __version__, captions, lrc, providers, store
from . import log as eclog
from .i18n import _
from .player import PlayerWatcher, player_name

log = logging.getLogger('echotype.tui')

TICK_MS = 50         # redraw check while playing (word highlight)
IDLE_MS = 400        # while paused or nothing plays
SETTLE_MS = 300      # a new track is announced a few times while it opens
CONTEXT = 2          # lines shown above and below the sung one
SEEK = 5.0
SAVED_SOURCE = 'x-echotype-source'

ESC = '\x1b['
DIM, BOLD, RESET = ESC + '2m', ESC + '1m', ESC + '0m'


def width_of(text):
    """Columns ``text`` takes in a terminal (wide CJK characters take two)."""
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in 'WF' else 1
               for c in text)


def clip(text, columns):
    if width_of(text) <= columns:
        return text
    out, used = '', 0
    for c in text:
        w = width_of(c)
        if used + w > columns - 1:
            break
        out, used = out + c, used + w
    return out + '…'


def wrap(words, columns):
    """Words ([(time, word)]) in rows that fit ``columns``."""
    rows, row, used = [], [], 0
    for item in words:
        w = width_of(item[1])
        if row and used + 1 + w > columns:
            rows.append(row)
            row, used = [], 0
        row.append(item)
        used += w + (1 if used else 0)
    if row:
        rows.append(row)
    return rows


def clock(seconds):
    seconds = max(0, int(seconds))
    return '%d:%02d' % (seconds // 60, seconds % 60)


def accent(color, truecolor):
    """The caption colour from the settings as an ANSI colour."""
    try:
        r, g, b = (int(x) for x in color[:3])
    except (TypeError, ValueError):
        return BOLD
    if truecolor:
        return BOLD + ESC + '38;2;%d;%d;%dm' % (r, g, b)
    return BOLD


def with_header(text, source):
    lines = [line for line in text.splitlines() if not line.startswith('[%s:' % SAVED_SOURCE)]
    return '[%s:%s]\n' % (SAVED_SOURCE, source) + '\n'.join(lines) + '\n'


class Song:
    def __init__(self, metadata):
        self.metadata = metadata
        self.key = store.recording_key(metadata)
        self.duration = store.duration(metadata)
        self.title = metadata.get('xesam:title') or ''
        self.artist = store.artist_text(metadata)
        self.track = None
        self.status = _('Looking up lyrics…')


def screen(song, position, playing, player_name, size, sung_color):
    """The whole screen as a list of rows (without line endings)."""
    columns, rows = size
    columns = max(10, columns)
    out = []
    if song:
        title = song.title + (' — ' + song.artist if song.artist else '')
    else:
        title = ''
    name = player_name or ''
    head = clip(title, max(1, columns - width_of(name) - 3))
    gap = max(1, columns - width_of(head) - width_of(name))
    out.append(DIM + head + ' ' * gap + name + RESET)

    body = []
    track = song.track if song else None
    lines = track.lines if track else []
    if not song:
        body = [(DIM, _('Nothing is playing'))]
    elif not lines:
        body = [(DIM, song.status)]
    else:
        current = track.line_at(position)
        # Between lines: centre on the gap after the last line sung.
        anchor = current if current is not None else bisect.bisect_right(track.line_starts, position) - 1
        width = columns - 4
        for index in range(anchor - CONTEXT, anchor + CONTEXT + 1):
            if index == anchor and current is None:
                body.append((DIM, '♪'))
                continue
            if not 0 <= index < len(lines):
                body.append((None, ''))
                continue
            words = lines[index][3]
            for part in wrap(words, width) or [[]]:
                if index == current:
                    body.append(('line', [(w, at <= position) for at, w in part]))
                else:
                    body.append((DIM, ' '.join(w for _at, w in part)))
    top = max(1, (rows - 3 - len(body)) // 2)
    out.extend([''] * (top - 1))
    for style, content in body:
        if style == 'line':
            text = ' '.join(w for w, _sung in content)
            pad = max(0, (columns - width_of(text)) // 2)
            parts = [(sung_color if sung else '') + w + RESET for w, sung in content]
            out.append(' ' * pad + ' '.join(parts))
        else:
            content = clip(content, columns)
            pad = max(0, (columns - width_of(content)) // 2)
            out.append(' ' * pad + (style or '') + content + (RESET if style else ''))
    while len(out) < rows - 2:
        out.append('')
    out = out[:max(1, rows - 2)]

    duration = song.duration if song else 0
    left = clock(position) if song else ''
    right = clock(duration) if duration else ''
    bar = max(0, columns - width_of(left) - width_of(right) - 2)
    done = int(bar * min(1.0, position / duration)) if duration and bar else 0
    mark = '━' * done + DIM + '─' * (bar - done) + RESET
    out.append(left + ' ' + (mark if duration else ' ' * bar) + ' ' + right if song else '')
    keys = _('space pause · ←/→ seek · n/p next/previous · q quit')
    state = '' if playing or not song else _('paused') + ' · '
    status = (song.status + ' · ') if song and lines else ''
    out.append(DIM + clip(state + status + keys, columns) + RESET)
    return out


class Terminal:
    def __init__(self, settings):
        self.settings = settings
        self.loop = GLib.MainLoop()
        self.song = None
        self.settle_timer = None
        self.last = None
        self.size = shutil.get_terminal_size()
        self.truecolor = os.environ.get('COLORTERM', '') in ('truecolor', '24bit')
        self.watcher = PlayerWatcher(self.on_player, settings['pinned_player'])
        self.timer = None
        self.schedule(TICK_MS)

    # --- player -------------------------------------------------------------
    @property
    def player(self):
        return self.watcher.active

    def position(self):
        player = self.player
        if not player:
            return 0.0
        key = self.song.key if self.song else ''
        offset = (self.settings['global_offset'] + self.settings['player_offsets'].get(player.identity, 0.0)
                  + self.settings['song_offsets'].get(key, 0.0))
        return player.position() - offset

    def on_player(self, kind):
        player = self.player
        if kind in ('player', 'track'):
            metadata = player.metadata if player else {}
            if not metadata.get('xesam:title') and not metadata.get('xesam:url'):
                self.song = None
            elif not self.song or store.recording_key(metadata) != self.song.key:
                if self.settle_timer:
                    GLib.source_remove(self.settle_timer)
                self.settle_timer = GLib.timeout_add(SETTLE_MS, self._settled)
        self.draw()

    def _settled(self):
        self.settle_timer = None
        player = self.player
        metadata = player.metadata if player else {}
        if (metadata.get('xesam:title') or metadata.get('xesam:url')) and \
                (not self.song or store.recording_key(metadata) != self.song.key):
            self.load_song(metadata)
        self.draw()
        return False

    # --- lyrics ---------------------------------------------------------------
    def load_song(self, metadata):
        song = self.song = Song(metadata)
        text = store.read_library(metadata)
        if text:
            self.use_lyrics(song, text)
            return
        path, text = store.sidecar_lyrics(metadata)
        if text and path.suffix == '.ttml':
            try:
                text, _styles = lrc.parse_ttml(text)
            except (ValueError, SyntaxError):
                text = ''
        if text and lrc.parse_lrc(text):
            self.use_lyrics(song, lrc.split_bilingual(text))
            return
        community = self.settings['community_sources']

        def fetch():
            try:
                result, error = providers.fetch(metadata, community), None
            except Exception as exc:  # noqa: BLE001
                result, error = None, str(exc)
            GLib.idle_add(self.fetched, song, result, error)
        threading.Thread(target=fetch, daemon=True).start()

    def fetched(self, song, result, error):
        if song is not self.song:
            return False
        if error:
            log.info('no lyrics found: %s', error[:200])
            song.status = _('No lyrics found')
        elif result.instrumental:
            song.status = _('Instrumental')
        else:
            source = result.source.replace(' · cached', '')
            text = with_header(lrc.split_bilingual(result.text), source)
            store.save_library(song.metadata, text)
            self.use_lyrics(song, text)
        self.draw()
        return False

    def use_lyrics(self, song, text):
        kind = lrc.timing_kind(text)
        if kind == 'none':
            song.status = _('Lyrics without timing · open the EchoType window to time them')
            return
        rows = lrc.parse_lrc(text)
        song.track = captions.build(rows, song.duration, self.settings['words'],
                                    self.settings['manual_breaks'], upper=False)
        song.status = {'word': _('word timing'), 'mixed': _('mixed timing'),
                       'line': _('line timing')}[kind]
        log.info('lyrics: %s timing, %d lines', kind, len(song.track.lines))

    # --- drawing --------------------------------------------------------------
    def schedule(self, ms):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(ms, self._tick)

    def _tick(self):
        self.timer = None
        self.draw()
        playing = bool(self.player and self.player.playing)
        self.schedule(TICK_MS if playing and self.song and self.song.track else IDLE_MS)
        return False

    def draw(self, force=False):
        player = self.player
        song = None if self.settle_timer else self.song
        rows = screen(song, self.position(), bool(player and player.playing),
                      player_name(player.identity) if player else '',
                      (self.size.columns, self.size.lines),
                      accent(self.settings['color'], self.truecolor))
        if rows == self.last and not force:
            return
        self.last = rows
        sys.stdout.write(ESC + 'H' + (ESC + 'K\r\n').join(rows) + ESC + 'K' + ESC + 'J')
        sys.stdout.flush()

    def resized(self):
        self.size = shutil.get_terminal_size()
        self.draw(force=True)
        return True

    # --- keys -----------------------------------------------------------------
    def on_input(self, fd, _condition):
        try:
            data = os.read(fd, 64)
        except OSError:
            data = b''
        if not data:  # the terminal went away
            self.loop.quit()
            return False
        for key in self.keys(data):
            if key in ('q', 'Q', 'esc'):
                self.loop.quit()
            elif key == ' ':
                self.watcher.play_pause()
            elif key == 'right':
                self.watcher.seek_by(SEEK)
            elif key == 'left':
                self.watcher.seek_by(-SEEK)
            elif key in ('n', 'N'):
                self.watcher._call('Next')
            elif key in ('p', 'P'):
                self.watcher._call('Previous')
        return True

    @staticmethod
    def keys(data):
        text = data.decode(errors='ignore')
        i = 0
        while i < len(text):
            if text.startswith('\x1b[C', i) or text.startswith('\x1bOC', i):
                yield 'right'
                i += 3
            elif text.startswith('\x1b[D', i) or text.startswith('\x1bOD', i):
                yield 'left'
                i += 3
            elif text.startswith('\x1b[', i) or text.startswith('\x1bO', i):
                i += 3  # other arrows and keys: ignored
            elif text[i] == '\x1b':
                yield 'esc'
                i += 1
            else:
                yield text[i]
                i += 1

    def run(self):
        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        sys.stdout.write(ESC + '?1049h' + ESC + '?25l' + ESC + '2J')
        sys.stdout.flush()
        try:
            tty.setcbreak(fd)
            GLib.io_add_watch(fd, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self.on_input)
            for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, number, lambda: (self.loop.quit(), False)[1])
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGWINCH, self.resized)
            self.draw(force=True)
            self.loop.run()
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
            sys.stdout.write(RESET + ESC + '?25h' + ESC + '?1049l')
            sys.stdout.flush()


def main(argv=None):
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print('echotype --terminal needs a terminal', file=sys.stderr)
        return 2
    eclog.setup(__version__)
    try:
        app = Terminal(store.Settings())
    except GLib.Error as error:
        print('EchoType cannot follow players without a D-Bus session: %s' % error.message, file=sys.stderr)
        return 1
    try:
        app.run()
    finally:
        eclog.finish()
    return 0
