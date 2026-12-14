# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lossless, locally scoped sharing of repeated static JSON Schema fragments.

Only standard schema-valued keyword positions are traversed. Values of enum,
const, default, examples and unknown/annotation keywords are data, never schemas.
Every emitted reference resolves in this document's top-level ``$defs``. Call
this on a complete inputSchema or on the complete wrapped plan schema, NOT on
subschemas which will later be embedded under a different document root.

Existing references, definitions, identifiers and anchors are deliberately a
deep-copy no-op: relocating them would require dialect/scope-aware resolution.
Compaction is cached by immutable schema content, with fresh independent copies
returned to callers. This belongs in static tool assembly, not scene execution.
"""

from collections import Counter
import copy
from functools import lru_cache
import json


MIN_SHARED_BYTES = 100
_SCHEMA_MAPS = frozenset({"properties", "patternProperties", "dependentSchemas"})
_SCHEMA_LISTS = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})
_SCHEMA_VALUES = frozenset({"additionalProperties", "additionalItems", "contains",
                          "unevaluatedProperties", "unevaluatedItems", "propertyNames",
                          "contentSchema", "not", "if", "then", "else"})
_SCOPE_KEYWORDS = frozenset({"$ref", "$defs", "definitions", "$id", "id", "$anchor",
                           "$dynamicRef", "$dynamicAnchor", "$recursiveRef", "$recursiveAnchor",
                           "$vocabulary"})
_REFERENCE_PREFIX = "#/$defs/"
_COMPACT_ENCODER = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":"))
_SORTED_ENCODER = json.JSONEncoder(ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
_JSON_SCALARS = (str, int, float, bool)


def _is_schema(value):
    return isinstance(value, dict) or type(value) is bool


def _clone_json(value):
    if isinstance(value, dict):
        return {k: _clone_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clone_json(item) for item in value]
    if value is None or type(value) in _JSON_SCALARS:
        return value
    return copy.deepcopy(value)


def _encode(value, preserve_order=False):
    return (_COMPACT_ENCODER if preserve_order else _SORTED_ENCODER).encode(value)


def _children(node):
    """Yield schema nodes, not property maps, instance data or dependency lists."""
    if not isinstance(node, dict):
        return
    for keyword, value in node.items():
        if keyword in _SCHEMA_MAPS or keyword == "dependencies":
            if isinstance(value, dict):
                yield from (child for child in value.values() if _is_schema(child))
        elif keyword in _SCHEMA_LISTS or (keyword == "items" and isinstance(value, list)):
            if isinstance(value, list):
                yield from (child for child in value if _is_schema(child))
        elif (keyword in _SCHEMA_VALUES or keyword == "items") and _is_schema(value):
            yield value


def _walk(node, active=None):
    # The same Python dict may legitimately occur at several schema positions.
    # Count those occurrences separately, but reject actual non-JSON cycles.
    active = set() if active is None else active
    if isinstance(node, dict):
        pointer = id(node)
        if pointer in active:
            raise ValueError("JSON Schema must not contain cyclic Python containers")
        active.add(pointer)
    yield node
    for child in _children(node):
        yield from _walk(child, active)
    if isinstance(node, dict):
        active.remove(pointer)


def _rewrite(node, replacement):
    """Deep-copy while applying replacement ONLY at schema node positions."""
    replaced = replacement(node)
    if replaced is not None:
        return replaced
    if not isinstance(node, dict):
        return _clone_json(node)
    result = {}
    for keyword, value in node.items():
        if (keyword in _SCHEMA_MAPS or keyword == "dependencies") and isinstance(value, dict):
            result[keyword] = {name: _rewrite(child, replacement) if _is_schema(child) else _clone_json(child)
                               for name, child in value.items()}
        elif (keyword in _SCHEMA_LISTS or keyword == "items") and isinstance(value, list):
            result[keyword] = [_rewrite(child, replacement) if _is_schema(child) else _clone_json(child)
                               for child in value]
        elif (keyword in _SCHEMA_VALUES or keyword == "items") and _is_schema(value):
            result[keyword] = _rewrite(value, replacement)
        else:
            result[keyword] = _clone_json(value)
    return result


def _reference_name(node):
    if isinstance(node, dict) and set(node) == {"$ref"}:
        value = node["$ref"]
        if isinstance(value, str) and value.startswith(_REFERENCE_PREFIX):
            return value[len(_REFERENCE_PREFIX):]
    return None


def _prune_definitions(root, definitions):
    """Do not pay for a child shared only because its parent was duplicated.

    Counts are physical references in the compact document, not in its expanded
    projection. Inlining a single-use definition preserves its child's counts.
    Removing unused definitions can expose further unused ones, hence the loop.
    """
    while definitions:
        counts = Counter(_reference_name(node) for node in _walk(root))
        for body in definitions.values():
            counts.update(_reference_name(node) for node in _walk(body))
        removable = {name for name in definitions if counts[name] < 2}
        if not removable:
            break

        def inline(node):
            name = _reference_name(node)
            if name in removable:
                return _rewrite(definitions[name], inline)
            return None

        root = _rewrite(root, inline)
        definitions = {name: _rewrite(body, inline) for name, body in definitions.items()
                       if name not in removable}
    return root, definitions


def _definition_name(index):
    """Dense identifiers for surviving generated definitions: a..Z, aa..aZ..."""
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    name = ""
    while True:
        name = alphabet[index % len(alphabet)] + name
        index = index // len(alphabet) - 1
        if index < 0:
            return name


def _rename_definitions(root, definitions):
    # Only our generated, unscoped references reach here. Literal dictionaries
    # are not visited, and the public entry point preserves existing scopes.
    names = {old: _definition_name(index) for index, old in enumerate(definitions)}

    def rename(node):
        old = _reference_name(node)
        return {"$ref": _REFERENCE_PREFIX + names[old]} if old is not None else None

    return (_rewrite(root, rename),
            {names[old]: _rewrite(body, rename) for old, body in definitions.items()})


def _memo_encode(node, preserve_order, cache):
    """Single-pass bottom-up canonical JSON encoding of schema dict nodes."""
    if not isinstance(node, dict):
        return _encode(node, preserve_order)
    pointer = id(node)
    cached = cache.get(pointer)
    if cached is not None:
        return cached
    items = node.items() if preserve_order else sorted(node.items())
    parts = []
    for keyword, value in items:
        key_json = _COMPACT_ENCODER.encode(keyword)
        if (keyword in _SCHEMA_MAPS or keyword == "dependencies") and isinstance(value, dict):
            sub_items = value.items() if preserve_order else sorted(value.items())
            sub = ",".join(
                _COMPACT_ENCODER.encode(k) + ":"
                + (_memo_encode(child, preserve_order, cache) if isinstance(child, dict) else _encode(child, preserve_order))
                for k, child in sub_items)
            val_json = "{" + sub + "}"
        elif (keyword in _SCHEMA_LISTS or keyword == "items") and isinstance(value, list):
            sub = ",".join(
                _memo_encode(child, preserve_order, cache) if isinstance(child, dict) else _encode(child, preserve_order)
                for child in value)
            val_json = "[" + sub + "]"
        elif (keyword in _SCHEMA_VALUES or keyword == "items") and isinstance(value, dict):
            val_json = _memo_encode(value, preserve_order, cache)
        else:
            val_json = _encode(value, preserve_order)
        parts.append(key_json + ":" + val_json)
    encoded = "{" + ",".join(parts) + "}"
    cache[pointer] = encoded
    return encoded


@lru_cache(maxsize=64)
def _compact_serialized(serialized, min_shared_bytes, preserve_order=False):
    schema = json.loads(serialized)
    if not isinstance(schema, dict):
        return serialized
    encoded_by_id = {}
    _memo_encode(schema, preserve_order, encoded_by_id)
    counts, fragments = Counter(), {}
    for node in _walk(schema):
        if not isinstance(node, dict):
            continue
        encoded = encoded_by_id.get(id(node))
        if encoded is None:
            encoded = _encode(node, preserve_order)
            encoded_by_id[id(node)] = encoded
        if len(encoded.encode("utf-8")) >= min_shared_bytes:
            counts[encoded] += 1
            fragments.setdefault(encoded, node)
    candidates = sorted(encoded for encoded, count in counts.items() if count > 1)
    if not candidates:
        return serialized
    names = {encoded: "s" + str(index) for index, encoded in enumerate(candidates)}

    def reference(node):
        if isinstance(node, dict):
            encoded = encoded_by_id.get(id(node))
            if encoded is None:
                encoded = _encode(node, preserve_order)
            name = names.get(encoded)
            if name is not None:
                return {"$ref": _REFERENCE_PREFIX + name}
        return None

    root = _rewrite(schema, reference)
    # Rewrite each definition's CHILDREN, not its root. Proper descendants have
    # strictly shorter serialized content, so reference edges cannot form cycles.
    definitions = {names[encoded]: _rewrite(fragments[encoded], lambda node, body=fragments[encoded]:
                                            None if node is body else reference(node))
                   for encoded in candidates}
    root, definitions = _prune_definitions(root, definitions)
    if definitions:
        root, definitions = _rename_definitions(root, definitions)
        root["$defs"] = definitions
    out = _encode(root, preserve_order)
    return out if len(out.encode("utf-8")) < len(serialized.encode("utf-8")) else serialized


def clear_caches():
    """Clear bounded static schema compaction caches (called on add-on unregister)."""
    _compact_serialized.cache_clear()


def compact_schema(schema, min_shared_bytes=MIN_SHARED_BYTES, *, preserve_order=False):
    """Return an independent, constraint-equivalent compact JSON Schema.

    Inputs are JSON dictionaries or boolean schemas. No literals or constraints
    are removed or broadened. Schema-scoped existing references/definitions are
    a conservative no-op, including recursive references. Literal keys named
    ``$ref``/``$defs`` inside defaults or enums do not trigger that no-op.
    ``min_shared_bytes`` is the smallest repeated fragment worth a reference;
    a smaller value trades readability for size.

    The result's keys are sorted unless ``preserve_order``: a strict
    structured-output schema must keep its property order, because the model
    writes properties in schema order (codex_plan, toolset 30).
    """
    if type(min_shared_bytes) is not int or min_shared_bytes < 32:
        raise ValueError("Shared schema fragments must be at least 32 bytes")
    if not _is_schema(schema):
        raise TypeError("compact_schema expects an object or boolean JSON Schema")
    if type(schema) is bool:
        return schema
    for node in _walk(schema):
        if isinstance(node, dict) and _SCOPE_KEYWORDS.intersection(node):
            return copy.deepcopy(schema)
    # Ordered consumers must not share otherwise equal fragments whose property
    # order differs: structured-output generation follows that property order.
    serialized = _encode(schema, preserve_order)
    return json.loads(_compact_serialized(serialized, min_shared_bytes, preserve_order))


def compact_nullable_scalars(schema):
    """Shorten generated scalar-or-null forms after definition sharing.

    Keeping shared definitions first matters: inlining a small nullable type
    before sharing can cost more than its references. Only a scalar (or a
    type-elided scalar enum) and an unconstrained null branch are combined;
    references are never resolved and property order, other unions, containers
    and literal data are untouched.
    """
    allowed = {"type", "enum", "const", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "description"}

    def nullable(node):
        if not isinstance(node, dict) or len(node) != 1:
            return None
        key = next(iter(node))
        if key not in ("anyOf", "oneOf"):
            return None
        members = node[key]
        if not isinstance(members, list) or len(members) != 2:
            return None
        if members[1] == {"type": "null"}:
            scalar = members[0]
        elif members[0] == {"type": "null"}:
            scalar = members[1]
        else:
            return None
        if not isinstance(scalar, dict) or set(scalar) - allowed or {"const", "enum"} <= set(scalar):
            return None
        if key == "oneOf" and isinstance(scalar.get("enum"), (list, tuple)) and None in scalar["enum"]:
            return None
        if scalar.get("type") in ("string", "boolean", "integer", "number"):
            result = _clone_json(scalar)
            result["type"] = [scalar["type"], "null"]
            if "enum" in result and None not in result["enum"]:
                result["enum"] = result["enum"] + [None]
            if "const" in result:
                value = result.pop("const")
                result["enum"] = [value, None] if value is not None else [None]
        elif set(scalar) <= {"enum", "description"} and isinstance(scalar.get("enum"), list):
            result = _clone_json(scalar)
            if None not in result["enum"]:
                result["enum"] = result["enum"] + [None]
        else:
            return None
        return result if len(_encode(result, True)) < len(_encode(node, True)) else None

    result = _rewrite(schema, nullable)
    if isinstance(schema, dict) and isinstance(schema.get("$defs"), dict):
        result["$defs"] = {name: _rewrite(body, nullable) for name, body in schema["$defs"].items()}
    return result


_FACTOR_BLOCKED = frozenset({"patternProperties", "unevaluatedProperties", "dependencies", "dependentSchemas"})


def _factor_union_node(result):
    for keyword in ("oneOf", "anyOf"):
        variants = result.get(keyword)
        if not (isinstance(variants, list) and len(variants) >= 2 and all(isinstance(v, dict) for v in variants)):
            continue
        if _SCOPE_KEYWORDS.intersection(result) or any(_SCOPE_KEYWORDS.intersection(v) for v in variants):
            continue
        all_object_type = all(v.get("type") == "object" for v in variants)
        effective_object = result.get("type") == "object" or ("type" not in result and all_object_type)
        if not effective_object or any("type" in v and v["type"] != "object" for v in variants):
            continue
        common_req = set.intersection(*(set(v.get("required", ())) for v in variants))
        blocked = _FACTOR_BLOCKED.intersection(result) or any(_FACTOR_BLOCKED.intersection(v) for v in variants)
        encoded_common, v_props, lifted_closed = {}, [], False
        parent_props = result.get("properties") if isinstance(result.get("properties"), dict) else {}
        if not blocked:
            v_props = [v.get("properties") if isinstance(v.get("properties"), dict) else {} for v in variants]
            common_keys = set.intersection(*(set(p) for p in v_props)) if v_props else set()
            p0 = v_props[0]
            for k in p0:
                if k in common_keys:
                    p0_k = p0[k]
                    if any(p[k] != p0_k for p in v_props[1:]):
                        continue
                    e0 = _encode(p0_k)
                    if all(_encode(p[k]) == e0 for p in v_props[1:]):
                        encoded_common[k] = e0
            lifted_closed = (all(v.get("additionalProperties") is False for v in variants)
                             and all(isinstance(v.get("properties"), dict) for v in variants)
                             and len({frozenset(p) for p in v_props}) == 1
                             and set(parent_props) <= set(v_props[0])
                             and result.get("additionalProperties") in (None, False, True)
                             and all((k in parent_props or k in encoded_common) for k in v_props[0]))
        can_drop_props = (not blocked and encoded_common
                          and (lifted_closed or not any("additionalProperties" in v for v in variants)))
        parent_addl = "additionalProperties" in result and not lifted_closed
        drop_keys = [k for k, enc in encoded_common.items()
                     if (k in parent_props and _encode(parent_props[k]) == enc)
                     or (k not in parent_props and not parent_addl)] if can_drop_props else []
        if not (common_req or lifted_closed or drop_keys):
            continue
        if "type" not in result and all_object_type:
            result["type"] = "object"
        for v in variants:
            if v.get("type") == "object":
                v.pop("type", None)
        if common_req:
            req = list(result.get("required", ()))
            seen = set(req)
            req.extend(k for k in variants[0].get("required", ()) if k in common_req and k not in seen)
            result["required"] = req
            for v in variants:
                rem = [k for k in v["required"] if k not in common_req]
                if rem:
                    v["required"] = rem
                else:
                    v.pop("required", None)
        if lifted_closed:
            result["additionalProperties"] = False
            for v in variants:
                v.pop("additionalProperties", None)
        if drop_keys:
            drop_set = set(drop_keys)
            for k in drop_keys:
                if k not in parent_props:
                    result.setdefault("properties", {})[k] = v_props[0][k]
            for v in variants:
                rem = {k: val for k, val in v["properties"].items() if k not in drop_set}
                if rem:
                    v["properties"] = rem
                else:
                    v.pop("properties", None)


def _factor_in_place(node):
    if not isinstance(node, dict):
        return node
    for keyword, value in node.items():
        if (keyword in _SCHEMA_MAPS or keyword == "dependencies") and isinstance(value, dict):
            for child in value.values():
                if isinstance(child, dict):
                    _factor_in_place(child)
        elif (keyword in _SCHEMA_LISTS or keyword == "items") and isinstance(value, list):
            for child in value:
                if isinstance(child, dict):
                    _factor_in_place(child)
        elif (keyword in _SCHEMA_VALUES or keyword == "items") and isinstance(value, dict):
            _factor_in_place(value)
    _factor_union_node(node)
    return node


def factor_object_oneof(schema, *, mutate=False):
    """Hoist identical type/required/closed-object properties out of oneOf/anyOf."""
    if type(schema) is bool:
        return schema
    if mutate:
        return _factor_in_place(schema) if isinstance(schema, dict) else schema
    return _factor_in_place(_clone_json(schema)) if isinstance(schema, dict) else _clone_json(schema)
