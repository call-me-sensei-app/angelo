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


def _build_codex_tools(allowed, short_identifiers, defer):
    from .action_recipes import APPLY_TOOL, parameter_ranges
    from .tool_guidance import described
    from .identifiers import INFERRED_FIELDS, model_facing
    from .plan_schema import DEFERRED_TOOLS, codex_arguments, plan_arguments
    core, deferred = [], []
    from . import tool_specs as _ts
    for tool in _ts.declared(allowed):
        name = tool["name"]
        if not (defer and name in DEFERRED_TOOLS):
            tool = _ts.declared_form(tool)  # Declared on every turn (flow_tool_spec.declared_form).
        if name in CODEX_REFERENCED_ITEMS:
            if defer:
                # Replace massive item unions BEFORE model_facing so we never project 270+ KB only to discard it.
                schema = _referenced_items(tool["inputSchema"], CODEX_REFERENCED_ITEMS[name])
                if short_identifiers:
                    schema = model_facing(schema, INFERRED_FIELDS.get(name, ()))
            else:
                # The same deferred kinds and checks as voice threads and Claude's plan
                # (the instructions' CODEX_DEFERRED_GUIDANCE), not every exact kind.
                schema = plan_arguments(tool) if short_identifiers else codex_arguments(tool)
        else:
            schema = (model_facing(tool["inputSchema"], INFERRED_FIELDS.get(name, ()))
                      if short_identifiers else tool["inputSchema"])
        description = described(tool["description"], allowed)   # Never a tool this thread lacks (tool_guidance).
        if name == APPLY_TOOL:
            description += " " + parameter_ranges()  # Code mode's declarations show no bounds.
        spec = {"type": "function", "name": name, "description": description,
                "inputSchema": _ts._compact_tool_schema(schema)}
        if defer and name in DEFERRED_TOOLS:
            deferred.append(dict(spec, deferLoading=True))
        else:
            core.append(spec)
    if deferred:
        team = ", the team library and IPs" if any(t["name"] in _ts.TEAM_NAMES for t in deferred) else ""
        jobs = "background render/bake/export jobs, " if any(t["name"] in _ts.JOB_NAMES for t in deferred) else ""
        library = "the Angelo Library, " if any(t["name"] in _ts.LIBRARY_NAMES for t in deferred) else ""
        core.append({"type": "namespace", "name": CODEX_DEFERRED_NAMESPACE, "tools": deferred,
                     "description": "More Angelo tools, loaded on demand: sculpt, hand rigging, Media Studio, "
                                    "%sGeneration Flows%s, %smemory updates and recipe expansion." % (library, team, jobs)})
    return core


@functools.lru_cache(maxsize=32)
def _codex_tools_json(allowed_key, short_identifiers, defer, cache_key):
    return json.dumps(_build_codex_tools(allowed_key, short_identifiers, defer), ensure_ascii=False, separators=(",", ":"))


def _codex_cache_key():
    from . import identifiers as _ids, plan_schema as _ps, tool_specs as _ts
    base = _ts._catalog_cache_key()
    if base is None:
        return None
    return (base, _ps.DEFERRED_TOOLS, tuple(sorted((k, tuple(v)) for k, v in _ids.INFERRED_FIELDS.items())))


def codex_tools(allowed=None, *, short_identifiers=False, defer=True):
    """A Codex chat thread's dynamic tools (doc/angelo/gpt_launch.rst).

    ``short_identifiers``: inferred bindings optional and short identifier
    forms, as in Claude's plan (identifiers.model_facing). ``defer``: the
    plan's deferred families load on demand and program items are declared by
    kind only (CODEX_REFERENCED_ITEMS), both on OpenAI connections only, whose
    models run in code mode; other (function-calling) connections declare
    those tools with the plan's exact core kinds and deferred kinds by name
    (plan_schema.codex_arguments). The recipe tool's description lists its
    parameter ranges. validate_call still checks every call exactly against
    TOOLS.
    """
    allowed_key = None if allowed is None else frozenset(allowed)
    cache_key = _codex_cache_key()
    if cache_key is None:
        return _build_codex_tools(allowed_key, bool(short_identifiers), bool(defer))
    return json.loads(_codex_tools_json(allowed_key, bool(short_identifiers), bool(defer), cache_key))


