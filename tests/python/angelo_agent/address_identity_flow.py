# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Forward may analysis of one Python scope. All diagnostics attach to the operation using the value."""

import ast
from collections import deque
from functools import lru_cache

from address_identity_contracts import PARAMETERS
from address_identity_expressions import Expressions, constant_key, display
from address_identity_heap import State
from address_identity_summary import Summary
from address_identity_values import (
    EMPTY, FACT_CACHE_SIZE, UNKNOWN_KEY, Input, Ref, Shape, Value, domain, intern_facts, join_maps, merge,
    parameter, reference,
)


INPUT_SHAPE = Shape("input")


@lru_cache(maxsize=FACT_CACHE_SIZE)
def lifetime_facts(facts, *, stale=False):
    return intern_facts(frozenset(fact for fact in facts if fact.domain in ("address", "input")
                                 and (not stale or fact.stale)))


class Flow(Expressions):
    def __init__(self, index, scope):
        self.index, self.scope = index, scope
        self.lifetime = scope in index.full
        self.report_retention = scope.source.path in index.retention
        self.findings = set()
        self.call_reads, self.global_reads, self.publications = {}, {}, []
        self.escapes = set()
        self.across_inputs = set()
        self.dispatches = set()
        self.frees = False
        self.written_globals = set()
        self.yielded = EMPTY
        self.yield_heap = {}
        self.temporary = {}
        self.epoch = 0
        self.errors = None
        self.catch = False

    def run(self):
        graph, predecessors = self.scope.control_flow
        parameters = self.scope.formals
        symbolic = self.index.symbolic_for(self.scope)
        refs = {name: Ref(Input(name)) for name in parameters}
        entry = State({name: parameter(name, name in symbolic) for name in parameters},
                      dict.fromkeys(refs.values(), INPUT_SHAPE))
        for name in self.scope.captures:
            owner = self.scope.enclosing(name)
            definition = owner.definitions.get(name) if owner else None
            if definition is not None:
                entry.names[name] = Value(closures=frozenset({self.index.by_node[definition]}))
        for _, name, expected in PARAMETERS.get(self.scope.key, ()):
            if name in entry.names:
                entry.names[name] = entry.names[name] | domain(expected, self.scope.node)
        incoming = {graph.entry: entry}
        borrowed = tuple(map(reference, refs.values()))
        pending, queued = deque([graph.entry]), {graph.entry}
        while pending:
            block = pending.popleft()
            queued.remove(block)
            if block.operation == "done":
                continue
            if predecessors[block] == 1:
                self.state = incoming.pop(block).copy()
            else:
                self.state = incoming[block].copy()
            self.errors = None
            self.catch = block.raises is not None and block.raises is not graph.unhandled
            self.epoch = 0
            self.transfer(block)
            successors = [(target, self.state) for target in block.next]
            if self.errors is not None:
                successors.append((block.raises, self.errors))
            compacted = set()
            for target, sent in successors:
                merges = predecessors[target] > 1
                old = incoming.get(target) if merges else None
                # Incoming states at joins have already shed unreachable allocations.
                if old is not None and sent == old:
                    continue
                if merges and id(sent) not in compacted:
                    sent.compact((*sent.names.values(), *borrowed))
                    compacted.add(id(sent))
                    if old is not None and sent == old:
                        continue
                joined = sent if old is None else old.join(sent)
                if old is None or joined != old:
                    incoming[target] = joined
                    if target not in queued:
                        queued.add(target)
                        pending.append(target)

        returned = incoming.get(graph.returned)
        final = incoming.get(graph.done)
        if returned is not None and self.lifetime:
            self.state = returned
            for key, captures in returned.names.items():
                if isinstance(key, tuple) and key[0] == "return capture":
                    _, site, detail = key
                    self.note("closure", site, detail, lifetime_facts(returned.identities(captures)))
                elif isinstance(key, ast.Return):
                    self.use(key.value, captures)
        finished = final if returned is None else returned if final is None else returned.join(final)
        # Mutations and global writes that reach an exceptional exit also escape the call.
        exceptional = incoming.get(graph.unhandled)
        if exceptional is not None:
            finished = exceptional if finished is None else finished.join(exceptional)
        if finished is None:
            finished = State()
        for name in self.written_globals:
            value = finished.names.get(name, EMPTY)
            self.publications.append((self.scope.source.name + "." + name, value, finished.projection([value])))
        if self.scope.module and final is not None:
            for name, value in final.names.items():
                if isinstance(name, str):
                    self.publications.append((self.scope.key + "." + name, value, final.projection([value])))
        # Class summaries can be read through callback dispatch.
        if self.scope.module:
            return None, self.findings
        value = merge(value for key, value in returned.names.items()
                      if isinstance(key, ast.Return) or key is self.scope.node) if returned else EMPTY
        writes = {name: shape for name, ref in refs.items()
                  if (shape := finished.heap.get(ref, INPUT_SHAPE)) != INPUT_SHAPE}
        components = [value, *(item for shape in writes.values() for item in (shape.keys, shape.values()))]
        heap = join_maps(finished.projection(components), self.yield_heap, Shape.join)
        return Summary(value, self.yielded, self.frees, frozenset(self.dispatches), frozenset(self.escapes),
                       frozenset(self.across_inputs), writes, heap), self.findings

    def raises(self):
        if self.catch:
            self.errors = self.state.copy() if self.errors is None else self.errors.join(self.state)

    def boundary(self, callbacks=()):
        if callbacks:
            self.dispatches.update(callbacks)
        else:
            self.frees = True
        if self.lifetime:
            self.epoch += 1
            self.state.invalidate()
        self.raises()   # A dispatch may free data before it raises into a handler.

    def emit(self, node, value):
        self.retained(node, "yielded value", value)
        self.yielded = self.yielded | value
        self.yield_heap = join_maps(self.yield_heap, self.state.projection([value]), Shape.join)

    def transfer(self, block):
        node, action = block.node, block.operation
        if action == "statement":
            self.statement(node)
        elif action in ("evaluate", "for_iter"):
            value = self.eval(node.iter if action == "for_iter" else node)
            if action == "for_iter":
                self.state.names[node] = value
            else:
                self.test_value(node, value)
            self.raises()
        elif action == "for_next":
            if isinstance(node, ast.AsyncFor):
                self.boundary()
            iterable = self.state.names.get(node, EMPTY)
            self.state.names[node.target] = self.iterate(iterable, node.iter)
            self.raises()
        elif action == "for_target":
            self.assign(node.target, self.state.names.pop(node.target, EMPTY), node.target)
        elif action in ("with_enter", "async_enter"):
            value = self.eval(node.context_expr)
            self.raises()
            if action == "async_enter":
                self.boundary()
            self.state.names[node] = value
        elif action == "with_target":
            self.assign(node.optional_vars, self.state.names.pop(node, EMPTY), node.optional_vars)
        elif action in ("with_exit", "async_exit"):
            self.boundary()
        elif action == "except_name":
            self.bind(node.name, EMPTY, node)
        elif action == "return":
            expr = node.value if isinstance(node, ast.Return) else node
            value = self.eval(expr)
            self.use(expr, value)
            for key in tuple(self.state.names):
                if (isinstance(key, ast.Return) or key is self.scope.node
                        or isinstance(key, tuple) and key[0] == "return capture"):
                    del self.state.names[key]
            self.state.names[node if isinstance(node, ast.Return) else self.scope.node] = value
            # Evaluate the returned callable and its lexical cells here. Only a return surviving its cleanup
            # reaches the function exit, where the capture is checked.
            if self.lifetime:
                for closure, captures in self.closure_values(value):
                    self.state.names[("return capture", node, self.capture_detail(closure))] = captures
        elif action == "raise":
            self.eval(node.exc)
            self.eval(node.cause)
            self.raises()
        elif action == "pattern":
            for child in ast.walk(node):
                name = getattr(child, "name", None) or getattr(child, "rest", None)
                if isinstance(child, (ast.MatchAs, ast.MatchStar, ast.MatchMapping)) and name:
                    self.bind(name, EMPTY, node)
            self.raises()

    def statement(self, stmt):
        if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            if stmt.value is None:
                return
            value = self.eval(stmt.value)
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    self.assign(target, value, stmt)
            elif isinstance(stmt, ast.AugAssign):
                old = self.eval(stmt.target)
                if any(s.kind in ("list", "set", "mapping") for s in self.state.shapes(old)):
                    contents = self.copy_contents(value)
                    self.mutate(stmt.target, old, contents.keys, contents.other, stmt, "update of ")
                else:
                    self.assign(stmt.target, old | value, stmt)
                self.raises()
            else:
                self.assign(stmt.target, value, stmt)
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            value = self.make_callable(stmt)
            for decorator in stmt.decorator_list:
                self.use(decorator, self.eval(decorator))
                self.raises()
            self.bind(stmt.name, value, stmt)
        elif isinstance(stmt, ast.ClassDef):
            for expr in (*stmt.bases, *stmt.decorator_list, *(k.value for k in stmt.keywords)):
                self.use(expr, self.eval(expr))
            self.raises()
            self.bind(stmt.name, self.index.imported(self.index.by_node[stmt].key), stmt)
        elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for name, path in self.index.imports(stmt, self.scope):
                if name != "*":
                    self.bind(name, self.external(path), stmt)
            self.raises()
        elif isinstance(stmt, ast.Expr):
            self.use(stmt.value, self.eval(stmt.value))
        elif isinstance(stmt, ast.Assert):
            self.test_value(stmt.test, self.eval(stmt.test))
            self.use(stmt.msg, self.eval(stmt.msg))
            self.raises()
        elif isinstance(stmt, ast.Delete):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    self.bind(target.id, EMPTY, stmt)
                else:
                    self.use(target, self.eval(target))
                    self.raises()

    def assign(self, target, value, site):
        if isinstance(target, ast.Name):
            if not value.refs:
                self.use(site, value, target.id)
            self.bind(target.id, value, site)
        elif isinstance(target, (ast.Tuple, ast.List)):
            self.unpack(target, value, site)
        elif isinstance(target, ast.Attribute):
            self.eval(target.value)
            self.raises()
            if self.lifetime:
                self.retained(site, "attribute " + display(target), value)
            path = self.attribute_path(target)
            if path:
                self.state.names[path] = value
        elif isinstance(target, ast.Subscript):
            base, key = self.ordered((target.value, target.slice))
            self.raises()
            self.lookup(target, base, key)
            self.mutate(target.value, base, key, value, site, "item of ", constant_key(target.slice))

    def unpack(self, target, value, site):
        star = next((i for i, elt in enumerate(target.elts) if isinstance(elt, ast.Starred)), None)
        shapes = tuple(self.state.shapes(value))
        lengths = {shape.length for shape in shapes}
        length = next(iter(lengths)) if len(lengths) == 1 else None
        # Evaluate all RHS projections before binding any name (including aliased RHS containers).
        parts = []
        for i, elt in enumerate(target.elts):
            if star is None or i < star:
                part = self.state.select(value, i)
            elif i > star:
                part = self.state.select(value, i - len(target.elts))
            else:
                stop = length - (len(target.elts) - i - 1) if length is not None else None
                other = self.state.select(value) if stop is None else EMPTY
                fields = {} if stop is None else {j - i: self.state.select(value, j) for j in range(i, stop)}
                part = self.state.allocate(Ref(elt, "star"), Shape("list", other=other, fields=fields,
                                                                  length=None if stop is None else max(0, stop - i)))
                elt = elt.value
            parts.append((elt, part))
        if length != len(target.elts):
            self.raises()
        for elt, part in parts:
            self.assign(elt, part, site)

    def load(self, name):
        if name in self.temporary:
            return self.temporary[name]
        if name in self.state.names:
            return self.state.names[name]
        if name in self.scope.locals:
            return EMPTY
        return self.index.resolve_global(self, name)

    def bind(self, name, value, node):
        if self.scope.module or self.scope.cls or name in self.scope.globals:
            self.state.names[name] = value
            if self.lifetime:
                self.retained(node, "module name " + name if not self.scope.cls else "class name " + name, value)
            if name in self.scope.globals:
                self.written_globals.add(name)
        elif name in self.scope.nonlocals:
            self.state.names[name] = value
            # Rebinding a cell is visible in the enclosing scope through the same summary as parameter writes.
            ref = Ref(Input(name))
            shape = self.state.heap.get(ref, INPUT_SHAPE)
            self.state.set_shape(ref, shape.write(("cell",), EMPTY, value))
        elif name in self.scope.loads:
            self.state.names[name] = value

    def mutate(self, base, container, key, value, node, operation, field=UNKNOWN_KEY):
        if self.lifetime and (not container.refs or any(s.escaped for s in self.state.shapes(container))):
            self.retained(node, operation + display(base), key | value)
        for ref in container.refs:
            shape = self.state.heap.get(ref, Shape("unknown"))
            self.state.set_shape(ref, shape.write(field, key, value))

    def retained(self, node, detail, value):
        if self.lifetime:
            self.note("stored", node, detail, lifetime_facts(self.state.identities(value)))
            self.escape_closures(node, value)
            self.state.escape(value)

    def escape_closures(self, node, value):
        for closure, captures in self.closure_values(value):
            facts = lifetime_facts(self.state.identities(captures))
            if facts:
                self.note("closure", node, self.capture_detail(closure), facts)
                self.state.escape(captures)

    @staticmethod
    def capture_detail(closure):
        names = sorted(closure.captures)
        return "reads " + ", ".join(names) if names else "defaults"

    def closure_values(self, value, seen=None):
        # A heap of ordinary data cannot hide a callable through another allocation. Keep the fast path even
        # when the ordinary data has a large points-to graph.
        if not value.closures and (not value.refs or not self.state.reaches_callable(value)):
            return
        if seen is None:
            seen = set()
        for part in self.state.reachable(value):
            for closure in part.closures - seen:
                seen.add(closure)
                values = []
                for name in closure.captures:
                    owner = self.scope if name in self.scope.locals else self.scope.enclosing(name)
                    if owner is not None and owner is closure.enclosing(name):
                        values.append(self.load(name))
                captures = merge(values) | self.state.select(part, "defaults")
                yield closure, captures
                yield from self.closure_values(captures, seen)

    def note(self, kind, node, detail, facts):
        if node is None or not facts:
            return
        inputs = self.across_inputs if kind == "across" else self.escapes
        inputs.update(fact.source for fact in facts if fact.domain == "input")
        if self.report_retention and any(fact.domain == "address" for fact in facts):
            self.findings.add((kind, node, detail))

    def use(self, node, value, detail=None):
        if not self.lifetime or value is EMPTY:
            return value
        observed = self.state.identities(value) if value.refs and self.state.may_hold_stale else value.facts
        facts = lifetime_facts(observed, stale=True) if observed else EMPTY.facts
        if facts:
            detail = (detail or display(node)) if self.report_retention else ""
            self.note("across", node, detail, facts)
        return value

    def test_value(self, node, value):
        # Python truth tests consume a scalar or the size of a builtin container, without inspecting its elements.
        return self.use(node, Value(facts=value.facts))

    def external(self, path):
        return self.index.export(self, path)
