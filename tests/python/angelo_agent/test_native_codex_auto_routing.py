# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Codex per-model native contexts, Auto routing, escalation, hysteresis, per-turn cacheAffinityKey, and worker tiers."""

import suite_isolation  # noqa: F401
from host_waits import CAP_S  # noqa: E402

import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from angelo_agent import (cache_affinity, codex_connect, codex_runtime, model_profiles,  # noqa: E402
                          model_routing, providers)
from angelo_agent.chat_settings import normalize_models  # noqa: E402
from angelo_agent.controller import Controller  # noqa: E402
from angelo_agent.plan_schema import PlanRejected  # noqa: E402
from angelo_agent.sessions import SessionStore  # noqa: E402

CODEX_CATALOG = normalize_models([
    {"model": "gpt-6.2-astra", "displayName": "GPT-6.2 Astra", "isDefault": True,
     "supportedReasoningEfforts": [{"reasoningEffort": e} for e in ("low", "medium", "high")],
     "inputModalities": ["text", "image"]},
    {"model": "gpt-6.2-sol", "displayName": "GPT-6.2 Sol",
     "supportedReasoningEfforts": [{"reasoningEffort": e} for e in ("low", "medium", "high")],
     "inputModalities": ["text", "image"]},
    {"model": "gpt-6-luna", "displayName": "GPT-6 Luna",
     "supportedReasoningEfforts": [{"reasoningEffort": e} for e in ("low", "medium", "high")],
     "inputModalities": ["text", "image"]},
], "codex")


def _measured(pass_rate, cost, tasks=40):
    return {kind: {"tasks": tasks, "pass_rate": pass_rate, "cost_usd": cost, "p75_ms": 4000.0,
                   "source": "codex-test", "date": "2026-12-02"} for kind in model_routing.AUTO_KINDS}


CODEX_PARITY = {
    "gpt-6.2-astra": {"high": _measured(1.0, 0.04)},
    "gpt-6.2-sol": {"high": _measured(0.99, 0.01)},
    "gpt-6-luna": {"high": _measured(0.99, 0.001)},
}


class ScriptedCodexProvider:
    """In-memory Codex provider stand-in tracking per-model thread IDs and triggers."""

    instances = []
    calls = []
    fail_models = set()

    def __init__(self, context, settings):
        self.controller = context
        self.settings = settings
        self.closed = False
        self.instances.append(self)

    def connect(self):
        self.model = (self.controller.turn_options or {}).get("model") or self.settings.get("model") or "default"
        native = self.controller.state.get("native_id") or f"thr-{self.model}-{uuid.uuid4().hex[:6]}"
        self.native_id = native
        self.controller.emit("native_session", {"id": native, "model": self.model})
        return native

    def run_request(self, context, native_id, text, observation=None):
        self.model = (context.turn_options or {}).get("model") or self.settings.get("model") or "default"
        self.native_id = native_id
        self.prompt = text
        self.calls.append((self.model, native_id, text))
        context.record_provider_turn()
        context.record_provider_accepted()
        if self.model in self.fail_models:
            raise PlanRejected("Simulated Codex plan rejection on " + self.model)
        context.emit("message_complete", {"item": "reply", "text": "Codex reply from " + self.model})
        return "completed"

    def stop(self):
        pass

    def close(self):
        self.closed = True


class CodexAutoRoutingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.c = Controller(self.directory.name)
        self.c.set_document(("scratch", 1))
        self.connection = str(uuid.uuid4())
        self.c.choose_connection("codex_subscription", {"model": ""}, "", self.connection, CODEX_CATALOG, "")
        ScriptedCodexProvider.instances = []
        ScriptedCodexProvider.calls = []
        ScriptedCodexProvider.fail_models = set()
        self.patch = patch("angelo_agent.controller.CodexProvider", ScriptedCodexProvider)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.c.close()
        self.directory.cleanup()

    def send_and_wait(self, text="Move Cube up by 1m"):
        self.c.send(text, {"objects": []})
        deadline = time.monotonic() + CAP_S
        while time.monotonic() < deadline:
            self.c.pump_events()
            if not self.c.busy and not (self.c._worker and self.c._worker.is_alive()):
                self.c.pump_events()
                return
            time.sleep(0.002)
        self.fail("Scripted Codex runtime did not finish")

    def test_codex_auto_routing_respects_measured_gate_and_pinned_models(self):
        # Without measurements, Default stays unchanged.
        self.assertIsNone(self.c._auto_route(dict(self.c.state["options"])))

        with patch.dict(model_profiles.MEASURED, CODEX_PARITY):
            route = self.c._auto_route(dict(self.c.state["options"]))
            self.assertIsNotNone(route)
            self.assertEqual(route.model, "gpt-6-luna")
            self.assertEqual([r.model for r in route.ladder], ["gpt-6.2-sol", "gpt-6.2-astra"])

            # Pinned model disables Auto routing completely.
            self.c.set_options(model="gpt-6.2-astra")
            self.assertIsNone(self.c._auto_route(dict(self.c.state["options"])))

            # Fast toggle disables Auto routing.
            self.c.set_options(model="", fast=True)
            self.assertIsNone(self.c._auto_route(dict(self.c.state["options"])))

    def test_codex_per_model_native_contexts_switch_and_resume(self):
        self.c.set_options(model="gpt-6.2-sol")
        self.send_and_wait("First turn on Sol")
        sol_thread = self.c.state["native_id"]
        self.assertIsNone(self.c.state["context_slot"])

        self.c.set_options(model="gpt-6.2-astra")
        self.send_and_wait("Second turn on Astra")
        astra_thread = self.c.state["native_id"]
        self.assertNotEqual(sol_thread, astra_thread)
        self.assertEqual(self.c.state["context_slot"], "gpt-6.2-astra")

        # Switching back to Sol resumes Sol's warm native thread ID.
        self.c.set_options(model="gpt-6.2-sol")
        self.send_and_wait("Back on Sol")
        self.assertEqual(self.c.state["native_id"], sol_thread)
        self.assertIsNone(self.c.state["context_slot"])

        # Persists cleanly across reload.
        self.c.save()
        loaded = SessionStore(self.directory.name).load()
        self.assertEqual(loaded["runtime_sessions"][self.connection]["native_id"], sol_thread)
        self.assertEqual(loaded["runtime_sessions"][self.connection + "#gpt-6.2-astra"]["native_id"], astra_thread)

    def test_codex_auto_escalation_and_hysteresis(self):
        self.c.set_options(effort="high")  # CODEX_PARITY is measured at high; Auto matches the turn's effort.
        ScriptedCodexProvider.fail_models = {"gpt-6-luna"}
        with patch.dict(model_profiles.MEASURED, CODEX_PARITY):
            self.send_and_wait("Add a bevel modifier to Cube")
            luna, sol = ScriptedCodexProvider.instances[-2:]
            self.assertEqual((luna.model, sol.model), ("gpt-6-luna", "gpt-6.2-sol"))
            self.assertNotEqual(luna.native_id, sol.native_id)
            self.assertEqual(self.c._recent_escalations, [True])

            # Second escalation triggers hysteresis (STICKY_ESCALATIONS = 2): next turn starts directly at Sol!
            self.send_and_wait("Add an array modifier")
            self.assertEqual(self.c._recent_escalations, [True, True])
            route = self.c._auto_route(dict(self.c.state["options"]))
            self.assertEqual(route.model, "gpt-6.2-sol", "Hysteresis holds one tier up after repeated escalations")

            # Next turn runs directly on Sol with zero escalation attempts on Luna (reusing warm Sol provider).
            before_calls = len(ScriptedCodexProvider.calls)
            before_instances = len(ScriptedCodexProvider.instances)
            self.send_and_wait("Adjust spacing")
            self.assertEqual(len(ScriptedCodexProvider.calls) - before_calls, 1)
            self.assertEqual(ScriptedCodexProvider.calls[-1][0], "gpt-6.2-sol")
            self.assertEqual(len(ScriptedCodexProvider.instances), before_instances)


class PerTurnCacheAffinityTests(unittest.TestCase):
    def test_turn_affinity_key_for_retry_and_model_switch(self):
        from test_native_codex_runtime import FakeProcess
        runtime = codex_runtime.Runtime(("k",), "conn", lambda e, r: FakeProcess(e, r), mode="codex_subscription")
        runtime.cache_affinity = True
        lease = runtime.lease(lambda *_: None, lambda *_: None)
        base_key = "angelo-" + "a" * 40
        runtime.thread_keys["thr-1"] = (base_key, "gpt-6.2-sol")
        provider = SimpleNamespace(rpc=lease)

        # Disabled when runtime does not advertise turn_cache_affinity.
        self.assertIsNone(codex_connect.turn_affinity_key(provider, "thr-1", {"model": "gpt-6.2-sol"}, retry_attempt=1))

        runtime.turn_cache_affinity = True
        # Same model, first attempt -> None (keeps thread key).
        self.assertIsNone(codex_connect.turn_affinity_key(provider, "thr-1", {"model": "gpt-6.2-sol"}, retry_attempt=0))
        # Retry attempt 1 -> <base_key>-r1.
        r1 = codex_connect.turn_affinity_key(provider, "thr-1", {"model": "gpt-6.2-sol"}, retry_attempt=1)
        self.assertEqual(r1, base_key + "-r1")
        self.assertTrue(cache_affinity.valid(r1))
        # Model switch -> distinct valid key without unloading thread.
        switched = codex_connect.turn_affinity_key(provider, "thr-1", {"model": "gpt-6.2-astra"}, retry_attempt=0)
        self.assertIsNotNone(switched)
        self.assertNotEqual(switched, base_key)
        self.assertTrue(cache_affinity.valid(switched))
        # Model switch + retry -> distinct retry key.
        switched_r1 = codex_connect.turn_affinity_key(provider, "thr-1", {"model": "gpt-6.2-astra"}, retry_attempt=1)
        self.assertTrue(switched_r1.endswith("-r1"))
        self.assertTrue(cache_affinity.valid(switched_r1))


class WorkerTierTests(unittest.TestCase):
    def test_worker_tier_model_picks_within_connection_catalog(self):
        self.assertEqual(model_routing.worker_tier_model(CODEX_CATALOG, "codex", "balanced"), "gpt-6.2-sol")
        self.assertEqual(model_routing.worker_tier_model(CODEX_CATALOG, "codex", "fast"), "gpt-6-luna")
        # Fallback to balanced if fast is absent.
        no_fast = [m for m in CODEX_CATALOG if m["id"] != "gpt-6-luna"]
        self.assertEqual(model_routing.worker_tier_model(no_fast, "codex", "fast"), "gpt-6.2-sol")
        # Strong-only catalog returns None.
        strong_only = [m for m in CODEX_CATALOG if m["id"] == "gpt-6.2-astra"]
        self.assertIsNone(model_routing.worker_tier_model(strong_only, "codex", "balanced"))
        # Never crosses runtimes.
        self.assertIsNone(model_routing.worker_tier_model(CODEX_CATALOG, "claude", "balanced"))
        with self.assertRaises(ValueError):
            model_routing.worker_tier_model(CODEX_CATALOG, "codex", "strong")


if __name__ == "__main__":
    unittest.main()
