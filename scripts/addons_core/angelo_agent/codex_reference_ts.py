# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compact TypeScript type renderer for JSON Schemas used by Codex program references."""

import json
import re

_MAX_TUPLE = 4
_IDENTIFIER = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*\Z")


def _literal(value):
    return json.dumps(value, ensure_ascii=False)


def _object_parts(schema, definitions, aliases):
    """``[(name, rendered, optional)]`` of an object schema's properties, in order."""
    required = set(schema.get("required", ()))
    return [(name, _typescript(child, definitions, aliases, prop_name=name), name not in required)
            for name, child in (schema.get("properties") or {}).items()]


def _key(name):
    return name if _IDENTIFIER.match(name) else _literal(name)


def _render_object(parts, open_ended=False):
    fields = "".join("%s%s:%s;" % (_key(name), "?" if optional else "", rendered) for name, rendered, optional in parts)
    if open_ended:
        fields += "[k:string]:%s;" % (open_ended if isinstance(open_ended, str) else "unknown")
    return "{" + fields + "}"


def _is_object(schema):
    return isinstance(schema, dict) and (schema.get("type") == "object" or "properties" in schema)


def _union(members, definitions, aliases):
    members = [_resolve(member, definitions) for member in members]
    if len(members) > 2 and members[-1] == {"type": "null"}:
        # A nullable union reads as its non-null part (which may have an alias, such as Obj) or null.
        return _typescript({"oneOf": members[:-1]}, definitions, aliases) + "|null"
    if len(members) > 1 and all(_is_object(member) for member in members):
        # Object variants sharing fields (a primitive's location, rotation...) are
        # written as Common & (A | B), so each shared field appears once.
        parts = [_object_parts(member, definitions, aliases) for member in members]
        common = [part for part in parts[0] if all(part in other for other in parts[1:])]
        if common:
            rest = [_render_object([part for part in member if part not in common]) for member in parts]
            return _render_object(common) + "&(" + "|".join(dict.fromkeys(rest)) + ")"
    rendered = [_typescript(member, definitions, aliases) for member in members]
    return "|".join(dict.fromkeys(rendered))


def _resolve(schema, definitions):
    reference = schema.get("$ref") if isinstance(schema, dict) else None
    if isinstance(reference, str) and reference.startswith("#/$defs/"):
        return definitions.get(reference[len("#/$defs/"):], {})
    return schema


def typescript(schema, definitions=None):
    """A compact TypeScript type for a JSON Schema (the subset Angelo's tool schemas use).

    Unions, enums, consts, nullable types, objects (optional fields marked
    ``?``), arrays and short fixed-length arrays as tuples. Bounds, patterns and
    defaults are left to the host's validator, as in Codex's own declarations.
    """
    if definitions is None:
        definitions = schema.get("$defs", {}) if isinstance(schema, dict) else {}
    return _typescript(schema, definitions, None)


def _typescript(schema, definitions, aliases, prop_name=None):
    rendered = _render_type(_resolve(schema, definitions), definitions, aliases)
    # Compare a whole rendered type node, never arbitrary text or property names.
    # Never alias non-color 4-tuples (such as ``region``) to ``RGBA``.
    if not aliases:
        return rendered
    alias = aliases.get(rendered)
    if alias == "RGBA" and prop_name is not None and "color" not in prop_name.lower():
        return rendered
    return alias or rendered


def _render_type(schema, definitions, aliases):
    if schema is True or schema == {}:
        return "unknown"
    if not isinstance(schema, dict):
        return "unknown"
    if "const" in schema:
        return _literal(schema["const"])
    if "enum" in schema:
        return "|".join(_literal(value) for value in schema["enum"])
    for key in ("oneOf", "anyOf"):
        if key in schema:
            return _union(schema[key], definitions, aliases)
    kind = schema.get("type")
    if isinstance(kind, list):
        return "|".join(_typescript(dict(schema, type=item), definitions, aliases) for item in kind)
    if kind == "object" or "properties" in schema:
        extra = schema.get("additionalProperties", True)
        open_ended = extra is not False and not schema.get("properties")
        if isinstance(extra, dict) and extra and schema.get("properties"):
            # A map with a few typed keys (property_set's values): the other keys take the map's value type.
            open_ended = _typescript(extra, definitions, aliases)
        return _render_object(_object_parts(schema, definitions, aliases), open_ended)
    if kind == "array":
        item = _typescript(schema.get("items", True), definitions, aliases)
        count = schema.get("minItems")
        if count is not None and count == schema.get("maxItems") and 1 <= count <= _MAX_TUPLE:
            return "[" + ",".join([item] * count) + "]"
        return ("(%s)[]" if needs_brackets(item) else "%s[]") % item
    if kind == "integer":
        return "number"
    if kind in ("string", "number", "boolean", "null"):
        return kind
    return "unknown"


def needs_brackets(item):
    """Whether an array's item type needs brackets before ``[]``: a union or intersection at its own top level, never one
    inside an object, a tuple or brackets (``{a:string|{object:string}}[]`` is already one type). Depth-aware, so an
    aliased item (``{target:Obj}``) and its expansion bracket alike (test_native_codex_reference_aliases)."""
    depth = 0
    for char in item:
        if char in "{[(":
            depth += 1
        elif char in "}])":
            depth -= 1
        elif char in "|&" and depth == 0:
            return True
    return False


