# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for Iteration 3: Studio Profiles, GLB Readback Stats, 6 Suite 1/2 Fixes, & Codex Persistent Mode."""

import suite_isolation  # noqa: F401  First: isolate from host provider logins.

import io
import json
import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[3]
ADDONS_CORE = REPO_ROOT / "scripts" / "addons_core"
SCRIPTS_ANGELO = REPO_ROOT / "scripts" / "angelo"
for p in (str(ADDONS_CORE), str(SCRIPTS_ANGELO)):
    if p not in sys.path:
        sys.path.insert(0, p)

from angelo_agent import (  # noqa: E402
    chat_popovers,
    chat_settings,
    coding_agent_dispatch,
    context_budget,
    external_mcp,
    external_mcp_tools,
    headless_fast_path,
    headless_mcp_contract,
    headless_session_batch,
    identifiers,
    query_tool_ops,
    query_tool_spec,
    scene_dependency_revisions,
    studio_profiles,
    turn_activity,
    v330_live_gn_registry as gn_reg,
    v330_tools_registry,
    worker_export,
)
from angelo_agent.external_clients import AppRegistry  # noqa: E402
import angelo_server_mcp  # noqa: E402


def _make_minimal_glb(path: Path):
    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "TestCube"}],
        "materials": [{"name": "QA_Mat"}],
        "meshes": [{"name": "TestCube", "primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
        "accessors": [
            {"componentType": 5126, "count": 24, "type": "VEC3", "min": [-2.0, -0.5, -1.5], "max": [2.0, 0.5, 1.5]},
            {"componentType": 5123, "count": 36, "type": "SCALAR"},
        ],
    }
    raw_json = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    pad = (4 - (len(raw_json) % 4)) % 4
    raw_json += b" " * pad
    total_len = 12 + 8 + len(raw_json)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    chunk = struct.pack("<II", len(raw_json), 0x4E4F534A)
    path.write_bytes(header + chunk + raw_json)


class TestStudioProfilesAndWireBudgets(unittest.TestCase):
    def test_wire_budgets_parity_and_studio_profile_cards(self):
        h = external_mcp_tools.app_tools("headless")
        hs = headless_mcp_contract.build_headless_manifest_standalone()
        self.assertEqual(h, hs, "Standalone headless manifest must match app_tools('headless') byte-for-byte")
        hb = len(json.dumps(h, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        ib = len(h["instructions"].encode("utf-8"))
        self.assertLessEqual(hb, headless_mcp_contract.MAX_HEADLESS_CATALOG_BYTES)
        self.assertLessEqual(ib, headless_mcp_contract.MAX_HEADLESS_INSTRUCTIONS_BYTES)
        c = external_mcp_tools.app_tools("compact")
        cb = len(json.dumps(c["tools"], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(cb, 20480)

        # Core card stays lean for one-shot users and names all 9 studio profiles.
        core = headless_mcp_contract.build_core_signature_card()
        for prof in studio_profiles.PROFILE_ORDER:
            self.assertIn(prof, core)
        self.assertIn("segments", core)
        self.assertIn("post:{measure:", core)

        # Single-call studio profile catalog lookup & alias resolution.
        res = v330_tools_registry.execute_catalog_search(
            v330_tools_registry.validate_v330_tool("angelo_action_catalog_search", {"studios": ["anime", "env"]})
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["scope"], "PROFILE")
        self.assertEqual(res["profiles"], ["anime", "environment"])
        self.assertIn("anime_character_base", res["signatures"])
        self.assertIn("treegen_studio", res["signatures"])
        self.assertIn("weathering_ops", res["signatures"])
        # Unknown studio profile rejected cleanly.
        with self.assertRaises(ValueError):
            studio_profiles.extract_requested_profiles({"studios": ["not_a_real_pack"]})

    def test_open_file_and_server_unified_attach_studio_signatures(self):
        payload = {"ok": True}
        studio_profiles.attach_open_file_signatures(payload, {"studios": ["cad"]})
        self.assertIn("action_signatures", payload)
        self.assertEqual(payload["active_studios"], ["cad"])
        self.assertIn("mesh_boolean", payload["studio_signatures"])

        # Default one-shot omits studio_signatures (zero bloat).
        lean = {"ok": True}
        studio_profiles.attach_open_file_signatures(lean, {})
        self.assertIn("action_signatures", lean)
        self.assertNotIn("studio_signatures", lean)

        # Unified server MCP advertises studios/profile on angelo_open_file and angelo_action_catalog_search.
        ul = angelo_server_mcp.dispatch_rpc(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, "http://127.0.0.1:8420", mode="unified",
        )
        by_name = {t["name"]: t["inputSchema"] for t in ul["result"]["tools"]}
        self.assertIn("studios", by_name["angelo_open_file"]["properties"])
        self.assertIn("studios", by_name["angelo_action_catalog_search"]["properties"])


class TestGlbReadbackAndSixSuiteFixes(unittest.TestCase):
    def test_glb_readback_extracts_vertices_triangles_bounds_and_materials(self):
        with tempfile.TemporaryDirectory() as td:
            glb = Path(td) / "cube.glb"
            _make_minimal_glb(glb)
            mode, verdict, ok, rb = worker_export._verify_raw_export(glb, "GLB")
            self.assertEqual((mode, verdict, ok), ("structural", "clean", True))
            self.assertEqual(rb["vertices"], 24)
            self.assertEqual(rb["triangles"], 12)
            self.assertEqual(rb["dimensions"], [4.0, 1.0, 3.0])
            self.assertEqual(rb["material_names"], ["QA_Mat"])

    def test_bug1_weathering_gn_fingerprint_invariant_to_object_rename_and_still_catches_tamper(self):
        class _Sock:
            def __init__(self, name, stype, dv=None):
                self.name, self.identifier, self.type, self.default_value, self.enabled = name, name, stype, dv, True
                self.is_linked, self.links = False, []

        class _Node:
            def __init__(self, kind, inputs=()):
                self.bl_idname, self.name, self.inputs, self.outputs = kind, kind, list(inputs), []
                self.mute = False

        class _Tree(dict):
            def __init__(self, nodes):
                super().__init__(angelo_weathering_masks_v1=True)
                self.nodes, self.links = list(nodes), []
                self.interface = SimpleNamespace(items_tree=[])
                self.library, self.animation_data, self.is_tool, self.node_tool_idname = None, None, False, ""

        obj_staged = SimpleNamespace(name="Courtyard_Floor.001")
        obj_live = SimpleNamespace(name="Courtyard_Floor")
        oi = _Node("GeometryNodeObjectInfo", inputs=[_Sock("Object", "OBJECT", obj_staged)])
        tree = _Tree([oi])
        gn_reg.stamp_verified_tree(tree, source_kind="weathering_studio")
        # Staged -> live rename and deleted contact object (None) both remain verified!
        oi.inputs[0].default_value = obj_live
        self.assertTrue(gn_reg.verify_tree_manifest(tree)[0])
        oi.inputs[0].default_value = None
        self.assertTrue(gn_reg.verify_tree_manifest(tree)[0])
        # Real tampering (adding a node) STILL fails closed!
        tree.nodes.append(_Node("GeometryNodeSubdivideMesh"))
        ok, _, reason = gn_reg.verify_tree_manifest(tree)
        self.assertFalse(ok)
        self.assertEqual(reason, "fingerprint_mismatch")

    def test_bug2_rigged_garment_chain_and_benign_modifiers_admitted(self):
        rig = SimpleNamespace(session_uid=10, type="ARMATURE", parent=None, modifiers=[], constraints=[])
        body = SimpleNamespace(
            session_uid=11, type="MESH", parent=rig, constraints=[], rigid_body=None, rigid_body_constraint=None,
            modifiers=[
                SimpleNamespace(type="ARMATURE", object=rig),
                SimpleNamespace(type="SUBSURF"),
                SimpleNamespace(type="MASK"),
                SimpleNamespace(type="MIRROR", mirror_object=None),
            ],
        )
        garment = SimpleNamespace(
            session_uid=12, type="MESH", parent=body, constraints=[], rigid_body=None, rigid_body_constraint=None,
            modifiers=[SimpleNamespace(type="SOLIDIFY"), SimpleNamespace(type="ARMATURE", object=rig)],
        )
        scene_ids = {10, 11, 12}
        res = scene_dependency_revisions._rigged_body_armatures(garment, scene_ids)
        self.assertIsNotNone(res)
        extra_deps, body_ids = res
        self.assertIn(body, extra_deps)
        self.assertIn(rig, extra_deps)
        self.assertIn(11, body_ids)

        # Unsafe modifier (e.g. BOOLEAN) still rejected!
        unsafe = SimpleNamespace(
            session_uid=13, type="MESH", parent=body, constraints=[], rigid_body=None, rigid_body_constraint=None,
            modifiers=[SimpleNamespace(type="BOOLEAN")],
        )
        self.assertIsNone(scene_dependency_revisions._rigged_body_armatures(unsafe, scene_ids))

    def test_bug3_explicit_catalog_search_uses_8kb_budget(self):
        root = Path(tempfile.mkdtemp(prefix="v400-cat8k-")).resolve()
        self.addCleanup(shutil.rmtree, root, True)
        client = AppRegistry(root).connect("claude_code")
        srv = external_mcp.Server(client, root, stdout=io.StringIO(), mode="headless")
        res = srv._catalog_search_call({"kinds": ["create_primitive", "mesh_boolean", "modifier_add"], "include_schema": True})
        self.assertFalse(res["isError"])
        sc = res["structuredContent"]
        self.assertEqual(len(sc["matches"]), 3)
        self.assertEqual(context_budget.EXPLICIT_CATALOG_MAX_BYTES, 8192)

    def test_bug4_object_delete_then_recreate_same_alias_in_one_program(self):
        lh = "scn:" + "a" * 32 + ":42"
        table = identifiers.IdentifierTable()
        short = table.short_handle(lh)
        session_aliases = {"$tunic": lh}
        # Delete $tunic then recreate alias="tunic" in the same program -> allowed!
        prog = {
            "mode": "APPLY",
            "operations": [
                {"kind": "object_delete", "target": "$tunic", "parameters": {}},
                {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "tunic"}},
                {"kind": "transform", "target": "$tunic", "parameters": {"location": [0, 0, 1]}},
            ],
        }
        out = headless_session_batch.prepare_session_aliases("angelo_scene_program", prog, session_aliases, table)
        self.assertEqual(out["operations"][0]["target"], lh)
        # Op 2 MUST stay "$tunic" (referring to the newly created object, NOT the deleted handle!).
        self.assertEqual(out["operations"][2]["target"], "$tunic")
        # Same works when deleting by short handle o<n> instead of $alias!
        prog_short = {
            "mode": "APPLY",
            "operations": [
                {"kind": "object_delete", "target": short, "parameters": {}},
                {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "tunic"}},
            ],
        }
        out2 = headless_session_batch.prepare_session_aliases("angelo_scene_program", prog_short, session_aliases, table)
        self.assertEqual(out2["operations"][0]["target"], lh)
        # With ANGELO_P1_ZERO_LIFECYCLE=0 (legacy strict mode), cross-call reuse without delete raises AliasCollisionError.
        with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "0"}):
            with self.assertRaises(headless_session_batch.AliasCollisionError):
                headless_session_batch.prepare_session_aliases(
                    "angelo_scene_program",
                    {"mode": "APPLY", "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "tunic"}}]},
                    session_aliases, table,
                )
        # With ANGELO_P1_ZERO_LIFECYCLE=1 (default), cross-call rebind shadows cleanly while intra-program duplicates still fail.
        with mock.patch.dict(os.environ, {"ANGELO_P1_ZERO_LIFECYCLE": "1"}):
            out3 = headless_session_batch.prepare_session_aliases(
                "angelo_scene_program",
                {"mode": "APPLY", "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "tunic"}}]},
                session_aliases, table,
            )
            self.assertEqual(len(out3["operations"]), 1)
            with self.assertRaises(headless_session_batch.AliasCollisionError):
                headless_session_batch.prepare_session_aliases(
                    "angelo_scene_program",
                    {"mode": "APPLY", "operations": [
                        {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "dup"}},
                        {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "dup"}},
                    ]},
                    session_aliases, table,
                )

    def test_bug5_search_query_accepts_and_projects_fields(self):
        validated = query_tool_spec.validate_query(
            "angelo_query", {"queries": [{"kind": "SEARCH", "pattern": "Tree_*", "fields": ["name", "type"]}]},
        )
        self.assertEqual(validated["queries"][0]["fields"], ["name", "type"])
        fake_rows = [{"object": "scn:" + "0" * 32 + ":5", "name": "Tree_Oak", "type": "MESH", "extra_blob": "ignored"}]
        with mock.patch.object(query_tool_ops, "_paged_search", return_value=({"ok": True}, fake_rows, False, 1, 1)):
            res = query_tool_ops._exec_search(None, validated["queries"][0], {})
        self.assertEqual(res["objects"], [{"object": "scn:" + "0" * 32 + ":5", "name": "Tree_Oak", "type": "MESH"}])

    def test_bug6_mixed_slice_batch_concise_settings_and_readiness_gpu(self):
        store = context_budget.SessionResultStore()
        ref = store.stash({"items": ["a", "b", "c"]}, tag="test")
        fake_session = SimpleNamespace(
            _result_store=store,
            target=Path("/tmp/scene.blend"),
            state_directory=None,
            environ={},
            client=SimpleNamespace(
                call=lambda tool, args, deliver_out=None: ("ok", "ok", {
                    "ok": True, "results": [{"id": "q1", "kind": "SYSTEM_READINESS", "ok": True, "data": {"ready": True}}],
                }),
            ),
        )
        code, _msg, res, _post = coding_agent_dispatch.dispatch_background_call(
            fake_session, "angelo_query",
            {"queries": [{"kind": "SLICE", "ref": ref, "path": "items"}, {"kind": "SYSTEM_READINESS"}]},
        )
        self.assertEqual(code, "ok")
        self.assertEqual(len(res["results"]), 2)
        self.assertEqual(res["results"][0]["kind"], "SLICE")
        self.assertEqual(res["results"][0]["data"]["value"], ["a", "b", "c"])
        self.assertEqual(res["results"][1]["kind"], "SYSTEM_READINESS")

        # Concise readiness includes recommended Cycles device & GPU backend.
        snap = headless_fast_path.compact_readiness_snapshot({
            "domains": ["render_backends"],
            "render_backends": {
                "platform": "linux",
                "backends": {"optix": {"kernel_ready": True}, "cuda": {"kernel_ready": True}},
                "unreal_render": {"ready": False},
                "scene_render_device": {"engine": "CYCLES", "device": "GPU"},
            },
        })
        self.assertEqual(snap["render_backends"]["recommended_cycles_device"], "GPU")
        self.assertEqual(snap["render_backends"]["recommended_gpu_backend"], "OPTIX")


class TestCodexPersistentModeForAstra63(unittest.TestCase):
    def test_persistent_effort_supported_for_codex_isolated_from_claude_and_defaults(self):
        self.assertIn("persistent", chat_settings.EFFORTS)
        self.assertNotIn("persistent", chat_settings.CLAUDE_EFFORTS)
        self.assertEqual(chat_popovers.EFFORT_NAMES["persistent"], "Persistent")
        self.assertTrue(chat_settings.is_persistent_effort("persistent"))
        self.assertFalse(chat_settings.is_persistent_effort("high"))

        # normalize_models preserves "persistent" advertised by Codex for GPT Astra 6.3.
        models = chat_settings.normalize_models([{
            "model": "gpt-6.3-astra",
            "displayName": "GPT-6.3-Astra",
            "isDefault": True,
            "supportedReasoningEfforts": [
                {"reasoningEffort": e} for e in ("low", "medium", "high", "xhigh", "persistent")
            ],
            "inputModalities": ["text", "image"],
        }], provider="codex")
        self.assertEqual(models[0]["efforts"], ["low", "medium", "high", "xhigh", "persistent"])

        # Default and adaptive effort NEVER auto-select persistent when standard levels exist.
        self.assertEqual(chat_settings.default_effort(models[0]["efforts"], "gpt-6.3-astra"), "high")
        self.assertEqual(chat_settings.default_effort(("low", "medium", "persistent"), "m"), "medium")
        self.assertEqual(chat_settings.adaptive_effort("complex", models[0]), "high")
        self.assertEqual(chat_settings.adaptive_effort("complex", {"id": "m", "efforts": ["medium", "persistent"]}), "medium")

        # Explicit user pin of "persistent" passes directly into Codex turn/start options, and stays out of adaptive override.
        ctx = SimpleNamespace(
            state={"provider": "codex_subscription", "options": chat_settings.stored_options({"model": "gpt-6.3-astra", "effort": "persistent"})},
            settings={},
            models=models,
        )
        self.assertFalse(chat_settings.adaptive_enabled(ctx))
        turn_opts = chat_settings.codex_turn_options(ctx)
        self.assertEqual(turn_opts["effort"], "persistent")
        self.assertEqual(chat_settings.request_effort(ctx, ctx.state["options"], "codex"), "persistent")
        # Claude runtime rejects "persistent" and falls back cleanly to "high".
        self.assertEqual(chat_settings.request_effort(ctx, ctx.state["options"], "claude"), "high")

        # Extended 4-hour stretch timeout for persistent mode while normal turns stay at 1800s.
        self.assertEqual(turn_activity.STRETCH_SECONDS, 1800)
        self.assertGreaterEqual(turn_activity.PERSISTENT_STRETCH_SECONDS, 14400)
        clock = [0.0]
        act = turn_activity.TurnActivity(clock=lambda: clock[0])
        clock[0] = 3600.0
        act.touch()  # Live streaming event (not silent), but 1 hour into stretch.
        self.assertEqual(act.overdue(), turn_activity.LONG)
        self.assertIsNone(act.overdue(stretch=turn_activity.PERSISTENT_STRETCH_SECONDS))


class TestIteration4PerfAndProtocolFixes(unittest.TestCase):
    def test_mesh_from_data_fast_validation_matches_schema_on_valid_and_invalid_inputs(self):
        from angelo_agent import action_catalog, external_cli_protocol, mesh_from_data_spec, program_spec
        self.assertEqual(external_cli_protocol.MAX_REQUEST_BYTES, 8 * 1024 * 1024)
        valid_nested = {"kind": "mesh_from_data", "target": None, "parameters": {
            "name": "Quad", "verts": [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], "faces": [[0, 1, 2, 3]],
        }}
        valid_flat = {"kind": "mesh_from_data", "target": None, "parameters": {
            "name": "Tri", "verts": [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0], "faces_tris": [0, 1, 2],
        }}
        prog = program_spec.validate_program({"mode": "APPLY", "operations": [valid_nested, valid_flat]})
        self.assertEqual(len(prog["operations"]), 2)
        # Differential checks: malformed verts/faces/bools/NaN/unknown keys must still raise ValueError!
        bad_cases = [
            {"name": "B1", "verts": []},
            {"name": "B2", "verts": [[True, 0, 0], [1, 0, 0], [0, 1, 0]]},
            {"name": "B3", "verts": [[float("nan"), 0, 0], [1, 0, 0], [0, 1, 0]]},
            {"name": "B4", "verts": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "faces": [[0, 1, True]]},
            {"name": "B5", "verts": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "faces": [[0, 1]]},
            {"name": "B6", "verts": [[0, 0, 0], [1, 0, 0], [0, 1, 0]], "unknown_param": 1},
        ]
        for params in bad_cases:
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {params}"):
                action_catalog.validate_operation({"kind": "mesh_from_data", "target": None, "parameters": params})
        self.assertGreaterEqual(mesh_from_data_spec._NORM_CACHE_MAX, 64)

    def test_headless_inferred_stale_setting_refreshes_while_explicit_cas_stays_strict(self):
        from angelo_agent import headless_worker_helpers, identifiers
        table = identifiers.IdentifierTable()
        scn_h = "scn:" + "a" * 32 + ":1"
        table.scene_handle = scn_h
        table.observe({"objects": [{"handle": scn_h, "object_revision": "old_rev"}]})

        class _FakeWorker:
            def request(self, op, timeout, **kw):
                return {"result": {"ok": True, "observed_scene_settings": {"handle": scn_h, "revision": "new_rev"}}}

        client = SimpleNamespace(table=table, worker=_FakeWorker(), session_id="s1")
        err = {"error_code": "STALE_SETTING", "error": "The scene settings changed"}
        # Explicit caller write_set on scene_handle -> strict CAS refuses auto-refresh!
        prog_explicit = {"write_set": [{"handle": scn_h, "revision": "old_rev"}]}
        self.assertFalse(headless_worker_helpers.retry_precondition_if_hydrated(
            client, "angelo_scene_program", err, explicit_args={"write_set": [{"handle": scn_h, "revision": "old_rev"}]},
            program_args=prog_explicit,
        ))
        self.assertEqual(prog_explicit["write_set"][0]["revision"], "old_rev")
        # Auto-inferred (no explicit write_set) -> seamlessly refreshes revision to new_rev!
        prog_inferred = {"write_set": [{"handle": scn_h, "revision": "old_rev"}]}
        self.assertTrue(headless_worker_helpers.retry_precondition_if_hydrated(
            client, "angelo_scene_program", err, explicit_args={"operations": []}, program_args=prog_inferred,
        ))
        self.assertEqual(prog_inferred["write_set"][0]["revision"], "new_rev")

    def test_mcp_catalog_dual_format_legacy_2024_and_modern_2025(self):
        import io, json, tempfile
        from pathlib import Path
        from angelo_agent import external_mcp
        with tempfile.TemporaryDirectory() as td:
            srv = external_mcp.Server("claude-code", Path(td), stdout=io.StringIO(), mode="headless")
            # Legacy 2024-11-05 client receives full JSON in content[0].text!
            srv._protocol_version = "2024-11-05"
            r_old = srv._catalog_search_call({"kinds": ["treegen_studio"]})
            self.assertFalse(r_old["isError"])
            parsed = json.loads(r_old["content"][0]["text"])
            self.assertEqual(parsed["matches"][0]["kind"], "treegen_studio")
            # Modern 2025-06-18 client keeps compact text summary + structuredContent!
            srv._protocol_version = "2025-06-18"
            r_new = srv._catalog_search_call({"kinds": ["treegen_studio"]})
            self.assertLess(len(r_new["content"][0]["text"]), 400)
            self.assertEqual(r_new["structuredContent"]["matches"][0]["kind"], "treegen_studio")

    def test_studio_and_core_capability_card_examples_validate_against_program_spec(self):
        from angelo_agent import program_spec
        scn_h = "scn:" + "b" * 32 + ":1"
        examples = [
            {"kind": "world_configure", "target": scn_h, "parameters": {
                "sky": {"type": "MULTIPLE_SCATTERING", "sun_elevation": 0.25, "sun_rotation": 0.8, "sun_disc": True, "aerosol_density": 1.5},
                "strength": 1.0,
            }},
            {"kind": "treegen_studio", "target": scn_h, "parameters": {
                "operation": "GROW_PLANT", "species": "Japanese Maple", "kind": "tree", "height": 4.5, "seed": 1, "detail": "BALANCED",
            }},
            {"kind": "anime_character_base", "target": None, "parameters": {
                "style": "SHONEN", "body_type": "FEMALE", "height_m": 1.65, "pose": "A_POSE", "alias": "hero",
            }},
            {"kind": "property_set", "target": scn_h, "parameters": {
                "values": {"render.engine": "CYCLES", "cycles.device": "GPU", "cycles.use_denoising": True},
            }},
        ]
        validated = program_spec.validate_program({
            "mode": "APPLY",
            "write_set": [{"handle": scn_h, "revision": "r1"}],
            "operations": examples,
        })
        self.assertEqual(len(validated["operations"]), len(examples))


if __name__ == "__main__":
    unittest.main()
