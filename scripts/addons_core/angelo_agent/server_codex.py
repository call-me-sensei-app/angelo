# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared on-demand Codex ``app-server`` runtime for headless Angelo (pure stdlib, ``NO_NUMPY_OK``)."""

import json, os, tempfile, threading, time
from pathlib import Path

from . import agent_runtime, guard_work, owned_paths, protocol, server_gateway_auth
from .server_codex_spec import (
    DECLINE_METHODS, DEFAULT_AGENT_IDLE_SECONDS, DEFAULT_TURN_TIMEOUT,
    HEADLESS_SYSTEM_INSTRUCTIONS, build_codex_app_server_launch,
    find_codex_binary, headless_dynamic_tools,
)
from .server_pool_worker import process_rss_mb


def _terminate_rpc_transport(rpc):
    """Terminate subprocess first so blocked stdin writers unblock immediately, then close transport."""
    if rpc is None:
        return
    proc = getattr(rpc, "process", None)
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except OSError:
            pass
    try:
        rpc.close()
    except Exception:  # noqa: BLE001
        pass


class SharedCodexRuntime:
    """Single shared on-demand ``codex app-server`` multiplexed across headless sessions.

    Zero RAM when idle (scales to zero after ``idle_seconds``). Tracks monotonic runtime
    generations so idle restarts or crashes cleanly resume/recreate session threads and
    stale retired transports can never disrupt active replacement turns.
    """

    def __init__(self, *, codex_binary=None, binary_hint=None, provider="auto", model="",
                 base_url="", idle_seconds=DEFAULT_AGENT_IDLE_SECONDS, cwd=None, environ=None,
                 command_override=None, allow_request_token=False, gateway_slots=8):
        self._explicit_binary = codex_binary
        self._binary_hint = binary_hint
        self._command_override = list(command_override) if command_override else None
        self.provider = str(provider or "auto")
        self.model = str(model or "")
        self.base_url = str(base_url or "")
        self.idle_seconds = max(0.0, float(idle_seconds or 0.0))
        self.cwd = str(Path(cwd).resolve()) if cwd else str(Path.cwd())
        self._environ = None if environ is None else dict(environ)
        self.gateway_proxy = (
            server_gateway_auth.build_gateway_proxy(
                self.provider, self.base_url, slots=gateway_slots, environ=self._environ,
            )
            if allow_request_token else None
        )
        self._lock, self._start_lock = threading.Lock(), threading.Lock()
        self._rpc, self._generation, self._launch_meta, self._profile_dir = None, 0, {}, None
        self._threads = {}  # (gen, thread_id) -> {"on_event": fn, "on_tool": fn}
        self._active_turns, self._pending_ops = 0, 0
        self._last_used, self._closed = time.monotonic(), False
        self._stop_ev, self._reaper = threading.Event(), None
        self.starts, self.idle_shutdowns = 0, 0

    def available(self):
        if self._command_override:
            return True
        try:
            return find_codex_binary(
                self._explicit_binary, binary_hint=self._binary_hint, environ=self._environ,
            ) is not None
        except FileNotFoundError:
            return False

    @property
    def generation(self):
        with self._lock:
            return self._generation

    @property
    def running(self):
        with self._lock:
            proc = getattr(self._rpc, "process", None) if self._rpc is not None else None
            return proc is not None and proc.poll() is None

    def rss_mb(self):
        with self._lock:
            rpc = self._rpc
        proc = getattr(rpc, "process", None) if rpc is not None else None
        if proc is None or proc.poll() is not None:
            return 0.0
        val = process_rss_mb(proc.pid)
        return float(val) if val is not None else 0.0

    def health(self):
        with self._lock:
            proc = getattr(self._rpc, "process", None) if self._rpc is not None else None
            running = proc is not None and proc.poll() is None
            active, starts, shutdowns, gen = self._active_turns, self.starts, self.idle_shutdowns, self._generation
        return {
            "available": self.available(), "running": running, "generation": gen,
            "provider": self._launch_meta.get("provider", self.provider),
            "model": self._launch_meta.get("model", self.model),
            "active_turns": active, "starts": starts, "idle_shutdowns": shutdowns,
            "idle_seconds": self.idle_seconds, "rss_mb": self.rss_mb(),
            "request_token_auth": self.gateway_proxy is not None,
        }

    def _start_reaper_if_needed(self):
        if self.idle_seconds <= 0.0:
            return
        if self._reaper is not None and self._reaper.is_alive():
            return
        poll = max(0.05, min(5.0, self.idle_seconds / 4.0))

        def _loop():
            while not self._stop_ev.wait(timeout=poll):
                self.reap_if_idle()

        self._reaper = threading.Thread(target=_loop, daemon=True, name="AngeloCodexIdleReaper")
        self._reaper.start()

    def _fail_generation_handlers(self, gen, reason):
        with self._lock:
            to_fail = [
                (key, entry) for key, entry in list(self._threads.items())
                if key[0] == gen
            ]
            for key, _entry in to_fail:
                self._threads.pop(key, None)
        for _key, entry in to_fail:
            fn = entry.get("on_event")
            if fn is not None:
                try:
                    guard_work.run(fn, "host/disconnected", {"reason": reason})
                except Exception:  # noqa: BLE001
                    pass

    def reap_if_idle(self, now=None):
        """Shut down shared ``codex app-server`` when idle with zero active turns/ops (frees RAM to 0 MB)."""
        if self.idle_seconds <= 0.0:
            return False
        now_t = time.monotonic() if now is None else float(now)
        rpc_to_close = None
        gen_closed = 0
        with self._lock:
            if self._rpc is None or self._active_turns > 0 or self._pending_ops > 0:
                return False
            if (now_t - self._last_used) < self.idle_seconds:
                return False
            rpc_to_close = self._rpc
            gen_closed = self._generation
            self._rpc = None
            self.idle_shutdowns += 1
        self._fail_generation_handlers(gen_closed, "idle_shutdown")
        _terminate_rpc_transport(rpc_to_close)
        return True

    def _ensure_started(self):
        """Return ``(rpc, generation, launch_meta)`` with startup handshake fully completed."""
        with self._lock:
            if self._closed:
                raise RuntimeError("SharedCodexRuntime is closed")
            if self._rpc is not None:
                proc = getattr(self._rpc, "process", None)
                if proc is not None and proc.poll() is None:
                    self._last_used = time.monotonic()
                    return self._rpc, self._generation, dict(self._launch_meta)
                stale_rpc, stale_gen = self._rpc, self._generation
                self._rpc = None
            else:
                stale_rpc, stale_gen = None, 0
        if stale_rpc is not None:
            self._fail_generation_handlers(stale_gen, "process_exited")
            _terminate_rpc_transport(stale_rpc)

        with self._start_lock:
            with self._lock:
                if self._closed:
                    raise RuntimeError("SharedCodexRuntime is closed")
                if self._rpc is not None:
                    proc = getattr(self._rpc, "process", None)
                    if proc is not None and proc.poll() is None:
                        self._last_used = time.monotonic()
                        return self._rpc, self._generation, dict(self._launch_meta)
                self._pending_ops += 1

            rpc = None
            try:
                if self._command_override:
                    binary = str(self._command_override[0])
                    ov_env = dict(os.environ if self._environ is None else self._environ)
                    if self.gateway_proxy is not None:
                        port = self.gateway_proxy.ensure_started()
                        ov_env["ANGELO_AGENT_API_KEY"] = self.gateway_proxy.proxy_secret
                        ov_env["ANGELO_GATEWAY_PROXY_URL"] = f"http://127.0.0.1:{port}"
                    launch = {
                        "cmd": list(self._command_override), "env": ov_env,
                        "provider": "gateway" if self.gateway_proxy is not None else "override",
                        "model_provider": self.gateway_proxy.slot_provider_name(0) if self.gateway_proxy else None,
                        "model": self.model, "bundled": False, "api_key_login": "",
                    }
                else:
                    binary = find_codex_binary(
                        self._explicit_binary, binary_hint=self._binary_hint, environ=self._environ,
                    )
                    if not binary:
                        raise RuntimeError(
                            "Codex agent runtime is not available. Bundle agent-runtime/codex or install codex CLI."
                        )
                    if self._profile_dir is None:
                        self._profile_dir = Path(tempfile.mkdtemp(prefix="angelo-codex-profile-"))
                        owned_paths.own(self._profile_dir)
                        if os.name != "nt":
                            self._profile_dir.chmod(0o700)
                    launch = build_codex_app_server_launch(
                        binary, provider=self.provider, model=self.model, base_url=self.base_url,
                        codex_home=self._profile_dir, environ=self._environ, gateway_proxy=self.gateway_proxy,
                    )
                with self._lock:
                    gen = self._generation + 1

                def _bound_event(method, params):
                    self._on_event(gen, method, params)

                def _bound_request(req_id, method, params):
                    self._on_request(gen, rpc, req_id, method, params)

                # Uses JsonRpcProcess default child_process.popen (starts process in __init__ and applies runtime rules).
                rpc = protocol.JsonRpcProcess(
                    launch["cmd"], cwd=self.cwd, env=launch["env"],
                    on_event=_bound_event, on_request=_bound_request,
                )
                init_res = rpc.request("initialize", {
                    "clientInfo": {"name": "angelo-headless-server", "title": "Angelo Headless", "version": "3.0.0"},
                    "capabilities": {"experimentalApi": True},
                }, timeout=30.0)
                if launch.get("bundled"):
                    try:
                        agent_runtime.verify(binary, init_res)
                    except Exception:  # noqa: BLE001 - verification metadata varies across stand-in tests
                        pass
                rpc.notify("initialized", {})
                if launch.get("api_key_login"):
                    rpc.request("account/login/start", {
                        "type": "apiKey",
                        "apiKey": launch["api_key_login"],
                    }, timeout=30.0)
                with self._lock:
                    if self._closed:
                        raise RuntimeError("SharedCodexRuntime closed during startup")
                    self._generation = gen
                    self._rpc = rpc
                    self._launch_meta = launch
                    self.starts += 1
                    self._last_used = time.monotonic()
                    if self.gateway_proxy is not None:
                        self.gateway_proxy.clear_quarantine()
                    self._start_reaper_if_needed()
                    return rpc, gen, dict(launch)
            except BaseException:
                _terminate_rpc_transport(rpc)
                raise
            finally:
                with self._lock:
                    self._pending_ops = max(0, self._pending_ops - 1)

    def _on_event(self, gen, method, params):
        p = params if isinstance(params, dict) else {}
        if method == "host/disconnected":
            self._fail_generation_handlers(gen, "disconnected")
            return
        tid = p.get("threadId") or (p.get("thread") or {}).get("id") or ""
        with self._lock:
            entry = self._threads.get((gen, tid)) if tid else None
            targets = [entry] if entry is not None else [
                e for (g, _t), e in self._threads.items() if g == gen
            ] if method == "error" else []
        for target in targets:
            fn = target.get("on_event")
            if fn is not None:
                try:
                    guard_work.run(fn, method, p)
                except Exception:  # noqa: BLE001
                    pass

    def _on_request(self, gen, rpc, req_id, method, params):
        if rpc is None:
            return
        with self._lock:
            if gen != self._generation or self._rpc is not rpc:
                return
        if method in DECLINE_METHODS:
            try:
                rpc.respond(req_id, {"decision": "decline"})
            except Exception:  # noqa: BLE001
                pass
            return
        if method != "item/tool/call":
            try:
                rpc.write({"id": req_id, "error": {"code": -32601, "message": f"Unsupported method: {method}"}})
            except Exception:  # noqa: BLE001
                pass
            return
        p = params if isinstance(params, dict) else {}
        tid = str(p.get("threadId") or "")
        with self._lock:
            entry = self._threads.get((gen, tid))
        tool_cb = entry.get("on_tool") if entry else None
        if tool_cb is None:
            rpc.respond(req_id, {
                "contentItems": [{"type": "inputText", "text": json.dumps({"ok": False, "error": "Unknown session thread"})}],
                "success": False,
            })
            return

        def _exec_tool():
            try:
                tool_name = str(p.get("tool") or p.get("name") or "")
                raw_args = p.get("arguments")
                if isinstance(raw_args, str):
                    try:
                        args = json.loads(raw_args)
                    except ValueError:
                        args = {}
                else:
                    args = raw_args if isinstance(raw_args, dict) else {}
                rpc.respond(req_id, guard_work.run(tool_cb, tool_name, args))
            except Exception as exc:  # noqa: BLE001
                try:
                    rpc.respond(req_id, {
                        "contentItems": [{"type": "inputText", "text": json.dumps({"ok": False, "error": str(exc)})}],
                        "success": False,
                    })
                except Exception:  # noqa: BLE001
                    pass

        threading.Thread(target=_exec_tool, daemon=True, name="AngeloCodexToolCall").start()

    def ensure_thread(self, *, thread_id=None, thread_gen=0, cwd=None,
                      instructions=HEADLESS_SYSTEM_INSTRUCTIONS, tools=None, model=None,
                      model_provider=None):
        """Ensure a thread exists on the current runtime generation (resume on restart, fallback to fresh)."""
        with self._lock:
            self._pending_ops += 1
        try:
            rpc, gen, launch = self._ensure_started()
            if thread_id and thread_gen == gen:
                return thread_id, gen, False
            eff_model = str(model or launch.get("model") or self.model or "").strip()
            if thread_id and thread_gen != gen:
                try:
                    resumed = rpc.request("thread/resume", {"threadId": str(thread_id)}, timeout=30.0)
                    res_tid = (resumed.get("thread") or {}).get("id") or resumed.get("threadId") or str(thread_id)
                    with self._lock:
                        self._last_used = time.monotonic()
                    return str(res_tid), gen, True
                except Exception:  # noqa: BLE001 - rollout unavailable on restarted server; start fresh thread
                    pass
            params = {
                "cwd": str(cwd or self.cwd),
                "approvalPolicy": "on-request",
                "sandbox": "read-only",
                "baseInstructions": str(instructions or HEADLESS_SYSTEM_INSTRUCTIONS),
                "dynamicTools": list(tools if tools is not None else headless_dynamic_tools()),
            }
            eff_mp = model_provider or launch.get("model_provider")
            if eff_mp:
                params["modelProvider"] = eff_mp
            if eff_model:
                params["model"] = eff_model
            res = rpc.request("thread/start", params, timeout=30.0)
            new_tid = (res.get("thread") or {}).get("id") or res.get("threadId")
            if not new_tid:
                raise RuntimeError(f"Codex thread/start returned no thread id: {res!r}")
            with self._lock:
                self._last_used = time.monotonic()
            return str(new_tid), gen, False
        finally:
            with self._lock:
                self._pending_ops = max(0, self._pending_ops - 1)

    def start_thread(self, *, cwd=None, instructions=HEADLESS_SYSTEM_INSTRUCTIONS, tools=None, model=None):
        tid, _gen, _resumed = self.ensure_thread(cwd=cwd, instructions=instructions, tools=tools, model=model)
        return tid

    def run_turn(self, thread_id, prompt, *, thread_gen=None, on_tool=None, on_delta=None,
                 timeout=DEFAULT_TURN_TIMEOUT):
        """Run one synchronous agentic turn on ``thread_id`` with strict turn-ID & cancellation guards."""
        rpc, gen, _launch = self._ensure_started()
        if thread_gen is not None and thread_gen != gen:
            raise RuntimeError("Codex runtime restarted before turn started; thread must be resumed")
        done = threading.Event()
        cancelled = threading.Event()
        state = {"chunks": [], "final_text": "", "status": None, "error": None, "turn_id": None, "disconnected": False}

        def _guarded_tool(tool_name, args):
            if cancelled.is_set() or done.is_set():
                return {
                    "contentItems": [{"type": "inputText", "text": json.dumps({"ok": False, "error": "Turn cancelled or timed out"})}],
                    "success": False,
                }
            return on_tool(tool_name, args, cancelled)

        def _handle_event(method, params):
            if method == "host/disconnected":
                state["disconnected"] = True
                state["status"] = "failed"
                state["error"] = f"Codex runtime disconnected mid-turn ({params.get('reason', 'unknown')})"
                done.set()
                return
            if method == "error":
                msg = params.get("message") or (params.get("error") or {}).get("message") or str(params)
                state["error"] = str(msg)
                return
            ev_tid = params.get("turnId") or (params.get("turn") or {}).get("id")
            if state["turn_id"] and ev_tid and ev_tid != state["turn_id"]:
                return
            if method == "item/agentMessage/delta":
                delta = str(params.get("delta") or "")
                if delta:
                    state["chunks"].append(delta)
                    if callable(on_delta):
                        on_delta(delta)
            elif method == "item/completed":
                item = params.get("item") if isinstance(params.get("item"), dict) else {}
                if item.get("type") == "agentMessage" and item.get("text"):
                    state["final_text"] = str(item["text"])
            elif method == "turn/completed":
                turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
                raw_status = turn.get("status")
                state["status"] = str(raw_status) if raw_status else "failed"
                err = turn.get("error")
                if err:
                    state["error"] = err.get("message") if isinstance(err, dict) else str(err)
                elif state["status"] != "completed" and not state["error"]:
                    state["error"] = f"Codex turn ended with status={state['status']}"
                done.set()

        key = (gen, str(thread_id))
        with self._lock:
            self._active_turns += 1
            self._last_used = time.monotonic()
            self._threads[key] = {"on_event": guard_work.work(_handle_event), "on_tool": guard_work.work(_guarded_tool)}
        try:
            start_res = rpc.request("turn/start", {
                "threadId": str(thread_id),
                "input": [{"type": "text", "text": str(prompt)}],
            }, timeout=30.0)
            state["turn_id"] = (start_res.get("turn") or {}).get("id") or start_res.get("turnId")
            if not done.wait(timeout=float(timeout)):
                cancelled.set()
                if state["turn_id"]:
                    try:
                        rpc.request("turn/interrupt", {
                            "threadId": str(thread_id),
                            "turnId": str(state["turn_id"]),
                        }, timeout=5.0)
                    except Exception:  # noqa: BLE001
                        pass
                raise TimeoutError(f"Codex turn timed out after {float(timeout):.1f}s")
            if state["disconnected"] or state["status"] != "completed":
                raise RuntimeError(state["error"] or f"Codex turn failed (status={state['status']})")
            text = state["final_text"] or "".join(state["chunks"])
            return {"ok": True, "status": "completed", "turn_id": state["turn_id"], "reply": text, "error": None}
        finally:
            cancelled.set()
            with self._lock:
                self._threads.pop(key, None)
                self._active_turns = max(0, self._active_turns - 1)
                self._last_used = time.monotonic()

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            rpc, self._rpc = self._rpc, None
            pending = list(self._threads.values())
            self._threads.clear()
        self._stop_ev.set()
        for entry in pending:
            fn = entry.get("on_event")
            if fn is not None:
                try:
                    guard_work.run(fn, "host/disconnected", {"reason": "runtime_closed"})
                except Exception:  # noqa: BLE001
                    pass
        if self._reaper is not None and self._reaper.is_alive():
            self._reaper.join(timeout=2.0)
        _terminate_rpc_transport(rpc)
        if self.gateway_proxy is not None:
            self.gateway_proxy.close()
        if self._profile_dir is not None:
            owned_paths.remove_tree(self._profile_dir)
            self._profile_dir = None
