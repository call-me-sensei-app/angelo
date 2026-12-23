# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from host_waits import CAP_S  # noqa: E402  A completion wait's cap: only a hang reaches it.

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent.api_connections import (ApiConnections, CheckResult, ConnectionCheckError,
                                           check_connection, plan_probe_request, probe_request,
                                           read_probe, usage_probe_request, _NoRedirect)
from angelo_agent.provider_registry import (CODING, GENAI, SPECS, HTTP_MODES, EXTERNAL_CODEX_MODES, TEAM,
                                            is_coding, provider_items, runtime_kind, runtime_wire)
from angelo_agent.connections import ConnectionStore
from angelo_agent.providers import CodexProvider, codex_command, child_environment
from angelo_agent.catalogs import ModelCatalogs
from angelo_agent.controller import Controller
from angelo_agent.chat_popovers import model_rows, popup_layout
from angelo_agent.generative import bind_generation

KEY = "fixture-key-never-sent-to-a-real-provider"
MINIMAX_PLAN_KEY = "sk-cp-fixture-key-never-sent-to-a-real-provider"
MINIMAX_PAYG_KEY = "sk-api-fixture-payg-key-never-sent-to-a-real-provider"
MPLAN_REMAINS_OK = {
    "base_resp": {"status_code": 0, "status_msg": "success"},
    "model_remains": [{"model_name": "MiniMax-M*", "current_interval_total_count": 1500,
                       "current_interval_usage_count": 1400}],
}


def key_for(mode):
    return SPECS[mode].get("key_prefix", "") + KEY


def catalog(mode):
    """A model list in the provider's own shape (Google lists "models" by resource name; the others "data")."""
    if SPECS[mode]["provider"] == "GOOGLE":
        return {"models": [{"name": "models/" + m["id"]} for m in SPECS[mode]["models"]]}
    return {"data": [{"id": m["id"]} for m in SPECS[mode]["models"]]}


def mode_transport(mode, *, kimi_usage=None, mplan_remains=None):
    """Fake non-billable transport answering /models plus optional plan entitlement / usage probes."""
    def _respond(request):
        if request.full_url.endswith("/token_plan/remains"):
            return MPLAN_REMAINS_OK if mplan_remains is None else mplan_remains
        if request.full_url.endswith("/usages"):
            return {"user": {"membership": {"level": "LEVEL_MODERATO"}}} if kimi_usage is None else kimi_usage
        return catalog(mode)
    return Mock(side_effect=_respond)


def send_and_wait(controller, prompt, timeout=CAP_S):
    """Drive an ordinary ``Controller.send()`` turn and pump events until the turn completes."""
    controller.send(prompt)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        controller.pump_events()
        if not controller.busy and not (controller._worker and controller._worker.is_alive()):
            controller.pump_events()
            return
        time.sleep(0.01)
    raise AssertionError("Controller.send() did not finish within %.1fs" % timeout)


class ApiProviderTests(unittest.TestCase):
    def test_all_provider_types_can_coexist_without_exclusive_selection(self):
        # Team connections (method TEAM) are derived from the signed-in account
        # and never stored (test_native_team_connections.py).
        personal = {mode: spec for mode, spec in SPECS.items() if spec["method"] != TEAM}
        with tempfile.TemporaryDirectory() as directory:
            store = ConnectionStore(directory)
            for mode, spec in personal.items():
                extra = {"workspace_id": "llm-fixture01", "region": "ap-southeast-1"} if spec.get("workspace_host") else {}
                record = store.add(spec["provider"], spec["method"], group=spec["group"], **extra)
                self.assertEqual(record["mode"], mode)
                record["api_key"] = KEY
            store.save()
            saved = ConnectionStore(directory)
            self.assertEqual(len(saved.records), len(personal))
            self.assertEqual({r["group"] for r in saved.records.values()}, {CODING, GENAI})
            self.assertNotIn(KEY, saved.path.read_text())
            if os.name != "nt":  # POSIX mode bits; on Windows the per-user profile's access list applies
                self.assertEqual(os.stat(saved.path).st_mode & 0o777, 0o600)

    def test_genai_is_api_only_and_cannot_become_bootstrap_coding_connection(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ConnectionStore(directory)
            image = store.add("OPENAI", "API_KEY", group=GENAI)
            self.assertIsNone(store.active)
            code = store.add("OPENAI", "API_KEY")
            self.assertEqual(store.active, code["id"])
            self.assertNotEqual(code["mode"], image["mode"])
            with self.assertRaises(ValueError):
                store.activate(image["id"])
            from angelo_agent.provider_registry import MCP_MODES, is_mcp
            for provider, _, _ in provider_items(GENAI):
                mcp_exists = any(SPECS[m]["provider"] == provider for m in MCP_MODES)
                if mcp_exists:
                    rec = store.add(provider, "SUBSCRIPTION", group=GENAI)
                    self.assertTrue(is_mcp(rec["mode"]))
                    self.assertNotEqual(store.active, rec["id"])
                    with self.assertRaises(ValueError):
                        store.activate(rec["id"])
                    with self.assertRaises(ValueError):
                        runtime_kind(rec["mode"])
                else:
                    with self.assertRaises(ValueError):
                        store.add(provider, "SUBSCRIPTION", group=GENAI)
            with self.assertRaises(ValueError):
                runtime_kind(image["mode"])

    def test_legacy_metadata_migrates_to_coding_without_losing_native_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ConnectionStore(directory)
            a = store.add("ANTHROPIC", "SUBSCRIPTION", reuse_native=True)
            raw = json.loads(store.path.read_text())
            raw["version"] = 1
            raw["connections"][0].pop("group")
            store.path.write_text(json.dumps(raw))
            migrated = ConnectionStore(directory).records[a["id"]]
            self.assertEqual(migrated["group"], CODING)
            self.assertTrue(migrated["reuse_native"])

    def test_every_probe_is_get_with_header_auth_not_query_or_billable_endpoint(self):
        for mode in HTTP_MODES:
            key = key_for(mode)
            request = probe_request(mode, key)
            if request is None:
                self.assertIn(mode, {"seedream_api", "model_studio_api", "higgsfield_api", "kling_api", "scenario_api", "magnific_api"})
                continue
            requests = [request]
            for extra in (plan_probe_request(mode, key), usage_probe_request(mode, key)):
                if extra is not None:
                    requests.append(extra)
            for req in requests:
                self.assertEqual(req.get_method(), "GET")
                self.assertTrue(req.full_url.startswith("https://"))
                self.assertNotIn(key, req.full_url)
                self.assertNotIn("generations", req.full_url)
                self.assertIsNone(req.data)
                self.assertIn(key, str(req.headers))
                if mode == "gemini_images_api":
                    self.assertNotIn("Authorization", req.headers)
                    self.assertEqual(req.get_header("X-goog-api-key"), key)

    def test_coding_checks_only_return_requested_models_and_never_claim_fast(self):
        for mode in EXTERNAL_CODEX_MODES:
            transport = mode_transport(mode)
            result = check_connection(mode, key_for(mode), transport)
            self.assertTrue(result.verified)
            self.assertEqual(result.state, "verified")
            self.assertTrue(result.models)
            self.assertTrue(all(m["fast_tier"] is None for m in result.models))
            expected_calls = 1 + int(bool(SPECS[mode].get("plan_probe"))) + int(bool(SPECS[mode].get("usage_probe")))
            self.assertEqual(transport.call_count, expected_calls)
        self.assertEqual([m["id"] for m in SPECS["minimax_api"]["models"]], ["MiniMax-M4"])
        self.assertEqual(SPECS["minimax_api"]["models"][0]["efforts"], ["low", "medium", "high", "xhigh", "max"])
        self.assertTrue(SPECS["minimax_api"]["models"][0]["default"])
        self.assertTrue(SPECS["minimax_api"]["models"][0]["images"])
        self.assertEqual(SPECS["minimax_api"]["models"][0]["context_window"], 1000000)
        self.assertEqual([m["id"] for m in SPECS["grok_api"]["models"]], ["grok-4.7", "grok-4.6"])
        self.assertEqual([m["id"] for m in SPECS["grok_api"]["models"] if m["default"]], ["grok-4.7"])
        self.assertEqual([m["id"] for m in SPECS["grok_team"]["models"]], ["grok-4.7", "grok-4.6"])
        self.assertEqual([m["id"] for m in SPECS["kimi_api"]["models"]], ["kimi-k3.1-pro", "kimi-k3"])
        self.assertEqual([m["name"] for m in SPECS["kimi_api"]["models"]], ["Kimi K3.1", "Kimi K3"])
        self.assertEqual([m["id"] for m in SPECS["kimi_api"]["models"] if m["default"]], ["kimi-k3.1-pro"])
        self.assertEqual([m["id"] for m in SPECS["kimi_team"]["models"]], ["kimi-k3.1-pro", "kimi-k3"])
        self.assertNotIn("kimi-k3.1-pro-highspeed", [m["id"] for m in SPECS["kimi_api"]["models"]])
        self.assertEqual([m["id"] for m in SPECS["deepseek_api"]["models"]], ["deepseek-flash", "deepseek-v4-pro"])
        self.assertEqual([m["id"] for m in SPECS["deepseek_api"]["models"] if m["default"]], ["deepseek-flash"])
        self.assertEqual([m["id"] for m in SPECS["qwen_api"]["models"]], ["qwen4-max", "qwen4-35b-a3b"])
        self.assertEqual([m["id"] for m in SPECS["qwen_api"]["models"] if m["default"]], ["qwen4-max"])

    def test_deepseek_and_qwen_personal_api_connections_and_codex_catalogs(self):
        """Individual BYOK DeepSeek API and Qwen API connect over Codex Responses with exact capabilities."""
        legacy_ds = check_connection("deepseek_api", KEY,
                                     lambda _req: {"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}]})
        self.assertEqual((legacy_ds.state, legacy_ds.models), ("no_models", []))

        expected = (
            ("deepseek_api", "DEEPSEEK", "https://api.deepseek.com/v1", "ANGELO_DEEPSEEK_API_KEY",
             "deepseek-flash", "1048576",
             {"deepseek-flash": (1048576, ["text", "image"]), "deepseek-v4-pro": (1048576, ["text"])}),
            ("qwen_api", "QWEN", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "ANGELO_QWEN_API_KEY",
             "qwen4-max", "1000000",
             {"qwen4-max": (1000000, ["text", "image"]), "qwen4-35b-a3b": (1000000, ["text", "image"])}),
        )
        with tempfile.TemporaryDirectory() as directory:
            store = ConnectionStore(directory)
            for mode, provider, base_url, env_key, default_model, default_ctx, model_caps in expected:
                with self.subTest(mode=mode):
                    record = store.add(provider, "API_KEY")
                    self.assertEqual(record["mode"], mode)
                    req = probe_request(mode, KEY)
                    self.assertEqual(req.full_url, base_url + "/models")
                    res = check_connection(mode, KEY, lambda _r, m=mode: catalog(m))
                    self.assertTrue(res.verified)
                    self.assertEqual([m["id"] for m in res.models], list(model_caps))
                    with patch.dict(os.environ, {
                        "DEEPSEEK_API_KEY": "leaked-ds", "DASHSCOPE_API_KEY": "leaked-dash",
                        "QWEN_API_KEY": "leaked-qwen", env_key: "leaked-env",
                    }):
                        command, env = codex_command("/official/codex", mode, directory, True, record["id"], KEY)
                    config = dict(v.split("=", 1) for i, v in enumerate(command) if i > 0 and command[i - 1] == "-c")
                    self.assertEqual(env[env_key], KEY)
                    for dropped in ("DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "QWEN_API_KEY"):
                        self.assertNotIn(dropped, env)
                    self.assertEqual(json.loads(config[f"model_providers.{mode}.base_url"]), base_url)
                    self.assertEqual(json.loads(config[f"model_providers.{mode}.env_key"]), env_key)
                    self.assertEqual(json.loads(config["model"]), default_model)
                    self.assertEqual(config["model_context_window"], default_ctx)
                    self.assertEqual(json.loads(config["model_reasoning_effort"]), "high")
                    self.assertEqual(config["web_search"], '"disabled"')
                    catalog_path = Path(json.loads(config["model_catalog_json"]))
                    written = {m["slug"]: m for m in json.loads(catalog_path.read_text(encoding="utf-8"))["models"]}
                    self.assertEqual(set(written), set(model_caps))
                    for mid, (win, modalities) in model_caps.items():
                        self.assertEqual((written[mid]["context_window"], written[mid]["max_context_window"]), (win, win))
                        self.assertEqual(written[mid]["input_modalities"], modalities)
                        self.assertEqual(written[mid]["truncation_policy"], {"mode": "bytes", "limit": 10000})
                        self.assertFalse(written[mid]["use_responses_lite"])

    def test_minimax_m4_is_the_sole_selectable_minimax_model(self):
        listed = check_connection("minimax_api", KEY, lambda request: catalog("minimax_api"))
        self.assertEqual([m["id"] for m in listed.models], ["MiniMax-M4"])
        self.assertEqual([m["id"] for m in listed.models if m["default"]], ["MiniMax-M4"])
        m3_only = check_connection("minimax_api", KEY, lambda request: {"data": [{"id": "MiniMax-M3"}]})
        self.assertEqual(m3_only.state, "no_models")
        self.assertEqual(m3_only.models, [])
        self.assertEqual([m["id"] for m in SPECS["minimax_team"]["models"]], ["MiniMax-M4"])
        with tempfile.TemporaryDirectory() as directory:
            for mode in ("minimax_api", "minimax_team"):
                command, _env = codex_command("/official/codex", mode, directory, True, api_key=KEY)
                config = dict(v.split("=", 1) for i, v in enumerate(command) if i > 0 and command[i - 1] == "-c")
                self.assertEqual(json.loads(config["model"]), "MiniMax-M4")
                self.assertEqual(config["model_context_window"], "1000000")
                self.assertEqual(json.loads(config["model_reasoning_effort"]), "high")
                catalog_path = Path(json.loads(config["model_catalog_json"]))
                self.assertTrue(catalog_path.is_file(), mode)
                written = {m["slug"]: m for m in json.loads(catalog_path.read_text(encoding="utf-8"))["models"]}
                self.assertEqual(set(written), {"MiniMax-M4"})
                self.assertEqual((written["MiniMax-M4"]["context_window"], written["MiniMax-M4"]["max_context_window"]),
                                 (1000000, 1000000))
                self.assertEqual(written["MiniMax-M4"]["truncation_policy"], {"mode": "bytes", "limit": 10000})
                self.assertFalse(written["MiniMax-M4"]["use_responses_lite"])

    def test_saved_minimax_m3_pin_migrates_seamlessly_to_m4_in_settings_and_rpcs(self):
        """Saved MiniMax-M3 chat pins (fresh & resumed), connection defaults, and team policy resolve to M4."""
        from angelo_agent import custom_endpoints, managed_policy
        from angelo_agent.chat_settings import clean_options, selected_model
        from angelo_agent.routing import TOOLSET_VERSION

        def run_reloaded(raw_chat_model, raw_connection_model, *, raw_effort="", native_id=None):
            calls = []
            with tempfile.TemporaryDirectory() as directory:
                store = ConnectionStore(directory)
                record = store.add("MINIMAX", "API_KEY")
                # Write pre-2.3.0 legacy connections.json directly on disk so reload exercises migration on load.
                if raw_connection_model:
                    raw_conn = json.loads(store.path.read_text(encoding="utf-8"))
                    raw_conn["connections"][0]["model"] = raw_connection_model
                    store.path.write_text(json.dumps(raw_conn), encoding="utf-8")

                import uuid
                session_id = str(uuid.uuid4())
                writer = Controller(directory, session_id=session_id)
                writer.state["messages"] = [{"role": "user", "text": "Earlier turn on MiniMax"}]
                writer.select("minimax_api", {"connection_id": record["id"], "model": ""},
                              KEY, record["id"], SPECS["minimax_api"]["models"])
                writer.state["toolset_version"] = TOOLSET_VERSION
                if native_id:
                    from angelo_agent.routing import route_key
                    writer.state["native_id"] = native_id
                    writer.state["runtime_sessions"][route_key(record["id"], "minimax_api")] = {
                        "native_id": native_id, "toolset_version": TOOLSET_VERSION, "model": "MiniMax-M3",
                    }
                writer.save()
                writer.close()
                # Write pre-2.3.0 legacy session JSON directly with raw MiniMax-M3 pin and optional M3 "none" effort.
                session_file = Path(directory) / "sessions" / f"{session_id}.json"
                raw_session = json.loads(session_file.read_text(encoding="utf-8"))
                raw_session["options"]["model"] = raw_chat_model
                if raw_effort:
                    raw_session["options"]["effort"] = raw_effort
                session_file.write_text(json.dumps(raw_session), encoding="utf-8")

                reloaded_store = ConnectionStore(directory)
                saved_record = reloaded_store.records[record["id"]]
                reloaded = Controller(directory, session_id=session_id)
                self.assertEqual(reloaded.state["provider"], "minimax_api")
                expected_chat = "MiniMax-M4" if raw_chat_model else ""
                expected_conn = "MiniMax-M4" if raw_connection_model else ""
                self.assertEqual(reloaded.state["options"]["model"], expected_chat)
                self.assertEqual(saved_record.get("model", ""), expected_conn)
                reloaded.api_key = KEY   # As ui.get_controller() restores the connection's key on reload.
                reloaded.select("minimax_api",
                                {"connection_id": saved_record["id"], "model": saved_record.get("model", ""),
                                 "auth_directory": directory},
                                KEY, saved_record["id"], SPECS["minimax_api"]["models"])
                self.assertEqual(selected_model(reloaded)["id"], "MiniMax-M4")
                listed = check_connection("minimax_api", KEY, lambda request: catalog("minimax_api"))

                class FakeRpc:
                    def __init__(self, _cmd, *, on_event=None, **_kwargs):
                        self.closed = threading.Event()
                        self.on_event = on_event

                    def request(self, method, params=None, **_kwargs):
                        calls.append((method, dict(params or {})))
                        if method == "initialize":
                            return {"userAgent": "angelo_blender/0.171.0 (test)"}
                        if method == "config/read":
                            return {"config": {"mcp_servers": {}}}
                        if method in ("thread/start", "thread/resume"):
                            tid = (params or {}).get("threadId") or "thr-reloaded"
                            return {"thread": {"id": tid}, "model": (params or {}).get("model")}
                        if method == "turn/start":
                            tid = params["threadId"]
                            if self.on_event:
                                self.on_event("turn/started", {"threadId": tid, "turn": {"id": "turn-1"}})
                                self.on_event("item/completed", {
                                    "threadId": tid, "turnId": "turn-1",
                                    "item": {"type": "agentMessage", "id": "msg-1", "text": "ok"},
                                })
                                self.on_event("turn/completed", {
                                    "threadId": tid, "turn": {"id": "turn-1", "status": "completed", "durationMs": 5},
                                })
                            return {"turn": {"id": "turn-1", "status": "inProgress"}}
                        return {}

                    def notify(self, _method, _params=None):
                        pass

                    def close(self):
                        self.closed.set()

                try:
                    with patch("angelo_agent.providers.check_connection", return_value=listed), \
                            patch("angelo_agent.providers.find_executable", return_value="/official/codex"), \
                            patch("angelo_agent.providers.JsonRpcProcess", FakeRpc):
                        send_and_wait(reloaded, "Check scene")
                    errors = [m for m in reloaded.state["messages"] if m.get("role") == "error"]
                    self.assertEqual(errors, [])
                finally:
                    reloaded.close()
            return calls

        cases = (
            ("saved_chat_m3_start_with_none_effort", "MiniMax-M3", "", "none", None, "thread/start", "high"),
            ("saved_chat_m3_resume", "MiniMax-M3", "", "high", "thr-old", "thread/resume", "high"),
            ("saved_connection_m3", "", "MiniMax-M3", "", None, "thread/start", "low"),
            ("unpinned_defaults_to_m4", "", "", "", None, "thread/start", "low"),
        )
        for label, chat_model, conn_model, effort, native_id, open_method, expected_effort in cases:
            with self.subTest(case=label):
                calls = run_reloaded(chat_model, conn_model, raw_effort=effort, native_id=native_id)
                (open_params,) = [params for method, params in calls if method == open_method]
                (turn_params,) = [params for method, params in calls if method == "turn/start"]
                self.assertEqual(open_params["model"], "MiniMax-M4")
                self.assertEqual(turn_params["model"], "MiniMax-M4")
                if native_id:
                    self.assertEqual(open_params["threadId"], native_id)
                    self.assertEqual(turn_params["threadId"], native_id)
                self.assertEqual(turn_params["effort"], expected_effort)
                self.assertIn(turn_params["effort"], SPECS["minimax_api"]["models"][0]["efforts"])

        # Team policy CustomEndpoints referencing profile "MiniMax-M3" also resolves cleanly to "MiniMax-M4".
        policy = managed_policy.combine([(
            "policy", {
                "Organization": "2b8c4d1e-5f6a-4b7c-8d9e-0f1a2b3c4d5e",
                "CustomEndpoints": [{
                    "id": "d" * 32, "name": "Studio MiniMax", "baseUrl": "https://minimax-gw.example",
                    "formats": {"openai-responses": {"path": "/v1"}},
                    "models": [{"id": "team-m3", "format": "openai-responses", "profile": "MiniMax-M3"}],
                }],
            },
        )])
        self.assertEqual(policy.problems, ())
        self.assertEqual(policy.custom_endpoints[0].models[0].profile, "MiniMax-M4")
        self.assertEqual(custom_endpoints.endpoint({
            "id": "d" * 32, "name": "Studio MiniMax", "baseUrl": "https://minimax-gw.example",
            "formats": {"openai-responses": {"path": "/v1"}},
            "models": [{"id": "team-m3", "format": "openai-responses", "profile": "MiniMax-M3"}],
        }).models[0].profile, "MiniMax-M4")

    def test_catalog_without_requested_model_is_not_a_usable_connection(self):
        result = check_connection("kimi_api", KEY, lambda request: {"data": [{"id": "other-embedding"}]})
        self.assertTrue(result.verified)
        self.assertEqual(result.state, "no_models")
        self.assertEqual(result.models, [])

    def test_image_model_names_are_preserved_without_silent_substitution(self):
        result = check_connection("openai_images_api", KEY, lambda request: catalog("openai_images_api"))
        self.assertEqual([m["id"] for m in result.models], ["gpt-image-2.5-flare", "gpt-image-2.5-sunburst"])
        response = {"models": [{"name": "models/gemini-3.1-flash-image"}, {"name": "models/gemini-3-pro-image"},
                               {"name": "models/unrelated-chat-model"}]}
        result = check_connection("gemini_images_api", KEY, lambda request: response)
        self.assertEqual([m["name"] for m in result.models], ["Nano Banana 2", "Nano Banana Pro"])
        # Nano Banana 2.1 is the default only when this key's catalog lists it.
        self.assertEqual([m["id"] for m in result.models if m["default"]], ["gemini-3.1-flash-image"])
        response["models"].append({"name": "models/gemini-nano-banana-2.1"})
        result = check_connection("gemini_images_api", KEY, lambda request: response)
        self.assertEqual([m["name"] for m in result.models], ["Nano Banana 2.1", "Nano Banana 2", "Nano Banana Pro"])
        self.assertEqual([m["id"] for m in result.models if m["default"]], ["gemini-nano-banana-2.1"])

    def test_credit_checks_are_non_generation_and_keep_decimal_balances(self):
        for mode, response in (("tripo_api", {"code": 0, "data": {"balance": 42.25}}), ("meshy_api", {"balance": 0})):
            result = check_connection(mode, KEY, lambda request: response)
            self.assertTrue(result.verified)
            self.assertEqual(result.balance, 42.25 if mode == "tripo_api" else 0)
            self.assertTrue(all(m["access"] == "not_checked" for m in result.models))
        for value in (None, "50", True, -1, float("inf")):
            with self.assertRaises(ConnectionCheckError):
                check_connection("meshy_api", KEY, lambda request: {"balance": value})

    def test_seedream_saves_binding_but_does_not_fake_verification(self):
        transport = Mock()
        result = check_connection("seedream_api", KEY, transport)
        transport.assert_not_called()
        self.assertFalse(result.verified)
        self.assertEqual(result.state, "configured")
        self.assertEqual(result.models[0]["id"], "dola-seedream-5-5-261028")

    def test_invalid_keys_and_provider_error_envelopes_fail_closed(self):
        for key in ("", "bad\nheader", "token with space", "x" * 4097):
            transport = Mock()
            with self.assertRaises(ValueError):
                check_connection("kimi_api", key, transport)
            transport.assert_not_called()
        for value in ({"code": 1002, "message": KEY}, {"error": {"message": KEY}}, {"data": "wrong"}):
            with self.assertRaises(ConnectionCheckError) as error:
                check_connection("kimi_api", KEY, lambda request: value)
            self.assertNotIn(KEY, str(error.exception))

    def test_redirects_do_not_forward_the_credential(self):
        request = probe_request("grok_api", KEY)
        with self.assertRaises(ConnectionCheckError):
            _NoRedirect().redirect_request(request, None, 302, "redirect", {}, "https://other.invalid/")

    def test_background_check_result_is_ignored_after_key_change_or_removal(self):
        started, release = threading.Event(), threading.Event()
        def transport(request):
            started.set()
            release.wait(CAP_S)
            return catalog("kimi_api")
        checker = ApiConnections(transport)
        checker.start({"id": "connection", "mode": "kimi_api"}, KEY)
        self.assertTrue(started.wait(CAP_S))
        checker.invalidate("connection")
        release.set()
        event = checker.events.get(timeout=CAP_S)
        checker.events.put(event)
        self.assertEqual(checker.pump(), [])
        self.assertNotIn("connection", checker.results)
        checker.close()

    def test_background_error_does_not_expose_headers_or_keys(self):
        checker = ApiConnections(lambda request: (_ for _ in ()).throw(RuntimeError(str(request.headers))))
        checker.start({"id": "connection", "mode": "kimi_api"}, KEY)
        event = checker.events.get(timeout=CAP_S)
        checker.events.put(event)
        checker.pump()
        self.assertNotIn(KEY, checker.results["connection"].message)
        checker.close()

    def test_custom_providers_have_isolated_native_profiles_and_explicit_env_keys(self):
        inherited = {"OPENAI_API_KEY": "other", "ANTHROPIC_API_KEY": "other", "KIMI_API_KEY": "other",
                     "MINIMAX_API_KEY": "other", "CODEX_HOME": "/unrelated", "OPENAI_BASE_URL": "https://other.invalid"}
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, inherited):
            # Responses providers; a mode on a wire only Angelo's runtime has (Gemini) refuses this Codex and has
            # its own invariants (test_native_gemini_connection.py).
            for mode in sorted(m for m in EXTERNAL_CODEX_MODES if not runtime_wire(m)):
                command, env = codex_command("/official/codex", mode, directory, True, api_key=KEY)
                config = dict(v.split("=", 1) for i, v in enumerate(command) if i > 0 and command[i-1] == "-c")
                spec = SPECS[mode]
                self.assertEqual(env[spec["env_key"]], KEY)
                self.assertNotIn(KEY, str(command))
                self.assertTrue(env["CODEX_HOME"].startswith(directory))
                self.assertEqual(json.loads(config["model_provider"]), mode)
                self.assertEqual(json.loads(config[f"model_providers.{mode}.base_url"]), spec["base_url"])
                self.assertEqual(config[f"model_providers.{mode}.requires_openai_auth"], "false")
                self.assertEqual(json.loads(config[f"model_providers.{mode}.wire_api"]), "responses")
                # A provider's own API is never sent a compressed body; only the team gateway decodes one.
                self.assertFalse(any(".capabilities." in key for key in config), mode)
                self.assertNotIn("OPENAI_API_KEY", env)
                self.assertNotIn("ANTHROPIC_API_KEY", env)
                self.assertNotIn("KIMI_API_KEY", env)

    def test_genai_cannot_enter_model_catalog_or_delegate_pool(self):
        with tempfile.TemporaryDirectory() as directory:
            store, catalogs = ConnectionStore(directory), ModelCatalogs(directory)
            image = store.add("TRIPO", "API_KEY", group=GENAI)
            code = store.add("KIMI", "API_KEY")
            catalogs.entries = {image["id"]: SPECS[image["mode"]]["models"], code["id"]: SPECS[code["mode"]]["models"]}
            choices = catalogs.choices(list(store.records.values()))
            self.assertEqual({m["connection_id"] for m in choices}, {code["id"]})
            with patch("angelo_agent.catalogs.threading.Thread") as worker:
                catalogs.refresh(image, {}, KEY)
                worker.assert_not_called()
            catalogs.close()

    def test_generation_bindings_resolve_only_the_selected_service_model(self):
        transport = Mock(return_value=catalog("openai_images_api"))
        health = check_connection("openai_images_api", KEY, transport)
        binding = bind_generation({"id": "images", "mode": "openai_images_api"}, KEY, health)
        self.assertEqual(binding.endpoint("image", "gpt-image-2.5-flare"), "https://api.openai.com/v1/images/generations")
        self.assertEqual(binding.request_headers(), {"Authorization": "Bearer " + KEY})
        self.assertNotIn(KEY, repr(binding))
        self.assertEqual(transport.call_count, 1, "Creating a binding makes no network or generation request")
        for operation, model in (("text_to_3d", "gpt-image-2.5-flare"), ("image", "kimi-k3")):
            with self.assertRaises(ValueError):
                binding.endpoint(operation, model)
        with self.assertRaises(ValueError):
            bind_generation({"id": "coding", "mode": "kimi_api"}, KEY, health)
        with self.assertRaises(ValueError):
            bind_generation({"id": "images", "mode": "openai_images_api"}, KEY, CheckResult("failed", "Failed"))

    def test_flat_rate_plan_connections_minimax_mplan_and_kimi_code(self):
        """MiniMax M Plan and Kimi Code use plan_terms, isolated env keys, plan billing, and key-auth UI."""
        from types import SimpleNamespace
        from angelo_agent import provider_registry, providers_menu, providers_page_model, saved_keys_ui, usage_view

        expected = {
            "minimax_plan": {
                "provider": "MINIMAX", "name": "MiniMax M Plan", "base_url": "https://api.minimax.io/v1",
                "env_key": "ANGELO_MINIMAX_PLAN_KEY", "key_url": "https://platform.minimax.io/console/plan",
                "terms_url": "https://platform.minimax.io/protocol/terms-of-service",
                "note_part": "M Plan", "models": ["MiniMax-M4"], "web_search": '"disabled"',
            },
            "kimi_code_plan": {
                "provider": "KIMI", "name": "Kimi Code", "base_url": "https://api.kimi.ai/coding/v1",
                "env_key": "ANGELO_KIMI_CODE_KEY", "key_url": "https://www.kimi.ai/code/console",
                "terms_url": "https://www.kimi.com/code/docs/en/kimi-code/membership.html",
                "note_part": "Kimi Code", "models": ["k3.1-pro", "k3"], "web_search": '"live"',
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            store = ConnectionStore(directory)
            for mode, want in expected.items():
                with self.subTest(mode=mode):
                    spec = SPECS[mode]
                    self.assertEqual((spec["group"], spec["provider"], spec["method"], spec["runtime"], spec["name"]),
                                     (CODING, want["provider"], "SUBSCRIPTION", "codex", want["name"]))
                    self.assertEqual((spec["base_url"], spec["env_key"], spec["key_url"]),
                                     (want["base_url"], want["env_key"], want["key_url"]))
                    self.assertEqual([m["id"] for m in spec["models"]], want["models"])
                    self.assertNotIn("k3.1-pro-highspeed", [m["id"] for m in spec["models"]])
                    terms = provider_registry.plan_terms(mode)
                    self.assertIsNotNone(terms)
                    self.assertIn(want["note_part"], terms["note"])
                    if mode == "kimi_code_plan":
                        self.assertIn("overseas", terms["note"].lower())
                        self.assertIn("api.kimi.ai", terms["note"])
                    self.assertEqual(terms["url"], want["terms_url"])
                    self.assertTrue(provider_registry.uses_key(mode))
                    self.assertFalse(provider_registry.is_native_signin(mode))
                    self.assertEqual(provider_registry.billing_kind(mode), "SUBSCRIPTION")
                    self.assertEqual(provider_registry.billing_label(mode), provider_registry.SUBSCRIPTION)
                    self.assertEqual(usage_view.billing(mode), usage_view.PLAN)

                    # Own key isolated from pay-per-token API key and inherited copies dropped.
                    record = store.add(want["provider"], "SUBSCRIPTION")
                    self.assertEqual((record["mode"], record["name"]), (mode, want["name"]))
                    self.assertTrue(saved_keys_ui.uses_saved_key(record))
                    with patch.dict(os.environ, {
                        "ANGELO_MINIMAX_API_KEY": "payg-mm", "ANGELO_KIMI_API_KEY": "payg-kimi",
                        want["env_key"]: "leaked-plan",
                    }):
                        command, env = codex_command("/official/codex", mode, directory, True, record["id"], KEY)
                    config = dict(v.split("=", 1) for i, v in enumerate(command) if i > 0 and command[i - 1] == "-c")
                    self.assertEqual(env[want["env_key"]], KEY)
                    self.assertNotIn("ANGELO_MINIMAX_API_KEY", env)
                    self.assertNotIn("ANGELO_KIMI_API_KEY", env)
                    self.assertEqual(json.loads(config[f"model_providers.{mode}.base_url"]), want["base_url"])
                    self.assertEqual(json.loads(config[f"model_providers.{mode}.env_key"]), want["env_key"])
                    self.assertEqual(config["web_search"], want["web_search"])

                    # AI Providers row shows plan_terms note and offers Replace key (never browser Sign in again).
                    fake_ui = SimpleNamespace(
                        connection_ready=lambda _r: False,
                        connection_status=lambda _r: "Enter API key to connect",
                        catalogs=lambda: SimpleNamespace(entries={record["id"]: spec["models"]}),
                        _memory_keys={},
                        _api_connections=SimpleNamespace(results={}),
                        _authentication=SimpleNamespace(running=set()),
                    )
                    row = providers_page_model._connection_row(fake_ui, record, CODING)
                    self.assertEqual(row["name"], want["name"])
                    self.assertEqual(row["tag"], "Subscription")
                    self.assertIn(("info", terms["note"], "muted"), row["facts"])
                    self.assertEqual(row["fix"][0], "Replace key…")
                    menu_labels = [label for label, _act, _val in providers_menu.items(fake_ui, record)]
                    self.assertIn("Replace key…", menu_labels)
                    self.assertNotIn("Sign in again", menu_labels)

                    # ConnectionSheet treats flat-rate plans as key-authenticated with their own key_url and plan_terms.
                    fake_bpy = SimpleNamespace(context=None, ops=None, app=None, types=SimpleNamespace(Operator=object))
                    with patch.dict(sys.modules, {"bpy": fake_bpy,
                                      "angelo_agent.ui": SimpleNamespace(methods=provider_registry.methods)}):
                        from angelo_agent import providers_sheet, ui_kit_field as field
                        sheet = object.__new__(providers_sheet.ConnectionSheet)
                        sheet.__dict__.update(
                            connection_id="", editing=False, group=CODING, provider=want["provider"],
                            method="SUBSCRIPTION", name=field.FieldState(), key=field.FieldState(secret=True),
                            model=field.FieldState(), remember=True, reuse_chosen=True, reuse=False,
                            advanced=False, select_open=False, highlight=None, status=None, _version=0,
                        )
                        self.assertTrue(sheet._uses_key())
                        self.assertEqual(sheet._key_url(), want["key_url"])
                        sheet.submit(SimpleNamespace())
                    self.assertEqual(sheet.status[0], "error")
                    self.assertIn("API key", sheet.status[1])

    def test_minimax_m_plan_refuses_payg_key_and_clears_key_on_method_switch(self):
        """MUST 1a & r3 MUST 2 + SHOULD A: MiniMax key mismatches are refused in BOTH directions (PAYG on
        minimax_plan AND sk-cp- on minimax_api, entered and restored), M Plan requires documented
        base_resp.status_code == 0 on /v1/token_plan/remains, and method/provider switches clear entered keys."""
        from angelo_agent import connection_form, provider_registry, providers_page_model, saved_keys_ui
        from angelo_agent.saved_keys import account_name, profile_id
        from test_native_saved_keys import FakeBackend

        # 1. PAYG keys (sk-api-…, legacy non-sk-cp-) are refused on minimax_plan BEFORE any network probe.
        for bad_key in (MINIMAX_PAYG_KEY, "eyJhbGciOiJIUzI1NiJ9.legacy-payg", KEY):
            with self.subTest(direction="payg_on_plan", bad_key=bad_key[:12]):
                transport = Mock(side_effect=AssertionError("must never send PAYG key on minimax_plan"))
                with self.assertRaises(ValueError) as ctx:
                    check_connection("minimax_plan", bad_key, transport)
                self.assertIn("MiniMax M Plan", str(ctx.exception))
                self.assertIn("sk-cp-", str(ctx.exception))
                self.assertIn("pay-as-you-go", str(ctx.exception).lower())
                transport.assert_not_called()

                checker = ApiConnections(transport)
                checker.start({"id": "mplan-bad", "mode": "minimax_plan"}, bad_key)
                event = checker.events.get(timeout=CAP_S)
                checker.events.put(event)
                checker.pump()
                res = checker.results["mplan-bad"]
                self.assertEqual(res.state, "failed")
                self.assertFalse(res.verified)
                self.assertEqual(res.models, [])
                self.assertNotIn(bad_key, res.message)
                label, tone, _ = providers_page_model.readiness(False, res.message, CODING)
                self.assertEqual((label, tone), ("Key rejected", "coral"))
                checker.close()

        # 1b. Opposite direction (r3 MUST 2): sk-cp- plan keys are refused on minimax_api pointing to Subscription.
        transport_api = Mock(side_effect=AssertionError("must never send sk-cp- plan key on minimax_api"))
        with self.assertRaises(ValueError) as ctx:
            check_connection("minimax_api", MINIMAX_PLAN_KEY, transport_api)
        self.assertIn("MiniMax API", str(ctx.exception))
        self.assertIn("sk-cp-", str(ctx.exception))
        self.assertIn("Subscription", str(ctx.exception))
        transport_api.assert_not_called()

        checker_api = ApiConnections(transport_api)
        checker_api.start({"id": "mmapi-bad", "mode": "minimax_api"}, MINIMAX_PLAN_KEY)
        event = checker_api.events.get(timeout=CAP_S)
        checker_api.events.put(event)
        checker_api.pump()
        res_api = checker_api.results["mmapi-bad"]
        self.assertEqual(res_api.state, "failed")
        self.assertFalse(res_api.verified)
        self.assertEqual(res_api.models, [])
        self.assertNotIn(MINIMAX_PLAN_KEY, res_api.message)
        self.assertIn("Subscription", res_api.message)
        self.assertEqual(providers_page_model.readiness(False, res_api.message, CODING)[:2], ("Key rejected", "coral"))
        checker_api.close()

        # 1c. Restored keys via saved_keys_ui are ALSO refused in BOTH directions without storing or probing.
        for label, method, stored_secret, expected_hint in (
            ("restored_plan_key_on_api", "API_KEY", MINIMAX_PLAN_KEY, "Subscription"),
            ("restored_payg_key_on_plan", "SUBSCRIPTION", MINIMAX_PAYG_KEY, "sk-cp-"),
        ):
            with self.subTest(direction=label), tempfile.TemporaryDirectory() as directory:
                store = ConnectionStore(directory)
                rec = store.add("MINIMAX", method)
                checker = ApiConnections(Mock(side_effect=AssertionError("restored mismatch must never probe")))
                fake_ui = SimpleNamespace(
                    connection_directory=lambda: str(store.directory),
                    connections=lambda: store,
                    _memory_keys={},
                    _api_connections=checker,
                    replace_connection_key=Mock(side_effect=AssertionError("must not store mismatched key")),
                )
                backend = FakeBackend()
                backend.items[account_name(rec["id"], profile_id(store.directory))] = stored_secret
                self.addCleanup(saved_keys_ui.close)
                saved_keys_ui.start(fake_ui, background=False, platform="darwin", backend=backend)
                deadline = time.monotonic() + CAP_S
                while time.monotonic() < deadline:
                    saved_keys_ui.pump(fake_ui)
                    if not saved_keys_ui._vault._pending:
                        break
                    time.sleep(0.005)
                self.assertNotIn(rec["id"], fake_ui._memory_keys)
                fake_ui.replace_connection_key.assert_not_called()
                self.assertEqual(saved_keys_ui._vault.state[rec["id"]], ("load", "rejected"))
                failed = checker.results.get(rec["id"])
                self.assertIsNotNone(failed)
                self.assertEqual(failed.state, "failed")
                self.assertFalse(failed.verified)
                self.assertIn(expected_hint, failed.message)
                self.assertNotIn(stored_secret, failed.message)
                self.assertEqual(providers_page_model.readiness(False, failed.message, CODING)[:2],
                                 ("Key rejected", "coral"))
                checker.close()
                saved_keys_ui.close()

        # 2. Even an sk-cp- key without documented base_resp.status_code == 0 + active remains is refused (SHOULD A).
        active_remains = [{"model_name": "MiniMax-M*", "current_interval_total_count": 1500}]
        for label, remains_payload in (
            ("status_1004", {"base_resp": {"status_code": 1004, "status_msg": "invalid api key"}}),
            ("status_2049", {"base_resp": {"status_code": 2049, "status_msg": "not a plan key"}}),
            ("missing_base_resp", {"model_remains": active_remains}),
            ("empty_base_resp", {"base_resp": {}, "model_remains": active_remains}),
            ("bool_status_code", {"base_resp": {"status_code": False}, "model_remains": active_remains}),
            ("empty_remains", {"base_resp": {"status_code": 0}, "model_remains": []}),
            ("zero_quota", {"base_resp": {"status_code": 0},
                            "model_remains": [{"model_name": "MiniMax-M*", "current_interval_total_count": 0}]}),
            ("missing_remains", {"base_resp": {"status_code": 0}, "data": [{"id": "MiniMax-M4"}]}),
        ):
            with self.subTest(remains_case=label):
                seen_urls = []

                def reject_transport(req):
                    seen_urls.append(req.full_url)
                    return remains_payload

                with self.assertRaises(ConnectionCheckError) as ctx:
                    check_connection("minimax_plan", MINIMAX_PLAN_KEY, reject_transport)
                self.assertIn("MiniMax M Plan", str(ctx.exception))
                self.assertEqual(seen_urls, ["https://api.minimax.io/v1/token_plan/remains"],
                                 "must fail on plan entitlement before requesting /models")

        # 3. Valid M Plan key with active /v1/token_plan/remains + /v1/models succeeds.
        seen_ok = []

        def ok_transport(req):
            seen_ok.append(req.full_url)
            if req.full_url.endswith("/token_plan/remains"):
                return MPLAN_REMAINS_OK
            return catalog("minimax_plan")

        ok_res = check_connection("minimax_plan", MINIMAX_PLAN_KEY, ok_transport)
        self.assertEqual(ok_res.state, "verified")
        self.assertTrue(ok_res.verified)
        self.assertEqual([m["id"] for m in ok_res.models], ["MiniMax-M4"])
        self.assertEqual(seen_ok, ["https://api.minimax.io/v1/token_plan/remains", "https://api.minimax.io/v1/models"])

        # 4. ConnectionSheet refuses mismatched keys in BOTH MiniMax directions and clears key on switch.
        new_conn_mock = Mock()
        fake_bpy = SimpleNamespace(
            context=None, app=None, types=SimpleNamespace(Operator=object),
            ops=SimpleNamespace(angelo=SimpleNamespace(new_connection=new_conn_mock)),
        )
        host = SimpleNamespace(redraw=Mock(), close=Mock(), after=Mock())
        with patch.dict(sys.modules, {"bpy": fake_bpy,
                                      "angelo_agent.ui": SimpleNamespace(methods=provider_registry.methods)}):
            from angelo_agent import providers_sheet, ui_kit_field as field
            with patch.object(providers_sheet, "bpy", fake_bpy):
                sheet = object.__new__(providers_sheet.ConnectionSheet)
                sheet.__dict__.update(
                    connection_id="", editing=False, group=CODING, provider="MINIMAX",
                    method="SUBSCRIPTION", name=field.FieldState(), key=field.FieldState(text=MINIMAX_PAYG_KEY, secret=True),
                    model=field.FieldState(), remember=True, reuse_chosen=True, reuse=False,
                    advanced=False, select_open=False, highlight=None, status=None, _version=0, _key_target=None,
                )
                sheet.submit(host)
                self.assertEqual(sheet.status[0], "error")
                self.assertEqual(sheet.status[1], "This key can't be used")
                self.assertIn("MiniMax M Plan", sheet.status[2])
                self.assertIn("sk-cp-", sheet.status[2])
                new_conn_mock.assert_not_called()

                # Switching API key <-> Subscription clears the entered key in both directions.
                sheet.key.text, sheet.key.revealed = MINIMAX_PAYG_KEY, True
                sheet.act("method", "API_KEY", host)
                self.assertEqual(sheet.method, "API_KEY")
                self.assertEqual(sheet.key.text, "")
                self.assertFalse(sheet.key.revealed)
                self.assertIsNone(sheet.status)

                # Submitting sk-cp- plan key on MiniMax API is refused pointing to Subscription.
                sheet.key.text = MINIMAX_PLAN_KEY
                sheet.submit(host)
                self.assertEqual(sheet.status[0], "error")
                self.assertEqual(sheet.status[1], "This key can't be used")
                self.assertIn("MiniMax API", sheet.status[2])
                self.assertIn("Subscription", sheet.status[2])
                new_conn_mock.assert_not_called()

                sheet.key.text, sheet.key.revealed = MINIMAX_PAYG_KEY, True
                sheet.act("method", "SUBSCRIPTION", host)
                self.assertEqual(sheet.method, "SUBSCRIPTION")
                self.assertEqual(sheet.key.text, "")
                self.assertFalse(sheet.key.revealed)

                # Switching provider also clears the entered key.
                sheet.key.text = MINIMAX_PLAN_KEY
                sheet.act("provider", "KIMI", host)
                self.assertEqual(sheet.provider, "KIMI")
                self.assertEqual(sheet.key.text, "")

        # 5. Native props dialog callbacks (connection_form) also clear api_key on method/provider/group change.
        form = SimpleNamespace(group=CODING, provider="MINIMAX", method="API_KEY", api_key=MINIMAX_PAYG_KEY)
        connection_form.new_connection_method_changed(form, None)
        self.assertEqual(form.api_key, "")
        form.api_key = MINIMAX_PAYG_KEY
        connection_form.new_connection_provider_changed(form, None)
        self.assertEqual(form.api_key, "")
        form.api_key = MINIMAX_PAYG_KEY
        connection_form.new_connection_group_changed(form, None)
        self.assertEqual(form.api_key, "")

    def test_connection_forms_never_send_key_to_another_provider_including_rendered_group_click(self):
        """r3 MUST 1 (credential safety): clicking the rendered already-selected group control is a no-op
        (never resets Google -> OpenAI while keeping a Gemini key), and NO form path (ConnectionSheet or
        ANGELO_OT_new_connection) can send a key entered for provider/method X to any other provider/method."""
        from angelo_agent import card_kit as kit, connection_form, provider_registry, saved_keys_ui
        from test_native_notice_cards import FakeView

        sent = []

        def record_new_connection(*_args, **kwargs):
            sent.append(dict(kwargs))
            return {'CANCELLED'}

        clipboard_holder = SimpleNamespace(clipboard="")
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(window_manager=clipboard_holder), app=None,
            types=SimpleNamespace(Operator=object),
            ops=SimpleNamespace(angelo=SimpleNamespace(new_connection=Mock(side_effect=record_new_connection))),
        )
        fake_ui = SimpleNamespace(
            methods=provider_registry.methods,
            connections=lambda: SimpleNamespace(records={}),
            _authentication=SimpleNamespace(status={}),
            shown=str,
        )
        host = SimpleNamespace(redraw=Mock(), close=Mock(), after=Mock())

        def make_sheet(group, provider, method):
            from angelo_agent import providers_sheet, ui_kit_field as field
            sheet = object.__new__(providers_sheet.ConnectionSheet)
            sheet.__dict__.update(
                connection_id="", editing=False, group=group, provider=provider, method=method,
                name=field.FieldState(), key=field.FieldState(secret=True), model=field.FieldState(),
                remember=True, reuse_chosen=True, reuse=False, advanced=False, select_open=False,
                highlight=None, status=None, _version=0, _key_target=None,
            )
            return sheet

        from angelo_agent import connect_settle, native_suggestions  # noqa: F401 (import outside sys.modules patch)
        with patch.dict(sys.modules, {"bpy": fake_bpy, "angelo_agent.ui": fake_ui}):
            from angelo_agent import providers_sheet
        with patch.dict(sys.modules, {"bpy": fake_bpy, "angelo_agent.ui": fake_ui}), \
                patch.object(providers_sheet, "bpy", fake_bpy), \
                patch.object(saved_keys_ui, "available", lambda: True), \
                patch("angelo_agent.connection_access.personal_refusal_now", return_value=None):
            # 1. Exact repro through the RENDERED group control: CODING/GOOGLE + Gemini key -> click rendered CODING.
            gemini_key = "AIzaSy-fixture-gemini-key-only"
            sheet = make_sheet(CODING, "GOOGLE", "API_KEY")
            clipboard_holder.clipboard = gemini_key
            sheet.act("paste", "key", host)
            self.assertEqual(sheet.key.text, gemini_key)
            plan = sheet.layout(FakeView(), 900, 700, 1.0, kit.UiState())
            coding_rect = next(rect for rect, act, val in plan.hits if act == "group" and val == CODING)
            genai_rect = next(rect for rect, act, val in plan.hits if act == "group" and val == GENAI)
            hit_action, hit_value = kit.hit_test(plan, coding_rect[0] + coding_rect[2] / 2,
                                                 coding_rect[1] + coding_rect[3] / 2)
            self.assertEqual((hit_action, hit_value), ("group", CODING))
            sheet.act(hit_action, hit_value, host)
            self.assertEqual((sheet.group, sheet.provider, sheet.method), (CODING, "GOOGLE", "API_KEY"),
                             "clicking already-selected group must be a strict no-op, never resetting to OPENAI")
            self.assertEqual(sheet.key.text, gemini_key)
            sent.clear()
            sheet.submit(host)
            self.assertEqual(len(sent), 1)
            self.assertEqual((sent[0]["group"], sent[0]["provider"], sent[0]["method"], sent[0]["api_key"]),
                             (CODING, "GOOGLE", "API_KEY", gemini_key))

            # Clicking the OTHER rendered group control wipes the key immediately.
            clipboard_holder.clipboard = gemini_key
            sheet.act("paste", "key", host)
            hit_action, hit_value = kit.hit_test(plan, genai_rect[0] + genai_rect[2] / 2,
                                                 genai_rect[1] + genai_rect[3] / 2)
            self.assertEqual((hit_action, hit_value), ("group", GENAI))
            sheet.act(hit_action, hit_value, host)
            self.assertEqual(sheet.group, GENAI)
            self.assertEqual(sheet.key.text, "")
            sent.clear()
            sheet.submit(host)
            self.assertEqual(sent, [], "wiped key must refuse empty submit instead of sending prior key")

            # 2. Class-wide invariant across EVERY key-auth (group, provider, method) in MODE_BY_CONNECTION.
            for (group, provider, method), mode in sorted(provider_registry.MODE_BY_CONNECTION.items()):
                if not provider_registry.uses_key(mode):
                    continue
                secret = SPECS[mode].get("key_prefix", "") + f"secret-for-{mode}"
                other_group = GENAI if group == CODING else CODING
                # 2a. Clicking current rendered group is always a no-op; clicking other group always clears key.
                s = make_sheet(group, provider, method)
                clipboard_holder.clipboard = secret
                s.act("paste", "key", host)
                p = s.layout(FakeView(), 900, 700, 1.0, kit.UiState())
                same_rect = next(rect for rect, act, val in p.hits if act == "group" and val == group)
                other_rect = next(rect for rect, act, val in p.hits if act == "group" and val == other_group)
                a, v = kit.hit_test(p, same_rect[0] + same_rect[2] / 2, same_rect[1] + same_rect[3] / 2)
                s.act(a, v, host)
                self.assertEqual((s.group, s.provider, s.method, s.key.text), (group, provider, method, secret))
                a, v = kit.hit_test(p, other_rect[0] + other_rect[2] / 2, other_rect[1] + other_rect[3] / 2)
                s.act(a, v, host)
                self.assertEqual(s.key.text, "", f"{mode}: switching group must wipe key")

                # 2b. Switching to every other provider in the group clears the key and never sends it.
                for other_provider, _label in make_sheet(group, provider, method)._providers():
                    s2 = make_sheet(group, provider, method)
                    clipboard_holder.clipboard = secret
                    s2.act("paste", "key", host)
                    s2.act("provider", other_provider, host)
                    if other_provider != provider:
                        self.assertEqual(s2.key.text, "", f"{mode} -> {other_provider} must wipe key")
                        sent.clear()
                        s2.submit(host)
                        self.assertTrue(all(call.get("api_key") != secret for call in sent),
                                        f"key entered for {mode} leaked to {other_provider}")

                # 2c. Switching method clears the key and never sends it.
                for other_method in provider_registry.methods(group, provider):
                    if other_method == method:
                        continue
                    s3 = make_sheet(group, provider, method)
                    clipboard_holder.clipboard = secret
                    s3.act("paste", "key", host)
                    s3.act("method", other_method, host)
                    self.assertEqual(s3.key.text, "", f"{mode} -> {other_method} must wipe key")
                    sent.clear()
                    s3.submit(host)
                    self.assertTrue(all(call.get("api_key") != secret for call in sent),
                                    f"key entered for {mode} leaked across method switch to {other_method}")

                # 2d. Even direct mutation bypassing act() cannot smuggle a pasted key past submit()'s target bind.
                other_providers = [p_id for p_id, _ in make_sheet(group, provider, method)._providers() if p_id != provider]
                s4 = make_sheet(group, provider, method)
                clipboard_holder.clipboard = secret
                s4.act("paste", "key", host)
                s4.provider = other_providers[0]
                s4._fix_method()
                sent.clear()
                s4.submit(host)
                self.assertEqual(s4.key.text, "")
                self.assertTrue(all(call.get("api_key") != secret for call in sent))

                # 2e. Native props dialog (ANGELO_OT_new_connection / connection_form) clears api_key on every change.
                for trigger in (connection_form.new_connection_group_changed,
                                connection_form.new_connection_provider_changed,
                                connection_form.new_connection_method_changed):
                    form = SimpleNamespace(group=group, provider=provider, method=method, api_key=secret)
                    if trigger is connection_form.new_connection_group_changed:
                        form.group = other_group
                    trigger(form, None)
                    self.assertEqual(form.api_key, "", f"{mode}: {trigger.__name__} must clear api_key")
                # Even calling new_connection_group_changed on the same group clears api_key.
                same_form = SimpleNamespace(group=group, provider=provider, method=method, api_key=secret)
                connection_form.new_connection_group_changed(same_form, None)
                self.assertEqual(same_form.api_key, "")

            # 3. Kimi Code form displays the overseas-only note (SHOULD D).
            kimi_sheet = make_sheet(CODING, "KIMI", "SUBSCRIPTION")
            kimi_plan = kimi_sheet.layout(FakeView(), 900, 700, 1.0, kit.UiState())
            rendered_text = " ".join(
                str(part) for op in kimi_plan.ops for part in (op if isinstance(op, tuple) else ()) if isinstance(part, str)
            )
            self.assertIn("api.kimi.ai", rendered_text)
            self.assertIn("overseas", rendered_text.lower())

    def test_minimax_m3_migration_is_scoped_strictly_to_angelo_minimax_modes_not_custom_endpoints(self):
        """MUST 1c: Literal MiniMax-M3 on a custom/org endpoint stays MiniMax-M3 across reselect and reload,
        while Angelo's own MiniMax connections (minimax_api, minimax_plan, minimax_team) migrate M3 -> M4."""
        import uuid
        from angelo_agent import custom_endpoints, endpoint_connections, model_profiles
        from angelo_agent.chat_settings import clean_options, codex_turn_options, selected_model, stored_options
        from angelo_agent.routing import TOOLSET_VERSION, route_key

        # Direct helper scoping: only Angelo's own MiniMax modes migrate.
        for own_mode in ("minimax_api", "minimax_plan", "minimax_team"):
            self.assertEqual(model_profiles.migrate_model("MiniMax-M3", own_mode), "MiniMax-M4")
        org_ep = custom_endpoints.endpoint({
            "id": "a" * 32, "name": "Org MiniMax", "baseUrl": "https://org-mm.example",
            "formats": {"openai-responses": {"path": "/v1"}},
            "models": [
                {"id": "MiniMax-M3", "format": "openai-responses"},
                {"id": "MiniMax-M4", "format": "openai-responses", "profile": "MiniMax-M4"},
            ],
        })
        self.assertIsNotNone(org_ep)
        org_mode = endpoint_connections.mode_for(org_ep.id, "openai-responses")
        endpoint_connections.set_current((org_ep,), True)
        self.addCleanup(endpoint_connections.set_current, (), False)
        org_spec = endpoint_connections.build_spec(org_ep, "openai-responses")

        self.assertEqual(model_profiles.migrate_model("MiniMax-M3", org_mode), "MiniMax-M3")
        self.assertEqual(model_profiles.migrate_model("MiniMax-M3"), "MiniMax-M3")
        self.assertEqual(stored_options({"model": "MiniMax-M3"}, org_mode)["model"], "MiniMax-M3")
        self.assertEqual(stored_options({"model": "MiniMax-M3"})["model"], "MiniMax-M3")
        self.assertEqual(stored_options({"model": "MiniMax-M3"}, "minimax_api")["model"], "MiniMax-M4")

        for label, native_id, open_method in (
            ("org_reselect_and_reload_start", None, "thread/start"),
            ("org_reselect_and_reload_resume", "thr-org-m3", "thread/resume"),
        ):
            with self.subTest(case=label), tempfile.TemporaryDirectory() as directory:
                session_id = str(uuid.uuid4())
                conn_id = str(uuid.uuid4())
                ctrl = Controller(directory, session_id=session_id)
                ctrl.state["messages"] = [{"role": "user", "text": "Use literal MiniMax-M3 on org server"}]
                # Reselect literal MiniMax-M3 on the org endpoint.
                ctrl.choose_connection(
                    org_mode, {"connection_id": conn_id, "model": "", "auth_directory": directory},
                    KEY, conn_id, org_spec["models"], model="MiniMax-M3",
                )
                self.assertEqual(ctrl.state["options"]["model"], "MiniMax-M3")
                self.assertEqual(selected_model(ctrl)["id"], "MiniMax-M3")
                self.assertEqual(codex_turn_options(ctrl)["model"], "MiniMax-M3")
                ctrl.state["model"] = "MiniMax-M3"
                ctrl.state["toolset_version"] = TOOLSET_VERSION
                if native_id:
                    ctrl.state["native_id"] = native_id
                    ctrl.state["runtime_sessions"][route_key(conn_id, org_mode)] = {
                        "native_id": native_id, "toolset_version": TOOLSET_VERSION, "model": "MiniMax-M3",
                    }
                ctrl.save()
                ctrl.close()

                # Reload from disk: literal MiniMax-M3 must remain MiniMax-M3 everywhere.
                reloaded = Controller(directory, session_id=session_id)
                self.assertEqual(reloaded.state["provider"], org_mode)
                self.assertEqual(reloaded.state["options"]["model"], "MiniMax-M3")
                self.assertEqual(reloaded.state["model"], "MiniMax-M3")
                reloaded.select(
                    org_mode, {"connection_id": conn_id, "model": "", "auth_directory": directory},
                    KEY, conn_id, org_spec["models"],
                )
                if native_id:
                    self.assertEqual(reloaded._context_model, "MiniMax-M3")
                self.assertEqual(selected_model(reloaded)["id"], "MiniMax-M3")
                self.assertEqual(codex_turn_options(reloaded)["model"], "MiniMax-M3")

                # Drive ordinary Controller.send(): both open RPC and turn/start must send literal MiniMax-M3.
                calls = []

                class FakeRpc:
                    def __init__(self, _cmd, *, on_event=None, **_kwargs):
                        self.closed = threading.Event()
                        self.on_event = on_event

                    def request(self, method, params=None, **_kwargs):
                        calls.append((method, dict(params or {})))
                        if method == "initialize":
                            return {"userAgent": "angelo_blender/0.171.0 (test)"}
                        if method == "config/read":
                            return {"config": {"mcp_servers": {}}}
                        if method in ("thread/start", "thread/resume"):
                            tid = (params or {}).get("threadId") or "thr-org-new"
                            return {"thread": {"id": tid}, "model": (params or {}).get("model")}
                        if method == "turn/start":
                            tid = params["threadId"]
                            if self.on_event:
                                self.on_event("turn/started", {"threadId": tid, "turn": {"id": "turn-1"}})
                                self.on_event("item/completed", {
                                    "threadId": tid, "turnId": "turn-1",
                                    "item": {"type": "agentMessage", "id": "msg-1", "text": "ok"},
                                })
                                self.on_event("turn/completed", {
                                    "threadId": tid, "turn": {"id": "turn-1", "status": "completed", "durationMs": 5},
                                })
                            return {"turn": {"id": "turn-1", "status": "inProgress"}}
                        return {}

                    def notify(self, _method, _params=None):
                        pass

                    def close(self):
                        self.closed.set()

                try:
                    with patch("angelo_agent.endpoint_ui.send_refusal", return_value=None), \
                            patch("angelo_agent.providers.find_executable", return_value="/official/codex"), \
                            patch("angelo_agent.providers.JsonRpcProcess", FakeRpc):
                        send_and_wait(reloaded, "Check org literal M3")
                    self.assertEqual([m for m in reloaded.state["messages"] if m.get("role") == "error"], [])
                finally:
                    reloaded.close()

                (open_params,) = [params for method, params in calls if method == open_method]
                (turn_params,) = [params for method, params in calls if method == "turn/start"]
                self.assertEqual(open_params["model"], "MiniMax-M3")
                self.assertEqual(turn_params["model"], "MiniMax-M3")
                if native_id:
                    self.assertEqual(open_params["threadId"], native_id)
                    self.assertEqual(turn_params["threadId"], native_id)

        # r3 MUST 3: Deferred switch from minimax_api -> org endpoint with literal MiniMax-M3 survives reload + send.
        with self.subTest(case="deferred_switch_to_org_m3_reload_and_send"), tempfile.TemporaryDirectory() as directory:
            session_id = str(uuid.uuid4())
            mm_conn_id, org_conn_id = str(uuid.uuid4()), str(uuid.uuid4())
            ctrl = Controller(directory, session_id=session_id)
            ctrl.select("minimax_api", {"connection_id": mm_conn_id, "auth_directory": directory},
                        MINIMAX_PAYG_KEY, mm_conn_id, SPECS["minimax_api"]["models"])
            ctrl.busy = True   # Simulates an active turn while the person queues the org endpoint for the next turn.
            ctrl.choose_connection(
                org_mode, {"connection_id": org_conn_id, "model": "", "auth_directory": directory},
                KEY, org_conn_id, org_spec["models"], model="MiniMax-M3",
            )
            ctrl.busy = False
            ctrl.save()
            ctrl.close()

            reloaded = Controller(directory, session_id=session_id)
            self.assertEqual(reloaded.state["provider"], "minimax_api")
            self.assertEqual(reloaded.state["next_route"], {"provider": org_mode, "connection_id": org_conn_id})
            self.assertEqual(reloaded.state["options"]["model"], "MiniMax-M3",
                             "reload must migrate options using next_route's owning provider, never rewriting org M3")
            self.assertEqual(reloaded.selection_provider, org_mode)
            # Rehydrate the pending binding as ui does on reload, then drive ordinary Controller.send().
            reloaded._defer_binding(org_mode, {"connection_id": org_conn_id, "model": "", "auth_directory": directory},
                                    KEY, org_conn_id, org_spec["models"])
            calls = []

            class FakeDeferredRpc:
                def __init__(self, _cmd, *, on_event=None, **_kwargs):
                    self.closed = threading.Event()
                    self.on_event = on_event

                def request(self, method, params=None, **_kwargs):
                    calls.append((method, dict(params or {})))
                    if method == "initialize":
                        return {"userAgent": "angelo_blender/0.171.0 (test)"}
                    if method == "config/read":
                        return {"config": {"mcp_servers": {}}}
                    if method == "thread/start":
                        return {"thread": {"id": "thr-deferred-org"}, "model": (params or {}).get("model")}
                    if method == "turn/start":
                        tid = params["threadId"]
                        if self.on_event:
                            self.on_event("turn/started", {"threadId": tid, "turn": {"id": "turn-1"}})
                            self.on_event("item/completed", {
                                "threadId": tid, "turnId": "turn-1",
                                "item": {"type": "agentMessage", "id": "msg-1", "text": "ok"},
                            })
                            self.on_event("turn/completed", {
                                "threadId": tid, "turn": {"id": "turn-1", "status": "completed", "durationMs": 5},
                            })
                        return {"turn": {"id": "turn-1", "status": "inProgress"}}
                    return {}

                def notify(self, _method, _params=None):
                    pass

                def close(self):
                    self.closed.set()

            try:
                with patch("angelo_agent.endpoint_ui.send_refusal", return_value=None), \
                        patch("angelo_agent.providers.find_executable", return_value="/official/codex"), \
                        patch("angelo_agent.providers.JsonRpcProcess", FakeDeferredRpc):
                    send_and_wait(reloaded, "Run queued org M3")
                self.assertEqual([m for m in reloaded.state["messages"] if m.get("role") == "error"], [])
            finally:
                reloaded.close()

            (open_params,) = [params for method, params in calls if method == "thread/start"]
            (turn_params,) = [params for method, params in calls if method == "turn/start"]
            self.assertEqual(open_params["modelProvider"], org_mode)
            self.assertEqual(open_params["model"], "MiniMax-M3")
            self.assertEqual(turn_params["model"], "MiniMax-M3")

        # Symmetric check: deferred switch FROM org endpoint TO Angelo minimax_api migrates saved MiniMax-M3 -> M4.
        with self.subTest(case="deferred_switch_to_angelo_minimax_migrates_m3"), tempfile.TemporaryDirectory() as directory:
            session_id = str(uuid.uuid4())
            mm_conn_id, org_conn_id = str(uuid.uuid4()), str(uuid.uuid4())
            ctrl = Controller(directory, session_id=session_id)
            ctrl.select(org_mode, {"connection_id": org_conn_id, "auth_directory": directory},
                        KEY, org_conn_id, org_spec["models"])
            ctrl.state["next_route"] = {"provider": "minimax_api", "connection_id": mm_conn_id}
            ctrl.state["options"]["model"] = "MiniMax-M3"
            ctrl.save()
            ctrl.close()
            reloaded = Controller(directory, session_id=session_id)
            self.assertEqual(reloaded.state["options"]["model"], "MiniMax-M4")
            reloaded.close()

    def test_kimi_code_plan_uses_verified_tier_windows_and_defaults_to_262144(self):
        """MUST 1d: Kimi Code uses 262,144 on Plus and Moderato (and by default when tier is unknown), and
        1,048,576 on Pro / Allegretto+, propagating the verified window to codex_command and model_catalog_json."""
        import tomllib
        # Base spec defaults to 262,144 when tier is unknown.
        self.assertEqual([m["context_window"] for m in SPECS["kimi_code_plan"]["models"]], [262144, 262144])

        # Even if /models advertises 1,048,576, Plus / Moderato / unknown tiers MUST stay capped at 262,144.
        models_1m_payload = {"data": [
            {"id": "k3.1-pro", "context_length": 1048576},
            {"id": "k3", "context_length": 1048576},
        ]}
        cases = (
            ("plus", {"user": {"membership": {"level": "LEVEL_PLUS"}}}, 262144),
            ("plus_name", {"user": {"membership": {"tier": "Plus"}}}, 262144),
            ("moderato", {"user": {"membership": {"level": "LEVEL_MODERATO"}}}, 262144),
            ("moderato_intermediate", {"user": {"membership": {"level": "LEVEL_INTERMEDIATE"}}}, 262144),
            ("unknown_empty", {}, 262144),
            ("unknown_level", {"user": {"membership": {"level": "LEVEL_FUTURE_TIER"}}}, 262144),
            ("usages_error", ConnectionCheckError("Provider check endpoint is unavailable"), 262144),
            ("pro", {"user": {"membership": {"level": "LEVEL_PRO"}}}, 1048576),
            ("allegretto", {"user": {"membership": {"level": "LEVEL_ALLEGRETTO"}}}, 1048576),
            ("allegretto_advanced", {"user": {"membership": {"level": "LEVEL_ADVANCED"}}}, 1048576),
        )
        for label, usage_reply, expected_window in cases:
            with self.subTest(tier=label), tempfile.TemporaryDirectory() as directory:
                def _transport(req, reply=usage_reply):
                    if req.full_url.endswith("/usages"):
                        if isinstance(reply, Exception):
                            raise reply
                        return reply
                    return models_1m_payload

                res = check_connection("kimi_code_plan", KEY, _transport)
                self.assertEqual(res.state, "verified")
                self.assertEqual([(m["id"], m["context_window"]) for m in res.models],
                                 [("k3.1-pro", expected_window), ("k3", expected_window)])
                cmd, _env = codex_command("/official/codex", "kimi_code_plan", directory, True,
                                          api_key=KEY, models=res.models)
                cfg = dict(v.split("=", 1) for i, v in enumerate(cmd) if i > 0 and cmd[i - 1] == "-c")
                self.assertEqual(int(cfg["model_context_window"]), expected_window)
                catalog_path = Path(tomllib.loads("p = " + cfg["model_catalog_json"])["p"])
                written = {m["slug"]: m for m in json.loads(catalog_path.read_text(encoding="utf-8"))["models"]}
                for model_id in ("k3.1-pro", "k3"):
                    self.assertEqual(written[model_id]["context_window"], expected_window)
                    self.assertEqual(written[model_id]["max_context_window"], expected_window)

    def test_kimi_code_warm_thread_reconfigures_when_tier_changes_between_turns(self):
        """r4 MUST (local warm thread) + NIT: warm Kimi Code turns use the latest credential-scoped verification
        (Check Connection or bounded background refresh) and never block turn/start on /models or /usages;
        /models 429 and /usages 503 keep the last verified limit and never close a usable runtime; only a verified
        tier change (downgrade or upgrade) reconfigures the warm runtime while keeping the saved thread ID on
        thread/resume and turn/start."""
        import tomllib
        import uuid
        from angelo_agent import api_connections

        api_connections.clear_verified_limits()
        self.addCleanup(api_connections.clear_verified_limits)

        state = {"level": "LEVEL_PRO", "models_error": None, "usages_error": None, "gate": None,
                 "gate_entered": threading.Event(), "bg_done": threading.Event()}
        models_payload = {"data": [
            {"id": "k3.1-pro", "context_length": 1048576},
            {"id": "k3", "context_length": 1048576},
        ]}

        def fake_probe(req):
            gate = state["gate"]
            if gate is not None:
                state["gate_entered"].set()
                gate.wait(CAP_S)
            try:
                if req.full_url.endswith("/usages"):
                    if state["usages_error"] is not None:
                        raise state["usages_error"]
                    return {"user": {"membership": {"level": state["level"]}}}
                if state["models_error"] is not None:
                    raise state["models_error"]
                return models_payload
            finally:
                state["bg_done"].set()

        launches = []

        class RecordingRpc:
            def __init__(self, command, *, on_event=None, **_kwargs):
                self.command = list(command)
                self.on_event = on_event
                self.closed = threading.Event()
                self.calls = []
                cfg = dict(v.split("=", 1) for i, v in enumerate(command) if i > 0 and command[i - 1] == "-c")
                catalog_path = Path(tomllib.loads("p = " + cfg["model_catalog_json"])["p"])
                self.context_window = int(cfg["model_context_window"])
                self.catalog_windows = {
                    m["slug"]: (m["context_window"], m["max_context_window"])
                    for m in json.loads(catalog_path.read_text(encoding="utf-8"))["models"]
                }
                launches.append(self)

            def request(self, method, params=None, **_kwargs):
                self.calls.append((method, dict(params or {})))
                if method == "initialize":
                    return {"userAgent": "angelo_blender/0.171.0 (test)"}
                if method == "config/read":
                    return {"config": {"mcp_servers": {}}}
                if method in ("thread/start", "thread/resume"):
                    tid = (params or {}).get("threadId") or "thr-kimi-warm"
                    return {"thread": {"id": tid}, "model": (params or {}).get("model")}
                if method == "turn/start":
                    tid = params["threadId"]
                    turn_id = f"turn-{len(self.calls)}"
                    if self.on_event:
                        self.on_event("turn/started", {"threadId": tid, "turn": {"id": turn_id}})
                        self.on_event("item/completed", {
                            "threadId": tid, "turnId": turn_id,
                            "item": {"type": "agentMessage", "id": f"msg-{len(self.calls)}", "text": "ok"},
                        })
                        self.on_event("turn/completed", {
                            "threadId": tid, "turn": {"id": turn_id, "status": "completed", "durationMs": 5},
                        })
                    return {"turn": {"id": turn_id, "status": "inProgress"}}
                return {}

            def notify(self, _method, _params=None):
                pass

            def close(self):
                self.closed.set()

        def wait_refresh_idle():
            deadline = time.monotonic() + CAP_S
            while time.monotonic() < deadline:
                with api_connections._verified_lock:
                    if not api_connections._refresh_flights:
                        return
                time.sleep(0.01)
            raise AssertionError("background refresh did not finish")

        with tempfile.TemporaryDirectory() as directory:
            conn_id = str(uuid.uuid4())
            kimi_key = "kimi-r4-local-" + conn_id
            ctrl = Controller(directory)
            ctrl.select("kimi_code_plan", {"connection_id": conn_id, "auth_directory": directory},
                        kimi_key, conn_id, SPECS["kimi_code_plan"]["models"])
            try:
                with patch("angelo_agent.api_connections.read_probe", side_effect=fake_probe), \
                        patch("angelo_agent.api_connections.REFRESH_MIN_INTERVAL", 0.0), \
                        patch("angelo_agent.providers.find_executable", return_value="/official/codex"), \
                        patch("angelo_agent.providers.JsonRpcProcess", RecordingRpc):
                    # Turn 1 (cold): Pro -> 1,048,576, opens thr-kimi-warm.
                    send_and_wait(ctrl, "Turn 1 on Pro")
                    self.assertEqual(len(launches), 1)
                    self.assertEqual(launches[0].context_window, 1048576)
                    self.assertEqual(launches[0].catalog_windows, {"k3.1-pro": (1048576, 1048576), "k3": (1048576, 1048576)})
                    self.assertFalse(launches[0].closed.is_set())
                    self.assertEqual([m["context_window"] for m in ctrl.models], [1048576, 1048576])

                    # Turn 2: NEVER blocks turn/start on /models or /usages (gate stays closed until AFTER Turn 2!),
                    # and /models HTTP 429 in the background refresh keeps last verified 1M without closing runtime.
                    gate = threading.Event()
                    state["gate"] = gate
                    state["gate_entered"].clear()
                    state["models_error"] = ConnectionCheckError("Provider rate limit reached; try the check again later")
                    send_and_wait(ctrl, "Turn 2 non-blocking under /models 429")
                    self.assertEqual(len(launches), 1)
                    self.assertFalse(launches[0].closed.is_set(), "warm runtime must stay open while /models is blocked")
                    self.assertTrue(state["gate_entered"].wait(CAP_S), "bounded background refresh should start")
                    gate.set()
                    wait_refresh_idle()
                    state["gate"] = None

                    # Turn 3 after /models 429 completed: still warm at 1M, zero errors.
                    send_and_wait(ctrl, "Turn 3 after /models 429")
                    wait_refresh_idle()
                    self.assertEqual(len(launches), 1)
                    self.assertFalse(launches[0].closed.is_set(), "/models 429 must never close a usable runtime")
                    self.assertEqual([m["context_window"] for m in ctrl.models], [1048576, 1048576])

                    # Turn 4: /usages HTTP 503 (via both Check Connection AND background refresh) is "unknown, keep
                    # last verified": keeps 1M and never downgrades or closes the usable warm runtime.
                    state["models_error"] = None
                    state["usages_error"] = ConnectionCheckError("Provider connection check failed (HTTP 503)")
                    checker = ApiConnections(fake_probe)
                    checker.start({"id": conn_id, "mode": "kimi_code_plan"}, kimi_key)
                    checker.events.put(checker.events.get(timeout=CAP_S))
                    checker.pump()
                    self.assertEqual([m["context_window"] for m in checker.results[conn_id].models], [1048576, 1048576])
                    self.assertFalse(checker.results[conn_id].tier_verified)
                    checker.close()
                    send_and_wait(ctrl, "Turn 4 under /usages 503")
                    wait_refresh_idle()
                    self.assertEqual(len(launches), 1)
                    self.assertFalse(launches[0].closed.is_set(), "/usages 503 must never downgrade or close runtime")
                    self.assertEqual([m["context_window"] for m in ctrl.models], [1048576, 1048576])

                    # Turn 5: REAL VERIFIED downgrade (Pro -> Moderato 262,144) via Check Connection -> closes 1M
                    # runtime, relaunches at 262,144, and sends saved threadId on both thread/resume and turn/start!
                    state["usages_error"] = None
                    state["level"] = "LEVEL_MODERATO"
                    checker2 = ApiConnections(fake_probe)
                    checker2.start({"id": conn_id, "mode": "kimi_code_plan"}, kimi_key)
                    checker2.events.put(checker2.events.get(timeout=CAP_S))
                    checker2.pump()
                    self.assertEqual([m["context_window"] for m in checker2.results[conn_id].models], [262144, 262144])
                    self.assertTrue(checker2.results[conn_id].tier_verified)
                    checker2.close()
                    send_and_wait(ctrl, "Turn 5 after verified downgrade to Moderato")
                    self.assertEqual(len(launches), 2)
                    self.assertTrue(launches[0].closed.is_set(), "verified downgrade must close stale 1M runtime")
                    self.assertEqual(launches[1].context_window, 262144)
                    self.assertEqual(launches[1].catalog_windows, {"k3.1-pro": (262144, 262144), "k3": (262144, 262144)})
                    (resume_params,) = [p for m, p in launches[1].calls if m == "thread/resume"]
                    (turn_params,) = [p for m, p in launches[1].calls if m == "turn/start"]
                    self.assertEqual(resume_params["threadId"], "thr-kimi-warm")
                    self.assertEqual(turn_params["threadId"], "thr-kimi-warm")
                    self.assertEqual([m["context_window"] for m in ctrl.models], [262144, 262144])

                    # Turn 6 -> 7: REAL VERIFIED upgrade (Moderato -> Pro 1,048,576) discovered via bounded
                    # background refresh (Turn 6 does not block; Turn 7 reconfigures to 1M with saved threadId!).
                    state["level"] = "LEVEL_PRO"
                    send_and_wait(ctrl, "Turn 6 triggers background Pro refresh")
                    wait_refresh_idle()
                    self.assertEqual(len(launches), 2)
                    send_and_wait(ctrl, "Turn 7 picks up verified Pro upgrade")
                    self.assertEqual(len(launches), 3)
                    self.assertTrue(launches[1].closed.is_set())
                    self.assertEqual(launches[2].context_window, 1048576)
                    self.assertEqual(launches[2].catalog_windows, {"k3.1-pro": (1048576, 1048576), "k3": (1048576, 1048576)})
                    (resume_params2,) = [p for m, p in launches[2].calls if m == "thread/resume"]
                    (turn_params2,) = [p for m, p in launches[2].calls if m == "turn/start"]
                    self.assertEqual(resume_params2["threadId"], "thr-kimi-warm")
                    self.assertEqual(turn_params2["threadId"], "thr-kimi-warm")
                    self.assertEqual([m["context_window"] for m in ctrl.models], [1048576, 1048576])
                    self.assertEqual([m for m in ctrl.state["messages"] if m.get("role") == "error"], [])
            finally:
                ctrl.close()

    def test_all_coding_providers_switch_within_a_shared_transcript(self):
        with tempfile.TemporaryDirectory() as directory:
            controller, store = Controller(directory), ConnectionStore(directory)
            identity = controller.state["id"]
            controller.state["messages"] = [{"role": "user", "text": "Keep this conversation"}]
            for mode in EXTERNAL_CODEX_MODES:
                record = store.add(SPECS[mode]["provider"], SPECS[mode]["method"])
                controller.select(mode, {"connection_id": record["id"]}, KEY, record["id"], SPECS[mode]["models"])
                self.assertEqual(controller.state["id"], identity)
                self.assertEqual(controller.state["messages"][0]["text"], "Keep this conversation")
            with self.assertRaises(ValueError):
                controller.select("tripo_api", {}, KEY)
            controller.close()


class ModelGroupingTests(unittest.TestCase):
    def models(self):
        return [dict(m, provider_id=s["provider"].lower(), provider_name=s["name"], provider=mode,
                     connection_id=mode, connection_name=s["name"], billing="API billing")
                for mode, s in SPECS.items() if mode in EXTERNAL_CODEX_MODES for m in s["models"]]

    def test_generic_groups_keep_exact_connection_and_model_routes(self):
        rows = model_rows(self.models(), "kimi-k3.1-pro", "kimi_api")
        self.assertEqual(len([r for r in rows if r["kind"] == "provider"]),
                         len({SPECS[m]["provider"] for m in EXTERNAL_CODEX_MODES}))
        self.assertEqual([r["value"] for r in rows if r["selected"]], [("kimi_api", "kimi-k3.1-pro")])
        model_values = [r["value"] for r in rows if r["kind"] == "model"]
        self.assertIn(("minimax_api", "MiniMax-M4"), model_values)
        self.assertIn(("minimax_plan", "MiniMax-M4"), model_values)
        self.assertIn(("kimi_api", "kimi-k3.1-pro"), model_values)
        self.assertIn(("kimi_api", "kimi-k3"), model_values)
        self.assertIn(("kimi_code_plan", "k3.1-pro"), model_values)
        self.assertIn(("kimi_code_plan", "k3"), model_values)

    def test_duplicate_runtime_default_alias_is_hidden(self):
        models = self.models() + [dict(SPECS["kimi_api"]["models"][0], id="default", name="Default (recommended)",
            runtime_default_alias=True, connection_id="kimi_api", provider_id="kimi")]
        rows = model_rows(models, "default", "kimi_api")
        self.assertEqual([r["kind"] for r in rows if r["selected"]], ["default"])
        self.assertFalse(any(r["name"] == "Default (recommended)" for r in rows))

    def test_a_runtime_default_alias_is_named_as_angelos_default_everywhere(self):
        """uiux-audit-220 CM-1: the composer's chip showed a runtime's English "Default (recommended)" in Arabic while
        Angelo's label for the runtime default entry is "Provider default" (``chat_popovers.PROVIDER_DEFAULT``). Both
        name it through the catalogue the same way now."""
        from angelo_agent import chat_popovers
        alias = dict(SPECS["kimi_api"]["models"][0], id="default", name="Default (recommended)",
                     runtime_default_alias=True, connection_id="kimi_api", provider_id="kimi")
        with patch.object(chat_popovers, "iface_", lambda text, *a, **k: "<" + text + ">"):
            self.assertEqual(chat_popovers.PROVIDER_DEFAULT, "Provider default")
            self.assertEqual(chat_popovers.model_name(alias), "<Provider default>")
            plain = dict(SPECS["kimi_api"]["models"][0])
            self.assertEqual(chat_popovers.model_name(plain), plain["name"])   # A real model keeps its own name.

    def test_search_and_collapse_do_not_change_billing_routes(self):
        rows = model_rows(self.models(), "", "grok_api", query="MiniMax")
        self.assertEqual([r["value"] for r in rows if r["kind"] == "model"],
                         [("minimax_api", "MiniMax-M4"), ("minimax_plan", "MiniMax-M4")])
        kimi_rows = model_rows(self.models(), "", "grok_api", query="Kimi")
        self.assertEqual([r["value"] for r in kimi_rows if r["kind"] == "model"],
                         [("kimi_api", "kimi-k3.1-pro"), ("kimi_api", "kimi-k3"),
                          ("kimi_code_plan", "k3.1-pro"), ("kimi_code_plan", "k3")])
        rows = model_rows(self.models(), "", "grok_api", collapsed=("kimi",))
        self.assertFalse(any(r["kind"] == "model" and r["id"] in {"kimi-k3.1-pro", "kimi-k3", "k3.1-pro", "k3"} for r in rows))
        rows = model_rows(self.models(), "", "grok_api", query="not present")
        self.assertEqual(rows[0]["kind"], "empty")


if __name__ == "__main__":
    unittest.main()
