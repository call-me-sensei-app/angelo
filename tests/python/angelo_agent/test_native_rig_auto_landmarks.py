# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers' landmarks (``rig_auto_landmarks.find``) on standing characters built from known joints
(``rig_auto_shapes``): every scored landmark within ``BAR`` of the character's height of its true place, and the
facing found from the feet.

The bar was set before the first run: 3% of height, about the width of a wrist on an adult. ``Development`` holds the
shapes the rules were written against; ``Seen`` three earlier held-out sets that each ran once before the rules
last changed (a regression guard now); ``HeldOut`` shapes fixed after the rules passed on ``Development`` and before any run of
them, never used to tune a rule (other heights, head sizes, arm angles, stances, bends and facings). Expected to
fail before rig_auto_landmarks exists.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import rig_auto_landmarks  # noqa: E402
import rig_auto_shapes  # noqa: E402

BAR = 0.03
SCORED = ("HEAD_TOP", "NECK", "GROIN") + tuple("%s_%s" % (j, s) for s in "LR" for j in (
    "HIP", "KNEE", "ANKLE", "HEEL", "BALL", "TOE", "SHOULDER", "ELBOW", "WRIST", "HAND_TIP"))


def errors(shape):
    vertices, triangles, truth = rig_auto_shapes.build(shape)
    found = rig_auto_landmarks.find(vertices, triangles)
    world = found.world()
    height = shape["height"]
    out = {name: float(np.linalg.norm(world[name] - truth[name])) / height if name in world else None
           for name in SCORED}
    base = found.body.to_world(found.measures["head_base"]) if "head_base" in found.measures else None
    out["HEAD_BASE"] = None if base is None else float(np.linalg.norm(base - truth["HEAD_BASE"])) / height
    return out, found


class _Shapes:
    SHAPES = {}

    def test_every_landmark_within_the_bar(self):
        for name, shape in self.SHAPES.items():
            with self.subTest(shape=name):
                out, found = errors(shape)
                bad = {k: (None if v is None else round(100 * v, 2)) for k, v in out.items() if v is None or v > BAR}
                self.assertEqual(bad, {}, "%% of height; notes: %s" % found.notes)

    def test_the_facing_comes_from_the_feet(self):
        for name, shape in self.SHAPES.items():
            with self.subTest(shape=name):
                _, found = errors(shape)
                self.assertEqual(found.facing, shape["face"], found.notes)


class Development(_Shapes, unittest.TestCase):
    SHAPES = rig_auto_shapes.DEVELOPMENT


class Seen(_Shapes, unittest.TestCase):
    SHAPES = rig_auto_shapes.SEEN


class HeldOut(_Shapes, unittest.TestCase):
    SHAPES = rig_auto_shapes.HELD_OUT


class Facing(unittest.TestCase):
    def test_bent_limbs_with_unequal_segment_lengths(self):
        # Vary upper/lower lengths independently from the standard proportions, including two unseen
        # combinations of height, arm drop and flexion.
        shapes = (dict(height=1.62, bend=0.042, thigh=0.205, shin=0.29, upper_arm=0.145, forearm=0.19),
                  dict(height=1.34, bend=0.047, thigh=0.269, shin=0.217, upper_arm=0.158, forearm=0.193, arm=18.),
                  dict(height=1.88, bend=0.044, thigh=0.215, shin=0.274, upper_arm=0.217, forearm=0.15, arm=34.))
        for params in shapes:
            with self.subTest(params=params):
                err, _ = errors(dict(rig_auto_shapes.ADULT, **params))
                for joint in ("ELBOW_L", "ELBOW_R", "KNEE_L", "KNEE_R"):
                    self.assertLess(err[joint], 0.015, joint)

    def test_diagonal_body_keeps_its_own_front_and_both_feet(self):
        for name, degrees in (("adult_a", 39), ("child_a", -52), ("stocky_t", 136)):
            with self.subTest(shape=name, degrees=degrees):
                vertices, triangles, truth = rig_auto_shapes.build(rig_auto_shapes.DEVELOPMENT[name])
                a = np.deg2rad(degrees)
                turn = np.array([[np.cos(a), -np.sin(a), 0.0], [np.sin(a), np.cos(a), 0.0], [0.0, 0.0, 1.0]])
                found = rig_auto_landmarks.find(vertices @ turn.T, triangles)
                front = found.body.direction_to_world([0.0, -1.0, 0.0])
                self.assertGreater(front @ -turn[:, 1], np.cos(np.deg2rad(2.0)))
                world = found.world()
                for marker in SCORED:
                    self.assertLess(np.linalg.norm(world[marker] - turn @ truth[marker]), BAR * found.height, marker)


class Notes(unittest.TestCase):
    def test_a_robe_says_the_groin_is_a_guess(self):
        shape = dict(rig_auto_shapes.ADULT)
        vertices, triangles, _ = rig_auto_shapes.build(shape)
        # A skirt from the waist to the floor: the legs never part in the front view.
        hip_z = (shape["ankle"] + shape["shin"] + shape["thigh"]) * shape["height"]
        skirt_v, skirt_t = rig_auto_shapes.tube([0, 0, 0.01], [0, 0, hip_z], 0.25 * shape["height"],
                                                0.15 * shape["height"], squash=0.5)
        skirt_v = skirt_v + np.array([0.4, -1.2, 0.0])
        found = rig_auto_landmarks.find(np.concatenate([vertices, skirt_v]),
                                        np.concatenate([triangles, skirt_t + len(vertices)]))
        self.assertTrue(any("legs never part" in note for note in found.notes), found.notes)


if __name__ == "__main__":
    unittest.main()
