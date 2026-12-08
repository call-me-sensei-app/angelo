# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Two Unreal Engine import behaviours the engine preflight says before an export (doc/angelo/engine_preflight.rst),
found by importing Angelo's exports of 46 public FBX files in UE 5.8.2 (doc/angelo/engine_export.rst, "Engine proof"):

* a mesh with shape keys and no armature arrives as a static mesh, which has no morph targets (4 of 4 lost them);
* several clips that animate objects without an armature arrive as one animation (2 of 2 files).

Both are said for Unreal's FBX only; a mesh an armature deforms, one clip, or a clip on an armature says nothing.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import engine_rules  # noqa: E402


def obj(name, kind="MESH", **fields):
    return dict({"name": name, "type": kind, "data": name + "Data", "parent": None, "hidden": False,
                 "rotation_deg": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0], "constraints": [],
                 "bone_constraints": [], "animated": False, "actions": [], "modifiers": [], "faces": None,
                 "geometry_key": None, "link_safe": True, "apply_scale_safe": True, "empty_display": None,
                 "path_properties": [], "shape_keys": 0, "deformed": False}, **fields)


def facts(objects, actions=(), armatures=()):
    return {"scene": {"unit_scale": 1.0, "unit_system": "METRIC", "frame_start": 1, "frame_end": 250},
            "exported": [o["name"] for o in objects], "objects": list(objects), "armatures": list(armatures),
            "actions": list(actions), "images": [], "influences": []}


def action(name, owners):
    return {"name": name, "users": 1, "fake_user": False, "owners": owners, "cyclic": False}


def codes(scene, target="UNREAL", fmt="FBX", options=None):
    return {f["code"] for f in engine_rules.evaluate(scene, target, fmt, options or {})}


RIG = {"name": "Rig", "roots": ["Root"], "leaves": 0, "at_root": True, "rename_safe": True, "transform_fix_safe": True}


class StaticShapeKeyTests(unittest.TestCase):
    def test_a_mesh_without_an_armature_loses_its_shape_keys_in_unreal(self):
        face = facts([obj("Face", shape_keys=2)])
        found = [f for f in engine_rules.evaluate(face, "UNREAL", "FBX", {}) if f["code"] == "unreal_static_shape_keys"]
        self.assertEqual([(f["subject"], f["severity"]) for f in found], [("Face", "warn")])
        self.assertIn("2", found[0]["message"])
        self.assertNotIn("unreal_static_shape_keys", codes(facts([obj("Face", shape_keys=2, deformed=True),
                                                                   obj("Rig", "ARMATURE")], armatures=[RIG])))
        self.assertNotIn("unreal_static_shape_keys", codes(facts([obj("Box")])))
        for target, fmt in (("UNITY", "FBX"), ("GODOT", "GLB")):
            self.assertNotIn("unreal_static_shape_keys", codes(face, target, fmt), target)


class RigidClipTests(unittest.TestCase):
    def test_several_clips_on_objects_without_an_armature_arrive_as_one(self):
        props = facts([obj("Door", animated=True, actions=["Open"]), obj("Fan", animated=True, actions=["Spin"])],
                      actions=[action("Open", ["Door"]), action("Spin", ["Fan"])])
        found = [f for f in engine_rules.evaluate(props, "UNREAL", "FBX", {}) if f["code"] == "unreal_rigid_clips"]
        self.assertEqual(len(found), 1)
        self.assertIn("Open", found[0]["message"])
        self.assertIn("Spin", found[0]["message"])
        one = facts([obj("Door", animated=True, actions=["Open"])], actions=[action("Open", ["Door"])])
        self.assertNotIn("unreal_rigid_clips", codes(one))
        rigged = facts([obj("Rig", "ARMATURE", animated=True, actions=["Walk", "Run"])], armatures=[RIG],
                       actions=[action("Walk", ["Rig"]), action("Run", ["Rig"])])
        self.assertNotIn("unreal_rigid_clips", codes(rigged))
        on_a_rig = facts([obj("Rig", "ARMATURE"), obj("Door", parent="Rig", animated=True, actions=["Open"]),
                          obj("Fan", parent="Rig", animated=True, actions=["Spin"])], armatures=[RIG],
                         actions=[action("Open", ["Door"]), action("Spin", ["Fan"])])
        self.assertNotIn("unreal_rigid_clips", codes(on_a_rig))   # Under an armature: its own bones' animation.
        one_take = {"bake_anim_use_all_actions": False, "bake_anim_use_nla_strips": False}
        self.assertNotIn("unreal_rigid_clips", codes(props, options=one_take))   # One take is written anyway.
        self.assertNotIn("unreal_rigid_clips", codes(props, "UNITY", "FBX"))


class RuleTableTests(unittest.TestCase):
    def test_each_rule_names_its_source(self):
        for code in ("unreal_static_shape_keys", "unreal_rigid_clips"):
            self.assertIn(code, engine_rules.RULES)
            self.assertIn("5.8", engine_rules.SOURCES[engine_rules.RULES[code][3]])


if __name__ == "__main__":
    unittest.main()
