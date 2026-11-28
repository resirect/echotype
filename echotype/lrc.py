"""Lyric formats: LRC / enhanced LRC (word stamps), TTML, NetEase YRC.

Everything is normalised to enhanced LRC text, the single on-disk format.
A parsed line is ``(start, text, words)`` where ``words`` is a list of
``(absolute_time, word)``; an empty ``text`` is an explicit end/clear marker.
"""
import math
import re
import unicodedata
import xml.etree.ElementTree as ET

STAMP = re.compile(r'\[(\d+):(\d+(?:\.\d+)?)\]')
WORD = re.compile(r'<(\d+):(\d+(?:\.\d+)?)>([^<]*)')
TAG = re.compile(r'^\[([a-z][\w-]*):(.*)\]\s*$', re.I)


def parse_lrc(text):
    offset = re.search(r'\[offset:\s*([+-]?\d+)\s*\]', text, re.I)
    # LRC spec: a positive offset shows lyrics sooner. EchoType 1.x files
    # (tagged [tool:EchoType ...]) were written with the opposite sign.
    legacy = re.search(r'^\[tool:\s*EchoType', text, re.I | re.M)
    offset = (1 if legacy else -1) * int(offset[1]) / 1000 if offset else 0.0
    lines = []
    for raw in text.splitlines():
        stamps = list(STAMP.finditer(raw))
        if not stamps or stamps[0].start() != 0:
            continue
        body = raw[stamps[-1].end():].strip()
        words = [(int(m[1]) * 60 + float(m[2]) + offset, m[3].strip())
                 for m in WORD.finditer(body) if m[3].strip()]
        clean = ' '.join(re.sub(r'<\d+:\d+(?:\.\d+)?>', ' ', body).split())
        base = int(stamps[0][1]) * 60 + float(stamps[0][2]) + offset
        for stamp_match in stamps:
            start = int(stamp_match[1]) * 60 + float(stamp_match[2]) + offset
            lines.append((round(max(0.0, start), 3), clean,
                          [(round(max(0.0, t + start - base), 3), w) for t, w in words]))
    return sorted(lines, key=lambda row: row[0])


def legacy_alignment(text):
    """Word timing written by EchoType 1.x's aligner (less accurate than 2.x),
    not yet re-measured by 2.x."""
    return bool(re.search(r'^\[tool:\s*EchoType', text, re.I | re.M)) and 'x-echotype-timing' not in tags(text)


def tags(text):
    """Header tags such as [ar:...] and EchoType's own [x-echotype-*:...]."""
    found = {}
    for raw in text.splitlines():
        match = TAG.match(raw.strip())
        if match and not STAMP.match(raw):
            found[match[1].lower()] = match[2].strip()
    return found


def timing_kind(text):
    """'word', 'mixed', 'line' or 'none' for a lyric text."""
    lines = [row for row in parse_lrc(text) if row[1]]
    if not lines:
        return 'none'
    timed = sum(bool(words) for _, _, words in lines)
    if timed == len(lines):
        return 'word'
    return 'mixed' if timed else 'line'


def stamp(value):
    ticks = round(max(0.0, value) * 1000)
    return '%02d:%02d.%03d' % (ticks // 60000, ticks // 1000 % 60, ticks % 1000)


def serialize(lines, header=None):
    """``lines`` = [(start, body, words, end_or_None)] -> enhanced LRC text."""
    rows = []
    for start, body, words, end in lines:
        if not math.isfinite(start) or start < 0:
            continue
        if words:
            body = ' '.join('<%s>%s' % (stamp(t), w.strip()) for t, w in words)
        rows.append((start, body.strip()))
        if end is not None and math.isfinite(end) and end > start:
            rows.append((end, ''))
    rows.sort(key=lambda row: (round(row[0], 3), row[1] == ''))
    # An end marker must never erase a phrase that starts at the same instant.
    starts = {round(t, 3) for t, body in rows if body}
    out = [('[%s:%s]' % (key, value)) for key, value in (header or {}).items()]
    out += ['[%s]%s' % (stamp(t), body) for t, body in rows
            if body or round(t, 3) not in starts]
    return '\n'.join(out) + '\n'


def lines_with_ends(text):
    """parse_lrc rows folded into [(start, body, words, end)] for re-serialising."""
    parsed = parse_lrc(text)
    result = []
    for index, (start, body, words) in enumerate(parsed):
        if not body:
            continue
        nxt = parsed[index + 1] if index + 1 < len(parsed) else None
        end = nxt[0] if nxt and not nxt[1] else None
        result.append((start, body, words, end))
    return result


# --- title cleanup / matching -------------------------------------------

LABELS = re.compile(
    r'\b(?:slowed(?:[\s-]+down)?(?:[\s+&-]+(?:and[\s-]+)?reverb)?|'
    r'sped[\s-]+up|speed[\s-]*up|nightcore|remix|remixed|reverb|remaster(?:ed)?(?:\s+\d{4})?|'
    r'official(?:[\s-]+music)?(?:[\s-]+(?:video|audio|lyrics?|visuali[sz]er))?|'
    r'lyric(?:s)?(?:[\s-]+video)?|music[\s-]+video|audio|hq|hd)\b', re.I)


def title_variants(title):
    """Real title first, then progressively without upload labels."""
    stripped = title or ''
    while True:
        clean = re.sub(r'\([^()]*\)|\[[^\[\]]*\]|\{[^{}]*\}', ' ', stripped)
        if clean == stripped:
            break
        stripped = clean
    variants = []
    for value in (title or '', stripped, LABELS.sub(' ', stripped)):
        value = re.sub(r'\s+', ' ', value).strip(' -–—_|+&:')
        if value and value.casefold() not in [v.casefold() for v in variants]:
            variants.append(value)
    return variants


def normalized(value):
    return ''.join(c for c in unicodedata.normalize('NFKC', str(value)).casefold() if c.isalnum())


def durations_match(found, wanted):
    """A different master or speed edit must not lend its timing."""
    if not found or not wanted:
        return True
    return abs(float(found) - float(wanted)) <= max(2.5, float(wanted) * .015)


# --- TTML (Apple-style, word/syllable timing) --------------------------

def _xml_time(value):
    if value is None:
        return None
    try:
        if value.endswith('ms'):
            result = float(value[:-2]) / 1000
        elif value.endswith('s'):
            result = float(value[:-1])
        else:
            result = 0.0
            for part in value.split(':'):
                result = result * 60 + float(part)
        return result if math.isfinite(result) and result >= 0 else None
    except ValueError:
        return None


def _local(name):
    return name.rsplit('}', 1)[-1]


def _attr(node, key):
    return next((v for k, v in node.attrib.items() if _local(k) == key), None)


def parse_ttml(text):
    """TTML -> (enhanced LRC text, word_timed). Raises ValueError if empty."""
    root = ET.fromstring(text)
    syllables = (_attr(root, 'timing') or '').lower() == 'syllable'
    lines = []
    for paragraph in root.iter():
        if _local(paragraph.tag) != 'p':
            continue
        start = _xml_time(paragraph.get('begin'))
        if start is None:
            continue
        spans = []

        def visit(node):
            if (_attr(node, 'role') or '') in ('x-bg', 'x-translation', 'x-roman'):
                return
            nested = [c for c in node.iter() if c is not node and _local(c.tag) == 'span'
                      and c.get('begin') is not None]
            at = _xml_time(node.get('begin'))
            if _local(node.tag) == 'span' and at is not None and not nested:
                value = ''.join(node.itertext()) + (node.tail or '')
                if value.strip():
                    spans.append((at, value))
            else:
                for child in node:
                    visit(child)
        visit(paragraph)
        words = []
        if syllables:
            pending, at = '', None
            for timestamp, value in spans:
                for part in re.findall(r'\s+|\S+', value):
                    if part.isspace():
                        if pending:
                            words.append((at, pending))
                            pending, at = '', None
                    else:
                        at = timestamp if at is None else at
                        pending += part
            if pending:
                words.append((at, pending))
        else:
            words = [(t, v.strip()) for t, v in spans]
        body = ' '.join(w for _, w in words) if words else ' '.join(''.join(paragraph.itertext()).split())
        if body:
            lines.append((start, body, words, _xml_time(paragraph.get('end'))))
    if not lines:
        raise ValueError('No timed TTML lyrics')
    return serialize(lines), any(row[2] for row in lines)


def parse_yrc(text):
    """NetEase YRC (absolute ms word stamps) -> enhanced LRC text."""
    lines = []
    for raw in text.splitlines():
        line = re.match(r'\[(\d+),(\d+)\](.*)', raw)
        if not line:
            continue
        start, duration = int(line[1]) / 1000, int(line[2]) / 1000
        matches = list(re.finditer(r'\((\d+),(\d+)(?:,\d+)?\)([^()]*)', line[3]))
        words = [(int(m[1]) / 1000, m[3].strip()) for m in matches if m[3].strip()]
        if words:
            end = max(start + duration, max((int(m[1]) + int(m[2])) / 1000 for m in matches))
            lines.append((start, '', words, end))
    if not lines:
        raise ValueError('No word-timed YRC lyrics')
    return serialize(lines)


# --- editing (tap-to-fix) ---------------------------------------------------------

def body_lines(text):
    """Rows that carry words, in the order the aligner numbers them."""
    return [row for row in parse_lrc(text) if row[1]]


def move_lines(text, changes):
    """Move lines to new start times. ``changes`` = {body_index: start}.
    Word stamps move with their line; header tags are kept and an [offset:]
    tag is baked into the times (so it is dropped)."""
    header = [raw.strip() for raw in text.splitlines()
              if TAG.match(raw.strip()) and not STAMP.match(raw.strip())
              and not raw.strip().lower().startswith('[offset:')]
    out, index = [], -1
    for start, body, words in parse_lrc(text):
        if body:
            index += 1
            if index in changes:
                delta = changes[index] - start
                start = max(0.0, changes[index])
                words = [(max(0.0, t + delta), w) for t, w in words]
        out.append((start, body, words, None))
    return '\n'.join(header + [serialize(out).rstrip('\n')]) + '\n'


def flagged(text):
    """Start times the aligner could not confirm ([x-echotype-flagged:])."""
    values = tags(text).get('x-echotype-flagged', '')
    return [float(v) for v in values.split(',') if v.strip()]
