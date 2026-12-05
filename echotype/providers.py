"""Online lyric providers. Only metadata is sent; audio never leaves the machine.

* LRCLIB (open, default): line-timed LRC.
* Community sources (opt-in, unofficial endpoints, may break or change
  terms): NetEase YRC and Better Lyrics TTML, both often word-timed.
"""
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from . import HOMEPAGE, __version__
from .lrc import (durations_match, match_by_time, normalized, parse_lrc, parse_ttml, parse_yrc,
                  search_names, timing_fits, timing_kind, title_variants, with_second, words_only)
from .store import artist_text, atomic_write, cache_dir, duration as track_duration

USER_AGENT = 'EchoType/%s' % __version__ + (' (+%s)' % HOMEPAGE if HOMEPAGE else '')


@dataclass
class Result:
    text: str
    source: str
    instrumental: bool = False

    @property
    def word_timed(self):
        return timing_kind(self.text) == 'word'

    @property
    def plain(self):
        """Lyrics without timing: used only when no source has timed ones."""
        return not self.instrumental and timing_kind(self.text) == 'none'


class RateLimited(OSError):
    pass


def request(url, params=None, headers=None, timeout=8):
    if params:
        url += '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read(4 * 1024 * 1024))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        if exc.code == 429:
            raise RateLimited('rate limited; retry after %s s' % exc.headers.get('Retry-After', '?'))
        raise


# --- LRCLIB ---------------------------------------------------------------

def lrclib(title, artist, album, duration):
    variants = title_variants(title)
    plain = None  # untimed lyrics of the same recording, the last resort
    other = None  # lyrics of a version with another length (sped up, slowed): its words only
    for candidate in variants:
        params = {'track_name': candidate, 'artist_name': artist}
        if album:
            params['album_name'] = album
        if duration:
            params['duration'] = round(duration)
        data = request('https://lrclib.net/api/get', params)
        if data and data.get('instrumental'):
            return Result('', 'LRCLIB · instrumental', True)
        fits = data and timing_fits(data.get('syncedLyrics') or '', data.get('trackName'), title, duration)
        if data and data.get('syncedLyrics') and durations_match(data.get('duration'), duration) and fits:
            return Result(data['syncedLyrics'], 'LRCLIB')
        if (data and data.get('plainLyrics') and not plain and durations_match(data.get('duration'), duration)
                and fits):
            plain = data['plainLyrics']
        if data and not other and not (durations_match(data.get('duration'), duration) and fits):
            other = data.get('syncedLyrics') or data.get('plainLyrics')
    for candidate in variants:
        records = request('https://lrclib.net/api/search',
                          {'track_name': candidate, 'artist_name': artist}) or []
        matches = [r for r in records if r.get('syncedLyrics')
                   and normalized(r.get('trackName', '')) == normalized(candidate)
                   and normalized(r.get('artistName', '')) == normalized(artist)
                   and durations_match(r.get('duration'), duration)
                   and timing_fits(r['syncedLyrics'], r.get('trackName'), title, duration)]
        if matches:
            matches.sort(key=lambda r: (abs(float(r.get('duration') or duration or 0) - (duration or 0)),
                                       normalized(r.get('albumName', '')) != normalized(album or '')))
            return Result(matches[0]['syncedLyrics'], 'LRCLIB')
        if not other:
            other = next((r.get('syncedLyrics') or r.get('plainLyrics') for r in records
                          if (r.get('syncedLyrics') or r.get('plainLyrics'))
                          and normalized(r.get('trackName', '')) == normalized(candidate)
                          and normalized(r.get('artistName', '')) == normalized(artist)), None)
    if plain:
        return Result(plain, 'LRCLIB · plain')
    if other and words_only(other).strip():
        # The timing belongs to another length; the words are placed in this
        # recording by the aligner, like any lyrics without timing.
        return Result(words_only(other), 'LRCLIB · words of another version')
    raise LookupError('LRCLIB has no synced lyrics for this recording')


# --- community sources (opt-in) -------------------------------------------

def _match(found_title, found_artists, found_duration, title, artist, duration):
    titles = {normalized(v) for v in title_variants(title)}
    if normalized(found_title) not in titles:
        return None
    names = [normalized(a) for a in found_artists] + [normalized(', '.join(found_artists))]
    if normalized(artist) not in names and not any(n and n in normalized(artist) for n in names):
        return None
    if not durations_match(found_duration, duration):
        return None
    return (normalized(found_title) == normalized(title),
            -abs((found_duration or 0) - (duration or 0)))


def _netease_second(text, data):
    """NetEase's romanization, and its translation where that is readable
    (it is always Chinese)."""
    def part(name):
        return match_by_time(text, (data.get(name) or {}).get('lyric'))
    chinese = (os.environ.get('LC_ALL') or os.environ.get('LC_MESSAGES')
               or os.environ.get('LANG') or '').startswith('zh')
    return with_second(text, part('tlyric') if chinese else {}, part('romalrc'))


def netease(title, artist, album, duration):
    headers = {'Referer': 'https://music.163.com'}
    songs = []
    for endpoint in ('cloudsearch/pc', 'search/get/web'):
        try:
            data = request('https://music.163.com/api/' + endpoint,
                           {'s': artist + ' ' + title, 'type': 1, 'limit': 12, 'offset': 0}, headers)
            songs = ((data or {}).get('result') or {}).get('songs') or []
            if songs:
                break
        except (OSError, ValueError):
            continue
    candidates = []
    for song in songs:
        artists = [a.get('name', '') for a in (song.get('ar') or song.get('artists') or [])]
        seconds = float(song.get('dt') or song.get('duration') or 0) / 1000
        score = _match(song.get('name', ''), artists, seconds, title, artist, duration)
        if score and song.get('id'):
            candidates.append((score, song['id']))
    candidates.sort(reverse=True)
    line_result = None
    for _, song_id in candidates[:2]:
        data = request('https://music.163.com/api/song/lyric',
                       {'id': song_id, 'lv': 1, 'kv': 1, 'tv': -1, 'yv': 1, 'rv': -1}, headers) or {}
        body = (data.get('yrc') or {}).get('lyric')
        if body:
            try:
                return Result(_netease_second(parse_yrc(body), data), 'NetEase')
            except ValueError:
                pass
        body = (data.get('lrc') or {}).get('lyric')
        if body and parse_lrc(body) and not line_result:
            line_result = Result(_netease_second(body, data), 'NetEase')
    if line_result:
        return line_result
    raise LookupError('NetEase has no matching recording')


def better_lyrics(title, artist, album, duration):
    headers = {}
    if os.environ.get('ECHOTYPE_BETTER_LYRICS_KEY'):
        headers['X-API-Key'] = os.environ['ECHOTYPE_BETTER_LYRICS_KEY']
    data = request('https://lyrics-api.boidu.dev/getLyrics',
                   {'s': title, 'a': artist, 'al': album, 'd': round(duration or 0)}, headers)
    if not isinstance(data, dict) or not isinstance(data.get('ttml'), str):
        raise LookupError('Better Lyrics has no timed match')
    text, _ = parse_ttml(data['ttml'])
    return Result(text, 'Better Lyrics')


# --- orchestration --------------------------------------------------------

def _cache_path(metadata):
    import hashlib
    identity = json.dumps([metadata.get('xesam:title'), artist_text(metadata),
                           metadata.get('xesam:album'), round(track_duration(metadata))])
    return cache_dir() / 'providers' / (hashlib.sha256(identity.encode()).hexdigest()[:24] + '.json')


def fetch(metadata, community=False, budget=9.0):
    """Race providers; prefer word timing, accept line timing at the deadline.

    Returns a Result or raises LookupError.
    """
    title = str(metadata.get('xesam:title') or '').strip()
    artist = artist_text(metadata).strip()
    album = str(metadata.get('xesam:album') or '')
    seconds = track_duration(metadata)
    if not title:
        raise LookupError('The player did not report a song title')
    cache = _cache_path(metadata)
    try:
        saved = json.loads(cache.read_text())
        if saved.get('community', False) or not community or saved.get('word_timed'):
            return Result(saved['text'], saved['source'] + ' · cached', saved.get('instrumental', False))
    except (OSError, ValueError, KeyError):
        pass
    providers = [lrclib] + ([netease, better_lyrics] if community else [])
    events = queue.Queue()

    names = search_names(title, artist)

    def worker(provider):
        # Each provider tries the names in turn ("uploader / Artist - Song"
        # also as "Artist / Song"); the first that finds lyrics wins.
        error = None
        for name, who in names:
            try:
                events.put((provider, provider(name, who, album, seconds), None))
                return
            except Exception as exc:  # noqa: BLE001 - reported to the user
                error = error or '%s: %s' % (provider.__name__, exc)
        events.put((provider, None, error))
    for provider in providers:
        threading.Thread(target=worker, args=(provider,), daemon=True).start()
    deadline = time.monotonic() + budget
    pending, found, errors = len(providers), [], []
    while pending and time.monotonic() < deadline:
        try:
            provider, result, error = events.get(timeout=max(.01, deadline - time.monotonic()))
        except queue.Empty:
            break
        pending -= 1
        if result is None:
            errors.append(error)
            continue
        if result.word_timed or result.instrumental:
            found = [result]
            break
        found.append(result)
    timed = [r for r in found if not r.plain]
    found = timed or found  # plain lyrics only when nothing has timing
    if not found:
        raise LookupError('; '.join(errors) or 'No synced lyrics found')
    # Line-timed: LRCLIB is the most curated; otherwise first arrival.
    best = next((r for r in found if r.source == 'LRCLIB'), found[0])
    atomic_write(cache, json.dumps({'text': best.text, 'source': best.source,
                                    'instrumental': best.instrumental, 'community': community,
                                    'word_timed': best.word_timed}))
    return best
