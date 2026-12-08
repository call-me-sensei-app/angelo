# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The file tools pointed outside the chat's file workspace say where the person's other files come from
(``file_tool_text``; doc/angelo/agent_chat.rst, "Folder as context"). No Blender.

Why: a user asked Angelo to read his folders and was told to drag files into the chat; a model asked for "my
Documents/refs folder" tried that path in the workspace and got a bare OS error.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import file_tool_text, files  # noqa: E402


class OutsideTests(unittest.TestCase):
    def test_the_refusal_it_recognizes_is_the_file_tools_own(self):
        for path in ("/Users/me/Documents/refs", "../elsewhere", ".hidden/x"):
            with self.subTest(path=path), self.assertRaises(ValueError) as caught:
                files.relative_path(path)
            self.assertEqual(str(caught.exception), file_tool_text.NOT_RELATIVE)

    def test_a_missing_or_outside_path_names_folder_as_context(self):
        with tempfile.TemporaryDirectory() as folder:
            workspace = files.FileWorkspace(folder)
            paths = ["Documents/refs", "/Users/me/Documents/refs"]
            if sys.platform == "win32":   # Elsewhere a backslash is a character of one name, refused as storage text.
                paths.append(r"D:\Assets\wood")
            for path in paths:
                with self.subTest(path=path), self.assertRaises(ValueError) as caught:
                    file_tool_text.execute(workspace, "angelo_list_files", {"path": path})
                self.assertIn("Folder as context", str(caught.exception))
                self.assertIn("only when they attach it themselves", str(caught.exception))

    def test_every_other_error_is_left_as_it_is(self):
        self.assertEqual(str(file_tool_text.outside(ValueError("Choose a regular file up to 20 MiB"))),
                         "Choose a regular file up to 20 MiB")
        error = PermissionError("denied")
        self.assertIs(file_tool_text.outside(error), error)

    def test_both_runtimes_are_told_how_another_folder_is_read(self):
        from angelo_agent.providers import CLAUDE_INSTRUCTIONS, INSTRUCTIONS
        for text in (CLAUDE_INSTRUCTIONS, INSTRUCTIONS):
            self.assertIn("only when they attach one (+ menu > Folder as context…)", " ".join(text.split()))


if __name__ == "__main__":
    unittest.main()
