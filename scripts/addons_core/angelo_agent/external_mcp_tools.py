# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a connected MCP app is offered: direct Angelo tools, parallel part workers, and agent tools.

Since 2.4.0 a connected MCP app can call Angelo's typed 3D tools directly (zero inner LLM loop,
same approvals, Undo, snapshots, confinement and verified read-backs as Angelo's own agent),
run isolated parallel part workers (``angelo_part_*``) so external subagents can edit separate
parts concurrently and merge them in one Undo step, open ``.blend`` files in ``background`` or
``hidden`` mode, OR delegate open-ended tasks to Angelo's built-in 3D agent (``angelo_send``,
``angelo_status``, ``angelo_read``); doc/angelo/external_mcp.rst.

``TOOLSET_VERSION`` is unchanged. The instructions start with ``Angelo (Hyperbond Studio) is a 3D app``
and name the Blender release (``prompt_registry.json``).
"""

import copy
import json
import os

from .blender_release import RELEASE
from . import agent_discovery_guides, mcp_tool_routing
from .external_mcp_visibility import VISIBILITY_TOOLS
from .worker_script import SCRIPT

MAX_AGENT_WAIT = 50   # external_service.MAX_AGENT_WAIT: one read never outlasts an MCP client's tool timeout.
MCP_MODES = frozenset({"headless", "compact", "deferred", "full"})
CATALOG_TOOL_NAME = "angelo_action_catalog_search"
CALL_TOOL_NAME = mcp_tool_routing.CALL_TOOL_NAME

INSTRUCTIONS = """Angelo (Hyperbond Studio) is a 3D app built on Blender %s with both direct typed 3D tools and its own AI \
agent. This is Angelo's own MCP server.
%s
%s
Direct tools: read scene/object/RNA/NODE_TYPE/.blend state with angelo_query, measure evaluated 3D bounds/distances/gaps/contacts/raycasts \
with angelo_measure, judge visuals with angelo_view, and edit with angelo_scene_program (mesh_from_data, mesh_profile, mesh_heightfield, \
mesh_parametric, repeat, generate, scene_assemble, node_graph_patch, bone_constraint_manage, skin_bind, weights_op, driver_set, keyframes_set, \
scene_hygiene_ops, operator_run). Short o<n> handles and inferred bindings work across calls; discover actions/tools/node types/features via \
angelo_action_catalog_search (scope=ACTION|TOOL|NODE_TYPE|FEATURE, family_index=true) or angelo_agent_capabilities (family=FEATURES|TOOLS|ACTIONS|CHECKS|RECIPES); run/cancel long jobs via \
angelo_job_start / angelo_job_cancel; manage PREVIEW runs via angelo_inspect_preview / angelo_accept_preview / angelo_discard_preview; \
call angelo_blender_api before writing angelo_execute_python (which includes the transactional angelo.run/query/measure shim).
Parallel parts: open isolated background workers with angelo_part_open, pass part="<id>" to worker-compatible direct \
tools, inspect with angelo_part_list, merge in one Undo step with angelo_part_merge, and close with angelo_part_close.
Background files: angelo_open_file mode="background" runs direct tools on a .blend without GUI; mode="hidden" opens a \
hidden Angelo window for full agent/export work.
Specialist agent: angelo_send, angelo_status, angelo_read, angelo_stop, angelo_settings, angelo_new_chat, \
angelo_scene, angelo_viewport, angelo_look, angelo_window, angelo_state, angelo_usage and angelo_image delegate to \
Angelo's built-in 3D agent.
Approvals, loosening the approval setting, script consent and Undo always belong to the person in Angelo: bounded typed \
edits run automatically in Auto mode while angelo_execute_python and Ask mode wait for human approval. Verified checks \
prove what changed.""" % (RELEASE, agent_discovery_guides.BUILTIN_STUDIO_SUMMARY, agent_discovery_guides.MCP_RESOURCES_NOTE)

DEFERRED_INSTRUCTIONS = """Angelo (Hyperbond Studio) is a 3D app built on Blender %s (deferred compact MCP mode).
%s
%s
Discovery: angelo_action_catalog_search (scope=ACTION|TOOL|NODE_TYPE|FEATURE, kinds=[...], family_index=true) searches 310+ native actions, tools, nodes, and studios; angelo_agent_capabilities (FEATURES|TOOLS|ACTIONS|CHECKS|RECIPES) returns exact deferred schemas; invoke any unlisted tool via angelo_call_tool; call angelo_blender_api before angelo_execute_python.
Workflow: read (angelo_inspect_scene/angelo_scene_object/angelo_scene_settings/angelo_view), edit (angelo_scene_program: mesh_from_data, mesh_profile, repeat, generate, scene_assemble, node_graph_patch; o<n> handles persist), workers (angelo_part_open/list/merge/close), files (angelo_open_file/angelo_file_status/angelo_export_file/angelo_close_file/angelo_show/angelo_answer_approval), or delegate (angelo_send/angelo_read/angelo_status/angelo_stop). Approvals & Undo belong to the person in Angelo.""" % (RELEASE, agent_discovery_guides.HEADLESS_STUDIO_LINE, agent_discovery_guides.MCP_RESOURCES_NOTE)

_WAIT = {"type": "number", "minimum": 0, "maximum": MAX_AGENT_WAIT,
         "description": "Seconds to wait for updates (default 0)."}
_CONVERSATION = {"type": "string", "description": "Earlier conversation id (default: current)."}

CATALOG_SEARCH_TOOL = {
    "name": CATALOG_TOOL_NAME,
    "title": "Search Angelo actions, tools, nodes, and studios",
    "description": ("Read-only search across actions, tools, Blender nodes, studio packs, and features "
                    "(studios, kinds, scope=ACTION|TOOL|NODE_TYPE|FEATURE, family_index)."),
    "inputSchema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "maxLength": 128, "description": "Keyword/kind query."},
            "queries": {"type": "array", "minItems": 1, "maxItems": 8,
                        "items": {"type": "string", "minLength": 1, "maxLength": 128}, "description": "Batch 1-8 queries."},
            "kinds": {"type": "array", "minItems": 1, "maxItems": 16,
                      "items": {"type": "string", "minLength": 1, "maxLength": 96}, "description": "1-16 exact action kinds."},
            "studios": {"type": "array", "items": {"type": "string"}, "description": "Studio pack names."},
            "profile": {"type": "string", "description": "Studio pack name."},
            "scope": {"type": "string", "enum": ["ACTION", "TOOL", "NODE_TYPE", "FEATURE"], "default": "ACTION"},
            "family_index": {"type": "boolean", "default": False},
            "category": {"type": "string", "maxLength": 32},
            "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 6},
            "compact": {"type": "boolean"},
            "include_schema": {"type": "boolean", "default": False},
        },
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
}

AGENT_TOOLS = [
    {"name": "angelo_send", "title": "Message Angelo's agent",
     "description": ("Send plain-language instructions to Angelo's built-in 3D agent (starts a turn when idle, "
                     "steers or queues while running). Returns delivered, task id for angelo_status, state, and "
                     "cursor for angelo_read."),
     "inputSchema": {"type": "object", "properties": {
         "message": {"type": "string", "minLength": 1, "maxLength": 32000,
                     "description": "Plain-language request for Angelo's agent."},
         "wait_seconds": _WAIT,
         "goal": {"type": "string", "minLength": 1, "maxLength": 2000,
                  "description": "Completion criterion for multi-round goal mode."},
         "model": {"type": "string", "description": "Model id from angelo_settings."},
         "connection": {"type": "string", "description": "connection_id when multiple connections offer model."},
         "effort": {"type": "string", "description": "Reasoning effort offered by model; empty for default."},
         "attachments": {"type": "array", "maxItems": 4,
                         "description": "Images ({data: base64, mime}) or project files ({path}).",
                         "items": {"type": "object", "properties": {
                             "data": {"type": "string"},
                             "mime": {"type": "string", "enum": ["image/png", "image/jpeg", "image/webp"]},
                             "path": {"type": "string"}}, "additionalProperties": False}}},
         "required": ["message"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True}},
    {"name": "angelo_read", "title": "Read Angelo's agent",
     "description": ("Read External conversation rows since cursor (replies, tool statuses, picture ids, notices) "
                     "and state (turn, pending approval, queued messages). Pass returned cursor next time."),
     "inputSchema": {"type": "object", "properties": {
         "cursor": {"type": "string", "description": "Cursor from prior angelo_send or angelo_read."},
         "wait_seconds": _WAIT,
         "detail": {"type": "string", "enum": ["brief", "full"],
                    "description": "full includes tool arguments and longer results (default brief)."},
         "conversation": _CONVERSATION},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_status", "title": "Status of a task for Angelo's agent",
     "description": ("Poll an angelo_send task: turn state, step, elapsed seconds, token/USD usage, rows since "
                     "cursor, and terminal result (or expired/not_sent). Stop polling once result or expired arrives."),
     "inputSchema": {"type": "object", "properties": {
         "task": {"type": "string", "description": "Task id from angelo_send (default: latest)."},
         "cursor": {"type": "string", "description": "Cursor from last call."},
         "wait_seconds": _WAIT, "conversation": _CONVERSATION},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_image", "title": "A picture Angelo's agent got",
     "description": "Fetch one conversation picture (view or render) by its id.",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "Picture id from a row's images."},
         "conversation": _CONVERSATION},
         "required": ["id"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_scene", "title": "The scene as Angelo's agent sees it",
     "description": "Read active, selected, and recently changed objects with sizes, modifiers, revisions, mode, and frame.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_viewport", "title": "The viewport as Angelo's agent sees it",
     "description": "Capture the scene from the current viewport direction.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_stop", "title": "Stop Angelo's agent",
     "description": "Stop the active turn in this conversation; committed edits remain and queued messages are cancelled.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
]
AGENT_TOOLS += [
    {"name": "angelo_settings", "title": "Angelo agent settings",
     "description": ("Read or update model, effort, and approval (ASK or READ_ONLY; AUTO_BOUNDED/consent require "
                     "human action in Angelo). Call with no arguments to read only."),
     "inputSchema": {"type": "object", "properties": {
         "model": {"type": "string", "description": "Model id from connected models."},
         "connection": {"type": "string", "description": "connection_id when multiple connections offer model."},
         "effort": {"type": "string", "description": "Offered effort; empty for default."},
         "approval": {"type": "string", "enum": ["ASK", "READ_ONLY", "AUTO_BOUNDED"]}},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_new_chat", "title": "New conversation with Angelo's agent",
     "description": "Start a fresh External conversation (prior chats remain readable via angelo_read).",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
]
from .external_mcp_hidden_tools import HIDDEN_TOOLS  # noqa: E402  Angelo without its window.
AGENT_TOOLS += HIDDEN_TOOLS
AGENT_TOOLS += VISIBILITY_TOOLS   # Views, the window, its state and usage (external_mcp_visibility).
AGENT_NAMES = frozenset(tool["name"] for tool in AGENT_TOOLS)

# Parallel external-subagent parts (2.4.0, external_parts): isolated --background worker Blenders with zero inner LLM.
PART_TOOLS = [
    {"name": "angelo_part_open", "title": "Open parallel part worker",
     "description": ("Start an isolated --background Blender worker for a named part so subagents can build/edit "
                     "concurrently. Returns a part id to pass as part=\"<id>\" on direct tools."),
     "inputSchema": {"type": "object", "properties": {
         "name": {"type": "string", "minLength": 1, "maxLength": 64,
                  "description": "Short part name (e.g. 'pillar', 'lantern')."},
         "source_file": {"type": "string", "maxLength": 4096,
                         "description": "Optional starting .blend path (blank if omitted)."}},
         "required": ["name"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_part_list", "title": "List parallel parts",
     "description": "List open parallel part workers with state, object counts, bounds, and merge status.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_part_merge", "title": "Merge parallel parts into main scene",
     "description": "Append objects from idle parallel parts into the main scene in one Undo step with optional placements.",
     "inputSchema": {"type": "object", "properties": {
         "parts": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
             "type": "object", "properties": {
                 "part": {"type": "string", "minLength": 1, "maxLength": 32,
                          "description": "Part id from angelo_part_open."},
                 "again": {"type": "boolean", "description": "Allow re-merging an already merged part."},
                 "placements": {"type": "array", "maxItems": 32, "items": {
                     "type": "object", "properties": {
                         "location": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                         "rotation_deg": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                         "scale": {"oneOf": [{"type": "number"},
                                             {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}]},
                         "ground": {"type": "number"}},
                     "additionalProperties": False}}},
             "required": ["part"], "additionalProperties": False}}},
         "required": ["parts"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_part_close", "title": "Close parallel part worker",
     "description": "Stop and remove an open parallel part worker and its temporary file.",
     "inputSchema": {"type": "object", "properties": {
         "part": {"type": "string", "minLength": 1, "maxLength": 32,
                  "description": "Part id from angelo_part_open (or 'all')."}},
         "required": ["part"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False}},
]
PART_NAMES = frozenset(tool["name"] for tool in PART_TOOLS)

_PART_PARAM = {"type": "string", "minLength": 1, "maxLength": 32,
               "description": "Parallel part id from angelo_part_open."}


def _short_description(text, limit=160):
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    sentence = clean.split(". ", 1)[0]
    if 20 <= len(sentence) <= limit:
        return sentence + "."
    return clean[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def _strip_nested_prose(node, *, root=True):
    """Preserve concise nested parameter hints/units (<=72 chars) while keeping schemas compact."""
    from . import schema_dialects
    return schema_dialects.preserve_compact_descriptions(node, max_len=72, root=root)


def _build_direct_mcp_tools():
    from . import worker_refusals
    from .claude_direct_schema import tool_list as direct_tool_list
    from .external_clients import DIRECT_TOOLS
    from .tool_specs import TOOL_MAP
    reads, edits = worker_refusals.worker_tools()
    part_compatible = (reads | edits) - {SCRIPT}
    built = []
    for item in direct_tool_list(DIRECT_TOOLS):
        name, spec = item["name"], TOOL_MAP.get(item["name"], {})
        schema = _strip_nested_prose(copy.deepcopy(item["inputSchema"]), root=True)
        if name == CATALOG_TOOL_NAME and isinstance(schema, dict):
            props = schema.setdefault("properties", {})
            for k in ("scope", "family_index"):
                props.setdefault(k, copy.deepcopy(CATALOG_SEARCH_TOOL["inputSchema"]["properties"][k]))
        desc_src = CATALOG_SEARCH_TOOL["description"] if name == CATALOG_TOOL_NAME else (item.get("description") or spec.get("description", ""))
        entry = {"name": name, "inputSchema": schema, "description": _short_description(desc_src)}
        if isinstance(spec.get("annotations"), dict):
            entry["annotations"] = dict(spec["annotations"])
        if name in part_compatible and isinstance(schema, dict) and schema.get("type") == "object":
            schema.setdefault("properties", {}).setdefault("part", dict(_PART_PARAM))
        built.append(entry)
    return built


_LAZY_CACHE = {}


def _direct_names():
    if "DIRECT_NAMES" not in _LAZY_CACHE:
        from .external_clients import DIRECT_TOOLS
        _LAZY_CACHE["DIRECT_NAMES"] = frozenset(DIRECT_TOOLS)
    return _LAZY_CACHE["DIRECT_NAMES"]


def _all_tools():
    if "ALL_TOOLS" not in _LAZY_CACHE:
        direct = _build_direct_mcp_tools()
        extra_cat = [] if CATALOG_TOOL_NAME in _direct_names() else [copy.deepcopy(CATALOG_SEARCH_TOOL)]
        _LAZY_CACHE.update(DIRECT_MCP_TOOLS=direct, ALL_TOOLS=AGENT_TOOLS + PART_TOOLS + extra_cat + direct)
    return _LAZY_CACHE["ALL_TOOLS"]

_DEFERRED_CORE_DIRECT_NAMES = (
    "angelo_agent_capabilities", "angelo_inspect_scene", "angelo_scene_object", "angelo_scene_settings",
    "angelo_view", "angelo_scene_program", "angelo_execute_python", "angelo_blender_api",
)
_DEFERRED_AGENT_NAMES = (
    "angelo_send", "angelo_read", "angelo_status", "angelo_stop", "angelo_open_file", "angelo_file_status",
    "angelo_import_file", "angelo_export_file", "angelo_close_file", "angelo_show", "angelo_answer_approval",
)

_COMPACT_PROGRAM_SCHEMA = {
    "type": "object",
    "properties": {
        "mode": {"type": "string", "enum": ["APPLY", "PREVIEW"]},
        "read_set": {"type": "array", "items": {"type": "object"}},
        "write_set": {"type": "array", "items": {"type": "object"}},
        "operations": {
            "type": "array", "minItems": 1, "maxItems": 128,
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string"}, "target": {"type": ["string", "null"]},
                    "parameters": {"type": "object", "additionalProperties": True}, "if_revision": {"type": "string"},
                },
                "required": ["kind"], "additionalProperties": True,
            },
        },
        "expected_checks": {"type": "array", "items": {"type": "object"}},
        "post_views": {"type": "array", "items": {"type": "object"}},
        "post": {"type": "object"}, "rollback": {"type": "boolean"}, "part": dict(_PART_PARAM),
    },
    "required": ["mode", "operations"], "additionalProperties": False,
}


_DEFERRED_KEEP_PARAM_HINTS = frozenset({
    "scope", "family_index", "wait_seconds", "detail", "goal", "ground",
    "mode", "format", "part", "include_schema", "effort", "connection",
})


def _compact_deferred_schema(node, *, key_name=None, root=True):
    """Strip redundant self-explanatory nested prose in deferred mode while keeping constraints and key hints."""
    if isinstance(node, list):
        return [_compact_deferred_schema(item, root=False) for item in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        if k == "description" and not root:
            if key_name in _DEFERRED_KEEP_PARAM_HINTS and isinstance(v, str) and v.strip():
                out[k] = _short_description(v, limit=32)
            continue
        if k == "properties" and isinstance(v, dict):
            out[k] = {pk: _compact_deferred_schema(pv, key_name=pk, root=False) for pk, pv in v.items()}
        elif isinstance(v, (dict, list)):
            out[k] = _compact_deferred_schema(v, root=False)
        else:
            out[k] = v
    return out


def _compact_deferred_entry(tool):
    """Deferred-only schema projection keeping all constraints, annotations & key hints while staying <=16 KB."""
    entry = copy.deepcopy(tool)
    entry.pop("title", None)
    if "description" in entry:
        entry["description"] = _short_description(entry["description"], limit=76)
    if isinstance(entry.get("inputSchema"), dict):
        entry["inputSchema"] = _compact_deferred_schema(entry["inputSchema"], root=True)
    if isinstance(entry.get("annotations"), dict) and entry["annotations"].get("readOnlyHint"):
        entry["annotations"].pop("destructiveHint", None)
    return entry


def _build_deferred_mcp_tools():
    by_name = {tool["name"]: tool for tool in _all_tools()}
    compact = [_compact_deferred_entry(CATALOG_SEARCH_TOOL), _compact_deferred_entry(mcp_tool_routing.build_call_tool_entry(headless=False))]
    for name in _DEFERRED_CORE_DIRECT_NAMES:
        tool = by_name.get(name)
        if tool is None:
            continue
        entry = _compact_deferred_entry(tool)
        if name == "angelo_scene_program":
            entry["description"] = (
                "Run 1-128 Angelo studio & Blender actions (APPLY or PREVIEW, 1 Undo). Call angelo_action_catalog_search "
                "first for exact schemas and minimal_example payloads."
            )
            entry["inputSchema"] = _compact_deferred_schema(copy.deepcopy(_COMPACT_PROGRAM_SCHEMA), root=True)
        compact.append(entry)
    for name in _DEFERRED_AGENT_NAMES:
        if name in by_name:
            compact.append(_compact_deferred_entry(by_name[name]))
    for tool in PART_TOOLS:
        compact.append(_compact_deferred_entry(tool))
    return compact


def _compact_job_start_schema():
    from .job_spec import FORMATS as JOB_FORMATS, KINDS as JOB_KINDS
    return {
        "type": "object", "required": ["kind"], "additionalProperties": True,
        "properties": {
            "kind": {"type": "string", "enum": list(JOB_KINDS)}, "output": {"type": "string"}, "target": {"type": "string"},
            "frame_start": {"type": "integer"}, "frame_end": {"type": "integer"},
            "resolution": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
            "samples": {"type": "integer"}, "format": {"type": "string", "enum": list(JOB_FORMATS)},
            "minutes": {"type": "number"}, "queue": {"type": "boolean"},
        },
    }


def _build_compact_mcp_tools():
    from . import schema_dialects, tier0_surface
    by_name, compact = {t["name"]: t for t in _all_tools()}, []
    by_name[CALL_TOOL_NAME] = mcp_tool_routing.build_call_tool_entry(headless=False)
    for name in tier0_surface.MCP_COMPACT_TOOLS:
        if (tool := by_name.get(name)) is None:
            continue
        entry = copy.deepcopy(tool)
        if name == "angelo_scene_program":
            entry["description"] = "Run 1-128 Angelo actions (APPLY|PREVIEW, 1 Undo). Call angelo_action_catalog_search for exact schemas."
            entry["inputSchema"] = copy.deepcopy(_COMPACT_PROGRAM_SCHEMA)
        elif name == "angelo_job_start":
            entry["description"] = "Start render/bake/export/retopo/UV/motion job (sync RENDER_STILL in background; async in window)."
            entry["inputSchema"] = _compact_job_start_schema()
        elif name == "angelo_view":
            props = entry.get("inputSchema", {}).get("properties", {})
            for pk in ("crop", "against"):
                if pk in props: props[pk] = {"type": ["string", "object"]}
            for pk in ("targets", "views"):
                if isinstance(props.get(pk), dict): props[pk].pop("uniqueItems", None)
        entry.pop("title", None)
        entry["description"] = _short_description(entry.get("description", ""), limit=80)
        entry["inputSchema"] = schema_dialects.preserve_compact_descriptions(entry["inputSchema"], max_len=32, root=True)
        compact.append(entry)
    return compact


def _compact_instructions(count):
    from . import measure_tool_spec, query_tool_spec, view_spec
    q_kinds, m_kinds = "/".join(query_tool_spec.QUERY_KINDS), "/".join(measure_tool_spec.MEASURE_KINDS)
    shadings = "/".join(k for k in ("SOLID", "MATERIAL", "LIT", "RENDERED") if k in view_spec.SHADINGS)
    return (
        f"Angelo (Hyperbond Studio) is a 3D app built on Blender {RELEASE}: anime, hair, character, garment/cloth, rigging, "
        f"shaders, Unreal 5.9, and headless FBX/GLB I/O ({count} core tools; ANGELO_MCP_MODE=full for all).\n\n"
        f"{agent_discovery_guides.BUILTIN_STUDIO_SUMMARY}\n{agent_discovery_guides.MCP_RESOURCES_NOTE}\n"
        f"Inspect: angelo_query ({q_kinds}), angelo_measure ({m_kinds}), angelo_view ({shadings}).\n"
        "Edit: angelo_scene_program (APPLY|PREVIEW; 1 Undo; mesh_from_data, mesh_profile, repeat, generate, scene_assemble, node_graph_patch, studios). "
        "Discovery & extra tools: angelo_action_catalog_search (kinds=[...], studios=[...], scope=ACTION|TOOL|NODE_TYPE|FEATURE, family_index=true) + angelo_agent_capabilities; "
        "invoke ANY unlisted tool (sculpt, hand-rig, library, engine/web checks, parallel part workers, angelo_read/angelo_stop) via angelo_call_tool(tool, arguments). "
        "Previews/docs: angelo_inspect_preview, angelo_accept_preview, angelo_discard_preview, angelo_blender_api, angelo_execute_python.\n"
        "Headless & render: angelo_open_file (background|hidden), angelo_file_status, angelo_import_file, angelo_export_file, angelo_close_file; "
        "angelo_job_start (sync RENDER_STILL in background; async + angelo_job_cancel in window)."
    )


def __getattr__(name):
    if name == "DIRECT_NAMES": return _direct_names()
    if name == "ALL_NAMES": return _LAZY_CACHE.setdefault("ALL_NAMES", AGENT_NAMES | PART_NAMES | _direct_names() | {CATALOG_TOOL_NAME})
    if name in ("HEADLESS_MCP_NAMES", "HEADLESS_INSTRUCTIONS"):
        from . import headless_mcp_contract
        val = headless_mcp_contract.HEADLESS_TOOL_SET if name == "HEADLESS_MCP_NAMES" else headless_mcp_contract.build_headless_instructions()
        return _LAZY_CACHE.setdefault(name, val)
    if name in ("DIRECT_MCP_TOOLS", "ALL_TOOLS"):
        _all_tools(); return _LAZY_CACHE[name]
    if name in ("COMPACT_MCP_TOOLS", "COMPACT_MCP_NAMES", "COMPACT_INSTRUCTIONS", "_COMPACT_CATALOG"):
        if "COMPACT_MCP_TOOLS" not in _LAZY_CACHE:
            ct = _build_compact_mcp_tools(); ci = _compact_instructions(len(ct))
            _LAZY_CACHE.update(COMPACT_MCP_TOOLS=ct, COMPACT_MCP_NAMES=frozenset(t["name"] for t in ct),
                               COMPACT_INSTRUCTIONS=ci, _COMPACT_CATALOG=json.dumps({"tools": ct, "instructions": ci}, ensure_ascii=False, separators=(",", ":")))
        return _LAZY_CACHE[name]
    if name in ("DEFERRED_MCP_TOOLS", "DEFERRED_MCP_NAMES", "_DEFERRED_CATALOG"):
        if "DEFERRED_MCP_TOOLS" not in _LAZY_CACHE:
            dt = _build_deferred_mcp_tools()
            _LAZY_CACHE.update(DEFERRED_MCP_TOOLS=dt, DEFERRED_MCP_NAMES=frozenset(t["name"] for t in dt),
                               _DEFERRED_CATALOG=json.dumps({"tools": dt, "instructions": DEFERRED_INSTRUCTIONS}, ensure_ascii=False, separators=(",", ":")))
        return _LAZY_CACHE[name]
    if name in ("HEADLESS_MCP_TOOLS", "_HEADLESS_CATALOG"):
        if "HEADLESS_MCP_TOOLS" not in _LAZY_CACHE:
            from . import headless_fast_path
            hm = headless_fast_path.load_or_build_headless_manifest()
            _LAZY_CACHE.update(HEADLESS_MCP_TOOLS=hm["tools"], _HEADLESS_CATALOG=json.dumps(hm, ensure_ascii=False, separators=(",", ":")))
        return _LAZY_CACHE[name]
    if name == "_CATALOG":
        return _LAZY_CACHE.setdefault("_CATALOG", json.dumps({"tools": _all_tools(), "instructions": INSTRUCTIONS}, ensure_ascii=False, separators=(",", ":")))
    raise AttributeError(name)


def mcp_mode(environ=None):
    raw = str((os.environ if environ is None else environ).get("ANGELO_MCP_MODE", "") or "").strip().lower()
    return raw if raw in MCP_MODES else "compact"


def app_tools(mode=None, *, state_directory=None):
    resolved = str(mode or mcp_mode()).strip().lower()
    if resolved == "headless":
        from . import headless_fast_path
        return headless_fast_path.load_or_build_headless_manifest(state_directory)
    key = {"compact": "_COMPACT_CATALOG", "deferred": "_DEFERRED_CATALOG"}.get(resolved, "_CATALOG")
    return json.loads(__getattr__(key))
