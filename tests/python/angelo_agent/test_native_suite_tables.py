# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The suite tables name each file once, and each comment belongs to its own line.

The ``native_suite_*.py`` modules classify every file of this folder in dict and set literals (``EXCLUDED`` with a
reason per file, ``HELPERS``, the manifest's suites). Python keeps the last value of a repeated dict key and folds a
repeated set entry without a word, so a second entry for a file silently replaces or hides the first: at 6434e7c,
``native_suite_other_files.EXCLUDED`` gave ``measure_parts_check.py`` two different reasons (only the later one
counted) and ``HELPERS`` listed ``qa_look.py`` twice with different purposes. One line also carried a neighbour's
comment pasted after its own (``# ...  # Hooks at rest and moved, ...``), describing the wrong file. Every literal in
these modules is held to one entry per key here, and every comment to one ``#`` sentence per line.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import collections
import io
from pathlib import Path
import tokenize
import unittest

HERE = Path(__file__).resolve().parent


def repeated_entries(source):
    """``[(line, entry), ...]`` for each constant key of a dict literal, or entry of a set literal, given twice."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Dict):
            entries = [key for key in node.keys if isinstance(key, ast.Constant)]
        elif isinstance(node, ast.Set):
            entries = [entry for entry in node.elts if isinstance(entry, ast.Constant)]
        else:
            continue
        counts = collections.Counter(entry.value for entry in entries)
        found += [(entry.lineno, entry.value) for entry in entries if counts[entry.value] > 1]
    return found


def stacked_comments(source):
    """Lines whose comment holds a second comment (``#  a  # b``), the mark of a comment pasted onto another's."""
    return [token.start[0] for token in tokenize.generate_tokens(io.StringIO(source).readline)
            if token.type == tokenize.COMMENT and "  # " in token.string]


class SuiteTables(unittest.TestCase):
    def modules(self):
        files = sorted(HERE.glob("native_suite_*.py"))
        self.assertTrue(files)
        return [(path.name, path.read_text(encoding="utf-8")) for path in files]

    def test_each_table_names_a_file_once(self):
        for name, source in self.modules():
            with self.subTest(module=name):
                self.assertEqual(repeated_entries(source), [])

    def test_each_comment_is_its_own_lines(self):
        for name, source in self.modules():
            with self.subTest(module=name):
                self.assertEqual(stacked_comments(source), [])

    def test_the_checks_find_what_they_name(self):
        source = ('TABLE = {\n    "a.py": "first",\n    "b.py": "other",\n    "a.py": "second",\n}\n'
                  'NAMES = frozenset({\n    "c.py",   # Its own.\n    "c.py",\n    "d.py",  # Mine.  # A neighbour\'s.\n})\n')
        self.assertEqual(repeated_entries(source), [(2, "a.py"), (4, "a.py"), (7, "c.py"), (8, "c.py")])
        self.assertEqual(stacked_comments(source), [9])
        self.assertEqual(repeated_entries('T = {"a": 1, "b": 2}\nS = {"x", "y"}\n'), [])


if __name__ == "__main__":
    unittest.main()
