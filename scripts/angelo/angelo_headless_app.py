#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Low-RAM Desktop Headless Launcher for Angelo (with-agent OR no-agent + live Three.js preview).

Runs Angelo's full 3D engine in zero-GUI ``--background`` mode (~295 MB no-agent, ~350 MB with
shared Codex), eliminating Blender's native window and viewport VRAM while optionally streaming
a live interactive Three.js browser preview on ``127.0.0.1``.

Examples::

  # No-agent (zero LLM RAM, ~295 MB): run a direct tool or scene program + live preview
  python3 scripts/angelo/angelo_headless_app.py --no-agent --preview --serve --file scene.blend

  # With-agent (~350 MB with shared Codex): create a blockout scene from a prompt + export GLB
  python3 scripts/angelo/angelo_headless_app.py --agent --preview \\
    --prompt "Create a stylized street blockout with 3 buildings and a camera" \\
    --export-format GLB --output out/street.blend

  # Interactive headless terminal chat + live browser preview
  python3 scripts/angelo/angelo_headless_app.py --agent --preview --open-browser --interactive
"""

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import sys
import tempfile
import threading
import uuid


def _discover_addons_core():
    env_dir = os.environ.get("ANGELO_ADDONS_CORE", "").strip()
    if env_dir and (Path(env_dir) / "angelo_agent").is_dir():
        return Path(env_dir)
    here = Path(__file__).resolve()
    candidates = []
    if len(here.parents) > 1:
        candidates.append(here.parents[1] / "addons_core")
    candidates.append(here.parent / "addons_core")
    bases = [here.parent] + ([here.parents[1]] if len(here.parents) > 1 else [])
    for base in bases:
        candidates.extend(sorted(base.glob("*/scripts/addons_core"), reverse=True))
    for cand in candidates:
        if (cand / "angelo_agent").is_dir():
            return cand
    return (here.parents[1] if len(here.parents) > 1 else here.parent) / "addons_core"


ADDONS_CORE = _discover_addons_core()
if str(ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(ADDONS_CORE))

from angelo_agent.server_agent import (  # noqa: E402
    DEFAULT_AGENT_IDLE_SECONDS,
    HeadlessSession,
    MAX_PROMPT_CHARS,
    SessionBusyError,
    SharedCodexRuntime,
)
from angelo_agent.server_pool import DEFAULT_MAX_WORKER_RSS_MB, ServerPoolError  # noqa: E402

MAX_LOCAL_BODY_BYTES = 16 * 1024 * 1024


def discover_angelo_binary(explicit=None):
    """Find the desktop or server Angelo executable beside this script or via ``ANGELO_BINARY``."""
    for raw in (explicit, os.environ.get("ANGELO_BINARY"), os.environ.get("ANGELO_SERVER_BINARY")):
        if raw and Path(str(raw)).is_file():
            return str(Path(str(raw)).resolve())
    here = Path(__file__).resolve()
    candidates = [
        here.parent / "Angelo",
        here.parent / "blender",
        here.parent / "Angelo.exe",
        here.parent / "blender.exe",
    ]
    if len(here.parents) > 4:
        # Inside macOS Angelo.app/Contents/Resources/5.3/scripts/angelo/
        candidates.append(here.parents[4] / "MacOS" / "Angelo")
    if len(here.parents) > 3:
        # Portable Linux / Windows installs
        candidates.extend([
            here.parents[3] / "Angelo",
            here.parents[3] / "blender",
            here.parents[3] / "Angelo.exe",
            here.parents[3] / "blender.exe",
        ])
    for cand in candidates:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand.resolve())
        except OSError:
            continue
    return ""


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Angelo Low-RAM Headless App (supports --agent or --no-agent + live Three.js browser preview)"
    )
    parser.add_argument("--binary", default="", help="Path to Angelo executable (auto-detected when inside bundle)")
    mode_grp = parser.add_mutually_exclusive_group()
    mode_grp.add_argument("--agent", dest="agent", action="store_true", default=True,
                          help="Enable built-in Codex agent for natural-language prompts (default)")
    mode_grp.add_argument("--no-agent", dest="agent", action="store_false",
                          help="Disable inner LLM/Codex completely (0 MB LLM RAM; direct tools only)")
    parser.add_argument("--file", dest="blend_file", default="", help="Optional starting .blend file")
    parser.add_argument("--output", default="", help="Save final .blend to this path")
    parser.add_argument("--in-place", action="store_true", help="Save final edits back to --file")
    parser.add_argument("--export-format", default="", help="Optional final export format (GLB, USD, ABC, FBX, OBJ, BLEND)")
    parser.add_argument("--export-path", default="", help="Optional durable host export path or filename")
    parser.add_argument("--preview", action="store_true", default=False,
                        help="Start local Three.js live browser preview (127.0.0.1)")
    parser.add_argument("--open-browser", action="store_true", default=False,
                        help="Open the live Three.js preview URL in the default browser")
    parser.add_argument("--no-wait", action="store_true", default=False,
                        help="Exit immediately after one-shot completion even if --open-browser was set")
    parser.add_argument("--prompt", default="", help="With --agent: run one prompt and print JSON result")
    parser.add_argument("--tool", default="", help="Run one direct typed Angelo tool (works with --no-agent or --agent)")
    parser.add_argument("--tool-args", default="{}", help="JSON arguments for --tool")
    parser.add_argument("--interactive", action="store_true", default=False,
                        help="Interactive terminal REPL (prompts in --agent mode, JSON tool calls in --no-agent mode)")
    parser.add_argument("--serve", action="store_true", default=False,
                        help="Serve an authenticated local 127.0.0.1 HTTP control endpoint for this headless session")
    parser.add_argument("--port", type=int, default=0, help="Local HTTP port when --serve is set (0 = ephemeral)")
    parser.add_argument("--workspace", default="", help="Working directory for session scratch & exports")
    parser.add_argument("--codex-binary", default=os.environ.get("ANGELO_SERVER_CODEX_BINARY", ""))
    parser.add_argument("--provider", default=os.environ.get("ANGELO_AGENT_PROVIDER", "auto"),
                        choices=("auto", "openai", "gemini", "custom", "local"))
    parser.add_argument("--model", default=os.environ.get("ANGELO_AGENT_MODEL", ""))
    parser.add_argument("--base-url", default=os.environ.get("ANGELO_AGENT_BASE_URL", ""))
    parser.add_argument("--agent-idle-seconds", type=float, default=DEFAULT_AGENT_IDLE_SECONDS)
    parser.add_argument("--undo-steps", type=int, default=8)
    parser.add_argument("--undo-memory-mb", type=int, default=256)
    parser.add_argument("--memory-cache-mb", type=int, default=512)
    parser.add_argument("--max-rss-mb", type=float, default=DEFAULT_MAX_WORKER_RSS_MB)
    return parser.parse_args(argv)


class _LocalSessionHTTP(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr, session, *, auth_token=None):
        self.session = session
        self.auth_token = str(auth_token or secrets.token_urlsafe(32))
        super().__init__(addr, _LocalSessionHandler)


class _LocalSessionHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.request.settimeout(30.0)

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, code, data, *, close=False):
        if close:
            self.close_connection = True
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(int(code))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if close:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _check_access(self, *, require_json=False):
        port = self.server.server_address[1]
        host = (self.headers.get("Host") or "").strip().lower()
        if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            self._send_json(403, {"ok": False, "error": "Invalid Host header"}, close=True)
            return False
        if (self.headers.get("Origin") or "").strip():
            self._send_json(403, {"ok": False, "error": "Browser cross-origin requests are forbidden"}, close=True)
            return False
        auth = self.headers.get("Authorization") or ""
        if not auth.startswith("Bearer "):
            self._send_json(401, {"ok": False, "error": "Bearer token required"}, close=True)
            return False
        tok = auth[len("Bearer "):].strip()
        if not hmac.compare_digest(tok.encode("utf-8"), self.server.auth_token.encode("utf-8")):
            self._send_json(401, {"ok": False, "error": "Invalid bearer token"}, close=True)
            return False
        if require_json:
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                self._send_json(415, {"ok": False, "error": "Content-Type must be application/json"}, close=True)
                return False
        return True

    def do_GET(self):
        if not self._check_access(require_json=False):
            return
        path = self.path.split("?", 1)[0]
        try:
            if path in ("/health", "/status"):
                self._send_json(200, {"ok": True, "session": self.server.session.summary()})
                return
            if path == "/state":
                self._send_json(200, {"ok": True, "scene": self.server.session.state()})
                return
            self._send_json(404, {"ok": False, "error": f"Unknown path: {path}"})
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"ok": False, "error": str(exc)})

    def do_POST(self):
        if not self._check_access(require_json=True):
            return
        path = self.path.split("?", 1)[0]
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"ok": False, "error": "Invalid Content-Length"}, close=True)
            return
        if length < 0 or length > MAX_LOCAL_BODY_BYTES:
            self._send_json(413, {"ok": False, "error": "Payload too large"}, close=True)
            return
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json(400, {"ok": False, "error": "Invalid JSON"})
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"ok": False, "error": "JSON object required"})
            return
        try:
            if path == "/chat":
                if not self.server.session.enable_agent:
                    self._send_json(403, {"ok": False, "error": "Started with --no-agent", "error_code": "AGENT_DISABLED"})
                    return
                prompt = str(payload.get("prompt") or "").strip()
                if not prompt:
                    self._send_json(400, {"ok": False, "error": "prompt is required"})
                    return
                if len(prompt) > MAX_PROMPT_CHARS:
                    self._send_json(413, {"ok": False, "error": f"Prompt exceeds {MAX_PROMPT_CHARS} chars"})
                    return
                out = self.server.session.chat(prompt, model=str(payload.get("model") or ""))
                self._send_json(200 if out.get("ok") else 422, out)
                return
            if path == "/tool":
                tool = str(payload.get("tool") or "").strip()
                if not tool:
                    self._send_json(400, {"ok": False, "error": "tool is required"})
                    return
                args_obj = payload.get("arguments")
                if args_obj is not None and not isinstance(args_obj, dict):
                    self._send_json(400, {"ok": False, "error": "arguments must be a JSON object"})
                    return
                out = self.server.session.run_tool(
                    tool, args_obj or {},
                    refresh_preview=bool(payload.get("refresh_preview", True)),
                )
                self._send_json(200 if out.get("ok") else 422, out)
                return
            if path == "/export":
                out = self.server.session.export(
                    export_format=str(payload.get("export_format") or "GLB"),
                    output_path=payload.get("output_path"),
                )
                self._send_json(200 if out.get("ok") else 422, out)
                return
            if path == "/save":
                out = self.server.session.save(output_path=payload.get("output_path"))
                self._send_json(200 if out.get("ok") else 422, out)
                return
            self._send_json(404, {"ok": False, "error": f"Unknown path: {path}"})
        except SessionBusyError as exc:
            self._send_json(409, {"ok": False, "error": str(exc)})
        except ServerPoolError as exc:
            code = 413 if exc.code == "PAYLOAD_TOO_LARGE" else 500
            self._send_json(code, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"ok": False, "error": str(exc)})


def _validate_cli_args(args):
    if args.in_place and not args.blend_file:
        raise ValueError("--in-place requires --file <path.blend>")
    if args.prompt and not args.agent:
        raise ValueError("--prompt requires --agent mode (cannot be combined with --no-agent)")
    if args.tool:
        try:
            parsed = json.loads(args.tool_args or "{}")
        except ValueError as exc:
            raise ValueError(f"Invalid --tool-args JSON: {exc}") from None
        if not isinstance(parsed, dict):
            raise ValueError("--tool-args must decode to a JSON object")


def _atomic_copy(src, dest):
    dest = Path(dest).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        shutil.copy2(src, tmp_path)
        os.replace(tmp_path, dest)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return dest


def create_low_ram_session(args, *, worker_factory=None, codex_runtime=None):
    """Build and start a low-RAM headless Desktop session according to parsed ``args``."""
    _validate_cli_args(args)
    binary = discover_angelo_binary(args.binary)
    if not binary:
        raise FileNotFoundError("Could not locate Angelo binary; pass --binary /path/to/Angelo")

    os.environ["ANGELO_HEADLESS_UNDO_STEPS"] = str(max(2, int(args.undo_steps)))
    os.environ["ANGELO_HEADLESS_UNDO_MEMORY_MB"] = str(max(16, int(args.undo_memory_mb)))
    os.environ["ANGELO_HEADLESS_MEMORY_CACHE_MB"] = str(max(64, int(args.memory_cache_mb)))

    owned_ws = False
    if args.workspace:
        workspace = Path(args.workspace).resolve()
        workspace.mkdir(parents=True, exist_ok=True)
    else:
        workspace = Path(tempfile.mkdtemp(prefix="angelo-lowram-")).resolve()
        owned_ws = True

    rt = codex_runtime
    rt_owned = False
    sess = None
    try:
        allowed_roots = []
        initial_payload = {}
        if args.blend_file:
            src = Path(args.blend_file).resolve()
            if not src.is_file():
                raise FileNotFoundError(f"Input .blend not found: {src}")
            allowed_roots.append(str(src.parent))
            initial_payload["input_blend"] = str(src)

        if args.agent and rt is None:
            rt = SharedCodexRuntime(
                codex_binary=args.codex_binary or None,
                binary_hint=binary,
                provider=args.provider,
                model=args.model,
                base_url=args.base_url,
                idle_seconds=args.agent_idle_seconds,
            )
            rt_owned = True

        kwargs = {
            "binary": binary,
            "workspace_root": workspace,
            "allowed_input_roots": tuple(allowed_roots),
            "codex_runtime": rt if args.agent else None,
            "enable_agent": bool(args.agent),
            "enable_preview": bool(args.preview or args.open_browser),
            "local_preview": True,
            "max_rss_mb": float(args.max_rss_mb),
            "cleanup_dir": owned_ws,
        }
        if worker_factory is not None:
            kwargs["worker_factory"] = worker_factory

        sess = HeadlessSession(uuid.uuid4().hex[:12], **kwargs)
        sess.start(initial_payload=initial_payload or None)
        if args.open_browser and sess.preview is not None:
            sess.preview.open_browser()
        return sess, rt, workspace, owned_ws
    except BaseException:
        if sess is not None:
            try:
                sess.close(remove_workspace=owned_ws)
            except Exception:  # noqa: BLE001
                pass
        if rt_owned and rt is not None:
            try:
                rt.close()
            except Exception:  # noqa: BLE001
                pass
        if owned_ws and workspace.is_dir():
            shutil.rmtree(workspace, ignore_errors=True)
        raise


def _persist_final_blend(sess, args):
    if not (args.output or args.in_place):
        return None
    if args.in_place and not args.blend_file:
        raise ValueError("--in-place requires --file <path.blend>")
    saved = sess.save(output_path="_final.blend")
    if not saved.get("ok"):
        return saved
    staged = Path((saved.get("result") or {}).get("saved_path") or "")
    dest = Path(args.blend_file).resolve() if args.in_place else Path(args.output).resolve()
    _atomic_copy(staged, dest)
    return {"ok": True, "saved_to": str(dest), "bytes": dest.stat().st_size}


def _persist_export(export_res, args, owned_ws):
    if not isinstance(export_res, dict) or not export_res.get("ok"):
        return export_res
    staged_raw = (export_res.get("result") or {}).get("exported_path") or ""
    if not staged_raw or not Path(staged_raw).is_file():
        return export_res
    staged = Path(staged_raw)
    if args.export_path:
        cand = Path(args.export_path)
        dest = cand.resolve() if cand.is_absolute() else (Path.cwd() / cand).resolve()
    elif owned_ws:
        base_dir = (
            Path(args.output).resolve().parent if args.output
            else Path(args.blend_file).resolve().parent if args.blend_file
            else Path.cwd()
        )
        stem = (
            Path(args.output).stem if args.output
            else Path(args.blend_file).stem if args.blend_file
            else "angelo_export"
        )
        dest = base_dir / f"{stem}{staged.suffix or '.glb'}"
    else:
        return export_res
    if dest != staged.resolve():
        _atomic_copy(staged, dest)
        updated = dict(export_res)
        res = dict(updated.get("result") or {})
        res["exported_path"] = str(dest)
        updated["result"] = res
        updated["exported_to"] = str(dest)
        return updated
    return export_res


def main(argv=None):
    args = parse_args(argv)
    try:
        _validate_cli_args(args)
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2
    sess, rt, workspace, owned_ws = create_low_ram_session(args)
    exit_code = 0
    try:
        output = {"ok": True, "session": sess.summary()}
        if args.tool:
            tool_args = json.loads(args.tool_args or "{}")
            tr = sess.run_tool(args.tool, tool_args, refresh_preview=True)
            output["tool_result"] = tr
            if not tr.get("ok"):
                output["ok"] = False
        if args.prompt:
            cr = sess.chat(args.prompt, model=args.model)
            output["chat_result"] = cr
            if not cr.get("ok"):
                output["ok"] = False
        if args.export_format:
            rel_name = None
            if args.export_path and not Path(args.export_path).is_absolute() and not owned_ws:
                rel_name = args.export_path
            er = sess.export(export_format=args.export_format, output_path=rel_name)
            er = _persist_export(er, args, owned_ws)
            output["export_result"] = er
            if not er.get("ok"):
                output["ok"] = False
        if args.serve:
            httpd = _LocalSessionHTTP(("127.0.0.1", int(args.port)), sess)
            bound_port = httpd.server_address[1]
            info = {
                "ok": True,
                "control_url": f"http://127.0.0.1:{bound_port}",
                "auth_token": httpd.auth_token,
                "session": sess.summary(),
            }
            print(json.dumps(info, indent=2), flush=True)
            if threading.current_thread() is threading.main_thread():
                def _stop(_sig, _frame):
                    threading.Thread(target=httpd.shutdown, daemon=True).start()
                signal.signal(signal.SIGINT, _stop)
                signal.signal(signal.SIGTERM, _stop)
            try:
                httpd.serve_forever()
            finally:
                httpd.server_close()
        elif args.interactive:
            print(json.dumps({"ready": True, "session": sess.summary()}), flush=True)
            for line in sys.stdin:
                text = line.strip()
                if not text or text in ("/quit", "/exit"):
                    if text in ("/quit", "/exit"):
                        break
                    continue
                try:
                    if args.agent:
                        res = sess.chat(text, model=args.model)
                    else:
                        req = json.loads(text)
                        if not isinstance(req, dict) or not req.get("tool"):
                            raise ValueError("Expected JSON object with 'tool' key")
                        res = sess.run_tool(req["tool"], req.get("arguments") or {}, refresh_preview=True)
                except Exception as exc:  # noqa: BLE001
                    res = {"ok": False, "error": str(exc)}
                print(json.dumps(res, ensure_ascii=False), flush=True)
        else:
            persisted = _persist_final_blend(sess, args)
            if persisted:
                output["saved"] = persisted
                if not persisted.get("ok", True):
                    output["ok"] = False
            print(json.dumps(output, indent=2, ensure_ascii=False), flush=True)
            if not output["ok"]:
                exit_code = 1
            if args.open_browser and not args.no_wait and sess.preview is not None:
                stop_ev = threading.Event()
                if threading.current_thread() is threading.main_thread():
                    signal.signal(signal.SIGINT, lambda *_a: stop_ev.set())
                    signal.signal(signal.SIGTERM, lambda *_a: stop_ev.set())
                stop_ev.wait()
    finally:
        if args.serve or args.interactive:
            try:
                _persist_final_blend(sess, args)
            except Exception as exc:  # noqa: BLE001
                print(json.dumps({"ok": False, "error": f"Final save failed: {exc}"}), file=sys.stderr)
                exit_code = 1
        try:
            sess.close(remove_workspace=owned_ws)
        except Exception:  # noqa: BLE001
            pass
        if rt is not None:
            try:
                rt.close()
            except Exception:  # noqa: BLE001
                pass
        if owned_ws and workspace.is_dir():
            shutil.rmtree(workspace, ignore_errors=True)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
