import numpy as np
import pytest

from echotype.align.ctc import forced_align


def onehot(frames, classes=5, eps=1e-3):
    lp = np.full((len(frames), classes), np.log(eps))
    for t, c in enumerate(frames):
        lp[t, c] = np.log(1 - eps * (classes - 1))
    return lp


def test_finds_token_positions_with_silence_around():
    # blank=0; tokens 1,2 sung at frames 3-4 and 7-8
    lp = onehot([0, 0, 0, 1, 1, 0, 0, 2, 2, 0])
    spans = forced_align(lp, [1, 2])
    assert [(s, e) for s, e, _ in spans] == [(3, 5), (7, 9)]
    assert all(score > .9 for _, _, score in spans)


def test_repeated_tokens_need_blank_and_large_state_count():
    lp = onehot([0, 1, 0, 1, 0] + [0] * 300)
    spans = forced_align(lp, [1, 1])
    assert spans[0][0] == 1 and spans[1][0] == 3
    many = [1, 2] * 80  # >127 states exercises the int8 backpointer fix
    lp = onehot([c for c in many for _ in range(2)] + [0])
    assert len(forced_align(lp, many)) == 160


def test_too_short_raises():
    with pytest.raises(ValueError):
        forced_align(onehot([1]), [1, 1])
