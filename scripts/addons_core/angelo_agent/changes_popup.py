# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One message's box in the Changes popup (``ui.ANGELO_OT_show_changes``), drawn on its own so a report that cannot be
read never stops the popup (``chat_guard``). Moved out of ui.py unchanged otherwise (its size pin)."""

from .chat_changes import file_report, scene_change_report
from .ui_text import iface_


def draw_message(box, message, title):
    """``title``: the chat's own name for the tool that reported (``chat_view.tool_title``)."""
    box.label(text=title(message))
    if message["result"].get("partial_changes_possible"):
        box.label(text="Operation failed; partial changes may remain.", icon='ERROR')
        box.label(text="Inspect or restore the request snapshot before retrying.")
    rb = message["result"].get("file_rollback")
    if isinstance(rb, dict) and any(rb.get(k) for k in ("restored", "removed_created", "changed_outside", "failed")):
        box.label(text="Rolled-back files:", icon='FILE_REFRESH')
        for path in (rb.get("restored") or ())[:20]:
            box.label(text=iface_("Restored: {path}", path=path), translate=False)
        for path in (rb.get("removed_created") or ())[:20]:
            box.label(text=iface_("Removed created: {path}", path=path), translate=False)
        for path in (rb.get("changed_outside") or ())[:20]:
            box.label(text=iface_("Changed outside (kept): {path}", path=path), icon='ERROR', translate=False)
        for item in (rb.get("failed") or ())[:20]:
            label = item.get("path", str(item)) if isinstance(item, dict) else str(item)
            box.label(text=iface_("Restore failed: {path}", path=label), icon='ERROR', translate=False)
    files = file_report(message["result"])
    if files is not None:
        for path in files["written"]:
            box.label(text=iface_("Written: {path}", path=path), translate=False)
        for path in files["deleted"]:
            box.label(text=iface_("Deleted: {path}", path=path), translate=False)
        if message["result"].get("journaled") is True:
            box.label(text="Restoring a snapshot reverts this file; Undo doesn't.")
        else:
            box.label(text="Check the workspace files and request snapshot journal.")
        if scene_change_report(message["result"]) is None:
            return
    changes = scene_change_report(message["result"])
    if changes is None:
        return
    for record in changes["added"][:40]:
        box.label(text="+ " + record["name"] + " · " + record["type"], translate=False)  # Scene data.
    for record in changes["removed"][:40]:
        box.label(text="− " + record["name"], translate=False)
    for record in changes["modified"][:40]:
        box.label(text="~ " + record["name"] + " · " + ", ".join(record["fields"]), translate=False)
    if changes["truncated"]:
        box.label(text="Large scene: details truncated.")
