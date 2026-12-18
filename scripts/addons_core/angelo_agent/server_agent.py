# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stateful session manager & public facade for headless Angelo agent + preview sessions."""

from pathlib import Path
import threading
import time
import uuid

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

__all__ = [
    "DEFAULT_AGENT_IDLE_SECONDS",
    "DEFAULT_MAX_SESSIONS",
    "DEFAULT_SESSION_IDLE_SECONDS",
    "DEFAULT_TURN_TIMEOUT",
    "HEADLESS_SYSTEM_INSTRUCTIONS",
    "HeadlessSession",
    "HeadlessSessionManager",
    "MAX_HISTORY_TURNS",
    "MAX_PROMPT_CHARS",
    "SessionBusyError",
    "SharedCodexRuntime",
    "build_codex_app_server_launch",
    "find_codex_binary",
    "headless_dynamic_tools",
    "resolve_provider",
]


class HeadlessSessionManager:
    """Manages active stateful sessions, atomic capacity reservation, preview routing & idle reaping."""

    def __init__(self, *, binary, workspace_root, script=None, allowed_input_roots=(),
                 max_sessions=DEFAULT_MAX_SESSIONS, session_idle_seconds=DEFAULT_SESSION_IDLE_SECONDS,
                 max_worker_rss_mb=DEFAULT_MAX_WORKER_RSS_MB, hard_worker_rss_mb=0,
                 ready_timeout=DEFAULT_READY_TIMEOUT,
                 job_timeout=DEFAULT_JOB_TIMEOUT, codex_runtime=None, worker_factory=WarmServerWorker,
                 allow_agent=True, preview_mode="server"):
        self.binary = Path(binary)
        self.script = Path(script) if script else default_headless_script()
        self.workspace_root = Path(workspace_root).resolve()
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
        self._lock = threading.Lock()
        self._sessions = {}
        self._retained_workspaces = {}  # sid -> Path kept after close_session(..., remove_workspace=False)
        self._pending_creates = 0
        self._previews = {}
        self._stop_ev = threading.Event()
        self._reaper = None
        self._start_reaper_if_needed()

    def _start_reaper_if_needed(self):
        if self.session_idle_seconds <= 0.0:
            return
        poll = max(0.1, min(10.0, self.session_idle_seconds / 4.0))

        def _loop():
            while not self._stop_ev.wait(timeout=poll):
                self.reap_idle()

        self._reaper = threading.Thread(target=_loop, daemon=True, name="AngeloSessionIdleReaper")
        self._reaper.start()

    def reap_idle(self, now=None):
        """Close idle (non-active) or dead sessions past ``session_idle_seconds``."""
        if self.session_idle_seconds <= 0.0:
            return 0
        now_t = time.monotonic() if now is None else float(now)
        expired = []
        with self._lock:
            for sid, sess in list(self._sessions.items()):
                worker_dead = sess.worker is None or not sess.worker.alive
                if sess.active_ops > 0 and not worker_dead:
                    continue
                if worker_dead or (now_t - sess.last_used) >= self.session_idle_seconds:
                    expired.append(self._sessions.pop(sid))
                    if sess.preview is not None:
                        self._previews.pop(sess.preview.token, None)
        for sess in expired:
            sess.close(remove_workspace=True)
        return len(expired)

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
            if (len(self._sessions) + self._pending_creates) >= self.max_sessions:
                raise RuntimeError(f"Maximum active headless sessions reached ({self.max_sessions})")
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
            sess.close(remove_workspace=True)
            raise
        finally:
            with self._lock:
                self._pending_creates = max(0, self._pending_creates - 1)

    def get(self, session_id):
        with self._lock:
            return self._sessions.get(str(session_id))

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
        with self._lock:
            return self._previews.get(str(token))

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
            return False
        sess.close(remove_workspace=bool(remove_workspace))
        if not remove_workspace and sess.session_dir.is_dir():
            with self._lock:
                while len(self._retained_workspaces) >= 64:
                    self._retained_workspaces.pop(next(iter(self._retained_workspaces)))
                self._retained_workspaces[sid] = sess.session_dir
        else:
            with self._lock:
                self._retained_workspaces.pop(sid, None)
        return True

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
        return {
            "active_sessions": len(sessions),
            "max_sessions": self.max_sessions,
            "allow_agent": self.allow_agent,
            "session_idle_seconds": self.session_idle_seconds,
            "sessions_rss_mb": rss_values,
            "total_session_rss_mb": round(sum(rss_values), 2) if rss_values else 0.0,
            "codex": self.codex_runtime.health() if self.codex_runtime is not None else None,
        }

    def close(self):
        self.close_all()

    def close_all(self):
        self._stop_ev.set()
        if self._reaper is not None and self._reaper.is_alive():
            self._reaper.join(timeout=2.0)
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
            self._previews.clear()
        for sess in sessions:
            sess.close(remove_workspace=True)
        if self.codex_runtime is not None:
            self.codex_runtime.close()
