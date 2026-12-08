# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every refusal code the add-on writes is one of ``refusal_codes.CODES``, read from its source without Blender.

``RefusalError`` refuses an unknown code by raising ``ValueError``, so a refusal raised with one never reaches the
person or the agent as a refusal: the operator or tool fails instead (2.1.0 shipped Scatter's ``NOT_FOUND`` and
``TOO_LARGE`` and Camera Look's ``NOT_FOUND`` that way). A tool result's ``error_code`` outside CODES is read as
``UNKNOWN`` by ``refusal_code``, which ``request_recovery`` holds as a change that may have happened (the tool gate's
``REFUSED`` for a call that never ran). The scan finds, across the add-on:

* every class that derives from ``RefusalError`` (through any chain of the add-on's own classes), and every call to
  one with a literal ``code=`` (or ``refusal_code=``, the domain errors' override);
* ``refusal_codes.coded(error, code)`` with a literal code;
* every ``_REFUSAL_CODES`` table's values (domain code to refusal code);
* every literal ``"error_code"`` in a dict, except the named result codes below, each with the reason it is not a
  refusal class.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent.refusal_codes import CODES  # noqa: E402

# Result codes that are not refusal classes, by module, and why each is safe to leave outside CODES.
RESULT_CODES = {
    ("script_document.py", "DOCUMENT_REPLACED"): "a host decision that ends the request (plan_recovery); read as "
                                                 "UNKNOWN on purpose, it holds the request for the person",
    ("goal_controls.py", "PERSON_CHOSE"): "angelo_goal's own answer; the tool is read-only, so recovery never reads it",
    ("goal_controls.py", "LOCKED"): "angelo_goal's own answer; the tool is read-only, so recovery never reads it",
}


def _trees():
    return {path: ast.parse(path.read_text(encoding="utf-8")) for path in sorted(ADDON.rglob("*.py"))}


def _name(node):
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None


def refusal_classes(trees):
    bases = {}
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                bases.setdefault(node.name, set()).update(_name(base) for base in node.bases)
    found, grew = {"RefusalError"}, True
    while grew:
        grew = False
        for name, parents in bases.items():
            if name not in found and parents & found:
                found.add(name)
                grew = True
    return found


def _imports_coded(tree):
    """Whether a module's ``coded`` is refusal_codes' (external_mcp_hidden has an MCP result ``coded`` of its own)."""
    return any(isinstance(node, ast.ImportFrom) and (node.module or "").endswith("refusal_codes")
               and any(alias.name == "coded" for alias in node.names) for node in ast.walk(tree))


def literal_codes(trees=None):
    """``[(module, line, what, code)]`` for every literal refusal code written in the add-on."""
    trees = trees or _trees()
    classes = refusal_classes(trees)
    found = []
    for path, tree in trees.items():
        coded = _imports_coded(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = _name(node.func)
                values = []
                if name in classes:
                    values = [(name, k.value) for k in node.keywords if k.arg in ("code", "refusal_code")]
                elif name == "coded" and coded and len(node.args) >= 2:
                    values = [("coded", node.args[1])]
                found += [(path.name, node.lineno, what, v.value) for what, v in values
                          if isinstance(v, ast.Constant) and v.value is not None]
            elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict) \
                    and any(_name(target) == "_REFUSAL_CODES" for target in node.targets):
                found += [(path.name, node.lineno, "_REFUSAL_CODES", v.value) for v in node.value.values
                          if isinstance(v, ast.Constant)]
            elif isinstance(node, ast.Dict):
                found += [(path.name, node.lineno, "error_code", v.value) for k, v in zip(node.keys, node.values)
                          if isinstance(k, ast.Constant) and k.value == "error_code" and isinstance(v, ast.Constant)
                          and (path.name, v.value) not in RESULT_CODES]
    return found


class RefusalCodeTests(unittest.TestCase):
    def test_every_literal_refusal_code_is_a_closed_code(self):
        bad = ["%s:%d %s %r" % item for item in literal_codes() if item[3] not in CODES]
        self.assertEqual(bad, [], "use a code from refusal_codes.CODES (VALIDATION for a missing name, "
                                  "LIMIT_EXCEEDED for too much, UNSUPPORTED for a call that cannot run)")

    def test_the_scan_sees_the_refusals_it_guards(self):
        """The scan is not vacuous: it finds hundreds of refusals, the domain classes and each table."""
        found = literal_codes()
        whats = {what for _module, _line, what, _code in found}
        self.assertGreater(len(found), 300)
        for what in ("RefusalError", "ScatterError", "LookError", "JobRequestError", "_REFUSAL_CODES", "error_code"):
            self.assertIn(what, whats)

    def test_a_bad_code_is_caught(self):
        tree = ast.parse("from .refusal_codes import RefusalError, coded\n"
                         "class BoomError(RefusalError):\n    pass\n"
                         "def f(e):\n    raise BoomError('x', code='NOT_FOUND')\n"
                         "def g(e):\n    raise coded(e, 'TOO_LARGE')\n"
                         "R = {'error_code': 'REFUSED'}\n")
        codes = sorted(item[3] for item in literal_codes({ADDON / "boom.py": tree}))
        self.assertEqual(codes, ["NOT_FOUND", "REFUSED", "TOO_LARGE"])

    def test_every_named_result_code_still_exists(self):
        for (module, code), reason in RESULT_CODES.items():
            self.assertIn('"%s"' % code, (ADDON / module).read_text(encoding="utf-8"), (module, code))
            self.assertGreater(len(reason), 40)


if __name__ == "__main__":
    unittest.main()
