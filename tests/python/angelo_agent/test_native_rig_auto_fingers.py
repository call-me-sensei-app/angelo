# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers' fingertip markers (``rig_auto_fingers``), no Blender: unset fingertips follow the hand exactly as the
fitted metarig puts them; a set fingertip turns its finger from the knuckle onto it and moves nothing else; any
hand's reach bounds what is plausible; the agent may name fingertips; receipts say when fingers follow the hand.
The real metarig's numbers are pinned in Blender (test_blender_rig_auto's fingers case)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import rig_auto_fingers as fingers, rig_auto_fit, rig_auto_review  # noqa: E402


def hand_bones(side="L"):
    """The metarig's finger chains of ``side`` from ``REFERENCE`` (knuckle -> tip split in three), a hand bone, and
    nothing else: what ``rig_auto_fingers.fit`` reads."""
    wrist, ref = fingers.reference(side)
    bones = {"hand." + side: {"head": wrist, "tail": ref["MIDDLE"][0], "parent": None, "z_axis": np.array([0, 0, 1.0])}}
    for digit, chain in fingers.CHAINS.items():
        knuckle, tip = ref[digit]
        joints = [knuckle + (tip - knuckle) * k / 3.0 for k in range(4)]
        for k in range(3):
            bones["%s.%02d.%s" % (chain, k + 1, side)] = {"head": joints[k], "tail": joints[k + 1],
                                                           "parent": "hand." + side, "z_axis": np.array([0, 0, 1.0])}
    return bones


class Defaults(unittest.TestCase):
    def test_on_the_metarigs_own_hand_they_are_its_fingertips(self):
        for side in ("L", "R"):
            wrist, ref = fingers.reference(side)
            out = fingers.defaults({"WRIST_" + side: wrist, "HAND_TIP_" + side: ref["MIDDLE"][1]})
            for digit in fingers.DIGITS:
                with self.subTest(side=side, digit=digit):
                    self.assertTrue(np.allclose(out["%s_TIP_%s" % (digit, side)], ref[digit][1], atol=1e-9))

    def test_they_follow_the_hand_as_the_fit_moves_it(self):
        """Turned, scaled and moved, the hand's map carries every default the way it carries the metarig's hand."""
        wrist, ref = fingers.reference("L")
        hand = rig_auto_fit.Map(wrist, ref["MIDDLE"][1], np.array([0.3, -0.1, 0.9]), np.array([0.45, -0.12, 0.75]))
        out = fingers.defaults({"WRIST_L": hand.point(wrist), "HAND_TIP_L": hand.point(ref["MIDDLE"][1])})
        for digit in fingers.DIGITS:
            with self.subTest(digit=digit):
                self.assertTrue(np.allclose(out[digit + "_TIP_L"], hand.point(ref[digit][1]), atol=1e-9))

    def test_a_hand_without_its_markers_has_none(self):
        self.assertEqual(fingers.defaults({"WRIST_L": np.zeros(3)}), {})


class Fit(unittest.TestCase):
    def test_a_set_fingertip_turns_only_its_finger_onto_it(self):
        bones = hand_bones("L")
        wrist, ref = fingers.reference("L")
        hand = rig_auto_fit.Map(wrist, ref["MIDDLE"][1], wrist + 0.1, ref["MIDDLE"][1] + 0.1)
        maps, part = {"hand.L": hand}, {name: "hand.L" for name in bones}
        target = hand.point(ref["INDEX"][1]) + np.array([0.0, -0.02, 0.015])
        fingers.fit(bones, maps, part, {"INDEX_TIP_L": target})
        index = maps["INDEX_TIP_L"]
        self.assertTrue(np.allclose(index.point(bones["f_index.03.L"]["tail"]), target, atol=1e-9))
        self.assertTrue(np.allclose(index.point(bones["f_index.01.L"]["head"]),
                                    hand.point(bones["f_index.01.L"]["head"]), atol=1e-9))
        self.assertEqual({part["f_index.%02d.L" % k] for k in (1, 2, 3)}, {"INDEX_TIP_L"})
        others = {n for n in bones if not n.startswith("f_index")}
        self.assertEqual({part[n] for n in others}, {"hand.L"})

    def test_nothing_set_changes_nothing(self):
        bones = hand_bones("R")
        maps, part = {"hand.R": object()}, {name: "hand.R" for name in bones}
        fingers.fit(bones, maps, part, {"WRIST_R": np.zeros(3)})
        self.assertEqual(set(maps), {"hand.R"})
        self.assertEqual(set(part.values()), {"hand.R"})


class Doubt(unittest.TestCase):
    def markers(self):
        wrist, ref = fingers.reference("L")
        return {"WRIST_L": wrist, "HAND_TIP_L": ref["MIDDLE"][1], **{d + "_TIP_L": ref[d][1] for d in fingers.DIGITS}}

    def test_a_hands_own_tips_are_not_doubtful(self):
        m = self.markers()
        self.assertEqual(fingers.doubtful(m, set(fingers.MARKERS[:4])), [])

    def test_out_of_reach_and_across_the_body_are_named(self):
        m = self.markers()
        length = float(np.linalg.norm(m["HAND_TIP_L"] - m["WRIST_L"]))
        m["THUMB_TIP_L"] = m["WRIST_L"] + np.array([0.0, 0.0, -2.0 * length])      # far off
        m["INDEX_TIP_L"] = m["WRIST_L"] + np.array([0.0, 0.0, -0.1 * length])      # on the wrist
        m["RING_TIP_L"] = np.array([-0.5, m["WRIST_L"][1], m["WRIST_L"][2]])        # the other side of the body
        self.assertEqual(fingers.doubtful(m, {"THUMB_TIP_L", "INDEX_TIP_L", "RING_TIP_L", "PINKY_TIP_L"}),
                         ["INDEX_TIP_L", "RING_TIP_L", "THUMB_TIP_L"])

    def test_unset_tips_are_never_judged(self):
        m = self.markers()
        m["THUMB_TIP_L"] = m["WRIST_L"] + 5.0
        self.assertEqual(fingers.doubtful(m, set()), [])


class SeparatedHands(unittest.TestCase):
    """Unlabelled shafts with a splayed thumb, independent of the two native mesh fixtures."""

    @staticmethod
    def fan(count=5):
        from rig_auto_shapes import tube
        points, triangles = [], []
        for w, end in ((-0.19, 0.92), (-0.05, 1.0), (0.08, 0.96), (0.19, 0.84), (-0.34, 0.62))[:count]:
            start = 0.48 if end > 0.8 else 0.3
            v, t = tube((w * 0.8, start, 0), (w, end, 0), 0.045, 0.036, rings=12)
            triangles.extend(t + len(points))
            points.extend(v)
        return np.array(points), np.array(triangles)

    def test_rotated_mirrored_and_scaled_without_face_labels(self):
        from angelo_agent.rig_auto_digits import measure
        pts, tris = self.fan()
        for side, scale in ((1, 0.01), (-1, 3), (1, 100)):
            c, s = np.cos(1.8), np.sin(1.8)
            frame = scale * np.array([[side * c, 0, side * s], [s, 0, -c], [0, 1, 0]])
            wrist = np.array([2., -3., 5.])
            hand = measure(pts @ frame + wrist, tris, wrist, wrist + frame[1], side)
            self.assertIsNotNone(hand)
            for key, w in zip(("THUMB", "INDEX", "MIDDLE", "RING", "PINKY"), (-0.34, -0.19, -0.05, 0.08, 0.19)):
                across = (hand["fingers"][key][1] - wrist) @ frame[0] / scale ** 2
                self.assertAlmostEqual(across, w, delta=0.02)
            markers = {"WRIST_L": wrist, "HAND_TIP_L": wrist + frame[2]}
            placed = fingers.defaults(markers, {"L": hand})
            for key in fingers.DIGITS:
                offset = placed[key + "_TIP_L"] - wrist
                self.assertGreater(offset @ frame[2], 0.5 * scale ** 2)

    def test_missing_thumb_or_mitten_keeps_manual_markers(self):
        from angelo_agent.rig_auto_digits import measure
        for count in (1, 3, 4):
            points, tris = self.fan(count)
            self.assertIsNone(measure(points, tris, np.zeros(3), np.array([0., 1., 0.]), 1))


class AgentNames(unittest.TestCase):
    def test_the_agent_may_name_fingertips(self):
        text = json.dumps({name: [0.1, 0.2, 0.3] for name in fingers.MARKERS})
        self.assertEqual(sorted(rig_auto_review.given_markers(text)), sorted(fingers.MARKERS))


class Receipts(unittest.TestCase):
    def test_each_receipt_is_one_literal_and_says_when_fingers_follow_the_hand(self):
        tree = ast.parse((ROOT / "scripts/addons_core/angelo_agent/rig_auto_receipt.py").read_text(encoding="utf-8"))
        rigged = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "rigged")
        texts = []
        for node in [n for n in ast.walk(rigged) if isinstance(n, ast.Return)]:
            value = node.value
            self.assertTrue(isinstance(value, ast.Call) and getattr(value.func, "id", "") == "rpt_", ast.dump(value))
            self.assertIsInstance(value.args[0], ast.Constant)
            texts.append(value.args[0].value)
        self.assertEqual(len(texts), 8)
        self.assertEqual(sum("Fingers without a fingertip marker follow the hand's line" in t for t in texts), 4)
        self.assertFalse(any("Fingers weren't fitted" in t for t in texts))


if __name__ == "__main__":
    unittest.main()
