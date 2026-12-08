# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers only through the person's review of its markers (doc/angelo/rigging.rst, "Rig from Markers"), no Blender:

* ``rig_auto_review.complete``: every marker the rig needs is shown. A landmark found keeps its place; one not found
  is mirrored from its other side when that side was found, else put at a default spot in proportion to the
  character's height (on the body's midline and floor); either way it is marked guessed until the person moves it.
* ``rig_auto_review.doubtful`` names the markers that break a rule any standing A or T pose keeps, so a marker found
  in the wrong place (a hood read as the head, a sleeve as the hand) is shown "to check" like a guess (the break-it
  of 187375ca829, S1). Correct bodies get none; each kind of misplacement is named. Its evidence on the reviewer's
  independent bodies and a frozen held-out set is in the lane's notes; these tests pin the rules.
* The opening view frames the body whole at any region shape (S4); markers on one spot take turns on repeated
  presses, and the foot's default spots differ in the front view (S3).
* An agent never opens or builds (M1, M2, S5, S7; source-level, as bpy is a stand-in here): both invokes refuse agent
  code first, the wrapper never hands back the modal's status, Enter needs the person's own pointer in the view,
  the builder is a ``grant_guard.entry``, and the + row opens through the wrapper.
* The receipt is one translatable sentence per case (never two joined by a bare space: the fallback re-read of
  4bc31c7f8e6), and it says which hollow markers were never moved.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import rig_auto_landmarks, rig_auto_review  # noqa: E402
import rig_auto_shapes  # noqa: E402


def found(shape):
    vertices, triangles, _ = rig_auto_shapes.build(shape)
    return rig_auto_landmarks.find(vertices, triangles)


class Complete(unittest.TestCase):
    def setUp(self):
        from angelo_agent import rig_auto_review
        self.review = rig_auto_review
        self.found = found(rig_auto_shapes.DEVELOPMENT["adult_t"])
        self.points = dict(self.found.points)

    def complete(self, points):
        return self.review.complete(points, self.found.body)

    def test_every_marker_is_shown(self):
        markers, guessed = self.complete({})
        self.assertEqual(set(markers), set(rig_auto_landmarks.MARKERS))
        self.assertEqual(guessed, set(rig_auto_landmarks.MARKERS))

    def test_found_markers_keep_their_place_and_are_not_guessed(self):
        markers, guessed = self.complete(self.points)
        self.assertEqual(guessed, set(rig_auto_landmarks.MARKERS) - set(self.points))
        for name in rig_auto_landmarks.MARKERS:
            if name in self.points:
                self.assertLess(float(np.linalg.norm(markers[name] - self.points[name])), 1e-9)

    def test_a_missing_marker_mirrors_its_found_other_side(self):
        points = {k: v for k, v in self.points.items() if not k.endswith("_L")}
        markers, guessed = self.complete(points)
        for name in [k for k in rig_auto_landmarks.MARKERS if k.endswith("_L")]:
            with self.subTest(marker=name):
                self.assertIn(name, guessed)
                other = self.points[name[:-2] + "_R"]
                self.assertLess(float(np.linalg.norm(markers[name] - other * np.array([-1.0, 1.0, 1.0]))), 1e-9)

    def test_a_marker_missing_on_both_sides_sits_on_the_body_in_proportion(self):
        height = self.found.body.height
        points = {k: v for k, v in self.points.items() if not k.startswith(("ELBOW", "WRIST", "HAND_TIP"))}
        markers, guessed = self.complete(points)
        for name in ("ELBOW_L", "ELBOW_R", "WRIST_L", "WRIST_R", "HAND_TIP_L", "HAND_TIP_R"):
            with self.subTest(marker=name):
                self.assertIn(name, guessed)
                x, _, z = markers[name]
                self.assertTrue(0.0 < z < height and abs(x) < 0.5 * height, markers[name])
                self.assertGreater(x * (1 if name.endswith("_L") else -1), 0.0)   # On its own side.


def complete_found(shape):
    from angelo_agent import rig_auto_review
    f = found(shape)
    markers, _ = rig_auto_review.complete(f.points, f.body)
    return f, markers


class Doubt(unittest.TestCase):
    def setUp(self):
        from angelo_agent import rig_auto_review
        self.review = rig_auto_review
        self.found, self.markers = complete_found(rig_auto_shapes.DEVELOPMENT["adult_a"])
        self.h = self.found.body.height

    def doubt(self, **moved):
        markers = dict(self.markers)
        for name, offset in moved.items():
            markers[name] = markers[name] + np.asarray(offset, float) * self.h
        return self.review.doubtful(markers, self.found.body)

    def test_correct_bodies_have_no_doubtful_marker(self):
        for name, shape in list(rig_auto_shapes.DEVELOPMENT.items()) + list(rig_auto_shapes.SEEN.items()):
            with self.subTest(shape=name):
                f, markers = complete_found(shape)
                self.assertEqual(self.review.doubtful(markers, f.body), {})

    def test_each_kind_of_misplacement_is_named(self):
        m, h = self.markers, self.h
        cases = {
            "hand tip on the head": ("HAND_TIP_L", dict(HAND_TIP_L=(m["HEAD_TOP"] - m["HAND_TIP_L"]) / h)),
            "wrist on the hip": ("WRIST_L", dict(WRIST_L=(m["HIP_L"] - m["WRIST_L"]) / h)),
            "shoulder dropped": ("SHOULDER_L", dict(SHOULDER_L=(0.0, 0.0, -0.2))),
            "elbows on wings behind": ("ELBOW_L", dict(ELBOW_L=(0.0, 0.15, 0.0), ELBOW_R=(0.0, 0.15, 0.0))),
            "hips on a skirt's hem": ("HIP_L", dict(HIP_L=(0.0, 0.0, -0.15), HIP_R=(0.0, 0.0, -0.15))),
            "arm folded back": ("WRIST_L", dict(WRIST_L=(m["SHOULDER_L"] - m["WRIST_L"]) / h * 0.8)),
            "elbow across the midline": ("ELBOW_L", dict(ELBOW_L=(-2 * m["ELBOW_L"][0] / h, 0.0, 0.0))),
            "arm climbing": ("ELBOW_L", dict(ELBOW_L=(0.0, 0.0, 0.12))),
        }
        for case, (name, moved) in cases.items():
            with self.subTest(case=case):
                self.assertIn(name, self.doubt(**moved))

    def test_a_proportion_rule_never_blames_an_ankle_on_the_floor(self):
        doubt = self.doubt(KNEE_L=(0.0, 0.0, -0.17), HIP_L=(0.0, 0.0, -0.2))
        self.assertIn("KNEE_L", doubt)
        self.assertNotIn("ANKLE_L", doubt)


class View(unittest.TestCase):
    def test_the_body_fits_whatever_the_region_shape(self):
        from angelo_agent import rig_auto_review
        lens, width, height = 50.0, 0.9, 1.8
        for region in ((1920, 400), (2560, 700), (900, 900), (500, 1400)):
            with self.subTest(region=region):
                d = rig_auto_review.fit_distance(width, height, *region, lens)
                long_side = 2.0 * d * 36.0 / lens   # Blender's orthographic view across the region's longer side
                w_px, h_px = region
                shown = (long_side, long_side * h_px / w_px) if w_px >= h_px else (long_side * w_px / h_px,
                                                                                  long_side)
                self.assertGreaterEqual(shown[0], width - 1e-9)
                self.assertGreaterEqual(shown[1], height - 1e-9)
                self.assertLess(min(shown[0] / width, shown[1] / height), 1.2)   # Framed, not lost in space.

    def test_the_body_stays_between_the_bands(self):
        """The hint's band at the bottom of the view and the overlays' band at its top are kept clear: the body is
        framed in the rest of the region, whichever band is the larger and whatever the region's shape."""
        from angelo_agent import rig_auto_review
        lens, width, height = 50.0, 0.9, 1.8
        for band, top in ((96.0, 0.0), (112.0, 64.0), (40.0, 150.0), (0.0, 0.0)):
            for w_px, h_px in ((1245, 1025), (1920, 420), (700, 1300), (665, 640)):
                with self.subTest(band=band, top=top, region=(w_px, h_px)):
                    d, shift = rig_auto_review.fit_view(width, height, w_px, h_px, lens, band=band, top=top)
                    per_px = 2.0 * d * 36.0 / lens / max(w_px, h_px)   # Scene units per pixel.
                    bottom_px = h_px / 2.0 - (height / 2.0 - shift) / per_px   # The feet, from the region's bottom.
                    top_px = h_px / 2.0 + (height / 2.0 + shift) / per_px      # The head, from the region's bottom.
                    self.assertGreaterEqual(bottom_px, band - 1e-6)
                    self.assertLessEqual(top_px, h_px - top + 1e-6)
                    self.assertLessEqual(width / per_px, w_px + 1e-6)

    def test_presses_on_one_spot_take_turns(self):
        from angelo_agent import rig_auto_review
        near = ["HEEL_L", "BALL_L", "TOE_L"]
        picks = [rig_auto_review.cycle(near, None)]
        for _ in range(3):
            picks.append(rig_auto_review.cycle(near, picks[-1]))
        self.assertEqual(picks, ["HEEL_L", "BALL_L", "TOE_L", "HEEL_L"])
        self.assertEqual(rig_auto_review.cycle(near, "WRIST_L"), "HEEL_L")
        self.assertIsNone(rig_auto_review.cycle([], "HEEL_L"))

    def test_default_foot_spots_differ_in_the_front_view(self):
        from angelo_agent import rig_auto_review
        f = found(rig_auto_shapes.DEVELOPMENT["adult_t"])
        markers, _ = rig_auto_review.complete({}, f.body)
        for s in ("_L", "_R"):
            spots = {(round(float(markers[n + s][0]), 6), round(float(markers[n + s][2]), 6))
                     for n in ("ANKLE", "HEEL", "BALL", "TOE")}
            self.assertEqual(len(spots), 4)


def source(name):
    return (ROOT / "scripts/addons_core/angelo_agent" / name).read_text(encoding="utf-8")


def function(tree, name, owner=None):
    scope = tree if owner is None else next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)
                                            and n.name == owner)
    return next(n for n in ast.walk(scope) if isinstance(n, ast.FunctionDef) and n.name == name)


class AgentNeverBuilds(unittest.TestCase):
    def setUp(self):
        self.markers = ast.parse(source("rig_auto_markers.py"))
        self.ops = ast.parse(source("rigging_ops.py"))

    def test_the_refusal_asks_about_agent_code_first(self):
        first = function(self.markers, "refusal").body[1]   # After the docstring.
        self.assertIn("rig_auto.agent_acting()", ast.unparse(first.test))
        self.assertIn("grant_guard.inside_agent_code()", ast.unparse(function(ast.parse(source("rig_auto.py")),
                                                                              "agent_acting")))

    def test_both_invokes_refuse_before_anything_happens(self):
        for tree, owner, call in ((self.markers, "ANGELO_OT_auto_rig_markers", "refusal(context, obj)"),
                                  (self.ops, "ANGELO_OT_auto_rig", "rig_auto_markers.refusal(context, obj)")):
            with self.subTest(operator=owner):
                text = ast.unparse(function(tree, "invoke", owner))
                self.assertIn(call, text)
                for later in ("mode_set", "modal_handler_add", "auto_rig_markers('INVOKE_DEFAULT'", "select_set"):
                    if later in text:
                        self.assertLess(text.index(call), text.index(later), later)

    def test_the_wrapper_never_returns_the_modals_status(self):
        invoke = function(self.ops, "invoke", "ANGELO_OT_auto_rig")
        for node in (n for n in ast.walk(invoke) if isinstance(n, ast.Return)):
            text = ast.unparse(node.value)
            self.assertTrue(text in ("{'CANCELLED'}", "{'INTERFACE'} if 'RUNNING_MODAL' in result else {'CANCELLED'}"),
                            text)

    def test_enter_builds_only_after_the_persons_own_pointer(self):
        modal = ast.unparse(function(self.markers, "modal", "ANGELO_OT_auto_rig_markers"))
        enter = modal[modal.index("('RET', 'NUMPAD_ENTER')"):]
        self.assertLess(enter.index("_session.armed"), enter.index("self._build(context)"))
        self.assertIn("_session.armed = True", modal[modal.index("'MOUSEMOVE'"):modal.index("('RET', 'NUMPAD_ENTER')")])

    def test_the_builder_and_its_inner_build_are_grant_entries(self):
        tree = ast.parse(source("rig_auto.py"))
        wrapped = {ast.unparse(n) for n in tree.body if isinstance(n, ast.Assign)}
        self.assertIn("build = grant_guard.entry(build)", wrapped)
        self.assertIn("_build = grant_guard.entry(_build)", wrapped)
        self.assertIn("agent_acting()", ast.unparse(function(tree, "record_checked")))

    def test_the_plus_row_opens_through_the_wrapper(self):
        register = ast.unparse(function(self.ops, "register"))
        row = register[register.index("'rig_auto'"):]
        self.assertIn("operator='angelo.auto_rig'", row[:row.index("owner=")])


class GivenMarkers(unittest.TestCase):
    """The agent's own markers (``auto_rig_propose(markers=...)``): marker names to world points, or a refusal that
    names what is wrong; never a partial read."""

    def test_named_world_points_are_read(self):
        given = rig_auto_review.given_markers('{"WRIST_L": [0.4, -0.02, 1.1], "KNEE_R": [-0.1, 0, 0.5]}')
        self.assertEqual(sorted(given), ["KNEE_R", "WRIST_L"])
        self.assertTrue(np.allclose(given["WRIST_L"], [0.4, -0.02, 1.1]))
        self.assertEqual(rig_auto_review.given_markers(""), {})
        self.assertEqual(rig_auto_review.given_markers("{}"), {})

    def test_every_marker_name_is_accepted(self):
        text = "{%s}" % ", ".join('"%s": [0, 0, %d]' % (n, i) for i, n in enumerate(rig_auto_landmarks.MARKERS))
        self.assertEqual(sorted(rig_auto_review.given_markers(text)), sorted(rig_auto_landmarks.MARKERS))

    def test_what_is_wrong_is_named(self):
        cases = (("[1, 2, 3]", ("markers_json",)), ("{not json", ("markers_json",)),
                 ('{"ELBOW": [0, 0, 1], "Wrist_L": [0, 0, 1]}', ("markers_unknown", "ELBOW", "Wrist_L")),
                 ('{"WRIST_L": [0, 1], "KNEE_L": [0, "a", 1], "HIP_L": [0, 0, NaN], "NECK": [true, 0, 1]}',
                  ("markers_point", "HIP_L", "KNEE_L", "NECK", "WRIST_L")))
        for text, args in cases:
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as caught:
                    rig_auto_review.given_markers(text)
                self.assertEqual(caught.exception.args, args)

    def test_each_refusal_has_a_message(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/rig_edit.py").read_text(encoding="utf-8")
        for code in ("markers_json", "markers_unknown", "markers_point"):
            self.assertIn('"%s": rpt_(' % code, source)


if __name__ == "__main__":
    unittest.main()
