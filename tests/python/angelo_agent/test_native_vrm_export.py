# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests (no Blender, NO_NUMPY_OK) for Angelo's native VRM 1.0, VRM 0.x, and VRMA pipeline."""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import math
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    vrm_builder,
    vrm_builder_v0,
    vrm_glb,
    vrm_mapping,
    vrm_math,
    vrm_spec,
    vrm_validate,
    vrm_verify,
)

# Minimal valid 1x1 RGBA PNG bytes for embedded thumbnail tests.
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _standard_humanoid_tree(prefix="", style="vrm1"):
    """Build ``(bone_names, parent_map)`` for a full 55-bone humanoid skeleton."""
    bones = []
    parents = {}

    def add(name, parent=None):
        full = prefix + name
        bones.append(full)
        parents[full] = (prefix + parent) if parent else None

    if style == "vrm1":
        for vrm_bone in vrm_spec.HUMANOID_BONE_NAMES:
            add(vrm_bone, vrm_spec.HUMANOID_PARENT[vrm_bone])
    elif style == "vroid":
        table = {
            "hips": "J_Bip_C_Hips", "spine": "J_Bip_C_Spine", "chest": "J_Bip_C_Chest",
            "upperChest": "J_Bip_C_UpperChest", "neck": "J_Bip_C_Neck", "head": "J_Bip_C_Head",
            "leftEye": "J_Adj_L_FaceEye", "rightEye": "J_Adj_R_FaceEye",
            "leftShoulder": "J_Bip_L_Shoulder", "leftUpperArm": "J_Bip_L_UpperArm",
            "leftLowerArm": "J_Bip_L_LowerArm", "leftHand": "J_Bip_L_Hand",
            "rightShoulder": "J_Bip_R_Shoulder", "rightUpperArm": "J_Bip_R_UpperArm",
            "rightLowerArm": "J_Bip_R_LowerArm", "rightHand": "J_Bip_R_Hand",
            "leftUpperLeg": "J_Bip_L_UpperLeg", "leftLowerLeg": "J_Bip_L_LowerLeg",
            "leftFoot": "J_Bip_L_Foot", "leftToes": "J_Bip_L_ToeBase",
            "rightUpperLeg": "J_Bip_R_UpperLeg", "rightLowerLeg": "J_Bip_R_LowerLeg",
            "rightFoot": "J_Bip_R_Foot", "rightToes": "J_Bip_R_ToeBase",
            "leftThumbMetacarpal": "J_Bip_L_Thumb1", "leftThumbProximal": "J_Bip_L_Thumb2",
            "leftThumbDistal": "J_Bip_L_Thumb3",
            "rightThumbMetacarpal": "J_Bip_R_Thumb1", "rightThumbProximal": "J_Bip_R_Thumb2",
            "rightThumbDistal": "J_Bip_R_Thumb3",
        }
        for vrm_bone, bname in table.items():
            p_vrm = vrm_spec.HUMANOID_PARENT[vrm_bone]
            while p_vrm and p_vrm not in table:
                p_vrm = vrm_spec.HUMANOID_PARENT.get(p_vrm)
            bones.append(bname)
            parents[bname] = table.get(p_vrm)
    elif style == "mixamo":
        table = {
            "hips": "mixamorig:Hips", "spine": "mixamorig:Spine", "chest": "mixamorig:Spine1",
            "upperChest": "mixamorig:Spine2", "neck": "mixamorig:Neck", "head": "mixamorig:Head",
            "leftShoulder": "mixamorig:LeftShoulder", "leftUpperArm": "mixamorig:LeftArm",
            "leftLowerArm": "mixamorig:LeftForeArm", "leftHand": "mixamorig:LeftHand",
            "rightShoulder": "mixamorig:RightShoulder", "rightUpperArm": "mixamorig:RightArm",
            "rightLowerArm": "mixamorig:RightForeArm", "rightHand": "mixamorig:RightHand",
            "leftUpperLeg": "mixamorig:LeftUpLeg", "leftLowerLeg": "mixamorig:LeftLeg",
            "leftFoot": "mixamorig:LeftFoot", "leftToes": "mixamorig:LeftToeBase",
            "rightUpperLeg": "mixamorig:RightUpLeg", "rightLowerLeg": "mixamorig:RightLeg",
            "rightFoot": "mixamorig:RightFoot", "rightToes": "mixamorig:RightToeBase",
            "leftThumbMetacarpal": "mixamorig:LeftHandThumb1", "leftThumbProximal": "mixamorig:LeftHandThumb2",
            "leftThumbDistal": "mixamorig:LeftHandThumb3",
        }
        for vrm_bone, bname in table.items():
            p_vrm = vrm_spec.HUMANOID_PARENT[vrm_bone]
            while p_vrm and p_vrm not in table:
                p_vrm = vrm_spec.HUMANOID_PARENT.get(p_vrm)
            bones.append(bname)
            parents[bname] = table.get(p_vrm)
    elif style == "mmd":
        table = {
            "hips": "下半身", "spine": "上半身", "chest": "上半身2", "neck": "首", "head": "頭",
            "leftEye": "左目", "rightEye": "右目",
            "leftShoulder": "左肩", "leftUpperArm": "左腕", "leftLowerArm": "左ひじ", "leftHand": "左手首",
            "rightShoulder": "右肩", "rightUpperArm": "右腕", "rightLowerArm": "右ひじ", "rightHand": "右手首",
            "leftUpperLeg": "左足", "leftLowerLeg": "左ひざ", "leftFoot": "左足首", "leftToes": "左つま先",
            "rightUpperLeg": "右足", "rightLowerLeg": "右ひざ", "rightFoot": "右足首", "rightToes": "右つま先",
            "leftThumbMetacarpal": "左親指０", "leftThumbProximal": "左親指１", "leftThumbDistal": "左親指２",
        }
        for vrm_bone, bname in table.items():
            p_vrm = vrm_spec.HUMANOID_PARENT[vrm_bone]
            while p_vrm and p_vrm not in table:
                p_vrm = vrm_spec.HUMANOID_PARENT.get(p_vrm)
            bones.append(bname)
            parents[bname] = table.get(p_vrm)
    return bones, parents


def _build_synthetic_glb():
    """Build a minimal binary GLB with a 15-bone humanoid + hair spring bone, rotated rest joints,
    skinned mesh with normals/tangents/morph target deltas & non-zero rest morph weights, and a bone-parented prop."""
    bin_data = bytearray()
    doc = {
        "asset": {"version": "2.0", "generator": "Test"},
        "scene": 0,
        "scenes": [{"nodes": [0, 19]}],
        "nodes": [],
        "meshes": [],
        "materials": [
            {"name": "BodyToon", "pbrMetallicRoughness": {"baseColorFactor": [0.9, 0.7, 0.6, 1.0]}},
            {"name": "Lashes", "pbrMetallicRoughness": {"baseColorFactor": [0.1, 0.1, 0.1, 1.0]}},
        ],
        "skins": [],
        "accessors": [],
        "bufferViews": [],
        "buffers": [{}],
    }

    # Build 20 joint nodes: 17 VRM 0.x/1.0 required humanoid bones (incl. chest & neck) + eyes + Hair_01.
    joint_defs = [
        ("hips", None, [0.0, 0.9, 0.0], [0.0, 0.0, 0.7071068, 0.7071068]),  # Intentionally rotated 90 deg!
        ("spine", 0, [0.0, 0.12, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("chest", 1, [0.0, 0.16, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("neck", 2, [0.0, 0.16, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("head", 3, [0.0, 0.16, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("leftEye", 4, [0.03, 0.06, 0.08], [0.0, 0.0, 0.0, 1.0]),
        ("rightEye", 4, [-0.03, 0.06, 0.08], [0.0, 0.0, 0.0, 1.0]),
        ("Hair_01", 4, [0.0, 0.05, -0.08], [0.0, 0.0, 0.0, 1.0]),
        ("leftUpperArm", 2, [0.18, 0.15, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("leftLowerArm", 8, [0.25, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("leftHand", 9, [0.22, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("rightUpperArm", 2, [-0.18, 0.15, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("rightLowerArm", 11, [-0.25, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("rightHand", 12, [-0.22, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("leftUpperLeg", 0, [0.1, -0.05, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("leftLowerLeg", 14, [0.0, -0.4, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("leftFoot", 15, [0.0, -0.4, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("rightUpperLeg", 0, [-0.1, -0.05, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("rightLowerLeg", 17, [0.0, -0.4, 0.0], [0.0, 0.0, 0.0, 1.0]),
        ("rightFoot", 18, [0.0, -0.4, 0.0], [0.0, 0.0, 0.0, 1.0]),
    ]
    doc["scenes"] = [{"nodes": [0, 21]}]
    for name, parent, trans, rot in joint_defs:
        nd = {"name": name, "translation": list(trans)}
        if rot != [0.0, 0.0, 0.0, 1.0]:
            nd["rotation"] = list(rot)
        idx = len(doc["nodes"])
        doc["nodes"].append(nd)
        if parent is not None:
            doc["nodes"][parent].setdefault("children", []).append(idx)

    # Node 20: bone-parented rigid glasses mesh under head (node 4).
    doc["nodes"].append({"name": "Glasses", "mesh": 1, "translation": [0.0, 0.06, 0.09]})
    doc["nodes"][4].setdefault("children", []).append(20)

    # Node 21: skinned Body mesh node at scene root.
    doc["nodes"].append({"name": "Body", "mesh": 0, "skin": 0})

    def add_accessor(raw, comp_type, acc_type, count, min_v=None, max_v=None):
        bv = vrm_glb.append_buffer_view(doc, bin_data, raw)
        acc = {"bufferView": bv, "componentType": comp_type, "count": count, "type": acc_type}
        if min_v is not None:
            acc["min"] = min_v
        if max_v is not None:
            acc["max"] = max_v
        idx = len(doc["accessors"])
        doc["accessors"].append(acc)
        return idx

    pos = [(0.0, 0.0, 0.1), (0.3, 0.0, 0.1), (0.0, 1.5, 0.1)]
    nrm = [(0.0, 0.0, 1.0)] * 3
    tan = [(1.0, 0.0, 0.0, 1.0)] * 3
    d_pos = [(0.0, 0.05, 0.02), (0.0, 0.05, 0.02), (0.0, 0.05, 0.02)]
    d_nrm = [(0.0, 0.01, 0.0)] * 3
    joints_v = [(0, 0, 0, 0)] * 3
    weights_v = [(1.0, 0.0, 0.0, 0.0)] * 3
    indices_v = (0, 1, 2)

    p_acc = add_accessor(struct.pack("<9f", *[c for v in pos for c in v]), 5126, "VEC3", 3, [0.0, 0.0, 0.1], [0.3, 1.5, 0.1])
    n_acc = add_accessor(struct.pack("<9f", *[c for v in nrm for c in v]), 5126, "VEC3", 3)
    t_acc = add_accessor(struct.pack("<12f", *[c for v in tan for c in v]), 5126, "VEC4", 3)
    j_acc = add_accessor(struct.pack("<12H", *[c for v in joints_v for c in v]), 5123, "VEC4", 3)
    w_acc = add_accessor(struct.pack("<12f", *[c for v in weights_v for c in v]), 5126, "VEC4", 3)
    i_acc = add_accessor(struct.pack("<3H", *indices_v), 5123, "SCALAR", 3)
    mp_acc = add_accessor(struct.pack("<9f", *[c for v in d_pos for c in v]), 5126, "VEC3", 3)
    mn_acc = add_accessor(struct.pack("<9f", *[c for v in d_nrm for c in v]), 5126, "VEC3", 3)

    # Initial IBMs (world_before[0]^{-1} so bind-world is identity, matching Blender glTF exports!).
    world0, _ = vrm_math.compute_world_matrices(doc)
    ibm_raw = bytearray()
    for ji in range(20):
        ibm_raw.extend(struct.pack("<16f", *vrm_math.mat4_to_col_major(vrm_math.mat4_inv(world0[ji]))))
    ibm_acc = add_accessor(bytes(ibm_raw), 5126, "MAT4", 20)

    doc["meshes"].append({
        "name": "Body",
        "weights": [0.42],  # Intentionally non-zero: normalizer MUST zero this!
        "extras": {"targetNames": ["Fcl_ALL_Joy"]},
        "primitives": [{
            "attributes": {"POSITION": p_acc, "NORMAL": n_acc, "TANGENT": t_acc, "JOINTS_0": j_acc, "WEIGHTS_0": w_acc},
            "indices": i_acc, "material": 0,
            "targets": [{"POSITION": mp_acc, "NORMAL": mn_acc}],
        }],
    })
    doc["meshes"].append({
        "name": "Glasses",
        "primitives": [{"attributes": {"POSITION": p_acc, "NORMAL": n_acc}, "indices": i_acc, "material": 1}],
    })
    doc["skins"].append({"joints": list(range(20)), "inverseBindMatrices": ibm_acc})

    humanoid = {name: name for name, *_ in joint_defs if name in vrm_spec.HUMANOID_PARENT}
    payload = {
        "meta": {"name": "Test Avatar", "version": "1.0.0", "authors": ["Angelo QA"]},
        "humanoid": humanoid,
        "expressions_preset": {
            "happy": {"binds": [{"mesh": "Body", "shape_key": "Fcl_ALL_Joy", "weight": 1.0}], "is_binary": False},
            "neutral": {"binds": [], "is_binary": False},
        },
        "expressions_custom": {
            "jawOpen": {"binds": [{"mesh": "Body", "shape_key": "Fcl_ALL_Joy", "weight": 0.5}], "is_binary": False},
        },
        "first_person_meshes": {"Body": "both", "Glasses": "thirdPersonOnly"},
        "look_at": {"type": "bone", "offset_from_head": [0.0, 0.06, 0.0]},
        "materials": {
            "BodyToon": {
                "enabled": True, "unlit": False,
                "baseColorFactor": [0.9, 0.7, 0.6, 1.0], "shadeColorFactor": [0.6, 0.4, 0.4],
                "shadingShiftFactor": 0.0, "shadingToonyFactor": 0.9,
                "outlineWidthMode": "worldCoordinates", "outlineWidthFactor": 0.002,
            },
            "Lashes": {"enabled": True, "unlit": True, "baseColorFactor": [0.1, 0.1, 0.1, 1.0]},
        },
        "springs": [{
            "name": "Hair_01", "root_bone": "Hair_01", "bones": ["Hair_01"],
            "stiffness": 1.2, "drag_force": 0.4, "gravity_power": 0.15,
            "gravity_dir": [0.0, -1.0, 0.0], "hit_radius": 0.02,
            "center_bone": "hips", "collider_groups": ["Head", "Arms"],
        }],
        "colliders": [
            {"group": "Head", "bone": "head", "shape": "sphere", "offset": [0.0, 0.05, 0.0], "tail": [0.0, 0.0, 0.0], "radius": 0.10},
            {"group": "Arms", "bone": "leftUpperArm", "shape": "capsule", "offset": [0.0, 0.0, 0.0], "tail": [0.0, -0.22, 0.0], "radius": 0.045},
        ],
        "node_constraints": [
            {"kind": "roll", "node": "leftLowerArm", "source": "leftUpperArm", "rollAxis": "X", "weight": 0.5},
        ],
        "leaf_bone_tails": {"Hair_01": [0.0, -0.12, -0.03]},
        "extra_textures": {"__thumbnail__": (TINY_PNG, "image/png")},
    }
    return vrm_glb.build_glb(doc, bin_data), payload


class TestVrmMapping(unittest.TestCase):
    def test_vrm1_vroid_mixamo_mmd_mapping(self):
        for style in ("vrm1", "vroid", "mixamo", "mmd"):
            bones, parents = _standard_humanoid_tree(style=style)
            mapped = vrm_mapping.auto_map_humanoid_bones(bones, parents)
            for req in vrm_spec.HUMANOID_REQUIRED:
                self.assertIn(req, mapped, f"{style} missing required bone {req}")
            self.assertIn("leftThumbMetacarpal", mapped, style)
            self.assertIn("leftThumbProximal", mapped, style)
            self.assertIn("leftThumbDistal", mapped, style)

    def test_vrm0_thumb_shift_and_roundtrip(self):
        bones = [
            "hips", "spine", "head",
            "leftUpperArm", "leftLowerArm", "leftHand",
            "leftThumbProximal", "leftThumbIntermediate", "leftThumbDistal",
            "rightUpperArm", "rightLowerArm", "rightHand",
            "leftUpperLeg", "leftLowerLeg", "leftFoot",
            "rightUpperLeg", "rightLowerLeg", "rightFoot",
        ]
        parents = {
            "hips": None, "spine": "hips", "head": "spine",
            "leftUpperArm": "spine", "leftLowerArm": "leftUpperArm", "leftHand": "leftLowerArm",
            "leftThumbProximal": "leftHand", "leftThumbIntermediate": "leftThumbProximal",
            "leftThumbDistal": "leftThumbIntermediate",
            "rightUpperArm": "spine", "rightLowerArm": "rightUpperArm", "rightHand": "rightLowerArm",
            "leftUpperLeg": "hips", "leftLowerLeg": "leftUpperLeg", "leftFoot": "leftLowerLeg",
            "rightUpperLeg": "hips", "rightLowerLeg": "rightUpperLeg", "rightFoot": "rightLowerLeg",
        }
        mapped = vrm_mapping.auto_map_humanoid_bones(bones, parents)
        self.assertEqual(mapped["leftThumbMetacarpal"], "leftThumbProximal")
        self.assertEqual(mapped["leftThumbProximal"], "leftThumbIntermediate")
        self.assertEqual(mapped["leftThumbDistal"], "leftThumbDistal")
        self.assertEqual(vrm_spec.vrm0_bone_name("leftThumbMetacarpal"), "leftThumbProximal")
        self.assertEqual(vrm_spec.vrm0_bone_name("leftThumbProximal"), "leftThumbIntermediate")

    def test_ancestry_enforcement_drops_invalid_bone(self):
        bones, parents = _standard_humanoid_tree(style="vrm1")
        parents["head"] = None  # Break hierarchy: head is no longer a descendant of spine/hips!
        mapped = vrm_mapping.auto_map_humanoid_bones(bones, parents)
        self.assertNotIn("head", mapped)
        self.assertIn("hips", mapped)

    def test_expression_mapping_vroid_and_arkit_composite(self):
        presets, custom = vrm_mapping.auto_map_expressions(
            {"Face": ["Fcl_MTH_A", "まばたき", "Fcl_ALL_Joy"]}, include_arkit_custom=False,
        )
        self.assertEqual(presets["aa"]["binds"][0]["shape_key"], "Fcl_MTH_A")
        self.assertEqual(presets["blink"]["binds"][0]["shape_key"], "まばたき")
        self.assertEqual(presets["happy"]["binds"][0]["shape_key"], "Fcl_ALL_Joy")
        self.assertEqual(custom, {})

        arkit_presets, arkit_custom = vrm_mapping.auto_map_expressions(
            {"Face": ["jawOpen", "eyeBlinkLeft", "eyeBlinkRight", "mouthSmileLeft", "mouthSmileRight", "cheekPuff"]},
            include_arkit_custom=True,
        )
        self.assertTrue(arkit_presets["aa"]["binds"])
        self.assertTrue(arkit_presets["happy"]["binds"])
        self.assertIn("cheekPuff", arkit_custom)
        self.assertIn("jawOpen", arkit_custom)

    def test_spring_bones_colliders_and_first_person(self):
        bones, parents = _standard_humanoid_tree(style="vrm1")
        bones += ["Hair_Back_01", "Hair_Back_02", "Skirt_L_01", "Skirt_L_02", "ForearmTwist_L", "CatEar_L_01"]
        parents.update({"Hair_Back_01": "head", "Hair_Back_02": "Hair_Back_01",
                        "Skirt_L_01": "hips", "Skirt_L_02": "Skirt_L_01",
                        "ForearmTwist_L": "leftLowerArm", "CatEar_L_01": "head"})
        humanoid = vrm_mapping.auto_map_humanoid_bones(bones, parents)
        springs, colliders = vrm_mapping.auto_detect_spring_bones(bones, parents, humanoid)
        names = {s["root_bone"] for s in springs}
        self.assertEqual(names, {"Hair_Back_01", "Skirt_L_01", "CatEar_L_01"})
        self.assertNotIn("ForearmTwist_L", names)
        self.assertGreaterEqual(len(colliders), 5)
        anns = vrm_mapping.auto_first_person_annotations(["Body", "Face", "Hair", "Glasses"])
        self.assertEqual(anns, {"Body": "both", "Face": "auto", "Hair": "thirdPersonOnly", "Glasses": "thirdPersonOnly"})


class TestVrmValidation(unittest.TestCase):
    def _clean_facts(self):
        bones, parents = _standard_humanoid_tree(style="vrm1")
        humanoid = {b: b for b in bones}
        return {
            "armature": "AvatarRig", "bone_names": bones, "parent_map": parents,
            "bone_heads": {"leftUpperArm": (0.15, 0.0, 1.35), "leftLowerArm": (0.40, 0.0, 1.35),
                           "rightUpperArm": (-0.15, 0.0, 1.35), "rightLowerArm": (-0.40, 0.0, 1.35)},
            "bone_tails": {}, "humanoid": humanoid,
            "meta": dict(vrm_spec.DEFAULT_META, name="Hero", authors=["Studio"]),
            "meshes": [{"name": "Body", "triangles": 12000, "material_count": 2, "has_uv": True,
                        "max_influences": 4, "shape_keys": ["Smile"], "skinned": True}],
            "expressions": {"happy": {"binds": [{"mesh": "Body", "shape_key": "Smile", "weight": 1.0}]}},
            "springs": [], "colliders": [], "unit_scale": 1.0, "armature_scale": (1.0, 1.0, 1.0),
            "facing_y": -1.0, "height_m": 1.65,
        }

    def test_clean_facts_pass(self):
        report = vrm_validate.validate_vrm_facts(self._clean_facts(), "1.0")
        self.assertTrue(report["valid"])
        self.assertEqual(report["verdict"], "clean")

    def test_error_and_warning_detection(self):
        facts = self._clean_facts()
        del facts["humanoid"]["head"]
        facts["humanoid"]["spine"] = "hips"  # Duplicate!
        facts["meshes"][0]["has_uv"] = False
        facts["meshes"][0]["max_influences"] = 6
        facts["meta"]["avatarPermission"] = "notValid"
        facts["expressions"]["happy"]["binds"][0]["shape_key"] = "MissingKey"
        report = vrm_validate.validate_vrm_facts(facts, "1.0")
        codes = {f["code"] for f in report["findings"]}
        self.assertFalse(report["valid"])
        for expected in ("vrm_missing_required_bone", "vrm_duplicate_bone", "vrm_invalid_meta_enum",
                         "vrm_missing_uv", "vrm_excess_bone_weights", "vrm_expr_missing_shape_key"):
            self.assertIn(expected, codes)


class TestVrmGlbAndBuilders(unittest.TestCase):
    def test_vrm1_normalize_build_and_verify(self):
        raw_glb, payload = _build_synthetic_glb()
        doc, bin_data = vrm_glb.parse_glb(raw_glb)
        doc, bin_data, tail_map = vrm_glb.normalize_vrm_glb(
            doc, bin_data, yaw_radians=0.0, normalize_bones=True,
            leaf_bone_tails=payload["leaf_bone_tails"],
        )
        # Rotated root joint must now have zero rotation (pure translation hierarchy).
        self.assertNotIn("rotation", doc["nodes"][0])
        self.assertEqual(doc["meshes"][0]["weights"], [0.0])
        self.assertIn(7, tail_map)  # Node 7 is Hair_01; mapped to synthetic leaf tail node index.

        doc, bin_data = vrm_builder.apply_vrm1_extensions(doc, bin_data, payload, tail_map=tail_map, yaw_radians=0.0)
        final_bytes = vrm_glb.build_glb(doc, bin_data)
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "avatar_v1.vrm")
            Path(out).write_bytes(final_bytes)
            rb = vrm_verify.verify_vrm_file(out, expected_version="1.0", forbidden_paths=(tmp,))
            self.assertTrue(rb["verified"], rb["issues"])
            self.assertEqual(rb["verdict"], "clean")
            self.assertEqual(rb["spec_version"], "1.0")
            self.assertEqual(rb["stats"]["springs"], 1)
            self.assertGreaterEqual(rb["stats"]["mtoon_materials"], 1)
            self.assertEqual(rb["stats"]["constraints"], 1)
            self.assertIn("VRMC_vrm", doc["extensions"])
            self.assertIn("thumbnailImage", doc["extensions"]["VRMC_vrm"]["meta"])
            self.assertIn("KHR_materials_unlit", doc["materials"][1].get("extensions", {}))

    def test_vrm0_normalize_180_yaw_build_and_verify(self):
        raw_glb, payload = _build_synthetic_glb()
        doc, bin_data = vrm_glb.parse_glb(raw_glb)
        doc, bin_data, _ = vrm_glb.normalize_vrm_glb(doc, bin_data, yaw_radians=math.pi, normalize_bones=True)
        # Position (0.0, 0.0, +0.1) rotated 180 deg around Y must land at (0.0, 0.0, -0.1).
        verts = vrm_glb.read_accessor_floats(doc, bin_data, doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"])
        self.assertAlmostEqual(verts[0][2], -0.1, places=5)

        doc, bin_data = vrm_builder_v0.apply_vrm0_extension(doc, bin_data, payload, yaw_radians=math.pi)
        final_bytes = vrm_glb.build_glb(doc, bin_data)
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "avatar_v0.vrm")
            Path(out).write_bytes(final_bytes)
            rb = vrm_verify.verify_vrm_file(out, expected_version="0.0", forbidden_paths=(tmp,))
            self.assertTrue(rb["verified"], rb["issues"])
            self.assertEqual(rb["verdict"], "clean")
            self.assertEqual(rb["spec_version"], "0.0")
            vrm0 = doc["extensions"]["VRM"]
            self.assertIn("violentUssageName", vrm0["meta"])
            self.assertIn("stiffiness", vrm0["secondaryAnimation"]["boneGroups"][0])
            # Capsule collider was approximated into 3 spheres in VRM 0.x!
            arms_grp = next(g for g in vrm0["secondaryAnimation"]["colliderGroups"] if len(g["colliders"]) == 3)
            self.assertIsInstance(arms_grp["colliders"][0]["offset"], dict)
            # Blendshape weight scaled 0..100 on mesh index.
            happy = next(g for g in vrm0["blendShapeMaster"]["blendShapeGroups"] if g["presetName"] == "joy")
            self.assertAlmostEqual(happy["binds"][0]["weight"], 100.0, places=3)

    def test_verifier_catches_leak_and_external_uri(self):
        raw_glb, payload = _build_synthetic_glb()
        doc, bin_data = vrm_glb.parse_glb(raw_glb)
        doc, bin_data, tail_map = vrm_glb.normalize_vrm_glb(doc, bin_data, yaw_radians=0.0, leaf_bone_tails=payload["leaf_bone_tails"])
        doc, bin_data = vrm_builder.apply_vrm1_extensions(doc, bin_data, payload, tail_map=tail_map)
        doc["images"][0]["uri"] = "file:///Users/secret/avatar.png"
        doc["extensions"]["VRMC_vrm"]["meta"]["name"] = "/Users/secret/project"
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "bad.vrm")
            Path(out).write_bytes(vrm_glb.build_glb(doc, bin_data))
            rb = vrm_verify.verify_vrm_file(out, expected_version="1.0", forbidden_paths=("/Users/secret",))
            codes = {i["code"] for i in rb["issues"]}
            self.assertFalse(rb["verified"])
            self.assertIn("vrm_external_uri", codes)
            self.assertIn("vrm_local_path_leak", codes)

    def test_sparse_morph_accessor_normalization(self):
        raw_glb, _ = _build_synthetic_glb()
        doc, bin_data = vrm_glb.parse_glb(raw_glb)
        # Replace morph target POSITION accessor with a glTF 2.0 sparse accessor (no base bufferView!).
        idx_bv = vrm_glb.append_buffer_view(doc, bin_data, struct.pack("<H", 2))
        val_bv = vrm_glb.append_buffer_view(doc, bin_data, struct.pack("<3f", 0.0, 0.04, 0.03))
        sp_acc = len(doc["accessors"])
        doc["accessors"].append({
            "componentType": 5126, "count": 3, "type": "VEC3",
            "sparse": {
                "count": 1,
                "indices": {"bufferView": idx_bv, "byteOffset": 0, "componentType": 5123},
                "values": {"bufferView": val_bv, "byteOffset": 0},
            },
        })
        doc["meshes"][0]["primitives"][0]["targets"][0]["POSITION"] = sp_acc
        doc, bin_data, _ = vrm_glb.normalize_vrm_glb(doc, bin_data, yaw_radians=math.pi, normalize_bones=True)
        new_acc = doc["meshes"][0]["primitives"][0]["targets"][0]["POSITION"]
        deltas = vrm_glb.read_accessor_floats(doc, bin_data, new_acc)
        self.assertEqual(len(deltas), 3)
        self.assertAlmostEqual(deltas[0][2], 0.0, places=5)
        self.assertAlmostEqual(deltas[2][1], 0.04, places=5)
        self.assertAlmostEqual(deltas[2][2], -0.03, places=5)

    def test_vrma_excludes_eyes_and_look_expressions(self):
        from angelo_agent import vrm_vrma

        raw_glb, payload = _build_synthetic_glb()
        doc, bin_data = vrm_glb.parse_glb(raw_glb)
        t_bv = vrm_glb.append_buffer_view(doc, bin_data, struct.pack("<2f", 0.0, 1.0))
        q_bv = vrm_glb.append_buffer_view(doc, bin_data, struct.pack("<8f", 0, 0, 0, 1, 0, 0.1, 0, 0.995))
        s_bv = vrm_glb.append_buffer_view(doc, bin_data, struct.pack("<6f", 1, 1, 1, 2, 2, 2))
        t_acc = len(doc["accessors"])
        doc["accessors"].append({"bufferView": t_bv, "componentType": 5126, "count": 2, "type": "SCALAR"})
        q_acc = len(doc["accessors"])
        doc["accessors"].append({"bufferView": q_bv, "componentType": 5126, "count": 2, "type": "VEC4"})
        s_acc = len(doc["accessors"])
        doc["accessors"].append({"bufferView": s_bv, "componentType": 5126, "count": 2, "type": "VEC3"})
        doc["animations"] = [{
            "name": "Wave",
            "samplers": [
                {"input": t_acc, "output": q_acc, "interpolation": "LINEAR"},
                {"input": t_acc, "output": s_acc, "interpolation": "LINEAR"},
                {"input": t_acc, "output": s_acc, "interpolation": "LINEAR"},
            ],
            "channels": [
                {"sampler": 0, "target": {"node": 0, "path": "rotation"}},
                {"sampler": 1, "target": {"node": 0, "path": "scale"}},        # Illegal on humanoid!
                {"sampler": 2, "target": {"node": 1, "path": "translation"}},  # Illegal on non-hips!
            ],
        }]
        doc, bin_data = vrm_vrma.sanitize_vrma_glb(doc, bin_data, payload["humanoid"], yaw_radians=0.0)
        doc = vrm_builder.apply_vrma_extension(
            doc, payload["humanoid"],
            expression_nodes={"happy": 0, "lookUp": 0, "neutral": 0},
        )
        # Illegal scale & non-hips translation channels must have been stripped.
        self.assertEqual(len(doc["animations"][0]["channels"]), 1)
        self.assertEqual(doc["animations"][0]["channels"][0]["target"]["path"], "rotation")
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "wave.vrma")
            Path(out).write_bytes(vrm_glb.build_glb(doc, bin_data))
            rb = vrm_verify.verify_vrma_file(out)
            self.assertTrue(rb["verified"], rb["issues"])
            hb = doc["extensions"]["VRMC_vrm_animation"]["humanoid"]["humanBones"]
            self.assertIn("hips", hb)
            self.assertNotIn("leftEye", hb)
            self.assertNotIn("rightEye", hb)
            presets = doc["extensions"]["VRMC_vrm_animation"]["expressions"]["preset"]
            self.assertIn("happy", presets)
            self.assertNotIn("lookUp", presets)
            self.assertNotIn("neutral", presets)


class TestVrmAuditRegressions(unittest.TestCase):
    def test_translated_skinned_mesh_no_double_transform_and_rigid_armature_child_preserved(self):
        """Regression for Astra/Opus/Fable/Neon C1+C2: skinned mesh under translated Armature keeps X=3 (not X=5),
        and rigid prop parented under Armature keeps X=2 (not X=0)."""
        bin_data = bytearray()
        doc = {
            "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
            "nodes": [
                {"name": "Armature", "translation": [2.0, 0.0, 0.0], "children": [1, 2, 3]},
                {"name": "hips", "translation": [0.0, 0.0, 0.0]},
                {"name": "Body", "mesh": 0, "skin": 0},
                {"name": "Hat", "mesh": 1, "translation": [0.0, 1.5, 0.0]},
            ],
            "meshes": [], "skins": [], "accessors": [], "bufferViews": [], "buffers": [{}],
        }
        # Skinned vertex already in world space (X=3.0), matching Blender io_scene_gltf2!
        p_bv = vrm_glb.append_buffer_view(doc, bin_data, struct.pack("<9f", 3.0, 0.0, 0.0, 3.5, 0.0, 0.0, 3.0, 1.0, 0.0))
        i_bv = vrm_glb.append_buffer_view(doc, bin_data, struct.pack("<3H", 0, 1, 2))
        ibm_bv = vrm_glb.append_buffer_view(
            doc, bin_data, struct.pack("<16f", *vrm_math.mat4_to_col_major(vrm_math.mat4_translation((-2.0, 0.0, 0.0)))),
        )
        doc["accessors"] = [
            {"bufferView": p_bv, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": i_bv, "componentType": 5123, "count": 3, "type": "SCALAR"},
            {"bufferView": ibm_bv, "componentType": 5126, "count": 1, "type": "MAT4"},
        ]
        doc["meshes"] = [
            {"name": "Body", "primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]},
            {"name": "Hat", "primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]},
        ]
        doc["skins"] = [{"joints": [1], "inverseBindMatrices": 2}]
        doc, bin_data, _ = vrm_glb.normalize_vrm_glb(doc, bin_data, yaw_radians=0.0, normalize_bones=True)
        # Skinned vertex X must stay 3.0 (NOT double-transformed to 5.0!).
        verts = vrm_glb.read_accessor_floats(doc, bin_data, doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"])
        self.assertAlmostEqual(verts[0][0], 3.0, places=5)
        # Rigid Hat under Armature must keep world X=2.0 (NOT snapped to 0.0!).
        world_after, _ = vrm_math.compute_world_matrices(doc)
        self.assertAlmostEqual(world_after[3][0][3], 2.0, places=5)
        self.assertAlmostEqual(world_after[3][1][3], 1.5, places=5)
        # Dead pre-normalization accessors must be pruned (compacted).
        self.assertEqual(len(doc["accessors"]), 3)

    def test_vrm0_requires_17_bones_and_exact_mtoon_conversion_and_thumb_decode(self):
        # VRM 0.x requires chest & neck (17 bones); VRM 1.0 requires 15.
        self.assertEqual(len(vrm_spec.required_humanoid_bones("1.0")), 15)
        self.assertEqual(len(vrm_spec.required_humanoid_bones("0.0")), 17)
        # VRM 0.x thumb decode must not collide leftThumbProximal with leftThumbIntermediate!
        self.assertEqual(vrm_spec.vrm0_to_vrm1_bone_name("leftThumbProximal"), "leftThumbMetacarpal")
        self.assertEqual(vrm_spec.vrm0_to_vrm1_bone_name("leftThumbIntermediate"), "leftThumbProximal")
        # Exact UniVRM MToon 1.0 -> 0.x conversion check.
        sh0, to0, gi0 = vrm_spec.mtoon1_to_vrm0_params(-0.10, 0.85, 0.90)
        self.assertAlmostEqual(sh0, -0.05, places=5)
        self.assertAlmostEqual(to0, 0.75 / 1.05, places=5)
        self.assertAlmostEqual(gi0, 0.10, places=5)

    def test_vrm1_schema_no_empty_arrays_and_disabled_mtoon_preserves_pbr(self):
        raw_glb, payload = _build_synthetic_glb()
        payload["first_person_meshes"] = {}
        payload["materials"]["BodyToon"] = {"enabled": False, "unlit": False, "alphaMode": "BLEND"}
        doc, bin_data = vrm_glb.parse_glb(raw_glb)
        doc["materials"][0]["alphaMode"] = "MASK"
        doc["materials"][0]["alphaCutoff"] = 0.4
        doc, bin_data, tail_map = vrm_glb.normalize_vrm_glb(doc, bin_data, yaw_radians=0.0, leaf_bone_tails=payload["leaf_bone_tails"])
        doc, bin_data = vrm_builder.apply_vrm1_extensions(doc, bin_data, payload, tail_map=tail_map)
        vrm1 = doc["extensions"]["VRMC_vrm"]
        self.assertNotIn("firstPerson", vrm1)
        self.assertNotIn("morphTargetBinds", vrm1["expressions"]["preset"]["neutral"])
        # Disabled MToon must NOT overwrite glTF PBR alphaMode/alphaCutoff.
        self.assertEqual(doc["materials"][0]["alphaMode"], "MASK")
        self.assertAlmostEqual(doc["materials"][0]["alphaCutoff"], 0.4, places=5)
        self.assertNotIn("VRMC_materials_mtoon", doc["materials"][0].get("extensions", {}))

    def test_strict_glb_parser_and_vrma_verifier_reject_corrupt_files(self):
        raw_glb, _ = _build_synthetic_glb()
        with self.assertRaises(ValueError):
            vrm_glb.parse_glb(raw_glb + b"\x00\x00\x00\x00")  # Trailing bytes after total_len!
        # VRMA verifier must reject empty animations and illegal scale tracks as errors.
        doc, bin_data = vrm_glb.parse_glb(raw_glb)
        doc["animations"] = []
        doc = vrm_builder.apply_vrma_extension(doc, {"hips": "hips"})
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "empty.vrma")
            Path(p).write_bytes(vrm_glb.build_glb(doc, bin_data))
            rb = vrm_verify.verify_vrma_file(p)
            self.assertFalse(rb["verified"])
            self.assertIn("vrma_no_animations", {i["code"] for i in rb["issues"]})

    def test_mmd_center_bone_ancestor_and_upper_arm_capsule_tail(self):
        bones = ["全ての親", "センター", "下半身", "上半身", "首", "頭",
                 "左腕", "左ひじ", "左手首", "右腕", "右ひじ", "右手首",
                 "左足", "左ひざ", "左足首", "右足", "右ひざ", "右足首"]
        parents = {
            "全ての親": None, "センター": "全ての親", "下半身": "センター", "上半身": "センター",
            "首": "上半身", "頭": "首",
            "左腕": "上半身", "左ひじ": "左腕", "左手首": "左ひじ",
            "右腕": "上半身", "右ひじ": "右腕", "右手首": "右ひじ",
            "左足": "下半身", "左ひざ": "左足", "左足首": "左ひざ",
            "右足": "下半身", "右ひざ": "右足", "右足首": "右ひざ",
        }
        mapped = vrm_mapping.auto_map_humanoid_bones(bones, parents)
        self.assertEqual(mapped["hips"], "センター")
        self.assertEqual(mapped["spine"], "上半身")
        self.assertEqual(mapped["leftUpperLeg"], "左足")
        springs, cols = vrm_mapping.auto_detect_spring_bones(bones, parents, mapped)
        left_arm_col = next(c for c in cols if c["bone"] == "左腕")
        self.assertGreater(left_arm_col["tail"][0], 0.1)  # Horizontal +X, NOT -Y!
        self.assertEqual(left_arm_col["tail"][1], 0.0)


if __name__ == "__main__":
    unittest.main()
