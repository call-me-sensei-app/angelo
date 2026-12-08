# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What an add-on module binds, and executing AST slices of it in a checked namespace.

A test that executes chosen functions or statements of ``chat_view.py`` (or any add-on module) by hand gives them a
namespace of stand-ins. Listing the module's imports or module-level state in that namespace by hand fails later:
when the module adds an import or a module global (like ``_shape_batches``), or a slice reads a new local (like
``viewport_height``), every such test raises NameError mid-run. ``relative_imports(path)`` resolves top-level
relative imports; ``free_names(statements)`` lists every free name an AST slice reads; ``exec_slice(path, statements,
namespace)`` supplies every free name that ``path`` binds at top level without Blender, overlays ``namespace``, and
fails up front with a clear ``NameError`` naming every free name still missing.
"""

import ast
import builtins
import importlib
import sys
from pathlib import Path

_BUILTINS = frozenset(dir(builtins)) | {"__name__", "__package__", "__builtins__"}
_DEFERRED = None   # While ``free_names`` runs: top-level function and method bodies, which read globals when called.


class _ClassScope(set):
    """A top-level class body's names, read in definition order; its methods' bodies still wait for the slice."""
_BLENDER_ROOTS = frozenset({"bpy", "blf", "gpu", "gpu_extras", "bmesh", "mathutils", "aud", "imbuf", "idprop"})


def relative_imports(path, package="angelo_agent"):
    """``{name: object}`` for the top-level relative imports of the module at ``path`` that import here."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    addons = str(Path(path).resolve().parents[1])   # scripts/addons_core, where the package imports from.
    if addons not in sys.path:
        sys.path.insert(0, addons)
    bound = {}
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom) or node.level != 1:
            continue
        for alias in node.names:
            try:
                if node.module is None:
                    value = importlib.import_module("%s.%s" % (package, alias.name))
                else:
                    value = getattr(importlib.import_module("%s.%s" % (package, node.module)), alias.name)
            except Exception:   # noqa: BLE001  Needs Blender's own modules to import; the test stands in for it.
                continue
            bound[alias.asname or alias.name] = value
    return bound


def _target_names(node):
    names = set()
    if isinstance(node, ast.Name):
        names.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            names |= _target_names(elt)
    elif isinstance(node, ast.Starred):
        names |= _target_names(node.value)
    return names


def _visit_target_loads(node, bound, free):
    """Visit expression bases inside an assignment target (e.g. ``state['k'] = v`` reads ``state``)."""
    if isinstance(node, ast.Name):
        return
    if isinstance(node, ast.Attribute):
        _visit_expr(node.value, bound, free)
    elif isinstance(node, ast.Subscript):
        _visit_expr(node.value, bound, free)
        _visit_expr(node.slice, bound, free)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            _visit_target_loads(elt, bound, free)
    elif isinstance(node, ast.Starred):
        _visit_target_loads(node.value, bound, free)


def _declared_locals(body):
    """``(locals, globals)`` declared in a function body."""
    bound, globals_, nonlocals_ = set(), set(), set()
    stack = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
            continue
        if isinstance(node, ast.Lambda):
            continue
        if isinstance(node, ast.Global):
            globals_.update(node.names)
        elif isinstance(node, ast.Nonlocal):
            nonlocals_.update(node.names)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name != "*":
                    bound.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                bound |= _target_names(target)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            bound |= _target_names(node.target)
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
            bound.add(node.target.id)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            bound |= _target_names(node.target)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    bound |= _target_names(item.optional_vars)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.NamedExpr):
            bound.add(node.target.id)
        elif isinstance(node, ast.Delete):
            for target in node.targets:
                bound |= _target_names(target)
        stack.extend(ast.iter_child_nodes(node))
    return bound - globals_ - nonlocals_, globals_


def _param_names(args):
    names = {a.arg for a in args.posonlyargs + args.args + args.kwonlyargs}
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)
    return names


def _visit_expr(node, bound, free):
    if node is None:
        return
    if isinstance(node, ast.Name):
        if isinstance(node.ctx, ast.Load) and node.id not in bound and node.id not in _BUILTINS:
            free.add(node.id)
        return
    if isinstance(node, ast.Lambda):
        for default in node.args.defaults:
            _visit_expr(default, bound, free)
        for default in node.args.kw_defaults:
            _visit_expr(default, bound, free)
        _visit_expr(node.body, bound | _param_names(node.args), free)
        return
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        comp_bound = set(bound)
        for index, gen in enumerate(node.generators):
            _visit_expr(gen.iter, bound if index == 0 else comp_bound, free)
            _visit_target_loads(gen.target, comp_bound, free)
            comp_bound |= _target_names(gen.target)
            for cond in gen.ifs:
                _visit_expr(cond, comp_bound, free)
        if isinstance(node, ast.DictComp):
            _visit_expr(node.key, comp_bound, free)
            _visit_expr(node.value, comp_bound, free)
        else:
            _visit_expr(node.elt, comp_bound, free)
        return
    if isinstance(node, ast.NamedExpr):
        _visit_expr(node.value, bound, free)
        bound.add(node.target.id)
        return
    for child in ast.iter_child_nodes(node):
        _visit_expr(child, bound, free)


def _visit_stmts(stmts, bound, free, *, sequential, top_bound):
    for stmt in stmts:
        _visit_stmt(stmt, bound, free, sequential=sequential, top_bound=top_bound)


def _visit_function_body(stmt, bound, free, top_bound):
    locals_here, globals_here = _declared_locals(stmt.body)
    inner_bound = ((bound - globals_here) | (top_bound & globals_here)) | _param_names(stmt.args) | locals_here
    _visit_stmts(stmt.body, inner_bound, free, sequential=False, top_bound=top_bound)


def _visit_stmt(stmt, bound, free, *, sequential, top_bound):
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
        for dec in stmt.decorator_list:
            _visit_expr(dec, bound, free)
        for default in stmt.args.defaults:
            _visit_expr(default, bound, free)
        for default in stmt.args.kw_defaults:
            _visit_expr(default, bound, free)
        for arg in stmt.args.posonlyargs + stmt.args.args + stmt.args.kwonlyargs:
            _visit_expr(arg.annotation, bound, free)
        if stmt.args.vararg:
            _visit_expr(stmt.args.vararg.annotation, bound, free)
        if stmt.args.kwarg:
            _visit_expr(stmt.args.kwarg.annotation, bound, free)
        _visit_expr(stmt.returns, bound, free)
        if sequential:
            bound.add(stmt.name)
        if _DEFERRED is not None and (bound is top_bound or isinstance(bound, _ClassScope)):
            _DEFERRED.append(stmt)   # Its body reads globals when called: after the slice bound them (ag1-0322).
            return
        _visit_function_body(stmt, bound, free, top_bound)
        return
    if isinstance(stmt, ast.ClassDef):
        for dec in stmt.decorator_list:
            _visit_expr(dec, bound, free)
        for base in stmt.bases:
            _visit_expr(base, bound, free)
        for kw in stmt.keywords:
            _visit_expr(kw.value, bound, free)
        if sequential:
            bound.add(stmt.name)
        scope = _ClassScope(bound) if _DEFERRED is not None and bound is top_bound else set(bound)
        _visit_stmts(stmt.body, scope, free, sequential=True, top_bound=top_bound)   # Runs at definition, in order.
        return
    if isinstance(stmt, ast.Assign):
        _visit_expr(stmt.value, bound, free)
        for target in stmt.targets:
            _visit_target_loads(target, bound, free)
            if sequential:
                bound |= _target_names(target)
        return
    if isinstance(stmt, ast.AugAssign):
        if isinstance(stmt.target, ast.Name):
            if stmt.target.id not in bound and stmt.target.id not in _BUILTINS:
                free.add(stmt.target.id)
        else:
            _visit_target_loads(stmt.target, bound, free)
        _visit_expr(stmt.value, bound, free)
        if sequential and isinstance(stmt.target, ast.Name):
            bound.add(stmt.target.id)
        return
    if isinstance(stmt, ast.AnnAssign):
        _visit_expr(stmt.annotation, bound, free)
        _visit_expr(stmt.value, bound, free)
        _visit_target_loads(stmt.target, bound, free)
        if sequential and stmt.value is not None:
            bound |= _target_names(stmt.target)
        return
    if isinstance(stmt, (ast.Import, ast.ImportFrom)):
        if sequential:
            for alias in stmt.names:
                if alias.name != "*":
                    bound.add(alias.asname or alias.name.split(".")[0])
        return
    if isinstance(stmt, (ast.For, ast.AsyncFor)):
        _visit_expr(stmt.iter, bound, free)
        _visit_target_loads(stmt.target, bound, free)
        body_bound = set(bound) | _target_names(stmt.target) if sequential else bound
        _visit_stmts(stmt.body, body_bound, free, sequential=sequential, top_bound=top_bound)
        _visit_stmts(stmt.orelse, set(bound) if sequential else bound, free, sequential=sequential, top_bound=top_bound)
        return
    if isinstance(stmt, (ast.With, ast.AsyncWith)):
        body_bound = set(bound) if sequential else bound
        for item in stmt.items:
            _visit_expr(item.context_expr, body_bound, free)
            if item.optional_vars is not None:
                _visit_target_loads(item.optional_vars, body_bound, free)
                if sequential:
                    body_bound |= _target_names(item.optional_vars)
        _visit_stmts(stmt.body, body_bound, free, sequential=sequential, top_bound=top_bound)
        return
    if isinstance(stmt, ast.If):
        _visit_expr(stmt.test, bound, free)
        if sequential:
            then_bound, else_bound = set(bound), set(bound)
            _visit_stmts(stmt.body, then_bound, free, sequential=True, top_bound=top_bound)
            _visit_stmts(stmt.orelse, else_bound, free, sequential=True, top_bound=top_bound)
            bound |= then_bound & else_bound
        else:
            _visit_stmts(stmt.body, bound, free, sequential=False, top_bound=top_bound)
            _visit_stmts(stmt.orelse, bound, free, sequential=False, top_bound=top_bound)
        return
    if isinstance(stmt, ast.While):
        _visit_expr(stmt.test, bound, free)
        _visit_stmts(stmt.body, set(bound) if sequential else bound, free, sequential=sequential, top_bound=top_bound)
        _visit_stmts(stmt.orelse, set(bound) if sequential else bound, free, sequential=sequential, top_bound=top_bound)
        return
    if isinstance(stmt, (ast.Try, getattr(ast, "TryStar", ast.Try))):
        _visit_stmts(stmt.body, set(bound) if sequential else bound, free, sequential=sequential, top_bound=top_bound)
        for handler in stmt.handlers:
            _visit_expr(handler.type, bound, free)
            handler_bound = set(bound) if sequential else set(bound)
            if handler.name:
                handler_bound.add(handler.name)
            _visit_stmts(handler.body, handler_bound, free, sequential=sequential, top_bound=top_bound)
        _visit_stmts(stmt.orelse, set(bound) if sequential else bound, free, sequential=sequential, top_bound=top_bound)
        _visit_stmts(stmt.finalbody, bound, free, sequential=sequential, top_bound=top_bound)
        return
    if isinstance(stmt, ast.Delete):
        for target in stmt.targets:
            if isinstance(target, ast.Name):
                if target.id not in bound and target.id not in _BUILTINS:
                    free.add(target.id)
            else:
                _visit_target_loads(target, bound, free)
        return
    for child in ast.iter_child_nodes(stmt):
        _visit_expr(child, bound, free)


def free_names(statements):
    """Sorted free names read by ``statements`` (an ``ast.Module``, a statement or a sequence of statements)."""
    if isinstance(statements, ast.Module):
        stmts = list(statements.body)
    elif isinstance(statements, ast.stmt):
        stmts = [statements]
    else:
        stmts = list(statements)
    global _DEFERRED
    top_bound, free = set(), set()
    outer, _DEFERRED = _DEFERRED, []
    try:
        _visit_stmts(stmts, top_bound, free, sequential=True, top_bound=top_bound)
        deferred, _DEFERRED = _DEFERRED, None   # Bodies see every name the slice binds at top level (a method's
        for stmt in deferred:                    # body sees module globals, not its class's names).
            _visit_function_body(stmt, top_bound, free, top_bound)
    finally:
        _DEFERRED = outer
    return sorted(free)


def module_bindings(path, package="angelo_agent", wanted=None):
    """Fresh top-level bindings of ``path`` that can be resolved without Blender: imports plus pure module globals.
    ``wanted``: only the module globals those names need (and what their initializers read in turn) are evaluated,
    so an unrelated initializer (one that reads a file) never runs for a slice that does not read it."""
    path = Path(path)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bound = relative_imports(path, package=package)
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in _BLENDER_ROOTS:
                    continue
                try:
                    mod = importlib.import_module(alias.name if alias.asname else alias.name.split(".")[0])
                except Exception:   # noqa: BLE001
                    continue
                bound[alias.asname or alias.name.split(".")[0]] = mod
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module.split(".")[0] in _BLENDER_ROOTS:
                continue
            try:
                mod = importlib.import_module(node.module)
            except Exception:   # noqa: BLE001
                continue
            for alias in node.names:
                if alias.name != "*" and hasattr(mod, alias.name):
                    bound[alias.asname or alias.name] = getattr(mod, alias.name)
    assigns = []
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        assigns.append((node, set().union(*(_target_names(t) for t in targets))))
    required = None if wanted is None else set(wanted)
    while required is not None:   # The globals the wanted ones read, until nothing new is needed.
        grown = set(required)
        for node, names in assigns:
            if names & required:
                grown.update(free_names([ast.Expr(value=node.value)]))
        if grown == required:
            break
        required = grown
    for node, names in assigns:
        if not names or any(name.startswith("__") for name in names):
            continue
        if required is not None and not names & required:
            continue
        needed = free_names([ast.Expr(value=node.value)])
        if any(name not in bound for name in needed):
            continue
        try:
            exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), str(path), "exec"), bound)
        except Exception:   # noqa: BLE001  Skip initializers that depend on Blender runtime state.
            continue
    return bound


def exec_slice(path, statements, namespace=None, *, package="angelo_agent"):
    """Execute an AST slice from ``path``, supplying every free name it reads from ``path``'s own top-level bindings
    plus ``namespace``, or raising ``NameError`` naming every free name still missing.

    Preflight (no code run) refuses a name neither ``namespace`` nor the module's top level binds. Then resolving the
    module's imports and the initializers the slice needs runs their code before the final missing-name check (an
    initializer that fails is skipped, and its names are then reported missing). Function and method bodies are read
    against every name the slice binds (they read globals when called); module and class statements in order."""
    stmts = (list(statements.body) if isinstance(statements, ast.Module)
             else [statements] if isinstance(statements, ast.stmt) else list(statements))
    needed = free_names(stmts)
    namespace = namespace or {}
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    top = set()
    for node in tree.body:   # What the module binds at top level, before anything runs (preflight).
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            top.update((alias.asname or alias.name.split(".")[0]) for alias in node.names)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                top.update(_target_names(target))
    unknown = [name for name in needed if name not in namespace and name not in _BUILTINS and name not in top]
    if unknown:
        raise NameError("slice of %s is missing free name(s): %s" % (Path(path).name, ", ".join(unknown)))
    defaults = module_bindings(path, package=package, wanted=[name for name in needed if name not in namespace])
    env = {"__package__": package}
    for name in needed:
        if name in defaults:
            env[name] = defaults[name]
    env.update(namespace)
    missing = [name for name in needed if name not in env and name not in _BUILTINS]
    if missing:
        raise NameError("slice of %s is missing free name(s): %s" % (Path(path).name, ", ".join(missing)))
    module = ast.fix_missing_locations(ast.Module(body=stmts, type_ignores=[]))
    exec(compile(module, str(path), "exec"), env)
    return env
