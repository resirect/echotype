"""Cairo/Pango drawing for captions and the transport bar."""
import math

import gi

gi.require_version('Pango', '1.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Pango, PangoCairo  # noqa: E402

_capital_cache = {}
_font_cache = {}
_fit_cache = {}   # karaoke: (text, size, font, settings) -> text scale that fits
FIT_CACHE_SIZE = 64


def font_description(name):
    """Parsed once per name; Pango copies it into each layout, so sharing is safe."""
    font = _font_cache.get(name)
    if font is None:
        font = Pango.FontDescription.from_string(name)
        if not font.get_set_fields() & Pango.FontMask.WEIGHT:
            font.set_weight(Pango.Weight.ULTRABOLD)
        font.set_absolute_size(160 * Pango.SCALE)
        _font_cache[name] = font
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


def sweep(words, position, end):
    """(index of the word being sung, how much of it is sung 0..1); index -1
    before the first word. A word is swept over its time up to the next word,
    at most MAX_WORD seconds."""
    index = -1
    for i, (at, _word) in enumerate(words):
        if at <= position:
            index = i
        else:
            break
    if index < 0:
        return -1, 0.0
    start = words[index][0]
    stop = words[index + 1][0] if index + 1 < len(words) else end
    stop = min(stop, start + MAX_WORD)
    if stop <= start:
        return index, 1.0
    return index, max(0.0, min(1.0, (position - start) / (stop - start)))


MAX_WORD = 1.2   # seconds: longer gaps after a word do not slow its sweep


def draw_line(cr, width, height, words, position, end, font_name, text_scale=.3, letter_width=.72,
              alpha=1.0, offset_y=0.0, color=(230, 240, 245), dim=.32, max_rows=3):
    """Karaoke: the whole line, wrapped and centred; sung words bright, the
    current word swept left to right, the rest dim. Returns the bottom y."""
    if not words:
        return height / 2
    text, spans = '', []
    for _at, word in words:
        if text:
            text += ' '
        begin = len(text.encode())
        text += word
        spans.append((begin, len(text.encode())))
    layout = PangoCairo.create_layout(cr)
    layout.set_font_description(font_description(font_name))
    if font_name not in _capital_cache:
        layout.set_text('H', -1)
        _capital_cache[font_name] = layout.get_pixel_extents()[1]
    capital = _capital_cache[font_name]
    if not capital.height:
        return height / 2
    layout.set_text(text, -1)
    layout.set_alignment(Pango.Alignment.CENTER)
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    layout.set_spacing(int(-capital.height * .12 * Pango.SCALE))
    # Shrink until the line fits; the answer is the same on every frame of
    # the line, so it is looked up instead of laid out up to 12 times.
    key = (text, width, height, font_name, text_scale, letter_width, max_rows)
    scale = _fit_cache.get(key)
    if scale is None:
        scale = text_scale * .62
        for _ in range(12):
            sy = height * scale / capital.height
            layout.set_width(int(width * .9 / (sy * letter_width) * Pango.SCALE))
            _ink, rect = layout.get_pixel_extents()
            if layout.get_line_count() <= max_rows and rect.height * sy <= height * .78:
                break
            scale *= .88
        if len(_fit_cache) >= FIT_CACHE_SIZE:
            _fit_cache.clear()
        _fit_cache[key] = scale
    sy = height * scale / capital.height
    sx = sy * letter_width
    layout.set_width(int(width * .9 / sx * Pango.SCALE))
    _ink, rect = layout.get_pixel_extents()
    x = (width - layout.get_width() / Pango.SCALE * sx) / 2
    top = height / 2 - (rect.y + rect.height / 2) * sy + offset_y
    rgb = tuple(v / 255 for v in color)
    cr.save()
    cr.translate(x, top)
    cr.scale(sx, sy)
    cr.set_source_rgba(*rgb, alpha * dim)
    PangoCairo.show_layout(cr, layout)
    index, done = sweep(words, position, end)
    if index >= 0:
        begin, finish = spans[index]
        first = layout.index_to_pos(begin)
        last = layout.index_to_pos(max(begin, finish - 1))
        left = first.x / Pango.SCALE
        right = (last.x + last.width) / Pango.SCALE
        boundary = left + (right - left) * done
        row_top = first.y / Pango.SCALE
        row_bottom = (first.y + first.height) / Pango.SCALE
        big = layout.get_width() / Pango.SCALE + 10000
        if row_top > rect.y:   # rows above the current one are all sung
            cr.rectangle(-big, rect.y - 1000, 3 * big, row_top - rect.y + 1000)
        cr.rectangle(-big, row_top, big + boundary, row_bottom - row_top)
        cr.clip()
        cr.set_source_rgba(*rgb, alpha)
        PangoCairo.show_layout(cr, layout)
    cr.restore()
    return top + (rect.y + rect.height) * sy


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


def draw_badge(cr, title, detail, progress, phase, color, x=14, y=12):
    """A small card in the top-left corner while a song is being timed: a
    turning arc (*phase*, 0..1), *title*, *detail* below it and a thin bar
    for *progress* (0..1, or None when unknown)."""
    def layout(text, size, weight):
        lay = PangoCairo.create_layout(cr)
        font = Pango.FontDescription.from_string('Sans')
        font.set_absolute_size(size * Pango.SCALE)
        font.set_weight(weight)
        lay.set_font_description(font)
        lay.set_text(text, -1)
        return lay, lay.get_pixel_extents()[1]

    top, top_rect = layout(title, 13, Pango.Weight.SEMIBOLD)
    low, low_rect = layout(detail, 11, Pango.Weight.NORMAL)
    spin, pad, gap = 14, 10, 10
    text_w = max(top_rect.width, low_rect.width)
    w = pad + spin + gap + text_w + pad + 2
    h = pad + top_rect.height + 2 + low_rect.height + pad + 4
    r = 10
    rgb = [v / 255 for v in color]
    cr.save()
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()
    cr.set_source_rgba(0, 0, 0, .62)
    cr.fill()
    # The turning arc, so a long step (vocal separation) still looks alive.
    cx, cy = x + pad + spin / 2, y + pad + top_rect.height / 2 + 1
    cr.set_line_width(2.2)
    cr.set_line_cap(1)
    cr.set_source_rgba(*rgb, .25)
    cr.arc(cx, cy, spin / 2, 0, 2 * math.pi)
    cr.stroke()
    start = phase * 2 * math.pi
    cr.set_source_rgba(*rgb, .95)
    cr.arc(cx, cy, spin / 2, start, start + math.pi * 1.2)
    cr.stroke()
    tx = x + pad + spin + gap
    cr.set_source_rgba(*rgb, .95)
    cr.move_to(tx, y + pad)
    PangoCairo.show_layout(cr, top)
    cr.set_source_rgba(*rgb, .7)
    cr.move_to(tx, y + pad + top_rect.height + 2)
    PangoCairo.show_layout(cr, low)
    if progress is not None:
        bx0, bx1, by = tx, tx + text_w, y + h - pad + 2
        cr.set_line_width(2)
        cr.set_source_rgba(*rgb, .2)
        cr.move_to(bx0, by)
        cr.line_to(bx1, by)
        cr.stroke()
        cr.set_source_rgba(*rgb, .9)
        cr.move_to(bx0, by)
        cr.line_to(bx0 + (bx1 - bx0) * min(1.0, max(0.0, progress)), by)
        cr.stroke()
    cr.restore()
    return w, h
