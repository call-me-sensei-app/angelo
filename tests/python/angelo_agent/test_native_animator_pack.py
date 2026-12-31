# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dependency-free host tests for Animator Tactile Pack (no bpy, no numpy)."""

import suite_isolation  # noqa: F401

import math
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_v250_registry,
    agent_catalog_examples,
    animator_leg_antipop_math as antipop_math,
    animator_pack_card,
    animator_pack_spec as spec,
    animator_path_timing_math as ptm,
    animator_sliders_math as smath,
    animator_tools_math as tmath,
    card_kit as kit,
    ui_text,
)
try:
    from angelo_agent import motion_checks  # noqa: E402
except ImportError:  # NO_NUMPY_OK host Python without numpy
    motion_checks = None
from angelo_agent.action_catalog import affected_references, validate_operation  # noqa: E402
from angelo_agent.action_schemas import ACTION_SCHEMAS  # noqa: E402
from angelo_agent.learn_routes import hand  # noqa: E402


class _StubView:
    """Minimal dependency-free text-measurement view for card layout host tests (NO_NUMPY_OK)."""

    _font = _mono = 0

    def measure(self, text, size, _font=0):
        return len(str(text)) * 0.58 * float(size)

    def wrap(self, text, width, size, _font=0):
        raw = str(text or "")
        if not raw:
            return []
        per_line = max(1, int(float(width) / max(0.58 * float(size), 1.0)))
        words = raw.split()
        lines, cur = [], ""
        for w in words:
            cand = f"{cur} {w}".strip()
            if len(cand) <= per_line or not cur:
                cur = cand
            else:
                lines.append((cur, None))
                cur = w
        if cur:
            lines.append((cur, None))
        return lines or [(raw, None)]


VIEW = _StubView()


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class AnimatorPackSpecTests(unittest.TestCase):
    def test_region_keywords_is_immutable(self):
        self.assertIsInstance(spec._REGION_KEYWORDS, types.MappingProxyType)
        with self.assertRaises(TypeError):
            spec._REGION_KEYWORDS["NEW"] = ("x",)

    def test_bone_mask_presets(self):
        bones = ["Root", "Pelvis", "Spine", "Head", "UpperArm.L", "Hand.L", "Hand.R", "Thigh.L", "Foot.L"]
        upper = spec.filter_bones_by_mask(bones, "UPPER_BODY")
        self.assertIn("Head", upper)
        self.assertIn("Hand.L", upper)
        self.assertNotIn("Foot.L", upper)

        lower = spec.filter_bones_by_mask(bones, "LOWER_BODY")
        self.assertIn("Foot.L", lower)
        self.assertIn("Pelvis", lower)
        self.assertNotIn("Head", lower)

        hands = spec.filter_bones_by_mask(bones, "HANDS_ONLY")
        self.assertEqual(hands, ["Hand.L", "Hand.R"])

        # Explicitly empty BoneCollection must admit 0 bones rather than falling through to preset.
        self.assertEqual(spec.filter_bones_by_mask(bones, "ALL", collection_bones=[]), [])
        self.assertEqual(spec.filter_bones_by_mask(bones, "UPPER_BODY", collection_bones=set()), [])

    def test_2d_rig_picker_projection_and_deoverlap(self):
        heads = [
            ("Head", (0.0, 0.0, 1.65)),
            ("Chest", (0.0, 0.0, 1.25)),
            ("Spine", (0.0, 0.0, 1.25)),  # deliberate overlap to test de-overlap relaxation
            ("Hand.L", (0.55, 0.0, 0.95)),
            ("Hand.R", (-0.55, 0.0, 0.95)),
            ("Foot.L", (0.14, 0.0, 0.05)),
            ("Foot.R", (-0.14, 0.0, 0.05)),
        ]
        buttons = spec.project_rig_picker_layout(heads)
        self.assertEqual(len(buttons), len(heads))
        by_name = {b["bone"]: b for b in buttons}
        for b in buttons:
            self.assertGreaterEqual(b["u"], 0.06)
            self.assertLessEqual(b["u"], 0.94)
            self.assertGreaterEqual(b["v"], 0.06)
            self.assertLessEqual(b["v"], 0.94)
        self.assertLess(by_name["Head"]["v"], by_name["Foot.L"]["v"])
        dist_overlap = math.hypot(
            by_name["Chest"]["u"] - by_name["Spine"]["u"],
            by_name["Chest"]["v"] - by_name["Spine"]["v"],
        )
        self.assertGreaterEqual(dist_overlap, 0.045)

    def test_cubic_motion_trail_and_knot_nudge(self):
        frames = [1, 5, 10]
        pts = [(0.0, 0.0, 0.0), (1.0, 0.0, 1.0), (2.0, 0.0, 0.0)]
        arc = spec.sample_cubic_trail(frames, pts, 1, 10)
        self.assertEqual(len(arc), 10)
        self.assertEqual(arc[0][1], (0.0, 0.0, 0.0))
        self.assertEqual(arc[4][1], (1.0, 0.0, 1.0))
        nudged = spec.nudge_trail_knot(pts, 1, (0.0, 0.5, 0.25))
        self.assertEqual(nudged[1], (1.0, 0.5, 1.25))

    def test_schemas_validation_and_learn_routes(self):
        self.assertIn("anim_space_switch", ACTION_SCHEMAS)
        self.assertIn("anim_rig_picker_build", ACTION_SCHEMAS)
        self.assertIn("anim_leg_antipop", ACTION_SCHEMAS)

        op = validate_operation({
            "kind": "anim_space_switch",
            "target": "o1",
            "parameters": {
                "bone_name": "Hand.L",
                "space_type": "OBJECT",
                "target": "o2",
                "frame_start": 1,
                "frame_end": 12,
            },
        })
        self.assertIn("o2", affected_references(op))

        antipop_op = validate_operation({
            "kind": "anim_leg_antipop",
            "target": "o1",
            "parameters": {"frame_start": 1, "frame_end": 30, "soft_ratio": 0.955, "max_ratio": 0.994},
        })
        self.assertEqual(antipop_op["parameters"]["operation"], "APPLY")
        self.assertEqual(antipop_op["parameters"]["legs"], "BOTH")
        self.assertEqual(antipop_op["parameters"]["solve_mode"], "AUTO")
        self.assertIsNone(antipop_op["parameters"]["pin_boundaries"])
        self.assertFalse(action_v250_registry.v250_read_only_target(antipop_op))
        self.assertFalse(agent_catalog_examples.is_read_only_operation(antipop_op))

        # Nullable frame bounds + read-only INSPECT mode.
        inspect_op = validate_operation({
            "kind": "anim_leg_antipop",
            "target": "o1",
            "parameters": {"operation": "INSPECT"},
        })
        self.assertIsNone(inspect_op["parameters"]["frame_start"])
        self.assertIsNone(inspect_op["parameters"]["frame_end"])
        self.assertTrue(action_v250_registry.v250_read_only_target(inspect_op))
        self.assertTrue(agent_catalog_examples.is_read_only_operation(inspect_op))

        # Frame-scaled work counts.
        wc = spec.animator_pack_work_counts("anim_leg_antipop", {"frame_start": 1, "frame_end": 200}, {"frames": 0, "keys": 0})
        self.assertEqual(wc["frames"], 200)
        self.assertEqual(wc["keys"], 600)

        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "anim_leg_antipop", "target": "o1",
                "parameters": {"frame_start": 20, "frame_end": 10},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "anim_leg_antipop", "target": "o1",
                "parameters": {"frame_start": 1, "frame_end": 25000},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "anim_leg_antipop", "target": "o1",
                "parameters": {"soft_ratio": 0.98, "max_ratio": 0.97},
            })

        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "anim_space_switch", "target": "o1",
                "parameters": {"bone_name": "Hand.L", "space_type": "BONE"},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "anim_space_switch", "target": "o1",
                "parameters": {"bone_name": "Hand.L", "space_type": "OBJECT"},
            })

        for k, p in (
            ("anim_space_switch", {"bone_name": "Hand.L", "space_type": "WORLD"}),
            ("anim_rig_picker_build", {"mask_preset": "ALL"}),
            ("anim_leg_antipop", {"frame_start": 1, "frame_end": 24, "soft_ratio": 0.955}),
        ):
            r = hand({"kind": k, "parameters": p})
            self.assertTrue(r.routes)
            self.assertEqual(r.routes[0].angelo_path[0], "+")


class SoftLegAntiPopMathTests(unittest.TestCase):
    def test_soft_target_ratio_c1_continuity_and_bounds(self):
        rs, rm = 0.955, 0.994
        # Below threshold: untouched.
        self.assertEqual(antipop_math.soft_target_ratio(0.85, rs, rm), 0.85)
        self.assertEqual(antipop_math.soft_target_ratio(rs, rs, rm), rs)
        # Right-hand derivative at soft_ratio equals 1.0 (C1 smooth entry).
        eps = 1e-6
        slope = (antipop_math.soft_target_ratio(rs + eps, rs, rm) - rs) / eps
        self.assertAlmostEqual(slope, 1.0, places=3)
        # Monotonic and strictly below max_ratio even under strong hyperextension.
        prev = rs
        for raw in (0.96, 0.98, 1.00, 1.05, 1.20):
            val = antipop_math.soft_target_ratio(raw, rs, rm)
            self.assertGreater(val, prev)
            self.assertLess(val, rm)
            prev = val

    def test_pelvis_antipop_eliminates_straight_stand_to_step_pop(self):
        # Simulate standing straight (r=1.00) at frames 0..6, stepping forward into overextension (r=1.02)
        # at frames 7..14, then bending comfortably (r=0.90) at frames 15..23.
        l1, l2 = 0.42, 0.42
        leg_len = l1 + l2
        ankle = [(0.1, 0.0, 0.08)] * 24
        hips = []
        for i in range(24):
            if i < 6:
                hips.append((0.1, 0.0, 0.08 + leg_len))
            elif i < 15:
                t = (i - 5) / 9.0
                hips.append((0.1, -0.16 * t, 0.08 + leg_len * (1.0 + 0.008 * math.sin(math.pi * t))))
            else:
                t = (i - 14) / 9.0
                hips.append((0.1, -0.16 - 0.12 * t, 0.08 + leg_len * (1.0 - 0.10 * t)))

        before = antipop_math.detect_knee_pops([
            {"name": "Left", "hips": hips, "ankles": ankle, "upper_len": l1, "lower_len": l2},
        ], fps=30.0)
        self.assertGreater(before["hyperextended_frames"], 0)
        self.assertGreaterEqual(before["max_extension_ratio"], 1.0)

        deltas = antipop_math.solve_pelvis_antipop_offsets(
            [(hips, ankle, l1, l2, [1.0] * 24)],
            fps=30.0, soft_ratio=0.955, max_ratio=0.994, solve_mode="AUTO", pin_boundaries=False,
        )
        # Standing frames (including frame 0) drop cleanly in Z with zero horizontal tug.
        self.assertLess(deltas[0][2], -0.005)
        self.assertAlmostEqual(deltas[0][0], 0.0, places=6)
        self.assertAlmostEqual(deltas[0][1], 0.0, places=6)

        solved_hips = [(h[0] + d[0], h[1] + d[1], h[2] + d[2]) for h, d in zip(hips, deltas)]
        after = antipop_math.detect_knee_pops([
            {"name": "Left", "hips": solved_hips, "ankles": ankle, "upper_len": l1, "lower_len": l2},
        ], fps=30.0)
        self.assertEqual(after["hyperextended_frames"], 0)
        self.assertLess(after["max_extension_ratio"], 0.994)
        self.assertLess(after["max_knee_snap_deg"], before["max_knee_snap_deg"])

        # motion_checks.knee_pop_metrics integrates cleanly when NumPy is available.
        if motion_checks is not None:
            mc = motion_checks.knee_pop_metrics([
                {"name": "Left", "hips": solved_hips, "ankles": ankle, "upper_len": l1, "lower_len": l2},
            ], fps=30.0)
            self.assertTrue(mc["ok"])

    def test_pin_boundaries_and_airborne_stance_and_effector_soft_ik(self):
        l1, l2 = 0.45, 0.45
        leg_len = l1 + l2
        # Airborne high kick should receive near-zero stance weight at peak height.
        ankles = [(0.0, 0.0, 0.08 if i < 6 or i > 18 else 0.08 + 0.55 * math.sin(math.pi * (i - 5) / 14.0)) for i in range(25)]
        w_ground = antipop_math.infer_leg_stance_weights(ankles, leg_len, fps=30.0, contact_mode="GROUNDED", rest_ankle_z=0.08)
        self.assertEqual(w_ground[0], 1.0)
        self.assertEqual(w_ground[12], 0.0)
        self.assertEqual(w_ground[-1], 1.0)
        self.assertEqual(antipop_math.infer_leg_stance_weights(ankles, leg_len, fps=30.0, contact_mode="ALL_FRAMES")[12], 1.0)

        # SOFT_IK_EFFECTOR stance conversion protects grounded frames on kick/walk clips.
        w_eff_ground = antipop_math.effector_soft_weights(w_ground, contact_mode="GROUNDED")
        self.assertEqual(w_eff_ground[0], 0.0)
        self.assertEqual(w_eff_ground[12], 1.0)
        w_eff_auto_kick = antipop_math.effector_soft_weights(w_ground, contact_mode="AUTO")
        self.assertEqual(w_eff_auto_kick[0], 0.0)
        self.assertEqual(w_eff_auto_kick[12], 1.0)
        # Explicit SOFT_IK_EFFECTOR on an all-stationary clip still applies in AUTO.
        self.assertEqual(antipop_math.effector_soft_weights([1.0] * 10, contact_mode="AUTO")[5], 1.0)

        # pin_boundaries=True preserves exact endpoints AND stays pop-free on straight r=1.00!
        for r0 in (0.98, 0.99, 1.00):
            hips_r = [(0.0, 0.0, 0.08 + leg_len * r0)] * 17
            flat_ank = [(0.0, 0.0, 0.08)] * 17
            pinned = antipop_math.solve_pelvis_antipop_offsets(
                [(hips_r, flat_ank, l1, l2, [1.0] * 17)],
                fps=30.0, soft_ratio=0.955, max_ratio=0.994, pin_boundaries=True,
            )
            self.assertEqual(pinned[0], (0.0, 0.0, 0.0))
            self.assertEqual(pinned[-1], (0.0, 0.0, 0.0))
            self.assertLess(pinned[8][2], -0.005)
            sh = [(h[0] + d[0], h[1] + d[1], h[2] + d[2]) for h, d in zip(hips_r, pinned)]
            det = antipop_math.detect_knee_pops([
                {"name": "Left", "hips": sh, "ankles": flat_ank, "upper_len": l1, "lower_len": l2},
            ], fps=30.0)
            self.assertEqual(det["pop_frames"], 0, f"Pinned r0={r0} injected boundary pop: {det}")
            self.assertLess(det["max_knee_snap_deg"], 2.5)

        # Effector soft IK pulls overstretched target back inside max_ratio * leg_len and pins smoothly.
        hips = [(0.0, 0.0, 0.08 + leg_len * 1.02)] * 17
        flat_ankles = [(0.0, 0.0, 0.08)] * 17
        soft_eff = antipop_math.solve_effector_soft_ik(hips, flat_ankles, l1, l2, soft_ratio=0.955, max_ratio=0.994)
        for h, a in zip(hips, soft_eff):
            self.assertLess(antipop_math.leg_extension_ratio(h, a, l1, l2), 0.994)
        soft_eff_pin = antipop_math.solve_effector_soft_ik(
            hips, flat_ankles, l1, l2, fps=30.0, soft_ratio=0.955, max_ratio=0.994, pin_boundaries=True,
        )
        self.assertEqual(soft_eff_pin[0], flat_ankles[0])
        self.assertEqual(soft_eff_pin[-1], flat_ankles[-1])
        self.assertLess(abs(soft_eff_pin[1][2] - flat_ankles[1][2]), abs(soft_eff_pin[8][2] - flat_ankles[8][2]) * 0.25)

        # Analytic 2-bone knee placement preserves exact segment lengths and forward bend plane.
        knee, reached = antipop_math.solve_two_bone_knee_pos((0.0, 0.0, 0.90), (0.0, 0.0, 0.06), l1, l2, (0.0, -1.0, 0.0))
        self.assertAlmostEqual(math.dist((0.0, 0.0, 0.90), knee), l1, places=6)
        self.assertAlmostEqual(math.dist(knee, reached), l2, places=6)
        self.assertLess(knee[1], 0.0)

    def test_symmetric_multileg_stairs_angle_sweep_fps_and_flips(self):
        l1, l2 = 0.45, 0.45
        leg_len = l1 + l2
        # 1. Symmetric wide stance: exact zero L/R lateral bias.
        hips2 = [(0.0, 0.0, 0.84)] * 15
        ank_l = [(0.0, 0.54, 0.08)] * 15
        ank_r = [(0.0, -0.54, 0.08)] * 15
        d2 = antipop_math.solve_pelvis_antipop_offsets(
            [(hips2, ank_l, l1, l2, [1.0] * 15), (hips2, ank_r, l1, l2, [1.0] * 15)],
            fps=30.0, solve_mode="PELVIS_3D",
        )
        self.assertAlmostEqual(d2[7][0], 0.0, places=6)
        self.assertAlmostEqual(d2[7][1], 0.0, places=6)
        self.assertLess(d2[7][2], -0.03)

        # 2. Opposing legs (1.084, 0.949): never hyperextends the opposing leg, reports capped frames cleanly.
        hips3 = [(0.0, 0.0, 0.85)] * 15
        ank3_l = [(0.0, 0.60, 0.08)] * 15
        ank3_r = [(0.0, -0.37, 0.08)] * 15
        d3, diag3 = antipop_math.solve_pelvis_antipop_offsets(
            [(hips3, ank3_l, l1, l2, [1.0] * 15), (hips3, ank3_r, l1, l2, [1.0] * 15)],
            fps=30.0, solve_mode="PELVIS_3D", max_drop_ratio=0.15, return_diagnostics=True,
        )
        h3_mid = (hips3[7][0] + d3[7][0], hips3[7][1] + d3[7][1], hips3[7][2] + d3[7][2])
        self.assertLess(antipop_math.leg_extension_ratio(h3_mid, ank3_l[7], l1, l2), 0.994)
        self.assertLess(antipop_math.leg_extension_ratio(h3_mid, ank3_r[7], l1, l2), 0.994)
        self.assertEqual(diag3["infeasible_frames"], [])

        # 3. 4-step staircase (> 0.5m rise): AUTO recognizes upper steps as stance.
        stairs, stair_hips = [], []
        for step in range(4):
            z = 0.08 + step * 0.18
            for _ in range(5):
                stairs.append((0.0, step * 0.30, z))
                stair_hips.append((0.0, step * 0.30, z + 0.86))
        w_stairs = antipop_math.infer_leg_stance_weights(
            stairs, leg_len, fps=30.0, contact_mode="AUTO", rest_ankle_z=0.08, hip_pts=stair_hips,
        )
        for center in (2, 7, 12, 17):
            self.assertEqual(w_stairs[center], 1.0)

        # 4. All-airborne fast jump returns 0.0 in AUTO & GROUNDED; 1-frame and 2-frame edge cases don't crash.
        jump = [(0.0, i * 0.12, 0.55 + 0.25 * math.sin(math.pi * i / 10.0)) for i in range(11)]
        self.assertEqual(
            antipop_math.infer_leg_stance_weights(jump, leg_len, fps=30.0, contact_mode="AUTO", rest_ankle_z=0.08)[5],
            0.0,
        )
        self.assertEqual(antipop_math.infer_leg_stance_weights([(0.0, 0.0, 0.50)], leg_len, contact_mode="GROUNDED", rest_ankle_z=0.08), [0.0])
        self.assertEqual(len(antipop_math.solve_pelvis_antipop_offsets([([(0, 0, 0.95)] * 2, [(0, 0, 0.08)] * 2, l1, l2, [1.0, 1.0])])), 2)

        # 5. AUTO vertical-to-radial angle sweep smoothness (no slope kink).
        sweep = [
            antipop_math._project_pelvis_for_leg(
                (0.0, 0.0, 0.0),
                (0.0, leg_len * 1.02 * math.sin(math.radians(deg)), -leg_len * 1.02 * math.cos(math.radians(deg))),
                leg_len * 0.985,
                True,
            )
            for deg in range(25, 65)
        ]
        max_step = max(math.dist(sweep[i], sweep[i + 1]) for i in range(len(sweep) - 1))
        self.assertLess(max_step, 0.005)

        # 6. FPS invariance of velocity-kink snap + signed bend-plane flip + NaN rejection.
        def _kink_track(fps):
            n = int(round(fps * 0.5))
            mid = n // 2
            h_pts = [(0.0, 0.0, 0.98)] * n
            a_pts = []
            for i in range(n):
                dt = (i - mid) / fps
                r = 0.99 if dt <= 0 else max(0.85, 0.99 - 0.6 * dt)
                a_pts.append((0.0, 0.0, 0.98 - leg_len * r))
            return antipop_math.detect_knee_pops([{"name": "L", "hips": h_pts, "ankles": a_pts, "upper_len": l1, "lower_len": l2}], fps=fps)

        s30 = _kink_track(30.0)["max_knee_snap_deg"]
        s60 = _kink_track(60.0)["max_knee_snap_deg"]
        self.assertGreater(s30, 2.5)
        self.assertGreater(s60, 2.5)
        self.assertLess(abs(s60 - s30) / max(s30, 1e-6), 0.35)

        flip_det = antipop_math.detect_knee_pops([{
            "name": "L",
            "hips": [(0.0, 0.0, 0.90)] * 4,
            "knees": [(0.0, -0.10, 0.48), (0.0, -0.08, 0.48), (0.0, 0.10, 0.48), (0.0, 0.12, 0.48)],
            "ankles": [(0.0, 0.0, 0.08)] * 4,
            "upper_len": l1,
            "lower_len": l2,
            "frame_numbers": [10, 11, 12, 13],
        }], fps=30.0)
        self.assertEqual(flip_det["flip_frames"], 1)
        self.assertEqual(flip_det["flip_frame_numbers"], [12])

        with self.assertRaises(ValueError):
            antipop_math.detect_knee_pops([{
                "name": "L", "hips": [(0.0, math.nan, 0.9)], "ankles": [(0.0, 0.0, 0.08)], "upper_len": l1, "lower_len": l2,
            }])


class AnimatorPackCardTests(unittest.TestCase):
    def test_card_ltr_rtl_and_actions(self):
        calls = []
        snap = animator_pack_card.Snapshot(
            armature_name="HeroRig",
            active_bone="Hand.L",
            mesh_name="HeroMesh",
            picker_bones=("Head", "Chest", "Hand.L", "Foot.L"),
            action_layers=("Base", "UpperOverride"),
            bone_collections=("Arms", "Legs"),
            overlay_active=True,
        )
        src = types.SimpleNamespace(
            snapshot=lambda: snap,
            apply=lambda action, value, opts, host: (calls.append((action, value, opts)) or True, "success", action, ""),
        )
        card = animator_pack_card.AnimatorPackCard(src)
        host = FakeHost()
        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[3], 625.0)   # Kit rhythm (4.1.0): groups breathe; still well inside 800.
        card.act("space_type", "BONE", host)
        card.act("space_switch", None, host)
        card.act("mask_preset", "ARMS_ONLY", host)
        card.act("mask_layer", "UpperOverride", host)
        card.act("mask_collection", "Arms", host)
        card.act("apply_mask", None, host)
        self.assertEqual(calls[-1][2]["mask_layer"], "UpperOverride")
        self.assertEqual(calls[-1][2]["mask_collection"], "Arms")
        card.act("toggle_trail", None, host)
        card.act("show_trail", None, host)
        card.act("edit_trail_knots", None, host)
        card.act("capture_ghosts", None, host)
        card.act("clear_overlay", None, host)
        card.act("toggle_picker", None, host)
        card.act("build_picker", None, host)
        card.act("pick_bone", "Head", host)
        # Test Knee Anti-Pop expanded cleanly on its own (zero scroll on 800px viewport in LTR & RTL).
        card_ap = animator_pack_card.AnimatorPackCard(src)
        card_ap.act("toggle_antipop", None, host)
        for rtl in (False, True):
            with self.subTest(antipop_open=True, rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan_open = card_ap.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertLessEqual(plan_open.card[3], 760.0)
        card.act("toggle_antipop", None, host)
        card.act("antipop_threshold", "0.97", host)
        card.act("antipop_legs", "LEFT", host)
        card.act("antipop_mode", "PELVIS_3D", host)
        card.act("toggle_antipop_more", None, host)
        card.act("antipop_contact", "GROUNDED", host)
        card.act("antipop_pin", "PIN", host)
        card.set_antipop_diag("HeroRig", 14, (12, 14, 16), "warn", "Peak 101.8% at f14")
        card.act("check_knee_pop", None, host)
        card.act("antipop_jump_worst", None, host)
        card.act("antipop_jump_prev", None, host)
        card.act("antipop_jump_next", None, host)
        card.act("soften_knee_pop", None, host)
        self.assertEqual(calls[-1][0], "soften_knee_pop")
        self.assertAlmostEqual(calls[-1][2]["antipop_threshold"], 0.97)
        self.assertEqual(calls[-1][2]["antipop_legs"], "LEFT")
        self.assertEqual(calls[-1][2]["antipop_mode"], "PELVIS_3D")
        self.assertEqual(calls[-1][2]["antipop_contact"], "GROUNDED")
        self.assertEqual(calls[-1][2]["antipop_pin"], "PIN")
        # Changing settings clears cached diagnostic.
        card.act("antipop_legs", "BOTH", host)
        self.assertIsNone(card.antipop_diag)
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")
        self.assertEqual(len(calls), 13)


class AnimatorSlidersAndToolsMathTests(unittest.TestCase):
    def test_all_17_slider_modes_and_overshoot(self):
        self.assertEqual(len(smath.SLIDER_MODES), 17)
        pts = [(1.0, 0.0), (5.0, 2.0), (10.0, 1.0), (15.0, 4.0), (20.0, 0.0)]
        for mode in smath.SLIDER_MODES:
            with self.subTest(mode=mode):
                res_pos = smath.apply_slider_to_keyframes(pts, [1, 2, 3], mode, 0.5, default_value=0.0, seed=7)
                res_neg = smath.apply_slider_to_keyframes(pts, [1, 2, 3], mode, -0.5, default_value=0.0, seed=7)
                self.assertTrue(res_pos["keyframes"])
                self.assertTrue(res_neg["keyframes"])
        # Tween exact midpoint at factor=0 and overshoot at factor=1.5.
        tw_mid = smath.apply_slider_to_keyframes([(1.0, 0.0), (5.0, 10.0), (9.0, 4.0)], [1], "TWEEN", 0.0)
        self.assertAlmostEqual(tw_mid["keyframes"][1][1], 2.0, places=5)
        tw_ov = smath.apply_slider_to_keyframes([(1.0, 0.0), (5.0, 10.0), (9.0, 4.0)], [1], "TWEEN", 1.5, overshoot=True)
        self.assertGreater(tw_ov["keyframes"][1][1], 4.0)
        # Simplify decimates collinear interior key; Bake adds missing integer frames.
        collinear = [(1.0, 0.0), (5.0, 4.0), (9.0, 8.0), (13.0, 12.0)]
        dec = smath.apply_slider_to_keyframes(collinear, [0, 1, 2, 3], "SIMPLIFY_BAKE", -0.8)
        self.assertLess(len(dec["keyframes"]), len(collinear))
        baked = smath.apply_slider_to_keyframes([(1.0, 0.0), (5.0, 4.0)], [0, 1], "SIMPLIFY_BAKE", 0.5, step_frames=1)
        self.assertEqual(len(baked["keyframes"]), 5)
        # Smooth reduces noisy spike; Harsh exaggerates it.
        noisy = [(1.0, 0.0), (2.0, 0.0), (3.0, 5.0), (4.0, 0.0), (5.0, 0.0)]
        sm = smath.apply_slider_to_keyframes(noisy, [1, 2, 3], "SMOOTH_HARSH", -0.8)
        hs = smath.apply_slider_to_keyframes(noisy, [1, 2, 3], "SMOOTH_HARSH", 0.8)
        self.assertLess(sm["keyframes"][2][1], 5.0)
        self.assertGreater(hs["keyframes"][2][1], 5.0)
        # Hierarchy stagger orders root -> mid -> tip.
        ordered = smath.order_bone_chain_for_stagger(
            ["Tail.003", "Tail.001", "Tail.002"],
            {"Tail.003": "Tail.002", "Tail.002": "Tail.001", "Tail.001": None},
        )
        self.assertEqual(ordered, ["Tail.001", "Tail.002", "Tail.003"])
        # Euler unwrap & Quaternion shortest-arc continuity.
        unwrapped = smath.unwrap_euler_sequence([0.1, 0.1 + 2.0 * math.pi, 0.2 - 2.0 * math.pi])
        self.assertAlmostEqual(unwrapped[1], 0.1, places=5)
        self.assertAlmostEqual(unwrapped[2], 0.2, places=5)
        qs = smath.normalize_quaternion_sequence([(2.0, 0.0, 0.0, 0.0), (-1.0, 0.0, 0.0, 0.0)])
        self.assertAlmostEqual(qs[0][0], 1.0, places=5)
        self.assertAlmostEqual(qs[1][0], 1.0, places=5)

    def test_pivot_repath_mirror_selsets_and_velocity_math(self):
        # 90 deg Z rotation of (2, 0, 0) around pivot (1, 0, 0) -> (1, 1, 0).
        pt = tmath.apply_pivot_delta_point((2.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 0.5), (0.0, 0.0, 90.0))
        self.assertAlmostEqual(pt[0], 1.0, places=4)
        self.assertAlmostEqual(pt[1], 1.0, places=4)
        self.assertAlmostEqual(pt[2], 0.5, places=4)
        # Smoothstep boundary falloff.
        self.assertEqual(tmath.range_falloff_weight(1, 1, 20, 4), 0.0)
        self.assertAlmostEqual(tmath.range_falloff_weight(10, 1, 20, 4), 1.0, places=5)
        self.assertEqual(tmath.range_falloff_weight(20, 1, 20, 4), 0.0)
        # Repathing straight walk along 90-degree bent curve preserves arc-length & turns heading.
        orig = [(0.0, float(i) * 0.2, 0.05 * math.sin(i)) for i in range(11)]
        bent = [(0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 1.0, 0.0), (2.0, 1.0, 0.0)]
        repathed = tmath.compute_repath_frames(orig, bent, preserve_speed=True, bank_strength=0.5)
        self.assertEqual(len(repathed), len(orig))
        self.assertGreater(repathed[-1]["new_pos"][0], 0.8)
        self.assertAlmostEqual(repathed[-1]["yaw_delta"], -math.pi / 2.0, delta=0.25)
        # Extended bone mirroring (EN + JP MMD) + half-cycle phase shift.
        self.assertEqual(tmath.mirror_bone_name_extended("Hand.L"), "Hand.R")
        self.assertEqual(tmath.mirror_bone_name_extended("LeftUpperArm"), "RightUpperArm")
        self.assertEqual(tmath.mirror_bone_name_extended("左腕"), "右腕")
        self.assertEqual(tmath.mirror_bone_name_extended("Spine"), "Spine")
        self.assertEqual(tmath.mirror_frame_source(1, 1, 25, cycle_half_offset=True), 13)
        self.assertEqual(tmath.mirror_frame_source(13, 1, 25, cycle_half_offset=True), 1)
        # Selection set round-trip & sanitization.
        blob = tmath.serialize_selection_sets({"Arms": {"bones": ["Hand.L", "Hand.R", "Hand.L"], "color": "TEAL"}})
        parsed = tmath.parse_selection_sets(blob)
        self.assertEqual(parsed["Arms"]["bones"], ["Hand.L", "Hand.R"])
        self.assertEqual(parsed["Arms"]["color"], "TEAL")
        # Velocity spacing colors.
        cols = tmath.spacing_velocity_colors([(0, 0, 0), (0.1, 0, 0), (1.1, 0, 0)])
        self.assertEqual(len(cols), 2)
        self.assertLess(cols[0][0], cols[1][0])

    def test_v300_animator_schemas_references_and_card_pro_tools(self):
        self.assertIn("anim_sliders", ACTION_SCHEMAS)
        self.assertIn("anim_motion_tools", ACTION_SCHEMAS)
        # CAMERA space switch validated.
        cam_op = validate_operation({
            "kind": "anim_space_switch",
            "target": "o1",
            "parameters": {"bone_name": "Hand.L", "space_type": "CAMERA", "frame_start": 1, "frame_end": 12},
        })
        self.assertEqual(cam_op["parameters"]["space_type"], "CAMERA")
        # Sliders schema validation & refusal on bad range.
        sl_op = validate_operation({
            "kind": "anim_sliders",
            "target": "o1",
            "parameters": {"mode": "TIME_OFFSET_STAGGER", "factor": 0.4, "frame_start": 1, "frame_end": 24},
        })
        self.assertEqual(sl_op["parameters"]["mode"], "TIME_OFFSET_STAGGER")
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "anim_sliders", "target": "o1",
                "parameters": {"mode": "TWEEN", "frame_start": 20, "frame_end": 5},
            })
        # Motion tools validation, pointer refs, and read-only SELECTION_SET_INSPECT.
        rp_op = validate_operation({
            "kind": "anim_motion_tools",
            "target": "o1",
            "parameters": {"operation": "REPATH_APPLY", "curve": "o9", "align_heading": True},
        })
        self.assertIn("o9", affected_references(rp_op))
        xf_op = validate_operation({
            "kind": "anim_motion_tools",
            "target": "o1",
            "parameters": {"operation": "XFORM_TRANSFER", "source": "o8", "frame_start": 1, "frame_end": 12},
        })
        self.assertIn("o8", affected_references(xf_op))
        insp = validate_operation({
            "kind": "anim_motion_tools",
            "target": "o1",
            "parameters": {"operation": "SELECTION_SET_INSPECT"},
        })
        self.assertTrue(action_v250_registry.v250_read_only_target(insp))
        self.assertTrue(agent_catalog_examples.is_read_only_operation(insp))
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "anim_motion_tools", "target": "o1",
                "parameters": {"operation": "REPATH_APPLY"},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "anim_motion_tools", "target": "o1",
                "parameters": {"operation": "SELECTION_SET_SAVE"},
            })
        # Learn routes resolve to + > Rig > Animator Pack.
        for k, p in (
            ("anim_sliders", {"mode": "TWEEN", "factor": 0.5}),
            ("anim_motion_tools", {"operation": "GLOBAL_OFFSET"}),
        ):
            r = hand({"kind": k, "parameters": p})
            self.assertTrue(r.routes)
            self.assertEqual(r.routes[0].angelo_path[0], "+")
        # Card Pro Tools & Selection Sets layout in LTR + RTL.
        calls = []
        snap = animator_pack_card.Snapshot(
            armature_name="HeroRig",
            active_bone="Hand.L",
            mesh_name="HeroMesh",
            has_camera=True,
            has_temp_pivot=True,
            has_repath_curve=True,
            has_xform_clip=True,
            live_trail=True,
            selection_sets=(("Arms", 4), ("Legs", 4)),
        )
        src = types.SimpleNamespace(
            snapshot=lambda: snap,
            apply=lambda action, value, opts, host: (calls.append((action, value, opts)) or True, "success", action, ""),
        )
        card = animator_pack_card.AnimatorPackCard(src)
        host = FakeHost()
        card.act("toggle_pro_tools", None, host)
        for rtl in (False, True):
            with self.subTest(pro_tools=True, rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 900, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[3], 880.0)   # Within the 900 px region's edges; the rest scrolls (card_kit_fit).
        card.act("slider_mode", "TIME_OFFSET_STAGGER", host)
        card.act("scrub_slider", None, host)
        card.act("temp_pivot_create", None, host)
        card.act("temp_pivot_bake", None, host)
        card.act("xform_copy", None, host)
        card.act("xform_paste", None, host)
        card.act("xform_hold", None, host)
        card.act("offset_space", "CAMERA", host)
        card.act("global_offset_current", None, host)
        card.act("repath_extract", None, host)
        card.act("repath_apply", None, host)
        card.act("mirror_anim_half", None, host)
        card.act("toggle_picker", None, host)
        card.act("selset_select", "Arms", host)
        card.act("selset_key", "Arms", host)
        card.act("selset_reset", "Arms", host)
        self.assertEqual(calls[0][2]["slider_mode"], "TIME_OFFSET_STAGGER")
        self.assertIn("repath_apply", [c[0] for c in calls])
        self.assertIn("selset_key", [c[0] for c in calls])


class _Vec2:
    """Minimal 2D vector supporting `.x/.y`, indexing, and tuple assignment like Blender keyframe coords."""

    def __init__(self, x=0.0, y=0.0):
        self.x = float(x)
        self.y = float(y)

    def __getitem__(self, idx):
        return self.x if idx == 0 else self.y

    def __setitem__(self, idx, val):
        if idx == 0:
            self.x = float(val)
        else:
            self.y = float(val)

    def __iter__(self):
        yield self.x
        yield self.y

    def __repr__(self):
        return f"_Vec2({self.x}, {self.y})"


class _FakeKeyframe:
    def __init__(
        self, frame, value, *, interpolation="BEZIER", ktype="KEYFRAME", easing="AUTO",
        back=1.70158, amplitude=0.0, period=0.0,
        hl=None, hr=None, hl_type="AUTO_CLAMPED", hr_type="AUTO_CLAMPED",
        selected=False, sel_l=False, sel_r=False,
    ):
        self._co = _Vec2(frame, value)
        self._hl = _Vec2(*(hl if hl is not None else (frame - 1.0, value)))
        self._hr = _Vec2(*(hr if hr is not None else (frame + 1.0, value)))
        self.handle_left_type = hl_type
        self.handle_right_type = hr_type
        self.interpolation = interpolation
        self.type = ktype
        self.easing = easing
        self.back = float(back)
        self.amplitude = float(amplitude)
        self.period = float(period)
        self.select_control_point = bool(selected)
        self.select_left_handle = bool(sel_l)
        self.select_right_handle = bool(sel_r)

    @property
    def co(self):
        return self._co

    @co.setter
    def co(self, val):
        self._co = _Vec2(val[0], val[1])

    @property
    def handle_left(self):
        return self._hl

    @handle_left.setter
    def handle_left(self, val):
        self._hl = _Vec2(val[0], val[1])

    @property
    def handle_right(self):
        return self._hr

    @handle_right.setter
    def handle_right(self, val):
        self._hr = _Vec2(val[0], val[1])


class _FakeKeyframeCollection:
    def __init__(self, keys=()):
        self._items = list(keys)
        self.insert_calls = 0
        self.remove_calls = 0

    def __len__(self):
        return len(self._items)

    def __iter__(self):
        return iter(self._items)

    def __getitem__(self, idx):
        return self._items[idx]

    def insert(self, frame, value, options=None):
        self.insert_calls += 1
        frame = float(frame)
        value = float(value)
        for kp in self._items:
            if abs(kp.co.x - frame) < 1e-4:
                kp.co.y = value
                return kp
        kp = _FakeKeyframe(frame, value)
        self._items.append(kp)
        self._items.sort(key=lambda p: p.co.x)
        return kp

    def remove(self, kp, fast=False):
        self.remove_calls += 1
        self._items.remove(kp)


class _FakeFCurve:
    def __init__(self, data_path, array_index=0, keys=(), *, eval_fn=None):
        self.data_path = data_path
        self.array_index = int(array_index)
        self.keyframe_points = _FakeKeyframeCollection(keys)
        self.mute = False
        self.lock = False
        self.modifiers = ()
        self._eval_fn = eval_fn

    def evaluate(self, frame):
        if self._eval_fn is not None:
            return float(self._eval_fn(float(frame)))
        pts = list(self.keyframe_points)
        if not pts:
            return 0.0
        f = float(frame)
        if f <= pts[0].co.x:
            return float(pts[0].co.y)
        if f >= pts[-1].co.x:
            return float(pts[-1].co.y)
        for i in range(len(pts) - 1):
            x0, y0 = pts[i].co.x, pts[i].co.y
            x1, y1 = pts[i + 1].co.x, pts[i + 1].co.y
            if x0 <= f <= x1:
                if abs(f - x1) < 1e-9:
                    return float(y1)
                if pts[i].interpolation == "CONSTANT":
                    return float(y0)
                t = (f - x0) / max(x1 - x0, 1e-9)
                return float(y0 + t * (y1 - y0))
        return float(pts[-1].co.y)

    def update(self):
        self.keyframe_points._items.sort(key=lambda p: p.co.x)


class _FakeMat4:
    """Minimal 4x4 translation-only matrix harness for host-testing space switch logic."""

    def __init__(self, tx=0.0, ty=0.0, tz=0.0):
        self.t = (float(tx), float(ty), float(tz))

    def copy(self):
        return _FakeMat4(*self.t)

    def inverted(self):
        return _FakeMat4(-self.t[0], -self.t[1], -self.t[2])

    def __matmul__(self, other):
        return _FakeMat4(self.t[0] + other.t[0], self.t[1] + other.t[1], self.t[2] + other.t[2])

    @property
    def translation(self):
        return _FakeVec3(*self.t)

    def to_quaternion(self):
        return _FakeQuat()


class _FakeVec3:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __sub__(self, other):
        return _FakeVec3(self.x - other.x, self.y - other.y, self.z - other.z)

    @property
    def length(self):
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    def __iter__(self):
        yield self.x
        yield self.y
        yield self.z


class _FakeQuat:
    def normalized(self):
        return self

    def dot(self, _other):
        return 1.0


def _make_fake_bpy_env():
    """Build a minimal fake ``bpy`` module tree for host-testing Blender operator modules safely."""
    bpy_mod = types.ModuleType("bpy")
    bpy_types = types.ModuleType("bpy.types")
    bpy_props = types.ModuleType("bpy.props")
    bpy_utils = types.ModuleType("bpy.utils")

    class _BaseOp:
        def __init__(self):
            self.reports = []

        def report(self, level, message):
            self.reports.append((set(level), str(message)))

    class _BasePanel:
        pass

    class _SpaceView3D:
        handlers = []
        removed = []

        @classmethod
        def draw_handler_add(cls, fn, args, region_type, draw_type):
            handle = (fn, args, region_type, draw_type)
            cls.handlers.append(handle)
            return handle

        @classmethod
        def draw_handler_remove(cls, handle, region_type):
            cls.removed.append((handle, region_type))
            if handle in cls.handlers:
                cls.handlers.remove(handle)

    class _Header:
        _draws = []

        @classmethod
        def append(cls, fn):
            cls._draws.append(fn)

        @classmethod
        def remove(cls, fn):
            if fn in cls._draws:
                cls._draws.remove(fn)

    bpy_types.Operator = _BaseOp
    bpy_types.Panel = _BasePanel
    bpy_types.SpaceView3D = _SpaceView3D
    bpy_types.DOPESHEET_HT_header = _Header
    bpy_types.GRAPH_HT_header = _Header
    bpy_types.Context = object
    bpy_props.BoolProperty = lambda **kw: kw.get("default", False)
    bpy_props.EnumProperty = lambda **kw: kw.get("default", "")
    bpy_props.FloatProperty = lambda **kw: kw.get("default", 0.0)
    bpy_props.FloatVectorProperty = lambda **kw: kw.get("default", (0.0, 0.0, 0.0))
    bpy_props.IntProperty = lambda **kw: kw.get("default", 0)
    bpy_props.StringProperty = lambda **kw: kw.get("default", "")
    bpy_utils.register_class = lambda _cls: None
    bpy_utils.unregister_class = lambda _cls: None

    bpy_mod.types = bpy_types
    bpy_mod.props = bpy_props
    bpy_mod.utils = bpy_utils
    bpy_mod.data = types.SimpleNamespace(objects={}, actions=types.SimpleNamespace(new=lambda name: None))
    bpy_mod.context = types.SimpleNamespace(region=None, area=None, scene=None, view_layer=None, window=None, window_manager=None)
    bpy_mod.app = types.SimpleNamespace(
        handlers=types.SimpleNamespace(depsgraph_update_post=[], load_pre=[]),
        timers=types.SimpleNamespace(register=lambda *a, **k: None, is_registered=lambda _f: False, unregister=lambda _f: None),
    )
    blf_mod = types.ModuleType("blf")
    gpu_mod = types.ModuleType("gpu")
    gpu_extras_mod = types.ModuleType("gpu_extras")
    gpu_batch_mod = types.ModuleType("gpu_extras.batch")
    gpu_batch_mod.batch_for_shader = lambda *a, **k: None
    bpy_extras_mod = types.ModuleType("bpy_extras")
    v3d_utils_mod = types.ModuleType("bpy_extras.view3d_utils")
    mathutils_mod = types.ModuleType("mathutils")
    mathutils_mod.Matrix = _FakeMat4
    mathutils_mod.Vector = _FakeVec3
    mathutils_mod.Quaternion = _FakeQuat
    mathutils_mod.Euler = lambda *a, **k: None
    return {
        "bpy": bpy_mod,
        "bpy.types": bpy_types,
        "bpy.props": bpy_props,
        "bpy.utils": bpy_utils,
        "blf": blf_mod,
        "gpu": gpu_mod,
        "gpu_extras": gpu_extras_mod,
        "gpu_extras.batch": gpu_batch_mod,
        "bpy_extras": bpy_extras_mod,
        "bpy_extras.view3d_utils": v3d_utils_mod,
        "mathutils": mathutils_mod,
    }


class _HashableNS:
    """Hashable namespace mimicking Blender ID datablocks (which hash by identity)."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


class _BoneColl:
    """Minimal Blender bpy_prop_collection mimic for bones (iterates items, checks membership by name)."""

    def __init__(self, bones):
        self._by_name = {b.name: b for b in bones}

    def __iter__(self):
        return iter(self._by_name.values())

    def __contains__(self, name):
        return name in self._by_name

    def __getitem__(self, name):
        return self._by_name[name]

    def get(self, name, default=None):
        return self._by_name.get(name, default)


class Round2AnimatorPackRegressionTests(unittest.TestCase):
    """Regression suite for Round 2 Animator Pack audit fixes (R2-P1-02A..02E, R2-P2)."""

    def test_r2_slider_lossless_snapshot_inplace_and_cancel_metadata(self):
        from angelo_agent import animator_sliders_core as slc

        k0 = _FakeKeyframe(
            1, 0.0, interpolation="BEZIER", ktype="EXTREME", easing="EASE_IN",
            back=2.2, amplitude=0.8, period=0.35,
            hl=(0.2, -0.4), hr=(2.4, 0.9), hl_type="FREE", hr_type="ALIGNED",
            selected=False, sel_l=True, sel_r=False,
        )
        k1 = _FakeKeyframe(
            5, 1.0, interpolation="BACK", ktype="BREAKDOWN", easing="EASE_IN_OUT",
            back=3.1, amplitude=1.4, period=0.6,
            hl=(3.5, 0.5), hr=(6.8, 1.7), hl_type="FREE", hr_type="VECTOR",
            selected=True, sel_l=True, sel_r=True,
        )
        k2 = _FakeKeyframe(
            10, 4.0, interpolation="ELASTIC", ktype="MOVING_HOLD", easing="EASE_OUT",
            back=1.5, amplitude=2.0, period=0.9,
            hl=(8.5, 3.2), hr=(11.5, 4.4), hl_type="ALIGNED", hr_type="AUTO",
            selected=False, sel_l=False, sel_r=True,
        )
        b_arm = _HashableNS(name="Arm", parent=None, select=True)
        fc = _FakeFCurve('pose.bones["Arm"].location', 0, [k0, k1, k2])
        act = types.SimpleNamespace(fcurves=[fc], layers=[], library=None, override_library=None)
        arm = types.SimpleNamespace(
            name="HeroRig",
            type="ARMATURE",
            library=None,
            override_library=None,
            animation_data=types.SimpleNamespace(action=act, action_slot=None),
            data=types.SimpleNamespace(bones=_BoneColl([b_arm]), shape_keys=None, library=None, override_library=None),
            pose=types.SimpleNamespace(bones=_BoneColl([b_arm])),
        )
        scene = types.SimpleNamespace(frame_current=5)

        entries = slc._collect_target_entries(scene, arm, include_shape_keys=False)
        snaps = slc._snapshot_fcurves(entries)

        # Scrub in place: key count unchanged -> ZERO insert/remove churn!
        res = slc.apply_anim_slider(scene, arm, mode="TWEEN", factor=0.5)
        self.assertEqual(res["curves_modified"], 1)
        self.assertEqual(res["keys_modified"], 1)
        self.assertEqual(fc.keyframe_points.insert_calls, 0)
        self.assertEqual(fc.keyframe_points.remove_calls, 0)
        self.assertNotAlmostEqual(fc.keyframe_points[1].co.y, 1.0, places=3)

        # Cancel / restore: still in-place (0 inserts/removes) AND restores all 14 RNA metadata fields!
        slc._restore_fcurves(snaps)
        self.assertEqual(fc.keyframe_points.insert_calls, 0)
        self.assertEqual(fc.keyframe_points.remove_calls, 0)
        r1 = fc.keyframe_points[1]
        self.assertAlmostEqual(r1.co.x, 5.0)
        self.assertAlmostEqual(r1.co.y, 1.0)
        self.assertEqual(tuple(r1.handle_left), (3.5, 0.5))
        self.assertEqual(tuple(r1.handle_right), (6.8, 1.7))
        self.assertEqual(r1.handle_left_type, "FREE")
        self.assertEqual(r1.handle_right_type, "VECTOR")
        self.assertEqual(r1.interpolation, "BACK")
        self.assertEqual(r1.type, "BREAKDOWN")
        self.assertEqual(r1.easing, "EASE_IN_OUT")
        self.assertAlmostEqual(r1.back, 3.1)
        self.assertAlmostEqual(r1.amplitude, 1.4)
        self.assertAlmostEqual(r1.period, 0.6)
        self.assertTrue(r1.select_control_point)
        self.assertTrue(r1.select_left_handle)
        self.assertTrue(r1.select_right_handle)

        # Structural change (BAKE adds keys) followed by restore still recovers exact original metadata.
        slc.apply_anim_slider(scene, arm, mode="SIMPLIFY_BAKE", factor=1.0, frame_start=1, frame_end=10)
        self.assertGreater(len(fc.keyframe_points), 3)
        slc._restore_fcurves(snaps)
        self.assertEqual(len(fc.keyframe_points), 3)
        self.assertEqual(fc.keyframe_points[1].interpolation, "BACK")
        self.assertEqual(fc.keyframe_points[1].type, "BREAKDOWN")
        self.assertEqual(fc.keyframe_points[1].handle_left_type, "FREE")
        self.assertEqual(fc.keyframe_points[2].interpolation, "ELASTIC")
        self.assertEqual(fc.keyframe_points[2].type, "MOVING_HOLD")

    def test_r2_slider_simplify_bake_curved_eval_and_interpolation(self):
        from angelo_agent import animator_sliders_core as slc

        # Quadratic curve y(f) = ((f - 1) / 9)^2 != piecewise linear; linear at f=5 would be 0.4444, curved is 0.1975.
        def curved_eval(f):
            t = max(0.0, min(1.0, (f - 1.0) / 9.0))
            return t * t

        k0 = _FakeKeyframe(1, 0.0, interpolation="LINEAR", ktype="KEYFRAME", selected=True)
        k1 = _FakeKeyframe(10, 1.0, interpolation="CONSTANT", ktype="EXTREME", selected=True)
        fc = _FakeFCurve("location", 0, [k0, k1], eval_fn=curved_eval)
        obj = types.SimpleNamespace(
            name="HeroMesh",
            type="MESH",
            library=None,
            override_library=None,
            animation_data=types.SimpleNamespace(action=types.SimpleNamespace(fcurves=[fc], layers=[]), action_slot=None),
            data=types.SimpleNamespace(shape_keys=None),
        )
        scene = types.SimpleNamespace(frame_current=5)

        res = slc.apply_anim_slider(scene, obj, mode="SIMPLIFY_BAKE", factor=1.0, frame_start=1, frame_end=10)
        self.assertGreater(res["keys_modified"], 0)
        by_frame = {int(round(kp.co.x)): kp for kp in fc.keyframe_points}
        self.assertIn(5, by_frame)
        # Baked value matches true curved evaluation (~0.1975), NOT piecewise linear (0.4444)!
        self.assertAlmostEqual(by_frame[5].co.y, curved_eval(5.0), places=5)
        self.assertGreater(abs(by_frame[5].co.y - (4.0 / 9.0)), 0.2)
        # Original interpolation preserved on surviving keys and inherited on baked segment (NOT forced to BEZIER)!
        self.assertEqual(by_frame[1].interpolation, "LINEAR")
        self.assertEqual(by_frame[5].interpolation, "LINEAR")
        self.assertEqual(by_frame[10].interpolation, "CONSTANT")
        self.assertEqual(by_frame[10].type, "EXTREME")

    def test_r2_slider_stagger_rank_zero_exact_progression(self):
        from angelo_agent import animator_sliders_core as slc

        # Math-level check: explicit stagger_shift=0.0 must NOT fall back to factor * max_time_shift!
        pts = [(0.0, 0.0), (10.0, 10.0), (20.0, 20.0)]
        out_zero = smath.apply_slider_to_keyframes(
            pts, [1], mode="TIME_OFFSET_STAGGER", factor=0.5, max_time_shift=4.0, stagger_shift=0.0,
        )["keyframes"]
        self.assertAlmostEqual(out_zero[1][1], 10.0, places=6)
        out_default = smath.apply_slider_to_keyframes(
            pts, [1], mode="TIME_OFFSET_STAGGER", factor=0.5, max_time_shift=4.0, stagger_shift=None,
        )["keyframes"]
        self.assertAlmostEqual(out_default[1][1], 8.0, places=6)

        # Full 3-bone chain (Spine -> UpperArm -> Forearm): ranks 0, 1, 2 must yield (10.0, 8.0, 6.0), NOT (8, 8, 6)!
        b_spine = _HashableNS(name="Spine", parent=None, select=True)
        b_upper = _HashableNS(name="UpperArm", parent=b_spine, select=True)
        b_fore = _HashableNS(name="Forearm", parent=b_upper, select=True)
        bones = _BoneColl([b_spine, b_upper, b_fore])
        fcs = {}
        for bname in ("Spine", "UpperArm", "Forearm"):
            fcs[bname] = _FakeFCurve(
                f'pose.bones["{bname}"].location', 0,
                [_FakeKeyframe(0, 0.0), _FakeKeyframe(10, 10.0, selected=True), _FakeKeyframe(20, 20.0)],
            )
        arm = types.SimpleNamespace(
            name="HeroRig",
            type="ARMATURE",
            library=None,
            override_library=None,
            animation_data=types.SimpleNamespace(
                action=types.SimpleNamespace(fcurves=list(fcs.values()), layers=[]),
                action_slot=None,
            ),
            data=types.SimpleNamespace(bones=bones),
            pose=types.SimpleNamespace(bones=bones),
        )
        scene = types.SimpleNamespace(frame_current=10)

        slc.apply_anim_slider(
            scene, arm, mode="TIME_OFFSET_STAGGER", factor=0.5, max_time_shift=4.0,
            bone_names=["Spine", "UpperArm", "Forearm"],
        )
        vals = tuple(round(fcs[b].keyframe_points[1].co.y, 4) for b in ("Spine", "UpperArm", "Forearm"))
        self.assertEqual(vals, (10.0, 8.0, 6.0))

    def test_r2_slider_shared_batch_selection_scope(self):
        from angelo_agent import animator_sliders_core as slc

        fc_sel = _FakeFCurve(
            'pose.bones["Hand.L"].location', 0,
            [_FakeKeyframe(1, 0.0), _FakeKeyframe(5, 2.0, selected=True), _FakeKeyframe(10, 0.0)],
        )
        fc_unsel = _FakeFCurve(
            'pose.bones["Hand.L"].location', 1,
            [_FakeKeyframe(1, 0.0), _FakeKeyframe(5, 3.0, selected=False), _FakeKeyframe(10, 0.0)],
        )
        b_hand = _HashableNS(name="Hand.L", parent=None, select=True)
        arm = types.SimpleNamespace(
            name="HeroRig",
            type="ARMATURE",
            library=None,
            override_library=None,
            animation_data=types.SimpleNamespace(
                action=types.SimpleNamespace(fcurves=[fc_sel, fc_unsel], layers=[]),
                action_slot=None,
            ),
            data=types.SimpleNamespace(bones=_BoneColl([b_hand])),
            pose=types.SimpleNamespace(bones=_BoneColl([b_hand])),
        )
        scene = types.SimpleNamespace(frame_current=5)

        res = slc.apply_anim_slider(scene, arm, mode="PUSH_PULL", factor=0.5)
        self.assertEqual(res["curves_modified"], 1)
        self.assertEqual(res["keys_modified"], 1)
        # Selected curve moved, unselected sibling curve stayed completely untouched!
        self.assertNotAlmostEqual(fc_sel.keyframe_points[1].co.y, 2.0, places=3)
        self.assertAlmostEqual(fc_unsel.keyframe_points[1].co.y, 3.0, places=6)

    def test_r2_slider_modal_overlay_passes_ui_scale_hud_cleanup_and_key_count(self):
        fake_env = _make_fake_bpy_env()
        # Import animator_sliders cleanly under fake bpy without leaving polluted sys.modules behind.
        before_mods = dict(sys.modules)
        sys.modules.pop("angelo_agent.animator_sliders", None)
        sys.modules.pop("angelo_agent.viewport_hud", None)
        try:
            with mock.patch.dict(sys.modules, fake_env):
                import importlib
                sl = importlib.import_module("angelo_agent.animator_sliders")

                # 1. HUD and header strings are localized templates via n_() / iface_().
                self.assertIn("{mode}", sl._HUD_TITLE)
                self.assertIn("{factor", sl._HUD_TITLE)
                self.assertIn("{mode}", sl._HEADER_SCRUB)
                self.assertIn("Shift", sl._HUD_HINT)

                # 2. ui_scale scales mouse drag sensitivity cleanly (2x ui_scale -> half factor delta).
                ctx_1x = types.SimpleNamespace(preferences=types.SimpleNamespace(system=types.SimpleNamespace(ui_scale=1.0)))
                ctx_2x = types.SimpleNamespace(preferences=types.SimpleNamespace(system=types.SimpleNamespace(ui_scale=2.0)))
                f_1x = sl._scrub_factor_from_mouse(100, 0, shift=False, overshoot=False, ui_scale=sl._context_ui_scale(ctx_1x))
                f_2x = sl._scrub_factor_from_mouse(100, 0, shift=False, overshoot=False, ui_scale=sl._context_ui_scale(ctx_2x))
                self.assertAlmostEqual(f_1x, 100.0 / 260.0, places=6)
                self.assertAlmostEqual(f_2x, 0.5 * f_1x, places=6)

                # 3. Modal passes TIMER / WINDOW_DEACTIVATE via input_policy.overlay_passes.
                op = sl.ANGELO_OT_anim_slider_scrub()
                op.mode = "TWEEN"
                op.overshoot = False
                op.include_shape_keys = False
                op._target = object()
                op._entries = [(object(), None, "")]  # 1 curve
                op._snapshots = []
                op._start_x = 0
                op._factor = 0.25
                op._last_changed_curves = 1
                op._last_changed_keys = 5  # 5 modified keys across 1 curve!
                op._hud_handle = None
                wm = types.SimpleNamespace(modal_handler_add=lambda _o: None)
                area = types.SimpleNamespace(type="VIEW_3D", header_text_set=lambda _t: None, tag_redraw=lambda: None)
                ctx = types.SimpleNamespace(
                    window_manager=wm, area=area, scene=types.SimpleNamespace(frame_current=5),
                    view_layer=types.SimpleNamespace(update=lambda: None),
                    preferences=types.SimpleNamespace(system=types.SimpleNamespace(ui_scale=1.0)),
                )
                for ev_type in ("TIMER", "WINDOW_DEACTIVATE"):
                    ev = types.SimpleNamespace(type=ev_type, value="NOTHING", mouse_x=0, shift=False)
                    self.assertEqual(op.modal(ctx, ev), {"PASS_THROUGH"})

                # 4. Commit reports actual modified key count (5 keys), NOT curve count (1)!
                commit_ev = types.SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_x=0, shift=False)
                with mock.patch.object(sl.viewport_hud, "clear_status"), mock.patch.object(sl.viewport_hud, "tag_3d_redraw"):
                    self.assertEqual(op.modal(ctx, commit_ev), {"FINISHED"})
                self.assertEqual(len(op.reports), 1)
                self.assertIn("5 keys", op.reports[0][1])
                self.assertIn("1 curve", op.reports[0][1])

                # 5. invoke() setup failure cleans up _hud_handle (no HUD leak!).
                op_fail = sl.ANGELO_OT_anim_slider_scrub()
                op_fail.mode = "TWEEN"
                op_fail.overshoot = False
                op_fail.include_shape_keys = False
                op_fail.target_name = ""
                fake_env["bpy.types"].SpaceView3D.handlers.clear()
                fake_env["bpy.types"].SpaceView3D.removed.clear()
                ev_inv = types.SimpleNamespace(mouse_x=10)
                with mock.patch.object(sl.agent_tool_scope, "agent_acting", return_value=False), \
                        mock.patch.object(sl, "_resolve_active_target", return_value=object()), \
                        mock.patch.object(sl, "_collect_target_entries", return_value=[(object(), None, "")]), \
                        mock.patch.object(sl, "_snapshot_fcurves", return_value=[]), \
                        mock.patch.object(sl.viewport_hud, "set_status"), \
                        mock.patch.object(sl.viewport_hud, "clear_status"), \
                        mock.patch.object(sl.viewport_hud, "tag_3d_redraw"), \
                        mock.patch.object(op_fail, "_preview", side_effect=RuntimeError("boom")):
                    inv_res = op_fail.invoke(ctx, ev_inv)
                self.assertEqual(inv_res, {"CANCELLED"})
                self.assertIsNone(op_fail._hud_handle)
                self.assertEqual(len(fake_env["bpy.types"].SpaceView3D.handlers), 0)
                self.assertEqual(len(fake_env["bpy.types"].SpaceView3D.removed), 1)
        finally:
            for k in list(sys.modules):
                if k not in before_mods:
                    sys.modules.pop(k, None)
            for k, mod in before_mods.items():
                if sys.modules.get(k) is not mod:
                    sys.modules[k] = mod

    def test_r2_space_switch_boundary_keying_multi_target_and_frame_cap(self):
        from angelo_agent import animator_space_switch as sw
        from angelo_agent.refusal_codes import RefusalError

        # 1. Schema cap rejects > MAX_SPACE_SWITCH_FRAMES (inclusive) and accepts exact 10000-frame span.
        ok_op = validate_operation({
            "kind": "anim_space_switch", "target": "o1",
            "parameters": {"bone_name": "Hand.L", "space_type": "WORLD", "frame_start": 1, "frame_end": 10000},
        })
        self.assertEqual(ok_op["parameters"]["frame_end"], 10000)
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "anim_space_switch", "target": "o1",
                "parameters": {"bone_name": "Hand.L", "space_type": "WORLD", "frame_start": 1, "frame_end": 10001},
            })

        # 2. Per-target constraint names are distinct per target and prefixed with SPACE_CONSTRAINT_PREFIX.
        c_sword = sw.space_constraint_name("OBJECT", target_name="Sword")
        c_shield = sw.space_constraint_name("OBJECT", target_name="Shield")
        c_chest = sw.space_constraint_name("BONE", parent_bone="Chest")
        self.assertEqual(len({c_sword, c_shield, c_chest}), 3)
        for cn in (c_sword, c_shield, c_chest):
            self.assertTrue(cn.startswith(spec.SPACE_CONSTRAINT_PREFIX))

        # 3. Runtime harness: frame-span cap raises RefusalError, boundary transforms keyed at fs-1/fe+1,
        #    and second space switch creates a distinct constraint without overwriting the first!
        fcurves = {}

        def _get_fc(dp, idx=0):
            key = (dp, idx)
            if key not in fcurves:
                fcurves[key] = _FakeFCurve(dp, idx)
            return fcurves[key]

        class _FakeConstraint:
            def __init__(self, ctype, bone_name):
                self.type = ctype
                self.name = ""
                self.influence = 0.0
                self.target = None
                self.subtarget = ""
                self.inverse_matrix = _FakeMat4()
                self._bone_name = bone_name

            def keyframe_insert(self, data_path, frame):
                dp = f'pose.bones["{self._bone_name}"].constraints["{self.name}"].{data_path}'
                _get_fc(dp, 0).keyframe_points.insert(frame, float(self.influence))

        class _FakeConstraints(list):
            def __init__(self, bone_name):
                super().__init__()
                self._bone_name = bone_name

            def get(self, name):
                return next((c for c in self if c.name == name), None)

            def new(self, ctype):
                c = _FakeConstraint(ctype, self._bone_name)
                self.append(c)
                return c

        class _FakePBone:
            def __init__(self, name):
                self.name = name
                self.rotation_mode = "XYZ"
                self._loc = [0.0, 0.0, 0.0]
                self.rotation_euler = [0.0, 0.0, 0.0]
                self.constraints = _FakeConstraints(name)
                self._scene = None

            @property
            def location(self):
                return tuple(self._loc)

            @location.setter
            def location(self, val):
                self._loc = [float(val[0]), float(val[1]), float(val[2])]

            @property
            def matrix_basis(self):
                return _FakeMat4(*self._loc)

            @matrix_basis.setter
            def matrix_basis(self, mat):
                self._loc = list(mat.t)

            @property
            def matrix(self):
                # Evaluate active CHILD_OF translation contribution + local basis.
                res = self.matrix_basis
                for c in self.constraints:
                    if c.type == "CHILD_OF" and c.target is not None and c.influence > 0.5:
                        res = c.target.matrix_world @ res
                return res

            def keyframe_insert(self, data_path, frame):
                dp = f'pose.bones["{self.name}"].{data_path}'
                vals = self._loc if data_path == "location" else self.rotation_euler
                for idx, v in enumerate(vals):
                    _get_fc(dp, idx).keyframe_points.insert(frame, float(v))

            def eval_at(self, frame):
                for idx in range(3):
                    dp = f'pose.bones["{self.name}"].location'
                    if (dp, idx) in fcurves:
                        self._loc[idx] = fcurves[(dp, idx)].evaluate(frame)
                for c in self.constraints:
                    dp = f'pose.bones["{self.name}"].constraints["{c.name}"].influence'
                    if (dp, 0) in fcurves:
                        c.influence = fcurves[(dp, 0)].evaluate(frame)

        pbone = _FakePBone("Hand.L")
        sword = types.SimpleNamespace(name="Sword", matrix_world=_FakeMat4(10.0, 0.0, 0.0))
        shield = types.SimpleNamespace(name="Shield", matrix_world=_FakeMat4(-5.0, 2.0, 0.0))
        # Seed base Hand.L motion: x(f) = f across frames [1, 30].
        for f in (1, 30):
            pbone.location = (float(f), 0.0, 0.0)
            pbone.keyframe_insert("location", f)
            pbone.keyframe_insert("rotation_euler", f)

        class _FakeScene:
            def __init__(self):
                self.frame_current = 1
                self.frame_start = 1
                self.frame_end = 30

            def frame_set(self, f):
                self.frame_current = int(f)
                pbone.eval_at(int(f))

        class _FakeAction:
            layers = ()
            library = None
            override_library = None

            @property
            def fcurves(self):
                return list(fcurves.values())

        scene = _FakeScene()
        vl = types.SimpleNamespace(update=lambda: None)
        arm = types.SimpleNamespace(
            name="HeroRig",
            type="ARMATURE",
            library=None,
            override_library=None,
            matrix_world=_FakeMat4(0.0, 0.0, 0.0),
            pose=types.SimpleNamespace(bones={"Hand.L": pbone}),
            data=types.SimpleNamespace(bones=[], library=None, override_library=None),
            animation_data=types.SimpleNamespace(action=_FakeAction(), action_slot=None),
        )

        # Runtime frame-span cap refuses 110k-frame switch cleanly.
        with self.assertRaises(RefusalError) as ctx_err:
            sw.zero_pop_space_switch(
                scene, arm, "Hand.L", space_type="WORLD", frame_start=1, frame_end=110000, view_layer=vl,
            )
        self.assertEqual(ctx_err.exception.code, "LIMIT_EXCEEDED")

        # First switch: Sword on [10, 14].
        res1 = sw.zero_pop_space_switch(
            scene, arm, "Hand.L", space_type="OBJECT", target_obj=sword,
            frame_start=10, frame_end=14, view_layer=vl,
        )
        self.assertEqual(res1["constraint_name"], c_sword)
        self.assertLess(res1["max_pop_mm"], 0.1)
        loc_x = fcurves[('pose.bones["Hand.L"].location', 0)]
        loc_by_f = {int(round(kp.co.x)): kp for kp in loc_x.keyframe_points}
        # Boundary transforms pinned at fs-1 (9) and fe+1 (15) to pre-switch local values!
        self.assertIn(9, loc_by_f)
        self.assertIn(15, loc_by_f)
        self.assertAlmostEqual(loc_by_f[9].co.y, 9.0, places=4)
        self.assertAlmostEqual(loc_by_f[15].co.y, 15.0, places=4)
        self.assertEqual(loc_by_f[9].interpolation, "CONSTANT")
        self.assertEqual(loc_by_f[14].interpolation, "CONSTANT")

        # Exterior frames 5 and 20 retain exact world position with zero drift.
        for ef in (5, 9, 15, 20):
            scene.frame_set(ef)
            self.assertAlmostEqual(pbone.matrix.translation.x, float(ef), places=4)

        # Second switch: Shield on [20, 24] creates a SECOND distinct constraint & preserves Sword on [10, 14]!
        res2 = sw.zero_pop_space_switch(
            scene, arm, "Hand.L", space_type="OBJECT", target_obj=shield,
            frame_start=20, frame_end=24, view_layer=vl,
        )
        self.assertEqual(res2["constraint_name"], c_shield)
        self.assertIsNotNone(pbone.constraints.get(c_sword))
        self.assertIsNotNone(pbone.constraints.get(c_shield))
        # Verify Sword is still active at frame 12 and Shield is active at frame 22 with exact world positions!
        scene.frame_set(12)
        self.assertAlmostEqual(pbone.constraints.get(c_sword).influence, 1.0)
        self.assertAlmostEqual(pbone.constraints.get(c_shield).influence, 0.0)
        self.assertAlmostEqual(pbone.matrix.translation.x, 12.0, places=4)
        scene.frame_set(22)
        self.assertAlmostEqual(pbone.constraints.get(c_sword).influence, 0.0)
        self.assertAlmostEqual(pbone.constraints.get(c_shield).influence, 1.0)
        self.assertAlmostEqual(pbone.matrix.translation.x, 22.0, places=4)

    def test_r2_live_trail_depsgraph_debounce_and_modal_skip(self):
        fake_env = _make_fake_bpy_env()
        fake_bpy = fake_env["bpy"]
        registered_timers = []
        fake_bpy.app.timers = types.SimpleNamespace(
            register=lambda fn, first_interval=0.0, persistent=False: registered_timers.append((fn, first_interval)),
            is_registered=lambda fn: any(f is fn for f, _ in registered_timers),
            unregister=lambda fn: registered_timers[:] if not registered_timers else None,
        )
        target_obj = _HashableNS(name="HeroRig", data=_HashableNS(name="HeroRigData"), animation_data=None)
        unrelated_obj = _HashableNS(name="Lamp", data=_HashableNS(name="LampData"))
        scene = _HashableNS(name="Scene", objects={"HeroRig": target_obj}, camera=None)
        win = types.SimpleNamespace(
            session_uid=1, modal_operators=[], screen=types.SimpleNamespace(is_animation_playing=False),
        )
        wm = types.SimpleNamespace(windows=[win])
        fake_bpy.data.objects = {"HeroRig": target_obj}
        fake_bpy.data.scenes = {"Scene": scene}
        fake_bpy.context = types.SimpleNamespace(scene=scene, view_layer=object(), window=win, window_manager=wm, screen=win.screen)

        before_mods = dict(sys.modules)
        for k in ("angelo_agent.animator_trails_ghost", "angelo_agent.viewport_hud"):
            sys.modules.pop(k, None)
        now = [100.0]
        try:
            with mock.patch.dict(sys.modules, fake_env):
                import importlib
                tg = importlib.import_module("angelo_agent.animator_trails_ghost")
                saved_overlay = dict(tg._OVERLAY)
                saved_timer = tg._LIVE_TIMER
                try:
                    with mock.patch.object(tg, "bpy", fake_bpy), \
                            mock.patch.object(tg.time, "monotonic", side_effect=lambda: now[0]), \
                            mock.patch.object(tg, "sample_bone_motion_trail", return_value={
                                "trail_lines": [], "trail_colors": [], "trail_beads": [], "trail_knots": [],
                            }) as mock_sample, \
                            mock.patch.object(tg, "install_ghost_overlay"):
                        tg._LIVE_TIMER = tg._flush_live_trail
                        tg._OVERLAY.update({
                            "live_enabled": True, "live_target": "HeroRig", "live_bone": "Hand.L",
                            "live_range": (1, 24), "live_space": "WORLD", "live_scene_name": "Scene",
                            "live_dirty": False, "live_dirty_at": 0.0, "live_busy": False,
                        })

                        # 1. Unrelated depsgraph update does NOT mark dirty or schedule refresh.
                        unrelated_dg = types.SimpleNamespace(updates=[types.SimpleNamespace(id=unrelated_obj)])
                        tg._on_depsgraph_live_trail(scene, unrelated_dg)
                        self.assertFalse(tg._OVERLAY["live_dirty"])
                        self.assertEqual(len(registered_timers), 0)
                        self.assertEqual(mock_sample.call_count, 0)

                        # 2. Rapid burst of 25 depsgraph ticks triggers 0 synchronous frame_set/sample calls & coalesces to 1 timer!
                        hit_dg = types.SimpleNamespace(updates=[types.SimpleNamespace(id=target_obj)])
                        for _ in range(25):
                            tg._on_depsgraph_live_trail(scene, hit_dg)
                            now[0] += 0.01
                        self.assertTrue(tg._OVERLAY["live_dirty"])
                        self.assertEqual(mock_sample.call_count, 0)
                        self.assertEqual(len(registered_timers), 1)

                        # 3. Flush before debounce window elapses returns positive remaining interval & does not sample yet.
                        rem = tg._flush_live_trail()
                        self.assertIsNotNone(rem)
                        self.assertGreater(rem, 0.0)
                        self.assertEqual(mock_sample.call_count, 0)

                        # 4. Flush while modal transform or animation playback is active is deferred (0 sample calls).
                        now[0] += tg.LIVE_TRAIL_DEBOUNCE_SEC + 0.05
                        win.modal_operators = [
                            types.SimpleNamespace(bl_idname="TRANSFORM_OT_translate", bl_options={"REGISTER", "UNDO"}, bl_label="Move"),
                        ]
                        rem_modal = tg._flush_live_trail()
                        self.assertIsNotNone(rem_modal)
                        self.assertEqual(mock_sample.call_count, 0)
                        win.modal_operators = []
                        win.screen.is_animation_playing = True
                        rem_play = tg._flush_live_trail()
                        self.assertIsNotNone(rem_play)
                        self.assertEqual(mock_sample.call_count, 0)

                        # 5. Once idle after quiet window, flush samples ONCE and clears dirty flag.
                        win.screen.is_animation_playing = False
                        done = tg._flush_live_trail()
                        self.assertIsNone(done)
                        self.assertEqual(mock_sample.call_count, 1)
                        self.assertFalse(tg._OVERLAY["live_dirty"])
                finally:
                    tg._OVERLAY.clear()
                    tg._OVERLAY.update(saved_overlay)
                    tg._LIVE_TIMER = saved_timer
        finally:
            for k in list(sys.modules):
                if k not in before_mods:
                    sys.modules.pop(k, None)
            for k, mod in before_mods.items():
                if sys.modules.get(k) is not mod:
                    sys.modules[k] = mod

    def test_r2_staged_ops_require_private_before_mutation(self):
        fake_env = _make_fake_bpy_env()
        before_mods = dict(sys.modules)
        for k in (
            "angelo_agent.action_animator_pack_ops",
            "angelo_agent.animator_staged_ops",
            "angelo_agent.animator_sliders",
            "angelo_agent.animator_pivot_xform",
            "angelo_agent.animator_repath_offset",
            "angelo_agent.animator_path_timing",
            "angelo_agent.animator_selection_sets",
            "angelo_agent.animator_trails_ghost",
            "angelo_agent.viewport_hud",
        ):
            sys.modules.pop(k, None)
        try:
            with mock.patch.dict(sys.modules, fake_env):
                import importlib
                ops_mod = importlib.import_module("angelo_agent.action_animator_pack_ops")
                staged_mod = importlib.import_module("angelo_agent.animator_staged_ops")

                events = []
                arm_data = _HashableNS(name="SharedRigData")
                action = _HashableNS(name="SharedAction")
                arm = _HashableNS(
                    name="HeroRig", type="ARMATURE", data=arm_data,
                    animation_data=types.SimpleNamespace(action=action, action_slot=None),
                )

                class _FakeStageCtx:
                    def __init__(self):
                        self.scene = types.SimpleNamespace(frame_start=1, frame_end=12, frame_current=1)
                        self.view_layer = types.SimpleNamespace(update=lambda: None)
                        self.objects = {"o1": arm}
                        self.originals = {"o1": arm}
                        self.extras = {}
                        self.owned_ids = set()

                    def object(self, _h):
                        return arm

                    def resolve(self, _h):
                        return arm

                    def require_private(self, datablock):
                        events.append(("require_private", datablock))
                        return datablock

                ctx = _FakeStageCtx()

                # 1. anim_rig_picker_build requires private armature data before building picker.
                with mock.patch.object(
                    staged_mod.tg, "build_rig_picker_data",
                    side_effect=lambda *a, **k: (events.append(("mutate", "picker")) or {"button_count": 0, "buttons": []}),
                ):
                    staged_mod.apply_anim_rig_picker_build(
                        ctx, arm, {"target": "o1", "parameters": {"mask_preset": "ALL", "include_deform_only": False}},
                    )
                self.assertEqual(events[:2], [("require_private", arm_data), ("mutate", "picker")])

                # 2. SELECTION_SET_SAVE requires private armature data before mutating arm.data!
                events.clear()
                with mock.patch.object(
                    ops_mod.ssets, "save_selection_set",
                    side_effect=lambda *a, **k: (events.append(("mutate", "selset_save")) or {"set_name": "Arms", "bone_count": 2}),
                ):
                    ops_mod.apply_anim_motion_tools(
                        ctx, arm, {
                            "target": "o1",
                            "parameters": {
                                "operation": "SELECTION_SET_SAVE", "set_name": "Arms",
                                "bone_names": ["Hand.L"], "set_color": "BLUE",
                            },
                        },
                    )
                self.assertEqual(events[:2], [("require_private", arm_data), ("mutate", "selset_save")])

                # 3. anim_sliders requires private action before mutating F-Curves.
                events.clear()
                with mock.patch.object(staged_mod.anim_channels, "guard"), \
                        mock.patch.object(staged_mod.anim_channels, "require_editable_source"), \
                        mock.patch.object(
                            ops_mod.sl, "apply_anim_slider",
                            side_effect=lambda *a, **k: (events.append(("mutate", "slider")) or {"curves_modified": 1, "keys_modified": 2}),
                        ):
                    ops_mod.apply_anim_sliders(ctx, arm, {
                        "target": "o1",
                        "parameters": {
                            "mode": "TWEEN", "factor": 0.25, "include_shape_keys": False,
                            "overshoot": False, "frequency": 0.25, "seed": 0,
                            "max_time_shift": 6.0, "step_frames": 1,
                        },
                    })
                self.assertEqual(
                    events[:3],
                    [("require_private", arm_data), ("require_private", action), ("mutate", "slider")],
                )

                # 4. anim_space_switch requires private armature data AND action before calling zero_pop_space_switch!
                events.clear()
                with mock.patch.object(staged_mod.anim_channels, "guard"), \
                        mock.patch.object(staged_mod.anim_channels, "require_editable_source"), \
                        mock.patch.object(
                            staged_mod.sw, "zero_pop_space_switch",
                            side_effect=lambda *a, **k: (events.append(("mutate", "space_switch")) or {
                                "armature": "HeroRig", "bone_name": "Hand.L", "space_type": "WORLD",
                                "constraint_name": "", "frames_keyed": 12, "max_pop_mm": 0.0, "max_rot_err_deg": 0.0,
                                "created_action": None, "mask": None,
                            }),
                        ):
                    staged_mod.apply_anim_space_switch(
                        ctx, arm, {
                            "target": "o1",
                            "parameters": {
                                "bone_name": "Hand.L", "space_type": "WORLD",
                                "frame_start": 1, "frame_end": 12, "frame_step": 1,
                                "key_location": True, "key_rotation": True, "mask_preset": "ALL",
                            },
                        },
                    )
                self.assertEqual(
                    events[:3],
                    [("require_private", arm_data), ("require_private", action), ("mutate", "space_switch")],
                )
        finally:
            for k in list(sys.modules):
                if k not in before_mods:
                    sys.modules.pop(k, None)
            for k, mod in before_mods.items():
                if sys.modules.get(k) is not mod:
                    sys.modules[k] = mod


class PathTimingAndSpeedGhostHostTests(unittest.TestCase):
    def test_thirty_ease_presets_bounds_monotonic_gravity_and_custom_bezier(self):
        self.assertEqual(len(ptm.EASE_PRESET_IDS), 30)
        self.assertEqual(len(ptm.EASE_PRESET_SPECS), 30)
        self.assertEqual([k for k, _lbl in animator_pack_card.EASE_CARD_CHOICES], list(ptm.EASE_PRESET_IDS))

        for pid in ptm.EASE_PRESET_IDS:
            with self.subTest(preset=pid):
                self.assertAlmostEqual(ptm.eval_ease(pid, 0.0), 0.0, places=6)
                self.assertAlmostEqual(ptm.eval_ease(pid, 1.0), 1.0, places=6)
                for t in (0.1, 0.25, 0.5, 0.75, 0.9):
                    val = ptm.eval_ease(pid, t)
                    self.assertTrue(math.isfinite(val))

        # Gravity Arc must be strictly monotonic, slower near apex, and match its native Bezier to <1e-6.
        samples = [ptm.eval_ease("GRAVITY_ARC", i / 20.0) for i in range(21)]
        for a, b in zip(samples, samples[1:]):
            self.assertGreater(b, a)
        launch_slope = ptm.eval_ease("GRAVITY_ARC", 0.05) / 0.05
        apex_slope = (ptm.eval_ease("GRAVITY_ARC", 0.55) - ptm.eval_ease("GRAVITY_ARC", 0.45)) / 0.10
        self.assertGreater(launch_slope, apex_slope * 4.0)
        g_bez = ptm.EASE_PRESET_SPECS["GRAVITY_ARC"]["bezier"]
        for k in range(101):
            u = k / 100.0
            self.assertAlmostEqual(ptm.eval_ease("GRAVITY_ARC", u), ptm.eval_cubic_bezier_y_at_x(*g_bez, u), places=6)

        # Custom cubic Bezier matches linear identity, supports overshoot, and rejects invalid x outside [0, 1].
        for x in (0.1, 0.3, 0.5, 0.7, 0.9):
            self.assertAlmostEqual(ptm.eval_cubic_bezier_y_at_x(0.0, 0.0, 1.0, 1.0, x), x, places=6)
        self.assertGreater(ptm.eval_ease("LINEAR", 0.7, custom_bezier=(0.34, 1.56, 0.64, 1.0)), 1.0)
        with self.assertRaises(ValueError):
            ptm.validate_custom_bezier((-0.2, 0.0, 0.5, 1.0))
        with self.assertRaises(ValueError):
            ptm.validate_custom_bezier((0.2, 0.0, 1.4, 1.0))

        # Shape-locked overshoot clamping reports warning vs EXTEND_TANGENT actually overshoots along tangent.
        line = [(float(i), 0.0, 0.0) for i in range(11)]
        clamped = ptm.retime_positions_along_path_detailed(line, preset_id="BACK_OUT", overshoot_mode="CLAMP")
        self.assertTrue(clamped["overshoot_clamped"])
        self.assertGreater(clamped["clamped_samples"], 0)
        self.assertLessEqual(max(p[0] for p in clamped["positions"]), 10.0 + 1e-6)
        extended = ptm.retime_positions_along_path_detailed(line, preset_id="BACK_OUT", overshoot_mode="EXTEND_TANGENT")
        self.assertTrue(extended["overshoot_extrapolated"])
        self.assertGreater(max(p[0] for p in extended["positions"]), 10.4)

    def test_even_speed_and_shape_locked_retiming_preserve_3d_arc(self):
        # Unevenly spaced parabolic arc (cubic ease-in along a curved bounce).
        orig = []
        for i in range(25):
            u = (i / 24.0) ** 3
            orig.append((u * 4.0, 0.5 * math.sin(math.pi * u), 2.0 * math.sin(math.pi * u)))
        cv_before = ptm.speed_uniformity_cv(orig)
        self.assertGreater(cv_before, 0.5)

        even = ptm.compute_even_speed_positions(orig)
        cv_after = ptm.speed_uniformity_cv(even)
        self.assertLess(cv_after, 0.02)
        self.assertEqual(even[0], orig[0])
        self.assertEqual(even[-1], orig[-1])

        # Every even-speed point lies directly on the original 3D polyline.
        orig_arcs = tmath.polyline_arc_lengths(orig)
        for pt in even:
            best_d = min(
                tmath._v_len(tmath._v_sub(pt, tmath.sample_polyline_at_distance(orig, orig_arcs, orig_arcs[-1] * (k / 240.0))[0]))
                for k in range(241)
            )
            self.assertLess(best_d, 0.03)

        # Per-segment shape-locked Gravity Arc preserves segment anchor points.
        seg_retimed = ptm.retime_positions_along_path(orig, preset_id="GRAVITY_ARC", segment_indices=[0, 12, 24])
        self.assertEqual(seg_retimed[0], orig[0])
        self.assertEqual(seg_retimed[12], orig[12])
        self.assertEqual(seg_retimed[24], orig[24])

    def test_physical_mps_speeds_labels_and_travel_orientations(self):
        # 0.1 BU/frame at 24 fps -> exact 2.4 m/s (and 0.024 m/s with unit_scale=0.01).
        samples = [(f, (0.1 * (f - 1), 0.0, 0.0)) for f in range(1, 21)]
        info = ptm.compute_frame_speeds_mps(samples, fps=24.0, unit_scale=1.0)
        self.assertAlmostEqual(info["min_mps"], 2.4, places=3)
        self.assertAlmostEqual(info["max_mps"], 2.4, places=3)
        self.assertAlmostEqual(info["avg_mps"], 2.4, places=3)
        info_cm = ptm.compute_frame_speeds_mps(samples, fps=24.0, unit_scale=0.01)
        self.assertAlmostEqual(info_cm["avg_mps"], 0.024, places=5)
        # Reversal 0 -> 1 -> 0 must report true traveled average 24 m/s (not distorted by central-diff 0 at apex).
        rev_info = ptm.compute_frame_speeds_mps([(1, (0, 0, 0)), (2, (1, 0, 0)), (3, (0, 0, 0))], fps=24.0)
        self.assertAlmostEqual(rev_info["avg_mps"], 24.0, places=3)

        idxs = ptm.select_speed_label_indices(samples, info["speeds_mps"], knot_frames=[1, 10, 20], max_labels=6)
        self.assertLessEqual(len(idxs), 6)
        self.assertIn(0, idxs)
        self.assertIn(19, idxs)
        self.assertIn(9, idxs)

        def _check_so3(m):
            cols = [(m[0][c], m[1][c], m[2][c]) for c in range(3)]
            for c in cols:
                self.assertAlmostEqual(tmath._v_len(c), 1.0, places=5)
            self.assertAlmostEqual(tmath._v_dot(cols[0], cols[1]), 0.0, places=5)
            self.assertAlmostEqual(tmath._v_dot(cols[1], cols[2]), 0.0, places=5)
            self.assertAlmostEqual(tmath._v_dot(cols[0], cols[2]), 0.0, places=5)
            det = tmath._v_dot(cols[0], tmath._v_cross(cols[1], cols[2]))
            self.assertAlmostEqual(det, 1.0, places=5)

        # Curved 3D trajectory with stationary pause in middle (frames 6..8).
        path = [
            (0.0, 0.0, 0.0), (0.0, 0.5, 0.1), (0.0, 1.0, 0.2), (0.3, 1.4, 0.3), (0.8, 1.6, 0.3),
            (1.2, 1.6, 0.3), (1.2, 1.6, 0.3), (1.2, 1.6, 0.3),  # stationary pause
            (1.7, 1.6, 0.2), (2.2, 1.6, 0.0),
        ]
        mats_yaw = ptm.compute_travel_orientations(path, forward_axis="+Y", up_axis="+Z", full_3d=False, smoothing=0)
        mats_3d = ptm.compute_travel_orientations(path, forward_axis="+Y", up_axis="+Z", full_3d=True, bank_strength=0.4, smoothing=0)
        self.assertEqual(len(mats_yaw), len(path))
        self.assertEqual(len(mats_3d), len(path))
        self.assertAlmostEqual(mats_yaw[0][1][1], 1.0, places=4)
        self.assertAlmostEqual(mats_yaw[-1][0][1], 1.0, places=4)
        for m in mats_yaw + mats_3d:
            _check_so3(m)
        self.assertGreater(mats_3d[0][2][1], 0.15)

        # U-turn / reversal MUST keep world up (+Z) upright (never flip upside down!).
        uturn = [(0.0, float(i), 0.0) for i in range(6)] + [(0.0, float(5 - i), 0.0) for i in range(1, 6)]
        mats_u = ptm.compute_travel_orientations(uturn, forward_axis="+Y", up_axis="+Z", full_3d=False, smoothing=0)
        for m in mats_u:
            _check_so3(m)
            # Column 2 is mapped local +Z -> must stay +Z (+1.0), never -1.0!
            self.assertGreater(m[2][2], 0.99)

        # Y-up local asset (forward=-Z, up=+Y) traveling along world +X keeps local +Y upright (+Z world)!
        x_run = [(float(i), 0.0, 0.0) for i in range(5)]
        mats_yup = ptm.compute_travel_orientations(x_run, forward_axis="-Z", up_axis="+Y", full_3d=False, smoothing=0)
        for m in mats_yup:
            _check_so3(m)
            # Local +Y (col 1) -> world +Z (0, 0, 1); local -Z (-col 2) -> world +X (1, 0, 0)
            self.assertAlmostEqual(m[2][1], 1.0, places=5)
            self.assertAlmostEqual(-m[0][2], 1.0, places=5)

        # ALL 24 valid orthogonal (forward, up) pairs x 6 world travel directions (144 combos) -> valid SO(3)!
        axes = ("+X", "-X", "+Y", "-Y", "+Z", "-Z")
        dirs = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
        for fa in axes:
            for ua in axes:
                if fa[1] == ua[1]:
                    with self.assertRaises(ValueError):
                        ptm.compute_travel_orientations(x_run, forward_axis=fa, up_axis=ua)
                    continue
                for d in dirs:
                    seg = [(0.0, 0.0, 0.0), d, (d[0] * 2.0, d[1] * 2.0, d[2] * 2.0)]
                    ms = ptm.compute_travel_orientations(seg, forward_axis=fa, up_axis=ua, full_3d=True, smoothing=0)
                    _check_so3(ms[1])

        # Left-turn banking must lean INWARD (toward -right / center of circle) and be FPS-independent!
        def _quarter_circle(n_pts):
            return [(math.cos(0.5 * math.pi * i / (n_pts - 1)), math.sin(0.5 * math.pi * i / (n_pts - 1)), 0.0) for i in range(n_pts)]

        b24 = ptm.compute_travel_orientations_detailed(_quarter_circle(25), bank_strength=1.0, fps=24.0, smoothing=0)
        b60 = ptm.compute_travel_orientations_detailed(_quarter_circle(61), bank_strength=1.0, fps=60.0, smoothing=0)
        self.assertAlmostEqual(b24["max_bank_deg"], b60["max_bank_deg"], delta=2.0)
        # At midpoint of CCW circle (radius=1, center=(0,0,0), pos=(0.707, 0.707, 0)), inward vector is (-0.707, -0.707, 0).
        mid_m = b24["mats"][12]
        mid_up = (mid_m[0][2], mid_m[1][2], mid_m[2][2])
        inward = (-math.sqrt(0.5), -math.sqrt(0.5), 0.0)
        self.assertGreater(tmath._v_dot(mid_up, inward), 0.15)

        # Stationary trajectory refused unless allow_stationary=True.
        with self.assertRaises(ValueError):
            ptm.compute_travel_orientations([(1.0, 2.0, 3.0)] * 5)

        # Tiny scale (1e-5) inverts accurately; zero-scale singular raises ValueError.
        tiny_m = ((1e-5, 0.0, 0.0), (0.0, 1e-5, 0.0), (0.0, 0.0, 1e-5))
        tiny_inv = ptm.world_delta_to_local_3d((1e-5, -2e-5, 3e-5), tiny_m)
        self.assertAlmostEqual(tiny_inv[0], 1.0, places=5)
        self.assertAlmostEqual(tiny_inv[1], -2.0, places=5)
        with self.assertRaises(ValueError):
            ptm.world_delta_to_local_3d((1.0, 0.0, 0.0), ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)))

        # 3D Bezier handle projection & inverse delta round-trip under rotated+scaled basis.
        ang = math.radians(37.0)
        basis = (
            (2.0 * math.cos(ang), -2.0 * math.sin(ang), 0.0),
            (2.0 * math.sin(ang), 2.0 * math.cos(ang), 0.0),
            (0.0, 0.0, 1.5),
        )
        hw0 = ptm.project_bezier_handle_world((1.0, 2.0, 3.0), (1.5, 2.25, 3.4), basis, (10.0, 20.0, 30.0))
        dw = (0.35, -0.20, 0.45)
        dloc = ptm.world_delta_to_local_3d(dw, basis)
        hw1 = ptm.project_bezier_handle_world(
            (1.0, 2.0, 3.0), (1.5 + dloc[0], 2.25 + dloc[1], 3.4 + dloc[2]), basis, (10.0, 20.0, 30.0),
        )
        for a, b, d in zip(hw0, hw1, dw):
            self.assertAlmostEqual(b - a, d, places=6)

    def test_schemas_and_card_ui_for_path_timing_and_speed_ghosts(self):
        op_ease = validate_operation({
            "kind": "anim_motion_tools",
            "target": "o1",
            "parameters": {
                "operation": "APPLY_EASE_PRESET",
                "ease_preset": "GRAVITY_ARC",
                "preserve_path_shape": True,
                "per_segment": True,
                "frame_start": 1,
                "frame_end": 24,
            },
        })
        self.assertEqual(op_ease["parameters"]["ease_preset"], "GRAVITY_ARC")
        self.assertTrue(op_ease["parameters"]["preserve_path_shape"])

        op_even = validate_operation({
            "kind": "anim_motion_tools",
            "target": "o1",
            "parameters": {"operation": "EVEN_SPEED", "frame_start": 1, "frame_end": 30},
        })
        self.assertEqual(op_even["parameters"]["operation"], "EVEN_SPEED")

        op_face = validate_operation({
            "kind": "anim_motion_tools",
            "target": "o1",
            "parameters": {
                "operation": "FACE_TRAVEL", "forward_axis": "+Y", "up_axis": "+Z",
                "full_3d": True, "bank_strength": 0.3, "smoothing": 2,
            },
        })
        self.assertTrue(op_face["parameters"]["full_3d"])

        op_rst = validate_operation({
            "kind": "anim_motion_tools",
            "target": "o1",
            "parameters": {"operation": "FACE_TRAVEL_RESTORE"},
        })
        self.assertEqual(op_rst["parameters"]["operation"], "FACE_TRAVEL_RESTORE")

        op_ghost = validate_operation({
            "kind": "anim_rig_picker_build",
            "target": "o1",
            "parameters": {
                "ghost_frames": [1, 2, 3, 4, 5],
                "ghost_mode": "FACES",
                "color_by_speed": True,
                "install_overlay": True,
            },
        })
        self.assertEqual(op_ghost["parameters"]["ghost_mode"], "FACES")
        self.assertTrue(op_ghost["parameters"]["color_by_speed"])

        # New agent parity ops + strict canonical rejections + estimated_work + catalog compact discovery!
        from angelo_agent import action_catalog, agent_catalog_ux
        for op_payload in (
            {"kind": "anim_motion_tools", "target": "o1", "parameters": {"operation": "PATH_INSPECT", "frame_start": 1, "frame_end": 24}},
            {"kind": "anim_motion_tools", "target": "o1", "parameters": {"operation": "KNOT_NUDGE", "frame": 12, "delta_location": [0.1, 0.0, 0.2]}},
            {"kind": "anim_motion_tools", "target": "o1", "parameters": {"operation": "HANDLE_NUDGE", "frame": 12, "handle_side": "RIGHT", "delta_location": [0.0, 0.0, 0.3], "aligned": True}},
            {"kind": "anim_motion_tools", "target": "o1", "parameters": {"operation": "SPEED_GHOSTS", "ghost_mode": "BOTH", "ghost_step": 4, "ghost_use_range": True}},
        ):
            vop = validate_operation(op_payload)
            est = action_catalog.estimated_work(vop, {"vertices": 100, "edges": 200, "faces": 100})
            self.assertEqual(est["vertices"], 100)
        # Non-armature animation ops must NOT claim "armature" data-swap resource!
        self.assertNotIn("armature", action_catalog.resource_dependencies(op_even)["mutates"])
        self.assertNotIn("armature", action_catalog.resource_dependencies(op_face)["mutates"])

        for bad_params in (
            {"operation": "APPLY_EASE_PRESET", "custom_bezier": [-0.5, 0.0, 0.5, 1.0]},
            {"operation": "FACE_TRAVEL", "forward_axis": "-Z", "up_axis": "+Z"},
            {"operation": "EVEN_SPEED", "frame_start": 10, "frame_end": 10},
            {"operation": "KNOT_NUDGE", "frame": 5},
        ):
            with self.assertRaises(ValueError):
                validate_operation({"kind": "anim_motion_tools", "target": "o1", "parameters": bad_params})

        for q, expected_op in (("even speed", "EVEN_SPEED"), ("face travel", "FACE_TRAVEL"), ("speed ghosts", "SPEED_GHOSTS"), ("path inspect", "PATH_INSPECT")):
            hits = agent_catalog_ux.search_action_catalog(q, limit=4, compact=True)["matches"]
            mt = next((m for m in hits if m["kind"] == "anim_motion_tools"), None)
            self.assertIsNotNone(mt, f"Query {q!r} missed anim_motion_tools")
            self.assertIn(expected_op, mt.get("operations", ()), f"Compact ops for {q!r} hid {expected_op}")

        # AnimatorPackCard exercises all 3 Trail/Ghosts/Timing tabs cleanly in LTR & RTL within 800px height!
        applied = []

        class _FakeSource:
            def snapshot(self):
                return animator_pack_card.Snapshot(
                    armature_name="HeroRig", active_bone="Foot.L", mesh_name="HeroMesh",
                    active_object_name="HeroRig", action_range_text="f1–48",
                    overlay_active=True, has_face_travel_backup=True, live_trail=True, speed_labels_on=True,
                )

            def apply(self, action, value, opts, _host):
                applied.append((action, value, dict(opts)))
                return True, animator_pack_card.SUCCESS_KIND, "OK", ""

        card = animator_pack_card.AnimatorPackCard(_FakeSource())
        host = FakeHost()
        card.act("toggle_trail", None, host)
        card.act("trail_tab", "GHOSTS", host)
        card.act("ghost_mode", "FACES", host)
        card.act("ghost_step", "1", host)
        card.act("toggle_ghost_range", None, host)
        card.act("toggle_ghost_speed_color", None, host)
        card.act("capture_ghosts", None, host)
        card.act("trail_tab", "TIMING", host)
        card.act("ease_preset", "GRAVITY_ARC", host)
        card.act("toggle_ease_lock_shape", None, host)
        card.act("face_forward_axis", "-Y", host)
        card.act("face_bank_strength", "0.35", host)
        card.act("toggle_face_full_3d", None, host)
        card.act("apply_ease_preset", None, host)
        card.act("apply_even_speed", None, host)
        card.act("apply_face_travel", None, host)
        card.act("restore_face_travel", None, host)
        card.act("toggle_speed_labels", None, host)
        actions_seen = [a for a, _v, _o in applied]
        for expected in (
            "capture_ghosts", "apply_ease_preset", "apply_even_speed",
            "apply_face_travel", "restore_face_travel", "toggle_speed_labels",
        ):
            self.assertIn(expected, actions_seen)
        ease_opts = next(o for a, _v, o in applied if a == "apply_ease_preset")
        self.assertEqual(ease_opts["ease_preset"], "GRAVITY_ARC")
        self.assertTrue(ease_opts["ease_lock_shape"])
        self.assertFalse(ease_opts["ease_per_segment"])
        ft_opts = next(o for a, _v, o in applied if a == "apply_face_travel")
        self.assertEqual(ft_opts["face_forward_axis"], "-Y")
        self.assertTrue(ft_opts["face_full_3d"])
        self.assertAlmostEqual(ft_opts["face_bank_strength"], 0.35, places=3)

        for tab in ("TRAIL", "GHOSTS", "TIMING"):
            card.act("trail_tab", tab, host)
            for rtl in (False, True):
                with self.subTest(tab=tab, rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                    plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                    self.assertGreater(plan.card[2], 200)
                    self.assertLessEqual(plan.card[3], 800)


if __name__ == "__main__":
    unittest.main()
