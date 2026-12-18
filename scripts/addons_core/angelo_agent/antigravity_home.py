# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Gemini subscription connection's own Antigravity home, and Angelo's mark of the sign-in made there. No bpy.

Contract: doc/angelo/ai_providers.rst, "Gemini subscription". Layout, inside Angelo's private folders
(``storage.private_profile``)::

    <account store>/antigravity-home/<connection id>/             the connection's folder (0700)
        sign-in.json                                              the mark: {"method", "generation", "at"}
        <generation>/                                             one home per personal sign-in (0700)
            workspaces/<server>/                                  each live launch's own working folder
            launches/<server>.lock                                its liveness (antigravity_workspaces)
            .gemini/antigravity-cli/settings.json                 Angelo's settings (antigravity_cli.settings)

Every sign-in makes a new generation folder (``new_home``, created exclusively), so a home is fresh by construction
and an old one that could not be removed is never used again; the mark names the one generation a launch may use
(``home``). Every folder on these paths is checked before use (``_safe``): a real folder, not a link or junction,
owned by this user and changeable by no other account. The mark is opened without following a link, a reparse point
or a FIFO, and used only as a private regular file of this user's (``read_mark``); it is written through a staged
file of a unique name; settings likewise, one writer per home at a time (``_lock``). A launch takes its generation and
home from one read of the mark (``binding``). A generation Angelo stopped trusting (``refuse``), or could not remove
(``retire``), is written into the connection's retry note, and held in this process's ``_refused`` whatever happens
to the note; it is never used again, whatever its mark says, and a note that exists but can't be read refuses every
generation. ``fence`` serializes, across every Angelo process on the computer, what decides which generation is in
use: the mark's publication and removal, the retry note's updates, and (``antigravity_provider``) a session's
publication and each prompt's admission.
"""

import json
import os
import stat
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path

FAMILY = "antigravity-home"
MARK = "sign-in.json"
MARK_LIMIT = 4096
REPARSE = 0x400   # FILE_ATTRIBUTE_REPARSE_POINT: a Windows link or junction.
_locks, _locks_lock = {}, threading.Lock()
_refused = set()   # (account store, connection id, generation) this process stopped trusting.
_held = threading.local()   # The fences this thread holds: a nested ``fence`` of the same connection is free.


class Unsafe(OSError):
    """A path of the connection's home is a link, belongs to another account, or another account could change it."""


def _lock(path):
    with _locks_lock:
        return _locks.setdefault(str(path), threading.Lock())


def _is_windows():
    return os.name == "nt"


def _safe(path, create=False):
    """``path`` as a checked folder of the home (module docstring), made private first with ``create`` (0700; on
    Windows ``windows_private.make_private``). On Windows privacy is the folder's owner and access list
    (``windows_private.private``), as POSIX's is its owner and mode."""
    if create:
        from . import owned_paths   # Only where C allows Angelo to write (its own folders, here).
        owned_paths.require_writable(path)
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        else:
            if _is_windows():
                from . import windows_private
                windows_private.make_private(path, directory=True)
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & REPARSE:
        raise Unsafe("not a plain folder: %s" % Path(path).name)
    if _is_windows():
        from . import file_owner, windows_private
        if not windows_private.private(path, info):
            if create and file_owner.owned_by_this_user(path):
                windows_private.make_private(path, directory=True)
                info = os.lstat(path)   # Re-stat after ACL update so a raced link swap never passes on stale info.
                if (stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode)
                        or getattr(info, "st_file_attributes", 0) & REPARSE):
                    raise Unsafe("not a plain folder: %s" % Path(path).name)
            if not windows_private.private(path, info):
                raise Unsafe("another account could change it: %s" % Path(path).name)
    elif info.st_uid != os.getuid() or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise Unsafe("another account could change it: %s" % Path(path).name)
    return Path(path)


def _ensure_family(state_dir, create=False):
    from . import owned_paths
    from .storage import private_profile
    family = Path(private_profile(Path(state_dir) / FAMILY))
    if create:
        owned_paths.require_writable(family.parent).mkdir(parents=True, exist_ok=True, mode=0o700)
        return _safe(family, create=True)
    return _safe(family)


def connection_folder(state_dir, connection_id, create=False):
    """``<state_dir>/antigravity-home/<connection id>``, private (``storage.private_profile``) and checked."""
    identity = str(uuid.UUID(str(connection_id)))   # A record id, never a path part.
    family = _ensure_family(state_dir, create=create)
    return _safe(family / identity, create=create)


@contextmanager
def fence(state_dir, connection_id):
    """The connection's fence (module docstring): an OS lock on ``<id>.lock`` in the account store's family folder
    (``connections.metadata_lock``: every Angelo process), reentrant on this thread."""
    identity = str(uuid.UUID(str(connection_id)))
    key, held = (str(state_dir), identity), getattr(_held, "keys", None)
    if held is None:
        held = _held.keys = set()
    if key in held:
        yield
        return
    from .connections import metadata_lock
    family = _ensure_family(state_dir, create=True)
    with _lock("fence:%s:%s" % key), metadata_lock(family, "%s.lock" % identity):
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)


def read_mark(state_dir, connection_id):
    """The mark, or None (absent, unreadable, a link, not Angelo's shape, or naming a generation Angelo refuses:
    decided from one read of the retry note, a note that can't be read refusing every generation)."""
    data = _raw_mark(state_dir, connection_id)
    if data is None:
        return None
    identity = str(connection_id)
    note = _read_note(state_dir, identity)
    held = {g for (store, cid, g) in _refused if store == str(state_dir) and cid == identity}
    if note is None or data["generation"] in held | set(note.get("generations", ())):
        return None   # Angelo stopped trusting it (or can't read what it wrote down): never used.
    return data


def _raw_mark(state_dir, connection_id):
    """The mark as written (its file checked: a private regular file, not a link), refusals not applied; None when it
    is absent, can't be read or is not Angelo's shape."""
    try:
        folder = connection_folder(state_dir, connection_id)
        named = os.lstat(folder / MARK)
        if stat.S_ISLNK(named.st_mode) or getattr(named, "st_file_attributes", 0) & REPARSE:
            return None
        from . import shared_replace   # Windows: shares delete, so a sign-in's replace of the mark is never refused.
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        descriptor = shared_replace.open_shared(folder / MARK, flags, reparse_point=True, nofollow=True)
    except (OSError, ValueError):
        return None
    try:
        info = os.fstat(descriptor)   # The very object opened: a regular, private file of this user's.
        if (not stat.S_ISREG(info.st_mode) or info.st_size > MARK_LIMIT or not _private_file(descriptor, info)
                or getattr(info, "st_file_attributes", 0) & REPARSE
                or (info.st_dev, info.st_ino) != (named.st_dev, named.st_ino)):
            return None
        with os.fdopen(descriptor, "rb") as handle:
            descriptor = None
            data = json.loads(handle.read(MARK_LIMIT).decode("utf-8"))
    except (OSError, ValueError):
        return None
    finally:
        if descriptor is not None:
            os.close(descriptor)
    from .antigravity_session import PERSONAL
    if not isinstance(data, dict):
        return None
    generation = data.get("generation")
    if data.get("method") != PERSONAL or not isinstance(generation, str) or not _generation(generation):
        return None
    return data


def _private_file(descriptor, info):
    """The opened object itself: this user's and changeable by no other account (Windows: its access list read
    from the very handle, never through the name)."""
    if _is_windows():
        from . import windows_private
        return windows_private.private_descriptor(descriptor)
    return info.st_uid == os.getuid() and not info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)


def refused(state_dir, connection_id):
    """The generations of the connection Angelo stopped trusting: its retry note's, and this process's own
    (``_refused``). A note that exists but can't be read refuses everything (``read_mark``)."""
    identity = str(connection_id)
    found = {g for (store, cid, g) in _refused if store == str(state_dir) and cid == identity}
    note = _read_note(state_dir, identity)
    return found | set((note or {}).get("generations", ()))


def refuse(state_dir, connection_id, generation):
    """Stop trusting ``generation`` of the connection whatever happens to its mark or folder: held in this process at
    once and written into the retry note (``sweep`` drops it once the generation is gone). False when only this
    process knows (the note couldn't be written): every other Angelo learns it at its next launch's isolation check."""
    if not _generation(str(generation)):
        return True
    return _note(state_dir, str(uuid.UUID(str(connection_id))), False, [str(generation)])


def drop_gone(state_dir, connection_id, generations):
    """Those of ``generations`` whose folder is gone need no refusal any more: out of the note (removed when nothing
    is left in it) and out of this process's ``_refused``, under the fence."""
    identity = str(uuid.UUID(str(connection_id)))
    try:
        with fence(state_dir, identity):
            folder = _family_path(state_dir) / identity
            gone = {g for g in generations if _generation(str(g)) and not os.path.lexists(folder / g)}
            _refused.difference_update((str(state_dir), identity, g) for g in gone)
            note = _read_note(state_dir, identity)
            if not gone or not note:
                return
            left = sorted(set(note.get("generations", ())) - gone)
            path = _family(state_dir) / ("%s.retry" % identity)
            if left or note.get("all"):
                _staged_write(path, json.dumps({"all": note.get("all", False), "generations": left}).encode())
            else:
                from . import owned_paths
                os.unlink(owned_paths.require_writable(path))
    except (OSError, ValueError):
        pass


def _family_path(state_dir):
    from .storage import private_profile
    return Path(private_profile(Path(state_dir) / FAMILY))


def _read_note(state_dir, identity):
    """The connection's retry note: {} when there is none, None when there is one that can't be read."""
    try:
        from . import shared_replace
        path = _family(state_dir) / ("%s.retry" % uuid.UUID(identity))
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        with shared_replace.open_file(path, flags, nofollow=True) as handle:
            note = json.loads(handle.read(MARK_LIMIT * 16))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    if not isinstance(note, dict):
        return None
    generations = [g for g in note.get("generations", ()) if isinstance(g, str) and _generation(g)]
    return {"all": note.get("all") is True, "generations": generations}


def _generation(name):
    try:
        return uuid.UUID(hex=name).hex == name
    except ValueError:
        return False


def _staged_write(target, data):
    from . import owned_paths
    owned_paths.require_writable(target)
    staged = target.with_name(".%s.%s" % (target.name, uuid.uuid4().hex))
    descriptor = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        from . import shared_replace   # Windows: the CLI may hold settings.json open while it reads it.
        shared_replace.replace(staged, target, told=False)
    except BaseException:
        try:
            os.unlink(staged)
        except OSError:
            pass
        raise


def write_mark(state_dir, connection_id, generation):
    from .antigravity_session import PERSONAL
    with fence(state_dir, connection_id):
        folder = connection_folder(state_dir, connection_id)
        _staged_write(folder / MARK, json.dumps({"method": PERSONAL, "generation": generation,
                                                 "at": int(time.time())}).encode("utf-8"))


def forget_mark(state_dir, connection_id, generation=None):
    """Remove the mark; with ``generation``, only a mark positively read as naming it (an unreadable mark, or
    another sign-in's, stays: refusing ``generation`` is ``refuse``'s). True when no mark of it is left; a fence that
    can't be taken (whatever its error) removes nothing and knows nothing gone (r9)."""
    from . import owned_paths
    fenced = False
    with ExitStack() as held:
        try:
            held.enter_context(fence(state_dir, connection_id))
            fenced = True
            if generation is not None:
                mark = _raw_mark(state_dir, connection_id)
                if mark is None:   # Absent (gone), or unreadable: never removed blind.
                    return not os.path.lexists(connection_folder(state_dir, connection_id) / MARK)
                if mark["generation"] != generation:
                    return True   # Another sign-in's mark: never this revocation's to remove.
            os.unlink(owned_paths.require_writable(connection_folder(state_dir, connection_id) / MARK))
        except FileNotFoundError:   # The mark, or the folder holding it, is absent: only once the fence is held.
            return fenced
        except (OSError, ValueError):
            return False
    return True


def new_home(state_dir, connection_id):
    """A new, empty generation folder for a sign-in: ``(generation, home)``. Made under the fence, so a removal of the
    whole connection folder (a retry that found no generation left in it) never runs across it."""
    with fence(state_dir, connection_id):
        return _new_home(state_dir, connection_id)


def _new_home(state_dir, connection_id):
    from . import owned_paths
    folder = connection_folder(state_dir, connection_id, create=True)
    generation = uuid.uuid4().hex
    home = owned_paths.require_writable(folder / generation)
    os.mkdir(home, 0o700)   # Exclusive: a name that exists is never reused.
    if _is_windows():
        from . import windows_private
        try:
            windows_private.make_private(home, directory=True)
        except BaseException:
            os.rmdir(home)
            raise
    return generation, _safe(home)


def has_generation(state_dir, connection_id, generation):
    """Whether ``generation``'s home is still there, checked (another sign-in of the same connection may have retired
    it: stated limit E2)."""
    try:   # One read of the note decides it, with this process's own refusals.
        identity = str(connection_id)
        note = _read_note(state_dir, identity)
        held = {g for (store, cid, g) in _refused if store == str(state_dir) and cid == identity}
        return (note is not None and generation not in held | set(note.get("generations", ()))
                and _safe(connection_folder(state_dir, connection_id) / generation).is_dir())
    except (OSError, ValueError):
        return False


def binding(state_dir, connection_id):
    """``(generation, home)`` from one read of the mark: the generation it names and that generation's checked
    folder, never two reads that a new sign-in could pair across. None without a usable mark."""
    mark = read_mark(state_dir, connection_id) if connection_id else None
    if mark is None:
        return None
    try:
        return mark["generation"], _safe(connection_folder(state_dir, connection_id) / mark["generation"])
    except (OSError, ValueError):
        return None


def home(state_dir, connection_id):
    """The generation folder the mark names, checked; None without a usable mark."""
    bound = binding(state_dir, connection_id)
    return bound[1] if bound is not None else None


def generation(state_dir, connection_id):
    """The generation the mark names now, or None: a process runs on exactly one (``antigravity_provider``)."""
    bound = binding(state_dir, connection_id)
    return bound[0] if bound is not None else None


def probe_home(state_dir):
    """A new home that no sign-in ever used (``antigravity_signin``'s isolation check), in a connection folder of
    its own; the caller removes it with ``retire(state_dir, home.parent.name, fenced=False)``."""
    return _new_home(state_dir, str(uuid.uuid4()))[1]   # A fresh id nobody else knows: no fence to take.


def _remove(path):
    from . import owned_paths
    from .owned_replace import adopt
    try:
        adopt(path)
        owned_paths.remove_tree(path)
    except OSError:
        pass
    return not os.path.lexists(path)


def _family(state_dir):
    from .storage import private_profile
    return _safe(Path(private_profile(Path(state_dir) / FAMILY)))


def retire(state_dir, connection_id, generations=None, *, fenced=True, recorded=None):
    """Remove the connection's folder (``generations`` None) or exactly those generation folders. What can't go yet
    (a file another program holds open on Windows) is written down, and ``sweep`` retries exactly that: never a
    generation made later. True when all of it is gone. ``recorded`` (a list) gets whether that note was written."""
    try:
        folder = connection_folder(state_dir, connection_id)
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        folder = None
    listed = [g for g in (generations if generations is not None else _names(folder) or []) if _generation(g)]
    try:   # Removal and the record of what stays are one step under the fence: never across a publication.
        with fence(state_dir, connection_id) if fenced else nullcontext():
            if folder is not None and generations is None:
                listed = [g for g in _names(folder) or [] if _generation(g)]
                everything = not _remove(folder)
                left = [g for g in listed if os.path.lexists(folder / g)] if everything else []
            elif folder is not None:
                everything, left = False, [name for name in listed if not _remove(folder / name)]
            else:
                everything, left = generations is None, listed
            if everything or left:
                written = _note(state_dir, str(connection_id), everything, left)
                recorded is None or recorded.append(written)
    except OSError:   # The fence itself can't be taken (its file can't be opened): nothing removed, all pending.
        _refused.update((str(state_dir), str(connection_id), g) for g in listed)
        return False
    return not (everything or left)


def _names(folder):
    """The names in ``folder`` ([] for none), or None when it can't be listed (never read as empty)."""
    try:
        return [entry.name for entry in os.scandir(folder)] if folder is not None else []
    except OSError:
        return None


def _note(state_dir, identity, everything, left):
    """Add to the connection's retry note under its fence (never replacing what another retire, here or in another
    Angelo, still owes); this process refuses those generations at once, whatever the note's fate."""
    _refused.update((str(state_dir), identity, g) for g in left)
    try:
        with fence(state_dir, identity):
            note = _read_note(state_dir, identity)
            if note is None:
                return False   # Unreadable now: once readable again it may not name them; only this process knows.
            merged = {"all": everything or note.get("all", False),
                      "generations": sorted(set(note.get("generations", ())) | set(left))}
            _staged_write(_family(state_dir) / ("%s.retry" % uuid.UUID(identity)), json.dumps(merged).encode())
            return True
    except (OSError, ValueError):
        return False   # Only this process refuses them (``refuse``).


def sweep(state_dir, busy=frozenset()):
    """Retry every removal ``retire`` wrote down, except for connections in ``busy``; best effort. Each note is
    retried under its connection's fence and replaced only after the retry, by what is still left (or removed when
    nothing is). A note removes only the generations it lists, never one made later; the connection's folder goes
    with an ``all`` note only once no generation is left in it."""
    try:
        notes = [entry for entry in os.scandir(_family(state_dir)) if entry.name.endswith(".retry")]
    except (OSError, ValueError):
        return
    for entry in notes:
        identity = entry.name[:-len(".retry")]
        try:
            if str(uuid.UUID(identity)) != identity or identity in busy or entry.is_symlink():
                continue
            with fence(state_dir, identity):
                _sweep_one(state_dir, identity, Path(entry.path))
        except (OSError, ValueError, AttributeError):
            continue


def _sweep_one(state_dir, identity, path):
    note = _read_note(state_dir, identity)
    if note is None:
        return   # Unreadable: it keeps refusing; never replaced blind.
    try:
        folder = connection_folder(state_dir, identity)
    except FileNotFoundError:
        folder = None
    left = [g for g in note.get("generations", ()) if folder is not None and not _remove(folder / g)]
    _refused.difference_update((str(state_dir), identity, g) for g in note.get("generations", ()) if g not in left)
    everything = bool(note.get("all")) and folder is not None and not left
    names = _names(folder) if everything else []
    if everything and names is not None and not [name for name in names if _generation(name)]:
        everything = not _remove(folder)
    elif everything and names is not None:
        everything = False   # A generation made since is not this note's: the folder stays.
    # A folder that can't be listed keeps the note: its parent is never removed blind.
    if everything or left:
        _staged_write(path, json.dumps({"all": everything, "generations": left}).encode())
    else:
        from . import owned_paths
        os.unlink(owned_paths.require_writable(path))


def generations(state_dir, connection_id):
    """The generation folder names in the connection's folder now."""
    try:
        return [entry.name for entry in os.scandir(connection_folder(state_dir, connection_id))
                if _generation(entry.name)]
    except (OSError, ValueError):
        return []
