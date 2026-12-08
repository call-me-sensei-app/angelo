# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Save Crash Report under a name typed without ``.json`` claims the ``.json`` beside the pick by the shared rule for
files beside a pick (``clip_paths.claim``), never by vouching the derived name (crash_flow.CrashFlow.save_to).

Evidence: the break-it review of Pixel Art v8 (SHOULD-1) found save_to vouching ``<name>.json`` before checking it, so
a file of the person's at that name was replaced unasked and a hard link put there was written through. The class:
every file Angelo derives beside the person's pick (the FBX clip export uses the same claim).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import inspect
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import clip_paths, crash_flow, owned_paths  # noqa: E402

TEXT = '{"report": "the text that would be sent"}'


class SaveTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))
        self.made = set()   # C's record of what Angelo made, as the native guard keeps it.
        real_create = owned_paths.create_beside

        def create_beside(named, name):
            path = real_create(named, name)
            self.made.add(os.fspath(path))
            return path
        for patch in (mock.patch.object(owned_paths, "_OWNED", lambda path: path in self.made),
                      mock.patch.object(owned_paths, "create_beside", create_beside)):
            patch.start()
            self.addCleanup(patch.stop)
        self.saved = []
        self.flow = SimpleNamespace(text=TEXT, mark_saved=lambda: self.saved.append(True))

    def save(self, name):
        return crash_flow.CrashFlow.save_to(self.flow, self.folder / name)

    def test_a_new_name_is_made_beside_the_pick_and_written(self):
        written = self.save("report")
        self.assertEqual((written.name, written.read_text().rstrip("\n")), ("report.json", TEXT))
        self.assertEqual(self.saved, [True])
        self.assertIn(os.fspath(written), self.made)

    def test_a_persons_file_at_the_derived_name_survives_an_unconfirmed_save(self):
        theirs = self.folder / "report.json"
        theirs.write_text("their own notes")
        with self.assertRaises(clip_paths.ReplaceUnconfirmed) as caught:
            self.save("report")
        self.assertEqual(caught.exception.paths, [os.fspath(theirs)])
        self.assertEqual(theirs.read_text(), "their own notes")
        self.assertEqual(self.saved, [])

    def test_a_hard_link_at_the_derived_name_is_never_written_through(self):
        elsewhere = self.folder / "elsewhere.txt"
        elsewhere.write_text("someone else's file")
        os.link(elsewhere, self.folder / "report.json")
        with self.assertRaises(clip_paths.ReplaceUnconfirmed):
            self.save("report")
        self.assertEqual(elsewhere.read_text(), "someone else's file")

    def test_a_link_or_a_folder_at_the_derived_name_is_refused(self):
        elsewhere = self.folder / "elsewhere.txt"
        elsewhere.write_text("kept")
        os.symlink(elsewhere, self.folder / "linked.json")
        (self.folder / "folder.json").mkdir()
        for name in ("linked", "folder"):
            with self.assertRaises(clip_paths.NotAFile, msg=name):
                self.save(name)
        self.assertEqual(elsewhere.read_text(), "kept")

    def test_angelos_own_earlier_save_is_replaced_and_a_picked_json_is_written(self):
        first = self.save("report")
        self.flow.text = TEXT.replace("text", "newer text")
        self.assertEqual(self.save("report").read_text().rstrip("\n"), self.flow.text)   # Made by Angelo: its own.
        self.assertEqual(first.read_text().rstrip("\n"), self.flow.text)
        picked = self.folder / "picked.json"   # Chosen in the browser by its full name: the browser's own warning.
        picked.write_text("old")
        self.assertEqual(self.save("picked.json"), picked)
        self.assertEqual(picked.read_text().rstrip("\n"), self.flow.text)

    def test_no_derived_name_is_ever_vouched(self):
        tree = ast.parse(textwrap.dedent(inspect.getsource(crash_flow.CrashFlow.save_to)))
        called = {node.func.attr for node in ast.walk(tree)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
        self.assertNotIn("vouched_during", called)
        self.assertIn("claim", called)


if __name__ == "__main__":
    unittest.main()
