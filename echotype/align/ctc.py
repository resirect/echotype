"""CTC forced alignment (Viterbi over the blank-interleaved token graph).

Pure numpy so it is testable without torch, and independent of
``torchaudio.functional.forced_align`` (deprecated upstream).
Standalone module: the alignment worker imports it by path.
"""
import numpy as np

NEG = -1e30


def forced_align(log_probs, tokens, blank=0):
    """Best monotonic path of ``tokens`` through ``log_probs`` [T, C].

    Leading/trailing/inter-token blanks absorb silence. Returns one
    ``(start_frame, end_frame_exclusive, score)`` per token, where score is
    the mean posterior probability of the frames assigned to that token.
    Raises ValueError when the audio is too short for the token sequence.
    """
    log_probs = np.asarray(log_probs, dtype=np.float64)
    frames = log_probs.shape[0]
    tokens = list(tokens)
    if not tokens:
        return []
    # A repeated token needs a blank between its copies.
    needed = len(tokens) + sum(a == b for a, b in zip(tokens, tokens[1:]))
    if frames < needed:
        raise ValueError('window too short: %d frames for %d tokens' % (frames, needed))
    ext = np.full(2 * len(tokens) + 1, blank, dtype=np.int64)
    ext[1::2] = tokens
    states = len(ext)
    skip = np.zeros(states, dtype=bool)
    skip[3::2] = ext[3::2] != ext[1:-2:2]
    # Emissions are read one frame at a time: a [T, S] table would take about
    # 1 GB for a whole long song (placing plain lyrics, see worker.place_plain).
    score = np.full(states, NEG)
    score[0], score[1] = log_probs[0, ext[0]], log_probs[0, ext[1]]
    back = np.zeros((frames, states), dtype=np.int8)
    for t in range(1, frames):
        stay = score
        step = np.concatenate(([NEG], score[:-1]))
        jump = np.where(skip, np.concatenate(([NEG, NEG], score[:-2])), NEG)
        best = np.maximum(stay, np.maximum(step, jump))
        back[t] = np.where(best == stay, 0, np.where(best == step, 1, 2))
        score = best + log_probs[t, ext]
    state = states - 1 if score[-1] >= score[-2] else states - 2
    if score[state] <= NEG / 2:
        raise ValueError('no valid alignment path')
    path = np.empty(frames, dtype=np.int64)
    for t in range(frames - 1, -1, -1):
        path[t] = state
        state -= int(back[t, state])
    result = []
    for index in range(len(tokens)):
        hit = np.nonzero(path == 2 * index + 1)[0]
        if not len(hit):  # cannot happen for a valid path; keep shape anyway
            result.append((0, 0, 0.0))
            continue
        probability = float(np.exp(log_probs[hit, tokens[index]]).mean())
        result.append((int(hit[0]), int(hit[-1]) + 1, probability))
    return result


def word_spans(token_spans, word_of_token, words):
    """Fold per-token spans into per-word (start_frame, end_frame, score)."""
    spans = []
    for index in range(words):
        mine = [s for s, owner in zip(token_spans, word_of_token) if owner == index]
        if not mine:
            spans.append(None)
            continue
        spans.append((mine[0][0], mine[-1][1], float(np.mean([s[2] for s in mine]))))
    return spans
