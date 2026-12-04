"""Application entry point."""
import argparse
import ctypes
import signal
import sys
from pathlib import Path

# Widget mode: gtk4-layer-shell only works when loaded before libwayland-client,
# so it has to come before anything imports GTK. Optional everywhere.
try:
    ctypes.CDLL('libgtk4-layer-shell.so.0', mode=ctypes.RTLD_GLOBAL)
except OSError:
    pass

import gi  # noqa: E402

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, PangoCairo  # noqa: E402

from . import APP_ID, __version__  # noqa: E402
from . import log  # noqa: E402
from .store import Settings  # noqa: E402

FONTS = Path(__file__).resolve().parent / 'data' / 'fonts'


def load_fonts():
    """Make the bundled caption font available without installing it."""
    fontmap = PangoCairo.FontMap.get_default()
    for font in FONTS.glob('*.ttf'):
        try:
            fontmap.add_font_file(str(font))
        except (AttributeError, Exception):  # Pango < 1.56: fall back to system fonts
            pass


class App(Adw.Application):
    def __init__(self, args):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.args = args
        self.window = None

    def do_activate(self):
        from .ui.window import CaptionWindow
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        load_fonts()
        icons = Path(__file__).resolve().parent.parent / 'data' / 'icons'
        display = Gdk.Display.get_default()
        if icons.is_dir() and display:  # running from a source checkout
            Gtk.IconTheme.get_for_display(display).add_search_path(str(icons))
        Gtk.Window.set_default_icon_name(APP_ID)
        self.window = CaptionWindow(self, Settings(), demo=self.args.demo)
        wanted = self.args.widget
        if wanted is None:
            wanted = self.window.settings['widget']
        if not (wanted and self.window.set_widget(True, remember=False)):
            self.window.present()


def main(argv=None):
    parser = argparse.ArgumentParser(prog='echotype', description=__doc__)
    parser.add_argument('--version', action='version', version='EchoType ' + __version__)
    view = parser.add_mutually_exclusive_group()
    view.add_argument('-t', '--terminal', action='store_true',
                      help='show the lyrics in this terminal (the default when typed alone in one)')
    view.add_argument('--window', action='store_true', help='open the window, also from a terminal')
    parser.add_argument('--demo', action='store_true', help='preview captions without a player')
    parser.add_argument('--widget', action=argparse.BooleanOptionalAction, default=None,
                        help='start as a desktop widget (default: as last left)')
    parser.add_argument('--align-python', metavar='PATH',
                        help='use an existing Python with torch, torchaudio and demucs for alignment')
    args = parser.parse_args(argv)
    if args.terminal:
        from . import tui
        return tui.main()
    if args.align_python:
        settings = Settings()
        settings.set('align_python', str(Path(args.align_python).expanduser()))
        print('Alignment pack Python set to', settings['align_python'])
        return 0
    log.setup(__version__)
    app = App(args)

    def quit_cleanly(*_):
        # Logging out or `kill`: close like the window's own close does.
        if app.window:
            app.window.close()
        app.quit()
        return False
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, number, quit_cleanly)
    try:
        return app.run([sys.argv[0]])
    finally:
        log.finish()


if __name__ == '__main__':
    sys.exit(main())
