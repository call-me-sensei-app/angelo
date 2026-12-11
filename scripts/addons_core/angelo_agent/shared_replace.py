# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every replace of a file the add-on keeps (a save written whole to a temporary name, then moved over the old one),
and the reads of such files. No bpy; standard library only, so a background Angelo's plain script uses it too.

Windows refuses ``os.replace`` (``MoveFileExW``) onto a name any handle holds open, ``PermissionError`` with
``[WinError 5]``, and the files kept here are open often: the library's reload or another window reads a job's state
while its worker saves it, another Angelo starts on the same profile, an engine re-imports the asset just written,
the person's editor, a sync client or a scan holds one for a moment. A save refused that way is lost; a caller that
did not expect it strands what it was saving (a finished job stayed "generating", CI 41887060350).

* ``replace`` is ``os.replace`` on POSIX. On Windows it is ``win32_replace`` (POSIX semantics: it lands while a
  reader that shares delete holds the file, and that reader keeps the file it opened), retried with growing pauses
  while a handle that does not share delete holds either name, ``ATTEMPTS`` tries (100 ms of pauses in all). A folder,
  which ``win32_replace`` cannot open, is moved with ``os.replace`` under the same retries, onto a free name only
  (Windows refuses a folder onto any existing name: ``FileExistsError`` at once). A folder at the name of a file is
  never a reader: ``IsADirectoryError`` at once. ``retried`` gives a rename of another kind (an anchored
  one, ``checkpoint_filesystem``) the same retries. A refusal that outlasts the retries raises ``Refused`` (a
  ``PermissionError``): its caller says so and keeps what it was saving (``test_native_shared_replace_sites`` names
  each caller and its path). Every call gets its retries; a caller that tries again from a timer or a UI tick waits
  ``RETRY_SECONDS`` after a ``Refused`` first, so a file held for good never costs the main thread at every tick.
  A save made once, off the main thread, with no later try in its launch passes ``PATIENT_ATTEMPTS`` (1.9 s of
  pauses in all): the short retries are sized for a tick, and its refusal lasts the launch
  (``test_native_shared_replace_once`` names the two that do).
* ``open_shared``, ``open_file``, ``read_bytes`` and ``read_text`` read such a file sharing read, write and delete
  (``session_journal.open_shared``), so a reader of ours never refuses a writer's replace. A plain script outside
  the add-on package (``studio_assets_convert``) uses ``replace`` and ``retried`` only: the readers need the
  package on Windows.

Every replace and remove first asks C whether Angelo may write the target (``owned_paths.require_writable``: its
private folders, what it made, or a path vouched for), so an object a script changed can't aim a save at a file of
the person's (doc/angelo/script_confinement.rst, "Angelo's own I/O").

Cost on the success path (``test_native_shared_replace``): POSIX, three Python calls and one flag test over
``os.replace``, plus C's check in the app (the target's folder resolved and judged); Windows, the journal's own rename (``CreateFileW``, ``SetFileInformationByHandle``, ``CloseHandle``)
in place of ``MoveFileExW``. The checker ``test_native_shared_replace_sites`` fails on any other replace or rename in
the add-on that it does not list with its reason.
"""

import errno
import os
import stat
import sys
import time

try:
    import _bpy as _native_bpy
except ImportError:   # Outside Blender.
    _native_bpy = None

try:
    from . import owned_paths as _owned
except ImportError:   # A plain script outside the package (studio_assets_convert): beside it, as itself.
    import owned_paths as _owned

try:
    from . import win32_replace
except ImportError:   # A background Angelo's plain script (``studio_assets_convert``): its sibling module.
    import win32_replace

_WINDOWS = os.name == "nt"
ATTEMPTS = 5
PAUSE = 0.01   # Seconds before the second try; the next pauses grow by as much (10, 20, 30 and 40 ms).
# A caller that saves from a timer or UI tick tries a refused save (``Refused``) again no sooner than this: a file
# held for good then costs the main thread one replace's pauses (100 ms) this often, never at every tick.
RETRY_SECONDS = 5.0
# The tries of a save with no later try in its launch (the per-user cache-key secret, a warm-up's base): pauses of
# 10 to 190 ms, 1.9 s in all, then ``Refused`` as ever. A scan of a file just written held it past the usual 100 ms
# on a loaded machine (VM CI, 78d279707a1, win-1). Never from a timer or a UI tick: those wait ``RETRY_SECONDS`` and
# try again, and a file held for good must not cost them this.
PATIENT_ATTEMPTS = 20
_ATTRIBUTE_DIRECTORY = 0x10   # FILE_ATTRIBUTE_DIRECTORY (``st_file_attributes``, Windows)
_NO_HARD_LINKS = frozenset({errno.EOPNOTSUPP, getattr(errno, "ENOTSUP", errno.EOPNOTSUPP),
                            errno.EPERM, errno.EMLINK, errno.EXDEV})
# Told each ``Refused`` target (any thread): the add-on's window shows the person a card (``refused_saves``).
on_refused = None


class Refused(PermissionError):
    """Windows still refused a replace after its retries: a handle that does not share delete holds a name. Never
    raised on POSIX, where no reader refuses a replace (a ``PermissionError`` there is the folder's own)."""


def replace(source, target, attempts=ATTEMPTS, shown=None, told=True, *, verify=None):
    """Replace ``target`` with ``source`` (module docstring); ``Refused`` when Windows still refuses it. ``shown``:
    the file the person knows, told in place of ``target`` (a move aside names the file it moves); ``told=False``
    for a caller that tells the person itself (``on_refused`` is not called). ``target`` is one C says Angelo may
    write (``owned_paths.require_writable``), whatever object named it, or ``PermissionError``. An optional
    ``verify()`` checks the caller's entry witnesses immediately before each attempt, including Windows retries. On
    Windows inside Angelo, the rename prefers ``_bpy._angelo_guard.replace_shared`` (confinement-checked
    delete-sharing rename without ctypes; paths decode through strict UTF-8 so unpaired UTF-16 surrogates in NTFS
    filenames are rejected)."""
    _owned.require_writable(target)
    if not _WINDOWS:
        if verify is not None:
            verify()
        return os.replace(source, target)
    if verify is None:
        return retried(_windows_replace, source, target, attempts, shown, told)

    def checked(source, target):
        _owned.require_writable(target)
        verify()
        return _windows_replace(source, target)

    return retried(checked, source, target, attempts, shown, told)


def _publish_new_exclusive_copy(source, target, *, verify=None):
    """POSIX no-hard-link fallback: atomically create ``target`` with ``O_CREAT | O_EXCL`` (never ``os.replace``)."""
    _owned.require_writable(target)
    _owned.require_writable(source)
    if verify is not None:
        verify()
    src_fd = open_shared(source, nofollow=True)
    dst_fd = -1
    dst_identity = None
    try:
        src_info = os.fstat(src_fd)
        if not stat.S_ISREG(src_info.st_mode):
            raise OSError(errno.EINVAL, "staged source is not a regular file", os.fspath(source))
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        dst_fd = os.open(target, flags, (src_info.st_mode & 0o777) or 0o600)
        dst_info = os.fstat(dst_fd)
        dst_identity = (dst_info.st_dev, dst_info.st_ino)
        _owned.own(target)
        with os.fdopen(src_fd, "rb") as src_file:
            src_fd = -1
            with os.fdopen(dst_fd, "wb") as dst_file:
                dst_fd = -1
                while chunk := src_file.read(1 << 20):
                    dst_file.write(chunk)
                dst_file.flush()
                os.fsync(dst_file.fileno())
                dst_info = os.fstat(dst_file.fileno())
                dst_identity = (dst_info.st_dev, dst_info.st_ino)
    except BaseException:
        if dst_fd >= 0:
            os.close(dst_fd)
        if src_fd >= 0:
            os.close(src_fd)
        if dst_identity is not None:
            try:
                cur = os.lstat(target)
                if (cur.st_dev, cur.st_ino) == dst_identity:
                    os.unlink(target)
            except OSError:
                pass
        raise
    try:
        os.unlink(source)
    except FileNotFoundError:
        pass
    except BaseException:
        try:
            cur = os.lstat(target)
            if (cur.st_dev, cur.st_ino) == dst_identity:
                os.unlink(target)
        except OSError:
            pass
        raise
    return dst_identity


def publish_new(source, target, attempts=ATTEMPTS, shown=None, told=True, *, verify=None):
    """Publish ``source`` at an absent ``target`` without overwriting an entry that arrived meanwhile.

    POSIX links ``source`` to ``target`` atomically (raising ``FileExistsError`` if anything arrived) and unlinks
    ``source``, keeping the same owned inode at link count 1; filesystems without hard links (FAT32/exFAT) create
    ``target`` atomically with ``O_CREAT | O_EXCL`` and copy (never calling ``os.replace``). Returns the new
    ``(st_dev, st_ino)`` when the copy fallback ran, else ``None``. Windows renames without replacing under ``retried``.
    """
    _owned.require_writable(target)
    _owned.require_writable(source)
    if not _WINDOWS:
        if verify is not None:
            verify()
        try:
            os.link(source, target)
        except OSError as error:
            if error.errno not in _NO_HARD_LINKS:
                raise
            return _publish_new_exclusive_copy(source, target, verify=verify)
        os.unlink(source)
        return None

    def rename_new(source, target):
        _owned.require_writable(target)
        if verify is not None:
            verify()
        try:
            os.rename(source, target)
        except PermissionError as error:
            if _is_script_confined(error):
                raise
            if os.path.lexists(target):
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), os.fspath(target)) from error
            raise

    retried(rename_new, source, target, attempts, shown, told)


def replace_checked(source, target, owner):
    """Windows Fab registry file replacement with the transaction's owned close outcome."""
    if type(owner) is not win32_replace.CheckedReplace:
        raise TypeError("checked replacement requires a Windows native replacement owner")
    _owned.require_writable(target)
    return retried(owner.replace, source, target)


def remove(path, attempts=ATTEMPTS, told=True, *, verify=None):
    """Remove ``path`` (already gone: done). Windows refuses a delete while a handle that does not share delete holds
    the file: retried as ``replace`` is, then ``Refused`` (told unless ``told=False``). ``path`` as ``replace``'s
    ``target``. ``verify()`` has the same meaning as in ``replace``."""
    _owned.require_writable(path)
    if not _WINDOWS:
        if verify is not None:
            verify()
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        return

    def unlink(source, _target):
        if verify is not None:
            _owned.require_writable(source)
            verify()
        try:
            os.unlink(source)
        except FileNotFoundError:
            pass
        except PermissionError as error:
            if os.path.isdir(source):   # A folder at the name refuses every try: never a holder to wait for.
                raise IsADirectoryError(errno.EISDIR, "A folder is where the file is", os.fspath(source)) from error
            raise
    retried(unlink, path, path, attempts, None, told)


def tell(path):
    """Tell the person ``path`` is held (``on_refused``), for a caller with its own retries that gave up."""
    _tell(path)


def discard(temporary):
    """Remove a save's temporary file after its replace failed; quietly, when it is gone or cannot go now (or is not
    one C says Angelo may write)."""
    try:
        os.remove(_owned.require_writable(temporary))
    except OSError:
        pass


def retried(move, source, target, attempts=ATTEMPTS, shown=None, told=True):
    """``move(source, target)``, tried again with growing pauses while Windows refuses it (``PermissionError``): a
    handle that does not share delete holds a name. ``replace`` and the anchored renames (``checkpoint_filesystem``)
    use it; ``IsADirectoryError`` (a folder in a file's place) and script confinement refusals (``ScriptConfined``)
    are never retried. Windows' last refusal raises ``Refused``."""
    for attempt in range(1, attempts + 1):
        try:
            return move(source, target)
        except PermissionError as error:
            if _is_script_confined(error) or not _WINDOWS:
                raise   # Confinement refusal (never retry/wrap), or POSIX folder permission error.
            if attempt >= attempts:
                if told:
                    _tell(target if shown is None else shown)
                if isinstance(error, Refused):
                    raise
                raise Refused(error.errno, error.strerror, error.filename, getattr(error, "winerror", None),
                              error.filename2) from error
            time.sleep(PAUSE * attempt)


def _tell(target):
    told = on_refused
    if told is not None:
        try:
            told(target)
        except Exception:   # Telling the person never changes what the caller is told.
            pass


def _windows_replace(source, target):
    try:
        guard = _native_replace_guard()
        if guard is not None:
            mode = guard.replace_shared(source, target)
            win32_replace.last = mode
            if mode == win32_replace.CLASSIC and not win32_replace._logged:
                win32_replace._logged = True
                print("Angelo: files are replaced without POSIX semantics here (native fallback); a reader holding "
                      "one open delays its save", file=sys.stderr)
            return
        return win32_replace.replace(source, target)
    except PermissionError as error:
        if _is_script_confined(error):
            raise
        if _folder(source):   # A folder (or a link to one): ``win32_replace`` opens files only.
            if os.path.lexists(target):   # Windows never moves a folder onto a name in use: no reader to wait for.
                raise FileExistsError(errno.EEXIST, "Something is already where the folder goes",
                                      os.fspath(target)) from error
            return os.replace(source, target)
        if os.path.isdir(target):   # A folder at a file's name refuses every try: never a reader to wait for.
            raise IsADirectoryError(errno.EISDIR, "A folder is where the file goes", os.fspath(target)) from error
        raise


def _folder(path):
    """A folder, or a link or junction to one (dangling too: Windows marks the link itself as a directory)."""
    try:
        status = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(status.st_mode) or bool(getattr(status, "st_file_attributes", 0) & _ATTRIBUTE_DIRECTORY) or (
        stat.S_ISLNK(status.st_mode) and os.path.isdir(path))


def _guard_module():
    return getattr(_native_bpy, "_angelo_guard", None) if _native_bpy is not None else getattr(
        sys.modules.get("_bpy"), "_angelo_guard", None)


def _is_script_confined(error):
    """Whether ``error`` is a script confinement refusal (a ``PermissionError`` subclass that must not be retried)."""
    guard = _guard_module()
    confined_type = getattr(guard, "ScriptConfined", None)
    if isinstance(confined_type, type) and isinstance(error, confined_type):
        return True
    return type(error).__name__ in ("ScriptConfined", "_PythonConfined") and hasattr(error, "reason")


def _native_guard():
    """Native C guard module exposing ``open_shared_read``, or None outside Blender."""
    guard = _guard_module()
    return guard if guard is not None and hasattr(guard, "open_shared_read") else None


def _native_replace_guard():
    """Native C guard module exposing ``replace_shared``, or None outside Blender."""
    guard = _guard_module()
    return guard if guard is not None and hasattr(guard, "replace_shared") else None


def open_shared(path, flags=os.O_RDONLY | getattr(os, "O_BINARY", 0), reparse_point=False, nofollow=False):
    """A read-only descriptor for ``path`` that never refuses a writer's replace. POSIX, where no reader refuses one:
    ``os.open(path, flags)`` (a reader that must not wait on a FIFO passes ``O_NONBLOCK``). Windows:
    ``_bpy._angelo_guard.open_shared_read`` inside Angelo (delete-sharing read applying confinement file-read
    admission rules without ctypes; paths decode through strict UTF-8 so NTFS filenames containing unpaired UTF-16
    surrogates are rejected), else ``session_journal.open_shared`` (sharing read, write and delete; ``reparse_point``
    opens a reparse point itself). ``nofollow``: never through a link at ``path`` on any platform (the ``nofollow``
    module: POSIX's ``O_NOFOLLOW``; on Windows an identity check, as no flag refuses a link there)."""
    from . import nofollow as links
    if not _WINDOWS:
        if nofollow:
            return links.open(path, flags)
        return os.open(path, flags)
    guard = _native_guard()
    if guard is not None:
        opener = lambda: guard.open_shared_read(path, bool(reparse_point))   # noqa: E731
    else:
        from . import session_journal
        if reparse_point:   # Opt-in only: every other caller's open is exactly as it was.
            opener = lambda: session_journal.open_shared(path, reparse_point=True)   # noqa: E731
        else:
            opener = lambda: session_journal.open_shared(path)   # noqa: E731
    return links.guarded(path, opener, flag=0) if nofollow else opener()


def open_file(path, flags=os.O_RDONLY | getattr(os, "O_BINARY", 0), nofollow=False):
    """``open_shared`` as a binary file object. A descriptor that is no file (a folder at the name, which POSIX
    opens) is closed again and the error names ``path``, never the descriptor."""
    fd = open_shared(path, flags, nofollow=True) if nofollow else open_shared(path, flags)
    try:
        return open(fd, "rb")
    except OSError as error:
        os.close(fd)
        raise type(error)(error.errno, error.strerror, os.fspath(path)) from None
    except BaseException:
        os.close(fd)
        raise


def read_bytes(path):
    """The whole file at ``path``, read through ``open_shared``."""
    with open_file(path) as handle:
        return handle.read()


def read_text(path, encoding="utf-8"):
    """The whole file at ``path`` as text, read through ``open_shared`` (no newline translation: the text written)."""
    return read_bytes(path).decode(encoding)
