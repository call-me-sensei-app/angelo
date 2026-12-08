# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's wrapped kinds are program operations, validated exactly (doc/angelo/wrapped_ops.rst, "The runner").

* ``wrapped_op_params``: the closed JSON Schema subset a declaration may use. Registration refuses any other keyword,
  an open object, a handle on a non-string; a call is validated with defaults filled, enums, bounds, lengths, maps,
  ``dependentRequired`` and handles in the program's form; a model reads standard JSON Schema with no ``handle`` key
  and without the ``target_property``.
* ``wrapped_ops``: ``target_property`` names a string parameter without a default, only with a target type;
  ``keeps_geometry`` is True only for an operation that writes geometry families (the runner proves it);
  ``AGENT_KINDS`` lists only registered kinds; ``model_schema`` is what a model reads.
* ``wrapped_op_kinds`` and the program's tables: every enabled kind is an ``angelo_scene_program`` operation
  (``action_schemas``, validation, lookup, references, write set, commit families), named in no core list (so only
  its name is always sent), never counted as keeping a derived check, and refused while scene-level.
* A program with ``body_pose`` needs its armature in the write set, as every edit does (``tool_specs``).

Expected to fail on 01b62ca3e1b: no wrapped kind is a program operation there (the modules do not exist).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import (action_catalog, action_schemas, derived_checks, plan_kinds, read_only,  # noqa: E402
                          wrapped_op_kinds, wrapped_op_modules, wrapped_op_params as params, wrapped_ops)

POSE = {"kind": "body_pose", "target": "obj:rig:1",
        "parameters": {"targets": ["RIGHT_HAND"], "right_hand": [0.3, -0.2, 1.1]}}


class SchemaSubsetTests(unittest.TestCase):
    def refused(self, schema, words):
        with self.assertRaises(ValueError) as caught:
            params.check_schema(schema)
        self.assertIn(words, str(caught.exception))

    def test_every_declared_schema_is_in_the_subset(self):
        for kind, item in wrapped_ops.registry().items():
            with self.subTest(kind=kind):
                params.check_schema(read_only.thawed(item["parameters"]))   # Registered copies are frozen.

    def test_keywords_the_runner_does_not_enforce_are_refused(self):
        for keyword in ("oneOf", "anyOf", "format", "$ref", "patternProperties", "multipleOf"):
            with self.subTest(keyword=keyword):
                self.refused({"type": "object", "additionalProperties": False,
                              "properties": {"x": {"type": "string", keyword: 1}}}, keyword)

    def test_open_objects_and_misplaced_keywords_are_refused(self):
        self.refused({"type": "object", "properties": {}}, "additionalProperties false")
        self.refused({"type": "object", "additionalProperties": False,
                      "properties": {"x": {"type": "object", "properties": {"y": {"type": "number"}}}}},
                     "parameters.x")
        self.refused({"type": "number", "minLength": 1}, "minLength")
        self.refused({"type": "string", "items": {"type": "number"}}, "items")
        self.refused({"type": "array"}, "states its items")
        self.refused({"type": "number", "handle": {"object_type": None, "role": "read"}}, "handle")
        self.refused({"type": "string", "handle": {"object_type": None, "role": "owner"}}, "handle")
        self.refused({"enum": ["A", 1]}, "share one type")
        self.refused({"type": "integer", "minimum": 0, "default": -1}, "default")

    def test_a_map_takes_names_to_one_schema(self):
        schema = {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0}}
        params.check_schema(schema)
        self.assertEqual(params.validate(schema, {"a": 1, "b": 2}), {"a": 1, "b": 2})
        for bad in ({"a": -1}, {"": 1}, {"x" * 65: 1}, {"a\n": 1}):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                params.validate(schema, bad)


class ValidationTests(unittest.TestCase):
    SCHEMA = {"type": "object", "additionalProperties": False, "required": ["mode"],
              "dependentRequired": {"reference": ["setting"]},
              "properties": {"mode": {"enum": ["A", "B"]}, "count": {"type": "integer", "minimum": 1, "maximum": 4,
                                                                    "default": 2},
                             "scale": {"type": "number", "exclusiveMinimum": 0},
                             "name": {"type": "string", "maxLength": 8},
                             "reference": {"type": "number"}, "setting": {"type": "number"},
                             "camera": {"type": "string", "minLength": 0, "default": "",
                                        "handle": {"object_type": "CAMERA", "role": "read"}},
                             "objects": {"type": "array", "minItems": 1, "maxItems": 3, "uniqueItems": True,
                                         "items": {"type": "string", "handle": {"object_type": None,
                                                                                "role": "write"}}}}}

    def test_defaults_are_filled_and_values_kept(self):
        result = params.validate(self.SCHEMA, {"mode": "A", "scale": 0.5})
        self.assertEqual(result, {"mode": "A", "count": 2, "scale": 0.5, "camera": ""})

    def test_each_rule_is_enforced(self):
        for value in ({}, {"mode": "C"}, {"mode": "A", "count": 0}, {"mode": "A", "count": 1.5},
                      {"mode": "A", "scale": 0}, {"mode": "A", "scale": float("nan")}, {"mode": "A", "name": "x" * 9},
                      {"mode": "A", "reference": 1}, {"mode": "A", "extra": 1}, {"mode": "A", "count": True},
                      {"mode": "A", "camera": "no spaces allowed"}, {"mode": "A", "objects": ["obj:a", "obj:a"]},
                      {"mode": "A", "objects": []}, {"mode": "A", "name": "a\x00"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                params.validate(self.SCHEMA, value)

    def test_handles_are_found_and_replaced_by_staged_names(self):
        value = params.validate(self.SCHEMA, {"mode": "A", "camera": "obj:cam:1", "objects": ["$made", "obj:b:2"]})
        self.assertEqual(params.handles(self.SCHEMA, value), [
            ("parameters.camera", "obj:cam:1", "CAMERA", "read"),
            ("parameters.objects[0]", "$made", None, "write"), ("parameters.objects[1]", "obj:b:2", None, "write")])
        names = {"obj:cam:1": "__angelo_copy_cam", "$made": "Made", "obj:b:2": "__angelo_copy_b"}
        self.assertEqual(params.replaced(self.SCHEMA, value, names)["objects"], ["Made", "__angelo_copy_b"])
        self.assertEqual(params.handles(self.SCHEMA, params.validate(self.SCHEMA, {"mode": "B"})), [])

    def test_a_model_reads_standard_schema_without_the_target_property(self):
        declaration = {"parameters": self.SCHEMA, "target_property": "name"}
        schema = params.agent_schema(declaration)
        def keys(value):
            if isinstance(value, dict):
                yield from value
                for item in value.values():
                    yield from keys(item)
            elif isinstance(value, list):
                for item in value:
                    yield from keys(item)
        self.assertNotIn("handle", set(keys(schema)))   # No non-standard keyword reaches a model.
        self.assertNotIn("name", schema["properties"])
        self.assertIn("handle", schema["properties"]["camera"]["description"])
        self.assertIn("read_set", schema["properties"]["camera"]["description"])
        self.assertIn("write_set", schema["properties"]["objects"]["items"]["description"])
        self.assertEqual(self.SCHEMA["properties"]["camera"]["handle"]["role"], "read")   # The declaration kept.


class RegistryFieldTests(unittest.TestCase):
    def declaration(self, **changes):
        from test_native_wrapped_ops import declaration
        return dict(declaration(), **changes)

    def test_target_property_names_a_plain_required_string(self):
        from test_native_wrapped_ops import declaration
        base = declaration()
        base["parameters"] = dict(base["parameters"], properties=dict(
            base["parameters"]["properties"], rig={"type": "string", "minLength": 1}))
        base["map"] = dict(base["map"], rig="rig")
        wrapped_ops.check(dict(base, target="ARMATURE", target_property="rig"), {"QA"}, set())
        for changes in ({"target_property": "count"}, {"target_property": "missing"},
                        {"target": None, "target_property": "rig"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                wrapped_ops.check(dict(dict(base, target="ARMATURE"), **changes), {"QA"}, set())

    def test_keeps_geometry_is_true_for_a_geometry_write_only(self):
        from test_native_wrapped_ops import declaration
        wrapped_ops.check(declaration(mutates={"mesh"}, keeps_geometry=True), {"QA"}, set())
        for changes in ({"mutates": {"modifiers"}, "keeps_geometry": True}, {"mutates": {"mesh"}, "keeps_geometry": 1},
                        {"mutates": {"mesh"}, "keeps_geometry": False}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                wrapped_ops.check(declaration(**changes), {"QA"}, set())

    def test_price_is_a_function(self):
        from test_native_wrapped_ops import declaration
        wrapped_ops.check(declaration(price=lambda view: 0.0), {"QA"}, set())
        for price in (1.0, "rig_drive.seconds", None):
            with self.subTest(price=price), self.assertRaises(ValueError):
                wrapped_ops.check(declaration(price=price), {"QA"}, set())

    def test_agent_kinds_are_registered_kinds(self):
        self.assertEqual(wrapped_ops.agent_kinds(), wrapped_op_modules.AGENT_KINDS)
        with patch.object(wrapped_ops, "AGENT_KINDS", ("no_such_kind",)), self.assertRaises(ValueError):
            wrapped_ops.agent_kinds()

    def test_scene_level_kinds_are_not_enabled_yet(self):
        with self.assertRaises(ValueError) as caught:
            wrapped_op_kinds._enabled("camera_look", read_only.thawed(wrapped_ops.registry()["camera_look"]))
        self.assertIn("scene-level", str(caught.exception))


class ProgramKindTests(unittest.TestCase):
    def test_every_agent_kind_is_a_program_operation(self):
        self.assertTrue(wrapped_op_modules.AGENT_KINDS)
        for kind in wrapped_op_modules.AGENT_KINDS:
            with self.subTest(kind=kind):
                self.assertIn(kind, action_schemas.WRAPPED_KINDS)
                self.assertIn(kind, action_schemas.VALIDATED_OPERATIONS)
                self.assertNotIn(kind, action_schemas.NATIVE_KINDS)
                json.dumps(action_catalog.catalog(kind))   # The lookup is plain JSON.
                self.assertEqual(action_catalog.catalog(kind)["parameters"], wrapped_ops.model_schema(kind))

    def test_only_the_name_is_always_sent(self):
        core = (set(plan_kinds.PLAN_CORE_ACTIONS) | set(plan_kinds.CLAUDE_CORE_ACTIONS)
                | set(plan_kinds.CODEX_REFERENCE_ACTIONS))
        for kind in action_schemas.WRAPPED_KINDS:
            with self.subTest(kind=kind):
                self.assertNotIn(kind, core)
                self.assertIn(kind, plan_kinds.DEFERRED_ACTIONS)
                self.assertIn(kind, plan_kinds.CLAUDE_DEFERRED_ACTIONS)

    def test_a_pose_validates_and_names_what_it_writes(self):
        canonical = action_catalog.validate_operation(POSE)
        self.assertEqual(canonical["parameters"]["pin_feet"], True)
        self.assertNotIn("armature", canonical["parameters"])
        self.assertEqual(action_catalog.affected_references(POSE), ("obj:rig:1",))
        self.assertEqual(action_catalog.written_references(POSE), ("obj:rig:1",))
        self.assertEqual(action_catalog.resource_dependencies(POSE)["mutates"], ["object", "pose"])
        self.assertEqual(action_schemas._mutations["body_pose"], ("object", "pose"))

    def test_bad_calls_are_refused_with_the_path(self):
        for operation, words in (
                (dict(POSE, parameters={"targets": []}), "targets"),
                (dict(POSE, parameters=dict(POSE["parameters"], armature="Rig")), "armature"),
                (dict(POSE, target=None), "needs a target"),
                (dict(POSE, target="not a handle"), "handle"),
                (dict(POSE, extra=1), "extra")):
            with self.subTest(words=words), self.assertRaises(ValueError) as caught:
                action_catalog.validate_operation(operation)
            self.assertIn(words, str(caught.exception))

    def test_a_wrapped_kind_keeps_no_derived_check(self):
        for kind in action_schemas.WRAPPED_KINDS:
            for name in dir(derived_checks):
                table = getattr(derived_checks, name)
                if name.endswith("_KEEPS") and isinstance(table, frozenset):
                    with self.subTest(kind=kind, table=name):
                        self.assertNotIn(kind, table)

    def test_a_pose_program_needs_the_write_set(self):
        from angelo_agent.tool_specs import validate_call
        arguments = {"mode": "APPLY", "operations": [POSE], "read_set": [{"handle": "obj:rig:1", "revision": "r1"}],
                     "write_set": []}
        with self.assertRaises(ValueError) as caught:
            validate_call("angelo_scene_program", arguments)
        self.assertIn("write set", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
