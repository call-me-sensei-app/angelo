# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One stateful headless 3D session: Blender worker + optional Three.js preview + optional Codex."""

import json
from pathlib import Path
import threading
import time

from . import owned_paths, server_session_transfer as _transfer
from .headless_preview import HeadlessPreviewSite, LocalHeadlessPreview
from .server_codex_spec import (
    DEFAULT_TURN_TIMEOUT, HEADLESS_SYSTEM_INSTRUCTIONS, MAX_HISTORY_TURNS,
    MAX_PROMPT_CHARS, headless_dynamic_tools,
)
from .server_pool import (
    DEFAULT_JOB_TIMEOUT, DEFAULT_MAX_WORKER_RSS_MB, DEFAULT_READY_TIMEOUT,
    WarmServerWorker, default_headless_script,
)

_BASE_MUTATING_TOOLS = frozenset({
    "angelo_scene_program", "angelo_create_cube", "angelo_set_transform",
    "angelo_apply_batch", "angelo_apply_recipe",
    "angelo_cloth_sim", "cloth_sim", "angelo_mesh_to_hair", "mesh_to_hair",
    "angelo_batch_rig_export", "batch_rig_export",
    "angelo_session_reset", "angelo_session_load", "angelo_import_file",
})


def is_mutating_tool(tool_name):
    if tool_name in _BASE_MUTATING_TOOLS:
        return True
    try:
        from . import worker_refusals
        _reads, edits = worker_refusals.worker_tools()
        return tool_name in edits
    except Exception:  # noqa: BLE001
        return False


class SessionBusyError(RuntimeError):
    """Raised when a second concurrent chat turn is attempted on an active session."""


def tool_result_to_codex_content(result_dict):
    if isinstance(result_dict, dict):
        trimmed, images = _transfer.extract_result_images(result_dict)
    else:
        trimmed, images = {"value": result_dict}, []
    text = json.dumps(trimmed, ensure_ascii=False)
    if len(text) > 32000:
        text = text[:32000] + "... (truncated)"
    items = [{"type": "inputText", "text": text}]
    for b64 in images:
        items.append({"type": "inputImage", "imageUrl": f"data:image/png;base64,{b64}"})
    ok = bool(trimmed.get("ok", True)) and not trimmed.get("error")
    return {"contentItems": items, "success": ok}


class HeadlessSession:
    """One stateful headless 3D session: Blender worker + optional Three.js preview + optional Codex."""

    def __init__(self, session_id, *, binary, workspace_root, script=None, allowed_input_roots=(),
                 max_rss_mb=DEFAULT_MAX_WORKER_RSS_MB, hard_rss_mb=0, ready_timeout=DEFAULT_READY_TIMEOUT,
                 job_timeout=DEFAULT_JOB_TIMEOUT, enable_agent=True, enable_preview=True,
                 preview_mode="server", local_preview=None, codex_runtime=None,
                 worker_factory=WarmServerWorker, cleanup_dir=True,
                 cpu_only=False, gpu_pool=None, park_root=None,
                 wake_gate=None, preview_frame_ancestors=None):
        self.session_id = str(session_id)
        self.binary = Path(binary)
        self.script = Path(script) if script else default_headless_script()
        self.workspace_root = Path(workspace_root).resolve()
        self.session_dir = (self.workspace_root / f"session-{self.session_id}").resolve()
        self.session_dir.mkdir(parents=True, exist_ok=True)
        owned_paths.own(self.session_dir)
        self.allowed_input_roots = tuple(allowed_input_roots)
        self.max_rss_mb, self.hard_rss_mb = float(max_rss_mb or 0.0), max(0.0, float(hard_rss_mb or 0.0))
        self.ready_timeout, self.job_timeout = float(ready_timeout), float(job_timeout)
        self.enable_agent, self.enable_preview = bool(enable_agent), bool(enable_preview)
        self.preview_mode = "local" if local_preview else str(preview_mode or "server")
        self.codex_runtime, self._worker_factory, self._cleanup_dir = codex_runtime, worker_factory, bool(cleanup_dir)
        self.cpu_only, self.gpu_pool = bool(cpu_only), gpu_pool
        self._park_root = Path(park_root).resolve() if park_root else (self.workspace_root / "_parked").resolve()
        self._wake_gate, self._preview_frame_ancestors = wake_gate, preview_frame_ancestors
        self.parked, self.parked_at, self.parked_bytes = False, None, 0
        self.park_count, self.wake_count, self._lifecycle = 0, 0, "running"
        self._scene_gen, self._last_transfer_gen, self._last_transfer_digest, self._last_transfer_path = 1, 0, "", None
        self.worker, self.preview, self.thread_id, self._thread_gen = None, None, None, 0
        self.created_at, self.last_used = time.time(), time.monotonic()
        self._lock, self._state_lock, self._turn_lock = threading.RLock(), threading.Lock(), threading.Lock()
        self._active_ops, self._park_retry_after, self.last_park_error = 0, 0.0, ""
        self._event_cond, self._events, self._event_seq, self._event_base = threading.Condition(), [], 0, 0
        self.history, self.turn_count, self.rss_recycles = [], 0, 0
        self._worker_seq, self._closed = 1, False

    @property
    def active_ops(self):
        with self._state_lock:
            return self._active_ops

    def _begin_op(self):
        with self._state_lock:
            if self._closed:
                raise RuntimeError("Session is closed")
            self._active_ops += 1
            self.last_used = time.monotonic()

    def _end_op(self):
        with self._state_lock:
            self._active_ops = max(0, self._active_ops - 1)
            self.last_used = time.monotonic()

    def _make_worker(self):
        wid = self._worker_seq
        self._worker_seq += 1
        kwargs = {
            "allowed_input_roots": self.allowed_input_roots,
            "ready_timeout": self.ready_timeout,
            "max_jobs": 0, "max_rss_mb": self.max_rss_mb, "stateful": True,
        }
        from .server_pool_worker import factory_accepts
        if factory_accepts(self._worker_factory, "hard_rss_mb"):
            kwargs["hard_rss_mb"] = self.hard_rss_mb
        if factory_accepts(self._worker_factory, "cpu_only"):
            kwargs["cpu_only"] = self.cpu_only
        return self._worker_factory(wid, self.binary, self.script, self.workspace_root, **kwargs)

    def _park_dir(self):
        return (self._park_root / self.session_id).resolve()

    def park(self, *, close_worker=True, timeout=None):
        return _transfer.park_session(self, SessionBusyError, close_worker=close_worker, timeout=timeout)

    def _wake_locked(self):
        _transfer.wake_session_locked(self)

    def wake(self):
        """Explicitly wake a parked session (no-op if already running)."""
        with self._lock:
            if self._closed:
                raise RuntimeError("Session is closed")
            if self.parked:
                self._wake_locked()
            return self.status()

    def start(self, *, initial_payload=None, input_blend=None, blend_b64=None, input_glb=None, glb_b64=None):
        """Boot the stateful Blender worker, verify initial load, and publish initial preview."""
        try:
            self.worker = self._make_worker()
            self.worker.start()
            if self.enable_preview:
                self.preview = (
                    LocalHeadlessPreview()
                    if self.preview_mode == "local"
                    else HeadlessPreviewSite(
                        session_id=self.session_id,
                        frame_ancestors=self._preview_frame_ancestors,
                    )
                )
            init_dict = dict(initial_payload) if isinstance(initial_payload, dict) else {}
            for k, v in (("input_blend", input_blend), ("blend_b64", blend_b64),
                         ("input_glb", input_glb), ("glb_b64", glb_b64)):
                if v and not init_dict.get(k):
                    init_dict[k] = str(v)
            load_payload = {
                k: str(init_dict[k])
                for k in ("input_blend", "blend_b64", "input_glb", "glb_b64", "input_file",
                          "_staged_upload_path", "_staged_upload_ext")
                if init_dict.get(k)
            }
            if load_payload:
                loaded = self._call_worker("session_load", load_payload)
                if not isinstance(loaded, dict) or not loaded.get("ok"):
                    err = (loaded or {}).get("error") if isinstance(loaded, dict) else "Failed to load scene"
                    raise ValueError(err or "Failed to load initial scene")
            if self.preview is not None:
                self.refresh_preview(force=True)
            self._emit_event("session_ready", {"session_id": self.session_id})
            return self.status()
        except BaseException:
            self.close()
            raise

    def _emit_event(self, event_type, data):
        with self._event_cond:
            self._event_seq += 1
            self._events.append({"seq": self._event_seq, "type": event_type, "data": data, "ts": time.time()})
            if len(self._events) > 512:
                drop = len(self._events) - 256
                self._events = self._events[drop:]
                self._event_base += drop
            self._event_cond.notify_all()

    def _check_rss_budget_locked(self):
        _transfer.check_rss_budget_locked(self)

    def _call_worker(self, op, payload=None, *, timeout=None, check_rss=False):
        with self._lock:
            if self._closed:
                raise RuntimeError("Session is closed")
            if self.parked:
                self._wake_locked()
            if self.worker is None:
                raise RuntimeError("Session is closed")
            if not self.worker.alive:
                self._closed = True
                raise RuntimeError("Session worker process is no longer alive")
            self.last_used = time.monotonic()
            try:
                ans = self.worker.call(
                    op, payload=payload or {}, job_id=self.session_id,
                    job_dir=str(self.session_dir),
                    timeout=float(self.job_timeout if timeout is None else timeout),
                )
            except Exception:
                if self.worker is not None and not self.worker.alive:
                    self._closed = True
                raise
            if check_rss:
                self._check_rss_budget_locked()
            return ans

    def _prepare_gpu_transfer_locked(self):
        return _transfer.prepare_gpu_transfer_locked(self)

    def refresh_preview(self, *, force=False):
        """Atomically export & publish ``scene.glb`` to the attached Three.js preview site."""
        if self.preview is None:
            return None
        with self._lock:
            if self._closed or self.preview is None or self.preview.closed:
                return None
            ans = self._call_worker("session_preview_export", {"force": bool(force)})
            if not ans.get("ok"):
                return ans
            res = ans.get("result") or {}
            if res.get("changed") or force:
                version = self.preview.publish_from_result(res)
                self._emit_event("preview_updated", {
                    "version": version, "bytes": res.get("bytes", 0), "digest": res.get("digest", ""),
                })
            return res

    def scene_state(self):
        self._begin_op()
        try:
            ans = self._call_worker("session_state", {})
            return ans.get("result") if ans.get("ok") else ans
        finally:
            self._end_op()

    def scene_state_if_awake(self):
        """Return scene state if the session is currently running, or None if parked (never wakes on inspect)."""
        with self._state_lock:
            if self._closed or self.parked or self.worker is None or not self.worker.alive:
                return None
            self._active_ops += 1
            self.last_used = time.monotonic()
        try:
            ans = self._call_worker("session_state", {})
            return ans.get("result") if ans.get("ok") else ans
        finally:
            self._end_op()

    def run_tool(self, tool_name, arguments=None, *, refresh_preview=True, from_agent=False):
        """Execute one direct typed Angelo tool (works in BOTH ``--agent`` and ``--no-agent`` modes)."""
        self._begin_op()
        try:
            name = str(tool_name or "").strip()
            args = dict(arguments or {})
            if name == "angelo_export_scene":
                ans = self._call_worker("session_export", args, check_rss=True)
            elif name == "angelo_session_save":
                ans = self._call_worker("session_save", args)
            elif name == "angelo_session_reset":
                ans = self._call_worker("session_reset", {})
                with self._lock:
                    self._scene_gen += 1
            elif name == "angelo_session_load":
                if from_agent:
                    raise ValueError("Agent may not invoke angelo_session_load directly")
                ans = self._call_worker("session_load", args)
                with self._lock:
                    self._scene_gen += 1
            elif name == "angelo_import_file" and args.get("_staged_upload_path"):
                if from_agent:
                    raise ValueError("Agent may not stage server uploads directly")
                from .server_pool_worker import stage_inline_inputs
                args = stage_inline_inputs(args, self.session_dir)
                ans = self._call_worker("session_tool", {"tool": name, "arguments": args, "from_agent": False}, check_rss=True)
                if ans.get("ok"):
                    with self._lock: self._scene_gen += 1
            elif self.gpu_pool is not None and self.cpu_only:
                from .server_gpu_pool import is_gpu_routed_tool
                if is_gpu_routed_tool(name, args):
                    with self._lock:
                        if self.parked:
                            self._wake_locked()
                        transfer_path, scene_digest = self._prepare_gpu_transfer_locked()
                    ans = self.gpu_pool.execute(
                        self.session_id, name, args, scene_blend_path=transfer_path, scene_digest=scene_digest,
                        job_dir=self.session_dir, from_agent=bool(from_agent), timeout=self.job_timeout,
                    )
                else:
                    ans = self._call_worker("session_tool", {"tool": name, "arguments": args, "from_agent": bool(from_agent)},
                                            check_rss=is_mutating_tool(name))
                    if ans.get("ok") and is_mutating_tool(name):
                        with self._lock: self._scene_gen += 1
            else:
                tp = {"tool": name, "arguments": args, "from_agent": bool(from_agent), **({"max_still_seconds": max(30.0, float(self.job_timeout) - 60.0)} if name == "angelo_job_start" else {})}
                ans = self._call_worker("session_tool", tp, check_rss=is_mutating_tool(name))
                if ans.get("ok") and is_mutating_tool(name):
                    with self._lock: self._scene_gen += 1
            self._emit_event("tool_result", {"tool": name, "ok": bool(ans.get("ok"))})
            if refresh_preview and self.preview is not None and ans.get("ok") and is_mutating_tool(name):
                self.refresh_preview(force=True)
            return ans
        finally:
            self._end_op()

    def state(self):
        return self.scene_state()

    def chat(self, prompt, *, model="", timeout=DEFAULT_TURN_TIMEOUT, agent_token=""):
        """Run one prompt-driven Codex agent turn against this session's scene & live preview."""
        if not self.enable_agent or self.codex_runtime is None:
            raise RuntimeError("Agent mode is disabled for this session; use direct tool endpoints instead")
        prompt_str = str(prompt or "")
        if not prompt_str.strip():
            raise ValueError("Prompt must not be empty")
        if len(prompt_str) > MAX_PROMPT_CHARS:
            raise ValueError(f"Prompt exceeds maximum length ({MAX_PROMPT_CHARS} chars)")
        if not self._turn_lock.acquire(blocking=False):
            raise SessionBusyError("Session already has a chat turn in progress")
        self._begin_op()
        try:
            with _transfer.agent_turn_scope(self, agent_token) as slot_mp:
                with self._lock:
                    if self.parked:
                        self._wake_locked()
                    cur_tid, cur_gen = self.thread_id, self._thread_gen
                    caps = getattr(self.worker, "ready_info", {}) or {}
                    hist_copy = list(self.history)
                include_view = "BLENDER_EEVEE" in (caps.get("render_engines") or ()) or self.gpu_pool is not None
                eff_instructions = HEADLESS_SYSTEM_INSTRUCTIONS
                if not cur_tid and hist_copy:
                    digest_txt = _transfer.format_history_digest(hist_copy)
                    if digest_txt:
                        eff_instructions = f"{HEADLESS_SYSTEM_INSTRUCTIONS}\n\n{digest_txt}"
                tid, gen, _resumed = self.codex_runtime.ensure_thread(
                    thread_id=cur_tid, thread_gen=cur_gen, cwd=str(self.session_dir),
                    instructions=eff_instructions,
                    tools=headless_dynamic_tools(include_view=include_view),
                    model=model or None, model_provider=slot_mp,
                )
                with self._state_lock:
                    self.thread_id, self._thread_gen = tid, gen
                self._emit_event("turn_start", {"prompt": prompt_str[:512]})
                from . import agent_macro_recorder
                agent_macro_recorder.begin_turn(self.session_id, prompt=prompt_str)
                tool_calls = []

                def _on_tool(tool_name, args, cancelled_ev):
                    if cancelled_ev.is_set():
                        return tool_result_to_codex_content({"ok": False, "error": "Turn cancelled"})
                    self._emit_event("tool_call", {"tool": tool_name})
                    res = self.run_tool(tool_name, args, refresh_preview=True, from_agent=True)
                    agent_macro_recorder.record_verified_call(self.session_id, tool_name, args, res, prompt=prompt_str)
                    tool_calls.append({"tool": tool_name, "ok": bool(res.get("ok"))})
                    return tool_result_to_codex_content(res)

                turn = self.codex_runtime.run_turn(
                    tid, prompt_str, thread_gen=gen, on_tool=_on_tool,
                    on_delta=lambda chunk: self._emit_event("delta", {"text": chunk}), timeout=timeout,
                )
            if self.preview is not None:
                self.refresh_preview(force=bool(tool_calls))
            entry = {
                "prompt": prompt_str[:1024], "reply": str(turn.get("reply") or "")[:4096],
                "tool_calls": tool_calls, "ts": time.time(),
            }
            with self._state_lock:
                self.turn_count += 1
                self.history.append(entry)
                if len(self.history) > MAX_HISTORY_TURNS:
                    self.history = self.history[-MAX_HISTORY_TURNS:]
            self._emit_event("turn_end", {
                "ok": bool(turn.get("ok")), "reply": str(turn.get("reply") or "")[:512], "tool_calls": len(tool_calls),
            })
            return {
                "ok": bool(turn.get("ok")), "session_id": self.session_id,
                "reply": turn.get("reply", ""), "tool_calls": tool_calls,
                "preview_url": self.preview_url(), "error": turn.get("error"),
            }
        except Exception as exc:
            self._emit_event("turn_error", {"error": str(exc)[:512]})
            raise
        finally:
            self._end_op()
            self._turn_lock.release()

    def save(self, output_path="session.blend"):
        return self.save_blend(output_path=output_path)

    def save_blend(self, output_path="session.blend"):
        self._begin_op()
        try:
            return self._call_worker("session_save", {"output_path": str(output_path or "session.blend")})
        finally:
            self._end_op()

    def export(self, export_format="GLB", output_path=None, *, target=None, selection_only=False):
        self._begin_op()
        try:
            payload = {"export_format": str(export_format or ("AUTO" if target else "GLB"))}
            if output_path:
                payload["output_path"] = str(output_path)
            if target:
                payload["target"] = str(target)
            if selection_only:
                payload["selection_only"] = True
            return self._call_worker("session_export", payload)
        finally:
            self._end_op()

    def preview_url(self):
        if self.preview is None or self.preview.closed:
            return None
        if isinstance(self.preview, LocalHeadlessPreview):
            return self.preview.url
        return f"/v1/preview/{self.preview.token}/"

    def stream_sse(self, target, *, timeout=None, max_wait_s=60.0, last_event_id=0):
        _transfer.stream_sse(self, target, timeout=timeout, max_wait_s=max_wait_s, last_event_id=last_event_id)

    def summary(self):
        return self.status()

    def status(self):
        with self._state_lock:
            worker, preview, closed = self.worker, self.preview, self._closed
            parked, parked_at, parked_bytes = self.parked, self.parked_at, self.parked_bytes
            park_count, wake_count, turns = self.park_count, self.wake_count, self.turn_count
            active_ops, rss_recycles, lifecycle = self._active_ops, self.rss_recycles, self._lifecycle
        rss, alive = None, False
        if worker is not None:
            alive = bool(worker.alive)
            rss_fn = getattr(worker, "rss_mb", None)
            rss = rss_fn() if callable(rss_fn) else None
        prev_open = preview is not None and not preview.closed
        state = "closed" if closed else (
            lifecycle if lifecycle in {"waking", "parking"} else (
                "parked" if parked else ("running" if alive else "stopped")
            )
        )
        return {
            "session_id": self.session_id, "alive": alive, "state": state,
            "cpu_only": self.cpu_only, "gpu_isolated": self.gpu_pool is not None and self.cpu_only,
            "parked": parked, "parked_at": parked_at, "parked_bytes": parked_bytes,
            "park_count": park_count, "wake_count": wake_count,
            "agent_enabled": self.enable_agent, "preview_enabled": prev_open,
            "preview_url": self.preview_url(), "preview_token": preview.token if prev_open else None,
            "preview_version": preview.version if prev_open else 0,
            "turns": turns, "active_ops": active_ops, "rss_recycles": rss_recycles,
            "worker_rss_mb": rss, "session_dir": str(self.session_dir), "created_at": self.created_at,
        }

    def close(self, *, remove_workspace=None, remove_parked=True):
        with self._state_lock:
            if self._closed:
                return
            self._closed, self._lifecycle = True, "closed"
            self.parked, self.parked_bytes = False, 0
            worker, self.worker = self.worker, None
            preview, self.preview = self.preview, None
        with self._event_cond:
            self._event_cond.notify_all()
        if self.gpu_pool is not None:
            self.gpu_pool.release_session(self.session_id)
        _transfer.release_gateway_slot(self)
        import sys
        hooks_mod = sys.modules.get(f"{__package__}.agent_auto_qa_hooks")
        if hooks_mod is not None and hasattr(hooks_mod, "clear"):
            try:
                hooks_mod.clear(str(self.session_dir))
                hooks_mod.clear(self.session_id)
            except Exception:  # noqa: BLE001
                pass
        for obj in (preview, worker):
            if obj is not None:
                try:
                    obj.close()
                except Exception:  # noqa: BLE001
                    pass
        if remove_parked:
            owned_paths.remove_tree(self._park_dir())
        if self._cleanup_dir if remove_workspace is None else bool(remove_workspace):
            owned_paths.remove_tree(self.session_dir)
