# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Open checks a linked asset again before reading any byte of it (``engine_link_import.recheck``;
doc/angelo/engine_link.rst, "Saving and working files"), on a stand-in ``bpy`` with real project folders.

An engine's request is checked when its editor names the asset (``engine_link_assets.inside``: in the project, never
Angelo's working folder, by identity). A link in the project can be retargeted while the request card waits; before
2.3.0 Open then hashed (and imported) whatever the link named by then. Now Open runs the same check again on the
timed lookup path and reads only the checked path: an alias retargeted out of the project, a target hard-linked into
the working folder after admission, and an FBX folder that no longer leads to the checked file are refused, nothing
read; an unchanged asset (a glTF's engine-spelled path, an FBX's resolved folder) opens as before; a check past its
time is refused as unreadable. Accept declines the request with the reason and raises. Every later read is bound
to the checked file: the digest through a descriptor that is it, the import between two identity checks (retargeted
after the check: never imported; during the import: nothing saved), an asset .blend's load by Blender's own read
record. A glTF opens from the path the engine named, its sidecar beside that path, with a stamp of the checked bytes.
The request card reads no byte of the asset.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import hashlib
import json
import os
import struct
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest import mock

import addon_stand_in_import as stand_ins

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))


def fake_bpy():
    bpy = types.ModuleType("bpy")
    bpy.types = types.ModuleType("bpy.types")
    bpy.types.__getattr__ = lambda name: type(name, (), {})
    handlers = SimpleNamespace(persistent=lambda function: function, depsgraph_update_post=[], load_post=[],
                               save_post=[], exit_pre=[], undo_post=[], redo_post=[])
    timers = SimpleNamespace(registered=set())
    timers.register = lambda function, **kwargs: timers.registered.add(function)
    timers.unregister = timers.registered.discard
    timers.is_registered = lambda function: function in timers.registered
    bpy.app = SimpleNamespace(handlers=handlers, timers=timers, background=True, binary_path="/Apps/Angelo",
                              translations=SimpleNamespace(pgettext_iface=lambda text, context=None: text,
                                                           locale="en_US"))
    bpy.data = SimpleNamespace(filepath="", is_dirty=False)
    bpy.context = SimpleNamespace(window_manager=SimpleNamespace(windows=[]))
    return bpy


BPY = fake_bpy()
_BEFORE = stand_ins.snapshot()
with mock.patch.dict(sys.modules, {"bpy": BPY}):
    from angelo_agent import engine_link, engine_link_assets as assets, engine_link_import, engine_link_reads  # noqa
    from angelo_agent import godot_link_assets, unity_link_assets  # noqa: E402
    _IMPORTED = stand_ins.imported_since(_BEFORE)
stand_ins.settle(_IMPORTED, BPY)


def _links_or_skip(test):
    probe = Path(tempfile.mkdtemp()) / "probe"
    try:
        probe.symlink_to(probe.parent)
    except (OSError, NotImplementedError) as error:
        from host_test_policy import environment_skip
        test.skipTest(environment_skip("this volume cannot create the fixture's links (%s)" % type(error).__name__))



def glb(marker):
    """A minimal binary glTF (no buffers, no images) whose generator names ``marker``: readable by the reference check
    and the sidecar staging, told apart by its bytes."""
    document = json.dumps({"asset": {"version": "2.0", "generator": marker}}).encode()
    document += b" " * (-len(document) % 4)
    return b"glTF" + struct.pack("<II", 2, 20 + len(document)) + struct.pack("<I", len(document)) + b"JSON" + document


PROJECT_MODEL = glb("the project's model")

class RecheckTests(unittest.TestCase):
    def setUp(self):
        _links_or_skip(self)
        self.work = Path(tempfile.mkdtemp()).resolve()
        self.godot = self.work / "game"
        self.godot.mkdir()
        (self.godot / "project.godot").write_text("config_version=5\n")
        self.outside = self.work / "elsewhere"
        self.outside.mkdir()
        (self.outside / "crate.glb").write_bytes(glb("a model outside the project"))
        (self.godot / "props").mkdir()
        (self.godot / "props" / "crate.glb").write_bytes(PROJECT_MODEL)
        (self.godot / "crate.glb").symlink_to(self.godot / "props" / "crate.glb")   # An alias inside the project.
        self.read = []
        real_digest = assets.digest
        patcher = mock.patch.object(assets, "digest", lambda path: (self.read.append(os.path.realpath(path)),
                                                                    real_digest(path))[1])
        patcher.start()
        self.addCleanup(patcher.stop)

    def glb(self):
        return godot_link_assets.resolve({"project": str(self.godot), "asset": "res://crate.glb"})

    def test_an_unchanged_alias_opens_from_the_path_the_engine_named(self):
        asset = self.glb()
        source, checked = engine_link_import.recheck(asset)
        self.assertEqual(source, asset.path)
        self.assertTrue(os.path.samestat(checked, os.stat(self.godot / "props" / "crate.glb")))

    def retarget(self):
        link = self.godot / "crate.glb"
        link.unlink()
        link.symlink_to(self.outside / "crate.glb")

    def stand_in(self, imported, on_import=None):
        """Blender's import stood in: it records (path, the bytes there, the files beside it) as the importer reads."""
        saved = []

        def import_file(path, kind, base=None, identity=None):
            if on_import:
                on_import()
            beside = {name: (Path(path).parent / name).read_bytes() for name in os.listdir(Path(path).parent)
                      if name != Path(path).name}
            imported.append((path, Path(path).read_bytes(), beside, base))
            return {"FINISHED"}
        bpy = SimpleNamespace(ops=SimpleNamespace(wm=SimpleNamespace(
            read_homefile=lambda **_kwargs: {"FINISHED"},
            save_as_mainfile=lambda **kwargs: saved.append(kwargs["filepath"]) or {"FINISHED"})),
            data=SimpleNamespace(images=[]), path=SimpleNamespace(abspath=lambda path: path))
        stack = mock.patch.multiple(engine_link_import, bpy=bpy, import_file=import_file)
        return stack, saved

    def test_a_retarget_right_after_the_containment_check_is_never_the_checked_file(self):
        asset = self.glb()
        real = assets.inside

        def inside_then_retarget(*args, **kwargs):
            found = real(*args, **kwargs)
            self.retarget()   # Between inside() and the identity Open binds to.
            return found
        with mock.patch.object(assets, "inside", inside_then_retarget):
            with self.assertRaises(assets.AssetError) as refused:
                engine_link_import.recheck(asset)
        self.assertEqual(refused.exception.code, "outside")

    def test_a_retarget_after_the_check_is_never_read_or_imported(self):
        asset = self.glb()
        source, checked = engine_link_import.recheck(asset)
        self.retarget()
        with self.assertRaises(OSError):
            engine_link_import.checked_digest(source, checked)
        imported, read = [], []
        patch, saved = self.stand_in(imported)
        with patch, mock.patch("angelo_agent.gltf_checks.check_file", lambda path, **_: read.append(path)):
            self.assertEqual(engine_link_import.working_file(asset, lambda _on: None, source, checked), {'CANCELLED'})
        self.assertEqual((imported, saved, read), ([], [], []), "nothing of the retargeted file is read")

    def test_a_retarget_during_the_import_changes_nothing_it_reads(self):
        # The check, the digest and the import read one held copy: the link retargeted while the importer runs (or
        # set back before the next check) reaches nothing.
        asset = self.glb()
        source, checked = engine_link_import.recheck(asset)
        imported = []
        patch, saved = self.stand_in(imported, on_import=self.retarget)
        with patch, mock.patch("angelo_agent.gltf_checks.check_file", lambda *_args, **_kwargs: None):
            self.assertEqual(engine_link_import.working_file(asset, lambda _on: None, source, checked), {"FINISHED"})
        (path, data, _beside, _base), = imported
        self.assertNotEqual(os.path.realpath(path), os.path.realpath(asset.path))   # The private copy.
        self.assertEqual(data, PROJECT_MODEL)
        self.assertEqual(saved, [asset.editable])
        self.assertEqual(assets.read_stamp(asset), hashlib.sha256(PROJECT_MODEL).hexdigest())
        self.assertFalse(os.path.exists(path), "the private folder is gone after the import")

    def test_a_gltf_with_a_sidecar_opens_from_the_engines_path_with_a_stamp_of_its_bytes(self):
        document = json.dumps({"asset": {"version": "2.0"}, "images": [{"uri": "bark.png"}]}).encode()
        document += b" " * (-len(document) % 4)
        model = b"glTF" + struct.pack("<II", 2, 20 + len(document)) + struct.pack("<I", len(document)) + b"JSON" + document
        (self.godot / "props" / "crate.glb").write_bytes(model)
        (self.godot / "bark.png").write_bytes(b"\x89PNG sidecar beside the path the engine named")
        asset = self.glb()
        imported, replaced = [], []
        patch, saved = self.stand_in(imported)
        with patch:
            self.assertEqual(engine_link_import.working_file(asset, lambda _on: None,
                                                             replacing=lambda: replaced.append(1)), {"FINISHED"})
        self.assertEqual(replaced, [1], "the live link ends once, as the document is replaced")
        (path, data, beside, _base), = imported
        self.assertEqual((data, beside), (model, {"bark.png": b"\x89PNG sidecar beside the path the engine named"}))
        self.assertEqual(saved, [asset.editable])
        self.assertEqual(assets.read_stamp(asset), hashlib.sha256(model).hexdigest())

    def gltf(self, document):
        """The project's model replaced by a binary glTF with ``document``; its asset."""
        data = json.dumps(dict({"asset": {"version": "2.0"}}, **document)).encode()
        data += b" " * (-len(data) % 4)
        (self.godot / "props" / "crate.glb").write_bytes(
            b"glTF" + struct.pack("<II", 2, 20 + len(data)) + struct.pack("<I", len(data)) + b"JSON" + data)
        return self.glb()

    def test_names_another_reader_would_read_differently_are_refused_before_anything_changes(self):
        from angelo_agent import engine_link_held as held
        cases = {"percent_backslash": {"images": [{"uri": "bark%5C..%5C..%5Celsewhere.png"}]},
                 "backslash": {"images": [{"uri": "dir\\bark.png"}]},
                 "leaves_the_folder": {"images": [{"uri": "../bark.png"}]},
                 "absolute": {"buffers": [{"uri": "/etc/bark.bin"}]},
                 "case_only": {"images": [{"uri": "Bark.png"}, {"uri": "bark.png"}]},
                 "missing_buffer": {"buffers": [{"uri": "mesh.bin", "byteLength": 4}]}}
        Path(self.godot / ".angelo").mkdir(exist_ok=True)
        for name, document in cases.items():
            with self.subTest(name):
                asset = self.gltf(document)
                Path(asset.editable).parent.mkdir(parents=True, exist_ok=True)
                Path(asset.editable).write_bytes(b"BLENDER the working file before")
                imported, homes, replaced = [], [], []
                patch, saved = self.stand_in(imported)
                with patch, mock.patch.object(engine_link_import.bpy.ops.wm, "read_homefile",
                                              lambda **_k: homes.append(1) or {"FINISHED"}, create=True):
                    self.assertEqual(engine_link_import.working_file(asset, lambda _on: None,
                                                                     replacing=lambda: replaced.append(1)),
                                     {"CANCELLED"})
                self.assertEqual((imported, saved, homes, replaced), ([], [], [], []),
                                 "nothing imported, the document (and its live link) untouched")
                self.assertEqual(Path(asset.editable).read_bytes(), b"BLENDER the working file before")
        self.assertEqual(held.sidecar_paths({"buffers": [{"uri": "a.bin"}], "images": [{"uri": "a.bin"}]}),
                         [(PurePosixPath("a.bin"), True)])   # A buffer also used as an image stays required.

    def test_no_image_names_the_private_folder_after_the_import(self):
        # A staged image and its packed copy name the project's file again; a placeholder for a file staging left
        # out keeps no path (Blender would follow it to the refused file), its intended name kept as metadata.
        asset = self.gltf({"images": [{"uri": "bark.png"}, {"uri": "gone.png"}]})
        (self.godot / "bark.png").write_bytes(b"\x89PNG bark")
        images = []

        class Image(SimpleNamespace):
            def __setitem__(self, key, value):
                self.__dict__.setdefault("props", {})[key] = value

        def import_file(path, kind, base=None, identity=None):
            folder = Path(path).parent
            packed = SimpleNamespace(filepath=str(folder / "bark.png"))
            images.extend([Image(filepath_raw=str(folder / "bark.png"), packed_files=[packed]),
                           Image(filepath_raw=str(folder / "gone.png"), packed_files=[]),
                           Image(filepath_raw="//kept.png", packed_files=[])])
            return {"FINISHED"}
        stand_in = SimpleNamespace(ops=SimpleNamespace(wm=SimpleNamespace(
            read_homefile=lambda **_k: {"FINISHED"}, save_as_mainfile=lambda **_k: {"FINISHED"})),
            data=SimpleNamespace(images=images), path=SimpleNamespace(abspath=lambda path: path))
        with mock.patch.multiple(engine_link_import, bpy=stand_in, import_file=import_file):
            self.assertEqual(engine_link_import.working_file(asset, lambda _on: None), {"FINISHED"})
        folder = os.path.realpath(self.godot)
        bark, gone, kept = images
        self.assertEqual((bark.filepath_raw, bark.packed_files[0].filepath),
                         (os.path.join(folder, "bark.png"), os.path.join(folder, "bark.png")))
        self.assertEqual((gone.filepath_raw, gone.props), ("", {"angelo_missing_source": os.path.join(folder,
                                                                                                    "gone.png")}))
        self.assertEqual(kept.filepath_raw, "//kept.png")

    def test_a_file_windows_cannot_number_is_never_the_checked_file(self):
        from angelo_agent import engine_link_held as held
        unnumbered = SimpleNamespace(st_dev=5, st_ino=0)
        self.assertFalse(held.same_file(unnumbered, unnumbered))
        self.assertEqual(held.identity_text(SimpleNamespace(st_dev=-1, st_ino=(7 << 64) | 9)),
                         "%d:9:7" % ((1 << 64) - 1))

    def test_a_sidecar_through_a_link_or_hard_linked_is_never_staged(self):
        document = json.dumps({"asset": {"version": "2.0"}, "images": [{"uri": "bark.png"}, {"uri": "moss.png"}]})
        document = document.encode() + b" " * (-len(document) % 4)
        model = b"glTF" + struct.pack("<II", 2, 20 + len(document)) + struct.pack("<I", len(document)) + b"JSON" + document
        (self.godot / "props" / "crate.glb").write_bytes(model)
        (self.outside / "bark.png").write_bytes(b"a picture outside the project")
        (self.godot / "bark.png").symlink_to(self.outside / "bark.png")
        (self.godot / "props" / "moss.png").write_bytes(b"moss")
        try:
            os.link(self.godot / "props" / "moss.png", self.godot / "moss.png")
        except (OSError, NotImplementedError):
            (self.godot / "moss.png").write_bytes(b"moss")   # No hard links here: the plain file is staged.
        asset = self.glb()
        imported = []
        patch, _saved = self.stand_in(imported)
        with patch:
            self.assertEqual(engine_link_import.working_file(asset, lambda _on: None), {"FINISHED"})
        (_path, _data, beside, _base), = imported
        self.assertNotIn("bark.png", beside)
        if os.stat(self.godot / "moss.png").st_nlink > 1:
            self.assertNotIn("moss.png", beside)

    def test_an_asset_blend_open_carries_the_checked_file_on_the_call(self):
        # The identity rides on this very open (its operator property), never on process state another load could
        # take; a binary without the property opens as before (read_checked then refuses another file).
        from angelo_agent import engine_link_held as held
        (self.godot / "props" / "room.blend").write_bytes(b"BLENDER the project's")
        (self.godot / "room.blend").symlink_to(self.godot / "props" / "room.blend")
        asset = godot_link_assets.resolve({"project": str(self.godot), "asset": "res://room.blend"})
        _source, checked = engine_link_import.recheck(asset)
        for properties, expected in (({"filepath", "use_scripts", "angelo_expect_identity"},
                                      {"filepath": asset.path, "use_scripts": False,
                                       "angelo_expect_identity": held.identity_text(checked)}),
                                     ({"filepath", "use_scripts"}, {"filepath": asset.path, "use_scripts": False})):
            calls = []
            operator = lambda **kwargs: calls.append(kwargs) or {"CANCELLED"}   # noqa: E731
            operator.get_rna_type = lambda: SimpleNamespace(properties={name: None for name in properties})
            bpy = SimpleNamespace(ops=SimpleNamespace(wm=SimpleNamespace(open_mainfile=operator)))
            with self.subTest(properties=sorted(properties)), mock.patch.object(engine_link_import, "bpy", bpy):
                self.assertEqual(engine_link_import.open_blend(asset.path, checked, False), {"CANCELLED"})
                self.assertEqual(calls, [expected])

    def test_an_asset_blend_links_only_when_its_load_read_the_checked_file(self):
        (self.godot / "props" / "room.blend").write_bytes(b"BLENDER the project's")
        (self.godot / "room.blend").symlink_to(self.godot / "props" / "room.blend")
        (self.outside / "room.blend").write_bytes(b"BLENDER elsewhere")
        asset = godot_link_assets.resolve({"project": str(self.godot), "asset": "res://room.blend"})
        _source, checked = engine_link_import.recheck(asset)
        from angelo_agent import document_file_identity
        project, elsewhere = os.stat(self.godot / "props" / "room.blend"), os.stat(self.outside / "room.blend")
        for record, linked in ((project, True), (elsewhere, False), (None, False)):   # None: no read record.
            with self.subTest(record=record), mock.patch.object(document_file_identity, "loaded", lambda _p: record):
                self.assertEqual(engine_link_import.read_checked(asset, checked, asset.path), linked)

    def test_the_request_card_reads_no_byte_of_the_asset(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/engine_link_ui.py").read_text(encoding="utf-8")
        card = next(node for node in ast.walk(ast.parse(source))
                    if isinstance(node, ast.ClassDef) and node.name == "RequestCard")
        text = ast.unparse(next(node for node in card.body if getattr(node, "name", "") == "__init__"))
        for reader in ("working_is_current", "digest", "open(", "read_bytes", "checked_digest", "current("):
            self.assertNotIn(reader, text)

    def test_an_alias_retargeted_out_of_the_project_is_refused_unread(self):
        asset = self.glb()
        self.retarget()   # While the card waited.
        with self.assertRaises(assets.AssetError) as refused:
            engine_link_import.recheck(asset)
        self.assertEqual(refused.exception.code, "outside")
        with mock.patch.object(engine_link_import, "bpy", SimpleNamespace()):   # Nothing may be imported.
            self.assertEqual(engine_link_import.working_file(asset, lambda _on: None), {'CANCELLED'})
        self.assertNotIn(str(self.outside / "crate.glb"), self.read)

    def test_a_target_hard_linked_into_the_working_folder_after_admission_is_refused(self):
        asset = self.glb()
        working = self.godot / assets.WORKING_FOLDER
        working.mkdir()
        try:
            os.link(self.godot / "props" / "crate.glb", working / "kept.glb")
        except (OSError, NotImplementedError) as error:
            from host_test_policy import environment_skip
            self.skipTest(environment_skip("this volume cannot make a hard link (%s)" % type(error).__name__))
        with self.assertRaises(assets.AssetError) as refused:
            engine_link_import.recheck(asset)
        self.assertEqual(refused.exception.code, "outside")

    def test_a_check_past_its_time_is_refused_as_unreadable(self):
        asset = self.glb()

        def slow(_asset):
            while not engine_link_reads.expired():
                time.sleep(0.01)
            raise engine_link_reads.Late()
        with mock.patch.object(engine_link_reads, "READ_S", 0.2), mock.patch.object(engine_link_import, "_checked", slow):
            with self.assertRaises(assets.AssetError) as refused:
                engine_link_import.recheck(asset)
        self.assertEqual(refused.exception.code, "unreadable")

    def test_a_check_that_returns_after_its_deadline_is_late(self):
        asset = self.glb()
        real = engine_link_import._checked

        def slow_but_normal(found):
            value = real(found)
            time.sleep(0.3)   # Past the 0.2 s deadline, inside the caller's grace.
            return value
        with mock.patch.object(engine_link_reads, "READ_S", 0.2), \
                mock.patch.object(engine_link_reads, "QUICK_S", 0.5), \
                mock.patch.object(engine_link_import, "_checked", slow_but_normal):
            with self.assertRaises(assets.AssetError) as refused:
                engine_link_import.recheck(asset)
        self.assertEqual(refused.exception.code, "unreadable")

    def test_accept_declines_and_raises_without_reading(self):
        asset = self.glb()
        sent = []
        engine_link._state["pending"] = {"asset": asset, "client": 7, "id": "1", "at": time.monotonic(),
                                         "project_name": "Game", "node": "", "live": False}
        self.addCleanup(engine_link._state.update, {"pending": None, "opening": None})
        link = self.godot / "crate.glb"
        link.unlink()
        link.symlink_to(self.outside / "crate.glb")
        with mock.patch.object(engine_link, "_reply", lambda client, message: sent.append((client, message))), \
                mock.patch.object(engine_link, "_notify", lambda *args: None), \
                mock.patch.object(engine_link.facts, "request_ended", lambda *args: None):
            with self.assertRaises(RuntimeError):
                engine_link.accept(None)
        self.assertEqual([(client, message["type"], message["code"]) for client, message in sent],
                         [(7, "refused", "failed")])
        self.assertIsNone(engine_link.pending())
        self.assertEqual(self.read, [])


class FbxRecheckTests(unittest.TestCase):
    """Unity's FBX: the import reads ``source_file`` (its folder resolved, so FOLDER finds the textures), which must
    still be the very file the check passed."""

    def setUp(self):
        _links_or_skip(self)
        self.work = Path(tempfile.mkdtemp()).resolve()
        self.project = self.work / "unity"
        (self.project / "Assets" / "Props").mkdir(parents=True)
        (self.project / "ProjectSettings").mkdir()
        (self.project / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 6000.0.0f1\n")
        (self.project / "Assets" / "Props" / "chair.fbx").write_bytes(b"Kaydara FBX Binary  \x00")
        (self.project / "Assets" / "Linked").symlink_to(self.project / "Assets" / "Props", target_is_directory=True)
        (self.work / "away").mkdir()
        (self.work / "away" / "chair.fbx").write_bytes(b"another FBX outside")

    def asset(self):
        return unity_link_assets.resolve({"project": str(self.project), "asset": "Assets/Linked/chair.fbx"})

    def test_a_folder_alias_opens_its_resolved_folder(self):
        source, checked = engine_link_import.recheck(self.asset())
        self.assertEqual(source, str(self.project / "Assets" / "Props" / "chair.fbx"))
        self.assertTrue(os.path.samestat(checked, os.stat(source)))

    def test_a_folder_alias_retargeted_out_is_refused(self):
        asset = self.asset()
        linked = self.project / "Assets" / "Linked"
        linked.unlink()
        linked.symlink_to(self.work / "away", target_is_directory=True)
        with self.assertRaises(assets.AssetError) as refused:
            engine_link_import.recheck(asset)
        self.assertEqual(refused.exception.code, "outside")


if __name__ == "__main__":
    unittest.main()
