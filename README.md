# EchoType

**Live, word-synced lyrics for whatever you're playing.**

![EchoType showing "It'll be fine" in big yellow letters](data/screenshots/1-captions.png)

EchoType opens a window that shows the lyrics of the current song a few big
words at a time, lighting up each word as it is sung, or the whole line with
a karaoke sweep. It works with almost any
music player on Linux, so you don't have to change how you listen. Put it on a
second screen, keep it in a corner, or add it to OBS as a transparent
overlay for streams and videos.

- Works with Spotify, VLC, mpv, Audacious, Rhythmbox, Strawberry, Elisa,
  browsers and most other players.
- Works on any Linux desktop: GNOME, KDE, Hyprland, Sway, X11…
- Finds lyrics by itself, and can time every word to the singer's voice.
  This runs on your computer; your music is never uploaded.
- In English and Russian (it follows your system; **All settings → General →
  Language** changes it).

## Install

There are two ways to install EchoType. Both add it to your app menu with
its icon.

| | Flatpak | Install script |
| --- | --- | --- |
| Works on | any Linux system | Arch, Fedora, Ubuntu/Debian, openSUSE and similar |
| Needs extra system packages | no, everything comes bundled | yes, a few standard ones |
| Music it can see | your **Music** and **Downloads** folders | everywhere |
| Download size | large (the GNOME runtime, the first time) | small |
| Updates | EchoType tells you and installs them in one click | EchoType tells you; `git pull` and run the script again |
| Best for | most people | music stored outside those folders, or trying the newest changes |

### Option 1: Flatpak

**The easy way:** open
[this install link](https://resirect.github.io/echotype/echotype.flatpakref)
with your software centre (GNOME Software, KDE Discover), or paste this into a
terminal:

```sh
flatpak install --user https://resirect.github.io/echotype/echotype.flatpakref
```

When a new version is out, EchoType shows a note with an **Update** button
(it also arrives with your other Flatpak updates). The first time, it
also downloads the GNOME runtime from Flathub. You need Flatpak itself, which
most systems already have (otherwise see
[flatpak.org/setup](https://flatpak.org/setup/)).

Prefer a single file? Each
[release](https://github.com/resirect/echotype/releases/latest) also has
`EchoType.flatpak` (`flatpak install --user EchoType.flatpak`), but that one
does not update itself.

**Or build it yourself.** You need Flatpak and its builder; paste the line for
your system to get both:

| Your system | Command |
| --- | --- |
| Arch, Manjaro and similar | `sudo pacman -S flatpak flatpak-builder git` |
| Fedora | `sudo dnf install flatpak flatpak-builder git` |
| Ubuntu, Debian, Mint | `sudo apt install flatpak flatpak-builder git` |
| openSUSE | `sudo zypper install flatpak flatpak-builder git` |

Then build and install EchoType (this downloads the GNOME runtime the first
time, so it takes a while):

```sh
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
git clone https://github.com/resirect/echotype
cd echotype
flatpak-builder --user --install --install-deps-from=flathub --force-clean build packaging/flatpak/io.github.resirect.EchoType.yml
```

EchoType is now in your app menu. Typing
`flatpak run io.github.resirect.EchoType` in a terminal shows the lyrics right
in the terminal ([In the terminal](#in-the-terminal) shows how to shorten that
to `echotype`).

### Option 2: Install script

First install a few standard packages. Paste the line for your system:

| Your system | Command |
| --- | --- |
| Arch, Manjaro and similar | `sudo pacman -S python-gobject gtk4 libadwaita ffmpeg git python-pipx` |
| Fedora | `sudo dnf install python3-gobject gtk4 libadwaita ffmpeg-free git pipx` |
| Ubuntu 24.04+, Debian, Mint | `sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 ffmpeg git pipx` |
| openSUSE | `sudo zypper install python3-gobject python3-gobject-cairo typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 ffmpeg git python3-pipx` |

Then download and install EchoType:

```sh
git clone https://github.com/resirect/echotype
cd echotype
./install.sh
```

EchoType is now in your app menu. Typing `echotype` in a terminal shows the
lyrics right in the terminal; `echotype --window` opens the window. If the
menu entry or the command doesn't work, run
`pipx ensurepath`, then log out and back in.

To update later, run `git pull` and then `./install.sh` again in the same
folder.

### Try it first

Not sure it will work for you? Add `--demo` when starting it
(`echotype --demo`, or `flatpak run io.github.resirect.EchoType --demo`). It
shows the captions with a built-in song, no music player needed.

One-click installs from Flathub and the Arch User Repository are planned.

## Your first song

1. **Start your music player and play a song.**
2. **Open EchoType.** It notices the song by itself and looks for lyrics.
   When it finds them, the captions start.
3. **Press `Tab`** for quick settings beside the captions: caption style,
   text size, colour, sync and the current song's actions. Press `Tab` or
   `Esc` again to close them. The **All settings** button at the bottom
   opens a window with everything else, sorted into pages, with a search.
4. **Press `F`** (or double-click) for fullscreen.

That's all you need for everyday use. Everything below is for when you want
more.

### Better timing for every word (optional)

Most lyrics found online only say when each *line* starts, so EchoType has
to guess the words in between. It can do much better by listening to the
song itself:

1. Press `Tab`, click **All settings**, open **Word timing** and choose
   **Alignment pack → Install**.
   This is a one-time download of about 2.4 GB with the **Accurate** English
   model (the default) or 1.5 GB with **Fast**. The first-start screen asks
   which; **Word timing → English model** changes it later. Accurate places
   more words exactly on time (see [the roadmap](docs/ROADMAP.md)) and takes
   about twice as long on a computer without an NVIDIA card. Songs already
   timed keep their timing when you switch.
2. From then on, every song with a music file on your computer is timed
   word by word the first time you play it. It runs in the background and
   takes a few minutes per song, longer on slower computers (the lyrics show
   line by line meanwhile). A card in the top-left corner shows it is
   working: the current step, how far along it is and how long it has taken.
   The result is saved, so each song only needs it once.

Use Spotify or a browser? Turn on **All settings → Word timing → Align streamed songs**.
EchoType then records what your speakers play during the song's first play
and times the words afterwards. It records only your computer's sound
output, never the microphone, and deletes the recording when it's done.

Have an NVIDIA graphics card? **All settings → Word timing → Advanced →
Use the NVIDIA graphics card → Add** replaces the pack's PyTorch with one that can use it (about 3 GB), which
times songs many times faster with the same result. Without enough free
graphics memory EchoType uses the processor as before. Songs without lyrics
are still transcribed on the processor.

Songs in Russian, Ukrainian, Japanese, Chinese, Korean, Portuguese, Polish
and 16 other languages need an extra download (about 1.2 GB per language).
Allow it under **All settings → Word timing → Advanced → Download
language models**. Spanish, French,
German and Italian work without one, and get more exact with it.

## Keyboard shortcuts

| Key | What it does |
| --- | --- |
| `Tab` | Quick settings (**All settings** at the bottom) |
| `F` or double-click | Fullscreen (`Esc` leaves) |
| `W` | Desktop widget (see below) |
| `1` `2` `3` | Show 1, 2 or 3 words at a time |
| `K` | Whole line with a karaoke sweep / a few big words |
| `Space` | Play / pause |
| `←` `→` | Jump back / forward 5 seconds |
| `[` `]` | Show this song's lyrics a little earlier / later (`R` resets) |
| `(` `)` | The same for every song from this player (`Ctrl`+`R` resets) |
| `{` `}` | The same for every song (`Shift`+`R` resets) |
| `Y` | Second line: translation, romanized, off |
| `X` | Export this song's lyrics |
| `B` | Your lyrics library |
| `I` | Listening stats |
| `E` | Fix this song's timing |
| `L` | Open a lyrics file for this song |
| `Ctrl`+`V` | Paste lyrics for this song (with or without timing) |
| `A` | Time this song's words now |
| `V` | Show / hide the play button and timer |
| `Q` | Quit |

Shortcuts work on any keyboard layout: with a Russian layout active, `Й` is
still `Q`.

## Karaoke mode

Press `K` (or **Tab → Caption style**) to show the whole line
instead of a few big words. The sung part lights up, the word being sung
fills from left to right, and the rest waits dimmed. When the screen is
free, the next line appears a moment early so you can read ahead. Press `K`
again to go back.

## Desktop widget

Press `W` to turn the window into a borderless strip with only the words.
Double-click or right-click it to get the window back; scroll over it to
resize it. In **All settings → Window → Widget** you can put it above your windows or
on the desktop behind them, and choose the position. `echotype --widget`
starts straight in widget mode.

It needs the layer-shell protocol: KDE Plasma, Hyprland, Sway and other
wlroots-based desktops have it, GNOME and X11 do not. The Flatpak includes the
library; other installs need the `gtk4-layer-shell` package. Some desktops hide
layer-shell from sandboxed apps; if the Flatpak says widget mode is not
available, use the install script instead.

## In the terminal

Type `echotype` in a terminal and the lyrics show up right there, like cava:
the line being sung with its words lighting up, the lines around it, and the
song's progress. `Space` pauses, `←` `→` seek, `N` and `P` skip tracks, `Q` or
`Ctrl`+`C` quits.

The app menu still opens the window, and so does `echotype --window` (or any
other option, such as `--widget`) from a terminal. `echotype &` opens the
window too, since a program in the background cannot draw in the terminal.

With the Flatpak, the command is `flatpak run io.github.resirect.EchoType`.
To type just `echotype`, add this line to `~/.bashrc` (or `~/.zshrc`):

```sh
alias echotype='flatpak run io.github.resirect.EchoType'
```

It uses the same settings and lyrics as the window, so songs the window has
timed word by word are timed in the terminal too. It does not time lyrics
itself; lyrics without timing say to open the window for that. It needs no
display, so it also works over SSH.

## OBS overlay

For streams and recordings, EchoType can serve the words as a web page with
a transparent background, for an OBS **Browser** source:

1. In EchoType, open **All settings → Sharing → OBS overlay**, turn on **Overlay for
   OBS** and copy the address (`http://127.0.0.1:47280/`).
2. In OBS: **Sources → + → Browser**, paste the address into **URL**, and set
   **Width** and **Height** to your canvas size (for example 1920 × 1080).

The overlay follows the window's font, colour and caption style (`K` for
karaoke). Position, text size and the shadow are set in the same settings
group. It keeps running while the EchoType window is minimized. To give one
browser source its own look, add options to the address:

| Option | Example | Meaning |
| --- | --- | --- |
| `position` | `?position=top` | `top`, `center` or `bottom` |
| `scale` | `?scale=0.25` | text height as a share of the source height |
| `shadow` | `?shadow=0` | soft shadow under the words on or off |
| `second` | `?second=0` | hide the translated / romanized second line |
| `music` | `?music=0` | hide (MUSIC) in instrumental breaks |

Combine them with `&`: `http://127.0.0.1:47280/?position=top&scale=0.2`.
Opened in a normal browser, the page shows a checkerboard so you can preview
it.

Only this computer can open the page: it listens on 127.0.0.1, refuses
requests that do not come from this computer's own address, and receives only
the words on screen, never the song title.

## Translated and romanized lines

`Y` adds a smaller line under the words.

- **Romanized** spells Cyrillic, Greek, Korean and kana in Latin letters, on
  your computer. Japanese lines with kanji, and Chinese, only have it when the
  lyrics source provides it.
- **Translation** shows the one that comes with the lyrics: `.lrc` files that
  repeat each time stamp with a translation, and TTML files. EchoType does not
  translate songs itself.

## Listening stats

Press `I` for how long you listened and how many lines you sang along to,
this week and in total, and your most played songs. A song counts as played
after 30 seconds. The stats stay on your computer
(`~/.local/share/echotype/stats.json`); you can turn them off or clear them
on the same page.

## Discord status

EchoType can show the song you are listening to in your Discord profile
("Listening to ..."), with a progress bar and, if you like, the line being
sung. It talks to the Discord app on your computer, so Discord must be
running. Off by default, because it sends song titles and artists to Discord.

To turn it on, Discord needs an application to name the activity:

1. Open <https://discord.com/developers/applications> and sign in.
2. **New Application**, name it `EchoType`, create it.
3. Copy the **Application ID** from its General Information page.
4. In EchoType: **All settings → Sharing → Discord status**, paste the ID and turn on
   **Show in Discord status**.

The status disappears while the song is paused and when EchoType closes.
Discord accepts a new status every few seconds, so the line shown can lag
behind the song a little.

## Export

`X` saves the lyrics of the current song as word-timed `.lrc`, line-timed
`.lrc`, `.srt` subtitles or plain text. It suggests the song's own folder and
file name, which is where other players look for lyrics. Your `[` `]`
correction for the song is included.

## Timing songs in advance

**All settings → Word timing → Time my music folder in advance** times songs you have not
played yet, one at a time, while EchoType is open and plugged in. The song you
are playing always goes first. Lyrics are looked up the same way as when you
play the song, so titles and artists in your music folder are sent to the
lyrics sources. Off unless you turn it on.

## Something's not right?

**The lyrics are a bit early or late.**
For one song, press `[` (earlier) or `]` (later) while it plays; each press
moves the lyrics 0.1 seconds, and EchoType remembers it for that song. If
every song from one player is off (some players buffer the sound), press `(`
or `)`: EchoType remembers that for the player. If *every* song is off by the
same amount (Bluetooth headphones often cause this), press `{` or `}`, or set
**Tab → Sync → Every song**.

Some players also report the wrong position. EchoType catches this by
briefly listening to your speakers after you press play or skip, and
corrects itself. You'll see a note like "synced to speakers" at the bottom.
Players that offer their own clock ([PlayerClock1](docs/PLAYER_CLOCK.md))
need no check: EchoType takes the exact position from them.
This needs the song's file on your computer, so it can't check streamed
songs. If a streamed song's words are early or late, press `(` or `)` for the
player, or `[` or `]` for that song.

**EchoType closed, or something else went wrong.**
Open **All settings → General → Copy debug info** and paste it into a bug report. It
lists the versions, your player, the settings that matter and the end of
EchoType's log. It contains no song names; read it before you send it. The
log itself is in `~/.local/state/echotype/` (in the Flatpak:
`~/.var/app/io.github.resirect.EchoType/.local/state/echotype/`; **Open log
folder** finds it).

**A few lines are timed wrong.**
Press `E`. The panel lists every line: ✓ timed by EchoType, ! unsure,
· line timing only. Click a wrong line, play the song, and press `T` the
moment that line starts. Do this for each wrong line, then press
**Re-align tapped**. If you change your mind, **Undo** brings back the
previous version.

**No lyrics are found.**
Copy the lyrics from anywhere and press `Ctrl`+`V` in EchoType, or load a
file with `L` (`.lrc`, `.elrc`, `.ttml` and plain `.txt` files work; a `.txt`
with the song's file name next to it is picked up too). Lyrics without any
timing are fine: with the alignment pack installed, EchoType finds each line
in the song and times every word. When LRCLIB only has untimed lyrics, they
are used the same way. Or press `A`, and EchoType writes the lyrics by
listening to the vocals (this needs the alignment pack). These lyrics are
machine-made, so check them in the library (`B`).

More lyric sources can be turned on under **All settings → Lyrics**. They often have
better timing, but they are unofficial services and receive the song's
title and artist, so they are off by default.

**EchoType doesn't see my player.**
A few players need a small extra:

| Player | What to do |
| --- | --- |
| Audacious | In its settings, turn on the **MPRIS 2 Server** plugin |
| mpv | Install the `mpv-mpris` plugin |
| MPD (ncmpcpp and others) | Install `mpDris2` |
| Firefox | Open `about:config` and set `media.hardwaremediakeys.enabled` to `true` |

If several players are open, EchoType follows the one that is playing. To
always follow one, choose it under **All settings → Sync → Player**.

**I want different colours.**
**Tab → Colour from** can colour the captions with a colour you pick, the album
cover, your desktop wallpaper or your system accent colour. Window size
presets (widescreen, vertical for phone videos, square, a thin strip) are
there too.

## Privacy

- To find lyrics, EchoType sends only the song's title, artist, album and
  length to the lyrics services.
- Your music is never uploaded. Word timing, recording and transcription all
  run on your own computer.
- The few seconds it listens to for the sync check stay in memory and are
  thrown away immediately.
- Downloads (the alignment pack and language models) only happen when you
  ask for them.
- The OBS overlay (off by default) listens only on 127.0.0.1 and sends only
  the words on screen to the page, not the song title.
- Listening stats are kept only on your computer and can be turned off or
  cleared (`I`).
- The Discord status (off by default) sends the song title, artist and,
  if you choose, the current line to the Discord app on your computer.
- EchoType keeps a small log on your computer (`~/.local/state/echotype/`),
  without song names. It is never sent anywhere; you can copy it into a bug
  report yourself.
- About once a day EchoType asks GitHub for the latest version number, so it
  can tell you when an update is out. Nothing about you or your music is
  sent; you can turn it off in All settings → General → **Check for updates**.

---

## Technical details

### Where lyrics come from

In this order:

1. **Your library** (`~/.local/share/echotype/lyrics`). Lyrics you load, edit
   or align are kept per recording and always win.
2. **A file beside the audio file**: `song.lrc`, `song.elrc` or `song.ttml`.
3. **[LRCLIB](https://lrclib.net)**, a free, open lyrics database (usually
   line-timed). A result is only used if its length matches your recording, so
   timing from another version (sped up, live, remaster) is never borrowed.
   Speed edits are often uploaded under the plain song name with the
   original's lyrics attached, so a matching length is not enough: timing
   that runs past the end of the recording, or a record without the "sped up"
   or "slowed" label your title has, counts as another version.
4. **NetEase and Better Lyrics** (off by default): often word-timed, but
   unofficial endpoints that may break or object to third-party use.
5. **The words of another version.** A sped-up, slowed or live upload has
   another length, so no timing fits it, but the words still do: EchoType
   takes them from LRCLIB, or from another version of the song in your
   library, and times them to your recording with word alignment.
6. **Transcription** (Whisper), only when no words were found at all. A song
   whose saved lyrics are a transcription is looked up again when you play it.

Uploads are often tagged with the uploader as the artist and
"Artist - Song (Sped Up)" as the title. The lookup also tries the artist and
song from the title, without labels like "Sped Up" or "Official Video" and
without channel names like "Artist - Topic".

Players are found over MPRIS (D-Bus). Spotify's position sometimes stays at
0; EchoType then uses its own clock. Some players update their position
only every few seconds; EchoType notices, asks more often, and does not
jump back to an old value.

### Word alignment

1. **Demucs** isolates the vocals.
2. A **wav2vec2** model force-aligns the *known* lyric text (CTC Viterbi), one
   line at a time inside that line's own time window, so a repeated chorus
   cannot be matched to the wrong repetition.
3. Each line gets a confidence score. Unsure lines get a second pass aligned
   together with their neighbouring lines; lines that still fail keep their
   original line timing and are marked for tap-fixing.

Before step 2, all the words are also force-aligned through the whole song
at once, which places every line. Where that placement agrees with a line's
time stamp to within a second, the line is searched for from the placement,
which is usually closer; otherwise the stamp is trusted. On the test songs
this raised words within 0.2 s from 88.2% to 91.4%. Lyrics without any
timing use the placement alone (89.5% on the same songs), so a song whose
lyrics differ from what is sung (a missing or extra verse) can throw them off
from there on.

The alignment pack installs PyTorch (CPU), Demucs and the aligner model with
`uv` or Python 3.10–3.12. It runs at low CPU priority.

On a hand-checked test song (383 words, line timestamps jittered by ±0.5 s):

| | words within 0.2 s of hand timing |
| --- | --- |
| syllable estimate (EchoType 1.x) | 31% |
| local alignment | **77%** (88% on accepted lines, median error 12 ms) |

Streamed songs are recorded from the default output's `.monitor` source
(GStreamer `pulsesrc`, or `parec`). Timing from a recorded stream matched
timing from the file to within 8 ms (median). Other sounds playing at the
same time end up in the recording.

**Languages.** English uses the built-in model. Russian, Ukrainian, Greek,
Japanese, Chinese, Korean, Arabic, Persian, Georgian, Telugu, Malayalam,
Portuguese, Dutch, Polish, Czech, Slovak, Hungarian, Finnish, Turkish,
Romanian, Swedish, Catalan, Indonesian, Spanish, French, German and Italian each use a wav2vec2 XLSR model from
Hugging Face. The language comes from the lyrics' script and common words, or
an LRC `[la:xx]` tag. Only freely licensed models are used (Apache-2.0,
CC-BY-4.0, CC0); MMS and VoxPopuli are non-commercial and are not. Spanish,
French, German and Italian fall back to the English model until theirs is
downloaded. On 17 songs of the public JamendoLyrics set (line stamps jittered
by ±0.3 s), words within 0.2 s went from 94% to 97% (Spanish), 80% to 86%
(French) and 86% to 91% (German); no song got worse. Italian has not been
measured. Other
Latin-script languages use the English model. These large models are
confident even when wrong, so they get a stricter acceptance threshold. On a
Russian test song, 52% of words were within 0.2 s, against 46% for line
timing spread by syllables.

**Transcription** uses faster-whisper. On the test song it got 74% of the
words right, and 85% of those were within 0.1 s.

### Sync check

Some players report a position that is not what you hear; Audacious on
PipeWire, for example, can run more than a second ahead depending on its
buffer. For local files, EchoType records 4 s of the output monitor after
each play, seek or track change, cross-correlates it with the decoded file
and corrects its clock. It needs `pulsesrc` or `parec`, and decodes with
ffmpeg or GStreamer. Turn it off under **All settings → Sync → Check sync with the
speakers**.

A player that offers `io.github.resirect.PlayerClock1` (see
[docs/PLAYER_CLOCK.md](docs/PLAYER_CLOCK.md)) is followed by its clock
instead: no `Position` polling and no sync check for it. The offsets still
apply, and without the interface EchoType uses plain MPRIS as before.

### Other details

- `ffmpeg` is optional; alignment can decode audio without it.
- Standard LRC `[offset:]` tags are respected. A positive global offset shows
  lyrics later.
- The wallpaper colour is read from GNOME, Cinnamon, MATE, KDE Plasma, XFCE,
  LXQt, swww, hyprpaper, swaybg, waypaper, feh, nitrogen, Noctalia and video
  wallpapers such as mpvpaper. The accent colour comes from
  xdg-desktop-portal.
- Window size presets work on floating window managers; tiling layouts
  decide sizes themselves.
- More keys: `D` also opens settings, `S` stops, and `T` taps a line start
  while fixing timing.

### Packaging

The Flatpak manifest (GNOME 51 runtime) is
`packaging/flatpak/io.github.resirect.EchoType.yml`; the AUR recipe is
`packaging/aur/PKGBUILD`.

### Development

```sh
python -m echotype --demo
python -m pytest                  # pure-Python tests; no GTK or torch needed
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
| `echotype/sync.py` | sync check against the sound output |
| `echotype/colors.py` | album art / wallpaper / accent colours |
| `echotype/ui/` | GTK4 window and side panels: settings, fix timing, library |
| `echotype/i18n.py` | interface translations (`echotype/data/locale/*.po`) |
| `echotype/log.py` | local log, crash marker, debug info |
| `echotype/overlay.py`, `echotype/data/overlay.html` | OBS overlay: local server and the page that draws the words |
| `packaging/` | Flatpak manifest, AUR PKGBUILD |

## Credits

- Caption font *EchoType Display* is derived from
  [Tektur](https://github.com/hyvyys/Tektur) (SIL OFL 1.1).
- Vocal separation: [Demucs](https://github.com/facebookresearch/demucs).
- Alignment models: torchaudio `HUBERT_ASR_LARGE` (MIT); per-language
  wav2vec2 XLSR fine-tunes by their Hugging Face authors (listed in
  `echotype/align/models.py` with their licences).
- Transcription: [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT).
- Lyrics: [LRCLIB](https://lrclib.net).

## Licence

EchoType's code is in the **public domain** ([CC0 1.0](LICENSE)): use, change,
sell or share it however you like, no credit needed. The caption font keeps its
own [SIL Open Font Licence](echotype/data/fonts/OFL.txt), since it is based on
Tektur; that also lets anyone use and share it freely. The alignment pack
downloads models and tools that keep their own licences (listed above).
