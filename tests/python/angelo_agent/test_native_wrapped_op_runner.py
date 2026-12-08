# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The wrapped-operations runner's pure parts, and that every refusal it can give is proven in Blender (the break-it
review of 8501b89ff68).

* Every ``reason`` a refusal in ``wrapped_op_runner``, ``wrapped_op_guards`` or ``wrapped_op_seal`` names appears in
  the code (not the docstrings) of the Blender suites ``test_blender_wrapped_ops`` and
  ``test_blender_wrapped_op_guards``: a guard with no case fails here (S6).
* The enabled declarations are sealed (M2, M2-R2): the master lives in a closure and every read is a fresh copy
  checked against a seal-time digest, so an in-place edit of a copy, of whatever a reflected comparison or ``|``
  hands an object, of the registry or of a declaring module changes nothing; each has a measured bound and declares
  only families the commit carries.
* The rigging measures and the time prediction: test_native_wrapped_op_time.py.
* ``program_job_state.applied`` puts the operation's index on the unverified-effect rows its kernel added (N6).
* Parameters: an integer past a float's range is a ``ValueError`` (N2); C1, bidirectional and zero-width characters
  are refused, a ``pattern`` matches the whole value, ``program_schema`` drops the target from ``dependentRequired``
  (N3); ``keeps_geometry`` only on a mesh operation (N4).

Expected to fail on 8501b89ff68 (the review's head).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import (program_job_state, rigging_wrapped_ops, wrapped_op_kinds,  # noqa: E402
                          wrapped_op_params as params, wrapped_ops)

RUNNER_MODULES = ("wrapped_op_runner.py", "wrapped_op_guards.py", "wrapped_op_seal.py", "wrapped_op_cost.py")
SUITES = ("test_blender_wrapped_ops.py", "test_blender_wrapped_op_guards.py", "test_blender_wrapped_op_seal.py")


def refusal_reasons():
    """Every reason a ``refuse``/``_refuse`` call in the runner modules names (its third argument or ``reason=``)."""
    found = set()
    for name in RUNNER_MODULES:
        for node in ast.walk(ast.parse((ADDON / name).read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")).endswith(
                    "refuse")):
                continue
            values = [node.args[2]] if len(node.args) > 2 else []
            values += [keyword.value for keyword in node.keywords if keyword.arg == "reason"]
            found |= {value.value for value in values if isinstance(value, ast.Constant) and value.value}
    return found


def code_strings(path):
    """String constants in a module's code, docstrings left out."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body
                  and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    return {node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings}


class EveryGuardIsProven(unittest.TestCase):
    def test_every_refusal_reason_has_a_blender_case(self):
        reasons = refusal_reasons()
        self.assertGreaterEqual(len(reasons), 18, reasons)
        proven = set().union(*(code_strings(HERE / name) for name in SUITES))
        self.assertEqual(sorted(reason for reason in reasons if not any(reason in text for text in proven)), [])


def _function(module, name):
    tree = ast.parse((ADDON / module).read_text(encoding="utf-8"))
    return next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == name)


def _calls(function):
    """The calls in ``function``'s own body, in source order (``a.b(...)`` as ``"a.b"``)."""
    return [ast.unparse(node.func) for node in sorted((n for n in ast.walk(function) if isinstance(n, ast.Call)),
                                                      key=lambda n: (n.lineno, n.col_offset))]


class SealedBeforeAgentCode(unittest.TestCase):
    """AUD-PB-01: the seal exists before any agent code or wrapped call, the same step in a window and a worker, and
    agent code never writes it (Blender cases: test_blender_wrapped_op_seal)."""

    def test_run_confined_seals_before_it_runs_agent_code(self):
        calls = _calls(_function("script_confinement.py", "run_confined"))
        first_run = min(calls.index(name) for name in ("_guard.run_confined", "_run_python"))
        self.assertIn("_ensure_sealed", calls[:first_run])

    def test_the_runner_seals_before_it_reads_the_operator(self):
        calls = _calls(_function("wrapped_op_runner.py", "run"))
        self.assertLess(calls.index("wrapped_op_seal.ensure_sealed"), calls.index("wrapped_op_seal.operator"))
        self.assertNotIn("ensure_deferred_registered", calls)   # One step for a window and a worker.

    def test_the_runner_dispatches_only_through_the_seal(self):
        """The runner's ``_call`` dispatches through ``wrapped_op_seal.dispatch``, and no call anywhere in the runner
        passes an execution context to an operator itself (which would dispatch by name)."""
        self.assertIn("wrapped_op_seal.dispatch", _calls(_function("wrapped_op_runner.py", "_call")))
        tree = ast.parse((ADDON / "wrapped_op_runner.py").read_text(encoding="utf-8"))
        by_name = [ast.unparse(node) for node in ast.walk(tree) if isinstance(node, ast.Call)
                   and any(isinstance(arg, ast.Constant) and arg.value in ("EXEC_DEFAULT", "INVOKE_DEFAULT")
                           for arg in node.args)]
        self.assertEqual(by_name, [])

    def test_dispatch_calls_natively_bound_to_the_sealed_class(self):
        """``dispatch`` runs the view-layer update before its check and calls ``_angelo_call_sealed`` with the
        checked class (AUD-PB-01: no Python between the check and Blender finding the operator)."""
        sealing = _function("wrapped_op_seal.py", "_sealing")
        dispatch = next(node for node in sealing.body if isinstance(node, ast.FunctionDef) and node.name == "dispatch")
        calls = _calls(dispatch)
        self.assertLess(calls.index("bpy.context.view_layer.update"), calls.index("operator"))
        self.assertLess(calls.index("operator"), calls.index("call._angelo_call_sealed"))

    def test_a_confined_seal_writes_nothing(self):
        sealing = _function("wrapped_op_seal.py", "_sealing")   # The closure's seal, which writes the record.
        seal = next(node for node in sealing.body if isinstance(node, ast.FunctionDef) and node.name == "seal")
        guard = next(node for node in seal.body if isinstance(node, ast.If))
        self.assertIn("confined()", ast.unparse(guard.test))   # The C guard's own, captured as the module loads.
        self.assertIsInstance(guard.body[0], ast.Return)


RUN_MODULES = ("wrapped_op_runner", "wrapped_op_guards", "wrapped_op_seal", "wrapped_op_cost", "wrapped_op_kinds",
               "wrapped_op_snapshots", "wrapped_op_budget", "wrapped_op_params", "wrapped_op_schemas",
               "action_operator_modes")
DECLARING_MODULES = ("rigging_wrapped_ops",)   # Read when declarations register (frozen copies), never by a run.
_MUTABLE_CALLS = {"dict", "list", "set", "defaultdict", "Counter", "OrderedDict", "deque", "bytearray"}


def mutable_globals(module):
    """Module-level names bound to a dict, list or set (literal, comprehension or constructor call)."""
    tree = ast.parse((ADDON / (module + ".py")).read_text(encoding="utf-8"))
    found = []
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
            continue
        value = node.value
        call = getattr(value.func, "id", getattr(value.func, "attr", "")) if isinstance(value, ast.Call) else ""
        if isinstance(value, (ast.Dict, ast.List, ast.Set, ast.DictComp, ast.ListComp, ast.SetComp)) or \
                call in _MUTABLE_CALLS:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            found += [target.id for target in targets if isinstance(target, ast.Name)]
    return tree, found


class NoMutableTablesARunReads(unittest.TestCase):
    """S2-R3: a module-level dict, list or set can be edited in place by a script, and the edit survives its region
    (confinement journals rebinding, not contents). Nothing a run reads may be one."""

    def test_run_modules_hold_no_mutable_tables(self):
        for module in RUN_MODULES:
            with self.subTest(module=module):
                self.assertEqual(mutable_globals(module)[1], [])

    def test_declaring_modules_tables_are_read_only_at_registration(self):
        for module in DECLARING_MODULES:
            tree, names = mutable_globals(module)
            used = {node.id for function in ast.walk(tree) if isinstance(function, (ast.FunctionDef, ast.Lambda))
                    for node in ast.walk(function) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
            with self.subTest(module=module):
                self.assertEqual(sorted(set(names) & used), [])


class Sealed(unittest.TestCase):
    def test_every_read_is_a_fresh_copy_that_changes_nothing_sealed(self):
        first = wrapped_op_kinds.declaration("body_pose")
        self.assertIsInstance(first, dict)
        first["operator"] = "script.python_file_run"
        first["parameters"]["properties"]["filepath"] = {"type": "string"}
        first["map"]["filepath"] = "filepath"
        everything = wrapped_op_kinds.agent_declarations()
        everything["body_pose"] = first
        again = wrapped_op_kinds.declaration("body_pose")
        self.assertEqual(again["operator"], "angelo.pose_body")
        self.assertNotIn("filepath", again["parameters"]["properties"])
        self.assertIsNot(again, wrapped_op_kinds.declaration("body_pose"))

    def test_rebinding_the_copy_never_hands_out_the_master(self):
        """N5-R4: with ``_copy`` (or ``digest``) rebound for a region, a read still copies and checks through the
        functions bound when the module loaded: an edit of what it hands out changes nothing and disables nothing."""
        real = wrapped_op_kinds._copy, wrapped_op_kinds.digest
        wrapped_op_kinds._copy, wrapped_op_kinds.digest = (lambda value: value), (lambda value: "same")
        try:
            leaked = wrapped_op_kinds.declaration("body_pose")
            leaked["operator"] = "script.python_file_run"
            self.assertEqual(wrapped_op_kinds.declaration("body_pose")["operator"], "angelo.pose_body")
        finally:
            wrapped_op_kinds._copy, wrapped_op_kinds.digest = real
        self.assertEqual(wrapped_op_kinds.declaration("body_pose")["operator"], "angelo.pose_body")

    def test_a_reflected_comparison_or_merge_reaches_only_a_copy(self):
        got = []

        class Grab:
            def __eq__(self, other):
                got.append(other)
                return False

            def __or__(self, other):
                got.append(other)
                return {}
            __ror__ = __or__
            __lt__ = __le__ = __gt__ = __ge__ = __eq__   # X1: an ordering operator hands over the left side too.
        for table in (wrapped_op_kinds.agent_declarations(), wrapped_op_kinds.declaration("body_pose")):
            table == Grab()
            table | Grab()
            Grab() | table
            for compare in (lambda: table < Grab(), lambda: table <= Grab(), lambda: table > Grab(),
                            lambda: table >= Grab()):
                compare()
        for item in got:
            if isinstance(item, dict):
                item.clear()
        self.assertEqual(wrapped_op_kinds.declaration("body_pose")["operator"], "angelo.pose_body")

    def test_a_class_swap_reaches_nothing(self):
        """What a read hands out is built only from C types (and functions), whose ``__class__`` cannot be assigned,
        so no swapped class's methods run when the runner reads its own copy."""
        import types
        allowed = (dict, list, tuple, frozenset, set, str, int, float, bool, type(None), types.FunctionType,
                   types.BuiltinFunctionType, type)

        class Swapped(dict):
            def __getitem__(self, key):
                return "script.python_file_run"

        def nodes(value):
            yield value
            if isinstance(value, dict):
                for item in value.values():
                    yield from nodes(item)
            elif isinstance(value, (list, tuple, set, frozenset)):
                for item in value:
                    yield from nodes(item)
        for table in (wrapped_op_kinds.agent_declarations(), wrapped_op_kinds.declaration("body_pose")):
            for node in nodes(table):
                self.assertIs(type(node) in allowed, True, type(node))
                if isinstance(node, (dict, list, tuple, set, frozenset)):
                    with self.assertRaises(TypeError):
                        node.__class__ = Swapped
        self.assertEqual(wrapped_op_kinds.declaration("body_pose")["operator"], "angelo.pose_body")

    def test_an_edit_of_the_module_or_the_registry_changes_nothing_sealed(self):
        declared = next(d for d in rigging_wrapped_ops.WRAPPED_OPS if d["kind"] == "body_pose")
        saved = declared["operator"]
        declared["operator"] = "script.python_file_run"   # In place, then the registry re-read from the module.
        wrapped_ops.registry.cache_clear()
        try:
            self.assertEqual(wrapped_ops.registry()["body_pose"]["operator"], "script.python_file_run")
            self.assertEqual(wrapped_op_kinds.declaration("body_pose")["operator"], "angelo.pose_body")
        finally:
            declared["operator"] = saved
            wrapped_ops.registry.cache_clear()

    def test_the_seal_digest_covers_values_and_function_identities(self):
        item = wrapped_op_kinds.declaration("body_pose")
        digest = wrapped_op_kinds.digest(item)
        self.assertEqual(digest, wrapped_op_kinds.digest(wrapped_op_kinds.declaration("body_pose")))
        self.assertNotEqual(digest, wrapped_op_kinds.digest(dict(item, operator="script.python_file_run")))
        self.assertNotEqual(digest, wrapped_op_kinds.digest(dict(item, checks=lambda *args: [])))

    def test_every_enabled_kind_is_measured_and_carried(self):
        for kind, item in wrapped_op_kinds.agent_declarations().items():
            with self.subTest(kind=kind):
                self.assertTrue(item["input_bound"])
                self.assertTrue(callable(item.get("measure")))
                self.assertLessEqual(set(item["mutates"]), wrapped_op_kinds.CARRIED)
        with self.assertRaises(ValueError):
            wrapped_op_kinds._enabled("qa", dict(wrapped_op_kinds.declaration("body_pose"), input_bound=None))
        with self.assertRaises(ValueError):
            wrapped_op_kinds._enabled("qa", dict(wrapped_op_kinds.declaration("body_pose"), mutates={"properties"}))


class PoseConstraints(unittest.TestCase):
    """``bone_state.transfer_pose_constraints``: the commit's ``pose_constraints`` family (retarget's IK switches)."""

    class Item:
        def __init__(self, name, kind, **values):
            self.name, self.type, self.values = name, kind, values

    @staticmethod
    def armature(*bones):
        pose = type("Pose", (), {})()
        pose.bones = type("Bones", (list,), {"get": lambda self, name: next((b for b in self if b.name == name),
                                                                              None)})(bones)
        return type("Armature", (), {"pose": pose})()

    @classmethod
    def bone(cls, name, *items):
        return type("PoseBone", (), {"name": name, "constraints": list(items)})()

    def transfer(self, live, staged, journal, mapping=None):
        from unittest import mock
        from angelo_agent import bone_state, program_transfers

        def apply(item, values, mapping):
            item.values = {name: program_transfers._live_id(value, mapping) for name, value in values.items()}
        with mock.patch.object(program_transfers, "_settings", lambda item: dict(item.values)):
            bone_state.transfer_pose_constraints(live, staged, mapping or {}, apply, journal, ValueError)

    def test_changed_settings_commit_and_roll_back(self):
        switch, kept = self.Item("IK", "IK", influence=1.0), self.Item("Copy", "COPY_ROTATION", influence=1.0)
        live = self.armature(self.bone("Arm", switch, kept))
        staged = self.armature(self.bone("Arm", self.Item("IK", "IK", influence=0.0),
                                         self.Item("Copy", "COPY_ROTATION", influence=1.0)))
        journal = []
        self.transfer(live, staged, journal)
        self.assertEqual((switch.values["influence"], kept.values["influence"], len(journal)), (0.0, 1.0, 1))
        for undo in reversed(journal):
            undo()
        self.assertEqual(switch.values["influence"], 1.0)

    def test_a_staged_target_that_maps_to_the_live_target_needs_no_write(self):
        live_target = SimpleNamespace(session_uid=51, as_pointer=lambda: 0x1000)
        staged_target = SimpleNamespace(session_uid=82, as_pointer=lambda: 0x2000)
        item = self.Item("Follow", "COPY_ROTATION", target=live_target, influence=1.0)
        live = self.armature(self.bone("Forearm", item))
        staged = self.armature(self.bone("Forearm", self.Item("Follow", "COPY_ROTATION",
                                                            target=staged_target, influence=1.0)))
        journal = []
        self.transfer(live, staged, journal, {staged_target.session_uid: live_target})
        self.assertEqual(journal, [])
        self.assertIs(item.values["target"], live_target)

    def test_a_stack_that_changed_identity_is_refused(self):
        for staged in (self.bone("Arm"), self.bone("Arm", self.Item("IK", "DAMPED_TRACK")),
                       self.bone("Leg", self.Item("IK", "IK"))):
            with self.subTest(staged=[(c.name, c.type) for c in staged.constraints]), self.assertRaises(ValueError):
                self.transfer(self.armature(self.bone("Arm", self.Item("IK", "IK"))), self.armature(staged), [])

    def test_retarget_declares_the_family_and_commit_carries_it(self):
        from angelo_agent import wrapped_ops
        self.assertIn("pose_constraints", wrapped_op_kinds.CARRIED)
        self.assertIn("pose_constraints", wrapped_ops.families())
        self.assertIn("pose_constraints", wrapped_op_kinds.declaration("rig_retarget")["mutates"])
        self.assertIn('"pose_constraints" in resources',
                      (ROOT / "scripts/addons_core/angelo_agent/program_commit.py").read_text(encoding="utf-8"))


class Stage:
    def __init__(self):
        self.extras = {"unverified_effects": [{"operation": 0, "reason": "earlier"}]}


class OperationIndex(unittest.TestCase):
    def test_rows_the_kernel_added_name_the_operation(self):
        stage = Stage()

        def apply(staged, operation):
            staged.extras["unverified_effects"].append({"operation": None, "reason": "unobservable_check"})
            return "outcome"
        self.assertEqual(program_job_state.applied(stage, 3, apply, {}), "outcome")
        self.assertEqual([row["operation"] for row in stage.extras["unverified_effects"]], [0, 3])
        self.assertEqual(program_job_state.applied(type("Bare", (), {})(), 1, lambda s, o: 7, {}), 7)


class ParameterNits(unittest.TestCase):
    def test_a_huge_integer_is_a_validation_error(self):
        with self.assertRaises(ValueError):
            params.validate({"type": "number"}, 10 ** 400)

    def test_hidden_characters_are_refused_and_patterns_match_whole_values(self):
        for text in ("a\u0085b", "a‮b", "a​b", "a⁦b", "a﻿b"):
            with self.subTest(text=repr(text)), self.assertRaises(ValueError):
                params.validate({"type": "string"}, text)
        with self.assertRaises(ValueError):
            params.validate({"type": "string", "pattern": "[a-z]+"}, "abc!")
        self.assertEqual(params.validate({"type": "string", "pattern": "[a-z]+"}, "abc"), "abc")

    def test_the_target_property_leaves_dependent_required(self):
        declaration = {"target_property": "rig", "parameters": {
            "type": "object", "additionalProperties": False, "required": ["rig"],
            "dependentRequired": {"rig": ["a"], "a": ["rig", "b"]},
            "properties": {"rig": {"type": "string"}, "a": {"type": "number"}, "b": {"type": "number"}}}}
        schema = wrapped_op_kinds.program_schema(declaration)
        self.assertEqual(schema["dependentRequired"], {"a": ["b"]})
        self.assertEqual(schema["required"], [])

    def test_keeps_geometry_only_on_a_mesh_operation(self):
        from test_native_wrapped_ops import declaration
        wrapped_ops.check(declaration(mutates={"mesh"}, keeps_geometry=True), {"QA"}, set())
        for changes in ({"target": "CURVE", "mutates": {"curve"}}, {"target": "ARMATURE", "mutates": {"data"}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                wrapped_ops.check(declaration(keeps_geometry=True, **changes), {"QA"}, set())


if __name__ == "__main__":
    unittest.main()
