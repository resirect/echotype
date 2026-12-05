"""Main caption window (GTK4)."""
import bisect
import logging
import math
import os
import re
import sys
import threading
import time
from pathlib import Path

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Gdk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from .. import (__version__, capture, captions, colors, i18n, lrc, overlay, prealign, providers, romanize,  # noqa: E402
                discord, stats, store, sync, updates)
from .. import log as eclog  # noqa: E402
from ..align.manager import AlignManager, pack_python  # noqa: E402
from ..player import PlayerWatcher, player_name  # noqa: E402
from . import render, widget  # noqa: E402
from ..i18n import _  # noqa: E402

CSS = b'''
window.echotype, window.echotype > *, window.echotype-widget { background: transparent; }
/* settings panel: tighter than stock preferences so more fits in a caption-sized window */
.echotype-settings preferencespage > scrolledwindow > viewport > clamp > box { margin: 10px 12px 16px; border-spacing: 14px; }
.echotype-settings preferencesgroup > box > box.header { margin-bottom: 6px; }
.echotype-settings row > box.header { min-height: 42px; }
.echotype-settings row.spin spinbutton > button { min-height: 26px; min-width: 26px; padding: 0; }
.echotype-settings headerbar { min-height: 42px; }
.echotype-settings .song-card { padding: 12px; }
.echotype-settings .cover { border-radius: 10px; background: alpha(currentColor, .08); }
.echotype-settings button.style-tile { padding: 8px; border-radius: 14px; background: alpha(currentColor, .06); }
.echotype-settings button.style-tile:checked { background: alpha(@accent_bg_color, .22); box-shadow: inset 0 0 0 2px @accent_bg_color; color: inherit; }
.echotype-settings .tile-preview { background: #141414; border-radius: 9px; padding: 6px; min-height: 40px; }
.echotype-settings button.swatch { min-width: 32px; min-height: 32px; padding: 3px; border-radius: 999px; background: alpha(currentColor, .07); }
.echotype-settings button.swatch.selected { box-shadow: inset 0 0 0 2px @accent_color; }
.echotype-settings button.follow.selected { background: alpha(@accent_bg_color, .28); box-shadow: inset 0 0 0 2px @accent_bg_color; }
.echotype-settings button.all-settings { font-weight: bold; }
.echotype-settings row.search-hit { background: alpha(@accent_bg_color, .28); }
/* first-run welcome, shown over the empty caption area */
.echotype-welcome { margin: 24px; }
.echotype-welcome .welcome-title { font-family: "EchoType Display"; font-size: 56px; letter-spacing: 2px; }
.echotype-welcome .welcome-text { font-size: 16px; opacity: .85; }
.echotype-welcome .welcome-card { background: alpha(white, .07); border-radius: 14px; padding: 16px 20px; }
.echotype-welcome .welcome-hints { font-size: 13px; opacity: .55; }
.update-notice { background: alpha(#1e1e24, .92); border-radius: 12px; padding: 8px 8px 8px 16px;
                 margin: 12px; box-shadow: 0 2px 10px alpha(black, .35); }
.update-notice label { font-size: 14px; }
'''


log = logging.getLogger('echotype.window')
# Source names are saved inside the lyric files in English; shown translated.
SAME_SONG = 'words from another version in your library'
SOURCES = {'Library': _('Library'), 'File beside the song': _('File beside the song'),
           'previous version': _('previous version'), 'pasted lyrics': _('pasted lyrics'),
           'LRCLIB · plain': _('LRCLIB, plain lyrics'),
           'transcribed by Whisper (may contain mistakes)': _('transcribed by Whisper (may contain mistakes)'),
           'LRCLIB · words of another version': _('LRCLIB, words of another version'),
           SAME_SONG: _('words from another version in your library')}


def source_label(source):
    if source.startswith('aligned · '):
        return _('aligned · ') + source_label(source[len('aligned · '):])
    return SOURCES.get(source, source)

class CaptionFade:
    """Short rise/fade for a new caption; adding a word never restarts it."""

    def __init__(self):
        self.target, self.started, self.immediate = '', 0.0, True

    def change(self, target, now, immediate=False):
        if target != self.target or immediate:
            extending = bool(self.target and target.startswith(self.target + ' '))
            self.target = target
            if immediate or not extending:
                self.started, self.immediate = now, immediate

    def progress(self, now, duration):
        if self.immediate or duration <= 0:
            return 1.0
        return min(1.0, max(0.0, (now - self.started) / duration))


class Song:
    """Everything known about the current recording."""

    def __init__(self, metadata):
        self.metadata = metadata
        self.key = store.recording_key(metadata)
        self.duration = store.duration(metadata)
        self.audio = store.local_audio(metadata)
        self.text = None
        self.source = ''
        self.track = captions.Track()
        self.second = []         # (start, translation, romanization) per line
        self.second_starts = []  # their starts, for bisect
        self.status = _('Looking up lyrics…')
        self.instrumental = False
        self.capture = None      # WAV recorded from the system output (streamed songs)


class CaptionWindow(Gtk.ApplicationWindow):
    def __init__(self, app, settings, demo=False):
        super().__init__(application=app, title='EchoType')
        self.settings = settings
        self.add_css_class('echotype')
        self.set_default_size(settings['width'], settings['height'])
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.area = Gtk.DrawingArea()
        self.area.set_draw_func(self.draw)
        # Settings slide in over the captions instead of opening a window.
        self.overlay = Gtk.Overlay(child=self.area)
        self.welcome = None  # first-run guide, see update_welcome()
        self.split = Adw.OverlaySplitView(content=self.overlay, sidebar_position=Gtk.PackType.END,
                                          collapsed=True, show_sidebar=False,
                                          min_sidebar_width=340, max_sidebar_width=420,
                                          sidebar_width_fraction=.45, pin_sidebar=True)
        self.split.connect('notify::show-sidebar', self._sidebar_toggled)
        self.set_child(self.split)
        self.song = None
        self.caption = ''
        self.line = None        # karaoke mode: index into song.track.lines
        self.fade = CaptionFade()
        self.align_status = ''
        self.badge_timer = None   # turns the "timing the words" card while it shows
        self.overlay_server = self.overlay_feed = None
        self.overlay_error = ''
        self._overlay_font = (None, '', 800)
        self.wake_timer = None    # next update(), see schedule()
        self.settle_timer = None  # new track announced, see on_player()
        self.ticker = None        # (widget, token) while a frame tick runs
        self.last_tick = 0
        self.note, self.note_timer = '', None   # short on-screen message
        self.told_streamed = False
        self.settings_window = None   # the quick panel while it is open (Tab)
        self.quick = None             # the quick panel, kept once built
        self.prefs = None             # All settings (SettingsView), kept once built
        self.prefs_window = None      # the window holding it
        self.refresh_pending = False
        settings.listeners.append(self.settings_changed)
        # Asking whether sound can be recorded starts GStreamer, which can take a
        # second; do it in the background so the Sync settings open at once.
        GLib.timeout_add_seconds(2, lambda: threading.Thread(target=capture.available, daemon=True).start())
        self.last_frame = None
        self.demo = demo
        self.widget = None  # desktop widget window while in widget mode
        self.demo_start = time.monotonic()
        self.recorder = None
        self.fix_window = None
        self.library_window = None
        self.stats_window = None
        self.panel_kind = None
        self.sync_token = None
        self.derived_color = None
        self.found_wallpaper = None
        self.color_signature = None
        self.color_note = ''

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)  # before Tab focus handling
        keys.connect('key-pressed', self.on_key)
        self.add_controller(keys)
        click = Gtk.GestureClick()
        click.connect('pressed', self.on_click)
        self.area.add_controller(click)
        self.connect('close-request', self.on_close)
        self.connect('notify::default-width', self.on_resized)
        self.connect('notify::default-height', self.on_resized)
        if settings['fullscreen']:
            self.fullscreen()

        self.aligner = AlignManager(settings, self.on_align_event)
        self.prealigner = None
        if not demo:
            self.prealigner = prealign.Prealigner(
                settings, self.aligner, lambda: self.song.key if self.song else None)
        self.watcher = None
        self.no_bus = False
        if demo:
            self.load_demo()
        else:
            try:
                self.watcher = PlayerWatcher(self.on_player, settings['pinned_player'])
            except GLib.Error as error:   # started outside a desktop session
                log.warning('no D-Bus session bus, cannot follow players: %s', error.message)
                self.no_bus = True
        self.area.connect('resize', lambda *_: self.check_collapsed())
        # Start the update loop (see schedule()); players only call update()
        # when they appear or change, and there may be none yet.
        GLib.idle_add(lambda: (self.update(), False)[1])
        self.refresh_color()
        GLib.timeout_add_seconds(20, self._color_timer)
        self.stats = stats.Stats()
        self.stats_at, self.stats_pos = time.monotonic(), None
        self.stats_timer = GLib.timeout_add_seconds(self.STATS_EVERY, self._stats_tick)
        self.presence = None
        self.apply_discord()
        if eclog.crashed_before() and not demo:
            GLib.timeout_add(1500, lambda: self.flash(
                _('EchoType closed unexpectedly last time. Tab → All settings → General → Copy debug info shows why.'), 8000))
        self.update_box = None
        if settings['overlay']:
            self.set_overlay(True)
        self.updates = updates.UpdateChecker(settings, self.show_update)
        if not demo:
            # A little after start, so it never delays the first lyrics.
            GLib.timeout_add_seconds(8, lambda: (self.updates.start(), False)[1])

    # --- player ---------------------------------------------------------------
    @property
    def player(self):
        return self.watcher.active if self.watcher else None

    def position(self):
        if self.demo:
            return (time.monotonic() - self.demo_start) % (self.song.duration or 60)
        player = self.player
        return player.position() if player else 0.0

    def player_offset(self):
        player = self.player
        return self.settings['player_offsets'].get(player.identity, 0.0) if player else 0.0

    def offset(self):
        song = self.song.key if self.song else ''
        return (self.settings['global_offset'] + self.player_offset()
                + self.settings['song_offsets'].get(song, 0.0))

    def on_player(self, kind):
        player = self.player
        if kind in ('player', 'track'):
            metadata = player.metadata if player else {}
            if not metadata.get('xesam:title') and not metadata.get('xesam:url'):
                self.song = None
            elif not self.song or store.recording_key(metadata) != self.song.key:
                # Players such as mpv announce a new track two or three times while
                # it opens (first with a wrong length): wait until it settles, so
                # the lyrics are looked up once, with the real length.
                if self.settle_timer:
                    GLib.source_remove(self.settle_timer)
                self.settle_timer = GLib.timeout_add(self.SETTLE_MS, self._settled)
        self.update(immediate=kind in ('seek', 'player', 'track'))
        self.schedule_sync()
        self.push_discord()
        self.refresh_settings()

    # --- sync check (sync.py) -------------------------------------------------
    def schedule_sync(self, again=False, retries=2, delay=1200):
        player, song = self.player, self.song
        if (self.demo or not self.settings['sync_check'] or not player or not player.playing
                or not player.sync_event or not song):
            return
        if not song.audio:
            if not self.told_streamed and player.sync_event in ('start', 'track'):
                # Once per run: the speaker check cannot help with streamed songs.
                self.told_streamed = True
                self.flash(_('Streamed song: words early or late? ( ) for this player, [ ] for this song'), 6000)
            return
        event, player.sync_event = player.sync_event, None
        token = self.sync_token = object()
        # Let the player settle (buffers refill after a seek or resume).
        GLib.timeout_add(delay, self._start_sync, token, player, song, event, again, retries)

    def same_audio(self, song):
        """The current song is (still) this file. Some players (mpv) announce a
        track twice, the length following a moment later; the reload must not
        cancel a check already under way for the same file."""
        return self.song is song or bool(self.song and song.audio and self.song.audio == song.audio)

    def _start_sync(self, token, player, song, event, again, retries):
        if token is not self.sync_token or self.player is not player or not self.same_audio(song) \
                or not player.playing or player.has_clock:
            return False  # (a player with its own clock needs no check)

        def work():
            try:
                correction = sync.measure(lambda: (player.raw_position(), player.playing), song.audio,
                                          lambda: token is not self.sync_token,
                                          sync.SEEK_SEARCH if event == 'seek' else sync.SEARCH)
            except Exception:  # noqa: BLE001 - never let a check break playback
                correction = None
            GLib.idle_add(self._sync_done, token, player, song, event, again, retries, correction)
        threading.Thread(target=work, daemon=True).start()
        return False

    def _sync_done(self, token, player, song, event, again, retries, correction):
        if player.has_clock:
            return False
        if token is not self.sync_token or not self.same_audio(song):
            return False
        if correction is None and retries and self.player is player and player.sync_event is None:
            # Nothing usable heard (a quiet bar, a pause): listen again shortly.
            player.sync_event = event
            self.schedule_sync(again, retries - 1, delay=300)
            return False
        if correction is not None:
            log.info('sync check (%s): player clock %+.2f s', event, correction)
            player.correction = correction
            player.learned[event] = correction
            if abs(correction) >= .08:
                self.align_status = (_('synced to speakers (player clock %.2f s ahead)') if correction > 0 else
                                     _('synced to speakers (player clock %.2f s behind)')) % abs(correction)
            self.update(immediate=True)
        if not again:  # check once more after the player's buffer has settled
            def later():
                if token is self.sync_token and self.player is player and player.sync_event is None:
                    player.sync_event = event
                    self.schedule_sync(again=True)
                return False
            GLib.timeout_add_seconds(20, later)
        return False

    # --- lyrics loading ---------------------------------------------------------
    def load_song(self, metadata):
        song = Song(metadata)
        self.song = song
        self.caption = ''
        text = store.read_library(metadata)
        if text:
            source = lrc.tags(text).get('x-echotype-source', 'Library')
            self.use_lyrics(song, text, source)
            if source.startswith(store.TRANSCRIBED):
                # Whisper mishears words; real lyrics may be found by now
                # (better search names, another version in the library).
                self.look_up(song, upgrade=True)
            return
        path, text = store.sidecar_lyrics(metadata)
        if text and path.suffix == '.txt' and not (lrc.parse_lrc(text) or lrc.plain_lines(text)):
            text = ''
        if text:
            if path.suffix == '.ttml':
                try:
                    text, _styles = lrc.parse_ttml(text)
                except (ValueError, SyntaxError):
                    text = ''
            if text:
                self.use_lyrics(song, lrc.split_bilingual(text), 'File beside the song')
                return
        self.look_up(song)

    def look_up(self, song, upgrade=False):
        """Find lyrics online; failing that, the words of another version of
        the song in the library. *upgrade*: the song has a transcription,
        replaced only by real lyrics."""
        community = self.settings['community_sources']

        def fetch():
            try:
                result = providers.fetch(song.metadata, community)
                GLib.idle_add(self.fetched, song, result, None, None, upgrade)
            except Exception as exc:  # noqa: BLE001
                same = store.words_from_same_song(song.metadata)
                GLib.idle_add(self.fetched, song, None, str(exc), same, upgrade)
        threading.Thread(target=fetch, daemon=True).start()

    def fetched(self, song, result, error, same=None, upgrade=False):
        if song is not self.song:
            return False
        if upgrade and result and result.instrumental:
            return False
        if error and same:
            log.info('no lyrics found online; using the words of another version in the library')
            text = self.with_header(same[0], SAME_SONG)
            store.save_library(song.metadata, text)
            self.use_lyrics(song, text, SAME_SONG)
        elif error and upgrade:
            return False  # keep the transcription
        elif error:
            log.info('no lyrics found: %s', error[:200])
            song.status = _('No lyrics found · press L to load a lyrics file, or Ctrl+V to paste them')
            self.maybe_transcribe(song)
        elif result.instrumental:
            song.instrumental = True
            song.status = _('Instrumental')
        else:
            source = result.source.replace(' · cached', '')
            text = self.with_header(lrc.split_bilingual(result.text), source)
            store.save_library(song.metadata, text)
            self.use_lyrics(song, text, source)
        self.refresh_settings()
        self.area.queue_draw()
        return False

    @staticmethod
    def with_header(text, source):
        lines = [line for line in text.splitlines() if not line.startswith('[x-echotype-source:')]
        return '[x-echotype-source:%s]\n' % source + '\n'.join(lines) + '\n'

    def use_lyrics(self, song, text, source, align=True):
        song.text, song.source = text, source
        self.rebuild()
        kind = lrc.timing_kind(text)
        log.info('lyrics: %s timing, %d captions, from %s', kind, len(song.track.cues), source)
        legacy = lrc.legacy_alignment(text)
        aligned = 'x-echotype-timing' in lrc.tags(text) or ('[tool:' in text and not legacy)
        song.status = {'word': _('word timing'), 'mixed': _('mixed timing'), 'line': _('line timing'),
                       'none': _('untimed lyrics')}[kind] + ' · ' + source_label(source)
        # 1.x word timing is often off by a second or more: measure it again.
        # Plain lyrics (no timing at all) are placed in the song by the aligner too.
        plain = kind == 'none' and bool(lrc.plain_lines(text))
        if align and (kind in ('line', 'mixed') or legacy or plain) and not aligned:
            self.maybe_align(song)
        if plain and not self.aligner.available() and self.aligner.verified != 'checking':
            song.status = _('Lyrics without timing · install word timing (Tab → All settings → Word timing) to follow them')
        if self.fix_window and self.fix_window.song is song:
            self.fix_window.reload()
        self.update(immediate=True)
        self.refresh_settings()

    def rebuild(self):
        song = self.song
        if not song or not song.text:
            return
        rows = lrc.parse_lrc(song.text)
        extra = lrc.second_lines(song.text)
        bodies = [row for row in rows if row[1]]
        local = romanize.is_ukrainian(' '.join(row[1] for row in bodies))
        song.second = [(row[0], extra['tr'].get(i, ''),
                        extra['ro'].get(i, '') or romanize.romanize(row[1].replace('|', ' '), local))
                       for i, row in enumerate(bodies)]
        song.second_starts = [row[0] for row in song.second]
        song.track = captions.build(rows, song.duration, self.settings['words'],
                                    self.settings['manual_breaks'])

    # --- alignment ------------------------------------------------------------
    def align_audio(self, song):
        """Audio the aligner can read for this song, if any."""
        if song.audio:
            return song.audio
        return song.capture if song.capture and Path(song.capture).is_file() else None

    def pack_ready(self, song, mode, force=False):
        """True when the alignment pack can run now; otherwise retries once
        the background check finishes."""
        if self.aligner.available():
            return True
        if self.aligner.verified == 'checking':
            self._pending_align = (song, mode, force)
            self.align_status = ''
        elif mode == 'align':
            self.align_status = _('alignment pack not installed (Tab → All settings → Word timing)')
        return False

    def maybe_align(self, song, force=False):
        if not (self.settings['auto_align'] or force) or self.demo:
            return
        if not self.pack_ready(song, 'align', force):
            return
        if not self.align_audio(song):
            if self.settings['capture_streams']:
                self.start_capture(song)
            else:
                self.align_status = (_('streamed track · turn on "Align streamed songs" in Tab → All settings → Word timing')
                                     if force else '')
            return
        if force:
            self.aligner.failed_marker(song.key).unlink(missing_ok=True)
        if self.prealigner:
            self.prealigner.yield_to(song.key)
        if self.aligner.submit(song.key, self.align_audio(song), song.text, song.metadata):
            self.align_status = _('aligning words…')

    def maybe_transcribe(self, song, force=False):
        """No lyrics anywhere: let Whisper write them (opt-in)."""
        if not (self.settings['transcribe_missing'] or force) or self.demo:
            return
        if not self.pack_ready(song, 'transcribe', force):
            return
        if 'transcription' not in self.aligner.features:
            self.align_status = _('transcription needs a pack update (Tab → All settings → Word timing)')
            return
        audio = self.align_audio(song)
        if not audio:
            if self.settings['capture_streams']:
                self.start_capture(song, mode='transcribe')
            return
        if self.aligner.submit(song.key, audio, None, song.metadata, mode='transcribe'):
            self.align_status = _('no lyrics found · transcribing the vocals…')

    # --- recording streamed songs -------------------------------------------------
    def start_capture(self, song, mode='align'):
        if self.recorder and self.recorder.key == song.key:
            return
        self.finish_capture(submit=False)
        if song.duration < 20:
            return
        if not capture.available():
            self.align_status = _('recording needs GStreamer "good" plugins or parec')
            return
        recorder = capture.Recorder(song.key, song.duration,
                                    lambda: (self.position(), bool(self.player and self.player.playing
                                                                   and self.song is song)))
        recorder.song, recorder.mode = song, mode
        if recorder.start():
            self.recorder = recorder
            recorder.started = time.monotonic()
        else:
            self.align_status = _('recording failed: ') + (recorder.error or '')

    def _settled(self):
        self.settle_timer = None
        player = self.player
        metadata = player.metadata if player else {}
        if not metadata.get('xesam:title') and not metadata.get('xesam:url'):
            return False
        if not self.song or store.recording_key(metadata) != self.song.key:
            log.info('new song from %s: %s, %s', player.identity,
                     'local file' if store.local_audio(metadata) else 'stream',
                     render.fmt(float(metadata.get('mpris:length') or 0) / 1e6))
            self.finish_capture()
            self.load_song(metadata)
            self.refresh_settings()
            self.stats.loaded(store.song_label(metadata))
            self.refresh_color()
            self.update(immediate=True)
            self.schedule_sync()
            self.push_discord()
        return False

    def _stats_tick(self):
        """Add the seconds listened since the last tick, and the lines whose
        start the song passed, to the current song's stats (see stats.py)."""
        now = time.monotonic()
        elapsed, self.stats_at = now - self.stats_at, now
        self.push_discord()
        song, player = self.song, self.player
        if not song or not player or self.demo or self.settle_timer or not self.settings['keep_stats']:
            self.stats_pos = None
            return True
        position = self.position() - self.offset()
        previous, self.stats_pos = self.stats_pos, (song.key, position)
        if not player.playing or not previous or previous[0] != song.key or elapsed > 3 * self.STATS_EVERY:
            return True
        moved = position - previous[1]
        if moved < -10 and position < 10:  # the player repeats the song: a new play
            self.stats.loaded(store.song_label(song.metadata))
        lines = 0
        if 0 <= moved <= elapsed * (player.rate or 1.0) + 1:  # not across a seek
            lines = sum(1 for t in song.second_starts if previous[1] < t <= position)
        self.stats.listened(store.song_label(song.metadata), elapsed, lines, song.duration or 0.0)
        self.stats.save()
        return True

    def apply_discord(self):
        """Start or stop the Discord status to match the settings (see discord.py)."""
        app_id = str(self.settings['discord_app_id'] or '').strip()
        want = self.settings['discord'] and app_id.isdigit() and not self.demo
        if self.presence and (not want or self.presence.app_id != app_id):
            self.presence.stop(wait=.2)
            self.presence = None
        if want and not self.presence:
            self.presence = discord.Presence(app_id)
        self.push_discord()

    def push_discord(self):
        if not self.presence:
            return
        song, player = self.song, self.player
        if not song or not player or not player.playing or self.settle_timer:
            self.presence.set(None)
            return
        line = None
        position = self.position() - self.offset()
        if self.settings['discord_line'] and song.track.lines:
            index = song.track.line_at(position)
            if index is not None:
                line = ' '.join(w for _t, w in song.track.lines[index][3])
        self.presence.set(discord.activity(song.metadata.get('xesam:title') or '',
                                           store.artist_text(song.metadata), line,
                                           self.position(), song.duration))

    def finish_capture(self, submit=True):
        recorder, self.recorder = self.recorder, None
        if not recorder:
            return
        recorder.stop()
        if not submit or not recorder.ready():
            return
        song = recorder.song
        path = recorder.save(store.cache_dir() / 'captures' / (song.key[:24] + '.wav'))
        song.capture = path
        if recorder.mode == 'transcribe':
            self.aligner.submit(song.key, path, None, song.metadata, mode='transcribe', cleanup=[path])
        elif song.text:
            self.aligner.submit(song.key, path, song.text, song.metadata, cleanup=[path])

    def on_align_event(self, kind, payload):
        song = self.song
        if kind == 'setup':
            pending = getattr(self, '_pending_align', None)
            if payload.get('done') and pending and pending[0] is song:
                self._pending_align = None
                if pending[1] == 'transcribe':
                    self.maybe_transcribe(song, pending[2])
                else:
                    self.maybe_align(song, pending[2])
            if self.prefs:
                self.prefs.on_setup_event(payload)
            if self.welcome:
                self.welcome_setup(payload)
        elif kind == 'progress':
            if song and payload['key'] == song.key and payload.get('progress') is not None:
                self.align_status = '%s %d%%' % (_(payload['stage']).lower(), payload['progress'] * 100)
        elif kind == 'done':
            report = payload['report']
            mine = song and payload['key'] == song.key
            if report.get('transcribed'):
                source = 'transcribed by Whisper (may contain mistakes)'
            else:
                source = 'aligned · ' + (song.source.replace('aligned · ', '') if mine else 'lyrics')
            text = self.with_header(payload['lrc'], source)
            store.save_library(payload['metadata'], text)
            if self.prealigner:
                self.prealigner.finished(payload['key'])
            log.info('aligned: %s', {k: report.get(k) for k in ('aligned', 'kept', 'unsupported', 'language',
                                                                    'device', 'seconds') if k in report})
            if mine:
                total = report['aligned'] + report['kept'] + report['unsupported']
                only = payload.get('only') or []
                self.align_status = (_('re-aligned %d of %d tapped lines') % (report['aligned'], len(only))
                                     if only else _('aligned %d of %d lines') % (report['aligned'], total))
                self.use_lyrics(song, text, source, align=False)
        elif kind == 'failed':
            log.warning('alignment failed: %s%s', payload.get('error') or '?',
                        ' (model missing)' if payload.get('missing') else '')
            if song and payload['key'] == song.key:
                if payload.get('missing'):
                    self.align_status = (payload.get('error') or _('language model missing')) + \
                        _(' · allow downloads in Tab → All settings → Word timing → Advanced')
                else:
                    self.align_status = _('alignment failed: ') + (payload.get('error') or '')[:60]
        self.area.queue_draw()

    # --- frame loop -----------------------------------------------------------
    # Nothing runs on every display frame unless something moves. A timer
    # wakes update() when the picture is due to change (the next caption,
    # karaoke line or (MUSIC) boundary, the transport's next second) or after
    # a short fallback; a frame-clock tick runs only while a caption fades in
    # or a karaoke line is swept. An always-on tick kept the compositor
    # drawing at the display's refresh rate even with nothing on screen.
    POLL_PLAYING = .25
    POLL_IDLE = 1.0
    SETTLE_MS = 300
    STATS_EVERY = 5   # seconds between listening-stats updates
    MIN_FRAME_US = 11000   # above ~90 Hz, animate on every other frame

    def check_collapsed(self):
        # Wide windows: settings sit beside the captions (which re-centre);
        # narrow ones: settings slide over them.
        collapsed = self.get_width() < 760
        if self.split.get_collapsed() != collapsed:
            self.split.set_collapsed(collapsed)

    def schedule(self, position, playing, animating):
        """Arrange the next update(): a frame tick while animating, and a
        timer for the next change of what is shown."""
        surface = None
        if animating:
            if self.get_mapped():
                surface = self.area
            elif self.widget and self.widget.get_mapped():
                surface = self.widget.area
        if (self.ticker[0] if self.ticker else None) is not surface:
            self.ticker = None   # an old tick sees this and removes itself
            if surface is not None:
                token = object()
                self.ticker = (surface, token)
                surface.add_tick_callback(self.tick, token)
        delay = self.POLL_PLAYING if playing or self.fix_window else self.POLL_IDLE
        song = self.song
        if playing and song:
            rate = (self.player.rate if self.player and not self.demo else 1.0) or 1.0
            event = song.track.next_event(position)
            if event is not None:
                delay = min(delay, (event - position) / rate + .002)
            if self.caption and self.line is None and self.settings['second_line'] != 'off':
                # The line under the caption follows the lyric line's own start.
                index = bisect.bisect_right(song.second_starts, position + 1e-3)
                if index < len(song.second_starts):
                    delay = min(delay, (song.second_starts[index] - position) / rate + .002)
            if self.settings['show_progress']:
                shown = self.position()
                delay = min(delay, (math.floor(shown) + 1 - shown) / rate + .002)
        if self.wake_timer:
            GLib.source_remove(self.wake_timer)
        self.wake_timer = GLib.timeout_add(max(1, int(delay * 1000)), self._wake)

    def _wake(self):
        self.wake_timer = None
        self.check_collapsed()
        self.update()
        return False

    def tick(self, widget, clock, token):
        if not self.ticker or self.ticker[1] is not token:
            return GLib.SOURCE_REMOVE
        now = clock.get_frame_time()
        if now - self.last_tick >= self.MIN_FRAME_US:
            self.last_tick = now
            self.update()
        return GLib.SOURCE_CONTINUE

    # --- first run ------------------------------------------------------------
    def update_welcome(self):
        """Explain what to do until the first song ever plays."""
        if self.song and not self.demo and not self.settings['welcomed']:
            self.settings.set('welcomed', True)
        want = not self.demo and not self.no_bus and not self.song and not self.settings['welcomed']
        if want and not self.welcome:
            self.welcome = self.build_welcome()
            self.overlay.add_overlay(self.welcome)
        elif not want and self.welcome:
            self.overlay.remove_overlay(self.welcome)
            self.welcome = None

    def build_welcome(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, halign=Gtk.Align.CENTER,
                      valign=Gtk.Align.CENTER, css_classes=['echotype-welcome'])
        box.append(Gtk.Label(label='ECHOTYPE', css_classes=['welcome-title']))
        box.append(Gtk.Label(label=_('Play a song in any music player.\nIts lyrics appear here, a few big words at a time.'),
                             justify=Gtk.Justification.CENTER, wrap=True, max_width_chars=60,
                             css_classes=['welcome-text']))
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, halign=Gtk.Align.CENTER,
                       css_classes=['welcome-card'])
        self.welcome_note = Gtk.Label(
            label=_('Want every word to light up exactly when it is sung? Word timing runs on '
                  'this computer and needs a one-time download.'),
            justify=Gtk.Justification.CENTER, wrap=True, max_width_chars=52)
        card.append(self.welcome_note)
        card.append(self.build_model_choice())
        self.welcome_button = Gtk.Button(label=_('Set up word timing'), halign=Gtk.Align.CENTER,
                                         css_classes=['suggested-action', 'pill'])
        self.welcome_button.connect('clicked', self.welcome_install)
        card.append(self.welcome_button)
        card.set_visible(not pack_python(self.settings))
        box.append(card)
        box.append(Gtk.Label(label=_('Tab  settings   ·   B  lyrics library   ·   F  fullscreen   ·   Q  quit'),
                             css_classes=['welcome-hints']))
        return box

    def build_model_choice(self):
        """Accurate or fast word timing, chosen before the download (the same
        setting as All settings → Word timing → English model)."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, halign=Gtk.Align.CENTER)
        pair = Gtk.Box(halign=Gtk.Align.CENTER, css_classes=['linked'])
        accurate = Gtk.ToggleButton(label=_('Accurate'))
        fast = Gtk.ToggleButton(label=_('Fast'), group=accurate)
        pair.append(accurate)
        pair.append(fast)
        detail = Gtk.Label(justify=Gtk.Justification.CENTER, wrap=True, max_width_chars=52,
                           css_classes=['welcome-hints'])
        texts = {'accurate': _('Recommended. About 2.4 GB; more words land exactly on time. '
                               'Slower on computers without an NVIDIA graphics card.'),
                 'fast': _('About 1.5 GB and quicker on any computer; a few more words are off.')}

        def show():
            choice = 'fast' if self.settings['english_model'] == 'fast' else 'accurate'
            (fast if choice == 'fast' else accurate).set_active(True)
            detail.set_label(texts[choice])

        def picked(button, choice):
            if button.get_active() and self.settings['english_model'] != choice:
                self.settings.set('english_model', choice)
                detail.set_label(texts[choice])
        accurate.connect('toggled', picked, 'accurate')
        fast.connect('toggled', picked, 'fast')
        show()
        box.append(pair)
        box.append(detail)
        self.welcome_choice = box
        return box

    def welcome_install(self, button):
        button.set_sensitive(False)
        self.welcome_note.set_label(_('Starting the download…'))
        self.aligner.install()

    def welcome_setup(self, payload):
        """Show alignment pack setup progress in the welcome card."""
        if payload.get('error'):
            self.welcome_note.set_label(_('Setup failed: %s') % payload['error'])
            self.welcome_button.set_label(_('Try again'))
            self.welcome_button.set_sensitive(True)
        elif payload.get('stage'):
            self.welcome_note.set_label(_('Setting up word timing, step %d of %d:\n%s…')
                                        % (payload['step'], payload['steps'], payload['stage']))
        elif payload.get('done'):
            self.welcome_note.set_label(_('Word timing is ready. Songs are timed automatically the first '
                                        'time you play them, in the background (a few minutes each).'))
            self.welcome_button.set_visible(False)
        elif payload.get('checked'):
            self.welcome_note.set_label(_('The download finished, but word timing does not start. '
                                        'Open Tab → All settings → Word timing to reinstall it.'))
            self.welcome_button.set_visible(False)

    def update(self, immediate=False):
        song = None if self.settle_timer else self.song  # old lyrics off while a new track opens
        position = self.position() - self.offset()
        self.line = None
        if song and self.settings['caption_mode'] == 'line':
            self.line = song.track.line_at(position)
            caption = ' '.join(w for _t, w in song.track.lines[self.line][3]) if self.line is not None else ''
        else:
            caption = song.track.at(position) if song else ''
        now = time.monotonic()
        self.fade.change(caption, now, immediate)
        self.caption = caption
        player = self.player
        frame = (caption, round(self.fade.progress(now, self.settings['motion_seconds']), 2),
                 int(self.position()), bool(player and player.playing),
                 song.track.in_music(position) if song else False, self.align_status,
                 song.status if song else '', round(position, 2) if self.line is not None else None,
                 self.second_line())
        if self.fix_window:
            self.fix_window.follow(position)
        recorder = self.recorder
        if recorder and recorder.song is song:
            status = _('recording for alignment %d%%') % (100 * recorder.coverage)
            if recorder.error:
                status = _('recording failed: ') + recorder.error
            self.align_status = status
            if song.duration and self.position() > song.duration - 1.5 and recorder.ready():
                self.finish_capture()
                self.align_status = _('aligning recorded song…')
        if frame != self.last_frame:
            self.last_frame = frame
            self.area.queue_draw()
            if self.widget:
                self.widget.area.queue_draw()
        if self.overlay_feed:
            self.feed_overlay(position)
        self.update_welcome()
        playing = bool(self.demo or (player and player.playing))
        animating = bool(caption) and (frame[1] < 1 or (self.line is not None and playing))
        self.schedule(position, playing, animating)

    # --- drawing --------------------------------------------------------------
    def draw_words(self, cr, width, height, color, scale=None):
        """The sung words or (MUSIC); False when there is neither. ``scale``
        is the capital height as a share of ``height`` (default: the setting)."""
        s, song = self.settings, self.song
        scale = scale or s['text_scale']
        if self.caption:
            progress = self.fade.progress(time.monotonic(), s['motion_seconds'])
            ease = progress * progress * (3 - 2 * progress)
            lift = s['motion_distance'] * (1 - progress) ** 3
            line = song.track.lines[self.line] if song and self.line is not None else None
            if line:
                bottom = render.draw_line(cr, width, height, line[3], self.position() - self.offset(), line[2],
                                          s['font'], scale, s['letter_width'], .65 + .35 * ease, lift, color)
            else:
                render.draw_caption(cr, width, height, self.caption, s['font'], scale,
                                    s['letter_width'], .65 + .35 * ease, .5, lift, color)
                bottom = height * (.5 + scale / 2)
            second = self.second_line()
            if second:
                size = max(11, min(34, height * scale * .17))
                render.draw_second(cr, width, bottom + size * .9, second, size, color)
            return True
        if song and s['show_music'] and song.text and song.track.in_music(self.position() - self.offset()):
            render.draw_caption(cr, width, height, _('(MUSIC)'), s['font'], scale * s['music_scale'],
                                s['letter_width'], .85, .5, 0.0, color)
            return True
        return False

    def second_line(self):
        """The translated or romanized line to show under the caption."""
        song, mode = self.song, self.settings['second_line']
        if not song or not self.caption or mode not in ('translation', 'romanized'):
            return ''
        at = self.position() - self.offset()
        if self.line is not None:   # karaoke: the shown line, also while it shows early
            at = song.track.lines[self.line][1]
        index = bisect.bisect_right(song.second_starts, at + 1e-3) - 1
        return song.second[index][1 if mode == 'translation' else 2] if index >= 0 else ''

    def cycle_second_line(self):
        modes = ['off', 'translation', 'romanized']
        mode = modes[(modes.index(self.settings['second_line']) + 1) % 3
                     if self.settings['second_line'] in modes else 0]
        self.settings.set('second_line', mode)
        note = {'off': _('Second line off'), 'translation': _('Translation'), 'romanized': _('Romanized')}[mode]
        column = {'translation': 1, 'romanized': 2}.get(mode)
        if column and self.song and self.song.text and not any(row[column] for row in self.song.second):
            note += _(': none for this song')
        self.flash(note)

    def flash(self, text, ms=1800):
        """Show a short note at the top of the captions for a moment."""
        self.note = text
        if self.note_timer:
            GLib.source_remove(self.note_timer)

        def clear():
            self.note, self.note_timer = '', None
            self.area.queue_draw()
            return False
        self.note_timer = GLib.timeout_add(ms, clear)
        self.area.queue_draw()

    # --- OBS overlay ----------------------------------------------------------
    def set_overlay(self, on):
        """Start or stop the overlay page; '' or why it could not start."""
        if self.overlay_server:
            self.overlay_server.stop()
        self.overlay_server = self.overlay_feed = None
        self.overlay_error = ''
        if not on:
            return ''
        server = overlay.OverlayServer(int(self.settings['overlay_port']))
        error = server.start()
        if error:
            self.overlay_error = error
            return error
        # Fed from update(), which runs on timers (see schedule()), so a
        # minimized window does not freeze the stream; the page animates the
        # sweep and the fade itself from the clock it is sent.
        self.overlay_server, self.overlay_feed = server, overlay.Feed(server)
        return ''

    def overlay_style(self):
        s = self.settings
        if self._overlay_font[0] != s['font']:
            font = render.font_description(s['font'])
            self._overlay_font = (s['font'], font.get_family() or 'EchoType Display', int(font.get_weight()))
        return {'family': self._overlay_font[1], 'weight': self._overlay_font[2],
                'color': list(self.caption_color()), 'letter_width': s['letter_width'],
                'scale': s['overlay_scale'], 'position': s['overlay_position'],
                'shadow': bool(s['overlay_shadow']), 'music_scale': s['music_scale'],
                'motion_seconds': s['motion_seconds'], 'motion_distance': s['motion_distance']}

    def feed_overlay(self, position):
        """Tell the overlay page what the window shows (only the words, no titles)."""
        s, song = self.settings, self.song
        content = {'v': 1, 'caption': '', 'line': None, 'music': '', 'second': '', 'style': self.overlay_style()}
        if self.caption:
            if song and self.line is not None:
                _shown, _start, end, words = song.track.lines[self.line]
                content['line'] = {'id': self.line, 'end': round(end, 3),
                                   'words': [[round(at, 3), word] for at, word in words]}
            else:
                content['caption'] = self.caption
            content['second'] = self.second_line()
        elif song and s['show_music'] and song.text and song.track.in_music(position):
            content['music'] = _('(MUSIC)')
        player = self.player
        playing = self.demo or bool(player and player.playing)
        self.overlay_feed.update(content, position, playing, (player.rate if player else 1.0) or 1.0)

    # --- widget mode ----------------------------------------------------------
    def set_widget(self, on, remember=True):
        """Swap between the window and the desktop widget."""
        if on and not widget.supported():
            self.align_status = widget.why_not()
            return False
        if remember:
            self.settings.set('widget', on)
        if on and not self.widget:
            if self.panel_kind:
                self.close_panel()
            self.widget = widget.CaptionWidget(self)
            self.widget.present()
            self.set_visible(False)
        elif not on and self.widget:
            old, self.widget = self.widget, None
            self.present()
            old.destroy()
        # The frame tick follows whichever surface is showing (see schedule()).
        GLib.idle_add(lambda: (self.update(), False)[1])
        return True

    def draw(self, area, cr, width, height):
        s = self.settings
        color = self.caption_color()
        cr.set_source_rgba(0, 0, 0, s['opacity'])
        cr.set_operator(1)  # SOURCE: replace, so transparency is real
        cr.paint()
        cr.set_operator(2)  # OVER
        song = self.song
        if self.draw_words(cr, width, height, color):
            pass
        elif not song:
            if not self.welcome:
                message = (_('No D-Bus session: music players cannot be followed') if self.no_bus else
                           _('Play a song in any music player') if not self.player else _('Waiting for track info'))
                render.draw_small(cr, width, height * .5, message, 15, color, .6)
        elif not song.text:
            render.draw_small(cr, width, height * .5, song.status, 15, color, .6)
        if song and s['show_progress']:
            player = self.player
            render.draw_transport(cr, width, height, self.position(), song.duration,
                                  bool(player and player.playing) or self.demo, color)
        if self.note:
            render.draw_small(cr, width, 18, self.note, 14, color, .9)
        status = self.align_status or (song.status if song and song.text else '')
        if status and self.settings_window:
            render.draw_small(cr, width, 14, status, 11, color, .45, 'right')
        badge = self.alignment_badge()
        if badge:
            title, detail, progress = badge
            phase = (time.monotonic() * .9) % 1.0
            render.draw_badge(cr, title, detail, progress, phase, color)
            if not self.badge_timer:
                self.badge_timer = GLib.timeout_add(100, self._turn_badge)

    def alignment_badge(self):
        """(title, detail, progress) while the current song is being timed,
        recorded for timing or waiting its turn; None otherwise."""
        song = self.song
        if not song or self.demo:
            return None
        now = time.monotonic()
        recorder = self.recorder
        if recorder and recorder.song is song and not recorder.error:
            elapsed = render.fmt(now - getattr(recorder, 'started', now))
            return (_('Recording the song to time its words'),
                    _('%d%% heard') % (100 * recorder.coverage) + ' · ' + elapsed, recorder.coverage)
        job = self.aligner.job_state(song.key) if self.aligner else None
        if not job:
            return None
        title = _('Writing down the lyrics') if job['mode'] == 'transcribe' else _('Timing the words')
        elapsed = render.fmt(now - job['started'])
        if not job['running']:
            return title, _('waiting for the song before it') + ' · ' + elapsed, None
        stage = _(job['stage']) if job['stage'] else _('Starting')
        progress = job['progress']
        detail = stage + (' · %d%%' % (100 * progress) if progress is not None else '') + ' · ' + elapsed
        return title, detail, progress

    def _turn_badge(self):
        if self.alignment_badge() and self.get_mapped():
            self.area.queue_draw()
            return True
        self.badge_timer = None
        self.area.queue_draw()  # take the card away
        return False

    # --- input ----------------------------------------------------------------
    def latin_keyval(self, keyval, keycode, state):
        """The key as it is on the Latin layout, so the shortcuts work while a
        Russian (or any non-Latin) layout is active: Й is still Q."""
        if Gdk.keyval_to_unicode(keyval) < 128:
            return keyval
        display = self.get_display()
        for group in range(4):
            result = display.translate_key(keycode, state, group)
            if result[0] and 0 < Gdk.keyval_to_unicode(result[1]) < 128:
                return result[1]
        return keyval

    def on_key(self, controller, keyval, keycode, state):
        keyval = self.latin_keyval(keyval, keycode, state)
        name = (Gdk.keyval_name(keyval) or '').lower()
        w = self.watcher
        if self.panel_kind:
            # While a panel is open its rows get the keys (typing a number
            # must not change the word count); only panel keys work here.
            if name == 'escape':
                self.close_panel()
                return True
            focus = self.get_focus()
            if isinstance(focus, Gtk.Editable):
                return False
            if name in ('tab', 'iso_left_tab', 'd'):
                self.toggle_settings()
            elif name == 'e' and self.song and self.song.text:
                self.toggle_fix()
            elif name == 'b':
                self.toggle_library()
            elif name == 'i':
                self.toggle_panel('stats')
            elif name == 't' and self.fix_window:
                self.tap()
            elif name == 'space' and w:
                w.play_pause()
            else:
                return False
            return True
        if name in ('q',) or (name == 'w' and state & Gdk.ModifierType.CONTROL_MASK):
            self.close()
        elif name in ('tab', 'iso_left_tab', 'd'):
            self.toggle_settings()
        elif name == 'v' and state & Gdk.ModifierType.CONTROL_MASK:
            self.paste_lyrics()
        elif name == 'v':
            self.settings.set('show_progress', not self.settings['show_progress'])
            self.area.queue_draw()
        elif name == 'f':
            self.toggle_fullscreen()
        elif name == 'w':
            self.set_widget(True)
            if self.widget:
                return True
        elif name == 'escape' and self.is_fullscreen():
            self.toggle_fullscreen()
        elif name in ('1', '2', '3', 'kp_1', 'kp_2', 'kp_3'):
            self.settings.set('words', int(name[-1]))
            self.rebuild()
        elif name == 'space' and w:
            w.play_pause()
        elif name == 's' and w:
            w.stop()
        elif name == 'left' and w:
            w.seek_by(-5)
        elif name == 'right' and w:
            w.seek_by(5)
        elif name in ('braceleft', 'braceright') or (name == 'r' and state & Gdk.ModifierType.SHIFT_MASK):
            value = 0.0 if name == 'r' else self.settings['global_offset'] + (
                -.05 if name == 'braceleft' else .05)
            self.settings.set('global_offset', round(max(-3.0, min(3.0, value)), 2))
            self.flash(_('All songs %+.2f s') % self.settings['global_offset'])
        elif name in ('parenleft', 'parenright') or (name == 'r' and state & Gdk.ModifierType.CONTROL_MASK):
            player = self.player
            if not player:
                return True
            offsets = dict(self.settings['player_offsets'])
            value = 0.0 if name == 'r' else offsets.get(player.identity, 0.0) + (
                -.05 if name == 'parenleft' else .05)
            offsets[player.identity] = round(max(-3.0, min(3.0, value)), 2)
            if not offsets[player.identity]:
                offsets.pop(player.identity)
            self.settings.set('player_offsets', offsets)
            self.flash(_('%s: %+.2f s') % (player_name(player.identity), self.player_offset()))
        elif name == 'k':
            mode = 'words' if self.settings['caption_mode'] == 'line' else 'line'
            self.settings.set('caption_mode', mode)
            self.flash(_('Whole line (karaoke)') if mode == 'line' else _('A few big words'))
        elif name == 'y':
            self.cycle_second_line()
        elif name == 'x' and self.song and self.song.text:
            self.export_lyrics()
        elif name in ('bracketleft', 'bracketright', 'r') and self.song:
            offsets = dict(self.settings['song_offsets'])
            if name == 'r':
                offsets.pop(self.song.key, None)
            else:
                value = offsets.get(self.song.key, 0.0) + (-.1 if name == 'bracketleft' else .1)
                offsets[self.song.key] = round(value, 2)
            self.settings.set('song_offsets', offsets)
            self.align_status = _('song offset %+.1f s') % offsets.get(self.song.key, 0.0)
            self.flash(_('This song %+.1f s') % offsets.get(self.song.key, 0.0))
        elif name == 'l':
            self.choose_lyrics_file()
        elif name == 'a' and self.song:
            if self.song.text:
                self.maybe_align(self.song, force=True)
            else:
                self.maybe_transcribe(self.song, force=True)
        elif name == 'e' and self.song and self.song.text:
            self.toggle_fix()
        elif name == 't' and self.fix_window:
            self.tap()
        elif name == 'b':
            self.toggle_library()
        elif name == 'i':
            self.toggle_panel('stats')
        else:
            return False
        self.update(immediate=True)
        return True

    def on_click(self, gesture, presses, x, y):
        width, height = self.area.get_width(), self.area.get_height()
        x0, x1, bar_y = render.bar_geometry(width, height)
        if presses == 2:
            self.toggle_fullscreen()
        elif self.song and self.watcher and abs(y - bar_y) < 14 and x0 <= x <= x1:
            self.watcher.seek_to((x - x0) / (x1 - x0) * self.song.duration)
        elif self.watcher and abs(y - bar_y) < 14 and x < 40:
            self.watcher.play_pause()

    def toggle_fullscreen(self):
        if self.is_fullscreen():
            self.unfullscreen()
        else:
            self.fullscreen()
        self.settings.set('fullscreen', not self.is_fullscreen())

    def on_resized(self, *args):
        if not self.is_fullscreen():
            width, height = self.get_default_size()
            if width > 0 and height > 0:
                self.settings['width'], self.settings['height'] = width, height

    # --- side panels (settings, fix timing, library): one at a time ------------
    PANELS = {'settings': 'settings_window', 'fix': 'fix_window', 'library': 'library_window',
              'stats': 'stats_window'}

    def open_panel(self, kind):
        for attr in self.PANELS.values():
            setattr(self, attr, None)
        if kind == 'settings':
            if not self.quick:
                from .quick import QuickPanel
                self.quick = QuickPanel(self)
            panel = self.quick
            panel.refresh()
        elif kind == 'fix':
            from .fix import FixPanel
            panel = FixPanel(self, self.song)
        elif kind == 'stats':
            from .statspanel import StatsPanel
            panel = StatsPanel(self)
        else:
            from .library import LibraryPanel
            panel = LibraryPanel(self)
        setattr(self, self.PANELS[kind], panel)
        self.panel_kind = kind
        self.split.set_sidebar(panel)
        self.split.set_show_sidebar(True)
        self.area.queue_draw()

    def toggle_panel(self, kind):
        if self.panel_kind == kind:
            self.close_panel()
        else:
            self.open_panel(kind)

    def toggle_settings(self):
        self.toggle_panel('settings')

    def toggle_fix(self):
        self.toggle_panel('fix')

    def toggle_library(self):
        self.toggle_panel('library')

    def close_panel(self):
        self.split.set_show_sidebar(False)

    close_settings = close_panel

    def open_settings_window(self, page=None):
        """All settings, in a window of its own beside the captions."""
        if self.panel_kind == 'settings':
            self.close_panel()
        if not self.prefs:
            from .preferences import SettingsView
            self.prefs = SettingsView(self)
            self.prefs_window = Adw.Window(title=_('EchoType settings'), transient_for=self, hide_on_close=True,
                                           default_width=860, default_height=640, content=self.prefs)
        self.prefs.refresh()
        if page:
            self.prefs.show_page(page)
        self.prefs_window.present()

    def settings_changed(self):
        """A setting was saved (by a key, a panel or a reset): show it in open settings."""
        if not self.refresh_pending and (self.settings_window or (self.prefs and self.prefs.get_mapped())):
            self.refresh_pending = True
            GLib.idle_add(self._refresh_settings)

    def _refresh_settings(self):
        self.refresh_pending = False
        self.refresh_settings()
        return False

    def refresh_settings(self):
        if self.settings_window:
            self.settings_window.refresh()
        if self.prefs and self.prefs.get_mapped():
            self.prefs.refresh()

    def reset_settings(self):
        self.settings.reset()
        # Settings that drive something running, not just the drawing.
        if self.overlay_server:
            self.set_overlay(False)
        if self.watcher:
            self.watcher.pin(self.settings['pinned_player'])
        self.refresh_color()
        self.rebuild()
        self.update(immediate=True)
        self.refresh_settings()

    def _sidebar_toggled(self, split, _):
        if split.get_show_sidebar() or not self.panel_kind:
            return
        panel = split.get_sidebar()
        for attr in self.PANELS.values():
            setattr(self, attr, None)
        self.panel_kind = None
        self.area.grab_focus()
        self.area.queue_draw()

        def drop():  # after the slide-out animation
            if split.get_sidebar() is panel and not split.get_show_sidebar():
                split.set_sidebar(None)
            return False
        GLib.timeout_add(400, drop)

    def tap(self):
        if self.fix_window and self.fix_window.song is self.song:
            self.fix_window.tap(self.position() - self.offset())

    def apply_size(self, width, height):
        if self.is_fullscreen():
            self.unfullscreen()
            self.settings.set('fullscreen', False)
        self.set_default_size(width, height)
        self.settings['width'], self.settings['height'] = width, height
        self.settings.save()
        if self.get_mapped():
            # GTK4 cannot resize a shown window; re-map it so the new default
            # size becomes its initial size (works on X11 and every Wayland
            # compositor; tiling layouts may still override it).
            self.set_visible(False)
            GLib.idle_add(self.present)

    # --- colour -----------------------------------------------------------------
    def caption_color(self):
        if self.settings['color_mode'] != 'manual' and self.derived_color:
            return tuple(self.derived_color)
        return tuple(self.settings['color'])

    def _color_timer(self):
        if self.settings['color_mode'] in ('wallpaper', 'accent'):
            self.refresh_color()
        return GLib.SOURCE_CONTINUE

    def refresh_color(self, force=False):
        s = self.settings
        mode, style = s['color_mode'], s['color_style']
        if mode == 'manual':
            self.derived_color = None
            self.color_note = ''
            self.refresh_settings()
            return
        metadata = self.song.metadata if self.song else {}
        fallback = _('using the fixed colour')

        def work():
            color, signature, note = None, None, None
            try:
                if mode == 'album':
                    signature = (mode, style, metadata.get('mpris:artUrl'))
                    if signature != self.color_signature or force:
                        art = colors.album_art(metadata, store.cache_dir() / 'art')
                        if art:
                            color, colourful = colors.image_color(art, style)
                            note = (_('From the album art') if colourful else
                                    _('Album art has no colour, so white'))
                        else:
                            note = _('No album art; ') + fallback
                elif mode == 'wallpaper':
                    image = colors._path(s['wallpaper_image']) or colors.current_wallpaper()
                    self.found_wallpaper = image  # shown in settings; looking it up takes a while
                    signature = (mode, style, str(image), image.stat().st_mtime if image else 0)
                    if signature != self.color_signature or force:
                        if image:
                            color, colourful = colors.image_color(image, style)
                            note = (_('From ') + image.name if colourful else
                                    image.name + _(' has no colour, so white'))
                        else:
                            note = _('No wallpaper found; choose an image')
                elif mode == 'accent':
                    accent = colors.accent_color()
                    signature = (mode, style, tuple(accent or ()))
                    if signature != self.color_signature or force:
                        if accent:
                            color = colors.readable(accent, style)
                            note = _('Your desktop\'s accent colour')
                        else:
                            note = _('Desktop has no accent colour; ') + fallback
            except Exception:  # noqa: BLE001 - unreadable image etc.
                color, note = None, _('Image unreadable; ') + fallback
            if note is not None or signature != self.color_signature:
                GLib.idle_add(self._color_ready, signature, color, note)
        threading.Thread(target=work, daemon=True).start()

    def _color_ready(self, signature, color, note=None):
        self.color_signature = signature
        changed = color != self.derived_color
        if changed:
            self.derived_color = color
            self.area.queue_draw()
        if note is not None:
            self.color_note = note
        if changed or note is not None:
            self.refresh_settings()  # after the colour is stored: previews show it
        return False

    def choose_lyrics_file(self):
        if not self.song:
            return
        dialog = Gtk.FileDialog(title=_('Load lyrics for this song'))
        filters = Gio.ListStore.new(Gtk.FileFilter)
        lyric_filter = Gtk.FileFilter(name=_('Lyrics (.lrc, .elrc, .ttml, .txt)'))
        for pattern in ('*.lrc', '*.elrc', '*.ttml', '*.LRC', '*.txt', '*.TXT'):
            lyric_filter.add_pattern(pattern)
        filters.append(lyric_filter)
        dialog.set_filters(filters)
        song = self.song

        def chosen(dialog, result):
            try:
                path = Path(dialog.open_finish(result).get_path())
            except GLib.Error:
                return
            text = path.read_text(encoding='utf-8', errors='replace')
            if path.suffix.lower() == '.ttml':
                try:
                    text, _styles = lrc.parse_ttml(text)
                except (ValueError, SyntaxError):
                    text = ''
            if not self.take_lyrics(song, text, 'file ' + path.name):
                self.align_status = _('that file has no lyrics')
        dialog.open(self, None, chosen)

    def take_lyrics(self, song, text, source):
        """Lyrics the user gave for this song (file or clipboard): timed or
        plain. False when the text has no lyric lines (plain text needs two or
        more, so a pasted link or word is not taken for lyrics)."""
        if not lrc.parse_lrc(text) and len(lrc.plain_lines(text)) < 2:
            return False
        text = self.with_header(lrc.split_bilingual(text), source)
        if not self.demo:
            store.save_library(song.metadata, text)
        self.aligner.failed_marker(song.key).unlink(missing_ok=True)
        if song is self.song:
            self.use_lyrics(song, text, source)
        return True

    def paste_lyrics(self):
        """Ctrl+V: lyrics from the clipboard for this song, with or without timing."""
        song = self.song
        if not song:
            return

        def done(clipboard, result):
            try:
                text = clipboard.read_text_finish(result) or ''
            except GLib.Error:
                text = ''
            if not self.take_lyrics(song, text, 'pasted lyrics'):
                self.align_status = _('the clipboard has no lyrics')
                self.area.queue_draw()
        self.get_clipboard().read_text_async(None, done)

    def export_lyrics(self):
        song = self.song
        if not song or not song.text:
            return
        dialog = Adw.AlertDialog(heading=_('Export lyrics'), body=store.song_label(song.metadata),
                                 prefer_wide_layout=False)
        dialog.add_response('cancel', _('Cancel'))
        for kind, label, _suffix in lrc.EXPORTS:
            dialog.add_response(kind, label)
        dialog.set_close_response('cancel')

        def answered(dialog, result):
            kind = dialog.choose_finish(result)
            if kind != 'cancel':
                self.save_export(song, kind)
        dialog.choose(self, None, answered)

    def export_text(self, song, kind):
        info = {'ti': str(song.metadata.get('xesam:title') or ''), 'ar': store.artist_text(song.metadata),
                'al': str(song.metadata.get('xesam:album') or '')}
        return lrc.export(song.text, kind, info, self.settings['song_offsets'].get(song.key, 0.0),
                          song.duration)

    def save_export(self, song, kind):
        suffix = next(end for value, _, end in lrc.EXPORTS if value == kind)
        dialog = Gtk.FileDialog(title=_('Export lyrics'))
        if song.audio:
            # Named like the song and beside it: where music players look for lyrics.
            dialog.set_initial_folder(Gio.File.new_for_path(str(Path(song.audio).parent)))
            dialog.set_initial_name(Path(song.audio).stem + suffix)
        else:
            dialog.set_initial_name(re.sub(r'[/\0]', '_', store.song_label(song.metadata)) + suffix)

        def chosen(dialog, result):
            try:
                target = dialog.save_finish(result)
            except GLib.Error:
                return
            try:
                # Not atomic_write: file-chooser portals only open the chosen name.
                target.replace_contents(self.export_text(song, kind).encode(), None, False,
                                        Gio.FileCreateFlags.NONE, None)
            except GLib.Error as error:
                self.flash(_('Could not save: ') + error.message)
                return
            self.flash(_('Saved ') + target.get_basename())
        dialog.save(self, None, chosen)

    # --- updates --------------------------------------------------------------
    def show_update(self):
        notice = self.updates.notice()
        if self.update_box:
            self.overlay.remove_overlay(self.update_box)
            self.update_box = None
        if not notice:
            return
        box = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, valign=Gtk.Align.START,
                      css_classes=['update-notice'])
        label = Gtk.Label(label=notice['text'], wrap=True, xalign=0,
                          width_chars=min(len(notice['text']), 40), max_width_chars=60)
        box.append(label)
        labels = {'update': _('Update'), 'restart': _('Restart'), 'open': _('What\'s new'), 'copy': _('Copy command')}
        if notice['action']:
            button = Gtk.Button(label=labels[notice['action']], valign=Gtk.Align.CENTER,
                                css_classes=['pill', 'suggested-action'] if notice['action'] != 'open'
                                else ['pill'])
            button.connect('clicked', self.update_clicked, notice)
            box.append(button)
        if notice['action'] == 'update':
            more = Gtk.Button(label=_('What\'s new'), valign=Gtk.Align.CENTER, css_classes=['flat'])
            more.connect('clicked', self.update_clicked, dict(notice, action='open'))
            box.append(more)
        if not notice.get('busy'):
            close = Gtk.Button(icon_name='window-close-symbolic', valign=Gtk.Align.CENTER,
                               css_classes=['flat', 'circular'], tooltip_text=_('Hide until the next version'))
            close.connect('clicked', self.update_dismissed, notice)
            box.append(close)
        self.update_box = box
        self.overlay.add_overlay(box)
        self.notify_update(notice)

    def notify_update(self, notice):
        """One desktop notification per version, for when EchoType sits behind other windows."""
        if notice['action'] not in ('update', 'open') or notice['version'] == self.settings['update_notified']:
            return
        self.settings.set('update_notified', notice['version'])
        message = Gio.Notification.new(_('EchoType update'))
        message.set_body(notice['text'])
        try:
            self.get_application().send_notification('update', message)
        except GLib.Error:
            pass

    def update_clicked(self, button, notice):
        action = notice['action']
        if action == 'open':
            Gtk.UriLauncher.new(notice['url']).launch(self, None, None)
        elif action == 'update':
            self.updates.install()
        elif action == 'copy':
            self.get_clipboard().set(notice['command'])
            button.set_label(_('Copied'))
        elif action == 'restart':
            if self.updates.restart():
                self.close()

    def update_dismissed(self, button, notice):
        self.settings.set('update_dismissed', notice['version'])
        self.show_update()

    def updates_toggled(self, enabled):
        if enabled:
            self.updates.start()
        else:
            self.updates.stop()

    def on_close(self, *args):
        if self.prefs_window:
            self.prefs_window.destroy()
        self.prefs = self.prefs_window = None
        if self.widget:
            self.widget.destroy()
            self.widget = None
        self.finish_capture(submit=False)
        self.set_overlay(False)
        if self.wake_timer:
            GLib.source_remove(self.wake_timer)
            self.wake_timer = None
        if self.settle_timer:
            GLib.source_remove(self.settle_timer)
            self.settle_timer = None
        self.ticker = None
        if self.stats_timer:
            GLib.source_remove(self.stats_timer)
            self.stats_timer = None
            self._stats_tick()
            self.stats.save(force=True)
        if self.presence:
            self.presence.stop()
            self.presence = None
        if self.prealigner:
            self.prealigner.stop()
        self.aligner.cancel_all()
        self.settings.save()
        return False

    # --- debug info -----------------------------------------------------------
    def debug_info(self):
        """A plain-text report for bug reports: versions, player, settings that
        matter, the current song's lyrics state (no title or artist) and the
        end of the log."""
        s, song, player = self.settings, self.song, self.player
        aligner = self.aligner
        session = os.environ.get('XDG_SESSION_TYPE') or ('wayland' if os.environ.get('WAYLAND_DISPLAY') else 'x11')
        rows = [
            ('EchoType', '%s (%s)' % (__version__, updates.install_kind())),
            ('Python', sys.version.split()[0]),
            ('GTK / libadwaita', '%d.%d.%d / %d.%d.%d' % (
                Gtk.get_major_version(), Gtk.get_minor_version(), Gtk.get_micro_version(),
                Adw.get_major_version(), Adw.get_minor_version(), Adw.get_micro_version())),
            ('Desktop', '%s, %s' % (os.environ.get('XDG_CURRENT_DESKTOP') or '?', session)),
            ('Language', '%s (system %s)' % (i18n.language(), os.environ.get('LANG') or '?')),
            ('Players', ', '.join(sorted(p.identity for p in self.watcher.players.values()))
             if self.watcher else '-'),
        ]
        if player:
            rows.append(('Following', '%s, %s, rate %.2f, position %s%s%s%s, sync correction %+.2f s' % (
                player.identity, player.status, player.rate or 1.0, render.fmt(player.position()),
                ', steps' if player.coarse else '', ', own clock' if player.clock_only else '',
                ', PlayerClock1' if player.clock else (' (offers PlayerClock1)' if player.has_clock else ''),
                player.correction)))
        rows += [
            ('Offsets', 'all songs %+.2f s, this player %+.2f s, this song %+.2f s' % (
                s['global_offset'], self.player_offset(),
                s['song_offsets'].get(song.key, 0.0) if song else 0.0)),
            ('Alignment pack', {True: 'installed', False: 'not working', None: 'not installed',
                                'checking': 'checking'}.get(aligner.verified, str(aligner.verified))
             + (' · graphics card' if aligner.gpu else '')),
            ('Speaker capture', 'available' if capture.available() else 'not available'),
            ('OBS overlay', 'port %d, %d page(s) open' % (self.overlay_server.port, self.overlay_server.connected())
             if self.overlay_server else 'failed: ' + self.overlay_error if self.overlay_error else 'off'),
            ('Settings', ', '.join('%s=%s' % (k, s[k]) for k in (
                'caption_mode', 'words', 'auto_align', 'sync_check', 'capture_streams', 'use_gpu',
                'download_models', 'community_sources', 'second_line', 'widget', 'prealign'))),
        ]
        if song:
            rows.append(('Song', '%s, %s, lyrics: %s · %s · %d captions%s' % (
                'local file' if song.audio else 'stream', render.fmt(song.duration or 0),
                lrc.timing_kind(song.text) if song.text else 'none', song.source or '-',
                len(song.track.cues), ' · ' + self.align_status if self.align_status else '')))
        width = max(len(k) for k, _ in rows)
        text = '\n'.join('%s  %s' % (k.ljust(width), v) for k, v in rows)
        return eclog.scrub(text) + '\n\n' + eclog.tail(60) + '\n'

    def copy_debug_info(self):
        text = self.debug_info()
        self.get_clipboard().set(text)
        self.flash(_('Debug info copied. It has no song names; check it before sending.'), 4000)

    # --- demo -----------------------------------------------------------------
    def load_demo(self):
        song = Song({'xesam:title': 'EchoType demo', 'mpris:length': 30_000_000})
        song.duration = 30
        self.song = song
        text = ('[00:01.00]<00:01.00>Big <00:01.40>words <00:01.80>for <00:02.20>every <00:02.70>line\n'
                '[00:03.60]\n[00:06.00]Line timed lyrics get spread by syllables\n[00:09.50]\n'
                '[00:12.00]<00:12.00>Aligned <00:12.60>words <00:13.00>land <00:13.40>on <00:13.70>time\n[00:15.00]\n')
        self.use_lyrics(song, text, 'demo')
