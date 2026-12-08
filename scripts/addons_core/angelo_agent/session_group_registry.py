# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every group-commit queue of this process, by its chat file (``session_group_commit``): flushes and a move's wait.

Each queue registers here (``register``) and leaves by its finalizer. Scans hold every queue they read strongly until
the caller lets the list go, so no queue's last reference drops under the registry's lock, and a finalizer that meets
that lock held (a collection an allocation under it started) defers its prune to the next sweep instead of waiting
for a lock that is not re-entrant. Standard library only; no bpy.
"""

import atexit
import threading
import time
import weakref

from .state_path_keys import path_key as _path_key, under

FLUSH_TIMEOUT_S = 10.0
ATEXIT_TIMEOUT_S = 2.0
_by_path = {}
_by_path_lock = threading.Lock()


def register(queue, key):
    """``queue`` (a ``GroupCommitWriter``) writes the chat file keyed ``key`` (``path_key``) until it is gone."""
    with _by_path_lock:
        _sweep_locked()
        bucket = _by_path.get(key)
        if bucket is None:
            bucket = weakref.WeakSet()
            _by_path[key] = bucket
        bucket.add(queue)
    weakref.finalize(queue, _prune_bucket, key)


_stale = set()   # Keys a queue's finalizer could not prune at once (``_prune_bucket``); swept under the lock.


def _prune_bucket(key):
    """A queue's finalizer. It can run while this thread holds ``_by_path_lock`` (a reference dropped there, or a
    garbage collection an allocation there started), and that lock is not re-entrant: never wait for it, leave
    the key for the next sweep instead (an empty bucket in the meantime is harmless)."""
    if not _by_path_lock.acquire(blocking=False):
        _stale.add(key)
        return
    try:
        _prune_locked(key)
    finally:
        _by_path_lock.release()


def _prune_locked(key):
    bucket = _by_path.get(key)
    # Live members, not ``len``: a member whose finalizer runs first is still counted until the set's own callback.
    if bucket is not None and next(iter(bucket), None) is None:
        _by_path.pop(key, None)


def _sweep_locked():
    """Under ``_by_path_lock``: prune the keys finalizers left (``_prune_bucket``)."""
    while _stale:
        _prune_locked(_stale.pop())


def flush_path(path, timeout=FLUSH_TIMEOUT_S):
    """Ensure any pending background group-commit writes for ``path`` are synced on disk."""
    key = _path_key(path)
    with _by_path_lock:
        _sweep_locked()
        bucket = _by_path.get(key)
        writers = list(bucket) if bucket is not None else ()
        if bucket is not None and not writers:
            _by_path.pop(key, None)
    for writer in writers:
        writer.wait_idle(timeout=timeout)


def _registered(timeout=-1):
    """``[(key, queue)]`` of every live queue, each held strongly until the caller lets the list go, so no queue's
    last reference is dropped while the registry's lock is held (its finalizer would then defer its prune,
    ``_prune_bucket``); None when the lock was not had within ``timeout`` seconds (-1: wait)."""
    if not _by_path_lock.acquire(True, timeout):
        return None
    try:
        _sweep_locked()
        return [(key, writer) for key, bucket in list(_by_path.items()) for writer in list(bucket)]
    finally:
        _by_path_lock.release()


def flush_session(session_id, timeout=FLUSH_TIMEOUT_S):
    """Drain any pending background group-commit writers for ``session_id`` (ownership hand-off)."""
    writers = [writer for _key, writer in _registered() if writer._session_id == session_id]
    for writer in writers:
        writer.wait_idle(timeout=timeout)


def settle_under(root_keys, deadline):
    """Wait until ``deadline`` (``time.monotonic``) for no journal under any of ``root_keys`` (``_path_key``s, resolved
    once by the caller) to have a record queued or a batch being written (each batch's file is closed when it is done,
    and a dropped store's lease share handed to the closer, which ``session_lease.moving`` then waits for), never
    writing here (the worker writes, in order); the paths still busy then. Before a folder moves."""
    registered = _registered(max(0.001, deadline - time.monotonic()))
    if registered is None:
        return ["the chat registry (busy)"]
    writers = [writer for key, writer in registered if any(under(key, root) for root in root_keys)]
    return [writer.path for writer in writers if not writer.wait_settled(max(0.0, deadline - time.monotonic()))]


def flush_all(timeout=ATEXIT_TIMEOUT_S):
    """Flush every active background group-commit writer with bounded timeout (shutdown / tests)."""
    deadline = time.monotonic() + timeout
    with _by_path_lock:
        _sweep_locked()
        dead_keys = [k for k, bucket in _by_path.items() if len(bucket) == 0]
        for key in dead_keys:
            _by_path.pop(key, None)
        writers = [writer for bucket in _by_path.values() for writer in bucket]
    for writer in writers:
        remaining = max(0.05, deadline - time.monotonic())
        writer.wait_idle(timeout=remaining)


atexit.register(flush_all)
