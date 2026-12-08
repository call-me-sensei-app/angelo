# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo in the Linux apps menu: where this install stands there, adding it without holding the interface, and
keeping the entry working after its folder moved.

The Linux download is a folder people extract and run, so nothing puts Angelo in their launcher unless something
asks: the first-launch setup card offers it (``setup_card``), Preferences > System > Register stays for later, and
``angelo -r`` does the same from a terminal. All three write the user's entry through upstream's registration script
(``_bpy_internal.platform.freedesktop``), whose TryExec hides the entry once the folder it names is gone.

``state`` reads the user's ``angelo.desktop`` (TryExec, or the first argument of Exec for an entry written before
TryExec existed) and answers:

- ``here``: the entry starts this install's launcher;
- ``elsewhere``: it starts another install that is still there (another version side by side): left alone, the
  person chose that one;
- ``stale``: it names a folder that is gone (moved or deleted): its menu entry is hidden, so the person who added
  Angelo has lost it. ``refresh_stale`` points it at this install, at startup, without asking: they already asked;
- ``absent``: no entry: the setup card offers one;
- ``unsupported``: not Linux, or a sandboxed package (Snap, Flatpak) whose package manager owns the menu.

Registering runs the script with Angelo's own Python in a background process (it calls xdg-mime and rebuilds the
user's MIME database, which takes seconds), so neither Continue nor a launch waits for it.
"""
import os
import subprocess
import sys

DESKTOP_ID = "angelo.desktop"
LAUNCHER = "angelo"


def entry_path(env=None):
    env = os.environ if env is None else env
    data_home = env.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(data_home, "applications", DESKTOP_ID)


def launcher_for(binary_path):
    """What the menu entry starts for this install: the package's launcher beside the binary, else the binary (what
    the file is, never whether C would let Angelo run it: the desktop starts it, not Angelo)."""
    from . import app_launch
    return app_launch.launcher(binary_path, "linux")


def _unescape(value):
    """A desktop entry string value: ``\\s``, ``\\n``, ``\\t``, ``\\r`` and ``\\\\`` (Desktop Entry Specification)."""
    out, i = [], 0
    while i < len(value):
        if value[i] == "\\" and i + 1 < len(value):
            out.append({"s": " ", "n": "\n", "t": "\t", "r": "\r"}.get(value[i + 1], value[i + 1]))
            i += 2
        else:
            out.append(value[i])
            i += 1
    return "".join(out)


def _first_exec_argument(value):
    """The program of an Exec value: unquoted by the Exec key's rules (inside double quotes a backslash escapes ``"``,
    a backtick, ``$`` and itself); an unquoted program ends at the first space."""
    line = _unescape(value).strip()
    if not line.startswith('"'):
        return line.split(" ", 1)[0]
    out, i = [], 1
    while i < len(line) and line[i] != '"':
        if line[i] == "\\" and i + 1 < len(line) and line[i + 1] in '"`$\\':
            i += 1
        out.append(line[i])
        i += 1
    return "".join(out)


def entry_target(path):
    """The program the entry at ``path`` starts, or None when there is no readable entry."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError):
        return None
    keys, section = {}, None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            section = line
        elif section == "[Desktop Entry]" and "=" in line:
            key, _, value = line.partition("=")
            keys.setdefault(key.strip(), value.strip())
    if keys.get("TryExec"):
        return _unescape(keys["TryExec"])
    if keys.get("Exec"):
        return _first_exec_argument(keys["Exec"]) or None
    return None


def state(binary_path, platform=None, env=None):
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env
    if not platform.startswith("linux") or env.get("SNAP") or env.get("FLATPAK_ID"):
        return "unsupported"
    path = entry_path(env)
    if not os.path.exists(path):
        return "absent"
    target = entry_target(path)
    if target and os.path.realpath(target) == os.path.realpath(launcher_for(binary_path)):
        return "here"
    if target and os.path.exists(target):
        return "elsewhere"
    return "stale"


def offer(binary_path, platform=None, env=None):
    """Whether the setup card offers "Add Angelo to your apps menu" for this install."""
    return state(binary_path, platform, env) in {"absent", "stale"}


def script_path():
    from _bpy_internal.platform import freedesktop
    return freedesktop.__file__


def register_async(binary_path, popen=subprocess.Popen):
    """Start upstream's registration for this user in the background; returns the process (or None when it could
    not start: the person can still use Preferences > System > Register)."""
    cmd = [sys.executable, "-s", script_path(), binary_path, "--action=register"]
    try:
        return popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    except OSError:
        return None


def register():
    """At the add-on's registration (Linux, with a window): :func:`refresh_stale` for this running Angelo."""
    import bpy
    refresh_stale(bpy.app.binary_path)


def refresh_stale(binary_path, platform=None, env=None, popen=subprocess.Popen):
    """At startup: an entry naming a folder that is gone now starts this install. Returns whether it started."""
    if state(binary_path, platform, env) != "stale":
        return False
    return register_async(binary_path, popen) is not None
