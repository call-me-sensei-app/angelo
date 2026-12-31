# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The open document's file as Blender read or wrote it, never as a later stat finds its path. No ``bpy``.

A stat of the path taken after Blender read the file (``load_post``) or after its save renamed the written file into
place (``save_post``) could find a file another program put there in between (a sync client restoring an older copy
of the document), and the document's chats would bind to that file (stat before read, release-1010 audit).

* A load: the file Blender read, identified on the descriptor it read through (``loaded``). Where a process has no
  such identity, the file is identified at ``load_pre``, before Blender reads it (``reading``), and again after
  (``read``); when the two differ it is unknown (None), so a chat is offered the document, never rebound to it.
* A save: Blender holds the finished temporary file open across its rename and identifies it through that handle
  (``BlendFileWriteParams::written``), and hands that to the save's ``save_post`` handlers (``_bpy._angelo_saved``,
  ``written``, ``saved``): the file it wrote, whatever is at the path by then.

The document open when the add-on registers was read before any handler ran: its identity is the one at first use
(``document_identity.current``), the one case with none from before.
"""

import os
import sys
from types import SimpleNamespace

_reading = None   # At load_pre: (the file Blender is about to read, its identity then).
_last_gen = (None, None)   # (canonical_path, [size, mtime_ns]) captured by the latest stat/load/save.


from . import document_continuity


def _canonical(path):
    return document_continuity.canonical(path)


def reading(filepath, identify):
    """``load_pre``: ``filepath`` (the file Blender is about to read) and ``identify(filepath)`` now, before the read."""
    global _reading
    if not filepath or document_continuity._is_remote_path(filepath):
        _reading = None
        return
    _reading = (filepath, identify(filepath))


def done_reading():
    """The load's identity came from Blender's read itself (``loaded``): the one taken before it is dropped."""
    global _reading
    _reading = None


def read(path, now, same_file):
    """The identity of the file Blender read at ``path``: ``now`` (taken after the read) when it is the file identified
    before the read (``same_file``), else None (unknown). A load whose read file is not at ``path`` (Recover reads the
    session file) has none from before and keeps ``now``, as before."""
    global _reading
    before, _reading = _reading, None
    if before is None or _canonical(before[0]) != _canonical(path):
        return now
    return now if same_file(before[1], now) else None


def _native(name="saved_file"):
    """``_bpy._angelo_saved.<name>()``, or None where this process has no such binary (a test, an older build)."""
    try:
        from _bpy import _angelo_saved
        return getattr(_angelo_saved, name)()
    except Exception:  # noqa: BLE001 - no such binary (a test, an older build), or it could not answer: none.
        return None


def written(path):
    """``st_dev``, ``st_ino``, ``st_size``, ``st_mtime_ns`` (and on macOS ``st_birthtime``) of the file the save
    whose ``save_post`` handlers run now wrote at ``path``, as the save identified the file it wrote; None where
    the save gave none (a process without it, a write it could not identify, a ``save_post`` of another kind)."""
    return _stat_like(_native(), path)


def loaded(path):
    """The same fields of the file the last load read at ``path``, identified on the descriptor Blender read it
    through as it opened it (``_bpy._angelo_saved.read_file``): never a stat of the path before or after the load,
    either of which can be of another file (one put there and moved away again around the read). None where the
    load gave none (a process without it, another file read last, a file it could not identify)."""
    return _stat_like(_native("read_file"), path)


def _stat_like(found, path):
    if found is None or not path or _canonical(found[0]) != _canonical(path):
        return None
    _path, device, inode, size, modified_ns, created_ns = found
    fields = dict(st_dev=device, st_ino=inode, st_size=size, st_mtime_ns=modified_ns)
    if sys.platform == "darwin":   # The birth time as this CPython's os.stat gives it (3.13: a float only).
        fields["st_birthtime"] = created_ns // 1_000_000_000 + (created_ns % 1_000_000_000) * 1e-9
        if hasattr(os.stat_result, "st_birthtime_ns"):
            fields["st_birthtime_ns"] = created_ns
    return SimpleNamespace(**fields)


def saved(path):
    """``written(path)``; None where the save gave none (unknown): a stat of ``path`` now could find a file another
    program put there after the save, which is the order this module exists to avoid (release-1010 audit re-check 3).
    Every caller treats None as a file it can't vouch for (the engine-link write-back refuses; a chat is offered)."""
    return written(path)


def identity_of(info):
    """``document_identity.file_identity`` of a stat (or ``written``/``loaded``) taken already: [device, file number,
    creation stamp], or None without a file number."""
    if not info.st_ino:
        return None
    stamp = 0
    if sys.platform == "darwin":
        stamp = getattr(info, "st_birthtime_ns", None)
        if stamp is None:
            stamp = int(getattr(info, "st_birthtime", 0) * 1_000_000_000)
    return [int(info.st_dev), int(info.st_ino), int(stamp)]


def gen_of(info):
    """[size, mtime_ns] generation evidence from a stat (or ``written``/``loaded``), or None."""
    size = getattr(info, "st_size", None)
    mtime_ns = getattr(info, "st_mtime_ns", None)
    if type(size) is int and size >= 0 and type(mtime_ns) is int:
        return [size, mtime_ns]
    return None


def note_gen(path, info):
    """Remember ``[size, mtime_ns]`` for ``path`` (side-channel for ``document_identity`` so mocked identity helpers keep working)."""
    global _last_gen
    _last_gen = (_canonical(path), gen_of(info)) if path and info is not None else (None, None)


def last_gen(path):
    """Return the remembered ``[size, mtime_ns]`` for ``path``, or None."""
    if not path or _last_gen[0] != _canonical(path):
        return None
    return list(_last_gen[1]) if _last_gen[1] is not None else None


def native_tuple(found):
    """(identity_of, gen_of) directly from a native 6-tuple ``(path, dev, ino, size, mtime_ns, created_ns)``."""
    if not (isinstance(found, tuple) and len(found) == 6):
        return None, None
    _path, device, inode, size, modified_ns, created_ns = found
    fields = dict(st_dev=device, st_ino=inode, st_size=size, st_mtime_ns=modified_ns)
    if sys.platform == "darwin":
        fields["st_birthtime"] = created_ns // 1_000_000_000 + (created_ns % 1_000_000_000) * 1e-9
        fields["st_birthtime_ns"] = created_ns
    info = SimpleNamespace(**fields)
    # (0, 0) is the explicit missing-generation sentinel synced when original file generation was unavailable.
    gen = None if (size == 0 and modified_ns == 0) else gen_of(info)
    return identity_of(info), gen


def at_load(path, identify, same_file):
    """In ``load_post``: the identity (``identity_of``) of the file the load read at ``path`` (``loaded``); where the
    process gives none, ``identify(path)`` after the read, which must be the file identified before it (``read``)."""
    found = loaded(path)
    if found is None:
        note_gen(None, None)
        if document_continuity._is_remote_path(path):
            done_reading()
            return None
        return read(path, identify(path), same_file)
    done_reading()
    note_gen(path, found)
    return identity_of(found)


def at_save(path):
    """In a ``save_post`` handler: the identity (``identity_of``) of the file the running save wrote at ``path``
    (``written``); None (unknown) when it gave none, never a stat of ``path`` after the save's rename: a later load
    then offers the chats the document, never rebinds them."""
    found = written(path)
    note_gen(path, found)
    return identity_of(found) if found is not None else None


_BIDI = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def valid_text(value, limit):
    try:
        return isinstance(value, str) and len(value) <= limit and "\0" not in value and value.encode("utf-8") is not None
    except UnicodeError:
        return False


def display_name(path):
    """The file's name as the composer shows it: control and BiDi override characters as U+FFFD."""
    import unicodedata
    name = os.path.basename(path) or "?"
    return "".join("\ufffd" if (unicodedata.category(char) == "Cc" or char in _BIDI) else char for char in name)


def stored_state(scenes, prop, id_re, local_fn):
    """(id_or_None, state) across local scenes: ``"stamped"``, ``"unstamped"``, or ``"conflicting"``."""
    seen = set()
    for scene in scenes:
        if not local_fn(scene):
            continue
        raw = scene.get(prop)
        if raw is None:
            continue
        if not isinstance(raw, str) or not id_re.fullmatch(raw):
            return None, "conflicting"
        seen.add(raw)
        if len(seen) > 1:
            return None, "conflicting"
    return (next(iter(seen)), "stamped") if len(seen) == 1 else (None, "unstamped")


def clean_record(value, id_re, max_path):
    """A saved ``document_file`` as this build reads it, else None (supports 128-bit Windows file IDs)."""
    if not isinstance(value, dict) or not ({"id", "path", "scene", "file"} <= set(value) <= {"id", "path", "scene", "file", "stamped", "gen"}):
        return None
    identity, path, scene, file = value["id"], value["path"], value["scene"], value["file"]
    if (identity is not None and not (isinstance(identity, str) and id_re.fullmatch(identity))) or not (valid_text(path, max_path) and valid_text(scene, max_path)):
        return None
    if file is not None and not document_continuity.valid_file(file):
        return None
    out = {"id": identity, "path": path, "scene": scene, "file": list(file) if file is not None else None}
    if "stamped" in value:
        if type(value["stamped"]) is not bool:
            return None
        out["stamped"] = value["stamped"]
    if "gen" in value and value["gen"] is not None:
        if not document_continuity.valid_gen(value["gen"]):
            return None
        out["gen"] = list(value["gen"])
    return out


def restore_stamps(prior, prop):
    for scene, had, prev in prior or ():
        try:
            if had:
                scene[prop] = prev
            elif prop in scene:
                del scene[prop]
        except (TypeError, AttributeError, RuntimeError, ReferenceError):
            pass
