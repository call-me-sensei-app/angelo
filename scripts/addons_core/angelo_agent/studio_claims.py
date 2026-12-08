# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One follower per Media Studio generation, across every Angelo open on the same library. No bpy.

A saved fal or BytePlus request can be resumed by any Angelo that reads the library (``video_resume``). Two of them
used to follow the same request at once: duplicate reads and downloads, and, worse, one's late failure (a refused
read, a pause after its progress) written over the other's finished result. So every Studio worker holds its asset's
claim (``CLAIM_FILE``: an operating-system lock on an open file, the pattern of ``studio_assets.sync_lock``; never
waited for, and it ends with the process, so a crash leaves none) for as long as it runs (``StudioJobs._run``).

A resume (its saved state names a request) also reads, under the claim, what another Angelo may have done since this
one last read the library: the request's saved state, its result file, and the person's stops
(``StudioLibrary.stopped_requests``). Only a request still pending at the provider, with no result on disk, and not
stopped is followed; otherwise ``FollowedElsewhere`` says why, with the state to show instead. A result is installed
whole (``fal_video._write``: a temporary renamed into place) after its name, size and SHA-256 are kept
(``fal_video.PUBLISHED_FILE``), so a file there that matches them is the request's finished result even when its
"ready" was never saved (Angelo ended between the two, or Windows refused the state file): a later read of the request
(a revoked key, an expired result) can then never turn it into a failure or download it again. A file anything else
put at that path (an export, a render, a copy) never matches, and one that can't be read is no result. Malformed or
unreadable ``.published.json`` receipts are ignored and leave the saved asset status in place without hiding the record.
"""

import os
import stat
import sys
from pathlib import Path

from . import owned_paths

CLAIM_FILE = ".following.lock"
RESULT_FILES = {"3D": "model.glb", "VIDEO": "video.mp4"}   # What a fal or BytePlus job installs (fal_video.save_*).


class FollowedElsewhere(RuntimeError):
    """Nothing to follow here: another Angelo follows this asset's request (``saved`` empty), already ended it
    (``saved``: its saved state), or the person stopped it (``stopped``)."""

    def __init__(self, saved=None, stopped=False):
        super().__init__("Another Angelo follows or has ended this generation")
        self.saved, self.stopped = dict(saved or {}), stopped


def installed(value, outputs):
    """Make ``value`` (an asset record) ready when it names a request and its result file(s) match what the worker
    installed for that request in ``outputs`` (``matches`` / ``matches_images``), whatever its saved status says."""
    from .studio_state import request_of
    if value.get("status") == "ready":
        return value
    kind = value.get("kind")
    if kind == "IMAGE":
        found = matches_images(Path(outputs), request_of(value) or ANY_REQUEST)
        if found:
            named, files, thumb = found
            value.update(status="ready", progress=100, files=files, thumbnail=thumb, error="",
                         task_id=value.get("task_id") or named)
        return value
    name = RESULT_FILES.get(kind)
    # A record whose saves were all held back by a reader (both the job's state and the record) has no request of its
    # own: the receipt's request, written by the worker from memory, is the only one there is.
    named = matches(Path(outputs) / name, request_of(value) or ANY_REQUEST, kind) if name else None
    if named:   # The request the receipt names: the record's own, or the only one there is.
        value.update(status="ready", progress=100, files=[name], error="", task_id=value.get("task_id") or named)
    return value


ANY_REQUEST = ("any request the receipt names",)


_SEEN = {}   # Result path -> ((request, result stamp, receipt stamp), outcome) judged this session (``matches``).
_CHUNK = 1 << 20
_RECEIPT_MAX = 4096


def matches(path, request, kind):
    """Whether ``path`` holds exactly what ``fal_video._write`` installed there for ``request`` (``PUBLISHED_FILE``:
    request, name, size, SHA-256). Both files are read through one descriptor each whose final name is never followed
    as a link nor waited on as a FIFO on POSIX (``shared_replace.open_shared``), checked to be the stamped regular file
    (inode, size, modification time: the change time means creation on a Windows path, so it isn't compared); the
    result is hashed in bounded chunks, never past the kept size (one byte more shows a file that grew) nor the kind's
    provider limit. Each verdict is kept for the session against both files' stamps (with their change times), so an
    unchanged file is never hashed twice (a match is still opened, so an unreadable one is not ready) and any change
    to either file judges it again. A file that can't be read now is no match, and isn't remembered as one."""
    from .fal_video import PUBLISHED_FILE
    receipt_path = path.parent / PUBLISHED_FILE
    seen, receipt_seen = _regular(path), _regular(receipt_path)
    if not seen or not receipt_seen or not request:
        return False
    stamp, receipt_stamp = _identity(seen), _identity(receipt_seen)
    opened = _opened(path, stamp), _opened(receipt_path, receipt_stamp)
    if None in opened:   # Can't be opened now (a program holding it): no match, asked again at the next reload.
        return False
    # Keyed on the opened descriptors' own stats: their change time is the change time on Windows too, where a path's
    # is the creation time. A stamp still in its clock step is judged, not kept (``_cache_key``).
    key = (request, _cache_key(opened[0]), _cache_key(opened[1]))
    hit = _SEEN.get(str(path))
    if hit and hit[0] == key:
        return hit[1]
    outcome = _judged(path, stamp, receipt_path, receipt_stamp, request, kind)
    # A read refused now (a program holding the file) is asked again at the next reload. A verdict is kept on every
    # volume: re-hashing a result of up to 512 MiB at each Refresh would stall it. On a volume that keeps no change
    # time (FAT32, exFAT) an in-place write that also keeps the size and modification time is therefore not seen
    # until one of them changes (a stated limit, doc/angelo/generative_studio.rst "Stop and restart").
    if outcome is not None:
        _SEEN[str(path)] = (key, outcome)
    return outcome or ""


def _regular(path):
    """``path``'s own stat (never followed through a link) when it is a regular file, else None (one that can't be
    looked at too, so one asset's odd file never stops a library's reload)."""
    try:
        seen = os.lstat(path)
    except (OSError, ValueError):
        return None
    return seen if stat.S_ISREG(seen.st_mode) else None


def _stamp(path):
    """``path``'s own identity (``_identity``) when it is a regular file, else None."""
    seen = _regular(path)
    return _identity(seen) if seen else None


def _identity(seen):
    """A file's identity for comparing a path's stat with its opened descriptor's, taken moments apart."""
    return (seen.st_ino, seen.st_size, seen.st_mtime_ns, seen.st_ctime_ns)


def _cache_key(seen):
    """The session cache's key for a file (``change_clock.cache_key``): its identity once its stamps have left the
    file system clock's step, else a key used once, so a same-size write in that step is never taken as no change."""
    from . import change_clock
    return change_clock.cache_key(seen, (seen.st_ino, seen.st_size, seen.st_mtime_ns, seen.st_ctime_ns), change=True)


def _open(path, stamp):
    """A descriptor for ``path`` that is still the stamped regular file, or None (closed)."""
    from . import shared_replace
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = shared_replace.open_shared(path, flags, nofollow=True)
    except OSError:
        return None
    try:
        opened = os.fstat(fd)
        if stat.S_ISREG(opened.st_mode) and _identity(opened)[:3] == stamp[:3]:   # Inode, size, modification time.
            return fd
    except OSError:
        pass
    os.close(fd)
    return None


def _opened(path, stamp):
    """The stat of a descriptor opened on ``path`` that is still the stamped regular file, or None."""
    fd = _open(path, stamp)
    if fd is None:
        return None
    try:
        return os.fstat(fd)
    except OSError:
        return None
    finally:
        os.close(fd)


def _feed(fd, limit, sink):
    """Hand at most ``limit`` bytes from ``fd`` to ``sink``, in bounded chunks; how many were read. (No generator: a
    resumable job here would be one more for test_native_timer_jobs_scan to tell from a timer's.)"""
    read = 0
    while read < limit:
        chunk = os.read(fd, min(_CHUNK, limit - read))
        if not chunk:
            break
        sink(chunk)
        read += len(chunk)
    return read


def _read_receipt(receipt_path, receipt_stamp):
    """Read and parse bounded ``PUBLISHED_FILE`` JSON; returns dict on valid JSON, False on invalid, None on I/O."""
    import json
    if receipt_stamp[1] > _RECEIPT_MAX:
        return False
    fd = _open(receipt_path, receipt_stamp)
    if fd is None:
        return None
    try:
        parts = []
        _feed(fd, _RECEIPT_MAX + 1, parts.append)
        kept = json.loads(b"".join(parts).decode("utf-8"))
        return kept if isinstance(kept, dict) else False
    except OSError:
        return None
    except (ValueError, RecursionError):
        return False
    finally:
        os.close(fd)


def _hash_matches(path, stamp, expected_sha):
    import hashlib
    fd = _open(path, stamp)
    if fd is None:
        return None
    try:
        hashed = hashlib.sha256()
        read = _feed(fd, stamp[1] + 1, hashed.update)   # One byte past the kept size: a file that grew never matches.
        return read == stamp[1] and hashed.hexdigest() == expected_sha
    except OSError:
        return None
    finally:
        os.close(fd)


def _judged(path, stamp, receipt_path, receipt_stamp, request, kind):
    from .fal_video import MAX_VIDEO
    from .studio_generation import MAX_MODEL
    kept = _read_receipt(receipt_path, receipt_stamp)
    if not isinstance(kept, dict):
        return kept
    limit = MAX_VIDEO if kind == "VIDEO" else MAX_MODEL
    named = kept.get("request")
    if (not isinstance(named, str) or not named or (request is not ANY_REQUEST and named != request)
            or kept.get("file") != path.name or type(kept.get("size")) is not int or kept.get("size") != stamp[1]
            or stamp[1] > limit):
        return False
    ok = _hash_matches(path, stamp, kept.get("sha256"))
    if ok is None:
        return None
    return named if ok else ""


def _valid_image_name(name):
    return (isinstance(name, str) and bool(name) and "\x00" not in name and "/" not in name and "\\" not in name
            and name not in {".", ".."} and Path(name).name == name
            and Path(name).suffix.lower() in {".png", ".jpg", ".webp"})


def matches_images(directory, request):
    """Verify a bounded multi-image ``PUBLISHED_FILE`` manifest (or legacy single-image receipt) for ``request``.

    Returns ``(request_id, files, thumbnail)`` when every listed image exists and matches its recorded size and
    SHA-256, else ``None``. Legacy receipts without ``kind: "IMAGE"`` recover only the single image they prove."""
    from .fal_video import PUBLISHED_FILE
    from .studio_generation import MAX_IMAGE
    directory = Path(directory)
    receipt_path = directory / PUBLISHED_FILE
    receipt_seen = _regular(receipt_path)
    if not receipt_seen or not request:
        return None
    receipt_stamp = _identity(receipt_seen)
    receipt_opened = _opened(receipt_path, receipt_stamp)
    if receipt_opened is None:
        return None
    kept = _read_receipt(receipt_path, receipt_stamp)
    if not isinstance(kept, dict):
        return None
    if kept.get("kind") == "IMAGE":
        entries, thumb = kept.get("files"), kept.get("thumbnail")
    elif "kind" not in kept and "files" not in kept and "file" in kept:
        # Legacy single-file receipt (request, file, size, sha256): prove and recover only that one image.
        entries = [{"file": kept.get("file"), "size": kept.get("size"), "sha256": kept.get("sha256")}]
        thumb = kept.get("file")
    else:
        return None
    named = kept.get("request")
    if (not isinstance(named, str) or not named or (request is not ANY_REQUEST and named != request)
            or not isinstance(entries, list) or not 1 <= len(entries) <= 4):
        return None
    files, seen_names, checked = [], set(), []
    for entry in entries:
        if not isinstance(entry, dict):
            return None
        fname, size, sha = entry.get("file"), entry.get("size"), entry.get("sha256")
        if (not _valid_image_name(fname) or fname in seen_names or type(size) is not int
                or not 1 <= size <= MAX_IMAGE or not isinstance(sha, str) or len(sha) != 64
                or not all(c in "0123456789abcdef" for c in sha)):
            return None
        fpath = directory / fname
        seen = _regular(fpath)
        if not seen or seen.st_size != size:
            return None
        stamp = _identity(seen)
        opened = _opened(fpath, stamp)
        if opened is None:
            return None
        seen_names.add(fname)
        files.append(fname)
        checked.append((fpath, stamp, opened, sha))
    if not isinstance(thumb, str) or thumb not in seen_names:
        return None
    cache_id = f"images:{directory}"
    key = (request, _cache_key(receipt_opened), tuple((p.name, _cache_key(o)) for p, _s, o, _h in checked))
    hit = _SEEN.get(cache_id)
    if hit and hit[0] == key:
        return hit[1] or None
    for fpath, stamp, _opened_stat, sha in checked:
        ok = _hash_matches(fpath, stamp, sha)
        if ok is None:
            return None
        if not ok:
            _SEEN[cache_id] = (key, "")
            return None
    outcome = (named, files, thumb)
    _SEEN[cache_id] = (key, outcome)
    return outcome


def _lock(handle):
    if sys.platform == "win32":
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def take(directory, persisted, kind=""):
    """The claim of the asset whose results go in ``directory`` (an open file: closing it releases the claim), or
    ``FollowedElsewhere``. ``persisted``: the state the worker starts from; one that names a request is a resume.
    ``kind``: the asset's (``RESULT_FILES``)."""
    from .fal_video import RESUMABLE
    from .studio_state import read_json, request_of, stopped_in
    path = Path(owned_paths.require_writable(Path(directory) / CLAIM_FILE))
    handle = open(path, "a+b")
    try:
        try:
            _lock(handle)
        except OSError:
            raise FollowedElsewhere() from None
        request = request_of(persisted)
        if request:
            saved = read_json(Path(directory) / "job-state.json", {})
            saved = saved if isinstance(saved, dict) else {}
            if request_of(saved) == request and saved.get("status") and saved["status"] not in RESUMABLE:
                raise FollowedElsewhere(saved)
            if kind == "IMAGE":
                found = matches_images(Path(directory), request)
                if found:
                    _named, files, thumb = found
                    raise FollowedElsewhere(dict(saved, status="ready", progress=100, files=files,
                                                 thumbnail=thumb, error=""))
            else:
                result = RESULT_FILES.get(kind)
                if result and matches(Path(directory) / result, request, kind):
                    raise FollowedElsewhere(dict(saved, status="ready", progress=100, files=[result], error=""))
            stops = stopped_in(directory)
            if stops is None or request in stops:   # Unreadable: never follow a request that may have been stopped.
                raise FollowedElsewhere(stopped=stops is not None)
    except BaseException:
        handle.close()
        raise
    return handle
