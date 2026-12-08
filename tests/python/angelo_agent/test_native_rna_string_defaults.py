# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scan ``source/blender``'s ``.cc`` files for a literal ``""`` default in ``RNA_def_string`` and its
``_dir_path``, ``_file_path`` and ``_file_name`` variants with a simple first argument and a quoted identifier.

``rna_define.cc`` reports an empty-string default as an error. Blender uses ``nullptr`` for an unset default.
Native startup with ``--debug-exit-on-error`` remains the broader check.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# RNA_def_string(_dir_path|_file_path|_file_name)(struct, "identifier", default, ...): the default is the third argument.
EMPTY_DEFAULT = re.compile(r'\bRNA_def_string(?:_dir_path|_file_path|_file_name)?\(\s*[^,()]+,\s*"[^"]*",\s*""\s*,')


def empty_defaults(text):
    return [text[:match.start()].count("\n") + 1 for match in EMPTY_DEFAULT.finditer(text)]


class RnaStringDefaultTests(unittest.TestCase):
    def test_no_rna_string_property_has_an_empty_string_default(self):
        found = []
        for path in sorted((ROOT / "source/blender").rglob("*.cc")):
            text = path.read_text(encoding="utf-8", errors="replace")
            if "RNA_def_string" in text:
                found += ["%s:%d" % (path.relative_to(ROOT).as_posix(), line) for line in empty_defaults(text)]
        self.assertEqual([], found, "pass nullptr, not \"\", as an RNA string property's default")

    def test_the_check_finds_the_shape_it_guards(self):
        self.assertEqual(empty_defaults('prop = RNA_def_string_dir_path(ot->srna,\n  "root",\n  "",\n  0, "A", "B");'), [1])
        self.assertEqual(empty_defaults('RNA_def_string(ot->srna, "name", nullptr, 0, "A", "B");'), [])
        self.assertEqual(empty_defaults('RNA_def_string(srna, "name", "default", 64, "A", "");'), [])


if __name__ == "__main__":
    unittest.main()
