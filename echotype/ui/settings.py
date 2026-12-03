"""Settings panel (press Tab): slides over the caption window, so every
change is visible live. Every change saves immediately."""
import gi

gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from .. import __version__, capture, colors, overlay, store  # noqa: E402
from .. import i18n  # noqa: E402
from .. import log as eclog  # noqa: E402
from ..align.manager import nvidia_present, pack_python  # noqa: E402
from . import widget  # noqa: E402
from ..player import player_name  # noqa: E402
from ..i18n import _  # noqa: E402


SIZES = [(_('Keep current size'), None), (_('Compact caption · 480 × 180'), (480, 180)),
         (_('Caption bar · 800 × 220'), (800, 220)), (_('Classic · 900 × 400'), (900, 400)),
         (_('Wide video 16:9 · 960 × 540'), (960, 540)), (_('Square · 640 × 640'), (640, 640)),
         (_('Portrait 9:16 · 405 × 720'), (405, 720)), (_('Large portrait 9:16 · 540 × 960'), (540, 960))]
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
        done = Gtk.Button(icon_name='window-close-symbolic', tooltip_text=_('Close settings (Tab or Esc)'))
        done.add_css_class('flat')
        done.connect('clicked', lambda *_: self.main.close_settings())
        header.pack_end(done)
        view.add_top_bar(header)
        view.set_content(stack)
        self.set_child(view)
        self.add_css_class('echotype-settings')
        stack.add_titled_with_icon(self.display_page(), 'display', _('Display'), 'video-display-symbolic')
        stack.add_titled_with_icon(self.timing_page(), 'timing', _('Timing'), 'preferences-system-time-symbolic')
        stack.add_titled_with_icon(self.sources_page(), 'sources', _('Lyrics'), 'audio-x-generic-symbolic')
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
        look = Adw.PreferencesGroup(title=_('Captions'))
        style = self.choice(_('Caption style (K)'), 'caption_mode', [
            ('words', _('A few big words')), ('line', _('Whole line, karaoke'))])
        words = self.spin(_('Words per caption'), 'words', 1, 3, 1, 0, _('Keys 1 · 2 · 3'), rebuild=True)
        words.set_sensitive(self.s['caption_mode'] == 'words')
        style.connect('notify::selected', lambda r, _p: words.set_sensitive(r.get_selected() == 0))
        look.add(style)
        look.add(words)
        look.add(self.spin(_('Text height'), 'text_scale', 10, 60, 1, 0, _('% of window height'), scale=100))
        look.add(self.spin(_('Letter width'), 'letter_width', 40, 120, 2, 0, '%', scale=100))
        font_row = Adw.ActionRow(title=_('Font'))
        font_button = Gtk.FontDialogButton(dialog=Gtk.FontDialog(), valign=Gtk.Align.CENTER,
                                            use_size=False, level=Gtk.FontLevel.FAMILY)
        font_button.set_use_size(False)
        font_button.set_font_desc(Pango.FontDescription.from_string(self.s['font']))
        font_button.connect('notify::font-desc', lambda b, _: self.changed(
            'font', b.get_font_desc().get_family() or self.s['font']))
        font_row.add_suffix(font_button)
        look.add(font_row)
        self.color_mode = Adw.ComboRow(title=_('Colour from'), model=Gtk.StringList.new(list(colors.MODE_LABELS)))
        self.color_mode.set_selected(colors.MODES.index(self.s['color_mode'])
                                     if self.s['color_mode'] in colors.MODES else 0)
        self.color_mode.connect('notify::selected', self.color_mode_changed)
        look.add(self.color_mode)
        self.color_style = Adw.ComboRow(title=_('Colour style'),
                                        model=Gtk.StringList.new([x.title() for x in colors.STYLES]))
        self.color_style.set_selected(colors.STYLES.index(self.s['color_style'])
                                      if self.s['color_style'] in colors.STYLES else 0)
        self.color_style.connect('notify::selected', lambda r, _: (
            self.s.set('color_style', colors.STYLES[r.get_selected()]), self.main.refresh_color(force=True)))
        look.add(self.color_style)
        self.wallpaper_row = Adw.ActionRow(title=_('Wallpaper image'))
        pick = Gtk.Button(label=_('Choose…'), valign=Gtk.Align.CENTER)
        pick.connect('clicked', self.choose_wallpaper)
        auto = Gtk.Button(icon_name='edit-clear-symbolic', valign=Gtk.Align.CENTER,
                          tooltip_text=_('Detect the desktop wallpaper again'))
        auto.add_css_class('flat')
        auto.connect('clicked', lambda *_: self.set_wallpaper(''))
        self.wallpaper_row.add_suffix(auto)
        self.wallpaper_row.add_suffix(pick)
        look.add(self.wallpaper_row)
        color_row = Adw.ActionRow(title=_('Text colour'))
        self.color_row = color_row
        color_button = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False), valign=Gtk.Align.CENTER)
        color_button.set_rgba(_rgba(self.s['color']))
        color_button.connect('notify::rgba', lambda b, _: self.changed(
            'color', [round(v * 255) for v in (b.get_rgba().red, b.get_rgba().green, b.get_rgba().blue)]))
        color_row.add_suffix(color_button)
        look.add(color_row)
        music_size = self.spin(_('(MUSIC) size'), 'music_scale', 20, 150, 5, 0, _('% of caption height'), scale=100)
        music_size.set_sensitive(self.s['show_music'])
        look.add(self.switch(_('Show (MUSIC) in instrumental breaks'), 'show_music',
                             after=music_size.set_sensitive))
        look.add(music_size)
        look.add(self.choice(_('Second line (Y)'), 'second_line', [
            ('off', _('Off')), ('translation', _('Translation')), ('romanized', _('Romanized'))]))
        look.add(self.switch(_('Show play button and timer'), 'show_progress', _('Key V')))
        page.add(look)
        window = Adw.PreferencesGroup(title=_('Window'))
        window.add(self.spin(_('Background opacity'), 'opacity', 0, 100, 2, 0, '%', scale=100))
        size = Adw.ComboRow(title=_('Window size'), model=Gtk.StringList.new([n for n, _ in SIZES]),
                            subtitle=_('Tiling window managers may keep their own size; float the window '
                                     'or use fullscreen (F) there.'))
        size.connect('notify::selected', self.size_chosen)
        window.add(size)
        codes = [''] + list(i18n.LANGUAGES)
        language = Adw.ComboRow(title=_('Language'), model=Gtk.StringList.new(
            [_('System (%s)') % i18n.LANGUAGES.get(i18n.system_language(), 'English')]
            + list(i18n.LANGUAGES.values())))
        language.set_selected(codes.index(self.s['language']) if self.s['language'] in codes else 0)

        def language_chosen(row, _p):
            code = codes[row.get_selected()]
            if code != self.s['language']:
                self.s.set('language', code)
                row.set_subtitle(_('Restart EchoType to use it'))
        language.connect('notify::selected', language_chosen)
        window.add(language)
        reset = Adw.ButtonRow(title=_('Reset all settings'))
        reset.add_css_class('destructive-action')
        reset.connect('activated', self.reset)
        window.add(reset)
        page.add(window)
        page.add(self.widget_group())
        page.add(self.overlay_group())
        return page

    def discord_group(self):
        group = Adw.PreferencesGroup(
            title=_('Discord status'),
            description=_('Shows the song you are listening to in your Discord profile, through the '
                          'Discord app on this computer. Song titles and artists go to Discord. '
                          'Needs an application ID: create an application named EchoType at '
                          'discord.com/developers/applications and paste its Application ID here.'))
        group.add(self.switch(_('Show in Discord status'), 'discord', after=lambda _on: self.main.apply_discord()))
        entry = Adw.EntryRow(title=_('Discord application ID'), text=str(self.s['discord_app_id'] or ''),
                             input_purpose=Gtk.InputPurpose.DIGITS)

        def id_changed(row):
            value = ''.join(row.get_text().split())
            self.changed('discord_app_id', value)
            if value.isdigit() or not value:
                row.remove_css_class('error')
                self.main.apply_discord()
            else:
                row.add_css_class('error')
        entry.connect('changed', id_changed)
        group.add(entry)
        group.add(self.switch(_('Show the line being sung'), 'discord_line',
                              _('Instead of the artist; updated every few seconds'),
                              after=lambda _on: self.main.push_discord()))
        return group

    def overlay_group(self):
        group = Adw.PreferencesGroup(
            title=_('OBS overlay'),
            description=_('The words on a transparent background, as a page for an OBS browser source. '
                        'Only this computer can open it, and it gets no song titles.'))
        self.overlay_rows = []
        group.add(self.switch(_('Overlay for OBS'), 'overlay', after=self.overlay_toggled))
        self.overlay_address = Adw.ActionRow(title=overlay.address(int(self.s['overlay_port'])),
                                             subtitle_selectable=True, title_selectable=True)
        copy = Gtk.Button(icon_name='edit-copy-symbolic', valign=Gtk.Align.CENTER,
                          tooltip_text=_('Copy'), css_classes=['flat'])
        copy.connect('clicked', self.copy_overlay_address)
        preview = Gtk.Button(icon_name='web-browser-symbolic', valign=Gtk.Align.CENTER,
                             tooltip_text=_('Open in the browser'), css_classes=['flat'])
        preview.connect('clicked', lambda *_: Gtk.UriLauncher.new(
            overlay.address(int(self.s['overlay_port']))).launch(self.main, None, None))
        self.overlay_address.add_suffix(copy)
        self.overlay_address.add_suffix(preview)
        group.add(self.overlay_address)
        self.overlay_rows += [self.overlay_address,
                              self.choice(_('Position'), 'overlay_position',
                                          [('bottom', _('Bottom')), ('center', _('Centre')), ('top', _('Top'))]),
                              self.spin(_('Text height'), 'overlay_scale', 3, 60, 1, 0,
                                        _('% of the browser source height'), scale=100),
                              self.switch(_('Shadow under the words'), 'overlay_shadow')]
        port = Adw.SpinRow.new_with_range(1024, 65535, 1)
        port.set_title(_('Port'))
        port.set_subtitle(_('Change it only if another program uses this one'))
        port.set_value(self.s['overlay_port'])
        port.connect('notify::value', self.overlay_port_changed)
        self.overlay_rows.append(port)
        for row in self.overlay_rows[1:]:
            group.add(row)
        self.show_overlay_state()
        return group

    def show_overlay_state(self):
        on = bool(self.s['overlay'])
        for row in self.overlay_rows:
            row.set_sensitive(on)
        address = overlay.address(int(self.s['overlay_port']))
        self.overlay_address.set_title(address)
        if self.main.overlay_error:
            self.overlay_address.set_subtitle(_('Could not start: %s. Try another port.') % self.main.overlay_error)
        else:
            self.overlay_address.set_subtitle(_('In OBS: Sources → + → Browser, paste this address, '
                                                'width and height as your canvas'))

    def overlay_toggled(self, on):
        self.main.set_overlay(on)
        self.show_overlay_state()

    def overlay_port_changed(self, row, _param):
        self.s.set('overlay_port', int(row.get_value()))
        if self.s['overlay']:
            self.main.set_overlay(True)
        self.show_overlay_state()

    def copy_overlay_address(self, button):
        self.main.get_clipboard().set(overlay.address(int(self.s['overlay_port'])))
        self.main.flash(_('Copied'))

    def widget_group(self):
        group = Adw.PreferencesGroup(
            title=_('Widget'),
            description=_('A borderless strip with only the words. Double-click or right-click it to '
                        'come back here; scroll over it to resize.'))
        if not widget.supported():
            group.set_description(widget.why_not() + '.')
            return group
        show = Adw.ButtonRow(title=_('Show as widget (W)'))
        show.connect('activated', lambda *_: self.main.set_widget(True))
        group.add(show)
        group.add(self.choice(_('Layer'), 'widget_layer', widget.LAYERS))
        group.add(self.choice(_('Position'), 'widget_position', widget.POSITIONS))
        group.add(self.spin(_('Width'), 'widget_width', 240, 2400, 20, 0))
        group.add(self.spin(_('Height'), 'widget_height', 60, 600, 10, 0))
        group.add(self.spin(_('Distance from the edge'), 'widget_margin', 0, 600, 5, 0))
        group.add(self.spin(_('Backdrop opacity'), 'widget_opacity', 0, 100, 5, 0, '%', scale=100))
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
            title=_('Offset'), description=_('Positive values show lyrics later. Use the global offset for '
                                        'audio latency (Bluetooth ≈ +0.2 s). Keys: [ and ] nudge the current '
                                        'song, ( and ) the current player, { and } every song.'))
        sync_row = self.switch(_('Check sync with the speakers'), 'sync_check',
                               _('After play, seek or a new song, listens to the sound output for 4 s and '
                               'matches it with the song file to correct players that report their '
                               'position early or late. Kept in memory only.'))
        if not capture.available():
            sync_row.set_sensitive(False)
            sync_row.set_subtitle(_('Needs GStreamer "good" plugins (pulsesrc) or parec (pulseaudio-utils).'))
        song = self.main.song
        if capture.available() and song and not song.audio:
            sync_row.set_subtitle(_('Not for this song: it is streamed, and the check compares the sound with '
                                  'the song\'s file. If the words are early or late, use ( and ) for this '
                                  'player, [ and ] for this song, or Align streamed songs below.'))
        offsets.add(sync_row)
        offsets.add(self.spin(_('Global offset (seconds)'), 'global_offset', -3, 3, .05, 2,
                              _('Every song. + if the words come too early, − if too late')))
        self.player_offset = Adw.SpinRow.new_with_range(-3, 3, .05)
        self.player_offset.set_digits(2)
        self.player_offset.connect('notify::value', self.player_offset_changed)
        offsets.add(self.player_offset)
        self.show_player_offset()
        self.song_offset = Adw.SpinRow.new_with_range(-10, 10, .1)
        self.song_offset.set_title(_('This song (seconds)'))
        self.song_offset.set_subtitle(_('Keys [ and ]; for songs that are off by their own amount'))
        self.song_offset.set_digits(1)
        song = self.main.song
        self.song_offset.set_value(self.s['song_offsets'].get(song.key, 0.0) if song else 0.0)
        self.song_offset.set_sensitive(bool(song))
        self.song_offset.connect('notify::value', self.song_offset_changed)
        offsets.add(self.song_offset)
        page.add(offsets)

        players = Adw.PreferencesGroup(title=_('Player'), description=_('EchoType follows any MPRIS player.'))
        self.player_row = Adw.ComboRow(title=_('Follow'))
        self.player_names = []
        self.player_row.connect('notify::selected', self.player_selected)
        players.add(self.player_row)
        self.refresh_players()
        page.add(players)

        align = Adw.PreferencesGroup(
            title=_('Word alignment'),
            description=_('When only line timing exists, EchoType separates the vocals and aligns every word '
                        'on this computer, once per song (a few minutes the first time, at low priority). Nothing is uploaded.'))
        self.pack_row = Adw.ActionRow(title=_('Alignment pack'))
        self.pack_button = Gtk.Button(label=_('Install'), valign=Gtk.Align.CENTER)
        self.pack_button.connect('clicked', self.install_pack)
        self.pack_row.add_suffix(self.pack_button)
        align.add(self.pack_row)
        self.gpu_row = Adw.SwitchRow(title=_('Use the NVIDIA graphics card'), active=bool(self.s['use_gpu']))
        self.gpu_row.connect('notify::active', lambda r, _: self.s.set('use_gpu', r.get_active()))
        self.gpu_button = Gtk.Button(label=_('Add'), valign=Gtk.Align.CENTER)
        self.gpu_button.connect('clicked', self.install_gpu)
        self.gpu_row.add_suffix(self.gpu_button)
        align.add(self.gpu_row)
        align.add(self.switch(_('Align automatically'), 'auto_align',
                              _('Run on first play of a song with line-timed lyrics')))
        align.add(self.switch(_('Download language models when needed'), 'download_models',
                              _('Non-English lyrics (Russian, Japanese, Korean, Greek, Arabic, …) need a '
                              'model for that language, about 1.2 GB each, from Hugging Face.')))
        streams = self.switch(_('Align streamed songs'), 'capture_streams',
                              _('Records the system sound output while a streamed song (Spotify, browser) '
                              'plays, then aligns it. Other sounds playing at the time end up in the '
                              'recording; it stays on this computer and is deleted after alignment.'))
        if not capture.available():
            streams.set_sensitive(False)
            streams.set_subtitle(_('Needs GStreamer "good" plugins (pulsesrc) or parec (pulseaudio-utils).'))
        align.add(streams)
        now = Adw.ButtonRow(title=_('Align this song now (A)'))
        now.connect('activated', lambda *_: self.main.song and self.main.maybe_align(self.main.song, force=True))
        align.add(now)
        undo = Adw.ButtonRow(title=_('Undo last lyric change for this song'))
        undo.connect('activated', self.undo)
        align.add(undo)
        page.add(align)

        align.add(self.switch(
            _('Time my music folder in advance'), 'prealign',
            _('Songs not played yet are timed one at a time while EchoType is open, only on mains power. '
            'Looks up lyrics for them like when they are played.')))
        whisper = Adw.PreferencesGroup(
            title=_('Songs without lyrics'),
            description=_('Whisper can write lyrics for a song no source has, from its vocals. '
                        'Expect mistakes; fix them with the library (B).'))
        whisper.add(self.switch(_('Transcribe automatically'), 'transcribe_missing',
                                _('Only for songs with no lyrics anywhere. Press A to do it once.')))
        model = Adw.ComboRow(title=_('Transcription model'), model=Gtk.StringList.new(
            [_('Base · fastest'), _('Small · balanced'), _('Medium · best, slow')]),
            subtitle=_('Downloaded on first use (150 MB – 1.5 GB)'))
        model.set_selected(WHISPER.index(self.s['whisper_model']) if self.s['whisper_model'] in WHISPER else 1)
        model.connect('notify::selected', lambda r, _: self.s.set('whisper_model', WHISPER[r.get_selected()]))
        whisper.add(model)
        page.add(whisper)
        self.update_pack_row()
        return page

    def sources_page(self):
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            title=_('Lyrics sources'),
            description=_('Order: your library → .lrc/.ttml/.txt beside the audio file → LRCLIB. '
                        'Only title, artist, album and length are sent.'))
        group.add(self.switch(
            _('Community sources (unofficial)'), 'community_sources',
            _('Also ask NetEase and Better Lyrics, which often have word timing. These are unofficial '
            'endpoints: they can break, and song info goes to their servers.')))
        page.add(group)
        page.add(self.discord_group())
        files = Adw.PreferencesGroup(title=_('Files'))
        library = Adw.ButtonRow(title=_('Browse lyrics library (B)'))
        library.connect('activated', lambda *_: self.main.toggle_library())
        files.add(library)
        listening = Adw.ButtonRow(title=_('Listening stats (I)'))
        listening.connect('activated', lambda *_: self.main.toggle_panel('stats'))
        files.add(listening)
        fix = Adw.ButtonRow(title=_('Fix timing for this song (E)'))
        fix.connect('activated', lambda *_: self.main.song and self.main.song.text and self.main.toggle_fix())
        fix.set_sensitive(bool(self.main.song and self.main.song.text))
        files.add(fix)
        load = Adw.ButtonRow(title=_('Load lyrics file for this song (L)'))
        load.connect('activated', lambda *_: self.main.choose_lyrics_file())
        files.add(load)
        export = Adw.ButtonRow(title=_('Export lyrics of this song (X)'))
        export.connect('activated', lambda *_: self.main.export_lyrics())
        export.set_sensitive(bool(self.main.song and self.main.song.text))
        files.add(export)
        folder = Adw.ButtonRow(title=_('Open lyrics library folder'))
        folder.connect('activated', lambda *_: Gtk.FileLauncher.new(
            Gio.File.new_for_path(str(store.library_dir()))).launch(self.main, None, None))
        files.add(folder)
        page.add(files)
        about = Adw.PreferencesGroup(title='EchoType ' + __version__)
        about.add(self.switch(
            _('Check for updates'), 'check_updates',
            _('Shows a note when a new version is out. Asks GitHub for the latest version number '
            'about once a day; Flatpak installs also use Flatpak\'s own update check.'),
            after=self.main.updates_toggled))
        debug = Adw.ButtonRow(title=_('Copy debug info'))
        debug.connect('activated', lambda *_: self.main.copy_debug_info())
        about.add(debug)
        logs = Adw.ButtonRow(title=_('Open log folder'))
        logs.connect('activated', lambda *_: Gtk.FileLauncher.new(
            Gio.File.new_for_path(str(eclog.state_dir()))).launch(self.main, None, None))
        about.add(logs)
        page.add(about)
        if self.main.song:
            info = Adw.PreferencesGroup(title=_('Now playing'))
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

    def show_player_offset(self):
        player = self.main.player
        self.updating_offset = True
        self.player_offset.set_title(_('This player: %s (seconds)') % player_name(player.identity) if player
                                     else _('This player (seconds)'))
        self.player_offset.set_subtitle(_('Keys ( and ); for a player that is always early or late'))
        self.player_offset.set_value(self.main.player_offset())
        self.player_offset.set_sensitive(bool(player))
        self.updating_offset = False

    def player_offset_changed(self, row, _value):
        player = self.main.player
        if not player or getattr(self, 'updating_offset', False):
            return
        offsets = dict(self.s['player_offsets'])
        offsets[player.identity] = round(row.get_value(), 2)
        if not offsets[player.identity]:
            offsets.pop(player.identity)
        self.changed('player_offsets', offsets)

    def refresh_players(self):
        self.show_player_offset()
        watcher = self.main.watcher
        players = list(watcher.players.values()) if watcher else []
        names = [''] + [p.name for p in players]
        labels = [_('Whichever is playing')] + [player_name(p.identity) for p in players]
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
            self.pack_row.set_subtitle(_('Not installed · ~1.5 GB (PyTorch CPU, Demucs, aligner model)'))
        elif manager.verified == 'checking' or manager.verified is None:
            manager.available()
            self.pack_row.set_subtitle(_('Checking…'))
        elif manager.verified and manager.outdated():
            self.pack_row.set_subtitle(_('Ready · update adds ') + ' and '.join(sorted(manager.outdated())))
        elif manager.verified:
            self.pack_row.set_subtitle(_('Ready · ') + python)
        else:
            self.pack_row.set_subtitle(_('Broken installation · reinstall'))
        ready = bool(python and manager.verified is True)
        self.gpu_row.set_visible(ready and nvidia_present())
        self.gpu_row.set_activatable(bool(manager.gpu))
        self.gpu_button.set_visible(not manager.gpu)
        self.gpu_row.set_subtitle(_('Much faster word timing; falls back to the processor when the card is busy')
                                  if manager.gpu else _('Needs a PyTorch with CUDA: about 3 GB to download'))
        update = bool(python and manager.verified is True and manager.outdated())
        self.pack_button.set_label(_('Update') if update else _('Install'))
        self.pack_button.set_visible(update or not (python and manager.verified is True))

    def on_setup_event(self, payload):
        if payload.get('error'):
            self.update_pack_row(_('Failed: ') + payload['error'])
            self.pack_button.set_sensitive(True)
            self.gpu_button.set_sensitive(True)
        elif payload.get('stage'):
            self.update_pack_row(_('Step %d/%d · %s…') % (payload['step'], payload['steps'], payload['stage']))
        else:
            self.pack_button.set_sensitive(True)
            self.gpu_button.set_sensitive(True)
            self.update_pack_row()

    def install_pack(self, button):
        button.set_sensitive(False)
        self.main.aligner.install(update=button.get_label() == _('Update'))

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
                ((_('Chosen: ') if chosen else _('Detected: ')) + found.name) if found else
                _('Not detected on this desktop · choose an image'))

    def choose_wallpaper(self, *args):
        dialog = Gtk.FileDialog(title=_('Choose an image'))
        images = Gtk.FileFilter(name=_('Images'))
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
        # Settings that drive something running, not just the drawing.
        if self.main.overlay_server:
            self.main.set_overlay(False)
        if self.main.watcher:
            self.main.watcher.pin(self.s['pinned_player'])
        self.main.refresh_color()
        self.main.rebuild()
        self.main.close_settings()
