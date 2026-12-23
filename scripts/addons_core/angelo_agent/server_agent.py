# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stateful session manager & public facade for headless Angelo agent + preview sessions."""

import contextlib
from pathlib import Path
import threading
import time
import uuid

from . import server_park_store as _park_store, server_session_transfer as _transfer
from .headless_preview import HeadlessPreviewSite
from .server_codex import SharedCodexRuntime
from .server_codex_spec import (
    DECLINE_METHODS as _DECLINE_METHODS,
    DEFAULT_AGENT_IDLE_SECONDS,
    DEFAULT_MAX_SESSIONS,
    DEFAULT_SESSION_IDLE_SECONDS,
    DEFAULT_TURN_TIMEOUT,
    HEADLESS_SYSTEM_INSTRUCTIONS,
    MAX_HISTORY_TURNS,
    MAX_PROMPT_CHARS,
    build_codex_app_server_launch,
    find_codex_binary,
    headless_dynamic_tools,
    resolve_provider,
)
from .server_pool import (
    DEFAULT_JOB_TIMEOUT,
    DEFAULT_MAX_WORKER_RSS_MB,
    DEFAULT_READY_TIMEOUT,
    WarmServerWorker,
    default_headless_script,
)
from .server_session import HeadlessSession, SessionBusyError

CheckpointInvalidError, SessionCapacityError = (
    _transfer.CheckpointInvalidError, _transfer.SessionCapacityError,
)

__all__ = [
    "CheckpointInvalidError", "DEFAULT_AGENT_IDLE_SECONDS", "DEFAULT_MAX_SESSIONS",
    "DEFAULT_SESSION_IDLE_SECONDS", "DEFAULT_TURN_TIMEOUT", "HEADLESS_SYSTEM_INSTRUCTIONS",
    "HeadlessSession", "HeadlessSessionManager", "MAX_HISTORY_TURNS", "MAX_PROMPT_CHARS",
    "SessionBusyError", "SessionCapacityError", "SharedCodexRuntime",
    "build_codex_app_server_launch", "find_codex_binary", "headless_dynamic_tools",
    "resolve_provider",
]


class HeadlessSessionManager:
    """Manages active stateful sessions, atomic create/wake capacity reservation, preview routing & idle parking."""

    def __init__(self, *, binary, workspace_root, persist_root=None, script=None, allowed_input_roots=(),
                 max_sessions=DEFAULT_MAX_SESSIONS, session_idle_seconds=DEFAULT_SESSION_IDLE_SECONDS,
                 max_worker_rss_mb=DEFAULT_MAX_WORKER_RSS_MB, hard_worker_rss_mb=0,
                 ready_timeout=DEFAULT_READY_TIMEOUT,
                 job_timeout=DEFAULT_JOB_TIMEOUT, codex_runtime=None, worker_factory=WarmServerWorker,
                 allow_agent=True, preview_mode="server", preview_frame_ancestors=None,
                 gpu_pool=None, cpu_author=False, park_on_idle=False,
                 park_on_shutdown=False, rehydrate_parked=True,
                 parked_ttl_seconds=86400.0, max_parked_bytes=4 * 1024 * 1024 * 1024):
        self.binary = Path(binary)
        self.script = Path(script) if script else default_headless_script()
        self.workspace_root = Path(workspace_root).resolve()
        self.persist_root = Path(persist_root).resolve() if persist_root else self.workspace_root
        self.allowed_input_roots = tuple(allowed_input_roots)
        self.max_sessions = max(1, int(max_sessions))
        self.session_idle_seconds = max(0.0, float(session_idle_seconds or 0.0))
        self.max_worker_rss_mb = float(max_worker_rss_mb or 0.0)
        self.hard_worker_rss_mb = max(0.0, float(hard_worker_rss_mb or 0.0))
        self.ready_timeout = float(ready_timeout)
        self.job_timeout = float(job_timeout)
        self.codex_runtime = codex_runtime
        self._worker_factory = worker_factory
        self.allow_agent = bool(allow_agent)
        self.preview_mode = str(preview_mode or "server")
        self.preview_frame_ancestors = preview_frame_ancestors
        self.gpu_pool = gpu_pool
        self.cpu_author = bool(cpu_author or (gpu_pool is not None))
        self.park_on_idle = bool(park_on_idle)
        self.park_on_shutdown = bool(park_on_shutdown)
        self.rehydrate_parked = bool(rehydrate_parked)
        self.parked_ttl_seconds = max(0.0, float(parked_ttl_seconds or 0.0))
        self.max_parked_bytes = max(0, int(max_parked_bytes or 0))
        self._park_root = (self.persist_root / "_parked").resolve()
        self._lock = threading.Lock()
        self._sessions = {}
        self._retained_workspaces = {}  # sid -> Path kept after close_session(..., remove_workspace=False)
        self._pending_creates = 0
        self._pending_wakes = 0
        self._previews = {}
        self._rehydrated_count = 0
        self._closing = False
        self._stop_ev = threading.Event()
        self._reaper = None
        if self.rehydrate_parked:
            self._rehydrate_parked_on_startup()
        self._start_reaper_if_needed()

    @contextlib.contextmanager
    def _reserve_wake(self, session):
        """Atomically reserve one active-session slot before waking a parked worker."""
        with self._lock:
            if self._closing:
                raise RuntimeError("Server is shutting down")
            if not session.parked:
                yield
                return
            active_now = sum(1 for s in self._sessions.values() if not s.parked)
            if (active_now + self._pending_creates + self._pending_wakes) >= self.max_sessions:
                raise SessionCapacityError(f"Maximum active headless sessions reached ({self.max_sessions})")
            self._pending_wakes += 1
        try:
            yield
        finally:
            with self._lock:
                self._pending_wakes = max(0, self._pending_wakes - 1)

    def _build_rehydrated_session(self, manifest, *, token_in_use=False):
        codex_ready = self.codex_runtime is not None and self.codex_runtime.available()
        want_agent = bool(manifest.get("enable_agent", False)) and self.allow_agent and codex_ready
        want_preview = bool(manifest.get("enable_preview", False))
        sess = HeadlessSession(
            manifest["session_id"],
            binary=self.binary, script=self.script, workspace_root=self.workspace_root,
            allowed_input_roots=self.allowed_input_roots,
            max_rss_mb=self.max_worker_rss_mb, hard_rss_mb=self.hard_worker_rss_mb,
            ready_timeout=self.ready_timeout, job_timeout=self.job_timeout,
            enable_agent=want_agent, enable_preview=want_preview, preview_mode=self.preview_mode,
            codex_runtime=self.codex_runtime if want_agent else None,
            worker_factory=self._worker_factory, cleanup_dir=True,
            cpu_only=self.cpu_author, gpu_pool=self.gpu_pool, park_root=self._park_root,
            wake_gate=self._reserve_wake, preview_frame_ancestors=self.preview_frame_ancestors,
        )
        return _transfer.attach_rehydrated_state(
            sess, manifest, preview_cls=HeadlessPreviewSite,
            token_in_use=token_in_use, frame_ancestors=self.preview_frame_ancestors,
        )

    def _rehydrate_parked_on_startup(self):
        """Restore valid parked checkpoints from persistent storage as zero-RAM parked sessions."""
        manifests = _transfer.discover_parked_manifests(self._park_root)
        if not manifests:
            return
        max_retained = max(64, self.max_sessions * 16)
        now_wall = time.time()
        evicted = []
        with self._lock:
            for manifest in manifests:
                if len(self._sessions) >= max_retained:
                    break
                sid = manifest["session_id"]
                if sid in self._sessions:
                    continue
                if self.parked_ttl_seconds > 0.0 and (now_wall - manifest["parked_at"]) >= self.parked_ttl_seconds:
                    expired_sess = self._build_rehydrated_session(manifest, token_in_use=True)
                    evicted.append(expired_sess)
                    continue
                tok = manifest.get("preview_token")
                sess = self._build_rehydrated_session(manifest, token_in_use=bool(tok and tok in self._previews))
                self._sessions[sid] = sess
                if sess.preview is not None:
                    self._previews[sess.preview.token] = sess.preview
                self._rehydrated_count += 1
            evicted.extend(self._evict_parked_locked(now_wall))
        for victim in evicted:
            victim.close(remove_workspace=True, remove_parked=True)

    def _adopt_manifest(self, manifest):
        if manifest is None:
            return None
        now_wall = time.time()
        if self.parked_ttl_seconds > 0.0 and (now_wall - manifest["parked_at"]) >= self.parked_ttl_seconds:
            expired_sess = self._build_rehydrated_session(manifest, token_in_use=True)
            expired_sess.close(remove_workspace=True, remove_parked=True)
            return None
        max_retained = max(64, self.max_sessions * 16)
        with self._lock:
            if self._closing:
                return None
            existing = self._sessions.get(manifest["session_id"])
            if existing is not None:
                return existing
            if len(self._sessions) >= max_retained:
                return None
            tok = manifest.get("preview_token")
            sess = self._build_rehydrated_session(manifest, token_in_use=bool(tok and tok in self._previews))
            self._sessions[sess.session_id] = sess
            if sess.preview is not None:
                self._previews[sess.preview.token] = sess.preview
            self._rehydrated_count += 1
            return sess

    def _try_rehydrate_one(self, session_id):
        """Lazily rehydrate a single parked session appearing on shared storage after boot."""
        if self._closing:
            return None
        return self._adopt_manifest(_transfer.read_parked_manifest(self._park_root, session_id))

    def _start_reaper_if_needed(self):
        if self.session_idle_seconds <= 0.0:
            return
        poll = max(0.1, min(10.0, self.session_idle_seconds / 4.0))

        def _loop():
            while not self._stop_ev.wait(timeout=poll):
                self.reap_idle()

        self._reaper = threading.Thread(target=_loop, daemon=True, name="AngeloSessionIdleReaper")
        self._reaper.start()

    def _evict_parked_locked(self, now_wall, *, protect_sid=None):
        """Expire parked sessions past ``parked_ttl_seconds`` and evict oldest past ``max_parked_bytes``."""
        to_close = []
        parked = [s for s in self._sessions.values() if s.parked]
        if self.parked_ttl_seconds > 0.0:
            for sess in list(parked):
                if sess.session_id == protect_sid:
                    continue
                if sess.parked_at is not None and (now_wall - sess.parked_at) >= self.parked_ttl_seconds:
                    self._sessions.pop(sess.session_id, None)
                    if sess.preview is not None:
                        self._previews.pop(sess.preview.token, None)
                    to_close.append(sess)
                    parked.remove(sess)
        if self.max_parked_bytes > 0:
            parked.sort(key=lambda s: (1 if s.session_id == protect_sid else 0, s.parked_at or 0.0))
            total_b = sum(s.parked_bytes for s in parked)
            while parked and total_b > self.max_parked_bytes:
                victim = parked.pop(0)
                total_b -= victim.parked_bytes
                self._sessions.pop(victim.session_id, None)
                if victim.preview is not None:
                    self._previews.pop(victim.preview.token, None)
                to_close.append(victim)
        return to_close

    def reap_idle(self, now=None, *, now_wall=None):
        """Park (when ``park_on_idle``) or close idle sessions without blocking on busy worker locks."""
        if self.session_idle_seconds <= 0.0 and not self.park_on_idle:
            return 0
        now_t = time.monotonic() if now is None else float(now)
        wall_t = time.time() if now_wall is None else float(now_wall)
        expired = []
        to_park = []
        with self._lock:
            if self._closing:
                return 0
            for sid, sess in list(self._sessions.items()):
                if sess.parked:
                    continue
                worker = sess.worker
                worker_dead = worker is None or not worker.alive
                # active_ops uses short-held _state_lock, never waiting on worker RPCs.
                if sess.active_ops > 0 and not worker_dead:
                    continue
                if worker_dead:
                    expired.append(self._sessions.pop(sid))
                    if sess.preview is not None:
                        self._previews.pop(sess.preview.token, None)
                elif self.session_idle_seconds > 0.0 and (now_t - sess.last_used) >= self.session_idle_seconds:
                    if self.park_on_idle:
                        if now_t >= getattr(sess, "_park_retry_after", 0.0):
                            to_park.append(sess)
                    else:
                        expired.append(self._sessions.pop(sid))
                        if sess.preview is not None:
                            self._previews.pop(sess.preview.token, None)
        parked_count = 0
        for sess in to_park:
            try:
                sess.park()
                sess.last_park_error = ""
                parked_count += 1
            except SessionBusyError:
                continue
            except Exception as exc:  # noqa: BLE001
                # Never destroy a healthy artist session on a transient park/storage failure; back off & retry.
                sess.last_park_error = str(exc)[:256]
                sess._park_retry_after = time.monotonic() + 30.0
                sess._emit_event("park_failed", {"session_id": sess.session_id, "error": sess.last_park_error})
        with self._lock:
            expired.extend(self._evict_parked_locked(wall_t))
        for sess in expired:
            sess.close(remove_workspace=True, remove_parked=True)
        return len(expired) + parked_count

    def park_session(self, session_id):
        sess = self.get(session_id)
        if sess is None:
            return None
        res = sess.park()
        with self._lock:
            evicted = self._evict_parked_locked(time.time(), protect_sid=sess.session_id)
        self_evicted = False
        for victim in evicted:
            if victim.session_id == sess.session_id:
                self_evicted = True
            victim.close(remove_workspace=True, remove_parked=True)
        if self_evicted and isinstance(res, dict):
            res = dict(res, evicted=True, reason="parked_quota_exceeded")
        return res

    def wake_session(self, session_id):
        sess = self.get(session_id)
        if sess is None:
            return None
        return sess.wake()

    def create(self, payload=None, *, agent=None, preview=None, input_blend=None, blend_b64=None,
               input_glb=None, glb_b64=None):
        req = dict(payload) if isinstance(payload, dict) else {}
        raw_agent = agent if agent is not None else req.get("agent", None)
        if raw_agent is None:
            codex_ready = self.codex_runtime is not None and self.codex_runtime.available()
            want_agent = bool(self.allow_agent and codex_ready)
        else:
            want_agent = bool(raw_agent)
        want_preview = bool(req.get("preview", True)) if preview is None else bool(preview)
        if want_agent and not self.allow_agent:
            raise ValueError("Agent sessions are disabled on this server (mode=stateless); pass agent=false or enable agent mode")
        if want_agent and (self.codex_runtime is None or not self.codex_runtime.available()):
            raise ValueError("Codex agent runtime is not available on this server; pass agent=false or install agent-runtime")

        with self._lock:
            if self._closing:
                raise RuntimeError("Server is shutting down")
            active_now = sum(1 for s in self._sessions.values() if not s.parked)
            if (active_now + self._pending_creates + self._pending_wakes) >= self.max_sessions:
                raise SessionCapacityError(f"Maximum active headless sessions reached ({self.max_sessions})")
            if len(self._sessions) + self._pending_creates >= max(64, self.max_sessions * 16):
                raise SessionCapacityError("Maximum total retained + active sessions reached")
            self._pending_creates += 1

        sid = uuid.uuid4().hex[:16]
        sess = HeadlessSession(
            sid,
            binary=self.binary, script=self.script, workspace_root=self.workspace_root,
            allowed_input_roots=self.allowed_input_roots,
            max_rss_mb=self.max_worker_rss_mb, hard_rss_mb=self.hard_worker_rss_mb,
            ready_timeout=self.ready_timeout, job_timeout=self.job_timeout,
            enable_agent=want_agent, enable_preview=want_preview, preview_mode=self.preview_mode,
            codex_runtime=self.codex_runtime if want_agent else None,
            worker_factory=self._worker_factory, cleanup_dir=True,
            cpu_only=self.cpu_author, gpu_pool=self.gpu_pool, park_root=self._park_root,
            wake_gate=self._reserve_wake, preview_frame_ancestors=self.preview_frame_ancestors,
        )
        try:
            sess.start(
                initial_payload=req,
                input_blend=input_blend, blend_b64=blend_b64,
                input_glb=input_glb, glb_b64=glb_b64,
            )
            with self._lock:
                self._sessions[sid] = sess
                if sess.preview is not None:
                    self._previews[sess.preview.token] = sess.preview
            return sess
        except BaseException:
            sess.close(remove_workspace=True, remove_parked=True)
            raise
        finally:
            with self._lock:
                self._pending_creates = max(0, self._pending_creates - 1)

    def get(self, session_id):
        sid = str(session_id)
        with self._lock:
            if self._closing:
                return None
            sess = self._sessions.get(sid)
        if sess is not None or not self.rehydrate_parked:
            return sess
        return self._try_rehydrate_one(sid)

    def get_workspace_dir(self, session_id):
        """Return the confined workspace directory for an active OR retained-workspace closed session."""
        sid = str(session_id)
        with self._lock:
            sess = self._sessions.get(sid)
            if sess is not None:
                return sess.session_dir
            kept = self._retained_workspaces.get(sid)
        if kept is not None and kept.is_dir():
            return kept
        return None

    def get_preview(self, token):
        return self.preview_site(token)

    def preview_site(self, token):
        tok = str(token)
        with self._lock:
            site = self._previews.get(tok)
        if site is not None or not self.rehydrate_parked or self._closing:
            return site
        manifest = _transfer.find_manifest_by_preview_token(self._park_root, tok)
        sess = self._adopt_manifest(manifest) if manifest is not None else None
        return sess.preview if (sess is not None and sess.preview is not None and sess.preview.token == tok) else None

    def list_summaries(self):
        return self.list_sessions()

    def list_sessions(self):
        with self._lock:
            sessions = list(self._sessions.values())
        return [s.summary() for s in sessions]

    def close_session(self, session_id, *, remove_workspace=True):
        sid = str(session_id)
        with self._lock:
            sess = self._sessions.pop(sid, None)
            if sess is not None and sess.preview is not None:
                self._previews.pop(sess.preview.token, None)
        if sess is None:
            if self.rehydrate_parked and _transfer.purge_parked_dir(self._park_root, sid):
                return True
            return False
        sess.close(remove_workspace=bool(remove_workspace), remove_parked=True)
        if not remove_workspace and sess.session_dir.is_dir():
            with self._lock:
                while len(self._retained_workspaces) >= 64:
                    self._retained_workspaces.pop(next(iter(self._retained_workspaces)))
                self._retained_workspaces[sid] = sess.session_dir
        else:
            with self._lock:
                self._retained_workspaces.pop(sid, None)
        return True

    def park_all_active(self, *, deadline_s=6.0):
        """Concurrently checkpoint all active sessions within ``deadline_s`` (for SIGTERM / FC PreStop)."""
        with self._lock:
            sessions = list(self._sessions.values())
        return _park_store.park_sessions_parallel(sessions, SessionBusyError, deadline_s=deadline_s)

    def status(self):
        return self.health()

    def health(self):
        with self._lock:
            sessions = list(self._sessions.values())
        rss_values = []
        for s in sessions:
            if s.worker is not None and s.worker.alive:
                val = s.worker.rss_mb() if callable(getattr(s.worker, "rss_mb", None)) else None
                if isinstance(val, (int, float)):
                    rss_values.append(round(float(val), 2))
        parked_count = sum(1 for s in sessions if s.parked)
        parked_bytes = sum(s.parked_bytes for s in sessions if s.parked)
        return {
            "active_sessions": len(sessions) - parked_count,
            "parked_sessions": parked_count,
            "parked_bytes": parked_bytes,
            "total_sessions": len(sessions),
            "max_sessions": self.max_sessions,
            "allow_agent": self.allow_agent,
            "cpu_author": self.cpu_author,
            "park_on_idle": self.park_on_idle,
            "park_on_shutdown": self.park_on_shutdown,
            "rehydrated_sessions": self._rehydrated_count,
            "session_idle_seconds": self.session_idle_seconds,
            "sessions_rss_mb": rss_values,
            "total_session_rss_mb": round(sum(rss_values), 2) if rss_values else 0.0,
            "gpu_pool": self.gpu_pool.health() if self.gpu_pool is not None else None,
            "codex": self.codex_runtime.health() if self.codex_runtime is not None else None,
        }

    def close(self):
        self.close_all()

    def close_all(self):
        with self._lock:
            self._closing = True
        self._stop_ev.set()
        if self._reaper is not None and self._reaper.is_alive():
            self._reaper.join(timeout=1.0)
        if self.park_on_shutdown:
            try:
                self.park_all_active(deadline_s=6.0)
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
            self._previews.clear()
        for sess in sessions:
            preserve = bool(self.park_on_shutdown or sess.parked)
            sess.close(remove_workspace=not preserve, remove_parked=not preserve)
        if self.codex_runtime is not None:
            self.codex_runtime.close()
