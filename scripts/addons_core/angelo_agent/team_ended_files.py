# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ended files: an ending made durable without the team lock (``team-ended/<console>-<key>``).

Contract: doc/angelo/ai_providers.rst, "Whose credentials a window erases". A sign-in's ending (key: its id) or a Sign
Out (key: ``signout-<op>``) is written here first, create-only and whole before it is visible, and the next holder of
the team lock folds it into the shared record (``team_signins``). Standard library only; no bpy.
"""

import hashlib
import json
import os
import uuid
from pathlib import Path

from . import owned_paths

ENDED_DIR = "team-ended"


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _text(value):
    return value if isinstance(value, str) else ""


def _console_key(console_url):
    return hashlib.sha256(console_url.encode("utf-8")).hexdigest()[:16]


def write_ended(directory, console_url, key, now, sign_out, sid="", generation=""):
    """Create ``team-ended/<console>-<key>`` (create-only, synced with its folder) before anything else of an ending:
    it survives a lock timeout, a quit and a reload. ``key``: the sign-in id it ends, or a Sign Out's own operation id
    (``signout-<uuid>``, so a per-sign-in ending never masks it, and a sign-in still waiting for its id can sign out);
    ``sid``: the sign-in it came from, if any; ``now``: the ending's own time (a Sign Out's cutoff, ``covers``: every
    writer of the same operation passes the time it was made, and an existing file is never rewritten);
    ``generation``: the record's generation when it was made (a fold tells an older build's move after it). No secret
    in it. True when it is on disk."""
    if not directory or not key:
        return False
    folder = Path(directory) / ENDED_DIR
    try:
        owned_paths.require_writable(directory)
        folder.mkdir(exist_ok=True)
        path = folder / ("%s-%s" % (_console_key(console_url), key))
        if path.exists():
            return True
        # Whole before it is visible: written and synced under a temporary name, then linked to its own name (create
        # only: another window ending the same sign-in first is success), so a reader never sees half of it.
        temporary = folder / (".%s.%d.%s.tmp" % (path.name, os.getpid(), uuid.uuid4().hex[:8]))
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(handle, json.dumps({"t": now, "sign_out": bool(sign_out), "sid": sid or "",
                                         "gen": generation or ""}).encode("utf-8"))
            os.fsync(handle)
        finally:
            os.close(handle)
        try:
            os.link(temporary, path)
        except FileExistsError:
            pass
        finally:
            os.unlink(temporary)
        if os.name != "nt":
            descriptor = os.open(folder, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    except OSError:
        return False
    return True


def read_ended(directory, console_url, generations=None):
    """``{key: (time, sign_out, sid)}`` of this console's ended files (none when the folder can't be read); a
    ``generations`` dict gets each one's ``{key: generation}``. A file that can't be read or parsed still counts, by
    its name (a Sign Out's ``signout-`` key stays a Sign Out) and its file time."""
    if not directory:
        return {}
    prefix, found = _console_key(console_url) + "-", {}
    try:
        names = os.listdir(Path(directory) / ENDED_DIR)
    except OSError:
        return {}
    for name in names:
        if not name.startswith(prefix):   # Another console's, or a temporary name being written (".…tmp").
            continue
        path, key = Path(directory) / ENDED_DIR / name, name[len(prefix):]
        try:
            value = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            value = {}
        value = value if isinstance(value, dict) else {}
        if not _number(value.get("t")):   # Unreadable: its file time, the latest it can have been made.
            try:
                value = {"t": path.stat().st_mtime, "sign_out": key.startswith("signout-")}
            except OSError:
                continue   # Gone meanwhile (folded): nothing to count.
        sid = value.get("sid") if isinstance(value.get("sid"), str) else ("" if key.startswith("signout-") else key)
        found[key] = (value["t"], value.get("sign_out") is True or key.startswith("signout-"), sid)
        if generations is not None:
            generations[key] = _text(value.get("gen"))
    return found


def remove_ended(directory, console_url, key):
    try:
        owned_paths.require_writable(directory)
        os.unlink(Path(directory) / ENDED_DIR / ("%s-%s" % (_console_key(console_url), key)))
    except OSError:
        pass   # Folded already: a second fold changes nothing.
