# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The program reference a Codex thread reads in its instructions, as TypeScript types.

Codex 0.160 runs the GPT-6 and GPT-5.6 models in *code mode* (the model
catalog's ``tool_mode: code_mode_only``): the model sees one ``exec`` tool whose
description declares every dynamic tool as a TypeScript signature, and calls
Angelo's tools from JavaScript (``await tools.angelo_scene_program({...})``).
Codex renders each declaration within a budget of about 2,000 characters; past
it, every union in the declaration becomes ``unknown`` (measured with
``tests/python/angelo_agent/codex_prompt_probe.py``, doc/angelo/gpt_launch.rst).
``angelo_scene_program`` and ``angelo_scene_verify`` exceed it, so without this
reference the model saw ``operations: Array<unknown | ...>`` and no check
shapes at all.

This module renders the partition a Claude typed plan uses (``plan_schema``:
the core and everyday action kinds and the core checks exactly, the others by
name, read on demand with ``angelo_agent_capabilities``) as compact TypeScript,
once, in the thread's byte-stable instructions. TypeScript is about a fifth of
the JSON Schema, so the reference also states ``create_object``, the ARRAY
modifier, the scene settings requests name most and the job a render starts:
each cost a lookup round in recorded sessions. It moves only where the model reads
the shapes: ``tool_specs.validate_call`` still validates every call exactly
against the original schemas, so nothing becomes usable that was not before.
The renderer is deterministic (same schemas, same bytes), so the instructions
stay a cache hit across turns and threads.
"""

import functools
import json
import re

from . import kind_notes
from .identifiers import model_facing
from .action_camera_light_spec import CAMERA_SETTINGS, LIGHT_SETTINGS, ORBIT_REFERENCE_NOTE
from .action_schema_types import POINTER
from .action_schemas import BEND_NOTE, FACE_SELECTOR, MODIFIER_SETTINGS, OPERATION_SCHEMAS
from .batch_spec import PLACEMENT_NOTE
from .plan_schema import (CODEX_REFERENCE_ACTIONS, CODEX_REFERENCE_MODIFIERS, DEFERRED_CHECKS,
                          DEFERRED_MODIFIER_CHECKS, MODIFIER_KINDS, PLAN_CORE_ACTIONS, PLAN_CORE_MODIFIERS,
                          _checks_items, _operation_items, model_schema)

from .codex_reference_ts import (
    _IDENTIFIER, _MAX_TUPLE, _is_object, _key, _literal, _object_parts,
    _render_object, _render_type, _resolve, _typescript, _union, needs_brackets, typescript,
)

_BASE_ALIAS_REFS = (POINTER, FACE_SELECTOR, MODIFIER_SETTINGS, CAMERA_SETTINGS, LIGHT_SETTINGS,
                    MODIFIER_SETTINGS.get("SUBSURF"), MODIFIER_SETTINGS.get("MIRROR"))


def _aliases_intact():
    return (POINTER is _BASE_ALIAS_REFS[0] and FACE_SELECTOR is _BASE_ALIAS_REFS[1]
            and MODIFIER_SETTINGS is _BASE_ALIAS_REFS[2] and CAMERA_SETTINGS is _BASE_ALIAS_REFS[3]
            and LIGHT_SETTINGS is _BASE_ALIAS_REFS[4]
            and MODIFIER_SETTINGS.get("SUBSURF") is _BASE_ALIAS_REFS[5]
            and MODIFIER_SETTINGS.get("MIRROR") is _BASE_ALIAS_REFS[6])


@functools.lru_cache(maxsize=2)
def _cached_reference_aliases(_epoch):
    schemas = [("Obj", POINTER),  # An object pointer: handle, $alias or {object: handle} (action_schema_types).
               ("Vec3", {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}),
               ("RGBA", {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4}),
               ("FaceSelector", FACE_SELECTOR["oneOf"][0]),
               ("SubdivisionSettings", MODIFIER_SETTINGS["SUBSURF"]),
               ("MirrorSettings", MODIFIER_SETTINGS["MIRROR"]),
               ("CameraSettings", CAMERA_SETTINGS), ("LightSettings", LIGHT_SETTINGS)]
    aliases, lines = {}, []
    for name, schema in schemas:
        body = _typescript(model_schema(schema), {}, aliases)
        aliases[body] = name
        lines.append("type " + name + "=" + body + ";")
    return tuple(aliases.items()), tuple(lines)


def _reference_aliases():
    """Declare exact repeated types locally, in dependency order.

    Bounds/defaults stay in their schema owners and the host validator. The
    registry matches the same complete type nodes that ``typescript`` renders.
    """
    fn = _cached_reference_aliases if _aliases_intact() else _cached_reference_aliases.__wrapped__
    aliases, lines = fn(0)
    return dict(aliases), list(lines)


_BASE_REF_GLOBALS = (OPERATION_SCHEMAS, tuple(OPERATION_SCHEMAS.items()), CODEX_REFERENCE_ACTIONS,
                     CODEX_REFERENCE_MODIFIERS, PLAN_CORE_ACTIONS, PLAN_CORE_MODIFIERS, DEFERRED_CHECKS,
                     DEFERRED_MODIFIER_CHECKS, _reference_aliases)


def _ref_cacheable():
    op_schemas, op_items, ref_act, ref_mod, core_act, core_mod, def_chk, def_mod, ref_fn = _BASE_REF_GLOBALS
    return (OPERATION_SCHEMAS is op_schemas and len(OPERATION_SCHEMAS) == len(op_items)
            and all(OPERATION_SCHEMAS.get(k) is v for k, v in op_items)
            and CODEX_REFERENCE_ACTIONS == ref_act and CODEX_REFERENCE_MODIFIERS == ref_mod
            and PLAN_CORE_ACTIONS == core_act and PLAN_CORE_MODIFIERS == core_mod
            and DEFERRED_CHECKS == def_chk and DEFERRED_MODIFIER_CHECKS == def_mod
            and _reference_aliases is ref_fn and _aliases_intact())


# The scene settings requests name (render, sampling, colour, frames, camera); validated against the allow-list.
SCENE_PATHS = ("render.engine", "render.resolution_x", "render.resolution_y", "render.resolution_percentage",
               "render.fps", "render.film_transparent", "render.use_motion_blur", "eevee.taa_render_samples",
               "eevee.use_raytracing", "cycles.samples", "cycles.use_denoising", "view_settings.view_transform",
               "frame_start", "frame_end", "camera")
JOB_TOOL = "angelo_job_start"


def _deferred_lines():
    checks = list(DEFERRED_CHECKS) + ["modifier:" + kind for kind in DEFERRED_MODIFIER_CHECKS]
    actions = [kind for kind in OPERATION_SCHEMAS if kind not in CODEX_REFERENCE_ACTIONS]
    return ("Other action kinds (angelo_agent_capabilities {family:\"ACTIONS\",names:[...]}): "
            + ",".join(actions) + ".\nOther check kinds ({family:\"CHECKS\"}): " + ",".join(checks) + ".")


def _scene_lines(aliases=None):
    """Scene settings by path, and the job tool's arguments when this build has jobs (job_spec)."""
    from .tool_specs import TOOL_MAP
    lines = [scene_settings_line()]
    if JOB_TOOL in TOOL_MAP:
        lines.append(job_arguments(aliases))
    return lines


def scene_settings_line():
    """The scene settings' property paths; Claude's text states the same line (claude_text)."""
    return ("Scene settings are property_set values with no target: " + ", ".join(SCENE_PATHS).replace(
        "render.engine", 'render.engine ("BLENDER_EEVEE", "CYCLES", "ANGELO_UNREAL")', 1)
        + " (a camera handle or $alias); others: angelo_scene_settings.")


def job_arguments(aliases=None):
    """The job tool's arguments in the reference's notation; Claude's text states the same line (claude_text)."""
    from .tool_specs import TOOL_MAP
    schema = model_schema(TOOL_MAP[JOB_TOOL]["inputSchema"])
    # The job family's output rule (job_spec, JOB_GUIDANCE): never overwritten, a taken name gets the next free one.
    return ("%s arguments (output: workspace-relative; taken gets next free name; runs after turn): %s."
            % (JOB_TOOL, _typescript(schema, schema.get("$defs", {}), aliases)))


def _used_declarations(declarations, body):
    """The alias declarations ``body`` uses, directly or through a later kept alias; order kept."""
    text, kept = "\n".join(body), []
    for line in reversed(declarations):
        name = line[len("type "):line.index("=")]
        if re.search(r"\b%s\b" % re.escape(name), text):
            kept.insert(0, line)
            text += "\n" + line
    return kept


def response_format_kinds():
    """The reference's action kinds a plan thread's response format states exactly, as completely as the reference.

    The modifier kinds are left out while the reference names more modifier
    types exactly (ARRAY) than the response format does.
    """
    wider = set(CODEX_REFERENCE_MODIFIERS) != set(PLAN_CORE_MODIFIERS)
    return tuple(kind for kind in CODEX_REFERENCE_ACTIONS
                 if kind in PLAN_CORE_ACTIONS and not (wider and kind in MODIFIER_KINDS))


def _build_checks_reference(short_identifiers, skip_declarations):
    project = (lambda schema: model_schema(model_facing(schema))) if short_identifiers else model_schema
    checks = [variant for variant in project(_checks_items())["oneOf"] if "const" in variant["properties"]["kind"]
              and "enum" not in variant["properties"].get("type", {})]
    aliases, declarations = _reference_aliases()
    body = ["type Check=" + _typescript({"oneOf": checks}, {}, aliases).replace('target:string', 'target:Target') + ";",
            _deferred_lines().split("\n")[1]]
    target = "o<n> handle or $alias" if short_identifiers else "object handle or $alias"
    used = [line for line in _used_declarations(declarations, body) if line not in skip_declarations]
    return "\n".join(["Program reference (angelo_scene_verify checks; Target = %s):" % target] + used + body)


@functools.lru_cache(maxsize=16)
def _checks_reference_cached(short_identifiers, skip_key):
    return _build_checks_reference(short_identifiers, skip_key)


def checks_reference(short_identifiers=True, *, skip_declarations=()):
    """The reference a thread with the verifier but no program tool reads (a read-only collaborator): the exact core
    checks and the other check kinds by name, which angelo_scene_verify's declaration points at."""
    skip_key = frozenset(skip_declarations)
    if _ref_cacheable():
        return _checks_reference_cached(bool(short_identifiers), skip_key)
    return _build_checks_reference(short_identifiers, skip_key)


def _build_program_reference(short_identifiers, plan, include_scene_lines, skip_declarations):
    project = (lambda schema: model_schema(model_facing(schema))) if short_identifiers else model_schema
    stated = response_format_kinds() if plan else ()
    items = _operation_items(CODEX_REFERENCE_ACTIONS, CODEX_REFERENCE_MODIFIERS)
    operations = [variant for variant in project(items)["oneOf"]
                  if variant["properties"]["kind"].get("const") in CODEX_REFERENCE_ACTIONS
                  and variant["properties"]["kind"].get("const") not in stated]
    for variant in operations:  # A target that can only be null is not written (scene_binding.TARGETLESS_KINDS).
        if variant["properties"].get("target") == {"type": "null"}:
            del variant["properties"]["target"]
    checks = [variant for variant in project(_checks_items())["oneOf"] if "const" in variant["properties"]["kind"]
              and "enum" not in variant["properties"].get("type", {})]
    lines = ["Program reference (angelo_scene_program operations and expected_checks, angelo_scene_verify checks; "
             "Target = o<n> handle or $alias):" if short_identifiers else
             "Program reference (angelo_scene_program operations and expected_checks, angelo_scene_verify checks; "
             "Target = object handle or $alias):"]
    if plan:
        lines[0] = lines[0][:-1] + (". Response format states %s & expected_checks; other exact Op kinds:"
                                    % ", ".join(stated))
    aliases, declarations = _reference_aliases()
    body = ["type Op=" + _typescript({"oneOf": operations}, {}, aliases).replace('target:string', 'target:Target')
            .replace('target?:string', 'target?:Target') + ";"]
    if not plan:
        body += ["type Check=" + _typescript({"oneOf": checks}, {}, aliases).replace('target:string', 'target:Target') + ";"]
    if "batch" in CODEX_REFERENCE_ACTIONS:  # What batch's TypeScript cannot say (batch_spec).
        body.append(PLACEMENT_NOTE)
    if "light_create" in CODEX_REFERENCE_ACTIONS:  # When to use orbit, and what it means: TypeScript drops descriptions.
        body.append(ORBIT_REFERENCE_NOTE)
    if "mesh_bend" in CODEX_REFERENCE_ACTIONS:  # What its numbers mean: the bow, its ends and the object's scale.
        body.append(BEND_NOTE)
    # Which fields each mode of a flat-schema kind takes (kind_notes.MODE_FIELDS), once per statement.
    body += list(dict.fromkeys(kind_notes.mode_statement(kind) for kind in CODEX_REFERENCE_ACTIONS
                               if kind in kind_notes.MODE_FIELDS))
    body.append(_deferred_lines())
    body.append(
        "Tier-0 read/catalog tools: angelo_query (batched SUMMARY/SEARCH/OBJECT/RNA/NODE_TYPE/BLEND/VERIFY), "
        "angelo_measure (BOUNDS/DISTANCE/GAP/CONTACT/RAYCAST/MANIFOLD/AREA/VOLUME/UV/ALL_PAIRS), "
        "angelo_action_catalog_search (scope=ACTION|TOOL|NODE_TYPE, family_index=true)."
    )
    body.append(
        "Canonical v3.3.0 action families: mesh_from_data, mesh_profile, mesh_heightfield, mesh_parametric, "
        "repeat, generate, scene_assemble, node_graph_patch, bone_constraint_manage, skin_bind, weights_op, "
        "driver_set, keyframes_set, material_pbr_setup, modifier_input_set, scene_hygiene_ops, operator_run."
    )
    if include_scene_lines:
        body += _scene_lines(aliases)
    decls = _used_declarations(declarations, body) if plan or not include_scene_lines else declarations
    if skip_declarations:
        decls = [line for line in decls if line not in skip_declarations]
    return "\n".join(lines + decls + body)


@functools.lru_cache(maxsize=32)
def _program_reference_cached(short_identifiers, plan, include_scene_lines, skip_key, catalog_key):
    return _build_program_reference(short_identifiers, plan, include_scene_lines, skip_key)


def program_reference(short_identifiers=True, plan=False, *, include_scene_lines=True, skip_declarations=()):
    """The instructions block: core operations and checks as TypeScript, the rest by name.

    ``short_identifiers``: the model-facing projection a short-identifier
    context reads (inferred bindings optional), as in Claude's plan schema.
    ``plan``: a typed-plan thread, whose strict response format
    (``codex_plan.output_schema``) already states the plan's core action kinds
    and every core check exactly. The reference then names those instead of
    stating them a second time in every request (doc/angelo/performance.rst,
    "Fixed opening of a new chat"), and declares only the aliases it uses.
    """
    skip_key = frozenset(skip_declarations)
    if _ref_cacheable():
        from . import tool_specs
        catalog_key = tool_specs._catalog_cache_key()
        if catalog_key is not None:
            return _program_reference_cached(bool(short_identifiers), bool(plan), bool(include_scene_lines),
                                             skip_key, catalog_key)
    return _build_program_reference(short_identifiers, plan, include_scene_lines, skip_key)


def _core_tool_signatures(allowed=None, *, short_identifiers=True, deferred_tools=None):
    """``(signatures, deferred_names, alias_decls)`` for core Angelo tools as compact TypeScript."""
    from .identifiers import INFERRED_FIELDS
    from .plan_schema import DEFERRED_TOOLS
    from .tool_specs import CODEX_REFERENCED_ITEMS, declared
    deferred_set = DEFERRED_TOOLS if deferred_tools is None else deferred_tools
    aliases, declarations = _reference_aliases()
    signatures, deferred = [], []
    for tool in declared(allowed):
        name = tool["name"]
        if name in deferred_set:
            deferred.append(name)
            continue
        if name in CODEX_REFERENCED_ITEMS:
            raw = tool["inputSchema"]
            referenced = CODEX_REFERENCED_ITEMS[name]
            stripped = dict(raw, properties={k: v for k, v in raw.get("properties", {}).items() if k not in referenced})
            if "required" in stripped:
                stripped["required"] = [k for k in stripped["required"] if k not in referenced]
            projected = model_schema(model_facing(stripped, INFERRED_FIELDS.get(name, ())) if short_identifiers else stripped)
            inferred = set(INFERRED_FIELDS.get(name, ())) if short_identifiers else set()
            required = set(raw.get("required", ())) - inferred
            defs = projected.get("$defs", {})
            parts = []
            for key in raw.get("properties", {}):
                opt = "" if key in required else "?"
                ts_type = "%s[]" % referenced[key] if key in referenced else _typescript(projected["properties"][key], defs, aliases)
                parts.append("%s%s:%s;" % (key, opt, ts_type))
            sig = "{%s}" % "".join(parts)
        else:
            schema = (model_facing(tool["inputSchema"], INFERRED_FIELDS.get(name, ()))
                      if short_identifiers else tool["inputSchema"])
            schema = model_schema(schema)
            sig = _typescript(schema, schema.get("$defs", {}), aliases)
        signatures.append((name, sig))
    return signatures, deferred, declarations


def _worker_shared_tools():
    """Tools offered to both a lead chat and its workers (``parallel_access``): keeping their signatures ahead of
    lead/worker-only tools lets Claude workers share the lead's prompt cache prefix byte for byte."""
    from .remote_executor import local_tools, worker_tools
    from .worker_spec import PART_NAMES, WORKER_NAMES
    reads, edits = worker_tools()
    return (reads | edits | local_tools()) - WORKER_NAMES - PART_NAMES


def _script_targets_note():
    from .plan_schema import SCRIPT_TARGETS
    return "angelo_execute_python: " + "; ".join("%s: %s" % (k, v) for k, v in SCRIPT_TARGETS.items()) + "."


def _compact_tool_list(names):
    """Compact repeated ``angelo_<family>_`` prefixes via brace groups without dropping any tool name."""
    groups = {}
    order = []
    for name in names:
        parts = name.split("_")
        # Group multi-member families sharing angelo_<fam>_ (or angelo_rig_hand_ etc. via longest shared prefix).
        key = "_".join(parts[:2]) + "_" if len(parts) >= 3 and parts[0] == "angelo" else None
        if key is None:
            order.append((None, name))
        else:
            if key not in groups:
                groups[key] = []
                order.append((key, None))
            groups[key].append(name)
    out = []
    for key, single in order:
        if key is None:
            out.append(single)
            continue
        members = groups[key]
        if len(members) == 1:
            out.append(members[0])
            continue
        # Extend prefix to longest common underscore-delimited prefix among members (e.g. angelo_rig_hand_).
        prefix = members[0]
        for member in members[1:]:
            while not member.startswith(prefix):
                prefix = prefix[:-1]
        cut = prefix.rfind("_")
        prefix = prefix[:cut + 1] if cut >= 0 else key
        suffixes = [member[len(prefix):] for member in members]
        out.append("%s{%s}" % (prefix, ",".join(suffixes)))
    return ",".join(out)


def lean_tool_reference(allowed=None, *, short_identifiers=True, include_scene_lines=False, split_tail=False):
    """Compact TypeScript signatures for core tools, core program operations and checks (``ANGELO_LEAN_PLAN_SCHEMA``).

    ``include_scene_lines`` defaults to False for Claude sessions because ``claude_text`` already states
    ``scene_settings_line()`` and ``job_arguments()`` once in the shared base/tail. With ``split_tail=True``,
    returns ``(shared, tail)`` where ``shared`` contains only tools both a lead and its workers share and
    ``tail`` contains lead-only or worker-only tool signatures/names placed after ``claude_tail``.
    """
    signatures, deferred, declarations = _core_tool_signatures(allowed, short_identifiers=short_identifiers)
    shared_set = _worker_shared_tools() if split_tail else None
    shared_sigs = [(n, s) for n, s in signatures if shared_set is None or n in shared_set]
    tail_sigs = [] if shared_set is None else [(n, s) for n, s in signatures if n not in shared_set]
    shared_def = [n for n in deferred if shared_set is None or n in shared_set]
    tail_def = [] if shared_set is None else [n for n in deferred if n not in shared_set]
    shared_body = ["type %s=%s;" % (name, sig) for name, sig in shared_sigs]
    shared_decls = _used_declarations(declarations, shared_body)
    lines = ["Core tool argument signatures:"]
    lines.extend(shared_decls)
    lines.extend(shared_body)
    shared_names = {name for name, _sig in shared_sigs}
    if "angelo_apply_recipe" in shared_names:
        from .action_recipes import APPLY_SCALE_NOTE
        lines.append("angelo_apply_recipe (bevel-and-shade): " + APPLY_SCALE_NOTE)
    if "angelo_view" in shared_names:
        from .view_spec import VIEWS_NOTE
        lines.append("angelo_view views: " + VIEWS_NOTE)
    if "angelo_scene_program" in shared_names:
        from .action_schemas import SETTINGS_NOTE
        lines.append("Program settings: " + SETTINGS_NOTE)
        lines.append("Anime: anime_*.")
        lines.append("v2.5: garment_*, deformable_*, wrinkle_*, takes, light_*, pose, volume.")
    if "angelo_execute_python" in shared_names:
        lines.append(_script_targets_note())
    if shared_def:
        lines.append("Deferred tools (angelo_agent_capabilities {family:\"TOOLS\"}): "
                     + _compact_tool_list(shared_def) + ".")
    ref_text = ""
    if any(name == "angelo_scene_program" for name, _sig in signatures):
        ref_text = program_reference(short_identifiers=short_identifiers, plan=False,
                                     include_scene_lines=include_scene_lines, skip_declarations=set(shared_decls))
    elif any(name == "angelo_scene_verify" for name, _sig in signatures):
        ref_text = checks_reference(short_identifiers=short_identifiers, skip_declarations=set(shared_decls))
    if ref_text:
        lines.append(ref_text)
    shared_text = "\n".join(lines)
    if not split_tail:
        return shared_text
    emitted = set(shared_decls) | {line for line in ref_text.splitlines() if line in declarations}
    tail_body = ["type %s=%s;" % (name, sig) for name, sig in tail_sigs]
    tail_decls = [line for line in _used_declarations(declarations, tail_body) if line not in emitted]
    tail_lines = tail_decls + tail_body
    if any(name == "angelo_execute_python" for name, _sig in tail_sigs):
        tail_lines.append(_script_targets_note())
    if tail_def:
        tail_lines.append("More deferred tools ({family:\"TOOLS\"}): " + _compact_tool_list(tail_def) + ".")
    return shared_text, "\n".join(tail_lines)


def _build_code_mode_declarations(allowed, short_identifiers, include_scene_lines=False):
    from .plan_schema import DEFERRED_TOOLS
    from .v330_tools_registry import V330_NAMES
    signatures, deferred, declarations = _core_tool_signatures(
        allowed, short_identifiers=short_identifiers, deferred_tools=DEFERRED_TOOLS - V330_NAMES,
    )
    used_decls = _used_declarations(declarations, [sig for _name, sig in signatures])
    helper_decls = []
    if signatures or deferred:
        helper_decls.append("type R=Promise<unknown>;")
    if deferred:
        helper_decls.append("type A=Record<string,unknown>;")
    lines = ["```ts"] + used_decls + helper_decls + ["declare const tools:{"]
    for name, sig in signatures:
        lines.append("%s(args:%s):R;" % (name, sig))
    for name in deferred:
        lines.append("more__%s(args:A):R;" % name)
    lines.append("};")
    lines.append("```")
    if any(name == "angelo_execute_python" for name, _sig in signatures):
        lines.append(_script_targets_note())
    if any(name == "angelo_scene_program" for name, _sig in signatures):
        lines.append(program_reference(short_identifiers=short_identifiers, plan=False,
                                       include_scene_lines=include_scene_lines, skip_declarations=set(used_decls)))
    elif any(name == "angelo_scene_verify" for name, _sig in signatures):
        lines.append(checks_reference(short_identifiers=short_identifiers, skip_declarations=set(used_decls)))
    return "\n".join(lines)


@functools.lru_cache(maxsize=16)
def _code_mode_declarations_cached(allowed_key, short_identifiers, include_scene_lines, decls_key):
    return _build_code_mode_declarations(allowed_key, short_identifiers, include_scene_lines)


def code_mode_declarations(allowed=None, *, short_identifiers=True, include_scene_lines=False):
    """Compact TypeScript ``declare const tools`` block for ``codex-rs`` ``thread/start.codeModeDeclarations``.

    ``include_scene_lines`` defaults to False because ``codex_instructions()`` states ``scene_settings_line()``
    and ``job_arguments()`` once in the thread's instructions; standalone callers may pass True.
    """
    allowed_key = None if allowed is None else frozenset(allowed)
    if _ref_cacheable():
        from . import identifiers as _ids, plan_schema as _ps, tool_specs, v330_tools_registry as _v330
        catalog_key = tool_specs._catalog_cache_key()
        if catalog_key is not None:
            decls_key = (catalog_key, _ps.DEFERRED_TOOLS - _v330.V330_NAMES,
                         tuple(sorted((k, tuple(v)) for k, v in _ids.INFERRED_FIELDS.items())))
            return _code_mode_declarations_cached(allowed_key, bool(short_identifiers),
                                                  bool(include_scene_lines), decls_key)
    return _build_code_mode_declarations(allowed_key, short_identifiers, include_scene_lines)


def clear_caches():
    """Clear bounded TypeScript reference caches (called on add-on unregister)."""
    _cached_reference_aliases.cache_clear()
    _checks_reference_cached.cache_clear()
    _program_reference_cached.cache_clear()
    _code_mode_declarations_cached.cache_clear()
