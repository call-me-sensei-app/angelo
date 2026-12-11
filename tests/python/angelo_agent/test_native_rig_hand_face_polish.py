# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Regression tests for Track B (Auto-Rig, Rig Twist, Hand Grab, and Face Rig) polish fixes."""

import suite_isolation  # noqa: F401

import ast
import sys
import types
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

if "bpy" not in sys.modules:
    _bpy = types.ModuleType("bpy")
    _bpy.types = types.SimpleNamespace(Operator=object, Panel=object)
    _bpy.props = types.SimpleNamespace(
        BoolProperty=lambda **k: None,
        EnumProperty=lambda **k: None,
        FloatProperty=lambda **k: None,
        IntProperty=lambda **k: None,
        StringProperty=lambda **k: None,
    )
    sys.modules["bpy"] = _bpy
if "mathutils" not in sys.modules:
    _mu = types.ModuleType("mathutils")
    _mu.Matrix = object
    _mu.Vector = lambda v=(0, 0, 0): np.asarray(v, float)
    sys.modules["mathutils"] = _mu

import face_rig_heads as heads  # noqa: E402
from angelo_agent import (  # noqa: E402
    face_rig_landmarks as fr_lm,
    face_rig_parts as fr_parts,
    face_rig_regions as fr_reg,
    face_rig_shapes as fr_shapes,
    face_rig_spec as fr_spec,
    hand_prop_settle as hp_settle,
    rig_auto_fit,
    rig_twist,
    rig_twist_pose,
)


class AutoRigPolishTests(unittest.TestCase):
    def test_proxy_voxel_resolution_preserves_fingers(self):
        # At 1.58 m height, proxy voxels must stay <= 3.2 mm so separated fingers do not fuse into a mitten.
        src = (HERE.parents[2] / "scripts/addons_core/angelo_agent/rig_auto_skin.py").read_text()
        tree = ast.parse(src)
        val = None
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id == "PROXY_VOXELS":
                        val = ast.literal_eval(node.value)
        self.assertIsNotNone(val)
        self.assertGreaterEqual(val, 500)
        self.assertLessEqual(1.58 / val, 0.0035)

    def test_face_cage_seats_above_chin(self):
        bones = {
            "spine.004": {"head": (0.0, 0.0, 1.24), "tail": (0.0, 0.0, 1.32), "parent": None, "z_axis": (0.0, -1.0, 0.0)},
            "spine.006": {"head": (0.0, 0.0, 1.32), "tail": (0.0, 0.0, 1.58), "parent": "spine.004", "z_axis": (0.0, -1.0, 0.0)},
            "face": {"head": (0.0, -0.04, 1.33), "tail": (0.0, -0.04, 1.48), "parent": "spine.006", "z_axis": (0.0, -1.0, 0.0)},
            "chin": {"head": (0.0, -0.08, 1.26), "tail": (0.0, -0.08, 1.31), "parent": "face", "z_axis": (0.0, -1.0, 0.0)},
            "forehead": {"head": (0.0, -0.08, 1.50), "tail": (0.0, -0.08, 1.55), "parent": "face", "z_axis": (0.0, -1.0, 0.0)},
            "pelvis.L": {"head": (0.08, 0.0, 0.80), "tail": (0.08, 0.0, 0.72), "parent": None, "z_axis": (0.0, -1.0, 0.0)},
            "pelvis.R": {"head": (-0.08, 0.0, 0.80), "tail": (-0.08, 0.0, 0.72), "parent": None, "z_axis": (0.0, -1.0, 0.0)},
            "spine": {"head": (0.0, 0.0, 0.76), "tail": (0.0, 0.0, 0.90), "parent": None, "z_axis": (0.0, -1.0, 0.0)},
            "spine.001": {"head": (0.0, 0.0, 0.90), "tail": (0.0, 0.0, 1.05), "parent": "spine", "z_axis": (0.0, -1.0, 0.0)},
            "spine.002": {"head": (0.0, 0.0, 1.05), "tail": (0.0, 0.0, 1.15), "parent": "spine.001", "z_axis": (0.0, -1.0, 0.0)},
            "spine.003": {"head": (0.0, 0.0, 1.15), "tail": (0.0, 0.0, 1.24), "parent": "spine.002", "z_axis": (0.0, -1.0, 0.0)},
            "spine.005": {"head": (0.0, 0.0, 1.28), "tail": (0.0, 0.0, 1.32), "parent": "spine.004", "z_axis": (0.0, -1.0, 0.0)},
            "shoulder.L": {"head": (0.03, 0.0, 1.20), "tail": (0.14, 0.0, 1.20), "parent": "spine.003", "z_axis": (0.0, 0.0, 1.0)},
            "shoulder.R": {"head": (-0.03, 0.0, 1.20), "tail": (-0.14, 0.0, 1.20), "parent": "spine.003", "z_axis": (0.0, 0.0, 1.0)},
            "upper_arm.L": {"head": (0.15, 0.0, 1.20), "tail": (0.30, 0.0, 1.00), "parent": "shoulder.L", "z_axis": (0.0, 1.0, 0.0)},
            "upper_arm.R": {"head": (-0.15, 0.0, 1.20), "tail": (-0.30, 0.0, 1.00), "parent": "shoulder.R", "z_axis": (0.0, 1.0, 0.0)},
            "forearm.L": {"head": (0.30, 0.0, 1.00), "tail": (0.43, 0.0, 0.82), "parent": "upper_arm.L", "z_axis": (0.0, 1.0, 0.0)},
            "forearm.R": {"head": (-0.30, 0.0, 1.00), "tail": (-0.43, 0.0, 0.82), "parent": "upper_arm.R", "z_axis": (0.0, 1.0, 0.0)},
            "hand.L": {"head": (0.43, 0.0, 0.82), "tail": (0.50, 0.0, 0.74), "parent": "forearm.L", "z_axis": (0.0, -1.0, 0.0)},
            "hand.R": {"head": (-0.43, 0.0, 0.82), "tail": (-0.50, 0.0, 0.74), "parent": "forearm.R", "z_axis": (0.0, -1.0, 0.0)},
            "thigh.L": {"head": (0.08, 0.0, 0.80), "tail": (0.08, 0.0, 0.42), "parent": "spine", "z_axis": (0.0, -1.0, 0.0)},
            "thigh.R": {"head": (-0.08, 0.0, 0.80), "tail": (-0.08, 0.0, 0.42), "parent": "spine", "z_axis": (0.0, -1.0, 0.0)},
            "shin.L": {"head": (0.08, 0.0, 0.42), "tail": (0.08, 0.0, 0.06), "parent": "thigh.L", "z_axis": (0.0, -1.0, 0.0)},
            "shin.R": {"head": (-0.08, 0.0, 0.42), "tail": (-0.08, 0.0, 0.06), "parent": "thigh.R", "z_axis": (0.0, -1.0, 0.0)},
            "foot.L": {"head": (0.08, 0.0, 0.06), "tail": (0.08, -0.08, 0.02), "parent": "shin.L", "z_axis": (0.0, 0.0, 1.0)},
            "foot.R": {"head": (-0.08, 0.0, 0.06), "tail": (-0.08, -0.08, 0.02), "parent": "shin.R", "z_axis": (0.0, 0.0, 1.0)},
            "toe.L": {"head": (0.08, -0.08, 0.02), "tail": (0.08, -0.14, 0.0), "parent": "foot.L", "z_axis": (0.0, 0.0, 1.0)},
            "toe.R": {"head": (-0.08, -0.08, 0.02), "tail": (-0.08, -0.14, 0.0), "parent": "foot.R", "z_axis": (0.0, 0.0, 1.0)},
            "heel.02.L": {"head": (0.05, 0.05, 0.0), "tail": (0.11, 0.05, 0.0), "parent": "foot.L", "z_axis": (0.0, 0.0, 1.0)},
            "heel.02.R": {"head": (-0.05, 0.05, 0.0), "tail": (-0.11, 0.05, 0.0), "parent": "foot.R", "z_axis": (0.0, 0.0, 1.0)},
        }
        ref = rig_auto_fit.reference(bones)
        markers = {k: v for k, v in ref.items() if k not in ("face_z_min", "face_z_max")}
        markers["CHIN"] = np.array([0.0, -0.08, 1.34])
        fitted, _ = rig_auto_fit.fit(bones, markers, measures={"chin": np.array([0.0, -0.08, 1.34])})
        # Chin face bone must sit at or above chin_z (never hanging below chin into the neck).
        self.assertGreaterEqual(float(fitted["chin"][0][2]), 1.335)


class RigTwistPolishTests(unittest.TestCase):
    def test_rigify_control_mapping_resolves_def_bones(self):
        class _FakeVec:
            def __init__(self, v):
                self._v = np.asarray(v, float)

            def normalized(self):
                n = float(np.linalg.norm(self._v))
                return _FakeVec(self._v / n if n > 1e-12 else self._v)

            def dot(self, other):
                return float(self._v @ other._v)

        class _FakeMat:
            def __init__(self, cols):
                self._cols = [_FakeVec(c) for c in cols]

            def to_3x3(self):
                return self

            @property
            def col(self):
                return self._cols

        class _FakeBone:
            def __init__(self):
                self.use_inherit_rotation = True
                self.matrix_local = _FakeMat([(1, 0, 0), (0, 1, 0), (0, 0, 1)])

        class _FakeCon:
            def __init__(self, subtarget):
                self.type = "COPY_TRANSFORMS"
                self.subtarget = subtarget

        class _FakePoseBone:
            def __init__(self, name, cons=()):
                self.name = name
                self.constraints = list(cons)
                self.bone = _FakeBone()

        pairs = [
            ("DEF-upper_arm.L", "ORG-upper_arm.L", "upper_arm_fk.L"),
            ("DEF-forearm.L", "ORG-forearm.L", "forearm_fk.L"),
            ("DEF-hand.L", "ORG-hand.L", "hand_fk.L"),
            ("DEF-spine.006", "ORG-spine.006", "head"),
        ]
        pose_bones = {}
        data_bones = {}
        for d, o, fk in pairs:
            pose_bones[d] = _FakePoseBone(d)
            pose_bones[o] = _FakePoseBone(o, [_FakeCon(fk)])
            pose_bones[fk] = _FakePoseBone(fk)
            for n in (d, o, fk):
                data_bones[n] = _FakeBone()

        class _FakeData(dict):
            pass

        data = _FakeData(rig_id="test_rigify")
        data.bones = data_bones
        arm = type("_Arm", (), {"data": data, "pose": type("_Pose", (), {"bones": pose_bones})()})()
        self.assertEqual(rig_twist_pose._rigify_control(arm, "DEF-upper_arm.L"), "upper_arm_fk.L")
        self.assertEqual(rig_twist_pose._rigify_control(arm, "DEF-forearm.L"), "forearm_fk.L")
        self.assertEqual(rig_twist_pose._rigify_control(arm, "DEF-hand.L"), "hand_fk.L")
        self.assertEqual(rig_twist_pose._rigify_control(arm, "DEF-spine.006"), "head")

    def test_forearm_ranges_symmetrize_near_straight_elbows(self):
        # Straight-elbow neutrality check must be symmetric when L/R elbow bends agree within 2.5 deg.
        from angelo_agent import rig_twist_read

        class _V:
            def __init__(self, v):
                self._v = np.asarray(v, float)

            def __sub__(self, other):
                return _V(self._v - other._v)

            def __array__(self, dtype=None):
                return np.asarray(self._v, dtype=dtype)

            @property
            def length(self):
                return float(np.linalg.norm(self._v))

            def normalized(self):
                n = self.length
                return _V(self._v / n if n > 1e-12 else self._v)

            def dot(self, other):
                return float(self._v @ other._v)

            def cross(self, other):
                return _V(np.cross(self._v, other._v))

            def angle(self, other):
                a, b = self.normalized(), other.normalized()
                return float(np.arccos(np.clip(a.dot(b), -1.0, 1.0)))

        class _M:
            def __init__(self):
                self.col = [_V((1, 0, 0)), _V((0, 1, 0)), _V((0, 0, 1))]

            def to_3x3(self):
                return self

            def determinant(self):
                return 1.0

        def _fake_bone(head, tail):
            b = type("_B", (), {"head_local": _V(head), "tail_local": _V(tail), "matrix_local": _M()})()
            return b

        # Left elbow bent 4.8 deg (below 5 deg straight threshold), right elbow bent 5.3 deg (just above 5 deg).
        ang_l, ang_r = np.radians(4.8), np.radians(5.3)
        bones = {
            "ua.L": _fake_bone((0.15, 0.0, 1.2), (0.35, 0.0, 1.2)),
            "fa.L": _fake_bone((0.35, 0.0, 1.2), (0.35 + 0.2 * np.cos(ang_l), 0.2 * np.sin(ang_l), 1.2)),
            "ua.R": _fake_bone((-0.15, 0.0, 1.2), (-0.35, 0.0, 1.2)),
            "fa.R": _fake_bone((-0.35, 0.0, 1.2), (-0.35 - 0.2 * np.cos(ang_r), 0.2 * np.sin(ang_r), 1.2)),
        }
        arm = type("_Arm", (), {"matrix_world": _M(), "data": type("_D", (), {"bones": bones})()})()
        roles = {"LeftUpperArm": "ua.L", "LeftLowerArm": "fa.L", "RightUpperArm": "ua.R", "RightLowerArm": "fa.R"}
        ranges_out, check_out = rig_twist_read.forearm_ranges(arm, roles, {r: (-10.0, 10.0) for r in roles})
        # Both sides must agree on check flag (no one-sided twist_check asymmetry!).
        self.assertEqual("LeftLowerArm" in check_out, "RightLowerArm" in check_out)
        self.assertIn("LeftLowerArm", ranges_out)


class HandGrabPolishTests(unittest.TestCase):
    def test_pinch_verdict_requires_both_thumb_and_index_contact(self):
        summaries = [
            {"role": "thumb", "active": True, "contacted": False, "depth_finger_radii": 0.0, "depth_meters": 0.0},
            {"role": "index", "active": True, "contacted": True, "depth_finger_radii": 0.0, "depth_meters": 0.0},
            {"role": "middle", "active": True, "contacted": False, "depth_finger_radii": 0.0, "depth_meters": 0.0},
        ]
        status, _ = hp_settle.verdict("WRAP", summaries, 0.02, grip_style="PINCH")
        self.assertEqual(status, "missed")
        summaries[0]["contacted"] = True
        status_ok, _ = hp_settle.verdict("WRAP", summaries, 0.02, grip_style="PINCH")
        self.assertEqual(status_ok, "clear")


class FaceRigPolishTests(unittest.TestCase):
    def test_upper_teeth_pinned_and_mouth_close_seals_full_width(self):
        pts, tris, truth, truth_parts = heads.head(teeth=True, tongue=True)
        marks = fr_spec.validate(truth)
        found, radius, lids, _ = fr_parts.classify(pts, tris, marks)
        out, _ = fr_shapes.generate(pts, marks, found, radius, lids)
        # Upper teeth (higher Z in head space) stay pinned; lower teeth move with mandible.
        t0, t1 = truth_parts["RIGID"]
        upper, lower = (t0, t1) if pts[t0, 2].mean() > pts[t1, 2].mean() else (t1, t0)
        self.assertLess(float(np.linalg.norm(out["jawOpen"][upper], axis=1).max()), 1e-5)
        self.assertGreater(float(np.linalg.norm(out["jawOpen"][lower], axis=1).max()), 0.005)
        # jawOpen + mouthClose must leave lips sealed across |x| <= 0.85 * mouth_half.
        face = fr_reg.Face(pts, marks, found, radius, lids)
        combined = out["jawOpen"] + out["mouthClose"]
        lip_band = (np.abs(face.p[:, 0]) <= 0.85 * face.mouth_half) & (
            np.abs(face.p[:, 1] - face.seam_y(face.p[:, 0])) < 0.08 * face.ky
        ) & (face.role == 0)
        self.assertTrue(lip_band.any())
        self.assertLess(float(np.linalg.norm(combined[lip_band], axis=1).max()), 0.002)

    def test_blink_mask_decoupled_from_eyebrows(self):
        pts, tris, truth, _ = heads.head()
        marks = fr_spec.validate(truth)
        found, radius, lids, _ = fr_parts.classify(pts, tris, marks)
        face = fr_reg.Face(pts, marks, found, radius, lids)
        frame = face.lid_frame(1.0)
        brow = face.L["BROW_L"]
        at_brow = np.linalg.norm(face.p - brow, axis=1) < 0.08
        if at_brow.any():
            self.assertLess(float(frame["mask"][at_brow].max()), 0.05)

    def test_shallow_curved_dish_not_classified_as_eyeball(self):
        # Construct a closed head + two shallow curved eye dishes (like anime sclera) -> must NOT classify as eyeballs!
        pts, tris, truth, _ = heads.head(openings=False, eyeballs=False)
        blocks, tblocks = [pts], [tris]
        n = len(pts)
        for key in ("EYE_L", "EYE_R"):
            ex, ey, ez = truth[key]
            u = np.linspace(-0.014, 0.014, 6)
            v = np.linspace(-0.010, 0.010, 6)
            uu, vv = np.meshgrid(u, v, indexing="ij")
            # Shallow dish with large radius of curvature (0.06 m) so centroid sits ~0.99 r from sphere center.
            yy = ey - 0.012 + (uu ** 2 + vv ** 2) / (2.0 * 0.06)
            dish = np.stack([ex + uu, yy, ez + vv], axis=-1).reshape(-1, 3)
            dtris = []
            for i in range(5):
                for j in range(5):
                    a = n + i * 6 + j
                    dtris += [(a, a + 1, a + 6), (a + 1, a + 7, a + 6)]
            blocks.append(dish)
            tblocks.append(np.array(dtris, dtype=np.int64))
            n += len(dish)
        all_pts = np.concatenate(blocks)
        all_tris = np.concatenate(tblocks)
        found, radius, _, _ = fr_parts.classify(all_pts, all_tris, fr_spec.validate(truth))
        self.assertEqual(len(found["EYE_L"]), 0)
        self.assertEqual(len(found["EYE_R"]), 0)
        self.assertIsNone(radius)
        self.assertFalse(found["MOUTH_OPEN"])

    def test_midline_lip_snapping(self):
        pts, tris, truth, _ = heads.head(openings=True, eyeballs=True)
        prop = fr_lm.propose(pts, tris, (0.0, 0.0, 1.0), (0.0, -1.0, 0.0))
        self.assertAlmostEqual(prop.landmarks["LIP_UPPER"][0], 0.0, places=5)
        self.assertAlmostEqual(prop.landmarks["LIP_LOWER"][0], 0.0, places=5)


if __name__ == "__main__":
    unittest.main()
