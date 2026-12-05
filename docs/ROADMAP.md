# Roadmap

Status of the 2.0 rebuild.

## Done (2.0.0)
- GTK4/libadwaita window, same caption look as 1.x, settings on `Tab`.
- Any MPRIS player: discovery, follow-the-playing-one, pinning, interpolated position,
  Seeked handling, stuck-position fallback (Spotify), playerctld proxy ignored.
- Lyrics: library (1.x compatible + cross-player lookup by audio file / Artist - Title),
  sidecar .lrc/.elrc/.ttml, LRCLIB with duration check, opt-in NetEase / Better Lyrics.
- Local word alignment: Demucs vocals, own CTC Viterbi over wav2vec2 960h, per-line windows
  with neighbour context, confidence gate, first-word retry, untrusted-tail re-estimate.
- XDG paths, pyproject, desktop file, AppStream metainfo, install.sh, CI for pure-Python tests.

## Done (2.0.0, continued)
- Streamed tracks: records `<default sink>.monitor` (GStreamer pulsesrc, parec fallback), places
  chunks on the song timeline from the player position, aligns after the song. Stream vs file
  timing: median +8 ms.
- 23 extra languages via permissively licensed wav2vec2 XLSR models (no MMS / VoxPopuli),
  loaded without `transformers`; script + stopword language guess, `[la:]` tag; stricter gate.
- Whisper transcription (faster-whisper) for songs with no lyrics anywhere.
- Library browser (`B`) and fix panel (`E`, tap `T`, re-align tapped lines anchored at the tap). Settings, fix and library are side panels inside the caption window.
- Caption colour from album art / wallpaper (12 desktop & tool readers) / portal accent colour;
  window size presets (re-map, so it works on any floating WM / X11).
- Flatpak manifest (GNOME 51, bundled uv) and AUR PKGBUILD; PyAV decode fallback (no ffmpeg needed).

- Sync check (sync.py): listens 4 s to the output after play/seek/track change, matches the
  local file (envelope shortlist + waveform verify, no numpy) and corrects the player clock.
  Some players report a position seconds away from what is heard (output buffering,
  inexact MP3 seeking); after the check the captions are within a few hundredths of a second.
- Settings, library and fix timing are side panels in the main window; V hides the transport;
  (MUSIC) size setting; wallpaper colour from video wallpapers (mpvpaper etc.); animated-
  wallpaper MPRIS players are ignored; 1.x-aligned songs are re-aligned on next play.

- Aligner outros (2026-11-28): context word from unaligned previous lines + block repair pass
  for weak lines. Words off by >0.5 s: song A 55 -> 32, song B 14 -> 11; badly accepted lines
  A 6 -> 4, B 3 -> 0; a third song 30 -> 36 of 37 lines aligned. Costs ~+50% align time.

- Sync check measured with VLC, Rhythmbox and Strawberry (MP3, start / seeks): within 0.05 s of an
  independent measurement after seeks. VLC needs the phase-correlation fallback, as it resamples.
- Widget, background timing, second line, export, CUDA and es/fr/de/it aligners (JamendoLyrics: own
  model better on 16 of 17 songs, worse on none; CUDA gives the same word times as the CPU).

## Done (2.1.0)
- Desktop widget mode (`W`, `--widget`).
- Stepped players (MPRIS position updated only every few seconds) no longer make the
  words jump back or run late; captions with a lone dash stay together.
- Karaoke mode (`K`): the whole line with a sweep, the next line shown early when free.
- Per-player offset (`(` `)`, `Ctrl`+`R`), shown in Tab → Sync.
- Russian interface (`echotype/data/locale/ru.po`, read at start, no build step);
  shortcuts work on non-Latin keyboard layouts.
- Local log, crash marker and "Copy debug info" (no song names).

## Done (2.2.0)
- OBS overlay: a transparent browser-source page (127.0.0.1 only, Host-checked, no titles),
  drawn by a canvas port of the renderer from change-only Server-Sent Events plus a clock;
  options in the address; fed from timers, so a minimized window does not freeze it.
- Lighter window: redraws only when the picture changes (next caption, line, break or
  second), plus a frame tick only while a caption fades in or a karaoke line is swept;
  the karaoke text size is remembered per line instead of laid out every frame.
- Faster alignment, same accuracy on the test songs (about twice as fast): the model's
  output is computed once per 20 s and shared by every line window; a line that cannot be
  confirmed that way gets the old per-window run. On CPUs with performance and efficiency
  cores the worker uses only the performance cores, which is faster for the model and Demucs.
- Fixes: a failed result no longer stalls the alignment queue; one bad file no longer stops
  background timing; "Reset all settings" also stops the overlay and un-pins the player;
  the welcome text shows with no player open; no D-Bus session gives a message instead of no
  window; the speaker check at a track's start survives mpv announcing the track twice.

## Done (2.2.1)
- Repair pass for weak lines also tries the shared model output first, and the exact run only
  for lines that fail there: on the test songs 88.2% of words within 0.2 s (was 86.7%), same time.

## Done (2.2.2)
- A new track announced twice by the player (mpv: first without a length) is loaded once,
  so its lyrics are looked up once, with the right length.
- Plain lyrics (no timing at all) are timed too: pasted with Ctrl+V, a .txt via L or beside
  the song, or LRCLIB's plain lyrics when no source has timed ones. Every word is forced
  through the whole song once to place the lines, then the usual line pass times the words.
- Listening stats (I), kept only on this computer.
- Discord status (off by default), through the Discord app's local socket; needs an
  application ID from the Discord developer portal.
- CTC alignment reads emissions one frame at a time (same result, far less memory).
- Line-timed lyrics use the same whole-song placement: a line whose stamp is within 1 s of
  where the placement put it is searched for from the placement. Test songs: 91.4% of words
  within 0.2 s (was 88.2%), no song worse by more than one word, slightly faster overall.
- `echotype` typed alone in a terminal shows the lyrics there (tui.py, no GTK); the app
  menu, `echotype &` and any option still open the window, `--window` forces it.

## Done (2.3.0)

- Players that offer their own clock (`io.github.resirect.PlayerClock1`,
  docs/PLAYER_CLOCK.md) are followed by it: the audible position straight
  from the player, no `Position` polling and no sync check, with a fallback
  to plain MPRIS when the clock goes quiet. Tested together with a player
  that implements it, against the recorded sound: captions switch within a
  frame of it, also right after seeks.
- Settings redesign: `Tab` opens a quick panel that is built once and kept,
  so it opens at once: a card for the current song (cover, status, its
  actions as icon buttons), the two caption styles as tiles previewed in the
  caption colour, colour swatches plus Cover / Wallpaper / Accent, size and
  background sliders, and the sync offsets. Web covers are fetched only when
  they already colour the captions. **All settings** opens a separate window with pages (Look, Window,
  Sync, Word timing, Lyrics, Sharing, General), a search that jumps to the
  row, rarely used options folded under Advanced, and a confirmation before
  Reset. Open settings follow changes made with keys.

## Done (2.4.0)
- While the current song is being timed (or recorded for timing, or waiting
  behind another song), a card in the top-left corner of the captions shows
  it: a turning arc, the step, a progress bar and the time taken. It redraws
  a few times a second only while it is shown.
- Uploads get their real lyrics instead of a transcription: the lookup tries
  the artist and song named in the title, keeps the words (not the timing) of
  a version with another length, and falls back to the words of another
  version in the library. Saved transcriptions are replaced when a real
  lyrics source turns up.
- Timing that only looks like it fits: speed edits uploaded under the plain
  song name carry the original's timing at the edit's length. A record whose
  last stamp is after the end of the recording, or that lacks the "sped up" /
  "slowed" / "nightcore" label of the wanted title, now gives words only. On
  a sped-up upload that hit such a record: 54 of 54 lines aligned, against 29
  with the borrowed timing.
- Aligned words are placed 70 ms earlier: the model reaches a word a little
  after it is heard (see Alignment evaluation). Lyrics aligned before keep
  their timing until aligned again.
- Placing untimed lines: a line the forced path split across an intro,
  break or solo (a gap of more than 3 s between its letters) now starts in
  the part that is louder in the separated vocals, not on bleed or noise.
- English is aligned with HuBERT Large instead of wav2vec2 Base (both MIT,
  fine-tuned on LibriSpeech): 3.7 points more words within 0.2 s. A 1.2 GB
  download on first use (was 0.36 GB); the word step takes about twice as
  long (on a processor, a 4-minute song went from 99 s to 205 s).
- English model choice: the first-start screen (beside "Set up word timing")
  and Word timing → English model offer Accurate (HuBERT Large, default,
  about 2.4 GB in all) or Fast (wav2vec2 Base, about 1.5 GB). Songs already
  timed keep their timing; the choice applies to songs timed from then on.
- On a processor, lines are aligned on the separated vocals only, no longer
  tried again on the full mix: the word step takes about half as long (a
  4-minute song: Accurate 89 s -> 48 s, Fast 43 s -> 22 s). With a graphics
  card the mix pass stays, as it costs little there.

## Decided against
- Automatic offset for streamed songs by listening for when the singing starts: tested on
  real songs with known shifts. On the full mix it was no better than guessing (drums cover
  the voice); even on separated vocals it often locked one bar off, because songs repeat.
  "Align streamed songs" already times streamed songs properly when the pack is installed,
  and the per-player and per-song offsets cover the rest.
- Faster word timing by 8-bit (int8) model weights: about 16% faster, but the test songs lost
  the accuracy gained elsewhere (one song 91% -> 82% of words within 0.2 s).
- Skipping the exact re-check of lines the fast pass scores far below the bar: lines were
  rescued from as low as 0.28x the bar; the safest cut saved under 3% of the time and lost one.
- Caching exact model runs: no window is ever computed twice.
- Plain lyrics: placing lines the line pass could not find again, inside the gap between the
  found lines around them: no better on the songs with lost lines (one lost 2 points), and up
  to 67% slower on them.
- Trusting the whole-song placement up to 2.5 s from a line's stamp (instead of 1 s): about the
  same total, but on one song a placement that had drifted 2-2.6 s moved lines the wrong way.
- Faster vocal separation by treating tiny (denormal) numbers as zero: same output, but no
  measurable speed change once warmed up.
- Separating only the parts of a song near its lyrics: the search windows cover about 95% of
  the test songs, so at most 5% would be saved.
- Other thread counts for vocal separation: the default (performance cores) was fastest;
  all threads were about 1.8x slower.
- Lowering the score bar for weak lines: from 0.8x the bar down, the rejected guesses had
  most words wrong; between 0.8x and the bar they were right about 3 words in 4, but that was
  only 4 lines on the test songs, too few to move the bar on.

## Next
1. Publish: AUR package (registration was closed on 2026-11-28; the PKGBUILD is ready).
   Flathub is not an option: its policy forbids AI-generated manifests and submissions.
   The app is distributed from its own signed Flatpak repository on GitHub Pages,
   rebuilt by `.github/workflows/flatpak-repo.yml` on every `v*` tag.
2. Still untested inside the Flatpak sandbox: installing the 1.5 GB alignment pack from
   scratch, and graphics card support. Tested there (2.2.0): word timing with an installed
   pack (same word times as outside), the sync check, the OBS overlay, and export through
   the file chooser portal (new file, overwrite, and next to a song in a read-only folder).
3. Measure the Italian aligner (no public word-timed set found yet).

## Alignment evaluation
`scratch` method: take a hand-timed ELRC, keep only jittered (±0.5 s) line stamps, align, compare
word onsets. Song A (hand-timed): 77% of words within 0.2 s vs 31% for the 1.x syllable estimate.
Song B (reference itself machine-made): 64% vs 42%.

Plain lyrics (after 2.2.1): the same test songs with every time stamp removed. Placing the
lines by forcing all words through the whole song, then the usual line pass: 89.5% of words
within 0.2 s, against 88.2% from the jittered line stamps. Better on most songs; one short
song dropped from 76% to 39%: from its sixth line on, the placement drifted 2-24 s late.

Stranded first letters (after 2.3.0), on the 20 English songs of the public
JamendoLyrics set with untimed lyrics: 84.9% of words within 0.2 s, against
84.5% before (words lost by more than 2 s: 1.4% against 2.2%); eight songs
better (one by 17 points), one 1.4 points worse. Line-timed lyrics (hand line
stamps moved up to 0.5 s): 86.2% both ways. Rejected: counting a long line
back from its end (one song 7 points worse). (First counted with a script
that scored each line's first word twice: 81.0/80.2/82.2%, same ranking.)

Where the rest goes (same set, line-timed): with the exact hand line stamps
instead of jittered ones the result is the same 86.2%, so finding the lines
is not what limits it; the model placing words inside a line is. The words
were 31 ms late on median. Moving measured words 70 ms earlier (ONSET_LEAD;
70-90 ms was the plateau): 86.8% for untimed lyrics, 88.1% for line-timed,
19 of 20 songs better, one 0.2 points worse; on a hand-timed song outside
the set +4 to +5 points. Left: 3.6% of words in lines the model cannot confirm
even with exact stamps, 4% off by 0.5-2 s, 4% by 0.2-0.5 s. A model trained
on singing would address those; the word-timed singing datasets found so
far (DALI, the MUSDB18 lyrics extension) are non-commercial, ShareAlike, or
restricted, which does not fit model files everyone downloads.

Bigger English models, same set (with ONSET_LEAD, which stayed best at 70 ms
for both): HuBERT Large 90.5% untimed / 91.8% line-timed, wav2vec2 Large
(LV-60k) 89.0% / 89.8%, wav2vec2 Base 86.8% / 88.1%. HuBERT also leaves
far fewer lines unconfirmed (1.3% of words against 4.1%). 15 of 20 songs
better, the worst 2.6 points (untimed) or 5.2 (line-timed) worse; on the
hand-timed song outside the set: same line-timed, +8 points untimed.
Rejected: using the model's word times for lines it could not confirm
instead of the syllable estimate (25% of those words within 0.2 s, the
estimate 22-35%). Splitting a line by where most of its letters are
(above) failed with HuBERT on a sped-up song: it matched most of the first
line to faint bleed in the intro; the louder part is right there and
scores the same on the set.

Speed on a processor (same set). The model was 193 of 202 s of the word
step for a 4-minute song and ran over 2.8 times the song's length: half of
it on the vocals, half on the mix, which every line not clearly confirmed
on the vocals is tried on too. Without the mix: HuBERT 90.7% untimed / 91.3%
line-timed (was 90.5 / 91.8), wav2vec2 Base 86.7 / 87.9 (was 86.8 / 88.1),
the hand-timed song unchanged; half the time. Trying the mix only for lines
the vocals cannot confirm saved 19%, only in the exact per-line retry 35%,
neither scoring better than no mix at all. Rejected: int8 dynamic
quantization of HuBERT's linear layers: no faster (the convolutions and
attention dominate) and 2.2 points worse on one song.

The hand-timed song outside the set stays at 59% within 0.2 s and has no
single cause left: 11 of its 46 misses are one line whose first words the
model puts 0.9 s before the line stamp, where the separated vocals do start
singing (an ad-lib before the line or a late stamp; it needs listening);
in most of the other disagreements the model's time sits on a clear vocal
onset and the tapped one does not (22 against 10), so much of the rest is
tapping, not alignment.
