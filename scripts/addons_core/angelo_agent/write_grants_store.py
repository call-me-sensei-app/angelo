# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-chat identity-checked write grants (the refusal card's write-grant kind for ``context_folder_grants``).

Stored in C's ``CONTEXT_FOLDERS`` ledger under ``<chat>/write/<grant id>`` -> ``<sha256>:<R|F>`` (digest of
real path, device and inode, plus the ``recursive`` flag so Python memory cannot widen a non-recursive
Desktop/Documents grant) and persisted beside ``folders`` in ``context-folders.json`` under
``"write_grants"``.

Standard library only; no ``bpy``.
"""

import os
import re
import stat
import time
import uuid
from pathlib import Path

from . import context_folder_root, grant_authority
from . import write_roots_policy as policy

WRITE = "write"
MAX_WRITE_GRANTS = 32
_HEX16 = re.compile(r"^[0-9a-f]{16}$")


class NonGrantableFolderError(ValueError):
    """Target folder is hidden, startup, program, or lacks a stable identity."""


class WriteGrantLimitError(ValueError):
    """Per-chat write grant limit (``MAX_WRITE_GRANTS``) has been reached."""


def write_key(chat_id, grant_id):
    return "%s/%s/%s" % (chat_id, WRITE, grant_id)


def write_value(real, device, inode, recursive):
    return "%s:%s" % (context_folder_root.digest(real, device, inode), "R" if recursive else "F")


def _valid_write_record(item):
    return (isinstance(item, dict) and isinstance(item.get("id"), str) and bool(_HEX16.match(item["id"]))
            and isinstance(item.get("path"), str) and isinstance(item.get("real"), str)
            and type(item.get("device")) is int and type(item.get("inode")) is int
            and type(item.get("recursive")) is bool and type(item.get("at")) in (int, float))


def _clean_record(item):
    return {name: item[name] for name in ("id", "path", "real", "device", "inode", "recursive", "at")}


def _live_identity(folder):
    real = os.path.realpath(str(folder))
    info = os.stat(real)
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("Choose a folder")
    return real, info.st_dev, info.st_ino


def load_chat(chat_id, value, writes_out, pairs_out):
    """Extract valid ``write_grants`` entries for ``chat_id`` from a loaded JSON chat dict."""
    raw_list = value.get("write_grants")
    if not isinstance(raw_list, list):
        return
    records = []
    for item in raw_list[:MAX_WRITE_GRANTS]:
        if not _valid_write_record(item) or any(r["id"] == item["id"] for r in records):
            continue
        rec = _clean_record(item)
        records.append(rec)
        pairs_out.append((write_key(chat_id, rec["id"]),
                          write_value(rec["real"], rec["device"], rec["inode"], rec["recursive"])))
    if records:
        writes_out[chat_id] = records


def _held_records(grants, chat_id):
    grants._mirror()
    records = grants._write_grants.get(chat_id) or ()
    held = []
    for rec in records:
        expected = write_value(rec["real"], rec["device"], rec["inode"], rec["recursive"])
        if grant_authority.value(grant_authority.CONTEXT_FOLDERS, write_key(chat_id, rec["id"])) == expected:
            held.append(rec)
    return held


def merge_snapshot(grants, chats):
    """Add held write grants into ``Grants._snapshot()``'s ``chats`` dict (C's view only)."""
    for chat_id in list(grants._write_grants):
        held = _held_records(grants, chat_id)
        if not held:
            continue
        entry = chats.get(chat_id)
        if entry is None:
            chats[chat_id] = {"folders": [], "working": None, "write_grants": [dict(r) for r in held]}
        else:
            entry["write_grants"] = [dict(r) for r in held]


def write_grants(grants, chat_id):
    """Return identity-verified write grants for ``chat_id``; any moved/replaced folder is dropped."""
    verified = []
    for rec in _held_records(grants, chat_id):
        try:
            real, device, inode = _live_identity(rec["path"])
        except (OSError, ValueError):
            continue
        if (real, device, inode) != (rec["real"], rec["device"], rec["inode"]):
            continue
        if inode == 0 or policy.is_hidden_or_config_base(rec["path"]) or policy.is_hidden_or_config_base(
                real, already_real=True):
            continue
        verified.append({
            "id": rec["id"],
            "path": Path(rec["path"]),
            "real": real,
            "identity": (device, inode),
            "recursive": bool(rec["recursive"]) and not policy.is_broad_base(real),
        })
    return verified


def grant_write(grants, chat_id, folder, *, recursive=False, expected_identity=None):
    """Record a per-chat identity-checked write grant in C and disk (person grant scope required)."""
    grants._ready()
    if not isinstance(chat_id, str) or not chat_id or "/" in chat_id:
        raise ValueError("Invalid chat id")
    target = Path(folder)
    if not target.is_absolute() or target.is_symlink() or not target.is_dir():
        raise ValueError("Choose a folder")
    real, device, inode = _live_identity(target)
    if inode == 0:
        raise NonGrantableFolderError("Folder has no stable identity")
    if expected_identity is not None:
        exp = tuple(expected_identity)
        if len(exp) != 2 or exp[1] == 0 or (device, inode) != exp:
            raise ValueError("Folder moved or changed")
    if policy.is_hidden_or_config_base(str(target)) or policy.is_hidden_or_config_base(real, already_real=True):
        raise NonGrantableFolderError("Hidden, startup or program folders cannot be granted")
    allow_recursive = bool(recursive) and not policy.is_broad_base(real)

    held = _held_records(grants, chat_id)
    stale = []
    active_held = []
    for existing in held:
        same_id = (existing["device"], existing["inode"]) == (device, inode)
        same_real = existing["real"] == real
        if same_id and same_real:
            if existing["recursive"] or not allow_recursive:
                return existing["id"]
            # Upgrade non-recursive -> recursive only when allowed and explicitly requested.
            updated = dict(existing, path=str(target), recursive=True, at=time.time())
            ledger_key = write_key(chat_id, updated["id"])
            old_val = write_value(existing["real"], existing["device"], existing["inode"], existing["recursive"])
            new_val = write_value(updated["real"], updated["device"], updated["inode"], updated["recursive"])
            grant_authority.record(grant_authority.CONTEXT_FOLDERS, ledger_key, new_val)
            prev = dict(grants._write_grants)
            try:
                replaced = [updated if r["id"] == updated["id"] else r for r in held]
                grants._write_grants = dict(prev, **{chat_id: replaced})
                grants._save()
            except BaseException:
                grant_authority.forget(grant_authority.CONTEXT_FOLDERS, ledger_key)
                try:
                    grant_authority.record(grant_authority.CONTEXT_FOLDERS, ledger_key, old_val)
                except PermissionError:
                    pass
                grants._write_grants = prev
                raise
            return updated["id"]
        if same_id or same_real:
            # Renamed on same volume (same inode, new canonical path) or replaced at same path: prune stale grant.
            stale.append(existing)
        else:
            active_held.append(existing)

    if len(active_held) >= MAX_WRITE_GRANTS:
        raise WriteGrantLimitError("Too many write grants for this chat")
    grant_id = uuid.uuid4().hex[:16]
    record = {
        "id": grant_id,
        "path": str(target),
        "real": real,
        "device": device,
        "inode": inode,
        "recursive": allow_recursive,
        "at": time.time(),
    }
    ledger_key = write_key(chat_id, grant_id)
    ledger_val = write_value(real, device, inode, allow_recursive)
    for old_rec in stale:
        grant_authority.forget(grant_authority.CONTEXT_FOLDERS, write_key(chat_id, old_rec["id"]))
    grant_authority.record(grant_authority.CONTEXT_FOLDERS, ledger_key, ledger_val)
    prev = dict(grants._write_grants)
    try:
        grants._write_grants = dict(prev, **{chat_id: active_held + [record]})
        grants._save()
    except BaseException:
        grant_authority.forget(grant_authority.CONTEXT_FOLDERS, ledger_key)
        for old_rec in stale:
            try:
                grant_authority.record(
                    grant_authority.CONTEXT_FOLDERS, write_key(chat_id, old_rec["id"]),
                    write_value(old_rec["real"], old_rec["device"], old_rec["inode"], old_rec["recursive"]),
                )
            except PermissionError:
                pass
        grants._write_grants = prev
        raise
    return grant_id


def revoke_write(grants, chat_id, grant_id=None):
    """Revoke one write grant or every write grant of ``chat_id`` (narrowing first in C)."""
    grants._ready()
    existing = list(grants._write_grants.get(chat_id) or ())
    if not existing:
        return False
    if grant_id is None:
        removed = existing
        rest = []
    else:
        removed = [r for r in existing if r["id"] == grant_id]
        if not removed:
            return False
        rest = [r for r in existing if r["id"] != grant_id]
    for rec in removed:
        grant_authority.forget(grant_authority.CONTEXT_FOLDERS, write_key(chat_id, rec["id"]))
    updated = dict(grants._write_grants)
    if rest:
        updated[chat_id] = rest
    else:
        updated.pop(chat_id, None)
    grants._write_grants = updated
    grants._save()
    return True


def forget_chat(grants, chat_id):
    """Forget every write grant of ``chat_id`` in C and memory (caller saves)."""
    existing = grants._write_grants.get(chat_id)
    if not existing:
        return False
    updated = dict(grants._write_grants)
    updated.pop(chat_id, None)
    grants._write_grants = updated
    for rec in existing:
        grant_authority.forget(grant_authority.CONTEXT_FOLDERS, write_key(chat_id, rec["id"]))
    return True
