# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python host unit tests for Angelo v4.0.0 Limb Twist Ramp & Game-Ready Corrective Bones (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import math
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_signature_card,
    action_v400_registry as v4r,
    agent_catalog_ux,
    agent_discovery_guides,
    card_keep_clear,
    card_kit as kit,
    feature_guide,
    ui_text,
    v330_domain_rig_anim_spec as rig_spec,
)
from angelo_agent.skin_voxel_card import SkinVoxelCard, Snapshot  # noqa: E402
from angelo_agent.studios.twist_corrective import ramp_math as rm  # noqa: E402


class _FakeView:
    _font, _mono = 1, 2

    @staticmethod
    def measure(text, size, font):
        return len(text) * size * (0.60 if font == 2 else 0.52)

    def wrap(self, value, width, size, font):
        out, offset = [], 0
        for paragraph in value.split("\n"):
            line = ""
            for word in paragraph.split(" "):
                trial = (line + " " + word) if line else word
                if line and self.measure(trial, size, font) > width:
                    out.append((line + " ", offset))
                    offset += len(line) + 1
                    line = word
                else:
                    line = trial
            out.append((line, offset))
            offset += len(line) + 1
        return out


VIEW = _FakeView()


def _make_cylinder(rings=13, segs=16, radius=0.06, length=0.30, split_seam=False, extra_island=False):
    """Build a synthetic forearm cylinder along +Y from y=0 to y=length."""
    pts = []
    norms = []
    edges = []
    for r_i in range(rings):
        y = length * (r_i / float(rings - 1))
        for s_i in range(segs):
            ang = 2.0 * math.pi * (s_i / float(segs))
            nx, nz = math.cos(ang), math.sin(ang)
            pts.append((radius * nx, y, radius * nz))
            norms.append((nx, 0.0, nz))
    # Circumferential + axial edges
    for r_i in range(rings):
        base = r_i * segs
        for s_i in range(segs):
            nxt = (s_i + 1) % segs
            if split_seam and s_i == segs - 1:
                # Duplicate seam vertex instead of closing the ring (mimics FBX hard-edge / UV split)
                continue
            edges.append((base + s_i, base + nxt))
        if r_i + 1 < rings:
            nxt_base = (r_i + 1) * segs
            for s_i in range(segs):
                edges.append((base + s_i, nxt_base + s_i))
    if split_seam:
        # Add coincident duplicate seam column at angle=0 connected only to s_i=segs-1
        seam_start = len(pts)
        for r_i in range(rings):
            y = length * (r_i / float(rings - 1))
            pts.append((radius, y, 0.0))
            norms.append((1.0, 0.0, 0.0))
            edges.append((r_i * segs + (segs - 1), seam_start + r_i))
            if r_i + 1 < rings:
                edges.append((seam_start + r_i, seam_start + r_i + 1))
    island_ids = []
    if extra_island:
        # Floating cuff / bracelet centered at y=0.5*length not touching ends
        base_i = len(pts)
        for s_i in range(8):
            ang = 2.0 * math.pi * (s_i / 8.0)
            pts.append(((radius + 0.015) * math.cos(ang), 0.5 * length, (radius + 0.015) * math.sin(ang)))
            norms.append((math.cos(ang), 0.0, math.sin(ang)))
            island_ids.append(base_i + s_i)
        for s_i in range(8):
            edges.append((base_i + s_i, base_i + ((s_i + 1) % 8)))
    return pts, norms, edges, island_ids


def _q_axis_angle(axis, rad):
    ax = rm.v_norm(axis)
    h = 0.5 * rad
    s = math.sin(h)
    return (math.cos(h), ax[0] * s, ax[1] * s, ax[2] * s)


def _q_mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


class SimpleDriverFuncsGuardTests(unittest.TestCase):
    def test_hyperbolic_funcs_removed_and_c_builtins_accepted(self):
        for bad in ("sinh(x)", "cosh(x)", "tanh(x)"):
            with self.assertRaises(ValueError, msg=f"Should reject non-C func: {bad}"):
                rig_spec.validate_simple_driver_expr(bad, var_names=("x",))
        for good in (
            "fabs(x)", "trunc(x)", "int(x)", "fmod(x, 3.14)",
            "smoothstep(0.1, 1.5, atan2(x, y))", "clamp(x, 0, 1)", "lerp(0, 1, x)",
        ):
            rig_spec.validate_simple_driver_expr(good, var_names=("x", "y"))


class TwistMathAndDriverExprTests(unittest.TestCase):
    def test_recommended_twist_count_and_lbs_radius_table(self):
        self.assertEqual(rm.recommended_twist_count(80.0, 0.97), 3)
        self.assertAlmostEqual(rm.predicted_radius_retention(80.0, 2), math.cos(math.radians(20.0)), places=6)
        self.assertGreater(rm.predicted_radius_retention(80.0, 3), 0.97)
        self.assertGreater(rm.predicted_radius_retention(80.0, 4), 0.98)
        self.assertGreater(rm.predicted_radius_retention(80.0, 5), 0.99)
        self.assertEqual(rm.recommended_twist_count(80.0, 0.99), 5)
        self.assertEqual(rm.recommended_twist_count(90.0, 0.99), 6)

    def test_twist_driver_expressions_valid_compact_no_sci_notation(self):
        for mode in ("DISTAL", "PROXIMAL", "BOTH"):
            all_ts, child_ts = rm.node_positions(3, mode)
            self.assertEqual(len(all_ts), 4)
            for tk in child_ts:
                for aligned, axis in ((True, (0.0, 1.0, 0.0)), (False, (0.2, 0.95, -0.24))):
                    expr, vnames = rm.build_twist_driver_expr(tk, mode, child_aligned=aligned, child_axis_in_c=axis)
                    self.assertLessEqual(len(expr.encode("utf-8")), rm.MAX_EXPR_BYTES)
                    self.assertNotIn("e-", expr.lower())
                    self.assertNotIn("e+", expr.lower())
                    rig_spec.validate_simple_driver_expr(expr, var_names=vnames)

    def test_planar_and_cone_triggers_invariance_and_rest_identity(self):
        n_c = (0.0, 0.0, 1.0)
        k_oop = (1.0, 0.0, 0.0)
        a0, a1 = math.radians(20.0), math.radians(100.0)
        expr, vnames = rm.build_planar_trigger_expr(n_c, a0, a1, out_of_plane_k=k_oop, scale_coeff=0.015)
        self.assertLessEqual(len(expr.encode("utf-8")), rm.MAX_EXPR_BYTES)
        rig_spec.validate_simple_driver_expr(expr, var_names=vnames)

        # Rest identity
        q_rest = (1.0, 0.0, 0.0, 0.0)
        self.assertEqual(rm.eval_quat_planar_trigger(q_rest, n_c, a0, a1, out_of_plane_k=k_oop), 0.0)

        # Bending by +70 deg about k = y x n = (1, 0, 0) closes toward +Z
        q_bend = _q_axis_angle((1.0, 0.0, 0.0), math.radians(70.0))
        val_bend = rm.eval_quat_planar_trigger(q_bend, n_c, a0, a1, out_of_plane_k=k_oop)
        self.assertGreater(val_bend, 0.5)

        # Sign-flip invariance (q <-> -q)
        q_neg = tuple(-c for c in q_bend)
        self.assertAlmostEqual(rm.eval_quat_planar_trigger(q_neg, n_c, a0, a1, out_of_plane_k=k_oop), val_bend, places=10)

        # Twist invariance: q_bend * q_twist(tau) must produce IDENTICAL trigger value for any axial twist
        for twist_deg in (-120.0, -45.0, 60.0, 135.0):
            q_tw = _q_mul(q_bend, _q_axis_angle((0.0, 1.0, 0.0), math.radians(twist_deg)))
            self.assertAlmostEqual(rm.eval_quat_planar_trigger(q_tw, n_c, a0, a1, out_of_plane_k=k_oop), val_bend, places=10)

        # Opposite bend (-70 deg) must stay 0.0
        q_ext = _q_axis_angle((1.0, 0.0, 0.0), math.radians(-70.0))
        self.assertEqual(rm.eval_quat_planar_trigger(q_ext, n_c, a0, a1, out_of_plane_k=k_oop), 0.0)

        # Out-of-plane abduction (+80 deg about Z) must be gated to 0.0
        q_abd = _q_axis_angle((0.0, 0.0, 1.0), math.radians(80.0))
        self.assertEqual(rm.eval_quat_planar_trigger(q_abd, n_c, a0, a1, out_of_plane_k=k_oop), 0.0)

        # CONE trigger: target along +X (90 deg from +Y rest)
        t_c = (1.0, 0.0, 0.0)
        outer, inner = math.radians(60.0), math.radians(15.0)
        c_expr, c_vars = rm.build_cone_trigger_expr(t_c, outer, inner, scale_coeff=0.02, base_offset=1.0)
        self.assertLessEqual(len(c_expr.encode("utf-8")), rm.MAX_EXPR_BYTES)
        rig_spec.validate_simple_driver_expr(c_expr, var_names=c_vars)
        self.assertEqual(rm.eval_quat_cone_trigger(q_rest, t_c, outer, inner), 0.0)
        # Rotate +Y toward +X (-90 deg about Z) -> exact target alignment -> 1.0
        q_hit = _q_axis_angle((0.0, 0.0, 1.0), -math.pi / 2.0)
        self.assertAlmostEqual(rm.eval_quat_cone_trigger(q_hit, t_c, outer, inner), 1.0, places=8)
        self.assertAlmostEqual(rm.eval_quat_cone_trigger(tuple(-c for c in q_hit), t_c, outer, inner), 1.0, places=8)

        # Must refuse rest-identity violation
        with self.assertRaises(ValueError):
            rm.build_planar_trigger_expr(n_c, 0.01, 1.0)
        with self.assertRaises(ValueError):
            rm.build_cone_trigger_expr((0.0, 0.99, 0.14), math.radians(40.0), math.radians(10.0))


class HarmonicRampAndCarveMathTests(unittest.TestCase):
    def test_anisotropic_harmonic_u_cylinder_numpy_and_python_parity(self):
        pts, _norms, edges, island = _make_cylinder(rings=13, segs=16, split_seam=True, extra_island=True)
        head, tail = (0.0, 0.0, 0.0), (0.0, 0.30, 0.0)
        sol_py = rm.solve_anisotropic_harmonic_u(pts, edges, head, tail, solver="PURE_PYTHON", anisotropy=6.0)
        try:
            import numpy as _np  # noqa: F401
            has_numpy = True
        except ImportError:
            has_numpy = False
        solvers_to_check = [("PYTHON_SOR", sol_py)]
        sol_np = None
        if has_numpy:
            sol_np = rm.solve_anisotropic_harmonic_u(pts, edges, head, tail, solver="NUMPY", anisotropy=6.0)
            solvers_to_check.append(("NUMPY_CG", sol_np))
        else:
            sol_auto = rm.solve_anisotropic_harmonic_u(pts, edges, head, tail, solver="AUTO", anisotropy=6.0)
            solvers_to_check.append(("AUTO_PY", sol_auto))

        for label, sol in solvers_to_check:
            with self.subTest(solver=label):
                self.assertTrue(sol["converged"])
                self.assertEqual(sol["harmonic_components"], 1)
                self.assertEqual(sol["fallback_components"], 1)
                self.assertGreaterEqual(sol["welded_pairs"], 13)
                u_map = sol["u_by_vertex"]
                # Check ring spread < 1e-3 on every interior ring
                prev_mean = -1.0
                for r_i in range(13):
                    ring_us = [u_map[r_i * 16 + s_i] for s_i in range(16)]
                    spread = max(ring_us) - min(ring_us)
                    self.assertLess(spread, 1e-3, f"Ring {r_i} spread too large: {spread}")
                    mean_u = sum(ring_us) / len(ring_us)
                    self.assertGreaterEqual(mean_u, prev_mean - 1e-5)
                    prev_mean = mean_u
                # Floating cuff island falls back cleanly to u=0.5
                for vi in island:
                    self.assertAlmostEqual(u_map[vi], 0.5, places=4)

        # NumPy and Pure-Python must closely agree on every vertex
        if sol_np is not None:
            max_diff = max(abs(sol_py["u_by_vertex"][i] - sol_np["u_by_vertex"][i]) for i in range(len(pts)))
            self.assertLess(max_diff, 5e-3)

        # Exact union-find seam welding: every split seam duplicate must match its partner bit-for-bit!
        seam_start = 13 * 16
        for r_i in range(13):
            self.assertEqual(sol_py["u_by_vertex"][r_i * 16], sol_py["u_by_vertex"][seam_start + r_i])

    def test_perturbed_split_seam_sor_converges_and_zero_seam_error(self):
        pts, _norms, edges, _ = _make_cylinder(rings=13, segs=16, split_seam=True, extra_island=False)
        # Perturb interior rings slightly along Y to mimic organic anatomy while preserving exact split-seam coincidence
        seam_start = 13 * 16
        pert = list(pts)
        for r_i in range(1, 12):
            for s_i in range(16):
                idx = r_i * 16 + s_i
                x, y, z = pert[idx]
                dy = 0.008 * math.sin(2.0 * math.pi * s_i / 16.0)
                pert[idx] = (x, y + dy, z)
            # Match seam duplicate exactly to s_i == 0
            pert[seam_start + r_i] = pert[r_i * 16]
        sol = rm.solve_anisotropic_harmonic_u(pert, edges, (0.0, 0.0, 0.0), (0.0, 0.30, 0.0), solver="PURE_PYTHON", anisotropy=6.0)
        self.assertTrue(sol["converged"], f"Perturbed PURE_PYTHON SOR failed to converge: res={sol['residual']}")
        for r_i in range(13):
            self.assertEqual(sol["u_by_vertex"][r_i * 16], sol["u_by_vertex"][seam_start + r_i])

    def test_partition_basis_and_chain_aware_cap(self):
        node_ts = (0.0, 1.0 / 3.0, 2.0 / 3.0, 1.0)
        for i in range(41):
            u = i / 40.0
            pairs = rm.eval_partition_basis(u, node_ts, basis="LINEAR")
            self.assertLessEqual(len(pairs), 2)
            self.assertAlmostEqual(sum(w for _, w in pairs), 1.0, places=9)
            # Linear basis reproduces u identically
            self.assertAlmostEqual(sum(w * node_ts[idx] for idx, w in pairs), u, places=9)

        # SEAM mode: holds 1.0 away from boundary, smooth blend inside seam band
        seam_ts = (0.25, 0.75)
        self.assertEqual(rm.eval_partition_basis(0.1, seam_ts, seam_half_width=0.06), ((0, 1.0),))
        self.assertEqual(rm.eval_partition_basis(0.9, seam_ts, seam_half_width=0.06), ((1, 1.0),))
        mid_pairs = rm.eval_partition_basis(0.5, seam_ts, seam_half_width=0.06)
        self.assertEqual(len(mid_pairs), 2)
        self.assertAlmostEqual(mid_pairs[0][1], 0.5, places=6)

        # Chain-aware cap preserves total chain share when folding a 5-bone vertex down to 4
        chain = ("forearm.L", "forearm_twist.01.L", "forearm_twist.02.L")
        raw = {"upper_arm.L": 0.30, "forearm.L": 0.25, "forearm_twist.01.L": 0.20, "hand.L": 0.15, "corr_elbow.L": 0.10}
        capped = rm.chain_aware_cap_weights(raw, chains=(chain,), max_influences=4, protected=("forearm.L", "corr_elbow.L"))
        self.assertLessEqual(len(capped), 4)
        self.assertAlmostEqual(sum(capped.values()), 1.0, places=9)
        # Folding forearm_twist.01.L into forearm.L keeps exact 0.45 chain share!
        self.assertAlmostEqual(capped.get("forearm.L", 0.0), 0.45, places=6)
        self.assertNotIn("forearm_twist.01.L", capped)

        # Duplicate chain entries & sub-min_weight dust pruned BEFORE folding chain bones!
        dup_chain = ("forearm.L", "forearm_twist.01.L", "forearm_twist.01.L", "forearm_twist.02.L")
        raw_dust = {"upper_arm.L": 0.30, "forearm.L": 0.35, "forearm_twist.01.L": 0.25, "hand.L": 0.099, "dust_bone": 0.001}
        capped2 = rm.chain_aware_cap_weights(raw_dust, chains=(dup_chain,), max_influences=4)
        self.assertEqual(len(capped2), 4)
        self.assertNotIn("dust_bone", capped2)
        self.assertIn("forearm_twist.01.L", capped2)
        self.assertAlmostEqual(sum(capped2.values()), 1.0, places=9)

    def test_corrective_carve_geodesic_isolation_across_air_gap(self):
        # Two parallel thigh cylinders separated by 0.03m air gap; carving Left thigh must NOT leak to Right thigh!
        pts_l, n_l, e_l, _ = _make_cylinder(rings=9, segs=12, radius=0.07, length=0.40)
        pts_r, n_r, e_r, _ = _make_cylinder(rings=9, segs=12, radius=0.07, length=0.40)
        off_l = [(p[0] + 0.085, p[1], p[2]) for p in pts_l]
        off_r = [(p[0] - 0.085, p[1], p[2]) for p in pts_r]
        n0 = len(off_l)
        all_pts = off_l + off_r
        all_norms = n_l + n_r
        all_edges = list(e_l) + [(a + n0, b + n0) for a, b in e_r]
        # Both cylinders belong to "pelvis" donor (hardest case: shared donor across air gap!)
        donor_w = {i: 1.0 for i in range(len(all_pts))}
        carved = rm.compute_corrective_carve_weights(
            all_pts, all_norms, all_edges,
            anchor=(0.085, 0.20, -0.07), push_dir=(0.0, 0.0, -1.0),
            joint_axes=((0.0, 1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, -1.0)),
            radii=(0.12, 0.14, 0.12), donor_weights=donor_w,
        )
        self.assertGreater(len(carved), 0)
        # Zero leakage onto right cylinder (indices >= n0)!
        self.assertTrue(all(vi < n0 for vi in carved), "Geodesic carve leaked across air gap onto opposite thigh!")


class RegistryDiscoveryAndCardHostTests(unittest.TestCase):
    def test_schema_validation_discovery_and_read_only_classification(self):
        self.assertIn("twist_corrective_ops", action_catalog.ACTION_SCHEMAS)
        self.assertEqual(action_signature_card.classify_domain("twist_corrective_ops"), "Rigging, Bones & Weights")

        scn_h = "scn:" + "1" * 32 + ":0"
        for ro_op in ("INSPECT", "DIAGNOSE", "PLAN", "VALIDATE_DEFORM"):
            op_dict = {"kind": "twist_corrective_ops", "target": scn_h, "parameters": {"operation": ro_op}}
            v = action_catalog.validate_operation(op_dict)
            self.assertEqual(v["parameters"]["operation"], ro_op)
            self.assertTrue(v4r.v400_read_only_target(v))
            self.assertEqual(v4r.v400_written_extra(v), [])

        for mut_op in ("BUILD_TWIST", "ADOPT_TWIST", "SMOOTH_RAMP", "BUILD_CORRECTIVES", "BAKE", "REMOVE"):
            op_dict = {"kind": "twist_corrective_ops", "target": scn_h, "parameters": {"operation": mut_op, "armature": "Rig"}}
            v = action_catalog.validate_operation(op_dict)
            self.assertFalse(v4r.v400_read_only_target(v))
            self.assertIn("Rig", v4r.v400_written_extra(v))

        # Validation refusals
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "twist_corrective_ops", "target": scn_h,
                "parameters": {"operation": "BAKE", "frame_start": 50, "frame_end": 10},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "twist_corrective_ops", "target": scn_h,
                "parameters": {"operation": "BUILD_CORRECTIVES", "presets": ["CUSTOM"]},
            })

        # Catalog search reachability across natural rigging terms
        for query in ("forearm twist", "candy wrapper", "corrective bone", "glute", "coil spring"):
            res = agent_catalog_ux.search_action_catalog(query=query, scope="ACTION")
            self.assertIn("twist_corrective_ops", [m["kind"] for m in res["matches"]], f"ACTION search missed {query!r}")

        feat_res = agent_catalog_ux.search_action_catalog(query="forearm twist", scope="FEATURE")
        self.assertIn("twist_corrective", [m["id"] for m in feat_res["matches"]])
        self.assertIn("twist_corrective", {g.id for g in feature_guide.GUIDES})
        self.assertIn("twist_corrective_ops", agent_discovery_guides.render_guide("beyond-blender"))
        self.assertIn("twist_corrective_ops", agent_discovery_guides.render_guide("anime-and-vroid"))

    def test_skin_voxel_card_twist_corrective_tab_layout_and_actions(self):
        class _Host:
            def __init__(self):
                self.closed = None
                self.redraws = 0
            def close(self, reason):
                self.closed = reason
            def redraw(self):
                self.redraws += 1

        class _Src:
            def __init__(self):
                self.calls = []
            def snapshot(self):
                return Snapshot(
                    mesh_name="Hero", armature_name="HeroRig", layer_count=1,
                    keep_clear=card_keep_clear.NOTHING, twist_bone_count=6, corrective_bone_count=4,
                )
            def apply(self, action, voxel_res, _host=None, params=None):
                self.calls.append((action, dict(params or {})))
                return (True, "success", "OK", "")

        src = _Src()
        card = SkinVoxelCard(src)
        host = _Host()
        card.act("tab", "twist_corrective", host)
        self.assertEqual(card.active_tab, "twist_corrective")
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[2], 535)
        # Expand Twist Options disclosure & adjust advanced params
        card.act("toggle_tc_opts", None, host)
        self.assertTrue(card.tc_opts_open)
        card.act("tc_naming", "UE5", host)
        card.act("toggle_tc_ring_snap", None, host)
        card.act("slider_inc", "tc_design_twist", host)
        self.assertEqual(card.tc_design_twist, 85)
        self.assertIsInstance(card.tc_design_twist, int)
        card.act("tc_limb", "ALL", host)
        card.act("tc_build_twist", None, host)
        self.assertEqual(src.calls[-1][0], "tc_build_twist")
        self.assertEqual(src.calls[-1][1]["tc_limb"], "ALL")
        self.assertEqual(src.calls[-1][1]["tc_naming"], "UE5")
        self.assertTrue(src.calls[-1][1]["tc_ring_snap"])
        self.assertEqual(src.calls[-1][1]["tc_design_twist"], 85)
        card.act("tc_build_correctives", None, host)
        self.assertEqual(src.calls[-1][0], "tc_build_correctives")
        # Arm confirm_remove, lay out in BOTH LTR & RTL (regression for P0-1 KeyError: 'needs_you'!), cancel, then confirm
        calls_before = len(src.calls)
        card.act("tc_remove", None, host)
        self.assertTrue(card.confirm_remove)
        self.assertEqual(len(src.calls), calls_before)
        # Switching scope inside armed panel preserves armed state
        card.act("tc_remove_scope", "TWIST", host)
        self.assertTrue(card.confirm_remove)
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                plan_arm = card.layout(VIEW, 1280, 720, 1.0, kit.UiState())
                self.assertGreater(plan_arm.card[2], 200)
                self.assertLessEqual(plan_arm.card[2], 535)
        # Cancel disarms cleanly without calling apply
        card.act("tc_remove_cancel", None, host)
        self.assertFalse(card.confirm_remove)
        self.assertEqual(len(src.calls), calls_before)
        # Re-arm and confirm via coral destructive action
        card.act("tc_remove", None, host)
        card.act("tc_remove_confirm", None, host)
        self.assertFalse(card.confirm_remove)
        self.assertEqual(src.calls[-1][0], "tc_remove")
        self.assertEqual(src.calls[-1][1]["tc_remove_scope"], "TWIST")

    def test_corrective_carve_welds_across_split_uv_seam(self):
        # Cylinder with an explicit split UV/hard-edge seam along s_i == segs - 1 -> 0
        pts, norms, edges, _ = _make_cylinder(rings=11, segs=16, radius=0.06, length=0.30, split_seam=True, extra_island=False)
        donor_w = {i: 1.0 for i in range(len(pts))}
        # Anchor right on the split seam at angle=0 (x=+radius, z=0, y=0.15)
        carved = rm.compute_corrective_carve_weights(
            pts, norms, edges,
            anchor=(0.06, 0.15, 0.0), push_dir=(1.0, 0.0, 0.0),
            joint_axes=((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)),
            radii=(0.10, 0.10, 0.10), donor_weights=donor_w,
        )
        # Mid ring = 5; vertex 5*16+0 and its seam duplicate at end of pts must BOTH get equal carved weight!
        v_orig = 5 * 16 + 0
        v_dup = 11 * 16 + 5
        self.assertIn(v_orig, carved)
        self.assertIn(v_dup, carved)
        self.assertAlmostEqual(carved[v_orig], carved[v_dup], places=6)


if __name__ == "__main__":
    unittest.main()
