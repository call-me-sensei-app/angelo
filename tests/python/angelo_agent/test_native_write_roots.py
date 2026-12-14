# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The C write verdict and the person-only refusal feed agree on one confined run."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from confinement_attacks_admit import admit
from host_test_policy import environment_skip

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

import angelo_agent  # noqa: E402
from angelo_agent import script_confinement, script_confinement_startup  # noqa: E402


class WriteRootsTests(unittest.TestCase):
    def test_refresh_is_feature_detected(self):
        bpy = SimpleNamespace()
        collector = SimpleNamespace(refresh=Mock())
        with patch.object(angelo_agent, "write_roots", collector, create=True), \
                patch.object(script_confinement, "confined", return_value=False), \
                patch.object(script_confinement, "agent_modal", return_value=False):
            with patch.object(script_confinement, "_guard", SimpleNamespace()):
                script_confinement_startup.refresh_before_script(bpy)
                collector.refresh.assert_not_called()
            with patch.object(script_confinement, "_guard", SimpleNamespace(set_write_roots=Mock())):
                script_confinement_startup.refresh_before_script(bpy)
                collector.refresh.assert_called_once_with(bpy)

    def test_confined_write_refusal_feed_and_guard_methods(self):
        guard = script_confinement._guard
        if not hasattr(guard, "set_write_roots"):
            self.skipTest(environment_skip("The runtime check requires the compiled Angelo write guard."))
        script_confinement._ensure_installed()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            workspace, outside = root / "work", root / "elsewhere"
            workspace.mkdir()
            outside.mkdir()
            chat = "native-write-roots"
            call_key = chat + "/preview"
            stat = workspace.stat()
            outside_stat = outside.stat()
            version = guard.set_write_roots("", ())
            self.assertGreater(guard.set_write_roots(chat, [
                ("workspace", str(workspace), True, (stat.st_dev, stat.st_ino))
            ]), version)
            self.addCleanup(guard.set_write_roots, chat, ())
            prior = max((row[0] for row in guard.writes_refused()), default=0)
            source = """
verdict = guard.judge_path(target, write=True)
read_verdict = guard.judge_path(target)
with open(work, "w") as output:
    output.write("preview")
try:
    open(target, "w")
except guard.ScriptConfined as error:
    refusal = (str(error), error.what)
blocked = []
for method, args in ((guard.set_write_roots, ("native-write-roots", ())), (guard.writes_refused, ())):
    try:
        method(*args)
    except guard.ScriptConfined:
        blocked.append(True)
"""
            target = outside / "missing" / "result.txt"
            work = workspace / "preview.txt"
            namespace = {"guard": guard, "target": str(target), "work": str(work)}
            admit(call_key, source)
            guard.run_confined(source, script_confinement.MARK, namespace, call_key)
            self.assertEqual(namespace["verdict"], "outside")
            self.assertEqual(namespace["read_verdict"], "")
            self.assertEqual(namespace["refusal"], (script_confinement.OUTSIDE, ""))
            self.assertEqual(namespace["blocked"], [True, True])
            self.assertEqual(work.read_text(encoding="utf-8"), "preview")
            self.assertFalse(target.parent.exists())
            rows = [row for row in guard.writes_refused() if row[0] > prior]
            self.assertEqual(len(rows), 1)
            self.assertIs(type(rows[0][0]), int)
            self.assertEqual(rows[0][1:], (
                call_key, str(outside), (outside_stat.st_dev, outside_stat.st_ino), True, True,
            ))

    def test_native_sequencer_change_path_republishes_before_save(self):
        """MUST-3: real ``bpy.ops.sequencer.change_path`` revokes old directory and admits new one before saving."""
        guard = script_confinement._guard
        if not hasattr(guard, "set_write_roots"):
            self.skipTest(environment_skip("The runtime check requires the compiled Angelo write guard."))
        try:
            import bpy
        except ImportError:
            self.skipTest(environment_skip("The Sequencer operator check requires Blender."))
        from angelo_agent import write_roots
        script_confinement._ensure_installed()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            dir_a, dir_b = root / "seq_a", root / "seq_b"
            dir_a.mkdir()
            dir_b.mkdir()
            # Minimal valid 1x1 PNG bytes in both folders.
            png = (
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
                b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
            )
            (dir_a / "frame_0001.png").write_bytes(png)
            (dir_b / "frame_0001.png").write_bytes(png)
            bpy.ops.wm.read_homefile(use_empty=True)
            self.addCleanup(bpy.ops.wm.read_homefile, use_empty=True)
            scene = bpy.context.scene
            ws_obj = getattr(bpy.context, "workspace", None)
            prev_seq_scene = getattr(ws_obj, "sequencer_scene", None) if ws_obj is not None else None
            if ws_obj is not None and hasattr(ws_obj, "sequencer_scene"):
                ws_obj.sequencer_scene = scene
                self.addCleanup(setattr, ws_obj, "sequencer_scene", prev_seq_scene)
            vse = scene.sequence_editor or scene.sequence_editor_create()
            strip = vse.strips.new_image("Img", str(dir_a / "frame_0001.png"), 1, 1)
            for s in vse.strips_all:
                s.select = (s == strip)
            vse.active_strip = strip
            self.addCleanup(lambda: vse.strips.remove(strip) if strip.name in vse.strips else None)
            chat = "native-vse-change"
            ctrl = SimpleNamespace(state={"id": chat, "messages": []}, workspace=str(root / "ws"))
            Path(ctrl.workspace).mkdir()
            orig_collect_shared = write_roots.collect_shared
            no_temp_shared = lambda **kw: tuple(r for r in orig_collect_shared(**kw) if r[0] != "temp")
            with patch.object(write_roots, "_active_controllers", return_value=(ctrl,)), \
                    patch.object(write_roots, "collect_shared", side_effect=no_temp_shared):
                write_roots.register(bpy)
                self.addCleanup(write_roots.unregister, bpy)
                self.addCleanup(guard.set_write_roots, chat, ())
                src_check = 'open(TARGET, "w").write("ok")'
                admit(chat + "/c1", src_check)
                guard.run_confined(src_check, script_confinement.MARK, {"TARGET": str(dir_a / "a.txt")}, chat + "/c1")
                self.assertTrue((dir_a / "a.txt").is_file())
                # Repoint strip from dir_a -> dir_b via the real Change Path/Files operator (BEFORE saving!).
                res = bpy.ops.sequencer.change_path(
                    directory=str(dir_b) + os.sep, files=[{"name": "frame_0001.png"}], relative_path=False)
                self.assertIn("FINISHED", res)
                admit(chat + "/c2", src_check)
                with self.assertRaises(guard.ScriptConfined):
                    guard.run_confined(
                        src_check, script_confinement.MARK, {"TARGET": str(dir_a / "stale.txt")}, chat + "/c2")
                self.assertFalse((dir_a / "stale.txt").exists())
                admit(chat + "/c3", src_check)
                guard.run_confined(src_check, script_confinement.MARK, {"TARGET": str(dir_b / "b.txt")}, chat + "/c3")
                self.assertTrue((dir_b / "b.txt").is_file())

    def test_native_asset_library_remove_refuses_deferred_writer_without_new_turn(self):
        """MUST-4: removing a Preferences asset library narrows live deferred pins immediately without a new turn."""
        guard = script_confinement._guard
        if not hasattr(guard, "set_write_roots"):
            self.skipTest(environment_skip("The runtime check requires the compiled Angelo write guard."))
        try:
            import bpy
        except ImportError:
            self.skipTest(environment_skip("The Preferences operator check requires Blender."))
        from angelo_agent import write_roots
        script_confinement._ensure_installed()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            lib_dir = root / "AssetLibDrop"
            lib_dir.mkdir()
            libs = bpy.context.preferences.filepaths.asset_libraries
            before_count = len(libs)
            self.assertIn("FINISHED", bpy.ops.preferences.asset_library_add(directory=str(lib_dir)))
            added_index = len(libs) - 1
            self.assertEqual(len(libs), before_count + 1)

            def _cleanup_lib():
                if len(libs) > before_count:
                    bpy.ops.preferences.asset_library_remove(index=len(libs) - 1)

            self.addCleanup(_cleanup_lib)
            orig_collect_shared = write_roots.collect_shared
            no_temp_shared = lambda **kw: tuple(r for r in orig_collect_shared(**kw) if r[0] != "temp")
            with patch.object(write_roots, "collect_shared", side_effect=no_temp_shared):
                write_roots.register(bpy)
                self.addCleanup(write_roots.unregister, bpy)
                chat = "native-lib-drop"
                self.addCleanup(guard.set_write_roots, chat, ())
                guard.set_write_roots(chat, ())
                held = []
                source = """
def deferred_write(target):
    with open(target, "w") as out:
        out.write("late")
HELD.append(guard.defer(deferred_write))
"""
                admit(chat + "/pin", source)
                guard.run_confined(source, script_confinement.MARK, {"guard": guard, "HELD": held}, chat + "/pin")
                # Before removal: deferred writer's pin includes the asset library.
                held[0](str(lib_dir / "before.txt"))
                self.assertTrue((lib_dir / "before.txt").is_file())
                # Remove the library via the real operator — NO refresh() call and NO new agent turn!
                self.assertIn("FINISHED", bpy.ops.preferences.asset_library_remove(index=added_index))
                with self.assertRaises(guard.ScriptConfined):
                    held[0](str(lib_dir / "after.txt"))
                self.assertFalse((lib_dir / "after.txt").exists())

    def test_native_script_sequencer_relink_never_creates_unapproved_write_root(self):
        """MUST-2: an approved confined script relinking ImageStrip or SoundStrip never grants the new folder."""
        guard = script_confinement._guard
        if not hasattr(guard, "set_write_roots"):
            self.skipTest(environment_skip("The runtime check requires the compiled Angelo write guard."))
        try:
            import bpy
        except ImportError:
            self.skipTest(environment_skip("The Sequencer provenance check requires Blender."))
        from angelo_agent import write_roots
        script_confinement._ensure_installed()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            dir_a, dir_c = root / "seq_person_a", root / "seq_unapproved_c"
            snd_a, snd_c = root / "snd_person_a", root / "snd_unapproved_c"
            for d in (dir_a, dir_c, snd_a, snd_c):
                d.mkdir()
            png = (
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
                b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
            )
            # Minimal valid 8-bit mono PCM WAV (1 sample of silence).
            wav = (
                b"RIFF\x25\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"
                b"\x44\xac\x00\x00\x44\xac\x00\x00\x01\x00\x08\x00data\x01\x00\x00\x00\x80"
            )
            (dir_a / "frame_0001.png").write_bytes(png)
            (dir_c / "frame_0001.png").write_bytes(png)
            (snd_a / "clip.wav").write_bytes(wav)
            (snd_c / "clip.wav").write_bytes(wav)
            bpy.ops.wm.read_homefile(use_empty=True)
            self.addCleanup(bpy.ops.wm.read_homefile, use_empty=True)
            scene = bpy.context.scene
            ws_obj = getattr(bpy.context, "workspace", None)
            prev_seq_scene = getattr(ws_obj, "sequencer_scene", None) if ws_obj is not None else None
            if ws_obj is not None and hasattr(ws_obj, "sequencer_scene"):
                ws_obj.sequencer_scene = scene
                self.addCleanup(setattr, ws_obj, "sequencer_scene", prev_seq_scene)
            vse = scene.sequence_editor or scene.sequence_editor_create()
            img_strip = vse.strips.new_image("ImgProv", str(dir_a / "frame_0001.png"), 1, 1)
            snd_strip = vse.strips.new_sound("SndProv", str(snd_a / "clip.wav"), 2, 1)
            snd_block = snd_strip.sound
            self.addCleanup(lambda: vse.strips.remove(img_strip) if img_strip.name in vse.strips else None)
            self.addCleanup(lambda: vse.strips.remove(snd_strip) if snd_strip.name in vse.strips else None)
            self.addCleanup(lambda: bpy.data.sounds.remove(snd_block)
                            if snd_block is not None and snd_block.name in bpy.data.sounds else None)
            chat = "native-vse-relink-prov"
            ctrl = SimpleNamespace(state={"id": chat, "messages": []}, workspace=str(root / "ws"))
            Path(ctrl.workspace).mkdir()
            orig_collect_shared = write_roots.collect_shared
            no_temp_shared = lambda **kw: tuple(r for r in orig_collect_shared(**kw) if r[0] != "temp")
            with patch.object(write_roots, "_active_controllers", return_value=(ctrl,)), \
                    patch.object(write_roots, "collect_shared", side_effect=no_temp_shared):
                write_roots.register(bpy)
                self.addCleanup(write_roots.unregister, bpy)
                self.addCleanup(guard.set_write_roots, chat, ())
                # Approved confined script relinks both person-authored strips to unapproved folders dir_c & snd_c.
                relink_src = """
import os, bpy
vse = bpy.context.scene.sequence_editor
for s in vse.strips_all:
    s.select = (s.name == IMG_NAME)
vse.active_strip = vse.strips[IMG_NAME]
bpy.ops.sequencer.change_path(directory=DIR_C + os.sep, files=[{"name": "frame_0001.png"}], relative_path=False)
for s in vse.strips_all:
    s.select = (s.name == SND_NAME)
vse.active_strip = vse.strips[SND_NAME]
bpy.ops.sequencer.change_path(filepath=SND_C_FILE, relative_path=False)
"""
                admit(chat + "/relink", relink_src)
                guard.run_confined(
                    relink_src, script_confinement.MARK,
                    {"IMG_NAME": img_strip.name, "SND_NAME": snd_strip.name,
                     "DIR_C": str(dir_c), "SND_C_FILE": str(snd_c / "clip.wav")},
                    chat + "/relink",
                )
                # Refresh & publish after the script finishes: neither dir_c nor snd_c may become person-authored!
                write_roots.refresh(bpy, chat_id=chat, controller=ctrl)
                write_src = 'open(TARGET, "w").write("nope")'
                for idx, target in enumerate((dir_c / "sneaky.txt", snd_c / "sneaky.txt")):
                    admit(f"{chat}/check{idx}", write_src)
                    with self.assertRaises(guard.ScriptConfined, msg=f"relinked folder must stay refused: {target}"):
                        guard.run_confined(
                            write_src, script_confinement.MARK, {"TARGET": str(target)}, f"{chat}/check{idx}")
                    self.assertFalse(target.exists())

    def test_native_asset_library_path_edit_refuses_deferred_writer_immediately(self):
        """MUST-3: editing a Preferences asset library's Path revokes old root immediately on live deferred pin."""
        guard = script_confinement._guard
        if not hasattr(guard, "set_write_roots"):
            self.skipTest(environment_skip("The runtime check requires the compiled Angelo write guard."))
        try:
            import bpy
        except ImportError:
            self.skipTest(environment_skip("The Preferences path edit check requires Blender."))
        from angelo_agent import write_roots
        script_confinement._ensure_installed()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            lib_a, lib_b = root / "AssetLibEditA", root / "AssetLibEditB"
            lib_a.mkdir()
            lib_b.mkdir()
            libs = bpy.context.preferences.filepaths.asset_libraries
            before_count = len(libs)
            self.assertIn("FINISHED", bpy.ops.preferences.asset_library_add(directory=str(lib_a)))
            added_index = len(libs) - 1

            def _cleanup_lib():
                if len(libs) > before_count:
                    bpy.ops.preferences.asset_library_remove(index=len(libs) - 1)

            self.addCleanup(_cleanup_lib)
            orig_collect_shared = write_roots.collect_shared
            no_temp_shared = lambda **kw: tuple(r for r in orig_collect_shared(**kw) if r[0] != "temp")
            with patch.object(write_roots, "collect_shared", side_effect=no_temp_shared):
                write_roots.register(bpy)
                self.addCleanup(write_roots.unregister, bpy)
                chat = "native-lib-path-edit"
                self.addCleanup(guard.set_write_roots, chat, ())
                guard.set_write_roots(chat, ())
                held = []
                source = """
def deferred_write(target):
    with open(target, "w") as out:
        out.write("late")
HELD.append(guard.defer(deferred_write))
"""
                admit(chat + "/pin", source)
                guard.run_confined(source, script_confinement.MARK, {"guard": guard, "HELD": held}, chat + "/pin")
                held[0](str(lib_a / "before.txt"))
                self.assertTrue((lib_a / "before.txt").is_file())
                # Edit the library's Path directly — NO refresh() call and NO new agent turn!
                libs[added_index].path = str(lib_b)
                with self.assertRaises(guard.ScriptConfined):
                    held[0](str(lib_a / "after_path_edit.txt"))
                self.assertFalse((lib_a / "after_path_edit.txt").exists())

    def test_native_undo_redo_republishes_and_narrows_deferred_writer_immediately(self):
        """MUST-4: Undo/Redo narrows a live deferred pin immediately and preserves the person document anchor."""
        guard = script_confinement._guard
        if not hasattr(guard, "set_write_roots"):
            self.skipTest(environment_skip("The runtime check requires the compiled Angelo write guard."))
        try:
            import bpy
        except ImportError:
            self.skipTest(environment_skip("The Undo/Redo check requires Blender."))
        from angelo_agent import write_roots
        script_confinement._ensure_installed()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            doc_dir, dir_a, dir_b = root / "doc_proj", root / "undo_a", root / "undo_b"
            for d in (doc_dir, dir_a, dir_b):
                d.mkdir()
            png = (
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
                b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
            )
            (dir_a / "frame_0001.png").write_bytes(png)
            (dir_b / "frame_0001.png").write_bytes(png)
            # Save a clean document inside doc_dir so Undo stack starts anchored to doc_dir.
            prev_undo = bpy.context.preferences.edit.use_global_undo
            bpy.context.preferences.edit.use_global_undo = True
            self.addCleanup(setattr, bpy.context.preferences.edit, "use_global_undo", prev_undo)
            bpy.ops.wm.read_homefile(use_empty=True)
            self.addCleanup(bpy.ops.wm.read_homefile, use_empty=True)
            scene = bpy.context.scene
            ws_obj = getattr(bpy.context, "workspace", None)
            if ws_obj is not None and hasattr(ws_obj, "sequencer_scene"):
                ws_obj.sequencer_scene = scene
            vse = scene.sequence_editor or scene.sequence_editor_create()
            strip = vse.strips.new_image("UndoImg", str(dir_a / "frame_0001.png"), 1, 1)
            for s in vse.strips_all:
                s.select = (s == strip)
            vse.active_strip = strip
            bpy.ops.wm.save_as_mainfile(filepath=str(doc_dir / "undo_test.blend"))
            bpy.ops.ed.undo_push(message="Strip at dir_a")
            self.assertIn("FINISHED", bpy.ops.sequencer.change_path(
                directory=str(dir_b) + os.sep, files=[{"name": "frame_0001.png"}], relative_path=False))
            bpy.ops.ed.undo_push(message="Strip at dir_b")
            chat = "native-undo-redo"
            ctrl = SimpleNamespace(state={"id": chat, "messages": []}, workspace=str(root / "ws"))
            Path(ctrl.workspace).mkdir()
            orig_collect_shared = write_roots.collect_shared
            no_temp_shared = lambda **kw: tuple(r for r in orig_collect_shared(**kw) if r[0] != "temp")
            with patch.object(write_roots, "_active_controllers", return_value=(ctrl,)), \
                    patch.object(write_roots, "collect_shared", side_effect=no_temp_shared):
                write_roots.register(bpy)
                self.addCleanup(write_roots.unregister, bpy)
                self.addCleanup(guard.set_write_roots, chat, ())
                held = []
                source = """
def deferred_write(target):
    with open(target, "w") as out:
        out.write("late")
HELD.append(guard.defer(deferred_write))
"""
                admit(chat + "/pin", source)
                guard.run_confined(source, script_confinement.MARK, {"guard": guard, "HELD": held}, chat + "/pin")
                # Before Undo: dir_b and doc_dir are both writable via the live pin.
                held[0](str(dir_b / "before_undo.txt"))
                self.assertTrue((dir_b / "before_undo.txt").is_file())
                # Undo repoint back to dir_a — NO refresh() call and NO new agent turn!
                self.assertIn("FINISHED", bpy.ops.ed.undo())
                with self.assertRaises(guard.ScriptConfined):
                    held[0](str(dir_b / "after_undo.txt"))
                self.assertFalse((dir_b / "after_undo.txt").exists())
                # Person document anchor is preserved across Undo!
                held[0](str(doc_dir / "doc_kept.txt"))
                self.assertTrue((doc_dir / "doc_kept.txt").is_file())
                # Redo restores dir_b, then Undo revokes a fresh pin on dir_b too!
                self.assertIn("FINISHED", bpy.ops.ed.redo())
                held2 = []
                admit(chat + "/pin2", source)
                guard.run_confined(source, script_confinement.MARK, {"guard": guard, "HELD": held2}, chat + "/pin2")
                held2[0](str(dir_b / "after_redo.txt"))
                self.assertTrue((dir_b / "after_redo.txt").is_file())
                self.assertIn("FINISHED", bpy.ops.ed.undo())
                with self.assertRaises(guard.ScriptConfined):
                    held2[0](str(dir_b / "after_undo2.txt"))
                self.assertFalse((dir_b / "after_undo2.txt").exists())

    def test_native_addon_disable_drops_all_snapshots_and_narrows_surviving_pin(self):
        """MUST-5: add-on disable unconditionally clears every native snapshot so closed-chat pins stay refused."""
        guard = script_confinement._guard
        if not hasattr(guard, "clear_write_roots"):
            self.skipTest(environment_skip("The teardown check requires compiled clear_write_roots."))
        try:
            import bpy
        except ImportError:
            self.skipTest(environment_skip("The add-on lifecycle check requires Blender."))
        from angelo_agent import write_roots
        script_confinement._ensure_installed()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            ws_a, lib_dir = root / "ws_closed", root / "lib_shared"
            ws_a.mkdir()
            lib_dir.mkdir()
            libs = bpy.context.preferences.filepaths.asset_libraries
            before_count = len(libs)
            self.assertIn("FINISHED", bpy.ops.preferences.asset_library_add(directory=str(lib_dir)))
            self.addCleanup(lambda: bpy.ops.preferences.asset_library_remove(index=len(libs) - 1)
                            if len(libs) > before_count else None)
            chat = "native-closed-chat"
            ctrl = SimpleNamespace(state={"id": chat, "messages": []}, workspace=str(ws_a))
            active = [ctrl]
            orig_collect_shared = write_roots.collect_shared
            no_temp_shared = lambda **kw: tuple(r for r in orig_collect_shared(**kw) if r[0] != "temp")
            with patch.object(write_roots, "_active_controllers", side_effect=lambda: tuple(active)), \
                    patch.object(write_roots, "collect_shared", side_effect=no_temp_shared):
                write_roots.register(bpy)
                self.addCleanup(write_roots.unregister, bpy)
                held = []
                source = """
def deferred_write(target):
    with open(target, "w") as out:
        out.write("late")
HELD.append(guard.defer(deferred_write))
"""
                admit(chat + "/pin", source)
                guard.run_confined(source, script_confinement.MARK, {"guard": guard, "HELD": held}, chat + "/pin")
                held[0](str(ws_a / "before.txt"))
                held[0](str(lib_dir / "before.txt"))
                # Disable add-on (unregister invokes clear_write_roots unconditionally).
                write_roots.unregister(bpy)
                for target in (ws_a / "disabled.txt", lib_dir / "disabled.txt"):
                    with self.assertRaises(guard.ScriptConfined):
                        held[0](str(target))
                    self.assertFalse(target.exists())
                # Re-enable add-on with the old chat CLOSED: surviving pin must stay permanently refused!
                active.clear()
                write_roots.register(bpy)
                for target in (ws_a / "reenabled.txt", lib_dir / "reenabled.txt"):
                    with self.assertRaises(guard.ScriptConfined):
                        held[0](str(target))
                    self.assertFalse(target.exists())

    def test_r5_must1_node_and_outliner_delete_refuse_live_pin_without_refresh(self):
        """r5 MUST 1: deleting a Compositor File Output node or Image revokes immediately on use without refresh()."""
        guard = script_confinement._guard
        if not hasattr(guard, "set_write_roots"):
            self.skipTest(environment_skip("The runtime check requires the compiled Angelo write guard."))
        try:
            import bpy
        except ImportError:
            self.skipTest(environment_skip("The node/Image deletion check requires Blender."))
        from angelo_agent import write_roots
        script_confinement._ensure_installed()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            node_dir, img_dir = root / "comp_node_out", root / "outliner_img_dir"
            node_dir.mkdir()
            img_dir.mkdir()
            bpy.ops.wm.read_homefile(use_empty=True)
            self.addCleanup(bpy.ops.wm.read_homefile, use_empty=True)
            tree = bpy.data.node_groups.new("R5CompOut", "CompositorNodeTree")
            out_node = tree.nodes.new("CompositorNodeOutputFile")
            out_node.directory = str(node_dir)
            img = bpy.data.images.new("R5OutlinerImg", width=4, height=4)
            img.filepath = str(img_dir / "tex.png")

            chat = "r5-must1-node-outliner"
            ctrl = SimpleNamespace(state={"id": chat, "messages": []}, workspace=str(root / "ws"))
            Path(ctrl.workspace).mkdir()
            orig_collect_shared = write_roots.collect_shared
            no_temp_shared = lambda **kw: tuple(r for r in orig_collect_shared(**kw) if r[0] != "temp")
            with patch.object(write_roots, "_active_controllers", return_value=(ctrl,)), \
                    patch.object(write_roots, "collect_shared", side_effect=no_temp_shared):
                write_roots.register(bpy)
                self.addCleanup(write_roots.unregister, bpy)
                self.addCleanup(guard.set_write_roots, chat, ())
                held = []
                source = """
def deferred_write(target):
    with open(target, "w") as out:
        out.write("late")
HELD.append(guard.defer(deferred_write))
"""
                admit(chat + "/pin", source)
                guard.run_confined(source, script_confinement.MARK, {"guard": guard, "HELD": held}, chat + "/pin")
                held[0](str(node_dir / "before.txt"))
                held[0](str(img_dir / "before.txt"))
                self.assertTrue((node_dir / "before.txt").is_file())
                self.assertTrue((img_dir / "before.txt").is_file())

                # Delete node and remove Image directly — NO refresh() call!
                tree.nodes.remove(out_node)
                bpy.data.images.remove(img)
                for target in (node_dir / "after_delete.txt", img_dir / "after_delete.txt"):
                    with self.assertRaises(guard.ScriptConfined, msg=f"deleted source root must refuse: {target}"):
                        held[0](str(target))
                    self.assertFalse(target.exists())

    def test_r5_must4_sequencer_per_strip_provenance_isolates_strips(self):
        """r5 MUST 4: per-strip provenance taints only the script-edited Strip B while keeping Strip A writable."""
        guard = script_confinement._guard
        if not hasattr(guard, "strip_script_set"):
            self.skipTest(environment_skip("The per-strip provenance check requires compiled strip_script_set."))
        try:
            import bpy
        except ImportError:
            self.skipTest(environment_skip("The Sequencer strip isolation check requires Blender."))
        from angelo_agent import write_roots
        script_confinement._ensure_installed()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            dir_a, dir_b, dir_c = root / "strip_a_dir", root / "strip_b_dir", root / "strip_c_agent"
            for d in (dir_a, dir_b, dir_c):
                d.mkdir()
            png = (
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
                b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
            )
            for d in (dir_a, dir_b, dir_c):
                (d / "frame_0001.png").write_bytes(png)
            bpy.ops.wm.read_homefile(use_empty=True)
            self.addCleanup(bpy.ops.wm.read_homefile, use_empty=True)
            scene = bpy.context.scene
            ws_obj = getattr(bpy.context, "workspace", None)
            if ws_obj is not None and hasattr(ws_obj, "sequencer_scene"):
                ws_obj.sequencer_scene = scene
            vse = scene.sequence_editor or scene.sequence_editor_create()
            strip_a = vse.strips.new_image("StripA", str(dir_a / "frame_0001.png"), 1, 1)
            strip_b = vse.strips.new_image("StripB", str(dir_b / "frame_0001.png"), 2, 1)

            chat = "r5-must4-per-strip"
            ctrl = SimpleNamespace(state={"id": chat, "messages": []}, workspace=str(root / "ws"))
            Path(ctrl.workspace).mkdir()
            orig_collect_shared = write_roots.collect_shared
            no_temp_shared = lambda **kw: tuple(r for r in orig_collect_shared(**kw) if r[0] != "temp")
            with patch.object(write_roots, "_active_controllers", return_value=(ctrl,)), \
                    patch.object(write_roots, "collect_shared", side_effect=no_temp_shared):
                write_roots.register(bpy)
                self.addCleanup(write_roots.unregister, bpy)
                self.addCleanup(guard.set_write_roots, chat, ())
                # Confined script edits ONLY Strip B via sequencer.change_path -> Strip B tainted, Strip A clean!
                relink_b = """
import os, bpy
vse = bpy.context.scene.sequence_editor
sb = vse.strips_all[STRIP_B]
for s in vse.strips_all:
    s.select = (s == sb)
vse.active_strip = sb
bpy.ops.sequencer.change_path(directory=DIR_C + os.sep, files=[{"name": "frame_0001.png"}], relative_path=False)
"""
                admit(chat + "/relink_b", relink_b)
                guard.run_confined(relink_b, script_confinement.MARK,
                                   {"STRIP_B": strip_b.name, "DIR_C": str(dir_c)}, chat + "/relink_b")
                self.assertFalse(guard.strip_script_set(strip_a, "directory"), "Strip A must stay untainted")
                self.assertTrue(guard.strip_script_set(strip_b, "directory"), "Strip B must be tainted")
                write_roots.refresh(bpy, chat_id=chat, controller=ctrl)
                # Strip A's folder stays writable; Strip B's agent-set dir_c is refused!
                write_src = 'open(TARGET, "w").write("ok")'
                admit(chat + "/ok_a", write_src)
                guard.run_confined(write_src, script_confinement.MARK,
                                   {"TARGET": str(dir_a / "from_a.txt")}, chat + "/ok_a")
                self.assertTrue((dir_a / "from_a.txt").is_file())
                admit(chat + "/deny_c", write_src)
                with self.assertRaises(guard.ScriptConfined):
                    guard.run_confined(write_src, script_confinement.MARK,
                                       {"TARGET": str(dir_c / "from_b.txt")}, chat + "/deny_c")
                self.assertFalse((dir_c / "from_b.txt").exists())
                # Deleting Strip A immediately revokes dir_a on a live deferred pin without refresh()!
                held = []
                pin_src = """
def w(t):
    open(t, "w").write("late")
HELD.append(guard.defer(w))
"""
                admit(chat + "/pin_a", pin_src)
                guard.run_confined(pin_src, script_confinement.MARK, {"guard": guard, "HELD": held}, chat + "/pin_a")
                held[0](str(dir_a / "before_rm.txt"))
                vse.strips.remove(strip_a)
                with self.assertRaises(guard.ScriptConfined):
                    held[0](str(dir_a / "after_rm.txt"))
                self.assertFalse((dir_a / "after_rm.txt").exists())


if __name__ == "__main__":
    unittest.main()
