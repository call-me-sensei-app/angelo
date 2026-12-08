# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Source-level guard: AI Motion never names an ID by its address.

Blender hands a freed ID's address to the next one it makes (on Linux 49 of 50 times in the 2.2.0 freeze triage), so
an address held across a slice, a timer, an Undo, a file load, or even a frame change inside one read (whose handlers
may free an object and make another) can name another ID than the one it was taken from: ownership by
``as_pointer()`` read a job's new action as an old one and left it behind after a failed control-rig job (2.2.0 freeze,
motion_control_transfer: the proxy's action freed, then the transfer's made at its address). AI Motion names IDs by
``ID.session_uid`` (never reused in a process; also cheaper to read: 84 ns against 174 ns for ``as_pointer()``,
Linux, 12-02) or a handle that is never reused (an action slot's ``handle``), and compares non-ID data (an action's
layers) by RNA equality.

The Blender checks (test_blender_motion_identity) see the defect only when the allocator happens to reuse an address,
which it may or may not do on a run (they report "inconclusive" when it didn't). This check doesn't depend on it, and
doesn't try to infer where an address flows (an analysis that always has another shape to miss, and an allow-list of
"per-read" uses that turned out not to be: the reviews of dee96e028a1, bac5f178d14 and 082797e079e): no AI Motion
module (``motion_*``, ``job_motion*``, ``rig_pose_write``) mentions ``as_pointer`` at all, as a call, a bound method,
or a name looked up by string.

Run: python3 -m unittest test_native_motion_identity (host Python, no Blender).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import unittest
from pathlib import Path

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"


def motion_modules():
    names = sorted(p.name for p in ADDON.glob("*.py")
                   if p.name.startswith(("motion_", "job_motion")) or p.name == "rig_pose_write.py")
    return [ADDON / n for n in names]


def addresses(source):
    """Lines that reach ``as_pointer``: an attribute of that name (called or bound) or the name as a string."""
    return sorted({node.lineno for node in ast.walk(ast.parse(source))
                   if isinstance(node, ast.Attribute) and node.attr == "as_pointer"
                   or isinstance(node, ast.Constant) and isinstance(node.value, str) and "as_pointer" in node.value})


class MotionIdentity(unittest.TestCase):
    def test_the_modules_are_found(self):
        names = {p.name for p in motion_modules()}
        self.assertGreater(len(names), 20, names)   # The scan reads AI Motion, not an empty folder.
        for name in ("motion_workspace.py", "motion_job_safety.py", "motion_facts.py", "rig_pose_write.py"):
            self.assertIn(name, names)

    def test_no_id_is_named_by_its_address(self):
        found = {p.name: lines for p in motion_modules() if (lines := addresses(p.read_text(encoding="utf-8")))}
        self.assertEqual(found, {}, "Blender reuses a freed ID's address: name an ID by ID.session_uid (or a "
                                    "never-reused handle), compare non-ID data by RNA equality, never as_pointer()")


class TheScan(unittest.TestCase):
    def test_every_way_to_reach_it_is_found(self):
        cases = {
            "call": "def f(a):\n    return a.as_pointer()\n",
            "bound method": "def f(a):\n    p = a.as_pointer\n    return p()\n",
            "getattr": "def f(a):\n    return getattr(a, 'as_pointer')()\n",
            "default argument": "def f(a, k=None):\n    def g(b, key=a.as_pointer()):\n        return key\n    return g\n",
            "generator lambda": "def f(objs):\n    return (lambda: (yield objs[0].as_pointer()))\n",
            "module level": "import bpy\nX = bpy.data.objects[0].as_pointer()\n",
        }
        for label, source in cases.items():
            self.assertTrue(addresses(source), label)

    def test_session_uid_and_equality_pass(self):
        self.assertEqual(addresses("def f(a, b):\n    return a.session_uid, a == b\n"), [])


if __name__ == "__main__":
    unittest.main()
