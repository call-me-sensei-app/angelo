# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One live Angelo process writes a chat: the chat's lease, and which of a process's stores is the chat's.

Every Angelo process reads the same state folder, and more than one can run at once: a second window started
from the dock, a background Angelo an engine starts to import a ``.blend`` (Godot does on every save of one),
a command-line render. Each loads the active chat like the first, and before 2.0.0 each wrote it: a file load
binds the chat and saves, a quit compacts. The chat's file then held another writer's content, the open chat's
store refused to write over it (``session_guard``, ``JournalTaken``) and went on refusing, so admission, which
journals a call before it starts, answered "The invocation journal could not be saved" for every call until
Angelo was started again (the showcase's Godot session, 2026-11-14: six times, after each save through the
engine link).

* **The lease.** A lead chat's store writes only while its process holds the chat's lease: an OS lock on
  ``leases/<chat id>.lease`` in the state folder (``fcntl.flock``; on Windows ``msvcrt.locking`` on one byte), taken
  without waiting when the store loads the chat or first writes it, shared by the process's stores of the chat
  and given up when the last of them is closed (``Controller.close``) or gone, or the process ends, so a crash
  frees it. A process that finds it held opens the chat as a view: every write raises ``JournalLeased`` and
  nothing of the chat is written there (``GuardedWriter._refuse``; its pending messages too, ``view``); when the
  holder ends, the view's next save takes the lease by itself. Where a lock cannot be had (the folder is not
  there yet, a file system without locks) there is no lease, and the store is guarded as before by
  ``session_guard`` alone. A worker Blender's store of a hosted chat takes none: its ownership is the hand-off's
  (``worker_journal_owner``), and a lease held by a parked worker would lock Angelo out of the chat it handed back.
* **The chat's store in this process.** The writer that loaded the chat last (``own``, ``owns``). Only it takes a
  file back from another writer (``GuardedWriter.take_back``): an older store of the same chat in the same
  process is superseded, and still writes nothing over what the newer one wrote.

The lease file is empty, is never removed (removing a lock file lets two processes each hold one), and stays
outside ``sessions/`` so a chat's own files (``conversations._parts``) never include a file a process holds open.

Standard library only; no bpy.
"""

import errno
import gc
import os
import queue
import threading
import time
import weakref
from contextlib import contextmanager
from pathlib import Path

from .session_journal import JournalTaken
from . import owned_paths, session_group_commit

FOLDER = "leases"
# CreateFileW: read and write access (read alone for ``holder``), sharing read, write and delete, the file made
# when missing (or only opened, for ``holder``).
_GENERIC_READ, _GENERIC_WRITE, _ATTRIBUTE_NORMAL = 0x80000000, 0x40000000, 0x80
_SHARE_ALL, _OPEN_EXISTING, _OPEN_ALWAYS = 0x7, 3, 4
_OPEN_REPARSE_POINT, _REPARSE_POINT = 0x200000, 0x400   # Open a link itself; FILE_ATTRIBUTE_REPARSE_POINT.
# Windows: the one byte the lease locks, far past anything the file holds. A locked byte cannot be read through any
# other handle there, and the file holds the holder's process number: locked at its start, the file could not be
# read or copied while held (Angelo's carry-over from an earlier version's folder, a backup, Blender's copy of the
# previous version's settings). Locking past the end of a file is allowed and does not lengthen it.
_LOCK_AT = 1 << 30
_windows_api = None
_guard = threading.RLock()   # Re-entrant: a store's finalizer can run while this thread is inside ``held``.
_held = {}                   # (device, index) of a lease file -> this process's ``_Lock`` on it.
_opening = {}                # Key of a lease file -> how many threads are opening it now (``_opened``).
MOVE_SETTLE_S = session_group_commit.FLUSH_TIMEOUT_S   # The longest a move waits for queued chat writes.
_owners = {}                 # Chat file (resolved) -> a weak reference to the writer that loaded it last here.


class JournalLeased(JournalTaken):
    """Another live Angelo process has this chat open: this one writes nothing to it."""


class _Lock:
    """This process's lock on one chat's lease file and how many of its stores share it."""

    __slots__ = ("descriptor", "users", "writers", "key")

    def __init__(self, descriptor, path):
        self.descriptor, self.users = descriptor, 0
        self.writers, self.key = weakref.WeakSet(), session_group_commit._path_key(path)


def lease_path(path):
    """The lease file of the chat at ``path``: beside ``sessions/``, never in it."""
    path = Path(path)
    base = path.parent.parent if path.parent.name == "sessions" else path.parent
    return base / FOLDER / (path.stem + ".lease")


def _open(lease, make=True):
    """A descriptor for the lease file, made when missing; ``make`` False only opens it, to read (``holder``).

    The lease opens its own file: never through ``session_journal``'s calls, which tests replace with stand-ins
    (one returned a plain descriptor, and on Windows a store's lease then kept its folder from being removed).
    On Windows the handle shares read, write and delete (``CreateFileW``), so a held lease never stops a rename
    over it; but an open file still refuses a rename of any folder it is in ("Access is denied"), so a state
    folder moves only when this process holds no lease in it (``moving``). Elsewhere a descriptor stops neither.
    """
    owned_paths.require_writable(lease)
    if make:
        lease.parent.mkdir(mode=0o700, exist_ok=True)
    if os.name != "nt":
        return os.open(lease, (os.O_RDWR | os.O_CREAT if make else os.O_RDONLY) | getattr(os, "O_NOFOLLOW", 0)
                       | getattr(os, "O_CLOEXEC", 0), 0o600)
    return _open_windows(lease, make)


def _open_windows(lease, make, *, probe_rw=False):
    """Windows: the lease's own name is opened, never what a link there leads to (FILE_FLAG_OPEN_REPARSE_POINT: no
    flag spares POSIX's ``O_NOFOLLOW`` there), and a reparse point at it is refused (``ELOOP``) before anything
    locks, writes or truncates it (``nofollow``). ``probe_rw`` opens an existing lease read/write without creating."""
    from . import nofollow
    global _windows_api
    if _windows_api is None:
        import ctypes
        import msvcrt
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel32.CreateFileW
        create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                           wintypes.DWORD, wintypes.HANDLE)
        create.restype = wintypes.HANDLE
        _windows_api = (create, kernel32.CloseHandle, ctypes.get_last_error, msvcrt.open_osfhandle,
                        ctypes.c_void_p(-1).value)
    create, close, last_error, descriptor, invalid = _windows_api
    access = _GENERIC_READ | (_GENERIC_WRITE if (make or probe_rw) else 0)
    disp = _OPEN_ALWAYS if make else _OPEN_EXISTING
    handle = create(str(lease), access, _SHARE_ALL, None, disp, _ATTRIBUTE_NORMAL | _OPEN_REPARSE_POINT, None)
    if handle is None or handle == invalid:
        err = last_error()
        if not make and err in (2, 3):   # ERROR_FILE_NOT_FOUND / ERROR_PATH_NOT_FOUND
            raise FileNotFoundError(errno.ENOENT, "The chat's lease file does not exist", str(lease))
        raise OSError(errno.EACCES, "The chat's lease file could not be opened (Windows error %d)" % err)
    try:
        fd = descriptor(handle, (os.O_RDWR if (make or probe_rw) else os.O_RDONLY) | getattr(os, "O_BINARY", 0))
    except BaseException:
        close(handle)
        raise
    try:
        info = os.fstat(fd)
        if nofollow.is_link(info) or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
            raise OSError(errno.ELOOP, nofollow.REFUSED, str(lease))
    except BaseException:
        os.close(fd)
        raise
    return fd


def held_elsewhere(chat_path):
    """Strictly non-creating probe: True iff another live Angelo process holds the OS lease for ``chat_path``."""
    lease = lease_path(chat_path)
    with _opened(lease):
        fd = None
        try:
            owned_paths.require_writable(lease)
            if os.name == "nt":
                fd = _open_windows(lease, make=False, probe_rw=True)
            else:
                fd = _open(lease, make=False)
            status = os.fstat(fd)
            with _guard:
                if (status.st_dev, status.st_ino) in _held:
                    return False
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, _LOCK_AT, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                except PermissionError:
                    return True
                os.lseek(fd, _LOCK_AT, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                return False
            import fcntl
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        except FileNotFoundError:
            return False
        except OSError:
            return True   # Fail closed on access-denied/link errors when lease cannot be proven free.
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass


def _lock(descriptor):
    """True when the lock was taken, False when another process holds it; ``OSError`` when no lock can be had."""
    if os.name == "nt":
        import msvcrt
        os.lseek(descriptor, _LOCK_AT, os.SEEK_SET)
        try:
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        except PermissionError:   # The byte is locked: another process's lease.
            return False
        return True
    import fcntl
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _name_holder(descriptor):
    """Write this process's number into the lease it just took: the file's whole content, one line.

    Read by ``holder`` in a process the lease refuses, so its refusal can say which process has the chat
    (``save_failure``), and readable by anyone: the lock is far past it (``_LOCK_AT``). Never the reason a lease
    is not held: a lease that cannot be written is held without a name."""
    try:
        record = b"%d\n" % os.getpid()
        os.lseek(descriptor, 0, os.SEEK_SET)
        os.write(descriptor, record)
        os.ftruncate(descriptor, len(record))
    except OSError:
        pass


@contextmanager
def _opened(lease):
    """Around an open of the lease file ``lease`` outside ``_guard``: counted, so a move sees it (``moving``), and
    started only while no move holds ``_guard``."""
    key = session_group_commit._path_key(lease)
    with _guard:
        _opening[key] = _opening.get(key, 0) + 1
    try:
        yield
    finally:
        with _guard:
            _opening[key] -= 1
            if not _opening[key]:
                del _opening[key]


def holder(writer):
    """The number of the process that holds the lease of ``writer``'s chat, as that process wrote it; None when
    the lease file is missing, unreadable or names none. Only what the file says: whether the lease is held is
    ``held``'s answer, which a refusal already has when it asks this."""
    lease = lease_path(writer.path)
    with _opened(lease):
        try:
            descriptor = _open(lease, make=False)
        except OSError:
            return None
        try:
            os.lseek(descriptor, 0, os.SEEK_SET)
            text = os.read(descriptor, 24).split(b"\n", 1)[0]
            return int(text) if text.isdigit() else None
        except (OSError, ValueError):
            return None
        finally:
            os.close(descriptor)


def held(writer):
    """True when ``writer`` (a store's, with its chat's ``path``) may write: its process holds the chat's lease,
    taken now when it is free, or no lease can be had here. False while another live process holds it."""
    if "_lease" in vars(writer):
        return True
    lease = lease_path(writer.path)
    with _opened(lease):
        return _take(writer, lease)


def _take(writer, lease):
    """``held``'s open and lock, counted by ``_opened``."""
    _ensure_closer()   # First: a lease taken is always one the closer can release (a thread that cannot start raises).
    try:
        descriptor = _open(lease)
    except OSError:
        return True   # No lease file can be made (no state folder yet, a read-only one): the save itself says why.
    with _guard:
        if "_lease" in vars(writer):   # Another thread gave this writer its share meanwhile: one share each.
            os.close(descriptor)
            return True
        try:
            status = os.fstat(descriptor)
            identity = (status.st_dev, status.st_ino)
            lock = _held.get(identity)
            if lock is None:
                if not _lock(descriptor):
                    os.close(descriptor)
                    return False
                lock = _held[identity] = _Lock(descriptor, lease)
                _name_holder(descriptor)
            else:   # Another store of this process holds it: one lock, shared.
                os.close(descriptor)
        except OSError:   # This file system gives no lock: there is nothing to hold.
            os.close(descriptor)
            return True
        lock.users += 1
        lock.writers.add(writer)
        writer._lease = weakref.finalize(writer, _release, identity, lock)
        return True


# A writer's finalizer runs wherever its last reference went or a garbage collection ran: possibly on a thread that
# holds another lock (a queue's, the registry's, a move's), so it never waits for ``_guard`` and never does file I/O
# there. It hands the share to one closer thread (``_close_loop``), which releases it at once. ``release`` (a chat
# closed) releases synchronously, and a move waits for the closer to be idle (``_closer_settled``).
_closing = queue.SimpleQueue()   # (identity, lock) shares for the closer: put() is safe in a finalizer, never waits.
_closer_busy = False             # The closer took a share and has not released it yet (``_closer_settled``).
_closer_start = threading.Lock()
_closer = None


def _ensure_closer():
    """The closer thread, started only before a lease is taken (``_take``): never by a move (it only looks at the
    closer, ``_closer_settled``) nor by a finalizer. Raises when no thread can be started: the lease is then not
    taken."""
    global _closer
    with _closer_start:
        if _closer is None or not _closer.is_alive():
            closer = threading.Thread(target=_close_loop, name="AngeloLeaseCloser", daemon=True)
            closer.start()
            _closer = closer


def _release(identity, lock):
    """A writer's finalizer: its share goes to the closer thread (see above), and it returns at once."""
    _closing.put((identity, lock))


def _close_loop():
    global _closer_busy
    while True:
        share = _closing.get()
        _closer_busy = True
        try:
            with _guard:
                _release_locked(*share)
        except Exception:   # noqa: BLE001 - the closer outlives one share's failure (already closed, ...).
            pass
        finally:
            share = None
            _closer_busy = False


def _closer_settled(deadline):
    """Whether, before ``deadline`` (``time.monotonic``), no share waits for the closer or is being released by it.
    Polled, never blocking past the deadline, and never starting the closer (``_take`` does, before any lease): with
    none started no lease was ever taken here. A share taken between two looks is still in ``_held``, so a move that
    checked too early refuses (EBUSY) rather than moving with it open."""
    while True:
        if _closing.empty() and not _closer_busy:
            return True
        if _closer is None or not _closer.is_alive():
            return False   # Queued shares nobody will release: refused, never waited for.
        if time.monotonic() >= deadline:
            return False
        time.sleep(min(0.005, max(0.0, deadline - time.monotonic())))


def _release_locked(identity, lock):
    if _held.get(identity) is not lock:   # Another lock of the same file since: not this share's.
        return
    lock.users -= 1
    if lock.users <= 0:
        del _held[identity]
        try:
            status = os.fstat(lock.descriptor)
            if (status.st_dev, status.st_ino) == identity:   # Still the lease file: never a descriptor put in
                os.close(lock.descriptor)   # its place in Python state. The lock goes with its descriptor.
        except OSError:
            pass


def _close_descriptor(descriptor, identity):
    try:
        status = os.fstat(descriptor)
        if (status.st_dev, status.st_ino) == identity:   # Still the lease file: never a descriptor put in
            os.close(descriptor)   # its place in Python state. The lock goes with its descriptor.
    except OSError:
        pass


def release_for_migration():
    """Deterministically close every unowned lease right before a migration renames folders.

    Invoked once at the exact pre-rename point of a startup or CLI migration (only after all
    isolated, no-work, conflict, and busy checks pass), before ``ui.register()``, when no chat
    I/O or active ``SessionStore`` owns the migrating folder. Never calls
    ``session_group_commit.flush_all()`` and never holds any journal lock: runs ``gc.collect()``
    first with no lock held (avoiding any re-entrant finalizer deadlock on ``_by_path_lock``),
    then identifies and closes leases with no live writer under ``_guard`` only. A share the collection
    handed to the closer then finds its lock gone and releases nothing (``_release_locked``); the move that
    follows still settles and checks the folders itself (``moving``).
    """
    gc.collect()
    kept = []
    to_close = []
    with _guard:
        for identity, lock in list(_held.items()):
            writers = list(lock.writers)
            kept.extend(writers)   # Hold refs until _guard exits so no finalizer runs under _guard.
            if not any("_lease" in vars(writer) for writer in writers):
                _held.pop(identity, None)
                to_close.append((lock.descriptor, identity))
    kept.clear()
    for descriptor, identity in to_close:
        _close_descriptor(descriptor, identity)


@contextmanager
def moving(*roots, timeout=None):
    """Around a move of the state folders ``roots``: no chat file of this process is open in them while it moves.

    On Windows an open file refuses a rename of every folder it is in ("Access is denied": 2.3.0's carry-over of
    an earlier version's folder, while a dropped store's lease waited for a garbage collection). A dropped store
    gives its lease up at once, by count (its writer is in no reference cycle: ``GuardedWriter.watch_owner``, the
    group-commit queue). Here, before anything moves: every record queued for a chat under ``roots`` is written
    and its file closed (``session_group_commit.settle_under``: it waits, the worker writes), then no lease of this
    process may be held under ``roots``. One still held is a live store's: its lease is never closed under it
    (another Angelo could take the chat in the middle of its save), the move is refused instead. Limits, each a
    refusal that moves nothing: a share the closer has just taken from its queue but not yet marked as being
    released is seen as still held (the move refuses early, ``_closer_settled``); and where memory runs out at a
    precise instant: a share a finalizer could not queue stays held until this process exits (the finalizer ran
    once, and no later collection gives that share up), and an error whose frames could not be cleared
    (``session_group_commit._detached``) keeps a dropped store's writer, and so its lease, until a garbage
    collection frees it. From that check to
    the end of the move ``_guard`` is held, so no lease is opened or released meanwhile (a save that starts then
    waits for the move). Both refusals are ``OSError`` (EBUSY) and move nothing; the move is tried again at the
    next launch. One deadline (``MOVE_SETTLE_S``) bounds the waits, from after the roots are resolved (once).
    Only this process's chat files and leases: another process's refuse the rename itself, and so can a file this
    process opens for a moment (a read of a chat, a snapshot's lock), which the move's own failure path reports and
    retries."""
    keys = [session_group_commit._path_key(root) for root in roots]
    deadline = time.monotonic() + (MOVE_SETTLE_S if timeout is None else timeout)
    busy = session_group_commit.settle_under(keys, deadline)
    if busy:
        raise OSError(errno.EBUSY, "A chat is still being saved (%s); it is moved later"
                      % ", ".join(sorted(map(str, busy))))
    if not _closer_settled(deadline):
        raise OSError(errno.EBUSY, "A closed chat's lease is still being released; %s is moved later"
                      % ", ".join(map(str, roots)))
    if not _guard.acquire(timeout=max(0.0, deadline - time.monotonic())):
        raise OSError(errno.EBUSY, "Angelo's chat leases stayed busy; %s is moved later" % ", ".join(map(str, roots)))
    try:
        open_here = sorted({lock.key for lock in _held.values()} | set(_opening))
        open_here = [key for key in open_here if any(session_group_commit.under(key, root) for root in keys)]
        if open_here:
            raise OSError(errno.EBUSY, "A chat in %s is open in this Angelo (%s); it is moved later"
                          % (", ".join(map(str, roots)), ", ".join(open_here)))
        yield
    finally:
        _guard.release()


def release(store):
    """``store``'s chat was closed here (``Controller.close``): its share of the lease is given up, and with the
    last share the lease. A later write by the same store takes it again when it is free."""
    writer = getattr(store, "_writer", store)
    finalizer = getattr(writer, "__dict__", {}).pop("_lease", None)
    share = finalizer.detach() if finalizer is not None else None   # Synchronously here, never via the closer.
    if share is not None:
        with _guard:
            _release_locked(*share[2])


def view(store):
    """True when ``store`` is a view of a chat another live process has open: nothing of the chat is written here."""
    writer = getattr(store, "_writer", None)
    return bool(getattr(writer, "leased", False)) and not held(writer)


def _key(writer):
    """The chat's file, resolved once per writer: a resolve is a system call per path component, and a mirror's
    store loads its chat on the UI thread at every change (``worker_mirror_journal``)."""
    key = vars(writer).get("_chat_key")
    if key is None:
        key = writer._chat_key = os.path.realpath(os.fspath(writer.path))
    return key


def own(writer):
    """``writer`` just loaded its chat: it is the chat's store in this process."""
    key = _key(writer)
    with _guard:
        _owners[key] = weakref.ref(writer)


def owns(writer):
    """True when ``writer`` is the chat's store in this process: it loaded the chat last, or no other has."""
    key = _key(writer)
    with _guard:
        current = _owners.get(key)
        current = current() if current is not None else None
        if current is None:
            _owners[key] = weakref.ref(writer)
            return True
        return current is writer
