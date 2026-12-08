# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Translated names in a sentence go through ``ui_text.list_join`` (the language's own separator, Arabic in reading
order), never ``", ".join(iface_(...) ...)``: that laid an Arabic list out last-first with its commas on the wrong side
(2.2.0 UI audit FR-13). Found again in the Quick Helpers wheel's "opens" hint on its restack for 2.3.0, so the rule is
checked across the add-on, not per module."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import unittest
from pathlib import Path

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
TRANSLATORS = {"iface_", "tip_", "rpt_"}
# Sites in 2.2.0's shipped code found by this scan; each is a 2.3.0 follow-up of its own feature, not this guard's.
KNOWN = {
    ("look_ui.py", 'stages=", ".join(iface_(STAGE_LABELS[name]) for name in receipt["stages"])))'),
    ("look_autofocus.py", 'shown = {key: ", ".join(iface_(item) for item in value) '
                         'if isinstance(value, (list, tuple)) else value'),
    ("look_card.py", 'stages = ", ".join(iface_(STAGE_LABELS[name]) for name in receipt.get("stages", ()))'),
    ("rig_auto_receipt.py", 'names = ", ".join(iface_(name) for name in guessed)'),
}


def _translated(node):
    """The translator a join's items are made with, when every item is one call of ``iface_``/``tip_``/``rpt_``."""
    if isinstance(node, (ast.GeneratorExp, ast.ListComp)):
        node = node.elt
    elif isinstance(node, (ast.List, ast.Tuple)) and node.elts:
        names = {_translated(elt) for elt in node.elts}
        return names.pop() if len(names) == 1 else None
    if isinstance(node, ast.IfExp):
        names = {_translated(node.body), _translated(node.orelse)}
        return names.pop() if len(names) == 1 else None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in TRANSLATORS:
        return node.func.id
    return None


def separator_joins(source):
    """``(line, translator)`` for each ``"<separator>".join(<translated items>)`` with a comma-like literal."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join"
                and isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str)
                and node.func.value.value.strip() in (",", "、", "،") and len(node.args) == 1):
            name = _translated(node.args[0])
            if name:
                found.append((node.lineno, name))
    return found


class ListJoinSitesTests(unittest.TestCase):
    def test_no_module_joins_translated_names_with_a_fixed_separator(self):
        found, seen = [], set()
        for path in sorted(ADDON.rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            lines = source.splitlines()
            for line, name in separator_joins(source):
                key = (path.relative_to(ADDON).as_posix(), lines[line - 1].strip())
                if key not in KNOWN or key in seen:
                    found.append("%s:%d: %s items joined with a fixed separator; use ui_text.list_join"
                                 % (path.relative_to(ADDON), line, name))
                seen.add(key)
        self.assertEqual(found, [])
        self.assertEqual(KNOWN - seen, set(), "a known site was fixed: take it off KNOWN")

    def test_the_scan_finds_each_shape_and_leaves_other_joins(self):
        self.assertEqual(separator_joins('x = ", ".join(iface_(c) for c in cs)'), [(1, "iface_")])
        self.assertEqual(separator_joins('x = ", ".join([tip_(a), tip_(b)])'), [(1, "tip_")])
        self.assertEqual(separator_joins('x = "、".join(rpt_(c) for c in cs)'), [(1, "rpt_")])
        self.assertEqual(separator_joins('x = ", ".join(names)'), [])   # Names (data) are never translated.
        self.assertEqual(separator_joins('x = " ".join(iface_(c) for c in cs)'), [])   # Words, not a list.
        self.assertEqual(separator_joins('x = list_join(iface_(c) for c in cs)'), [])

if __name__ == "__main__":
    unittest.main()
