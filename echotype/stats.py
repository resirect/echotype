"""Listening stats (press I): time listened, lines sung along, most played songs.

Kept only on this computer, in stats.json in the data folder; never sent
anywhere and never written to the log. Songs are counted by artist and title,
so the same song from two players or files adds up.
"""
import datetime
import json
import time

from . import store
from .i18n import _

PLAY_AFTER = 30.0  # seconds of listening that count as a play (half of a shorter song)
SAVE_EVERY = 60.0


def today():
    return datetime.date.today().isoformat()


class Stats:
    def __init__(self, path=None):
        self.path = path or store.data_dir() / 'stats.json'
        try:
            self.data = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(self.data, dict):
                raise ValueError
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault('songs', {})
        self.data.setdefault('days', {})
        self.dirty = False
        self.saved_at = time.monotonic()
        self.heard = {}  # song -> seconds since it was last loaded (a play counts once)

    def loaded(self, label):
        """The player started this song (again): the next PLAY_AFTER seconds count a play."""
        self.heard.pop(label.lower(), None)

    def listened(self, label, seconds, lines, duration=0.0, day=None):
        if seconds <= 0:
            return
        day = day or today()
        key = label.lower()
        song = self.data['songs'].setdefault(key, {'label': label, 'seconds': 0.0, 'plays': 0, 'lines': 0})
        song['label'] = label
        song['seconds'] += seconds
        song['lines'] += lines
        song['last'] = day
        before = self.heard.get(key, 0.0)
        self.heard[key] = before + seconds
        need = min(PLAY_AFTER, duration / 2) if duration > 0 else PLAY_AFTER
        if before < need <= before + seconds:
            song['plays'] += 1
        totals = self.data['days'].setdefault(day, [0.0, 0])
        totals[0] += seconds
        totals[1] += lines
        self.dirty = True

    def totals(self, days=None, until=None):
        """(seconds, lines) over the last ``days`` days (all time when None)."""
        until = until or datetime.date.today()
        first = (until - datetime.timedelta(days=days - 1)).isoformat() if days else ''
        seconds = lines = 0
        for day, (s, n) in self.data['days'].items():
            if first <= day <= until.isoformat():
                seconds += s
                lines += n
        return seconds, lines

    def songs_since(self, days, until=None):
        until = until or datetime.date.today()
        first = (until - datetime.timedelta(days=days - 1)).isoformat()
        return sum(1 for s in self.data['songs'].values() if s.get('last', '') >= first)

    def top(self, count=10):
        songs = sorted(self.data['songs'].values(), key=lambda s: (-s['plays'], -s['seconds']))
        return [s for s in songs if s['plays'] or s['seconds'] >= 1][:count]

    def clear(self):
        self.data = {'songs': {}, 'days': {}}
        self.heard = {}
        self.dirty = True
        self.save(force=True)

    def save(self, force=False):
        if not self.dirty or (not force and time.monotonic() - self.saved_at < SAVE_EVERY):
            return
        try:
            store.atomic_write(self.path, json.dumps(self.data, ensure_ascii=False))
        except OSError:
            return
        self.dirty = False
        self.saved_at = time.monotonic()


def duration_text(seconds):
    minutes = int(seconds // 60)
    if minutes < 60:
        return _('%d min') % minutes
    return _('%d h %02d min') % (minutes // 60, minutes % 60)
