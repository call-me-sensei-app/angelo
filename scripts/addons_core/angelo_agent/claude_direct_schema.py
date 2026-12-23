# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The tools a direct-tools Claude session is offered (claude_direct): names and argument schemas, byte-stable.

Every allowed tool, in ``tool_specs.TOOLS`` order, by name and argument schema only, as the typed plan's variants
show them (the instructions carry each tool's guidance): core tools with the plan's exact argument schemas
(``plan_schema.plan_arguments`` with ``CLAUDE_CORE_ACTIONS``: short identifiers, core kinds exact and the rest named,
tagged unions as if/then, no maxLength, the script's length targets); deferred tools named with a generic object
schema and a pointer to ``angelo_agent_capabilities``, as the plan names them. Every schema has an object at its root
(``object_root``), as the Messages API takes a tool's ``input_schema``.
"""

import functools
import json

from .plan_kinds import CLAUDE_CORE_ACTIONS, DEFERRED_TOOLS
from .plan_schema import PLAN_MIN_SHARED_BYTES, SCRIPT_TARGETS, plan_arguments, without_lengths
from .schema_compaction import compact_nullable_scalars, compact_schema
from . import schema_dialects, tier0_surface
from .tagged_unions import discriminated
from .tool_guidance import described
from .tool_specs import TOOLS, TOOL_MAP, declared
from .v330_tools_registry import V330_NAMES

DEFERRED_DESCRIPTION = "Deferred: angelo_agent_capabilities family TOOLS."
# Direct-tools route promotes v3.3.0 Tier-0 query/measure/catalog tools to exact schemas
# and uses lean typed stubs for deferred/demoted tools (zero bare {"type":"object"} shells).
DIRECT_DEFERRED_TOOLS = (DEFERRED_TOOLS | tier0_surface.DEMOTED_LEGACY_TOOLS) - V330_NAMES
_STUB_DISCRIMINATORS = frozenset({
    "op", "operation", "mode", "kind", "action", "type", "family", "recipe", "target", "name", "job", "id",
})


def _one_line_desc(text, limit=92):
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    first = clean.split(". ", 1)[0]
    if 16 <= len(first) <= limit:
        return first if first.endswith(".") else first + "."
    return clean[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def _lean_deferred_stub(tool, allowed, *, max_optional=2):
    """Build a compact typed stub preserving required + discriminator/enum properties."""
    stub = schema_dialects.thin_typed_stub(tool, max_desc=48)
    schema = stub["inputSchema"]
    props = schema.get("properties") or {}
    req = list(schema.get("required") or ())
    if not props:
        out_schema = {"type": "object", "properties": {}, "additionalProperties": False}
    else:
        keep = list(req)
        extras = [k for k, v in props.items()
                  if k not in keep and isinstance(v, dict) and ("enum" in v or k in _STUB_DISCRIMINATORS)]
        extras.sort(key=lambda k: (0 if "enum" in props[k] else 1))
        keep.extend(extras[:max_optional])
        if not keep:
            keep = list(props)[:max_optional]
        out_schema = {"type": "object", "properties": {k: props[k] for k in keep}}
        if req:
            out_schema["required"] = req
        if len(keep) < len(props):
            out_schema["additionalProperties"] = True
    raw_desc = described(tool.get("description", ""), allowed)
    lead = _one_line_desc(raw_desc, limit=38) if raw_desc else tool["name"]
    if allowed is None or "angelo_agent_capabilities" in allowed:
        desc = "%s (angelo_agent_capabilities)" % lead.rstrip(".")
    else:
        desc = lead
    return {"name": tool["name"], "description": desc, "inputSchema": out_schema}


def _build_tools(allowed):
    tools = []
    for tool in declared(allowed):   # A lead's "every tool" never lists a worker's own progress tool (P1-6 L).
        name = tool["name"]
        if name in DIRECT_DEFERRED_TOOLS:
            tools.append(_lean_deferred_stub(tool, allowed))
            continue
        desc = _one_line_desc(described(tool.get("description", ""), allowed), limit=92) or name
        if name == "angelo_scene_program":
            schema = schema_dialects.slim_program_envelope(tool["inputSchema"])
            tools.append({"name": name, "description": desc, "inputSchema": object_root(schema)})
            continue
        if name == "angelo_scene_verify":
            schema = schema_dialects.slim_verify_envelope(tool["inputSchema"])
            tools.append({"name": name, "description": desc, "inputSchema": object_root(schema)})
            continue
        schema = without_lengths(plan_arguments(tool, CLAUDE_CORE_ACTIONS))
        if name == "angelo_execute_python":
            for field, target in SCRIPT_TARGETS.items():
                schema["properties"][field] = dict(schema["properties"][field], description=target)
        schema = object_root(compact_nullable_scalars(
            compact_schema(discriminated(schema), min_shared_bytes=PLAN_MIN_SHARED_BYTES)))
        tools.append({"name": name, "description": desc, "inputSchema": schema})
    return json.dumps(tools, ensure_ascii=False, sort_keys=False, separators=(",", ":"))


@functools.lru_cache(maxsize=16)
def _tools(allowed, cache_key=None):
    return _build_tools(allowed)


def clear_caches():
    """Clear bounded direct-tools schema cache (called on worker refresh and unregister)."""
    _tools.cache_clear()


def object_root(schema):
    """``schema`` with an object at its root, as the Messages API takes a tool's ``input_schema``.

    Claude Code leaves out a tool whose schema has ``oneOf``/``anyOf``/``allOf`` at its root (2.1.301: the recipe
    tool, whose arguments are one variant per recipe). Such a union becomes one object: the tag that names each
    variant (a property that is a ``const`` in every one) lists its values, a field the variants share is kept,
    and a field that differs offers each variant's form, titled with the tag values it goes with. Fields every
    variant requires stay required. ``tool_specs.validate_call`` still checks every call exactly, and a rejected
    call returns the exact schemas, so nothing becomes valid that was not. Fields the root states beside its union
    belong to every variant. A root ``allOf`` is left as it is (no tool has one); the per-tool test of
    ``test_native_claude_direct_review`` fails on it, so it cannot ship unseen.
    """
    union = schema.get("oneOf") or schema.get("anyOf")
    if not union or "allOf" in schema:
        return schema
    definitions = schema.get("$defs", {})

    def resolve(node):
        while isinstance(node, dict) and set(node) == {"$ref"} and node["$ref"].startswith("#/$defs/"):
            node = definitions[node["$ref"][len("#/$defs/"):]]
        return node
    variants = [resolve(variant) for variant in union]
    own = schema.get("properties", {})   # Fields the root states beside its union hold for every variant.
    variants = [dict(variant, properties={**own, **variant.get("properties", {})},
                     required=list(dict.fromkeys(list(schema.get("required", ())) + list(variant.get("required", ())))))
                for variant in variants]
    names = list(dict.fromkeys(name for variant in variants for name in variant.get("properties", {})))
    tag = next((name for name in names if all("const" in resolve(variant.get("properties", {}).get(name, {}))
                                               for variant in variants)), None)
    labels = [str(resolve(variant["properties"][tag])["const"]) if tag else "variant %d" % (index + 1)
              for index, variant in enumerate(variants)]
    properties = {}
    for name in names:
        if name == tag:
            properties[name] = {"enum": [resolve(variant["properties"][tag])["const"] for variant in variants]}
            continue
        forms = {}
        for label, variant in zip(labels, variants):
            if name in variant.get("properties", {}):
                forms.setdefault(json.dumps(variant["properties"][name], sort_keys=True), []).append(label)
        if len(forms) == 1:
            properties[name] = json.loads(next(iter(forms)))
        else:
            properties[name] = {"anyOf": [{"title": "%s: %s" % (tag or "for", ", ".join(owners)), "allOf": [json.loads(form)]}
                                          for form, owners in forms.items()]}
    required = [name for name in names if all(name in variant.get("required", ()) for variant in variants)]
    root = {"type": "object", "properties": properties, "required": required}
    if all(variant.get("additionalProperties") is False for variant in variants):
        root["additionalProperties"] = False
    if definitions:
        root["$defs"] = definitions
    return root


def tool_list(allowed=None):
    """The tools/list answer's tools for ``allowed`` (None: every tool): byte-identical for the same set."""
    from . import tool_specs
    allowed_key = None if allowed is None else frozenset(allowed)
    cache_key = tool_specs._catalog_cache_key() if TOOLS is tool_specs.TOOLS else None
    if cache_key is None:
        return json.loads(_build_tools(allowed_key))
    return json.loads(_tools(allowed_key, (cache_key, DIRECT_DEFERRED_TOOLS, CLAUDE_CORE_ACTIONS)))


def typed_arguments(name, arguments):
    """Decode unambiguous stringified JSON arguments on all direct tools (v3.3.0)."""
    if not isinstance(arguments, dict) or name not in TOOL_MAP:
        return arguments
    coerced, _warnings = schema_dialects.coerce_direct_arguments(name, arguments, TOOL_MAP)
    return coerced
