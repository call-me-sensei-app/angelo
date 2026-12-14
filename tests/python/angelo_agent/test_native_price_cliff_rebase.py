# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Price-cliff-aware proactive context rebase (context_rebase, context_ledger, model_profiles, controller)."""

import suite_isolation  # noqa: F401

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import context_ledger, context_rebase, model_profiles  # noqa: E402
from angelo_agent.controller import Controller  # noqa: E402
from angelo_agent.routing import TOOLSET_VERSION, route_key  # noqa: E402


class PriceCliffLimitTests(unittest.TestCase):
    def test_stepped_models_trigger_at_88_percent_of_price_step(self):
        expected = {
            "gpt-6.3-astra": int(272000 * 0.88),
            "gpt-6.2-astra": int(272000 * 0.88),   # 239,360 (2x cliff at 272K)
            "gpt-6.2-sol": int(272000 * 0.88),     # 239,360
            "gpt-6-luna": int(272000 * 0.88),      # 239,360
            "claude-haiku-5-5": int(100000 * 0.88),  # 88,000 (5x cliff at 100K)
            "haiku": int(100000 * 0.88),           # alias resolves to claude-haiku-5-5
            "grok-4.7": int(200000 * 0.88),        # 176,000 (2x cliff at 200K)
            "grok-4.6": int(200000 * 0.88),        # 176,000 (2x cliff at 200K)
        }
        for model_id, threshold in expected.items():
            with self.subTest(model=model_id):
                self.assertEqual(context_rebase.price_cliff_limit(model_id), threshold)

    def test_flat_unknown_and_local_models_have_no_price_cliff(self):
        for model_id in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2",
                         "gemini-4-carbon", "gemini-4-neon", "kimi-k3.1-pro", "kimi-k3"):
            with self.subTest(model=model_id):
                self.assertIn(model_id, model_profiles.MODELS)
                self.assertIsNone(context_rebase.price_cliff_limit(model_id))
        for alias in ("k3.1-pro", "k3"):
            self.assertIsNone(context_rebase.price_cliff_limit(alias))
        for model_id in ("unknown-model", ""):
            with self.subTest(unknown=model_id):
                self.assertIsNone(context_rebase.price_cliff_limit(model_id))
        self.assertIsNone(context_rebase.price_cliff_limit("gpt-6.2-sol", billing="LOCAL"))
        self.assertIsNone(context_rebase.price_cliff_limit("haiku", billing="LOCAL"))

    def test_minimax_m4_is_flat_across_1m_and_saved_m3_resolves_to_m4(self):
        facts = model_profiles.MODELS["MiniMax-M4"]
        self.assertNotIn("MiniMax-M3", model_profiles.MODELS)
        self.assertEqual(model_profiles.resolve("MiniMax-M3"), "MiniMax-M4")
        self.assertEqual((facts["runtime"], facts["tier"], facts["context_window"], facts["images"]),
                         ("codex", "balanced", 1000000, True))
        self.assertNotIn("price_step_tokens", facts)
        self.assertIsNone(context_rebase.price_cliff_limit("MiniMax-M4"))
        self.assertIsNone(context_rebase.price_cliff_status(600000, "MiniMax-M4"))
        self.assertIsNone(context_rebase.price_cliff_limit("MiniMax-M3"))
        expected = {"input": 0.80, "output": 3.10, "cache_read": 0.05, "cache_write": 0.80}
        self.assertEqual(model_profiles.rates("MiniMax-M4", "1h", prompt_tokens=100000), expected)
        self.assertEqual(model_profiles.rates("MiniMax-M4", "1h", prompt_tokens=600000), expected)
        self.assertEqual(model_profiles.rates("MiniMax-M3", "1h", prompt_tokens=600000), expected)
        self.assertFalse(context_rebase.due(0, 351999, native_id="t5", runtime="codex", model="MiniMax-M4"))
        self.assertTrue(context_rebase.due(0, 352000, native_id="t5", runtime="codex", model="MiniMax-M4"))
        self.assertFalse(context_rebase.due(0, 600000, native_id="t5", runtime="codex",
                                            model="MiniMax-M4", extended_context_1m=True))

    def test_due_respects_price_cliff_for_claude_and_codex(self):
        # Haiku 100K 5x cliff -> 88K proactive rebase even when explicit threshold is 0 (off) or higher.
        self.assertFalse(context_rebase.due(0, 87999, native_id="n1", runtime="claude", model="haiku"))
        self.assertTrue(context_rebase.due(0, 88000, native_id="n1", runtime="claude", model="haiku"))
        self.assertTrue(context_rebase.due(150000, 88000, native_id="n1", runtime="claude", model="claude-haiku-5-5"))
        # Lower explicit threshold still wins over price cliff.
        self.assertTrue(context_rebase.due(50000, 50000, native_id="n1", runtime="claude", model="haiku"))

        # GPT 272K 2x cliff -> 239,360 proactive rebase on plain AND forked Codex threads.
        self.assertFalse(context_rebase.due(0, 239359, native_id="t1", runtime="codex", model="gpt-6.2-sol"))
        self.assertTrue(context_rebase.due(0, 239360, native_id="t1", runtime="codex", model="gpt-6.2-sol"))
        self.assertTrue(context_rebase.due(0, 239360, native_id="t1", runtime="codex",
                                           forked=True, context_window=1_000_000, model="gpt-6.2-astra"))

        # Grok 200K 2x cliff -> 176K proactive rebase.
        for grok_model in ("grok-4.7", "grok-4.6"):
            self.assertFalse(context_rebase.due(0, 175999, native_id="t2", runtime="codex", model=grok_model))
            self.assertTrue(context_rebase.due(0, 176000, native_id="t2", runtime="codex", model=grok_model))

        # Default 400K efficiency cap triggers at 352,000 for 1M-window Claude & Codex models without tighter cliffs.
        self.assertFalse(context_rebase.due(0, 351999, native_id="n2", runtime="claude", model="claude-sonnet-5-5"))
        self.assertTrue(context_rebase.due(0, 352000, native_id="n2", runtime="claude", model="claude-sonnet-5-5"))
        self.assertFalse(context_rebase.due(0, 351999, native_id="t3", runtime="codex", model="gemini-4-carbon"))
        self.assertTrue(context_rebase.due(0, 352000, native_id="t3", runtime="codex", model="gemini-4-carbon"))
        self.assertTrue(context_rebase.due(0, 352000, native_id="t4", runtime="codex",
                                           forked=True, context_window=1_000_000, model="gemini-4-carbon"))

        # Opt-in 1M extended context lifts the 400K efficiency cap (and 1M-model stepped cap) for Claude & Codex.
        self.assertFalse(context_rebase.due(0, 500000, native_id="n2", runtime="claude",
                                            model="claude-sonnet-5-5", extended_context_1m=True))
        self.assertFalse(context_rebase.due(0, 500000, native_id="t1", runtime="codex",
                                            model="gpt-6.2-sol", extended_context_1m=True))
        self.assertFalse(context_rebase.due(0, 500000, native_id="t4", runtime="codex",
                                            forked=True, context_window=1_000_000, model="gpt-6.2-astra",
                                            extended_context_1m=True))
        # Fork safety still fires at 80% of 1M (800K) when opted into 1M.
        self.assertTrue(context_rebase.due(0, 800000, native_id="t4", runtime="codex",
                                           forked=True, context_window=1_000_000, model="gpt-6.2-astra",
                                           extended_context_1m=True))
        # Local models never hit the cloud efficiency cap.
        self.assertFalse(context_rebase.due(0, 500000, native_id="l1", runtime="codex",
                                            model="gpt-6.2-sol", billing="LOCAL"))
        # Non-1M model (Haiku 200K window) keeps its 100K 5x cliff even when extended_context_1m is True.
        self.assertTrue(context_rebase.due(0, 88000, native_id="n1", runtime="claude",
                                           model="haiku", extended_context_1m=True))

    def test_context_ledger_price_cliff_status_reports_headroom(self):
        status = context_ledger.price_cliff_status(200000, "gpt-6.2-sol")
        self.assertEqual(status, {
            "model": "gpt-6.2-sol",
            "price_step_tokens": 272000,
            "rebase_at": 239360,
            "measured_tokens": 200000,
            "remaining_tokens": 39360,
            "due": False,
        })
        at_cliff = context_ledger.price_cliff_status(240000, "gpt-6.2-sol")
        self.assertTrue(at_cliff["due"])
        self.assertEqual(at_cliff["remaining_tokens"], 0)
        self.assertIsNone(context_ledger.price_cliff_status(200000, "claude-opus-5-5"))


class ControllerPriceCliffRebaseTests(unittest.TestCase):
    def test_controller_proactively_rebases_before_haiku_and_gpt_price_cliffs(self):
        for provider, model_id, below, at_cliff in (
            ("claude_api", "claude-haiku-5-5", 87999, 88000),
            ("codex_api", "gpt-6.2-sol", 239359, 239360),
            ("grok_api", "grok-4.7", 175999, 176000),
            ("grok_api", "grok-4.6", 175999, 176000),
        ):
            with self.subTest(provider=provider, model=model_id), tempfile.TemporaryDirectory() as directory:
                controller = Controller(directory)
                try:
                    controller.set_document(("doc", 1))
                    controller.context_rebase_tokens = 0  # Explicit rebase off: price cliff alone triggers it.
                    controller.state.update(
                        provider=provider,
                        connection_id="conn-1",
                        native_id="native-1",
                        toolset_version=TOOLSET_VERSION,
                        options={"model": model_id, "effort": "", "fast": False, "approval": "AUTO_BOUNDED"},
                    )
                    key = route_key("conn-1", provider)
                    controller.state["runtime_sessions"][key] = {
                        "native_id": "native-1",
                        "model": model_id,
                        "context_tokens": below,
                        "toolset_version": TOOLSET_VERSION,
                    }
                    self.assertIsNone(controller._rebase_context_if_due())
                    self.assertEqual(controller.state["native_id"], "native-1")

                    controller.state["runtime_sessions"][key]["context_tokens"] = at_cliff
                    seed = controller._rebase_context_if_due()
                    self.assertIsNotNone(seed)
                    self.assertIn(context_rebase.HEADER, seed)
                    self.assertIsNone(controller.state["native_id"])
                    self.assertTrue(controller.state["runtime_sessions"][key]["rebase_pending"])
                finally:
                    controller.close()


class EfficiencyCeilingAndExtendedContextTests(unittest.TestCase):
    def test_default_400k_cap_and_opt_in_1m_in_controller_for_claude_and_codex(self):
        for provider, model_id in (
            ("claude_subscription", "claude-opus-5-5"),
            ("codex_subscription", "gemini-4-carbon"),
            ("codex_api", "gpt-6.2-astra"),
        ):
            with self.subTest(provider=provider, model=model_id), tempfile.TemporaryDirectory() as directory:
                controller = Controller(directory)
                try:
                    controller.set_document(("doc", 1))
                    controller.context_rebase_tokens = 0
                    controller.settings = {"extended_context_1m": False}
                    controller.state.update(
                        provider=provider,
                        connection_id="conn-400k",
                        native_id="native-1",
                        toolset_version=TOOLSET_VERSION,
                        options={"model": model_id, "effort": "", "fast": False, "approval": "AUTO_BOUNDED"},
                    )
                    key = route_key("conn-400k", provider)
                    controller.state["runtime_sessions"][key] = {
                        "native_id": "native-1",
                        "model": model_id,
                        "context_tokens": 360_000,
                        "toolset_version": TOOLSET_VERSION,
                    }
                    # Default (400K cap) triggers proactive rebase at 352K (or tighter price cliff).
                    seed = controller._rebase_context_if_due()
                    self.assertIsNotNone(seed)
                    self.assertIsNone(controller.state["native_id"])

                    # Opt-in 1M lifts the 400K cap for both Claude and Codex.
                    controller.settings = {"extended_context_1m": True}
                    controller.state["native_id"] = "native-2"
                    controller.state["runtime_sessions"][key] = {
                        "native_id": "native-2",
                        "model": model_id,
                        "context_tokens": 550_000,
                        "toolset_version": TOOLSET_VERSION,
                    }
                    self.assertIsNone(controller._rebase_context_if_due())
                    self.assertEqual(controller.state["native_id"], "native-2")
                finally:
                    controller.close()

    def test_context_ledger_context_cap_status_reports_400k_default_and_1m_opt_in(self):
        default_claude = context_ledger.context_cap_status(300_000, runtime="claude", model_id="claude-opus-5-5")
        self.assertEqual(default_claude["mode"], "400k")
        self.assertEqual(default_claude["efficiency_ceiling"], 400_000)
        self.assertEqual(default_claude["rebase_at"], 352_000)
        self.assertFalse(default_claude["due"])

        opted_claude = context_ledger.context_cap_status(
            500_000, runtime="claude", model_id="claude-opus-5-5", extended_context_1m=True)
        self.assertEqual(opted_claude["mode"], "1m")
        self.assertIsNone(opted_claude["rebase_at"])
        self.assertFalse(opted_claude["due"])

        default_gpt = context_ledger.context_cap_status(250_000, runtime="codex", model_id="gpt-6.2-sol")
        self.assertEqual(default_gpt["rebase_at"], 239_360)  # Tighter 272K 2x cliff wins over 352K ceiling.
        self.assertTrue(default_gpt["due"])

    def test_codex_command_clamps_auto_compact_to_400k_by_default_and_lifts_for_1m(self):
        from unittest import mock
        from angelo_agent import agent_runtime, runtime_launch

        def build_settings(extended_1m):
            with tempfile.TemporaryDirectory() as scratch:
                home = Path(scratch, "codex-home")
                home.mkdir(parents=True, exist_ok=True)
                with mock.patch.dict(agent_runtime.PIN, {"app_server_flags": [agent_runtime.IGNORE_USER_CONFIG]}), \
                        mock.patch.object(agent_runtime, "is_agent_runtime", return_value=True), \
                        mock.patch.object(runtime_launch, "child_environment", return_value={"PATH": "/usr/bin"}), \
                        mock.patch.object(runtime_launch, "profile_environment",
                                          side_effect=lambda env, *a, **k: dict(env, CODEX_HOME=str(home))), \
                        mock.patch.object(runtime_launch, "with_runtime_path", side_effect=lambda env, exe: env), \
                        mock.patch.object(runtime_launch, "forward_image_tools", return_value=()):
                    cmd, _env = runtime_launch.codex_command(
                        "/x/codex", "codex_subscription", str(Path(scratch, "state")),
                        extended_context_1m=extended_1m)
                return dict(v.split("=", 1) for flag, v in zip(cmd, cmd[1:]) if flag == "-c")

        default_cfg = build_settings(False)
        self.assertEqual(default_cfg.get("model_auto_compact_token_limit"), "352000")

        extended_cfg = build_settings(True)
        self.assertNotIn("model_auto_compact_token_limit", extended_cfg)

    def test_connection_store_persists_extended_context_1m_round_trip(self):
        import json
        from angelo_agent.connections import ConnectionStore
        from angelo_agent.provider_registry import CODING, GENAI

        with tempfile.TemporaryDirectory() as folder:
            store = ConnectionStore(folder)
            default_claude = store.add("ANTHROPIC", "SUBSCRIPTION", name="Claude Default")
            opted_codex = store.add("OPENAI", "SUBSCRIPTION", name="Codex 1M", extended_context_1m=True)
            media = store.add("OPENAI", "API_KEY", name="Images", group=GENAI, extended_context_1m=True)
            self.assertFalse(default_claude["extended_context_1m"])
            self.assertTrue(opted_codex["extended_context_1m"])
            self.assertFalse(media["extended_context_1m"], "Non-coding connections never enable 1M coding context")

            # Reload from disk verifies JSON persistence round-trip.
            reloaded = ConnectionStore(folder)
            self.assertFalse(reloaded.records[default_claude["id"]]["extended_context_1m"])
            self.assertTrue(reloaded.records[opted_codex["id"]]["extended_context_1m"])
            self.assertFalse(reloaded.records[media["id"]]["extended_context_1m"])

            # Legacy connections.json without extended_context_1m defaults cleanly to False (400K).
            raw = json.loads(reloaded.path.read_text(encoding="utf-8"))
            for item in raw["connections"]:
                item.pop("extended_context_1m", None)
            reloaded.path.write_text(json.dumps(raw), encoding="utf-8")
            legacy = ConnectionStore(folder)
            self.assertFalse(legacy.records[default_claude["id"]]["extended_context_1m"])
            self.assertFalse(legacy.records[opted_codex["id"]]["extended_context_1m"])
            self.assertEqual(legacy.records[opted_codex["id"]]["group"], CODING)


if __name__ == "__main__":
    unittest.main()
