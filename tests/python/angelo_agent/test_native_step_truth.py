# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A chat step says what is true of it: the step whose card waits says it needs you, a plan that changed no scene
does not end with "Changes applied", a finished step says what its report found, and a card names where a file goes
in the person's words (2.2.0 UI/UX audit FX-4, FX-1 and FX-3).

Evidence: the engine export's captures. Above its approval card ("Needs your approval") the step's row read "Queued"
(the row keeps the status it was queued with; the card is the truth, ``approval_wait``), in the engine fix card too,
and in other languages (ja "キュー待ち"). After an export that wrote a file and changed nothing, the turn ended with
the plan-completed notice ("Changes applied · Undo in Angelo reverses them"), while the export's report said nothing in
the scene changed. The same held for a web export or a setting. The export cards said a file goes "in the file
workspace", Angelo's own word for the folder its file tools write in.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ADDON = HERE.parents[2] / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import activity_text, file_place  # noqa: E402


class AwaitingTests(unittest.TestCase):
    def test_the_step_whose_card_waits_needs_you(self):
        row = {"role": "activity", "call_id": "c1", "tool": "angelo_web_export", "status": "queued"}
        self.assertEqual(activity_text.step_status(row), "queued")
        self.assertEqual(activity_text.step_status(dict(row, awaiting=True)), "needs_you")
        self.assertEqual(activity_text.group_status([{"status": "done"}, dict(row, awaiting=True)], False), "needs_you")

    def test_the_transcript_marks_the_awaited_calls_row(self):
        source = (ADDON / "chat_blocks.py").read_text(encoding="utf-8")
        branch = source.split('if role in {"activity", "thinking"}:', 1)[1]
        branch = branch.split("return chat_rows.activity_block", 1)[0]
        self.assertIn("awaiting(controller)", branch)
        self.assertIn('message.get("call_id") == waiting.id', branch)
        self.assertIn("dict(message, awaiting=True)", branch, "display only: the row itself is not changed")


class VerdictTests(unittest.TestCase):
    def test_a_finished_step_says_what_its_report_found(self):
        done = {"role": "activity", "tool": "angelo_engine_export", "status": "done"}
        for verdict, status in (("errors", "problems"), ("fail", "problems"), ("warnings", "warnings"),
                                ("warn", "warnings"), ("clean", "done"), ("pass", "done"), (None, "done")):
            with self.subTest(verdict=verdict):
                self.assertEqual(activity_text.step_status(dict(done, result={"verdict": verdict})), status)
        failed = dict(done, status="failed", result={"verdict": "errors", "error": "x"})
        self.assertEqual(activity_text.step_status(failed), "failed", "a failure stays a failure")
        self.assertEqual(activity_text.group_status([dict(done, result={"verdict": "warnings"}), done], False),
                         "warnings")
        for status in ("problems", "warnings"):
            self.assertIn(status, activity_text.FINISHED)
            self.assertIn(status, activity_text.CHIP)
            self.assertNotEqual(activity_text.status_label(status), activity_text.status_label("done"))


class SceneChangeTests(unittest.TestCase):
    def test_a_plan_that_changed_no_scene_never_ends_changes_applied(self):
        # FX-1's defect was "Changes applied · Undo in Angelo reverses them" after an export that changed nothing.
        # base-gui's plan_notice (merged before native-fbx in 2.2.0) judges a plan by its own receipts and no notice
        # promises Undo, so an export or a read ends with the neutral notice (coordinator ruling on the L1 merge).
        from angelo_agent import plan_notice
        export = {"target": "GODOT", "format": "GLB", "published": True, "verified": True, "verdict": "clean"}
        self.assertEqual(plan_notice.completed(["angelo_engine_export"], [export]), plan_notice.FINISHED)
        self.assertEqual(plan_notice.completed(["angelo_web_export", "angelo_inspect_scene"], [{"success": True}, {}]),
                         plan_notice.FINISHED)
        self.assertNotIn("Changes applied", plan_notice.FINISHED)
        self.assertNotIn("Undo", plan_notice.FINISHED)
        for name in ("providers.py", "codex_plan.py"):
            source = (ADDON / name).read_text(encoding="utf-8")
            self.assertIn("plan_notice.completed(", source, name)   # The receipts choose the closing notice.
            self.assertNotIn("notice(NOT_CERTIFIED)", source, name)   # Never "applied" blindly.


class FilePlaceTests(unittest.TestCase):
    def test_the_place_follows_where_the_chat_writes(self):
        saved = SimpleNamespace(files=SimpleNamespace(root="/projects/castle"), workspace="/chats/c1/workspace")
        unsaved = SimpleNamespace(files=SimpleNamespace(root="/chats/c1/workspace"), workspace="/chats/c1/workspace")
        self.assertTrue(file_place.in_blend_folder(saved))
        self.assertFalse(file_place.in_blend_folder(unsaved))
        self.assertFalse(file_place.in_blend_folder(SimpleNamespace()), "no chat: its own folder")

    def test_file_approval_copy_uses_the_file_location_owner(self):
        from angelo_agent import approvals

        for saved, place in ((True, "your .blend file's folder"), (False, "this chat's own folder")):
            with self.subTest(saved=saved), mock.patch.object(file_place, "in_blend_folder", return_value=saved):
                for value, count in (("x", "1 byte"), ("é", "2 bytes")):
                    args = {"path": "note.txt", "content": value}
                    result = approvals.approval_message("angelo_write_file", args)
                    self.assertEqual(result["title"], "Write note.txt")
                    self.assertEqual(result["body"], f"Save {count} of text in {place}.")
                result = approvals.approval_message("angelo_delete_file", {"path": "check.txt"})
                self.assertEqual(result["title"], "Delete check.txt")
                self.assertEqual(result["body"], f"Remove this file from {place}.")

    def test_an_export_card_says_when_its_file_exists(self):
        """FX-2: the card named one file and the result another (a free name next to an existing one)."""
        import tempfile
        from angelo_agent.ui_text import iface_
        # The card's own function, run from its source (web_export_ui imports Blender-only modules at its top).
        source = ast.parse((ADDON / "web_export_ui.py").read_text(encoding="utf-8"))
        function = next(n for n in source.body if isinstance(n, ast.FunctionDef) and n.name == "approval_message")
        namespace = {"iface_": iface_, "file_place": file_place}
        exec(compile(ast.Module(body=[function], type_ignores=[]), "web_export_ui.py", "exec"), namespace)
        web_export_ui = SimpleNamespace(approval_message=namespace["approval_message"])
        with tempfile.TemporaryDirectory() as folder:
            chat = SimpleNamespace(files=SimpleNamespace(root=folder), workspace=folder)
            Path(folder, "web").mkdir()
            Path(folder, "web", "scene.glb").write_bytes(b"glTF")
            self.assertTrue(file_place.taken("web/scene.glb", chat))
            self.assertFalse(file_place.taken("web/other.glb", chat))
            self.assertFalse(file_place.taken("../outside.glb", chat), "a path the tool refuses says nothing")
            args = {"output": "web/scene.glb", "meshes": 2, "textures": 1, "merge": True}
            with mock.patch.object(file_place, "taken", lambda relative: True):
                warning = web_export_ui.approval_message("angelo_web_export", args)["warning"]
            self.assertIn("web/scene.glb already exists: this writes a new file next to it", warning)
            with mock.patch.object(file_place, "taken", lambda relative: False):
                warning = web_export_ui.approval_message("angelo_web_export", args)["warning"]
            self.assertIn("Nothing is overwritten", warning)

    def test_no_interface_text_says_file_workspace(self):
        """Every translated string is the person's: "the file workspace" is Angelo's word (the model's tools and
        refusals may keep it)."""
        found = []
        for path in sorted(ADDON.glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and ast.unparse(node.func) in {"iface_", "plural_", "n_", "tip_", "rpt_"}:
                    for argument in node.args:
                        if isinstance(argument, ast.Constant) and isinstance(argument.value, str) and any(
                                word in argument.value for word in ("file workspace", "selected workspace")):
                            found.append("%s:%d" % (path.name, node.lineno))
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
