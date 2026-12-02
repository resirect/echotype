"""The caption clock against players that report Position in different ways."""
import pytest

gi = pytest.importorskip('gi')     # the player talks D-Bus through Gio
gi.require_version('Gio', '2.0')
from echotype.player import Player  # noqa: E402


def run(report, seconds=30.0, poll=1.0, start=100.0):
    """Play for *seconds* of real time; report(true_pos) gives what the player
    says. Returns the worst error and the number of backward jumps."""
    p = Player('org.mpris.MediaPlayer2.test')
    p.status = 'Playing'
    p.set_anchor(0.0, start)
    worst, backs, shown, t = 0.0, 0, 0.0, 0.0
    step = poll / 4
    while t < seconds:
        t += step
        now = start + t
        on_second = abs(t / poll - round(t / poll)) < 1e-9
        if on_second or p.coarse:   # as PlayerWatcher._poll does
            p.take_sample(report(t), now)
        pos = p.anchor_pos + (now - p.anchor_t) * p.rate
        if pos < shown - .05:
            backs += 1
        shown = pos
        if t > 5:
            worst = max(worst, abs(pos - t))
    return worst, backs


def test_player_that_pushes_position_every_two_seconds():
    # As some players do: the value is exact when pushed, then stands still.
    worst, backs = run(lambda t: 2 * int(t / 2))
    assert backs == 0
    assert worst < .3, worst


def test_player_with_exact_position_is_unchanged():
    worst, backs = run(lambda t: t)
    assert worst < .01 and backs == 0


def test_far_jump_back_without_seeked_is_taken_at_once():
    p = Player('org.mpris.MediaPlayer2.test')
    p.status = 'Playing'
    p.set_anchor(60.0, 0.0)
    p.take_sample(10.0, 1.0)
    assert abs(p.anchor_pos - 10.0) < 1e-9


def test_small_lasting_lag_is_followed_after_a_while():
    # A player that really is 1 s behind the clock (e.g. it stalled briefly).
    p = Player('org.mpris.MediaPlayer2.test')
    p.status = 'Playing'
    p.set_anchor(0.0, 0.0)
    for i in range(1, 5):
        p.take_sample(i - 1.0, float(i))
    pos = p.anchor_pos + (4.0 - p.anchor_t)
    assert abs(pos - 3.0) < 1e-6
