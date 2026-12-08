# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests of the limb twist an In-between hands the motion model (motion_poses.canonical_twist; 2.3.0 lane VM: a
hand-built IK rig's thigh read 55 degrees twisted where its FK twin read none, every joint in the same place, and the
model made another motion of it).

A leg (hip, knee, ankle) and an arm (shoulder, elbow, wrist) in the model's frame (Y up, facing +Z), each bone's
rotation from rest given: a twist about a bone's own length that moves no joint comes out the same as the same pose
read without it; the hinge then lies square to the bone and the facing; the upper and lower bone take one side; no
joint moves; a straight limb and a pose with no twist are left as read; held out: an arm (the change was developed on
legs) and a twist of 120 degrees.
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
        for i in (0, 1):
            self.assertLess(_angle(out[i], canonical[i]), 0.01, JOINTS[i])

    def test_held_out_an_arm_and_a_large_twist(self):
        plain, _ = _pose(30, 40)
        twisted, pos = _pose(30, 40, {"LeftArm": 120, "LeftForeArm": -60})
        out = P.canonical_twist(JOINTS, REST, twisted, pos)
        canonical = P.canonical_twist(JOINTS, REST, plain, pos)
        for i in (3, 4):
            self.assertLess(_angle(out[i], canonical[i]), 0.01, JOINTS[i])

    def test_the_hinge_lies_square_to_bone_and_facing_on_one_side(self):
        rot, pos = _pose(30, 40, {"LeftLeg": 70})
        out = P.canonical_twist(JOINTS, REST, rot, pos)
        hinge = np.cross(pos[1] - pos[0], pos[2] - pos[1])
        hinge /= np.linalg.norm(hinge)
        sides = []
        for i, child in ((0, 1), (1, 2)):
            along = (REST[child] - REST[i]) / np.linalg.norm(REST[child] - REST[i])
            square = np.cross(along, P.FORWARD)
            square /= np.linalg.norm(square)
            seen = out[i].T @ hinge
            self.assertAlmostEqual(abs(float(seen.dot(square))), 1.0, places=5)
            sides.append(np.sign(seen.dot(square)))
        self.assertEqual(sides[0], sides[1])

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

    def test_both_sides_of_two_and_fifteen_degree_decisions_and_hyperextension(self):
        # Below 2 degrees (1.5 deg): left as read, even with twist.
        below_two, pos_15 = _pose(1.5, 1.5, {"LeftLeg": 40, "LeftArm": 40})
        out_15 = P.canonical_twist(JOINTS, REST, below_two, pos_15)
        for i in (0, 1, 3, 4):
            self.assertLess(_angle(out_15[i], below_two[i]), 1e-9, JOINTS[i])
        # Above 2 degrees, below 15 degrees (3 deg forward, 5 deg slight hyperextension, 14 deg hyperextension):
        # takes the upper bone's nearer side rather than forcing the canonical bend side (no 180-degree axial flip).
        for knee_deg in (3.0, -5.0, -14.0):
            rot, pos = _pose(knee_deg, 5.0)
            out = P.canonical_twist(JOINTS, REST, rot, pos)
            self.assertLess(_angle(out[0], rot[0]), 1e-5, f"knee={knee_deg}")
            self.assertLess(_angle(out[1], rot[1]), 1e-5, f"shin={knee_deg}")
        # At 5 deg hyperextension with 30 deg thigh twist: removes the 30 deg twist without flipping 180 deg.
        hyper_plain, hyper_pos = _pose(-5.0, 5.0)
        hyper_twisted, _ = _pose(-5.0, 5.0, {"LeftLeg": 30.0, "LeftShin": -20.0})
        out_hyper = P.canonical_twist(JOINTS, REST, hyper_twisted, hyper_pos)
        self.assertLess(_angle(out_hyper[0], hyper_plain[0]), 0.01)
        self.assertLess(_angle(out_hyper[1], hyper_plain[1]), 0.01)
        # Past 15 degrees (16 deg): forces the canonical bend side (even from a 16 deg hyperextended knee or 120 deg
        # thigh twist).
        past_plain, past_pos = _pose(16.0, 16.0)
        past_twisted, _ = _pose(16.0, 16.0, {"LeftLeg": 140.0, "LeftArm": -140.0})
        out_past = P.canonical_twist(JOINTS, REST, past_twisted, past_pos)
        for i in (0, 1, 3, 4):
            self.assertLess(_angle(out_past[i], past_plain[i]), 0.01, JOINTS[i])
        back_16, back_pos = _pose(-16.0, 16.0)
        out_back_16 = P.canonical_twist(JOINTS, REST, back_16, back_pos)
        self.assertGreater(_angle(out_back_16[0], back_16[0]), 179.0)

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
