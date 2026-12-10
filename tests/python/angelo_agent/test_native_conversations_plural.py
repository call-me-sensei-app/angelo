# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Delete question's sentence is built the way ``plural_`` takes it.

2026-12-08: ``keep_sentence`` passed ``count=`` while also passing the count as ``plural_``'s first argument, so it
raised ``TypeError: plural_() got multiple values for argument 'count'`` while the question row was drawn. The row's
coral block and title had already been drawn, and the exception took the Cancel/Delete buttons with it: the person saw
"Delete <chat>?" over an inert block, and the chat could never be deleted. ``conversations_popover._header`` had the
same call shape on the Recently Deleted page.

Pinned here without Blender: the call shape is read from the source (``conversations_ui`` imports bpy), and
``plural_`` itself is called the way the source now calls it.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import ui_text  # noqa: E402

SOURCES = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"


def plural_calls(path):
    """Every ``plural_(...)`` call in ``path`` as ``(line, passes_count_keyword, positional_count)``."""
    tree = ast.parse((SOURCES / path).read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
        if name != "plural_":
            continue
        keyword = any(item.arg == "count" for item in node.keywords)
        found.append((node.lineno, keyword, bool(node.args)))
    return found


class CallShapeTests(unittest.TestCase):
    def test_no_call_passes_the_count_twice(self):
        for path in ("conversations_ui.py", "conversations_popover.py"):
            for line, keyword, positional_count in plural_calls(path):
                with self.subTest(file=path, line=line):
                    self.assertFalse(keyword and positional_count,
                                     "plural_ takes its count first: passing count= too raises TypeError")

    def test_the_delete_sentence_reads_in_english(self):
        sentence = ui_text.plural_(30, "It moves to Recently Deleted, where you can restore it for {count} day.",
                                   "It moves to Recently Deleted, where you can restore it for {count} days.")
        self.assertIn("30 days", sentence)


class RowImportTests(unittest.TestCase):
    def test_a_chat_row_imports_the_date_helper_it_calls(self):
        """2026-12-09: `_chat` called format_when but still imported format_clock, so every chat row raised NameError
        while drawing: the titles showed, no row registered a hit, and no chat could be switched to."""
        tree = ast.parse((SOURCES / "conversations_popover.py").read_text(encoding="utf-8"))
        chat = next(node for node in ast.walk(tree)
                    if isinstance(node, ast.FunctionDef) and node.name == "_chat")
        imported = set()
        for node in ast.walk(chat):
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("ui_formats"):
                imported.update(alias.name for alias in node.names)
        called = {node.func.id for node in ast.walk(chat)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                  and node.func.id.startswith("format_")}
        self.assertEqual(called, {"format_when"}, "the row says its day")
        self.assertTrue(called <= imported, "every format_* a row calls is imported in it")


if __name__ == "__main__":
    unittest.main()
