# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What each ``bpy.app.timers`` callback of Angelo's can return, worked out from the AST.

Blender reads a timer callback's return as the seconds until it runs again. None ends the timer and a number re-runs
it after that many seconds. A bool is a number: ``False`` re-runs it at once, on every event-loop pass, and ``True``
once a second, for ever. Any other value (a tuple, a string) makes Blender report a type error and drop the timer.
``lambda: f() and None`` returns ``f()``'s own result whenever it is falsy, so an ``f`` returning False busy-looped
(chrome_guard, settings_import_ui, headless_window_app; orchestrator 2026-12-04).

``Scan`` reads every registration, ``timers.register(f)`` or ``register(function=f)`` (or a name bound to
``register``), and every call of a forwarding helper: a function or lambda whose parameter reaches a registration
(``card_host.Host.after``, ``settings_import_ui._later``), found from the code, never from a list. A callback is
followed to what it returns through lambdas, functions, methods, ``self.x`` and module globals (set anywhere, by
``global`` or ``module.x = ...``), local names, closures, conditional expressions, ``functools.partial``, alias
modules (``live_windows``) and calls of add-on factories (``timer_once.once``, ``edit_tool_hold.guarded``,
``live_windows.deferred``), whose code is read with the arguments the call binds, an ``if param is None`` branch
decided by them. Each returned expression gives the kinds of value it can be: None, a number, a bool, another value,
or an unknown value (a call the scan cannot read). ``and``/``or`` give the falsy or truthy part of their operands, so
``(0.25 if ready() else None) or 0.5`` is a number. ``offenders`` lists every callback that can return a bool or
another value; ``Scan.unresolved`` every registration whose callback it cannot find (test_native_timer_returns
requires each to be reviewed).

A best-effort aid: Blender's timer code (``bpy_app_timers.cc``, ``handle_returned_value``) is what ends a bool or a
negative delay returned by an Angelo callback in the app, whatever form returned it. Stated limits of this static read (2.3.0 review r2), not pursued further: a register reached through a
variable bound to the ``timers`` module (``clock = bpy.app.timers; clock.register(...)``) or through ``**kwargs``;
modules indexed by file name (two ``__init__.py`` files are one); a value written into another module's global read
in that module's scope rather than the writer's; forwarding helpers found only in the registration's own lexical
scopes (a helper imported by name from another module, ``from .defer import later; later(...)``, is not
followed, and its registrations are not listed as unresolved either), and methods matched by name on any receiver; the zero-argument call Blender makes (a parameter default is
not bound) and decorated callbacks read as their undecorated body; numeric zero and negative delays counted as
numbers; short-circuit operands not narrowed by truthiness, a factory's ``is None`` branch decided for an
opaque argument, and a ``functools.partial`` followed to its target without binding its arguments
(``partial(tick, False)`` is read as ``tick`` with none of its parameters bound, its defaults included; review
r6).
"""

import ast

from timer_scopes import ADDON, FUNCTIONS, MODULES, SCOPES, Ctx, Module, Scopes, _text  # noqa: F401  Re-exported.


NONE, NUMBER, BOOL, OTHER, UNKNOWN = "None", "a number", "a bool", "another value", "an unknown value"
BAD = (BOOL, OTHER)
BUILTINS = {"bool": BOOL, "isinstance": BOOL, "issubclass": BOOL, "hasattr": BOOL, "callable": BOOL, "any": BOOL,
            "all": BOOL, "int": NUMBER, "float": NUMBER, "len": NUMBER, "round": NUMBER, "abs": NUMBER, "sum": NUMBER,
            "min": NUMBER, "max": NUMBER, "str": OTHER, "repr": OTHER, "format": OTHER, "tuple": OTHER,
            "list": OTHER, "dict": OTHER, "set": OTHER}
DEPTH = 24


class Scan(Scopes):
    def __init__(self, paths=None):
        super().__init__(paths)
        self.found, self.unresolved, self.registrations, self.forwarded = [], [], 0, set()

    # -- callables --------------------------------------------------------------------------------------------------
    def callables(self, expr, ctx, depth=0):
        """``[(function or lambda, Ctx for its body, called as a method)]`` that ``expr`` evaluates to; None in the
        list: one the scan cannot find."""
        if depth > DEPTH or expr is None:
            return [None]
        if isinstance(expr, ast.Lambda):
            return [(expr, Ctx(ctx.module, expr, parent=ctx, cls=ctx.cls), False)]
        if isinstance(expr, FUNCTIONS):
            return [(expr, Ctx(ctx.module, expr, parent=ctx, cls=self.class_of(ctx.module, expr) or ctx.cls), False)]
        if isinstance(expr, ast.IfExp):
            return self.callables(expr.body, ctx, depth + 1) + self.callables(expr.orelse, ctx, depth + 1)
        if isinstance(expr, ast.Name):
            found = []
            for value, where in self.lookup(ctx, expr.id):
                if value is None:
                    self.forwarded.add((id(where.scope), expr.id))
                    found.append(None)
                else:
                    found += self.callables(value, where, depth + 1)
            return found or [None]
        if isinstance(expr, ast.Attribute):
            return self.attribute_callables(expr, ctx, depth)
        if isinstance(expr, ast.Call):
            return self.factory_callables(expr, ctx, depth)
        return [None]

    def class_assignments(self, cls, attribute):
        return [node for method in cls.body if isinstance(method, FUNCTIONS) for node in self.own(method)
                if isinstance(node, ast.Assign) and any(_text(t) == attribute for t in node.targets)]

    def _class_for_ref(self, expr, ctx):
        """``(ast.ClassDef, Module)`` named by ``expr`` (``_Wheel`` or ``mod._Wheel``), else None."""
        if isinstance(expr, ast.Name):
            if expr.id in ctx.module.classes:
                return ctx.module.classes[expr.id], ctx.module
            target = ctx.module.imports.get(expr.id)
            if isinstance(target, tuple):
                other = self.module(target[0])
                if other is not None and target[1] in other.classes:
                    return other.classes[target[1]], other
        elif isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
            target = ctx.module.imports.get(expr.value.id)
            other = self.module(target) if isinstance(target, str) else None
            if other is not None and expr.attr in other.classes:
                return other.classes[expr.attr], other
        return None

    def _instance_classes(self, expr, ctx, depth):
        """``[(ast.ClassDef, Module)]`` for an instance receiver like ``session = _Wheel(...)`` or ``self.x = ...``."""
        if depth > DEPTH:
            return []
        values = []
        if isinstance(expr, ast.Name):
            values = self.lookup(ctx, expr.id)
        elif isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name) and expr.value.id in ("self", "cls") \
                and ctx.cls is not None:
            values = [(node.value, self.ctx_of(ctx.module, node))
                      for node in self.class_assignments(ctx.cls, _text(expr))]
        found = []
        for value, where in values:
            if isinstance(value, ast.Call):
                resolved = self._class_for_ref(value.func, where)
                if resolved is not None:
                    found.append(resolved)
        return found

    def _class_member(self, cls, module, attr, depth, receiver="self"):
        """Resolve method ``attr`` and every ``self.<attr> = ...`` alias assignment on ``cls``. An instance assignment
        shadows a method of the same name once it runs, and the scan cannot tell whether it ran first, so both are
        candidates and each is checked (review ag1-0322: certifying the method alone passed a ``True``-returning
        alias)."""
        found = [(node, Ctx(module, node, parent=Ctx(module, module.tree), cls=cls), True)
                 for node in cls.body if isinstance(node, FUNCTIONS) and node.name == attr]
        for prefix in dict.fromkeys((receiver, "self", "cls")):
            for node in self.class_assignments(cls, "%s.%s" % (prefix, attr)):
                found += self.callables(node.value, self.ctx_of(module, node), depth + 1)
        return found or [None]

    def attribute_callables(self, expr, ctx, depth):
        base = expr.value
        if isinstance(base, ast.Name) and base.id in ("self", "cls") and ctx.cls is not None:
            return self._class_member(ctx.cls, ctx.module, expr.attr, depth, base.id)
        if isinstance(base, ast.Name):
            target = ctx.module.imports.get(base.id)
            other = self.module(target) if isinstance(target, str) else None
            if other is not None:
                if expr.attr in other.functions:
                    function = other.functions[expr.attr]
                    return [(function, Ctx(other, function, parent=Ctx(other, other.tree)), False)]
                return self.callables(ast.Name(id=expr.attr, ctx=ast.Load()), Ctx(other, other.tree), depth + 1)
        classes = self._instance_classes(base, ctx, depth + 1)
        if classes:
            found = []
            for cls, cls_module in classes:
                found += self._class_member(cls, cls_module, expr.attr, depth + 1)
            return found or [None]
        return [None]   # A receiver the scan cannot read (a parameter, an object): never guessed from the name.

    def factory_callables(self, call, ctx, depth):
        """What a call returns, as callables: ``functools.partial(f, ...)``, or an add-on factory's returned value read
        with the call's arguments bound (``timer_once.once(f)``, ``edit_tool_hold.guarded(f, retry=0.1)``)."""
        if _text(call.func) in ("functools.partial", "partial") and call.args:
            return self.callables(call.args[0], ctx, depth + 1)
        found = []
        for factory in self.callables(call.func, ctx, depth + 1):
            if factory is None:
                found.append(None)
                continue
            scope, defining, is_method = factory
            env = self.bind(scope, call, ctx, defining.parent or defining, is_method)
            body = Ctx(defining.module, scope, env, defining.parent, defining.cls)
            if isinstance(scope, ast.Lambda):
                found += self.callables(scope.body, body, depth + 1)
                continue
            for node in self.returns_of(scope, body, depth + 1):
                if node.value is not None:
                    found += self.callables(node.value, body, depth + 1)
        return found or [None]

    # -- values -----------------------------------------------------------------------------------------------------
    def decided(self, test, ctx, depth=0):
        """True or False when ``test`` (``x is None``, ``x is not None``, ``x``, ``not`` of one) is decided by an
        argument bound in ``ctx`` that is surely None or surely not; else None (both branches are read). ``depth``
        is the caller's: reading the argument spends the same budget, so a default that calls the function it
        decides for (``def tick(x=tick())``) ends at the bound instead of recursing."""
        if depth > DEPTH:
            return None
        negate = isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not)
        test = test.operand if negate else test
        is_none = None
        if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Is, ast.IsNot)) \
                and isinstance(test.comparators[0], ast.Constant) and test.comparators[0].value is None:
            is_none, test = isinstance(test.ops[0], ast.Is), test.left
        if not isinstance(test, ast.Name) or test.id not in ctx.env:
            return None
        value, where = ctx.env[test.id]
        callables = isinstance(value, SCOPES) or any(
            target is not None for target in self.callables(value, where, depth + 1)) if not isinstance(
            value, ast.Constant) else False
        kinds = {OTHER} if callables else set(self.kinds(value, where, depth + 1))
        if kinds == {NONE}:
            result = is_none if is_none is not None else False
        elif NONE not in kinds and (is_none is not None or callables):
            result = (not is_none) if is_none is not None else True
        else:
            return None
        return (not result) if negate else result

    def returns_of(self, function, ctx, depth=0):
        """``function``'s own return statements, leaving out an ``if`` branch its bound arguments rule out."""
        found, stack = [], list(function.body)
        while stack:
            node = stack.pop()
            if isinstance(node, ast.If):
                verdict = self.decided(node.test, ctx, depth + 1)
                stack.extend(node.body if verdict is not False else [])
                stack.extend(node.orelse if verdict is not True else [])
                continue
            if isinstance(node, ast.Return):
                found.append(node)
            if not isinstance(node, SCOPES + (ast.ClassDef,)):
                stack.extend(ast.iter_child_nodes(node))
        return found

    def returns(self, target, depth=0):
        """``{kind: why}`` a callable can return."""
        if target is None:
            return {UNKNOWN: "a callable the scan cannot read"}
        scope, ctx, _is_method = target
        if depth > DEPTH:
            return {UNKNOWN: "too deep"}
        if isinstance(scope, ast.Lambda):
            return self.kinds(scope.body, ctx, depth + 1)
        out = {}
        for node in self.returns_of(scope, ctx, depth + 1):
            for kind, why in (self.kinds(node.value, ctx, depth + 1) if node.value is not None else
                              {NONE: "returns nothing"}).items():
                out.setdefault(kind, "line %d: %s" % (node.lineno, why))
        if not scope.body or not isinstance(scope.body[-1], (ast.Return, ast.Raise)):
            out.setdefault(NONE, "ends without a return")
        return out

    def kinds(self, expr, ctx, depth=0):
        """``{kind: why}`` the value ``expr`` can be, read in ``ctx``."""
        if depth > DEPTH:
            return {UNKNOWN: "too deep"}
        if isinstance(expr, ast.Constant):
            value = expr.value
            kind = NONE if value is None else BOOL if isinstance(value, bool) else \
                NUMBER if isinstance(value, (int, float)) else OTHER
            return {kind: "returns %r" % (value,)}
        if isinstance(expr, (ast.Tuple, ast.List, ast.Dict, ast.Set, ast.JoinedStr, ast.Lambda, ast.ListComp,
                             ast.DictComp, ast.SetComp, ast.GeneratorExp)):
            return {OTHER: "returns %s" % _text(expr)[:60]}
        if isinstance(expr, ast.Compare):
            return {BOOL: "a comparison is a bool: '%s'" % _text(expr)[:60]}
        if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
            return {BOOL: "'not' gives a bool: '%s'" % _text(expr)[:60]}
        if isinstance(expr, (ast.UnaryOp, ast.BinOp)):
            return {NUMBER: _text(expr)[:60]}
        if isinstance(expr, ast.IfExp):
            return {**self.kinds(expr.orelse, ctx, depth + 1), **self.kinds(expr.body, ctx, depth + 1)}
        if isinstance(expr, ast.NamedExpr):
            return self.kinds(expr.value, ctx, depth + 1)
        if isinstance(expr, ast.BoolOp):
            return self.bool_op(expr, ctx, depth)
        if isinstance(expr, ast.Name):
            out = {}
            for value, where in self.lookup(ctx, expr.id):
                if value is None:
                    self.forwarded.add((id(where.scope), expr.id))
                    out.setdefault(UNKNOWN, "%s (a parameter)" % expr.id)
                elif isinstance(value, FUNCTIONS):
                    out.setdefault(OTHER, "returns the function %s" % expr.id)
                else:
                    for kind, why in self.kinds(value, where, depth + 1).items():
                        out.setdefault(kind, "%s = %s" % (expr.id, why))
            return out or {UNKNOWN: expr.id}
        if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name) and expr.value.id == "self" \
                and ctx.cls is not None:
            out = {}
            for node in self.class_assignments(ctx.cls, _text(expr)):
                for kind, why in self.kinds(node.value, self.ctx_of(ctx.module, node), depth + 1).items():
                    out.setdefault(kind, "%s = %s" % (_text(expr), why))
            return out or {UNKNOWN: _text(expr)}
        if isinstance(expr, ast.Call):
            return self.call_kinds(expr, ctx, depth)
        return {UNKNOWN: _text(expr)[:60]}

    def bool_op(self, expr, ctx, depth):
        """``a or b``: a truthy operand, or the last one; ``a and b``: a falsy one, or the last one. None is never
        truthy; every other kind can be either. A value the scan cannot read is allowed where it is returned whole
        (like ``lambda: other()``), but ``other() and None`` returns only its falsy values, and a falsy value that
        isn't None is False, 0 or an empty value: each re-runs or drops the timer (the busy-loop this check is for)."""
        out = {}
        for index, operand in enumerate(expr.values):
            last = index == len(expr.values) - 1
            for kind, why in self.kinds(operand, ctx, depth + 1).items():
                if not last and isinstance(expr.op, ast.And) and kind == UNKNOWN:
                    out.setdefault(BOOL, "'and' in '%s' gives %s's falsy value, which can be False or 0: %s" % (
                        _text(expr)[:60], _text(operand)[:40], why))
                elif last or isinstance(expr.op, ast.And) or kind != NONE:
                    out.setdefault(kind, "'%s' in '%s' can give %s: %s" % (
                        "and" if isinstance(expr.op, ast.And) else "or", _text(expr)[:60], kind, why))
        return out

    def call_kinds(self, call, ctx, depth):
        if isinstance(call.func, ast.Name) and call.func.id in BUILTINS and not self.lookup(ctx, call.func.id):
            kind = BUILTINS[call.func.id]
            return {kind: "%s() gives %s" % (call.func.id, kind)}
        out = {}
        for target in self.callables(call.func, ctx, depth + 1):
            if target is None:
                out.setdefault(UNKNOWN, _text(call.func)[:40])
                continue
            scope, defining, is_method = target
            env = self.bind(scope, call, ctx, defining.parent or defining, is_method)
            bound = (scope, Ctx(defining.module, scope, {**defining.env, **env}, defining.parent, defining.cls),
                     is_method)
            for kind, why in self.returns(bound, depth + 1).items():
                out.setdefault(kind, "through %s: %s" % (_text(call.func)[:40], why))
        return out

    # -- registrations ----------------------------------------------------------------------------------------------
    @staticmethod
    def registration(call, aliases):
        """The callback a ``timers.register`` call gives, positional or ``function=``; else None."""
        named = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", None)
        if named != "register" and not aliases or named is None:   # Cheap first: most calls are not registrations.
            return None
        func = _text(call.func)
        if not (func.endswith("timers.register") or func in aliases):
            return None
        return call.args[0] if call.args else next((kw.value for kw in call.keywords if kw.arg == "function"), None)

    def check(self, module, callback, ctx, where):
        """Every callable ``callback`` (read in ``ctx``) can be, and what each can return."""
        targets = self.callables(callback, ctx)
        if all(target is None for target in targets):
            return False
        for target in targets:
            if target is not None:
                for kind, why in self.returns(target).items():
                    if kind in BAD:
                        self.found.append((module.name, where, _text(callback)[:80],
                                           "can return %s: %s" % (kind, why)))
        return True

    def calls(self):
        """Every call in the scanned modules, by the name it calls (``f`` and ``x.f`` alike): built once."""
        if self._calls is None:
            self._calls = {}
            for module in self.all_modules():
                for call in module.nodes:
                    if isinstance(call, ast.Call) and isinstance(call.func, (ast.Name, ast.Attribute)):
                        name = call.func.id if isinstance(call.func, ast.Name) else call.func.attr
                        self._calls.setdefault(name, []).append((module, call))
        return self._calls

    def calls_of(self, module, helper):
        """``(module, call, caller Ctx)`` for each call of ``helper``: by its name in its module, ``module.helper``
        elsewhere, a method by its name on any receiver (``self.host.after``), a lambda by the name bound to it."""
        if isinstance(helper, ast.Lambda):
            parent = module.parent.get(helper)
            if not (isinstance(parent, ast.Assign) and isinstance(parent.targets[0], ast.Name)):
                return
            name, home = parent.targets[0].id, self.enclosing(module, helper)
            for other, call in self.calls().get(name, []):
                if other is module and isinstance(call.func, ast.Name) and self.enclosing(module, call) is home:
                    yield other, call, self.ctx_of(other, call)
            return
        is_method = self.class_of(module, helper) is not None
        stem = module.name[:-3]
        for other, call in self.calls().get(helper.name, []):
            func = call.func
            hit = is_method and isinstance(func, ast.Attribute) or not is_method and (
                isinstance(func, ast.Name) and other is module
                or isinstance(func, ast.Attribute) and _text(func.value) in (stem, "self"))
            if hit and self.enclosing(other, call) is not helper:
                yield other, call, self.ctx_of(other, call)

    def run(self):
        pending, done = [], set()
        for module in self.all_modules():
            aliases = {_text(t) for n in module.nodes if isinstance(n, ast.Assign) and isinstance(
                n.value, ast.Attribute) and n.value.attr == "register" and _text(n.value).endswith("timers.register")
                for t in n.targets}
            for node in module.nodes:
                if isinstance(node, ast.Call) and (callback := self.registration(node, aliases)) is not None:
                    pending.append((module, node, callback, self.ctx_of(module, node), "%s:%d" % (
                        module.name, node.lineno)))
        self.registrations = len(pending)
        # Each registration from where it is written. A callback that is a parameter of a scope around it makes that
        # scope a forwarding helper, read again from each of its callers with their arguments bound.
        while pending:
            module, node, callback, ctx, where = pending.pop()
            self.forwarded = set()
            resolved = self.check(module, callback, ctx, where)
            helpers = [scope for scope in self.scopes(ctx) if any(id(scope) == key for key, _ in self.forwarded)]
            callers = 0
            for helper in helpers:
                for caller_module, call, caller_ctx in self.calls_of(module, helper):
                    key = (id(call), id(node))
                    if key in done:
                        continue
                    done.add(key)
                    callers += 1
                    env = self.bind(helper, call, caller_ctx, Ctx(module, module.tree),
                                    isinstance(call.func, ast.Attribute))
                    pending.append((module, node, callback, self.rebind(ctx, helper, env), "%s:%d via %s" % (
                        caller_module.name, call.lineno, getattr(helper, "name", "a lambda"))))
            if not resolved and not callers and not helpers:
                self.unresolved.append((module.name, where, _text(callback)[:80]))
        return self

    @staticmethod
    def scopes(ctx):
        while ctx is not None:
            if ctx.scope is not ctx.module.tree:
                yield ctx.scope
            ctx = ctx.parent

    @staticmethod
    def rebind(ctx, helper, env):
        """``ctx`` with ``helper``'s parameters bound (``helper`` is ``ctx``'s scope or one around it)."""
        if ctx is None:
            return None
        if ctx.scope is helper:
            return Ctx(ctx.module, ctx.scope, {**ctx.env, **env}, ctx.parent, ctx.cls)
        return Ctx(ctx.module, ctx.scope, ctx.env, Scan.rebind(ctx.parent, helper, env), ctx.cls)


def scan(paths=None):
    return Scan(paths).run()


def offenders(paths=None):
    """``[(module, where, callback, why)]`` for every timer callback that can return a bool or another value."""
    return sorted(set(scan(paths).found))
