# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Effective modelContextWindow, tool-output truncation, and org-endpoint scoping on the real pinned Codex runtime.

Drives the real pinned ``codex app-server`` built by ``runtime_launch.codex_command`` against a local
loopback Responses SSE stub (no network egress, no real keys, no billing). Verifies:
1. Non-catalog Responses models (MiniMax-M4, Kimi K3, Grok 4.6) escape Codex's 272,000-token fallback clamp
   (258,400 usable / 244,800 compaction) and report their full usable windows, while 1M extended context lifts
   compaction past 600K and the default 400K cap still compacts above 352K.
2. Catalog-backed Responses models preserve Codex's default 10,000-byte tool-output truncation policy
   (matching Codex's no-catalog baseline byte-for-byte on a 26,400-byte dynamic tool output).
3. An organization Responses endpoint mixing an unmapped GPT model with a mapped 1M alias never widens the
   unmapped model's context window while granting the mapped alias its full catalog window.
4. Team GPT-6.3 Astra sends its own model ID and runs a dynamic tool through Responses Lite code mode.
5. The personal picker sees Astra 6.3 in the runtime's own model/list without a team catalog override.

Host runs without a built/pinned Codex binary skip this module via ``environment_skip`` (set
``ANGELO_TEST_CODEX`` to the pinned binary path to execute it directly).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
import http.server
import json
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "scripts/addons_core"), str(HERE)]
from host_test_policy import environment_skip  # noqa: E402
from host_waits import CAP_S  # noqa: E402
from angelo_agent import agent_runtime, custom_endpoints, endpoint_connections, runtime_launch  # noqa: E402
from angelo_agent.protocol import JsonRpcProcess  # noqa: E402

KEY = "fixture-key-never-sent-to-a-real-provider"
_LARGE_TOOL_TEXT = "word " * 5280  # 26,400 bytes (~5,280 tokens): above 10,000 bytes, well below 10,000 tokens.


def _codex_identity():
    """``(path, version_line, sha256_hex)`` for the pinned Codex binary, or None when absent/mismatched."""
    candidate = os.environ.get("ANGELO_TEST_CODEX")
    if not candidate:
        try:
            candidate = agent_runtime.bundled()
        except Exception:  # noqa: BLE001 - absent runtime skips below.
            candidate = None
    if not candidate or not os.access(candidate, os.X_OK):
        return None
    try:
        out = subprocess.run([candidate, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    expected = agent_runtime.PIN["version"]
    if not re.search(r"(?<![\d.])" + re.escape(expected) + r"(?![\d.])", out):
        return None
    digest = hashlib.sha256(Path(candidate).read_bytes()).hexdigest()
    return candidate, out, digest


class _LocalResponses:
    """Loopback Responses SSE server returning controlled token counts and optional dynamic tool calls."""

    def __init__(self, input_tokens=100, *, call_tool=None, code_mode=False):
        self.input_tokens = input_tokens
        self.call_tool = call_tool
        self.bodies = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = b'{"models":[]}'
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length", 0)))
                body = json.loads(raw)
                outer.bodies.append(body)
                tokens = outer.input_tokens
                if code_mode and outer.call_tool and len(outer.bodies) == 1:
                    item = {"type": "custom_tool_call", "id": "ctc_1", "call_id": "call_1",
                            "name": "exec", "input": f"text(await tools.{outer.call_tool}({{}}));"}
                elif outer.call_tool and len(outer.bodies) == 1:
                    item = {"type": "function_call", "id": "fc_1", "call_id": "call_1",
                            "name": outer.call_tool, "arguments": "{}"}
                else:
                    item = {"type": "message", "role": "assistant", "id": "msg_1",
                            "content": [{"type": "output_text", "text": "OK", "annotations": []}]}
                events = [
                    {"type": "response.created", "response": {"id": f"resp_{len(outer.bodies)}"}},
                    {"type": "response.output_item.done", "output_index": 0, "item": item},
                    {"type": "response.completed",
                     "response": {"id": f"resp_{len(outer.bodies)}", "usage": {
                         "input_tokens": tokens, "input_tokens_details": {"cached_tokens": 0},
                         "output_tokens": 5, "output_tokens_details": {"reasoning_tokens": 0},
                         "total_tokens": tokens + 5}}},
                ]
                payload = "".join("event: %s\ndata: %s\n\n" % (e["type"], json.dumps(e)) for e in events).encode()
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("content-length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _override_launch(command, mode, port, *, drop_catalog=False):
    """Redirect ``codex_command``'s provider base_url to loopback and disable retries for fast local turns."""
    out = []
    i = 0
    base_prefix = f"model_providers.{mode}.base_url="
    retry_prefix = f"model_providers.{mode}.stream_max_retries="
    while i < len(command):
        if command[i] == "-c" and i + 1 < len(command):
            kv = command[i + 1]
            if kv.startswith(base_prefix):
                out += ["-c", f'{base_prefix}"http://127.0.0.1:{port}/v1"']
                i += 2
                continue
            if kv.startswith(retry_prefix):
                out += ["-c", f"{retry_prefix}0"]
                i += 2
                continue
            if drop_catalog and kv.startswith("model_catalog_json="):
                i += 2
                continue
        out.append(command[i])
        i += 1
    return out


def _drive_codex(codex, mode, model_id, effort, *, extended_context_1m, input_tokens=100, turns=1,
                 drop_catalog=False, tool_text=None, models=None, code_mode=False):
    """Launch real Codex via ``codex_command`` and return ``(modelContextWindow, compacted_count, bodies, cfg)``."""
    tool_name = "get_scene" if tool_text is not None else None
    server = _LocalResponses(input_tokens=input_tokens, call_tool=tool_name, code_mode=code_mode)
    try:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            workspace.mkdir()
            with mock.patch.object(agent_runtime, "is_agent_runtime", return_value=True):
                command, env = runtime_launch.codex_command(
                    codex, mode, directory, reuse_login=True, api_key=KEY,
                    extended_context_1m=extended_context_1m, models=models)
            assert command[1:3] == ["app-server", agent_runtime.IGNORE_USER_CONFIG], command[:4]
            emitted_cfg = dict(v.split("=", 1) for i, v in enumerate(command) if i > 0 and command[i - 1] == "-c")
            command = _override_launch(command, mode, server.port, drop_catalog=drop_catalog)
            # Endpoint launches apply a network fence pointing proxies at 127.0.0.1:1; allow loopback stub here.
            for proxy_var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
                env.pop(proxy_var, None)
            if os.name == "nt":
                for key in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC"):
                    if key in os.environ and key not in env:
                        env[key] = os.environ[key]
            events, turn_done = [], threading.Event()
            lock = threading.Lock()

            def on_event(method, params):
                with lock:
                    events.append((method, params))
                if method == "turn/completed":
                    turn_done.set()

            def on_request(request_id, method, params):
                if method == "item/tool/call" and tool_text is not None and params.get("tool") == tool_name:
                    rpc.respond(request_id, {"contentItems": [{"type": "inputText", "text": tool_text}],
                                             "success": True})
                else:
                    rpc.write({"id": request_id, "error": {"code": -32601, "message": "Unexpected host request"}})

            rpc = JsonRpcProcess(command, env=env, cwd=str(workspace), on_event=on_event, on_request=on_request)
            try:
                rpc.request("initialize", {
                    "clientInfo": {"name": "angelo_test", "title": "Angelo Test", "version": "0.1.0"},
                    "capabilities": {"experimentalApi": True},
                }, timeout=30)
                rpc.notify("initialized")
                start_params = {
                    "cwd": str(workspace), "modelProvider": mode, "model": model_id,
                    "sandbox": "read-only", "approvalPolicy": "on-request",
                    "baseInstructions": "Reply OK.",
                }
                if tool_name:
                    start_params["dynamicTools"] = [{
                        "name": tool_name, "description": "Inspect scene.",
                        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
                    }]
                thread_id = rpc.request("thread/start", start_params, timeout=30)["thread"]["id"]
                for index in range(turns):
                    turn_done.clear()
                    turn_params = {
                        "threadId": thread_id,
                        "input": [{"type": "text", "text": f"turn {index + 1}"}],
                        "model": model_id, "summary": "auto",
                    }
                    if effort is not None:
                        turn_params["effort"] = effort
                    rpc.request("turn/start", turn_params, timeout=30)
                    if not turn_done.wait(CAP_S):
                        raise AssertionError(f"Codex turn {index + 1} did not complete for {mode}/{model_id}")
            finally:
                rpc.close()
        with lock:
            token_events = [params for method, params in events if method == "thread/tokenUsage/updated"]
            compacted = [params for method, params in events
                         if method == "thread/compacted" or (
                             method == "item/completed"
                             and isinstance(params, dict)
                             and (params.get("item") or {}).get("type") == "contextCompaction")]
        window = token_events[-1]["tokenUsage"].get("modelContextWindow") if token_events else None
        return window, len(compacted), list(server.bodies), emitted_cfg
    finally:
        server.close()


def _tool_output_text(bodies):
    """Extract the serialized dynamic tool output string sent on the second request."""
    assert len(bodies) >= 2, f"expected >=2 requests (tool call + follow-up), got {len(bodies)}"
    for item in bodies[1].get("input", ()):
        if isinstance(item, dict) and item.get("type") == "function_call_output":
            output = item.get("output")
            if isinstance(output, str):
                return output
            if isinstance(output, list):
                return "".join(part.get("text", "") for part in output if isinstance(part, dict))
    raise AssertionError("second request contained no function_call_output item")


@unittest.skipUnless(_codex_identity(), environment_skip("no pinned codex binary (set ANGELO_TEST_CODEX)"))
class PinnedCodexContextWindowTests(unittest.TestCase):
    """Real pinned Codex runtime verification of context windows, tool truncation, and org-endpoint scoping."""

    @classmethod
    def setUpClass(cls):
        identity = _codex_identity()
        assert identity is not None
        cls.codex, cls.codex_version, cls.codex_sha256 = identity
        print(f"\n[pinned-codex] path={cls.codex} version={cls.codex_version!r} sha256={cls.codex_sha256}",
              flush=True)

    def test_non_catalog_responses_models_report_full_usable_window_not_272k_clamp(self):
        # Control: without model_catalog_json, Codex clamps MiniMax-M4 to 272,000 * 95% = 258,400.
        clamped_window, _, _, _ = _drive_codex(
            self.codex, "minimax_api", "MiniMax-M4", "high", extended_context_1m=True, drop_catalog=True)
        self.assertEqual(clamped_window, 258400, "control confirms pinned Codex clamps uncataloged M4 to 272K")

        expected = (
            ("minimax_api", "MiniMax-M4", "max", 950000),
            ("minimax_plan", "MiniMax-M4", "high", 950000),
            ("kimi_api", "kimi-k3.1-pro", "high", 996147),
            ("kimi_api", "kimi-k3", "high", 996147),
            # Kimi Code unknown tier defaults safely to 262,144 * 95% = 249,036.
            ("kimi_code_plan", "k3.1-pro", "high", 249036),
            ("kimi_code_plan", "k3", "high", 249036),
            ("grok_api", "grok-4.7", "high", 475000),
            ("grok_api", "grok-4.6", "high", 475000),
            ("deepseek_api", "deepseek-flash", "high", 996147),
            ("deepseek_api", "deepseek-v4-pro", "high", 996147),
            ("qwen_api", "qwen4-max", "high", 950000),
            ("qwen_api", "qwen4-35b-a3b", "high", 950000),
        )
        for mode, model_id, effort, usable_window in expected:
            with self.subTest(mode=mode, model=model_id, effort=effort):
                window, _, bodies, _ = _drive_codex(
                    self.codex, mode, model_id, effort, extended_context_1m=True)
                self.assertEqual(window, usable_window)
                self.assertEqual(bodies[0]["model"], model_id)
                self.assertNotIn("text", bodies[0], "must not send OpenAI verbosity field to Responses providers")

    def test_personal_picker_finds_astra_6_3_in_the_native_catalog(self):
        from angelo_agent.chat_settings import normalize_models
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(agent_runtime, "is_agent_runtime", return_value=True):
                command, env = runtime_launch.codex_command(
                    self.codex, "codex_subscription", directory, reuse_login=False)
            self.assertFalse(any(arg.startswith("model_catalog_json=") for arg in command))
            env.update(CODEX_HOME=directory, HOME=directory, HTTPS_PROXY="http://127.0.0.1:1",
                       HTTP_PROXY="http://127.0.0.1:1")
            rpc = JsonRpcProcess(command, env=env, cwd=directory)
            try:
                rpc.request("initialize", {
                    "clientInfo": {"name": "angelo_test", "title": "Angelo Test", "version": "0.1.0"},
                    "capabilities": {"experimentalApi": True},
                }, timeout=30)
                rpc.notify("initialized")
                models = normalize_models(rpc.request("model/list", {}, timeout=30)["data"])
            finally:
                rpc.close()
        by_id = {model["id"]: model for model in models}
        self.assertIn("gpt-6.3-astra", by_id)
        astra = by_id["gpt-6.3-astra"]
        self.assertTrue(astra["images"])
        self.assertTrue({"low", "medium", "high", "xhigh", "max"}.issubset(astra["efforts"]))

    def test_team_astra_6_3_uses_its_own_id_and_runs_a_tool_in_code_mode(self):
        # Keep even the gateway's unauthenticated /health compression check offline.
        with mock.patch("angelo_agent.gateway_capabilities.request_encodings", return_value=frozenset()):
            window, _, bodies, _ = _drive_codex(
                self.codex, "codex_team", "gpt-6.3-astra", "high", extended_context_1m=True,
                tool_text="fixture-scene-result", code_mode=True)
        self.assertEqual(window, 828400)  # 95% of the pinned runtime's 872,000-token maximum.
        self.assertEqual([body["model"] for body in bodies], ["gpt-6.3-astra", "gpt-6.3-astra"])
        self.assertEqual(bodies[0]["reasoning"]["effort"], "high")
        declarations = [item for item in bodies[0]["input"] if item.get("type") == "additional_tools"]
        self.assertIn("get_scene", json.dumps(declarations))
        outputs = [item for item in bodies[1]["input"] if item.get("type") == "custom_tool_call_output"]
        self.assertIn("fixture-scene-result", json.dumps(outputs))

    def test_kimi_code_plan_verified_tiers_on_real_codex(self):
        """MUST 1d runtime fixture: Kimi Code Plus and Moderato (and unknown tier) keep 262,144 (249,036 usable),
        while Pro / Allegretto unlock 1,048,576 (996,147 usable) on real pinned Codex."""
        from angelo_agent.api_connections import check_connection
        models_payload = {"data": [{"id": "k3.1-pro", "context_length": 1048576},
                                   {"id": "k3", "context_length": 1048576}]}

        def verified_models(usage_payload):
            res = check_connection(
                "kimi_code_plan", KEY,
                lambda req: usage_payload if req.full_url.endswith("/usages") else models_payload,
            )
            self.assertEqual(res.state, "verified")
            return res.models

        for tier_label, usage_payload, model_id, expected_usable, input_tokens, expect_compact in (
            ("plus", {"user": {"membership": {"level": "LEVEL_PLUS"}}}, "k3.1-pro", 249036, 240000, 1),
            ("moderato", {"user": {"membership": {"level": "LEVEL_MODERATO"}}}, "k3", 249036, 240000, 1),
            ("unknown_tier", {}, "k3.1-pro", 249036, 240000, 1),
            ("pro", {"user": {"membership": {"level": "LEVEL_PRO"}}}, "k3.1-pro", 996147, 600000, 0),
            ("allegretto", {"user": {"membership": {"level": "LEVEL_ALLEGRETTO"}}}, "k3", 996147, 600000, 0),
        ):
            with self.subTest(tier=tier_label, model=model_id):
                models = verified_models(usage_payload)
                win, compacted, bodies, _ = _drive_codex(
                    self.codex, "kimi_code_plan", model_id, "high",
                    extended_context_1m=True, input_tokens=input_tokens, turns=2, models=models)
                self.assertEqual(win, expected_usable)
                self.assertEqual(compacted, expect_compact)
                self.assertEqual(len(bodies), 2 + expect_compact)

    def test_minimax_m4_extended_1m_lifts_compaction_while_default_400k_compacts_at_352k(self):
        # 600K tokens: with 1M extended context enabled, Codex does NOT compact (stays below 900K).
        win_1m, compacted_1m, bodies_1m, _ = _drive_codex(
            self.codex, "minimax_api", "MiniMax-M4", "high",
            extended_context_1m=True, input_tokens=600000, turns=2)
        self.assertEqual(win_1m, 950000)
        self.assertEqual(compacted_1m, 0)
        self.assertEqual(len(bodies_1m), 2)

        # 600K tokens with default 400K cap (extended_context_1m=False -> auto-compact at 352K): compacts once.
        win_400k, compacted_400k, bodies_400k, _ = _drive_codex(
            self.codex, "minimax_api", "MiniMax-M4", "high",
            extended_context_1m=False, input_tokens=600000, turns=2)
        self.assertEqual(win_400k, 950000)
        self.assertEqual(compacted_400k, 1)
        self.assertEqual(len(bodies_400k), 3)

        # 250K tokens with default 400K cap: no longer prematurely compacts at the 244,800 fallback threshold.
        win_250k, compacted_250k, bodies_250k, _ = _drive_codex(
            self.codex, "minimax_api", "MiniMax-M4", "high",
            extended_context_1m=False, input_tokens=250000, turns=2)
        self.assertEqual(win_250k, 950000)
        self.assertEqual(compacted_250k, 0)
        self.assertEqual(len(bodies_250k), 2)

    def test_catalog_preserves_codex_10000_byte_tool_output_truncation(self):
        """Catalog-backed Responses models truncate large dynamic tool output identically to Codex's bytes baseline."""
        for mode, model_id in (
            ("minimax_api", "MiniMax-M4"),
            ("kimi_api", "kimi-k3.1-pro"),
            ("kimi_code_plan", "k3.1-pro"),
            ("grok_api", "grok-4.7"),
            ("deepseek_api", "deepseek-flash"),
            ("qwen_api", "qwen4-max"),
        ):
            with self.subTest(mode=mode, model=model_id):
                _, _, baseline_bodies, _ = _drive_codex(
                    self.codex, mode, model_id, "high", extended_context_1m=True,
                    drop_catalog=True, tool_text=_LARGE_TOOL_TEXT)
                _, _, catalog_bodies, _ = _drive_codex(
                    self.codex, mode, model_id, "high", extended_context_1m=True,
                    drop_catalog=False, tool_text=_LARGE_TOOL_TEXT)
                baseline_out = _tool_output_text(baseline_bodies)
                catalog_out = _tool_output_text(catalog_bodies)
                self.assertLess(len(baseline_out.encode("utf-8")), len(_LARGE_TOOL_TEXT.encode("utf-8")),
                                "sanity check: 26,400-byte payload must trigger Codex's 10,000-byte truncation")
                self.assertEqual(catalog_out, baseline_out,
                                 "catalog truncation must match Codex's no-catalog bytes baseline byte-for-byte")

    def test_org_endpoint_mapped_gpt_mapped_m4_and_unmapped_gpt_windows(self):
        """MUST 1b runtime fixture: One org Responses endpoint mixing mapped GPT (corp-astra -> gpt-6.2-astra:
        828,400 usable), mapped M4 (corp-m4 -> MiniMax-M4: 950,000 usable), and unmapped GPT (gpt-5.6-sol:
        258,400 baseline) gives each row its profile window bounded by the runtime maximum without widening
        unmapped models."""
        org_ep = custom_endpoints.endpoint({
            "id": "e" * 32, "name": "Org Mixed", "baseUrl": "https://org-mixed.example",
            "formats": {"openai-responses": {"path": "/v1"}},
            "models": [
                {"id": "gpt-5.6-sol", "format": "openai-responses"},
                {"id": "corp-astra", "format": "openai-responses", "profile": "gpt-6.2-astra"},
                {"id": "corp-m4", "format": "openai-responses", "profile": "MiniMax-M4"},
            ],
        })
        self.assertIsNotNone(org_ep)
        mode = endpoint_connections.mode_for(org_ep.id, "openai-responses")
        endpoint_connections.set_current((org_ep,), True)
        self.addCleanup(endpoint_connections.set_current, (), False)

        # 1. Unmapped gpt-5.6-sol keeps Codex's baseline window (258,400 usable) and compacts past 244,800 (250K input).
        gpt_win, gpt_compacted, gpt_bodies, gpt_cfg = _drive_codex(
            self.codex, mode, "gpt-5.6-sol", None,
            extended_context_1m=False, input_tokens=250000, turns=2)
        self.assertNotIn("model_context_window", gpt_cfg)
        self.assertIn("model_catalog_json", gpt_cfg)
        self.assertEqual(gpt_win, 258400)
        self.assertEqual(gpt_compacted, 1)
        self.assertEqual(len(gpt_bodies), 3)

        # 2. Mapped corp-astra -> gpt-6.2-astra keeps 872,000 * 95% = 828,400 usable (profile 922K bounded by
        #    Codex's 872K max_context_window): 1M opted in -> no compaction at 600K; default 400K -> compacts at 352K.
        astra_win_1m, astra_compacted_1m, astra_bodies_1m, astra_cfg = _drive_codex(
            self.codex, mode, "corp-astra", "high",
            extended_context_1m=True, input_tokens=600000, turns=2)
        self.assertNotIn("model_context_window", astra_cfg)
        self.assertEqual(astra_win_1m, 828400)
        self.assertEqual(astra_compacted_1m, 0)
        self.assertEqual(len(astra_bodies_1m), 2)

        astra_win_400k, astra_compacted_400k, astra_bodies_400k, _ = _drive_codex(
            self.codex, mode, "corp-astra", "high",
            extended_context_1m=False, input_tokens=600000, turns=2)
        self.assertEqual(astra_win_400k, 828400)
        self.assertEqual(astra_compacted_400k, 1)
        self.assertEqual(len(astra_bodies_400k), 3)

        # 3. Mapped corp-m4 -> MiniMax-M4 gets M4's 1M window (950,000 usable):
        #    1M opted in -> no compaction at 600K; default 400K cap -> compacts at 352K.
        m4_win_1m, m4_compacted_1m, m4_bodies_1m, _ = _drive_codex(
            self.codex, mode, "corp-m4", "high",
            extended_context_1m=True, input_tokens=600000, turns=2)
        self.assertEqual(m4_win_1m, 950000)
        self.assertEqual(m4_compacted_1m, 0)
        self.assertEqual(len(m4_bodies_1m), 2)

        m4_win_400k, m4_compacted_400k, m4_bodies_400k, _ = _drive_codex(
            self.codex, mode, "corp-m4", "high",
            extended_context_1m=False, input_tokens=600000, turns=2)
        self.assertEqual(m4_win_400k, 950000)
        self.assertEqual(m4_compacted_400k, 1)
        self.assertEqual(len(m4_bodies_400k), 3)

    def test_kimi_code_warm_thread_tier_upgrade_reconfigures_real_codex(self):
        """r4 MUST (real pinned Codex warm thread): ordinary Controller.send() on a warm Kimi Code thread starts
        at Pro (996,147 usable), ignores /models 429 and /usages 503 without closing or downgrading the warm
        real codex app-server, and reconfigures to 249,036 usable on a verified Moderato downgrade while keeping
        the saved thread ID."""
        import time
        import uuid
        from angelo_agent import api_connections
        from angelo_agent.controller import Controller
        from angelo_agent.provider_registry import SPECS
        from angelo_agent.providers import CodexProvider

        api_connections.clear_verified_limits()
        self.addCleanup(api_connections.clear_verified_limits)

        server = _LocalResponses(input_tokens=100)
        self.addCleanup(server.close)
        state = {"level": "LEVEL_PRO", "models_error": None, "usages_error": None}
        models_payload = {"data": [
            {"id": "k3.1-pro", "context_length": 1048576},
            {"id": "k3", "context_length": 1048576},
        ]}

        def fake_probe(req):
            if req.full_url.endswith("/usages"):
                if state["usages_error"] is not None:
                    raise state["usages_error"]
                return {"user": {"membership": {"level": state["level"]}}}
            if state["models_error"] is not None:
                raise state["models_error"]
            return models_payload

        orig_command = CodexProvider._command
        orig_scoped = CodexProvider._scoped_event
        seen_windows = []

        def loopback_command(provider_self, executable, controller, models=None):
            command, env = orig_command(provider_self, executable, controller, models=models)
            command = _override_launch(command, "kimi_code_plan", server.port)
            for proxy_var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
                env.pop(proxy_var, None)
            return command, env

        def record_scoped(provider_self, method, params, *, transport=None):
            if method == "thread/tokenUsage/updated" and isinstance(params, dict):
                win = (params.get("tokenUsage") or {}).get("modelContextWindow")
                if win is not None:
                    seen_windows.append(win)
            return orig_scoped(provider_self, method, params, transport=transport)

        with tempfile.TemporaryDirectory() as directory:
            conn_id = str(uuid.uuid4())
            kimi_key = KEY + "-" + conn_id
            ctrl = Controller(directory)
            self.addCleanup(ctrl.close)
            ctrl.select("kimi_code_plan",
                        {"connection_id": conn_id, "auth_directory": directory, "extended_context_1m": True},
                        kimi_key, conn_id, SPECS["kimi_code_plan"]["models"])

            def send_and_wait(prompt):
                ctrl.send(prompt)
                deadline = time.monotonic() + CAP_S
                while time.monotonic() < deadline:
                    ctrl.pump_events()
                    if not ctrl.busy and not (ctrl._worker and ctrl._worker.is_alive()):
                        ctrl.pump_events()
                        return
                    time.sleep(0.02)
                raise AssertionError(f"real pinned Codex turn did not finish: {prompt}")

            with mock.patch("angelo_agent.api_connections.read_probe", side_effect=fake_probe), \
                    mock.patch("angelo_agent.providers.find_executable", return_value=self.codex), \
                    mock.patch.object(agent_runtime, "is_agent_runtime", return_value=True), \
                    mock.patch.object(CodexProvider, "_command", loopback_command), \
                    mock.patch.object(CodexProvider, "_scoped_event", record_scoped):
                # Turn 1: Pro -> 1,048,576 * 95% = 996,147 usable on real pinned Codex.
                send_and_wait("Turn 1 on Pro")
                self.assertEqual([m for m in ctrl.state["messages"] if m.get("role") == "error"], [])
                self.assertTrue(seen_windows)
                self.assertEqual(seen_windows[-1], 996147)
                pro_rpc = ctrl.provider.rpc
                saved_thread_id = ctrl.state["native_id"]
                self.assertTrue(saved_thread_id)

                # Turn 2 under /usages 503 + /models 429: stays on the SAME warm Pro app-server at 996,147!
                state["usages_error"] = api_connections.ConnectionCheckError("HTTP 503")
                api_connections.check_connection("kimi_code_plan", kimi_key, fake_probe)
                state["models_error"] = api_connections.ConnectionCheckError("HTTP 429")
                seen_windows.clear()
                send_and_wait("Turn 2 under metadata errors")
                self.assertEqual([m for m in ctrl.state["messages"] if m.get("role") == "error"], [])
                self.assertIs(ctrl.provider.rpc, pro_rpc)
                self.assertFalse(pro_rpc.closed.is_set())
                self.assertEqual(seen_windows[-1], 996147)

                # Turn 3: verified Moderato downgrade via Check Connection -> closes Pro app-server, relaunches
                # real pinned Codex at 262,144 (249,036 usable), and keeps the saved thread ID!
                state["models_error"] = None
                state["usages_error"] = None
                state["level"] = "LEVEL_MODERATO"
                verified = api_connections.check_connection("kimi_code_plan", kimi_key, fake_probe)
                self.assertTrue(verified.tier_verified)
                seen_windows.clear()
                send_and_wait("Turn 3 after verified Moderato downgrade")
                self.assertEqual([m for m in ctrl.state["messages"] if m.get("role") == "error"], [])
                self.assertIsNot(ctrl.provider.rpc, pro_rpc)
                self.assertTrue(pro_rpc.closed.is_set())
                self.assertEqual(ctrl.state["native_id"], saved_thread_id)
                self.assertTrue(seen_windows)
                self.assertEqual(seen_windows[-1], 249036)


if __name__ == "__main__":
    unittest.main()
