"""Listening stats (press I), a panel in the main window. See stats.py."""
import gi

gi.require_version('Adw', '1')
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ..stats import duration_text  # noqa: E402
from ..i18n import _  # noqa: E402


class StatsPanel(Adw.Bin):
    def __init__(self, main):
        super().__init__()
        self.add_css_class('echotype-settings')
        self.main = main
        view = Adw.ToolbarView()
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.set_title_widget(Adw.WindowTitle(title=_('Listening stats')))
        done = Gtk.Button(icon_name='window-close-symbolic', tooltip_text=_('Close (I or Esc)'))
        done.connect('clicked', lambda *_: self.main.close_panel())
        header.pack_end(done)
        view.add_top_bar(header)
        self.page = None
        self.view = view
        self.set_child(view)
        self.reload()

    def reload(self):
        stats = self.main.stats
        stats.save(force=True)
        page = Adw.PreferencesPage()
        for title, days in ((_('Last 7 days'), 7), (_('All time'), None)):
            seconds, lines = stats.totals(days)
            group = Adw.PreferencesGroup(title=title)
            songs = stats.songs_since(days) if days else len(stats.data['songs'])
            for label, value in ((_('Listening time'), duration_text(seconds)),
                                 (_('Lines sung along'), '%d' % lines),
                                 (_('Songs'), '%d' % songs)):
                row = Adw.ActionRow(title=label)
                row.add_suffix(Gtk.Label(label=value, css_classes=['numeric']))
                group.add(row)
            page.add(group)
        group = Adw.PreferencesGroup(title=_('Most played'))
        top = stats.top(10)
        if not top:
            group.set_description(_('Songs show up here after 30 seconds of listening.'))
        for rank, song in enumerate(top, 1):
            plays = song['plays']
            row = Adw.ActionRow(title=GLib.markup_escape_text(song['label']),
                                subtitle=(_('%d plays') % plays if plays != 1 else _('1 play'))
                                + ' · ' + duration_text(song['seconds']))
            row.add_prefix(Gtk.Label(label='%d' % rank, width_chars=2, css_classes=['dim-label', 'numeric']))
            group.add(row)
        page.add(group)
        group = Adw.PreferencesGroup(description=_('Kept only on this computer, never sent anywhere.'))
        keep = Adw.SwitchRow(title=_('Keep listening stats'), active=self.main.settings['keep_stats'])
        keep.connect('notify::active', self.keep_changed)
        group.add(keep)
        clear = Adw.ButtonRow(title=_('Clear stats'))
        clear.add_css_class('destructive-action')
        clear.connect('activated', self.confirm_clear)
        group.add(clear)
        page.add(group)
        self.page = page
        self.view.set_content(page)

    def keep_changed(self, row, _param):
        self.main.settings['keep_stats'] = row.get_active()
        self.main.settings.save()

    def confirm_clear(self, *_args):
        dialog = Adw.AlertDialog(heading=_('Clear listening stats?'),
                                 body=_('Listening time, lines and plays are deleted for all songs.'))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('clear', _('Clear'))
        dialog.set_response_appearance('clear', Adw.ResponseAppearance.DESTRUCTIVE)

        def answered(dialog, result):
            if dialog.choose_finish(result) == 'clear':
                self.main.stats.clear()
                self.reload()
        dialog.choose(self.main, None, answered)
