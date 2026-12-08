# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Temporary objects in one program and "$name" alias declarations: the pure rules, before anything is staged.

A program may join parts it made into another object, delete a cutter it made, and convert an object it made without
keeping it (``program_temporaries``); such an object is used up, so it is never an approved deletion and every later
reference to it is refused. A declaration may spell its alias as its references do ("$lamp"; ``declared_aliases``).
Staging, commit and Undo are covered by test_blender_program_temporaries.py in the compiled app.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent.action_catalog import deleted_references, validate_operation  # noqa: E402
from angelo_agent.program_temporaries import USED_UP, consumed_references, removed_references  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402

OBJ = "scn:" + "a" * 32 + ":7"
REV = "b" * 64


def part(alias, name=None, location=(0, 0, 0)):
    return {"kind": "create_primitive", "target": None,
            "parameters": {"primitive": "CUBE", "name": name or alias.lstrip("$").title(), "alias": alias,
                           "location": list(location)}}


def program(*operations, writes=()):
    return {"mode": "APPLY", "operations": list(operations),
            "write_set": [{"handle": handle, "revision": REV} for handle in writes]}


def validate(*operations, writes=()):
    return validate_call("angelo_scene_program", program(*operations, writes=writes))


class UsedUpTests(unittest.TestCase):
    def test_parts_join_into_a_new_object(self):
        canonical = validate(part("base", "Lamp"), part("pole", location=(0, 0, 1)), part("cap", location=(0, 0, 2)),
                             {"kind": "object_join", "target": "$base", "parameters": {"sources": ["$pole", "$cap"]}})
        join = canonical["operations"][-1]
        self.assertEqual(consumed_references(join), ("$pole", "$cap"))
        self.assertEqual(deleted_references(join), ())  # Never an approved deletion of an existing object.

    def test_a_made_cutter_may_be_deleted_and_an_existing_object_stays_an_approved_deletion(self):
        canonical = validate(part("cutter"), {"kind": "object_delete", "target": "$cutter", "parameters": {}},
                             {"kind": "object_delete", "target": OBJ, "parameters": {}}, writes=[OBJ])
        self.assertEqual([deleted_references(operation) for operation in canonical["operations"][1:]], [(), (OBJ,)])
        self.assertEqual(removed_references(canonical["operations"][1]), ("$cutter",))

    def test_a_made_text_may_be_converted_without_keeping_it(self):
        text = {"kind": "create_object", "target": None,
                "parameters": {"type": "TEXT", "name": "Sign", "alias": "sign", "body": "OPEN", "extrude": 0.05}}
        convert = {"kind": "object_convert", "target": None,
                   "parameters": {"source": "$sign", "alias": "sign_mesh", "keep_original": False}}
        canonical = validate(text, convert)
        self.assertEqual(consumed_references(canonical["operations"][1]), ("$sign",))

    def test_a_later_reference_to_a_used_up_object_is_refused_in_words(self):
        later = {"kind": "transform", "target": "$pole", "parameters": {"location": [1, 0, 0]}}
        with self.assertRaises(ValueError) as caught:
            validate(part("base"), part("pole"),
                     {"kind": "object_join", "target": "$base", "parameters": {"sources": ["$pole"]}}, later)
        self.assertIn(USED_UP.split("%s ")[1][:40], str(caught.exception))
        self.assertIn("$pole", str(caught.exception))

    def test_a_used_up_alias_cannot_be_declared_again(self):
        with self.assertRaises(ValueError) as caught:
            validate(part("cutter"), {"kind": "object_delete", "target": "$cutter", "parameters": {}}, part("cutter"))
        self.assertIn("cannot be redefined", str(caught.exception))


class UsedUpCheckTests(unittest.TestCase):
    """Checks of an object the program used up (break-it 747de59edcd S-1, S-2, N-2)."""

    def checked(self, *operations, checks=()):
        arguments = dict(program(*operations), expected_checks=list(checks))
        return validate_call("angelo_scene_program", arguments)

    def test_a_used_up_object_checked_gone_by_name_or_alias_is_admitted(self):
        cutter = (part("cutter", "QA Cutter"), {"kind": "object_delete", "target": "$cutter", "parameters": {}})
        for target in ("QA Cutter", "$cutter"):
            canonical = self.checked(*cutter, checks=[{"kind": "object_exists", "target": target, "expected": False}])
            self.assertIn({"kind": "object_exists", "target": "$cutter", "expected": False},
                          canonical["expected_checks"], target)
            self.assertFalse([check for check in canonical["expected_checks"] if check["kind"] == "object_name"])

    def test_any_other_check_of_a_used_up_object_is_refused_in_words(self):
        joined = (part("base", "QA Lamp"), part("pole", "QA Pole"),
                  {"kind": "object_join", "target": "$base", "parameters": {"sources": ["$pole"]}})
        for target in ("QA Pole", "$pole"):
            with self.assertRaises(ValueError, msg=target) as caught:
                self.checked(*joined, checks=[{"kind": "object_exists", "target": target, "expected": True}])
            self.assertIn("used up", str(caught.exception))

    def test_a_host_alias_never_reuses_a_used_up_one(self):
        unaliased = {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "name": "Box"}}
        canonical = self.checked(part("created_1", "Scratch"),
                                 {"kind": "object_delete", "target": "$created_1", "parameters": {}}, unaliased,
                                 checks=[{"kind": "object_exists", "target": "Box", "expected": True}])
        self.assertEqual(canonical["operations"][2]["parameters"]["alias"], "created_2")

    def test_removing_a_batch_copy_drops_the_count_of_its_copies(self):
        from angelo_agent.derived_checks import derive_checks
        unit = part("post", "Post")
        rows = {"kind": "batch", "target": None, "parameters": {"sources": ["$post"], "linked": False,
                                                                 "array": [{"step": [1, 0, 0], "count": 4}]}}
        for removal in ({"kind": "object_delete", "target": "$post_3", "parameters": {}},
                        {"kind": "object_join", "target": "$post", "parameters": {"sources": ["$post_2"]}}):
            canonical = validate(unit, rows, removal)
            kinds = [check["kind"] for check in derive_checks(canonical["operations"])]
            self.assertNotIn("copies", kinds, removal["kind"])
        kept = [check["kind"] for check in derive_checks(validate(unit, rows)["operations"])]
        self.assertIn("copies", kept)


class DeclaredAliasTests(unittest.TestCase):
    def test_a_declaration_may_spell_the_alias_as_its_references_do(self):
        for kind, parameters in (("create_primitive", {"primitive": "CUBE", "alias": "$lamp"}),
                                 ("object_duplicate", {"source": OBJ, "alias": "$lamp"})):
            operation = {"kind": kind, "target": None, "parameters": parameters}
            self.assertEqual(validate_operation(operation)["parameters"]["alias"], "lamp", kind)

    def test_a_program_declared_with_dollar_aliases_reads_as_the_bare_one(self):
        dollar = validate(part("$base"), part("$pole"),
                          {"kind": "object_join", "target": "$base", "parameters": {"sources": ["$pole"]}})
        bare = validate(part("base"), part("pole"),
                        {"kind": "object_join", "target": "$base", "parameters": {"sources": ["$pole"]}})
        self.assertEqual(dollar["operations"], bare["operations"])

    def test_only_one_leading_dollar_before_a_letter_is_dropped(self):
        for alias in ("$$lamp", "$1lamp", "la$mp"):
            with self.assertRaises(ValueError, msg=alias):
                validate_operation({"kind": "create_primitive", "target": None,
                                    "parameters": {"primitive": "CUBE", "alias": alias}})



class PublicWordsTests(unittest.TestCase):
    """A refusal leaves a program in public names (stage_words, break-it F2 be5cff256e9 S-1)."""

    def test_known_private_names_read_as_the_model_knows_them(self):
        from angelo_agent.stage_words import public_text
        known = {"__angelo_clone_1a2b3c4d_Camera": "Camera", "__angelo_copy_1a2b3c4d_Camera": "Camera",
                 "__angelo_used_0123456789ab": "$cutter (used up earlier in this program)"}
        text = ("object_delete OBJECT_IN_USE: Camera '__angelo_clone_1a2b3c4d_Camera' (kept by Object "
                "'__angelo_copy_1a2b3c4d_Camera') uses $target; '__angelo_used_0123456789ab'")
        self.assertEqual(public_text(text, known),
                         "object_delete OBJECT_IN_USE: Camera 'Camera' (kept by Object 'Camera') uses $target; "
                         "'$cutter (used up earlier in this program)'")

    def test_a_private_name_no_map_knows_loses_its_private_part(self):
        from angelo_agent.stage_words import public_text
        text = ("'__angelo_copy_9f9f9f9f_Lamp Post', '__angelo_clone_9f9f9f9f_Wood.001', '__angelo_name_abc123', "
                "'__angelo_used_ffee', '__angelo_stage_objects_9f9f', '__angelo_stage_9f9f'")
        shown = public_text(text, {})
        self.assertNotIn("__angelo_", shown)
        self.assertEqual(shown, "'Lamp Post', 'Wood.001', 'a new object', 'an object used up earlier in this program', "
                                "'the scene's collection', 'the scene'")

    def test_every_failed_program_leaves_through_the_rewrite(self):
        """``program_jobs._error`` is the one way out of a failed program: its first statement rewrites the words."""
        import ast
        source = (Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent/program_jobs.py").read_text(
            encoding="utf-8")
        method = next(node for node in ast.walk(ast.parse(source))
                      if isinstance(node, ast.FunctionDef) and node.name == "_error")
        first = method.body[0]
        self.assertTrue(isinstance(first, ast.Assign) and isinstance(first.value, ast.Call)
                        and getattr(first.value.func, "id", None) == "public_error", ast.dump(first)[:200])

    def test_every_string_an_error_and_its_result_carry_is_public(self):
        """Later args, details (nested) and other attributes, then the whole result built from them."""
        from angelo_agent.refusal_codes import RefusalError
        from angelo_agent.stage_words import public_error, public_result
        stage = types.SimpleNamespace(extras={"public_names": {"__angelo_clone_ab_Wood": "Wood"}}, objects={})
        error = RefusalError("held", code="VALIDATION",
                             details={"holders": ["Material '__angelo_clone_ab_Wood'"], "__angelo_copy_ab_Cube": 1})
        error.args += ("'__angelo_copy_ab_Cube'",)
        error.context_change = {"objects": ("__angelo_used_00ff",)}
        public_error(stage, error)
        job = types.SimpleNamespace(result={"error": "x", "operation_results": [{"object": "__angelo_copy_ab_Lamp"}],
                                            "details": error.details, "code": error.code})
        result = public_result(job, error)
        everything = repr((error.args, error.details, error.context_change, result))
        self.assertNotIn("__angelo_", everything)
        self.assertEqual((error.code, error.details["holders"], result["operation_results"][0]["object"]),
                         ("VALIDATION", ["Material 'Wood'"], "Lamp"))
        self.assertIs(job.result, result)

    def test_an_error_keeps_its_type_and_code(self):
        from angelo_agent.refusal_codes import RefusalError
        from angelo_agent.stage_words import public_error
        stage = types.SimpleNamespace(extras={"public_names": {"__angelo_clone_ab_Wood": "Wood"}}, objects={})
        error = public_error(stage, RefusalError("Material '__angelo_clone_ab_Wood' is held", code="VALIDATION"))
        self.assertEqual((type(error), error.code, str(error)), (RefusalError, "VALIDATION", "Material 'Wood' is held"))

if __name__ == "__main__":
    unittest.main()
