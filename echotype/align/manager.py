"""GUI-side manager for the optional alignment pack.

The pack is a separate Python environment (torch CPU + torchaudio + demucs)
so the GTK app itself has no heavy dependencies. Jobs run one at a time in
a niced subprocess; results land in the lyric library.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from gi.repository import GLib

from ..store import cache_dir, data_dir
from ..i18n import _

WORKER = Path(__file__).resolve().parent / 'worker.py'
PACK_VERSION = '2'
REQUIREMENTS = ['demucs==4.0.1', 'soundfile', 'safetensors', 'huggingface_hub',
                # Whisper, for songs without lyrics. PyAV 17 dropped an API faster-whisper 1.2.1 uses.
                'faster-whisper==1.2.1', 'av==16.0.1']
OPTIONAL = {'languages': 'safetensors, huggingface_hub', 'transcription': 'faster_whisper'}
TORCH = ['torch==2.5.1', 'torchaudio==2.5.1']
TORCH_INDEX = 'https://download.pytorch.org/whl/cpu'
TORCH_INDEX_GPU = 'https://download.pytorch.org/whl/cu124'


def nvidia_present():
    return os.path.exists('/proc/driver/nvidia/version') or os.path.exists('/dev/nvidiactl')


def env_dir():
    return data_dir() / 'align-env'


def pack_python(settings):
    custom = settings.get('align_python') or ''
    if custom and Path(custom).is_file():
        return custom
    candidate = env_dir() / 'bin' / 'python'
    return str(candidate) if candidate.is_file() else None


def setup_commands():
    """Commands that build the pack; uv is preferred (it fetches Python 3.12).

    ``--no-cache``: uv would otherwise keep a second copy of PyTorch (~1 GB)
    in its cache after installing."""
    env = env_dir()
    uv = shutil.which('uv')
    python = str(env / 'bin' / 'python')
    if uv:
        return [[uv, 'venv', '--no-cache', '--python', '3.12', '--seed', str(env)],
                [uv, 'pip', 'install', '--no-cache', '--python', python, *TORCH, '--index-url', TORCH_INDEX],
                [uv, 'pip', 'install', '--no-cache', '--python', python, *REQUIREMENTS]]
    base = next((shutil.which(p) for p in ('python3.12', 'python3.11', 'python3.10') if shutil.which(p)), None)
    if not base:
        return None
    return [[base, '-m', 'venv', str(env)],
            [python, '-m', 'pip', 'install', *TORCH, '--index-url', TORCH_INDEX],
            [python, '-m', 'pip', 'install', *REQUIREMENTS]]


class AlignManager:
    def __init__(self, settings, on_event):
        """on_event(kind, payload): kind in {'progress', 'done', 'failed', 'setup'}."""
        self.settings = settings
        self.on_event = on_event
        self.queue = []
        self.current = None   # dict(job, process, out)
        self.verified = None  # None unknown, True/False after import check
        self.features = set()  # optional parts of the pack that import fine
        self.gpu = None        # None unknown, True/False: the pack can use the graphics card

    # --- pack state ----------------------------------------------------------
    def available(self):
        """Non-blocking: starts a background import check the first time."""
        python = pack_python(self.settings)
        if not python:
            return False
        if self.verified is None:
            self.verified = 'checking'

            def check():
                try:
                    subprocess.run([python, '-c', 'import torch, torchaudio, demucs'], check=True,
                                   timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    ok = True
                except (OSError, subprocess.SubprocessError):
                    ok = False
                features = set()
                for name, modules in OPTIONAL.items():
                    if ok and subprocess.run([python, '-c', 'import ' + modules], stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL, timeout=120).returncode == 0:
                        features.add(name)
                self.features = features
                self.gpu = None
                if ok and nvidia_present():
                    # Reads the build only; asking CUDA itself would wake the card.
                    self.gpu = subprocess.run(
                        [python, '-c', 'import sys, torch; sys.exit(torch.version.cuda is None)'],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120).returncode == 0
                GLib.idle_add(self._checked, ok)
            threading.Thread(target=check, daemon=True).start()
        return self.verified is True

    def _checked(self, ok):
        self.verified = ok
        self.on_event('setup', {'done': ok, 'checked': True})
        self._next()
        return False

    def outdated(self):
        return self.verified is True and set(OPTIONAL) - self.features

    def gpu_commands(self):
        """Swap the pack's PyTorch for the CUDA build, keeping the rest."""
        python, uv = pack_python(self.settings), shutil.which('uv')
        if not python:
            return None
        tool = [uv, 'pip', 'install', '--no-cache', '--python', python] if uv else [python, '-m', 'pip', 'install']
        # Same version number as the CPU build, so it must be forced.
        again = '--reinstall' if uv else '--force-reinstall'
        return [[*tool, again, *TORCH, '--index-url', TORCH_INDEX_GPU]]

    def install(self, update=False, gpu=False):
        commands = setup_commands()
        if update and pack_python(self.settings):
            python = pack_python(self.settings)
            uv = shutil.which('uv')
            commands = [[uv, 'pip', 'install', '--no-cache', '--python', python, *REQUIREMENTS] if uv
                        else [python, '-m', 'pip', 'install', *REQUIREMENTS]]
        if gpu:
            commands = self.gpu_commands()
        if not commands:
            self.on_event('setup', {'error': _('Install "uv" or Python 3.10–3.12 first.')})
            return
        steps = ([_('Downloading graphics card support (about 3 GB)')] if gpu else
                 [_('Updating the pack')] if update else
                 [_('Creating environment'), _('Installing PyTorch (CPU, ~800 MB download)'),
                  _('Installing Demucs and Whisper')])

        def run():
            for index, command in enumerate(commands):
                GLib.idle_add(self.on_event, 'setup', {'stage': steps[index], 'step': index + 1,
                                                       'steps': len(commands)})
                result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                if result.returncode:
                    tail = (result.stderr or '').strip().splitlines()[-1:] or ['']
                    GLib.idle_add(self.on_event, 'setup', {'error': steps[index] + ' failed: ' + tail[0]})
                    return
            self.verified = None
            GLib.idle_add(self.available)
        threading.Thread(target=run, daemon=True).start()

    # --- jobs ----------------------------------------------------------------
    @staticmethod
    def failed_marker(key):
        return cache_dir() / 'align-failed' / key[:24]

    def busy_with(self, key):
        return (self.current and self.current['job']['key'] == key) or any(j['key'] == key for j in self.queue)

    def job_state(self, key):
        """What is being done for *key*: None, or a dict with 'mode' ('align'
        or 'transcribe'), 'running' (False while queued), the worker's last
        'stage' and 'progress' (0..1 or None) and when it 'started'."""
        current = self.current
        if current and current['job']['key'] == key:
            return {'mode': current['job']['mode'], 'running': True, 'stage': current['last'],
                    'progress': current['progress'], 'started': current['started']}
        for job in self.queue:
            if job['key'] == key:
                return {'mode': job['mode'], 'running': False, 'stage': '', 'progress': None,
                        'started': job['queued']}
        return None

    def submit(self, key, audio, lyrics, metadata, mode='align', only=None, cleanup=()):
        """mode 'align' (lyrics given) or 'transcribe' (lyrics None). ``only``:
        body-line indices to re-align, keeping the rest. ``cleanup``: paths
        removed after the job (recorded audio)."""
        if self.busy_with(key) or (only is None and self.failed_marker(key).exists()):
            return False
        self.queue.append({'key': key, 'audio': str(audio), 'lyrics': lyrics, 'metadata': metadata,
                           'mode': mode, 'only': sorted(only) if only else None,
                           'cleanup': [str(p) for p in cleanup], 'queued': time.monotonic()})
        self._next()
        return True

    def _next(self):
        if self.current or not self.queue or not self.available():
            return
        job = self.queue.pop(0)
        tmp = Path(tempfile.mkdtemp(prefix='echotype-align-'))
        work = cache_dir() / 'align-work' / job['key'][:24]
        argv = [pack_python(self.settings), str(WORKER), '--audio', job['audio'],
                '--out', str(tmp / 'out.json'), '--workdir', str(work)]
        if job['mode'] == 'transcribe':
            argv += ['--transcribe', '--whisper', self.settings.get('whisper_model') or 'small']
        else:
            (tmp / 'in.lrc').write_text(job['lyrics'], encoding='utf-8')
            argv += ['--lyrics', str(tmp / 'in.lrc')]
        if job['only']:
            argv += ['--only', ','.join(map(str, job['only']))]
        if self.settings.get('use_gpu'):
            argv += ['--device', 'auto']
        if self.settings.get('english_model') == 'fast':
            argv += ['--english-model', 'fast']
        if self.settings.get('download_models'):
            argv.append('--allow-download')
        process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                   preexec_fn=lambda: os.nice(10), env={**os.environ, 'PYTHONUNBUFFERED': '1'})
        self.current = {'job': job, 'process': process, 'tmp': tmp, 'last': '', 'missing': None,
                        'work': work, 'progress': None, 'started': time.monotonic()}
        channel = GLib.IOChannel.unix_new(process.stdout.fileno())
        GLib.io_add_watch(channel, GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN | GLib.IOCondition.HUP,
                          self._readable)

    def _readable(self, channel, condition):
        current = self.current
        if not current:
            return False
        line = current['process'].stdout.readline()
        if line:
            try:
                event = json.loads(line)
                current['last'] = event.get('stage', '')
                if event.get('progress') is not None:
                    current['progress'] = float(event['progress'])
                if event.get('missing'):
                    current['missing'] = event['missing']
                    current['unavailable'] = bool(event.get('unavailable'))
                self.on_event('progress', {'key': current['job']['key'], **event})
            except ValueError:
                pass
            return True
        code = current['process'].wait()
        out = current['tmp'] / 'out.json'
        job = current['job']
        self.current = None
        try:
            self._finished(job, current, code, out)
        finally:
            # Whatever happened above (a full disk, a broken result), the
            # queue must go on: one bad song must not stop all later ones.
            shutil.rmtree(current['tmp'], ignore_errors=True)
            for path in job.get('cleanup') or ():
                Path(path).unlink(missing_ok=True)
            if job.get('cleanup') and code == 0:
                shutil.rmtree(current['work'], ignore_errors=True)  # derived from a system recording
            self._next()
        return False

    def _finished(self, job, current, code, out):
        result = None
        if code == 0:
            try:
                result = json.loads(out.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                current['last'] = 'no result'
        if result is not None:
            self.on_event('done', {**job, **result})
        elif code < 0:
            pass  # cancelled
        elif current['missing'] and not current.get('unavailable'):
            # Not a failure of this song: retried once the model may be downloaded.
            self.on_event('failed', {**job, 'error': current['last'], 'missing': current['missing']})
        else:
            marker = self.failed_marker(job['key'])
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(current['last'])
            self.on_event('failed', {**job, 'error': current['last']})

    def cancel_all(self):
        self.queue.clear()
        if self.current:
            self.current['process'].terminate()


if __name__ == '__main__':  # pragma: no cover - manual helper
    print(setup_commands(), file=sys.stderr)
