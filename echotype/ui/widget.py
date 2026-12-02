"""Widget mode: the captions as a borderless strip placed by the compositor.

Uses wlr-layer-shell (gtk4-layer-shell), so it works on compositors such as
KDE Plasma, Hyprland, Sway and other wlroots based ones; GNOME and X11 do not
offer it. The caption window stays alive but hidden and keeps doing all the
work; this window only shows it.
"""
import math
import os

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import GLib, Gtk  # noqa: E402

from . import render  # noqa: E402
from ..i18n import _  # noqa: E402

try:
    gi.require_version('Gtk4LayerShell', '1.0')
    from gi.repository import Gtk4LayerShell as LayerShell
except (ImportError, ValueError):
    LayerShell = None

POSITIONS = [('bottom', _('Bottom')), ('top', _('Top')), ('center', _('Centre')),
             ('bottom-left', _('Bottom left')), ('bottom-right', _('Bottom right')),
             ('top-left', _('Top left')), ('top-right', _('Top right'))]
LAYERS = [('top', _('Above windows')), ('desktop', _('On the desktop, behind windows'))]
UNSUPPORTED = (_('This desktop cannot place widgets (it needs the layer-shell protocol and '
               'gtk4-layer-shell; GNOME and X11 do not offer it)'))


def supported():
    return bool(LayerShell) and LayerShell.is_supported()


def why_not():
    if os.path.exists('/.flatpak-info'):
        return (_('Widget mode is not available here: this desktop does not offer it to Flatpak apps. '
                'The install script version of EchoType can use it'))
    return UNSUPPORTED


def anchors(position):
    """The screen edges a position sticks to; none means centred."""
    return [edge for edge in position.split('-') if edge in ('top', 'bottom', 'left', 'right')]


class CaptionWidget(Gtk.Window):
    def __init__(self, main):
        super().__init__(application=main.get_application(), title=_('EchoType widget'), decorated=False)
        self.main = main
        self.add_css_class('echotype-widget')
        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, 'echotype')
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.NONE)
        self.area = Gtk.DrawingArea()
        self.area.set_draw_func(self.draw)
        self.area.add_tick_callback(self.tick)
        self.set_child(self.area)
        click = Gtk.GestureClick(button=0)  # any button
        click.connect('pressed', self.clicked)
        self.area.add_controller(click)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect('scroll', self.scrolled)
        self.area.add_controller(scroll)
        self.set_tooltip_text(_('Double-click or right-click: back to the window · Scroll: size'))
        self.connect('close-request', lambda *_: (GLib.idle_add(main.close), False)[1])
        self.place()

    def place(self):
        """Apply the layer, position and size settings."""
        s = self.main.settings
        LayerShell.set_layer(self, LayerShell.Layer.BOTTOM if s['widget_layer'] == 'desktop'
                             else LayerShell.Layer.TOP)
        wanted = anchors(s['widget_position'])
        for name, edge in (('top', LayerShell.Edge.TOP), ('bottom', LayerShell.Edge.BOTTOM),
                           ('left', LayerShell.Edge.LEFT), ('right', LayerShell.Edge.RIGHT)):
            LayerShell.set_anchor(self, edge, name in wanted)
            LayerShell.set_margin(self, edge, int(s['widget_margin']))
        width, height = int(s['widget_width']), int(s['widget_height'])
        self.area.set_size_request(width, height)
        self.set_default_size(width, height)
        self.area.queue_draw()

    def tick(self, *args):
        self.main.update()  # the hidden window gets no frames of its own
        return GLib.SOURCE_CONTINUE

    def clicked(self, gesture, presses, x, y):
        if presses == 2 or gesture.get_current_button() == 3:
            # Leave this window's own event handler before destroying it.
            GLib.idle_add(lambda: (self.main.set_widget(False), False)[1])

    def scrolled(self, controller, dx, dy):
        s = self.main.settings
        factor = .9 if dy > 0 else 1 / .9
        width = min(2400, max(240, round(s['widget_width'] * factor)))
        height = min(600, max(60, round(s['widget_height'] * factor)))
        s['widget_width'], s['widget_height'] = width, height
        s.save()
        self.place()
        return True

    def draw(self, area, cr, width, height):
        main, s = self.main, self.main.settings
        cr.set_operator(1)  # SOURCE: replace, so transparency is real
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        if s['widget_opacity'] > 0:
            radius = min(18, height / 2)
            for x, y, start in ((width - radius, radius, -.5), (width - radius, height - radius, 0),
                                (radius, height - radius, .5), (radius, radius, 1)):
                cr.arc(x, y, radius, start * math.pi, (start + .5) * math.pi)
            cr.close_path()
            cr.set_source_rgba(0, 0, 0, s['widget_opacity'])
            cr.fill()
        cr.set_operator(2)  # OVER
        color = main.caption_color()
        # A strip has no empty space to keep: twice the window's text share.
        if not main.draw_words(cr, width, height, color, min(.7, s['text_scale'] * 2)):
            if not main.song:
                render.draw_small(cr, width, height * .5, _('Play a song'), 14, color, .5)
            elif not main.song.text:
                render.draw_small(cr, width, height * .5, main.song.status, 14, color, .5)
