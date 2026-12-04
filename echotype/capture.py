"""Record a streamed song from the system output so it can be aligned.

Streamed tracks (Spotify, browsers) have no file to analyse. With the
opt-in "align streamed songs" setting, EchoType records the default output's
*monitor* while such a song plays and places every chunk on the song's own
timeline using the player position, so pauses and seeks don't break it.
When enough of the song is covered, it becomes a WAV in the cache, gets
aligned like a local file, and is deleted afterwards.

Works with PulseAudio and PipeWire (through pipewire-pulse): GStreamer's
``pulsesrc`` is used when available, ``parec`` otherwise. The monitor is
always named explicitly (``<sink>.monitor``), because ``@DEFAULT_MONITOR@``
can resolve to the microphone under PipeWire.
"""
import functools
import os
import shutil
import subprocess
import threading
import wave
from pathlib import Path
from .i18n import _

RATE = 44100
CHANNELS = 2
FRAME = 2 * CHANNELS          # s16le
BIN = .5                      # coverage resolution, seconds
LATENCY = 0.0                 # capture delay vs. reported position; measured +-0.02 s with mpv on PipeWire
RESYNC = .12                  # a jump bigger than this (seek) restarts the write cursor
MAX_SECONDS = 15 * 60
NEEDED = .85                  # fraction of the song that must be recorded


def default_sink():
    """Name of the default output device, or None."""
    override = os.environ.get('ECHOTYPE_CAPTURE_SINK')
    if override:
        return override
    if shutil.which('pactl'):
        try:
            name = subprocess.run(['pactl', 'get-default-sink'], capture_output=True, text=True,
                                  timeout=3).stdout.strip()
            if name:
                return name
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        import gi
        gi.require_version('Gst', '1.0')
        from gi.repository import Gst
        Gst.init(None)
        monitor = Gst.DeviceMonitor()
        monitor.add_filter('Audio/Sink', None)
        monitor.start()
        try:
            for device in monitor.get_devices():
                props = device.get_properties()
                if props and props.has_field('is-default') and props.get_value('is-default'):
                    for field in ('node.name', 'device.name'):
                        if props.has_field(field):
                            return props.get_value(field)
        finally:
            monitor.stop()
    except (ImportError, ValueError):
        pass
    return None


def _gst_core():
    """GStreamer, if installed (decoding needs no pulsesrc)."""
    try:
        import gi
        gi.require_version('Gst', '1.0')
        from gi.repository import Gst
        Gst.init(None)
        return Gst
    except (ImportError, ValueError):
        return None


def _gst():
    try:
        import gi
        gi.require_version('Gst', '1.0')
        from gi.repository import Gst
        Gst.init(None)
        return Gst if Gst.ElementFactory.find('pulsesrc') else None
    except (ImportError, ValueError):
        return None


@functools.cache
def available():
    """Whether the sound output can be recorded (does not change while running)."""
    return bool(_gst() or shutil.which('parec'))


class Recorder:
    """Records one song. ``position()`` returns (seconds, playing) for it."""

    def __init__(self, key, duration, position):
        self.key = key
        self.duration = min(float(duration), MAX_SECONDS)
        self.position = position
        self.buffer = bytearray(int(self.duration * RATE) * FRAME)
        self.bins = bytearray(int(self.duration / BIN) + 1)
        self.lock = threading.Lock()
        self.pipeline = self.process = None
        self.error = None
        self.cursor = None  # frame where the next contiguous chunk goes

    # --- lifetime ------------------------------------------------------------
    def start(self):
        sink = default_sink()
        if not sink:
            self.error = _('no audio output found')
            return False
        device = sink if sink.endswith('.monitor') else sink + '.monitor'
        Gst = _gst()
        if Gst:
            description = ('pulsesrc device="%s" client-name=EchoType buffer-time=40000 latency-time=10000 '
                           '! audioconvert ! audioresample ! audio/x-raw,format=S16LE,rate=%d,channels=%d,'
                           'layout=interleaved ! appsink name=out emit-signals=true sync=false max-buffers=64'
                           % (device.replace('"', ''), RATE, CHANNELS))
            try:
                self.pipeline = Gst.parse_launch(description)
            except Exception as exc:  # noqa: BLE001 - GLib.Error
                self.error = str(exc)
                return False
            sink_element = self.pipeline.get_by_name('out')
            sink_element.connect('new-sample', self._sample)
            self.pipeline.get_bus().add_signal_watch()
            self.pipeline.get_bus().connect('message::error', self._gst_error)
            self.pipeline.set_state(Gst.State.PLAYING)
            return True
        if shutil.which('parec'):
            self.process = subprocess.Popen(
                ['parec', '--device=' + device, '--format=s16le', '--rate=%d' % RATE,
                 '--channels=%d' % CHANNELS, '--latency-msec=20', '--client-name=EchoType', '--raw'],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            threading.Thread(target=self._read_pipe, daemon=True).start()
            return True
        self.error = _('install GStreamer "good" plugins or pulseaudio-utils (parec)')
        return False

    def stop(self):
        if self.pipeline:
            from gi.repository import Gst
            self.pipeline.set_state(Gst.State.NULL)
            self.pipeline = None
        if self.process:
            self.process.terminate()
            self.process = None

    # --- data ----------------------------------------------------------------
    def _gst_error(self, bus, message):
        self.error = message.parse_error()[0].message
        self.stop()

    def _sample(self, sink):
        sample = sink.emit('pull-sample')
        if sample:
            buffer = sample.get_buffer()
            ok, info = buffer.map(1)  # Gst.MapFlags.READ
            if ok:
                try:
                    self.add(bytes(info.data))
                finally:
                    buffer.unmap(info)
        return 0  # Gst.FlowReturn.OK

    def _read_pipe(self):
        process = self.process
        while process and process.poll() is None:
            data = process.stdout.read(RATE * FRAME // 20)
            if not data:
                break
            self.add(data)

    def add(self, data, now=None):
        """Place a chunk that just arrived on the song timeline."""
        seconds, playing = self.position() if now is None else (now, True)
        if not playing:
            self.cursor = None
            return
        frames = len(data) // FRAME
        first = int(round((seconds - LATENCY) * RATE)) - frames
        if self.cursor is not None and abs(first - self.cursor) < RESYNC * RATE:
            # Continuous playback: write contiguously, drifting gently toward
            # the player clock instead of jittering with every reading.
            first = self.cursor + int((first - self.cursor) / 32)
        self.cursor = first + frames
        skip = max(0, -first)
        first = max(0, first)
        last = min(first + frames - skip, len(self.buffer) // FRAME)
        if last <= first:
            return
        with self.lock:
            self.buffer[first * FRAME:last * FRAME] = data[skip * FRAME:(skip + last - first) * FRAME]
            for b in range(int(first / RATE / BIN), int(last / RATE / BIN)):
                self.bins[b] = 1

    @property
    def coverage(self):
        return sum(self.bins) / max(1, len(self.bins) - 1)

    def ready(self):
        return self.coverage >= NEEDED

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock, wave.open(str(path), 'wb') as out:
            out.setnchannels(CHANNELS)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(bytes(self.buffer))
        return path
