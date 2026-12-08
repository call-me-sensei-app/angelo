# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The flow behind ``test_native_grant_focus_surfaces`` (``grant_focus_tree`` reads the trees): which add-on code is
an act and which parameters and names carry one, settled by a worklist over lazily parsed modules."""

import ast
import functools

from grant_focus_tree import (FUNCTIONS, ROUTE, STORING, all_params, inert, local_names, module, own_nodes, params,
                              parents_of, sources)


class Flow:
    """The acts, act-carrying parameters and carrying names of a set of modules, to a fixed point."""

    def __init__(self, mods, found=None, carrying=None, lazy=False):
        """``lazy``: the add-on's own flow, which parses a module only once it can refer to an act found so far (its
        text has the act's name and its module's: names resolve only through imports) or a parsed caller hands an act
        to one of its functions; ``mods`` are taken whatever they say."""
        self.found = set(found or {("grant_guard", "ticketed")})
        self.act_names = {name for _module, name in self.found}
        self.carrying = {k: set(v) for k, v in (carrying or {}).items()}   # (module, function) -> its params.
        self.index, self.enclosing, self.inner, self._facts = {}, {}, {}, {}
        self.referring, self.queue, self.queued = {}, [], set()   # target -> the scopes that load or call it.
        self.lazy, self.parsed = lazy, set()
        for mod in mods:
            self._take(mod)
        for key in list(self.found):
            self._wake(key)
        self._settle()

    def _take(self, mod):
        if mod.name in self.parsed:
            return
        self.parsed.add(mod.name)
        for function in mod.scopes:
            self.index.setdefault((mod.short, function.name), []).append((mod, function))
            if getattr(function, "_outer", None) is not None:
                self.enclosing[id(function)] = function._outer
            self.inner[id(function)] = [(mod, inner) for inner in getattr(function, "_inner", ())
                                        if isinstance(inner, FUNCTIONS)]
            refs = {self._target(mod, n) for n in own_nodes(function) if isinstance(n, (ast.Name, ast.Attribute))}
            refs |= {self._target(mod, d.func if isinstance(d, ast.Call) else d)
                     for d in getattr(function, "decorator_list", [])}
            for ref in refs - {None}:
                self.referring.setdefault(ref, []).append((mod, function))
            self._enqueue(mod, function)

    def _wake(self, key):
        """Parse each module that can refer to the act ``key``."""
        if self.lazy:
            for name, (_text, words) in sources().items():
                if name not in self.parsed and key[1] in words and (key[0] == name.split(".")[-1] or key[0] in words):
                    self._take(module(name))

    def _callee(self, short):
        """Parse the module(s) a call's target lives in, once an act is handed to it."""
        if self.lazy:
            for name in sources():
                if name not in self.parsed and name.split(".")[-1] == short:
                    self._take(module(name))

    def _enqueue(self, mod, function):
        if id(function) not in self.queued:
            self.queued.add(id(function))
            self.queue.append((mod, function))

    def _add(self, key):
        if key in self.found or key[0] == ROUTE:
            return False
        self.found.add(key)
        self.act_names.add(key[1])
        for mod, function in self.referring.get(key, ()):
            self._enqueue(mod, function)
        for _mod, function in self.index.get(key, ()):   # A function defined inside another: what that one
            outer = getattr(function, "_outer", None)       # decorates may be an act now (``_reaches``).
            while outer is not None:
                for mod, user in self.referring.get((key[0], outer.name), ()):
                    self._enqueue(mod, user)
                outer = getattr(outer, "_outer", None)
        self._wake(key)
        return True

    def carried(self, mod, function, loose=False):
        """The names that carry an act inside ``function``: its act-carrying parameters, its enclosing functions'
        (not shadowed), and the names bound in it to a carrying value, containers and loops over them included.
        ``loose`` (judging a key module, never settling the closure): an attribute named like an act on a receiver
        this test cannot name carries one too."""
        names, outer = set(self.carrying.get((mod.short, function.name), ())), self.enclosing.get(id(function))
        local = local_names(function)
        while outer is not None:
            names |= set(self.carrying.get((mod.short, outer.name), ())) - local
            outer = self.enclosing.get(id(outer))
        changed = True
        while changed:
            changed = False
            for node in own_nodes(function):
                bound = []
                if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and node.value is not None \
                        and self.carries(mod, node.value, names, local, loose):
                    for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                        bound += [t for t in ast.walk(target) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)]
                        bound += [t.value for t in ast.walk(target) if isinstance(t, ast.Subscript)]
                elif isinstance(node, ast.For) and self.carries(mod, node.iter, names, local, loose):
                    bound = list(ast.walk(node.target))
                elif isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
                    bound = [t for g in node.generators if self.carries(mod, g.iter, names, local, loose)
                             for t in ast.walk(g.target)]
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                        and node.func.attr in STORING and isinstance(node.func.value, ast.Name) \
                        and any(self.carries(mod, a, names, local, loose) for a in node.args):
                    bound = [node.func.value]
                for target in bound:
                    if isinstance(target, ast.Name) and target.id not in names:
                        names.add(target.id)
                        changed = True
        return names

    def _target(self, mod, node):
        key = id(node)
        if key not in self._facts:
            self._facts[key] = mod.resolve(node)
        return self._facts[key]

    def is_act(self, mod, node, names=(), local=(), loose=False):
        """Whether ``node`` (a function expression) is an act: resolved to one, a carrying name, a subscript of a
        carrying container, or (``loose``) an attribute named like an act on a receiver this test cannot name."""
        if isinstance(node, ast.Subscript):
            return self.is_act(mod, node.value, names, local, loose)
        if isinstance(node, ast.Name):
            if node.id in names:
                return True
            if node.id in local:
                return False
        target = self._target(mod, node)
        if target is None:
            return False
        return target in self.found or (loose and target[0] == "?" and target[1] in self.act_names)

    def _loads(self, mod, expr):
        """The loads in ``expr`` that may hand an act on: not a call's function (save inside a lambda), not an
        attribute's owner, not in a test or an operation (``inert``), and not an argument of a call of an add-on
        function, whose result is its own (a function handed to one is followed by flow, ``_pass``); an argument of
        anything else (``partial``, ``staticmethod``, ``dict``) may come back in its result."""
        key = ("loads", id(expr))
        if key not in self._facts:
            nodes = list(ast.walk(expr))
            parents = parents_of(nodes)
            lambdas = {id(n) for lam in nodes if isinstance(lam, ast.Lambda) for n in ast.walk(lam.body)}
            own = {id(n) for call in nodes if isinstance(call, ast.Call) and id(call) not in lambdas
                   and self._defs(mod, call.func) for arg in call.args + [k.value for k in call.keywords]
                   for n in ast.walk(arg)}
            self._facts[key] = [n for n in nodes if isinstance(n, (ast.Name, ast.Attribute))
                                and isinstance(n.ctx, ast.Load) and id(n) not in own
                                and not isinstance(parents.get(id(n)), ast.Attribute)
                                and not inert(n, parents.get(id(n)))
                                and (id(n) in lambdas or not (isinstance(parents.get(id(n)), ast.Call)
                                                              and parents[id(n)].func is n))]
        return self._facts[key]

    def carries(self, mod, expr, names=(), local=(), loose=False):
        """Whether ``expr`` holds an act: loads one (not only calling it), names a carrying name, or is a lambda that
        calls one."""
        return any(self.is_act(mod, node, names, local, loose) for node in self._loads(mod, expr))

    def _defs(self, mod, func, parse=False):
        target = self._target(mod, func)
        if target is None or target[0] == "?":
            return []
        if parse and target not in self.index:
            self._callee(target[0])
        offset = 1 if isinstance(func, ast.Attribute) and not mod.is_alias(func.value) else 0
        return [(target, function, offset) for _mod, function in self.index.get(target, ())]

    def _mark(self, key, name):
        got = self.carrying.setdefault(key, set())
        if name in got:
            return False
        got.add(name)
        pending = list(self.index.get(key, ()))
        while pending:   # The function, and the functions defined inside it (they see its parameters).
            mod, function = pending.pop()
            self._enqueue(mod, function)
            pending += self.inner.get(id(function), [])
        return True

    def _pass(self, mod, function, names, local, func, args, keywords):
        """Mark the parameters of ``func``'s definitions that ``args``/``keywords`` hand an act."""
        positional = []
        for index, arg in enumerate(args):
            if isinstance(arg, ast.Starred):
                break
            if self.carries(mod, arg, names, local):
                positional.append(index)
        named = []
        for keyword in keywords:
            pairs = [(keyword.arg, keyword.value)]
            if keyword.arg is None:   # ``**d``: a dict literal, or a name bound to one.
                literal = keyword.value
                if isinstance(literal, ast.Name):
                    literal = next((n.value for n in own_nodes(function) if isinstance(n, ast.Assign)
                                    and isinstance(n.value, ast.Dict) and any(
                                        isinstance(t, ast.Name) and t.id == keyword.value.id for t in n.targets)),
                                   literal)
                pairs = [(k.value if isinstance(k, ast.Constant) else None, v) for k, v in
                         zip(literal.keys, literal.values)] if isinstance(literal, ast.Dict) else [(None, literal)]
            named += [name for name, value in pairs if self.carries(mod, value, names, local)]
        if not positional and not named:
            return False
        changed = False
        for key, target, offset in self._defs(mod, func, parse=True):
            slots, every = params(target), all_params(target)
            kwarg = target.args.kwarg.arg if target.args.kwarg else None
            for index in positional:
                if index + offset < len(slots):
                    changed |= self._mark(key, slots[index + offset])
            for name in named:
                slot = name if name in every else kwarg
                if slot:
                    changed |= self._mark(key, slot)
        return changed

    def _settle(self):
        """A worklist: a scope is looked at again only when an act or a carrying parameter it refers to appears."""
        while self.queue:
            mod, function = self.queue.pop()
            self.queued.discard(id(function))
            self._scope(mod, function, self.carried(mod, function))

    def _scope(self, mod, function, names):
        changed, key, local = False, (mod.short, function.name), local_names(function)
        real = not function.name.startswith("<")
        nodes = own_nodes(function)
        if real and key not in self.found:
            if any(self._reaches(mod, d.func if isinstance(d, ast.Call) else d)
                   for d in getattr(function, "decorator_list", [])) \
                    or any(isinstance(n, ast.Call) and self.is_act(mod, n.func, names, local) for n in nodes):
                changed |= self._add(key)
        for node in nodes:
            if isinstance(node, ast.Call):
                if node.args or node.keywords:
                    changed |= self._pass(mod, function, names, local, node.func, node.args, node.keywords)
                for index, arg in enumerate(node.args[:-1]):   # A function handed on is called with what follows it.
                    if isinstance(arg, (ast.Name, ast.Attribute)):
                        changed |= self._pass(mod, function, names, local, arg, node.args[index + 1:], [])
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None \
                    and self.carries(mod, node.value, names, local):
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                    if isinstance(target, ast.Name) and not real:
                        changed |= self._add((mod.short, target.id))
                    elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) \
                            and target.value.id in ("self", "cls"):
                        changed |= self._add((mod.short, target.attr))
        return changed

    def _reaches(self, mod, node):
        """Whether a decorator ``node`` is an act or defines one (a wrapper that injects the ticket)."""
        target = self._target(mod, node)
        if target is None or target[0] == "?":
            return False
        return target in self.found or any(
            (target[0], inner.name) in self.found for _mod, function in self.index.get(target, ())
            for inner in ast.walk(function) if inner is not function
            and isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)))


@functools.lru_cache(maxsize=1)
def addon_flow():
    return Flow([module("grant_guard")], lazy=True)
