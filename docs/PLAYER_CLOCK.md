# Player clock (io.github.resirect.PlayerClock1)

A small D-Bus interface a music player can offer next to MPRIS, so that
lyrics apps such as EchoType know *exactly* what is audible, with no guessing.
Refrain implements it first; any player may.

Status: **draft, version 1**. Changes go through EchoType's maintainer; a
player that needs one asks for it instead of changing the protocol on its own.

## Why

MPRIS only gives a position when asked. EchoType polls it about once a
second, counts forward in between, corrects when a poll disagrees, and checks
the real output delay by listening to the sound. Every step adds error. A
player knows all of this itself: when it played what, at which speed, and how
long the sound takes to reach the speakers. This interface hands that over.

## Where

On the player's MPRIS object, next to `org.mpris.MediaPlayer2.Player`:

- bus name: the player's MPRIS name, e.g. `org.mpris.MediaPlayer2.refrain`
- object path: `/org/mpris/MediaPlayer2`
- interface: `io.github.resirect.PlayerClock1`

So anything that finds the player through MPRIS finds the clock too, and the
Flatpak permissions EchoType already has for MPRIS players cover it.

## Interface

```xml
<interface name="io.github.resirect.PlayerClock1">
  <property name="Version" type="u" access="read"/>   <!-- 1 -->
  <method name="GetClock">
    <arg name="clock" type="a{sv}" direction="out"/>
  </method>
  <signal name="ClockChanged">
    <arg name="clock" type="a{sv}"/>
  </signal>
</interface>
```

### The clock (a{sv})

| Key | Type | Meaning |
| --- | --- | --- |
| `position` | x | Microseconds into the track that are **audible** at `time` (output latency already taken off). |
| `time` | x | The moment `position` refers to: `CLOCK_MONOTONIC` in microseconds (`g_get_monotonic_time()`, Python `time.monotonic_ns() // 1000`). |
| `rate` | d | Playback speed, 1.0 normally. |
| `playing` | b | True only while sound is actually coming out (false while paused, stopped, buffering or recovering). |
| `generation` | t | Goes up by one each time the audible track changes, or the same track starts again. |
| `track_id` | o | The same object path as the track's `mpris:trackid`. |
| `duration` | x | Track length in microseconds, 0 if unknown. |
| `url` | s | The audible track's URI, as in `xesam:url`. |
| `latency` | x | Output latency in microseconds that was taken off (for display and debugging only). |

What is audible at any moment `now`:

    position + (now - time) * rate     while playing
    position                           otherwise

## When to send ClockChanged

Every time that formula would stop being right, and as soon as it is known,
not when it is merely requested:

- playback starts, pauses, resumes or stops (when the sound actually starts or stops);
- a seek has finished (the new position is audible), not when it is asked for;
- the speed changes;
- the audible track changes: with gapless playback, the moment the next track
  becomes **audible**, not when it starts decoding;
- the output latency changes by more than 5 ms (another device, a Bluetooth
  headset, a buffer change), or the sound stalls and recovers;
- and every 5 seconds while playing, so a small drift never builds up.

## Accuracy

The formula must match what is heard within **±10 ms** for 5 seconds after
any clock, on any output device the player supports.

## MPRIS stays complete

The player still implements MPRIS fully: media keys, desktop controls,
`playerctl` and older EchoType versions use it. In addition:

- a new track's `Metadata` is sent once, with its final values (real
  `mpris:length`), in one `PropertiesChanged`, before the `ClockChanged` with
  the new `generation`;
- MPRIS `Position` reports the same audible position as the clock.

## What EchoType does with it

- If the player's object has `PlayerClock1` (`Version` ≥ 1), EchoType takes
  the position from the clock and stops polling `Position` for that player.
- The sound-based sync check is skipped for it; the player's own delay is
  already in the clock. User offsets (per song, per player, global) still apply.
- A clock whose `track_id` is not the track MPRIS announced is held until
  that track's `Metadata` arrives, then used.
- A new `generation`, or a clock more than 0.25 s from where the previous one
  led, is taken as a seek; a heartbeat that merely agrees changes nothing.
- MPRIS `Seeked` does not move the position of a clock player; its next clock
  does.
- If the player loses the interface, or sends no clock for 12 s while MPRIS
  says it is playing, EchoType falls back to plain MPRIS (polling `Position`).
  A `PlaybackStatus` change restarts that wait, so a resume is not mistaken
  for silence.

## Rules for changes

- New keys may be added to the clock in version 1; both sides ignore keys
  they do not know.
- Anything that changes the meaning of an existing key is a new interface,
  `PlayerClock2`, offered next to version 1 for a while.
- Neither side logs titles, artists or file paths from the clock.

## Ideas for later (not part of version 1)

- The player showing the current lyric line, taken from EchoType.
- EchoType asking the player to play a line again (seek to a line start).
- A shared lyrics library between the apps.
