# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native unit & parity tests for JUPITER-01 (PHOTON-ADJOINT), JUPITER-02 (NRC + ReSTIR), and JUPITER-03 (GAUSSIAN-HYBRID-PROXY).

Runs cleanly both WITHOUT NumPy (pure-stdlib NO_NUMPY_OK host Python) and WITH NumPy / native silicon.
"""

import ast
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import suite_isolation  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[3]
ADDON_DIR = ROOT / "scripts/addons_core/angelo_agent"
if str(ROOT / "scripts/addons_core") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    apvm_lite,
    jupiter_gaussian_proxy as jgp,
    jupiter_photon_adjoint as jpa,
    jupiter_radiance_cache as jrc,
    jupiter_silicon_bridge as jsb,
)


def _to_list(obj):
    return obj.tolist() if hasattr(obj, "tolist") else obj


def _icosphere_mesh(radius=1.0, rings=10, segs=16):
    """Closed oriented triangle sphere mesh for G-buffer and surfel round-trip tests."""
    verts, tris = [(0.0, 0.0, radius)], []
    for ir in range(1, rings):
        phi = math.pi * ir / rings
        sp, cp = math.sin(phi), math.cos(phi)
        for iseg in range(segs):
            th = 2.0 * math.pi * iseg / segs
            verts.append((radius * sp * math.cos(th), radius * sp * math.sin(th), radius * cp))
    south = len(verts)
    verts.append((0.0, 0.0, -radius))
    for iseg in range(segs):
        jn = (iseg + 1) % segs
        tris.append((0, 1 + iseg, 1 + jn))
    for ir in range(rings - 2):
        r0 = 1 + ir * segs
        r1 = r0 + segs
        for iseg in range(segs):
            jn = (iseg + 1) % segs
            tris.append((r0 + iseg, r1 + iseg, r1 + jn))
            tris.append((r0 + iseg, r1 + jn, r0 + jn))
    last = 1 + (rings - 2) * segs
    for iseg in range(segs):
        jn = (iseg + 1) % segs
        tris.append((last + iseg, south, last + jn))
    return verts, tris


def _box_tri_mesh(size=1.4):
    h = 0.5 * size
    verts = [
        (-h, -h, -h), (h, -h, -h), (h, h, -h), (-h, h, -h),
        (-h, -h, h), (h, -h, h), (h, h, h), (-h, h, h),
    ]
    tris = [
        (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4), (2, 3, 7), (2, 7, 6),
        (1, 2, 6), (1, 6, 5), (3, 0, 4), (3, 4, 7),
    ]
    return verts, tris


def _spatial_gi_field(pos):
    """Smooth, deterministic spatially varying 3D indirect radiance ground truth."""
    x, y, z = pos
    r = 0.35 + 0.30 * math.sin(1.4 * x + 0.6 * y) + 0.15 * math.cos(1.1 * z)
    g = 0.30 + 0.25 * math.cos(1.2 * y - 0.5 * z) + 0.15 * math.sin(0.9 * x)
    b = 0.40 + 0.25 * math.sin(1.3 * z + 0.4 * x) - 0.10 * math.cos(0.8 * y)
    return (max(0.05, r), max(0.05, g), max(0.05, b))


class TestJupiterModuleHygieneAndGuards(unittest.TestCase):
    """Module line-budget, NO_NUMPY_OK, zero top-level bpy, flag gating, and telemetry checks."""

    MODULES = (
        "jupiter_photon_adjoint.py",
        "jupiter_radiance_cache.py",
        "jupiter_gaussian_proxy.py",
    )

    def test_module_line_budget_docstrings_and_zero_top_level_bpy(self):
        for fname in self.MODULES:
            path = ADDON_DIR / fname
            src = path.read_text(encoding="utf-8")
            lines = src.splitlines()
            self.assertLess(len(lines), 460, f"{fname} has {len(lines)} lines (must be < 460)")
            tree = ast.parse(src, filename=str(path))
            doc = ast.get_docstring(tree) or ""
            self.assertIn("NO_NUMPY_OK", doc, f"{fname} docstring must include NO_NUMPY_OK")
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotEqual(alias.name.split(".")[0], "bpy", f"Top-level bpy import in {fname}")
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotEqual((node.module or "").split(".")[0], "bpy", f"Top-level bpy import in {fname}")

    def test_flag_gating_raises_typed_disabled_errors(self):
        gb = jpa.synthesize_sphere_gbuffer(res=8)
        ref = jpa.eval_photon_adjoint(gb, jpa.default_params())["rendered_rgb"]
        env_j1 = {"ANGELO_JUPITER_PHOTON_ADJOINT": "0"}
        self.assertFalse(jpa.is_enabled(env_j1))
        with self.assertRaises(jpa.PhotonAdjointDisabledError):
            jpa.eval_photon_adjoint(gb, jpa.default_params(), ref, environ=env_j1)
        with self.assertRaises(jpa.PhotonAdjointDisabledError):
            jpa.solve_adjoint_lookdev(gb, ref, steps=2, environ=env_j1)
        with self.assertRaises(jpa.PhotonAdjointDisabledError):
            jpa.apply_adjoint_params_to_blender(jpa.default_params(), environ=env_j1)

        env_j2 = {"ANGELO_JUPITER_NRC": "0"}
        self.assertFalse(jrc.is_enabled(env_j2))
        with self.assertRaises(jrc.RadianceCacheDisabledError):
            jrc.NeuralRadianceCache(environ=env_j2)
        with self.assertRaises(jrc.RadianceCacheDisabledError):
            jrc.restir_spatial_resample([(0, 0, 0)], [(0, 0, 1)], [(0.5, 0.5, 0.5)], [1.0], 1, 1, environ=env_j2)
        with self.assertRaises(jrc.RadianceCacheDisabledError):
            jrc.cache_scene_preview_gi({"pos_xyz": [(0, 0, 0)], "rgb": [(0.2, 0.2, 0.2)]}, [(0, 0, 0)], environ=env_j2)

        env_j3 = {"ANGELO_JUPITER_GAUSSIAN_PROXY": "0"}
        self.assertFalse(jgp.is_enabled(env_j3))
        v, t = _box_tri_mesh()
        with self.assertRaises(jgp.GaussianProxyDisabledError):
            jgp.compile_mesh_to_surfels(v, t, target_surfels=32, environ=env_j3)
        cloud = jgp.compile_mesh_to_surfels(v, t, target_surfels=32)
        with self.assertRaises(jgp.GaussianProxyDisabledError):
            jgp.select_hierarchical_lod(cloud, (0, -3, 0), target_budget=16, environ=env_j3)
        with self.assertRaises(jgp.GaussianProxyDisabledError):
            jgp.render_relightable_surfels(cloud, (0, -3, 0), (0, 0, 0), width=16, height=16, environ=env_j3)
        with self.assertRaises(jgp.GaussianProxyDisabledError):
            jgp.reconstruct_mesh_from_surfels(cloud, resolution=8, environ=env_j3)

    def test_waterfall_telemetry_jsonl_recorded_across_all_three_modules(self):
        with tempfile.TemporaryDirectory() as td:
            log_path = Path(td) / "jupiter_trace.jsonl"
            env = {"ANGELO_TRACE_TELEMETRY": "1", "ANGELO_TRACE_LOG": str(log_path)}
            gb = jpa.synthesize_sphere_gbuffer(res=8)
            jpa.eval_photon_adjoint(gb, jpa.default_params(), environ=env)
            with jrc.NeuralRadianceCache(num_levels=3, hashmap_size_log2=8, hidden_dim=16, environ=env) as cache:
                cache.train_batch([(0, 0, 0)], [(0, 0, 1)], [(0, 0, 1)], [(0.5, 0.4, 0.3)], environ=env)
                cache.query_batch([(0, 0, 0)], [(0, 0, 1)], [(0, 0, 1)], environ=env)
            v, t = _box_tri_mesh()
            cloud = jgp.compile_mesh_to_surfels(v, t, target_surfels=32, environ=env)
            jgp.render_relightable_surfels(cloud, (0, -3, 0), (0, 0, 0), width=16, height=16, environ=env)
            recs = [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            stages = {r["stage"] for r in recs}
            self.assertIn("jupiter_photon_adjoint", stages)
            self.assertIn("jupiter_nrc", stages)
            self.assertIn("jupiter_gaussian_proxy", stages)


class TestJupiter01PhotonAdjoint(unittest.TestCase):
    """JUPITER-01: Reverse-mode differentiable PBR, gradient checks, lookdev solve, & Blender wiring."""

    def test_sphere_and_mesh_gbuffer_generation(self):
        gb = jpa.synthesize_sphere_gbuffer(res=16, radius=1.0, cam_dist=3.0)
        self.assertEqual(gb["width"], 16)
        self.assertEqual(gb["height"], 16)
        self.assertGreater(gb["active_count"], 120)
        nrms, views, mask = _to_list(gb["nrm_xyz"]), _to_list(gb["view_xyz"]), _to_list(gb["mask"])
        for n, v, m in zip(nrms, views, mask):
            if m > 0.0:
                self.assertAlmostEqual(math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2), 1.0, places=4)
                self.assertGreater(n[0] * v[0] + n[1] * v[1] + n[2] * v[2], 0.0)
        verts, tris = _box_tri_mesh(1.4)
        mgb = jpa.extract_mesh_gbuffer(verts, tris, (2.2, -2.5, 1.8), (0.0, 0.0, 0.0), width=24, height=24)
        self.assertGreater(mgb["active_count"], 80)

    def test_finite_difference_gradient_check_all_16_params_spp1(self):
        gb = jpa.synthesize_sphere_gbuffer(res=14)
        gt = jpa.dict_to_params({
            "albedo": (0.82, 0.24, 0.16), "roughness": 0.28, "metallic": 0.30,
            "key_light_dir": (0.45, -0.58, 0.68), "key_light_rgb": (2.8, 2.4, 2.0),
            "env_rgb": (0.22, 0.25, 0.30), "exposure": 1.15, "specular_ior_level": 0.65,
        })
        target = jpa.eval_photon_adjoint(gb, gt)["rendered_rgb"]
        p0 = jpa.dict_to_params({
            "albedo": (0.35, 0.58, 0.62), "roughness": 0.62, "metallic": 0.15,
            "key_light_dir": (0.20, -0.72, 0.66), "key_light_rgb": (1.8, 1.9, 2.2),
            "env_rgb": (0.32, 0.24, 0.18), "exposure": 0.85, "specular_ior_level": 0.35,
        })
        ev = jpa.eval_photon_adjoint(gb, p0, target, spp=1, backend="PYTHON")
        grads = _to_list(ev["grads"])
        eps = 1e-4
        for idx in range(jpa.PARAM_COUNT):
            pp, pm = list(p0), list(p0)
            pp[idx] += eps
            pm[idx] -= eps
            lp = jpa.eval_photon_adjoint(gb, pp, target, spp=1, backend="PYTHON")["loss"]
            lm = jpa.eval_photon_adjoint(gb, pm, target, spp=1, backend="PYTHON")["loss"]
            fd = (lp - lm) / (2.0 * eps)
            rel_err = abs(grads[idx] - fd) / max(abs(fd), abs(grads[idx]), 1e-6)
            self.assertLess(rel_err, 2e-3, f"Param[{idx}] grad={grads[idx]:.6f} fd={fd:.6f} rel_err={rel_err:.6f}")

    def test_finite_difference_gradient_check_path_replay_spp4(self):
        gb = jpa.synthesize_sphere_gbuffer(res=12)
        gt = jpa.dict_to_params({"albedo": (0.75, 0.35, 0.2), "roughness": 0.35, "metallic": 0.2})
        target = jpa.eval_photon_adjoint(gb, gt, spp=4, seed=99)["rendered_rgb"]
        p0 = jpa.dict_to_params({"albedo": (0.4, 0.6, 0.55), "roughness": 0.65, "metallic": 0.5, "exposure": 0.9})
        ev = jpa.eval_photon_adjoint(gb, p0, target, spp=4, seed=99, backend="PYTHON")
        grads = _to_list(ev["grads"])
        eps = 1e-4
        for idx in (0, 3, 4, 5, 8, 11, 14, 15):
            pp, pm = list(p0), list(p0)
            pp[idx] += eps
            pm[idx] -= eps
            fd = (jpa.eval_photon_adjoint(gb, pp, target, spp=4, seed=99, backend="PYTHON")["loss"]
                  - jpa.eval_photon_adjoint(gb, pm, target, spp=4, seed=99, backend="PYTHON")["loss"]) / (2.0 * eps)
            rel_err = abs(grads[idx] - fd) / max(abs(fd), abs(grads[idx]), 1e-6)
            self.assertLess(rel_err, 2e-3, f"spp=4 Param[{idx}] rel_err={rel_err}")

    def test_inverse_lookdev_material_recovery_psnr_and_apvm_snippet(self):
        gb = jpa.synthesize_sphere_gbuffer(res=16)
        gt_dict = {
            "albedo": (0.82, 0.22, 0.14), "roughness": 0.28, "metallic": 0.25,
            "key_light_dir": (0.42, -0.58, 0.70), "key_light_rgb": (2.6, 2.3, 2.0),
            "env_rgb": (0.18, 0.20, 0.24), "exposure": 1.0, "specular_ior_level": 0.5,
        }
        gt = jpa.dict_to_params(gt_dict)
        target = jpa.eval_photon_adjoint(gb, gt)["rendered_rgb"]
        init = dict(gt_dict)
        init["albedo"], init["roughness"], init["metallic"] = (0.25, 0.70, 0.65), 0.75, 0.80
        sol = jpa.solve_adjoint_lookdev(
            gb, target, init, optimize_keys=("albedo", "roughness", "metallic"), steps=60, lr=0.08,
        )
        self.assertGreater(sol["improvement_ratio"], 50.0)
        self.assertGreater(sol["psnr_db"], 30.0)
        for c in range(3):
            self.assertLess(abs(sol["params_dict"]["albedo"][c] - gt_dict["albedo"][c]), 0.03)
        self.assertLess(abs(sol["params_dict"]["roughness"] - gt_dict["roughness"]), 0.06)
        self.assertLess(abs(sol["params_dict"]["metallic"] - gt_dict["metallic"]), 0.06)
        compiled = apvm_lite.compile_script_to_program(sol["apvm_snippet"])
        self.assertIn("operations", compiled)
        self.assertGreaterEqual(len(compiled["operations"]), 3)

    def test_adjoint_config_and_param_conversion_roundtrip(self):
        cfg = jpa.AdjointConfig(spp=2, steps=30, lr=0.04)
        self.assertEqual(cfg.spp, 2)
        p = jpa.default_params()
        d = jpa.params_to_dict(p)
        p2 = jpa.dict_to_params(d)
        for a, b in zip(p, p2):
            self.assertAlmostEqual(a, b, places=4)
        with self.assertRaises(jpa.PhotonAdjointError):
            jpa.dict_to_params([0.5] * 10)
        with self.assertRaises(jpa.PhotonAdjointError):
            jpa.solve_adjoint_lookdev(jpa.synthesize_sphere_gbuffer(8), [(0, 0, 0)] * 64, optimize_keys=("bogus_key",))

    def test_mesh_gbuffer_end_to_end_lookdev_solve(self):
        verts, tris = _icosphere_mesh(radius=1.0, rings=7, segs=12)
        gb = jpa.extract_mesh_gbuffer(verts, tris, (0.0, -3.2, 0.3), (0.0, 0.0, 0.0), width=16, height=16)
        self.assertGreater(gb["active_count"], 80)
        gt = jpa.dict_to_params({"albedo": (0.18, 0.72, 0.55), "roughness": 0.32, "metallic": 0.15})
        target = jpa.eval_photon_adjoint(gb, gt)["rendered_rgb"]
        init = list(gt)
        init[0], init[1], init[2], init[3] = 0.75, 0.25, 0.25, 0.80
        sol = jpa.solve_adjoint_lookdev(gb, target, init, optimize_keys=("albedo", "roughness"), steps=75, lr=0.09)
        self.assertGreater(sol["improvement_ratio"], 50.0)
        self.assertGreater(sol["psnr_db"], 30.0)
        for c in range(3):
            self.assertLess(abs(sol["params_dict"]["albedo"][c] - gt[c]), 0.03)

    def test_full_16_param_joint_optimization_and_native_bridge_dispatch(self):
        gb = jpa.synthesize_sphere_gbuffer(res=12)
        gt = jpa.dict_to_params({"albedo": (0.75, 0.30, 0.20), "roughness": 0.30, "metallic": 0.20})
        target = jpa.eval_photon_adjoint(gb, gt)["rendered_rgb"]
        init = jpa.dict_to_params({"albedo": (0.35, 0.60, 0.65), "roughness": 0.70, "metallic": 0.60, "exposure": 0.75})
        sol = jpa.solve_adjoint_lookdev(gb, target, init, optimize_keys=None, steps=55, lr=0.06)
        self.assertGreater(sol["improvement_ratio"], 50.0)
        self.assertGreater(sol["psnr_db"], 30.0)
        if jpa.np is not None:
            fake_eval = {"rendered_rgb": jpa.np.zeros((144, 3), dtype=jpa.np.float32), "loss": 0.001, "grads": jpa.np.zeros(16, dtype=jpa.np.float32), "backend": "METAL"}
            with mock.patch.object(jsb, "photon_adjoint_eval", return_value=fake_eval):
                ev = jpa.eval_photon_adjoint(gb, gt, target, backend="METAL")
                self.assertEqual(ev["backend"], "METAL")
            fake_opt = {"params": jpa.np.asarray(gt, dtype=jpa.np.float32), "initial_loss": 0.5, "final_loss": 0.0005, "rendered_rgb": fake_eval["rendered_rgb"], "backend": "CUDA"}
            with mock.patch.object(jsb, "photon_adjoint_optimize", return_value=fake_opt):
                so = jpa.solve_adjoint_lookdev(gb, target, init, steps=10, backend="CUDA")
                self.assertEqual(so["backend"], "CUDA")
                self.assertGreater(so["psnr_db"], 30.0)

    def test_inverse_lookdev_lighting_and_png_file_target(self):
        gb = jpa.synthesize_sphere_gbuffer(res=14)
        gt = jpa.dict_to_params({
            "albedo": (0.65, 0.45, 0.30), "roughness": 0.35, "metallic": 0.1,
            "key_light_dir": (0.55, -0.50, 0.67), "key_light_rgb": (1.6, 1.3, 1.0),
            "env_rgb": (0.15, 0.20, 0.28), "exposure": 0.85, "specular_ior_level": 0.5,
        })
        raw = _to_list(jpa.eval_photon_adjoint(gb, gt)["rendered_rgb"])
        img_2d = [[tuple(min(1.0, max(0.0, c)) for c in raw[y * 14 + x]) for x in range(14)] for y in range(14)]
        with tempfile.TemporaryDirectory() as td:
            png_path = Path(td) / "target_lookdev.png"
            jgp.save_rgb_png(img_2d, png_path)
            init = list(gt)
            init[5], init[6], init[7] = -0.35, -0.75, 0.55
            init[8], init[9], init[10] = 0.8, 0.8, 0.8
            init[11], init[12], init[13] = 0.35, 0.35, 0.35
            sol = jpa.solve_adjoint_lookdev(
                gb, png_path, init, optimize_keys=("key_light_dir", "key_light_rgb", "env_rgb"), steps=65, lr=0.07,
            )
            self.assertGreater(sol["improvement_ratio"], 50.0)
            self.assertGreater(sol["psnr_db"], 30.0)

    def test_adjoint_input_validation_and_nan_safety(self):
        gb = jpa.synthesize_sphere_gbuffer(res=8)
        bad_p = jpa.default_params()
        bad_p[0] = float("nan")
        with self.assertRaises(jpa.PhotonAdjointError):
            jpa.eval_photon_adjoint(gb, bad_p)
        with self.assertRaises(jpa.PhotonAdjointError):
            jpa.eval_photon_adjoint({"pos_xyz": [], "nrm_xyz": [], "view_xyz": [], "mask": []}, jpa.default_params())
        with self.assertRaises(jpa.PhotonAdjointError):
            jpa.synthesize_sphere_gbuffer(res=1)
        with self.assertRaises(jpa.PhotonAdjointError):
            jpa.solve_adjoint_lookdev(gb, None)
        with self.assertRaises(jpa.PhotonAdjointError):
            jpa.solve_adjoint_lookdev(gb, jpa.eval_photon_adjoint(gb, jpa.default_params())["rendered_rgb"], steps=99999)

    def test_apply_adjoint_params_to_blender_lazy_import_and_mock(self):
        with self.assertRaises(jpa.PhotonAdjointError):
            jpa.apply_adjoint_params_to_blender(jpa.default_params())
        bsdf_inputs = {
            "Base Color": SimpleNamespace(default_value=(0, 0, 0, 1)),
            "Roughness": SimpleNamespace(default_value=0.5),
            "Metallic": SimpleNamespace(default_value=0.0),
            "Specular IOR Level": SimpleNamespace(default_value=0.5),
        }
        bsdf = SimpleNamespace(type="BSDF_PRINCIPLED", inputs=bsdf_inputs)
        mat = SimpleNamespace(name="HeroMat", use_nodes=True, node_tree=SimpleNamespace(nodes=[bsdf]))
        light_data = SimpleNamespace(color=(1, 1, 1), energy=1.0)
        light_obj = SimpleNamespace(name="SunKey", type="LIGHT", data=light_data, rotation_euler=(0, 0, 0))
        bg = SimpleNamespace(type="BACKGROUND", inputs=[SimpleNamespace(default_value=(0, 0, 0, 1)), SimpleNamespace(default_value=1.0)])
        world = SimpleNamespace(name="World", node_tree=SimpleNamespace(nodes=[bg]))
        scene = SimpleNamespace(world=world, view_settings=SimpleNamespace(exposure=0.0))
        fake_bpy = SimpleNamespace(
            data=SimpleNamespace(
                materials=SimpleNamespace(get=lambda n: mat if n == "HeroMat" else None, new=lambda name: mat),
                objects=SimpleNamespace(get=lambda n: light_obj if n == "SunKey" else None, __iter__=lambda self: iter([light_obj])),
            ),
            context=SimpleNamespace(scene=scene),
        )
        p = {"albedo": (0.7, 0.2, 0.1), "roughness": 0.3, "metallic": 0.8, "exposure": 2.0, "key_light_rgb": (3.0, 2.4, 1.8), "env_rgb": (0.2, 0.3, 0.4)}
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            res = jpa.apply_adjoint_params_to_blender(p, material_name="HeroMat", light_name="SunKey")
        self.assertEqual(res["material"], "HeroMat")
        self.assertEqual(res["light"], "SunKey")
        self.assertEqual(res["world"], "World")
        self.assertAlmostEqual(res["exposure"], 1.0, places=3)
        self.assertAlmostEqual(bsdf_inputs["Roughness"].default_value, 0.3, places=4)
        self.assertAlmostEqual(bsdf_inputs["Metallic"].default_value, 0.8, places=4)


class TestJupiter02RadianceCacheAndRestir(unittest.TestCase):
    """JUPITER-02: Online NRC convergence, deterministic reset, handle lifecycle, & ReSTIR resampling."""

    def _make_training_set(self, n=64):
        pos, dirs, nrms, rgb = [], [], [], []
        for i in range(n):
            u = ((i * 73) % n) / float(n)
            v = ((i * 37) % n) / float(n)
            w = ((i * 19) % n) / float(n)
            p = (-1.5 + 3.0 * u, -1.5 + 3.0 * v, -1.5 + 3.0 * w)
            pos.append(p)
            dirs.append((0.0, -0.6, 0.8))
            nrms.append((0.0, 0.0, 1.0))
            rgb.append(_spatial_gi_field(p))
        return pos, dirs, nrms, rgb

    def test_online_nrc_training_reduces_mse_over_10x(self):
        pos, dirs, nrms, rgb = self._make_training_set(48)
        with jrc.NeuralRadianceCache(bmin=(-2, -2, -2), bmax=(2, 2, 2), num_levels=4, hashmap_size_log2=9, hidden_dim=16, seed=7) as cache:
            losses = []
            for st in range(45):
                lr = 0.03 * (0.4 + 0.6 * (1.0 - st / 45.0))
                res = cache.train_batch(pos, dirs, nrms, rgb, lr=lr)
                losses.append(res["loss"])
            self.assertGreater(losses[0] / max(losses[-1], 1e-12), 10.0, f"NRC loss ratio too small: {losses[0]} -> {losses[-1]}")
            q = cache.query_batch(pos, dirs, nrms)
            self.assertEqual(q["num_queries"], len(pos))
            q_rgb = _to_list(q["rgb"])
            for px in q_rgb:
                for ch in px:
                    self.assertTrue(math.isfinite(ch))
                    self.assertGreaterEqual(ch, 0.0)
            st_info = cache.stats()
            self.assertEqual(st_info["train_steps"], 45)
            self.assertEqual(st_info["total_queries"], len(pos))
            self.assertFalse(st_info["closed"])
        self.assertTrue(cache.stats()["closed"])

    def test_nrc_reset_deterministic_and_closed_handle_guard(self):
        pos, dirs, nrms, rgb = self._make_training_set(24)
        c1 = jrc.NeuralRadianceCache(bmin=(-2, -2, -2), bmax=(2, 2, 2), num_levels=3, hashmap_size_log2=8, hidden_dim=16, seed=123)
        c2 = jrc.NeuralRadianceCache(bmin=(-2, -2, -2), bmax=(2, 2, 2), num_levels=3, hashmap_size_log2=8, hidden_dim=16, seed=999)
        try:
            q_before = _to_list(c1.query_batch(pos, dirs, nrms)["rgb"])
            c1.train_batch(pos, dirs, nrms, rgb, lr=0.03)
            c1.reset(seed=123)
            c2.reset(seed=123)
            q1 = _to_list(c1.query_batch(pos, dirs, nrms)["rgb"])
            q2 = _to_list(c2.query_batch(pos, dirs, nrms)["rgb"])
            for a, b, orig in zip(q1, q2, q_before):
                for k in range(3):
                    self.assertAlmostEqual(a[k], b[k], places=5)
                    self.assertAlmostEqual(a[k], orig[k], places=5)
        finally:
            c1.close()
            c2.close()
            c1.close()  # Idempotent close
        with self.assertRaises(jrc.RadianceCacheError):
            c1.query_batch(pos, dirs, nrms)

    def test_nrc_native_handle_lifecycle_leak_free_destroy(self):
        destroyed = []
        fake_lib = SimpleNamespace(
            angelo_jupiter_nrc_create=lambda *a: 777,
            angelo_jupiter_nrc_destroy=lambda h: (destroyed.append(h), 0)[1],
            angelo_jupiter_nrc_reset=lambda h, s: 0,
        )
        with mock.patch.object(jsb, "get_lib", return_value=fake_lib):
            cache = jrc.NeuralRadianceCache(num_levels=3, hashmap_size_log2=8, hidden_dim=16)
            if jrc.np is not None:
                self.assertEqual(cache.stats()["native_handle"], 777)
                cache.close()
                cache.close()
                self.assertEqual(destroyed, [777])
            else:
                cache.close()

    def test_restir_spatial_resample_reduces_variance_and_preserves_normal_edges(self):
        w, h = 16, 16
        pos, nrm, cand, weights = [], [], [], []
        st = 1337
        left_true, right_true = (0.85, 0.20, 0.15), (0.12, 0.30, 0.90)
        for y in range(h):
            for x in range(w):
                is_left = x < (w // 2)
                pos.append((x * 0.08, y * 0.08, 0.0))
                nrm.append((0.0, 0.0, 1.0) if is_left else (1.0, 0.0, 0.0))
                base = left_true if is_left else right_true
                noisy = []
                for ch in range(3):
                    st = (st * 1664525 + 1013904223) & 0xFFFFFFFF
                    n_val = ((st / 4294967296.0) - 0.5) * 0.45
                    noisy.append(max(0.01, base[ch] + n_val))
                cand.append(tuple(noisy))
                weights.append(1.0)
        res = jrc.restir_spatial_resample(pos, nrm, cand, weights, w, h, radius=3, num_neighbors=10, seed=42)
        out = _to_list(res["rgb"])
        # Compute interior variance before and after on Left half
        in_errs = [sum((cand[y * w + x][c] - left_true[c]) ** 2 for c in range(3)) for y in range(2, h - 2) for x in range(2, w // 2 - 1)]
        out_errs = [sum((out[y * w + x][c] - left_true[c]) ** 2 for c in range(3)) for y in range(2, h - 2) for x in range(2, w // 2 - 1)]
        self.assertLess(sum(out_errs) / len(out_errs), (sum(in_errs) / len(in_errs)) * 0.45)
        # Verify sharp normal boundary at x = w//2 - 1 vs x = w//2 (no cross-bleeding!)
        left_edge_r = sum(out[y * w + (w // 2 - 1)][0] for y in range(h)) / h
        right_edge_r = sum(out[y * w + (w // 2)][0] for y in range(h)) / h
        left_edge_b = sum(out[y * w + (w // 2 - 1)][2] for y in range(h)) / h
        right_edge_b = sum(out[y * w + (w // 2)][2] for y in range(h)) / h
        self.assertGreater(left_edge_r - right_edge_r, 0.55)
        self.assertGreater(right_edge_b - left_edge_b, 0.55)

    def test_cache_scene_preview_gi_and_edge_safety(self):
        pos, dirs, nrms, rgb = self._make_training_set(36)
        res = jrc.cache_scene_preview_gi(
            {"pos_xyz": pos, "dir_xyz": dirs, "nrm_xyz": nrms, "rgb": rgb},
            {"pos_xyz": pos[:8], "dir_xyz": dirs[:8], "nrm_xyz": nrms[:8]},
            train_steps=40, num_levels=4, hashmap_size_log2=9, hidden_dim=16,
        )
        self.assertGreater(res["loss_ratio"], 10.0)
        self.assertEqual(len(_to_list(res["predicted_rgb"])), 8)
        self.assertTrue(res["stats"]["closed"])
        # Empty query works cleanly; NaN / empty train raises RadianceCacheError
        with jrc.NeuralRadianceCache(num_levels=3, hashmap_size_log2=8, hidden_dim=16) as cache:
            q_empty = cache.query_batch([], [], [])
            self.assertEqual(q_empty["num_queries"], 0)
            with self.assertRaises(jrc.RadianceCacheError):
                cache.train_batch([], [], [], [])
            with self.assertRaises(jrc.RadianceCacheError):
                cache.train_batch([(float("nan"), 0, 0)], [(0, 0, 1)], [(0, 0, 1)], [(0.5, 0.5, 0.5)])

    def test_nrc_gc_destructor_and_validation_guards(self):
        with self.assertRaises(jrc.RadianceCacheError):
            jrc.NeuralRadianceCache(bmin=(2, 2, 2), bmax=(1, 1, 1))
        with self.assertRaises(jrc.RadianceCacheError):
            jrc.NeuralRadianceCache(num_levels=0)
        with self.assertRaises(jrc.RadianceCacheError):
            jrc.NeuralRadianceCache(hidden_dim=4)
        with jrc.NeuralRadianceCache(num_levels=3, hashmap_size_log2=8, hidden_dim=16) as cache:
            with self.assertRaises(jrc.RadianceCacheError):
                cache.train_batch([(0, 0, 0)], [(0, 0, 1)], [(0, 0, 1)], [(0.1, 0.2, 0.3)], lr=-0.1)
            with self.assertRaises(jrc.RadianceCacheError):
                cache.train_batch([(0, 0, 0), (1, 0, 0)], [(0, 0, 1)], [(0, 0, 1)], [(0.1, 0.2, 0.3)])
        destroyed = []
        fake_lib = SimpleNamespace(
            angelo_jupiter_nrc_create=lambda *a: 888,
            angelo_jupiter_nrc_destroy=lambda h: (destroyed.append(h), 0)[1],
        )
        with mock.patch.object(jsb, "get_lib", return_value=fake_lib):
            c = jrc.NeuralRadianceCache(num_levels=3, hashmap_size_log2=8, hidden_dim=16)
            c.__del__()
            if jrc.np is not None:
                self.assertEqual(destroyed, [888])

    def test_restir_depth_edge_preservation_determinism_and_validation(self):
        w, h = 12, 12
        pos, nrm, cand, weights = [], [], [], []
        for y in range(h):
            for x in range(w):
                near = x < 6
                pos.append((x * 0.05, y * 0.05, 0.0 if near else 3.0))
                nrm.append((0.0, 0.0, 1.0))
                cand.append((0.9, 0.1, 0.1) if near else (0.1, 0.1, 0.9))
                weights.append(1.0)
        r1 = jrc.restir_spatial_resample(pos, nrm, cand, weights, w, h, radius=3, num_neighbors=8, seed=77)
        r2 = jrc.restir_spatial_resample(pos, nrm, cand, weights, w, h, radius=3, num_neighbors=8, seed=77)
        o1, o2 = _to_list(r1["rgb"]), _to_list(r2["rgb"])
        self.assertEqual(o1, o2)
        # No cross-bleeding across the z=0 vs z=3 depth cliff
        self.assertGreater(o1[6 * w + 5][0], 0.85)
        self.assertGreater(o1[6 * w + 6][2], 0.85)
        with self.assertRaises(jrc.RadianceCacheError):
            jrc.restir_spatial_resample(pos, nrm, cand, [1.0], w, h)
        with self.assertRaises(jrc.RadianceCacheError):
            jrc.restir_spatial_resample(pos, nrm, cand, [float("nan")] * (w * h), w, h)
        with self.assertRaises(jrc.RadianceCacheError):
            jrc.restir_spatial_resample(pos, nrm, cand, weights, 0, h)

    def test_nrc_and_restir_native_dispatch_paths(self):
        if jrc.np is None:
            return
        destroyed = []
        def _fake_train(h, p, d, n, t, ns, lr, out_l, b):
            out_l._obj.value = 0.0123
            return 1  # METAL
        def _fake_query(h, p, d, n, nq, out_rgb, b):
            return 1  # METAL
        def _fake_restir(p, n, c, w, wi, hi, rad, nb, sd, out_rgb, out_w, b):
            return 3  # CPU
        fake_lib = SimpleNamespace(
            angelo_jupiter_nrc_create=lambda *a: 555,
            angelo_jupiter_nrc_destroy=lambda h: (destroyed.append(h), 0)[1],
            angelo_jupiter_nrc_reset=lambda h, s: 0,
            angelo_jupiter_nrc_train_batch=_fake_train,
            angelo_jupiter_nrc_query_batch=_fake_query,
            angelo_jupiter_restir_spatial_reuse=_fake_restir,
        )
        with mock.patch.object(jsb, "get_lib", return_value=fake_lib):
            with jrc.NeuralRadianceCache(num_levels=3, hashmap_size_log2=8, hidden_dim=16) as cache:
                tr = cache.train_batch([(0, 0, 0)], [(0, 0, 1)], [(0, 0, 1)], [(0.2, 0.3, 0.4)])
                self.assertEqual(tr["backend"], "METAL")
                self.assertAlmostEqual(tr["loss"], 0.0123, places=4)
                qr = cache.query_batch([(0, 0, 0)], [(0, 0, 1)], [(0, 0, 1)])
                self.assertEqual(qr["backend"], "METAL")
            self.assertEqual(destroyed, [555])
            rr = jrc.restir_spatial_resample([(0, 0, 0)], [(0, 0, 1)], [(0.5, 0.5, 0.5)], [1.0], 1, 1)
            self.assertEqual(rr["backend"], "CPU")


class TestJupiter03GaussianHybridProxy(unittest.TestCase):
    """JUPITER-03: Mesh -> Surfels -> LOD -> Relighting -> PNG -> SDF -> Mesh -> PLY round-trip."""

    def test_mesh_to_surfels_area_conservation_and_normals(self):
        verts, tris = _icosphere_mesh(radius=1.0, rings=8, segs=14)
        cloud = jgp.compile_mesh_to_surfels(verts, tris, albedo=(0.8, 0.3, 0.2), roughness=0.35, metallic=0.1, target_surfels=512)
        self.assertEqual(cloud.count, 512)
        rows = cloud.rows()
        total_area = sum(r[14] for r in rows)
        self.assertGreater(total_area, 10.0)
        self.assertLess(total_area, 13.0)
        for r in rows[:25]:
            self.assertAlmostEqual(math.sqrt(r[3] ** 2 + r[4] ** 2 + r[5] ** 2), 1.0, places=4)
            self.assertAlmostEqual(r[8], 0.8, places=4)

    def test_hierarchical_lod_cut_respects_budget_and_conserves_area(self):
        verts, tris = _icosphere_mesh(radius=1.0, rings=8, segs=14)
        cloud = jgp.compile_mesh_to_surfels(verts, tris, target_surfels=800)
        lod = jgp.select_hierarchical_lod(cloud, cam_pos=(0.0, -4.0, 0.5), pixel_error_threshold=1.5, target_budget=180)
        self.assertGreater(lod.count, 16)
        self.assertLessEqual(lod.count, 180)
        a_in = sum(r[14] for r in cloud.rows())
        a_out = sum(r[14] for r in lod.rows())
        self.assertAlmostEqual(a_out, a_in, delta=a_in * 0.25)

    def test_relightable_surfel_rendering_responds_to_light_direction_and_saves_png(self):
        verts, tris = _icosphere_mesh(radius=1.0, rings=8, segs=14)
        cloud = jgp.compile_mesh_to_surfels(verts, tris, albedo=(0.85, 0.80, 0.75), roughness=0.4, target_surfels=400)
        with tempfile.TemporaryDirectory() as td:
            png_path = Path(td) / "surfel_relit.png"
            r_right = jgp.render_relightable_surfels(
                cloud, (0.0, -3.5, 0.0), (0.0, 0.0, 0.0), width=48, height=48,
                light_dir=(0.85, -0.45, 0.25), light_rgb=(3.5, 3.3, 3.0), env_rgb=(0.05, 0.05, 0.05),
                output_png=png_path,
            )
            r_left = jgp.render_relightable_surfels(
                cloud, (0.0, -3.5, 0.0), (0.0, 0.0, 0.0), width=48, height=48,
                light_dir=(-0.85, -0.45, 0.25), light_rgb=(3.5, 3.3, 3.0), env_rgb=(0.05, 0.05, 0.05),
            )
            self.assertTrue(png_path.is_file())
            self.assertGreater(png_path.stat().st_size, 100)
            # Decode written PNG back through JUPITER-01 stdlib PNG decoder to confirm valid PNG
            decoded = jpa._decode_png_rgb_stdlib(png_path)
            self.assertEqual(len(decoded), 48 * 48)
        img_r, img_l = _to_list(r_right["rgb"]), _to_list(r_left["rgb"])
        dep_r = _to_list(r_right["depth"])
        self.assertGreater(max(dep_r[24]), 1.5)
        # Right-lit sphere must be brighter on right half; left-lit sphere brighter on left half
        rr_left = sum(img_r[y][x][0] for y in range(12, 36) for x in range(8, 24))
        rr_right = sum(img_r[y][x][0] for y in range(12, 36) for x in range(24, 40))
        rl_left = sum(img_l[y][x][0] for y in range(12, 36) for x in range(8, 24))
        rl_right = sum(img_l[y][x][0] for y in range(12, 36) for x in range(24, 40))
        self.assertGreater(rr_right, rr_left * 1.4, f"Right-lit image did not brighten right side: L={rr_left} R={rr_right}")
        self.assertGreater(rl_left, rl_right * 1.4, f"Left-lit image did not brighten left side: L={rl_left} R={rl_right}")

    def test_bidirectional_surfels_to_sdf_to_watertight_mesh(self):
        verts, tris = _icosphere_mesh(radius=0.9, rings=8, segs=14)
        cloud = jgp.compile_mesh_to_surfels(verts, tris, target_surfels=360)
        rec = jgp.reconstruct_mesh_from_surfels(cloud, resolution=14, padding=0.2)
        rv, rt = _to_list(rec["verts"]), _to_list(rec["tris"])
        self.assertTrue(rec["watertight"], "Reconstructed mesh from surfels must be watertight")
        self.assertGreater(len(rv), 50)
        self.assertGreater(len(rt), 100)
        xs = [p[0] for p in rv]
        self.assertLess(min(xs), -0.6)
        self.assertGreater(max(xs), 0.6)

    def test_ply_export_and_import_roundtrip_ascii_and_binary(self):
        verts, tris = _box_tri_mesh(1.2)
        cloud = jgp.compile_mesh_to_surfels(verts, tris, albedo=(0.62, 0.38, 0.21), roughness=0.33, metallic=0.72, target_surfels=64)
        with tempfile.TemporaryDirectory() as td:
            for binary in (False, True):
                ply_path = Path(td) / (f"surfels_{'bin' if binary else 'asc'}.ply")
                jgp.export_surfels_ply(cloud, ply_path, binary=binary)
                raw = ply_path.read_bytes()
                self.assertIn(b"f_dc_0", raw[:600])
                self.assertIn(b"rot_0", raw[:600])
                loaded = jgp.import_surfels_ply(ply_path)
                self.assertEqual(loaded.count, cloud.count)
                for r0, r1 in zip(cloud.rows()[:16], loaded.rows()[:16]):
                    for k in range(15):
                        self.assertAlmostEqual(r0[k], r1[k], delta=2e-3, msg=f"binary={binary} col={k}: {r0[k]} vs {r1[k]}")

    def test_gaussian_proxy_error_handling_and_native_dispatch(self):
        with self.assertRaises(jgp.GaussianProxyError):
            jgp.compile_mesh_to_surfels([], [], target_surfels=10)
        with self.assertRaises(jgp.GaussianProxyError):
            jgp.compile_mesh_to_surfels([(float("nan"), 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)], target_surfels=10)
        with self.assertRaises(jgp.GaussianProxyError):
            jgp.compile_mesh_to_surfels([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 9)], target_surfels=10)
        with self.assertRaises(jgp.GaussianProxyError):
            jgp.compile_mesh_to_surfels([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)], target_surfels=jgp.MAX_SURFELS + 1)
        empty_cloud = jgp.GaussianSurfelCloud.from_rows([])
        with self.assertRaises(jgp.GaussianProxyError):
            jgp.reconstruct_mesh_from_surfels(empty_cloud, resolution=10)
        # Verify SurfelC ctypes conversion roundtrip
        v, t = _box_tri_mesh()
        cloud = jgp.compile_mesh_to_surfels(v, t, target_surfels=16)
        c_arr = cloud.to_ctypes_array()
        reloaded = jgp.GaussianSurfelCloud.from_ctypes_array(c_arr, len(c_arr))
        self.assertEqual(reloaded.count, 16)
        self.assertAlmostEqual(reloaded.rows()[0][0], cloud.rows()[0][0], places=5)

    def test_empty_lod_corrupt_ply_and_external_3dgs_ply_import(self):
        empty_cloud = jgp.GaussianSurfelCloud.from_rows([])
        lod_empty = jgp.select_hierarchical_lod(empty_cloud, (0, -3, 0), target_budget=32)
        self.assertEqual(lod_empty.count, 0)
        with self.assertRaises(jgp.GaussianProxyError):
            empty_cloud.bounds()
        with self.assertRaises(jgp.GaussianProxyError):
            jgp.save_rgb_png([], "/tmp/unused.png")
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "corrupt.ply"
            bad.write_bytes(b"not a ply file")
            with self.assertRaises(jgp.GaussianProxyError):
                jgp.import_surfels_ply(bad)
            # External 3DGS PLY with only standard x,y,z,f_dc,opacity,scale (no PBR fields)
            ext = Path(td) / "external_3dgs.ply"
            ext.write_text(
                "ply\nformat ascii 1.0\nelement vertex 1\n"
                "property float x\nproperty float y\nproperty float z\n"
                "property float f_dc_0\nproperty float f_dc_1\nproperty float f_dc_2\n"
                "property float opacity\nproperty float scale_0\nproperty float scale_1\n"
                "end_header\n1.0 2.0 3.0 0.0 0.0 0.0 2.0 -2.0 -2.0\n",
                encoding="ascii",
            )
            imp = jgp.import_surfels_ply(ext)
            self.assertEqual(imp.count, 1)
            row = imp.rows()[0]
            self.assertAlmostEqual(row[0], 1.0, places=4)
            self.assertAlmostEqual(row[8], 0.5, places=4)
            self.assertAlmostEqual(row[11], 0.45, places=4)

    def test_gaussian_proxy_render_zero_depth_and_bounds(self):
        verts, tris = _box_tri_mesh(1.0)
        cloud = jgp.compile_mesh_to_surfels(verts, tris, target_surfels=96)
        lo, hi = cloud.bounds()
        self.assertAlmostEqual(lo[0], -0.5, delta=0.1)
        self.assertAlmostEqual(hi[0], 0.5, delta=0.1)
        # Camera pointing away sees 0 surfels and returns clean black image
        res = jgp.render_relightable_surfels(cloud, (0.0, -5.0, 0.0), (0.0, -10.0, 0.0), width=16, height=16)
        self.assertEqual(res["rendered_surfels"], 0)
        with self.assertRaises(jgp.GaussianProxyError):
            jgp.render_relightable_surfels(cloud, (0, -3, 0), (0, 0, 0), width=0, height=16)
        with self.assertRaises(jgp.GaussianProxyError):
            jgp.select_hierarchical_lod(cloud, (0, -3, 0), target_budget=0)

    def test_gaussian_proxy_full_pipeline_mesh_lod_relight_sdf_ply(self):
        verts, tris = _icosphere_mesh(radius=0.85, rings=8, segs=12)
        cloud = jgp.compile_mesh_to_surfels(verts, tris, albedo=(0.45, 0.65, 0.85), roughness=0.30, metallic=0.2, target_surfels=500)
        lod = jgp.select_hierarchical_lod(cloud, (0.0, -4.0, 0.0), target_budget=200)
        self.assertLessEqual(lod.count, 200)
        r1 = jgp.render_relightable_surfels(lod, (0.0, -3.5, 0.0), (0.0, 0.0, 0.0), width=32, height=32, light_dir=(0.7, -0.5, 0.5))
        r2 = jgp.render_relightable_surfels(lod, (0.0, -3.5, 0.0), (0.0, 0.0, 0.0), width=32, height=32, light_dir=(-0.7, -0.5, 0.5))
        self.assertNotEqual(_to_list(r1["rgb"]), _to_list(r2["rgb"]))
        rec = jgp.reconstruct_mesh_from_surfels(lod, resolution=12, padding=0.18)
        self.assertTrue(rec["watertight"])
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "lod.ply"
            jgp.export_surfels_ply(lod, p, binary=True)
            reimp = jgp.import_surfels_ply(p)
            self.assertEqual(reimp.count, lod.count)


if __name__ == "__main__":
    unittest.main()
