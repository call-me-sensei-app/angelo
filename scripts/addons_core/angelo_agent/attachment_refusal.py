# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A script refused for opening a chat attachment's private copy, told what was refused and the route (2.2.0).

The confinement refuses any open of Angelo's state folder with one reason (``script_confinement.PRIVATE``: "private
settings, keys, approvals or connection records") and the refused path in parentheses (C ``refuse``: "reason
(what)"). For the chat's own attachment snapshots (``<state>/references/<chat>/<file id>.<ext>``) that reason misled
the agent and the person (a 2.1.0 user report: a picture the person attached, refused twice as "settings,
keys"). ``explain`` rewrites exactly that refusal, wherever the script's result carries it (its error, its printed
output, a value it caught and returned), into one that says it was an attached file and names the route,
``angelo_attachment_file`` with the file's reference id. The confinement itself is unchanged: the file stays
refused, and every other private path keeps the original reason.

* Only a path inside this state folder's ``references`` folder is rewritten, matched by its parts (``/`` or ``\\``,
  case-folded on Windows), never a path that merely names a ``references`` folder elsewhere.
* The private path is never echoed: the new text names only the reference id (the file's own name, which the model
  already has) or nothing for the folder itself. Whether that id is this chat's is the tool's to decide: it refuses
  another chat's file, so nothing here widens what a script or the model reaches.
* ``PERSON`` is the person's headline for such a failure (``activity_text.friendly_error``), translated where drawn.
* ``without_paths``: text a host route passes on from elsewhere (an importer's error naming the file it read, an
  image load's "Cannot read '%s'") with each named local path in every spelling replaced by a label, and the home
  folder by ``~``: the model never reads a local absolute path or the user name in it (2.2.0 review r2 M3).

No ``bpy``: host tests call ``explain`` with a state folder and a platform.
"""

import ntpath
import posixpath
import re
import uuid

from .script_confinement import PRIVATE
from .ui_text import n_

FILE = ("An agent script can't open the chat's own copy of an attached file (reference {id}). Call "
        "angelo_attachment_file {{\"reference\": \"{id}\"}}: Angelo brings a picture in as image (packed in "
        "bpy.data.images) or a model as objects, which a script then uses by name. A text file is read with "
        "angelo_read_reference. If it can't be brought in, tell the person before working from it.")   # i18n: model-facing
FOLDER = ("An agent script can't open the folder where the chat keeps attached files. Call angelo_attachment_file "
          "{reference}: Angelo brings a picture in as image or a model as objects, by name.")   # i18n: model-facing
LEAD = "An agent script can't open the chat's own copy of an attached file"   # FILE's start.
FOLDER_LEAD = "An agent script can't open the folder where the chat keeps attached files"   # FOLDER's start.
PERSON = n_("A script tried to open an attached file where Angelo keeps it. The agent asks Angelo to bring attachments "
            "into the scene instead.")
_REFUSED = re.compile(re.escape(PRIVATE) + r" \(([^()\r\n]{1,4096})\)")
_MAX_DEPTH, _MAX_ITEMS = 4, 200


def _parts(path, windows):
    module = ntpath if windows else posixpath
    normal = module.normpath(path.replace("/", "\\") if windows else path)
    parts = [part for part in re.split(r"[\\/]+", normal) if part]
    return [part.casefold() for part in parts] if windows else parts


def _case(name, windows):
    return name.casefold() if windows else name


def _uuid(text):
    try:
        return str(uuid.UUID(text)) == text.lower()
    except (ValueError, AttributeError):
        return False


def attachment_id(path, state_dir, windows=False):
    """For a path inside ``<state_dir>/references``: the file's reference id, "" for the folder or a chat's folder;
    "" for anything in the copies folder (``attachment_file.FOLDER``); None for any other path."""
    if not path or not state_dir:
        return None
    copies = _parts(str(state_dir), windows) + [_case("attachment-copies", windows)]
    parts = _parts(str(path), windows)
    if parts[:len(copies)] == copies:
        return ""
    root = _parts(str(state_dir), windows) + ["references"]
    if len(parts) < len(root) or parts[:len(root)] != root:
        return None
    rest = parts[len(root):]
    if len(rest) <= 1:
        return "" if not rest or _uuid(rest[0]) else None
    stem = rest[1].rsplit(".", 1)[0] if len(rest) == 2 else ""
    return stem.lower() if _uuid(rest[0]) and _uuid(stem) else ("" if _uuid(rest[0]) else None)


def _spellings(path, windows):
    """``path`` as text may carry it: as given, resolved (macOS ``/var`` is ``/private/var``), with either separator
    on Windows, and with backslashes doubled as ``%r`` and ``repr`` write them."""
    import os
    found = {str(path)}
    if not windows:
        try:
            found.add(os.path.realpath(str(path)))
        except (OSError, ValueError):
            pass
    else:
        found |= {item.replace("\\", "/") for item in found} | {item.replace("/", "\\") for item in found}
    found |= {item.replace("\\", "\\\\") for item in found}
    return {item.rstrip("/\\") for item in found if len(item.rstrip("/\\")) > 1}


def without_paths(text, named, windows=None, home=None):
    """``text`` with every spelling of each ``(path, label)`` in ``named`` replaced by its label (the longest first,
    so a file inside a named folder keeps its own label), then the home folder by ``~``; anything else unchanged."""
    if not isinstance(text, str) or not text:
        return text
    import os
    import sys
    windows = sys.platform == "win32" if windows is None else windows
    home = os.path.expanduser("~") if home is None else home
    pairs = [(spelling, label) for path, label in [*named, (home, "~")] if path
             for spelling in _spellings(path, windows)]
    for spelling, label in sorted(pairs, key=lambda pair: -len(pair[0])):
        text = re.sub(re.escape(spelling), lambda _match: label, text, flags=re.IGNORECASE if windows else 0)
    return text


def explain(text, state_dir, windows=False):
    """``text`` with each private refusal of an attachment's copy said as such (``FILE``, ``FOLDER``); any other text
    unchanged."""
    if not isinstance(text, str) or PRIVATE not in text:
        return text

    def said(match):
        found = attachment_id(match.group(1), state_dir, windows)
        if found is None:
            return match.group(0)
        return FILE.format(id=found) if found else FOLDER
    return _REFUSED.sub(said, text)


def explain_result(result, state_dir, windows=False):
    """A script's tool result with every string it carries explained (its error, output, read-back), bounded in depth
    and size; the same object when nothing needed it."""
    def walk(value, depth):
        if isinstance(value, str):
            return explain(value, state_dir, windows)
        if depth >= _MAX_DEPTH:
            return value
        if isinstance(value, dict) and len(value) <= _MAX_ITEMS:
            return {key: walk(item, depth + 1) for key, item in value.items()}
        if isinstance(value, list) and len(value) <= _MAX_ITEMS:
            return [walk(item, depth + 1) for item in value]
        return value
    if PRIVATE not in repr(result):
        return result
    return walk(result, 0)


def in_script_result(result):
    """``explain_result`` for a script run in this app: the state folder Angelo keeps attachments under, on this
    platform. A folder that can't be read leaves the result as it is."""
    if PRIVATE not in repr(result):
        return result
    import sys
    try:
        from .ui import state_directory
        folder = state_directory()
    except Exception:   # noqa: BLE001 - no state folder known: the refusal keeps its own words.
        return result
    return explain_result(result, folder, sys.platform == "win32")
