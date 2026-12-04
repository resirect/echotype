"""A speaker check under way survives the same file being announced again
(mpv sends a track's metadata twice: the length follows a moment later)."""
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip('gi')


def test_check_survives_the_same_file_announced_again():
    try:
        from echotype.ui.window import CaptionWindow
    except (ImportError, ValueError) as error:
        pytest.skip('GTK 4 / libadwaita missing: %s' % error)

    def same(current, song):
        return CaptionWindow.same_audio(SimpleNamespace(song=current), song)
    first = SimpleNamespace(audio=Path('/music/a.mp3'))
    again = SimpleNamespace(audio=Path('/music/a.mp3'))
    other = SimpleNamespace(audio=Path('/music/b.mp3'))
    stream = SimpleNamespace(audio=None)
    assert same(first, first) and same(again, first)
    assert not same(other, first) and not same(None, first)
    assert same(stream, stream) and not same(SimpleNamespace(audio=None), stream)


def test_track_announced_twice_loads_once():
    """mpv announces a new file with no length, then again with it: only the
    settled announcement loads (one lyrics lookup, with the real length)."""
    try:
        from gi.repository import GLib
        from echotype.ui.window import CaptionWindow
    except (ImportError, ValueError) as error:
        pytest.skip('GTK 4 / libadwaita missing: %s' % error)

    loaded = []
    player = SimpleNamespace(identity='test', metadata={})
    win = SimpleNamespace(player=player, song=None, settle_timer=None, settings_window=None, prefs=None, refresh_settings=lambda: None,
                          SETTLE_MS=30, load_song=lambda m: loaded.append(m['mpris:length']),
                          finish_capture=lambda: None, refresh_color=lambda: None,
                          update=lambda immediate=False: None, schedule_sync=lambda: None,
                          push_discord=lambda: None, stats=SimpleNamespace(loaded=lambda label: None))
    win._settled = lambda: CaptionWindow._settled(win)
    for length in (0, 60_000_000):
        player.metadata = {'xesam:title': 'Song', 'xesam:url': 'https://example.org/s',
                           'mpris:length': length}
        CaptionWindow.on_player(win, 'track')
    assert loaded == [] and win.settle_timer
    loop = GLib.MainLoop()
    GLib.timeout_add(200, loop.quit)
    loop.run()
    assert loaded == [60_000_000] and win.settle_timer is None
