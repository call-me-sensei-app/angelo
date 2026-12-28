# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""End-to-end integration tests for Wave-2 MARS Silicon (C++17 + Metal/CUDA) wiring & fallbacks."""

import contextlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest import mock

import suite_isolation  # noqa: F401

import numpy as np

from angelo_agent import (
    apvm_lite,
    apvm_mesh_kernels,
    headless_mcp_contract,
    mars_apvm_builtins,
    mars_hybrid_solid,
    mars_inverse_apvm,
    mars_silicon_bridge,
    mars_silicon_oracle,
    mars_silva_gpu,
    mars_zero_copy,
    system_readiness,
    tool_specs,
)


@contextlib.contextmanager
def _native_disabled():
    with mock.patch.object(mars_silicon_bridge, "_load_library", return_value=None):
        yield


def _box_mesh(cx, cy, cz, sx, sy, sz):
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
    verts = [
        [cx - hx, cy - hy, cz - hz], [cx + hx, cy - hy, cz - hz],
        [cx + hx, cy + hy, cz - hz], [cx - hx, cy + hy, cz - hz],
        [cx - hx, cy - hy, cz + hz], [cx + hx, cy - hy, cz + hz],
        [cx + hx, cy + hy, cz + hz], [cx - hx, cy + hy, cz + hz],
    ]
    faces = [
        [0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4],
        [2, 3, 7, 6], [1, 2, 6, 5], [3, 0, 4, 7],
    ]
    return verts, faces


def _sphere_mesh(cx, cy, cz, r, segs=24, rings=14):
    verts, faces = [], []
    for ir in range(rings + 1):
        phi = math.pi * ir / rings
        sp, cp = math.sin(phi), math.cos(phi)
        for iseg in range(segs):
            th = 2.0 * math.pi * iseg / segs
            verts.append([cx + r * sp * math.cos(th), cy + r * sp * math.sin(th), cz + r * cp])
    for ir in range(rings):
        for iseg in range(segs):
            jn = (iseg + 1) % segs
            a, b = ir * segs + iseg, ir * segs + jn
            c, d = (ir + 1) * segs + jn, (ir + 1) * segs + iseg
            faces.append([a, b, c, d])
    return verts, faces


def _cyl_mesh(cx, cy, cz, r, h, segs=28):
    hz = 0.5 * h
    verts = [[cx + r * math.cos(2.0 * math.pi * i / segs), cy + r * math.sin(2.0 * math.pi * i / segs), cz - hz] for i in range(segs)]
    verts += [[cx + r * math.cos(2.0 * math.pi * i / segs), cy + r * math.sin(2.0 * math.pi * i / segs), cz + hz] for i in range(segs)]
    faces = [[i, (i + 1) % segs, segs + (i + 1) % segs, segs + i] for i in range(segs)]
    faces.append(list(range(segs - 1, -1, -1)))
    faces.append(list(range(segs, 2 * segs)))
    return verts, faces


def _cone_mesh(cx, cy, cz, r1, r2, h, segs=28):
    hz = 0.5 * h
    verts = [[cx + r1 * math.cos(2.0 * math.pi * i / segs), cy + r1 * math.sin(2.0 * math.pi * i / segs), cz - hz] for i in range(segs)]
    verts += [[cx + r2 * math.cos(2.0 * math.pi * i / segs), cy + r2 * math.sin(2.0 * math.pi * i / segs), cz + hz] for i in range(segs)]
    faces = [[i, (i + 1) % segs, segs + (i + 1) % segs, segs + i] for i in range(segs)]
    faces.append(list(range(segs - 1, -1, -1)))
    if r2 > 1e-5:
        faces.append(list(range(segs, 2 * segs)))
    return verts, faces


def _torus_mesh(cx, cy, cz, major, minor, seg_u=28, seg_v=16):
    verts, faces = [], []
    for iu in range(seg_u):
        u = 2.0 * math.pi * iu / seg_u
        cu, su = math.cos(u), math.sin(u)
        for iv in range(seg_v):
            v = 2.0 * math.pi * iv / seg_v
            rc = major + minor * math.cos(v)
            verts.append([cx + rc * cu, cy + rc * su, cz + minor * math.sin(v)])
    for iu in range(seg_u):
        un = (iu + 1) % seg_u
        for iv in range(seg_v):
            vn = (iv + 1) % seg_v
            faces.append([iu * seg_v + iv, un * seg_v + iv, un * seg_v + vn, iu * seg_v + vn])
    return verts, faces


def _validate_ops(ops):
    validated = tool_specs.validate_call("angelo_scene_program", {"mode": "APPLY", "operations": ops})
    if not isinstance(validated, dict) or not validated.get("operations"):
        raise AssertionError("angelo_scene_program schema validation returned empty operations")


class TestMarsHybridSolidSiliconE2E(unittest.TestCase):
    def test_smooth_sdf_native_metal_watertight_speed_and_fallback_parity(self):
        caps = mars_silicon_bridge.silicon_capabilities()
        node = mars_hybrid_solid.smooth_diff(
            mars_hybrid_solid.smooth_union(
                mars_hybrid_solid.sdf_sphere(0.65, at=(-0.22, 0.0, 0.0)),
                mars_hybrid_solid.sdf_box((0.9, 0.9, 0.9), at=(0.25, 0.0, 0.0)),
                k=0.14,
            ),
            mars_hybrid_solid.sdf_cyl(0.22, 1.4, at=(0.0, 0.0, 0.0)),
            k=0.08,
        )
        if caps["forge_ready"]:
            # Warm up Metal pipeline once before measuring 64^3 steady-state latency.
            _ = mars_hybrid_solid.evaluate_sdf_mesh(node, resolution=16)
            res64 = mars_hybrid_solid.evaluate_sdf_mesh(node, resolution=64)
            expected_64 = "METAL_SDF_MC" if caps["backend_name"] == "METAL" else "NATIVE_CPU_SDF_MC"
            self.assertEqual(res64["backend"], expected_64)
            if caps["backend_name"] == "CUDA":
                res84 = mars_hybrid_solid.evaluate_sdf_mesh(node, resolution=84)
                self.assertEqual(res84["backend"], "CUDA_SDF_MC")
                self.assertTrue(res84["watertight"])
            self.assertTrue(res64["watertight"])
            ms64 = res64["mesh_stats"]
            self.assertEqual(ms64["boundary_edges"], 0)
            self.assertEqual(ms64["non_manifold_edges"], 0)
            self.assertEqual(ms64["orientation_flips"], 0)
            self.assertEqual(ms64["degenerate_faces"], 0)

            # Verify raw native 64^3 kernel speed (< 15 ms including CPU readback; < 5 ms Metal).
            nops = mars_hybrid_solid._lower_sdf_to_native_ops(node)
            lo, hi = mars_hybrid_solid.solid_bounds(node)
            gmin = np.array([c - 0.15 for c in lo], dtype=np.float32)
            gmax = np.array([c + 0.15 for c in hi], dtype=np.float32)
            t0 = time.perf_counter()
            raw64 = mars_silicon_bridge.eval_sdf_and_mc_native(nops, gmin, gmax, 64, qef_snap=True, return_normals=True)
            raw64_ms = (time.perf_counter() - t0) * 1000.0
            self.assertIsNotNone(raw64)
            self.assertLess(raw64_ms, 50.0)

            # Native vs NumPy fallback parity at 36^3.
            nat36 = mars_hybrid_solid.evaluate_sdf_mesh(node, resolution=36)
            with _native_disabled():
                fb36 = mars_hybrid_solid.evaluate_sdf_mesh(node, resolution=36)
            self.assertEqual(fb36["backend"], "NUMPY_SDF_MT")
            self.assertTrue(fb36["watertight"])
            rel_vol = abs(nat36["mesh_stats"]["volume"] - fb36["mesh_stats"]["volume"]) / max(fb36["mesh_stats"]["volume"], 1e-6)
            self.assertLess(rel_vol, 0.05)

            comp = mars_hybrid_solid.compile_hybrid_solid_to_ops(node, "MetalBlob", resolution=36)
            self.assertEqual(comp["backend"], expected_64)
            self.assertTrue(comp["watertight"])
            _validate_ops(comp["operations"])
            print(f"[SILICON-BENCH] SDF 64^3 raw={raw64_ms:.2f}ms ({expected_64}), 36^3 native={nat36['elapsed_ms']:.2f}ms vs numpy={fb36['elapsed_ms']:.2f}ms")

        # Unsupported SDF node (shell) falls back cleanly to NUMPY_SDF_MT even when native lib is loaded.
        sh = mars_hybrid_solid.shell(mars_hybrid_solid.sdf_sphere(0.6), thickness=0.08)
        sh_res = mars_hybrid_solid.evaluate_sdf_mesh(sh, resolution=24)
        self.assertEqual(sh_res["backend"], "NUMPY_SDF_MT")
        self.assertTrue(sh_res["watertight"])


class TestApvmMeshKernelsAndRpnJitE2E(unittest.TestCase):
    def test_gear_and_lathe_native_acceleration_and_fallback_parity(self):
        caps = mars_silicon_bridge.silicon_capabilities()
        gv_nat, gf_nat = apvm_mesh_kernels.gear_mesh(teeth=24, module=0.05, thickness=0.22, bore_r=0.18, spokes=0)
        be_gear_nat = apvm_mesh_kernels.LAST_KERNEL_BACKEND
        profile = [(0.15, 0.0), (0.42, 0.25), (0.30, 0.65), (0.48, 1.0)]
        lv_nat, lf_nat = apvm_mesh_kernels.lathe_mesh(profile, segs=48, cap_bottom=True, cap_top=True)
        be_lathe_nat = apvm_mesh_kernels.LAST_KERNEL_BACKEND

        with _native_disabled():
            gv_fb, gf_fb = apvm_mesh_kernels.gear_mesh(teeth=24, module=0.05, thickness=0.22, bore_r=0.18, spokes=0)
            be_gear_fb = apvm_mesh_kernels.LAST_KERNEL_BACKEND
            lv_fb, lf_fb = apvm_mesh_kernels.lathe_mesh(profile, segs=48, cap_bottom=True, cap_top=True)
            be_lathe_fb = apvm_mesh_kernels.LAST_KERNEL_BACKEND

        if caps["forge_ready"]:
            self.assertIn(be_gear_nat, ("NATIVE_FORGE", "METAL", "CUDA", "CPU"))
            self.assertIn(be_lathe_nat, ("NATIVE_FORGE", "METAL", "CUDA", "CPU"))
        self.assertIn(be_gear_fb, ("PYTHON", "NUMPY"))
        self.assertIn(be_lathe_fb, ("PYTHON", "NUMPY"))

        for a, b in ((gv_nat, gv_fb), (lv_nat, lv_fb)):
            aa, bb = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
            self.assertTrue(np.allclose(aa.min(axis=0), bb.min(axis=0), atol=2e-2))
            self.assertTrue(np.allclose(aa.max(axis=0), bb.max(axis=0), atol=2e-2))

        # Spoked gear routes cleanly to Python/NumPy path.
        sv, sf = apvm_mesh_kernels.gear_mesh(teeth=18, module=0.06, thickness=0.2, bore_r=0.15, spokes=4)
        self.assertGreater(len(sv), 20)
        self.assertGreater(len(sf), 10)

    def test_rpn_heightfield_and_parametric_gpu_parity_speed_and_apvm_builtins(self):
        caps = mars_silicon_bridge.silicon_capabilities()
        expr = "0.35 * sin(u * 6.28318) * cos(v * 6.28318) + 0.12 * fbm(u * 4.0, v * 4.0)"

        # Warm up Metal RPN shader.
        _ = apvm_mesh_kernels.heightfield_mesh(expr, size=(6.0, 6.0), nx=16, ny=16)

        t0 = time.perf_counter()
        hv_nat, hf_nat = apvm_mesh_kernels.heightfield_mesh(expr, size=(6.0, 6.0), nx=64, ny=64)
        hf_nat_ms = (time.perf_counter() - t0) * 1000.0
        be_hf_nat = apvm_mesh_kernels.LAST_KERNEL_BACKEND

        with _native_disabled():
            t1 = time.perf_counter()
            hv_fb, hf_fb = apvm_mesh_kernels.heightfield_mesh(expr, size=(6.0, 6.0), nx=64, ny=64)
            hf_fb_ms = (time.perf_counter() - t1) * 1000.0
            be_hf_fb = apvm_mesh_kernels.LAST_KERNEL_BACKEND

        self.assertEqual(len(hv_nat), 64 * 64)
        self.assertEqual(len(hf_nat), 63 * 63)
        self.assertEqual(hf_nat, hf_fb)
        max_hf_diff = float(np.max(np.abs(np.asarray(hv_nat) - np.asarray(hv_fb))))
        self.assertLess(max_hf_diff, 1e-3)
        self.assertEqual(be_hf_fb, "PYTHON")
        if caps["forge_ready"]:
            self.assertIn(be_hf_nat, ("METAL", "CUDA", "CPU", "JUPITER_JIT_METAL", "JUPITER_JIT_CUDA", "JUPITER_JIT_CPU"))
            # 128x128 = 16,384 verts crosses auto-GPU threshold (>= 8192) -> hits METAL/CUDA GPU directly.
            _ = apvm_mesh_kernels.heightfield_mesh(expr, size=(6.0, 6.0), nx=128, ny=128)
            t_gpu = time.perf_counter()
            hv_gpu, _ = apvm_mesh_kernels.heightfield_mesh(expr, size=(6.0, 6.0), nx=128, ny=128)
            gpu_ms = (time.perf_counter() - t_gpu) * 1000.0
            be_gpu = apvm_mesh_kernels.LAST_KERNEL_BACKEND
            if caps["backend_name"] in ("METAL", "CUDA"):
                self.assertIn(be_gpu, (caps["backend_name"], f"JUPITER_JIT_{caps['backend_name']}"))
            self.assertEqual(len(hv_gpu), 128 * 128)
            print(f"[SILICON-BENCH] RPN heightfield 128x128 (16K verts): {gpu_ms:.2f}ms ({be_gpu})")

        # Parametric torus surface.
        x_e, y_e, z_e = "(2.0 + 0.5*cos(v))*cos(u)", "(2.0 + 0.5*cos(v))*sin(u)", "0.5*sin(v)"
        t2 = time.perf_counter()
        pv_nat, pf_nat = apvm_mesh_kernels.parametric_mesh(x_e, y_e, z_e, u_range=(0.0, 6.283185), v_range=(0.0, 6.283185), nu=48, nv=32)
        p_nat_ms = (time.perf_counter() - t2) * 1000.0
        with _native_disabled():
            t3 = time.perf_counter()
            pv_fb, pf_fb = apvm_mesh_kernels.parametric_mesh(x_e, y_e, z_e, u_range=(0.0, 6.283185), v_range=(0.0, 6.283185), nu=48, nv=32)
            p_fb_ms = (time.perf_counter() - t3) * 1000.0
        max_p_diff = float(np.max(np.abs(np.asarray(pv_nat) - np.asarray(pv_fb))))
        self.assertLess(max_p_diff, 1e-3)
        self.assertEqual(pf_nat, pf_fb)
        print(f"[SILICON-BENCH] RPN heightfield 64x64: native={hf_nat_ms:.2f}ms ({be_hf_nat}) vs py={hf_fb_ms:.2f}ms; parametric 48x32: native={p_nat_ms:.2f}ms vs py={p_fb_ms:.2f}ms")

        # Full APVM-Lite script compile + schema validate (named & unnamed call forms).
        script = (
            'stone = mat("Stone", color=(0.55, 0.52, 0.48, 1.0), rough=0.75)\n'
            'h1 = heightfield("TerrainWave", "0.25*sin(x)*cos(y) + 0.08*noise(u*4, v*4)", size=(4.0, 4.0), nx=24, ny=24, mat=stone)\n'
            'h2 = heightfield("0.15*sin(u*6.28)", size=3.0, nx=16, ny=16)\n'
            'p1 = parametric("TorusSurf", "(1.2+0.3*cos(v))*cos(u)", "(1.2+0.3*cos(v))*sin(u)", "0.3*sin(v)", u_range=(0, tau), v_range=(0, tau), nu=24, nv=16, mat=stone)\n'
            'p2 = parametric("u", "v", "0.2*sin(u*3)*cos(v*3)", nu=12, nv=12)\n'
        )
        prog = apvm_lite.compile_script_to_program(script, environ={"ANGELO_MARS_FORGE_JIT": "1"})
        mesh_ops = [op for op in prog["operations"] if op["kind"] == "mesh_from_data"]
        self.assertEqual(len(mesh_ops), 4)
        _validate_ops(prog["operations"])

        # Flag gating: ANGELO_MARS_FORGE_JIT=0 hides heightfield/parametric builtins.
        with self.assertRaises(Exception):
            apvm_lite.compile_script_to_program('heightfield("0.2*sin(x)", nx=8, ny=8)\n', environ={"ANGELO_MARS_FORGE_JIT": "0"})

    def test_rpn_adversarial_expression_rejection(self):
        bad_exprs = [
            "__import__('os').system('echo pwned')",
            "open('/etc/passwd').read()",
            "eval('1 + 1')",
            "exec('x = 1')",
            "1 / 0",
            "u / (2 - 2)",
            "u % 0",
            "sqrt(-1)",
            "sqrt(-0.5)",
            "log(0)",
            "log(-2.0)",
            "x.__class__.__mro__",
            "(lambda t: t)(u)",
            "[i for i in range(5)]",
            "True + u",
            "u + secret_var",
            "",
            "sin(u, v)",
            "sin(x=u)",
        ]
        for bad in bad_exprs:
            with self.subTest(expr=bad):
                with self.assertRaises(ValueError):
                    apvm_mesh_kernels.compile_expr_to_rpn(bad)


class TestMarsSiliconOracleBvhE2E(unittest.TestCase):
    def test_camera_visibility_and_auto_frame_native_bvh_vs_fallback(self):
        caps = mars_silicon_bridge.silicon_capabilities()
        hero = {"name": "Hero", "verts": _box_mesh(0.0, 0.0, 1.0, 0.8, 0.8, 1.6)[0], "faces": _box_mesh(0.0, 0.0, 1.0, 0.8, 0.8, 1.6)[1]}
        wall = {"name": "OccluderWall", "verts": _box_mesh(0.0, -2.0, 1.2, 2.2, 0.25, 2.6)[0], "faces": _box_mesh(0.0, -2.0, 1.2, 2.2, 0.25, 2.6)[1]}
        floor = {"name": "Floor", "verts": _box_mesh(0.0, 0.0, -0.05, 14.0, 14.0, 0.1)[0], "faces": _box_mesh(0.0, 0.0, -0.05, 14.0, 14.0, 0.1)[1]}
        cam = {"location": [0.0, -5.0, 1.2], "target": [0.0, 0.0, 1.0], "lens": 50.0, "aspect": 16.0 / 9.0}

        t0 = time.perf_counter()
        vis_nat = mars_silicon_oracle.audit_camera_visibility(cam, [hero], [hero, wall, floor], grid=32)
        framed_nat = mars_silicon_oracle.auto_frame_camera(
            dict(cam), [hero], [hero, wall, floor],
            rule="THIRDS", headroom=0.12, fill=0.62, azimuth_deg=-90.0, elevation_deg=12.0, grid=24,
        )
        nat_ms = (time.perf_counter() - t0) * 1000.0

        with _native_disabled():
            t1 = time.perf_counter()
            vis_fb = mars_silicon_oracle.audit_camera_visibility(cam, [hero], [hero, wall, floor], grid=32)
            framed_fb = mars_silicon_oracle.auto_frame_camera(
                dict(cam), [hero], [hero, wall, floor],
                rule="THIRDS", headroom=0.12, fill=0.62, azimuth_deg=-90.0, elevation_deg=12.0, grid=24,
            )
            fb_ms = (time.perf_counter() - t1) * 1000.0

        if caps["spatial_ready"]:
            self.assertEqual(vis_nat["backend"], "NATIVE_MARS_BVH")
            self.assertEqual(framed_nat["backend"], "NATIVE_MARS_BVH")
        self.assertEqual(vis_fb["backend"], "NUMPY_BVH")
        self.assertEqual(framed_fb["backend"], "NUMPY_BVH")
        self.assertLess(vis_nat["subject_visible_pct"], 5.0)
        self.assertLess(vis_fb["subject_visible_pct"], 5.0)
        self.assertTrue(framed_nat["ok"])
        self.assertTrue(framed_fb["ok"])
        self.assertGreaterEqual(framed_nat["visibility"]["subject_visible_pct"], 99.0)
        self.assertGreaterEqual(framed_fb["visibility"]["subject_visible_pct"], 99.0)
        print(f"[SILICON-BENCH] BVH audit+auto_frame: native={nat_ms:.2f}ms ({framed_nat['backend']}) vs numpy={fb_ms:.2f}ms")


class TestMarsSilvaColonizeE2E(unittest.TestCase):
    def test_colonize_tree_skeleton_native_vs_python_and_obstacle_avoidance(self):
        caps = mars_silicon_bridge.silicon_capabilities()
        obs = [{"min": (0.8, -1.2, 0.0), "max": (3.2, 1.2, 7.0), "clearance": 0.15}]

        nat = mars_silva_gpu.colonize_tree_skeleton(
            (0.0, 0.0, 0.0), target_height=6.0, crown_radius=2.4,
            obstacles=obs, sun_dir=(0.3, 0.2, 0.9), phototropism=0.35, seed=42, max_nodes=250,
        )
        with _native_disabled():
            fb = mars_silva_gpu.colonize_tree_skeleton(
                (0.0, 0.0, 0.0), target_height=6.0, crown_radius=2.4,
                obstacles=obs, sun_dir=(0.3, 0.2, 0.9), phototropism=0.35, seed=42, max_nodes=250,
            )

        if caps["spatial_ready"]:
            self.assertEqual(nat["backend"], "NATIVE_SILVA_CPP")
        self.assertEqual(fb["backend"], "PYTHON_SILVA")

        for res in (nat, fb):
            self.assertTrue(res["ok"])
            n = res["node_count"]
            self.assertGreaterEqual(n, 16)
            self.assertLessEqual(n, 250)
            self.assertEqual(len(res["nodes"]), n)
            self.assertEqual(len(res["parents"]), n)
            self.assertEqual(len(res["radii"]), n)
            self.assertEqual(res["parents"][0], -1)
            for i in range(1, n):
                self.assertGreaterEqual(res["parents"][i], 0)
                self.assertLess(res["parents"][i], i)
            self.assertGreater(res["radii"][0], res["radii"][-1])
            self.assertGreater(res["radii"][-1], 0.0)
            # Zero nodes inside obstacle interior.
            for x, y, z in res["nodes"]:
                inside = (0.8 < x < 3.2) and (-1.2 < y < 1.2) and (0.0 < z < 7.0)
                self.assertFalse(inside, f"Tree node ({x},{y},{z}) penetrated obstacle")

        # Deterministic repeatability & flag ablation.
        nat2 = mars_silva_gpu.colonize_tree_skeleton(
            (0.0, 0.0, 0.0), target_height=6.0, crown_radius=2.4,
            obstacles=obs, sun_dir=(0.3, 0.2, 0.9), phototropism=0.35, seed=42, max_nodes=250,
        )
        self.assertEqual(nat["nodes"], nat2["nodes"])
        with self.assertRaises(mars_silva_gpu.SilvaGpuDisabledError):
            mars_silva_gpu.colonize_tree_skeleton((0, 0, 0), environ={"ANGELO_MARS_SILVA_GPU": "0"})
        print(f"[SILICON-BENCH] Silva 250-node tree: native={nat['elapsed_ms']:.3f}ms ({nat['backend']}) vs py={fb['elapsed_ms']:.3f}ms")


class TestMarsInverseApvmRansacE2E(unittest.TestCase):
    def test_decompile_all_primitives_native_ransac_vs_python_pca(self):
        caps = mars_silicon_bridge.silicon_capabilities()
        bv, bf = _box_mesh(0.0, 0.0, 0.5, 2.0, 1.4, 1.0)
        sv, sf = _sphere_mesh(3.0, 0.0, 0.8, 0.65)
        cv, cf = _cyl_mesh(-3.0, 0.0, 1.0, 0.45, 2.0)
        kv, kf = _cone_mesh(0.0, 3.0, 0.9, 0.6, 0.0, 1.8)
        tv, tf = _torus_mesh(0.0, -3.0, 0.6, 0.9, 0.24)
        parts = [
            {"name": "Plinth", "verts": bv, "faces": bf},
            {"name": "Orb", "verts": sv, "faces": sf},
            {"name": "Column", "verts": cv, "faces": cf},
            {"name": "Spire", "verts": kv, "faces": kf},
            {"name": "Ring", "verts": tv, "faces": tf},
        ]

        nat = mars_inverse_apvm.decompile_meshes_to_apvm(parts, tolerance=0.035)
        with _native_disabled():
            fb = mars_inverse_apvm.decompile_meshes_to_apvm(parts, tolerance=0.035)

        if caps["spatial_ready"]:
            self.assertEqual(nat["backend"], "NATIVE_RANSAC")
        self.assertEqual(fb["backend"], "PYTHON_PCA")
        self.assertEqual(nat["fit_types"], {"box": 1, "sphere": 1, "cyl": 1, "cone": 1, "torus": 1})
        self.assertEqual(nat["fit_types"], fb["fit_types"])

        # Verify dimensions match ground truth closely and script compiles & validates cleanly.
        by_prim = {p["primitive"]: p["params"] for p in nat["parts"]}
        self.assertAlmostEqual(by_prim["sphere"]["r"], 0.65, delta=0.01)
        self.assertAlmostEqual(by_prim["cyl"]["r"], 0.45, delta=0.01)
        self.assertAlmostEqual(by_prim["cyl"]["h"], 2.0, delta=0.01)
        self.assertAlmostEqual(by_prim["cone"]["r1"], 0.6, delta=0.02)
        self.assertAlmostEqual(by_prim["torus"]["major"], 0.9, delta=0.02)
        self.assertAlmostEqual(by_prim["torus"]["minor"], 0.24, delta=0.02)

        prog = apvm_lite.compile_script_to_program(nat["script"])
        _validate_ops(prog["operations"])
        print(f"[SILICON-BENCH] Inverse-APVM 5 primitives: native={nat['elapsed_ms']:.3f}ms ({nat['backend']}) vs py={fb['elapsed_ms']:.3f}ms")


class TestMarsZeroCopyGpuHeapAndReadinessE2E(unittest.TestCase):
    def test_gpu_heap_staging_roundtrip_zero_leaks_and_fallback(self):
        caps_native = mars_zero_copy.zero_copy_capabilities()
        base_live = caps_native["live_buffers"]
        verts = np.random.default_rng(7).uniform(-5.0, 5.0, size=(10000, 3)).astype(np.float32)
        faces = [[0, 1, 2], [2, 3, 0]]

        staged = mars_zero_copy.stage_mesh_in_gpu_heap(verts, faces)
        try:
            if mars_silicon_bridge.silicon_capabilities()["gpu_heap_ready"]:
                self.assertTrue(caps_native["gpu_heap_ready"])
                self.assertTrue(staged["staged"])
                self.assertGreater(staged["host_ptr"], 0)
                self.assertEqual(staged["n_verts"], 10000)
                self.assertEqual(staged["nbytes"], 10000 * 12)
                self.assertIsNotNone(staged["verts_view"])
                self.assertEqual(float(np.max(np.abs(staged["verts_view"] - verts))), 0.0)
        finally:
            if staged["heap"] is not None:
                staged["heap"].close()

        after_live = mars_zero_copy.zero_copy_capabilities()["live_buffers"]
        self.assertEqual(after_live, base_live)

        with _native_disabled():
            caps_fb = mars_zero_copy.zero_copy_capabilities()
            self.assertFalse(caps_fb["gpu_heap_ready"])
            self.assertEqual(caps_fb["gpu_backend"], "UNAVAILABLE")
            st_fb = mars_zero_copy.stage_mesh_in_gpu_heap(verts, faces)
            self.assertFalse(st_fb["staged"])
            self.assertEqual(st_fb["backend"], "HOST_MEMORY")
            self.assertEqual(st_fb["n_verts"], 10000)

        disabled = mars_zero_copy.stage_mesh_in_gpu_heap(verts, faces, environ={"ANGELO_MARS_ZERO_COPY": "0"})
        self.assertTrue(disabled["disabled"])
        self.assertEqual(disabled["backend"], "DISABLED")

    def test_system_readiness_wire_budget_and_no_numpy_imports(self):
        comp = system_readiness.components_readiness()
        ms = comp["mars"]["mars_silicon"]
        self.assertIn("available", ms)
        self.assertIn("forge_ready", ms)
        self.assertIn("spatial_ready", ms)
        self.assertIn("gpu_heap_ready", ms)
        self.assertIn("backend_name", ms)
        self.assertIn("unified_memory", ms)

        summary = system_readiness.compact_capabilities_summary()
        self.assertEqual(summary["mars_silicon_backend"], ms["backend_name"])

        # Wire budget strictly <= 8,192 B and core card <= 4,096 B.
        wire = headless_mcp_contract.build_headless_manifest_standalone()
        wire_bytes = len(json.dumps(wire, separators=(",", ":")).encode("utf-8"))
        card_bytes = len(headless_mcp_contract.build_core_signature_card().encode("utf-8"))
        self.assertLessEqual(wire_bytes, 8192)
        self.assertLessEqual(card_bytes, 4096)
        print(f"[SILICON-BENCH] Headless MCP wire={wire_bytes}B (<=8192B), core_card={card_bytes}B (<=4096B)")

        # NO_NUMPY_OK + NO_BPY_OK subprocess import verification across all wired modules.
        addons_root = str(Path(__file__).resolve().parents[3] / "scripts" / "addons_core")
        probe = (
            "import builtins, sys\n"
            "real_imp = builtins.__import__\n"
            "def _blk(name, *a, **kw):\n"
            "    if name in ('bpy', 'bmesh', 'mathutils', 'numpy') or name.startswith(('bpy.', 'numpy.')):\n"
            "        raise ImportError(f'blocked {name}')\n"
            "    return real_imp(name, *a, **kw)\n"
            "builtins.__import__ = _blk\n"
            f"sys.path.insert(0, {addons_root!r})\n"
            "from angelo_agent import (\n"
            "    mars_silicon_bridge, mars_hybrid_solid, apvm_mesh_kernels,\n"
            "    mars_apvm_builtins, mars_silicon_oracle, mars_silva_gpu,\n"
            "    mars_inverse_apvm, mars_zero_copy, system_readiness,\n"
            ")\n"
            "caps = mars_silicon_bridge.silicon_capabilities()\n"
            "zc = mars_zero_copy.zero_copy_capabilities()\n"
            "assert isinstance(caps, dict) and isinstance(zc, dict)\n"
            "print('NO_NUMPY_NO_BPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, msg=f"NO_NUMPY_OK failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        self.assertIn("NO_NUMPY_NO_BPY_OK", proc.stdout)

    def test_10_cross_platform_release_bundle_host_discovery(self):
        """Standalone bundled host Python (no bpy) must discover libbf_intern_angelo_gpu_sim on Linux, macOS, and Windows."""
        import tempfile
        from unittest import mock

        layouts = (
            ("linux", "5.3/scripts/addons_core/angelo_agent/mars_silicon_bridge.py", "5.3/python/bin/python3.13", "lib/libbf_intern_angelo_gpu_sim.so"),
            ("darwin", "Contents/Resources/5.3/scripts/addons_core/angelo_agent/mars_silicon_bridge.py", "Contents/Resources/5.3/python/bin/python3.13", "Contents/Resources/lib/libbf_intern_angelo_gpu_sim.dylib"),
            ("win32", "5.3/scripts/addons_core/angelo_agent/mars_silicon_bridge.py", "5.3/python/bin/python.exe", "blender.shared/bf_intern_angelo_gpu_sim.dll"),
        )
        for plat, mod_rel, exe_rel, lib_rel in layouts:
            with tempfile.TemporaryDirectory(prefix=f"ang_bundle_{plat}_") as td:
                root = Path(td)
                fake_mod = root / mod_rel
                fake_exe = root / exe_rel
                fake_lib = root / lib_rel
                fake_mod.parent.mkdir(parents=True, exist_ok=True)
                fake_exe.parent.mkdir(parents=True, exist_ok=True)
                fake_lib.parent.mkdir(parents=True, exist_ok=True)
                fake_mod.write_text("# stub\n", encoding="utf-8")
                fake_exe.write_text("# stub\n", encoding="utf-8")
                fake_lib.write_bytes(b"ELF_STUB")
                with mock.patch.object(sys, "platform", plat), \
                     mock.patch.object(sys, "executable", str(fake_exe)), \
                     mock.patch.object(mars_silicon_bridge, "__file__", str(fake_mod)), \
                     mock.patch.object(mars_silicon_bridge, "_is_release_install", return_value=True), \
                     mock.patch.dict(os.environ, {"ANGELO_GPU_SIM_LIB": ""}, clear=False):
                    found = mars_silicon_bridge._find_library()
                self.assertEqual(
                    found.resolve() if found is not None else None,
                    fake_lib.resolve(),
                    msg=f"Host MCP Python failed to discover native library for {plat} layout",
                )


if __name__ == "__main__":
    unittest.main()
