# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scripts the add-on runs outside its package import without one.

A file the add-on names by ``Path(__file__).with_name("<name>.py")`` runs as a plain script (``--python`` in a
background Angelo, a worker or hook interpreter, ``spec_from_file_location``): it has no parent package, so a
``from . import x`` at its top level raises ImportError before it does anything. Its plain sibling imports
(``sys.path`` beside it) run the same way. Found 2026-11-16 (p10c-3-library, guard piece 10): the write check added
``from . import owned_paths`` to fab_convert_child, so every Fab conversion child failed at import. A relative import
there must sit in ``try: ... except ImportError:`` with a plain fallback, as shared_replace does.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
NAMED = re.compile(r"""with_name\(\s*['"]([A-Za-z0-9_]+)\.py['"]\s*\)""")


def _guarded(tree):
    """Nodes inside a ``try`` whose handlers catch ImportError (or everything)."""
    inside = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        names = set()
        for handler in node.handlers:
            kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
            names.update(getattr(kind, "id", None) for kind in kinds)
        if names & {None, "ImportError", "ModuleNotFoundError", "Exception", "BaseException"}:
            for statement in node.body:
                inside.update(id(child) for child in ast.walk(statement))
    return inside


def _top_level(tree):
    """Statements that run when the file runs: module level, and the bodies of top-level if/try/with."""
    pending, found = list(tree.body), []
    while pending:
        node = pending.pop()
        found.append(node)
        if isinstance(node, (ast.If, ast.Try, ast.With)):
            for field in ("body", "orelse", "finalbody", "handlers"):
                for child in getattr(node, field, []) or []:
                    pending.extend(child.body if isinstance(child, ast.ExceptHandler) else [child])
    return found


def scripts():
    """{name: why} of every file run without a package: those an add-on file names by a literal
    ``with_name("<name>.py")``, then their plain siblings. A script reached another way (``worker_launch`` builds
    ``angelo_headless.py``'s path itself) is outside this inventory."""
    found = {}
    for path in sorted(ADDON.glob("*.py")):
        for name in NAMED.findall(path.read_text(encoding="utf-8")):
            if (ADDON / (name + ".py")).is_file():
                found.setdefault(name, "named by %s" % path.stem)
    pending = list(found)
    while pending:
        name = pending.pop()
        tree = ast.parse((ADDON / (name + ".py")).read_text(encoding="utf-8"))
        for node in _top_level(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    sibling = alias.name.split(".")[0]
                    if sibling not in found and (ADDON / (sibling + ".py")).is_file():
                        found[sibling] = "imported plainly by %s" % name
                        pending.append(sibling)
    return found


def unguarded_relative_imports(name):
    tree = ast.parse((ADDON / (name + ".py")).read_text(encoding="utf-8"))
    guarded = _guarded(tree)
    return ["%s.py:%d" % (name, node.lineno) for node in _top_level(tree)
            if isinstance(node, ast.ImportFrom) and node.level and id(node) not in guarded]


def work_run_on_import(name, folder=None):
    """Calls of the script's own top-level functions that run when the file is imported: in any module-level
    statement outside ``if __name__ == "__main__":`` (a bare ``main()``, ``sys.exit(main())``, ``x = main()``), in a
    class body, and in what a ``def`` or ``lambda`` evaluates at definition (decorators, default values), but not in
    function or lambda bodies, which run only when called. A script launched with ``--python`` runs as ``__main__``;
    an import (upstream's script_load_modules ctest imports every add-on file, a tool, a test) must run nothing
    (render_child and video_encode_child ran main() and raised "'--' is not in list", 2026-12-01)."""
    tree = ast.parse(((folder or ADDON) / (name + ".py")).read_text(encoding="utf-8"))
    own = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    found = []

    def expression(node):
        if isinstance(node, ast.Lambda):   # Its defaults run now; its body only when called.
            for default in node.args.defaults + [d for d in node.args.kw_defaults if d is not None]:
                expression(default)
            return
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in own:
            found.append("%s.py:%d" % (name, node.lineno))
        for child in ast.iter_child_nodes(node):
            expression(child)

    def decorators(nodes):
        for node in nodes:   # `@main` calls main at definition, without a Call node of its own.
            if isinstance(node, ast.Name) and node.id in own:
                found.append("%s.py:%d" % (name, node.lineno))
            expression(node)

    def statements(body, top):
        for statement in body:
            if top and _is_main_guard(statement):
                continue
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = statement.args
                decorators(statement.decorator_list)
                for node in args.defaults + [d for d in args.kw_defaults if d]:
                    expression(node)
            elif isinstance(statement, ast.ClassDef):
                decorators(statement.decorator_list)
                for node in statement.bases + [k.value for k in statement.keywords]:
                    expression(node)
                statements(statement.body, False)
            else:
                for field, value in ast.iter_fields(statement):
                    if isinstance(value, list) and value and isinstance(value[0], ast.stmt):
                        statements(value, False)
                    elif isinstance(value, list):
                        for item in value:
                            if isinstance(item, ast.ExceptHandler):
                                statements(item.body, False)
                            elif isinstance(item, ast.AST):
                                expression(item)
                    elif isinstance(value, ast.AST):
                        expression(value)

    statements(tree.body, True)
    return sorted(set(found))


def _is_main_guard(statement):
    """Exactly ``if __name__ == "__main__":`` (either operand order), with no else branch."""
    if not isinstance(statement, ast.If) or statement.orelse:
        return False
    test = statement.test
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq)):
        return False
    sides = [test.left, test.comparators[0]]
    return (any(isinstance(side, ast.Name) and side.id == "__name__" for side in sides)
            and any(isinstance(side, ast.Constant) and side.value == "__main__" for side in sides))


class ChildScriptImportTests(unittest.TestCase):
    def test_the_scripts_are_found(self):
        found = scripts()
        for name in ("fab_convert_child", "studio_assets_convert", "render_child", "video_encode_child",
                     "fab_convert_clean",
                     "shared_replace", "owned_paths"):
            self.assertIn(name, found)

    def test_no_script_run_without_a_package_imports_relative_to_one(self):
        bad = sorted((line, why) for name, why in scripts().items() for line in unguarded_relative_imports(name))
        self.assertEqual(bad, [], "these run as plain scripts (no parent package): import the sibling plainly, or "
                                  "wrap the relative import in try/except ImportError with a plain fallback")

    def test_no_launched_script_runs_its_work_when_imported(self):
        bad = sorted(line for name, why in scripts().items() if why.startswith("named by")
                     for line in work_run_on_import(name))
        self.assertEqual(bad, [], "these are launched as scripts: call their entry point only under "
                                  "`if __name__ == \"__main__\":` so an import runs nothing")

    def test_planted_work_on_import_is_found(self):
        import tempfile
        cases = {
            "bare": ("def main():\n    pass\nmain()\n", ["bare.py:3"]),
            "exit": ("import sys\ndef main(argv):\n    return 0\nsys.exit(main(sys.argv))\n", ["exit.py:4"]),
            "assigned": ("def main():\n    return 1\nresult = main()\n", ["assigned.py:3"]),
            "inverted": ("def main():\n    pass\nif __name__ != '__main__':\n    main()\n", ["inverted.py:4"]),
            "guarded": ("import sys\nsys.path.insert(0, '')\ndef main():\n    pass\n"
                        "if __name__ == '__main__':\n    sys.exit(main())\n", []),
            "reversed": ("def main():\n    pass\nif '__main__' == __name__:\n    main()\n", []),
            "default": ("def main():\n    return 1\ndef configure(value=main()):\n    pass\n", ["default.py:3"]),
            "class_body": ("def main():\n    return 1\nclass Holder:\n    value = main()\n", ["class_body.py:4"]),
            "decorated": ("def main(f):\n    return f\n@main\ndef task():\n    pass\n", ["decorated.py:3"]),
            "deferred": ("def main():\n    pass\ncallback = lambda: main()\ndef later():\n    main()\n", []),
            "nested_if": ("import sys\ndef main():\n    pass\nif sys.argv:\n    main()\n", ["nested_if.py:5"]),
        }
        with tempfile.TemporaryDirectory() as folder:
            for name, (source, expected) in cases.items():
                (Path(folder) / (name + ".py")).write_text(source, encoding="utf-8")
                self.assertEqual(work_run_on_import(name, Path(folder)), expected, name)

    def test_a_planted_relative_import_is_found(self):
        tree = ast.parse("import os\nfrom . import owned_paths\ntry:\n    from . import x\nexcept ImportError:\n"
                         "    import x\n")
        guarded = _guarded(tree)
        found = [node.lineno for node in _top_level(tree)
                 if isinstance(node, ast.ImportFrom) and node.level and id(node) not in guarded]
        self.assertEqual(found, [2])


if __name__ == "__main__":
    unittest.main()
