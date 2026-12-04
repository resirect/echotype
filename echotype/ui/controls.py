"""Rows bound to one setting, shared by the quick panel and the settings window.

Each row remembers how to show its setting again, so a panel is built once and
kept: refresh() brings every row up to date (after a key such as K changed a
setting, or another song started), which costs far less than building it anew.
"""
import gi

gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from .. import colors  # noqa: E402
from ..i18n import _  # noqa: E402


# Fixed colours offered as swatches; any other is one step away (the picker).
PRESETS = (((192, 191, 188), _('Silver')), ((255, 255, 255), _('White')), ((255, 214, 10), _('Yellow')),
           ((98, 208, 255), _('Sky blue')), ((255, 120, 170), _('Pink')), ((143, 240, 164), _('Mint')))
MODE_ICONS = {'album': 'image-x-generic-symbolic', 'wallpaper': 'preferences-desktop-wallpaper-symbolic',
              'accent': 'preferences-color-symbolic'}
MODE_SHORT = {'album': _('Cover'), 'wallpaper': _('Wallpaper'), 'accent': _('Accent')}


def hex_color(color):
    return '#%02x%02x%02x' % tuple(color)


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

    def scale(self, key, low, high, step, unit='%', scale=100.0, rebuild=False):
        """A bare slider showing its value, for the quick panel."""
        bar = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
        bar.set_hexpand(True)
        bar.set_draw_value(True)
        bar.set_value_pos(Gtk.PositionType.RIGHT)
        bar.set_digits(0)
        bar.set_format_value_func(lambda _bar, value: '%d%s' % (round(value), unit))
        self.bind(lambda: bar.set_value(self.s[key] * scale))()
        bar.connect('value-changed', lambda b: self.changed(key, round(b.get_value()) / scale, rebuild))
        return bar

    def number(self, key, low, high, step, digits):
        """A compact − value + box."""
        box = Gtk.SpinButton.new_with_range(low, high, step)
        box.set_digits(digits)
        box.set_valign(Gtk.Align.CENTER)
        self.bind(lambda: box.set_value(self.s[key]))()
        box.connect('notify::value', lambda b, _: self.changed(key, b.get_value()))
        return box

    # --- offsets that belong to the current song or player ------------------------
    # Both work with a SpinRow (All settings) or a SpinButton (quick panel).
    def song_offset(self, widget):
        def sync():
            song = self.main.song
            widget.set_value(self.s['song_offsets'].get(song.key, 0.0) if song else 0.0)
            widget.set_sensitive(bool(song))

        def moved(w, _):
            song = self.main.song
            if self.loading or not song:
                return
            offsets = dict(self.s['song_offsets'])
            offsets[song.key] = round(w.get_value(), 2)
            if not offsets[song.key]:
                offsets.pop(song.key)
            self.changed('song_offsets', offsets)
        self.bind(sync)()
        widget.connect('notify::value', moved)
        return widget

    def player_offset(self, widget, named=None):
        """``named(name or None)`` is told which player the value belongs to."""
        from ..player import player_name

        def sync():
            player = self.main.player
            if named:
                named(player_name(player.identity) if player else None)
            widget.set_value(self.main.player_offset())
            widget.set_sensitive(bool(player))

        def moved(w, _):
            player = self.main.player
            if self.loading or not player:
                return
            offsets = dict(self.s['player_offsets'])
            offsets[player.identity] = round(w.get_value(), 2)
            if not offsets[player.identity]:
                offsets.pop(player.identity)
            self.changed('player_offsets', offsets)
        self.bind(sync)()
        widget.connect('notify::value', moved)
        return widget

    def song_offset_row(self):
        row = Adw.SpinRow.new_with_range(-10, 10, .1)
        row.set_title(_('This song (seconds)'))
        row.set_subtitle(_('Keys [ and ]; for songs that are off by their own amount'))
        row.set_digits(1)
        return self.song_offset(row)

    def player_offset_row(self):
        row = Adw.SpinRow.new_with_range(-3, 3, .05)
        row.set_digits(2)
        row.set_subtitle(_('Keys ( and ); for a player that is always early or late'))
        return self.player_offset(row, lambda name: row.set_title(
            _('This player: %s (seconds)') % name if name else _('This player (seconds)')))

    # --- caption style and colour (quick panel and Look page) -------------------------
    def style_tiles(self):
        """The two caption styles as tiles, each previewed in the caption colour."""
        tiles = Gtk.Box(homogeneous=True, spacing=8)
        self.tiles = {}
        group = None
        for value, label in (('words', _('A few big words')), ('line', _('Whole line, karaoke'))):
            tile = Gtk.ToggleButton(css_classes=['style-tile'], tooltip_text=_('Caption style (K)'))
            if group:
                tile.set_group(group)
            group = group or tile
            inside = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            preview = Gtk.Label(use_markup=True, css_classes=['tile-preview'], ellipsize=3)
            inside.append(preview)
            inside.append(Gtk.Label(label=label, css_classes=['caption'], wrap=True,
                                    justify=Gtk.Justification.CENTER))
            tile.set_child(inside)
            tile.connect('toggled', self.style_toggled, value)
            tiles.append(tile)
            self.tiles[value] = (tile, preview)
        self.bind(self.update_tiles)

        return tiles

    def style_toggled(self, tile, value):
        if not self.loading and tile.get_active():
            self.changed('caption_mode', value)

    def update_tiles(self):
        color = hex_color(self.main.caption_color())
        font = GLib.markup_escape_text(self.s['font'])
        words = GLib.markup_escape_text(_('BIG WORDS'))
        line = _('whole line')
        sung = max(1, len(line) * 3 // 5)
        markup = {
            'words': '<span font_family="%s" size="x-large" foreground="%s">%s</span>' % (font, color, words),
            'line': '<span font_family="%s" size="large"><span foreground="%s">%s</span>'
                    '<span foreground="%s" alpha="40%%">%s</span></span>' % (
                        font, color, GLib.markup_escape_text(line[:sung]), color,
                        GLib.markup_escape_text(line[sung:])),
        }
        for value, (tile, preview) in self.tiles.items():
            preview.set_markup(markup[value])
            tile.set_active(self.s['caption_mode'] == value)

    def colour_picker(self):
        """Colour swatches, a picker, and the colours EchoType can follow."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        row = Gtk.Box(spacing=6, halign=Gtk.Align.START)
        self.swatches = []

        def swatch(kind, value, tip, child):
            button = Gtk.Button(css_classes=['swatch'], tooltip_text=tip, valign=Gtk.Align.CENTER, child=child)
            button.update_property([Gtk.AccessibleProperty.LABEL], [tip])
            button.connect('clicked', lambda *_: self.choose_colour(kind, value))
            row.append(button)
            self.swatches.append((button, kind, value))
        for color, name in PRESETS:
            dot = Gtk.DrawingArea(content_width=22, content_height=22)
            dot.set_draw_func(self.draw_dot, color)
            swatch('preset', color, name, dot)
        swatch('custom', None, _('Pick a colour'), Gtk.Image(icon_name='color-select-symbolic'))
        box.append(row)
        follow = Gtk.Box(homogeneous=True, css_classes=['linked'])
        for mode, tip in zip(colors.MODES, colors.MODE_LABELS):
            if mode in MODE_ICONS:
                button = Gtk.Button(css_classes=['follow'], tooltip_text=tip,
                                    child=Adw.ButtonContent(icon_name=MODE_ICONS[mode], label=MODE_SHORT[mode],
                                                            can_shrink=True))
                button.connect('clicked', lambda _b, m=mode: self.choose_colour('mode', m))
                follow.append(button)
                self.swatches.append((button, 'mode', mode))
        box.append(follow)
        self.note = Gtk.Label(xalign=0, wrap=True, css_classes=['caption', 'dim-label'])
        box.append(self.note)
        self.bind(self.update_colour)
        return box

    @staticmethod
    def draw_dot(_area, cr, width, height, color):
        cr.set_source_rgb(*(c / 255 for c in color))
        cr.arc(width / 2, height / 2, min(width, height) / 2, 0, 6.2832)
        cr.fill()

    def update_colour(self):
        mode = self.s['color_mode']
        color = tuple(self.s['color'])
        presets = [value for value, _ in PRESETS]
        for button, kind, value in self.swatches:
            on = ((kind == 'preset' and mode == 'manual' and value == color)
                  or (kind == 'custom' and mode == 'manual' and color not in presets)
                  or (kind == 'mode' and mode == value))
            if on:
                button.add_css_class('selected')
            else:
                button.remove_css_class('selected')
        note = getattr(self.main, 'color_note', '') if mode != 'manual' else ''
        if mode != 'manual':
            note = colors.MODE_LABELS[colors.MODES.index(mode)] + (' · ' + note if note else '')
        self.note.set_label(note)
        self.note.set_visible(bool(note))

    def choose_colour(self, kind, value):
        if kind == 'custom':
            dialog = Gtk.ColorDialog(with_alpha=False)
            dialog.choose_rgba(self.get_root(), rgba(self.s['color']), None, self.picked)
            return
        if kind == 'preset':
            self.s.set('color', list(value))
            self.s.set('color_mode', 'manual')
        else:
            self.s.set('color_mode', value)
        self.main.refresh_color(force=True)
        self.main.update(immediate=True)
        self.main.area.queue_draw()

    def picked(self, dialog, result):
        try:
            color = dialog.choose_rgba_finish(result)
        except GLib.Error:  # cancelled
            return
        self.choose_colour('preset', tuple(round(v * 255) for v in (color.red, color.green, color.blue)))

    @staticmethod
    def widget_row(title, widget):
        """A boxed-list row holding any widget; the title makes it searchable."""
        row = Adw.PreferencesRow(title=title, activatable=False, focusable=False)
        box = Gtk.Box(margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        widget.set_hexpand(True)
        box.append(widget)
        row.set_child(box)
        return row
