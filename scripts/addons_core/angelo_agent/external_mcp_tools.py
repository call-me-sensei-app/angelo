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

from .blender_release import RELEASE
from .claude_direct_schema import tool_list as direct_tool_list
from .external_clients import DIRECT_TOOLS
from .external_mcp_visibility import VISIBILITY_TOOLS
from .tool_specs import TOOL_MAP
from . import worker_refusals
from .worker_script import SCRIPT

MAX_AGENT_WAIT = 50   # external_service.MAX_AGENT_WAIT: one read never outlasts an MCP client's tool timeout.

INSTRUCTIONS = """Angelo (Hyperbond Studio) is a 3D app built on Blender %s with both direct typed 3D tools and its own AI \
agent. This is Angelo's own MCP server.
Direct tools: call Angelo's typed tools directly (scene queries, views, mesh/sculpt/UV/material/rig/animation edits, \
engine checks/exports, angelo_attachment_file for files in human-attached context folders, and angelo_execute_python) \
with zero inner LLM loop. Short o<n> handles and inferred bindings work across calls; deferred tools discover exact \
schemas through angelo_agent_capabilities; call angelo_blender_api before writing angelo_execute_python.
Parallel parts: for concurrent subagent edits without scene contention, open isolated background workers with \
angelo_part_open, pass part="<id>" to worker-compatible direct tools, inspect with angelo_part_list, and combine into \
the main scene in one Undo step with angelo_part_merge (close with angelo_part_close).
Background files: angelo_open_file with mode="background" runs direct windowless tools against a .blend file without \
opening a GUI window (even while Angelo is open); mode="hidden" opens a hidden Angelo window for full agent/export work.
Specialist agent: angelo_send, angelo_status, angelo_read, angelo_stop, angelo_settings, angelo_new_chat, \
angelo_scene, angelo_viewport, angelo_look, angelo_window, angelo_state, angelo_usage and angelo_image remain available \
when you want Angelo's built-in 3D agent to iterate autonomously.
Approvals, loosening the approval setting, script consent and Undo always belong to the person in Angelo: bounded typed \
edits run automatically in Auto mode while angelo_execute_python and Ask mode wait for the person's approval in Angelo. \
Verified checks prove what changed.""" % RELEASE

_WAIT = {"type": "number", "minimum": 0, "maximum": MAX_AGENT_WAIT,
         "description": "Seconds to wait for something new before returning (default 0)."}
_CONVERSATION = {"type": "string", "description": "An earlier conversation id to read (default: the current one)."}

AGENT_TOOLS = [
    {"name": "angelo_send", "title": "Message Angelo's agent",
     "description": ("Send Angelo's agent a message in this app's External conversation in Angelo, in plain language "
                     "(for example \"model a stone bridge over the river and light it at dusk\"). Idle: a turn "
                     "starts. While a turn runs: the agent reads it at its next step (steered) or it is sent when "
                     "the turn ends (queued). Returns at once with delivered, a task id for angelo_status, the state "
                     "and a cursor for angelo_read; with wait_seconds, also what happened meanwhile. Follow the task "
                     "with angelo_status (wait_seconds) until result or expired. A goal may hold multi-round work "
                     "within Angelo's approval, pause and budget rules; it does not resume the external app."),
     "inputSchema": {"type": "object", "properties": {
         "message": {"type": "string", "minLength": 1, "maxLength": 32000,
                     "description": "Your message, as the person would type it in Angelo."},
         "wait_seconds": _WAIT,
         "goal": {"type": "string", "minLength": 1, "maxLength": 2000, "description": (
             "What done means, for work that should go on until it is met (Angelo's goal mode: rounds until it "
             "passes or its budget ends; in Ask the person starts it).")},
         "model": {"type": "string", "description": "A model id from angelo_settings: this turn and later ones use it."},
         "connection": {"type": "string", "description": "That model's connection_id, when two connections offer it."},
         "effort": {"type": "string", "description": "One of the efforts the model offers; empty for its default."},
         "attachments": {"type": "array", "maxItems": 4, "description": (
             "Pictures or files for the agent, as the person attaches them: an image as {data: base64, mime: "
             "image/png | image/jpeg | image/webp}, or a file of the open project's folder as {path}."),
             "items": {"type": "object", "properties": {
                 "data": {"type": "string"}, "mime": {"type": "string", "enum": ["image/png", "image/jpeg",
                                                                                 "image/webp"]},
                 "path": {"type": "string"}}, "additionalProperties": False}}},
         "required": ["message"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True}},
    {"name": "angelo_read", "title": "Read Angelo's agent",
     "description": ("The External conversation as Angelo's agent sees it, since cursor: rows (app messages, the "
                     "agent's replies, each tool call with status, result text and picture ids, Angelo's notices) "
                     "and state (turn: idle, running, waiting_for_approval, waiting_for_person or stopping; a "
                     "pending approval; what the person is needed for; queued messages; the connection kind). With "
                     "wait_seconds it returns as soon as anything changes. Pass the returned cursor next time."),
     "inputSchema": {"type": "object", "properties": {
         "cursor": {"type": "string", "description": "The cursor the last angelo_send or angelo_read returned."},
         "wait_seconds": _WAIT,
         "detail": {"type": "string", "enum": ["brief", "full"],
                    "description": "full adds each tool call's arguments and longer results (default brief)."},
         "conversation": _CONVERSATION},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_status", "title": "Status of a task for Angelo's agent",
     "description": ("How a task angelo_send started is going: the turn's state (and what the person is needed for), "
                     "the step in progress, elapsed seconds, the task's usage so far (input, cache and output tokens, "
                     "requests, cost in USD; live while a request runs) and the conversation's, its goal, the rows "
                     "since cursor and, once the task's own turn has ended, its result: the agent's final reply, the "
                     "picture ids its tools got and the tools it ran. A task ends with result, or with expired when no "
                     "turn will finish it (Angelo restarted since it was sent, more than 64 tasks came after it, or "
                     "the message was never sent: not_sent says why and that angelo_send can send it again). Stop "
                     "following a task on either, and never wait for a new answer to mean done. With wait_seconds it "
                     "returns as soon as anything changes."),
     "inputSchema": {"type": "object", "properties": {
         "task": {"type": "string", "description": "The task id angelo_send returned (default: this app's latest)."},
         "cursor": {"type": "string", "description": "The cursor the last call returned, for the rows since then."},
         "wait_seconds": _WAIT, "conversation": _CONVERSATION},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_image", "title": "A picture Angelo's agent got",
     "description": "One picture from the conversation's rows (a view, a render) by its id, as the agent got it.",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "A picture id from a row's images."},
         "conversation": _CONVERSATION},
         "required": ["id"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_scene", "title": "The scene as Angelo's agent sees it",
     "description": ("The scene observation Angelo's agent gets with its next message: active, selected and recently "
                     "changed objects with sizes, modifiers and revisions; mode, frame and scene settings."),
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_viewport", "title": "The viewport as Angelo's agent sees it",
     "description": "A picture of the scene from the person's current viewport direction, as Angelo's agent gets it.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_stop", "title": "Stop Angelo's agent",
     "description": ("Stop the running turn in this app's conversation, as the person's Stop does. Committed edits "
                     "stay (Undo is the person's); waiting messages are not sent."),
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
]
AGENT_TOOLS += [
    {"name": "angelo_settings", "title": "Angelo agent settings",
     "description": ("Read this conversation's settings (model, effort and the efforts it offers, the person's "
                     "connected models, approval setting, whether the chat trusts its scripts) and change them: model and effort among the "
                     "person's connected models (the change shows in Angelo), approval only to ASK or READ_ONLY. "
                     "AUTO_BOUNDED and any consent are the person's own choice: the call says so and asks them in "
                     "Angelo. With no arguments it only reads."),
     "inputSchema": {"type": "object", "properties": {
         "model": {"type": "string", "description": "A model id from the models this call returns."},
         "connection": {"type": "string", "description": "That model's connection_id, when two connections offer it."},
         "effort": {"type": "string", "description": "One of the efforts the model offers; empty for its default."},
         "approval": {"type": "string", "enum": ["ASK", "READ_ONLY", "AUTO_BOUNDED"]}},
         "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_new_chat", "title": "New conversation with Angelo's agent",
     "description": ("Start a fresh External conversation for this app (the agent starts with no history). The earlier "
                     "one stays readable with angelo_read's conversation."),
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
     "description": ("Start an isolated background Blender worker for a named part so an external subagent can build "
                     "or edit it concurrently with other parts and the main scene (zero inner LLM). Returns a part id "
                     "to pass as part=\"<id>\" on worker-compatible direct tools."),
     "inputSchema": {"type": "object", "properties": {
         "name": {"type": "string", "minLength": 1, "maxLength": 64,
                  "description": "Short descriptive part name (e.g. 'pillar', 'hero_sword', 'lantern')."},
         "source_file": {"type": "string", "maxLength": 4096,
                         "description": "Optional .blend file path to copy as this part's starting file (blank if omitted)."}},
         "required": ["name"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_part_list", "title": "List parallel parts",
     "description": "List this app's open parallel part workers with state, object counts, size, bounds and merge status.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_part_merge", "title": "Merge parallel parts into main scene",
     "description": ("Append objects from one or more idle parallel parts into the open main scene in one Undo step "
                     "(respecting approval mode and snapshot). Optional placements position, rotate, scale or land "
                     "each part on the ground."),
     "inputSchema": {"type": "object", "properties": {
         "parts": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
             "type": "object", "properties": {
                 "part": {"type": "string", "minLength": 1, "maxLength": 32,
                          "description": "Part id returned by angelo_part_open (e.g. 'p1')."},
                 "again": {"type": "boolean", "description": "Allow merging a part that was already merged."},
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
     "description": "Stop and remove an open parallel part worker and its temporary part file.",
     "inputSchema": {"type": "object", "properties": {
         "part": {"type": "string", "minLength": 1, "maxLength": 32,
                  "description": "Part id returned by angelo_part_open (or 'all' to close every open part)."}},
         "required": ["part"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False}},
]
PART_NAMES = frozenset(tool["name"] for tool in PART_TOOLS)

_PART_PARAM = {"type": "string", "minLength": 1, "maxLength": 32,
               "description": "Optional parallel part id from angelo_part_open to run this tool in that worker."}


def _short_description(text, limit=240):
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    sentence = clean.split(". ", 1)[0]
    if 24 <= len(sentence) <= limit:
        return sentence + "."
    return clean[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def _build_direct_mcp_tools():
    reads, edits = worker_refusals.worker_tools()
    part_compatible = (reads | edits) - {SCRIPT}
    built = []
    for item in direct_tool_list(DIRECT_TOOLS):
        name = item["name"]
        spec = TOOL_MAP.get(name, {})
        entry = {"name": name, "inputSchema": copy.deepcopy(item["inputSchema"])}
        entry["description"] = item.get("description") or _short_description(spec.get("description", ""))
        if isinstance(spec.get("annotations"), dict):
            entry["annotations"] = dict(spec["annotations"])
        if name in part_compatible:
            schema = entry["inputSchema"]
            if isinstance(schema, dict) and schema.get("type") == "object":
                props = schema.setdefault("properties", {})
                if "part" not in props:
                    props["part"] = dict(_PART_PARAM)
        built.append(entry)
    return built


DIRECT_MCP_TOOLS = _build_direct_mcp_tools()
DIRECT_NAMES = frozenset(tool["name"] for tool in DIRECT_MCP_TOOLS)
ALL_TOOLS = AGENT_TOOLS + PART_TOOLS + DIRECT_MCP_TOOLS
ALL_NAMES = AGENT_NAMES | PART_NAMES | DIRECT_NAMES
_CATALOG = json.dumps({"tools": ALL_TOOLS, "instructions": INSTRUCTIONS}, ensure_ascii=False, separators=(",", ":"))


def app_tools():
    """The ``tools`` answer for a connected app: its MCP tool list and the server instructions."""
    return json.loads(_CATALOG)
