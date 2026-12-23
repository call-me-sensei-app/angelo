# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Codex chat thread tool declaration projection and bounded caching."""

import functools
import json

# Codex threads on OpenAI defer these families with Codex's own deferLoading
# (a namespace is required); code mode exposes them as tools.more__<name>.
CODEX_DEFERRED_NAMESPACE = "more"


# Array fields whose items Codex's code-mode declaration cannot show: past
# about 2,000 characters a declaration turns every union into ``unknown``. On
# OpenAI connections their items are declared by kind only, pointing at the
# "Program reference" in the thread's instructions (codex_reference).
CODEX_REFERENCED_ITEMS = {"angelo_scene_program": {"operations": "Op", "expected_checks": "Check"},
                          "angelo_scene_verify": {"checks": "Check"}}


def _referenced_items(schema, fields):
    schema = dict(schema, properties=dict(schema["properties"]))
    for field, name in fields.items():
        # Codex shows a field's description as a comment, never an item's.
        original = schema["properties"][field]
        note = "Items: %s from the Program reference in your instructions." % name
        schema["properties"][field] = dict(original, description=(original.get("description", "") + " " + note).strip(),
                                           items={"type": "object", "properties": {"kind": {"type": "string"}},
                                                  "required": ["kind"]})
    return schema


def _build_codex_tools(allowed, short_identifiers, defer, gemini_safe=False):
    from .action_recipes import APPLY_TOOL, parameter_ranges
    from .tool_guidance import described
    from .identifiers import INFERRED_FIELDS, model_facing
    from .plan_schema import DEFERRED_TOOLS, codex_arguments, plan_arguments
    from .v330_tools_registry import V330_NAMES
    from . import schema_dialects
    direct_deferred = DEFERRED_TOOLS - V330_NAMES
    core, deferred = [], []
    from . import tool_specs as _ts
    for tool in _ts.declared(allowed):
        name = tool["name"]
        if not (defer and name in direct_deferred):
            tool = _ts.declared_form(tool)  # Declared on every turn (flow_tool_spec.declared_form).
        if name in CODEX_REFERENCED_ITEMS:
            if gemini_safe:
                # Slim envelope avoids 95.5 KB Gemini API bloat while validate_call checks exact kinds.
                schema = (schema_dialects.slim_program_envelope(tool["inputSchema"])
                          if name == "angelo_scene_program"
                          else schema_dialects.slim_verify_envelope(tool["inputSchema"]))
                if short_identifiers:
                    schema = model_facing(schema, INFERRED_FIELDS.get(name, ()))
            elif defer:
                # Replace massive item unions BEFORE model_facing so we never project 270+ KB only to discard it.
                schema = _referenced_items(tool["inputSchema"], CODEX_REFERENCED_ITEMS[name])
                if short_identifiers:
                    schema = model_facing(schema, INFERRED_FIELDS.get(name, ()))
            else:
                schema = plan_arguments(tool) if short_identifiers else codex_arguments(tool)
        else:
            schema = (model_facing(tool["inputSchema"], INFERRED_FIELDS.get(name, ()))
                      if short_identifiers else tool["inputSchema"])
        description = described(tool["description"], allowed)   # Never a tool this thread lacks (tool_guidance).
        if name == APPLY_TOOL:
            description += " " + parameter_ranges()  # Code mode's declarations show no bounds.
        if gemini_safe and name in direct_deferred:
            stub = schema_dialects.thin_typed_stub(tool)
            spec = {"type": "function", "name": name, "description": described(stub["description"], allowed) or name,
                    "inputSchema": schema_dialects.gemini_safe_schema(stub["inputSchema"])}
            core.append(spec)
            continue
        if defer and name in direct_deferred:
            stub = schema_dialects.thin_typed_stub(dict(tool, inputSchema=schema), max_desc=80)
            desc = described(stub["description"], allowed) or described(description, allowed)[:80] or name
            deferred.append({"type": "function", "name": name, "description": desc,
                             "inputSchema": stub["inputSchema"], "deferLoading": True})
            continue
        out_schema = (schema_dialects.gemini_safe_schema(schema) if gemini_safe
                      else _ts._compact_tool_schema(schema))
        spec = {"type": "function", "name": name, "description": description, "inputSchema": out_schema}
        core.append(spec)
    if deferred:
        team = ", the team library and IPs" if any(t["name"] in _ts.TEAM_NAMES for t in deferred) else ""
        jobs = "background render/bake/export jobs, " if any(t["name"] in _ts.JOB_NAMES for t in deferred) else ""
        library = "the Angelo Library, " if any(t["name"] in _ts.LIBRARY_NAMES for t in deferred) else ""
        core.append({"type": "namespace", "name": CODEX_DEFERRED_NAMESPACE, "tools": deferred,
                     "description": "More Angelo tools, loaded on demand: sculpt, hand rigging, Media Studio, "
                                    "%sGeneration Flows%s, %smemory updates and recipes." % (library, team, jobs)})
    return core


@functools.lru_cache(maxsize=32)
def _codex_tools_json(allowed_key, short_identifiers, defer, gemini_safe, cache_key):
    return json.dumps(_build_codex_tools(allowed_key, short_identifiers, defer, gemini_safe=gemini_safe),
                      ensure_ascii=False, separators=(",", ":"))


def _codex_cache_key():
    from . import identifiers as _ids, plan_schema as _ps, tool_specs as _ts, v330_tools_registry as _v330
    base = _ts._catalog_cache_key()
    if base is None:
        return None
    return (base, _ps.DEFERRED_TOOLS - _v330.V330_NAMES, tuple(sorted((k, tuple(v)) for k, v in _ids.INFERRED_FIELDS.items())))


def codex_tools(allowed=None, *, short_identifiers=False, defer=True, gemini_safe=False):
    """A Codex chat thread's dynamic tools (doc/angelo/gpt_launch.rst).

    ``gemini_safe`` applies conservative Gemini v1beta schema sanitization and
    slim program/deferred envelopes for ``gemini_api`` (cutting declarations
    from ~95.5 KB to ~16 KB). ``validate_call`` still checks every call strictly.
    """
    allowed_key = None if allowed is None else frozenset(allowed)
    cache_key = _codex_cache_key()
    if cache_key is None:
        return _build_codex_tools(allowed_key, bool(short_identifiers), bool(defer), gemini_safe=bool(gemini_safe))
    return json.loads(_codex_tools_json(allowed_key, bool(short_identifiers), bool(defer), bool(gemini_safe), cache_key))


