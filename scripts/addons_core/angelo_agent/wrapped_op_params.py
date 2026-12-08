# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A wrapped operation's parameters: the closed JSON Schema subset a declaration may use, enforced exactly
(doc/angelo/wrapped_ops.rst, "The runner").

Lanes write their parameters as plain JSON Schema (bare ``{"enum": [...]}``, ``""`` defaults, ``dependentRequired``),
which the native kinds' validator (``action_schema_types._validate``) does not read. So the runner validates them
here, and ``wrapped_ops.register`` refuses a schema that uses any keyword outside ``KEYWORDS``: a lane can never
declare a rule the runner would not enforce.

* ``check_schema(schema)``: the keywords, their value types, and that every default validates.
* ``validate(schema, value)``: the canonical value, defaults filled, or ``ValueError`` naming the path.
* ``handles(schema, value)``: every object reference in a canonical value, as ``(path, handle, object_type, role)``.
  A string field marked ``"handle": {"object_type": <type or None>, "role": "read" | "write"}`` names an object: in
  the program it is a document handle or ``$alias``, which the runner stages and passes to the operator by its
  staged name. An empty string (an optional handle left out) names nothing.
* ``agent_schema(declaration)``: what a model reads (the kind's lookup): the parameters as standard JSON Schema with
  each handle field in the program's handle form and described as one, and the ``target_property`` (the parameter
  the operation's ``target`` fills) left out.

Pure Python; no Blender access.
"""

import copy
import json
import math
import re

# The program's handle form (action_schema_types.HANDLE): a document handle or a $alias of this program.
HANDLE_PATTERN = r"^(?:\$[A-Za-z][A-Za-z0-9_]{0,31}|[A-Za-z0-9][A-Za-z0-9_.:\-]{0,127})$"
ROLES = ("read", "write")
TYPES = ("object", "array", "string", "number", "integer", "boolean")
KEYWORDS = frozenset({
    "type", "enum", "const", "default", "description", "properties", "required", "additionalProperties",
    "dependentRequired", "items", "minItems", "maxItems", "uniqueItems", "minimum", "maximum", "exclusiveMinimum",
    "exclusiveMaximum", "minLength", "maxLength", "pattern", "handle"})
MAX_DEPTH = 8
MAX_TEXT = 4096   # A string field's ceiling when it states none (a name, a label): never an unbounded payload.
MAX_ITEMS = 1024  # An array's (or a map's) ceiling when it states none.
MAX_KEY = 64      # A map's key: a name, never a payload.


def _kind(schema):
    """The value type a schema takes: its ``type``, or the one its ``enum``/``const`` values share."""
    if "type" in schema:
        return schema["type"]
    values = schema["enum"] if "enum" in schema else [schema["const"]] if "const" in schema else None
    if not values:
        raise ValueError("needs a type, an enum or a const")
    kinds = {_value_kind(value) for value in values}
    if len(kinds) != 1:
        raise ValueError("an enum's values share one type")
    return kinds.pop()


def _value_kind(value):
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    raise ValueError("enum and const values are strings, numbers or booleans")


def _number(value):
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:   # An integer past a float's range (10**400).
        return False


# Characters a string field never takes: C0 and C1 controls, DEL, and the bidirectional and zero-width formatting
# characters that make a name read differently from what it is on a card.
_HIDDEN = re.compile("[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")


def check_schema(schema, path="parameters", depth=0):
    """Refuse a schema outside the subset, or whose defaults do not validate; returns None."""
    if depth > MAX_DEPTH:
        raise ValueError("%s nests deeper than %d levels" % (path, MAX_DEPTH))
    if not isinstance(schema, dict):
        raise ValueError("%s is a JSON Schema object" % path)
    unknown = set(schema) - KEYWORDS
    if unknown:
        raise ValueError("%s uses %s, which the runner does not enforce (it reads %s)"
                         % (path, ", ".join(sorted(unknown)), ", ".join(sorted(KEYWORDS))))
    try:
        kind = _kind(schema)
    except ValueError as error:
        raise ValueError("%s %s" % (path, error)) from None
    if kind not in TYPES:
        raise ValueError("%s type %r is one of %s" % (path, kind, ", ".join(TYPES)))
    if "enum" in schema and (not isinstance(schema["enum"], list) or not schema["enum"]
                             or len(set(map(json.dumps, schema["enum"]))) != len(schema["enum"])):
        raise ValueError("%s enum is a non-empty list of distinct values" % path)
    for bound in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
        if bound in schema and (kind not in ("number", "integer") or not _number(schema[bound])):
            raise ValueError("%s %s bounds a number with a number" % (path, bound))
    for bound in ("minLength", "maxLength", "minItems", "maxItems"):
        if bound in schema and (type(schema[bound]) is not int or schema[bound] < 0):
            raise ValueError("%s %s is a whole count" % (path, bound))
    if ("minLength" in schema or "maxLength" in schema or "pattern" in schema) and kind != "string":
        raise ValueError("%s minLength, maxLength and pattern bound a string" % path)
    if "pattern" in schema:
        try:
            re.compile(schema["pattern"])
        except (re.error, TypeError):
            raise ValueError("%s pattern is a regular expression" % path) from None
    if "handle" in schema:
        handle = schema["handle"]
        if kind != "string" or not (isinstance(handle, dict) and set(handle) == {"object_type", "role"}
                                    and handle["role"] in ROLES
                                    and (handle["object_type"] is None or isinstance(handle["object_type"], str))):
            raise ValueError("%s handle is {object_type: <type or None>, role: read or write} on a string" % path)
        if "enum" in schema or "const" in schema or "pattern" in schema:
            raise ValueError("%s a handle takes any object of its type, never an enum, const or pattern" % path)
    if kind == "object":
        properties, extra = schema.get("properties", {}), schema.get("additionalProperties")
        if isinstance(extra, dict) and not properties:   # A map: any text key (MAX_KEY), one schema for every value.
            check_schema(extra, path + "{}", depth + 1)
        elif not isinstance(properties, dict) or extra is not False:
            raise ValueError("%s an object lists its properties and sets additionalProperties false (or, as a map, "
                             "names no properties and gives additionalProperties its values' schema)" % path)
        required = schema.get("required", [])
        if not isinstance(required, list) or not set(required) <= set(properties):
            raise ValueError("%s required names declared properties" % path)
        dependent = schema.get("dependentRequired", {})
        if not isinstance(dependent, dict) or not all(
                name in properties and isinstance(names, list) and set(names) <= set(properties)
                for name, names in dependent.items()):
            raise ValueError("%s dependentRequired maps declared properties to declared properties" % path)
        for name, spec in properties.items():
            if not isinstance(name, str) or not name:
                raise ValueError("%s property names are text" % path)
            check_schema(spec, "%s.%s" % (path, name), depth + 1)
    elif "properties" in schema or "required" in schema or "additionalProperties" in schema:
        raise ValueError("%s properties belong to an object" % path)
    if kind == "array":
        if "items" not in schema:
            raise ValueError("%s an array states its items" % path)
        check_schema(schema["items"], path + "[]", depth + 1)
    elif "items" in schema or "uniqueItems" in schema:
        raise ValueError("%s items belong to an array" % path)
    if "default" in schema:
        try:
            validate(schema, copy.deepcopy(schema["default"]), path)
        except ValueError as error:
            raise ValueError("default: %s" % error) from None


def _type_ok(kind, value):
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return _number(value)   # number: an integer counts as one.


def validate(schema, value, path="parameters"):
    """``value`` checked against ``schema`` (``check_schema``'s subset) and returned canonical: defaults filled,
    numbers as given. ``ValueError`` names the first path that breaks a rule."""
    kind = _kind(schema)
    if not _type_ok(kind, value):
        raise ValueError("%s takes %s %s" % (path, "an" if kind[0] in "aeiou" else "a", kind))
    if kind in ("number", "integer") and not _number(value):
        raise ValueError("%s takes a finite number" % path)
    if "const" in schema and value != schema["const"]:
        raise ValueError("%s takes only %s" % (path, json.dumps(schema["const"])))
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError("%s takes one of %s" % (path, ", ".join(json.dumps(item) for item in schema["enum"])))
    if kind in ("number", "integer"):
        if "minimum" in schema and value < schema["minimum"]:
            raise ValueError("%s is at least %s" % (path, schema["minimum"]))
        if "maximum" in schema and value > schema["maximum"]:
            raise ValueError("%s is at most %s" % (path, schema["maximum"]))
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            raise ValueError("%s is more than %s" % (path, schema["exclusiveMinimum"]))
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            raise ValueError("%s is less than %s" % (path, schema["exclusiveMaximum"]))
        return value
    if kind == "string":
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", MAX_TEXT):
            raise ValueError("%s takes %d to %d characters" % (path, schema.get("minLength", 0),
                                                               schema.get("maxLength", MAX_TEXT)))
        if _HIDDEN.search(value):
            raise ValueError("%s contains control or invisible formatting characters" % path)
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):   # The whole value, anchored or not.
            raise ValueError("%s does not match its pattern" % path)
        if "handle" in schema and value and not re.fullmatch(HANDLE_PATTERN, value):
            raise ValueError("%s takes an object's handle or a $alias of this program" % path)
        return value
    if kind == "boolean":
        return value
    if kind == "array":
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", MAX_ITEMS):
            raise ValueError("%s takes %d to %d items" % (path, schema.get("minItems", 0),
                                                          schema.get("maxItems", MAX_ITEMS)))
        result = [validate(schema["items"], item, "%s[%d]" % (path, index)) for index, item in enumerate(value)]
        if schema.get("uniqueItems") and len({json.dumps(item, sort_keys=True) for item in result}) != len(result):
            raise ValueError("%s takes distinct items" % path)
        return result
    properties = schema.get("properties", {})
    if isinstance(schema.get("additionalProperties"), dict):   # A map: names to values of one schema.
        if len(value) > MAX_ITEMS or not all(isinstance(key, str) and 0 < len(key) <= MAX_KEY
                                              and not _HIDDEN.search(key) for key in value):
            raise ValueError("%s takes at most %d names of 1 to %d characters" % (path, MAX_ITEMS, MAX_KEY))
        return {key: validate(schema["additionalProperties"], item, "%s.%s" % (path, key))
                for key, item in value.items()}
    extra = sorted(set(value) - set(properties))
    if extra:
        raise ValueError("%s has no field %s (it takes %s)" % (path, extra[0], ", ".join(properties) or "none"))
    missing = [name for name in schema.get("required", ()) if name not in value]
    if missing:
        raise ValueError("%s needs %s" % (path, ", ".join(missing)))
    for name, needs in schema.get("dependentRequired", {}).items():
        if name in value and any(other not in value for other in needs):
            raise ValueError("%s.%s needs %s too" % (path, name, ", ".join(needs)))
    result = {}
    for name, spec in properties.items():
        if name in value:
            result[name] = validate(spec, value[name], "%s.%s" % (path, name))
        elif "default" in spec:
            result[name] = validate(spec, copy.deepcopy(spec["default"]), "%s.%s" % (path, name))
    return result


def handle_specs(schema):
    """Every ``handle`` spec a schema declares (a call may hold several values of one)."""
    if not isinstance(schema, dict):
        return []
    found = [schema["handle"]] if "handle" in schema else []
    for spec in schema.get("properties", {}).values():
        found.extend(handle_specs(spec))
    for key in ("items", "additionalProperties"):
        if isinstance(schema.get(key), dict):
            found.extend(handle_specs(schema[key]))
    return found


def handles(schema, value, path="parameters"):
    """Every object reference in canonical ``value``: ``[(path, handle, object_type, role), ...]`` in schema order."""
    found = []
    if not isinstance(schema, dict):
        return found
    if "handle" in schema:
        if value:
            found.append((path, value, schema["handle"]["object_type"], schema["handle"]["role"]))
        return found
    if isinstance(value, dict) and isinstance(schema.get("additionalProperties"), dict):
        for name, item in value.items():
            found.extend(handles(schema["additionalProperties"], item, "%s.%s" % (path, name)))
    elif isinstance(value, dict):
        for name, spec in schema.get("properties", {}).items():
            if name in value:
                found.extend(handles(spec, value[name], "%s.%s" % (path, name)))
    elif isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            found.extend(handles(schema["items"], item, "%s[%d]" % (path, index)))
    return found


def replaced(schema, value, names):
    """``value`` with every handle replaced by ``names[handle]`` (the staged object's name)."""
    if "handle" in schema:
        return names[value] if value else value
    if isinstance(value, dict) and isinstance(schema.get("additionalProperties"), dict):
        return {key: replaced(schema["additionalProperties"], item, names) for key, item in value.items()}
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        return {key: replaced(properties[key], item, names) if key in properties else item
                for key, item in value.items()}
    if isinstance(value, list) and "items" in schema:
        return [replaced(schema["items"], item, names) for item in value]
    return value


def _agent_field(schema):
    """A schema as a model reads it; a handle field in the program's handle form, described as one."""
    if "handle" not in schema:
        result = {key: copy.deepcopy(item) for key, item in schema.items()
                  if key not in ("properties", "items", "additionalProperties")}
        if isinstance(schema.get("additionalProperties"), dict):
            result["additionalProperties"] = _agent_field(schema["additionalProperties"])
        elif "additionalProperties" in schema:
            result["additionalProperties"] = schema["additionalProperties"]
        if "properties" in schema:
            result["properties"] = {name: _agent_field(spec) for name, spec in schema["properties"].items()}
        if "items" in schema:
            result["items"] = _agent_field(schema["items"])
        return result
    handle = schema["handle"]
    words = "%s object's handle (or a $alias made earlier in this program)" % (
        "A " + handle["object_type"].lower() if handle["object_type"] else "An")
    if handle["role"] == "read":
        words += "; read, never changed (declare it in read_set)"
    else:
        words += "; changed by this operation (declare it in write_set)"
    if schema.get("minLength", 1) == 0:
        words += "; empty: none"
    if schema.get("description"):
        words = schema["description"] + ". " + words
    result = {"type": "string", "description": words}
    if "default" in schema:
        result["default"] = schema["default"]
    return result


def agent_schema(declaration):
    """The parameters a model reads for this kind (a fresh copy): standard JSON Schema, handles in the program's
    form, the ``target_property`` left out (the operation's ``target`` is it)."""
    schema = _agent_field(declaration["parameters"])
    target = declaration.get("target_property")
    if target:
        schema["properties"].pop(target, None)
        schema["required"] = [name for name in schema.get("required", ()) if name != target]
        dependent = {name: [other for other in needs if other != target]
                     for name, needs in schema.get("dependentRequired", {}).items() if name != target}
        if "dependentRequired" in schema:
            schema["dependentRequired"] = dependent
    return schema
