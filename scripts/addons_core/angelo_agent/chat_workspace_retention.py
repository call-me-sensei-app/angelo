# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keep chat workspaces at the paths that Blender documents link to."""

import atexit
import os
import sys
import threading
import unicodedata
from bisect import bisect_left
from functools import cache, cached_property, lru_cache
from pathlib import Path

from . import main_wake, owned_paths, script_confinement

KEPT_FOR_DOCUMENT = "workspace_kept_for_document"
_PENDING_SUFFIX = "." + KEPT_FOR_DOCUMENT + ".pending"
_unwritten = set()
_saved_links = {}
_flush_failed = set()   # Targets already logged as failing to flush (logged once each).


class _LazyLog:
    def _logger(self):
        import logging
        return logging.getLogger(__name__)

    def warning(self, *args, **kwargs):
        return self._logger().warning(*args, **kwargs)

    def exception(self, *args, **kwargs):
        return self._logger().exception(*args, **kwargs)


_log = _LazyLog()


def _path_key(path):
    key = os.path.normcase(os.path.normpath(path))
    if sys.platform == "darwin":
        key = unicodedata.normalize("NFC", key).casefold()
    return key


def _keep_record(workspace):
    return workspace.with_name(workspace.name + "." + KEPT_FOR_DOCUMENT).absolute()


def _pending_record(record):
    return record.with_name(record.name + ".pending")


def kept_for_document(workspace):
    """Both records live beside the workspace, outside the folder a chat can change."""
    record = _keep_record(workspace)
    return record in _unwritten or os.path.lexists(record) or os.path.lexists(_pending_record(record))


def _touch_record(path):
    try:
        owned_paths.require_writable(path).touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        pass   # Another process already recorded this keep.


def _write_keep(record):
    """Keep holds in RAM immediately, and from disk after a process restart."""
    pending = _pending_record(record)
    try:
        _touch_record(record)
    except OSError as error:
        _unwritten.add(record)
        try:
            _touch_record(pending)
        except OSError as pending_error:
            _log.warning("Could not persist pending chat workspace keep %s: %s", record.name, pending_error)
        _log.warning("Will retry writing chat workspace keep %s: %s", record.name, error)
        return
    _unwritten.discard(record)
    if os.path.lexists(pending):
        try:
            owned_paths.require_writable(pending).unlink(missing_ok=True)
        except OSError as error:
            _log.warning("Could not clear pending chat workspace keep %s: %s", record.name, error)


def _keep_alias(root):
    """Use the confinement's registered spelling, without resolving any dependency."""
    try:
        from _bpy import _angelo_guard
    except ImportError:   # Host-only operation.
        return os.fspath(root)
    try:
        return _angelo_guard.workspace_keep_alias(os.fspath(root))
    except (PermissionError, RuntimeError):
        return None   # Retention is an app operation, outside a script region.


def retry_keeps(root):
    """Reconcile pending markers on launch, before deleted chat folders can be moved or purged."""
    if script_confinement.confined():
        return
    from .chat_workspace import chat_id
    root = root.absolute()
    try:
        with os.scandir(root) as items:
            records = {_keep_record(root / name) for item in items
                       if item.name.endswith(_PENDING_SUFFIX)
                       and (name := chat_id(item.name.removesuffix(_PENDING_SUFFIX)))}
    except FileNotFoundError:
        return
    except OSError as error:
        _log.warning("Could not list pending chat workspace keeps: %s", error)
        return
    for record in records:
        _write_keep(record)


@atexit.register
def _retry_unwritten():
    try:
        flush_saved_documents()
    except Exception:
        _log.exception("Could not flush saved chat workspace dependencies at shutdown")
    for record in tuple(_unwritten):
        try:
            _write_keep(record)
        except Exception:  # noqa: BLE001 - one record never stops the others at exit.
            _log.exception("Could not write chat workspace keep %s at shutdown", getattr(record, "name", record))


def _workspace_names_under(roots, paths):
    """Yield the first component below a known workspace parent. Path checks are entirely lexical."""
    prefixes = tuple(_path_key(root).rstrip(os.sep) + os.sep for root in roots)
    for path in paths:
        if path and os.path.isabs(path):
            key = _path_key(path)
            for prefix in prefixes:
                if key.startswith(prefix):
                    yield key[len(prefix):].partition(os.sep)[0]
                    break


def _saved_paths(bpy, copy_target):
    # Save Copy restores the live Main's paths. With remapping off, a local // link instead
    # resolves beside the copy. Keep either spelling that can be used.
    try:
        paths = bpy.utils.blend_paths(absolute=True)
        if copy_target:
            paths = list(paths)
            copy_dir = os.path.dirname(copy_target)
            paths.extend(os.path.join(copy_dir, path[2:]) for path in bpy.utils.blend_paths(local=True)
                         if path.startswith("//"))
        return paths
    except (AttributeError, OSError, RuntimeError, ValueError) as error:
        _log.warning("Could not scan the saved document's dependencies. Keeping its possible chat folders: %s",
                     error)
        return None


def _keep_links(root, alias, read_paths):
    from .chat_workspace import chat_id
    roots = (root, alias) if alias else (root,)
    try:
        with os.scandir(root) as items:
            entries = tuple(items)
        names = {item.name for item in entries}
        pending = {item.name for item in entries if chat_id(item.name) and item.is_dir(follow_symlinks=False)
                   and item.name + "." + KEPT_FOR_DOCUMENT not in names}
    except FileNotFoundError:
        return
    except OSError as error:
        _log.warning("Could not list chat workspaces after saving the document: %s", error)
        # With named dependencies we can still protect their UUIDs. Directory listing and creating
        # a sibling keep can have different permissions. A failed write still holds the UUID in RAM.
        paths = read_paths()
        if paths is not None:
            for name in set(_workspace_names_under(roots, paths)):
                if chat_id(name):
                    _write_keep(_keep_record(root / name))
        return
    if not pending:
        return

    kept = {name for name in pending if _keep_record(root / name) in _unwritten
            or name + _PENDING_SUFFIX in names}
    if kept != pending:
        paths = read_paths()
        kept = pending if paths is None else kept | pending.intersection(_workspace_names_under(roots, paths))
    for name in kept:
        _write_keep(_keep_record(root / name))


def keep_saved_document(state_directory, bpy, *, copy_target=None, alias=None):
    """Record a successful save's workspace links while its Main is current."""
    if script_confinement.confined():
        return
    from .chat_workspace import parent
    root = parent(state_directory).absolute()
    _keep_links(root, alias or _keep_alias(root), lambda: _saved_paths(bpy, copy_target))


def _is_project(path, state, workspace_alias=None):
    key = Path(_path_key(os.path.abspath(path)))
    return not (key.is_relative_to(_path_key(state))
                or (workspace_alias and key.is_relative_to(_path_key(Path(workspace_alias).parent))))


def flush_saved_documents(state_directory=None, *, strict=False):
    """The unconfined main-thread pump records snapshots, even if a different Main is now open. Each target is
    flushed on its own: one that fails keeps its snapshot for the next try and never stops the others or the pump.
    ``strict`` (Delete, Settle) raises ``OSError`` after trying every target, so they fail closed."""
    if not _saved_links or threading.current_thread() is not threading.main_thread() or script_confinement.confined():
        return
    failures = []
    try:
        from .chat_workspace import parent
        if state_directory is None:
            from . import ui
            state_directory = ui.state_directory(create=False)
        state = Path(state_directory).absolute()
        root = parent(state)
        alias = _keep_alias(root)
    except Exception as error:  # noqa: BLE001 - best effort here; Delete and Settle re-raise below.
        failures.append(("", error))
    else:
        for target in tuple(_saved_links):
            paths = _saved_links[target]
            try:
                if _is_project(target, state, alias):
                    _keep_links(root, alias, lambda: paths)
            except Exception as error:  # noqa: BLE001 - keep this snapshot; flush the others.
                failures.append((target, error))
                continue
            del _saved_links[target]
            _flush_failed.discard(target)
    for target, error in failures:
        if target not in _flush_failed:
            _flush_failed.add(target)
            _log.warning("Could not record what a saved document uses (%s): %r", target or "state folder", error)
    if strict and failures:
        raise OSError(f"Could not record what a saved document uses: {failures[0][1]!r}") from failures[0][1]


def saved_document(ui, target):
    """Keep workspace links for a successful user save. Return true when the save can bind chats."""
    if not target:
        return False   # Save Startup File has no target.
    path = ui.bpy.data.filepath or ""
    from . import document_continuity
    is_open = bool(path) and document_continuity.canonical(target) == document_continuity.canonical(path)
    confined = script_confinement.confined()
    try:
        state = Path(ui.state_directory(create=False) if confined else ui.state_directory()).absolute()
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        return is_open
    if not _is_project(target, state):
        return False   # Private snapshots and recovery saves are not project saves.
    copy_target = None if is_open else target
    if confined:
        # In-memory only. Registering a timer here would give it the script's confinement.
        paths = _saved_paths(ui.bpy, copy_target)
        if paths is None:
            _saved_links[target] = None
        elif (saved := _saved_links.setdefault(target, set())) is not None:
            saved.update(paths)
        main_wake.wake()
        return is_open
    from .chat_workspace import parent
    alias = _keep_alias(parent(state))
    if not _is_project(target, state, alias):
        return False
    _keep_links(parent(state), alias, lambda: _saved_paths(ui.bpy, copy_target))
    return is_open


def _contains_link(keys, folder):
    index = bisect_left(keys, folder)
    if index < len(keys) and keys[index] == folder:
        return True
    prefix = folder.rstrip(os.sep) + os.sep
    index = bisect_left(keys, prefix, lo=index)
    return index < len(keys) and keys[index].startswith(prefix)


def _resolve_key(path):
    try:
        return _path_key(os.path.realpath(path))
    except (OSError, RuntimeError, ValueError):
        return None


class _DocumentLinks:
    def __init__(self, paths):
        self.paths = tuple(path for path in paths if path and os.path.isabs(path))
        self.lexical = sorted({_path_key(path) for path in self.paths})
        self.resolve_folder = lru_cache(maxsize=128)(_resolve_key)

    @cached_property
    def native_remote_check(self):
        # Bind the native checker once on a lexical miss, before walking the dependency list.
        try:
            from _bpy import _angelo_guard
        except ImportError:
            return None
        return _angelo_guard.workspace_dependency_is_remote

    def is_remote(self, path):
        path = os.fspath(path)
        if len(path) >= 2 and path[0] in "/\\" and path[1] in "/\\":
            return True
        check = self.native_remote_check
        return check is not None and check(path)

    @cached_property
    def resolved(self):
        check = self.native_remote_check
        realpath = os.path.realpath
        normcase = os.path.normcase
        normpath = os.path.normpath
        is_darwin = sys.platform == "darwin"
        keys = set()
        for path in self.paths:
            text = path if type(path) is str else os.fspath(path)
            if len(text) >= 2 and text[0] in "/\\" and text[1] in "/\\":
                continue
            if check is not None and check(text):
                continue
            try:
                key = normcase(normpath(realpath(text)))
                keys.add(key.casefold() if is_darwin else key)
            except (OSError, RuntimeError, ValueError):
                return None
        return sorted(keys)

    def references(self, workspace, alias):
        folder = os.path.abspath(workspace)
        alternate = os.path.join(alias, workspace.name) if alias else folder
        if _contains_link(self.lexical, _path_key(folder)) or _contains_link(self.lexical, _path_key(alternate)):
            return True
        if not self.lexical or self.is_remote(folder) or self.is_remote(alternate):
            return False
        if self.resolved is None:
            return True   # A failed lookup cannot establish that a folder can move.
        resolved = self.resolve_folder(folder) if self.resolved else _path_key(alternate)
        return resolved is None or _contains_link(self.resolved, resolved)


@lru_cache(maxsize=1)
def _document_links(filepath, paths):
    # Dependency edits can change paths without a depsgraph notification. The in-memory path list
    # is the revision for this cache; don't reuse filesystem lookups after a load of the same file.
    return _DocumentLinks(paths) if paths is not None else None


def reset_document_protection():
    _document_links.cache_clear()


def referenced_by(workspace, paths):
    """Whether an absolute Blender dependency names this folder or anything in it, through aliases too."""
    workspace = Path(workspace)
    return _DocumentLinks(paths).references(workspace, _keep_alias(workspace.parent.absolute()))


def document_protection(*, keep_saved=False):
    """Return a retention check for one delete or settle, scanning Blender's open document at most once."""
    @cache
    def document():
        try:
            import bpy
        except ImportError:   # Host-only operation, with no open document.
            return "", _document_links("", ())
        filepath = getattr(getattr(bpy, "data", None), "filepath", "")
        try:
            paths = tuple(bpy.utils.blend_paths(absolute=True))
        except (AttributeError, OSError, RuntimeError, ValueError):
            paths = None   # A failed scan cannot establish that the workspace can move.
        return filepath, _document_links(filepath, paths)

    def keep(workspace):
        try:
            if kept_for_document(workspace):
                return True
            filepath, links = document()
            workspace = Path(workspace).absolute()
            alias = _keep_alias(workspace.parent)
            linked = links is None or links.references(workspace, alias)
            if linked and keep_saved and filepath and _is_project(filepath, workspace.parent.parent, alias):
                _write_keep(_keep_record(workspace))
            return linked
        except (OSError, RuntimeError, ValueError):
            return True

    return keep
