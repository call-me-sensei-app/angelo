# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wave 2A-2: CI prompt-drift lint, stub/wire budgets, Signature Card v2, Compact MCP, and coverage accounting."""

import suite_isolation  # noqa: F401

import ast
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
HERE = Path(__file__).resolve().parent
for _p in (str(ADDON_PARENT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from angelo_agent import (  # noqa: E402
    action_schemas,
    action_signature_card as asc,
    action_v330_registry,
    antigravity_turns,
    claude_direct_schema,
    claude_direct_text,
    codex_reference,
    codex_text,
    external_mcp_tools,
    operator_run_v330_families as ops330,
    plan_kinds,
    plan_schema,
    tier0_surface,
    tool_specs,
    tool_specs_codex,
)
import native_coverage_metrics  # noqa: E402

CORE_TIER0_TOOLS = (
    "angelo_query",
    "angelo_measure",
    "angelo_view",
    "angelo_scene_program",
    "angelo_action_catalog_search",
    "angelo_blender_api",
    "angelo_execute_python",
)
CANONICAL_V330_FAMILIES = (
    "mesh_from_data",
    "mesh_profile",
    "repeat",
    "generate",
    "scene_assemble",
    "node_graph_patch",
)
LEGACY_DEMOTED = (
    "create_lathe",
    "create_sweep",
    "pattern_linear",
    "batch",
    "shader_nodes",
    "node_edit",
    "material_pbr_preset",
)


class PromptDriftLintTests(unittest.TestCase):
    """CI prompt-drift lint: every runtime teaches core Tier-0 tools and canonical v3.3.0 families."""

    def _runtime_texts(self):
        acp_ctx = SimpleNamespace(
            base_instructions=None, allowed_tools=None, instructions="",
            state={"messages": []}, settings={}, models=[],
        )
        return {
            "claude_direct": claude_direct_text.for_tools(None),
            "codex_code_mode": codex_text.codex_instructions(short_identifiers=True, deferred=True, plan=False, team=True),
            "codex_plan_mode": codex_text.codex_instructions(short_identifiers=True, deferred=True, plan=True, team=True),
            "antigravity_acp": antigravity_turns.instructions(acp_ctx),
            "external_mcp_compact": external_mcp_tools.app_tools("compact")["instructions"],
            "external_mcp_full": external_mcp_tools.app_tools("full")["instructions"],
        }

    def test_every_runtime_teaches_core_tier0_tools_and_v330_families(self):
        for runtime, text in self._runtime_texts().items():
            with self.subTest(runtime=runtime):
                for tool_name in CORE_TIER0_TOOLS:
                    self.assertIn(tool_name, text, f"{runtime} missing Tier-0 tool {tool_name}")
                for family in CANONICAL_V330_FAMILIES:
                    self.assertIn(family, text, f"{runtime} missing canonical v3.3.0 family {family}")

    def test_codex_reference_and_code_mode_hierarchy(self):
        for plan in (False, True):
            ref = codex_reference.program_reference(short_identifiers=True, plan=plan)
            for name in ("angelo_query", "angelo_measure", "angelo_action_catalog_search"):
                self.assertIn(name, ref)
            for fam in CANONICAL_V330_FAMILIES + ("mesh_heightfield", "mesh_parametric", "operator_run"):
                self.assertIn(fam, ref)
        guidance = codex_text.CODEX_TOOLS_GUIDANCE
        for marker in (
            "tools.angelo_scene_program",
            "Code Mode JS orchestration",
            "tools.angelo_query",
            "tools.angelo_measure",
            "tools.angelo_execute_python",
            "angelo.run",
            "raw bpy",
        ):
            self.assertIn(marker, guidance)

    def test_antigravity_acp_has_no_claude_plan_contradictions(self):
        ctx = SimpleNamespace(
            base_instructions=None, allowed_tools=None, instructions="",
            state={"messages": []}, settings={}, models=[],
        )
        text = antigravity_turns.instructions(ctx)
        self.assertNotIn("No computer use or MCP server needed", text)
        self.assertIsNone(re.search(r"mcp__?[A-Za-z]", text))
        self.assertIn("Action signature card", text)
        self.assertIn("Task -> Canonical Verb Chooser", text)


class WireBudgetAndStubsTests(unittest.TestCase):
    def test_claude_direct_has_zero_bare_empty_stubs_and_stays_under_38kb(self):
        tools = claude_direct_schema.tool_list()
        bare_empty = [t["name"] for t in tools if t.get("inputSchema") == {"type": "object"}]
        self.assertEqual(bare_empty, [], f"Bare empty stubs remain: {bare_empty}")
        for tool in tools:
            self.assertTrue((tool.get("description") or "").strip(), f"Blank description on {tool['name']}")
        total_bytes = len(json.dumps(tools, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(total_bytes, 38 * 1024, f"Claude Direct tools/list {total_bytes} B > 38 KB")

    def test_codex_more_namespace_and_total_stay_within_target_budgets(self):
        tools = tool_specs_codex.codex_tools(short_identifiers=True, defer=True)
        total_bytes = len(json.dumps(tools, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        namespaces = [t for t in tools if t.get("type") == "namespace"]
        self.assertEqual(len(namespaces), 1)
        more_bytes = len(json.dumps(namespaces[0], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLess(more_bytes, 35_000, f"Codex more namespace {more_bytes} B >= 35 KB")
        self.assertLess(total_bytes, 65_000, f"Codex total tools {total_bytes} B >= 65 KB")
        more_names = {t["name"] for t in namespaces[0]["tools"]}
        self.assertIn("angelo_apply_recipe", more_names)
        # Code mode TS declarations promote V330 Tier-0 tools at top level (not more__).
        decls = codex_reference.code_mode_declarations(None, short_identifiers=True)
        for name in ("angelo_query", "angelo_measure", "angelo_action_catalog_search"):
            self.assertIn(f"{name}(args:", decls)
            self.assertNotIn(f"more__{name}(", decls)

    def test_angelo_apply_recipe_is_deferred_but_callable_and_discoverable(self):
        self.assertNotIn("angelo_apply_recipe", tier0_surface.BUILTIN_TIER0_SET)
        self.assertIn("angelo_apply_recipe", plan_kinds.DEFERRED_TOOLS)
        self.assertIn("angelo_apply_recipe", claude_direct_schema.DIRECT_DEFERRED_TOOLS)
        self.assertIn("angelo_apply_recipe", tool_specs.TOOL_MAP)
        looked = plan_schema.lookup("TOOLS", ["angelo_apply_recipe"])
        self.assertEqual([t["name"] for t in looked["tools"]], ["angelo_apply_recipe"])
        recipe_stub = next(t for t in claude_direct_schema.tool_list() if t["name"] == "angelo_apply_recipe")
        self.assertIn("recipe", recipe_stub["inputSchema"]["properties"])
        self.assertIn("bevel-and-shade", recipe_stub["inputSchema"]["properties"]["recipe"]["enum"])


class CompactMcpTests(unittest.TestCase):
    def test_compact_mcp_includes_job_cancel_preview_lifecycle_and_catalog_params(self):
        compact = external_mcp_tools.app_tools("compact")
        tools = compact["tools"]
        names = {t["name"] for t in tools}
        required_new = {
            "angelo_job_cancel", "angelo_inspect_preview", "angelo_accept_preview", "angelo_discard_preview",
            "angelo_file_status", "angelo_import_file", "angelo_export_file",
        }
        self.assertTrue(required_new <= names)
        self.assertTrue(required_new <= set(tier0_surface.MCP_COMPACT_EXTRA))
        self.assertEqual(len(tools), 23)
        self.assertIn("angelo_call_tool", names)
        tools_bytes = len(json.dumps(tools, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(tools_bytes, 20 * 1024, f"Compact MCP tools JSON {tools_bytes} B > 20 KB")
        line1 = compact["instructions"].splitlines()[0]
        self.assertLessEqual(len(line1), 250, f"Compact MCP Line 1 exceeds 250 chars: {len(line1)}")
        self.assertIn("FBX/GLB", line1)
        self.assertIn("garment", line1.lower())
        cat = next(t for t in tools if t["name"] == "angelo_action_catalog_search")
        props = cat["inputSchema"]["properties"]
        self.assertEqual(props["scope"]["enum"], ["ACTION", "TOOL", "NODE_TYPE", "FEATURE"])
        self.assertEqual(props["family_index"]["type"], "boolean")
        for tool_name in required_new:
            self.assertIn(tool_name, compact["instructions"])


class SignatureCardV2Tests(unittest.TestCase):
    def test_chooser_legacy_demotion_hygiene_and_untruncated_discriminators(self):
        card = asc.render_signature_card(include_mcp=False)
        self.assertEqual(card, asc.render_signature_card(include_mcp=False))
        self.assertIn("## Task -> Canonical Verb Chooser", card)
        # Demoted legacy verbs stay registered in OPERATION_SCHEMAS, absent from Tier A/B default lines,
        # and redirected in the single legacy alias footnote.
        body, legacy_foot = card.split("Legacy aliases (", 1)
        for legacy in LEGACY_DEMOTED:
            self.assertIn(legacy, action_schemas.OPERATION_SCHEMAS)
            self.assertNotIn(f"\n{legacy}[", body, f"{legacy} should be demoted out of Tier A/B")
            self.assertIn(f"{legacy}[", legacy_foot)
        # scene_hygiene_ops & image_manage surfaced explicitly in Tier A with full enum values.
        tier_a = body.split("## Core Actions (Tier A", 1)[1].split("\n## ", 1)[0]
        self.assertIn("scene_hygiene_ops[scene](", tier_a)
        for op in ("WORLD_SETUP", "VIEW_LAYER_PASSES", "COLLECTION_MANAGE", "BLEND_APPEND_LINK", "DATA_TRANSFER", "ORPHANS_PURGE"):
            self.assertIn(op, tier_a)
        self.assertIn("image_manage[scene](", tier_a)
        for op in ("PACK", "UNPACK"):
            self.assertIn(op, tier_a)
        # Zero truncation ('|…') on ANY discriminator or required enum across all action schemas.
        for kind, schema in sorted(action_schemas.OPERATION_SCHEMAS.items()):
            props, req, defs = asc._param_object(schema)
            for pname, pschema in props.items():
                if pname in asc.DISCRIMINATOR_PARAMS or pname in req:
                    rendered = asc._short_type(pschema, defs, max_enums=2, full_enum=True)
                    self.assertNotIn("|…", rendered, f"{kind}.{pname} truncated: {rendered}")


class CoverageAccountingTests(unittest.TestCase):
    def test_all_v330_typed_kinds_credited_and_rna_summary_with_and_without_tool_settings(self):
        expected_core_v330 = {
            "mesh_from_data", "mesh_profile", "mesh_heightfield", "mesh_parametric",
            "repeat", "generate", "scene_assemble",
            "bone_constraint_manage", "ik_setup", "bones_from_data", "skin_bind",
            "weights_op", "driver_set", "keyframes_set",
            "node_graph_patch", "modifier_input_set", "material_pbr_setup", "image_manage",
            "attribute_fill", "rigidbody_setup", "gp_draw", "scene_hygiene_ops",
        }
        self.assertGreaterEqual(len(ops330.V330_TYPED_ACTION_CREDITS), 22)
        self.assertTrue(expected_core_v330 <= set(ops330.V330_TYPED_ACTION_CREDITS))
        self.assertGreaterEqual(len(ops330.V330_TYPED_COVERED_OPERATORS), 120)
        self.assertTrue(set(ops330.V330_TYPED_COVERED_OPERATORS) <= set(native_coverage_metrics.COVERED_OPERATORS))
        summary = native_coverage_metrics.summarize_rna_coverage(
            {
                "Object": {"location", "scale"},
                "Scene": {"frame_start", "frame_end", "tool_settings.use_snap", "tool_settings.snap_target"},
            },
            {
                "Object": {"location", "scale"},
                "Scene": {"frame_start", "tool_settings.use_snap"},
            },
        )
        self.assertEqual(summary["editable"], 6)
        self.assertEqual(summary["generic_or_typed"], 4)
        self.assertEqual(summary["tool_settings_editable"], 2)
        self.assertEqual(summary["editable_excluding_tool_settings"], 4)
        self.assertEqual(summary["generic_or_typed_excluding_tool_settings"], 3)
        self.assertAlmostEqual(summary["rna_editable_pct"], 66.67, places=2)
        self.assertAlmostEqual(summary["rna_editable_excluding_tool_settings_pct"], 75.0, places=2)

    def test_pure_modules_no_numpy_ok_and_line_caps(self):
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "import angelo_agent.tier0_surface\n"
            "import angelo_agent.action_signature_card\n"
            "import angelo_agent.operator_run_v330_families\n"
            "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)
        caps = {
            ADDON_PARENT / "angelo_agent" / "tier0_surface.py": 220,
            ADDON_PARENT / "angelo_agent" / "action_signature_card.py": 400,
            ADDON_PARENT / "angelo_agent" / "codex_reference.py": 500,
            ADDON_PARENT / "angelo_agent" / "external_mcp_tools.py": 480,
            ADDON_PARENT / "angelo_agent" / "operator_run_v330_families.py": 450,
            HERE / "native_coverage_metrics.py": 500,
        }
        for path, cap in caps.items():
            line_count = len(path.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(line_count, cap, f"{path.name} has {line_count} lines (cap {cap})")


if __name__ == "__main__":
    unittest.main()
