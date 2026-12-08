# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One background thread per snapshot profile: ingestion and maintenance.

The thread never imports or touches ``bpy``; it only works on private profile
files. Blender's main thread submits tasks and drains ``events`` from its UI
pump (snapshot_service.py). Every task failure becomes an event; nothing is
allowed to escape the thread, and a failed ingestion leaves the full copy as
the authoritative snapshot.

Tasks:

* ``recover``: at start-up, queue every READY full copy for ingestion oldest first,
  then schedule leftover full-copy verification behind pending ingestion; transient
  profile contention keeps one deferred startup scan eligible until it succeeds.
* ``leftovers``: remove verified leftover full copies of adopted snapshots.
* ``ingest``: snapshot_ingest.ingest_snapshot for one capture.
* ``maintain``: automatic retention with fresh protection refs (latest request kept;
  byte-only removals wait for queued full copies and replan once they finish), then
  store cleanup.
* ``cleanup``: cleanup-only follow-up after busy contention without re-running retention.
"""

import collections
import queue
import threading
import time
from pathlib import Path

from . import background_pauses, checkpoint_inventory_cache, checkpoint_pack_pending, main_wake, owned_paths, thread_start
from .checkpoints import CheckpointStore
from .checkpoint_policy import CheckpointPolicyStore, clean_policy
from .checkpoint_transactions import ProfileBusy
from .snapshot_git import committed_project_times, find_git
from .snapshot_ingest import IngestCancelled, ingest_snapshot, pending_snapshots, remove_leftover_copies
from .snapshot_maintenance import clean_store, profile_checkpoints
from .checkpoint_scene_map import drop_orphans as drop_orphan_scene_maps
from .snapshot_retention import enforce_retention
from .snapshot_store import SnapshotStore, StoreBusy

BUSY_RETRIES = 3
BUSY_RETRY_DELAY = 2.0
RECOVERY_DEFER_DELAY = 15.0
CLEANUP_DEFER_DELAY = 2.0
CLEANUP_MAX_DEFER_DELAY = 30.0


class SnapshotWorker:
    def __init__(self, root, *, compress=True, git=None, main_thread_refresh=False):
        self.root, self.compress, self.git = Path(root), compress, git
        self._main_thread_refresh = bool(main_thread_refresh)
        self.events = queue.Queue()
        self._tasks, self._startup_tasks = collections.deque(), collections.deque()
        self._queued_kinds, self._slots = set(), {}
        self._deferred_notify, self._pending_ingests, self._git_cache = {}, {}, {}
        self._condition = threading.Condition()
        self._thread, self._stopping, self._maintenance_gen = None, False, 0
        self._reset_state_locked()

    def _reset_state_locked(self):
        for collection in (self._tasks, self._startup_tasks, self._queued_kinds,
                           self._slots, self._deferred_notify, self._pending_ingests):
            collection.clear()
        self._maintaining, self._deferred_replan = False, None
        self._recovery_deferred, self._recovery_retry_at = False, None
        self._leftovers_task = self._leftovers_retry_at = None
        self._leftovers_pending = self._leftovers_deferred = False
        self._cleanup_deferred, self._cleanup_attempts, self._cleanup_retry_at = False, 0, None

    # -- control (any thread) ---------------------------------------------
    def start(self):
        with self._condition:
            if self._thread is None:
                self._stopping = False
                self._thread = threading.Thread(target=self._run, name="angelo-snapshot-worker", daemon=True)
                thread_start.start(self._thread, self._unstarted)   # Raises; a later ``start`` tries again.

    def _unstarted(self):
        self._thread = None   # Under ``_condition`` (``start`` holds it).

    def stop(self, timeout=5.0):
        """Ask the thread to stop at a safe boundary; uncommitted data is discarded."""
        with self._condition:
            self._stopping = True
            self._reset_state_locked()
            self._condition.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    def stopping(self):
        return self._stopping

    def _submit_locked(self, task, *, replace_kind=None, startup=False, front=False):
        target = self._startup_tasks if startup else self._tasks
        if replace_kind:
            slot = self._slots.get(replace_kind)
            if slot is not None:
                slot[:] = task
                self._condition.notify_all()
                return
            slot = list(task)
            self._slots[replace_kind] = slot
            self._queued_kinds.add(replace_kind)
            task = slot
        if task[0] == "ingest":
            ref = f"{task[2]}/{task[3]}"
            self._pending_ingests[ref] = self._pending_ingests.get(ref, 0) + 1
        (target.appendleft if front else target.append)(task)
        self._condition.notify_all()

    def _pop_from_locked(self, target):
        task = target.popleft()
        kind = task[0]
        if kind in self._queued_kinds:
            self._queued_kinds.discard(kind)
            self._slots.pop(kind, None)
        if kind == "maintain":
            self._maintaining = True
        return tuple(task)

    def _defer_recovery_locked(self):
        self._recovery_deferred = True
        self._recovery_retry_at = time.monotonic() + RECOVERY_DEFER_DELAY
        if self._leftovers_task is not None or self._leftovers_deferred:
            self._leftovers_task = self._leftovers_retry_at = None
            self._leftovers_deferred, self._leftovers_pending = False, True
        self._condition.notify_all()

    def _defer_cleanup_locked(self, attempts):
        delay = (BUSY_RETRY_DELAY if attempts < BUSY_RETRIES
                 else min(CLEANUP_MAX_DEFER_DELAY, CLEANUP_DEFER_DELAY * (2 ** min(attempts - BUSY_RETRIES, 4))))
        self._cleanup_deferred, self._cleanup_attempts, self._cleanup_retry_at = True, attempts + 1, time.monotonic() + delay
        self._condition.notify_all()

    def _wake_deferred_recovery_locked(self):
        if self._recovery_deferred and not self._stopping:
            self._recovery_deferred, self._recovery_retry_at = False, None
            if "recover" not in self._queued_kinds:
                self._submit_locked(("recover", BUSY_RETRIES), replace_kind="recover", startup=True)

    def submit_recovery(self):
        with self._condition:
            self._recovery_deferred, self._recovery_retry_at = False, None
            self._submit_locked(("recover", 0), replace_kind="recover", startup=True)

    def submit_ingest(self, session_id, identity, notify=None):
        with self._condition:
            self._submit_locked(("ingest", 0, session_id, identity, notify))
            self._wake_deferred_recovery_locked()

    def submit_maintenance(self, policy, protected_refs, watermark, notify=None, paused=False, *,
                           _attempts=0, _from_generation=None, _from_store=False, _wake_recovery=True):
        """``policy`` is the loaded human policy; ``paused`` when it was unreadable."""
        with self._condition:
            if _from_generation is not None and _from_generation != self._maintenance_gen:
                return False
            self._maintenance_gen += 1
            task = ("maintain", _attempts, policy, tuple(protected_refs), watermark, notify, paused,
                    self._maintenance_gen, bool(_from_store))
            self._submit_locked(task, replace_kind="maintain", front=self._maintaining)
            if _from_generation is None and _wake_recovery:
                self._wake_deferred_recovery_locked()
            return True

    def _pending_ingest_refs(self):
        with self._condition:
            return frozenset(self._pending_ingests)

    def _trigger_replan_locked(self, spec, *, emitted_ingest=False):
        if self._main_thread_refresh:
            return None if emitted_ingest else ("replan_maintenance", spec[3])
        if "maintain" not in self._queued_kinds:
            self._maintenance_gen += 1
            policy, refs, watermark, notify, paused, from_store = spec
            self._submit_locked(("maintain", 0, policy, refs, watermark, notify, paused,
                                 self._maintenance_gen, from_store), replace_kind="maintain")
        return None

    def _finish_ingest_locked(self, session_id, identity, *, emitted_ingest=False):
        ref = f"{session_id}/{identity}"
        count = self._pending_ingests.get(ref, 0)
        if count > 1:
            self._pending_ingests[ref] = count - 1
            return None
        self._pending_ingests.pop(ref, None)
        if self._stopping or self._deferred_replan is None:
            return None
        waiting, spec = self._deferred_replan
        waiting.discard(ref)
        if waiting:
            return None
        self._deferred_replan = None
        return self._trigger_replan_locked(spec, emitted_ingest=emitted_ingest)

    def pending(self):
        with self._condition:
            return len(self._startup_tasks) + len(self._tasks) + (1 if self._leftovers_task is not None else 0)

    def _next_deferred_locked(self, now):
        """Return ``(ready_task, wait_seconds)`` for deferred recovery, cleanup and leftovers."""
        candidates = []
        if self._recovery_deferred and self._recovery_retry_at <= now:
            self._recovery_deferred, self._recovery_retry_at = False, None
            return ("recover", BUSY_RETRIES), 0.0
        if self._recovery_deferred:
            candidates.append(self._recovery_retry_at - now)
        if self._cleanup_deferred and self._cleanup_retry_at <= now:
            attempts, self._cleanup_deferred, self._cleanup_retry_at = self._cleanup_attempts, False, None
            return ("cleanup", attempts), 0.0
        if self._cleanup_deferred:
            candidates.append(self._cleanup_retry_at - now)
        if self._leftovers_deferred and not self._recovery_deferred and self._leftovers_retry_at <= now:
            self._leftovers_deferred, self._leftovers_retry_at = False, None
            return ("leftovers", BUSY_RETRIES), 0.0
        if self._leftovers_deferred and not self._recovery_deferred:
            candidates.append(self._leftovers_retry_at - now)
        return None, (min(1.0, min(candidates)) if candidates else 1.0)

    # -- execution -----------------------------------------------------------
    def _next_ready_task_locked(self):
        """Drain the finite startup batch (recover/ingest + leftovers) ahead of maintain, then FIFO."""
        if self._startup_tasks:
            return self._pop_from_locked(self._startup_tasks)
        if self._leftovers_task is not None and not self._recovery_deferred:
            if not self._tasks or self._tasks[0][0] == "maintain":
                task, self._leftovers_task = self._leftovers_task, None
                return task
        return self._pop_from_locked(self._tasks) if self._tasks else None

    def run_pending(self):
        """Process queued tasks on the calling thread (host tests, shutdown)."""
        while True:
            with self._condition:
                if self._stopping:
                    return
                task = self._next_ready_task_locked()
                if task is None:
                    if not (self._cleanup_deferred and self._cleanup_attempts <= BUSY_RETRIES):
                        return
                    remaining = self._cleanup_retry_at - time.monotonic()
                    if remaining > 0:
                        self._condition.wait(remaining)
                        continue
                    task = ("cleanup", self._cleanup_attempts)
                    self._cleanup_deferred, self._cleanup_retry_at = False, None
            self._execute(task)

    def _run(self):
        background_pauses.enable()  # This thread's whole-history passes let Blender's main thread in.
        while True:
            with self._condition:
                while not self._stopping:
                    task = self._next_ready_task_locked()
                    if task is not None:
                        break
                    task, wait_s = self._next_deferred_locked(time.monotonic())
                    if task is not None:
                        break
                    self._condition.wait(wait_s)
                else:
                    return
            self._execute(task)

    def _emit(self, kind, **data):
        self.events.put(dict(data, kind=kind))
        main_wake.wake()

    def _maintenance_superseded(self, gen):
        if gen is None:
            return False
        with self._condition:
            return gen != self._maintenance_gen

    def _wait_retry_delay(self, *, stop_if=None):
        deadline = time.monotonic() + BUSY_RETRY_DELAY
        with self._condition:
            while not self._stopping and not (stop_if and stop_if()):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return True
                self._condition.wait(remaining)
            return False

    def _execute(self, task):
        kind, ingest_done = task[0], False
        try:
            if kind == "recover":
                self._recover()
            elif kind == "leftovers":
                self._leftovers()
            elif kind == "cleanup":
                self._cleanup(task[1])
            elif kind == "ingest":
                ingest_done = self._ingest(*task[2:5])
            elif kind == "maintain":
                self._maintain(*task[2:])
        except IngestCancelled:
            return
        except (StoreBusy, ProfileBusy) as error:
            self._handle_busy(task, error)
        except Exception as error:  # Never let a worker failure reach Blender's log as a traceback.
            self._emit("failed", task=kind, error=str(error) or type(error).__name__, notify=self._notify(task))
        finally:
            replan = None
            if kind == "maintain":
                with self._condition:
                    self._maintaining = False
            elif kind == "ingest" and not ingest_done:
                ref = f"{task[2]}/{task[3]}"
                with self._condition:
                    clear_marker = not self._stopping and self._pending_ingests.get(ref, 0) <= 1
                if clear_marker:
                    checkpoint_pack_pending.clear(self.root, task[2], task[3], ignore_errors=True)
                with self._condition:
                    replan = self._finish_ingest_locked(task[2], task[3])
            if replan is not None:
                self._emit(replan[0], notify=replan[1])

    def _retry_or_defer(self, attempts, retry_locked, defer_locked):
        if attempts < BUSY_RETRIES and not self._stopping:
            if self._wait_retry_delay():
                with self._condition:
                    if not self._stopping:
                        retry_locked()
            return
        with self._condition:
            if not self._stopping:
                defer_locked()

    def _handle_busy(self, task, error):
        kind, attempts = task[0], task[1]
        if kind == "maintain":
            gen = task[7]
            if self._maintenance_superseded(gen) or self._stopping:
                return
            if attempts >= BUSY_RETRIES:
                self._emit("failed", task=kind, error=str(error), notify=self._notify(task))
                return
            if not self._wait_retry_delay(stop_if=lambda: gen != self._maintenance_gen):
                return
            if self._main_thread_refresh:
                with self._condition:
                    if self._stopping or gen != self._maintenance_gen:
                        return
                self._emit("retry_maintenance", attempts=attempts + 1, notify=task[5], generation=gen)
                return
            policy, refs, watermark, notify, paused, _, from_store = task[2:]
            if from_store or (self.root / "checkpoint-policy.json").exists():
                policy, paused, _ = self._load_policy()
            with self._condition:
                if not self._stopping and gen == self._maintenance_gen:
                    retry = ("maintain", attempts + 1, policy, refs, watermark, notify, paused, gen, from_store)
                    self._submit_locked(retry, replace_kind="maintain", front=self._maintaining)
            return
        if kind == "cleanup":
            with self._condition:
                if not self._stopping:
                    self._defer_cleanup_locked(attempts)
            return
        if kind == "recover":
            self._retry_or_defer(attempts, lambda: self._submit_locked(("recover", attempts + 1), replace_kind="recover", startup=True),
                                 self._defer_recovery_locked)
        elif kind == "ingest":
            session_id, identity, notify = task[2], task[3], task[4]
            self._retry_or_defer(
                attempts,
                lambda: self._submit_locked((kind, attempts + 1, *task[2:]), startup=len(task) > 5 and task[5]),
                lambda: (self._deferred_notify.__setitem__((session_id, identity), notify) if notify is not None else None,
                         self._defer_recovery_locked()),
            )
        else:
            self._retry_or_defer(attempts, lambda: self._defer_leftovers_locked(attempts, retry=True),
                                 lambda: self._defer_leftovers_locked(attempts, retry=False))

    def _defer_leftovers_locked(self, attempts, *, retry):
        if self._recovery_deferred:
            self._leftovers_pending = True
            return
        if retry:
            self._leftovers_task = ("leftovers", attempts + 1)
        else:
            self._leftovers_deferred, self._leftovers_retry_at = True, time.monotonic() + RECOVERY_DEFER_DELAY
        self._condition.notify_all()

    @staticmethod
    def _notify(task):
        return task[4] if task[0] == "ingest" else (task[5] if task[0] == "maintain" else None)

    def _recover(self):
        checkpoints = profile_checkpoints(self.root)
        # Queue pending migration first and run leftover verification in a
        # separate task behind it so verified ingestion is never delayed.
        queued = pending_snapshots(checkpoints)
        has_store = SnapshotStore(self.root).exists()
        with self._condition:
            self._recovery_deferred, self._recovery_retry_at = False, None
            new_tasks = []
            for session_id, identity in queued:
                ref = f"{session_id}/{identity}"
                if ref not in self._pending_ingests:
                    notify = self._deferred_notify.pop((session_id, identity), None)
                    new_tasks.append(("ingest", 0, session_id, identity, notify, True))
                    self._pending_ingests[ref] = 1
            if new_tasks:
                self._startup_tasks.extend(new_tasks)
            schedule_leftovers = has_store or self._leftovers_pending
            if schedule_leftovers:
                self._leftovers_pending = self._leftovers_deferred = False
                self._leftovers_retry_at, self._leftovers_task = None, ("leftovers", 0)
            if new_tasks or schedule_leftovers:
                self._condition.notify_all()
        self._emit("recovered", queued=len(new_tasks), leftovers=0,
                   **({"leftovers_deferred": True} if schedule_leftovers else {}))

    def _leftovers(self):
        if SnapshotStore(self.root).exists():
            leftovers = remove_leftover_copies(profile_checkpoints(self.root), store_timeout=0)
            if leftovers:
                self._emit("leftovers", leftovers=leftovers)

    def _cleanup(self, attempts=0):
        gc_timeout = None if attempts == 0 else 0
        result = clean_store(self.root, cancelled=self.stopping, gc_timeout=gc_timeout)
        if result.get("busy"):
            raise StoreBusy("The snapshot store is busy")
        with self._condition:
            self._cleanup_deferred, self._cleanup_attempts, self._cleanup_retry_at = False, 0, None
        if result["orphans"] or result["chunks_removed"] or result["packs_removed"] or result["compacted_bytes"]:
            self._emit("cleaned", cleanup=result)

    def _ingest(self, session_id, identity, notify):
        stats = ingest_snapshot(CheckpointStore(self.root, session_id), identity,
                                cancelled=self.stopping, compress=self.compress)
        if stats.get("skipped"):
            checkpoint_pack_pending.clear(self.root, session_id, identity, ignore_errors=True)
        checkpoint_inventory_cache.invalidate_directory(self.root, session_id)
        with self._condition:
            self._deferred_notify.pop((session_id, identity), None)
            if self._cleanup_deferred:
                self._cleanup_retry_at = min(self._cleanup_retry_at, time.monotonic())
                self._condition.notify_all()
            replan = self._finish_ingest_locked(session_id, identity, emitted_ingest=not stats.get("skipped"))
        self._emit("ingested", stats=stats, notify=notify)
        if replan is not None:
            self._emit(replan[0], notify=replan[1])
        return True

    def _git_signal(self, paths):
        git = self.git or find_git()   # On Windows judged as a CLI is (SHOULD-R2-3).
        if git:
            owned_paths.require_runnable(git)   # A program a script named in the worker's state is never started.
        return committed_project_times(paths, git=git, cache=self._git_cache) if git else {}

    def _load_policy(self):
        return CheckpointPolicyStore(self.root).revision()

    def _maintain(self, policy, protected_refs, watermark, notify, paused, gen=None, from_store=False):
        aborted = lambda: self._stopping or self._maintenance_superseded(gen)
        if aborted():
            return
        policy_loader = self._load_policy if (from_store or (self.root / "checkpoint-policy.json").exists()) else None
        summary, probe = {"paused": paused, "removed": []}, {}
        with checkpoint_inventory_cache.directory_probe_mode():
            if not paused:
                summary = enforce_retention(
                    profile_checkpoints(self.root), clean_policy(policy), protected_refs=protected_refs,
                    watermark=watermark, git_signal=self._git_signal, probe=probe, aborted=aborted,
                    policy_loader=policy_loader, pending_ingest=self._pending_ingest_refs)
                if summary is None:
                    return
                summary.setdefault("paused", False)
                if summary.get("removed"):
                    checkpoint_inventory_cache.invalidate_directory(self.root)
            if aborted() and not summary.get("removed"):
                return
            # One lock-free scan serves both probes when retention ended at its probe (checkpoint_policy.rst).
            summary["cleanup"] = clean_store(self.root, cancelled=self.stopping, probed=probe.get("inventory"))
            with self._condition:
                if summary["cleanup"].get("busy") and not self._stopping:
                    self._defer_cleanup_locked(0)
                elif not summary["cleanup"].get("busy"):
                    self._cleanup_deferred, self._cleanup_attempts, self._cleanup_retry_at = False, 0, None
        try:   # Scene maps and stale pending-pack markers; a busy profile waits for the next run.
            checkpoints = profile_checkpoints(self.root)
            summary["scene_maps"] = drop_orphan_scene_maps(checkpoints, probe.get("inventory"))
            checkpoint_pack_pending.drop_orphans(checkpoints, probe.get("inventory"))
        except (OSError, ValueError, RuntimeError):
            pass
        if not aborted() or summary.get("removed"):
            with self._condition:
                self._maintaining = False
                if not self._stopping and (gen is None or gen == self._maintenance_gen):
                    waiting = set(summary.get("deferred_ingest_refs", ())) if summary.get("byte_removals_deferred") else set()
                    spec = (summary.get("policy", policy), protected_refs, watermark, notify, paused, from_store)
                    self._deferred_replan = (waiting, spec) if waiting else None
            self._emit("maintained", summary=summary, notify=notify)
