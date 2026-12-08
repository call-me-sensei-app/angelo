# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No liveness probe in Angelo can disturb the process it asks about (audit 2026-11-14 F1, as a class).

``os.kill(pid, 0)`` asks "is it alive?" on POSIX. On Windows signal 0 is ``signal.CTRL_C_EVENT``, and CPython's
``os.kill`` then calls ``GenerateConsoleCtrlEvent(CTRL_C_EVENT, pid)``: it sends Ctrl+C to the console process group
with that id (a live Angelo, or whatever now has the id, and everything sharing its console group), or raises for an
id that names no group, which reads as "gone". It answers nothing. (``TerminateProcess`` is what CPython calls for
other signal values.) Every such probe in Angelo's own code must sit behind a Windows branch that answers first
(``os.name == "nt"`` / ``sys.platform == "win32"``,
then OpenProcess and GetExitCodeProcess or a wait), as ``engine_link_protocol.process_alive`` does; anything else asks
that function. Read from the sources (no Blender), so a new probe anywhere fails here.
"""
import suite_isolation  # noqa: F401

import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
SOURCES = (sorted((ROOT / "scripts/addons_core/angelo_agent").glob("*.py"))
           + sorted((ROOT / "scripts/modules").glob("angelo_*.py"))
           + sorted((ROOT / "scripts/startup").glob("angelo*.py"))
           + sorted((ROOT / "tests/python/angelo_agent").glob("*.py")))
WINDOWS = ('os.name == "nt"', "os.name == 'nt'", 'sys.platform == "win32"', "sys.platform == 'win32'")
_WINDOWS_PAIRS = (("os.name", "nt"), ("sys.platform", "win32"))


def _compare_pair(node):
    """``(op, name, value)`` for a single comparison between an attribute/name and a string literal, else None."""
    if not (isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1):
        return None
    left, right = node.left, node.comparators[0]
    if isinstance(right, ast.Constant) and isinstance(right.value, str):
        return node.ops[0], ast.unparse(left), right.value
    if isinstance(left, ast.Constant) and isinstance(left.value, str):
        return node.ops[0], ast.unparse(right), left.value
    return None


def _is_windows_check(expr):
    """True when ``expr`` tests whether the host is Windows (``os.name == 'nt'`` / ``sys.platform == 'win32'``)."""
    pair = _compare_pair(expr)
    if pair is not None:
        op, name, value = pair
        return isinstance(op, ast.Eq) and (name, value) in _WINDOWS_PAIRS
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or):
        return any(_is_windows_check(value) for value in expr.values)
    return False


def _is_non_windows_check(expr):
    """True when ``expr`` excludes Windows (``os.name != 'nt'`` / ``sys.platform != 'win32'`` / ``not <windows>``)."""
    pair = _compare_pair(expr)
    if pair is not None:
        op, name, value = pair
        return isinstance(op, ast.NotEq) and (name, value) in _WINDOWS_PAIRS
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return _is_windows_check(expr.operand)
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
        return any(_is_non_windows_check(value) for value in expr.values)
    return False


def _skips_windows(node):
    """Whether ``node`` (a function or class) carries a ``skipIf``-on-Windows or ``skipUnless``-non-Windows decorator."""
    for dec in getattr(node, "decorator_list", ()):
        if not (isinstance(dec, ast.Call) and dec.args):
            continue
        name = dec.func.attr if isinstance(dec.func, ast.Attribute) else getattr(dec.func, "id", None)
        if name == "skipIf" and _is_windows_check(dec.args[0]):
            return True
        if name == "skipUnless" and _is_non_windows_check(dec.args[0]):
            return True
    return False


def _is_signal_zero_kill(node):
    return (isinstance(node, ast.Call) and ast.unparse(node.func) == "os.kill" and len(node.args) == 2
            and isinstance(node.args[1], ast.Constant) and node.args[1].value == 0)


# What unittest never runs for a skipped TestCase: its tests and their fixtures. The loader still constructs each case
# (``__init__``), and a helper may be called from anywhere, so neither takes the class's skip (review of 7e36f9588b0).
_SKIPPED_WITH_CLASS = frozenset({"setUp", "tearDown", "setUpClass", "tearDownClass", "asyncSetUp", "asyncTearDown"})


def _skipped_with_class(name):
    return name.startswith("test") or name in _SKIPPED_WITH_CLASS


def _is_testcase(node):
    """Whether class ``node`` derives from a ``TestCase``: only then does unittest manage its class-level skip (a plain
    class keeps its methods callable whatever ``skipIf`` set on it)."""
    return any(ast.unparse(base).split(".")[-1].endswith("TestCase") for base in node.bases)


def _definition_time(node):
    """The expressions a ``def`` or ``class`` statement runs where it stands: decorators, defaults, bases, keywords."""
    exprs = list(node.decorator_list)
    if isinstance(node, ast.ClassDef):
        exprs += node.bases + [keyword.value for keyword in node.keywords]
    else:
        exprs += node.args.defaults + [default for default in node.args.kw_defaults if default is not None]
    return exprs


def probes(path):
    """``(line, guarded)`` for each ``os.kill(<pid>, 0)`` in ``path``, wherever it runs (module and class bodies, a
    ``def``'s defaults and decorators, function bodies): guarded when it sits inside a non-Windows branch
    (``os.name != 'nt'`` / ``sys.platform != 'win32'`` / ``else`` of a Windows check), when its function carries a
    ``skipIf``-on-Windows decorator (or is a test or fixture method of a ``TestCase`` class that carries one), or when
    a Windows check appears in its function's text before it.

    Known limit (review ag1-0322): that last rule reads text, not structure: a Windows check earlier in the function
    that does not return or branch away (``if os.name == "nt": pass``) still counts as answering Windows first."""
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source)
    found = []

    def visit(node, function, guard, class_skip=False):
        if _is_signal_zero_kill(node):
            before = "\n".join(lines[function.lineno - 1:node.lineno - 1]) if function is not None else ""
            found.append((node.lineno, guard or any(check in before for check in WINDOWS)))
            return
        if isinstance(node, ast.If):
            visit(node.test, function, guard)
            for child in node.body:
                visit(child, function, guard or _is_non_windows_check(node.test))
            for child in node.orelse:
                visit(child, function, guard or _is_windows_check(node.test))
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for expr in _definition_time(node):   # Run where the def stands, under its guard, never the body's skip.
                visit(expr, function, guard)
            inner = guard or (class_skip and _skipped_with_class(node.name)) or _skips_windows(node)
            for child in node.body:
                visit(child, node, inner)
            return
        if isinstance(node, ast.ClassDef):
            for expr in _definition_time(node):
                visit(expr, function, guard)
            methods_skip = _is_testcase(node) and _skips_windows(node)
            for child in node.body:   # The class body runs at definition; its TestCase methods take its skip.
                visit(child, function, guard, class_skip=methods_skip)
            return
        for child in ast.iter_child_nodes(node):
            visit(child, function, guard)

    visit(tree, None, False)
    return found


class ProbeTests(unittest.TestCase):
    def test_every_signal_zero_probe_answers_windows_first(self):
        unguarded = ["%s:%d" % (path.relative_to(ROOT), line) for path in SOURCES
                     for line, guarded in probes(path) if not guarded]
        self.assertEqual(unguarded, [], "On Windows os.kill(pid, 0) sends Ctrl+C to that console process group and "
                         "answers nothing: ask engine_link_protocol.process_alive (or answer Windows first)")

    def test_the_scan_finds_a_probe(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            probe = Path(folder) / "probe.py"
            probe.write_text("import os\ndef alive(pid):\n    os.kill(pid, 0)\n", encoding="utf-8")
            self.assertEqual(probes(probe), [(3, False)])

    def test_the_scan_accepts_non_windows_branches_and_skipif_without_accepting_unguarded_siblings(self):
        # ag1-0322 S2: a plain class's skip, defaults, module and class bodies are read too.
        import tempfile
        sample = (
            "import os, sys, unittest\n"
            "def guarded_branch(pid):\n"
            "    if os.name != 'nt':\n"
            "        os.kill(pid, 0)\n"
            "def unguarded_after_branch(pid):\n"
            "    if os.name != 'nt':\n"
            "        pass\n"
            "    os.kill(pid, 0)\n"
            "def unguarded_else_branch(pid):\n"
            "    if os.name != 'nt':\n"
            "        pass\n"
            "    else:\n"
            "        os.kill(pid, 0)\n"
            "@unittest.skipIf(os.name == 'nt', 'POSIX only')\n"
            "def skipped_fn(pid):\n"
            "    os.kill(pid, 0)\n"
            "@unittest.skipIf(sys.platform == 'darwin', 'non-macOS')\n"
            "def wrong_skip_fn(pid):\n"
            "    os.kill(pid, 0)\n"
            "@unittest.skipIf(sys.platform == 'win32', 'POSIX only')\n"
            "class SkippedClass:\n"
            "    def check(self, pid):\n"
            "        os.kill(pid, 0)\n"
            "@unittest.skipIf(sys.platform == 'win32', 'POSIX only')\n"
            "class SkippedCase(unittest.TestCase):\n"
            "    def test_check(self):\n"
            "        os.kill(1, 0)\n"
            "    def __init__(self, *args):\n"
            "        os.kill(1, 0)\n"
            "@unittest.skipIf(os.name == 'nt', 'POSIX only')\n"
            "def skipped_default(alive=os.kill(1, 0)):\n"
            "    pass\n"
            "os.kill(1, 0)\n"
            "class Body:\n"
            "    seen = os.kill(1, 0)\n"
            "if os.name != 'nt':\n"
            "    def defined_off_windows(pid):\n"
            "        os.kill(pid, 0)\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            probe = Path(folder) / "sample.py"
            probe.write_text(sample, encoding="utf-8")
            self.assertEqual(probes(probe), [
                (4, True),
                (8, False),
                (13, False),
                (16, True),
                (19, False),
                (23, False),   # A plain class: skipIf only marks it; SkippedClass().check(pid) still runs.
                (27, True),    # A TestCase's test: unittest skips it.
                (29, False),   # Its __init__: the loader constructs the case before the skip is checked.
                (31, False),   # A default runs at the def, whatever the function's own skip.
                (33, False),   # Module level.
                (35, False),   # A class body runs at definition.
                (38, True),    # Defined only off Windows.
            ])


if __name__ == "__main__":
    unittest.main()
