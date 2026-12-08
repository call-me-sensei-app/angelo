# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Call transfers, including Python container methods and application of callable summaries."""

import ast

from address_identity_contracts import (
    CONTAINERS, DISPATCH, EVALUATES, FREE_METHODS, NATIVE_RESULTS, OPERATOR_ATTRIBUTES, PARAMETERS, REGISTRATION,
    materialize,
)
from address_identity_summary import Substitution
from address_identity_values import (
    EMPTY, UNKNOWN_KEY, Ref, Shape, Value, domain, input_facts, merge, receiver,
)


MUTATORS = {"add", "append", "appendleft", "discard_and_add", "extend", "insert", "push", "put", "put_nowait",
            "setdefault", "update", "__setitem__"}
LOOKUPS = {"get", "pop", "setdefault", "__setitem__"}
READS = {"get", "pop", "popitem", "keys", "values", "items", "setdefault", "popleft", "copy"}
OPAQUE_EFFECTS = MUTATORS | READS | FREE_METHODS | {"event_simulate", "draw_handler_add"}
SEQUENCE_VIEWS = {"enumerate", "iter", "reversed", "sorted", "zip"}
CONVERTERS = {"abs", "float", "format", "hash", "hex", "int", "max", "min", "oct", "repr", "round", "str"}


class Calls:
    def call(self, node):
        method = node.func.attr if isinstance(node.func, ast.Attribute) else None
        base = node.func.value if method else node.func
        owner = self.eval(base) if method else EMPTY
        function = self.attribute(owner, node.func) if method else self.eval(node.func)
        loaded_at = self.epoch
        originals = [*node.args, *(keyword.value for keyword in node.keywords)]
        values = self.ordered(originals)
        if not (function.facts or function.closures or function.symbols or method in OPAQUE_EFFECTS):
            # Even an opaque call evaluates its arguments, may iterate a star expansion and may raise.
            if any(isinstance(expr, ast.Starred) for expr in node.args):
                self.expand_args(node, values)
            if self.lifetime:
                for expr, value in zip(originals, values):
                    self.use(expr, value)
            self.raises()
            return EMPTY
        if self.epoch != loaded_at:
            owner, function = owner.stale(), function.stale()
        args, kwargs = self.expand_args(node, values)
        paths = function.symbols | {part.key for part in function.closures if hasattr(part, "key")}
        # A container method observes specific components, whereas an ordinary argument uses the value.
        for expr, value in zip(originals, values):
            if not paths or not paths <= {"builtins.bool", "builtins.len", "builtins.type", "builtins.isinstance"}:
                self.use(expr, value)
            elif value.facts:
                self.use(expr, Value(facts=value.facts))
        self.raises()
        result = EMPTY
        if any(path in DISPATCH or path in EVALUATES or path.startswith("bpy.ops.") for path in paths):
            self.boundary()
        if method in FREE_METHODS and (method != "remove" or not self.is_python_container(owner)):
            self.boundary()
        if method == "event_simulate" or any(path.startswith("bpy.app.handlers.") for path in paths):
            self.boundary()
        callbacks = {f.source for f in function.facts if f.domain in ("input", "formal")}
        if callbacks:
            self.boundary(callbacks)   # A callback parameter can re-enter Blender.
        for fact in function.facts:
            if fact.domain == "pointer_method":
                origin = fact.receiver if fact.receiver is not None or not args else receiver(args[0])
                result = result | domain("address", receiver=origin)
            elif fact.domain == "method":
                bound = self.state.heap.get(fact.receiver)
                if bound is not None:
                    result = result | self.container_call(node, base, bound.other, fact.source, args, kwargs)
        if method in MUTATORS or method in READS:
            result = result | self.container_call(node, base, owner, method, args, kwargs)

        if self.lifetime:
            for path in paths & REGISTRATION.keys():
                positional, keywords = REGISTRATION[path]
                payload = merge([*(args[i] for i in positional if i < len(args)),
                                 *(kwargs.get(name, EMPTY) for name in keywords)])
                self.retained(node, "callback payload of " + path, payload)
            if method == "draw_handler_add":
                self.retained(node, "draw handler payload", merge(args[:2]))
        if "functools.partial" in paths:
            carried = merge((*args, *kwargs.values()))
            if self.lifetime:
                self.note("closure", node, "partial", self.state.identities(carried))
                self.escape_closures(node, carried)
            result = result | carried

        callees = {self.index.named[path] for path in function.symbols if path in self.index.named}
        callees.update(part for part in function.closures if hasattr(part, "params"))
        callees = sorted((callee for callee in callees if not callee.cls), key=self.index.order.__getitem__)
        if len(callees) == 1:
            result = result | self.apply_summary(node, callees[0], args, kwargs)
        elif callees:
            before = self.state
            outcomes = []
            for callee in callees:
                self.state = before.copy()
                result = result | self.apply_summary(node, callee, args, kwargs)
                outcomes.append(self.state)
            self.state = outcomes[0]
            for outcome in outcomes[1:]:
                self.state = self.state.join(outcome)
        for path in sorted(paths):
            self.check_parameters(node, path, args, kwargs)
            if path in NATIVE_RESULTS:
                result = result | materialize(self.state, node, NATIVE_RESULTS[path], (path,))
            elif path.startswith("builtins.") or path in ("collections.deque", "collections.defaultdict",
                                                         "collections.OrderedDict", "collections.Counter"):
                result = result | self.builtin(node, path.rsplit(".", 1)[-1], args, kwargs)
            elif path == "sys.modules.get" and node.args and isinstance(node.args[0], ast.Constant):
                name = node.args[0].value
                if isinstance(name, str):
                    result = result | self.index.imported(name)
        return result

    def is_python_container(self, value):
        shapes = tuple(self.state.shapes(value))
        return bool(shapes) and all(shape.kind in CONTAINERS.values() for shape in shapes)

    def expand_args(self, node, values):
        args, keywords = [], {}
        for expr, value in zip(node.args, values):
            if isinstance(expr, ast.Starred):
                lengths = {shape.length for shape in self.state.shapes(value)}
                if len(lengths) == 1 and None not in lengths:
                    args.extend(self.state.select(value, i) for i in range(next(iter(lengths))))
                else:
                    args.append(self.iterate(value, expr))
            else:
                args.append(value)
        for kw, value in zip(node.keywords, values[len(node.args):]):
            if kw.arg is not None:
                keywords[kw.arg] = value
            else:
                for shape in self.state.shapes(value):
                    for key, part in shape.fields.items():
                        if isinstance(key, str):
                            keywords[key] = keywords.get(key, EMPTY) | part
        return args, keywords

    def check_parameters(self, node, path, args, kwargs):
        specs = list(PARAMETERS.get(path, ()))
        if path == "qa_operator.stand_in" and args:
            for cls in args[0].symbols:
                specs.extend((None, name, expected) for name, expected in OPERATOR_ATTRIBUTES.get(cls, {}).items())
        for i, name, expected in specs:
            actual = kwargs.get(name, args[i] if i is not None and i < len(args) else EMPTY)
            if self.mixed(actual, domain(expected)):
                self.findings.add(("argument", node, path + "(" + name + ")"))

    def apply_summary(self, node, callee, args, kwargs):
        if callee in self.index.empty:
            return EMPTY
        bound = self.bind_arguments(callee, args, kwargs)
        read = self.index.call_read(self, callee)
        for name, value in bound.items():
            if name in read.known_symbolic:
                read.assumed_symbolic.add(name)
            elif name not in read.symbolic and self.has_identity(value):
                read.symbolic.add(name)
        if self.scope.module and not read.publishing:
            read.publishing = node not in self.scope.discarded_calls or self.has_global_identity()
        read.generator = callee.generator
        read.normal = not callee.generator
        retained = ()
        if read.normal:
            read.inputs.update(bound)
            if self.lifetime:
                retained = {name for name, value in bound.items() if value is not EMPTY}
                read.retained.update(retained)
        summary = read.summary
        if summary is None:
            return EMPTY
        if callee.generator:
            yielded = self.return_value(callee, summary, summary.yielded, bound)
            generator = self.state.add(Ref(node, "generator"), Shape("generator", other=yielded))
            defaults = self.state.add(Ref(node, "generator args"), Shape("defaults", fields={
                "defaults": merge(value for name, value in bound.items() if name not in callee.captures),
            }))
            return generator | defaults | Value(closures=frozenset({callee}))
        epoch = self.epoch
        if summary.frees:
            self.boundary()
        for source in summary.dispatches:
            if source.name in bound:
                self.dispatch_callback(self.state.argument(bound, source))
        crossed = epoch != self.epoch
        if self.lifetime:
            if crossed:
                read.across.update(retained)
            escapes = summary.escapes | summary.across_inputs if crossed else summary.escapes
            for source in escapes:
                if source.name in bound:
                    value = self.state.argument(bound, source)
                    self.note("passed", node, callee.key + "(" + source.name + ")", self.state.identities(value))
                    self.escape_closures(node, value)
                    self.state.escape(value)
        if crossed:
            bound = {name: value.stale() for name, value in bound.items()}
        if not summary.writes:
            return self.return_value(callee, summary, summary.value, bound)
        substitution = Substitution(self.state, bound, summary.heap)
        for name, shape in summary.writes.items():
            if name in bound:
                changed = substitution.shape(shape)
                self.apply_write(node, callee, name, bound[name], changed)
        return substitution.value(summary.value)

    def return_value(self, callee, summary, value, bound):
        if not value.facts and not value.refs:
            return value
        if summary.application is None:
            key = summary.yield_key if callee.generator else summary.return_key
            summary.application = self.index.keys.application(callee.source, key, value, summary.heap)
        return summary.application.apply(self.state, bound, value, summary.heap)

    def dispatch_callback(self, value):
        actual = {part for part in value.closures if hasattr(part, "params")}
        actual.update(self.index.named[path] for path in value.symbols if path in self.index.named)
        formal = {f.source for f in value.facts if f.domain in ("input", "formal")}
        if formal:
            self.boundary(formal)
        if actual:
            publishing = self.scope.module and self.has_global_identity()
            for callee in actual:
                if callee in self.index.empty:
                    continue
                read = self.index.call_read(self, callee)
                read.callback = True
                read.publishing |= publishing
                if read.summary is not None and read.summary.may_dispatch:
                    self.boundary()
        elif not formal:
            self.boundary()

    def bind_arguments(self, callee, args, kwargs):
        positional = callee.positional[1:] if callee.method else callee.positional
        bound = dict(zip(positional, args))
        for name in callee.params:
            if name in kwargs:
                bound[name] = kwargs[name]
        if callee.vararg:
            bound[callee.vararg] = merge(args[len(positional):])
        if callee.kwarg:
            bound[callee.kwarg] = merge(value for name, value in kwargs.items() if name not in callee.params)
        for name in callee.captures:
            # Captures refer to the lexical owner, not a same-spelled name at an unrelated caller.
            if self.scope is callee.enclosing(name) or name in self.scope.captures and (
                    self.scope.enclosing(name) is callee.enclosing(name)):
                bound[name] = self.load(name)
        return bound

    def has_identity(self, value):
        if value is EMPTY:
            return False
        if self.state.identities(value, raw=True):
            return True
        return any(self.state.identities(captured, raw=True) for _, captured in self.closure_values(value))

    def has_global_identity(self):
        return any(self.has_identity(value) for value in self.state.names.values())

    def apply_write(self, node, callee, name, actual, changed):
        if name in callee.nonlocals:
            owner = callee.enclosing(name)
            if owner is self.scope and ("cell",) in changed.fields:
                self.bind(name, actual | changed.fields[("cell",)], node)
            return
        if self.lifetime and not actual.refs:
            # An unclassified object, including a caller's attribute, can outlive the call.
            self.retained(node, callee.key + " fills " + name, changed.keys | changed.values())
        for ref in actual.refs:
            shape = self.state.heap.get(ref, Shape("unknown"))
            if self.lifetime and shape.escaped:
                self.retained(node, callee.key + " fills " + name, changed.keys | changed.values())
            combined = shape.write(UNKNOWN_KEY, changed.keys, changed.other)
            combined = combined.write_many((key, EMPTY, value) for key, value in changed.fields.items())
            self.state.set_shape(ref, combined)

    def container_call(self, node, base, owner, method, args, kwargs):
        key_node = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "key"), None)
        key, value = (args + [EMPTY, EMPTY])[:2]
        key = kwargs.get("key", key)
        value = kwargs.get("default", kwargs.get("value", value))
        if method in LOOKUPS:
            self.lookup(node, owner, key)
        previous = self.state.select(owner, self.key(key_node))
        if method == "setdefault":
            shapes = tuple(self.state.shapes(owner))
            if shapes and all(self.key(key_node) in shape.present for shape in shapes):
                return previous
            self.mutate(base, owner, key, value, node, method + " of ", self.key(key_node))
        elif method == "__setitem__":
            self.mutate(base, owner, key, value, node, method + " of ", self.key(key_node))
        elif method == "update":
            for arg in args:
                self.update_container(node, base, owner, arg)
            for name, value in kwargs.items():
                self.mutate(base, owner, EMPTY, value, node, "update of ", name)
        elif method == "extend":
            self.mutate(base, owner, EMPTY, self.iterate(key, node), node, "extend of ")
        elif method in MUTATORS:
            self.mutate(base, owner, EMPTY, value if method == "insert" else key, node, method + " of ")

        if method in ("get", "pop", "setdefault"):
            return previous | value
        if method == "popleft":
            return self.state.select(owner)
        if method in ("keys", "values", "items", "popitem"):
            keys = self.state.components(owner, "keys")
            values = self.state.components(owner, "values")
            if method in ("items", "popitem"):
                row = self.state.add(Ref(node, "item"), Shape("tuple", fields={0: keys, 1: values}, length=2))
                if method == "popitem":
                    return row
            else:
                row = keys if method == "keys" else values
            return self.state.add(Ref(node, "view"), Shape("iterator", other=row))
        if method == "copy":
            copied = self.copy_contents(owner)
            return self.state.allocate(Ref(node, "copy"), Shape(copied.kind, copied.keys, copied.other, copied.fields,
                                                               copied.length, copied.paired, present=copied.present))
        return EMPTY

    def update_container(self, node, base, owner, value):
        shapes = tuple(self.state.shapes(owner))
        if shapes and all(shape.kind == "set" for shape in shapes):
            self.mutate(base, owner, EMPTY, self.iterate(value, node), node, "update of ")
            return
        contents = self.mapping_contents(value, node)
        self.mutate(base, owner, contents.keys, contents.other, node, "update of ")
        for field, row in contents.fields.items():
            self.mutate(base, owner, EMPTY, row, node, "update of ", field)

    def copy_contents(self, value):
        contents = None
        for shape in self.state.shapes(value):
            contents = shape if contents is None else contents.join(shape)
        return contents if contents is not None else Shape("unknown", other=input_facts(value))

    def mapping_contents(self, value, node):
        contents = self.copy_contents(value)
        if contents.kind == "mapping":
            return contents
        row = self.iterate(value, node)
        if contents.kind in ("input", "unknown"):
            # A borrowed mapping might be copied through its keys or values.
            return Shape("mapping", keys=row, other=row)
        return Shape("mapping", keys=self.state.select(row, 0), other=self.state.select(row, 1))

    def builtin(self, node, name, args, kwargs):
        first = args[0] if args else EMPTY
        if name == "getattr" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            attribute = node.args[1].value
            if isinstance(attribute, str):
                expr = ast.copy_location(ast.Attribute(value=node.args[0], attr=attribute, ctx=ast.Load()), node)
                return self.attribute(first, expr, node) | (args[2] if len(args) > 2 else EMPTY)
        if name == "next":
            return self.iterate(first, node) | (args[1] if len(args) > 1 else EMPTY)
        if name in CONVERTERS:
            return merge(args)
        if name in SEQUENCE_VIEWS:
            if name in ("enumerate", "zip"):
                items = [self.iterate(arg, node) for arg in (args[:1] if name == "enumerate" else args)]
                if name == "enumerate":
                    items.insert(0, EMPTY)
                row = self.state.add(Ref(node, "row"), Shape("tuple", fields=dict(enumerate(items)), length=len(items)))
            else:
                row = self.iterate(first, node)
            return self.state.add(Ref(node), Shape("iterator", other=row))
        if name in CONTAINERS:
            kind = CONTAINERS[name]
            if name == "defaultdict":
                first = args[1] if len(args) > 1 else EMPTY
            if kind == "mapping":
                copied = self.mapping_contents(first, node)
                copied = copied.write_many((key, EMPTY, value) for key, value in kwargs.items())
            else:
                copied = self.copy_contents(first)
                if copied.kind not in ("tuple", "list"):
                    copied = Shape(kind, other=self.iterate(first, node))
            paired = copied.paired if kind in ("mapping", "tuple") else frozenset()
            return self.state.allocate(Ref(node), Shape(kind, copied.keys, copied.other, copied.fields,
                                                       copied.length, paired, present=copied.present))
        return EMPTY
