"""XDG paths, settings, recording identity and the lyric library.

The library layout (``Artist - Song/Artist - Song --<key12>.lrc``) and the
recording key are compatible with EchoType 1.x, so existing files load.
"""
import hashlib
import json
import os
import re
import tempfile
import urllib.parse
from pathlib import Path


def _xdg(variable, fallback):
    value = os.environ.get(variable)
    return Path(value) if value and os.path.isabs(value) else Path.home() / fallback


def config_dir():
    return _xdg('XDG_CONFIG_HOME', '.config') / 'echotype'


def data_dir():
    return _xdg('XDG_DATA_HOME', '.local/share') / 'echotype'


def cache_dir():
    return _xdg('XDG_CACHE_HOME', '.cache') / 'echotype'


def library_dir():
    return data_dir() / 'lyrics'


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        handle.write(text)
    os.replace(tmp, path)


# --- settings -----------------------------------------------------------

DEFAULTS = {
    'width': 900, 'height': 400, 'fullscreen': False,
    'opacity': .82, 'font': 'EchoType Display', 'text_scale': .3, 'letter_width': .72,
    'color': [192, 191, 188], 'saved_colors': [],
    'words': 2, 'manual_breaks': True, 'show_music': True, 'music_scale': .55, 'show_progress': True,
    'fade_seconds': .12, 'motion_seconds': .18, 'motion_distance': 8,
    'global_offset': 0.0,          # seconds; + shows lyrics later (audio latency)
    'song_offsets': {},            # recording key -> seconds
    'player_offsets': {},          # player (MPRIS name) -> seconds, e.g. one with a long buffer
    'caption_mode': 'words',       # words (a few big words) | line (whole line, karaoke sweep)
    'language': '',                # '' = the system's; see i18n.LANGUAGES
    'pinned_player': '',           # '' = follow whichever player is playing
    'community_sources': False,    # NetEase / Better Lyrics (unofficial, opt-in)
    'auto_align': True,            # align line-timed lyrics when the pack is installed
    'keep_stats': True,            # listening stats on this computer only (press I)
    'discord': False,              # song in the Discord status (sends titles to Discord)
    'discord_app_id': '',          # from discord.com/developers, see discord.py
    'discord_line': False,         # the line being sung instead of the artist
    'align_python': '',            # override interpreter for the alignment pack
    'sync_check': True,            # measure player latency against the speakers (local files)
    'capture_streams': False,      # record system output to align streamed songs
    'use_gpu': False,              # align on an NVIDIA card when the pack supports it
    'english_model': 'accurate',   # 'accurate' (HuBERT Large, 1.2 GB) or 'fast' (wav2vec2 Base, 0.36 GB)
    'download_models': False,      # fetch non-English aligner models (~1.2 GB each) when needed
    'transcribe_missing': False,   # Whisper-transcribe local songs that have no lyrics anywhere
    'whisper_model': 'small',
    'color_mode': 'manual',        # manual | album | wallpaper | accent
    'color_style': 'balanced',
    'wallpaper_image': '',         # chosen image; '' = detect the desktop wallpaper
    'size_preset': '',
    'welcomed': False,             # first song has played; the welcome guide is no longer shown
    'widget': False,               # start as a desktop widget (key W)
    'widget_layer': 'top',         # top (above windows) | desktop (behind them)
    'widget_position': 'bottom',   # see ui/widget.py POSITIONS
    'widget_width': 700, 'widget_height': 150, 'widget_margin': 40,
    'widget_opacity': .35,         # backdrop behind the words; 0 = none
    'overlay': False,              # serve the words as a page for an OBS browser source
    'overlay_port': 47280,         # on 127.0.0.1 only
    'overlay_position': 'bottom',  # top | center | bottom of the browser source
    'overlay_scale': .16,          # text height as a share of the browser source height
    'overlay_shadow': True,        # soft shadow, so the words read over any picture
    'second_line': 'off',          # off | translation | romanized, under the caption (key Y)
    'prealign': False,             # time the music folder in the background (on mains power)
    'check_updates': True,         # tell when a new version is out (Flatpak portal / GitHub)
    'update_checked': 0.0,         # time of the last GitHub check
    'update_latest': {},           # {'version', 'url'} found then
    'update_dismissed': '',        # version whose notice was closed
    'update_notified': '',         # version a desktop notification was sent for
}


class Settings(dict):
    def __init__(self, path=None):
        super().__init__(DEFAULTS)
        self.path = Path(path) if path else config_dir() / 'settings.json'
        self.listeners = []  # called after every save, e.g. to show the new value in settings
        try:
            saved = json.loads(self.path.read_text())
            self.update({k: v for k, v in saved.items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def save(self):
        atomic_write(self.path, json.dumps(self, indent=2, sort_keys=True))
        for listener in list(self.listeners):
            listener()

    def set(self, key, value):
        self[key] = value
        self.save()

    def reset(self):
        keep = {k: self[k] for k in ('song_offsets', 'player_offsets', 'align_python')}
        self.clear()
        self.update(DEFAULTS)
        self.update(keep)
        self.save()


# --- recording identity -------------------------------------------------

def local_audio(metadata):
    url = metadata.get('xesam:url') or ''
    if not url.startswith('file:'):
        return None
    parsed = urllib.parse.urlparse(url)
    if parsed.netloc not in ('', 'localhost'):
        return None
    path = Path(urllib.parse.unquote(parsed.path))
    return path if path.is_file() else None


def artist_text(metadata):
    artists = metadata.get('xesam:artist') or []
    return ', '.join(artists) if isinstance(artists, (list, tuple)) else str(artists)


def duration(metadata):
    try:
        return max(0.0, float(metadata.get('mpris:length') or 0) / 1e6)
    except (TypeError, ValueError):
        return 0.0


def recording_key(metadata):
    """Same identity as EchoType 1.x: metadata + local file fingerprint."""
    path = local_audio(metadata)
    fingerprint = None
    if path:
        stat = path.stat()
        fingerprint = (str(path), stat.st_size, stat.st_mtime_ns)
    artists = metadata.get('xesam:artist')
    if isinstance(artists, tuple):
        artists = list(artists)
    identity = [metadata.get('xesam:url'), metadata.get('xesam:title'),
                artists, metadata.get('mpris:length'), fingerprint]
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def song_label(metadata):
    artist = artist_text(metadata)
    title = metadata.get('xesam:title') or 'Unknown'
    return (artist + ' - ' if artist else '') + str(title)


def library_path(key, metadata, root=None):
    label = re.sub(r'[^\w .()-]', '_', song_label(metadata)).strip(' .')[:120] or 'Lyrics'
    return (root or library_dir()) / label / (label + ' --' + key[:12] + '.lrc')


def find_library(key, root=None):
    root = root or library_dir()
    if not root.is_dir():
        return None
    matches = sorted(root.glob('*/* --%s.lrc' % key[:12]), key=lambda p: p.stat().st_mtime)
    return matches[-1] if matches else None


def _audio_id(metadata):
    path = local_audio(metadata)
    if not path:
        return None
    stat = path.stat()
    return '%s|%d|%d' % (path, stat.st_size, stat.st_mtime_ns)


def _index_path():
    return data_dir() / 'audio-index.json'


def _index(update=None):
    try:
        index = json.loads(_index_path().read_text())
    except (OSError, ValueError):
        index = {}
    if update:
        index.update(update)
        atomic_write(_index_path(), json.dumps(index, indent=1))
    return index


def _length_tag(path):
    try:
        head = path.read_text(encoding='utf-8', errors='replace')[:400]
    except OSError:
        return None
    match = re.search(r'^\[length:\s*(\d+):(\d+(?:\.\d+)?)\]', head, re.M)
    return int(match[1]) * 60 + float(match[2]) if match else None


def locate_library(metadata, root=None):
    """Find this recording's lyrics even if another player reports other metadata."""
    root = root or library_dir()
    path = find_library(recording_key(metadata), root)
    if path:
        return path
    audio = _audio_id(metadata)
    if audio:
        known = _index().get(audio)
        if known and Path(known).is_file():
            return Path(known)
    folder = root / (re.sub(r'[^\w .()-]', '_', song_label(metadata)).strip(' .')[:120] or 'Lyrics')
    candidates = sorted(folder.glob('*.lrc'), key=lambda p: p.stat().st_mtime) if folder.is_dir() else []
    seconds = duration(metadata)
    if seconds:
        tagged = [(p, _length_tag(p)) for p in candidates]
        if any(length for _, length in tagged):
            candidates = [p for p, length in tagged if length and abs(length - seconds) <= 2.5]
    if candidates:
        if audio:
            _index({audio: str(candidates[-1])})
        return candidates[-1]
    return None


def read_library(metadata, root=None):
    path = locate_library(metadata, root)
    if path:
        try:
            return path.read_text(encoding='utf-8')
        except OSError:
            return None
    return None


TRANSCRIBED = 'transcribed by Whisper'


def words_from_same_song(metadata, root=None):
    """(words, folder name) of this song's lyrics from another recording in
    the library (the original of a sped-up upload, another rip), or None.
    Only the words fit: the aligner places them in this recording.
    Transcriptions are skipped; they are what this is meant to avoid."""
    from . import lrc  # not at the top: lrc loads i18n, which reads the settings from here
    root = root or library_dir()
    if not root.is_dir():
        return None
    names = lrc.search_names(str(metadata.get('xesam:title') or ''), artist_text(metadata))
    own = ' --%s.lrc' % recording_key(metadata)[:12]
    for folder in sorted(root.iterdir(), key=lambda p: p.name):
        if not folder.is_dir() or not lrc.same_song(folder.name, names):
            continue
        for path in sorted(folder.glob('*.lrc'), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.name.endswith(own):
                continue
            try:
                text = path.read_text(encoding='utf-8')
            except OSError:
                continue
            if lrc.tags(text).get('x-echotype-source', '').startswith(TRANSCRIBED):
                continue
            words = lrc.words_only(text)
            if len(words.splitlines()) >= 3:
                return words, folder.name
    return None


def _keep_version(key, text):
    history = data_dir() / 'history' / key[:12]
    history.mkdir(parents=True, exist_ok=True)
    stamp = len(list(history.glob('*.lrc')))
    atomic_write(history / ('%03d.lrc' % stamp), text)


def save_library(metadata, text, root=None):
    key = recording_key(metadata)
    old = locate_library(metadata, root)
    path = library_path(key, metadata, root)
    if old and old != path and not artist_text(metadata) and ' - ' in old.parent.name:
        # A player that only knows the file name (mpv, untagged files) found
        # lyrics filed as "Artist - Title": keep that name, so players without
        # a local file (Spotify, browsers) still find them by artist and title.
        # This player finds them again through the audio index.
        path = old
    replaced = old if old and old.is_file() else (path if path.exists() else None)
    if replaced:
        # Keep the previous version so a bad automatic result can be undone,
        # also when the lyrics move to a new name (another player's metadata).
        previous = replaced.read_text(encoding='utf-8', errors='replace')
        if previous != text:
            _keep_version(key, previous)
    if old and old != path:
        old.unlink(missing_ok=True)
        try:
            old.parent.rmdir()  # only succeeds when the folder is now empty
        except OSError:
            pass
    atomic_write(path, text)
    audio = _audio_id(metadata)
    if audio:
        _index({audio: str(path)})
    return path


def library_entries(root=None):
    """All library files, newest first."""
    root = root or library_dir()
    if not root.is_dir():
        return []
    return sorted(root.glob('*/*.lrc'), key=lambda p: p.stat().st_mtime, reverse=True)


def delete_library(path):
    """Remove a library file, keeping a copy in history/deleted."""
    path = Path(path)
    trash = data_dir() / 'history' / 'deleted'
    trash.mkdir(parents=True, exist_ok=True)
    atomic_write(trash / path.name, path.read_text(encoding='utf-8', errors='replace'))
    path.unlink(missing_ok=True)
    try:
        path.parent.rmdir()
    except OSError:
        pass


def undo_library(metadata, root=None):
    key = recording_key(metadata)
    history = data_dir() / 'history' / key[:12]
    versions = sorted(history.glob('*.lrc')) if history.is_dir() else []
    if not versions:
        return None
    text = versions[-1].read_text(encoding='utf-8')
    atomic_write(locate_library(metadata, root) or library_path(key, metadata, root), text)
    versions[-1].unlink()
    return text


def sidecar_lyrics(metadata):
    """.lrc/.elrc/.ttml (or plain .txt lyrics) beside a local audio file
    (never modified)."""
    audio = local_audio(metadata)
    if not audio:
        return None, None
    for suffix in ('.elrc', '.lrc', '.ttml', '.txt'):
        candidate = audio.with_suffix(suffix)
        if candidate.is_file():
            return candidate, candidate.read_text(encoding='utf-8', errors='replace')
    return None, None
