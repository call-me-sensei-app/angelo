# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native unit & contract tests for MARS-08 (HYBRID-BREP-SDF) & MARS-09 (SILVA-GPU)."""

import ast
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[3]
ADDON_DIR = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    cad_occt_backend,
    mars_hybrid_solid as hs,
    mars_silva_gpu as sg,
    perf_flags,
    tool_specs,
)

SCENE = "scn:" + "a" * 32 + ":1"
SCENE_REV = "b" * 64


def _unit_cube_mesh(lo=(-0.5, -0.5, -0.5), hi=(0.5, 0.5, 0.5)):
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    verts = [
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]
    faces = [
        (0, 3, 2), (0, 2, 1), (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4), (2, 3, 7), (2, 7, 6),
        (1, 2, 6), (1, 6, 5), (3, 0, 4), (3, 4, 7),
    ]
    return verts, faces


def _aabb_overlaps(a_lo, a_hi, b_lo, b_hi):
    return all(a_lo[i] <= b_hi[i] and b_lo[i] <= a_hi[i] for i in range(3))


class TestModuleHygieneAndParity(unittest.TestCase):
    """Verify <=500-line ceiling, SPDX headers, zero star imports, cross-platform parity & no-bpy import."""

    def test_module_line_limits_headers_and_ast(self):
        for fname in ("mars_hybrid_solid.py", "mars_silva_gpu.py"):
            path = ADDON_DIR / fname
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertLessEqual(len(lines), 500, f"{fname} exceeds 500 lines ({len(lines)})")
            self.assertLessEqual(len(lines), 480, f"{fname} exceeds 480-line target ({len(lines)})")
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", text)
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", text)
            self.assertNotIn("sys.platform", text, f"{fname} must remain 100% cross-platform")
            tree = ast.parse(text, filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(any(al.name == "*" for al in node.names), f"Star import forbidden in {fname}")

    def test_clean_import_without_bpy_or_numpy(self):
        code = (
            "import sys\n"
            f"sys.path.insert(0, {str(ROOT / 'scripts/addons_core')!r})\n"
            "sys.modules['bpy'] = None\n"
            "sys.modules['numpy'] = None\n"
            "from angelo_agent import mars_hybrid_solid, mars_silva_gpu\n"
            "assert mars_hybrid_solid.is_enabled()\n"
            "assert mars_silva_gpu.is_enabled()\n"
            "print('CLEAN_NO_BPY_NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"Subprocess import failed:\n{proc.stderr}")
        self.assertIn("CLEAN_NO_BPY_NO_NUMPY_OK", proc.stdout)


class TestMars08HybridSolid(unittest.TestCase):
    """MARS-08: SolidIR algebra, kernel routing, watertight Marching Tetrahedra SDF, & tool_specs validation."""

    def test_smooth_union_watertight_manifold_fast_and_valid(self):
        node = hs.smooth_union(hs.sdf_sphere(0.55), hs.sdf_box((0.85, 0.85, 0.85), at=(0.35, 0.0, 0.0)), k=0.15)
        self.assertEqual(hs.route_solid_kernel(node), "GPU_SDF")

        res = hs.compile_hybrid_solid_to_ops(node, "SmoothOrbBox", resolution=36, mat="SculptClay")
        self.assertTrue(res["ok"])
        self.assertEqual(res["kernel"], "GPU_SDF")
        self.assertTrue(res["watertight"])
        self.assertGreater(res["volume"], 0.7)
        self.assertLess(res["volume"], 1.3)
        self.assertEqual(res["mesh_stats"]["boundary_edges"], 0)
        self.assertEqual(res["mesh_stats"]["non_manifold_edges"], 0)
        self.assertEqual(res["mesh_stats"]["orientation_flips"], 0)
        self.assertEqual(res["mesh_stats"]["degenerate_faces"], 0)
        self.assertLess(res["elapsed_ms"], 50.0, f"Expected <50ms at 36^3, got {res['elapsed_ms']}ms")

        validated = tool_specs.validate_call("angelo_scene_program", {"mode": "APPLY", "operations": res["operations"]})
        self.assertEqual(len(validated["operations"]), 1)
        self.assertEqual(validated["operations"][0]["kind"], "mesh_from_data")

        # Verify unit-length outward analytic/central-diff gradient normals align with geometric face normals.
        verts, faces, normals = hs.extract_sdf_mesh(node, resolution=32)
        va, fa, na = np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int64), np.asarray(normals, dtype=np.float64)
        norms = np.linalg.norm(na, axis=1)
        self.assertTrue(np.allclose(norms, 1.0, atol=1e-3))
        p0, p1, p2 = va[fa[:, 0]], va[fa[:, 1]], va[fa[:, 2]]
        cr = np.cross(p1 - p0, p2 - p0)
        signed_vol = float(np.sum(np.einsum("ij,ij->i", p0, cr)) / 6.0)
        self.assertGreater(signed_vol, 0.7)
        fn = cr / np.maximum(np.linalg.norm(cr, axis=1, keepdims=True), 1e-12)
        avg_n = (na[fa[:, 0]] + na[fa[:, 1]] + na[fa[:, 2]]) / 3.0
        self.assertGreater(float(np.mean(np.einsum("ij,ij->i", fn, avg_n))), 0.95)

    def test_all_primitives_and_smooth_ops_watertight(self):
        cases = {
            "sphere": hs.sdf_sphere(0.5),
            "box_rounded": hs.sdf_box((1.0, 0.8, 0.6), radius=0.08),
            "cyl": hs.sdf_cyl(0.4, 1.0),
            "torus": hs.sdf_torus(0.7, 0.2),
            "capsule": hs.sdf_capsule(height=1.1, radius=0.22),
            "cone": hs.sdf_cone(0.5, 1.0, radius_top=0.15),
            "smooth_diff": hs.smooth_diff(hs.sdf_box((1.2, 1.2, 1.2)), hs.sdf_sphere(0.6, at=(0.3, 0.3, 0.3)), k=0.1),
            "smooth_intersect": hs.smooth_intersect(hs.sdf_sphere(0.7), hs.sdf_box((1.0, 1.0, 1.0)), k=0.08),
            "shell": hs.shell(hs.sdf_sphere(0.6), thickness=0.12),
            "xform_blend": hs.transform(
                hs.smooth_union(hs.sdf_cyl(0.3, 0.8), hs.sdf_sphere(0.35, at=(0.0, 0.0, 0.4)), k=0.1),
                at=(1.0, -0.5, 0.2), rot=(0.25, -0.15, 0.4), scale=(1.1, 1.0, 0.95),
            ),
        }
        for label, nd in cases.items():
            with self.subTest(case=label):
                v, f, _ = hs.extract_sdf_mesh(nd, resolution=32)
                st = hs.check_mesh_watertight(v, f)
                self.assertTrue(st["watertight"], f"{label} failed watertight check: {st}")
                self.assertEqual(st["boundary_edges"], 0)
                self.assertEqual(st["non_manifold_edges"], 0)
                self.assertEqual(st["degenerate_faces"], 0)
                self.assertGreater(st["volume"], 0.05)

        # Shell volume accuracy check vs analytic (4/3)*pi*(0.66^3 - 0.54^3) ~= 0.54468.
        sh_res = hs.compile_hybrid_solid_to_ops(cases["shell"], "HollowOrb", resolution=36)
        self.assertTrue(sh_res["watertight"])
        self.assertAlmostEqual(sh_res["volume"], (4.0 / 3.0) * math.pi * (0.66 ** 3 - 0.54 ** 3), delta=0.015)

    def test_hard_surface_csg_routes_to_manifold_and_validates(self):
        plate = hs.sdf_box((2.0, 2.0, 1.0)) - hs.sdf_cyl(0.4, 1.5)
        with mock.patch.object(cad_occt_backend, "available", return_value=False):
            self.assertEqual(hs.route_solid_kernel(plate), "MANIFOLD_CSG")
            res = hs.compile_hybrid_solid_to_ops(
                plate, "BracketPlate", mat={"name": "AnodizedAlu", "color": [0.7, 0.72, 0.76, 1.0], "metallic": 0.9, "roughness": 0.25},
            )
        self.assertEqual(res["kernel"], "MANIFOLD_CSG")
        self.assertTrue(res["watertight"])
        expected_vol = 4.0 - math.pi * (0.4 ** 2) * 1.0
        self.assertAlmostEqual(res["volume"], expected_vol, delta=0.15)
        kinds = [op["kind"] for op in res["operations"]]
        self.assertEqual(kinds, ["create_primitive", "create_primitive", "mesh_boolean", "object_delete", "material_principled"])
        self.assertEqual(res["operations"][2]["parameters"]["solver"], "MANIFOLD")
        self.assertEqual(res["operations"][2]["parameters"]["operation"], "DIFFERENCE")
        self.assertEqual(res["cad_spec"]["tree"]["op"], "difference")
        self.assertEqual(len(res["cad_spec"]["tree"]["children"]), 2)

        validated = tool_specs.validate_call("angelo_scene_program", {"mode": "APPLY", "operations": res["operations"]})
        self.assertEqual(len(validated["operations"]), 5)

        # Multi-cutter, fillet/chamfer, torus, cone, and capsule also validate cleanly under MANIFOLD_CSG.
        compound = hs.fillet(hs.union(hs.sdf_box((1.0, 1.0, 1.0)), hs.sdf_cone(0.4, 0.8, at=(0.0, 0.0, 0.7))), radius=0.02)
        with mock.patch.object(cad_occt_backend, "available", return_value=False):
            res_c = hs.compile_hybrid_solid_to_ops(compound, "FilletedBoss")
        self.assertEqual(res_c["kernel"], "MANIFOLD_CSG")
        tool_specs.validate_call("angelo_scene_program", {"mode": "APPLY", "operations": res_c["operations"]})

    def test_occt_brep_routing_and_fallback(self):
        part = hs.sdf_box((1.0, 1.0, 1.0)) - hs.sdf_cyl(0.2, 1.2)
        filleted = hs.fillet(hs.sdf_box((1.0, 1.0, 1.0)), radius=0.05)
        cube_v, cube_f = _unit_cube_mesh()

        with mock.patch.object(cad_occt_backend, "available", return_value=True):
            self.assertEqual(hs.route_solid_kernel(part, prefer_brep=True), "OCCT_BREP")
            self.assertEqual(hs.route_solid_kernel(filleted), "OCCT_BREP")
            self.assertEqual(hs.route_solid_kernel(hs.smooth_union(hs.sdf_box(), hs.sdf_sphere(), k=0.1), prefer_brep=True), "GPU_SDF")
            with mock.patch.object(cad_occt_backend, "occt_build_feature_tree", return_value=(cube_v, cube_f, object())):
                res = hs.compile_hybrid_solid_to_ops(part, "OcctBlock", prefer_brep=True, mat="MachinedSteel")
            self.assertEqual(res["kernel"], "OCCT_BREP")
            self.assertTrue(res["watertight"])
            self.assertAlmostEqual(res["volume"], 1.0, places=5)
            tool_specs.validate_call("angelo_scene_program", {"mode": "APPLY", "operations": res["operations"]})

            # Graceful fallback to MANIFOLD_CSG if OCCT returns None.
            with mock.patch.object(cad_occt_backend, "occt_build_feature_tree", return_value=None):
                fb = hs.compile_hybrid_solid_to_ops(part, "FallbackBlock", prefer_brep=True)
            self.assertEqual(fb["kernel"], "MANIFOLD_CSG")
            tool_specs.validate_call("angelo_scene_program", {"mode": "APPLY", "operations": fb["operations"]})

    def test_watertight_checker_catches_open_and_degenerate_meshes(self):
        v, f = _unit_cube_mesh()
        self.assertTrue(hs.check_mesh_watertight(v, f)["watertight"])
        open_st = hs.check_mesh_watertight(v, f[:-1])
        self.assertFalse(open_st["watertight"])
        self.assertGreater(open_st["boundary_edges"], 0)
        degen_st = hs.check_mesh_watertight(v, f + [(0, 0, 1)])
        self.assertFalse(degen_st["watertight"])
        self.assertGreaterEqual(degen_st["degenerate_faces"], 1)

    def test_ablation_disable_and_trace_telemetry(self):
        node = hs.smooth_union(hs.sdf_sphere(0.5), hs.sdf_box(), k=0.1)
        env_off = {"ANGELO_MARS_HYBRID_SOLID": "0"}
        self.assertFalse(hs.is_enabled(env_off))
        self.assertEqual(hs.route_solid_kernel(node, environ=env_off), "DISABLED")
        with self.assertRaises(hs.HybridSolidDisabledError):
            hs.compile_hybrid_solid_to_ops(node, "DisabledSolid", environ=env_off)

        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "trace.jsonl"
            env_on = {"ANGELO_MARS_HYBRID_SOLID": "1", "ANGELO_TRACE_LOG": str(log), "ANGELO_TRACE_TELEMETRY": "1"}
            hs.compile_hybrid_solid_to_ops(node, "TracedSolid", resolution=24, environ=env_on)
            events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertTrue(any(ev.get("stage") == "mars_hybrid_solid" for ev in events))


class TestMars09SilvaGpu(unittest.TestCase):
    """MARS-09: Obstacle-free instanced TreeGen groves, exterior climbing vines, & foliage pruning."""

    def test_scene_aware_grove_12_oaks_around_archway_zero_collisions(self):
        courtyard_bounds = ((-14.0, -14.0, 0.0), (14.0, 14.0, 0.0))
        arch_obstacle = {"min": [-3.0, -2.0, 0.0], "max": [3.0, 2.0, 5.0], "clearance": 0.5}
        pedestal = ((-6.5, -1.5, 0.0), (-4.5, 1.5, 2.2))

        plan = sg.plan_scene_aware_grove(
            "English Oak", 12, courtyard_bounds,
            obstacles=[arch_obstacle, pedestal],
            min_spacing=2.5, height_range=(4.0, 6.5), detail="SCENE", seed=7,
            max_prototypes=2, scene_target=SCENE, collection="CourtyardTrees",
        )
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["placed_count"], 12)
        self.assertEqual(plan["obstacle_collisions"], 0)
        self.assertLessEqual(plan["prototype_count"], 2)
        self.assertEqual(plan["instanced_count"], 10)
        self.assertGreaterEqual(plan["min_pairwise_spacing"], 2.5 - 1e-4)

        # Independent strict AABB collision verification against every obstacle.
        arch_lo = [arch_obstacle["min"][i] - 0.5 for i in range(3)]
        arch_hi = [arch_obstacle["max"][i] + 0.5 for i in range(3)]
        for pl in plan["placements"]:
            self.assertFalse(_aabb_overlaps(pl["bbox"]["min"], pl["bbox"]["max"], arch_lo, arch_hi))
            self.assertFalse(_aabb_overlaps(pl["bbox"]["min"], pl["bbox"]["max"], pedestal[0], pedestal[1]))
            self.assertTrue(4.0 <= pl["height"] <= 6.5)

        # Verify unique seeds <= 2 and valid instance_from references.
        seeds = {op["parameters"]["seed"] for op in plan["operations"]}
        self.assertLessEqual(len(seeds), 2)
        inst_ops = [op for op in plan["operations"] if op["parameters"].get("instance_from")]
        self.assertEqual(len(inst_ops), 10)

        validated = tool_specs.validate_call("angelo_scene_program", {
            "mode": "APPLY",
            "write_set": [{"handle": SCENE, "revision": SCENE_REV}],
            "operations": plan["operations"],
        })
        self.assertEqual(len(validated["operations"]), 12)

        # Determinism check.
        plan2 = sg.plan_scene_aware_grove(
            "English Oak", 12, courtyard_bounds,
            obstacles=[arch_obstacle, pedestal],
            min_spacing=2.5, height_range=(4.0, 6.5), detail="SCENE", seed=7,
            max_prototypes=2, scene_target=SCENE, collection="CourtyardTrees",
        )
        self.assertEqual(plan["placements"], plan2["placements"])

        # Respects ANGELO_P2_TREEGEN_INSTANCING=0 by omitting instance_from.
        plan_no_inst = sg.plan_scene_aware_grove(
            "English Oak", 6, courtyard_bounds, obstacles=[arch_obstacle],
            max_prototypes=2, scene_target=SCENE, environ={"ANGELO_MARS_SILVA_GPU": "1", "ANGELO_P2_TREEGEN_INSTANCING": "0"},
        )
        self.assertEqual(plan_no_inst["instanced_count"], 0)
        self.assertTrue(all("instance_from" not in op["parameters"] for op in plan_no_inst["operations"]))

    def test_climbing_vine_exterior_clinging_zero_penetration_fast_and_valid(self):
        pillar = ((-0.4, -0.4, 0.0), (0.4, 0.4, 3.2))
        vine = sg.generate_climbing_vine(pillar, strands=4, wraps=2.5, radius=0.025, leaf_count=24, seed=3, name="ArchIvy")
        self.assertTrue(vine["ok"])
        self.assertEqual(vine["inward_penetrations"], 0)
        self.assertGreater(vine["min_surface_clearance"], 0.0)
        self.assertEqual(vine["leaf_count"], 24)
        self.assertLess(vine["verts_count"], 2000)
        self.assertGreater(vine["verts_count"], 200)
        self.assertLess(vine["elapsed_ms"], 15.0)

        # Independent vertex-by-vertex check: ZERO vertices inside the pillar interior box!
        bmin, bmax = pillar
        for x, y, z in vine["verts"]:
            inside = (bmin[0] < x < bmax[0]) and (bmin[1] < y < bmax[1]) and (bmin[2] < z < bmax[2])
            self.assertFalse(inside, f"Vine vertex {(x, y, z)} penetrated pillar {pillar}")

        validated = tool_specs.validate_call("angelo_scene_program", {"mode": "APPLY", "operations": vine["operations"]})
        self.assertEqual(len(validated["operations"]), 1)
        self.assertEqual(validated["operations"][0]["kind"], "mesh_from_data")

    def test_prune_foliage_outside_obstacles_vectorized(self):
        # 2 exterior triangles + 1 interior triangle + 1 straddling triangle whose centroid is inside.
        verts = [
            # Exterior tri 0
            [5.0, 5.0, 1.0], [5.4, 5.0, 1.0], [5.2, 5.4, 1.2],
            # Interior tri 1 (inside forbidden box [-1,1]^3)
            [0.0, 0.0, 0.2], [0.2, 0.0, 0.2], [0.1, 0.2, 0.3],
            # Exterior tri 2
            [-5.0, -5.0, 1.0], [-4.6, -5.0, 1.0], [-4.8, -4.6, 1.2],
            # Straddling tri 3 (corners outside, centroid at origin inside box!)
            [-2.0, 0.0, 0.0], [1.0, 1.5, 0.0], [1.0, -1.5, 0.0],
        ]
        faces = [[0, 1, 2], [3, 4, 5], [6, 7, 8], [9, 10, 11]]
        room_box = [((-1.0, -1.0, -1.0), (1.0, 1.0, 1.0))]
        pv, pf = sg.prune_foliage_outside_obstacles(verts, faces, room_box)
        self.assertEqual(len(pf), 2)
        self.assertEqual(len(pv), 6)
        for tri in pf:
            for idx in tri:
                self.assertTrue(0 <= idx < len(pv))
                x, y, z = pv[idx]
                self.assertFalse(-1.0 <= x <= 1.0 and -1.0 <= y <= 1.0 and -1.0 <= z <= 1.0)

        # Also test obstacle pruning integrated directly inside generate_climbing_vine.
        pillar = ((-0.4, -0.4, 0.0), (0.4, 0.4, 3.0))
        window_cutout = {"min": [0.35, -0.6, 1.0], "max": [1.0, 0.6, 2.0]}
        pruned_vine = sg.generate_climbing_vine(pillar, strands=4, wraps=2.5, leaf_count=24, obstacles=[window_cutout])
        for x, y, z in pruned_vine["verts"]:
            self.assertFalse(0.35 <= x <= 1.0 and -0.6 <= y <= 0.6 and 1.0 <= z <= 2.0)
        tool_specs.validate_call("angelo_scene_program", {"mode": "APPLY", "operations": pruned_vine["operations"]})

    def test_ablation_disable_and_trace_telemetry(self):
        env_off = {"ANGELO_MARS_SILVA_GPU": "0"}
        self.assertFalse(sg.is_enabled(env_off))
        self.assertFalse(perf_flags.mars_silva_gpu(env_off))
        with self.assertRaises(sg.SilvaGpuDisabledError):
            sg.plan_scene_aware_grove("English Oak", 4, ((-5, -5, 0), (5, 5, 0)), environ=env_off)
        with self.assertRaises(sg.SilvaGpuDisabledError):
            sg.generate_climbing_vine(((-0.5, -0.5, 0), (0.5, 0.5, 2.0)), environ=env_off)
        v_in, f_in = [[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.1, 0.0]], [[0, 1, 2]]
        self.assertEqual(sg.prune_foliage_outside_obstacles(v_in, f_in, [((-1, -1, -1), (1, 1, 1))], environ=env_off), (v_in, f_in))

        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "silva_trace.jsonl"
            env_on = {"ANGELO_MARS_SILVA_GPU": "1", "ANGELO_TRACE_LOG": str(log), "ANGELO_TRACE_TELEMETRY": "1"}
            sg.plan_scene_aware_grove("English Oak", 4, ((-8, -8, 0), (8, 8, 0)), scene_target=SCENE, environ=env_on)
            sg.generate_climbing_vine(((-0.3, -0.3, 0), (0.3, 0.3, 2.5)), environ=env_on)
            events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
            tools = {ev.get("tool") for ev in events if ev.get("stage") == "mars_silva_gpu"}
            self.assertEqual(tools, {"plan_scene_aware_grove", "generate_climbing_vine"})


if __name__ == "__main__":
    unittest.main()
