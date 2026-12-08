# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests of what the MOTION jobs do around a clip (motion_job_safety; 2.2.0 break-it S4, S7): failure text never
carries an absolute path (POSIX, Windows drive or UNC; the motion folder named as such), and clips, which hold the
person's words, are deleted once read and swept when stale. The rollback itself runs in Blender
(test_blender_motion_plant)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import motion_job_safety as S  # noqa: E402


class PathFree(unittest.TestCase):
    def test_every_absolute_path_becomes_its_file_name(self):
        cases = {
            "[Errno 28] No space left on device: '/Users/someone/Library/Application Support/Angelo/x/clip.npz'":
                "clip.npz",
            r"Load model from C:\Users\someone\AppData\Roaming\Angelo\motion\models\graph.onnx failed": "graph.onnx",
            r"PermissionError: \\server\share\folder\clip.json": "clip.json",
            "/home/someone/.cache/x/libtorch_cuda.so: cannot open": "libtorch_cuda.so",
        }
        for text, name in cases.items():
            out = S.path_free(text)
            self.assertIn(name, out, text)
            for private in ("someone", "Users", "home", "server"):
                self.assertNotIn(private, out, text)

    def test_names_never_survive_spaces_urls_or_folder_ends(self):
        # 2.2.0 break-it v3 NIT 1: a folder name with a space, a path ending in a home folder, a file URL.
        cases = {
            r"Load model from C:\Users\Jane Doe\AppData\Roaming\Angelo\x\graph.onnx failed":
                "Load model from graph.onnx failed",
            "failed at /Users/jane": "failed at <folder>",
            "file:///Users/jane/a.txt missing": "a.txt missing",
            "and/or 1/2 stays": "and/or 1/2 stays",
        }
        for text, expected in cases.items():
            self.assertEqual(S.path_free(text), expected)

    def test_the_motion_folder_keeps_its_separator(self):
        base = os.path.join(tempfile.gettempdir(), "someone-motion")
        for spelled in (base, base + os.sep):
            self.assertEqual(S.path_free("failed in %s/clips/x.npz" % base, spelled),
                             "failed in <motion folder>/clips/x.npz")

    def test_the_motion_folder_is_named_not_spelled(self):
        base = os.path.join(tempfile.gettempdir(), "someone-motion")
        self.assertEqual(S.path_free("failed in %s/clips" % base, base), "failed in <motion folder>/clips")

    def test_text_without_paths_is_unchanged(self):
        for text in ("out_of_memory: CUDA out of memory", "exit 1", "bad_gap: frames is 17 to 57"):
            self.assertEqual(S.path_free(text), text)


class Clips(unittest.TestCase):
    def test_a_clip_is_removed_and_stale_ones_are_swept(self):
        with tempfile.TemporaryDirectory() as folder:
            clips = Path(folder, "clips")
            clips.mkdir()
            for name in ("old.json", "old.npz", "new.json", "new.npz", "keep.txt"):
                (clips / name).write_text("x", encoding="utf-8")
            past = time.time() - S.STALE_S - 10
            for name in ("old.json", "old.npz", "keep.txt"):
                os.utime(clips / name, (past, past))
            self.assertEqual(S.sweep_clips(folder), 2)
            self.assertEqual(sorted(p.name for p in clips.iterdir()), ["keep.txt", "new.json", "new.npz"])
            S.remove_clip(clips / "new")
            self.assertEqual(sorted(p.name for p in clips.iterdir()), ["keep.txt"])
            S.remove_clip(clips / "missing")   # Nothing to remove: no error.

    def test_no_clips_folder_sweeps_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(S.sweep_clips(folder), 0)


class LinkedDataNeverWritten(unittest.TestCase):
    """A motion job writes only this file's own data (anim-layers finding 12-04: In-between set a fake user on a
    linked action). Every fake-user write in the motion modules goes through ``motion_job_safety.set_fake`` / ``keep``,
    which skip linked and override data; ``keep`` holds a linked action by a reference from the job's own action."""

    def test_no_motion_module_writes_a_fake_user_but_the_guarded_helpers(self):
        import ast
        root = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
        found = []
        for path in sorted(root.glob("*.py")):
            if not (path.stem.startswith("motion_") or path.stem.startswith("job_motion")):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for func in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.Module))]:
                for node in ast.walk(func):
                    if isinstance(node, (ast.Assign, ast.AugAssign)):
                        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                        if any(isinstance(t, ast.Attribute) and t.attr == "use_fake_user" for t in targets):
                            where = (path.name, getattr(func, "name", "<module>"))
                            if where not in found:
                                found.append(where)
        found = [w for w in found if w[1] != "<module>"]
        self.assertEqual(sorted(found), [("motion_job_safety.py", "keep"), ("motion_job_safety.py", "set_fake")])

    def test_keep_and_set_fake_never_touch_linked_or_override_data(self):
        from types import SimpleNamespace
        linked = SimpleNamespace(library=SimpleNamespace(name="lib.blend"), override_library=None, use_fake_user=False,
                                 name="Walk")
        override = SimpleNamespace(library=None, override_library=object(), use_fake_user=False, name="Run")
        class Made(dict):
            name = "Walk + in-between"
        held = Made()
        note = S.keep(linked, held)
        S.set_fake(linked, True)
        S.set_fake(override, True)
        own = SimpleNamespace(library=None, override_library=None, use_fake_user=False, name="Mine")
        S.keep(own, Made())
        self.assertFalse(linked.use_fake_user or override.use_fake_user)
        self.assertIs(held[S.KEPT], linked)
        self.assertIn("linked from lib.blend", note)
        self.assertTrue(own.use_fake_user)


if __name__ == "__main__":
    unittest.main()
