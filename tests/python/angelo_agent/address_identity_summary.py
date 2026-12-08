# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Canonical callable results and the parts of those results a caller reads."""

from dataclasses import dataclass, field
from weakref import WeakValueDictionary

from address_identity_values import EMPTY, Input, Value, intern_facts, make_fact, receiver


@dataclass(slots=True, eq=False)
class Summary:
    value: Value
    yielded: Value
    frees: bool
    dispatches: frozenset
    escapes: frozenset
    across_inputs: frozenset
    writes: dict
    heap: dict
    application: object = None
    key: object = None
    return_key: object = None
    yield_key: object = None
    write_keys: dict = field(default_factory=dict)

    @property
    def may_dispatch(self):
        return bool(self.frees or self.dispatches)


class SummaryKeys:
    """Share live result keys and per-file call applications across publication replays."""

    def __init__(self):
        self.keys = WeakValueDictionary()
        self.file_applications = {}
        self.empty = self.freeze(Summary(EMPTY, EMPTY, False, frozenset(), frozenset(), frozenset(), {}, {}))

    def intern(self, key):
        known = self.keys.get(key)
        if known is None:
            known = self.keys[key] = SnapshotKey()
        return known

    def application(self, source, key, value, heap):
        applications = self.file_applications.get(source)
        if applications is None:
            applications = self.file_applications[source] = WeakValueDictionary()
        known = applications.get(key)
        if known is None:
            known = applications[key] = ReturnApplication(value, heap)
        return known

    def projection(self, root, heap):
        # Input allocations are substituted from the caller, never from the callee heap.
        if not root.refs or not heap:
            return self.intern(root)
        pending, visited, shapes = list(root.refs), set(), set()
        while pending:
            ref = pending.pop()
            if isinstance(ref.site, Input) or ref in visited:
                continue
            visited.add(ref)
            shape = heap.get(ref)
            if shape is not None:
                shapes.add((ref, shape))
                pending.extend(shape.refs)
        return self.intern((root, frozenset(shapes)) if shapes else root)

    def freeze(self, summary):
        summary.return_key = self.projection(summary.value, summary.heap)
        summary.yield_key = self.projection(summary.yielded, summary.heap)
        summary.write_keys = {name: self.projection(shape, summary.heap) for name, shape in summary.writes.items()}
        summary.key = self.intern((summary.return_key, summary.yield_key, summary.frees, summary.dispatches,
                                   summary.escapes, summary.across_inputs, frozenset(summary.write_keys.items())))
        return summary


class SnapshotKey:
    """An identity token held by live summaries, permitting obsolete keys to expire."""

    __slots__ = ("__weakref__",)


class Substitution:
    """Instantiate one summary in Python order, copying each allocation once."""

    def __init__(self, state, bound, heap, resolved=None):
        self.state, self.bound, self.heap = state, bound, heap
        self.resolved = resolved
        self.copied = set()

    def argument(self, source):
        if self.resolved is not None:
            return self.resolved[source, False]
        return self.state.argument(self.bound, source)

    def origin(self, source):
        if self.resolved is not None:
            return self.resolved[source, True]
        return receiver(self.state.argument(self.bound, source))

    def value(self, value):
        if not value.facts and not value.refs:
            return value
        result = EMPTY
        facts, refs = set(), set()
        for fact in value.facts:
            if fact.domain == "formal":
                continue
            if isinstance(fact.source, Input):
                actual = self.argument(fact.source)
                result = result | (actual.stale() if fact.stale else actual)
            elif isinstance(fact.receiver, Input):
                facts.add(make_fact(fact.domain, fact.source, self.origin(fact.receiver), fact.stale))
            else:
                facts.add(fact)
        for ref in value.refs:
            if isinstance(ref.site, Input):
                refs.update(self.bound.get(ref.site.name, EMPTY).refs)
            elif ref in self.heap:
                if self.resolved is None and ref not in self.copied:
                    self.copied.add(ref)
                    shape = self.shape(self.heap[ref])
                    self.state.join_shape(ref, shape)
                refs.add(ref)
        if not (facts or refs or value.symbols or value.closures):
            return result
        if result is EMPTY and refs == value.refs and facts == value.facts:
            return value
        return result | Value(intern_facts(frozenset(facts)), frozenset(refs), value.symbols, value.closures)

    def shape(self, shape):
        keys = self.value(shape.keys)
        other = self.value(shape.other)
        fields = shape.fields
        for key, value in shape.fields.items():
            substituted = self.value(value)
            if substituted is not value:
                if fields is shape.fields:
                    fields = fields.copy()
                fields[key] = substituted
        return shape.with_parts(keys, other, fields)


class ReturnApplication:
    """Memoize the returned graph for the argument projections the summary actually reads."""

    def __init__(self, value, heap):
        self.value, self.heap = value, heap
        self.allocations, self.fixed, self.parameterized = set(), {}, {}
        sources, ref_names = set(), set()
        pending = [(None, (value,))]
        while pending:
            allocation, parts = pending.pop()
            parameterized = False
            # Observe each field: a receiver obscured by merging two slots can still be read from one slot.
            for part in parts:
                for fact in part.facts:
                    if fact.domain == "formal":
                        parameterized = True
                    elif isinstance(fact.source, Input):
                        sources.add((fact.source, False))
                        parameterized = True
                    elif isinstance(fact.receiver, Input):
                        sources.add((fact.receiver, True))
                        parameterized = True
                for ref in part.refs:
                    if isinstance(ref.site, Input):
                        ref_names.add(ref.site.name)
                        parameterized = True
                    elif ref not in heap:
                        # An unresolved allocation is discarded during substitution.
                        parameterized = True
                    elif ref not in self.allocations:
                        self.allocations.add(ref)
                        shape = heap[ref]
                        pending.append((ref, (shape.keys, shape.other, *shape.fields.values())))
            if allocation is not None:
                shapes = self.parameterized if parameterized else self.fixed
                shapes[allocation] = heap[allocation].interned()
        self.sources, self.ref_names = tuple(sources), tuple(ref_names)
        self.fixed_traits = 0
        for shape in self.fixed.values():
            self.fixed_traits |= shape.traits
        self.cache = {}

    def apply(self, state, bound, value, heap):
        arguments = []
        for source, origin_only in self.sources:
            actual = bound.get(source.name, EMPTY)
            if source.selectors and actual.refs and self.allocations:
                refs = actual.refs
                if len(source.selectors) > 1 or source.selectors[0][0] == "inside":
                    refs = state.reachable_refs(actual)
                if not self.allocations.isdisjoint(refs):
                    # Recursive or aliased allocations can update a heap slot before a later projection.
                    return Substitution(state, bound, heap).value(value)
            projected = state.argument(bound, source)
            arguments.append(receiver(projected) if origin_only else projected)
        key = (tuple(arguments), tuple(bound.get(name, EMPTY).refs for name in self.ref_names))
        cached = self.cache.get(key)
        if cached is None:
            # The observations above are independent of the callee's allocations. Install each allocation
            # once, reusing immutable shapes with no formal facts to substitute.
            substitution = Substitution(state, bound, self.heap, dict(zip(self.sources, arguments)))
            value = substitution.value(self.value)
            additions, traits = self.fixed, self.fixed_traits
            if self.parameterized:
                additions = additions.copy()
                for ref, shape in self.parameterized.items():
                    additions[ref] = shape = substitution.shape(shape).interned()
                    traits |= shape.traits
            # Keep the cache bounded even for functions reached with many distinct allocation sites.
            if len(self.cache) >= 16:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = (value, additions, traits)
        else:
            value, additions, traits = cached
        state.join_heap(additions, traits)
        return value


CALLEE = "callee summary changed"
CONTAINER = "container effect"


class SummaryChange:
    """Compute changed argument names once, independent of the number of callers."""

    __slots__ = ("dispatch", "frees", "ready", "returned", "yielded", "return_heap", "yield_heap",
                 "dispatch_names", "escape_names", "across_names", "writes")

    def __init__(self, previous, current, empty):
        self.ready = (previous is None) != (current is None)
        old, new = previous or empty, current or empty
        self.dispatch = old.may_dispatch != new.may_dispatch
        self.frees = old.frees != new.frees
        self.returned = old.value != new.value
        self.yielded = old.yielded != new.yielded
        self.return_heap = old.return_key is not new.return_key
        self.yield_heap = old.yield_key is not new.yield_key
        self.dispatch_names = {source.name for source in old.dispatches ^ new.dispatches}
        self.escape_names = {source.name for source in old.escapes ^ new.escapes}
        self.across_names = {source.name for source in old.across_inputs ^ new.across_inputs}
        self.writes = {name for name in old.write_keys.keys() | new.write_keys.keys()
                       if old.write_keys.get(name) is not new.write_keys.get(name)}


@dataclass(slots=True)
class CallRead:
    summary: Summary | None
    known_symbolic: frozenset
    symbolic: set = field(default_factory=set)
    assumed_symbolic: set = field(default_factory=set)
    normal: bool = False
    generator: bool = False
    callback: bool = False
    publishing: bool = False
    inputs: set = field(default_factory=set)
    retained: set = field(default_factory=set)
    across: set = field(default_factory=set)

    def reason(self, change, lifetime):
        if self.callback and change.dispatch:
            return CALLEE
        if self.generator:
            if change.ready or change.yielded:
                return CALLEE
            return CONTAINER if change.yield_heap else None
        if not self.normal:
            return None
        if (change.frees or change.returned or not self.inputs.isdisjoint(change.dispatch_names)
                or (lifetime and not self.retained.isdisjoint(change.escape_names))
                or not self.across.isdisjoint(change.across_names)):
            return CALLEE
        return CONTAINER if change.return_heap or not self.inputs.isdisjoint(change.writes) else None
