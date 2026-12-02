"""Fix timing for the current song (press E); a panel in the main window.

Lines the aligner could not confirm are marked. Select a line, play the
song and press T the moment its first word starts: the line (with its word
stamps) moves there and the next line is selected. "Re-align tapped lines"
then runs the aligner on just those lines, anchored at your taps, so the
words inside them are measured rather than shifted.
"""
import gi

gi.require_version('Adw', '1')
from gi.repository import Adw, Gtk, Pango  # noqa: E402

from .. import lrc, store  # noqa: E402
from . import render  # noqa: E402
from ..i18n import _  # noqa: E402

MARKS = {'aligned': ('✓', _('Word timing measured')), 'flagged': ('!', _('Not confirmed: please tap')),
         'line': ('·', _('Line timing only')), 'tapped': ('✎', _('Tapped by you'))}


class FixPanel(Adw.Bin):
    def __init__(self, main, song):
        super().__init__()
        self.add_css_class('echotype-settings')
        self.main, self.song = main, song
        self.tapped = set()
        self.current = None
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.set_title_widget(Adw.WindowTitle(title=_('Fix timing'), subtitle=store.song_label(song.metadata)))
        undo = Gtk.Button(icon_name='edit-undo-symbolic', tooltip_text=_('Undo last change'))
        undo.connect('clicked', self.on_undo)
        header.pack_start(undo)
        done = Gtk.Button(icon_name='window-close-symbolic', tooltip_text=_('Close (E or Esc)'))
        done.connect('clicked', lambda *_: self.main.close_panel())
        header.pack_end(done)
        view.add_top_bar(header)
        bottom = Gtk.Box(spacing=6, margin_start=12, margin_end=12, margin_top=6, margin_bottom=8)
        earlier = Gtk.Button(label=_('−0.1 s'), tooltip_text=_('Move the selected line earlier'))
        later = Gtk.Button(label=_('+0.1 s'), tooltip_text=_('Move the selected line later'))
        earlier.connect('clicked', lambda *_: self.nudge(-.1))
        later.connect('clicked', lambda *_: self.nudge(.1))
        self.realign = Gtk.Button(label=_('Re-align tapped'), sensitive=False, hexpand=True,
                                  halign=Gtk.Align.END, tooltip_text=_('Measure the words inside the lines you tapped'))
        self.realign.add_css_class('suggested-action')
        self.realign.connect('clicked', self.on_realign)
        for button in (earlier, later, self.realign):
            bottom.append(button)
        view.add_bottom_bar(bottom)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        hint = Gtk.Label(wrap=True, xalign=0, margin_start=14, margin_end=14, margin_top=8, margin_bottom=8,
                         label=_('Select a line, play, and press T when it starts. '
                               'Double-click a line to hear it.'))
        hint.add_css_class('dim-label')
        box.append(hint)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.list.add_css_class('boxed-list')
        self.list.set_margin_start(12)
        self.list.set_margin_end(12)
        self.list.set_margin_bottom(12)
        self.list.connect('row-activated', self.on_activated)
        scroller = Gtk.ScrolledWindow(vexpand=True, child=self.list)
        self.scroller = scroller
        box.append(scroller)
        self.status = Gtk.Label(xalign=0, margin_start=14, margin_end=14, margin_top=6, margin_bottom=8,
                                ellipsize=Pango.EllipsizeMode.END)
        self.status.add_css_class('dim-label')
        box.append(self.status)
        view.set_content(box)
        self.set_child(view)
        self.reload()

    # --- content ------------------------------------------------------------
    def reload(self, keep=None):
        text = self.song.text or ''
        self.rows = lrc.body_lines(text)
        flags = {round(t, 2) for t in lrc.flagged(text)}
        selected = keep if keep is not None else self.selected()
        self.list.remove_all()
        self.labels = []
        for index, (start, body, words) in enumerate(self.rows):
            if index in self.tapped:
                mark = 'tapped'
            elif round(start, 2) in flags or (words and round(words[0][0], 2) in flags):
                mark = 'flagged'
            else:
                mark = 'aligned' if words else 'line'
            row = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=10, margin_end=10)
            sign = Gtk.Label(label=MARKS[mark][0], tooltip_text=MARKS[mark][1], width_chars=2)
            if mark == 'flagged':
                sign.add_css_class('warning')
            elif mark == 'tapped':
                sign.add_css_class('accent')
            stamp = Gtk.Label(label=render.fmt(start) + '.%d' % int(start * 10 % 10), width_chars=7, xalign=0)
            stamp.add_css_class('numeric')
            stamp.add_css_class('dim-label')
            words_label = Gtk.Label(label=body, xalign=0, hexpand=True, wrap=True,
                                    wrap_mode=Pango.WrapMode.WORD_CHAR)
            row.append(sign)
            row.append(stamp)
            row.append(words_label)
            self.list.append(row)
            self.labels.append(words_label)
        flagged = sum(1 for i, r in enumerate(self.rows)
                      if round(r[0], 2) in flags and i not in self.tapped)
        audio = self.main.align_audio(self.song)
        self.realign.set_sensitive(bool(self.tapped and audio and self.main.aligner.available()))
        self.status.set_label(_('%d lines · %d to check · %d tapped%s') % (
            len(self.rows), flagged, len(self.tapped),
            '' if audio else _(' · re-align needs the audio')))
        if selected is not None and selected < len(self.rows):
            self.select(selected)
        elif self.rows:
            first = next((i for i, r in enumerate(self.rows) if round(r[0], 2) in flags), 0)
            self.select(first)
        self.current = None

    def selected(self):
        row = self.list.get_selected_row()
        return row.get_index() if row else None

    def select(self, index):
        row = self.list.get_row_at_index(index)
        if row:
            self.list.select_row(row)
            row.grab_focus()

    def follow(self, position):
        """Highlight the line being sung (called from the main window tick)."""
        current = None
        for index, (start, _text, _words) in enumerate(self.rows):
            if start <= position:
                current = index
        if current == self.current:
            return
        for index in (self.current, current):
            if index is not None and index < len(self.labels):
                label = self.labels[index]
                if index == current:
                    label.add_css_class('heading')
                else:
                    label.remove_css_class('heading')
        self.current = current

    # --- actions -----------------------------------------------------------------
    def write(self, text, keep):
        song = self.song
        if not self.main.demo:  # the demo never touches the real library
            store.save_library(song.metadata, text)
        self.main.use_lyrics(song, text, song.source or 'library', align=False)
        self.reload(keep)

    def tap(self, position):
        index = self.selected()
        if index is None or not self.song.text:
            return
        text = lrc.move_lines(self.song.text, {index: round(max(0.0, position), 3)})
        self.tapped.add(index)
        self.write(text, min(index + 1, len(self.rows) - 1))

    def nudge(self, seconds):
        index = self.selected()
        if index is None or not self.song.text:
            return
        start = self.rows[index][0]
        self.tapped.add(index)
        self.write(lrc.move_lines(self.song.text, {index: round(start + seconds, 3)}), index)

    def on_activated(self, listbox, row):
        start = self.rows[row.get_index()][0]
        if self.main.watcher:
            self.main.watcher.seek_to(max(0.0, start + self.main.offset() - 3))

    def on_realign(self, *args):
        audio = self.main.align_audio(self.song)
        if not audio or not self.tapped:
            return
        if self.main.aligner.submit(self.song.key, audio, self.song.text, self.song.metadata,
                                    only=set(self.tapped)):
            self.main.align_status = _('aligning %d tapped lines…') % len(self.tapped)
            self.tapped.clear()
            self.realign.set_sensitive(False)

    def on_undo(self, *args):
        text = store.undo_library(self.song.metadata)
        if text:
            self.tapped.clear()
            self.main.use_lyrics(self.song, text, 'previous version', align=False)
            self.reload()
