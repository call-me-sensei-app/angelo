# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for Angelo 4.0.0 Iteration 2 Coding-Agent Features (9 features + forensic fixes)."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from angelo_agent import (
    agent_bootstrap,
    coding_agent_dispatch,
    context_budget,
    external_direct_format,
    headless_fast_path,
    headless_mcp_contract,
    headless_parts,
    post_review,
    program_files,
    program_preflight,
    query_tool_spec,
    scene_assertions,
    scene_diff_checkpoints,
    view_diagnostics,
    view_spec,
)
import angelo_sdk


class TestCodingAgentFeaturesV400(unittest.TestCase):
    # 1. File-based .ang.json programs + $include + ${var} + program dump
    def test_program_files_include_and_vars(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            part = root / "bolt.ang.json"
            part.write_text(json.dumps({
                "operations": [
                    {
                        "kind": "create_primitive",
                        "target": None,
                        "parameters": {
                            "primitive": "CYLINDER",
                            "name": "Bolt_${id}",
                            "alias": "$bolt_${id}",
                            "location": ["${x}", 0.0, 0.0],
                        },
                    }
                ]
            }), encoding="utf-8")
            main = root / "scene.ang.json"
            main.write_text(json.dumps({
                "mode": "APPLY",
                "operations": [
                    {"$include": "bolt.ang.json", "vars": {"id": "1", "x": 1.5}},
                    {"$include": "bolt.ang.json", "vars": {"id": "2", "x": -1.5}},
                ],
            }), encoding="utf-8")

            loaded = program_files.expand_inline_includes(
                {"file": str(main)}, workspace_root=root,
            )
            self.assertEqual(len(loaded["operations"]), 2)
            self.assertEqual(loaded["operations"][0]["parameters"]["name"], "Bolt_1")
            self.assertEqual(loaded["operations"][0]["parameters"]["location"][0], 1.5)
            self.assertEqual(loaded["operations"][1]["parameters"]["alias"], "$bolt_2")

            # Cycle detection
            cyc_a = root / "a.ang.json"
            cyc_b = root / "b.ang.json"
            cyc_a.write_text(json.dumps([{"$include": "b.ang.json"}]), encoding="utf-8")
            cyc_b.write_text(json.dumps([{"$include": "a.ang.json"}]), encoding="utf-8")
            with self.assertRaises(ValueError):
                program_files.load_program_file(str(cyc_a), workspace_root=root)

            # Confinement escape blocked
            with self.assertRaises(ValueError):
                program_files.expand_inline_includes(
                    {"file": "../escape.ang.json"}, workspace_root=root,
                )

            # Program dump journal
            out_dump = root / "dumped.ang.json"
            receipt = program_files.dump_program_journal(
                [{"operations": loaded["operations"]}], out_dump,
            )
            self.assertTrue(receipt["ok"])
            self.assertEqual(receipt["operations"], 2)
            self.assertTrue(out_dump.is_file())

    # 2. Official zero-bpy typed Python Authoring SDK (angelo_sdk)
    def test_angelo_sdk_program_and_cad_csg(self):
        p = angelo_sdk.SceneProgram(on_error="SKIP", detail="delta")
        plate = p.primitive("CUBE", name="Plate", scale=(2.0, 2.0, 0.2))
        hole = p.primitive("CYLINDER", name="Hole", scale=(0.3, 0.3, 0.5))
        p.boolean(plate, hole, operation="DIFFERENCE")
        p.material_principled(plate, name="Steel", base_color=(0.7, 0.72, 0.75, 1.0), metallic=0.9, roughness=0.25)
        p.post(
            save=True,
            checkpoint="base_plate",
            assertions=[angelo_sdk.Assert.watertight(plate), angelo_sdk.Assert.grounded(plate)],
            export={"output": "plate.glb", "format": "GLB"},
        )
        prog_dict = p.to_dict()
        self.assertEqual(prog_dict["mode"], "APPLY")
        self.assertEqual(prog_dict["on_error"], "SKIP")
        self.assertEqual(len(prog_dict["operations"]), 5)
        self.assertEqual(len(prog_dict["post"]["assert"]), 2)

        # Static preflight on SDK-compiled program must pass cleanly
        pre = program_preflight.validate_program_static(prog_dict)
        self.assertTrue(pre["ok"], pre)

        # CSG expression tree
        flange = (
            angelo_sdk.CadSolid.cylinder(radius=2.0, height=0.5, segments=48)
            - angelo_sdk.CadSolid.cylinder(radius=0.6, height=1.0, segments=48)
        )
        asm = angelo_sdk.CadAssembly([("Flange", flange, angelo_sdk.CadMaterial("Steel", metallic=0.9))])
        spec = asm.to_spec()
        self.assertEqual(spec["parts"][0]["name"], "Flange")
        self.assertEqual(spec["parts"][0]["tree"]["op"], "difference")

    # 3. Delta receipts, max_bytes context budgets, $res_N LRU slicing, <= 2 KB error schema cap
    def test_context_budget_and_res_slicing(self):
        store = context_budget.SessionResultStore(max_entries=8)
        bulky = {
            "ok": True,
            "revision": "rev-42",
            "operation_results": [
                {"index": i, "kind": "create_primitive", "status": "ok", "created": [f"o{i}"], "blob": "x" * 600}
                for i in range(12)
            ],
            "objects": [{"handle": f"o{i}", "name": f"Obj_{i}"} for i in range(25)],
        }
        compact = context_budget.compact_program_receipt(bulky, detail="delta", max_bytes=1200, store=store)
        encoded = json.dumps(compact, separators=(",", ":")).encode("utf-8")
        self.assertLessEqual(len(encoded), 1400)
        self.assertIn("full_ref", compact)
        ref = compact["full_ref"]
        self.assertTrue(ref.startswith("$res_"))

        sl = store.slice_ref(ref, "objects[2:5]")
        self.assertTrue(sl["ok"])
        self.assertEqual(len(sl["value"]), 3)
        self.assertEqual(sl["value"][0]["name"], "Obj_2")

        # Forensic cap: error schemas <= 2048 B
        self.assertLessEqual(external_direct_format.MAX_ERROR_SCHEMA_BYTES, 2048)

    # 4. Declarative 3D assertions validation
    def test_declarative_assertions_validation(self):
        validated = scene_assertions.validate_assertions([
            {"kind": "watertight", "target": "$flange"},
            {"kind": "grounded", "tolerance_m": 0.002},
            {"kind": "tri_budget", "max_tris": 50000},
            {"kind": "all_materials_bound"},
        ])
        self.assertEqual(len(validated), 4)
        with self.assertRaises(ValueError):
            scene_assertions.validate_assertions([{"kind": "nonexistent_check"}])

    # 5. Agent-native view diagnostics (annotate + crop) + CAMERA normalization
    def test_view_diagnostics_and_camera_alias(self):
        self.assertEqual(view_diagnostics.validate_annotate(["handles", "AXES", "grid"]), ["handles", "axes", "grid"])
        self.assertEqual(view_diagnostics.validate_crop("b2"), {"grid": "B2"})
        self.assertEqual(view_diagnostics.grid_cell_to_region("B2"), [0.25, 0.25, 0.5, 0.5])

        # Spec normalizes "CAMERA" -> "SCENE_CAMERA" and accepts annotate + crop
        v = view_spec.validate_view("angelo_view", {
            "views": ["CAMERA", "ISO"],
            "shading": "LIT",
            "annotate": ["handles", "grid"],
            "crop": "B2",
        })
        self.assertEqual(v["views"][0], "SCENE_CAMERA")
        self.assertEqual(v["annotate"], ["handles", "grid"])
        self.assertEqual(v["crop"], {"grid": "B2"})

        # Round-trip real PNG bytes through apply_annotations_to_png (grid + crop)
        from angelo_agent import view_png
        raw_rgba = bytes([40, 80, 120, 255] * (64 * 64))
        src_png = view_png.encode_png(raw_rgba, 64, 64, bottom_up=False)
        out_png = view_diagnostics.apply_annotations_to_png(
            src_png, {"view_matrix": None, "projection_matrix": None}, ["grid"], crop={"grid": "B2"},
        )
        self.assertTrue(out_png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(out_png), 40)

    # 6. Zero-cost (<5 ms) static preflight (mode='VALIDATE')
    def test_static_preflight_catches_all_errors_with_patches(self):
        bad_prog = {
            "mode": "VALIDATE",
            "operations": [
                {"kind": "create_primitiv", "target": None, "parameters": {"primitive": "CUBE"}},
                {"kind": "transform", "target": "$missing_alias", "parameters": {"locaton": [1, 0, 0]}},
                {"kind": "transform", "target": "MyCube", "parameters": {"location": [0, 0, 1]}},
            ],
        }
        res = program_preflight.validate_program_static(
            bad_prog, scene_objects=[{"handle": "o1", "name": "MyCube"}],
        )
        self.assertFalse(res["ok"])
        self.assertGreaterEqual(res["error_count"], 3)
        paths = [e["path"] for e in res["errors"]]
        self.assertTrue(any("/operations/0" in p for p in paths))
        self.assertTrue(any("/operations/1" in p for p in paths))
        self.assertTrue(any("/operations/2" in p for p in paths))
        # Typo suggestion
        op0 = next(e for e in res["errors"] if e["path"].startswith("/operations/0"))
        self.assertEqual(op0.get("did_you_mean"), "create_primitive")
        # Name vs handle suggestion (JSON Patch RFC 6902)
        op2 = next(e for e in res["errors"] if e["path"].startswith("/operations/2"))
        self.assertEqual(op2.get("suggested_patch", {}).get("value"), "o1")
        # Fast (<50 ms even on cold CI; typically <2 ms)
        self.assertLess(res["elapsed_ms"], 100.0)

    # 7. Semantic scene diffs & named checkpoints
    def test_scene_diff_and_checkpoint_names(self):
        self.assertEqual(scene_diff_checkpoints.validate_checkpoint_name("before_weathering.v1"), "before_weathering.v1")
        with self.assertRaises(ValueError):
            scene_diff_checkpoints.validate_checkpoint_name("../bad name")
        snap_a = {
            "engine": "CYCLES",
            "objects": {
                "Base": {"type": "MESH", "loc": [0, 0, 0], "rot_deg": [0, 0, 0], "scale": [1, 1, 1], "verts": 8, "polys": 6, "materials": ["MatA"]},
                "Temp": {"type": "MESH", "loc": [1, 0, 0], "rot_deg": [0, 0, 0], "scale": [1, 1, 1], "verts": 8, "polys": 6, "materials": []},
            },
            "materials": {"MatA": {"name": "MatA", "Roughness": 0.5}},
        }
        snap_b = {
            "engine": "CYCLES",
            "objects": {
                "Base": {"type": "MESH", "loc": [0, 0, 1], "rot_deg": [0, 0, 0], "scale": [1, 1, 1], "verts": 24, "polys": 22, "materials": ["MatA"]},
                "Bolt": {"type": "MESH", "loc": [0, 0, 2], "rot_deg": [0, 0, 0], "scale": [1, 1, 1], "verts": 32, "polys": 30, "materials": []},
            },
            "materials": {"MatA": {"name": "MatA", "Roughness": 0.2}},
        }
        diff = scene_diff_checkpoints.diff_snapshots(snap_a, snap_b)
        self.assertEqual(diff["added"], ["Bolt"])
        self.assertEqual(diff["removed"], ["Temp"])
        self.assertEqual(len(diff["transformed"]), 1)
        self.assertEqual(len(diff["geometry_changed"]), 1)
        self.assertEqual(len(diff["materials_modified"]), 1)

    # 8. Headless parallel part manager (mock worker)
    def test_headless_parts_manager_lifecycle(self):
        class _FakeWorker:
            def __init__(self, blend_path, **_kw):
                self.path = Path(blend_path)
                self.revision = "r1"
                self._alive = False
                self.calls = []

            def start(self):
                self._alive = True
                self.path.write_bytes(b"FAKEBLEND")

            def alive(self):
                return self._alive

            def call(self, tool, arguments, **_kw):
                self.calls.append((tool, arguments))
                return "ok", "ok", {"ok": True, "tool": tool}

            def stop(self, **_kw):
                self._alive = False

        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "seed.blend"
            src.write_bytes(b"SEED")
            mgr = headless_parts.HeadlessPartManager(workspace_dir=td, worker_factory=lambda *a, **k: None)
            # Patch WorkerDirectClient inside headless_parts for pure unit test
            orig_cls = headless_parts.WorkerDirectClient
            headless_parts.WorkerDirectClient = _FakeWorker
            try:
                opened = mgr.open_part("courtyard", source_file=str(src))
                self.assertTrue(opened["ok"])
                pid = opened["part"]
                self.assertEqual(mgr.list_parts()["count"], 1)
                c, m, r = mgr.call_part(pid, "angelo_query", {"queries": [{"kind": "SUMMARY"}]})
                self.assertEqual(c, "ok")
                closed = mgr.close_part(pid)
                self.assertTrue(closed["ok"])
                self.assertEqual(mgr.list_parts()["count"], 0)
            finally:
                headless_parts.WorkerDirectClient = orig_cls
                mgr.close_all()

    # 9. Coding-agent bootstrap (init-agent) & live static schema generator (json-schema/typescript/pyi)
    def test_init_agent_and_schema_export(self):
        with tempfile.TemporaryDirectory() as td:
            res = agent_bootstrap.init_agent(target="all", directory=td, client="claude-code")
            self.assertTrue(res["ok"])
            self.assertTrue((Path(td) / ".mcp.json").is_file())
            self.assertTrue((Path(td) / ".claude" / "skills" / "angelo" / "SKILL.md").is_file())
            self.assertTrue((Path(td) / "AGENTS.angelo.md").is_file())
            self.assertTrue((Path(td) / ".agent" / "skills" / "angelo" / "SKILL.md").is_file())
            self.assertTrue((Path(td) / ".cursor" / "mcp.json").is_file())

            js = agent_bootstrap.export_schema(fmt="json-schema")
            js_obj = json.loads(js["schema"])
            self.assertGreater(js_obj["action_count"], 250)
            self.assertGreater(len(js_obj["actions"]), 250)
            ts = agent_bootstrap.export_schema(fmt="typescript")
            self.assertIn("export type AngeloOperation", ts["schema"])
            pyi = agent_bootstrap.export_schema(fmt="pyi")
            self.assertIn("ACTION_KINDS", pyi["schema"])

    # 10. Forensic Iteration-1 fixes: post.save=False, post.export path alias, verbose on OBJECT, MCP caps
    def test_forensic_fixes_and_mcp_budgets(self):
        # post.save: False is accepted as clean no-op
        self.assertEqual(post_review.validate_post({"save": False}), {})
        self.assertEqual(post_review.validate_post({"save": None}), {})

        # post.export accepts 'path' alias for 'output'
        clean, hp = headless_fast_path.extract_host_post_actions({
            "mode": "APPLY",
            "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}],
            "post": {"export": {"path": "out.glb", "format": "GLB"}, "checkpoint": "v1"},
        })
        self.assertEqual(hp["export"][0]["output"], "out.glb")
        self.assertEqual(hp["checkpoint"], "v1")

        # verbose allowed on OBJECT query + new query kinds present
        q = query_tool_spec.validate_query("angelo_query", {
            "queries": [
                {"kind": "OBJECT", "target": "scn:" + "a" * 32 + ":1", "verbose": True},
                {"kind": "SLICE", "ref": "$res_1", "path": "objects[0]"},
                {"kind": "SCENE_DIFF", "against": "v1"},
            ]
        })
        self.assertEqual(len(q["queries"]), 3)

        # Headless MCP wire budgets strictly respected
        manifest = headless_mcp_contract.build_headless_manifest_standalone()
        self.assertEqual(len(manifest["tools"]), 12)
        self.assertLessEqual(
            len(json.dumps(manifest["tools"], separators=(",", ":")).encode("utf-8")),
            headless_mcp_contract.MAX_HEADLESS_CATALOG_BYTES,
        )
        self.assertLessEqual(
            len(manifest["instructions"].encode("utf-8")),
            headless_mcp_contract.MAX_HEADLESS_INSTRUCTIONS_BYTES,
        )


if __name__ == "__main__":
    unittest.main()
