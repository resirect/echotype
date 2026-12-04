"""Quick settings (press Tab): the few things changed while watching the
captions, plus the current song's actions. It slides over the window, so every
change shows live; everything else is in All settings (preferences.py).

Built once and kept: opening it again only brings the values up to date.
"""
import gi

gi.require_version('Adw', '1')
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from .. import colors, store  # noqa: E402
from ..i18n import _  # noqa: E402
from .controls import Controls  # noqa: E402


class QuickPanel(Adw.Bin, Controls):
    def __init__(self, main):
        super().__init__()
        self.init_controls(main)
        self.add_css_class('echotype-settings')
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.set_title_widget(Adw.WindowTitle(title=_('Quick settings')))
        done = Gtk.Button(icon_name='window-close-symbolic', tooltip_text=_('Close (Tab or Esc)'),
                          css_classes=['flat'])
        done.connect('clicked', lambda *_: self.main.close_panel())
        header.pack_end(done)
        view.add_top_bar(header)

        page = Adw.PreferencesPage()
        page.add(self.captions_group())
        page.add(self.sync_group())
        page.add(self.song_group())
        view.set_content(page)

        bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=8, margin_bottom=12,
                         margin_start=12, margin_end=12)
        more = Gtk.Button(label=_('All settings'), css_classes=['pill', 'suggested-action'],
                          halign=Gtk.Align.CENTER)
        more.connect('clicked', lambda *_: self.main.open_settings_window())
        bottom.append(more)
        view.add_bottom_bar(bottom)
        self.set_child(view)
        self.refresh()

    # --- groups ---------------------------------------------------------------------
    def captions_group(self):
        group = Adw.PreferencesGroup(title=_('Captions'))
        group.add(self.choice(_('Caption style (K)'), 'caption_mode', [
            ('words', _('A few big words')), ('line', _('Whole line, karaoke'))]))
        group.add(self.slider(_('Text height'), 'text_scale', 10, 60, 1))
        group.add(self.choice(_('Second line (Y)'), 'second_line', [
            ('off', _('Off')), ('translation', _('Translation')), ('romanized', _('Romanized'))]))
        self.color_mode = Adw.ComboRow(title=_('Colour from'),
                                       model=Gtk.StringList.new(list(colors.MODE_LABELS)))
        self.bind(lambda: self.color_mode.set_selected(
            colors.MODES.index(self.s['color_mode']) if self.s['color_mode'] in colors.MODES else 0))()
        self.color_mode.connect('notify::selected', self.color_mode_changed)
        group.add(self.color_mode)
        self.color_row = Adw.ActionRow(title=_('Text colour'))
        self.color_row.add_suffix(self.color_button())
        group.add(self.color_row)
        group.add(self.slider(_('Background opacity'), 'opacity', 0, 100, 2))
        self.bind(self.update_color_rows)
        return group

    def sync_group(self):
        group = Adw.PreferencesGroup(title=_('Sync'),
                                     description=_('+ shows the words later, − earlier.'))
        group.add(self.spin(_('Every song (seconds)'), 'global_offset', -3, 3, .05, 2,
                            _('Keys { and }; for sound that reaches you late, such as Bluetooth')))
        group.add(self.player_offset_row())
        group.add(self.song_offset_row())
        return group

    def song_group(self):
        group = Adw.PreferencesGroup(title=_('This song'))
        self.now = Adw.ActionRow(title='', subtitle='')
        self.now.set_subtitle_lines(2)
        group.add(self.now)
        box = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6,
                          max_children_per_line=3, homogeneous=True, margin_top=10)
        self.song_buttons = []

        def action(label, callback, needs_lyrics=False, needs_song=True):
            button = Gtk.Button(label=label, css_classes=['pill', 'small-pill'])
            button.connect('clicked', lambda *_: callback())
            box.append(button)
            if needs_song:
                self.song_buttons.append((button, needs_lyrics))
        main = self.main
        action(_('Align now (A)'), lambda: main.song and main.maybe_align(main.song, force=True), True)
        action(_('Fix timing (E)'), lambda: main.song and main.song.text and main.toggle_fix(), True)
        action(_('Load lyrics (L)'), main.choose_lyrics_file)
        action(_('Paste lyrics (Ctrl+V)'), main.paste_lyrics)
        action(_('Export (X)'), main.export_lyrics, True)
        action(_('Undo lyrics change'), self.undo)
        action(_('Library (B)'), main.toggle_library, needs_song=False)
        action(_('Stats (I)'), lambda: main.toggle_panel('stats'), needs_song=False)
        group.add(box)
        self.bind(self.update_song)
        return group

    # --- updates ----------------------------------------------------------------------
    def update_song(self):
        song = self.main.song
        self.now.set_title(GLib.markup_escape_text(store.song_label(song.metadata)) if song
                           else _('Nothing is playing'))
        self.now.set_subtitle(GLib.markup_escape_text(song.status) if song else '')
        for button, needs_lyrics in self.song_buttons:
            button.set_sensitive(bool(song and (song.text or not needs_lyrics)))

    def color_mode_changed(self, row, _):
        if self.loading:
            return
        self.s.set('color_mode', colors.MODES[row.get_selected()])
        self.update_color_rows()
        self.main.refresh_color(force=True)
        self.main.area.queue_draw()

    def update_color_rows(self):
        mode = self.s['color_mode']
        note = getattr(self.main, 'color_note', '') if mode != 'manual' else ''
        self.color_mode.set_subtitle(GLib.markup_escape_text(note))
        self.color_row.set_visible(mode == 'manual')

    def undo(self):
        song = self.main.song
        if song:
            text = store.undo_library(song.metadata)
            if text:
                self.main.use_lyrics(song, text, 'previous version')
            else:
                self.main.flash(_('Nothing to undo for this song'))
