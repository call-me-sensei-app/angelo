# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""In-betweens, no Blender and no model (doc/angelo/ai_motion.rst, "In-between"): the MOTION job's ``between`` request
(job_motion_spec), the keys around the playhead, and the MotionBricks worker's own math
(motion_worker/motionbricks_pose.py, loaded from its file as the worker loads it): the token count for a gap, the
heading alignment and the input tensors, decoding back into place, endpoint correction and foot locking leaving the
two ends exactly on the given poses, and the rest orientations the model's rotations are measured against."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib.util
import math
import sys
import unittest
from pathlib import Path

from host_test_policy import required_skip

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core"
sys.path.insert(0, str(ADDON))
try:
    import numpy as np
    from angelo_agent import job_motion_spec as S
    _spec = importlib.util.spec_from_file_location("motionbricks_pose",
                                                   ADDON / "angelo_agent/motion_worker/motionbricks_pose.py")
    W = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(W)
except ImportError:
    np = S = W = None


class Refused(Exception):
    pass


def refuse(message):
    raise Refused(message)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class ContactPlanning(unittest.TestCase):
    def test_short_stride_transfers_support_in_direction_of_travel(self):
        from angelo_agent.motion_contact_plan import support
        left = np.linspace([4., 7.1, .1], [4., 6.4, .1], 11)
        right = np.linspace([4.2, 6.9, .1], [4.2, 6.6, .1], 11)
        for pair, lead in (((left, right), 0), ((right, left), 1)):
            flags = support(pair, [.1, .1], [1., 1.])
            np.testing.assert_array_equal(flags[lead], np.arange(11) >= 5)
            np.testing.assert_array_equal(flags[1 - lead], np.arange(11) <= 5)
        # No inferred stance in the air or for two motionless controls.
        still = np.tile([0., 0., .1], (len(left), 1))
        for pair in ((left + 1., right + 1.), (still, still)):
            self.assertFalse(np.any(support(pair, [.1, .1], [1., 1.])))

    def test_swing_rejects_a_spike_and_preserves_boundary_and_rotation(self):
        from angelo_agent.motion_contact_plan import smooth_swing
        p = np.zeros((15, 3))
        p[7, 2] = 1.
        q = np.tile([1., 0., 0., 0.], (len(p), 1))
        q[1::2] *= -1.
        xyz, rotations = smooth_swing(p, q, 60.)
        np.testing.assert_array_equal(xyz[[0, -1]], p[[0, -1]])
        np.testing.assert_allclose(np.abs(rotations), np.abs(q))
        self.assertGreater(xyz[:, 2].max(), .1)
        self.assertLess(xyz[:, 2].max(), .25)
        self.assertEqual(p[7, 2], 1.)

    def test_knee_bend_preserves_distance_and_ignores_a_single_inverted_pole(self):
        from angelo_agent.motion_contact_plan import smooth_pole
        joint = np.tile([0., 0., 1.], (13, 1))
        ankle = np.zeros_like(joint)
        pole = np.tile([0., -.5, .4], (len(joint), 1))
        pole[6, 1] *= -1
        actual = smooth_pole(joint, ankle, pole, 60.)
        np.testing.assert_allclose(actual, np.tile(pole[0], (len(joint), 1)))

    def test_reach_only_adjusts_for_stance_and_keeps_endpoints(self):
        from angelo_agent.motion_contact_plan import pelvis_offset
        hip = np.zeros((21, 3))
        foot = np.tile([0., 0., -1.2], (len(hip), 1))
        on = np.zeros(len(hip), dtype=bool)
        leg = hip, foot, 1., on
        self.assertFalse(np.any(pelvis_offset([leg], 60.)))
        on[8:13] = True
        delta = pelvis_offset([leg], 60.)
        np.testing.assert_allclose(delta[on, 2], -.2)
        np.testing.assert_array_equal(delta[[0, -1]], 0.)
        self.assertTrue(-.2 < delta[7, 2] < 0.)

    def test_soft_reach_eases_straight_leg_while_preserving_endpoints(self):
        from angelo_agent import animator_leg_antipop_math as leg_math
        from angelo_agent.motion_contact_plan import pelvis_offset
        hip_static = np.zeros((21, 3))
        foot_straight = np.tile([0., 0., -1.0], (len(hip_static), 1))
        on = np.ones(len(hip_static), dtype=bool)
        # Static A -> A straight hold must NOT invent a phantom mid-strip dip.
        self.assertFalse(np.any(pelvis_offset([(hip_static, foot_straight, 1., on)], 60.)))
        self.assertFalse(np.any(pelvis_offset([(hip_static, foot_straight, 1., on)], 60., soft_ratio=0.96, max_ratio=0.995)))
        # Moving near-straight stride eases smoothly without boundary snap.
        t = np.linspace(0., 1., 25)
        hip_move = np.column_stack([np.zeros(25), 0.35 * np.sin(np.pi * t), np.full(25, 0.99)])
        foot_move = np.zeros((25, 3))
        on_m = np.ones(25, dtype=bool)
        soft = pelvis_offset([(hip_move, foot_move, 1., on_m)], 30., soft_ratio=0.965, max_ratio=0.996)
        np.testing.assert_array_equal(soft[[0, -1]], 0.)
        self.assertLess(soft[12, 2], -0.01)
        det = leg_math.detect_knee_pops([
            {"name": "L", "hips": (hip_move + soft).tolist(), "ankles": foot_move.tolist(), "upper_len": 0.5, "lower_len": 0.5},
        ], fps=30.0)
        self.assertEqual(det["pop_frames"], 0)
        self.assertLess(det["max_knee_snap_deg"], 2.5)
        # Symmetric 2-leg moving pass has zero L/R lateral bias.
        foot_l = np.tile([0., 0.35, 0.], (25, 1))
        foot_r = np.tile([0., -0.35, 0.], (25, 1))
        hip_sym = np.column_stack([0.20 * np.sin(np.pi * t), np.zeros(25), np.full(25, 0.94)])
        sym = pelvis_offset([(hip_sym, foot_l, 1., on_m), (hip_sym, foot_r, 1., on_m)], 30., soft_ratio=0.965, max_ratio=0.996)
        self.assertLess(float(np.max(np.abs(sym[:, 1]))), 1e-6)
        # Comfortably bent leg (d = 0.90 < soft_ratio) stays untouched.
        foot_bent = np.tile([0., 0., -0.90], (len(hip_static), 1))
        self.assertFalse(np.any(pelvis_offset([(hip_static, foot_bent, 1., on)], 60., soft_ratio=0.96, max_ratio=0.995)))


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class FitToGap(unittest.TestCase):
    """The clip's last sample lands exactly on the gap's last frame at any scene rate (2.2.0 v6 review r5 MUST 3)."""

    def test_an_odd_60_fps_gap_ends_on_its_frame(self):
        from types import SimpleNamespace
        for scene_fps, between in ((60.0, (1, 42)), (24.0, (31, 55)), (25.0, (10, 33)), (59.94, (5, 60))):
            frames = S.between_gap(between, scene_fps) + 1   # The model's samples, its ends included.
            clip = SimpleNamespace(frames=frames, fps=30.0)
            S.fit_to_gap(clip, between, scene_fps)
            last = between[0] + (clip.frames - 1) * scene_fps / clip.fps
            self.assertAlmostEqual(last, between[1], places=9, msg=(scene_fps, between))


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class Request(unittest.TestCase):
    def validate(self, args):
        request = {}
        S.validate(args, request, lambda value, name: value, refuse)
        return request

    def test_between_is_two_whole_frames_in_order_and_nothing_else(self):
        self.assertEqual(self.validate({"between": [31, 55]}), {"between": [31, 55], "root_motion": "KEEP", "seed": 0})
        for bad in ([55, 31], [31, 31], [31.5, 55], [31], [31, 55, 70], "31-55", [True, 55]):
            with self.subTest(between=bad), self.assertRaises(Refused):
                self.validate({"between": bad})
        for other in ({"segments": [{"text": "walks", "seconds": 2}]}, {"path": "curve"}, {"reach": []},
                      {"root_motion": "IN_PLACE"}):
            with self.subTest(other=other), self.assertRaises(Refused) as caught:
                self.validate(dict({"between": [31, 55]}, **other))
            self.assertIn("between", str(caught.exception))

    def test_the_gap_is_what_one_generation_makes_at_any_frame_rate(self):
        self.assertEqual(S.between_gap([31, 55], 24), 30)
        self.assertEqual(S.between_gap([1, 18], 30), 17)
        self.assertEqual(S.between_gap([1, 58], 30), 57)
        self.assertIsNone(S.between_gap([1, 17], 30))      # 16 frames: shorter than one generation.
        self.assertIsNone(S.between_gap([1, 49], 24))      # Two seconds: longer.
        self.assertEqual(S.between_gap([1, 101], 60), 50)

    def test_poses_are_frames_with_what_to_keep_in_order(self):
        segments = [{"text": "a person walks forward", "seconds": 4}]
        request = self.validate({"segments": segments, "poses": [{"frame": 40, "keep": "left_hand"}, {"frame": 20}]})
        self.assertEqual(request["poses"], [{"frame": 20, "keep": "body"}, {"frame": 40, "keep": "left_hand"}])
        for bad in ([], [{"frame": 1.5}], [{"keep": "body"}], [{"frame": 3, "keep": "tail"}],
                    [{"frame": 3}, {"frame": 3}], [{"frame": 3, "keep": "body", "pose": 1}], {"frame": 3},
                    [{"frame": f} for f in range(S.MAX_POSES + 1)]):
            with self.subTest(poses=bad), self.assertRaises(Refused):
                self.validate({"segments": segments, "poses": bad})
        with self.assertRaises(Refused):   # In-betweens hold their two poses already.
            self.validate({"between": [1, 25], "poses": [{"frame": 5}]})

    def test_each_pose_lands_on_its_model_frame_inside_the_motion(self):
        segments = [{"text": "walks", "seconds": 4}, {"text": "waves", "seconds": 2}]
        frames, problem = S.pose_frames([{"frame": 11, "keep": "body"}, {"frame": 59, "keep": "body"}], 11, segments,
                                        24)
        self.assertEqual((frames, problem), ([0, 60], None))
        frames, problem = S.pose_frames([{"frame": 160, "keep": "body"}], 11, segments, 24)
        self.assertIsNone(frames)
        self.assertEqual(problem, {"frame": 160, "start": 11, "last": 154})
        self.assertIsNone(S.pose_frames([{"frame": 10, "keep": "body"}], 11, segments, 24)[0])   # Before the start.

    def test_the_keys_around_the_playhead(self):
        keys = [1, 25, 49, 73]
        self.assertEqual(S.keys_around(keys, 10), (1, 25))
        self.assertEqual(S.keys_around(keys, 25), (25, 49))
        self.assertEqual(S.keys_around(keys, 100), (49, 73))
        self.assertEqual(S.keys_around(keys, -5), (1, 25))
        self.assertIsNone(S.keys_around([12], 12))


def _walk_poses(frames, speed=1.2, turn=0.0):
    """World poses of the SOMA skeleton walking along +Z (or turned), legs swinging: positions and rotations from rest
    [F, 30, ...] by forward kinematics on SOMA_REST."""
    rotations = np.tile(np.eye(3), (frames, W.J, 1, 1))
    root = np.zeros((frames, 3))
    yaw = W.rot_y(turn)
    for f in range(frames):
        t = f / 30.0
        root[f] = yaw @ np.array([0.0, W.SOMA_REST[0, 1], speed * t])
        rotations[f, :] = yaw
        for name, sign in (("LeftLeg", 1.0), ("RightLeg", -1.0)):
            swing = W.exp_rot(np.array([0.4 * sign * math.sin(2 * math.pi * t), 0.0, 0.0]))
            rotations[f, W.JOINTS.index(name)] = yaw @ swing
            for child in ("Shin", "Foot", "ToeBase"):
                rotations[f, W.JOINTS.index(name.replace("Leg", child))] = yaw @ swing
    return W.forward_kinematics(root, rotations), rotations


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class Worker(unittest.TestCase):
    def test_the_rest_tables_are_a_t_pose_with_orthonormal_orientations(self):
        self.assertEqual((len(W.JOINTS), W.SOMA_REST.shape, W.SOMA_ORIENT.shape), (30, (30, 3), (30, 3, 3)))
        for o in W.SOMA_ORIENT:
            self.assertTrue(np.allclose(o @ o.T, np.eye(3), atol=1e-5))
            self.assertAlmostEqual(float(np.linalg.det(o)), 1.0, places=5)
        left, right = W.SOMA_REST[W.JOINTS.index("LeftHand")], W.SOMA_REST[W.JOINTS.index("RightHand")]
        self.assertGreater(left[0], 0.5)                                  # Arms out sideways, left = +X.
        self.assertLess(right[0], -0.5)
        self.assertAlmostEqual(left[1], right[1], places=2)
        toe = W.SOMA_REST[W.JOINTS.index("LeftToeBase")]
        self.assertGreater(toe[2], W.SOMA_REST[W.JOINTS.index("LeftFoot")][2])   # Facing +Z.

    def test_each_gap_gets_the_token_count_whose_length_is_nearest(self):
        for gap in range(W.MIN_GAP, W.MAX_GAP + 1):
            tokens = W.tokens_for(gap)
            self.assertTrue(W.MIN_TOKENS <= tokens <= W.MAX_TOKENS)
            self.assertLessEqual(abs(4 * tokens - 7 - gap), 2, gap)
        self.assertEqual((W.tokens_for(W.MIN_GAP), W.tokens_for(W.MAX_GAP)), (W.MIN_TOKENS, W.MAX_TOKENS))

    def test_retry_changes_real_model_inputs_and_preserves_the_boundary_conditions(self):
        from unittest.mock import Mock, patch
        with patch.object(sys, "path", sys.path[:]), patch.dict(sys.modules, {"motionbricks_pose": W}):
            from angelo_agent.motion_worker.motionbricks_worker import Worker as ModelWorker
        subject = ModelWorker()
        subject.session = Mock()
        subject.session.get_outputs.return_value = []
        subject.session.run.side_effect = StopIteration  # Stop just as the request reaches ONNX.
        p, r = _walk_poses(72, turn=.7)
        ctx = dict(positions=p[:4], rotations=r[:4])
        for gap in (W.MIN_GAP, 26, 31, W.MAX_GAP):
            for given in range(1, 5):
                stop = 3 + gap
                target = dict(positions=p[stop:stop + given], rotations=r[stop:stop + given])
                original, _ = W.encode(ctx, target)
                previous = None
                for seed in range(12):
                    with self.assertRaises(StopIteration):
                        subject.generate(dict(context=ctx, target=target, frames=gap, seed=seed))
                    inputs = subject.session.run.call_args.args[1]
                    tokens, used = W.variation(gap, given, seed)
                    self.assertEqual(len(inputs), 7)
                    self.assertEqual(np.flatnonzero(inputs["allowed_pred_num_tokens"]).tolist(),
                                     [tokens - W.MIN_TOKENS])
                    self.assertGreaterEqual(used, min(2, given))
                    self.assertLessEqual(used, given)
                    for key, values in original.items():
                        np.testing.assert_array_equal(inputs[key][:, :4], values[:, :4])
                        if seed == 0:
                            np.testing.assert_array_equal(inputs[key], values)
                    np.testing.assert_array_equal(inputs["local_poses"][:, 4], original["local_poses"][:, 4])
                    self.assertEqual(inputs["has_local_poses"].sum(), 4 + used)
                    if previous is not None:
                        self.assertTrue(any(not np.array_equal(inputs[k], previous[k]) for k in inputs))
                    previous = inputs

    def test_variation_bounds_repeatability_and_default_for_every_gap_length(self):
        for gap in range(W.MIN_GAP, W.MAX_GAP + 1):
            self.assertEqual(W.variation(gap, 4, 0), (W.tokens_for(gap), 4))
            for seed in (*range(20), 2 ** 31 - 1):
                option = W.variation(gap, 4, seed)
                self.assertEqual(option, W.variation(gap, 4, seed))
                self.assertNotEqual(option, W.variation(gap, 4, seed + 1))
                self.assertLessEqual(abs(4 * option[0] - 7 - gap), 4)
                self.assertTrue(W.MIN_TOKENS <= option[0] <= W.MAX_TOKENS)
        for seed in (True, -1, 1.5, None):
            with self.assertRaises(ValueError):
                W.variation(29, 4, seed)

    def test_inputs_are_aligned_to_the_last_context_pose_facing_plus_x(self):
        positions, rotations = _walk_poses(40, turn=1.1)
        context = {"positions": positions[10:14], "rotations": rotations[10:14]}
        target = {"positions": positions[34:36], "rotations": rotations[34:36]}
        inputs, (shift, turn) = W.encode(context, target)
        self.assertEqual(inputs["local_poses"].shape, (1, 8, 29 * 3 + 30 * 6))
        last = inputs["global_root_values"][0, 3]
        self.assertAlmostEqual(float(last[0]), 0.0, places=5)                       # Hips over the origin,
        self.assertAlmostEqual(float(last[2]), 0.0, places=5)
        self.assertAlmostEqual(math.atan2(last[4], last[3]), math.pi / 2, places=4)   # heading +X.
        self.assertEqual(inputs["has_local_poses"][0].tolist(), [1, 1, 1, 1, 1, 1, 0, 0])   # Two targets given.
        self.assertEqual(inputs["has_local_root_values"][0].tolist(), [1, 1, 1, 0, 1, 0, 0, 0])
        speed = float(np.hypot(inputs["local_root_values"][0, 1, 1], inputs["local_root_values"][0, 1, 2]))
        self.assertAlmostEqual(speed, 1.2, places=2)                                  # m/s, as it walks.

    def test_decoding_puts_the_model_frame_back_where_the_character_is(self):
        positions, rotations = _walk_poses(40, turn=-0.7)
        context = {"positions": positions[0:4], "rotations": rotations[0:4]}
        _, (shift, turn) = W.encode(context, {"positions": positions[30:31], "rotations": rotations[30:31]})
        tokens = 8
        motion = np.zeros((1, 64, 5 + 29 * 3 + 30 * 6 + 30 * 3 + 4), np.float32)
        aligned = (positions - shift) @ turn                 # The walk as the model sees it ...
        model_rot = np.einsum("ab,fjbc->fjac", turn.T, np.einsum("fjab,jbc->fjac", rotations, W.SOMA_ORIENT))
        for k in range(32):
            f = min(k, 39)
            motion[0, k, :3] = aligned[f, 0]
            ground = np.array([aligned[f, 0, 0], 0.0, aligned[f, 0, 2]])
            motion[0, k, 5:92] = (aligned[f, 1:] - ground).reshape(-1)
            for j in range(30):
                motion[0, k, 92 + 6 * j:98 + 6 * j] = np.concatenate([model_rot[f, j][:, 0], model_rot[f, j][:, 1]])
        root, rot, _, drift = W.decode(motion, tokens, (shift, turn))   # ... and back.
        self.assertLess(drift, 1e-4)                                           # Positions agree with rotations.
        back = W.forward_kinematics(root, rot)
        self.assertLess(float(np.max(np.abs(back - positions[3:3 + len(root)]))), 1e-4)

    def test_corrected_and_locked_motion_starts_and_ends_exactly_on_the_poses(self):
        positions, rotations = _walk_poses(60)
        noisy = rotations[20:50].copy()
        rng = np.random.default_rng(3)
        for f in range(len(noisy)):
            for j in range(W.J):
                noisy[f, j] = W.exp_rot(rng.normal(0, 0.05, 3)) @ noisy[f, j]
        root = positions[20:50, 0] + rng.normal(0, 0.03, (30, 3))
        start = (positions[20, 0], rotations[20])
        end = (positions[49, 0], rotations[49])
        root2, rot2 = W.correct_endpoints(root, noisy, start, end)
        contacts = np.zeros((30, 4), bool)
        contacts[:12, 0] = contacts[18:, 2] = True
        rot3 = W.lock_feet(root2, rot2, contacts)
        for got in (rot2, rot3):
            pos = W.forward_kinematics(root2, got)
            self.assertLess(float(np.max(np.abs(pos[0] - positions[20]))), 1e-6)
            self.assertLess(float(np.max(np.abs(pos[-1] - positions[49]))), 1e-6)

    def test_a_locked_foot_holds_its_place(self):
        positions, rotations = _walk_poses(40)
        root = positions[:, 0] + np.array([0.0, 0.0, 0.0])
        contacts = np.zeros((40, 4), bool)
        contacts[8:30, 0] = True                     # The left heel "planted" while the walk slides it forward.
        before = W.foot_slide(W.forward_kinematics(root, rotations), contacts)
        after = W.foot_slide(W.forward_kinematics(root, W.lock_feet(root, rotations, contacts)), contacts)
        self.assertGreater(before, 0.2)
        self.assertLess(after, before / 4)


class GuardsHoldToTheHandOver(unittest.TestCase):
    """The In-between's drivers check and takeover scan run at admission, before anything is evaluated in the work
    scene, and again at the hand-over, before the merged action is assigned (2.3.0 hardening r1 MUST 3, SHOULD)."""

    def _method(self, name):
        import ast
        path = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent/job_motion_between.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        runner = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "BetweenRunner")
        method = next(n for n in runner.body if isinstance(n, ast.FunctionDef) and n.name == name)
        return [n.func.id for n in ast.walk(method) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]

    def test_admission_checks_drivers_first(self):
        self.assertIn("refuse", self._method("admit"))

    def test_the_hand_over_checks_again_before_assigning(self):
        calls = self._method("_hand_over")
        self.assertIn("refuse", calls)
        self.assertIn("takes_over", calls)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class CleanupRespectsLeavingTests(unittest.TestCase):
    """Cleanup across a yield in In-between and control-bake generators checks ``timer_jobs.leaving()`` first
    before touching Blender data (``test_native_timer_jobs_scan``)."""

    def setUp(self):
        from blender_stand_in import StandIn
        self._stand_in = StandIn(("job_motion_between", "motion_between_seam", "motion_control_bake", "timer_jobs"))
        self.mods = self._stand_in.__enter__()
        self.addCleanup(self._stand_in.__exit__, None, None, None)

    def test_rig_steps_cleanup_skips_scene_when_leaving_and_restores_otherwise(self):
        from types import SimpleNamespace
        from unittest import mock
        jmb, timer_jobs = self.mods["job_motion_between"], self.mods["timer_jobs"]
        for leaving in (True, False):
            with self.subTest(leaving=leaving):
                frames = []
                teardown = [False]
                scene = SimpleNamespace(frame_current=12, frame_subframe=0.25,
                                        frame_set=lambda frame, subframe=0.0: frames.append((frame, subframe)))

                class GuardedWork:
                    @property
                    def scene(self):
                        if teardown[0]:
                            raise RuntimeError("RNA read on work.scene while leaving")
                        return scene

                runner = object.__new__(jmb.BetweenRunner)
                runner.work = GuardedWork()
                runner.request = {"between": [31, 55]}

                def fake_super_rig(_self):
                    yield 0.0
                    return None

                with mock.patch.object(jmb.MotionRunner, "_rig_steps", fake_super_rig), \
                        mock.patch.object(timer_jobs, "leaving", return_value=leaving):
                    gen = runner._rig_steps()
                    self.assertEqual(next(gen), 0.0)
                    frames.clear()
                    teardown[0] = leaving
                    gen.close()
                self.assertEqual(frames, [] if leaving else [(12, 0.25)])

    def test_clip_steps_replace_cleanup_skips_bpy_when_leaving_and_removes_otherwise(self):
        from types import SimpleNamespace
        from unittest import mock
        jmb, timer_jobs = self.mods["job_motion_between"], self.mods["timer_jobs"]
        for leaving in (True, False):
            with self.subTest(leaving=leaving):
                removed = []
                teardown = [False]
                jmb.bpy.data.actions.remove = lambda action: removed.append(action)
                jmb.bpy.data.collections.new = lambda name: SimpleNamespace(name=name)

                class StagedAction:
                    name = "Generated"

                    @property
                    def users(self):
                        if teardown[0]:
                            raise RuntimeError("RNA read on generated.users while leaving")
                        return 0

                class StagedAnimData:
                    def __init__(self, action):
                        self._action = action

                    @property
                    def action(self):
                        if teardown[0]:
                            raise RuntimeError("RNA read on copy.animation_data.action while leaving")
                        return self._action

                    @action.setter
                    def action(self, value):
                        if teardown[0]:
                            raise RuntimeError("RNA write on copy.animation_data.action while leaving")
                        self._action = value

                class StagedOwner:
                    def __init__(self, anim):
                        self._anim = anim

                    @property
                    def animation_data(self):
                        if teardown[0]:
                            raise RuntimeError("RNA read on copy.animation_data while leaving")
                        return self._anim

                generated = StagedAction()
                copy = StagedOwner(StagedAnimData(generated))
                merged = SimpleNamespace(name="Merged")
                original = SimpleNamespace(name="Orig")
                target = SimpleNamespace(animation_data=SimpleNamespace(action=original, action_slot=None))
                reader = SimpleNamespace(animation_data=SimpleNamespace(action=None, action_slot=None))
                scene = SimpleNamespace(collection=SimpleNamespace(children=SimpleNamespace(link=lambda _c: None)))
                runner = object.__new__(jmb.BetweenRunner)
                runner.work = SimpleNamespace(scene=scene, own=lambda x: x, adopt=lambda x: x)
                runner.target, runner.copy, runner.plan, runner.name = target, copy, None, "Rig"
                runner.request = {"between": [10, 20]}
                runner.reader = lambda: reader

                def fake_build(*_args, **_kwargs):
                    if False:
                        yield
                    return SimpleNamespace()

                def fake_retarget(*_args, **_kwargs):
                    if False:
                        yield
                    return {"action": generated}

                def fake_replace(*_args, **_kwargs):
                    yield "in-replace"
                    return 0, 0.0

                clip = SimpleNamespace(frames=11, contacts=None)
                stubs = {
                    "angelo_agent.motion_clip": SimpleNamespace(build_source_steps=fake_build),
                    "angelo_agent.motion_plant": SimpleNamespace(retarget_planted_steps=fake_retarget),
                    "angelo_agent.motion_checks": SimpleNamespace(),
                    "angelo_agent.motion_world": SimpleNamespace(),
                    "angelo_agent.game_rig": SimpleNamespace(role_map=lambda _o: ({}, {}, {})),
                    "angelo_agent.motion_steps": SimpleNamespace(scaled=lambda gen, *_a: gen),
                    "angelo_agent.motion_between_control": SimpleNamespace(failure_detail=None, sample_times=None,
                                                                           verify_steps=None),
                    "angelo_agent.motion_workspace": SimpleNamespace(remove_collection=lambda _c: None),
                    "angelo_agent.job_motion_apply": SimpleNamespace(stale=lambda _r: False),
                    "angelo_agent.motion_layers": SimpleNamespace(absolute_refused=lambda _t: False,
                                                                  bind_slot=lambda *_a: None),
                }
                with mock.patch.dict(sys.modules, stubs), \
                        mock.patch.object(jmb.safety, "snapshot", return_value={}), \
                        mock.patch.object(jmb.safety, "own_copy", return_value=merged), \
                        mock.patch.object(jmb, "_curves_inside", return_value={}), \
                        mock.patch.object(jmb, "_replace_inside_steps", fake_replace), \
                        mock.patch.object(timer_jobs, "leaving", return_value=leaving):
                    gen = runner._clip_steps({}, clip, 0.0)
                    self.assertIsNone(next(gen))         # yield after collection finally
                    self.assertEqual(next(gen), "in-replace")
                    teardown[0] = leaving
                    gen.close()
                if leaving:
                    self.assertIs(copy._anim._action, generated)
                    self.assertEqual(removed, [])
                else:
                    self.assertIsNone(copy.animation_data.action)
                    self.assertEqual(removed, [generated])

    def test_played_steps_and_bake_steps_cleanup_respect_leaving(self):
        from types import SimpleNamespace
        from unittest import mock
        seam = self.mods["motion_between_seam"]
        bake = self.mods["motion_control_bake"]
        timer_jobs = self.mods["timer_jobs"]
        for leaving in (True, False):
            with self.subTest(module="played_steps", leaving=leaving):
                frames = []
                teardown = [False]
                scene = SimpleNamespace(frame_current=5, frame_subframe=0.5,
                                        frame_set=lambda f, subframe=0.0: frames.append((f, subframe)))

                class GuardedWork:
                    @property
                    def scene(self):
                        if teardown[0]:
                            raise RuntimeError("RNA read on work.scene while leaving")
                        return scene

                rig = SimpleNamespace(evaluated_get=lambda _dg: SimpleNamespace(pose=SimpleNamespace(bones=[])))
                with mock.patch.object(timer_jobs, "leaving", return_value=leaving):
                    gen = seam.played_steps(rig, [10.0, 11.0], GuardedWork())
                    next(gen)
                    frames.clear()
                    teardown[0] = leaving
                    gen.close()
                self.assertEqual(frames, [] if leaving else [(5, 0.5)])
            with self.subTest(module="bake_steps", leaving=leaving):
                frames = []
                teardown = [False]
                scene = SimpleNamespace(frame_current=7, frame_subframe=0.0,
                                        frame_set=lambda f, subframe=0.0: frames.append((f, subframe)))

                class GuardedContext:
                    @property
                    def scene(self):
                        if teardown[0]:
                            raise RuntimeError("RNA read on bpy.context.scene while leaving")
                        return scene

                plan = SimpleNamespace(rig=SimpleNamespace(data=SimpleNamespace(bones={}),
                                                           pose=SimpleNamespace(bones={})),
                                       order=[], offsets={}, follows={})

                def fake_frames(*_args, **_kwargs):
                    yield "mid-bake"

                with mock.patch.object(bake.bpy, "context", GuardedContext()), \
                        mock.patch.object(bake, "_frames_steps", fake_frames), \
                        mock.patch.object(bake.rig_pose_write, "Keys", lambda *_a, **_k: SimpleNamespace()), \
                        mock.patch.object(timer_jobs, "leaving", return_value=leaving):
                    gen = bake.bake_steps(plan, {}, [1, 2])
                    self.assertEqual(next(gen), "mid-bake")
                    teardown[0] = leaving
                    gen.close()
                self.assertEqual(frames, [] if leaving else [(7, 0.0)])


if __name__ == "__main__":
    unittest.main()
