# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Out-of-process Unreal Engine 5.9 ``-AgentEditor`` JSON-RPC 2.0 render session manager.

Standard library only; no ``bpy`` and no network sockets (uses stdin/stdout pipes with the
``AGENT_RPC:`` prefix defined by ``call-me-sensei-app/unreal-engine``). Contract: doc/angelo/unreal_render.rst.
"""

import atexit
from collections import deque
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import owned_paths, unreal_render_io as uio, unreal_render_math as umath

MAX_LOG_LINES = 200
DEFAULT_READY_TIMEOUT = 600.0
DEFAULT_RPC_TIMEOUT = 120.0


def _effective_ready_timeout(ready_timeout):
    raw = os.environ.get("ANGELO_UNREAL_READY_TIMEOUT", "").strip()
    if raw:
        try:
            return max(1.0, float(raw))
        except ValueError:
            pass
    return max(1.0, float(ready_timeout))


def resolve_material_override_map(raw):
    """Parse an already-resolved ``material_override_map`` dict or inline JSON object (never reads disk)."""
    if not raw:
        return {}
    data = raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text or not text.startswith("{"):
            return {}
        try:
            data = json.loads(text)
        except ValueError:
            return {}
    elif not isinstance(raw, dict):
        return {}
    return {str(k).strip(): str(v).strip() for k, v in data.items() if str(k).strip() and str(v).strip()} if isinstance(data, dict) else {}


class UnrealRenderError(RuntimeError):
    """Actionable failure starting, communicating with, or capturing from the UE 5.9 worker."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class UnrealRenderSession:
    """Manages one warm Unreal 5.9 ``-AgentEditor`` subprocess over JSON-RPC 2.0 stdin/stdout pipes."""

    def __init__(self, *, bridge_source=None, base_dir=None, platform=None):
        self._bridge_source, self._base_dir, self._platform = bridge_source, base_dir, umath.platform_key(platform)
        self._lock, self._start_lock = threading.RLock(), threading.Lock()
        self._capture_lock, self._rpc_lock = threading.Lock(), threading.Lock()
        self._proc, self._stdout_thread, self._stderr_thread = None, None, None
        self._logs, self._pending, self._next_id = deque(maxlen=MAX_LOG_LINES), {}, 1
        self._ready_event, self._ready_info = threading.Event(), {}
        self._launch_signature, self._workspace, self._exported_geo_hash = None, None, ""
        self._geo_hash, self._delta_hash, self._look_key = "", "", None
        self._quality_key, self._view_mode, self._viewport_res = None, None, None
        self._last_error, self._state = "", "stopped"

    @property
    def workspace(self):
        with self._lock:
            return dict(self._workspace) if self._workspace else None

    def status_snapshot(self):
        """Lightweight non-blocking status dictionary for UI panels and diagnostics."""
        with self._lock:
            alive = self._proc is not None and self._proc.poll() is None
            return {
                "state": self._state if alive or self._state != "ready" else "stopped",
                "alive": alive,
                "pid": self._proc.pid if alive else None,
                "executable": self._launch_signature[0] if self._launch_signature else "",
                "viewport_size": list(self._viewport_res) if self._viewport_res else None,
                "ready_info": dict(self._ready_info),
                "last_error": self._last_error,
            }

    def recent_logs(self, limit=30):
        with self._lock:
            return list(self._logs)[-max(1, int(limit)):]

    def is_running(self):
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def needs_glb_export(self, geo_hash, glb_path=""):
        """Return True if ``geo_hash`` has not yet been exported into the active scratch workspace."""
        with self._lock:
            if not geo_hash:
                return False
            if self._exported_geo_hash == geo_hash and (not glb_path or Path(glb_path).is_file()):
                return False
            return True

    def mark_glb_exported(self, geo_hash):
        with self._lock:
            self._exported_geo_hash = str(geo_hash or "")

    def ensure_workspace(self):
        with self._lock:
            if self._workspace is None or not Path(self._workspace["root"]).is_dir():
                self._workspace = uio.prepare_scratch_workspace(self._bridge_source, self._base_dir)
                self._exported_geo_hash = ""
            return dict(self._workspace)

    def ensure_started(self, *, executable, project_path="", width=960, height=540, low_memory=True,
                       texture_pool_mb=1024, rhi="AUTO", ready_timeout=DEFAULT_READY_TIMEOUT):
        """Start or reuse a warm ``-AgentEditor`` worker matching the requested launch settings."""
        with self._start_lock:
            return self._ensure_started_locked(
                executable=executable, project_path=project_path, width=width, height=height,
                low_memory=low_memory, texture_pool_mb=texture_pool_mb, rhi=rhi, ready_timeout=ready_timeout,
            )

    def _ensure_started_locked(self, *, executable, project_path="", width=960, height=540, low_memory=True,
                               texture_pool_mb=1024, rhi="AUTO", ready_timeout=DEFAULT_READY_TIMEOUT):
        ws = self.ensure_workspace()
        effective_project = project_path.strip() if isinstance(project_path, str) and project_path.strip() else ws["project"]
        sig = (str(executable), effective_project, bool(low_memory), int(texture_pool_mb), str(rhi).upper())
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._launch_signature == sig:
                if self._ready_event.is_set():
                    return dict(self._ready_info)
        self.stop(keep_workspace=True)
        ws = self.ensure_workspace()
        effective_project = project_path.strip() if isinstance(project_path, str) and project_path.strip() else ws["project"]
        ddc_override = os.environ.get("ANGELO_UNREAL_DDC_PATH", "").strip()
        argv = umath.build_launch_args(
            executable, effective_project, width=width, height=height, low_memory=low_memory,
            texture_pool_mb=texture_pool_mb, rhi=rhi, ddc_path=ddc_override,
            log_path=ws.get("log", ""), platform=self._platform,
        )
        popen_kwargs = {
            "stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
            "text": True, "encoding": "utf-8", "errors": "replace", "bufsize": 1, "shell": False,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            popen_kwargs["start_new_session"] = True
        with self._lock:
            self._logs.clear(); self._pending.clear(); self._ready_event.clear()
            self._ready_info, self._last_error, self._state = {}, "", "starting"
            self._geo_hash, self._delta_hash, self._look_key = "", "", None
            self._quality_key, self._view_mode, self._viewport_res = None, None, (int(width), int(height))
            try:
                owned_paths.require_runnable(argv[0])
            except PermissionError as error:
                self._state, self._last_error = "error", str(error)
                raise
            try:
                proc = subprocess.Popen(argv, **popen_kwargs)
            except OSError as error:
                self._state, self._last_error = "error", f"Could not launch Unreal 5.9 worker: {error}"
                raise UnrealRenderError(self._last_error) from error
            self._proc, self._launch_signature = proc, sig
            self._stdout_thread = threading.Thread(target=self._read_stdout, args=(proc,), daemon=True, name="AngeloUE59Stdout")
            self._stderr_thread = threading.Thread(target=self._read_stderr, args=(proc,), daemon=True, name="AngeloUE59Stderr")
            self._stdout_thread.start(); self._stderr_thread.start()

        effective_timeout = _effective_ready_timeout(ready_timeout)
        deadline = time.monotonic() + effective_timeout
        while not self._ready_event.wait(timeout=0.1):
            if proc.poll() is not None:
                tail = self._tail_log_file(ws.get("log", "")) or " | ".join(self.recent_logs(6))
                msg = f"Unreal 5.9 worker exited before becoming ready (code {proc.returncode})."
                if tail:
                    msg += f" Log: {tail}"
                with self._lock:
                    self._state = "error"
                    self._last_error = msg
                raise UnrealRenderError(msg)
            if time.monotonic() >= deadline:
                tail = self._tail_log_file(ws.get("log", "")) or " | ".join(self.recent_logs(6))
                self.stop(keep_workspace=True)
                msg = f"Timed out waiting {effective_timeout:.0f}s for Unreal 5.9 AgentEditor ready notification."
                if tail:
                    msg += f" Log: {tail}"
                with self._lock:
                    self._state = "error"
                    self._last_error = msg
                raise UnrealRenderError(msg)
        with self._lock:
            self._state = "ready"
            return dict(self._ready_info)

    @staticmethod
    def _tail_log_file(path, lines=6):
        if not path:
            return ""
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
            return " | ".join(line.strip() for line in text[-lines:] if line.strip())
        except OSError:
            return ""

    def _read_stderr(self, proc):
        stream = proc.stderr
        if stream is None:
            return
        try:
            for line in stream:
                text = line.rstrip("\r\n")
                if text:
                    with self._lock:
                        self._logs.append("[stderr] " + text)
        except OSError:
            pass

    def _read_stdout(self, proc):
        stream = proc.stdout
        if stream is None:
            return
        prefix = umath.RPC_PREFIX
        try:
            for line in stream:
                text = line.rstrip("\r\n")
                if not text:
                    continue
                if text.startswith(prefix):
                    self._handle_rpc_line(text[len(prefix):])
                else:
                    with self._lock:
                        self._logs.append(text)
        except OSError:
            pass
        finally:
            self._fail_pending("Unreal 5.9 worker closed its output stream unexpectedly.")

    def _handle_rpc_line(self, raw_json):
        try:
            msg = json.loads(raw_json)
        except ValueError:
            with self._lock:
                self._logs.append("[bad-rpc] " + raw_json[:200])
            return
        if not isinstance(msg, dict):
            return
        if msg.get("method") == "agent/ready":
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            with self._lock:
                self._ready_info = params
                vp = params.get("viewport_size")
                if isinstance(vp, list) and len(vp) == 2:
                    self._viewport_res = (int(vp[0]), int(vp[1]))
            self._ready_event.set()
            return
        req_id = msg.get("id")
        if req_id is None:
            return
        with self._lock:
            slot = self._pending.pop(req_id, None)
        if slot is not None:
            event, box = slot
            box["response"] = msg
            event.set()

    def _fail_pending(self, reason):
        with self._lock:
            pending = list(self._pending.values())
            self._pending.clear()
            if self._state == "ready":
                self._state = "stopped"
        for event, box in pending:
            box["error"] = reason
            event.set()

    def call(self, method, params=None, timeout=DEFAULT_RPC_TIMEOUT):
        """Invoke one JSON-RPC 2.0 method on the running ``-AgentEditor`` worker."""
        with self._rpc_lock:
            with self._lock:
                proc = self._proc
                if proc is None or proc.poll() is not None or proc.stdin is None:
                    raise UnrealRenderError("Unreal 5.9 worker is not running.")
                req_id = self._next_id
                self._next_id += 1
                event = threading.Event()
                box = {}
                self._pending[req_id] = (event, box)
                line = json.dumps(
                    {"jsonrpc": "2.0", "id": req_id, "method": str(method), "params": params or {}},
                    ensure_ascii=False, separators=(",", ":"),
                ) + "\n"
            try:
                proc.stdin.write(line)
                proc.stdin.flush()
            except OSError as error:
                with self._lock:
                    self._pending.pop(req_id, None)
                raise UnrealRenderError(f"Failed sending '{method}' to Unreal 5.9 worker: {error}") from error
            if not event.wait(timeout=max(0.5, float(timeout))):
                with self._lock:
                    self._pending.pop(req_id, None)
                raise UnrealRenderError(f"Unreal 5.9 RPC '{method}' timed out after {timeout:.1f}s.")
            if "error" in box:
                raise UnrealRenderError(box["error"])
            resp = box.get("response", {})
            if "error" in resp and isinstance(resp["error"], dict):
                err = resp["error"]
                raise UnrealRenderError(
                    str(err.get("message") or f"Unreal 5.9 RPC '{method}' failed"),
                    code=err.get("code"),
                )
            return resp.get("result", {})

    def _run_bridge_command(self, action, payload, timeout=DEFAULT_RPC_TIMEOUT):
        """Invoke ``angelo_render_bridge.py`` via ``exec`` passing parameters through a JSON file."""
        ws = self.ensure_workspace()
        cmd_path = Path(ws["cmd"])
        result_path = Path(ws["result"])
        try:
            result_path.unlink()
        except OSError:
            pass
        uio.write_atomic_json(cmd_path, {"action": action, "result_path": result_path.as_posix(), **payload})
        script_path = Path(ws["bridge"]).as_posix()
        res = self.call("exec", {"command": f'py "{script_path}" "{cmd_path.as_posix()}"'}, timeout=timeout)
        if result_path.is_file():
            try:
                bridge_res = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                bridge_res = None
            if isinstance(bridge_res, dict) and bridge_res.get("ok") is False:
                raise UnrealRenderError(str(bridge_res.get("error") or f"AngeloRender bridge '{action}' failed"))
        return res

    def sync_and_capture(self, *, executable, project_path="", camera, width, height, settle_frames=2,
                         view_mode="LIT", quality_mode="LUMEN_REALTIME", use_hardware_ray_tracing=False,
                         screen_percentage=100, path_tracer_samples=32, low_memory=True, texture_pool_mb=1024,
                         rhi="AUTO", glb_path=None, geo_hash="", scene_state=None, delta_hash="",
                         output_png_path=None, use_project_look=None, material_override_map=None,
                         ready_timeout=DEFAULT_READY_TIMEOUT, rpc_timeout=DEFAULT_RPC_TIMEOUT):
        """Incrementally sync scene deltas, position camera, apply quality CVars, and capture a PNG frame."""
        with self._capture_lock:
            res_x, res_y = max(64, min(8192, int(width))), max(64, min(8192, int(height)))
            self.ensure_started(
                executable=executable, project_path=project_path, width=res_x, height=res_y,
                low_memory=low_memory, texture_pool_mb=texture_pool_mb, rhi=rhi, ready_timeout=ready_timeout,
            )
            ws = self.ensure_workspace()
            if self._viewport_res != (res_x, res_y):
                self.call("exec", {"command": f"r.SetRes {res_x}x{res_y}"}, timeout=rpc_timeout)
                self._viewport_res = (res_x, res_y)

            eff_look = bool(str(project_path or "").strip()) if use_project_look is None else bool(use_project_look)
            mat_map = resolve_material_override_map(material_override_map)
            look_key = (eff_look, tuple(sorted(mat_map.items())))
            mat_changed = self._look_key is not None and self._look_key[1] != look_key[1]
            look_changed = self._look_key is not None and self._look_key != look_key
            state_payload = dict(scene_state or {})
            if eff_look:
                state_payload["use_project_look"] = True
            if mat_map:
                state_payload["material_override_map"] = mat_map

            if ((geo_hash and geo_hash != self._geo_hash) or mat_changed) and glb_path and Path(glb_path).is_file():
                uio.write_atomic_json(ws["state"], state_payload)
                self._run_bridge_command(
                    "sync_scene", {"glb_path": str(glb_path), "state_path": ws["state"], "use_project_look": eff_look},
                    timeout=max(rpc_timeout, 180.0),
                )
                self.call("exec", {"command": "Editor.AsyncAssetCompilationFinishAll"}, timeout=max(rpc_timeout, 180.0))
                self._geo_hash, self._delta_hash, self._look_key = geo_hash or self._geo_hash, delta_hash, look_key
            elif (delta_hash and delta_hash != self._delta_hash and scene_state is not None) or look_changed:
                uio.write_atomic_json(ws["state"], state_payload)
                self._run_bridge_command("sync_delta", {"state_path": ws["state"], "use_project_look": eff_look}, timeout=rpc_timeout)
                self._delta_hash, self._look_key = delta_hash, look_key
            elif self._look_key is None:
                self._look_key = look_key

            qkey = (str(quality_mode).upper(), bool(use_hardware_ray_tracing), int(screen_percentage), int(path_tracer_samples))
            if qkey != self._quality_key:
                for cvar_cmd in umath.quality_cvars(
                    quality_mode, use_hardware_ray_tracing=use_hardware_ray_tracing,
                    screen_percentage=screen_percentage, path_tracer_samples=path_tracer_samples,
                ):
                    self.call("exec", {"command": cvar_cmd}, timeout=rpc_timeout)
                self._quality_key = qkey

            normalized_vm = str(view_mode or "LIT").lower()
            if str(quality_mode).upper() != "PATH_TRACER" and normalized_vm != self._view_mode:
                self.call("set_view_mode", {"mode": normalized_vm, "game_view": True, "grid": False}, timeout=rpc_timeout)
                self._view_mode = normalized_vm

            cam_params = {"location": [float(v) for v in camera["location"][:3]],
                          "rotation": [float(v) for v in camera["rotation"][:3]], "fov": float(camera.get("fov", 60.0))}
            self.call("set_camera", cam_params, timeout=rpc_timeout)
            out_path = str(output_png_path or ws["viewport_png"])
            result = self.call("capture", {"path": out_path, "settle_frames": max(1, int(settle_frames))}, timeout=rpc_timeout)
            return dict(result, path=str(result.get("path") or out_path))

    def stop(self, *, keep_workspace=False):
        """Gracefully shut down the UE 5.9 child worker and remove its temporary scratch workspace."""
        with self._lock:
            proc, self._proc, self._launch_signature, self._state = self._proc, None, None, "stopped"
            self._ready_event.clear()
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.write('{"jsonrpc":"2.0","id":0,"method":"quit","params":{}}\n')
                    proc.stdin.flush(); proc.stdin.close()
            except OSError: pass
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self._signal_process_tree(proc, force=False)
                try: proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    self._signal_process_tree(proc, force=True); proc.wait(timeout=2.0)
        self._fail_pending("Unreal 5.9 worker stopped.")
        if not keep_workspace:
            with self._lock:
                ws, self._workspace, self._exported_geo_hash = self._workspace, None, ""
            if ws and ws.get("root"):
                shutil.rmtree(ws["root"], ignore_errors=True)

    @staticmethod
    def _signal_process_tree(proc, *, force=False):
        if sys.platform != "win32":
            sig = signal.SIGKILL if force else signal.SIGTERM
            try:
                os.killpg(proc.pid, sig)
                return
            except OSError:
                pass
        elif force:
            try:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5.0, check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return
            except (OSError, subprocess.SubprocessError):
                pass
        try:
            proc.kill() if force else proc.terminate()
        except OSError:
            pass


_DEFAULT_SESSION = None
_DEFAULT_LOCK = threading.Lock()


def default_session():
    """Shared per-Angelo warm UE 5.9 render session."""
    global _DEFAULT_SESSION
    with _DEFAULT_LOCK:
        if _DEFAULT_SESSION is None:
            _DEFAULT_SESSION = UnrealRenderSession()
        return _DEFAULT_SESSION


def stop_default_session():
    """Shut down the shared UE 5.9 render worker if running."""
    global _DEFAULT_SESSION
    with _DEFAULT_LOCK:
        session = _DEFAULT_SESSION
        _DEFAULT_SESSION = None
    if session is not None:
        session.stop()


atexit.register(stop_default_session)
