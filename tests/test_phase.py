import random

import pytest


def noise(seconds, seed=1):
    r, out, v = random.Random(seed), [], 0.0
    for i in range(int(seconds * 8000)):
        v = .6 * v + r.uniform(-1, 1)
        out.append(v * 4000)
    return out


def bend(signal, start, count, rate):
    """``count`` samples from ``start`` played ``rate`` times too fast."""
    out = []
    for i in range(count):
        x = start + i * rate
        k = int(x)
        out.append(signal[k] * (1 - x + k) + signal[k + 1] * (x - k))
    return out


@pytest.fixture
def sync():
    pytest.importorskip('gi')
    from echotype import sync
    return sync


def test_phase_shift_survives_bent_speed(sync):
    song = noise(17)
    heard = bend(song, 6 * 8000, 4 * 8000, 1.0004)
    # the player claims 2 s later than what is heard; the reference starts at 40 s
    found = sync.phase_shift(heard, lambda i: 40 + 6 + 2 + i / 8000, song, 40, 6)
    assert found == pytest.approx(2.0, abs=.02)


def test_phase_shift_refuses_unrelated_silent_and_repeated(sync):
    song = noise(17)
    stamp = lambda i: 46 + i / 8000  # noqa: E731
    assert sync.phase_shift(noise(4, 9), stamp, song, 40, 6) is None
    assert sync.phase_shift([0] * 32000, stamp, song, 40, 6) is None
    for bar in (.5, 1, 1.7, 2.5):                        # a loop: every repeat fits equally well
        loop = noise(bar)
        song = (loop * 40)[:17 * 8000]
        assert sync.phase_shift(song[48000:80000], stamp, song, 40, 6) is None, bar
