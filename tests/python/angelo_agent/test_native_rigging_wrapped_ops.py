# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The rigging operators' typed wrapped operations (``rigging_wrapped_ops.WRAPPED_OPS``): they register under Part E,
and each matches the operator it wraps, read from that operator's own source (no Blender).

* every parameter is one of the operator's properties, and every enum parameter offers exactly the operator's items,
  with the operator's default;
* the clip export is not wrapped (it writes files; the pattern has no output parameter yet);
* the checks report a fact the snapshot lacks as ``unknown``, never a pass, and fail a source the operation changed.
Expected to fail before rigging_wrapped_ops exists.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ADDON.parent))
from angelo_agent import rigging_wrapped_ops, wrapped_op_modules, wrapped_ops  # noqa: E402


def operator_properties():
    """{bl_idname: {property: {"items": [...] or None, "default": value or None}}} from rigging_ops.py and
    ik_controls.py, by reading their class bodies."""
    out = {}
    for name in ("rigging_ops.py", "ik_controls.py"):
        tree = ast.parse((ADDON / name).read_text(encoding="utf-8"))
        helpers = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            idname, props = None, {}
            for item in node.body:
                if isinstance(item, ast.Assign) and any(getattr(t, "id", "") == "bl_idname" for t in item.targets):
                    idname = ast.literal_eval(item.value)
                if isinstance(item, ast.AnnAssign) and isinstance(item.annotation, ast.Call):
                    call = item.annotation
                    func = getattr(call.func, "id", "")
                    keywords = {k.arg: k.value for k in call.keywords}
                    items = None
                    if "items" in keywords:
                        try:
                            items = [entry[0] for entry in ast.literal_eval(keywords["items"])]
                        except ValueError:
                            items = "dynamic"
                    default = None
                    if "default" in keywords:
                        try:
                            default = ast.literal_eval(keywords["default"])
                        except ValueError:
                            default = "dynamic"
                    props[item.target.id] = {"kind": func if func not in helpers else "FloatVectorProperty",
                                             "items": items, "default": default}
            if idname:
                out[idname] = props
    return out


class Declarations(unittest.TestCase):
    def test_they_register_and_the_module_is_listed(self):
        operations = wrapped_ops.register(rigging_wrapped_ops.WRAPPED_OPS)
        self.assertEqual(sorted(operations), sorted(d["kind"] for d in rigging_wrapped_ops.WRAPPED_OPS))
        self.assertIn("rigging_wrapped_ops", wrapped_op_modules.MODULES)

    def test_each_matches_the_operator_it_wraps(self):
        props = operator_properties()
        for declaration in rigging_wrapped_ops.WRAPPED_OPS:
            with self.subTest(declaration["kind"]):
                operator = props[declaration["operator"]]
                for parameter, spec in declaration["parameters"]["properties"].items():
                    prop = operator[declaration["map"][parameter]]
                    if "enum" in spec and spec.get("type") != "array":
                        items = prop["items"]
                        if items == "dynamic":   # Built from data: the engines' profiles.
                            from angelo_agent import skeleton_profiles
                            items = list(skeleton_profiles.PROFILES)
                        self.assertEqual(spec["enum"], items, parameter)
                        self.assertEqual(spec.get("default"), prop["default"], parameter)
                    elif spec.get("type") == "array" and "enum" in spec.get("items", {}):   # An ENUM_FLAG set.
                        self.assertEqual(spec["items"]["enum"], prop["items"], parameter)
                    elif spec.get("type") == "boolean":
                        self.assertEqual(prop["kind"], "BoolProperty", parameter)
                        self.assertEqual(spec.get("default"), prop["default"], parameter)

    def test_a_wrapped_retarget_that_would_add_ik_controls_is_refused_before_it_bakes(self):
        """Mac 2 audit PB-02: planting feet or IK limbs on a target without Angelo's IK controls made retarget add
        them (Edit Mode) inside the program stage. The measure refuses it first, with the way out; with IK controls
        on the target, or neither option, it measures as before."""
        from types import SimpleNamespace
        from unittest import mock
        target = SimpleNamespace(name="Rig", type="ARMATURE", animation_data=None, data=SimpleNamespace(bones=[]),
                                 pose=SimpleNamespace(bones=[]))
        objects = {"target": target, "handles": {}, "parameters": {}}
        with mock.patch.object(rigging_wrapped_ops, "_only_its_armatures"), \
                mock.patch.object(rigging_wrapped_ops, "_bones", return_value=1), \
                mock.patch.object(rigging_wrapped_ops, "_frames", return_value=10), \
                mock.patch.object(rigging_wrapped_ops, "_constraints", return_value=0):
            for lacks in (True, False):   # A rig that can take IK (both helpers stubbed: plain Python, no bpy).
                with self.subTest(lacks=lacks), \
                        mock.patch.object(rigging_wrapped_ops, "_lacks_ik", return_value=lacks), \
                        mock.patch.object(rigging_wrapped_ops, "_can_take_ik", return_value=True):
                    planting = dict(objects, parameters={"plant_feet": True})
                    run = lambda: rigging_wrapped_ops.bake_measure(planting)  # noqa: E731
                    if lacks:   # The way out that delivers it (Codex r8 MUST): the operator, or + menu > Rig.
                        with self.assertRaisesRegex(ValueError, r"angelo\.add_ik_controls.*Rig > IK controls"):
                            run()
                    else:
                        self.assertIn("frames", run())
        # One rule with retarget's (Codex r8 SHOULD): an arm-only IK rig planting feet still needs foot controls.
        roles = {"LeftFoot": "foot.L", "RightFoot": "foot.R", "LeftHand": "hand.L"}
        arms, feet = [{"end": "hand.L"}], [{"end": "hand.L"}, {"end": "foot.L"}]
        for parameters, limbs, wanted in (({"plant_feet": True}, [], True), ({"plant_feet": True}, arms, True),
                                          ({"plant_feet": True}, feet, False), ({"limbs": "IK"}, [], True),
                                          ({"limbs": "IK"}, arms, False), ({}, [], False)):
            self.assertEqual(rigging_wrapped_ops.needs_ik(parameters, limbs, roles), wanted, (parameters, limbs))
        self.assertFalse(rigging_wrapped_ops.needs_ik({"plant_feet": True}, [], None))   # Not a humanoid: retarget's.
        self.assertFalse(rigging_wrapped_ops.needs_ik({"plant_feet": True}, arms, {"LeftHand": "hand.L"}))   # No feet.
        # A rig that cannot take IK controls (its own constraints drive its legs: Rigify) is told what works instead.
        def refusing(target):
            return False
        refusing.reason = "its own constraints drive thigh.L"
        with mock.patch.object(rigging_wrapped_ops, "_only_its_armatures"), \
                mock.patch.object(rigging_wrapped_ops, "_lacks_ik", return_value=True), \
                mock.patch.object(rigging_wrapped_ops, "_can_take_ik", refusing):
            with self.assertRaisesRegex(ValueError, r"cannot take \(its own constraints drive thigh\.L\).*plant_feet"):
                rigging_wrapped_ops.bake_measure(dict(objects, parameters={"plant_feet": True}))

    def test_the_clip_export_is_not_wrapped(self):
        self.assertNotIn("angelo.export_action_clips", [d["operator"] for d in rigging_wrapped_ops.WRAPPED_OPS])

    def test_checks_never_pass_what_they_cannot_see_and_fail_a_changed_source(self):
        for declaration in rigging_wrapped_ops.WRAPPED_OPS:
            with self.subTest(declaration["kind"]):
                parameters = {"source": "Src", "target": "Tgt", "armature": "Tgt"}
                for check in declaration["checks"](parameters, {}, {}):
                    self.assertEqual(check["status"], "unknown", check)
        before = {"objects": {"Src": {"type": "ARMATURE", "digest": "a"}, "Tgt": {"type": "ARMATURE", "digest": "b"}},
                  "actions": {}, "collections": []}
        after = {"objects": {"Src": {"type": "ARMATURE", "digest": "CHANGED"}, "Tgt": {"type": "ARMATURE",
                                                                                     "digest": "c"}},
                 "actions": {"Walk.retarget": {"digest": "d"}}, "collections": []}
        results = {c["check"]: c["status"] for c in rigging_wrapped_ops.retarget_checks(
            {"source": "Src", "target": "Tgt"}, before, after)}
        self.assertEqual(results, {"source_unchanged": "fail", "one_new_action": "pass", "no_objects_added": "pass"})


class Propose(unittest.TestCase):
    """The agent's auto-rig is a proposal: it never rigs, and its checks fail one that added a rig."""

    def test_the_proposal_is_declared_and_never_builds(self):
        kinds = {d["kind"]: d for d in rigging_wrapped_ops.WRAPPED_OPS}
        self.assertEqual(kinds["auto_rig_propose"]["operator"], "angelo.auto_rig_propose")
        self.assertNotIn("angelo.auto_rig", [d["operator"] for d in rigging_wrapped_ops.WRAPPED_OPS])
        self.assertNotIn("angelo.auto_rig_markers", [d["operator"] for d in rigging_wrapped_ops.WRAPPED_OPS])
        self.assertEqual(kinds["auto_rig_propose"]["creates"], None)

    def test_its_checks_fail_a_rig_and_pass_a_proposal(self):
        checks = rigging_wrapped_ops.auto_rig_propose_checks
        before = {"objects": {"Body": {"type": "MESH", "digest": "a"}}, "armatures": {}}
        proposed = {"objects": {"Body": {"type": "MESH", "digest": "a"}}, "armatures": {}}
        rigged = {"objects": {"Body": {"type": "MESH", "digest": "a"}, "Rig": {"type": "ARMATURE", "digest": "r"}},
                  "armatures": {"Rig": {"bones": 160, "constraints": 300}}}
        self.assertEqual({c["status"] for c in checks({"mesh": "Body"}, before, proposed)}, {"pass"})
        self.assertEqual({c["check"]: c["status"] for c in checks({"mesh": "Body"}, before, rigged)},
                         {"nothing_rigged": "fail", "no_armature_changed": "fail", "mesh_unchanged": "pass",
                          "only_the_mesh": "pass"})

    def test_its_checks_fail_a_changed_mesh_or_another_object(self):
        """The proposal writes the mesh object's markers, never its data or another object (the break-it of
        cbf0cb68986, S1)."""
        checks = rigging_wrapped_ops.auto_rig_propose_checks
        before = {"objects": {"Body": {"type": "MESH", "digest": "a"}, "Lamp": {"type": "LIGHT", "digest": "l"}},
                  "armatures": {}}
        edited = {"objects": {"Body": {"type": "MESH", "digest": "EDITED"}, "Lamp": {"type": "LIGHT", "digest": "l"}},
                  "armatures": {}}
        moved = {"objects": {"Body": {"type": "MESH", "digest": "a"}, "Lamp": {"type": "LIGHT", "digest": "l",
                                                                              "parent": "Body"}}, "armatures": {}}
        self.assertEqual({c["check"]: c["status"] for c in checks({"mesh": "Body"}, before, edited)}["mesh_unchanged"],
                         "fail")
        self.assertEqual({c["check"]: c["status"] for c in checks({"mesh": "Body"}, before, moved)}["only_the_mesh"],
                         "fail")


if __name__ == "__main__":
    unittest.main()
