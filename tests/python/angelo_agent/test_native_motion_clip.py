# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Generated motion clips (motion_clip) and the checks on the result (motion_checks), on synthetic skeletons made by
forward kinematics here: several layouts, both up axes, centimeters and meters, every facing. No Blender.

The rest pose must come back exactly from the motion alone, left must stay left in Blender's frame, a broken clip
(stretching bones, a mirror, NaN, bad parents) must be refused before it becomes a rig, and the checks must report a
sliding or sinking foot and a path that wasn't followed, in proportion to the character's height."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import sys
import tempfile
import unittest
from pathlib import Path

from host_test_policy import required_skip

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import numpy as np
    from angelo_agent import motion_checks as K, motion_clip as C
    from motion_clip_fixtures import real_walk, skeleton, walk_clip
except ImportError:
    np = C = K = None


def _from(header, arrays):
    return C.from_data(dict(header, format=C.FORMAT, version=C.VERSION), arrays)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class Reading(unittest.TestCase):
    def test_rest_pose_comes_back_from_the_motion_in_every_frame_and_unit(self):
        cases = [("Y", "+Z", 1), ("Y", "-Z", 1), ("Z", "-Y", 1), ("Z", "+Y", 100), ("Y", "+X", 100),
                 ("Z", "-X", 1)]
        for up, forward, scale in cases:
            with self.subTest(up=up, forward=forward, units_per_meter=scale):
                header, arrays = walk_clip(up, forward, scale)
                clip = _from(header, arrays)
                names, parents, offsets, _, _ = skeleton(up, forward, scale)
                bones = [j for j, parent in enumerate(parents) if parent >= 0]   # The root's is its place.
                self.assertTrue(np.allclose(np.linalg.norm(clip.offsets[bones], axis=1),
                                            np.linalg.norm(offsets[bones], axis=1) / scale, atol=1e-4))
                rest = clip.rest_positions()
                self.assertAlmostEqual(float(rest[:, 2].min()), 0.0, places=6)           # Feet on the floor.
                self.assertAlmostEqual(float(rest[:, 2].max()), 1.66, delta=0.01)       # Meters, Z up.
                index = {n: i for i, n in enumerate(names)}
                # Left stays left: facing -Y in Blender, the character's left ("_a" side) is +X; toes point -Y.
                self.assertGreater(rest[index["ankle_a"], 0], 0.05)
                self.assertLess(rest[index["ankle_b"], 0], -0.05)
                toe = rest[index["toe_a"]] - rest[index["ankle_a"]]
                self.assertLess(toe[1], -0.05)
                # It walks forward: the pelvis travels along -Y.
                travel = clip.positions[-1, 0] - clip.positions[0, 0]
                self.assertLess(travel[1], -1.0)
                self.assertLess(abs(travel[0]), 1e-3)

    def test_a_clip_round_trips_through_its_files(self):
        header, arrays = walk_clip(frames=20)
        arrays["contacts"] = np.zeros((20, 2), bool)
        header["contacts"] = ["ankle_a", "ankle_b"]
        with tempfile.TemporaryDirectory() as folder:
            stem = C.write(Path(folder) / "walk", header, arrays)
            clip = C.read(stem.with_suffix(".npz"))
            self.assertEqual(clip.frames, 20)
            self.assertEqual(clip.contact_joints, ["ankle_a", "ankle_b"])
            self.assertEqual(json.loads(stem.with_suffix(".json").read_text())["format"], C.FORMAT)

    def test_broken_clips_are_refused_with_a_code(self):
        header, arrays = walk_clip(frames=30)
        stretched = {k: v.copy() for k, v in arrays.items()}
        stretched["positions"][10:, -1] += 0.1
        mirrored = {k: v.copy() for k, v in arrays.items()}
        mirrored["rotations"][:, 3] = mirrored["rotations"][:, 3] @ np.diag([-1.0, 1.0, 1.0])
        nan = {k: v.copy() for k, v in arrays.items()}
        nan["positions"][5, 2, 1] = np.nan
        cases = {
            "not_rigid": (header, stretched),
            "bad_rotations": (header, mirrored),
            "not_finite": (header, nan),
            "bad_parents": (dict(header, parents=[-1] + [0] * (len(header["joints"]) - 2) + [-1]), arrays),
            "bad_joints": (dict(header, joints=["x"] * len(header["joints"])), arrays),
            "bad_axes": (dict(header, forward="+Y"), arrays),
            "bad_length": (header, {k: v[:1] for k, v in arrays.items()}),
            "bad_shapes": (header, {"positions": arrays["positions"][:, :-1], "rotations": arrays["rotations"]}),
            "bad_fps": (dict(header, fps=0), arrays),
            "bad_contacts": (dict(header, contacts=["nobody"]), dict(arrays, contacts=np.zeros((30, 1), bool))),
        }
        for code, (h, a) in cases.items():
            with self.subTest(code=code):
                with self.assertRaises(C.ClipError) as caught:
                    _from(h, a)
                self.assertEqual(caught.exception.code, code)
        with self.assertRaises(C.ClipError) as caught:
            C.from_data({"format": "something-else", "version": 1}, arrays)
        self.assertEqual(caught.exception.code, "not_a_clip")

    def test_every_joint_is_a_bone_pointing_along_its_chain(self):
        for layout in ({}, {"arms": False}, {"neck_joints": 3}):
            with self.subTest(**layout):
                header, arrays = walk_clip(**layout)
                clip = _from(header, arrays)
                bones = C.bone_layout(clip)
                self.assertEqual(len(bones), len(clip.joints))
                index = {n: i for i, n in enumerate(clip.joints)}
                for j, (head, tail) in bones.items():
                    self.assertGreater(np.linalg.norm(tail - head), 1e-3, clip.joints[j])
                head, tail = bones[index["head"]]
                self.assertAlmostEqual(float(tail[0] - head[0]), 0.0, places=6)    # Between its two eyes.
                pelvis, tail = bones[index["pelvis"]]
                self.assertGreater(float(tail[2] - pelvis[2]), 0.0)                # Up the spine, not down a leg.
                if "wrist_a" in index:
                    wrist, tail = bones[index["wrist_a"]]
                    self.assertGreater(float(tail[0] - wrist[0]), 0.05)            # Along the middle finger.


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class Checks(unittest.TestCase):
    def _feet(self, frames, slide_per_frame=0.0, sink=0.0):
        t = np.arange(frames)
        foot = np.stack([t * slide_per_frame, np.zeros(frames), np.full(frames, 0.08 - sink)], 1)
        return {"foot": foot}, {"foot": np.ones(frames, bool)}

    def test_a_planted_foot_that_holds_passes_and_one_that_skates_fails(self):
        for height in (0.9, 1.8, 3.6):   # A child, an adult, a giant: judged by the same share of their height.
            with self.subTest(height=height):
                feet, contacts = self._feet(40)
                hips = np.zeros((40, 3))
                ok = K.measure(feet, contacts, hips, height, 0.0, 30, clearance={"foot": 0.08})
                self.assertTrue(ok["foot_slide"]["ok"])
                self.assertTrue(ok["ground"]["ok"])
                feet, contacts = self._feet(40, slide_per_frame=0.002 * height)
                bad = K.measure(feet, contacts, hips, height, 0.0, 30, clearance={"foot": 0.08})
                self.assertFalse(bad["foot_slide"]["ok"])
                self.assertAlmostEqual(bad["foot_slide"]["worst"], 39 * 0.002 * height, places=3)

    def test_jitter_is_not_sliding(self):
        rng = np.random.default_rng(3)
        feet, contacts = self._feet(300)
        feet["foot"][:, :2] += rng.normal(0, 0.0007, (300, 2))
        out = K.measure(feet, contacts, np.zeros((300, 3)), 1.7, 0.0, 30, clearance={"foot": 0.08})
        self.assertTrue(out["foot_slide"]["ok"], out["foot_slide"])

    def test_sinking_and_floating_feet_are_reported(self):
        feet, contacts = self._feet(20, sink=0.1)
        out = K.measure(feet, contacts, np.zeros((20, 3)), 1.7, 0.0, 30, clearance={"foot": 0.08})
        self.assertAlmostEqual(out["ground"]["penetration"], 0.1, places=4)
        self.assertFalse(out["ground"]["ok"])
        feet, contacts = self._feet(20, sink=-0.1)
        out = K.measure(feet, contacts, np.zeros((20, 3)), 1.7, 0.0, 30, clearance={"foot": 0.08})
        self.assertAlmostEqual(out["ground"]["float"], 0.1, places=4)
        self.assertFalse(out["ground"]["ok"])

    def test_a_path_followed_and_one_missed(self):
        t = np.linspace(0, 1, 60)
        hips = np.stack([4 * t, np.zeros(60), np.ones(60)], 1)
        straight = np.array([[0.0, 0.0], [4.0, 0.0]])
        bent = np.array([[0.0, 0.0], [2.0, 0.0], [2.0, 3.0]])
        followed = K.measure({}, {}, hips, 1.7, 0.0, 30, path=straight)["path"]
        self.assertTrue(followed["ok"])
        self.assertLess(followed["end_gap"], 1e-6)
        missed = K.measure({}, {}, hips, 1.7, 0.0, 30, path=bent)["path"]
        self.assertFalse(missed["ok"])
        self.assertGreater(missed["end_gap"], 3.0)

    def test_contact_labels_follow_the_scene_frame_rate(self):
        labels = np.array([True] * 15 + [False] * 15)
        self.assertEqual(int(K.contacts_on_frames(labels, 30, 24, 24).sum()), 12)
        self.assertEqual(int(K.contacts_on_frames(labels, 30, 60, 60).sum()), 30)

    def test_contact_columns_are_found_by_joint_name_in_any_layout(self):
        roles = {"LeftFoot": "LeftFoot", "LeftToes": "LeftToeBase", "RightFoot": "RightFoot", "RightToes": "RightToeBase"}
        feet = ("LeftFoot", "LeftToes", "RightFoot", "RightToes")
        kimodo77 = ["LeftFoot", "LeftToeBase", "LeftToeEnd", "RightFoot", "RightToeBase", "RightToeEnd"]
        self.assertEqual(K.contact_columns(roles, kimodo77, feet),
                         {"LeftFoot": 0, "LeftToes": 1, "RightFoot": 3, "RightToes": 4})
        shuffled = ["RightToeBase", "Hips", "LeftFoot", "RightFoot"]
        self.assertEqual(K.contact_columns(roles, shuffled, feet), {"LeftFoot": 2, "RightFoot": 3, "RightToes": 0})
        self.assertEqual(K.contact_columns({}, kimodo77, feet), {})

    def test_clearance_is_each_foot_joints_height_standing_at_rest(self):
        """From the rest pose (world), never from the motion's first frame: a heel raised there isn't the floor."""
        from types import SimpleNamespace as NS

        class Matrix:   # A translation, as matrix_world @ head_local needs.
            def __init__(self, z):
                self.z = z

            def __matmul__(self, v):
                return NS(z=v[2] + self.z)
        bones = {"foot.L": NS(head_local=(0.1, 0.0, 0.08)), "toe.L": NS(head_local=(0.1, -0.12, 0.02)),
                 "spine": NS(head_local=(0.0, 0.0, 1.0))}
        target = NS(matrix_world=Matrix(0.5), data=NS(bones=bones))
        roles = {"LeftFoot": "foot.L", "LeftToes": "toe.L", "Spine": "spine", "RightFoot": "missing"}
        got = K.rest_clearance(target, roles, floor=0.5)
        self.assertEqual(set(got), {"LeftFoot", "LeftToes"})
        self.assertAlmostEqual(got["LeftFoot"], 0.08)
        self.assertAlmostEqual(got["LeftToes"], 0.02)

    def test_a_nan_never_reads_as_a_pass(self):
        self.assertFalse(K.finite({"a": {"b": [1.0, float("nan")]}}))
        self.assertTrue(K.finite({"a": {"b": [1.0, 2]}, "ok": True}))


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class Ground(unittest.TestCase):
    """keep_on_floor: a foot the model dipped into the floor is lifted out, eased, and nothing else moves."""
    def _below(self, clip):
        rest = clip.rest_positions()
        ground = [clip.joints.index(n) for n in clip.contact_joints if n in clip.joints]
        return float((rest[ground, 2][None, :] - clip.positions[:, ground, 2]).max())

    def test_a_dipped_stretch_comes_out_of_the_floor_eased_and_the_rest_stays(self):
        header, arrays = real_walk()
        clip = C.from_data(header, arrays)
        self.assertEqual(C.keep_on_floor(clip), 0.0)   # Kimodo's own walk: its feet stay out of the floor.
        clip.positions[40:52, :, 2] -= 0.03   # Twelve frames 3 cm lower: a foot goes into the floor.
        dipped = clip.positions.copy()
        depth = self._below(clip)
        self.assertGreater(depth, 0.005)
        lift = C.keep_on_floor(clip)
        self.assertAlmostEqual(lift, depth, places=5)
        self.assertLessEqual(self._below(clip), 1e-5)
        moved = clip.positions[:, 0, 2] - dipped[:, 0, 2]
        w = int(round(C.GROUND_EASE_S * clip.fps))
        self.assertTrue(np.allclose(moved[:40 - 2 * w], 0.0) and np.allclose(moved[52 + 2 * w:], 0.0))
        self.assertLessEqual(float(np.abs(np.diff(moved)).max()), depth / w + 1e-6)   # Eased: no frame jumps.
        self.assertTrue(np.allclose(clip.positions[:, :, :2], dipped[:, :, :2]))        # Only height changes.
        self.assertTrue(np.allclose(clip.positions - moved[:, None, None] * [0, 0, 1], dipped, atol=1e-6))

    def test_planted_feet_settle_onto_their_rest_heights_and_nothing_else_moves(self):
        """A model's planted joints sit a joint's width above its floor; the motion comes down to the rest floor."""
        header, arrays = real_walk()
        clip = C.from_data(header, arrays)
        before, rest = clip.positions.copy(), clip.rest_positions()
        shift = C.settle_on_floor(clip)
        self.assertGreater(shift, 0.0)
        self.assertLessEqual(abs(shift), C.GROUND_SHARE * float(np.ptp(rest[:, 2])))
        for k, name in enumerate(clip.contact_joints):
            j, on = clip.joints.index(name), clip.contacts[:, k]
            self.assertLessEqual(abs(float(np.median(clip.positions[on, j, 2])) - rest[j, 2]), 0.003, name)
        self.assertTrue(np.allclose(clip.positions[:, :, 2], before[:, :, 2] - shift, atol=1e-6))
        self.assertTrue(np.array_equal(clip.positions[:, :, :2], before[:, :, :2]))
        self.assertTrue(np.allclose(clip.rest_positions(), rest))   # Travel and places in hip heights unchanged.

    def test_pinned_settle_keeps_both_ends_and_eases_in(self):
        """An in-between's ends are the person's own poses: they stay put; the inside comes down, without a jump."""
        header, arrays = real_walk()
        clip = C.from_data(header, arrays)
        before = clip.positions.copy()
        shift = C.settle_on_floor(clip, pinned=True)
        moved = before[:, :, 2] - clip.positions[:, :, 2]
        self.assertGreater(shift, 0.0)
        self.assertTrue(np.array_equal(clip.positions[[0, -1]], before[[0, -1]]))
        self.assertAlmostEqual(float(moved[len(moved) // 2, 0]), shift, places=6)
        self.assertTrue(np.allclose(moved, moved[:, :1]))   # The whole skeleton by the same amount on each frame.
        ramp = int(round(C.PINNED_EASE_S * clip.fps))
        self.assertLessEqual(float(np.abs(np.diff(moved[:, 0])).max()), 1.6 * shift / ramp + 1e-6)

    def test_a_clip_clear_of_the_floor_is_unchanged_with_or_without_labels(self):
        header, arrays = walk_clip(up="Z", forward="-Y")
        clip = _from(header, arrays)
        before = clip.positions.copy()
        self.assertEqual(C.keep_on_floor(clip), 0.0)
        self.assertEqual(C.settle_on_floor(clip), 0.0)   # No contact labels: nothing says where its feet stand.
        self.assertTrue(np.array_equal(clip.positions, before))


if __name__ == "__main__":
    unittest.main()
