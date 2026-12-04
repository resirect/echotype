"""Rows bound to one setting, shared by the quick panel and the settings window.

Each row remembers how to show its setting again, so a panel is built once and
kept: refresh() brings every row up to date (after a key such as K changed a
setting, or another song started), which costs far less than building it anew.
"""
import gi

gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from ..i18n import _  # noqa: E402


def rgba(color):
    value = Gdk.RGBA()
    value.red, value.green, value.blue, value.alpha = (*(c / 255 for c in color), 1.0)
    return value


class Controls:
    def init_controls(self, main):
        self.main = main
        self.s = main.settings
        self.syncs = []
        self.loading = False  # True while refresh() sets rows: their handlers do nothing

    # --- keeping rows up to date ------------------------------------------------
    def bind(self, sync):
        self.syncs.append(sync)
        return sync

    def refresh(self):
        self.loading = True
        try:
            for sync in self.syncs:
                sync()
        finally:
            self.loading = False

    def changed(self, key, value, rebuild=False):
        if self.loading:
            return
        self.s.set(key, value)
        if rebuild:
            self.main.rebuild()
        self.main.update(immediate=True)
        self.main.area.queue_draw()

    # --- rows ---------------------------------------------------------------------
    def spin(self, title, key, low, high, step, digits, subtitle='', rebuild=False, scale=1.0):
        row = Adw.SpinRow.new_with_range(low, high, step)
        row.set_title(title)
        if subtitle:
            row.set_subtitle(subtitle)
        row.set_digits(digits)
        self.bind(lambda: row.set_value(self.s[key] * scale))()
        row.connect('notify::value', lambda r, _: self.changed(key, r.get_value() / scale, rebuild))
        return row

    def slider(self, title, key, low, high, step, unit='%', scale=100.0, subtitle='', rebuild=False):
        """A row with a slider: quicker than a number box for looks."""
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        bar = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
        bar.set_size_request(210, -1)  # the same length in every row
        bar.set_valign(Gtk.Align.CENTER)
        bar.set_draw_value(True)
        bar.set_value_pos(Gtk.PositionType.RIGHT)
        bar.set_digits(0)
        bar.set_format_value_func(lambda _bar, value: '%d%s' % (round(value), unit))
        self.bind(lambda: bar.set_value(self.s[key] * scale))()
        bar.connect('value-changed', lambda b: self.changed(key, round(b.get_value()) / scale, rebuild))
        row.add_suffix(bar)
        row.bar = bar
        return row

    def switch(self, title, key, subtitle='', rebuild=False, after=None):
        row = Adw.SwitchRow(title=title, subtitle=subtitle)
        self.bind(lambda: row.set_active(bool(self.s[key])))()

        def toggled(r, _):
            if self.loading:
                return
            self.changed(key, r.get_active(), rebuild)
            if after:
                after(r.get_active())
        row.connect('notify::active', toggled)
        return row

    def choice(self, title, key, options, subtitle='', after=None):
        values = [value for value, _ in options]
        row = Adw.ComboRow(title=title, subtitle=subtitle,
                           model=Gtk.StringList.new([label for _, label in options]))
        self.bind(lambda: row.set_selected(values.index(self.s[key]) if self.s[key] in values else 0))()

        def chosen(r, _):
            if self.loading:
                return
            self.changed(key, values[r.get_selected()])
            if after:
                after(values[r.get_selected()])
        row.connect('notify::selected', chosen)
        return row

    def color_button(self):
        """The fixed text colour."""
        button = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False), valign=Gtk.Align.CENTER)
        self.bind(lambda: button.set_rgba(rgba(self.s['color'])))()
        button.connect('notify::rgba', lambda b, _: self.changed(
            'color', [round(v * 255) for v in (b.get_rgba().red, b.get_rgba().green, b.get_rgba().blue)]))
        return button

    # --- offsets that belong to the current song or player ------------------------
    def song_offset_row(self):
        row = Adw.SpinRow.new_with_range(-10, 10, .1)
        row.set_title(_('This song (seconds)'))
        row.set_subtitle(_('Keys [ and ]; for songs that are off by their own amount'))
        row.set_digits(1)

        def sync():
            song = self.main.song
            row.set_value(self.s['song_offsets'].get(song.key, 0.0) if song else 0.0)
            row.set_sensitive(bool(song))

        def moved(r, _):
            song = self.main.song
            if self.loading or not song:
                return
            offsets = dict(self.s['song_offsets'])
            offsets[song.key] = round(r.get_value(), 2)
            if not offsets[song.key]:
                offsets.pop(song.key)
            self.changed('song_offsets', offsets)
        self.bind(sync)()
        row.connect('notify::value', moved)
        return row

    def player_offset_row(self):
        from ..player import player_name
        row = Adw.SpinRow.new_with_range(-3, 3, .05)
        row.set_digits(2)
        row.set_subtitle(_('Keys ( and ); for a player that is always early or late'))

        def sync():
            player = self.main.player
            row.set_title(_('This player: %s (seconds)') % player_name(player.identity) if player
                          else _('This player (seconds)'))
            row.set_value(self.main.player_offset())
            row.set_sensitive(bool(player))

        def moved(r, _):
            player = self.main.player
            if self.loading or not player:
                return
            offsets = dict(self.s['player_offsets'])
            offsets[player.identity] = round(r.get_value(), 2)
            if not offsets[player.identity]:
                offsets.pop(player.identity)
            self.changed('player_offsets', offsets)
        self.bind(sync)()
        row.connect('notify::value', moved)
        return row
