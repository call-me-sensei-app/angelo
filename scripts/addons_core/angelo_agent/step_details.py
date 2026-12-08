# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A step row's opened text: the exact technical text behind a step (tool, arguments, result) or a thinking row's
summary. Moved out of ``chat_rows`` (its size pin), which re-exports ``details`` as ``_details``."""

import json

from . import activity_text
from .legacy_names import current_tool_name
from .ui_text import iface_

DELEGATE = "angelo_delegate"
APPROVAL_TOOLS = {"angelo_scene_program", "angelo_apply_recipe", "angelo_expand_recipe", "angelo_accept_preview",
                  "angelo_discard_preview", "angelo_memory_update"}


def details(message, role, following=()):
    """The exact technical text behind a step (tool, arguments, result): shown only once it is opened.

    A thinking row shows its summary, or what the model's time led to when the runtime sent none
    (``live_progress.thinking_detail``; ``following`` are the rows after it)."""
    if role != "activity":
        from .live_progress import thinking_detail
        return thinking_detail(message, following)
    ended = activity_text.call_ended.detail(message)   # Why a step the host ended did not run, before its details.
    if ended:
        return ended + "\n\n" + details(dict(message, ended=None), role)
    arguments = message.get("arguments", {})
    tool = current_tool_name(message.get("tool", ""))
    if tool == DELEGATE:
        result = message.get("result", {})
        detail = iface_("Read-only question") + "\n" + arguments.get("task", "")
        return detail + "\n\n" + (result.get("reply") or result.get("error") or iface_("Waiting for the collaborator…"))
    if tool in APPROVAL_TOOLS:
        from .agent_workspace_ui import control_lines
        from .approvals import approval_details
        detail = approval_details(tool, arguments)
        if message.get("result"):
            detail += "\n\n" + iface_("Result read back from Angelo:") + "\n" + "\n".join(control_lines(message["result"]))
        return detail
    if tool == "StructuredOutput":  # A plan: its operations, never the reply it carries.
        planned = arguments.get("operations", {key: value for key, value in arguments.items() if key != "reply"})
        return iface_("Planned operations:") + "\n" + json.dumps(planned, indent=2, ensure_ascii=False)[:12000]
    detail = tool + "\n" + (arguments.get("code") or json.dumps(arguments, indent=2, ensure_ascii=False))
    if message.get("result"):
        detail += "\n\n" + iface_("Result:") + "\n" + json.dumps(message["result"], indent=2, ensure_ascii=False)[:12000]
    return detail


def following(message, count=4):
    """The transcript rows after ``message`` in the drawn chat (what a thinking row led to), or none."""
    from . import ui
    controller = ui._controller
    messages = controller.state["messages"] if controller is not None else ()
    index = next((i for i in range(len(messages) - 1, -1, -1) if messages[i] is message), None)
    return tuple(messages[index + 1:index + 1 + count]) if index is not None else ()
