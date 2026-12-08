# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The guard mutation harness can run at this head (break-it r2 S5): every mutation's snippet occurs exactly once in
its file (the harness refuses one that occurs 0 or 2+ times, so a refactor that moves a guard silently drops its
evidence), its replacement changes the file, and its case is a check of a suite the harness runs. No Blender needed:
the harness itself (``wrapped_op_guard_mutations.py``) needs a lane VM or a slot."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import fnmatch
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
import wrapped_op_guard_mutations as harness  # noqa: E402


def _first_string(nodes):
    return nodes[0].value if nodes and isinstance(nodes[0], ast.Constant) and isinstance(nodes[0].value, str) else None


def _recorded(node):
    """The names a ``check(...)`` or ``refusal(...)`` call under ``node`` records: ``{string}`` and ``{variable}``."""
    strings, variables = set(), set()
    for call in ast.walk(node):
        if isinstance(call, ast.Call) and getattr(call.func, "id", None) in ("check", "refusal") and call.args:
            first = call.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                strings.add(first.value)
            elif isinstance(first, ast.Name):
                variables.add(first.id)
    return strings, variables


def _table(function, iterable):
    """The literal rows a loop iterates: ``rows`` or ``enumerate(rows)``, ``rows`` a tuple or list literal assigned
    in the same function (or the literal itself)."""
    if isinstance(iterable, ast.Call) and getattr(iterable.func, "id", None) == "enumerate" and iterable.args:
        iterable = iterable.args[0]
    if isinstance(iterable, ast.Name):
        assigned = [node.value for node in ast.walk(function) if isinstance(node, ast.Assign)
                    and any(getattr(target, "id", None) == iterable.id for target in node.targets)]
        iterable = assigned[-1] if len(assigned) == 1 else None
    return list(iterable.elts) if isinstance(iterable, (ast.Tuple, ast.List)) else []


def _checks(path):
    """The names a suite records as checks: the first argument of each ``check(...)`` or ``refusal(...)`` call, and
    the first item of each row of a literal table that a loop iterates and passes, by that item, to one of them
    (``for name, ... in rows`` or ``for index, (name, ...) in enumerate(rows)``)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = _recorded(tree)[0]
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for loop in ast.walk(function):
            if not isinstance(loop, ast.For):
                continue
            variables = _recorded(loop)[1]
            shapes = {len(target.elts) for target in ast.walk(loop.target)
                      if isinstance(target, ast.Tuple) and target.elts and isinstance(target.elts[0], ast.Name)
                      and target.elts[0].id in variables}
            names |= {_first_string(row.elts) for row in _table(function, loop.iter)
                      if isinstance(row, ast.Tuple) and len(row.elts) in shapes} - {None}
    return names


class Anchors(unittest.TestCase):
    def test_every_snippet_occurs_exactly_once_and_its_replacement_changes_it(self):
        for name, old, new, case in harness.MUTATIONS:
            with self.subTest(case=case, file=name):
                text = (ROOT / harness.A / name).read_text(encoding="utf-8")
                self.assertEqual(text.count(old), 1)
                self.assertNotEqual(old, new)
                self.assertNotEqual(text.replace(old, new), text)

    def test_every_case_is_a_check_of_a_suite_the_harness_runs(self):
        suites = sorted(path for path in HERE.glob("test_blender_*.py")
                        if fnmatch.fnmatch(path.stem, harness.INCLUDE))
        self.assertTrue(suites)
        named = set().union(*(_checks(path) for path in suites))
        for _name, _old, _new, case in harness.MUTATIONS:
            with self.subTest(case=case):
                self.assertIn(case, named)
        cases = {case for *_rest, case in harness.MUTATIONS}
        self.assertLessEqual(harness.LAYERED, cases)


if __name__ == "__main__":
    unittest.main()
