# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for Angelo v3.0.0 AI Agent UX & MCP Discovery upgrades (NO_NUMPY_OK, no bpy)."""

import suite_isolation  # noqa: F401  Must be first: isolate provider state.

import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "scripts/addons_core"), str(HERE)]

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_schemas,
    agent_catalog_ux,
    claude_direct,
    external_mcp,
    external_mcp_direct,
    external_mcp_hidden,
    external_mcp_tools,
    plan_validation,
    program_spec,
)
from angelo_agent.controller import Controller, ToolDispatchBudget  # noqa: E402
from angelo_agent.external_clients import AppRegistry  # noqa: E402

SAMPLE_SCENE = agent_catalog_ux.SAMPLE_SCENE_HANDLE
SAMPLE_REV = "1" * 64


class UnsupportedCapabilitiesTests(unittest.TestCase):
    """P1-09: shipped v3.0.0 capabilities must not appear in CAPABILITIES['unsupported']."""

    def test_shipped_v300_capabilities_removed_from_unsupported(self):
        unsupported = set(action_schemas.CAPABILITIES["unsupported"])
        for shipped in ("export", "simulation", "automatic_weights"):
            self.assertNotIn(shipped, unsupported, f"{shipped!r} is shipped in v3.0.0 and must not be marked unsupported")
        self.assertIs(action_catalog.CAPABILITIES["unsupported"], action_schemas.CAPABILITIES["unsupported"])
        for genuinely_deferred in ("arbitrary_python", "custom_world_node_graphs", "panoramic_or_custom_cameras", "custom_light_node_graphs"):
            self.assertIn(genuinely_deferred, unsupported)


class AgentCatalogUxTests(unittest.TestCase):
    """P2-01, P2-02, P2-03 & Routing Hints over every registered action in Angelo."""

    def test_p2_01_100_percent_actions_have_non_empty_summaries(self):
        schemas, notes, _scene_kinds = agent_catalog_ux._collect_all_actions()
        self.assertGreaterEqual(len(schemas), 195)
        empty = [k for k in schemas if not str(notes.get(k, "")).strip()]
        self.assertEqual(empty, [], f"Actions missing summaries: {empty}")
        # Ensure search_action_catalog surfaces non-empty summaries and never leaks raw generic SETTINGS_NOTE alone.
        for kind in ("create_primitive", "mesh_extrude", "modifier_add", "material_principled", "openpbr_material", "action_catalog_search"):
            res = agent_catalog_ux.search_action_catalog(kind, limit=1)
            self.assertTrue(res["matches"])
            summary = res["matches"][0]["summary"]
            self.assertTrue(summary.strip(), kind)
            self.assertFalse(summary.startswith("Omitted settings/inputs stay unchanged"), kind)
        # Fallback synthesizer for hypothetical undocumented actions always produces crisp text.
        synth = agent_catalog_ux._synthesize_summary(
            "future_demo_op",
            {"type": "object", "properties": {"operation": {"type": "string", "enum": ["RUN", "CHECK"]}}, "required": ["operation"]},
            is_scene=True,
            is_create=False,
        )
        self.assertIn("future demo op", synth)
        self.assertIn("RUN", synth)

    def test_p2_02_100_percent_exact_name_search_ranks_first(self):
        schemas, _notes, _scene_kinds = agent_catalog_ux._collect_all_actions()
        mismatches = []
        for kind in schemas:
            res = agent_catalog_ux.search_action_catalog(kind, limit=3)
            top = res["matches"][0]["kind"] if res["matches"] else None
            if top != kind:
                mismatches.append((kind, top))
        self.assertEqual(mismatches, [], f"Exact-name search mismatches ({len(mismatches)}): {mismatches[:15]}")

    def test_p2_02_previously_mismatched_kinds_and_aliases(self):
        for kind in (
            "mesh_extrude", "modifier_add", "modifier_configure", "uv_pack", "light_configure",
            "property_set", "fcurve_modifier", "anim_layer", "create_object", "batch",
            "pattern_linear", "material_pbr_preset", "body_pose",
        ):
            top = agent_catalog_ux.search_action_catalog(kind, limit=1)["matches"][0]["kind"]
            self.assertEqual(top, kind)
        # Semantic alias discovery routes legacy / conceptual queries to shipped v3.0 actions.
        for query, expected_any in (
            ("export", {"game_preflight_export", "engine_asset_link", "usd_stage_edit"}),
            ("game_asset_pipeline", {"game_preflight_export", "game_lod_impostor", "game_cage_bake"}),
            ("gpu_fluid_sim", {"fluid_liquid_sim", "fluid_smoke_fire_sim", "mpm_continuum_sim"}),
            ("hair_groom", {"groom_stack_ops", "mesh_to_hair_groom"}),
            ("cloth_sim", {"garment_pattern_graph", "garment_sew_drape", "deformable_physics_sim"}),
            ("engine_asset_bridge", {"engine_asset_link"}),
            ("automatic_weights", {"skin_voxel_bind", "rig_transfer"}),
        ):
            kinds = {m["kind"] for m in agent_catalog_ux.search_action_catalog(query, limit=6)["matches"]}
            self.assertTrue(kinds & expected_any, f"Alias query {query!r} returned {kinds}, expected one of {expected_any}")

    def test_p2_03_100_percent_minimal_examples_pass_operation_and_program_validation(self):
        schemas, _notes, _scene_kinds = agent_catalog_ux._collect_all_actions()
        create_kinds = action_schemas.CREATE_KINDS
        op_failures = []
        prog_failures = []
        for kind in schemas:
            ex = agent_catalog_ux.minimal_example_for_action(kind)
            if kind in create_kinds:
                self.assertIsNone(ex["target"], f"Create kind {kind} must have target=None")
            else:
                self.assertIsInstance(ex["target"], str, f"Non-create kind {kind} must have string target handle")
            try:
                action_catalog.validate_operation(ex)
            except Exception as err:
                op_failures.append((kind, str(err)))
                continue
            written = set(action_catalog.written_references(ex))
            affected = set(action_catalog.affected_references(ex))
            read_only = affected - written
            prog = {
                "mode": "APPLY",
                "read_set": [{"handle": h, "revision": SAMPLE_REV} for h in sorted(read_only) if not h.startswith("$")],
                "write_set": [{"handle": h, "revision": SAMPLE_REV} for h in sorted(written) if not h.startswith("$")],
                "operations": [ex],
            }
            try:
                program_spec.validate_program("angelo_scene_program", prog)
            except Exception as err:
                prog_failures.append((kind, str(err)))
        self.assertEqual(op_failures, [], f"minimal_example validate_operation failures: {op_failures[:10]}")
        self.assertEqual(prog_failures, [], f"minimal_example validate_program failures: {prog_failures[:10]}")

    def test_routing_hints_see_also_and_instead_of_for_v26_v30_actions(self):
        schemas, _notes, _scene_kinds = agent_catalog_ux._collect_all_actions()
        # Every hint reference across the catalog must point to a real registered action kind.
        for kind, hints in agent_catalog_ux.ACTION_ROUTING_HINTS.items():
            if kind not in schemas:
                continue
            resolved = agent_catalog_ux._routing_hints_for(kind, schemas)
            for key in ("see_also", "instead_of"):
                for target_kind in resolved.get(key, ()):
                    self.assertIn(target_kind, schemas, f"{kind}.{key} references unknown action {target_kind!r}")
                    self.assertNotEqual(target_kind, kind)
        # Key v2.6-v3.0 pairs surface cleanly in search_action_catalog results.
        checks = [
            ("mesh_extrude", "see_also", "mesh_smart_extrude"),
            ("mesh_smart_extrude", "instead_of", "mesh_extrude"),
            ("groom_stack_ops", "see_also", "mesh_to_hair_groom"),
            ("mesh_to_hair_groom", "instead_of", "stylized_hair_panel"),
            ("garment_pattern_graph", "instead_of", "garment_pattern_create"),
            ("deformable_physics_sim", "see_also", "garment_pattern_graph"),
            ("game_preflight_export", "see_also", "engine_asset_link"),
            ("material_principled", "see_also", "openpbr_material"),
            ("openpbr_material", "instead_of", "material_principled"),
            ("pbr_paint_layer", "see_also", "openpbr_material"),
            ("fluid_liquid_sim", "see_also", "fluid_smoke_fire_sim"),
            ("scene_checkpoint", "see_also", "scene_verify_snapshot"),
            ("skin_voxel_bind", "instead_of", "armature_bind"),
        ]
        for kind, hint_field, expected in checks:
            match = agent_catalog_ux.search_action_catalog(kind, limit=1)["matches"][0]
            self.assertEqual(match["kind"], kind)
            self.assertIn(expected, match.get(hint_field, []), f"{kind}.{hint_field} missing {expected!r}")


class SelfHealingErrorTests(unittest.TestCase):
    """P2-04: self-healing recovery_hint across format_self_healing_error, Desktop, and MCP."""

    def test_format_self_healing_error_covers_all_failure_modes(self):
        # Unknown action kind
        unk = agent_catalog_ux.format_self_healing_error("mesh_extrud", "unknown kind")
        self.assertEqual(unk["error_code"], "UNKNOWN_ACTION_KIND")
        self.assertEqual(unk["did_you_mean"], "mesh_extrude")
        self.assertIn("minimal_example", unk)
        action_catalog.validate_operation(unk["minimal_example"])

        # Unknown parameter
        bad_p = agent_catalog_ux.format_self_healing_error("mesh_inset", "unknown field", {"face_indices": [0], "thicknes": 0.2})
        self.assertEqual(bad_p["error_code"], "UNKNOWN_PARAMETER")
        self.assertEqual(bad_p["field"], "thicknes")
        self.assertEqual(bad_p["did_you_mean"], "thickness")
        self.assertIn("allowed_fields", bad_p)
        action_catalog.validate_operation(bad_p["minimal_example"])

        # Invalid enum
        bad_e = agent_catalog_ux.format_self_healing_error("scene_checkpoint", "invalid enum", {"operation": "SAV"})
        self.assertEqual(bad_e["error_code"], "INVALID_ENUM")
        self.assertEqual(bad_e["field"], "operation")
        self.assertEqual(bad_e["did_you_mean"], "SAVE")
        self.assertIn("SAVE", bad_e["allowed"])

        # Missing required field
        miss = agent_catalog_ux.format_self_healing_error("action_catalog_search", "missing required", {})
        self.assertEqual(miss["error_code"], "MISSING_REQUIRED_FIELD")
        self.assertIn("query", miss["missing_fields"])

        # Out-of-range numeric
        oor = agent_catalog_ux.format_self_healing_error("action_catalog_search", "out of range", {"query": "extrude", "limit": 999})
        self.assertEqual(oor["error_code"], "OUT_OF_RANGE")
        self.assertEqual(oor["field"], "limit")
        self.assertEqual(oor["range"], [1, 25])

    def test_desktop_controller_attaches_recovery_hint_on_invalid_program(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        ctrl = Controller(folder.name)
        self.addCleanup(ctrl.close)
        ctrl.set_document(("instance", "scene.blend", "Scene"))
        ctrl.busy = True

        # 1. Unknown action kind inside angelo_scene_program
        answers = []
        ctrl.request_tool(
            "bad-kind",
            "angelo_scene_program",
            {"mode": "APPLY", "operations": [{"kind": "mesh_extrud", "target": SAMPLE_SCENE, "parameters": {}}]},
            answers.append,
        )
        (ans,) = answers
        self.assertEqual(ans["error_code"], "VALIDATION")
        self.assertIn("recovery_hint", ans)
        self.assertEqual(ans["recovery_hint"]["error_code"], "UNKNOWN_ACTION_KIND")
        self.assertEqual(ans["recovery_hint"]["did_you_mean"], "mesh_extrude")
        self.assertEqual(ans["recovery_hint"]["operation_index"], 0)
        action_catalog.validate_operation(ans["recovery_hint"]["minimal_example"])

        # 2. Invalid enum on operation[1]
        answers2 = []
        ctrl.request_tool(
            "bad-enum",
            "angelo_scene_program",
            {
                "mode": "APPLY",
                "write_set": [{"handle": SAMPLE_SCENE, "revision": SAMPLE_REV}],
                "operations": [
                    {"kind": "action_catalog_search", "target": SAMPLE_SCENE, "parameters": {"query": "extrude"}},
                    {"kind": "scene_checkpoint", "target": SAMPLE_SCENE, "parameters": {"operation": "BOGUS"}},
                ],
            },
            answers2.append,
        )
        (ans2,) = answers2
        self.assertEqual(ans2["error_code"], "VALIDATION")
        self.assertIn("recovery_hint", ans2)
        self.assertEqual(ans2["recovery_hint"]["error_code"], "INVALID_ENUM")
        self.assertEqual(ans2["recovery_hint"]["operation_index"], 1)
        self.assertEqual(ans2["recovery_hint"]["field"], "operation")
        self.assertIn("LIST", ans2["recovery_hint"]["allowed"])

    def test_plan_validation_and_claude_direct_attach_recovery_hint(self):
        op = {
            "tool": "angelo_scene_program",
            "arguments": {"mode": "APPLY", "operations": [{"kind": "scene_checkpoin", "target": SAMPLE_SCENE, "parameters": {}}]},
        }
        refused = plan_validation.refused_result(op, ValueError("operations[0]: unknown kind 'scene_checkpoin'"))
        self.assertIn("recovery_hint", refused)
        self.assertEqual(refused["recovery_hint"]["did_you_mean"], "scene_checkpoint")

        dummy_session = SimpleNamespace(context=None)
        rejected = claude_direct.DirectRequest._rejected(dummy_session, op, ["operations[0]: unknown kind 'scene_checkpoin'"])
        payload = json.loads(rejected["content"][0]["text"])
        self.assertIn("recovery_hint", payload)
        self.assertEqual(payload["recovery_hint"]["did_you_mean"], "scene_checkpoint")

    def test_mcp_unknown_tool_direct_result_and_hidden_tool_attach_recovery_hint(self):
        root = Path(tempfile.mkdtemp(prefix="v300-mcp-"))
        self.addCleanup(shutil.rmtree, root, True)
        server = external_mcp.Server("claude-code", root / "state", stdout=io.StringIO())

        # Calling an action kind directly as an MCP tool tells the agent to run it inside angelo_scene_program.
        res = server.call(1, {"name": "mesh_extrude", "arguments": {}})
        self.assertTrue(res["isError"])
        hint = res["structuredContent"]["recovery_hint"]
        self.assertEqual(hint["error_code"], "UNKNOWN_TOOL")
        self.assertEqual(hint["run_via"], "angelo_scene_program")
        self.assertEqual(hint["minimal_example"]["operations"][0]["kind"], "mesh_extrude")

        # Typo in MCP tool name suggests closest tool name.
        res_typo = server.call(2, {"name": "angelo_inspect_scen", "arguments": {}})
        self.assertTrue(res_typo["isError"])
        self.assertEqual(res_typo["structuredContent"]["recovery_hint"]["did_you_mean"], "angelo_inspect_scene")

        # _direct_result enriches invalid worker responses lacking recovery_hint.
        env = {"code": "invalid", "message": "operations[0]: unknown field 'thicknes'", "result": {"error_code": "VALIDATION"}}
        bad_args = {"mode": "APPLY", "operations": [{"kind": "mesh_inset", "target": SAMPLE_SCENE, "parameters": {"face_indices": [0], "thicknes": 0.1}}]}
        mcp_err = external_mcp_direct._direct_result(env, tool="angelo_scene_program", arguments=bad_args)
        self.assertTrue(mcp_err["isError"])
        self.assertEqual(mcp_err["structuredContent"]["recovery_hint"]["did_you_mean"], "thickness")

        # Hidden tool invalid mode carries recovery_hint.
        reg = AppRegistry(root / "state")
        if sys.platform != "win32":
            name = reg.connect("claude_code")
            srv2 = external_mcp.Server(name, root / "state", stdout=io.StringIO())
            bad_mode = srv2.hidden_tool("angelo_open_file", {"file": "/tmp/a.blend", "mode": "invalid_mode"})
            self.assertTrue(bad_mode["isError"])
            self.assertEqual(bad_mode["structuredContent"]["recovery_hint"]["allowed"], ["background", "hidden", "auto"])


class ReadOnlyInstantExecutionTests(unittest.TestCase):
    """Read-only catalog search & pure inspection execute without approval cards or staging; mutations stay gated."""

    def test_read_only_classifier_is_strictly_fail_closed(self):
        # Strictly read-only operations
        self.assertTrue(agent_catalog_ux.is_read_only_operation({"kind": "action_catalog_search", "parameters": {"query": "extrude"}}))
        self.assertTrue(agent_catalog_ux.is_read_only_operation({"kind": "scene_checkpoint", "parameters": {"operation": "LIST"}}))
        self.assertTrue(agent_catalog_ux.is_read_only_operation({"kind": "scene_checkpoint", "parameters": {"operation": "DIFF"}}))
        self.assertTrue(agent_catalog_ux.is_read_only_operation({"kind": "scene_verify_snapshot", "parameters": {}}))
        self.assertTrue(agent_catalog_ux.is_read_only_operation({"kind": "character_conform", "parameters": {"operation": "INSPECT"}}))
        self.assertTrue(agent_catalog_ux.is_read_only_operation({"kind": "rig_transfer", "parameters": {"operation": "INSPECT"}}))
        self.assertTrue(agent_catalog_ux.is_read_only_operation({"kind": "openpbr_material", "parameters": {"operation": "INSPECT"}}))
        self.assertTrue(agent_catalog_ux.is_read_only_operation({"kind": "usd_stage_edit", "parameters": {"operation": "INSPECT_STAGE"}}))
        self.assertTrue(agent_catalog_ux.is_read_only_operation({"kind": "engine_asset_link", "parameters": {"operation": "INSPECT_PARAMS"}}))
        self.assertTrue(agent_catalog_ux.is_read_only_operation({"kind": "garment_pattern_graph", "parameters": {"operation": "INSPECT"}}))
        self.assertTrue(agent_catalog_ux.is_read_only_operation({"kind": "foliage_studio", "parameters": {"operation": "LIST_LIBRARY"}}))

        # Mutations MUST return False (ZERO weakening of approval/staging!)
        for mut_op in (
            {"kind": "scene_checkpoint", "parameters": {"operation": "SAVE", "checkpoint_name": "cp1"}},
            {"kind": "scene_checkpoint", "parameters": {"operation": "RESTORE", "checkpoint_name": "cp1"}},
            {"kind": "scene_checkpoint", "parameters": {"operation": "DELETE", "checkpoint_name": "cp1"}},
            {"kind": "scene_verify_snapshot", "parameters": {"contact_sheet_path": "/tmp/sheet.png"}},
            {"kind": "create_primitive", "parameters": {"primitive": "CUBE"}},
            {"kind": "mesh_extrude", "parameters": {"face_indices": [0], "translation": [0, 0, 1]}},
            {"kind": "character_conform", "parameters": {"operation": "CONFORM"}},
            {"kind": "rig_transfer", "parameters": {"operation": "TRANSFER"}},
            {"kind": "garment_pattern_graph", "parameters": {"operation": "BUILD"}},
            {"kind": "usd_stage_edit", "parameters": {"operation": "CREATE_STAGE"}},
        ):
            self.assertFalse(agent_catalog_ux.is_read_only_operation(mut_op), f"Mutation must stay gated: {mut_op}")

        # Mixed read-only + mutation program MUST NOT be classified as read-only!
        mixed = {
            "mode": "APPLY",
            "operations": [
                {"kind": "action_catalog_search", "target": SAMPLE_SCENE, "parameters": {"query": "extrude"}},
                {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}},
            ],
        }
        self.assertFalse(agent_catalog_ux.is_read_only_program(mixed))
        self.assertFalse(agent_catalog_ux.is_pure_catalog_program(mixed))

    def test_desktop_controller_executes_catalog_search_instantly_without_approval_or_staging(self):
        for approval_mode in ("ASK", "READ_ONLY"):
            with self.subTest(approval_mode=approval_mode):
                folder = tempfile.TemporaryDirectory()
                self.addCleanup(folder.cleanup)
                ctrl = Controller(folder.name)
                self.addCleanup(ctrl.close)
                ctrl.set_document(("instance", "scene.blend", "Scene"))
                ctrl.state["options"] = {"approval": approval_mode}
                ctrl.busy = True
                events = []
                ctrl.on_event = lambda ev, payload: events.append((ev, payload))
                executor = SimpleNamespace(
                    precondition=lambda *_a, **_k: self.fail("Pure catalog search must not bind/precondition scene"),
                    execute=lambda *_a, **_k: self.fail("Pure catalog search must not hit Blender executor"),
                    supports_native_job=lambda *_a, **_k: True,
                )
                answers = []
                args = {
                    "mode": "APPLY",
                    "write_set": [{"handle": SAMPLE_SCENE, "revision": SAMPLE_REV}],
                    "operations": [{"kind": "action_catalog_search", "target": SAMPLE_SCENE, "parameters": {"query": "mesh_extrude", "limit": 3}}],
                }
                ctrl.request_tool("cat-1", "angelo_scene_program", args, answers.append)
                ctrl.pump_tools(executor, ctrl.document, budget=ToolDispatchBudget(seconds=60))
                self.assertEqual(len(answers), 1)
                ans = answers[0]
                self.assertTrue(ans["success"])
                self.assertTrue(ans["read_only"])
                self.assertFalse(ans["scene_changed"])
                self.assertEqual(ans["catalog"]["matches"][0]["kind"], "mesh_extrude")
                self.assertFalse(ctrl.pending)
                self.assertFalse(any(ev == "activity" and p.get("status") == "approval" for ev, p in events))

    def test_desktop_controller_still_gates_mutations_with_approval_and_read_only(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        ctrl = Controller(folder.name)
        self.addCleanup(ctrl.close)
        ctrl.set_document(("instance", "scene.blend", "Scene"))
        ctrl.state["options"] = {"approval": "ASK"}
        ctrl.busy = True
        precond_called = []
        executor = SimpleNamespace(
            precondition=lambda name, args: (precond_called.append(name), ("pre", name))[1],
            execute=lambda *_a, **_k: self.fail("Unapproved mutation must not execute in ASK mode"),
            supports_native_job=lambda name: name == "angelo_scene_program",
        )
        answers = []
        mut_args = {"mode": "APPLY", "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}]}
        ctrl.request_tool("mut-1", "angelo_scene_program", mut_args, answers.append)
        ctrl.pump_tools(executor, ctrl.document, budget=ToolDispatchBudget(seconds=60))
        self.assertEqual(answers, [], "Mutation in ASK mode must wait for human approval")
        self.assertEqual(precond_called, ["angelo_scene_program"])
        self.assertTrue(any(call.approval for call in ctrl.pending.values()))

        # In READ_ONLY mode, mutating scene_checkpoint SAVE is refused with READ_ONLY while LIST runs read-only.
        folder2 = tempfile.TemporaryDirectory()
        self.addCleanup(folder2.cleanup)
        ctrl_ro = Controller(folder2.name)
        self.addCleanup(ctrl_ro.close)
        ctrl_ro.set_document(("instance", "scene.blend", "Scene"))
        ctrl_ro.state["options"] = {"approval": "READ_ONLY"}
        ctrl_ro.busy = True
        ro_exec_calls = []
        ro_executor = SimpleNamespace(
            precondition=lambda *_a, **_k: self.fail("Read-only mode must neither precondition mutation nor stage LIST"),
            execute=lambda name, args: (ro_exec_calls.append(name), {"success": True, "read_only": True, "scene_changed": False})[1],
            supports_native_job=lambda name: name == "angelo_scene_program",
        )
        save_ans, list_ans = [], []
        ctrl_ro.request_tool(
            "cp-save",
            "angelo_scene_program",
            {"mode": "APPLY", "write_set": [{"handle": SAMPLE_SCENE, "revision": SAMPLE_REV}],
             "operations": [{"kind": "scene_checkpoint", "target": SAMPLE_SCENE, "parameters": {"operation": "SAVE", "checkpoint_name": "v1"}}]},
            save_ans.append,
        )
        ctrl_ro.request_tool(
            "cp-list",
            "angelo_scene_program",
            {"mode": "APPLY", "write_set": [{"handle": SAMPLE_SCENE, "revision": SAMPLE_REV}],
             "operations": [{"kind": "scene_checkpoint", "target": SAMPLE_SCENE, "parameters": {"operation": "LIST"}}]},
            list_ans.append,
        )
        ctrl_ro.pump_tools(ro_executor, ctrl_ro.document, budget=ToolDispatchBudget(seconds=60))
        ctrl_ro.pump_tools(ro_executor, ctrl_ro.document, budget=ToolDispatchBudget(seconds=60))
        self.assertEqual(save_ans[0]["error_code"], "READ_ONLY")
        self.assertTrue(list_ans[0]["success"])
        self.assertFalse(list_ans[0]["scene_changed"])
        self.assertEqual(ro_exec_calls, ["angelo_scene_program"])

    def test_mcp_instant_pure_python_catalog_search_without_running_blender(self):
        root = Path(tempfile.mkdtemp(prefix="v300-mcp-ro-"))
        self.addCleanup(shutil.rmtree, root, True)
        server = external_mcp.Server("claude-code", root / "state", stdout=io.StringIO())

        # 1. Direct first-class angelo_action_catalog_search MCP tool
        r1 = server.call(1, {"name": external_mcp_tools.CATALOG_TOOL_NAME, "arguments": {"query": "openpbr_material", "limit": 3}})
        self.assertFalse(r1["isError"])
        self.assertTrue(r1["structuredContent"]["ok"])
        self.assertEqual(r1["structuredContent"]["matches"][0]["kind"], "openpbr_material")
        self.assertIn("material_principled", r1["structuredContent"]["matches"][0]["instead_of"])

        # 2. angelo_scene_program with ONLY action_catalog_search runs instantaneously in pure Python
        r2 = server.call(2, {
            "name": "angelo_scene_program",
            "arguments": {
                "mode": "APPLY",
                "operations": [{"kind": "action_catalog_search", "target": SAMPLE_SCENE, "parameters": {"query": "scene_checkpoint", "limit": 2}}],
            },
        })
        self.assertFalse(r2["isError"])
        self.assertTrue(r2["structuredContent"]["read_only"])
        self.assertFalse(r2["structuredContent"]["scene_changed"])
        self.assertEqual(r2["structuredContent"]["catalog"]["matches"][0]["kind"], "scene_checkpoint")


class ExternalMcpContextEfficiencyTests(unittest.TestCase):
    """External MCP payload efficiency in both full (backwards-compatible) and deferred modes."""

    def test_full_mode_preserves_exact_tool_set_and_cuts_bloat(self):
        full = external_mcp_tools.app_tools("full")
        names = {t["name"] for t in full["tools"]}
        self.assertEqual(names, external_mcp_tools.ALL_NAMES)
        self.assertGreaterEqual(len(names), 80)
        encoded = json.dumps(full, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        # Baseline before optimization was 98,479 B for 80 tools; trimmed full mode stays well under baseline.
        self.assertLess(len(encoded), 94000)

    def test_deferred_mode_slashes_context_payload_and_keeps_catalog_search_first_class(self):
        deferred = external_mcp_tools.app_tools("deferred")
        names = {t["name"] for t in deferred["tools"]}
        self.assertIn(external_mcp_tools.CATALOG_TOOL_NAME, names)
        self.assertIn("angelo_agent_capabilities", names)
        self.assertIn("angelo_scene_program", names)
        encoded = json.dumps(deferred, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        # >80% reduction compared to 98,479 B baseline
        self.assertLess(len(encoded), 20000)
        # Instructions start with required opening and only reference declared deferred tools.
        self.assertTrue(deferred["instructions"].startswith("Angelo (Hyperbond Studio) is a 3D app"))
        self.assertIn("belong to the person in Angelo", deferred["instructions"])
        mentioned = set(re.findall(r"(?<![A-Za-z0-9])angelo_[a-z0-9_]*[a-z0-9]", deferred["instructions"]))
        self.assertTrue(mentioned <= names, f"Deferred instructions mention undeclared tools: {mentioned - names}")

        # ANGELO_MCP_MODE=deferred selects deferred mode cleanly via env var and Server.answer("tools/list").
        with mock.patch.dict(os.environ, {"ANGELO_MCP_MODE": "deferred"}):
            self.assertEqual(external_mcp_tools.mcp_mode(), "deferred")
            self.assertIn(external_mcp_tools.CATALOG_TOOL_NAME, {t["name"] for t in external_mcp_tools.app_tools()["tools"]})
            root = Path(tempfile.mkdtemp(prefix="v300-mcp-def-"))
            self.addCleanup(shutil.rmtree, root, True)
            srv = external_mcp.Server("claude-code", root / "state", stdout=io.StringIO())
            with mock.patch.object(srv, "connected", return_value=True):
                listed = srv.answer("tools/list", {})["tools"]
            self.assertIn(external_mcp_tools.CATALOG_TOOL_NAME, {t["name"] for t in listed})
            self.assertLess(len(listed), 30)

    def test_catalog_deduplication_compact_mode_and_payload_drop(self):
        root = Path(tempfile.mkdtemp(prefix="v300-mcp-compact-"))
        self.addCleanup(shutil.rmtree, root, True)
        srv = external_mcp.Server("claude-code", root / "state", stdout=io.StringIO())
        for query in ("cloth", "hair", "jewelry"):
            direct = srv.call(1, {"name": external_mcp_tools.CATALOG_TOOL_NAME, "arguments": {"query": query, "limit": 6}})
            prog = srv.call(2, {
                "name": "angelo_scene_program",
                "arguments": {
                    "mode": "APPLY",
                    "operations": [{"kind": "action_catalog_search", "target": SAMPLE_SCENE, "parameters": {"query": query, "limit": 6}}],
                },
            })
            self.assertFalse(direct["isError"])
            self.assertFalse(prog["isError"])
            d_bytes = len(json.dumps(direct, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            p_bytes = len(json.dumps(prog, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            # Down from 20-26 KB (direct) and 40-53 KB (program) to <4 KB!
            self.assertLess(d_bytes, 4000, f"Direct catalog payload too large for {query!r}: {d_bytes} B")
            self.assertLess(p_bytes, 4500, f"Program catalog payload too large for {query!r}: {p_bytes} B")
            self.assertTrue(direct["structuredContent"].get("compact"))
            self.assertLess(len(direct["content"][0]["text"]), 400)
            self.assertEqual(prog["structuredContent"]["catalog"]["details_in"], "operation_results[0].result")
            self.assertNotIn("parameters", prog["structuredContent"]["catalog"]["matches"][0])

        # Exact single lookup & include_schema=True still include full parameters & minimal_example.
        exact = agent_catalog_ux.search_action_catalog("garment_pattern_graph", limit=1)
        self.assertIn("parameters", exact["matches"][0])
        self.assertIn("minimal_example", exact["matches"][0])
        full = agent_catalog_ux.search_action_catalog("cloth", limit=3, include_schema=True)
        self.assertFalse(full.get("compact"))
        self.assertTrue(all("parameters" in m and "minimal_example" in m for m in full["matches"]))

    def test_catalog_cache_and_natural_language_product_discovery(self):
        first = agent_catalog_ux._collect_all_actions()
        second = agent_catalog_ux._collect_all_actions()
        self.assertIs(first, second, "_collect_all_actions must cache across repeated calls")

        product_queries = (
            ("Roblox", {"game_preflight_export", "game_lod_impostor", "game_collision_hulls"}),
            ("vrm", {"avatar_optimize_ops", "game_preflight_export", "anime_character_check", "shape_key_batch"}),
            ("vtuber", {"avatar_optimize_ops", "game_preflight_export", "anime_character_check", "shape_key_batch"}),
            ("vrma", {"game_preflight_export", "time_editor_clips", "rig_retarget"}),
            ("Pose Connector", {"motion_prompt_timeline", "time_editor_clips", "nla_push_down", "anim_motion_tools"}),
            ("Jewelry", {"jewelry_ring_build", "jewelry_gem_build", "jewelry_setting_build", "jewelry_preflight"}),
            ("ring", {"jewelry_ring_build", "jewelry_gem_build", "jewelry_setting_build"}),
            ("gemstone", {"jewelry_gem_build", "jewelry_setting_build"}),
            ("Foliage", {"foliage_studio", "foliage_generate", "frustum_scatter", "treegen_studio", "painterly_foliage_ops"}),
            ("plant", {"treegen_studio", "foliage_studio", "foliage_generate", "frustum_scatter"}),
            ("scatter", {"frustum_scatter", "foliage_studio", "foliage_generate"}),
            ("Animator Pack", {"anim_sliders", "anim_motion_tools", "anim_leg_antipop", "anim_space_switch", "anim_rig_picker_build"}),
            ("sliders", {"anim_sliders"}),
            ("animo", {"anim_sliders", "anim_motion_tools", "anim_space_switch"}),
            ("anti-pop", {"anim_leg_antipop"}),
            ("Pattern CAD", {"garment_pattern_graph", "garment_pattern_create", "garment_sew_drape"}),
            ("garment", {"garment_pattern_graph", "garment_pattern_create", "garment_sew_drape"}),
            ("sewing", {"garment_pattern_graph", "garment_pattern_create", "garment_sew_drape"}),
        )
        for query, expected_subset in product_queries:
            res = agent_catalog_ux.search_action_catalog(query, limit=6)
            found = {m["kind"] for m in res["matches"]}
            self.assertTrue(
                expected_subset & found,
                f"Product query {query!r} returned {found}, expected overlap with {expected_subset}",
            )
            self.assertIn(res["matches"][0]["kind"], expected_subset, f"Top match for {query!r} was {res['matches'][0]['kind']!r}")

    def test_pure_measure_diagnose_report_read_only_classification(self):
        for ro_op in (
            {"kind": "garment_pattern_tools", "parameters": {"operation": "MEASURE_EASE"}},
            {"kind": "garment_pattern_tools", "parameters": {"operation": "MEASURE_TAPE"}},
            {"kind": "garment_pattern_tools", "parameters": {"operation": "DIAGNOSE_CLOTH"}},
            {"kind": "jewelry_preflight", "parameters": {"operation": "PREFLIGHT_CHECK", "create_heatmap": False}},
            {"kind": "jewelry_preflight", "parameters": {"operation": "SPEC_REPORT"}},
            {"kind": "game_preflight_export", "parameters": {"operation": "PREFLIGHT_AUDIT"}},
            {"kind": "arch_sun_study", "parameters": {"operation": "ANNUAL_SOLSTICE_AUDIT"}},
        ):
            self.assertTrue(agent_catalog_ux.is_read_only_operation(ro_op), f"Expected read-only: {ro_op}")

        for gated_op in (
            {"kind": "garment_pattern_tools", "parameters": {"operation": "DIAGNOSE_CLOTH", "install_overlay": True}},
            {"kind": "jewelry_preflight", "parameters": {"operation": "PREFLIGHT_CHECK"}},
            {"kind": "jewelry_preflight", "parameters": {"operation": "PREFLIGHT_CHECK", "create_heatmap": True}},
            {"kind": "jewelry_preflight", "parameters": {"operation": "SPEC_REPORT", "output_dir": "/tmp/out"}},
            {"kind": "jewelry_preflight", "parameters": {"operation": "EXPORT_CASTING", "filepath": "/tmp/r.stl"}},
            {"kind": "game_preflight_export", "parameters": {"operation": "AUTO_FIX_AND_EXPORT"}},
            {"kind": "arch_sun_study", "parameters": {"operation": "SET_SOLAR_SKY"}},
        ):
            self.assertFalse(agent_catalog_ux.is_read_only_operation(gated_op), f"Expected gated: {gated_op}")

    def test_deferred_mcp_negotiation_and_external_setup_mode_flag(self):
        from angelo_agent import external_setup
        root = Path(tempfile.mkdtemp(prefix="v300-mcp-neg-"))
        self.addCleanup(shutil.rmtree, root, True)
        state = root / "state"

        # 1. Server negotiates deferred mode via initialize capabilities when not pinned by CLI.
        # MCP spec requires capabilities.experimental to be Record<string, Record<string, unknown>>.
        srv = external_mcp.Server("claude-code", state, stdout=io.StringIO())
        with mock.patch.object(srv, "connected", return_value=True):
            init = srv.answer("initialize", {
                "protocolVersion": "2025-06-18",
                "capabilities": {"experimental": {"angelo": {"mode": "deferred"}}},
            })
            exp = init["capabilities"]["experimental"]
            self.assertTrue(all(isinstance(v, dict) for v in exp.values()), exp)
            self.assertEqual(exp["angelo"]["mode"], "deferred")
            self.assertEqual(exp["angelo"]["supportedModes"], ["headless", "compact", "deferred", "full"])
            self.assertIn("deferred compact MCP mode", init["instructions"])
            tools = srv.answer("tools/list", {})["tools"]
            self.assertIn(external_mcp_tools.CATALOG_TOOL_NAME, {t["name"] for t in tools})
            self.assertLess(len(tools), 30)

        # 1b. Legacy client request shape (experimental.angeloMode) is still accepted for negotiation,
        # while the server response always obeys the strict MCP Record<string, object> shape.
        srv_legacy = external_mcp.Server("claude-code", state, stdout=io.StringIO())
        with mock.patch.object(srv_legacy, "connected", return_value=True):
            init_leg = srv_legacy.answer("initialize", {
                "protocolVersion": "2025-06-18",
                "capabilities": {"experimental": {"angeloMode": "deferred"}},
            })
            exp_leg = init_leg["capabilities"]["experimental"]
            self.assertTrue(all(isinstance(v, dict) for v in exp_leg.values()), exp_leg)
            self.assertEqual(exp_leg["angelo"]["mode"], "deferred")

        # 2. Pinned CLI mode='full' ignores client deferred negotiation.
        srv_full = external_mcp.Server("claude-code", state, stdout=io.StringIO(), mode="full")
        with mock.patch.object(srv_full, "connected", return_value=True):
            init_f = srv_full.answer("initialize", {
                "protocolVersion": "2025-06-18",
                "capabilities": {"experimental": {"angelo": {"mode": "deferred"}}},
            })
            exp_f = init_f["capabilities"]["experimental"]
            self.assertTrue(all(isinstance(v, dict) for v in exp_f.values()), exp_f)
            self.assertEqual(exp_f["angelo"]["mode"], "full")
            self.assertEqual({t["name"] for t in srv_full.answer("tools/list", {})["tools"]}, external_mcp_tools.ALL_NAMES)

        # 3. external_setup supports --mode deferred cleanly and elsewhere() recognizes it as this Angelo.
        py = "/Applications/Angelo.app/Contents/Resources/5.3/python/bin/python3.13"
        _cmd, args_def = external_setup.server_command("codex", py, state, mode="deferred")
        self.assertEqual(args_def[-2:], ["--mode", "deferred"])
        snip = external_setup.snippet("cursor", py, state, mode="deferred")
        self.assertIn("--mode", json.loads(snip)["mcpServers"]["angelo"]["args"])
        home = root / "home"
        external_setup.connect("cursor", py, state, mode="deferred", home=home, environ={}, platform="darwin")
        self.assertEqual(external_setup.elsewhere("cursor", py, state, home=home, environ={}, platform="darwin"), "")

    def test_studio_command_palette_surfaces_failures_instead_of_swallowing(self):
        import types
        from angelo_agent import studio_command_palette as pal

        def _make_fake_bpy(op_fn):
            bpy_mod = types.ModuleType("bpy")
            bpy_mod.types = SimpleNamespace(Operator=object)
            bpy_mod.props = SimpleNamespace(EnumProperty=lambda **_k: None)
            bpy_mod.ops = SimpleNamespace(angelo=SimpleNamespace(foliage_studio=op_fn))
            return bpy_mod

        # Cancelled operator returns invoked=False, cancelled=True, error set, and execute reports WARNING + CANCELLED.
        cancelled_op = SimpleNamespace(poll=lambda: True)
        class _CancelCallable:
            def poll(self): return True
            def __call__(self, *_a): return {"CANCELLED"}

        class _BoomCallable:
            def poll(self): return True
            def __call__(self, *_a): raise RuntimeError("shader boom")

        class _PollFalseCallable:
            def poll(self): return False
            def __call__(self, *_a): return {"FINISHED"}

        class _OkCallable:
            def poll(self): return True
            def __call__(self, *_a): return {"RUNNING_MODAL"}

        for label, fn, expect_invoked in (
            ("cancelled", _CancelCallable(), False),
            ("exception", _BoomCallable(), False),
            ("poll_false", _PollFalseCallable(), False),
            ("ok", _OkCallable(), True),
        ):
            with self.subTest(case=label), mock.patch.dict(sys.modules, {"bpy": _make_fake_bpy(fn)}):
                res = pal.open_studio_command("foliage_studio")
                self.assertEqual(res["invoked"], expect_invoked)
                if not expect_invoked:
                    self.assertTrue(res.get("error"), res)
                op_cls = pal._make_palette_operator()
                op = op_cls()
                op.command_id = "foliage_studio"
                reports = []
                op.report = lambda lvl, msg: reports.append((set(lvl), msg))
                ret = op.execute(None)
                if expect_invoked:
                    self.assertEqual(ret, {"FINISHED"})
                    self.assertEqual(reports, [])
                else:
                    self.assertEqual(ret, {"CANCELLED"})
                    self.assertTrue(reports and reports[0][0] == {"WARNING"})


if __name__ == "__main__":
    unittest.main()
