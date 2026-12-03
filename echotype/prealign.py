"""Time the songs in the music folder before they are played.

Opt-in (Tab → Timing). One song at a time, only on mains power and only when
the aligner has nothing else to do; the song being played always goes first.
Only line-timed lyrics are measured: anything already timed word by word, or
made by another tool, is left alone.
"""
import shutil
import threading
from pathlib import Path

from gi.repository import GLib

from . import lrc, providers, store

AUDIO = {'.mp3', '.flac', '.m4a', '.ogg', '.opus', '.wav', '.aac', '.wma'}
STEP_SECONDS = 45


def music_dir():
    folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_MUSIC)
    return Path(folder) if folder else Path.home() / 'Music'


def audio_files(root):
    if not root.is_dir() or root == Path.home():  # an unset XDG folder points at $HOME
        return []
    return sorted(p for p in root.rglob('*') if p.suffix.lower() in AUDIO and p.is_file()
                  and not any(part.startswith('.') for part in p.relative_to(root).parts))


def on_mains(root=Path('/sys/class/power_supply')):
    """False only when a mains adapter exists and none is connected."""
    adapters = []
    for supply in root.glob('*'):
        try:
            if (supply / 'type').read_text().strip() == 'Mains':
                adapters.append((supply / 'online').read_text().strip() == '1')
        except OSError:
            continue
    return not adapters or any(adapters)


def file_metadata(path):
    """MPRIS-shaped metadata from the file's tags, or None."""
    try:
        import gi
        gi.require_version('Gst', '1.0')
        gi.require_version('GstPbutils', '1.0')
        from gi.repository import Gst, GstPbutils
        Gst.init(None)
        info = GstPbutils.Discoverer.new(5 * Gst.SECOND).discover_uri(path.as_uri())
    except (ImportError, ValueError, GLib.Error):
        return None
    tags = info.get_tags()

    def tag(name):
        if tags:
            found, value = tags.get_string(name)
            if found:
                return value
        return ''
    title, artist = tag('title'), tag('artist')
    if not title:
        artist_part, sep, title_part = path.stem.partition(' - ')
        title, artist = (title_part, artist or artist_part) if sep else (path.stem, artist)
    metadata = {'xesam:url': path.as_uri(), 'xesam:title': title,
                'mpris:length': info.get_duration() // 1000}
    if artist:
        metadata['xesam:artist'] = [artist]
    if tag('album'):
        metadata['xesam:album'] = tag('album')
    return metadata


def needs_timing(text):
    """True for line-timed or untimed lyrics that no tool or person has worked on."""
    if not text or 'x-echotype-timing' in lrc.tags(text) or '[tool:' in text:
        return False
    kind = lrc.timing_kind(text)
    return kind == 'line' or (kind == 'none' and bool(lrc.plain_lines(text)))


def prepare(path, community=False):
    """(metadata, lyrics) for a song worth timing, else None. Blocking."""
    metadata = file_metadata(path)
    if not metadata:
        return None
    text = store.read_library(metadata)
    if text is None:
        sidecar, text = store.sidecar_lyrics(metadata)
        if sidecar and sidecar.suffix == '.ttml':
            return None
        if text is None:
            try:
                result = providers.fetch(metadata, community)
            except Exception:  # noqa: BLE001 - offline or a provider problem: next time
                return None
            if result.instrumental or not result.text:
                return None
            source = result.source.replace(' · cached', '')
            text = '[x-echotype-source:%s]\n%s\n' % (source, lrc.split_bilingual(result.text))
            if result.word_timed:
                store.save_library(metadata, text)
                return None
        if needs_timing(text):
            store.save_library(metadata, text)
    return (metadata, text) if needs_timing(text) else None


class Prealigner:
    def __init__(self, settings, aligner, playing_key=lambda: None):
        self.settings = settings
        self.aligner = aligner
        self.playing_key = playing_key
        self.todo = None      # files left in this round
        self.key = None       # recording key of our own job
        self.preparing = False
        self.timer = GLib.timeout_add_seconds(STEP_SECONDS, self.step)

    def stop(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None

    def idle(self):
        return (self.settings['prealign'] and not self.preparing and not self.aligner.current
                and not self.aligner.queue and on_mains() and self.aligner.available())

    def step(self):
        if not self.idle():
            return True
        if self.todo is None:
            self.todo = audio_files(music_dir())
        if not self.todo:
            return True  # all done; the folder is scanned again at the next start
        path = self.todo.pop(0)
        self.preparing = True
        community = self.settings['community_sources']

        def work():
            try:
                found = prepare(path, community)
            except Exception:  # noqa: BLE001 - an odd file must not stop the whole round
                found = None
            GLib.idle_add(self.submit, path, found)
        threading.Thread(target=work, daemon=True).start()
        return True

    def submit(self, path, found):
        self.preparing = False
        if found and self.settings['prealign'] and not self.aligner.current:
            metadata, text = found
            key = store.recording_key(metadata)
            if key != self.playing_key() and self.aligner.submit(key, path, text, metadata):
                self.key = key
        return False

    def yield_to(self, key):
        """The played song needs the aligner: stop our own job for now."""
        current = self.aligner.current
        if current and self.key and self.key != key and current['job']['key'] == self.key:
            if self.todo is not None:
                self.todo.append(Path(current['job']['audio']))
            current['process'].terminate()
            self.key = None

    def finished(self, key):
        """Drop the separated vocals of a background job (disk space)."""
        if key == self.key:
            self.key = None
            shutil.rmtree(store.cache_dir() / 'align-work' / key[:24], ignore_errors=True)
