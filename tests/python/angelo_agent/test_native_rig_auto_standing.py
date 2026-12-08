# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers' standing gate (``rig_auto_body.Body.lying``) on standing characters that reach past their
height, no Blender (the delta review of 472f919ee19, S-a).

Extent alone never refuses: every shape of ``rig_auto_shapes`` in a ball gown (0.7 of its height deep), with wings
(twice its height across) or with a tail held back (past its height behind) stands, every marker vouched for as
usual; with a tail resting on the floor (it crosses the shins) it is never refused. A body lying along its facing axis
is refused, and with wings too. Lying on its back with a tail held straight up is a known limit (doc/angelo/rigging.rst,
Owed): its outcome per shape is recorded, so the suite shows the limit getting better or worse. A four-legged body
(``rig_auto_shapes.QUADRUPEDS``: horse, dog, deer, cat, cow, giraffe, bear, in every facing) is never refused and opens
with every marker to check (``rig_auto_review.doubtful``'s ``upright``), however long or tall. The accessories' and
the four-legged bodies' sizes were fixed before the gate's rule was run on them.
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
from angelo_agent import rig_auto_body  # noqa: E402
import rig_auto_shapes as S  # noqa: E402

SHAPES = {**S.DEVELOPMENT, **S.SEEN, **S.HELD_OUT}


def _frame(shape, joints):
    """(centre between the hips on the floor, back, left, up) of a built shape, in world space."""
    turn = S.FACING[shape["face"]]
    rot = np.array([[np.cos(turn), -np.sin(turn), 0.0], [np.sin(turn), np.cos(turn), 0.0], [0.0, 0.0, 1.0]])
    centre = 0.5 * (joints["HIP_L"] + joints["HIP_R"])
    centre[2] = 0.0
    return centre, rot @ np.array([0.0, 1.0, 0.0]), rot @ np.array([1.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0])


def bare(shape, joints):
    return []


def gown(shape, joints):
    H, (c, back, left, up) = shape["height"], _frame(shape, joints)
    waist = joints["HIP_L"][2]
    return [S.tube(c + 0.01 * H * up, c + waist * up, 0.35 * H, 0.12 * H, sides=32)]


def wings(shape, joints):
    H, (c, back, left, up) = shape["height"], _frame(shape, joints)
    neck = joints["NECK"][2]
    out = []
    for side in (1, -1):
        root = c + side * 0.08 * H * left + 0.06 * H * back + (neck - 0.06 * H) * up
        tip = c + side * 1.0 * H * left + 0.2 * H * back + (neck + 0.1 * H) * up
        out.append(S.box(root, tip, up, 0.35 * H, 0.012 * H, cells=12))
    return out


def tail_held(shape, joints):
    H, (c, back, left, up) = shape["height"], _frame(shape, joints)
    hip = joints["HIP_L"][2]
    return [S.tube(c + 0.06 * H * back + (hip - 0.05 * H) * up, c + 1.15 * H * back + (hip - 0.12 * H) * up,
                   0.05 * H, 0.012 * H, rings=24)]


def tail_on_floor(shape, joints):
    H, (c, back, left, up) = shape["height"], _frame(shape, joints)
    hip = joints["HIP_L"][2]
    bend = c + 0.3 * H * back + 0.03 * H * up
    return [S.tube(c + 0.06 * H * back + (hip - 0.05 * H) * up, bend, 0.05 * H, 0.035 * H, rings=16),
            S.tube(bend, c + 1.2 * H * back + 0.015 * H * up, 0.035 * H, 0.01 * H, rings=24)]


def wearing(shape, accessory):
    vertices, triangles, joints = S.build(shape)
    parts = [(vertices, triangles)] + accessory(shape, joints)
    out_v, out_t, offset = [], [], 0
    for v, t in parts:
        out_v.append(v)
        out_t.append(t + offset)
        offset += len(v)
    return np.concatenate(out_v), np.concatenate(out_t)


def extents(body):
    across, depth = (np.percentile(body.points[:, k], 99) - np.percentile(body.points[:, k], 1) for k in (0, 1))
    return float(across) / body.height, float(depth) / body.height


class Reaching(unittest.TestCase):
    def test_a_standing_character_in_a_gown_with_wings_or_a_tail_stands(self):
        for accessory in (bare, gown, wings, tail_held):
            for name, shape in SHAPES.items():
                body = rig_auto_body.Body(*wearing(shape, accessory))
                with self.subTest(accessory=accessory.__name__, shape=name, extents=extents(body)):
                    self.assertIsNone(body.lying())
                    self.assertIsNone(body.upright_doubt())

    def test_a_tail_resting_on_the_floor_is_never_refused(self):
        for name, shape in SHAPES.items():
            body = rig_auto_body.Body(*wearing(shape, tail_on_floor))
            with self.subTest(shape=name, extents=extents(body)):
                self.assertIsNone(body.lying())

    def test_the_accessories_reach_past_what_the_old_extent_gate_allowed(self):
        """Each case is one the extent gate (depth over 0.6 or width over 1.6 of the height) refused."""
        shape = S.DEVELOPMENT["adult_a"]
        across, depth = extents(rig_auto_body.Body(*wearing(shape, gown)))
        self.assertGreater(depth, 0.6)
        self.assertGreater(extents(rig_auto_body.Body(*wearing(shape, wings)))[0], 1.6)
        for tail in (tail_held, tail_on_floor):
            self.assertGreater(extents(rig_auto_body.Body(*wearing(shape, tail)))[1], 1.0)


def _turned(vertices, axis):
    if axis == "X":   # about X: lying along Y
        turn = np.array([[1.0, 0, 0], [0, 0, -1.0], [0, 1.0, 0]])
    else:             # about Y: lying along X
        turn = np.array([[0, 0, 1.0], [0, 1.0, 0], [-1.0, 0, 0]])
    return vertices @ turn.T


class Lying(unittest.TestCase):
    def test_a_character_lying_along_its_facing_axis_is_refused(self):
        """Laid down about the axis across it (a Y-up import): along Y for one facing Y, along X for one facing X.
        Laid about the other axis it lies on its side, which has a standing body's extents (its finder note says)."""
        for name, shape in SHAPES.items():
            vertices, triangles, _ = S.build(shape)
            axis = "X" if shape["face"] in ("-Y", "+Y") else "Y"
            with self.subTest(shape=name, axis=axis):
                self.assertIsNotNone(rig_auto_body.Body(_turned(vertices, axis), triangles).lying())

    def test_a_lying_character_with_wings_is_refused(self):
        """Lying with wings it is still far longer than tall: refused. (Lying on its back with a tail held straight up
        is a known limit, doc/angelo/rigging.rst: no longer than tall, and the tail can pass for a leg.)"""
        for name in ("adult_a", "child_a", "lanky_a40_my"):
            shape = SHAPES[name]
            winged = rig_auto_body.Body(_turned(wearing(shape, wings)[0], "X"), wearing(shape, wings)[1])
            with self.subTest(shape=name, winged=extents(winged)):
                self.assertIsNotNone(winged.lying())


    # Lying on its back, a tail held straight up (or down, raised on it): no longer than tall. Where its tail passes
    # for a leg at the shins, the ankles still do not part, so it is doubted; where no two legs show at all it is a
    # gown's case (no cheap separator), and only the finder's note reaches the receipt. Recorded at 2026-11-28.
    TAIL_UP = {"adult_a": "doubted", "child_a": "noted", "lanky_a40_my": "doubted"}

    def test_a_lying_character_with_a_tail_held_up_has_its_recorded_outcome(self):
        def outcome(body):
            if body.lying() is not None:
                return "refused"
            if body.upright_doubt() is not None:
                return "doubted"
            return "noted" if any("no two legs" in note for note in body.notes) else "trusted"
        for name, expected in self.TAIL_UP.items():
            vertices, triangles = wearing(SHAPES[name], tail_held)
            with self.subTest(shape=name):
                self.assertEqual(expected, outcome(rig_auto_body.Body(_turned(vertices, "X"), triangles)))


class FourLegs(unittest.TestCase):
    def test_a_four_legged_body_is_never_refused_and_never_vouched_for(self):
        """Narrow stances (legs 0.15-0.2 of the height apart) and bodies no longer than tall (deer, giraffe) included:
        the shin band cuts four leg-sized sections (five with a tail), never two."""
        for name, q in S.QUADRUPEDS.items():
            for face in S.FACING:
                body = rig_auto_body.Body(*S.build_quadruped(q, face))
                with self.subTest(animal=name, face=face, extents=extents(body)):
                    self.assertGreaterEqual(body.sections(), 4)
                    self.assertFalse(body.two_legs())
                    self.assertIsNone(body.lying())
                    self.assertIsNotNone(body.upright_doubt())

    def test_a_standing_biped_cuts_two_leg_sections(self):
        """Two legs apart are two sections (a gown's hem around them is not leg-sized); a lying body's slice is none."""
        for name, shape in SHAPES.items():
            vertices, triangles, _ = S.build(shape)
            with self.subTest(shape=name):
                self.assertEqual(2, rig_auto_body.Body(vertices, triangles).sections())
                self.assertEqual(2, rig_auto_body.Body(*wearing(shape, gown)).sections())


class Doubt(unittest.TestCase):
    def test_a_body_the_gate_doubts_has_every_marker_to_check(self):
        from angelo_agent import rig_auto_review
        markers = {"HIP_L": (0.1, 0.0, 0.5), "HIP_R": (-0.1, 0.0, 0.5), "NECK": (0.0, 0.0, 0.9)}
        doubted = type("Body", (), {"height": 1.0, "upright_doubt": lambda self: 1.4})()
        trusted = type("Body", (), {"height": 1.0, "upright_doubt": lambda self: None})()

        def said(body):   # the rule under test only (the others measure a real body's points)
            return rig_auto_review.doubtful(markers, body, ("upright",))
        self.assertTrue(all("upright" in rules for rules in said(doubted).values()))
        self.assertEqual(set(markers), set(said(doubted)))
        self.assertFalse(any("upright" in rules for rules in said(trusted).values()))


if __name__ == "__main__":
    unittest.main()
