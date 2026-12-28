# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Milestone 5: DCC Parity, Visual Pose/Clip Library & VAT Live Link v2."""

import suite_isolation  # noqa: F401

from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_v300_registry as v300,
    action_v400_registry as v400,
    game_dev_card as gd_card,
    shape_key_card as sk_card,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.studios.pose_library.store import (  # noqa: E402
    PoseClipLibrary,
    mirror_bone_name,
    resolve_cross_rig_bone,
    slerp_quat,
)
from angelo_agent.studios.vat_livelink.shaders import (  # noqa: E402
    GODOT4_VAT_GDSHADER,
    THREEJS_VAT_GLSL,
    UNREAL_UNITY_VAT_HLSL,
    build_engine_import_descriptors,
)

SCENE = "scn:" + "a" * 32 + ":0"


class _FakeHost:
    def __init__(self):
        self.redraws = 0
        self.closed = None

    def redraw(self):
        self.redraws += 1

    def close(self, reason):
        self.closed = reason


class Milestone5HostTests(unittest.TestCase):
    def test_v400_milestone5_schemas_registered_and_validated(self):
        for kind in ("dcc_parity_tools", "pose_library_ops", "vat_livelink_ops"):
            self.assertIn(kind, v400.V400_SCHEMAS)
            self.assertIn(kind, v300.V300_SCHEMAS)
            self.assertIn(kind, v300.V300_SCENE_KINDS)
            self.assertIsNotNone(v300.v300_work_counts(kind, {}, (10, 10, 10)))

        op1 = validate_operation({
            "kind": "dcc_parity_tools", "target": SCENE,
            "parameters": {"operation": "SURFACE_INSPECTION", "inspection_mode": "DRAFT_ANGLE", "draft_angle_deg": 4.0},
        })
        self.assertEqual(op1["parameters"]["inspection_mode"], "DRAFT_ANGLE")

        op2 = validate_operation({
            "kind": "pose_library_ops", "target": SCENE,
            "parameters": {"operation": "APPLY_BLEND", "entry_name": "HeroIdle", "blend_factor": 0.5, "mirror": True},
        })
        self.assertTrue(op2["parameters"]["mirror"])

        op3 = validate_operation({
            "kind": "vat_livelink_ops", "target": SCENE,
            "parameters": {"operation": "VAT_BAKE", "vat_mode": "FLUID_TOPOLOGY", "engine": "ALL"},
        })
        self.assertEqual(op3["parameters"]["vat_mode"], "FLUID_TOPOLOGY")

    def test_pose_library_store_mirror_cross_rig_and_slerp(self):
        self.assertEqual(mirror_bone_name("upper_arm.L"), "upper_arm.R")
        self.assertEqual(mirror_bone_name("mixamorig:RightHand"), "mixamorig:LeftHand")
        self.assertEqual(mirror_bone_name("foot_r"), "foot_l")

        # Cross-rig semantic resolution: Mixamo -> Rigify & Unreal -> Unity
        rigify_bones = ["pelvis", "spine", "upper_arm.L", "hand.R", "foot.L"]
        self.assertEqual(resolve_cross_rig_bone("mixamorig:LeftArm", rigify_bones), "upper_arm.L")
        self.assertEqual(resolve_cross_rig_bone("RightHand", rigify_bones), "hand.R")
        self.assertEqual(resolve_cross_rig_bone("mixamorig:Hips", rigify_bones), "pelvis")

        # Slerp midpoint between identity & 90-deg Z rotation is 45-deg Z rotation
        q_mid = slerp_quat((1.0, 0.0, 0.0, 0.0), (0.70710678, 0.0, 0.0, 0.70710678), 0.5)
        self.assertAlmostEqual(q_mid[0], 0.9238795, places=4)
        self.assertAlmostEqual(q_mid[3], 0.3826834, places=4)

        with tempfile.TemporaryDirectory() as tmp:
            lib = PoseClipLibrary(tmp)
            lib.save_entry("Victory", kind="POSE", bones={"hand.L": {"loc": [0, 0, 0], "rot_q": [1, 0, 0, 0], "scale": [1, 1, 1]}}, tags=["emote"])
            lib.save_entry("WalkLoop", kind="CLIP", bones={"hips": {"loc": [0, 0, 0], "rot_q": [1, 0, 0, 0], "scale": [1, 1, 1]}}, frames=[{"frame": 1, "bones": {}}, {"frame": 2, "bones": {}}])
            entries = lib.list_entries()
            self.assertEqual([e["name"] for e in entries], ["Victory", "WalkLoop"])
            self.assertEqual(entries[1]["frame_count"], 2)
            self.assertTrue(lib.delete("Victory"))
            self.assertEqual(len(lib.list_entries()), 1)

    def test_vat_mit_shaders_and_engine_import_descriptors(self):
        self.assertIn("SPDX-License-Identifier: MIT", UNREAL_UNITY_VAT_HLSL)
        self.assertIn("SPDX-License-Identifier: MIT", GODOT4_VAT_GDSHADER)
        self.assertIn("SPDX-License-Identifier: MIT", THREEJS_VAT_GLSL)
        descs = build_engine_import_descriptors("ClothFlag", {"pos_texture": "ClothFlag_VAT_Pos.exr"})
        self.assertEqual(set(descs.keys()), {"UNREAL", "UNITY", "GODOT", "THREEJS"})
        self.assertFalse(descs["UNREAL"]["vat_textures"]["SRGB"])
        self.assertEqual(descs["UNITY"]["vat_textures"]["filterMode"], "Point")
        self.assertFalse(descs["GODOT"]["vat_textures"]["mipmaps/generate"])
        self.assertEqual(descs["THREEJS"]["vat_textures"]["colorSpace"], "NoColorSpace")

    def test_host_cards_expose_milestone5_actions(self):
        # ShapeKeyCard exposes Apply Modifiers (Keep Keys)
        sk_calls = []

        class _SkSrc:
            def snapshot(self):
                return sk_card.Snapshot(active_name="HeroHead", key_count=12)

            def apply(self, action, options, host):
                sk_calls.append(action)
                return (True, "Applied")

        card1 = sk_card.ShapeKeyCard(_SkSrc())
        card1.act("apply_mods_keep_keys", None, _FakeHost())
        self.assertEqual(sk_calls, ["apply_mods_keep_keys"])

        # GameDevCard exposes VAT & AI Cleanup tab
        gd_calls = []

        class _GdSrc:
            def snapshot(self):
                return gd_card.Snapshot(mesh_name="SimFlag")

            def apply(self, action, params, host):
                gd_calls.append((action, params["vat_mode"]))
                return (True, "done", "OK", "")

        card2 = gd_card.GameDevCard(_GdSrc())
        host2 = _FakeHost()
        card2.act("tab", "VAT_CLEANUP", host2)
        card2.act("vat_mode", "RIGID_BODY", host2)
        card2.act("vat_bake", None, host2)
        card2.act("ai_mesh_cleanup", None, host2)
        self.assertEqual(gd_calls, [("vat_bake", "RIGID_BODY"), ("ai_mesh_cleanup", "RIGID_BODY")])


if __name__ == "__main__":
    unittest.main()
