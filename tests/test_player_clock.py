"""Following a player's own clock (PlayerClock1, docs/PLAYER_CLOCK.md)."""
import time

import pytest

gi = pytest.importorskip('gi')     # the player talks D-Bus through Gio
gi.require_version('Gio', '2.0')
from echotype import player as P  # noqa: E402

TRACK = '/test/Track/1'


def watcher():
    """A PlayerWatcher without a bus, following one playing player."""
    w = P.PlayerWatcher.__new__(P.PlayerWatcher)
    w.changes, w.requests = [], []
    w.on_change = w.changes.append
    w.pinned, w.players, w.skipped, w.revision, w.ticks = '', {}, set(), 0, 0
    w._request_position = w.requests.append
    p = P.Player(P.PREFIX + 'test')
    p.status = 'Playing'
    p.metadata = {'mpris:trackid': TRACK}
    p.has_clock = True
    p.owner = ':1.5'
    w.players[p.name] = w.active = p
    return w, p


def clock(position, at=None, playing=True, generation=1, track=TRACK, rate=1.0):
    at = time.monotonic() if at is None else at
    return {'position': int(position * 1e6), 'time': int(at * 1e6), 'rate': rate, 'playing': playing,
            'generation': generation, 'track_id': track, 'duration': 4_000_000, 'url': 'file:///x',
            'latency': 5000}


def test_position_follows_the_formula():
    w, p = watcher()
    w._use_clock(p, clock(10.0, at=time.monotonic() - 2.0))
    assert p.raw_position() == pytest.approx(12.0, abs=.01)
    w._use_clock(p, clock(30.0, at=time.monotonic() - 2.0, playing=False))
    assert p.raw_position() == pytest.approx(30.0)      # paused: stands still


def test_no_speaker_check_and_no_correction():
    w, p = watcher()
    p.learned['track'] = .3
    w._use_clock(p, clock(1.0))
    p.sync_reset('track')
    assert p.sync_event is None and p.correction == 0.0
    assert p.position() == pytest.approx(p.raw_position(), abs=.001)


def test_clock_for_another_track_waits_for_its_metadata():
    w, p = watcher()
    w._use_clock(p, clock(5.0))
    w._use_clock(p, clock(0.0, generation=2, track='/test/Track/2'))
    assert p.pending_clock is not None
    assert p.clock_track == TRACK                       # not used yet
    w._apply(p, {'Metadata': {'mpris:trackid': '/test/Track/2'}})
    assert p.clock_track == '/test/Track/2' and p.pending_clock is None
    assert p.raw_position() < .5
    assert 'track' in w.changes and 'seek' not in w.changes


def test_heartbeat_is_not_a_seek_but_a_jump_is():
    w, p = watcher()
    now = time.monotonic()
    w._use_clock(p, clock(10.0, at=now))
    w._use_clock(p, clock(15.002, at=now + 5.0))        # heartbeat, 2 ms drift
    assert w.changes == []
    w._use_clock(p, clock(60.0))                         # a seek finished
    assert w.changes == ['seek'] and w.revision == 1


def test_same_track_again_counts_as_a_seek():
    w, p = watcher()
    w._use_clock(p, clock(3.9, generation=4))
    w._use_clock(p, clock(3.95, generation=5))          # restarted (repeat one)
    assert w.changes == ['seek']


class Params:
    def __init__(self, *values):
        self.values = values

    def unpack(self):
        return self.values


def test_no_polling_while_the_clock_runs_and_back_to_polling_when_it_stops():
    w, p = watcher()
    w._use_clock(p, clock(1.0))
    w._poll()
    assert w.requests == []
    p.clock_received = time.monotonic() - P.CLOCK_QUIET - 1
    w._poll()
    assert not p.has_clock and p.clock is None and w.requests == [p]
    assert p.raw_position() == pytest.approx(1.0, abs=.1)   # carries on from the last clock
    w._clock_changed(None, p.owner, None, None, None, Params(clock(2.0)))
    assert p.has_clock and p.raw_position() == pytest.approx(2.0, abs=.05)


def test_mpris_seeked_does_not_move_a_clock_player():
    w, p = watcher()
    w._use_clock(p, clock(10.0))
    w._seeked(None, p.owner, None, None, None, Params(99_000_000))
    assert p.raw_position() == pytest.approx(10.0, abs=.05)


def test_long_pause_then_play_keeps_the_clock():
    w, p = watcher()
    w._use_clock(p, clock(5.0))
    w._apply(p, {'PlaybackStatus': 'Paused'})
    p.clock_received -= 600                              # paused ten minutes, no heartbeats
    w._apply(p, {'PlaybackStatus': 'Playing'})           # MPRIS says so before the new clock
    w._poll()
    assert p.has_clock and w.requests == []
