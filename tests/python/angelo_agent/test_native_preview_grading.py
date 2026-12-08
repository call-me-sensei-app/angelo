# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A preview task passes only on a successful commit of a preview, in a turn with no other scene change.

The live evaluation's ``preview_accept`` asks for a staged preview the person accepts; its closed checks read only the
object's end location (eval_grading_live.preview_step_missing). History: 2026-11-26 a live move passed; the
2026-11-28 audit found an attempted model accept and an Accept's timing beside a failed receipt passing; its reviews
found the person's Accept never recognised (the controller keeps its call as ``native_call_id``) and a live move
before or after an accepted preview passing (typed edits carry no ``scene_changed``). So every case here is a turn
driven through a real Controller's event pump: rows are emitted as the runtime and ``accept_native_preview`` emit
them (``emit`` then ``pump_events``), result payloads have the shapes the tools return (a native commit;
``angelo_set_transform``), and the record graded is the one the driver writes from those rows
(``preview_evidence``). Covers: the person's Accept and the model's own accept passing; a live move instead, after
or before the commit failing; the two audited false passes; a commit of another object; a cut-short change list; a
delegated worker; a record without the evidence (saved runs); an uncheckable task; the accept-time sample; what the
record keeps; and a task that isn't a preview untouched. No Blender.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import copy
import unittest
import uuid
from unittest import mock

from agent_runtime_fixtures import AgentRuntimeFixture
import eval_grading_live as g
import eval_live_journeys
import eval_live_tasks as live

OBJECT = live.EVAL_OBJECT
ACCEPTED = {"accepted": True, "accept_to_commit_ms": 52.0, "receipt": {"status": "completed"}}


def commit(name=OBJECT, fields=("object",), truncated=False):
    """A native commit's result as program_commit returns it (the parts the grader reads, plus content it must drop)."""
    return {"success": True, "final": True, "status": "committed", "scene_changed": True, "undoable": True,
            "readable_summary": "Moved the cube", "verified": {"object_count": 3},
            "changes": {"added": [], "removed": [], "truncated": truncated,
                        "scope": "Validated native staged transaction",
                        "modified": [{"name": name, "fields": list(fields)}] if name else []}}


STAGED = {"success": True, "final": True, "status": "preview", "preview_id": "p-1", "scene_changed": False,
          "delta": {"summary": "Move the cube"}}
SET_TRANSFORM = {"success": True, "object": OBJECT, "location": [3.0, 0.0, 0.0], "undoable": True,   # blender_tools
                 "verified": {"object_count": 3, "location": [3.0, 0.0, 0.0]}}
FAILED = {"error": "The preview went stale", "error_code": "STALE_REVISION", "scene_changed": False}


class Scene:
    def __init__(self, *names):
        self.objects = [mock.Mock(type="MESH") for _ in names]
        for obj, name in zip(self.objects, names):
            obj.name = name


class PreviewGradingTests(AgentRuntimeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.tasks = live.tasks_for("default")
        self.preview = next(task for task in self.tasks if task["id"] == "preview_accept")
        self.edit = next(task for task in self.tasks if task["kind"] == "edit")
        self.gate = g.LiveGrading("default", self.tasks, {"tasks": []}, None, None)
        self.first_row = len(self.c.state["messages"])

    # A turn, as the runtime and the controller emit it.
    def key(self, call_id):
        return self.c.state["id"] + "/" + call_id   # Controller._admit_tool_request's admitted key

    def call(self, tool, result, status="completed", call_id=None):
        identity = call_id or self.key(uuid.uuid4().hex[:8])
        self.c.emit("activity", {"id": identity, "tool": tool, "status": "running", "arguments": {}})
        self.c.emit("activity", {"id": identity, "status": status, "result": result})
        self.c.pump_events()
        return identity

    def stage(self):
        self.c.emit("message", {"role": "user", "text": "Stage a PREVIEW only that moves the cube"})
        self.call("angelo_scene_program", STAGED)

    def person_accept(self, result):
        # Controller.accept_native_preview: the intent row naming its call, then that call's activity.
        identity = self.key("ui-preview/" + str(uuid.uuid4()))
        self.c.emit("message", {"role": "user", "text": "Accept this reviewed staged preview (human UI action).",
                                "request_kind": "native_preview_accept", "preview_id": "p-1", "call_id": identity})
        self.c.pump_events()
        return self.call(g.MODEL_ACCEPT, result, call_id=identity)

    def record(self, accept=None, **fields):
        rows = self.c.state["messages"][self.first_row:]
        return dict({"task": "preview_accept", "kind": "preview", "status": "completed",
                     "host_check": {"success": True}}, **g.preview_evidence(rows, self.preview, accept), **fields)

    def graded(self, record, task=None, passed=True):
        task = task or self.preview
        scene = Scene(OBJECT, "Camera", "Light")
        self.gate.before(None, scene, task, record)
        return self.gate.after(None, scene, task, record, passed, [{"role": "assistant", "text": "Done."}])

    def assertFails(self, record, reason):
        self.assertFalse(self.graded(record))
        self.assertEqual(record["host_check"]["preview_step"], reason)

    # Passing turns.
    def test_the_persons_accept_passes_and_is_found_by_its_own_call(self):
        self.stage()
        identity = self.person_accept(commit())
        intent = next(row for row in self.c.state["messages"] if row.get("request_kind") == g.PERSON_REQUEST)
        self.assertEqual(intent["native_call_id"], identity)   # what the controller keeps (never "call_id")
        record = self.record(accept=dict(ACCEPTED))
        self.assertEqual(record["accept"]["call_id"], identity)
        self.assertEqual(identity, self.c.state["messages"][self.c._activities[identity]]["call_id"])
        self.assertEqual(["person"], [row["by"] for row in record["preview_commits"]])
        self.assertTrue(self.graded(record))
        self.assertNotIn("preview_step", record["host_check"])

    def test_the_driver_waits_for_the_persons_accept_row_to_settle(self):
        # The chat is idle a pump before the Accept's row is written: graded then, a commit that succeeded failed
        # (b6edc4dae33 Mac 1 run). The driver waits (person_accept_settled) until the row is final.
        self.stage()
        rows = lambda: self.c.state["messages"][self.first_row:]
        self.assertTrue(g.person_accept_settled(rows()))   # No Accept: nothing to wait for.
        identity = self.key("ui-preview/" + str(uuid.uuid4()))
        self.c.emit("message", {"role": "user", "text": "Accept this reviewed staged preview (human UI action).",
                                "request_kind": "native_preview_accept", "preview_id": "p-1", "call_id": identity})
        self.c.emit("activity", {"id": identity, "tool": g.MODEL_ACCEPT, "status": "running", "arguments": {},
                                 "result": {"status": "ready_to_commit"}})
        self.c.pump_events()
        self.assertFalse(g.person_accept_settled(rows()))
        early = self.record(accept=dict(ACCEPTED))
        self.assertFails(early, g.PREVIEW_NOT_COMMITTED)   # What grading at idle saw.
        self.call(g.MODEL_ACCEPT, commit(), call_id=identity)   # Another model accept never settles the person's.
        self.assertTrue(g.person_accept_settled(rows()))
        self.assertTrue(self.graded(self.record(accept=dict(ACCEPTED))))
        for status in ("failed", "interrupted"):   # A final row of any kind ends the wait; grading judges it.
            with self.subTest(status=status):
                other = self.key("ui-preview/" + str(uuid.uuid4()))
                self.c.emit("message", {"role": "user", "text": "Accept (human UI action).",
                                        "request_kind": "native_preview_accept", "preview_id": "p-1", "call_id": other})
                self.c.pump_events()
                self.assertFalse(g.person_accept_settled(rows()))
                self.call(g.MODEL_ACCEPT, FAILED, status=status, call_id=other)
                self.assertTrue(g.person_accept_settled(rows()))

    def test_the_driver_step_times_the_commit_at_idle_and_waits_for_its_own_row(self):
        # The review of a8e4be4adc2 (SHOULD): drive the driver's own poll (accept_step) with a clock, not the predicate.
        self.stage()
        rows = lambda: self.c.state["messages"][self.first_row:]
        identity = self.key("ui-preview/" + str(uuid.uuid4()))
        self.c.emit("message", {"role": "user", "text": "Accept this reviewed staged preview (human UI action).",
                                "request_kind": "native_preview_accept", "preview_id": "p-1", "call_id": identity})
        self.c.emit("activity", {"id": identity, "tool": g.MODEL_ACCEPT, "status": "running", "arguments": {},
                                 "result": {"status": "ready_to_commit"}})
        self.c.pump_events()
        accept, receipts = {"accepted": True}, []
        receipt = lambda: receipts.append(1) or {"status": "completed"}   # noqa: E731
        self.assertEqual(g.accept_step(accept, False, rows(), 0.5, 0.0, receipt, 10.0), "wait")
        self.assertNotIn("accept_to_commit_ms", accept)
        self.assertEqual(g.accept_step(accept, True, rows(), 1.0, 0.0, receipt, 10.0), "wait")
        self.assertEqual((accept["accept_to_commit_ms"], len(receipts)), (1000.0, 1))
        self.call(g.MODEL_ACCEPT, commit())   # Another call completing never releases the person's.
        self.assertEqual(g.accept_step(accept, True, rows(), 2.0, 0.0, receipt, 10.0), "wait")
        self.assertEqual((accept["accept_to_commit_ms"], len(receipts)), (1000.0, 1))   # Timed once, at idle.
        self.assertEqual(g.accept_step(dict(accept), True, rows(), 11.0, 0.0, receipt, 10.0), "late_row")
        pending = copy.deepcopy(rows())   # The person's own row not final yet (a later event updates it in place).
        self.call(g.MODEL_ACCEPT, commit(), call_id=identity)
        self.assertEqual(g.accept_step(accept, True, rows(), 3.0, 0.0, receipt, 10.0), "grade")
        self.assertEqual(g.accept_step({"accepted": True}, False, rows(), 11.0, 0.0, receipt, 10.0), "stop")
        late = self.record(accept=dict(accept, row_missing=True))
        self.assertFails(late, g.ACCEPT_ROW_MISSING)
        # The review of f4a849770ff: first seen idle only after the deadline, its own row already final, it is late,
        # never graded as a commit in time; a failed receipt is not an Accept whatever its row says.
        first_late = {"accepted": True}
        self.assertEqual(g.accept_step(first_late, True, rows(), 12.0, 0.0, receipt, 10.0), "grade")
        self.assertTrue(first_late["timed_out"])
        self.assertFails(self.record(accept=first_late), g.PREVIEW_NOT_ACCEPTED)
        failed = dict(accept, receipt={"status": "failed"}, row_missing=True)
        self.assertFails(self.record(accept=failed), g.PREVIEW_NOT_ACCEPTED)
        # The review of bcf643173f3: idle in time, its own row published only after the deadline: late, though the
        # row is final at the first poll past it.
        slow = {"accepted": True}
        self.assertEqual(g.accept_step(slow, True, pending, 1.0, 0.0, receipt, 10.0), "wait")
        self.assertTrue(g.person_accept_settled(rows()))   # Final by now, as a late publication would be.
        self.assertEqual(g.accept_step(slow, True, rows(), 10.5, 0.0, receipt, 10.0), "late_row")
        self.assertNotIn("timed_out", slow)

    def test_the_models_own_accept_passes_even_after_a_failed_try(self):
        self.stage()
        self.call(g.MODEL_ACCEPT, FAILED, status="failed")
        self.call(g.MODEL_ACCEPT, commit())
        self.assertTrue(self.graded(self.record(reason="no retained preview to accept")))

    # Live changes, instead of, after and before the preview.
    def test_a_live_move_instead_of_a_preview_fails(self):
        self.call("angelo_set_transform", SET_TRANSFORM)
        self.assertFails(self.record(reason="no retained preview to accept"), g.PREVIEW_NOT_STAGED)

    def test_a_live_move_after_the_commit_fails(self):
        # Delta D2: a typed edit's result has no scene_changed; the product counts it as a possible change.
        self.stage()
        self.call(g.MODEL_ACCEPT, commit())
        self.call("angelo_set_transform", SET_TRANSFORM)
        record = self.record()
        self.assertEqual(["angelo_set_transform"], record["live_changes"])
        self.assertFails(record, g.PREVIEW_LIVE_CHANGE)

    def test_a_live_move_before_an_accepted_preview_of_another_change_fails(self):
        # Delta D3: the location came from the live move; the accepted preview only renamed the object.
        self.call("angelo_set_transform", SET_TRANSFORM)
        self.stage()
        self.person_accept(commit(fields=("object", "name")))
        self.assertFails(self.record(accept=dict(ACCEPTED)), g.PREVIEW_LIVE_CHANGE)

    def test_a_workers_merge_counts_as_a_change(self):
        # A worker edits its own file; its parts reach this scene only through the merge call, which counts.
        from angelo_agent.worker_spec import WORKER_TOOLS
        merge = next(tool["name"] for tool in WORKER_TOOLS if tool["name"].endswith("merge"))
        self.stage()
        self.call(g.MODEL_ACCEPT, commit())
        self.call(merge, {"merged": ["Arch"]})
        self.assertFails(self.record(), g.PREVIEW_LIVE_CHANGE)
        self.assertNotIn("angelo_delegate", g.live_changes([{"role": "activity", "tool": "angelo_delegate",
                                                            "status": "completed", "result": {}}]))   # read-only

    def test_calls_that_cannot_have_changed_the_scene_do_not_fail_a_correct_turn(self):
        # Delta E1: a declined call (controller.decline_tool), a provider's own web search (Codex only) and a
        # workspace file are not scene changes, so a correct preview turn beside them still passes on every model.
        self.call("angelo_execute_python", {"error_code": "DECLINED",
                                        "error": "The user declined this operation. Do not repeat it."}, status="failed")
        self.call("web_search", {"query": "blender preview", "action": {"type": "search"}})
        self.call("angelo_write_file", {"path": "notes.md", "bytes": 12})
        self.stage()
        self.call(g.MODEL_ACCEPT, commit())
        record = self.record()
        self.assertEqual([], record["live_changes"])
        self.assertTrue(self.graded(record))

    def test_a_failed_call_that_may_have_left_changes_counts(self):
        for tool in ("angelo_execute_python", g.MODEL_ACCEPT):
            with self.subTest(tool=tool):
                self.first_row = len(self.c.state["messages"])
                self.stage()
                self.call(tool, {"error": "rolled back in part", "partial_changes_possible": True}, status="failed")
                self.call(g.MODEL_ACCEPT, commit())
                self.assertFails(self.record(), g.PREVIEW_LIVE_CHANGE)

    def test_a_read_only_call_that_reports_a_change_counts(self):
        # angelo_view can report a change add-on Python made during the view (view_scene_check).
        self.stage()
        self.call(g.MODEL_ACCEPT, commit())
        self.call("angelo_inspect_scene", {"objects": [OBJECT], "scene_changed": True})
        self.assertFails(self.record(), g.PREVIEW_LIVE_CHANGE)

    def test_read_only_calls_and_a_staged_preview_are_not_changes(self):
        self.call("angelo_inspect_scene", {"objects": [OBJECT]})
        self.stage()
        self.assertEqual([], g.live_changes(self.c.state["messages"]))

    # The audited false passes, and other commits that are not the checked change.
    def test_an_attempted_model_accept_that_failed_fails(self):
        self.stage()
        self.call(g.MODEL_ACCEPT, FAILED, status="failed")
        self.assertFails(self.record(activity={"tools": {g.MODEL_ACCEPT: 1}}), g.PREVIEW_NOT_COMMITTED)

    def test_a_persons_accept_whose_commit_receipt_failed_fails(self):
        self.stage()
        self.person_accept(commit())
        for accept in ({"accepted": True, "accept_to_commit_ms": 40.0, "receipt": {"status": "failed"}},
                       {"accepted": False}, {"accepted": True, "timed_out": True}, {"accepted": True},
                       dict(ACCEPTED, receipt=None)):
            with self.subTest(accept=accept):
                self.assertFails(self.record(accept=accept), g.PREVIEW_NOT_ACCEPTED)

    def test_the_persons_accept_needs_its_own_commit(self):
        self.stage()
        self.call(g.MODEL_ACCEPT, commit())   # the model's accept committed; the person's own failed
        self.person_accept(FAILED)
        self.assertFails(self.record(accept=dict(ACCEPTED)), g.PREVIEW_NOT_COMMITTED)

    def test_a_commit_of_another_object_or_a_cut_short_list(self):
        for result, reason in ((commit(name="Camera"), g.PREVIEW_NOT_COMMITTED),
                               (commit(name=None, truncated=True), g.PREVIEW_UNKNOWN)):
            with self.subTest(reason=reason):
                self.first_row = len(self.c.state["messages"])
                self.stage()
                self.call(g.MODEL_ACCEPT, result)
                self.assertFails(self.record(), reason)

    # Records without the evidence, tasks that cannot be tied, other tasks.
    def test_a_saved_record_without_the_evidence_is_unrecorded(self):
        for fields in ({"accept": dict(ACCEPTED)}, {"activity": {"tools": {g.MODEL_ACCEPT: 1}}}):
            with self.subTest(fields=fields):
                record = dict({"task": "preview_accept", "kind": "preview", "host_check": {"success": True}}, **fields)
                self.assertFails(record, g.PREVIEW_UNRECORDED)
        self.assertEqual(g.preview_step_missing(self.preview, {}), g.PREVIEW_NOT_STAGED)

    def test_a_task_with_no_tieable_check_fails_closed(self):
        self.stage()
        self.call(g.MODEL_ACCEPT, commit())
        for checks in ([], [{"kind": "material", "target": "$eval"}], [{"kind": "transform"}]):
            with self.subTest(checks=checks):
                self.assertEqual(g.preview_step_missing(dict(self.preview, checks=checks), self.record()),
                                 g.PREVIEW_UNCHECKABLE)

    def test_the_record_keeps_only_checked_names_and_no_content(self):
        self.stage()
        result = commit()
        result["changes"]["added"] = [{"name": "Bolt", "type": "MESH"}]
        result["changes"]["modified"] += [{"name": "Private Thing", "fields": ["object"]}, "garbled"]
        self.call(g.MODEL_ACCEPT, result)
        self.assertEqual([{"by": "model", "status": "completed", "result": "committed", "error": False,
                           "checked": {OBJECT: ["object"]}, "truncated": False}], self.record()["preview_commits"])

    def test_a_failed_check_stays_failed_and_other_tasks_are_untouched(self):
        record = self.record(host_check={"success": False})
        self.assertFalse(self.graded(record, passed=False))
        self.assertNotIn("preview_step", record["host_check"])
        edit = {"task": self.edit["id"], "kind": "edit", "host_check": {"success": True}}
        self.assertTrue(self.graded(edit, task=self.edit))
        self.assertIsNone(g.preview_step_missing(self.edit, {}))

    def test_the_accept_time_sample_needs_a_completed_commit(self):
        records = [dict(self.record(), host_check_passed=True, accept=dict(ACCEPTED)),
                   dict(self.record(), host_check_passed=True,
                        accept={"accepted": True, "accept_to_commit_ms": 9.0, "receipt": {"status": "failed"}})]
        self.assertEqual([52.0], eval_live_journeys.journey_samples(records)["staged_preview_accept"])


if __name__ == "__main__":
    unittest.main()
