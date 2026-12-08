# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Twist limits as plain data (``twist_limits``; doc/angelo/rigging.rst, "Twist limits").

The auto-rig's joints were bounded in swing only (the gap RG4 of the 2.2.0 add-on comparison): a forearm or neck could
turn about its own length any amount. These check the math every caller (Pose Body, Retarget, Rig from Markers) shares:

* **Swing-twist**: the twist read from a rotation is the twist that built it, whatever the swing (up to a right angle
  each way, seeded); setting a twist never moves where the bone points.
* **Clamp**: a bone past its range is turned back onto the range's edge and keeps pointing where it did; a bone within
  its range is untouched to the last bit; a kept bone is never changed and is named when past its range; a parent
  turned back hands nothing to its children (their rotations in the armature stay); a bone that follows its parent
  moves with it and is only checked; the half-turn seam: one pose goes to the nearer end, a bake stays at the end it
  reached, a far rest's range is read on its own side.
* **The forearm's rest**: palms down or toward the thighs is neutral, palms forward is a supination of a right angle,
  palms back a pronation, on both sides, whatever way the character faces and in T or A pose; a bent elbow's reading
  does not change when the whole arm turns about the upper arm; turning the bone by its range's sign moves the thumb
  the anatomical way (checked against the geometry, not restated); the rest pose always lies inside a range; with no
  neutral shown the range is the whole arc, holding every shifted one.

Held out from development: the A pose at 50 degrees, the character facing +X and +Y, the randomised clamp cases (seed
fixed so a failure repeats).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import twist_limits as tl  # noqa: E402
from angelo_agent.body_ik_limits import axis_angle, conj, qmul, rotate  # noqa: E402

Y = (0.0, 1.0, 0.0)


def unit(v):
    n = math.sqrt(sum(x * x for x in v))
    return tuple(x / n for x in v)


def close(a, b, tol=1e-9):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def same_rotation(a, b, tol=1e-9):
    return close(a, b, tol) or close(a, tuple(-x for x in b), tol)


def swing(rng, most=math.pi / 2):
    """A rotation about an axis square to Y."""
    phi = rng.uniform(0.0, 2.0 * math.pi)
    return axis_angle((math.cos(phi), 0.0, math.sin(phi)), rng.uniform(-most, most))


class SwingTwist(unittest.TestCase):
    def test_twist_read_back(self):
        rng = random.Random(20261130)
        for _ in range(500):
            theta = rng.uniform(-3.0, 3.0)
            q = qmul(swing(rng), axis_angle(Y, theta))
            self.assertAlmostEqual(tl.twist_angle(q), theta, places=9)

    def test_setting_twist_keeps_direction(self):
        rng = random.Random(7)
        for _ in range(300):
            q = qmul(swing(rng), axis_angle(Y, rng.uniform(-3.0, 3.0)))
            theta = rng.uniform(-3.0, 3.0)
            r = tl.with_twist(q, theta)
            self.assertTrue(close(rotate(q, Y), rotate(r, Y)), "the bone points where it did")
            self.assertAlmostEqual(tl.twist_angle(r), theta, places=9)


def chain(rng, twists, rest_rel=None):
    """Three roles in a line (Upper, Lower, End) with seeded swings and the given twists (radians), as armature
    rotations; returns (order, parent, rest_rel, rotation)."""
    order = ["Upper", "Lower", "End"]
    parent = {"Upper": None, "Lower": "Upper", "End": "Lower"}
    rest_rel = rest_rel or {"Lower": axis_angle(unit((0.3, 0.2, 1.0)), 0.4), "End": axis_angle((1.0, 0.0, 0.0), 0.2)}
    rotation = {"Upper": qmul(swing(rng), axis_angle(Y, 0.3))}
    for role in ("Lower", "End"):
        local = qmul(swing(rng, 1.2), axis_angle(Y, twists[role]))
        rotation[role] = qmul(qmul(rotation[parent[role]], rest_rel[role]), local)
    return order, parent, rest_rel, rotation


def local_twist(parent, rest_rel, rotation, role):
    return tl.twist_angle(qmul(conj(qmul(rotation[parent[role]], rest_rel[role])), rotation[role]))


class Clamp(unittest.TestCase):
    def test_past_range_turns_back_to_edge_and_keeps_direction(self):
        rng = random.Random(11)
        for _ in range(100):
            order, parent, rest_rel, rotation = chain(rng, {"Lower": rng.uniform(1.0, 2.5), "End": 0.1})
            before = dict(rotation)
            held = tl.clamp(order, parent, rest_rel, rotation, {"Lower": (-0.5, 0.8)})
            self.assertEqual(held, ["Lower"])
            self.assertAlmostEqual(local_twist(parent, rest_rel, rotation, "Lower"), 0.8, places=9)
            self.assertTrue(close(rotate(before["Lower"], Y), rotate(rotation["Lower"], Y)))
            self.assertTrue(same_rotation(before["End"], rotation["End"]), "the child keeps its rotation")

    def test_within_range_untouched(self):
        rng = random.Random(12)
        for _ in range(100):
            order, parent, rest_rel, rotation = chain(rng, {"Lower": rng.uniform(-0.4, 0.7), "End": 0.0})
            before = dict(rotation)
            self.assertEqual(tl.clamp(order, parent, rest_rel, rotation, {"Lower": (-0.5, 0.8)}), [])
            self.assertEqual(before, rotation)

    def test_kept_role_unchanged(self):
        order, parent, rest_rel, rotation = chain(random.Random(3), {"Lower": 2.0, "End": 0.0})
        before = dict(rotation)
        self.assertEqual(tl.clamp(order, parent, rest_rel, rotation, {"Lower": (-0.5, 0.5)}, keep={"Lower"}), [])
        self.assertEqual(before, rotation)

def facing_frame(facing):
    """(forward, left, up) for a character facing ``facing`` (a horizontal unit vector), Z up."""
    up = (0.0, 0.0, 1.0)
    left = unit((up[1] * facing[2] - up[2] * facing[1], up[2] * facing[0] - up[0] * facing[2],
                 up[0] * facing[1] - up[1] * facing[0]))
    return facing, left, up


def combo(a, b, c, x, y, z):
    return tuple(a[i] * x + b[i] * y + c[i] * z for i in range(3))


def arm(side, facing, droop_deg):
    """The forearm's distal direction for an arm out to ``side``, lowered ``droop_deg`` from horizontal (0: T pose)."""
    f, left, up = facing_frame(facing)
    out = left if side == "Left" else tuple(-x for x in left)
    d = math.radians(droop_deg)
    return unit(combo(out, up, f, math.cos(d), -math.sin(d), 0.0))


def thumb_for(side, facing, distal, supination):
    """The thumb's side of the palm for a forearm ``supination`` radians from neutral (thumb forward)."""
    f, _, _ = facing_frame(facing)
    sign = 1.0 if side == "Left" else -1.0
    # Supination turns the thumb from forward toward side * (forward x distal) (module doc of twist_limits).
    u = tuple(sign * c for c in (f[1] * distal[2] - f[2] * distal[1], f[2] * distal[0] - f[0] * distal[2],
                                 f[0] * distal[1] - f[1] * distal[0]))
    return combo(f, u, (0.0, 0.0, 0.0), math.cos(supination), math.sin(supination), 0.0)


FACINGS = ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))   # Blender's default, and two held out.
DROOPS = (0.0, 50.0, 85.0)   # T pose, A pose (held out), arms down.


class ForearmRest(unittest.TestCase):
    def test_anatomical_cases(self):
        f, left, up = facing_frame((0.0, -1.0, 0.0))
        # T pose, left arm out to +X: palms down, thumb forward; palms forward, thumb up; palms back, thumb down.
        d = arm("Left", (0.0, -1.0, 0.0), 0.0)
        self.assertAlmostEqual(tl.rest_supination("Left", d, f, f), 0.0, places=9)
        self.assertAlmostEqual(tl.rest_supination("Left", d, f, up), math.pi / 2, places=9)
        self.assertAlmostEqual(tl.rest_supination("Left", d, f, (0.0, 0.0, -1.0)), -math.pi / 2, places=9)
        d = arm("Right", (0.0, -1.0, 0.0), 0.0)
        self.assertAlmostEqual(tl.rest_supination("Right", d, f, up), math.pi / 2, places=9)
        # Arms down: palms toward the thighs (thumb forward) is neutral; palms forward turns the thumb outward.
        d = arm("Left", (0.0, -1.0, 0.0), 90.0)
        self.assertAlmostEqual(tl.rest_supination("Left", d, f, f), 0.0, places=9)
        self.assertAlmostEqual(tl.rest_supination("Left", d, f, left), math.pi / 2, places=6)

    def test_every_facing_side_and_pose(self):
        for facing in FACINGS:
            for droop in DROOPS:
                for side in ("Left", "Right"):
                    d = arm(side, facing, droop)
                    for sup in (-1.2, -0.5, 0.0, 0.4, math.pi / 2):
                        got = tl.rest_supination(side, d, facing, thumb_for(side, facing, d, sup))
                        self.assertAlmostEqual(got, sup, places=9, msg=(facing, droop, side, sup))

    def test_range_sign_matches_geometry(self):
        """A positive turn about the bone's Y moves the thumb toward pronation exactly when the range's high end is
        the pronation side, for a bone pointing along the forearm and for one pointing back up it."""
        eps = 1e-3
        for facing in FACINGS:
            for droop in DROOPS:
                for side in ("Left", "Right"):
                    d = arm(side, facing, droop)
                    thumb = thumb_for(side, facing, d, 0.0)
                    for bone_y in (d, tuple(-x for x in d)):
                        turned = rotate(axis_angle(bone_y, eps), thumb)
                        moved = tl.rest_supination(side, d, facing, turned)   # Negative: toward pronation.
                        low, high = tl.forearm_range(side, math.radians(30.0), bone_y, d)
                        # Rest 30 degrees supinated: pronation has 110 left, supination 50.
                        pron_end = high if moved < 0.0 else -low
                        sup_end = -low if moved < 0.0 else high
                        self.assertAlmostEqual(math.degrees(pron_end), 110.0, places=6)
                        self.assertAlmostEqual(math.degrees(sup_end), 50.0, places=6)

    def test_bent_elbow_neutral_ignores_the_upper_arms_turn(self):
        """Neutral read from the elbow's flexion plane: turning the whole arm about the upper arm (forearm, hand and
        elbow bend together) changes nothing; a straight elbow's reading is uncertain and its range covers both."""
        rng = random.Random(5)
        for side in ("Left", "Right"):
            for _ in range(50):
                upper_dir = unit((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1)))
                bend = rng.uniform(0.4, 2.0)
                perp = unit((upper_dir[1], -upper_dir[0], 0.0)) if abs(upper_dir[2]) < 0.9 else (1.0, 0.0, 0.0)
                forearm = rotate(axis_angle(perp, bend), upper_dir)   # The elbow bent ``bend`` about ``perp``.
                back = tuple(-x for x in upper_dir)
                n = unit(tuple(b - forearm[i] * sum(p * q for p, q in zip(back, forearm)) for i, b in enumerate(back)))
                sup = rng.uniform(-1.2, 1.2)
                thumb = rotate(axis_angle(forearm, -sup if side == "Left" else sup), n)
                # The whole arm turned about the upper arm: forearm, neutral and thumb turn alike; the reading stays.
                spin = axis_angle(upper_dir, rng.uniform(-3, 3))
                got = tl.rest_supination(side, rotate(spin, forearm), rotate(spin, back), rotate(spin, thumb))
                self.assertAlmostEqual(got, sup, places=9)
        low, high = tl.unclear_range()   # No neutral shown: the whole arc each way, whatever the split.
        for rest in (-1.39, -0.7, 0.0, 0.7, 1.39):   # Any rest a forearm can hold (within its 80 degrees each way).
            for side in ("Left", "Right"):
                a, b = tl.forearm_range(side, rest, Y, Y)
                self.assertTrue(low <= a and b <= high)

    def test_a_far_rest_keeps_its_range_past_the_seam(self):
        """A rest read 150 degrees supinated (a bent elbow's reading) keeps pronation's 230 degrees from rest; a twist
        read on the far side of the seam is read on the range's side."""
        low, high = tl.forearm_range("Right", math.radians(150.0), Y, Y)   # Right: supination is +Y.
        self.assertAlmostEqual(math.degrees(low), -230.0, places=6)
        self.assertAlmostEqual(math.degrees(high), 0.0, places=6)
        rep, held = tl.hold(math.radians(170.0), low, high)   # 170 is -190 on the range's side: inside.
        self.assertAlmostEqual(math.degrees(held), -190.0, places=6)

    def test_rest_always_inside(self):
        for rest in (-3.0, -2.0, -1.4, 0.0, 1.4, 2.0, 3.0):
            for side in ("Left", "Right"):
                low, high = tl.forearm_range(side, rest, Y, Y)
                self.assertLessEqual(low, 0.0)
                self.assertGreaterEqual(high, 0.0)
                self.assertLess(high - low, 2 * math.pi)   # Short of a full turn: its two ends stay apart.

    def test_no_direction_square_to_forearm(self):
        d = arm("Left", (0.0, -1.0, 0.0), 0.0)
        self.assertIsNone(tl.rest_supination("Left", d, (0.0, -1.0, 0.0), d))


class Ranges(unittest.TestCase):
    def test_defaults_stored_and_shifted(self):
        roles = ["Hips", "Spine", "LeftUpperArm", "LeftLowerArm", "LeftHand", "LeftToes", "Neck"]
        out = tl.ranges(roles, stored={"Neck": (-0.2, 0.3)}, forearm={"LeftLowerArm": (-0.1, 2.0)})
        self.assertNotIn("Hips", out)
        self.assertNotIn("LeftToes", out)
        self.assertEqual(out["Neck"], (-0.2, 0.3))
        self.assertEqual(out["LeftLowerArm"], (-0.1, 2.0))
        self.assertAlmostEqual(out["LeftHand"][1], math.radians(80.0))
        self.assertAlmostEqual(out["LeftUpperArm"][0], -math.radians(90.0))
        self.assertAlmostEqual(out["Spine"][1], math.radians(45.0))

    def test_stored_range_never_excludes_rest(self):
        self.assertEqual(tl.ranges(["Neck"], stored={"Neck": (0.2, 0.5)})["Neck"], (0.0, 0.5))

    def test_every_limited_role_is_a_humanoid_role(self):
        from angelo_agent import skeleton_profiles
        for role in tl.RANGE:
            self.assertIn(role, skeleton_profiles.ROLE_PARENT)


class SeamAndFollowers(unittest.TestCase):
    def test_an_asymmetric_bake_starting_past_the_seam_stays_at_one_end(self):
        order, parent = ["A", "B"], {"A": None, "B": "A"}
        limits = {"B": (math.radians(-170.0), math.radians(10.0))}
        previous, out = {}, []
        for _ in range(4):
            rotation = {"A": tl.IDENTITY, "B": axis_angle(Y, math.radians(175.0))}
            tl.clamp(order, parent, {"B": tl.IDENTITY}, rotation, limits, previous=previous)
            out.append(round(math.degrees(tl.twist_angle(rotation["B"])), 6))
        self.assertEqual(out, [-170.0] * 4)

    def test_read_back_counts_every_representation(self):
        self.assertTrue(tl.inside(math.pi, -math.pi, 0.0))
        self.assertTrue(tl.inside(-math.radians(190.0) + 2 * math.pi, math.radians(-230.0), 0.0))
        self.assertFalse(tl.inside(math.radians(20.0), math.radians(-10.0), math.radians(10.0)))

    def test_a_bone_that_follows_moves_with_its_parent_and_is_only_checked(self):
        """A hand that keeps its own values (it follows the forearm): when the forearm is turned back, the hand moves
        with it; its own twist is checked, never changed, and named when past its range."""
        limit = math.radians(80.0)
        limits = {"LeftLowerArm": (-limit, limit), "LeftHand": (-limit, limit)}
        rotation = {"LeftUpperArm": tl.IDENTITY, "LeftLowerArm": axis_angle(Y, math.radians(100.0))}
        left = []
        held = tl.clamp(self.order, self.parent, self.rest, rotation, limits, left=left,
                        follow={"LeftHand": axis_angle(Y, math.radians(90.0))})
        self.assertEqual(held, ["LeftLowerArm"])
        self.assertAlmostEqual(math.degrees(tl.twist_angle(rotation["LeftLowerArm"])), 80.0, places=6)
        self.assertAlmostEqual(math.degrees(tl.twist_angle(rotation["LeftHand"])), 170.0, places=6)   # Moved along.
        self.assertEqual(left, ["LeftHand"])

    def setUp(self):
        self.order = ["LeftUpperArm", "LeftLowerArm", "LeftHand"]
        self.parent = {"LeftUpperArm": None, "LeftLowerArm": "LeftUpperArm", "LeftHand": "LeftLowerArm"}
        self.rest = {"LeftLowerArm": tl.IDENTITY, "LeftHand": tl.IDENTITY}

    def pose(self, lower, hand, hand_flip=False):
        """Forearm twisted ``lower``, hand ``hand`` about its own Y (a flipped hand bone points back up the forearm)."""
        rest = dict(self.rest)
        if hand_flip:
            rest["LeftHand"] = axis_angle((1.0, 0.0, 0.0), math.pi)
        rotation = {"LeftUpperArm": tl.IDENTITY, "LeftLowerArm": axis_angle(Y, lower)}
        rotation["LeftHand"] = qmul(qmul(rotation["LeftLowerArm"], rest["LeftHand"]), axis_angle(Y, hand))
        return rest, rotation

    def test_nearest_end_through_the_seam(self):
        """A single pose read past a half turn goes to the end it is nearer through the seam, not across the range."""
        order, parent = ["A", "B"], {"A": None, "B": "A"}
        for theta, want in ((math.radians(175.0), math.radians(-170.0)), (math.radians(60.0), math.radians(10.0)),
                            (math.radians(-178.0), math.radians(-170.0))):
            rotation = {"A": tl.IDENTITY, "B": axis_angle(Y, theta)}
            tl.clamp(order, parent, {"B": tl.IDENTITY}, rotation, {"B": (math.radians(-170.0), math.radians(10.0))})
            self.assertAlmostEqual(tl.twist_angle(rotation["B"]), want, places=9, msg=math.degrees(theta))

    def test_a_bake_continues_through_the_seam(self):
        """Frame after frame, a twist turning steadily past a half turn stays at the end it reached: no jump."""
        order, parent, limits = ["A", "B"], {"A": None, "B": "A"}, {"B": (-math.radians(80.0), math.radians(80.0))}
        previous, out = {}, []
        for degrees in range(0, 400, 10):
            rotation = {"A": tl.IDENTITY, "B": axis_angle(Y, math.radians(degrees))}
            tl.clamp(order, parent, {"B": tl.IDENTITY}, rotation, limits, previous=previous)
            out.append(math.degrees(tl.twist_angle(rotation["B"])))
        self.assertTrue(all(abs(b - a) <= 10.0 + 1e-6 for a, b in zip(out, out[1:])), out)
        self.assertAlmostEqual(out[-1], 80.0, places=6)

    def test_a_kept_bone_past_its_range_is_named_not_changed(self):
        limit = math.radians(80.0)
        limits = {"LeftLowerArm": (-limit, limit), "LeftHand": (-limit, limit)}
        rest, rotation = self.pose(1.6, 0.5)   # The kept forearm is past its own range already.
        before = dict(rotation)
        left = []
        held = tl.clamp(self.order, self.parent, rest, rotation, limits, keep={"LeftLowerArm"}, left=left)
        self.assertEqual((held, left), ([], ["LeftLowerArm"]))
        self.assertEqual(rotation, before)   # The hand's own 0.5 is within its range: each joint is its own.


class PickFrames(unittest.TestCase):
    def test_every_corrected_role_is_read_back_when_they_fit(self):
        """Seven roles corrected at frames 31-44 of a 100-frame clip: every one of their first and last frames is read
        back, with the clip's ends."""
        frames = list(range(1, 101))
        held = {"r%d" % i: [31 + 2 * i, 32 + 2 * i] for i in range(7)}
        picked = tl.pick_frames(held, frames, 24)
        for role, at in held.items():
            self.assertIn(at[0], picked, role)
            self.assertIn(at[-1], picked, role)
        self.assertIn(1, picked)
        self.assertIn(100, picked)
        self.assertLessEqual(len(picked), 24)

    def test_more_roles_than_room_still_spends_the_room_on_them(self):
        frames = list(range(1, 501))
        held = {"r%d" % i: [10 + 13 * i] for i in range(35)}
        picked = tl.pick_frames(held, frames, 24)
        self.assertEqual(len(picked), 24)
        self.assertTrue({1, 500} <= set(picked))
        self.assertEqual(len(set(picked) & {at[0] for at in held.values()}), 22)

    def test_one_shared_frame_covers_every_role(self):
        """23 roles first corrected on their own interior frames, all corrected again at frame 50: every role is read
        back (frame 50 covers them all), and the budget is spent in full without repeats."""
        frames = list(range(1, 101))
        held = {"r%d" % i: sorted({5 + i, 50}) for i in range(23)}
        picked = tl.pick_frames(held, frames, 24)
        self.assertIn(50, picked)
        self.assertTrue(all(set(at) & set(picked) for at in held.values()))
        self.assertEqual(len(picked), 24)
        self.assertEqual(len(picked), len(set(picked)))

    def test_a_short_clip_is_read_whole(self):
        self.assertEqual(tl.pick_frames({"a": [2]}, [1, 2, 3], 24), [1, 2, 3])


if __name__ == "__main__":
    unittest.main()
