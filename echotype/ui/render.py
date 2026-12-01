"""Cairo/Pango drawing for captions and the transport bar."""
import gi

gi.require_version('Pango', '1.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Pango, PangoCairo  # noqa: E402

_capital_cache = {}


def font_description(name):
    font = Pango.FontDescription.from_string(name)
    if not font.get_set_fields() & Pango.FontMask.WEIGHT:
        font.set_weight(Pango.Weight.ULTRABOLD)
    font.set_absolute_size(160 * Pango.SCALE)
    return font


def draw_caption(cr, width, height, text, font_name, text_scale=.3, letter_width=.72,
                 alpha=1.0, vertical=.5, offset_y=0.0, color=(230, 240, 245)):
    """Fixed capital-letter height, condensed lettering, centred on a shared baseline."""
    layout = PangoCairo.create_layout(cr)
    layout.set_font_description(font_description(font_name))
    if font_name not in _capital_cache:
        layout.set_text('H', -1)
        _capital_cache[font_name] = layout.get_pixel_extents()[1]
    capital = _capital_cache[font_name]
    layout.set_text(text, -1)
    _, rect = layout.get_pixel_extents()
    if not rect.width or not rect.height or not capital.height:
        return
    sy = height * text_scale / capital.height
    sx = min(sy * letter_width, width * .87 / rect.width)
    x = (width - rect.width * sx) / 2
    origin_y = height * vertical - (capital.y + capital.height / 2) * sy + offset_y
    origin_y = max(-rect.y * sy, min(height - (rect.y + rect.height) * sy, origin_y))
    cr.save()
    cr.translate(x - rect.x * sx, origin_y)
    cr.scale(sx, sy)
    cr.set_source_rgba(*(v / 255 for v in color), alpha)
    PangoCairo.show_layout(cr, layout)
    cr.restore()


def draw_second(cr, width, y, text, size, color, alpha=.75):
    """A centred line (two at most) below the caption, growing downwards from y."""
    layout = PangoCairo.create_layout(cr)
    font = Pango.FontDescription.from_string('Sans')
    font.set_absolute_size(size * Pango.SCALE)
    font.set_weight(Pango.Weight.SEMIBOLD)
    layout.set_font_description(font)
    layout.set_alignment(Pango.Alignment.CENTER)
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    layout.set_ellipsize(Pango.EllipsizeMode.END)
    layout.set_height(-2)
    layout.set_width(int(width * .9) * Pango.SCALE)
    layout.set_text(text, -1)
    cr.save()
    cr.set_source_rgba(*(v / 255 for v in color), alpha)
    cr.move_to(width * .05, y)
    PangoCairo.show_layout(cr, layout)
    cr.restore()


def draw_small(cr, width, y, text, size, color, alpha=1.0, align='center', x_pad=14):
    layout = PangoCairo.create_layout(cr)
    font = Pango.FontDescription.from_string('Sans')
    font.set_absolute_size(size * Pango.SCALE)
    font.set_weight(Pango.Weight.SEMIBOLD)
    layout.set_font_description(font)
    layout.set_text(text, -1)
    _, rect = layout.get_pixel_extents()
    x = {'center': (width - rect.width) / 2, 'left': x_pad,
         'right': width - rect.width - x_pad}[align]
    cr.save()
    cr.set_source_rgba(*(v / 255 for v in color), alpha)
    cr.move_to(x, y - rect.height / 2)
    PangoCairo.show_layout(cr, layout)
    cr.restore()
    return rect.width


def fmt(seconds):
    seconds = int(max(0, seconds))
    return '%d:%02d' % (seconds // 60, seconds % 60)


def bar_geometry(width, height):
    """(x0, x1, y) of the clickable progress bar."""
    return width * .24, width * .76, height - 22


def draw_transport(cr, width, height, position, duration, playing, color):
    x0, x1, y = bar_geometry(width, height)
    cr.set_line_width(3)
    cr.set_line_cap(1)
    cr.set_source_rgba(*(v / 255 for v in color), .18)
    cr.move_to(x0, y)
    cr.line_to(x1, y)
    cr.stroke()
    if duration > 0:
        cr.set_source_rgba(*(v / 255 for v in color), .75)
        cr.move_to(x0, y)
        cr.line_to(x0 + (x1 - x0) * min(1, max(0, position / duration)), y)
        cr.stroke()
    draw_small(cr, x0 - 12, y, fmt(position), 12, color, .7, 'right', 0)
    cr.save()
    cr.translate(x1 + 12, 0)
    draw_small(cr, 80, y, fmt(duration), 12, color, .7, 'left', 0)
    cr.restore()
    # play/pause glyph at the far left
    cr.set_source_rgba(*(v / 255 for v in color), .6)
    gx, gy = 18, y
    if playing:
        cr.rectangle(gx, gy - 6, 3.5, 12)
        cr.rectangle(gx + 7, gy - 6, 3.5, 12)
    else:
        cr.move_to(gx, gy - 7)
        cr.line_to(gx + 11, gy)
        cr.line_to(gx, gy + 7)
        cr.close_path()
    cr.fill()
