# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Persisted pending-pack markers for newly published version-3 full copies.

Native ordinary capture writes a marker in the same profile transaction as its
``READY`` record publication when a packing worker is running for the profile,
closing the gap before the snapshot worker's queue receives the ingestion task.
The retention planner defers byte-only removals for any marked full copy
regardless of queue state; ingestion clears the marker on adoption, skip,
failure or busy-retry exhaustion.

Storage: ``<profile>/checkpoint-pack-pending/<session>_<checkpoint>.pending``,
beside ``checkpoints`` rather than inside ``checkpoint.json`` or the checkpoint
folder, preserving downgrade compatibility with released builds that reject
unknown record fields or unrecognized checkpoint files (``checkpoint_policy.rst``).
"""

import os
from pathlib import Path

from .checkpoint_filesystem import (_file_info, _open_file, _private_directory, _read_json, _unlink_file,
                                    list_names, sync_directory)
from .checkpoint_policy import _identity, checkpoint_ref
from .checkpoint_transactions import _transaction, holds_transaction

FOLDER = "checkpoint-pack-pending"
SUFFIX = ".pending"


def _name(session_id, identity):
    return _identity(session_id) + "_" + _identity(identity) + SUFFIX


def _parse_name(name):
    if not name.endswith(SUFFIX):
        return None
    parts = name[:-len(SUFFIX)].split("_")
    if len(parts) != 2:
        return None
    try:
        return checkpoint_ref(parts[0], parts[1])
    except ValueError:
        return None


def mark(root, session_id, identity):
    """Persist a pending-pack marker under the caller's active profile transaction."""
    root = Path(root)
    if not holds_transaction(root):
        raise RuntimeError("Pending-pack marking requires the matching profile transaction")
    filename = _name(session_id, identity)
    with _private_directory(root / FOLDER, create=True) as folder:
        try:
            descriptor = _open_file(folder, filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            _file_info(folder, filename)
            return
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        sync_directory(folder)


def clear(root, session_id, identity, *, ignore_errors=False):
    """Remove a checkpoint's pending-pack marker if present."""
    try:
        filename = _name(session_id, identity)
        with _private_directory(Path(root) / FOLDER) as folder:
            _unlink_file(folder, filename)
            sync_directory(folder)
    except FileNotFoundError:
        return
    except (OSError, ValueError):
        if not ignore_errors:
            raise


def pending_refs(root):
    """Return frozenset of ``session/checkpoint`` refs with persisted pending-pack markers."""
    target = Path(root) / FOLDER
    try:
        os.stat(target, follow_symlinks=False)
    except FileNotFoundError:
        return frozenset()
    refs = set()
    try:
        with _private_directory(target) as folder:
            for name in list_names(folder):
                ref = _parse_name(name)
                if ref is None:
                    continue
                try:
                    _file_info(folder, name)
                except FileNotFoundError:
                    continue
                refs.add(ref)
    except FileNotFoundError:
        return frozenset()
    return frozenset(refs)


def _record_is_suspect(checkpoints, ref, by_ref):
    if by_ref is not None:
        item = by_ref.get(ref)
        return (item is None or item["state"] == "PRUNED" or item["state"] == "RESERVED"
                or (item["state"] == "READY" and item.get("storage", "full") != "full"))
    session_id, identity = ref.split("/")
    try:
        with _private_directory(checkpoints._session_store(session_id).folder(identity)) as folder:
            record = _read_json(folder, "checkpoint.json")
    except FileNotFoundError:
        return True
    except (OSError, ValueError, TypeError, RecursionError):
        return False
    if not isinstance(record, dict):
        return False
    state = record.get("state")
    return state != "READY" or record.get("storage", "full") != "full"


def drop_orphans(checkpoints, probed=None):
    """Remove markers whose checkpoint is gone, pruned, already stored, or an idle reservation."""
    marked = pending_refs(checkpoints.root)
    if not marked:
        return 0
    from .checkpoint_capture_state import capture_activity
    by_ref = {item["ref"]: item for item in probed["checkpoints"]} if probed is not None else None
    suspects = sorted(ref for ref in marked if _record_is_suspect(checkpoints, ref, by_ref))
    if not suspects:
        return 0
    removed = 0
    with _transaction(checkpoints.root):
        for ref in suspects:
            session_id, identity = ref.split("/")
            try:
                record = checkpoints._session_store(session_id).load(identity)
            except FileNotFoundError:
                record = None
            except (OSError, ValueError, TypeError, RecursionError):
                continue
            if record is not None:
                if record["state"] == "READY" and record.get("storage", "full") == "full":
                    continue
                if record["state"] == "RESERVED":
                    try:
                        if capture_activity(checkpoints.root, session_id, identity):
                            continue
                    except (OSError, ValueError, RuntimeError):
                        continue
            try:
                clear(checkpoints.root, session_id, identity)
                removed += 1
            except (OSError, ValueError):
                continue
    return removed
