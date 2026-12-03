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
