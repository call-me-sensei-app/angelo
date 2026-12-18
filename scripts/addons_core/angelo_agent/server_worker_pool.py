# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Thread-safe warm pool of stateless Angelo server workers with atomic reservations & RSS recycling."""

from collections import deque
from pathlib import Path
import tempfile
import threading
import time
import uuid

from . import owned_paths
from .server_pool_worker import (
    DEFAULT_HARD_WORKER_RSS_MB,
    DEFAULT_IDLE_REAP_SECONDS,
    DEFAULT_JOB_TIMEOUT,
    DEFAULT_MAX_JOBS_PER_WORKER,
    DEFAULT_MAX_TOTAL_RSS_MB,
    DEFAULT_MAX_WORKER_RSS_MB,
    DEFAULT_READY_TIMEOUT,
    DEFAULT_WORKERS,
    ServerPoolError,
    default_headless_script,
    factory_accepts,
)


class ServerWorkerPool:
    """Thread-safe warm pool of stateless Angelo server workers with atomic reservations & RSS recycling."""

    def __init__(self, binary, workers=DEFAULT_WORKERS, workspace_root=None,
                 script=None, allowed_input_roots=(),
                 ready_timeout=DEFAULT_READY_TIMEOUT,
                 job_timeout=DEFAULT_JOB_TIMEOUT,
                 max_jobs_per_worker=DEFAULT_MAX_JOBS_PER_WORKER,
                 max_worker_rss_mb=DEFAULT_MAX_WORKER_RSS_MB,
                 hard_worker_rss_mb=DEFAULT_HARD_WORKER_RSS_MB,
                 max_total_rss_mb=DEFAULT_MAX_TOTAL_RSS_MB,
                 min_workers=None,
                 worker_idle_seconds=DEFAULT_IDLE_REAP_SECONDS,
                 worker_factory=None):
        if worker_factory is None:
            from .server_pool import WarmServerWorker
            worker_factory = WarmServerWorker
        self.binary = Path(binary)
        if not self.binary.is_file():
            raise FileNotFoundError(f"Angelo binary not found: {self.binary}")
        self.num_workers = max(1, int(workers))
        self.min_workers = self.num_workers if min_workers is None else max(0, min(self.num_workers, int(min_workers)))
        self.max_worker_rss_mb = max(0.0, float(max_worker_rss_mb or 0.0))
        self.hard_worker_rss_mb = max(0.0, float(hard_worker_rss_mb or 0.0))
        self.max_total_rss_mb = max(0.0, float(max_total_rss_mb or 0.0))
        self.worker_idle_seconds = max(0.0, float(worker_idle_seconds or 0.0))
        self.script = Path(script) if script else default_headless_script()
        self._owned_workspace = workspace_root is None
        self.workspace_root = Path(
            workspace_root if workspace_root is not None
            else tempfile.mkdtemp(prefix="angelo-server-jobs-")
        ).resolve()
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        if self._owned_workspace:
            owned_paths.own(self.workspace_root)
        self.allowed_input_roots = tuple(allowed_input_roots)
        self.ready_timeout = float(ready_timeout)
        self.job_timeout = float(job_timeout)
        self.max_jobs_per_worker = int(max_jobs_per_worker)
        self._worker_factory = worker_factory
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._start_lock = threading.Lock()
        self._idle = deque()
        self._slots = threading.BoundedSemaphore(self.num_workers)
        self._all_workers = set()
        self._busy_count = 0
        self._starting = 0
        self._stop_ev = threading.Event()
        self._reaper_thread = None
        self._retained_jobs = []
        self._max_retained_jobs = 64
        self._next_id = 1
        self._started = False
        self._closed = False
        self._last_boot_error = ""
        self.jobs_completed = 0
        self.jobs_failed = 0
        self.jobs_queued_for_memory = 0
        self.workers_recycled = 0
        self.workers_reaped_idle = 0
        self.capabilities = {}

    def _spawn_reserved_worker(self):
        with self._lock:
            wid = self._next_id
            self._next_id += 1
        kwargs = {
            "allowed_input_roots": self.allowed_input_roots,
            "ready_timeout": self.ready_timeout,
            "max_jobs": self.max_jobs_per_worker,
        }
        if factory_accepts(self._worker_factory, "max_rss_mb"):
            kwargs["max_rss_mb"] = self.max_worker_rss_mb
        if factory_accepts(self._worker_factory, "hard_rss_mb"):
            kwargs["hard_rss_mb"] = self.hard_worker_rss_mb
        worker = None
        try:
            worker = self._worker_factory(
                wid, self.binary, self.script, self.workspace_root, **kwargs,
            )
            ready = worker.start()
        except BaseException as exc:
            if worker is not None:
                try:
                    worker.close()
                except Exception:  # noqa: BLE001
                    pass
            with self._lock:
                self._starting = max(0, self._starting - 1)
                self._last_boot_error = str(exc)
                self._cond.notify_all()
            raise
        with self._lock:
            self._starting = max(0, self._starting - 1)
            if self._closed:
                self._cond.notify_all()
                closed_worker = worker
                worker = None
            else:
                self._all_workers.add(worker)
                self._last_boot_error = ""
                if not self.capabilities and isinstance(ready, dict):
                    self.capabilities = dict(ready)
                self._cond.notify_all()
                closed_worker = None
        if closed_worker is not None:
            closed_worker.close()
            return None
        return worker

    def _start_reaper_if_needed(self):
        if self.worker_idle_seconds <= 0.0 or self.min_workers >= self.num_workers:
            return
        if self._reaper_thread is not None and self._reaper_thread.is_alive():
            return
        poll = max(0.05, min(5.0, self.worker_idle_seconds / 4.0))

        def _loop():
            while not self._stop_ev.wait(timeout=poll):
                self.reap_idle_workers()

        self._reaper_thread = threading.Thread(target=_loop, daemon=True, name="AngeloPoolIdleReaper")
        self._reaper_thread.start()

    def reap_idle_workers(self, now=None):
        """Atomically reap idle workers above ``min_workers`` past ``worker_idle_seconds``."""
        if self._closed or self.worker_idle_seconds <= 0.0:
            return 0
        now_t = time.monotonic() if now is None else float(now)
        reaped = []
        with self._lock:
            if self._closed:
                return 0
            total_live = sum(1 for w in self._all_workers if w.alive)
            still_idle = deque()
            while self._idle:
                w = self._idle.popleft()
                last_used = float(getattr(w, "last_used", now_t))
                if (not w.alive) or (total_live > self.min_workers and (now_t - last_used) >= self.worker_idle_seconds):
                    self._all_workers.discard(w)
                    if w.alive:
                        total_live -= 1
                    reaped.append(w)
                else:
                    still_idle.append(w)
            self._idle = still_idle
            self.workers_reaped_idle += len(reaped)
        for w in reaped:
            w.close()
        return len(reaped)

    def start(self):
        with self._start_lock:
            if self._started:
                return self.health()
            if self._closed:
                raise ServerPoolError("Server pool is shut down", code="POOL_CLOSED")
            initial = self.min_workers
            errors = []
            created = []
            if initial > 0:
                with self._lock:
                    self._starting += initial

                def boot():
                    try:
                        w = self._spawn_reserved_worker()
                        if w is not None:
                            created.append(w)
                    except BaseException as exc:  # noqa: BLE001
                        errors.append(exc)

                threads = [threading.Thread(target=boot, daemon=True, name=f"AngeloPoolBoot-{i}")
                           for i in range(initial)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                if errors or len(created) < initial:
                    with self._lock:
                        for w in created:
                            self._all_workers.discard(w)
                    for w in created:
                        w.close()
                    raise errors[0] if errors else ServerPoolError("Failed to start server worker pool")
                with self._lock:
                    for w in created:
                        self._idle.append(w)
                    self._cond.notify_all()
            self._started = True
            self._start_reaper_if_needed()
            return self.health()

    def _total_live_rss_mb(self):
        with self._lock:
            workers = [w for w in self._all_workers if w.alive]
        total = 0.0
        for w in workers:
            rss_fn = getattr(w, "rss_mb", None)
            val = rss_fn() if callable(rss_fn) else None
            if isinstance(val, (int, float)):
                total += float(val)
        return total

    def _acquire(self, timeout):
        deadline = time.monotonic() + float(timeout)
        if self._closed:
            raise ServerPoolError("Server pool is shut down", code="POOL_CLOSED")
        if not self._slots.acquire(timeout=float(timeout)):
            raise ServerPoolError("All warm workers are busy; request queued past timeout", code="POOL_BUSY")
        try:
            counted_mem_wait = False
            while True:
                total_rss = self._total_live_rss_mb() if self.max_total_rss_mb > 0.0 else 0.0
                spawn_now = False
                dead_to_close = []
                acquired = None
                with self._cond:
                    if self._closed:
                        raise ServerPoolError("Server pool is shut down", code="POOL_CLOSED")
                    if (self.max_total_rss_mb > 0.0
                            and (self._busy_count + self._starting) > 0
                            and total_rss >= self.max_total_rss_mb):
                        if not counted_mem_wait:
                            self.jobs_queued_for_memory += 1
                            counted_mem_wait = True
                        remaining = deadline - time.monotonic()
                        if remaining <= 0.0:
                            raise ServerPoolError(
                                f"Queued past timeout waiting for pool RSS ({total_rss:.1f} MiB) "
                                f"to drop below {self.max_total_rss_mb:.1f} MiB",
                                code="POOL_BUSY",
                            )
                        self._cond.wait(timeout=min(remaining, 0.25))
                        continue
                    while self._idle:
                        cand = self._idle.popleft()
                        if cand.alive:
                            self._busy_count += 1
                            acquired = cand
                            break
                        self._all_workers.discard(cand)
                        dead_to_close.append(cand)
                    if acquired is None:
                        live_count = sum(1 for w in self._all_workers if w.alive)
                        if (live_count + self._starting) < self.num_workers:
                            self._starting += 1
                            spawn_now = True
                        elif self._starting > 0:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0.0:
                                raise ServerPoolError("Timed out waiting for replacing worker", code="POOL_BUSY")
                            self._cond.wait(timeout=min(remaining, 0.5))
                            continue
                        else:
                            raise ServerPoolError("No worker capacity available", code="POOL_BUSY")
                for dead in dead_to_close:
                    dead.close()
                if acquired is not None:
                    return acquired
                if spawn_now:
                    worker = self._spawn_reserved_worker()
                    if worker is None:
                        raise ServerPoolError("Server pool is shut down", code="POOL_CLOSED")
                    with self._cond:
                        self._busy_count += 1
                    return worker
        except BaseException:
            self._slots.release()
            raise

    def _release(self, worker):
        try:
            if worker is None:
                return
            if self._closed:
                worker.close()
                with self._cond:
                    self._busy_count = max(0, self._busy_count - 1)
                    self._cond.notify_all()
                return
            if worker.needs_recycle():
                need_respawn = False
                with self._cond:
                    self._all_workers.discard(worker)
                    self.workers_recycled += 1
                    live = sum(1 for w in self._all_workers if w.alive)
                    if (not self._closed) and (live + self._starting) < self.min_workers:
                        self._starting += 1
                        need_respawn = True
                # Close dying high-RSS worker BEFORE decrementing _busy_count so queued jobs
                # do not launch while the old worker still holds gigabytes of RAM.
                worker.close()
                with self._cond:
                    self._busy_count = max(0, self._busy_count - 1)
                    self._cond.notify_all()
                if need_respawn:
                    def respawn():
                        try:
                            fresh = self._spawn_reserved_worker()
                            if fresh is not None:
                                with self._cond:
                                    if self._closed:
                                        fresh_to_close = fresh
                                    else:
                                        self._idle.append(fresh)
                                        self._cond.notify_all()
                                        fresh_to_close = None
                                if fresh_to_close is not None:
                                    fresh_to_close.close()
                        except Exception:  # noqa: BLE001
                            pass

                    threading.Thread(target=respawn, daemon=True, name="AngeloPoolRespawn").start()
                return
            close_late = False
            with self._cond:
                self._busy_count = max(0, self._busy_count - 1)
                if self._closed:
                    self._all_workers.discard(worker)
                    close_late = True
                else:
                    self._idle.append(worker)
                self._cond.notify_all()
            if close_late:
                worker.close()
        finally:
            self._slots.release()

    def submit(self, op, payload=None, timeout=None, acquire_timeout=30.0, cleanup_job_dir=False):
        """Dispatch a stateless job onto a warm worker in an isolated job workspace."""
        if not self._started:
            self.start()
        effective_timeout = float(self.job_timeout if timeout is None else timeout)
        job_id = uuid.uuid4().hex
        worker = self._acquire(timeout=float(acquire_timeout))
        job_dir = None
        t0 = time.perf_counter()
        try:
            job_dir = (self.workspace_root / f"job-{job_id}").resolve()
            job_dir.mkdir(parents=True, exist_ok=True)
            owned_paths.own(job_dir)
            response = worker.call(op, payload=payload, job_id=job_id,
                                   job_dir=str(job_dir), timeout=effective_timeout)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            ok = bool(response.get("ok"))
            with self._lock:
                if ok:
                    self.jobs_completed += 1
                else:
                    self.jobs_failed += 1
            out = dict(response)
            out.setdefault("job_id", job_id)
            out.setdefault("job_dir", str(job_dir))
            out["elapsed_ms"] = round(elapsed_ms, 2)
            out["worker_id"] = worker.worker_id
            return out
        except BaseException:
            with self._lock:
                self.jobs_failed += 1
            raise
        finally:
            self._release(worker)
            if job_dir is not None and job_dir.exists():
                if cleanup_job_dir:
                    owned_paths.remove_tree(job_dir)
                else:
                    reap = None
                    with self._lock:
                        self._retained_jobs.append(job_dir)
                        if len(self._retained_jobs) > self._max_retained_jobs:
                            reap = self._retained_jobs.pop(0)
                    if reap is not None:
                        owned_paths.remove_tree(reap)

    def health(self):
        with self._lock:
            workers = list(self._all_workers)
            idle_count = len(self._idle)
            starting = self._starting
            completed = self.jobs_completed
            failed = self.jobs_failed
            queued_mem = self.jobs_queued_for_memory
            recycled = self.workers_recycled
            reaped_idle = self.workers_reaped_idle
            caps = dict(self.capabilities)
            closed = self._closed
            started = self._started
            boot_error = self._last_boot_error
        alive_workers = [w for w in workers if w.alive]
        alive_count = len(alive_workers)
        rss_values = []
        for w in alive_workers:
            rss_fn = getattr(w, "rss_mb", None)
            val = rss_fn() if callable(rss_fn) else None
            if isinstance(val, (int, float)):
                rss_values.append(round(float(val), 2))
        ready = (
            (not closed)
            and started
            and (not boot_error)
            and (alive_count > 0 or starting > 0 or self.min_workers == 0)
        )
        return {
            "status": "stopped" if closed else ("ready" if ready else "degraded"),
            "workers_target": self.num_workers,
            "min_workers": self.min_workers,
            "workers_alive": alive_count,
            "workers_starting": starting,
            "workers_idle": idle_count,
            "workers_busy": max(0, alive_count - idle_count),
            "jobs_completed": completed,
            "jobs_failed": failed,
            "jobs_queued_for_memory": queued_mem,
            "workers_recycled": recycled,
            "workers_reaped_idle": reaped_idle,
            "max_worker_rss_mb": self.max_worker_rss_mb,
            "hard_worker_rss_mb": self.hard_worker_rss_mb,
            "max_total_rss_mb": self.max_total_rss_mb,
            "worker_idle_seconds": self.worker_idle_seconds,
            "workers_rss_mb": rss_values,
            "total_rss_mb": round(sum(rss_values), 2) if rss_values else 0.0,
            "last_boot_error": boot_error or None,
            "capabilities": caps,
        }

    def close(self):
        with self._cond:
            if self._closed:
                return
            self._closed = True
            workers = list(self._all_workers)
            self._all_workers.clear()
            while self._idle:
                w = self._idle.popleft()
                if w not in workers:
                    workers.append(w)
            self._cond.notify_all()
        self._stop_ev.set()
        if self._reaper_thread is not None and self._reaper_thread.is_alive():
            self._reaper_thread.join(timeout=2.0)
        for w in workers:
            w.close()
        if self._owned_workspace:
            owned_paths.remove_tree(self.workspace_root)
