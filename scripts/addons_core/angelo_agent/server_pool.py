# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Warm stateless worker process wrapper & re-exported ``ServerWorkerPool`` (``NO_NUMPY_OK``)."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

from . import app_launch, external_cli_protocol, owned_paths, protocol, worker_channel
from .server_pool_worker import (
    DEFAULT_HARD_WORKER_RSS_MB,
    DEFAULT_IDLE_REAP_SECONDS,
    DEFAULT_JOB_TIMEOUT,
    DEFAULT_MAX_JOBS_PER_WORKER,
    DEFAULT_MAX_TOTAL_RSS_MB,
    DEFAULT_MAX_WORKER_RSS_MB,
    DEFAULT_READY_TIMEOUT,
    DEFAULT_WORKERS,
    HEADLESS_SCRIPT,
    KEEP_ENVIRONMENT,
    ServerPoolError,
    default_headless_script,
    factory_accepts,
    process_rss_mb,
    read_log_tail,
    server_worker_command,
    stage_inline_inputs,
    worker_environment,
)
from .server_worker_pool import ServerWorkerPool

__all__ = [
    "DEFAULT_HARD_WORKER_RSS_MB",
    "DEFAULT_IDLE_REAP_SECONDS",
    "DEFAULT_JOB_TIMEOUT",
    "DEFAULT_MAX_JOBS_PER_WORKER",
    "DEFAULT_MAX_TOTAL_RSS_MB",
    "DEFAULT_MAX_WORKER_RSS_MB",
    "DEFAULT_READY_TIMEOUT",
    "DEFAULT_WORKERS",
    "HEADLESS_SCRIPT",
    "KEEP_ENVIRONMENT",
    "ServerPoolError",
    "ServerWorkerPool",
    "WarmServerWorker",
    "default_headless_script",
    "factory_accepts",
    "process_rss_mb",
    "server_worker_command",
    "stage_inline_inputs",
    "worker_environment",
]


class WarmServerWorker:
    """One persistent warm ``--server-worker`` subprocess and its request channel."""

    def __init__(self, worker_id, binary, script, workspace_root,
                 allowed_input_roots=(), ready_timeout=DEFAULT_READY_TIMEOUT,
                 max_jobs=DEFAULT_MAX_JOBS_PER_WORKER,
                 max_rss_mb=DEFAULT_MAX_WORKER_RSS_MB,
                 hard_rss_mb=DEFAULT_HARD_WORKER_RSS_MB,
                 stateful=False, cpu_only=False, shader_cache_dir=None):
        self.worker_id = int(worker_id)
        self.binary = Path(binary)
        self.script = Path(script)
        self.workspace_root = Path(workspace_root).resolve()
        self.allowed_input_roots = tuple(str(Path(r).resolve()) for r in allowed_input_roots)
        self.ready_timeout = float(ready_timeout)
        self.max_jobs = int(max_jobs)
        self.max_rss_mb = float(max_rss_mb or 0.0)
        self.hard_rss_mb = max(0.0, float(hard_rss_mb or 0.0))
        self.stateful = bool(stateful)
        self.cpu_only = bool(cpu_only)
        self.shader_cache_dir = str(shader_cache_dir) if shader_cache_dir else None
        self.private_dir = None
        self._stderr_log = None
        self.process = None
        self.client = None
        self.ready_info = {}
        self.jobs_handled = 0
        self.last_used = time.monotonic()
        self._last_rss_mb = None
        self._close_lock = threading.Lock()
        self._call_lock = threading.Lock()
        self._call_gen = 0
        self._closed = False

    def start(self):
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self.private_dir = Path(tempfile.mkdtemp(prefix=f"angelo-sw-{self.worker_id}-"))
        owned_paths.own(self.private_dir)
        if sys.platform != "win32":
            self.private_dir.chmod(0o700)
        self._stderr_log = self.private_dir / "worker.log"
        listener = worker_channel.listener()
        stderr_fh = None
        try:
            cmd = server_worker_command(
                self.binary, self.script, listener.child_argument(),
                self.workspace_root, self.private_dir, self.allowed_input_roots,
                stateful=self.stateful, hard_rss_mb=self.hard_rss_mb,
            )
            env = worker_environment(
                os.environ, self.private_dir,
                cpu_only=self.cpu_only, shader_cache_dir=self.shader_cache_dir,
                workspace_root=self.workspace_root,
            )
            stderr_fh = open(self._stderr_log, "wb")
            popen_opts = {
                "env": app_launch.child_environment(env, str(cmd[0]), sys.platform),
                "stdout": subprocess.DEVNULL,
                "stderr": stderr_fh,
                "pass_fds": listener.pass_fds(),
                "close_fds": True,
            }
            if sys.platform == "win32":
                from .child_process import popen
                self.process = popen(cmd, **popen_opts)
            else:
                self.process = subprocess.Popen(cmd, **popen_opts)
            listener.started()
        except BaseException:
            if stderr_fh is not None:
                try:
                    stderr_fh.close()
                except OSError:
                    pass
            listener.close()
            self.close()
            raise
        finally:
            if stderr_fh is not None:
                try:
                    stderr_fh.close()
                except OSError:
                    pass

        try:
            proc = self.process
            endpoint = listener.accept(
                proc.pid, timeout=self.ready_timeout,
                alive=lambda: proc.poll() is None,
            )
        except BaseException:
            listener.close()
            self.close()
            raise
        self.client = worker_channel.Client(endpoint)
        ready = self.client.wait_ready(self.ready_timeout)
        if not isinstance(ready, dict):
            proc = self.process
            if proc is not None and proc.poll() is None:
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    pass
            stderr_tail = read_log_tail(self._stderr_log)
            self.close()
            raise ServerPoolError(
                f"Server worker {self.worker_id} did not become ready within {self.ready_timeout:.1f}s"
                + (f": {stderr_tail}" if stderr_tail else ""),
                code="START_FAILED",
            )
        self.ready_info = dict(ready)
        return self.ready_info

    @property
    def alive(self):
        proc = self.process
        client = self.client
        return (not self._closed and proc is not None
                and proc.poll() is None and client is not None
                and not client.ended.is_set())

    def rss_mb(self):
        """Return live RSS (MiB) of this worker process, falling back to last reported worker RSS."""
        proc = self.process
        if proc is not None and proc.poll() is None:
            measured = process_rss_mb(proc.pid)
            if measured is not None:
                self._last_rss_mb = measured
                return measured
        return self._last_rss_mb

    def needs_recycle(self):
        if not self.alive:
            return True
        if self.max_jobs > 0 and self.jobs_handled >= self.max_jobs:
            return True
        if self.max_rss_mb > 0.0:
            rss = self.rss_mb()
            if rss is not None and rss > self.max_rss_mb:
                return True
        return False

    def call(self, op, payload=None, job_id="", job_dir="", timeout=DEFAULT_JOB_TIMEOUT):
        if not self.alive:
            raise ServerPoolError("Worker process is no longer alive", code="WORKER_DEAD")
        staged = stage_inline_inputs(payload, job_dir) if job_dir else dict(payload or {})
        req = {
            "op": str(op),
            "job_id": str(job_id),
            "job_dir": str(job_dir),
            "payload": staged,
        }
        client = self.client
        proc = self.process
        if client is None:
            raise ServerPoolError("Worker channel closed", code="WORKER_DEAD")
        with self._call_lock:
            self._call_gen += 1
            my_gen = self._call_gen
        done_ev = threading.Event()
        rss_tripped = []
        monitor = None
        if self.hard_rss_mb > 0.0:
            def _watch_rss():
                while not done_ev.wait(timeout=0.25):
                    rss = self.rss_mb()
                    with self._call_lock:
                        if done_ev.is_set() or self._call_gen != my_gen:
                            return
                        if rss is not None and rss > self.hard_rss_mb:
                            rss_tripped.append(rss)
                            try:
                                if proc is not None and proc.poll() is None:
                                    proc.kill()
                            except OSError:
                                pass
                            try:
                                client.close()
                            except Exception:  # noqa: BLE001
                                pass
                            return

            monitor = threading.Thread(
                target=_watch_rss, daemon=True, name=f"AngeloWorkerRSS-{self.worker_id}",
            )
            monitor.start()
        answer = None
        req_error = None
        try:
            answer = client.request(req, timeout=float(timeout))
        except external_cli_protocol.FrameError as exc:
            req_error = ServerPoolError(str(exc), code="PAYLOAD_TOO_LARGE")
        except OSError as exc:
            req_error = exc
        finally:
            with self._call_lock:
                done_ev.set()
            if monitor is not None:
                monitor.join(timeout=2.5)
        if rss_tripped:
            self.close()
            raise ServerPoolError(
                f"Worker {self.worker_id} exceeded hard RSS limit "
                f"({rss_tripped[0]:.1f} MiB > {self.hard_rss_mb:.1f} MiB) during op={op!r}",
                code="MEMORY_LIMIT_EXCEEDED",
            )
        if isinstance(req_error, ServerPoolError):
            raise req_error from None
        if answer is None or req_error is not None:
            rc = None
            if proc is not None:
                rc = proc.poll()
                if rc is None:
                    try:
                        rc = proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        rc = proc.poll()
            stderr_tail = read_log_tail(self._stderr_log)
            self.close()
            if rc in (137, -9):
                raise ServerPoolError(
                    f"Worker {self.worker_id} exceeded headless memory limit (exit {rc}) during op={op!r}"
                    + (f": {stderr_tail}" if stderr_tail else ""),
                    code="MEMORY_LIMIT_EXCEEDED",
                )
            raise ServerPoolError(
                f"Worker {self.worker_id} timed out or terminated during op={op!r}",
                code="WORKER_TIMEOUT",
            )
        self.jobs_handled += 1
        self.last_used = time.monotonic()
        if isinstance(answer, dict) and isinstance(answer.get("rss_mb"), (int, float)):
            self._last_rss_mb = float(answer["rss_mb"])
        return answer

    def close(self):
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            client, self.client = self.client, None
            if client is not None:
                try:
                    client.close()
                except Exception:  # noqa: BLE001
                    pass
            proc, self.process = self.process, None
            if proc is not None:
                try:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=3.0)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=2.0)
                except OSError:
                    pass
            private_dir, self.private_dir = self.private_dir, None
            if private_dir is not None:
                owned_paths.remove_tree(private_dir)
