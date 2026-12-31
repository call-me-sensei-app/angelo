# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Isolated disposable GPU render worker pool & unified shader cache for ``angelo_server`` (v3.2.0).

Decouples CPU-only scene authoring sessions from GPU rendering/baking workers:

* **Zero GPU reservation while editing**: CPU authoring sessions never acquire a GPU context or
  hold VRAM. Opening, scripting, inspecting, saving, and editing scenes never block on busy GPUs.
* **Machine-wide admission & warm LRU residency**:
  - ``gpu_slots`` (default 2): bounds concurrent active GPU renders/bakes with measured ``gpu_wait_ms``.
  - ``max_gpu_sessions`` (default 3): bounds warm GPU render-worker processes; LRU idle replicas
    exit automatically when another session needs capacity.
  - Warm replicas track the SHA-256 digest of their loaded scene so repeat renders reuse shaders
    and persistent render data without reloading unchanged ``.blend`` files.
* **Crash isolation**: a crashed/OOM GPU worker is discarded cleanly and returns a structured
  ``GPU_WORKER_FAILED`` error with ``author_intact=True``, leaving the CPU authoring worker and
  its undo history untouched.
* **Unified cross-platform shader cache**: configures OptiX, CUDA, OpenGL/Mesa, SPIR-V, and macOS
  Metal binary archives under one private ``0700`` cache root.
"""

from collections import OrderedDict
import hashlib
import os
from pathlib import Path
import threading
import time

from . import owned_paths
from .server_pool import (
    DEFAULT_HARD_WORKER_RSS_MB,
    DEFAULT_JOB_TIMEOUT,
    DEFAULT_MAX_WORKER_RSS_MB,
    DEFAULT_READY_TIMEOUT,
    ServerPoolError,
    WarmServerWorker,
    default_headless_script,
    factory_accepts,
)

DEFAULT_GPU_SLOTS = 2
DEFAULT_MAX_GPU_SESSIONS = 3

# Tools/ops that require a GPU render/bake context unless the caller explicitly requests device="CPU".
_GPU_TOOL_OPS = {
    "blockout_render": "blockout_render",
    "angelo_blockout_video": "blockout_render",
    "bake_maps": "bake_maps",
    "angelo_bake_maps": "bake_maps",
    "angelo_render_frame": "session_tool",
    "angelo_render_preview": "session_tool",
    "angelo_job_start": "session_tool",
}
_GPU_VIEW_SHADINGS = frozenset({"RENDERED", "MATERIAL", "LIT"})
_GPU_STATE_MUTATING_OPS = frozenset({"blockout_render", "bake_maps"})
_AGENT_BLOCKED_LOAD_KEYS = frozenset({"input_blend", "blend_b64", "input_glb", "glb_b64", "input_file", "keep_scene"})


def is_gpu_routed_tool(tool_name, args=None):
    """Return True when ``tool_name`` should run on an isolated GPU render worker."""
    name = str(tool_name or "").strip()
    params = args if isinstance(args, dict) else {}
    device = str(params.get("device") or params.get("cycles_device") or "").strip().upper()
    if device == "CPU":
        return False
    if name in _GPU_TOOL_OPS:
        return True
    if name == "angelo_view":
        shading = str(params.get("shading") or "SOLID").strip().upper()
        return shading in _GPU_VIEW_SHADINGS
    return False


def configure_shader_cache_env(env, cache_dir):
    """Populate cross-platform GPU shader/kernel cache environment variables under ``cache_dir``."""
    if not cache_dir:
        return {}
    root = Path(cache_dir).resolve()
    subdirs = {
        "OPTIX_CACHE_PATH": root / "optix",
        "CUDA_CACHE_PATH": root / "cuda",
        "__GL_SHADER_DISK_CACHE_PATH": root / "gl",
        "MESA_SHADER_CACHE_DIR": root / "mesa",
        "ANGELO_METAL_BINARY_ARCHIVE_DIR": root / "metal",
        "ANGELO_GPU_CACHE_DIR": root / "headless_gpu",
        "ANGELO_CACHE_DIR": root,
    }
    applied = {}
    try:
        root.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                root.chmod(0o700)
            except OSError:
                pass
        for key, path in subdirs.items():
            path.mkdir(parents=True, exist_ok=True)
            env[key] = str(path)
            applied[key] = str(path)
    except OSError:
        return {}
    return applied


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class GpuWorkerError(ServerPoolError):
    """Raised when an isolated GPU render worker fails while the CPU author remains intact."""

    def __init__(self, message, *, code="GPU_WORKER_FAILED", author_intact=True):
        super().__init__(message, code=code)
        self.author_intact = bool(author_intact)


class _GpuReplica:
    __slots__ = ("session_id", "worker", "loaded_digest", "busy", "last_used", "renders_completed")

    def __init__(self, session_id, worker):
        self.session_id = str(session_id)
        self.worker = worker
        self.loaded_digest = ""
        self.busy = False
        self.last_used = time.monotonic()
        self.renders_completed = 0


class GpuRenderPool:
    """Bounded pool of disposable warm GPU render workers isolated from CPU authoring sessions."""

    def __init__(self, *, binary, workspace_root, script=None, allowed_input_roots=(),
                 gpu_slots=DEFAULT_GPU_SLOTS, max_gpu_sessions=DEFAULT_MAX_GPU_SESSIONS,
                 max_worker_rss_mb=DEFAULT_MAX_WORKER_RSS_MB, hard_worker_rss_mb=DEFAULT_HARD_WORKER_RSS_MB,
                 ready_timeout=DEFAULT_READY_TIMEOUT, job_timeout=DEFAULT_JOB_TIMEOUT,
                 shader_cache_dir=None, worker_factory=WarmServerWorker):
        self.binary = Path(binary)
        self.script = Path(script) if script else default_headless_script()
        self.workspace_root = Path(workspace_root).resolve()
        self.allowed_input_roots = tuple(allowed_input_roots)
        self.gpu_slots = max(1, int(gpu_slots or DEFAULT_GPU_SLOTS))
        self.max_gpu_sessions = max(1, int(max_gpu_sessions or DEFAULT_MAX_GPU_SESSIONS))
        self.max_worker_rss_mb = float(max_worker_rss_mb or 0.0)
        self.hard_worker_rss_mb = max(0.0, float(hard_worker_rss_mb or 0.0))
        self.ready_timeout = float(ready_timeout)
        self.job_timeout = float(job_timeout)
        self.shader_cache_dir = (
            Path(shader_cache_dir).resolve()
            if shader_cache_dir
            else (self.workspace_root / "_shader_cache").resolve()
        )
        self._worker_factory = worker_factory
        self._slots = threading.BoundedSemaphore(self.gpu_slots)
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._replicas = OrderedDict()  # session_id -> _GpuReplica (LRU order: oldest first)
        self._pending_spawns = 0
        self._spawning_sessions = set()
        self._release_gens = {}  # session_id -> monotonic release generation
        self._worker_seq = 1
        self._active_renders = 0
        self._total_renders = 0
        self._scene_cache_hits = 0
        self._lru_evictions = 0
        self._crashes_isolated = 0
        self._closed = False

    def _spawn_replica(self, session_id):
        with self._lock:
            wid = self._worker_seq
            self._worker_seq += 1
        kwargs = {
            "allowed_input_roots": self.allowed_input_roots,
            "ready_timeout": self.ready_timeout,
            "max_jobs": 0,
            "max_rss_mb": self.max_worker_rss_mb,
            "stateful": True,
        }
        if factory_accepts(self._worker_factory, "hard_rss_mb"):
            kwargs["hard_rss_mb"] = self.hard_worker_rss_mb
        if factory_accepts(self._worker_factory, "cpu_only"):
            kwargs["cpu_only"] = False
        if factory_accepts(self._worker_factory, "shader_cache_dir"):
            kwargs["shader_cache_dir"] = str(self.shader_cache_dir)
        worker = self._worker_factory(wid, self.binary, self.script, self.workspace_root, **kwargs)
        worker.start()
        return _GpuReplica(session_id, worker)

    def _evict_lru_idle_locked(self, needed=1):
        """Pop up to ``needed`` oldest idle replicas to stay within ``max_gpu_sessions``."""
        evicted = []
        for sid in list(self._replicas.keys()):
            if (len(self._replicas) + self._pending_spawns) < self.max_gpu_sessions and len(evicted) >= needed:
                break
            rep = self._replicas[sid]
            if not rep.busy:
                evicted.append(self._replicas.pop(sid))
                self._lru_evictions += 1
                if (len(self._replicas) + self._pending_spawns) < self.max_gpu_sessions:
                    break
        return evicted

    def _acquire_replica(self, session_id, *, timeout=None):
        sid = str(session_id)
        deadline = time.monotonic() + float(self.job_timeout if timeout is None else timeout)
        to_close = []
        rel_gen = 0
        with self._cond:
            while True:
                if self._closed:
                    raise GpuWorkerError("GPU render pool is closed", code="POOL_CLOSED")
                # Wait if another thread is currently spawning or using this session's replica.
                existing = self._replicas.get(sid)
                if sid in self._spawning_sessions or (existing is not None and existing.busy):
                    rem = deadline - time.monotonic()
                    if rem <= 0.0:
                        raise GpuWorkerError(
                            f"Timed out waiting for session {sid}'s GPU render worker", code="POOL_BUSY",
                        )
                    self._cond.wait(timeout=min(0.25, rem))
                    continue
                if existing is not None:
                    needs_rec = getattr(existing.worker, "needs_recycle", None)
                    recycle_now = callable(needs_rec) and bool(needs_rec())
                    if existing.worker.alive and not recycle_now:
                        existing.busy = True
                        existing.last_used = time.monotonic()
                        self._replicas.move_to_end(sid)
                        return existing, True
                    # Dead or RSS-over-budget replica: retire it and spawn a fresh one.
                    to_close.append(self._replicas.pop(sid))
                if (len(self._replicas) + self._pending_spawns) >= self.max_gpu_sessions:
                    to_close.extend(self._evict_lru_idle_locked())
                if (len(self._replicas) + self._pending_spawns) >= self.max_gpu_sessions:
                    raise GpuWorkerError(
                        f"All {self.max_gpu_sessions} GPU render workers are busy",
                        code="POOL_BUSY",
                    )
                self._pending_spawns += 1
                self._spawning_sessions.add(sid)
                rel_gen = self._release_gens.get(sid, 0)
                break
        for rep in to_close:
            try:
                rep.worker.close()
            except Exception:  # noqa: BLE001
                pass

        fresh = None
        try:
            fresh = self._spawn_replica(sid)
            fresh.busy = True
            with self._cond:
                if self._closed or self._release_gens.get(sid, 0) != rel_gen:
                    stale = fresh
                    fresh = None
                    try:
                        stale.worker.close()
                    except Exception:  # noqa: BLE001
                        pass
                    raise GpuWorkerError(
                        "GPU render pool or session was closed during GPU worker startup",
                        code="POOL_CLOSED",
                    )
                self._replicas[sid] = fresh
                self._replicas.move_to_end(sid)
                return fresh, False
        finally:
            with self._cond:
                self._pending_spawns = max(0, self._pending_spawns - 1)
                self._spawning_sessions.discard(sid)
                self._cond.notify_all()

    def execute(self, session_id, tool_name, arguments, *, scene_blend_path, scene_digest,
                job_dir, from_agent=False, timeout=None):
        """Run one GPU render/bake on an isolated warm GPU worker with slot admission & crash isolation."""
        sid = str(session_id)
        clean_args = dict(arguments or {})
        if from_agent:
            blocked = _AGENT_BLOCKED_LOAD_KEYS.intersection(clean_args.keys())
            if blocked:
                raise ValueError(
                    f"Agent tool arguments may not override GPU scene loading ({', '.join(sorted(blocked))})"
                )
        wait_start = time.perf_counter()
        eff_timeout = float(self.job_timeout if timeout is None else timeout)
        if not self._slots.acquire(timeout=eff_timeout):
            raise GpuWorkerError("Timed out waiting for a GPU render slot", code="POOL_BUSY")
        gpu_wait_ms = round((time.perf_counter() - wait_start) * 1000.0, 2)
        with self._lock:
            self._active_renders += 1

        replica = None
        reused_worker = False
        scene_reused = False
        try:
            replica, reused_worker = self._acquire_replica(sid, timeout=eff_timeout)
            # Load the scene snapshot only if the warm GPU worker does not already hold this exact digest.
            if replica.loaded_digest != scene_digest:
                loaded = replica.worker.call(
                    "session_load",
                    payload={"input_blend": str(scene_blend_path)},
                    job_id=f"{sid}-gpu-load",
                    job_dir=str(job_dir),
                    timeout=eff_timeout,
                )
                if not isinstance(loaded, dict) or not loaded.get("ok"):
                    err = (loaded or {}).get("error") if isinstance(loaded, dict) else "GPU worker failed to load scene"
                    raise RuntimeError(err or "GPU worker failed to load scene")
                replica.loaded_digest = str(scene_digest)
            else:
                scene_reused = True
                with self._lock:
                    self._scene_cache_hits += 1

            mapped_op = _GPU_TOOL_OPS.get(str(tool_name), "session_tool")
            if mapped_op == "session_tool":
                sp = {"tool": str(tool_name), "arguments": clean_args, "from_agent": bool(from_agent),
                      **({"max_still_seconds": max(30.0, float(eff_timeout) - 60.0)} if str(tool_name) == "angelo_job_start" else {})}
                ans = replica.worker.call(
                    "session_tool",
                    payload=sp,
                    job_id=f"{sid}-gpu",
                    job_dir=str(job_dir),
                    timeout=eff_timeout,
                )
            else:
                # Scene is already loaded via session_load above: keep_scene=True and omit input_blend
                # so the worker does not re-open the .blend file a second time.
                req_payload = {k: v for k, v in clean_args.items() if k not in ("input_blend", "blend_b64")}
                req_payload["keep_scene"] = True
                ans = replica.worker.call(
                    mapped_op,
                    payload=req_payload,
                    job_id=f"{sid}-gpu",
                    job_dir=str(job_dir),
                    timeout=eff_timeout,
                )
                if mapped_op in _GPU_STATE_MUTATING_OPS:
                    # Bake/blockout ops can mutate scene settings/images; force clean reload next render.
                    replica.loaded_digest = ""

            replica.renders_completed += 1
            replica.last_used = time.monotonic()
            with self._lock:
                self._total_renders += 1
            if isinstance(ans, dict):
                ans = dict(ans)
                ans["gpu_isolated"] = True
                ans["gpu_wait_ms"] = gpu_wait_ms
                ans["gpu_worker_reused"] = reused_worker
                ans["gpu_scene_reused"] = scene_reused
                ans["author_intact"] = True
            return ans
        except GpuWorkerError:
            raise
        except Exception as exc:  # noqa: BLE001
            # Crash isolation: dispose the failed GPU replica without touching the CPU author.
            with self._cond:
                self._crashes_isolated += 1
                if replica is not None and self._replicas.get(sid) is replica:
                    self._replicas.pop(sid, None)
                self._cond.notify_all()
            if replica is not None:
                try:
                    replica.worker.close()
                except Exception:  # noqa: BLE001
                    pass
                replica = None
            raise GpuWorkerError(
                f"Isolated GPU render worker failed (CPU authoring session remains intact; retry to start a fresh GPU worker): {exc}",
                code="GPU_WORKER_FAILED",
                author_intact=True,
            ) from exc
        finally:
            with self._cond:
                if replica is not None:
                    replica.busy = False
                    replica.last_used = time.monotonic()
                self._active_renders = max(0, self._active_renders - 1)
                self._cond.notify_all()
            self._slots.release()

    def release_session(self, session_id):
        """Shut down any warm GPU replica owned by ``session_id`` (e.g., on park or close)."""
        sid = str(session_id)
        with self._cond:
            self._release_gens[sid] = self._release_gens.get(sid, 0) + 1
            rep = self._replicas.pop(sid, None)
            self._cond.notify_all()
        if rep is not None:
            try:
                rep.worker.close()
            except Exception:  # noqa: BLE001
                pass
            return True
        return False

    def health(self):
        with self._lock:
            reps = list(self._replicas.values())
            active = self._active_renders
            total = self._total_renders
            hits = self._scene_cache_hits
            evictions = self._lru_evictions
            crashes = self._crashes_isolated
        warm_entries = []
        for rep in reps:
            rss_fn = getattr(rep.worker, "rss_mb", None)
            warm_entries.append({
                "session_id": rep.session_id,
                "alive": bool(rep.worker.alive),
                "busy": rep.busy,
                "renders": rep.renders_completed,
                "rss_mb": rss_fn() if callable(rss_fn) else None,
            })
        return {
            "gpu_slots": self.gpu_slots,
            "active_gpu_renders": active,
            "max_gpu_sessions": self.max_gpu_sessions,
            "warm_gpu_workers": len(reps),
            "total_gpu_renders": total,
            "scene_cache_hits": hits,
            "lru_evictions": evictions,
            "crashes_isolated": crashes,
            "shader_cache_dir": str(self.shader_cache_dir),
            "replicas": warm_entries,
        }

    def close(self):
        with self._cond:
            self._closed = True
            reps = list(self._replicas.values())
            self._replicas.clear()
            self._cond.notify_all()
        for rep in reps:
            try:
                rep.worker.close()
            except Exception:  # noqa: BLE001
                pass
