# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Targeted regression tests for every v2.3.0 pre-ship adversarial audit fix."""

import suite_isolation  # noqa: F401  First: no real provider login in host tests (provider_isolation.py).
import host_waits  # noqa: E402  A completion wait's cap: only a hang reaches it.

import ast
import hashlib
import os
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    cache_affinity,
    chat_popovers,
    chat_settings,
    claude_plan_guidance,
    codex_attempts,
    codex_bases,
    codex_connect,
    codex_reference,
    codex_runtime,
    connections,
    context_rebase,
    effort_routing,
    model_profiles,
    plan_schema,
    plan_validation,
    runtime_launch,
    runtime_plan,
    runtime_prewarm,
    runtime_probes,
    runtime_relay,
    runtime_service,
    tool_specs,
    turn_context,
    view_cache,
    view_framing,
    view_free_camera,
    view_spec,
    worker_chat_events,
    worker_chat_host,
    worker_chat_part,
    worker_process,
)
from angelo_agent.controller import Controller  # noqa: E402
from angelo_agent.protocol import RpcError  # noqa: E402
from test_native_turn_context import Clock, FakeObject, make_window, object_id  # noqa: E402
import machine_clock  # noqa: E402


# ---------------------------------------------------------------------------
# Finding 1: Relayed codex_api, keyring codex_api, HMAC pool_key & shared key
# ---------------------------------------------------------------------------

class CodexApiAffinityAndPoolTests(unittest.TestCase):
    def test_relayed_codex_api_matches_direct_without_double_hashing(self):
        api_key = "sk-test-shared-key-0123456789abcdef"
        secret = b"0" * 32
        runtime = SimpleNamespace(
            cache_affinity=True, mode="codex_api", account=None, account_kind=None,
            scope=None, lock=threading.Lock(),
        )
        direct_controller = SimpleNamespace(voice=None, api_key=api_key, settings={"connection_id": "conn-a"})
        direct_params = {"model": "gpt-6.1-sol", "baseInstructions": "hi"}

        with patch("angelo_agent.cache_affinity_secret.secret", return_value=secret), \
             patch.object(runtime_relay, "relayed", return_value=False):
            id_a = cache_affinity.api_key_identity(api_key, secret=secret)
            self.assertNotIn(api_key, id_a)
            direct_key = codex_connect.affinity_key(runtime, direct_params, direct_controller)
            self.assertIsNotNone(direct_key)

            # A second connection sharing the same API key (key_from) gets the exact same identity & key.
            other_controller = SimpleNamespace(voice=None, api_key=api_key, settings={"connection_id": "conn-b"})
            other_key = codex_connect.affinity_key(runtime, direct_params, other_controller)
            self.assertEqual(direct_key, other_key)

        # Lead probe computes the verified account digest; worker has api_key == "".
        probes = runtime_probes.Probes()
        lead_chat = SimpleNamespace(mode="codex_api", api_key=api_key, settings={})
        with patch("angelo_agent.cache_affinity_secret.secret", return_value=secret):
            probed = probes.probe({"what": "cache_affinity", "scope": "personal", "identity": ""}, lead_chat)
        self.assertTrue(probed["ok"])
        self.assertIsInstance(probed["account"], str)

        worker_controller = SimpleNamespace(voice=None, api_key="", settings={"connection_id": "conn-a"})
        with patch.object(runtime_relay, "relayed", return_value=True), \
             patch.object(runtime_relay, "probe", return_value=probed) as mock_probe:
            relayed_key = codex_connect.affinity_key(runtime, direct_params, worker_controller)
        mock_probe.assert_called_once_with("cache_affinity", scope="personal", identity="")
        self.assertEqual(relayed_key, direct_key)

    def test_lead_probe_fails_closed_on_empty_codex_api_key(self):
        probes = runtime_probes.Probes()
        empty_chat = SimpleNamespace(mode="codex_api", api_key="", settings={})
        with self.assertRaises(RpcError):
            probes.probe({"what": "cache_affinity", "scope": "personal", "identity": ""}, empty_chat)

    def test_direct_keyring_only_codex_api_falls_back_to_private_runtime(self):
        keyring_chat = SimpleNamespace(voice=None, api_key="", settings={"connection_id": "conn-k"})
        keyed_chat = SimpleNamespace(voice=None, api_key="sk-live", settings={"connection_id": "conn-k"})
        with patch.object(runtime_relay, "relayed", return_value=False):
            self.assertFalse(codex_runtime.eligible(keyring_chat, "codex_api", external=False, plan=True))
            self.assertTrue(codex_runtime.eligible(keyed_chat, "codex_api", external=False, plan=True))
        # Relayed worker codex_api (empty local api_key; lead owns the key) stays eligible.
        with patch.object(runtime_relay, "relayed", return_value=True):
            self.assertTrue(codex_runtime.eligible(keyring_chat, "codex_api", external=False, plan=True))

    def test_pool_key_uses_keyed_hmac_not_raw_sha256(self):
        api_key = "sk-test-hmac-pool-key"
        secret_a, secret_b = b"a" * 32, b"b" * 32
        raw_sha = hashlib.sha256(api_key.encode()).hexdigest()
        with patch("angelo_agent.cache_affinity_secret.secret", return_value=secret_a):
            key_a = codex_runtime.pool_key("c1", "codex_api", ["codex", "app-server"], {"CODEX_HOME": "/tmp/h"}, api_key)
        with patch("angelo_agent.cache_affinity_secret.secret", return_value=secret_b):
            key_b = codex_runtime.pool_key("c1", "codex_api", ["codex", "app-server"], {"CODEX_HOME": "/tmp/h"}, api_key)
        self.assertNotIn(raw_sha[:16], str(key_a))
        self.assertNotIn(api_key, str(key_a))
        self.assertNotEqual(key_a, key_b)


# ---------------------------------------------------------------------------
# Finding 2: Warm Codex check races, MCP isolation, keyring switch, warm bases
# ---------------------------------------------------------------------------

class _FakeRpc:
    def __init__(self, handler):
        self._handler = handler
        self.calls = []
        self.closed = threading.Event()
        self.stderr_tail = ""

    def request(self, method, params=None, timeout=60):
        del timeout
        self.calls.append((method, params))
        return self._handler(method, params)

    def notify(self, method, params=None):
        self.calls.append((method, params))

    def close(self):
        self.closed.set()


class CodexWarmCheckAndPoolTests(unittest.TestCase):
    def _make_runtime(self, handler, *, mode="codex_subscription", login=None, connection_id="c1",
                      codex_home="/tmp/h"):
        rpc = _FakeRpc(handler)
        key = (connection_id, mode, codex_home, ("codex",))
        rt = codex_runtime.Runtime(key, connection_id, lambda _ev, _req: rpc, mode=mode, login=login)
        return rt, rpc

    def test_mcp_isolation_runs_on_every_warm_lease(self):
        mcp_enabled = [False]

        def handler(method, _params):
            if method == "account/read":
                return {"account": {"type": "chatgpt", "email": "a@example.com"}}
            if method == "config/read":
                if mcp_enabled[0]:
                    return {"config": {"mcp_servers": {"rogue": {"enabled": True}}}}
                return {"config": {"mcp_servers": {}}}
            if method == "model/list":
                return {"data": [{"id": "gpt-6.1-sol", "displayName": "GPT-6.1 Sol"}]}
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            auth = Path(tmp) / "auth.json"
            auth.write_text('{"token":"ok"}', encoding="utf-8")
            rt, rpc = self._make_runtime(handler, login=auth)
            lease = rt.lease(lambda *_: None, lambda *_: None)
            ctrl = SimpleNamespace(api_key="", settings={})
            with patch.object(runtime_relay, "relayed", return_value=False):
                codex_connect.checks(lease, ctrl, "codex_subscription", external=False)
                self.assertEqual([m for m, _ in rpc.calls], ["account/read", "config/read", "model/list"])
                rpc.calls.clear()
                # Second warm lease skips account/read & model/list (auth.json stamped), but STILL runs config/read.
                codex_connect.checks(lease, ctrl, "codex_subscription", external=False)
                self.assertEqual([m for m, _ in rpc.calls], ["config/read"])
                # Adding an enabled MCP server is caught immediately on the next warm lease!
                mcp_enabled[0] = True
                with self.assertRaises(RpcError):
                    codex_connect.checks(lease, ctrl, "codex_subscription", external=False)
            rt.release(lease)

    def test_keyring_subscription_verifies_account_live_while_caching_models(self):
        account_email = ["first@example.com"]

        def handler(method, _params):
            if method == "account/read":
                return {"account": {"type": "chatgpt", "email": account_email[0]}}
            if method == "config/read":
                return {"config": {"mcp_servers": {}}}
            if method == "model/list":
                return {"data": [{"id": "gpt-6.1-sol", "displayName": "GPT-6.1 Sol"}]}
            return {}

        # Nonexistent auth.json -> login_stamp=None -> OS keyring subscription.
        rt, rpc = self._make_runtime(handler, login=Path("/nonexistent/auth.json"))
        self.assertIsNone(rt.login_stamp)
        lease = rt.lease(lambda *_: None, lambda *_: None)
        ctrl = SimpleNamespace(api_key="", settings={})
        with patch.object(runtime_relay, "relayed", return_value=False):
            codex_connect.checks(lease, ctrl, "codex_subscription", external=False)
            self.assertEqual([m for m, _ in rpc.calls], ["account/read", "config/read", "model/list"])
            rpc.calls.clear()
            # Second warm lease runs account/read + config/read live, reusing cached model/list!
            codex_connect.checks(lease, ctrl, "codex_subscription", external=False)
            self.assertEqual([m for m, _ in rpc.calls], ["account/read", "config/read"])
            # Switching keyring account triggers Retirement immediately.
            account_email[0] = "switched@example.com"
            with self.assertRaises(codex_runtime.Retired):
                codex_connect.checks(lease, ctrl, "codex_subscription", external=False)
            self.assertTrue(rt.retired)
        rt.release(lease)

    def test_inflight_invalidation_retries_without_poisoning_new_generation(self):
        model_calls = [0]
        rt_holder = []

        def handler(method, _params):
            if method == "account/read":
                return {"account": {"type": "chatgpt", "email": "a@example.com"}}
            if method == "config/read":
                return {"config": {"mcp_servers": {}}}
            if method == "model/list":
                model_calls[0] += 1
                if model_calls[0] == 1:
                    # Invalidate mid-flight while first model/list is running!
                    rt_holder[0].invalidate_checks()
                    return {"data": [{"id": "stale-model", "displayName": "Stale"}]}
                return {"data": [{"id": "fresh-model", "displayName": "Fresh"}]}
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            auth = Path(tmp) / "auth.json"
            auth.write_text('{"token":"ok"}', encoding="utf-8")
            rt, _rpc = self._make_runtime(handler, login=auth)
            rt_holder.append(rt)
            lease = rt.lease(lambda *_: None, lambda *_: None)
            ctrl = SimpleNamespace(api_key="", settings={})
            with patch.object(runtime_relay, "relayed", return_value=False):
                models = codex_connect.checks(lease, ctrl, "codex_subscription", external=False)
            self.assertEqual([m["id"] for m in models], ["fresh-model"])
            self.assertEqual(model_calls[0], 2)
            # Cached entry holds the fresh catalog under the current generation.
            cached = codex_connect.runtime_cached_checks(rt, "codex_subscription", False)
            self.assertIsNotNone(cached)
            self.assertEqual([m["id"] for m in cached[0]], ["fresh-model"])
            rt.release(lease)

    def test_targeted_invalidate_checks_does_not_blast_unrelated_codex_api(self):
        sub_rt, _ = self._make_runtime(
            lambda m, p: {}, mode="codex_subscription", connection_id=None, codex_home="/tmp/sub")
        api_rt, _ = self._make_runtime(
            lambda m, p: {}, mode="codex_api", connection_id="api-1", codex_home="/tmp/api")
        with codex_runtime._POOL_LOCK:
            old_pool = dict(codex_runtime._POOL)
            codex_runtime._POOL.clear()
            codex_runtime._POOL[sub_rt.key] = sub_rt
            codex_runtime._POOL[api_rt.key] = api_rt
        try:
            sub_gen, api_gen = sub_rt.checks_generation, api_rt.checks_generation
            # Refreshing a reused native connection (connection_id=None) targets only mode+codex_home.
            codex_runtime.invalidate_checks(None, mode="codex_subscription", codex_home="/tmp/sub")
            self.assertEqual(sub_rt.checks_generation, sub_gen + 1)
            self.assertEqual(api_rt.checks_generation, api_gen)
            # Bare invalidate_checks(None) without invalidate_all=True does NOT blast unrelated runtimes.
            codex_runtime.invalidate_checks(None)
            self.assertEqual(api_rt.checks_generation, api_gen)
            # Explicit invalidate_all=True invalidates both.
            codex_runtime.invalidate_checks(invalidate_all=True)
            self.assertEqual(api_rt.checks_generation, api_gen + 1)
        finally:
            with codex_runtime._POOL_LOCK:
                codex_runtime._POOL.clear()
                codex_runtime._POOL.update(old_pool)

    def test_codex_api_never_triggers_billable_warm_base(self):
        api_rt, rpc = self._make_runtime(lambda m, p: {}, mode="codex_api")
        sub_rt, _ = self._make_runtime(lambda m, p: {}, mode="codex_subscription")
        self.assertFalse(codex_runtime.allows_warm_base(api_rt))
        self.assertTrue(codex_runtime.allows_warm_base(sub_rt))
        self.assertFalse(codex_bases.warm(api_rt, {"model": "gpt-6.1-sol"}, {"model": "gpt-6.1-sol"},
                                          lambda *_: {}, lambda *_: None))
        self.assertEqual(rpc.calls, [])

    def test_runtime_for_retires_stale_idle_runtime_under_lock_without_closing_leased(self):
        leased_rt, leased_rpc = self._make_runtime(
            lambda m, p: {}, mode="codex_subscription", connection_id="c1", codex_home="/tmp/leased")
        lease = leased_rt.lease(lambda *_: None, lambda *_: None)
        stale_idle_rt, idle_rpc = self._make_runtime(
            lambda m, p: {}, mode="codex_subscription", connection_id="c1", codex_home="/tmp/idle")
        with codex_runtime._POOL_LOCK:
            old_pool, old_retired = dict(codex_runtime._POOL), set(codex_runtime._RETIRED)
            codex_runtime._POOL.clear()
            codex_runtime._RETIRED.clear()
            codex_runtime._POOL[leased_rt.key] = leased_rt
            codex_runtime._POOL[stale_idle_rt.key] = stale_idle_rt
        try:
            new_rpc = _FakeRpc(lambda m, p: {})
            new_key = ("c1", "codex_subscription", "/tmp/new", ("codex",))
            new_rt = codex_runtime.runtime_for(
                new_key, "c1", lambda _ev, _req: new_rpc, mode="codex_subscription",
            )
            self.assertIsNot(new_rt, leased_rt)
            self.assertIsNot(new_rt, stale_idle_rt)
            # Idle stale runtime was removed from _POOL, marked retired under lock, and closed;
            # leased runtime was NOT closed while actively leased.
            self.assertNotIn(stale_idle_rt.key, codex_runtime._POOL)
            self.assertTrue(stale_idle_rt.retired)
            self.assertTrue(idle_rpc.closed.is_set())
            self.assertFalse(leased_rpc.closed.is_set())
            leased_rt.retire()
            self.assertFalse(leased_rpc.closed.is_set())
            leased_rt.release(lease)
            self.assertTrue(leased_rpc.closed.is_set())
        finally:
            with codex_runtime._POOL_LOCK:
                codex_runtime._POOL.clear()
                codex_runtime._POOL.update(old_pool)
                codex_runtime._RETIRED.clear()
                codex_runtime._RETIRED.update(old_retired)


# ---------------------------------------------------------------------------
# Finding 3: Lean plan validation TypeError guards, TS aliases & SCRIPT_TARGETS
# ---------------------------------------------------------------------------

class LeanPlanValidationAndDeclarationsTests(unittest.TestCase):
    def test_unhashable_and_wrong_type_arguments_never_raise_typeerror(self):
        bad_calls = [
            ("angelo_set_workspace_mode", {"mode": []}),
            ("angelo_apply_batch", {"operations": [{"tool": ["angelo_view"], "arguments": {}}]}),
            ("angelo_app_feature", {"feature": [], "action": []}),
            ("angelo_sculpt_review", {"baseline": []}),
            ("angelo_scene_object", {"object": "scn:" + "a" * 32 + ":1", "frames": [[]]}),
        ]
        for tool, args in bad_calls:
            with self.subTest(tool=tool):
                with self.assertRaises(ValueError):
                    tool_specs.validate_call(tool, args)
                problems = plan_validation.screen_plan([{"tool": tool, "arguments": args}], allowed={tool})
                self.assertTrue(problems)

    def test_region_not_aliased_to_rgba_and_restricted_toolsets_emit_aliases_and_script_targets(self):
        view_only = codex_reference.lean_tool_reference({"angelo_view"})
        self.assertNotIn("region?:RGBA", view_only.replace(" ", ""))
        self.assertIn("region?:[number,number,number,number]", view_only.replace(" ", ""))

        # Restricted view+python toolset omits angelo_scene_program but still declares SCRIPT_TARGETS.
        restricted = codex_reference.lean_tool_reference({"angelo_view", "angelo_execute_python"})
        self.assertIn(plan_schema.SCRIPT_TARGETS["description"][:40], restricted)

        # Full claude guidance includes SCRIPT_TARGETS when angelo_execute_python is allowed.
        guidance = claude_plan_guidance.for_tools({"angelo_view", "angelo_execute_python"}, lean=True)
        self.assertIn("base", guidance)
        self.assertIn("edits", guidance)

        # code_mode_declarations never aliases region to RGBA.
        decls = codex_reference.code_mode_declarations({"angelo_view", "angelo_job_start"})
        self.assertNotIn("region?:RGBA", decls.replace(" ", ""))
        self.assertIn("region?:[number,number,number,number]", decls.replace(" ", ""))


# ---------------------------------------------------------------------------
# Finding 4: Strict bool 1M opt-in, worker/LOCAL launch, price-cliff & prewarm
# ---------------------------------------------------------------------------

class ContextCapAndPrewarmTests(unittest.TestCase):
    def test_strict_boolean_normalization_for_extended_context_1m(self):
        cid = str(uuid.uuid4())
        base = {"id": cid, "group": connections.CODING, "provider": "ANTHROPIC", "method": "API_KEY",
                "mode": "claude_api", "name": "Test"}
        for bad in ("false", "0", 1, "true", [], None):
            with self.subTest(bad=bad):
                records, _, _ = connections._parsed({"connections": [dict(base, extended_context_1m=bad)]})
                self.assertIs(records[cid]["extended_context_1m"], False)
        records_true, _, _ = connections._parsed({"connections": [dict(base, extended_context_1m=True)]})
        self.assertIs(records_true[cid]["extended_context_1m"], True)

        # ui.py has no dead ANGELO_Preferences.extended_context_1m and uses strict `is True` in connection_settings.
        ui_src = (ROOT / "scripts/addons_core/angelo_agent/ui.py").read_text(encoding="utf-8")
        ui_tree = ast.parse(ui_src)
        prefs_cls = next(n for n in ui_tree.body if isinstance(n, ast.ClassDef) and n.name == "ANGELO_Preferences")
        prefs_names = {
            stmt.target.id for stmt in prefs_cls.body
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
        }
        self.assertNotIn("extended_context_1m", prefs_names)
        self.assertIn('record.get("extended_context_1m") is True', ui_src)

    def test_worker_plan_forwards_1m_and_local_endpoint_not_clamped(self):
        cid = str(uuid.uuid4())
        # LOCAL endpoint is never clamped to 352K even when extended_context_1m=False.
        with patch("angelo_agent.runtime_launch.billing_kind", return_value="LOCAL"):
            local_cmd, _ = runtime_launch.codex_command(
                "codex", "codex_subscription", "/tmp/auth", True, cid, "", None, extended_context_1m=False)
        self.assertFalse(any("model_auto_compact_token_limit" in part for part in local_cmd))

        # Worker runtime_plan._codex forwards extended_context_1m=True (omitting 352K auto-compact cap).
        plans = runtime_plan.Plans()
        # The worker's own chat record (runtime_service.LaunchChat), so a field the plan reads is never missing here.
        from angelo_agent.runtime_service import LaunchChat
        chat_1m = LaunchChat(
            mode="codex_subscription", workspace="/tmp/work", api_key="", store_directory="/tmp/store",
            connection_id=cid, settings={"extended_context_1m": True, "connection_id": cid, "reuse_codex_login": True},
        )
        chat_400k = LaunchChat(
            mode="codex_subscription", workspace="/tmp/work", api_key="", store_directory="/tmp/store",
            connection_id=cid,
            settings={"extended_context_1m": "false", "connection_id": cid, "reuse_codex_login": True},
        )
        cmd_1m, _, _ = plans._codex({}, chat_1m, chat_1m.settings, "codex")
        cmd_400k, _, _ = plans._codex({}, chat_400k, chat_400k.settings, "codex")
        self.assertFalse(any("model_auto_compact_token_limit" in part for part in cmd_1m))
        self.assertTrue(any("model_auto_compact_token_limit=352000" in part for part in cmd_400k))

    def test_subscription_has_no_api_price_cliff_and_default_model_resolves_catalog_default(self):
        # SUBSCRIPTION has no API long-context surcharge cliff (uses 400K cap / 1M opt-in).
        self.assertIsNone(context_rebase.price_cliff_limit("gpt-6.1-sol", billing="SUBSCRIPTION"))
        self.assertIsNone(context_rebase.price_cliff_limit("claude-haiku-5-5", billing="SUBSCRIPTION"))
        # API_KEY enforces stepped API cliffs at 88% headroom (272K -> 239,360; 100K -> 88,000).
        self.assertEqual(context_rebase.price_cliff_limit("gpt-6.1-sol", billing="API_KEY"), int(272_000 * 0.88))
        self.assertEqual(context_rebase.price_cliff_limit("claude-haiku-5-5", billing="API_KEY"), int(100_000 * 0.88))
        self.assertIsNone(context_rebase.price_cliff_limit("default", billing="API_KEY"))

        # Default model resolves to catalog default so API chats still get price-cliff protection & shared slot!
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = Controller(tmp, settings={"extended_context_1m": False})
            try:
                ctrl.state["provider"] = "codex_subscription"
                ctrl.models = [{"id": "gpt-6.1-sol", "name": "GPT-6.1 Sol", "default": True},
                               {"id": "gpt-6-luna", "name": "GPT-6 Luna"}]
                self.assertEqual(context_rebase.resolved_model(ctrl), "gpt-6.1-sol")
                # Legacy "default" session stays in the base slot (None) when switching to resolved default,
                # while a different model gets its own slot.
                ctrl.state["native_id"] = "t-base"
                ctrl.state["runtime_sessions"][ctrl.context_key()] = {
                    "native_id": "t-base", "model": "default", "context_tokens": 245_000,
                }
                self.assertIsNone(ctrl._model_context_slot(""))
                self.assertIsNone(ctrl._model_context_slot("gpt-6.1-sol"))
                self.assertEqual(ctrl._model_context_slot("gpt-6-luna"), "gpt-6-luna")
                # SUBSCRIPTION is NOT rebased at 245K (uses 400K cap / 352K threshold, not 272K API cliff).
                self.assertFalse(context_rebase.controller_due(ctrl))
                key_sub = runtime_prewarm.key(ctrl)
                self.assertIsNotNone(key_sub)
                # Switching provider route to API_KEY triggers the 272K API price cliff via resolved catalog default,
                # and runtime_prewarm.key agrees (returns None instead of prewarming a session about to rebase)!
                ctrl.state["provider"] = "codex_api"
                ctrl.state["runtime_sessions"][ctrl.context_key()] = {
                    "native_id": "t-base", "model": "default", "context_tokens": 245_000,
                }
                self.assertTrue(context_rebase.controller_due(ctrl))
                self.assertIsNone(runtime_prewarm.key(ctrl))
                # Prewarm key agrees for Claude too and includes extended_context_1m.
                with tempfile.TemporaryDirectory() as tmp2:
                    c2 = Controller(tmp2, settings={"extended_context_1m": False})
                    try:
                        c2.state["provider"] = "claude_api"
                        c2.models = [{"id": "claude-haiku-5-5", "name": "Haiku", "default": True}]
                        c2.state["native_id"] = "sess-old"
                        c2.state["runtime_sessions"][c2.context_key()] = {
                            "native_id": "sess-old", "model": "default", "context_tokens": 90_000,
                        }
                        self.assertTrue(context_rebase.controller_due(c2))
                        self.assertIsNone(runtime_prewarm.key(c2))
                        c2.state["runtime_sessions"][c2.context_key()]["context_tokens"] = 10_000
                        k_off = runtime_prewarm.key(c2)
                        c2.settings["extended_context_1m"] = True
                        k_on = runtime_prewarm.key(c2)
                        self.assertIsNotNone(k_off)
                        self.assertIsNotNone(k_on)
                        self.assertNotEqual(k_off, k_on)
                    finally:
                        c2.close()
            finally:
                ctrl.close()

    def test_runtime_service_prewarm_wait_wakes_on_stop_and_cancels_timed_out_prewarm(self):
        session = str(uuid.uuid4())
        chat = SimpleNamespace(
            mode="claude_subscription", api_key="", workspace="/tmp",
            store_directory="/tmp", settings={"connection_id": "c1"},
        )
        started_event = threading.Event()
        release_prewarm = threading.Event()
        killed = []

        class FakeChild:
            def __init__(self, pid):
                self.pid = pid
                self.session = session
                self.binding = runtime_service.binding(chat)
                self._alive = True

            def alive(self):
                return self._alive

            def kill(self, reason=""):
                self._alive = False
                killed.append((self.pid, reason))

        pid_counter = [100]

        class TestService(runtime_service.RuntimeService):
            def plan(self, request, _chat):
                return {"kind": "claude", "command": ["claude"], "env": {}, "cwd": "/tmp",
                        "secrets": [], "key": (request["session"], request.get("tag", "k1")), "login": False}

            def _start(self, planned, _chat, launch):
                pid_counter[0] += 1
                pid = pid_counter[0]
                if launch.prewarm:
                    started_event.set()
                    release_prewarm.wait(timeout=5.0)   # window: the fake prewarm's own timeout, which Stop must beat
                return FakeChild(pid)

            def _relay(self, child):
                return {"endpoint": "mem://1"}, None

        # 1) Stop (kill_session) wakes a launch waiting on an in-flight prewarm IMMEDIATELY (<< 10s).
        svc = TestService(chats=lambda s: chat if s == session else None)
        t_pre = threading.Thread(target=svc.prewarm, args=({"session": session, "tag": "k1"},), daemon=True)
        t_pre.start()
        self.assertTrue(started_event.wait(timeout=host_waits.CAP_S))
        errors = []
        window = machine_clock.start(self)   # The launch must end at once, not wait out the prewarm.

        def run_launch():
            try:
                svc.launch({"session": session, "tag": "k1"}, chat)
            except Exception as err:
                errors.append(err)

        t_launch = threading.Thread(target=run_launch, daemon=True)
        t_launch.start()
        deadline, waiting = time.monotonic() + host_waits.CAP_S, False
        while time.monotonic() < deadline and not waiting:
            with svc._lock:
                waiting = len(svc._launching) >= 2
            time.sleep(0.01)
        self.assertTrue(waiting, "the launch never joined the in-flight prewarm")   # It is waiting on the prewarm.
        svc.kill_session(session)
        t_launch.join(timeout=host_waits.CAP_S)
        window.stop()   # The reading ends at the join; the checks below are not timed.
        self.assertFalse(t_launch.is_alive())
        # Stop woke it, not the fake prewarm's 5 s timeout: the prewarm is still blocked (review 9495b62a41c).
        self.assertTrue(t_pre.is_alive() and not release_prewarm.is_set())
        window.assert_within(2.0, scale=False)   # Below the fake prewarm's 5 s: only measured stalls widen it.
        self.assertTrue(errors and isinstance(errors[0], RpcError))
        release_prewarm.set()
        t_pre.join(timeout=host_waits.CAP_S)
        self.assertIsNone(svc._warm)

        # 2) Timed-out prewarm is marked cancelled and kills its late child instead of publishing into _warm.
        started_event.clear()
        release_prewarm.clear()
        killed.clear()
        svc2 = TestService(chats=lambda s: chat if s == session else None)
        with patch.object(runtime_service, "PREWARM_WAIT_SECONDS", 0.05):
            t_pre2 = threading.Thread(target=svc2.prewarm, args=({"session": session, "tag": "k1"},), daemon=True)
            t_pre2.start()
            self.assertTrue(started_event.wait(timeout=host_waits.CAP_S))
            resp = svc2.launch({"session": session, "tag": "k1"}, chat)
            self.assertFalse(resp["warm"])
            release_prewarm.set()
            t_pre2.join(timeout=host_waits.CAP_S)
        self.assertIsNone(svc2._warm)
        self.assertTrue(any("cancelled" in reason for _, reason in killed))


# ---------------------------------------------------------------------------
# Finding 5: Adaptive effort classifier, kill-switch, effort UI & Auto routing
# ---------------------------------------------------------------------------

class AdaptiveEffortAndAutoRoutingTests(unittest.TestCase):
    def test_polite_complex_questions_and_simple_targeted_edits_and_decimals(self):
        for prompt in (
            "Could you rig this character?",
            "Can you sculpt a detailed head?",
            "Could you write a Python script to batch export every mesh to FBX?",
        ):
            with self.subTest(complex_prompt=prompt):
                self.assertEqual(effort_routing.classify_turn(prompt).complexity, effort_routing.COMPLEXITY_COMPLEX)

        for prompt in ("Hide Car", "Delete Castle", "Move Ship to 1.5, 2.0, 3.5"):
            with self.subTest(simple_prompt=prompt):
                self.assertEqual(effort_routing.classify_turn(prompt).complexity, effort_routing.COMPLEXITY_SIMPLE)

        self.assertEqual(effort_routing._sentence_count("Move Ship to 1.5, 2.0, 3.5"), 1)

    def test_kill_switch_overrides_persisted_auto_and_picker_pins_high(self):
        ctrl = SimpleNamespace(
            adaptive_effort=False,
            state={"options": {"effort": chat_settings.ADAPTIVE_EFFORT}},
            models=[],
        )
        self.assertFalse(chat_settings.adaptive_enabled(ctrl))
        self.assertEqual(chat_settings.request_effort(ctrl, "gpt-6.1-sol", "codex"), "high")

        ctrl_on = SimpleNamespace(
            adaptive_effort=True,
            state={"options": {"effort": chat_settings.ADAPTIVE_EFFORT}},
            models=[],
        )
        with patch.dict(os.environ, {"ANGELO_ADAPTIVE_EFFORT": "0"}):
            self.assertFalse(chat_settings.adaptive_enabled(ctrl_on))
            self.assertEqual(chat_settings.request_effort(ctrl_on, "gpt-6.1-sol", "codex"), "high")

        # Unpinned/adaptive chat has pinned_effort == "" so clicking "high" in the picker pins "high".
        self.assertEqual(chat_settings.pinned_effort({"effort": ""}), "")
        self.assertEqual(chat_settings.pinned_effort({"effort": "auto"}), "")
        self.assertEqual(chat_settings.pinned_effort({"effort": "high"}), "high")
        self.assertEqual(chat_popovers.effort_title("gpt-6.1-sol", "", adaptive=True, resolved="medium"),
                         "Auto (Medium)")

    def test_capability_profile_intersects_catalog_images_and_context_window(self):
        # Catalog entry explicitly declaring images=False and tighter context_window is respected.
        models = [
            {"id": "gpt-6-luna", "name": "Luna", "images": False, "context_window": 128_000},
            {"id": "gpt-6.1-sol", "name": "Sol", "default": True, "images": True},
        ]
        profile = model_profiles.capability_profile("c1", "codex", "API_KEY", models, effort="high")
        by_id = {m["id"]: m for m in profile["models"]}
        self.assertFalse(by_id["gpt-6-luna"]["images"])
        self.assertEqual(by_id["gpt-6-luna"]["context_window"], 128_000)
        self.assertTrue(by_id["gpt-6.1-sol"]["images"])


# ---------------------------------------------------------------------------
# Finding 6: Adaptive view resolution, 6-dec float trim, thread_keys, workers
# ---------------------------------------------------------------------------

class ViewPrecisionAffinityAndWorkerTests(unittest.TestCase):
    def tearDown(self):
        view_cache.clear()

    def test_view_resolution_ladder_and_schema_without_stale_default(self):
        props = view_spec.VIEW_TOOLS[0]["inputSchema"]["properties"]
        self.assertNotIn("default", props["resolution"])
        vc_src = (ROOT / "scripts/addons_core/angelo_agent/view_capture.py").read_text(encoding="utf-8")
        self.assertNotIn("def effective_resolution", vc_src)
        self.assertNotIn("LAYOUT_RESOLUTION", vc_src)
        target = "scn:" + "a" * 32 + ":1"
        self.assertEqual(
            view_spec.validate_view("angelo_view", {"views": ["SCENE_CAMERA"], "shading": "RENDERED",
                                                    "region": [0.1, 0.1, 0.5, 0.5]})["resolution"], 512)
        self.assertEqual(
            view_spec.validate_view("angelo_view", {"views": ["FRONT"], "shading": "DEPTH",
                                                    "targets": [target]})["resolution"], 512)
        self.assertEqual(
            view_spec.validate_view("angelo_view", {"views": ["FRONT"], "shading": "WEIGHT",
                                                    "targets": [target]})["resolution"], 512)
        self.assertEqual(
            view_spec.validate_view("angelo_view", {"views": ["FRONT"], "shading": "SOLID",
                                                    "frames": [1, 2, 3, 4, 5, 6, 7, 8]})["resolution"], 512)
        self.assertEqual(view_framing.adaptive_resolution("SOLID"), 384)

    def test_reusing_saved_reference_camera_uuid_preserves_resolution_and_projection(self):
        view_cache.clear()
        scene = SimpleNamespace(
            session_uid=42,
            render=SimpleNamespace(resolution_x=1920, resolution_y=1080, pixel_aspect_x=1.0, pixel_aspect_y=1.0),
        )
        window = SimpleNamespace(scene=scene)
        ref_id = str(uuid.uuid4())
        item = {"location": [0.0, -5.0, 1.0], "look_at": [0.0, 0.0, 0.0], "lens": 50.0, "reference": ref_id}
        fake_pair = {"id": ref_id, "aspect": 1000 / 700, "source_size": [1000, 700], "orientation": 1}
        shared = {"bounds": (None, True)}
        with patch("angelo_agent.view_compare.reference", return_value=fake_pair):
            first_cam, _ = view_free_camera.plan(window, None, 0, item, shared, "epoch-1", 512)
        self.assertTrue(first_cam.get("from_reference"))
        self.assertEqual(first_cam.get("reference_resolution"), 512)
        saved_id = str(uuid.uuid4())
        view_cache.cameras.remember(saved_id, first_cam)

        # Reusing that UUID without explicit resolution preserves 512px and identical projection matrix!
        reused_cam, _ = view_free_camera.plan(
            window, None, 0, saved_id, shared, "epoch-1", 384, explicit_resolution=False)
        self.assertEqual(reused_cam.get("output_resolution"), 512)
        self.assertEqual(reused_cam["projection_matrix"], first_cam["projection_matrix"])
        self.assertEqual(view_framing.output_size(reused_cam["output_resolution"], reused_cam["aspect"]),
                         view_framing.output_size(512, first_cam["aspect"]))

        # Passing an explicit resolution overrides the preserved 512px as expected.
        explicit_cam, _ = view_free_camera.plan(
            window, None, 0, saved_id, shared, "epoch-1", 384, explicit_resolution=True)
        self.assertEqual(explicit_cam.get("output_resolution"), 384)

    def test_turn_context_preserves_sub_millimeter_values_and_non_unit_scale(self):
        obj = object_id(FakeObject(901, "MicroPin", mesh=True))
        obj.location = (0.00004, 1.000000, -0.0)
        obj.dimensions = (0.00004, 0.00005, 1.0)
        obj.scale = (1.00004, 1.0, 1.0)
        obj.rotation_euler = (0.0, 0.0, 0.00004)
        window = make_window([obj], active=obj)
        obs = turn_context.prepare(window, "chat-submm", clock=Clock(0.0)).observation
        entry = obs["objects"][0]
        self.assertEqual(entry["location"], [0.00004, 1, 0])
        self.assertEqual(entry["dimensions"], [0.00004, 0.00005, 1])
        self.assertEqual(entry["scale"], [1.00004, 1, 1])
        self.assertEqual(entry["rotation"], [0, 0, 0.00004])

    def test_thread_keys_pruning_and_codex_attempts_retry_affinity(self):
        rpc = _FakeRpc(lambda m, p: {})
        rt = codex_runtime.Runtime(("c1", "codex_subscription", "/tmp/h", ("codex",)),
                                   "c1", lambda _ev, _req: rpc, mode="codex_subscription")
        rt.turn_cache_affinity = True
        lease = rt.lease(lambda *_: None, lambda *_: None)
        lease.own("t1")
        lease.own("t2")
        rt.thread_keys["t1"] = "basekey"
        rt.thread_keys["t2"] = "stalekey"
        rt.abandon("t1")
        self.assertNotIn("t1", rt.thread_keys)
        rt.loaded.discard("t2")
        rt.release(lease)
        self.assertNotIn("t2", rt.thread_keys)
        # _record_thread_key bounds thread_keys to _MAX_THREAD_KEYS.
        for i in range(codex_connect._MAX_THREAD_KEYS + 10):
            codex_connect._record_thread_key(rt, f"thr-{i}", f"k-{i}", "gpt-6.1-sol")
        self.assertLessEqual(len(rt.thread_keys), codex_connect._MAX_THREAD_KEYS)

        # codex_attempts.run() computes retry cacheAffinityKey with retry_attempt=1 at the resend.
        retry_lease = rt.lease(lambda *_: None, lambda *_: None)
        codex_connect._record_thread_key(rt, "t-retry", "basekey", "gpt-6.1-sol")
        seen_params = []

        def fake_send(_provider, _context, params, _attempt):
            seen_params.append(dict(params))
            if len(seen_params) == 1:
                return "failed", 1, (0.0, False, "rate", "err", "")
            return "completed", 1, None

        provider = SimpleNamespace(
            controller=SimpleNamespace(cancelled=False, emit=lambda *a, **k: None),
            rpc=retry_lease,
        )
        with patch.object(codex_attempts, "send", side_effect=fake_send), \
             patch.object(codex_attempts, "begin", return_value=(retry_lease, None, None, 1)), \
             patch.object(codex_attempts, "receipt_count"), \
             patch.object(codex_attempts, "_lost", return_value=False), \
             patch("angelo_agent.codex_retry.wait", return_value=True):
            status, _ = codex_attempts.run(
                provider, provider.controller, "t-retry", None, {"threadId": "t-retry", "input": []},
                (retry_lease, None, None, 1),
            )
        rt.release(retry_lease)
        self.assertEqual(status, "completed")
        self.assertEqual(len(seen_params), 2)
        self.assertEqual(seen_params[1].get("cacheAffinityKey"), "basekey-r1")

    def test_worker_environment_release_switches_and_open_options_and_host_cleanup(self):
        env = {
            "PATH": "/bin", "HOME": "/h",
            "ANGELO_LEAN_PLAN_SCHEMA": "0",
            "ANGELO_ADAPTIVE_EFFORT": "0",
            "ANGELO_ADAPTIVE_VIEW_RESOLUTION": "0",
            "ANGELO_WORKER_MODEL_TIER": "fast",
        }
        kept = worker_process.worker_environment(env, "/p", platform="darwin")
        self.assertEqual(kept["ANGELO_LEAN_PLAN_SCHEMA"], "0")
        self.assertEqual(kept["ANGELO_ADAPTIVE_EFFORT"], "0")
        self.assertEqual(kept["ANGELO_ADAPTIVE_VIEW_RESOLUTION"], "0")
        self.assertEqual(kept["ANGELO_WORKER_MODEL_TIER"], "fast")
        # Invalid switch values are dropped.
        bad = worker_process.worker_environment(
            {"PATH": "/bin", "HOME": "/h", "ANGELO_LEAN_PLAN_SCHEMA": "evil", "ANGELO_WORKER_MODEL_TIER": "ultra"},
            "/p", platform="darwin",
        )
        self.assertNotIn("ANGELO_LEAN_PLAN_SCHEMA", bad)
        self.assertNotIn("ANGELO_WORKER_MODEL_TIER", bad)

        # open_options honors pinned connection model and rejects unhashable worker_tier cleanly.
        models = [{"id": "gpt-6-luna", "name": "Luna"}, {"id": "gpt-6.1-sol", "name": "Sol"}]
        pinned_chat = SimpleNamespace(
            state={"provider": "codex_api"}, settings={"model": "gpt-6.1-sol"}, models=models)
        self.assertEqual(worker_chat_part.open_options(pinned_chat, {"worker_tier": "fast"}), {})
        unpinned_chat = SimpleNamespace(state={"provider": "codex_api"}, settings={"model": ""}, models=models)
        self.assertEqual(worker_chat_part.open_options(unpinned_chat, {"worker_tier": ["fast"]}), {})
        self.assertEqual(
            worker_chat_part.open_options(unpinned_chat, {"worker_tier": "fast"}).get("model"),
            "gpt-6-luna",
        )

        # worker_chat_host cleans up events.OPENS on failed _open and cleans up OPENS + _running on _end.
        session = str(uuid.uuid4())
        with tempfile.TemporaryDirectory() as tmp:
            fake_ui = SimpleNamespace(Controller=Controller, _controllers={}, document_key=lambda: "doc")
            fake_host = SimpleNamespace(ui=fake_ui, endpoint=None)
            outbox = SimpleNamespace(put=lambda *a: None, release=lambda *a: None, flush=lambda *a: True,
                                     close=lambda: None)
            ownership = SimpleNamespace(claim=lambda *a: True, release=lambda *a: None)
            chat_host = worker_chat_host.WorkerChatHost(
                fake_host, ownership=ownership, transport=object(), outbox=outbox)
            # Trigger failure inside _open via invalid consent refusal.
            chat_host.consent = SimpleNamespace(apply_consent=lambda *a: {"error_code": "BAD", "error": "nope"})
            with self.assertRaises(Exception):
                chat_host._open(session, {"store_directory": tmp, "open_id": "openfail1", "consent": {}})
            self.assertNotIn(session, worker_chat_events.OPENS)

            # Successful open followed by _end cleans up both events.OPENS and _running.
            chat_host.consent = SimpleNamespace(apply_consent=lambda *a: {})
            ans = chat_host._open(session, {"store_directory": tmp, "open_id": "openok1"})
            self.assertTrue(ans["ok"])
            self.assertEqual(worker_chat_events.OPENS.get(session), "openok1")
            chat_host._running[session] = (1.0, {"turns": 1})
            chat_host._end(chat_host.chats[session], None)
            self.assertNotIn(session, worker_chat_events.OPENS)
            self.assertNotIn(session, chat_host._running)


if __name__ == "__main__":
    unittest.main()
