"""`echotype` typed alone in a terminal shows the lyrics there; otherwise the window."""
import io

from echotype import start


def test_choice():
    assert start.wants_terminal([], True)
    assert not start.wants_terminal([], False)            # app menu, launcher, `echotype &`
    assert not start.wants_terminal(['--window'], True)
    assert not start.wants_terminal(['--widget'], True)
    assert start.wants_terminal(['-t'], False) and start.wants_terminal(['--terminal'], False)


def test_no_terminal_means_window():
    assert not start.in_foreground_terminal(io.StringIO(), io.StringIO())

    class Broken:
        def isatty(self):
            raise ValueError('closed')
    assert not start.in_foreground_terminal(Broken(), Broken())
