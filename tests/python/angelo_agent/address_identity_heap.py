# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Copy-on-write frame heaps and exact observations of their allocation graphs."""

from address_identity_values import (
    ALL_TRAITS, EMPTY, HAS_CALLABLE, HAS_FRESH, HAS_IDENTITY, HAS_STALE, UNKNOWN_KEY,
    Ref, Shape, Value, input_facts, intern_facts, join_maps, merge, observed_facts, reference, union_facts,
)


class State:
    """Names take strong updates. Snapshots share the heap and its reachability cache until a write."""

    __slots__ = ("names", "heap", "crossed", "_traits", "_reach", "_imports", "_shared_heap", "_live_roots")

    def __init__(self, names=None, heap=None, crossed=False, traits=0):
        self.names = {} if names is None else names
        self.heap = {} if heap is None else heap
        self.crossed = crossed
        self._traits = traits
        self._reach = {}
        self._imports = frozenset()
        self._shared_heap = False
        self._live_roots = None

    def copy(self):
        copied = State(self.names.copy(), self.heap, self.crossed, self._traits)
        self._shared_heap = copied._shared_heap = True
        copied._reach = self._reach
        copied._imports = self._imports
        copied._live_roots = self._live_roots
        return copied

    def join(self, other):
        joined = State(join_maps(self.names, other.names, Value.__or__),
                       join_maps(self.heap, other.heap, Shape.join), self.crossed or other.crossed,
                        self._traits | other._traits)
        if joined.heap is self.heap:
            self._shared_heap = joined._shared_heap = True
            joined._reach = self._reach
        joined._imports = self._imports or other._imports
        if self._imports and other._imports and self._imports is not other._imports:
            joined._imports = self._imports | other._imports
        # Every reachable allocation remains reachable in the union of shapes.
        if self._live_roots is not None and other._live_roots is not None:
            joined._live_roots = self._live_roots | other._live_roots
        return joined

    def __eq__(self, other):
        return (self.crossed == other.crossed and self.names == other.names
                and (self.heap is other.heap or self.heap == other.heap))

    def invalidate(self):
        self.names = {key: value.stale() for key, value in self.names.items()}
        if self._traits & HAS_FRESH:
            for ref, shape in self.heap.items():
                if shape.traits & HAS_FRESH:
                    self.set_shape(ref, shape.stale())
            self._traits &= ~HAS_FRESH
        self.crossed = True

    @property
    def may_hold_stale(self):
        return bool(self._traits & HAS_STALE)

    def detach_heap(self):
        if self._shared_heap:
            self.heap = self.heap.copy()
            self._shared_heap = False

    def add(self, ref, shape):
        self.join_shape(ref, shape)
        return reference(ref)

    def join_shape(self, ref, shape):
        existing = self.heap.get(ref)
        if existing is not shape:
            self.set_shape(ref, existing.join(shape) if existing is not None else shape)

    def join_heap(self, heap, traits):
        """Join an immutable call application with the frame's allocations in one write."""
        if not heap:
            return
        previous = self.heap
        joined = join_maps(previous, heap, Shape.join) if previous else heap
        if joined is previous:
            return
        self.heap = joined
        self._shared_heap = joined is heap
        self._traits |= traits
        self._reach = {}
        # An existing shape only gains edges in a join. New allocations may be outside the current roots.
        if len(joined) != len(previous):
            self._live_roots = None

    def import_heap(self, path, heap):
        # Publications stay fixed during a transfer. An imported allocation shadows nothing in the frame,
        # and the frame keeps those keys through writes and joins until compaction drops an allocation.
        if heap and path not in self._imports:
            for ref, shape in heap.items():
                if ref not in self.heap:
                    self.set_shape(ref, shape.stale() if self.crossed else shape)
            self._imports |= {path}

    def allocate(self, ref, shape):
        """A new object supersedes the most recent allocation. Existing aliases keep pointing to the older one."""
        if ref in self.heap:
            older = Ref(ref.site, ref.part, older=True)
            previous = self.heap[ref]
            self._live_roots = None
            self.names = {name: value.redirect(ref, older) for name, value in self.names.items()}
            self.heap = {site: contents.redirect(ref, older) for site, contents in self.heap.items() if site != ref}
            self._shared_heap = False
            self._reach = {}
            self.add(older, previous.redirect(ref, older))
            shape = shape.redirect(ref, older)
        self.set_shape(ref, shape)
        return reference(ref)

    def set_shape(self, ref, shape):
        previous = self.heap.get(ref)
        if previous != shape:
            self.detach_heap()
            self.heap[ref] = shape
            self._reach = {}
            if self._live_roots is not None and (previous is None or not previous.refs <= shape.refs):
                self._live_roots = None
            if self._traits != ALL_TRAITS:
                self._traits |= shape.traits

    def compact(self, roots):
        roots = frozenset(ref for value in roots for ref in value.refs)
        if self._live_roots is not None and self._live_roots <= roots:
            return
        live = self._project_refs(set(roots))
        if len(live) != len(self.heap):
            self.heap = live
            self._shared_heap = False
            self._reach = {}
            self._imports = frozenset()
        self._live_roots = roots

    def shapes(self, value):
        return (self.heap[ref] for ref in value.refs if ref in self.heap)

    def select(self, value, key=UNKNOWN_KEY):
        selected = merge(shape.get(key) for shape in self.shapes(value))
        return selected | input_facts(value, "field", key)

    def elements(self, value):
        element = input_facts(value, "iter")
        for shape in self.shapes(value):
            if shape.kind not in ("defaults", "method"):
                element = element | (shape.keys if shape.kind == "mapping" else shape.values())
        return element

    def components(self, value, kind):
        selected = input_facts(value, kind)
        for shape in self.shapes(value):
            selected = selected | (shape.keys if kind == "keys" else shape.values())
        return selected

    def argument(self, inputs, source):
        value = inputs.get(source.name, EMPTY)
        for kind, key in source.selectors:
            if kind == "field":
                value = self.select(value, key)
            elif kind == "iter":
                value = self.elements(value)
            elif kind == "inside":
                if value.refs:
                    cache_key = (value.refs, "inside")
                    contents = self._reach.get(cache_key)
                    if contents is None:
                        contents = self._reach[cache_key] = merge(self._heap_contents(value.refs, raw=True))
                    value = value | contents
                value = value | input_facts(value, kind)
            else:
                value = self.components(value, kind)
        return value

    def identities(self, value, *, raw=False):
        """Flatten observable identities for a whole value, omitting paired slots unless requested."""
        direct = observed_facts(value.facts) if value.facts else EMPTY.facts
        if not value.refs or not self._traits & HAS_IDENTITY:
            return direct
        return union_facts(direct, self._reach_info(value.refs, raw)[0])

    def _reach_info(self, refs, raw):
        key = (refs, raw)
        cached = self._reach.get(key)
        if cached is not None:
            return cached
        facts, callables = set(), False
        for contents in self._heap_contents(refs, raw):
            if contents.facts:
                facts.update(observed_facts(contents.facts))
            callables |= bool(contents.closures)
        result = (intern_facts(frozenset(facts)) if facts else EMPTY.facts, callables)
        self._reach[key] = result
        return result

    def _heap_contents(self, refs, raw):
        pending, seen = list(refs), set(refs)
        while pending:
            shape = self.heap.get(pending.pop())
            if shape is not None:
                contents = shape.contents(raw)
                yield contents
                new = contents.refs - seen
                seen.update(new)
                pending.extend(new)

    def reaches_callable(self, value):
        return bool(self._traits & HAS_CALLABLE) and self._reach_info(value.refs, raw=True)[1]

    def reachable_refs(self, value):
        refs = set(value.refs)
        for contents in self._heap_contents(value.refs, raw=True):
            refs.update(contents.refs)
        return refs

    def reachable(self, value, *, raw=True):
        pending, seen = [value], set()
        while pending:
            current = pending.pop()
            if current is EMPTY:
                continue
            yield current
            for ref in current.refs - seen:
                seen.add(ref)
                shape = self.heap.get(ref)
                if shape is not None:
                    pending.extend((shape.keys, shape.other))
                    if raw or not shape.paired:
                        pending.extend(shape.fields.values())
                    else:
                        pending.extend(value for key, value in shape.fields.items() if key not in shape.paired)

    def projection(self, values):
        if not self.heap:
            return {}
        return self._project_refs({ref for value in values for ref in value.refs})

    def _project_refs(self, pending):
        # Names often alias the same containers. Follow the roots together, visiting each allocation once.
        live = {}
        while pending:
            ref = pending.pop()
            if ref in live:
                continue
            shape = self.heap.get(ref)
            if shape is not None:
                live[ref] = shape
                pending.update(shape.refs)
        return live

    def escape(self, value):
        if not value.refs:
            return
        for ref, shape in self.projection((value,)).items():
            if not shape.escaped:
                self.detach_heap()
                self.heap[ref] = Shape(shape.kind, shape.keys, shape.other, shape.fields, shape.length,
                                       shape.paired, True, shape.name, shape.present)
