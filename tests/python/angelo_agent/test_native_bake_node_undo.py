# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A queued texture set's node maps across Undo or Redo (doc/angelo/long_jobs.rst, "Node maps"; 2.2.0 bake review r6).

Undo restores a node tree with its identifier counter, so a node it recreates may carry the approved node's
identifier: the binding cannot be proven across an Undo or Redo, and a queued job with node maps refuses at its start
(STALE_REVISION, saying why). A job without node maps is not bound to nodes and starts whatever Undo did.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest
from types import SimpleNamespace
from unittest import mock

from pathlib import Path

from angelo_agent import bake_maps_nodes as nodes
from angelo_agent.job_spec import JobRequestError
from package_isolation import stubbed_modules
from test_native_bake_light_node_card import Materials, material, socket

JOB_UI = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent/job_ui.py"


class UndoTests(unittest.TestCase):
    def setUp(self):
        self.generation = [0]   # job_ui.undo_generation: Undo and Redo so far (its handler counts them, below).
        self.enterContext(mock.patch.object(nodes, "_undo_generation", lambda: self.generation[0]))

    def test_a_queued_node_map_refuses_after_undo_or_redo(self):
        paint = material("Paint", "Mask", [socket("Factor", "Fac")])
        bpy = SimpleNamespace(data=SimpleNamespace(materials=Materials(Paint=paint)))
        request = {"node_maps": [{"material": "Paint", "node": "Mask"}]}
        with stubbed_modules({"bpy": bpy}):
            approved = nodes.check_bindings(request, None)
            self.assertEqual(nodes.check_bindings(request, approved), approved)   # Nothing undone.
            self.generation[0] += 1   # An Undo or Redo.
            with self.assertRaises(JobRequestError) as caught:
                nodes.check_bindings(request, approved)
        self.assertEqual(caught.exception.code, "STALE_REVISION")
        self.assertEqual(str(caught.exception), nodes.UNDONE)

    def test_a_set_without_node_maps_is_not_bound_to_undo(self):
        approved = nodes.check_bindings({}, None)
        self.generation[0] += 1
        self.assertEqual(nodes.check_bindings({}, approved), ())


    def test_the_undo_and_redo_handler_counts(self):
        source = JOB_UI.read_text(encoding="utf-8")
        handler = source[source.index("def _undo_post("):]
        self.assertLess(handler.index("_UNDO_GENERATION[0] += 1"), handler.index("from . import job_settings"))
        self.assertIn("bpy.app.handlers.undo_post.append(_undo_post)", source)
        self.assertIn("bpy.app.handlers.redo_post.append(_undo_post)", source)
        self.assertIn("return job_ui.undo_generation()",
                      (JOB_UI.parent / "bake_maps_nodes.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
