# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hips on a control rig whose legs hang from a non-deforming bone (no Blender; doc/angelo/engine_skeleton.rst).

A generated Rigify rig parents its deforming thighs to a non-deforming bone, so the rig check takes Hips as the
deforming bone nearest the tops of both legs. Rigify's two deforming pelvis bones start exactly where its first spine
bone starts: on a wide-hipped character a pelvis bone's head is as near (to floating-point noise) as the spine's, and
taking it left the whole upper body unmapped ("nothing above Hips: no spine") on a held-out auto-rigged character
(heavy_a30_py, native-autorig 2026-11-26). Among bones that near, Hips is the one that carries the body above it:
whose bones reach highest, then the most bones. A tail or a skirt chain starting beside the spine has more bones than
a finger-less upper body (12 here) but never reaches above the hips (the delta review of 472f919ee19, S-b); a tail
held straight up reaches above the head but never forks, as a chest does into a neck and arms (review of d1bac1635e9,
N4), so forking ranks first. The rule holds with longer or shorter legs, a longer torso and at any scale.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent.skeleton_roles import map_roles  # noqa: E402
from test_native_engine_skeleton import Builder, FORWARD  # noqa: E402


class Proportioned(Builder):
    """The builder with the legs (below the hips at 1.0 m) ``legs`` times as long and the body above them ``torso``
    times as long, the hips lifted with the legs."""

    def __init__(self, legs=1.0, torso=1.0):
        super().__init__()
        self.legs, self.torso = legs, torso

    def _z(self, point):
        x, y, z = point
        return (x, y, z * self.legs if z < 1.0 else self.legs + (z - 1.0) * self.torso)

    def add(self, name, parent, head, tail, hint=FORWARD, deform=True):
        return super().add(name, parent, self._z(head), self._z(tail), hint, deform)


def chain(b, parent, name, start, step, count):
    """``count`` deforming bones from ``start``, each ``step`` long, parented in a row under ``parent``."""
    head = np.array(start, float)
    for k in range(count):
        parent = b.add("%s.%02d" % (name, k), parent, tuple(head), tuple(head + step))
        head = head + step
    return parent


def control_rig(pelvis_first, hip_width=0.1, noise=0.0, legs=1.0, torso=1.0, extra=None):
    """A humanoid whose thighs hang from a non-deforming 'torso' bone at the hips, with two deforming pelvis bones
    starting where the first spine bone starts (``noise`` metres off it), listed before or after the spine. ``extra``
    adds chains under the torso bone (a tail, a skirt)."""
    b = Proportioned(legs, torso)
    root = b.add("root", None, (0, 0, 0), (0, -0.25, 0), deform=False)
    torso = b.add("torso", root, (0, 0, 1.0), (0, 0.1, 1.0), deform=False)

    def pelvis():
        for side, sign in (("L", 1.0), ("R", -1.0)):
            b.add("pelvis." + side, torso, (noise * sign, 0, 1.0), (sign * hip_width, -0.05, 0.95))

    if pelvis_first:
        pelvis()
    spine = b.add("spine", torso, (0, 0, 1.0), (0, 0, 1.12))
    if not pelvis_first:
        pelvis()
    chest = b.add("chest", spine, (0, 0, 1.12), (0, 0, 1.35))
    neck = b.add("neck", chest, (0, 0, 1.35), (0, 0, 1.45))
    b.add("head", neck, (0, 0, 1.45), (0, 0, 1.7))
    for side, sign in (("L", 1.0), ("R", -1.0)):
        clavicle = b.add("shoulder." + side, chest, (sign * 0.02, 0, 1.42), (sign * 0.15, 0, 1.42))
        upper = b.add("upper_arm." + side, clavicle, (sign * 0.15, 0, 1.42), (sign * 0.43, 0, 1.42))
        lower = b.add("forearm." + side, upper, (sign * 0.43, 0, 1.42), (sign * 0.68, 0, 1.42))
        b.add("hand." + side, lower, (sign * 0.68, 0, 1.42), (sign * 0.76, 0, 1.42))
        hip = (sign * hip_width, 0, 0.95)
        thigh = b.add("thigh." + side, torso, hip, (sign * hip_width, -0.01, 0.52))
        shin = b.add("shin." + side, thigh, (sign * hip_width, -0.01, 0.52), (sign * hip_width, 0.02, 0.08), -FORWARD)
        foot = b.add("foot." + side, shin, (sign * hip_width, 0.02, 0.08), (sign * hip_width, -0.12, 0.02))
        b.add("toe." + side, foot, (sign * hip_width, -0.12, 0.02), (sign * hip_width, -0.2, 0.0))
    if extra:
        extra(b, torso)
    return b


class HipsTies(unittest.TestCase):
    def roles(self, rig):
        mapping = map_roles(rig)
        return {role: rig.names[i] for role, i in mapping.roles.items()}

    def test_the_spine_bone_wins_a_tie_with_a_pelvis_bone(self):
        for pelvis_first in (True, False):
            for hip_width in (0.08, 0.1, 0.16):
                for noise in (0.0, 1e-7, -1e-7):
                    with self.subTest(pelvis_first=pelvis_first, hip_width=hip_width, noise=noise):
                        roles = self.roles(control_rig(pelvis_first, hip_width, noise).rig())
                        self.assertEqual(roles.get("Hips"), "spine")
                        for role in ("Spine", "Head", "LeftUpperArm", "RightHand", "LeftUpperLeg"):
                            self.assertIn(role, roles)

    def test_a_tail_or_skirt_beside_the_spine_never_takes_hips(self):
        def tail(b, torso):   # 16 bones back and down from beside the spine's head
            chain(b, torso, "tail", (0, 0.01, 1.0), (0, 0.06, -0.03), 16)

        def skirt(b, torso):   # four 5-bone chains hanging from beside the spine's head
            for k, (dx, dy) in enumerate(((0.06, 0.0), (-0.06, 0.0), (0.0, 0.06), (0.0, -0.06))):
                chain(b, torso, "skirt%d" % k, (dx * 0.1, dy * 0.1, 0.995), (dx, dy, -0.09), 5)
        def tail_up(b, torso):   # 16 bones straight up from beside the spine's head, past the head (N4)
            chain(b, torso, "tail", (0, 0.01, 1.0), (0, 0.005, 0.06), 16)
        for extra in (tail, skirt, tail_up):
            for pelvis_first in (True, False):
                with self.subTest(extra=extra.__name__, pelvis_first=pelvis_first):
                    roles = self.roles(control_rig(pelvis_first, extra=extra).rig())
                    self.assertEqual(roles.get("Hips"), "spine")
                    for role in ("Spine", "Head", "LeftUpperArm", "RightHand", "LeftUpperLeg"):
                        self.assertIn(role, roles)

    def test_the_tie_holds_across_proportions_and_scale(self):
        for legs, torso in ((0.8, 1.0), (1.2, 1.0), (1.4, 1.0), (1.0, 0.85), (1.0, 1.2), (1.2, 0.85)):
            for scale in (0.01, 1.0, 100.0):
                with self.subTest(legs=legs, torso=torso, scale=scale):
                    builder = control_rig(True, legs=legs, torso=torso,
                                          extra=lambda b, t: chain(b, t, "tail", (0, 0.01, 1.0), (0, 0.06, -0.03), 16))
                    roles = self.roles(builder.rig(scale=scale))
                    self.assertEqual(roles.get("Hips"), "spine")
                    self.assertEqual(roles.get("Head"), "head")


if __name__ == "__main__":
    unittest.main()
