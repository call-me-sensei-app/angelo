# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Body Jiggle Studio (pure Python/NumPy, no Blender)."""

import suite_isolation  # noqa: F401

import ast
import math
from pathlib import Path
import sys
import types
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_signature_card as asc,
    action_v400_registry as v4r,
    agent_catalog_examples as ex,
    agent_discovery_guides,
    animator_pack_card,
    animator_pack_card_text as ap_text,
    card_kit as kit,
    external_mcp_tools,
    feature_guide,
    vrchat_companion,
    vrchat_companion_unity,
    vrm_mapping,
)
from angelo_agent.studios.body_jiggle import (  # noqa: E402
    card_section,
    companion_godot,
    companion_unreal,
    regions as bj_regions,
    solver as bj_solver,
    spec as bj_spec,
    weights as bj_weights,
)


def _make_synthetic_humanoid_mesh(
    breast_prom=0.055,
    glute_prom=0.045,
    breast_rad=0.065,
    glute_rad=0.075,
    skirt=False,
    hoodie=False,
):
    """Build a synthetic humanoid torso+pelvis+legs mesh (Y-forward=-Y, Z-up, X-left=+X) and bone descriptor list."""
    nz, na = 40, 48
    z_crotch_syn = 0.85
    zs = np.linspace(0.65 if skirt else z_crotch_syn, 1.45, nz)
    ang = np.linspace(0.0, 2.0 * math.pi, na, endpoint=False)
    verts = []
    nrms = []
    for z in zs:
        if z < 0.85:
            rx, ry = 0.16, 0.11
        elif z < 1.05:
            rx, ry = 0.175, 0.115
        elif z < 1.18:
            rx, ry = 0.135, 0.095
        else:
            rx, ry = 0.165, 0.105
        if skirt and z < 0.98:
            flare = 0.14 * (0.98 - z) / 0.33
            rx += flare
            ry += flare
        if hoodie and 1.05 <= z <= 1.40:
            rx += 0.06
            ry += 0.07
        for a in ang:
            ca, sa = math.cos(a), math.sin(a)
            x = rx * ca
            y = ry * sa
            nx, ny, nz_c = ca / rx, sa / ry, 0.0
            nlen = math.hypot(nx, ny) or 1.0
            nx, ny = nx / nlen, ny / nlen
            if not hoodie and breast_prom > 0.0 and y < -0.02:
                for sign in (1.0, -1.0):
                    cx, cz = sign * 0.085, 1.24
                    d2 = ((x - cx) / breast_rad) ** 2 + ((z - cz) / (breast_rad * 0.95)) ** 2
                    if d2 < 1.0:
                        bump = breast_prom * ((1.0 - d2) ** 1.5)
                        y -= bump
                        ny -= 0.45 * (1.0 - d2)
            if not skirt and glute_prom > 0.0 and y > 0.02:
                for sign in (1.0, -1.0):
                    cx, cz = sign * 0.085, 0.93
                    d2 = ((x - cx) / glute_rad) ** 2 + ((z - cz) / (glute_rad * 1.05)) ** 2
                    if d2 < 1.0:
                        bump = glute_prom * ((1.0 - d2) ** 1.5)
                        y += bump
                        ny += 0.45 * (1.0 - d2)
            nl = math.sqrt(nx * nx + ny * ny + nz_c * nz_c) or 1.0
            verts.append((x, y, z))
            nrms.append((nx / nl, ny / nl, nz_c / nl))

    # Add two separated upper legs below crotch when not wearing a skirt (matches real humanoid anatomy!)
    if not skirt:
        for sign in (1.0, -1.0):
            for z in np.linspace(0.45, z_crotch_syn - 0.01, 14):
                for a in np.linspace(0.0, 2.0 * math.pi, 16, endpoint=False):
                    ca, sa = math.cos(a), math.sin(a)
                    verts.append((sign * 0.095 + 0.068 * ca, 0.068 * sa, z))
                    nrms.append((ca, sa, 0.0))

    bones = [
        {"name": "Hips", "head": (0.0, 0.0, 0.90), "tail": (0.0, 0.0, 1.05), "deform": True},
        {"name": "Spine", "head": (0.0, 0.0, 1.05), "tail": (0.0, 0.0, 1.18), "deform": True},
        {"name": "Chest", "head": (0.0, 0.0, 1.18), "tail": (0.0, 0.0, 1.38), "deform": True},
        {"name": "Neck", "head": (0.0, 0.0, 1.38), "tail": (0.0, 0.0, 1.48), "deform": True},
        {"name": "Head", "head": (0.0, 0.0, 1.48), "tail": (0.0, 0.0, 1.66), "deform": True},
        {"name": "Shoulder.L", "head": (0.05, 0.0, 1.36), "tail": (0.18, 0.0, 1.36), "deform": True},
        {"name": "Shoulder.R", "head": (-0.05, 0.0, 1.36), "tail": (-0.18, 0.0, 1.36), "deform": True},
        {"name": "UpperLeg.L", "head": (0.09, 0.0, 0.90), "tail": (0.09, 0.0, 0.48), "deform": True},
        {"name": "UpperLeg.R", "head": (-0.09, 0.0, 0.90), "tail": (-0.09, 0.0, 0.48), "deform": True},
        {"name": "LowerLeg.L", "head": (0.09, 0.0, 0.48), "tail": (0.09, 0.0, 0.06), "deform": True},
        {"name": "LowerLeg.R", "head": (-0.09, 0.0, 0.48), "tail": (-0.09, 0.0, 0.06), "deform": True},
    ]
    return np.asarray(verts, dtype=np.float64), np.asarray(nrms, dtype=np.float64), bones


def _rk4_reference_1d(forcing, dt, omega, zeta):
    """200-substep RK4 reference integrator for exact 1D oscillator parity check."""
    n = len(forcing)
    x = float(forcing[0]) / (omega * omega)
    v = 0.0
    out_x = np.zeros(n, dtype=np.float64)
    out_x[0] = x
    sub = 200
    h = dt / sub
    for i in range(n - 1):
        # Piecewise-constant forcing over [t_i, t_{i+1}] matching solve_oscillator_axis midpoint forcing
        f = 0.5 * (float(forcing[i]) + float(forcing[i + 1]))
        for _ in range(sub):
            def deriv(xx, vv):
                return vv, f - 2.0 * zeta * omega * vv - (omega * omega) * xx
            k1x, k1v = deriv(x, v)
            k2x, k2v = deriv(x + 0.5 * h * k1x, v + 0.5 * h * k1v)
            k3x, k3v = deriv(x + 0.5 * h * k2x, v + 0.5 * h * k2v)
            k4x, k4v = deriv(x + h * k3x, v + h * k3v)
            x += (h / 6.0) * (k1x + 2.0 * k2x + 2.0 * k3x + k4x)
            v += (h / 6.0) * (k1v + 2.0 * k2v + 2.0 * k3v + k4v)
        out_x[i + 1] = x
    return out_x


class PureModuleSchemaAndDiscoveryTests(unittest.TestCase):
    def test_pure_modules_import_zero_bpy_and_no_numpy_where_required(self):
        pure_no_bpy = (
            "studios/body_jiggle/spec.py",
            "studios/body_jiggle/solver.py",
            "studios/body_jiggle/regions.py",
            "studios/body_jiggle/weights.py",
            "studios/body_jiggle/card_section.py",
            "studios/body_jiggle/companion_godot.py",
            "studios/body_jiggle/companion_unreal.py",
        )
        no_numpy = (
            "studios/body_jiggle/spec.py",
            "studios/body_jiggle/card_section.py",
            "studios/body_jiggle/companion_godot.py",
            "studios/body_jiggle/companion_unreal.py",
        )
        for rel in pure_no_bpy:
            tree = ast.parse((ADDON / rel).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = {a.name.split(".")[0] for a in node.names}
                    self.assertFalse({"bpy", "bmesh", "mathutils"} & names, rel)
                    if rel in no_numpy:
                        self.assertNotIn("numpy", names, rel)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    self.assertNotIn(top, {"bpy", "bmesh", "mathutils"}, rel)
                    if rel in no_numpy:
                        self.assertNotIn("numpy", {top}, rel)

    def test_schema_validation_registry_and_discovery_wiring(self):
        self.assertIn("body_jiggle_ops", action_catalog.ACTION_SCHEMAS)
        min_ex = ex.minimal_example_for_action("body_jiggle_ops")
        canon = action_catalog.validate_operation(min_ex)
        self.assertEqual(canon["parameters"]["operation"], "INSPECT")

        # Every operation validates cleanly (scene-level op uses scene handle)
        scene_handle = min_ex["target"]
        for op_name, extra in (
            ("INSPECT", {}),
            ("SETUP", {"mode": "AUTO", "preset": "NATURAL", "support": "NONE", "amount": 1.0}),
            ("UPDATE", {"mode": "BONE", "preset": "SOFT", "support": "LIGHT", "loop": True}),
            ("ADJUST_REGIONS", {"region_overrides": [{"region": "BREAST_L", "enabled": True, "radii": [0.06, 0.05, 0.06]}]}),
            ("TEST_BOUNCE", {"preset": "STYLIZED"}),
            ("EXPORT_PHYSICS", {"export_target": "VRM", "export_mode": "RUNTIME"}),
            ("REMOVE", {}),
        ):
            op = {"kind": "body_jiggle_ops", "target": scene_handle, "parameters": {"operation": op_name, **extra}}
            v = action_catalog.validate_operation(op)
            self.assertEqual(v["parameters"]["operation"], op_name)

        # Invalid enum or out-of-range parameters are rejected
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "body_jiggle_ops", "target": scene_handle,
                "parameters": {"operation": "SETUP", "preset": "EXTREME_BOGUS"},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "body_jiggle_ops", "target": scene_handle,
                "parameters": {"operation": "SETUP", "amount": 9.5},
            })

        # Read-only operations and V400 registry entries
        self.assertIn(("body_jiggle_ops", "INSPECT"), v4r._READ_ONLY_V400_OPS)
        self.assertIn(("body_jiggle_ops", "TEST_BOUNCE"), v4r._READ_ONLY_V400_OPS)
        self.assertNotIn(("body_jiggle_ops", "SETUP"), v4r._READ_ONLY_V400_OPS)
        self.assertIn("body_jiggle_ops", v4r.V400_REF_SPECS)

        # Feature guide, signature card, discovery guide, external MCP catalog
        guide = next((g for g in feature_guide.GUIDES if g.id == "body_jiggle"), None)
        self.assertIsNotNone(guide)
        self.assertIn("body_jiggle_ops", guide.agent)
        card_txt = asc.signature_for_kind("body_jiggle_ops")
        self.assertIn("body_jiggle_ops", card_txt)
        self.assertIn("body_jiggle_ops", agent_discovery_guides.render_guide("beyond-blender"))
        hits = agent_discovery_guides.search_feature_catalog("breast jiggle")
        self.assertTrue(any(m.get("id") == "body_jiggle" for m in hits.get("matches", ())), hits)
        import json
        full_tools = external_mcp_tools.app_tools("full")
        self.assertIn("body_jiggle_ops", json.dumps(full_tools))
        # stated() preserves ONLY explicitly supplied fields (zero default-clobbering on UPDATE!)
        upd_c = action_catalog.validate_operation({
            "kind": "body_jiggle_ops", "target": scene_handle,
            "parameters": {"operation": "UPDATE", "preset": "SOFT"},
        })
        self.assertEqual(set(upd_c["parameters"].keys()), {"operation", "preset"})

    def test_bone_matcher_handles_ecosystems_and_rejects_false_positives(self):
        # Rigify: prefers control breast.L over DEF-breast.L
        rigify_bones = ["spine.003", "breast.L", "breast.R", "DEF-breast.L", "DEF-breast.R", "button_chest.L", "butt.L", "butt.R"]
        m = bj_spec.match_existing_jiggle_bones(rigify_bones)
        self.assertEqual(m["BREAST_L"], "breast.L")
        self.assertEqual(m["BREAST_R"], "breast.R")
        self.assertEqual(m["GLUTE_L"], "butt.L")
        self.assertEqual(m["GLUTE_R"], "butt.R")

        # VRoid / VRM (Bust1 preferred over Bust2)
        vroid_bones = ["J_Bip_C_Chest", "J_Sec_L_Bust1", "J_Sec_R_Bust1", "J_Sec_L_Bust2", "J_Sec_R_Bust2"]
        m2 = bj_spec.match_existing_jiggle_bones(vroid_bones)
        self.assertEqual(m2["BREAST_L"], "J_Sec_L_Bust1")
        self.assertEqual(m2["BREAST_R"], "J_Sec_R_Bust1")

        # DAZ Genesis
        daz_bones = ["chestUpper", "lPectoral", "rPectoral", "lGlute", "rGlute"]
        m3 = bj_spec.match_existing_jiggle_bones(daz_bones)
        self.assertEqual(m3["BREAST_L"], "lPectoral")
        self.assertEqual(m3["BREAST_R"], "rPectoral")
        self.assertEqual(m3["GLUTE_L"], "lGlute")
        self.assertEqual(m3["GLUTE_R"], "rGlute")

        # MMD Japanese
        mmd_bones = ["上半身2", "左胸", "右胸", "左尻", "右尻"]
        m4 = bj_spec.match_existing_jiggle_bones(mmd_bones)
        self.assertEqual(m4["BREAST_L"], "左胸")
        self.assertEqual(m4["BREAST_R"], "右胸")
        self.assertEqual(m4["GLUTE_L"], "左尻")
        self.assertEqual(m4["GLUTE_R"], "右尻")

        # False positives excluded
        junk_bones = ["button_chest.L", "button_coat.R", "butterfly.L", "breastplate_armor.L", "hips"]
        m5 = bj_spec.match_existing_jiggle_bones(junk_bones)
        self.assertEqual(m5, {})

    def test_preset_and_support_monotonicity(self):
        p_firm = bj_spec.resolve_region_params("BREAST_L", "FIRM", "NONE")
        p_nat = bj_spec.resolve_region_params("BREAST_L", "NATURAL", "NONE")
        p_soft = bj_spec.resolve_region_params("BREAST_L", "SOFT", "NONE")
        self.assertGreater(p_firm["frequency_hz"], p_nat["frequency_hz"])
        self.assertGreater(p_nat["frequency_hz"], p_soft["frequency_hz"])
        self.assertLess(p_firm["limit_down"], p_soft["limit_down"])

        s_none = bj_spec.resolve_region_params("BREAST_L", "NATURAL", "NONE")
        s_light = bj_spec.resolve_region_params("BREAST_L", "NATURAL", "LIGHT")
        s_fit = bj_spec.resolve_region_params("BREAST_L", "NATURAL", "FITTED")
        s_tight = bj_spec.resolve_region_params("BREAST_L", "NATURAL", "TIGHT")
        self.assertLess(s_none["frequency_hz"], s_light["frequency_hz"])
        self.assertLess(s_light["frequency_hz"], s_fit["frequency_hz"])
        self.assertLess(s_fit["frequency_hz"], s_tight["frequency_hz"])
        self.assertGreater(s_none["limit_down"], s_tight["limit_down"])


class ClosedFormSolverTests(unittest.TestCase):
    def test_exact_propagator_matches_rk4_across_all_damping_regimes(self):
        dt = 1.0 / 30.0
        omega = 2.0 * math.pi * 2.8
        n = 45
        t = np.arange(n, dtype=np.float64) * dt
        forcing = 4.2 * np.sin(7.1 * t + 0.4) - 1.8 * np.cos(3.7 * t)

        for zeta in (0.0, 0.2, 1.0, 3.0):
            xs = bj_solver.solve_oscillator_axis(forcing, omega, zeta, dt, cuts=None, loop=False)
            ref_x = _rk4_reference_1d(forcing, dt, omega, zeta)
            err = float(np.max(np.abs(xs - ref_x)))
            self.assertLess(err, 1e-9, f"zeta={zeta} RK4 err={err}")

    def test_unconditional_stability_extreme_omega_and_dt(self):
        for omega, zeta, dt in ((500.0, 0.05, 1.0), (500.0, 50.0, 0.5), (0.0, 0.5, 0.04), (1e-6, 1.0, 1.0)):
            A = bj_solver.propagator(omega, zeta, dt)
            self.assertEqual(A.shape, (2, 2))
            self.assertTrue(np.all(np.isfinite(A)))
            self.assertLessEqual(float(np.max(np.abs(A))), 1000.0)

    def test_frame_rate_invariance_24fps_vs_60fps(self):
        params = bj_spec.resolve_region_params("BREAST_L", "NATURAL", "NONE")

        def _sample(fps):
            n = int(fps) + 1
            t = np.arange(n, dtype=np.float64) / fps
            pos = np.zeros((n, 3), dtype=np.float64)
            pos[:, 2] = 0.06 * np.sin(2.0 * math.pi * 2.0 * t)
            rots = np.repeat(np.eye(3, dtype=np.float64)[None, :, :], n, axis=0)
            res = bj_solver.solve_region_trajectory(
                pos, rots, np.eye(3, dtype=np.float64), params,
                fps=float(fps), radius=0.065, lever_length=0.06, loop=False,
            )
            return res["disp_local"]

        d24 = _sample(24)
        d60 = _sample(60)
        diffs = [float(np.linalg.norm(d24[2 * k] - d60[5 * k])) for k in range(1, 12)]
        self.assertLess(max(diffs), 0.005, f"24fps vs 60fps max diff={max(diffs)}")

    def test_exact_periodic_loop_closure_and_zero_rest_sag(self):
        params = bj_spec.resolve_region_params("BREAST_L", "SOFT", "NONE")
        n = 37
        t = np.arange(n, dtype=np.float64) / 36.0
        pos = np.zeros((n, 3), dtype=np.float64)
        pos[:, 2] = 0.04 * np.sin(2.0 * math.pi * t)
        pos[:, 1] = 0.02 * np.cos(2.0 * math.pi * t)
        rots = np.repeat(np.eye(3, dtype=np.float64)[None, :, :], n, axis=0)
        res = bj_solver.solve_region_trajectory(
            pos, rots, np.eye(3, dtype=np.float64), params,
            fps=36.0, radius=0.065, lever_length=0.06, loop=True,
        )
        seam = float(np.linalg.norm(res["disp_local"][0] - res["disp_local"][-1]))
        self.assertLess(seam, 1e-10, f"Loop seam mismatch={seam}")

        # Stationary rest pose => exact zero displacement, identity scale
        rest_pos = np.tile(np.array([0.08, -0.10, 1.24]), (25, 1))
        rest_rots = np.repeat(np.eye(3, dtype=np.float64)[None, :, :], 25, axis=0)
        rest = bj_solver.solve_region_trajectory(
            rest_pos, rest_rots, np.eye(3, dtype=np.float64), params,
            fps=24.0, radius=0.065, lever_length=0.06, loop=False,
        )
        self.assertLess(float(np.max(np.abs(rest["disp_local"]))), 1e-12)
        self.assertLess(float(np.max(np.abs(rest["scale"] - 1.0))), 1e-12)

    def test_cut_teleport_resets_without_overshoot_and_asymmetric_clamping(self):
        params = bj_spec.resolve_region_params("BREAST_L", "STYLIZED", "NONE", {"amount": 1.5})
        n = 40
        pos = np.zeros((n, 3), dtype=np.float64)
        pos[20:, 0] = 6.0  # Instantaneous 6-meter teleport cut at frame 20
        rots = np.repeat(np.eye(3, dtype=np.float64)[None, :, :], n, axis=0)
        res = bj_solver.solve_region_trajectory(
            pos, rots, np.eye(3, dtype=np.float64), params,
            fps=24.0, radius=0.065, lever_length=0.06, loop=False,
        )
        self.assertIn(20, res["cuts"])
        self.assertLess(float(np.max(np.abs(res["disp_local"]))), 1e-6)

        # Violent upward & outward jerk tests inward (-Y in anchor frame where +Y is outward) clamp & volume conservation
        pos_hit = np.zeros((30, 3), dtype=np.float64)
        pos_hit[5:10, 2] = np.linspace(0.0, 2.0, 5)
        pos_hit[10:, 2] = 2.0
        pos_hit[5:10, 1] = np.linspace(0.0, 1.5, 5)
        pos_hit[10:, 1] = 1.5
        hit = bj_solver.solve_region_trajectory(
            pos_hit, np.repeat(np.eye(3)[None, :, :], 30, axis=0), np.eye(3), params,
            fps=24.0, radius=0.065, lever_length=0.06,
        )
        # Inward (-Y in anchor frame where +Y is outward) is tightly clamped well below outward limit
        self.assertGreater(float(np.min(hit["disp_local"][:, 1])), -0.025)
        # Volume preservation: product of scale components == 1.0
        vols = np.prod(hit["scale"], axis=1)
        self.assertLess(float(np.max(np.abs(vols - 1.0))), 1e-5)

    def test_cross_engine_parameter_mapping_and_rdp_reducer(self):
        p_firm = bj_spec.resolve_region_params("BREAST_L", "FIRM", "NONE")
        p_soft = bj_spec.resolve_region_params("BREAST_L", "SOFT", "NONE")
        rt_firm = bj_solver.convert_to_runtime_params(p_firm["frequency_hz"], p_firm["damping_ratio"], 0.065)
        rt_soft = bj_solver.convert_to_runtime_params(p_soft["frequency_hz"], p_soft["damping_ratio"], 0.065)
        self.assertGreater(rt_firm["vrm"]["stiffness"], rt_soft["vrm"]["stiffness"])
        self.assertGreater(rt_firm["vrchat"]["pull"], rt_soft["vrchat"]["pull"])
        self.assertGreater(rt_firm["godot"]["stiffness"], rt_soft["godot"]["stiffness"])
        self.assertGreater(rt_firm["unreal"]["kawaii_physics"]["Stiffness"], rt_soft["unreal"]["kawaii_physics"]["Stiffness"])

        # RDP keyframe reducer preserves endpoints & cuts with tight error
        frames = list(range(1, 61))
        vals = np.sin(np.linspace(0.0, 2.0 * math.pi, 60))
        kept, is_const = bj_solver.reduce_keyframes(frames, vals, tol=0.01, cut_indices=(25,))
        self.assertFalse(is_const)
        self.assertIn(0, kept)
        self.assertIn(25, kept)
        self.assertIn(59, kept)
        self.assertLess(len(kept), len(vals))


class RegionDetectorAndWeightsTests(unittest.TestCase):
    def test_detector_across_held_out_body_archetypes(self):
        # 1. Standard female silhouette -> all 4 regions detected cleanly
        v_f, _n_f, bones = _make_synthetic_humanoid_mesh(breast_prom=0.055, glute_prom=0.048)
        det_f = bj_regions.detect_body_regions(v_f, bones)
        self.assertEqual(det_f["anchor_bones"]["Chest"], "Chest")
        self.assertEqual(det_f["anchor_bones"]["Hips"], "Hips")
        for rkey in ("BREAST_L", "BREAST_R", "GLUTE_L", "GLUTE_R"):
            self.assertTrue(det_f["regions"][rkey]["enabled"], rkey)
            self.assertGreater(det_f["regions"][rkey]["radius_mean"], 0.03)
        self.assertGreater(det_f["regions"]["BREAST_L"]["apex_world"][0], 0.03)
        self.assertLess(det_f["regions"]["BREAST_R"]["apex_world"][0], -0.03)
        self.assertLess(det_f["regions"]["BREAST_L"]["apex_world"][1], -0.10)
        self.assertGreater(det_f["regions"]["GLUTE_L"]["apex_world"][1], 0.10)

        # 2. Flat chest + glutes -> glutes enabled, flat chest disabled unless forced
        v_flat, _, _ = _make_synthetic_humanoid_mesh(breast_prom=0.0, glute_prom=0.045)
        det_flat = bj_regions.detect_body_regions(v_flat, bones)
        self.assertFalse(det_flat["regions"]["BREAST_L"]["enabled"])
        self.assertTrue(det_flat["regions"]["GLUTE_L"]["enabled"])

        # 3. Stylized busty -> larger prominence than subtle
        v_sub, _, _ = _make_synthetic_humanoid_mesh(breast_prom=0.025, breast_rad=0.045)
        v_bus, _, _ = _make_synthetic_humanoid_mesh(breast_prom=0.095, breast_rad=0.090)
        det_sub = bj_regions.detect_body_regions(v_sub, bones)
        det_bus = bj_regions.detect_body_regions(v_bus, bones)
        self.assertGreater(det_bus["regions"]["BREAST_L"]["prominence"], det_sub["regions"]["BREAST_L"]["prominence"])

        # 4. Skirted lower body flags glutes as ambiguous / needs_check
        v_sk, _, _ = _make_synthetic_humanoid_mesh(breast_prom=0.055, glute_prom=0.045, skirt=True)
        det_sk = bj_regions.detect_body_regions(v_sk, bones, force_enable=True)
        self.assertTrue(det_sk["regions"]["GLUTE_L"]["needs_check"] or det_sk["regions"]["GLUTE_L"]["classification"] == "AMBIGUOUS")

    def test_weights_zero_back_leakage_garment_lockstep_and_zero_drift_stealing(self):
        verts, nrms, bones = _make_synthetic_humanoid_mesh(breast_prom=0.055, glute_prom=0.048)
        det = bj_regions.detect_body_regions(verts, bones)
        rw = bj_weights.compute_body_weights(verts, nrms, det["regions"])

        # Back ribcage vertices (y > 0.05, z > 1.15) must have ZERO breast weight
        back_chest = (verts[:, 1] > 0.05) & (verts[:, 2] > 1.15)
        self.assertTrue(np.any(back_chest))
        self.assertEqual(float(np.max(rw["BREAST_L"][back_chest])), 0.0)
        self.assertEqual(float(np.max(rw["BREAST_R"][back_chest])), 0.0)

        # Front pelvis vertices (y < -0.05, z < 1.02) must have ZERO glute weight
        front_pelvis = (verts[:, 1] < -0.05) & (verts[:, 2] < 1.02)
        self.assertTrue(np.any(front_pelvis))
        self.assertEqual(float(np.max(rw["GLUTE_L"][front_pelvis])), 0.0)
        self.assertEqual(float(np.max(rw["GLUTE_R"][front_pelvis])), 0.0)

        # Total weight across all 4 regions <= 1.0 everywhere
        w_sum = sum(rw.values())
        self.assertLessEqual(float(np.max(w_sum)), 1.0 + 1e-6)
        self.assertGreater(float(np.max(rw["BREAST_L"])), 0.7)

        # Garment transfer: thin shirt 4mm outside body ignores garment normals & matches body weights
        garment_verts = verts + nrms * 0.004
        g_rw = bj_weights.transfer_garment_weights(garment_verts, verts, rw, det["regions"])
        self.assertGreater(float(np.max(g_rw["BREAST_L"])), 0.7)
        # Lockstep residual check
        n_v = len(verts)
        base_weights = [{"Chest": 0.7, "Spine": 0.15, "Shoulder.L": 0.10, "Shoulder.R": 0.05} for _ in range(n_v)]
        resid = bj_weights.compute_lockstep_residual(base_weights, g_rw, {"BREAST_L": "Chest", "BREAST_R": "Chest"})
        self.assertLessEqual(resid, 0.35)

        # Zero-drift anchor weight stealing with 4-influence cap
        res_red = bj_weights.compute_bone_weight_redistribution(
            base_weights,
            {"BREAST_L": rw["BREAST_L"], "BREAST_R": rw["BREAST_R"]},
            {"BREAST_L": "Chest", "BREAST_R": "Chest"},
            {"BREAST_L": "jiggle_breast.L", "BREAST_R": "jiggle_breast.R"},
            max_influences=4,
        )
        new_w, backup = res_red["weights"], res_red["backup"]
        self.assertGreater(len(backup), 0)
        for vi_s in backup:
            vi = int(vi_s)
            row = new_w[vi]
            self.assertLessEqual(len(row), 4)
            self.assertAlmostEqual(sum(row.values()), 1.0, places=5)
            expected_b = "jiggle_breast.L" if rw["BREAST_L"][vi] > rw["BREAST_R"][vi] else "jiggle_breast.R"
            self.assertIn(expected_b, row)
        self.assertGreaterEqual(len(res_red["modified_indices"]), len(backup))


class CompanionsVrmAndCardTests(unittest.TestCase):
    def test_vrm_mapping_soft_tissue_springs_have_no_collider_groups(self):
        bone_names = [
            "Hips", "Spine", "Chest", "Head",
            "jiggle_breast.L", "jiggle_glute.L", "J_Sec_L_Bust1", "J_Sec_R_Bust1",
            "hair_front_01", "hair_front_02",
        ]
        parent_map = {
            "Spine": "Hips", "Chest": "Spine", "Head": "Chest",
            "jiggle_breast.L": "Chest", "jiggle_glute.L": "Hips",
            "J_Sec_L_Bust1": "Chest", "J_Sec_R_Bust1": "Chest",
            "hair_front_01": "Head", "hair_front_02": "hair_front_01",
        }
        humanoid_map = {"hips": "Hips", "spine": "Spine", "chest": "Chest", "head": "Head"}
        springs, _cols = vrm_mapping.auto_detect_spring_bones(bone_names, parent_map, humanoid_map)
        by_root = {s["bones"][0]: s for s in springs}
        for soft_b in ("jiggle_breast.L", "jiggle_glute.L", "J_Sec_L_Bust1", "J_Sec_R_Bust1"):
            self.assertIn(soft_b, by_root)
            self.assertEqual(list(by_root[soft_b]["collider_groups"]), [])
            self.assertEqual(float(by_root[soft_b]["gravity_power"]), 0.0)
        self.assertIn("hair_front_01", by_root)
        self.assertTrue(len(by_root["hair_front_01"]["collider_groups"]) > 0)

    def test_breast_medial_cleavage_clamp_blocks_inward_not_outward(self):
        # For BREAST_L with X = Y x Z (+Y forward = (0,-1,0), +Z up = (0,0,1)), +X points right (inward/medial)!
        r_rest = np.column_stack([[-1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, 1.0]])
        params = bj_spec.resolve_region_params("BREAST_L", preset="STYLIZED", overrides={"amount": 1.5, "gravity_scale": 0.0})
        n = 48
        # Strong lateral impulse pushing BREAST_L inward (+X local -> -X world acceleration -> +X inertial forcing)
        pos_in = np.zeros((n, 3), dtype=np.float64)
        pos_out = np.zeros((n, 3), dtype=np.float64)
        t = np.arange(n, dtype=np.float64) / 60.0
        # Ramp world +X (anchor accelerates +X -> inertia pushes tissue toward -X world = +X local = INWARD medial!)
        pos_in[:, 0] = 0.20 * np.sin(2.0 * math.pi * 2.0 * t)
        pos_in[10:, 0] += 0.15 * np.clip((t[10:] - t[10]) * 6.0, 0.0, 1.0) ** 2
        pos_out[:, 0] = -pos_in[:, 0]
        rot = np.repeat(r_rest[None, :, :], n, axis=0)
        sol_in = bj_solver.solve_region_trajectory(
            pos_in, rot, r_rest, params, fps=60.0, radius=0.08, lever_length=0.06, medial_gap=0.012,
        )
        # Positive local X (inward toward cleavage for BREAST_L) must NEVER exceed half_gap = 0.006 m!
        max_inward = float(np.max(sol_in["disp_local"][:, 0]))
        max_outward = float(np.max(-sol_in["disp_local"][:, 0]))
        self.assertLessEqual(max_inward, 0.006001)
        self.assertGreater(max_outward, 0.008)

    def test_periodic_loop_acceleration_and_vrm_pole_renormalization_and_cm_scene(self):
        # Periodic acceleration wrap matches analytical -w^2 sin(wt) at frame 0 and N-1
        n = 61  # duplicate end frame
        dt = 1.0 / 60.0
        t = np.arange(n) * dt
        w = 2.0 * math.pi * 1.0
        pos = np.zeros((n, 3), dtype=np.float64)
        pos[:, 2] = 0.1 * np.cos(w * t)
        acc = bj_solver.compute_accelerations(pos, dt, loop=True)
        expected_0 = -0.1 * (w ** 2)
        self.assertAlmostEqual(float(acc[0, 2]), expected_0, delta=0.05)
        self.assertAlmostEqual(float(acc[-1, 2]), expected_0, delta=0.05)

        # Pole-matched VRM/Godot drag matches Kawaii length-renormalized damping (less over-damped than 1 - a)
        rt = bj_solver.convert_to_runtime_params(2.8, 0.28, 0.065)
        self.assertAlmostEqual(rt["vrm"]["drag_force"], rt["unreal"]["kawaii_physics"]["Damping"], places=4)
        self.assertLess(rt["vrm"]["drag_force"], 0.12)

        # Centimeter-scale scene (unit_scale=0.01, body_height=170.0) scales gravity & motion 100x in scene units!
        r_rest = np.eye(3, dtype=np.float64)
        params = bj_spec.resolve_region_params("BREAST_L", preset="NATURAL")
        p_m, rot_m, fps = bj_solver.generate_test_bounce_trajectory([0.0, 0.0, 1.2], r_rest, body_height=1.7, fps=60.0)
        sol_m = bj_solver.solve_region_trajectory(p_m, rot_m, r_rest, params, fps=fps, body_height=1.7, radius=0.06, lever_length=0.06, unit_scale=1.0)
        sol_cm = bj_solver.solve_region_trajectory(p_m * 100.0, rot_m, r_rest, params, fps=fps, body_height=170.0, radius=6.0, lever_length=6.0, unit_scale=0.01)
        self.assertAlmostEqual(sol_cm["peak_offset_m"] / max(1e-9, sol_m["peak_offset_m"]), 100.0, delta=2.0)

    def test_spatial_hash_garment_transfer_handles_large_body_low_mem(self):
        # 6,000 body vertices + 2,500 garment vertices triggers spatial hash path (> 2500 candidates)
        rng = np.random.default_rng(42)
        verts = rng.uniform([-0.22, -0.18, 0.80], [0.22, 0.18, 1.45], size=(6000, 3))
        g_verts = verts[:2500] + np.array([0.0, -0.008, 0.0])
        reg = {
            "BREAST_L": {
                "enabled": True, "base_world": [0.08, -0.09, 1.24], "apex_world": [0.08, -0.16, 1.24],
                "axis_x_world": [-1.0, 0.0, 0.0], "axis_y_world": [0.0, -1.0, 0.0], "axis_z_world": [0.0, 0.0, 1.0],
                "radii": [0.08, 0.08, 0.08], "radius_mean": 0.08, "lever_length": 0.07,
            },
        }
        bw = bj_weights.compute_body_weights(verts, None, reg)
        gw = bj_weights.transfer_garment_weights(g_verts, verts, bw, reg)
        self.assertGreater(float(np.max(gw["BREAST_L"])), 0.75)

    def test_vrchat_godot_and_unreal_companions_emit_valid_artifacts(self):
        rt = bj_solver.convert_to_runtime_params(2.8, 0.28, 0.065, region_key="BREAST_L")
        chains = [
            {
                "region": "BREAST_L",
                "name": "BodyJiggle_BREAST_L",
                "bone_name": "jiggle_breast.L",
                "parent_bone": "Chest",
                "head": (0.08, -0.09, 1.24),
                "tail": (0.08, -0.155, 1.24),
                "outward_z": (0.0, -1.0, 0.0),
                "length": 0.065,
                **rt,
            },
        ]
        bone_entries = [
            {"name": "Chest", "path": "Armature/Hips/Spine/Chest"},
            {"name": "jiggle_breast.L", "path": "Armature/Hips/Spine/Chest/jiggle_breast.L"},
        ]

        # VRChat PhysBone v1.1 manifest + non-colliding C# companion with consent-safe defaults
        vrc_m = vrchat_companion.build_vrchat_jiggle_manifest(
            asset_name="HeroAvatar", fbx_filename="HeroAvatar.fbx",
            bone_entries=bone_entries, chains=chains,
        )
        self.assertEqual(len(vrc_m["chains"]), 1)
        pb = vrc_m["chains"][0]["physbone_v1_1"]
        self.assertEqual(pb["version"], "Version_1_1")
        self.assertIs(pb["allow_collision"], False)
        self.assertIs(pb["allow_grabbing"], False)
        self.assertIs(pb["allow_posing"], False)
        cs_jiggle = vrchat_companion_unity.generate_unity_companion_cs(manifest=vrc_m)
        cs_hair = vrchat_companion_unity.generate_unity_companion_cs(manifest=None)
        self.assertIn("class AngeloBodyJiggleVRChatSetup", cs_jiggle)
        self.assertIn("class AngeloHairVRChatSetup", cs_hair)
        self.assertNotIn("class AngeloHairVRChatSetup", cs_jiggle)
        self.assertIn("allowCollision", cs_jiggle)
        self.assertIn("allowGrabbing", cs_jiggle)
        self.assertIn("allowPosing", cs_jiggle)
        self.assertIn("Version_1_1", cs_jiggle)
        self.assertIn("endpointPosition", cs_jiggle)

        # Godot 4.6+ SpringBoneSimulator3D JSON + GDScript
        gd_m = companion_godot.build_godot_jiggle_manifest("HeroAvatar", chains)
        self.assertEqual(gd_m["target_engine"], "Godot 4.6+")
        self.assertEqual(len(gd_m["chains"]), 1)
        gd_script = companion_godot.generate_godot_post_import_gd(gd_m)
        self.assertIn("EditorScenePostImport", gd_script)
        self.assertIn("SpringBoneSimulator3D", gd_script)
        self.assertIn("BONE_DIRECTION_PLUS_Y", gd_script)
        self.assertIn("valid_cfgs.size()", gd_script)

        # Unreal 5 experimental AnimDynamics + KawaiiPhysics
        ue_m = companion_unreal.build_unreal_jiggle_manifest("HeroAvatar", chains)
        self.assertTrue(ue_m["experimental"])
        self.assertEqual(len(ue_m["chains"]), 1)
        ue_snip = companion_unreal.generate_unreal_anim_dynamics_snippet(ue_m)
        self.assertIn("EXPERIMENTAL", ue_snip.upper())
        self.assertIn("AnimGraphNode_AnimDynamics", ue_snip)
        self.assertIn("bOverrideLinearDamping=True", ue_snip)
        self.assertIn("bOverrideAngularDamping=True", ue_snip)
        self.assertIn("AngularConstraintType=Angular", ue_snip)
        self.assertNotIn("bAngularLimits=True", ue_snip)

    def test_animator_pack_body_jiggle_card_section_sync_and_version_invalidation(self):
        from test_native_tension_map import FakeView

        # Verify card syncs persisted BONE mode/SOFT/FITTED state on open (never resets to MESH/NATURAL!)
        bone_snap = ap_text.Snapshot(
            armature_name="HeroRig", jiggle_configured=True, jiggle_mode="BONE",
            jiggle_preset="SOFT", jiggle_support="FITTED", jiggle_amount="0.70",
            jiggle_breast=True, jiggle_glute=False, jiggle_loop=True, jiggle_asym=False,
            jiggle_needs_check=False, jiggle_anim_changed=False, jiggle_enabled_count=2,
            jiggle_state_sig="uid1:1:BONE:SOFT:FITTED:0.70:1010",
            action_range_text="f1–24",
        )
        cur = [bone_snap]
        src = types.SimpleNamespace(snapshot=lambda: cur[0], apply=lambda *a, **kw: (True, "success", "ok", ""))
        card = animator_pack_card.AnimatorPackCard(src)
        v1 = card.version()
        self.assertEqual(card.jiggle_mode, "BONE")
        self.assertEqual(card.jiggle_preset, "SOFT")
        self.assertEqual(card.jiggle_support, "FITTED")
        self.assertEqual(card.jiggle_amount, "0.70")
        self.assertFalse(card.jiggle_glute)
        self.assertTrue(card.jiggle_loop)

        # Selecting target_tab='jiggle' collapses puppet section so Body Jiggle lands above the fold
        card.select_target_tab("jiggle")
        self.assertFalse(card.puppet_open)
        self.assertTrue(card.pose_lib_open)
        self.assertEqual(card.pose_lib_tab, "JIGGLE")
        v2 = card.version()
        self.assertNotEqual(v1, v2)

        # External anim_changed update must invalidate version()
        cur[0] = ap_text.Snapshot(
            armature_name="HeroRig", jiggle_configured=True, jiggle_mode="BONE",
            jiggle_preset="SOFT", jiggle_support="FITTED", jiggle_amount="0.70",
            jiggle_breast=True, jiggle_glute=False, jiggle_loop=True, jiggle_asym=False,
            jiggle_needs_check=False, jiggle_anim_changed=True, jiggle_enabled_count=2,
            jiggle_state_sig="uid1:1:BONE:SOFT:FITTED:0.70:1010",
            action_range_text="f1–24",
        )
        self.assertNotEqual(v2, card.version())

        # Verify every chip kind emitted by card_section.py is valid in ui_kit_status.CHIP_KINDS (prevents KeyError on draw!)
        from angelo_agent import ui_kit_status
        for snap in (
            ap_text.Snapshot(armature_name="HeroRig", jiggle_configured=False, action_range_text="f1–24"),
            ap_text.Snapshot(
                armature_name="HeroRig", jiggle_configured=True, jiggle_mode="MESH",
                jiggle_needs_check=True, jiggle_anim_changed=True, jiggle_enabled_count=0,
                jiggle_state_sig="uid2:1:MESH:NATURAL:NONE:1.0:0001", action_range_text="f1–24",
            ),
            bone_snap,
        ):
            src_i = types.SimpleNamespace(snapshot=lambda s=snap: s, apply=lambda *a, **kw: (True, "success", "ok", ""))
            card_i = animator_pack_card.AnimatorPackCard(src_i)
            card_i.select_target_tab("jiggle")
            b = kit.Builder(FakeView(), 1.0, 380.0, kit.UiState(), padding=16)
            orig_chips = b.chips
            seen_chip_kinds = []

            def _record_chips(items, _orig=orig_chips):
                for kind, _lbl in items:
                    seen_chip_kinds.append(kind)
                return _orig(items)

            b.chips = _record_chips
            card_section.build_body_jiggle_section(card_i, b, snap, embed=True)
            for ck in seen_chip_kinds:
                self.assertIn(ck, ui_kit_status.CHIP_KINDS, f"Invalid chip kind {ck!r}")
            plan = b.place(10, 700, False, (1280, 720))
            actions = {h[1] for h in plan.hits}
            if snap.jiggle_configured:
                self.assertIn("jiggle_update", actions)
                self.assertIn("jiggle_test_bounce", actions)
                self.assertIn("jiggle_remove", actions)
            else:
                self.assertIn("jiggle_setup", actions)

    def test_piecewise_solver_vertical_squash_rigify_anchor_and_cluster_weights(self):
        # 1. Piecewise asymmetric oscillator: exact rest zero, exact periodic loop closure, asymmetric response
        dt = 1.0 / 24.0
        n = 49
        t = np.arange(n, dtype=np.float64) * dt
        forcing = 8.0 * np.sin(2.0 * math.pi * t / (48.0 * dt))
        w = 2.0 * math.pi * 2.4
        xs = bj_solver.solve_oscillator_axis_piecewise(
            forcing, 1.15 * w, 0.25, 0.88 * w, 0.20, dt, loop=True,
        )
        self.assertLess(abs(float(xs[0] - xs[-1])), 1e-10, "Piecewise periodic loop must close tightly")
        # Softer negative branch (0.88*w) produces deeper negative excursion than stiffer positive branch (1.15*w)
        self.assertGreater(abs(float(xs.min())), abs(float(xs.max())))
        xs_zero = bj_solver.solve_oscillator_axis_piecewise(
            np.zeros(n), 1.15 * w, 0.25, 0.88 * w, 0.20, dt, loop=True,
        )
        self.assertLess(float(np.max(np.abs(xs_zero))), 1e-12)

        # 2. Pure vertical bounce drives volume-preserving squash-and-stretch (sx*sy*sz == 1.0)
        disp_v = np.array([[0.0, 0.0, -0.025], [0.0, 0.0, 0.0], [0.0, 0.0, 0.025]], dtype=np.float64)
        _locs, _quats, scales = bj_solver.displacement_to_trs(disp_v, lever_length=0.08, squash_strength=0.65)
        self.assertLess(float(scales[0, 2]), 0.94, "Downward impact must squash vertically (sz < 1)")
        self.assertGreater(float(scales[0, 0]), 1.02, "Downward impact must bulge laterally (sx > 1)")
        self.assertGreater(float(scales[0, 1]), 1.02, "Downward impact must bulge outward (sy > 1)")
        self.assertGreater(float(scales[2, 2]), 1.06, "Upward rebound must elongate vertically (sz > 1)")
        self.assertLess(float(np.max(np.abs(np.prod(scales, axis=1) - 1.0))), 1e-8)

        # 3. Existing breast bone parent (Rigify ORG-spine.003) overrides mid-spine DEF-spine.002 + glute base stays posterior
        verts, _nrms, bones = _make_synthetic_humanoid_mesh(breast_prom=0.055, glute_prom=0.048)
        rigify_bones = list(bones) + [
            {"name": "ORG-spine.003", "head": (0.0, 0.0, 1.20), "tail": (0.0, 0.0, 1.38), "parent": "Spine", "deform": False},
            {"name": "breast.L", "head": (0.085, -0.09, 1.24), "tail": (0.085, -0.16, 1.24), "parent": "ORG-spine.003", "deform": False},
            {"name": "breast.R", "head": (-0.085, -0.09, 1.24), "tail": (-0.085, -0.16, 1.24), "parent": "ORG-spine.003", "deform": False},
        ]
        det = bj_regions.detect_body_regions(verts, rigify_bones)
        self.assertEqual(det["regions"]["BREAST_L"]["anchor_bone"], "ORG-spine.003")
        self.assertEqual(det["regions"]["BREAST_R"]["anchor_bone"], "ORG-spine.003")
        # Glute base must sit strictly on the rear pelvis wall (+Y > 0), never inside the front of the torso!
        self.assertGreater(det["regions"]["GLUTE_L"]["base_world"][1], 0.02)
        self.assertLess(det["regions"]["GLUTE_L"]["lever_length"], 0.14)

        # 4. Rigid-sibling anchor cluster stealing (Rigify DEF-spine + DEF-pelvis.L) yields higher jiggle weight & 0 static delta
        vw = [{"DEF-spine": 0.36, "DEF-pelvis.L": 0.18, "DEF-spine.001": 0.04, "DEF-thigh.L": 0.42}]
        rw_g = {"GLUTE_L": np.array([0.92], dtype=np.float64)}
        red = bj_weights.compute_bone_weight_redistribution(
            vw, rw_g,
            {"GLUTE_L": ("DEF-spine", "DEF-pelvis.L", "DEF-pelvis.R")},
            {"GLUTE_L": "jiggle_glute.L"},
            max_influences=4,
        )
        row = red["weights"][0]
        self.assertGreater(row["jiggle_glute.L"], 0.48)
        self.assertLessEqual(len(row), 4)
        self.assertEqual(red["truncated_count"], 0)
        self.assertEqual(red["static_delta_max"], 0.0)
        self.assertAlmostEqual(sum(row.values()), 1.0, places=6)
        self.assertAlmostEqual(row["DEF-thigh.L"], 0.42, places=6)
        self.assertEqual(red["backup"]["0"]["DEF-pelvis.L"], float(np.float32(0.18)))

    def test_coupled_ipc_cloth_tissue_calibration_zones_clearance_and_gap_metrics(self):
        from angelo_agent.studios.body_jiggle import coupled_ipc as bj_coupled

        # 1. Schema exposes COUPLED_IPC + multi-zone cloth parameters cleanly
        self.assertIn("COUPLED_IPC", bj_spec.JIGGLE_MODES)
        schema_fields = bj_spec.BODY_JIGGLE_SCHEMA["properties"]
        self.assertIn("cloth_fabric", schema_fields)
        self.assertIn("fabric_zone_mode", schema_fields)
        self.assertIn("fabric_zones", schema_fields)
        self.assertIn("ipc_substeps", schema_fields)

        # 2. Monotonic volumetric FLESH_TISSUE Young's modulus across presets & support tiers
        y_firm = bj_coupled.resolve_coupled_tissue_solid("FIRM", "NONE", 1.0)["young"]
        y_nat = bj_coupled.resolve_coupled_tissue_solid("NATURAL", "NONE", 1.0)["young"]
        y_soft = bj_coupled.resolve_coupled_tissue_solid("SOFT", "NONE", 1.0)["young"]
        y_sty = bj_coupled.resolve_coupled_tissue_solid("STYLIZED", "NONE", 1.0)["young"]
        self.assertGreater(y_firm, y_nat)
        self.assertGreater(y_nat, y_soft)
        self.assertGreater(y_soft, y_sty)
        self.assertGreater(
            bj_coupled.resolve_coupled_tissue_solid("NATURAL", "TIGHT", 1.0)["young"],
            bj_coupled.resolve_coupled_tissue_solid("NATURAL", "NONE", 1.0)["young"],
        )

        # 3. Rigged body hold weights: -1.0 rigid outside soft-tissue, positive compliant inside
        w_map = {"BREAST_L": np.array([0.0, 0.02, 0.15, 0.60, 0.95], dtype=np.float64)}
        hold, soft_mask = bj_coupled.compute_rigged_body_hold_weights(w_map, 5, preset="NATURAL", support="NONE")
        self.assertEqual(hold[0], -1.0)
        self.assertEqual(hold[1], -1.0)
        self.assertGreater(hold[2], hold[3])
        self.assertGreater(hold[3], 0.0)
        self.assertAlmostEqual(soft_mask[4], 0.95, places=6)

        # 4. Multi-zone fabric specs & anatomical fabric_of assignment (soft band < base < support cup)
        fabs_anat, descs_anat = bj_coupled.build_multi_zone_fabric_specs("SILK_CHIFFON", fabric_zone_mode="ANATOMICAL")
        self.assertEqual(len(fabs_anat), 4)
        self.assertLess(fabs_anat[1]["warp"], fabs_anat[0]["warp"])      # soft band
        self.assertGreater(fabs_anat[2]["warp"], fabs_anat[0]["warp"])   # support cup
        self.assertLess(fabs_anat[3]["bend_warp"], fabs_anat[0]["bend_warp"])  # supple neckline bridge
        self.assertTrue(all(f["damping"] == 0.0 for f in fabs_anat))

        regions_stub = {
            "BREAST_L": {"enabled": True, "apex_world": [0.08, -0.14, 1.22], "base_world": [0.08, -0.08, 1.22], "axis_y_world": [0.0, -1.0, 0.0], "radii": [0.06, 0.06, 0.06]},
            "BREAST_R": {"enabled": True, "apex_world": [-0.08, -0.14, 1.22], "base_world": [-0.08, -0.08, 1.22], "axis_y_world": [0.0, -1.0, 0.0], "radii": [0.06, 0.06, 0.06]},
        }
        # Triangles in underband, left cup, and center bridge
        g_verts = np.array([
            [0.08, -0.15, 1.15], [0.10, -0.15, 1.15], [0.09, -0.15, 1.16],  # tri 0: underband
            [0.08, -0.15, 1.22], [0.10, -0.15, 1.22], [0.09, -0.15, 1.24],  # tri 1: cup panel
            [-0.01, -0.14, 1.22], [0.01, -0.14, 1.22], [0.00, -0.14, 1.24], # tri 2: center bridge
        ], dtype=np.float64)
        g_tris = np.array([[0, 1, 2], [3, 4, 5], [6, 7, 8]], dtype=np.int32)
        fab_of = bj_coupled.assign_garment_fabric_zones(g_verts, g_tris, regions_stub, zone_descriptors=descs_anat)
        self.assertEqual(fab_of.tolist(), [1, 2, 3])

        # Explicit vertex-group zones override cleanly
        fabs_vg, descs_vg = bj_coupled.build_multi_zone_fabric_specs(
            "COTTON_POPLIN",
            fabric_zones=[{"vertex_group": "CupPanel", "stiffness_scale": 2.0, "bend_scale": 1.5}],
        )
        self.assertEqual(len(fabs_vg), 2)
        vg_w = {"CupPanel": np.array([0, 0, 0, 1, 1, 1, 0, 0, 0], dtype=np.float64)}
        fab_of_vg = bj_coupled.assign_garment_fabric_zones(
            g_verts, g_tris, regions_stub, zone_descriptors=descs_vg, vg_weights_by_name=vg_w,
        )
        self.assertEqual(fab_of_vg.tolist(), [0, 1, 0])

        # 5. Rest-pose clearance pushes penetrating cloth outward without moving already-clear cloth
        b_pts = np.array([[0.0, -0.10, 1.20], [0.08, -0.14, 1.22]], dtype=np.float64)
        b_nrm = np.array([[0.0, -1.0, 0.0], [0.0, -1.0, 0.0]], dtype=np.float64)
        c_pts = np.array([[0.0, -0.099, 1.20], [0.08, -0.145, 1.22]], dtype=np.float64)
        c_adj, n_adj = bj_coupled.resolve_rest_pose_clearance(c_pts, b_pts, b_nrm, min_clearance_m=0.0025)
        self.assertEqual(n_adj, 1)
        self.assertLessEqual(c_adj[0, 1], -0.1024)
        self.assertAlmostEqual(c_adj[1, 1], -0.145, places=6)

        # 6. Gap & vertical cushioning telemetry separates tight sides (~2.4 mm) from draped center bridge (~15 mm)
        body_f0 = np.array([
            [0.0, -0.100, 1.22],   # sternum valley (recessed)
            [0.08, -0.140, 1.22],  # left lobe apex
            [-0.08, -0.140, 1.22], # right lobe apex
            [0.0, 0.0, 1.00],      # rigid torso anchor
        ], dtype=np.float64)
        body_f1 = body_f0.copy()
        body_f1[1:3, 2] -= 0.018  # coupled drop: 18 mm
        uncoupled_f1 = body_f0.copy()
        uncoupled_f1[1:3, 2] -= 0.020  # uncoupled drop: 20 mm -> 10% vertical cushioning
        garm_f0 = np.array([
            [0.08, -0.1424, 1.22],   # left side hugging at 2.4 mm
            [-0.08, -0.1424, 1.22],  # right side hugging at 2.4 mm
            [0.0, -0.1155, 1.22],    # center bridge floating 15.5 mm off sternum
        ], dtype=np.float64)
        garm_f1 = garm_f0.copy()
        garm_f1[:2, 2] -= 0.018
        gm = bj_coupled.compute_cloth_tissue_gap_metrics(
            [body_f0, body_f1], [garm_f0, garm_f1], regions_stub,
            body_soft_mask=np.array([0.0, 0.9, 0.9, 0.0]),
            uncoupled_body_frames=[body_f0, uncoupled_f1],
        )
        self.assertAlmostEqual(gm["median_side_gap_mm"], 2.4, places=1)
        self.assertAlmostEqual(gm["median_center_gap_mm"], 15.5, places=1)
        self.assertEqual(gm["side_within_3mm_pct"], 100.0)
        self.assertTrue(gm["center_drapes_freely"])
        self.assertAlmostEqual(gm["vertical_cushioning_pct"], 10.0, places=1)


if __name__ == "__main__":
    unittest.main()
