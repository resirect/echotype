"""Quick settings (press Tab): the few things changed while watching the
captions, plus the current song's actions. It slides in beside the captions,
so every change shows live; everything else is in All settings
(preferences.py).

Built once and kept: opening it again only brings the values up to date.
"""
import threading

import gi

gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from .. import colors, store  # noqa: E402
from ..i18n import _  # noqa: E402
from .controls import Controls  # noqa: E402

def heading(text):
    return Gtk.Label(label=text, xalign=0, css_classes=['heading'])


def caption(text, **kwargs):
    return Gtk.Label(label=text, xalign=0, css_classes=['caption', 'dim-label'], **kwargs)


class QuickPanel(Adw.Bin, Controls):
    def __init__(self, main):
        super().__init__()
        self.init_controls(main)
        self.add_css_class('echotype-settings')
        self.cover_key = None
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.set_title_widget(Adw.WindowTitle(title=_('Quick settings')))
        done = Gtk.Button(icon_name='window-close-symbolic', tooltip_text=_('Close (Tab or Esc)'),
                          css_classes=['flat'])
        done.connect('clicked', lambda *_: self.main.close_panel())
        header.pack_end(done)
        view.add_top_bar(header)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20, margin_top=6, margin_bottom=12,
                       margin_start=14, margin_end=14)
        body.append(self.song_card())
        body.append(self.style_section())
        colour = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        colour.append(heading(_('Colour')))
        colour.append(self.colour_picker())
        body.append(colour)
        body.append(self.sync_section())
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True,
                                      child=body)
        view.set_content(scroller)

        more = Gtk.Button(css_classes=['flat', 'all-settings'], halign=Gtk.Align.CENTER,
                          margin_top=4, margin_bottom=8)
        label = Gtk.Box(spacing=6)
        label.append(Gtk.Label(label=_('All settings')))
        label.append(Gtk.Image(icon_name='go-next-symbolic'))
        more.set_child(label)
        more.connect('clicked', lambda *_: self.main.open_settings_window())
        view.add_bottom_bar(more)
        self.set_child(view)
        self.refresh()

    # --- the song ---------------------------------------------------------------
    def song_card(self):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, css_classes=['card', 'song-card'])
        top = Gtk.Box(spacing=12)
        self.cover = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        self.cover_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.cover_stack.add_named(Gtk.Image(icon_name='audio-x-generic-symbolic', pixel_size=26,
                                             css_classes=['dim-label']), 'none')
        self.cover_stack.add_named(self.cover, 'art')
        frame = Adw.Bin(child=self.cover_stack, css_classes=['cover'], valign=Gtk.Align.START)
        frame.set_size_request(60, 60)
        frame.set_overflow(Gtk.Overflow.HIDDEN)
        top.append(frame)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER, hexpand=True)
        self.title = Gtk.Label(xalign=0, ellipsize=3, css_classes=['heading'])  # 3 = Pango END
        self.artist = Gtk.Label(xalign=0, ellipsize=3)
        self.status = caption('', wrap=True, lines=2, ellipsize=3)
        for label in (self.title, self.artist, self.status):
            text.append(label)
        top.append(text)
        card.append(top)

        buttons = Gtk.Box(homogeneous=True, spacing=2)
        self.song_buttons = []
        main = self.main

        def action(icon, tip, callback, needs_lyrics=False, needs_song=True):
            button = Gtk.Button(icon_name=icon, tooltip_text=tip, css_classes=['flat', 'circular'])
            button.update_property([Gtk.AccessibleProperty.LABEL], [tip])
            button.connect('clicked', lambda *_: callback())
            buttons.append(button)
            if needs_song:
                self.song_buttons.append((button, needs_lyrics))
        action('preferences-system-time-symbolic', _('Align now (A)'),
               lambda: main.song and main.maybe_align(main.song, force=True), True)
        action('document-edit-symbolic', _('Fix timing (E)'),
               lambda: main.song and main.song.text and main.toggle_fix(), True)
        action('document-open-symbolic', _('Load lyrics (L)'), main.choose_lyrics_file)
        action('edit-paste-symbolic', _('Paste lyrics (Ctrl+V)'), main.paste_lyrics)
        action('document-save-symbolic', _('Export (X)'), main.export_lyrics, True)
        action('edit-undo-symbolic', _('Undo lyrics change'), self.undo)
        action('view-list-bullet-symbolic', _('Library (B)'), main.toggle_library, needs_song=False)
        action('x-office-spreadsheet-symbolic', _('Stats (I)'), lambda: main.toggle_panel('stats'),
               needs_song=False)
        card.append(buttons)
        self.bind(self.update_song)
        return card

    def update_song(self):
        song = self.main.song
        metadata = song.metadata if song else {}
        self.title.set_label(str(metadata.get('xesam:title') or '') if song else _('Nothing is playing'))
        self.artist.set_label(store.artist_text(metadata) if song else '')
        self.artist.set_visible(bool(self.artist.get_label()))
        self.status.set_label(song.status if song else '')
        self.status.set_visible(bool(song and song.status))
        for button, needs_lyrics in self.song_buttons:
            button.set_sensitive(bool(song and (song.text or not needs_lyrics)))
        key = song.key if song else None
        if key != self.cover_key:
            self.cover_key = key
            self.cover_stack.set_visible_child_name('none')
            if song:
                # Covers on the web are fetched only when they already colour the captions.
                download = self.s['color_mode'] == 'album'
                threading.Thread(target=self.load_cover, args=(key, metadata, download), daemon=True).start()

    def load_cover(self, key, metadata, download):
        texture = None
        try:
            path = colors.album_art(metadata, store.cache_dir() / 'art', download)
            if path:
                texture = Gdk.Texture.new_from_filename(str(path))
        except (GLib.Error, OSError, ValueError):
            texture = None
        GLib.idle_add(self.show_cover, key, texture)

    def show_cover(self, key, texture):
        if key == self.cover_key and texture:
            self.cover.set_paintable(texture)
            self.cover_stack.set_visible_child_name('art')
        return False

    # --- caption style --------------------------------------------------------------
    def style_section(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.append(heading(_('Captions')))
        box.append(self.style_tiles())

        grid = Gtk.Grid(column_spacing=12, row_spacing=4, margin_top=4)
        rows = ((_('Text height'), self.scale('text_scale', 10, 60, 1)),
                (_('Background'), self.scale('opacity', 0, 100, 2)))
        for i, (label, widget) in enumerate(rows):
            grid.attach(Gtk.Label(label=label, xalign=0), 0, i, 1, 1)
            grid.attach(widget, 1, i, 1, 1)
        lines = (('off', _('Off')), ('translation', _('Translation')), ('romanized', _('Romanized')))
        second = Gtk.DropDown.new_from_strings([label for _, label in lines])
        second.set_halign(Gtk.Align.END)
        values = [value for value, _ in lines]
        self.bind(lambda: second.set_selected(
            values.index(self.s['second_line']) if self.s['second_line'] in values else 0))()
        second.connect('notify::selected', lambda d, _: self.changed('second_line', values[d.get_selected()]))
        grid.attach(Gtk.Label(label=_('Second line (Y)'), xalign=0), 0, 2, 1, 1)
        grid.attach(second, 1, 2, 1, 1)
        box.append(grid)
        return box

    # --- sync ---------------------------------------------------------------------------
    def sync_section(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(heading(_('Sync')))
        box.append(caption(_('Seconds. + shows the words later, − earlier.'), wrap=True))
        grid = Gtk.Grid(column_spacing=12, row_spacing=6, margin_top=4)
        every = self.number('global_offset', -3, 3, .05, 2)
        every.set_tooltip_text(_('Keys { and }; for sound that reaches you late, such as Bluetooth'))
        player_label = Gtk.Label(xalign=0, ellipsize=3, hexpand=True)
        player = Gtk.SpinButton.new_with_range(-3, 3, .05)
        player.set_digits(2)
        player.set_tooltip_text(_('Keys ( and ); for a player that is always early or late'))
        self.player_offset(player, lambda name: player_label.set_label(name or _('Player')))
        song = Gtk.SpinButton.new_with_range(-10, 10, .1)
        song.set_digits(1)
        song.set_tooltip_text(_('Keys [ and ]; for songs that are off by their own amount'))
        self.song_offset(song)
        for i, (label, widget) in enumerate(((Gtk.Label(label=_('Every song'), xalign=0, hexpand=True), every),
                                             (player_label, player),
                                             (Gtk.Label(label=_('This song'), xalign=0, hexpand=True), song))):
            grid.attach(label, 0, i, 1, 1)
            grid.attach(widget, 1, i, 1, 1)
        box.append(grid)
        return box

    def undo(self):
        song = self.main.song
        if song:
            text = store.undo_library(song.metadata)
            if text:
                self.main.use_lyrics(song, text, 'previous version')
            else:
                self.main.flash(_('Nothing to undo for this song'))
