# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The add-on's deferred registration (``__init__``): a stage counts as done only once it ran, nobody hears "ready"
from inside a running stage, and the wrapped-operation seal runs in the very stage (one timer tick) that registers
every operator it seals (Mac 2 3-way audit AUD-W4-08).

The seal records each operator a wrapped operation calls as Angelo registered it (``wrapped_op_seal``); with a tick
between that registration and the seal, anything that replaced one in between would be sealed as Angelo's."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import ast
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path[:0] = [str(ADDON.parent), str(Path(__file__).resolve().parent)]

def deferred_stages():
    """The (module, attribute) items of each deferred stage, in order, from ``register``'s ``_deferred_stages``."""
    tree = ast.parse((ADDON / "__init__.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "_deferred_stages" for t in node.targets) \
                and isinstance(node.value, ast.Tuple) and node.value.elts:
            return [[(call.args[0].value, call.args[1].value if len(call.args) > 1 else "register")
                     for call in stage.elts] for stage in node.value.elts]
    raise AssertionError("no _deferred_stages tuple in register")


def sealed_operators():
    """The operator of every kind the agent may call (wrapped_op_modules.AGENT_KINDS: what wrapped_op_seal seals),
    read from the declaring modules' ``dict(kind=..., operator=...)`` declarations."""
    listing = ast.parse((ADDON / "wrapped_op_modules.py").read_text(encoding="utf-8"))
    values = {t.id: ast.literal_eval(n.value) for n in listing.body if isinstance(n, ast.Assign)
              for t in n.targets if isinstance(t, ast.Name)}
    declared = {}
    for module in values["MODULES"]:
        for node in ast.walk(ast.parse((ADDON / (module + ".py")).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                keywords = {k.arg: k.value for k in node.keywords if isinstance(k.value, ast.Constant)}
                if "kind" in keywords and "operator" in keywords:
                    declared[keywords["kind"].value] = keywords["operator"].value
    missing = set(values["AGENT_KINDS"]) - set(declared)
    assert not missing, missing
    return {declared[kind] for kind in values["AGENT_KINDS"]}


def _module_tree(module):
    return ast.parse((ADDON / (module + ".py")).read_text(encoding="utf-8"))


def registered_classes(module, seen=None):
    """The class names ``module``'s ``CLASSES`` tuple registers, following ``*alias.CLASSES`` of the add-on modules it
    imports (face_rig_ui registers face_rig_ops' classes so)."""
    seen = set() if seen is None else seen
    if module in seen or not (ADDON / (module + ".py")).exists():
        return set()
    seen.add(module)
    tree = _module_tree(module)
    aliases = {(alias.asname or alias.name): alias.name for node in tree.body if isinstance(node, ast.ImportFrom)
               and node.level == 1 and not node.module for alias in node.names}
    names = set()
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "CLASSES" for t in node.targets):
            for element in getattr(node.value, "elts", ()):
                if isinstance(element, ast.Name):
                    names.add(element.id)
                elif isinstance(element, ast.Starred) and isinstance(element.value, ast.Attribute) \
                        and isinstance(element.value.value, ast.Name) and element.value.attr == "CLASSES":
                    names |= registered_classes(aliases.get(element.value.value.id, element.value.value.id), seen)
    return names


def operator_class(idname):
    """The class name an operator id is defined by (``bl_idname``), and its module."""
    pattern = re.compile(r'class (\w+)\(.*\n(?:.*\n){0,8}?\s+bl_idname = ["\']%s["\']' % re.escape(idname))
    hits = [(match.group(1), path.stem) for path in ADDON.glob("*.py")
            for match in pattern.finditer(path.read_text(encoding="utf-8"))]
    assert len(hits) == 1, (idname, hits)
    return hits[0]


class SealStageTests(unittest.TestCase):
    def test_the_seal_ends_the_stage_that_registers_every_sealed_operator(self):
        """Driven by the declarations the seal reads (AGENT_KINDS), through the CLASSES each stage module registers:
        removing an operator's class from its module's CLASSES, or enabling a kind whose operator registers in
        another stage, fails here (review r1)."""
        stages = deferred_stages()
        seal_stage = [index for index, stage in enumerate(stages) if ("wrapped_op_runner", "seal") in stage]
        self.assertEqual(len(seal_stage), 1, "one seal, in one stage")
        stage = stages[seal_stage[0]]
        self.assertEqual(stage[-1], ("wrapped_op_runner", "seal"), "the seal ends its stage")
        registered = set().union(*(registered_classes(name) for name, attribute in stage if attribute == "register"))
        later = set().union(set(), *(registered_classes(name) for later_stage in stages[seal_stage[0] + 1:]
                                     for name, attribute in later_stage if attribute == "register"))
        operators = sealed_operators()
        self.assertTrue(operators, "the agent's enabled kinds were read")
        for idname in sorted(operators):
            cls, _module = operator_class(idname)
            self.assertIn(cls, registered, "%s (%s) must register in the seal's stage" % (idname, cls))
            self.assertNotIn(cls, later, idname)

    def test_the_static_reading_sees_a_class_left_out(self):
        """The reading this pin rests on: face_rig_ui registers face_rig_ops' classes through *ops.CLASSES."""
        self.assertIn("ANGELO_OT_pose_body", registered_classes("rigging_ops"))
        self.assertTrue(registered_classes("face_rig_ui") >= registered_classes("face_rig_ops"))


class StageCountTests(unittest.TestCase):
    def setUp(self):
        import angelo_agent
        self.addon = angelo_agent
        self.saved = (angelo_agent._deferred_stages, angelo_agent._deferred_stages_done,
                      angelo_agent._deferred_running, list(angelo_agent._deferred_registered),
                      angelo_agent._deferred_timer, angelo_agent._deferred_load_handler)

    def tearDown(self):
        a = self.addon
        (a._deferred_stages, a._deferred_stages_done, a._deferred_running, registered, a._deferred_timer,
         a._deferred_load_handler) = self.saved
        a._deferred_registered[:] = registered

    def test_a_stage_counts_only_once_it_ran_and_a_reentrant_ask_is_refused(self):
        a, seen = self.addon, []
        fake_bpy = SimpleNamespace(app=SimpleNamespace(timers=None, handlers=SimpleNamespace(load_post=[])))

        def first():
            seen.append(("first", a._deferred_stages_done, a._deferred_running))
            with self.assertRaisesRegex(RuntimeError, "still registering"):
                a.ensure_deferred_registered(catch_errors=True)   # From inside a running stage: never "ready".

        def second():
            seen.append(("second", a._deferred_stages_done, a._deferred_running))

        a._deferred_stages = ((("first", lambda: (first, None)),), (("second", lambda: (second, None)),))
        a._deferred_stages_done, a._deferred_running, a._deferred_timer, a._deferred_load_handler = 0, False, None, None
        with patch.dict(sys.modules, {"bpy": fake_bpy}):
            self.assertEqual(a.ensure_deferred_registered(catch_errors=False), 2)
        self.assertEqual(seen, [("first", 0, True), ("second", 1, True)])   # Not counted while it ran.
        self.assertFalse(a._deferred_running)

    def test_a_failed_item_is_reported_and_its_stage_never_runs_twice(self):
        a, runs = self.addon, []

        def broken():
            runs.append("broken")
            raise ValueError("boom")

        fake_bpy = SimpleNamespace(app=SimpleNamespace(timers=None, handlers=SimpleNamespace(load_post=[])))
        a._deferred_stages = ((("broken", lambda: (broken, None)),),)
        a._deferred_stages_done, a._deferred_running, a._deferred_timer, a._deferred_load_handler = 0, False, None, None
        with patch.dict(sys.modules, {"bpy": fake_bpy}):
            a.ensure_deferred_registered(catch_errors=True)
            a.ensure_deferred_registered(catch_errors=True)
        self.assertEqual(runs, ["broken"])
        self.assertEqual(a._deferred_stages_done, 1)


    def test_a_nested_ask_leaves_the_running_stage_s_timer_and_load_handler_in_place(self):
        """Asked again from inside a running stage, ensure refuses before touching the deferral's own timer and load
        handler, so the timer still continues the stages afterwards (review r1)."""
        a = self.addon
        removed, handler = [], lambda *_: None
        timers = SimpleNamespace(is_registered=lambda f: True, unregister=lambda f: removed.append("timer"),
                                 register=lambda *args, **kwargs: None)
        fake_bpy = SimpleNamespace(app=SimpleNamespace(timers=timers, handlers=SimpleNamespace(load_post=[handler])))

        def nested():
            with self.assertRaisesRegex(RuntimeError, "still registering"):
                a.ensure_deferred_registered(catch_errors=True)

        a._deferred_stages = ((("nested", lambda: (nested, None)),),)
        a._deferred_stages_done, a._deferred_running = 0, False
        a._deferred_timer, a._deferred_load_handler = (lambda: None), handler
        with patch.dict(sys.modules, {"bpy": fake_bpy}):
            a._run_next_stage(catch_errors=False)
        self.assertEqual(removed, [])
        self.assertIn(handler, fake_bpy.app.handlers.load_post)

    def test_the_load_handler_stays_in_the_list_while_blender_dispatches_it(self):
        """The deferred load_post handler completes the stages without removing itself or the deferral's timer; the
        timer's next tick finds every stage done and retires the handler (reviews r1, r2: no untracked timer)."""
        a, removed = self.addon, []
        handler = lambda *_: None  # noqa: E731
        timers = SimpleNamespace(is_registered=lambda f: True, unregister=lambda f: removed.append("timer"),
                                 register=lambda *args, **kwargs: removed.append("new timer"))
        fake_bpy = SimpleNamespace(app=SimpleNamespace(timers=timers, handlers=SimpleNamespace(load_post=[handler])))
        a._deferred_stages = ((("one", lambda: ((lambda: None), None)),),)
        a._deferred_stages_done, a._deferred_running = 0, False
        a._deferred_timer, a._deferred_load_handler = (lambda: None), handler
        with patch.dict(sys.modules, {"bpy": fake_bpy}):
            a.ensure_deferred_registered(catch_errors=True, from_load_handler=True)
        self.assertEqual(a._deferred_stages_done, 1)
        self.assertEqual(removed, [], "no removal and no new timer during the dispatch")
        self.assertIn(handler, fake_bpy.app.handlers.load_post)
        self.assertIsNotNone(a._deferred_timer, "the deferral's own timer retires it at its next tick")
        source = (ADDON / "__init__.py").read_text(encoding="utf-8")
        step = source[source.index("def _step_deferred"):]
        step = step[:step.index("return None")]
        self.assertIn("_remove_deferred_load_handler(bpy)", step)

if __name__ == "__main__":
    unittest.main()
