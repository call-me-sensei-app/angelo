# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Index Python sources, solve callable summaries, and report address and session-number uses.

The release gate opt-in shares sorted rows in one atomic cache slot per checkout under
tempfile.gettempdir(). Its SHA-256 key covers the reader sources, Python version and
every scanned file's bytes, name, path, role and order. The key and parser use the same
byte snapshot. Misses and unreadable entries run the solver. Instrumented scans bypass
the cache. The release runner loads the reader from a source snapshot and supplies
its digest. A reader imported normally, or whose sources have changed, bypasses it.
"""

import ast
import builtins
from collections import defaultdict
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

from address_identity_cfg import Graph
from address_identity_contracts import (
    DISPATCH, EVALUATES, IDENTITY_ATTRIBUTES, NATIVE_RESULTS, OPERATOR_ATTRIBUTES, PARAMETERS, REGISTRATION, TABLES,
    table_value,
)
from address_identity_solver import Solver
from address_identity_values import EMPTY, symbol


ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
BUILTINS = frozenset(dir(builtins))
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
BOUNDARIES = (*FUNCTIONS, ast.ClassDef)


def product_files():
    """Shared implementations, native bootstrap, and the product launch scripts."""
    return (sorted((ROOT / "scripts/modules").glob("angelo_*.py")) +
            sorted((ROOT / "scripts/modules").glob("_*angelo*.py")) +
            sorted((ROOT / "scripts/angelo").glob("*.py")))


def own_nodes(root):
    if isinstance(root, ast.Lambda):
        pending = [root.body]
    else:
        pending = list(reversed(root.body))
    while pending:
        node = pending.pop()
        # Literal values are inspected at their call sites. Operator and context markers bind no names.
        if not node._fields or isinstance(node, ast.Constant):
            continue
        yield node
        if isinstance(node, ast.Name):
            continue
        if isinstance(node, FUNCTIONS):
            pending.extend(reversed([*getattr(node, "decorator_list", ()), *node.args.defaults,
                                     *(expr for expr in node.args.kw_defaults if expr is not None)]))
        elif isinstance(node, ast.ClassDef):
            pending.extend(reversed([*node.decorator_list, *node.bases, *(kw.value for kw in node.keywords)]))
        else:
            pending.extend(reversed(list(ast.iter_child_nodes(node))))


def imports(node, module):
    if isinstance(node, ast.Import):
        for alias in node.names:
            top = alias.name.split(".")[0]
            yield alias.asname or top, canonical(alias.name if alias.asname else top)
    elif isinstance(node, ast.ImportFrom):
        base = node.module or ""
        if node.level > 1:
            base = ".".join((*module.split(".")[:-node.level], base)).strip(".")
        for alias in node.names:
            path = canonical(".".join((base, alias.name)).strip("."))
            yield alias.asname or alias.name, path


def canonical(path):
    if path.startswith("angelo_agent."):
        return path.removeprefix("angelo_agent.")
    return path


class Scope:
    def __init__(self, node, source, qualname, parent=None):
        self.node, self.source, self.qualname, self.parent = node, source, qualname, parent
        self.key = source.name + ("." + qualname if qualname else "")
        self.module = isinstance(node, ast.Module)
        self.cls = isinstance(node, ast.ClassDef)
        self.positional = []
        self.params = []
        self.vararg = self.kwarg = None
        self.locals = set()
        self.globals = set()
        self.nonlocals = set()
        self.loads = set()
        self.captures = set()
        self.stars = []
        self.imported_paths = set()
        self.import_aliases = {}
        self.attributes = set()
        self.literal_lookups = set()
        self.calls = []
        self.discarded_calls = set()
        self.children = []
        self.definitions = {}
        self.generator = False
        if isinstance(node, FUNCTIONS):
            args = node.args
            self.positional = [a.arg for a in args.posonlyargs + args.args]
            self.params = self.positional + [a.arg for a in args.kwonlyargs]
            self.vararg = args.vararg.arg if args.vararg else None
            self.kwarg = args.kwarg.arg if args.kwarg else None
            self.locals.update(self.params)
            self.locals.update(name for name in (self.vararg, self.kwarg) if name)
        self._lexical_bindings()

    @cached_property
    def method(self):
        return self.parent is not None and self.parent.cls and self.positional[:1] in (["self"], ["cls"])

    @cached_property
    def formals(self):
        return (set(self.params) | self.captures | {name for name in (self.vararg, self.kwarg) if name}
                ) - {"self", "cls"}

    @cached_property
    def control_flow(self):
        graph = Graph(self.node)
        return graph, graph.predecessors()

    def _lexical_bindings(self):
        comprehension_names, self.temporary_names = set(), set()
        bindings = defaultdict(list)
        for node in own_nodes(self.node):
            if isinstance(node, ast.comprehension):
                for part in ast.walk(node.target):
                    comprehension_names.add(id(part))
                    if isinstance(part, ast.Name):
                        self.temporary_names.add(part.id)
            if isinstance(node, ast.Name):
                self.source.segments.add(node.id)
                if isinstance(node.ctx, ast.Load):
                    self.loads.add(node.id)
                elif id(node) not in comprehension_names:
                    self.locals.add(node.id)
                    bindings[node.id].append(node)
            elif isinstance(node, BOUNDARIES):
                self.children.append(node)
                if not isinstance(node, ast.Lambda):
                    self.source.segments.add(node.name)
                    self.locals.add(node.name)
                    bindings[node.name].append(node)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for local, path in imports(node, self.source.name):
                    self.imported_paths.add(path)
                    self.source.paths.add(path.removesuffix(".*"))
                    self.source.segments.update(path.split("."))
                    if local == "*":
                        self.stars.append(path.removesuffix(".*"))
                    else:
                        self.locals.add(local)
                        bindings[local].append(node)
                        self.import_aliases[local] = path
            elif isinstance(node, ast.Global):
                self.globals.update(node.names)
            elif isinstance(node, ast.Nonlocal):
                self.nonlocals.update(node.names)
            elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
                self.locals.add(node.name)
                bindings[node.name].append(node)
            elif isinstance(node, ast.MatchMapping) and node.rest:
                self.locals.add(node.rest)
            elif isinstance(node, (ast.Yield, ast.YieldFrom)):
                self.generator = True
            elif isinstance(node, ast.Attribute):
                self.source.attribute(node.attr)
                self.attributes.add((node.attr, node.value.id if isinstance(node.value, ast.Name) else None))
            elif (self.module and isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                  and not (node.value.args or node.value.keywords)):
                self.discarded_calls.add(node.value)
            elif isinstance(node, ast.Call):
                self.calls.append(node)
                # An aliased sys.modules.get or getattr can consume a literal at the call site.
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    self.source.paths.add(node.args[0].value)
                    self.literal_lookups.add(node.args[0].value)
                if len(node.args) > 1 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                    self.source.attribute(node.args[1].value)
                    self.attributes.add((node.args[1].value, None))
        self.locals.difference_update(self.globals | self.nonlocals)
        self.import_aliases = {name: path for name, path in self.import_aliases.items()
                               if len(bindings[name]) == 1 and name in self.locals and name not in self.temporary_names}
        self.unrebound = set()
        if not self.children:
            parameters = set(self.params) | {self.vararg, self.kwarg}
            self.unrebound = (self.locals & parameters) - bindings.keys() - self.temporary_names
        self.definitions = {name: nodes[0] for name, nodes in bindings.items()
                            if name not in self.params and len(nodes) == 1 and isinstance(nodes[0], FUNCTIONS)}
        self.captures = {name for name in (self.loads - self.locals - self.globals) | self.nonlocals
                         if self.enclosing(name) is not None}

    def enclosing(self, name):
        scope = self.parent
        while scope and not scope.module:
            if not scope.cls and name in scope.locals:
                return scope
            if name in scope.globals:
                break
            scope = scope.parent
        return None


class Source:
    def __init__(self, name, path, data=None):
        self.name, self.path = name, path
        text = (path.read_text(encoding="utf-8") if data is None
                else data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n"))
        self.lines = text.splitlines()
        self.tree = ast.parse(text, str(path))
        self.segments = set()
        self.paths = set()
        self.identity_attribute = False
        self.scopes = []
        self.global_writers = defaultdict(set)
        self.root = self.collect(self.tree, "")

    def attribute(self, name):
        # A literal getattr can supply a dotted path. Star exports can reuse its final segment.
        self.segments.update(name.split("."))
        if name in IDENTITY_ATTRIBUTES:
            self.identity_attribute = True

    def collect(self, node, qualname, parent=None):
        scope = Scope(node, self, qualname, parent)
        self.scopes.append(scope)
        for name in scope.globals:
            self.global_writers[name].add(scope)
        prefix = qualname + "." if qualname else ""
        for child in scope.children:
            name = getattr(child, "name", None) or "<lambda@%d:%d>" % (child.lineno, child.col_offset + 1)
            inner = self.collect(child, prefix + name, scope)
            # A cell used only by a grandchild still has to be available to its parent at the call site.
            scope.captures.update(inner.captures - scope.locals - scope.globals)
            scope.loads.update(inner.captures & scope.locals)
        # The shared add-on shims install their implementation as this entry in sys.modules.
        if scope.module:
            imported = {local: path for stmt in self.tree.body for local, path in imports(stmt, self.name)}
            for stmt in self.tree.body:
                if (isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Name)
                        and any(isinstance(t, ast.Subscript) and ast.unparse(t.value) == "sys.modules"
                                and isinstance(t.slice, ast.Name) and t.slice.id == "__name__" for t in stmt.targets)
                        and stmt.value.id in imported):
                    scope.stars.append(imported[stmt.value.id])
        return scope


@dataclass(frozen=True, order=True, slots=True)
class Site:
    file: str
    line: int
    column: int
    occurrence: int

    def location(self):
        return "%s:%d:%d" % (self.file, self.line, self.column)


@dataclass(frozen=True, slots=True)
class Finding:
    site: Site
    scope: str
    kind: str
    detail: str
    statement: str

    def display(self):
        return "%s %s %s (%s)" % (self.site.location(), self.kind, self.detail, self.scope)


LINTS = {"mixed", "lookup", "argument"}


class Index(Solver):
    def __init__(self, sources, retention):
        self.sources = {source.name: source for source in sources}
        self.retention = retention
        self.scopes = [scope for source in sources for scope in source.scopes]
        self.order = {scope: i for i, scope in enumerate(self.scopes)}
        self.by_node = {scope.node: scope for scope in self.scopes}
        self.named = {scope.key: scope for scope in self.scopes if not scope.module}
        # A qualified name is followed only while it can reach a declared producer, module, or callable.
        paths = (set(self.named) | self.sources.keys() | NATIVE_RESULTS.keys() | PARAMETERS.keys() | TABLES.keys() |
                 DISPATCH | EVALUATES | REGISTRATION.keys() |
                 set(OPERATOR_ATTRIBUTES) | {"bpy.ops", "bpy.data", "bpy.context", "bpy.app.handlers",
                                             "bpy.app.timers", "bpy.msgbus", "bpy.utils", "bpy.types.bpy_struct",
                                             "bpy.context.view_layer.update", "bpy.data.libraries.load",
                                             "functools.partial", "sys.modules.get", "qa_operator.stand_in",
                                             "collections.deque", "collections.defaultdict", "collections.OrderedDict",
                                             "collections.Counter"})
        self.paths = set(paths)
        for path in paths:
            while "." in path:
                path = path.rsplit(".", 1)[0]
                self.paths.add(path)
        self.namespaces = {"bpy.ops", "bpy.data", "bpy.app.handlers", "bpy.context", "bpy.app.timers",
                           "bpy.msgbus", "bpy.utils", "bpy.types.bpy_struct"}

    def imported(self, path):
        path = canonical(path)
        return symbol(path) if self.is_symbol(path) else EMPTY

    @staticmethod
    def imports(node, scope):
        return imports(node, scope.source.name)

    def resolve_global(self, flow, name):
        path = flow.scope.source.name + "." + name
        module = flow.scope.source.root
        if not flow.scope.module and (name in module.locals or name in flow.scope.globals or module.stars):
            resolved = self.export(flow, path)
            if resolved is not EMPTY:
                return resolved
        if name in BUILTINS:
            return symbol("builtins." + name)
        return EMPTY

    def is_symbol(self, path):
        if path in self.paths or path in ("bpy", "_bpy", "angelo_agent"):
            return True
        owner, _, _ = path.rpartition(".")
        return owner in self.namespaces or owner.rpartition(".")[0] == "bpy.ops"

    def export(self, flow, path, seen=frozenset()):
        path = canonical(path)
        if path in TABLES:
            return table_value(flow.state, path)
        module, _, name = path.rpartition(".")
        if module in self.sources:
            written = self.writes.get(path)
            flow.global_reads.setdefault(path, written)
            if written is not None:
                value, heap = written
                flow.state.import_heap(path, heap)
                return value.stale() if flow.state.crossed else value
            for target in self.sources[module].root.stars:
                other = target + "." + name
                if other not in seen:
                    found = self.export(flow, other, seen | {path})
                    if found is not EMPTY:
                        return found
        return self.imported(path)

    def findings(self):
        for source in self.sources.values():
            rows = []
            for scope in source.scopes:
                for (kind, node, detail) in self.results.get(scope, ()):
                    if kind in LINTS or source.path in self.retention:
                        rows.append((node.lineno, node.col_offset + 1, scope.qualname or "<module>", kind, detail))
            occurrence = defaultdict(int)
            used_sites = set()
            for line, column, name, kind, detail in sorted(rows):
                statement = " ".join(source.lines[line - 1].split())
                key = (name, kind, detail, statement)
                occurrence[key] += 1
                while (line, column, occurrence[key]) in used_sites:
                    occurrence[key] += 1
                used_sites.add((line, column, occurrence[key]))
                path = str(source.path.relative_to(ROOT)) if source.path.is_relative_to(ROOT) else str(source.path)
                yield Finding(Site(path, line, column, occurrence[key]), name, kind, detail, statement)


def hash_fields(digest, *fields):
    for data in fields:
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)


def reader_hash(snapshot=None):
    digest = sha256()
    if snapshot is None:
        snapshot = {path: path.read_bytes() for path in Path(__file__).resolve().parent.glob("address_identity_*.py")}
    for path, source in sorted(snapshot.items()):
        hash_fields(digest, os.fsencode(path.name), source)
    return digest


READER_AT_IMPORT = None  # Only the release runner can attest to the source it compiled.


def cache_file(package_root):
    try:
        slot = sha256(os.fsencode(package_root.resolve())).hexdigest()
        directory = Path(tempfile.gettempdir()) / ("angelo-address-identity-" + slot)
        directory.mkdir(mode=0o700, exist_ok=True)
        info = directory.lstat()
        if stat.S_ISDIR(info.st_mode) and (os.name == "nt" or
                (info.st_uid == os.getuid() and info.st_mode & 0o077 == 0)):
            return directory / "rows"
    except OSError:
        pass
    return None


def read_rows(path, key):
    try:
        stored, checksum, payload = path.read_bytes().split(b"\n", 2)
        if stored == key and checksum == sha256(payload).hexdigest().encode("ascii"):
            return [Finding(Site(*site), scope, kind, detail, statement)
                    for site, scope, kind, detail, statement in json.loads(payload)]
    except (OSError, TypeError, ValueError):
        pass
    return None


def save_rows(path, key, rows):
    payload = json.dumps([((row.site.file, row.site.line, row.site.column, row.site.occurrence),
                           row.scope, row.kind, row.detail, row.statement) for row in rows],
                         ensure_ascii=True, separators=(",", ":")).encode("ascii")
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            pending = Path(handle.name)
            handle.write(b"\n".join((key, sha256(payload).hexdigest().encode("ascii"), payload)))
        pending.replace(path)
    except OSError:
        pass
    finally:
        if pending is not None:
            with suppress(OSError):
                pending.unlink(missing_ok=True)


@contextmanager
def cache_lock(target):
    """Serialize cold scans on a CI worker. Closing the descriptor also releases it after a crash."""
    if target is None or os.name == "nt":
        yield
        return
    import fcntl

    try:
        handle = target.with_suffix(".lock").open("ab")
    except OSError:
        yield
        return
    with handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield


def scan(package_root, extra_files=(), *, lint_files=(), counts=None, cache=False):
    """Read product findings and fixture domain lints. An optional RunCounts records actual transfers."""
    package_root = Path(package_root)
    files = {path: canonical(path.relative_to(package_root).with_suffix("").as_posix().replace("/", "."))
             for path in sorted(package_root.rglob("*.py"))}
    names = set(files.values())
    for path in map(Path, extra_files):
        name = path.stem if path.stem not in names else path.parent.name + "." + path.stem
        if name in names:
            raise ValueError("Duplicate address-reader module " + name + " at " + str(path))
        files[path] = name
        names.add(name)
    retention = set(files)
    for path in map(Path, lint_files):
        if path not in files:
            name = path.stem
            if name in names:
                name = "fixtures." + name
            files[path] = name
            names.add(name)
    target = None
    key = None
    snapshot = {}
    if cache and counts is None and READER_AT_IMPORT is not None:
        digest = reader_hash()
        if digest.digest() == READER_AT_IMPORT:
            target = cache_file(package_root)
        if target is not None:
            hash_fields(digest, sys.version.encode("utf-8"), os.fsencode(ROOT))
            for path, name in files.items():
                snapshot[path] = data = path.read_bytes()
                hash_fields(digest, os.fsencode(path), os.fsencode(name), bytes([path in retention]), data)
            key = digest.hexdigest().encode("ascii")
    with cache_lock(target):
        if target is not None:
            rows = read_rows(target, key)
            if rows is not None:
                return rows
        index = Index([Source(name, path, snapshot.pop(path, None)) for path, name in files.items()], retention)
        index.solve(counts)
        rows = sorted(index.findings(), key=lambda finding: (finding.site, finding.kind, finding.detail))
        if target is not None:
            save_rows(target, key, rows)
        return rows
