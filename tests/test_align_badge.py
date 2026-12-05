"""The card in the corner that shows a song is being timed."""
import time
from types import SimpleNamespace

import pytest

pytest.importorskip('gi')


def manager():
    from echotype.align.manager import AlignManager
    m = AlignManager.__new__(AlignManager)
    m.current, m.queue = None, []
    return m


def test_job_state_running_queued_and_none():
    m = manager()
    assert m.job_state('a') is None
    m.current = {'job': {'key': 'a', 'mode': 'align'}, 'last': 'Aligning words', 'progress': .6, 'started': 5.0}
    m.queue = [{'key': 'b', 'mode': 'transcribe', 'queued': 7.0}]
    assert m.job_state('a') == {'mode': 'align', 'running': True, 'stage': 'Aligning words',
                                'progress': .6, 'started': 5.0}
    assert m.job_state('b') == {'mode': 'transcribe', 'running': False, 'stage': '', 'progress': None,
                                'started': 7.0}
    assert m.job_state('c') is None


def badge(job=None, recorder=None, demo=False, song=True):
    try:
        from echotype.ui.window import CaptionWindow
    except (ImportError, ValueError) as error:
        pytest.skip('GTK 4 / libadwaita missing: %s' % error)
    current = SimpleNamespace(key='k') if song else None
    if recorder:
        recorder.song = current
    stub = SimpleNamespace(song=current, demo=demo, recorder=recorder,
                           aligner=SimpleNamespace(job_state=lambda key: job))
    return CaptionWindow.alignment_badge(stub)


def test_badge_shows_stage_percent_and_time():
    title, detail, progress = badge({'mode': 'align', 'running': True, 'stage': 'Aligning words',
                                     'progress': .63, 'started': time.monotonic() - 75})
    assert title == 'Timing the words'
    assert detail.startswith('Aligning words · 63% · 1:1')
    assert progress == .63


def test_badge_while_waiting_and_while_recording():
    title, detail, progress = badge({'mode': 'transcribe', 'running': False, 'stage': '', 'progress': None,
                                     'started': time.monotonic()})
    assert title == 'Writing down the lyrics' and 'waiting' in detail and progress is None
    recorder = SimpleNamespace(error=None, coverage=.4, started=time.monotonic())
    title, detail, progress = badge(recorder=recorder)
    assert title == 'Recording the song to time its words' and detail.startswith('40% heard')


def test_no_badge_without_a_job():
    assert badge(None) is None
    assert badge({'mode': 'align', 'running': True}, song=False) is None
    assert badge({'mode': 'align', 'running': True}, demo=True) is None
