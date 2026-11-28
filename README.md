# EchoType

Big, word-synced lyric captions for whatever you are playing on Linux. A few
uppercase words at a time, on a translucent black window you can put on a
second screen or capture in OBS.

- **Any player.** Follows any MPRIS player: Spotify, mpv, VLC, Audacious,
  Strawberry, Rhythmbox, Elisa, browsers, MPD via mpDris2…
- **Any desktop.** It is a normal GTK4 window, so it works on GNOME, KDE,
  Sway, Hyprland and X11 alike.
- **Word timing, not guesses.** If only line-timed lyrics exist, EchoType can
  separate the vocals and *align every word* to the voice on your own
  computer, also for streamed songs and in 24 languages. Nothing is uploaded.
- **Fixable.** Lines the aligner was unsure about are marked; tap them in time
  with the song and they are re-measured. Songs with no lyrics anywhere can be
  transcribed with Whisper.

## Install

**Flatpak:** `flatpak-builder --user --install --force-clean build packaging/flatpak/io.github.resirect.EchoType.yml`
(GNOME 51 runtime).
**Arch (AUR):** `packaging/aur/PKGBUILD`.

Otherwise install GTK4, libadwaita and PyGObject from your distribution, then
run the installer:

| Distro | Packages |
| --- | --- |
| Arch / Manjaro and similar | `python-gobject gtk4 libadwaita ffmpeg` |
| Fedora | `python3-gobject gtk4 libadwaita ffmpeg-free` |
| Debian / Ubuntu (24.04+) | `python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 ffmpeg` |
| openSUSE | `python3-gobject python3-gobject-cairo typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 ffmpeg` |

```sh
git clone https://github.com/resirect/echotype && cd echotype
./install.sh          # uses pipx if present, otherwise pip --user
echotype              # or launch "EchoType" from your app menu
echotype --demo       # preview without a player
```

`ffmpeg` is optional (alignment can decode audio without it). Recording
streamed songs needs the GStreamer "good" plugins (`pulsesrc`) or `parec`,
which every PulseAudio or PipeWire desktop has.

### Player notes

| Player | Needs |
| --- | --- |
| Audacious | Enable the **MPRIS 2 Server** plugin |
| mpv | the `mpv-mpris` plugin |
| MPD (ncmpcpp, …) | `mpDris2` |
| Firefox | if it is not detected, set `media.hardwaremediakeys.enabled` to `true` in `about:config` |
| Spotify | works; if its position is stuck at 0, EchoType uses its own clock |

With several players open, EchoType follows the one that is playing. To pin
one, open **Tab → Timing → Player**.

## Keys

| Key | Action |
| --- | --- |
| `Tab` | settings (`D` also works) |
| `F` / double-click | fullscreen (`Esc` leaves) |
| `1` `2` `3` | words per caption |
| `Space` / `S` | play-pause / stop |
| `←` `→` | seek 5 s (or click the progress bar) |
| `[` `]` | this song's lyrics 0.1 s earlier / later; `R` resets |
| `L` | load a `.lrc` / `.elrc` / `.ttml` file for this song |
| `A` | align this song's words now (transcribe it if it has no lyrics) |
| `E` | fix timing for this song |
| `T` | tap: the selected line starts *now* (while fixing) |
| `B` | lyrics library |
| `V` | show / hide the play button and timer |
| `Q` | quit |

## How lyrics are found and timed

1. **Your library** (`~/.local/share/echotype/lyrics`). Lyrics you load, edit
   or align are kept per recording and always win.
2. **A file beside the audio**: `song.lrc`, `song.elrc` or `song.ttml`.
3. **[LRCLIB](https://lrclib.net)**, a free and open lyrics database (usually
   line-timed). A result is only used if its length matches your recording, so
   timing from another version (sped up, live, remaster) is never borrowed.
4. **Community sources (off by default).** NetEase and Better Lyrics often
   have word timing, but they are unofficial endpoints that may break or object
   to third-party use, and song info goes to their servers. Turn them on under
   **Tab → Lyrics** if you accept that.

### Word alignment

Line-timed lyrics only say when a line starts, so every word inside it has to
be guessed. EchoType fixes this locally:

1. **Demucs** isolates the vocals.
2. A **wav2vec2** model force-aligns the *known* lyric text, one line at a time,
   inside that line's own time window. A repeated chorus therefore cannot be
   matched to the wrong repetition.
3. Each line gets a confidence score. Lines that fail the checks keep their
   original line timing instead of getting confident nonsense.

To set it up, go to **Tab → Timing → Alignment pack → Install** (about 1.5 GB:
PyTorch CPU, Demucs, the aligner model; needs `uv` or Python 3.10–3.12).
After that, new local songs with line-timed lyrics are aligned automatically
on first play. This takes a few minutes per song at low CPU priority, and
the result is saved.

**Streamed songs** (Spotify, a browser, anything without a local file): turn
on **Tab → Timing → Align streamed songs**. EchoType then records the system
sound output while the song plays the first time and aligns from that
recording. It only uses the monitor of your output device (never the
microphone), keeps the recording on your computer and deletes it after
alignment. Other sounds playing at the same time end up in the recording.
In a test, timing from a recorded stream matched timing from the file to
within 8 ms (median).

On a hand-checked test song (383 words, line timestamps
jittered by ±0.5 s):

| | words within 0.2 s of hand timing |
| --- | --- |
| syllable estimate (EchoType 1.x) | 31% |
| local alignment | **77%** (88% on accepted lines, median error 12 ms) |

**Languages.** English uses the built-in model. Russian, Ukrainian, Greek,
Japanese, Chinese, Korean, Arabic, Persian, Georgian, Telugu, Malayalam,
Portuguese, Dutch, Polish, Czech, Slovak, Hungarian, Finnish, Turkish,
Romanian, Swedish, Catalan and Indonesian each need a model (~1.2 GB) from
Hugging Face. Allow that under **Tab → Timing → Download language models**.
The language comes from the lyrics' script and common words, or an LRC
`[la:xx]` tag. Only freely licensed models are used (Apache-2.0, CC-BY-4.0,
CC0); the popular MMS and VoxPopuli models are non-commercial and are not.
Other Latin-script languages use the English model. These large models are
confident even when wrong, so they get a stricter gate. On a Russian test
song, 52% of words were within 0.2 s, against 46% for line timing spread by
syllables.

**Fixing timing (`E`).** The fix panel (it slides in beside the captions, like settings and the library) lists every line: ✓ measured, ! not
confirmed, · line timing only. Select a line, play the song and press `T` the
moment it starts. The line moves there and the next line is selected. **Re-align
tapped lines** then measures the words inside them, searching only ±0.35 s
around each tap. Everything else stays untouched, and `Undo` restores the
previous version.

**No lyrics anywhere.** With **Tab → Timing → Transcribe automatically**, or
`A` on a song without lyrics, Whisper writes the lyrics from the vocals. On
*Fine* it got 74% of the words right, and 85% of those were within 0.1 s.
Transcribed lyrics are labelled and should be checked in the library (`B`).

### Look

**Tab → Display** sets the caption colour from a fixed colour, the album art,
the desktop wallpaper or the system accent colour (xdg-desktop-portal). The
wallpaper is read from GNOME, Cinnamon, MATE, KDE Plasma, XFCE and LXQt, and
from swww, hyprpaper, swaybg, waypaper, feh, nitrogen and Noctalia; you can
also pick an image yourself. Window size presets (16:9, 9:16 for vertical
video, square, captions strip) work on floating window managers; tiling
layouts decide sizes themselves.

### Sync check

Some players report a position that is not what you hear: Audacious on
PipeWire, for example, can run more than a second ahead depending on how much
audio it has buffered. For songs that are local files, EchoType listens to the
sound output for 4 seconds after each play, seek or new song, matches it with
the file and corrects its clock (the status line shows the correction). The
recording stays in memory and is discarded at once. Turn it off in
**Tab → Timing → Check sync with the speakers**. It needs `pulsesrc`
(GStreamer "good" plugins) or `parec`, and decodes with ffmpeg or GStreamer.

### Offsets

If every song feels early or late (Bluetooth headphones, for example), set
**Tab → Timing → Global offset**. Positive values show lyrics later. `[` and `]`
adjust just the current song. Standard LRC `[offset:]` tags are respected.

## Privacy

Only title, artist, album and length are sent to lyric services. Audio is
never uploaded. Alignment, recording and transcription run entirely on your
machine; the sync check's few seconds of recorded output never leave memory.
Model downloads come from PyPI and Hugging Face, only when you allow
them.

## Development

```sh
python -m echotype --demo
python -m pytest            # pure-Python tests; no GTK or torch needed
python data/icons/make_icons.py   # redraw the icons
```

| Module | Role |
| --- | --- |
| `echotype/player.py` | MPRIS discovery and position interpolation |
| `echotype/lrc.py` | LRC/ELRC/TTML/YRC parsing |
| `echotype/captions.py` | caption cues |
| `echotype/providers.py` | lyric sources |
| `echotype/store.py` | XDG paths, settings, library |
| `echotype/align/` | alignment manager, worker, CTC aligner, language models |
| `echotype/capture.py` | recording streamed songs from the output monitor |
| `echotype/colors.py` | album art / wallpaper / accent colours |
| `echotype/ui/` | GTK4 window, side panels: settings, fix timing, library |
| `packaging/` | Flatpak manifest, AUR PKGBUILD |

## Credits

- Caption font *EchoType Display* is derived from
  [Tektur](https://github.com/hyvyys/Tektur) (SIL OFL 1.1).
- Vocal separation: [Demucs](https://github.com/facebookresearch/demucs).
- Alignment models: torchaudio `WAV2VEC2_ASR_BASE_960H` (MIT); per-language
  wav2vec2 XLSR fine-tunes by their Hugging Face authors (listed in
  `echotype/align/models.py` with their licences).
- Transcription: [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT).
- Lyrics: [LRCLIB](https://lrclib.net).

MIT licence.
