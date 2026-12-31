# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.1.0 Entry #10: Weighted Cinematic Camera Studio (Full 3-Track Scope)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import math
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDONS_CORE = ROOT / "scripts" / "addons_core"
if str(ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(ADDONS_CORE))

import numpy as np  # noqa: E402

from angelo_agent import (  # noqa: E402
    action_v400_registry,
    action_v410_registry,
    agent_catalog_data_v410,
    agent_discovery_guides,
    feature_guide_v410,
    light_mixer_card,
)
from angelo_agent.studios import manifest as studio_manifest  # noqa: E402
from angelo_agent.studios.cine_camera import (  # noqa: E402
    critic as cc_critic,
    solver as cc_solver,
    spec as cc_spec,
)


class TestCineCameraV410(unittest.TestCase):
    def test_license_provenance_and_non_trademark_lens_hygiene(self):
        cc_dir = ADDONS_CORE / "angelo_agent/studios/cine_camera"
        for py_name in ("__init__.py", "spec.py", "solver.py", "critic.py", "proxies.py", "ops.py", "card_section.py"):
            txt = (cc_dir / py_name).read_text(encoding="utf-8")
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", txt, py_name)

        # MIT attribution file exists and documents zero CC BY 4.0 datasets bundled
        lic = (ADDONS_CORE / "angelo_agent/assets/bloodgrip_LICENSE.txt").read_text(encoding="utf-8")
        self.assertIn("MIT License", lic)
        self.assertIn("Pablo Thiermann", lic)
        self.assertIn("does NOT bundle", lic)

        # Lens kits follow Angelo look_spec.py non-trademark naming rule (whole-word check)
        spec_txt = (cc_dir / "spec.py").read_text(encoding="utf-8")
        for brand in ("Cooke", "Zeiss", "Canon", "ARRI", "Angenieux"):
            self.assertIsNone(re.search(rf"\b{brand}\b", spec_txt), f"Trademarked lens brand {brand!r} must not appear in spec.py")

        cat = cc_spec.list_catalog_payload()
        self.assertEqual(len(cat["supports"]), 18)
        self.assertEqual(len(cat["lens_kits"]), 7)
        self.assertEqual(len(cat["presets"]), 10)
        self.assertEqual(len(cat["framing_sizes"]), 8)

    def test_course_c2_decoupling_holds_reversal_stops_and_spherical_arm(self):
        # 1. Reversal auto-stop (180 deg back-and-forth) must stop cleanly at t=2.0 instead of looping past x=4
        marks_rev = [
            {"t": 0.0, "position": [0.0, 0.0, 1.6]},
            {"t": 2.0, "position": [4.0, 0.0, 1.6]},
            {"t": 4.0, "position": [0.0, 0.0, 1.6]},
        ]
        t = np.linspace(0.0, 4.0, 481)
        pos, _holds = cc_solver.solve_course(marks_rev, t)
        self.assertLessEqual(float(pos[:, 0].max()), 4.0001)
        vel_x = np.gradient(pos[:, 0], t[1] - t[0])
        self.assertLess(abs(float(vel_x[0])), 0.05)
        self.assertLess(abs(float(vel_x[240])), 0.05)  # full stop at reversal vertex
        self.assertLess(abs(float(vel_x[-1])), 0.05)

        # 2. Explicit hold_s stays completely stationary across [1.5, 2.5]
        marks_hold = [
            {"t": 0.0, "position": [0.0, -5.0, 1.6]},
            {"t": 1.5, "position": [2.0, -5.0, 1.6], "hold_s": 1.0},
            {"t": 4.0, "position": [5.0, -5.0, 1.6]},
        ]
        pos_h, holds = cc_solver.solve_course(marks_hold, t)
        self.assertEqual(len(holds), 1)
        m_hold = (t >= 1.51) & (t <= 2.49)
        self.assertLess(float(np.max(np.linalg.norm(pos_h[m_hold] - pos_h[m_hold][0], axis=-1))), 1e-6)

        # 3. Spherical arm orbit maintains constant 4.0 m radius around pivot
        pivot = [0.0, 0.0, 1.0]
        marks_arm = [
            {"t": 0.0, "position": [0.0, -4.0, 1.0]},
            {"t": 2.0, "position": [4.0, 0.0, 1.0]},
            {"t": 4.0, "position": [0.0, 4.0, 1.0]},
        ]
        pos_arm, _ = cc_solver.solve_course(marks_arm, t, arm_pivot=pivot)
        radii = np.linalg.norm(pos_arm - np.asarray(pivot)[None, :], axis=-1)
        self.assertAlmostEqual(float(radii.min()), 4.0, delta=0.01)
        self.assertAlmostEqual(float(radii.max()), 4.0, delta=0.01)

    def test_whip_overshoot_diopter_focus_log_zoom_and_trail_vs_follow(self):
        t = np.linspace(0.0, 4.0, 481)
        eye = np.repeat(np.array([[0.0, -5.0, 1.6]]), len(t), axis=0)
        marks = [
            {"t": 0.0, "position": [0.0, -5.0, 1.6], "look_at": [-3.0, 0.0, 1.6]},
            {"t": 4.0, "position": [0.0, -5.0, 1.6], "look_at": [-3.0, 0.0, 1.6]},
        ]
        whips = [{"at_s": 1.0, "duration_s": 0.35, "look_at": [3.0, 0.0, 1.6], "kind": "WHIP", "overshoot_deg": 1.2, "settle_s": 0.6}]
        yaw, _pitch, _dist, events = cc_solver.solve_aim_and_whips(eye, marks, whips, t)
        self.assertEqual(len(events), 1)
        y_start = float(yaw[0])
        y_end = float(yaw[-1])
        # Turning right decreases yaw (atan2(y,x) goes from >pi/2 toward <pi/2); verify overshoot beyond y_end!
        turn_sign = 1.0 if (y_end > y_start) else -1.0
        peak_progress = float(np.max((yaw - y_start) * turn_sign))
        final_progress = abs(y_end - y_start)
        self.assertGreater(peak_progress, final_progress + math.radians(0.25), "Whip pan must overshoot then settle")

        # Diopter focus pull: exact midpoint between 2.0 m and 10.0 m is harmonic mean 2*2*10/(2+10) = 3.333 m!
        aim_d = np.full(len(t), 2.0)
        pulls = [{"at_s": 1.0, "duration_s": 2.0, "focus_m": 10.0}]
        fd = cc_solver.solve_focus_diopter(aim_d, [], pulls, t)
        mid_d = float(fd[np.argmin(np.abs(t - 2.0))])
        self.assertAlmostEqual(mid_d, 10.0 / 3.0, delta=0.08)

        # Log-focal zoom: exact midpoint between 25 mm and 100 mm is geometric mean sqrt(25*100) = 50 mm!
        zooms = [{"at_s": 1.0, "duration_s": 2.0, "focal_mm": 100.0}]
        fz = cc_solver.solve_zoom_log([], zooms, t, base_focal_mm=25.0)
        mid_f = float(fz[np.argmin(np.abs(t - 2.0))])
        self.assertAlmostEqual(mid_f, 50.0, delta=0.8)

        # TRAIL vs FOLLOW on a 90-degree turn: TRAIL lags heading and swings wider than FOLLOW
        tgt = np.zeros((len(t), 3), dtype=np.float64)
        for i, tv in enumerate(t):
            if tv < 2.0:
                tgt[i] = [0.0, tv * 2.5, 1.0]
            else:
                tgt[i] = [(tv - 2.0) * 2.5, 5.0, 1.0]
        p_fol = cc_solver.solve_follow_or_trail(tgt, t, mode="FOLLOW", offset=(0.0, -4.0, 1.2))
        p_trl = cc_solver.solve_follow_or_trail(tgt, t, mode="TRAIL", offset=(0.0, -4.0, 1.2))
        diff_turn = float(np.max(np.linalg.norm(p_fol - p_trl, axis=-1)))
        self.assertGreater(diff_turn, 1.5, "TRAIL must swing differently from FOLLOW on 90-deg corner")

    def test_all_15_supports_determinism_fpv_banking_and_handoff_passes(self):
        # Every single support compiles deterministically and distinguishes physical dynamics
        base_marks = [
            {"t": 0.0, "position": [0.0, -6.0, 1.6], "look_at": [0.0, 0.0, 1.2]},
            {"t": 2.0, "position": [3.0, -2.0, 1.6], "look_at": [0.0, 2.0, 1.2]},
            {"t": 4.0, "position": [0.0, 3.0, 1.6], "look_at": [0.0, 6.0, 1.2]},
        ]
        deltas = {}
        for sup in cc_spec.CAMERA_SUPPORTS:
            c1 = cc_solver.compile_weighted_shot({"support": sup, "marks": base_marks, "seed": 123}, fps=24.0)
            c2 = cc_solver.compile_weighted_shot({"support": sup, "marks": base_marks, "seed": 123}, fps=24.0)
            np.testing.assert_allclose(c1["frames"]["positions"], c2["frames"]["positions"], atol=1e-12)
            np.testing.assert_allclose(c1["frames"]["eulers_xyz"], c2["frames"]["eulers_xyz"], atol=1e-12)
            delta_m = float(np.max(np.linalg.norm(c1["trace"]["positions"] - c1["plan_trace"]["positions"], axis=-1)))
            deltas[sup] = delta_m

        # VIRTUAL and LOCK stay exact on plan; SHOULDER has gait footsteps & larger bob than STABILIZER
        self.assertLess(deltas["VIRTUAL"], 1e-9)
        self.assertLess(deltas["LOCK"], 1e-9)
        self.assertGreater(deltas["SHOULDER"], deltas["STABILIZER"])

        sh_comp = cc_solver.compile_weighted_shot({"support": "SHOULDER", "marks": base_marks, "seed": 7})
        self.assertGreaterEqual(len(sh_comp["footsteps"]), 3)

        # FPV banks measurably into lateral turns (nonzero roll!) while VIRTUAL has zero roll
        fpv_comp = cc_solver.compile_weighted_shot({"support": "FPV", "marks": base_marks, "seed": 7})
        virt_comp = cc_solver.compile_weighted_shot({"support": "VIRTUAL", "marks": base_marks, "seed": 7})
        self.assertGreater(float(np.max(np.abs(fpv_comp["trace"]["roll_rad"]))), math.radians(2.0))
        self.assertLess(float(np.max(np.abs(virt_comp["trace"]["roll_rad"]))), 1e-6)

        # Mid-shot multi-rig handoff (Shoulder -> Vehicle -> Crane -> FPV -> Steadicam) stays smooth & gimbal-safe
        handoff = cc_solver.compile_weighted_shot({
            "support": "SHOULDER",
            "duration_s": 10.0,
            "marks": [
                {"t": 0.0, "position": [0.0, -8.0, 1.6], "look_at": [0.0, 0.0, 1.2]},
                {"t": 5.0, "position": [2.0, 0.0, 2.5], "look_at": [1.0, 6.0, 1.4]},
                {"t": 10.0, "position": [0.0, 10.0, 1.6], "look_at": [0.0, 15.0, 1.2]},
            ],
            "passes": [
                {"at_s": 2.5, "support": "VEHICLE", "over_s": 0.5},
                {"at_s": 5.0, "support": "CRANE", "over_s": 0.6},
                {"at_s": 7.5, "support": "FPV", "over_s": 0.5},
                {"at_s": 8.8, "support": "STABILIZER", "over_s": 0.5},
            ],
            "lens_kit": "ANAMORPHIC_2X",
        })
        self.assertEqual(len(handoff["legs"]), 5)
        max_eul_step = float(np.max(np.abs(np.diff(handoff["frames"]["eulers_xyz"], axis=0))))
        self.assertLess(max_eul_step, 0.5, "No 180-deg gimbal flip across mid-shot support handoffs")

    def test_96hz_critic_collision_framing_coc_and_verified_bisection_autofix(self):
        # 1. Rushed DOLLY move (12 m in 0.8 s -> >15 m/s) triggers FAULTs and AUTO_FIX verifies clean fix!
        rushed = {
            "support": "DOLLY",
            "marks": [
                {"t": 0.0, "position": [0.0, -12.0, 1.6], "look_at": [0.0, 0.0, 1.5]},
                {"t": 0.8, "position": [0.0, 0.0, 1.6], "look_at": [0.0, 2.0, 1.5]},
            ],
            "operator": {"shake": 0.5, "seed": 11},
        }
        fix_res = cc_critic.auto_fix_shot(rushed, fps=24.0, max_rounds=8)
        self.assertGreater(fix_res["before"]["fault_count"], 0)
        self.assertTrue(fix_res["fixed"])
        self.assertTrue(fix_res["verified"])
        self.assertEqual(fix_res["after"]["fault_count"], 0)
        self.assertGreater(fix_res["scale_applied"], 2.0)
        self.assertGreater(fix_res["trials"], 1)

        # 2. Collision, framing (frame.leaves), CoC (frame.soft), and lens kit mismatch detections
        clean_shot = cc_solver.compile_weighted_shot({
            "support": "VIRTUAL",
            "marks": [
                {"t": 0.0, "position": [0.0, -5.0, 1.6], "look_at": [0.0, 0.0, 1.6], "focus_m": 1.2},
                {"t": 3.0, "position": [0.0, -3.0, 1.6], "look_at": [0.0, 0.0, 1.6], "focus_m": 1.2},
            ],
            "lens_kit": "CLASSIC_S35",
            "focal_mm": 50.0,
            "snap_focal": False,
        })

        # Obstacle wall right at y = -4.0
        def _wall_coll(p0, p1, radius_m):
            if (p0[1] <= -4.0 + radius_m and p1[1] >= -4.0 - radius_m) or abs(p0[1] + 4.0) < radius_m:
                return {"hit_object": "GlassWall", "distance_m": 0.0, "point": [0.0, -4.0, 1.6]}
            return None

        audit = cc_critic.audit_camera_trace(
            clean_shot["trace"],
            support="VIRTUAL",
            lens_kit="CLASSIC_S35",
            fstop=1.2,  # Violates T2.0 floor -> lens.stop AND shallow DOF -> frame.soft on center subject
            gate_width_mm=24.89,
            keep_trajectories={
                "Hero": np.array([0.0, 0.0, 1.6]),          # 5 m -> 3 m away while focused at 1.2 m -> frame.soft!
                "OffscreenProp": np.array([25.0, 0.0, 1.6]),  # Way outside frustum -> frame.leaves!
            },
            collision_fn=_wall_coll,
            clearance_radius_m=0.22,
        )
        fault_codes = {f["code"] for f in audit["faults"]}
        look_codes = {lk["code"] for lk in audit["looks"]}
        self.assertIn("set.touch", fault_codes)
        self.assertIn("frame.leaves", look_codes)
        self.assertIn("frame.soft", look_codes)
        self.assertIn("lens.stop", look_codes)
        self.assertGreaterEqual(audit["summary"]["audit_hz"], 96.0)

    def test_v410_registry_discovery_and_light_mixer_card_wiring(self):
        # Verify new 3 supports (LOW_STABILIZER, TRINITY, ARM_CAR), kerb smoothing, shot framing, pan stutter & cut continuity!
        for extra in ("LOW_STABILIZER", "TRINITY", "ARM_CAR"):
            self.assertIn(extra, cc_spec.CAMERA_SUPPORTS)
            comp = cc_solver.compile_weighted_shot({
                "support": extra,
                "marks": [
                    {"t": 0.0, "position": [0.0, -4.0, 0.9], "look_at": [0.0, 0.0, 1.0]},
                    {"t": 1.0, "position": [0.0, -2.5, 0.9], "look_at": [0.0, 0.0, 1.0]},
                    {"t": 1.15, "position": [0.0, -2.2, 1.15], "look_at": [0.0, 0.0, 1.2]},  # sudden 25 cm kerb step!
                    {"t": 2.5, "position": [0.0, 0.0, 1.15], "look_at": [0.0, 2.0, 1.2]},
                ],
                "operator": {"shake": 0.0},
            })
            self.assertEqual(comp["support"], extra)

        # Kerb lift smoothing: TRINITY smooths a sharp 25 cm kerb impulse much more gently than VIRTUAL
        kerb_marks = [
            {"t": 0.0, "position": [0.0, -4.0, 0.9], "look_at": [0.0, 0.0, 1.0]},
            {"t": 1.0, "position": [0.0, -2.5, 0.9], "look_at": [0.0, 0.0, 1.0]},
            {"t": 1.12, "position": [0.0, -2.3, 1.15], "look_at": [0.0, 0.0, 1.2]},
            {"t": 2.4, "position": [0.0, 0.0, 1.15], "look_at": [0.0, 2.0, 1.2]},
        ]
        c_trin = cc_solver.compile_weighted_shot({"support": "TRINITY", "marks": kerb_marks, "operator": {"shake": 0.0}})
        c_virt = cc_solver.compile_weighted_shot({"support": "VIRTUAL", "marks": kerb_marks, "operator": {"shake": 0.0}})
        dt_k = float(c_trin["trace"]["t"][1] - c_trin["trace"]["t"][0])
        az_trin = float(np.max(np.abs(np.gradient(np.gradient(c_trin["plan_trace"]["positions"][:, 2], dt_k), dt_k))))
        az_virt = float(np.max(np.abs(np.gradient(np.gradient(c_virt["plan_trace"]["positions"][:, 2], dt_k), dt_k))))
        self.assertLess(az_trin, az_virt * 0.5, "TRINITY kerb smoothing must soften sharp vertical step impulses")

        # Declarative shot-size framing distances scale monotonically ECU < CU < MEDIUM < FULL < WIDE
        dists = [
            cc_solver.compute_framing_camera_pose((0.0, 0.0, 0.0), framing=sz, focal_mm=50.0, gate_width_mm=36.0)["focus_m"]
            for sz in ("EXTREME_CLOSE_UP", "CLOSE_UP", "MEDIUM", "FULL", "WIDE")
        ]
        self.assertTrue(all(a < b for a, b in zip(dists, dists[1:])), f"Framing distances not monotonic: {dists}")

        # Pan stutter check on a sustained 20 deg/s pan with 50 mm FF lens (HFOV ~39.6 deg -> crosses in ~2 s < 7 s!)
        pan_shot = cc_solver.compile_weighted_shot({
            "support": "VIRTUAL",
            "marks": [
                {"t": 0.0, "position": [0.0, -5.0, 1.6], "look_at": [-2.5, 0.0, 1.6]},
                {"t": 2.0, "position": [0.0, -5.0, 1.6], "look_at": [2.5, 0.0, 1.6]},
            ],
            "focal_mm": 50.0,
        })
        pan_aud = cc_critic.audit_camera_trace(pan_shot["trace"], support="VIRTUAL", gate_width_mm=36.0)
        self.assertIn("pan.stutter", {lk["code"] for lk in pan_aud["looks"]})

        # Multi-shot continuity critic: detects 180-deg cut.line, 30-deg cut.jump, cut.direction & cut.eyeline
        e_a = cc_solver.yaw_pitch_roll_to_euler_xyz([math.pi * 0.5], [0.0], [0.0])[0].tolist()
        e_b_cross = cc_solver.yaw_pitch_roll_to_euler_xyz([-math.pi * 0.5], [0.0], [0.0])[0].tolist()
        e_b_jump = cc_solver.yaw_pitch_roll_to_euler_xyz([math.pi * 0.5 + math.radians(12.0)], [0.0], [0.0])[0].tolist()
        cont_cross = cc_critic.audit_cut_continuity([
            {"shot_id": "S1", "camera": "CamA", "start_pos": [0, -4, 1.6], "end_pos": [0, -4, 1.6],
             "start_euler_xyz": e_a, "end_euler_xyz": e_a, "start_focal_mm": 50, "end_focal_mm": 50,
             "subject_end_pos": [0, 0, 1.6], "subject_end_vel": [2.0, 0.0, 0.0], "subject_axis_xy": [1.0, 0.0]},
            {"shot_id": "S2", "camera": "CamB", "start_pos": [0, 4, 1.6], "end_pos": [0, 4, 1.6],
             "start_euler_xyz": e_b_cross, "end_euler_xyz": e_b_cross, "start_focal_mm": 50, "end_focal_mm": 50,
             "subject_start_pos": [0, 0, 1.6], "subject_start_vel": [2.0, 0.0, 0.0]},
        ])
        codes_cross = {lk["code"] for lk in cont_cross["looks"]}
        self.assertIn("cut.line", codes_cross)
        self.assertIn("cut.direction", codes_cross)

        cont_jump = cc_critic.audit_cut_continuity([
            {"shot_id": "S1", "camera": "CamA", "start_pos": [0, -4, 1.6], "end_pos": [0, -4, 1.6],
             "start_euler_xyz": e_a, "end_euler_xyz": e_a, "start_focal_mm": 50, "end_focal_mm": 50,
             "subject_end_pos": [0, 0, 1.6]},
            {"shot_id": "S2", "camera": "CamB", "start_pos": [0.7, -3.9, 1.6], "end_pos": [0.7, -3.9, 1.6],
             "start_euler_xyz": e_b_jump, "end_euler_xyz": e_b_jump, "start_focal_mm": 50, "end_focal_mm": 50,
             "subject_start_pos": [0, 0, 1.6]},
        ])
        self.assertIn("cut.jump", {lk["code"] for lk in cont_jump["looks"]})

        self.assertIn("cine_camera_ops", action_v410_registry.V410_SCHEMAS)
        self.assertIn("cine_camera_ops", action_v400_registry.V400_SCHEMAS)
        self.assertTrue(action_v410_registry.is_v410_read_only("cine_camera_ops", {"operation": "INSPECT"}))
        self.assertTrue(action_v410_registry.is_v410_read_only("cine_camera_ops", {"operation": "LIST_CATALOG"}))
        self.assertTrue(action_v410_registry.is_v410_read_only("cine_camera_ops", {"operation": "AUDIT_CAMERA"}))
        self.assertTrue(action_v410_registry.is_v410_read_only("cine_camera_ops", {"operation": "AUDIT_STORYBOARD"}))
        self.assertTrue(action_v410_registry.is_v410_read_only("cine_camera_ops", {"operation": "COMPILE_SHOT", "dry_run": True}))
        self.assertFalse(action_v410_registry.is_v410_read_only("cine_camera_ops", {"operation": "COMPILE_SHOT"}))

        guide_ids = {g.id for g in feature_guide_v410.V410_GUIDES}
        self.assertIn("cine_camera", guide_ids)
        self.assertIn("bloodgrip", agent_discovery_guides._FEATURE_SYNONYMS)
        self.assertIn("whip_pan", agent_discovery_guides._FEATURE_SYNONYMS)
        self.assertIn("cine_camera_ops", agent_catalog_data_v410.V410_ROUTING_HINTS)
        self.assertIn("weighted_camera", agent_catalog_data_v410.V410_ACTION_ALIASES)
        self.assertIn("cine_camera", studio_manifest.V400_STUDIO_IDS)

        # Verify hosted LightMixerCard exposes Weighted Cinematic Camera actions cleanly
        self.assertIn("cine_compile_shot", light_mixer_card.LightMixerCard.scene_actions)
        self.assertIn("cine_audit_camera", light_mixer_card.LightMixerCard.scene_actions)
        self.assertIn("cine_auto_fix", light_mixer_card.LightMixerCard.scene_actions)
        self.assertIn("cine_remove_shot", light_mixer_card.LightMixerCard.scene_actions)

    def test_audit_p0_p1_regressions_and_ui_discovery_parity(self):
        from types import SimpleNamespace
        from unittest import mock
        from angelo_agent import (
            action_catalog,
            agent_catalog_examples,
            card_kit as kit,
            headless_mcp_contract,
            ui_text,
        )
        from test_native_cloth_refit import VIEW

        # 1. Nullable support default: COMPILE_SHOT(preset="CRANE_RISER") preserves support=None (never overwritten to SHOULDER)
        norm_op = action_catalog.validate_operation({
            "kind": "cine_camera_ops",
            "target": "scn:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa:1",
            "parameters": {"operation": "COMPILE_SHOT", "preset": "CRANE_RISER"},
        })
        self.assertIsNone(norm_op["parameters"].get("support"))

        # 2. Cross-process determinism independent of PYTHONHASHSEED
        probe = (
            f"import sys, json; sys.path.insert(0, {str(ADDONS_CORE)!r}); "
            "from angelo_agent.studios.cine_camera import solver; "
            "c = solver.compile_weighted_shot({'support': 'SHOULDER', 'seed': 77, "
            "'marks': [{'t': 0.0, 'position': [0, -4, 1.6], 'look_at': [0, 0, 1.4]}, "
            "{'t': 2.0, 'position': [2, -2, 1.6], 'look_at': [0, 2, 1.4]}]}); "
            "print(json.dumps(c['frames']['positions'][-1].tolist()))"
        )
        r1 = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env={"PYTHONHASHSEED": "1"})
        r2 = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env={"PYTHONHASHSEED": "2"})
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(r1.stdout.strip(), r2.stdout.strip())

        # 3. Very short 0.2 s TRINITY TRAIL compiles cleanly without shape/broadcast crash
        tgt_short = np.array([[0.0, 0.0, 1.0], [0.5, 0.2, 1.0]], dtype=np.float64)
        short_c = cc_solver.compile_weighted_shot(
            {"support": "TRINITY", "follow_mode": "TRAIL", "duration_s": 0.2, "operator": {"shake": 0.0}},
            fps=24.0,
            target_trajectory=tgt_short,
        )
        self.assertEqual(short_c["support"], "TRINITY")
        self.assertGreaterEqual(len(short_c["frames"]["positions"]), 2)

        # 4. Localized kerb smoothing leaves smooth booms untouched (<1e-6) and preserves exact kerb endpoints (0.0 mm drift)
        t_b = np.linspace(0.0, 2.0, 241)
        boom_pos = np.column_stack([np.zeros_like(t_b), np.linspace(-4.0, -2.0, len(t_b)), 0.8 + 1.2 * (t_b / 2.0) ** 2 * (3.0 - 2.0 * (t_b / 2.0))])
        boom_sm = cc_solver._apply_kerb_smoothing(boom_pos, float(t_b[1] - t_b[0]))
        self.assertLess(float(np.max(np.abs(boom_sm - boom_pos))), 1e-6)
        kerb_pos = np.column_stack([np.zeros_like(t_b), np.linspace(-4.0, 0.0, len(t_b)), np.where(t_b < 1.0, 0.9, 1.15)])
        kerb_sm = cc_solver._apply_kerb_smoothing(kerb_pos, float(t_b[1] - t_b[0]))
        self.assertAlmostEqual(float(kerb_sm[0, 2]), float(kerb_pos[0, 2]), places=12)
        self.assertAlmostEqual(float(kerb_sm[-1, 2]), float(kerb_pos[-1, 2]), places=12)

        # 5. Portrait 9:16 AUTO framing, short aliases (ECU/CU/MCU/OTS), and 2-actor OTS placement
        p_land = cc_solver.compute_framing_camera_pose((0, 0, 0), framing="CU", focal_mm=50.0, gate_width_mm=36.0, sensor_fit="AUTO", aspect_ratio=16.0 / 9.0)
        p_port = cc_solver.compute_framing_camera_pose((0, 0, 0), framing="CU", focal_mm=50.0, gate_width_mm=36.0, sensor_fit="AUTO", aspect_ratio=9.0 / 16.0)
        self.assertEqual(p_land["framing"], "CLOSE_UP")
        self.assertLess(p_port["focus_m"], p_land["focus_m"], "Portrait 9:16 AUTO gate height (36 mm) must frame closer than 16:9 (20.25 mm)")
        p_ots = cc_solver.compute_framing_camera_pose((0, 0, 0), framing="OTS", foreground_base_xyz=(0.0, -1.8, 0.0))
        self.assertEqual(p_ots["framing"], "OVER_SHOULDER")
        self.assertLess(p_ots["camera_position"][1], -1.8, "2-actor OTS camera must stand behind foreground actor")

        # 6. Pitched 75-deg slow pan does NOT false-trigger pan.stutter
        t_p = np.linspace(0.0, 4.0, 481)
        y_p = np.linspace(0.0, math.radians(12.0), len(t_p))
        p_p = np.full_like(t_p, math.radians(75.0))
        r_p = np.zeros_like(t_p)
        eul_p = cc_solver.yaw_pitch_roll_to_euler_xyz(y_p, p_p, r_p)
        trace_p = {
            "t": t_p,
            "positions": np.repeat(np.array([[0.0, 0.0, 1.6]]), len(t_p), axis=0),
            "eulers_xyz": eul_p,
            "yaw_rad": y_p,
            "pitch_rad": p_p,
            "roll_rad": r_p,
            "focals_mm": np.full_like(t_p, 35.0),
            "focus_m": np.full_like(t_p, 4.0),
        }
        aud_p = cc_critic.audit_camera_trace(trace_p, support="VIRTUAL", gate_width_mm=36.0)
        self.assertNotIn("pan.stutter", {lk["code"] for lk in aud_p["looks"]})

        # 7. Gate-normalized cut.jump (FF->S16 2.88x punch-in passes), reverse-shot cut.eyeline passes, missing camera emits cut.incomplete
        e_0 = cc_solver.yaw_pitch_roll_to_euler_xyz([math.pi * 0.5], [0.0], [0.0])[0].tolist()
        e_10 = cc_solver.yaw_pitch_roll_to_euler_xyz([math.pi * 0.5 + math.radians(10.0)], [0.0], [0.0])[0].tolist()
        cont_gate = cc_critic.audit_cut_continuity([
            {"shot_id": "S1", "camera": "CamFF", "start_pos": [0, -4, 1.6], "end_pos": [0, -4, 1.6],
             "start_euler_xyz": e_0, "end_euler_xyz": e_0, "start_focal_mm": 50, "end_focal_mm": 50, "gate_width_mm": 36.0, "subject_end_pos": [0, 0, 1.6]},
            {"shot_id": "S2", "camera": "CamS16", "start_pos": [0.6, -3.95, 1.6], "end_pos": [0.6, -3.95, 1.6],
             "start_euler_xyz": e_10, "end_euler_xyz": e_10, "start_focal_mm": 50, "end_focal_mm": 50, "gate_width_mm": 12.52, "subject_start_pos": [0, 0, 1.6]},
        ])
        self.assertNotIn("cut.jump", {lk["code"] for lk in cont_gate["looks"]})

        cont_missing = cc_critic.audit_cut_continuity([
            {"shot_id": "S1", "camera": "CamA", "start_pos": [0, -4, 1.6], "end_pos": [0, -4, 1.6], "start_euler_xyz": e_0, "end_euler_xyz": e_0},
            {"shot_id": "S2", "camera": None, "status": "MISSING_CAMERA"},
        ])
        self.assertIn("cut.incomplete", {lk["code"] for lk in cont_missing["looks"]})

        # 8. Read-only parity, arm.target_object $alias remapping, Tier-2 signature, & LightMixerCard Camera UI smoke
        self.assertTrue(agent_catalog_examples.is_read_only_operation({"kind": "cine_camera_ops", "parameters": {"operation": "AUTO_FIX", "dry_run": True}}))
        self.assertFalse(agent_catalog_examples.is_read_only_operation({"kind": "cine_camera_ops", "parameters": {"operation": "AUTO_FIX"}}))
        op_alias = {
            "kind": "cine_camera_ops",
            "target": "$cam",
            "parameters": {
                "operation": "COMPILE_SHOT",
                "camera_object": "$cam",
                "arm": {"target_object": "$pivot_obj", "radius_m": 3.0},
                "pulls": [{"at_s": 1.0, "target_object": "$pull_tgt"}],
            },
        }
        refs = action_v400_registry.v400_references(op_alias)
        self.assertTrue({"$cam", "$pivot_obj", "$pull_tgt"}.issubset(refs))
        alias_map = {"$cam": "MainCam", "$pivot_obj": "PivotEmp", "$pull_tgt": "Hero"}
        resolved = action_v400_registry.resolve_v400_operation_refs(op_alias, alias_map.get)
        self.assertEqual(resolved["parameters"]["arm"]["target_object"], "PivotEmp")
        self.assertEqual(resolved["parameters"]["pulls"][0]["target_object"], "Hero")

        sig = headless_mcp_contract.compact_kind_signature_entry("cine_camera_ops")
        sig_txt = json.dumps(sig, separators=(",", ":"))
        self.assertLessEqual(len(sig_txt.encode("utf-8")), 600)
        self.assertIn("COMPILE_SHOT", sig_txt)

        lm_snap = light_mixer_card.Snapshot(active_camera="MainCam", cine_rig_support="TRINITY")
        lm_src = SimpleNamespace(snapshot=lambda: lm_snap, apply=lambda *a, **kw: (True, "success", "ok", ""))
        lm_card = light_mixer_card.LightMixerCard(lm_src)
        lm_card.active_tab = "CAMERA"
        for mode in ("PRESET", "FRAMING", "FOLLOW"):
            lm_card.cine_shot_mode = mode
            for rtl in (False, True):
                with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                    plan = lm_card.layout(VIEW, 1280, 900, 1.0, kit.UiState())
                    self.assertGreater(plan.card[3], 240.0)


if __name__ == "__main__":
    unittest.main()
