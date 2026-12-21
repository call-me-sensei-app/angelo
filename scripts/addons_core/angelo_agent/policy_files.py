# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reading one policy file for ``managed_policy`` (which re-exports these): a dictionary or None, never an error, and
for a caller that must know (``gemini_subscription._checked_read``) whether a present file couldn't be read and what
each open read, bound to the file it held. Split from ``managed_policy`` (size rule). Standard library only; no bpy.
"""

import json
import os

MAX_FILE = 64 * 1024


def _parse_plist(data):
    import plistlib
    from xml.parsers.expat import ExpatError
    try:
        return plistlib.loads(data)
    except (plistlib.InvalidFileException, ExpatError):
        return None


def _read_plist(path, failed=None, observe=None):
    """A plist file's top-level dictionary; None when it is missing, oversized or not a dictionary. ``failed(path)``,
    ``observe(path, data, identity)``: ``_read``'s."""
    return _read(path, _parse_plist, failed, (), observe)


def _read_json(path, failed=None, observe=None):
    return _read(path, json.loads, failed, (), observe)


def _read(path, parse, failed, errors, observe=None):
    """``parse`` of the file at ``path`` when it is a dictionary, else None (missing, unreadable, oversized, too deep,
    truncated XML of a policy being rewritten: never an error). ``failed(path)`` hears of every None but a missing
    file, decided by this read's own open, never a later look (r12): only ``FileNotFoundError`` from the open, with no
    entry at the path, is missing (an entry whose link points nowhere now is there, r13); any error after the open is
    a present, unreadable file.

    ``observe(path, data, identity)`` hears what this open read: its bytes (at most ``MAX_FILE`` + 1, or None when it
    read none) and the identity of the file it held (``_held``: a comparison key, None when it can't be told). Nothing
    ``observe`` does can stop this read; an observer that fails is reported through ``failed`` (r18)."""
    data, identity, resolved = None, None, _resolved(path) if observe is not None else None
    try:
        handle = open(path, "rb")
    except FileNotFoundError:
        if observe is not None:
            same = resolved is not None and resolved == _resolved(path)
            _observe(observe, failed, path, None, _key(resolved) if same else None)
        if failed is not None and os.path.lexists(path):
            failed(path)
        return None
    except (OSError, ValueError):
        value = None
    else:
        try:
            with handle:
                data = handle.read(MAX_FILE + 1)
                identity = _held(handle, path, resolved) if observe is not None else None
            value = parse(data) if len(data) <= MAX_FILE else None
        except (OSError, ValueError, RecursionError) + errors:
            value = None
    if observe is not None:
        _observe(observe, failed, path, data, identity)
    if not isinstance(value, dict):
        if failed is not None:
            failed(path)
        return None
    return value


def _resolved(path):
    """``path`` with every link and ``.``/``..`` resolved, in the file system's own spelling (for file calls); None
    when that can't be told (no working folder, a loop)."""
    try:
        return os.path.realpath(path)
    except (OSError, ValueError, RuntimeError):
        return None


def _key(resolved):
    """A resolved path as a comparison key: case-folded where the file system ignores case (never used for a file
    call: a case-sensitive Windows folder keeps its spelling, r18)."""
    return os.path.normcase(resolved)


def _held(handle, path, resolved):
    """The key of the file this open holds, when ``path`` resolved to it both before the open and after the read (so
    the bytes are that file's), else None: a link retargeted at any point between resolving, opening and reading can't
    pass its bytes off as another file's (r17, r18)."""
    try:
        if resolved is None or _resolved(path) != resolved:
            return None
        return _key(resolved) if os.path.samestat(os.fstat(handle.fileno()), os.stat(resolved)) else None
    except (OSError, ValueError):
        return None


def _observe(observe, failed, path, data, identity):
    try:
        observe(path, data, identity)
    except Exception:  # noqa: BLE001 - an observer never stops a read (other features still need the policy, r17).
        if failed is not None:   # ...but what it couldn't record is not evidence of a clean read (r18).
            failed(path)
