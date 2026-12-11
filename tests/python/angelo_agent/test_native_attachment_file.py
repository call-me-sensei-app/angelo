# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A chat attachment brought into the scene by Angelo (doc/angelo/agent_chat.rst, "Using an attachment in the scene"),
on a stand-in ``bpy``.

Agent scripts can't open the chat's own copy of an attached file (it is in the private state folder), so the one route
is ``angelo_attachment_file``: a deferred tool with which Angelo brings THIS chat's attachment into the scene itself, a
picture as a packed image and a model through the team library's import, and hands no script a file. Covered: only
this chat's attachments by reference id, never a path or another chat's file; the private copy lives only in
``<state>/attachment-copies/<chat id>/`` and is gone once the call ends, nothing in the file workspace every chat
shares; a picture's packed bytes are the attachment's, the same picture comes back as its image, one Undo step; a
``.blend`` or a text file is refused with its route; the model never reads a path (turn context,
``angelo_read_reference``, the result); a refused open of a snapshot or a copy says it was an attachment and names the
route, on POSIX and Windows paths, while every other private path keeps its reason; the call is a scene change that
Auto runs without a card and Ask shows naming the file; agent code cannot write a copy itself.

Why: a 2.1.0 user report (Windows): a script opened ``angelo-agent\\references\\...`` and was refused twice as "private
settings, keys..."; round-1 break-it review: copies in the shared file workspace reached every chat.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import angelo_guard_twin  # noqa: E402  C's authority, as the app's (strict: no scope but the one a test opens).

import copy
import hashlib
import json
import os
import re
import sys
import tempfile
import types
import unittest
import uuid
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import addon_stand_in_import as stand_ins
from host_test_policy import environment_skip

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))


class Scene(dict):
    library = override_library = None


class Image(dict):
    """An image datablock: custom properties, a packed file holding its bytes once packed."""

    def __init__(self, path):
        super().__init__()
        self.filepath = self.filepath_raw = path
        self.name, self.size, self.packed_file, self.packed_files = Path(path).name, (2, 2), None, []
        self.use_fake_user = False
        self._bytes = Path(path).read_bytes()

    def as_pointer(self):
        return id(self)

    def pack(self):   # Blender records the file it packed from in the packed entry too.
        self.packed_file = SimpleNamespace(data=self._bytes)
        self.packed_files = [SimpleNamespace(filepath=self.filepath_raw, packed_file=self.packed_file)]


class Images(list):
    """``bpy.data.images``: ``load`` records what Angelo loaded; ``remove`` takes one out."""

    def load(self, path, check_existing=False):
        assert check_existing is False, "a picture is always loaded anew"
        if not Path(path).is_file():
            raise RuntimeError("Error: Cannot read image")
        image = Image(path)
        self.append(image)
        return image

    def remove(self, image):
        list.remove(self, image)


def fake_bpy():
    bpy = types.ModuleType("bpy")
    bpy.types = types.ModuleType("bpy.types")
    bpy.types.__getattr__ = lambda name: type(name, (), {})
    bpy.props = types.ModuleType("bpy.props")
    handlers = SimpleNamespace(persistent=lambda function: function, depsgraph_update_post=[], load_post=[],
                               save_post=[], exit_pre=[], undo_post=[], redo_post=[])
    timers = SimpleNamespace(register=lambda *a, **k: None, unregister=lambda *a: None,
                             is_registered=lambda *a: False)
    bpy.app = SimpleNamespace(handlers=handlers, timers=timers, background=True, binary_path="/Apps/Angelo",
                              translations=SimpleNamespace(pgettext_iface=lambda text, context=None: text,
                                                           locale="en_US"))
    bpy.data = SimpleNamespace(filepath="", is_dirty=False, scenes=[Scene()], images=Images())
    bpy.app.tempdir = tempfile.mkdtemp(prefix="angelo-attachment-file-") + "/blender_1/"
    original = SimpleNamespace(as_pointer=lambda: 1, is_substep=False)
    stack = SimpleNamespace(active=original, active_index=0, steps=[original])
    manager = SimpleNamespace(windows=[], undo_stack=stack, is_interface_locked=False)
    preferences = SimpleNamespace(edit=SimpleNamespace(use_global_undo=True, undo_steps=32, undo_memory_limit=0))
    bpy.context = SimpleNamespace(window_manager=manager, mode='OBJECT', preferences=preferences)
    bpy.undo_steps = []

    bpy.context.temp_override = lambda **kwargs: nullcontext()
    bpy.ops = SimpleNamespace(ed=SimpleNamespace(undo_history=SimpleNamespace(poll=lambda: True)))
    return bpy


BPY = fake_bpy()
_BEFORE = stand_ins.snapshot()
with mock.patch.dict(sys.modules, {"bpy": BPY, "bpy.types": BPY.types, "bpy.props": BPY.props}):
    from angelo_agent import attachment_file, attachment_import, attachment_refusal, grant_guard  # noqa: E402
    from angelo_agent.references import ReferenceStore  # noqa: E402
    from angelo_agent.script_confinement import PRIVATE  # noqa: E402
    _IMPORTED = stand_ins.imported_since(_BEFORE)
stand_ins.settle(_IMPORTED, BPY)

NAME = attachment_file.TOOL


def with_bpy(function, *args):
    """``function(*args)`` with the stand-in ``bpy`` importable, as the add-on's calls find Blender's."""
    with mock.patch.dict(sys.modules, {"bpy": BPY, "bpy.types": BPY.types, "bpy.props": BPY.props}):
        return function(*args)


class NativeUndo:
    """A receipt double. Exact state and real publication are checked by the compiled GUI fixture."""

    def __init__(self):
        self.pending = None
        self.fail_after = False

    def asset_pending(self):
        return self.pending

    def asset_begin(self, *, one_file, label):
        assert one_file == "image"
        self.pending = SimpleNamespace(label=label, before=copy.deepcopy(BPY.data.images),
                                       state="ACTIVE", closed=False)
        return self.pending

    def asset_status(self, scope):
        return {"schema": 1, "state": scope.state, "published": scope.state == "COMMITTED",
                "restored": scope.state == "RESTORED", "recovery_required": False, "recoverable": False,
                "closed": scope.closed}

    def asset_finish(self, scope, *, keep):
        if keep and not self.fail_after:
            scope.state = "COMMITTED"
            BPY.undo_steps.append(scope.label)
        else:
            BPY.data.images[:] = scope.before
            scope.state = "RESTORED"
        return self.asset_status(scope)

    def asset_close(self, scope):
        self.pending = None
        scope.closed = True
        return self.asset_status(scope)


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00\x00\x00\x02\x00\x00\x00\x02\x08\x02\x00\x00\x00" + b"\x00" * 48
STL = b"solid part\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid part\n"


class Chat:
    """A chat with its own reference store, as ``Controller`` holds one."""

    def __init__(self, state_dir, session=None):
        self.state = {"id": session or str(uuid.uuid4()), "messages": [], "options": {}}
        self.store = SimpleNamespace(session_id=self.state["id"])   # Its session file's name (sessions.SessionStore).
        self.references = ReferenceStore(state_dir, self.state["id"])
        self.turn_attachments, self.remote_executor = [], None
        self.workspace = Path(state_dir) / "workspace"   # The file workspace every chat shares (Controller.workspace).

    def attach(self, folder, name, data):
        source = Path(folder) / name
        source.write_bytes(data)
        record, = self.references.import_images([str(source)])
        self.turn_attachments.append(record)
        return record


def call(reference):
    target = SimpleNamespace(require_window=lambda: None, require_context=lambda context: None)
    return SimpleNamespace(name=NAME, arguments={"reference": reference}, attachment_target=target)


class ContractTests(unittest.TestCase):
    def test_a_deferred_scene_change_that_auto_runs_without_a_card(self):
        from angelo_agent.controller import Controller
        from angelo_agent.plan_kinds import DEFERRED_TOOLS
        from angelo_agent.tool_specs import BOUNDED_MUTATIONS, TOOL_MAP, dynamic_tools
        from angelo_agent import auto_reasons, codex_plan, external_clients, request_path
        self.assertIn(NAME, TOOL_MAP)
        self.assertFalse(TOOL_MAP[NAME]["annotations"]["readOnlyHint"])   # It changes the scene: read-only refuses.
        self.assertTrue(Controller.requires_mutation_checkpoint(SimpleNamespace(), NAME))   # Its checkpoint first.
        self.assertIn(NAME, DEFERRED_TOOLS)
        self.assertNotIn(NAME, {tool["name"] for tool in dynamic_tools()})   # Never by voice.
        self.assertNotIn(NAME, BOUNDED_MUTATIONS)
        # 2.4.0: external apps may import pictures/models from human-granted context folders ({path, folder?}),
        # while chat {reference} ids stay refused up front (EXTERNAL_REFERENCE_REFUSED).
        self.assertNotIn(NAME, external_clients.NEVER_FOR_APPS)
        external = SimpleNamespace(external_client="claude-code", state={"id": "attach-chat", "messages": []})
        refusal = attachment_file._up_front(external, str(uuid.uuid4()))
        self.assertIsNotNone(refusal)
        self.assertEqual(refusal["error"], attachment_file.EXTERNAL_REFERENCE_REFUSED)
        self.assertEqual(refusal["error_code"], "UNSUPPORTED")
        self.assertIn(NAME, codex_plan.IN_TURN_ONLY)   # Its image or objects are what the next script uses.
        self.assertIn(NAME, request_path.NOT_TYPED)
        chat = SimpleNamespace(state={"id": "attach-chat"})
        angelo_guard_twin.automatic(angelo_guard_twin.set, "approval_modes", "attach-chat", "AUTO_BOUNDED")
        self.assertIsNone(auto_reasons.bounded_reason(chat, call(str(uuid.uuid4())), "AUTO_BOUNDED"))
        self.assertEqual(auto_reasons.bounded_reason(chat, call(str(uuid.uuid4())), "ASK"), auto_reasons.NOT_AUTO)
        self.assertTrue(Controller._auto_bounded(chat, call(str(uuid.uuid4())), "AUTO_BOUNDED"))
        self.assertFalse(Controller._auto_bounded(chat, call(str(uuid.uuid4())), "ASK"))

    def test_the_model_is_told_what_comes_back_never_a_path(self):
        for text in (attachment_file.SPEC["description"], attachment_file.ROUTE):
            with self.subTest(text=text[:40]):
                self.assertIn("image", text)
                self.assertIn("objects", text)
                self.assertNotIn("load", text.replace("bpy.data", ""))
        self.assertIn("No file path is returned", attachment_file.SPEC["description"])
        self.assertIn("never a file path", attachment_file.ROUTE)
        self.assertIn("angelo_read_reference", attachment_file.ROUTE)

    def test_only_a_reference_id_is_accepted_never_a_path(self):
        from angelo_agent.tool_specs import validate_call
        good = str(uuid.uuid4())
        self.assertEqual(validate_call(NAME, {"reference": good}), {"reference": good})
        for bad in ("/Users/me/state/references/a/b.png", r"C:\state\references\a\b.png", good.upper(), "", None,
                    "front.png", "../" + good):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_call(NAME, {"reference": bad})

    def test_the_card_names_the_file_and_what_it_never_does(self):
        """Round-1 review item 7: the Ask card names the attachment (or the folder and the path in it)."""
        from angelo_agent import approval_families, approvals, attachment_approvals
        self.assertIs(approval_families.family_module(NAME), attachment_approvals)
        card = approvals.approval_message(NAME, {"reference": str(uuid.uuid4())}, target_labels={"file": "Front.png"})
        self.assertIn("Front.png", card["title"])
        self.assertEqual(attachment_approvals.message(NAME, {})["title"], attachment_approvals.TITLE)   # Unnamed.
        self.assertEqual(card["body"], attachment_approvals.BODY_PICTURE)   # The picture's own case.
        self.assertIn("runs", card["warning"])
        for label, body in (("bracket.STL", attachment_approvals.BODY_MODEL),
                            ("Refs / side/side view.webp", attachment_approvals.BODY_PICTURE),
                            ("Refs \\ part.glb", attachment_approvals.BODY_MODEL),
                            ("notes.blend", attachment_approvals.BODY), ("", attachment_approvals.BODY)):
            with self.subTest(label=label):
                self.assertEqual(attachment_approvals.message(NAME, {}, target_labels={"file": label})["body"], body)
        self.assertIn("Reusing an unchanged image adds no step", attachment_approvals.BODY_PICTURE)
        self.assertIn("Undo removes it in one step", attachment_approvals.BODY_MODEL)
        self.assertEqual(approval_families.approval_kind(NAME), approval_families.SCENE)   # It changes the scene.
        reference = str(uuid.uuid4())
        chat = SimpleNamespace(turn_attachments=[{"path": f"/x/{reference}.png", "name": "Front.png"}],
                               state={"messages": []})
        self.assertEqual(attachment_file.card_target(chat, {"reference": reference}), ("Front.png", None))
        self.assertEqual(attachment_file.card_target(chat, {"reference": str(uuid.uuid4())}), ("", None))

    def test_the_row_names_the_file_once_it_is_in_the_scene(self):
        from angelo_agent import chat_titles
        row = {"role": "activity", "tool": NAME, "status": "completed",
               "result": {"name": "front.png", "image": "front", "scene_changed": True}}
        self.assertEqual(chat_titles.tool_title(row), "Brought in “front.png”")
        from angelo_agent import activity_text   # The chat canvas's row (chat_rows) and the console say the same.
        self.assertEqual(activity_text.step_title(row), "Brought in “front.png”")
        self.assertEqual(activity_text.step_kind(row), "create")   # Its icon: something added to the scene.
        for status, result in (("running", {}), ("failed", {"name": "front.png", "error": "gone"}),
                               ("approval", {}), ("completed", {"error": "gone", "name": "front.png"})):
            with self.subTest(status=status):
                self.assertNotIn("front.png", chat_titles.tool_title(dict(row, status=status, result=result)))
                self.assertNotIn("front.png", activity_text.step_title(dict(row, status=status, result=result)))

    def test_agent_code_cannot_write_a_copy(self):
        with tempfile.TemporaryDirectory() as folder, grant_guard.agent_script():
            with self.assertRaises(grant_guard.Refused):
                attachment_file.write_copy(b"x", ".png", folder)


class BringInTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="angelo-attach-")
        self.state = Path(self.folder) / "state"
        self.state.mkdir()
        patcher = mock.patch.object(attachment_file, "_state_directory", lambda: str(self.state))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.chat = Chat(self.state)
        self.chat.workspace.mkdir()
        self.copies = self.state / attachment_file.FOLDER / self.chat.state["id"]
        from angelo_agent import blender_asset_commit
        self.native = NativeUndo()
        patcher = mock.patch.object(blender_asset_commit, "native_api", return_value=self.native)
        patcher.start()
        self.addCleanup(patcher.stop)
        BPY.data.images.clear()
        BPY.undo_steps.clear()
        stack = BPY.context.window_manager.undo_stack
        stack.active, stack.active_index = stack.steps[0], 0
        del stack.steps[1:]

    def run_tool(self, reference, chat=None):
        return with_bpy(attachment_file.run, chat or self.chat, call(reference))

    def assertNothingKept(self):
        self.assertEqual(list(self.copies.iterdir()) if self.copies.exists() else [], [])
        self.assertEqual(list(self.chat.workspace.iterdir()), [])   # Never the workspace every chat shares.

    def test_a_picture_comes_in_packed_with_its_own_bytes_and_no_path(self):
        record = self.chat.attach(self.folder, "Front view.png", PNG)
        result = self.run_tool(record["id"])
        image, = BPY.data.images
        self.assertEqual((result["image"], result["scene_changed"]), (image.name, True))
        stored = "//" + hashlib.sha256(PNG).hexdigest()[:16] + "-Front view.png"
        self.assertEqual((image.name, image.filepath_raw), ("Front view", stored))
        self.assertEqual([entry.filepath for entry in image.packed_files], [stored])
        self.assertEqual(bytes(image.packed_file.data), PNG)
        self.assertTrue(image.use_fake_user)
        self.assertEqual(result["image_status"], "created")
        self.assertEqual(image[attachment_import.TAG], hashlib.sha256(PNG).hexdigest())
        self.assertEqual(BPY.undo_steps, ["Bring in \u201cFront view\u201d"])
        for key in ("file", "path", "_copy", "_sha256"):
            self.assertNotIn(key, result)
        self.assertNotIn(str(self.state), repr(result))
        self.assertNothingKept()

    def test_the_same_picture_again_is_its_image_unchanged(self):
        record = self.chat.attach(self.folder, "crate.png", PNG)
        first, again = self.run_tool(record["id"]), self.run_tool(record["id"])
        self.assertEqual((again["image"], again["scene_changed"]), (first["image"], False))
        self.assertEqual(again["image_status"], "reused")
        self.assertNotIn("Undo step", again["note"])
        self.assertEqual((len(BPY.data.images), len(BPY.undo_steps)), (1, 1))
        self.assertNothingKept()

    def test_reuse_repairs_private_legacy_paths_in_one_undo_step(self):
        record = self.chat.attach(self.folder, "crate.png", PNG)
        first = self.run_tool(record["id"])
        image, = BPY.data.images
        stored = image.filepath_raw
        for raw, entry in (("/private/copies/image.png", stored), (stored, "C:\\private\\copies\\image.png"),
                           ("//crate.png", "//crate.png")):
            image.filepath_raw, image.packed_files[0].filepath = raw, entry
            before = len(BPY.undo_steps)
            again = self.run_tool(record["id"])
            self.assertEqual((again["image"], again["scene_changed"]), (first["image"], True))
            self.assertEqual(again["image_status"], "repaired")
            self.assertEqual((image.filepath_raw, image.packed_files[0].filepath), (stored, stored))
            self.assertEqual(len(BPY.undo_steps), before + 1)
            self.assertFalse(self.run_tool(record["id"])["scene_changed"])
        self.assertEqual(len(BPY.data.images), 1)
        self.assertNothingKept()

    def test_disabled_or_zero_undo_never_creates_an_image(self):
        record = self.chat.attach(self.folder, "a.png", PNG)
        preferences = BPY.context.preferences.edit
        for setting, value in (("use_global_undo", False), ("undo_steps", 0)):
            with self.subTest(setting=setting), mock.patch.object(preferences, setting, value):
                result = self.run_tool(record["id"])
            self.assertFalse(result["scene_changed"])
            self.assertIn("Global Undo", result["error"])
            self.assertEqual((list(BPY.data.images), BPY.undo_steps), ([], []))
        self.assertNothingKept()

    def test_a_memory_cap_refuses_before_the_stock_push_can_prune_the_previous_step(self):
        record = self.chat.attach(self.folder, "a.png", PNG)
        with mock.patch.object(BPY.context.preferences.edit, "undo_memory_limit", 1):
            result = self.run_tool(record["id"])
        self.assertIn("Undo Memory Limit", result["error"])
        self.assertFalse(result["scene_changed"])
        self.assertEqual((list(BPY.data.images), BPY.undo_steps), ([], []))
        self.assertNothingKept()

    def test_an_unpublished_undo_rolls_back_creation_and_repair(self):
        record = self.chat.attach(self.folder, "a.png", PNG)

        with mock.patch.object(self.native, "fail_after", True):
            result = self.run_tool(record["id"])
        self.assertIn("record its Undo step", result["error"])
        self.assertEqual(result["native_import"], {"published": False, "recoverable": False})
        self.assertFalse(result["scene_changed"])
        self.assertEqual(len(BPY.data.images), 0)
        self.run_tool(record["id"])
        image, = BPY.data.images
        image.filepath_raw = image.packed_files[0].filepath = "//a.png"
        image.use_fake_user = False
        with mock.patch.object(self.native, "fail_after", True):
            result = self.run_tool(record["id"])
        self.assertIn("record its Undo step", result["error"])
        self.assertEqual(result["native_import"], {"published": False, "recoverable": False})
        self.assertFalse(result["scene_changed"])
        image, = BPY.data.images
        self.assertEqual((image.filepath_raw, image.packed_files[0].filepath, image.use_fake_user),
                         ("//a.png", "//a.png", False))
        self.assertEqual(len(BPY.undo_steps), 1)
        self.assertNothingKept()

    def test_distinct_packed_images_with_the_same_name_have_distinct_unpack_destinations(self):
        import importlib
        shared = with_bpy(importlib.import_module, "angelo_agent.team_library_import")
        destinations = []
        for data in (PNG, PNG + b"other pixels"):
            item = Path(self.folder) / "item.png"
            item.write_bytes(data)
            image = Image(item)
            image.pack()
            shared.beside_document(image)
            self.assertEqual(image.filepath_raw, image.packed_files[0].filepath)
            self.assertRegex(image.filepath_raw, r"^//[0-9a-f]{16}-item\.png$")
            destinations.append(image.filepath_raw)
        self.assertNotEqual(*destinations)

    def test_a_picture_whose_packed_bytes_differ_is_removed_and_said(self):
        record = self.chat.attach(self.folder, "a.png", PNG)
        with mock.patch.object(Image, "pack", lambda image: setattr(image, "packed_file", SimpleNamespace(data=b"x"))):
            result = self.run_tool(record["id"])
        self.assertIn("packed picture isn't the attached file", result["error"])
        self.assertEqual((list(BPY.data.images), BPY.undo_steps, result["scene_changed"]), ([], [], False))
        self.assertNothingKept()

    def test_a_model_comes_in_through_the_import_and_comes_back_as_objects(self):
        record = self.chat.attach(self.folder, "Bracket.stl", STL)
        seen = []

        def imported(path, facts, title, *, target):
            seen.append((Path(path).parent.parent, Path(path).read_bytes(), facts["format"], title))
            return {"success": True, "collection": "Attached \u00b7 Bracket", "object_count": 1, "types": {"MESH": 1},
                    "objects": [{"name": "Bracket", "type": "MESH"}], "changes": {"added": ["Bracket"]}}
        with mock.patch.object(attachment_import, "model", imported):
            result = self.run_tool(record["id"])
        self.assertEqual(seen, [(self.copies.resolve(), STL, "stl", "Bracket")])
        self.assertEqual((result["objects"], result["collection"], result["scene_changed"]),
                         (["Bracket"], "Attached \u00b7 Bracket", True))
        self.assertNotIn("image", result)
        self.assertNothingKept()

    def test_a_blend_or_a_text_file_is_refused_with_its_route(self):
        blend = self.chat.attach(self.folder, "scene.blend", b"BLENDER-v504" + b"\x00" * 64)
        result = self.run_tool(blend["id"])
        self.assertIn(".blend", result["error"])
        self.assertIn(attachment_import.SUPPORTED, result["error"])
        self.assertNotIn("team library", result["error"])
        notes = self.chat.attach(self.folder, "notes.txt", b"walls are 4 m")
        self.assertEqual(self.run_tool(notes["id"])["error"], attachment_file.TEXT % notes["id"])
        from angelo_agent import tool_specs   # The call it suggests is one the read tool accepts (Codex review, S).
        suggested = json.loads(re.search(r"angelo_read_reference (\{.*?\})", attachment_file.TEXT % notes["id"]).group(1))
        tool_specs.validate_call("angelo_read_reference", suggested)
        self.assertEqual(list(BPY.data.images), [])
        self.assertNothingKept()

    def test_a_script_cannot_aim_the_copy_at_another_folder_or_chat(self):
        """Round-1 review item 3: the snapshot folder is rebuilt from the state folder and the chat's own id, so a
        script that points the chat's reference store elsewhere (another chat's transcript in sessions/) gets nothing."""
        mine = self.chat.attach(self.folder, "crate.png", PNG)
        sessions = self.state / "sessions"
        sessions.mkdir()
        other = str(uuid.uuid4())
        (sessions / (other + ".json")).write_text('{"secret": "another chat"}', encoding="utf-8")
        self.chat.references.directory = sessions   # What a script can change in place.
        self.chat.turn_attachments.append({"path": str(sessions / (other + ".json")), "name": "x.json", "kind": "file"})
        self.assertEqual(self.run_tool(other)["error"], attachment_file.GONE)
        self.assertNothingKept()
        self.assertTrue(self.run_tool(mine["id"])["image"])   # Its own file still comes.
        self.chat.state["id"] = other   # The chat's id changed in place: it disagrees with its session file.
        self.assertEqual(self.run_tool(mine["id"])["error"], attachment_file.GONE)

    def test_another_chats_attachment_or_an_unknown_id_is_refused(self):
        other = Chat(self.state)
        record = other.attach(self.folder, "secret.png", PNG)
        for reference in (record["id"], str(uuid.uuid4())):
            with self.subTest(reference=reference):
                self.assertEqual(self.run_tool(reference)["error"], attachment_file.NOT_ATTACHED)
        self.assertEqual(list(BPY.data.images), [])
        self.assertNothingKept()

    def test_an_earlier_messages_attachment_counts_and_a_gone_file_says_so(self):
        record = self.chat.attach(self.folder, "a.png", PNG)
        self.chat.turn_attachments = []
        self.chat.state["messages"].append({"role": "user", "references": [record]})
        self.assertTrue(self.run_tool(record["id"])["image"])
        Path(record["path"]).unlink()
        self.assertEqual(self.run_tool(record["id"])["error"], attachment_file.GONE)

    def test_a_linked_copies_folder_is_refused(self):
        if os.name == "nt":
            self.skipTest(environment_skip("POSIX symlinks: a Windows junction needs its own fixture"))
        elsewhere = Path(self.folder) / "elsewhere"
        elsewhere.mkdir()
        (self.state / attachment_file.FOLDER).symlink_to(elsewhere, target_is_directory=True)
        record = self.chat.attach(self.folder, "a.png", PNG)
        self.assertIn("error", self.run_tool(record["id"]))
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_a_worker_chat_is_refused(self):
        from angelo_agent.refusal_codes import RefusalError
        record = self.chat.attach(self.folder, "a.png", PNG)
        self.chat.remote_executor = object()
        with self.assertRaises(RefusalError):
            self.run_tool(record["id"])

    def test_the_chats_copies_folder_goes_with_the_chat(self):
        self.copies.mkdir(parents=True)
        (self.copies / ".angelo-attachment-left.png").write_bytes(PNG)   # An interrupted call's copy.
        attachment_file.forget(self.state, self.chat.state["id"])
        self.assertFalse(self.copies.exists())
        attachment_file.forget(self.state, "not-an-id")   # Nothing else is ever removed.
        self.assertTrue(self.state.exists())

    def test_a_pending_results_copy_path_is_only_ever_a_copy_of_this_module(self):
        """A pending result needs the created file's identity and the owning chat."""
        self.copies.mkdir(parents=True)
        owned = attachment_file.write_copy(PNG, ".png", self.copies.resolve())
        own = owned.path
        sessions = self.state / "sessions"
        sessions.mkdir()
        others = [sessions / "other-chat.json", self.copies / "other-chat.json",
                  self.state / attachment_file.FOLDER / (attachment_file.TEMPORARY + "x.png"),   # Not in a chat folder.
                  self.state / attachment_file.FOLDER / "not-a-chat" / (attachment_file.TEMPORARY + "x.png"),
                  Path(self.folder) / (attachment_file.TEMPORARY + "x.png")]
        for other in others:
            other.parent.mkdir(parents=True, exist_ok=True)
            other.write_bytes(PNG)
        if os.name == "posix":
            link = self.copies / (attachment_file.TEMPORARY + "link.png")
            link.symlink_to(sessions / "other-chat.json")
            others.append(link)
        self.assertEqual(attachment_file.own_copy(owned, self.copies.name), own)
        for other in others:
            with self.subTest(other=other):
                with self.assertRaises(ValueError):
                    attachment_file.own_copy(other, self.copies.name)
                result = {"reference": "r", "_copy": str(other), "_sha256": "0" * 64}
                self.assertEqual(attachment_file.bring_in(dict(result))["error"], attachment_file.GONE)
                attachment_file.discard(dict(result))
                self.assertTrue(os.path.lexists(other), "never removed: not a copy")
        self.assertEqual(list(BPY.data.images), [])
        attachment_file.discard({"_copy": owned})
        self.assertFalse(own.exists())

    def test_exclusive_create_leaves_an_existing_file_at_the_candidate_name(self):
        self.copies.mkdir(parents=True)
        occupied = self.copies / (attachment_file.TEMPORARY + "occupied.png")
        occupied.write_bytes(b"previous file")
        with mock.patch.object(attachment_file.secrets, "token_hex", return_value="occupied"):
            with self.assertRaises(FileExistsError):
                attachment_file.write_copy(PNG, ".png", self.copies.resolve())
        self.assertEqual(occupied.read_bytes(), b"previous file")

    def test_missing_descriptor_identity_cleans_the_exclusive_directory(self):
        from angelo_agent import document_file_identity
        self.copies.mkdir(parents=True)
        unrelated = self.copies / "keep.txt"
        unrelated.write_bytes(b"existing data")
        with mock.patch.object(document_file_identity, "identity_of", return_value=None):
            with self.assertRaises(OSError):
                attachment_file.write_copy(PNG, ".png", self.copies.resolve())
        self.assertEqual(list(self.copies.iterdir()), [unrelated])

    def test_private_copy_guard_refusal_leaves_the_file_for_retry(self):
        from angelo_agent import one_file_cleanup, owned_paths

        self.copies.mkdir(parents=True)
        folder = self.copies.resolve()
        copy = attachment_file.write_copy(PNG, ".png", folder)

        def may_write(path):
            return not Path(path).parent.name.startswith(attachment_file.TEMPORARY)

        with mock.patch.object(owned_paths, "_MAY_WRITE", side_effect=may_write), \
             mock.patch.object(one_file_cleanup, "retain_copy") as retain:
            with self.assertRaises(PermissionError):
                attachment_file.write_copy(PNG, ".png", folder)
            with self.assertRaises(PermissionError):
                attachment_file.own_copy(copy, self.copies.name)
            attachment_file.remove_copy(copy)
            retain.assert_called_once_with(copy, None)
            self.assertEqual(copy.path.read_bytes(), PNG)
            self.assertEqual(list(folder.iterdir()), [copy.path.parent])

        attachment_file.remove_copy(copy)
        self.assertNothingKept()

    def test_copy_cleanup_can_retry_after_the_file_is_removed(self):
        from angelo_agent import owned_paths

        self.copies.mkdir(parents=True)
        copy = attachment_file.write_copy(PNG, ".png", self.copies.resolve())
        owner = copy.path.parent
        with mock.patch.object(owned_paths.os, "rmdir", side_effect=PermissionError), \
             mock.patch.object(owned_paths, "disown") as disown:
            attachment_file.remove_copy(copy)
            self.assertFalse(copy.path.exists())
            self.assertTrue(owner.is_dir())
            disown.assert_not_called()
        attachment_file.remove_copy(copy)
        self.assertFalse(owner.exists())

    def test_discard_leaves_a_replacement_at_the_copy_name(self):
        self.copies.mkdir(parents=True)
        owned = attachment_file.write_copy(PNG, ".png", self.copies.resolve())
        owned.path.rename(owned.path.with_suffix(".bak"))
        owned.path.write_bytes(b"replacement file")
        with self.assertRaises(ValueError):
            attachment_file.own_copy(owned, self.copies.name)
        attachment_file.discard({"_copy": owned})
        self.assertEqual(owned.path.read_bytes(), b"replacement file")


class InspectTests(unittest.TestCase):
    def inspect(self, data, suffix=".bin"):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ("f" + suffix)
            path.write_bytes(data)
            return attachment_import.inspect(path)

    def test_stl_and_ply_are_models_from_their_content(self):
        self.assertEqual(self.inspect(STL)["format"], "stl")
        binary = b"\x00" * 80 + (1).to_bytes(4, "little") + b"\x00" * 50
        self.assertEqual(self.inspect(binary)["format"], "stl")
        ply = b"ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nend_header\n0\n1\n2\n"
        self.assertEqual(self.inspect(ply)["format"], "ply")

    def test_a_file_that_isnt_what_it_says_is_refused_by_name_of_what_is(self):
        for data in (b"ply\nformat ascii 1.0\nelement vertex 99999999\nend_header\n",   # More than it holds.
                     b"ply\nformat zip 1.0\nelement vertex 1\nend_header\n0\n",   # No format Blender reads.
                     b"\x00" * 80 + (9).to_bytes(4, "little") + b"\x00" * 50,   # A count its size doesn't hold.
                     b"#!/bin/sh\nrm -rf /\n"):
            with self.subTest(data=data[:24]), self.assertRaises(attachment_import.Refused) as caught:
                self.inspect(data)
            self.assertNotIn("team library", str(caught.exception))


class WhatTheModelReadsTests(unittest.TestCase):
    def test_no_private_path_in_the_turn_or_a_read(self):
        with tempfile.TemporaryDirectory() as folder:
            chat = Chat(Path(folder) / "state")
            text = chat.attach(folder, "notes.txt", b"hello")
            picture = chat.attach(folder, "front.png", PNG)
            context = chat.references.prompt_context([text, picture])
            self.assertNotIn(folder, repr(context))
            read = chat.references.read(picture)
            self.assertNotIn(folder, repr(read))
            self.assertIn(NAME, read["note"])
        self.assertIn(NAME, attachment_file.turn_note([picture]))
        self.assertEqual(attachment_file.turn_note([]), "")


class RefusalTests(unittest.TestCase):
    ID, CHAT = "0b1c2d3e-4f50-4a6b-8c7d-8e9fa0b1c2d3", "11111111-2222-4333-8444-555555555555"

    def test_a_posix_snapshot_is_said_as_an_attachment(self):
        state = "/Users/me/Library/Application Support/Angelo/5.3/config/angelo-agent"
        text = "ScriptConfined: %s (%s/references/%s/%s.png)" % (PRIVATE, state, self.CHAT, self.ID)
        said = attachment_refusal.explain(text, state)
        self.assertIn('angelo_attachment_file {"reference": "%s"}' % self.ID, said)
        self.assertNotIn("settings, keys", said)
        self.assertNotIn(state, said)

    def test_a_windows_snapshot_with_backslashes_and_another_case_is_said_too(self):
        state = r"C:\Users\Me\AppData\Roaming\Angelo\5.3\config\angelo-agent"
        path = r"c:\users\me\appdata\roaming\angelo\5.3\config\ANGELO-AGENT\references\%s\%s.PNG" % (self.CHAT, self.ID)
        said = attachment_refusal.explain("%s (%s)" % (PRIVATE, path), state, windows=True)
        self.assertIn(self.ID, said)
        mixed = state.replace("\\", "/") + "/references/" + self.CHAT + "\\" + self.ID + ".png"
        self.assertIn(self.ID, attachment_refusal.explain("%s (%s)" % (PRIVATE, mixed), state, windows=True))

    def test_the_folder_itself_says_the_route_without_an_id(self):
        state = "/s/angelo-agent"
        for path in (state + "/references", state + "/references/" + self.CHAT,
                     state + "/attachment-copies/%s/.angelo-attachment-1.png" % self.CHAT):
            with self.subTest(path=path):
                said = attachment_refusal.explain("%s (%s)" % (PRIVATE, path), state)
                self.assertEqual(said, attachment_refusal.FOLDER)

    def test_every_other_private_path_keeps_its_reason(self):
        state = "/s/angelo-agent"
        for path in (state + "/connections.json", "/elsewhere/references/%s/%s.png" % (self.CHAT, self.ID),
                     state + "/references/../connections.json", state + "/references/not-a-chat/x.png",
                     "a descriptor the script didn't make (one of Angelo's pipes or streams)"):
            with self.subTest(path=path):
                text = "%s (%s)" % (PRIVATE, path)
                self.assertEqual(attachment_refusal.explain(text, state), text)

    def test_a_script_result_is_explained_wherever_it_carries_the_refusal(self):
        state = "/s/angelo-agent"
        refusal = "%s (%s/references/%s/%s.png)" % (PRIVATE, state, self.CHAT, self.ID)
        result = {"error": "ScriptConfined: " + refusal, "output": "caught: " + refusal + "\n",
                  "result": {"failures": [refusal]}, "success": False}
        said = attachment_refusal.explain_result(result, state)
        for value in (said["error"], said["output"], said["result"]["failures"][0]):
            self.assertIn(self.ID, value)
            self.assertNotIn(state, value)
        plain = {"success": True, "output": "ok"}
        self.assertIs(attachment_refusal.explain_result(plain, state), plain)

    def test_the_person_reads_an_attachment_headline_not_settings_or_keys(self):
        from angelo_agent import activity_text
        said = attachment_refusal.FILE.format(id=self.ID)
        self.assertEqual(activity_text.friendly_error("ScriptConfined: " + said), attachment_refusal.PERSON)
        self.assertEqual(activity_text.friendly_error(attachment_refusal.FOLDER), attachment_refusal.PERSON)
        self.assertEqual(activity_text.friendly_error("ScriptConfined: " + PRIVATE), PRIVATE)


if __name__ == "__main__":
    unittest.main()
