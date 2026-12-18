# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-only unit tests for VMD/VPD binary/text I/O, Japanese MMD picker classification, and LAYER_CLIPS schema."""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import animator_pack_spec, vmd_format  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402


class NativeVmdFormatTests(unittest.TestCase):
    def test_vmd_v2_round_trip_all_sections(self):
        curves = ((15, 25, 95, 110), (20, 20, 107, 107), (10, 40, 80, 120), (30, 5, 100, 125))
        cam_curves = (
            (10, 20, 100, 115), (20, 20, 107, 107), (20, 20, 107, 107),
            (25, 15, 95, 110), (20, 20, 107, 107), (30, 30, 90, 90),
        )
        motion = {
            "model_name": "テストMiku",
            "bones": [
                {"name": "センター", "frame": 0, "location": (0.0, 1.5, -0.25), "rotation": (0.0, 0.0, 0.0, 1.0), "interp": curves},
                {"name": "左腕", "frame": 15, "location": (0.1, 0.2, 0.3), "rotation": (0.1, -0.2, 0.3, 0.92736185), "interp": curves},
            ],
            "morphs": [
                {"name": "あ", "frame": 5, "weight": 0.75},
                {"name": "まばたき", "frame": 10, "weight": 1.0},
            ],
            "cameras": [
                {"frame": 0, "distance": -45.0, "location": (0.0, 10.0, 0.0), "rotation": (0.1, -0.2, 0.05),
                 "interp": cam_curves, "fov": 35, "orthographic": False},
            ],
            "lights": [
                {"frame": 0, "color": (0.6, 0.6, 0.6), "direction": (-0.5, -1.0, 0.5)},
            ],
            "shadows": [
                {"frame": 0, "mode": 1, "distance": 0.1},
            ],
            "properties": [
                {"frame": 0, "visible": True, "ik_states": [
                    {"name": "左足ＩＫ", "enabled": True},
                    {"name": "右足ＩＫ", "enabled": False},
                ]},
            ],
        }
        blob = vmd_format.write_vmd_bytes(motion)
        parsed = vmd_format.read_vmd_bytes(blob)

        self.assertEqual(parsed["version"], 2)
        self.assertEqual(parsed["model_name"], "テストMiku")
        self.assertEqual(len(parsed["bones"]), 2)
        self.assertEqual(parsed["bones"][1]["name"], "左腕")
        self.assertEqual(parsed["bones"][1]["frame"], 15)
        self.assertEqual(parsed["bones"][1]["interp"], curves)
        for a, b in zip(parsed["bones"][1]["location"], (0.1, 0.2, 0.3)):
            self.assertAlmostEqual(a, b, places=5)
        self.assertEqual(len(parsed["morphs"]), 2)
        self.assertEqual(parsed["morphs"][0]["name"], "あ")
        self.assertAlmostEqual(parsed["morphs"][0]["weight"], 0.75, places=5)
        self.assertEqual(len(parsed["cameras"]), 1)
        self.assertEqual(parsed["cameras"][0]["fov"], 35)
        self.assertEqual(parsed["cameras"][0]["interp"], cam_curves)
        self.assertEqual(len(parsed["lights"]), 1)
        self.assertEqual(len(parsed["shadows"]), 1)
        self.assertEqual(len(parsed["properties"]), 1)
        self.assertEqual(parsed["properties"][0]["ik_states"], [
            {"name": "左足ＩＫ", "enabled": True},
            {"name": "右足ＩＫ", "enabled": False},
        ])

    def test_vmd_refuses_bad_magic_and_truncated_counts(self):
        with self.assertRaises(vmd_format.VmdError):
            vmd_format.read_vmd_bytes(b"NOT A VMD FILE" + b"\x00" * 64)
        # Valid header claiming 100 bone frames with no payload bytes.
        bad = vmd_format.VMD_MAGIC_V2.ljust(30, b"\x00") + b"\x00" * 20 + (100).to_bytes(4, "little")
        with self.assertRaises(vmd_format.VmdError):
            vmd_format.read_vmd_bytes(bad)

    def test_vpd_round_trip(self):
        pose = {
            "model_name": "miku.osm",
            "bones": [
                {"name": "左腕", "location": (0.0, 0.0, 0.0), "rotation": (0.0, 0.0, 0.382683, 0.923880)},
                {"name": "右ひじ", "location": (0.1, 0.0, -0.2), "rotation": (0.25, 0.0, 0.0, 0.968246)},
            ],
            "morphs": [
                {"name": "笑い", "weight": 0.8},
            ],
        }
        blob = vmd_format.write_vpd_bytes(pose)
        parsed = vmd_format.read_vpd_bytes(blob)
        self.assertEqual(parsed["model_name"], "miku.osm")
        self.assertEqual(len(parsed["bones"]), 2)
        self.assertEqual(parsed["bones"][0]["name"], "左腕")
        self.assertAlmostEqual(parsed["bones"][0]["rotation"][2], 0.382683, places=5)
        self.assertEqual(len(parsed["morphs"]), 1)
        self.assertEqual(parsed["morphs"][0]["name"], "笑い")
        self.assertAlmostEqual(parsed["morphs"][0]["weight"], 0.8, places=5)

    def test_mmd_japanese_and_role_picker_classification(self):
        self.assertEqual(animator_pack_spec.classify_bone_region("頭"), "HEAD")
        self.assertEqual(animator_pack_spec.classify_bone_region("両目"), "HEAD")
        self.assertEqual(animator_pack_spec.classify_bone_region("上半身"), "SPINE")
        self.assertEqual(animator_pack_spec.classify_bone_region("下半身"), "SPINE")
        self.assertEqual(animator_pack_spec.classify_bone_region("左腕"), "ARM_L")
        self.assertEqual(animator_pack_spec.classify_bone_region("右ひじ"), "ARM_R")
        self.assertEqual(animator_pack_spec.classify_bone_region("左手首"), "HAND_L")
        self.assertEqual(animator_pack_spec.classify_bone_region("左足"), "LEG_L")
        self.assertEqual(animator_pack_spec.classify_bone_region("右ひざ"), "LEG_R")
        # Regression: substring collisions (forearm vs ear, 左足首 vs 首, upper_leg.R vs _l).
        self.assertEqual(animator_pack_spec.classify_bone_region("forearm.R"), "ARM_R")
        self.assertEqual(animator_pack_spec.classify_bone_region("左足首"), "LEG_L")
        self.assertEqual(animator_pack_spec.classify_bone_region("右足首"), "LEG_R")
        self.assertEqual(animator_pack_spec.classify_bone_region("upper_leg.R"), "LEG_R")
        self.assertEqual(animator_pack_spec.classify_bone_region("lower_leg.R"), "LEG_R")
        # Role hint classifies arbitrary bone names cleanly.
        self.assertEqual(animator_pack_spec.classify_bone_region("Bone_042", role="LeftUpperArm"), "ARM_L")
        arms = animator_pack_spec.filter_bones_by_mask(["頭", "上半身", "左腕", "右ひじ", "左足"], preset="ARMS_ONLY")
        self.assertEqual(arms, ["左腕", "右ひじ"])
        # Zero-distance picker de-overlap must push buttons apart cleanly (not negative push).
        pts = animator_pack_spec.project_rig_picker_layout([("Chest", (0.0, 0.0, 1.0)), ("Spine", (0.0, 0.0, 1.0))])
        self.assertGreaterEqual(abs(pts[0]["u"] - pts[1]["u"]), 0.045)

    def test_cp932_char_boundary_diagonal_interp_and_vpd_hardening(self):
        # 8 Japanese chars = 16 Shift-JIS bytes; 15-byte truncation must stop cleanly at 7 chars (14 bytes), no mojibake!
        raw15 = vmd_format._encode_cp932("あいうえおかきく", 15)
        self.assertEqual(len(raw15), 15)
        decoded = vmd_format._decode_cp932(raw15)
        self.assertEqual(decoded, "あいうえおかき")
        self.assertNotIn("\ufffd", decoded)
        # Diagonal-only 64-byte bone interp table (zeroed row 0 for Y/Z/R) must decode properly.
        diag = bytearray(64)
        for ch, vals in enumerate(((10, 20, 90, 110), (15, 25, 95, 115), (20, 30, 100, 120), (25, 35, 105, 125))):
            base = ch * 16
            diag[base], diag[base + 4], diag[base + 8], diag[base + 12] = vals
        self.assertEqual(
            vmd_format.decode_bone_interp(bytes(diag)),
            ((10, 20, 90, 110), (15, 25, 95, 115), (20, 30, 100, 120), (25, 35, 105, 125)),
        )
        # UTF-8 VPD decoded cleanly; unclosed block & NaN refused.
        utf8_vpd = (
            "Vocaloid Pose Data file\r\nmodel.osm;\r\n1;\r\n"
            "Bone0{左腕\r\n  0.0,0.0,0.0;\r\n  0.0,0.0,0.0,1.0;\r\n}\r\n"
        ).encode("utf-8")
        self.assertEqual(vmd_format.read_vpd_bytes(utf8_vpd)["bones"][0]["name"], "左腕")
        with self.assertRaises(vmd_format.VmdError):
            vmd_format.read_vpd_bytes(b"Vocaloid Pose Data file\nBone0{unclosed\n 0,0,0;\n 0,0,0,1;\n")
        with self.assertRaises(vmd_format.VmdError):
            vmd_format.write_vmd_bytes({"bones": [{"name": "x", "frame": 0, "location": (float("nan"), 0, 0), "rotation": (0, 0, 0, 1)}]})

    def test_time_editor_layer_clips_schema_validation(self):
        scene_handle = "scn:" + "a" * 32 + ":0"
        ok = validate_operation({
            "kind": "time_editor_clips",
            "target": scene_handle,
            "parameters": {
                "operation": "LAYER_CLIPS",
                "armature": "Miku_Armature",
                "clip_a_action": "Dance_Body",
                "face_action": "Dance_LipSync",
                "face_frame_offset": 4,
                "output_action": "Dance_Layered",
            },
        })
        self.assertEqual(ok["parameters"]["operation"], "LAYER_CLIPS")
        self.assertEqual(ok["parameters"]["face_frame_offset"], 4)
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "time_editor_clips",
                "target": scene_handle,
                "parameters": {
                    "operation": "LAYER_CLIPS",
                    "armature": "Miku_Armature",
                    "clip_a_action": "Dance_Body",
                },
            })


if __name__ == "__main__":
    unittest.main()
