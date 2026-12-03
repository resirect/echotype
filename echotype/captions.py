"""Turn parsed lyrics into on-screen caption cues.

A cue is ``(start, end, text)``. Every cue has an explicit end, so held
notes are honoured (authored end markers) and short pauses keep the last
caption instead of flashing "(MUSIC)".
"""
import bisect
import re
from dataclasses import dataclass, field

HOLD_GAP = 1.5      # pauses shorter than this keep the previous caption visible
WORD_TIMEOUT = 2.5  # without an end marker, a caption clears this long after its last word
LINE_LEAD = .8      # karaoke mode: a line appears this early when the screen is free
VOWELS = re.compile(r'[aeiouyаеёиоуыэюяáéíóúàèìòùäöüœæøåіїє]+', re.I)


def _bare(word):
    """Punctuation alone, such as a dash or a comma with spaces around it."""
    return word != '|' and not any(c.isalnum() for c in word)


def attach_punctuation(tokens):
    """Glue lone punctuation to the word before it (or after it, at the start),
    so that "-" or "," never becomes a caption of its own."""
    out, pending = [], ''
    for at, word in tokens:
        if _bare(word):
            real = [i for i, (_, w) in enumerate(out) if w != '|']
            if real:
                t, last = out[real[-1]]
                out[real[-1]] = (t, last + ('\u00a0' + word if word[:1] in '-–—' else word))
            else:
                pending += word
            continue
        if pending and word != '|':
            word, pending = pending + word, ''
        out.append((at, word))
    return out


def groups(tokens, count, manual=True):
    """Split (time, text) tokens into caption groups; '|' forces a break."""
    result, current = [], []
    explicit = manual and any('|' in text for _, text in tokens)
    for timestamp, text in tokens:
        for part in re.findall(r'\||[^ \t\n|]+', text):
            if part == '|':
                if explicit and current:
                    result.append(current)
                    current = []
                continue
            current.append((timestamp, part))
            if not explicit and len(current) >= count:
                result.append(current)
                current = []
    if current:
        result.append(current)
    return result


def _syllables(word):
    return max(1, len(VOWELS.findall(word)))


def estimate_words(start, end, text):
    """Line-only fallback: spread words by syllable weight over a plausible span."""
    words = [w for _, w in attach_punctuation([(0, w) for w in text.replace('|', ' | ').split()])]
    real = [w for w in words if w != '|']
    if not real:
        return []
    weights = [_syllables(w) for w in real]
    # Sung syllables average ~0.3 s; don't stretch a short line over a long gap.
    span = max(.2, min(end - start, sum(weights) * .32 + .4))
    total, consumed, out, index = sum(weights), 0, [], 0
    for word in words:
        if word == '|':
            out.append((None, '|'))
            continue
        out.append((start + span * consumed / total, word))
        consumed += weights[index]
        index += 1
    # Keep '|' markers attached to the following word's time.
    fixed = []
    for i, (t, w) in enumerate(out):
        if t is None:
            following = next((x for x, _ in out[i + 1:] if x is not None), start)
            t = following
        fixed.append((t, w))
    return fixed


@dataclass
class Track:
    cues: list = field(default_factory=list)   # (start, end, text)
    starts: list = field(default_factory=list)
    music: list = field(default_factory=list)  # (start, end) instrumental gaps
    word_times: list = field(default_factory=list)
    # Whole lines for karaoke mode: (shown_from, start, end, [(time, word), ...])
    lines: list = field(default_factory=list)
    line_starts: list = field(default_factory=list)

    def line_at(self, position):
        """Index into ``lines`` of the line shown at ``position``, or None."""
        index = bisect.bisect_right(self.line_starts, position) - 1
        if index >= 0 and position < self.lines[index][2]:
            return index
        return None

    def at(self, position):
        """Caption text at ``position``; '' when nothing is sung."""
        index = bisect.bisect_right(self.starts, position) - 1
        if index >= 0 and position < self.cues[index][1]:
            return self.cues[index][2]
        return ''

    def in_music(self, position):
        index = bisect.bisect_right(self.music_starts, position) - 1
        return index >= 0 and position < self.music[index][1]

    @property
    def music_starts(self):
        cached = self.__dict__.get('_music_starts')
        if cached is None or len(cached) != len(self.music):
            cached = self.__dict__['_music_starts'] = [start for start, _ in self.music]
        return cached

    def next_event(self, position):
        """The first time after ``position`` at which what is shown can change
        (a caption, karaoke line or (MUSIC) starts or ends), or None."""
        events = self.__dict__.get('_events')
        if events is None:
            times = set(self.starts) | {end for _, end, _ in self.cues}
            times |= {t for span in self.music for t in span}
            times |= {t for line in self.lines for t in line[:3]}
            events = self.__dict__['_events'] = sorted(times)
        index = bisect.bisect_right(events, position + 1e-6)
        return events[index] if index < len(events) else None

    def next_change(self, position):
        index = bisect.bisect_right(self.starts, position)
        return self.starts[index] if index < len(self.starts) else None


def build(lines, duration, count=2, manual=True, upper=True):
    """lines: parse_lrc rows. duration: track length in seconds (0 if unknown)."""
    rows = sorted(lines, key=lambda r: r[0])
    raw = []  # (start, explicit_end_or_None, text, group_index)
    line_rows = []  # [start, end, words]
    for index, (start, text, words) in enumerate(rows):
        if not text:
            continue
        following = next((r for r in rows[index + 1:]), None)
        boundary = following[0] if following else (duration if duration > start else start + 6)
        end_marker = following[0] if following and not following[1] else None
        tokens = words or estimate_words(start, boundary, text)
        if not any(w != '|' for _, w in tokens):
            continue
        if words and '|' in text:
            # Re-insert manual breaks from the plain body into timed tokens.
            tokens, timed = [], iter(words)
            for part in text.replace('|', ' | ').split():
                if part == '|':
                    tokens.append((tokens[-1][0] if tokens else start, '|'))
                else:
                    tokens.append(next(timed, (start, part)))
        tokens = attach_punctuation(tokens)
        sung = [(at, w.upper() if upper else w) for at, w in tokens if w != '|']
        if sung:
            line_rows.append([sung[0][0], None, sung])
        for group in groups(tokens, count, manual):
            for i, (at, _) in enumerate(group):
                caption = ' '.join(w for _, w in group[:i + 1])
                raw.append([at, None, caption.upper() if upper else caption])
        if raw:
            last_word = max(t for t, _ in tokens)
            raw[-1][1] = end_marker if end_marker is not None else min(boundary, last_word + WORD_TIMEOUT)
            if sung:
                line_rows[-1][1] = raw[-1][1]
    raw.sort(key=lambda r: r[0])
    cues, music = [], []
    for i, (start, end, text) in enumerate(raw):
        nxt = raw[i + 1][0] if i + 1 < len(raw) else (duration if duration > start else start + WORD_TIMEOUT)
        stop = nxt if end is None else min(end, nxt) if end > start else nxt
        if nxt - stop < HOLD_GAP:
            stop = nxt  # short pause: keep showing the caption
        elif i + 1 < len(raw) or duration > stop:
            music.append((stop, nxt))
        if cues and abs(cues[-1][0] - start) < 1e-6:
            cues[-1] = (start, stop, text)
        else:
            cues.append((start, stop, text))
    if raw and raw[0][0] >= HOLD_GAP:
        music.insert(0, (0.0, raw[0][0]))
    word_times = sorted({t for line in rows for t, _ in line[2]})
    lines = karaoke_lines(line_rows, duration)
    return Track(cues, [c[0] for c in cues], music, word_times, lines, [line[0] for line in lines])


def karaoke_lines(rows, duration):
    """Whole lines with the time each is shown from: up to LINE_LEAD early
    when the screen is free, so the line can be read before it is sung."""
    rows = sorted(rows, key=lambda r: r[0])
    out = []
    for i, (start, end, words) in enumerate(rows):
        following = rows[i + 1][0] if i + 1 < len(rows) else None
        if end is None or end <= start:
            end = following if following is not None else (duration if duration > start else start + WORD_TIMEOUT)
        if following is not None:
            end = min(end, following)
            if following - end < HOLD_GAP:
                end = following  # short pause: keep the line up
        shown = max(start - LINE_LEAD, out[-1][2] if out else 0.0)
        out.append((min(shown, start), start, end, words))
    return out
