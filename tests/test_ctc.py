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


def load_worker():
    """The worker imports its neighbours by path, as it does in the pack."""
    import importlib.util
    import sys
    from pathlib import Path
    here = Path(__file__).resolve().parent.parent / 'echotype' / 'align'
    sys.path.insert(0, str(here))
    try:
        spec = importlib.util.spec_from_file_location('echotype_worker', here / 'worker.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(here))


class FakeModel:
    """Frames depend only on their own 400-sample window, like a model whose
    context is fully inside each chunk's padding."""
    labels = ['-', 'a', 'b']

    def __init__(self, worker):
        self.calls = []
        self.aligner = object.__new__(worker.Aligner)
        self.aligner.labels, self.aligner.chunks = self.labels, {}
        self.aligner.emissions = self.emissions

    def emissions(self, audio):
        self.calls.append(len(audio))
        frames = (len(audio) - 400) // 320 + 1
        mean = np.array([audio[i * 320:i * 320 + 400].mean() for i in range(frames)])
        return np.stack([mean, -mean, mean * 2], axis=1)


def test_emission_windows_match_the_whole_song_computed_once():
    worker = load_worker()
    rate, hop = worker.RATE, worker.HOP
    song = np.random.default_rng(1).standard_normal(int(rate * 47.3)).astype(np.float32)
    whole = FakeModel(worker).emissions(song)
    fake = FakeModel(worker)
    for start, end in ((0, 5), (3.21, 9.9), (18.5, 23.7), (39.0, 47.3), (19.99, 40.01), (46.0, 60)):
        logp, offset = fake.aligner.window(song, start, end)
        first = int(np.ceil(start * rate / hop))
        assert offset == pytest.approx(first * hop / rate)
        assert len(logp) == min(int(end * rate / hop), len(whole)) - first
        np.testing.assert_allclose(logp, whole[first:first + len(logp)], rtol=1e-5, atol=1e-6)
    # Each 20 s chunk ran once, however many windows used it.
    assert len(fake.calls) == 3


def _sysfs(tmp_path, cores=None, capacity=None, core_ids=None):
    if cores:
        (tmp_path / 'cpu_core').mkdir(parents=True)
        (tmp_path / 'cpu_core' / 'cpus').write_text(cores + '\n')
    for cpu, value in (capacity or {}).items():
        folder = tmp_path / 'system' / 'cpu' / ('cpu%d' % cpu)
        folder.mkdir(parents=True)
        (folder / 'cpu_capacity').write_text('%d\n' % value)
    for cpu, core in (core_ids or {}).items():
        folder = tmp_path / 'system' / 'cpu' / ('cpu%d' % cpu) / 'topology'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'core_id').write_text('%d\n' % core)
    tmp_path.mkdir(parents=True, exist_ok=True)
    return str(tmp_path)


def test_threads_use_only_performance_cores(tmp_path):
    worker = load_worker()
    assert worker._cpu_list('0-3,8,10-11') == {0, 1, 2, 3, 8, 10, 11}
    # Intel hybrid without hyper-threading: 4 performance cores of 12
    root = _sysfs(tmp_path / 'a', cores='0-3')
    assert worker.default_threads(root, allowed=range(12)) == 4
    # with hyper-threading: 8 threads on 4 physical performance cores
    root = _sysfs(tmp_path / 'b', cores='0-7', core_ids={i: i // 2 for i in range(8)})
    assert worker.default_threads(root, allowed=range(16)) == 4
    # ARM big.LITTLE
    root = _sysfs(tmp_path / 'c', capacity={0: 400, 1: 400, 2: 400, 3: 400, 4: 1024, 5: 1024})
    assert worker.performance_cpus(root) == {4, 5} and worker.default_threads(root, allowed=range(6)) == 2
    # all cores alike, or limited to the performance cores already: all but one
    root = _sysfs(tmp_path / 'd', capacity={0: 1024, 1: 1024})
    assert worker.performance_cpus(root) is None
    assert worker.default_threads(root, allowed=range(8)) == 7
    assert worker.default_threads(_sysfs(tmp_path / 'e', cores='0-3'), allowed=range(4)) == 3
