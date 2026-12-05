"""Lyric formats: LRC / enhanced LRC (word stamps), TTML, NetEase YRC.

Everything is normalised to enhanced LRC text, the single on-disk format.
A parsed line is ``(start, text, words)`` where ``words`` is a list of
``(absolute_time, word)``; an empty ``text`` is an explicit end/clear marker.
"""
import math
import re
import unicodedata
import xml.etree.ElementTree as ET
from .i18n import _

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


def plain_lines(text):
    """The sung lines of lyrics without any timing: tags and section headings
    such as [Chorus] are left out. Empty when the text has timed lines."""
    if parse_lrc(text):
        return []
    lines = []
    for raw in text.splitlines():
        line = ' '.join(raw.split())
        if not line or TAG.match(line) or (line.startswith('[') and line.endswith(']')):
            continue
        if any(c.isalnum() for c in line):
            lines.append(line)
    return lines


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
        value = re.sub(r'\s+', ' ', value).strip(' -–—_|+&:/\\⧸')
        if value and value.casefold() not in [v.casefold() for v in variants]:
            variants.append(value)
    return variants


# "Artist - Topic" and "ArtistVEVO" are channel names, not artists.
CHANNEL = re.compile(r'\s*[-–—]\s*topic\s*$|\s*vevo\s*$', re.I)
DASH = re.compile(r'\s+[-–—]\s+')


def search_names(title, artist):
    """(title, artist) pairs to look a song up by, best first. Uploads often
    carry the uploader as artist and "Artist - Song (Sped Up)" as title."""
    title, artist = (title or '').strip(), CHANNEL.sub('', artist or '').strip()
    names = [(title, artist)]
    parts = DASH.split(title, maxsplit=1)
    if len(parts) == 2 and all(normalized(p) for p in parts):
        left, right = (part.strip() for part in parts)
        names.append((right, CHANNEL.sub('', left).strip()))
    seen, out = set(), []
    for name in names:
        key = (normalized(name[0]), normalized(name[1]))
        if key not in seen:
            seen.add(key)
            out.append(name)
    return out


def same_song(label, names):
    """True when a library folder name ("Artist - Title", any upload labels)
    is one of *names*: the title ends it and the artist is in it."""
    found = normalized(title_variants(label)[-1])
    for title, artist in names:
        wanted, who = normalized(title_variants(title)[-1] if title else ''), normalized(artist)
        if len(wanted) >= 3 and who and found.endswith(wanted) and who in found[:-len(wanted)]:
            return True
    return False


def words_only(text):
    """The sung lines of any lyrics, timing and tags taken off: what is left
    of another version's lyrics when only its words fit this recording."""
    rows = parse_lrc(text)
    if rows:
        return '\n'.join(row[1] for row in rows if any(c.isalnum() for c in row[1]))
    return '\n'.join(plain_lines(text))


SPEED_LABEL = re.compile(r'sped[\s_-]*up|speed[\s_-]*up|slowed|nightcore|daycore', re.I)


def timing_fits(text, found_title, wanted_title, duration):
    """Whether a record whose length matches also has this recording's
    timing. Speed edits are often uploaded under the plain song name with
    the original's lyrics attached: a stamp after the end of the recording
    gives that away, and so does a record without the "sped up" or
    "slowed" label the wanted title has."""
    if SPEED_LABEL.search(wanted_title or '') and not SPEED_LABEL.search(found_title or ''):
        return False
    rows = parse_lrc(text)
    return not (duration and rows and rows[-1][0] > float(duration) + 1.0)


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


def _own_text(node):
    """Text of a TTML line without its background / translation parts."""
    if (_attr(node, 'role') or '') in ('x-bg', 'x-translation', 'x-roman'):
        return ''
    return (node.text or '') + ''.join(_own_text(child) + (child.tail or '') for child in node)


def parse_ttml(text):
    """TTML -> (enhanced LRC text, word_timed). Raises ValueError if empty."""
    root = ET.fromstring(text)
    syllables = (_attr(root, 'timing') or '').lower() == 'syllable'
    lines, extra = [], []
    keyed = {'tr': {}, 'ro': {}}   # Apple keeps these in the head, by line key
    for node in root.iter():
        kind = {'translation': 'tr', 'transliteration': 'ro'}.get(_local(node.tag))
        for item in node if kind else ():
            if _local(item.tag) == 'text' and item.get('for'):
                keyed[kind].setdefault(item.get('for'), ' '.join(''.join(item.itertext()).split()))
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
        second = {kind: keyed[kind].get(_attr(paragraph, 'key') or '', '') for kind in keyed}
        for node in paragraph.iter():
            kind = {'x-translation': 'tr', 'x-roman': 'ro'}.get(_attr(node, 'role') or '')
            if kind and not second[kind]:
                second[kind] = ' '.join(''.join(node.itertext()).split())
        body = ' '.join(w for _, w in words) if words else ' '.join(_own_text(paragraph).split())
        if body:
            lines.append((start, body, words, _xml_time(paragraph.get('end'))))
            extra.append((start, second))
    if not lines:
        raise ValueError('No timed TTML lyrics')
    extra.sort(key=lambda row: round(row[0], 3))
    tr, ro = ({i: row[kind] for i, (_, row) in enumerate(extra) if row[kind]} for kind in ('tr', 'ro'))
    return with_second(serialize(lines), tr, ro), any(row[2] for row in lines)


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


# --- second line (translation / romanization) -------------------------------------
# Kept as header tags keyed by the line's number, so re-timing a song keeps them:
# [x-echotype-tr-3:...] is the translation of the fourth line, -ro- its romanization.
# [x-echotype-lines:N] says how many lines there were; if that no longer fits
# (someone edited the file), they are ignored rather than shown under wrong lines.

SECOND = re.compile(r'^\[x-echotype-(tr|ro)-(\d+):(.*)\]\s*$', re.I)


def second_lines(text):
    """{'tr': {line number: text}, 'ro': {...}}"""
    found = {'tr': {}, 'ro': {}}
    for raw in text.splitlines():
        match = SECOND.match(raw.strip())
        if match:
            found[match[1].lower()][int(match[2])] = match[3].strip()
    if (found['tr'] or found['ro']) and tags(text).get('x-echotype-lines') != str(len(body_lines(text))):
        return {'tr': {}, 'ro': {}}
    return found


def with_second(text, tr=None, ro=None):
    """Add second lines ({line number: text}); existing ones are kept."""
    have = second_lines(text)
    tr, ro = {**(tr or {}), **have['tr']}, {**(ro or {}), **have['ro']}
    if not tr and not ro:
        return text
    body = [raw for raw in text.splitlines()
            if not SECOND.match(raw.strip()) and not raw.startswith('[x-echotype-lines:')]
    extra = ['[x-echotype-lines:%d]' % len(body_lines(text))]
    for kind, lines in (('tr', tr), ('ro', ro)):
        extra += ['[x-echotype-%s-%d:%s]' % (kind, i, ' '.join(lines[i].split()))
                  for i in sorted(lines) if lines[i].strip()]
    return '\n'.join(extra + body) + '\n'


def match_by_time(text, other, tolerance=.3):
    """{line number: text} from another LRC timed like ``text``."""
    available = [row for row in body_lines(other or '')]
    found = {}
    for index, (start, _text, _words) in enumerate(body_lines(text)):
        best = min(available, key=lambda row: abs(row[0] - start), default=None)
        if best and abs(best[0] - start) <= tolerance:
            found[index] = best[1]
    return found


def split_bilingual(text):
    """Many .lrc files repeat each time stamp with a translation (or a
    romanization and a translation). Move those to second lines."""
    rows = body_lines(text)
    stamps = {}
    for row in rows:
        stamps.setdefault(row[0], []).append(row)
    sizes = [len(group) for group in stamps.values()]
    if len(sizes) < 4 or max(sizes) > 3 or sum(n > 1 for n in sizes) < .6 * len(sizes):
        return text
    if any(len({row[1] for row in group}) < len(group) for group in stamps.values()):
        return text  # the same words twice is a duet or a broken file, not a translation
    tr, ro, keep = {}, {}, set()
    for index, group in enumerate(stamps.values()):
        keep.add(id(group[0]))
        if len(group) == 3:
            ro[index], tr[index] = group[1][1], group[2][1]
        elif len(group) == 2:
            tr[index] = group[1][1]
    header = [raw.strip() for raw in text.splitlines()
              if TAG.match(raw.strip()) and not STAMP.match(raw.strip())
              and not raw.strip().lower().startswith('[offset:')]
    kept, first = [], {id(row) for row in rows if id(row) in keep}
    ends = {row[0] for row in parse_lrc(text) if not row[1]}
    for position, row in enumerate(rows):
        if id(row) not in first:
            continue
        following = next((r[0] for r in rows[position + 1:] if r[0] > row[0]), None)
        end = min((t for t in ends if t > row[0] and (following is None or t <= following)), default=None)
        kept.append((row[0], row[1], row[2], end))
    out = '\n'.join(header + [serialize(kept).rstrip('\n')]) + '\n'
    return with_second(out, tr, ro)


# --- export -----------------------------------------------------------------------

EXPORTS = [('word', _('Word-timed lyrics (.lrc)'), '.lrc'), ('line', _('Line-timed lyrics (.lrc)'), '.lrc'),
           ('srt', _('Subtitles (.srt)'), '.srt'), ('txt', _('Plain text (.txt)'), '.txt')]


def export(text, kind, info=None, offset=0.0, duration=0.0):
    """``text`` for use outside EchoType. ``info``: header tags (ti, ar, al).
    ``offset``: the song's own correction in seconds, written into the times."""
    def clean(body):
        return ' '.join(body.replace('|', ' ').split())
    rows = [(max(0.0, start + offset), clean(body),
             [(max(0.0, t + offset), clean(w)) for t, w in words if clean(w)],
             None if end is None else max(0.0, end + offset))
            for start, body, words, end in lines_with_ends(text)]
    if kind == 'txt':
        return '\n'.join(body for _, body, _, _ in rows) + '\n'
    if kind == 'srt':
        def when(t):
            ms = round(t * 1000)
            return '%02d:%02d:%02d,%03d' % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)
        out = []
        for index, (start, body, words, end) in enumerate(rows):
            following = rows[index + 1][0] if index + 1 < len(rows) else (
                duration if duration > start else start + 5)
            stop = min(end, following) if end is not None else min(
                following, (words[-1][0] + 2.5) if words else following)
            out.append('%d\n%s --> %s\n%s\n' % (index + 1, when(start), when(max(stop, start + .2)), body))
        return '\n'.join(out)
    header = {k: v for k, v in (info or {}).items() if v}
    if duration:
        header['length'] = '%d:%02d' % divmod(round(duration), 60)
    header['re'] = 'EchoType'
    if kind == 'line':
        rows = [(start, body, [], end) for start, body, _, end in rows]
    return serialize(rows, header)
