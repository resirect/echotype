"""Translations, keyboard layouts, the per-player offset, karaoke lines and the log."""
import ast
import re
from pathlib import Path

import pytest

from echotype import captions, i18n, log

ROOT = Path(__file__).resolve().parent.parent
SPEC = re.compile(r'%[-+ #0]*\d*(?:\.\d+)?[sdf%]')


def test_parse_po_handles_continuations_fuzzy_and_plurals():
    entries = i18n.parse_po('\n'.join([
        'msgid ""', 'msgstr ""', '"Language: ru\\n"', '',
        'msgid "Hello "', '"world"', 'msgstr "Привет, "', '"мир"', '',
        '#, fuzzy', 'msgid "Unsure"', 'msgstr "Неточно"', '',
        'msgid "Empty"', 'msgstr ""', '',
        'msgid "%d song"', 'msgid_plural "%d songs"',
        'msgstr[0] "%d песня"', 'msgstr[1] "%d песни"', 'msgstr[2] "%d песен"', '']))
    assert entries['Hello world'] == 'Привет, мир'
    assert 'Unsure' not in entries and 'Empty' not in entries
    assert entries[('%d song', '%d songs')] == ['%d песня', '%d песни', '%d песен']


@pytest.mark.parametrize('environment, expected', [
    ({'LANG': 'ru_RU.UTF-8'}, 'ru'),
    ({'LANG': 'de_DE.UTF-8'}, 'en'),
    ({'LANGUAGE': 'uk:ru', 'LANG': 'uk_UA.UTF-8'}, 'ru'),
    ({'LC_ALL': 'en_US.UTF-8', 'LANG': 'ru_RU.UTF-8'}, 'en'),
    ({'LC_MESSAGES': 'ru_RU.UTF-8', 'LANG': 'en_US.UTF-8'}, 'ru'),
    ({}, 'en'),
])
def test_system_language(monkeypatch, environment, expected):
    for variable in ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES', 'LANG'):
        monkeypatch.delenv(variable, raising=False)
    for variable, value in environment.items():
        monkeypatch.setenv(variable, value)
    assert i18n.system_language() == expected


def test_russian_plurals():
    rule = i18n.PLURALS['ru']
    assert [rule(n) for n in (1, 2, 5, 11, 12, 21, 22, 25, 111, 104)] == [0, 1, 2, 2, 2, 0, 1, 2, 2, 1]


def test_russian_is_complete_and_keeps_formats():
    """Every marked string is translated, with the same %-placeholders and the
    same leading/trailing spaces and line breaks (they are glued to other text)."""
    marked = set()
    for path in (ROOT / 'echotype').rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == '_'
                    and node.args and isinstance(node.args[0], ast.Constant)):
                marked.add(node.args[0].value)
    entries = i18n.parse_po((i18n.LOCALE_DIR / 'ru.po').read_text(encoding='utf-8'))
    missing = sorted(marked - set(entries))
    assert not missing, 'run tools/update_po.py and translate: %s' % missing[:5]
    for source, translated in entries.items():
        if not source or isinstance(source, tuple):
            continue
        assert sorted(SPEC.findall(source)) == sorted(SPEC.findall(translated)), source
        assert source[:1].isspace() == translated[:1].isspace(), source
        assert source[-1:].isspace() == translated[-1:].isspace(), source
        assert source.count('\n') == translated.count('\n'), source


def test_switching_language():
    try:
        assert i18n.load('ru') == 'ru'
        assert i18n._('(MUSIC)') == '(МУЗЫКА)'
        assert i18n._('not a known string') == 'not a known string'
        assert i18n.load('en') == 'en'
        assert i18n._('(MUSIC)') == '(MUSIC)'
    finally:
        i18n.load('en')


class FakeDisplay:
    """Two layouts: group 0 Russian, group 1 US; keycode 24 is Й/Q, 34 is Х/[."""
    KEYS = {24: ('Cyrillic_shorti', 'q'), 34: ('Cyrillic_ha', 'bracketleft')}

    def translate_key(self, keycode, state, group):
        from gi.repository import Gdk
        names = self.KEYS.get(keycode)
        if not names or group > 1:
            return (False, 0, 0, 0, 0)
        return (True, Gdk.keyval_from_name(names[group]), group, 0, 0)


@pytest.mark.parametrize('keycode, typed, expected', [
    (24, 'Cyrillic_shorti', 'q'), (34, 'Cyrillic_ha', 'bracketleft'), (24, 'q', 'q')])
def test_shortcuts_work_on_a_russian_layout(keycode, typed, expected):
    pytest.importorskip('gi')
    import gi
    gi.require_version('Gdk', '4.0')
    gi.require_version('Gtk', '4.0')
    from gi.repository import Gdk
    from echotype.ui.window import CaptionWindow

    class Window:
        def get_display(self):
            return FakeDisplay()
    keyval = CaptionWindow.latin_keyval(Window(), Gdk.keyval_from_name(typed), keycode, 0)
    assert Gdk.keyval_name(keyval) == expected


def test_player_names():
    pytest.importorskip('gi')
    from echotype.player import player_name
    assert player_name('music_player') == 'Music Player'
    assert player_name('vlc') == 'VLC'
    assert player_name('spotify') == 'Spotify'


def test_karaoke_lines_show_early_only_when_the_screen_is_free():
    track = captions.build([
        (5.0, 'hello there world', []),
        (8.0, 'second line here', [(8.0, 'second'), (8.5, 'line'), (9.0, 'here')]),
        (20.0, 'after a break', []),
    ], 60, count=2)
    first, second, third = track.lines
    assert first[0] == pytest.approx(5.0 - captions.LINE_LEAD) and first[1] == 5.0
    assert second[0] == 8.0                       # the first line is still up until then
    assert [w for _t, w in second[3]] == ['SECOND', 'LINE', 'HERE']
    assert third[0] == pytest.approx(20.0 - captions.LINE_LEAD)
    assert track.line_at(4.0) is None and track.line_at(4.5) == 0
    assert track.line_at(8.2) == 1 and track.line_at(19.5) == 2


def test_karaoke_sweep():
    pytest.importorskip('gi')
    from echotype.ui import render
    words = [(1.0, 'A'), (2.0, 'B'), (6.0, 'C')]
    assert render.sweep(words, .5, 8.0) == (-1, 0.0)
    assert render.sweep(words, 1.5, 8.0) == (0, pytest.approx(.5))
    index, done = render.sweep(words, 2.6, 8.0)   # long gap after B: swept in MAX_WORD
    assert index == 1 and done == pytest.approx(.6 / render.MAX_WORD)
    assert render.sweep(words, 9.0, 8.0) == (2, 1.0)


def test_log_marks_an_unclean_exit(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path))
    monkeypatch.setattr(log, '_state', {'running': None, 'crashed_before': False, 'fault': None, 'lock': None})
    handlers = list(log.LOGGER.handlers)
    try:
        log.setup('test')
        assert not log.crashed_before()
        log.LOGGER.info('hello from the test')
        log.finish()
        assert 'hello from the test' in log.tail()
        (tmp_path / 'echotype' / 'running').write_text('1')   # as if the last run died
        monkeypatch.setattr(log, '_state', {'running': None, 'crashed_before': False, 'fault': None, 'lock': None})
        log.setup('test')
        assert log.crashed_before()
        log.finish()
        # A second start while one runs: no crash reported, marker left alone.
        monkeypatch.setattr(log, '_state', {'running': None, 'crashed_before': False, 'fault': None, 'lock': None})
        log.setup('test')
        first = dict(log._state)
        monkeypatch.setattr(log, '_state', {'running': None, 'crashed_before': False, 'fault': None, 'lock': None})
        log.setup('test')
        assert not log.crashed_before()
        log.finish()
        assert (tmp_path / 'echotype' / 'running').exists()
        monkeypatch.setattr(log, '_state', first)
        log.finish()
        assert not (tmp_path / 'echotype' / 'running').exists()
    finally:
        for handler in log.LOGGER.handlers[:]:
            if handler not in handlers:
                log.LOGGER.removeHandler(handler)
                handler.close()
        import faulthandler
        import sys
        import threading
        faulthandler.disable()
        sys.excepthook = sys.__excepthook__
        threading.excepthook = threading.__excepthook__


def test_scrub_removes_song_paths_urls_and_home():
    home = str(Path.home())
    text = log.scrub('\n'.join([
        "[Errno 2] No such file or directory: '%s/Music/Artist - Song Title.flac'" % home,
        'File "%s/.local/lib/python3/site-packages/echotype/app.py", line 5' % home,
        'Error opening /run/media/disk/Music/Artist - Song Title.mp3: bad',
        'from aligned · file Artist - Song (live).lrc · cached',
        'decode failed for file:///home/x/Music/a%20b.mp3 at https://lrclib.net/api/get?track_name=Secret',
        'player clock +0.42 s, step 1/3 · Separating vocals',
    ]))
    for secret in ('Artist', 'Song Title', 'Secret', 'a%20b', home + '/'):
        assert secret not in text
    assert '~/.local/lib/python3/site-packages/echotype/app.py' in text
    assert 'Error opening <path>: bad' in text and 'from aligned · file · cached' in text
    assert 'https://lrclib.net/…' in text and 'step 1/3 · Separating vocals' in text
