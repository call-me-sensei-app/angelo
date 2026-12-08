# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Evaluation in Python order, with component selection before an identity is used."""

import ast
from dataclasses import dataclass

from address_identity_calls import Calls
from address_identity_contracts import ADDRESS_ATTRIBUTE, NUMBER_ATTRIBUTE, TABLES, table_value
from address_identity_values import (
    EMPTY, HAS_ADDRESS, HAS_NUMBER, MANY_NUMBER_SOURCES, UNKNOWN_KEY,
    Ref, Shape, Value, domain, fact_traits, merge, receiver, symbol,
)


COMPS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
METHODS = {"add", "append", "appendleft", "clear", "copy", "discard", "discard_and_add", "extend", "get",
           "insert", "items", "keys", "pop", "popitem", "popleft", "push", "put", "put_nowait", "remove",
           "setdefault", "update", "values", "__setitem__"}


def constant_key(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, int)):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
        if type(node.operand.value) is int:
            return -node.operand.value
    return UNKNOWN_KEY


def display(node):
    return ast.unparse(node) if node is not None else ""


def pair_slots(fields):
    """Only a whole tuple can use the same receiver's UID as proof of the address."""
    numbers = {fact.receiver for value in fields.values() for fact in value.facts
               if fact.domain == "number" and fact.receiver is not None and len(value.facts) == 1
               and fact.source is not MANY_NUMBER_SOURCES}
    return frozenset(slot for slot, value in fields.items() if value.facts and not value.refs
                     and all(f.domain == "address" and f.receiver in numbers and not f.stale for f in value.facts))


@dataclass(frozen=True, slots=True)
class GeneratorCapture:
    owner: object
    captures: frozenset

    def enclosing(self, name):
        if name in self.owner.locals:
            return self.owner
        return self.owner.enclosing(name)


class Expressions(Calls):
    key = staticmethod(constant_key)

    def ordered(self, expressions):
        values = []
        for expr in expressions:
            values.append((self.eval(expr), self.epoch))
        return [value if at == self.epoch else value.stale() for value, at in values]

    def eval(self, node):
        if node is None or isinstance(node, ast.Constant):
            return EMPTY
        if isinstance(node, ast.Name):
            value = self.load(node.id)
            if value is EMPTY and node.id not in self.state.names:
                self.raises()   # A possibly unbound name can raise without completing the statement.
            return value
        if isinstance(node, ast.Attribute):
            owner = self.eval(node.value)
            self.raises()
            value = self.attribute(owner, node)
            if node.attr in METHODS and (owner.refs or not value.symbols):
                ref = Ref(node, "method")
                stored = self.state.add(ref, Shape("method", other=owner))
                value = value | stored | domain("method", node.attr, ref)
            return value
        if isinstance(node, ast.Subscript):
            base, key = self.ordered((node.value, node.slice))
            self.lookup(node, base, key)
            self.use(node.slice, key)
            self.raises()
            if isinstance(node.slice, ast.Slice):
                return self.slice_value(node, base)
            return self.state.select(base, constant_key(node.slice))
        if isinstance(node, ast.Call):
            return self.call(node)
        if isinstance(node, ast.Compare):
            return self.compare(node)
        if isinstance(node, ast.NamedExpr):
            value = self.eval(node.value)
            self.assign(node.target, value, node)
            return value
        if isinstance(node, ast.Lambda):
            return self.make_callable(node)
        if isinstance(node, ast.Dict):
            return self.dict_literal(node)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return self.sequence_literal(node)
        if isinstance(node, COMPS):
            return self.comprehension(node)
        if isinstance(node, ast.IfExp):
            self.test_value(node.test, self.eval(node.test))
            if isinstance(node.test, ast.Constant):
                return self.eval(node.body if node.test.value else node.orelse)
            before = self.state.copy()
            yes, after_yes = self.eval(node.body), self.state
            self.state = before
            no = self.eval(node.orelse)
            self.state = self.state.join(after_yes)
            return yes | no
        if isinstance(node, ast.BoolOp):
            values, stopped = [], None
            for part in node.values:
                value = self.eval(part)
                self.test_value(part, value)
                values.append(value)
                stopped = self.state.copy() if stopped is None else stopped.join(self.state)
                if isinstance(part, ast.Constant) and bool(part.value) == isinstance(node.op, ast.Or):
                    break
            self.state = stopped
            return merge(values)
        if isinstance(node, (ast.Yield, ast.YieldFrom, ast.Await)):
            value = self.use(node.value, self.eval(node.value))
            if isinstance(node, (ast.Yield, ast.YieldFrom)):
                self.emit(node, self.iterate(value, node.value) if isinstance(node, ast.YieldFrom) else value)
            self.raises()
            self.boundary()
            return EMPTY                                              # The value sent by the caller is a separate input.
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            self.test_value(node.operand, self.eval(node.operand))
            return EMPTY
        parts = [child for child in ast.iter_child_nodes(node) if isinstance(child, ast.expr)]
        values = self.ordered(parts)
        for expr, value in zip(parts, values):
            self.use(expr, value)
        self.raises()
        return merge(values)

    def attribute_path(self, node):
        if isinstance(node.value, ast.Name) and node.value.id in {"self", "cls"}:
            owner = self.scope.parent
            while owner and not owner.cls:
                owner = owner.parent
            if owner:
                return owner.key + "." + node.attr
        return ""

    def attribute(self, owner, node, site=None):
        if node.attr == NUMBER_ATTRIBUTE:
            origin = receiver(owner)
            site = node if site is None else site
            return domain("number", site if origin is not None else None, origin)
        if node.attr == ADDRESS_ATTRIBUTE:
            return domain("pointer_method", receiver=receiver(owner))
        paths = [path + "." + node.attr for path in owner.symbols]
        if node.attr == "view_layer":
            paths.append("bpy.types.ViewLayer")
        path = self.attribute_path(node)
        if path:
            if path in self.state.names:
                return self.state.names[path]
            paths.append(path)
        return merge(table_value(self.state, name) if name in TABLES else self.external(name) for name in paths)

    def slice_value(self, node, base):
        bounds = [constant_key(part) if part is not None else None
                  for part in (node.slice.lower, node.slice.upper, node.slice.step)]
        result = EMPTY
        for ref, shape in ((ref, self.state.heap.get(ref)) for ref in base.refs):
            if shape is None:
                continue
            if shape.length is None or UNKNOWN_KEY in bounds or bounds[2] == 0 or any(
                    part is not None and not isinstance(part, int) for part in bounds):
                copied = Shape(shape.kind, other=shape.values())
            else:
                indices = range(shape.length)[slice(*bounds)]
                fields = {i: shape.get(old) for i, old in enumerate(indices)}
                # A slice that keeps the UID still pairs the corresponding address, just as the original tuple.
                paired = frozenset(i for i, old in enumerate(indices) if old in shape.paired) & pair_slots(fields)
                copied = Shape(shape.kind, fields=fields, length=len(indices), paired=paired)
            result = result | self.state.add(Ref(node, ("slice", copied.kind)), copied)
        return result

    def make_callable(self, node):
        scope = self.index.by_node[node]
        defaults = self.ordered([*node.args.defaults, *node.args.kw_defaults])
        value = Value(closures=frozenset({scope}))
        if any(default is not EMPTY for default in defaults):
            shape = Shape("defaults", fields={"defaults": merge(defaults)})
            value = value | self.state.add(Ref(node, "defaults"), shape)
        return value

    def compare(self, node):
        left_expr = node.left
        left = self.eval(left_expr)
        stopped = None
        for op, right_expr in zip(node.ops, node.comparators):
            epoch = self.epoch
            right = self.eval(right_expr)
            if self.epoch != epoch:
                left = left.stale()
            presence = isinstance(op, (ast.Is, ast.IsNot)) and any(
                isinstance(expr, ast.Constant) and expr.value is None for expr in (left_expr, right_expr)
            )
            if presence:
                pass
            elif isinstance(op, (ast.In, ast.NotIn)):
                self.use(left_expr, left)
                self.lookup(node, right, left, membership=True)
            else:
                self.use(left_expr, left)
                self.use(right_expr, right)
                if self.mixed(left, right):
                    self.findings.add(("mixed", node, "address and session number"))
            self.raises()
            left_expr, left = right_expr, right
            if len(node.ops) > 1:
                stopped = self.state.copy() if stopped is None else stopped.join(self.state)
        if stopped is not None:
            self.state = stopped
        return EMPTY

    def mixed(self, lhs, rhs):
        if lhs is EMPTY or rhs is EMPTY:
            return False
        if self.mixed_scalars(lhs.facts, rhs.facts):
            return True
        if not lhs.refs or not rhs.refs:
            return False
        left = self.state.identities(lhs, raw=True)
        if not fact_traits(left) & (HAS_ADDRESS | HAS_NUMBER) or not self.mixed_scalars(
                left, self.state.identities(rhs, raw=True)):
            return False
        # Only corresponding tuple slots are compared. Memoize pairs, including cycles through mutable children.
        pending, seen = [(lhs, rhs)], set()
        while pending:
            left, right = pending.pop()
            if self.mixed_scalars(left.facts, right.facts):
                return True
            for a in left.refs:
                for b in right.refs:
                    if (a, b) in seen:
                        continue
                    seen.add((a, b))
                    sa, sb = self.state.heap.get(a), self.state.heap.get(b)
                    if sa and sb and sa.kind == sb.kind == "tuple":
                        pending.extend((sa.get(k), sb.get(k)) for k in sa.fields.keys() | sb.fields.keys())
        return False

    @staticmethod
    def mixed_scalars(lhs, rhs):
        if not lhs or not rhs:
            return False
        left, right = fact_traits(lhs), fact_traits(rhs)
        return bool(left & HAS_ADDRESS and right & HAS_NUMBER or left & HAS_NUMBER and right & HAS_ADDRESS)

    def lookup(self, node, base, key, *, membership=False):
        if key is EMPTY and not self.lifetime:
            return
        for shape in self.state.shapes(base):
            if shape.kind == "mapping":
                expected = shape.keys
                detail = shape.name or "container keys"
            elif membership:
                expected = shape.values()
                detail = "elements"
            else:
                continue
            self.use(node, expected, detail)
            if self.mixed(expected, key):
                self.findings.add(("lookup", node, shape.name or "container key domain"))

    def dict_literal(self, node):
        expressions = [part for pair in zip(node.keys, node.values) for part in pair]
        values = iter(self.ordered(expressions))
        shape = Shape("mapping")
        entries = []
        for key_node, value_node in zip(node.keys, node.values):
            key, value = next(values), next(values)
            if key_node is None:
                shape = shape.write_many(entries)
                entries.clear()
                for other in self.state.shapes(value):
                    shape = shape.join(other)
            else:
                self.use(key_node, key)
                self.use(value_node, value)
                entries.append((constant_key(key_node), key, value))
        return self.state.allocate(Ref(node), shape.write_many(entries))

    def sequence_literal(self, node):
        kind = "tuple" if isinstance(node, ast.Tuple) else "list" if isinstance(node, ast.List) else "set"
        values = self.ordered(node.elts)
        fields, other, precise = {}, EMPTY, True
        for expr, value in zip(node.elts, values):
            if isinstance(expr, ast.Starred):
                contents = tuple(self.state.shapes(value))
                if len(contents) == 1 and contents[0].length is not None and precise:
                    for i in range(contents[0].length):
                        fields[len(fields)] = contents[0].get(i)
                else:
                    precise = False
                    other = other | self.iterate(value, expr)
            elif precise:
                fields[len(fields)] = value
            else:
                other = other | value
        paired = pair_slots(fields) if kind == "tuple" else frozenset()
        return self.state.allocate(Ref(node), Shape(kind, fields=fields, other=other,
                                                   length=len(fields) if precise else None, paired=paired))

    def iterate(self, value, site):
        element = self.state.elements(value)
        if any(shape.kind == "generator" for shape in self.state.shapes(value)):
            self.boundary()
        if any(path.startswith("bpy.app.handlers.") for path in value.symbols):
            element = element | symbol("bpy.app.handlers.dispatch")
        self.use(site, element, "iteration")
        return element

    def comprehension(self, node):
        saved = self.temporary.copy()
        captured = set()
        for gen in node.generators:
            iterable = self.eval(gen.iter)
            if gen.is_async:
                self.boundary()
            value = self.iterate(iterable, gen.iter)
            self.comp_bind(gen.target, value, captured)
            for condition in gen.ifs:
                self.test_value(condition, self.eval(condition))
        if isinstance(node, ast.DictComp):
            key, value = self.ordered((node.key, node.value))
            result = self.state.allocate(Ref(node), Shape("mapping", keys=key, other=value))
        else:
            value = self.eval(node.elt)
            kind = "iterator" if isinstance(node, ast.GeneratorExp) else "list" if isinstance(node, ast.ListComp) else "set"
            result = self.state.allocate(Ref(node), Shape(kind, other=value))
        self.temporary = saved
        if isinstance(node, ast.GeneratorExp):
            # Python eagerly evaluates the first iterable. The remaining expressions run in a closure.
            delayed = [node.elt, *node.generators[0].ifs, *node.generators[1:]]
            names = {n.id for expr in delayed for n in ast.walk(expr)
                     if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
            result = result | Value(closures=frozenset({GeneratorCapture(self.scope, frozenset(names - captured))}))
        return result

    def comp_bind(self, target, value, names):
        if isinstance(target, ast.Name):
            names.add(target.id)
            self.temporary[target.id] = value
        elif isinstance(target, ast.Starred):
            self.comp_bind(target.value, value, names)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for i, elt in enumerate(target.elts):
                self.comp_bind(elt, self.state.select(value, i), names)
