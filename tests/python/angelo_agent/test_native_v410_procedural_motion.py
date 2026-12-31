# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native pure-Python/NumPy verification suite for Entry #3 (Procedural Humanoid Motion & Gesture Composer)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import subprocess
import sys
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts" / "addons_core"))

from angelo_agent.procedural_motion import bank, clip_bridge, compose, gait, math_np, rig, sparse_solver, traversal
from angelo_agent.studios.procedural_motion import spec as pm_spec


class TestProceduralMotionMath(unittest.TestCase):
    def test_no_scipy_imported(self):
        self.assertNotIn("scipy", sys.modules)

    def test_no_numpy_ok_for_catalog_and_spec(self):
        code = (
            "import sys; sys.modules['numpy'] = None; "
            f"sys.path.insert(0, {str(ROOT / 'scripts' / 'addons_core')!r}); "
            "from angelo_agent.procedural_motion import catalog_metadata, search_bank; "
            "from angelo_agent.studios.procedural_motion import spec; "
            "m = catalog_metadata(); r = search_bank(query='wave'); "
            "assert m['clip_count'] == 15 and r['total'] >= 1 and 'proc_motion_ops' in spec.PROC_MOTION_SCHEMAS"
        )
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_rotation_roundtrips_and_mean(self):
        rng = np.random.default_rng(42)
        rv = rng.normal(0.0, 0.8, size=(32, 3))
        R1 = math_np.Rotation.from_rotvec(rv)
        M1 = R1.as_matrix()
        q1 = math_np.Rotation.from_matrix(M1).as_quat()
        M2 = math_np.Rotation.from_quat(q1).as_matrix()
        self.assertLess(np.max(np.abs(M1 - M2)), 1e-12)
        rv2 = math_np.Rotation.from_matrix(M2).as_rotvec()
        M3 = math_np.Rotation.from_rotvec(rv2).as_matrix()
        self.assertLess(np.max(np.abs(M1 - M3)), 1e-12)
        # Intrinsic YZX Euler matches Ry @ Rz @ Rx
        eul = np.array([[25.0, -15.0, 40.0]])
        Me = math_np.Rotation.from_euler("YZX", eul, degrees=True).as_matrix()[0]
        Ry = math_np._axis_rot_matrix(1, np.deg2rad(25.0))
        Rz = math_np._axis_rot_matrix(2, np.deg2rad(-15.0))
        Rx = math_np._axis_rot_matrix(0, np.deg2rad(40.0))
        self.assertLess(np.max(np.abs(Me - (Ry @ Rz @ Rx))), 1e-12)
        # Mean of identical rotations with flipped signs equals original
        q_pair = np.vstack([q1[0], -q1[0]])
        Rm = math_np.Rotation.from_quat(q_pair).mean().as_matrix()
        self.assertLess(np.max(np.abs(Rm - M1[0])), 1e-12)

    def test_lh_to_rh_similarity_invariants(self):
        # Verify S = diag(-1, 1, 1) puts leftUpperArm at +X, det = +1, exact bone rigidity, and q_rh = q_lh * [1,-1,-1,1]
        res = gait.generate_gait("walk", speed=1.2, seconds=2.0, fps=30)
        p_lh, D_lh = rig.unpack(res["poses"][:, :3], res["poses"][:, 3:])
        # Left upper arm (joint 7) starts at negative X in LH, must land at positive X in RH
        self.assertLess(float(p_lh[7][0, 0]), 0.0)
        p7_rh = math_np.lh_to_rh_positions(p_lh[7])
        self.assertGreater(float(p7_rh[0, 0]), 0.0)
        R_rh = math_np.lh_to_rh_matrices(D_lh[7])
        dets = np.linalg.det(R_rh)
        self.assertLess(np.max(np.abs(dets - 1.0)), 1e-12)
        # Quaternion pseudovector rule matches S @ R @ S
        q_lh = math_np.Rotation.from_matrix(D_lh[7]).as_quat()
        q_rh = math_np.lh_to_rh_quats_xyzw(q_lh)
        R_from_q = math_np.Rotation.from_quat(q_rh).as_matrix()
        self.assertLess(np.max(np.abs(R_from_q - R_rh)), 1e-12)

    def test_pchip_cubic_bspline_special(self):
        xk = np.array([0.0, 0.3, 0.7, 1.0])
        yk = np.array([0.0, 0.4, 0.9, 1.0])
        xe = np.linspace(0.0, 1.0, 21)
        yp = math_np.pchip_interp(xk, yk, xe)
        self.assertTrue(np.all(np.diff(yp) >= -1e-12))
        yc = math_np.cubic_spline(xk, yk, xe, bc_type="clamped")
        self.assertAlmostEqual(float(yc[0]), 0.0, places=10)
        self.assertAlmostEqual(float(yc[-1]), 1.0, places=10)
        B = math_np.bspline_basis_cubic(xe, 8)
        self.assertLess(np.max(np.abs(B.sum(axis=1) - 1.0)), 1e-12)
        self.assertAlmostEqual(float(math_np.ndtr(0.0)), 0.5, places=12)
        self.assertAlmostEqual(float(math_np.expit(0.0)), 0.5, places=12)
        self.assertTrue(np.isfinite(math_np.expit(-1000.0)))


class TestProceduralMotionEngines(unittest.TestCase):
    def test_all_three_gaits_to_motion_clip(self):
        for kind, kw in (
            ("walk", {"speed": 1.18, "seconds": 2.5, "loop": True}),
            ("run", {"speed": 3.42, "seconds": 2.0, "in_place": True}),
            ("sprint", {"seconds": 2.5}),
        ):
            res = gait.generate_gait(kind, fps=30, **kw)
            self.assertEqual(res["poses"].shape[1], 207)
            self.assertEqual(res["facial"].shape[1], 7)
            self.assertTrue(res["contacts"].any(), f"{kind} must emit foot contacts")
            clip = clip_bridge.poses_to_motion_clip(res["poses"], fps=res["fps"], contacts=res["contacts"], source=kind)
            self.assertEqual(len(clip.joints), 51)
            self.assertGreaterEqual(clip.frames, 30)
            if kw.get("in_place"):
                # Root horizontal displacement along -Y forward should stay small
                self.assertLess(abs(float(clip.positions[-1, 0, 1] - clip.positions[0, 0, 1])), 0.15)
            if kw.get("loop"):
                # First and last frame local hip height/rotation match closely
                self.assertLess(abs(float(res["poses"][-1, 1] - res["poses"][0, 1])), 0.005)

    def test_curved_path_walk(self):
        pts = [[0.0, 0.0], [0.0, 1.5], [1.5, 3.0]]
        res = gait.generate_gait("walk", speed=1.2, seconds=2.5, fps=30, curve_points=pts)
        # Should turn into +X along the curve
        self.assertGreater(float(res["poses"][-1, 0]), 0.5)
        clip = clip_bridge.poses_to_motion_clip(res["poses"], fps=res["fps"], contacts=res["contacts"])
        self.assertEqual(len(clip.joints), 51)

    def test_gesture_composer_and_facial(self):
        recipe = {
            "label": "greet_and_bow",
            "seconds": 4.2,
            "events": [
                {"kind": "look", "at": 0.2, "duration": 1.4, "yaw": 24, "pitch": -4},
                {"kind": "wave", "at": 0.4, "duration": 1.8, "side": "right", "cycles": 1.5, "size": 0.7},
                {"kind": "bow", "at": 2.3, "duration": 1.4, "amount": 18},
                {"kind": "smile", "at": 0.3, "duration": 3.2, "amount": 0.4},
            ],
        }
        res = compose.compose_gesture(recipe, fps=30, auto_blink=True)
        self.assertEqual(res["facial"].shape, (len(res["poses"]), 7))
        arkit = clip_bridge.facial_channels_to_arkit_dict(res["facial"])
        self.assertIn("eyeBlinkLeft", arkit)
        self.assertGreater(float(arkit["eyeBlinkLeft"].max()), 0.5)
        self.assertTrue(res["contacts"].all())
        clip = clip_bridge.poses_to_motion_clip(res["poses"], fps=res["fps"], contacts=res["contacts"])
        self.assertEqual(len(clip.joints), 51)

    def test_all_15_mit_bank_clips_and_props(self):
        meta = bank.catalog_metadata()
        self.assertEqual(meta["clip_count"], 15)
        self.assertEqual(meta["source_license"], "MIT")
        self.assertLess(meta["max_quantization_error_deg"], 0.01)
        self.assertTrue(bank.LICENSE_PATH.is_file())
        self.assertTrue(bank.NOTICE_PATH.is_file())
        listing = bank.search_bank(limit=20)
        for item in listing["clips"]:
            dec = bank.decode_bank_clip(item["id"])
            self.assertEqual(dec["poses"].shape[1], 207)
            clip = clip_bridge.poses_to_motion_clip(dec["poses"], fps=dec["fps"], source=item["id"])
            self.assertEqual(len(clip.joints), 51)
            if dec["props"]:
                bl_props = clip_bridge.convert_props_to_blender(dec["props"])
                self.assertEqual(set(bl_props.keys()), set(dec["props"].keys()))

    def test_phase_network_sparse_solver_and_pose_connector_adapter(self):
        # Extract 7 stationary poses from a composed gesture (planted feet) and solve via pure-NumPy PhaseNetwork + Rebuild63
        recipe = {
            "label": "stationary_wave",
            "seconds": 3.0,
            "events": [
                {"kind": "wave", "at": 0.4, "duration": 1.8, "side": "right", "cycles": 1.2, "size": 0.6},
                {"kind": "nod", "at": 0.5, "duration": 1.2, "amount": 10, "cycles": 1},
            ],
        }
        full = compose.compose_gesture(recipe, fps=30)
        idxs = np.linspace(0, len(full["poses"]) - 1, 7).round().astype(int)
        key_poses = full["poses"][idxs]
        key_times = idxs / float(len(full["poses"]) - 1)
        t0 = time.perf_counter()
        solved = sparse_solver.solve_sparse_poses(key_poses, key_times, 3.0, fps=30, strength=1.0, use_network=True)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        self.assertTrue(solved["used_network"])
        self.assertEqual(solved["poses"].shape, (91, 207))
        self.assertLess(dt_ms, 2000.0)
        clip = clip_bridge.poses_to_motion_clip(solved["poses"], fps=30.0, contacts=solved["contacts"])
        self.assertEqual(len(clip.joints), 51)

        # Verify Pose Connector "Procedural Lite" solver callback contract through generate_all_missing_gaps
        from angelo_agent import motion_combo_spec as mcs

        solver = clip_bridge.make_pose_connector_procedural_lite_solver(fps=30.0)
        p0 = mcs.pose_slot(1, pose_id="p0", pose={'pose.bones["Hips"].rotation_quaternion': (1.0, 0.0, 0.0, 0.0)}, root=(0.0, 0.0, 0.9))
        p1 = mcs.pose_slot(25, pose_id="p1", pose={'pose.bones["Hips"].rotation_quaternion': (0.9238795, 0.0, 0.0, 0.3826834)}, root=(0.0, 0.0, 0.9))
        out = mcs.generate_all_missing_gaps({"items": [p0, p1], "transitions": {}}, solver=solver, seed=7)
        self.assertEqual(out["generated_gaps"], [0])
        gap = out["timeline"]["transitions"][0]
        self.assertEqual(gap["engine"], "procedural_lite")
        self.assertEqual(len(gap["frames"]), 23)
        q_mid = np.asarray(gap["frames"][13]['pose.bones["Hips"].rotation_quaternion'])
        self.assertAlmostEqual(float(np.linalg.norm(q_mid)), 1.0, places=6)

    def test_curved_arrival_exact_timing_and_banking(self):
        wps = [[0.0, -6.0, 0.0], [2.2, -3.0, 0.0], [0.0, 0.0, 0.0]]
        path = traversal.solve_arrival_path(wps, arrival_seconds=3.2, gait="run", stop_at_end=True)
        self.assertAlmostEqual(path["duration"], 3.2, places=6)
        # Arrives cleanly at exact final waypoint with centripetal curve banking
        self.assertLess(float(np.linalg.norm(path["pos_bl"][-1, :2] - np.array([0.0, 0.0]))), 0.01)
        self.assertGreater(float(np.max(np.abs(path["bank_deg"]))), 2.5)
        self.assertLess(float(path["speed"][-1]), 0.15)

        res = traversal.generate_arrival_gait(wps, arrival_seconds=3.2, gait="run", fps=30.0)
        self.assertTrue(res["critic"]["passed"], res["critic"])
        self.assertLess(res["critic"]["arrival_error_mm"], 25.0)
        self.assertLess(res["critic"]["max_foot_slip_mm"], 5.0)
        self.assertEqual(res["critic"]["leg_overstretch_count"], 0)
        clip = clip_bridge.poses_to_motion_clip(res["poses"], fps=res["fps"], contacts=res["contacts"], settle=False)
        self.assertEqual(len(clip.joints), 51)

    def test_stairs_discrete_tread_placement_and_riser_clearance(self):
        stair = {"start": [0.0, 0.0, 0.0], "heading_deg": 0.0, "steps": 15, "tread": 0.30, "rise": 0.17, "width": 1.6, "landing_length": 1.5}
        res = traversal.compose_traversal([{"kind": "stairs", "stairs": stair}], fps=30.0)
        crit = res["critic"]
        self.assertTrue(crit["passed"], crit)
        self.assertEqual(crit["riser_clip_count"], 0)
        self.assertEqual(crit["leg_overstretch_count"], 0)
        self.assertLess(crit["max_foot_slip_mm"], 5.0)
        self.assertAlmostEqual(crit["elevation_gain_m"], 15 * 0.17, delta=0.12)
        stair_events = [e for e in res["footsteps"] if e["kind"] == "STAIR_STEP"]
        self.assertGreaterEqual(len(stair_events), 6)

    def test_ballistic_jump_and_chained_choreography(self):
        res = traversal.compose_traversal(
            segments=[
                {"kind": "arrive", "gait": "run", "waypoints": [[0, -6, 0], [1.8, -3, 0], [0, 0, 0]], "arrival_seconds": 3.0},
                {"kind": "stairs", "stairs": {"start": [0, 0, 0], "heading_deg": 0.0, "steps": 10, "tread": 0.30, "rise": 0.17, "width": 1.6, "landing_length": 1.5}},
                {"kind": "jump", "target": [0.0, 5.8, 2.1], "apex_clearance": 0.45},
                {"kind": "turn", "yaw_deg": 90.0, "seconds": 0.8},
            ],
            platforms=[{"center": [0.0, 6.2, 2.1], "size": [3.0, 3.0], "z": 2.1}],
            fps=30.0,
        )
        crit = res["critic"]
        self.assertTrue(crit["passed"], crit)
        self.assertEqual(crit["riser_clip_count"], 0)
        self.assertEqual(crit["leg_overstretch_count"], 0)
        self.assertLess(crit["max_foot_slip_mm"], 5.0)
        self.assertLess(crit["arrival_error_mm"], 30.0)
        self.assertEqual(len(crit["jump_verdicts"]), 1)
        self.assertEqual(crit["jump_verdicts"][0]["verdict"], "JUMPABLE")
        # Both feet lift completely off ground during ballistic flight
        airborne = (~res["contacts"][:, 0]) & (~res["contacts"][:, 1])
        self.assertGreaterEqual(int(airborne.sum()), 8)
        kinds = {e["kind"] for e in res["footsteps"]}
        self.assertTrue({"STEP", "STAIR_STEP", "TAKEOFF", "LANDING"}.issubset(kinds))
        clip = clip_bridge.poses_to_motion_clip(res["poses"], fps=res["fps"], contacts=res["contacts"], settle=False)
        self.assertGreater(float(clip.positions[:, 0, 2].max()), 3.2)

        # Unreachable 12 m jump is flagged cleanly by Traversal Critic
        bad_jump = traversal.compose_traversal(
            segments=[{"kind": "jump", "start": [0, 0, 0], "target": [0, 12.0, 3.5]}],
            player_profile="FPS_STANDARD",
            fps=30.0,
        )
        self.assertFalse(bad_jump["critic"]["passed"])
        self.assertEqual(bad_jump["critic"]["jump_verdicts"][0]["verdict"], "UNREACHABLE")

        # Verify schema, strict validate_operation & read-only registry wiring
        self.assertIn("COMPOSE_TRAVERSAL", pm_spec.PROC_MOTION_OPERATIONS)
        from angelo_agent import action_catalog, action_v410_registry
        self.assertTrue(action_v410_registry.is_v410_read_only("proc_motion_ops", {"operation": "COMPOSE_TRAVERSAL", "dry_run": True}))
        self.assertFalse(action_v410_registry.is_v410_read_only("proc_motion_ops", {"operation": "COMPOSE_TRAVERSAL"}))
        action_catalog.validate_operation({
            "kind": "proc_motion_ops",
            "target": "scn:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa:1",
            "parameters": {
                "operation": "COMPOSE_TRAVERSAL",
                "terrain_mode": "AUTO_SCENE",
                "segments": [
                    {"kind": "arrive", "gait": "run", "waypoints": ["StartMark", [1.5, -2.5, 0.0], "GateMark"], "arrival_seconds": 3.0},
                    {"kind": "stairs", "stairs": {"start": [0, 0, 0], "heading_deg": 0.0, "steps": 10, "tread": 0.3, "rise": 0.17}},
                    {"kind": "jump", "target": [0.0, 5.8, 2.1], "apex_clearance": 0.4},
                ],
                "platforms": [{"center": [0.0, 6.2, 2.1], "size": [3.0, 3.0], "z": 2.1}],
                "dry_run": True,
            },
        })
        action_catalog.validate_operation({
            "kind": "proc_motion_ops",
            "target": "scn:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa:1",
            "parameters": {
                "operation": "COMPOSE_GESTURE",
                "label": "greet",
                "seconds": 3.0,
                "events": [{"kind": "wave", "at": 0.4, "duration": 1.6, "side": "right", "cycles": 2}],
            },
        })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "proc_motion_ops",
                "target": "scn:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa:1",
                "parameters": {
                    "operation": "COMPOSE_TRAVERSAL",
                    "segments": [{"kind": "arrive", "bogus_key": 1}],
                },
            })

    def test_audit_p0_p1_regressions_and_ui_discovery_parity(self):
        # 1. 3D bl_to_lh / lh_to_bl roundtrip, negative seed, and flat explicit 3D Z=4.0 preservation
        pts_3d = np.array([[[1.25, -2.5, 3.75], [-0.4, 0.8, 0.0]]], dtype=np.float64)
        np.testing.assert_allclose(traversal.lh_to_bl(traversal.bl_to_lh(pts_3d)), pts_3d, atol=1e-12)
        flat_z4 = traversal.generate_arrival_gait([[0.0, 0.0, 4.0], [0.0, 2.0, 4.0]], arrival_seconds=2.0, seed=-17, fps=30.0)
        self.assertTrue(flat_z4["critic"]["passed"], flat_z4["critic"])
        self.assertAlmostEqual(flat_z4["critic"]["start_position"][2], 4.0 + traversal.STAND_HIP_HEIGHT, delta=0.05)
        self.assertAlmostEqual(flat_z4["critic"]["end_position"][2], 4.0 + traversal.STAND_HIP_HEIGHT, delta=0.05)

        # 2. Descending stairs beneath a Z=2.3 m ceiling: snaps to treads, never teleports up to ceiling
        desc_stair = {"start": [0.0, 0.0, 0.0], "heading_deg": 0.0, "steps": 6, "tread": 0.30, "rise": 0.17, "width": 1.6, "landing_length": 1.2}
        tf_ceil = traversal.TerrainField(
            base_z=0.0,
            stairs=[desc_stair],
            surface_fn=lambda x, y, z_hint: (2.3, (0.0, 0.0, -1.0)) if float(z_hint) > 1.9 else (0.0, (0.0, 0.0, 1.0)),
        )
        res_desc = traversal.compose_traversal(
            [{"kind": "walk", "waypoints": [[0.0, 2.1, 6 * 0.17], [0.0, -0.4, 0.0]]}],
            terrain=tf_ceil,
            fps=30.0,
        )
        self.assertTrue(res_desc["critic"]["passed"], res_desc["critic"])
        self.assertLess(res_desc["critic"]["elevation_gain_m"], -0.9)
        self.assertLess(res_desc["critic"]["arrival_error_mm"], 20.0)

        # 3. 6-step ascending stairs max_step_rise_m <= 0.18 m; continuous ramp emits 0 STAIR_STEP events
        res_asc6 = traversal.compose_traversal([{"kind": "stairs", "stairs": [desc_stair]}], fps=30.0)
        self.assertTrue(res_asc6["critic"]["passed"], res_asc6["critic"])
        self.assertLessEqual(res_asc6["critic"]["max_step_rise_m"], 0.185)

        ramp = {"start": [0.0, 0.0, 0.0], "end": [0.0, 4.0, 0.8], "width": 2.0}
        res_ramp = traversal.compose_traversal(
            [{"kind": "walk", "waypoints": [[0.0, -0.5, 0.0], [0.0, 4.5, 0.8]]}],
            ramps=[ramp],
            platforms=[{"center": [0.0, 4.8, 0.8], "size": [2.4, 1.8], "z": 0.8}],
            fps=30.0,
        )
        self.assertTrue(res_ramp["critic"]["passed"], res_ramp["critic"])
        self.assertEqual(sum(1 for e in res_ramp["footsteps"] if e["kind"] == "STAIR_STEP"), 0)

        # 4. Jump / drop-down / short-hop touchdown C1 continuity & TOO_STEEP verdict failure
        for j_target, plats in (
            ([0.0, 2.4, 0.4], [{"center": [0.0, 2.8, 0.4], "size": [2.4, 2.4], "z": 0.4}]),
            ([0.0, 1.2, -1.0], [{"center": [0.0, 1.4, -1.0], "size": [2.4, 2.4], "z": -1.0}]),
            ([0.0, 0.9, 0.0], []),
        ):
            rj = traversal.compose_traversal([{"kind": "jump", "start": [0.0, 0.0, 0.0], "target": j_target}], platforms=plats, fps=120.0)
            # At 120 Hz, max single-step hip Z change is purely ballistic velocity * dt (< 0.055 m, zero C0 touchdown pop)
            dz_step = float(np.max(np.abs(np.diff(rj["poses"][:, 1]))))
            self.assertLess(dz_step, 0.055, f"Discontinuous jump hip Z step for target {j_target}: {dz_step}")
            # Verify monotonic downward absorption immediately across touchdown (no upward snap on landing)
            air = (~rj["contacts"][:, 0]) & (~rj["contacts"][:, 1])
            if np.any(air):
                i_td = int(np.nonzero(air)[0][-1]) + 1
                if i_td + 1 < len(rj["poses"]):
                    self.assertLessEqual(float(rj["poses"][i_td + 1, 1] - rj["poses"][i_td, 1]), 0.005)
        steep_jump = traversal.compose_traversal(
            [{"kind": "jump", "start": [0.0, 0.0, 0.0], "target": [0.0, 0.4, 2.8]}],
            player_profile="FPS_STANDARD",
            fps=30.0,
        )
        self.assertFalse(steep_jump["critic"]["passed"])
        self.assertIn("traversal.jump_infeasible", {f["code"] for f in steep_jump["critic"]["faults"]})

        # 5. Stance foot penetrating a 0.25 m raised platform is flagged by Traversal Critic
        flat_walk = traversal.generate_arrival_gait([[0.0, 0.0, 0.0], [0.0, 3.0, 0.0]], arrival_seconds=2.4, fps=30.0)
        tf_block = traversal.TerrainField(base_z=0.0, platforms=[{"center": [0.0, 1.5, 0.25], "size": [2.0, 1.6], "z": 0.25}])
        pen_aud = traversal.audit_traversal_clip(flat_walk["poses"], flat_walk["contacts"], terrain=tf_block, fps=30.0)
        self.assertFalse(pen_aud["passed"])
        self.assertIn("traversal.stance_penetration", {f["code"] for f in pen_aud["faults"]})

        # 6. Clip-length budget preflight rejects absurd duration before allocating dense solver arrays
        with self.assertRaises(ValueError):
            traversal.compose_traversal(
                [{"kind": "arrive", "waypoints": [[0.0, 0.0, 0.0], [0.0, 20.0, 0.0]], "arrival_seconds": 120.0}],
                fps=60.0,
            )

        # 7. Read-only parity, recursive $alias ref remapping, Tier-2 signature, & AnimatorPackCard UI smoke
        from types import SimpleNamespace
        from unittest import mock
        from angelo_agent import (
            action_v400_registry,
            agent_catalog_examples,
            animator_pack_card,
            card_kit as kit,
            headless_mcp_contract,
            ui_text,
        )
        from test_native_cloth_refit import VIEW

        self.assertTrue(agent_catalog_examples.is_read_only_operation({"kind": "proc_motion_ops", "parameters": {"operation": "GENERATE_GAIT", "dry_run": True}}))
        self.assertFalse(agent_catalog_examples.is_read_only_operation({"kind": "proc_motion_ops", "parameters": {"operation": "GENERATE_GAIT"}}))
        op_alias = {
            "kind": "proc_motion_ops",
            "target": "$rig",
            "parameters": {
                "operation": "COMPOSE_TRAVERSAL",
                "target": "$rig",
                "ground_objects": ["$stairs"],
                "segments": [
                    {"kind": "arrive", "waypoints": ["$mark_a", [1.0, 0.0, 0.0], "$mark_b"]},
                    {"kind": "jump", "target": "$pad"},
                ],
            },
        }
        refs = action_v400_registry.v400_references(op_alias)
        self.assertTrue({"$rig", "$stairs", "$mark_a", "$mark_b", "$pad"}.issubset(refs))
        alias_map = {"$rig": "HeroRig", "$stairs": "StairMesh", "$mark_a": "A", "$mark_b": "B", "$pad": "Pad"}
        resolved = action_v400_registry.resolve_v400_operation_refs(op_alias, alias_map.get)
        self.assertEqual(resolved["parameters"]["segments"][0]["waypoints"][0], "A")
        self.assertEqual(resolved["parameters"]["segments"][1]["target"], "Pad")

        sig = headless_mcp_contract.compact_kind_signature_entry("proc_motion_ops")
        sig_txt = json.dumps(sig, separators=(",", ":"))
        self.assertLessEqual(len(sig_txt.encode("utf-8")), 600)
        self.assertIn("COMPOSE_TRAVERSAL", sig_txt)

        snap = animator_pack_card.Snapshot()
        src = SimpleNamespace(snapshot=lambda: snap, apply=lambda *a, **kw: (True, "success", "ok", ""))
        card = animator_pack_card.AnimatorPackCard(src)
        card.pose_open = True
        card.pose_tab = "PROC_MOTION"
        for mode in ("ARRIVE", "STAIRS_JUMP", "BANK", "SPARSE"):
            card.pm_mode = mode
            for rtl in (False, True):
                with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                    plan = card.layout(VIEW, 1280, 900, 1.0, kit.UiState())
                    self.assertGreater(plan.card[3], 200.0)


if __name__ == "__main__":
    unittest.main()
