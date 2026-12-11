# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests of the limb twist an In-between hands the motion model (motion_poses.canonical_twist; 2.3.0 lane VM: a
hand-built IK rig's thigh read 55 degrees twisted where its FK twin read none, every joint in the same place, and the
model made another motion of it; 2.4.0 polish P1-1: preserve distal forearm pronation/supination and ramp smoothly over
2..20 degrees with C1 smoothstep so there is no 15-degree discontinuity).

A leg (hip, knee, ankle) and an arm (shoulder, elbow, wrist) in the model's frame (Y up, facing +Z), each bone's
rotation from rest given: a proximal twist about the upper bone's own length that moves no joint comes out the same as
the same pose read without it; distal forearm pronation/supination and shin twist are preserved untouched without
dumping artificial twist into the wrist or ankle; the proximal hinge lies square to the bone and the facing; no joint
moves; a straight limb and a pose with no twist are left as read; the transition from straight to bent ramps smoothly
over 2..20 degrees with no step cliff.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import motion_poses as P  # noqa: E402

JOINTS = ["LeftLeg", "LeftShin", "LeftFoot", "LeftArm", "LeftForeArm", "LeftHand"]
REST = np.array([[0.1, 1.0, 0.0], [0.1, 0.55, 0.0], [0.1, 0.1, 0.0],      # A leg hanging down (-Y).
                 [0.2, 1.4, 0.0], [0.48, 1.4, 0.0], [0.76, 1.4, 0.0]])   # An arm out along +X.


def _about(axis, degrees):
    axis = np.asarray(axis, dtype=float)
    return P._about(axis / np.linalg.norm(axis), math.radians(degrees))


def _pose(knee_deg, elbow_deg, twist=None):
    """(rotations, positions): the knee bent forward (the shin turned about X), the elbow bent forward (the forearm
    turned about -Y), each bone's rotation from rest; ``twist`` {joint: degrees} turns that bone about its own rest
    length afterwards (in its rest frame: no joint moves)."""
    rot = np.array([np.eye(3)] * len(JOINTS))
    rot[1] = _about((1, 0, 0), knee_deg)
    rot[4] = _about((0, -1, 0), elbow_deg)
    for joint, degrees in (twist or {}).items():
        i = JOINTS.index(joint)
        child = REST[i + 1] - REST[i]
        rot[i] = rot[i] @ _about(child, degrees)
    pos = REST.copy()
    pos[2] = pos[1] + rot[1] @ (REST[2] - REST[1])
    pos[5] = pos[4] + rot[4] @ (REST[5] - REST[4])
    return rot, pos


def _angle(a, b):
    return math.degrees(math.acos(max(-1.0, min(1.0, (np.trace(a @ b.T) - 1.0) / 2.0))))


class CanonicalTwist(unittest.TestCase):
    def test_a_twist_that_moves_no_joint_comes_out_as_the_untwisted_pose(self):
        plain, _ = _pose(30, 40)
        twisted, pos = _pose(30, 40, {"LeftLeg": 55, "LeftShin": -35})
        out = P.canonical_twist(JOINTS, REST, twisted, pos)
        canonical = P.canonical_twist(JOINTS, REST, plain, pos)
        self.assertLess(_angle(out[0], canonical[0]), 0.01, "LeftLeg proximal twist stripped")
        self.assertLess(_angle(out[1], twisted[1]), 1e-6, "LeftShin distal twist preserved")

    def test_held_out_an_arm_and_a_large_twist(self):
        plain, _ = _pose(30, 40)
        twisted, pos = _pose(30, 40, {"LeftArm": 120, "LeftForeArm": -60})
        out = P.canonical_twist(JOINTS, REST, twisted, pos)
        canonical = P.canonical_twist(JOINTS, REST, plain, pos)
        self.assertLess(_angle(out[3], canonical[3]), 0.01, "LeftArm proximal twist stripped")
        self.assertLess(_angle(out[4], twisted[4]), 1e-6, "LeftForeArm pronation/supination preserved")

    def test_forearm_pronation_preserved_without_wrist_twist(self):
        # 85-degree supinated forearm with 0-degree local wrist twist must NOT lose supination or twist the wrist.
        rot, pos = _pose(30, 60, {"LeftForeArm": 85.0})
        rot[5] = rot[4].copy()   # Hand inherits forearm rotation: 0 deg local wrist twist.
        out = P.canonical_twist(JOINTS, REST, rot, pos)
        self.assertLess(_angle(out[4], rot[4]), 1e-6, "ForeArm supination untouched")
        wrist_after = out[4].T @ out[5]
        self.assertLess(_angle(wrist_after, np.eye(3)), 1e-6, "No artificial twist dumped into Hand")

    def test_the_hinge_lies_square_to_bone_and_facing_on_one_side(self):
        rot, pos = _pose(30, 40, {"LeftLeg": 70})
        out = P.canonical_twist(JOINTS, REST, rot, pos)
        hinge = np.cross(pos[1] - pos[0], pos[2] - pos[1])
        hinge /= np.linalg.norm(hinge)
        along = (REST[1] - REST[0]) / np.linalg.norm(REST[1] - REST[0])
        square = np.cross(along, P.FORWARD)
        square /= np.linalg.norm(square)
        seen = out[0].T @ hinge
        self.assertAlmostEqual(float(seen.dot(square)), -1.0, places=5)

    def test_no_joint_moves_and_untwisted_or_straight_limbs_are_left_as_read(self):
        rot, pos = _pose(30, 40)
        out = P.canonical_twist(JOINTS, REST, rot, pos)
        for i in range(len(JOINTS)):   # No twist: the hinge already lies square, nothing turns.
            self.assertLess(_angle(out[i], rot[i]), 1e-6)
        for i, child in ((0, 1), (1, 2), (3, 4), (4, 5)):   # Every bone still points where it did.
            along = REST[child] - REST[i]
            np.testing.assert_allclose(out[i] @ along, rot[i] @ along, atol=1e-9)
        straight, spos = _pose(0, 0.5, {"LeftLeg": 40, "LeftArm": 40})   # Bent less than 2 degrees: no hinge.
        kept = P.canonical_twist(JOINTS, REST, straight, spos)
        for i in (0, 1, 3, 4):
            self.assertLess(_angle(kept[i], straight[i]), 1e-9)

    def test_smooth_c1_ramp_without_discontinuity(self):
        # Below 2 degrees (1.5 deg): left as read, even with twist.
        below_two, pos_15 = _pose(1.5, 1.5, {"LeftLeg": 40, "LeftArm": 40})
        out_15 = P.canonical_twist(JOINTS, REST, below_two, pos_15)
        for i in (0, 1, 3, 4):
            self.assertLess(_angle(out_15[i], below_two[i]), 1e-9, JOINTS[i])
        # Externally rotated 110 degrees: smooth C1 monotonic ramp across 2..20 deg with no 15-deg cliff!
        turns = {}
        for bend_deg in (1.5, 5.0, 14.0, 16.0, 20.0, 30.0):
            rot, pos = _pose(30.0, bend_deg, {"LeftArm": 110.0})
            out = P.canonical_twist(JOINTS, REST, rot, pos)
            turns[bend_deg] = _angle(out[3], rot[3])
        self.assertLess(turns[1.5], 1e-6)
        self.assertLess(turns[1.5], turns[5.0])
        self.assertLess(turns[5.0], turns[14.0])
        self.assertLess(turns[14.0], turns[16.0])
        self.assertLess(turns[16.0], turns[20.0])
        self.assertLess(abs(turns[16.0] - turns[14.0]), 25.0, f"no cliff across 15 deg: {turns}")
        self.assertAlmostEqual(turns[20.0], 110.0, places=3)
        self.assertAlmostEqual(turns[30.0], 110.0, places=3)
        # At/past BENT_DEG (20 deg): reaches full canonical alignment even from 140 deg proximal twist.
        past_plain, past_pos = _pose(22.0, 22.0)
        past_twisted, _ = _pose(22.0, 22.0, {"LeftLeg": 140.0, "LeftArm": -140.0})
        out_past = P.canonical_twist(JOINTS, REST, past_twisted, past_pos)
        for i in (0, 3):
            self.assertLess(_angle(out_past[i], past_plain[i]), 0.01, JOINTS[i])

    def test_zero_length_segments_are_guarded_and_finite(self):
        rot, pos = _pose(30, 40, {"LeftLeg": 45})
        pos[1] = pos[0].copy()   # Collapsed upper leg segment.
        pos[5] = pos[4].copy()   # Collapsed lower arm segment.
        out = P.canonical_twist(JOINTS, REST, rot, pos)
        self.assertTrue(np.all(np.isfinite(out)))
        for i in (0, 1, 3, 4):
            self.assertLess(_angle(out[i], rot[i]), 1e-9, JOINTS[i])


if __name__ == "__main__":
    unittest.main()
