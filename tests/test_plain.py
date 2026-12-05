"""Lyrics without timing: found, kept apart from timed ones, and placed in the song."""
import importlib.util
import sys
from pathlib import Path

import numpy as np

from echotype import lrc, providers

ROOT = Path(__file__).resolve().parent.parent


def test_plain_lines_skip_tags_headings_and_blanks():
    text = '[ar:Someone]\n[ti:Song]\n\n[Chorus]\nFirst line here\n  second   line \n...\n(ooh)\n'
    assert lrc.plain_lines(text) == ['First line here', 'second line', '(ooh)']
    assert lrc.timing_kind(text) == 'none'
    assert lrc.plain_lines('[00:01.00]timed\n') == []
    assert lrc.split_bilingual(text) == text


def test_plain_lyrics_only_when_nothing_is_timed(monkeypatch, tmp_path):
    monkeypatch.setattr(providers, '_cache_path', lambda metadata: tmp_path / 'cache.json')
    plain = providers.Result('one line\nanother\n', 'LRCLIB · plain')
    timed = providers.Result('[00:01.00]one line\n', 'NetEase')
    assert plain.plain and not timed.plain
    assert not providers.Result('', 'LRCLIB · instrumental', True).plain
    metadata = {'xesam:title': 'Song', 'xesam:artist': ['Someone'], 'mpris:length': 180_000_000}

    def run(*results):
        def make(result):
            def provider(*_args):
                return result
            return provider
        monkeypatch.setattr(providers, 'lrclib', make(results[0]))
        monkeypatch.setattr(providers, 'netease', make(results[1]))
        monkeypatch.setattr(providers, 'better_lyrics', make(results[2]))
        (tmp_path / 'cache.json').unlink(missing_ok=True)
        return providers.fetch(metadata, community=True, budget=2)
    assert run(plain, timed, None).source == 'NetEase'
    assert run(plain, None, None).source == 'LRCLIB · plain'


def load_worker():
    spec = importlib.util.spec_from_file_location('worker_for_test', ROOT / 'echotype/align/worker.py')
    try:
        worker = importlib.util.module_from_spec(spec)
        sys.modules['worker_for_test'] = worker
        spec.loader.exec_module(worker)
    finally:
        sys.modules.pop('worker_for_test', None)
    return worker


def test_place_plain_follows_the_words():
    """Each line starts where the forced path reaches its first letter."""
    worker = load_worker()
    labels = ['-', '|', 'A', 'B']
    frames = 300  # 6 s at 20 ms
    logp = np.full((frames, 4), np.log(1e-3))
    logp[:, 0] = np.log(.99)
    for letter, at in (('A', 50), ('B', 51), ('B', 200), ('A', 201)):  # "AB" at 1.0 s, "BA" at 4.0 s
        logp[at] = np.log(1e-3)
        logp[at, labels.index(letter)] = np.log(.99)

    class Fake:
        index = {c: i for i, c in enumerate(labels)}
        sep, blank = 1, 0

        def chars(self, word):
            return [c for c in word.upper() if c in 'AB']

        def window(self, source, start, end):
            return logp, 0.0
    rows = worker.place_plain(['ab', 'ba'], np.zeros(frames * worker.HOP, np.float32), Fake())
    assert [(round(t, 2), b) for t, b, _w in rows] == [(1.0, 'ab'), (4.0, 'ba')]


def test_a_letter_stranded_in_an_intro_does_not_start_the_line():
    """The path can take a line's first letter from noise in a long intro;
    the line starts where most of its letters are."""
    worker = load_worker()
    rate = worker.RATE
    song = np.zeros(40 * rate, np.float32)
    song[int(1.5 * rate):int(4 * rate)] = .02    # faint bleed in the intro
    song[15 * rate:19 * rate] = .3               # the line, sung
    song[int(9.8 * rate):11 * rate] = .3         # another line, sung; a quiet solo follows
    assert worker.sung_start([10.0, 10.2, 10.5, 11.0], song) == 10.0                 # ordinary line
    assert worker.sung_start([1.7, 17.0, 17.3, 17.6, 18.0], song) == 17.0            # first letter in the intro
    assert worker.sung_start([2.0, 2.2, 2.5, 3.0, 3.5, 15.4, 15.8, 16.4], song) == 15.4  # most of it there
    assert worker.sung_start([10.0, 10.3, 10.6, 25.0], song) == 10.0                 # last letter in a solo
    assert worker.sung_start([4.0], song) == 4.0
    labels = ['-', '|', 'A', 'B']
    frames = 1100  # 22 s at 20 ms
    logp = np.full((frames, 4), np.log(1e-3))
    logp[:, 0] = np.log(.99)
    for letter, at in (('A', 10), ('B', 1000), ('A', 1001), ('B', 1002), ('B', 1050), ('A', 1051)):  # noise at 0.2 s
        logp[at] = np.log(1e-3)
        logp[at, labels.index(letter)] = np.log(.99)

    class Fake:
        index = {c: i for i, c in enumerate(labels)}
        sep, blank = 1, 0

        def chars(self, word):
            return [c for c in word.upper() if c in 'AB']

        def window(self, source, start, end):
            return logp, 0.0
    vocals = np.zeros(frames * worker.HOP, np.float32)
    vocals[int(19.5 * worker.RATE):int(21.5 * worker.RATE)] = .3  # the singing; the intro is silent
    rows = worker.place_plain(['abab', 'ba'], vocals, Fake())
    assert [round(t, 2) for t, _b, _w in rows] == [20.0, 21.0]


def test_one_pasted_line_is_not_lyrics():
    """Ctrl+V with a link or a word in the clipboard keeps the song's lyrics."""
    import pytest
    pytest.importorskip('gi')
    try:
        from echotype.ui.window import CaptionWindow
    except (ImportError, ValueError) as error:
        pytest.skip('GTK 4 / libadwaita missing: %s' % error)
    from types import SimpleNamespace
    used = []
    win = SimpleNamespace(demo=True, song=None, with_header=lambda text, source: text,
                          aligner=SimpleNamespace(failed_marker=lambda key: SimpleNamespace(
                              unlink=lambda missing_ok: None)),
                          use_lyrics=lambda song, text, source: used.append(text))
    song = SimpleNamespace(key='k', metadata={})
    win.song = song
    assert not CaptionWindow.take_lyrics(win, song, 'https://example.org/some-page', 'pasted lyrics')
    assert not CaptionWindow.take_lyrics(win, song, '[ar:x]\n', 'pasted lyrics')
    assert CaptionWindow.take_lyrics(win, song, 'first line\nsecond line\n', 'pasted lyrics')
    assert CaptionWindow.take_lyrics(win, song, '[00:01.00]one timed line\n', 'pasted lyrics')
    assert len(used) == 2


def test_refine_starts_moves_only_agreeing_lines(monkeypatch):
    """Line stamps move to the whole-song placement where the two agree; a line
    the placement put far away keeps its stamp, and word-timed lines are left alone."""
    worker = load_worker()
    placed = {'one': 10.3, 'two': 20.0, 'three': 26.0}
    monkeypatch.setattr(worker, 'place_plain', lambda bodies, vocals, aligner: [
        (placed[b], b, []) for b in bodies])
    rows = [(10.0, 'one', []), (14.0, '', []), (21.5, 'two', []), (30.0, 'three', []),
            (40.0, 'four', [(40.0, 'four')])]
    out = worker.refine_starts(rows, None, None, agree=1.0)
    assert out == [(10.3, 'one', []),       # 0.3 s apart: moved
                   (14.0, '', []),
                   (21.5, 'two', []),       # 1.5 s apart: kept
                   (30.0, 'three', []),     # 4 s apart: kept
                   (40.0, 'four', [(40.0, 'four')])]
    assert worker.refine_starts(rows, None, None, agree=2.0)[2] == (20.0, 'two', [])
    assert worker.refine_starts(rows[:1], None, None) == rows[:1]


def test_mix_pass_only_with_a_graphics_card():
    from types import SimpleNamespace
    worker = load_worker()
    vocals, mix = np.zeros(4), np.ones(4)
    assert worker.sources(vocals, mix, SimpleNamespace(device='cpu')) == (vocals,)
    both = worker.sources(vocals, mix, SimpleNamespace(device='cuda'))
    assert len(both) == 2 and both[0] is vocals and both[1] is mix
