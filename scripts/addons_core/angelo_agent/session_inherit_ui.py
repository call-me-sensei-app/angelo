# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Artist-facing UI helpers for session inheritance and proactive post-crash recovery banners.

Keeps ``session_inherit.py`` focused on sanitization, handoff budgeting, and barrier persistence
while providing:
* A collapsed human-readable summary (``details_text``) for the inherited ``info`` notice card.
* A live, non-persisted recovery banner (``recovery_banner_block``) shown immediately above the
  composer whenever a chat is waiting for its file, came from an unsaved crash, or switched away
  — disappearing automatically once continuity is restored.
* Keyboard focus transfer into the new chat's composer (``focus_composer``).

Main thread. No ``bpy`` at import.
"""

from . import document_identity
from .ui_text import iface_, n_

BANNER_SAFE_TITLE = n_("Your conversation is safe")
BANNER_UNSAVED_BODY = n_("This chat's scene wasn't saved before Angelo closed. Recover an Auto Save if one exists, or carry a summary into a new chat.")
BANNER_UNSAVED_ONLY = n_("This chat's scene wasn't saved before Angelo closed. Recover an Auto Save if one exists, or start a new chat.")
BANNER_WAITING_TITLE = n_("Waiting for {file}")
BANNER_WAITING_BODY = n_("Open {file} to pick up this chat where you left off, or carry a summary into a new chat on the open file.")
BANNER_WAITING_ONLY = n_("Open {file} to pick up this chat where you left off, or start a new chat on the open file.")
BANNER_SWITCHED_TITLE = n_("Switched to another file")
BANNER_SWITCHED_BODY = n_("Reopen the original file to resume this chat, or carry a summary into a new chat here.")
BANNER_SWITCHED_ONLY = n_("Reopen the original file to resume this chat, or start a new chat here.")
RECOVER_AUTOSAVE_LABEL = n_("Recover Auto Save…")
DETAILS_OBJECTIVE = n_("Objective: {value}")
DETAILS_STYLE = n_("Style: {value}")
DETAILS_GOAL = n_("Goal: {value}")
DETAILS_REQUESTS = n_("Recent requests:")
DETAILS_STEPS = n_("Planned steps:")
DETAILS_CRASH = n_("Interrupted turn: {done} done, {maybe} uncertain, {not_run} not run")
DETAILS_NOT_CARRIED = n_("Not carried over: {items}")
_DROPPED_LABELS = {
    "attachments": n_("Attachments"),
    "context_folders": n_("Context folders"),
    "script_consent": n_("Script consent"),
    "connection_switched": n_("Previous connection"),
}


def details_text(summary):
    """Human-readable summary for the collapsed Details disclosure on the inherited info card."""
    if not isinstance(summary, dict):
        return ""
    lines = []
    brief = summary.get("project_brief") if isinstance(summary.get("project_brief"), dict) else {}
    if isinstance(brief.get("objective"), str) and brief["objective"]:
        lines.append(iface_(DETAILS_OBJECTIVE, value=brief["objective"]))
    if isinstance(brief.get("style"), str) and brief["style"]:
        lines.append(iface_(DETAILS_STYLE, value=brief["style"]))
    if isinstance(summary.get("active_goal"), str) and summary["active_goal"]:
        lines.append(iface_(DETAILS_GOAL, value=summary["active_goal"]))
    reqs = [x for x in (summary.get("user_requests_newest_first") or ()) if isinstance(x, str) and x] if isinstance(summary.get("user_requests_newest_first"), list) else []
    if reqs:
        lines.append(iface_(DETAILS_REQUESTS))
        for item in reqs[:4]:
            lines.append("• " + item[:160])
    steps = [x for x in (summary.get("planned_steps") or ()) if isinstance(x, str) and x] if isinstance(summary.get("planned_steps"), list) else []
    if steps:
        lines.append(iface_(DETAILS_STEPS))
        for step in steps[:6]:
            lines.append("• " + step[:160])
    crash = summary.get("interrupted_turn")
    if isinstance(crash, dict):
        lines.append(iface_(DETAILS_CRASH,
                            done=len(crash.get("done")) if isinstance(crash.get("done"), list) else 0,
                            maybe=len(crash.get("may_have_applied")) if isinstance(crash.get("may_have_applied"), list) else 0,
                            not_run=len(crash.get("did_not_run")) if isinstance(crash.get("did_not_run"), list) else 0))
    dropped = summary.get("dropped_access")
    if isinstance(dropped, list) and dropped:
        labels = [iface_(_DROPPED_LABELS[k]) if k in _DROPPED_LABELS else str(k) for k in dropped if isinstance(k, str)]
        if labels:
            lines.append(iface_(DETAILS_NOT_CARRIED, items=", ".join(labels)))
    return "\n".join(lines)


def focus_composer():
    """Place keyboard focus in any visible chat composer after switching to an inherited chat."""
    try:
        import bpy
        from . import chat_view, console, live_windows
        for window in live_windows.windows(bpy.context.window_manager):
            for area in live_windows.areas(window):
                if console.is_chat(area):
                    chat_view._views.setdefault(area.session_uid, {})["focus_request"] = True
    except Exception:   # noqa: BLE001 - host tests without Blender UI
        pass


def recovery_banner_block(controller, width, size, line_height, expanded):
    """Live non-persisted recovery card shown immediately on waiting/unsaved/switched chats."""
    from . import chat_notices, document_offer, session_inherit, ui_kit_status
    awaited = getattr(controller, "awaited_file", None)
    invalid = bool(getattr(controller, "document_invalid", False))
    if awaited is not None and document_offer.standing(controller):
        return None   # The transcript's standing OFFER/CHANGED card already shows Continue + Continue in new chat.
    if awaited is None and not invalid:
        return None
    can_carry = session_inherit.can_inherit(controller)
    items = []
    if awaited is not None and not awaited.get("path"):
        title = iface_(BANNER_SAFE_TITLE)
        body = iface_(BANNER_UNSAVED_BODY if can_carry else BANNER_UNSAVED_ONLY)
        if can_carry:
            items.append((chat_notices.INHERIT_CHAT, controller.state["id"], iface_("Continue in new chat"), "primary"))
        items.append((chat_notices.RECOVER_AUTOSAVE, None, iface_(RECOVER_AUTOSAVE_LABEL), "secondary"))
        items.append((chat_notices.NEW_CHAT, None, iface_("New chat"), "secondary"))
    elif awaited is not None:
        name = document_identity._display(awaited["path"])
        title = iface_(BANNER_WAITING_TITLE, file=name)
        body = iface_(BANNER_WAITING_BODY if can_carry else BANNER_WAITING_ONLY, file=name)
        if can_carry:
            items.append((chat_notices.INHERIT_CHAT, controller.state["id"], iface_("Continue in new chat"), "primary"))
        items.append((chat_notices.RECOVER_AUTOSAVE, None, iface_(RECOVER_AUTOSAVE_LABEL), "secondary"))
        items.append((chat_notices.NEW_CHAT, None, iface_("New chat"), "secondary"))
    else:
        title = iface_(BANNER_SWITCHED_TITLE)
        body = iface_(BANNER_SWITCHED_BODY if can_carry else BANNER_SWITCHED_ONLY)
        if can_carry:
            items.append((chat_notices.INHERIT_CHAT, controller.state["id"], iface_("Continue in new chat"), "primary"))
        items.append((chat_notices.NEW_CHAT, None, iface_("New chat"), "secondary"))
    card = dict(kind="warn", title=title, body=body, actions=tuple(items), details=None,
                expanded=False, details_action=None, close=None)
    height, _ = ui_kit_status.notice(chat_notices._view(), chat_notices.MARGIN, 0,
                                     width - 2 * chat_notices.MARGIN, 1.0, None, False, **card)
    key = ("recovery_banner", controller.state["id"])
    return "notice_card", {"_notice_card": card}, (), height + chat_notices.GAP, key, 0
