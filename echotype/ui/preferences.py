"""All settings: a window of its own, so the captions stay in view while
something changes. Categories on the left, a search box over them (typing
anywhere starts a search), and each page is built the first time it is shown.
The window is kept after closing, so it opens again at once.
"""
import gi

gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from .. import __version__, capture, colors, overlay, store  # noqa: E402
from .. import i18n  # noqa: E402
from .. import log as eclog  # noqa: E402
from ..align.manager import nvidia_present, pack_python  # noqa: E402
from ..i18n import _  # noqa: E402
from ..player import player_name  # noqa: E402
from . import widget  # noqa: E402
from .controls import Controls  # noqa: E402

SIZES = [(_('Keep current size'), None), (_('Compact caption · 480 × 180'), (480, 180)),
         (_('Caption bar · 800 × 220'), (800, 220)), (_('Classic · 900 × 400'), (900, 400)),
         (_('Wide video 16:9 · 960 × 540'), (960, 540)), (_('Square · 640 × 640'), (640, 640)),
         (_('Portrait 9:16 · 405 × 720'), (405, 720)), (_('Large portrait 9:16 · 540 × 960'), (540, 960))]
WHISPER = ['base', 'small', 'medium']
NEEDS_CAPTURE = _('Needs GStreamer "good" plugins (pulsesrc) or parec (pulseaudio-utils).')

# name, title, icon
CATEGORIES = [
    ('look', _('Look'), 'preferences-desktop-appearance-symbolic'),
    ('window', _('Window'), 'video-display-symbolic'),
    ('sync', _('Sync'), 'preferences-system-time-symbolic'),
    ('timing', _('Word timing'), 'format-text-rich-symbolic'),
    ('lyrics', _('Lyrics'), 'text-x-generic-symbolic'),
    ('sharing', _('Sharing'), 'send-to-symbolic'),
    ('general', _('General'), 'preferences-system-symbolic'),
]


def matches(query, *texts):
    """Every word of the search appears somewhere in the texts."""
    haystack = ' '.join(t for t in texts if t).lower()
    return all(word in haystack for word in query.lower().split())


class SettingsView(Adw.BreakpointBin, Controls):
    """All settings, shown in a window of its own (window.open_settings_window).

    A widget rather than a window, so the narrow layout does not depend on the
    window class. Nothing slow may run while it is built: the wallpaper shown
    on the Look page comes from the colour job (window.found_wallpaper)."""

    def __init__(self, main):
        super().__init__(width_request=360, height_request=300)
        self.init_controls(main)
        self.add_css_class('echotype-settings')
        self.pages = {}      # name -> built Adw.PreferencesPage
        self.index = []      # (category, group title, row) for search
        self.current = CATEGORIES[0][0]

        # Sidebar: search over the category list.
        sidebar = Adw.ToolbarView()
        sidebar.add_top_bar(Adw.HeaderBar(show_end_title_buttons=False,
                                          title_widget=Adw.WindowTitle(title=_('Settings'))))
        self.search = Gtk.SearchEntry(placeholder_text=_('Search settings'), margin_start=12,
                                      margin_end=12, margin_bottom=6)
        self.search.set_key_capture_widget(self)
        self.search.connect('search-changed', self.search_changed)
        self.search.connect('stop-search', self.escape)  # Esc while typing (the box has focus)
        self.categories = Gtk.ListBox(css_classes=['navigation-sidebar'])
        self.category_rows = {}
        for name, title, icon in CATEGORIES:
            box = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=6)
            box.append(Gtk.Image(icon_name=icon))
            box.append(Gtk.Label(label=title, xalign=0))
            row = Gtk.ListBoxRow(child=box)
            row.name = name
            self.category_rows[name] = row
            self.categories.append(row)
        self.categories.connect('row-activated', lambda _b, row: self.show_page(row.name))
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        column.append(self.search)
        column.append(Gtk.ScrolledWindow(child=self.categories, vexpand=True,
                                         hscrollbar_policy=Gtk.PolicyType.NEVER))
        sidebar.set_content(column)

        # Content: the chosen category's page (or the search results).
        content = Adw.ToolbarView()
        self.content_title = Adw.WindowTitle()
        content.add_top_bar(Adw.HeaderBar(title_widget=self.content_title))
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=120)
        content.set_content(self.stack)

        self.split = Adw.NavigationSplitView(min_sidebar_width=210, max_sidebar_width=260)
        self.split.set_sidebar(Adw.NavigationPage(title=_('Settings'), child=sidebar))
        self.content_page = Adw.NavigationPage(title='', child=content, tag='content')
        self.split.set_content(self.content_page)
        self.set_child(self.split)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse('max-width: 600sp'))
        narrow.add_setter(self.split, 'collapsed', True)
        self.add_breakpoint(narrow)

        keys = Gtk.EventControllerKey()
        keys.connect('key-pressed', self.on_key)
        self.add_controller(keys)
        self.show_page(self.current)

    # --- navigation -------------------------------------------------------------------
    def escape(self, *args):
        """Esc: clear the search first, then close."""
        if self.search.get_text():
            self.search.set_text('')
        else:
            self.close_view()

    def close_view(self):
        if self.get_root():
            self.get_root().close()

    def on_key(self, _controller, keyval, _keycode, _state):
        if keyval == Gdk.KEY_Escape:
            self.escape()
            return True
        return False

    def page(self, name):
        if name not in self.pages:
            built = getattr(self, name + '_page')()
            self.pages[name] = built
            self.stack.add_named(built, name)
            title = dict((n, t) for n, t, _i in CATEGORIES)[name]
            for group, row in self.rows_of(built):
                self.index.append((title, group, row))
        return self.pages[name]

    @staticmethod
    def rows_of(page):
        """(group title, row) for every setting row in a page."""
        out = []

        def walk(widget, group):
            child = widget.get_first_child()
            while child:
                if isinstance(child, Adw.PreferencesGroup):
                    walk(child, child.get_title())
                elif isinstance(child, Adw.PreferencesRow):
                    out.append((group, child))
                    if isinstance(child, Adw.ExpanderRow):
                        walk(child, group)  # the rows folded inside it
                else:
                    walk(child, group)
                child = child.get_next_sibling()
        walk(page, '')
        return out

    def show_page(self, name, focus=None):
        self.current = name
        self.page(name)
        self.stack.set_visible_child_name(name)
        title = dict((n, t) for n, t, _i in CATEGORIES)[name]
        self.content_title.set_title(title)
        self.content_page.set_title(title)
        self.categories.select_row(self.category_rows[name])
        self.split.set_show_content(True)
        if focus is not None:
            def land():
                folded = focus.get_ancestor(Adw.ExpanderRow)
                if folded:
                    folded.set_expanded(True)
                focus.grab_focus()
                focus.add_css_class('search-hit')
                GLib.timeout_add(1600, lambda: (focus.remove_css_class('search-hit'), False)[1])
                return False
            GLib.idle_add(land)

    def search_changed(self, entry):
        query = entry.get_text().strip()
        if not query:
            self.show_page(self.current)
            return
        for name, _t, _i in CATEGORIES:
            self.page(name)
        results = Adw.PreferencesPage()
        group = Adw.PreferencesGroup()
        found = 0
        for category, group_title, row in self.index:
            title = row.get_title()
            subtitle = row.get_subtitle() if isinstance(row, Adw.ActionRow) else ''
            if not title or not row.get_visible() or not matches(query, title, subtitle, group_title, category):
                continue
            where = category + (' › ' + group_title if group_title else '')
            hit = Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(where), activatable=True)
            hit.add_suffix(Gtk.Image(icon_name='go-next-symbolic'))
            name = next(n for n, t, _i in CATEGORIES if t == category)
            hit.connect('activated', lambda _r, n=name, target=row: self.jump(n, target))
            group.add(hit)
            found += 1
        if not found:
            group.set_description(_('Nothing found for “%s”') % GLib.markup_escape_text(query))
        results.add(group)
        old = self.stack.get_child_by_name('results')
        if old:
            self.stack.remove(old)
        self.stack.add_named(results, 'results')
        self.stack.set_visible_child_name('results')
        self.content_title.set_title(_('Search'))
        self.categories.unselect_all()
        self.split.set_show_content(True)

    def jump(self, name, row):
        self.search.set_text('')
        self.show_page(name, focus=row)

    # --- pages --------------------------------------------------------------------------
    def look_page(self):
        page = Adw.PreferencesPage()
        look = Adw.PreferencesGroup(title=_('Captions'))
        style = self.widget_row(_('Caption style (K)'), self.style_tiles())
        words = self.spin(_('Words per caption'), 'words', 1, 3, 1, 0, _('Keys 1 · 2 · 3'), rebuild=True)
        self.bind(lambda: words.set_sensitive(self.s['caption_mode'] == 'words'))()
        look.add(style)
        look.add(words)
        look.add(self.slider(_('Text height'), 'text_scale', 10, 60, 1, subtitle=_('% of window height')))
        look.add(self.slider(_('Letter width'), 'letter_width', 40, 120, 2))
        font_row = Adw.ActionRow(title=_('Font'))
        font_button = Gtk.FontDialogButton(dialog=Gtk.FontDialog(), valign=Gtk.Align.CENTER,
                                            use_size=False, level=Gtk.FontLevel.FAMILY)
        self.bind(lambda: font_button.set_font_desc(Pango.FontDescription.from_string(self.s['font'])))()
        font_button.connect('notify::font-desc', lambda b, _: self.changed(
            'font', b.get_font_desc().get_family() or self.s['font']))
        font_row.add_suffix(font_button)
        look.add(font_row)
        page.add(look)

        colour = Adw.PreferencesGroup(title=_('Colour'))
        self.color_mode = self.widget_row(_('Colour from'), self.colour_picker())
        colour.add(self.color_mode)
        self.color_style = self.choice(_('Colour style'), 'color_style',
                                       [(x, x.title()) for x in colors.STYLES],
                                       after=lambda _v: self.main.refresh_color(force=True))
        colour.add(self.color_style)
        self.wallpaper_row = Adw.ActionRow(title=_('Wallpaper image'))
        pick = Gtk.Button(label=_('Choose…'), valign=Gtk.Align.CENTER)
        pick.connect('clicked', self.choose_wallpaper)
        auto = Gtk.Button(icon_name='edit-clear-symbolic', valign=Gtk.Align.CENTER, css_classes=['flat'],
                          tooltip_text=_('Detect the desktop wallpaper again'))
        auto.connect('clicked', lambda *_: self.set_wallpaper(''))
        self.wallpaper_row.add_suffix(auto)
        self.wallpaper_row.add_suffix(pick)
        colour.add(self.wallpaper_row)
        self.bind(self.update_color_rows)()
        page.add(colour)

        extra = Adw.PreferencesGroup(title=_('On screen'))
        music_size = self.slider(_('(MUSIC) size'), 'music_scale', 20, 150, 5, subtitle=_('% of caption height'))
        extra.add(self.switch(_('Show (MUSIC) in instrumental breaks'), 'show_music'))
        self.bind(lambda: music_size.set_sensitive(bool(self.s['show_music'])))()
        extra.add(music_size)
        extra.add(self.choice(_('Second line (Y)'), 'second_line', [
            ('off', _('Off')), ('translation', _('Translation')), ('romanized', _('Romanized'))]))
        extra.add(self.switch(_('Show play button and timer'), 'show_progress', _('Key V')))
        page.add(extra)
        return page

    def window_page(self):
        page = Adw.PreferencesPage()
        window = Adw.PreferencesGroup(title=_('Window'))
        window.add(self.slider(_('Background opacity'), 'opacity', 0, 100, 2))
        size = Adw.ComboRow(title=_('Window size'), model=Gtk.StringList.new([n for n, _ in SIZES]),
                            subtitle=_('Tiling window managers may keep their own size; float the window '
                                       'or use fullscreen (F) there.'))
        size.connect('notify::selected', self.size_chosen)
        window.add(size)
        page.add(window)
        page.add(self.widget_group())
        return page

    def widget_group(self):
        group = Adw.PreferencesGroup(
            title=_('Widget'),
            description=_('A borderless strip with only the words. Double-click or right-click it to '
                          'come back to the window; scroll over it to resize.'))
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
        group.add(self.slider(_('Backdrop opacity'), 'widget_opacity', 0, 100, 5))
        return group

    def sync_page(self):
        page = Adw.PreferencesPage()
        offsets = Adw.PreferencesGroup(
            title=_('Offset'), description=_('Positive values show lyrics later. Use the global offset for '
                                             'audio latency (Bluetooth ≈ +0.2 s). Keys: [ and ] nudge the current '
                                             'song, ( and ) the current player, { and } every song.'))
        offsets.add(self.spin(_('Global offset (seconds)'), 'global_offset', -3, 3, .05, 2,
                              _('Every song. + if the words come too early, − if too late')))
        offsets.add(self.player_offset_row())
        offsets.add(self.song_offset_row())
        page.add(offsets)

        check = Adw.PreferencesGroup(title=_('Speaker check'))
        sync_row = self.switch(_('Check sync with the speakers'), 'sync_check',
                               _('After play, seek or a new song, listens to the sound output for 4 s and '
                                 'matches it with the song file to correct players that report their '
                                 'position early or late. Kept in memory only.'))
        if not capture.available():
            sync_row.set_sensitive(False)
            sync_row.set_subtitle(NEEDS_CAPTURE)
        check.add(sync_row)
        page.add(check)

        players = Adw.PreferencesGroup(title=_('Player'), description=_('EchoType follows any MPRIS player.'))
        self.player_row = Adw.ComboRow(title=_('Follow'))
        self.player_names = []
        self.player_row.connect('notify::selected', self.player_selected)
        players.add(self.player_row)
        self.bind(self.refresh_players)()
        page.add(players)
        return page

    def timing_page(self):
        page = Adw.PreferencesPage()
        align = Adw.PreferencesGroup(
            title=_('Word alignment'),
            description=_('When only line timing exists, EchoType separates the vocals and aligns every word '
                          'on this computer, once per song (a few minutes the first time, at low priority). '
                          'Nothing is uploaded.'))
        self.pack_row = Adw.ActionRow(title=_('Alignment pack'))
        self.pack_button = Gtk.Button(label=_('Install'), valign=Gtk.Align.CENTER)
        self.pack_button.connect('clicked', self.install_pack)
        self.pack_row.add_suffix(self.pack_button)
        align.add(self.pack_row)
        english = Adw.ComboRow(title=_('English model'), model=Gtk.StringList.new(
            [_('Accurate · recommended'), _('Fast')]),
            subtitle=_('Accurate: 1.2 GB, more words on time. Fast: 0.36 GB, quicker without an NVIDIA card.'))
        self.bind(lambda: english.set_selected(1 if self.s['english_model'] == 'fast' else 0))()
        english.connect('notify::selected', lambda r, _: self.loading or self.s.set(
            'english_model', 'fast' if r.get_selected() == 1 else 'accurate'))
        align.add(english)
        align.add(self.switch(_('Align automatically'), 'auto_align',
                              _('Run on first play of a song with line-timed lyrics')))
        streams = self.switch(_('Align streamed songs'), 'capture_streams',
                              _('Records the system sound output while a streamed song (Spotify, browser) '
                                'plays, then aligns it. Other sounds playing at the time end up in the '
                                'recording; it stays on this computer and is deleted after alignment.'))
        if not capture.available():
            streams.set_sensitive(False)
            streams.set_subtitle(NEEDS_CAPTURE)
        align.add(streams)
        align.add(self.switch(
            _('Time my music folder in advance'), 'prealign',
            _('Songs not played yet are timed one at a time while EchoType is open, only on mains power. '
              'Looks up lyrics for them like when they are played.')))
        page.add(align)

        whisper = Adw.PreferencesGroup(
            title=_('Songs without lyrics'),
            description=_('Whisper can write lyrics for a song no source has, from its vocals. '
                          'Expect mistakes; fix them with the library (B).'))
        whisper.add(self.switch(_('Transcribe automatically'), 'transcribe_missing',
                                _('Only for songs with no lyrics anywhere. Press A to do it once.')))
        model = Adw.ComboRow(title=_('Transcription model'), model=Gtk.StringList.new(
            [_('Base · fastest'), _('Small · balanced'), _('Medium · best, slow')]),
            subtitle=_('Downloaded on first use (150 MB – 1.5 GB)'))
        self.bind(lambda: model.set_selected(
            WHISPER.index(self.s['whisper_model']) if self.s['whisper_model'] in WHISPER else 1))()
        model.connect('notify::selected', lambda r, _: self.loading or self.s.set(
            'whisper_model', WHISPER[r.get_selected()]))
        whisper.add(model)
        page.add(whisper)

        advanced = Adw.PreferencesGroup(title=_('Advanced'))
        expander = Adw.ExpanderRow(title=_('Models and graphics card'))
        self.gpu_row = Adw.SwitchRow(title=_('Use the NVIDIA graphics card'))
        self.bind(lambda: self.gpu_row.set_active(bool(self.s['use_gpu'])))()
        self.gpu_row.connect('notify::active', lambda r, _: self.loading or self.s.set('use_gpu', r.get_active()))
        self.gpu_button = Gtk.Button(label=_('Add'), valign=Gtk.Align.CENTER)
        self.gpu_button.connect('clicked', self.install_gpu)
        self.gpu_row.add_suffix(self.gpu_button)
        expander.add_row(self.gpu_row)
        expander.add_row(self.switch(
            _('Download language models when needed'), 'download_models',
            _('Non-English lyrics (Russian, Japanese, Korean, Greek, Arabic, …) need a '
              'model for that language, about 1.2 GB each, from Hugging Face.')))
        advanced.add(expander)
        page.add(advanced)
        self.update_pack_row()
        return page

    def lyrics_page(self):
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
        files = Adw.PreferencesGroup(title=_('Library'))
        library = Adw.ButtonRow(title=_('Browse lyrics library (B)'))
        library.connect('activated', lambda *_: (self.close_view(), self.main.open_panel('library')))
        files.add(library)
        folder = Adw.ButtonRow(title=_('Open lyrics library folder'))
        folder.connect('activated', lambda *_: Gtk.FileLauncher.new(
            Gio.File.new_for_path(str(store.library_dir()))).launch(self, None, None))
        files.add(folder)
        page.add(files)
        return page

    def sharing_page(self):
        page = Adw.PreferencesPage()
        page.add(self.overlay_group())
        page.add(self.discord_group())
        return page

    def overlay_group(self):
        group = Adw.PreferencesGroup(
            title=_('OBS overlay'),
            description=_('The words on a transparent background, as a page for an OBS browser source. '
                          'Only this computer can open it, and it gets no song titles.'))
        self.overlay_rows = []
        group.add(self.switch(_('Overlay for OBS'), 'overlay', after=self.overlay_toggled))
        self.overlay_address = Adw.ActionRow(subtitle_selectable=True, title_selectable=True)
        copy = Gtk.Button(icon_name='edit-copy-symbolic', valign=Gtk.Align.CENTER,
                          tooltip_text=_('Copy'), css_classes=['flat'])
        copy.connect('clicked', self.copy_overlay_address)
        preview = Gtk.Button(icon_name='web-browser-symbolic', valign=Gtk.Align.CENTER,
                             tooltip_text=_('Open in the browser'), css_classes=['flat'])
        preview.connect('clicked', lambda *_: Gtk.UriLauncher.new(
            overlay.address(int(self.s['overlay_port']))).launch(self, None, None))
        self.overlay_address.add_suffix(copy)
        self.overlay_address.add_suffix(preview)
        group.add(self.overlay_address)
        self.overlay_rows += [self.overlay_address,
                              self.choice(_('Position'), 'overlay_position',
                                          [('bottom', _('Bottom')), ('center', _('Centre')), ('top', _('Top'))]),
                              self.slider(_('Text height'), 'overlay_scale', 3, 60, 1,
                                          subtitle=_('% of the browser source height')),
                              self.switch(_('Shadow under the words'), 'overlay_shadow')]
        port = Adw.SpinRow.new_with_range(1024, 65535, 1)
        port.set_title(_('Port'))
        port.set_subtitle(_('Change it only if another program uses this one'))
        self.bind(lambda: port.set_value(self.s['overlay_port']))()
        port.connect('notify::value', self.overlay_port_changed)
        self.overlay_rows.append(port)
        for row in self.overlay_rows[1:]:
            group.add(row)
        self.bind(self.show_overlay_state)()
        return group

    def discord_group(self):
        group = Adw.PreferencesGroup(
            title=_('Discord status'),
            description=_('Shows the song you are listening to in your Discord profile, through the '
                          'Discord app on this computer. Song titles and artists go to Discord. '
                          'Needs an application ID: create an application named EchoType at '
                          'discord.com/developers/applications and paste its Application ID here.'))
        group.add(self.switch(_('Show in Discord status'), 'discord', after=lambda _on: self.main.apply_discord()))
        entry = Adw.EntryRow(title=_('Discord application ID'), input_purpose=Gtk.InputPurpose.DIGITS)
        self.bind(lambda: entry.get_text() == str(self.s['discord_app_id'] or '')
                  or entry.set_text(str(self.s['discord_app_id'] or '')))()

        def id_changed(row):
            if self.loading:
                return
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

    def general_page(self):
        page = Adw.PreferencesPage()
        general = Adw.PreferencesGroup(title=_('General'))
        codes = [''] + list(i18n.LANGUAGES)
        language = Adw.ComboRow(title=_('Language'), model=Gtk.StringList.new(
            [_('System (%s)') % i18n.LANGUAGES.get(i18n.system_language(), 'English')]
            + list(i18n.LANGUAGES.values())))
        self.bind(lambda: language.set_selected(
            codes.index(self.s['language']) if self.s['language'] in codes else 0))()

        def language_chosen(row, _p):
            code = codes[row.get_selected()]
            if not self.loading and code != self.s['language']:
                self.s.set('language', code)
                row.set_subtitle(_('Restart EchoType to use it'))
        language.connect('notify::selected', language_chosen)
        general.add(language)
        general.add(self.switch(
            _('Check for updates'), 'check_updates',
            _('Shows a note when a new version is out. Asks GitHub for the latest version number '
              'about once a day; Flatpak installs also use Flatpak\'s own update check.'),
            after=self.main.updates_toggled))
        general.add(self.switch(_('Keep listening stats'), 'keep_stats',
                                _('Kept only on this computer, never sent anywhere.')))
        stats = Adw.ButtonRow(title=_('Listening stats (I)'))
        stats.connect('activated', lambda *_: (self.close_view(), self.main.open_panel('stats')))
        general.add(stats)
        page.add(general)

        help_group = Adw.PreferencesGroup(title='EchoType ' + __version__)
        debug = Adw.ButtonRow(title=_('Copy debug info'))
        debug.connect('activated', lambda *_: self.main.copy_debug_info())
        help_group.add(debug)
        logs = Adw.ButtonRow(title=_('Open log folder'))
        logs.connect('activated', lambda *_: Gtk.FileLauncher.new(
            Gio.File.new_for_path(str(eclog.state_dir()))).launch(self, None, None))
        help_group.add(logs)
        reset = Adw.ButtonRow(title=_('Reset all settings'))
        reset.add_css_class('destructive-action')
        reset.connect('activated', self.confirm_reset)
        help_group.add(reset)
        page.add(help_group)
        return page

    # --- callbacks ------------------------------------------------------------------------
    def show_overlay_state(self):
        on = bool(self.s['overlay'])
        for row in self.overlay_rows:
            row.set_sensitive(on)
        self.overlay_address.set_title(overlay.address(int(self.s['overlay_port'])))
        if self.main.overlay_error:
            self.overlay_address.set_subtitle(_('Could not start: %s. Try another port.') % self.main.overlay_error)
        else:
            self.overlay_address.set_subtitle(_('In OBS: Sources → + → Browser, paste this address, '
                                                'width and height as your canvas'))

    def overlay_toggled(self, on):
        self.main.set_overlay(on)
        self.show_overlay_state()

    def overlay_port_changed(self, row, _param):
        if self.loading:
            return
        self.s.set('overlay_port', int(row.get_value()))
        if self.s['overlay']:
            self.main.set_overlay(True)
        self.show_overlay_state()

    def copy_overlay_address(self, button):
        self.get_clipboard().set(overlay.address(int(self.s['overlay_port'])))
        button.set_tooltip_text(_('Copied'))

    def refresh_players(self):
        if not hasattr(self, 'player_row'):
            return
        watcher = self.main.watcher
        players = list(watcher.players.values()) if watcher else []
        names = [''] + [p.name for p in players]
        labels = [_('Whichever is playing')] + [player_name(p.identity) for p in players]
        pinned = self.s['pinned_player']
        was = self.loading
        self.loading = True
        try:
            if names != self.player_names:
                self.player_names = names
                self.player_row.set_model(Gtk.StringList.new(labels))
            self.player_row.set_selected(names.index(pinned) if pinned in names else 0)
        finally:
            self.loading = was

    def player_selected(self, row, _):
        if self.loading or not self.player_names:
            return
        name = self.player_names[row.get_selected()]
        self.s.set('pinned_player', name)
        if self.main.watcher:
            self.main.watcher.pin(name)

    def update_pack_row(self, message=None):
        if not hasattr(self, 'pack_row'):
            return
        manager = self.main.aligner
        python = pack_python(self.s)
        if message:
            self.pack_row.set_subtitle(message)
        elif not python:
            self.pack_row.set_subtitle(_('Not installed · ~1.2 GB (PyTorch CPU, Demucs) and the English model'))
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
        if not hasattr(self, 'pack_row'):
            return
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

    def update_color_rows(self):
        if not hasattr(self, 'color_mode'):
            return
        mode = self.s['color_mode']
        self.color_style.set_visible(mode != 'manual')
        self.wallpaper_row.set_visible(mode == 'wallpaper')
        if mode == 'wallpaper':
            chosen = colors._path(self.s['wallpaper_image'])
            found = chosen or self.main.found_wallpaper  # found by the colour job, off the main thread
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
        dialog.open(self.get_root(), None, chosen)

    def set_wallpaper(self, path):
        self.s.set('wallpaper_image', path or '')
        self.update_color_rows()
        self.main.refresh_color(force=True)

    def size_chosen(self, row, _):
        size = SIZES[row.get_selected()][1]
        if size and not self.loading:
            self.main.apply_size(*size)

    def confirm_reset(self, *args):
        dialog = Adw.AlertDialog(heading=_('Reset all settings?'),
                                 body=_('Offsets for songs and players and the alignment pack are kept.'))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('reset', _('Reset'))
        dialog.set_response_appearance('reset', Adw.ResponseAppearance.DESTRUCTIVE)

        def answered(dialog, result):
            if dialog.choose_finish(result) == 'reset':
                self.main.reset_settings()
        dialog.choose(self, None, answered)
