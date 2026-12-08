# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The class rule behind test_native_modal_cancel: Blender ends a modal operator itself through ``cancel``, never
``modal`` (its window closes, a file loads, Blender quits), so a modal that keeps a timer on the operator must define
``cancel``. "Keeps" is found in every form: an assignment in any target shape, a container, ``setattr``, a helper the
operator hands itself to (by module, name or alias, through further hand-offs), and an add-on base class or mixin
(inherited ``modal``/``cancel`` count). Evidence: UV Layout's run left meshes half laid out (decals review
2026-11-27); the Accept card stayed queued for a gone operator (UV-cancel review 2026-12-04, S4); the shapes a
helper-blind rule missed (r2 N4).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import unittest
from pathlib import Path

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"


def _adds_timer(node):
    return any(isinstance(c, ast.Call) and ast.unparse(c.func).endswith("event_timer_add") for c in ast.walk(node))


def _stores_timer_on(body, name):
    """Whether ``body`` keeps an ``event_timer_add`` result on ``name``: ``name.x = ...`` in any target form (tuple,
    annotated, augmented), ``name.x.append(...)`` (a container on it) or ``setattr(name, ...)``."""
    for node in ast.walk(body):
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and node.value is not None \
                and _adds_timer(node.value):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(a, ast.Attribute) and isinstance(a.value, ast.Name) and a.value.id == name
                   for t in targets for a in ast.walk(t)):
                return True
        if isinstance(node, ast.Call) and any(_adds_timer(a) for a in node.args):
            func = node.func
            if isinstance(func, ast.Name) and func.id == "setattr" and isinstance(node.args[0], ast.Name) \
                    and node.args[0].id == name:
                return True
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Attribute) \
                    and isinstance(func.value.value, ast.Name) and func.value.value.id == name:
                return True
    return False


def _imports(tree, modules):
    """A module's names for the add-on's functions and modules: ``from .m import f [as g]`` (g -> (m, f)) and
    ``from . import m [as n]`` / ``import m as n`` (n -> m), at any depth (local imports too)."""
    names, mods = {}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level and node.module in modules:
            names.update({a.asname or a.name: (node.module, a.name) for a in node.names})
        elif isinstance(node, ast.ImportFrom) and node.level and node.module is None:
            mods.update({a.asname or a.name: a.name for a in node.names if a.name in modules})
        elif isinstance(node, ast.Import):
            mods.update({a.asname or a.name: a.name.rsplit(".", 1)[-1] for a in node.names
                         if a.name.rsplit(".", 1)[-1] in modules})
    return names, mods


def _resolve(index, module, func):
    """The add-on function a call names, as (module, function), or None."""
    names, mods = index[module]["imports"]
    if isinstance(func, ast.Name):
        return names.get(func.id, (module, func.id))
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        target = mods.get(func.value.id, func.value.id if func.value.id in index else None)
        return (target, func.attr) if target else None
    return None


def _keeps_timer(index, module, body, name="self", seen=frozenset()):
    """Whether ``body`` keeps a timer on ``name`` itself, or hands ``name`` to a function of the add-on (same module,
    imported by name or alias, or ``module.function``) that keeps one on the parameter it arrives as, followed through
    further hand-offs."""
    if _stores_timer_on(body, name):
        return True
    for call in (c for c in ast.walk(body) if isinstance(c, ast.Call)):
        key = _resolve(index, module, call.func)
        target = index.get(key[0], {}).get("functions", {}).get(key[1]) if key else None
        if target is None or key in seen:
            continue
        params = [a.arg for a in target.args.posonlyargs + target.args.args]
        passed = [params[i] for i, a in enumerate(call.args)
                  if i < len(params) and isinstance(a, ast.Name) and a.id == name]
        passed += [k.arg for k in call.keywords if isinstance(k.value, ast.Name) and k.value.id == name]
        if any(_keeps_timer(index, key[0], target, p, seen | {key}) for p in passed if p in params):
            return True
    return False


def _lineage(index, module, cls, seen=()):
    """The class and its add-on base classes (same module or imported), nearest first: an inherited ``modal`` or
    ``cancel`` and a timer kept by a mixin's method count as the class's own."""
    found = [(module, cls)]
    for base in cls.bases:
        key = _resolve(index, module, base) if isinstance(base, (ast.Name, ast.Attribute)) else None
        parent = index.get(key[0], {}).get("classes", {}).get(key[1]) if key else None
        if parent is not None and key not in seen:
            found += _lineage(index, key[0], parent, seen + (key,))
    return found


def _timed_modals(sources):
    """``{module: source}`` -> [(module, class, defines cancel)] for each class with ``modal`` keeping a timer."""
    trees = {m: ast.parse(text) for m, text in sources.items()}
    index = {m: {"functions": {n.name: n for n in t.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))},
                 "classes": {n.name: n for n in ast.walk(t) if isinstance(n, ast.ClassDef)}} for m, t in trees.items()}
    for m, t in trees.items():
        index[m]["imports"] = _imports(t, index)
    found = []
    for module, tree in trees.items():
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            lineage = _lineage(index, module, cls)
            methods = {n.name for _m, c in lineage for n in c.body if isinstance(n, ast.FunctionDef)}
            if "modal" in methods and any(_keeps_timer(index, m, c) for m, c in lineage):
                found.append((module, cls.name, "cancel" in methods))
    return found


class EveryTimedModalCancels(unittest.TestCase):
    def test_a_modal_that_keeps_a_timer_defines_cancel(self):
        sources = {p.stem: p.read_text(encoding="utf-8") for p in sorted(ADDON.rglob("*.py"))}
        found = _timed_modals(sources)
        missing = ["%s.py:%s" % (m, c) for m, c, cancels in found if not cancels]
        self.assertEqual(missing, [], "define cancel(): remove the timer and end the work it drives")
        # Never vacuous: UV Layout's run, Bake Maps' note, web export, and the Accept card (through review_card.start).
        self.assertGreaterEqual({c for _m, c, _x in found}, {"ANGELO_OT_uv_layout_run", "ANGELO_OT_bake_maps_note",
                                                             "ANGELO_OT_web_export", "ANGELO_OT_accept_native_preview"})

    def test_the_rule_finds_every_way_a_timer_is_kept(self):
        """Held-out shapes no add-on file uses today: each is found; a timer a helper keeps elsewhere is not."""
        helper = """
def start(op, context):
    op._t = context.window_manager.event_timer_add(0.1)
def deeper(operator, context):
    start(operator, context)
def elsewhere(context):
    _timers.append(context.window_manager.event_timer_add(0.1))
"""
        def modal(body):
            return "import helper\nclass Op:\n    def invoke(self, context, event):\n        %s\n" \
                   "    def modal(self, context, event):\n        pass\n" % body
        kept = {
            "tuple": "self._t, x = context.window_manager.event_timer_add(0.1), 1",
            "annotated": "self._t: object = context.window_manager.event_timer_add(0.1)",
            "container": "self._ts.append(context.window_manager.event_timer_add(0.1))",
            "setattr": "setattr(self, '_t', context.window_manager.event_timer_add(0.1))",
            "helper": "helper.start(self, context)",
            "from-import": "from .helper import start\n        start(self, context)",
            "aliased function": "from .helper import start as begin\n        begin(self, context)",
            "aliased module": "from . import helper as h\n        h.start(self, context)",
            "helper keyword": "helper.start(op=self, context=context)",
            "two helpers": "helper.deeper(self, context)",
        }
        for shape, body in kept.items():
            with self.subTest(shape):
                self.assertEqual(_timed_modals({"helper": helper, "op": modal(body)}), [("op", "Op", False)])
        mixin = """
class Waits:
    def invoke(self, context, event):
        self._t = context.window_manager.event_timer_add(0.1)
    def modal(self, context, event):
        pass
class Ends(Waits):
    def cancel(self, context):
        pass
"""
        for shape, (bases, expected) in {"inherits modal and its timer": ("helper.Waits", False),
                                         "imported mixin": ("Waits", False),
                                         "inherits cancel too": ("helper.Ends", True)}.items():
            with self.subTest(shape):
                op = "from . import helper\nfrom .helper import Waits\nclass Op(%s, Operator):\n    pass\n" % bases
                self.assertIn(("op", "Op", expected), _timed_modals({"helper": mixin, "op": op}))
        for shape, body in {"not on the operator": "helper.elsewhere(context)",
                            "a local": "t = context.window_manager.event_timer_add(0.1)"}.items():
            with self.subTest(shape):
                self.assertEqual(_timed_modals({"helper": helper, "op": modal(body)}), [])


if __name__ == "__main__":
    unittest.main()
