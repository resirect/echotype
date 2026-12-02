"""Tell the user when a new EchoType is out.

Two sources, both optional (Tab → Lyrics → "Check for updates"):

* Flatpak installs from the EchoType repository use the Flatpak portal's
  update monitor: it reports when the repository has a newer build, can
  install it from inside the app, and can start the new version. Nothing
  extra is sent anywhere; flatpak already polls the repository.
* Every install also asks GitHub for the latest release number, at most
  about once a day (an anonymous request: IP address and "EchoType/<version>").
  That covers the AUR, source installs and the single-file Flatpak bundle.
"""
import json
import os
import re
import sys
import threading
import time
import urllib.request
from pathlib import Path

from gi.repository import Gio, GLib

from . import APP_ID, HOMEPAGE, __version__
from .i18n import _

LATEST = 'https://api.github.com/repos/resirect/echotype/releases/latest'
RELEASES = HOMEPAGE + '/releases/latest'
CHECK_EVERY = 20 * 3600          # seconds between GitHub checks, across restarts
RECHECK_MS = 6 * 3600 * 1000     # while running
PORTAL = 'org.freedesktop.portal.Flatpak'
PORTAL_PATH = '/org/freedesktop/portal/Flatpak'
MONITOR = 'org.freedesktop.portal.Flatpak.UpdateMonitor'
SPAWN_LATEST_VERSION = 2
UPDATE_COMMAND = 'flatpak update ' + APP_ID
COMMAND = 'echotype'            # the Flatpak's command, started again after an update


def version_tuple(text):
    numbers = re.findall(r'\d+', str(text or ''))
    return tuple(int(n) for n in numbers[:4]) if numbers else ()


def newer(candidate, current=__version__):
    return bool(version_tuple(candidate)) and version_tuple(candidate) > version_tuple(current)


def install_kind():
    """'flatpak', 'package' (AUR / distribution), 'checkout' (running from a
    git clone) or 'source' (installed with install.sh / pip)."""
    if os.path.exists('/.flatpak-info'):
        return 'flatpak'
    here = Path(__file__).resolve()
    if (here.parent.parent / '.git').exists():
        return 'checkout'
    if str(here).startswith('/usr/'):
        return 'package'
    return 'source'


def fetch_latest(timeout=10):
    """Latest release as {'version', 'url'}, or None. Blocking."""
    request = urllib.request.Request(LATEST, headers={
        'User-Agent': 'EchoType/' + __version__, 'Accept': 'application/vnd.github+json'})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read(200_000))
    except (OSError, ValueError):
        return None
    if data.get('draft') or data.get('prerelease') or not data.get('tag_name'):
        return None
    return {'version': data['tag_name'].lstrip('vV'), 'url': data.get('html_url') or RELEASES}


class UpdateChecker:
    """Calls ``on_change()`` (main loop) whenever what should be shown changes;
    read ``notice()`` for it."""

    def __init__(self, settings, on_change):
        self.settings = settings
        self.on_change = on_change
        self.kind = install_kind()
        self.latest = None          # from GitHub: {'version', 'url'}
        self.portal = None          # None | 'available' | 'installing' | 'installed' | 'failed'
        self.progress = 0
        self.error = ''
        self.monitor = None
        self.bus = None
        self.timer = None
        self.started = False

    # --- life cycle -----------------------------------------------------------
    def start(self):
        if self.started or not self.settings['check_updates']:
            return
        self.started = True
        cached = self.settings['update_latest']
        if cached and newer(cached.get('version')):
            self.latest = cached
        if self.kind == 'flatpak':
            self._start_monitor()
        self._maybe_fetch()
        self.timer = GLib.timeout_add(RECHECK_MS, self._recheck)
        self.on_change()

    def stop(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        if self.monitor and self.bus:
            self.bus.call(PORTAL, self.monitor, MONITOR, 'Close', None, None,
                          Gio.DBusCallFlags.NONE, -1, None, None)
        self.monitor = None
        self.latest = None
        self.portal = None
        self.started = False
        self.on_change()

    def _recheck(self):
        self._maybe_fetch(force=True)
        return True

    # --- GitHub ---------------------------------------------------------------
    def _maybe_fetch(self, force=False):
        last = float(self.settings['update_checked'] or 0)
        if not force and time.time() - last < CHECK_EVERY:
            return

        def work():
            found = fetch_latest()
            GLib.idle_add(self._fetched, found)
        threading.Thread(target=work, daemon=True).start()

    def _fetched(self, found):
        if not self.started:
            return False
        self.settings.set('update_checked', time.time())
        if found:
            self.settings.set('update_latest', found)
            self.latest = found if newer(found['version']) else None
            self.on_change()
        return False

    # --- Flatpak portal -------------------------------------------------------
    def _start_monitor(self):
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        except GLib.Error:
            return
        self.bus.call(PORTAL, PORTAL_PATH, 'org.freedesktop.portal.Flatpak', 'CreateUpdateMonitor',
                      GLib.Variant('(a{sv})', ({},)), GLib.VariantType('(o)'),
                      Gio.DBusCallFlags.NONE, -1, None, self._monitor_created)

    def _monitor_created(self, bus, result):
        try:
            self.monitor = bus.call_finish(result).unpack()[0]
        except GLib.Error:
            return  # no portal (very old flatpak): the GitHub check still works
        bus.signal_subscribe(PORTAL, MONITOR, None, self.monitor, None,
                             Gio.DBusSignalFlags.NONE, self._monitor_signal)

    def _monitor_signal(self, bus, sender, path, iface, signal, params):
        info = params.unpack()[0]
        if signal == 'UpdateAvailable':
            running, local = info.get('running-commit'), info.get('local-commit')
            remote = info.get('remote-commit')
            if remote and remote != local:
                self.portal = 'available'
            elif local and running and local != running:
                self.portal = 'installed'   # updated outside the app; restart to use it
            self.on_change()
        elif signal == 'Progress':
            status = info.get('status', 0)
            self.progress = info.get('progress', self.progress)
            if status == 2:
                self.portal = 'installed'
            elif status == 3:
                self.portal = 'failed'
                self.error = info.get('error_message') or _('the update could not be installed')
            elif status == 1:   # nothing to do: already current
                self.portal = 'installed' if self.portal == 'installing' else None
            self.on_change()

    def install(self, window_handle=''):
        """Flatpak only: download and install the update through the portal."""
        if not (self.monitor and self.bus):
            return False
        self.portal, self.progress, self.error = 'installing', 0, ''
        self.on_change()

        def done(bus, result):
            try:
                bus.call_finish(result)
            except GLib.Error as error:
                self.portal = 'failed'
                self.error = error.message
                self.on_change()
        self.bus.call(PORTAL, self.monitor, MONITOR, 'Update',
                      GLib.Variant('(sa{sv})', (window_handle, {})), None,
                      Gio.DBusCallFlags.NONE, -1, None, done)
        return True

    def restart(self):
        """Flatpak only: start the newest installed version. True if it started."""
        if not self.bus:
            return False
        try:
            self.bus.call_sync(PORTAL, PORTAL_PATH, 'org.freedesktop.portal.Flatpak', 'Spawn',
                               GLib.Variant('(ayaaya{uh}a{ss}ua{sv})', (
                                   b'/\0', [COMMAND.encode() + b'\0'], {}, {}, SPAWN_LATEST_VERSION, {})),
                               None, Gio.DBusCallFlags.NONE, 5000, None)
        except GLib.Error:
            return False
        return True

    # --- what to show ---------------------------------------------------------
    def notice(self):
        """None, or {'text', 'action': 'update' | 'restart' | 'open' | None,
        'version', 'url'} for the banner; hidden once dismissed for that version."""
        shown = self._notice()
        if shown and not shown.get('busy') and shown['version'] == self.settings['update_dismissed']:
            return None
        return shown

    def _notice(self):
        if not self.started:
            return None
        version = self.latest['version'] if self.latest else ''
        url = self.latest['url'] if self.latest else RELEASES
        name = 'EchoType ' + version if version else _('A new EchoType')
        if self.portal == 'installing':
            return {'text': _('Installing %s… %d%%') % (name, self.progress), 'action': None,
                    'version': version, 'url': url, 'busy': True}
        if self.portal == 'installed':
            return {'text': _('%s is installed. Restart to use it.') % name, 'action': 'restart',
                    'version': version or 'installed', 'url': url}
        if self.portal == 'failed':
            # Usually the desktop cannot show Flatpak's one-time "Update EchoType?"
            # question (e.g. a GNOME portal backend without GNOME Shell).
            return {'text': _('The update could not be installed from here. Run this in a terminal '
                            'instead: ') + UPDATE_COMMAND, 'action': 'copy', 'command': UPDATE_COMMAND,
                    'version': version or 'failed', 'url': url}
        if self.portal == 'available':
            return {'text': _('%s is ready to install.') % name, 'action': 'update',
                    'version': version or 'flatpak', 'url': url}
        if not version:
            return None
        how = {
            'flatpak': _('It arrives here by itself if you installed from the EchoType repository; '
                       'otherwise download the new EchoType.flatpak.'),
            'package': _('Update it with your package manager (for example: yay -Syu).'),
            'checkout': _('Run "git pull" in the EchoType folder.'),
            'source': _('In the EchoType folder, run "git\u00a0pull", then install.sh again.'),
        }[self.kind]
        return {'text': _('%s is out. %s') % (name, how), 'action': 'open', 'version': version, 'url': url}


if __name__ == '__main__':  # python -m echotype.updates: print what the check finds
    print('install:', install_kind(), '· running', __version__, '·', sys.executable)
    print('latest release:', fetch_latest())
