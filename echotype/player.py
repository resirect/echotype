"""Follow any MPRIS2 media player over the session D-Bus (Gio, no extra deps).

Position is not signalled by MPRIS, so it is interpolated from the last
sample with the playback Rate, re-sampled every second, and snapped on
``Seeked``. Some players refresh Position only every few seconds; a sample
behind the clock is then just old, so the clock moves back only when samples
stay behind for STALE_WINDOW (or are far behind: a seek nobody announced). Players that report a stuck Position (Spotify's Linux client and
some browsers report 0) fall back to a local clock started at track change.
"""
import logging
import time

from gi.repository import Gio, GLib

log = logging.getLogger('echotype.player')
PREFIX = 'org.mpris.MediaPlayer2.'
PATH = '/org/mpris/MediaPlayer2'
IFACE = 'org.mpris.MediaPlayer2.Player'
POLL_MS = 1000
FAST_POLL_MS = 250      # for players whose Position moves in steps
STALE_WINDOW = 2.5      # seconds a lower Position must persist before the clock goes back
STALE_MAX = 2.5         # further behind than this is a jump, taken at once
# A player's own clock (docs/PLAYER_CLOCK.md): exact audible position, no polling.
CLOCK_IFACE = 'io.github.resirect.PlayerClock1'
CLOCK_QUIET = 12.0      # seconds without a clock while playing (heartbeat is 5 s): back to polling
CLOCK_JUMP = .25        # a clock this far from where the previous one led counts as a seek
# Proxies that mirror another player; following them would duplicate it.
IGNORED = {PREFIX + 'playerctld'}
# Animated-wallpaper programs that embed mpv/gstreamer and so show up as an
# always-"Playing" MPRIS player looping a short video.
WALLPAPER_PROGRAMS = {'mpvpaper', 'hidamari', 'xwinwrap', 'komorebi', 'linux-wallpaperengine',
                      'wallpaperengine', 'swww-daemon', 'gslapper', 'awww-daemon'}


def is_wallpaper_process(pid, proc='/proc'):
    """True if ``pid`` is (a child of) an animated-wallpaper program.
    Linux only; elsewhere, or when /proc hides the process (sandbox), False."""
    for _ in range(3):  # the program itself, or mpv started by it
        try:
            with open('%s/%d/comm' % (proc, pid)) as f:
                comm = f.read().strip()
            with open('%s/%d/stat' % (proc, pid)) as f:
                parent = int(f.read().rsplit(')', 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            return False
        if comm in WALLPAPER_PROGRAMS:
            return True
        if parent <= 1:
            return False
        pid = parent
    return False


def _plain(value):
    if isinstance(value, GLib.Variant):
        value = value.unpack()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_plain(v) for v in value]
    return value


def player_name(identity):
    """'music_player' -> 'Music Player'; 'vlc' -> 'VLC'."""
    words = identity.replace('_', ' ').replace('-', ' ').split()
    return ' '.join(w.upper() if len(w) <= 3 else w[:1].upper() + w[1:] for w in words) or identity


class Player:
    def __init__(self, name):
        self.name = name
        self.owner = None
        self.identity = name[len(PREFIX):].split('.')[0]
        self.status = 'Stopped'
        self.metadata = {}
        self.rate = 1.0
        self.can_seek = True
        self.anchor_pos = 0.0
        self.anchor_t = time.monotonic()
        self.became_playing = 0.0
        self.zero_polls = 0
        self.clock_only = False
        self.coarse = False         # Position only changes every few seconds
        self.last_sample = None     # (time, position) of the last poll answer
        self.behind_since = None    # since when samples are behind the clock
        self.best = None            # freshest-looking of those samples
        # Seconds the reported position runs ahead of what is audible (see
        # sync.py); per kind of event ('track', 'seek', 'resume') the last
        # measured value is reused until a new check finishes.
        self.correction = 0.0
        self.learned = {}
        self.sync_event = 'start'  # check once when first seen playing
        # PlayerClock1: (position s, monotonic s, rate, playing) of the last
        # clock that matched the current track, or None (plain MPRIS).
        self.has_clock = False
        self.clock = None
        self.clock_generation = None
        self.clock_received = 0.0
        self.clock_track = None
        self.pending_clock = None   # a clock that came before its track's Metadata

    @property
    def playing(self):
        return self.status == 'Playing'

    @property
    def trackid(self):
        md = self.metadata
        return (md.get('mpris:trackid'), md.get('xesam:title'), md.get('xesam:url'),
                str(md.get('xesam:artist')))

    def raw_position(self):
        """Position as the player reports it (interpolated)."""
        if self.clock:
            position, at, rate, playing = self.clock
            return max(0.0, position + (time.monotonic() - at) * rate) if playing else position
        if not self.playing:
            return self.anchor_pos
        return self.anchor_pos + (time.monotonic() - self.anchor_t) * (self.rate or 1.0)

    def position(self):
        """Position of what is audible right now."""
        return max(0.0, self.raw_position() - self.correction)

    def sync_reset(self, event):
        # A player with its own clock already takes its output delay off.
        self.sync_event = None if self.clock else event
        self.correction = 0.0 if self.clock else self.learned.get(event, 0.0)

    def set_anchor(self, seconds, at=None):
        self.anchor_pos = max(0.0, seconds)
        self.anchor_t = at if at is not None else time.monotonic()
        self.behind_since = self.best = None

    def take_sample(self, seconds, at):
        """Fold a polled Position (seconds, read at monotonic time *at*) into
        the clock while playing."""
        last, self.last_sample = self.last_sample, (at, seconds)
        if last and seconds == last[1] and at - last[0] > .4 and not self.coarse:
            self.coarse = True
            log.info('%s updates its position in steps; polling it faster', self.identity)
        rate = self.rate or 1.0
        error = seconds - (self.anchor_pos + (at - self.anchor_t) * rate)
        tolerance = .12 if self.coarse else .04
        if error > tolerance or error < -STALE_MAX:
            if abs(error) > 1.5:
                log.info('%s position jumped %+.1f s without a Seeked signal', self.identity, error)
            self.set_anchor(seconds, at)
        elif error < -tolerance:
            if self.behind_since is None:
                self.behind_since, self.best = at, (at, seconds)
            elif seconds - at * rate > self.best[1] - self.best[0] * rate:
                self.best = (at, seconds)
            if at - self.behind_since >= STALE_WINDOW:
                t, value = self.best
                self.set_anchor(value + (at - t) * rate, at)
        else:
            self.behind_since = self.best = None


class PlayerWatcher:
    """Tracks all players and exposes one *active* player.

    ``on_change(kind)`` is called with 'player', 'track', 'status' or 'seek'.
    """

    def __init__(self, on_change, pinned=''):
        self.on_change = on_change
        self.pinned = pinned
        self.players = {}
        self.skipped = set()  # wallpaper players, by bus name
        self.active = None
        self.revision = 0
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.bus.signal_subscribe('org.freedesktop.DBus', 'org.freedesktop.DBus', 'NameOwnerChanged',
                                  '/org/freedesktop/DBus', None, Gio.DBusSignalFlags.NONE,
                                  self._owner_changed)
        self.bus.signal_subscribe(None, 'org.freedesktop.DBus.Properties', 'PropertiesChanged',
                                  PATH, IFACE, Gio.DBusSignalFlags.MATCH_ARG0_NAMESPACE,
                                  self._properties_changed)
        self.bus.signal_subscribe(None, IFACE, 'Seeked', PATH, None, Gio.DBusSignalFlags.NONE,
                                  self._seeked)
        self.bus.signal_subscribe(None, CLOCK_IFACE, 'ClockChanged', PATH, None, Gio.DBusSignalFlags.NONE,
                                  self._clock_changed)
        self.bus.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                      'ListNames', None, GLib.VariantType('(as)'), Gio.DBusCallFlags.NONE, 2000,
                      None, self._listed)
        self.ticks = 0
        GLib.timeout_add(FAST_POLL_MS, self._poll)

    # --- discovery -----------------------------------------------------------
    def _listed(self, bus, result):
        try:
            names = bus.call_finish(result).unpack()[0]
        except GLib.Error:
            return
        for name in names:
            if name.startswith(PREFIX) and name not in IGNORED:
                self._add(name)

    def _owner_changed(self, bus, sender, path, iface, signal, params):
        name, old, new = params.unpack()
        if not name.startswith(PREFIX) or name in IGNORED:
            return
        self.skipped.discard(name)
        if new:
            self._add(name, new)
        elif name in self.players:
            gone = self.players.pop(name)
            if self.active is gone:
                self.active = None
            self._choose()

    def _add(self, name, owner=None):
        if name in self.skipped:
            return
        player = self.players.get(name) or Player(name)
        self.players[name] = player
        self._check_wallpaper(player)
        if owner:
            player.owner = owner
        else:
            self.bus.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                          'GetNameOwner', GLib.Variant('(s)', (name,)), GLib.VariantType('(s)'),
                          Gio.DBusCallFlags.NONE, 2000, None, self._got_owner, player)
        self.bus.call(name, PATH, 'org.freedesktop.DBus.Properties', 'GetAll',
                      GLib.Variant('(s)', (IFACE,)), GLib.VariantType('(a{sv})'),
                      Gio.DBusCallFlags.NONE, 2000, None, self._got_all, player)
        self.bus.call(name, PATH, 'org.freedesktop.DBus.Properties', 'Get',
                      GLib.Variant('(ss)', ('org.mpris.MediaPlayer2', 'Identity')),
                      GLib.VariantType('(v)'), Gio.DBusCallFlags.NONE, 2000, None,
                      self._got_identity, player)
        self.bus.call(name, PATH, 'org.freedesktop.DBus.Properties', 'Get',
                      GLib.Variant('(ss)', (CLOCK_IFACE, 'Version')), GLib.VariantType('(v)'),
                      Gio.DBusCallFlags.NONE, 2000, None, self._got_clock_version, player)

    def _check_wallpaper(self, player):
        self.bus.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                      'GetConnectionUnixProcessID', GLib.Variant('(s)', (player.name,)),
                      GLib.VariantType('(u)'), Gio.DBusCallFlags.NONE, 2000, None,
                      self._got_pid, player)

    def _got_pid(self, bus, result, player):
        try:
            pid = bus.call_finish(result).unpack()[0]
        except GLib.Error:
            return
        if is_wallpaper_process(pid) and self.players.get(player.name) is player:
            self.skipped.add(player.name)
            del self.players[player.name]
            if self.active is player:
                self.active = None
            self._choose()

    def _got_owner(self, bus, result, player):
        try:
            player.owner = bus.call_finish(result).unpack()[0]
        except GLib.Error:
            pass

    def _got_identity(self, bus, result, player):
        try:
            player.identity = str(bus.call_finish(result).unpack()[0]) or player.identity
            self.on_change('player')
        except GLib.Error:
            pass

    def _got_all(self, bus, result, player):
        try:
            props = bus.call_finish(result).unpack()[0]
        except GLib.Error:
            return
        self._apply(player, props, initial=True)
        self._request_position(player)

    def _by_owner(self, sender):
        return next((p for p in self.players.values() if p.owner == sender), None)

    # --- state ---------------------------------------------------------------
    def _apply(self, player, props, initial=False):
        changed = set()
        if 'Metadata' in props:
            before = player.trackid
            player.metadata = _plain(props['Metadata']) or {}
            if player.trackid != before:
                changed.add('track')
                player.clock_only, player.zero_polls = False, 0
                player.last_sample = None
                if player.clock and not self._clock_fits(player, player.clock_track):
                    player.clock = None  # until the new track's clock arrives
                player.sync_reset('track')
                if 'Position' not in props:
                    player.set_anchor(0.0)
                if player.pending_clock and self._clock_fits(player, player.pending_clock.get('track_id')):
                    pending, player.pending_clock = player.pending_clock, None
                    self._use_clock(player, pending, notify=False)
        if 'PlaybackStatus' in props:
            status = str(props['PlaybackStatus'])
            if status != player.status:
                player.set_anchor(player.raw_position())
                player.status = status
                # A clock player sends no heartbeat while paused; give the
                # fresh clock time to arrive before calling it silent.
                player.clock_received = time.monotonic()
                if status == 'Playing':
                    player.became_playing = time.monotonic()
                    if 'track' not in changed:
                        player.sync_reset('resume')
                changed.add('status')
        if 'Rate' in props:
            player.set_anchor(player.raw_position())
            player.rate = float(props['Rate']) or 1.0
        if 'CanSeek' in props:
            player.can_seek = bool(props['CanSeek'])
        if 'Position' in props and initial:
            player.set_anchor(int(props['Position']) / 1e6)
        previous = self.active
        self._choose(notify=False)
        if self.active is not previous:
            self.on_change('player')
        elif player is self.active:
            for kind in ('track', 'status'):
                if kind in changed:
                    if kind == 'track':
                        self.revision += 1
                        if not player.has_clock:
                            self._request_position(player)
                    self.on_change(kind)

    def _properties_changed(self, bus, sender, path, iface, signal, params):
        interface, props, _ = params.unpack()
        player = self._by_owner(sender)
        if interface == IFACE and player:
            self._apply(player, props)

    def _seeked(self, bus, sender, path, iface, signal, params):
        player = self._by_owner(sender)
        if not player:
            return
        if player.has_clock:
            return  # the clock follows once the new position is audible
        player.set_anchor(params.unpack()[0] / 1e6)
        player.clock_only = False
        player.sync_reset('seek')
        if player is self.active:
            self.revision += 1
            self.on_change('seek')

    def _choose(self, notify=True):
        previous = self.active
        players = list(self.players.values())
        pinned = self.players.get(self.pinned) if self.pinned else None
        if pinned:
            self.active = pinned
        elif self.active and self.active.name in self.players and self.active.playing:
            pass
        else:
            playing = sorted((p for p in players if p.playing), key=lambda p: p.became_playing)
            if playing:
                self.active = playing[-1]
            elif not (self.active and self.active.name in self.players):
                self.active = players[0] if players else None
        if self.active is not previous and self.active:
            log.info('following %s', self.active.identity)
        if notify and self.active is not previous:
            self.revision += 1
            self.on_change('player')

    # --- position polling ----------------------------------------------------
    def _poll(self):
        # Every second; four times a second for players that report Position
        # in steps, so a fresh step is seen soon after it lands.
        self.ticks += 1
        player = self.active
        if player and player.has_clock:
            if player.playing and time.monotonic() - player.clock_received > CLOCK_QUIET:
                log.info('%s stopped sending its clock; polling its position again', player.identity)
                self._drop_clock(player)
            return True
        if player and player.playing and (player.coarse or self.ticks % (POLL_MS // FAST_POLL_MS) == 0):
            self._request_position(player)
        return True

    def _request_position(self, player):
        revision = self.revision
        sent = time.monotonic()
        self.bus.call(player.name, PATH, 'org.freedesktop.DBus.Properties', 'Get',
                      GLib.Variant('(ss)', (IFACE, 'Position')), GLib.VariantType('(v)'),
                      Gio.DBusCallFlags.NONE, 1500, None, self._got_position,
                      (player, revision, sent))

    def _got_position(self, bus, result, data):
        player, revision, sent = data
        try:
            micros = bus.call_finish(result).unpack()[0]
        except GLib.Error:
            return
        if player.has_clock:
            return
        if revision != self.revision and player is self.active:
            return  # a seek or track change happened meanwhile; this sample is stale
        received = time.monotonic()
        seconds = int(micros) / 1e6
        if player.playing and seconds <= .05:
            player.zero_polls += 1
            # Stuck at 0 while clearly playing: trust our own clock instead.
            if player.zero_polls >= 3 and received - player.became_playing > 2.5:
                player.clock_only = True
            if player.clock_only:
                if player.zero_polls == 3:
                    log.info('%s reports position 0 while playing; using our own clock', player.identity)
                return
        else:
            player.zero_polls = 0
            player.clock_only = False
        if player.playing:
            player.take_sample(seconds, (sent + received) / 2)
        elif abs(player.anchor_pos - seconds) > .04:
            player.set_anchor(seconds, received)

    # --- the player's own clock (PlayerClock1) ---------------------------------
    def _got_clock_version(self, bus, result, player):
        try:
            version = int(bus.call_finish(result).unpack()[0])
        except (GLib.Error, TypeError, ValueError):
            return  # plain MPRIS player
        if version >= 1 and self.players.get(player.name) is player:
            player.has_clock = True
            player.clock_received = time.monotonic()
            log.info('%s offers its own clock (PlayerClock1 v%d)', player.identity, version)
            self.bus.call(player.name, PATH, CLOCK_IFACE, 'GetClock', None, GLib.VariantType('(a{sv})'),
                          Gio.DBusCallFlags.NONE, 2000, None, self._got_clock, player)

    def _got_clock(self, bus, result, player):
        try:
            clock = bus.call_finish(result).unpack()[0]
        except GLib.Error:
            return
        if self.players.get(player.name) is player:
            self._use_clock(player, clock)

    def _clock_changed(self, bus, sender, path, iface, signal, params):
        player = self._by_owner(sender)
        if player:
            player.has_clock = True
            self._use_clock(player, params.unpack()[0])

    @staticmethod
    def _clock_fits(player, track_id):
        """The clock is about the track MPRIS last announced."""
        ours = player.metadata.get('mpris:trackid')
        return not ours or not track_id or str(track_id) == str(ours)

    def _use_clock(self, player, clock, notify=True):
        try:
            position = int(clock['position']) / 1e6
            at = int(clock['time']) / 1e6
            rate = float(clock.get('rate', 1.0)) or 1.0
            playing = bool(clock['playing'])
            generation = int(clock.get('generation', 0))
        except (KeyError, TypeError, ValueError):
            return
        track_id = clock.get('track_id')
        if not self._clock_fits(player, track_id):
            player.pending_clock = clock  # Metadata for this track is on its way
            return
        player.pending_clock = None
        expected = player.raw_position() if player.clock else None
        restarted = player.clock_generation is not None and generation != player.clock_generation
        first = player.clock is None
        player.clock = (position, at, rate, playing)
        player.clock_track = track_id
        player.clock_generation = generation
        player.clock_received = time.monotonic()
        player.rate = rate
        player.clock_only, player.coarse = False, False
        player.correction, player.sync_event = 0.0, None
        if first:
            log.info('%s: following its own clock', player.identity)
        # Keep the plain anchor in step, for a fallback to polling.
        player.anchor_pos, player.anchor_t = position, at
        if not notify or player is not self.active:
            return
        now = position + (time.monotonic() - at) * rate if playing else position
        jumped = expected is not None and abs(now - expected) > CLOCK_JUMP
        if (restarted and not first) or jumped:
            # A seek finished, or the same track started again.
            self.revision += 1
            self.on_change('seek')

    def _drop_clock(self, player):
        if player.clock:
            player.anchor_pos, player.anchor_t = player.raw_position(), time.monotonic()
        player.has_clock = False
        player.clock = None
        player.clock_generation = None
        self._request_position(player)

    # --- control -------------------------------------------------------------
    def _call(self, method, params=None):
        if self.active:
            self.bus.call(self.active.name, PATH, IFACE, method, params, None,
                          Gio.DBusCallFlags.NONE, 2000, None, None)

    def play_pause(self):
        self._call('PlayPause')

    def stop(self):
        self._call('Stop')

    def seek_by(self, seconds):
        self._call('Seek', GLib.Variant('(x)', (int(seconds * 1e6),)))

    def seek_to(self, seconds):
        player = self.active
        if player and player.metadata.get('mpris:trackid'):
            self._call('SetPosition', GLib.Variant('(ox)', (player.metadata['mpris:trackid'],
                                                            int(max(0, seconds) * 1e6))))
        elif player:
            self.seek_by(seconds - player.raw_position())

    def pin(self, name):
        self.pinned = name or ''
        self._choose()
