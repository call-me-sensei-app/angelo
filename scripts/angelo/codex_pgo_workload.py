#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic, offline PGO training and A/B benchmark harness for Angelo's Codex runtime.

Exercises both `codex` and `codex-code-mode-host` across Angelo's real production hot paths:
- Cold CLI startup (`--version`, `app-server --help`, `debug models` on Responses & Gemini wires)
- `codex app-server --ignore-user-config` lifecycle (`initialize`, `config/read`, `thread/start`,
  `thread/resume`, `thread/fork`)
- High-rate SSE streaming (hundreds of reasoning + assistant text deltas per turn, zstd request
  compression, rollout filtering & stdio JSON-RPC framing)
- Multi-step dynamic tool calls with structured scene JSON and inline PNG images (history
  normalization, `modelInputImages`, image preparation/digesting, rollout batching, tool specs)
- Real `codex-code-mode-host` (V8) execution cells calling nested dynamic tools, forwarding
  images, and exercising tree-sitter JavaScript diagnostics on syntax/runtime errors
- Native Gemini wire (`wire_api = "gemini"`) streaming, thought signatures, and tool replay

Stdlib-only Python 3 so it runs identically on macOS, Rocky Linux 8 containers, and Windows.
"""

from __future__ import annotations

import argparse
import base64
import http.server
import json
import os
import pathlib
import queue
import shutil
import socketserver
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from typing import Any


def _make_png_data_url(width: int, height: int, seed: int) -> str:
    """Create a deterministic valid RGB PNG data URL using only stdlib zlib/struct."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)  # filter type 0
        for x in range(width):
            raw_rows.append((x * 7 + y * 3 + seed * 19) & 0xFF)
            raw_rows.append((x * 5 + y * 11 + seed * 29) & 0xFF)
            raw_rows.append((x * 13 + y * 2 + seed * 37) & 0xFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw_rows), level=1))
        + chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def _sse_events(events: list[dict[str, Any]]) -> bytes:
    parts = []
    for ev in events:
        parts.append("data: " + json.dumps(ev, separators=(",", ":")) + "\n\n")
    return "".join(parts).encode("utf-8")


def _build_dynamic_tools() -> list[dict[str, Any]]:
    """Build 16 Angelo-like dynamic tool definitions to exercise tool specs and routing."""
    tools = [
        {
            "name": "angelo_view",
            "description": "Capture a viewport render of the active Blender 3D scene.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "camera": {"type": "string"},
                    "width": {"type": "integer"},
                    "height": {"type": "integer"},
                    "shading": {"type": "string", "enum": ["SOLID", "MATERIAL", "RENDERED"]},
                },
                "required": ["camera"],
            },
        },
        {
            "name": "angelo_scene_query",
            "description": "Inspect objects, transforms, mesh stats, materials, and collections.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "filter": {"type": "string"},
                    "include_bounds": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
            },
        },
        {
            "name": "angelo_scene_program",
            "description": "Apply a reviewed Python scene edit script inside Blender.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string"},
                    "code": {"type": "string"},
                    "dry_run": {"type": "boolean"},
                },
                "required": ["summary", "code"],
            },
        },
    ]
    for i in range(13):
        tools.append(
            {
                "name": f"angelo_helper_{i:02d}",
                "description": (
                    f"Angelo studio helper {i:02d} for deterministic geometry, UV, rigging, "
                    "material, lighting, and validation queries."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string"},
                        "mode": {"type": "string", "enum": ["inspect", "validate", "measure"]},
                        "precision": {"type": "number"},
                        "tags": {"type": "array", "items": {"type": "string"}},
                    },
                },
            }
        )
    return tools


def _make_scene_payload(step: int) -> str:
    objects = [
        {
            "id": f"scn:1:{1000 + step * 100 + i}",
            "name": f"StudioProp_{step}_{i:02d}",
            "type": "MESH",
            "verts": 2400 + i * 37,
            "faces": 2380 + i * 36,
            "location": [round(i * 0.15, 3), round(-step * 0.25, 3), round((i % 7) * 0.1, 3)],
            "bounds": [[-0.5, -0.5, 0.0], [0.5, 0.5, 1.2]],
            "materials": [f"Mat_OpenPBR_{i % 6}"],
        }
        for i in range(28)
    ]
    return json.dumps({"step": step, "object_count": len(objects), "objects": objects}, separators=(",", ":"))


class _ScriptedMockServer:
    """Thread-safe local HTTP server serving scripted Responses SSE and Gemini SSE replies."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._responses: list[bytes] = []
        self._index = 0
        self.request_count = 0
        self.compressed_requests = 0
        self.total_request_bytes = 0
        self._server = _ThreadedHTTPServer(("127.0.0.1", 0), self._make_handler())
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def reset(self, responses: list[bytes]) -> None:
        with self._lock:
            self._responses = list(responses)
            self._index = 0
            self.request_count = 0
            self.compressed_requests = 0
            self.total_request_bytes = 0

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _next_body(self) -> bytes:
        with self._lock:
            if self._index < len(self._responses):
                body = self._responses[self._index]
                self._index += 1
                return body
            return _sse_events(
                [
                    {"type": "response.created", "response": {"id": f"resp_fallback_{self._index}"}},
                    {
                        "type": "response.output_item.done",
                        "item": {
                            "type": "message",
                            "role": "assistant",
                            "id": f"msg_fallback_{self._index}",
                            "content": [{"type": "output_text", "text": "done"}],
                        },
                    },
                    {
                        "type": "response.completed",
                        "response": {
                            "id": f"resp_fallback_{self._index}",
                            "usage": {
                                "input_tokens": 100,
                                "input_tokens_details": None,
                                "output_tokens": 4,
                                "output_tokens_details": None,
                                "total_tokens": 104,
                            },
                        },
                    },
                ]
            )

    def _make_handler(self):
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length > 0 else b""
                if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                    chunks = []
                    while True:
                        line = self.rfile.readline()
                        if not line:
                            break
                        size = int(line.strip().split(b";", 1)[0], 16)
                        if size == 0:
                            self.rfile.readline()
                            break
                        chunks.append(self.rfile.read(size))
                        self.rfile.readline()
                    raw = b"".join(chunks)
                enc = (self.headers.get("Content-Encoding") or "").lower()
                with parent._lock:
                    parent.request_count += 1
                    parent.total_request_bytes += len(raw)
                    if enc == "zstd":
                        parent.compressed_requests += 1
                body = parent._next_body()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

        return Handler


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _AppServerClient:
    """Minimal synchronous stdio JSON-RPC client for `codex app-server`."""

    def __init__(self, codex_bin: pathlib.Path, extra_args: list[str], env: dict[str, str]) -> None:
        cmd = [str(codex_bin), *extra_args, "app-server", "--ignore-user-config", "--stdio"]
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            bufsize=65536,
        )
        assert self.proc.stdin is not None
        assert self.proc.stdout is not None
        assert self.proc.stderr is not None
        self._stdin = self.proc.stdin
        self._stdout = self.proc.stdout
        self._stderr = self.proc.stderr
        self._next_id = 1
        self._events: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stderr_lines: list[str] = []
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._err_reader = threading.Thread(target=self._err_loop, daemon=True)
        self._reader.start()
        self._err_reader.start()

    def _read_loop(self) -> None:
        try:
            for raw in self._stdout:
                line = raw.strip()
                if not line:
                    continue
                self._events.put(json.loads(line.decode("utf-8")))
        finally:
            self._events.put(None)

    def _err_loop(self) -> None:
        for raw in self._stderr:
            if len(self._stderr_lines) < 120:
                self._stderr_lines.append(raw.decode("utf-8", errors="replace").rstrip())

    def send_raw(self, payload: dict[str, Any]) -> None:
        data = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        self._stdin.write(data)
        self._stdin.flush()

    def request(self, method: str, params: Any, timeout: float = 30.0) -> Any:
        req_id = self._next_id
        self._next_id += 1
        self.send_raw({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(
                    f"Timed out waiting for RPC {method}; stderr tail: {self._stderr_lines[-10:]}"
                )
            msg = self._events.get(timeout=rem)
            if msg is None:
                raise RuntimeError(
                    f"app-server exited while waiting for {method} (rc={self.proc.poll()}); "
                    f"stderr: {self._stderr_lines[-10:]}"
                )
            if msg.get("id") == req_id and ("result" in msg or "error" in msg):
                if "error" in msg:
                    raise RuntimeError(f"RPC {method} error: {msg['error']}")
                return msg["result"]

    def notify(self, method: str, params: Any = None) -> None:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self.send_raw(payload)

    def run_turn(
        self,
        thread_id: str,
        prompt_text: str,
        tool_handler: Any = None,
        timeout: float = 60.0,
    ) -> dict[str, int]:
        req_id = self._next_id
        self._next_id += 1
        self.send_raw(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "turn/start",
                "params": {
                    "threadId": thread_id,
                    "input": [{"type": "text", "text": prompt_text, "textElements": []}],
                },
            }
        )
        stats = {
            "notifications": 0,
            "deltas": 0,
            "tool_calls": 0,
            "model_input_images": 0,
            "model_requests": 0,
        }
        deadline = time.monotonic() + timeout
        turn_started = False
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(
                    f"Timed out waiting for turn completion; stats={stats}; "
                    f"stderr={self._stderr_lines[-10:]}"
                )
            msg = self._events.get(timeout=rem)
            if msg is None:
                raise RuntimeError(
                    f"app-server exited during turn (rc={self.proc.poll()}); "
                    f"stderr={self._stderr_lines[-10:]}"
                )
            if msg.get("id") == req_id and ("result" in msg or "error" in msg):
                if "error" in msg:
                    raise RuntimeError(f"turn/start error: {msg['error']}")
                turn_started = True
                continue
            method = msg.get("method")
            if not method:
                continue
            if "id" in msg:
                # Server-initiated RPC request (e.g., item/tool/call)
                if method == "item/tool/call":
                    stats["tool_calls"] += 1
                    params = msg.get("params") or {}
                    result = (
                        tool_handler(params)
                        if tool_handler is not None
                        else {
                            "contentItems": [{"type": "inputText", "text": "{\"ok\":true}"}],
                            "success": True,
                        }
                    )
                    self.send_raw({"jsonrpc": "2.0", "id": msg["id"], "result": result})
                else:
                    self.send_raw({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
                continue
            stats["notifications"] += 1
            if "delta" in method.lower():
                stats["deltas"] += 1
            elif method == "turn/modelInputImages":
                stats["model_input_images"] += len((msg.get("params") or {}).get("images") or [])
            elif method == "turn/modelRequestStarted":
                stats["model_requests"] += 1
            elif method == "turn/completed":
                status = ((msg.get("params") or {}).get("turn") or {}).get("status")
                if status not in (None, "completed"):
                    raise RuntimeError(f"Turn ended with status={status}: {msg}")
                if turn_started:
                    return stats
                return stats

    def initialize(self) -> None:
        self.request(
            "initialize",
            {
                "clientInfo": {"name": "angelo-pgo-bench", "version": "3.0.0"},
                "capabilities": {"experimentalApi": True},
            },
        )
        self.notify("initialized", {})

    def close(self) -> None:
        try:
            self._stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)


def _base_env(home_dir: pathlib.Path, extra_env: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["CODEX_HOME"] = str(home_dir)
    env["HOME"] = str(home_dir)
    env["ANGELO_BENCH_API_KEY"] = "sk-angelo-bench-offline-key"
    env["ANGELO_BENCH_GEMINI_KEY"] = "gemini-angelo-bench-offline-key"
    env.pop("OPENAI_API_KEY", None)
    if extra_env:
        env.update(extra_env)
    return env


def _angelo_common_overrides() -> list[str]:
    """Match Angelo's production `runtime_launch.py` launch overrides (no network/plugin/skill side effects)."""
    return [
        "-c", 'approval_policy="never"',
        "-c", 'sandbox_mode="read-only"',
        "-c", 'web_search="disabled"',
        "-c", "features.shell_tool=false",
        "-c", "features.shell_snapshot=false",
        "-c", "features.unified_exec=false",
        "-c", "features.sleep_tool=false",
        "-c", "features.tool_suggest=false",
        "-c", "features.remote_plugin=false",
        "-c", "features.multi_agent=false",
        "-c", "features.multi_agent_v2=false",
        "-c", "features.goals=false",
        "-c", "features.view_image=false",
        "-c", "features.memories=false",
        "-c", "memories.generate_memories=false",
        "-c", "memories.use_memories=false",
        "-c", 'history.persistence="none"',
        "-c", "project_root_markers=[]",
        "-c", "project_doc_max_bytes=0",
        "-c", "features.apps=false",
        "-c", "features.plugins=false",
        "-c", "features.hooks=false",
        "-c", "features.browser_use=false",
        "-c", "features.computer_use=false",
        "-c", "features.in_app_browser=false",
        "-c", "features.image_generation=false",
        "-c", "features.skill_search=false",
        "-c", "features.skill_mcp_dependency_install=false",
        "-c", "features.skip_host_skill_discovery=true",
        "-c", "skills.include_instructions=false",
        "-c", "include_permissions_instructions=false",
        "-c", "include_apps_instructions=false",
        "-c", "include_collaboration_mode_instructions=false",
        "-c", "include_environment_context_time=false",
        "-c", "agents.enabled=false",
        "-c", "features.instant_interrupt=false",
        "-c", 'otel.exporter="none"',
        "-c", 'otel.trace_exporter="none"',
        "-c", 'otel.metrics_exporter="none"',
        "-c", "otel.log_user_prompt=false",
        "-c", "otel.log_agent_responses=false",
        "-c", "otel.log_guardian_assessments=false",
        "-c", "notify=[]",
        "-c", 'code_mode_forward_dynamic_tool_images=["angelo_view"]',
        "-c", 'serial_dynamic_tools=["angelo_scene_program"]',
    ]


def _responses_launch_args(base_url: str, *, code_mode: bool = False) -> list[str]:
    args = [
        "-c", 'model="gpt-5.4"',
        "-c", 'model_provider="angelo_mock"',
        "-c", 'model_providers.angelo_mock.name="Angelo Mock"',
        "-c", f'model_providers.angelo_mock.base_url="{base_url}/v1"',
        "-c", 'model_providers.angelo_mock.wire_api="responses"',
        "-c", 'model_providers.angelo_mock.env_key="ANGELO_BENCH_API_KEY"',
        "-c", "model_providers.angelo_mock.requires_openai_auth=false",
        "-c", "model_providers.angelo_mock.supports_websockets=false",
        "-c", 'model_providers.angelo_mock.capabilities.request_compression="zstd"',
        *_angelo_common_overrides(),
    ]
    if code_mode:
        args += [
            "-c", "features.code_mode=true",
            "-c", "features.code_mode_host=true",
            "-c", "features.code_mode_only=true",
        ]
    else:
        args += [
            "-c", "features.code_mode=false",
            "-c", "features.code_mode_only=false",
        ]
    return args


def _gemini_launch_args(base_url: str) -> list[str]:
    return [
        "-c", 'model="gemini-4-carbon"',
        "-c", 'model_provider="gemini_mock"',
        "-c", 'model_providers.gemini_mock.name="Gemini Mock"',
        "-c", f'model_providers.gemini_mock.base_url="{base_url}/v1beta"',
        "-c", 'model_providers.gemini_mock.wire_api="gemini"',
        "-c", 'model_providers.gemini_mock.env_http_headers={"x-goog-api-key"="ANGELO_BENCH_GEMINI_KEY"}',
        "-c", "model_providers.gemini_mock.requires_openai_auth=false",
        "-c", "model_providers.gemini_mock.supports_websockets=false",
        "-c", "features.code_mode=false",
        "-c", "features.code_mode_only=false",
        *_angelo_common_overrides(),
    ]


def bench_cold_cli(codex_bin: pathlib.Path, home_dir: pathlib.Path, extra_env: dict[str, str] | None) -> float:
    env = _base_env(home_dir, extra_env)
    t0 = time.perf_counter()
    for argv in (
        [str(codex_bin), "--version"],
        [str(codex_bin), "app-server", "--help"],
        [
            str(codex_bin),
            "-c", 'model_provider="p"',
            "-c", 'model_providers.p.name="p"',
            "-c", 'model_providers.p.wire_api="gemini"',
            "debug", "models",
        ],
    ):
        res = subprocess.run(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=60)
        if res.returncode != 0:
            raise RuntimeError(f"CLI command failed ({res.returncode}): {argv}\n{res.stderr.decode('utf-8', 'replace')}")
    return time.perf_counter() - t0


def bench_streaming_deltas(
    codex_bin: pathlib.Path,
    server: _ScriptedMockServer,
    home_dir: pathlib.Path,
    extra_env: dict[str, str] | None,
    *,
    turns: int = 4,
    deltas_per_turn: int = 350,
) -> dict[str, Any]:
    """High-rate reasoning + text delta streaming over Responses HTTP+SSE with zstd compression."""
    responses = []
    for t in range(turns):
        evs: list[dict[str, Any]] = [
            {"type": "response.created", "response": {"id": f"resp_stream_{t}"}},
            {
                "type": "response.output_item.added",
                "item": {"type": "reasoning", "id": f"rs_{t}", "summary": [], "content": []},
            },
        ]
        for d in range(deltas_per_turn // 2):
            evs.append(
                {
                    "type": "response.reasoning_summary_text.delta",
                    "delta": f"checking geometry topology pass {d} ",
                    "summary_index": 0,
                }
            )
        evs.append(
            {
                "type": "response.output_item.added",
                "item": {"type": "message", "role": "assistant", "id": f"msg_{t}", "content": []},
            }
        )
        chunks = []
        for d in range(deltas_per_turn):
            piece = f"token_{t}_{d:04d} "
            chunks.append(piece)
            evs.append({"type": "response.output_text.delta", "delta": piece})
        evs.append(
            {
                "type": "response.output_item.done",
                "item": {
                    "type": "message",
                    "role": "assistant",
                    "id": f"msg_{t}",
                    "content": [{"type": "output_text", "text": "".join(chunks)}],
                },
            }
        )
        evs.append(
            {
                "type": "response.completed",
                "response": {
                    "id": f"resp_stream_{t}",
                    "usage": {
                        "input_tokens": 1200 + t * 500,
                        "input_tokens_details": {"cached_tokens": 1000},
                        "output_tokens": deltas_per_turn,
                        "output_tokens_details": {"reasoning_tokens": deltas_per_turn // 2},
                        "total_tokens": 1200 + t * 500 + deltas_per_turn,
                    },
                },
            }
        )
        responses.append(_sse_events(evs))

    server.reset(responses)
    env = _base_env(home_dir, extra_env)
    cwd = str(home_dir)
    tools = _build_dynamic_tools()
    t0 = time.perf_counter()
    client = _AppServerClient(codex_bin, _responses_launch_args(server.base_url), env)
    try:
        client.initialize()
        client.request("config/read", {})
        thread = client.request(
            "thread/start",
            {
                "cwd": cwd,
                "cacheAffinityKey": "angelo-bench-stream-v3",
                "dynamicTools": tools,
            },
        )
        thread_id = thread["thread"]["id"]
        total_deltas = 0
        t_turns = time.perf_counter()
        for t in range(turns):
            st = client.run_turn(thread_id, f"Inspect scene topology pass {t} and report metrics.")
            total_deltas += st["deltas"]
        turns_s = time.perf_counter() - t_turns
    finally:
        client.close()
    total_s = time.perf_counter() - t0
    return {
        "total_s": total_s,
        "turns_s": turns_s,
        "deltas": total_deltas,
        "compressed_requests": server.compressed_requests,
    }


def bench_multi_step_tools_and_resume(
    codex_bin: pathlib.Path,
    server: _ScriptedMockServer,
    home_dir: pathlib.Path,
    extra_env: dict[str, str] | None,
    *,
    tool_steps: int = 8,
    image_size: int = 128,
) -> dict[str, Any]:
    """Multi-step dynamic tool loop with JSON + PNG images, rollout writes, resume, and fork."""
    pngs = [_make_png_data_url(image_size, image_size, i + 1) for i in range(4)]

    def make_tool_sequence(prefix: str, steps: int) -> list[bytes]:
        seq = []
        for s in range(steps):
            tool_name = "angelo_view" if s % 2 == 1 else "angelo_scene_query"
            args = (
                json.dumps({"camera": f"cam_{s}", "width": image_size, "height": image_size, "shading": "RENDERED"})
                if tool_name == "angelo_view"
                else json.dumps({"filter": "MESH", "include_bounds": True, "limit": 64})
            )
            seq.append(
                _sse_events(
                    [
                        {"type": "response.created", "response": {"id": f"resp_{prefix}_{s}"}},
                        {"type": "response.reasoning_summary_text.delta", "delta": f"step {s} query", "summary_index": 0},
                        {
                            "type": "response.output_item.done",
                            "item": {
                                "type": "function_call",
                                "call_id": f"call_{prefix}_{s}",
                                "name": tool_name,
                                "arguments": args,
                            },
                        },
                        {
                            "type": "response.completed",
                            "response": {
                                "id": f"resp_{prefix}_{s}",
                                "usage": {
                                    "input_tokens": 4000 + s * 1200,
                                    "input_tokens_details": {"cached_tokens": 3500},
                                    "output_tokens": 48,
                                    "output_tokens_details": None,
                                    "total_tokens": 4048 + s * 1200,
                                },
                            },
                        },
                    ]
                )
            )
        seq.append(
            _sse_events(
                [
                    {"type": "response.created", "response": {"id": f"resp_{prefix}_final"}},
                    {"type": "response.output_text.delta", "delta": "All scene checks verified."},
                    {
                        "type": "response.output_item.done",
                        "item": {
                            "type": "message",
                            "role": "assistant",
                            "id": f"msg_{prefix}_final",
                            "content": [{"type": "output_text", "text": "All scene checks verified."}],
                        },
                    },
                    {
                        "type": "response.completed",
                        "response": {
                            "id": f"resp_{prefix}_final",
                            "usage": {
                                "input_tokens": 12000,
                                "input_tokens_details": {"cached_tokens": 11000},
                                "output_tokens": 16,
                                "output_tokens_details": None,
                                "total_tokens": 12016,
                            },
                        },
                    },
                ]
            )
        )
        return seq

    step_counter = [0]

    def handle_tool(params: dict[str, Any]) -> dict[str, Any]:
        idx = step_counter[0]
        step_counter[0] += 1
        tool = params.get("tool")
        if tool == "angelo_view":
            return {
                "contentItems": [
                    {"type": "inputText", "text": json.dumps({"camera": f"cam_{idx}", "ok": True})},
                    {"type": "inputImage", "imageUrl": pngs[idx % len(pngs)]},
                ],
                "success": True,
            }
        return {
            "contentItems": [{"type": "inputText", "text": _make_scene_payload(idx)}],
            "success": True,
        }

    # Turn 1 (tool_steps tool calls) + Turn 2 after resume (2 tool calls) + Turn 3 after fork (1 final)
    responses = (
        make_tool_sequence("t1", tool_steps)
        + make_tool_sequence("t2", 2)
        + make_tool_sequence("t3", 0)
    )
    server.reset(responses)
    env = _base_env(home_dir, extra_env)
    cwd = str(home_dir)
    tools = _build_dynamic_tools()

    t0 = time.perf_counter()
    client = _AppServerClient(codex_bin, _responses_launch_args(server.base_url), env)
    try:
        client.initialize()
        thread = client.request(
            "thread/start",
            {
                "cwd": cwd,
                "cacheAffinityKey": "angelo-bench-tools-v3",
                "dynamicTools": tools,
            },
        )
        thread_id = thread["thread"]["id"]
        st1 = client.run_turn(thread_id, "Run full 8-step scene inspection and render checks.", handle_tool)
    finally:
        client.close()

    # Restart app-server and exercise thread/resume + thread/fork + rollout replay.
    t_resume = time.perf_counter()
    client2 = _AppServerClient(codex_bin, _responses_launch_args(server.base_url), env)
    try:
        client2.initialize()
        client2.request("thread/resume", {"threadId": thread_id, "cwd": cwd})
        st2 = client2.run_turn(thread_id, "Verify resumed scene state.", handle_tool)
        forked = client2.request(
            "thread/fork",
            {"threadId": thread_id, "cwd": cwd, "cacheAffinityKey": "angelo-bench-fork-v3"},
        )
        fork_id = forked["thread"]["id"]
        st3 = client2.run_turn(fork_id, "Summarize forked check.", handle_tool)
    finally:
        client2.close()
    resume_s = time.perf_counter() - t_resume
    total_s = time.perf_counter() - t0
    return {
        "total_s": total_s,
        "resume_and_fork_s": resume_s,
        "tool_calls": st1["tool_calls"] + st2["tool_calls"] + st3["tool_calls"],
        "model_input_images": st1["model_input_images"] + st2["model_input_images"] + st3["model_input_images"],
    }


def bench_code_mode_v8(
    codex_bin: pathlib.Path,
    server: _ScriptedMockServer,
    home_dir: pathlib.Path,
    extra_env: dict[str, str] | None,
    *,
    cells: int = 4,
) -> dict[str, Any]:
    """Exercise real `codex-code-mode-host` (V8) cells, nested dynamic tools, image forwarding & JS diagnostics."""
    png = _make_png_data_url(64, 64, 99)
    js_cells = [
        # Cell 0: loop + nested scene query + explicit image()
        (
            "const q = await tools.angelo_scene_query({ filter: 'MESH', include_bounds: true });\n"
            "const parsed = JSON.parse(q);\n"
            "let verts = 0;\n"
            "for (const o of parsed.objects) { verts += o.verts; }\n"
            "const view = await tools.angelo_view({ camera: 'front', width: 64, height: 64 });\n"
            "text(`objects=${parsed.object_count} verts=${verts}`);\n"
            "const lines = String(view).split('\\n');\n"
            "const img = lines.find((l) => l.startsWith('data:image/'));\n"
            "if (img) image(img);\n"
        ),
        # Cell 1: nested angelo_view WITHOUT calling image() -> tests auto image forwarding + placeholder
        (
            "const v = await tools.angelo_view({ camera: 'side', width: 64, height: 64 });\n"
            "text('auto-forward-len=' + String(v).length);\n"
        ),
        # Cell 2: intentional JS syntax error -> exercises codex-code-mode-diagnostics tree-sitter parser
        "const broken = (1 + 2;\ntext(String(broken));\n",
        # Cell 3: intentional JS runtime error -> exercises stack frame locator
        "function bad(a) { return a.nonexistent.prop; }\nbad(null);\n",
    ]
    responses = []
    for idx in range(cells):
        code = js_cells[idx % len(js_cells)]
        responses.append(
            _sse_events(
                [
                    {"type": "response.created", "response": {"id": f"resp_cm_{idx}"}},
                    {
                        "type": "response.output_item.done",
                        "item": {
                            "type": "custom_tool_call",
                            "call_id": f"cm_call_{idx}",
                            "name": "exec",
                            "input": code,
                        },
                    },
                    {
                        "type": "response.completed",
                        "response": {
                            "id": f"resp_cm_{idx}",
                            "usage": {
                                "input_tokens": 2500 + idx * 400,
                                "input_tokens_details": None,
                                "output_tokens": 60,
                                "output_tokens_details": None,
                                "total_tokens": 2560 + idx * 400,
                            },
                        },
                    },
                ]
            )
        )
    responses.append(
        _sse_events(
            [
                {"type": "response.created", "response": {"id": "resp_cm_done"}},
                {
                    "type": "response.output_item.done",
                    "item": {
                        "type": "message",
                        "role": "assistant",
                        "id": "msg_cm_done",
                        "content": [{"type": "output_text", "text": "Code mode cells completed."}],
                    },
                },
                {
                    "type": "response.completed",
                    "response": {
                        "id": "resp_cm_done",
                        "usage": {
                            "input_tokens": 4200,
                            "input_tokens_details": None,
                            "output_tokens": 12,
                            "output_tokens_details": None,
                            "total_tokens": 4212,
                        },
                    },
                },
            ]
        )
    )

    def handle_tool(params: dict[str, Any]) -> dict[str, Any]:
        if params.get("tool") == "angelo_view":
            return {
                "contentItems": [
                    {"type": "inputText", "text": '{"camera":"front"}'},
                    {"type": "inputImage", "imageUrl": png},
                ],
                "success": True,
            }
        return {
            "contentItems": [{"type": "inputText", "text": _make_scene_payload(1)}],
            "success": True,
        }

    server.reset(responses)
    env = _base_env(home_dir, extra_env)
    cwd = str(home_dir)
    tools = _build_dynamic_tools()
    t0 = time.perf_counter()
    client = _AppServerClient(codex_bin, _responses_launch_args(server.base_url, code_mode=True), env)
    try:
        client.initialize()
        thread = client.request(
            "thread/start",
            {
                "cwd": cwd,
                "cacheAffinityKey": "angelo-bench-codemode-v3",
                "dynamicTools": tools,
            },
        )
        st = client.run_turn(thread["thread"]["id"], "Execute V8 code-mode checks.", handle_tool)
    finally:
        client.close()
    return {
        "total_s": time.perf_counter() - t0,
        "tool_calls": st["tool_calls"],
        "model_input_images": st["model_input_images"],
    }


def bench_gemini_wire(
    codex_bin: pathlib.Path,
    server: _ScriptedMockServer,
    home_dir: pathlib.Path,
    extra_env: dict[str, str] | None,
    *,
    chunks_per_turn: int = 200,
) -> dict[str, Any]:
    """Exercise Angelo's native Gemini SSE wire (thought signatures, tool calls, streaming)."""
    sig = base64.b64encode(b"angelo-gemini-thought-sig-v3").decode("ascii")
    step1_chunks: list[dict[str, Any]] = []
    for i in range(chunks_per_turn // 2):
        step1_chunks.append(
            {
                "responseId": "gem_r1",
                "candidates": [{"content": {"role": "model", "parts": [{"text": f"thought {i} ", "thought": True}]}}],
            }
        )
    step1_chunks.append(
        {
            "responseId": "gem_r1",
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [
                            {
                                "functionCall": {
                                    "id": "gem_fc_1",
                                    "name": "angelo_scene_query",
                                    "args": {"filter": "MESH", "include_bounds": True},
                                },
                                "thoughtSignature": sig,
                            }
                        ],
                    },
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 8200,
                "cachedContentTokenCount": 7800,
                "candidatesTokenCount": 80,
                "thoughtsTokenCount": 40,
                "totalTokenCount": 8320,
            },
        }
    )

    step2_chunks: list[dict[str, Any]] = []
    for i in range(chunks_per_turn):
        step2_chunks.append(
            {
                "responseId": "gem_r2",
                "candidates": [{"content": {"role": "model", "parts": [{"text": f"reply_{i:03d} "}]}}],
            }
        )
    step2_chunks.append(
        {
            "responseId": "gem_r2",
            "candidates": [{"content": {"role": "model", "parts": [{"text": "done."}]}, "finishReason": "STOP"}],
            "usageMetadata": {
                "promptTokenCount": 9400,
                "cachedContentTokenCount": 8100,
                "candidatesTokenCount": chunks_per_turn,
                "totalTokenCount": 9400 + chunks_per_turn,
            },
        }
    )

    server.reset([_sse_events(step1_chunks), _sse_events(step2_chunks)])
    env = _base_env(home_dir, extra_env)
    cwd = str(home_dir)
    tools = _build_dynamic_tools()

    def handle_tool(_params: dict[str, Any]) -> dict[str, Any]:
        return {"contentItems": [{"type": "inputText", "text": _make_scene_payload(7)}], "success": True}

    t0 = time.perf_counter()
    client = _AppServerClient(codex_bin, _gemini_launch_args(server.base_url), env)
    try:
        client.initialize()
        thread = client.request("thread/start", {"cwd": cwd, "dynamicTools": tools})
        st = client.run_turn(thread["thread"]["id"], "Inspect the scene on Gemini wire.", handle_tool)
    finally:
        client.close()
    return {"total_s": time.perf_counter() - t0, "deltas": st["deltas"], "tool_calls": st["tool_calls"]}


def run_pgo_training(runtime_dir: pathlib.Path, profraw_dir: pathlib.Path) -> None:
    codex_bin = runtime_dir / ("codex.exe" if os.name == "nt" else "codex")
    host_bin = runtime_dir / ("codex-code-mode-host.exe" if os.name == "nt" else "codex-code-mode-host")
    profraw_dir.mkdir(parents=True, exist_ok=True)
    # Pool up to 4 profiles per binary signature (%m) so LLVM merges in-place instead of
    # writing one ~160 MiB file per process invocation (keeps disk usage bounded to ~300-600 MiB).
    extra_env = {"LLVM_PROFILE_FILE": str(profraw_dir / "codex-%4m.profraw")}
    server = _ScriptedMockServer()
    try:
        for cycle in range(2):
            with tempfile.TemporaryDirectory(prefix=f"codex-pgo-{cycle}-") as tmp:
                home = pathlib.Path(tmp)
                bench_cold_cli(codex_bin, home, extra_env)
                bench_streaming_deltas(codex_bin, server, home, extra_env, turns=4, deltas_per_turn=450)
                bench_multi_step_tools_and_resume(
                    codex_bin, server, home, extra_env, tool_steps=8, image_size=128
                )
                if host_bin.is_file():
                    bench_code_mode_v8(codex_bin, server, home, extra_env, cells=6)
                bench_gemini_wire(codex_bin, server, home, extra_env, chunks_per_turn=250)
        if host_bin.is_file():
            # codex's HostConnection drops the child with SIGKILL, so also run a clean
            # exit path on codex-code-mode-host directly to flush its own .profraw.
            host_env = dict(os.environ)
            host_env.update(extra_env)
            subprocess.run(
                [str(host_bin), "--help"],
                env=host_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=30,
            )
            subprocess.run(
                [str(host_bin), "--listen", "grpc+stdio://"],
                env=host_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=30,
            )
    finally:
        server.close()
    profraws = sorted(profraw_dir.glob("*.profraw"))
    if not profraws:
        raise RuntimeError(f"PGO training produced zero .profraw files in {profraw_dir}")
    total_mb = sum(p.stat().st_size for p in profraws) / (1024 * 1024)
    print(f"PGO training complete: {len(profraws)} profile files ({total_mb:.1f} MiB) in {profraw_dir}")


def run_benchmark(runtime_dir: pathlib.Path, repeats: int, json_out: pathlib.Path | None) -> dict[str, Any]:
    codex_bin = runtime_dir / ("codex.exe" if os.name == "nt" else "codex")
    host_bin = runtime_dir / ("codex-code-mode-host.exe" if os.name == "nt" else "codex-code-mode-host")
    server = _ScriptedMockServer()
    samples: dict[str, list[float]] = {
        "cold_cli_s": [],
        "streaming_total_s": [],
        "streaming_turns_s": [],
        "tools_resume_total_s": [],
        "tools_resume_restart_s": [],
        "code_mode_v8_s": [],
        "gemini_wire_s": [],
    }
    meta_counts: dict[str, Any] = {}
    try:
        # 1 warmup run (not recorded)
        with tempfile.TemporaryDirectory(prefix="codex-bench-warm-") as tmp:
            home = pathlib.Path(tmp)
            bench_cold_cli(codex_bin, home, None)
            bench_streaming_deltas(codex_bin, server, home, None, turns=2, deltas_per_turn=200)
            bench_code_mode_v8(codex_bin, server, home, None, cells=2)

        for r in range(repeats):
            with tempfile.TemporaryDirectory(prefix=f"codex-bench-{r}-") as tmp:
                home = pathlib.Path(tmp)
                samples["cold_cli_s"].append(bench_cold_cli(codex_bin, home, None))
                s_res = bench_streaming_deltas(codex_bin, server, home, None, turns=4, deltas_per_turn=1200)
                samples["streaming_total_s"].append(s_res["total_s"])
                samples["streaming_turns_s"].append(s_res["turns_s"])
                t_res = bench_multi_step_tools_and_resume(
                    codex_bin, server, home, None, tool_steps=12, image_size=256
                )
                samples["tools_resume_total_s"].append(t_res["total_s"])
                samples["tools_resume_restart_s"].append(t_res["resume_and_fork_s"])
                c_res = bench_code_mode_v8(codex_bin, server, home, None, cells=8)
                samples["code_mode_v8_s"].append(c_res["total_s"])
                g_res = bench_gemini_wire(codex_bin, server, home, None, chunks_per_turn=600)
                samples["gemini_wire_s"].append(g_res["total_s"])
                meta_counts = {
                    "streaming_deltas": s_res["deltas"],
                    "streaming_zstd_requests": s_res["compressed_requests"],
                    "tools_calls": t_res["tool_calls"],
                    "tools_images": t_res["model_input_images"],
                    "code_mode_tool_calls": c_res["tool_calls"],
                    "code_mode_images": c_res["model_input_images"],
                    "gemini_deltas": g_res["deltas"],
                }
    finally:
        server.close()

    summary: dict[str, Any] = {
        "runtime_dir": str(runtime_dir),
        "codex_bytes": codex_bin.stat().st_size,
        "code_mode_host_bytes": host_bin.stat().st_size if host_bin.is_file() else 0,
        "repeats": repeats,
        "counts": meta_counts,
        "metrics": {},
    }
    for key, vals in samples.items():
        summary["metrics"][key] = {
            "median": round(statistics.median(vals), 4),
            "mean": round(statistics.mean(vals), 4),
            "min": round(min(vals), 4),
            "max": round(max(vals), 4),
            "samples": [round(v, 4) for v in vals],
        }
    total_median = sum(
        summary["metrics"][k]["median"]
        for k in ("cold_cli_s", "streaming_total_s", "tools_resume_total_s", "code_mode_v8_s", "gemini_wire_s")
    )
    summary["suite_total_median_s"] = round(total_median, 4)

    print(json.dumps(summary, indent=2))
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Angelo Codex PGO training & benchmark harness")
    parser.add_argument("--runtime-dir", required=True, type=pathlib.Path)
    parser.add_argument("--mode", choices=("pgo", "bench"), default="bench")
    parser.add_argument("--profraw-dir", type=pathlib.Path)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--json-out", type=pathlib.Path)
    args = parser.parse_args(argv)

    if args.mode == "pgo":
        if args.profraw_dir is None:
            parser.error("--profraw-dir is required for --mode pgo")
        run_pgo_training(args.runtime_dir.resolve(), args.profraw_dir.resolve())
        return 0
    run_benchmark(args.runtime_dir.resolve(), args.repeats, args.json_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
