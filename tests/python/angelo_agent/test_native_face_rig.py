# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions without Blender (doc/angelo/face_expressions.rst): the ARKit list and names, landmark checks, the
face's frame, the proposed landmarks, part classification, the 52 generated shapes and their facts and checks.

Heads vary on purpose (``face_rig_heads``: sizes from 1 cm to 100 m, turned and tilted, with and without eye and
mouth openings, eyeballs, teeth, a tongue, wide cartoon mouths and large eyes) so no rule fits one head; the
held-out real meshes are ``test_blender_face_rig.py``'s.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
import warnings
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import (face_rig_board as board, face_rig_capture as capture, face_rig_facts as facts, face_rig_frame as frame_mod, face_rig_landmarks as landmarks,  # noqa: E402
                          face_rig_parts as parts_mod, face_rig_shapes as shapes, face_rig_spec as spec)
import face_rig_heads as heads  # noqa: E402

TURNS = (None, heads.rotation((0, 0, 1), 0.7), heads.rotation((1, 0.3, 0), -0.4))
VARIANTS = (
    dict(),
    dict(openings=False),
    dict(eyeballs=False),
    dict(openings=False, eyeballs=False),
    dict(size=0.01),
    dict(size=100.0, offset=(5.0, -3.0, 2.0)),
    dict(mouth_half=0.04, eye_spacing=0.075, eye_radius=0.02),   # A cartoon: wide mouth, big eyes far apart.
    dict(teeth=True, tongue=True),
)


def generated(head, use_truth=True):
    pts, tris, truth, parts = head
    marks = spec.validate(truth)
    found, radius, lids, _ = parts_mod.classify(pts, tris, marks)
    return pts, tris, marks, shapes.generate(pts, marks, found, radius, lids)


class Spec(unittest.TestCase):
    def test_fifty_two_arkit_names_in_pairs(self):
        self.assertEqual(len(spec.SHAPES), 52)
        self.assertEqual(len(set(spec.SHAPES)), 52)
        for name in spec.SHAPES:
            self.assertIn(spec.mirror_name(name), spec.SHAPES)
        self.assertEqual(sum(spec.side_of(n) == 1 for n in spec.SHAPES), 20)   # 18 sided + jawLeft, mouthLeft.

    def test_names_read_in_any_spelling(self):
        for text, want in (("EyeBlinkLeft", "eyeBlinkLeft"), ("eyeBlink_L", "eyeBlinkLeft"), ("eye_blink_R", "eyeBlinkRight"),
                           ("JAWOPEN", "jawOpen"), ("mouthSmile.L", "mouthSmileLeft"), ("tongue_out", "tongueOut"),
                           ("HeadYaw", None), ("Timecode", None), ("eyeBlink", None)):
            self.assertEqual(spec.canonical(text), want, text)

    def test_landmarks_checked_in_the_face_frame(self):
        _, _, truth, _ = heads.head()
        spec.validate(truth)
        _, _, turned, _ = heads.head(turn=TURNS[2], size=3.0)
        spec.validate(turned)
        swapped = dict(truth, MOUTH_L=truth["MOUTH_R"], MOUTH_R=truth["MOUTH_L"])
        with self.assertRaisesRegex(ValueError, "MOUTH_L"):
            spec.validate(swapped)
        eyes_swapped = dict(truth, EYE_L=truth["EYE_R"], EYE_R=truth["EYE_L"])
        with self.assertRaises(ValueError):
            spec.validate(eyes_swapped)
        with self.assertRaisesRegex(ValueError, "(?i)missing"):
            spec.validate({k: v for k, v in truth.items() if k != "CHIN"})
        with self.assertRaisesRegex(ValueError, "(?i)unknown"):
            spec.validate(dict(truth, EAR=(0, 0, 0)))
        with self.assertRaisesRegex(ValueError, "x, y, z"):
            spec.validate(dict(truth, CHIN=(0, float("nan"), 0)))


class Frames(unittest.TestCase):
    def test_frame_is_orthonormal_and_scaled_by_the_eyes(self):
        for turn in TURNS:
            _, _, truth, _ = heads.head(turn=turn, size=2.0)
            f = frame_mod.Frame.from_landmarks(truth)
            np.testing.assert_allclose(f.axes @ f.axes.T, np.eye(3), atol=1e-9)
            np.testing.assert_allclose(f.to_local(truth["EYE_L"]), [0.5, 0.0, 0.0], atol=1e-9)
            self.assertGreater(f.to_local(truth["NOSE_TIP"])[2], 0.0)
            p = np.random.default_rng(1).normal(size=(5, 3))
            np.testing.assert_allclose(f.to_head(f.to_local(p)), p, atol=1e-9)


class Proposal(unittest.TestCase):
    def test_cheeks_alone_do_not_define_mouth_corners(self):
        from angelo_agent import face_rig_closed
        across = np.tile([-0.65, 0.65], 3)
        height = np.repeat([0., 0.12, -0.12], 2)
        depth = np.repeat([0., 0.1, 0.1], 2)
        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            self.assertIsNone(face_rig_closed.corners(across, height, depth, 0., 0., 1.))

    def check(self, head, up=(0, 0, 1), forward=(0, -1, 0), tolerance=0.2, guessed_ok=False):
        pts, tris, truth, _ = head
        out = landmarks.propose(pts, tris, up, forward)
        spec.validate(out.landmarks)
        scale = np.linalg.norm(np.subtract(truth["EYE_L"], truth["EYE_R"]))
        for name in ("EYE_L", "EYE_R", "NOSE_TIP", "MOUTH_L", "MOUTH_R", "CHIN"):
            error = np.linalg.norm(np.subtract(out.landmarks[name], truth[name])) / scale
            broad = 1.5 if name == "CHIN" else 1.0   # A chin is a broad feature: any point of its front will do.
            limit = broad * (tolerance if out.status[name] == "FOUND" else (0.45 if guessed_ok else tolerance))
            self.assertLess(error, limit, "%s %s off by %.2f eye spacings" % (name, out.status[name], error))
        return out

    def test_openings_and_eyeballs_are_found(self):
        out = self.check(heads.head())
        for name in ("EYE_L", "EYE_R", "MOUTH_L", "MOUTH_R", "NOSE_TIP"):
            self.assertEqual(out.status[name], "FOUND", name)

    def test_eyeballs_without_openings(self):
        out = self.check(heads.head(openings=False), guessed_ok=True)
        self.assertEqual(out.status["EYE_L"], "FOUND")
        self.assertEqual(out.status["MOUTH_L"], "GUESSED")

    def test_openings_without_eyeballs(self):
        out = self.check(heads.head(eyeballs=False))
        self.assertEqual(out.status["EYE_L"], "FOUND")

    def test_closed_head_is_guessed_and_says_so(self):
        out = self.check(heads.head(openings=False, eyeballs=False), guessed_ok=True)
        self.assertEqual(out.status["EYE_L"], "GUESSED")
        self.assertTrue(any("bridge" in n for n in out.notes))

    def test_any_size_and_place(self):
        self.check(heads.head(size=0.01))
        self.check(heads.head(size=100.0, offset=(5.0, -3.0, 2.0)))

    def test_a_turned_head_with_its_own_directions(self):
        turn = TURNS[1]
        self.check(heads.head(turn=turn), up=turn @ [0, 0, 1], forward=turn @ [0, -1, 0])


    def test_the_way_the_face_looks_is_found(self):
        for angle in (0.0, np.pi / 2, np.pi, -np.pi / 2, 2.4):
            for variant in (dict(), dict(openings=False, eyeballs=False)):
                with self.subTest(angle=angle, variant=variant):
                    turn = heads.rotation((0, 0, 1), angle)
                    pts, tris, truth, _ = heads.head(turn=turn, **variant)
                    out = landmarks.propose(pts, tris)   # No forward given.
                    # Searched in 5 degree steps: within 3 degrees of the truth.
                    self.assertGreater(float(out.forward @ (turn @ [0, -1, 0])), np.cos(np.radians(3.0)))
                    self.check(heads.head(turn=turn, **variant), forward=out.forward, guessed_ok=True)


class Parts(unittest.TestCase):
    def test_continuous_skin_does_not_create_a_lid_gap_or_an_open_mouth(self):
        for size in (0.012, 0.020, 0.024):
            pts, tris, truth, _ = heads.head(openings=False, eye_radius=size)
            parts, _, lids, _ = parts_mod.classify(pts, tris, spec.validate(truth))
            self.assertIsNone(lids)
            self.assertFalse(parts["MOUTH_OPEN"])

    def test_cornea_requires_a_globe_and_moves_with_it(self):
        pts, tris, truth, labels = heads.head()
        eye = np.array(truth["EYE_R"])
        points, faces = heads._sphere(eye, 0.0125, rings=16, segments=32)
        faces = faces[(points[faces, 1] < eye[1] - 0.008).all(axis=1)]
        ids, index = np.unique(faces, return_inverse=True)
        pts = np.vstack((pts, points[ids]))
        cap = np.arange(len(pts) - len(ids), len(pts))
        tris = np.vstack((tris, cap[index.reshape(-1, 3)]))
        parts, radius, lids, _ = parts_mod.classify(pts, tris, spec.validate(truth))
        self.assertTrue(np.isin(cap, parts["EYE_R"]).all())
        self.assertTrue(np.isin(labels["EYE_R"], parts["EYE_R"]).all())
        out, _ = shapes.generate(pts, truth, parts, radius, lids, only={"eyeLookUpRight", "eyeBlinkRight"})
        self.assertLess(np.abs(out["eyeBlinkRight"][cap]).max(), 1e-10)
        self.assertGreater(np.linalg.norm(out["eyeLookUpRight"][cap], axis=1).min(), 0.002)

    def test_eyeballs_teeth_and_tongue_by_the_markers(self):
        pts, tris, truth, truth_parts = heads.head(teeth=True, tongue=True)
        found, radius, lids, _ = parts_mod.classify(pts, tris, spec.validate(truth))
        for key in ("EYE_L", "EYE_R", "TONGUE"):
            self.assertEqual(set(found[key].tolist()), set(np.concatenate([truth_parts[key]]).tolist()), key)
        self.assertEqual(len(found["RIGID"]), 2)
        self.assertAlmostEqual(radius, 0.012, delta=0.001)
        self.assertIsNotNone(lids)

    def test_a_round_part_away_from_the_eye_marker_is_not_an_eyeball(self):
        pts, tris, truth, _ = heads.head()
        moved = dict(truth, EYE_L=tuple(np.add(truth["EYE_L"], (0.0, 0.0, 0.02))),
                     EYE_R=tuple(np.add(truth["EYE_R"], (0.0, 0.0, 0.02))))
        found, radius, _, _ = parts_mod.classify(pts, tris, spec.validate(moved))
        self.assertEqual(len(found["EYE_L"]), 0)
        self.assertIsNone(radius)


class Shapes(unittest.TestCase):
    def test_resizing_one_globe_does_not_change_the_other_lid(self):
        pts, tris, truth, labels = heads.head()
        marks = spec.validate(truth)
        before = None
        for scale in (1.0, 1.4, 0.7):
            p = pts.copy()
            right = labels["EYE_R"]
            p[right] = marks["EYE_R"] + (p[right] - marks["EYE_R"]) * scale
            parts, radius, lids, _ = parts_mod.classify(p, tris, marks)
            out, _ = shapes.generate(p, marks, parts, radius, lids, only={"eyeBlinkLeft", "eyeWideLeft"})
            if before is None:
                before = out
            for name in out:
                np.testing.assert_allclose(out[name], before[name], atol=1e-10)

    def test_every_variant_passes_its_checks(self):
        for variant in VARIANTS:
            for turn in TURNS:
                with self.subTest(variant=variant, turn=turn is not None):
                    pts, tris, marks, (out, notes) = generated(heads.head(turn=turn, **variant))
                    self.assertEqual(set(out), set(spec.SHAPES))
                    measured = facts.measure(pts, tris, out, marks)
                    failed = [c for c in facts.checks(measured) if not c["passed"]]
                    self.assertFalse(failed, failed)

    def test_shapes_scale_with_the_head(self):
        _, _, _, (small, _) = generated(heads.head(size=0.5))
        _, _, _, (big, _) = generated(heads.head(size=2.0))
        for name in ("jawOpen", "eyeBlinkLeft", "mouthSmileRight"):
            np.testing.assert_allclose(big[name], 4.0 * small[name], rtol=1e-6, atol=1e-12)

    def test_a_turned_head_moves_the_same_way_in_its_own_frame(self):
        turn = TURNS[2]
        _, _, _, (upright, _) = generated(heads.head())
        _, _, _, (turned, _) = generated(heads.head(turn=turn))
        for name in ("jawOpen", "browInnerUp", "eyeLookUpLeft"):
            np.testing.assert_allclose(turned[name], upright[name] @ turn.T, atol=1e-9)

    def test_motions_mean_what_their_names_say(self):
        pts, tris, marks, (out, _) = generated(heads.head())
        f = frame_mod.Frame.from_landmarks(marks)
        local = f.to_local(pts)

        def mean_motion(name, where):
            d = f.to_local(pts + out[name]) - local
            return d[where].mean(axis=0)

        below_mouth = np.linalg.norm(local - f.to_local(marks["CHIN"]), axis=1) < 0.15
        self.assertLess(mean_motion("jawOpen", below_mouth)[1], -0.05)   # The chin goes down.
        left_corner = np.linalg.norm(local - f.to_local(marks["MOUTH_L"]), axis=1) < 0.08
        self.assertGreater(mean_motion("mouthSmileLeft", left_corner)[1], 0.03)   # The left corner goes up.
        self.assertLess(mean_motion("mouthFrownLeft", left_corner)[1], -0.03)
        self.assertGreater(mean_motion("mouthLeft", left_corner)[0], 0.02)   # Towards the character's left.
        right_corner = np.linalg.norm(local - f.to_local(marks["MOUTH_R"]), axis=1) < 0.08
        self.assertLess(np.abs(mean_motion("mouthSmileLeft", right_corner)).max(), 0.005)   # The other side stays.
        eye = f.to_local(marks["EYE_L"])
        lid = (np.linalg.norm(local - eye, axis=1) < 0.35) & (local[:, 1] > eye[1] + 0.12) & (local[:, 2] > eye[2])
        self.assertLess(mean_motion("eyeBlinkLeft", lid)[1], 0.0)   # The upper lid comes down,
        self.assertGreater(mean_motion("eyeWideLeft", lid)[1], 0.0)   # and up to widen.
        from angelo_agent import face_rig_mesh
        for name, closes in (("eyeBlinkLeft", True), ("eyeBlinkRight", False)):
            loop = min(face_rig_mesh.open_loops(tris), key=lambda l: np.linalg.norm(local[l].mean(0) - eye))

            middle = np.abs(local[loop, 0] - eye[0]) < 0.25 * np.ptp(local[loop, 0])   # The opening's middle half.

            def opening(points):   # The opening's visible height over its middle half.
                return np.ptp(f.to_local(points)[loop[middle], 1])
            before, after = opening(pts), opening(pts + out[name])
            if closes:   # The left eye's opening shuts to a slit; the right blink leaves it as it was.
                self.assertLess(after, 0.25 * before, name)
            else:
                self.assertAlmostEqual(after, before, places=9)

    def test_blinks_keep_the_lids_on_the_eyeball(self):
        pts, tris, marks, (out, _) = generated(heads.head())
        eye = np.asarray(marks["EYE_L"])
        before = np.linalg.norm(pts - eye, axis=1)
        after = np.linalg.norm(pts + out["eyeBlinkLeft"] - eye, axis=1)
        # Never pushed inward into the eyeball; vertices already clear of the eyeball rotate at exact radius.
        self.assertTrue(np.all(after >= before - 1e-9))
        far = before >= 0.012 * 1.45
        np.testing.assert_allclose(after[far], before[far], atol=1e-9)
        front = (pts + out["eyeBlinkLeft"] - eye)[:, 1] < -0.004   # Front hemisphere over the iris/pupil (-Y front).
        moved = (np.linalg.norm(out["eyeBlinkLeft"], axis=1) > 1e-3) & front
        self.assertTrue(moved.any())
        self.assertGreaterEqual(float(after[moved].min()), 0.012 * 1.00)

    def test_eyeballs_turn_whole_and_teeth_move_whole(self):
        head = heads.head(teeth=True, tongue=True)
        pts, tris, marks, (out, _) = generated(head)
        ball = head[3]["EYE_L"]
        d = out["eyeLookUpLeft"][ball]
        centre = np.asarray(marks["EYE_L"])
        np.testing.assert_allclose(np.linalg.norm(pts[ball] + d - centre, axis=1),
                                   np.linalg.norm(pts[ball] - centre, axis=1), atol=1e-9)
        self.assertGreater(np.linalg.norm(d, axis=1).max(), 1e-4)
        for tooth in head[3]["RIGID"]:
            moved = pts[tooth] + out["jawOpen"][tooth]
            before = np.linalg.norm(pts[tooth][:, None] - pts[tooth][None], axis=2)
            after = np.linalg.norm(moved[:, None] - moved[None], axis=2)
            np.testing.assert_allclose(after, before, atol=1e-9)   # Rigid.
            self.assertEqual(np.abs(out["mouthSmileLeft"][tooth]).max(), 0.0)
        self.assertGreater(np.abs(out["tongueOut"][head[3]["TONGUE"]]).max(), 0.0)


class Board(unittest.TestCase):
    def test_every_shape_has_a_control_and_sides_mirror(self):
        self.assertEqual(set(board.TERMS), set(spec.SHAPES))
        places = {name: place for name, _, place in board.CONTROLS}
        for shape, terms in board.TERMS.items():
            twin = board.TERMS[spec.mirror_name(shape)]
            for (control, axis, sign), (other, axis2, sign2) in zip(terms, twin):
                self.assertEqual(axis, axis2)
                if control != other:   # A sided control sits on its side, mirrored across the board.
                    self.assertAlmostEqual(places[control][0], -places[other][0])
                    self.assertEqual(sign, -sign2 if axis == "x" else sign2, shape)

    def test_values_sum_and_clamp(self):
        terms = board.TERMS["eyeLookOutLeft"]
        self.assertEqual(board.value(terms, {"Eye.L": (0.5, 0.0)}), 0.5)
        self.assertEqual(board.value(terms, {"Eye.L": (0.5, 0.0), "Look": (0.8, 0.0)}), 1.0)
        self.assertEqual(board.value(terms, {"Eye.L": (-0.5, 0.0)}), 0.0)
        self.assertEqual(board.value(terms, {}, capture=0.3), 0.3)
        self.assertEqual(board.value(board.TERMS["eyeLookOutRight"], {"Eye.R": (-0.5, 0.0)}), 0.5)
        self.assertIn("max(0, min(1, cap + ", board.expression(terms, 4.0))


class Capture(unittest.TestCase):
    def take(self, rows, header="Timecode,BlendShapeCount,EyeBlinkLeft,JawOpen,HeadYaw"):
        return capture.read("\n".join([header] + rows))

    def test_timecode_rate_is_read_and_columns_named(self):
        rows = ["00:00:%02d:%02d.000,52,%.3f,%.3f,0.2" % (i // 60, i % 60, (i % 60) / 59.0, 0.5) for i in range(150)]
        take = self.take(rows)
        self.assertEqual(take.rate, 60.0)
        self.assertEqual(set(take.values), {"eyeBlinkLeft", "jawOpen"})
        self.assertEqual(set(take.ignored), {"BlendShapeCount", "HeadYaw"})
        self.assertAlmostEqual(take.duration, 149 / 60.0, places=6)

    def test_seconds_and_frames_and_spellings(self):
        take = capture.read("time,eyeBlink_L,jaw_open\n0,0,0\n0.5,1,0.5\n1.0,0,1\n")
        self.assertEqual(set(take.values), {"eyeBlinkLeft", "jawOpen"})
        with self.assertRaisesRegex(capture.CaptureError, "frame rate"):
            capture.read("frame,jawOpen\n0,0\n1,1\n")
        self.assertAlmostEqual(capture.read("frame,jawOpen\n0,0\n30,1\n", rate=30).duration, 1.0)

    def test_refusals_name_the_cause(self):
        for text, cause in (("", "empty"), ("time,foo\n0,1\n1,2\n", "face shape"), ("jawOpen\n0\n1\n", "time"),
                            ("time,jawOpen\n0,0\n", "two rows"), ("time,jawOpen\n0,0\nx,1\n", "(?i)row 3")):
            with self.assertRaisesRegex(capture.CaptureError, cause):
                capture.read(text)

    def test_curves_resample_smooth_clamp_and_thin(self):
        text = "time,jawOpen,eyeBlinkLeft\n" + "".join("%f,%f,%f\n" % (t / 100.0, t / 100.0, 2.0 if t > 50 else 0.0)
                                                      for t in range(101))
        out = capture.curves(capture.read(text), 24.0, start_frame=10, tolerance=0.002)
        frames, values = out["jawOpen"]
        self.assertEqual(frames[0], 10.0)
        self.assertEqual(frames[-1], 34.0)
        self.assertLessEqual(len(frames), 3)   # A straight ramp thins to its ends.
        self.assertLessEqual(out["eyeBlinkLeft"][1].max(), 1.0)
        smooth = capture.curves(capture.read(text), 24.0, smoothing=0.1)["eyeBlinkLeft"]
        self.assertGreater(len(smooth[0]), 3)
        half = capture.curves(capture.read(text), 24.0, strength={"jawOpen": 0.5})["jawOpen"][1]
        self.assertAlmostEqual(half.max(), 0.5, places=6)


class Checks(unittest.TestCase):
    def test_checks_catch_a_broken_shape(self):
        pts, tris, marks, (out, _) = generated(heads.head())
        bad = dict(out)
        bad["mouthSmileLeft"] = out["mouthSmileLeft"] * 3.0
        bad["browDownLeft"] = np.zeros_like(out["browDownLeft"])
        bad.pop("jawOpen")
        bad["cheekPuff"] = out["cheekPuff"] + np.where(pts[:, 1:2] > 0.0, 0.01, 0.0)
        names = {c["name"] for c in facts.checks(facts.measure(pts, tris, bad, marks)) if not c["passed"]}
        self.assertEqual(names, {"all_shapes", "every_shape_moves", "sides_mirror", "face_only"})


if __name__ == "__main__":
    unittest.main()
