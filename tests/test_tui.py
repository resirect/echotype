"""The terminal mode's screen (echotype --terminal)."""
import re

import pytest

pytest.importorskip('gi')

from echotype import captions, tui  # noqa: E402

PLAIN = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')


def song_with(rows):
    song = tui.Song({'xesam:title': 'Title', 'xesam:artist': ['Artist'], 'mpris:length': 60_000_000})
    song.track = captions.build(rows, 60.0, 2, True, upper=False)
    return song


ROWS = [(2.0, 'one two three', [(2.0, 'one'), (2.5, 'two'), (3.0, 'three')]),
        (5.0, 'four five', [(5.0, 'four'), (5.5, 'five')]),
        (8.0, 'six seven', [(8.0, 'six'), (8.5, 'seven')])]
SUNG = '\x1b[1m'


def test_sung_words_are_highlighted_and_the_screen_fits():
    rows = tui.screen(song_with(ROWS), 5.6, True, 'MPV', (40, 12), SUNG)
    assert len(rows) == 12
    assert all(tui.width_of(PLAIN.sub('', row)) <= 40 for row in rows)
    line = next(row for row in rows if 'four' in row)
    assert SUNG + 'four' in line and SUNG + 'five' in line
    assert PLAIN.sub('', rows[0]).startswith('Title — Artist') and rows[0].rstrip('\x1b[0m').endswith('MPV')
    assert '0:05' in rows[-2] and '1:00' in rows[-2]


def test_words_not_yet_sung_are_plain():
    rows = tui.screen(song_with(ROWS), 5.2, True, '', (40, 12), SUNG)
    line = next(row for row in rows if 'five' in row)
    assert SUNG + 'four' in line and SUNG + 'five' not in line


def test_long_lines_wrap_and_wide_characters_count_double():
    assert tui.width_of('歌词') == 4
    words = [(float(i), 'word%d' % i) for i in range(12)]
    wrapped = tui.wrap(words, 20)
    assert len(wrapped) > 1 and all(tui.width_of(' '.join(w for _, w in row)) <= 20 for row in wrapped)
    assert tui.clip('abcdefgh', 5) == 'abcd…'


def test_messages_without_lyrics_or_player():
    assert any('Nothing is playing' in row for row in tui.screen(None, 0, False, '', (40, 10), SUNG))
    song = tui.Song({'xesam:title': 'Title'})
    song.status = 'No lyrics found'
    assert any('No lyrics found' in row for row in tui.screen(song, 0, True, '', (40, 10), SUNG))


def test_keys():
    assert list(tui.Terminal.keys(b' q\x1b[C\x1b[D\x1bOC\x1b[A\x1b')) == [' ', 'q', 'right', 'left', 'right', 'esc']
