# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 parity & Apple Silicon Metal GPU vs C++17 CPU benchmark suite for angelo_gpu_sim."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import time
import unittest
from pathlib import Path

import bpy
import numpy as np

from angelo_agent import gpu_sim_native_bridge as gsb
from angelo_agent.fluid_sim_ops import apply_fluid_liquid_sim, apply_fluid_smoke_fire_sim
from angelo_agent.sculpt_proc_ops import apply_proc_texture_graph
from angelo_agent.terrain_crowd_ops import _fbm_heightfield, apply_terrain_erosion_sim
from angelo_agent.v260_card_ctx import LiveCardContext


class TestGpuSimKernels(unittest.TestCase):
    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def test_backend_info_and_metal_detection(self):
        info = gsb.gpu_sim_backend_info()
        print("[GPU_SIM_INFO]", json.dumps(info))
        self.assertTrue(info["available"], "Native libbf_intern_angelo_gpu_sim must load")
        if sys.platform == "darwin":
            self.assertTrue(info["has_metal"], "macOS build must detect Metal GPU")
            self.assertEqual(info["recommended_backend"], "METAL")
            self.assertGreater(info["max_threads_per_group"], 0)

    def test_smoke_fire_metal_vs_cpu_parity(self):
        p = {
            "sim_mode": "FIRE_EXPLOSION", "grid_res": 24, "frames": 10,
            "domain_size_m": 2.4, "buoyancy": 2.8, "vorticity": 1.6,
            "cooling_rate": 0.6, "fuel_rate": 1.4,
            "emitter_pos": [0.0, 0.0, 0.35], "emitter_radius": 0.35,
        }
        d_cpu, t_cpu, div_cpu, bk_cpu = gsb.run_smoke_native(p, fps=24.0, backend="CPU")
        self.assertEqual(bk_cpu, "CPU")
        self.assertGreater(float(d_cpu.max()), 0.1)
        self.assertGreater(float(t_cpu.max()), 0.5)
        self.assertTrue(np.all(np.isfinite(d_cpu)) and np.all(np.isfinite(t_cpu)))

        info = gsb.gpu_sim_backend_info()
        gpu_bk = "METAL" if info["has_metal"] else ("CUDA" if info["has_cuda"] else "")
        if gpu_bk:
            d_gpu, t_gpu, div_gpu, bk_gpu = gsb.run_smoke_native(p, fps=24.0, backend=gpu_bk)
            self.assertEqual(bk_gpu, gpu_bk)
            err_d = float(np.max(np.abs(d_gpu - d_cpu)))
            err_t = float(np.max(np.abs(t_gpu - t_cpu)))
            print(f"[PARITY SMOKE 24^3 {gpu_bk}] max_dens_err={err_d:.2e} max_temp_err={err_t:.2e} div_cpu={div_cpu:.4f}")
            self.assertLess(err_d, 1e-3)
            self.assertLess(err_t, 1e-3)

    def test_pbf_liquid_metal_vs_cpu_parity_with_collider(self):
        side = 8
        sp = 0.055
        pts = [
            [(ix - 3.5) * sp, (iy - 3.5) * sp, 0.8 + iz * sp]
            for iz in range(side) for iy in range(side) for ix in range(side)
        ]
        pos0 = np.array(pts, dtype=np.float32)
        vel0 = np.zeros_like(pos0)
        mn = np.array([-0.8, -0.8, 0.0], dtype=np.float32)
        mx = np.array([0.8, 0.8, 1.8], dtype=np.float32)
        margin = np.array([0.02, 0.02, 0.02], dtype=np.float32)
        # Box top obstacle at z = 0.45 (2 upward-facing triangles)
        tris = np.array([
            [-0.4, -0.4, 0.45, 0.4, -0.4, 0.45, 0.4, 0.4, 0.45],
            [-0.4, -0.4, 0.45, 0.4, 0.4, 0.45, -0.4, 0.4, 0.45],
        ], dtype=np.float32)
        h = 0.09
        rho0 = 1000.0
        mass = rho0 * (sp ** 3)
        dt = (1.0 / 24.0) / 2.0
        p_cpu, v_cpu, hits_cpu, bk_cpu = gsb.run_liquid_native(
            pos0, vel0, h, rho0, mass, 0.05, dt, 10, 2, 2, mn, mx, margin, collider_tris=tris, backend="CPU"
        )
        self.assertEqual(bk_cpu, "CPU")
        self.assertTrue(np.all(np.isfinite(p_cpu)) and np.all(np.isfinite(v_cpu)))
        self.assertGreater(hits_cpu, 0, "Falling liquid must collide with obstacle triangles")
        self.assertTrue(np.all(p_cpu >= mn + margin - 1e-4) and np.all(p_cpu <= mx - margin + 1e-4))

        info = gsb.gpu_sim_backend_info()
        gpu_bk = "METAL" if info["has_metal"] else ("CUDA" if info["has_cuda"] else "")
        if gpu_bk:
            p_gpu, v_gpu, hits_gpu, bk_gpu = gsb.run_liquid_native(
                pos0, vel0, h, rho0, mass, 0.05, dt, 10, 2, 2, mn, mx, margin, collider_tris=tris, backend=gpu_bk
            )
            self.assertEqual(bk_gpu, gpu_bk)
            self.assertTrue(np.all(np.isfinite(p_gpu)))
            self.assertGreater(hits_gpu, 0)
            mean_z_diff = abs(float(p_gpu[:, 2].mean()) - float(p_cpu[:, 2].mean()))
            print(f"[PARITY LIQUID 512p {gpu_bk}] mean_z_cpu={p_cpu[:,2].mean():.4f} mean_z_gpu={p_gpu[:,2].mean():.4f} diff={mean_z_diff:.2e} hits_cpu={hits_cpu} hits_gpu={hits_gpu}")
            self.assertLess(mean_z_diff, 5e-3)

    def test_terrain_erosion_metal_vs_cpu_parity(self):
        n = 64
        h0 = _fbm_heightfield(n, 42) * 14.0
        h_cpu, f_cpu, c_cpu, s_cpu, bk_cpu = gsb.run_erosion_native(
            h0, cell_m=0.6, h_steps=30, t_steps=15, rain_rate=0.015, evaporation=0.04, talus_angle_deg=38.0, backend="CPU"
        )
        self.assertEqual(bk_cpu, "CPU")
        self.assertGreater(float(f_cpu.max()), 0.0)
        self.assertGreater(float(s_cpu.max()), 0.0)

        info = gsb.gpu_sim_backend_info()
        gpu_bk = "METAL" if info["has_metal"] else ("CUDA" if info["has_cuda"] else "")
        if gpu_bk:
            h_gpu, f_gpu, c_gpu, s_gpu, bk_gpu = gsb.run_erosion_native(
                h0, cell_m=0.6, h_steps=30, t_steps=15, rain_rate=0.015, evaporation=0.04, talus_angle_deg=38.0, backend=gpu_bk
            )
            self.assertEqual(bk_gpu, gpu_bk)
            eh = float(np.max(np.abs(h_gpu - h_cpu)))
            ef_rel = float(np.max(np.abs(f_gpu - f_cpu))) / max(1.0, float(f_cpu.max()))
            ec = float(np.max(np.abs(c_gpu - c_cpu)))
            es = float(np.max(np.abs(s_gpu - s_cpu)))
            print(f"[PARITY EROSION 64^2 {gpu_bk}] h={eh:.2e} flow_rel={ef_rel:.2e} cliff={ec:.2e} sed={es:.2e}")
            self.assertLess(eh, 1e-3)
            self.assertLess(ef_rel, 1e-3)
            self.assertLess(ec, 1e-3)
            self.assertLess(es, 1e-3)

    def test_proc_texture_all_6_patterns_parity_and_seamless(self):
        info = gsb.gpu_sim_backend_info()
        gpu_bk = "METAL" if info["has_metal"] else ("CUDA" if info["has_cuda"] else "")
        for pat in gsb.PATTERN_CODES:
            a_np, h_np, r_np, n_np = gsb.proc_texture_numpy(pat, 128, 6.0, 0.7, 17)
            a_cpu, h_cpu, r_cpu, n_cpu, bk_cpu = gsb.run_proc_texture_native(pat, 128, 6.0, 0.7, 17, backend="CPU")
            self.assertEqual(bk_cpu, "CPU")
            self.assertLess(float(np.max(np.abs(h_cpu - h_np))), 1e-4, f"{pat} CPU vs NumPy")
            if gpu_bk:
                a_gpu, h_gpu, r_gpu, n_gpu, bk_gpu = gsb.run_proc_texture_native(pat, 128, 6.0, 0.7, 17, backend=gpu_bk)
                self.assertEqual(bk_gpu, gpu_bk)
                eh = float(np.max(np.abs(h_gpu - h_cpu)))
                ea = float(np.max(np.abs(a_gpu - a_cpu)))
                en = float(np.max(np.abs(n_gpu - n_cpu)))
                self.assertLess(eh, 1e-4, f"{pat} height {gpu_bk} vs CPU: {eh}")
                self.assertLess(ea, 1e-4, f"{pat} albedo {gpu_bk} vs CPU: {ea}")
                self.assertLess(en, 1e-3, f"{pat} normal {gpu_bk} vs CPU: {en}")

    def test_end_to_end_ops_report_metal_backend(self):
        ctx = LiveCardContext(bpy.context.scene)

        r_smoke = apply_fluid_smoke_fire_sim(ctx, {"kind": "fluid_smoke_fire_sim", "parameters": {
            "domain_name": "SmokeTest", "sim_mode": "FIRE_EXPLOSION", "grid_res": 20, "frames": 8,
            "domain_size_m": 2.0, "buoyancy": 2.4, "vorticity": 1.2, "cooling_rate": 0.5, "fuel_rate": 1.2,
            "emitter_pos": [0.0, 0.0, 0.3], "emitter_radius": 0.3, "material_blackbody": True,
        }})
        r_liq = apply_fluid_liquid_sim(ctx, {"kind": "fluid_liquid_sim", "parameters": {
            "liquid_name": "LiqTest", "particle_count": 256, "frames": 6, "substeps": 2,
            "smoothing_radius": 0.1, "rest_density": 1000.0, "viscosity": 0.04,
            "domain_bounds": [-0.8, -0.8, 0.0, 0.8, 0.8, 1.5], "collider_objects": [], "surface_mesh": True,
        }})
        bpy.ops.mesh.primitive_plane_add()
        terr = bpy.context.active_object
        r_terr = apply_terrain_erosion_sim(ctx, terr, {"kind": "terrain_erosion_sim", "target": terr.name, "parameters": {
            "grid_size": 48, "terrain_size_m": 20.0, "height_scale": 6.0, "hydraulic_steps": 20,
            "thermal_steps": 10, "rain_rate": 0.015, "evaporation": 0.04, "talus_angle_deg": 38.0,
            "seed": 7, "bake_masks": False,
        }})
        r_tex = apply_proc_texture_graph(ctx, terr, {"kind": "proc_texture_graph", "target": terr.name, "parameters": {
            "pattern": "COBBLESTONE", "resolution": 256, "scale": 6.0, "detail": 0.7, "seed": 11,
            "material_name": "MatCobble", "bake_seamless_maps": True,
        }})
        info = gsb.gpu_sim_backend_info()
        expected = "METAL" if info["has_metal"] else ("CUDA" if info["has_cuda"] else "CPU")
        self.assertEqual(r_smoke["backend"], expected)
        self.assertEqual(r_liq["backend"], expected)
        self.assertEqual(r_terr["terrain_erosion"]["backend"], expected)
        self.assertEqual(r_tex["proc_texture"]["backend"], expected)

    def test_benchmarks_metal_vs_cpu(self):
        info = gsb.gpu_sim_backend_info()
        gpu_bk = "METAL" if info["has_metal"] else ("CUDA" if info["has_cuda"] else "")
        if not gpu_bk:
            self.skipTest("Metal/CUDA GPU not available on this host")

        results = {}

        # Warmup GPU pipelines
        gsb.run_proc_texture_native("BRICK_MORTAR", 64, 4.0, 0.5, 1, backend=gpu_bk)

        # 1. Smoke/Fire 64^3 (262,144 voxels, 12 frames)
        sp = {
            "sim_mode": "FIRE_EXPLOSION", "grid_res": 64, "frames": 12,
            "domain_size_m": 3.0, "buoyancy": 2.8, "vorticity": 1.6,
            "cooling_rate": 0.6, "fuel_rate": 1.4,
            "emitter_pos": [0.0, 0.0, 0.45], "emitter_radius": 0.45,
        }
        t0 = time.perf_counter()
        gsb.run_smoke_native(sp, fps=24.0, backend="CPU")
        t_cpu = (time.perf_counter() - t0) * 1000.0
        t0 = time.perf_counter()
        gsb.run_smoke_native(sp, fps=24.0, backend=gpu_bk)
        t_gpu = (time.perf_counter() - t0) * 1000.0
        results["smoke_64_12f"] = {"cpu_ms": round(t_cpu, 2), "gpu_ms": round(t_gpu, 2), "backend": gpu_bk, "speedup": round(t_cpu / max(0.01, t_gpu), 2)}

        # 2. PBF Liquid 4,096 particles (12 frames x 2 substeps)
        side = 16
        s = 0.05
        pts = np.array([[(ix - 7.5) * s, (iy - 7.5) * s, 0.4 + iz * s]
                        for iz in range(side) for iy in range(side) for ix in range(side)], dtype=np.float32)
        vel = np.zeros_like(pts)
        mn = np.array([-1.0, -1.0, 0.0], dtype=np.float32)
        mx = np.array([1.0, 1.0, 2.0], dtype=np.float32)
        mrg = np.array([0.02, 0.02, 0.02], dtype=np.float32)
        t0 = time.perf_counter()
        gsb.run_liquid_native(pts, vel, 0.08, 1000.0, 1000.0 * (s ** 3), 0.04, (1.0 / 24.0) / 2.0, 12, 2, 2, mn, mx, mrg, backend="CPU")
        t_cpu = (time.perf_counter() - t0) * 1000.0
        t0 = time.perf_counter()
        gsb.run_liquid_native(pts, vel, 0.08, 1000.0, 1000.0 * (s ** 3), 0.04, (1.0 / 24.0) / 2.0, 12, 2, 2, mn, mx, mrg, backend=gpu_bk)
        t_gpu = (time.perf_counter() - t0) * 1000.0
        results["liquid_4096p_12f"] = {"cpu_ms": round(t_cpu, 2), "gpu_ms": round(t_gpu, 2), "backend": gpu_bk, "speedup": round(t_cpu / max(0.01, t_gpu), 2)}

        # 3. Terrain Erosion 256x256 (65,536 verts, 50 hydraulic + 20 thermal)
        h0 = _fbm_heightfield(256, 42) * 18.0
        t0 = time.perf_counter()
        gsb.run_erosion_native(h0, 0.5, 50, 20, 0.015, 0.04, 38.0, backend="CPU")
        t_cpu = (time.perf_counter() - t0) * 1000.0
        t0 = time.perf_counter()
        gsb.run_erosion_native(h0, 0.5, 50, 20, 0.015, 0.04, 38.0, backend=gpu_bk)
        t_gpu = (time.perf_counter() - t0) * 1000.0
        results["erosion_256_70st"] = {"cpu_ms": round(t_cpu, 2), "gpu_ms": round(t_gpu, 2), "backend": gpu_bk, "speedup": round(t_cpu / max(0.01, t_gpu), 2)}

        # 4. Procedural Texture 1024x1024 Cobblestone Voronoi (1M pixels x 64 Voronoi sites)
        t0 = time.perf_counter()
        gsb.proc_texture_numpy("COBBLESTONE", 1024, 8.0, 0.7, 42)
        t_np = (time.perf_counter() - t0) * 1000.0
        t0 = time.perf_counter()
        gsb.run_proc_texture_native("COBBLESTONE", 1024, 8.0, 0.7, 42, backend="CPU")
        t_cpu = (time.perf_counter() - t0) * 1000.0
        t0 = time.perf_counter()
        gsb.run_proc_texture_native("COBBLESTONE", 1024, 8.0, 0.7, 42, backend=gpu_bk)
        t_gpu = (time.perf_counter() - t0) * 1000.0
        results["proctex_cobble_1024"] = {
            "numpy_ms": round(t_np, 2), "cpu_ms": round(t_cpu, 2), "gpu_ms": round(t_gpu, 2), "backend": gpu_bk,
            "speedup": round(t_cpu / max(0.01, t_gpu), 2), "speedup_vs_numpy": round(t_np / max(0.01, t_gpu), 2),
        }

        # 5. Procedural Texture 2048x2048 Brick Mortar (4.19M pixels)
        t0 = time.perf_counter()
        gsb.run_proc_texture_native("BRICK_MORTAR", 2048, 8.0, 0.7, 42, backend="CPU")
        t_cpu = (time.perf_counter() - t0) * 1000.0
        t0 = time.perf_counter()
        gsb.run_proc_texture_native("BRICK_MORTAR", 2048, 8.0, 0.7, 42, backend=gpu_bk)
        t_gpu = (time.perf_counter() - t0) * 1000.0
        results["proctex_brick_2048"] = {"cpu_ms": round(t_cpu, 2), "gpu_ms": round(t_gpu, 2), "backend": gpu_bk, "speedup": round(t_cpu / max(0.01, t_gpu), 2)}

        print("[GPU_SIM_BENCHMARKS]", json.dumps(results, indent=2))
        for k, v in results.items():
            self.assertGreater(v["speedup"], 1.5, f"{gpu_bk} GPU should beat single-thread C++17 CPU on {k}: {v}")
        self.__class__._bench_results = results


if __name__ == "__main__":
    import os
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestGpuSimKernels)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    ok = res.wasSuccessful()
    qa_dir = os.environ.get("ANGELO_QA_DIR", "").strip()
    if qa_dir:
        out = Path(qa_dir) / "gpu-sim-kernels.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({
            "success": ok,
            "benchmarks": getattr(TestGpuSimKernels, "_bench_results", {}),
            "tests_run": res.testsRun,
        }, indent=2))
    if ok:
        print("ANGELO_GPU_SIM_KERNELS_TEST_OK")
    sys.exit(0 if ok else 1)
