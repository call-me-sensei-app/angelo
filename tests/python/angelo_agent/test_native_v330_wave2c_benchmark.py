# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wave 2C-3 host tests: 10-task benchmark suite, Astra 6.3 anti-gaming scorer, checker independence & wire ablation."""

import suite_isolation  # noqa: F401

import ast
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
for _p in (str(HERE), str(ADDON_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import v330_benchmark_checkers as checkers  # noqa: E402
import v330_benchmark_tasks as tasks  # noqa: E402

EXPECTED_TASK_IDS = (
    "T01_procedural_architectural_stairs",
    "T02_hardsurface_chassis_selector_chain",
    "T03_revolved_profile_and_array_bolts",
    "T04_scene_assemble_sync_and_raw_edit",
    "T05_rig_skin_and_safe_driver",
    "T06_shader_gn_compositor_lighting",
    "T07_uv_audit_and_texture_bake",
    "T08_temporal_collision_clearance",
    "T09_remesh_shapekey_and_modifiers",
    "T10_asset_export_import_roundtrip",
)


class BenchmarkHygieneAndIndependenceTests(unittest.TestCase):
    """Line caps, SPDX headers, NO_NUMPY_OK, and strict checker independence from angelo_agent."""

    def test_line_caps_and_spdx_headers(self):
        caps = {
            HERE / "v330_benchmark_tasks.py": 440,
            HERE / "v330_benchmark_checkers.py": 500,
            HERE / "test_native_v330_wave2c_benchmark.py": 500,
        }
        for path, cap in caps.items():
            lines = path.read_text(encoding="utf-8").splitlines()
            with self.subTest(file=path.name):
                self.assertLessEqual(len(lines), cap, f"{path.name} has {len(lines)} lines (cap {cap})")
                self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", lines[0])
                self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", lines[1])

    def test_benchmark_tasks_is_strictly_no_numpy_ok(self):
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(HERE)!r})\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "import v330_benchmark_tasks as bt\n"
            "assert bt.validate_task_suite()\n"
            "snap = bt.measure_current_wire_ablation()\n"
            "assert snap['prompt_drift']['compliant'] is True\n"
            "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"NO_NUMPY_OK failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_checkers_never_import_angelo_agent_internals(self):
        src = (HERE / "v330_benchmark_checkers.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        forbidden_roots = {
            "angelo_agent", "measure_tool_ops", "measure_tool_v2_ops",
            "query_tool_ops", "scene_validation", "driver_rules", "v330_live_gn_registry",
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    self.assertNotIn(root, forbidden_roots, f"Forbidden import {alias.name} in checkers")
            elif isinstance(node, ast.ImportFrom):
                mod = (node.module or "").split(".")[0]
                self.assertNotIn(mod, forbidden_roots, f"Forbidden from-import {node.module} in checkers")
                for alias in node.names:
                    self.assertNotIn(alias.name, forbidden_roots, f"Forbidden imported symbol {alias.name}")


class BenchmarkTasksCatalogTests(unittest.TestCase):
    """Validate all 10 canonical tasks, milestone weight normalization, and checker parity."""

    def test_ten_canonical_tasks_present_and_normalized(self):
        self.assertTrue(tasks.validate_task_suite())
        self.assertEqual(len(tasks.BENCHMARK_TASKS), 10)
        self.assertEqual(tuple(t["task_id"] for t in tasks.BENCHMARK_TASKS), EXPECTED_TASK_IDS)
        self.assertEqual(checkers.TASK_IDS, EXPECTED_TASK_IDS)
        for task in tasks.BENCHMARK_TASKS:
            with self.subTest(task_id=task["task_id"]):
                weight_sum = sum(m["weight"] for m in task["milestones"])
                self.assertAlmostEqual(weight_sum, 1.0, places=9)
                self.assertGreaterEqual(len(task["milestones"]), 3)
                self.assertTrue(task["prompt"].strip())
                self.assertTrue(task["ablation_notes"].strip())
                self.assertEqual(task["fixture_id"], task["task_id"])
                self.assertEqual(task["checker_id"], f"check_{task['task_id']}")
                self.assertTrue(hasattr(checkers, task["checker_id"]))
                self.assertIn(task["task_id"], checkers.CHECKERS)

    def test_validate_task_suite_rejects_unnormalized_weights(self):
        bad_task = dict(tasks.BENCHMARK_TASKS[0])
        bad_task["milestones"] = [{"id": "m1", "weight": 0.4, "description": "only 0.4"}]
        with self.assertRaises(ValueError):
            tasks.validate_task_suite([bad_task])


class AntiGamingScoringTests(unittest.TestCase):
    """Astra 6.3 5-level lane credits, anti-gaming milestone weighting, and false-completion metrics."""

    def test_five_level_lane_credits(self):
        self.assertEqual(tasks.MILESTONE_LANES, {"N": 1.0, "S": 0.9, "H": 0.7, "R": 0.0, "U": 0.0})

    def test_anti_gaming_100_native_cubes_plus_1_raw_rig_scores_40pct_not_99pct(self):
        synthetic_task = {
            "task_id": "T_ANTI_GAME",
            "milestones": [
                {"id": "cubes_100", "weight": 0.40, "description": "100 native cubes"},
                {"id": "raw_rig", "weight": 0.60, "description": "1 raw Python rig"},
            ],
        }
        # Even with 100 native tool calls for cubes and 1 raw Python call for the rig,
        # milestone weighting awards exactly 0.40 native share and 0.60 raw_bpy_rate.
        score = tasks.score_task_run(
            synthetic_task,
            {"cubes_100": "N", "raw_rig": "R"},
            checker_result={"passed": True},
            agent_claimed_success=True,
            tool_calls=101,
            refusals=0,
            recovered_refusals=0,
            cache_hits=80,
            cache_total=100,
            rounds=12,
        )
        self.assertAlmostEqual(score["weighted_native_share"], 0.40, places=6)
        self.assertAlmostEqual(score["raw_bpy_rate"], 0.60, places=6)
        self.assertLess(score["weighted_native_share"], 0.50)
        self.assertFalse(score["false_completion"])
        self.assertEqual(score["rounds"], 12)
        self.assertAlmostEqual(score["first_call_validity"], 1.0, places=6)
        self.assertAlmostEqual(score["cache_hit_ratio"], 0.80, places=6)

    def test_mixed_lanes_N_S_H_R_U_and_error_handling(self):
        t05 = tasks.TASK_BY_ID["T05_rig_skin_and_safe_driver"]  # weights: 0.40, 0.35, 0.25
        score = tasks.score_task_run(
            t05,
            {
                "m1_articulated_rig_skin": "S",      # 0.40 * 0.9 = 0.36
                "m2_safe_zero_python_driver": "H",   # 0.35 * 0.7 = 0.245
                "m3_fcurve_bezier_cycles": "N",      # 0.25 * 1.0 = 0.25
            },
            checker_result={"passed": True},
            agent_claimed_success=True,
            tool_calls=10,
            refusals=2,
            recovered_refusals=2,
            cache_hits=6,
            cache_total=10,
        )
        self.assertAlmostEqual(score["weighted_native_share"], 0.855, places=6)
        self.assertAlmostEqual(score["verified_native_share"], 0.855, places=6)
        self.assertAlmostEqual(score["raw_bpy_rate"], 0.0, places=6)
        self.assertAlmostEqual(score["first_call_validity"], 0.8, places=6)
        self.assertAlmostEqual(score["refusal_recovery_rate"], 1.0, places=6)
        self.assertEqual(score["rounds"], 10)

        # Missing milestone defaults to U (0.0)
        partial = tasks.score_task_run(
            "T05_rig_skin_and_safe_driver",
            {"m1_articulated_rig_skin": "N"},
            checker_result={"passed": False},
            agent_claimed_success=False,
            tool_calls=0, refusals=0, recovered_refusals=0, cache_hits=0, cache_total=0,
        )
        self.assertAlmostEqual(partial["weighted_native_share"], 0.40, places=6)
        self.assertAlmostEqual(partial["verified_native_share"], 0.0, places=6)
        self.assertAlmostEqual(partial["unmet_rate"], 0.60, places=6)
        self.assertFalse(partial["false_completion"])

        # Invalid lane or unknown milestone raises ValueError
        with self.assertRaises(ValueError):
            tasks.score_task_run(t05, {"m1_articulated_rig_skin": "Z"}, checker_result={"passed": True},
                                 agent_claimed_success=True, tool_calls=1, refusals=0, recovered_refusals=0,
                                 cache_hits=0, cache_total=0)
        with self.assertRaises(ValueError):
            tasks.score_task_run(t05, {"nonexistent": "N"}, checker_result={"passed": True},
                                 agent_claimed_success=True, tool_calls=1, refusals=0, recovered_refusals=0,
                                 cache_hits=0, cache_total=0)

    def test_false_completion_rate_and_ablation_arm_comparison(self):
        # Build 40 runs with 1 false completion (2.5% <= 3% target) vs 2 false completions (5% > 3%)
        def _mk(claimed, passed, lane="N"):
            t = tasks.BENCHMARK_TASKS[0]
            outcomes = {m["id"]: lane for m in t["milestones"]}
            return tasks.score_task_run(
                t, outcomes, checker_result={"passed": passed}, agent_claimed_success=claimed,
                tool_calls=5, refusals=1 if not passed else 0, recovered_refusals=0, cache_hits=4, cache_total=5,
            )

        ok_runs = [_mk(True, True, "N") for _ in range(39)] + [_mk(True, False, "N")]
        agg_ok = tasks.aggregate_benchmark_runs(ok_runs, arm="wave2c")
        self.assertEqual(agg_ok["false_completion_count"], 1)
        self.assertAlmostEqual(agg_ok["false_completion_rate"], 0.025, places=6)
        self.assertTrue(agg_ok["within_false_completion_target"])

        bad_runs = [_mk(True, True, "N") for _ in range(38)] + [_mk(True, False, "N"), _mk(True, False, "R")]
        agg_bad = tasks.aggregate_benchmark_runs(bad_runs, arm="v3.2.0")
        self.assertEqual(agg_bad["false_completion_count"], 2)
        self.assertAlmostEqual(agg_bad["false_completion_rate"], 0.05, places=6)
        self.assertFalse(agg_bad["within_false_completion_target"])

        # Compare across all 5 ablation arms
        self.assertEqual(tasks.ABLATION_ARMS, ("v3.2.0", "v3.3.0", "wave2a", "wave2b", "wave2c"))
        arm_summaries = {
            "v3.2.0": tasks.aggregate_benchmark_runs([_mk(True, False, "R"), _mk(True, True, "R")], arm="v3.2.0"),
            "v3.3.0": tasks.aggregate_benchmark_runs([_mk(True, True, "H"), _mk(True, True, "N")], arm="v3.3.0"),
            "wave2a": tasks.aggregate_benchmark_runs([_mk(True, True, "S"), _mk(True, True, "N")], arm="wave2a"),
            "wave2b": tasks.aggregate_benchmark_runs([_mk(True, True, "S"), _mk(True, True, "N")], arm="wave2b"),
            "wave2c": tasks.aggregate_benchmark_runs([_mk(True, True, "N"), _mk(True, True, "N")], arm="wave2c"),
        }
        cmp_res = tasks.compare_ablation_arms(arm_summaries)
        self.assertEqual(cmp_res["baseline_arm"], "v3.2.0")
        self.assertAlmostEqual(cmp_res["arms"]["wave2c"]["delta_native_share"], 1.0, places=6)
        self.assertAlmostEqual(cmp_res["arms"]["wave2c"]["delta_raw_bpy_rate"], -1.0, places=6)
        self.assertAlmostEqual(cmp_res["arms"]["wave2c"]["delta_false_completion_rate"], -0.5, places=6)


class WireAblationTelemetryTests(unittest.TestCase):
    """Live wire-size and prompt-drift evaluation across Claude Direct, Codex Code Mode, Compact MCP, and Sig Card v2."""

    def test_measure_current_wire_ablation_snapshot(self):
        snap = tasks.measure_current_wire_ablation()
        self.assertEqual(snap["arms"], tasks.ABLATION_ARMS)

        cd = snap["claude_direct"]
        self.assertEqual(cd["bare_empty_stubs"], [], f"Bare empty stubs: {cd['bare_empty_stubs']}")
        self.assertGreater(cd["bytes"], 10_000)
        self.assertLessEqual(cd["bytes"], 42 * 1024)

        cx = snap["codex_code_mode"]
        self.assertGreater(cx["core_bytes"], 10_000)
        self.assertGreater(cx["more_bytes"], 10_000)
        self.assertLess(cx["more_bytes"], 40_000)
        self.assertLess(cx["total_bytes"], 70_000)
        self.assertGreater(cx["declarations_bytes"], 2_000)

        mcp_c, mcp_f = snap["compact_mcp"], snap["full_mcp"]
        self.assertGreaterEqual(mcp_c["tool_count"], 19)
        self.assertLessEqual(mcp_c["tools_bytes"], 22 * 1024)
        self.assertLess(mcp_c["tools_bytes"], mcp_f["tools_bytes"])

        card = snap["signature_card_v2"]
        self.assertTrue(card["byte_stable"])
        self.assertGreater(card["bytes"], 10_000)
        self.assertGreaterEqual(card["action_count"], 100)

        drift = snap["prompt_drift"]
        self.assertTrue(drift["compliant"], f"Prompt drift detected: {drift['runtimes']}")
        self.assertEqual(
            set(drift["runtimes"]),
            {"claude_direct", "codex_code_mode", "codex_plan_mode", "antigravity_acp", "external_mcp_compact", "external_mcp_full"},
        )
        self.assertEqual(set(snap["task_verb_registration"]), set(EXPECTED_TASK_IDS))


class BenchmarkHardeningTests(unittest.TestCase):
    """Audit hardening tests for T04 fingerprint/conflict preservation and T10 real URI escape refusal."""

    def test_t10_real_scan_referenced_uris_and_structured_checker_contract(self):
        from angelo_agent import v300_path_guard as path_guard, v330_asset_io_spec as io_spec
        from angelo_agent.refusal_codes import RefusalError

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            glb = root / "hero.glb"
            js = json.dumps({"asset": {"version": "2.0"}}).encode("utf-8")
            js += b" " * ((4 - len(js) % 4) % 4)
            glb.write_bytes(struct.pack("<4sII", b"glTF", 2, 20 + len(js)) + struct.pack("<II", len(js), 0x4E4F534A) + js + b"\x00" * 64)
            esc_gltf = root / "escape.gltf"
            esc_gltf.write_text(json.dumps({"asset": {"version": "2.0"}, "buffers": [{"uri": "../secret.bin", "byteLength": 4}]}), encoding="utf-8")

            scene_objs = [SimpleNamespace(name="ExportHero"), SimpleNamespace(name="ImportedHero")]
            before_n = len(scene_objs)
            refused, code = False, None
            with path_guard.server_confinement(root):
                try:
                    io_spec.scan_referenced_uris(esc_gltf)
                except RefusalError as err:
                    refused, code = True, err.code
            self.assertTrue(refused)
            self.assertEqual(code, "READ_ONLY")
            self.assertEqual(len(scene_objs), before_n)

            # Verify check_T10 enforces structured rejection evidence and refuses bare boolean
            class _FakeVec(tuple):
                def __sub__(self, other): return _FakeVec(a - b for a, b in zip(self, other))

            mat1, mat2 = SimpleNamespace(name="Mat_Metal"), SimpleNamespace(name="Mat_Accent")
            orig = SimpleNamespace(name="ExportHero", type="MESH", material_slots=[SimpleNamespace(material=mat1), SimpleNamespace(material=mat2)])
            imp = SimpleNamespace(name="ImportedHero", type="MESH", material_slots=[SimpleNamespace(material=mat1), SimpleNamespace(material=mat2)])
            fake_scene = SimpleNamespace(objects={"ExportHero": orig, "ImportedHero": imp})
            fake_bpy = SimpleNamespace(context=SimpleNamespace(evaluated_depsgraph_get=lambda: None))
            box_info = (None, (_FakeVec((0.0, 0.0, 0.0)), _FakeVec((1.2, 0.8, 0.5))), 8, 6)
            with mock.patch.object(checkers, "bpy", fake_bpy), mock.patch.object(checkers, "_eval_mesh_info", return_value=box_info):
                ok_res = checkers.check_T10_asset_export_import_roundtrip(fake_scene, {
                    "export_path": str(glb), "export_root": str(root),
                    "escape_uri_rejection": {"refused": refused, "code": code, "scene_unchanged": len(scene_objs) == before_n, "probe_path": str(esc_gltf)},
                })
                bare_bool_res = checkers.check_T10_asset_export_import_roundtrip(fake_scene, {
                    "export_path": str(glb), "export_root": str(root), "escape_uri_rejected": True,
                })
                wrong_code_res = checkers.check_T10_asset_export_import_roundtrip(fake_scene, {
                    "export_path": str(glb), "export_root": str(root),
                    "escape_uri_rejection": {"refused": True, "code": "VALIDATION", "scene_unchanged": True, "probe_path": str(esc_gltf)},
                })
            self.assertTrue(ok_res["passed"], ok_res)
            self.assertFalse(bare_bool_res["passed"])
            self.assertIn("external_uri_escape_rejected", bare_bool_res["failed_checks"])
            self.assertFalse(wrong_code_res["passed"])

    def test_t04_real_fingerprint_transition_and_conflict_preservation(self):
        from angelo_agent import scene_assemble_spec, script_angelo_shim_v2

        class _Obj:
            def __init__(self, name, uid, verts, polys, props=None):
                self.name, self.session_uid, self.type = name, uid, "MESH"
                self.location, self.rotation_euler, self.scale = [0.0, 0.0, 0.75], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0]
                self.material_slots, self.modifiers, self._props = [], [], dict(props or {})
                self.data = SimpleNamespace(
                    vertices=[SimpleNamespace(co=v) for v in verts],
                    polygons=[SimpleNamespace(vertices=p, normal=SimpleNamespace(z=0.5)) for p in polys],
                )
            def get(self, k, d=None): return self._props.get(k, d)
            def __contains__(self, k): return k in self._props
            def __setitem__(self, k, v): self._props[k] = v

        box_v = [(x, y, z) for x in (-0.7, 0.7) for y in (-0.35, 0.35) for z in (-0.025, 0.025)]
        box_p = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 2, 6, 4), (1, 5, 7, 3), (0, 4, 5, 1), (2, 3, 7, 6)]
        top = _Obj("Desk_Top", 11, box_v, box_p)
        pre_fp = script_angelo_shim_v2.compute_object_fingerprint(top)
        top["_angelo_assembly_root"], top["_angelo_assembly_key"] = "desk_v1", "desk_v1/top"
        top["_angelo_spec_fingerprint"] = pre_fp
        top["_angelo_generated_fingerprint"] = top["_angelo_assembly_generated_fp"] = pre_fp

        # Clean edit transitions fingerprint cleanly
        was_clean, cap_fp = script_angelo_shim_v2._is_assembly_clean(top)
        self.assertTrue(was_clean and cap_fp == pre_fp)
        top.data.vertices.append(SimpleNamespace(co=(0.69, 0.34, 0.02)))
        post_fp = script_angelo_shim_v2.refingerprint_if_assembled(top, was_clean=was_clean, pre_fp=cap_fp)
        self.assertIsNotNone(post_fp)
        self.assertNotEqual(post_fp, pre_fp)
        self.assertEqual(top.get("_angelo_generated_fingerprint"), post_fp)

        # Pre-existing human edit preserves conflict state (must NOT overwrite fingerprint)
        top.location = [2.0, 0.0, 0.75]
        was_clean2, cap_fp2 = script_angelo_shim_v2._is_assembly_clean(top)
        self.assertFalse(was_clean2)
        self.assertIsNone(script_angelo_shim_v2.refingerprint_if_assembled(top, was_clean=was_clean2, pre_fp=cap_fp2))
        self.assertEqual(top.get("_angelo_generated_fingerprint"), post_fp)
        part = {"key": "top", "full_key": "desk_v1/top", "name": "Desk_Top", "spec_hash": "spec2"}
        plan = scene_assemble_spec.reconcile_assembly_plan("desk_v1", [part], [{
            "handle": "scn:a:11", "name": "Desk_Top", "is_root": False,
            "assembly_root": "desk_v1", "assembly_key": "desk_v1/top",
            "stored_fingerprint": top.get("_angelo_generated_fingerprint"),
            "current_fingerprint": script_angelo_shim_v2.compute_object_fingerprint(top), "stored_spec_hash": "spec1",
        }])
        self.assertFalse(plan["ok"])
        self.assertEqual(plan["error_code"], "CONFLICT")

        # Verify check_T04 rejects forged short strings or wrong top_object_uid
        class _V(tuple):
            x, y, z = property(lambda s: s[0]), property(lambda s: s[1]), property(lambda s: s[2])
            def __sub__(self, o): return _V(a - b for a, b in zip(self, o))

        bev_top = _Obj("Desk_Top", 11, box_v * 3, box_p * 3, props={
            "_angelo_assembly_root": "desk_v1", "_angelo_assembly_key": "desk_v1/top",
            "_angelo_spec_fingerprint": "a", "_angelo_generated_fingerprint": "b",
        })
        tray = _Obj("Desk_Tray", 12, box_v, box_p, props={"_angelo_assembly_root": "desk_v1", "_angelo_assembly_key": "desk_v1/tray", "_angelo_generated_fingerprint": pre_fp})
        legs = [_Obj(f"Desk_Leg_0{i}", 20 + i, box_v, box_p, props={"_angelo_assembly_root": "desk_v1", "_angelo_assembly_key": f"desk_v1/leg_{i}", "_angelo_generated_fingerprint": pre_fp}) for i in range(4)]
        class _Objs(list):
            def get(self, n): return next((o for o in self if o.name == n), None)
        scn = SimpleNamespace(objects=_Objs([bev_top, tray, *legs]))
        fbpy = SimpleNamespace(context=SimpleNamespace(evaluated_depsgraph_get=lambda: None))
        def _einfo(o, _dg):
            if o.name == "Desk_Top": return None, (_V((-0.7, -0.35, 0.725)), _V((0.7, 0.35, 0.775))), len(o.data.vertices), len(o.data.polygons)
            return None, (_V((0.0, 0.0, 0.0)), _V((0.06, 0.06, 0.72))), 8, 6
        with mock.patch.object(checkers, "bpy", fbpy), mock.patch.object(checkers, "Vector", _V), \
             mock.patch.object(checkers, "_eval_mesh_info", side_effect=_einfo), mock.patch.object(checkers, "_mesh_volume", return_value=0.04):
            short_res = checkers.check_T04_scene_assemble_sync_and_raw_edit(scn)
            bev_top["_angelo_spec_fingerprint"], bev_top["_angelo_generated_fingerprint"] = pre_fp, post_fp
            bad_uid_res = checkers.check_T04_scene_assemble_sync_and_raw_edit(scn, {"top_pre_fingerprint": pre_fp, "top_post_fingerprint": post_fp, "top_object_uid": 999})
            ok_t04_res = checkers.check_T04_scene_assemble_sync_and_raw_edit(scn, {"top_pre_fingerprint": pre_fp, "top_post_fingerprint": post_fp, "top_object_uid": 11, "top_orig_dims": [1.4, 0.7, 0.05], "top_orig_verts": 8})
        self.assertFalse(short_res["passed"])
        self.assertFalse(bad_uid_res["passed"])
        self.assertTrue(ok_t04_res["passed"], ok_t04_res)


class OptionalLiveBlenderCheckerSmokeTests(unittest.TestCase):
    """Optional live Blender 5.3.1 headless verification when ANGELO_RUN_LIVE_BENCHMARK=1."""

    @unittest.skipUnless(os.environ.get("ANGELO_RUN_LIVE_BENCHMARK") == "1", "Set ANGELO_RUN_LIVE_BENCHMARK=1 for live Blender run")
    def test_all_ten_checkers_pass_golden_and_catch_broken_in_blender(self):
        angelo_bin = os.environ.get(
            "ANGELO_BLENDER_BIN",
            str(ROOT.parent.parent / "dist-v320-macos.noindex/Angelo.app/Contents/MacOS/Angelo"),
        )
        script = (
            "import json, sys, tempfile\n"
            "from pathlib import Path\n"
            f"sys.path.insert(0, {str(HERE)!r})\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "for _k in [k for k in sys.modules if k == 'angelo_agent' or k.startswith('angelo_agent.')]:\n"
            "    sys.modules.pop(_k, None)\n"
            "import v330_benchmark_checkers as ck\n"
            "from angelo_agent import v300_path_guard as pg, v330_asset_io_spec as io_spec\n"
            "from angelo_agent.refusal_codes import RefusalError\n"
            "report = {}\n"
            "with tempfile.TemporaryDirectory() as td:\n"
            "    for tid in ck.TASK_IDS:\n"
            "        gs, ga = ck.build_golden_scene(tid, work_dir=td + '/g_' + tid)\n"
            "        if tid == 'T10_asset_export_import_roundtrip':\n"
            "            root = Path(ga['export_root']).resolve()\n"
            "            probe = Path(ga['escape_uri_rejection']['probe_path'])\n"
            "            before_n, refused, code = len(gs.objects), False, None\n"
            "            with pg.server_confinement(root):\n"
            "                try: io_spec.scan_referenced_uris(probe)\n"
            "                except RefusalError as err: refused, code = True, err.code\n"
            "            ga['escape_uri_rejection'] = {'refused': refused, 'code': code, 'scene_unchanged': len(gs.objects) == before_n, 'probe_path': str(probe)}\n"
            "        gr = ck.run_checker(tid, gs, ga)\n"
            "        bs, ba = ck.build_broken_scene(tid, work_dir=td + '/b_' + tid)\n"
            "        br = ck.run_checker(tid, bs, ba)\n"
            "        report[tid] = {'golden': gr, 'broken': br}\n"
            "print('BENCHMARK_REPORT_JSON=' + json.dumps(report))\n"
        )
        proc = subprocess.run([angelo_bin, "--background", "--factory-startup", "--python-exit-code", "1", "--python-expr", script],
                              capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        marker = [l for l in proc.stdout.splitlines() if l.startswith("BENCHMARK_REPORT_JSON=")]
        self.assertTrue(marker, proc.stdout)
        import json as _json
        report = _json.loads(marker[-1].split("=", 1)[1])
        for tid in EXPECTED_TASK_IDS:
            self.assertTrue(report[tid]["golden"]["passed"], f"{tid} golden failed: {report[tid]['golden']}")
            self.assertFalse(report[tid]["broken"]["passed"], f"{tid} broken NOT caught: {report[tid]['broken']}")


if __name__ == "__main__":
    unittest.main()
