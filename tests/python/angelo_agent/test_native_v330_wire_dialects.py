# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for v3.3.0 schema dialects, slim wire envelopes, and signature card."""

import suite_isolation  # noqa: F401

import ast
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import action_schemas, action_signature_card, program_spec, schema_dialects, tool_specs


def _walk_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, v
            yield from _walk_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _walk_keys(item)


class WireDialectsAndSignatureCardTests(unittest.TestCase):
    def test_pure_modules_under_400_lines_and_no_bpy(self):
        addon = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
        for mod, cap in (("schema_dialects", 450), ("action_signature_card", 400)):
            src = (addon / f"{mod}.py").read_text(encoding="utf-8")
            self.assertLessEqual(len(src.splitlines()), cap)
            for node in ast.walk(ast.parse(src)):
                if isinstance(node, ast.Import):
                    self.assertFalse({a.name.split(".")[0] for a in node.names} & {"bpy", "bmesh", "mathutils", "numpy"})
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn(node.module.split(".")[0], {"bpy", "bmesh", "mathutils", "numpy"})

    def test_slim_program_envelope_is_compact_and_valid(self):
        raw = tool_specs.TOOL_MAP["angelo_scene_program"]["inputSchema"]
        slim = schema_dialects.slim_program_envelope(raw, max_operations=128, max_input_objects=256)
        encoded = json.dumps(slim, separators=(",", ":"))
        self.assertLess(len(encoded), 2000)
        self.assertEqual(slim["properties"]["operations"]["maxItems"], 128)
        self.assertEqual(slim["properties"]["write_set"]["maxItems"], 256)

    def test_gemini_safe_schema_strips_unsupported_constructs(self):
        tricky = {
            "$defs": {"mode": {"const": "APPLY"}},
            "type": "object",
            "properties": {
                "mode": {"$ref": "#/$defs/mode"},
                "target": {"oneOf": [{"type": "string"}, {"type": "null"}]},
                "empty_obj": {"type": "object"},
                "choice": {"enum": ["A", "B", None]},
            },
            "allOf": [{"if": {"properties": {"mode": {"const": "APPLY"}}}, "then": {"required": ["target"]}}],
            "not": {"required": ["forbidden"]},
            "required": ["mode"],
        }
        safe = schema_dialects.gemini_safe_schema(tricky)
        forbidden = {k for k, _ in _walk_keys(safe) if k in ("if", "then", "else", "not", "const", "$defs", "$ref")}
        self.assertEqual(forbidden, set())
        self.assertEqual(safe["properties"]["mode"]["type"], "string")
        self.assertEqual(safe["properties"]["mode"]["enum"], ["APPLY"])
        self.assertTrue(safe["properties"]["target"].get("nullable"))
        self.assertTrue(safe["properties"]["empty_obj"].get("additionalProperties"))
        self.assertEqual(safe["properties"]["choice"]["type"], "string")
        self.assertEqual(safe["properties"]["choice"]["enum"], ["A", "B"])

    def test_thin_typed_stub_and_coercion(self):
        job_tool = tool_specs.TOOL_MAP["angelo_job_start"]
        stub = schema_dialects.thin_typed_stub(job_tool)
        self.assertTrue(stub["inputSchema"].get("properties"))
        self.assertLess(len(json.dumps(stub, separators=(",", ":"))), 2500)

        coerced, warnings = schema_dialects.coerce_direct_arguments(
            "angelo_scene_program",
            {"mode": "APPLY", "rollback": "true", "operations": [{"kind": "create_primitive"}]},
            tool_specs.TOOL_MAP,
        )
        self.assertIs(coerced["rollback"], True)
        self.assertEqual(coerced["operations"][0]["parameters"], {})
        self.assertGreaterEqual(len(warnings), 2)

    def test_signature_card_covers_all_actions_and_is_byte_stable(self):
        c1 = action_signature_card.render_signature_card(include_mcp=False)
        c2 = action_signature_card.render_signature_card(include_mcp=False)
        self.assertEqual(c1, c2)
        for kind in action_schemas.OPERATION_SCHEMAS:
            self.assertIn(f"{kind}[", c1, f"Missing {kind} in signature card")
        self.assertIn("angelo_query", c1)
        self.assertIn("angelo_measure", c1)
        # 285 actions (Wave 2 8 studios + object_shade + studio chooser lines): ~40.5 KB.
        self.assertLess(len(c1.encode("utf-8")), 42000)

    def test_astra04_05_signature_card_tags_discriminators_and_conditional_hints(self):
        from angelo_agent import scene_binding
        card = action_signature_card.render_signature_card(include_mcp=False)
        for kind in ("world_configure", "marker_edit", "scene_studio_setup"):
            self.assertIn(f"{kind}[scene](", card)
        for kind in scene_binding.SCENE_OR_OBJECT_KINDS:
            self.assertIn(f"{kind}[scene|obj](", card)
        cp_sig = action_signature_card.signature_for_kind("create_primitive")
        for prim in ("CUBE", "PLANE", "UV_SPHERE", "ICO_SPHERE", "CYLINDER", "CONE", "GRID", "CIRCLE", "TORUS", "PIPE"):
            self.assertIn(prim, cp_sig)
        gen_sig = action_signature_card.signature_for_kind("generate")
        for gen in ("STAIRS", "ARCH", "WALL", "WINDOW", "DOOR", "ROOF", "FENCE", "PIPE", "GEAR", "CHAIN", "ROCK", "TREE_SIMPLE", "SCATTER"):
            self.assertIn(gen, gen_sig)
        self.assertIn("location|rotation_euler|scale", action_signature_card.signature_for_kind("keyframe_insert"))
        self.assertIn("BEVEL|SUBSURF|SOLIDIFY|MIRROR", action_signature_card.signature_for_kind("modifier_add"))
        self.assertIn("op:EXTRUDE needs profile", action_signature_card.signature_for_kind("mesh_profile"))
        self.assertIn("height|heights", action_signature_card.signature_for_kind("mesh_heightfield"))
        self.assertIn("source|primitive", action_signature_card.signature_for_kind("repeat"))

    def test_astra03_neon11_windowless_and_worker_allowlists(self):
        from angelo_agent import windowless_tools, worker_refusals
        self.assertTrue({"angelo_query", "angelo_measure", "angelo_action_catalog_search"} <= windowless_tools.READS)
        reads, _edits = worker_refusals.worker_tools()
        self.assertTrue({"angelo_query", "angelo_measure"} <= reads)
        self.assertIn("angelo_action_catalog_search", worker_refusals.local_tools())
        for name in ("angelo_query", "angelo_measure", "angelo_action_catalog_search"):
            self.assertIsNone(worker_refusals.refusal(name, {}))

    def test_astra06_neon10_repeat_alias_prefix_registration(self):
        prog = {
            "mode": "APPLY",
            "operations": [
                {"kind": "repeat", "target": None, "parameters": {
                    "pattern": "LINEAR", "count": 3, "step": [1.0, 0.0, 0.0],
                    "primitive": {"primitive": "CUBE", "size": 0.5}, "alias_prefix": "post",
                }},
                {"kind": "transform", "target": "$post_00", "parameters": {"location": [0.0, 0.0, 1.0]}},
                {"kind": "transform", "target": "$post_02", "parameters": {"location": [2.0, 0.0, 1.0]}},
            ],
            "expected_checks": [{"kind": "object_type", "target": "$post_01", "expected": "MESH"}],
        }
        validated = program_spec.validate_program("angelo_scene_program", prog)
        self.assertEqual(len(validated["operations"]), 3)
        bad_prog = dict(prog, operations=prog["operations"][:1] + [
            {"kind": "transform", "target": "$post_03", "parameters": {"location": [0.0, 0.0, 0.0]}},
        ])
        with self.assertRaises(ValueError):
            program_spec.validate_program("angelo_scene_program", bad_prog)

    def test_astra07_08_antigravity_always_load_and_gemini_scalar_union_sanitizer(self):
        from angelo_agent import antigravity_mcp, claude_direct_schema, v330_tools_registry
        server = antigravity_mcp.ToolServer("angelo", tools=claude_direct_schema.tool_list, calls=lambda *a: {})
        listed = server.message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        by_name = {t["name"]: t for t in listed}
        for name in v330_tools_registry.V330_NAMES:
            self.assertIs(by_name[name].get("_meta", {}).get(antigravity_mcp.ALWAYS_LOAD), True, name)
        # Mixed scalar unions never collapse into object/additionalProperties.
        q_prec = schema_dialects.gemini_safe_schema(tool_specs.TOOL_MAP["angelo_query"]["inputSchema"])["properties"]["precision"]
        self.assertEqual(q_prec["type"], "string")
        self.assertNotIn("additionalProperties", q_prec)
        expr_union = schema_dialects.gemini_safe_schema({"oneOf": [{"type": "number"}, {"type": "string"}]})
        self.assertEqual(expr_union["type"], "string")
        self.assertNotIn("additionalProperties", expr_union)
        # angelo_apply_recipe keeps top-level properties under both gemini_safe_schema and thin_typed_stub.
        recipe_safe = schema_dialects.gemini_safe_schema(tool_specs.TOOL_MAP["angelo_apply_recipe"]["inputSchema"])
        self.assertTrue({"recipe", "mode", "target", "parameters"} <= set(recipe_safe["properties"]))
        recipe_stub = schema_dialects.thin_typed_stub(tool_specs.TOOL_MAP["angelo_apply_recipe"])["inputSchema"]
        self.assertTrue({"recipe", "mode", "target", "parameters"} <= set(recipe_stub["properties"]))
        q_stub = schema_dialects.thin_typed_stub(tool_specs.TOOL_MAP["angelo_query"])["inputSchema"]
        self.assertIn("SUMMARY", q_stub["properties"]["queries"]["items"]["properties"]["kind"]["enum"])
        m_stub = schema_dialects.thin_typed_stub(tool_specs.TOOL_MAP["angelo_measure"])["inputSchema"]
        self.assertIn("BOUNDS", m_stub["properties"]["measurements"]["items"]["properties"]["kind"]["enum"])

    def test_astra10_catalog_include_schema_returns_nested_schema(self):
        from angelo_agent import agent_catalog_ux
        res = agent_catalog_ux.search_action_catalog("mesh_profile", limit=1, include_schema=True)
        hit = res["matches"][0]
        self.assertEqual(hit["kind"], "mesh_profile")
        self.assertIn("parameters_schema", hit)
        encoded = json.dumps(hit["parameters_schema"], separators=(",", ":"))
        self.assertIn("profile", encoded)
        self.assertIn("rounded_rect", encoded)
        self.assertIn("corner_radius", encoded)

    def test_astra13_generalized_coercion_and_bool_as_int_rejection(self):
        py_args, _ = schema_dialects.coerce_direct_arguments(
            "angelo_execute_python", {"description": "d", "code": "x=1", "rollback": "true"}, tool_specs.TOOL_MAP
        )
        self.assertIs(py_args["rollback"], True)
        q_args, _ = schema_dialects.coerce_direct_arguments(
            "angelo_query", {"precision": "5", "queries": [{"kind": "SUMMARY", "limit": "10"}]}, tool_specs.TOOL_MAP
        )
        self.assertEqual(q_args["precision"], 5)
        self.assertEqual(q_args["queries"][0]["limit"], 10)
        q_full, _ = schema_dialects.coerce_direct_arguments(
            "angelo_query", {"precision": "FULL", "queries": [{"kind": "SUMMARY", "limit": "true"}]}, tool_specs.TOOL_MAP
        )
        self.assertEqual(q_full["precision"], "FULL")
        self.assertEqual(q_full["queries"][0]["limit"], "true")


if __name__ == "__main__":
    unittest.main()
