# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host regression tests for v2.4.0 humanoid motion/retargeting polish (P0-1, P0-4, P1-1, P1-4)."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import importlib.util
import math
import sys
from types import SimpleNamespace
import unittest
from pathlib import Path

import numpy as np

ADDON_ROOT = Path(__file__).resolve().parents[3] / "scripts/addons_core"
sys.path.insert(0, str(ADDON_ROOT))

from angelo_agent import motion_clip, motion_poses, skeleton_roles  # noqa: E402


def _load_motionbricks_pose():
    path = ADDON_ROOT / "angelo_agent/motion_worker/motionbricks_pose.py"
    spec = importlib.util.spec_from_file_location("motionbricks_pose_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rot(axis, deg):
    a = np.asarray(axis, dtype=float)
    a = a / np.linalg.norm(a)
    rad = math.radians(deg)
    c, s = math.cos(rad), math.sin(rad)
    t = 1.0 - c
    x, y, z = a
    return np.array([
        [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
        [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
        [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
    ])


def _make_rig_view(heads, tails, parents):
    n = len(parents)
    children = [[] for _ in range(n)]
    for i, p in enumerate(parents):
        if p >= 0:
            children[p].append(i)

    def subtree(root):
        out, stack = [], [root]
        while stack:
            cur = stack.pop()
            out.append(cur)
            stack.extend(children[cur])
        return out

    rig = SimpleNamespace(heads=np.asarray(heads, dtype=float), tails=np.asarray(tails, dtype=float))
    view = SimpleNamespace(bones=list(range(n)), children=children, parent=list(parents), subtree=subtree)
    return rig, view


class MotionPolishHostRegressions(unittest.TestCase):
    def test_p0_1_head_leaf_accessories_do_not_pitch_head_tail(self):
        # SOMA-style Head with Neck parent and 3 leaf accessories: Jaw (+Z, -Y) and LeftEye/RightEye (+Z, +Y).
        parents = [-1, 0, 1, 1, 1]
        rest = np.array([
            [0.0, 1.45, 0.0],
            [0.0, 1.56, 0.0],
            [0.0, 1.52, 0.09],
            [0.03, 1.62, 0.08],
            [-0.03, 1.62, 0.08],
        ])
        tails = rest + np.array([[0.0, 0.11, 0.0]] * len(parents))
        rig, view = _make_rig_view(rest, tails, parents)
        ends = skeleton_roles.joint_ends(rig, view)
        head_dir = ends[1] - rest[1]
        head_dir /= np.linalg.norm(head_dir)
        neck_dir = rest[1] - rest[0]
        neck_dir /= np.linalg.norm(neck_dir)
        # Head tail must stay collinear with Neck->Head (0 deg pitch), NOT pulled +54 deg forward by Jaw/Eyes!
        angle_deg = math.degrees(math.acos(max(-1.0, min(1.0, float(head_dir.dot(neck_dir))))))
        self.assertLess(angle_deg, 1.0, f"Head tail pitched {angle_deg:.2f} deg off Neck->Head")
        # motion_clip._tail_children rejects off-axis leaf accessories on Head too!
        offsets = np.array([rest[i] - rest[parents[i]] if parents[i] >= 0 else np.zeros(3) for i in range(len(parents))])
        clip_stub = SimpleNamespace(parents=parents, offsets=offsets)
        children_map = {i: list(view.children[i]) for i in range(len(parents))}
        self.assertEqual(motion_clip._tail_children(clip_stub, 1, children_map), [])

    def test_p0_1_hand_picks_aligned_middle_finger_over_thumb(self):
        # 30-joint SOMA Hand with only ThumbEnd (angled ~40 deg) and MiddleEnd (collinear with forearm).
        parents = [-1, 0, 1, 1]
        rest = np.array([
            [0.40, 1.40, 0.0],
            [0.65, 1.40, 0.0],
            [0.72, 1.36, 0.06],
            [0.80, 1.40, 0.0],
        ])
        tails = rest + np.array([[0.15, 0.0, 0.0]] * len(parents))
        rig, view = _make_rig_view(rest, tails, parents)
        ends = skeleton_roles.joint_ends(rig, view)
        hand_dir = ends[1] - rest[1]
        hand_dir /= np.linalg.norm(hand_dir)
        forearm_dir = rest[1] - rest[0]
        forearm_dir /= np.linalg.norm(forearm_dir)
        angle_deg = math.degrees(math.acos(max(-1.0, min(1.0, float(hand_dir.dot(forearm_dir))))))
        self.assertLess(angle_deg, 1.0, f"Hand tail drooped {angle_deg:.2f} deg toward ThumbEnd")

        # motion_clip._tail_children matches the same leaf-alignment rule.
        offsets = np.array([rest[i] - rest[parents[i]] if parents[i] >= 0 else np.zeros(3) for i in range(len(parents))])
        clip_stub = SimpleNamespace(parents=parents, offsets=offsets)
        children_map = {i: list(view.children[i]) for i in range(len(parents))}
        kids = motion_clip._tail_children(clip_stub, 1, children_map)
        self.assertEqual(kids, [3])

    def test_p0_4_clip_contact_runs_and_fps_invariant_fallback(self):
        # Verify clip_contact_runs + FPS-invariant contacts + C1 smoothstep _ramp_shifts with lightweight Vector stub.
        import types
        class _Vec:
            def __init__(self, vals=(0.0, 0.0, 0.0)):
                self.x, self.y, self.z = float(vals[0]), float(vals[1]), float(vals[2])
            @property
            def xy(self):
                return SimpleNamespace(length=math.hypot(self.x, self.y))
            def __sub__(self, o):
                return _Vec((self.x - o.x, self.y - o.y, self.z - o.z))
            def __add__(self, o):
                return _Vec((self.x + o.x, self.y + o.y, self.z + o.z))
            def __mul__(self, s):
                return _Vec((self.x * s, self.y * s, self.z * s))
            def copy(self):
                return _Vec((self.x, self.y, self.z))

        had_mu = "mathutils" in sys.modules
        if not had_mu:
            stub = types.ModuleType("mathutils")
            stub.Vector = _Vec
            sys.modules["mathutils"] = stub
        try:
            from angelo_agent import retarget_feet
            meta = {"fps": 30.0, "scene_fps": 60.0, "start": 1, "frames": 30,
                    "joints": {"LeftFoot": [[0, 9], [20, 29]]}}
            runs = retarget_feet.clip_contact_runs(meta, "LeftFoot", list(range(1, 61)))
            self.assertEqual(len(runs), 2)
            self.assertEqual(runs[0][0], 1)
            self.assertGreaterEqual(len(runs[0]), 18)

            # FPS-invariant kinematic fallback: 0.05 m/s crawl planted at both 24 fps and 60 fps,
            # while airborne foot (+0.4 m above floor) is NEVER falsely planted!
            V = sys.modules["mathutils"].Vector
            pos_24 = {f: V((0.05 * f / 24.0, 0.0, 0.05)) for f in range(1, 25)}
            pos_60 = {f: V((0.05 * f / 60.0, 0.0, 0.05)) for f in range(1, 61)}
            pos_air = {f: V((0.0, 0.0, 0.45)) for f in range(1, 31)}
            self.assertEqual(len(retarget_feet.contacts(pos_24, 1.7, 0.0, list(pos_24), fps=24.0, rest_z=0.05)), 1)
            self.assertEqual(len(retarget_feet.contacts(pos_60, 1.7, 0.0, list(pos_60), fps=60.0, rest_z=0.05)), 1)
            self.assertEqual(retarget_feet.contacts(pos_air, 1.7, 0.0, list(pos_air), fps=30.0, rest_z=0.05), [])

            # C1 smoothstep boundary ramp eases planted shift smoothly into unplanted neighbors.
            shifts = {f: V((0.10, 0.0, 0.0)) for f in range(1, 11)}
            ramped = retarget_feet._ramp_shifts(shifts, list(range(1, 21)), ramp=4)
            self.assertAlmostEqual(ramped[10].x, 0.10, places=6)
            self.assertTrue(0.08 < ramped[11].x < 0.095, f"smooth C1 start expected, got {ramped[11].x}")
            self.assertAlmostEqual(ramped[12].x, 0.0648, places=3)
            self.assertNotIn(15, ramped)
        finally:
            if not had_mu:
                sys.modules.pop("angelo_agent.retarget_feet", None)
                sys.modules.pop("mathutils", None)

    def test_p1_1_canonical_twist_preserves_forearm_pronation_and_ramps_smoothly(self):
        mb = _load_motionbricks_pose()
        idx = {n: i for i, n in enumerate(mb.JOINTS)}
        rest = mb.SOMA_REST.copy()
        local = np.tile(np.eye(3), (mb.J, 1, 1))
        local[idx["RightArm"]] = _rot([0, 0, 1], -35.0)
        local[idx["RightForeArm"]] = _rot([0, 1, 0], 60.0) @ _rot([-1, 0, 0], 85.0)
        local[idx["RightHand"]] = np.eye(3)
        rot_w = np.zeros((mb.J, 3, 3))
        for j in range(mb.J):
            p = mb.PARENTS[j]
            rot_w[j] = local[j] if p < 0 else rot_w[p] @ local[j]
        pos_w = mb.forward_kinematics(rest[0:1], rot_w[None])[0]
        canon = motion_poses.canonical_twist(list(mb.JOINTS), rest, rot_w, pos_w)
        fa_diff = math.degrees(np.linalg.norm(mb.log_rot(rot_w[idx["RightForeArm"]].T @ canon[idx["RightForeArm"]])))
        wrist_after = math.degrees(np.linalg.norm(mb.log_rot(canon[idx["RightForeArm"]].T @ canon[idx["RightHand"]])))
        self.assertLess(fa_diff, 1e-4, "ForeArm pronation/supination must not be stripped")
        self.assertLess(wrist_after, 1e-4, "Wrist must not receive injected axial twist")

    def test_p1_4_lock_feet_toe_only_pushoff_and_child_toe_propagation(self):
        mb = _load_motionbricks_pose()
        idx = {n: i for i, n in enumerate(mb.JOINTS)}
        t_len = 30
        root = np.tile(mb.SOMA_REST[0], (t_len, 1))
        rot_w = np.zeros((t_len, mb.J, 3, 3))
        contacts = np.zeros((t_len, 4), dtype=bool)
        for f in range(t_len):
            u = f / (t_len - 1)
            root[f, 2] = 0.45 * u
            loc = np.tile(np.eye(3), (mb.J, 1, 1))
            loc[idx["LeftLeg"]] = _rot([1, 0, 0], -10.0 + 25.0 * u)
            loc[idx["LeftShin"]] = _rot([1, 0, 0], 15.0 + 15.0 * u)
            loc[idx["LeftFoot"]] = _rot([1, 0, 0], -5.0 - 30.0 * u)
            loc[idx["LeftToeBase"]] = _rot([1, 0, 0], 20.0 * u)
            for j in range(mb.J):
                p = mb.PARENTS[j]
                rot_w[f, j] = loc[j] if p < 0 else rot_w[f, p] @ loc[j]
            contacts[f, 0] = 2 <= f <= 12      # Ankle + toe stance
            contacts[f, 1] = 2 <= f <= 22      # Toe-only push-off on 13..22!
            contacts[f, 2] = 15 <= f <= 26
            contacts[f, 3] = 15 <= f <= 26
        pos_before = mb.forward_kinematics(root, rot_w)
        raw_slide = mb.foot_slide(pos_before, contacts)
        locked = mb.lock_feet(root, rot_w, contacts)
        pos_after = mb.forward_kinematics(root, locked)
        locked_slide = mb.foot_slide(pos_after, contacts)
        self.assertGreater(raw_slide, 0.10)
        self.assertLess(locked_slide, 0.02, f"Toe-only push-off must stay locked (got {locked_slide*100:.2f} cm)")
        # Local LeftFoot -> LeftToeBase angle must be preserved on ankle-planted frames (child toe propagation).
        max_toe_err = 0.0
        for f in range(2, 13):
            before_deg = math.degrees(np.linalg.norm(mb.log_rot(rot_w[f, idx["LeftFoot"]].T @ rot_w[f, idx["LeftToeBase"]])))
            after_deg = math.degrees(np.linalg.norm(mb.log_rot(locked[f, idx["LeftFoot"]].T @ locked[f, idx["LeftToeBase"]])))
            max_toe_err = max(max_toe_err, abs(after_deg - before_deg))
        self.assertLess(max_toe_err, 0.1, f"Child toe rotation distorted by {max_toe_err:.2f} deg")


if __name__ == "__main__":
    unittest.main()
