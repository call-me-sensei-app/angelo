# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for v3.3.0 Wave 2A-1: Model Registry, Neon xhigh Unlock, and Global Recursive Coercion."""

import suite_isolation  # noqa: F401

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import (
    antigravity_mcp,
    antigravity_session,
    chat_settings,
    claude_direct_schema,
    codex_text,
    external_mcp,
    gemini_subscription,
    model_profiles,
    provider_specs,
    providers,
    schema_dialects,
    tool_specs,
)


def _acp_config_options(*, models, current_model, efforts, current_effort="high"):
    return [
        {"id": "model", "type": "select", "category": "model", "currentValue": current_model,
         "options": [{"value": mid, "name": label} for mid, label in models]},
        {"id": "reasoning_effort", "type": "select", "category": "thought_level", "currentValue": current_effort,
         "options": [{"value": eid, "name": label} for eid, label in efforts]},
    ]


class _FakeAcpRpc:
    """Minimal ACP connection double for testing antigravity_session.configure / apply_effort."""

    def __init__(self, options):
        self.options = [dict(o, options=[dict(x) for x in o["options"]]) for o in options]
        self.calls = []

    def send(self, method, params, on_answer=None):
        self.calls.append((method, dict(params)))
        if method == "session/set_config_option":
            cid, val = params["configId"], params["value"]
            for opt in self.options:
                if opt["id"] == cid: opt["currentValue"] = val
            res = {"configOptions": self.options}
            if callable(on_answer):
                class _Waiter: result = res
                on_answer(_Waiter())
            return res
        raise AssertionError(f"Unexpected RPC method: {method}")

    def wait(self, ticket, timeout=None): return ticket


class ModelRegistryAndFamilyFallbackTests(unittest.TestCase):
    def test_claude_56_models_registered_with_expected_facts_and_rates(self):
        opus56, opus55 = model_profiles.MODELS["claude-opus-5-6"], model_profiles.MODELS["claude-opus-5-5"]
        self.assertEqual((opus56["runtime"], opus56["tier"], opus56["context_window"], opus56["images"], opus56["aliases"]),
                         ("claude", "strong", 1_000_000, True, ()))
        self.assertEqual(model_profiles.rates("claude-opus-5-6", "1h"), model_profiles.rates("claude-opus-5-5", "1h"))
        self.assertEqual(model_profiles.rates("claude-opus-5-6", "5m"), model_profiles.rates("claude-opus-5-5", "5m"))
        self.assertEqual(opus56["prices"], opus55["prices"])
        sonnet56, sonnet55 = model_profiles.MODELS["claude-sonnet-5-6"], model_profiles.MODELS["claude-sonnet-5-5"]
        self.assertEqual((sonnet56["runtime"], sonnet56["tier"], sonnet56["context_window"], sonnet56["images"], sonnet56["aliases"]),
                         ("claude", "balanced", 1_000_000, True, ()))
        self.assertEqual(model_profiles.rates("claude-sonnet-5-6", "1h"), model_profiles.rates("claude-sonnet-5-5", "1h"))
        self.assertEqual(sonnet56["prices"], sonnet55["prices"])
        self.assertEqual((model_profiles.resolve("opus"), model_profiles.resolve("sonnet")), ("claude-opus-5-5", "claude-sonnet-5-5"))

    def test_exact_dated_bracket_and_family_prefix_fallback(self):
        for raw, expected in (
            ("claude-opus-5-6", "claude-opus-5-6"), ("claude-opus-5-6[1m]", "claude-opus-5-6"),
            ("claude-sonnet-5-6[1m]", "claude-sonnet-5-6"), ("claude-opus-5-5-20261001", "claude-opus-5-5"),
            ("claude-opus-5-6-20261201", "claude-opus-5-6"), ("grok-4.7-20261215", "grok-4.7"),
            ("gpt-6.3-astra-20261212", "gpt-6.3-astra"), ("claude-opus-5-7", "claude-opus-5-6"),
            ("claude-opus-5-10", "claude-opus-5-6"), ("claude-sonnet-5-7", "claude-sonnet-5-6"),
            ("claude-fable-5-3", "claude-fable-5-2"), ("claude-haiku-5-6", "claude-haiku-5-5"),
            ("gpt-6.4-astra", "gpt-6.3-astra"), ("gpt-6.10-astra", "gpt-6.3-astra"),
            ("gpt-6.4-sol", "gpt-6.2-sol"), ("gpt-6.4-luna", "gpt-6-luna"),
            ("gemini-4-neon-preview", "gemini-4-neon"), ("gemini-4-neon-latest", "gemini-4-neon"),
            ("gemini-4-neon-exp", "gemini-4-neon"), ("gemini-4-neon-001", "gemini-4-neon"),
            ("gemini-4-carbon-002", "gemini-4-carbon"),
        ):
            self.assertEqual(model_profiles.resolve(raw), expected, raw)
        # Truly unknown IDs and arbitrary unknown -suffix variants MUST return None (Fable M-16).
        for unknown in (
            "unknown-model", "gemini-4-argon", "llama-4-70b", "claude-opus-4-1", "gpt-5.9-astra", "",
            "grok-4.7-mini", "claude-opus-5-5-mini", "claude-opus-5-6-custom", "gpt-6.3-astra-nano",
            "gemini-4-neon-lite", "MiniMax-M4-pro", "qwen4-max-turbo", "kimi-k3-mini", "deepseek-flash-v99",
        ):
            self.assertIsNone(model_profiles.resolve(unknown), unknown)
        self.assertEqual(model_profiles.resolve("claude-opus-5-6[1m]", family_fallback=False), "claude-opus-5-6")
        self.assertIsNone(model_profiles.resolve("gpt-6.4-astra", family_fallback=False))

    def test_chat_settings_handles_claude_56_and_neon_xhigh(self):
        self.assertEqual(chat_settings.default_effort(chat_settings.CLAUDE_EFFORTS, "claude-opus-5-6"), "high")
        self.assertEqual(chat_settings.default_effort(chat_settings.CLAUDE_EFFORTS, "claude-sonnet-5-6"), "high")
        self.assertEqual(chat_settings.default_effort(("low", "medium", "high", "xhigh"), "gemini-4-neon"), "high")
        self.assertEqual(chat_settings.default_effort(("low", "medium", "high"), "gemini-4-carbon"), "medium")
        normalized = chat_settings.normalize_models([
            {"id": "claude-opus-5-6", "displayName": "Claude Opus 5.6", "supportedEffortLevels": list(chat_settings.CLAUDE_EFFORTS)},
            {"id": "claude-sonnet-5-6", "displayName": "Claude Sonnet 5.6", "supportedEffortLevels": list(chat_settings.CLAUDE_EFFORTS)},
        ], provider="claude")
        by_id = {m["id"]: m for m in normalized}
        self.assertEqual(by_id["claude-opus-5-6"]["fast_tier"], "native-fast")
        self.assertIn("xhigh", by_id["claude-opus-5-6"]["efforts"])
        class _Controller: models, settings = normalized, {}
        self.assertEqual(chat_settings.selected_model(_Controller(), {"model": "claude-opus-5-6"})["id"], "claude-opus-5-6")
        self.assertEqual(chat_settings.selected_model(_Controller(), {"model": "claude-opus-5-6[1m]"})["id"], "claude-opus-5-6")
        self.assertIsNone(chat_settings.selected_model(_Controller(), {"model": "claude-opus-5-9"}))
        gem_by_id = {m["id"]: m for m in provider_specs.BASE_SPECS["gemini_subscription"]["models"]}
        self.assertIn("xhigh", gem_by_id["gemini-4-neon"]["efforts"])
        self.assertNotIn("xhigh", gem_by_id["gemini-4-carbon"]["efforts"])
        self.assertEqual(chat_settings.carried_effort({"effort": "xhigh"}, gem_by_id["gemini-4-neon"]), "xhigh")
        self.assertEqual(chat_settings.carried_effort({"effort": "xhigh"}, gem_by_id["gemini-4-carbon"]), "")


class NeonXhighUnlockAndErrorsTests(unittest.TestCase):
    def test_provider_specs_unlocks_xhigh_on_neon_across_subscription_and_api(self):
        sub = {m["id"]: m for m in provider_specs.BASE_SPECS["gemini_subscription"]["models"]}
        self.assertEqual((sub["gemini-4-neon"]["efforts"], sub["gemini-4-carbon"]["efforts"]),
                         (["low", "medium", "high", "xhigh"], ["low", "medium", "high"]))
        api = {m["id"]: m for m in provider_specs.BASE_SPECS["gemini_api"]["models"]}
        self.assertEqual((api["gemini-4-neon"]["efforts"], api["gemini-4-carbon"]["efforts"]),
                         (["low", "medium", "high", "xhigh"], ["low", "medium", "high"]))

    def test_antigravity_session_configures_and_verifies_neon_xhigh(self):
        opts = _acp_config_options(models=[("gemini-4-carbon", "Gemini 4 Carbon"), ("gemini-4-neon", "Gemini 4 Neon")],
                                   current_model="gemini-4-carbon",
                                   efforts=[("low", "Low"), ("medium", "Medium"), ("high", "High"), ("xhigh", "Extra High")],
                                   current_effort="medium")
        rpc = _FakeAcpRpc(opts)
        active, wanted = antigravity_session.configure(rpc, "sess-1", {"configOptions": opts}, "xhigh", requested_model="gemini-4-neon")
        self.assertEqual((wanted["model"], wanted["reasoning_effort"]), ("gemini-4-neon", "xhigh"))
        self.assertEqual(antigravity_session.option_of(active, "thought_level")["currentValue"], "xhigh")
        self.assertEqual([c[1] for c in rpc.calls], [
            {"sessionId": "sess-1", "configId": "model", "value": "gemini-4-neon"},
            {"sessionId": "sess-1", "configId": "reasoning_effort", "value": "xhigh"},
        ])
        opts2 = _acp_config_options(models=[("gemini-4-neon", "Gemini 4 Neon")], current_model="gemini-4-neon",
                                    efforts=[("low", "Low"), ("medium", "Medium"), ("high", "High"), ("extra-high", "Extra High")])
        rpc2, wanted2 = _FakeAcpRpc(opts2), {"model": "gemini-4-neon", "reasoning_effort": "high"}
        active2, _ = antigravity_session.apply_effort(rpc2, "sess-2", opts2, "xhigh", wanted2, target_model="gemini-4-neon")
        self.assertEqual((wanted2["reasoning_effort"], antigravity_session.option_of(active2, "thought_level")["currentValue"]),
                         ("extra-high", "extra-high"))

    def test_antigravity_session_refuses_xhigh_on_carbon_and_missing_effort_without_downgrade(self):
        opts_with_xhigh = _acp_config_options(models=[("gemini-4-carbon", "Gemini 4 Carbon"), ("gemini-4-neon", "Gemini 4 Neon")],
                                              current_model="gemini-4-carbon",
                                              efforts=[("low", "Low"), ("medium", "Medium"), ("high", "High"), ("xhigh", "Extra High")],
                                              current_effort="medium")
        with self.assertRaises(antigravity_session.Refused) as ctx:
            antigravity_session.configure(_FakeAcpRpc(opts_with_xhigh), "sess-c", {"configOptions": opts_with_xhigh}, "xhigh", requested_model="gemini-4-carbon")
        self.assertEqual(ctx.exception.reason, gemini_subscription.EFFORT_UNAVAILABLE)
        opts_no_xhigh = _acp_config_options(models=[("gemini-4-neon", "Gemini 4 Neon")], current_model="gemini-4-neon",
                                            efforts=[("low", "Low"), ("medium", "Medium"), ("high", "High")])
        rpc2 = _FakeAcpRpc(opts_no_xhigh)
        with self.assertRaises(antigravity_session.Refused) as ctx2:
            antigravity_session.apply_effort(rpc2, "sess-n", opts_no_xhigh, "xhigh", {"model": "gemini-4-neon", "reasoning_effort": "high"})
        self.assertEqual((ctx2.exception.reason, rpc2.calls), (gemini_subscription.EFFORT_UNAVAILABLE, []))

    def test_gemini_subscription_error_messages_are_model_aware(self):
        self.assertIn("Gemini 4 Neon", gemini_subscription.MODEL)
        self.assertIn("Gemini 4 Carbon", gemini_subscription.MODEL)
        self.assertNotIn("Gemini 4 Carbon", gemini_subscription.NOT_KEPT)
        self.assertNotIn("Gemini 4 Carbon", gemini_subscription.EFFORT_UNAVAILABLE)
        carbon_only = _acp_config_options(models=[("gemini-4-carbon", "Gemini 4 Carbon")], current_model="gemini-4-carbon",
                                          efforts=[("low", "Low"), ("medium", "Medium"), ("high", "High")])
        with self.assertRaises(antigravity_session.Refused) as ctx_neon:
            antigravity_session.configure(_FakeAcpRpc(carbon_only), "sess-3", {"configOptions": carbon_only}, "high", requested_model="gemini-4-neon")
        self.assertEqual(ctx_neon.exception.reason, gemini_subscription.NO_MODEL)
        err = gemini_subscription.failure(ctx_neon.exception.reason, **ctx_neon.exception.fields)
        self.assertIn("gemini-4-neon", str(err))
        self.assertNotIn("Gemini 4 Carbon", str(err))
        self.assertEqual(gemini_subscription.refusal_code(ctx_neon.exception.reason), "NO_MODEL")
        neon_only = _acp_config_options(models=[("gemini-4-neon", "Gemini 4 Neon")], current_model="gemini-4-neon",
                                        efforts=[("low", "Low"), ("medium", "Medium"), ("high", "High")])
        with self.assertRaises(antigravity_session.Refused) as ctx_carbon:
            antigravity_session.configure(_FakeAcpRpc(neon_only), "sess-4", {"configOptions": neon_only}, "high", requested_model="gemini-4-carbon")
        self.assertEqual((ctx_carbon.exception.reason, gemini_subscription.refusal_code(gemini_subscription.NO_CARBON)),
                         (gemini_subscription.NO_CARBON, "NO_CARBON"))


class GlobalRecursiveCoercionTests(unittest.TestCase):
    def test_recursive_coercion_nested_dicts_additional_properties_and_arrays(self):
        # 1. scene_assemble: defs (additionalProperties), nested mesh_data 2D arrays, nullable place, repeat.let expressions.
        sa_prog = {
            "mode": "APPLY", "rollback": "true",
            "write_set": '[{"handle": "scn:Scene", "revision": "12345678"}]',
            "operations": [{"kind": "scene_assemble", "target": "scn:Scene", "parameters": {
                "assembly_id": "chair_01",
                "defs": {"leg": {"mesh_data": {"verts": [["0", "0", "0"], ["1", "0", "0"], ["0", "1", "0"]], "faces": [["0", "1", "2"]]}}},
                "parts": [{"key": "leg_inst", "name": "42", "use": "leg", "location": '["1", "2.5", "0"]',
                           "place": '{"ground": "true", "offset": ["0", "0.5", "=i * 0.1"]}',
                           "repeat": {"count": "4", "let": {"step": "0.5", "z": "=i * 0.5"}}}],
            }}],
        }
        c_sa, w_sa = schema_dialects.coerce_direct_arguments("angelo_scene_program", sa_prog, tool_specs.TOOL_MAP)
        p = c_sa["operations"][0]["parameters"]
        part = p["parts"][0]
        self.assertIs(c_sa["rollback"], True)
        self.assertEqual(p["defs"]["leg"]["mesh_data"], {"verts": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "faces": [[0, 1, 2]]})
        self.assertEqual((part["name"], part["location"], part["place"], part["repeat"]),
                         ("42", [1, 2.5, 0], {"ground": True, "offset": [0, 0.5, "=i * 0.1"]}, {"count": 4, "let": {"step": 0.5, "z": "=i * 0.5"}}))
        self.assertGreater(len(w_sa), 5)
        tool_specs.validate_call("angelo_scene_program", c_sa)
        ma_prog = {"mode": "APPLY", "write_set": [{"handle": "obj:Cube", "revision": "12345678"}],
                   "operations": [{"kind": "modifier_add", "target": "obj:Cube", "parameters": '{"type": "BEVEL", "settings": {"width": "0.05", "segments": "4"}}'}]}
        c_ma, _ = schema_dialects.coerce_direct_arguments("angelo_scene_program", ma_prog, tool_specs.TOOL_MAP)
        self.assertEqual(c_ma["operations"][0]["parameters"], {"type": "BEVEL", "settings": {"width": 0.05, "segments": 4}})
        tool_specs.validate_call("angelo_scene_program", c_ma)
        op_prog = {"mode": "APPLY", "write_set": [{"handle": "obj:Cube", "revision": "12345678"}],
                   "operations": [{"kind": "operator_run", "target": "obj:Cube", "parameters": {
                       "operator": "mesh.subdivide", "select": "SELECTOR",
                       "vertex_selector": '{"box": {"min": ["-1", "-1", "0"], "max": ["1", "1", "2"]}, "grow": "1", "linked": "true"}'}}]}
        c_op, _ = schema_dialects.coerce_direct_arguments("angelo_scene_program", op_prog, tool_specs.TOOL_MAP)
        self.assertEqual(c_op["operations"][0]["parameters"]["vertex_selector"], {"box": {"min": [-1, -1, 0], "max": [1, 1, 2]}, "grow": 1, "linked": True})
        tool_specs.validate_call("angelo_scene_program", c_op)
        sn_prog = {"mode": "APPLY", "operations": [{"kind": "shader_nodes", "target": "obj:Cube", "parameters": {
            "material": "Mat", "links": [],
            "nodes": [{"id": "n1", "type": "TEX_NOISE", "inputs": {"Scale": "5.5", "Detail": "4", "Vector": "[1, 2, 3]"}},
                      {"id": "m1", "type": "MATH", "inputs": {"Value": "2.5"}, "settings": {"operation": "ADD", "use_clamp": "true"}},
                      {"id": "p1", "type": "ShaderNodeBsdfPrincipled", "inputs": {"Roughness": "0.4"}}]}}]}
        c_sn, _ = schema_dialects.coerce_direct_arguments("angelo_scene_program", sn_prog, tool_specs.TOOL_MAP)
        nodes = c_sn["operations"][0]["parameters"]["nodes"]
        self.assertEqual((nodes[0]["inputs"], nodes[1]["inputs"], nodes[1]["settings"]["use_clamp"], nodes[2]["inputs"]["Roughness"]),
                         ({"Scale": 5.5, "Detail": 4, "Vector": [1, 2, 3]}, {"Value": 2.5}, True, "0.4"))
        c_rec, _ = schema_dialects.coerce_direct_arguments(
            "angelo_apply_recipe", {"recipe": "bevel-and-shade", "mode": "APPLY", "target": "obj:Cube",
                                    "parameters": '{"width": "0.03", "segments": "2", "apply_scale": "true"}'}, tool_specs.TOOL_MAP)
        self.assertEqual(c_rec["parameters"], {"width": 0.03, "segments": 2, "apply_scale": True})

    def test_coercion_preserves_strings_and_rejects_nonfinite_and_bool_as_int(self):
        # Legitimate string fields (code, description, path, name) are NEVER corrupted.
        c_py, _ = schema_dialects.coerce_direct_arguments(
            "angelo_execute_python",
            {"description": "true", "code": "123", "rollback": "true"},
            tool_specs.TOOL_MAP,
        )
        self.assertEqual(c_py["description"], "true")
        self.assertEqual(c_py["code"], "123")
        self.assertIs(c_py["rollback"], True)

        # NaN / Infinity are never coerced to floats; bool-as-int is never coerced.
        c_q, _ = schema_dialects.coerce_direct_arguments(
            "angelo_query",
            {"precision": "FULL", "queries": [{"kind": "SUMMARY", "limit": "true"}]},
            tool_specs.TOOL_MAP,
        )
        self.assertEqual(c_q["precision"], "FULL")
        self.assertEqual(c_q["queries"][0]["limit"], "true")

        c_m, _ = schema_dialects.coerce_direct_arguments(
            "angelo_measure",
            {"precision": "4", "measurements": [{"kind": "RAY_CAST", "origin": "[0, 0, 5]", "direction": ["0", "0", "-1"], "max_distance": "NaN"}]},
            tool_specs.TOOL_MAP,
        )
        self.assertEqual((c_m["precision"], c_m["measurements"][0]["origin"], c_m["measurements"][0]["direction"], c_m["measurements"][0]["max_distance"]),
                         (4, [0, 0, 5], [0, 0, -1], "NaN"))

    def test_recursive_unions_astra_repro_python_literals_recursion_and_gemini_enums(self):
        # Astra H-7 reproduced rows 1-2: GN open-value nested union accepts string -> "[1,2]" and "null" MUST stay strings!
        gn_prog = {
            "mode": "APPLY",
            "operations": [{"kind": "modifier_input_set", "target": "obj:Cube", "parameters": {
                "operation": "SET_INPUTS", "modifier": "GN",
                "inputs": {"a": "[1,2]", "b": "null", "c": "True", "d": "None"},
            }}],
        }
        c_gn, _ = schema_dialects.coerce_direct_arguments("angelo_scene_program", gn_prog, tool_specs.TOOL_MAP)
        self.assertEqual(c_gn["operations"][0]["parameters"]["inputs"], {"a": "[1,2]", "b": "null", "c": "True", "d": "None"})

        # Astra H-7 reproduced rows 3-4: nullable nested array union mesh_from_data.edges coerces BOTH "[[0,1]]" and [["0","1"]].
        for raw_edges in ("[[0,1]]", [["0", "1"]]):
            mfd_prog = {"mode": "APPLY", "operations": [{"kind": "mesh_from_data", "target": None, "parameters": {
                "verts": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "edges": raw_edges,
            }}]}
            c_mfd, _ = schema_dialects.coerce_direct_arguments("angelo_scene_program", mfd_prog, tool_specs.TOOL_MAP)
            self.assertEqual(c_mfd["operations"][0]["parameters"]["edges"], [[0, 1]], raw_edges)

        # Row 5: multi-type list ["number", "string"] accepts string -> never coerces; _schema_accepts_type inspects FULL list!
        multi = {"type": ["number", "string"]}
        self.assertTrue(schema_dialects._schema_accepts_type(multi, "number"))
        self.assertTrue(schema_dialects._schema_accepts_type(multi, "string"))
        self.assertEqual(schema_dialects._coerce_str_value("42", multi), (False, "42"))
        # Cyclic $ref guard in _flatten_union_variants
        cdefs = {"loop": {"oneOf": [{"$ref": "#/$defs/loop"}, {"type": "string"}]}}
        self.assertTrue(schema_dialects._schema_accepts_type({"$ref": "#/$defs/loop"}, "string", cdefs))
        # Python True/False/None literals ONLY on strictly boolean / null schemas (never when string accepted or on int).
        self.assertEqual(schema_dialects._coerce_str_value("True", {"type": "boolean"}), (True, True))
        self.assertEqual(schema_dialects._coerce_str_value("False", {"type": "boolean"}), (True, False))
        self.assertEqual(schema_dialects._coerce_str_value("None", {"type": "boolean"}), (False, "None"))
        self.assertEqual(schema_dialects._coerce_str_value("None", {"oneOf": [{"type": "integer"}, {"type": "null"}]}), (True, None))
        self.assertEqual(schema_dialects._coerce_str_value("True", {"type": "integer"}), (False, "True"))
        self.assertEqual(schema_dialects._coerce_str_value("True", {"type": ["boolean", "string"]}), (False, "True"))
        # Deep JSON RecursionError & nested non-finite float rejection (1e500, NaN, Infinity).
        deep = "[" * 2500 + "]" * 2500
        self.assertEqual(schema_dialects._coerce_str_value(deep, {"type": "array"}), (False, deep))
        self.assertEqual(schema_dialects._coerce_str_value("[1, 1e500]", {"type": "array"}), (False, "[1, 1e500]"))
        self.assertEqual(schema_dialects._coerce_str_value('{"a": [1e500]}', {"type": "object"}), (False, '{"a": [1e500]}'))
        self.assertEqual(schema_dialects._coerce_str_value("[NaN]", {"type": "array"}), (False, "[NaN]"))
        # Opus M-5: Gemini non-string enums dropped into description; string enums preserved; nested oneOf flattened.
        g_int = schema_dialects.gemini_safe_schema({"type": "integer", "enum": [1, 2, 4], "description": "Levels"})
        self.assertEqual(g_int["type"], "integer")
        self.assertNotIn("enum", g_int)
        self.assertIn("1 | 2 | 4", g_int["description"])
        g_bool = schema_dialects.gemini_safe_schema({"const": False})
        self.assertEqual(g_bool["type"], "boolean")
        self.assertNotIn("enum", g_bool)
        self.assertIn("False", g_bool["description"])
        g_str = schema_dialects.gemini_safe_schema({"enum": ["A", "B"]})
        self.assertEqual(g_str["enum"], ["A", "B"])
        g_edges = schema_dialects.gemini_safe_schema(
            {"oneOf": [{"oneOf": [{"type": "array", "items": {"type": "integer"}}, {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}}]}, {"type": "null"}]}
        )
        self.assertEqual((g_edges["type"], g_edges.get("nullable")), ("array", True))


class RuntimeWiringTests(unittest.TestCase):
    def test_providers_coerces_codex_gemini_api_calls_and_upgrades_gemini_api_instructions(self):
        # 1. coerce_codex_call coerces valid namespaces and skips foreign namespaces / non-dict args.
        raw_params = {
            "threadId": "t1", "turnId": "u1", "callId": "c1",
            "tool": "angelo_query",
            "arguments": {"precision": "5", "queries": [{"kind": "SUMMARY", "limit": "8"}]},
        }
        coerced = schema_dialects.coerce_codex_call(raw_params)
        self.assertEqual(coerced["arguments"]["precision"], 5)
        self.assertEqual(coerced["arguments"]["queries"][0]["limit"], 8)
        foreign = dict(raw_params, namespace="foreign")
        self.assertIs(schema_dialects.coerce_codex_call(foreign), foreign)

        # 2. CodexProvider._request wires coerce_codex_call BEFORE dispatch_dynamic_call.
        class _FakeController:
            state = {"provider": "gemini_api", "options": {}}
            workspace = Path("/tmp")
            turn_options = None
            models = []
            allowed_tools = None
            short_identifiers = True
            voice = None
            instructions = ""
            cancelled = False

        provider = providers.CodexProvider(_FakeController(), {})
        provider.rpc = mock.MagicMock()
        provider._scope.begin(provider.controller, "t1", starting=False)
        provider._scope.turn_id = "u1"
        captured = {}
        def _fake_dispatch(prov, req_id, params, context, rpc, owner, token, **kwargs):
            captured["params"] = params

        with mock.patch("angelo_agent.codex_delivery.dispatch_dynamic_call", side_effect=_fake_dispatch), \
             mock.patch("angelo_agent.steering_delivery.codex_event"):
            provider._request(1, "item/tool/call", raw_params)
        self.assertEqual(captured["params"]["arguments"]["precision"], 5)
        self.assertEqual(captured["params"]["arguments"]["queries"][0]["limit"], 8)

        # 3. CodexProvider._thread_parameters replaces CODEX_DEFERRED_GUIDANCE + comma wall on gemini_api ONLY.
        gem_models = chat_settings.normalize_models(provider_specs.BASE_SPECS["gemini_api"]["models"])
        params, _selected = provider._thread_parameters(gem_models)
        inst = params["baseInstructions"]
        self.assertNotIn(codex_text.CODEX_DEFERRED_GUIDANCE, inst)
        self.assertNotIn('Other action kinds (angelo_agent_capabilities {family:"ACTIONS",names:[...]}):', inst)
        self.assertIn("Tool routing (choose the single matching tool", inst)
        self.assertIn("v3.3.0 procedural & domain kinds", inst)
        self.assertIn('Other check kinds ({family:"CHECKS"}):', inst)

        # Voice thread on gemini_api keeps voice instructions unchanged.
        voice_params, _ = provider._thread_parameters(gem_models, voice=True)
        self.assertNotIn("v3.3.0 procedural & domain kinds", voice_params["baseInstructions"])

    def test_antigravity_mcp_restores_core_descriptions_and_coerces_without_breaking_boundary(self):
        # 1. tools/list restores concise (<= 160 char) descriptions on core tools + ALWAYS_LOAD.
        srv = antigravity_mcp.ToolServer("angelo", tools=claude_direct_schema.tool_list, calls=lambda *a: {})
        listed = srv.message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        by_name = {t["name"]: t for t in listed}
        for name in ("angelo_query", "angelo_measure", "angelo_scene_program", "angelo_view", "angelo_execute_python"):
            desc = by_name[name].get("description", "")
            self.assertTrue(desc, f"Missing description on {name}")
            self.assertLessEqual(len(desc), 160, name)
            self.assertIs(by_name[name]["_meta"][antigravity_mcp.ALWAYS_LOAD], True, name)
        # Complete sentence / kinds preserved (not clipped at 86 chars).
        self.assertIn("socket queries in one snapshot.", by_name["angelo_query"]["description"])
        self.assertIn("DIMENSIONS", by_name["angelo_measure"]["description"])

        # 2. Standalone ToolServer coerces incoming tools/call arguments before callback.
        seen = {}
        def _standalone_call(identity, name, arguments, turn):
            seen["args"] = arguments
            return {"content": [{"type": "text", "text": "ok"}], "isError": False}

        srv_plain = antigravity_mcp.ToolServer("angelo", tools=lambda: [], calls=_standalone_call)
        srv_plain.message({
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "angelo_query", "arguments": {"precision": "5", "queries": [{"kind": "SUMMARY", "limit": "7"}]}},
        })
        self.assertEqual(seen["args"]["precision"], 5)
        self.assertEqual(seen["args"]["queries"][0]["limit"], 7)

        # Non-dict arguments still returns JSON-RPC -32602.
        bad = srv_plain.message({
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "angelo_query", "arguments": "not-an-object"},
        })
        self.assertEqual(bad["error"]["code"], -32602)

        # 3. Provider-bound ToolServer (has _boundary) preserves wire args for Boundary.served, while run_call coerces!
        wire_recorded = {}
        coerced_recorded = {}

        class _FakeDirectState:
            def admit(self, key, put):
                self._put = put
                return True
            def arrived(self): return 1
            def call(self, name, arguments, ticket):
                coerced_recorded["args"] = arguments
                return {"content": [{"type": "text", "text": "ok"}], "isError": False}
            def left(self): pass
            def answered(self, key, value): self._put(value)
            def why(self, err): return str(err)

        class _FakeBoundaryProvider:
            _boundary = object()
            def tool_call(self, identity, name, arguments, turn):
                wire_recorded["args"] = arguments  # Must match wire rawInput for Boundary.served!
                return antigravity_mcp.run_call(_FakeDirectState(), identity, name, arguments)

        prov = _FakeBoundaryProvider()
        srv_bound = antigravity_mcp.ToolServer("angelo", tools=lambda: [], calls=prov.tool_call)
        wire_input = {"precision": "5", "queries": [{"kind": "SUMMARY", "limit": "9"}]}
        srv_bound.message({
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "angelo_query", "arguments": wire_input},
        })
        self.assertEqual(wire_recorded["args"]["precision"], "5")  # Exact wire args for Boundary.served
        self.assertEqual(coerced_recorded["args"]["precision"], 5)  # Coerced before state.call / validate_call
        self.assertEqual(coerced_recorded["args"]["queries"][0]["limit"], 9)

    def test_external_mcp_coerces_catalog_direct_and_part_calls_before_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = external_mcp.Server("claude-code", tmp)
            res = server.call(1, {"name": "angelo_action_catalog_search", "arguments": {"query": "mesh_profile", "limit": "2", "include_schema": "true"}})
            self.assertFalse(res["isError"])
            self.assertLessEqual(len(res["structuredContent"]["matches"]), 2)
            self.assertIn("parameters_schema", res["structuredContent"]["matches"][0])
            self.assertTrue(server.call(2, {"name": "angelo_action_catalog_search", "arguments": {"query": "mesh_profile", "limit": "true"}})["isError"])
            captured = {}
            def _fake_direct(identity, name, arguments, params):
                captured[name] = arguments
                return {"content": [{"type": "text", "text": "{}"}], "isError": False}
            server.direct = _fake_direct
            server.call(3, {"name": "angelo_query", "arguments": {"part": "p1", "precision": "4", "queries": [{"kind": "SUMMARY", "limit": "6"}]}})
            self.assertEqual((captured["angelo_query"]["part"], captured["angelo_query"]["precision"], captured["angelo_query"]["queries"][0]["limit"]), ("p1", 4, 6))
            server.call(4, {"name": "angelo_part_merge", "arguments": {"parts": [{"part": "p1", "again": "true", "placements": [{"location": "[1, 2, 3]", "ground": "0.5"}]}]}})
            mp = captured["angelo_part_merge"]["parts"][0]
            self.assertEqual((mp["again"], mp["placements"][0]["location"], mp["placements"][0]["ground"]), (True, [1, 2, 3], 0.5))


if __name__ == "__main__":
    unittest.main()
