"""Caption colour from album art, the desktop wallpaper or the system accent.

Nothing here is tied to one desktop. The wallpaper is looked up with a
list of small readers (GNOME-family gsettings, KDE Plasma, XFCE, LXQt,
swww, hyprpaper, swaybg, waypaper, feh, nitrogen, Noctalia); the user can
always pick an image instead. The accent colour comes from the
freedesktop Settings portal (GNOME 47+, KDE Plasma 6, ...).
"""
import colorsys
import configparser
import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path
from .i18n import _

MODES = ('manual', 'album', 'wallpaper', 'accent')
MODE_LABELS = (_('Fixed colour'), _('Album art'), _('Wallpaper'), _('System accent colour'))
STYLES = ('balanced', 'vibrant', 'soft', 'muted', 'monochrome')
IMAGE_SUFFIXES = ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff', '.jxl', '.avif')


# --- palette ----------------------------------------------------------------

def palette_color(pixels, style='balanced'):
    """Dominant hue of ``pixels`` (iterable of (r, g, b) 0-255), made readable
    on a dark background according to ``style``."""
    buckets = {}
    for rgb in pixels:
        h, s, v = colorsys.rgb_to_hsv(*(x / 255 for x in rgb[:3]))
        if s < .12 or v < .12:
            continue
        row = buckets.setdefault(min(23, int(h * 24)), [0.0, 0.0, 0.0])
        weight = s * v if style == 'vibrant' else .3 + s * v
        row[0] += weight
        row[1] += h * weight
        row[2] += s * weight
    if buckets:
        weight, hue, saturation = max(buckets.values(), key=lambda row: row[0])
        h, s = hue / weight, saturation / weight
    else:
        h, s = 0.0, 0.0
    if style == 'vibrant':
        s, v = (max(.65, s) if s else 0), 1.0
    elif style == 'soft':
        s, v = min(.28, s * .4), .96
    elif style == 'muted':
        s, v = min(.3, s * .45), .76
    elif style == 'monochrome':
        s, v = 0.0, .85
    else:
        s, v = min(.55, s), .92
    return [round(c * 255) for c in colorsys.hsv_to_rgb(h, s, v)]


def readable(rgb, style='balanced'):
    """Lift a raw colour (e.g. an accent) to caption brightness."""
    return palette_color([rgb] * 4, style) if max(rgb) - min(rgb) > 30 else [round(c) for c in rgb]


def image_pixels(path, size=64):
    import gi
    gi.require_version('GdkPixbuf', '2.0')
    from gi.repository import GdkPixbuf
    image = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), size, size, True)
    data = image.get_pixels()
    channels, stride = image.get_n_channels(), image.get_rowstride()
    for y in range(image.get_height()):
        for x in range(image.get_width()):
            offset = y * stride + x * channels
            if channels == 4 and data[offset + 3] < 128:
                continue
            yield data[offset:offset + 3]


def color_from_image(path, style='balanced'):
    return palette_color(list(image_pixels(path)), style)


def image_color(path, style='balanced'):
    """(caption colour, colourful) for an image; ``colourful`` is False for
    black-and-white or nearly grey images, which can only give white/grey."""
    pixels = list(image_pixels(path))
    saturated = 0
    for rgb in pixels:
        high, low = max(rgb[:3]), min(rgb[:3])
        if high >= 31 and (high - low) / high >= .12:
            saturated += 1
    return palette_color(pixels, style), saturated >= max(1, len(pixels) * .02)


# --- album art ----------------------------------------------------------------

def album_art(metadata, cache, download=True):
    """Local path of the track's cover (``mpris:artUrl``), downloading
    http(s) covers into ``cache`` (only already downloaded ones if not
    ``download``). Returns None when there is none."""
    url = (metadata or {}).get('mpris:artUrl') or ''
    if url.startswith('file:'):
        path = Path(urllib.parse.unquote(urllib.parse.urlparse(url).path))
        return path if path.is_file() else None
    if url.startswith(('http://', 'https://')):
        cache = Path(cache)
        target = cache / (hashlib.sha1(url.encode()).hexdigest()[:20] + '.img')
        if target.is_file():
            return target
        if not download:
            return None
        cache.mkdir(parents=True, exist_ok=True)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'EchoType'}),
                                        timeout=8) as response:
                data = response.read(8 * 1024 * 1024)
        except (OSError, ValueError):
            return None
        target.write_bytes(data)
        return target
    return None


# --- system accent (xdg-desktop-portal) ------------------------------------------

def accent_color():
    """(r, g, b) 0-255 from org.freedesktop.appearance accent-color, or None."""
    try:
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync('org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop',
                              'org.freedesktop.portal.Settings', 'ReadOne',
                              GLib.Variant('(ss)', ('org.freedesktop.appearance', 'accent-color')),
                              None, Gio.DBusCallFlags.NONE, 2000, None)
        value = reply.unpack()[0]
        while isinstance(value, GLib.Variant):
            value = value.unpack()
        r, g, b = (float(c) for c in value)
        if not all(0 <= c <= 1 for c in (r, g, b)):
            return None  # "unset" is reported out of range
        return [round(r * 255), round(g * 255), round(b * 255)]
    except Exception:  # noqa: BLE001 - no portal, old portal, unset key
        return None


# --- wallpaper ---------------------------------------------------------------------

def _path(value, base=None):
    if not value:
        return None
    value = str(value).strip().strip('\'"')
    if value.startswith('file://'):
        value = urllib.parse.unquote(urllib.parse.urlparse(value).path)
    path = Path(os.path.expandvars(value)).expanduser()
    if base and not path.is_absolute():
        path = Path(base) / path
    return path if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES else None


def _run(*argv):
    if not shutil.which(argv[0]):
        return ''
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ''


def _gsettings(home):
    dark = 'dark' in _run('gsettings', 'get', 'org.gnome.desktop.interface', 'color-scheme')
    for schema, keys in (('org.gnome.desktop.background', ('picture-uri-dark', 'picture-uri') if dark
                          else ('picture-uri', 'picture-uri-dark')),
                         ('org.cinnamon.desktop.background', ('picture-uri',)),
                         ('org.mate.background', ('picture-filename',)),
                         ('org.gnome.desktop.background', ('picture-uri',))):
        for key in keys:
            found = _path(_run('gsettings', 'get', schema, key))
            if found:
                return found
    return None


def _plasma(home):
    config = home / '.config/plasma-org.kde.plasma.desktop-appletsrc'
    try:
        text = config.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    for match in re.finditer(r'^Image=(.+)$', text, re.M):
        found = _path(match[1])
        if found:
            return found
    return None


def _xfce(home):
    for line in _run('xfconf-query', '-c', 'xfce4-desktop', '-l').split():
        if line.endswith('/last-image'):
            found = _path(_run('xfconf-query', '-c', 'xfce4-desktop', '-p', line))
            if found:
                return found
    return None


def _ini_value(path, keys):
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(path, encoding='utf-8')
    except (configparser.Error, UnicodeDecodeError):
        return None
    for section in parser.sections():
        for key in keys:
            found = _path(parser[section].get(key))
            if found:
                return found
    return None


def _lxqt(home):
    for name in ('lxqt', 'default'):
        found = _ini_value(home / '.config/pcmanfm-qt' / name / 'settings.conf', ('wallpaper',))
        if found:
            return found
    return None


def _waypaper(home):
    return _ini_value(home / '.config/waypaper/config.ini', ('wallpaper',))


def _nitrogen(home):
    return _ini_value(home / '.config/nitrogen/bg-saved.cfg', ('file',))


VIDEO_SUFFIXES = ('.mp4', '.mkv', '.webm', '.mov', '.avi', '.m4v', '.gif')
# Animated-wallpaper programs whose command line names the video they play.
VIDEO_WALLPAPER_PROGRAMS = ('mpvpaper', 'gslapper', 'xwinwrap', 'hidamari', 'linux-wallpaperengine')


def _video(value):
    if not value:
        return None
    path = Path(os.path.expanduser(str(value).strip())).resolve()
    return path if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES else None


def running_video_wallpaper(home, proc='/proc'):
    """Video file an animated-wallpaper program is playing right now, if any.
    Reads Noctalia's mpvpaper state, then running programs' command lines."""
    try:
        state = json.loads((home / '.local/state/noctalia/mpvpaper/assignments.json').read_text())
        for value in (state.get('assignments') or {}).values():
            if _video(value):
                return _video(value)
    except (OSError, ValueError, AttributeError):
        pass
    try:
        pids = [d for d in os.listdir(proc) if d.isdigit()]
    except OSError:
        return None
    for pid in pids:
        try:
            with open('%s/%s/comm' % (proc, pid)) as f:
                if f.read().strip() not in VIDEO_WALLPAPER_PROGRAMS:
                    continue
            with open('%s/%s/cmdline' % (proc, pid), 'rb') as f:
                args = f.read().decode(errors='replace').split('\0')
        except OSError:
            continue
        for arg in reversed(args):
            if _video(arg):
                return _video(arg)
    return None


def video_frame(video, cache):
    """A still frame (about 1 s in) of ``video``, cached; needs ffmpeg or PyAV."""
    stat = video.stat()
    key = hashlib.sha1(('%s|%d|%d' % (video, stat.st_size, stat.st_mtime)).encode()).hexdigest()[:16]
    out = Path(cache) / key / (video.stem + '.jpg')
    if out.is_file():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which('ffmpeg'):
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', '1', '-i', str(video), '-frames:v', '1',
                       '-vf', 'scale=480:-2', str(out)], capture_output=True, timeout=20)
    else:
        try:
            import av
            with av.open(str(video)) as container:
                for frame in container.decode(video=0):
                    frame.to_image().save(str(out))
                    break
        except Exception:  # noqa: BLE001 - no PyAV/Pillow, unreadable video
            pass
    return out if out.is_file() and out.stat().st_size else None


def _video_wallpaper(home):
    video = running_video_wallpaper(home)
    if not video:
        return None
    cache = Path(os.environ.get('XDG_CACHE_HOME') or home / '.cache') / 'echotype' / 'wallpaper'
    return video_frame(video, cache)


def _swww(home):
    # Without a running daemon the query waits about half a second to fail.
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR') or '/run/user/%d' % os.getuid())
    if not any(runtime.glob('*swww*')) and not any(runtime.glob('*awww*')):
        return None
    for line in (_run('swww', 'query') + _run('awww', 'query')).splitlines():
        match = re.search(r'image:\s*(.+)$', line)
        if match and _path(match[1]):
            return _path(match[1])
    return None


def _hyprpaper(home):
    try:
        text = (home / '.config/hypr/hyprpaper.conf').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    for match in re.finditer(r'^\s*(?:wallpaper|path)\s*=\s*(?:[^,\n]*,)?\s*(.+)$', text, re.M):
        found = _path(match[1])
        if found:
            return found
    return None


def _swaybg(home):
    for proc in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            argv = proc.read_bytes().split(b'\0')
        except OSError:
            continue
        if argv and argv[0].endswith(b'swaybg'):
            for flag, value in zip(argv, argv[1:]):
                if flag in (b'-i', b'--image'):
                    found = _path(value.decode(errors='replace'))
                    if found:
                        return found
    return None


def _feh(home):
    try:
        text = (home / '.fehbg').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    for match in re.finditer(r"'([^']+)'", text):
        found = _path(match[1])
        if found:
            return found
    return None


def _noctalia(home):
    try:
        import tomllib
        data = tomllib.loads((home / '.local/state/noctalia/settings.toml').read_text())['wallpaper']
        # "last" is the wallpaper set most recently; per-monitor entries can
        # be stale (a monitor that is no longer used).
        values = [data.get('last', {}).get('path')]
        values += [v.get('path') for v in data.get('monitors', {}).values()]
        values += [data.get('default', {}).get('path')]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        values = []
    try:
        cache = json.loads((home / '.cache/noctalia/wallpapers.json').read_text())
        for entry in cache.get('wallpapers', {}).values():
            values += [entry.get('dark'), entry.get('light')]
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    for value in values:
        found = _path(value)
        if found:
            return found
    return None


def _desktop_order():
    desktop = (os.environ.get('XDG_CURRENT_DESKTOP') or '').lower()
    order = []
    if 'kde' in desktop:
        order.append(_plasma)
    if 'xfce' in desktop:
        order.append(_xfce)
    if 'lxqt' in desktop:
        order.append(_lxqt)
    if any(n in desktop for n in ('gnome', 'unity', 'budgie', 'cinnamon', 'x-cinnamon', 'mate', 'pantheon')):
        order.append(_gsettings)
    # Standalone wallpaper tools (tiling compositors and X11 window managers).
    order += [_video_wallpaper, _swww, _hyprpaper, _swaybg, _waypaper, _noctalia, _feh, _nitrogen,
              _plasma, _xfce, _lxqt, _gsettings]
    seen = []
    return [f for f in order if not (f in seen or seen.append(f))]


def current_wallpaper(home=None):
    home = Path(home) if home else Path.home()
    for reader in _desktop_order():
        try:
            found = reader(home)
        except Exception:  # noqa: BLE001 - a broken reader must not break the others
            found = None
        if found:
            return found
    return None
