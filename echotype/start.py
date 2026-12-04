"""The `echotype` command: lyrics in the terminal or in a window.

Typed alone in a terminal, it shows the lyrics right there (tui.py). With no
terminal (the app menu, a launcher, autostart), started in the background
(`echotype &`), or with any options, it opens the window (app.py);
`--window` asks for the window from a terminal. Decided before GTK loads, so
the terminal mode also runs without a display.
"""
import os
import sys


def in_foreground_terminal(stdin=None, stdout=None):
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    try:
        if not (stdin and stdout and stdin.isatty() and stdout.isatty()):
            return False
        return os.tcgetpgrp(stdin.fileno()) == os.getpgrp()  # not `echotype &`
    except (OSError, ValueError, AttributeError):
        return False


def wants_terminal(argv, foreground_terminal):
    if '-t' in argv or '--terminal' in argv:
        return True
    return not argv and foreground_terminal


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if wants_terminal(argv, in_foreground_terminal()):
        from .tui import main as terminal
        return terminal()
    from .app import main as window
    return window(argv)
