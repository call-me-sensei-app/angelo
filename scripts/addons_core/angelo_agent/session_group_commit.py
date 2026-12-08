# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ordered background group-commit writer for non-barrier conversation journal appends.

One lightweight shared daemon thread drains non-barrier append queues in strict
per-path FIFO order, coalescing rapid appends into bounded ``open`` + ``flock`` +
``write`` + ``fsync`` + ``fstat`` + ``close`` batches (fair round-robin across chats)
while guaranteeing synchronous ``flush()`` before barrier saves, rewrites, compaction,
close, restore, ownership hand-off, or in-process reads. Lock ordering is strictly
one-way (``JournalWriter.lock`` -> ``GroupCommitWriter._lock``); the worker thread
never acquires ``JournalWriter.lock``.

Neither the queue nor its worker keeps an idle journal writer alive: the owner check is held weakly, and strongly
(``_pin``) only while the queue holds or writes records, and the worker drops each queue once its batch is done. A
writer's chat lease is released when the writer is gone (``session_lease``, a ``weakref.finalize``), and on Windows
that lease's open handle refuses a rename of any folder it is in. Held across a cycle or a worker's last local, a
dropped chat's lease stayed open, so carrying an earlier version's state folder over failed with "Access is denied"
(R0 VM CI, Windows, 2.3.0: version_carry_over, version_return, state_migration, user_folder_migration). A writer
with queued records stays alive until they are written, under its lease.
"""

import collections
import json
import os
import threading
import time
import weakref

from . import session_group_registry as registry
from .session_group_registry import (  # noqa: F401  (callers import them from here)
    ATEXIT_TIMEOUT_S, FLUSH_TIMEOUT_S, flush_all, flush_path, flush_session, settle_under)
from .state_path_keys import path_key as _path_key, plain, under  # noqa: F401  (moves use them here)

MAX_BATCH_RECORDS = 64
MAX_BATCH_BYTES = 1 << 20
_POLL_S = 0.05
_BARRIER_PHASES = frozenset({"queued", "staging", "execution_started", "commit_started"})

_dispatch_lock = threading.Lock()
_dispatch_cond = threading.Condition(_dispatch_lock)
_ready = collections.deque()
_ready_set = set()
_thread = None


def _detached(error):
    """``error`` without the frames it was raised through (its chain too), kept for a later save to raise: a frame
    of a batch holds the writer, and with it the chat's lease, alive. Its type, text and attributes
    (``journal_left``) stay."""
    try:
        _clear_frames(error)
    except BaseException:   # noqa: BLE001 - itself out of memory: the error is kept as it is, its type and text.
        pass
    return error


def _clear_frames(error):
    seen, pending = set(), [error]
    while pending:
        link = pending.pop()
        if link is None or id(link) in seen:
            continue
        seen.add(id(link))
        link.__traceback__ = None
        pending += [link.__cause__, link.__context__]   # Both: a cause and a different context each keep frames.


def _session_id_for_path(path):
    parent, name = os.path.split(os.path.abspath(os.fspath(path)))
    if os.path.basename(parent) == "sessions" and name.endswith(".json"):
        return name[:-5]
    return None


def _worker_alive():
    with _dispatch_lock:
        return _thread is not None and _thread.is_alive()


def _ensure_thread():
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    worker = threading.Thread(target=_worker_loop, name="AngeloJournalGroupCommit", daemon=True)
    worker.start()
    _thread = worker


def _schedule(writer):
    with _dispatch_cond:
        _ensure_thread()
        if writer not in _ready_set:
            _ready_set.add(writer)
            _ready.append(writer)
        _dispatch_cond.notify()


def _worker_loop():
    global _thread
    try:
        while True:
            with _dispatch_cond:
                while not _ready:
                    _dispatch_cond.wait(1.0)
                writer = _ready.popleft()
                _ready_set.discard(writer)
            more = False
            try:
                more = bool(writer._drain_one_batch())
            except BaseException as exc:
                writer._fail_terminal(exc)
            if more:
                with _dispatch_cond:
                    if writer not in _ready_set:
                        _ready_set.add(writer)
                        _ready.append(writer)
            writer = None   # Waiting for the next batch holds no queue (and so no journal writer) alive.
    finally:
        with _dispatch_cond:
            if _thread is threading.current_thread():
                _thread = None
            stranded = list(_ready)
            _ready.clear()
            _ready_set.clear()
        for writer in stranded:
            writer._wake_waiters()


def _weak(check):
    """A callable giving ``check`` back, holding a bound method's object weakly (a journal writer passes its own)."""
    if check is None:
        return lambda: None
    if getattr(check, "__self__", None) is not None and hasattr(check, "__func__"):
        return weakref.WeakMethod(check)
    return lambda: check


def tail_has_mutation_uncertainty(raw_lines):
    """True when any line after a malformed/non-UTF-8 record carries a ledger or barrier-phase update."""
    for raw_line in raw_lines:
        if not raw_line:
            continue
        try:
            text = raw_line.decode("utf-8") if isinstance(raw_line, (bytes, bytearray)) else raw_line
            parsed = json.loads(text)
        except (UnicodeDecodeError, ValueError):
            continue
        if type(parsed) is not dict:
            continue
        if "ledger" in parsed:
            return True
        results = parsed.get("results")
        if type(results) is not dict:
            continue
        whole = results.get("all")
        if type(whole) is dict and any(type(v) is dict and v.get("phase") in _BARRIER_PHASES for v in whole.values()):
            return True
        entries = results.get("set")
        if type(entries) is list and any(
            type(pair) is list and len(pair) == 2 and type(pair[1]) is dict and pair[1].get("phase") in _BARRIER_PHASES
            for pair in entries
        ):
            return True
    return False


class GroupCommitWriter:
    """Ordered background group-commit queue for non-barrier appends to one journal file."""

    def __init__(self, path, *, check_owner=None):
        self.path = path
        self._path_key = _path_key(path)
        self._session_id = _session_id_for_path(path)
        self._check_owner = _weak(check_owner)   # Called to get the check; None when the owner is gone.
        self._pin = None   # The check itself while records are queued or written (``_take_pin``).
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._queue = collections.deque()
        self._in_flight = False
        self._releasing = 0   # Pins being let go outside ``_cond`` (``_take_pin``): not idle until they are.
        self._disk_identity = None
        self._completed = []
        self._error = None
        self._queued_seq = 0
        self._durable_seq = 0
        self.batches_committed = 0
        self.records_committed = 0
        registry.register(self, self._path_key)

    @property
    def queued_seq(self):
        with self._cond:
            return self._queued_seq

    @property
    def durable_seq(self):
        with self._cond:
            return self._durable_seq

    def reset_identity(self, identity):
        """Sync the starting on-disk identity (caller ensures no pending work)."""
        with self._cond:
            self._disk_identity = identity
            self._error = None
            self._completed.clear()

    def _take_pin(self):
        """Under ``_cond``: with nothing queued or being written, the pin, no longer held here, counted as being
        let go (the queue is not idle until ``_released``). The caller lets it go after leaving ``_cond``: a dropped
        store's writer, and with it its lease, may go with it, and a lease's release closes a file, never under this
        queue's lock."""
        if self._queue or self._in_flight or self._pin is None:
            return None
        pin, self._pin = self._pin, None
        self._releasing += 1
        return pin

    def _released(self):
        """Not under ``_cond``: a pin ``_take_pin`` gave was let go; the queue may now be idle."""
        with self._cond:
            self._releasing -= 1
            self._cond.notify_all()

    def _idle(self):
        """Under ``_cond``: nothing queued, being written or being let go."""
        return not self._queue and not self._in_flight and not self._releasing

    def enqueue(self, disk_identity, record, keep=None):
        """Queue one NDJSON record line for ordered background group commit (failure-atomic). ``keep``: what the
        owner check needs alive until the records are written (the store whose check it is)."""
        released = error = None
        with self._cond:
            if self._error is not None:
                error, self._error = self._error, None
                self._queue.clear()
                released = self._take_pin()
            else:
                # Built before anything is published: if this fails, the queue is as it was. ``keep`` defaults to
                # what the check's writer says (``GuardedWriter._keep_alive``: its store).
                pin = None
                if self._pin is None:
                    check = self._check_owner()
                    keeper = getattr(getattr(check, "__self__", None), "_keep_alive", None)
                    pin = (check, keep if keep is not None or keeper is None else keeper())
                prev_identity = self._disk_identity
                seq = self._queued_seq + 1
                entry = (seq, record)
                self._queue.append(entry)
                self._queued_seq = seq
                if self._disk_identity is None:
                    self._disk_identity = disk_identity
                if self._pin is None:
                    self._pin = pin
                pin = None
        if error is not None:
            if released is not None:
                released = None   # Outside _cond (``_take_pin``).
                self._released()
            raise error
        try:
            _schedule(self)
        except BaseException:
            with self._cond:
                try:
                    self._queue.remove(entry)
                except ValueError:
                    pass
                if not self._queue and not self._in_flight:
                    self._disk_identity = prev_identity
                    self._cond.notify_all()
                released = self._take_pin()
            if released is not None:
                released = None   # Outside _cond (``_take_pin``).
                self._released()
            raise
        return seq

    def _wake_waiters(self):
        with self._cond:
            self._cond.notify_all()

    def _fail_terminal(self, exc):
        with self._cond:
            self._queue.clear()
            if self._error is None:
                self._error = _detached(exc)
            self._disk_identity = None
            released = self._take_pin()   # Never another drainer's _in_flight: this one's pin only.
            self._cond.notify_all()
        if released is not None:
            released = None   # Outside _cond (``_take_pin``).
            self._released()

    def _drain_one_batch(self):
        """Write and fsync at most one bounded batch (fair across writers); return True if more queued."""
        batch_records = []
        batch_max_seq = 0
        released = None
        with self._cond:
            if self._in_flight:
                return False   # Another drainer writes this queue's batch now: one drainer at a time, in order.
            idle = not self._queue or self._error is not None
            if idle:
                released = self._take_pin()
            else:   # Claimed under the same hold of the lock that saw no other drainer.
                total_bytes = 0
                while self._queue and len(batch_records) < MAX_BATCH_RECORDS:
                    seq, rec = self._queue[0]
                    if batch_records and total_bytes + len(rec) > MAX_BATCH_BYTES:
                        break
                    self._queue.popleft()
                    batch_records.append(rec)
                    batch_max_seq = seq
                    total_bytes += len(rec)
                identity = self._disk_identity
                self._in_flight = True
                check_owner = self._pin[0] if self._pin is not None else None
        if idle:
            if released is not None:
                released = None   # Outside _cond (``_take_pin``).
                self._released()
            return False
        written = None
        error = None
        try:
            if check_owner is not None:
                check_owner()
            from . import session_journal
            payload = b"".join(batch_records)
            written = session_journal.append(self.path, identity, payload)
        except BaseException as exc:
            error = _detached(exc)
        finally:
            check_owner = None   # The pin is then the writer's last holder here.
        released = None
        try:
            with self._cond:
                try:
                    if error is not None:
                        raise error
                    if written is not None:
                        self._disk_identity = written
                        self._completed.append(written)
                        self._durable_seq = batch_max_seq
                        self.batches_committed += 1
                        self.records_committed += len(batch_records)
                except BaseException as exc:   # The write's error, or one publishing its result (MemoryError).
                    self._queue.clear()
                    if self._error is None:
                        self._error = _detached(exc)
                    self._disk_identity = None
        finally:
            # One transition under the lock, whatever happened above: the claim is released and, with nothing
            # queued, the pin taken and counted (``_take_pin``) until it is let go outside the lock: a dropped
            # store's writer goes there (its lease to the closer, ``session_lease``).
            with self._cond:
                self._in_flight = False
                released = self._take_pin()
                has_more = bool(self._queue) and self._error is None
                self._cond.notify_all()
            if released is not None:
                released = None
                self._released()
        return has_more

    def has_pending(self):
        with self._cond:
            return bool(not self._idle() or self._completed or self._error is not None)

    def _wait_or_sync_drain(self, timeout):
        deadline = time.monotonic() + timeout
        while True:
            drain_here = False
            with self._cond:
                if self._idle():
                    return True
                if not self._in_flight and self._queue and not _worker_alive():
                    drain_here = True
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0.0:
                        if not self._in_flight and self._queue:
                            drain_here = True
                        else:
                            return False
                    else:
                        self._cond.wait(min(_POLL_S, remaining))
            if drain_here:
                while self._drain_one_batch():
                    pass

    def wait_settled(self, timeout):
        """Wait, never writing here, until nothing is queued, being written or let go; False at the deadline (the
        queue's lock is waited for under the same deadline)."""
        # Polled with timed acquisitions only: ``Condition.wait`` takes its lock back with no deadline.
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not self._lock.acquire(True, left):
                return False
            try:
                idle = self._idle()
            finally:
                self._lock.release()
            if idle:
                return True
            time.sleep(min(_POLL_S / 10, max(0.0, deadline - time.monotonic())))

    def wait_idle(self, timeout=FLUSH_TIMEOUT_S):
        """Wait until queued/in-flight batches finish (synchronous fallback if worker died)."""
        return self._wait_or_sync_drain(timeout)

    def drain_completed(self):
        """Pop completed ``Appended`` batch results and any pending error without blocking."""
        with self._cond:
            completed = list(self._completed)
            self._completed.clear()
            error = self._error
            if error is not None:
                self._error = None
            return completed, error

    def flush(self, timeout=FLUSH_TIMEOUT_S):
        """Synchronously wait for queued appends to write and fsync; returns ``(completed, error)``."""
        settled = self._wait_or_sync_drain(timeout)
        with self._cond:
            completed = list(self._completed)
            self._completed.clear()
            error, self._error = self._error, None
            if not settled and error is None:
                error = TimeoutError("Timed out waiting for background conversation journal commit")
            return completed, error
