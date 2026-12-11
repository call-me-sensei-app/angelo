# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The MCP tool entries for Angelo without its window (``external_mcp_hidden``), part of the agent tools
(``external_mcp_tools.AGENT_TOOLS``). doc/angelo/mcp_headless_window.rst."""

HIDDEN_TOOLS = [
    {"name": "angelo_open_file", "title": "Work on a .blend without Angelo's window",
     "description": ("Work on a .blend file without opening Angelo's GUI. mode='background' (macOS/Linux/Windows, "
                     "works even while Angelo's GUI is open): starts an isolated --background Blender worker for fast "
                     "direct typed tools (zero inner LLM; saves to a working copy unless output or in_place is set). "
                     "mode='hidden' (default, macOS/Windows, refused while Angelo is already open): starts Angelo "
                     "with its window hidden for full agent/export work on a working copy."),
     "inputSchema": {"type": "object", "properties": {
         "file": {"type": "string", "description": "Absolute path to the .blend file."},
         "mode": {"type": "string", "enum": ["hidden", "background"],
                  "description": "hidden (default): hidden Angelo window; background: lightweight --background worker for direct tools."},
         "output": {"type": "string",
                    "description": "With mode='background': optional .blend path to save edits to instead of a working copy."},
         "in_place": {"type": "boolean",
                      "description": "With mode='background': save edits directly back to file (default false)."},
         "caps": {"type": "object", "description": "With mode='hidden': lower the session's limits (minutes, usd, tokens); never raise.",
                  "properties": {"minutes": {"type": "number"}, "usd": {"type": "number"},
                                 "tokens": {"type": "integer"}}, "additionalProperties": False}},
         "required": ["file"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_file_status", "title": "The file Angelo works on without its window",
     "description": "The .blend this session works on without Angelo's window, if any.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_close_file", "title": "End the session without Angelo's window",
     "description": ("End the session angelo_open_file started: Angelo stops its turn, saves next to the file and "
                     "quits."),
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_answer_approval", "title": "Decline a waiting approval",
     "description": ("Only after angelo_open_file: decline the card angelo_read shows in "
                     "state.approval (its card). You can only decline: approve answers needs_person, because only "
                     "the person approves, in Angelo (angelo_show brings the window up)."),
     "inputSchema": {"type": "object", "properties": {
         "card": {"type": "string", "description": "state.approval.card from angelo_read."},
         "answer": {"type": "string", "enum": ["decline", "approve"]}},
         "required": ["card", "answer"], "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
    {"name": "angelo_show", "title": "Show Angelo's window",
     "description": ("Only after angelo_open_file (Angelo working with its window hidden): bring "
                     "Angelo's window up on that file so the person can answer an approval angelo_read shows in "
                     "state.approval, or take over. Tell your human first. Afterwards it is the person's window: "
                     "they answer approvals there and your calls go to it."),
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}},
]
