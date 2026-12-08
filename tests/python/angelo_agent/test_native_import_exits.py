# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No file of this folder imports a sibling that ends the process when imported.

Many entry points here stop at import outside their own phase (a Blender half after ``raise SystemExit``, a driver's
``sys.exit(main())`` without a ``__main__`` guard). Imported as a library, such a module ends its importer quietly with
exit code 0: the Windows hidden-window proof imported ``app_command`` from ``check_external_mcp_clients`` and ended
before Claude Code started, printing nothing, on ab-opus (2026-11-26). Helpers shared by such files go into a module
that does not exit; this test finds every import of one that does, anywhere in a file (lazy imports included).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _is_main_guard(test):
    return (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id == "__name__"
            and any(isinstance(op, ast.Eq) for op in test.ops))


def _exits(statement):
    """Whether ``statement``, run at import, ends the process (``raise SystemExit``, ``sys.exit``, ``os._exit``)."""
    if isinstance(statement, ast.Raise) and statement.exc is not None:
        target = statement.exc.func if isinstance(statement.exc, ast.Call) else statement.exc
        return isinstance(target, ast.Name) and target.id == "SystemExit"
    if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
        function = statement.value.func
        return (isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name)
                and (function.value.id, function.attr) in {("sys", "exit"), ("os", "_exit")})
    return False


def exits_on_import(tree):
    """Whether importing the module ``tree`` may end the process: a statement at module level (or in a module-level
    ``if``, ``else`` or ``try`` other than ``if __name__ == "__main__"``) that exits."""
    def walk(statements):
        for statement in statements:
            if _exits(statement):
                return True
            if isinstance(statement, ast.If) and not _is_main_guard(statement.test):
                if walk(statement.body) or walk(statement.orelse):
                    return True
            if isinstance(statement, ast.If) and _is_main_guard(statement.test) and walk(statement.orelse):
                return True
            if isinstance(statement, ast.Try) and (walk(statement.body) or walk(statement.orelse)
                                                   or walk(statement.finalbody)):
                return True
        return False
    return walk(tree.body)


def imported_modules(tree):
    """``(top-level module name, line)`` for every import in ``tree``, at any depth."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split(".")[0], node.lineno
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            yield node.module.split(".")[0], node.lineno


def _parse(path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


class DetectorTests(unittest.TestCase):
    def test_exiting_shapes_are_found(self):
        for source in ("raise SystemExit\n", "import sys\nsys.exit(main())\n",
                       "import sys\nif '--phase' not in sys.argv:\n    raise SystemExit\n",
                       "if __name__ == '__main__':\n    pass\nelse:\n    raise SystemExit(0)\n",
                       "import os\ntry:\n    os._exit(0)\nexcept Exception:\n    pass\n"):
            self.assertTrue(exits_on_import(ast.parse(source)), source)

    def test_guarded_or_deferred_exits_are_not(self):
        for source in ("import sys\nif __name__ == '__main__':\n    sys.exit(main())\n",
                       "def main():\n    raise SystemExit(2)\n",
                       "class A:\n    def run(self):\n        import sys\n        sys.exit(1)\n"):
            self.assertFalse(exits_on_import(ast.parse(source)), source)

    def test_the_module_that_ended_the_windows_proof_is_found(self):
        self.assertTrue(exits_on_import(_parse(HERE / "check_external_mcp_clients.py")))

    def test_lazy_imports_are_seen(self):
        tree = ast.parse("def run():\n    from check_external_mcp_clients import app_command\n")
        self.assertIn(("check_external_mcp_clients", 2), set(imported_modules(tree)))


class FolderTests(unittest.TestCase):
    def test_no_file_imports_a_module_that_exits_on_import(self):
        trees = {path.stem: _parse(path) for path in sorted(HERE.glob("*.py"))}
        exiting = {name for name, tree in trees.items() if exits_on_import(tree)}
        self.assertIn("check_external_mcp_clients", exiting)
        found = sorted("%s.py:%d imports %s" % (name, line, module) for name, tree in trees.items()
                       for module, line in imported_modules(tree) if module in exiting and module != name)
        self.assertEqual(found, [], "these imports end the importing process (move the helper into a module that "
                                    "does not exit at import)")


if __name__ == "__main__":
    unittest.main()
