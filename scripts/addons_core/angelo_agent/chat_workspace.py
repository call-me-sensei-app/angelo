# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Each chat's own working folder (doc/angelo/script_confinement.rst, "Each chat's own folder").

A chat whose document is unsaved works in ``<state>/workspaces/<chat id>``: the file tools' folder (``files``), where
its scripts save what the next tool reads, and the folder its consultations work in (``delegation``). Agent scripts
reach it only while they run for that chat: ``run_confined`` is asked about ``<chat id>/<call id>``, and the C guard
opens ``<parent>/<chat id>`` to that region alone (``add_chat_workspaces``). Every other chat's folder stays inside the
private state folder, refused to that chat's scripts and file tools alike; an outside app's conversation and a
parallel worker's chat are chats like any other.

The folder goes with its chat: deleting a chat retires it in C first (what its scripts left runs for no chat from
then on, so nothing re-creates its folder), then moves the folder into Recently Deleted with the chat
(``conversations``). A folder that can't move now (Windows: a file in it still open) never holds the delete back: it
stays where it is, no chat's, and the entry says so (``LEFT``); ``settle`` moves it later, a restore takes it as it
is, and it is removed for good when that entry expires. A document's external paths keep its working files in place
even after the chat expires (``KEPT_FOR_DOCUMENT``).

Before 2.2.0 every such chat shared ``<state>/workspace``. ``migrate`` (once, in the windowed app, before any chat
loads) moves what it held, except Angelo's own model-listing folders, to ``<state>/earlier-workspace`` (``-2``, ...),
which no chat's scripts or file tools open, and records it so the next chat shown says where the files went (with
Open Earlier Files, ``chat_workspace_notice``). Nothing is copied or deleted: each entry is renamed within the state folder.
``<state>/workspace`` stays, empty, as the provider programs' working directory (``Controller.runtime_folder``); they
get no file tools there.
"""

import json
import os
import time
import uuid
from pathlib import Path

from . import change_clock, owned_paths, owned_replace, script_confinement, shared_replace, storage
from .chat_workspace_retention import (KEPT_FOR_DOCUMENT, document_protection, keep_saved_document,  # noqa: F401
                                       kept_for_document, referenced_by, retry_keeps, saved_document)

PARENT = "workspaces"
LEGACY = "workspace"                  # Every unsaved chat's folder before 2.2.0; now the providers' working directory.
EARLIER = "earlier-workspace"         # Where ``migrate`` put what the shared folder held.
MOVE_RECORD = "moved.json"            # In PARENT: what was moved, and whether the person was told.
MOVE_PROGRESS = "move.json"           # In each EARLIER folder: written first, completed last.
ANGELO_OWN = frozenset({"catalogs"})  # Angelo's own model-listing folders in LEGACY (``catalogs``): never moved.
# What a file browser leaves in a folder someone looked into (macOS Finder, Windows Explorer): never a reason to move
# anything or to post a card (the break-it of 20b6e6f205f, SHOULD-2).
SYSTEM_NAMES = frozenset({".DS_Store", ".localized", "Thumbs.db", "desktop.ini", "Desktop.ini", "ehthumbs.db"})

LEFT = "workspace_left"               # In a Recently Deleted entry: the chat's folder could not move yet.

_registered = set()


def chat_id(value):
    """``value`` when it is a chat id (a canonical UUID, ``sessions``), else None."""
    try:
        return value if isinstance(value, str) and str(uuid.UUID(value)) == value else None
    except ValueError:
        return None


def parent(state_directory):
    return Path(state_directory) / PARENT


def folder(state_directory, identity):
    """The chat ``identity``'s own folder, or None when it is no chat id (never a path built from other text)."""
    identity = chat_id(identity)
    return parent(state_directory) / identity if identity is not None else None


def register(state_directory):
    """Tell the confinement that ``<state>/workspaces`` holds one folder per chat (add-only, refused while
    confined): a script reaches only the one its own chat runs for; below it a native profile folder stays private."""
    key = os.path.abspath(parent(state_directory))
    if key in _registered:
        return
    script_confinement.open_chat_workspaces(parent(state_directory), storage.NATIVE_PROFILE_FAMILIES)
    _registered.add(key)


def attach(controller, state_directory):
    """A controller's folders at its start: the provider programs' working directory, shared as before 2.2.0 (their
    sessions resume by it; they get no file tools there, and no script or file tool opens it), and this chat's own."""
    controller.runtime_folder = Path(state_directory) / LEGACY
    owned_paths.require_writable(controller.runtime_folder).mkdir(exist_ok=True, mode=0o700)
    ensure(state_directory, controller.state["id"])


class ChatWorkspace:
    """Mixed into ``Controller``: ``workspace`` is this chat's own folder."""

    @property
    def workspace(self):
        """This chat's own folder: its file tools' folder while its document is unsaved, and the only Angelo folder its
        scripts reach while they run for it. Follows the chat (``Controller.new_chat``)."""
        return folder(self.store.directory, self.state["id"])


def ensure(state_directory, identity):
    """The chat's folder, made (0700) and registered; ``ValueError`` for a value that is no chat id."""
    path = folder(state_directory, identity)
    if path is None:
        raise ValueError("Not a chat id: %r" % (identity,))
    owned_paths.require_writable(parent(state_directory)).mkdir(parents=True, exist_ok=True, mode=0o700)
    owned_paths.require_writable(path).mkdir(exist_ok=True, mode=0o700)
    register(state_directory)
    from . import write_roots
    write_roots.ensure_chat_workspace(identity, path)
    return path


def retire(identity):
    """The deleted chat ``identity`` runs nothing for itself any more (``script_confinement.retire_chat``)."""
    identity = chat_id(identity)
    if identity is None:
        return False
    retired = script_confinement.retire_chat(identity)
    if not script_confinement.confined():
        from . import write_refusal_notice, write_roots
        write_roots.forget_chat(identity)
        write_refusal_notice.forget_chat(identity)
    return retired


def parts(state_directory, identity, entry):
    """``(live, in the entry)`` for ``conversations``' Recently Deleted moves: the chat's folder, when it has one."""
    path = folder(state_directory, identity)
    return [(path, Path(entry) / PARENT / identity)] if path is not None else []


def sweep(state_directory, known, *, keep_workspace=None):
    """Remove the empty folders of chats that are neither listed nor in Recently Deleted (``known``: their ids): a
    folder made for a chat only read, or one whose chat went another way (a worker's, the break-it of 20b6e6f205f,
    NIT-9). A folder holding anything is never touched. Returns how many went."""
    def keep(path):
        return kept_for_document(path) or (keep_workspace is not None and keep_workspace(path))

    removed = 0
    try:
        with os.scandir(parent(state_directory)) as found:
            names = [item.name for item in found if chat_id(item.name) == item.name and item.name not in known]
    except OSError:
        return 0
    for name in names:
        if drop_if_empty(parent(state_directory) / name, keep_workspace=keep):
            removed += 1
    return removed


def drop_if_empty(path, *, keep_workspace=None):
    """Remove ``path`` when it is an empty folder Angelo may remove (one a chat's load made again while the chat was
    in Recently Deleted), so a restore can put the kept one back. True when nothing is there now."""
    try:
        if path.is_dir() and not path.is_symlink() and not any(path.iterdir()) and owned_paths.may_write(path):
            if keep_workspace is None or not keep_workspace(path):
                path.rmdir()
    except OSError:
        pass
    return not os.path.lexists(path)


_cache = {}   # Path -> (stamp, value): the move record is read on every draw of a chat's page (SHOULD-3).


def _read(path):
    try:
        found = os.stat(path)
    except OSError:
        _cache.pop(str(path), None)
        return None
    # Its stat once settled, else a key used once (change_clock.cache_key): a same-size write in the clock's tick
    # is read again, never the record cached before it.
    stamp = change_clock.cache_key(found, (found.st_mtime_ns, found.st_size))
    cached = _cache.get(str(path))
    if cached is not None and cached[0] == stamp:
        return json.loads(json.dumps(cached[1]))   # A copy: callers change what they read, then write it.
    try:
        value = json.loads(shared_replace.read_text(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict):
        return None
    _cache[str(path)] = (stamp, value)
    return json.loads(json.dumps(value))


def _write(path, value):
    """The move record or a move's progress file (Angelo's own, in the private state folder): replaced through C's
    record of what Angelo keeps (``owned_replace``), a person's close included."""
    owned_paths.require_writable(path)
    owned_replace.adopt(path)
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    owned_replace.replace(temporary, path)
    _cache.pop(str(path), None)


def _earlier_number(name):
    if name == EARLIER:
        return 1
    if name.startswith(EARLIER + "-"):
        suffix = name[len(EARLIER) + 1:]
        if suffix.isdigit() and str(int(suffix)) == suffix and int(suffix) >= 2:
            return int(suffix)
    return None


def _earlier_candidates(state):
    """Existing non-symlink EARLIER folders directly under ``state``, oldest (lowest number) first."""
    found = []
    try:
        with os.scandir(state) as entries:
            for item in entries:
                number = _earlier_number(item.name)
                if number is not None and item.is_dir(follow_symlinks=False) and not (state / item.name).is_junction():
                    found.append((number, state / item.name))
    except OSError:
        return []
    return [path for _, path in sorted(found)]


def _moved_entries(target):
    skip = {MOVE_PROGRESS, MOVE_PROGRESS + ".tmp"}
    try:
        with os.scandir(target) as found:
            return sum(1 for item in found if item.name not in skip)
    except OSError:
        return 0


def _target(state_directory):
    """The EARLIER folder a move goes to: one a stopped move left unfinished, else the first new name."""
    state = Path(state_directory)
    number = 1
    while True:
        candidate = state / (EARLIER if number == 1 else "%s-%d" % (EARLIER, number))
        if not os.path.lexists(candidate):
            return candidate, False
        if not candidate.is_symlink() and not candidate.is_junction():
            progress = _read(candidate / MOVE_PROGRESS)
            if progress is not None and progress.get("complete") is False:
                return candidate, True
        number += 1


def _movable(legacy):
    try:
        with os.scandir(legacy) as found:
            return sorted(item.name for item in found if item.name not in ANGELO_OWN and item.name not in SYSTEM_NAMES
                          and not item.name.startswith("._"))
    except FileNotFoundError:
        return []


def _reconcile(state, now, *, finalize_incomplete):
    """Bring destination folders whose ``MOVE_PROGRESS`` outlived an interruption into ``MOVE_RECORD``."""
    recorded = {Path(move["folder"]).name: move for move in moves(state)}
    reconciled = None
    for target in _earlier_candidates(state):
        progress = _read(target / MOVE_PROGRESS)
        if progress is None:
            continue
        complete = progress.get("complete") is True
        existing = recorded.get(target.name)
        if complete and existing is not None:
            continue
        if not complete and not finalize_incomplete:
            continue
        entries = _moved_entries(target)
        if entries or existing is not None:
            moved_at = now if now is not None else progress.get("started")
            reconciled = _record(state, target, 0, moved_at, minimum_entries=entries)
            recorded[target.name] = reconciled
        if not complete:
            progress["complete"] = True
            _write(target / MOVE_PROGRESS, progress)
    return reconciled


def migrate_at_start(state_directory, background):
    """The windowed app's register, before any chat loads (never a worker or headless child): what every chat shared
    before 2.2.0, moved out of reach (``migrate``). Left where it was when it can't move (still no chat's), tried again
    at the next launch."""
    if background:
        return
    retry_keeps(parent(state_directory))
    try:
        migrate(state_directory)
    except OSError as error:
        print("Angelo: the earlier shared working folder could not be moved yet:", error)


def migrate(state_directory, now=None):
    """Move what the shared ``<state>/workspace`` held (but ``ANGELO_OWN`` and a file browser's ``SYSTEM_NAMES``) to a
    new EARLIER folder; returns that move's record ``{"folder", "entries", "moved"}`` or None when there was nothing to
    move. Each entry is renamed, so a file is in one place or the other, never lost or doubled. What moved is recorded
    even when an entry can't move now (Windows: a file still open), so the person is told where the moved files are;
    the rest is tried again at the next launch, into the same folder and the same record (one card per folder).
    Raises ``OSError`` after recording when an entry stayed."""
    state = Path(state_directory)
    legacy = state / LEGACY
    names = _movable(legacy)
    reconciled = _reconcile(state, now, finalize_incomplete=not names)
    if not names:
        return reconciled
    target, resumed = _target(state)
    if not resumed:
        owned_paths.require_writable(target).mkdir(mode=0o700)
        started = time.time() if now is None else now
        _write(target / MOVE_PROGRESS, {"version": 1, "from": str(legacy), "started": started, "complete": False})
    moved, stayed = 0, None
    for name in names:
        destination = target / name
        if os.path.lexists(destination):   # A name a stopped move already brought: keep both, never replace.
            stem, number = name, 2
            while os.path.lexists(target / ("%s (%d)" % (stem, number))):
                number += 1
            destination = target / ("%s (%d)" % (stem, number))
        try:
            shared_replace.replace(owned_paths.require_writable(legacy / name),
                                   owned_paths.require_writable(destination))
            moved += 1
        except OSError as error:
            stayed = stayed or error   # It stays where it was; the others still move.
    entries = _moved_entries(target)
    move = _record(state, target, moved, now, minimum_entries=entries) if moved or resumed or entries else None
    if stayed is None:
        progress = _read(target / MOVE_PROGRESS) or {"version": 1, "from": str(legacy)}
        progress["complete"] = True
        _write(target / MOVE_PROGRESS, progress)
    if stayed is not None:
        raise stayed
    return move


def _record(state, target, moved, now, *, minimum_entries=0):
    """The move into ``target`` in the move record: a resumed move updates its own entry (it keeps whether the person
    was told and closed its card), a new one is added untold."""
    owned_paths.require_writable(parent(state)).mkdir(parents=True, exist_ok=True, mode=0o700)
    record = _read(parent(state) / MOVE_RECORD) or {"version": 1, "moves": []}
    moves = record.setdefault("moves", [])
    move = next((item for item in moves
                 if isinstance(item, dict) and _earlier_folder(state, item.get("folder")) == target), None)
    if move is None:
        move = {"folder": str(target), "entries": 0, "moved": time.time() if now is None else now, "told": False}
        moves.append(move)
        changed = True
    else:
        changed = False
    entries = max(int(move.get("entries") or 0) + moved, minimum_entries)
    if entries != move.get("entries"):
        move["entries"] = entries
        changed = True
    if changed:
        _write(parent(state) / MOVE_RECORD, record)
    return move


def _earlier_folder(state_directory, text):
    """``text`` as one of this state folder's EARLIER folders (``earlier-workspace``, ``earlier-workspace-N``), or None:
    a recorded path is never trusted as a place to open or restore into."""
    if not isinstance(text, str):
        return None
    path = Path(text)
    if ".." in path.parts or _earlier_number(path.name) is None:
        return None
    state = Path(state_directory)
    if path.parent != state:
        try:
            if path.parent.resolve() != state.resolve():
                return None
        except OSError:
            return None
    return state / path.name


def moves(state_directory):
    """Every move so far, oldest first: ``{"folder", "entries", "moved", "told"}`` (and ``"dismissed"`` once the
    person closed its card), each folder one of the state
    folder's own EARLIER folders (any other recorded path is left out)."""
    record = _read(parent(state_directory) / MOVE_RECORD) or {}
    found = []
    for move in record.get("moves", []):
        if not isinstance(move, dict):
            continue
        folder = _earlier_folder(state_directory, move.get("folder"))
        if folder is not None:
            found.append(dict(move, folder=str(folder)))
    return found


def untold(state_directory):
    """The moves the person has not been told about yet (oldest first)."""
    return [move for move in moves(state_directory) if move.get("told") is False]


def mark_told(state_directory):
    """Every move so far was shown to the person (once is enough: the card stays in that chat)."""
    path = parent(state_directory) / MOVE_RECORD
    record = _read(path)
    if record is None:
        return
    for move in record.get("moves", []):
        if isinstance(move, dict):
            move["told"] = True
    _write(path, record)


def mark_dismissed(state_directory, folders=None):
    """The person closed a card: the moves it names (EARLIER folder names, a card's own) are dismissed, or every move
    a card was posted about so far (told) for a card from before cards named theirs; a move made since is not, and its
    own card shows (``chat_workspace_notice.close``)."""
    path = parent(state_directory) / MOVE_RECORD
    record = _read(path)
    if record is None:
        return
    names = set(folders) if folders is not None else None
    for move in record.get("moves", []):
        if not isinstance(move, dict) or move.get("told") is not True:
            continue
        folder = _earlier_folder(state_directory, move.get("folder"))
        if folder is not None and (names is None or folder.name in names):
            move["dismissed"] = True
    _write(path, record)


def dismissed(state_directory, folders=None):
    """Whether the person closed the card about the moves into ``folders`` (EARLIER folder names, a card's own), or
    about every move told so far (a card from before cards named theirs). A move made since never brings a closed card
    back (the break-it of 20b6e6f205f, SHOULD-2)."""
    found = moves(state_directory)
    if folders is not None:
        found = [move for move in found if Path(move["folder"]).name in set(folders)]
    else:
        found = [move for move in found if move.get("told") is True]
    return bool(found) and all(move.get("dismissed") is True for move in found)


def _safe_relative(base, relative):
    """``base / relative`` when ``relative`` stays strictly inside ``base`` without traversing any link, else None."""
    if not relative:
        return None
    rel = Path(relative)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        return None
    current = base
    for part in rel.parts:
        if part in ("", "."):
            continue
        current = current / part
        if current.is_symlink() or current.is_junction() or not os.path.lexists(current):
            return None
    return current if current != base else None


def moved_root(state_directory, root, relative=None, *, hints=(), recorded_at=None):
    """Where a file journaled under the shared folder before 2.2.0 is now (a checkpoint's restore or a render job's
    recovery): the validated recorded EARLIER folder that holds the reference (or matches its move time), else ``root``
    unchanged. Never trusts a path outside ``<state>/earlier-workspace[-N]``."""
    state = Path(state_directory)
    legacy, given = state / LEGACY, Path(root)
    if given != legacy:
        try:
            if given.resolve() != legacy.resolve():
                return given
        except (OSError, ValueError):
            return given
    candidates, recorded = [], []
    for move in moves(state):
        folder = _earlier_folder(state, move.get("folder"))
        if folder is None or folder.is_symlink() or folder.is_junction():
            continue
        recorded.append((folder, move))
        if folder.is_dir():
            candidates.append((folder, move))
    pool = candidates or recorded
    if not pool:
        return given
    if isinstance(recorded_at, (int, float)):
        eligible = [p for p in pool if isinstance(p[1].get("moved"), (int, float)) and p[1]["moved"] >= recorded_at]
        rest = [p for p in pool if p not in eligible]
    else:
        eligible, rest = pool, []
    groups = [group for group in (eligible, rest) if group]
    probes = [probe for probe in (*hints, relative) if probe]
    if candidates:
        rel = Path(relative) if relative else None
        ancestors = [a for a in rel.parents if a.parts] if rel and not rel.is_absolute() and ".." not in rel.parts else []
        for target_list in (probes, ancestors):
            for group in groups:
                for probe in target_list:
                    for folder, _move in group:
                        if _safe_relative(folder, probe) is not None:
                            return folder
    return eligible[0][0] if eligible else pool[0][0]
