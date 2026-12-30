# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pre-booted warm ``Angelo --background`` worker pool for ``external_background_daemon`` (500-line rule).

Maintains a bounded pool of live worker processes across macOS, Windows, and Linux:
* Checkout switches an idle warm worker onto the requested ``.blend`` file via ``switch_part``.
* Release clears open scene/file handles back to an empty in-memory scene via ``reset_idle`` before
  returning to the pool so staged publishes on Windows never hit sharing violations.

Pure standard library + pure-Python Angelo modules; no ``bpy``.
"""

import os
import shutil
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

from . import worker_process

MIN_WORKERS = 1
MAX_WORKERS = 16
SWITCH_TIMEOUT = 60.0
RESET_TIMEOUT = 15.0


def default_worker_count():
    return max(2, min(4, (os.cpu_count() or 2) // 2))


def clamp_workers(count):
    if count is None:
        return default_worker_count()
    return max(MIN_WORKERS, min(MAX_WORKERS, int(count)))


class WarmWorkerPool:
    """Thread-safe pool of pre-booted ``worker_process.WorkerProcess`` instances."""

    def __init__(self, target_warm=None, *, max_workers=None, environ=None, worker_factory=None,
                 eager_warm=True, idle_ttl_seconds=120.0):
        self.target_warm = clamp_workers(target_warm)
        self.max_workers = max(self.target_warm, min(MAX_WORKERS, int(max_workers or max(self.target_warm, 8))))
        self.environ = dict(os.environ if environ is None else environ)
        self.environ["ANGELO_WORKER_CHAT_HOST"] = "0"
        self._worker_factory = worker_factory or worker_process.WorkerProcess
        self._eager_warm = bool(eager_warm)
        self._idle_ttl = float(idle_ttl_seconds) if idle_ttl_seconds else 0.0
        self._scratch_root = Path(tempfile.mkdtemp(prefix="angelo-cli-pool-"))
        if sys.platform != "win32":
            try:
                os.chmod(self._scratch_root, 0o700)
            except OSError:
                pass
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._idle = []  # [(worker, returned_monotonic), ...]
        self._warming = 0
        self._busy = 0
        self._closed = False
        self._threads = set()
        self._reap_timer = None
        if self._eager_warm:
            self._replenish_locked()

    def stats(self):
        with self._lock:
            return {
                "target_warm": self.target_warm,
                "max_workers": self.max_workers,
                "warm_ready": len(self._idle),
                "warming": self._warming,
                "busy": self._busy,
            }

    def _spawn_raw(self, file_path, environ=None):
        env = dict(self.environ if environ is None else environ)
        env["ANGELO_WORKER_CHAT_HOST"] = "0"
        return self._worker_factory(Path(file_path), environ=env)

    def _schedule_reap_locked(self):
        if self._closed or self._idle_ttl <= 0 or not self._idle or self._reap_timer is not None:
            return
        timer = threading.Timer(self._idle_ttl, self._reap_expired_idle)
        timer.daemon = True
        self._reap_timer = timer
        timer.start()

    def _reap_expired_idle(self):
        stale = []
        now = time.monotonic()
        with self._lock:
            self._reap_timer = None
            if self._closed:
                return
            keep = []
            for w, ts in self._idle:
                if now - ts >= self._idle_ttl:
                    stale.append(w)
                else:
                    keep.append((w, ts))
            self._idle = keep
            if self._idle:
                self._schedule_reap_locked()
        for w in stale:
            try:
                w.stop()
            except Exception:  # noqa: BLE001
                pass

    def _replenish_locked(self):
        if self._closed or not self._eager_warm:
            return
        total = len(self._idle) + self._warming + self._busy
        need = min(self.target_warm - total, self.max_workers - total)
        for _ in range(max(0, need)):
            self._warming += 1
            t = threading.Thread(target=self._warm_one, daemon=True, name="AngeloCliWarmWorker")
            self._threads.add(t)
            t.start()

    def _warm_one(self):
        scratch = self._scratch_root / f"warm-{uuid.uuid4().hex}.blend"
        worker = None
        try:
            worker = self._spawn_raw(scratch)
            worker.start()
        except Exception:  # noqa: BLE001 - best-effort pre-warm; checkout falls back cleanly.
            if worker is not None:
                try:
                    worker.stop()
                except Exception:  # noqa: BLE001
                    pass
            worker = None
        with self._lock:
            self._warming = max(0, self._warming - 1)
            self._threads.discard(threading.current_thread())
            if worker is not None and not self._closed and worker.alive():
                self._idle.append((worker, time.monotonic()))
                self._schedule_reap_locked()
            elif worker is not None:
                try:
                    worker.stop()
                except Exception:  # noqa: BLE001
                    pass
            self._cond.notify_all()

    def acquire(self, file_path, environ=None):
        """Return ``(worker, reused)`` switched onto ``file_path`` with ``ready`` populated."""
        target = Path(file_path)
        candidate = None
        with self._lock:
            if self._closed:
                raise worker_process.WorkerUnavailable("Background worker daemon is shutting down", sent=False)
            while self._idle:
                w, _ts = self._idle.pop()
                if w.alive():
                    candidate = w
                    break
                try:
                    w.stop()
                except Exception:  # noqa: BLE001
                    pass
            if candidate is None and self._warming > 0 and self._busy < self.max_workers:
                deadline = time.monotonic() + 1.5
                while not self._idle and self._warming > 0 and not self._closed:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        break
                    self._cond.wait(timeout=rem)
                if self._closed:
                    raise worker_process.WorkerUnavailable("Background worker daemon is shutting down", sent=False)
                while self._idle:
                    w, _ts = self._idle.pop()
                    if w.alive():
                        candidate = w
                        break
            self._busy += 1
            self._replenish_locked()

        if candidate is not None:
            switched = False
            try:
                if isinstance(candidate, worker_process.WorkerProcess):
                    candidate.part = target
                    candidate.start()
                    switched = True
                else:
                    answer = candidate.request("switch_part", SWITCH_TIMEOUT, part=str(target))
                    if isinstance(answer, dict) and not answer.get("error"):
                        layout = answer.get("layout")
                        if isinstance(layout, dict):
                            candidate.ready = {"ok": True, "layout": layout}
                        switched = True
            except Exception:  # noqa: BLE001 - stop candidate, then fail if closed else fall back to fresh.
                switched = False
            if switched:
                return self._commit_acquired(candidate, True)
            try:
                candidate.stop()
            except Exception:  # noqa: BLE001
                pass

        with self._lock:
            if self._closed:
                self._busy = max(0, self._busy - 1)
                self._cond.notify_all()
                raise worker_process.WorkerUnavailable("Background worker daemon is shutting down", sent=False)
        fresh = None
        try:
            fresh = self._spawn_raw(target, environ=environ)
            fresh.start()
        except BaseException:
            if fresh is not None:
                try:
                    fresh.stop()
                except Exception:  # noqa: BLE001
                    pass
            with self._lock:
                self._busy = max(0, self._busy - 1)
                self._replenish_locked()
                self._cond.notify_all()
            raise
        return self._commit_acquired(fresh, False)

    def _commit_acquired(self, worker, reused):
        """Reject workers whose startup/switch finished after ``close()``."""
        with self._lock:
            if not self._closed:
                return worker, reused
            self._busy = max(0, self._busy - 1)
            self._cond.notify_all()
        try:
            worker.stop()
        except Exception:  # noqa: BLE001
            pass
        raise worker_process.WorkerUnavailable("Background worker daemon is shutting down", sent=False)

    def release(self, worker, *, healthy=True, preempt=False):
        """Reset ``worker`` to drop open file handles, then return it to the pool (or kill immediately on preempt)."""
        reusable = False
        if (not preempt) and healthy and worker is not None and worker.alive():
            with self._lock:
                can_keep = not self._closed and (len(self._idle) + self._warming) < self.target_warm
            if can_keep:
                try:
                    ans = worker.request("reset_idle", RESET_TIMEOUT)
                    reusable = isinstance(ans, dict) and not ans.get("error") and worker.alive()
                except Exception:  # noqa: BLE001
                    reusable = False
        if not reusable and worker is not None:
            try:
                worker.stop()
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            self._busy = max(0, self._busy - 1)
            if reusable and not self._closed:
                self._idle.append((worker, time.monotonic()))
                self._schedule_reap_locked()
            elif reusable:
                try:
                    worker.stop()
                except Exception:  # noqa: BLE001
                    pass
            self._replenish_locked()
            self._cond.notify_all()

    def close(self):
        with self._lock:
            self._closed = True
            if self._reap_timer is not None:
                self._reap_timer.cancel()
                self._reap_timer = None
            idle = [w for w, _ts in self._idle]
            self._idle.clear()
            threads = [t for t in self._threads if t is not threading.current_thread()]
            self._cond.notify_all()
        for w in idle:
            try:
                w.stop()
            except Exception:  # noqa: BLE001
                pass
        deadline = time.monotonic() + 2.0
        for t in threads:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            t.join(timeout=rem)
        if not any(t.is_alive() for t in threads):
            shutil.rmtree(self._scratch_root, ignore_errors=True)


class _PooledWorkerHandle:
    """Drop-in ``worker_process.WorkerProcess`` proxy backed by ``WarmWorkerPool``."""

    def __init__(self, pool, file_path, environ=None):
        self._pool = pool
        self._file_path = Path(file_path)
        self._environ = environ
        self._worker = None
        self._healthy = True
        self._stopped = False
        self.ready = None

    @property
    def part(self):
        return self._file_path

    @part.setter
    def part(self, value):
        self._file_path = Path(value)

    def start(self):
        if self._worker is not None:
            if isinstance(self._worker, worker_process.WorkerProcess):
                self._worker.part = self._file_path
                self._worker.start()
                self.ready = getattr(self._worker, "ready", None)
                return
            ans = self._worker.request("switch_part", SWITCH_TIMEOUT, part=str(self._file_path))
            if not isinstance(ans, dict) or ans.get("error"):
                raise worker_process.WorkerUnavailable("Pooled worker switch_part failed", sent=True)
            if isinstance(ans.get("layout"), dict):
                self.ready = {"ok": True, "layout": ans["layout"]}
            return
        self._worker, _reused = self._pool.acquire(self._file_path, environ=self._environ)
        self.ready = getattr(self._worker, "ready", None)

    def alive(self):
        return (not self._stopped) and self._worker is not None and bool(self._worker.alive())

    def request(self, op, timeout=None, **fields):
        if self._worker is None or self._stopped:
            raise worker_process.WorkerUnavailable("Pooled worker is not running", sent=False)
        try:
            return self._worker.request(op, timeout, **fields)
        except worker_process.WorkerUnavailable:
            self._healthy = False
            raise

    def stop(self, *, preempt=False):
        if self._stopped:
            return
        self._stopped = True
        if preempt:
            self._healthy = False
        w = self._worker
        self._worker = None
        if w is not None:
            self._pool.release(w, healthy=self._healthy, preempt=bool(preempt))
