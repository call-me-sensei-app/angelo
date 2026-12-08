# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The conversation journal's file: a compacted base line, then appended change records.

A chat's file (``sessions/<id>.json``, ``SessionStore``) is::

    {...the whole conversation: the version 1 document...}\\n
    {"seq": 1, ...what changed since the base...}\\n
    {"seq": 2, ...what changed since record 1...}\\n

The base is the document every earlier build wrote (one JSON object with
``"version": 1``), with ``messages`` as its last key, so a compacted file opens
in any build. A file with records does not: an earlier build's ``json.loads``
meets "Extra data" and shows an unverified, empty history with its mutation
IDs closed, so it never repeats an admitted mutation; but its next save
writes that empty history over the file, and the chat is lost for every
build. The release candidates before 1.0 behave so. From 1.0 on, a build that
cannot fully read a chat keeps the file beside it before it writes
(``preserve``, ``SessionStore.load``), so a later format never costs a chat.

A record holds only what changed, each part absolute (never "add 1"):

* ``set`` / ``unset``: top-level fields whose cleaned value changed or went;
* ``rows``: ``{"n": length, "at": [[index, row], ...]}``, rows replaced in
  place or appended in order, then the list cut to ``n``;
* ``results``: ``{"del": [key, ...], "set": [[key, record], ...]}`` or
  ``{"all": {...}}``;
* ``ledger``: ``{"closed": bool, "add": [[id, entry], ...]}`` or
  ``{"all": {...}}``.

Durability is that of the whole-file save it replaces: when a save returns,
the state it was given is on disk and synced.

* An append writes its record and newline with one ``write`` on a descriptor
  opened ``O_APPEND``, then ``fsync``s the file before returning. Each record
  is synced before the next is written, so a crash can tear only the last one.
* A rewrite (compaction) writes the base to a temporary file of its own
  (``<id>.json.<random>.tmp``: two writers never share one), ``fsync``s it and
  ``os.replace``s the file, as the whole-file save did; there is no directory
  sync, as before. A temporary file a crash left is removed by the next load.
* ``fsync``, not macOS's ``F_FULLFSYNC``: as before the journal, a save waits
  for the file system, not for the drive's own cache (a power cut can lose
  the last saves the drive acknowledged; they then load as a torn tail or the
  previous base). ``F_FULLFSYNC`` takes milliseconds per call, on the main
  thread four times per edit and under the controller lock at admission.
* ``read`` ignores a torn last record: one without its newline, or one that is
  not valid UTF-8 JSON. Any other malformed line, a sequence gap or an
  operation that does not fit the document is corruption (``ValueError``),
  which the session loader treats as unverified history (fail closed).
* A writer appends only to the file it last wrote (the same device, inode,
  size, modification and change times, one link), opened without following a
  link, and checks and writes under an exclusive ``flock`` on POSIX. Anything else (another writer, an
  earlier build's rewrite, a restored or replaced file, a write that failed
  part way) makes the save rewrite the whole file, and that rewrite writes
  only over the file as its store last read or wrote it (``session_guard``):
  another writer's content is never written over (``JournalTaken``).
* A failed append is cut back under the lock, and the error carries the file
  as it was left (``journal_left``), so a writer's own I/O error never reads
  as another writer's change.

Windows (not exercised on this host): ``O_BINARY`` keeps the separator one byte; there is no ``flock`` (another app on
the same profile is unsupported there, as on POSIX); ``st_ino`` is the NTFS file index; a descriptor's ``st_ctime`` is
the change time on Python 3.13. Both tick (15.6 ms): ``read`` settles its witness first (``change_clock``), so a write
during the read is seen; one in the tick of a writer's own last stamp is not. Every reader here opens the file sharing
read, write and delete (``open_shared``: ``CreateFileW`` with ``FILE_SHARE_DELETE``), so a reader never fails a writer
with a sharing violation, and a replace uses POSIX semantics (``win32_replace``), so it lands while such a reader
holds the file. Where those are unsupported, ``os.replace`` (``MoveFileExW``) refuses a name any handle has open, so
no writer here holds one on its target across the replace: the guard's check closes its own and re-checks the file by
``stat`` just before it (``rewrite``'s ``before_replace``). A refused replace is retried briefly; one that still fails
leaves the writer appending to the file as it was.
"""

import errno
import json
import os
import stat
import threading
import time
import uuid
import zlib

from . import nofollow, owned_paths, shared_replace
from .session_group_commit import GroupCommitWriter, flush_all, flush_path, tail_has_mutation_uncertainty as _tail_has_mutation_uncertainty  # noqa: F401

try:
    import fcntl
except ImportError:  # Windows: another app on the same profile is unsupported there as well.
    fcntl = None

ENCODER = json.JSONEncoder(ensure_ascii=False, allow_nan=False)
STRUCTURED = frozenset({"messages", "results", "invocations"})
BINARY = getattr(os, "O_BINARY", 0)  # Windows: never translate the record separator.
_WINDOWS = os.name == "nt"
# CreateFileW: read access, share read, write and delete, open an existing file.
_GENERIC_READ, _SHARE_ALL, _OPEN_EXISTING, _ATTRIBUTE_NORMAL, _OPEN_REPARSE_POINT = 0x80000000, 0x7, 3, 0x80, 0x200000
FILE_SHARE_DELETE = 0x4
_CHUNK = 1 << 20
# A store's load asks this thread's next ``read`` of its file what it read (``session_guard.GuardedWriter.loading``).
capture = threading.local()


def encode(value):
    """The journal's canonical bytes for one JSON value (``json.dumps`` defaults, UTF-8, finite numbers)."""
    return ENCODER.encode(value).encode("utf-8")


def obj(items):
    """A JSON object from ``(key, encoded value)`` pairs, without encoding the values again."""
    return b"{" + b", ".join(encode(key) + b": " + value for key, value in items) + b"}"


class JournalInfo:
    """What ``read`` found: the base and record sizes, the record count and a torn last record; the file's
    ``identity`` (``full_identity``, None when it changed during the read) and the CRC-32 of the bytes read."""

    __slots__ = ("base_bytes", "tail_bytes", "records", "torn", "identity", "crc")

    def __init__(self, base_bytes, tail_bytes, records, torn):
        self.base_bytes, self.tail_bytes, self.records, self.torn = base_bytes, tail_bytes, records, torn
        self.identity = self.crc = None


def read(path, settle=None):
    """The conversation as one raw document (base plus records), and its ``JournalInfo``.

    Raises ``FileNotFoundError`` for a missing file and ``ValueError`` for a corrupt one. A file without records
    (every earlier build's, or a compacted one) is parsed exactly as before, whatever its formatting. ``settle``: what
    waits for the clock (``change_clock.settle``); a reader that never writes on its identity passes one that does not.
    """
    flush_path(path)
    from . import change_clock
    with open(open_shared(path), "rb") as handle:
        try:   # A write during the read then changes the identity, in the tick of the last stamp too.
            before = (settle or change_clock.settle)(os.fstat(handle.fileno()))
        except change_clock.Unsettled:
            before = None   # The clock went back: never trusted.
        data = handle.read()
        after = os.fstat(handle.fileno())
    raw, info = _parse(data)
    info.identity = full_identity(after) if before is not None and _identity(before) == _identity(after) else None
    info.crc = zlib.crc32(data)
    if getattr(capture, "path", None) == path:
        capture.info = info
    return raw, info


def _parse(data):
    torn = False
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        start = data.rfind(b"\n", 0, error.start) + 1
        next_nl = data.find(b"\n", error.start)
        if start == 0 or (next_nl not in (-1, len(data) - 1) and _tail_has_mutation_uncertainty(data[next_nl + 1:].split(b"\n"))):
            raise ValueError("The conversation journal is not valid UTF-8") from error
        text, torn = data[:start].decode("utf-8"), True
    decoder = json.JSONDecoder()
    raw, end = decoder.raw_decode(text, len(text) - len(text.lstrip()))
    if type(raw) is not dict:
        raise ValueError("The conversation journal's base is not a JSON object")
    rest = text[end:]
    if not rest.strip():
        return raw, JournalInfo(len(data), 0, 0, torn)
    if not rest.startswith("\n"):
        raise ValueError("The conversation journal's base is not followed by a record line")
    lines = rest[1:].split("\n")
    last = len(lines) - 1  # "" when the file ends with its newline.
    records = 0
    for index, line in enumerate(lines):
        if index == last:
            torn = torn or bool(line)  # An unterminated last record never finished its write.
            break
        try:
            record = json.loads(line)
        except ValueError:
            if (index == last - 1 and not lines[last]) or not _tail_has_mutation_uncertainty(lines[index + 1:]):
                torn = True  # Torn last record or torn non-barrier group-commit tail.
                break
            raise
        records += 1
        apply(raw, record, records)
    base = data.find(b"\n") + 1  # A file with records was compacted by this writer: its base is one line.
    return raw, JournalInfo(base, len(data) - base, records, torn)


def apply(raw, record, seq):
    """Apply one record to the raw document; ``ValueError`` when it does not fit."""
    if type(record) is not dict or record.get("seq") != seq or type(record["seq"]) is not int:
        raise ValueError("Conversation journal record %d is out of sequence" % seq)
    unknown = set(record) - {"seq", "set", "unset", "rows", "results", "ledger"}
    if unknown:
        raise ValueError("Conversation journal record %d has unknown parts" % seq)
    fields = record.get("set", {})
    removed = record.get("unset", [])
    if type(fields) is not dict or type(removed) is not list or STRUCTURED & (set(fields) | set(removed)):
        raise ValueError("Conversation journal record %d sets a field it may not" % seq)
    raw.update(fields)
    for name in removed:
        if type(name) is not str:
            raise ValueError("Conversation journal record %d unsets a field it may not" % seq)
        raw.pop(name, None)
    if "rows" in record:
        _apply_rows(raw, record["rows"], seq)
    if "results" in record:
        raw["results"] = _apply_keyed(raw.get("results"), record["results"], seq, deletes=True)
    if "ledger" in record:
        _apply_ledger(raw, record["ledger"], seq)


def _apply_rows(raw, change, seq):
    rows = raw.get("messages")
    if type(rows) is not list or type(change) is not dict or set(change) != {"n", "at"}:
        raise ValueError("Conversation journal record %d has malformed rows" % seq)
    length, updates = change["n"], change["at"]
    if type(length) is not int or type(updates) is not list:
        raise ValueError("Conversation journal record %d has malformed rows" % seq)
    for update in updates:
        if type(update) is not list or len(update) != 2 or type(update[0]) is not int or update[0] < 0:
            raise ValueError("Conversation journal record %d has a malformed row" % seq)
        index, row = update
        if index < len(rows):
            rows[index] = row
        elif index == len(rows):
            rows.append(row)
        else:
            raise ValueError("Conversation journal record %d skips a row" % seq)
    if not 0 <= length <= len(rows):
        raise ValueError("Conversation journal record %d has a row count that does not fit" % seq)
    del rows[length:]


def _apply_keyed(current, change, seq, *, deletes):
    """``{"all": {...}}`` or ``{"del": [...], "set": [[key, value], ...]}`` on a dict; returns the dict."""
    if type(change) is not dict:
        raise ValueError("Conversation journal record %d has a malformed table" % seq)
    if set(change) == {"all"}:
        if type(change["all"]) is not dict:
            raise ValueError("Conversation journal record %d has a malformed table" % seq)
        return change["all"]
    if type(current) is not dict or not set(change) <= {"del", "set"} or not deletes and "del" in change:
        raise ValueError("Conversation journal record %d changes a table that does not fit" % seq)
    removed, values = change.get("del", []), change.get("set", [])
    if type(removed) is not list or type(values) is not list:
        raise ValueError("Conversation journal record %d has a malformed table" % seq)
    for key in removed:
        if type(key) is not str or key not in current:
            raise ValueError("Conversation journal record %d removes an unknown entry" % seq)
        del current[key]
    for pair in values:
        if type(pair) is not list or len(pair) != 2 or type(pair[0]) is not str:
            raise ValueError("Conversation journal record %d has a malformed entry" % seq)
        current[pair[0]] = pair[1]
    return current


def _apply_ledger(raw, change, seq):
    if type(change) is dict and set(change) == {"all"}:
        raw["invocations"] = change["all"]
        return
    ledger = raw.get("invocations")
    if (type(change) is not dict or not set(change) <= {"closed", "add"} or type(ledger) is not dict
            or type(ledger.get("entries")) is not dict):
        raise ValueError("Conversation journal record %d changes a ledger that does not fit" % seq)
    if "closed" in change:
        ledger["closed"] = change["closed"]
    added = change.get("add", [])
    if type(added) is not list:
        raise ValueError("Conversation journal record %d has a malformed ledger" % seq)
    for pair in added:
        # The ledger only grows: an entry written twice is not a record this writer makes.
        if type(pair) is not list or len(pair) != 2 or type(pair[0]) is not str or pair[0] in ledger["entries"]:
            raise ValueError("Conversation journal record %d has a malformed ledger entry" % seq)
        ledger["entries"][pair[0]] = pair[1]


def rewrite(path, data, before_replace=None):
    """Replace the file with ``data`` (a base line): temporary file, ``fsync``, ``os.replace``.

    Returns the new file's identity (``_identity``), or None when the file at
    ``path`` is no longer the one written (the next save rewrites again). On
    failure the temporary file is removed and the old file is unchanged.
    ``before_replace``, when given, runs after the temporary file is synced and
    closed, just before the replace; what it raises stops the replace.
    """
    owned_paths.require_writable(path)   # C first: no temporary is made beside a target it refuses.
    temporary = path.parent / ("%s.%s.tmp" % (path.name, uuid.uuid4().hex[:12]))   # O_EXCL; short (worker_paths)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | BINARY, 0o600)
    try:
        try:
            _write_all(fd, data)
            os.fsync(fd)
            written = os.fstat(fd)
        finally:
            os.close(fd)
        if before_replace is not None:
            before_replace()
        replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    # A rename may update the file's change time: read it from the path, and keep it only for the same file.
    try:
        status = stat_of(path)
    except OSError:
        return None
    same = (status.st_dev, status.st_ino, status.st_size) == (written.st_dev, written.st_ino, written.st_size)
    return _identity(status) if same else None


def replace(source, target, attempts=shared_replace.ATTEMPTS):
    """``shared_replace.replace``: on Windows a POSIX-semantics rename retried while a handle not sharing delete holds
    ``target`` (an indexer, a scan; module docstring). Every add-on replace is that one (the site test lists them)."""
    return shared_replace.replace(source, target, attempts)


def discard_stale(path, older_than=60.0):
    """Remove what a crash left beside ``path`` over ``older_than`` seconds ago (never the chat file itself).

    Temporary files of its rewrites and of its kept copies (``session_kept``), the legacy ``<id>.tmp``, and an
    empty kept name: a copy creates its name empty and fills it in milliseconds (``session_kept._copy_new``),
    so an empty one that old was left by a kill mid-copy. One scan of the folder.
    """
    now, prefix, legacy = time.time(), path.name + ".", path.with_suffix(".tmp").name
    try:
        entries = os.scandir(path.parent)
    except OSError:
        return  # No folder: nothing was left in it.
    with entries:
        for entry in entries:
            name = entry.name
            temporary = name == legacy or name.startswith(prefix) and name.endswith(".tmp")
            if not temporary and not (name.startswith(prefix) and name.endswith(".unreadable")):
                continue
            try:
                status = entry.stat(follow_symlinks=False)
                if (stat.S_ISREG(status.st_mode) and now - status.st_mtime > older_than
                        and (temporary or status.st_size == 0) and owned_paths.may_write(entry.path)):
                    os.unlink(entry.path)
            except OSError:
                continue  # Gone, or another writer's: it is never read.


def stat_of(path):
    """``os.stat(path, follow_symlinks=False)``; for a regular file as a descriptor reports it (``os.fstat``, then
    closed). Identities here are compared with descriptors' (``append``, ``read``), and on Windows a path's stat can
    lag its file (NTFS updates a directory entry lazily): a lagging one would read as another writer's change."""
    status = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(status.st_mode):
        return status   # A link, a folder or a pipe: never opened (a pipe's open would wait).
    fd = open_shared(path, follow=False)
    try:
        return os.fstat(fd)
    finally:
        os.close(fd)


def _identity(status):
    """What a writer checks before it appends: any other writer's change alters at least one of these."""
    return status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns, status.st_ctime_ns


def full_identity(status):
    """``_identity`` plus the link count and the file type (``session_guard``)."""
    return _identity(status) + (status.st_nlink, stat.S_IFMT(status.st_mode))


class Appended(tuple):
    """The identity ``append`` returns (``_identity``), also carrying the bytes it appended (``record``) and the
    file's ``full_identity`` as written, for a writer that tracks the file's content (``session_guard``)."""


def crc_of(fd):
    """The CRC-32 of a descriptor's whole file, read from its start."""
    os.lseek(fd, 0, os.SEEK_SET)
    crc = 0
    while True:
        chunk = os.read(fd, _CHUNK)
        if not chunk:
            return crc
        crc = zlib.crc32(chunk, crc)


def open_shared(path, follow=True, reparse_point=False):
    """Read-only delete-sharing descriptor (POSIX: ``os.open``/``nofollow``; Windows: native guard or ``CreateFileW``,
    ``nofollow.guarded`` when ``not follow``). ``reparse_point`` opens a reparse point; native guard rejects surrogates."""
    if not _WINDOWS:
        return os.open(path, os.O_RDONLY | BINARY) if follow else nofollow.open(path, os.O_RDONLY | BINARY)
    def _open():
        guard = shared_replace._native_guard()
        if guard is not None:
            return guard.open_shared_read(path, bool(reparse_point))
        win32 = _win32()
        handle = win32.create(str(path), _GENERIC_READ, _SHARE_ALL, None, _OPEN_EXISTING,
                              _ATTRIBUTE_NORMAL | (_OPEN_REPARSE_POINT if reparse_point else 0), None)
        if handle is None or handle == win32.invalid:
            code = win32.last_error()
            number = errno.ENOENT if code in (2, 3) else errno.EACCES if code in (5, 32) else errno.EIO
            raise OSError(number, "%s (Windows error %d)" % (os.strerror(number), code), str(path))
        try:
            return win32.descriptor(handle, os.O_RDONLY | BINARY)
        except BaseException:
            win32.close(handle)
            raise
    return _open() if follow else nofollow.guarded(path, _open, flag=0)


def read_bytes(path):
    """The whole file at ``path``, read through ``open_shared`` (every reader of a chat's file does)."""
    flush_path(path)
    with open(open_shared(path), "rb") as handle:
        return handle.read()


_win32_api = None


def _win32():
    """``CreateFileW``, ``CloseHandle``, ``GetLastError`` and ``msvcrt.open_osfhandle``, bound once (Windows)."""
    global _win32_api
    if _win32_api is None:
        import ctypes
        import msvcrt
        from ctypes import wintypes
        from types import SimpleNamespace
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel32.CreateFileW
        create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                           wintypes.DWORD, wintypes.HANDLE)
        create.restype = wintypes.HANDLE
        _win32_api = SimpleNamespace(create=create, close=kernel32.CloseHandle, last_error=ctypes.get_last_error,
                                     descriptor=msvcrt.open_osfhandle, invalid=ctypes.c_void_p(-1).value)
    return _win32_api


def append(path, identity, data):
    """Append one record line to the file last written as ``identity``; returns the new identity.

    ``FileChanged`` when the file is not that one (nothing is written).
    Otherwise a failed write is cut back to the old size where possible and
    the error raised; the caller rewrites the whole file next time. The error
    carries ``journal_left``: the file's ``full_identity`` as this write left it,
    taken under the lock, and whether it was cut back (None when unknown).
    """
    owned_paths.require_writable(path)
    try:
        fd = nofollow.open(path, os.O_WRONLY | os.O_APPEND | BINARY)
    except OSError as error:  # Gone, a link, or not writable: a rewrite replaces it or reports why it cannot.
        raise FileChanged("The conversation journal cannot be appended to: %s" % error) from error
    try:
        if fcntl is not None:
            # Another app on this profile appends between our check and our write only after this one is done,
            # so it sees our record and rewrites instead; and a failed write is never cut back over its record.
            fcntl.flock(fd, fcntl.LOCK_EX)
        status = os.fstat(fd)
        if _identity(status) != identity or status.st_nlink != 1:
            raise FileChanged("The conversation journal was changed by another writer")
        try:
            _write_all(fd, data)
            os.fsync(fd)
            status = os.fstat(fd)
        except BaseException as error:
            cut = True
            try:
                os.ftruncate(fd, identity[2])
            except OSError:
                cut = False
            try:
                error.journal_left = (full_identity(os.fstat(fd)), cut)
            except (OSError, AttributeError):
                pass
            raise
        written = Appended(_identity(status))
        written.record, written.full = data, full_identity(status)
        return written
    finally:
        os.close(fd)


def _write_all(fd, data):
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("The conversation journal write made no progress")
        view = view[written:]


class FileChanged(OSError):
    """The file on disk is not the one this writer last wrote: rewrite, never append."""

class JournalHosted(OSError):
    """Another process is this chat's single writer (``worker_journal_owner``): nothing is written here."""

class JournalTaken(OSError):
    """Another writer changed this chat's file: its store writes nothing over it (``session_guard``)."""
