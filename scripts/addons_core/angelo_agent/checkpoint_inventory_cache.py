# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The snapshot worker's lock-free probe re-reads only the snapshot records that changed.

After every capture the worker probes the whole history, without the profile
transaction, to decide whether retention or orphan cleanup has anything to do
(``snapshot_retention``, ``snapshot_maintenance``). Measuring a record reads
and validates its ``checkpoint.json``, lists its folder and fingerprints it
(``checkpoint_inventory._measure``). A record whose folder and files are the
same objects in the same state gives the same measurement, so this probe keeps
each measurement with the state it was taken from and measures again only when
that state differs (``checkpoint_policy.rst``, "Per-request cost and stored
history"):

* the state is the ``lstat`` of the record's folder (device, inode,
  modification and change time) and of every file in it (device, inode, size,
  mode, links, modification and change time), observed *before* the record is
  read, so a change during the read shows up as a difference next time;
* an entry is kept only when every one of those times is more than
  ``RACY_SECONDS`` older than the scan, so a later change can never share a
  timestamp with it (coarse file-system clocks included); the change time
  cannot be set back by a program, unlike the modification time (FAT and
  exFAT report the modification time as the change time, but on macOS
  snapshot storage there already fails closed on its AppleDouble ``._``
  files, and the profile lives on the system volume);
* checking an entry costs one ``lstat`` of the folder and one of each file; a
  file added, removed, replaced or written in place changes one of them.

The result is exactly what ``_measure`` returns for an unchanged record. Only
the worker's lock-free probes use it (``inventory(..., probe=True)``); every
scan under the transaction (restore plans, removal plans and reviews, worker
recovery, timeline validation) measures every record afresh. It runs on the
POSIX descriptor backend; elsewhere (Windows handles, the legacy path backend)
the probe measures every record, as before.
"""

from contextlib import contextmanager
import os
from pathlib import Path
import stat
import threading
import time

from . import change_clock, checkpoint_timeline
from .background_pauses import pause
from .checkpoint_filesystem import _private_child, _private_directory, list_names
from .checkpoint_policy import _identity

RACY_SECONDS = 2
_NS_PER_SEC = 1_000_000_000
_caches = {}
_dir_caches = {}
_generations = {}
_session_generations = {}
_global_generation = 0
_lock = threading.Lock()
_dir_probe = threading.local()
_stats = {"dir_hits": 0, "dir_misses": 0, "record_hits": 0, "record_misses": 0}


def _root_key(root):
    return str(Path(root).resolve())


@contextmanager
def directory_probe_mode(enabled=True):
    """Enable parent-directory O(1) unchanged-history caching for lock-free worker probes."""
    previous = getattr(_dir_probe, "enabled", False)
    _dir_probe.enabled = bool(enabled)
    try:
        yield
    finally:
        _dir_probe.enabled = previous


def _dir_probe_enabled():
    return bool(getattr(_dir_probe, "enabled", False))


def probe_stats():
    """Return a copy of probe cache hit/miss counters."""
    with _lock:
        return dict(_stats)


def reset_stats():
    """Reset probe cache counters (for tests/benchmarks)."""
    with _lock:
        for key in _stats:
            _stats[key] = 0


def _optional_file_sig(path):
    """Stat signature for a companion metadata file (regular file only; non-regular/unreadable disables shortcut)."""
    try:
        info = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return None
    except OSError:
        return False  # Unreadable: disable directory shortcut for this probe.
    if not stat.S_ISREG(info.st_mode):
        return False
    if RACY_SECONDS > 0 and not change_clock.settled(info):
        return False
    return _file_state(info)


def _profile_companion_sig(root):
    """Profile-level companion file signatures that change on capture, prune, or store ingestion."""
    from . import snapshot_store
    root = Path(root)
    timeline = _optional_file_sig(root / checkpoint_timeline.NAME)
    index = _optional_file_sig(root / snapshot_store.STORE_NAME / snapshot_store.INDEX_NAME)
    wal = _optional_file_sig(root / snapshot_store.STORE_NAME / (snapshot_store.INDEX_NAME + "-wal"))
    if timeline is False or index is False or wal is False:
        return None
    return (timeline, index, wal)


def _is_coarse_timestamp(mtime_ns, ctime_ns):
    """Heuristic for 1-second coarse filesystem clocks (both sub-second parts exactly zero)."""
    return (mtime_ns % _NS_PER_SEC == 0) and (ctime_ns % _NS_PER_SEC == 0)


def _times_settled(mtime_ns, ctime_ns, before_ns, now_ns):
    """Whether timestamps are older than RACY_SECONDS and past the coarse-clock cutoff."""
    if not (mtime_ns < before_ns and ctime_ns < before_ns):
        return False
    if _is_coarse_timestamp(mtime_ns, ctime_ns):
        coarse_cutoff = now_ns - max(RACY_SECONDS, 2) * _NS_PER_SEC
        if not (mtime_ns < coarse_cutoff and ctime_ns < coarse_cutoff):
            return False
    return True


def _dir_settled(folder_state, before_ns, now_ns, info=None):
    """Whether a directory's timestamps are safely settled (older than RACY_SECONDS and not coarse-racy)."""
    if info is not None and RACY_SECONDS > 0 and not change_clock.settled(info):
        return False
    return _times_settled(folder_state[2], folder_state[3], before_ns, now_ns)


def _companion_settled(companion_sig, before_ns, now_ns):
    if companion_sig is None:
        return False
    return all(_times_settled(sig[5], sig[6], before_ns, now_ns) for sig in companion_sig if sig is not None)


class _SessionDirEntry:
    __slots__ = ("dir_key", "nlink", "companion_sig", "entries", "records")

    def __init__(self, dir_key, nlink, companion_sig, entries, records):
        self.dir_key = dir_key
        self.nlink = nlink
        self.companion_sig = companion_sig
        self.entries = entries
        self.records = records


def _folder_state(info):
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns


def _file_state(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mode, info.st_nlink, info.st_mtime_ns, info.st_ctime_ns


class _Entry:
    __slots__ = ("folder", "files", "measured")

    def __init__(self, folder, files, measured):
        self.folder, self.files, self.measured = folder, files, measured

    def current(self, session_folder, identity):
        """Whether the record's folder and files are still exactly as measured (lstat only, nothing read)."""
        try:
            info = os.stat(identity, dir_fd=session_folder, follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode) or _folder_state(info) != self.folder:
                return False
            # The folder is the one measured (same inode, same entries), so its files are named through it.
            return all(_file_state(os.stat(identity + "/" + name, dir_fd=session_folder, follow_symlinks=False)) == state
                       for name, state in self.files)
        except OSError:
            return False


def _settled(folder, files, before_ns):
    times = [folder[2], folder[3]] + [value for _, state in files for value in state[5:7]]
    return all(value < before_ns for value in times)


def _measure_entry(measure, owner, session, identity, session_folder, before_ns):
    """Measure one record; returns ``(measurement, entry or None)``."""
    info = os.stat(identity, dir_fd=session_folder, follow_symlinks=False)
    with _private_child(session_folder, identity) as folder:
        files = tuple((name, _file_state(os.stat(name, dir_fd=folder, follow_symlinks=False)))
                      for name in sorted(list_names(folder)))
        measured = measure(owner, session, identity, folder)
    state = _folder_state(info)
    entry = _Entry(state, files, measured) if _settled(state, files, before_ns) else None
    return measured, entry


def scan(owner, records, issues, measure):
    """``checkpoint_inventory._scan`` for a lock-free probe, re-measuring only changed records.

    When called inside ``directory_probe_mode()`` (snapshot worker / maintenance probes),
    each settled session directory is additionally keyed by its parent directory
    ``(st_dev, st_ino, st_mtime_ns, st_ctime_ns, entry_count)`` plus profile timeline/store
    signatures so unchanged history probes drop from O(N) per-snapshot ``lstat`` calls to O(1),
    with exact per-snapshot fallback whenever changes or coarse/racy clocks are detected.

    ``measure`` is ``checkpoint_inventory._measure``. Returns False when this backend cannot probe this way
    (nothing was scanned: the caller scans every record).
    """
    key = _root_key(owner.root)
    now_ns = time.time_ns()
    before_ns = now_ns - RACY_SECONDS * _NS_PER_SEC
    use_dir_cache = _dir_probe_enabled()
    companion_sig = _profile_companion_sig(owner.root) if use_dir_cache else None
    companion_ok = use_dir_cache and _companion_settled(companion_sig, before_ns, now_ns)
    with _lock:
        start_global_gen = _global_generation
        start_root_gen = _generations.get(key, 0)
        start_session_gens = dict(_session_generations.get(key, {}))
        cache = _caches.get(key, {})
        dir_cache = _dir_caches.get(key, {}) if use_dir_cache else {}
    fresh = {}
    fresh_dirs = {}
    dir_hits = dir_misses = rec_hits = rec_misses = 0
    try:
        with _private_directory(owner.root / "checkpoints") as base:
            if type(base) is not int:
                return False
            for session in sorted(list_names(base)):
                try:
                    _identity(session)
                    if companion_ok:
                        cached_dir = dir_cache.get(session)
                        if cached_dir is not None and cached_dir.companion_sig == companion_sig:
                            sinfo = os.stat(session, dir_fd=base, follow_symlinks=False)
                            sstate = _folder_state(sinfo)
                            if (stat.S_ISDIR(sinfo.st_mode) and sinfo.st_nlink >= 2
                                    and sinfo.st_nlink == cached_dir.nlink
                                    and sstate == cached_dir.dir_key[:4]
                                    and _dir_settled(sstate, before_ns, now_ns, sinfo)):
                                for item in cached_dir.records:
                                    records.append(dict(item))
                                fresh.update(cached_dir.entries)
                                fresh_dirs[session] = cached_dir
                                dir_hits += 1
                                continue
                    with _private_child(base, session) as session_folder:
                        session_info = os.fstat(session_folder) if use_dir_cache else None
                        raw_names = list_names(session_folder)
                        entry_count = len(raw_names)
                        session_state = _folder_state(session_info) if session_info is not None else None
                        dir_key = (*session_state, entry_count) if session_state is not None else None
                        if (companion_ok and dir_key is not None
                                and _dir_settled(session_state, before_ns, now_ns, session_info)):
                            cached_dir = dir_cache.get(session)
                            if (cached_dir is not None and cached_dir.dir_key == dir_key
                                    and cached_dir.companion_sig == companion_sig):
                                for item in cached_dir.records:
                                    records.append(dict(item))
                                fresh.update(cached_dir.entries)
                                fresh_dirs[session] = cached_dir
                                dir_hits += 1
                                continue
                        if use_dir_cache:
                            dir_misses += 1
                        session_entries = {}
                        session_records = []
                        session_all_settled = True
                        session_issue_count = len(issues)
                        for identity in sorted(raw_names):
                            if identity == "recoveries":
                                continue
                            pause()
                            try:
                                entry = cache.get((session, identity))  # Its name was validated when measured.
                                if entry is None:
                                    _identity(identity)
                                elif entry.current(session_folder, identity):
                                    records.append(dict(entry.measured))
                                    fresh[session, identity] = entry
                                    session_entries[session, identity] = entry
                                    session_records.append(entry.measured)
                                    rec_hits += 1
                                    continue
                                rec_misses += 1
                                measured, entry = _measure_entry(measure, owner, session, identity, session_folder,
                                                                 before_ns)
                                records.append(dict(measured))
                                if entry is not None:
                                    fresh[session, identity] = entry
                                    session_entries[session, identity] = entry
                                    session_records.append(entry.measured)
                                else:
                                    session_all_settled = False
                            except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
                                session_all_settled = False
                                issues.append({"session_id": session, "id": identity, "error": str(error)})
                        if (companion_ok and dir_key is not None and session_all_settled
                                and len(issues) == session_issue_count
                                and _dir_settled(session_state, before_ns, now_ns, session_info)):
                            fresh_dirs[session] = _SessionDirEntry(
                                dir_key, session_info.st_nlink, companion_sig,
                                session_entries, tuple(session_records))
                except (OSError, ValueError, TypeError, RecursionError) as error:
                    issues.append({"session_id": session, "error": str(error)})
    except FileNotFoundError:
        pass
    with _lock:
        if _global_generation == start_global_gen and _generations.get(key, 0) == start_root_gen:
            _caches[key] = fresh
            if use_dir_cache:
                cur_sess = _session_generations.get(key, {})
                published_dirs = {
                    sess: entry for sess, entry in fresh_dirs.items()
                    if cur_sess.get(sess, 0) == start_session_gens.get(sess, 0)
                }
                _dir_caches[key] = published_dirs
        _stats["dir_hits"] += dir_hits
        _stats["dir_misses"] += dir_misses
        _stats["record_hits"] += rec_hits
        _stats["record_misses"] += rec_misses
    return True


def invalidate_directory(root, session_id=None):
    """Invalidate cached parent-directory probe state for ``root`` (or one ``session_id``)."""
    key = _root_key(root)
    with _lock:
        if session_id is None:
            _dir_caches.pop(key, None)
            _generations[key] = _generations.get(key, 0) + 1
            _session_generations.pop(key, None)
        else:
            cached = _dir_caches.get(key)
            if cached is not None:
                cached.pop(session_id, None)
            sess_gens = _session_generations.setdefault(key, {})
            sess_gens[session_id] = sess_gens.get(session_id, 0) + 1


def forget(root=None):
    """Drop the kept measurements (all, or one profile's)."""
    global _global_generation
    with _lock:
        if root is None:
            _caches.clear()
            _dir_caches.clear()
            _generations.clear()
            _session_generations.clear()
            _global_generation += 1
        else:
            key = _root_key(root)
            _caches.pop(key, None)
            _dir_caches.pop(key, None)
            _generations[key] = _generations.get(key, 0) + 1
            _session_generations.pop(key, None)
