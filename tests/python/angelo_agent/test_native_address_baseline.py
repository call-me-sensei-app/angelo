# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The address-identity gate's R12 baseline is a ratchet: it only shrinks (``address_baseline_r12``).

A finding no proof claims passes only while its (file, function, kind) entry lists its normalised statement; one more
site there, a site anywhere unlisted, or a new site that replaces an old one with the count unchanged, fails. A
listed statement no finding has fails as stale until it is removed. Every entry carries the baseline's reason, and the gate's main routes proofs and the baseline
through one function (``run_address_identity_gate.gate_problems``). Dependency-free.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import address_baseline_r12 as baseline  # noqa: E402


def finding(file, scope, kind, line, statement="window = w.as_pointer()"):
    site = SimpleNamespace(file=file, line=line, column=1, occurrence=1, location=lambda: "%s:%d:1" % (file, line))
    return SimpleNamespace(site=site, scope=scope, kind=kind, detail="d", statement=statement,
                           display=lambda: "%s:%d:1 %s d (%s)" % (file, line, kind, scope))


class BaselineRatchetTests(unittest.TestCase):
    LISTED = {("a.py", "f", "stored"): ("window = w.as_pointer()", "window = w.as_pointer()")}

    def test_exactly_the_listed_sites_pass(self):
        rows = [finding("a.py", "f", "stored", 3), finding("a.py", "f", "stored", 9)]
        self.assertEqual(baseline.check_baseline(rows, self.LISTED), [])

    def test_one_more_site_or_an_unlisted_one_fails(self):
        rows = [finding("a.py", "f", "stored", n) for n in (3, 9, 12)] + [finding("b.py", "g", "passed", 1)]
        problems = baseline.check_baseline(rows, self.LISTED)
        self.assertEqual(len(problems), 2)
        self.assertTrue(all(problem.startswith("unaudited ") for problem in problems))
        self.assertTrue(any("a.py:12" in problem for problem in problems))

    def test_a_shrunk_or_empty_entry_fails_as_stale(self):
        for rows in ([finding("a.py", "f", "stored", 3)], []):
            problems = baseline.check_baseline(rows, self.LISTED)
            self.assertEqual(len(problems), 2 - len(rows))
            self.assertTrue(all(p.startswith("stale baseline a.py:f stored 'window = w.as_pointer()'") for p in problems))

    def test_a_new_site_replacing_a_listed_one_fails_with_the_count_unchanged(self):
        rows = [finding("a.py", "f", "stored", 3), finding("a.py", "f", "stored", 9, "region = r.as_pointer()")]
        problems = baseline.check_baseline(rows, self.LISTED)
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(any(p.startswith("unaudited a.py:9") for p in problems))
        self.assertTrue(any(p.startswith("stale baseline") for p in problems))

    def test_the_baseline_is_well_formed(self):
        self.assertEqual(baseline.BASELINE, {})
        for (file, scope, kind), statements in baseline.BASELINE.items():
            self.assertTrue(file.endswith(".py") and scope and kind and statements, (file, scope, kind))
            self.assertTrue(isinstance(statements, tuple) and all(isinstance(s, str) and s for s in statements))
        self.assertEqual(baseline.REASON, "R12 2.3.0 UI code, converted in 2.4.0")

    def test_the_gate_checks_every_unproven_finding_against_the_baseline(self):
        source = (HERE / "run_address_identity_gate.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
        self.assertIn("gate_problems(reading, audited, baseline, findings)", ast.unparse(main))
        problems = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "gate_problems")
        self.assertIn("baseline.check_baseline([row for row in findings if row not in proven])", ast.unparse(problems))


if __name__ == "__main__":
    unittest.main()
