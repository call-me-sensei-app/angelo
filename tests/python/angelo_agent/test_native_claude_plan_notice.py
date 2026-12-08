# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Claude's typed-plan closing messages, driven by native tool receipts."""

import suite_isolation  # noqa: F401

import unittest
from unittest.mock import Mock

from claude_protocol_fixtures import host
from angelo_agent import codex_plan, plan_notice
from angelo_agent.plan_validation import EMPTY_PLAN
from angelo_agent.providers import ClaudeProvider
from angelo_agent.ui_text import notice


INSPECT = "angelo_inspect_scene"
EXPORT = "angelo_engine_export"
SCRIPT = "angelo_execute_python"
BATCH = "angelo_apply_batch"
OBSERVATION = {"scene": "Workshop", "object_count": 1, "objects": [{"name": "Table", "type": "MESH"}]}
EMPTY = {"reply": "", "operations": [], "verify": False, "problem": EMPTY_PLAN}


class ClaudePlanNoticeTests(unittest.TestCase):
    def run_plan(self, operations, receipts, *continuation):
        context = host()
        provider = ClaudeProvider(context, {})
        provider._turn = Mock(side_effect=[
            {"reply": "", "operations": operations, "verify": bool(continuation)}, *continuation])
        provider._native_call = Mock(side_effect=lambda name, _arguments, *, owner: receipts[name])
        self.assertEqual(provider.run(None, "Run the plan", observation={}), "completed")
        self.assertEqual(provider._turn.call_count, 1 + len(continuation))
        calls = [call.args[0] for call in provider._native_call.call_args_list]
        rows = [row for kind, row in context.events if kind == "message" and row["role"] == "system"]
        return calls, rows

    def test_read_and_export_end_with_the_neutral_notice(self):
        # FX-1: an export that changed nothing never ends "Changes applied". base-gui's plan_notice judges the plan by
        # its receipts, so a read and an export end with the neutral notice, which claims nothing and promises no Undo
        # (coordinator ruling on the L1 merge: the earlier "no notice" gate is not carried).
        operations = [
            {"tool": INSPECT, "arguments": {}},
            {"tool": EXPORT, "arguments": {"target": "GODOT", "format": "GLB", "output": "engine/table.glb"}},
        ]
        receipts = {INSPECT: OBSERVATION, EXPORT: {
            "target": "GODOT", "format": "GLB", "published": True, "output": "engine/table.glb",
            "verified": True, "verdict": "clean", "bytes": 1024, "exported_objects": 1,
            "preflight": {"rules": []}, "readback": {"rules": [], "importer": "GLTF", "clips": [], "ms": 5.0},
        }}
        for continuation in ((), (EMPTY,)):
            with self.subTest(continuation=continuation):
                calls, rows = self.run_plan(operations, receipts, *continuation)
                self.assertEqual(calls, [INSPECT, EXPORT] + ([INSPECT] if continuation else []))
                self.assertEqual(rows, [dict(notice(plan_notice.FINISHED), role="system")])

    def test_script_receipts_determine_the_notice_at_both_endings(self):
        operation = {"tool": SCRIPT, "arguments": {
            "description": "Set the worktable height",
            "code": 'bpy.data.objects["Table"].location.z = 1.0',
        }}
        # base-gui's plan_notice (reviews 10 and 13): never "scene unchanged", so an unchanged script ends "Done".
        for changed, wanted in ((True, codex_plan.NOT_CERTIFIED), (False, plan_notice.FINISHED)):
            receipt = {"success": True, "scene_changed": changed, "undoable": True, "output": "",
                       "verified": {"scene": "Workshop", "object_count": 1}}
            for continuation in ((), (EMPTY,)):
                with self.subTest(changed=changed, continuation=continuation):
                    calls, rows = self.run_plan([operation], {SCRIPT: receipt, INSPECT: OBSERVATION}, *continuation)
                    self.assertEqual(calls, [SCRIPT] + ([INSPECT] if continuation else []))
                    self.assertEqual(rows, [dict(notice(wanted), role="system")])

    def test_a_batch_receipt_without_operations_still_completes(self):
        cube = {"tool": "angelo_create_cube", "arguments": {"name": "Plinth", "size": 1, "location": [0, 0, 0]}}
        # A successful receipt without per-operation details, as used by the provider's view-budget fixtures.
        receipts = {BATCH: {"success": True}, INSPECT: OBSERVATION}
        for continuation in ((), (EMPTY,)):
            with self.subTest(continuation=continuation):
                calls, rows = self.run_plan([cube], receipts, *continuation)
                self.assertEqual(calls, [BATCH] + ([INSPECT] if continuation else []))
                # A batch is judged by its own receipt (base-gui review 7): one that supplies no proof of a change
                # ends "Done".
                self.assertEqual(rows, [dict(notice(plan_notice.FINISHED), role="system")])


if __name__ == "__main__":
    unittest.main()
