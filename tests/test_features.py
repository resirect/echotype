"""Language detection, stream capture placement, colours, library management."""
import struct
import wave

import pytest

from echotype import capture, colors, store
from echotype.align import models

META = {'xesam:title': 'Song', 'xesam:artist': ['A'], 'mpris:length': 200_000_000,
        'xesam:url': 'https://example.invalid/x'}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path / 'data'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))


@pytest.mark.parametrize('text, language', [
    ('Hello darkness my old friend', 'en'),
    ('Вставай, страна огромная', 'ru'),
    ('Ще не вмерла України і слава', 'uk'),
    ('夜に駆ける の 歌詞', 'ja'),
    ('我爱你中国', 'zh'),
    ('사랑해요 너를', 'ko'),
    ('Σε γνωρίζω από την κόψη', 'el'),
    ('حبيبي يا نور العين', 'ar'),
    ('گل گندم چه زیبا', 'fa'),
])
def test_detect_language(text, language):
    assert models.detect_language(text) == language


def test_only_permissive_models_are_listed():
    for language, entry in models.HF_MODELS.items():
        licence = entry[1] if isinstance(entry, tuple) else entry.get('license', '')
        assert 'nc' not in str(licence).lower(), language


def frames(n, value):
    return struct.pack('<%dh' % (n * capture.CHANNELS), *([value] * n * capture.CHANNELS))


def test_capture_places_chunks_on_song_timeline(tmp_path):
    rec = capture.Recorder('k', 10, lambda: (0.0, True))
    chunk = capture.RATE // 10  # 100 ms
    # Chunks arrive as the player reports 2.1 s, 2.2 s, ... (slight jitter).
    for i, jitter in enumerate((0, .004, -.003, .002, 0)):
        rec.add(frames(chunk, 1000 + i), now=2.1 + i * .1 + jitter + capture.LATENCY)
    path = tmp_path / 'c.wav'
    rec.save(path)
    with wave.open(str(path)) as w:
        data = w.readframes(w.getnframes())
    samples = struct.unpack('<%dh' % (len(data) // 2), data)
    left = samples[::capture.CHANNELS]
    nonzero = [i for i, s in enumerate(left) if s]
    assert abs(nonzero[0] / capture.RATE - 2.0) < .01
    assert abs((nonzero[-1] + 1) / capture.RATE - 2.5) < .01
    # contiguous apart from the gentle drift correction (a few samples)
    assert abs(len(nonzero) - 5 * chunk) < capture.RATE // 1000


def test_capture_follows_seek_and_pause():
    rec = capture.Recorder('k', 60, lambda: (0.0, True))
    chunk = capture.RATE // 10
    rec.add(frames(chunk, 1), now=5.0 + capture.LATENCY)
    rec.add(frames(chunk, 1), now=40.0 + capture.LATENCY)  # seek
    assert rec.cursor == int(40.0 * capture.RATE)
    rec.position = lambda: (41.0, False)
    rec.add(frames(chunk, 1))  # paused: dropped
    assert rec.cursor is None
    assert 0 < rec.coverage < .1 and not rec.ready()


def test_palette_picks_dominant_hue_and_stays_readable():
    red = [(220, 30, 30)] * 60 + [(30, 30, 220)] * 20 + [(5, 5, 5)] * 200
    r, g, b = colors.palette_color(red)
    assert r > g and r > b and max(r, g, b) > 200
    assert colors.palette_color([(128, 128, 128)] * 10) == colors.palette_color([], 'balanced')
    assert len(set(colors.palette_color(red, 'monochrome'))) == 1
    for style in colors.STYLES:
        assert max(colors.palette_color(red, style)) >= 180  # readable on dark


def test_wallpaper_readers_never_raise(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_CURRENT_DESKTOP', 'nothing')
    assert colors.current_wallpaper(tmp_path) is None or colors.current_wallpaper(tmp_path).is_file()


def test_feh_wallpaper(tmp_path):
    image = tmp_path / 'wall.png'
    image.write_bytes(b'\x89PNG\r\n\x1a\n')
    (tmp_path / '.fehbg').write_text("#!/bin/sh\nfeh --no-fehbg --bg-fill '%s'\n" % image)
    assert colors._feh(tmp_path) == image


def test_library_entries_and_delete():
    store.save_library(META, '[00:01.00]one\n')
    other = dict(META, **{'xesam:title': 'Other'})
    store.save_library(other, '[00:02.00]two\n')
    entries = store.library_entries()
    assert len(entries) == 2
    target = store.locate_library(META)
    store.delete_library(target)
    assert store.locate_library(META) is None
    assert len(store.library_entries()) == 1
    kept = list((store.data_dir() / 'history' / 'deleted').rglob('*'))
    assert any(p.is_file() and p.read_text() == '[00:01.00]one\n' for p in kept)


@pytest.mark.parametrize('text, language', [
    ('Eu não sei se você vai voltar para mim, mas eu te espero com o coração', 'pt'),
    ('Ik weet niet wat je van mij wilt maar ik ben er nog voor jou', 'nl'),
    ('Nie wiem czy to jest miłość ale ja już nie mogę bez ciebie', 'pl'),
    ('Ben seni çok sevdim ama sen beni hiç anlamadın bu gece', 'tr'),
    ('Jag vet inte vad du vill men det är du och jag i natt', 'sv'),
    ('Somewhere over the rainbow way up high, there is a land that I heard of', 'en'),
    ('Despacito quiero respirar tu cuello despacito', 'en'),  # no Spanish aligner: English model
])
def test_latin_language(text, language):
    assert models.detect_language(text) == language


def test_language_tag():
    assert models.tagged_language('[ar:X]\n[la:PT]\n[00:01.00]oi') == 'pt'
    assert models.tagged_language('[00:01.00]hello') is None


def test_phrase_lines_break_at_pauses_not_scraps():
    import importlib.util
    import pathlib
    pytest.importorskip('numpy')
    spec = importlib.util.spec_from_file_location(
        'worker', pathlib.Path(__file__).parent.parent / 'echotype/align/worker.py')
    worker = importlib.util.module_from_spec(spec)
    import sys
    sys.path.insert(0, str(pathlib.Path(spec.origin).parent))
    spec.loader.exec_module(worker)
    text = 'I put on the shades and see through the lies today has a way of scarring your eyes'.split()
    words, t = [], 0.0
    for i, word in enumerate(text):
        t += 1.5 if i == 10 else .3  # a clear pause before "today"
        words.append((t, t + .25, word, i in (9, len(text) - 1)))
    lines = [' '.join(w[2] for w in line) for line in worker.phrase_lines(words)]
    assert lines == ['I put on the shades and see through the lies',
                     'today has a way of scarring your eyes']
    assert worker.phrase_lines(words[:3]) == [words[:3]]


def test_wallpaper_players_skipped(tmp_path):
    pytest.importorskip('gi')
    from echotype.player import is_wallpaper_process

    def proc(pid, comm, parent):
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / 'comm').write_text(comm + '\n')
        (tmp_path / str(pid) / 'stat').write_text('%d (%s) S %d 0 0' % (pid, comm, parent))
    proc(10, 'mpvpaper', 1)
    proc(11, 'mpv', 10)       # mpv started by the wallpaper program
    proc(20, 'mpv', 1)        # an ordinary mpv
    proc(21, 'audacious', 5)
    assert is_wallpaper_process(10, str(tmp_path))
    assert is_wallpaper_process(11, str(tmp_path))
    assert not is_wallpaper_process(20, str(tmp_path))
    assert not is_wallpaper_process(21, str(tmp_path))  # parent 5 missing -> False
    assert not is_wallpaper_process(99, str(tmp_path))


def test_video_wallpaper_detection(tmp_path):
    from echotype import colors
    home, proc = tmp_path / 'home', tmp_path / 'proc'
    video = tmp_path / 'clip.mp4'
    video.write_bytes(b'x')
    proc.mkdir()
    (proc / '42').mkdir()
    (proc / '42' / 'comm').write_text('mpvpaper\n')
    (proc / '42' / 'cmdline').write_bytes(b'mpvpaper\0-o\0loop\0*\0' + str(video).encode() + b'\0')
    (proc / '43').mkdir()
    (proc / '43' / 'comm').write_text('mpv\n')
    (proc / '43' / 'cmdline').write_bytes(b'mpv\0' + str(video).encode() + b'\0')
    home.mkdir()
    assert colors.running_video_wallpaper(home, str(proc)) == video.resolve()
    (proc / '42' / 'comm').write_text('bash\n')
    assert colors.running_video_wallpaper(home, str(proc)) is None  # plain mpv is not a wallpaper
    state = home / '.local/state/noctalia/mpvpaper'
    state.mkdir(parents=True)
    (state / 'assignments.json').write_text('{"assignments": {"*": "%s"}}' % video)
    assert colors.running_video_wallpaper(home, str(proc)) == video.resolve()


def test_noctalia_prefers_last_wallpaper(tmp_path):
    from echotype import colors
    old, new = tmp_path / 'old.jpg', tmp_path / 'new.jpg'
    old.write_bytes(b'x')
    new.write_bytes(b'x')
    conf = tmp_path / '.local/state/noctalia'
    conf.mkdir(parents=True)
    (conf / 'settings.toml').write_text(
        '[wallpaper]\n[wallpaper.last]\npath = "%s"\n[wallpaper.monitors.eDP-1]\npath = "%s"\n' % (new, old))
    assert colors._noctalia(tmp_path) == new


def test_legacy_alignment_is_redone():
    from echotype import lrc
    old = '[offset:-300]\n[tool:EchoType phonetic vocal alignment]\n[00:01.00]<00:01.00>hi <00:01.50>there\n'
    assert lrc.legacy_alignment(old)
    assert not lrc.legacy_alignment('[x-echotype-timing:aligned 3/3 lines]\n[tool:EchoType x]\n[00:01.00]hi\n')
    assert not lrc.legacy_alignment('[tool:LRC Maker]\n[00:01.00]hi\n')
    assert not lrc.legacy_alignment('[00:01.00]<00:01.00>hi\n')
    # legacy sign: -300 means 0.3 s earlier
    assert lrc.parse_lrc(old)[0][0] == .7


def test_sync_finds_known_shift():
    import random
    from echotype import sync
    rnd = random.Random(4)
    rate = sync.RATE
    # 12 s "song": random bursts (onsets) on silence
    song = [0] * (12 * rate)
    t = 0
    while t < len(song) - rate:
        t += int(rnd.uniform(.12, .45) * rate)
        for i in range(int(.08 * rate)):
            if t + i < len(song):
                song[t + i] = int(rnd.uniform(-1, 1) * 12000)
    true = 1.25  # player reports 1.25 s ahead of what is heard
    heard_start = 4.0
    heard = song[int(heard_start * rate):int((heard_start + 4) * rate)]
    chunks, size = [], sync.FRAME * 4
    for k in range(0, len(heard), size):
        data = __import__('array').array('h', heard[k:k + size]).tobytes()
        end_heard = heard_start + (k + len(heard[k:k + size])) / rate
        chunks.append((end_heard + true, True, data))
    samples, reported, skip = sync.stamped_frames(chunks)
    rec = sync.onset_envelope(samples)[skip:]
    reported = reported[skip:skip + len(rec)]
    rec = rec[:len(reported)]
    start = reported[0] - sync.SEARCH - .5
    ref_samples = song[int(start * rate):]
    shift, score, margin = sync.best_shift(rec, reported, sync.onset_envelope(ref_samples), start)
    assert abs(shift - true) <= .02 and score > sync.MIN_SCORE and margin > sync.MIN_MARGIN, (shift, score, margin)


def test_sync_rejects_seek_during_listen():
    import array
    from echotype import sync
    blank = array.array('h', [0] * sync.FRAME * 4).tobytes()
    chunks = [(10.0, True, blank), (10.04, True, blank), (30.0, True, blank)]
    assert sync.stamped_frames(chunks) is None
    assert sync.stamped_frames([(10.0, False, blank)]) is None


def test_player_correction():
    pytest.importorskip('gi')
    from echotype.player import Player
    p = Player('org.mpris.MediaPlayer2.x')
    p.set_anchor(10.0)
    p.correction = 1.25
    assert abs(p.position() - 8.75) < 1e-6 and abs(p.raw_position() - 10.0) < 1e-6
    p.learned['seek'] = -.3
    p.sync_reset('seek')
    assert p.correction == -.3 and p.sync_event == 'seek'
    p.sync_reset('track')
    assert p.correction == 0.0


def _load_worker():
    import importlib.util
    import pathlib
    import sys
    spec = importlib.util.spec_from_file_location(
        'worker', pathlib.Path(__file__).parent.parent / 'echotype/align/worker.py')
    worker = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(pathlib.Path(spec.origin).parent))
    spec.loader.exec_module(worker)
    return worker


class _FakeAligner:
    """Knows the true word onsets; a one-line window is hopeless (wrong
    place, low score) for the line in ``hard``, a multi-line block is right."""
    language, accept, device = 'en', .18, 'cpu'

    def __init__(self, truth, hard, block_offset=0.0):
        self.truth, self.hard, self.block_offset = truth, hard, block_offset

    def supported(self, text):
        return True

    def align(self, source, start, end, words, exact=False):
        where = {w: (k, t) for k, line in enumerate(self.truth) for t, w in line}
        whole = sum(all(w in words for _, w in line) for line in self.truth)
        out = []
        for word in words:
            k, t = where[word]
            if k != self.hard:
                out.append((t, t + .2, .7))
            elif whole > 1:  # a block: neighbours pin the hard line down
                out.append((t + self.block_offset, t + self.block_offset + .2, .6))
            else:
                out.append((t - 1.5, t - 1.3, .05))
        return out


def test_aligner_repairs_unsure_line_in_a_block():
    np = pytest.importorskip('numpy')
    worker = _load_worker()
    truth = [[(10.0, 'one'), (10.4, 'two')], [(12.0, 'three'), (12.5, 'four')],
             [(14.0, 'five'), (14.4, 'six')]]
    rows = [(line[0][0], ' '.join(w for _, w in line), []) for line in truth]
    audio = np.zeros(int(20 * worker.RATE), np.float32)
    output, report = worker.align_lines(rows, audio, audio, _FakeAligner(truth, hard=1))
    middle = [o for o in output if o[1] == 'three four'][0]
    lead = worker.ONSET_LEAD  # measured times are moved this much earlier
    assert [round(t + lead, 2) for t, _ in middle[2]] == [12.0, 12.5]
    assert report['repaired'] == 1 and report['kept'] == 0 and 12.0 not in report['flagged']
    # A block answer far from the line's stamp is still refused.
    output, report = worker.align_lines(rows, audio, audio, _FakeAligner(truth, hard=1, block_offset=3.0))
    assert report['kept'] == 1 and not [o for o in output if o[1] == 'three four'][0][2]


def test_untagged_player_keeps_artist_title_name(tmp_path):
    song = tmp_path / 'Song [abc].mp3'
    song.write_bytes(b'not really audio')
    tagged = dict(META, **{'xesam:url': song.as_uri()})
    untagged = {'xesam:title': song.name, 'mpris:length': META['mpris:length'], 'xesam:url': song.as_uri()}
    first = store.save_library(tagged, '[00:01.00]one\n')
    second = store.save_library(untagged, '[00:01.00]one, word-timed\n')
    assert second == first and first.parent.name == 'A - Song'
    assert store.locate_library(untagged) == first
    streaming = {k: v for k, v in META.items() if k != 'xesam:url'}
    assert store.read_library(streaming) == '[00:01.00]one, word-timed\n'
    # A properly tagged player still renames, and leaves no empty folder behind.
    retitled = dict(tagged, **{'xesam:title': 'Song (Remastered)'})
    third = store.save_library(retitled, 'three')
    assert third.parent.name == 'A - Song (Remastered)' and not first.parent.exists()


def test_replacing_lyrics_under_a_new_name_keeps_an_undo_copy(tmp_path):
    song = tmp_path / 'Song [abc].mp3'
    song.write_bytes(b'not really audio')
    tagged = dict(META, **{'xesam:url': song.as_uri()})
    hand = '[tool: EchoType 1.4]\n[00:01.00]<00:01.00>hand <00:01.50>timed\n'
    first = store.save_library(tagged, hand)
    # Another player (other metadata) re-aligns the song and saves the result.
    retitled = dict(tagged, **{'xesam:title': 'Song (Remastered)'})
    second = store.save_library(retitled, '[00:01.00]<00:01.30>machine <00:01.80>timed\n')
    assert second != first and not first.exists()
    assert store.undo_library(retitled) == hand
    assert store.locate_library(retitled).read_text() == hand
    assert len(store.library_entries()) == 1


def test_sync_finds_inexact_mp3_seek_beyond_three_seconds():
    # Audacious reports the seek target but plays from ~3.2 s earlier.
    import array
    import random
    from echotype import sync
    rnd, rate = random.Random(7), sync.RATE
    song = [0] * (20 * rate)
    t = 0
    while t < len(song) - rate:
        t += int(rnd.uniform(.12, .45) * rate)
        for i in range(int(.08 * rate)):
            song[t + i] = int(rnd.uniform(-1, 1) * 12000)
    true, heard_start = 3.25, 8.0
    heard = song[int(heard_start * rate):int((heard_start + 4) * rate)]
    chunks, size = [], sync.FRAME * 4
    for k in range(0, len(heard), size):
        end_heard = heard_start + (k + len(heard[k:k + size])) / rate
        chunks.append((end_heard + true, True, array.array('h', heard[k:k + size]).tobytes()))
    samples, reported, skip = sync.stamped_frames(chunks)
    rec = sync.onset_envelope(samples)[skip:]
    reported = reported[skip:skip + len(rec)]
    rec = rec[:len(reported)]
    start = reported[0] - sync.SEEK_SEARCH - .5
    reference = sync.onset_envelope(song[int(start * rate):])
    assert all(abs(c - true) > .05 for c in sync.envelope_peaks(rec, reported, reference, start))
    found = sync.envelope_peaks(rec, reported, reference, start, search=sync.SEEK_SEARCH)
    assert abs(found[0] - true) <= .02, found


def test_update_notice_depends_on_version_install_and_dismissal():
    pytest.importorskip('gi')
    from echotype import updates
    assert updates.newer('2.0.10', '2.0.9') and updates.newer('v2.1.0', '2.0.4')
    assert not updates.newer('2.0.4', '2.0.4') and not updates.newer('', '2.0.4')
    settings = store.Settings()
    checker = updates.UpdateChecker(settings, lambda: None)
    checker.started = True
    assert checker.notice() is None                     # nothing newer known
    checker.latest = {'version': '9.0.0', 'url': 'https://example.invalid/r'}
    for kind, words in (('package', 'package manager'), ('source', 'install.sh'),
                        ('checkout', 'git pull'), ('flatpak', 'EchoType.flatpak')):
        checker.kind = kind
        notice = checker.notice()
        assert notice['action'] == 'open' and words in notice['text'] and '9.0.0' in notice['text']
    checker.portal = 'available'                        # the Flatpak repository has it
    assert checker.notice()['action'] == 'update'
    checker.portal = 'installed'
    assert checker.notice()['action'] == 'restart'
    checker.portal = 'failed'                           # desktop could not ask "Update EchoType?"
    assert checker.notice()['action'] == 'copy' and 'flatpak update' in checker.notice()['command']
    checker.portal = None
    settings['update_dismissed'] = '9.0.0'
    assert checker.notice() is None                     # closed until the next version
    checker.latest = {'version': '9.0.1', 'url': 'u'}
    assert checker.notice() is not None
    checker._fetched({'version': '0.1', 'url': 'u'})     # GitHub says nothing newer
    assert checker.notice() is None and settings['update_checked'] > 0


def test_widget_positions_map_to_screen_edges():
    pytest.importorskip('gi')
    from echotype.ui import widget
    assert widget.anchors('center') == [] and widget.anchors('bottom') == ['bottom']
    assert widget.anchors('top-left') == ['top', 'left']
    assert store.DEFAULTS['widget_position'] in dict(widget.POSITIONS)
    assert store.DEFAULTS['widget_layer'] in dict(widget.LAYERS)


def test_prealign_only_takes_untouched_line_timed_lyrics(tmp_path):
    pytest.importorskip('gi')
    from echotype import prealign
    line = '[00:01.00]hello there\n[00:03.00]again\n'
    assert prealign.needs_timing(line)
    assert not prealign.needs_timing(None) and not prealign.needs_timing('[ar:x]\n[Chorus]\n')
    assert prealign.needs_timing('just words\n')  # plain lyrics are placed in the song
    assert not prealign.needs_timing('[00:01.00]<00:01.00>hello\n')
    assert not prealign.needs_timing('[tool:LRC Maker]\n' + line)
    assert not prealign.needs_timing('[x-echotype-timing:2]\n' + line)

    music = tmp_path / 'music'
    (music / '.hidden').mkdir(parents=True)
    for name in ('a.mp3', 'b.FLAC', 'cover.jpg', '.hidden/c.mp3'):
        (music / name).write_bytes(b'x')
    assert [p.name for p in prealign.audio_files(music)] == ['a.mp3', 'b.FLAC']

    power = tmp_path / 'power'
    assert prealign.on_mains(power)                      # no adapter listed
    (power / 'AC').mkdir(parents=True)
    (power / 'AC' / 'type').write_text('Mains\n')
    (power / 'AC' / 'online').write_text('0\n')
    assert not prealign.on_mains(power)
    (power / 'AC' / 'online').write_text('1\n')
    assert prealign.on_mains(power)


def test_prealigner_runs_one_song_yields_and_cleans_up(tmp_path, monkeypatch):
    import pytest
    pytest.importorskip('gi')
    from echotype import prealign, store
    monkeypatch.setattr(store, 'cache_dir', lambda: tmp_path / 'cache')
    monkeypatch.setattr(prealign, 'on_mains', lambda: True)
    music = tmp_path / 'music'
    music.mkdir()
    for name in ('one.mp3', 'two.mp3'):
        (music / name).write_bytes(b'x')
    monkeypatch.setattr(prealign, 'music_dir', lambda: music)
    monkeypatch.setattr(prealign.GLib, 'timeout_add_seconds', lambda *_: 0)
    monkeypatch.setattr(prealign.GLib, 'idle_add', lambda call, *args: call(*args))
    monkeypatch.setattr(prealign.threading, 'Thread', lambda target, daemon: type(
        'Now', (), {'start': staticmethod(target)}))

    def prepare(path, community=False):
        return {'xesam:title': path.stem, 'xesam:url': path.as_uri()}, '[00:01.00]hello there\n'
    monkeypatch.setattr(prealign, 'prepare', prepare)

    class Process:
        stopped = False

        def terminate(self):
            self.stopped = True

    class Aligner:
        current, queue = None, []

        def available(self):
            return True

        def submit(self, key, audio, lyrics, metadata):
            self.current = {'job': {'key': key, 'audio': str(audio)}, 'process': Process()}
            return True

    settings, aligner = {'prealign': False, 'community_sources': False}, Aligner()
    pre = prealign.Prealigner(settings, aligner)
    pre.step()
    assert aligner.current is None                       # off by default

    settings['prealign'] = True
    pre.step()
    job = aligner.current
    assert job['job']['audio'].endswith('one.mp3')
    pre.step()
    assert aligner.current is job                        # one at a time

    pre.yield_to(job['job']['key'])                      # the song being timed is the one played
    assert not job['process'].stopped
    pre.yield_to('another song')
    assert job['process'].stopped and [p.name for p in pre.todo] == ['two.mp3', 'one.mp3']

    aligner.current = None
    pre.step()
    key = aligner.current['job']['key']
    vocals = tmp_path / 'cache' / 'align-work' / key[:24]
    vocals.mkdir(parents=True)
    pre.finished('somebody else')
    assert vocals.exists()
    pre.finished(key)
    assert not vocals.exists()

    monkeypatch.setattr(prealign, 'on_mains', lambda: False)
    aligner.current = None
    pre.step()
    assert aligner.current is None                       # waits for mains power


def test_gpu_is_opt_in_and_keeps_the_pack_python(tmp_path, monkeypatch):
    import pytest
    pytest.importorskip('gi')
    from echotype.align import manager
    python = tmp_path / 'python'
    python.write_text('')
    aligner = manager.AlignManager({'align_python': str(python)}, lambda *_: None)
    monkeypatch.setattr(manager.shutil, 'which', lambda name: '/usr/bin/uv')
    command, = aligner.gpu_commands()
    assert str(python) in command and '--reinstall' in command and command[-1].endswith('/cu124')
    monkeypatch.setattr(manager.shutil, 'which', lambda name: None)
    command, = aligner.gpu_commands()
    assert command[0] == str(python) and '--force-reinstall' in command


def test_new_latin_languages_are_detected():
    from importlib import import_module
    detect = import_module('echotype.align.models').detect_language
    assert detect('ho perso la strada e non so più che cosa fare con te quando il sole va via e io sono qui') == 'it'
    assert detect('no sé qué hacer con todo lo que siento por ti cuando el sol se va y yo estoy aquí') == 'es'
    assert detect('je ne sais pas où tu vas dans la nuit avec moi et le jour qui vient pour nous') == 'fr'
    assert detect('ich weiß nicht was ich tun soll und die Nacht ist so lang für mich ohne dich') == 'de'
    assert detect('eu não sei o que fazer com você quando o sol se vai e tudo é meu por ela') == 'pt'
    assert detect('no sé què fer amb tot el que tinc quan els dies són llargs i jo no hi sóc amb tu però') == 'ca'
    assert detect('i want to be with you in the night and all the days we had are gone for me') == 'en'


def test_onset_lead_moves_only_times_measured_in_this_run():
    np = pytest.importorskip('numpy')
    worker = _load_worker()
    truth = [[(10.0, 'one'), (10.4, 'two')], [(12.0, 'three'), (12.5, 'four')],
             [(14.0, 'five'), (14.4, 'six')]]
    kept = [(10.05, 'one'), (10.45, 'two')]  # earlier timing, not re-measured in this refit
    rows = [(10.05, 'one two', kept)] + [(line[0][0], ' '.join(w for _, w in line), []) for line in truth[1:]]
    audio = np.zeros(int(20 * worker.RATE), np.float32)
    output, _report = worker.align_lines(rows, audio, audio, _FakeAligner(truth, hard=None), only={1, 2})
    by_body = {o[1]: o for o in output if o[1]}
    assert by_body['one two'][2] == kept and by_body['one two'][0] == 10.05
    lead = worker.ONSET_LEAD
    assert [round(t + lead, 2) for t, _ in by_body['five six'][2]] == [14.0, 14.4]
    assert by_body['five six'][0] == by_body['five six'][2][0][0]


def test_english_model_choice_reaches_the_worker(tmp_path, monkeypatch):
    import os
    import pytest
    pytest.importorskip('gi')
    from echotype import store
    from echotype.align import manager, models
    assert store.DEFAULTS['english_model'] == 'accurate'
    assert set(models.ENGLISH_MODELS) == {'accurate', 'fast'}
    assert models.ENGLISH_MODELS['accurate'] == models.ENGLISH
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))
    seen = []
    read, write = os.pipe()

    class Process:
        stdout = os.fdopen(read)

    monkeypatch.setattr(manager.subprocess, 'Popen', lambda argv, **kw: seen.append(argv) or Process())
    for choice, flag in (('accurate', False), ('fast', True)):
        aligner = manager.AlignManager({'english_model': choice}, lambda *_: None)
        aligner.available = lambda: True
        aligner.queue = [{'key': 'k' * 24, 'audio': 'song.flac', 'lyrics': '[00:01.00]words', 'metadata': {},
                          'mode': 'align', 'only': None, 'cleanup': [], 'queued': 0.0}]
        aligner._next()
        assert ('--english-model' in seen[-1]) == flag
        if flag:
            assert seen[-1][seen[-1].index('--english-model') + 1] == 'fast'
    os.close(write)
