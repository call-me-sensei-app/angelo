# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host rejection prompts and exact correction schemas for deferred or invalid plans."""

import json

class PlanRejected(ValueError):
    """The host rejected a typed plan before any operation ran, after its correction rounds."""


def _correction_schemas(operations, core=None, modifiers=None):
    """Exact feedback for deferred references and invalid parameters, never execution authority."""
    from . import plan_schema as _ps
    from .action_catalog import catalog
    core = _ps.PLAN_CORE_ACTIONS if core is None else core
    modifiers = _ps.PLAN_CORE_MODIFIERS if modifiers is None else modifiers
    bounded = []
    # Match the existing plan (64), program (32) and authored-check (32) limits, even for malformed input.
    for operation in operations[:64] if isinstance(operations, list) else ():
        if not isinstance(operation, dict) or not isinstance(operation.get("tool"), str):
            continue
        arguments = operation.get("arguments")
        fields = {key: arguments[key][:_ps.MAX_OPERATIONS] for key in ("operations", "checks", "expected_checks")
                  if isinstance(arguments, dict) and isinstance(arguments.get(key), list)}
        bounded.append({"tool": operation["tool"], "arguments": fields})
    references = _ps.deferred_references(bounded, core, modifiers)
    actions, submitted_types = set(references.get("ACTIONS", ())), {}
    for operation in bounded:
        if operation["tool"] != "angelo_scene_program":
            continue
        for item in operation["arguments"].get("operations", ()):
            if not isinstance(item, dict) or not isinstance(item.get("kind"), str):
                continue
            kind, parameters = item["kind"], item.get("parameters")
            if kind not in _ps.ACTION_SCHEMAS:
                continue
            if kind in _ps.MODIFIER_KINDS:
                subtype = parameters.get("type") if isinstance(parameters, dict) else None
                if not isinstance(subtype, str) or subtype not in _ps.MODIFIER_SETTINGS:
                    submitted_types[kind] = None  # Unknown/missing type needs the complete fallback schema.
                elif submitted_types.setdefault(kind, set()) is not None:
                    submitted_types[kind].add(subtype)
            try:
                _ps._validate(parameters, _ps.ACTION_SCHEMAS[kind], "operation.parameters")
            except (ValueError, TypeError, RecursionError):
                actions.add(kind)
    schemas = {family: _ps.lookup(family, names) for family, names in references.items() if family != "ACTIONS"}
    if actions:
        entries = []
        for kind in sorted(actions)[:_ps.MAX_LOOKUP_NAMES]:
            schema, selected = _ps.ACTION_SCHEMAS[kind], submitted_types.get(kind)
            if selected:
                variants = [variant for variant in schema["oneOf"]
                            if variant["properties"]["type"].get("const") in selected]
                schema = variants[0] if len(variants) == 1 else {"oneOf": variants}
            entries.append(dict(catalog(kind), parameters=_ps._exact(schema)))
        schemas["ACTIONS"] = {"actions": entries}
    return schemas


def deferred_schemas(name, arguments, core=None):
    """Exact correction schemas for one rejected call ({} if none); ``core``: the kinds its model reads exactly."""
    return _correction_schemas([{"tool": name, "arguments": arguments}], core)

def rejection_prompt(problems, operations, core=None, modifiers=None):
    """The next round's prompt after the host rejected a plan before running it."""
    schemas = _correction_schemas(operations, core, modifiers)
    text = ("The host rejected your last plan before running any of its operations; nothing changed. "
            "Fix these problems and submit a corrected plan:\n" + "\n".join(problems))
    if schemas:
        text += ("\nExact schemas of deferred references and invalid action parameters "
                 "(these, not the generic plan variants, are what the host validates):\n"
                 + json.dumps(schemas, separators=(",", ":")))
    return text


def staged_rejection_prompt(problem, operations, core=None, modifiers=None):
    """The next round's prompt after a plan stopped before any live change (on its stage or at dispatch)."""
    from . import plan_schema as _ps
    core = _ps.PLAN_CORE_ACTIONS if core is None else core
    modifiers = _ps.PLAN_CORE_MODIFIERS if modifiers is None else modifiers
    text = ("The host stopped your last plan before it changed the scene; nothing changed. Fix this and "
            "submit a corrected plan (it is approved again):\n" + problem)
    schemas = {family: _ps.lookup(family, names)
               for family, names in _ps.deferred_references(operations, core, modifiers).items()}
    if schemas:
        text += ("\nExact schemas of the deferred tools, action kinds and checks it used:\n"
                 + json.dumps(schemas, separators=(",", ":")))
    return text
