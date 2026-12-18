# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One stateful headless 3D session: Blender worker + optional Three.js preview + optional Codex."""

import json
from pathlib import Path
import threading
import time

from . import owned_paths
from .headless_preview import HeadlessPreviewSite, LocalHeadlessPreview
from .server_codex_spec import (
    DEFAULT_TURN_TIMEOUT,
    HEADLESS_SYSTEM_INSTRUCTIONS,
    MAX_HISTORY_TURNS,
    MAX_PROMPT_CHARS,
    headless_dynamic_tools,
)
from .server_pool import (
    DEFAULT_JOB_TIMEOUT,
    DEFAULT_MAX_WORKER_RSS_MB,
    DEFAULT_READY_TIMEOUT,
    WarmServerWorker,
    default_headless_script,
)

_BASE_MUTATING_TOOLS = frozenset({
    "angelo_scene_program", "angelo_create_cube", "angelo_set_transform",
    "angelo_apply_batch", "angelo_apply_recipe",
    "angelo_cloth_sim", "cloth_sim", "angelo_mesh_to_hair", "mesh_to_hair",
    "angelo_batch_rig_export", "batch_rig_export",
    "angelo_session_reset", "angelo_session_load",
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
    images = []
    if isinstance(result_dict, dict):
        if isinstance(result_dict.get("images_b64"), list):
            images.extend(str(x) for x in result_dict["images_b64"] if x)
        elif result_dict.get("png_b64"):
            images.append(str(result_dict["png_b64"]))
    trimmed = dict(result_dict) if isinstance(result_dict, dict) else {"value": result_dict}
    trimmed.pop("png_b64", None)
    trimmed.pop("images_b64", None)
    text = json.dumps(trimmed, ensure_ascii=False)
    if len(text) > 32000:
        text = text[:32000] + "... (truncated)"
    items = [{"type": "inputText", "text": text}]
    for b64 in images[:6]:
        items.append({"type": "inputImage", "imageUrl": f"data:image/png;base64,{b64}"})
    ok = bool(trimmed.get("ok", True)) and not trimmed.get("error")
    return {"contentItems": items, "success": ok}


class HeadlessSession:
    """One stateful headless 3D session: Blender worker + optional Three.js preview + optional Codex."""

    def __init__(self, session_id, *, binary, workspace_root, script=None, allowed_input_roots=(),
                 max_rss_mb=DEFAULT_MAX_WORKER_RSS_MB, hard_rss_mb=0, ready_timeout=DEFAULT_READY_TIMEOUT,
                 job_timeout=DEFAULT_JOB_TIMEOUT, enable_agent=True, enable_preview=True,
                 preview_mode="server", local_preview=None, codex_runtime=None,
                 worker_factory=WarmServerWorker, cleanup_dir=True):
        self.session_id = str(session_id)
        self.binary = Path(binary)
        self.script = Path(script) if script else default_headless_script()
        self.workspace_root = Path(workspace_root).resolve()
        self.session_dir = (self.workspace_root / f"session-{self.session_id}").resolve()
        self.session_dir.mkdir(parents=True, exist_ok=True)
        owned_paths.own(self.session_dir)
        self.allowed_input_roots = tuple(allowed_input_roots)
        self.max_rss_mb = float(max_rss_mb or 0.0)
        self.hard_rss_mb = max(0.0, float(hard_rss_mb or 0.0))
        self.ready_timeout = float(ready_timeout)
        self.job_timeout = float(job_timeout)
        self.enable_agent = bool(enable_agent)
        self.enable_preview = bool(enable_preview)
        self.preview_mode = "local" if local_preview else str(preview_mode or "server")
        self.codex_runtime = codex_runtime
        self._worker_factory = worker_factory
        self._cleanup_dir = bool(cleanup_dir)
        self.worker = None
        self.preview = None
        self.thread_id = None
        self._thread_gen = 0
        self.created_at = time.time()
        self.last_used = time.monotonic()
        self._lock = threading.RLock()
        self._turn_lock = threading.Lock()
        self._active_ops = 0
        self._event_cond = threading.Condition()
        self._events = []
        self._event_seq = 0
        self._event_base = 0
        self.history = []
        self.turn_count = 0
        self.rss_recycles = 0
        self._worker_seq = 1
        self._closed = False

    @property
    def active_ops(self):
        with self._lock:
            return self._active_ops

    def _begin_op(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("Session is closed")
            self._active_ops += 1
            self.last_used = time.monotonic()

    def _end_op(self):
        with self._lock:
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
        return self._worker_factory(wid, self.binary, self.script, self.workspace_root, **kwargs)

    def start(self, *, initial_payload=None, input_blend=None, blend_b64=None, input_glb=None, glb_b64=None):
        """Boot the stateful Blender worker, verify initial load, and publish initial preview."""
        try:
            self.worker = self._make_worker()
            self.worker.start()
            if self.enable_preview:
                self.preview = (
                    LocalHeadlessPreview()
                    if self.preview_mode == "local"
                    else HeadlessPreviewSite(session_id=self.session_id)
                )
            init_dict = dict(initial_payload) if isinstance(initial_payload, dict) else {}
            for k, v in (("input_blend", input_blend), ("blend_b64", blend_b64),
                         ("input_glb", input_glb), ("glb_b64", glb_b64)):
                if v and not init_dict.get(k):
                    init_dict[k] = str(v)
            load_payload = {
                k: str(init_dict[k])
                for k in ("input_blend", "blend_b64", "input_glb", "glb_b64")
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
        """Enforce ``max_rss_mb`` on stateful workers by checkpointing and transparently recycling."""
        if self._closed or self.worker is None:
            return
        if not self.worker.alive:
            self._closed = True
            return
        if self.max_rss_mb <= 0.0:
            return
        rss_fn = getattr(self.worker, "rss_mb", None)
        rss = rss_fn() if callable(rss_fn) else None
        if rss is None or rss <= self.max_rss_mb:
            return
        ckpt_rel = "_rss_checkpoint.blend"
        saved = self.worker.call(
            "session_save", payload={"output_path": ckpt_rel},
            job_id=self.session_id, job_dir=str(self.session_dir), timeout=self.job_timeout,
        )
        if not isinstance(saved, dict) or not saved.get("ok"):
            return
        ckpt_path = self.session_dir / ckpt_rel
        old_worker = self.worker
        fresh = self._make_worker()
        try:
            fresh.start()
            reloaded = fresh.call(
                "session_load", payload={"input_blend": ckpt_rel},
                job_id=self.session_id, job_dir=str(self.session_dir), timeout=self.job_timeout,
            )
            if not isinstance(reloaded, dict) or not reloaded.get("ok"):
                raise RuntimeError("Failed to reload RSS checkpoint")
            self.worker = fresh
            self.rss_recycles += 1
            old_worker.close()
        except Exception:  # noqa: BLE001
            fresh.close()
        finally:
            try:
                ckpt_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _call_worker(self, op, payload=None, *, timeout=None, check_rss=False):
        with self._lock:
            if self._closed or self.worker is None:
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
            elif name == "angelo_session_load":
                if from_agent:
                    raise ValueError("Agent may not invoke angelo_session_load directly")
                ans = self._call_worker("session_load", args)
            else:
                ans = self._call_worker(
                    "session_tool",
                    {"tool": name, "arguments": args, "from_agent": bool(from_agent)},
                    check_rss=is_mutating_tool(name),
                )
            self._emit_event("tool_result", {"tool": name, "ok": bool(ans.get("ok"))})
            if refresh_preview and self.preview is not None and ans.get("ok") and is_mutating_tool(name):
                self.refresh_preview(force=True)
            return ans
        finally:
            self._end_op()

    def state(self):
        return self.scene_state()

    def chat(self, prompt, *, model="", timeout=DEFAULT_TURN_TIMEOUT):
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
            with self._lock:
                cur_tid, cur_gen = self.thread_id, self._thread_gen
                caps = getattr(self.worker, "ready_info", {}) or {}
            include_view = "BLENDER_EEVEE" in (caps.get("render_engines") or ())
            tid, gen, _resumed = self.codex_runtime.ensure_thread(
                thread_id=cur_tid, thread_gen=cur_gen, cwd=str(self.session_dir),
                instructions=HEADLESS_SYSTEM_INSTRUCTIONS,
                tools=headless_dynamic_tools(include_view=include_view),
                model=model or None,
            )
            with self._lock:
                self.thread_id, self._thread_gen = tid, gen
            self._emit_event("turn_start", {"prompt": prompt_str[:512]})
            tool_calls = []

            def _on_tool(tool_name, args, cancelled_ev):
                if cancelled_ev.is_set():
                    return tool_result_to_codex_content({"ok": False, "error": "Turn cancelled"})
                self._emit_event("tool_call", {"tool": tool_name})
                res = self.run_tool(tool_name, args, refresh_preview=True, from_agent=True)
                tool_calls.append({"tool": tool_name, "ok": bool(res.get("ok"))})
                return tool_result_to_codex_content(res)

            def _on_delta(chunk):
                self._emit_event("delta", {"text": chunk})

            turn = self.codex_runtime.run_turn(
                tid, prompt_str, thread_gen=gen,
                on_tool=_on_tool, on_delta=_on_delta, timeout=timeout,
            )
            if self.preview is not None:
                self.refresh_preview(force=bool(tool_calls))
            entry = {
                "prompt": prompt_str[:1024], "reply": str(turn.get("reply") or "")[:4096],
                "tool_calls": tool_calls, "ts": time.time(),
            }
            with self._lock:
                self.turn_count += 1
                self.history.append(entry)
                if len(self.history) > MAX_HISTORY_TURNS:
                    self.history = self.history[-MAX_HISTORY_TURNS:]
            self._emit_event("turn_end", {
                "ok": bool(turn.get("ok")), "reply": str(turn.get("reply") or "")[:512],
                "tool_calls": len(tool_calls),
            })
            return {
                "ok": bool(turn.get("ok")), "session_id": self.session_id,
                "reply": turn.get("reply", ""), "tool_calls": tool_calls,
                "preview_url": self.preview_url(), "error": turn.get("error"),
            }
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
        """Stream session chat/tool/preview events over SSE using monotonic sequence cursors."""
        eff_wait = float(max_wait_s if timeout is None else timeout)
        if hasattr(target, "send_response") and hasattr(target, "wfile"):
            target.close_connection = True
            target.send_response(200)
            target.send_header("Content-Type", "text/event-stream; charset=utf-8")
            target.send_header("Cache-Control", "no-store")
            target.send_header("Connection", "close")
            target.end_headers()
            wfile = target.wfile
        else:
            wfile = target
        cursor = max(0, int(last_event_id or 0))
        deadline = time.monotonic() + eff_wait
        try:
            while not self._closed and time.monotonic() < deadline:
                with self._event_cond:
                    start_idx = max(0, cursor - self._event_base)
                    batch = self._events[start_idx:]
                    if not batch and not self._closed:
                        remaining = max(0.05, min(15.0, deadline - time.monotonic()))
                        self._event_cond.wait(timeout=remaining)
                        start_idx = max(0, cursor - self._event_base)
                        batch = self._events[start_idx:]
                if batch:
                    for ev in batch:
                        payload = json.dumps(ev, ensure_ascii=False).encode("utf-8")
                        wfile.write(
                            f"id: {ev['seq']}\nevent: {ev['type']}\ndata: ".encode("utf-8") + payload + b"\n\n"
                        )
                        cursor = ev["seq"]
                    wfile.flush()
                else:
                    wfile.write(b": keep-alive\n\n")
                    wfile.flush()
            if self._closed:
                wfile.write(b"event: closed\ndata: {}\n\n")
                wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def summary(self):
        return self.status()

    def status(self):
        worker = self.worker
        rss = None
        alive = False
        if worker is not None:
            alive = bool(worker.alive)
            rss_fn = getattr(worker, "rss_mb", None)
            rss = rss_fn() if callable(rss_fn) else None
        return {
            "session_id": self.session_id, "alive": alive,
            "agent_enabled": self.enable_agent,
            "preview_enabled": self.preview is not None and not self.preview.closed,
            "preview_url": self.preview_url(),
            "preview_token": self.preview.token if (self.preview is not None and not self.preview.closed) else None,
            "preview_version": self.preview.version if (self.preview is not None and not self.preview.closed) else 0,
            "turns": self.turn_count, "active_ops": self._active_ops,
            "rss_recycles": self.rss_recycles, "worker_rss_mb": rss,
            "session_dir": str(self.session_dir), "created_at": self.created_at,
        }

    def close(self, *, remove_workspace=None):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            worker, self.worker = self.worker, None
            preview, self.preview = self.preview, None
        with self._event_cond:
            self._event_cond.notify_all()
        for obj in (preview, worker):
            if obj is not None:
                try:
                    obj.close()
                except Exception:  # noqa: BLE001
                    pass
        should_remove = self._cleanup_dir if remove_workspace is None else bool(remove_workspace)
        if should_remove:
            owned_paths.remove_tree(self.session_dir)
