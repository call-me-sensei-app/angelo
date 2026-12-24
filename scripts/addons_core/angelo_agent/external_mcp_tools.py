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
from . import action_signature_card, measure_tool_spec, query_tool_spec, schema_dialects, tier0_surface, view_spec
from .claude_direct_schema import tool_list as direct_tool_list
from .external_clients import DIRECT_TOOLS
from .external_mcp_visibility import VISIBILITY_TOOLS
from .job_spec import FORMATS as JOB_FORMATS, KINDS as JOB_KINDS
from .tool_specs import TOOL_MAP
from . import worker_refusals
from .worker_script import SCRIPT

MAX_AGENT_WAIT = 50   # external_service.MAX_AGENT_WAIT: one read never outlasts an MCP client's tool timeout.
MCP_MODES = frozenset({"compact", "deferred", "full"})
CATALOG_TOOL_NAME = "angelo_action_catalog_search"

INSTRUCTIONS = """Angelo (Hyperbond Studio) is a 3D app built on Blender %s with both direct typed 3D tools and its own AI \
agent. This is Angelo's own MCP server.
Direct tools: read scene/object/RNA/NODE_TYPE/.blend state with angelo_query, measure evaluated 3D bounds/distances/gaps/contacts/raycasts \
with angelo_measure, judge visuals with angelo_view, and edit with angelo_scene_program (mesh_from_data, mesh_profile, mesh_heightfield, \
mesh_parametric, repeat, generate, scene_assemble, node_graph_patch, bone_constraint_manage, skin_bind, weights_op, driver_set, keyframes_set, \
scene_hygiene_ops, operator_run). Short o<n> handles and inferred bindings work across calls; discover actions/tools/node types via \
angelo_action_catalog_search (scope=ACTION|TOOL|NODE_TYPE, family_index=true) or angelo_agent_capabilities; run/cancel long jobs via \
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
prove what changed.""" % RELEASE

DEFERRED_INSTRUCTIONS = """Angelo (Hyperbond Studio) is a 3D app built on Blender %s (deferred compact MCP mode).
Discovery: call angelo_action_catalog_search (scope=ACTION|TOOL|NODE_TYPE, family_index=true) to search 200+ scene-program \
actions, tools, and node types (compact schemas, routing hints, valid minimal examples; zero approval/Undo). Call \
angelo_agent_capabilities for exact schemas of any deferred Angelo tool or recipe; call angelo_blender_api before angelo_execute_python.
Core workflow: read with angelo_inspect_scene / angelo_scene_object / angelo_scene_settings / angelo_view, edit with \
angelo_scene_program (mesh_from_data, mesh_profile, repeat, generate, scene_assemble, node_graph_patch; short o<n> \
handles and inferred bindings work across calls), run parallel workers (angelo_part_open / angelo_part_list / \
angelo_part_merge / angelo_part_close) and background files (angelo_open_file / angelo_file_status / angelo_export_file / \
angelo_close_file / angelo_show / angelo_answer_approval). Delegate autonomous work via angelo_send / angelo_read / \
angelo_status / angelo_stop.
Approvals, loosening the approval setting, script consent and Undo always belong to the person in Angelo.""" % RELEASE

_WAIT = {"type": "number", "minimum": 0, "maximum": MAX_AGENT_WAIT,
         "description": "Seconds to wait for updates (default 0)."}
_CONVERSATION = {"type": "string", "description": "Earlier conversation id (default: current)."}

CATALOG_SEARCH_TOOL = {
    "name": CATALOG_TOOL_NAME,
    "title": "Search Angelo's actions, tools, and node types",
    "description": ("Instant read-only search across Angelo scene-program actions, tools, and Blender node types "
                    "(scope=ACTION|TOOL|NODE_TYPE, or family_index=true). Returns compact schemas, routing hints, "
                    "and validated minimal_example payloads. No mutation, approval, or Undo."),
    "inputSchema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "maxLength": 128,
                      "description": "Kind, tool, node type, or keyword query (e.g. 'mesh_profile', 'ShaderNodeNoise')."},
            "queries": {"type": "array", "minItems": 1, "maxItems": 8,
                        "items": {"type": "string", "minLength": 1, "maxLength": 128},
                        "description": "Batch 1-8 keyword queries in one read-only call."},
            "scope": {"type": "string", "enum": ["ACTION", "TOOL", "NODE_TYPE"], "default": "ACTION",
                      "description": "Search scope: ACTION (scene-program), TOOL (Angelo tools), or NODE_TYPE (nodes)."},
            "family_index": {"type": "boolean", "default": False,
                             "description": "Return a compact family/domain index with counts instead of keyword matches."},
            "category": {"type": "string", "maxLength": 32,
                         "description": "Optional domain/category filter."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 6,
                      "description": "Maximum matches to return (1-25, default 6)."},
            "compact": {"type": "boolean",
                        "description": "Compact summaries for multi-match discovery (default true when limit > 1)."},
            "include_schema": {"type": "boolean", "default": False,
                               "description": "Include full parameter schemas and minimal_example on every match."},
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
    return schema_dialects.preserve_compact_descriptions(node, max_len=72, root=root)


def _build_direct_mcp_tools():
    reads, edits = worker_refusals.worker_tools()
    part_compatible = (reads | edits) - {SCRIPT}
    built = []
    for item in direct_tool_list(DIRECT_TOOLS):
        name = item["name"]
        spec = TOOL_MAP.get(name, {})
        schema = _strip_nested_prose(copy.deepcopy(item["inputSchema"]), root=True)
        if name == CATALOG_TOOL_NAME and isinstance(schema, dict):
            props = schema.setdefault("properties", {})
            for extra_key in ("scope", "family_index"):
                if extra_key not in props:
                    props[extra_key] = copy.deepcopy(CATALOG_SEARCH_TOOL["inputSchema"]["properties"][extra_key])
        entry = {"name": name, "inputSchema": schema}
        desc_src = CATALOG_SEARCH_TOOL["description"] if name == CATALOG_TOOL_NAME else (
            item.get("description") or spec.get("description", ""))
        entry["description"] = _short_description(desc_src)
        if isinstance(spec.get("annotations"), dict):
            entry["annotations"] = dict(spec["annotations"])
        if name in part_compatible:
            if isinstance(schema, dict) and schema.get("type") == "object":
                props = schema.setdefault("properties", {})
                if "part" not in props:
                    props["part"] = dict(_PART_PARAM)
        built.append(entry)
    return built


DIRECT_MCP_TOOLS = _build_direct_mcp_tools()
DIRECT_NAMES = frozenset(tool["name"] for tool in DIRECT_MCP_TOOLS)
_EXTRA_CATALOG = [] if CATALOG_TOOL_NAME in DIRECT_NAMES else [copy.deepcopy(CATALOG_SEARCH_TOOL)]
ALL_TOOLS = AGENT_TOOLS + PART_TOOLS + _EXTRA_CATALOG + DIRECT_MCP_TOOLS
ALL_NAMES = AGENT_NAMES | PART_NAMES | DIRECT_NAMES | {CATALOG_TOOL_NAME}
_CATALOG = json.dumps({"tools": ALL_TOOLS, "instructions": INSTRUCTIONS}, ensure_ascii=False, separators=(",", ":"))

_DEFERRED_CORE_DIRECT_NAMES = (
    "angelo_agent_capabilities",
    "angelo_inspect_scene",
    "angelo_scene_object",
    "angelo_scene_settings",
    "angelo_view",
    "angelo_scene_program",
    "angelo_execute_python",
    "angelo_blender_api",
)
_DEFERRED_AGENT_NAMES = (
    "angelo_send",
    "angelo_read",
    "angelo_status",
    "angelo_stop",
    "angelo_open_file",
    "angelo_file_status",
    "angelo_import_file",
    "angelo_export_file",
    "angelo_close_file",
    "angelo_show",
    "angelo_answer_approval",
)

_COMPACT_PROGRAM_SCHEMA = {
    "type": "object",
    "properties": {
        "mode": {"type": "string", "enum": ["APPLY", "PREVIEW"]},
        "read_set": {"type": "array", "items": {"type": "object"}},
        "write_set": {"type": "array", "items": {"type": "object"}},
        "operations": {
            "type": "array",
            "minItems": 1,
            "maxItems": 128,
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string"},
                    "target": {"type": ["string", "null"]},
                    "parameters": {"type": "object", "additionalProperties": True},
                    "if_revision": {"type": "string"},
                },
                "required": ["kind"],
                "additionalProperties": True,
            },
        },
        "expected_checks": {"type": "array", "items": {"type": "object"}},
        "post_views": {"type": "array", "items": {"type": "object"}},
        "post": {"type": "object"},
        "rollback": {"type": "boolean"},
        "part": dict(_PART_PARAM),
    },
    "required": ["mode", "operations"],
    "additionalProperties": False,
}


def _build_deferred_mcp_tools():
    by_name = {tool["name"]: tool for tool in ALL_TOOLS}
    compact = [copy.deepcopy(CATALOG_SEARCH_TOOL)]
    for name in _DEFERRED_CORE_DIRECT_NAMES:
        tool = by_name.get(name)
        if tool is None:
            continue
        entry = copy.deepcopy(tool)
        if name == "angelo_scene_program":
            entry["description"] = (
                "Run 1-32 native Blender actions (APPLY or PREVIEW). Call angelo_action_catalog_search "
                "first for exact action kinds, schemas, and minimal_example payloads."
            )
            entry["inputSchema"] = copy.deepcopy(_COMPACT_PROGRAM_SCHEMA)
        compact.append(entry)
    for name in _DEFERRED_AGENT_NAMES:
        if name in by_name:
            compact.append(copy.deepcopy(by_name[name]))
    for tool in PART_TOOLS:
        compact.append(copy.deepcopy(tool))
    return compact


_COMPACT_JOB_START_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": list(JOB_KINDS)},
        "output": {"type": "string"},
        "target": {"type": "string"},
        "frame_start": {"type": "integer"},
        "frame_end": {"type": "integer"},
        "resolution": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
        "samples": {"type": "integer"},
        "format": {"type": "string", "enum": list(JOB_FORMATS)},
        "minutes": {"type": "number"},
        "queue": {"type": "boolean"},
    },
    "required": ["kind"],
    "additionalProperties": True,
}


def _build_compact_mcp_tools():
    by_name = {tool["name"]: tool for tool in ALL_TOOLS}
    compact = []
    for name in tier0_surface.MCP_COMPACT_TOOLS:
        tool = by_name.get(name)
        if tool is None:
            continue
        entry = copy.deepcopy(tool)
        if name == "angelo_scene_program":
            entry["description"] = (
                "Run 1-128 closed native Blender actions (APPLY or PREVIEW, 1 Undo). "
                "See signature card or call angelo_action_catalog_search for exact schemas."
            )
            entry["inputSchema"] = copy.deepcopy(_COMPACT_PROGRAM_SCHEMA)
        elif name == "angelo_job_start":
            entry["description"] = (
                "Start render/bake/export/retopo/UV/motion job (sync RENDER_STILL in background; async job ID in window)."
            )
            entry["inputSchema"] = copy.deepcopy(_COMPACT_JOB_START_SCHEMA)
        entry.pop("title", None)
        entry["description"] = _short_description(entry.get("description", ""), limit=108)
        entry["inputSchema"] = schema_dialects.preserve_compact_descriptions(entry["inputSchema"], max_len=40, root=True)
        compact.append(entry)
    return compact


COMPACT_MCP_TOOLS = _build_compact_mcp_tools()
COMPACT_MCP_NAMES = frozenset(tool["name"] for tool in COMPACT_MCP_TOOLS)
_COMPACT_QUERY_KINDS = "/".join(query_tool_spec.QUERY_KINDS)
_COMPACT_MEASURE_KINDS = "/".join(measure_tool_spec.MEASURE_KINDS)
_COMPACT_VIEW_SHADINGS = "/".join(k for k in ("SOLID", "MATERIAL", "LIT", "RENDERED") if k in view_spec.SHADINGS)
COMPACT_INSTRUCTIONS = (
    ("Angelo (Hyperbond Studio) is a 3D app built on Blender %s: native 3D modeling, garment creation & cloth refit, "
     "rigging, shaders, headless FBX/GLB import/export, and rendering (%d core tools; ANGELO_MCP_MODE=full for all).\n\n"
     % (RELEASE, len(COMPACT_MCP_TOOLS)))
    + (
        "Workflow:\n"
        f"- Inspect & measure first: angelo_query ({_COMPACT_QUERY_KINDS}), "
        f"angelo_measure ({_COMPACT_MEASURE_KINDS}), angelo_view ({_COMPACT_VIEW_SHADINGS}).\n"
        "- Edit atomically with angelo_scene_program (1 Undo; mode APPLY or PREVIEW). Key v3.3 action families: "
        "mesh_from_data, mesh_profile, repeat, generate, scene_assemble, node_graph_patch, plus garment/cloth refit, "
        "modifiers, materials, lighting, cameras, and asset_import/asset_export. Call angelo_action_catalog_search "
        "(scope ACTION/TOOL/NODE_TYPE, family_index=true for overview) for exact action schemas and minimal_example payloads.\n"
        "- Previews & docs: angelo_inspect_preview, angelo_accept_preview, angelo_discard_preview; "
        "angelo_blender_api for RNA/BMesh docs; angelo_execute_python only for reviewed scripts when no typed action fits.\n"
        "- Headless files: angelo_open_file (mode='background' zero-UI cross-platform; mode='hidden' hidden window), "
        "angelo_file_status, angelo_import_file (FBX/GLB/USD/OBJ/STL/STEP/IGES/DXF), angelo_export_file "
        "(preserves shape keys; structural GLB readback; full engine preflight/readback; optional overwrite=true), angelo_close_file.\n"
        "- Rendering: angelo_view(views=['SCENE_CAMERA'], shading='RENDERED') renders inline (synchronously in mode='background'); "
        "angelo_job_start(kind='RENDER_STILL', output='render.png', resolution=[W,H], samples=N) writes full-resolution "
        "PNG/JPEG/EXR to disk in mode='background' (or async jobs with angelo_job_cancel in windowed/hidden sessions); "
        "angelo_scene_program post.preview.out also saves SOLID/MATERIAL/LIT PNGs (plus RENDERED in mode='background')."
    )
)
_COMPACT_CATALOG = json.dumps(
    {"tools": COMPACT_MCP_TOOLS, "instructions": COMPACT_INSTRUCTIONS},
    ensure_ascii=False,
    separators=(",", ":"),
)

DEFERRED_MCP_TOOLS = _build_deferred_mcp_tools()
DEFERRED_MCP_NAMES = frozenset(tool["name"] for tool in DEFERRED_MCP_TOOLS)
_DEFERRED_CATALOG = json.dumps(
    {"tools": DEFERRED_MCP_TOOLS, "instructions": DEFERRED_INSTRUCTIONS},
    ensure_ascii=False,
    separators=(",", ":"),
)


def mcp_mode(environ=None):
    """Return active MCP discovery mode: 'compact' (v3.3.0 default), 'deferred', or 'full'."""
    env = os.environ if environ is None else environ
    raw = str(env.get("ANGELO_MCP_MODE", "") or "").strip().lower()
    if raw in MCP_MODES:
        return raw
    return "compact"


def app_tools(mode=None):
    """The ``tools`` answer for a connected app: its MCP tool list and server instructions.

    Defaults to compact Tier-0 mode (19 tools, <= 18 KB) unless ``ANGELO_MCP_MODE=full`` or ``deferred``.
    """
    resolved = str(mode or mcp_mode()).strip().lower()
    if resolved == "compact":
        return json.loads(_COMPACT_CATALOG)
    if resolved == "deferred":
        return json.loads(_DEFERRED_CATALOG)
    return json.loads(_CATALOG)
