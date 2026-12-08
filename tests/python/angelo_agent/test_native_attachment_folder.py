# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A picture or model from a folder attached as context, read for Angelo to bring into the scene
(``attachment_folder``; doc/angelo/agent_chat.rst, "Using an attachment in the scene"). Real folders in a temporary
directory; no Blender (the bringing in itself is ``attachment_file.bring_in``'s, test_native_attachment_file).

The folder's own guarantees hold for the read as for any (``context_folder.ReadOnlyFolder``): nothing outside it, no
link or junction, no hidden, credential or repository name, no file over 20 MiB, and a folder the person removes or a
Stop while the read runs leaves nothing. Only pictures and models are read (never a ``.blend``); the private copy goes
to the chat's copies folder, and the result names neither it nor the folder's place on the disk until the controller
brings it in.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
import os
import sys
import tempfile
import threading
import unittest
import uuid
from contextlib import nullcontext
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import attachment_file, attachment_folder, context_folder as cf, grant_guard  # noqa: E402
from angelo_agent import context_folder_host, pending_delivery, tool_deadlines  # noqa: E402
import angelo_guard_twin  # noqa: E402  C's authority, as the app's.
from host_waits import CAP_S  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64
STL = b"solid part\nendsolid part\n"
POSIX = os.name == "posix"


class Folder(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        base = Path(scratch.name)
        self.root = base / "Character refs"
        (self.root / "side").mkdir(parents=True)
        (self.root / "side" / "side view.png").write_bytes(PNG)
        (self.root / "bracket.stl").write_bytes(STL)
        (self.root / ".hidden").mkdir()
        (self.root / ".hidden" / "x.png").write_bytes(PNG)
        (self.root / "run.py").write_text("print(1)", encoding="utf-8")
        self.outside = base / "elsewhere"
        self.outside.mkdir()
        (self.outside / "secret.png").write_bytes(PNG)
        # The chat's private copies folder, as copies_folder makes it: <state>/attachment-copies/<chat id>.
        self.copies = (base / "state" / "attachment-copies" / "0b4f3e52-9c1a-4d5e-8f7a-2a6b1c3d4e5f")
        self.copies.mkdir(parents=True)
        self.copies = self.copies.resolve()
        patcher = mock.patch.object(attachment_file, "_state_directory", lambda: str(base / "state"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.events = []
        self.host = SimpleNamespace(emit=lambda kind, data: self.events.append((kind, data)))

    def read(self, path, granted=lambda: True):
        arguments = attachment_file.validate({"path": path})
        call = SimpleNamespace(id="copy-1", name=attachment_file.TOOL, arguments=arguments)
        job = attachment_folder.FolderCopyJob(self.host, call, cf.ReadOnlyFolder(self.root), self.copies, granted)
        job._run()   # On this thread: the job's own work, as its thread runs it.
        kind, data = self.events[-1]
        self.assertEqual(kind, "delegate_finished")
        return data["result"]

    def kept(self):
        return sorted(p.name for p in self.copies.iterdir())


class ReadTests(Folder):
    def test_a_picture_is_read_into_the_private_copies_and_the_result_never_names_a_place(self):
        result = self.read("side/side view.png")
        copy = result["_copy"].path
        self.assertEqual((copy.parent.parent, copy.read_bytes()), (self.copies, PNG))
        self.assertEqual(result["_sha256"], hashlib.sha256(PNG).hexdigest())
        self.assertEqual((result["from_path"], result["name"]), ("side/side view.png", "side view.png"))
        shown = {key: value for key, value in result.items() if not key.startswith("_")}
        self.assertNotIn(str(self.root), repr(shown))
        self.assertNotIn(str(self.copies), repr(shown))
        attachment_file.discard(result)   # Its call gone: the copy is removed, never brought in.
        self.assertEqual(self.kept(), [])

    def test_nothing_outside_hidden_or_linked_is_read(self):
        for path in ("../elsewhere/secret.png", ".hidden/x.png"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.read(path)
            with self.subTest(reader=path), self.assertRaises(ValueError):
                cf.ReadOnlyFolder(self.root).read_file(path)
        refused = []
        if POSIX:
            (self.root / "link.png").symlink_to(self.outside / "secret.png")
            (self.root / "linked").symlink_to(self.outside, target_is_directory=True)
            refused += ["link.png", "linked/secret.png"]
        for path in refused:
            with self.subTest(path=path):
                result = self.read(path)
                self.assertIn("error", result)
                self.assertNotIn(str(self.outside), result["error"])
        self.assertEqual(self.kept(), [])

    def test_a_file_over_the_limit_is_refused(self):
        (self.root / "huge.png").write_bytes(PNG + b"\x00" * (20 * 1024 * 1024))
        self.assertIn("error", self.read("huge.png"))
        self.assertEqual(self.kept(), [])

    def test_a_grant_lost_or_a_stop_at_any_point_leaves_nothing(self):
        """Round-1 review item 2: the grant and the stop are asked before the copy is written, after it and at
        delivery, and a copy whose result is dropped is removed; asked n times, the grant ends at each check in turn."""
        for ends_at in range(1, 6):
            with self.subTest(ends_at=ends_at):
                asked = []

                def granted():
                    asked.append(1)
                    return len(asked) < ends_at
                result = self.read("bracket.stl", granted=granted)
                if len(asked) < ends_at:   # Never ended before delivery: the copy waits to be brought in.
                    self.assertTrue(result["_copy"].path.is_file())
                    attachment_file.discard(result)
                    continue
                self.assertEqual(result["error"], cf.REMOVED)
                self.assertEqual(self.kept(), [])

    def test_a_stop_while_it_runs_leaves_nothing(self):
        arguments = attachment_file.validate({"path": "bracket.stl"})
        call = SimpleNamespace(id="copy-2", name=attachment_file.TOOL, arguments=arguments)
        job = attachment_folder.FolderCopyJob(self.host, call, cf.ReadOnlyFolder(self.root), self.copies, lambda: True)
        real = attachment_file.write_copy

        def write_then_stop(*args, **kwargs):
            job.cancel("stopped")   # Stop arrives as the copy is written.
            return real(*args, **kwargs)
        attachment_file.write_copy = write_then_stop
        try:
            job._run()
        finally:
            attachment_file.write_copy = real
        self.assertEqual([data["result"]["error"] for kind, data in self.events], ["stopped"])
        self.assertEqual(self.kept(), [])



class MainThreadTests(Folder):
    """A real Controller handles a copy queued by the folder job."""

    def ready(self, *, owned=True):
        self.prepare(owned=owned)
        self.job._run()
        self.assertEqual(len(self.kept()), 1)

    def prepare(self, *, owned=True, bound=False, explicit=False):
        import angelo_agent
        from angelo_agent import edit_tool_hold
        from angelo_agent.controller import Controller
        from angelo_agent.pending_delivery import ToolCall
        from angelo_agent.request_fences import DeliveryOwner, RequestFence
        self.chat = Controller(str(self.copies.parents[1]), session_id=self.copies.name)
        self.chat.busy, self.chat.document = True, (7, 11)
        self.file_serial = 7
        self.window = SimpleNamespace(scene=SimpleNamespace(session_uid=11),
                                      workspace=SimpleNamespace(session_uid=13), view_layer=object())
        self.owner = DeliveryOwner(RequestFence.capture(self.chat)) if owned else None
        args = {"path": "bracket.stl"}
        if explicit:
            args["folder"] = self.root.name
        self.call = ToolCall("copy-3", attachment_file.TOOL, args, self.chat.document, chat_id=self.copies.name,
                             delivery_owner=self.owner, callbacks=[self.events.append])
        from angelo_agent.one_file_target import DeferredImportDelivery, ImportTarget
        self.call.folder_executor = SimpleNamespace(window=self.window)
        self.call.attachment_target = ImportTarget(self.window, self.chat.document)
        self.call.folder_delivery = DeferredImportDelivery(self.chat, self.call)
        self.chat.pending[self.call.id] = self.call
        self.grant, self.modal = True, False
        binding = None
        if bound:
            angelo_guard_twin.strict_for(self)
            self.first = grant_guard.harness(context_folder_host.attach, self.chat, self.root)
            self.other = grant_guard.harness(context_folder_host.attach, self.chat, self.outside)
            self.addCleanup(context_folder_host.detach, self.chat, announce=False)
            binding, reason = attachment_folder.bind(context_folder_host._store(self.chat), self.copies.name, args)
            self.assertIsNone(reason)
            self.call.folder_binding = binding
        self.job = attachment_folder.FolderCopyJob(
            self.chat, self.call, cf.ReadOnlyFolder(self.root) if binding is None else None, self.copies,
            binding.holds if binding is not None else lambda: self.grant, binding=binding)
        if binding is not None:
            self.job.folder_id = binding.folder_id
        self.chat.delegate_jobs[self.call.id] = self.job
        for patcher in (
            mock.patch.object(angelo_agent, "ui", SimpleNamespace(document_key=self.shown_document), create=True),
            mock.patch.object(edit_tool_hold, "_scan", lambda: "Move" if self.modal else None),
            mock.patch.object(edit_tool_hold, "note_waiting"),
            mock.patch.dict(sys.modules, {"bpy": SimpleNamespace(
                context=SimpleNamespace(temp_override=lambda **kwargs: nullcontext()))}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def shown_document(self):
        return self.file_serial, self.window.scene.session_uid

    def pump_delivery(self):
        from angelo_agent import edit_tool_hold
        from angelo_agent.controller import ToolDispatchBudget

        with edit_tool_hold.tick():
            shown = self.shown_document()
            pending_delivery.before_folder_events(self.chat, shown)
            self.chat.pump_events()
            self.chat.pump_tools(SimpleNamespace(), shown, budget=ToolDispatchBudget(seconds=60))

    def assert_refused(self, code):
        with mock.patch.object(attachment_file, "bring_in", side_effect=AssertionError("never brought in")):
            self.chat._pump_events()
        self.assertEqual((self.events[-1]["error_code"], self.events[-1]["scene_changed"]), (code, False))
        self.assertFalse(self.call.mutation_started)
        self.assertEqual(self.kept(), [])

    def test_a_folder_removed_after_the_read_leaves_nothing(self):
        self.ready()
        self.grant = False
        self.assert_refused("UNSUPPORTED")
        self.assertEqual(self.events[-1]["error"], cf.REMOVED)

    def test_a_different_file_refuses_a_ready_copy_even_during_the_edit_hold(self):
        self.ready()
        self.modal = True
        self.pump_delivery()
        self.assertEqual(self.events, [])
        self.assertEqual(len(self.kept()), 1)
        self.file_serial += 1
        self.assert_refused("CANCELLED")

    def test_a_delivery_closed_after_the_copy_was_queued_refuses_it(self):
        self.ready()
        self.owner.close()
        self.assert_refused("CANCELLED")

    def test_workspace_change_with_the_same_scene_refuses_a_held_copy(self):
        from angelo_agent.one_file_feedback import TARGET

        self.ready()
        self.window.workspace = SimpleNamespace(session_uid=42)
        self.assert_refused("STALE_CONTEXT")
        self.assertEqual(self.events[-1]["refusal_details"]["reason"], TARGET)

    def test_view_layer_change_with_the_same_scene_refuses_a_held_copy(self):
        self.ready()
        self.window.view_layer = object()
        self.assert_refused("STALE_CONTEXT")

    def test_turn_revocation_applies_to_queued_copies_without_a_delivery_owner(self):
        from angelo_agent.tool_deadlines import revoke_turn_calls
        from angelo_agent.request_fences import RequestFence
        self.ready(owned=False)
        self.assertTrue(revoke_turn_calls(self.chat, RequestFence.capture(self.chat)))
        self.assert_refused("CANCELLED")

    def test_a_held_grant_commits_in_the_target_window_as_this_chats_copy(self):
        self.ready()
        self.assert_imported()

    def assert_imported(self, pump=None):

        def bring_in(result, chat, *, target):
            self.assertEqual(attachment_file.own_copy(result["_copy"], chat).read_bytes(), STL)
            self.assertEqual(chat, self.copies.name)
            self.assertIs(target.require_window(), self.window)
            self.assertTrue(self.call.mutation_started)
            attachment_file.remove_copy(result["_copy"], state_directory=self.copies.parents[1])
            return {"scene_changed": True}

        with mock.patch.object(attachment_file, "bring_in", bring_in):
            (pump or self.chat._pump_events)()
        self.assertTrue(self.events[-1]["scene_changed"])
        self.assertEqual(self.kept(), [])

    def test_payload_finishes_past_wall_expiry_between_scene_and_edit_hold_ticks(self):
        self.check_payload_clock(scene_hold=True)

    def test_payload_finishes_past_wall_expiry_between_edit_hold_ticks(self):
        self.check_payload_clock(scene_hold=False)

    def check_payload_clock(self, *, scene_hold):
        self.prepare(bound=True)
        clock = [self.call.queued_at + 1]
        self.call.expires = clock[0] + 1
        entered, release = threading.Event(), threading.Event()
        read_file = cf.ReadOnlyFolder.read_file

        def slow(reader, relative):
            entered.set()
            self.assertTrue(release.wait(CAP_S))
            return read_file(reader, relative)

        with mock.patch.object(tool_deadlines.time, "monotonic", side_effect=lambda: clock[0]):
            with mock.patch.object(cf.ReadOnlyFolder, "read_file", autospec=True, side_effect=slow):
                self.job.start()
                try:
                    self.assertTrue(entered.wait(CAP_S))
                    self.window.scene.session_uid = 99 if scene_hold else 11
                    self.modal = not scene_hold
                    self.pump_delivery()
                    self.assertEqual(self.chat._held, scene_hold)
                    self.assertEqual(self.chat._tool_held, None if scene_hold else "Move")
                    clock[0] += 0.5
                    self.pump_delivery()
                    self.assertEqual(self.call.expires, clock[0] + 1)
                    clock[0] += 3
                    self.assertGreater(clock[0], self.call.expires)
                finally:
                    release.set()
                    self.job.thread.join(CAP_S)
                self.assertFalse(self.job.thread.is_alive())
            self.assertEqual(len(self.kept()), 1)
            self.pump_delivery()
            self.assertEqual(self.shown_document(), (7, 99) if scene_hold else (7, 11))
            self.assertFalse(self.events)
            self.assertFalse(self.call.mutation_started)
            self.assertIs(self.chat.pending[self.call.id], self.call)
            (kind, data), = self.chat._tool_events
            self.assertEqual(kind, "delegate_finished")
            self.assertIs(data["_call"], self.call)
            self.assertIs(data["result"]["_copy"], self.job._ready_copy)
            self.assertEqual(len(self.kept()), 1)
            if scene_hold:
                self.chat.emit("message", {"role": "system", "text": "The scene is still away."})
                self.pump_delivery()
                self.assertEqual(self.chat.state["messages"][-1]["text"], "The scene is still away.")
                self.window.scene.session_uid = 11
                self.modal = True
                self.pump_delivery()
                self.assertEqual(self.chat._tool_held, "Move")
                self.assertFalse(self.events)
                self.assertEqual(self.call.expires, clock[0] + 1)
            clock[0] += 0.5
            self.pump_delivery()
            self.assertEqual(self.call.expires, clock[0] + 1)
            clock[0] += 3
            self.assertGreater(clock[0], self.call.expires)
            self.modal = False
            self.assert_imported(self.pump_delivery)
            self.assertEqual(self.call.expires, clock[0] + 1)

    def test_an_expired_copy_is_retired_on_entry_to_a_scene_hold(self):
        self.ready()
        self.call.expires = self.call.queued_at
        self.window.scene.session_uid = 99
        self.pump_delivery()
        self.assert_refused("EXPIRED")

    def test_an_expired_copy_is_retired_on_entry_to_an_edit_hold(self):
        self.ready()
        self.call.expires = self.call.queued_at
        self.modal = True
        self.pump_delivery()
        self.assert_refused("EXPIRED")

    def test_a_dead_target_is_retired_while_the_scene_is_away(self):
        self.ready()
        self.window.scene.session_uid = 99
        self.pump_delivery()
        self.call.attachment_target._layer = lambda: None
        self.assert_refused("CANCELLED")

    def test_an_invalid_request_generation_is_retired_while_the_scene_is_away(self):
        self.ready(owned=False)
        self.window.scene.session_uid = 99
        self.pump_delivery()
        self.chat._request_generation += 1
        self.assert_refused("CANCELLED")

    def test_a_replaced_grant_generation_is_retired_while_the_scene_is_away(self):
        self.prepare(bound=True)
        self.job._run()
        self.window.scene.session_uid = 99
        self.pump_delivery()
        self.assertEqual(len(self.kept()), 1)
        with context_folder_host._lock:
            context_folder_host._generations[(self.call.chat_id, self.first)] = uuid.uuid4().hex
        self.assert_refused("UNSUPPORTED")

    def test_read_only_retires_a_copy_while_the_scene_is_away(self):
        self.ready()
        self.window.scene.session_uid = 99
        self.pump_delivery()
        self.chat.set_options(approval="READ_ONLY")
        self.assert_refused("READ_ONLY")

    def test_payload_expiry_without_a_hold_reports_expired(self):
        self.prepare(bound=True)
        self.call.expires = self.call.queued_at
        self.job._run()
        self.assert_refused("EXPIRED")

    def test_same_working_command_keeps_a_held_implicit_copy(self):
        self.check_held_selection(explicit=False, switch=False)

    def test_switch_back_retires_a_held_implicit_copy(self):
        self.check_held_selection(explicit=False, switch=True)

    def test_switch_back_keeps_a_held_explicit_copy(self):
        self.check_held_selection(explicit=True, switch=True)

    def check_held_selection(self, *, explicit, switch):
        self.prepare(bound=True, explicit=explicit)
        self.job.start()
        self.job.thread.join(CAP_S)
        self.assertFalse(self.job.thread.is_alive())
        self.assertEqual(len(self.kept()), 1)
        self.modal = True
        self.chat.pump_events()
        self.assertTrue(self.chat._tool_events)
        if switch:
            grant_guard.harness(context_folder_host.make_working, self.chat, self.other)
        grant_guard.harness(context_folder_host.make_working, self.chat, self.first)
        refused = switch and not explicit
        self.assertEqual(len(self.kept()), 0 if refused else 1)
        self.assertFalse(self.events)
        self.modal = False
        if refused:
            self.assert_refused("UNSUPPORTED")
            self.assertEqual(self.events[-1]["error"], cf.REMOVED)
        else:
            self.assert_imported()

    def test_a_late_implicit_payload_stays_retired_after_switch_back(self):
        self.prepare(bound=True)
        entered, release = threading.Event(), threading.Event()
        read_file = cf.ReadOnlyFolder.read_file

        def slow(reader, relative):
            entered.set()
            self.assertTrue(release.wait(CAP_S))
            return read_file(reader, relative)

        with mock.patch.object(cf.ReadOnlyFolder, "read_file", autospec=True, side_effect=slow):
            self.job.start()
            try:
                self.assertTrue(entered.wait(CAP_S))
                for folder_id in (self.other, self.first):
                    grant_guard.harness(context_folder_host.make_working, self.chat, folder_id)
                self.assert_refused("UNSUPPORTED")
            finally:
                release.set()
                self.job.thread.join(CAP_S)
            self.assertFalse(self.job.thread.is_alive())
        self.chat.pump_events()
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.kept(), [])

    def test_queued_failure_without_a_native_binding_has_no_request_checkpoint(self):
        self.ready()
        self.chat.request_checkpoint = "request-before"
        with mock.patch.object(attachment_file, "_brought_in", side_effect=RuntimeError("delivery interrupted")):
            self.chat._pump_events()
        result = self.events[-1]
        self.assertTrue(result["partial_changes_possible"])
        self.assertIsNone(result["request_checkpoint"])
        self.assertIn("Undo history", result["recovery"])
        self.assertEqual(self.kept(), [])

    def test_close_disposes_of_a_copy_while_the_event_is_held(self):
        self.ready()
        self.modal = True
        self.chat._pump_events()
        self.chat.close()
        self.assertFalse(self.call.mutation_started)
        self.assertEqual(self.kept(), [])

    def test_stop_disposes_of_a_copy_before_the_event_is_pumped(self):
        self.ready()
        self.chat.stop()
        self.assertFalse(self.call.mutation_started)
        self.assertEqual(self.kept(), [])

    def test_stop_retires_a_copy_while_the_scene_is_away(self):
        self.ready()
        self.window.scene.session_uid = 99
        self.pump_delivery()
        self.chat.stop()
        self.assert_refused("CANCELLED")

    def test_a_copy_is_read_only_as_its_own_chats(self):
        self.ready()
        copy = self.job._ready_copy
        self.assertEqual(attachment_file.own_copy(copy, self.copies.name), copy.path)
        for other in ("1e4f3e52-9c1a-4d5e-8f7a-2a6b1c3d4e5f", ""):   # Another chat's id; a chat whose id is unknown.
            with self.subTest(other=other), self.assertRaises(ValueError):
                attachment_file.own_copy(copy, other)
        self.job.cancel()


class ArgumentTests(unittest.TestCase):
    def test_relative_path_keeps_the_format_limit_and_exact_spelling(self):
        path = ("a" * 200 + "/") * 5 + "part-" + "b" * 10 + ".glb"
        self.assertEqual(len(path), 1024)
        self.assertEqual(attachment_file.validate({"path": path}), {"path": path})
        with self.assertRaises(ValueError):
            attachment_file.validate({"path": "c" + path})

    def test_usdz_keeps_the_product_refusal_before_admission(self):
        from angelo_agent import one_file_feedback
        from angelo_agent.refusal_codes import error_result

        with self.assertRaises(ValueError) as raised:
            attachment_file.validate({"path": "package.usdz"})
        self.assertEqual(error_result(raised.exception)["refusal_details"]["reason"], one_file_feedback.USDZ)

    def test_a_program_or_document_is_refused_before_a_byte_is_read(self):
        for path in ("run.py", "notes.txt", "setup.exe", "brief.pdf", "x", "scene.blend", "a.svg", "m.gltf"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                attachment_file.validate({"path": path})

    def test_one_source_at_a_time(self):
        reference = "0b1c2d3e-4f50-4a6b-8c7d-8e9fa0b1c2d3"
        for arguments in ({}, {"reference": reference, "path": "a.png"}, {"folder": "Refs"},
                          {"folder": "Refs", "reference": reference}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                attachment_file.validate(arguments)
        self.assertEqual(attachment_file.validate({"folder": "Refs", "path": "a/b.PNG"}),
                         {"folder": "Refs", "path": "a/b.PNG"})

    def test_a_worker_chat_or_a_call_without_a_binding_is_refused_without_reading(self):
        events = []
        chat = SimpleNamespace(emit=lambda kind, data: events.append(data), remote_executor=object(),
                               state={"id": "c"}, store=None, delegate_jobs={})
        call = SimpleNamespace(id="x", arguments={"path": "a.png"})
        attachment_file.run(chat, call)
        self.assertEqual(events[-1]["result"]["error_code"], "UNSUPPORTED")
        chat.remote_executor = None
        with tempfile.TemporaryDirectory(prefix="angelo-no-folders-") as directory:
            chat.store = SimpleNamespace(directory=directory)
            attachment_file.run(chat, call)
        self.assertEqual(events[-1]["result"]["error"], attachment_folder.CHANGED)


class BindingTests(Folder):
    """Exercise the exact admission binding at copy start and on the worker."""

    def setUp(self):
        super().setUp()
        from angelo_agent import context_folder_host as host
        angelo_guard_twin.strict_for(self)
        self.folders = host
        self.chat = SimpleNamespace(emit=lambda kind, data: self.events.append(data), remote_executor=None,
                                    state={"id": self.copies.name},
                                    store=SimpleNamespace(directory=self.copies.parents[1], session_id=self.copies.name),
                                    delegate_jobs={}, version=0)
        self.first = grant_guard.harness(host.attach, self.chat, self.root)
        self.other = grant_guard.harness(host.attach, self.chat, self.outside)
        self.addCleanup(host.detach, self.chat, announce=False)
        self.call = SimpleNamespace(id="b1", chat_id=self.copies.name, arguments={"path": "bracket.stl"},
                                    revoked="", expires=float("inf"))

    def bind(self):
        binding, reason = attachment_folder.bind(
            self.folders._store(self.chat), self.call.chat_id, self.call.arguments)
        self.assertIsNone(reason)
        self.call.folder_binding = binding
        return binding

    def read_bound(self):
        attachment_file.run(self.chat, self.call)
        job = self.chat.delegate_jobs.get(self.call.id)
        if job is not None:
            job.thread.join(CAP_S)
            self.assertFalse(job.thread.is_alive())
        return self.events[-1]["result"]

    def assert_bound_copy(self):
        result = self.read_bound()
        self.assertEqual(result["_copy"].path.read_bytes(), STL)
        attachment_file.discard(result)

    def test_working_folder_is_read_through_the_admitted_grant(self):
        binding = self.bind()
        self.assertEqual(binding.label, self.root.name)
        threads = []
        original = self.folders._workspace

        def workspace(*args, **kwargs):
            threads.append(threading.current_thread())
            return original(*args, **kwargs)

        with mock.patch.object(self.folders, "_workspace", side_effect=workspace):
            self.assert_bound_copy()
        job = self.chat.delegate_jobs[self.call.id]
        self.assertEqual(threads, [job.thread])
        self.assertIs(job.binding, binding)
        self.assertNotEqual(job.thread, threading.main_thread())

    def test_a_working_folder_switch_refuses_the_implicit_binding(self):
        self.bind()
        grant_guard.harness(self.folders.make_working, self.chat, self.other)
        self.assertEqual(self.read_bound()["error"], attachment_folder.CHANGED)
        self.assertEqual(self.kept(), [])

    def test_an_explicit_folder_survives_a_working_folder_switch(self):
        self.call.arguments["folder"] = self.root.name
        self.bind()
        grant_guard.harness(self.folders.make_working, self.chat, self.other)
        self.assert_bound_copy()

    def test_the_worker_keeps_the_admitted_generation(self):
        self.bind()
        real = self.folders._workspace

        def replace_grant(*args, **kwargs):
            with self.folders._lock:
                self.folders._generations[(self.call.chat_id, self.first)] = uuid.uuid4().hex
            return real(*args, **kwargs)

        with mock.patch.object(self.folders, "_workspace", side_effect=replace_grant):
            self.assertEqual(self.read_bound()["error"], cf.REMOVED)
        self.assertEqual(self.kept(), [])

    def test_a_folder_removed_and_attached_again_reads_nothing(self):
        self.call.arguments["folder"] = self.root.name
        self.bind()
        self.folders.detach(self.chat, self.first, announce=False)
        grant_guard.harness(self.folders.attach, self.chat, self.root)
        self.assertEqual(self.read_bound()["error"], attachment_folder.CHANGED)
        self.assertEqual(self.kept(), [])

    def test_a_call_without_a_binding_cannot_use_a_later_grant(self):
        self.assertEqual(self.read_bound()["error"], attachment_folder.CHANGED)
        self.assertEqual(self.kept(), [])


if __name__ == "__main__":
    unittest.main()
