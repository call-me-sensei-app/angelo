# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No module-level container of the add-on keeps a Window, Area or Region wrapper between calls (doc/angelo/ui_kit.rst,
"Windows and areas").

A ``bpy.types.Window`` has no instance slot: its wrapper is tied to the WindowManager ID, which closing the window
does not free, so a kept wrapper is never invalidated and a later call through it reads a freed window (the review of
6254b053a1c, MUST-2: the empty shelf's tooltip bookkeeping; Fab's Add to scene kept the same). Areas and regions go
with their screen. Keep ``as_pointer()`` and resolve it with ``live_windows.find`` / ``areas`` when used.

Static (AST): a module-level ``{}``/``[]``/``set()``/``dict()``/``list()`` that a function stores a bare ``window``,
``win``, ``area`` or ``region`` name into (an item, a value, an element). A name passed to a call or read for an
attribute is not stored, nor one that only decides a value (a conditional's test, an identity or membership test,
``not``): those keep a bool. A rich comparison (``==``, ``<``) can return its operand, so it is a
store. Exceptions name why the kept wrapper can't outlive what it wraps.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import unittest
from pathlib import Path

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
WRAPPERS = {"window", "win", "area", "region"}
CONTAINERS = ("dict", "list", "set", "defaultdict", "OrderedDict")
# (module, container): why it holds. Each must stay true; a new entry needs the same proof.
EXCEPTIONS = {
    ("top_bar_anchor.py", "_live"): "re-validated before every use: its window by pointer (live_windows.find) and its "
                                    "screen by pointer; a window or screen that changed drops the entry first",
}


def module_containers(tree):
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            if isinstance(value, (ast.Dict, ast.List, ast.Set)) or (
                    isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in CONTAINERS):
                names.update(target.id for target in targets if isinstance(target, ast.Name))
    return names


def bare_wrappers(value):
    parents = {child: node for node in ast.walk(value) for child in ast.iter_child_nodes(node)}

    def kept(node):
        parent = parents.get(node)
        if isinstance(parent, ast.keyword):   # Kept by a container's constructor (dict(window=window)); passed otherwise.
            call = parents.get(parent)
            return isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in CONTAINERS
        if isinstance(parent, (ast.IfExp, ast.If, ast.While)) and parent.test is node:
            return False   # Only its truth is read (``window.session_uid if window else None``): nothing keeps it.
        if isinstance(parent, ast.Compare) and all(isinstance(op, (ast.Is, ast.IsNot, ast.In, ast.NotIn))
                                                   for op in parent.ops):
            return False   # Always a bool; a rich comparison may return its operand.
        if isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Not):
            return False   # A bool.
        return not isinstance(parent, (ast.Attribute, ast.Call))

    return [node.id for node in ast.walk(value) if isinstance(node, ast.Name) and node.id in WRAPPERS and kept(node)]


def stores(path):
    return stores_in(ast.parse(path.read_text(encoding="utf-8")))


def stores_in(tree):
    containers = module_containers(tree)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name) \
                        and target.value.id in containers and bare_wrappers(node.value):
                    found.append((target.value.id, node.lineno))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and isinstance(node.func.value, ast.Name) and node.func.value.id in containers \
                and node.func.attr in ("append", "add", "setdefault", "update", "insert", "extend"):
            if any(bare_wrappers(argument) for argument in (*node.args, *(k.value for k in node.keywords))):
                found.append((node.func.value.id, node.lineno))
    return found


class LiveWrapperTests(unittest.TestCase):
    def test_no_module_level_container_keeps_a_window_area_or_region(self):
        kept = [(path.name, name, line) for path in sorted(ADDON.rglob("*.py")) for name, line in stores(path)
                if (path.name, name) not in EXCEPTIONS]
        self.assertEqual(kept, [], "keep as_pointer() and resolve it with live_windows when used")

    def test_every_exception_still_exists(self):
        for (module, name), _why in EXCEPTIONS.items():
            with self.subTest(module=module):
                self.assertIn(name, [found for found, _line in stores(ADDON / module)])

    def test_the_scan_sees_a_kept_wrapper(self):
        source = "kept = {}\ndef f(window, area):\n    kept[1] = (window, area.as_pointer())\n    kept.update(x=f(window))\n"
        path = Path(self.id().replace(".", "_") + ".py")
        tree = ast.parse(source)
        self.assertEqual(module_containers(tree), {"kept"})
        found = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and bare_wrappers(node.value):
                found.append(node.lineno)
        self.assertEqual(found, [3], "a bare window is kept; a pointer or a call's argument is not")
        del path

    def test_a_wrapper_read_only_as_a_condition_is_not_kept(self):
        source = ("kept = {}\ndef f(window, ok):\n    kept[1] = window.session_uid if window else None\n"
                  "    kept[2] = window if ok else None\n    kept[3] = (window is None, not window)\n")
        self.assertEqual(stores_in(ast.parse(source)), [("kept", 4)])   # The branch that keeps it is still caught.

    def test_the_scan_sees_a_wrapper_kept_by_keyword(self):
        # The tooltip delta review, SHOULD-3: dict(window=window, ...) and update(window=window) are stores too.
        source = ("kept = []\nbox = {}\ndef f(window, area):\n    kept[:] = [dict(window=window, at=area.as_pointer())]\n"
                  "    box.update(area=area)\n    kept.append(g(window=window))\n")
        self.assertEqual(stores_in(ast.parse(source)), [("kept", 4), ("box", 5)])

    def test_a_value_the_wrapper_only_decides_is_not_a_kept_wrapper(self):
        # engine_link._begin: window=window.as_pointer() if window else None keeps a pointer or None.
        source = ("box = {}\ndef f(window, area):\n    box.update(at=window.as_pointer() if window else None)\n"
                  "    box[1] = window is None\n    box[2] = not area\n    box[3] = area if area else None\n"
                  "    box[4] = None if window else window\n    box[5] = window in box\n    box[6] = window == area\n")
        self.assertEqual(stores_in(ast.parse(source)), [("box", 6), ("box", 7), ("box", 9)],
                         "a branch keeps the wrapper itself, and a rich comparison may return it")


if __name__ == "__main__":
    unittest.main()
