"""Measure how far a player's reported position is from what is audible.

Some players report the position of audio they have *queued*, not what is
coming out of the speakers. Audacious on PipeWire, for example, reports about
1.2 s ahead right after resuming. Its MP3 seeking is also inexact: after a
seek it reports the requested position while playing from up to ~3.5 s
earlier (a fixed error per target, depending on the file), which puts the
captions visibly out of sync.

For a song that is a local file, a check records a few seconds of the
system output (the default sink's monitor, kept in memory only and thrown
away), decodes the same stretch of the file, and finds the time shift that
lines the two up. The result is a correction in seconds to subtract from the
reported position. Pure Python (energy-onset envelopes at 100 Hz, about
10 ms resolution), so it needs no numpy; recording and decoding use
GStreamer, with parec / ffmpeg as fallbacks.
"""
import cmath
import math
import operator
import shutil
import subprocess
import threading
import time

from . import capture

RATE = 8000
FRAME_SECONDS = .01
FRAME = int(RATE * FRAME_SECONDS)
LISTEN = 4.0          # seconds recorded per check
SEARCH = 3.0          # largest correction looked for, either way
SEEK_SEARCH = 6.0     # after a seek: MP3 seeking can land seconds before the target
MIN_SCORE = .45       # envelope stage: normalised correlation of the shortlist
MIN_MARGIN = 1.15     # envelope stage: best peak vs best peak elsewhere (> 0.1 s away)
CANDIDATES = 6        # envelope peaks checked against the waveform
WAVE_WINDOW = .2      # seconds of waveform compared at each check point
WAVE_SLACK = .04      # fine search around a candidate, seconds
PHASE_DECIMATE = 4    # phase correlation runs at RATE / 4: 0.5 ms resolution, about a second of work
PHASE_MIN = 14.0      # its peak, in standard deviations (noise peaks at about 5)
PHASE_MARGIN = 1.5    # its peak vs the best one elsewhere (repeated loops have several)
WAVE_MIN = .6         # waveform correlation needed at every check point


# --- signal helpers (pure Python) -------------------------------------------------
def onset_envelope(samples):
    """Positive change of log energy per 10 ms frame (16-bit ints in)."""
    energies = []
    for start in range(0, len(samples) - FRAME + 1, FRAME):
        chunk = samples[start:start + FRAME]
        power = sum(v * v for v in chunk) / FRAME
        energies.append(math.log(1e-3 + math.sqrt(power) / 32768))
    return [0.0] + [max(0.0, b - a) for a, b in zip(energies, energies[1:])]


def best_shift(recorded, reported, reference, reference_start):
    """Correction c (seconds) maximising the match of ``recorded`` frames,
    stamped with reported positions ``reported``, against ``reference``
    frames that start at ``reference_start``: the audio heard at reported
    position r is the file at r - c. Returns (c, score, margin) or None."""
    n = len(recorded)
    if n < 50 or len(reported) != n:
        return None
    mean = sum(recorded) / n
    rec = [v - mean for v in recorded]
    rec_norm = math.sqrt(sum(v * v for v in rec))
    if rec_norm < 1e-6:
        return None  # silence
    steps = int(SEARCH / FRAME_SECONDS)
    base = [int(round((r - reference_start) / FRAME_SECONDS)) for r in reported]
    scores = []
    for k in range(-steps, steps + 1):
        idx = [b - k for b in base]
        if idx[0] < 0 or idx[-1] >= len(reference) or min(idx) < 0 or max(idx) >= len(reference):
            scores.append(-1.0)
            continue
        ref = [reference[i] for i in idx]
        ref_mean = sum(ref) / n
        ref = [v - ref_mean for v in ref]
        ref_norm = math.sqrt(sum(v * v for v in ref))
        if ref_norm < 1e-6:
            scores.append(-1.0)
            continue
        scores.append(sum(a * b for a, b in zip(rec, ref)) / (rec_norm * ref_norm))
    best = max(range(len(scores)), key=scores.__getitem__)
    far = [s for i, s in enumerate(scores) if abs(i - best) > 10]
    runner_up = max(far) if far else 0.0
    margin = scores[best] / runner_up if runner_up > 0 else float('inf')
    return (best - steps) * FRAME_SECONDS, scores[best], margin


def envelope_peaks(recorded, reported, reference, reference_start, count=CANDIDATES, search=SEARCH):
    """The ``count`` best local maxima of the envelope match, as shifts."""
    n = len(recorded)
    if n < 50:
        return []
    mean = sum(recorded) / n
    rec = [v - mean for v in recorded]
    rec_norm = math.sqrt(sum(v * v for v in rec))
    if rec_norm < 1e-6:
        return []
    steps = int(search / FRAME_SECONDS)
    base = [int(round((r - reference_start) / FRAME_SECONDS)) for r in reported]
    scores = {}
    for k in range(-steps, steps + 1):
        lo, hi = min(base) - k, max(base) - k
        if lo < 0 or hi >= len(reference):
            continue
        ref = [reference[b - k] for b in base]
        ref_mean = sum(ref) / n
        ref = [v - ref_mean for v in ref]
        ref_norm = math.sqrt(sum(v * v for v in ref))
        if ref_norm > 1e-6:
            scores[k] = sum(map(operator.mul, rec, ref)) / (rec_norm * ref_norm)
    peaks = [k for k in scores if scores[k] >= scores.get(k - 1, -2) and scores[k] >= scores.get(k + 1, -2)]
    peaks.sort(key=lambda k: -scores[k])
    return [k * FRAME_SECONDS for k in peaks[:count]]


def _wave_match(seg, reference, center, slack):
    """Best normalised correlation of ``seg`` against ``reference`` placed
    around sample ``center`` (+-slack samples). Returns (score, offset)."""
    n = len(seg)
    seg_norm = math.sqrt(sum(map(operator.mul, seg, seg)))
    if seg_norm < 1e-6:
        return -1.0, 0
    best = (-1.0, 0)
    for lag in range(-slack, slack + 1):
        a = center + lag
        if a < 0 or a + n > len(reference):
            continue
        ref = reference[a:a + n]
        ref_norm = math.sqrt(sum(map(operator.mul, ref, ref)))
        if ref_norm < 1e-6:
            continue
        score = sum(map(operator.mul, seg, ref)) / (seg_norm * ref_norm)
        if score > best[0]:
            best = (score, lag)
    return best


def verify_shift(samples, stamp, reference, reference_start, candidates):
    """Check candidate shifts on the raw waveform at three points of the
    recording. ``stamp(i)`` = reported position when sample i was heard.
    Returns the refined shift, or None if no candidate matches everywhere."""
    n = int(WAVE_WINDOW * RATE)
    slack = int(WAVE_SLACK * RATE)
    points = [int(len(samples) * f) for f in (.25, .5, .75)]
    points = [i for i in points if i + n <= len(samples)]
    if len(points) < 2:
        return None
    best = None
    for shift in candidates:
        scores, shifts = [], []
        for i in points:
            seg = samples[i:i + n]
            heard = stamp(i) - shift
            center = int(round((heard - reference_start) * RATE))
            score, lag = _wave_match(seg, reference, center, slack)
            scores.append(score)
            shifts.append(shift - lag / RATE)
        if min(scores) >= WAVE_MIN and max(shifts) - min(shifts) <= .012:
            refined = sorted(shifts)[len(shifts) // 2]
            if best is None or min(scores) > best[1]:
                best = (refined, min(scores))
    return best[0] if best else None


def _fft(values):
    """In-place-style radix-2 FFT of a power-of-two list."""
    n = len(values)
    bits = n.bit_length() - 1
    order = [0] * n
    for i in range(1, n):
        order[i] = order[i >> 1] >> 1 | (i & 1) << (bits - 1)
    out = [values[i] for i in order]
    size = 1
    while size < n:
        step = cmath.exp(-1j * math.pi / size)
        twiddle = [1 + 0j]
        for _ in range(size - 1):
            twiddle.append(twiddle[-1] * step)
        for start in range(0, n, size * 2):
            middle = start + size
            low = out[start:middle]
            high = list(map(operator.mul, out[middle:middle + size], twiddle))
            out[start:middle] = map(operator.add, low, high)
            out[middle:middle + size] = map(operator.sub, low, high)
        time.sleep(0)  # let the window draw
        size *= 2
    return out


def _decimate(samples):
    k = PHASE_DECIMATE
    return [sum(samples[i:i + k]) for i in range(0, len(samples) - k + 1, k)]


def _repeats(reference, start, length):
    """True if the stretch at ``start`` occurs again elsewhere in ``reference``
    (a loop), so that no shift can be told apart from its repeats."""
    k = RATE // 400   # 400 Hz is plenty to tell one bar from another
    low = [sum(reference[i:i + k]) for i in range(0, len(reference) - k + 1, k)]
    at = start // k
    count = min(length // k, 400)     # one second
    at = min(at + max(0, length // k - count) // 2, len(low) - count)
    if at < 0:
        return True
    seg = low[at:at + count]
    norm = math.sqrt(sum(v * v for v in seg))
    if norm < 1e-6:
        return True
    for lag in range(0, len(low) - count):
        if abs(lag - at) > 40:        # 0.1 s
            other = low[lag:lag + count]
            size = math.sqrt(sum(v * v for v in other))
            if size > 1e-6 and sum(map(operator.mul, seg, other)) > .9 * norm * size:
                return True
    return False


def phase_shift(samples, stamp, reference, reference_start, search):
    """Fallback for players that bend the speed of the sound slightly (VLC
    keeps resampling to follow its own clock), which no waveform comparison
    survives: phase correlation of the whole recording. None unless one
    shift stands out clearly from the noise and from every other shift."""
    rec, ref = _decimate(samples), _decimate(reference)
    if len(rec) < 1000 or len(ref) <= len(rec) or not any(rec) or not any(ref):
        return None
    n = 1 << (len(rec) + len(ref) - 1).bit_length()
    packed = [complex(ref[i] if i < len(ref) else 0, rec[i] if i < len(rec) else 0) for i in range(n)]
    both = _fft(packed)  # two real transforms in one
    cross = []
    for k in range(n):
        a, b = both[k], both[-k % n].conjugate()
        r, q = (a + b) / 2, (a - b) / 2j
        value = r * q.conjugate()
        size = abs(value)
        # conjugated, so that the forward transform below acts as the inverse
        cross.append((value / size).conjugate() if size > 1e-9 else 0j)
    whole = [v.real for v in _fft(cross)]
    rate = RATE / PHASE_DECIMATE
    middle = len(samples) // 2
    origin = stamp(middle) - middle / RATE - reference_start   # place of sample 0 if the player were right
    shifts = {k: origin - k / rate for k in range(len(ref))}
    spread = math.sqrt(sum(v * v for v in whole) / n)
    inside = [k for k, shift in shifts.items() if abs(shift) <= search]
    if not inside or spread <= 0:
        return None
    # speed bending smears the peak over a few samples
    smooth = {k: sum(abs(whole[j]) for j in range(max(0, k - 2), min(n, k + 3)) if abs(whole[j]) > 5 * spread)
              for k in inside}
    best = max(smooth, key=smooth.get)
    if smooth[best] < PHASE_MIN * spread:
        return None
    other = max((v for k, v in smooth.items() if abs(k - best) > .1 * rate), default=0.0)
    if other * PHASE_MARGIN > smooth[best]:
        return None
    if _repeats(reference, best * PHASE_DECIMATE, len(samples)):
        return None
    return shifts[best]


# --- decoding a stretch of the file ---------------------------------------------
def decode_segment(path, start, seconds):
    """Mono 16-bit samples at RATE for [start, start+seconds) of ``path``."""
    # ffmpeg first: it trims the MP3 encoder delay (~25 ms) like Audacious,
    # mpv and the aligner do; GStreamer's decodebin does not.
    start = max(0.0, start)
    if shutil.which('ffmpeg'):
        try:
            out = subprocess.run(['ffmpeg', '-v', 'error', '-ss', '%.3f' % start, '-t', '%.3f' % seconds,
                                  '-i', str(path), '-ac', '1', '-ar', str(RATE), '-f', 's16le', '-'],
                                 capture_output=True, timeout=30).stdout
            if out:
                return _ints(out)
        except (OSError, subprocess.SubprocessError):
            pass
    return _decode_gst(path, start, seconds)


def _ints(data):
    import array
    values = array.array('h')
    values.frombytes(data[:len(data) // 2 * 2])
    return values


def _decode_gst(path, start, seconds):
    Gst = capture._gst_core()
    if not Gst:
        return None
    try:
        pipeline = Gst.parse_launch(
            'filesrc name=src ! decodebin ! audioconvert ! audioresample ! '
            'audio/x-raw,format=S16LE,channels=1,rate=%d ! appsink name=out sync=false' % RATE)
        pipeline.get_by_name('src').set_property('location', str(path))
        sink = pipeline.get_by_name('out')
        pipeline.set_state(Gst.State.PAUSED)
        if pipeline.get_state(10 * Gst.SECOND)[0] == Gst.StateChangeReturn.FAILURE:
            raise RuntimeError('cannot open')
        pipeline.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
                             int(start * Gst.SECOND))
        pipeline.set_state(Gst.State.PLAYING)
        data, need = bytearray(), int(seconds * RATE) * 2
        while len(data) < need:
            sample = sink.emit('try-pull-sample', 5 * Gst.SECOND)
            if sample is None:
                break
            buffer = sample.get_buffer()
            ok, info = buffer.map(Gst.MapFlags.READ)
            if ok:
                data += bytes(info.data)
                buffer.unmap(info)
        return _ints(bytes(data[:need]))
    except Exception:  # noqa: BLE001 - missing plugin, unreadable file
        return None
    finally:
        try:
            pipeline.set_state(Gst.State.NULL)
        except Exception:  # noqa: BLE001
            pass


# --- listening ---------------------------------------------------------------------
class Listener:
    """Records the output for LISTEN seconds; each chunk is stamped with the
    player's reported position at the moment it arrived."""

    def __init__(self, position):
        self.position = position   # -> (seconds, playing)
        self.chunks = []           # (reported position at arrival, playing, bytes)
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.pipeline = self.process = None
        self.started = 0.0

    def start(self):
        sink = capture.default_sink()
        if not sink:
            return False
        device = sink if sink.endswith('.monitor') else sink + '.monitor'
        self.started = time.monotonic()
        Gst = capture._gst()
        if Gst:
            try:
                self.pipeline = Gst.parse_launch(
                    'pulsesrc device="%s" client-name="EchoType sync check" buffer-time=40000 '
                    'latency-time=10000 ! audioconvert ! audioresample ! '
                    'audio/x-raw,format=S16LE,rate=%d,channels=1 ! appsink name=out emit-signals=true '
                    'sync=false max-buffers=64' % (device.replace('"', ''), RATE))
            except Exception:  # noqa: BLE001
                return False
            self.pipeline.get_by_name('out').connect('new-sample', self._sample)
            self.pipeline.set_state(Gst.State.PLAYING)
            return True
        if shutil.which('parec'):
            self.process = subprocess.Popen(
                ['parec', '--device=' + device, '--format=s16le', '--rate=%d' % RATE, '--channels=1',
                 '--latency-msec=10', '--client-name=EchoType sync check', '--raw'],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            threading.Thread(target=self._read_pipe, daemon=True).start()
            return True
        return False

    def _add(self, data):
        seconds, playing = self.position()
        with self.lock:
            self.chunks.append((seconds, playing, data))
        if time.monotonic() - self.started > LISTEN + .3:
            self.done.set()

    def _sample(self, sink):
        sample = sink.emit('pull-sample')
        if sample:
            buffer = sample.get_buffer()
            ok, info = buffer.map(1)
            if ok:
                try:
                    self._add(bytes(info.data))
                finally:
                    buffer.unmap(info)
        return 0

    def _read_pipe(self):
        process = self.process
        while process and process.poll() is None and not self.done.is_set():
            data = process.stdout.read(FRAME * 2 * 2)
            if not data:
                break
            self._add(data)

    def stop(self):
        if self.pipeline:
            self.pipeline.set_state(capture._gst().State.NULL)
            self.pipeline = None
        if self.process:
            self.process.terminate()
            self.process = None


def stamped_frames(chunks):
    """Recorded samples and, per 10 ms frame, the reported position it was
    heard at. Chunk boundaries are stamped at arrival; samples inside a chunk
    count back from there. None if playback paused or jumped meanwhile."""
    samples, stamps = [], []
    last = None
    for reported, playing, data in chunks:
        values = _ints(data)
        if not playing:
            return None
        if last is not None and abs((reported - last) - len(values) / RATE) > .25:
            return None  # seek, or a stalled player
        last = reported
        for i in range(len(values)):
            stamps.append(reported - (len(values) - i) / RATE)
        samples.extend(values)
    frames = len(samples) // FRAME
    # the first chunk can arrive with a backlog; skip the first 0.2 s
    skip = int(.2 / FRAME_SECONDS)
    reported = [stamps[f * FRAME + FRAME // 2] for f in range(frames)]
    return samples, reported, skip


def measure(position, audio, cancelled=lambda: False, search=SEARCH):
    """Blocking (run in a thread). Returns the correction in seconds, or None.
    ``position`` -> (reported seconds, playing); ``search`` is the largest
    correction looked for, either way."""
    listener = Listener(position)
    if not listener.start():
        return None
    try:
        listener.done.wait(LISTEN + 3)
    finally:
        listener.stop()
    if cancelled():
        return None
    with listener.lock:
        chunks = list(listener.chunks)
    stamped = stamped_frames(chunks)
    if not stamped:
        return None
    samples, reported, skip = stamped
    recorded = onset_envelope(samples)[skip:]
    reported = reported[skip:len(recorded) + skip]
    recorded = recorded[:len(reported)]
    if len(recorded) < 100:
        return None
    start = reported[0] - search - .5
    length = reported[-1] - reported[0] + 2 * search + 1.0
    reference = decode_segment(audio, start, length)
    if not reference or len(reference) < RATE:
        return None
    start = max(0.0, start)
    candidates = envelope_peaks(recorded, reported, onset_envelope(reference), start, search=search)
    frame_stamps = stamped[1]

    def stamp(i):
        f = min(i // FRAME, len(frame_stamps) - 1)
        return frame_stamps[f] + ((i % FRAME) - FRAME // 2) / RATE
    found = verify_shift(samples, stamp, reference, start, candidates)
    if found is None and not cancelled():
        found = phase_shift(samples, stamp, reference, start, search)
    return found
