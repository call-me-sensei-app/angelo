# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check internal from-imports without loading Blender or running add-on code."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import ast
import gc
import multiprocessing
import os
import unittest
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
DEFINITIONS = {ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef}
BLOCKS = {ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.TryStar, ast.Match}
MODULE_NAMES = frozenset({"__builtins__", "__cached__", "__doc__", "__file__", "__loader__", "__name__",
                          "__package__", "__spec__"})


@dataclass(slots=True)
class Module:
    path: Path
    names: set
    imports: list
    stars: set
    dynamic: bool
    star_filter: frozenset | None  # Literal __all__ when known.
    public_star: bool  # No __all__: star imports only public names.


def bind_target(target, names):
    if isinstance(target, ast.Name):
        names.add(target.id)
    elif isinstance(target, (ast.List, ast.Tuple)):
        for item in target.elts:
            bind_target(item, names)
    elif isinstance(target, ast.Starred):
        bind_target(target.value, names)


def bind_statement(statement, kind, names):
    if kind in DEFINITIONS:
        names.add(statement.name)
    elif kind in (ast.Import, ast.ImportFrom):
        names.update(alias.asname or alias.name.split(".")[0] for alias in statement.names if alias.name != "*")
    elif kind is ast.Assign:
        for target in statement.targets:
            bind_target(target, names)
    elif (kind is ast.AnnAssign and statement.value is not None) or kind in (ast.For, ast.AsyncFor):
        bind_target(statement.target, names)
    elif kind in (ast.With, ast.AsyncWith):
        for item in statement.items:
            bind_target(item.optional_vars, names)
    elif kind is ast.Match:
        for case in statement.cases:
            for part in ast.walk(case.pattern):
                name = (part.name if isinstance(part, (ast.MatchAs, ast.MatchStar)) else
                        part.rest if isinstance(part, ast.MatchMapping) else None)
                if name is not None:
                    names.add(name)


def _namespace(call):
    return (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in {"globals", "vars"}
            and not call.args and not call.keywords)


def _literal_names(items):
    if all(isinstance(item, ast.Constant) and isinstance(item.value, str) for item in items):
        return frozenset(item.value for item in items)
    return None


def _dynamic_bindings(tree, names):
    """A namespace that escapes, or an unknown key, can supply any otherwise missing name."""
    namespaces, resolved = set(), set()
    for node in ast.walk(tree):
        if _namespace(node):
            namespaces.add(node)
        elif isinstance(node, ast.Subscript) and _namespace(node.value):
            key = _literal_names([node.slice])
            if isinstance(node.ctx, ast.Store) and key is not None:
                names.update(key)
                resolved.add(node.value)
            elif isinstance(node.ctx, ast.Load):
                resolved.add(node.value)
        elif isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id in {"exec", "eval"}:
                return True
            if isinstance(fn, ast.Attribute) and _namespace(fn.value):
                if fn.attr in {"get", "items", "keys", "values", "copy"}:
                    resolved.add(fn.value)
                elif fn.attr == "update" and len(node.args) == 1 and not node.keywords:
                    keys = _literal_names(node.args[0].keys) if isinstance(node.args[0], ast.Dict) else None
                    if keys is not None:
                        names.update(keys)
                        resolved.add(fn.value)
    return bool(namespaces - resolved)


def _mentions(source, *words):
    # Only a traversal shortcut. The proof comes from the parsed statements.
    return any((word.encode() if isinstance(source, bytes) else word) in source for word in words)


def read_module(path, source, root, package):
    """Parse once and keep the small binding summary. Nested scopes contribute imports to check."""
    names, imports, stars = set(), [], set()
    explicit_all = None
    tree = ast.parse(source, filename=str(path))
    pending = [(tree.body, True)]
    while pending:
        statements, at_module = pending.pop()
        for statement in statements:
            kind = type(statement)
            if kind is ast.ImportFrom:
                internal = statement.level or statement.module.partition(".")[0] == root
                target = import_target(statement.module, statement.level, package) if internal else statement.module
                imported = tuple(alias.name for alias in statement.names)
                if internal:
                    imports.append((statement.lineno, target, imported))
                if "*" in imported and at_module:
                    stars.add(target)
            if at_module:
                bind_statement(statement, kind, names)
                if (statements is tree.body and kind is ast.Assign and isinstance(statement.value, (ast.List, ast.Tuple))
                        and any(isinstance(target, ast.Name) and target.id == "__all__" for target in statement.targets)):
                    explicit_all = _literal_names(statement.value.elts)
            elif kind is ast.Global:
                names.update(statement.names)  # The containing function could publish these names.
            if kind in DEFINITIONS:
                pending.append((statement.body, False))
            elif kind in BLOCKS:
                for field in ("body", "orelse", "finalbody"):
                    if body := getattr(statement, field, None):
                        pending.append((body, at_module))
                if kind in (ast.Try, ast.TryStar):
                    pending.extend((handler.body, at_module) for handler in statement.handlers)
                elif kind is ast.Match:
                    pending.extend((case.body, at_module) for case in statement.cases)
    dynamic_namespace = _mentions(source, "globals", "vars", "exec", "eval") and _dynamic_bindings(tree, names)
    dynamic = dynamic_namespace or "__getattr__" in names
    if explicit_all is not None and (dynamic_namespace or sum(
            isinstance(node, ast.Name) and node.id == "__all__" for node in ast.walk(tree)) != 1):
        explicit_all = None  # A second binding or mutation makes the filter uncertain.
    public_star = "__all__" not in names and not dynamic and not stars
    return Module(path, names, imports, stars, dynamic, explicit_all, public_star)


def import_target(module, level, package):
    if level:
        # Level one stays in this package. Each additional dot steps to its parent.
        if level > len(package):
            return ""
        relative = package[:len(package) - level + 1]
        return ".".join((*relative, module)) if module else ".".join(relative)
    return module


def _read_source(task):
    root, path, source = task
    parts = (root, *path.with_suffix("").parts)
    package = parts[:-1]
    module = ".".join(package if parts[-1] == "__init__" else parts)
    return module, package, read_module(path, source, root, package)


def _read_file(path):
    return _read_source((ADDON.name, path.relative_to(ADDON), path.read_bytes()))


def _may_export(target, name, modules, packages, importable):
    pending, seen = [target], set()
    while pending:
        target = pending.pop()
        if target in seen:
            continue
        seen.add(target)
        if name in MODULE_NAMES or (target in packages and (name == "__path__" or f"{target}.{name}" in importable)):
            return True
        module = modules.get(target)
        if module is None:
            continue
        if module.dynamic or name in module.names:
            return True
        for source in module.stars:
            upstream = modules.get(source)
            if source not in importable:  # An external or unresolved star binder.
                return True
            if upstream is None:
                if not name.startswith("_"):
                    pending.append(source)
                continue
            if upstream.public_star and name.startswith("_"):
                continue
            if upstream.star_filter is None or name in upstream.star_filter:
                pending.append(source)
    return False


def missing_names(read_modules):
    modules, packages = {}, set()
    for module, package, facts in read_modules:
        packages.update(".".join(package[:length]) for length in range(1, len(package) + 1))
        modules[module] = facts

    importable = modules.keys() | packages
    missing = []
    for facts in modules.values():
        path = facts.path.as_posix()
        for line, target, imported in facts.imports:
            if target not in importable:
                missing.append(f"{path}:{line}: no module {target or '(relative import outside the package)'}")
                continue
            for name in imported:
                if name != "*" and not _may_export(target, name, modules, packages, importable):
                    missing.append(f"{path}:{line}: {target} has no module-level name {name}")
    return sorted(missing)


class AddOnImportNames(unittest.TestCase):
    def test_internal_from_imports_resolve_to_module_bindings(self):
        # Parsing dominates the check. Keep the ASTs local to CPU workers and release each
        # acyclic tree before the next parse. Spawn also works inside the threaded host runner.
        with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1),
                                 mp_context=multiprocessing.get_context("spawn"), initializer=gc.disable) as pool:
            missing = missing_names(pool.map(_read_file, ADDON.rglob("*.py"), chunksize=32))
        self.assertEqual(missing, [], "\n".join(missing))

    def missing(self, sources):
        return missing_names(_read_source(("angelo_agent", Path(path), source)) for path, source in sources.items())

    def test_relative_and_absolute_imports_find_only_module_level_names(self):
        sources = {
            "__init__.py": "from . import tools",
            "tools.py": "if True:\n    value, other = 1, 2\ndef made():\n    hidden = 0\n",
            "nested/__init__.py": "from ..tools import value",
            "nested/caller.py": (
                "async def use():\n"
                "    from angelo_agent.tools import made, hidden\n"
                "    from ..tools import other as alias, missing\n"
                "    from .missing_module import value\n"
            ),
        }
        missing = self.missing(sources)
        self.assertEqual(missing, [
            "nested/caller.py:2: angelo_agent.tools has no module-level name hidden",
            "nested/caller.py:3: angelo_agent.tools has no module-level name missing",
            "nested/caller.py:4: no module angelo_agent.nested.missing_module",
        ])

    def test_reexports_and_dynamic_binders_preserve_a_missing_export_diagnostic(self):
        sources = {
            "origin.py": "shown, also = build()\n_hidden = 1\n__all__ = ('shown', 'removed')\n",
            "shim.py": "if enabled:\n    from .origin import *\n",
            "forwarded.py": "__getattr__ = factory()\n",
            "literal.py": "globals().update({'value': 1})\n",
            "unknown.py": "for key in keys:\n    globals()[key] = 3\n",
            "external.py": "from outside_package import *\n",
            "consumer.py": (
                "from .shim import shown, removed, also\n"
                "from .forwarded import deferred\n"
                "from .literal import value, absent\n"
                "from .unknown import generated\n"
                "from .external import elsewhere\n"
                "from .origin import also\n"  # Direct imports ignore __all__.
            ),
        }
        self.assertEqual(self.missing(sources), [
            "consumer.py:1: angelo_agent.shim has no module-level name also",
            "consumer.py:1: angelo_agent.shim has no module-level name removed",
            "consumer.py:3: angelo_agent.literal has no module-level name absent",
        ])


if __name__ == "__main__":
    unittest.main()
