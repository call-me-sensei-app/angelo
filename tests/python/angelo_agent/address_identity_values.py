# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Finite value and heap lattices shared by the lifetime checks and the domain lints."""

from dataclasses import dataclass, field
from functools import lru_cache
from itertools import chain


INSIDE = (("inside", None),)


@dataclass(frozen=True, slots=True)
class Input:
    name: str
    selectors: tuple = ()

    def project(self, kind, key=None):
        # An unresolved formal has a direct field or an unknown descendant. Known allocations retain precise
        # fields at every depth. Widening here prevents recursive calls from manufacturing longer access paths.
        if self.selectors:
            return self if self.selectors == INSIDE else Input(self.name, INSIDE)
        return Input(self.name, ((kind, key),))


@dataclass(frozen=True, slots=True)
class Fact:
    domain: str
    source: object
    receiver: object = None
    stale: bool = False


MANY_NUMBER_SOURCES = object()
UNPAIRED_ADDRESS = Fact("address", None)
STALE_ADDRESS = Fact("address", None, stale=True)


def make_fact(kind, source, receiver, stale=False):
    # Diagnostics use the operation's site. Only a fresh address can borrow its receiver's UID proof.
    if kind == "address":
        if stale:
            return STALE_ADDRESS
        if receiver is None:
            return UNPAIRED_ADDRESS
        source = None
    elif kind in ("pointer_method", "flag") or (kind == "number" and receiver is None):
        source = None
    return Fact(kind, source, receiver, stale)


# These bounded caches share immutable facts across scopes and repeated scans in the same process.
FACT_CACHE_SIZE = 8192


@lru_cache(maxsize=FACT_CACHE_SIZE)
def intern_facts(facts):
    if len(facts) < 2:
        return facts
    unpaired = UNPAIRED_ADDRESS in facts or STALE_ADDRESS in facts
    # A UID field can prove a pair only when it is a single observed read. For the same receiver,
    # distinct read sites saturate at “many” and stay distinct even if that receiver is substituted.
    # Once an address field is unpairable, its other address receivers can never restore a proof.
    readings, removed, added = {}, set(), set()
    for fact in facts:
        if fact.domain == "number" and fact.receiver is not None:
            key = (fact.receiver, fact.stale)
            first = readings.setdefault(key, fact)
            if first is not fact:
                removed.update((first, fact))
                added.add(Fact("number", MANY_NUMBER_SOURCES, fact.receiver, fact.stale))
        elif unpaired and fact.domain == "address" and fact.receiver is not None:
            removed.add(fact)
            added.add(UNPAIRED_ADDRESS)
    if removed:
        return intern_facts((facts - removed) | added)
    return facts


def union_facts(left, right):
    if not right or left is right:
        return left
    if not left:
        return right
    return intern_facts(left | right)


@lru_cache(maxsize=FACT_CACHE_SIZE)
def observed_facts(facts):
    return intern_facts(frozenset(f for f in facts if f.domain in ("address", "number", "input")))


@lru_cache(maxsize=FACT_CACHE_SIZE)
def stale_facts(facts):
    if not any(f.domain in ("address", "input") and not f.stale for f in facts):
        return facts
    return intern_facts(frozenset(make_fact(f.domain, f.source, f.receiver, True)
                                  if f.domain in ("address", "input") and not f.stale else f for f in facts))


@dataclass(frozen=True, slots=True)
class Ref:
    """A literal, constructor, formal parameter, or native result allocation site."""

    site: object
    part: object = None
    older: bool = False
    _hash: int = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        object.__setattr__(self, "_hash", hash((self.site, self.part, self.older)))

    def __hash__(self):
        return self._hash


@dataclass(frozen=True, slots=True)
class Value:
    facts: frozenset = frozenset()
    refs: frozenset = frozenset()
    symbols: frozenset = frozenset()
    closures: frozenset = frozenset()
    _hash: int | None = field(default=None, init=False, repr=False, compare=False)

    def __hash__(self):
        cached = self._hash
        if cached is None:
            cached = hash((self.facts, self.refs, self.symbols, self.closures))
            object.__setattr__(self, "_hash", cached)
        return cached

    def __or__(self, other):
        if self is EMPTY or self is other:
            return other
        if other is EMPTY:
            return self
        if self == other:
            return other
        return Value(union_facts(self.facts, other.facts),
                     self.refs | other.refs if self.refs and other.refs else self.refs or other.refs,
                     self.symbols | other.symbols if self.symbols and other.symbols else self.symbols or other.symbols,
                     self.closures | other.closures if self.closures and other.closures else self.closures or other.closures)

    def stale(self):
        if not self.facts:
            return self
        facts = stale_facts(self.facts)
        return self if facts is self.facts else Value(facts, self.refs, self.symbols, self.closures)

    def redirect(self, old, new):
        if old not in self.refs:
            return self
        return Value(self.facts, (self.refs - {old}) | {new}, self.symbols, self.closures)


EMPTY = Value()


def merge(values):
    values = iter(values)
    first = second = EMPTY
    for value in values:
        if value is EMPTY:
            continue
        if first is EMPTY:
            first = value
        elif second is EMPTY:
            second = value
        else:
            # Repeated binary joins copy the growing union for every member of a container.
            facts, refs = set(first.facts), set(first.refs)
            symbols, closures = set(first.symbols), set(first.closures)
            for part in chain((second, value), values):
                facts.update(part.facts)
                refs.update(part.refs)
                symbols.update(part.symbols)
                closures.update(part.closures)
            return Value(intern_facts(frozenset(facts)), frozenset(refs), frozenset(symbols), frozenset(closures))
    return first | second


@lru_cache(maxsize=FACT_CACHE_SIZE)
def domain(kind, source=None, receiver=None):
    return Value(facts=intern_facts(frozenset({make_fact(kind, source, receiver)})))


@lru_cache(maxsize=FACT_CACHE_SIZE)
def symbol(name):
    return Value(symbols=frozenset({name}))


def reference(ref):
    return Value(refs=frozenset({ref}))


@lru_cache(maxsize=FACT_CACHE_SIZE)
def parameter(name, symbolic):
    arg = Input(name)
    return domain("input" if symbolic else "formal", arg) | reference(Ref(arg))


MISSING, UNKNOWN_KEY = object(), object()


def join_maps(left, right, combine):
    if left == right:
        return left
    result = left
    for key, value in right.items():
        previous = left.get(key, MISSING)
        if previous is not value:
            joined = value if previous is MISSING else combine(previous, value)
            if joined is not previous:
                if result is left:
                    result = left.copy()
                result[key] = joined
    return result


HAS_CALLABLE, HAS_ADDRESS, HAS_NUMBER, HAS_INPUT, HAS_FRESH, HAS_STALE = (1 << bit for bit in range(6))
HAS_IDENTITY = HAS_ADDRESS | HAS_NUMBER | HAS_INPUT
ALL_TRAITS = HAS_CALLABLE | HAS_IDENTITY | HAS_FRESH | HAS_STALE


@lru_cache(maxsize=FACT_CACHE_SIZE)
def fact_traits(facts):
    traits = 0
    for fact in facts:
        if fact.domain == "address":
            traits |= HAS_ADDRESS | (HAS_STALE if fact.stale else HAS_FRESH)
        elif fact.domain == "input":
            traits |= HAS_INPUT | (HAS_STALE if fact.stale else HAS_FRESH)
        elif fact.domain == "number":
            traits |= HAS_NUMBER
    return traits


@dataclass(frozen=True, slots=True)
class Shape:
    """One fact record for all aliases. Copy fields before updating a shape to preserve its hash."""

    kind: str
    keys: Value = EMPTY
    other: Value = EMPTY
    fields: dict = field(default_factory=dict)
    length: int | None = None
    paired: frozenset = frozenset()
    escaped: bool = False
    name: str = ""
    present: frozenset = frozenset()
    _refs: frozenset | None = field(default=None, init=False, repr=False, compare=False)
    _values: Value | None = field(default=None, init=False, repr=False, compare=False)
    _contents: Value | None = field(default=None, init=False, repr=False, compare=False)
    _unpaired: Value | None = field(default=None, init=False, repr=False, compare=False)
    _hash: int | None = field(default=None, init=False, repr=False, compare=False)
    _order: tuple | None = field(default=None, init=False, repr=False, compare=False)
    _traits: int | None = field(default=None, init=False, repr=False, compare=False)

    def __hash__(self):
        if self._hash is None:
            object.__setattr__(self, "_hash", hash((self.kind, self.keys, self.other, frozenset(self.fields.items()),
                                                  self.length, self.paired, self.escaped, self.name, self.present)))
        return self._hash

    @property
    def traits(self):
        traits = self._traits
        if traits is None:
            traits = 0
            for value in (self.keys, self.other, *self.fields.values()):
                if value.facts:
                    traits |= fact_traits(value.facts)
                if value.closures:
                    traits |= HAS_CALLABLE
                if traits == ALL_TRAITS:
                    break
            object.__setattr__(self, "_traits", traits)
        return traits

    def interned(self):
        order = self._order
        if order is None:
            order = tuple(self.fields)
            object.__setattr__(self, "_order", order)
        # Substitution visits fields in order, which matters when a write aliases a later argument read.
        return intern_shape(self, order)

    @property
    def refs(self):
        refs = self._refs
        if refs is None:
            if self.fields:
                refs = self.keys.refs.union(self.other.refs, *(value.refs for value in self.fields.values()))
            else:
                refs = self.keys.refs | self.other.refs
            object.__setattr__(self, "_refs", refs)
        return refs

    def values(self):
        values = self._values
        if values is None:
            values = self.other | merge(self.fields.values())
            object.__setattr__(self, "_values", values)
        return values

    def contents(self, raw):
        if raw or not self.paired:
            contents = self._contents
            if contents is None:
                contents = self.keys | self.values()
                object.__setattr__(self, "_contents", contents)
        else:
            contents = self._unpaired
            if contents is None:
                contents = self.keys | self.other | merge(
                    value for key, value in self.fields.items() if key not in self.paired)
                object.__setattr__(self, "_unpaired", contents)
        return contents

    def get(self, key):
        if key is UNKNOWN_KEY:
            return self.values()
        if self.length is not None and isinstance(key, int) and key < 0:
            key += self.length
        return self.other | self.fields.get(key, EMPTY)

    def join(self, other):
        if self is other or self == other:
            return self
        return Shape(self.kind if self.kind == other.kind else "unknown",
                     self.keys | other.keys, self.other | other.other,
                     join_maps(self.fields, other.fields, Value.__or__),
                     self.length if self.length == other.length else None, self.paired & other.paired,
                     self.escaped or other.escaped, self.name or other.name, self.present & other.present)

    def stale(self):
        if not self.traits & HAS_FRESH:
            return self
        keys, other = self.keys.stale(), self.other.stale()
        fields = self.fields
        for key, value in self.fields.items():
            stale = value.stale()
            if stale is not value:
                if fields is self.fields:
                    fields = self.fields.copy()
                fields[key] = stale
        return self.with_parts(keys, other, fields)

    def redirect(self, old, new):
        if old not in self.refs:
            return self
        return self.with_parts(self.keys.redirect(old, new), self.other.redirect(old, new),
                               {key: value.redirect(old, new) for key, value in self.fields.items()})

    def with_parts(self, keys, other, fields):
        if keys is self.keys and other is self.other and fields is self.fields:
            return self
        return Shape(self.kind, keys, other, fields, self.length, self.paired, self.escaped, self.name, self.present)

    def write(self, key, key_value, value):
        keys = self.keys | key_value
        if key is UNKNOWN_KEY:
            return self.with_parts(keys, self.other | value, self.fields)
        previous = self.fields.get(key, EMPTY)
        written = previous | value
        fields = self.fields
        if written is not previous or key not in fields:
            fields = fields.copy()
            fields[key] = written
        return Shape(self.kind, keys, self.other, fields, self.length,
                     self.paired, self.escaped, self.name, self.present | {key})

    def write_many(self, entries):
        keys, other, fields = self.keys, self.other, self.fields
        written = set()
        for key, key_value, value in entries:
            keys = keys | key_value
            if key is UNKNOWN_KEY:
                other = other | value
            else:
                previous = fields.get(key, EMPTY)
                result = previous | value
                written.add(key)
                if result is not previous or key not in fields:
                    if fields is self.fields:
                        fields = fields.copy()
                    fields[key] = result
        if not written:
            return self.with_parts(keys, other, fields)
        return Shape(self.kind, keys, other, fields, self.length,
                     self.paired, self.escaped, self.name, self.present | written)


@lru_cache(maxsize=FACT_CACHE_SIZE)
def intern_shape(shape, field_order):
    return shape


def input_facts(value, projection=None, key=None):
    return projected_inputs(value.facts, projection, key) if value.facts else EMPTY


@lru_cache(maxsize=FACT_CACHE_SIZE)
def projected_inputs(facts, projection, key):
    projected = frozenset(Fact(f.domain, f.source.project(projection, key), f.receiver, f.stale) if projection else f
                          for f in facts if f.domain == "input")
    return Value(facts=intern_facts(projected)) if projected else EMPTY


def receiver(value):
    origins = {f.source for f in value.facts if f.domain in ("wrapper", "input", "formal") and
               (not isinstance(f.source, Input) or all(kind != "inside" and key is not UNKNOWN_KEY
                                                       for kind, key in f.source.selectors))}
    return origins.pop() if len(origins) == 1 else None
