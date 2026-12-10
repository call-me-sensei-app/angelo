# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Removing a connection stays possible while another Angelo window holds a chat's file.

2026-12-07: the person added a gateway key and removed it in Preferences > AI Providers, and the removal showed a
traceback: ``ui.execute`` called ``controller.invalidate_runtime`` whose ``self.save()`` met ``JournalLeased``/
``JournalHosted`` (a second Angelo on the same profile had the chat open, the "Another Angelo process has this chat
open" case). The runtime is already invalidated in memory at that point, and the pump's owed save writes it once the
other window lets go, so the removal must not fail on the lease. The shape is pinned here (the method is one call
deep in a Controller, which needs Blender): the save is guarded for both journal refusals and marks the save owed.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
SOURCES = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"


class RemovalGuardTests(unittest.TestCase):
    def method(self):
        tree = ast.parse((SOURCES / "controller.py").read_text(encoding="utf-8"))
        return next(node for node in ast.walk(tree)
                    if isinstance(node, ast.FunctionDef) and node.name == "invalidate_runtime")

    def test_the_removal_save_tolerates_another_windows_lease(self):
        method = self.method()
        caught = set()
        for node in ast.walk(method):
            if not isinstance(node, ast.Try):
                continue
            for handler in node.handlers:
                names = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
                caught.update(name.id for name in names if isinstance(name, ast.Name))
        self.assertEqual(caught, {"JournalHosted", "JournalLeased"})
        source = ast.unparse(method)
        self.assertIn("self.save()", source)
        self.assertIn("_save_owed = True", source, "the next save must know it is owed")

    def test_the_two_refusals_are_imported(self):
        source = (SOURCES / "controller.py").read_text(encoding="utf-8")
        self.assertIn("from .session_journal import JournalHosted", source)
        self.assertIn("from .session_lease import JournalLeased", source)


if __name__ == "__main__":
    unittest.main()
