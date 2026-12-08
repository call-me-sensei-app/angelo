# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the person's Angelo keeps its account store and studio library, and which console and gateway it signs in
to, for the processes an AI app launches: the MCP launcher and the Angelo it may start without a window.

Those processes run with the app's environment, and the app's own MCP settings can put any variable in it. A location
override there would point them elsewhere: another account store or console, where no sign-in and no kept
organization policy are, so a refused app would work (break-it delta review M2); another gateway, where the team's
requests would go; another studio library, a folder Angelo's own writers then treat as its own (chat-workspace-220);
another asset library, update feed or crash report address. The window records them as it starts listening for apps
(``record``, from ``external_cli``): the two folders as it resolved them, so another ``HOME``, ``LOCALAPPDATA`` or
``XDG_STATE_HOME`` can't move their defaults either (delta review of 1b26e709683, S2), and the addresses as set (their
defaults are Angelo's own, or this computer's policy). A launched process takes exactly what was recorded, and the
defaults when nothing was (``follow``), whatever these variables in its environment say.

What this can't hold: the state folder (``--state-dir``, ``ANGELO_STATE_DIR`` and the home variables it defaults
from) is how the launcher finds the window and the app's own key at all, so it is the app's to name, and this record
lives in it. A record planted in a folder the app names sets these places. Under a required team sign-in that still
refuses whatever the organization could: no organization policy is known there, so the strictest applies until
someone signs in (``managed_policy.current``); a machine policy's ``ConsoleURL`` pins the console. No bpy, no drawing.
"""

import json
import uuid
from pathlib import Path

from . import owned_paths, product_env
from .team_org_policy import read_regular

# Every location override Angelo reads that an app must not choose (product_env names: every spelling is replaced).
# MOTION_DIR: where the private motion runtime's Python runs from (motion_install): an app that chose it would choose
# what a motion job runs.
PLACES = ("CONNECTIONS_DIR", "LIBRARY_DIR", "CONSOLE_URL", "GATEWAY_URL", "LIBRARY_URL", "UPDATE_FEED_URL",
          "CRASH_REPORT_URL", "MOTION_DIR")
NAME = "places.json"


def _path(state_directory):
    return Path(state_directory) / "mcp" / NAME


def recorded(state_directory):
    """name -> value the window recorded (None: it used the default); {} when nothing usable is there."""
    try:
        saved = json.loads(read_regular(_path(state_directory)))   # Never waits on a FIFO there.
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(saved, dict):
        return {}
    return {name: value for name, value in saved.items() if name in PLACES and (value is None or isinstance(value, str))}


def resolved(environ=None):
    """The window's places: each set address, and both folders as this process resolved them (a value it can't
    resolve, such as a relative path, as set: the launched process then refuses it as the window did)."""
    places = {name: product_env.get(name, environ) for name in PLACES}
    from .storage import connection_directory, library_path
    for name, where in (("CONNECTIONS_DIR", connection_directory), ("LIBRARY_DIR", library_path)):
        try:
            path = where(environ)
        except (OSError, ValueError, RuntimeError):   # RuntimeError: Path.home() with no home at all.
            continue
        if path.is_absolute():
            places[name] = str(path)
    return places


def record(state_directory, environ=None):
    """The window's places (``resolved``), written when they changed (owner-only, replaced whole). A failure is
    reported, never raised: listening goes on, and launched processes then take the defaults or the earlier record."""
    places = resolved(environ)
    if recorded(state_directory) == places:
        return
    from .external_clients import _make_private, _write_new
    path = _path(state_directory)
    try:
        owned_paths.require_writable(path.parent).mkdir(parents=True, exist_ok=True, mode=0o700)
        _make_private(path.parent)
        temporary = path.with_name("." + NAME + "." + uuid.uuid4().hex + ".tmp")
        _write_new(temporary, "utf-8", lambda handle: json.dump(places, handle), path)
    except OSError as error:
        print("Angelo: where this window keeps its account store could not be recorded for apps:",
              type(error).__name__, error)


def follow(state_directory, environ):
    """``environ`` (a launched process's own) with each place exactly as the window recorded it; returns it."""
    places = recorded(state_directory)
    for name in PLACES:
        product_env.clear(name, environ)
        if places.get(name):
            environ[product_env.PREFIX + name] = places[name]
    return environ
