"""Lyrics library (press B), a panel in the main window: search, open, delete."""
import gi

gi.require_version('Adw', '1')
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from .. import lrc, store  # noqa: E402
from ..i18n import _  # noqa: E402


def describe(path):
    """(title, subtitle, search text) for one library file."""
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return path.parent.name, 'unreadable', path.parent.name.lower()
    info = lrc.tags(text)
    kind = {'word': _('word timing'), 'mixed': _('mixed timing'), 'line': _('line timing'),
            'none': 'untimed'}[lrc.timing_kind(text)]
    parts = [kind]
    if info.get('x-echotype-timing'):
        parts.append(info['x-echotype-timing'])
    flagged = len(lrc.flagged(text))
    if flagged:
        parts.append(_('%d to check') % flagged)
    if info.get('x-echotype-transcribed'):
        parts.append('transcribed')
    if info.get('x-echotype-language'):
        parts.append(info['x-echotype-language'])
    source = info.get('x-echotype-source')
    if source:
        parts.append(source)
    title = path.parent.name
    return title, ' · '.join(parts), (title + ' ' + ' '.join(parts)).lower()


class LibraryPanel(Adw.Bin):
    def __init__(self, main):
        super().__init__()
        self.add_css_class('echotype-settings')
        self.main = main
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.set_title_widget(Adw.WindowTitle(title=_('Lyrics library')))
        done = Gtk.Button(icon_name='window-close-symbolic', tooltip_text=_('Close (B or Esc)'))
        done.connect('clicked', lambda *_: self.main.close_panel())
        header.pack_end(done)
        folder = Gtk.Button(icon_name='folder-open-symbolic', tooltip_text=_('Open the library folder'))
        folder.connect('clicked', lambda *_: self.launch(store.library_dir()))
        header.pack_start(folder)
        refresh = Gtk.Button(icon_name='view-refresh-symbolic', tooltip_text=_('Reload'))
        refresh.connect('clicked', lambda *_: self.reload())
        header.pack_start(refresh)
        view.add_top_bar(header)
        self.search = Gtk.SearchEntry(placeholder_text=_('Search songs, sources, "to check"…'),
                                      margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)
        self.search.connect('search-changed', lambda *_: self.list.invalidate_filter())
        view.add_top_bar(self.search)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class('boxed-list')
        for side in ('start', 'end', 'bottom'):
            getattr(self.list, 'set_margin_' + side)(12)
        self.list.set_filter_func(self.matches)
        self.empty = Adw.StatusPage(icon_name='audio-x-generic-symbolic', title=_('No saved lyrics yet'),
                                    description=_('Lyrics are saved here the first time a song plays.'))
        self.stack = Gtk.Stack()
        self.stack.add_named(Gtk.ScrolledWindow(child=self.list, vexpand=True), 'list')
        self.stack.add_named(self.empty, 'empty')
        view.set_content(self.stack)
        self.set_child(view)
        self.reload()

    def reload(self):
        self.list.remove_all()
        entries = store.library_entries()
        current = store.locate_library(self.main.song.metadata) if self.main.song else None
        for path in entries:
            title, subtitle, search = describe(path)
            row = Adw.ActionRow(title=GLib.markup_escape_text(title), subtitle=GLib.markup_escape_text(subtitle),
                                activatable=True)
            row.search = search
            row.path = path
            if current and path == current:
                row.add_prefix(Gtk.Image(icon_name='media-playback-start-symbolic',
                                         tooltip_text=_('Playing now')))
            row.connect('activated', lambda r: self.launch(r.path))
            delete = Gtk.Button(icon_name='user-trash-symbolic', valign=Gtk.Align.CENTER,
                                tooltip_text=_('Delete (a copy is kept in history)'))
            delete.add_css_class('flat')
            delete.connect('clicked', self.confirm_delete, row)
            row.add_suffix(delete)
            row.add_suffix(Gtk.Image(icon_name='document-edit-symbolic', tooltip_text=_('Open in text editor')))
            self.list.append(row)
        self.stack.set_visible_child_name('list' if entries else 'empty')

    def matches(self, row):
        query = self.search.get_text().strip().lower()
        child = row.get_child() if not hasattr(row, 'search') else row
        return not query or all(word in getattr(child, 'search', '') for word in query.split())

    def launch(self, path):
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(path))).launch(self.main, None, None)

    def confirm_delete(self, button, row):
        dialog = Adw.AlertDialog(heading=_('Delete these lyrics?'),
                                 body=row.path.parent.name + _('\n\nEchoType will look them up again '
                                      'next time the song plays.'))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('delete', _('Delete'))
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE)

        def answered(dialog, result):
            if dialog.choose_finish(result) == 'delete':
                store.delete_library(row.path)
                song = self.main.song
                if song and store.locate_library(song.metadata) is None:
                    self.main.load_song(song.metadata)
                self.reload()
        dialog.choose(self.main, None, answered)
