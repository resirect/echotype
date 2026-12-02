"""Settings panel (press Tab): slides over the caption window, so every
change is visible live. Every change saves immediately."""
import gi

gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from .. import __version__, capture, colors, store  # noqa: E402
from ..align.manager import nvidia_present, pack_python  # noqa: E402
from . import widget  # noqa: E402


SIZES = [('Keep current size', None), ('Compact caption · 480 × 180', (480, 180)),
         ('Caption bar · 800 × 220', (800, 220)), ('Classic · 900 × 400', (900, 400)),
         ('Wide video 16:9 · 960 × 540', (960, 540)), ('Square · 640 × 640', (640, 640)),
         ('Portrait 9:16 · 405 × 720', (405, 720)), ('Large portrait 9:16 · 540 × 960', (540, 960))]
WHISPER = ['base', 'small', 'medium']


def _rgba(color):
    rgba = Gdk.RGBA()
    rgba.red, rgba.green, rgba.blue, rgba.alpha = (*(c / 255 for c in color), 1.0)
    return rgba


class SettingsPanel(Adw.Bin):
    def __init__(self, main, page=None):
        super().__init__()
        self.main = main
        self.s = main.settings
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        switcher = Adw.ViewSwitcher(policy=Adw.ViewSwitcherPolicy.WIDE)
        stack = Adw.ViewStack()
        switcher.set_stack(stack)
        header.set_title_widget(switcher)
        done = Gtk.Button(icon_name='window-close-symbolic', tooltip_text='Close settings (Tab or Esc)')
        done.add_css_class('flat')
        done.connect('clicked', lambda *_: self.main.close_settings())
        header.pack_end(done)
        view.add_top_bar(header)
        view.set_content(stack)
        self.set_child(view)
        self.add_css_class('echotype-settings')
        stack.add_titled_with_icon(self.display_page(), 'display', 'Display', 'video-display-symbolic')
        stack.add_titled_with_icon(self.timing_page(), 'timing', 'Timing', 'preferences-system-time-symbolic')
        stack.add_titled_with_icon(self.sources_page(), 'sources', 'Lyrics', 'audio-x-generic-symbolic')
        if page:
            stack.set_visible_child_name(page)
        self.update_color_rows()

    # --- helpers ------------------------------------------------------------
    def changed(self, key, value, rebuild=False):
        self.s.set(key, value)
        if rebuild:
            self.main.rebuild()
        self.main.update(immediate=True)
        self.main.area.queue_draw()

    def spin(self, title, key, low, high, step, digits, subtitle='', rebuild=False, scale=1.0):
        row = Adw.SpinRow.new_with_range(low, high, step)
        row.set_title(title)
        if subtitle:
            row.set_subtitle(subtitle)
        row.set_digits(digits)
        row.set_value(self.s[key] * scale)
        row.connect('notify::value', lambda r, _: self.changed(key, r.get_value() / scale, rebuild))
        return row

    def switch(self, title, key, subtitle='', rebuild=False, after=None):
        row = Adw.SwitchRow(title=title, subtitle=subtitle)
        row.set_active(bool(self.s[key]))

        def toggled(r, _):
            self.changed(key, r.get_active(), rebuild)
            if after:
                after(r.get_active())
        row.connect('notify::active', toggled)
        return row

    # --- pages --------------------------------------------------------------
    def display_page(self):
        page = Adw.PreferencesPage()
        look = Adw.PreferencesGroup(title='Captions')
        look.add(self.spin('Words per caption', 'words', 1, 3, 1, 0, 'Keys 1 · 2 · 3', rebuild=True))
        look.add(self.spin('Text height', 'text_scale', 10, 60, 1, 0, '% of window height', scale=100))
        look.add(self.spin('Letter width', 'letter_width', 40, 120, 2, 0, '%', scale=100))
        font_row = Adw.ActionRow(title='Font')
        font_button = Gtk.FontDialogButton(dialog=Gtk.FontDialog(), valign=Gtk.Align.CENTER,
                                            use_size=False, level=Gtk.FontLevel.FAMILY)
        font_button.set_use_size(False)
        font_button.set_font_desc(Pango.FontDescription.from_string(self.s['font']))
        font_button.connect('notify::font-desc', lambda b, _: self.changed(
            'font', b.get_font_desc().get_family() or self.s['font']))
        font_row.add_suffix(font_button)
        look.add(font_row)
        self.color_mode = Adw.ComboRow(title='Colour from', model=Gtk.StringList.new(list(colors.MODE_LABELS)))
        self.color_mode.set_selected(colors.MODES.index(self.s['color_mode'])
                                     if self.s['color_mode'] in colors.MODES else 0)
        self.color_mode.connect('notify::selected', self.color_mode_changed)
        look.add(self.color_mode)
        self.color_style = Adw.ComboRow(title='Colour style',
                                        model=Gtk.StringList.new([x.title() for x in colors.STYLES]))
        self.color_style.set_selected(colors.STYLES.index(self.s['color_style'])
                                      if self.s['color_style'] in colors.STYLES else 0)
        self.color_style.connect('notify::selected', lambda r, _: (
            self.s.set('color_style', colors.STYLES[r.get_selected()]), self.main.refresh_color(force=True)))
        look.add(self.color_style)
        self.wallpaper_row = Adw.ActionRow(title='Wallpaper image')
        pick = Gtk.Button(label='Choose…', valign=Gtk.Align.CENTER)
        pick.connect('clicked', self.choose_wallpaper)
        auto = Gtk.Button(icon_name='edit-clear-symbolic', valign=Gtk.Align.CENTER,
                          tooltip_text='Detect the desktop wallpaper again')
        auto.add_css_class('flat')
        auto.connect('clicked', lambda *_: self.set_wallpaper(''))
        self.wallpaper_row.add_suffix(auto)
        self.wallpaper_row.add_suffix(pick)
        look.add(self.wallpaper_row)
        color_row = Adw.ActionRow(title='Text colour')
        self.color_row = color_row
        color_button = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False), valign=Gtk.Align.CENTER)
        color_button.set_rgba(_rgba(self.s['color']))
        color_button.connect('notify::rgba', lambda b, _: self.changed(
            'color', [round(v * 255) for v in (b.get_rgba().red, b.get_rgba().green, b.get_rgba().blue)]))
        color_row.add_suffix(color_button)
        look.add(color_row)
        music_size = self.spin('(MUSIC) size', 'music_scale', 20, 150, 5, 0, '% of caption height', scale=100)
        music_size.set_sensitive(self.s['show_music'])
        look.add(self.switch('Show (MUSIC) in instrumental breaks', 'show_music',
                             after=music_size.set_sensitive))
        look.add(music_size)
        look.add(self.choice('Second line (Y)', 'second_line', [
            ('off', 'Off'), ('translation', 'Translation'), ('romanized', 'Romanized')]))
        look.add(self.switch('Show play button and timer', 'show_progress', 'Key V'))
        page.add(look)
        window = Adw.PreferencesGroup(title='Window')
        window.add(self.spin('Background opacity', 'opacity', 0, 100, 2, 0, '%', scale=100))
        size = Adw.ComboRow(title='Window size', model=Gtk.StringList.new([n for n, _ in SIZES]),
                            subtitle='Tiling window managers may keep their own size; float the window '
                                     'or use fullscreen (F) there.')
        size.connect('notify::selected', self.size_chosen)
        window.add(size)
        reset = Adw.ButtonRow(title='Reset all settings')
        reset.add_css_class('destructive-action')
        reset.connect('activated', self.reset)
        window.add(reset)
        page.add(window)
        page.add(self.widget_group())
        return page

    def widget_group(self):
        group = Adw.PreferencesGroup(
            title='Widget',
            description='A borderless strip with only the words. Double-click or right-click it to '
                        'come back here; scroll over it to resize.')
        if not widget.supported():
            group.set_description(widget.why_not() + '.')
            return group
        show = Adw.ButtonRow(title='Show as widget (W)')
        show.connect('activated', lambda *_: self.main.set_widget(True))
        group.add(show)
        group.add(self.choice('Layer', 'widget_layer', widget.LAYERS))
        group.add(self.choice('Position', 'widget_position', widget.POSITIONS))
        group.add(self.spin('Width', 'widget_width', 240, 2400, 20, 0))
        group.add(self.spin('Height', 'widget_height', 60, 600, 10, 0))
        group.add(self.spin('Distance from the edge', 'widget_margin', 0, 600, 5, 0))
        group.add(self.spin('Backdrop opacity', 'widget_opacity', 0, 100, 5, 0, '%', scale=100))
        return group

    def choice(self, title, key, options):
        values = [value for value, _ in options]
        row = Adw.ComboRow(title=title, model=Gtk.StringList.new([label for _, label in options]))
        row.set_selected(values.index(self.s[key]) if self.s[key] in values else 0)
        row.connect('notify::selected', lambda r, _: self.changed(key, values[r.get_selected()]))
        return row

    def timing_page(self):
        page = Adw.PreferencesPage()
        offsets = Adw.PreferencesGroup(
            title='Offset', description='Positive values show lyrics later. Use the global offset for '
                                        'audio latency (Bluetooth ≈ +0.2 s). Keys: [ and ] nudge the current '
                                        'song, { and } every song.')
        sync_row = self.switch('Check sync with the speakers', 'sync_check',
                               'After play, seek or a new song, listens to the sound output for 4 s and '
                               'matches it with the song file to correct players that report their '
                               'position early or late. Kept in memory only.')
        if not capture.available():
            sync_row.set_sensitive(False)
            sync_row.set_subtitle('Needs GStreamer "good" plugins (pulsesrc) or parec (pulseaudio-utils).')
        song = self.main.song
        if capture.available() and song and not song.audio:
            sync_row.set_subtitle('Not for this song: it is streamed, and the check compares the sound with '
                                  'the song\'s file. If its words are early or late, use [ and ] for this '
                                  'song, or Align streamed songs below.')
        offsets.add(sync_row)
        offsets.add(self.spin('Global offset (seconds)', 'global_offset', -3, 3, .05, 2,
                              'Every song. + if the words come too early, − if too late'))
        self.song_offset = Adw.SpinRow.new_with_range(-10, 10, .1)
        self.song_offset.set_title('This song (seconds)')
        self.song_offset.set_subtitle('Keys [ and ]; for songs that are off by their own amount')
        self.song_offset.set_digits(1)
        song = self.main.song
        self.song_offset.set_value(self.s['song_offsets'].get(song.key, 0.0) if song else 0.0)
        self.song_offset.set_sensitive(bool(song))
        self.song_offset.connect('notify::value', self.song_offset_changed)
        offsets.add(self.song_offset)
        page.add(offsets)

        players = Adw.PreferencesGroup(title='Player', description='EchoType follows any MPRIS player.')
        self.player_row = Adw.ComboRow(title='Follow')
        self.player_names = []
        self.player_row.connect('notify::selected', self.player_selected)
        players.add(self.player_row)
        self.refresh_players()
        page.add(players)

        align = Adw.PreferencesGroup(
            title='Word alignment',
            description='When only line timing exists, EchoType separates the vocals and aligns every word '
                        'on this computer, once per song (a few minutes the first time, at low priority). Nothing is uploaded.')
        self.pack_row = Adw.ActionRow(title='Alignment pack')
        self.pack_button = Gtk.Button(label='Install', valign=Gtk.Align.CENTER)
        self.pack_button.connect('clicked', self.install_pack)
        self.pack_row.add_suffix(self.pack_button)
        align.add(self.pack_row)
        self.gpu_row = Adw.SwitchRow(title='Use the NVIDIA graphics card', active=bool(self.s['use_gpu']))
        self.gpu_row.connect('notify::active', lambda r, _: self.s.set('use_gpu', r.get_active()))
        self.gpu_button = Gtk.Button(label='Add', valign=Gtk.Align.CENTER)
        self.gpu_button.connect('clicked', self.install_gpu)
        self.gpu_row.add_suffix(self.gpu_button)
        align.add(self.gpu_row)
        align.add(self.switch('Align automatically', 'auto_align',
                              'Run on first play of a song with line-timed lyrics'))
        align.add(self.switch('Download language models when needed', 'download_models',
                              'Non-English lyrics (Russian, Japanese, Korean, Greek, Arabic, …) need a '
                              'model for that language, about 1.2 GB each, from Hugging Face.'))
        streams = self.switch('Align streamed songs', 'capture_streams',
                              'Records the system sound output while a streamed song (Spotify, browser) '
                              'plays, then aligns it. Other sounds playing at the time end up in the '
                              'recording; it stays on this computer and is deleted after alignment.')
        if not capture.available():
            streams.set_sensitive(False)
            streams.set_subtitle('Needs GStreamer "good" plugins (pulsesrc) or parec (pulseaudio-utils).')
        align.add(streams)
        now = Adw.ButtonRow(title='Align this song now (A)')
        now.connect('activated', lambda *_: self.main.song and self.main.maybe_align(self.main.song, force=True))
        align.add(now)
        undo = Adw.ButtonRow(title='Undo last lyric change for this song')
        undo.connect('activated', self.undo)
        align.add(undo)
        page.add(align)

        align.add(self.switch(
            'Time my music folder in advance', 'prealign',
            'Songs not played yet are timed one at a time while EchoType is open, only on mains power. '
            'Looks up lyrics for them like when they are played.'))
        whisper = Adw.PreferencesGroup(
            title='Songs without lyrics',
            description='Whisper can write lyrics for a song no source has, from its vocals. '
                        'Expect mistakes; fix them with the library (B).')
        whisper.add(self.switch('Transcribe automatically', 'transcribe_missing',
                                'Only for songs with no lyrics anywhere. Press A to do it once.'))
        model = Adw.ComboRow(title='Transcription model', model=Gtk.StringList.new(
            ['Base · fastest', 'Small · balanced', 'Medium · best, slow']),
            subtitle='Downloaded on first use (150 MB – 1.5 GB)')
        model.set_selected(WHISPER.index(self.s['whisper_model']) if self.s['whisper_model'] in WHISPER else 1)
        model.connect('notify::selected', lambda r, _: self.s.set('whisper_model', WHISPER[r.get_selected()]))
        whisper.add(model)
        page.add(whisper)
        self.update_pack_row()
        return page

    def sources_page(self):
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            title='Lyrics sources',
            description='Order: your library → .lrc/.ttml beside the audio file → LRCLIB. '
                        'Only title, artist, album and length are sent.')
        group.add(self.switch(
            'Community sources (unofficial)', 'community_sources',
            'Also ask NetEase and Better Lyrics, which often have word timing. These are unofficial '
            'endpoints: they can break, and song info goes to their servers.'))
        page.add(group)
        files = Adw.PreferencesGroup(title='Files')
        library = Adw.ButtonRow(title='Browse lyrics library (B)')
        library.connect('activated', lambda *_: self.main.toggle_library())
        files.add(library)
        fix = Adw.ButtonRow(title='Fix timing for this song (E)')
        fix.connect('activated', lambda *_: self.main.song and self.main.song.text and self.main.toggle_fix())
        fix.set_sensitive(bool(self.main.song and self.main.song.text))
        files.add(fix)
        load = Adw.ButtonRow(title='Load lyrics file for this song (L)')
        load.connect('activated', lambda *_: self.main.choose_lyrics_file())
        files.add(load)
        export = Adw.ButtonRow(title='Export lyrics of this song (X)')
        export.connect('activated', lambda *_: self.main.export_lyrics())
        export.set_sensitive(bool(self.main.song and self.main.song.text))
        files.add(export)
        folder = Adw.ButtonRow(title='Open lyrics library folder')
        folder.connect('activated', lambda *_: Gtk.FileLauncher.new(
            Gio.File.new_for_path(str(store.library_dir()))).launch(self.main, None, None))
        files.add(folder)
        page.add(files)
        about = Adw.PreferencesGroup(title='EchoType ' + __version__)
        about.add(self.switch(
            'Check for updates', 'check_updates',
            'Shows a note when a new version is out. Asks GitHub for the latest version number '
            'about once a day; Flatpak installs also use Flatpak\'s own update check.',
            after=self.main.updates_toggled))
        page.add(about)
        if self.main.song:
            info = Adw.PreferencesGroup(title='Now playing')
            row = Adw.ActionRow(title=store.song_label(self.main.song.metadata),
                                subtitle=self.main.song.status)
            row.set_subtitle_lines(3)
            info.add(row)
            page.add(info)
        return page

    # --- callbacks ------------------------------------------------------------
    def song_offset_changed(self, row, _):
        song = self.main.song
        if not song:
            return
        offsets = dict(self.s['song_offsets'])
        offsets[song.key] = round(row.get_value(), 2)
        if not offsets[song.key]:
            offsets.pop(song.key)
        self.changed('song_offsets', offsets)

    def refresh_players(self):
        watcher = self.main.watcher
        players = list(watcher.players.values()) if watcher else []
        names = [''] + [p.name for p in players]
        labels = ['Whichever is playing'] + [p.identity for p in players]
        if names == self.player_names:
            return
        self.player_names = names
        self.updating = True
        self.player_row.set_model(Gtk.StringList.new(labels))
        pinned = self.s['pinned_player']
        self.player_row.set_selected(names.index(pinned) if pinned in names else 0)
        self.updating = False

    def player_selected(self, row, _):
        if getattr(self, 'updating', False) or not self.player_names:
            return
        name = self.player_names[row.get_selected()]
        self.s.set('pinned_player', name)
        if self.main.watcher:
            self.main.watcher.pin(name)

    def update_pack_row(self, message=None):
        manager = self.main.aligner
        python = pack_python(self.s)
        if message:
            self.pack_row.set_subtitle(message)
        elif not python:
            self.pack_row.set_subtitle('Not installed · ~1.5 GB (PyTorch CPU, Demucs, aligner model)')
        elif manager.verified == 'checking' or manager.verified is None:
            manager.available()
            self.pack_row.set_subtitle('Checking…')
        elif manager.verified and manager.outdated():
            self.pack_row.set_subtitle('Ready · update adds ' + ' and '.join(sorted(manager.outdated())))
        elif manager.verified:
            self.pack_row.set_subtitle('Ready · ' + python)
        else:
            self.pack_row.set_subtitle('Broken installation · reinstall')
        ready = bool(python and manager.verified is True)
        self.gpu_row.set_visible(ready and nvidia_present())
        self.gpu_row.set_activatable(bool(manager.gpu))
        self.gpu_button.set_visible(not manager.gpu)
        self.gpu_row.set_subtitle('Much faster word timing; falls back to the processor when the card is busy'
                                  if manager.gpu else 'Needs a PyTorch with CUDA: about 3 GB to download')
        update = bool(python and manager.verified is True and manager.outdated())
        self.pack_button.set_label('Update' if update else 'Install')
        self.pack_button.set_visible(update or not (python and manager.verified is True))

    def on_setup_event(self, payload):
        if payload.get('error'):
            self.update_pack_row('Failed: ' + payload['error'])
            self.pack_button.set_sensitive(True)
            self.gpu_button.set_sensitive(True)
        elif payload.get('stage'):
            self.update_pack_row('Step %d/%d · %s…' % (payload['step'], payload['steps'], payload['stage']))
        else:
            self.pack_button.set_sensitive(True)
            self.gpu_button.set_sensitive(True)
            self.update_pack_row()

    def install_pack(self, button):
        button.set_sensitive(False)
        self.main.aligner.install(update=button.get_label() == 'Update')

    def install_gpu(self, button):
        button.set_sensitive(False)
        self.gpu_row.set_active(True)
        self.main.aligner.install(gpu=True)

    def color_mode_changed(self, row, _):
        mode = colors.MODES[row.get_selected()]
        self.s.set('color_mode', mode)
        self.update_color_rows()
        self.main.refresh_color(force=True)
        self.main.area.queue_draw()

    def update_color_rows(self):
        mode = self.s['color_mode']
        self.color_style.set_visible(mode != 'manual')
        note = getattr(self.main, 'color_note', '') if mode != 'manual' else ''
        self.color_mode.set_subtitle(GLib.markup_escape_text(note))
        self.wallpaper_row.set_visible(mode == 'wallpaper')
        self.color_row.set_visible(mode == 'manual')
        if mode == 'wallpaper':
            chosen = colors._path(self.s['wallpaper_image'])
            found = chosen or colors.current_wallpaper()
            self.wallpaper_row.set_subtitle(
                (('Chosen: ' if chosen else 'Detected: ') + found.name) if found else
                'Not detected on this desktop · choose an image')

    def choose_wallpaper(self, *args):
        dialog = Gtk.FileDialog(title='Choose an image')
        images = Gtk.FileFilter(name='Images')
        images.add_mime_type('image/*')
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(images)
        dialog.set_filters(filters)

        def chosen(dialog, result):
            try:
                self.set_wallpaper(dialog.open_finish(result).get_path())
            except GLib.Error:
                pass
        dialog.open(self.main, None, chosen)

    def set_wallpaper(self, path):
        self.s.set('wallpaper_image', path or '')
        self.update_color_rows()
        self.main.refresh_color(force=True)

    def size_chosen(self, row, _):
        size = SIZES[row.get_selected()][1]
        if size:
            self.main.apply_size(*size)

    def undo(self, *args):
        song = self.main.song
        if song:
            text = store.undo_library(song.metadata)
            if text:
                self.main.use_lyrics(song, text, 'previous version')

    def reset(self, *args):
        self.s.reset()
        self.main.rebuild()
        self.main.close_settings()
