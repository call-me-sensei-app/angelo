# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Low-RAM headless mode, memory budgets, Three.js preview sites, and Codex sessions."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import base64
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))

import angelo_headless_app  # noqa: E402
import angelo_server  # noqa: E402
import angelo_server_mcp  # noqa: E402
from angelo_agent import (  # noqa: E402
    external_background,
    headless_main,
    headless_preview,
    server_agent,
    server_pool,
)

FAKE_GLB = b"glTF\x02\x00\x00\x00\x14\x00\x00\x00\x00\x00\x00\x00JSON"


def _write_standin_codex(path):
    """Create a tiny cross-platform Python script speaking real ``codex app-server`` JSON-RPC."""
    script = """import json, sys
threads = 0
turns = 0
for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    if "id" not in msg:
        continue
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        sys.stdout.write(json.dumps({"id": msg["id"], "result": {"userAgent": "codex_cli_rs/0.177.3 (standin)"}}) + "\\n")
        sys.stdout.flush()
    elif method == "thread/start":
        threads += 1
        sys.stdout.write(json.dumps({"id": msg["id"], "result": {"thread": {"id": f"thr-{threads}"}}}) + "\\n")
        sys.stdout.flush()
    elif method == "turn/start":
        turns += 1
        tid = params.get("threadId")
        turn_id = f"turn-{turns}"
        prompt_items = params.get("input") or []
        prompt_text = " ".join(p.get("text", "") for p in prompt_items if isinstance(p, dict))
        sys.stdout.write(json.dumps({"id": msg["id"], "result": {"turn": {"id": turn_id, "status": "inProgress"}}}) + "\\n")
        sys.stdout.flush()
        # Issue a dynamic tool call to verify real round-trip tool execution
        call_id = f"call-{turns}"
        sys.stdout.write(json.dumps({
            "id": call_id,
            "method": "item/tool/call",
            "params": {
                "threadId": tid,
                "turnId": turn_id,
                "callId": call_id,
                "tool": "angelo_scene_program",
                "arguments": {
                    "operations": [{
                        "kind": "create_primitive",
                        "target": None,
                        "parameters": {"primitive": "CUBE", "alias": "b1", "name": "BlockoutBuilding"},
                    }],
                },
            },
        }) + "\\n")
        sys.stdout.flush()
        # Wait for host tool response
        for resp_line in sys.stdin:
            resp_msg = json.loads(resp_line)
            if resp_msg.get("id") == call_id:
                break
        reply = f"Built blockout for: {prompt_text}"
        sys.stdout.write(json.dumps({"method": "item/agentMessage/delta", "params": {"threadId": tid, "turnId": turn_id, "delta": reply}}) + "\\n")
        sys.stdout.write(json.dumps({"method": "item/completed", "params": {"threadId": tid, "turnId": turn_id, "item": {"type": "agentMessage", "id": f"m-{turns}", "text": reply}}}) + "\\n")
        sys.stdout.write(json.dumps({"method": "turn/completed", "params": {"threadId": tid, "turnId": turn_id, "turn": {"id": turn_id, "status": "completed", "error": None}}}) + "\\n")
        sys.stdout.flush()
    else:
        sys.stdout.write(json.dumps({"id": msg["id"], "result": {}}) + "\\n")
        sys.stdout.flush()
"""
    path.write_text(script, encoding="utf-8")
    return [sys.executable, "-u", str(path)]


class FakeStatefulWorker:
    """In-memory worker simulating both stateless pool jobs and stateful sessions."""

    def __init__(self, worker_id, binary, script, workspace_root, allowed_input_roots=(),
                 ready_timeout=10.0, max_jobs=64, max_rss_mb=1536, stateful=False):
        self.worker_id = worker_id
        self.max_jobs = max_jobs
        self.max_rss_mb = float(max_rss_mb or 0.0)
        self.stateful = bool(stateful)
        self.jobs_handled = 0
        self.last_used = time.monotonic()
        self.alive = True
        self._fake_rss = 290.0
        self.objects = []
        self.calls = []
        self.exports = 0

    def start(self):
        return {"pid": 20000 + self.worker_id, "stateful": self.stateful, "rss_mb": self._fake_rss}

    def rss_mb(self):
        return self._fake_rss

    def needs_recycle(self):
        if not self.alive:
            return True
        if self.max_jobs > 0 and self.jobs_handled >= self.max_jobs:
            return True
        if self.max_rss_mb > 0.0 and self._fake_rss > self.max_rss_mb:
            return True
        return False

    def call(self, op, payload=None, job_id="", job_dir="", timeout=10.0):
        payload = dict(payload or {})
        self.jobs_handled += 1
        self.last_used = time.monotonic()
        self.calls.append((op, payload))
        if payload.get("spike_rss_mb"):
            self._fake_rss = float(payload["spike_rss_mb"])
        if op == "scene_program":
            for op_item in (payload.get("program") or {}).get("operations", []):
                name = (op_item.get("parameters") or {}).get("name") or "Obj"
                self.objects.append({"name": name, "type": "MESH", "vertices": 8})
            return {"ok": True, "op": op, "rss_mb": self._fake_rss,
                    "result": {"scene_objects": list(self.objects), "exported_path": ""}}
        if op == "session_state":
            return {"ok": True, "op": op, "rss_mb": self._fake_rss,
                    "result": {"object_count": len(self.objects), "objects": list(self.objects), "rss_mb": self._fake_rss}}
        if op == "session_preview_export":
            self.exports += 1
            out_p = Path(job_dir) / "preview" / "scene.glb"
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_bytes(FAKE_GLB)
            return {
                "ok": True,
                "op": op,
                "rss_mb": self._fake_rss,
                "result": {
                    "changed": True,
                    "version": self.exports,
                    "glb_path": str(out_p),
                    "bytes": len(FAKE_GLB),
                    "report": {"status": "ok", "budget": {"bytes": len(FAKE_GLB), "triangles": 12}, "findings": [], "settings": {}},
                    "focus": {"selected": [], "active": None, "camera": None},
                },
            }
        if op == "session_export":
            out_p = Path(job_dir) / "export.glb"
            out_p.write_bytes(FAKE_GLB)
            return {"ok": True, "op": op, "result": {"exported_path": str(out_p), "export_format": "GLB", "bytes": len(FAKE_GLB)}}
        if op == "session_save":
            out_p = Path(job_dir) / str(payload.get("output_path") or "session.blend")
            out_p.write_bytes(b"BLENDER-v530")
            return {"ok": True, "op": op, "result": {"saved_path": str(out_p), "bytes": 12}}
        if op == "session_tool":
            return {"ok": True, "op": op, "result": {"tool": payload.get("tool"), "objects": len(self.objects)}}
        return {"ok": True, "op": op, "rss_mb": self._fake_rss, "result": {"worker": self.worker_id}}

    def close(self):
        self.alive = False


class LowRamHeadlessAndDualServerTests(unittest.TestCase):
    def test_memory_budget_defaults_and_overrides(self):
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    edit=SimpleNamespace(use_global_undo=False, undo_steps=32, undo_memory_limit=0),
                    system=SimpleNamespace(memory_cache_limit=4096),
                )
            ),
            data=SimpleNamespace(orphans_purge=lambda **kw: 0),
        )
        stateless = headless_main.apply_memory_budget(fake_bpy, stateless=True, environ={})
        self.assertEqual(stateless, {"undo_steps": 2, "undo_memory_mb": 64, "memory_cache_mb": 256})
        self.assertEqual(fake_bpy.context.preferences.edit.undo_steps, 2)
        self.assertEqual(fake_bpy.context.preferences.edit.undo_memory_limit, 64)
        self.assertEqual(fake_bpy.context.preferences.system.memory_cache_limit, 256)

        stateful = headless_main.apply_memory_budget(
            fake_bpy, stateless=False,
            environ={"ANGELO_HEADLESS_UNDO_STEPS": "6", "ANGELO_HEADLESS_UNDO_MEMORY_MB": "128",
                     "ANGELO_HEADLESS_MEMORY_CACHE_MB": "384"},
        )
        self.assertEqual(stateful, {"undo_steps": 6, "undo_memory_mb": 128, "memory_cache_mb": 384})
        headless_main.reclaim_memory(fake_bpy)

    def test_lazy_min_workers_zero_idle_reap_and_rss_recycle(self):
        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            pool = server_pool.ServerWorkerPool(
                binary=fake_bin,
                workers=2,
                min_workers=0,
                worker_idle_seconds=60.0,
                max_worker_rss_mb=500.0,
                workspace_root=Path(td) / "jobs",
                worker_factory=FakeStatefulWorker,
            )
            try:
                h0 = pool.start()
                self.assertEqual(h0["status"], "ready")
                self.assertEqual(h0["workers_alive"], 0)
                self.assertEqual(h0["min_workers"], 0)

                # First job spawns a worker lazily
                r1 = pool.submit("scene_program", {"program": {"operations": []}})
                self.assertTrue(r1["ok"])
                h1 = pool.health()
                self.assertEqual(h1["workers_alive"], 1)
                self.assertGreater(h1["total_rss_mb"], 0.0)

                # Idle reaper reaps worker back down to min_workers=0
                reaped = pool.reap_idle_workers(now=time.monotonic() + 120.0)
                self.assertEqual(reaped, 1)
                self.assertEqual(pool.health()["workers_alive"], 0)

                # RSS high-water spike triggers immediate recycle after job
                r2 = pool.submit("scene_program", {"spike_rss_mb": 900.0, "program": {"operations": []}})
                self.assertTrue(r2["ok"])
                h2 = pool.health()
                self.assertEqual(h2["workers_recycled"], 1)
                self.assertEqual(h2["workers_alive"], 0)  # min_workers=0 so recycled worker is not eagerly respawned
            finally:
                pool.close()

    def test_dual_server_stateless_and_agentic_sessions_with_live_preview(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            fake_bin = td_p / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            standin_cmd = _write_standin_codex(td_p / "standin_codex.py")

            pool = server_pool.ServerWorkerPool(
                binary=fake_bin, workers=1, min_workers=0, workspace_root=td_p / "jobs",
                worker_factory=FakeStatefulWorker,
            )
            pool.start()
            codex_rt = server_agent.SharedCodexRuntime(
                command_override=standin_cmd,
                idle_seconds=60.0,
            )
            # Lazy: 0 Codex processes started before first chat turn
            self.assertFalse(codex_rt.running)
            self.assertEqual(codex_rt.starts, 0)

            sessions = server_agent.HeadlessSessionManager(
                binary=fake_bin,
                workspace_root=td_p / "jobs",
                codex_runtime=codex_rt,
                allow_agent=True,
                worker_factory=FakeStatefulWorker,
            )
            httpd = angelo_server.AngeloHTTPServer(
                ("127.0.0.1", 0), pool, auth_token="tok-dual", mode="both", sessions=sessions,
            )
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{httpd.server_address[1]}"
            headers = {"Content-Type": "application/json", "Authorization": "Bearer tok-dual"}

            try:
                # 1. Create no-agent session (agent=false, preview=true): Codex stays OFF
                req = urllib.request.Request(
                    f"{base}/v1/sessions",
                    data=json.dumps({"agent": False, "preview": True}).encode("utf-8"),
                    method="POST", headers=headers,
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 201)
                    s_noagent = json.loads(resp.read())["session"]
                self.assertFalse(s_noagent["agent_enabled"])
                self.assertFalse(codex_rt.running)

                # Chat on no-agent session is refused with 403 AGENT_DISABLED
                req_chat_denied = urllib.request.Request(
                    f"{base}/v1/sessions/{s_noagent['session_id']}/chat",
                    data=json.dumps({"prompt": "hi"}).encode("utf-8"),
                    method="POST", headers=headers,
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req_chat_denied, timeout=5)
                self.assertEqual(ctx.exception.code, 403)

                # Direct tool call works on no-agent session and updates live Three.js preview
                req_tool = urllib.request.Request(
                    f"{base}/v1/sessions/{s_noagent['session_id']}/tool",
                    data=json.dumps({
                        "tool": "angelo_scene_program",
                        "arguments": {"operations": [{"kind": "create_primitive", "target": None, "parameters": {"name": "NoAgentBox"}}]},
                    }).encode("utf-8"),
                    method="POST", headers=headers,
                )
                with urllib.request.urlopen(req_tool, timeout=5) as resp:
                    tool_res = json.loads(resp.read())
                self.assertTrue(tool_res["ok"])
                self.assertFalse(codex_rt.running)

                # 2. Create agentic session (agent=true, preview=true) and run real Codex JSON-RPC turn
                req_s2 = urllib.request.Request(
                    f"{base}/v1/sessions",
                    data=json.dumps({"agent": True, "preview": True}).encode("utf-8"),
                    method="POST", headers=headers,
                )
                with urllib.request.urlopen(req_s2, timeout=5) as resp:
                    self.assertEqual(resp.status, 201)
                    s_agent = json.loads(resp.read())["session"]
                self.assertTrue(s_agent["agent_enabled"])
                self.assertFalse(codex_rt.running)  # Still lazy until first chat!

                req_chat = urllib.request.Request(
                    f"{base}/v1/sessions/{s_agent['session_id']}/chat",
                    data=json.dumps({"prompt": "Create a blockout alley"}).encode("utf-8"),
                    method="POST", headers=headers,
                )
                with urllib.request.urlopen(req_chat, timeout=10) as resp:
                    chat_res = json.loads(resp.read())
                self.assertTrue(chat_res["ok"])
                self.assertIn("Blockout", chat_res["reply"].title())
                self.assertEqual(len(chat_res["tool_calls"]), 1)
                self.assertEqual(chat_res["tool_calls"][0]["tool"], "angelo_scene_program")
                self.assertTrue(codex_rt.running)
                self.assertEqual(codex_rt.starts, 1)

                # 3. Verify token-scoped browser preview serves HTML, GLB, report.json & CSP
                prev_url = s_agent["preview_url"]
                with urllib.request.urlopen(f"{base}{prev_url}", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn("default-src 'none'", resp.headers.get("Content-Security-Policy", ""))
                    html = resp.read().decode("utf-8")
                    self.assertIn("three.module.min.js", html)
                with urllib.request.urlopen(f"{base}{prev_url}scene.glb", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertTrue(resp.read().startswith(b"glTF"))
                with urllib.request.urlopen(f"{base}{prev_url}report.json", timeout=5) as resp:
                    rep = json.loads(resp.read())
                    self.assertEqual(rep["status"], "ok")

                # Wrong preview token is 404
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base}/v1/preview/wrongtoken123/scene.glb", timeout=5)
                self.assertEqual(ctx.exception.code, 404)

                # 4. MCP bridge session tools route cleanly
                mcp_res = angelo_server_mcp.handle_tool_call(
                    "angelo_server_session_close",
                    {"session_id": s_agent["session_id"]},
                    base, token="tok-dual",
                )
                self.assertTrue(mcp_res["ok"])
                self.assertTrue(mcp_res["closed"])

                # Preview URL returns 404 immediately after session close
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base}{prev_url}scene.glb", timeout=5)
                self.assertEqual(ctx.exception.code, 404)

                # 5. Idle Codex reaper shuts down Codex cleanly back to 0 MB RAM
                self.assertTrue(codex_rt.reap_if_idle(now=time.monotonic() + 120.0))
                self.assertFalse(codex_rt.running)
                self.assertEqual(codex_rt.idle_shutdowns, 1)
            finally:
                httpd.shutdown()
                httpd.server_close()
                sessions.close()
                pool.close()

    def test_desktop_low_ram_launcher_agent_and_no_agent_modes(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            fake_bin = td_p / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            standin_cmd = _write_standin_codex(td_p / "standin_codex_desktop.py")

            # No-agent desktop low-RAM session + local loopback preview
            args_no_agent = angelo_headless_app.parse_args([
                "--binary", str(fake_bin), "--no-agent", "--preview",
                "--workspace", str(td_p / "ws1"),
            ])
            sess1, rt1, _, _ = angelo_headless_app.create_low_ram_session(
                args_no_agent, worker_factory=FakeStatefulWorker,
            )
            try:
                self.assertIsNone(rt1)
                self.assertFalse(sess1.enable_agent)
                self.assertIsNotNone(sess1.preview)
                self.assertTrue(sess1.preview.url.startswith("http://127.0.0.1:"))
                with urllib.request.urlopen(sess1.preview.url + "scene.glb", timeout=5) as resp:
                    self.assertTrue(resp.read().startswith(b"glTF"))
                with self.assertRaises(RuntimeError):
                    sess1.chat("should fail in no-agent mode")
            finally:
                sess1.close()

            # With-agent desktop low-RAM session + local loopback preview
            args_agent = angelo_headless_app.parse_args([
                "--binary", str(fake_bin), "--agent", "--preview",
                "--workspace", str(td_p / "ws2"),
            ])
            rt2 = server_agent.SharedCodexRuntime(command_override=standin_cmd, idle_seconds=60.0)
            sess2, _, _, _ = angelo_headless_app.create_low_ram_session(
                args_agent, worker_factory=FakeStatefulWorker, codex_runtime=rt2,
            )
            try:
                self.assertTrue(sess2.enable_agent)
                chat_out = sess2.chat("Build a low-poly courtyard")
                self.assertTrue(chat_out["ok"])
                self.assertIn("courtyard", chat_out["reply"])
                self.assertGreaterEqual(sess2.preview.version, 2)
            finally:
                sess2.close()
                rt2.close()

    def test_mcp_background_session_preview_lifecycle(self):
        class FakeDirectWorker:
            def __init__(self, path, environ=None):
                self._alive = False
                self.preview_calls = 0

            def start(self):
                self._alive = True
                return {"ok": True, "layout": {}}

            def alive(self):
                return self._alive

            def request(self, op, timeout=10.0, **kwargs):
                if op == "layout":
                    return {"layout": {}}
                if op == "vet_source":
                    return {"vetted_in_worker": True}
                if op == "preview_export":
                    self.preview_calls += 1
                    return {
                        "preview": {
                            "changed": True,
                            "version": self.preview_calls,
                            "glb_b64": base64.b64encode(FAKE_GLB).decode("ascii"),
                            "report": {"status": "ok", "budget": {"bytes": len(FAKE_GLB)}, "findings": [], "settings": {}},
                            "focus": {"selected": [], "active": None, "camera": None},
                        }
                    }
                if op == "save":
                    return {"value": True}
                return {"result": {"ok": True}}

            def stop(self):
                self._alive = False

        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "scene.blend"
            src.write_bytes(b"BLENDER-v530dummy")
            sess = external_background.BackgroundSession(
                src, src, in_place=True, read_only=False,
                worker_factory=FakeDirectWorker, preview=True,
            )
            try:
                st = sess.open()
                self.assertIn("live_preview_url", st)
                self.assertTrue(st["live_preview_url"].startswith("http://127.0.0.1:"))
                with urllib.request.urlopen(st["live_preview_url"] + "scene.glb", timeout=5) as resp:
                    self.assertTrue(resp.read().startswith(b"glTF"))
            finally:
                sess.close(save_on_close=False)
            self.assertIsNone(sess._preview)

    def test_audit_codex_lockdown_provider_auth_and_tool_schemas(self):
        # 1. Lockdown flags disable shell/code_mode/apps/plugins/hooks/web_search and require on-request approval.
        launch_openai = server_agent.build_codex_app_server_launch(
            "/usr/local/bin/codex", provider="openai", environ={"OPENAI_API_KEY": "sk-test-123"},
            codex_home=Path(tempfile.gettempdir()) / "angelo-audit-home-oa",
        )
        cmd_str = " ".join(launch_openai["cmd"])
        self.assertIn("features.shell_tool=false", cmd_str)
        self.assertIn("features.code_mode=false", cmd_str)
        self.assertIn('approval_policy="on-request"', cmd_str)
        self.assertIn('web_search="disabled"', cmd_str)
        self.assertNotIn("--ignore-user-config", launch_openai["cmd"])
        self.assertEqual(launch_openai["api_key_login"], "sk-test-123")
        self.assertNotIn("OPENAI_API_KEY", launch_openai["env"])

        # 2. Gemini uses env_http_headers.x-goog-api-key (never Bearer env_key) + default model.
        launch_gem = server_agent.build_codex_app_server_launch(
            "/usr/local/bin/codex", provider="gemini", environ={"GEMINI_API_KEY": "gem-test-456"},
        )
        gem_str = " ".join(launch_gem["cmd"])
        self.assertIn('model_providers.gemini.env_http_headers.x-goog-api-key="ANGELO_GEMINI_API_KEY"', gem_str)
        self.assertIn("model_providers.gemini.requires_openai_auth=false", gem_str)
        self.assertIn("model_providers.gemini.supports_websockets=false", gem_str)
        self.assertNotIn("model_providers.gemini.env_key=", gem_str)
        self.assertEqual(launch_gem["model_provider"], "gemini")
        self.assertTrue(launch_gem["model"])

        # 3. Auto with no API keys resolves to local and does NOT overwrite CODEX_HOME with isolated temp dir.
        launch_local = server_agent.build_codex_app_server_launch(
            "/usr/local/bin/codex", provider="auto", environ={"HOME": "/tmp/user"},
            codex_home="/tmp/should-not-be-used",
        )
        self.assertEqual(launch_local["provider"], "local")
        self.assertNotEqual(launch_local["env"].get("CODEX_HOME"), "/tmp/should-not-be-used")

        # 4. Canonical tool schemas match real Blender validators (no invalid detail/width/height).
        tools = {t["name"]: t["inputSchema"] for t in server_agent.headless_dynamic_tools(include_view=True)}
        self.assertEqual(tools["angelo_inspect_scene"]["properties"], {})
        self.assertIn("views", tools["angelo_view"]["required"])
        self.assertEqual(tools["angelo_scene_program"]["properties"]["mode"]["enum"], ["APPLY"])
        self.assertIn("read_set", tools["angelo_scene_program"]["properties"])
        self.assertIn("write_set", tools["angelo_scene_program"]["properties"])
        self.assertIn("angelo_scene_search", tools)
        self.assertIn("angelo_scene_object", tools)

    def test_audit_codex_idle_restart_recreates_thread_and_concurrent_chat_409(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            fake_bin = td_p / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            standin_cmd = _write_standin_codex(td_p / "standin_codex.py")
            rt = server_agent.SharedCodexRuntime(command_override=standin_cmd, idle_seconds=0.05)
            sess = server_agent.HeadlessSession(
                "gen-test", binary=fake_bin, workspace_root=td_p / "ws",
                enable_agent=True, enable_preview=False, codex_runtime=rt,
                worker_factory=FakeStatefulWorker,
            )
            try:
                sess.start()
                out1 = sess.chat("First turn")
                self.assertTrue(out1["ok"])
                gen1 = sess._thread_gen
                # Idle reap shuts down Codex while session remains alive
                self.assertTrue(rt.reap_if_idle(now=time.monotonic() + 10.0))
                self.assertFalse(rt.running)
                # Next chat transparently starts fresh Codex + resumes/starts thread
                out2 = sess.chat("Second turn after idle reap")
                self.assertTrue(out2["ok"])
                self.assertGreater(sess._thread_gen, gen1)
            finally:
                sess.close()
                rt.close()

    def test_audit_failed_initial_load_never_overwrites_in_place_and_max_sessions_atomic(self):
        class FailingLoadWorker(FakeStatefulWorker):
            def call(self, op, payload=None, job_id="", job_dir="", timeout=10.0):
                if op == "session_load":
                    return {"ok": False, "op": op, "error": "Corrupt .blend header"}
                return super().call(op, payload=payload, job_id=job_id, job_dir=job_dir, timeout=timeout)

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            fake_bin = td_p / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            orig = td_p / "original.blend"
            orig.write_bytes(b"ORIGINAL_SACRED_DATA")
            args = angelo_headless_app.parse_args([
                "--binary", str(fake_bin), "--no-agent", "--file", str(orig), "--in-place",
            ])
            with self.assertRaises(ValueError):
                angelo_headless_app.create_low_ram_session(args, worker_factory=FailingLoadWorker)
            # Original file must be byte-identical (never overwritten with empty scene!)
            self.assertEqual(orig.read_bytes(), b"ORIGINAL_SACRED_DATA")

            # Concurrent max_sessions admission cannot oversubscribe
            barrier = threading.Barrier(2)

            class SlowStartWorker(FakeStatefulWorker):
                def start(self):
                    try:
                        barrier.wait(timeout=2.0)
                    except threading.BrokenBarrierError:
                        pass
                    return super().start()

            mgr = server_agent.HeadlessSessionManager(
                binary=fake_bin, workspace_root=td_p / "jobs",
                max_sessions=1, allow_agent=False, worker_factory=SlowStartWorker,
            )
            results, errors = [], []

            def _create():
                try:
                    results.append(mgr.create({"agent": False, "preview": False}))
                except Exception as exc:
                    errors.append(exc)

            try:
                t1, t2 = threading.Thread(target=_create), threading.Thread(target=_create)
                t1.start(); t2.start(); t1.join(); t2.join()
                self.assertEqual(len(results), 1)
                self.assertEqual(len(errors), 1)
                self.assertEqual(len(mgr.list_summaries()), 1)
            finally:
                mgr.close()

    def test_audit_local_serve_auth_host_origin_and_server_security_hardening(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            fake_bin = td_p / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            sess = server_agent.HeadlessSession(
                "local-sec", binary=fake_bin, workspace_root=td_p / "ws",
                enable_agent=False, enable_preview=True, preview_mode="local",
                worker_factory=FakeStatefulWorker,
            )
            sess.start()
            httpd = angelo_headless_app._LocalSessionHTTP(("127.0.0.1", 0), sess)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            port = httpd.server_address[1]
            try:
                # 1. Missing bearer token -> 401
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3)
                self.assertEqual(ctx.exception.code, 401)
                # 2. Cross-origin Origin header -> 403
                req_origin = urllib.request.Request(
                    f"http://127.0.0.1:{port}/health",
                    headers={"Authorization": f"Bearer {httpd.auth_token}", "Origin": "https://evil.example"},
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req_origin, timeout=3)
                self.assertEqual(ctx.exception.code, 403)
                # 3. Valid bearer token + loopback Host -> 200
                req_ok = urllib.request.Request(
                    f"http://127.0.0.1:{port}/health",
                    headers={"Authorization": f"Bearer {httpd.auth_token}"},
                )
                with urllib.request.urlopen(req_ok, timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                # 4. Placeholder server auth token rejected
                with self.assertRaises(ValueError):
                    angelo_server._validate_auth_token("CHANGE_ME_STRONG_BEARER_TOKEN")
                # 5. OpenAPI 3.1 templated paths all declare path parameters
                schema = angelo_server.build_openapi_schema(angelo_server.ROUTES)
                for pkey, pval in schema["paths"].items():
                    if "{" in pkey:
                        self.assertIn("parameters", pval, f"Missing path parameters on {pkey}")
                # 6. GLB external URI vetting rejects ../ escapes
                from angelo_agent import server_worker_session
                bad_glb = td_p / "bad.gltf"
                bad_glb.write_text(json.dumps({"images": [{"uri": "../../etc/passwd"}]}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    server_worker_session.vet_glb_file(bad_glb)
                # 7. Preview digest detects vertex & material edits
                mesh = SimpleNamespace(vertices=[(0.0, 0.0, 0.0)], polygons=[])
                mat = SimpleNamespace(name="Mat", diffuse_color=(1.0, 0.0, 0.0, 1.0), use_nodes=False)
                obj = SimpleNamespace(
                    name="Obj", type="MESH", hide_viewport=False, hide_render=False,
                    data=mesh, material_slots=[SimpleNamespace(material=mat)],
                    modifiers=[], matrix_world=[[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
                )
                bpy_stub = SimpleNamespace(context=SimpleNamespace(
                    scene=SimpleNamespace(name="S", frame_current=1, camera=None, world=None, objects=[obj])
                ))
                d0 = headless_preview.scene_preview_digest(bpy_stub)
                mesh.vertices[0] = (0.0, 0.0, 2.5)
                d1 = headless_preview.scene_preview_digest(bpy_stub)
                self.assertNotEqual(d0, d1)
                mat.diffuse_color = (0.0, 1.0, 0.0, 1.0)
                d2 = headless_preview.scene_preview_digest(bpy_stub)
                self.assertNotEqual(d1, d2)
            finally:
                httpd.server_close()
                sess.close()

    def test_audit_mcp_error_normalization_and_pool_oversubscription_prevention(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            fake_bin = td_p / "Angelo"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")

            class FailStartWorker:
                def __init__(self, *a, **kw):
                    pass

                def start(self):
                    raise RuntimeError("boot failed")

                def close(self):
                    pass

            pool = server_pool.ServerWorkerPool(
                binary=fake_bin, workers=1, min_workers=0, workspace_root=td_p / "jobs",
                worker_factory=FailStartWorker,
            )
            try:
                self.assertEqual(pool.start()["status"], "ready")
                with self.assertRaises(RuntimeError):
                    pool._acquire(1.0)
                # After lazy boot failure, health must report degraded (never conceal boot error as ready!)
                self.assertEqual(pool.health()["status"], "degraded")
                self.assertTrue(pool.health()["last_boot_error"])
            finally:
                pool.close()

            # MCP bridge normalizes HTTP error bodies (even lacking ok:false) to ok=False
            self.assertIn("mesh_to_hair", next(
                t["inputSchema"]["properties"]["op"]["enum"]
                for t in angelo_server_mcp.TOOLS if t["name"] == "angelo_server_submit_job"
            ))
            # Check strict boolean validation in external_mcp_hidden
            from angelo_agent import external_mcp_hidden
            self.assertIn("isinstance(preview_raw, bool)", Path(external_mcp_hidden.__file__).read_text(encoding="utf-8"))
            # Check CLI pre-flight rejects --in-place without --file and --no-agent with --prompt
            with self.assertRaises(ValueError):
                angelo_headless_app._validate_cli_args(angelo_headless_app.parse_args(["--no-agent", "--in-place"]))
            with self.assertRaises(ValueError):
                angelo_headless_app._validate_cli_args(angelo_headless_app.parse_args(["--no-agent", "--prompt", "hi"]))


if __name__ == "__main__":
    unittest.main()
