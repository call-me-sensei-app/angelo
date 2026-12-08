# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests: Hand Grab offers a pose only when it keeps the prop out of the hand (numpy only, no Blender).

* A rig whose rest pose curls the fingers may open them straight (``hand_prop_settle.widen_for_rest_curl``); a grab
  through such curled fingers clears instead of staying inside.
* No offered pose (operations) leaves a finger or the palm past the clearance asked for, on hands of both sides,
  sizes, rest curls and poses and on rods, boxes and spheres (``hand_grab_placements``); an impossible placement is
  ``penetrating`` with the parts and depths, a wrap that reaches nothing is ``missed``, and neither is offered.
* The refusal names parts and depths for the agent and reads translated for the person (``hand_grab_verdict``).
* ``hand_grab_drive.follow_evaluated`` gives a control rig's bones bases that reproduce Blender's evaluated pose.
"""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import sys
import unittest
from pathlib import Path

from host_test_policy import required_skip

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import numpy as np
    import hand_fixtures as F
    import hand_grab_placements as G
    from angelo_agent import (
        hand_grab_drive as HD, hand_grab_verdict as V, hand_prop_contact as P, hand_prop_pose as HP,
        hand_prop_settle as Z, hand_rig as H, hand_skin as S,
    )
    from angelo_agent.hand_math import Budget
    from angelo_agent.hand_pose import Solver
    from angelo_agent.refusal_codes import RefusalError
except ImportError:
    np = F = G = HD = V = P = HP = Z = H = S = Solver = RefusalError = Budget = None


def _hand(**kw):
    skel = F.hand_bones(**kw).skeleton()
    (hand,) = H.set_palm_normals(H.find_hands(skel))
    hs = S.HandSkin(hand, F.tube_skin(skel, radius=kw.get("middle", 0.06) * 0.125))
    return skel, hand, hs


def _offered_within_clearance(test, res, clearance=0.02):
    allowed = Z.allowed_depth(clearance)
    if not res["complete"]:
        test.assertEqual(res["operations"], [])   # out of time: nothing offered
    elif res["operations"]:
        test.assertEqual(res["status"], "clear", res["digits"])
        worst = max(d["depth_finger_radii"] for d in res["digits"] if d["active"])
        test.assertLessEqual(worst, allowed, res["digits"])
        test.assertLessEqual(res["palm_depth_finger_radii"], allowed)
    else:
        test.assertIn(res["status"], ("penetrating", "missed"))


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class RestCurlTests(unittest.TestCase):
    def test_rest_curl_is_read_from_the_bones_in_each_joints_flex_plane(self):
        _skel, flat, _ = _hand(rest_curl=0.0)
        _skel, curled, _ = _hand(side="Right", rest_curl=60.0, roll_seed=4)
        for hand, low, high in ((flat, 0.0, 1.0), (curled, 10.0, 90.0)):
            frames = H.joint_frames(hand)
            for digit in hand.fingers:
                curls = [Z.rest_curl(hand, i, digit, frames[j]) for i, j in enumerate(digit.joints)]
                self.assertTrue(all(low <= c <= high for c in curls), curls)
            if hand is curled:
                self.assertGreater(sum(curls), 60.0, curls)

    def test_widening_reaches_straight_only_and_leaves_thumb_and_given_limits(self):
        _skel, hand, hs = _hand(side="Right", rest_curl=60.0, roll_seed=4)
        named = hand.skeleton.names[hand.fingers[0].joints[1]]
        given = {named: {"flex": [0.0, 100.0]}}
        solver = Solver(hs, given)
        before = {j: dict(solver.limits[j]) for j in solver.joints}
        widened = Z.widen_for_rest_curl(solver, given)
        self.assertNotIn(named, widened)
        self.assertEqual(solver.limits[hand.fingers[0].joints[1]]["flex"], (0.0, 100.0))
        for j in hand.thumb.joints:
            self.assertEqual(solver.limits[j], before[j])
        frames = H.joint_frames(hand)
        for digit in hand.fingers[1:]:
            for i, j in enumerate(digit.joints):
                lo, hi = solver.limits[j]["flex"]
                straight = -Z.rest_curl(hand, i, digit, frames[j])
                self.assertEqual(hi, before[j]["flex"][1])
                self.assertAlmostEqual(lo, min(before[j]["flex"][0], straight), delta=0.6)

    def test_grab_through_curled_rest_fingers_clears_with_room_to_open(self):
        # A placement where every finger of a curled rest hand stayed inside the prop before the widening.
        skel, hand, hs, middle = G.build_hand("right_statue_curl")
        verts, tris = G.prop_mesh("box", skel, hand, hs, middle, 0.44, 0.56, 1.88)
        prop = P.PropSurface([(verts, tris)], strict=True)
        res = HP.solve_hand_grab(hs, prop, mode="WRAP", armature_handle="arm", budget=Budget(120.0))
        self.assertTrue(res["opened_rest_curl"], "the curled rest gives room to open")
        _offered_within_clearance(self, res)
        self.assertEqual(res["status"], "clear", [(d["role"], d["stopped_by"], d["depth_finger_radii"])
                                                  for d in res["digits"]])
        self.assertGreaterEqual(len(res["contacted_digits"]), 3)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class VerdictTests(unittest.TestCase):
    def test_prop_through_the_palm_is_refused_with_its_depth(self):
        skel, hand, hs = _hand(side="Left")
        centre, along, n, across = G.hand_frame(skel, hand)
        rod = G.cylinder(centre - along * 0.03, across, 0.02, 0.3)
        res = HP.solve_hand_grab(hs, P.PropSurface([rod], strict=True), mode="WRAP", armature_handle="arm")
        res["mm_per_unit"] = 1000.0   # a metre scene, unit armature scale (hand_grab_verify.mm_per_unit)
        self.assertEqual(res["status"], "penetrating")
        self.assertEqual(res["operations"], [])
        self.assertIn("palm", [p["role"] for p in res["past_clearance"]])
        error = V.grab_refusal(res, 0.02)
        self.assertIsInstance(error, RefusalError)
        self.assertEqual(error.code, "CHECK_FAILED")
        self.assertIn("palm", error.details["parts"])
        self.assertIn("mm", str(error))
        reason = V.person_reason(error)
        self.assertIn("palm", reason)
        self.assertIn("%.2f" % error.details["depth_mm"], reason)

    def test_wrap_out_of_reach_is_missed_not_offered(self):
        skel, hand, hs = _hand(side="Right", roll_seed=2)
        centre, along, n, across = G.hand_frame(skel, hand)
        rod = G.cylinder(centre + n * 0.5, across, 0.02, 0.3)
        res = HP.solve_hand_grab(hs, P.PropSurface([rod], strict=True), mode="WRAP", armature_handle="arm")
        self.assertEqual(res["status"], "missed")
        self.assertEqual(res["operations"], [])
        self.assertEqual(V.grab_refusal(res, 0.02).details["grab_status"], "missed")

    def test_palm_is_judged_against_external_props_beside_the_body_itself(self):
        skel, hand, hs = _hand(side="Left")
        centre, along, n, across = G.hand_frame(skel, hand)
        through_palm = G.cylinder(centre - along * 0.03, across, 0.02, 0.3)
        far_body = G.box(centre + n * 2.0, (across, along, n), (0.1, 0.1, 0.1))
        surf = P.PropSurface([(through_palm[0], through_palm[1], False), (far_body[0], far_body[1], True)])
        contact = P.PropContact(hs, surf)
        depth_r, depth_m = Z.palm_depth(contact, hs, hs.skin.rest)
        self.assertGreater(depth_r, Z.allowed_depth(0.02))
        self.assertGreater(depth_m, 0.0)

    def test_decision_uses_unrounded_depths(self):
        digits = [{"role": "index", "active": True, "contacted": True, "depth_finger_radii": 0.05,
                   "depth_meters": 0.0004}]
        self.assertEqual(Z.verdict("WRAP", digits, 0.02)[0], "clear")
        self.assertEqual(Z.verdict("WRAP", digits, 0.02, raw={"index": Z.PEN_TOL + 4e-5})[0], "penetrating")

    def test_person_reasons_name_bones_switches_and_the_frame(self):
        outside = RefusalError("x", code="CHECK_FAILED", details={"grab_status": "outside", "bones": ["DEF-f_mid"]})
        self.assertIn("DEF-f_mid", V.person_reason(outside))
        switch = RefusalError("x", code="UNSUPPORTED", details={"grab_status": "switch", "switches": ['a["ik"] = 0']})
        self.assertIn('a["ik"] = 0', V.person_reason(switch))
        missed = RefusalError("x", code="CHECK_FAILED", details={"grab_status": "missed", "frame": 7})
        self.assertTrue(V.person_reason(missed).startswith("At frame 7: "), V.person_reason(missed))
        self.assertEqual(V.person_reason(RefusalError("plain", code="VALIDATION")), "plain")

    def test_verdict_and_allowance(self):
        self.assertAlmostEqual(Z.allowed_depth(0.02), Z.PEN_TOL)
        self.assertAlmostEqual(Z.allowed_depth(-0.2), 0.2 + Z.PEN_TOL)
        digits = [{"role": "index", "active": True, "contacted": True, "depth_finger_radii": 0.0, "depth_meters": 0.0},
                  {"role": "ring", "active": True, "contacted": False, "depth_finger_radii": 0.9,
                   "depth_meters": 0.009},
                  {"role": "little", "active": False, "contacted": False, "depth_finger_radii": 3.0,
                   "depth_meters": 0.03}]
        status, past = Z.verdict("WRAP", digits, 0.02)
        self.assertEqual((status, [p["role"] for p in past]), ("penetrating", ["ring"]))
        self.assertEqual(Z.verdict("WRAP", digits, -1.0)[0], "clear")
        self.assertEqual(Z.verdict("RELEASE", digits, 0.02)[0], "clear")
        self.assertEqual(Z.verdict("WRAP", digits[:1], 0.02, palm=(0.4, 0.004))[1][-1]["role"], "palm")


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class HeldOutPlacementTests(unittest.TestCase):
    """No offered pose past the clearance across hands and prop shapes the solver changes were not made on."""

    CASES = (("left", "box", 0.33, 0.39, 1.88), ("right_statue_curl", "cylinder", 0.33, 0.56, 1.88),
             ("left_small_tpose", "sphere", 0.44, 0.22, 1.37), ("right_metacarpals", "tilted_rod", 0.56, 0.39, 1.37))

    def test_offered_grabs_keep_the_clearance(self):
        for case in self.CASES:
            with self.subTest(case=case):
                built = G.build_hand(case[0])
                skel, hand, hs, middle = built
                verts, tris = G.prop_mesh(case[1], skel, hand, hs, middle, *case[2:])
                res = HP.solve_hand_grab(hs, P.PropSurface([(verts, tris)], strict=True), mode="WRAP",
                                         armature_handle="arm", budget=Budget(120.0))
                self.assertTrue(res["complete"])
                _offered_within_clearance(self, res)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class ClearanceUnitTests(unittest.TestCase):
    def test_millimetres_become_this_hands_finger_radii_in_scene_units_at_the_armatures_scale(self):
        from types import SimpleNamespace
        from angelo_agent import hand_grab_verify as HV

        def arm(*scale):
            return SimpleNamespace(name="Armature", matrix_world=np.diag(list(scale) + [1.0]))
        hand = SimpleNamespace(finger_radius=0.01)
        self.assertAlmostEqual(HV.clearance_for({"clearance_mm": 2.0}, hand, arm(1, 1, 1), 0.02), 0.2)
        self.assertAlmostEqual(HV.clearance_for({"clearance_mm": 2.0}, hand, arm(2, 2, 2), 0.02), 0.1)
        # A centimetre scene (Unit Scale 0.01): 2 mm is 0.2 Blender units.
        self.assertAlmostEqual(HV.clearance_for({"clearance_mm": 2.0, "unit_scale": 0.01}, SimpleNamespace(
            finger_radius=1.0), arm(1, 1, 1), 0.02), 0.2)
        # A non-uniform rig has no single millimetre: refused (test_native_hand_grab_displayed.MillimetreTests).
        with self.assertRaises(RefusalError):
            HV.clearance_for({"clearance_mm": 2.0}, hand, arm(1, 2, 4), 0.02)
        self.assertAlmostEqual(HV.clearance_for({"clearance_mm": 0.0}, hand, arm(1, 1, 1), 0.02), 0.0)
        self.assertEqual(HV.clearance_for({"clearance_mm": -1.0}, hand, arm(1, 1, 1), 0.02), 0.02)
        self.assertEqual(HV.clearance_for({}, hand, arm(1, 1, 1), 0.3), 0.3)
        # Never capped: 4 mm on a hand with a 1 mm finger radius is 4 radii, as asked.
        self.assertAlmostEqual(HV.clearance_for({"clearance_mm": 4.0}, SimpleNamespace(finger_radius=0.001),
                                                arm(1, 1, 1), 0.02), 4.0)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class FollowEvaluatedTests(unittest.TestCase):
    def test_bases_reproduce_the_evaluated_pose(self):
        skel = F.hand_bones(side="Right", metacarpals=True, rest_curl=15.0, roll_seed=9).skeleton()
        (hand,) = H.set_palm_normals(H.find_hands(skel))
        frames = H.joint_frames(hand)
        rels = {j: H.joint_rotation(frames[j], 30.0 + 5 * i, 4.0, 2.0)
                for i, j in enumerate(j for d in hand.digits for j in d.joints)}
        evaluated = H.forward_kinematics(skel, hand.bone, rels)
        flags = dict(inherit_rotation=[True] * len(skel.names), inherit_scale=["FULL"] * len(skel.names))
        odd = hand.fingers[2].joints[1]
        flags["inherit_scale"][odd] = "NONE_LEGACY"
        driven = H.Skeleton(skel.names, skel.parents, skel.rest, skel.tails, np.tile(np.eye(4), (len(skel.names), 1, 1)),
                            evaluated, skel.deform, **flags)
        HD.follow_evaluated(driven, hand.bone)
        again = H.forward_kinematics(driven, hand.bone, {})
        np.testing.assert_allclose(again, evaluated, atol=1e-6)

    def test_bases_reproduce_an_evaluated_pose_with_scale_and_unusual_inheritance(self):
        from angelo_agent import hand_inherit as I
        skel = F.hand_bones(side="Left", rest_curl=10.0, roll_seed=3).skeleton()
        (hand,) = H.set_palm_normals(H.find_hands(skel))
        n = len(skel.names)
        flags = dict(inherit_rotation=[True] * n, inherit_scale=["FULL"] * n, connect=[False] * n,
                     local_location=[True] * n)
        digit_joints = [j for d in hand.digits for j in d.joints]
        for k, j in enumerate(digit_joints):
            flags["inherit_scale"][j] = ("FULL", "ALIGNED", "NONE_LEGACY", "AVERAGE")[k % 4]
            flags["connect"][j] = k % 3 == 1
            flags["inherit_rotation"][j] = k % 5 != 2
        rng = np.random.default_rng(5)
        model = H.Skeleton(skel.names, skel.parents, skel.rest, skel.tails, skel.basis.copy(), skel.posed.copy(),
                           skel.deform, **flags)
        posed = skel.posed.copy()
        below = set(skel.subtree(hand.bone)) - {hand.bone}
        for i in model.order:
            if i not in below:
                continue
            axis = rng.normal(size=3)
            basis = np.eye(4)
            basis[:3, :3] = H.axis_angle(axis / np.linalg.norm(axis), float(rng.uniform(-0.6, 0.6))) * rng.uniform(
                0.8, 1.25)
            basis[:3, 3] = rng.normal(scale=0.002, size=3)
            posed[i] = I.pose_matrix(model, i, posed[model.parents[i]], basis)
        driven = H.Skeleton(skel.names, skel.parents, skel.rest, skel.tails, np.tile(np.eye(4), (n, 1, 1)), posed,
                            skel.deform, **flags)
        HD.follow_evaluated(driven, hand.bone)
        np.testing.assert_allclose(H.forward_kinematics(driven, hand.bone, {}), posed, atol=1e-6)


if __name__ == "__main__":
    unittest.main()
