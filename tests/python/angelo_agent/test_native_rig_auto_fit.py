# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rigify's human metarig fitted to landmarks (``rig_auto_fit.fit``), on the metarig's own bones read from Rigify's
source (``scripts/addons_core/rigify/metarigs/human.py``, no Blender):

* fitted to its own landmarks, the metarig is unchanged (every head and tail within 1e-6 m);
* fitted to landmarks moved, turned and scaled as one, every bone moves the same way (a similarity is exact);
* the chain bones start and end on the measured joints, connected bones start where their parent ends;
* a straight measured leg or arm keeps a bend the way the metarig bends (Rigify reads the bend direction from it);
* a missing landmark is refused by name;
* every marker the person sees drives the fit: the chin's moves the head's base and the groin's the pelvis, as far as
  each was moved from where it was found (the break-it of 187375ca829, S2), and moving any marker moves a bone.
Expected to fail before rig_auto_fit exists.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import rig_auto_fit  # noqa: E402
from host_test_policy import required_skip  # noqa: E402

METARIG = ROOT / "scripts/addons_core/rigify/metarigs/human.py"
NEW = re.compile(r"edit_bones\.new\('([^']+)'\)")
VEC = re.compile(r"bone\.(head|tail) = (-?[\d.]+), (-?[\d.]+), (-?[\d.]+)")
PARENT = re.compile(r"bone\.parent = arm\.edit_bones\[bones\['([^']+)'\]\]")


def metarig_bones():
    bones, current = {}, None
    for line in METARIG.read_text(encoding="utf-8").splitlines():
        m = NEW.search(line)
        if m:
            current = bones.setdefault(m.group(1), {"parent": None, "connect": False})
            continue
        if current is None:
            continue
        m = VEC.search(line)
        if m:
            current[m.group(1)] = np.array([float(m.group(i)) for i in (2, 3, 4)])
        elif "bone.use_connect = True" in line:
            current["connect"] = True
        else:
            m = PARENT.search(line)
            if m:
                current["parent"] = m.group(1)
        if "bones[" in line and "] = bone.name" in line:
            current = None
    for bone in bones.values():
        d = bone["tail"] - bone["head"]
        side = np.cross(d, [0.0, 0.0, 1.0]) if abs(d[2]) < 0.9 * np.linalg.norm(d) else np.cross(d, [1.0, 0.0, 0.0])
        bone["z_axis"] = np.cross(side, d) / np.linalg.norm(np.cross(side, d))
    return bones


def own_landmarks(bones):
    ref = rig_auto_fit.reference(bones)
    points = {k: v for k, v in ref.items() if isinstance(v, np.ndarray) and k not in ("PELVIS", "HEAD_BASE")}
    measures = {"head_base": ref["HEAD_BASE"], "head_half_width": ref["head_half_width"],
                "head_front": ref["head_front"]}
    return points, measures


@unittest.skipUnless(METARIG.exists(), required_skip("Rigify's metarig source is not in this checkout"))
class Fit(unittest.TestCase):
    def setUp(self):
        self.bones = metarig_bones()

    def test_its_own_landmarks_leave_the_metarig_unchanged(self):
        points, measures = own_landmarks(self.bones)
        fitted, notes = rig_auto_fit.fit(self.bones, points, measures)
        self.assertEqual(notes, [])
        worst = max(max(np.linalg.norm(fitted[n][0] - b["head"]), np.linalg.norm(fitted[n][1] - b["tail"]))
                    for n, b in self.bones.items())
        self.assertLess(worst, 1e-6)

    def test_a_similarity_of_the_landmarks_moves_every_bone_the_same_way(self):
        points, measures = own_landmarks(self.bones)
        scale, shift = 0.62, np.array([0.0, 0.03, 0.0])   # The frame keeps the floor at z = 0 and faces -Y.
        move = {k: scale * v + shift for k, v in points.items()}
        moved = {"head_base": scale * measures["head_base"] + shift,
                 "head_half_width": scale * measures["head_half_width"],
                 "head_front": scale * measures["head_front"] + shift[1]}
        fitted, _ = rig_auto_fit.fit(self.bones, move, moved)
        for name, bone in self.bones.items():
            with self.subTest(bone=name):
                self.assertLess(np.linalg.norm(fitted[name][0] - (scale * bone["head"] + shift)), 1e-6)
                self.assertLess(np.linalg.norm(fitted[name][1] - (scale * bone["tail"] + shift)), 1e-6)
                self.assertLess(np.linalg.norm(fitted[name][2] - bone["z_axis"]), 1e-6)

    def test_chains_land_on_the_joints_and_connected_bones_meet(self):
        points, measures = own_landmarks(self.bones)
        rng = np.random.default_rng(3)
        moved = {k: v + rng.normal(0.0, 0.02, 3) * (k not in ("HEAD_TOP",)) for k, v in points.items()}
        fitted, _ = rig_auto_fit.fit(self.bones, moved, measures)
        for s in "LR":
            self.assertLess(np.linalg.norm(fitted["thigh." + s][0] - moved["HIP_" + s]), 1e-9)
            self.assertLess(np.linalg.norm(fitted["forearm." + s][1] - moved["WRIST_" + s]), 1e-9)
            self.assertLess(np.linalg.norm(fitted["toe." + s][1] - moved["TOE_" + s]), 1e-9)
        for name, bone in self.bones.items():
            if bone["connect"]:
                with self.subTest(bone=name):
                    self.assertLess(np.linalg.norm(fitted[name][0] - fitted[bone["parent"]][1]), 1e-9)

    def test_a_straight_limb_keeps_the_metarigs_bend(self):
        points, measures = own_landmarks(self.bones)
        for s in "LR":
            points["KNEE_" + s] = 0.5 * (points["HIP_" + s] + points["ANKLE_" + s])     # straight leg
            points["ELBOW_" + s] = 0.5 * (points["SHOULDER_" + s] + points["WRIST_" + s])  # straight arm
        fitted, _ = rig_auto_fit.fit(self.bones, points, measures)
        for s in "LR":
            knee, hip, ankle = fitted["shin." + s][0], points["HIP_" + s], points["ANKLE_" + s]
            elbow, shoulder, wrist = fitted["forearm." + s][0], points["SHOULDER_" + s], points["WRIST_" + s]
            self.assertLess(knee[1], 0.5 * (hip[1] + ankle[1]) - 0.005)     # forward (-Y), as the metarig's knee
            self.assertGreater(elbow[1], 0.5 * (shoulder[1] + wrist[1]) + 0.005)   # back, as its elbow

    def with_chin_and_groin(self):
        points, measures = own_landmarks(self.bones)
        ref = rig_auto_fit.reference(self.bones)
        points["CHIN"] = ref["HEAD_BASE"] + np.array([0.0, -0.08, 0.02])   # Where a chin is found: as measured.
        points["GROIN"] = 0.5 * (points["HIP_L"] + points["HIP_R"]) - np.array([0.0, 0.0, 0.09])
        measures.update(chin=points["CHIN"].copy(), groin=points["GROIN"].copy())
        return points, measures

    def test_a_crown_behind_the_neck_does_not_turn_the_eyes(self):
        points, measures = self.with_chin_and_groin()
        still, _ = rig_auto_fit.fit(self.bones, points, measures)
        for delta in (-.035, .02):
            changed = dict(points, HEAD_TOP=points["HEAD_TOP"] + [0., delta, 0.])
            fitted, _ = rig_auto_fit.fit(self.bones, changed, measures)
            for eye in ("eye.L", "eye.R"):
                np.testing.assert_allclose(fitted[eye], still[eye], atol=1e-8)
            np.testing.assert_allclose(fitted["spine.006"][1], changed["HEAD_TOP"], atol=1e-8)

    def test_the_chin_moves_the_heads_base_and_the_groin_the_pelvis(self):
        points, measures = self.with_chin_and_groin()
        still, _ = rig_auto_fit.fit(self.bones, points, measures)
        for marker, bone in (("CHIN", "spine.006"), ("GROIN", "spine")):
            with self.subTest(marker=marker):
                moved = dict(points, **{marker: points[marker] + np.array([0.0, 0.0, 0.03])})
                fitted, _ = rig_auto_fit.fit(self.bones, moved, measures)
                self.assertAlmostEqual(float(fitted[bone][0][2] - still[bone][0][2]), 0.03, places=6)

    def test_moving_any_marker_moves_a_bone(self):
        from angelo_agent import rig_auto_landmarks
        points, measures = self.with_chin_and_groin()
        still, _ = rig_auto_fit.fit(self.bones, points, measures)
        for name in rig_auto_landmarks.MARKERS:
            with self.subTest(marker=name):
                moved = dict(points, **{name: points[name] + np.array([0.01, 0.0, -0.02])})
                fitted, _ = rig_auto_fit.fit(self.bones, moved, measures)
                change = max(max(np.linalg.norm(fitted[b][0] - still[b][0]), np.linalg.norm(fitted[b][1] - still[b][1]))
                             for b in still)
                self.assertGreater(change, 1e-4)

    def test_a_missing_landmark_is_refused_by_name(self):
        points, measures = own_landmarks(self.bones)
        del points["WRIST_L"]
        with self.assertRaises(ValueError) as caught:
            rig_auto_fit.fit(self.bones, points, measures)
        self.assertIn("WRIST_L", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
