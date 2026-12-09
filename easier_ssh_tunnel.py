#!/usr/bin/env python3
"""
Easier SSH Tunnel Manager - GUI for managing SSH tunnels on Ubuntu/GNOME.
Fork of Easy SSH Tunnel Manager (ProjectMakersDE, MIT).
"""

import gi
gi.require_version('Gtk', '3.0')
try:
    gi.require_version('AppIndicator3', '0.1')
    from gi.repository import AppIndicator3
except (ValueError, ImportError):
    try:
        gi.require_version('AyatanaAppIndicator3', '0.1')
        from gi.repository import AyatanaAppIndicator3 as AppIndicator3
    except (ValueError, ImportError):
        AppIndicator3 = None  # no tray library: window mode only
try:
    gi.require_version('Notify', '0.7')
    from gi.repository import Notify
except (ValueError, ImportError):
    Notify = None  # notifications fall back to notify-send
from gi.repository import Gtk, Gdk, Gio, GLib, GObject, Pango
import cairo
import subprocess
import fnmatch
import glob
import hashlib
import ipaddress
import itertools
import colorsys
import json
import math
import shlex
import sqlite3
import tarfile
import urllib.request
import struct
import tempfile
import urllib.parse
import os
import shutil
import signal
import sys
import re
import socket
import threading
import time
import random
import uuid
from pathlib import Path

APP_ID = "easier-ssh-tunnel"
APP_NAME = "Easier SSH Tunnel Manager"

# Status colors
COLOR_GREEN = "#73bf69"
COLOR_RED = "#f2495c"
COLOR_ORANGE = "#ff9830"
COLOR_YELLOW = "#fade2a"
COLOR_DIM = "#8e8e9a"
COLOR_GREY = "#6e7180"

# Statuses that mean the port is open; the row switch shows these as ON
ON_STATUSES = ("Running", "Connecting", "External")

# Default colors handed out to tunnels without one
TUNNEL_PALETTE = ["#7eb26d", "#eab839", "#6ed0e0", "#ef843c",
                  "#e24d42", "#1f78c1", "#ba43a9", "#705da0"]

# Colors with "Generate colors" off in Settings
PLAIN_NEW_COLOR = "#4e9c4e"       # tunnels you create, import or add to the list
PLAIN_EXTERNAL_COLOR = "#817f8b"  # tunnels opened outside the app

HEX_RE = re.compile(r'^#?([0-9a-fA-F]{6})$')

# ssh options that take a value, needed to find the destination in a command line
SSH_OPTS_WITH_ARG = set("BbcDEeFIiJLlmOoPpQRSWw")


def random_tunnel_color(taken=()):
    """A random color that reads well on the dark theme: any hue, saturation 55-90%, lightness
    55-70%, redrawn (up to 30 times) while its hue is within 20 degrees of a taken color."""
    taken_hues = []
    for color in taken:
        color = normalize_hex(color)
        if color:
            r, g, b = (int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))
            hue, _lightness, saturation = colorsys.rgb_to_hls(r, g, b)
            if saturation > 0.15:  # greys have no hue to keep away from
                taken_hues.append(hue)
    hue = random.random()
    for _ in range(30):
        if all(min(abs(hue - t), 1 - abs(hue - t)) >= 20 / 360 for t in taken_hues):
            break
        hue = random.random()
    r, g, b = colorsys.hls_to_rgb(hue, random.uniform(0.55, 0.70), random.uniform(0.55, 0.90))
    return '#{:02x}{:02x}{:02x}'.format(*(round(v * 255) for v in (r, g, b)))


def normalize_hex(value):
    """Return '#rrggbb' for a valid hex color, else None"""
    match = HEX_RE.match((value or '').strip())
    return f"#{match.group(1).lower()}" if match else None


def _srgb_to_linear(c):
    c /= 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(c):
    c = max(0.0, min(1.0, c))
    return 255 * (12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055)


def hex_to_oklch(hex_color):
    """'#rrggbb' -> (lightness 0-1, chroma, hue in degrees) in the OKLCH color space"""
    value = normalize_hex(hex_color) or COLOR_DIM
    r, g, b = (_srgb_to_linear(int(value[i:i + 2], 16)) for i in (1, 3, 5))
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    lightness = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s
    a = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
    b2 = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
    return lightness, math.hypot(a, b2), math.degrees(math.atan2(b2, a)) % 360


def oklch_to_hex(lightness, chroma, hue):
    """OKLCH -> '#rrggbb'; chroma is reduced until the color fits in sRGB"""
    for _ in range(60):
        a = chroma * math.cos(math.radians(hue))
        b = chroma * math.sin(math.radians(hue))
        l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
        m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
        s = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
        rgb = (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
               -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
               -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)
        if all(-1e-4 <= c <= 1 + 1e-4 for c in rgb):
            break
        chroma *= 0.95
    return "#" + "".join(f"{round(_linear_to_srgb(c)):02x}" for c in rgb)


# 5 shades: 2 tints, the middle, 2 darker shades. How far each tint is toward almost white,
# and each darker shade toward almost black (the ends themselves are not offered)
LIGHT_STEPS = [0.63, 0.32]
DARK_STEPS = [0.32, 0.61]
SHADE_COUNT = len(LIGHT_STEPS) + 1 + len(DARK_STEPS)
# Lightness gaps from the middle for muted colors, about those of a typical vivid row
MUTED_OFFSETS = [0.165, 0.085, 0.0, -0.16, -0.305]
MIDDLE_TINT = len(LIGHT_STEPS)
WHITE_LIGHTNESS, BLACK_LIGHTNESS = 0.97, 0.22

# Hue shifting: lighter shades turn slightly toward yellow, darker ones toward purple, by at
# most these many degrees, reached three steps away from the middle
LIGHT_HUE, DARK_HUE = 100.0, 300.0
LIGHT_SHIFT, DARK_SHIFT = 11.0, 7.7


def _shifted_hue(hue, delta):
    target, limit = (LIGHT_HUE, LIGHT_SHIFT) if delta > 0 else (DARK_HUE, DARK_SHIFT)
    diff = (target - hue + 180) % 360 - 180
    amount = min(1.0, abs(delta) / 0.25) * limit
    return (hue + max(-amount, min(amount, diff))) % 360


def _in_gamut(lightness, chroma, hue):
    a = chroma * math.cos(math.radians(hue))
    b = chroma * math.sin(math.radians(hue))
    l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    rgb = (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
           -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
           -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)
    return all(-1e-4 <= c <= 1 + 1e-4 for c in rgb)


def _max_chroma(lightness, hue):
    """Highest chroma the screen can show at this lightness and hue"""
    low, high = 0.0, 0.4
    for _ in range(24):
        mid = (low + high) / 2
        low, high = (mid, high) if _in_gamut(lightness, mid, hue) else (low, mid)
    return low


def _preset_lightness(hue):
    """Lightness of the theme preset closest in hue"""
    def distance(color):
        diff = abs(hex_to_oklch(color)[2] - hue)
        return min(diff, 360 - diff)
    return hex_to_oklch(min(BASE_COLORS, key=distance))[0]


def tint_row(color):
    """5 shades of a color, from light to dark. The middle tile (index 2) is the
    most vibrant one: a vivid color is the middle itself; for a muted color the middle has the
    same hue at a typical lightness, about as vibrant as the color, and the color itself takes
    the tile matching its lightness."""
    color = normalize_hex(color)
    lightness, chroma, hue = hex_to_oklch(color)
    vivid = chroma >= 0.08 and chroma >= 0.8 * _max_chroma(lightness, hue)
    if vivid:
        mid_light, mid_chroma = lightness, chroma
    else:
        mid_light = (lightness + _preset_lightness(hue)) / 2
        gain = _max_chroma(mid_light, hue) / max(_max_chroma(lightness, hue), 1e-6)
        mid_chroma = chroma * max(1.0, min(1.25, gain))
    if vivid:
        levels = ([mid_light + (WHITE_LIGHTNESS - mid_light) * t for t in LIGHT_STEPS] + [mid_light]
                  + [mid_light - (mid_light - BLACK_LIGHTNESS) * t for t in DARK_STEPS])
    else:
        # Fixed gaps around the middle; the window moves as a whole: first to stay on screen,
        # then so a color lighter than the top (or darker than the bottom) becomes the new
        # ceiling (or floor)
        levels = [mid_light + offset for offset in MUTED_OFFSETS]
        shift = 0.0
        if levels[0] > max(lightness, WHITE_LIGHTNESS):
            shift = max(lightness, WHITE_LIGHTNESS) - levels[0]
        elif levels[-1] < min(lightness, 0.2):
            shift = min(lightness, 0.2) - levels[-1]
        levels = [level + shift for level in levels]
        if lightness > levels[0]:
            shift = lightness - levels[0]
        elif lightness < levels[-1]:
            shift = lightness - levels[-1]
        else:
            shift = 0.0
        levels = [level + shift for level in levels]
        mid_light = levels[MIDDLE_TINT]
    fades = ([1 - 0.85 * t ** 1.6 for t in LIGHT_STEPS] + [1.0]
             + [1 - 0.5 * t ** 2 for t in DARK_STEPS])
    row = [oklch_to_hex(level, mid_chroma * fade, _shifted_hue(hue, level - mid_light))
           for level, fade in zip(levels, fades)]
    slot = MIDDLE_TINT if vivid else min(range(len(levels)), key=lambda i: abs(levels[i] - lightness))
    row[slot] = color
    return row


class ColorMemory:
    """Your colors, recent colors and the shade rows they belong to, in colors.json"""

    MAX_RECENT = 12
    MAX_MINE = 11
    MAX_ROWS = 200

    def __init__(self, config_dir):
        self.path = Path(config_dir) / 'colors.json'
        try:
            with open(self.path) as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        self.recent = data.get('recent', [])
        self.rows = data.get('rows', [])
        # Your colors always shows the middle shade of each row, so the list is not a mix of
        # light and dark tints
        self.mine = []
        for color in data.get('mine', []):
            middle = self.row_for(color)[MIDDLE_TINT]
            if middle not in self.mine:
                self.mine.append(middle)

    # Your colors as last saved, while the picker is open: they are saved only on its Select;
    # Recent is saved right away
    held_mine = None

    def hold(self):
        self.held_mine = list(self.mine)

    def _save(self):
        mine = self.mine if self.held_mine is None else self.held_mine
        try:
            with open(self.path, 'w') as f:
                json.dump({'recent': self.recent, 'mine': mine, 'rows': self.rows}, f, indent=2)
        except OSError as e:
            print(f"Error saving colors: {e}")

    def row_for(self, color):
        """The saved shade row that contains color, else a new one around it"""
        color = normalize_hex(color)
        for row in self.rows:
            if color in row:
                return list(row)
        return tint_row(color)

    def _keep_row(self, row):
        if row in self.rows:
            self.rows.remove(row)
        self.rows = ([row] + self.rows)[:self.MAX_ROWS]

    def add_mine(self, color):
        """A custom color for Your colors, shown as the middle shade of its row"""
        row = self.row_for(color)
        self._keep_row(row)
        middle = row[MIDDLE_TINT]
        self.mine = ([middle] + [c for c in self.mine if c != middle])[:self.MAX_MINE]
        self._save()

    def restore_mine(self, mine):
        """Put Your colors back as they were (the picker was cancelled)"""
        self.mine = list(mine)

    def add_recent(self, color):
        """A color picked in the editor goes to Recent right away (saved), so it is not lost"""
        color = normalize_hex(color)
        if color:
            self.recent = ([color] + [c for c in self.recent if c != color])[:self.MAX_RECENT]
            self._save()

    def release(self):
        """The picker closed: save Your colors as it left them"""
        self.held_mine = None
        self._save()

    def remove_mine(self, color):
        """Take a color out of Your colors; its shade row stays for tunnels that use it"""
        self.mine = [c for c in self.mine if c != color]
        self._save()

    def replace_mine(self, old, color):
        """Give an entry of Your colors a new base color, in the same place"""
        row = self.row_for(color)
        self._keep_row(row)
        middle = row[MIDDLE_TINT]
        self.mine = [middle if c == old else c for c in self.mine if c != middle or c == old]
        self._save()
        return middle

    def remember(self, color, row):
        """After a save: the exact color goes to Recent, the row's middle shade to Your colors"""
        color = normalize_hex(color)
        if not color:
            return
        if not row or color not in row:
            row = self.row_for(color)
        self._keep_row(row)
        self.recent = ([color] + [c for c in self.recent if c != color])[:self.MAX_RECENT]
        if not any(c in row for c in self.mine):
            self.mine = ([row[MIDDLE_TINT]] + self.mine)[:self.MAX_MINE]
        self._save()


# Theme presets: hues around the color wheel at 94% of full chroma, so no preset is a shade
# of another and the middle of a shade row is not overly loud. Presets closer than 0.049 in
# OKLab to another one were left out, which leaves 24 clearly different colors.
BASE_COLORS = ["#b45ef4", "#9869f4", "#657ef5", "#2f9ef6", "#2dadea", "#33c1d9",
               "#3ad5ca", "#3ce6a9", "#43ed84", "#6df745", "#b0ef3a", "#d8ea38",
               "#fcd03b", "#fab839", "#f8a335", "#fb8925", "#f96d23", "#f6573d",
               "#f93f55", "#f93275", "#f72b95", "#eb34b4", "#dd3fd0", "#cc4ae9"]


def tunnel_port(config):
    """Local port a tunnel listens on, or '' for remote tunnels"""
    if config.get('type') == 'remote':
        return ''
    forwards = config.get('forwards') or []
    if forwards:
        return str(forwards[0].get('local_port', ''))
    return str(config.get('local_port', ''))


def parse_ssh_argv(argv):
    """Split an ssh argv into forwards, port, user and host.

    Returns dict with keys D, L, R (lists of specs), port, user, host.
    """
    result = {'D': [], 'L': [], 'R': [], 'port': '', 'user': '', 'host': ''}
    positional = []
    i = 1 if argv and os.path.basename(argv[0]) == 'ssh' else 0
    while i < len(argv):
        arg = argv[i]
        if arg.startswith('-') and len(arg) > 1:
            flag = arg[1]
            if flag in SSH_OPTS_WITH_ARG:
                value = arg[2:] if len(arg) > 2 else (argv[i + 1] if i + 1 < len(argv) else '')
                i += 1 if len(arg) > 2 else 2
                if flag in 'DLR':
                    result[flag].append(value)
                elif flag == 'p':
                    result['port'] = value
                elif flag == 'l':
                    result['user'] = value
                continue
            i += 1
            continue
        positional.append(arg)
        i += 1
    if positional:
        dest = positional[0]
        if '@' in dest:
            result['user'], result['host'] = dest.rsplit('@', 1)
        else:
            result['host'] = dest
    return result


def start_tunnel_ids(argv):
    """Tunnel ids of --start-tunnels id,id (a restart switches these on again)"""
    if '--start-tunnels' in argv:
        index = argv.index('--start-tunnels')
        if index + 1 < len(argv):
            return [i for i in argv[index + 1].split(',') if i]
    return []


def spec_local_port(spec):
    """Local port of a -D/-L spec like '1080', 'localhost:1080' or '8080:host:80'"""
    parts = spec.split(':')
    if len(parts) in (1, 2):
        return parts[-1]
    if len(parts) >= 3:
        return parts[-3]
    return ''


def socks_probe(port):
    """True if a SOCKS5 server answers on 127.0.0.1:port"""
    try:
        with socket.create_connection(('127.0.0.1', int(port)), timeout=0.5) as sock:
            sock.settimeout(0.5)
            sock.sendall(b'\x05\x01\x00')
            return sock.recv(2) == b'\x05\x00'
    except (OSError, ValueError):
        return False


class PortScanner:
    """Lists local TCP listeners with owning process, cached for a second"""

    SS_LINE = re.compile(r'(\S+):(\d+)\s+\S+\s+users:\(\("([^"]+)",pid=(\d+)')
    MUX_RE = re.compile(r'^ssh: (\S*ssh_mux_(?:tunnel_)?(.+)_(\d+)_([^_\s]+)) \[mux\]')

    def __init__(self):
        self._cache = {}
        self._stamp = 0.0
        self._probed = {}  # (port, pid) -> answers SOCKS; probed once, not on every scan
        self._ssh_config = {}  # pid -> {'user', 'port'} from ssh -G, once per process
        self._openers = {}  # pid -> description of the process that started it
        # (port, pid) of outside tunnels this app closed: skipped while the process is still on its
        # way out, so a scan right after closing does not list it again
        self.stopped = set()

    def is_socks(self, port, pid):
        """socks_probe once per listening process: a probe is a connection into the tunnel"""
        key = (port, pid)
        if key not in self._probed:
            self._probed[key] = socks_probe(port)
        return self._probed[key]

    def listeners(self):
        """Return {port: {'pid': int, 'proc': str}}"""
        if time.monotonic() - self._stamp < 1.0:
            return self._cache
        found = {}
        try:
            out = subprocess.run(['ss', '-ltnpH'], capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            out = ''
        for line in out.splitlines():
            match = self.SS_LINE.search(line)
            if match:
                found.setdefault(match.group(2), {'pid': int(match.group(4)), 'proc': match.group(3)})
            else:
                # Socket owned by another user: port known, process not
                cols = line.split()
                if len(cols) >= 4 and ':' in cols[3]:
                    found.setdefault(cols[3].rsplit(':', 1)[1], {'pid': 0, 'proc': '?'})
        self._cache = found
        self._stamp = time.monotonic()
        # forget probes of processes that stopped listening
        for key in [k for k in self._probed if found.get(k[0], {}).get('pid') != k[1]]:
            del self._probed[key]
        self.stopped = {k for k in self.stopped if found.get(k[0], {}).get('pid') == k[1]}
        pids = {info['pid'] for info in found.values()}
        for cache in (self._ssh_config, self._openers):
            for pid in [p for p in cache if p not in pids]:
                del cache[pid]
        return found

    @staticmethod
    def cmdline(pid):
        try:
            with open(f'/proc/{pid}/cmdline', 'rb') as f:
                return [a.decode(errors='replace') for a in f.read().split(b'\0') if a]
        except OSError:
            return []

    def ssh_config(self, pid, argv):
        """User and port the ssh process connects with, as its options and ~/.ssh/config set them
        (ssh -G only reads the configuration, it does not connect); once per process"""
        if pid not in self._ssh_config:
            values = {}
            try:
                out = subprocess.run(['ssh', '-G'] + argv[1:], capture_output=True, text=True,
                                     timeout=3, stdin=subprocess.DEVNULL).stdout
                for line in out.splitlines():
                    key, _, value = line.partition(' ')
                    if key in ('user', 'port'):
                        values[key] = value.strip()
            except (OSError, subprocess.SubprocessError):
                pass
            self._ssh_config[pid] = values
        return self._ssh_config[pid]

    def opener(self, pid):
        """The program that started a process and its folder, like
        'python -m ipykernel_launcher in ~/notebooks', or '' when unknown"""
        if pid not in self._openers:
            text = ''
            try:
                with open(f'/proc/{pid}/stat') as f:
                    ppid = int(f.read().rsplit(')', 1)[1].split()[1])
                argv = self.cmdline(ppid)
                if argv and ppid > 1:
                    text = os.path.basename(argv[0])
                    if '-m' in argv[1:-1]:
                        text += f" -m {argv[argv.index('-m', 1) + 1]}"
                    try:
                        cwd = os.readlink(f'/proc/{ppid}/cwd')
                        home = str(Path.home())
                        if cwd.startswith(home + os.sep):
                            cwd = '~' + cwd[len(home):]
                        text += f" in {cwd}"
                    except OSError:
                        pass
            except (OSError, ValueError, IndexError):
                pass
            self._openers[pid] = text
        return self._openers[pid]

    def external_tunnels(self, own_pids):
        """Describe ssh-owned listening ports not started by this app"""
        tunnels = []
        for port, info in sorted(self.listeners().items(), key=lambda kv: int(kv[0])):
            if info['proc'] != 'ssh' or info['pid'] in own_pids or (port, info['pid']) in self.stopped:
                continue
            argv = self.cmdline(info['pid'])
            entry = {'port': port, 'pid': info['pid'], 'command': ' '.join(argv),
                     'type': '', 'user': '', 'host': '', 'ssh_port': '',
                     'remote_host': '', 'remote_port': '', 'control_path': ''}
            mux = self.MUX_RE.match(' '.join(argv))
            if mux:
                # Forward was added to a shared ControlMaster connection
                entry.update(control_path=mux.group(1), host=mux.group(2),
                             ssh_port=mux.group(3), user=mux.group(4))
                entry['type'] = 'dynamic' if self.is_socks(port, info['pid']) else 'local'
            else:
                parsed = parse_ssh_argv(argv)
                entry.update(user=parsed['user'], host=parsed['host'], ssh_port=parsed['port'])
                if parsed['host'] and not (parsed['user'] and parsed['port']):
                    # user and port from the ssh config, as the process got them
                    config = self.ssh_config(info['pid'], argv)
                    entry['user'] = entry['user'] or config.get('user', '')
                    if not entry['ssh_port'] and config.get('port', '22') != '22':
                        entry['ssh_port'] = config['port']
                for spec in parsed['D']:
                    if spec_local_port(spec) == port:
                        entry['type'] = 'dynamic'
                for spec in parsed['L']:
                    if spec_local_port(spec) == port:
                        parts = spec.split(':')
                        entry.update(type='local', remote_host=parts[-2], remote_port=parts[-1])
                if not entry['type']:
                    entry['type'] = 'dynamic' if self.is_socks(port, info['pid']) else 'local'
            tunnels.append(entry)
        return tunnels


class SSHTunnelManager:
    """Manages SSH tunnel processes, keyed by the tunnel's stable id"""

    def __init__(self):
        self.tunnels = {}  # tunnel_id -> process
        self.messages = {}  # tunnel_id -> last ssh error line
        self.wanted = set()  # tunnel ids the user switched on; down while wanted = Stopped
        self.scanner = PortScanner()
        self.sites = None  # TunnelRules, set when site tracking is on
        self.batch_mode = False  # ssh -o BatchMode=yes: fail instead of asking for a password

    def _read_stderr(self, tunnel_id, process):
        """Keep the last stderr line of a tunnel as its message; with site tracking, record the
        hosts ssh reports for its SOCKS connections"""
        for raw in iter(process.stderr.readline, b''):
            line = raw.decode(errors='replace').strip()
            if line.startswith('debug'):
                match = DYNAMIC_REQUEST.search(line)
                sites = self.sites
                if match and sites is not None:
                    sites.record(tunnel_id, match.group(1))
                continue
            if line and not SSH_INFO_LINE.match(line):
                self.messages[tunnel_id] = line
        code = process.wait()
        if self.tunnels.get(tunnel_id) is process and code not in (0, -signal.SIGTERM):
            if not self.messages.get(tunnel_id):
                self.messages[tunnel_id] = f"ssh exited with code {code}"

    def port_owner(self, port):
        """Describe who listens on a local port, or None"""
        info = self.scanner.listeners().get(str(port)) if port else None
        if not info:
            return None
        return info

    def start_tunnel(self, tunnel_id, config):
        """Start an SSH tunnel with the given configuration"""
        if tunnel_id in self.tunnels and self.tunnels[tunnel_id].poll() is None:
            return False, "Tunnel already running"
        self.wanted.add(tunnel_id)

        port = tunnel_port(config)
        owner = self.port_owner(port)
        if owner:
            who = f"{owner['proc']} (pid {owner['pid']})" if owner['pid'] else "another user"
            message = f"port {port} already in use by {who}"
            self.messages[tunnel_id] = message
            return False, message

        tunnel_type = config.get('type', 'local')
        ssh_host = config.get('ssh_host', '')
        ssh_user = config.get('ssh_user', '')
        ssh_port = str(config.get('ssh_port', '') or '').strip()

        # Own connection per tunnel: with a shared ControlMaster the forward lives in the
        # master and survives stopping this process.
        # Site tracking needs ssh's debug2 output, which names each host opened through -D
        log_level = 'DEBUG2' if self.sites is not None and tunnel_type == 'dynamic' else 'ERROR'
        cmd = ['ssh', '-N', '-o', 'ControlMaster=no', '-o', 'ControlPath=none',
               '-o', 'ExitOnForwardFailure=yes', '-o', f'LogLevel={log_level}']
        if self.batch_mode:
            cmd += ['-o', 'BatchMode=yes']

        if tunnel_type == 'local':
            # Local port forwarding: -L local_port:remote_host:remote_port
            # Support both single port forward and multiple port forwards
            forwards = config.get('forwards', [])
            if forwards:
                # Multiple port forwards
                for forward in forwards:
                    local_port = forward.get('local_port', '')
                    remote_host = forward.get('remote_host', '')
                    remote_port = forward.get('remote_port', '')
                    tunnel_spec = f"{local_port}:{remote_host}:{remote_port}"
                    cmd.extend(['-L', tunnel_spec])
            else:
                # Legacy single port forward (backward compatibility)
                local_port = config.get('local_port', '')
                remote_host = config.get('remote_host', '')
                remote_port = config.get('remote_port', '')
                tunnel_spec = f"{local_port}:{remote_host}:{remote_port}"
                cmd.extend(['-L', tunnel_spec])
        elif tunnel_type == 'remote':
            # Remote port forwarding: -R remote_port:remote_host:local_port
            # Support both single and multiple port forwards
            forwards = config.get('forwards', [])
            if forwards:
                # Multiple port forwards
                for forward in forwards:
                    remote_port = forward.get('remote_port', '')
                    remote_host = forward.get('remote_host', '')
                    local_port = forward.get('local_port', '')
                    tunnel_spec = f"{remote_port}:{remote_host}:{local_port}"
                    cmd.extend(['-R', tunnel_spec])
            else:
                # Legacy single port forward (backward compatibility)
                local_port = config.get('local_port', '')
                remote_host = config.get('remote_host', '')
                remote_port = config.get('remote_port', '')
                tunnel_spec = f"{remote_port}:{remote_host}:{local_port}"
                cmd.extend(['-R', tunnel_spec])
        else:  # dynamic
            # Dynamic port forwarding (SOCKS proxy): -D local_port
            local_port = config.get('local_port', '')
            cmd.extend(['-D', local_port])

        # Add SSH connection details; an empty port leaves it to ~/.ssh/config
        if ssh_port:
            cmd.extend(['-p', ssh_port])
        cmd.append(f"{ssh_user}@{ssh_host}" if ssh_user else ssh_host)

        try:
            process = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except Exception as e:
            self.messages[tunnel_id] = str(e)
            return False, str(e)
        self.tunnels[tunnel_id] = process
        self.messages[tunnel_id] = ''
        threading.Thread(target=self._read_stderr, args=(tunnel_id, process), daemon=True).start()
        return True, "Tunnel started successfully"

    def stop_tunnel(self, tunnel_id):
        """Stop a running SSH tunnel; the tunnel goes Offline"""
        self.wanted.discard(tunnel_id)
        self.messages[tunnel_id] = ''
        if tunnel_id in self.tunnels:
            process = self.tunnels[tunnel_id]
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
            del self.tunnels[tunnel_id]
            self.messages[tunnel_id] = ''
            return True, "Tunnel stopped"
        return False, "Tunnel not found"

    def is_running(self, tunnel_id):
        """Check if a tunnel is currently running"""
        if tunnel_id in self.tunnels:
            return self.tunnels[tunnel_id].poll() is None
        return False

    def own_pids(self):
        return {p.pid for p in self.tunnels.values() if p.poll() is None}

    def status(self, config):
        """Return (label, color, message) for a tunnel"""
        tunnel_id = config.get('id')
        port = tunnel_port(config)
        owner = self.port_owner(port)
        message = self.messages.get(tunnel_id, '')
        if self.is_running(tunnel_id):
            process = self.tunnels[tunnel_id]
            if not port or (owner and owner['pid'] == process.pid):
                return "Running", COLOR_GREEN, message
            return "Connecting", COLOR_YELLOW, message
        if owner and owner['proc'] == 'ssh':
            if not message:
                opener = self.scanner.opener(owner['pid'])
                message = f"opened outside the app{' by ' + opener if opener else ''} (ssh pid {owner['pid']})"
            return "External", COLOR_ORANGE, message
        if owner and not message:
            who = f"{owner['proc']} (pid {owner['pid']})" if owner['pid'] else "another user"
            message = f"port {port} in use by {who}"
        if tunnel_id in self.wanted:
            # Switched on, but the connection went down
            return "Stopped", COLOR_RED, message or "connection went down"
        return "Offline", COLOR_GREY, message

    def stop_external(self, config):
        """Close a tunnel port held by an ssh process outside this app"""
        port = tunnel_port(config)
        for entry in self.scanner.external_tunnels(self.own_pids()):
            if entry['port'] != port:
                continue
            if entry['control_path']:
                if entry['type'] != 'dynamic':
                    return False, (f"port {port} is a forward on a shared ssh connection to "
                                   f"{entry['host']}; close it with ssh -O cancel -L <spec>")
                result = subprocess.run(['ssh', '-S', entry['control_path'], '-O', 'cancel',
                                         '-D', port, entry['host']],
                                        capture_output=True, text=True, timeout=10)
                self.scanner._stamp = 0.0
                if result.returncode != 0:
                    return False, result.stderr.strip() or "ssh -O cancel failed"
                self.scanner.stopped.add((port, entry['pid']))
                return True, f"Closed port {port} on the shared ssh connection"
            try:
                os.kill(entry['pid'], signal.SIGTERM)
            except OSError as e:
                return False, str(e)
            self.scanner.stopped.add((port, entry['pid']))
            self.scanner._stamp = 0.0
            return True, f"Stopped ssh pid {entry['pid']}"
        return False, f"No external ssh process found on port {port}"

    def cleanup(self):
        """Stop all running tunnels"""
        for tunnel_id in list(self.tunnels.keys()):
            self.stop_tunnel(tunnel_id)


class ConfigManager:
    """Manages tunnel configuration persistence"""

    def __init__(self):
        self.config_dir = Path.home() / '.config' / APP_ID
        self.config_file = self.config_dir / 'tunnels.json'
        self.config_dir.mkdir(parents=True, exist_ok=True)
        # First run: take over the tunnels of Easy SSH Tunnel Manager
        legacy = Path.home() / '.config' / 'easy-ssh-tunnel' / 'tunnels.json'
        if not self.config_file.exists() and legacy.exists():
            shutil.copy(legacy, self.config_file)

    def load_tunnels(self):
        """Load saved tunnel configurations, giving each an id and a color"""
        tunnels = []
        if self.config_file.exists():
            try:
                with open(self.config_file, 'r') as f:
                    tunnels = json.load(f)
            except Exception as e:
                print(f"Error loading config: {e}")
                return []
        changed = False
        for index, config in enumerate(tunnels):
            if not config.get('id'):
                config['id'] = uuid.uuid4().hex
                changed = True
            if not normalize_hex(config.get('color')):
                config['color'] = TUNNEL_PALETTE[index % len(TUNNEL_PALETTE)]
                changed = True
        if changed:
            self.save_tunnels(tunnels)
        return tunnels

    def save_tunnels(self, tunnels):
        """Save tunnel configurations"""
        try:
            with open(self.config_file, 'w') as f:
                json.dump(tunnels, f, indent=2)
            return True
        except Exception as e:
            print(f"Error saving config: {e}")
            return False

    @staticmethod
    def new_tunnel_fields(existing):
        """id and next palette color for a tunnel being added"""
        return {'id': uuid.uuid4().hex,
                'color': TUNNEL_PALETTE[len(existing) % len(TUNNEL_PALETTE)]}


class SessionTunnels:
    """Tunnels first seen opened outside the app, kept until the login session ends: the file is
    in $XDG_RUNTIME_DIR, which is emptied at logout and reboot. Without it they live in memory only."""

    def __init__(self):
        runtime = os.environ.get('XDG_RUNTIME_DIR')
        self.path = Path(runtime) / APP_ID / 'session-tunnels.json' if runtime else None

    def load(self):
        try:
            with open(self.path) as f:
                tunnels = json.load(f)
        except (OSError, TypeError, ValueError):
            return []
        return [dict(t, external=True) for t in tunnels if isinstance(t, dict) and t.get('id')]

    def save(self, tunnels):
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix('.tmp')
            with open(tmp, 'w') as f:
                json.dump([{k: v for k, v in t.items() if k != 'external'} for t in tunnels], f, indent=2)
            os.replace(tmp, self.path)
        except OSError as e:
            print(f"Error saving session tunnels: {e}")


# Terminals and the arguments that make them run a command, in order of preference
# after $TERMINAL and the distribution's default (x-terminal-emulator, xdg-terminal-exec)
TERMINALS = [
    ('ptyxis', ['--']),            # Fedora 41+, Ubuntu 25.10+
    ('kgx', ['--']),               # GNOME Console
    ('gnome-terminal', ['--']),
    ('konsole', ['-e']),           # KDE
    ('xfce4-terminal', ['-x']),
    ('mate-terminal', ['-x']),
    ('lxterminal', ['-e']),
    ('qterminal', ['-e']),
    ('terminator', ['-x']),
    ('tilix', ['-e']),
    ('alacritty', ['-e']),
    ('kitty', []),
    ('wezterm', ['start', '--']),
    ('foot', []),
    ('xterm', ['-e']),
]
# Desktop -> terminals to try first
DESKTOP_TERMINALS = {
    'GNOME': ['ptyxis', 'kgx', 'gnome-terminal'],
    'KDE': ['konsole'],
    'XFCE': ['xfce4-terminal'],
    'MATE': ['mate-terminal'],
    'LXQT': ['qterminal'],
    'LXDE': ['lxterminal'],
}


MOUNT_ROOT = Path.home() / 'mnt'


def mount_point(config, as_user=None):
    """Local folder where the files of a tunnel's host get mounted; a mount as another user gets its own folder"""
    name = re.sub(r'[^A-Za-z0-9._-]+', '-', config.get('name') or config.get('ssh_host') or '').strip('-.')
    if as_user:
        name = f"{name or 'host'}-as-{re.sub(r'[^A-Za-z0-9._-]+', '-', as_user)}"
    return MOUNT_ROOT / (name or 'host')


# Where distributions put the sftp server; the first that exists runs as the other user
SFTP_SERVERS = ('/usr/libexec/openssh/sftp-server', '/usr/lib/openssh/sftp-server', '/usr/lib/ssh/sftp-server',
                '/usr/lib/sftp-server')


def sudo_sftp_command(as_user, with_password):
    """Remote command that runs the sftp server as another user through sudo.

    With with_password, sudo reads the password as the first line of stdin (-S, no prompt), so the app can send it
    through ssh; the sftp protocol follows on the same stdin. Without, sudo must not ask (-n).
    """
    find_server = ('for p in ' + ' '.join(SFTP_SERVERS) + '; do [ -x "$p" ] && exec "$p"; done; '
                   'echo "no sftp-server found" >&2; exit 127')
    auth = "-S -p ''" if with_password else '-n'
    return f"sudo {auth} -u {shlex.quote(as_user)} sh -c {shlex.quote(find_server)}"


def terminal_command():
    """Command prefix that runs a program in the default terminal"""
    env_terminal = os.environ.get('TERMINAL', '').strip()
    if env_terminal and shutil.which(env_terminal):
        known = dict(TERMINALS)
        return [env_terminal] + known.get(os.path.basename(env_terminal), ['-e'])
    if shutil.which('x-terminal-emulator'):
        return ['x-terminal-emulator', '-e']
    if shutil.which('xdg-terminal-exec'):
        return ['xdg-terminal-exec']
    known = dict(TERMINALS)
    preferred = []
    for desktop in os.environ.get('XDG_CURRENT_DESKTOP', '').upper().split(':'):
        preferred += DESKTOP_TERMINALS.get(desktop, [])
    for name in preferred + [name for name, _ in TERMINALS]:
        if shutil.which(name):
            return [name] + known[name]
    return ['xterm', '-e']


def desktop_notify(title, body):
    """Desktop notification through libnotify, or notify-send, or not at all"""
    if Notify is not None:
        try:
            if not Notify.is_initted():
                Notify.init(APP_NAME)
            Notify.Notification.new(title, body, "network-error").show()
            return
        except GLib.Error as e:
            print(f"Notification failed: {e}")
    if shutil.which('notify-send'):
        subprocess.Popen(['notify-send', '-a', APP_NAME, '-i', 'network-error', title, body],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class AppSettings:
    """Small app options in settings.json"""

    def __init__(self, config_dir):
        self.path = Path(config_dir) / 'settings.json'
        try:
            with open(self.path) as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        try:
            with open(self.path, 'w') as f:
                json.dump(self.data, f, indent=2)
        except OSError as e:
            print(f"Error saving settings: {e}")


class TunnelRules:
    """Auto switch rules per tunnel, learned from the hosts ssh reports.

    Each tunnel has a set of points: host names ('gitlab.example.com') or wildcard points
    ('*.example.com', meaning every host under example.com belongs to the tunnel). Rules are
    computed from all points of all tunnels plus the hosts opened without a tunnel (browser
    history, kept in memory only), see compute_rules().

    By default only the rules are stored (rules.json): after every change the points are
    replaced by the computed rules. With keep_hosts the host names are stored too (hosts.json),
    so single hosts can be deleted and rules can always be recomputed from the full data."""

    REFRESH_SECONDS = 1800

    def __init__(self, config_dir, keep_hosts=False):
        self.dir = Path(config_dir)
        self.lock = threading.Lock()
        self.dirty = False
        self.keep_hosts = keep_hosts
        self.direct = set()  # in memory only
        self.direct_loaded = 0.0
        self.rules = self._load('rules.json')
        stored_hosts = self._load('hosts.json') if keep_hosts else {}
        # Points: the stored hosts, plus the stored rules (wildcard points) where no hosts exist
        self.points = {t: set(ps) for t, ps in self.rules.items()}
        for t, hosts in stored_hosts.items():
            self.points[t] = set(hosts)
        if stored_hosts:
            with self.lock:
                self._recompute()

    def _load(self, name):
        try:
            with open(self.dir / name) as f:
                return {t: set(v) for t, v in json.load(f).get('tunnels', {}).items()}
        except (OSError, ValueError):
            return {}

    def _direct_hosts(self):
        """Browser history has no record of the proxy used, so it also holds every site visited
        through a tunnel. Only history hosts that no tunnel knows (as a point or under its rule)
        count as opened without a tunnel."""
        known = [p for ps in self.points.values() for p in ps if not p.startswith('~.')]
        return {d for d in self.direct if not any(_pattern_covers(p, d) for p in known)}

    def _recompute(self):
        """Caller holds the lock"""
        self.rules = compute_rules(self.points, self._direct_hosts())
        if not self.keep_hosts:
            # Rules only: keep nothing but the rules (and the area markers)
            self.points = {t: set(self.rules.get(t, ())) | {p for p in ps if p.startswith('~.')}
                           for t, ps in self.points.items()}
        self.dirty = True

    def record(self, tunnel_id, host):
        """Called from the ssh reader threads with a host opened through the tunnel"""
        host = host.strip().lower().rstrip('.')
        if not host:
            return
        with self.lock:
            own = self.points.setdefault(tunnel_id, set())
            if host in own or (not self.keep_hosts and any(_pattern_covers(p, host) for p in own)):
                return
            # The latest tunnel wins a host: other tunnels give up points that cover it. Without
            # saved hosts, a given-up wildcard leaves a marker ('~.domain'): the area belonged to
            # that tunnel, so no other tunnel gets a rule covering all of it
            for other, points in self.points.items():
                if other == tunnel_id:
                    continue
                lost = {p for p in points if not p.startswith('~.') and _pattern_covers(p, host)}
                points.difference_update(lost)
                if not self.keep_hosts:
                    points.update('~.' + p[2:] for p in lost if p.startswith('*.'))
            own.add(host)
            self._recompute()

    def set_direct(self, hosts):
        """New view of hosts opened without a tunnel; rules are recomputed around them"""
        with self.lock:
            self.direct = set(hosts)
            self.direct_loaded = time.monotonic()
            self._recompute()

    def needs_refresh(self):
        return time.monotonic() - self.direct_loaded > self.REFRESH_SECONDS

    def save_if_dirty(self):
        with self.lock:
            if not self.dirty:
                return
            rules = {t: sorted(r) for t, r in self.rules.items() if r}
            hosts = ({t: sorted(p) for t, p in self.points.items() if p}
                     if self.keep_hosts else None)
            self.dirty = False
        try:
            with open(self.dir / 'rules.json', 'w') as f:
                json.dump({'tunnels': rules}, f, indent=2)
            if hosts is not None:
                with open(self.dir / 'hosts.json', 'w') as f:
                    json.dump({'tunnels': hosts}, f, indent=2)
        except OSError as e:
            print(f"Error saving site data: {e}")

    def set_keep_hosts(self, keep):
        """Switch between storing rules only and storing the host names as well"""
        with self.lock:
            self.keep_hosts = keep
            if not keep:
                self.points = {t: set(r) for t, r in self.rules.items()}
                try:
                    (self.dir / 'hosts.json').unlink()
                except OSError:
                    pass
            self.dirty = True
        self.save_if_dirty()

    def hosts(self):
        """(tunnel_id, point) pairs of the stored site history"""
        with self.lock:
            return sorted((t, p) for t, ps in self.points.items() for p in ps
                          if not p.startswith('~.'))

    def add_hosts(self, hosts_by_tunnel):
        """Add many hosts at once (retroactive fill); returns how many were new"""
        added = 0
        with self.lock:
            for tunnel_id, hosts in hosts_by_tunnel.items():
                own = self.points.setdefault(tunnel_id, set())
                for host in hosts:
                    if host not in own:
                        own.add(host)
                        added += 1
            if added:
                self._recompute()
        self.save_if_dirty()
        return added

    def remove(self, tunnel_id, point):
        with self.lock:
            self.points.get(tunnel_id, set()).discard(point)
            self._recompute()
        self.save_if_dirty()

    def export_rules(self, tunnel_ids):
        """(pattern, tunnel_id) for the export: each tunnel's rules merged into glob patterns
        where that stays safe, most specific first"""
        with self.lock:
            direct = self._direct_hosts()
            rules = {t: set(r) for t, r in self.rules.items()}
            points = {t: set(p) for t, p in self.points.items()}
        pairs = []
        for tunnel_id in tunnel_ids:
            others = set(direct)
            for other, ps in points.items():
                if other == tunnel_id:
                    continue
                for p in ps:
                    others.update(_pattern_samples('*.' + p[2:]) if p.startswith(('*.', '~.'))
                                  else [p])
            for other, rs in rules.items():
                if other != tunnel_id:
                    for r in rs:
                        others.update(_pattern_samples(r))
            pairs += [(p, tunnel_id) for p in glob_merge(rules.get(tunnel_id, ()), others)]
        return sorted(pairs, key=lambda pt: ('*' in pt[0], -len(pt[0]), pt[0]))

    def ordered(self, tunnel_ids):
        """(pattern, tunnel_id) for the given tunnels; rules of different tunnels never overlap"""
        with self.lock:
            pairs = [(p, t) for t in tunnel_ids for p in self.rules.get(t, ())]
        return sorted(pairs, key=lambda pt: (pt[0].startswith('*.'), -pt[0].count('.'), pt[0]))

    def clear(self):
        with self.lock:
            self.rules, self.points = {}, {}
            self.dirty = True
        self.save_if_dirty()


DYNAMIC_REQUEST = re.compile(r'dynamic request: socks[45]a? host (\S+) port \d+')
# Informational ssh lines (printed at debug log levels) that are not errors
SSH_INFO_LINE = re.compile(r'^(Authenticated to |Transferred: |Bytes per second|OpenSSH_|'
                           r'Warning: Permanently added |Connection to \S+ closed)')


# Browser history databases: (browser, kind, path patterns under the home folder)
BROWSERS = [
    ("Brave", "chromium", [".config/BraveSoftware/Brave-Browser/*/History",
                           ".var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser/*/History",
                           "snap/brave/current/.config/BraveSoftware/Brave-Browser/*/History"]),
    ("Chrome", "chromium", [".config/google-chrome/*/History",
                            ".var/app/com.google.Chrome/config/google-chrome/*/History"]),
    ("Chromium", "chromium", [".config/chromium/*/History",
                              "snap/chromium/common/chromium/*/History",
                              ".var/app/org.chromium.Chromium/config/chromium/*/History"]),
    ("Edge", "chromium", [".config/microsoft-edge/*/History",
                          ".var/app/com.microsoft.Edge/config/microsoft-edge/*/History"]),
    ("Vivaldi", "chromium", [".config/vivaldi/*/History",
                             ".var/app/com.vivaldi.Vivaldi/config/vivaldi/*/History"]),
    ("Opera", "chromium", [".config/opera/History", ".config/opera/*/History"]),
    ("Firefox", "firefox", [".mozilla/firefox/*/places.sqlite",
                            "snap/firefox/common/.mozilla/firefox/*/places.sqlite",
                            ".var/app/org.mozilla.firefox/.mozilla/firefox/*/places.sqlite"]),
    ("LibreWolf", "firefox", [".librewolf/*/places.sqlite",
                              ".var/app/io.gitlab.librewolf-community/.librewolf/*/places.sqlite"]),
    ("Zen", "firefox", [".zen/*/places.sqlite", ".var/app/app.zen_browser.zen/.zen/*/places.sqlite"]),
    ("Waterfox", "firefox", [".waterfox/*/places.sqlite"]),
]


def _history_files(patterns):
    home = Path.home()
    return [f for pattern in patterns for f in glob.glob(str(home / pattern)) if os.access(f, os.R_OK)]


def detected_browsers():
    """Names of browsers with a readable history database on this computer"""
    return [name for name, _kind, patterns in BROWSERS if _history_files(patterns)]


def browser_history_hosts(excluded=()):
    """Host names in the local history of every detected browser except the excluded ones.
    Read from a temporary copy, only to keep wildcard rules away from sites opened without
    a tunnel; nothing from it is stored."""
    hosts = set()
    for name, kind, patterns in BROWSERS:
        if name in excluded:
            continue
        query = ("SELECT url FROM urls WHERE url LIKE 'http%'" if kind == "chromium"
                 else "SELECT url FROM moz_places WHERE url LIKE 'http%'")
        for path in _history_files(patterns):
            with tempfile.TemporaryDirectory() as tmp:
                copy = os.path.join(tmp, 'history.sqlite')
                try:
                    shutil.copy2(path, copy)
                    con = sqlite3.connect(f'file:{copy}?mode=ro', uri=True)
                    for (url,) in con.execute(query):
                        host = urllib.parse.urlsplit(url).hostname
                        if host:
                            hosts.add(host.lower().rstrip('.'))
                    con.close()
                except (OSError, sqlite3.Error, ValueError) as e:
                    print(f"Could not read {name} history {path}: {e}")
    return hosts


# --- Minimal read-only LevelDB reader (Chromium extension storage), from a temporary copy ---

def _varint(buf, pos):
    result = shift = 0
    while True:
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7f) << shift
        if byte < 0x80:
            return result, pos
        shift += 7


def _snappy_decompress(data):
    length, pos = _varint(data, 0)
    out = bytearray()
    while pos < len(data) and len(out) < length:
        tag = data[pos]
        pos += 1
        kind = tag & 3
        if kind == 0:  # literal
            size = tag >> 2
            if size >= 60:
                extra = size - 59
                size = int.from_bytes(data[pos:pos + extra], 'little')
                pos += extra
            size += 1
            out += data[pos:pos + size]
            pos += size
            continue
        if kind == 1:
            size = ((tag >> 2) & 7) + 4
            offset = ((tag >> 5) << 8) | data[pos]
            pos += 1
        elif kind == 2:
            size = (tag >> 2) + 1
            offset = int.from_bytes(data[pos:pos + 2], 'little')
            pos += 2
        else:
            size = (tag >> 2) + 1
            offset = int.from_bytes(data[pos:pos + 4], 'little')
            pos += 4
        for _ in range(size):
            out.append(out[-offset])
    return bytes(out)


def _leveldb_log(path):
    """(sequence, key, value or None for deletes) from a LevelDB log file"""
    with open(path, 'rb') as f:
        data = f.read()
    records, pending, pos, block = [], b'', 0, 32768
    while pos + 7 <= len(data):
        if block - pos % block < 7:
            pos += block - pos % block
            continue
        length, kind = struct.unpack_from('<HB', data, pos + 4)
        chunk = data[pos + 7:pos + 7 + length]
        pos += 7 + length
        if kind == 0 and length == 0:
            continue
        if kind == 1:
            records.append(chunk)
        elif kind == 2:
            pending = chunk
        elif kind == 3:
            pending += chunk
        elif kind == 4:
            records.append(pending + chunk)
            pending = b''
    entries = []
    for batch in records:
        if len(batch) < 12:
            continue
        sequence, count = struct.unpack_from('<QI', batch, 0)
        at = 12
        try:
            for i in range(count):
                kind = batch[at]
                at += 1
                size, at = _varint(batch, at)
                key = batch[at:at + size]
                at += size
                value = None
                if kind == 1:
                    size, at = _varint(batch, at)
                    value = batch[at:at + size]
                    at += size
                entries.append((sequence + i, key, value))
        except IndexError:
            pass
    return entries


def _leveldb_block(data, offset, size):
    contents, kind = data[offset:offset + size], data[offset + size]
    return _snappy_decompress(contents) if kind == 1 else contents


def _block_entries(block):
    restarts = struct.unpack_from('<I', block, len(block) - 4)[0]
    end, pos, key = len(block) - 4 - 4 * restarts, 0, b''
    while pos < end:
        shared, pos = _varint(block, pos)
        unshared, pos = _varint(block, pos)
        size, pos = _varint(block, pos)
        key = key[:shared] + block[pos:pos + unshared]
        pos += unshared
        yield key, block[pos:pos + size]
        pos += size


def _leveldb_table(path):
    """(sequence, key, value or None) from a LevelDB table file"""
    with open(path, 'rb') as f:
        data = f.read()
    footer = data[-48:]
    _, pos = _varint(footer, 0)
    _, pos = _varint(footer, pos)
    index_offset, pos = _varint(footer, pos)
    index_size, pos = _varint(footer, pos)
    entries = []
    for _, handle in _block_entries(_leveldb_block(data, index_offset, index_size)):
        offset, at = _varint(handle, 0)
        size, at = _varint(handle, at)
        for internal, value in _block_entries(_leveldb_block(data, offset, size)):
            tag = int.from_bytes(internal[-8:], 'little')
            entries.append((tag >> 8, internal[:-8], value if tag & 0xff == 1 else None))
    return entries


def read_leveldb(directory):
    """Latest value per key of a LevelDB database, read from a temporary copy"""
    latest = {}
    with tempfile.TemporaryDirectory() as tmp:
        for name in os.listdir(directory):
            if name.endswith(('.log', '.ldb', '.sst')):
                shutil.copy2(os.path.join(directory, name), tmp)
        for name in os.listdir(tmp):
            path = os.path.join(tmp, name)
            try:
                entries = _leveldb_log(path) if name.endswith('.log') else _leveldb_table(path)
            except (OSError, IndexError, struct.error, ValueError) as e:
                print(f"Could not read {name}: {e}")
                continue
            for sequence, key, value in entries:
                if key not in latest or sequence > latest[key][0]:
                    latest[key] = (sequence, value)
    return {k: v for k, (_, v) in latest.items() if v is not None}


# Chromium extension ids of ZeroOmega and its predecessor SwitchyOmega
OMEGA_EXTENSIONS = ("pfnededegaaopdmhkdmcofjmoldfiped", "padekgcemlokbadohgkifijomclgjgif")


def zeroomega_from_browsers(excluded=()):
    """[(browser, options)] for every Chromium browser profile with ZeroOmega/SwitchyOmega"""
    found = []
    for name, kind, patterns in BROWSERS:
        if kind != "chromium" or name in excluded:
            continue
        for history in _history_files(patterns):
            profile_dir = os.path.dirname(history)
            for ext in OMEGA_EXTENSIONS:
                storage = os.path.join(profile_dir, "Local Extension Settings", ext)
                if not os.path.isdir(storage):
                    continue
                options = {}
                for key, value in read_leveldb(storage).items():
                    try:
                        options[key.decode()] = json.loads(value.decode())
                    except (UnicodeDecodeError, ValueError):
                        continue
                if any(k.startswith('+') for k in options):
                    found.append((f"{name} ({os.path.basename(profile_dir)})", options))
    return found


def _omega_matches(condition, host):
    kind, pattern = condition.get('conditionType'), condition.get('pattern', '')
    if kind == 'HostWildcardCondition':
        if pattern.startswith('*.') and host == pattern[2:]:
            return True  # SwitchyOmega: '*.example.com' also matches example.com
        return fnmatch.fnmatchcase(host, pattern)
    if kind == 'HostRegexCondition':
        try:
            return re.search(pattern, host) is not None
        except re.error:
            return False
    if kind in ('UrlWildcardCondition', 'UrlRegexCondition'):
        url = f"https://{host}/"
        if kind == 'UrlWildcardCondition':
            return fnmatch.fnmatchcase(url, pattern)
        try:
            return re.search(pattern, url) is not None
        except re.error:
            return False
    return False


def omega_profile_for(options, host, profile_name, depth=0):
    """The fixed profile a host ends up on, following auto switch rules (first match wins)"""
    profile = options.get('+' + profile_name)
    if profile is None or depth > 8:
        return None
    if profile.get('profileType') != 'SwitchProfile':
        return profile
    for rule in profile.get('rules', []):
        if _omega_matches(rule.get('condition') or {}, host):
            return omega_profile_for(options, host, rule.get('profileName', ''), depth + 1)
    return omega_profile_for(options, host, profile.get('defaultProfileName', ''), depth + 1)


# Second-level labels that act as a public suffix under a country code (example.co.uk)
_SECOND_LEVEL = {'co', 'com', 'org', 'net', 'gov', 'ac', 'edu', 'ne', 'or', 'go'}


def _is_ip(host):
    try:
        ipaddress.ip_address(host.strip('[]'))
        return True
    except ValueError:
        return False


def registrable_domain(host):
    """example.com for a.b.example.com; example.co.uk for a.example.co.uk"""
    labels = host.split('.')
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL:
        return '.'.join(labels[-3:])
    return '.'.join(labels[-2:])


def _covers(suffix, host):
    return host == suffix or host.endswith('.' + suffix)


def _pattern_covers(pattern, host):
    if pattern.startswith('*.'):
        return _covers(pattern[2:], host)
    return pattern == host


def _overlaps(suffix, point):
    """Whether '*.suffix' would catch a host of this point, or the point's own wildcard
    would catch hosts under suffix. An area marker '~.domain' only rules out covering
    all of that domain."""
    if point.startswith('~.'):
        return _covers(suffix, point[2:])
    if point.startswith('*.'):
        base = point[2:]
        return _covers(suffix, base) or _covers(base, suffix)
    return _covers(suffix, point)


def compute_rules(points_by_tunnel, direct_hosts):
    """The shortest list of broadest rules per tunnel. Every point of a tunnel gets the broadest
    '*.suffix' (not above its registrable domain) that catches no host opened without a tunnel
    and nothing of another tunnel; covered rules are dropped. IP addresses get an exact rule.
    A point that is itself opened directly, or a wildcard point that now catches such a host,
    gets no rule."""
    result = {}
    for tunnel_id, points in points_by_tunnel.items():
        others = [q for t, ps in points_by_tunnel.items() if t != tunnel_id for q in ps]
        patterns = set()
        for point in points:
            if point.startswith('~.'):
                continue  # area marker: no rule of its own
            base = point[2:] if point.startswith('*.') else point
            if _is_ip(base):
                if base not in direct_hosts and not any(_overlaps(base, q) for q in others):
                    patterns.add(base)
                continue
            labels = base.split('.')
            floor = min(len(registrable_domain(base).split('.')), len(labels))
            for size in range(floor, len(labels) + 1):
                suffix = '.'.join(labels[-size:])
                if (not any(_covers(suffix, d) for d in direct_hosts)
                        and not any(_overlaps(suffix, q) for q in others)):
                    patterns.add('*.' + suffix)
                    break
        wild = sorted((p[2:] for p in patterns if p.startswith('*.')), key=len)
        kept = []
        for suffix in wild:
            if not any(_covers(k, suffix) for k in kept):
                kept.append(suffix)
        exact = {p for p in patterns if not p.startswith('*.')
                 and not any(_covers(k, p) for k in kept)}
        result[tunnel_id] = {'*.' + k for k in kept} | exact
    return result


def _existing_rule_covers(condition, pattern):
    """Whether an existing ZeroOmega rule already catches every host of a learned pattern
    ('*.suffix' or an exact host). Checked on the suffix itself and on a host below it."""
    samples = _pattern_samples(pattern) if '*' in pattern else [pattern]
    return all(_omega_matches(condition, sample) for sample in samples)


def _pattern_samples(pattern):
    """Hosts a pattern is meant to catch: the domain itself and a host below it, with every
    glob '*' filled in"""
    if pattern.startswith('*.') and '*' not in pattern[2:]:
        base = pattern[2:]
        return [base, 'x1.' + base]
    filled = pattern.lstrip('*').replace('*', 'x1')
    return [filled, 'x1.' + filled]


def _longest_common_substring(words):
    words = [w.replace('*', '') for w in words]
    first = min(words, key=len)
    for size in range(len(first), 0, -1):
        for start in range(len(first) - size + 1):
            part = first[start:start + size]
            if all(part in w for w in words):
                return part
    return ''


def _glob_labels(labels):
    """Candidate globs for differing labels, most specific first: shared start, shared end,
    shared middle (at least 3 characters), and '*'"""
    plain = [label.replace('*', '') for label in labels]
    candidates = []
    start = os.path.commonprefix(plain)
    end = os.path.commonprefix([w[::-1] for w in plain])[::-1]
    middle = _longest_common_substring(plain)
    if len(start) >= 3:
        candidates.append(start + '*')
    if len(end) >= 3:
        candidates.append('*' + end)
    if len(middle) >= 3 and middle not in (start, end):
        candidates.append('*' + middle + '*')
    candidates.append('*')
    return candidates


def _glob_merge_pair(a, b):
    """Patterns covering both a and b that keep the labels they share; empty if the label
    counts differ. They start with '*' (no dot), so the domain itself matches too."""
    la = a.lstrip('*').lstrip('.').split('.')
    lb = b.lstrip('*').lstrip('.').split('.')
    if len(la) != len(lb) or la == lb:
        return []
    options = [[x] if x == y else _glob_labels([x, y]) for x, y in zip(la, lb)]
    results = []
    for combo in itertools.product(*options):
        if combo[-1] == '*' and combo[-2] == '*':
            continue  # nothing left to anchor on
        results.append('*' + '.'.join(combo).lstrip('*'))
    return results[:64]


def glob_merge(patterns, other_samples):
    """Merge a tunnel's rules into fewer glob patterns, ZeroOmega style
    ('*poa-anpr*.antwerpen.be'), as long as each merged pattern still catches every host of the
    rules it replaces and none of other_samples (sites opened directly or by other tunnels)"""
    patterns = sorted(set(patterns))
    condition = {'conditionType': 'HostWildcardCondition'}

    def matches(pattern, host):
        return _omega_matches(dict(condition, pattern=pattern), host)

    while True:
        best = None
        wild = [p for p in patterns if not _is_ip(p)]
        for i, a in enumerate(wild):
            for b in wild[i + 1:]:
                for candidate in _glob_merge_pair(a, b):
                    if any(matches(candidate, h) for h in other_samples):
                        continue
                    covered = [p for p in patterns
                               if all(matches(candidate, h) for h in _pattern_samples(p))]
                    if a not in covered or b not in covered:
                        continue
                    # Most rules covered first, then the most literal text (least broad)
                    score = (len(covered), len(candidate.replace('*', '')))
                    if best is None or score > best[2]:
                        best = (candidate, covered, score)
        if best is None:
            return patterns
        patterns = sorted((set(patterns) - set(best[1])) | {best[0]})


def _revision():
    return format(int(time.time() * 1000), 'x')


def zeroomega_merge(options, tunnels, ordered_rules=None):
    """Add or update a SOCKS5 profile per dynamic tunnel in ZeroOmega options; with
    ordered_rules [(pattern, tunnel_id)], append auto switch rules that are not there yet.
    Existing rules and other options stay as they are. Returns (options, summary)."""
    options = dict(options or {})
    options.setdefault('schemaVersion', 2)
    summary = {'added': [], 'updated': [], 'rules': 0, 'skipped': []}
    profile_for = {}
    for tunnel in tunnels:
        if tunnel.get('type') != 'dynamic' or not str(tunnel.get('local_port', '')).isdigit():
            continue
        port = int(tunnel['local_port'])
        color = normalize_hex(tunnel.get('color')) or TUNNEL_PALETTE[0]
        match = None
        for key, profile in options.items():
            proxy = profile.get('fallbackProxy') if isinstance(profile, dict) else None
            if (key.startswith('+') and profile.get('profileType') == 'FixedProfile' and proxy
                    and proxy.get('host') in ('127.0.0.1', 'localhost', '::1')
                    and int(proxy.get('port', 0)) == port):
                match = profile
                break
        if match is not None:
            # Keep its name (auto switch rules refer to profiles by name) and its proxy settings;
            # only the color follows the tunnel
            if match.get('color') != color:
                match['color'] = color
                match['revision'] = _revision()
            profile_for[tunnel.get('id')] = match['name']
            summary['updated'].append(match['name'])
            continue
        name = tunnel.get('name') or f"tunnel {port}"
        while '+' + name in options:
            name += ' (tunnel)'
        options['+' + name] = {
            'profileType': 'FixedProfile', 'name': name, 'color': color,
            'fallbackProxy': {'scheme': 'socks5', 'host': '127.0.0.1', 'port': port},
            'bypassList': [{'conditionType': 'BypassCondition', 'pattern': p}
                           for p in ('127.0.0.1', '::1', 'localhost')],
            'revision': _revision(),
        }
        profile_for[tunnel.get('id')] = name
        summary['added'].append(name)

    if ordered_rules:
        switches = [p for k, p in options.items()
                    if k.startswith('+') and isinstance(p, dict) and p.get('profileType') == 'SwitchProfile']
        switch = next((p for p in switches if p.get('name') == 'auto switch'), switches[0] if switches else None)
        if switch is None:
            switch = {'profileType': 'SwitchProfile', 'name': 'auto switch', 'color': '#99dd99',
                      'defaultProfileName': 'direct', 'rules': [], 'revision': _revision()}
            options['+auto switch'] = switch
        existing_rules = list(switch.setdefault('rules', []))
        existing = {(r.get('condition') or {}).get('pattern') for r in existing_rules}
        for pattern, tunnel_id in ordered_rules:
            profile = profile_for.get(tunnel_id)
            if not profile or pattern in existing:
                continue
            # An existing rule that already catches these hosts comes first in ZeroOmega, so the
            # learned rule would never be reached: skip it, and report whether it agrees
            covering = next((r for r in existing_rules
                             if _existing_rule_covers(r.get('condition') or {}, pattern)), None)
            if covering is not None:
                summary['skipped'].append({
                    'pattern': pattern, 'profile': profile,
                    'existing': (covering.get('condition') or {}).get('pattern', ''),
                    'existing_profile': covering.get('profileName', ''),
                    'status': 'Covered' if covering.get('profileName') == profile else 'Conflict'})
                continue
            switch['rules'].append({'condition': {'conditionType': 'HostWildcardCondition',
                                                  'pattern': pattern},
                                    'profileName': profile})
            existing.add(pattern)
            summary['rules'] += 1
        if summary['rules']:
            switch['revision'] = _revision()
    return options, summary


def zeroomega_changes(before, after):
    """What an export changes compared to the backup: profiles and auto switch rules, each with
    a status 'New', 'Changed' or 'Unchanged' and a detail text"""
    profiles, rules = [], []
    for key, profile in after.items():
        if not key.startswith('+') or not isinstance(profile, dict):
            continue
        kind = profile.get('profileType')
        old = before.get(key)
        if kind == 'FixedProfile':
            proxy = profile.get('fallbackProxy') or {}
            detail = f"{proxy.get('scheme', '')} {proxy.get('host', '')}:{proxy.get('port', '')}"
            if old is None:
                status = 'New'
            else:
                changes = [f"{field} {old.get(field)} \u2192 {profile.get(field)}"
                           for field in ('color', 'fallbackProxy')
                           if old.get(field) != profile.get(field)]
                status = 'Changed' if changes else 'Unchanged'
                if changes:
                    detail += "  (" + "; ".join(changes) + ")"
            profiles.append((status, profile.get('color', ''), profile.get('name', key[1:]), detail))
        elif kind == 'SwitchProfile':
            old_rules = [(r.get('condition') or {}, r.get('profileName'))
                         for r in (old or {}).get('rules', [])]
            for rule in profile.get('rules', []):
                condition = rule.get('condition') or {}
                pair = (condition, rule.get('profileName'))
                status = 'Unchanged' if pair in old_rules else 'New'
                rules.append((status, condition.get('pattern', ''), rule.get('profileName', ''),
                              profile.get('name', key[1:])))
    order = {'New': 0, 'Changed': 1, 'Unchanged': 2}
    profiles.sort(key=lambda p: (order[p[0]], p[2].lower()))
    return profiles, rules


def copy_to_clipboard(text):
    """Put text on the system clipboard. On Wayland a GTK app's clipboard write from a dialog
    can be ignored, so wl-copy (Wayland) or xclip / xsel (X11) are used when available."""
    commands = []
    if os.environ.get('WAYLAND_DISPLAY') and shutil.which('wl-copy'):
        commands.append(['wl-copy'])
    if os.environ.get('DISPLAY'):
        if shutil.which('xclip'):
            commands.append(['xclip', '-selection', 'clipboard'])
        elif shutil.which('xsel'):
            commands.append(['xsel', '--clipboard', '--input'])
    for command in commands:
        try:
            subprocess.run(command, input=text.encode(), timeout=5, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except (OSError, subprocess.SubprocessError):
            continue
    clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    clipboard.set_text(text, -1)
    clipboard.store()
    return True


BADGE_RED = "#e01b24"
# Hue (0-1) the green tray icon is recolored to: orange when some started tunnels stopped,
# red when all of them did
ICON_HUES = {'yellow': 52 / 360, 'orange': 30 / 360, 'red': 0.0}


def _recolor(surface, hue):
    """Give every colored pixel of an ARGB32 surface a new hue, keeping lightness and saturation"""
    surface.flush()
    data = surface.get_data()
    for i in range(0, len(data), 4):
        b, g, r, a = data[i], data[i + 1], data[i + 2], data[i + 3]
        if not a:
            continue
        h, light, sat = colorsys.rgb_to_hls(r / a, g / a, b / a)
        # Orange and red need more saturation and light than the green to read as such
        r2, g2, b2 = colorsys.hls_to_rgb(hue, min(0.85, light * 1.12), min(1.0, sat * 1.7))
        data[i], data[i + 1], data[i + 2] = round(b2 * a), round(g2 * a), round(r2 * a)
    surface.mark_dirty()


def _left_margin(surface):
    """Fully transparent columns on the left of an ARGB32 surface"""
    surface.flush()
    width, height, stride = surface.get_width(), surface.get_height(), surface.get_stride()
    data = surface.get_data()
    for x in range(width):
        if any(data[y * stride + x * 4 + 3] > 20 for y in range(height)):
            return x
    return 0


def tray_icon_with_badge(base_png, out_dir, name, count=0, badge_color=BADGE_RED, scale=2,
                         hue=None):
    """Write <out_dir>/<name>.png: the base tray icon scaled up (crisp, whole pixels), recolored
    to hue if given, with a round badge holding count in the top-right corner; no badge for 0.
    Returns the icon name."""
    path = os.path.join(out_dir, name + '.png')
    if os.path.exists(path):
        return name
    base = cairo.ImageSurface.create_from_png(base_png)
    if hue is not None:
        copy = cairo.ImageSurface(cairo.FORMAT_ARGB32, base.get_width(), base.get_height())
        context = cairo.Context(copy)
        context.set_source_surface(base, 0, 0)
        context.paint()
        _recolor(copy, hue)
        base = copy
    size = base.get_width() * scale
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surface)
    cr.scale(scale, scale)
    # With a badge the icon moves into its empty left margin, so the badge can sit about half
    # over its right edge
    cr.set_source_surface(base, -_left_margin(base) if count else 0, 0)
    cr.get_source().set_filter(cairo.FILTER_NEAREST)
    cr.paint()
    if count:
        cr = cairo.Context(surface)
        # Large enough to stay legible when the tray shrinks the icon to 16-22 px
        radius = size * 0.33
        cx, cy = size - radius, radius
        rgba = Gdk.RGBA()
        rgba.parse(badge_color)
        cr.arc(cx, cy, radius, 0, 6.2832)
        cr.set_source_rgb(rgba.red, rgba.green, rgba.blue)
        cr.fill_preserve()
        cr.set_source_rgba(0, 0, 0, 0.45)
        cr.set_line_width(size * 0.04)
        cr.stroke()
        text = str(count) if count < 10 else "9+"
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(radius * (1.6 if len(text) == 1 else 1.15))
        extents = cr.text_extents(text)
        cr.move_to(cx - extents.width / 2 - extents.x_bearing,
                   cy - extents.height / 2 - extents.y_bearing)
        cr.set_source_rgb(1, 1, 1)
        cr.show_text(text)
    surface.write_to_png(path)
    return name


# Updates come from the master branch of this repository
UPDATE_REPO = "solidsalad/EasierSSHTunnelManager"
UPDATE_BRANCH = "master"
UPDATE_CHECK_SECONDS = 24 * 3600


def _download(url, timeout=15):
    request = urllib.request.Request(url, headers={'User-Agent': APP_ID})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def installed_script():
    return os.path.realpath(os.path.abspath(__file__))


def check_for_update():
    """Compare the installed script with the one on master. Returns a dict with 'available',
    the commit ('ref') and its 'date' / 'message' when GitHub's API answers. Files are fetched
    by commit, because the branch URLs are cached for up to 5 minutes after a push."""
    result = {'ref': UPDATE_BRANCH, 'date': '', 'message': ''}
    try:
        commit = json.loads(_download(
            f"https://api.github.com/repos/{UPDATE_REPO}/commits/{UPDATE_BRANCH}"))
        result['ref'] = commit['sha']
        result['date'] = commit['commit']['committer']['date'][:10]
        result['message'] = commit['commit']['message'].splitlines()[0]
    except (OSError, ValueError, KeyError):
        pass
    remote = _download(f"https://raw.githubusercontent.com/{UPDATE_REPO}/{result['ref']}/"
                       "easier_ssh_tunnel.py")
    with open(installed_script(), 'rb') as f:
        local = f.read()
    result['available'] = hashlib.sha256(remote).hexdigest() != hashlib.sha256(local).hexdigest()
    result['id'] = hashlib.sha256(remote).hexdigest()[:12]
    return result


def install_update(gui=True, ref=None):
    """Download master (or the given commit) and replace the installed script and icons,
    wherever they are installed.
    Uses pkexec (gui) or sudo when the install location is not writable. Returns (ok, message)."""
    script = installed_script()
    icon_dirs = [d for d in (os.path.join(os.path.dirname(script), 'icons'),
                             f"/usr/local/share/{APP_ID}/icons") if os.path.isdir(d)]
    with tempfile.TemporaryDirectory() as tmp:
        archive = os.path.join(tmp, 'master.tar.gz')
        try:
            with open(archive, 'wb') as f:
                path = ref if ref and ref != UPDATE_BRANCH else f"refs/heads/{UPDATE_BRANCH}"
                f.write(_download(f"https://codeload.github.com/{UPDATE_REPO}/tar.gz/{path}",
                                  timeout=60))
            with tarfile.open(archive) as tar:
                try:
                    tar.extractall(tmp, filter='data')
                except TypeError:
                    # Python without extraction filters: refuse paths outside the folder
                    root = os.path.realpath(tmp)
                    for member in tar.getmembers():
                        target = os.path.realpath(os.path.join(tmp, member.name))
                        if not target.startswith(root + os.sep) or member.issym() or member.islnk():
                            raise tarfile.TarError(f"unsafe path in archive: {member.name}")
                    tar.extractall(tmp)
        except (OSError, tarfile.TarError) as e:
            return False, f"Download failed: {e}"
        sources = [d for d in glob.glob(os.path.join(tmp, '*')) if os.path.isdir(d)]
        if not sources or not os.path.isfile(os.path.join(sources[0], 'easier_ssh_tunnel.py')):
            return False, "The download does not contain easier_ssh_tunnel.py"
        source = sources[0]
        try:
            compile(open(os.path.join(source, 'easier_ssh_tunnel.py')).read(), 'update', 'exec')
        except SyntaxError as e:
            return False, f"The new version does not compile, not installed: {e}"
        copies = [['install', '-m', '755', os.path.join(source, 'easier_ssh_tunnel.py'), script]]
        for icon_dir in icon_dirs:
            for icon in glob.glob(os.path.join(source, 'icons', '*.png')):
                copies.append(['install', '-m', '644', icon,
                               os.path.join(icon_dir, os.path.basename(icon))])
        writable = all(os.access(os.path.dirname(c[-1]), os.W_OK) for c in copies)
        if writable:
            commands = copies
        else:
            # One elevated shell for all copies, so the password is asked once
            elevate = ['pkexec'] if gui and shutil.which('pkexec') else ['sudo']
            commands = [elevate + ['sh', '-c', ' && '.join(shlex.join(c) for c in copies)]]
        for command in commands:
            result = subprocess.run(command, capture_output=True, text=True)
            if result.returncode != 0:
                return False, (result.stderr.strip() or "Installing the update failed")
    return True, f"Updated {script}"


def tray_available():
    """True when a StatusNotifier host (system tray) runs in this session"""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
                              'org.freedesktop.DBus', 'NameHasOwner',
                              GLib.Variant('(s)', ('org.kde.StatusNotifierWatcher',)),
                              GLib.VariantType('(b)'), Gio.DBusCallFlags.NONE, 2000, None)
        return reply.unpack()[0]
    except GLib.Error:
        return False


def mark_pixbuf(mark, hex_color, size=16):
    """Round swatch in hex_color with a white check ('check') or cross ('cross') for menus"""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    ctx = cairo.Context(surface)
    rgba = Gdk.RGBA()
    rgba.parse(hex_color)
    ctx.set_source_rgba(rgba.red, rgba.green, rgba.blue, 1.0)
    ctx.arc(size / 2, size / 2, size / 2 - 0.5, 0, 6.2832)
    ctx.fill()
    ctx.set_source_rgb(1, 1, 1)
    ctx.set_line_width(size * 0.14)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    if mark == 'check':
        ctx.move_to(size * 0.27, size * 0.53)
        ctx.line_to(size * 0.44, size * 0.70)
        ctx.line_to(size * 0.74, size * 0.33)
    else:
        for (x1, y1), (x2, y2) in (((0.32, 0.32), (0.68, 0.68)), ((0.68, 0.32), (0.32, 0.68))):
            ctx.move_to(size * x1, size * y1)
            ctx.line_to(size * x2, size * y2)
    ctx.stroke()
    return Gdk.pixbuf_get_from_surface(surface, 0, 0, size, size)


# Info icon shades (disc, "i") by (row selected, pointer on the icon)
INFO_ICON_SHADES = {(False, False): ("#2c323c", "#414a59"), (False, True): ("#38404f", "#545f71"),
                    (True, False): ("#414a59", "#545f71"), (True, True): ("#545f71", "#6a7790")}
_INFO_ICONS = {}


def info_icon_pixbuf(shade=(False, False), size=20):
    """Round "i" for the info column, in one of INFO_ICON_SHADES"""
    if shade in _INFO_ICONS:
        return _INFO_ICONS[shade]
    disc, mark = (Gdk.RGBA(), Gdk.RGBA())
    disc.parse(INFO_ICON_SHADES[shade][0])
    mark.parse(INFO_ICON_SHADES[shade][1])
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(disc.red, disc.green, disc.blue)
    ctx.arc(size / 2, size / 2, size / 2 - 0.5, 0, 6.2832)
    ctx.fill()
    ctx.set_source_rgb(mark.red, mark.green, mark.blue)
    ctx.arc(size / 2, size * 0.29, size * 0.075, 0, 6.2832)
    ctx.fill()
    ctx.set_line_width(size * 0.13)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.move_to(size / 2, size * 0.45)
    ctx.line_to(size / 2, size * 0.73)
    ctx.stroke()
    _INFO_ICONS[shade] = Gdk.pixbuf_get_from_surface(surface, 0, 0, size, size)
    return _INFO_ICONS[shade]


def process_start(pid):
    """Start time (epoch seconds) of a process, or None"""
    try:
        with open(f'/proc/{pid}/stat') as f:
            ticks = int(f.read().rsplit(')', 1)[1].split()[19])
        with open('/proc/stat') as f:
            boot = next(int(line.split()[1]) for line in f if line.startswith('btime'))
    except (OSError, ValueError, IndexError, StopIteration):
        return None
    return boot + ticks / os.sysconf('SC_CLK_TCK')


SS_USERS = re.compile(r'users:\(\("([^"]+)",pid=(\d+)')


def tunnel_usage(pid, port):
    """What runs through an ssh tunnel: {'started': epoch or None, 'clients': [(process, pid)],
    'sent': bytes or None, 'received': bytes or None}. Clients are the connections open to the
    local port now; the bytes are those of the ssh process's own connections (to the ssh server)
    since they opened, so they include ssh's encryption overhead."""
    usage = {'started': process_start(pid) if pid else None, 'clients': [], 'sent': None, 'received': None}
    if port:
        try:
            out = subprocess.run(['ss', '-tnpH', 'state', 'established',
                                  f'( dst 127.0.0.1:{port} or dst [::1]:{port} )'],
                                 capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            out = ''
        for line in out.splitlines():
            match = SS_USERS.search(line)
            usage['clients'].append((match.group(1), int(match.group(2))) if match else ('another user', 0))
    if pid:
        usage['sent'], usage['received'] = (ssh_traffic({pid: port}) or {}).get(pid, (None, None))
    return usage


def ssh_traffic(ports_by_pid):
    """{pid: (bytes sent, bytes received)} on the connections of these ssh processes since they
    opened, without the sockets clients opened to the tunnel port (pid -> port). One ss call,
    which only reads the kernel's socket table. None when ss fails."""
    try:
        out = subprocess.run(['ss', '-tinpH', 'state', 'established'],
                             capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    totals, current = {}, None
    for line in out.splitlines():
        if not line[:1].isspace():
            current = None
            match = SS_USERS.search(line)
            if match and int(match.group(2)) in ports_by_pid:
                pid = int(match.group(2))
                port, cols = ports_by_pid[pid], line.split()
                if not (port and len(cols) > 2 and cols[2].endswith(f':{port}')):
                    current = pid
            continue
        if current is not None:
            sent, received = totals.get(current, (0, 0))
            acked = re.search(r'\bbytes_acked:(\d+)', line)
            got = re.search(r'\bbytes_received:(\d+)', line)
            totals[current] = (sent + (int(acked.group(1)) if acked else 0),
                               received + (int(got.group(1)) if got else 0))
    return totals


class TrafficHistory:
    """Byte counters of ssh processes, sampled every 30 seconds, to tell the traffic of the
    last 10 minutes"""
    WINDOW = 600

    def __init__(self):
        self.samples = {}  # pid -> [(time, sent, received)], oldest first

    def record(self, totals, now=None):
        now = now or time.time()
        for pid, (sent, received) in totals.items():
            samples = self.samples.setdefault(pid, [])
            samples.append((now, sent, received))
            # keep one sample from before the window, the base for the full 10 minutes
            while len(samples) > 1 and samples[1][0] <= now - self.WINDOW:
                samples.pop(0)
        for pid in set(self.samples) - set(totals):
            del self.samples[pid]  # the process ended

    def recent(self, pid, sent, received, started=None, now=None):
        """(sent, received, seconds covered) over the last 10 minutes, or None without samples.
        Fewer seconds than WINDOW when the history is shorter (the app started recently)."""
        now = now or time.time()
        if started and now - started <= self.WINDOW:
            return sent, received, now - started  # opened within the window: all of it
        samples = self.samples.get(pid)
        if not samples:
            return None
        base = samples[0]
        for sample in samples:
            if sample[0] <= now - self.WINDOW:
                base = sample
        return max(0, sent - base[1]), max(0, received - base[2]), min(now - base[0], self.WINDOW)


def human_bytes(count):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if count < 1000 or unit == 'GB':
            return f"{count:.0f} {unit}" if unit == 'B' else f"{count:.1f} {unit}"
        count /= 1000


def human_duration(seconds):
    seconds = int(seconds)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days} d {hours} h"
    if hours:
        return f"{hours} h {minutes} min"
    if minutes:
        return f"{minutes} min {secs} s"
    return f"{secs} s"


def color_dot_pixbuf(hex_color, size=16):
    """Round color swatch for menus"""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    ctx = cairo.Context(surface)
    rgba = Gdk.RGBA()
    rgba.parse(normalize_hex(hex_color) or COLOR_DIM)
    ctx.set_source_rgba(rgba.red, rgba.green, rgba.blue, 1.0)
    ctx.arc(size / 2, size / 2, size / 2 - 1, 0, 6.2832)
    ctx.fill()
    return Gdk.pixbuf_get_from_surface(surface, 0, 0, size, size)


class SSHCommandParser:
    """Parses SSH commands and converts them to tunnel configurations"""

    @staticmethod
    def parse_ssh_command(command):
        """
        Parse an SSH command and extract tunnel configuration.
        Supports formats like:
        - ssh -L 8080:localhost:80 user@host
        - ssh -L 27017:mongodb-0:27017 -L 27018:mongodb-1:27017 user@host
        - ssh -R 9090:localhost:8080 -p 2222 user@host
        - ssh -D 1080 user@host
        """
        # Remove leading/trailing whitespace and normalize whitespace
        command = ' '.join(command.split())

        # Basic validation - must start with ssh
        if not command.startswith('ssh'):
            raise ValueError("Command must start with 'ssh'")

        # Initialize config with defaults
        config = {
            'type': 'local',
            'ssh_port': '22',
            'local_port': '',
            'remote_host': 'localhost',
            'remote_port': '',
            'ssh_user': '',
            'ssh_host': '',
            'name': '',
            'forwards': []
        }

        # Parse all -L (local forwarding) flags
        local_matches = re.findall(r'-L\s+(\d+):([^:\s]+):(\d+)', command)
        if local_matches:
            config['type'] = 'local'
            if len(local_matches) == 1:
                # Single forward - use legacy format for backward compatibility
                config['local_port'] = local_matches[0][0]
                config['remote_host'] = local_matches[0][1]
                config['remote_port'] = local_matches[0][2]
            else:
                # Multiple forwards - use new format
                config['forwards'] = []
                for match in local_matches:
                    config['forwards'].append({
                        'local_port': match[0],
                        'remote_host': match[1],
                        'remote_port': match[2]
                    })
                # Set first forward's local_port for display purposes
                config['local_port'] = local_matches[0][0]

        # Parse all -R (remote forwarding) flags
        remote_matches = re.findall(r'-R\s+(\d+):([^:\s]+):(\d+)', command)
        if remote_matches:
            config['type'] = 'remote'
            if len(remote_matches) == 1:
                # Single forward - use legacy format for backward compatibility
                config['remote_port'] = remote_matches[0][0]
                config['remote_host'] = remote_matches[0][1]
                config['local_port'] = remote_matches[0][2]
            else:
                # Multiple forwards - use new format
                config['forwards'] = []
                for match in remote_matches:
                    config['forwards'].append({
                        'remote_port': match[0],
                        'remote_host': match[1],
                        'local_port': match[2]
                    })
                # Set first forward's remote_port for display purposes
                config['remote_port'] = remote_matches[0][0]

        # Parse -D (dynamic forwarding)
        dynamic_match = re.search(r'-D\s+(\d+)', command)
        if dynamic_match:
            config['type'] = 'dynamic'
            config['local_port'] = dynamic_match.group(1)

        # Parse -p (SSH port)
        port_match = re.search(r'-p\s+(\d+)', command)
        if port_match:
            config['ssh_port'] = port_match.group(1)

        # Destination: [user@]host, the first non-option argument
        parsed = parse_ssh_argv(command.split())
        if not parsed['host']:
            raise ValueError("Could not find a host in command")
        config['ssh_user'] = parsed['user']
        config['ssh_host'] = parsed['host']
        if not port_match:
            # No -p: leave the port to ~/.ssh/config
            config['ssh_port'] = ''

        # Generate a default name
        if config['type'] == 'local':
            if config.get('forwards'):
                # Multiple forwards - show count in name
                config['name'] = f"{config['ssh_host']}_L{len(config['forwards'])}x"
            else:
                config['name'] = f"{config['ssh_host']}_L{config['local_port']}"
        elif config['type'] == 'remote':
            if config.get('forwards'):
                # Multiple forwards - show count in name
                config['name'] = f"{config['ssh_host']}_R{len(config['forwards'])}x"
            else:
                config['name'] = f"{config['ssh_host']}_R{config['remote_port']}"
        else:  # dynamic
            config['name'] = f"{config['ssh_host']}_D{config['local_port']}"

        return config

    @staticmethod
    def export_to_command(config):
        """
        Convert a tunnel configuration to an SSH command line.
        """
        tunnel_type = config.get('type', 'local')
        ssh_host = config.get('ssh_host', '')
        ssh_user = config.get('ssh_user', '')
        ssh_port = config.get('ssh_port', '22')

        # Build SSH command
        cmd = "ssh -N"

        if tunnel_type == 'local':
            forwards = config.get('forwards', [])
            if forwards:
                # Multiple port forwards
                for forward in forwards:
                    local_port = forward.get('local_port', '')
                    remote_host = forward.get('remote_host', 'localhost')
                    remote_port = forward.get('remote_port', '')
                    tunnel_spec = f"{local_port}:{remote_host}:{remote_port}"
                    cmd += f" -L {tunnel_spec}"
            else:
                # Legacy single port forward
                local_port = config.get('local_port', '')
                remote_host = config.get('remote_host', 'localhost')
                remote_port = config.get('remote_port', '')
                tunnel_spec = f"{local_port}:{remote_host}:{remote_port}"
                cmd += f" -L {tunnel_spec}"
        elif tunnel_type == 'remote':
            forwards = config.get('forwards', [])
            if forwards:
                # Multiple port forwards
                for forward in forwards:
                    remote_port = forward.get('remote_port', '')
                    remote_host = forward.get('remote_host', 'localhost')
                    local_port = forward.get('local_port', '')
                    tunnel_spec = f"{remote_port}:{remote_host}:{local_port}"
                    cmd += f" -R {tunnel_spec}"
            else:
                # Legacy single port forward
                local_port = config.get('local_port', '')
                remote_host = config.get('remote_host', 'localhost')
                remote_port = config.get('remote_port', '')
                tunnel_spec = f"{remote_port}:{remote_host}:{local_port}"
                cmd += f" -R {tunnel_spec}"
        else:  # dynamic
            local_port = config.get('local_port', '')
            cmd += f" -D {local_port}"

        # Add SSH connection details
        if ssh_port and ssh_port != '22':
            cmd += f" -p {ssh_port}"
        cmd += f" {ssh_user}@{ssh_host}" if ssh_user else f" {ssh_host}"

        return cmd


class CellRendererSwitch(Gtk.CellRenderer):
    """ON/OFF pill switch drawn in a TreeView cell"""

    __gsignals__ = {'toggled': (GObject.SignalFlags.RUN_LAST, None, (str,))}
    active = GObject.Property(type=bool, default=False)
    on_color = GObject.Property(type=str, default="#34c759")  # track color when ON

    WIDTH, HEIGHT = 58, 26

    def __init__(self):
        super().__init__()
        self.set_property('mode', Gtk.CellRendererMode.ACTIVATABLE)
        self.set_padding(6, 4)

    def do_get_preferred_width(self, widget):
        width = self.WIDTH + 2 * self.get_padding()[0]
        return width, width

    def do_get_preferred_height(self, widget):
        height = self.HEIGHT + 2 * self.get_padding()[1]
        return height, height

    def do_render(self, cr, widget, background_area, cell_area, flags):
        w, h = self.WIDTH, self.HEIGHT
        x = cell_area.x + (cell_area.width - w) / 2
        y = cell_area.y + (cell_area.height - h) / 2
        r = h / 2
        on = self.get_property('active')

        def rgb(hex_color):
            rgba = Gdk.RGBA()
            rgba.parse(hex_color)
            return rgba.red, rgba.green, rgba.blue

        # Track
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -1.5708, 1.5708)
        cr.arc(x + r, y + r, r, 1.5708, 4.7124)
        cr.close_path()
        cr.set_source_rgb(*rgb(self.get_property('on_color') if on else "#3d424d"))
        cr.fill()

        # Label
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(10)
        text = "ON" if on else "OFF"
        extents = cr.text_extents(text)
        text_x = x + 8 if on else x + w - 8 - extents.width
        cr.move_to(text_x - extents.x_bearing, y + h / 2 - extents.y_bearing - extents.height / 2)
        cr.set_source_rgb(*rgb("#ffffff" if on else "#a0a3ad"))
        cr.show_text(text)

        # Knob
        knob_x = x + w - r if on else x + r
        cr.arc(knob_x, y + r, r - 3, 0, 6.2832)
        cr.set_source_rgb(*rgb("#ececec"))
        cr.fill()

    def do_activate(self, event, widget, path, background_area, cell_area, flags):
        self.emit('toggled', path)
        return True


_POPUPS = []  # open popups, innermost last


def _close_top_popup(gesture, n_press, x, y):
    """A click on a window underneath an open popup closes the topmost popup (like Cancel).
    A click on the topmost popup itself is a normal click inside it. A popup with
    commit_on_outside_click (a live color editor) closes like OK instead, and a click on the
    window right under it also goes through, so one click on its Select both keeps and saves."""
    if not _POPUPS or gesture.get_widget() is _POPUPS[-1]:
        return
    top = _POPUPS[-1]
    commit = getattr(top, 'commit_on_outside_click', False)
    if not (commit and gesture.get_widget() is top.get_transient_for()):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
    # The click's time lets GNOME move focus to the popup underneath, not the clicked window
    clicked_at = Gtk.get_current_event_time()

    def focus_parent():
        if top not in _POPUPS and _POPUPS:
            _POPUPS[-1].present_with_time(clicked_at)
        return False

    def close():
        if commit:
            top.response(Gtk.ResponseType.OK)
        elif hasattr(top, 'request_close'):
            top.request_close()
        else:
            top.response(Gtk.ResponseType.CANCEL)
        GLib.timeout_add(60, focus_parent)
        return False
    GLib.idle_add(close)


def run_popup(dialog, owner):
    """Like dialog.run(), but not modal: a click on owner (or any window under the popup)
    closes it through request_close() or a Cancel response. Returns the response."""
    if not hasattr(owner, '_popup_click'):
        owner._popup_click = Gtk.GestureMultiPress.new(owner)
        owner._popup_click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        owner._popup_click.connect("pressed", _close_top_popup)
    dialog.set_modal(False)
    dialog.set_transient_for(owner)
    loop = GLib.MainLoop()
    result = [Gtk.ResponseType.NONE]

    def on_response(_dialog, response):
        result[0] = response
        if loop.is_running():
            loop.quit()

    def on_delete(*_args):
        on_response(dialog, Gtk.ResponseType.DELETE_EVENT)
        return True
    handlers = [dialog.connect("response", on_response), dialog.connect("delete-event", on_delete)]
    _POPUPS.append(dialog)
    try:
        dialog.show()
        dialog.present()
        loop.run()
    finally:
        _POPUPS.remove(dialog)
        for handler in handlers:
            dialog.disconnect(handler)
    return result[0]


class Swatch(Gtk.DrawingArea):
    """Clickable color circle or tile with a ring when selected"""

    def __init__(self, color, shape='circle', width=40, height=40, on_click=None,
                 on_double_click=None, plus=False):
        super().__init__()
        self.color, self.shape, self.plus = color, shape, plus
        self.selected = self.hover = False
        self.on_click, self.on_double_click = on_click, on_double_click
        self.badge_click = None  # set for Your colors: removes the color
        self.show_badge = self.show_pencil = False
        self.set_size_request(width, height)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK
                        | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("draw", self._draw)
        self.connect("button-press-event", self._pressed)
        self.connect("enter-notify-event", lambda *_: self._set_hover(True))
        self.connect("leave-notify-event", lambda *_: self._set_hover(False))
        self.connect("realize", lambda w: w.get_window().set_cursor(
            Gdk.Cursor.new_from_name(w.get_display(), "pointer")))
        if color and not plus:
            self.set_tooltip_text(color)

    def set_color(self, color):
        self.color = color
        self.set_tooltip_text(color)
        self.queue_draw()

    def set_selected(self, selected):
        if selected != self.selected:
            self.selected = selected
            self.queue_draw()

    def _set_hover(self, hover):
        self.hover = hover
        self.queue_draw()

    BADGE_CENTER, BADGE_RADIUS = 9.5, 8.5

    def set_marks(self, badge, pencil):
        if (badge, pencil) != (self.show_badge, self.show_pencil):
            self.show_badge, self.show_pencil = badge, pencil
            self.queue_draw()

    def _pressed(self, widget, event):
        if event.button != 1:
            return False
        if (self.show_badge and self.badge_click and event.type == Gdk.EventType.BUTTON_PRESS
                and math.hypot(event.x - self.BADGE_CENTER, event.y - self.BADGE_CENTER)
                <= self.BADGE_RADIUS + 2):
            self.badge_click(self.color)
            return True
        if event.type == Gdk.EventType._2BUTTON_PRESS and self.on_double_click:
            self.on_double_click(self.color)
        elif event.type == Gdk.EventType.BUTTON_PRESS and self.on_click:
            self.on_click(self.color)
        return True

    def _shape(self, cr, inset):
        width, height = self.get_allocated_width(), self.get_allocated_height()
        if self.shape == 'circle':
            radius = min(width, height) / 2 - inset
            cr.arc(width / 2, height / 2, radius, 0, 6.2832)
            return
        radius = 10
        x, y, w, h = inset, inset, width - 2 * inset, height - 2 * inset
        cr.new_sub_path()
        cr.arc(x + w - radius, y + radius, radius, -1.5708, 0)
        cr.arc(x + w - radius, y + h - radius, radius, 0, 1.5708)
        cr.arc(x + radius, y + h - radius, radius, 1.5708, 3.1416)
        cr.arc(x + radius, y + radius, radius, 3.1416, 4.7124)
        cr.close_path()

    def _draw(self, widget, cr):
        rgba = Gdk.RGBA()
        rgba.parse("#a3a6ad" if self.plus else (normalize_hex(self.color) or COLOR_DIM))
        # Circles leave a dark gap between fill and ring, tiles get a frame on the edge
        self._shape(cr, 6 if self.shape == 'circle' else 3)
        cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, 1)
        cr.fill()
        if self.plus:
            width, height = self.get_allocated_width(), self.get_allocated_height()
            cr.set_source_rgb(0.13, 0.13, 0.15)
            cr.set_line_width(2.5)
            arm = min(width, height) / 5
            cr.move_to(width / 2 - arm, height / 2)
            cr.line_to(width / 2 + arm, height / 2)
            cr.move_to(width / 2, height / 2 - arm)
            cr.line_to(width / 2, height / 2 + arm)
            cr.stroke()
        if self.show_pencil:
            # The theme's edit icon, centered, in a darker shade: click again to change the color
            width, height = self.get_allocated_width(), self.get_allocated_height()
            shade = Gdk.RGBA()
            shade.red, shade.green, shade.blue, shade.alpha = (
                rgba.red * 0.45, rgba.green * 0.45, rgba.blue * 0.45, 1.0)
            info = Gtk.IconTheme.get_default().lookup_icon("document-edit-symbolic", 18, 0)
            if info is not None:
                icon, _ = info.load_symbolic(shade, None, None, None)
                Gdk.cairo_set_source_pixbuf(cr, icon, (width - icon.get_width()) / 2,
                                            (height - icon.get_height()) / 2)
                cr.paint()
        if self.selected or self.hover:
            line = 3 if self.selected else 2
            self._shape(cr, line / 2)
            cr.set_source_rgba(1, 1, 1, 1 if self.selected else 0.35)
            cr.set_line_width(line)
            cr.stroke()
        if self.show_badge:
            # Grey minus badge in the top-left corner: removes the color
            cr.arc(self.BADGE_CENTER, self.BADGE_CENTER, self.BADGE_RADIUS, 0, 6.2832)
            cr.set_source_rgb(0.27, 0.28, 0.30)
            cr.fill()
            cr.set_source_rgb(0.85, 0.86, 0.88)
            cr.set_line_width(2)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.move_to(self.BADGE_CENTER - 4, self.BADGE_CENTER)
            cr.line_to(self.BADGE_CENTER + 4, self.BADGE_CENTER)
            cr.stroke()
        return True


class ColorPickerDialog(Gtk.Dialog):
    """Theme presets, your colors and recent colors on the left; shades of the pick on the right"""

    COLUMNS = 6

    def __init__(self, parent, color, row, memory):
        super().__init__(title="Pick a Color", transient_for=parent, modal=True, use_header_bar=True)
        self.get_style_context().add_class("color-picker")
        self.add_button("Cancel", Gtk.ResponseType.CANCEL)
        self.memory = memory
        # Your colors change for real only on Select (the big one; the editor's Select only
        # shows the color here and adds it to Recent): Cancel puts them back
        memory.hold()
        self._mine_before = list(memory.mine)
        self.color = normalize_hex(color) or BASE_COLORS[0]
        self.row = list(row) if row and self.color in row else memory.row_for(self.color)
        self.swatches = []

        content = self.get_content_area()
        content.set_border_width(22)
        # Grid: sections on the left; shades next to presets and your colors; the hex value
        # and Select next to the two rows of recent colors
        layout = Gtk.Grid(column_spacing=32, row_spacing=12)
        content.pack_start(layout, True, True, 0)

        layout.attach(self._title("THEME PRESETS"), 0, 0, 1, 1)
        layout.attach(self._grid(BASE_COLORS, keep_slot=True), 0, 1, 1, 1)
        # Removing colors only while "Edit" is on, so nothing goes by accident
        mine_header = Gtk.Box(spacing=10)
        mine_header.set_margin_top(12)
        mine_header.pack_start(self._title("YOUR COLORS"), False, False, 0)
        self.edit_toggle = Gtk.ToggleButton(label="\u2212 Edit")
        self.edit_toggle.set_relief(Gtk.ReliefStyle.NONE)
        self.edit_toggle.get_style_context().add_class("edit-toggle")
        self.edit_toggle.connect("toggled", self.on_edit_toggled)
        mine_header.pack_start(self.edit_toggle, False, False, 0)
        layout.attach(mine_header, 0, 2, 1, 1)
        self.mine_holder = Gtk.Box()
        layout.attach(self.mine_holder, 0, 3, 1, 1)
        recent_title = self._title("RECENT")
        recent_title.set_margin_top(12)
        layout.attach(recent_title, 0, 4, 1, 1)
        self.recent_holder = Gtk.Box()
        layout.attach(self.recent_holder, 0, 5, 1, 1)
        self._fill_recent()
        self._fill_mine()

        shades = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, homogeneous=True)
        layout.attach(shades, 1, 0, 1, 5)
        self.tiles = []
        for _ in range(SHADE_COUNT):
            tile = Swatch(None, shape='tile', width=168, height=40,
                          on_click=lambda c: self.choose(c, keep_row=True),
                          on_double_click=self._choose_and_close)
            shades.pack_start(tile, True, True, 0)
            self.tiles.append(tile)

        # Hex value of the selection, editable, and Select
        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        actions.set_valign(Gtk.Align.START)
        layout.attach(actions, 1, 5, 1, 1)
        self.hex_entry = Gtk.Entry()
        self.hex_entry.get_style_context().add_class("hex-entry")
        self.hex_entry.set_width_chars(9)
        self.hex_entry.set_alignment(0.5)
        self.hex_entry.connect("changed", self.on_hex_typed)
        self.hex_entry.connect("activate", lambda _e: self.response(Gtk.ResponseType.OK))
        actions.pack_start(self.hex_entry, False, False, 0)
        select = Gtk.Button(label="Select")
        select.get_style_context().add_class("suggested-action")
        select.get_style_context().add_class("select-button")
        select.connect("clicked", lambda _b: self.response(Gtk.ResponseType.OK))
        actions.pack_start(select, False, False, 0)
        self.choose(self.color, keep_row=True)
        # Focus Select once the window is shown, so a keypress does not overwrite the hex value
        self.connect("map", lambda *_: GLib.idle_add(self._focus_select, select))
        self.show_all()

    def _focus_select(self, select):
        select.grab_focus()
        self.hex_entry.set_position(-1)
        return False

    @staticmethod
    def _title(text):
        label = Gtk.Label(xalign=0)
        label.set_markup(f'<span size="11000" weight="600" letter_spacing="2200" '
                         f'foreground="#9da0a8">{text}</span>')
        return label

    def _grid(self, colors, plus=False, empty=None, keep_slot=False, mine=False):
        """Swatch grid. keep_slot: clicking switches to that color's shades but stays on the
        same tile (presets and your colors); otherwise the exact color is selected (recent)"""
        grid = Gtk.Grid(row_spacing=8, column_spacing=10)
        items = list(colors) + (['+'] if plus else [])
        for index, color in enumerate(items):
            if color == '+':
                swatch = Swatch(None, plus=True, width=46, height=46,
                                on_click=lambda _c: self.on_add_custom())
                swatch.set_tooltip_text("Add a custom color")
            else:
                if mine:
                    # Your colors: a click switches to it, a click on the selected one edits it,
                    # the minus badge removes it
                    swatch = Swatch(color, width=46, height=46,
                                    on_click=lambda _c, base=color: self.on_mine_clicked(base))
                    swatch.badge_click = lambda _c, base=color: self.on_mine_removed(base)
                elif keep_slot:
                    # Shows the shade of the selected tile, but switches by its base color
                    swatch = Swatch(color, width=46, height=46,
                                    on_click=lambda _c, base=color: self.choose(base, keep_slot=True),
                                    on_double_click=lambda _c: self.response(Gtk.ResponseType.OK))
                else:
                    swatch = Swatch(color, width=46, height=46, on_click=self.choose,
                                    on_double_click=self._choose_and_close)
                swatch.keep_slot = keep_slot or mine
                swatch.mine = mine
                swatch.base = color
                self.swatches.append(swatch)
            grid.attach(swatch, index % self.COLUMNS, index // self.COLUMNS, 1, 1)
        if not items and empty:
            label = Gtk.Label(label=empty, xalign=0)
            label.get_style_context().add_class("dim-label")
            grid.attach(label, 0, 0, self.COLUMNS, 1)
        return grid

    def _fill_recent(self):
        """The Recent grid; filled again when the editor adds a color while the picker is open"""
        for child in self.recent_holder.get_children():
            self.swatches = [s for s in self.swatches if s.get_parent() is not child]
            self.recent_holder.remove(child)
        recent = self._grid(self.memory.recent, empty="Colors you save on a tunnel show up here")
        # Room for two rows, also while there are fewer recent colors
        recent.set_size_request(-1, 2 * 46 + 8)
        self.recent_holder.pack_start(recent, False, False, 0)
        self.recent_holder.show_all()

    def _fill_mine(self):
        for child in self.mine_holder.get_children():
            self.swatches = [s for s in self.swatches if s.get_parent() is not child]
            self.mine_holder.remove(child)
        mine = self._grid(self.memory.mine, plus=True, mine=True)
        # Room for two rows: 11 colors and the + button
        mine.set_size_request(-1, 2 * 46 + 8)
        self.mine_holder.pack_start(mine, False, False, 0)
        self.mine_holder.show_all()

    def choose(self, color, keep_row=False, keep_slot=False):
        """Select a color; a color from outside the current shades brings its own shade row.
        With keep_slot the selection stays on the same tile of the new row."""
        color = normalize_hex(color)
        if not color:
            return
        slot = self.row.index(self.color) if self.color in self.row else MIDDLE_TINT
        if not (keep_row and color in self.row):
            self.row = self.memory.row_for(color)
        if keep_slot:
            color = self.row[slot]
        self.color = color
        for tile, shade in zip(self.tiles, self.row):
            tile.set_color(shade)
            tile.set_selected(shade == color)
        slot = self.row.index(color) if color in self.row else MIDDLE_TINT
        for swatch in self.swatches:
            if getattr(swatch, 'keep_slot', False):
                # Presets and your colors show their shade on the selected tile and stand for
                # their whole row
                swatch.set_color(self._row_of(swatch.base)[slot])
                swatch.set_selected(swatch.base in self.row)
                if getattr(swatch, 'mine', False):
                    editing = self.edit_toggle.get_active()
                    swatch.set_marks(badge=editing and not swatch.selected, pencil=swatch.selected)
            else:
                swatch.set_selected(swatch.color == color)
        if normalize_hex(self.hex_entry.get_text()) != color:
            self.hex_entry.set_text(color)
            self.hex_entry.select_region(-1, -1)

    def on_hex_typed(self, entry):
        color = normalize_hex(entry.get_text())
        entry.get_style_context().remove_class("error")
        if not color:
            entry.get_style_context().add_class("error")
        elif color != self.color:
            self.choose(color, keep_row=True)

    def _row_of(self, base):
        cache = self.__dict__.setdefault('_row_cache', {})
        if base not in cache:
            cache[base] = self.memory.row_for(base)
        return cache[base]

    def _choose_and_close(self, color):
        self.choose(color, keep_row=True)
        self.response(Gtk.ResponseType.OK)

    def on_edit_toggled(self, button):
        button.set_label("Done" if button.get_active() else "\u2212 Edit")
        self.choose(self.color, keep_row=True)

    def on_mine_clicked(self, base):
        if base in self.row:
            self.on_edit_mine(base)
        else:
            self.choose(base, keep_slot=True)

    def on_mine_removed(self, base):
        self.memory.remove_mine(base)
        self._fill_mine()
        self.choose(self.color, keep_row=True)

    def _ask_color(self, title, start):
        """GTK's color editor, previewed live in this picker; returns the picked hex or None.
        Cancel puts back the color from before; a click outside keeps the new one."""
        before = (self.color, list(self.row))
        chooser = Gtk.ColorChooserDialog(title=title, transient_for=self)
        chooser.set_use_alpha(False)
        chooser.set_property("show-editor", True)
        chooser.commit_on_outside_click = True
        rgba = Gdk.RGBA()
        rgba.parse(start)
        chooser.set_rgba(rgba)

        def as_hex(value):
            return "#{:02x}{:02x}{:02x}".format(
                round(value.red * 255), round(value.green * 255), round(value.blue * 255))
        widget = self._find_child(chooser, Gtk.ColorChooserWidget)
        if widget is not None:
            widget.connect("notify::rgba", lambda w, _p: self.choose(as_hex(w.get_rgba())))
        picked = None
        if run_popup(chooser, self) == Gtk.ResponseType.OK:
            picked = as_hex(chooser.get_rgba())
            self.memory.add_recent(picked)
            self._fill_recent()
        else:
            self.row = before[1]
            self.choose(before[0], keep_row=True)
        chooser.destroy()
        return picked

    def finish(self, selected):
        """Select: save Your colors as they are now. Otherwise: back as before the picker opened
        (the colors picked in the editor stay in Recent)"""
        if not selected:
            self.memory.restore_mine(self._mine_before)
        self.memory.release()

    @classmethod
    def _find_child(cls, widget, kind):
        if isinstance(widget, kind):
            return widget
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                found = cls._find_child(child, kind)
                if found is not None:
                    return found
        return None

    def on_edit_mine(self, base):
        """Change the base of an entry in Your colors, keeping its place"""
        color = self._ask_color("Change Color", base)
        if not color:
            return
        self.memory.replace_mine(base, color)
        self.__dict__.pop('_row_cache', None)
        self._fill_mine()
        self.choose(color)

    def on_add_custom(self):
        """GTK's color editor for a custom color, added to Your colors"""
        color = self._ask_color("Custom Color", self.color)
        if color:
            self.memory.add_mine(color)
            self._fill_mine()
            self.choose(color)

    def result(self):
        return self.color, list(self.row)


class TunnelDialog(Gtk.Dialog):
    """Dialog for adding/editing SSH tunnel configurations"""

    def __init__(self, parent, tunnel_data=None, color_memory=None, tint_row_hint=None, look_only=False):
        # look_only: Edit look for a tunnel opened outside the app; only name and color change
        self.look_only = look_only
        super().__init__(title="Edit look" if look_only else "SSH Tunnel Configuration", parent=parent)
        self.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OK, Gtk.ResponseType.OK
        )

        self.set_default_size(400, 400)
        box = self.get_content_area()
        box.set_spacing(6)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        # Tunnel name
        box.pack_start(Gtk.Label(label="Tunnel Name:", xalign=0), False, False, 0)
        self.name_entry = Gtk.Entry()
        box.pack_start(self.name_entry, False, False, 0)

        # Tunnel color: a tile that opens the color picker, and the hex value
        box.pack_start(Gtk.Label(label="Color:", xalign=0), False, False, 6)
        color_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.color_memory = color_memory or ColorMemory(Path.home() / '.config' / APP_ID)
        self.tint_row = list(tint_row_hint or [])
        self._tint_row_hint = list(self.tint_row)
        self.color_swatch = Swatch(TUNNEL_PALETTE[0], shape='tile', width=64, height=38,
                                   on_click=lambda _c: self.open_color_picker())
        self.color_swatch.set_tooltip_text("Pick a color")
        color_box.pack_start(self.color_swatch, False, False, 0)
        self.color_entry = Gtk.Entry()
        self.color_entry.set_placeholder_text("#7eb26d")
        self.color_entry.set_width_chars(10)
        self.color_entry.connect("changed", self.on_color_typed)
        color_box.pack_start(self.color_entry, False, False, 0)
        box.pack_start(color_box, False, False, 0)
        self.set_color(TUNNEL_PALETTE[0])

        # Tunnel type
        box.pack_start(Gtk.Label(label="Tunnel Type:", xalign=0), False, False, 6)
        self.type_combo = Gtk.ComboBoxText()
        self.type_combo.append("local", "Local (-L) - Forward local port to remote")
        self.type_combo.append("remote", "Remote (-R) - Forward remote port to local")
        self.type_combo.append("dynamic", "Dynamic (-D) - SOCKS proxy")
        self.type_combo.set_active(0)
        self.type_combo.connect("changed", self.on_type_changed)
        box.pack_start(self.type_combo, False, False, 0)

        # SSH connection details
        box.pack_start(Gtk.Label(label="SSH Connection:", xalign=0), False, False, 6)

        ssh_grid = Gtk.Grid()
        ssh_grid.set_column_spacing(6)
        ssh_grid.set_row_spacing(6)

        ssh_grid.attach(Gtk.Label(label="User:", xalign=0), 0, 0, 1, 1)
        self.ssh_user_entry = Gtk.Entry()
        self.ssh_user_entry.set_placeholder_text("from ~/.ssh/config")
        ssh_grid.attach(self.ssh_user_entry, 1, 0, 1, 1)

        ssh_grid.attach(Gtk.Label(label="Host:", xalign=0), 0, 1, 1, 1)
        self.ssh_host_entry = Gtk.Entry()
        self.ssh_host_entry.set_placeholder_text("example.com")
        ssh_grid.attach(self.ssh_host_entry, 1, 1, 1, 1)

        ssh_grid.attach(Gtk.Label(label="Port:", xalign=0), 0, 2, 1, 1)
        self.ssh_port_entry = Gtk.Entry()
        self.ssh_port_entry.set_placeholder_text("from ~/.ssh/config")
        ssh_grid.attach(self.ssh_port_entry, 1, 2, 1, 1)

        box.pack_start(ssh_grid, False, False, 0)

        # Tunnel details
        box.pack_start(Gtk.Label(label="Tunnel Details:", xalign=0), False, False, 6)

        self.tunnel_grid = Gtk.Grid()
        self.tunnel_grid.set_column_spacing(6)
        self.tunnel_grid.set_row_spacing(6)

        self.local_port_label = Gtk.Label(label="Local Port:", xalign=0)
        self.tunnel_grid.attach(self.local_port_label, 0, 0, 1, 1)
        self.local_port_entry = Gtk.Entry()
        self.local_port_entry.set_placeholder_text("8080")
        self.tunnel_grid.attach(self.local_port_entry, 1, 0, 1, 1)

        self.remote_host_label = Gtk.Label(label="Remote Host:", xalign=0)
        self.tunnel_grid.attach(self.remote_host_label, 0, 1, 1, 1)
        self.remote_host_entry = Gtk.Entry()
        self.remote_host_entry.set_placeholder_text("localhost")
        self.tunnel_grid.attach(self.remote_host_entry, 1, 1, 1, 1)

        self.remote_port_label = Gtk.Label(label="Remote Port:", xalign=0)
        self.tunnel_grid.attach(self.remote_port_label, 0, 2, 1, 1)
        self.remote_port_entry = Gtk.Entry()
        self.remote_port_entry.set_placeholder_text("80")
        self.tunnel_grid.attach(self.remote_port_entry, 1, 2, 1, 1)

        box.pack_start(self.tunnel_grid, False, False, 0)

        # Let the fields use the dialog width so long host names stay readable
        for entry in (self.ssh_user_entry, self.ssh_host_entry, self.ssh_port_entry,
                      self.local_port_entry, self.remote_host_entry, self.remote_port_entry):
            entry.set_hexpand(True)

        # Multi-forward info label (shown when editing tunnels with multiple forwards)
        self.multi_forward_label = Gtk.Label()
        self.multi_forward_label.set_markup("<b>Note:</b> This tunnel has multiple port forwards.\nTo edit them, delete this tunnel and re-import the SSH command.")
        self.multi_forward_label.set_xalign(0)
        self.multi_forward_label.set_line_wrap(True)
        self.multi_forward_label.set_no_show_all(True)
        box.pack_start(self.multi_forward_label, False, False, 6)

        # Load existing data if editing
        self.tunnel_data = tunnel_data
        if tunnel_data:
            self.load_data(tunnel_data)

        if look_only:
            for entry in (self.ssh_user_entry, self.ssh_host_entry, self.ssh_port_entry,
                          self.local_port_entry, self.remote_host_entry, self.remote_port_entry):
                entry.set_editable(False)
                entry.set_can_focus(False)
                entry.get_style_context().add_class("dim-label")
            self.type_combo.set_sensitive(False)
            note = Gtk.Label(xalign=0, wrap=True, max_width_chars=50)
            note.set_markup('<span size="small">Only the name and color change here: the connection '
                            'is the one the ssh process outside the app opened. Add saves it as '
                            'a tunnel you can edit fully.</span>')
            note.get_style_context().add_class("dim-label")
            box.pack_start(note, False, False, 8)

        self.show_all()
        # After show_all, which would show the fields this tunnel type does not use again
        self.on_type_changed(self.type_combo)

    def on_type_changed(self, combo):
        """Update UI based on selected tunnel type"""
        tunnel_type = combo.get_active_id()

        if tunnel_type == "local":
            self.local_port_label.set_text("Local Port:")
            self.local_port_entry.set_placeholder_text("8080")
            self.remote_host_label.show()
            self.remote_host_entry.show()
            self.remote_port_label.set_text("Remote Port:")
            self.remote_port_entry.set_placeholder_text("80")
            self.remote_port_label.show()
            self.remote_port_entry.show()
        elif tunnel_type == "remote":
            self.local_port_label.set_text("Local Port:")
            self.local_port_entry.set_placeholder_text("8080")
            self.remote_host_label.show()
            self.remote_host_entry.show()
            self.remote_port_label.set_text("Remote Port:")
            self.remote_port_entry.set_placeholder_text("9090")
            self.remote_port_label.show()
            self.remote_port_entry.show()
        else:  # dynamic
            self.local_port_label.set_text("SOCKS Port:")
            self.local_port_entry.set_placeholder_text("1080")
            self.remote_host_label.hide()
            self.remote_host_entry.hide()
            self.remote_port_label.hide()
            self.remote_port_entry.hide()

    def set_color(self, hex_color):
        self.color_entry.set_text(hex_color)
        self.on_color_typed(self.color_entry)

    def on_color_typed(self, entry):
        hex_color = normalize_hex(entry.get_text())
        entry.get_style_context().remove_class("error")
        if not hex_color:
            entry.get_style_context().add_class("error")
            return
        self.color_swatch.set_color(hex_color)
        self.color_swatch.set_tooltip_text("Pick a color")
        if hex_color not in self.tint_row:
            if hex_color in self._tint_row_hint:
                self.tint_row = list(self._tint_row_hint)
            else:
                self.tint_row = self.color_memory.row_for(hex_color)

    def open_color_picker(self):
        current = normalize_hex(self.color_entry.get_text()) or TUNNEL_PALETTE[0]
        picker = ColorPickerDialog(self, current, self.tint_row, self.color_memory)
        # A click on this dialog (outside the picker) closes the picker
        response = run_popup(picker, self)
        if response == Gtk.ResponseType.OK:
            color, row = picker.result()
            self.tint_row = row
            self._tint_row_hint = list(row)
            self.set_color(color)
        picker.finish(response == Gtk.ResponseType.OK)
        picker.destroy()

    def load_data(self, data):
        """Load tunnel data into the form"""
        self.name_entry.set_text(data.get('name', ''))
        self.set_color(normalize_hex(data.get('color')) or TUNNEL_PALETTE[0])
        self.type_combo.set_active_id(data.get('type', 'local'))
        self.ssh_user_entry.set_text(data.get('ssh_user', ''))
        self.ssh_host_entry.set_text(data.get('ssh_host', ''))
        self.ssh_port_entry.set_text(data.get('ssh_port', '22'))
        self.local_port_entry.set_text(data.get('local_port', ''))
        self.remote_host_entry.set_text(data.get('remote_host', ''))
        self.remote_port_entry.set_text(data.get('remote_port', ''))

        # Check if this has multiple forwards
        forwards = data.get('forwards', [])
        if forwards and len(forwards) > 0:
            # Show the multi-forward info label
            self.multi_forward_label.show()
            # Make fields read-only to prevent confusion
            self.local_port_entry.set_editable(False)
            self.remote_host_entry.set_editable(False)
            self.remote_port_entry.set_editable(False)

    def missing_fields(self):
        """Labels of required fields that are empty"""
        data = self.get_data()
        if self.look_only:
            return [] if data['name'] else ["Tunnel Name"]
        missing = []
        if not data['name']:
            missing.append("Tunnel Name")
        if not data['ssh_host']:
            missing.append("Host")
        if not data.get('forwards'):
            port_label = "SOCKS Port" if data['type'] == 'dynamic' else "Local Port"
            if not data['local_port']:
                missing.append(port_label)
            if data['type'] in ('local', 'remote'):
                if not data['remote_host']:
                    missing.append("Remote Host")
                if not data['remote_port']:
                    missing.append("Remote Port")
        return missing

    def _confirm_discard(self):
        """True when there is nothing to lose, or the user agrees to discard the changes"""
        if self.get_data() == self._initial_data:
            return True
        ask = Gtk.MessageDialog(parent=self, flags=0, message_type=Gtk.MessageType.QUESTION,
                                buttons=Gtk.ButtonsType.NONE, text="Discard your changes?")
        ask.format_secondary_text("The changes to this tunnel have not been saved.")
        ask.add_buttons("Keep editing", Gtk.ResponseType.CANCEL,
                        "Discard", Gtk.ResponseType.OK)
        ask.set_default_response(Gtk.ResponseType.CANCEL)
        discard = ask.run() == Gtk.ResponseType.OK
        ask.destroy()
        return discard

    def request_close(self):
        """Close like Cancel, e.g. after a click outside the dialog"""
        self.response(Gtk.ResponseType.CANCEL)
        return False

    def run_until_valid(self):
        """Run the dialog; on OK with missing fields, warn and keep the dialog open; on Cancel,
        Escape, closing or a click outside, ask before discarding changes"""
        self._initial_data = self.get_data()
        while True:
            response = run_popup(self, self.get_transient_for())
            if response != Gtk.ResponseType.OK:
                if self._confirm_discard():
                    return response
                continue
            missing = self.missing_fields()
            if not missing:
                return response
            warning = Gtk.MessageDialog(
                parent=self, flags=0, message_type=Gtk.MessageType.WARNING,
                buttons=Gtk.ButtonsType.OK, text="Some required fields are empty")
            warning.format_secondary_text("Fill in: " + ", ".join(missing))
            warning.run()
            warning.destroy()

    def get_data(self):
        """Get tunnel data from the form"""
        data = {
            'name': self.name_entry.get_text(),
            'type': self.type_combo.get_active_id(),
            'ssh_user': self.ssh_user_entry.get_text(),
            'ssh_host': self.ssh_host_entry.get_text(),
            'ssh_port': self.ssh_port_entry.get_text(),
            'local_port': self.local_port_entry.get_text(),
            'remote_host': self.remote_host_entry.get_text(),
            'remote_port': self.remote_port_entry.get_text(),
            'color': normalize_hex(self.color_entry.get_text()) or TUNNEL_PALETTE[0],
        }
        for key in ('name', 'ssh_user', 'ssh_host', 'ssh_port', 'local_port',
                    'remote_host', 'remote_port'):
            data[key] = data[key].strip()

        # Preserve id and forwards if they exist in the original data
        if self.tunnel_data and self.tunnel_data.get('id'):
            data['id'] = self.tunnel_data['id']
        if self.tunnel_data and 'forwards' in self.tunnel_data:
            data['forwards'] = self.tunnel_data['forwards']

        return data


def usage_texts(app, config):
    """What the info icon shows for a tunnel: {'open', 'since', 'routing', 'clients', 'traffic' (since it
    opened), 'recent' (last 10 minutes), 'recent_title', 'note'}. Reused for 1.5 seconds: GTK asks
    for the tooltip on every pointer move, and each measurement runs ss twice."""
    cache = app.__dict__.setdefault('_usage_cache', {})
    hit = cache.get(config.get('id'))
    if hit and time.monotonic() - hit[0] < 1.5:
        return hit[1]
    texts = _measure_usage_texts(app, config)
    known = {c.get('id') for c in app.tunnels_config + app.external_configs}
    for tunnel_id in [k for k in cache if k not in known]:
        del cache[tunnel_id]
    cache[config.get('id')] = (time.monotonic(), texts)
    return texts


def _measure_usage_texts(app, config):
    manager = app.tunnel_manager
    port = tunnel_port(config)
    process = manager.tunnels.get(config.get('id'))
    own = process is not None and process.poll() is None
    if own:
        pid = process.pid
    else:
        owner = manager.port_owner(port) or {}
        pid = owner.get('pid') if owner.get('proc') == 'ssh' else None
    usage = tunnel_usage(pid, port) if pid else None
    if not usage or not usage['started']:
        return {'open': "Not open", 'since': "", 'routing': "Nothing", 'clients': "", 'traffic': "-",
                'recent': "-", 'recent_title': "Last 10 min", 'note': ""}
    started = time.strftime('%d/%m/%Y %H:%M', time.localtime(usage['started']))
    texts = {'open': human_duration(time.time() - usage['started']),
             'since': f"since {started}, ssh pid {pid}, " + ("started by this app" if own else "started outside the app")}
    counts = {}
    for name, _client_pid in usage['clients']:
        counts[name] = counts.get(name, 0) + 1
    if usage['clients']:
        texts['routing'] = f"{len(usage['clients'])} connection(s)"
        texts['clients'] = ", ".join(f"{name} ({n})" for name, n in sorted(counts.items(), key=lambda kv: -kv[1]))
    else:
        texts['routing'] = "Nothing" if port else "-"
        texts['clients'] = "" if port else "measured on local ports; this forward listens on the server"
    texts['recent'], texts['recent_title'] = "-", "Last 10 min"
    if usage['sent'] is None:
        texts['traffic'], texts['note'] = "-", "no ssh connection found for this process"
    else:
        texts['traffic'] = f"\u2191 {human_bytes(usage['sent'])}   \u2193 {human_bytes(usage['received'])}"
        recent = app.traffic.recent(pid, usage['sent'], usage['received'], usage['started'])
        if recent:
            sent, received, covered = recent
            texts['recent'] = f"\u2191 {human_bytes(sent)}   \u2193 {human_bytes(received)}"
            if covered < TrafficHistory.WINDOW - 45:
                # the app has not watched it for 10 minutes yet
                texts['recent_title'] = f"Last {max(1, round(covered / 60))} min"
        # a forward added to a ControlMaster connection shares its traffic with the others
        shared = not own and any(e['control_path'] for e in manager.scanner.external_tunnels(
            manager.own_pids()) if e['port'] == port)
        texts['note'] = (f"Traffic is counted on the ssh connection to {config.get('ssh_host', '')}, encryption "
                         "included" + (", shared with other forwards (ControlMaster)." if shared else "."))
    return texts


class TunnelInfoPopover(Gtk.Popover):
    """Usage of one tunnel next to its info icon: how long it is open, what routes through it now,
    traffic since it opened, and its connection. Refreshes every 2 seconds while open."""

    def __init__(self, app, config, rect):
        super().__init__(relative_to=app.tunnel_view)
        self.app, self.config = app, config
        self.set_pointing_to(rect)
        self.set_position(Gtk.PositionType.LEFT)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for margin in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{margin}")(14)

        header = Gtk.Box(spacing=10)
        self.dot = Gtk.Image()
        header.pack_start(self.dot, False, False, 0)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self.name_label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=40)
        self.where_label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=48)
        self.where_label.get_style_context().add_class("dim-label")
        titles.pack_start(self.name_label, False, False, 0)
        titles.pack_start(self.where_label, False, False, 0)
        header.pack_start(titles, True, True, 0)
        self.status_label = Gtk.Label(valign=Gtk.Align.START)
        header.pack_end(self.status_label, False, False, 0)
        box.pack_start(header, False, False, 0)
        box.pack_start(Gtk.Separator(), False, False, 0)

        grid = Gtk.Grid(column_spacing=18, row_spacing=6)
        self.values = {}
        for row, (key, title) in enumerate((
                ('open', "Open for"), ('since', ""), ('routing', "Routing now"), ('clients', ""),
                ('traffic', "Traffic total"), ('recent', "Last 10 min"), ('server', "SSH server"),
                ('user', "User"), ('forward', "Forward"))):
            if title:
                name = Gtk.Label(label=title, xalign=0, valign=Gtk.Align.START)
                name.get_style_context().add_class("dim-label")
                grid.attach(name, 0, row, 1, 1)
                if key == 'recent':
                    self.recent_title = name
            value = Gtk.Label(xalign=0, wrap=True, max_width_chars=44)
            if not title:  # detail line under the value above it
                value.get_style_context().add_class("dim-label")
            grid.attach(value, 1, row, 1, 1)
            self.values[key] = value
        box.pack_start(grid, False, False, 0)
        self.note = Gtk.Label(xalign=0, wrap=True, max_width_chars=56)
        self.note.get_style_context().add_class("dim-label")
        box.pack_start(self.note, False, False, 0)
        self.add(box)

        box.show_all()
        self.refresh()
        self._timer = GLib.timeout_add_seconds(2, self.refresh)
        self.connect("closed", self._on_closed)
        self.popup()

    def _on_closed(self, _popover):
        GLib.source_remove(self._timer)
        GLib.idle_add(lambda: self.destroy() or False)

    def _set(self, key, text, small=False):
        label = self.values[key]
        markup = f'<span size="small">{GLib.markup_escape_text(text)}</span>' if small \
            else GLib.markup_escape_text(text)
        label.set_markup(markup)
        label.set_visible(bool(text))

    def refresh(self):
        config = self.config
        status, status_color, _message = self.app._status(config)
        port = tunnel_port(config)
        host = config.get('ssh_host', '')
        kind = {'dynamic': 'SOCKS proxy', 'local': 'Local forward', 'remote': 'Remote forward'}.get(
            config.get('type'), config.get('type', ''))
        self.dot.set_from_pixbuf(color_dot_pixbuf(config.get('color'), size=18))
        self.name_label.set_markup(f'<span size="large" weight="bold">'
                                   f'{GLib.markup_escape_text(config.get("name", ""))}</span>')
        self.where_label.set_text(f"{kind} on port {port}" if port else kind)
        self.status_label.set_markup(f'<span weight="bold" foreground="{status_color}">'
                                     f'{GLib.markup_escape_text(status)}</span>')
        texts = usage_texts(self.app, config)
        self._set('open', texts['open'])
        self._set('since', texts['since'], small=True)
        self._set('routing', texts['routing'])
        self._set('clients', texts['clients'], small=True)
        self._set('traffic', texts['traffic'])
        self._set('recent', texts['recent'])
        self.recent_title.set_text(texts['recent_title'])
        self._set('server', f"{host}:{config.get('ssh_port') or '22'}")
        self._set('user', config.get('ssh_user') or "(from ssh config)")
        if config.get('type') == 'dynamic':
            forward = f"localhost:{port} (SOCKS)"
        elif config.get('type') == 'remote':
            forward = f"server:{config.get('remote_port')} \u2192 {config.get('remote_host')}:{config.get('local_port')}"
        else:
            forward = f"localhost:{port} \u2192 {config.get('remote_host')}:{config.get('remote_port')}"
        self._set('forward', forward)
        self.note.set_markup(f'<span size="small">{GLib.markup_escape_text(texts["note"])}</span>')
        self.note.set_visible(bool(texts['note']))
        return True


class SettingsDialog(Gtk.Dialog):
    """Preferences window: sections of rows with an icon, a title, an explanation and a control"""

    def __init__(self, app):
        super().__init__(title="Settings", transient_for=app, modal=True, use_header_bar=True)
        self.app = app
        self.set_default_size(620, -1)
        self.set_resizable(True)
        self.get_style_context().add_class("settings-dialog")
        # Scrollable: as tall as the settings, at most 85% of the screen; resizable
        scrolled = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                      vscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
        scrolled.set_propagate_natural_height(True)
        scrolled.set_max_content_height(self._max_height(app))
        self.get_content_area().pack_start(scrolled, True, True, 0)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        content.set_border_width(18)
        scrolled.add(content)
        tracking_on = app.tunnel_manager.sites is not None

        # Import & export
        content.pack_start(self._heading("Import & export"), False, False, 0)
        actions = self._group()
        actions.add(self._row("document-open-symbolic", "Import SSH commands",
                              "Add tunnels from ssh -L, -R or -D command lines",
                              self._button("Import\u2026", lambda: app.on_import_command(None))))
        actions.add(self._row("document-save-symbolic", "Export SSH commands",
                              "Show all tunnels as ssh commands to copy",
                              self._button("Export\u2026", lambda: app.on_export_commands(None))))
        actions.add(self._row("network-workgroup-symbolic", "Export to ZeroOmega",
                              "Merge a SOCKS profile per tunnel (and learned auto switch rules) "
                              "into your ZeroOmega backup",
                              self._button("Export\u2026", lambda: app.on_export_zeroomega(None))))
        content.pack_start(actions, False, False, 0)

        # Colors
        content.pack_start(self._heading("Colors"), False, False, 12)
        colors = self._group()
        self.colors_switch = Gtk.Switch(active=app.auto_colors(), valign=Gtk.Align.CENTER)
        self.colors_switch.connect("notify::active", lambda sw, _p: app.set_auto_colors(sw.get_active()))
        colors.add(self._row("applications-graphics-symbolic", "Generate colors",
                             "On: a new tunnel takes the next palette color, a tunnel opened outside "
                             f"the app a random one. Off: new tunnels are green ({PLAIN_NEW_COLOR}), "
                             f"tunnels opened outside the app grey ({PLAIN_EXTERNAL_COLOR})",
                             self.colors_switch))
        content.pack_start(colors, False, False, 0)

        # Updates
        content.pack_start(self._heading("Updates"), False, False, 12)
        updates = self._group()
        updates.add(self._row("software-update-available-symbolic", "Search for updates",
                              f"Compares this version with {UPDATE_REPO} ({UPDATE_BRANCH}); "
                              "also checked once a day", self._button(
                                  "Search\u2026", lambda: app.on_check_updates(self))))
        content.pack_start(updates, False, False, 0)

        # Site tracking
        content.pack_start(self._heading("Site tracking for ZeroOmega auto switch"), False, False, 12)
        tracking = self._group()
        self.track_switch = Gtk.Switch(active=tracking_on, valign=Gtk.Align.CENTER)
        self.track_switch.connect("notify::active", self.on_track)
        track_row = self._row("find-location-symbolic", "Track which sites each tunnel is used for",
                              " ", self.track_switch)
        self.track_subtitle = track_row.subtitle
        tracking.add(track_row)
        self.keep_switch = Gtk.Switch(active=app.site_history.keep_hosts, valign=Gtk.Align.CENTER)
        self.keep_switch.connect("notify::active", self.on_keep)
        tracking.add(self._row("document-edit-symbolic", "Save site history for editable wildcards",
                               "Also store the host names per tunnel, so single hosts can be "
                               "deleted", self.keep_switch))
        self.manage_button = self._button("Manage\u2026", lambda: app.on_manage_site_history(None))
        tracking.add(self._row("view-list-symbolic", "Manage site history",
                               "See and delete the saved hosts per tunnel", self.manage_button))
        clear = self._button("Clear\u2026", lambda: app.on_clear_site_history(None))
        clear.get_style_context().add_class("destructive-action")
        tracking.add(self._row("edit-clear-all-symbolic", "Clear site history",
                               "Remove all learned rules and saved hosts", clear))
        content.pack_start(tracking, False, False, 0)

        # Browsers
        content.pack_start(self._heading("Browsers for direct sites"), False, False, 12)
        self.browser_hint = Gtk.Label(xalign=0, wrap=True, max_width_chars=70)
        self.browser_hint.get_style_context().add_class("dim-label")
        content.pack_start(self.browser_hint, False, False, 0)
        browsers = self._group()
        excluded = set(app.settings.get('excluded_browsers', []))
        self.browser_switches = []
        found = app._sync_browsers()
        if not found:
            browsers.add(self._row("web-browser-symbolic", "No browser history found",
                                   "Supported: Brave, Chrome, Chromium, Edge, Vivaldi, Opera, "
                                   "Firefox, LibreWolf, Zen, Waterfox", Gtk.Box()))
        for name in found:
            switch = Gtk.Switch(active=name not in excluded, valign=Gtk.Align.CENTER)
            switch.connect("notify::active", lambda sw, _p, n=name: app.set_browser(n, sw.get_active()))
            self.browser_switches.append(switch)
            browsers.add(self._row("web-browser-symbolic", name, "", switch))
        content.pack_start(browsers, False, False, 0)

        self._update_sensitivity()
        self.show_all()

    @staticmethod
    def _max_height(app):
        """85% of the work area of the monitor the app is on, minus the header bar"""
        display = Gdk.Display.get_default()
        window = app.get_window() if app is not None else None
        monitor = (display.get_monitor_at_window(window) if window is not None else None) \
            or display.get_primary_monitor() or display.get_monitor(0)
        height = monitor.get_workarea().height if monitor is not None else 800
        return max(300, int(height * 0.85) - 60)

    @staticmethod
    def _heading(text):
        label = Gtk.Label(xalign=0)
        label.set_markup(f'<span weight="bold">{GLib.markup_escape_text(text)}</span>')
        label.set_margin_bottom(2)
        return label

    @staticmethod
    def _group():
        listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        listbox.get_style_context().add_class("settings-group")
        return listbox

    @staticmethod
    def _button(label, handler):
        button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda _b: handler())
        return button

    @staticmethod
    def _row(icon, title, subtitle, control):
        row = Gtk.ListBoxRow(activatable=False, selectable=False)
        box = Gtk.Box(spacing=14)
        for margin in ("top", "bottom"):
            getattr(box, f"set_margin_{margin}")(10)
        for margin in ("start", "end"):
            getattr(box, f"set_margin_{margin}")(14)
        image = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.LARGE_TOOLBAR)
        box.pack_start(image, False, False, 0)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
        texts.pack_start(Gtk.Label(label=title, xalign=0), False, False, 0)
        row.subtitle = None
        if subtitle:
            sub = Gtk.Label(xalign=0, wrap=True, max_width_chars=55)
            sub.set_markup(f'<span size="small">{GLib.markup_escape_text(subtitle)}</span>')
            sub.get_style_context().add_class("dim-label")
            texts.pack_start(sub, False, False, 0)
            row.subtitle = sub
        box.pack_start(texts, True, True, 0)
        box.pack_end(control, False, False, 0)
        row.add(box)
        row.control = control
        return row

    @staticmethod
    def _small(label, text):
        label.set_markup(f'<span size="small">{GLib.markup_escape_text(text)}</span>')

    def _update_texts(self):
        """Describe what is actually stored, which depends on saving the site history"""
        keep = self.app.site_history.keep_hosts
        self._small(self.track_subtitle,
                    "Learns auto switch wildcards per tunnel. Does not track your browsing: "
                    + ("the rules and the host names per tunnel are stored" if keep
                       else "only the rules are stored"))
        if keep:
            self._small(self.browser_hint,
                        "Their local history tells which sites you open without a tunnel, so no "
                        "tunnel rule catches them; those are read in memory only. Fill from "
                        "browser history (under Manage site history) also stores the history "
                        "hosts that ZeroOmega sends through a tunnel, as that tunnel's site "
                        "history.")
        else:
            self._small(self.browser_hint,
                        "Their local history tells which sites you open without a tunnel, so no "
                        "tunnel rule catches them. Read in memory only; nothing from it is "
                        "stored.")

    def _update_sensitivity(self):
        self._update_texts()
        on = self.app.tunnel_manager.sites is not None
        self.keep_switch.set_sensitive(on)
        self.manage_button.set_sensitive(on and self.app.site_history.keep_hosts)
        for switch in self.browser_switches:
            switch.set_sensitive(on)

    def _revert(self, switch, handler, value):
        switch.handler_block_by_func(handler)
        switch.set_active(value)
        switch.handler_unblock_by_func(handler)

    def on_track(self, switch, _param):
        if not self.app.set_tracking(switch.get_active()):
            self._revert(switch, self.on_track, not switch.get_active())
        if switch.get_active():
            # Turning tracking on enables every browser installed now
            for browser_switch in self.browser_switches:
                browser_switch.set_active(True)
        self._update_sensitivity()

    def on_keep(self, switch, _param):
        if not self.app.set_keep_hosts(switch.get_active()):
            self._revert(switch, self.on_keep, not switch.get_active())
        self._update_sensitivity()

    def run_and_close(self):
        run_popup(self, self.app)
        self.destroy()


class ToolbarButton:
    """One button of the manage window's toolbar, declared in EasySSHTunnelApp.TOOLBAR. The
    toolbar is built from these and its sizing reads everything from them, so adding, removing or
    changing a button is a change to TOOLBAR only.

    key        its name (also its text, unless texts is given) and its key in toolbar_buttons
    icon       icon name
    style      'neutral', 'success', 'danger' or 'warning' (CSS class toolbar-button-<style>)
    handler    name of the window method run on click
    tooltip    tooltip text, or None
    texts      (long, short): the long text when it fits, else the short one
    icon_step  when space runs out, buttons turn into icons only by step: 1 first, ... ; the
               highest step is all buttons
    place      buttons that take each other's place in the toolbar (one shows at a time) share a
               place name; the buttons of all places shrink as one block, as wide for every
               selection, so the buttons after them line up
    shows_for  in a place: 'saved' (a saved tunnel or nothing selected), 'new' (an outside tunnel
               nobody acknowledged), 'acknowledged', or 'outside' (both kinds of outside tunnel)
    width_like texts whose width sets the button's full width (the widest, with its own icon)
    needs_selection  only usable with a tunnel selected
    """

    def __init__(self, key, icon, style, handler, tooltip=None, texts=None, icon_step=3, place=None,
                 shows_for='saved', width_like=(), needs_selection=False):
        self.key, self.icon, self.style, self.handler, self.tooltip = key, icon, style, handler, tooltip
        self.texts, self.icon_step, self.place, self.shows_for = texts, icon_step, place, shows_for
        self.width_like, self.needs_selection = tuple(width_like), needs_selection


class EasySSHTunnelApp(Gtk.Window):
    """Main application window"""

    def __init__(self, app_indicator=None, tunnel_manager=None, config_manager=None):
        super().__init__(title=APP_NAME)
        self.set_default_size(1100, 420)
        self.set_border_width(10)
        # mount folder -> the user its files are opened as, for mounts made as another user
        self._mount_users = {}
        # mount folder being mounted -> the mount to close once it is up (Change user)
        self._replace_after = {}

        # Set window properties for taskbar appearance
        # Note: set_wmclass is deprecated in GTK3 but may still be useful for some window managers
        # It helps window managers group windows correctly
        import warnings
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=DeprecationWarning)
            try:
                self.set_wmclass(APP_ID, APP_NAME)
            except:
                pass

        # Set window type hint to NORMAL to ensure taskbar visibility
        self.set_type_hint(Gdk.WindowTypeHint.NORMAL)

        # Set role for window manager identification
        self.set_role(f"{APP_ID}-main")

        # Ensure the window can be focused and appears in taskbar
        self.set_skip_taskbar_hint(False)
        self.set_skip_pager_hint(False)

        # Try to set icon if available
        try:
            # Try local directory first, then system installation directory
            script_dir = os.path.dirname(os.path.abspath(__file__))
            local_logo = os.path.join(script_dir, "icons", "logo.png")
            local_icon = os.path.join(script_dir, "icons", "easy-ssh-tunnel-white.png")
            system_logo = "/usr/local/share/easier-ssh-tunnel/icons/logo.png"
            system_icon = "/usr/local/share/easier-ssh-tunnel/icons/easy-ssh-tunnel-white.png"

            # Try logo.png first, then fallback to other icons
            if os.path.exists(local_logo):
                self.set_icon_from_file(local_logo)
            elif os.path.exists(system_logo):
                self.set_icon_from_file(system_logo)
            elif os.path.exists(local_icon):
                self.set_icon_from_file(local_icon)
            elif os.path.exists(system_icon):
                self.set_icon_from_file(system_icon)
            else:
                # Set icon name for fallback to theme
                self.set_icon_name("network-workgroup")
        except Exception as e:
            print(f"Could not set window icon: {e}")
            # Fallback to theme icon
            self.set_icon_name("network-workgroup")

        self.app_indicator = app_indicator
        self.tunnel_manager = tunnel_manager or SSHTunnelManager()
        self.config_manager = config_manager or ConfigManager()
        self.tunnels_config = self.config_manager.load_tunnels()
        self.color_memory = ColorMemory(self.config_manager.config_dir)
        self.settings = AppSettings(self.config_manager.config_dir)
        self.tunnel_manager.batch_mode = bool(self.settings.get('ssh_batch_mode', False))
        self.site_history = TunnelRules(self.config_manager.config_dir,
                                        keep_hosts=self.settings.get('keep_hosts', False))
        if self.settings.get('track_sites', False):
            self.tunnel_manager.sites = self.site_history
        self._install_manage_tunnel_css()

        # Main layout
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.add(vbox)

        # Toolbar
        toolbar = Gtk.Toolbar()
        toolbar.get_style_context().add_class(Gtk.STYLE_CLASS_PRIMARY_TOOLBAR)
        toolbar.get_style_context().add_class("manage-tunnel-toolbar")
        toolbar.set_style(Gtk.ToolbarStyle.BOTH_HORIZ)
        toolbar.set_icon_size(Gtk.IconSize.SMALL_TOOLBAR)
        toolbar.set_show_arrow(False)

        self.toolbar_buttons = {}
        self._button_tooltips = {}  # label -> tooltip (None: no tooltip with labels shown)
        position = 0
        for index, group in enumerate(self.TOOLBAR):
            if index:
                toolbar.insert(Gtk.SeparatorToolItem(), position)
                position += 1
            for spec in group:
                self._button_tooltips[spec.key] = spec.tooltip
                button = Gtk.ToolButton()
                # each button its own width (GTK makes icon-only buttons as wide as the widest)
                button.set_homogeneous(False)
                button.set_label(spec.key)
                button.set_icon_widget(self._create_toolbar_icon(spec.icon))
                if spec.tooltip:
                    button.set_tooltip_text(spec.tooltip)
                self._style_toolbar_button(button, f"toolbar-button-{spec.style}")
                button.connect("clicked", getattr(self, spec.handler))
                toolbar.insert(button, position)
                position += 1
                self.toolbar_buttons[spec.key] = button

        # The toolbar follows the window width (see _layout_toolbar): full size, with more width
        # empty on the right; then the gaps shrink, then every button's padding from TOOLBAR_EXTRA
        # to TOOLBAR_MIN_EXTRA; then icons only, the same way. Only below the icon row does it
        # scroll sideways. The list scrolls on its own.
        self.toolbar = toolbar
        self._toolbar_icons = False
        self._toolbar_naturals = None  # {'labels'|'icons': {button: width}}, measured on screen once
        self._toolbar_space = None  # width the window last gave the toolbar
        self._toolbar_sized_window = False
        toolbar_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                            vscrollbar_policy=Gtk.PolicyType.NEVER)
        toolbar_scroll.set_propagate_natural_width(True)
        self.toolbar_scroll = toolbar_scroll
        toolbar_scroll.add(toolbar)
        toolbar_scroll.connect("size-allocate", self._on_toolbar_space)
        # no edge line when it does scroll
        toolbar_scroll.get_style_context().add_class("toolbar-scroll")
        # button widths change with the font: measure again when the DPI or font changes
        gtk_settings = Gtk.Settings.get_default()
        for prop in ("notify::gtk-xft-dpi", "notify::gtk-font-name"):
            gtk_settings.connect(prop, lambda *_: self._remeasure_toolbar())
        vbox.pack_start(toolbar_scroll, False, False, 0)

        # Buttons sharing a place (Edit, Duplicate and Remove with the outside tunnel buttons);
        # show_all() must not show the hidden ones
        for saved, outsides in self.SWAPPED_BUTTONS:
            for name in (saved,) + outsides:
                button = self.toolbar_buttons[name]
                button.show_all()
                button.set_no_show_all(True)
            for name in outsides:
                self.toolbar_buttons[name].hide()

        # (port, pid) of outside ssh tunnels the user acknowledged or kept, while they are open
        self.acknowledged = {(str(port), int(pid))
                             for port, pid in self.settings.get('acknowledged_external', [])}
        # Tunnels seen opened outside the app on a port no saved tunnel uses: listed until the
        # login session ends, so the switch can start them from the app once their ssh closed
        self.session_tunnels = SessionTunnels()
        # an outside tunnel that is off by now is gone from the list: kept are the open ones and
        # the ones a restart switches on again
        open_ports = {e['port'] for e in self.tunnel_manager.scanner.external_tunnels(set())}
        restarted = set(start_tunnel_ids(sys.argv))
        loaded = self.session_tunnels.load()
        self.external_configs = [c for c in loaded if tunnel_port(c) in open_ports or c.get('id') in restarted]
        if len(self.external_configs) != len(loaded):
            self.session_tunnels.save(self.external_configs)
        self.new_external = []  # PortScanner entries nobody acknowledged
        self.outside_count = 0

        # Tunnel list
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        # ListStore: name, type, ssh_host, local_port, status, status_color, message,
        # config, switch_on, color
        self.tunnel_store = Gtk.ListStore(str, str, str, str, str, str, str, object, bool, str)

        self.tunnel_view = Gtk.TreeView(model=self.tunnel_store)
        self.tunnel_view.get_style_context().add_class("tunnel-list")
        self.tunnel_view.connect("row-activated", self.on_row_activated)
        self.tunnel_view.connect("button-press-event", self.on_list_button_press)
        # Terminal, Mount and Duplicate need a selected tunnel
        self.tunnel_view.get_selection().connect("changed", self.on_selection_changed)
        self.toolbar_buttons["Terminal"].set_sensitive(False)
        for name in self.SELECTION_BUTTONS:
            self.toolbar_buttons[name].set_sensitive(False)

        # On/off switch per row
        renderer = CellRendererSwitch()
        renderer.connect("toggled", self.on_switch_toggled)
        self.switch_column = Gtk.TreeViewColumn("", renderer, active=8)
        # ON is orange for a tunnel from outside the app (held by an outside ssh process, or a
        # session tunnel), green otherwise
        self.switch_column.set_cell_data_func(renderer, lambda _col, cell, model, it, _data: cell.set_property(
            'on_color', COLOR_ORANGE if model[it][4] == "External" or model[it][7].get('external') else "#34c759"))
        self.tunnel_view.append_column(self.switch_column)

        renderer = Gtk.CellRendererText()
        renderer.set_property("text", "●")
        renderer.set_property("scale", 1.3)
        column = Gtk.TreeViewColumn("", renderer, foreground=9)
        self.tunnel_view.append_column(column)

        for title, index, min_width in (("Name", 0, 120), ("Type", 1, 70),
                                        ("SSH Host", 2, 150), ("Local Port", 3, 80)):
            renderer = Gtk.CellRendererText()
            column = Gtk.TreeViewColumn(title, renderer, text=index)
            if title == "Name":
                # Name in the tunnel's own color
                column.add_attribute(renderer, "foreground", 9)
                renderer.set_property("weight", Pango.Weight.BOLD)
            column.set_min_width(min_width)
            column.set_resizable(True)
            self.tunnel_view.append_column(column)

        renderer = Gtk.CellRendererText()
        renderer.set_property("weight", Pango.Weight.BOLD)
        column = Gtk.TreeViewColumn("Status", renderer, text=4, foreground=5)
        column.set_min_width(90)
        self.tunnel_view.append_column(column)

        renderer = Gtk.CellRendererText()
        renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        renderer.set_property("foreground", COLOR_DIM)
        column = Gtk.TreeViewColumn("Messages", renderer, text=6)
        column.set_min_width(200)
        column.set_expand(True)
        column.set_resizable(True)
        self.tunnel_view.append_column(column)
        # tooltips: the row's message, or a usage summary over the info icon
        self.tunnel_view.set_has_tooltip(True)
        self.tunnel_view.connect("query-tooltip", self._on_query_tooltip)

        # Info icon at the end of every row (lighter on the selected row and under the pointer): the tunnel's usage
        self._hover = (None, False)  # (row path string, pointer over the icon)
        self._info_open = None  # id of the tunnel whose info panel is open
        renderer = Gtk.CellRendererPixbuf()
        renderer.set_padding(8, 0)
        self.info_column = Gtk.TreeViewColumn("", renderer)
        self.info_column.set_cell_data_func(renderer, self._info_cell)
        self.tunnel_view.append_column(self.info_column)
        self.tunnel_view.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.tunnel_view.connect("motion-notify-event", self._on_list_motion)
        self.tunnel_view.connect("leave-notify-event", lambda *_: self._set_hover(None, False))

        scrolled.add(self.tunnel_view)
        vbox.pack_start(scrolled, True, True, 0)

        # Status bar
        self.statusbar = Gtk.Statusbar()
        vbox.pack_start(self.statusbar, False, False, 0)

        self._fit_to_screen()

        # Load saved tunnels
        self.refresh_tunnel_list()

        # Look for a new version on master a minute after start, then once a day
        GLib.timeout_add_seconds(60, self._scheduled_update_check)

        # Traffic counters of every ssh tunnel every 30 seconds, for "last 10 minutes"
        self.traffic = TrafficHistory()
        GLib.timeout_add_seconds(30, self._sample_traffic)
        GLib.idle_add(lambda: self._sample_traffic() and False)

        # Update status periodically, scan for outside tunnels a bit less often
        GLib.timeout_add_seconds(2, self.update_status)
        GLib.timeout_add_seconds(5, self.auto_scan)
        # One scan at startup; auto_scan returns True to keep the timer, so wrap it
        GLib.idle_add(lambda: self.auto_scan() and False)

        # Handle window close to hide instead of quit (when running with indicator)
        self.connect("delete-event", self.on_window_delete)

    def _install_manage_tunnel_css(self):
        """Dark theme plus toolbar button styling."""
        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.set_property("gtk-application-prefer-dark-theme", True)
        css = b"""
        @define-color bg_canvas #111217;
        @define-color bg_primary #181b1f;
        @define-color bg_secondary #22252b;
        @define-color border_weak #2c3235;
        @define-color text_primary #ccccdc;
        @define-color text_dim #8e8e9a;
        @define-color accent #ff7f00;
        @define-color selected_bg #2c3442;

        window, dialog, messagedialog, .background {
            background-color: @bg_primary;
            color: @text_primary;
        }

        treeview.view, textview, textview text {
            background-color: @bg_canvas;
            color: @text_primary;
        }

        treeview.view:selected, treeview.view:selected:focus {
            background-color: @selected_bg;
            color: #ffffff;
        }

        treeview.view header button {
            background: @bg_secondary;
            color: @text_dim;
            border-color: @border_weak;
            box-shadow: none;
            text-shadow: none;
        }

        entry {
            background: @bg_canvas;
            color: @text_primary;
            border-color: @border_weak;
        }

        entry:focus {
            border-color: @accent;
            box-shadow: inset 0 0 0 1px @accent;
        }

        entry.error {
            border-color: #f2495c;
            color: #f2495c;
        }

        infobar box {
            background: #1f2a3a;
            color: @text_primary;
            border: none;
        }

        button.suggested-action {
            background: #2f7d32;
            border-color: #2a6b2d;
            color: #ffffff;
        }

        button.suggested-action:hover {
            background: #388e3c;
        }

        button.select-button {
            background: #16913a;
            border-color: #127a30;
            padding: 12px 24px;
            font-size: 17px;
            border-radius: 10px;
        }

        button.select-button label {
            font-size: 20px;
        }

        button.select-button:hover {
            background: #19a442;
        }

        .color-picker headerbar button {
            background: transparent;
            border-color: transparent;
            box-shadow: none;
        }

        .color-picker headerbar button:hover {
            background: @bg_secondary;
        }

        button.edit-toggle {
            padding: 0 8px;
            min-height: 0;
            font-size: 12px;
            color: @text_dim;
        }

        button.edit-toggle:checked {
            background: @bg_secondary;
            color: @text_primary;
        }

        list.settings-group {
            background: @bg_secondary;
            border: 1px solid @border_weak;
            border-radius: 10px;
        }

        list.settings-group row {
            border-bottom: 1px solid @border_weak;
        }

        list.settings-group row:last-child {
            border-bottom: none;
        }

        entry.hex-entry {
            font-family: monospace;
            font-size: 15px;
            padding: 8px 10px;
            border-radius: 8px;
        }

        statusbar {
            background: @bg_secondary;
            color: @text_dim;
        }

        scrolledwindow {
            border: 1px solid @border_weak;
        }

        toolbar.manage-tunnel-toolbar {
            background: @bg_primary;
            border: none;
            border-radius: 0;
            padding: 0;
            box-shadow: none;
        }

        toolbar.manage-tunnel-toolbar toolbutton button {
            color: #e8e8e8;
            border-radius: 2px;
            border: 1px solid @border_weak;
            padding: 6px 4px;
            min-height: 34px;
            background-image: none;
            text-shadow: none;
            box-shadow: none;
            margin-right: 0;
        }

        toolbar.manage-tunnel-toolbar toolbutton button image,
        toolbar.manage-tunnel-toolbar toolbutton button label {
            color: inherit;
        }

        toolbar.manage-tunnel-toolbar image.toolbar-button-icon {
            color: #f1f3f5;
            opacity: 0.92;
        }

        toolbar.manage-tunnel-toolbar separator {
            min-width: 0;
            margin: 0;
            padding: 0;
            border: none;
            background: transparent;
        }

        toolbar.manage-tunnel-toolbar toolbutton.toolbar-button-neutral button {
            background: @bg_secondary;
        }

        toolbar.manage-tunnel-toolbar toolbutton.toolbar-button-neutral button:hover {
            background: #2c3039;
            border-color: #3d424d;
        }

        toolbar.manage-tunnel-toolbar toolbutton.toolbar-button-success button {
            background: #233127;
            border-color: #34503b;
        }

        toolbar.manage-tunnel-toolbar toolbutton.toolbar-button-success button:hover {
            background: #2b3d30;
            border-color: #73bf69;
        }

        toolbar.manage-tunnel-toolbar toolbutton.toolbar-button-warning button {
            background: #3a2c1c;
            border-color: #5e4326;
        }

        toolbar.manage-tunnel-toolbar toolbutton.toolbar-button-warning button:hover {
            background: #47341f;
            border-color: #ff9830;
        }

        toolbar.manage-tunnel-toolbar toolbutton.toolbar-button-danger button {
            background: #36222a;
            border-color: #57323b;
        }

        toolbar.manage-tunnel-toolbar toolbutton.toolbar-button-danger button:hover {
            background: #432830;
            border-color: #f2495c;
        }

        toolbar.manage-tunnel-toolbar toolbutton button:disabled {
            opacity: 0.35;
        }

        toolbar.manage-tunnel-toolbar toolbutton button:checked,
        toolbar.manage-tunnel-toolbar toolbutton button:active {
            background-image: none;
            box-shadow: inset 0 1px 2px alpha(black, 0.24);
        }

        scrolledwindow.toolbar-scroll {
            border: none;
        }

        scrolledwindow.toolbar-scroll undershoot.left,
        scrolledwindow.toolbar-scroll undershoot.right,
        scrolledwindow.toolbar-scroll overshoot.left,
        scrolledwindow.toolbar-scroll overshoot.right {
            background: none;
            border: none;
            box-shadow: none;
        }

        toolbar.manage-tunnel-toolbar toolbutton:last-child button {
            margin-right: 0;
        }
        """
        provider = Gtk.CssProvider()
        try:
            provider.load_from_data(css)
        except GLib.Error as error:
            print(f"Could not load CSS: {error}")
            return

        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def _style_toolbar_button(self, button, variant_class):
        """Add button classes and force labels to stay visible."""
        button.set_is_important(True)
        button.get_style_context().add_class(variant_class)
        icon_widget = button.get_icon_widget()
        if icon_widget is not None:
            icon_widget.get_style_context().add_class("toolbar-button-icon")

    def _create_toolbar_icon(self, icon_name):
        """Create a consistently sized symbolic icon for toolbar buttons."""
        icon = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.MENU)
        icon.set_pixel_size(16)
        icon.get_style_context().add_class("toolbar-button-icon")
        return icon

    # Extra room beside a toolbar button's content (on top of 4 px CSS padding), (left, right):
    # at full size 14 px before the icon and 14 px after the text, at the smallest (before icons
    # only) 10 and 7 px
    TOOLBAR_EXTRA = (10, 10)
    TOOLBAR_MIN_EXTRA = (6, 3)

    def _set_icon_buttons(self, icon_only):
        """Show these buttons as icons only (their name moves into the tooltip), the rest with
        their label. GTK shows only the icon of a button that is not "important"."""
        self._toolbar_icon_set = set(icon_only)
        self._toolbar_icons = all(n in icon_only for n in self.toolbar_buttons)
        for label, button in self.toolbar_buttons.items():
            icon = label in icon_only
            if button.get_is_important() == icon:
                button.set_is_important(not icon)
            tooltip = self._button_tooltips.get(label)
            if icon:
                tooltip = f"{label}: {tooltip}" if tooltip else label
            # a tool item keeps its tooltip on the button inside it
            inner = button.get_child()
            if tooltip:
                inner.set_tooltip_text(tooltip)
            else:
                inner.set_has_tooltip(False)

    def _measure_toolbar(self):
        """Natural width of every button, with its label and as icon only, without extra room"""
        self.toolbar.set_style(Gtk.ToolbarStyle.BOTH_HORIZ)
        for name, (long_text, _short) in self.LABEL_FORMS.items():
            self.toolbar_buttons[name].set_label(long_text)  # it may show the short text now
        naturals = {'labels': {}, 'icons': {}}
        for name, item in self.toolbar_buttons.items():
            shown, important = item.get_visible(), item.get_is_important()
            item.set_size_request(-1, -1)
            item.set_visible(True)  # a hidden widget measures 0
            for icons in (False, True):
                item.set_is_important(not icons)
                item.get_child().set_margin_end(0)  # the gap after a button is set in _layout_toolbar
                content = item.get_child().get_child()
                if content is not None:
                    content.set_margin_start(0)
                    content.set_margin_end(0)
                naturals['icons' if icons else 'labels'][name] = item.get_preferred_width()[1]
            item.set_is_important(important)
            item.set_visible(shown)
        # A button as if it showed another text: its short text (for when the long one does not
        # fit), and the texts of width_like (they set its full width)
        for name, spec in self.TOOLBAR_BUTTONS.items():
            others = ([spec.texts[1]] if spec.texts else []) + list(spec.width_like)
            if not others:
                continue
            item = self.toolbar_buttons[name]
            important = item.get_is_important()
            item.set_is_important(True)
            label = self._find_label(item)
            for text in others:
                width = naturals['labels'][name]
                if label is not None:
                    width += label.create_pango_layout(text).get_pixel_size()[0] \
                        - label.create_pango_layout(label.get_text()).get_pixel_size()[0]
                naturals['labels'][f'{name}|{text}'] = width
            item.set_is_important(important)
        self._set_icon_buttons(getattr(self, '_toolbar_icon_set', set()))
        self._toolbar_separator_items = [item for item in self.toolbar.get_children()
                                         if isinstance(item, Gtk.SeparatorToolItem)]
        self._toolbar_naturals = naturals

    def _remeasure_toolbar(self):
        self._toolbar_naturals = None
        if self._toolbar_space is not None:
            GLib.idle_add(lambda: self._layout_toolbar() or False)

    @classmethod
    def _find_label(cls, widget):
        if isinstance(widget, Gtk.Label):
            return widget
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                found = cls._find_label(child)
                if found is not None:
                    return found
        return None

    def _on_toolbar_space(self, scroll, allocation):
        if allocation.width != self._toolbar_space:
            self._toolbar_space = allocation.width
            # not while GTK is still allocating sizes
            GLib.idle_add(lambda: self._layout_toolbar() or False)

    @staticmethod
    def _even_cut(parts, excess):
        """Smallest whole number of pixels c so that taking min(room, c * weight) from every
        part {key: (room, weight)} takes at least excess"""
        if excess <= 0:
            return 0
        low, high = 0, max((room for room, _w in parts.values()), default=0)
        while low < high:
            mid = (low + high) // 2
            if sum(min(room, mid * weight) for room, weight in parts.values()) >= excess:
                high = mid
            else:
                low = mid + 1
        return low

    @property
    def _swapping(self):
        return {m for saved, outsides in self.SWAPPED_BUTTONS for m in (saved,) + outsides}

    def _layout_toolbar(self):
        """Size the toolbar buttons for the width the window gives it: full size (more room stays
        free before the last group); then the gaps shrink; then every button's padding down to its
        own smallest; then New turns into its icon, then Settings, then all buttons, each step
        shrinking the same way"""
        if self._toolbar_space is None:
            return
        if self._toolbar_naturals is None:
            self._measure_toolbar()
        visible = [name for name, item in self.toolbar_buttons.items() if item.get_visible()]
        if not visible:
            return
        gaps, seps = len(visible) - 1, len(self._toolbar_separator_items)
        if not self._toolbar_sized_window:
            # first time on screen: as wide as the full-size toolbar, if the screen allows
            self._toolbar_sized_window = True
            sizes = self._toolbar_sizes(set())
            full = sum(sizes[n][1] for n in visible) + gaps * self.BUTTON_GAP[1] \
                + seps * self.GROUP_GAP[1] + 2 * self.get_border_width() + 4
            monitor = self.get_display().get_monitor_at_window(self.get_window()) \
                if self.get_window() is not None else None
            limit = monitor.get_workarea().width - 40 if monitor is not None else full
            if self.get_size()[0] < min(full, limit):
                self.resize(min(full, limit), self.get_size()[1])
                return
        width = self._toolbar_space

        # The smallest toolbar for a set of icon-only buttons, with whichever button set is the
        # widest (saved tunnel, new outside tunnel, acknowledged outside tunnel), so the toolbar
        # switches at the same width whichever is selected
        fixed = [n for n in visible if n not in {m for saved, outsides in self.SWAPPED_BUTTONS
                                                     for m in (saved,) + outsides}]
        everything = set(self.toolbar_buttons)

        def smallest(icon_only):
            if icon_only and icon_only != everything:
                # an in-between step: the other buttons as at the smallest all-labels toolbar,
                # these as icons at full size (see below)
                labels, icons = self._toolbar_sizes(set()), self._toolbar_sizes(icon_only)
                turned = [n for n in visible if n in icon_only]
                return smallest(set()) - sum(labels[n][0] for n in turned) + sum(icons[n][1] for n in turned)
            sizes = self._toolbar_sizes(icon_only)
            widest_set = max(sum(sizes[n][0] for n in button_set) for button_set in self.BUTTON_SETS)
            return sum(sizes[n][0] for n in fixed) + widest_set + gaps * self.BUTTON_GAP[0] \
                + seps * self.GROUP_GAP[0]
        steps = [set()] + [set(step) if step else everything for step in self.ICON_STEPS]
        # The window gets no narrower than the smallest all-icons toolbar
        narrowest = smallest(everything)
        if self.toolbar_scroll.get_size_request()[0] != narrowest:
            self.toolbar_scroll.set_size_request(narrowest, -1)
        icon_only = everything
        for step in steps:
            if width >= smallest(step):
                icon_only = step
                break
        def plan(width, icon_only):
            """Widths of buttons, gaps after them and group gaps for this width"""
            sizes = self._toolbar_sizes(icon_only)
            # The three swapping buttons count as one block, as wide as Edit, Duplicate and Remove at
            # full size, whichever buttons are showing: so the buttons after it line up either way
            block = [n for n in visible if n in self._swapping]
            others = [n for n in visible if n not in self._swapping]
            block_full = sum(sizes[n][1] for n in self.BUTTON_SETS[0])
            block_min = max(sum(sizes[n][0] for n in button_set) for button_set in self.BUTTON_SETS)

            gap_room = gaps * (self.BUTTON_GAP[1] - self.BUTTON_GAP[0]) + seps * (self.GROUP_GAP[1] - self.GROUP_GAP[0])
            excess = sum(sizes[n][1] for n in others) + (block_full if block else 0) \
                + gaps * self.BUTTON_GAP[1] + seps * self.GROUP_GAP[1] - width
            # 1. the gaps between buttons and between groups shrink together, linearly
            share = min(1.0, max(0.0, excess / gap_room)) if gap_room else 1.0
            gap = self.BUTTON_GAP[1] - math.ceil(share * (self.BUTTON_GAP[1] - self.BUTTON_GAP[0]))
            group_gap = self.GROUP_GAP[1] - math.ceil(share * (self.GROUP_GAP[1] - self.GROUP_GAP[0]))
            excess -= gaps * (self.BUTTON_GAP[1] - gap) + seps * (self.GROUP_GAP[1] - group_gap)
            # 2. then every button gives up the same number of pixels, but none below its own
            # smallest; so buttons with more spare room keep shrinking after the others reached theirs.
            # The block counts as three buttons.
            parts = {n: (sizes[n][1] - sizes[n][0], 1) for n in others}
            if block:
                parts['_block'] = (max(0, block_full - block_min), len(block))
            cut = self._even_cut(parts, excess)
            button_width = {n: sizes[n][1] - min(parts[n][0], cut) for n in others}
            if block:
                block_width = block_full - min(parts['_block'][0], cut * len(block))
                # inside the block each button gives up the same, from its own full size
                inner = {n: (sizes[n][1] - sizes[n][0], 1) for n in block}
                inner_cut = self._even_cut(inner, sum(sizes[n][1] for n in block) - block_width)
                for n in block:
                    button_width[n] = sizes[n][1] - min(inner[n][0], inner_cut)
                # whole pixels: what the round-up took too much goes back, to buttons below full size
                short = block_width - sum(button_width[n] for n in block)
                while short > 0:
                    grow = [n for n in block if button_width[n] < sizes[n][1]] or block
                    for n in grow[:short]:
                        button_width[n] += 1
                    short -= len(grow[:short])
            # Whole pixels: the rounding leaves a few over; they go back (to buttons with room, then
            # gaps), so the toolbar's right edge lines up with the list's
            # no gap after the last button, as before
            button_gap = {n: (gap if n != visible[-1] else 0) for n in visible}
            group_gaps = [group_gap] * seps
            over = width - sum(button_width.values()) - sum(button_gap.values()) - sum(group_gaps)
            if over > 0 and (cut or gap < self.BUTTON_GAP[1] or group_gap < self.GROUP_GAP[1]):
                room = [('b', n) for n in sorted(others, key=lambda n: -(sizes[n][1] - button_width[n]))
                        if button_width[n] < sizes[n][1]]
                room += [('g', n) for n in visible[:-1] if button_gap[n] < self.BUTTON_GAP[1]]
                room += [('s', i) for i in range(seps) if group_gaps[i] < self.GROUP_GAP[1]]
                while over > 0 and room:
                    for kind, key in list(room):
                        if over == 0:
                            break
                        if kind == 'b':
                            button_width[key] += 1
                            full = button_width[key] >= sizes[key][1]
                        elif kind == 'g':
                            button_gap[key] += 1
                            full = button_gap[key] >= self.BUTTON_GAP[1]
                        else:
                            group_gaps[key] += 1
                            full = group_gaps[key] >= self.GROUP_GAP[1]
                        over -= 1
                        if full:
                            room.remove((kind, key))
            if over > 0 and group_gaps:
                # every button at its largest: the rest goes before the last group (Settings), so the
                # right edges still line up
                group_gaps[-1] += over
            return sizes, button_width, button_gap, group_gaps

        if icon_only and icon_only != everything:
            # An in-between step (New and Settings as icons): the buttons with their label stay as
            # they were just before (the smallest all-labels toolbar), the turned buttons take their
            # full icon size, and the room they free goes before the last group; so no button jumps
            # in size. With less room that gap shrinks, then all buttons turn into icons.
            _sizes, button_width, button_gap, group_gaps = plan(smallest(set()), set())
            sizes = self._toolbar_sizes(icon_only)
            for n in visible:
                if n in icon_only:
                    button_width[n] = sizes[n][1]
            group_gaps[-1] += width - sum(button_width.values()) - sum(button_gap.values()) - sum(group_gaps)
        else:
            sizes, button_width, button_gap, group_gaps = plan(width, icon_only)
        if icon_only != getattr(self, '_toolbar_icon_set', None):
            self._set_icon_buttons(icon_only)
        for item, size in zip(self._toolbar_separator_items, group_gaps):
            if item.get_size_request()[0] != size:
                item.set_size_request(size, -1)
        for name, item in self.toolbar_buttons.items():
            margin = button_gap.get(name, 0)
            want = button_width[name] + margin if name in visible else -1
            if item.get_child().get_margin_end() != margin:
                item.get_child().set_margin_end(margin)
            if item.get_size_request()[0] != want:
                item.set_size_request(want, -1)
            # The extra room goes to the left and right edge, from TOOLBAR_MIN_EXTRA to
            # TOOLBAR_EXTRA at the same rate; beyond that (Edit, Duplicate, Remove at full size)
            # the label is centered between the icon and the right edge, as at 863011e.
            # Icon-only buttons stay centered.
            natural = self._toolbar_naturals['labels'][name]
            if name in self.LABEL_FORMS:
                # the short text when the long one does not fit
                long_text, short_text = self.LABEL_FORMS[name]
                short = name in visible and button_width[name] < natural + sum(self.TOOLBAR_MIN_EXTRA)
                if short:
                    natural = self._toolbar_naturals['labels'][f'{name}|{short_text}']
                if item.get_label() != (short_text if short else long_text):
                    item.set_label(short_text if short else long_text)
            content = item.get_child().get_child()
            if content is not None:
                left = right = 0
                if name not in icon_only and name in visible:
                    room = button_width[name] - natural
                    low, high = sum(self.TOOLBAR_MIN_EXTRA), sum(self.TOOLBAR_EXTRA)
                    t = max(0.0, min(1.0, (room - low) / (high - low)))
                    left = self.TOOLBAR_MIN_EXTRA[0] + round(t * (self.TOOLBAR_EXTRA[0] - self.TOOLBAR_MIN_EXTRA[0]))
                    right = min(room - left, self.TOOLBAR_MIN_EXTRA[1]
                                + round(t * (self.TOOLBAR_EXTRA[1] - self.TOOLBAR_MIN_EXTRA[1])))
                if content.get_margin_start() != left:
                    content.set_margin_start(left)
                if content.get_margin_end() != right:
                    content.set_margin_end(right)
        # Wider than computed: the measured widths are stale (font or scale changed without a
        # signal); measure once more on the next layout
        planned = sum(item.get_size_request()[0] for item in self.toolbar_buttons.values() if item.get_visible()) \
            + sum(group_gaps)
        if self.toolbar.get_preferred_width()[1] > planned + 4 and not getattr(self, '_toolbar_rechecked', False):
            self._toolbar_rechecked = True
            self._remeasure_toolbar()
        else:
            self._toolbar_rechecked = False

    # Gaps (smallest, full size): after each button, and between groups (the separators); full
    # size as at 863011e
    BUTTON_GAP = (4, 6)
    GROUP_GAP = (12, 21)

    def _toolbar_sizes(self, icon_only):
        """{button: (smallest, full size)}, with the buttons in icon_only as icons only: smallest
        is the content (with the short text, if any) plus TOOLBAR_MIN_EXTRA; full size the content
        plus TOOLBAR_EXTRA, or for buttons with their label the widest of their width_like texts"""
        if icon_only is True:
            icon_only = set(self.toolbar_buttons)
        elif not icon_only:
            icon_only = set()
        labels, icons = self._toolbar_naturals['labels'], self._toolbar_naturals['icons']
        naturals = {n: (icons if n in icon_only else labels)[n] for n in self.toolbar_buttons}
        full = {n: w + sum(self.TOOLBAR_EXTRA) for n, w in naturals.items()}
        smallest = {n: w + sum(self.TOOLBAR_MIN_EXTRA) for n, w in naturals.items()}
        for name, spec in self.TOOLBAR_BUTTONS.items():
            if name in icon_only:
                continue
            if spec.width_like:
                width = max(labels[f'{name}|{text}'] for text in spec.width_like) + sum(self.TOOLBAR_EXTRA)
                # never below what the button needs at its smallest
                full[name] = max(width, smallest[name])
            if spec.texts:
                smallest[name] = labels[f'{name}|{spec.texts[1]}'] + sum(self.TOOLBAR_MIN_EXTRA)
        return {n: (smallest[n], full[n]) for n in naturals}

    def _fit_to_screen(self):
        """Open as wide as the toolbar and 420 px tall, but never larger than the screen"""
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        if monitor is None:
            return
        area = monitor.get_workarea()
        # the window takes the toolbar's natural width, at most the screen's
        self.toolbar_scroll.set_max_content_width(area.width - 2 * self.get_border_width() - 40)
        self.set_default_size(-1, min(420, area.height - 80))

    def on_window_delete(self, widget, event):
        """Handle window close - hide instead of quit when using indicator"""
        if self.app_indicator:
            self.hide()
            return True  # Prevent window destruction
        else:
            # Keep the window open when the user cancels quitting
            return not self.on_quit(widget)

    def _row_values(self, config):
        forwards = config.get('forwards', [])
        if forwards:
            # Show first local port + count
            local_port = f"{forwards[0].get('local_port', '-')} (+{len(forwards)-1})"
        else:
            local_port = config.get('local_port', '-')
        user = config.get('ssh_user')
        ssh_host = f"{user}@{config.get('ssh_host')}" if user else config.get('ssh_host', '')
        status, status_color, message = self._status(config)
        return [config.get('name', ''),
                config.get('type', 'local').capitalize(),
                ssh_host,
                local_port,
                status,
                status_color,
                message,
                config,
                status in ON_STATUSES,
                normalize_hex(config.get('color')) or COLOR_DIM]

    def refresh_tunnel_list(self):
        """Refresh the tunnel list view, keeping the selection"""
        selected = self._selected_config()
        selected_id = selected.get('id') if selected else None
        self.tunnel_store.clear()
        for config in self.tunnels_config + self.external_configs:
            treeiter = self.tunnel_store.append(self._row_values(config))
            if selected_id and config.get('id') == selected_id:
                self.tunnel_view.get_selection().select_iter(treeiter)

    def update_status(self):
        """Update tunnel status and messages in the list; notify when a tunnel turns Stopped"""
        self.site_history.save_if_dirty()
        if self.tunnel_manager.sites is not None and self.site_history.needs_refresh():
            self.refresh_direct_hosts()
        last = self.__dict__.setdefault('_last_status', {})
        for row in self.tunnel_store:
            status, status_color, message = self._status(row[7])
            tunnel_id = row[7].get('id')
            if status == "Stopped" and tunnel_id in last and last[tunnel_id] != "Stopped":
                desktop_notify(f"Tunnel '{row[7].get('name', '')}' stopped",
                               message or "The connection went down")
            last[tunnel_id] = status
            switch_on = status in ON_STATUSES
            if (row[4], row[5], row[6], row[8]) != (status, status_color, message, switch_on):
                row[4], row[5], row[6], row[8] = status, status_color, message, switch_on
        if len(last) > len(self.tunnel_store):
            # forget tunnels that left the list
            listed = {row[7].get('id') for row in self.tunnel_store}
            for tunnel_id in [k for k in last if k not in listed]:
                del last[tunnel_id]
        return True

    def _sample_traffic(self):
        manager = self.tunnel_manager
        ports = {}
        for config in self.tunnels_config + self.external_configs:
            process = manager.tunnels.get(config.get('id'))
            if process is not None and process.poll() is None:
                ports[process.pid] = tunnel_port(config)
        for entry in manager.scanner.external_tunnels(manager.own_pids()):
            ports.setdefault(entry['pid'], entry['port'])
        totals = ssh_traffic(ports) if ports else {}
        if totals is not None:  # keep the history when ss failed this time
            self.traffic.record(totals)
        return True

    def _status(self, config):
        """tunnel_manager.status, with "New" in the message of an outside tunnel nobody acknowledged"""
        status, status_color, message = self.tunnel_manager.status(config)
        if status == "External" and self._new_external_key(config):
            message = f"New: {message}"
        elif config.get('external') and status == "Offline" and not message:
            message = "opened outside the app earlier this session; the switch starts it from the app"
        return status, status_color, message

    def _new_external_key(self, config):
        """(port, pid) of the outside ssh process on this tunnel's port when nobody acknowledged
        it yet, else None"""
        if self.tunnel_manager.status(config)[0] != "External":
            return None
        port = tunnel_port(config)
        owner = self.tunnel_manager.port_owner(port) or {}
        key = (port, owner.get('pid', 0))
        return None if key in self.acknowledged else key

    def _save_acknowledged(self):
        self.settings.set('acknowledged_external', sorted([port, pid] for port, pid in self.acknowledged))

    def _selected_config(self):
        if not hasattr(self, 'tunnel_view'):
            return None
        model, treeiter = self.tunnel_view.get_selection().get_selected()
        return model[treeiter][7] if treeiter else None

    def auto_colors(self):
        """Settings > Generate colors (on by default)"""
        return bool(self.settings.get('auto_colors', True))

    def set_auto_colors(self, on):
        self.settings.set('auto_colors', bool(on))

    def _new_tunnel_color(self):
        """Color for a tunnel you create, import or add to the list"""
        if self.auto_colors():
            return ConfigManager.new_tunnel_fields(self.tunnels_config)['color']
        return PLAIN_NEW_COLOR

    def _external_color(self, session):
        """Color for a tunnel opened outside the app"""
        if self.auto_colors():
            # random, not too dark or light, away from the colors in use
            return random_tunnel_color([c.get('color') for c in self.tunnels_config + session])
        return PLAIN_EXTERNAL_COLOR

    def _tunnels_changed(self):
        # imported tunnels come without a color
        for config in self.tunnels_config:
            if not normalize_hex(config.get('color')):
                config['color'] = self._new_tunnel_color()
        self.config_manager.save_tunnels(self.tunnels_config)
        if self.app_indicator:
            self.app_indicator.update_menu()
        else:
            self.refresh_tunnel_list()

    def window_select(self, tunnel_id):
        for row in self.tunnel_store:
            if row[7].get('id') == tunnel_id:
                self.tunnel_view.get_selection().select_iter(row.iter)

    def on_switch_toggled(self, renderer, path):
        """Switch in the list starts or stops that row's tunnel"""
        self.tunnel_view.get_selection().select_path(path)
        if self.tunnel_store[path][8]:
            self.on_stop_tunnel(None)
        else:
            self.on_start_tunnel(None)

    def on_row_activated(self, view, path, column):
        """Enter on a row opens Edit; mouse double-clicks are handled in on_list_button_press"""
        if column is not self.switch_column:
            self.tunnel_view.get_selection().select_path(path)
            self.on_edit_tunnel(None)

    def _info_cell(self, _column, cell, model, treeiter, _data):
        path = model.get_path(treeiter)
        hover_path, on_icon = self._hover
        selected = self.tunnel_view.get_selection().path_is_selected(path)
        # hovered colors under the pointer and while the icon's info panel is open
        lit = (on_icon and hover_path == path.to_string()) or model[treeiter][7].get('id') == self._info_open
        cell.set_property('pixbuf', info_icon_pixbuf((selected, lit)))

    def _set_hover(self, path, on_icon):
        if (path, on_icon) != self._hover:
            self._hover = (path, on_icon)
            self.tunnel_view.queue_draw()
        return False

    def _on_list_motion(self, view, event):
        hit = view.get_path_at_pos(int(event.x), int(event.y))
        return self._set_hover(hit[0].to_string() if hit else None, bool(hit) and hit[1] is self.info_column)

    def show_info(self, path):
        """Usage of the tunnel on this row, in a popover next to its info icon"""
        view = self.tunnel_view
        area = view.get_cell_area(path, self.info_column)
        x, y = view.convert_bin_window_to_widget_coords(area.x, area.y)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = x, y, area.width, area.height
        config = self.tunnel_store[path][7]
        popover = TunnelInfoPopover(self, config, rect)
        self._info_open = config.get('id')
        popover.connect("closed", self._on_info_closed, config.get('id'))
        view.queue_draw()
        return popover

    def _on_info_closed(self, _popover, tunnel_id):
        if self._info_open == tunnel_id:
            self._info_open = None
            self.tunnel_view.queue_draw()

    def _on_query_tooltip(self, view, x, y, keyboard, tooltip):
        """The info icon: a short usage summary; elsewhere on a row: its message"""
        found, x, y, model, path, treeiter = view.get_tooltip_context(x, y, keyboard)
        if not found:
            return False
        # x and y are bin window coordinates here
        hit = view.get_path_at_pos(x, y) if not keyboard else None
        if hit and hit[1] is self.info_column:
            texts = usage_texts(self, model[treeiter][7])
            lines = [f"<b>Open for</b>  {texts['open']}"]
            if texts['open'] != "Not open":
                lines += [f"<b>Routing now</b>  {GLib.markup_escape_text(texts['routing'])}"
                          + (f" ({GLib.markup_escape_text(texts['clients'])})" if texts['clients'] else ""),
                          f"<b>Traffic total</b>  {texts['traffic']}",
                          f"<b>{texts['recent_title']}</b>  {texts['recent']}"]
            lines.append('<span size="small">Click for more</span>')
            tooltip.set_markup("\n".join(lines))
            view.set_tooltip_cell(tooltip, path, self.info_column, None)
            return True
        message = model[treeiter][6]
        if not message:
            return False
        tooltip.set_text(message)
        view.set_tooltip_row(tooltip, path)
        return True

    def on_list_button_press(self, view, event):
        """A click on the row that is already selected opens Edit; only the switch toggles"""
        if event.button != 1:
            return False
        if event.type != Gdk.EventType.BUTTON_PRESS:
            # GTK's own double-click would activate the row a second time
            return True
        hit = view.get_path_at_pos(int(event.x), int(event.y))
        if not hit:
            # Empty space below the last tunnel: deselect
            view.get_selection().unselect_all()
            return True
        if hit[1] is self.switch_column:
            return False
        if hit[1] is self.info_column:
            view.get_selection().select_path(hit[0])
            self.show_info(hit[0])
            return True
        selected = self._selected_config()
        clicked = self.tunnel_store[hit[0]][7]
        if selected is not None and selected.get('id') == clicked.get('id'):
            GLib.idle_add(lambda: self.on_edit_tunnel(None) and False)
            return True
        return False

    def on_add_tunnel(self, widget, prefill=None, tint_row_hint=None):
        """Add a new tunnel configuration"""
        dialog = TunnelDialog(self, prefill, self.color_memory, tint_row_hint)
        if not prefill or not prefill.get('color'):
            dialog.set_color(self._new_tunnel_color())
        if dialog.run_until_valid() == Gtk.ResponseType.OK:
            data = dialog.get_data()
            data['id'] = ConfigManager.new_tunnel_fields(self.tunnels_config)['id']
            self.color_memory.remember(data['color'], dialog.tint_row)
            self.tunnels_config.append(data)
            self._tunnels_changed()
            self.show_message("Tunnel configuration added")

        dialog.destroy()

    def _next_free_port(self, port):
        """port, or the first higher one not used by a tunnel or a listening socket"""
        try:
            candidate = int(port)
        except (TypeError, ValueError):
            return port
        used = {tunnel_port(c) for c in self.tunnels_config} | set(self.tunnel_manager.scanner.listeners())
        while str(candidate) in used and candidate < 65535:
            candidate += 1
        return str(candidate)

    def on_duplicate_tunnel(self, widget):
        """Open Add prefilled with the selected tunnel, a free port and a lighter or darker color"""
        config = self._selected_config()
        if not config or config.get('external'):
            return
        copy = json.loads(json.dumps(config))
        copy.pop('id', None)
        copy['name'] = f"{config.get('name', '')} (copy)"
        if copy.get('type') != 'remote' and not copy.get('forwards'):
            copy['local_port'] = self._next_free_port(copy.get('local_port'))
        base = normalize_hex(config.get('color')) or TUNNEL_PALETTE[0]
        row = self.color_memory.row_for(base)
        # The neighbouring tint in the same row: darker for the light half, lighter for the dark half
        slot = row.index(base)
        copy['color'] = row[slot + 1] if slot < MIDDLE_TINT + 1 else row[slot - 1]
        self.on_add_tunnel(None, prefill=copy, tint_row_hint=row)

    def on_edit_tunnel(self, widget):
        """Edit selected tunnel; a running tunnel is restarted with the new settings"""
        config = self._selected_config()
        if not config:
            self.show_error("Please select a tunnel to edit")
            return
        if config.get('external'):
            self.on_edit_look(None)
            return

        dialog = TunnelDialog(self, config, self.color_memory)
        if dialog.run_until_valid() == Gtk.ResponseType.OK:
            new_data = dialog.get_data()
            self.color_memory.remember(new_data['color'], dialog.tint_row)
            tunnel_id = config.get('id')
            was_running = self.tunnel_manager.is_running(tunnel_id)
            if was_running:
                self.tunnel_manager.stop_tunnel(tunnel_id)
            for i, c in enumerate(self.tunnels_config):
                if c.get('id') == tunnel_id:
                    self.tunnels_config[i] = new_data
                    break
            self.tunnel_manager.scanner._stamp = 0.0
            if was_running:
                self.tunnel_manager.start_tunnel(tunnel_id, new_data)
            self._tunnels_changed()
            self.show_message("Tunnel configuration updated"
                              + (" and restarted" if was_running else ""))

        dialog.destroy()

    def on_remove_tunnel(self, widget):
        """Remove selected tunnel configuration"""
        config = self._selected_config()
        if not config:
            self.show_error("Please select a tunnel to remove")
            return
        if config.get('external'):
            return
        tunnel_id = config.get('id')
        running = self.tunnel_manager.is_running(tunnel_id)
        ask = Gtk.MessageDialog(parent=self._top_window(), flags=0, message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.NONE, text=f"Remove tunnel '{config.get('name', '')}'?")
        ask.format_secondary_text(("The tunnel is running and is stopped first. " if running else "")
                                  + "Its settings are deleted; this cannot be undone.")
        ask.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Remove", Gtk.ResponseType.OK)
        ask.set_default_response(Gtk.ResponseType.CANCEL)
        answer = ask.run()
        ask.destroy()
        if answer != Gtk.ResponseType.OK:
            return
        if running:
            self.tunnel_manager.stop_tunnel(tunnel_id)
        self.tunnels_config = [c for c in self.tunnels_config if c.get('id') != tunnel_id]
        self._tunnels_changed()
        self.show_message(f"Tunnel '{config.get('name')}' removed")

    def on_start_tunnel(self, widget):
        """Start selected tunnel"""
        config = self._selected_config()
        if not config:
            self.show_error("Please select a tunnel to start")
            return
        success, message = self.tunnel_manager.start_tunnel(config.get('id'), config)
        if success:
            self.show_message(f"Tunnel '{config.get('name')}' started")
        else:
            self.show_message(f"Tunnel '{config.get('name')}' not started: {message}")
        self.update_status()
        if self.app_indicator:
            self.app_indicator.update_menu_status()

    def on_stop_tunnel(self, widget):
        """Stop selected tunnel, also when it was opened outside the app"""
        config = self._selected_config()
        if not config:
            self.show_error("Please select a tunnel to stop")
            return
        tunnel_id = config.get('id')
        if self.tunnel_manager.is_running(tunnel_id):
            self.tunnel_manager.stop_tunnel(tunnel_id)
            self.show_message(f"Tunnel '{config.get('name')}' stopped")
        elif self.tunnel_manager.status(config)[0] == "External":
            self.stop_external(config)
        else:
            self.tunnel_manager.stop_tunnel(tunnel_id)
            self.show_message(f"Tunnel '{config.get('name')}' is offline")
        self.tunnel_manager.scanner._stamp = 0.0
        self.update_status()
        if self.app_indicator:
            self.app_indicator.update_menu_status()

    def stop_external(self, config):
        """Ask, then close a tunnel port that an ssh process outside the app holds; True when closed"""
        port = tunnel_port(config)
        owner = self.tunnel_manager.port_owner(port) or {}
        command = ' '.join(PortScanner.cmdline(owner.get('pid', 0)))
        dialog = Gtk.MessageDialog(parent=self._top_window(), flags=0, message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.YES_NO,
            text=f"Port {port} was opened outside this app. Stop it?")
        dialog.format_secondary_text(
            f"pid {owner.get('pid')}: {command}\n\n"
            "If this is an interactive ssh session, stopping it closes that session too. "
            "A shared ControlMaster connection only gets this port cancelled.")
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.YES:
            return False
        success, message = self.tunnel_manager.stop_external(config)
        if success:
            self.show_message(message)
        else:
            self.show_error(message)
        return success

    def on_start_all(self, widget):
        started = 0
        for config in self.tunnels_config:
            tunnel_id = config.get('id')
            if self.tunnel_manager.status(config)[0] in ON_STATUSES:
                continue
            if self.tunnel_manager.start_tunnel(tunnel_id, config)[0]:
                started += 1
        self.show_message(f"Started {started} tunnel(s)")
        self.update_status()
        if self.app_indicator:
            self.app_indicator.update_menu_status()

    def on_stop_all(self, widget):
        for config in self.tunnels_config + self.external_configs:
            self.tunnel_manager.stop_tunnel(config.get('id'))
        self.tunnel_manager.scanner._stamp = 0.0
        self.show_message("Stopped all tunnels started by this app")
        self.update_status()
        if self.app_indicator:
            self.app_indicator.update_menu_status()

    @staticmethod
    def _config_from_external(entry):
        """Tunnel settings for an ssh tunnel opened outside the app (PortScanner.external_tunnels entry)"""
        return {
            'name': f"{entry['host']} :{entry['port']}",
            'type': entry['type'],
            'ssh_user': entry['user'],
            'ssh_host': entry['host'],
            'ssh_port': entry['ssh_port'],
            'local_port': entry['port'],
            'remote_host': entry['remote_host'],
            'remote_port': entry['remote_port'],
        }

    def auto_scan(self):
        """List tunnels opened outside the app while they are open; count the ones nobody acknowledged"""
        found = self.tunnel_manager.scanner.external_tunnels(self.tunnel_manager.own_pids())
        open_keys = {(e['port'], e['pid']) for e in found}
        if self.acknowledged - open_keys:
            # closed since: a new ssh process on that port is new again
            self.acknowledged &= open_keys
            self._save_acknowledged()

        known_ports = {tunnel_port(c) for c in self.tunnels_config}
        # a saved tunnel took the port of a session tunnel that is not running here: drop the latter
        session = [c for c in self.external_configs
                   if tunnel_port(c) not in known_ports or self.tunnel_manager.is_running(c['id'])]
        changed = len(session) != len(self.external_configs)
        by_port = {tunnel_port(c): c for c in session}
        for entry in found:
            if entry['port'] in known_ports:
                continue
            fields = self._config_from_external(entry)
            config = by_port.get(entry['port'])
            if config is None:
                fields.update(id=ConfigManager.new_tunnel_fields(self.tunnels_config)['id'], external=True,
                              color=self._external_color(session))
                session.append(fields)
                by_port[entry['port']] = fields
                changed = True
            elif any(config.get(k) != v for k, v in fields.items() if k != 'name'):
                # another ssh process opened the port: describe that one, and rename it unless
                # the name is not the one the app made up
                if config.get('name') != self._config_from_external(
                        {**entry, 'host': config.get('ssh_host', '')})['name']:
                    fields.pop('name')
                config.update(fields)
                changed = True
        if changed:
            self._set_session_tunnels(session)

        self.new_external = [e for e in found if (e['port'], e['pid']) not in self.acknowledged]
        self.outside_count = len(self.new_external)
        self.on_selection_changed()
        return True

    def _set_session_tunnels(self, session):
        self.external_configs = session
        self.session_tunnels.save(session)
        self.refresh_tunnel_list()
        if self.app_indicator is not None and getattr(self.app_indicator, 'menu', None) is not None:
            self.app_indicator.build_menu()

    def acknowledge_all_external(self, widget=None):
        """Every tunnel opened outside the app that is open now stops counting in the tray badge"""
        found = self.tunnel_manager.scanner.external_tunnels(self.tunnel_manager.own_pids())
        self.acknowledged.update((e['port'], e['pid']) for e in found)
        self._save_acknowledged()
        self._after_acknowledge()

    def _after_acknowledge(self):
        self.auto_scan()
        self.update_status()
        if self.app_indicator:
            self.app_indicator.update_menu_status()

    def on_acknowledge_external(self, widget, config=None):
        """The outside tunnel (default: the selected one) stops counting in the tray badge while its
        ssh process runs"""
        config = config or self._selected_config()
        key = self._new_external_key(config) if config else None
        if not key:
            return
        self.acknowledged.add(key)
        self._save_acknowledged()
        self._after_acknowledge()
        self.show_message(f"Acknowledged '{config.get('name')}'")

    def on_close_external(self, widget, config=None):
        """Close a session tunnel (default: the selected one; asks first when an ssh process outside
        the app holds it) and take it out of the list"""
        config = config or self._selected_config()
        if not config or not config.get('external'):
            return
        tunnel_id = config['id']
        if self.tunnel_manager.status(config)[0] == "External":
            if not self.stop_external(config):
                return
        elif self.tunnel_manager.is_running(tunnel_id) or tunnel_id in self.tunnel_manager.wanted:
            self.tunnel_manager.stop_tunnel(tunnel_id)
        self.tunnel_manager.scanner._stamp = 0.0
        self.tunnel_manager.wanted.discard(tunnel_id)
        self._set_session_tunnels([c for c in self.external_configs if c.get('id') != tunnel_id])
        self.show_message(f"Closed and removed '{config.get('name')}'")
        self.auto_scan()
        self.update_status()
        if self.app_indicator:
            self.app_indicator.update_menu_status()

    def on_edit_look(self, widget):
        """Name and color of the selected outside tunnel; its connection stays as it is"""
        config = self._selected_config()
        if not config or not config.get('external'):
            return
        dialog = TunnelDialog(self, config, self.color_memory, look_only=True)
        if dialog.run_until_valid() == Gtk.ResponseType.OK:
            data = dialog.get_data()
            self.color_memory.remember(data['color'], dialog.tint_row)
            config['name'], config['color'] = data['name'], data['color']
            self._set_session_tunnels(list(self.external_configs))
            self.window_select(config['id'])
            self.show_message(f"Updated the look of '{config['name']}'")
        dialog.destroy()

    def on_keep_external(self, widget):
        """Save the selected outside tunnel as a permanent entry"""
        config = self._selected_config()
        if not config or not config.get('external'):
            return
        # same id and color: a tunnel the app runs for this entry keeps running
        saved = {k: v for k, v in config.items() if k != 'external'}
        if not self.auto_colors():
            saved['color'] = PLAIN_NEW_COLOR
        if saved['type'] == 'local' and not saved['remote_host']:
            self.tunnel_manager.messages[saved['id']] = \
                "remote host/port unknown (shared ssh connection), set them via Edit"
        key = self._new_external_key(config)
        if key:
            self.acknowledged.add(key)
            self._save_acknowledged()
        self.tunnels_config.append(saved)
        self.external_configs = [c for c in self.external_configs if c.get('id') != config.get('id')]
        self.session_tunnels.save(self.external_configs)
        self._tunnels_changed()
        self.window_select(saved['id'])
        self._after_acknowledge()
        self.show_message(f"Saved '{saved['name']}' as a tunnel")

    # The toolbar, in groups (a separator between groups); see ToolbarButton
    TOOLBAR = (
        (ToolbarButton("New", "list-add-symbolic", "neutral", "on_add_tunnel", icon_step=1),
         # Edit, Duplicate and Remove keep their width of 863011e, set by the texts "Add to list"
         # and "Close and remove" (earlier names of Add and Close & remove); the outside tunnel
         # buttons in their place get the same, except Acknowledge (too long for Edit's width)
         ToolbarButton("Edit", "document-edit-symbolic", "neutral", "on_edit_tunnel",
                       place="edit", width_like=("Edit", "Add to list"), needs_selection=True),
         ToolbarButton("Duplicate", "edit-copy-symbolic", "neutral", "on_duplicate_tunnel",
                       "Copy the selected tunnel into a new one", place="duplicate",
                       width_like=("Duplicate", "Acknowledge", "Edit look"), needs_selection=True),
         ToolbarButton("Remove", "user-trash-symbolic", "danger", "on_remove_tunnel",
                       place="remove", width_like=("Remove", "Close and remove"), needs_selection=True),
         # shown in place of Edit, Duplicate and Remove while an outside tunnel is selected
         ToolbarButton("Acknowledge", "object-select-symbolic", "warning", "on_acknowledge_external",
                       "Mark it as seen: it no longer counts in the tray badge while this ssh process runs",
                       texts=("Acknowledge", "Ack"), place="edit", shows_for="new"),
         ToolbarButton("Edit look", "applications-graphics-symbolic", "neutral", "on_edit_look",
                       "Change the name and color; the connection itself stays as the ssh process opened it",
                       place="edit", shows_for="acknowledged", width_like=("Edit", "Add to list")),
         ToolbarButton("Add", "list-add-symbolic", "neutral", "on_keep_external",
                       "Save this tunnel, opened outside the app, as a permanent entry",
                       texts=("Add to list", "Add"), place="duplicate", shows_for="outside",
                       width_like=("Duplicate", "Acknowledge", "Edit look")),
         ToolbarButton("Close & remove", "window-close-symbolic", "danger", "on_close_external",
                       "Close this tunnel and take it out of the list", place="remove",
                       shows_for="outside", width_like=("Remove", "Close and remove"))),
        (ToolbarButton("Start all", "media-skip-forward-symbolic", "success", "on_start_all",
                       "Start every tunnel that is not open yet"),
         ToolbarButton("Stop all", "process-stop-symbolic", "danger", "on_stop_all",
                       "Stop every tunnel started by this app"),
         ToolbarButton("Start", "media-playback-start-symbolic", "success", "on_start_tunnel",
                       needs_selection=True),
         ToolbarButton("Stop", "media-playback-stop-symbolic", "danger", "on_stop_tunnel",
                       needs_selection=True)),
        (ToolbarButton("Terminal", "utilities-terminal-symbolic", "neutral", "on_open_terminal",
                       "Open an ssh session to this host in the default terminal", needs_selection=True),
         ToolbarButton("Mount", "folder-remote-symbolic", "neutral", "on_mount_remote",
                       "Mount this host's files (from /) under ~/mnt with sshfs, to open them like local folders",
                       needs_selection=True)),
        (ToolbarButton("Settings", "emblem-system-symbolic", "neutral", "on_open_settings",
                       "Import, export, ZeroOmega and site history", icon_step=1),),
    )

    @classmethod
    def _derive_toolbar(cls):
        """The tables the toolbar code uses, from TOOLBAR"""
        specs = [spec for group in cls.TOOLBAR for spec in group]
        cls.TOOLBAR_BUTTONS = {spec.key: spec for spec in specs}
        places = {}
        for spec in specs:
            if spec.place:
                places.setdefault(spec.place, []).append(spec)
        # (the saved tunnel button, the buttons that can take its place), per place
        cls.SWAPPED_BUTTONS = tuple(
            (next(s.key for s in members if s.shows_for == 'saved'),
             tuple(s.key for s in members if s.shows_for != 'saved')) for members in places.values())

        def shown(kind):
            return tuple(next(s.key for s in members
                              if s.shows_for == kind or (s.shows_for == 'outside' and kind != 'saved'))
                         for members in places.values())
        # the buttons in the places per selection: saved, new outside, acknowledged outside tunnel
        cls.SHOWN_FOR = {kind: shown(kind) for kind in ('saved', 'new', 'acknowledged')}
        cls.BUTTON_SETS = tuple(cls.SHOWN_FOR.values())
        # buttons with a long and a short text
        cls.LABEL_FORMS = {spec.key: spec.texts for spec in specs if spec.texts}
        # icon-only buttons per step; None: all of them
        steps = sorted({spec.icon_step for spec in specs})
        cls.ICON_STEPS = tuple(tuple(s.key for s in specs if s.icon_step <= step)
                               for step in steps[:-1]) + (None,)
        cls.SELECTION_BUTTONS = tuple(spec.key for spec in specs if spec.needs_selection)

    def on_selection_changed(self, selection=None):
        selected = self._selected_config()
        external = bool(selected and selected.get('external'))
        for name in self.SELECTION_BUTTONS:
            self.toolbar_buttons[name].set_sensitive(selected is not None)
        # an outside tunnel: the buttons for a new one until it is acknowledged
        new = external and self._new_external_key(selected) is not None
        shown = self.SHOWN_FOR[('new' if new else 'acknowledged') if external else 'saved']
        changed = False
        for saved, outsides in self.SWAPPED_BUTTONS:
            for name in (saved,) + outsides:
                visible = name in shown
                if self.toolbar_buttons[name].get_visible() != visible:
                    self.toolbar_buttons[name].set_visible(visible)
                    changed = True
        if changed and self._toolbar_naturals is not None:
            self._layout_toolbar()


    # Choices in the dialog for Terminal on a tunnel that is not open
    TERMINAL_SESSION, TERMINAL_TUNNEL, TERMINAL_BOTH = 1, 2, 3

    def _scheduled_update_check(self):
        last = self.settings.get('last_update_check', 0)
        if time.time() - last >= UPDATE_CHECK_SECONDS:
            self.settings.set('last_update_check', int(time.time()))
            threading.Thread(target=self._background_update_check, daemon=True).start()
        GLib.timeout_add_seconds(3600, self._scheduled_update_check)
        return False

    def _background_update_check(self):
        try:
            info = check_for_update()
        except OSError:
            return
        if info['available'] and self.settings.get('notified_update') != info['id']:
            self.settings.set('notified_update', info['id'])
            GLib.idle_add(lambda: desktop_notify(
                "Update available",
                (f"{info['message']} ({info['date']}). " if info['message'] else "")
                + "Install it under Settings \u2192 Search for updates.") and False)

    def on_check_updates(self, parent):
        """Check master in the background and offer to install a newer version"""
        progress = Gtk.MessageDialog(parent=parent, flags=0, message_type=Gtk.MessageType.INFO,
                                     buttons=Gtk.ButtonsType.CANCEL, text="Searching for updates\u2026")
        result = {}

        def work():
            try:
                result['info'] = check_for_update()
            except OSError as e:
                result['error'] = str(e)
            GLib.idle_add(lambda: progress.response(Gtk.ResponseType.OK) and False)
        threading.Thread(target=work, daemon=True).start()
        if progress.run() != Gtk.ResponseType.OK:
            progress.destroy()
            return
        progress.destroy()
        if 'error' in result:
            self.show_error(f"Could not check for updates: {result['error']}")
            return
        info = result['info']
        if not info['available']:
            done = Gtk.MessageDialog(parent=parent, flags=0, message_type=Gtk.MessageType.INFO,
                                     buttons=Gtk.ButtonsType.OK, text="You have the latest version")
            done.format_secondary_text(f"Same as {UPDATE_REPO} {UPDATE_BRANCH}"
                                       + (f", last change {info['date']}." if info['date'] else "."))
            done.run()
            done.destroy()
            return
        ask = Gtk.MessageDialog(parent=parent, flags=0, message_type=Gtk.MessageType.QUESTION,
                                buttons=Gtk.ButtonsType.NONE, text="A newer version is available")
        ask.format_secondary_text(
            (f"Latest change ({info['date']}): {info['message']}\n\n" if info['message'] else "")
            + "Installing replaces the app with the version on master and restarts it; running "
              "tunnels are switched on again.")
        ask.add_buttons("Later", Gtk.ResponseType.CANCEL, "Install update", Gtk.ResponseType.OK)
        ask.set_default_response(Gtk.ResponseType.OK)
        answer = ask.run()
        ask.destroy()
        if answer != Gtk.ResponseType.OK:
            return
        ok, message = install_update(gui=True, ref=info.get('ref'))
        if not ok:
            self.show_error(message)
            return
        self.restart_app()

    def restart_app(self):
        """Start the installed version again with the running tunnels, then quit this one"""
        running = [c.get('id') for c in self.tunnels_config + self.external_configs
                   if self.tunnel_manager.is_running(c.get('id'))]
        self.tunnel_manager.cleanup()
        args = [sys.executable, installed_script()] + [a for a in sys.argv[1:] if a == '--no-indicator']
        if running:
            args += ['--start-tunnels', ','.join(running)]
        subprocess.Popen(args, start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.site_history.save_if_dirty()
        # An open dialog runs its own loop, which would keep this instance (and its tray icon)
        # alive next to the new one: cancel the dialogs, quit, and exit for sure after 3 seconds
        for popup in reversed(list(_POPUPS)):
            popup.response(Gtk.ResponseType.CANCEL)
        for window in Gtk.Window.list_toplevels():
            if isinstance(window, Gtk.Dialog) and window.get_visible():
                window.response(Gtk.ResponseType.CANCEL)
        GLib.timeout_add_seconds(3, lambda: os._exit(0))
        Gtk.main_quit()

    def _top_window(self):
        """Innermost open popup, so dialogs open on top of it instead of behind it"""
        return _POPUPS[-1] if _POPUPS else self

    def on_open_settings(self, button):
        SettingsDialog(self).run_and_close()

    def _sync_browsers(self):
        """Detected browsers. While tracking is on, a browser installed later starts excluded
        until the user enables it."""
        found = detected_browsers()
        if self.tunnel_manager.sites is not None:
            known = set(self.settings.get('known_browsers', []))
            new = [name for name in found if name not in known]
            if new:
                excluded = set(self.settings.get('excluded_browsers', [])) | set(new)
                self.settings.set('excluded_browsers', sorted(excluded))
                self.settings.set('known_browsers', sorted(known | set(new)))
                self.show_message("New browser found, not used until you enable it under "
                                  "Settings \u2192 Browsers for direct sites: " + ", ".join(new))
        return found

    def set_browser(self, name, enabled):
        excluded = set(self.settings.get('excluded_browsers', []))
        if enabled:
            excluded.discard(name)
        else:
            excluded.add(name)
        self.settings.set('excluded_browsers', sorted(excluded))

    TRACKING_NOTE = (
        "Site tracking does NOT track your browsing. When a tunnel opens a connection, ssh names "
        "the host; the app turns that into an auto switch wildcard for the tunnel (for example "
        "*.dri.example.com for \u201cDRI prod\u201d) and stores only that wildcard, in rules.json "
        "on this computer. Sites, pages, paths and times are never stored.\n\n"
        "To keep a tunnel's wildcard away from sites you open without a tunnel, the app reads "
        "the local history of the browsers checked under Settings \u2192 Browsers for direct "
        "sites, every 30 minutes and at export, and keeps it in memory only. Sites without a "
        "tunnel get no rule: they use ZeroOmega's default.")

    def set_tracking(self, on):
        """Turn site tracking on (after confirmation) or off; returns whether it changed"""
        if on:
            dialog = Gtk.MessageDialog(parent=self._top_window(), flags=0, message_type=Gtk.MessageType.INFO,
                                       buttons=Gtk.ButtonsType.NONE,
                                       text="Track which sites each tunnel is used for?")
            dialog.format_secondary_text(self.TRACKING_NOTE)
            dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                               "Turn on", Gtk.ResponseType.OK)
            confirmed = dialog.run() == Gtk.ResponseType.OK
            dialog.destroy()
            if not confirmed:
                return False
            # Turning tracking on enables every browser installed now
            self.settings.set('excluded_browsers', [])
            self.settings.set('known_browsers', detected_browsers())
        self.settings.set('track_sites', on)
        self.tunnel_manager.sites = self.site_history if on else None
        if on:
            self.refresh_direct_hosts()
        running = any(self.tunnel_manager.is_running(c.get('id')) for c in self.tunnels_config)
        state = "on" if on else "off"
        self.show_message(f"Site tracking {state}" + (
            "; it applies to tunnels started from now on" if running else ""))
        return True

    def set_keep_hosts(self, keep):
        """Store host names per tunnel too (after confirmation), or rules only"""
        if keep:
            dialog = Gtk.MessageDialog(parent=self._top_window(), flags=0, message_type=Gtk.MessageType.QUESTION,
                                       buttons=Gtk.ButtonsType.NONE,
                                       text="Save the host names per tunnel?")
            dialog.format_secondary_text(
                "The app then also stores which host names each tunnel was used for (no pages, "
                "paths or times), in hosts.json on this computer. You can delete single hosts "
                "under Manage site history, and rules can be recomputed from all hosts when "
                "something changes. Without it only the rules are stored; both give the same "
                "rules, but a rule that has to narrow then loses its hosts until they are used "
                "again.")
            dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                               "Save host names", Gtk.ResponseType.OK)
            confirmed = dialog.run() == Gtk.ResponseType.OK
            dialog.destroy()
            if not confirmed:
                return False
        self.settings.set('keep_hosts', keep)
        self.site_history.set_keep_hosts(keep)
        self.show_message("Site history " + ("saved per tunnel" if keep else
                                             "no longer saved; only rules are kept"))
        return True

    def on_manage_site_history(self, item):
        """List the stored hosts per tunnel; selected ones can be deleted"""
        names = {c.get('id'): c.get('name', '') for c in self.tunnels_config}
        dialog = Gtk.Dialog(title="Site history", transient_for=self._top_window())
        dialog.add_buttons(Gtk.STOCK_CLOSE, Gtk.ResponseType.CLOSE)
        dialog.set_default_size(560, 420)
        box = dialog.get_content_area()
        box.set_spacing(8)
        for margin in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{margin}")(12)
        store = Gtk.ListStore(str, str, str)  # tunnel name, host, tunnel id
        for tunnel_id, point in self.site_history.hosts():
            store.append([names.get(tunnel_id, "(removed tunnel)"), point, tunnel_id])
        view = Gtk.TreeView(model=store)
        view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        for title, index in (("Tunnel", 0), ("Host", 1)):
            column = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=index)
            column.set_sort_column_id(index)
            column.set_resizable(True)
            view.append_column(column)
        scrolled = Gtk.ScrolledWindow()
        scrolled.add(view)
        box.pack_start(scrolled, True, True, 0)
        buttons = Gtk.Box(spacing=8, homogeneous=True)
        fill = Gtk.Button(label="Fill from browser history")
        fill.set_tooltip_text("Match the history of the enabled browsers against ZeroOmega's auto "
                              "switch rules, read from the browser, and add the hosts per tunnel")

        def refill():
            store.clear()
            for tunnel_id, point in self.site_history.hosts():
                store.append([names.get(tunnel_id, "(removed tunnel)"), point, tunnel_id])

        def on_fill(_button):
            message = self.fill_site_history()
            refill()
            info = Gtk.MessageDialog(parent=dialog, flags=0, message_type=Gtk.MessageType.INFO,
                                     buttons=Gtk.ButtonsType.OK, text="Fill from browser history")
            info.format_secondary_text(message)
            info.run()
            info.destroy()
        fill.connect("clicked", on_fill)
        delete = Gtk.Button(label="Delete selected")

        def on_delete(_button):
            model, paths = view.get_selection().get_selected_rows()
            for path in reversed(paths):
                self.site_history.remove(model[path][2], model[path][1])
                model.remove(model.get_iter(path))
        delete.connect("clicked", on_delete)
        buttons.pack_start(fill, True, True, 0)
        buttons.pack_start(delete, True, True, 0)
        box.pack_start(buttons, False, False, 0)
        dialog.show_all()
        run_popup(dialog, dialog.get_transient_for())
        dialog.destroy()

    def fill_site_history(self):
        """Retroactive fill: browser-history hosts that ZeroOmega's auto switch sends to a
        profile on one of the tunnels' ports are added to that tunnel. Returns a summary."""
        excluded = self.settings.get('excluded_browsers', [])
        omegas = zeroomega_from_browsers(excluded)
        if not omegas:
            return "ZeroOmega was not found in any enabled Chromium-based browser."
        port_to_tunnel = {str(c.get('local_port')): c.get('id') for c in self.tunnels_config
                          if c.get('type') == 'dynamic'}
        history = browser_history_hosts(excluded)
        found = {}
        for _browser, options in omegas:
            switches = [p.get('name') for k, p in options.items()
                        if k.startswith('+') and isinstance(p, dict)
                        and p.get('profileType') == 'SwitchProfile']
            start = options.get('-startupProfileName') or ''
            entry = start if start in switches else (switches[0] if switches else None)
            if not entry:
                continue
            for host in history:
                profile = omega_profile_for(options, host, entry)
                proxy = (profile or {}).get('fallbackProxy') or {}
                tunnel_id = port_to_tunnel.get(str(proxy.get('port', '')))
                if tunnel_id and proxy.get('host') in ('127.0.0.1', 'localhost', '::1'):
                    found.setdefault(tunnel_id, set()).add(host)
        added = self.site_history.add_hosts(found)
        names = {c.get('id'): c.get('name', '') for c in self.tunnels_config}
        lines = [f"{names.get(t, t)}: {len(h)} hosts" for t, h in sorted(found.items(),
                                                                       key=lambda x: names.get(x[0], ''))]
        browsers = ", ".join(b for b, _ in omegas)
        return (f"ZeroOmega read from {browsers}; {len(history)} history hosts checked.\n"
                + ("\n".join(lines) if lines else "No history host matched a tunnel's profile.")
                + f"\n{added} new hosts added; the rules were recomputed.")

    def on_clear_site_history(self, item):
        dialog = Gtk.MessageDialog(parent=self._top_window(), flags=0, message_type=Gtk.MessageType.QUESTION,
                                   buttons=Gtk.ButtonsType.YES_NO, text="Clear the site history?")
        dialog.format_secondary_text(
            "This removes the auto switch rules learned per tunnel, and the saved host names if "
            "those are kept. Browser histories are not touched.")
        response = dialog.run()
        dialog.destroy()
        if response == Gtk.ResponseType.YES:
            self.site_history.clear()
            self.show_message("Site history cleared")

    def refresh_direct_hosts(self, wait=False):
        """Read the browsers' local history in the background (in memory only)"""
        self.site_history.direct_loaded = time.monotonic()  # no second refresh meanwhile
        excluded = list(self.settings.get('excluded_browsers', []))

        def work():
            self.site_history.set_direct(browser_history_hosts(excluded))
        if wait:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()

    def _auto_switch_rules(self):
        """Learned rules of the dynamic tunnels, most specific first, checked against a fresh
        view of the hosts opened without a tunnel"""
        self._sync_browsers()
        self.refresh_direct_hosts(wait=True)
        ids = [c.get('id') for c in self.tunnels_config if c.get('type') == 'dynamic']
        return self.site_history.export_rules(ids)

    STATUS_COLORS = {'New': COLOR_GREEN, 'Changed': COLOR_YELLOW, 'Unchanged': COLOR_DIM,
                     'Covered': COLOR_DIM, 'Conflict': COLOR_RED}

    def preview_zeroomega(self, before, after, from_backup=True, skipped=()):
        """Show the profiles and rules of the export with what is new or changed, and learned
        rules that were left out because an existing rule already catches them; True = save"""
        profiles, rules = zeroomega_changes(before, after)
        left_out = [(item['status'], item['pattern'], item['profile'],
                     f"{item['existing']} \u2192 {item['existing_profile']}") for item in skipped]
        dialog = Gtk.Dialog(title="ZeroOmega export preview", transient_for=self._top_window())
        # A normal window, so it can be resized and maximized
        dialog.set_type_hint(Gdk.WindowTypeHint.NORMAL)
        dialog.set_resizable(True)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                           "Save\u2026", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.set_default_size(820, 720)
        box = dialog.get_content_area()
        box.set_spacing(8)
        for margin in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{margin}")(14)

        def count(items, status):
            return sum(1 for item in items if item[0] == status)
        summary = Gtk.Label(xalign=0, wrap=True)
        source = "compared to your backup" if from_backup else "new file, no backup given"
        summary.set_markup(
            f"<b>Profiles</b>: {count(profiles, 'New')} new, {count(profiles, 'Changed')} changed, "
            f"{count(profiles, 'Unchanged')} unchanged.   <b>Auto switch rules</b>: "
            f"{count(rules, 'New')} new, {count(rules, 'Unchanged')} unchanged"
            + (f".   <b>Learned rules left out</b>: {count(left_out, 'Covered')} already covered, "
               f"{count(left_out, 'Conflict')} conflicting" if left_out else "")
            + f"  ({source})")
        box.pack_start(summary, False, False, 0)

        show_unchanged = Gtk.CheckButton(label="Show unchanged")
        filters = []
        copied = Gtk.Label(xalign=0)
        clear_timer = []

        def copy_text(text):
            copy_to_clipboard(text)
            copied.set_markup(f'<span foreground="{COLOR_GREEN}" weight="bold">\u2713 Copied to '
                              f'clipboard:</span> {GLib.markup_escape_text(text)}')
            if clear_timer:
                GLib.source_remove(clear_timer.pop())
            clear_timer.append(GLib.timeout_add_seconds(4, lambda: clear_timer.clear()
                                                        or copied.set_text("") or False))

        def table(columns, rows, height, copy_index=None):
            store = Gtk.ListStore(*([str] * (len(columns) + 2)))
            for row in rows:
                store.append([row[0], self.STATUS_COLORS.get(row[0], COLOR_DIM)] + list(row[1:]))
            visible = store.filter_new()
            visible.set_visible_func(
                lambda model, it, _d: show_unchanged.get_active() or model[it][0] != 'Unchanged')
            filters.append(visible)
            view = Gtk.TreeView(model=visible)
            view.get_selection().set_mode(Gtk.SelectionMode.NONE)
            status = Gtk.CellRendererText(weight=Pango.Weight.BOLD)
            view.append_column(Gtk.TreeViewColumn("Status", status, text=0, foreground=1))
            for index, (title, kind) in enumerate(columns, start=2):
                if kind == 'dot':
                    dot = Gtk.CellRendererText(text="\u25cf", scale=1.3)
                    view.append_column(Gtk.TreeViewColumn(title, dot, foreground=index))
                    continue
                renderer = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
                column = Gtk.TreeViewColumn(title, renderer, text=index)
                column.set_resizable(True)
                column.set_expand(kind == 'expand')
                if kind == 'name':
                    column.set_min_width(130)
                view.append_column(column)
            if copy_index is not None:
                # Copy button per row (double-clicking a row copies too)
                icon = Gtk.CellRendererPixbuf(icon_name="edit-copy-symbolic")
                copy_column = Gtk.TreeViewColumn("", icon)
                view.append_column(copy_column)
                view.set_has_tooltip(True)

                def on_tooltip(tree, x, y, keyboard, tooltip):
                    bx, by = tree.convert_widget_to_bin_window_coords(x, y)
                    hit = tree.get_path_at_pos(bx, by)
                    if not hit:
                        return False
                    if hit[1] is copy_column:
                        tooltip.set_text("Copy pattern to clipboard")
                    else:
                        tooltip.set_text("Double-click to copy the pattern")
                    tree.set_tooltip_cell(tooltip, hit[0], hit[1], None)
                    return True
                view.connect("query-tooltip", on_tooltip)

                def on_press(tree, event):
                    hit = tree.get_path_at_pos(int(event.x), int(event.y))
                    if not hit or event.button != 1:
                        return False
                    if hit[1] is copy_column or event.type == Gdk.EventType._2BUTTON_PRESS:
                        copy_text(tree.get_model()[hit[0]][copy_index])
                        return True
                    return False
                view.connect("button-press-event", on_press)
            scrolled = Gtk.ScrolledWindow()
            scrolled.set_min_content_height(height)
            scrolled.add(view)
            return scrolled

        show_unchanged.connect("toggled", lambda _b: [f.refilter() for f in filters])
        box.pack_start(show_unchanged, False, False, 0)
        box.pack_start(Gtk.Label(label="Profiles", xalign=0), False, False, 4)
        box.pack_start(table([("", 'dot'), ("Profile", 'name'), ("Proxy", 'expand')],
                             profiles, 170), False, True, 0)
        box.pack_start(Gtk.Label(label="Auto switch rules, in the order ZeroOmega checks them",
                                 xalign=0), False, False, 4)
        switch_names = {r[3] for r in rules}
        rule_columns = [("Pattern", 'expand'), ("Profile", 'name')]
        if len(switch_names) > 1:
            rule_columns.append(("In", 'name'))
        box.pack_start(table(rule_columns, [r[:len(rule_columns) + 1] for r in rules], 200,
                             copy_index=2), True, True, 0)
        if left_out:
            box.pack_start(Gtk.Label(label="Learned rules left out: an existing rule catches these "
                                           "sites first (Conflict: it sends them to another "
                                           "profile)", xalign=0, wrap=True), False, False, 4)
            box.pack_start(table([("Learned pattern", 'expand'), ("Tunnel profile", 'name'),
                                  ("Existing rule", 'expand')], left_out, 120, copy_index=2),
                           False, True, 0)
        box.pack_start(copied, False, False, 0)
        dialog.show_all()
        response = run_popup(dialog, dialog.get_transient_for())
        dialog.destroy()
        return response == Gtk.ResponseType.OK

    def on_export_zeroomega(self, widget):
        """Merge tunnel profiles (and tracked-site rules) into a ZeroOmega backup"""
        intro = Gtk.MessageDialog(parent=self._top_window(), flags=0, message_type=Gtk.MessageType.INFO,
                                  buttons=Gtk.ButtonsType.NONE, text="Export to ZeroOmega")
        intro.format_secondary_text(
            "Pick your current ZeroOmega backup (ZeroOmega options \u2192 Import/Export \u2192 "
            "Make backup). Each SOCKS tunnel gets a profile with its color and port; profiles "
            "that already use a tunnel's port are updated and keep their name. Your auto switch "
            "rules and other settings stay as they are."
            + ("\n\nSite tracking is on: rules for tracked sites that are not covered yet are "
               "added to the auto switch profile." if self.tunnel_manager.sites is not None else ""))
        intro.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                          "Without backup", Gtk.ResponseType.NO,
                          "Choose backup\u2026", Gtk.ResponseType.OK)
        intro.set_default_response(Gtk.ResponseType.OK)
        answer = intro.run()
        intro.destroy()
        if answer not in (Gtk.ResponseType.OK, Gtk.ResponseType.NO):
            return

        options = {}
        if answer == Gtk.ResponseType.OK:
            chooser = Gtk.FileChooserDialog(title="Current ZeroOmega backup", parent=self._top_window(),
                                            action=Gtk.FileChooserAction.OPEN)
            chooser.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                                Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
            backups = Gtk.FileFilter()
            backups.set_name("ZeroOmega backups (*.bak, *.json)")
            backups.add_pattern("*.bak")
            backups.add_pattern("*.json")
            chooser.add_filter(backups)
            downloads = Path.home() / 'Downloads'
            if downloads.is_dir():
                chooser.set_current_folder(str(downloads))
            path = chooser.get_filename() if chooser.run() == Gtk.ResponseType.OK else None
            chooser.destroy()
            if not path:
                return
            try:
                with open(path) as f:
                    options = json.load(f)
                if not isinstance(options, dict):
                    raise ValueError("not a ZeroOmega options file")
            except (OSError, ValueError) as e:
                self.show_error(f"Could not read {path}: {e}")
                return

        rules = self._auto_switch_rules() if self.tunnel_manager.sites is not None else None
        before = json.loads(json.dumps(options))
        merged, summary = zeroomega_merge(options, self.tunnels_config, rules)
        if not summary['added'] and not summary['updated']:
            self.show_error("No SOCKS (dynamic) tunnels to export")
            return
        if not self.preview_zeroomega(before, merged, from_backup=answer == Gtk.ResponseType.OK,
                                      skipped=summary['skipped']):
            return

        saver = Gtk.FileChooserDialog(title="Save ZeroOmega backup", parent=self._top_window(),
                                      action=Gtk.FileChooserAction.SAVE)
        saver.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                          Gtk.STOCK_SAVE, Gtk.ResponseType.OK)
        saver.set_do_overwrite_confirmation(True)
        saver.set_current_name(time.strftime("ZeroOmega-tunnels-%Y-%m-%d.bak"))
        downloads = Path.home() / 'Downloads'
        if downloads.is_dir():
            saver.set_current_folder(str(downloads))
        target = saver.get_filename() if saver.run() == Gtk.ResponseType.OK else None
        saver.destroy()
        if not target:
            return
        try:
            with open(target, 'w') as f:
                json.dump(merged, f, indent=2, ensure_ascii=False)
        except OSError as e:
            self.show_error(f"Could not save {target}: {e}")
            return
        done = Gtk.MessageDialog(parent=self._top_window(), flags=0, message_type=Gtk.MessageType.INFO,
                                 buttons=Gtk.ButtonsType.OK, text="ZeroOmega backup saved")
        parts = []
        if summary['added']:
            parts.append("Profiles added: " + ", ".join(summary['added']))
        if summary['updated']:
            parts.append("Profiles updated: " + ", ".join(summary['updated']))
        if rules is not None:
            parts.append(f"Auto switch rules added: {summary['rules']}")
        parts.append(f"Saved to {target}. In ZeroOmega: Import/Export \u2192 Restore from file.")
        done.format_secondary_text("\n".join(parts))
        done.run()
        done.destroy()

    def on_open_terminal(self, widget):
        """Open an ssh session in the terminal; for a closed tunnel, ask what to open"""
        config = self._selected_config()
        if not config:
            return
        if self.tunnel_manager.status(config)[0] not in ON_STATUSES:
            choice = self.ask_terminal_choice(config)
            if choice in (self.TERMINAL_TUNNEL, self.TERMINAL_BOTH):
                self.on_start_tunnel(None)
            if choice not in (self.TERMINAL_SESSION, self.TERMINAL_BOTH):
                return
        self.open_ssh_session(config)

    def ask_terminal_choice(self, config):
        """Ask whether to start the tunnel, open an ssh session, or both"""
        host = config.get('ssh_host', '')
        user = config.get('ssh_user')
        dest = f"{user}@{host}" if user else host
        port = tunnel_port(config)
        dialog = Gtk.MessageDialog(parent=self._top_window(), flags=0, message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text=f"Tunnel '{config.get('name', '')}' is not open")
        dialog.format_secondary_text(
            f"Start tunnel: opens local port {port} through {dest}, no shell.\n"
            f"Open SSH session: runs ssh {dest} in the terminal, a shell on the remote host. "
            "It does not open the tunnel's port.")
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                           "Open SSH session", self.TERMINAL_SESSION,
                           "Start tunnel", self.TERMINAL_TUNNEL,
                           "Both", self.TERMINAL_BOTH)
        dialog.set_default_response(self.TERMINAL_TUNNEL)
        response = dialog.run()
        dialog.destroy()
        return response

    def open_ssh_session(self, config):
        """Run an interactive ssh to the tunnel's host in the default terminal"""
        cmd = ['ssh']
        if config.get('ssh_port'):
            cmd += ['-p', str(config['ssh_port'])]
        user = config.get('ssh_user')
        cmd.append(f"{user}@{config['ssh_host']}" if user else config['ssh_host'])
        try:
            launcher = subprocess.Popen(terminal_command() + cmd, start_new_session=True,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
            # Reap the launcher so it does not linger as a zombie
            threading.Thread(target=launcher.wait, daemon=True).start()
            self.show_message(f"Opened {' '.join(cmd)} in terminal")
        except OSError as e:
            self.show_error(f"Could not open terminal: {e}")

    # Choices in the dialog of a mounted host
    MOUNT_OPEN_CODE, MOUNT_OPEN_FOLDER, MOUNT_UNMOUNT, MOUNT_CHANGE_USER = 1, 2, 3, 4

    def on_mount_remote(self, widget):
        """Mount the files of the tunnel's host (from /) under ~/mnt with sshfs, as the ssh user or as another user
        through sudo; when mounted, offer to open or unmount"""
        config = self._selected_config()
        if not config:
            return
        point = mount_point(config)
        if os.path.ismount(point):
            self.ask_mounted(config, point)
            return
        if not shutil.which('sshfs'):
            self.show_error("sshfs is not installed.\nInstall it with: sudo apt install sshfs")
            return
        as_user = self.ask_mount_user(config)
        if as_user is None:
            return
        if as_user:
            self.mount_as_user(config, as_user)
            return
        user = config.get('ssh_user')
        dest = f"{user}@{config['ssh_host']}" if user else config['ssh_host']
        # BatchMode: fail instead of waiting for a password nobody can type here
        cmd = ['sshfs', f"{dest}:/", str(point), '-o',
               'reconnect,ServerAliveInterval=15,ServerAliveCountMax=3,BatchMode=yes']
        if config.get('ssh_port'):
            cmd += ['-p', str(config['ssh_port'])]
        self.show_message(f"Mounting {dest}:/ at {point} ...")

        def work():
            try:
                point.mkdir(parents=True, exist_ok=True)
                result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=45)
                error = (result.stderr.strip() or f"sshfs exited with {result.returncode}") if result.returncode else None
            except (OSError, subprocess.TimeoutExpired) as e:
                error = str(e)
            GLib.idle_add(lambda: self._mount_finished(config, point, dest, error) and False)
        threading.Thread(target=work, daemon=True).start()

    def ask_mount_user(self, config, change=False):
        """Ask as whom to mount: '' for the ssh user, a user name to mount as that user through sudo, None to cancel.
        With change, a user name is required (Change user on a mounted host)."""
        host = config.get('ssh_host', '')
        dialog = Gtk.MessageDialog(parent=self._top_window(), flags=0, message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE, text=f"Open the files of {host} as another user" if change else f"Mount {host}")
        dialog.format_secondary_text(
            ("" if change else "Leave the user empty to mount as your ssh user.\n")
            + "With a user name, you log in as your own ssh user and the files are opened as that user through sudo "
              "on the host; your ssh user needs sudo rights there, and the app asks for your sudo password when sudo "
              "wants one.")
        entry = Gtk.Entry(placeholder_text="remote user" if change else "remote user (empty: your ssh user)")
        entry.set_activates_default(True)
        dialog.get_content_area().pack_start(entry, False, False, 6)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Mount", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.show_all()
        response = dialog.run()
        as_user = entry.get_text().strip()
        dialog.destroy()
        if response != Gtk.ResponseType.OK or (change and not as_user):
            return None
        if as_user and not re.fullmatch(r'[A-Za-z0-9._-]+', as_user):
            self.show_error(f"'{as_user}' is not a user name")
            return None
        return as_user

    def ask_sudo_password(self, config, as_user, retry=False):
        """The sudo password of the ssh user on the host, None when cancelled; it is only kept for the mount"""
        dialog = Gtk.MessageDialog(parent=self._top_window(), flags=0,
            message_type=Gtk.MessageType.WARNING if retry else Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE, text=f"sudo password for {self._ssh_login_user(config) or 'your ssh user'}")
        dialog.format_secondary_text(("Sorry, try again.\n" if retry else "")
                                     + f"sudo on {config.get('ssh_host', '')} asks for your password to open the files as "
                                       f"{as_user}. It goes to sudo on the host through the ssh connection.")
        entry = Gtk.Entry(visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD)
        entry.set_activates_default(True)
        dialog.get_content_area().pack_start(entry, False, False, 6)
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Mount", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        dialog.show_all()
        response = dialog.run()
        password = entry.get_text()
        dialog.destroy()
        return password if response == Gtk.ResponseType.OK else None

    def _ssh_base(self, config):
        """ssh to the tunnel's host without a terminal, failing instead of asking for a password"""
        cmd = ['ssh', '-o', 'BatchMode=yes', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3']
        if config.get('ssh_port'):
            cmd += ['-p', str(config['ssh_port'])]
        user = config.get('ssh_user')
        return cmd + [f"{user}@{config['ssh_host']}" if user else config['ssh_host']]

    def mount_as_user(self, config, as_user, replace=None):
        """Mount the host's files as another user: ssh runs the sftp server through sudo -u, sshfs talks to it over
        the ssh connection (sshfs -o passive). Asks for the sudo password when sudo wants one. replace: a mount to
        close once this one is up (Change user); it stays when this one fails."""
        point = mount_point(config, as_user)
        self._replace_after[str(point)] = replace if replace and str(replace) != str(point) else None
        if os.path.ismount(point):
            self._mount_finished(config, point, f"{as_user} on {config.get('ssh_host', '')}", None, as_user)
            return
        base = self._ssh_base(config)
        self.show_message(f"Checking sudo for {as_user} on {config.get('ssh_host', '')} ...")

        def probe():
            try:
                result = subprocess.run(base + [f"sudo -n -u {shlex.quote(as_user)} true"], stdin=subprocess.DEVNULL,
                                        capture_output=True, text=True, timeout=30)
                needs = result.returncode != 0 and 'password' in result.stderr.lower()
                error = None if (result.returncode == 0 or needs) else (result.stderr.strip() or f"ssh exited with {result.returncode}")
            except (OSError, subprocess.TimeoutExpired) as e:
                needs, error = False, str(e)
            GLib.idle_add(lambda: self._mount_as_probed(config, as_user, point, base, needs, error) and False)
        threading.Thread(target=probe, daemon=True).start()

    def _mount_as_probed(self, config, as_user, point, base, needs_password, error):
        if error:
            self.show_message("Mount failed")
            self.show_error(f"sudo -u {as_user} does not work on {config.get('ssh_host', '')}\n\n{error}")
            self._replace_after.pop(str(point), None)
            return
        password = None
        if needs_password:
            password = self.ask_sudo_password(config, as_user)
            if password is None:
                self._replace_after.pop(str(point), None)
                self.show_message("Mount cancelled")
                return
        if password is None:
            self._start_mount_as(config, as_user, point, base, None)
            return
        self._check_sudo_password(config, as_user, point, base, password)

    def _check_sudo_password(self, config, as_user, point, base, password):
        """Try the password with sudo first (a wrong one must not reach the mount); ask again while sudo says it is
        wrong, like sudo in a terminal, until the host refuses (a lockout) or the user cancels"""
        self.show_message(f"Checking the sudo password on {config.get('ssh_host', '')} ...")

        def work():
            try:
                check = subprocess.run(base + [f"sudo -S -p '' -u {shlex.quote(as_user)} true"], input=password + "\n",
                                       capture_output=True, text=True, timeout=30)
                text = check.stderr.strip()
                wrong = check.returncode != 0 and ('incorrect password' in text.lower() or 'try again' in text.lower())
                error = None if (check.returncode == 0 or wrong) else (text or f"sudo exited with {check.returncode}")
            except (OSError, subprocess.TimeoutExpired) as e:
                wrong, error = False, str(e)
            GLib.idle_add(lambda: self._sudo_checked(config, as_user, point, base, password, wrong, error) and False)
        threading.Thread(target=work, daemon=True).start()

    def _sudo_checked(self, config, as_user, point, base, password, wrong, error):
        if error:
            self.show_message("Mount failed")
            self.show_error(f"sudo -u {as_user} refused on {config.get('ssh_host', '')}\n\n{error}")
            self._replace_after.pop(str(point), None)
            return
        if wrong:
            password = self.ask_sudo_password(config, as_user, retry=True)
            if password is None:
                self._replace_after.pop(str(point), None)
                self.show_message("Mount cancelled")
                return
            self._check_sudo_password(config, as_user, point, base, password)
            return
        self._start_mount_as(config, as_user, point, base, password)

    def _start_mount_as(self, config, as_user, point, base, password):
        self.show_message(f"Mounting {config.get('ssh_host', '')}:/ as {as_user} at {point} ...")
        threading.Thread(target=self._mount_as_work, args=(config, as_user, point, base, password), daemon=True).start()

    def _mount_as_work(self, config, as_user, point, base, password):
        dest = f"{as_user} on {config.get('ssh_host', '')}"
        error = None
        try:
            point.mkdir(parents=True, exist_ok=True)
            ssh = subprocess.Popen(base + [sudo_sftp_command(as_user, password is not None)], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            if password is not None:
                ssh.stdin.write((password + "\n").encode())
                ssh.stdin.flush()
            password = None
            sshfs = subprocess.Popen(['sshfs', '-f', '-o', 'passive', '-o', f'fsname={as_user}@{config.get("ssh_host", "")}',
                                      ':/', str(point)], stdin=ssh.stdout, stdout=ssh.stdin, stderr=subprocess.PIPE,
                                     start_new_session=True)
            # sshfs and ssh now talk to each other; the app keeps no end of their pipes
            ssh.stdin.close()
            ssh.stdout.close()
            deadline = time.monotonic() + 20
            while not os.path.ismount(point):
                if sshfs.poll() is not None or ssh.poll() is not None or time.monotonic() > deadline:
                    for proc in (sshfs, ssh):
                        if proc.poll() is None:
                            proc.terminate()
                    details = [s for s in ((sshfs.stderr.read() or b'').decode(errors='replace').strip(),
                                           (ssh.stderr.read() or b'').decode(errors='replace').strip()) if s]
                    raise RuntimeError("\n".join(details) or "the mount did not appear within 20 s")
                time.sleep(0.2)
            self._mount_users[str(point)] = as_user
            # nobody reads their stderr any more; do not let a full pipe block them
            for proc in (sshfs, ssh):
                threading.Thread(target=proc.stderr.read, daemon=True).start()
        except (OSError, subprocess.TimeoutExpired, RuntimeError) as e:
            error = str(e)
        GLib.idle_add(lambda: self._mount_finished(config, point, dest, error, as_user) and False)

    def _mount_finished(self, config, point, dest, error, as_user=None):
        replace = self._replace_after.pop(str(point), None)
        if error:
            self.show_message("Mount failed")
            self.show_error(f"Could not mount {dest}:/ at {point}\n\n{error}"
                            + (f"\n\n{replace} stays mounted." if replace else ""))
            return
        if replace and os.path.ismount(replace):
            self.unmount_remote(replace)
        self.show_message(f"Mounted {dest}:/ at {point}")
        self.ask_mounted(config, point, as_user)

    def ask_mounted(self, config, point, as_user=None):
        """For a mounted host: open it in VS Code or the file manager, or unmount it"""
        home = self._remote_home(config, point, as_user or self._mount_users.get(str(point)))
        user = as_user or self._mount_users.get(str(point)) or self._ssh_login_user(config)
        dialog = Gtk.MessageDialog(parent=self._top_window(), flags=0, message_type=Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.NONE,
            text=f"'{config.get('name', '')}' is mounted" + (f" for {user}" if user else ""))
        who = as_user or self._mount_users.get(str(point))
        dialog.format_secondary_text(
            f"The files of {config.get('ssh_host', '')}, from /, are at {point}"
            + (f", opened as {who}" if who else "") + f".\nOpen in VS Code opens {home}"
            + (", Open folder too." if who else "."))
        dialog.add_buttons("Unmount", self.MOUNT_UNMOUNT, "Change user", self.MOUNT_CHANGE_USER, "Open folder", self.MOUNT_OPEN_FOLDER)
        if shutil.which('code'):
            dialog.add_button("Open in VS Code", self.MOUNT_OPEN_CODE)
        dialog.add_button(Gtk.STOCK_CLOSE, Gtk.ResponseType.CLOSE)
        response = dialog.run()
        dialog.destroy()
        if response == self.MOUNT_UNMOUNT:
            self.unmount_remote(point)
        elif response == self.MOUNT_CHANGE_USER:
            # a second mount, as that user, next to this one; errors (sudo refused, wrong password) show in a dialog
            other = self.ask_mount_user(config, change=True)
            if other:
                self.mount_as_user(config, other, replace=point)
        elif response in (self.MOUNT_OPEN_FOLDER, self.MOUNT_OPEN_CODE):
            # a mount as another user opens at that user's folder; a mount as the ssh user at /
            folder = home if who else point
            cmd = ['code', str(home)] if response == self.MOUNT_OPEN_CODE else ['xdg-open', str(folder)]
            try:
                launcher = subprocess.Popen(cmd, start_new_session=True, stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                threading.Thread(target=launcher.wait, daemon=True).start()
                self.show_message(f"Opened {cmd[-1]}")
            except OSError as e:
                self.show_error(f"Could not run {cmd[0]}: {e}")

    def _ssh_login_user(self, config):
        """The user ssh logs in as: the tunnel's ssh user, else what ~/.ssh/config gives for the host"""
        if config.get('ssh_user'):
            return config['ssh_user']
        try:
            resolved = subprocess.run(['ssh', '-G', config['ssh_host']], capture_output=True, text=True,
                                      timeout=5).stdout
            return next((line.split(None, 1)[1] for line in resolved.splitlines() if line.startswith('user ')), None)
        except (OSError, subprocess.TimeoutExpired):
            return None

    def _remote_home(self, config, point, as_user=None):
        """The home of the user the files are opened as, inside the mount; the mount itself when that is not under /home"""
        user = as_user or self._ssh_login_user(config)
        home = point / 'home' / user if user else None
        return home if home and home.is_dir() else point

    def unmount_remote(self, point):
        """Unmount a host mounted by on_mount_remote"""
        tool = shutil.which('fusermount3') or shutil.which('fusermount')
        if not tool:
            self.show_error("fusermount is not installed, cannot unmount")
            return
        try:
            result = subprocess.run([tool, '-u', str(point)], capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired) as e:
            self.show_error(f"Could not unmount {point}: {e}")
            return
        if result.returncode and 'busy' in result.stderr.lower():
            # a file manager or indexer that looked into the mount keeps it busy: detach it now, it closes when they let go
            try:
                result = subprocess.run([tool, '-uz', str(point)], capture_output=True, text=True, timeout=20)
            except (OSError, subprocess.TimeoutExpired) as e:
                self.show_error(f"Could not unmount {point}: {e}")
                return
            if not result.returncode:
                self._mount_users.pop(str(point), None)
                self.show_message(f"Unmounted {point} (it was in use: detached, it closes when the last program lets go)")
                return
        if result.returncode:
            self.show_error(f"Could not unmount {point}\n\n{result.stderr.strip()}")
        else:
            self._mount_users.pop(str(point), None)
            self.show_message(f"Unmounted {point}")

    def on_import_command(self, widget):
        """Import SSH commands (supports multiple commands, one per line)"""
        dialog = Gtk.Dialog(
            title="Import SSH Commands",
            transient_for=self._top_window(),
            flags=0
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_OK, Gtk.ResponseType.OK
        )
        dialog.set_default_size(600, 400)

        box = dialog.get_content_area()
        box.set_spacing(6)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        label = Gtk.Label(label="Paste SSH commands (supports multiline with \\ or indentation):")
        label.set_xalign(0)
        box.pack_start(label, False, False, 0)

        # Text view for multi-line input
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        text_view = Gtk.TextView()
        text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        scrolled.add(text_view)
        box.pack_start(scrolled, True, True, 0)

        # Example text
        example_label = Gtk.Label()
        example_label.set_markup("<small><i>Examples:\n# Single tunnel\nssh -L 8080:localhost:80 user@host\n# Multiple forwards\nssh -L 27017:mongo-0:27017 \\\n    -L 27018:mongo-1:27017 -p 2222 user@host</i></small>")
        example_label.set_xalign(0)
        box.pack_start(example_label, False, False, 0)

        dialog.show_all()
        response = run_popup(dialog, dialog.get_transient_for())

        if response == Gtk.ResponseType.OK:
            text_buffer = text_view.get_buffer()
            start_iter = text_buffer.get_start_iter()
            end_iter = text_buffer.get_end_iter()
            input_text = text_buffer.get_text(start_iter, end_iter, False).strip()

            if input_text:
                # Pre-process to handle multiline commands with backslash continuation
                # Replace backslash-newline with space
                processed_text = input_text.replace('\\\n', ' ')

                # Split by lines and process each command
                lines = processed_text.split('\n')
                imported_count = 0
                failed_count = 0
                error_messages = []
                existing_names = [t.get('name') for t in self.tunnels_config]

                # Track the last comment to use as tunnel name
                pending_name = None

                # Track lines that are part of a multiline command (without backslash)
                current_command = []
                command_start_line = 0

                for line_num, line in enumerate(lines, 1):
                    line = line.strip()

                    # Skip empty lines
                    if not line:
                        continue

                    # Check if this is a comment line
                    if line.startswith('#'):
                        # If we have a pending multiline command, process it first
                        if current_command:
                            full_command = ' '.join(current_command)
                            try:
                                config = SSHCommandParser.parse_ssh_command(full_command)
                                if pending_name:
                                    config['name'] = pending_name
                                if config['name'] in existing_names:
                                    counter = 1
                                    base_name = config['name']
                                    while f"{base_name}_{counter}" in existing_names:
                                        counter += 1
                                    config['name'] = f"{base_name}_{counter}"
                                existing_names.append(config['name'])
                                self.tunnels_config.append(config)
                                imported_count += 1
                            except Exception as e:
                                failed_count += 1
                                error_messages.append(f"Line {command_start_line}: {str(e)}")
                            current_command = []
                            pending_name = None

                        # Extract the name from the comment (remove # and whitespace)
                        comment_text = line[1:].strip()
                        if comment_text:
                            pending_name = comment_text
                        continue

                    # Check if this is the start of a new SSH command
                    if line.startswith('ssh'):
                        # If we have a pending multiline command, process it first
                        if current_command:
                            full_command = ' '.join(current_command)
                            try:
                                config = SSHCommandParser.parse_ssh_command(full_command)
                                if pending_name:
                                    config['name'] = pending_name
                                if config['name'] in existing_names:
                                    counter = 1
                                    base_name = config['name']
                                    while f"{base_name}_{counter}" in existing_names:
                                        counter += 1
                                    config['name'] = f"{base_name}_{counter}"
                                existing_names.append(config['name'])
                                self.tunnels_config.append(config)
                                imported_count += 1
                            except Exception as e:
                                failed_count += 1
                                error_messages.append(f"Line {command_start_line}: {str(e)}")
                            pending_name = None

                        # Start new command
                        current_command = [line]
                        command_start_line = line_num
                    elif current_command:
                        # This is a continuation line (doesn't start with ssh)
                        current_command.append(line)
                    else:
                        # Orphaned line that doesn't start with ssh and no current command
                        failed_count += 1
                        error_messages.append(f"Line {line_num}: Command must start with 'ssh'")

                # Process the last command if any
                if current_command:
                    full_command = ' '.join(current_command)
                    try:
                        # Parse the SSH command
                        config = SSHCommandParser.parse_ssh_command(full_command)

                        # Use the pending name from comment if available
                        if pending_name:
                            config['name'] = pending_name
                            pending_name = None  # Reset for next command

                        # Check if tunnel with this name already exists
                        if config['name'] in existing_names:
                            # Make the name unique
                            counter = 1
                            base_name = config['name']
                            while f"{base_name}_{counter}" in existing_names:
                                counter += 1
                            config['name'] = f"{base_name}_{counter}"

                        # Add to existing names to avoid duplicates in the same import
                        existing_names.append(config['name'])

                        # Add the tunnel
                        self.tunnels_config.append(config)
                        imported_count += 1

                    except ValueError as e:
                        failed_count += 1
                        error_messages.append(f"Line {line_num}: {str(e)}")
                        pending_name = None  # Reset on error
                    except Exception as e:
                        failed_count += 1
                        error_messages.append(f"Line {line_num}: {str(e)}")
                        pending_name = None  # Reset on error

                # Save if any tunnels were imported
                if imported_count > 0:
                    # Saving and reloading gives the imported tunnels an id and color
                    self.config_manager.save_tunnels(self.tunnels_config)
                    self.tunnels_config = self.config_manager.load_tunnels()
                    self._tunnels_changed()

                # Show results
                if imported_count > 0 and failed_count == 0:
                    self.show_message(f"Successfully imported {imported_count} tunnel(s)")
                elif imported_count > 0 and failed_count > 0:
                    result_msg = f"Imported {imported_count} tunnel(s), {failed_count} failed:\n\n" + "\n".join(error_messages[:5])
                    if len(error_messages) > 5:
                        result_msg += f"\n... and {len(error_messages) - 5} more errors"
                    dialog_result = Gtk.MessageDialog(parent=self._top_window(),
                        flags=0,
                        message_type=Gtk.MessageType.WARNING,
                        buttons=Gtk.ButtonsType.OK,
                        text="Partial Import"
                    )
                    dialog_result.format_secondary_text(result_msg)
                    dialog_result.run()
                    dialog_result.destroy()
                elif failed_count > 0:
                    error_msg = "Failed to import commands:\n\n" + "\n".join(error_messages[:5])
                    if len(error_messages) > 5:
                        error_msg += f"\n... and {len(error_messages) - 5} more errors"
                    self.show_error(error_msg)
                else:
                    self.show_error("No valid SSH commands found (empty lines and comments are ignored)")
            else:
                self.show_error("Please enter at least one SSH command")

        dialog.destroy()

    def on_export_commands(self, widget):
        """Export all tunnel configurations as SSH commands"""
        if not self.tunnels_config:
            self.show_error("No tunnels to export")
            return

        # Generate SSH commands
        commands = []
        for config in self.tunnels_config:
            try:
                cmd = SSHCommandParser.export_to_command(config)
                commands.append(f"# {config.get('name')}\n{cmd}\n")
            except Exception as e:
                print(f"Error exporting {config.get('name')}: {e}")

        if not commands:
            self.show_error("No valid tunnels to export")
            return

        export_text = "\n".join(commands)

        # Show export dialog
        dialog = Gtk.Dialog(
            title="Export SSH Commands",
            transient_for=self._top_window(),
            flags=0
        )
        dialog.add_buttons(
            Gtk.STOCK_CLOSE, Gtk.ResponseType.CLOSE
        )
        dialog.set_default_size(600, 400)

        box = dialog.get_content_area()
        box.set_spacing(6)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        label = Gtk.Label(label="SSH commands for all tunnels:")
        label.set_xalign(0)
        box.pack_start(label, False, False, 0)

        # Text view to display commands
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        text_view = Gtk.TextView()
        text_view.set_editable(False)
        text_view.set_cursor_visible(False)
        text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        text_buffer = text_view.get_buffer()
        text_buffer.set_text(export_text)
        scrolled.add(text_view)
        box.pack_start(scrolled, True, True, 0)

        # Copy to clipboard button
        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        copy_button = Gtk.Button.new_with_label("Copy to Clipboard")
        copy_button.connect("clicked", self.on_copy_to_clipboard, text_buffer)
        button_box.pack_start(copy_button, False, False, 0)
        box.pack_start(button_box, False, False, 0)

        dialog.show_all()
        run_popup(dialog, dialog.get_transient_for())
        dialog.destroy()

    def on_copy_to_clipboard(self, widget, text_buffer):
        """Copy text buffer contents to clipboard"""
        start_iter = text_buffer.get_start_iter()
        end_iter = text_buffer.get_end_iter()
        text = text_buffer.get_text(start_iter, end_iter, False)

        copy_to_clipboard(text)
        self.show_message("Copied to clipboard")

    def show_message(self, message):
        """Show a message in the statusbar"""
        context_id = self.statusbar.get_context_id("main")
        self.statusbar.pop(context_id)
        self.statusbar.push(context_id, message)

    def show_error(self, message):
        """Show an error dialog"""
        dialog = Gtk.MessageDialog(parent=self._top_window(),
            flags=0,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK,
            text=message
        )
        dialog.run()
        dialog.destroy()

    def confirm_quit(self):
        """Ask before quitting while tunnels run, since quitting stops them"""
        running = [c.get('name', '') for c in self.tunnels_config + self.external_configs
                   if self.tunnel_manager.is_running(c.get('id'))]
        if not running:
            return True
        dialog = Gtk.MessageDialog(
            parent=self if self.get_visible() else None, flags=0,
            message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.NONE,
            text=f"Quit and stop {len(running)} running tunnel(s)?")
        dialog.format_secondary_text(
            "Quitting closes every tunnel started by this app:\n" + "\n".join(running))
        dialog.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
                           "Quit and stop tunnels", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        dialog.set_keep_above(True)
        response = dialog.run()
        dialog.destroy()
        return response == Gtk.ResponseType.OK

    def on_quit(self, widget):
        """Stop all tunnels and quit, after confirmation; returns False when cancelled"""
        if not self.confirm_quit():
            return False
        self.tunnel_manager.cleanup()
        Gtk.main_quit()
        return True


EasySSHTunnelApp._derive_toolbar()


class SSHTunnelIndicator:
    """System tray indicator for SSH tunnels"""

    def __init__(self):
        self.tunnel_manager = SSHTunnelManager()
        self.config_manager = ConfigManager()
        self.tunnels_config = self.config_manager.load_tunnels()

        # Setup custom icon theme path
        # Try local directory first, then system installation directory
        script_dir = os.path.dirname(os.path.abspath(__file__))
        local_icons = os.path.join(script_dir, "icons")
        system_icons = "/usr/local/share/easier-ssh-tunnel/icons"

        if os.path.exists(local_icons):
            self.icon_theme_path = local_icons
        elif os.path.exists(system_icons):
            self.icon_theme_path = system_icons
        else:
            self.icon_theme_path = local_icons  # Fallback to local

        # Icon names (without extension)
        self.icon_name_white = "easy-ssh-tunnel-white"
        self.icon_name_green = "easy-ssh-tunnel-green"

        # Tray icons are drawn into a cache folder: the base icon (green while a tunnel runs)
        # with a badge counting stopped tunnels (red) or tunnels opened outside the app (orange)
        self.badge_dir = Path.home() / '.cache' / APP_ID / 'tray'
        self.badge_dir.mkdir(parents=True, exist_ok=True)
        for old in self.badge_dir.glob('*.png'):
            old.unlink()
        self.current_icon = self._tray_icon('idle', 0)

        # Create the indicator with icon theme path
        self.indicator = AppIndicator3.Indicator.new(
            APP_ID,
            self.current_icon,
            AppIndicator3.IndicatorCategory.APPLICATION_STATUS
        )
        self.indicator.set_icon_theme_path(str(self.badge_dir))
        self.indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
        self.indicator.set_title(APP_NAME)

        # Create main window (hidden initially) and pass shared managers
        self.window = EasySSHTunnelApp(
            app_indicator=self,
            tunnel_manager=self.tunnel_manager,
            config_manager=self.config_manager
        )

        # Build the menu
        self.menu = Gtk.Menu()
        self.build_menu()
        self.indicator.set_menu(self.menu)

        # Update menu and icon periodically to refresh status
        GLib.timeout_add_seconds(2, self.update_menu_status)

    STATUS_EMOJI = {"Running": "🟢", "Connecting": "🟡", "External": "🟠",
                    "Stopped": "🔴", "Offline": "⚪"}

    def _menu_label(self, config):
        """(status, label); the label starts with the status emoji"""
        status = self.tunnel_manager.status(config)[0]
        port = tunnel_port(config)
        label = f"{self.STATUS_EMOJI.get(status, '⚪')}  {config.get('name', 'Unknown')}"
        return status, (f"{label}  :{port}" if port else label)

    def build_menu(self):
        """Build the indicator menu"""
        # Clear existing menu items
        for item in self.menu.get_children():
            self.menu.remove(item)

        # Store references to tunnel menu items for status updates
        self.tunnel_menu_items = {}

        # saved tunnels, then the ones opened outside the app while they are open
        tunnels = self.tunnels_config + getattr(self.window, 'external_configs', [])
        # A new outside tunnel (nobody acknowledged it) gets a submenu instead of the on/off click:
        # Acknowledge, and Close & remove for a session tunnel. Acknowledged, it toggles again.
        self.menu_new_ids = self._new_ids()
        if tunnels:
            for config in tunnels:
                _, label_text = self._menu_label(config)
                # GNOME Shell draws the image on the right: the tunnel's exact color
                menu_item = Gtk.ImageMenuItem(label=label_text)
                menu_item.set_image(Gtk.Image.new_from_pixbuf(color_dot_pixbuf(config.get('color'))))
                menu_item.set_always_show_image(True)
                if config.get('id') in self.menu_new_ids:
                    actions = Gtk.Menu()
                    entries = [("\u2713  Acknowledge", mark_pixbuf('check', COLOR_ORANGE), self.acknowledge_tunnel)]
                    if config.get('external'):
                        entries.append(("\u2715  Close & remove", mark_pixbuf('cross', COLOR_RED),
                                        self.close_and_remove))
                    for label, pixbuf, handler in entries:
                        entry = Gtk.ImageMenuItem(label=label)
                        entry.set_image(Gtk.Image.new_from_pixbuf(pixbuf))
                        entry.set_always_show_image(True)
                        entry.connect("activate", handler, config)
                        actions.append(entry)
                    actions.show_all()
                    menu_item.set_submenu(actions)
                else:
                    menu_item.connect("activate", self.toggle_tunnel, config)
                menu_item.show_all()
                self.menu.append(menu_item)
                self.tunnel_menu_items[config.get('id')] = (menu_item, config)
        else:
            item = Gtk.MenuItem(label="No tunnels configured")
            item.set_sensitive(False)
            item.show()
            self.menu.append(item)

        separator = Gtk.SeparatorMenuItem()
        separator.show()
        self.menu.append(separator)


        settings_item = Gtk.MenuItem(label="Manage Tunnels...")
        settings_item.connect("activate", self.show_main_window)
        settings_item.show()
        self.menu.append(settings_item)

        # One item for both: Stop all while any tunnel of this app runs, else Start all
        self.all_item = None
        if self.tunnels_config:
            self.all_item = Gtk.MenuItem(label=self._all_label())
            self.all_item.connect("activate", self.toggle_all)
            self.all_item.show()
            self.menu.append(self.all_item)

        # The tray reports a click on a row without the mouse button, so a right click on a tunnel
        # cannot open its terminal: every button toggles. The ssh sessions get their own submenu.
        if tunnels:
            terminal_item = Gtk.MenuItem(label="Open terminal for")
            terminal_menu = Gtk.Menu()
            for config in tunnels:
                entry = Gtk.ImageMenuItem(label=config.get('name', 'Unknown'))
                entry.set_image(Gtk.Image.new_from_pixbuf(color_dot_pixbuf(config.get('color'))))
                entry.set_always_show_image(True)
                entry.connect("activate", self.open_terminal, config)
                terminal_menu.append(entry)
            terminal_menu.show_all()
            terminal_item.set_submenu(terminal_menu)
            terminal_item.show()
            self.menu.append(terminal_item)

        quit_item = Gtk.MenuItem(label="Quit")
        quit_item.connect("activate", self.quit_app)
        quit_item.show()
        self.menu.append(quit_item)

    def update_menu(self):
        """Rebuild the menu (called when tunnels are added/removed/edited)"""
        self.tunnels_config = self.config_manager.load_tunnels()
        self.window.tunnels_config = self.tunnels_config
        self.window.refresh_tunnel_list()
        self.build_menu()

    def _tray_icon(self, state, count):
        """state: 'idle' (white), 'ok' (green), 'yellow', 'orange' or 'red'; count: badge number"""
        base = self.icon_name_white if state == 'idle' else self.icon_name_green
        name = f"tray-{state}-{count}"
        return tray_icon_with_badge(os.path.join(self.icon_theme_path, base + '.png'),
                                    str(self.badge_dir), name, count, BADGE_RED,
                                    hue=ICON_HUES.get(state))

    def _new_ids(self):
        """Tunnels in the menu that an ssh process outside the app holds and nobody acknowledged"""
        window = self.window
        return {c.get('id') for c in self.tunnels_config + getattr(window, 'external_configs', [])
                if window._new_external_key(c)}

    def update_menu_status(self):
        """Update menu status indicators periodically; rebuild the menu when a tunnel turns new
        or gets acknowledged, since that changes its row (submenu or on/off click)"""
        if self._new_ids() != getattr(self, 'menu_new_ids', set()):
            self.build_menu()
        any_running = False
        stopped = connecting = 0
        for menu_item, config in getattr(self, 'tunnel_menu_items', {}).values():
            status, label_text = self._menu_label(config)
            if status in ON_STATUSES:
                any_running = True
            stopped += status == "Stopped"
            connecting += status == "Connecting"
            if menu_item.get_label() != label_text:
                menu_item.set_label(label_text)
        # tunnels opened outside the app that nobody acknowledged
        external = getattr(self.window, 'outside_count', 0)
        started = sum(1 for c in self.tunnels_config if c.get('id') in self.tunnel_manager.wanted)

        if getattr(self, 'all_item', None) is not None:
            label = self._all_label()
            if self.all_item.get_label() != label:
                self.all_item.set_label(label)

        # Icon color: green when every started tunnel runs, yellow while one is still connecting,
        # orange when some of them stopped, red when all of them stopped, white when none is
        # started. The red badge counts the
        # notifications: stopped tunnels and new tunnels opened outside the app.
        if stopped and stopped >= started:
            state = 'red'
        elif stopped:
            state = 'orange'
        elif connecting:
            state = 'yellow'
        elif any_running or started:
            state = 'ok'
        else:
            state = 'idle'
        notifications = stopped + external
        icon = self._tray_icon(state, notifications)
        parts = []
        if stopped:
            parts.append(f"{stopped} of {started} started tunnel(s) stopped")
        if connecting:
            parts.append(f"{connecting} tunnel(s) connecting")
        if external:
            parts.append(f"{external} new tunnel(s) opened outside the app")
        description = "; ".join(parts) or APP_NAME
        if icon != self.current_icon:
            self.indicator.set_icon_full(icon, description)
            self.current_icon = icon

        return True

    def _any_running(self):
        return any(self.tunnel_manager.is_running(c.get('id'))
                   for c in self.tunnels_config + self.window.external_configs)

    def _all_label(self):
        return "\u25a0  Stop all" if self._any_running() else "\u25b6  Start all"

    def toggle_all(self, widget):
        """Stop all tunnels of this app if any runs, otherwise start all"""
        if self._any_running():
            self.window.on_stop_all(None)
        else:
            self.window.on_start_all(None)
        self.update_menu_status()

    def toggle_tunnel(self, widget, config):
        """Toggle tunnel on/off; tunnels opened outside the app are handled in the window"""
        tunnel_id = config.get('id')
        status = self.tunnel_manager.status(config)[0]
        if self.tunnel_manager.is_running(tunnel_id):
            self.tunnel_manager.stop_tunnel(tunnel_id)
        elif status == "External":
            self.show_main_window()
            self.window.window_select(tunnel_id)
            self.window.stop_external(config)
        else:
            self.tunnel_manager.start_tunnel(tunnel_id, config)
        self.tunnel_manager.scanner._stamp = 0.0
        self.window.update_status()
        self.update_menu_status()

    def acknowledge_tunnel(self, widget, config):
        """Acknowledge one outside tunnel: out of the badge, and its row toggles again"""
        self.window.on_acknowledge_external(None, config)

    def close_and_remove(self, widget, config):
        """Close a session tunnel and take it out of the list; asks first in the window when an
        ssh process outside the app holds it"""
        if self.tunnel_manager.status(config)[0] == "External":
            self.show_main_window()
            self.window.window_select(config.get('id'))
        self.window.on_close_external(None, config)

    def open_terminal(self, widget, config):
        """Open an ssh session to the tunnel's host in the default terminal; the tunnel stays as it is"""
        self.window.open_ssh_session(config)

    def show_main_window(self, widget=None):
        """Show the main configuration window"""
        self.window.show_all()
        self.window.present()
        # Request focus and move to current workspace
        self.window.present_with_time(Gdk.CURRENT_TIME)
        self.window.set_keep_above(False)  # Ensure it's a normal window

    def quit_app(self, widget):
        """Quit the application; asks first when tunnels are running"""
        self.window.on_quit(widget)


def main():
    if '--update' in sys.argv:
        print(f"Checking {UPDATE_REPO} ({UPDATE_BRANCH})...")
        try:
            info = check_for_update()
        except OSError as e:
            sys.exit(f"Could not check for updates: {e}")
        if not info['available']:
            print("Already the latest version.")
            return
        if info['message']:
            print(f"New version: {info['message']} ({info['date']})")
        ok, message = install_update(gui=False, ref=info.get('ref'))
        print(message)
        if ok:
            print("Restart the app (Quit in the tray menu, then start it again) to use it.")
        sys.exit(0 if ok else 1)

    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Allow Ctrl+C to quit

    # --start-tunnels id,id: switch these tunnels on at startup (used for restarts)
    start_ids = start_tunnel_ids(sys.argv)

    def restart_on_signal(app_window):
        # kill -USR1 <pid>: restart with the installed version, the running tunnels switched on again
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, lambda: app_window.restart_app() or False)

    def start_requested(app_window):
        for config in app_window.tunnels_config + app_window.external_configs:
            if config.get('id') in start_ids:
                app_window.tunnel_manager.start_tunnel(config.get('id'), config)
        app_window.update_status()
        return False

    use_indicator = '--no-indicator' not in sys.argv
    reason = ''
    if use_indicator and AppIndicator3 is None:
        use_indicator, reason = False, "no AppIndicator library installed"
    elif use_indicator and not tray_available():
        use_indicator, reason = False, "no system tray found"

    if use_indicator:
        try:
            # Run with system tray indicator
            indicator = SSHTunnelIndicator()
            GLib.idle_add(start_requested, indicator.window)
            restart_on_signal(indicator.window)
            Gtk.main()
            return
        except Exception as e:
            reason = f"tray failed: {e}"

    # Window mode: closing the window quits the app
    app = EasySSHTunnelApp()
    app.show_all()
    GLib.idle_add(start_requested, app)
    restart_on_signal(app)
    if reason:
        print(f"Running without tray icon: {reason}")
        app.show_message(f"Running without tray icon ({reason}). On GNOME, enable the "
                         "AppIndicator extension to get one; closing this window quits the app.")
    Gtk.main()


if __name__ == '__main__':
    main()
