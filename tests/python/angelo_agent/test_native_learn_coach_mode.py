# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive Step-by-Step Guided Coach Mode, Director->Manual transition, and Preview-Accept Learn card retention.

No Blender binary required; exercises the real Controller, turn_context, context_ledger, approval_note,
coach_controls, learn_option, and director_layout against clean fakes.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import copy
import json
import sys
import tempfile
import types
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

import angelo_guard_twin  # noqa: E402
from angelo_agent import approval_note, coach_controls, context_ledger, learn_cards, learn_option  # noqa: E402
from angelo_agent.chat_settings import clean_options  # noqa: E402
from angelo_agent.controller import Controller, ToolDispatchBudget  # noqa: E402
from angelo_agent.tool_specs import READ_ONLY_TOOLS  # noqa: E402


class FakeExecutor:
    def __init__(self):
        self.executed = []
        self.window = None

    def supports_native_job(self, name):
        return name in {"angelo_scene_program", "angelo_apply_recipe", "angelo_accept_preview"}

    def precondition(self, name, arguments):
        return ("pre", name)

    def execute(self, name, arguments):
        self.executed.append((name, arguments))
        return {"ok": True, "tool": name}


class CoachReadOnlyEnforcementTests(unittest.TestCase):
    def setUp(self):
        angelo_guard_twin.reset()
        learn_option.reset()
        self.addCleanup(learn_option.reset)
        self.addCleanup(angelo_guard_twin.reset)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.c = Controller(self.folder.name)
        self.addCleanup(self.c.close)
        self.c.set_document(("coach-doc", 1))
        self.c.busy, self.c.cancelled = True, False
        self.c._begin_metrics()
        self.executor = FakeExecutor()

    def _run_tool(self, call_id, name, arguments):
        replies = []
        self.c.request_tool(call_id, name, arguments, replies.append)
        self.c.pump_tools(
            self.executor, self.c.document,
            apply_mutation=lambda call: self.c.execute_tool(call, self.executor, self.c.document),
            budget=ToolDispatchBudget(seconds=60),
        )
        self.c.pump_events()
        return replies

    def test_mutating_tools_are_refused_during_coach_mode_without_altering_saved_approval(self):
        angelo_guard_twin.harness(self.c.set_options, approval="AUTO_BOUNDED")
        learn_option.set_mode(self.c, learn_option.MODE_COACH, persist=False)
        # Saved approval preference stays AUTO_BOUNDED while Coach Mode enforces read-only.
        self.assertEqual(clean_options(self.c.state["options"])["approval"], "AUTO_BOUNDED")
        self.assertTrue(coach_controls.is_read_only(self.c))

        mutations = [
            ("m-cube", "angelo_create_cube", {"name": "Cube", "size": 1.0, "location": [0, 0, 0]}),
            ("m-xform", "angelo_set_transform", {"object": "Cube", "location": [1, 0, 0]}),
            ("m-py", "angelo_execute_python", {"description": "Edit cube", "code": "result = 1"}),
            ("m-prog", "angelo_scene_program", {"mode": "APPLY", "operations": [
                {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}]}),
            ("m-ws", "angelo_set_workspace_mode", {"mode": "DIRECTOR"}),
        ]
        for cid, name, args in mutations:
            with self.subTest(tool=name):
                replies = self._run_tool(cid, name, args)
                self.assertEqual(len(replies), 1)
                self.assertEqual(replies[0]["error_code"], "READ_ONLY")
                self.assertIn("Coach Mode", replies[0]["error"])
                self.assertIn("angelo_coach_guide", replies[0]["error"])
        self.assertEqual(self.executor.executed, [])

        # Leaving Coach Mode immediately restores the saved AUTO_BOUNDED approval mode.
        learn_option.set_mode(self.c, learn_option.MODE_OFF, persist=False)
        self.assertFalse(coach_controls.is_read_only(self.c))
        self.assertEqual(clean_options(self.c.state["options"])["approval"], "AUTO_BOUNDED")

    def test_read_only_tools_and_coach_guide_are_allowed_during_coach_mode(self):
        learn_option.set_mode(self.c, learn_option.MODE_COACH, persist=False)
        for cid, name, args in (
            ("r-inspect", "angelo_inspect_scene", {}),
            ("r-caps", "angelo_agent_capabilities", {"family": "SUMMARY"}),
        ):
            with self.subTest(tool=name):
                self.assertIn(name, READ_ONLY_TOOLS)
                replies = self._run_tool(cid, name, args)
                self.assertEqual(len(replies), 1)
                self.assertTrue(replies[0].get("ok"))

        # Simulate Track 4's readOnlyHint=True angelo_coach_guide tool registered in READ_ONLY_TOOLS.
        with mock.patch("angelo_agent.controller.READ_ONLY_TOOLS", READ_ONLY_TOOLS | frozenset({"angelo_coach_guide"})), \
                mock.patch("angelo_agent.controller.validate_call", lambda name, args: args):
            replies = self._run_tool("r-guide", "angelo_coach_guide", {"action": "show", "title": "Trace bangs"})
        self.assertEqual(len(replies), 1)
        self.assertTrue(replies[0].get("ok"))
        self.assertIn(("angelo_coach_guide", {"action": "show", "title": "Trace bangs"}), self.executor.executed)

    def test_entering_coach_mode_revokes_pending_mutating_calls_and_keeps_reads(self):
        finished = []
        with mock.patch.object(Controller, "finish_tool", lambda _self, call, result, **kw: finished.append((call.id, result))):
            self.c.pending = {
                "mut": SimpleNamespace(id="mut", name="angelo_scene_program", executing=False, staging=False, revoked=""),
                "rd": SimpleNamespace(id="rd", name="angelo_inspect_scene", executing=False, staging=False, revoked=""),
            }
            learn_option.set_mode(self.c, learn_option.MODE_COACH, persist=False)
            self.c.pending = {}
        self.assertEqual([(cid, res["error_code"]) for cid, res in finished], [("mut", "READ_ONLY")])
        self.assertIn("Coach Mode", finished[0][1]["error"])

    def test_approve_tool_and_commit_refuse_in_coach_mode(self):
        learn_option.set_mode(self.c, learn_option.MODE_COACH, persist=False)
        # Direct approve_tool on a staged native program call refuses with READ_ONLY.
        replies = []
        self.c.request_tool("staged-1", "angelo_scene_program", {"mode": "APPLY", "operations": [
            {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}]}, replies.append, enqueue=False)
        call = self.c.pending[self.c.state["id"] + "/staged-1"]
        call.approval = True
        angelo_guard_twin.harness(self.c.approve_tool, call, self.executor, self.c.document)
        self.assertEqual(replies[0]["error_code"], "READ_ONLY")
        self.assertIn("Coach Mode", replies[0]["error"])


class CoachContextAndDeltaTests(unittest.TestCase):
    def setUp(self):
        learn_option.reset()
        self.addCleanup(learn_option.reset)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.c = Controller(self.folder.name)
        self.addCleanup(self.c.close)
        self.c.set_document(("coach-ctx", 1))

    def test_context_ledger_emits_coach_mode_on_enter_omits_when_steady_and_clears_on_exit(self):
        base_obs = {"context_version": 2, "scene": "Scene", "object_count": 1, "objects": [], "mode": "OBJECT"}
        # Turn 1: Coach Mode ON -> full observation has coach_mode, approval_note has COACH_NOTE.
        learn_option.set_mode(self.c, learn_option.MODE_COACH, persist=False)
        obs_coach = dict(base_obs, **coach_controls.observed(self.c))
        self.assertEqual(obs_coach["coach_mode"], "COACH")
        b1 = context_ledger.TurnBlocks()
        t1 = b1.observation(obs_coach) + approval_note.block(b1, approval_note.mode_of(self.c.state["options"], self.c))
        self.assertIn('"coach_mode":"COACH"', t1)
        self.assertIn(coach_controls.COACH_NOTE, t1)
        self.assertIn("measure_fit", t1)
        self.assertIn("angelo_coach_guide", t1)
        self.assertIn("overrides Director/1-line reply rules", t1)
        self.assertIn("ONE concrete manual step at a time", t1)

        # Turn 2: Still in Coach Mode -> delta omits unchanged coach_mode and does not repeat COACH_NOTE.
        received = dict(b1.after, native_id="native-1")
        b2 = context_ledger.TurnBlocks(received)
        t2 = b2.observation(obs_coach) + approval_note.block(b2, approval_note.mode_of(self.c.state["options"], self.c))
        self.assertNotIn("COACH_NOTE", t2)
        self.assertNotIn("Guided Coach Mode", t2)

        # Turn 3: Leaving Coach Mode -> delta clears coach_mode to null and restores AUTO_BOUNDED approval note.
        learn_option.set_mode(self.c, learn_option.MODE_OFF, persist=False)
        obs_off = dict(base_obs, **coach_controls.observed(self.c))
        self.assertNotIn("coach_mode", obs_off)
        b3 = context_ledger.TurnBlocks(dict(b2.after, native_id="native-1"))
        t3 = b3.observation(obs_off) + approval_note.block(b3, approval_note.mode_of(self.c.state["options"], self.c))
        self.assertIn('"coach_mode":null', t3)
        self.assertIn("Approval mode now: Approve for me", t3)


class DirectorToManualTransitionTests(unittest.TestCase):
    def _load_director_layout(self, fake_bpy, fake_director=None):
        import importlib
        patched = {"bpy": fake_bpy}
        if fake_director is not None:
            patched["angelo_agent.director"] = fake_director
        with mock.patch.dict(sys.modules, patched):
            sys.modules.pop("angelo_agent.director_layout", None)
            mod = importlib.import_module("angelo_agent.director_layout")
        self.addCleanup(sys.modules.pop, "angelo_agent.director_layout", None)
        return mod

    def _fake_bpy(self, *, window=None, windows=(), background=False, has_timers=True, workspaces=None):
        bpy = types.ModuleType("bpy")
        bpy.app = SimpleNamespace(background=background, timers=SimpleNamespace() if has_timers else None)
        wm = SimpleNamespace(windows=list(windows))
        bpy.context = SimpleNamespace(window=window, window_manager=wm)
        ws_list = list(workspaces or ())
        class Workspaces(list):
            def get(self, name):
                return next((w for w in self if getattr(w, "name", None) == name), None)
        bpy.data = SimpleNamespace(workspaces=Workspaces(ws_list))
        return bpy

    def test_switches_director_window_to_manual_via_director_request_mode(self):
        director_ws = {"angelo_director": True, "angelo_manual_workspace": "Layout"}
        window = SimpleNamespace(workspace=director_ws)
        requests = []
        fake_director = types.ModuleType("angelo_agent.director")
        fake_director.request_mode = lambda win, mode, persist=True: requests.append((win, mode, persist))
        bpy = self._fake_bpy(window=window, windows=[window], background=False, has_timers=True)
        dl = self._load_director_layout(bpy, fake_director)
        with mock.patch.dict(sys.modules, {"bpy": bpy, "angelo_agent.director": fake_director}):
            self.assertTrue(dl.ensure_manual_for_learn())
        self.assertEqual(requests, [(window, "MANUAL", False)])

    def test_noop_when_already_manual_or_headless_no_window(self):
        manual_ws = {}
        window = SimpleNamespace(workspace=manual_ws)
        bpy_manual = self._fake_bpy(window=window, windows=[window])
        dl = self._load_director_layout(bpy_manual)
        with mock.patch.dict(sys.modules, {"bpy": bpy_manual}):
            self.assertFalse(dl.ensure_manual_for_learn())

        bpy_headless = self._fake_bpy(window=None, windows=[])
        dl2 = self._load_director_layout(bpy_headless)
        with mock.patch.dict(sys.modules, {"bpy": bpy_headless}):
            self.assertFalse(dl2.ensure_manual_for_learn())

    def test_background_fallback_switches_workspace_directly_and_busy_timer_returns_false(self):
        class FakeWorkspace(dict):
            def __init__(self, name, **props):
                super().__init__(props)
                self.name = name

        manual_ws = FakeWorkspace("Layout")
        director_ws = FakeWorkspace("Director", angelo_director=True, angelo_manual_workspace="Layout")
        window = SimpleNamespace(workspace=director_ws)
        bpy_bg = self._fake_bpy(window=window, windows=[window], background=True, workspaces=[manual_ws, director_ws])
        dl = self._load_director_layout(bpy_bg)
        with mock.patch.dict(sys.modules, {"bpy": bpy_bg}):
            self.assertTrue(dl.ensure_manual_for_learn())
        self.assertIs(window.workspace, manual_ws)

        # Busy timer in interactive GUI raises RuntimeError inside request_mode -> safe False.
        window.workspace = director_ws
        fake_director = types.ModuleType("angelo_agent.director")
        fake_director.request_mode = mock.Mock(side_effect=RuntimeError("The workspace mode is already changing"))
        bpy_busy = self._fake_bpy(window=window, windows=[window], background=False, has_timers=True)
        dl_busy = self._load_director_layout(bpy_busy, fake_director)
        with mock.patch.dict(sys.modules, {"bpy": bpy_busy, "angelo_agent.director": fake_director}):
            self.assertFalse(dl_busy.ensure_manual_for_learn())


class PreviewAcceptLearnRetentionTests(unittest.TestCase):
    def setUp(self):
        angelo_guard_twin.reset()
        learn_option.reset()
        self.addCleanup(learn_option.reset)
        self.addCleanup(angelo_guard_twin.reset)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.c = Controller(self.folder.name)
        self.addCleanup(self.c.close)
        self.c.set_document(("preview-doc", 1))

    def test_accept_native_preview_retains_staged_operations_on_committed_activity_row(self):
        staged_program = {
            "mode": "PREVIEW",
            "operations": [
                {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "size": 2.0}},
                {"kind": "mesh_bevel", "target": "$cube", "parameters": {"width": 0.05, "segments": 3}},
            ],
        }
        preview_id = str(uuid.uuid4())

        class FakePreviewStore:
            def __init__(self):
                self.records = {preview_id: {"program": copy.deepcopy(staged_program), "delta": {"added": [{"name": "Cube"}]}, "stage": None}}

            def get(self, pid, owner):
                if pid not in self.records:
                    raise KeyError(pid)
                return self.records[pid]

        store = FakePreviewStore()
        owner = object()
        fake_job = SimpleNamespace(id="stage-1", owner=owner, previews=store, program=staged_program)
        fake_call = SimpleNamespace(id=self.c.state["id"] + "/orig-prog", document=self.c.document)
        self.c._retain_preview_card(fake_call, fake_job, {"status": "preview", "preview_id": preview_id, "checks": []})
        descriptor = self.c.inspect_native_preview(preview_id)
        self.c.checkpoint_factory = lambda: {"id": str(uuid.uuid4())}

        executor = FakeExecutor()
        self.assertTrue(angelo_guard_twin.harness(
            self.c.accept_native_preview, preview_id, executor, self.c.document, descriptor["preview_token"]
        ))
        self.c.pump_events()
        accept_call = next(iter(self.c.pending.values()))
        # Even if preview store is consumed before finish_tool, retained metadata survives on the call.
        store.records.clear()
        self.c._native_preview_cards.clear()
        self.c.finish_tool(accept_call, {"status": "committed", "success": True, "final": True, "scene_changed": True})
        self.c.pump_events()

        accept_row = self.c.state["messages"][self.c._activities[accept_call.id]]
        self.assertEqual(accept_row["tool"], "angelo_accept_preview")
        self.assertEqual(accept_row["status"], "completed")
        self.assertEqual(accept_row["result"]["status"], "committed")
        self.assertEqual(accept_row["arguments"]["preview_id"], preview_id)
        self.assertEqual(accept_row["arguments"]["program"], staged_program)
        self.assertEqual(accept_row["arguments"]["preview_call_id"], fake_call.id)
        # Verify operations are directly readable in the exact shape learn_cards.operations expects.
        self.assertEqual(accept_row["arguments"]["program"]["operations"], staged_program["operations"])
        self.assertEqual(learn_cards.operations(dict(accept_row, tool="angelo_scene_program")),
                         tuple(staged_program["operations"]))

    def test_model_invoked_accept_preview_retains_staged_operations_on_committed_activity_row(self):
        staged_program = {
            "mode": "PREVIEW",
            "operations": [
                {"kind": "create_primitive", "target": None, "parameters": {"primitive": "UV_SPHERE", "radius": 1.0}},
            ],
        }
        preview_id = str(uuid.uuid4())
        store = SimpleNamespace(records={preview_id: {"program": copy.deepcopy(staged_program), "delta": {}, "stage": None}},
                                get=lambda pid, _o: {"program": copy.deepcopy(staged_program), "delta": {}, "stage": None})
        orig_job = SimpleNamespace(id="stage-2", owner=object(), previews=store, program=staged_program)
        orig_call = SimpleNamespace(id=self.c.state["id"] + "/orig-model-prog", document=self.c.document)
        self.c._retain_preview_card(orig_call, orig_job, {"status": "preview", "preview_id": preview_id, "checks": []})
        self.c.busy, self.c.cancelled = True, False
        self.c._begin_metrics()
        replies = []
        self.c.request_tool("m-accept", "angelo_accept_preview", {"preview_id": preview_id}, replies.append, enqueue=False)
        accept_call = self.c.pending[self.c.state["id"] + "/m-accept"]
        self.c.native_jobs[accept_call.id] = SimpleNamespace(program=copy.deepcopy(staged_program), cancel=lambda: {})
        self.c.pump_events()
        self.c.finish_tool(accept_call, {"status": "committed", "success": True, "final": True, "scene_changed": True})
        self.c.pump_events()

        accept_row = self.c.state["messages"][self.c._activities[accept_call.id]]
        self.assertEqual(accept_row["tool"], "angelo_accept_preview")
        self.assertEqual(accept_row["arguments"]["preview_id"], preview_id)
        self.assertEqual(accept_row["arguments"]["program"], staged_program)
        self.assertEqual(accept_row["arguments"]["preview_call_id"], orig_call.id)

    def test_accept_native_preview_refused_in_coach_mode(self):
        learn_option.set_mode(self.c, learn_option.MODE_COACH, persist=False)
        staged_program = {"mode": "PREVIEW", "operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE"}}]}
        preview_id = str(uuid.uuid4())
        store = SimpleNamespace(records={preview_id: {"program": staged_program, "delta": {}, "stage": None}},
                                get=lambda pid, _o: {"program": staged_program, "delta": {}, "stage": None})
        fake_job = SimpleNamespace(id="s1", owner=object(), previews=store)
        fake_call = SimpleNamespace(id=self.c.state["id"] + "/p0", document=self.c.document)
        self.c._retain_preview_card(fake_call, fake_job, {"status": "preview", "preview_id": preview_id, "checks": []})
        descriptor = self.c.inspect_native_preview(preview_id)
        with self.assertRaisesRegex(ValueError, "Coach Mode"):
            angelo_guard_twin.harness(
                self.c.accept_native_preview, preview_id, FakeExecutor(), self.c.document, descriptor["preview_token"]
            )


if __name__ == "__main__":
    unittest.main()
