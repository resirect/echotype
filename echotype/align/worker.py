#!/usr/bin/env python3
"""Align known lyrics to a recording. Runs inside the alignment pack's Python
(torch + torchaudio + demucs), never inside the GTK process.

    worker.py --audio SONG --lyrics IN.lrc --out OUT.json [--workdir DIR]
              [--language auto|xx] [--allow-download] [--only 3,7,8]
    worker.py --audio SONG --transcribe --out OUT.json [--whisper small]

Progress is printed as JSON lines on stdout: {"stage": str, "progress": 0..1}.
The result file holds {"lrc": enhanced LRC text, "report": {...}}. A missing
language model ends with {"error": true, "missing": "<language>"}.

Method (lessons from hand-tuned EchoType 1.x songs):
* Demucs vocal stem first; the original mix is a fallback per line, because
  separation sometimes removes consonants. Only with a graphics card: on a
  processor the mix pass took about half the model time and added half a
  point on the test songs (see sources()).
* Each line is aligned only inside its own LRC window (+-margins), so a
  repeated hook can never be matched to the wrong repetition.
* The previous line's last word and the next line's first word are aligned
  as context and discarded, so a line cannot swallow a neighbour's tail.
* When the line before was not aligned, its last word is still given as
  context; without it one failed line made the next fail too (whole outros).
* Rejected and barely accepted lines get a second pass inside a block of up
  to five lines (repair_weak): the neighbours pin the line's edges where one
  context word cannot (sparse, echoing or repeated passages).
* Speed: the model's output is computed once per CHUNK seconds and shared by
  every line window; a line it cannot confirm gets the exact run on its own
  window (the model normalises over its input, so the two differ slightly).
  On the test songs this kept the accuracy and halved the time, together
  with using only performance cores on hybrid CPUs (default_threads).
* Forced aligners always return *some* timing: every line gets a confidence
  score, and low-confidence lines keep their original line timestamp and are
  listed in [x-echotype-flagged:] so the user can tap-fix them.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent))
from ctc import forced_align  # noqa: E402
import models  # noqa: E402
from echotype.lrc import parse_lrc, plain_lines, serialize, tags  # noqa: E402

RATE = 16000
ACCEPT = .18          # mean token posterior needed to trust an aligned line (English model)
ACCEPT_LARGE = .40    # XLSR models are confident even when wrong; .40 kept big misses at the old level (Russian test)
EARLY, LATE = 1.2, 1.6  # search window around the LRC stamp
TRUST_EARLY, TRUST_LATE = .8, 1.2  # accepted onset must stay this close to the stamp
AGREE = 1.0  # see refine_starts(); 2.5 s let a placement that had drifted move lines
TAP_SLACK = .35  # a line the user tapped: onset must stay this close to the tap
MAX_WINDOW = 24.0
REPAIR_BELOW = .15  # lines scoring under accept + this get a second, block pass
BLOCK_REACH, BLOCK_GAP = 2, 10.0  # block = up to 2 lines each side, no gap >= 10 s
GROUP_SPAN = 40.0  # overlapping blocks merge into one alignment up to this long
HOP = 320             # samples per emission frame (20 ms) in every supported model
CHUNK = 20.0          # seconds of emissions computed at once, then shared by every window
CONTEXT = 2.0         # extra audio on each side of a chunk, so its edge frames hear their neighbours


def emit(stage, progress=None, **extra):
    print(json.dumps({'stage': stage, 'progress': progress, **extra}), flush=True)


def decode(audio, rate, channels):
    """Float32 [channels, samples]: the ffmpeg program when present, else
    PyAV (bundled ffmpeg libraries, in the pack), else libsndfile."""
    import numpy as np
    if shutil.which('ffmpeg'):
        raw = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(audio), '-vn',
                              '-ac', str(channels), '-ar', str(rate), '-f', 'f32le', '-'],
                             check=True, stdout=subprocess.PIPE).stdout
        return np.frombuffer(raw, dtype=np.float32).reshape(-1, channels).T.copy()
    try:
        import av
    except ImportError:
        av = None
    if av is not None:
        layout = 'mono' if channels == 1 else 'stereo'
        chunks = []
        with av.open(str(audio)) as container:
            stream = next(s for s in container.streams if s.type == 'audio')
            resampler = av.AudioResampler(format='flt', layout=layout, rate=rate)
            for frame in container.decode(stream):
                for out in resampler.resample(frame):
                    chunks.append(out.to_ndarray().reshape(-1))
            for out in resampler.resample(None):
                chunks.append(out.to_ndarray().reshape(-1))
        data = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
        return data.astype(np.float32).reshape(-1, channels).T.copy()
    import soundfile
    import torch
    import torchaudio
    data, source_rate = soundfile.read(str(audio), dtype='float32', always_2d=True)
    wave = torch.from_numpy(data.T.copy())
    wave = wave.mean(0, keepdim=True) if channels == 1 else (
        wave[:2] if wave.shape[0] >= 2 else wave.repeat(2, 1))
    if source_rate != rate:
        wave = torchaudio.functional.resample(wave, source_rate, rate)
    return wave.numpy()


def _cpu_list(text):
    """'0-3,8' -> {0, 1, 2, 3, 8}"""
    cpus = set()
    for part in text.strip().split(','):
        if part:
            low, _, high = part.partition('-')
            cpus.update(range(int(low), int(high or low) + 1))
    return cpus


def performance_cpus(sysfs='/sys/devices'):
    """The fast CPUs of a CPU with two kinds of cores (Intel performance and
    efficiency cores, ARM big.LITTLE), or None when all cores are alike."""
    try:
        return _cpu_list(Path(sysfs, 'cpu_core', 'cpus').read_text()) or None   # Intel hybrid
    except (OSError, ValueError):
        pass
    capacity = {}
    for path in Path(sysfs, 'system', 'cpu').glob('cpu[0-9]*/cpu_capacity'):
        try:
            capacity[int(path.parent.name[3:])] = int(path.read_text())
        except (OSError, ValueError):
            continue
    if len(set(capacity.values())) < 2:
        return None
    best = max(capacity.values())
    return {cpu for cpu, value in capacity.items() if value == best}


def default_threads(sysfs='/sys/devices', allowed=None):
    """Torch threads for this computer. On CPUs with performance and
    efficiency cores, one per physical performance core: every thread waits
    for the slowest at each step, so adding the efficiency cores made the
    aligner model about half as fast and Demucs a third slower (measured).
    Elsewhere all cores but one, as the worker runs at low priority."""
    if allowed is None:
        allowed = os.sched_getaffinity(0) if hasattr(os, 'sched_getaffinity') else set(range(os.cpu_count() or 4))
    fast = (performance_cpus(sysfs) or set()) & set(allowed)
    if fast and len(fast) < len(allowed):
        cores = set()
        for cpu in fast:   # hyper-threads of one core count once
            try:
                cores.add(Path(sysfs, 'system', 'cpu', 'cpu%d' % cpu, 'topology', 'core_id').read_text().strip())
            except OSError:
                cores.add(cpu)
        return max(2, len(cores))
    return max(2, len(allowed) - 1)


def pick_device(wanted='auto', minimum_gb=3.0):
    """'cuda' when wanted, working and with enough free memory, else 'cpu'."""
    import torch
    if wanted == 'cpu' or not torch.cuda.is_available():
        return 'cpu'
    try:
        free, _ = torch.cuda.mem_get_info()
        torch.zeros(8, device='cuda').sum().item()   # kernels exist for this card
    except RuntimeError:
        return 'cpu'
    return 'cuda' if free >= minimum_gb * 1e9 else 'cpu'


def out_of_memory(error):
    return 'out of memory' in str(error).lower()


def separate(audio, workdir, device='cpu'):
    """Return (vocals_16k, mix_16k) as float32 numpy arrays."""
    import numpy as np
    import torch
    import torchaudio
    cached = workdir / 'vocals16k.npy' if workdir else None
    mix16 = decode(audio, RATE, 1)[0]
    if cached and cached.is_file():
        vocals = np.load(cached).astype(np.float32)
        if abs(len(vocals) - len(mix16)) < RATE:
            return vocals, mix16
    from demucs.apply import apply_model
    from demucs.pretrained import get_model
    emit('Loading vocal separator', .03)
    model = get_model('htdemucs')
    model.eval()
    wav = torch.from_numpy(decode(audio, model.samplerate, 2))
    reference = wav.mean(0)
    mean, std = reference.mean(), reference.std()
    if not torch.isfinite(std) or std.item() < 1e-6:
        raise ValueError('The recording is silent')
    emit('Separating vocals (first time for this song: a few minutes)', .08)
    def run(where, model=model):
        with torch.inference_mode():
            return apply_model(model, ((wav - mean) / std)[None], device=where, shifts=0,
                               split=True, overlap=.1, progress=False, num_workers=0)[0].cpu()
    try:
        stems = run(device)
    except RuntimeError as error:
        if device == 'cpu' or not out_of_memory(error):
            raise
        torch.cuda.empty_cache()
        model.to('cpu')
        stems = run('cpu')
    vocals = stems[model.sources.index('vocals')].mean(0) * std
    vocals = torchaudio.functional.resample(vocals, model.samplerate, RATE).numpy().astype(np.float32)
    del stems, run, model
    if device != 'cpu':
        torch.cuda.empty_cache()
    if cached:
        cached.parent.mkdir(parents=True, exist_ok=True)
        np.save(cached, vocals.astype(np.float16))
    return vocals, mix16


def english_on_disk(bundle):
    """Whether torchaudio already has the English model (it downloads it on
    first use). Only decides the message; a wrong guess costs nothing."""
    import torch
    try:
        name = os.path.basename(bundle._path)
    except AttributeError:
        return True
    return os.path.isfile(os.path.join(torch.hub.get_dir(), 'checkpoints', name))


class Aligner:
    def __init__(self, language='en', allow_download=False, device='cpu', english='accurate'):
        import torch
        import torchaudio
        self.torch = torch
        self.language = language
        name = models.NAMES.get(language, language)
        if language in models.HF_MODELS:
            repo = models.HF_MODELS[language][0]
            emit('Loading %s aligner%s' % (name, '' if models.cached(language) else
                                            ' (downloading ~1.2 GB once)'), .45)
            self.model, self.labels, self.blank, self.normalize = models.load_hf(repo, allow_download)
            self.upper = False
            self.accept = ACCEPT_LARGE
        else:
            bundle = getattr(torchaudio.pipelines, models.ENGLISH_MODELS.get(english, models.ENGLISH))
            emit('Loading aligner model' if english_on_disk(bundle)
                 else 'Loading aligner model (first use downloads it)', .45)
            self.model = bundle.get_model().eval()
            self.labels = list(bundle.get_labels())
            self.blank, self.normalize, self.upper = 0, False, True
            self.accept = ACCEPT
        self.device = device
        self.model.to(device)
        self.chunks = {}  # (id(source), chunk) -> log-probabilities, see window()
        self.index = {c: i for i, c in enumerate(self.labels) if c}
        self.sep = self.index.get('|')
        self.skip = {'|', '-', "'"} if not self.upper else {'|', '-'}

    def chars(self, word):
        word = word.replace('’', "'")
        if self.upper:  # English model: A-Z and apostrophe only
            folded = unicodedata.normalize('NFKD', word.upper())
            return [c for c in folded if c in self.index and c not in self.skip]
        out = []
        for c in unicodedata.normalize('NFC', word.lower()):
            if c in self.index and c not in self.skip:
                out.append(c)
                continue
            if c == 'ё' and 'е' in self.index:
                out.append('е')
                continue
            base = unicodedata.normalize('NFKD', c)[0]
            if base in self.index and base not in self.skip:
                out.append(base)
        return out

    def supported(self, text):
        letters = [c for c in text if c.isalpha()]
        if not letters:
            return False
        known = sum(bool(self.chars(c)) for c in letters)
        return known / len(letters) >= .9

    def emissions(self, audio):
        torch = self.torch
        with torch.inference_mode():
            wave = torch.from_numpy(audio)[None]
            if self.normalize:
                wave = (wave - wave.mean()) / (wave.std() + 1e-7)
            try:
                out, _ = self.model(wave.to(self.device))
            except RuntimeError as error:
                if self.device == 'cpu' or not out_of_memory(error):
                    raise
                torch.cuda.empty_cache()
                self.device = 'cpu'
                self.model.to('cpu')
                out, _ = self.model(wave)
            return torch.log_softmax(out[0], dim=-1).cpu().numpy()

    def window(self, source, start, end):
        """Log-probabilities for frames start..end (seconds) of a whole-song
        signal, and the time of their first frame. Lines are aligned in
        overlapping windows, often twice (vocals, mix) and again when repaired;
        computing the model once per CHUNK and slicing it is several times
        faster than running it on every window."""
        import numpy as np
        per = int(CHUNK * RATE / HOP)                     # frames per chunk
        first = max(0, int(np.ceil(start * RATE / HOP)))
        last = min(int(end * RATE / HOP), (len(source) - 400) // HOP + 1)
        if last <= first:
            return np.zeros((0, len(self.labels)), np.float32), first * HOP / RATE
        parts = []
        for chunk in range(first // per, (last - 1) // per + 1):
            key = (id(source), chunk)
            if key not in self.chunks:
                pad = int(CONTEXT * RATE / HOP)
                lo = max(0, chunk * per - pad)
                audio = source[lo * HOP:(chunk + 1) * per * HOP + pad * HOP + 400 - HOP]
                logp = self.emissions(np.ascontiguousarray(audio))
                self.chunks[key] = logp[chunk * per - lo:chunk * per - lo + per]
            parts.append(self.chunks[key])
        frames = np.concatenate(parts)[first - (first // per) * per:]
        return frames[:last - first], first * HOP / RATE

    def align(self, source, start, end, words, exact=False):
        """Align ``words`` (strings) inside start..end seconds of ``source``
        (a whole-song signal). Returns [(start, end, score) or None] in seconds.

        By default the model's output is shared between windows (see
        window()). ``exact`` runs the model on just this window instead: the
        model normalises over its whole input, so a window cut around one
        line hears it a little differently, and some lines are only found
        that way. Slower, so it is the second try."""
        tokens, owner = [], []
        for index, word in enumerate(words):
            chars = self.chars(word)
            if tokens and chars and self.sep is not None:
                tokens.append(self.sep)
                owner.append(-1)
            for c in chars:
                tokens.append(self.index[c])
                owner.append(index)
        if not tokens or end - start < .2:
            return [None] * len(words)
        if exact:
            audio = source[int(start * RATE):int(end * RATE)]
            if len(audio) < RATE * .2:
                return [None] * len(words)
            logp, offset = self.emissions(audio), start
            seconds = len(audio) / RATE / logp.shape[0]
        else:
            logp, offset = self.window(source, start, end)
            if len(logp) < 10:
                return [None] * len(words)
            seconds = HOP / RATE
        spans = forced_align(logp, tokens, self.blank)
        result = []
        for index in range(len(words)):
            mine = [s for s, o in zip(spans, owner) if o == index]
            if not mine:
                result.append(None)
                continue
            score = sum(s[2] for s in mine) / len(mine)
            result.append((offset + mine[0][0] * seconds, offset + mine[-1][1] * seconds, score))
        return result


# The forced path reaches a word a little after it is heard: on the English
# JamendoLyrics songs the best constant correction was 70-90 ms earlier
# (+1.9 points of words within 0.2 s on plain lyrics, +2.0 on line-timed);
# on a hand-timed song outside that set it helped as well.
ONSET_LEAD = .07

# Letters of one line further apart than this were stranded over a stretch
# without singing (see sung_start).
STRANDED_GAP = 3.0


def place_plain(bodies, vocals, aligner):
    """Line start times for lyrics that have none: every word forced through the
    whole song at once (the model output is shared with the line pass that
    follows, which then times each line's words in a window around its start).
    Returns rows like parse_lrc()."""
    total = len(vocals) / RATE
    logp, offset = aligner.window(vocals, 0, total)
    tokens, owner = [], []
    for index, body in enumerate(bodies):
        for word in body.split():
            chars = aligner.chars(word)
            if tokens and chars and aligner.sep is not None:
                tokens.append(aligner.sep)
                owner.append(-1)
            for c in chars:
                tokens.append(aligner.index[c])
                owner.append(index)
    if not tokens:
        raise ValueError('The lyrics have no words this aligner can read')
    spans = forced_align(logp, tokens, aligner.blank)
    letters = {}
    for (first, _end, _score), index in zip(spans, owner):
        if index >= 0:
            letters.setdefault(index, []).append(offset + first * HOP / RATE)
    rows, last = [], 0.0
    for index, body in enumerate(bodies):
        if index in letters:
            last = sung_start(letters[index], vocals)
        rows.append((round(last, 3), body, []))
    return rows


def sung_start(times, vocals):
    """Where a placed line starts, from the times of its letters. Forced
    through a stretch without singing (an intro, a break, a solo), a line can
    be split across it: part where it is sung, part on bleed or noise at the
    far side, which can even be most of its letters. Split at the widest
    gap and start the line in the louder part of the separated vocals."""
    if len(times) < 2:
        return times[0]
    gap, at = max((b - a, i) for i, (a, b) in enumerate(zip(times, times[1:])))
    if gap <= STRANDED_GAP:
        return times[0]

    def loudness(first, last):
        part = vocals[int(first * RATE):int((last + .3) * RATE)]
        return float((part.astype('float64') ** 2).mean()) if len(part) else 0.0
    early, late = loudness(times[0], times[at]), loudness(times[at + 1], times[-1])
    return times[at + 1] if late > early else times[0]


def refine_starts(rows, vocals, aligner, agree=None):
    """Line-timed lyrics: place the same words through the whole song (see
    place_plain()) and, where that agrees with a line's stamp to within
    ``agree`` seconds, search for the line from the placed start, which is
    usually closer than the stamp. Where they disagree the stamp is kept: the
    placement can lose its way in a song, a file's stamps rarely do."""
    agree = AGREE if agree is None else agree
    index = [i for i, row in enumerate(rows) if row[1] and not row[2]]
    if len(index) < 2:
        return rows
    try:
        placed = place_plain([rows[i][1] for i in index], vocals, aligner)
    except ValueError:
        return rows
    out = list(rows)
    for i, (start, _body, _words) in zip(index, placed):
        if abs(start - rows[i][0]) <= agree:
            out[i] = (start, rows[i][1], rows[i][2])
    return sorted(out, key=lambda row: row[0])


def trustworthy_prefix(timed, next_start):
    """Index of the first word that jumps away (>2 s gap) or crosses into the
    next line; words from there on are re-estimated instead of trusted."""
    for i in range(1, len(timed)):
        if timed[i][0] - timed[i - 1][0] > 2.0:
            return i
        if next_start is not None and timed[i][0] > next_start + .5:
            return i
    return len(timed)


def timed_words(words, spans, first, next_start):
    """Monotonic word onsets from aligner spans. An untrusted tail (see
    trustworthy_prefix) is re-spread evenly up to the next line.
    Returns (timed, trusted spans, number of trusted words)."""
    timed, last_t = [], None
    for word, span in zip(words, spans):
        at = span[0] if span else None
        if at is None or (last_t is not None and at < last_t + .01):
            at = (last_t + .08) if last_t is not None else first[0]
        timed.append((at, word))
        last_t = at
    good = trustworthy_prefix(timed, next_start)
    if good < len(timed):
        base = timed[good - 1][0]
        remaining = len(timed) - good
        limit = (next_start - .25) if next_start is not None else base + remaining * .6
        step = max(.15, min(.6, (limit - base) / (remaining + 1)))
        for i in range(good, len(timed)):
            timed[i] = (base + step * (i - good + 1), timed[i][1])
        spans = spans[:good]
    return timed, spans, good


def sources(vocals, mix, aligner):
    """Signals each line is tried on, best score wins. On a processor the
    vocals only: the mix pass nearly doubled the model time there (a 4-minute
    song: 89 s -> 48 s without it) for 91.8 -> 91.3% words on time with line
    stamps and 90.5 -> 90.7% from plain lyrics (JamendoLyrics, English)."""
    return (vocals,) if aligner.device == 'cpu' else (vocals, mix)


def align_lines(rows, vocals, mix, aligner, only=None, flagged=()):
    """rows = parse_lrc output. ``only``: body-line indices to (re)align; every
    other line keeps its existing timing. Returns (output rows, report)."""
    lines = [(s, body, words) for s, body, words in rows if body]
    total = len(mix) / RATE
    output = []
    report = {'aligned': 0, 'kept': 0, 'unsupported': 0, 'fixed': 0, 'lines': [], 'flagged': [],
              'language': aligner.language}
    previous = None  # (start, end, word) of the last aligned word
    weak = {}  # body index -> (score or None if kept, flagged stamp or None, report entry)
    old_flags = {round(t, 2) for t in flagged}
    for index, (start, body, existing) in enumerate(lines):
        emit('Aligning words', .5 + .48 * index / len(lines))
        words = body.replace('|', ' ').split()
        following = next((s for s, b, _ in rows if s > start + 1e-3), None)
        next_text = lines[index + 1][1] if index + 1 < len(lines) else ''
        next_start = lines[index + 1][0] if index + 1 < len(lines) else None
        if only is not None and index not in only:
            output.append((start, body, existing, None))
            report['fixed'] += 1
            if round(start, 2) in old_flags:
                report['flagged'].append(start)
            if existing:
                previous = (existing[-1][0], existing[-1][0] + .3, words[-1])
            continue
        if not aligner.supported(body):
            output.append((start, body, [], None))
            report['unsupported'] += 1
            report['lines'].append({'t': start, 'status': 'unsupported-script'})
            continue
        tapped = only is not None
        early, trust_early, trust_late = ((TAP_SLACK, TAP_SLACK, TAP_SLACK) if tapped
                                          else (EARLY, TRUST_EARLY, TRUST_LATE))
        win_start = max(0.0, start - early)
        context = []
        if previous and previous[1] > win_start - .3 and not tapped:
            win_start = max(0.0, min(win_start, previous[0] - .05))
            context = [previous[2]]
        elif index and not tapped and start - lines[index - 1][0] < 12:
            # The line before was not aligned (or ended long ago): still give
            # its last word to the aligner, or this line's first words grab
            # that vocal and fail too, a chain that used to sink whole outros.
            context = lines[index - 1][1].replace('|', ' ').split()[-1:]
        limit = following if following is not None else total
        win_end = min(total, limit + .9, start + MAX_WINDOW)
        if win_end - win_start < .6:
            win_end = min(total, win_start + .6)
        # Only use the next line as context when it really follows inside the window.
        trailing = (next_text.replace('|', ' ').split()[:1]
                    if next_start is not None and following is not None
                    and abs(next_start - following) < 1e-3 and next_start < win_end else [])
        floor = previous[0] + .02 if previous else 0.0

        def attempt(w_start, ctx, exact):
            best = None
            for source in sources(vocals, mix, aligner):
                try:
                    spans = aligner.align(source, w_start, win_end, ctx + words + trailing, exact)
                except ValueError:
                    continue
                spans = spans[len(ctx):len(ctx) + len(words)]
                known = [x for x in spans if x]
                if not known:
                    continue
                score = sum(x[2] for x in known) / len(known)
                if best is None or score > best[0]:
                    best = (score, spans)
                if score >= aligner.accept + .3:
                    break  # vocals are clearly good; skip the mix pass
            return best

        def suspicious_start(spans):
            known = [x for x in spans if x]
            if known[0][0] < floor:
                return True
            # first word stranded far before the rest of the phrase
            return len(known) > 1 and known[1][0] - known[0][1] > .6 and known[0][0] < start - .2

        def decide(exact):
            best = attempt(win_start, context, exact)
            if best and suspicious_start(best[1]) and not tapped:
                second = next((x for x in best[1][1:] if x), None)
                if second:
                    retry_start = max(floor, second[0] - .9, 0.0)
                    retry = attempt(retry_start, [], exact)
                    if retry:
                        best = retry
            if not best:
                return None, False
            first = next(x for x in best[1] if x)
            return best, (best[0] >= aligner.accept and start - trust_early <= first[0] <= start + trust_late
                          and first[0] >= floor)

        # Fast shared model output first; a line it cannot confirm gets the
        # exact per-window run. (Either way, more lines were accepted than
        # with the exact run alone, and as precisely, on the test songs.)
        best, accepted = decide(exact=False)
        if not accepted:
            best, accepted = decide(exact=True)
        if best:
            score, spans = best
            first = next(x for x in spans if x)
        if not accepted:
            # A tapped line keeps the user's stamps (its words moved with it).
            output.append((start, body, existing if tapped else [], None))
            report['kept'] += 1
            report['flagged'].append(start)
            entry = {'t': start, 'status': 'kept', 'score': round(best[0], 3) if best else None}
            if best:
                entry['why'] = [w for w, bad in (('score', score < aligner.accept),
                                ('early', first[0] < start - trust_early), ('late', first[0] > start + trust_late),
                                ('floor', first[0] < floor)) if bad]
                entry['first'] = round(first[0], 3)
                entry['spans'] = [round(x[0], 3) if x else None for x in best[1]]
            report['lines'].append(entry)
            weak[index] = (None, start, len(report['lines']) - 1)
            continue
        timed, spans, good = timed_words(words, spans, first, next_start)
        if good < len(timed):
            report['flagged'].append(timed[0][0])
        known = [s for s in spans if s]
        end = known[-1][1] + .12 if good == len(timed) else timed[-1][0] + .4
        if following is not None and following - end < .35:
            end = None
        output.append((timed[0][0], body, timed, end))
        previous = (timed[-1][0], known[-1][1], words[-1])
        report['aligned'] += 1
        report['lines'].append({'t': start, 'status': 'aligned' if good == len(timed) else 'partial',
                                'score': round(score, 3), 'moved': round(timed[0][0] - start, 3)})
        if score < aligner.accept + REPAIR_BELOW:
            weak[index] = (score, None if good == len(timed) else timed[0][0], len(report['lines']) - 1)
    if only is None and weak:
        repair_weak(lines, rows, output, report, weak, vocals, mix, aligner, total)
    # Until here output[i] is lines[i]. Rows timed in this run get a new word
    # list; kept, tapped and (in a refit) untouched rows reuse the one they
    # came with, so stamps that were not measured here are never moved.
    for index, row in enumerate(output[:len(lines)]):
        if row[2] and row[2] is not lines[index][2]:
            timed = [(max(0.0, t - ONSET_LEAD), w) for t, w in row[2]]
            output[index] = (timed[0][0], row[1], timed, row[3])
    # Keep authored clear markers only after lines we did not re-time
    # (aligned lines carry their own measured end).
    for s, body, _ in rows:
        if body:
            continue
        before = [o for o in output if o[1] and o[0] < s]
        if not before or not max(before, key=lambda o: o[0])[2]:
            output.append((s, '', [], None))
    output.sort(key=lambda row: row[0])
    return output, report


def block_window(lines, rows, index, total):
    """Body indices a..b around ``index`` (no gap of BLOCK_GAP or more inside)
    and the audio window covering them."""
    a = b = index
    while a > max(0, index - BLOCK_REACH) and lines[a][0] - lines[a - 1][0] < BLOCK_GAP:
        a -= 1
    while b < min(len(lines) - 1, index + BLOCK_REACH) and lines[b + 1][0] - lines[b][0] < BLOCK_GAP:
        b += 1
    following = next((s for s, _, _ in rows if s > lines[b][0] + 1e-3), None)
    end = min(total, (following if following is not None else total) + .9, lines[b][0] + MAX_WINDOW)
    return a, b, max(0.0, lines[a][0] - EARLY), end


def repair_weak(lines, rows, output, report, weak, vocals, mix, aligner, total):
    """Second pass for rejected and barely accepted lines: align each one
    together with up to two neighbours on each side. Neighbouring words pin
    the line's edges, which a single context word cannot do in sparse or
    echoing passages (outros, repeated hooks): on the hand-timed test songs
    this roughly halved the words that were off by more than half a second.
    A line blocked only by a neighbour's (possibly wrong) timing is retried
    once after the other repairs."""
    report['repaired'] = 0

    def passes(index, found):
        score, spans = found[0], found[1]
        first = next(x for x in spans if x)
        start = lines[index][0]
        return score >= aligner.accept and start - TRUST_EARLY <= first[0] <= start + TRUST_LATE

    def align_group(a, b, members):
        """Like align_lines: the shared fast model output first, the exact run
        on the block's own window for the lines that fast result does not pass
        (the repair pass was a third of all model time when it always ran exact)."""
        best = align_block(a, b, members, exact=False)
        failing = [i for i in members if i not in best or not passes(i, best[i])]
        if failing:
            best.update(align_block(a, b, failing, exact=True))
        return best

    def align_block(a, b, members, exact):
        """One alignment of body lines a..b; returns {member: (score, spans,
        (a, b), spans of every line in the block)} from the better source."""
        w_start = max(0.0, lines[a][0] - EARLY)
        following = next((s for s, _, _ in rows if s > lines[b][0] + 1e-3), None)
        w_end = min(total, (following if following is not None else total) + .9, lines[b][0] + MAX_WINDOW)
        words, owner = [], []
        for k in range(a, b + 1):
            for word in lines[k][1].replace('|', ' ').split():
                words.append(word)
                owner.append(k)
        best = {}
        for source in sources(vocals, mix, aligner):
            try:
                spans = aligner.align(source, w_start, w_end, words, exact)
            except ValueError:
                continue
            per_line = {k: [x for x, o in zip(spans, owner) if o == k] for k in range(a, b + 1)}
            for index in members:
                known = [x for x in per_line[index] if x]
                if not known:
                    continue
                score = sum(x[2] for x in known) / len(known)
                if index not in best or score > best[index][0]:
                    best[index] = (score, per_line[index], (a, b), per_line)
            if all(i in best and best[i][0] >= aligner.accept + .3 for i in members):
                break  # vocals are clearly good; skip the mix pass
        return best

    def fix_tail(k, spans, limit):
        """The line before ran into this one (typically a held last word):
        re-time it from the same block alignment when that agrees on where
        it starts and ends before ``limit``."""
        row = output[k]
        known = [x for x in spans if x]
        if not row[2] or not known or abs(known[0][0] - row[2][0][0]) > .25:
            return False
        if known[-1][0] > limit - .05 or sum(x[2] for x in known) / len(known) < aligner.accept:
            return False
        timed, _, good = timed_words(row[1].replace('|', ' ').split(), spans, known[0], limit)
        if good < len(timed):
            return False
        output[k] = (timed[0][0], row[1], timed, None)
        return True

    def apply(index, found):
        """True when applied, 'neighbour' when only a neighbour's timing blocks it."""
        score, spans, block, per_line = found
        start, body, _ = lines[index]
        first = next(x for x in spans if x)
        before = output[index - 1] if index else None
        after = output[index + 1] if index + 1 < len(lines) else None
        floor = before[2][-1][0] + .02 if before and before[2] else 0.0
        ceiling = after[2][0][0] if after and after[2] else None
        if not (score >= aligner.accept and start - TRUST_EARLY <= first[0] <= start + TRUST_LATE):
            return False
        if first[0] < floor and not (index - 1 in per_line and fix_tail(index - 1, per_line[index - 1], first[0])):
            return 'neighbour'
        next_start = ceiling if ceiling is not None else (after[0] if after else None)
        timed, spans, good = timed_words(body.replace('|', ' ').split(), spans, first, next_start)
        if ceiling is not None and timed[-1][0] > ceiling - .05:
            return 'neighbour'
        known = [x for x in spans if x]
        following = next((s for s, _, _ in rows if s > start + 1e-3), None)
        if after:
            following = min(following, after[0]) if following is not None else after[0]
        end = known[-1][1] + .12 if good == len(timed) else timed[-1][0] + .4
        if following is not None and following - end < .35:
            end = None
        if before and before[3] is not None and before[3] > timed[0][0] - .35:
            output[index - 1] = before[:3] + (None,)
        output[index] = (timed[0][0], body, timed, end)
        old_score, old_flag, entry = weak[index]
        if old_score is None:
            report['kept'] -= 1
            report['aligned'] += 1
            old_flag = start
        if old_flag is not None and old_flag in report['flagged']:
            report['flagged'].remove(old_flag)
        if good < len(timed):
            report['flagged'].append(timed[0][0])
        report['lines'][entry] = {'t': start, 'status': 'aligned' if good == len(timed) else 'partial',
                                  'score': round(score, 3), 'moved': round(timed[0][0] - start, 3),
                                  'block': list(block), 'was': old_score}
        report['repaired'] += 1
        return True

    # Neighbouring unsure lines (a weak outro, say) share one block alignment.
    groups = []
    for index in sorted(weak):
        if not aligner.supported(lines[index][1]):
            continue
        a, b, _, _ = block_window(lines, rows, index, total)
        if a == b:
            continue
        if groups and a <= groups[-1][1] + 1 and lines[b][0] - lines[groups[-1][0]][0] < GROUP_SPAN:
            groups[-1] = (groups[-1][0], max(b, groups[-1][1]), groups[-1][2] + [index])
        else:
            groups.append((a, b, [index]))
    found = {}
    for count, (a, b, members) in enumerate(groups):
        emit('Re-checking unsure lines', .98 + .02 * count / len(groups))
        found.update(align_group(a, b, members))
    retry = [i for i in sorted(found) if apply(i, found[i]) == 'neighbour']
    for index in retry:
        apply(index, found[index])


def to_lrc(output, header):
    lrc = serialize([r for r in output if r[1]], header)
    # serialize() drops body-less rows; re-add bare clear markers.
    markers = '\n'.join('[%02d:%06.3f]' % (s // 60, s % 60) for s, b, _, _ in output if not b)
    return lrc + (markers + '\n' if markers else '')


def phrase_lines(words, longest=10, threshold=1.4):
    """Split Whisper words [(start, end, text, ends_segment)] into lyric lines:
    always at long pauses, otherwise at the best break (pause, punctuation,
    Whisper segment end) while a line is long or a break is clearly there."""
    chunks, current = [], []
    for word in words:
        if current and word[0] - current[-1][1] > 1.2:
            chunks.append(current)
            current = []
        current.append(word)
    if current:
        chunks.append(current)

    def score(chunk, i):  # break before chunk[i]
        before = chunk[i - 1]
        value = min(1.2, chunk[i][0] - before[1]) * 2
        value += 1.0 if before[2].endswith(('.', '!', '?')) else .6 if before[2].endswith((',', ';', ':')) else 0
        value += .5 if before[3] else 0
        value += .4 if chunk[i][2][:1].isupper() and chunk[i][2] != 'I' and not chunk[i][2].startswith("I'") else 0
        if min(i, len(chunk) - i) < 3:
            value -= 1.5
        return value - abs(i - len(chunk) / 2) / len(chunk) * .6

    def split(chunk):
        if len(chunk) < 5:
            return [chunk]
        best = max(range(1, len(chunk)), key=lambda i: score(chunk, i))
        if len(chunk) <= longest and score(chunk, best) < threshold:
            return [chunk]
        return split(chunk[:best]) + split(chunk[best:])

    return [line for chunk in chunks for line in split(chunk)]


def transcribe(vocals, model_name, threads):
    """Whisper on the vocal stem -> parse_lrc-style rows (line timing) + language."""
    from faster_whisper import WhisperModel
    emit('Loading transcription model (first use downloads it)', .4)
    try:
        whisper = WhisperModel(model_name, device='cpu', compute_type='int8', cpu_threads=threads,
                               local_files_only=True)
    except Exception:  # noqa: BLE001 - not cached yet
        whisper = WhisperModel(model_name, device='cpu', compute_type='int8', cpu_threads=threads)
    emit('Listening to the vocals', .42)
    segments, info = whisper.transcribe(vocals, beam_size=5, condition_on_previous_text=False,
                                        vad_filter=True, word_timestamps=True,
                                        no_speech_threshold=.6, log_prob_threshold=-1.0)
    words, duration = [], max(1.0, len(vocals) / RATE)
    for segment in segments:
        emit('Transcribing', .42 + .08 * min(1.0, segment.end / duration))
        # Whisper's own rule: silence only if it is also unsure of the text
        # (sung segments often get a high no-speech probability).
        if segment.no_speech_prob > .6 and segment.avg_logprob < -1.0:
            continue
        kept = [(w.start, w.end, w.word.strip(), False) for w in segment.words or []
                if w.word.strip() and w.probability >= .05]
        if kept:
            kept[-1] = kept[-1][:3] + (True,)
            words += kept
    rows = []
    for line in phrase_lines(words):
        rows.append((round(line[0][0], 3), ' '.join(w[2] for w in line), []))
        rows.append((round(line[-1][1], 3), '', []))
    if not any(body for _, body, _ in rows):
        raise ValueError('No singing was recognised')
    return sorted(rows, key=lambda r: (r[0], r[1] == '')), info.language


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--audio', required=True)
    parser.add_argument('--lyrics')
    parser.add_argument('--out', required=True)
    parser.add_argument('--workdir')
    parser.add_argument('--language', default='auto')
    parser.add_argument('--allow-download', action='store_true')
    parser.add_argument('--device', choices=('auto', 'cpu'), default='cpu')
    parser.add_argument('--english-model', choices=tuple(models.ENGLISH_MODELS), default='accurate')
    parser.add_argument('--only', help='comma-separated body-line indices to re-align')
    parser.add_argument('--transcribe', action='store_true')
    parser.add_argument('--whisper', default='small')
    # See default_threads(); the worker runs at low priority (nice 10), so the
    # desktop stays responsive.
    parser.add_argument('--threads', type=int, default=default_threads())
    args = parser.parse_args()
    import torch
    torch.set_num_threads(args.threads)
    device = pick_device(args.device)
    if args.transcribe:
        text, plain = '', []
        vocals, mix = separate(args.audio, Path(args.workdir) if args.workdir else None, device)
        rows, spoken = transcribe(vocals, args.whisper, args.threads)
        script = models.detect_language(' '.join(b for _, b, _ in rows)) or 'en'
        language = spoken if spoken == 'en' or spoken in models.HF_MODELS else script
        if language != 'en' and script == 'en' and not (args.allow_download or models.cached(language)):
            language = 'en'  # Latin script: the English model still works
    else:
        text = Path(args.lyrics).read_text(encoding='utf-8')
        rows = parse_lrc(text)
        plain = plain_lines(text)
        if not plain and not any(body for _, body, _ in rows):
            raise SystemExit('no lines to align')
        language = args.language
        if language == 'auto':
            body = ' '.join(plain or [b for _, b, _ in rows])
            language = models.tagged_language(text) or models.detect_language(body) or 'en'
            if (language != 'en' and models.detect_language(body) in ('en', None)
                    and not (args.allow_download or models.cached(language))):
                language = 'en'  # Latin script: the English model still works
    if (args.language == 'auto' and language in models.ENGLISH_READS
            and not (args.allow_download or models.cached(language))):
        language = 'en'  # close enough to its spelling to be useful without a download
    if language != 'en' and language not in models.HF_MODELS:
        emit('No freely licensed aligner for this language', None, error=True, missing=language,
             unavailable=True)
        sys.exit(3)
    if language != 'en' and not args.allow_download and not models.cached(language):
        emit('%s aligner not downloaded' % models.NAMES.get(language, language), None, error=True,
             missing=language)
        sys.exit(3)
    if not args.transcribe:
        vocals, mix = separate(args.audio, Path(args.workdir) if args.workdir else None, device)
    aligner = Aligner(language, args.allow_download, device, args.english_model)
    if not args.transcribe and plain:
        emit('Placing the lines in the song', .5)
        rows = place_plain(plain, vocals, aligner)
    only = {int(i) for i in args.only.split(',') if i.strip()} if args.only else None
    if not args.transcribe and not plain and only is None:
        emit('Placing the lines in the song', .5)
        rows = refine_starts(rows, vocals, aligner)
    flagged = [float(t) for t in tags(text).get('x-echotype-flagged', '').split(',') if t.strip()]
    output, report = align_lines(rows, vocals, mix, aligner, only, flagged)
    header = {k: v for k, v in tags(text).items() if k in ('ar', 'ti', 'al', 'length', 'x-echotype-lines')
              or k.startswith(('x-echotype-tr-', 'x-echotype-ro-'))}
    body_lines = sum(1 for r in rows if r[1])
    if only is not None:
        previous = tags(text).get('x-echotype-timing', '')
        header['x-echotype-timing'] = (previous + ' · ' if previous else '') + 'refit %d' % len(only)
    else:
        header['x-echotype-timing'] = 'aligned %d/%d lines' % (report['aligned'], body_lines)
    if language != 'en':
        header['x-echotype-language'] = language
    if report['flagged']:
        header['x-echotype-flagged'] = ','.join('%.2f' % t for t in sorted(report['flagged']))
    if not args.transcribe and plain:
        header['x-echotype-timing'] += ' · placed from plain lyrics'
        report['placed'] = True
    if args.transcribe:
        header['x-echotype-transcribed'] = 'whisper-' + args.whisper
        report['transcribed'] = True
    report['device'] = device
    Path(args.out).write_text(json.dumps({'lrc': to_lrc(output, header), 'report': report}),
                              encoding='utf-8')
    emit('Done', 1.0, aligned=report['aligned'], total=body_lines)


if __name__ == '__main__':
    try:
        main()
    except models.ModelMissing as exc:
        emit('Language model not downloaded: %s' % exc, None, error=True, missing=str(exc))
        sys.exit(3)
    except Exception as exc:  # noqa: BLE001
        emit('Failed: %s' % exc, None, error=True)
        sys.exit(1)
