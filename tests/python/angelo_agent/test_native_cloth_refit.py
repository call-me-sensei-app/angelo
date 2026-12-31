# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for profile-free avatar clothing refit (no Blender required).

Covers spec validation, no-numpy importability, profile-free body frame & unnamed bone-role
inference, A-pose/T-pose sleeve alignment, vectorized XPBD cloth collision solver convergence &
determinism, rigid-island preservation & weight averaging, 4-bone pruning/normalization, and
``ClothRefitCard`` LTR/RTL layout & state transitions.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import math
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from host_test_policy import required_skip  # noqa: E402
from angelo_agent import cloth_refit_card as card_mod, cloth_refit_spec as spec  # noqa: E402
from angelo_agent import card_kit as kit, kind_notes, learn_routes, shape_key_classify, ui_text  # noqa: E402
from angelo_agent.action_catalog import (  # noqa: E402
    affected_references,
    resource_dependencies,
    validate_operation,
    written_references,
)
from test_native_scatter_card import VIEW  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None

OBJ_GARM = "doc:object:garment01"
OBJ_BODY = "doc:object:body01"
OBJ_SRC = "doc:object:srcbody01"
OBJ_ARM = "doc:object:armature01"


def _make_synthetic_humanoid_cloud(height=1.60, torso_rx=0.14, torso_ry=0.10, hip_rx=0.16, arm_angle_deg=40.0):
    """Build a synthetic humanoid body point cloud + unnamed bone list for pure-Python host testing."""
    pts = []
    # Legs (two cylinders from z=0 to z=0.46*H)
    z_crotch = 0.46 * height
    leg_x = hip_rx * 0.48
    leg_r = hip_rx * 0.34
    for s in range(14):
        z = (s / 13.0) * z_crotch
        for sign in (-1.0, 1.0):
            for k in range(10):
                a = 2.0 * math.pi * k / 10.0
                pts.append((sign * leg_x + leg_r * math.cos(a), leg_r * math.sin(a), z))
    # Torso (pelvis -> waist -> chest -> shoulder -> neck)
    z_sh = 0.80 * height
    z_neck = 0.84 * height
    for s in range(18):
        t = s / 17.0
        z = z_crotch + t * (z_neck - z_crotch)
        if t < 0.25:
            rx, ry = hip_rx, torso_ry * 1.05
        elif t < 0.55:
            rx, ry = torso_rx * 0.82, torso_ry * 0.86
        elif t < 0.88:
            rx, ry = torso_rx * 1.12, torso_ry * 1.15
        else:
            rx, ry = torso_rx * 0.40, torso_ry * 0.42
        for k in range(14):
            a = 2.0 * math.pi * k / 14.0
            pts.append((rx * math.cos(a), ry * math.sin(a), z))
    # Head
    z_head_c = 0.92 * height
    head_r = 0.08 * height
    for s in range(6):
        phi = -0.45 * math.pi + 0.90 * math.pi * s / 5.0
        for k in range(10):
            a = 2.0 * math.pi * k / 10.0
            pts.append((head_r * math.cos(phi) * math.cos(a), head_r * math.cos(phi) * math.sin(a), z_head_c + head_r * math.sin(phi)))
    # Arms at arm_angle_deg below horizontal
    ang = math.radians(arm_angle_deg)
    arm_len = 0.32 * height
    sh_x = torso_rx * 1.18
    for sign in (-1.0, 1.0):
        for s in range(1, 10):
            u = (s / 9.0) * arm_len
            cx = sign * (sh_x + u * math.cos(ang))
            cz = z_sh - u * math.sin(ang)
            for k in range(8):
                a = 2.0 * math.pi * k / 8.0
                pts.append((cx, 0.035 * math.cos(a), cz + 0.035 * math.sin(a)))

    # Unnamed bones (zero rig-name hints: tests pure geometry bone-role inference!)
    ua_len = 0.16 * height
    fa_len = 0.14 * height
    el_x = sh_x + ua_len * math.cos(ang)
    el_z = z_sh - ua_len * math.sin(ang)
    wr_x = el_x + fa_len * math.cos(ang)
    wr_z = el_z - fa_len * math.sin(ang)
    bones = [
        {"name": "J00", "head": (0.0, 0.0, 0.48 * height), "tail": (0.0, 0.0, 0.56 * height), "parent": None, "deform": True},
        {"name": "J01", "head": (0.0, 0.0, 0.56 * height), "tail": (0.0, 0.0, 0.68 * height), "parent": "J00", "deform": True},
        {"name": "J02", "head": (0.0, 0.0, 0.68 * height), "tail": (0.0, 0.0, 0.80 * height), "parent": "J01", "deform": True},
        {"name": "J03", "head": (0.0, 0.0, 0.80 * height), "tail": (0.0, 0.0, 0.86 * height), "parent": "J02", "deform": True},
        {"name": "J04", "head": (0.0, 0.0, 0.86 * height), "tail": (0.0, 0.0, 0.98 * height), "parent": "J03", "deform": True},
        {"name": "J05", "head": (0.02 * height, 0.0, 0.78 * height), "tail": (sh_x, 0.0, z_sh), "parent": "J02", "deform": True},
        {"name": "J06", "head": (sh_x, 0.0, z_sh), "tail": (el_x, 0.0, el_z), "parent": "J05", "deform": True},
        {"name": "J07", "head": (el_x, 0.0, el_z), "tail": (wr_x, 0.0, wr_z), "parent": "J06", "deform": True},
        {"name": "J08", "head": (-0.02 * height, 0.0, 0.78 * height), "tail": (-sh_x, 0.0, z_sh), "parent": "J02", "deform": True},
        {"name": "J09", "head": (-sh_x, 0.0, z_sh), "tail": (-el_x, 0.0, el_z), "parent": "J08", "deform": True},
        {"name": "J10", "head": (-el_x, 0.0, el_z), "tail": (-wr_x, 0.0, wr_z), "parent": "J09", "deform": True},
        {"name": "J11", "head": (leg_x, 0.0, 0.48 * height), "tail": (leg_x, 0.0, 0.25 * height), "parent": "J00", "deform": True},
        {"name": "J12", "head": (leg_x, 0.0, 0.25 * height), "tail": (leg_x, 0.0, 0.04 * height), "parent": "J11", "deform": True},
        {"name": "J13", "head": (-leg_x, 0.0, 0.48 * height), "tail": (-leg_x, 0.0, 0.25 * height), "parent": "J00", "deform": True},
        {"name": "J14", "head": (-leg_x, 0.0, 0.25 * height), "tail": (-leg_x, 0.0, 0.04 * height), "parent": "J13", "deform": True},
    ]
    return np.asarray(pts, dtype=np.float64), bones


def _make_cylinder_garment(z_lo, z_hi, r_top, r_bot, segs=16, rings=8, add_button=False):
    """Build a synthetic cylindrical/conical garment mesh + optional disconnected rigid button cube."""
    verts = []
    for r in range(rings):
        t = r / float(rings - 1)
        z = z_lo + t * (z_hi - z_lo)
        rad = r_bot * (1.0 - t) + r_top * t
        for s in range(segs):
            a = 2.0 * math.pi * s / segs
            verts.append([rad * math.cos(a), rad * math.sin(a), z])
    edges, tris = [], []
    for r in range(rings):
        for s in range(segs):
            i0 = r * segs + s
            i1 = r * segs + (s + 1) % segs
            edges.append((i0, i1))
            if r + 1 < rings:
                j0 = (r + 1) * segs + s
                j1 = (r + 1) * segs + (s + 1) % segs
                edges.append((i0, j0))
                tris.append((i0, i1, j1))
                tris.append((i0, j1, j0))
    button_indices = []
    if add_button:
        base = len(verts)
        bz = 0.5 * (z_lo + z_hi)
        by = -0.5 * (r_top + r_bot) - 0.012
        hs = 0.008
        for dz in (-hs, hs):
            for dy in (-hs, hs):
                for dx in (-hs, hs):
                    verts.append([dx, by + dy, bz + dz])
        button_indices = list(range(base, base + 8))
        for a, b in ((0, 1), (1, 3), (3, 2), (2, 0), (4, 5), (5, 7), (7, 6), (6, 4), (0, 4), (1, 5), (2, 6), (3, 7)):
            edges.append((base + a, base + b))
        for a, b, c in ((0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5)):
            tris.append((base + a, base + b, base + c))
    return (
        np.asarray(verts, dtype=np.float64),
        np.asarray(edges, dtype=np.int32),
        np.asarray(tris, dtype=np.int32),
        button_indices,
    )


class ClothRefitSpecTests(unittest.TestCase):
    def test_bare_import_without_numpy(self):
        code = (
            "import sys; sys.path.insert(0, %r); sys.modules['numpy'] = None; "
            "from angelo_agent import cloth_refit_spec, cloth_refit_card, cloth_fabric_library, wrapped_ops; "
            "assert len(cloth_refit_spec.CLOTH_REFIT_SCHEMAS) == 4; "
            "assert len(cloth_fabric_library.FABRIC_PRESETS) == 16; "
            "assert wrapped_ops.registry() is not None"
        ) % str(ROOT / "scripts/addons_core")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_schemas_validation_references_and_refusals(self):
        op_refit = validate_operation({
            "kind": "cloth_refit_avatar",
            "target": OBJ_GARM,
            "parameters": {"body_object": OBJ_BODY, "source_body": OBJ_SRC, "armature": OBJ_ARM},
        })
        self.assertEqual(op_refit["parameters"]["clearance_mm"], 3.5)
        self.assertEqual(op_refit["parameters"]["max_bone_influences"], 4)
        self.assertEqual(affected_references(op_refit), (OBJ_GARM, OBJ_BODY, OBJ_SRC, OBJ_ARM))
        self.assertEqual(written_references(op_refit), (OBJ_GARM,))
        self.assertTrue(resource_dependencies(op_refit)["private_mesh"])

        op_clip_mask = validate_operation({
            "kind": "cloth_refit_clipping_fix",
            "target": OBJ_GARM,
            "parameters": {"body_object": OBJ_BODY, "fix_mode": "HYBRID", "mask_covered_body": True},
        })
        self.assertEqual(written_references(op_clip_mask), (OBJ_GARM, OBJ_BODY))

        op_exp = validate_operation({
            "kind": "cloth_refit_export_toggle",
            "target": OBJ_GARM,
            "parameters": {"body_object": OBJ_BODY, "armature": OBJ_ARM, "export_mode": "BOTH"},
        })
        self.assertEqual(written_references(op_exp), (OBJ_GARM, OBJ_BODY, OBJ_ARM))

        # Cross-field refusals
        bad_ops = [
            {"kind": "cloth_refit_avatar", "target": OBJ_BODY, "parameters": {"body_object": OBJ_BODY}},
            {"kind": "cloth_refit_avatar", "target": OBJ_GARM, "parameters": {"body_object": OBJ_BODY, "source_body": OBJ_BODY}},
            {"kind": "cloth_refit_clipping_fix", "target": OBJ_GARM, "parameters": {"body_object": OBJ_BODY, "frame_start": 10}},
            {"kind": "cloth_refit_clipping_fix", "target": OBJ_GARM, "parameters": {"body_object": OBJ_BODY, "frame_start": 20, "frame_end": 10}},
            {"kind": "cloth_refit_clipping_fix", "target": OBJ_GARM, "parameters": {"body_object": OBJ_BODY, "frame_start": 1, "frame_end": 200, "frame_step": 1}},
            {"kind": "cloth_refit_export_toggle", "target": OBJ_BODY, "parameters": {"body_object": OBJ_BODY}},
        ]
        for bad in bad_ops:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_operation(bad)

        # Notes, learn routes, and corrective shape-key classification
        for kind in spec.CLOTH_REFIT_KINDS:
            self.assertTrue(kind_notes.note(kind))
            self.assertIn(kind, learn_routes.answered())
        self.assertEqual(shape_key_classify.classify_shape_key(spec.corrective_key_name("arms_raised")), "CORRECTIVE")


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class ClothRefitAlgorithmTests(unittest.TestCase):
    def test_profile_free_frame_and_unnamed_bone_roles(self):
        from angelo_agent.cloth_refit_align import infer_body_frame

        for label, h, rx, ang in (("tall", 1.78, 0.15, 42.0), ("medium", 1.58, 0.135, 38.0), ("compact", 0.96, 0.11, 2.0)):
            cloud, bones = _make_synthetic_humanoid_cloud(height=h, torso_rx=rx, arm_angle_deg=ang)
            frame = infer_body_frame(cloud, bones)
            with self.subTest(label=label):
                self.assertAlmostEqual(frame.height, h, delta=0.05)
                self.assertLess(frame.z_crotch, frame.z_waist)
                self.assertLess(frame.z_waist, frame.z_shoulder)
                self.assertEqual(frame.bone_roles.get("upper_arm_l"), "J06")
                self.assertEqual(frame.bone_roles.get("upper_arm_r"), "J09")
                self.assertEqual(frame.bone_roles.get("thigh_l"), "J11")
                self.assertEqual(frame.bone_roles.get("thigh_r"), "J13")
                self.assertAlmostEqual(math.degrees(frame.arm_angle_l), ang, delta=3.0)

    def test_alignment_a_pose_to_t_pose_and_rigid_islands(self):
        from angelo_agent.cloth_refit_align import align_garment_profile_free, infer_body_frame

        src_cloud, src_bones = _make_synthetic_humanoid_cloud(height=1.58, torso_rx=0.14, arm_angle_deg=42.0)
        tgt_cloud, tgt_bones = _make_synthetic_humanoid_cloud(height=1.76, torso_rx=0.16, arm_angle_deg=2.0)
        src_frame = infer_body_frame(src_cloud, src_bones)
        tgt_frame = infer_body_frame(tgt_cloud, tgt_bones)

        verts, edges, tris, btn_idx = _make_cylinder_garment(0.88, 1.28, 0.155, 0.15, add_button=True)
        # Measure button pairwise internal distances before alignment
        btn_before = verts[btn_idx]
        d_before = np.linalg.norm(btn_before[:, None, :] - btn_before[None, :, :], axis=2)

        aligned, info, cloth_mask, islands, _bindings = align_garment_profile_free(
            verts, edges, tris, tgt_frame, src_frame, match_rest_pose=True, preserve_rigid_islands=True,
        )
        self.assertEqual(len(islands), 1)
        self.assertEqual(sorted(islands[0]), sorted(btn_idx))
        self.assertEqual(info["rigid_islands"], 1)
        # Garment scaled up into tall torso band
        self.assertGreater(float(aligned[cloth_mask, 2].max()), 1.32)
        # Button remained strictly rigid (zero shearing/scaling!)
        btn_after = aligned[btn_idx]
        d_after = np.linalg.norm(btn_after[:, None, :] - btn_after[None, :, :], axis=2)
        self.assertLess(float(np.max(np.abs(d_after - d_before))), 1e-6)

    def test_xpbd_collision_convergence_determinism_alterations_and_buttons(self):
        from angelo_agent.cloth_refit_align import bind_rigid_islands, detect_rigid_islands
        from angelo_agent.cloth_refit_sim import solve_cloth_refit

        # Analytical cylinder body SDF of radius 0.15 centered on Z axis
        body_r = 0.15

        def cyl_sdf(points):
            pts = np.asarray(points, dtype=np.float64)
            xy = pts[:, :2]
            r = np.linalg.norm(xy, axis=1)
            safe_r = np.maximum(r, 1e-8)
            nx = np.where(r > 1e-8, xy[:, 0] / safe_r, 0.0)
            ny = np.where(r > 1e-8, xy[:, 1] / safe_r, -1.0)
            norms = np.stack([nx, ny, np.zeros_like(nx)], axis=1)
            nearest = np.stack([nx * body_r, ny * body_r, pts[:, 2]], axis=1)
            signed = r - body_r
            return nearest, norms, signed

        # Tight garment starting INSIDE body (r = 0.125 < 0.15) with rigid button island
        verts, edges, tris, btn_idx = _make_cylinder_garment(0.80, 1.20, 0.125, 0.125, add_button=True)
        cmask, islands = detect_rigid_islands(verts, edges)
        bindings = bind_rigid_islands(verts, tris, cmask, islands)
        btn_d0 = np.linalg.norm(verts[btn_idx][:, None, :] - verts[btn_idx][None, :, :], axis=2)

        solved1, rec1 = solve_cloth_refit(
            verts, edges, tris, cyl_sdf,
            cloth_mask=cmask, rigid_islands=islands, rigid_bindings=bindings,
            clearance_mm=4.0, ease_mm=2.0, hem_offset_mm=20.0, sim_steps=16,
        )
        solved2, rec2 = solve_cloth_refit(
            verts, edges, tris, cyl_sdf,
            cloth_mask=cmask, rigid_islands=islands, rigid_bindings=bindings,
            clearance_mm=4.0, ease_mm=2.0, hem_offset_mm=20.0, sim_steps=16,
        )
        self.assertGreater(rec1["pre_clipped_verts"], 0)
        self.assertEqual(rec1["post_clipped_verts"], 0)
        self.assertEqual(rec1["post_max_penetration_mm"], 0.0)
        # Bitwise determinism
        np.testing.assert_array_equal(solved1, solved2)
        self.assertEqual(rec1, rec2)
        # Hem lifted cleanly above original 0.80
        self.assertGreater(float(solved1[cmask, 2].min()), 0.805)
        # Button stayed strictly rigid and outside body radius
        btn_d1 = np.linalg.norm(solved1[btn_idx][:, None, :] - solved1[btn_idx][None, :, :], axis=2)
        self.assertLess(float(np.max(np.abs(btn_d1 - btn_d0))), 1e-6)
        self.assertGreaterEqual(float(np.min(np.linalg.norm(solved1[btn_idx, :2], axis=1))), body_r + 0.0035)

    def test_rigid_island_weight_unification_and_4_bone_pruning(self):
        from angelo_agent.cloth_refit_weights import prune_and_normalize_weights, transfer_weights_arrays

        # 8-bone noisy weights -> pruned to max 4, exact sum 1.0
        raw = np.array([
            [0.35, 0.25, 0.15, 0.10, 0.06, 0.04, 0.03, 0.02],
            [0.01, 0.02, 0.03, 0.04, 0.40, 0.30, 0.12, 0.08],
        ], dtype=np.float64)
        pruned = prune_and_normalize_weights(raw, max_influences=4)
        for row in pruned:
            self.assertLessEqual(int(np.count_nonzero(row > 0.0)), 4)
            self.assertAlmostEqual(float(row.sum()), 1.0, places=6)

        # Garment with disconnected rigid button island transferred from 6-bone body
        g_verts, g_edges, _g_tris, btn_idx = _make_cylinder_garment(0.80, 1.20, 0.16, 0.16, add_button=True)
        b_verts, _be, _bt, _ = _make_cylinder_garment(0.75, 1.25, 0.15, 0.15, add_button=False)
        # Vary body weights smoothly along Z across 6 bones
        zt = (b_verts[:, 2] - 0.75) / 0.50
        b_w = np.stack([
            np.clip(1.0 - 2.0 * zt, 0.05, 1.0),
            np.clip(1.0 - np.abs(zt - 0.25) * 3.0, 0.05, 1.0),
            np.clip(1.0 - np.abs(zt - 0.50) * 3.0, 0.05, 1.0),
            np.clip(1.0 - np.abs(zt - 0.75) * 3.0, 0.05, 1.0),
            np.clip(zt, 0.05, 1.0),
            np.full_like(zt, 0.08),
        ], axis=1)
        b_w /= b_w.sum(axis=1, keepdims=True)

        w_out, _cm, islands = transfer_weights_arrays(
            g_verts, g_edges, b_verts, b_w,
            preserve_rigid_islands=True, smooth_iters=4, max_influences=4,
        )
        self.assertEqual(len(islands), 1)
        # Every vertex of the rigid button has identical bone weights (zero shearing!)
        btn_w = w_out[btn_idx]
        self.assertLess(float(np.max(np.abs(btn_w - btn_w[0:1]))), 1e-6)
        # Max 4 bones per vertex across entire garment + normalized to 1.0
        self.assertTrue(np.all(np.count_nonzero(w_out > 0.0, axis=1) <= 4))
        self.assertLess(float(np.max(np.abs(w_out.sum(axis=1) - 1.0))), 1e-6)


class ClothRefitCardTests(unittest.TestCase):
    def setUp(self):
        card_mod.SESSION["collapsed"] = None
        card_mod.SESSION["anchor"] = None

    def tearDown(self):
        card_mod.SESSION["collapsed"] = None
        card_mod.SESSION["anchor"] = None

    def _source(self, ready=True, rigged=True, selected_count=None, single_name="",
                apply_result=(True, "success", "Refitted Jacket", "")):
        if selected_count is None:
            selected_count = 2 if ready else (1 if single_name else 0)
        snap = card_mod.Snapshot(
            body_name="AvatarBody" if ready else "",
            garment_name="Jacket" if ready else "",
            armature_name=("AvatarRig" if (ready and rigged) else ""),
            garment_verts=1200 if ready else 0,
            selected_count=selected_count,
            single_name=single_name,
            clipping_summary="Pose sweep clean on Jacket: 0 clipped vertices across 5 poses" if (ready and rigged) else "",
        )
        calls = []

        def _apply(action, options, _host):
            calls.append((action, dict(options)))
            return apply_result

        return SimpleNamespace(snapshot=lambda: snap, apply=_apply, swap=lambda: calls.append(("swap", {})), calls=calls)

    def test_card_layout_ltr_rtl_fold_height_and_disclosures(self):
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                card_mod.SESSION["collapsed"] = None
                card_mod.SESSION["anchor"] = None
                card = card_mod.ClothRefitCard(self._source(ready=True))
                plan = card.layout(VIEW, 1280, 680, 1.0, kit.UiState())
                actions = plan.hit_actions()
                # Collapsed disclosures keep card calm (~480-520 px) and un-scrolled at 1280x680
                self.assertGreaterEqual(plan.card[3], 450.0)
                self.assertLessEqual(plan.card[3], 625.0)   # Kit rhythm (4.1.0): groups breathe; un-scrolled at 680.
                self.assertFalse(bool(plan.scroll))
                # Instant 1-click segmented bars + top-level swap + expanded drag handle
                self.assertTrue(
                    {"move", "swap_roles", "align_mode", "fit_preset", "refit",
                     "scan_clipping", "fix_clipping", "toggle_refit_opts", "toggle_export", "done"} <= actions
                )
                # Export button appears once Export disclosure is opened
                self.assertNotIn("export", actions)
                card.act("toggle_export", None, host)
                plan_exp = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertIn("export", plan_exp.hit_actions())
                # Fold collapses card height cleanly
                card.act("collapse", None, host)
                folded = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertLess(folded.card[3], plan.card[3])
                self.assertIn("move", folded.hit_actions())

    def test_card_drag_and_undrag_regression(self):
        card = card_mod.ClothRefitCard(self._source(ready=True))
        plan0 = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        self.assertIn("move", plan0.hit_actions())
        # Drag card to custom position (must never raise AttributeError!)
        card.drag(140, 700)
        plan1 = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        self.assertAlmostEqual(plan1.card[0], 140.0, delta=1.0)
        self.assertAlmostEqual(plan1.card[1] + plan1.card[3], 700.0, delta=1.0)
        # Viewport resize clamps dragged anchor back inside view bounds
        plan_small = card.layout(VIEW, 600, 600, 1.0, kit.UiState())
        self.assertGreaterEqual(plan_small.card[0], 0.0)
        self.assertLessEqual(plan_small.card[0] + plan_small.card[2], 600.0)
        # Undrag resets session anchor cleanly
        card.undrag()
        self.assertIsNone(card_mod.SESSION["anchor"])

    def test_card_empty_states_unrigged_and_status_contract(self):
        host = SimpleNamespace(redraw=lambda: None, close=lambda how="done": None)
        # 0 meshes selected
        empty = card_mod.ClothRefitCard(self._source(ready=False))
        plan_empty = empty.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        self.assertNotIn("refit", plan_empty.hit_actions())
        self.assertIn("done", plan_empty.hit_actions())

        # 1 mesh selected -> Shift-select guidance
        one = card_mod.ClothRefitCard(self._source(ready=False, single_name="Jacket"))
        plan_one = one.layout(VIEW, 1280, 800, 1.0, kit.UiState())
        self.assertNotIn("refit", plan_one.hit_actions())
        one_texts = " ".join(str(x) for x in plan_one.ops)
        self.assertIn("Jacket", one_texts)
        self.assertIn("Shift-select", one_texts)

        # Unrigged avatar -> honest controls (Check Rest Clipping, transfer_weights disabled, no Corrective Keys)
        unrigged = card_mod.ClothRefitCard(self._source(ready=True, rigged=False))
        unrigged.act("toggle_refit_opts", None, host)
        plan_unrig = unrigged.layout(VIEW, 1280, 900, 1.0, kit.UiState())
        self.assertNotIn("transfer_weights", plan_unrig.hit_actions())
        unrig_texts = " ".join(str(x) for x in plan_unrig.ops)
        self.assertIn("Check Rest Clipping", unrig_texts)
        self.assertIn("No armature on AvatarBody", unrig_texts)
        self.assertNotIn("Corrective Shape Keys", unrig_texts)

        # 2-way align choices only (no duplicate Body Frame) and crisp fit choices
        self.assertEqual([k for k, _ in card_mod.ALIGN_CHOICES], ["AUTO", "NONE"])
        self.assertEqual([lbl for _, lbl in card_mod.FIT_CHOICES], ["Snug", "Standard", "Loose"])

        # Status contract (4-tuple, 2-tuple compat, warn notice, empty clears to None, error clears status)
        src = self._source(ready=True, apply_result=(True, "warn", "Found 4 clipped vertices", "Click Repair Clipping or switch Fit to Loose."))
        card = card_mod.ClothRefitCard(src)
        card.act("fit_preset", "LOOSE", host)
        self.assertEqual(card.fit_preset, "LOOSE")
        card.act("scan_clipping", None, host)
        self.assertEqual(card.status, ("warn", "Found 4 clipped vertices", "Click Repair Clipping or switch Fit to Loose."))
        # Backwards-compatible 2-tuple apply reply
        card.source = self._source(ready=True, apply_result=(True, "Refitted clean"))
        card.act("refit", None, host)
        self.assertEqual(card.status, ("success", "Refitted clean", ""))
        # Empty success message clears status to None
        card.source = self._source(ready=True, apply_result=(True, "success", "", ""))
        card.act("export", None, host)
        self.assertIsNone(card.status)
        # Failure sets error and clears status
        card.source = self._source(ready=True, apply_result=(False, "error", "Linked mesh refused", ""))
        card.act("fix_clipping", None, host)
        self.assertEqual(card.error, "Linked mesh refused")
        self.assertIsNone(card.status)

    def test_ui_bridge_live_selection_decoupled_mask_and_honest_messages(self):
        import types

        # Load cloth_refit_ui with a minimal stub bpy to verify UI bridge invariants without Blender
        fake_ops = []
        fake_bpy = types.ModuleType("bpy")
        fake_bpy.types = SimpleNamespace(Operator=object)
        fake_bpy.props = SimpleNamespace(
            StringProperty=lambda **kw: None, BoolProperty=lambda **kw: None,
            FloatVectorProperty=lambda **kw: None,
            FloatProperty=lambda **kw: None, IntProperty=lambda **kw: None, EnumProperty=lambda **kw: None,
        )
        fake_bpy.ops = SimpleNamespace(
            angelo=SimpleNamespace(
                cloth_refit=lambda *a, **kw: fake_ops.append(("refit", kw)) or {"FINISHED"},
                cloth_refit_multilayer=lambda *a, **kw: fake_ops.append(("multi", kw)) or {"FINISHED"},
                cloth_refit_clipping=lambda *a, **kw: fake_ops.append(("clipping", kw)) or {"FINISHED"},
                cloth_refit_export=lambda *a, **kw: fake_ops.append(("export", kw)) or {"FINISHED"},
            )
        )
        fake_bpy.utils = SimpleNamespace(register_class=lambda c: None, unregister_class=lambda c: None)
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            import importlib
            from angelo_agent import cloth_refit_ui
            importlib.reload(cloth_refit_ui)

            # 1. P0: Repair Clipping with HYBRID and mask_covered_body=True MUST NOT mask the body!
            opts = {
                "align_mode": "AUTO", "fit_preset": "STANDARD", "match_rest_pose": True,
                "transfer_weights": True, "preserve_rigid_islands": True,
                "fix_mode": "HYBRID", "export_mode": "BOTH",
                "sync_body_shape_keys": True, "mask_covered_body": True,
            }
            cloth_refit_ui._invoke_op("fix_clipping", opts, "Shirt", "Body", has_armature=True)
            self.assertEqual(fake_ops[-1][0], "clipping")
            self.assertFalse(fake_ops[-1][1]["mask_covered_body"])

            # Only BODY_MASK passes mask_covered_body=True during clipping repair
            cloth_refit_ui._invoke_op("fix_clipping", dict(opts, fix_mode="BODY_MASK"), "Shirt", "Body", has_armature=True)
            self.assertTrue(fake_ops[-1][1]["mask_covered_body"])

            # Unrigged avatar downgrades CORRECTIVE_KEYS -> REST_PUSH and disables transfer_weights
            cloth_refit_ui._invoke_op("fix_clipping", dict(opts, fix_mode="CORRECTIVE_KEYS"), "Shirt", "Body", has_armature=False)
            self.assertEqual(fake_ops[-1][1]["fix_mode"], "REST_PUSH")
            cloth_refit_ui._invoke_op("refit", opts, "Shirt", "Body", has_armature=False)
            self.assertFalse(fake_ops[-1][1]["transfer_weights"])
            wool = dict(opts, fabric_preset="WOOL_GABARDINE")
            cloth_refit_ui._invoke_op("refit_multilayer", wool, "Coat", "Body", garment_names="Shirt,Coat,Cape")
            self.assertEqual(fake_ops[-1][1]["fabric_presets"], ",WOOL_GABARDINE,")

            # 2. Human pose labels & honest unrigged feedback (never "Pose sweep clean" at 0 poses!)
            self.assertEqual(cloth_refit_ui.human_pose_label("arms_raised"), "Arms Raised")
            self.assertEqual(cloth_refit_ui.human_pose_label("torso_twist_l"), "Torso Twist")
            self.assertEqual(cloth_refit_ui.human_pose_label("frame_12"), "Frame 12")
            kind, title, body = cloth_refit_ui._format_clipping_status(
                "scan_clipping", "Shirt", {"clean": True, "movement_poses_count": 0, "poses_evaluated": ["rest"]},
            )
            self.assertEqual(kind, "info")
            self.assertIn("Rest-pose check clean", title)
            self.assertNotIn("Pose sweep", title)

            # Distinct Scan vs Repair messages + warn kind with actionable guidance when residual > 0
            kind_s, title_s, body_s = cloth_refit_ui._format_clipping_status(
                "scan_clipping", "Shirt", {
                    "clean": False, "pre_clipped_verts": 8, "post_clipped_verts": 8,
                    "post_max_penetration_mm": 6.4, "post_worst_pose": "arms_raised", "movement_poses_count": 5,
                },
            )
            self.assertEqual(kind_s, "warn")
            self.assertIn("Found 8 clipped vertices across 5 poses (worst: Arms Raised, 6.4 mm)", title_s)
            self.assertIn("Repair Clipping", body_s)

            kind_r, title_r, _ = cloth_refit_ui._format_clipping_status(
                "fix_clipping", "Shirt", {
                    "clean": True, "pre_clipped_verts": 8, "post_clipped_verts": 0,
                    "post_max_penetration_mm": 0.0, "post_worst_pose": "rest", "movement_poses_count": 5,
                },
            )
            self.assertEqual(kind_r, "success")
            self.assertIn("Repaired Shirt: 8 → 0 clipped vertices across 5 poses", title_r)

            # Refit plural_ formatting (1 bone, 12 bones, unrigged, and warn notice when clipped > 0)
            k1, t1, _ = cloth_refit_ui._format_refit_status("Shirt", "Body", {"post_clipped_verts": 0, "bone_groups_written": 1})
            self.assertEqual(k1, "success")
            self.assertIn("1 bone group", t1)
            k12, t12, _ = cloth_refit_ui._format_refit_status("Shirt", "Body", {"post_clipped_verts": 0, "bone_groups_written": 12})
            self.assertEqual(k12, "success")
            self.assertIn("12 bone groups", t12)
            kw, tw, bw = cloth_refit_ui._format_refit_status("Shirt", "Body", {"post_clipped_verts": 3, "bone_groups_written": 8})
            self.assertEqual(kw, "warn")
            self.assertIn("3 clipped vertices", tw)
            self.assertIn("Repair Clipping", bw)

            # Rich Export feedback naming Shape Key + toggle property + controller
            _, title_e, _ = cloth_refit_ui._format_export_status(
                "BOTH", "Shirt", {"shape_key_name": "Refit_Hero", "toggle_property": "cloth_Shirt", "controller": "Hero_Rig"},
            )
            self.assertIn("Refit_Hero", title_e)
            self.assertIn("cloth_Shirt", title_e)
            self.assertIn("Hero_Rig", title_e)

            # 3. P0: Live selection switching adopts new garment pair and resets _swapped/_clipping_summary
            def _mesh(name, uid, height, sel=True, rigged=False):
                mods = [SimpleNamespace(type="ARMATURE", object=SimpleNamespace(type="ARMATURE", name="Rig"))] if rigged else []
                obj = SimpleNamespace(
                    name=name, type="MESH", library=None, session_uid=uid, parent=None,
                    dimensions=(0.3, 0.2, height), modifiers=mods,
                    data=SimpleNamespace(vertices=[]),
                )
                obj.select_get = lambda view_layer=None: obj._selected
                obj._selected = sel
                return obj

            body_o = _mesh("Body", 101, 1.70, sel=True, rigged=True)
            shirt_o = _mesh("Shirt", 102, 0.55, sel=True)
            pants_o = _mesh("Pants", 103, 0.85, sel=False)
            objs_map = {"Body": body_o, "Shirt": shirt_o, "Pants": pants_o}

            class _FakeObjs(list):
                active = None
                def get(self, name, default=None):
                    return objs_map.get(name, default)

            layer_objs = _FakeObjs([body_o, shirt_o, pants_o])
            layer = SimpleNamespace(objects=layer_objs)
            # Patch card_identity.Ref so host mock works without bpy.data
            class _FakeRef:
                def __init__(self, obj):
                    self._obj = obj
                def get(self):
                    return self._obj

            with mock.patch.object(cloth_refit_ui.card_identity, "Ref", _FakeRef):
                live = cloth_refit_ui.Live(body_o, shirt_o)
                live._clipping_summary = "Old summary"
                live.swap()
                self.assertEqual(live._resolve(layer), (shirt_o, body_o))  # Same pair preserves swap!
                # Now select Body + Pants in viewport!
                shirt_o._selected = False
                pants_o._selected = True
                b2, g2 = live._resolve(layer)
                self.assertEqual((b2, g2), (body_o, pants_o))
                self.assertFalse(live._swapped)
                self.assertEqual(live._clipping_summary, "")


if __name__ == "__main__":
    unittest.main()
