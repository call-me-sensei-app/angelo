# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Text an importer or Blender writes never carries a local path to the model (2.2.0 review r2 M3).

Blender's importers name the file they read in their errors (FBX: "No 'GlobalSettings' found in file %r"; an image
load: "Cannot read '%s'"), and the bring-in route passed that text on: the chat's private copy
``<state>/attachment-copies/<chat>/.angelo-attachment-<hex>.fbx``, user name included, reached the model. Covered:
``attachment_refusal.without_paths`` (every spelling: as given, resolved, either separator and case-folded on
Windows, ``%r``'s doubled backslashes; longest first; the home folder as ``~``), ``attachment_file.bring_in`` for each
way an import fails, and the team library's native failure and host result.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from host_test_policy import environment_skip
from host_waits import CAP_S   # A completion wait's cap: only a hang reaches it.

from test_native_attachment_file import BPY, STL, Chat, attachment_file, attachment_import, attachment_refusal, call, \
    with_bpy


class WithoutPaths(unittest.TestCase):
    def test_every_spelling_of_a_named_path_is_its_label(self):
        path = "/Users/ana/Library/Application Support/Angelo/state/attachment-copies/c/.angelo-attachment-1.fbx"
        for text in ("No 'GlobalSettings' found in file %r" % path, "Cannot read '%s': No such file" % path,
                     "failed: %s." % path):
            with self.subTest(text=text):
                said = attachment_refusal.without_paths(text, [(path, "bracket.fbx")], windows=False, home="/Users/ana")
                self.assertIn("bracket.fbx", said)
                self.assertNotIn("/Users", said)
                self.assertNotIn("ana", said)

    def test_windows_spellings_and_case(self):
        path = r"C:\Users\Ana\AppData\Roaming\Angelo\state\attachment-copies\c\.angelo-attachment-1.fbx"
        texts = ["file %r" % path, "file " + path.replace("\\", "/"), "file " + path.upper(), "file " + path]
        for text in texts:
            with self.subTest(text=text):
                said = attachment_refusal.without_paths(text, [(path, "bracket.fbx")], windows=True,
                                                        home=r"C:\Users\Ana")
                self.assertEqual(said, "file " + ("'bracket.fbx'" if text.startswith("file '") else "bracket.fbx"))

    def test_the_longest_path_wins_and_the_home_folder_goes_last(self):
        named = [("/home/ana/state/copies/x.fbx", "x.fbx"), ("/home/ana/state", "Angelo's private folder")]
        said = attachment_refusal.without_paths(
            "a /home/ana/state/copies/x.fbx b /home/ana/state/other c /home/ana/Desktop/y.fbx", named, windows=False,
            home="/home/ana")
        self.assertEqual(said, "a x.fbx b Angelo's private folder/other c ~/Desktop/y.fbx")

    def test_other_text_is_unchanged(self):
        for text in ("", "No path here.", None, 3):
            self.assertEqual(attachment_refusal.without_paths(text, [("/a/b", "b")], windows=False, home="/h"), text)


class BringInSaysNoPath(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="angelo-attach-paths-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.state = Path(self.folder) / "state"
        self.state.mkdir()
        for patcher in (mock.patch.object(attachment_file, "_state_directory", lambda: str(self.state)),
                        mock.patch.dict(os.environ, {"HOME": self.folder, "USERPROFILE": self.folder})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.chat = Chat(self.state)
        self.chat.workspace.mkdir()
        BPY.data.images.clear()
        BPY.undo_steps.clear()

    def run_failing(self, failure):
        """The attached STL brought in by an importer that fails with ``failure(copy path)``."""
        record = self.chat.attach(self.folder, "Bracket.stl", STL)
        reviewed = call(record["id"])

        def imported(path, _facts, _title, *, target):
            self.assertIs(target, reviewed.attachment_target)
            raise failure(str(path))
        with mock.patch.object(attachment_import, "model", imported):
            return with_bpy(attachment_file.run, self.chat, reviewed)

    def assertSaysNoPath(self, result):
        text = repr(result).casefold()
        for private in {self.folder, os.path.realpath(self.folder)}:
            for spelling in (private, private.replace("\\", "\\\\"), private.replace("\\", "/"),
                             Path(private).name):
                self.assertNotIn(spelling.casefold(), text)
        for fragment in ("attachment-copies", ".angelo-attachment-"):
            self.assertNotIn(fragment, text)
        self.assertIn("Bracket.stl", result["error"])

    def test_an_importer_error_naming_the_copy(self):
        from angelo_agent.team_library_files import ImportFailed, NotImported, Refused
        failures = {
            "runtime_repr": lambda path: RuntimeError("Error: No 'GlobalSettings' found in file %r" % path),
            "runtime_resolved": lambda path: RuntimeError("Cannot read '%s'" % os.path.realpath(path)),
            "folder": lambda path: OSError("Permission denied: '%s'" % Path(path).parent),
            "import_failed": lambda path: ImportFailed("Couldn't import %s. Nothing from it was kept." % path,
                                                       scene_unchanged=True),
            "refused": lambda path: Refused("Not a model: %s" % path),
            "not_imported": lambda path: NotImported("Leave edit mode: %s" % path),
        }
        for name, failure in failures.items():
            with self.subTest(name):
                self.assertSaysNoPath(self.run_failing(failure))

    def test_an_unsuccessful_import_result_naming_the_copy(self):
        record = self.chat.attach(self.folder, "Bracket.stl", STL)
        reviewed = call(record["id"])

        def imported(path, _facts, _title, *, target):
            self.assertIs(target, reviewed.attachment_target)
            return {"success": False, "error_code": "UNSUPPORTED", "scene_changed": False,
                    "error": "The file %s contained no scene objects." % path,
                    "summary": "Blender could not import %r from %s." % (str(path), path.parent)}
        with mock.patch.object(attachment_import, "model", imported):
            result = with_bpy(attachment_file.run, self.chat, reviewed)
        self.assertSaysNoPath(result)
        self.assertIn("'Bracket.stl' from Angelo's private copies", result["summary"])

    @unittest.skipUnless(hasattr(os, "mkfifo"), environment_skip("FIFOs are POSIX"))
    def test_a_snapshot_swapped_for_a_fifo_is_refused_without_waiting(self):
        """Review r2 N2: the snapshot is opened without blocking and read only as a regular file."""
        import threading
        record = self.chat.attach(self.folder, "Bracket.stl", STL)
        snapshot, = [path for path in (self.state / "references").rglob(record["id"] + ".*")]
        snapshot.unlink()
        os.mkfifo(snapshot)
        results = []
        worker = threading.Thread(target=lambda: results.append(
            with_bpy(attachment_file.run, self.chat, call(record["id"]))), daemon=True)
        worker.start()
        worker.join(CAP_S)
        self.assertFalse(worker.is_alive(), "never waits on a FIFO")
        self.assertIn("error", results[0])
        self.assertFalse(results[0]["scene_changed"])

    def test_a_call_refused_from_its_records_takes_no_checkpoint(self):
        """Review r2 N1: the controller takes a mutation checkpoint only when the call can change the scene."""
        from types import SimpleNamespace
        model = self.chat.attach(self.folder, "Bracket.stl", STL)
        notes = self.chat.attach(self.folder, "notes.txt", b"walls are 4 m")
        gone = self.chat.attach(self.folder, "gone.stl", STL)
        for path in (self.state / "references").rglob(gone["id"] + ".*"):
            path.unlink()

        def up_front(arguments):
            return attachment_file.refused_up_front(self.chat, SimpleNamespace(name=attachment_file.TOOL,
                                                                               arguments=arguments))
        self.assertFalse(up_front({"reference": model["id"]}))
        for refused in ({"reference": notes["id"]}, {"reference": gone["id"]}, {"reference": "not-attached"}):
            with self.subTest(refused):
                self.assertTrue(up_front(refused))
        self.assertFalse(up_front({"folder": "f", "path": "bracket.stl"}), "a folder file is read before it is judged")
        self.assertFalse(attachment_file.refused_up_front(self.chat, SimpleNamespace(name="angelo_create_cube",
                                                                                     arguments={})))

    def test_a_file_restored_after_the_check_is_still_refused_without_its_checkpoint(self):
        """The run returns the checked verdict: no import can skip the checkpoint the check skipped (Codex, S)."""
        from types import SimpleNamespace
        gone = self.chat.attach(self.folder, "gone.stl", STL)
        stored = {path: path.read_bytes() for path in (self.state / "references").rglob(gone["id"] + ".*")}
        for path in stored:
            path.unlink()
        checked = SimpleNamespace(id="c", name=attachment_file.TOOL, arguments={"reference": gone["id"]})
        self.assertTrue(attachment_file.refused_up_front(self.chat, checked))
        for path, data in stored.items():   # Back before the run.
            path.write_bytes(data)
        result = with_bpy(attachment_file.run, self.chat, checked)
        self.assertEqual((result["error"], result["scene_changed"]), (attachment_file.GONE, False))


class TeamLibraryFailureText(unittest.TestCase):
    def test_the_failure_text_says_the_file_by_its_title(self):
        import importlib
        from angelo_agent import blender_asset_commit as commit
        from angelo_agent import material_display_sync, scene_signature, team_library_host
        from angelo_agent.team_library_files import ImportFailed
        from test_native_asset_stock_transaction import Native

        team_library_import = with_bpy(importlib.import_module, "angelo_agent.team_library_import")
        path = os.path.join(os.path.abspath(os.sep), "Users", "ana", "Library", "Caches", "Angelo", "team", "model.fbx")
        raw = RuntimeError("Error: No 'GlobalSettings' found in file %r in directory %r" % (path, Path(path).parent))
        collection = object()
        root = SimpleNamespace(collection=SimpleNamespace(children=mock.Mock()),
                               children=[SimpleNamespace(collection=collection)])
        layer = SimpleNamespace(update=mock.Mock(), layer_collection=root, active_layer_collection=root)
        context = SimpleNamespace(scene=object(), view_layer=layer, temp_override=lambda **_: nullcontext())
        bpy = SimpleNamespace(context=context, data=SimpleNamespace(collections=SimpleNamespace(new=lambda _: collection)))
        api = Native()
        with mock.patch.object(team_library_import, "bpy", bpy), \
             mock.patch.object(team_library_import, "_view3d", return_value=(None, None)), \
             mock.patch.object(team_library_import, "importer_available", return_value=True), \
             mock.patch.object(team_library_import, "require_import_undo"), \
             mock.patch.object(scene_signature, "scene_signature"), \
             mock.patch.object(team_library_import, "_ids"), mock.patch.object(team_library_import, "_scene_state"), \
             mock.patch.object(material_display_sync, "known"), \
             mock.patch.object(team_library_import, "_run_importer", side_effect=raw) as reader, \
             mock.patch.object(commit, "_recovery_owner", None), mock.patch.object(commit, "native_api", return_value=api), \
             mock.patch.object(api, "asset_begin", return_value=api.scope):
            with self.assertRaises(ImportFailed) as refusal:
                team_library_import.import_into_scene(mock.Mock(checkpoint=None), path,
                                                     {"format": "fbx", "kind": "model"}, {"title": "Crate"})
        reader.assert_called_once_with("fbx", path)
        self.assertIn(("finish", False), api.calls)
        result = team_library_host._finish_failure(refusal.exception, True)
        self.assertIs(result["scene_changed"], False)
        for text in (str(refusal.exception), result["error"]):
            for fragment in (path, str(Path(path).parent), "Users", "Caches", "model.fbx"):
                self.assertNotIn(fragment.casefold(), text.casefold())
            self.assertIn("'Crate'", text)
            self.assertIn("the download folder", text)
            self.assertTrue(text.endswith("The prior state was restored."))

    def test_usd_dependency_refusals_omit_the_asset_name_and_path(self):
        import importlib
        from angelo_agent.team_library_files import Refused

        team_library_import = with_bpy(importlib.import_module, "angelo_agent.team_library_import")

        class PrimSpec:
            pass

        class AttributeSpec:
            typeName = "asset"
            default = "textures/paint.png"

            def ListInfoKeys(self):
                return ("default",)

        model_path = "models/fixture.usda"
        spec_path = "/Model.paint"
        for dependencies, reason in (({"parts/trim.usda"}, "names a separate composition layer"),
                                     (set(), "authors an asset-typed attribute")):
            with self.subTest(reason=reason):
                sdf_layer = mock.Mock()
                sdf_layer.pseudoRoot.ListInfoKeys.return_value = ()
                sdf_layer.GetCompositionAssetDependencies.return_value = dependencies
                sdf_layer.ListAllTimeSamples.return_value = []
                sdf_layer.Traverse.side_effect = lambda root, visit: visit(spec_path)
                sdf_layer.GetObjectAtPath.return_value = AttributeSpec()
                find_or_open = mock.Mock(return_value=sdf_layer)
                sdf = SimpleNamespace(Layer=SimpleNamespace(FindOrOpen=find_or_open),
                                      Path=SimpleNamespace(absoluteRootPath="/"), PrimSpec=PrimSpec,
                                      AttributeSpec=AttributeSpec,
                                      ValueTypeNames=SimpleNamespace(Asset="asset", AssetArray="asset[]"))
                with mock.patch.dict(sys.modules, {"pxr": SimpleNamespace(Sdf=sdf)}):
                    with self.assertRaises(Refused) as caught:
                        team_library_import.check_usd(model_path, {"format": "usda"})
                self.assertEqual(str(caught.exception),
                                 "This USD file %s; only static, self-contained USD files are imported." % reason)
                find_or_open.assert_called_once_with(model_path)
                if dependencies:
                    sdf_layer.Traverse.assert_not_called()
                else:
                    sdf_layer.GetObjectAtPath.assert_called_once_with(spec_path)

    def test_an_unreadable_text_attachment_is_said_without_its_path(self):
        chat = Chat(Path(tempfile.mkdtemp(prefix="angelo-ref-error-")))
        record = chat.attach(Path(tempfile.mkdtemp(prefix="angelo-ref-src-")), "notes.txt", b"walls are 4 m")
        store = chat.references
        private = str(store.checked_path(record))
        with mock.patch.object(type(store), "content", side_effect=FileNotFoundError(2, "No such file", private)):
            part, = store.prompt_context([record])
        self.assertEqual(part["error"], "No such file")
        self.assertNotIn(private, repr(part))

    def test_a_missing_snapshot_does_not_abort_other_excerpts(self):
        with tempfile.TemporaryDirectory(prefix="angelo-reference-") as root:
            chat = Chat(Path(root))
            first = chat.attach(root, "gone.txt", b"will disappear")
            second = chat.attach(root, "plan.txt", b"walls are 4 m")
            private = chat.references.checked_path(first)
            private.unlink()
            refused, excerpt = chat.references.prompt_context([first, second])
        self.assertEqual(refused["reference"], first["id"])
        self.assertIn("error", refused)
        self.assertNotIn(str(private), repr(refused))
        self.assertEqual(excerpt["text_excerpt"], "walls are 4 m")


if __name__ == "__main__":
    unittest.main()
