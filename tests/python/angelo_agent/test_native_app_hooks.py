# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Handler and timer registration is idempotent (``app_hooks``): register twice, it runs once; a reloaded module's
copy replaces the old one; unregister removes every copy, twice or before any register is a no-op. 2.2.0 final audit:
flow_capture, flow_host and motion_workspace appended without a check (or checked identity, which a reload defeats).

* the helper on stand-in handler lists (and a timer's quiet removal), a reload made as ``importlib.reload`` makes it (the same file run
  again), and another add-on's handler of the same name left alone;
* the three modules register and unregister through it (their source);
* a ratchet: the add-on's plain ``bpy.app.handlers.<list>.append(...)`` calls never grow (``UNGUARDED``): new code
  registers through ``app_hooks``. The 51 left (2.2.0 final audit) are either a one-shot child script's
  (render_child, video_encode_child, headless_main: registered once per process) or registered from one
  ``register`` call and removed by identity in that module's ``unregister``, so reload, re-entry, File > Open and a
  repeated enable leave one copy; only an enable that raised part way through ``register`` (which Blender does not
  unregister) could append a second. They move to ``app_hooks`` in 2.3.0.

Run: python3 -m unittest test_native_app_hooks (host Python, no Blender).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import app_hooks  # noqa: E402

UNGUARDED = 51   # 2.2.0 final audit: 53, less flow_capture's and flow_host's (motion_workspace's was guarded).


def defined(source, name, filename):
    """A function ``name`` from ``source`` compiled as ``filename``: run again, the same file reloaded."""
    namespace = {}
    exec(compile(source, filename, "exec"), namespace)
    return namespace[name]


class Timers:
    def __init__(self):
        self.registered = []

    def is_registered(self, callback):
        return callback in self.registered

    def register(self, callback, **_options):
        self.registered.append(callback)   # As Blender's: a second registration of one function is kept beside it.

    def unregister(self, callback):
        self.registered.remove(callback)


class Helper(unittest.TestCase):
    SOURCE = "def sweep(*args):\n    return 'swept'\n"

    def setUp(self):
        folder = Path(tempfile.mkdtemp())
        self.file = str(folder / "module.py")
        self.other = str(folder / "other_addon.py")

    def test_registering_twice_keeps_one(self):
        handlers, sweep = [], defined(self.SOURCE, "sweep", self.file)
        app_hooks.add_handler(handlers, sweep)
        app_hooks.add_handler(handlers, sweep)
        self.assertEqual(handlers, [sweep])

    def test_a_reloaded_copy_replaces_the_old_and_unregister_removes_every_copy(self):
        handlers, old = [], defined(self.SOURCE, "sweep", self.file)
        handlers.append(old)   # As a module registered before this helper existed, then reloaded.
        new = defined(self.SOURCE, "sweep", self.file)
        self.assertIsNot(old, new)
        app_hooks.add_handler(handlers, new)
        self.assertEqual(handlers, [new])
        handlers.append(old)   # Both somehow present: unregister leaves none.
        app_hooks.remove_handler(handlers, new)
        self.assertEqual(handlers, [])
        app_hooks.remove_handler(handlers, new)   # Twice, or before any register: nothing.

    def test_another_addons_handler_of_the_same_name_is_left_alone(self):
        handlers = [defined(self.SOURCE, "sweep", self.other)]
        ours = defined(self.SOURCE, "sweep", self.file)
        app_hooks.add_handler(handlers, ours)
        app_hooks.remove_handler(handlers, ours)
        self.assertEqual(len(handlers), 1)

    def test_a_timer_is_unregistered_quietly(self):
        timers, pump = Timers(), defined(self.SOURCE, "sweep", self.file)
        timers.register(pump)
        timers.register(pump)
        app_hooks.remove_timer(timers, pump)   # Every registration of it.
        app_hooks.remove_timer(timers, pump)   # Twice, or never registered: nothing.
        self.assertEqual(timers.registered, [])


def unguarded_appends():
    """``bpy.app.handlers.<list>.append(...)`` calls with no membership test in the two lines before them."""
    found = []
    for path in sorted(ADDON.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        lines = source.splitlines()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "append" \
                    and "handlers." in ast.unparse(node.func.value):
                before = "\n".join(lines[max(0, node.lineno - 3):node.lineno])
                if " not in " not in before:
                    found.append("%s:%d" % (path.name, node.lineno))
    return found


class Sources(unittest.TestCase):
    def test_the_audited_modules_register_through_app_hooks(self):
        for name in ("flow_capture.py", "flow_host.py", "motion_workspace.py"):
            tree = ast.parse((ADDON / name).read_text(encoding="utf-8"))
            for function in ("register", "unregister"):
                body = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == function)
                text = ast.unparse(body)
                with self.subTest(module=name, function=function):
                    self.assertIn("app_hooks.", text)
                    self.assertNotIn("handlers.append", text.replace("app_hooks.", ""))
                    self.assertNotRegex(text, r"handlers\.\w+\.append\(")

    def test_flows_whole_lifecycle_runs_once(self):
        """flow_host.register registers Flow's node classes too: a second call would register them again (Blender
        refuses), so register and unregister each run once per pairing (``_registered``)."""
        tree = ast.parse((ADDON / "flow_host.py").read_text(encoding="utf-8"))
        for name in ("register", "unregister"):
            body = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name).body
            guard = next(node for node in body if isinstance(node, ast.If))
            with self.subTest(function=name):
                self.assertIn("_registered[0] is", ast.unparse(guard.test))
                self.assertIsInstance(guard.body[0], ast.Return)
                self.assertLess(body.index(guard), 2)   # Before anything registers or unregisters.

    def test_unguarded_handler_appends_never_grow(self):
        found = unguarded_appends()
        self.assertLessEqual(len(found), UNGUARDED, "register through app_hooks.add_handler (idempotent): %s" % found)


if __name__ == "__main__":
    unittest.main()
