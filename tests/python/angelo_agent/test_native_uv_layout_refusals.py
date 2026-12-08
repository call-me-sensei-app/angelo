# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV Layout's refusals a person can meet are translatable templates; the agent keeps their English
(``uv_layout_refusals``; doc/angelo/uv_layout.rst, "Refusals")."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import uv_layout_refusals as ref  # noqa: E402

SOURCE = ROOT / "scripts/addons_core/angelo_agent/uv_layout.py"


class RefusalTests(unittest.TestCase):
    def test_the_agent_reads_the_english(self):
        error = ref.Refusal(ref.TOO_MANY_TILES, tiles=100)
        self.assertIsInstance(error, ValueError)
        self.assertEqual(str(error), "The layout needs more than 100 tiles: lower the density")
        self.assertEqual((error.template, error.fields), (ref.TOO_MANY_TILES, {"tiles": 100}))

    def test_the_person_reads_the_template_and_anything_else_as_it_is(self):
        self.assertEqual(ref.text(ref.Refusal(ref.NO_MESH)), "UV Layout needs at least one mesh")
        self.assertEqual(ref.text(ValueError("mips must be a whole number")), "mips must be a whole number")
        self.assertEqual(ref.text(RuntimeError()), "RuntimeError")

    def test_every_template_formats_with_its_fields(self):
        fields = {"name": "Crate", "count": 2, "density": "400", "span": "1.20", "tiles": 100}
        for name in ("CHANGED", "NO_MESH", "NO_FACES", "NOT_EDITING", "OTHER_EDITING", "TOO_WIDE", "TOO_MANY_TILES"):
            with self.subTest(name=name):
                self.assertTrue(ref.english(getattr(ref, name), fields))

    def test_a_counted_refusal_has_both_numbers(self):
        """"1 island is", "2 islands are": a plural_ family, never "island(s)" (localization.rst)."""
        one = ref.Refusal(ref.TOO_WIDE, count=1, density="400", span="1.20")
        two = ref.Refusal(ref.TOO_WIDE, count=2, density="400", span="1.20")
        self.assertTrue(str(one).startswith("1 island is wider than a tile at 400 px/m"), str(one))
        self.assertTrue(str(two).startswith("2 islands are wider than a tile at 400 px/m"), str(two))
        self.assertEqual(ref.text(two), str(two))   # Outside Blender, plural_ gives the English.

    def test_only_spec_validation_raises_plain_english(self):
        """A plain ValueError in uv_layout.py is a spec error only a script can make (``validate``); every other
        refusal is a template."""
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        for function in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            for node in ast.walk(function):
                if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and \
                        getattr(node.exc.func, "id", None) == "ValueError":
                    with self.subTest(function=function.name, line=node.lineno):
                        self.assertEqual(function.name, "validate")


if __name__ == "__main__":
    unittest.main()
