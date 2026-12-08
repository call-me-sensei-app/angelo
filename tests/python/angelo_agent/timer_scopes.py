# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a name read in Angelo's Python comes from, worked out from the AST: modules, scopes, closures,
the arguments a call binds, module globals (set anywhere) and alias modules. ``timer_returns`` builds on it."""

import ast
from pathlib import Path

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
MODULES = ADDON.parents[1] / "modules"
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPES = FUNCTIONS + (ast.Lambda,)


def _text(node):
    return ast.unparse(node)


class Module:
    def __init__(self, name, tree):
        self.name, self.tree = name, tree
        self.nodes, self._parent = list(ast.walk(tree)), None   # Walked once: every later pass reads this list.
        self.functions = {node.name: node for node in tree.body if isinstance(node, FUNCTIONS)}
        self.classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
        self.imports = {}   # A local name -> an add-on module file, or (module file, name) it imports.
        for node in self.nodes:
            if isinstance(node, ast.ImportFrom) and (node.level or 0) >= 1:
                for alias in node.names:
                    self.imports[alias.asname or alias.name] = (
                        alias.name + ".py" if node.module is None else (node.module + ".py", alias.name))
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("angelo_agent."):
                        self.imports[alias.asname or alias.name] = alias.name.split(".")[1] + ".py"
                    elif alias.name.startswith("angelo"):
                        self.imports[alias.asname or alias.name] = alias.name + ".py"

    @property
    def parent(self):
        """Each node's parent, built on first use (most modules never need it)."""
        if self._parent is None:
            self._parent = {child: node for node in self.nodes for child in ast.iter_child_nodes(node)}
        return self._parent


class Ctx:
    """Where an expression is read: its module, the function or lambda it is in (the module's tree at top level),
    the arguments bound to that scope's parameters (name -> (expression, its Ctx)), the enclosing Ctx and the class
    ``self`` belongs to."""

    def __init__(self, module, scope, env=None, parent=None, cls=None):
        self.module, self.scope, self.env, self.parent, self.cls = module, scope, env or {}, parent, cls


class Scopes:
    """The modules a scan reads, and what each name in them is bound to."""

    def __init__(self, paths=None):
        self.paths = sorted(paths) if paths is not None else sorted(ADDON.glob("*.py"))
        self.by_name = {}
        for path in self.paths:
            self.by_name.setdefault(path.name, path)
        self.modules, self._own, self._calls, self._writes = {}, {}, None, None


    # -- modules and scopes -----------------------------------------------------------------------------------------
    def module(self, name):
        if name not in self.modules:
            path = self.by_name.get(name) or next((p for p in (ADDON / name, MODULES / name) if p.exists()), None)
            module = Module(name, ast.parse(path.read_text(encoding="utf-8"))) if path else None
            self.modules[name] = module
            alias = self.alias_of(module) if module else None
            if alias is not None:   # ``sys.modules[__name__] = _module``: the module it stands for.
                self.modules[name] = self.module(alias)
        return self.modules[name]

    @staticmethod
    def alias_of(module):
        for node in module.tree.body:
            if isinstance(node, ast.Assign) and _text(node.targets[0]) == "sys.modules[__name__]" \
                    and isinstance(node.value, ast.Name):
                target = module.imports.get(node.value.id)
                if isinstance(target, str):
                    return target
        return None

    def own(self, scope):
        """The nodes of ``scope`` itself, not of functions, lambdas or classes inside it (cached)."""
        key = id(scope)
        if key not in self._own:
            nodes, stack = [], list(scope.body) if isinstance(scope.body, list) else [scope.body]
            while stack:
                node = stack.pop()
                nodes.append(node)
                if not isinstance(node, SCOPES + (ast.ClassDef,)):
                    stack.extend(ast.iter_child_nodes(node))
            self._own[key] = nodes
        return self._own[key]

    @staticmethod
    def enclosing(module, node):
        while node in module.parent:
            node = module.parent[node]
            if isinstance(node, SCOPES):
                return node
        return None

    @staticmethod
    def class_of(module, function):
        parent = module.parent.get(function)
        return parent if isinstance(parent, ast.ClassDef) else None

    def ctx_of(self, module, node):
        """The Ctx of ``node``'s own position: its enclosing scopes as a closure chain, nothing bound."""
        chain, current = [], node
        while (current := self.enclosing(module, current)) is not None:
            chain.append(current)
        ctx = Ctx(module, module.tree)
        for scope in reversed(chain):
            ctx = Ctx(module, scope, parent=ctx, cls=self.class_of(module, scope) or ctx.cls)
        return ctx

    @staticmethod
    def params(scope):
        args = scope.args
        return [a.arg for a in args.posonlyargs + args.args], {a.arg for a in args.kwonlyargs} | {
            a.arg for a in (args.vararg, args.kwarg) if a}

    def bind(self, scope, call, caller, defining, skip_self):
        """``scope``'s parameters bound to ``call``'s arguments (read in ``caller``), defaults read in ``defining``."""
        positional, _others = self.params(scope)
        if skip_self and positional and positional[0] in ("self", "cls"):
            positional = positional[1:]
        env = {name: (value, caller) for name, value in zip(positional, call.args) if not isinstance(value, ast.Starred)}
        # A keyword binds only a declared parameter that takes keywords: ``later(f, /, **kwargs)`` keeps ``f`` and
        # sends ``f=`` on, and ``poll=`` captured by ``**options`` binds no name of the helper (review r8, r9).
        takes_keyword = {a.arg for a in scope.args.args + scope.args.kwonlyargs}
        env.update({kw.arg: (kw.value, caller) for kw in call.keywords if kw.arg in takes_keyword})
        args = scope.args
        names = [a.arg for a in args.posonlyargs + args.args]
        defaults = list(zip(names[len(names) - len(args.defaults):], args.defaults))
        defaults += [(a.arg, d) for a, d in zip(args.kwonlyargs, args.kw_defaults) if d is not None]
        for name, value in defaults:
            env.setdefault(name, (value, defining))
        return env

    # -- names ------------------------------------------------------------------------------------------------------
    def assigned(self, scope, name, module):
        """The expressions ``scope`` (a function, or the module with every ``global`` writer) assigns to ``name``;
        None for a value the scan cannot read (a loop target, an unpacking)."""
        nodes = list(self.own(scope)) if scope is not module.tree else list(module.tree.body) + [
            node for function in module.nodes if isinstance(function, FUNCTIONS) and any(
                isinstance(n, ast.Global) and name in n.names for n in self.own(function))
            for node in self.own(function)]
        values = []
        for node in nodes:
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name) and target.id == name:
                        values.append(node.value)
                    elif isinstance(target, (ast.Tuple, ast.List)) and name in {
                            e.id for e in target.elts if isinstance(e, ast.Name)}:
                        values.append(None)
            elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
                values.append(ast.Constant(0.0))
            elif isinstance(node, ast.NamedExpr) and node.target.id == name:
                values.append(node.value)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.With, ast.AsyncWith)):
                targets = [node.target] if isinstance(node, (ast.For, ast.AsyncFor)) else [
                    i.optional_vars for i in node.items if i.optional_vars]
                if any(isinstance(n, ast.Name) and n.id == name for t in targets for n in ast.walk(t)):
                    values.append(None)
        return values

    def lookup(self, ctx, name):
        """``[(expression, function node, or None for unknown; its Ctx)]`` for ``name`` read in ``ctx``."""
        while ctx is not None:
            if name in ctx.env:
                return [ctx.env[name]]
            if ctx.scope is not ctx.module.tree:
                for node in self.own(ctx.scope):
                    if isinstance(node, FUNCTIONS) and node.name == name:
                        return [(node, ctx)]
                values = self.assigned(ctx.scope, name, ctx.module)
                if values:
                    return [(value, ctx) for value in values]
                positional, others = self.params(ctx.scope)
                if name in positional or name in others:
                    return [(None, ctx)]   # A parameter no call bound here: whatever a caller passes.
                ctx = ctx.parent
                continue
            module = ctx.module
            if name in module.functions:
                return [(module.functions[name], Ctx(module, module.tree))]
            values = self.assigned(module.tree, name, module) + self.module_writes(module, name)
            if values:
                return [(value, self.ctx_of(module, value) if value is not None else ctx) for value in values]
            target = module.imports.get(name)
            if isinstance(target, tuple):
                other = self.module(target[0])
                if other is not None and target[1] in other.functions:
                    return [(other.functions[target[1]], Ctx(other, other.tree))]
            return []
        return []

    def module_writes(self, module, name):
        """Values other modules assign to ``module.name`` (``ui._layout_timer = ...``), from an index built once."""
        if self._writes is None:
            self._writes = {}
            for other in self.all_modules():
                for node in other.nodes:
                    if isinstance(node, ast.Assign):
                        for target in node.targets:
                            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) \
                                    and isinstance(other.imports.get(target.value.id), str):
                                key = (other.imports[target.value.id], target.attr)
                                self._writes.setdefault(key, []).append(node.value)
        return list(self._writes.get((module.name, name), ()))

    def all_modules(self):
        return [m for m in (self.module(path.name) for path in self.paths) if m is not None]
