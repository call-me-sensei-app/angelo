# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the controller's attachment admission and the resulting Ask review."""

import suite_isolation  # noqa: F401  First: never expose real provider logins.
import angelo_guard_twin

import importlib
import json
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent_runtime_fixtures import AgentRuntimeFixture
from angelo_agent import approval_review, approvals, attachment_approvals, attachment_file, attachment_folder, chat_card_draw
from angelo_agent import context_folder, context_folder_host, files
from angelo_agent.request_fences import DeliveryOwner, RequestFence
from angelo_agent.worker_consent import approval_digest
from host_file_modules import bound
from host_waits import CAP_S
from qa_library_mirror import box_glb, png


class AttachmentAdmissionTests(AgentRuntimeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.folder = Path(scratch.name) / "Reference models"
        self.folder.mkdir()
        self.folder_id = angelo_guard_twin.harness(context_folder_host.attach, self.c, self.folder)
        self.c.state["options"]["approval"] = "ASK"

    def settle(self, key):
        check = self.c._folder_admissions.get(key)
        if check is not None:
            self.assertTrue(check.ready.wait(CAP_S), "Folder metadata worker did not return")
        self.c.pump_events()

    def assert_unpublished(self, key, relative):
        self.assertNotIn(key, self.c.pending)
        self.assertNotIn(key, self.c.state["results"])
        self.assertNotIn(key, self.c.state["invocations"]["entries"])
        self.assertNotIn(key, self.c._activities)
        self.assertNotIn(relative, json.dumps(self.c.state["messages"]))

    def test_two_admitted_paths_reach_header_and_complete_details(self):
        common = "d" * 110 + "/" + "a" * 90
        names = (common + "-01.glb", common + "-02.glb", common + "-03.png")
        (self.folder / ("d" * 110)).mkdir()
        for name, data in zip(names, (box_glb("Front"), box_glb("Back"), png(2, 2, (120, 80, 40)))):
            (self.folder / name).write_bytes(data)
        # Fingerprint and presentation can use metadata. Opening the submitted file belongs to execution.
        font = SimpleNamespace(size=lambda *_: None, dimensions=lambda _, value: (7 * len(value), 1))
        with patch.dict(sys.modules, {"blf": font}):
            canvas_wrap = importlib.import_module("angelo_agent.canvas_wrap")
        view = SimpleNamespace(_font=0, _scale=1.0, measure=lambda value, *_args, **_kwargs: 7 * len(value))
        headers = []
        with (bound({canvas_wrap.__name__: canvas_wrap}), patch.object(canvas_wrap, "blf", font),
              patch.object(chat_card_draw, "_view", return_value=view),
              patch.object(files, "_open_file", side_effect=AssertionError("admission opened the payload"))):
            for index, relative in enumerate(names):
                with self.subTest(relative=relative[-7:]):
                    submitted = {"path": relative}
                    replies = []
                    identity = "folder-" + str(index)
                    self.c.request_tool(identity, attachment_file.TOOL, submitted, replies.append)
                    key = self.c.state["id"] + "/" + identity
                    self.settle(key)
                    self.pump()
                    call = self.c.pending[key]
                    self.assertTrue(call.approval)
                    self.assertFalse(replies)
                    self.assertEqual(submitted, call.arguments)
                    self.assertEqual(self.folder_id, call.folder_binding.folder_id)
                    self.assertTrue(call.folder_binding.holds())
                    digest = approval_digest(call)
                    title, body, details = approval_review.review_card(
                        call, 1, 105, 14, 0, 1, lambda *args: tuple(canvas_wrap.iter_wrap(*args)), True)
                    expected = self.folder.name + " / " + relative
                    self.assertEqual(expected, title.source[0][title.filename.start:title.filename.end])
                    self.assertIn(expected, "".join(text for text, _ in details))
                    self.assertIn(relative[-7:], title.rows(view, 72 + 105, 14, 0)[-1])
                    headers.append(title.header)
                    action = attachment_approvals.BODY_PICTURE if index == 2 else attachment_approvals.BODY_MODEL
                    self.assertEqual(action + attachment_approvals.WARNING, "".join(text for text, _ in body))
                    self.assertIn(action, "".join(text for text, _ in details))
                    self.assertEqual(attachment_approvals.TITLE + "\n" + attachment_approvals.BODY,
                                     approvals.approval_details(call.name, call.arguments, call.target_labels))
                    self.assertNotIn(str(self.folder), repr((title.value, details, call.target_labels)))
                    self.assertIsNotNone(digest)
                    self.assertEqual(digest, approval_digest(call))
        self.assertEqual(len(set(headers)), len(names))

    def test_default_folder_cannot_redirect_the_admitted_path(self):
        name = "model.glb"
        (self.folder / name).touch()
        self.c.request_tool("model", attachment_file.TOOL, {"path": name}, lambda _: None)
        key = self.c.state["id"] + "/model"
        self.settle(key)
        self.pump()
        call = self.c.pending[key]
        self.assertTrue(call.approval)
        other = self.folder.with_name("Other models")
        other.mkdir()
        (other / name).touch()
        other_id = angelo_guard_twin.harness(context_folder_host.attach, self.c, other)
        self.assertTrue(angelo_guard_twin.harness(context_folder_host.make_working, self.c, other_id))
        with (patch.object(context_folder_host, "_workspace", side_effect=AssertionError("opened the other folder")),
              patch.object(self.c, "emit") as emit):
            attachment_folder.start(self.c, call)
            self.assertNotIn(key, self.c.delegate_jobs)
        kind, event = emit.call_args.args
        self.assertEqual("delegate_finished", kind)
        self.assertEqual("VALIDATION", event["result"]["error_code"])
        self.assertFalse(event["result"]["scene_changed"])

    def test_refused_paths_do_not_reach_pending_calls_or_artifacts(self):
        hidden = self.folder / ".hidden"
        hidden.mkdir()
        (hidden / "hidden-input.png").touch()
        (self.folder / "ungranted-input.png").touch()
        cases = [{"path": str(hidden / "hidden-input.png")}, {"path": ".hidden/hidden-input.png"},
                 {"path": "../outside-input.png"}, {"path": "missing-input.png"},
                 {"folder": "Unattached", "path": "ungranted-input.png"}]
        if os.name == "posix":
            (self.folder / "alias-input.png").symlink_to(hidden / "hidden-input.png")
            os.link(hidden / "hidden-input.png", self.folder / "hardlink-input.png")
            cases += [{"path": "alias-input.png"}, {"path": "hardlink-input.png"}]
        for index, arguments in enumerate(cases):
            with self.subTest(arguments=arguments):
                replies = []
                identity = "refused-" + str(index)
                self.c.request_tool(identity, attachment_file.TOOL, arguments, replies.append)
                key = self.c.state["id"] + "/" + identity
                self.settle(key)
                self.assert_unpublished(key, Path(arguments["path"]).name)
                self.assertEqual("VALIDATION", replies[0]["error_code"])
                self.assertNotIn(Path(arguments["path"]).name, repr(replies))
        self.c.pump_events()
        activity = json.dumps(self.c.state["messages"])
        for arguments in cases:
            self.assertNotIn(Path(arguments["path"]).name, activity)

    def test_read_only_refuses_present_and_missing_targets_before_grant_resolution(self):
        (self.folder / "present.obj").touch()
        self.c.set_options(approval="READ_ONLY")
        with (patch.object(context_folder.Grants, "readable") as resolve,
              patch.object(context_folder_host, "_workspace") as workspace,
              patch.object(context_folder.ReadOnlyFolder, "check_file") as metadata):
            for name in ("present.obj", "missing.webp"):
                replies = []
                self.c.request_tool(name, attachment_file.TOOL, {"path": name}, replies.append)
                key = self.c.state["id"] + "/" + name
                self.assertNotIn(key, self.c._folder_admissions)
                self.settle(key)
                self.assertEqual(["READ_ONLY"], [reply["error_code"] for reply in replies])
                self.assert_unpublished(key, name)
            resolve.assert_not_called()
            workspace.assert_not_called()
            metadata.assert_not_called()

    def test_slow_anchored_metadata_yields_to_save_and_loses_stale_publication(self):
        first = self.c
        for change, code in (("stop", "CANCELLED"), ("expiry", "EXPIRED"), ("folder", "VALIDATION"),
                             ("generation", "VALIDATION"), ("mode", "READ_ONLY"),
                             ("delivery", "CANCELLED"), ("fence", "CANCELLED")):
            with self.subTest(change=change):
                self.c = first if change == "stop" else self.new_controller()
                self.c.state["options"]["approval"] = "ASK"
                if self.c is not first:
                    angelo_guard_twin.harness(context_folder_host.attach, self.c, self.folder)
                name = change + "-slat.stl"
                (self.folder / name).touch()
                replies, marks = [], []
                entered, release = threading.Event(), threading.Event()
                original = files.optional_info

                def slow(folder, leaf):
                    if leaf == name:
                        marks.append((threading.current_thread(), time.monotonic()))
                        entered.set()
                        if not release.wait(CAP_S):
                            raise TimeoutError("Timed out waiting for the UI fixture")
                    return original(folder, leaf)

                owner = DeliveryOwner(RequestFence.capture(self.c))
                self.c.tools = queue.Queue(maxsize=1)
                key = self.c.state["id"] + "/slow"
                with patch.object(files, "optional_info", side_effect=slow):
                    self.c.request_tool("slow", attachment_file.TOOL, {"path": name}, replies.append,
                                        delivery_owner=owner)
                    job = self.c._folder_admissions[key]
                    try:
                        self.assertTrue(entered.wait(CAP_S), "Anchored metadata check never started")
                        thread, began = marks[0]
                        self.assertIsNot(thread, threading.main_thread())
                        self.assertLessEqual(job.call.queued_at, began)
                        self.assertGreater(job.call.expires, began)
                        self.c.save()  # The actual transcript path takes the controller lock.
                        self.assertFalse(job.ready.is_set(), "Saving waited for the anchored metadata check")
                        self.assert_unpublished(key, name)
                        if change == "stop":
                            self.c.stop()
                        elif change == "expiry":
                            job.call.expires = job.call.queued_at
                        elif change == "folder":
                            other = self.folder.with_name("Different reference selection")
                            other.mkdir()
                            (other / name).touch()
                            other_id = angelo_guard_twin.harness(context_folder_host.attach, self.c, other)
                            angelo_guard_twin.harness(context_folder_host.make_working, self.c, other_id)
                        elif change == "generation":
                            binding = job.binding
                            with context_folder_host._lock:
                                context_folder_host._generations[(binding.chat, binding.folder_id)] = "replacement"
                        elif change == "mode":
                            self.c.set_options(approval="READ_ONLY")
                            angelo_guard_twin.harness(self.c.set_options, approval="ASK")
                        elif change == "delivery":
                            owner.close()
                        else:
                            self.c._request_generation += 1
                        self.c.pump_events()
                        self.assertFalse(job.ready.is_set(), "The UI action waited for the metadata worker")
                        self.assertEqual([code], [reply["error_code"] for reply in replies])
                        if change == "expiry":
                            capacity = []
                            self.c.request_tool("next", attachment_file.TOOL, {"path": name}, capacity.append)
                            self.assertEqual("LIMIT_EXCEEDED", capacity[0]["error_code"])
                    finally:
                        release.set()
                        self.settle(key)
                self.assertEqual([code], [reply["error_code"] for reply in replies])
                self.assertNotIn(str(self.folder), repr(replies))
                self.assertNotIn(key, self.c._folder_admissions)
                self.c.pump_events()
                self.assert_unpublished(key, name)

    def test_same_request_joins_one_metadata_check_and_same_selection_accepts(self):
        name = "window lintel.ply"
        (self.folder / name).touch()
        replies = []
        owner = DeliveryOwner(RequestFence.capture(self.c))
        arguments = {"folder": self.folder.name, "path": name}
        key = self.c.state["id"] + "/duplicate"
        check_file = context_folder.ReadOnlyFolder.check_file
        with patch.object(context_folder.ReadOnlyFolder, "check_file", autospec=True, side_effect=check_file) as checked:
            self.c.request_tool("duplicate", attachment_file.TOOL, arguments, replies.append, delivery_owner=owner)
            self.c.request_tool("duplicate", attachment_file.TOOL, arguments, replies.append, delivery_owner=owner)
            refused = []
            self.c.request_tool("duplicate", attachment_file.TOOL, {"path": name}, refused.append, delivery_owner=owner)
            self.assertEqual("OWNERSHIP", refused[0]["error_code"])
            self.settle(key)
            self.pump()
            call = self.c.pending[key]
            self.assertTrue(call.approval)
            self.assertEqual(2, len(call.callbacks))
            self.assertEqual([], replies)
            self.assertEqual(1, checked.call_count)

    def test_slow_admission_keeps_implicit_selection_lineage_and_explicit_grants(self):
        other = self.folder.with_name("Other models")
        other.mkdir()
        other_id = angelo_guard_twin.harness(context_folder_host.attach, self.c, other)
        check_file = context_folder.ReadOnlyFolder.check_file
        for explicit, switch in ((False, False), (False, True), (True, True)):
            with self.subTest(explicit=explicit, switch=switch):
                entered, release = threading.Event(), threading.Event()
                replies = []
                identity = f"lineage-{explicit}-{switch}"
                key = self.c.state["id"] + "/" + identity
                name = identity + ".stl"
                (self.folder / name).touch()
                args = {"path": name, **({"folder": self.folder.name} if explicit else {})}

                def check(reader, relative):
                    entered.set()
                    self.assertTrue(release.wait(CAP_S))
                    return check_file(reader, relative)

                with patch.object(context_folder.ReadOnlyFolder, "check_file", autospec=True, side_effect=check):
                    self.c.request_tool(identity, attachment_file.TOOL, args, replies.append)
                    job = self.c._folder_admissions[key]
                    try:
                        self.assertTrue(entered.wait(CAP_S))
                        if switch:
                            angelo_guard_twin.harness(context_folder_host.make_working, self.c, other_id)
                        angelo_guard_twin.harness(context_folder_host.make_working, self.c, self.folder_id)
                        self.c.pump_events()
                        self.assertFalse(job.ready.is_set())
                        refused = switch and not explicit
                        self.assertEqual([attachment_folder.CHANGED] if refused else [],
                                         [reply["error"] for reply in replies])
                    finally:
                        release.set()
                        self.settle(key)
                if refused:
                    self.assertEqual(["VALIDATION"], [reply["error_code"] for reply in replies])
                    self.assert_unpublished(key, name)
                else:
                    self.assertFalse(replies)
                    self.assertTrue(self.c.pending[key].folder_binding.holds())

    def test_cold_registry_keeps_explicit_and_default_selections_after_unrelated_attach(self):
        other = self.folder.with_name("Other models")
        other.mkdir()
        self.check_cold_registry(lambda: angelo_guard_twin.harness(context_folder_host.attach, self.c, other),
                                 refused=())

    def test_cold_registry_rejects_a_replaced_grant_even_with_the_same_label(self):
        def replace():
            context_folder_host.detach(self.c, self.folder_id, announce=False)
            angelo_guard_twin.harness(context_folder_host.attach, self.c, self.folder)

        self.check_cold_registry(replace, refused=("named", "default"))

    def test_cold_registry_rejects_a_default_switch_back(self):
        other = self.folder.with_name("Other models")
        other.mkdir()
        other_id = angelo_guard_twin.harness(context_folder_host.attach, self.c, other)

        def switch_back():
            for folder_id in (other_id, self.folder_id):
                angelo_guard_twin.harness(context_folder_host.make_working, self.c, folder_id)

        self.check_cold_registry(switch_back, refused=("default",))

    def attach_duplicate(self):
        parent = Path(tempfile.mkdtemp(dir=self.folder.parent))
        folder = parent / self.folder.name
        folder.mkdir()
        return folder, angelo_guard_twin.harness(context_folder_host.attach, self.c, folder)

    def test_cold_registry_keeps_the_named_grant_across_successive_relabels(self):
        _, second_id = self.attach_duplicate()
        target, target_id = self.attach_duplicate()
        original = self.folder.name + " (3)"

        def relabel():
            for removed, label in ((self.folder_id, self.folder.name + " (2)"), (second_id, self.folder.name)):
                context_folder_host.detach(self.c, removed, announce=False)
                labels = {record["id"]: record["label"] for record in context_folder_host.labels(self.c)}
                self.assertEqual(label, labels[target_id])

        self.check_cold_registry(relabel, refused=("default",), named=(original, target, target_id))

    def test_cold_registry_keeps_the_named_grant_when_a_literal_suffix_takes_over_its_label(self):
        target, target_id = self.attach_duplicate()
        original = self.folder.name + " (2)"
        literal = self.folder.with_name(original)
        literal.mkdir()
        (literal / "named cold registry.stl").touch()
        literal_id = angelo_guard_twin.harness(context_folder_host.attach, self.c, literal)

        def relabel():
            store = context_folder_host._store(self.c)
            self.assertEqual(target_id, context_folder_host.select(store, self.c.state["id"], original)[0]["id"])
            context_folder_host.detach(self.c, self.folder_id, announce=False)
            self.assertEqual(literal_id, context_folder_host.select(store, self.c.state["id"], original)[0]["id"])

        self.check_cold_registry(relabel, refused=("default",), named=(original, target, target_id))

    def test_cold_registry_refuses_a_name_absent_from_the_initial_persisted_selection(self):
        target = self.folder.with_name("Later attachment")
        target.mkdir()
        self.check_cold_registry(lambda: angelo_guard_twin.harness(context_folder_host.attach, self.c, target),
                                 refused=(), named=(target.name, target, None))

    def test_cold_registry_refuses_when_the_initial_grants_could_not_be_mirrored(self):
        with patch.object(context_folder.Grants, "_mirror", autospec=True, return_value=False):
            self.check_cold_registry(lambda: context_folder_host._store(self.c), refused=("named", "default"))

    def test_stop_settles_a_cold_admission_while_the_registry_load_is_still_blocked(self):
        self.check_cold_registry(self.c.stop, refused=("named", "default"), stopped=True)

    def check_cold_registry(self, edit, *, refused, named=None, stopped=False):
        directory = str(self.c.store.directory)
        targets = {"named": named or (self.folder.name, self.folder, self.folder_id),
                   "default": (None, self.folder, self.folder_id)}
        with context_folder_host._lock:
            old_store = context_folder_host._grants.pop(directory)
            generations = {folder_id: context_folder_host._generations.get((self.c.state["id"], folder_id))
                           for _, _, folder_id in targets.values()}
        load_started, release_load, release_bind = (threading.Event() for _ in range(3))
        waiting = queue.Queue()
        loads, jobs = [], {}
        load = context_folder.Grants._load
        grants = context_folder_host.grants
        editing = False

        def load_registry(store):
            loads.append(threading.current_thread())
            load_started.set()
            self.assertTrue(release_load.wait(CAP_S))
            return load(store)

        def registry(path):
            on_ui = threading.current_thread() is threading.main_thread()
            if on_ui:
                self.assertTrue(editing, "The admission tried to load grants on the UI thread")
                release_load.set()
            else:
                waiting.put(threading.current_thread())
            store = grants(path)
            if not on_ui:
                self.assertTrue(release_bind.wait(CAP_S))
            return store

        with (patch.object(context_folder.Grants, "_load", autospec=True, side_effect=load_registry),
              patch.object(context_folder_host, "grants", side_effect=registry)):
            try:
                for identity, (label, target, _) in targets.items():
                    name = identity + " cold registry.stl"
                    (target / name).touch()
                    args = {"path": name, **({"folder": label} if label is not None else {})}
                    key, replies = self.c.state["id"] + "/" + identity, []
                    self.c.request_tool(identity, attachment_file.TOOL, args, replies.append)
                    jobs[identity] = key, self.c._folder_admissions[key], replies
                self.assertTrue(load_started.wait(CAP_S))
                workers = [waiting.get(timeout=CAP_S) for _ in jobs]
                self.assertIsNone(context_folder_host._store(self.c, load=False))
                editing = True
                edit()
                current = context_folder_host._store(self.c, load=False)
                if stopped:
                    self.assertIsNone(current)
                else:
                    self.assertIsNotNone(current)
                    self.assertIsNot(current, old_store)
                self.assertEqual(len(loads), 1)
                self.assertIn(loads[0], workers)
                self.c.pump_events()
                for identity, (_, job, replies) in jobs.items():
                    self.assertFalse(job.ready.is_set())
                    self.assertEqual([("CANCELLED" if stopped else "VALIDATION")] if identity in refused else [],
                                     [reply["error_code"] for reply in replies])
                    if not stopped and identity in refused:
                        self.assertEqual(attachment_folder.CHANGED, replies[0]["error"])
            finally:
                release_load.set()
                release_bind.set()
                for key, job, _ in jobs.values():
                    self.assertTrue(job.ready.wait(CAP_S))
                    self.settle(key)
        for identity, (key, job, replies) in jobs.items():
            label, _, folder_id = targets[identity]
            self.assertNotIn(key, self.c._folder_admissions)
            with context_folder_host._lock:
                self.assertNotIn(job, context_folder_host._cold_admissions)
            if identity in refused:
                self.assertEqual(["CANCELLED" if stopped else "VALIDATION"], [reply["error_code"] for reply in replies])
                self.assert_unpublished(key, job.arguments["path"])
            elif folder_id is None:
                self.assertEqual([("VALIDATION", context_folder.UNKNOWN_FOLDER)],
                                 [(reply["error_code"], reply["error"]) for reply in replies])
                self.assert_unpublished(key, job.arguments["path"])
            else:
                self.assertFalse(replies)
                binding = self.c.pending[key].folder_binding
                self.assertEqual(binding.folder_id, folder_id)
                self.assertEqual(binding.generation, generations[folder_id])
                self.assertEqual(binding.label, label or self.folder.name)
                self.assertTrue(binding.holds())

    def test_a_ready_check_keeps_its_deadline_while_the_tool_queue_is_held(self):
        from angelo_agent import pending_delivery

        name = "tray.stl"
        (self.folder / name).touch()
        replies = []
        key = self.c.state["id"] + "/held-metadata"
        self.c.request_tool("held-metadata", attachment_file.TOOL, {"path": name}, replies.append)
        check = self.c._folder_admissions[key]
        self.assertTrue(check.ready.wait(CAP_S))
        self.c._folder_calls_held_at = time.monotonic() - 30
        check.call.queued_at = self.c._folder_calls_held_at - 1
        check.call.expires = self.c._folder_calls_held_at + 10
        self.c.pump_events()
        self.assertIn(key, self.c._folder_admissions)
        self.assertFalse(replies)
        pending_delivery.hold_folder_calls(self.c, False)
        self.c.pump_events()
        self.assertIn(key, self.c.pending)
        self.assertGreater(check.call.expires, time.monotonic())

    def test_no_folder_is_refused_in_admission_without_constructing_a_reader(self):
        context_folder_host.detach(self.c, self.folder_id, announce=False)
        replies = []
        key = self.c.state["id"] + "/no-folder"
        with patch.object(context_folder_host, "_workspace") as workspace:
            self.c.request_tool("no-folder", attachment_file.TOOL, {"path": "floor.png"}, replies.append)
            self.settle(key)
            workspace.assert_not_called()
        self.assertEqual(context_folder.NO_FOLDER, replies[0]["error"])
        self.assert_unpublished(key, "floor.png")

    def test_queued_journal_failure_settles_without_publishing_the_target(self):
        name = "floor panel.obj"
        (self.folder / name).touch()
        replies = []
        key = self.c.state["id"] + "/journal-failure"
        self.c.request_tool("journal-failure", attachment_file.TOOL, {"path": name}, replies.append)
        with patch.object(self.c, "_journal_tool", side_effect=OSError(str(self.folder))):
            self.settle(key)
        self.assertEqual(["INTERNAL_ERROR"], [result["error_code"] for result in replies])
        self.assertFalse(replies[0]["scene_changed"])
        self.assertNotIn(str(self.folder), repr(replies))
        self.assertNotIn(key, self.c.pending)
        self.assertNotIn(key, self.c._activities)
        self.assertIn(key, self.c.state["invocations"]["entries"])
        self.assertTrue(self.c.tools.empty())
        replay = []
        self.c.request_tool("journal-failure", attachment_file.TOOL, {"path": name}, replay.append)
        self.assertTrue(replay[0]["replayed"])
        self.assertEqual(replies[0]["journal_error"], replay[0]["journal_error"])
        self.assertEqual("completed", self.c.state["results"][key]["phase"])

    def test_deadline_crossed_during_the_queued_journal_keeps_the_call_off_the_ui(self):
        name = "floor rail.stl"
        (self.folder / name).touch()
        replies = []
        key = self.c.state["id"] + "/late-journal"
        self.c.request_tool("late-journal", attachment_file.TOOL, {"path": name}, replies.append)
        journal = self.c._journal_tool

        def expire(call, phase):
            self.assertEqual("queued", phase)
            journal(call, phase)
            call.expires = call.queued_at

        with patch.object(self.c, "_journal_tool", side_effect=expire):
            self.settle(key)
        self.c.pump_events()
        self.assertEqual(["EXPIRED"], [result["error_code"] for result in replies])
        self.assertFalse(replies[0]["scene_changed"])
        self.assertNotIn(key, self.c.pending)
        self.assertNotIn(key, self.c._activities)
        self.assertTrue(self.c.tools.empty())

    def test_dispatch_still_checks_mode_after_admission(self):
        name = "joining plate.fbx"
        (self.folder / name).touch()
        replies = []
        key = self.c.state["id"] + "/queued-before-mode-change"
        self.c.request_tool("queued-before-mode-change", attachment_file.TOOL, {"path": name}, replies.append)
        self.settle(key)
        self.assertIn(key, self.c.pending)
        # Exercise dispatch itself, without set_options settling the queued call first.
        self.c.state["options"]["approval"] = "READ_ONLY"
        with patch.object(self.executor, "precondition") as bind:
            self.pump()
        bind.assert_not_called()
        self.assertEqual(["READ_ONLY"], [result["error_code"] for result in replies])
        self.assertNotIn(key, self.c.pending)


if __name__ == "__main__":
    unittest.main()
