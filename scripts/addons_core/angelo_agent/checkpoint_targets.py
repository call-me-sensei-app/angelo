# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Checkpoint journal target validation and Angelo-managed workspace admission.

Enforces a fail-closed allowlist for any target lying under a profile's state
directory (``store.root``), whether or not that directory lives inside an OS
app-profile path (macOS ``~/Library``, Windows ``%APPDATA%``, Linux ``~/.config``),
and keeps deleted-chat or removed ``earlier-workspace`` targets inspectable and
prunable without losing confinement.
"""

import os
import stat
from pathlib import Path

from . import chat_workspace, private_conventions, storage
from .checkpoint_policy import journal_file_limit
from .checkpoint_timeline import read_timeline, version_key
from .files import BLOCKED, PRIVATE_MESSAGE, FileWorkspace, relative_path

_PROFILE_FAMILIES_FOLDED = frozenset(name.casefold() for name in storage.NATIVE_PROFILE_FAMILIES)
_MOVE_PROGRESS_FOLDED = frozenset({
    chat_workspace.MOVE_PROGRESS.casefold(),
    (chat_workspace.MOVE_PROGRESS + ".tmp").casefold(),
})
_ANGELO_OWN_FOLDED = frozenset(name.casefold() for name in chat_workspace.ANGELO_OWN)


def _folded_key(path):
    return private_conventions.key(path).casefold()


def _exact_path(path, expected):
    return path == expected and str(path) == str(expected)


def managed_workspace_kind(store, root, *, allow_legacy=True, allow_cross_chat=False):
    """Classify ``root`` when it lies inside ``store.root`` (case-folded).

    Returns ``"own"``, ``"earlier"``, ``"legacy"``, or ``"cross_chat"`` for an explicitly authorized
    Angelo-managed workspace directly under ``store.root``, ``None`` when ``root`` lies outside
    ``store.root``, or raises ``ValueError`` for any other path inside ``store.root``.
    """
    if not private_conventions.inside(_folded_key(root), _folded_key(store.root)):
        return None
    own = store._own()
    if own is not None and _exact_path(root, own):
        return "own"
    if allow_legacy:
        earlier = chat_workspace._earlier_folder(store.root, str(root))
        if earlier is not None and _exact_path(root, earlier) and any(
                chat_workspace._earlier_folder(store.root, move.get("folder")) == earlier
                for move in chat_workspace.moves(store.root)):
            return "earlier"
        legacy = store.root / chat_workspace.LEGACY
        if _exact_path(root, legacy) and not legacy.is_symlink() and not legacy.is_junction():
            return "legacy"
    if (allow_cross_chat and _exact_path(root.parent, chat_workspace.parent(store.root))
            and chat_workspace.chat_id(root.name) == root.name):
        return "cross_chat"
    raise ValueError("Private application state is not a file journal target")


def restore_entry_created(store, evidence):
    """Cached creation timestamp for a migrated legacy restore entry (O(1) per restore boundary)."""
    clock = read_timeline(store)
    key = (clock["boundary"], clock.get("legacy_fingerprint"))
    cached = getattr(store, "_legacy_created_cache", None)
    if cached is None or cached[0] != key:
        mapping = {}
        for record in store._inventory(validate_targets=False)["checkpoints"]:
            created = record.get("created")
            for entry in record["files"]:
                mapping[version_key(entry)] = created
        store._legacy_created_cache = (key, mapping)
    return store._legacy_created_cache[1].get(version_key(evidence))


def resolve_legacy_restore_root(store, root, relative, evidence):
    """Resolve a pre-2.2.0 ``<state>/workspace`` root for a protected safety restore backup."""
    legacy = store.root / chat_workspace.LEGACY
    if _folded_key(root) != _folded_key(legacy):
        return root
    rel_parts = relative_path(relative).parts
    if rel_parts and rel_parts[0].casefold() in _ANGELO_OWN_FOLDED:
        raise ValueError("Private application state is not a file journal target")
    if not _exact_path(root, legacy):
        raise ValueError("Private application state is not a file journal target")
    return store._target_root({"root": str(root), "path": relative},
                              recorded_at=restore_entry_created(store, evidence))


def resolve_target(store, item, *, recorded_at=None, allow_legacy=True, allow_cross_chat=False):
    """Validate and resolve a checkpoint file-journal target path."""
    raw_root = Path(item["root"])
    if raw_root.is_symlink() or raw_root.is_junction() or any(part in BLOCKED for part in raw_root.parts):
        raise ValueError("Journal workspace links are not restorable")
    if raw_root.resolve() != raw_root:
        raise ValueError("Journal workspace links are not restorable")
    rel = relative_path(item["path"])
    rel_parts = rel.parts
    if any(part.casefold() in _PROFILE_FAMILIES_FOLDED for part in rel_parts):
        raise ValueError(PRIVATE_MESSAGE)
    raw_managed = managed_workspace_kind(store, raw_root, allow_legacy=allow_legacy,
                                         allow_cross_chat=allow_cross_chat)
    if raw_managed == "legacy":
        if rel_parts and rel_parts[0].casefold() in _ANGELO_OWN_FOLDED:
            raise ValueError("Private application state is not a file journal target")
        root = store._target_root(item, recorded_at=recorded_at)
        if not _exact_path(root, raw_root):
            if (root.is_symlink() or root.is_junction() or root.resolve() != root
                    or any(part in BLOCKED for part in root.parts)):
                raise ValueError("Journal workspace links are not restorable")
            managed = managed_workspace_kind(store, root, allow_legacy=allow_legacy,
                                             allow_cross_chat=allow_cross_chat)
        else:
            managed = raw_managed
    else:
        root = raw_root
        managed = raw_managed
    if managed is not None:
        for ancestor in (root, *root.parents):
            if _exact_path(ancestor, store.root):
                break
            if ancestor.is_symlink() or ancestor.is_junction():
                raise ValueError("Journal workspace links are not restorable")
        if managed == "earlier" and rel_parts and rel_parts[0].casefold() in _MOVE_PROGRESS_FOLDED:
            raise ValueError("Private application state is not a file journal target")
        if managed == "legacy" and rel_parts and rel_parts[0].casefold() in _ANGELO_OWN_FOLDED:
            raise ValueError("Private application state is not a file journal target")
    lexical = root / item["path"]
    if any(path.is_symlink() or path.is_junction() for path in (lexical, *lexical.parents) if path.is_relative_to(root)):
        raise ValueError("Journal targets cannot follow links")
    if managed is not None and not os.path.lexists(root):
        # A deleted chat's folder (moved to Recently Deleted) or a removed earlier-workspace folder must stay
        # inspectable and prunable inside OS app-profile paths without relying on os.stat(root) inode equality.
        if not rel_parts:
            raise ValueError("Private application state is not a file journal target")
        target = root / rel
    else:
        if managed is not None and not root.is_dir():
            raise ValueError("Journal workspace links are not restorable")
        own = root if managed is not None else store._own()
        target = FileWorkspace(root, own=own).path(item["path"])
    if target == root or (managed is None and private_conventions.inside(_folded_key(target), _folded_key(store.root))):
        raise ValueError("Private application state is not a file journal target")
    try:
        info = target.stat()
    except (FileNotFoundError, NotADirectoryError):
        info = None
    if info is not None and (not stat.S_ISREG(info.st_mode) or info.st_size > journal_file_limit(item)):
        raise ValueError("A journaled target is no longer a regular file within its bounded size limit; restore was not applied")
    return target
