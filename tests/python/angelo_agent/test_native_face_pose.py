# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions on posed bodies, without Blender
(doc/angelo/face_expressions.rst, "Finding the head").

* A body standing in a pose (an arm swung up, a step taken) is not mirror-symmetric: the face's side-to-side axis
  comes from whichever of the whole mesh and the head alone mirrors itself better (``face_rig_facing``). A head
  turned on its shoulders is a documented limit (doc/angelo/face_expressions.rst): no reading of the two separates
  it from a head whose hair is lopsided.
Figures are built from ``test_native_face_body``'s boxes and rings round ``face_rig_heads``' head, at several sizes,
turns and poses, so no rule fits one figure; real characters are the lane's held-out sets.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import face_rig_facing as facing, face_rig_landmarks as landmarks, face_rig_spec as spec  # noqa: E402
from test_native_face_body import TURNS, body  # noqa: E402

UP = np.array([0.0, 0.0, 1.0])


def truth_facing(turn):
    toward = np.array([0.0, -1.0, 0.0])
    return toward if turn is None else turn @ toward


def assert_on_face(case, found, truth, names=("EYE_L", "EYE_R", "NOSE_TIP", "MOUTH_L", "MOUTH_R"), reach=0.3):
    spacing = np.linalg.norm(truth["EYE_L"] - truth["EYE_R"])
    for name in names:
        off = np.linalg.norm(np.asarray(found.landmarks[name]) - truth[name])
        case.assertLess(off, reach * spacing, "%s is %.2f eye spacings off" % (name, off / spacing))
    spec.validate(found.landmarks)


class Posed(unittest.TestCase):
    def test_a_posed_body_faces_where_its_head_does(self):
        for turn in TURNS:
            for size, pose in ((1.0, 1.0), (0.02, 0.7), (170.0, 1.0)):
                pts, tris, truth = body(size, turn, (2.0, 1.0, -0.3), pose=pose, cuts=12)
                found = landmarks.propose(pts, tris)
                self.assertGreater(float(np.asarray(found.forward) @ truth_facing(turn)), 0.99, (size, pose))
                assert_on_face(self, found, truth)

    def test_a_symmetric_body_keeps_the_body_axis(self):
        """Hair down one side makes the head alone lopsided; a standing body still mirrors itself and decides."""
        for turn in TURNS:
            pts, tris, truth = body(1.0, turn, cuts=12)
            side, span, by_head = facing.facing_axis(pts, tris, UP)
            self.assertFalse(by_head)
            self.assertGreater(abs(float(side @ truth_facing(turn))), 0.99)


if __name__ == "__main__":
    unittest.main()
