# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The engine export's contracts without Blender (doc/angelo/engine_export.rst): the tool's arguments and its place
in the families, MCP levels, approval card and titles; the presets per engine; the read-back comparison's decisions
(clips matched by owner and name, a clip re-based in time is no finding, animation lost only when something moved,
smoothing, shape keys, a light's scale); and the person's report card, laid out with a fake view."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import json
import math
import sys
import unittest
from collections import defaultdict
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import engine_rules  # noqa: E402
from angelo_agent.engine_check_spec import EXPORT, ENGINE_NAMES, ENGINE_TOOLS, validate_engine  # noqa: E402


def _codes_emitted(path):
    """Every finding code a module emits: the first argument of its ``_finding`` calls."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "_finding":
            if node.args and isinstance(node.args[0], ast.Constant):
                out.add(node.args[0].value)
    return out


class ToolTests(unittest.TestCase):
    def test_procedural_is_an_export_only_and_paths_are_confined(self):
        from angelo_agent.engine_check_spec import CHECK
        from angelo_agent.motion_package import contents
        for target, script in (("GODOT", "angelo_motion.gd"), ("UNITY", "AngeloMotion.cs"),
                               ("UNREAL", "AngeloMotion/AngeloMotion.uplugin")):
            args = {"target": target, "format": "PROCEDURAL"}
            request = validate_engine(EXPORT, args)
            self.assertEqual(request["output"], "engine/" + target.lower() + "-motion.zip")
            with self.assertRaises(ValueError):
                validate_engine(CHECK, args)
            with self.assertRaises(ValueError):
                validate_engine(EXPORT, dict(args, output="../take.zip"))
            unsafe = "../test\nname"
            files = contents(dict(engine=target, poses=[0, 24], fps=24, bones=[unsafe]))
            self.assertIn(script, files)
            for name in files:
                self.assertFalse(name.startswith("/") or ".." in name)
                if not name.endswith(".json"):
                    self.assertNotIn(unsafe.encode(), files[name])
        with self.assertRaises(ValueError):
            validate_engine(EXPORT, {"target": "WEB", "format": "PROCEDURAL"})

    def test_vrm_and_vrm0_are_export_only_and_paths_are_confined(self):
        from angelo_agent.engine_check_spec import CHECK
        for fmt, default_out in (("VRM", "engine/avatar.vrm"), ("VRM0", "engine/avatar-vrm0.vrm")):
            args = {"target": "UNITY", "format": fmt}
            request = validate_engine(EXPORT, args)
            self.assertEqual(request["format"], fmt)
            self.assertEqual(request["output"], default_out)
            self.assertEqual(validate_engine(EXPORT, dict(args, output="out/miku"))["output"], "out/miku.vrm")
            with self.assertRaises(ValueError):
                validate_engine(CHECK, args)
            with self.assertRaises(ValueError):
                validate_engine(EXPORT, dict(args, output="../avatar.vrm"))
        with self.assertRaises(ValueError):
            validate_engine(EXPORT, {"target": "WEB", "format": "VRM"})

    def test_arguments_default_and_refuse(self):
        self.assertIn(EXPORT, ENGINE_NAMES)
        spec = next(tool for tool in ENGINE_TOOLS if tool["name"] == EXPORT)
        self.assertEqual(set(spec["inputSchema"]["properties"]["target"]["enum"]), {"UNITY", "UNREAL", "GODOT", "ROBLOX", "VRCHAT"})
        unity = validate_engine(EXPORT, {"target": "UNITY"})
        self.assertEqual((unity["format"], unity["output"], unity["selection_only"]), ("FBX", "engine/unity.fbx", False))
        self.assertEqual(validate_engine(EXPORT, {"target": "GODOT"})["output"], "engine/godot.glb")
        self.assertEqual(validate_engine(EXPORT, {"target": "UNREAL"})["format"], "FBX")
        self.assertEqual(validate_engine(EXPORT, {"target": "GODOT", "format": "FBX", "output": "out/hero"})["output"],
                         "out/hero.fbx")
        for bad in ({"target": "WEB"}, {"target": "UNITY", "output": "../hero.fbx"}, {"target": "UNITY", "output": "/x"},
                    {"target": "UNITY", "selection_only": "yes"}, {"target": "UNITY", "format": "OBJ"},
                    {"target": "UNITY", "output": "C:/x.fbx"}):
            with self.assertRaises(ValueError, msg=bad):
                validate_engine(EXPORT, bad)

    def test_godot_takes_fbx_and_its_rules_cover_it(self):
        self.assertEqual(engine_rules.TARGET_FORMATS["GODOT"], ("GLB", "FBX"))
        for code in ("loop_name", "collision_empty", "leaf_bones"):
            targets, formats = engine_rules.RULES[code][4], engine_rules.RULES[code][5]
            self.assertIn("GODOT", targets)
            self.assertIn("FBX", formats or ("FBX",))

    def test_the_tool_is_everywhere_a_tool_must_be(self):
        source = {name: (ADDON / name).read_text(encoding="utf-8") for name in (
            "activity_text.py", "chat_titles.py", "windowless_tools.py", "approval_families.py")}
        for name, text in source.items():
            self.assertIn('"angelo_engine_export"', text, name)
        from angelo_agent import plan_kinds
        self.assertIn(EXPORT, plan_kinds.DEFERRED_TOOLS)
        from angelo_agent import approval_families   # The card says a file is written, not "Scene changes".
        self.assertEqual(approval_families.approval_kind(EXPORT), "File export")


class PresetTests(unittest.TestCase):
    def test_every_engine_fbx_preset(self):
        from angelo_agent import engine_export
        for target in ("UNITY", "UNREAL", "GODOT"):
            options = engine_export.preset(target, "FBX")
            self.assertFalse(options["add_leaf_bones"], target)
            self.assertEqual(options["path_mode"], "STRIP", target)
        self.assertTrue(engine_export.preset("UNITY", "FBX")["bake_anim_use_all_actions"])
        self.assertEqual(engine_export.preset("UNREAL", "FBX")["mesh_smooth_type"], "FACE")
        self.assertNotIn("add_leaf_bones", engine_export.preset("GODOT", "GLB"))   # glTF: the engine's own

    def test_rules_follow_the_preset(self):
        image = {"name": "skin.png", "used_by_export": True, "packed": False, "file": "skin.png",
                 "colorspace": "sRGB", "colorspace_kind": "sRGB", "roles": ["color"]}
        scene = {"scene": {"unit_scale": 1.0, "unit_system": "METRIC"}, "exported": [], "objects": [],
                 "armatures": [], "actions": [], "images": [image], "influences": []}
        found = {f["code"] for f in engine_rules.evaluate(scene, "UNITY", "FBX", {})}
        stripped = {f["code"] for f in engine_rules.evaluate(scene, "UNITY", "FBX", {"path_mode": "STRIP"})}
        self.assertIn("absolute_paths", found)
        self.assertNotIn("absolute_paths", stripped)


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        from angelo_agent import engine_reimport_detail
        self.detail = engine_reimport_detail

    def entry(self, clip, low, high, offset=0.0):
        samples = {str(i): {"": self.transform(), "hand": self.transform(position=(i * 0.1 + offset, 0, 0))}
                   for i in range(5)}
        return {"clip": clip, "range": [low, high], "samples": samples}

    @staticmethod
    def transform(position=(0, 0, 0), turn=0.0, scale=(1, 1, 1)):
        return position, (math.cos(turn / 2), 0, 0, math.sin(turn / 2)), scale

    def test_a_rebased_clip_that_plays_the_same_is_no_finding(self):
        bones = {"hand": {"head": [0, 0, 0]}, "hip": {"head": [0, 0, 1]}}
        same = self.detail._pose_findings("Hero", self.entry("Walk", 12, 21), {"Walk": self.entry("Walk", 1, 10)}, bones)
        self.assertEqual(same, [])
        moved = self.detail._pose_findings("Hero", self.entry("Walk", 12, 21),
                                           {"Walk": self.entry("Walk", 1, 10, 0.5)}, bones)
        self.assertEqual([f["code"] for f in moved], ["reimport_pose"])
        cut = self.detail._pose_findings("Hero", self.entry("Walk", 1, 547), {"Walk": self.entry("Walk", 1, 250)}, bones)
        self.assertIn("reimport_clip_length", [f["code"] for f in cut])

    def test_clips_are_sampled_on_the_same_frames_from_their_start(self):
        for low, high, offsets in ((2.0, 11.0, [0, 2, 5, 7, 9]), (1.0, 10.0, [0, 2, 5, 7, 9]),
                                   (1.0, 506.0000305, [0, 126, 253, 379, 505]), (1.0, 506.0, [0, 126, 253, 379, 505])):
            self.assertEqual(self.detail.sample_offsets((low, high)), offsets)
        self.assertEqual(self.detail.sample_offsets((-3.25, 0.5), 1), [0, 1, 2, 2, 3])
        self.assertEqual(self.detail.sample_offsets((5.125, 6.3), 0.25), [0, 0.25, 0.5, 0.75, 1])

    def test_the_take_of_the_played_clip_is_compared(self):
        bones = {"hand": {"head": [0, 0, 0]}, "hip": {"head": [0, 0, 1]}}
        got = {"Run": self.entry("Run", 1, 30, 2.0), "Walk": self.entry("Walk", 1, 10)}
        self.assertEqual(self.detail._pose_findings("Hero", self.entry("Walk", 1, 10), got, bones), [])
        del got["Walk"]
        self.assertEqual([f["code"] for f in self.detail._pose_findings("Hero", self.entry("Walk", 1, 10), got, bones)],
                         ["reimport_animation_lost"])

    def test_lost_animation_only_when_something_moved(self):
        still = {"clip": "Idle", "range": [1, 10], "samples": {str(i): {"": self.transform()} for i in range(5)}}
        self.assertEqual(self.detail._pose_findings("Footsteps", still, None, None), [])
        lost = self.detail._pose_findings("Hero", self.entry("Walk", 1, 10), None, None)
        self.assertEqual([f["code"] for f in lost], ["reimport_animation_lost"])

    def test_in_place_bone_rotation_and_object_scaling_have_pose_evidence(self):
        for part, change in (("hinge", {"turn": 0.8}), ("", {"scale": (1, 0.7, 1)})):
            with self.subTest(part=part):
                samples = {str(i): {part: self.transform(**(change if i == 3 else {}))} for i in range(5)}
                moving = {"clip": "Swing", "range": [4, 20], "samples": samples}
                still = dict(moving, samples={i: {part: self.transform()} for i in samples})
                lost = self.detail._pose_findings("Pivot", moving, {"Static": still}, None)
                different = self.detail._pose_findings("Pivot", moving, {"Swing": still}, None)
                self.assertEqual([finding["code"] for finding in lost], ["reimport_animation_lost"])
                self.assertEqual([finding["code"] for finding in different], ["reimport_pose"])

    def test_texture_reference_is_not_payload_evidence(self):
        texture = {"name": "wood", "file": "wood.png", "used": True, "payload": True, "material": "Finish",
                   "bindings": ["ShaderNodeBsdfPrincipled.Base Color"]}
        source = {"Table": {"materials": ["Finish"], "images": [texture]}}
        pairs = {"Table.001": "Table"}
        arrived = {"Table.001": {"materials": ["Finish.001"],
                                  "images": [dict(texture, material="Finish.001", payload=False)]}}
        findings = self.detail.media_findings(pairs, source, arrived)
        self.assertEqual([item["code"] for item in findings], ["reimport_media_missing"])
        arrived["Table.001"]["images"][0]["payload"] = True
        self.assertEqual(self.detail.media_findings(pairs, source, arrived), [])

    def test_shared_stems_need_bytes_at_each_socket_and_material(self):
        first = {"name": "grain", "file": "grain.png", "used": True, "payload": True,
                 "material": "Front", "bindings": ["Base Color"]}
        for material, binding in (("Front", "Roughness"), ("Back", "Base Color")):
            with self.subTest(material=material, socket=binding):
                second = dict(first, file="grain.jpg", material=material, bindings=[binding])
                materials = list(dict.fromkeys(["Front", material]))
                source = {"Panel": {"materials": materials, "images": [first, second]}}
                have = [dict(image, material=image["material"] + ".001") for image in (first, second)]
                arrived = {"Panel.001": {"materials": [name + ".001" for name in materials], "images": have}}
                have[1]["payload"] = False
                pairs = {"Panel.001": "Panel"}
                findings = self.detail.media_findings(pairs, source, arrived)
                self.assertEqual([item["subject"] for item in findings], ["grain.jpg"])
                have[1]["payload"] = True
                self.assertEqual(self.detail.media_findings(pairs, source, arrived), [])

    def test_inactive_take_needs_a_keyed_slot_on_each_owner(self):
        from angelo_agent.engine_reimport_channels import SlotEvidence, findings

        keys = {("location", 2): (0.0, 1.0)}
        pairs = {"Entry.001": "Entry", "Exit.001": "Exit"}
        slide, deform = SlotEvidence("OB", keys), SlotEvidence("KE", {('key_blocks["Fold"].value', 0): (0.1, 0.6)})
        before = {"Transition": {("Entry", "OBJECT"): slide, ("Exit", "KEY"): deform}}
        intact = {"Transition": {("Entry.001", "OBJECT"): slide, ("Exit.001", "KEY"): deform}}
        self.assertEqual(findings(pairs, before, intact, {}, {}), [])
        wrong_slot = {"Transition": {("Entry.001", "OBJECT"): slide, ("Exit.001", "OBJECT"): slide}}
        rows = findings(pairs, before, wrong_slot, {}, {})
        self.assertEqual([(row["code"], row["subject"]) for row in rows], [("reimport_take_slot", "Exit")])

    def test_an_array_component_is_checked_even_when_its_neighbour_survives(self):
        from angelo_agent.engine_reimport_channels import SlotEvidence, findings

        take = "Lift"
        expected = {("Latch", "OBJECT"): SlotEvidence("OB", {("location", 0): (0.0, 2.0),
                                                             ("location", 2): (0.0, 4.0)})}
        pairs = {"Imported": "Latch"}
        for arrived in ({("location", 0): (0.0, 2.0)},
                        {("location", 0): (0.0, 2.0), ("location", 2): (0.0, 0.0)}):
            with self.subTest(arrived=arrived):
                rows = findings(pairs, {take: expected}, {take: {("Imported", "OBJECT"): SlotEvidence("OB", arrived)}},
                                {}, {})
                self.assertEqual([row["code"] for row in rows], ["reimport_take_channel"])
                self.assertIn("location[2]", rows[0]["message"])

    def test_binding_presence_alone_qualifies_the_report(self):
        from angelo_agent.engine_reimport_channels import SlotEvidence, findings

        pairs = {"Stand.001": "Stand"}
        key = ('key_blocks["Tilt"].value', 0)
        arrived = {"Tilt": {("Stand.001", "KEY"): SlotEvidence("KE", {key: (0.0, 1.0)})}}
        for channels in ({}, {key: None}):
            expected = {"Tilt": {("Stand", "KEY"): SlotEvidence("KE", channels)}}
            rows = findings(pairs, expected, arrived, {}, {})
            self.assertEqual([(row["code"], row["severity"]) for row in rows], [("reimport_take_evidence", "warn")])

    def test_fbx_single_contributor_alias_needs_an_unambiguous_stack(self):
        from angelo_agent.engine_export_takes import match_fbx_aliases

        aliases = {"Carriage|Slide": "Slide", "Mount|Slide": "Slide", "Panel|Turn": "Turn"}
        stacks = dict.fromkeys(("Carriage|Slide", "Panel|Turn"))
        self.assertEqual(match_fbx_aliases(stacks, aliases), {"Carriage|Slide": "Slide", "Panel|Turn": "Turn"})
        stacks.update(dict.fromkeys(("Mount|Slide", "Turn")))
        self.assertEqual(match_fbx_aliases(stacks, aliases), {})

    def test_converted_rotation_needs_all_components_and_pose_samples(self):
        from angelo_agent.engine_reimport_channels import SlotEvidence, findings

        expected = {"Turn": {("Arm", "OBJECT"): SlotEvidence("OB", {("rotation_euler", 1): (0.0, 1.0)})}}
        rotation = {("rotation_quaternion", index): (0.0, 1.0) for index in range(4)}
        arrived = {"Turn": {("Read", "OBJECT"): SlotEvidence("OB", rotation)}}
        samples = {"Turn": {"samples": {"0": {"": self.transform()}}}}
        pairs = {"Read": "Arm"}
        self.assertEqual(findings(pairs, expected, arrived, {"Arm": samples}, {"Read": samples}), [])
        for compared in ({}, {"Read": samples}):
            if compared:
                del rotation["rotation_quaternion", 2]
            rows = findings(pairs, expected, arrived, {"Arm": samples}, compared)
            self.assertEqual([row["code"] for row in rows], ["reimport_take_channel"])

    def test_packed_glb_data_needs_both_file_evidence_and_the_imported_binding(self):
        metal = "ShaderNodeBsdfPrincipled.Metallic"
        rough = "ShaderNodeBsdfPrincipled.Roughness"
        ao = "ShaderNodeGroup.Occlusion"
        material = {"name": "Tile", "pbrMetallicRoughness": {"metallicRoughnessTexture": {"index": 0}},
                    "occlusionTexture": {"index": 1}}
        document = {"materials": [material], "textures": [{"source": 0}, {"source": 0}],
                    "images": [{"bufferView": 0}], "bufferViews": [{"byteLength": 36}]}
        source_images = [{"file": name + ".png", "name": name, "material": "Tile", "bindings": [binding]}
                         for name, binding in (("Alloy", metal), ("Weathering", rough), ("Cavity", ao))]
        source = {"Panel": {"materials": ["Tile"], "images": source_images}}
        packed = {"file": "Packed.png", "name": "Packed", "material": "Tile.001", "payload": True,
                  "bindings": [metal, rough, ao]}
        arrived = {"Panel.001": {"materials": ["Tile.001"], "images": [packed]}}
        pairs = {"Panel.001": "Panel"}
        bindings = self.detail.glb_data_bindings(document)
        self.assertEqual(self.detail.media_findings(pairs, source, arrived, glb_bindings=bindings), [])
        packed["bindings"].remove(rough)
        self.assertEqual([item["subject"] for item in
                          self.detail.media_findings(pairs, source, arrived, glb_bindings=bindings)], ["Weathering.png"])
        packed["bindings"].append(rough)
        del material["occlusionTexture"]
        bindings = self.detail.glb_data_bindings(document)
        self.assertEqual([item["subject"] for item in
                          self.detail.media_findings(pairs, source, arrived, glb_bindings=bindings)], ["Cavity.png"])

    def test_imported_actions_are_grouped_by_file_take_and_bound_to_their_owner(self):
        from angelo_agent import engine_export_takes
        from angelo_agent.engine_export_fbx import Stack, Target

        class Record(SimpleNamespace):
            __hash__ = object.__hash__

        left, right = [Record(name=name, type="EMPTY", id_type="OBJECT", data=None,
                              material_slots=[], parent=None,
                              animation_data=SimpleNamespace(nla_tracks=[])) for name in ("Latch.001", "Handle")]
        slot = Record(target_id_type="OBJECT")
        names = ("Latch.001|Close|Soft.002", "Handle|Close|Soft.001", "Handle|Close|Soft.004")
        a, b, other = [Record(name=name, slots=[slot], session_uid=i, frame_range=(1, 25))
                       for i, name in enumerate(names)]
        both = (Target("OBJECT", ("Latch",)), Target("OBJECT", ("Handle",)))
        takes = {name: Stack(name, name, targets, targets)
                 for name, targets in (("Close|Soft", both), ("Close|Soft.001", both[1:]))}
        bpy = SimpleNamespace(types=SimpleNamespace(ID=SimpleNamespace(
            bl_rna=SimpleNamespace(properties={"name": SimpleNamespace(length_max=64)}))))
        with mock.patch.dict(sys.modules, {"bpy": bpy}), \
                mock.patch.object(engine_export_takes, "python_name", side_effect=lambda name: name), \
                mock.patch.object(engine_export_takes, "_keyed_span", side_effect=lambda action, slot: action.frame_range):
            imported = engine_export_takes.imported_takes([left, right], [b, other, a], "PYTHON", takes,
                                                          {"Latch.001": "Latch", "Handle": "Handle"})
            self.assertEqual(imported.spans, {"Close|Soft": (1, 25), "Close|Soft.001": (1, 25)})
            self.assertIs(imported.bindings["Close|Soft"][left][0], a)
            self.assertIs(imported.bindings["Close|Soft"][right][0], b)
            self.assertIs(imported.bindings["Close|Soft.001"][right][0], other)
            left.animation_data.nla_tracks = [Record(name="Close|Soft", strips=[Record(action=a, action_slot=slot)])]
            left.animation_data.action = other
            imported = engine_export_takes.imported_takes([left, right], [a, other], "GLTF",
                                                          {"Close|Soft": "Close|Soft"}, {})
            self.assertEqual(imported.spans, {"Close|Soft": (1, 25)})
            self.assertEqual(imported.bindings["Close|Soft"], {left: (a, slot)})

    def test_meshes_compare_smoothing_uvs_and_shape_keys(self):
        flat = [(0.0, 0.0, 1.0)] * 100
        mesh = {"counts": [8, 24], "uv_maps": 2, "normals": flat, "keys": {"Smile": 0.02, "Blink": 0.01}}
        turned = [(0.0, 1.0, 0.0)] * 5 + flat[5:]
        got = dict(mesh, normals=turned, uv_maps=1, keys={"Smile": 0.02})
        codes = {f["code"] for f in self.detail._mesh_findings("Face", mesh, got)}
        self.assertEqual(codes, {"reimport_normals", "reimport_uv_maps", "reimport_shape_keys"})
        self.assertEqual(self.detail._mesh_findings("Face", mesh, dict(mesh)), [])
        shrunk = dict(mesh, keys={"Smile": 0.01, "Blink": 0.01})
        self.assertEqual([f["code"] for f in self.detail._mesh_findings("Face", mesh, shrunk)],
                         ["reimport_shape_key_reach"])

    def test_turns_and_scales_but_never_a_lights_scale(self):
        still = {"type": "MESH", "rotation": [1, 0, 0, 0], "scale": [1, 1, 1], "moves": False}
        turned = dict(still, rotation=[0.7071, 0.7071, 0, 0])
        self.assertEqual([f["code"] for f in self.detail._object_findings("Box", still, turned)],
                         ["reimport_rotation"])
        light = dict(still, type="LIGHT", scale=[1.0, 1.07, 1.13])
        self.assertEqual(self.detail._object_findings("Sun", light, dict(light, scale=[1.0, 1.13, 1.07])), [])
        self.assertEqual([f["code"] for f in self.detail._object_findings("Box", still, dict(still, scale=[100] * 3))],
                         ["reimport_scale"])

    def test_bones_rest_place_axes_and_parents(self):
        src = {"root": {"head": [0, 0, 0], "y": [0, 0, 1], "z": [0, 1, 0], "parent": None},
               "spine": {"head": [0, 0, 1], "y": [0, 0, 1], "z": [0, 1, 0], "parent": "root"}}
        self.assertEqual(self.detail._bone_findings("Rig", src, src), [])
        got = {"root": dict(src["root"]), "spine": dict(src["spine"], y=[1, 0, 0], parent=None, head=[0, 0, 1.2])}
        self.assertEqual({f["code"] for f in self.detail._bone_findings("Rig", src, got)},
                         {"reimport_bone_rest", "reimport_bone_axes", "reimport_bone_parent"})


class CardTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_native_notice_cards import VIEW
        from angelo_agent import card_kit, engine_export_card
        self.kit, self.cards, self.view = card_kit, engine_export_card, VIEW

    def report(self, verdict="warnings"):
        finding = lambda code, severity, subject="": {"code": code, "severity": severity, "subject": subject}
        return {"target": "UNREAL", "verdict": verdict, "verified": True,
                "preflight": {"findings": [finding("root_bones", "error", "Rig"), finding("leaf_bones", "info")]},
                "readback": {"findings": [finding("reimport_normals", "warn", "Body"),
                                          finding("reimport_normals", "warn", "Head"), finding("path_in_file", "warn")]}}

    def test_every_finding_code_has_a_title(self):
        emitted = set(engine_rules.RULES)
        for name in ("engine_reimport.py", "engine_reimport_detail.py", "engine_reimport_channels.py",
                     "engine_export.py"):
            emitted |= _codes_emitted(ADDON / name)
        self.assertTrue({"reimport_pose", "reimport_bounds", "path_in_file"} <= emitted)
        self.assertEqual(sorted(emitted - set(self.cards.TITLES)), [])
        self.assertEqual(sorted(emitted - set(self.cards.FIXES)), [])   # Each says what to do, too.

    def test_cleanup_copy_follows_publication_state(self):
        from angelo_agent.engine_export_errors import PUBLISHED_CLEANUP_FAILED, STAGING_CLEANUP_FAILED, failure_result
        for output, left in ((None, ()), ("scene.fbx", ()), (None, ("sibling.fbx",))):
            verified = True if output or left else "skipped"
            report = failure_result("UNITY", "cleanup", output, verified=verified, left=left)
            card = self.cards.from_step(report, None, None)
            expected = PUBLISHED_CLEANUP_FAILED if output or left else STAGING_CLEANUP_FAILED
            self.assertEqual(card._status_text()[0], expected)
            self.assertEqual(report["error"], expected)
            self.assertEqual(report["verified"], False if left else verified)

    def test_unconfirmed_names_and_cleanup_error_reach_the_card_and_copy(self):
        from angelo_agent.engine_export_errors import REASONS, STAGING_CLEANUP_FAILED, failure_result

        names = ("delivery/pont-2.fbx", "livraison/forêt.glb")
        for left in (names[:1], names):
            with self.subTest(left=left):
                report = dict(failure_result("UNITY", "unpublish_unconfirmed", left=left),
                              cleanup_error=STAGING_CLEANUP_FAILED)
                card = self.cards.from_step(report, None)
                plan = card.layout(self.view, 1280, 900, 1.0, self.kit.UiState())
                drawn = " ".join(" ".join(op[1] for op in plan.ops if op[0] == "text").split())
                for displayed in (drawn, card.text()):
                    for message in (*left, REASONS["unpublish_unconfirmed"], STAGING_CLEANUP_FAILED):
                        self.assertIn(message, displayed)
                self.assertNotIn("folder", {action for _rect, action, _value in plan.hits})

    def test_problems_first_each_rule_once_and_notes_folded(self):
        card = self.cards.EngineExportCard(self.report(), "hero.fbx")
        plan = card.layout(self.view, 1280, 900, 1.0, self.kit.UiState())
        notices = [op[3] for op in plan.ops if op[0] == "kit" and op[1] == "notice"]
        self.assertEqual([n["title"] for n in notices], [self.cards.TITLES["root_bones"],
                                                          self.cards.TITLES["path_in_file"],
                                                          self.cards.TITLES["reimport_normals"]])
        self.assertIn("2", notices[2]["body"])
        self.assertIn(self.cards.FIXES["root_bones"], notices[0]["body"])
        host = SimpleNamespace(redraw=lambda: None, close=lambda how: None, after=lambda s, f: None)
        card.act("notes", None, host)
        plan = card.layout(self.view, 1280, 900, 1.0, self.kit.UiState())
        self.assertEqual(len([op for op in plan.ops if op[0] == "kit" and op[1] == "notice"]), 4)
        self.assertIn(self.cards.TITLES["leaf_bones"], card.text())
        clean = self.cards.EngineExportCard(dict(self.report("clean"), preflight={"findings": []},
                                                 readback={"findings": []}), "hero.fbx")
        plan = clean.layout(self.view, 1280, 900, 1.0, self.kit.UiState())
        chips = [op[3]["label"] for op in plan.ops if op[0] == "kit" and op[1] == "chip"]
        self.assertEqual(chips, [self.cards.VERDICT["clean"][1]])
        self.assertIn(self.cards.CHECKED.split(":")[0], json.dumps(plan.ops))   # A clean card says what it compared.
        self.assertNotIn("folder", {action for _rect, action, _value in plan.hits})   # No folder: the agent's.
        shown = self.cards.EngineExportCard(self.report(), "hero.fbx", "/somewhere")
        plan = shown.layout(self.view, 1280, 900, 1.0, self.kit.UiState())
        self.assertIn("folder", {action for _rect, action, _value in plan.hits})

    def test_the_agents_step_reopens_the_same_report(self):   # FX-10: Show Report on the step (step_reports)
        import os
        import tempfile
        from angelo_agent import engine_export
        full = self.report("errors")
        for finding in full["preflight"]["findings"] + full["readback"]["findings"]:
            finding["message"] = "What the rule says about " + (finding["subject"] or "the scene")   # As emitted.
        full["preflight"].update(target="UNREAL", format="FBX")
        full["readback"].update(importer="PYTHON", ms=1.0, clips=[])
        result = dict(engine_export.for_agent(full), output="engine/hero.fbx")
        card = self.cards.from_step(result, None, None)
        self.assertEqual(self.cards.groups(card.report), self.cards.groups(full), "the same groups and counts")
        self.assertEqual((card.file_name, card.folder), ("hero.fbx", None))   # No workspace: no folder.
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, "engine"))
            owner = SimpleNamespace(files=SimpleNamespace(root=root))
            self.assertIsNone(self.cards.from_step(result, None, owner).folder, "a file that is gone")
            open(os.path.join(root, "engine", "hero.fbx"), "w").close()
            self.assertEqual(self.cards.from_step(result, None, owner).folder,
                             os.path.realpath(os.path.join(root, "engine")))
            outside = dict(result, output="../hero.fbx")
            self.assertIsNone(self.cards.from_step(outside, None, owner).folder, "never outside the workspace")
        self.assertIsNone(self.cards.from_step(dict(result, verdict=None), None, None))
        self.assertIsNone(self.cards.from_step(dict(result, target="CRYENGINE"), None, None))
        plan = card.layout(self.view, 1280, 900, 1.0, self.kit.UiState())
        chips = [op[3]["label"] for op in plan.ops if op[0] == "kit" and op[1] == "chip"]
        self.assertEqual(chips, [self.cards.VERDICT["errors"][1]])

    def test_motion_limit_and_affected_takes_in_both_cards_and_copy(self):
        from angelo_agent import engine_export, ui_text
        from angelo_agent.engine_reimport_channels import SlotEvidence, findings

        scale, value = ("scale", 2), ('key_blocks["Fold"].value', 0)
        expected = {"Extend": {("Latch", "OBJECT"): SlotEvidence("OB", {("scale", 0): (0.0, 1.0), scale: (0.0, 1.0)})},
                    "Stow": {("Canopy", "KEY"): SlotEvidence("KE", {value: None})},
                    "Latch": {("Door", "OBJECT"): SlotEvidence("OB", {("location", 1): (0.0, 1.0)})}}
        arrived = {"Extend": {("Latch.001", "OBJECT"): SlotEvidence("OB", {scale: (1.0, 1.0)})},
                   "Stow": {("Canopy.001", "KEY"): SlotEvidence("KE", {value: (0.0, 1.0)})}}
        pairs = {"Latch.001": "Latch", "Canopy.001": "Canopy", "Door.001": "Door"}
        full = self.report()
        full["preflight"] = {"target": "UNREAL", "format": "GLB", "findings": []}
        full["readback"] = {"findings": findings(pairs, expected, arrived, {}, {}), "importer": "GLTF", "ms": 1.0,
                            "clips": [], "motion_sample_offsets": 5}
        result = dict(engine_export.for_agent(full), output="engine/scene.glb")
        self.assertIn("up to 5 offsets per take", result["note"])
        translated = "{channels} on {subject} in take {take}"
        iface = self.cards.iface_

        def localize(template, **fields):
            if template == self.cards.WHERE_TAKE_CHANNELS:
                return translated.format(**fields)
            return iface(template, **fields)

        with mock.patch.object(self.cards, "iface_", side_effect=localize):
            for language, separator in (("en", ", "), ("ja", "、"), ("ar", "، "), ("zh_HANT", "、")):
                with self.subTest(language=language), mock.patch.object(ui_text, "language", return_value=language):
                    for card in (self.cards.EngineExportCard(full, "scene.glb"), self.cards.from_step(result, None)):
                        plan = card.layout(self.view, 1280, 900, 1.0, self.kit.UiState())
                        notices = "\n".join(op[3]["body"] for op in plan.ops if op[:2] == ("kit", "notice"))
                        lines = (f"scale[0]{separator}scale[2] on Latch in take Extend",
                                 'key_blocks["Fold"].value[0] on Canopy in take Stow',
                                 "location[1] on Door in take Latch")
                        for line in lines:
                            self.assertIn(line, notices)
                            self.assertIn(line, card.text())
                        self.assertIn("up to 5 offsets per take", " ".join(card._status_text()))
                        self.assertIn("Motion between those offsets can differ.", card.text())
        clean = dict(full, verdict="clean", readback=dict(full["readback"], findings=[]))
        clean_result = engine_export.for_agent(clean)
        self.assertIn("up to 5 offsets per take", clean_result["note"])
        self.assertIn("up to 5 offsets per take", self.cards.from_step(clean_result, None).text())

    def test_source_animation_findings_reach_the_tool_and_both_report_cards(self):
        from angelo_agent import engine_export
        from angelo_agent.engine_reimport_channels import conflicting_fbx_slot, skipped_gltf_track

        owner = SimpleNamespace(name="Crane")
        take, slot, track = "Crane|Lift", "OBHoist", "Lift and release"
        cases = (("FBX", "PYTHON", conflicting_fbx_slot(take, owner, SimpleNamespace(identifier=slot)),
                  {"take": take, "slot": slot}, "Crane in take Crane|Lift (slot OBHoist)"),
                 ("GLB", "GLTF", skipped_gltf_track(owner.name, track, 3),
                  {"track": track}, "NLA track Lift and release on Crane"))
        for fmt, importer, finding, evidence, line in cases:
            with self.subTest(format=fmt):
                report = self.report()
                report["preflight"] = {"target": report["target"], "format": fmt, "findings": []}
                report["readback"] = {"findings": [finding], "importer": importer, "ms": 1.0, "clips": []}
                result = engine_export.for_agent(report)
                rule, = result["readback"]["rules"]
                self.assertEqual((rule["code"], rule["severity"]), (finding["code"], "warn"))
                self.assertEqual({key: rule["examples"][0][key] for key in evidence}, evidence)
                direct = self.cards.EngineExportCard(report, "crane." + fmt.lower())
                reopened = self.cards.from_step(dict(result, output=direct.file_name), None)
                self.assertEqual(self.cards.groups(direct.report), self.cards.groups(reopened.report))
                for card in (direct, reopened):
                    plan = card.layout(self.view, 1280, 900, 1.0, self.kit.UiState())
                    notices = [op[3]["body"] for op in plan.ops if op[:2] == ("kit", "notice")]
                    self.assertIn(line, "\n".join(notices))
                    self.assertIn(line, card.text())

    def test_a_small_region_still_fits(self):
        card = self.cards.EngineExportCard(self.report(), "hero.fbx")
        plan = card.layout(self.view, 520, 300, 1.0, self.kit.UiState())
        self.assertTrue(plan.ops)


class WindowScenarioTests(unittest.TestCase):
    def test_unity_scenario_requires_the_expected_read_back(self):
        path = Path(__file__).with_name("test_blender_fbx_e2e_gui.py")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        predicate = next(node for node in tree.body if getattr(node, "name", None) == "unity_read_back_verified")
        namespace = {}
        exec(compile(ast.Module(body=[predicate], type_ignores=[]), str(path), "exec"), namespace)
        gate = namespace["unity_read_back_verified"]
        checked = {"importer": "PYTHON", "clips": [],
                   "rules": [{"code": "reimport_media_missing", "severity": "warn", "count": 3}]}
        complete = {"verified": True, "verdict": "warnings", "readback": checked}
        self.assertTrue(gate(complete, 3))
        for result in (dict(complete, verified=False, verdict="unverified"), dict(complete, verified="skipped"),
                       dict(complete, readback=dict(checked, rules=[])),
                       dict(complete, readback=dict(checked, rules=checked["rules"] + [
                           {"code": "reimport_missing", "severity": "warn"}]))):
            with self.subTest(result=result):
                self.assertFalse(gate(result, 3))
        self.assertFalse(gate(complete, 2))


class FixReportingTests(unittest.TestCase):
    def test_failed_row_keeps_the_applied_count_and_failure_status(self):
        from angelo_agent import activity_text
        row = {"tool": "angelo_engine_fix", "status": "failed", "arguments": {"target": "UNITY"},
               "result": {"success": False, "applied": [{"fix": "apply_scale"}],
                          "failed": [{"fix": "fit_scene_range"}]}}
        self.assertEqual(activity_text.step_status(row), "failed")
        self.assertEqual(activity_text.step_title(row), "Applied 1 of 2 fixes for Unity")

    def test_range_refusal_carries_the_measured_part_change(self):
        class ClampedScene:
            name = "Scene"
            frame_end = 15
            frame_start = property(lambda self: self.start, lambda self, value: setattr(self, "start", max(0, value)))
            start = 1

        bpy = ModuleType("bpy")
        bpy.context = SimpleNamespace(scene=ClampedScene())
        with mock.patch.dict(sys.modules, {"bpy": bpy}):
            from angelo_agent import engine_fixes
        facts = {"scene": {"frame_start": 1, "frame_end": 15}, "exported": ["Sled"],
                 "objects": [{"name": "Sled", "play_range": [-8, 25]}]}
        with mock.patch.object(engine_fixes, "bpy", bpy):
            applied, failed, touched = engine_fixes.apply([("fit_scene_range", "Sled")], facts, "UNITY", "FBX", {})
        self.assertEqual(applied, [])
        self.assertTrue(touched)
        self.assertIn("0 to 25", failed[0][2])
        self.assertIn("-8 to 25", failed[0][2])


class _RNAReference(SimpleNamespace):
    __eq__ = object.__eq__
    __ne__ = object.__ne__
    __hash__ = object.__hash__


def _load_fbx_helpers(functions, data):
    path = ADDON.parent / "io_scene_fbx/export_fbx_bin.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    nodes = [node for node in tree.body if getattr(node, "name", None) in functions]
    namespace = {"contextmanager": contextmanager, "ExitStack": ExitStack, "defaultdict": defaultdict,
                 "bpy": SimpleNamespace(data=data)}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


class TakeEvaluationTests(unittest.TestCase):
    def test_slot_users_are_visited_once_and_direct_assignment_wins(self):
        def object_owner(name):
            return _RNAReference(name=name, type="EMPTY", id_type="OBJECT", data=None, animation_data=None)

        named, used, active = (object_owner(name) for name in ("Pusher", "Link", "Cam"))
        static = [object_owner("Support %d" % index) for index in range(16)]
        by_name = _RNAReference(target_id_type="OBJECT", name_display=named.name,
                                users=mock.Mock(return_value=[used, active]))
        later = _RNAReference(target_id_type="OBJECT", name_display=used.name, users=mock.Mock(return_value=[]))
        camera_slot = _RNAReference(target_id_type="CAMERA", name_display=static[0].name,
                                    users=mock.Mock(return_value=[]))
        action = _RNAReference(id_type="ACTION", name="Sweep", slots=[by_name, later, camera_slot], layers=[])
        active.animation_data = SimpleNamespace(action=action, action_slot=later, action_tweak_storage=None)
        objects = [named, used, active, *static]
        data = SimpleNamespace(actions=[action], user_map=lambda: {**dict.fromkeys(objects, ()), action: {active}})
        helpers = _load_fbx_helpers({"action_slot_takes", "_take_data", "_animated_bindings", "_take_claim_scope",
                                     "_single_fit_action_slot", "_find_validate_action_slot"}, data)
        [(taken, claims, contributors, reference)] = helpers["action_slot_takes"](objects)
        self.assertIs(taken, action)
        self.assertIs(reference, action)
        self.assertEqual(dict(claims), {named: by_name, used: by_name, active: later})
        self.assertEqual(contributors, {named, used, active})
        for slot in action.slots:
            slot.users.assert_called_once_with()

    def test_failed_take_restores_the_frame_and_each_animdata_owner(self):
        functions = {"TakeEvaluation", "action_slot_curves", "_nla_strips", "_animation_paths", "_animated_bindings",
                     "_editable_binding", "_save_values", "_set_action_binding", "_restore_tweak_strip"}
        namespace = _load_fbx_helpers(functions, SimpleNamespace(user_map=dict))
        evaluate = namespace["TakeEvaluation"]

        claimed, unrelated = (_RNAReference(data=None, animation_data=SimpleNamespace(
            action=_RNAReference(layers=[]), action_slot=_RNAReference(identifier="OBOriginal"),
            use_nla=True, use_tweak_mode=False,
            action_tweak_storage=None, last_slot_identifier="OBOriginal", nla_tracks=[], drivers=[],
            action_blend_type="ADD", action_influence=0.5,
            is_property_readonly=lambda _prop: False)) for _ in range(2))
        owners = (claimed, unrelated)
        animation_data = [owner.animation_data for owner in owners]
        before = [dict(vars(data)) for data in animation_data]
        frames = []
        scene = _RNAReference(objects=[claimed, unrelated], frame_current=12, frame_subframe=0.625, camera=None,
                              frame_set=lambda frame, subframe: frames.append((frame, subframe)))
        action, slot = _RNAReference(layers=[]), _RNAReference(identifier="OBTake", target_id_type="OBJECT")
        with self.assertRaises(RuntimeError):
            with evaluate(scene).evaluate({claimed: (action, slot)}):
                self.assertIs(claimed.animation_data.action, action)
                self.assertIs(claimed.animation_data.action_slot, slot)
                self.assertFalse(claimed.animation_data.use_nla)
                self.assertFalse(unrelated.animation_data.use_nla)
                self.assertIsNone(unrelated.animation_data.action)
                raise RuntimeError("Interrupted bake")
        for owner, data, saved in zip(owners, animation_data, before):
            self.assertIs(owner.animation_data, data)
            self.assertIs(data.action, saved["action"])
            self.assertIs(data.action_slot, saved["action_slot"])
            self.assertEqual(dict(vars(data)), saved)
        self.assertEqual(frames, [(12, 0.625)])


if __name__ == "__main__":
    unittest.main()
