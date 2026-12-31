# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Guided Coach Mode runtime boundary, prompt contract, and preview-card helpers (no bpy at import).

Coach Mode lets Angelo guide a person step-by-step while the person performs every edit manually:
* ``is_coaching`` / ``is_coaching_id`` query ``learn_option`` from memory only once loaded (never importing
  ``learn_*`` eagerly and never touching disk).
* ``is_read_only`` extends the chat's Read-only boundary to Coach Mode without overwriting the user's saved
  approval preference (``AUTO_BOUNDED`` / ``ASK``), so leaving Coach Mode restores it immediately.
* ``observed`` / ``observed_id`` inject ``{"coach_mode": "COACH"}`` into ``turn_context`` ONLY while Coach
  Mode is active (0 extra bytes in ``OFF`` and ``WATCH`` modes).
* ``COACH_NOTE`` travels via ``approval_note`` ONLY while Coach Mode is active, overriding Director and
  one-line reply rules across every provider without growing the static system prompt.
* ``remember_preview`` / ``activity_arguments`` preserve staged program operations on committed
  ``angelo_accept_preview`` activity rows so Learn Mode cards are never lost after accepting a preview.
"""

import sys
import threading

from .chat_settings import clean_options

OBSERVED = "coach_mode"
COACH = "COACH"
COACH_REFUSAL = (
    "Coach Mode is active (read-only). Scene and file edits are disabled so the person builds it themselves; "
    "do not retry mutations. Guide them step-by-step and use read-only inspection tools or angelo_coach_guide."
)
COACH_REVOKE = "Coach Mode was turned on (read-only); no queued change was applied"
# Model-facing English, never translated. Delivered via approval_note ONLY while Coach Mode is active (0 B when OFF/WATCH).
COACH_NOTE = (
    "Guided Coach Mode (overrides Director/1-line reply rules; Manual UI is visible). "
    "Design a custom step-by-step lesson for whatever the person asks to learn. "
    "Inspect the live scene first (angelo_scene_search, angelo_scene_object, angelo_read_data, angelo_view) "
    "so 3D reference shapes fit their actual objects. "
    "Give ONE concrete manual step at a time: target object, mode switch (Tab, 1/2/3), Blender menu path + OS shortcut, "
    "exact numeric/F9 settings, and expected visual result. "
    "When spatial drawing, shaping, or placement helps, call read-only angelo_coach_guide (look up via "
    "angelo_agent_capabilities family TOOLS if deferred; Codex code mode: tools.more__angelo_coach_guide) to display "
    "3D viewport reference shapes with steps, current_step, shortcut, and optional highlight_control ('card:action') "
    "+ spotlight_hint to frame the exact studio card button, or LIST_LESSONS to see built-in offline interactive tutorials. "
    "Ask the person to try the step and reply when ready; then inspect their scene (angelo_scene_object, angelo_view) "
    "and call angelo_coach_guide measure_fit when a 3D reference shape is active to give concrete, encouraging, "
    "geometry-accurate feedback before updating or clearing the guide and advancing current_step."
)


def _learn_option():
    """Return the loaded ``learn_option`` module if already imported, else None (never imports ``learn_*``)."""
    return sys.modules.get(__package__ + ".learn_option")


def is_coaching(controller):
    """Whether ``controller`` is currently in Coach Mode (memory only, no disk I/O)."""
    if controller is None:
        return False
    mod = _learn_option()
    if mod is None:
        return False
    fn = getattr(mod, "coaching", None)
    return bool(fn(controller)) if callable(fn) else False


def is_coaching_id(chat_id):
    """Whether ``chat_id`` is currently in Coach Mode (memory only, for ``turn_context``)."""
    if not chat_id:
        return False
    mod = _learn_option()
    if mod is None:
        return False
    fn = getattr(mod, "coaching_id", None)
    if callable(fn):
        return bool(fn(chat_id))
    ui = sys.modules.get(__package__ + ".ui")
    controllers = getattr(ui, "_controllers", None) or {}
    controller = controllers.get(chat_id)
    if controller is None:
        shown = getattr(ui, "_controller", None)
        if shown is not None and (getattr(shown, "state", None) or {}).get("id") == chat_id:
            controller = shown
    return is_coaching(controller) if controller is not None else False


def is_read_only(controller):
    """Whether ``controller`` must refuse scene/file mutations: explicit Read only OR active Coach Mode."""
    if controller is None:
        return False
    state = getattr(controller, "state", None)
    options = state.get("options") if isinstance(state, dict) else None
    return clean_options(options)["approval"] == "READ_ONLY" or is_coaching(controller)


def read_only_error(controller, default_message):
    """Coach-specific refusal when Coach Mode is enforcing read-only, else ``default_message``."""
    return COACH_REFUSAL if is_coaching(controller) else default_message


def observed(controller):
    """The observation state field while ``controller`` is coaching, else empty dict (0 extra bytes)."""
    return {OBSERVED: COACH} if is_coaching(controller) else {}


def observed_id(chat_id):
    """``observed`` by chat id for ``turn_context`` (0 extra bytes when OFF or WATCH)."""
    return {OBSERVED: COACH} if is_coaching_id(chat_id) else {}


def revoke_pending_mutations(controller, read_only_tools=None):
    """Cancel queued/pending non-read-only calls when entering Coach Mode (mirrors Read only switch)."""
    if controller is None or not hasattr(controller, "pending"):
        return
    if read_only_tools is None:
        from .tool_specs import READ_ONLY_TOOLS
        read_only_tools = READ_ONLY_TOOLS
    from .one_file_target import deferred_import, revoke_delivery, settle_revoked
    lock = getattr(controller, "lock", None)
    if lock is not None:
        lock.acquire()
    try:
        for check in getattr(controller, "_folder_admissions", {}).values():
            if not check.settled and not check.call.revoked:
                check.call.revoked, check.call.delivery_refusal = COACH_REVOKE, "READ_ONLY"
        calls = list(controller.pending.values())
        for call in calls:
            if deferred_import(call):
                revoke_delivery(controller, call, COACH_REVOKE, "READ_ONLY")
    finally:
        if lock is not None:
            lock.release()
    finish = getattr(controller, "finish_tool", None)
    for call in calls:
        if deferred_import(call):
            if threading.current_thread() is threading.main_thread():
                settle_revoked(controller, call)
        elif (not call.executing or call.staging) and call.name not in read_only_tools and callable(finish):
            finish(call, {"error_code": "READ_ONLY", "error": COACH_REVOKE})


def remember_preview(call, descriptor):
    """Pin the staged program metadata on an ``angelo_accept_preview`` call before its preview record is consumed."""
    if call is None or not isinstance(descriptor, dict):
        return
    program = descriptor.get("arguments")
    if isinstance(program, dict) and isinstance(program.get("operations"), list):
        call._accepted_preview_program = program
    source_id = descriptor.get("call_id")
    if isinstance(source_id, str) and source_id:
        call._accepted_preview_call_id = source_id


def activity_arguments(controller, call, program=None):
    """Build the transcript activity row's ``arguments``, preserving staged operations on accepted previews."""
    if call.program_arguments is not None:
        return dict(call.arguments, program=call.program_arguments)
    if call.name != "angelo_accept_preview":
        return call.arguments
    staged = getattr(call, "_accepted_preview_program", None)
    source_id = getattr(call, "_accepted_preview_call_id", None)
    if staged is None and isinstance(program, dict) and isinstance(program.get("operations"), list):
        staged = program
    preview_id = call.arguments.get("preview_id") if isinstance(call.arguments, dict) else None
    cards = getattr(controller, "_native_preview_cards", None)
    card = cards.get(preview_id) if isinstance(cards, dict) and preview_id else None
    if isinstance(card, dict):
        if staged is None and isinstance(card.get("arguments"), dict) and isinstance(card["arguments"].get("operations"), list):
            staged = card["arguments"]
        if not source_id and isinstance(card.get("call_id"), str) and card["call_id"]:
            source_id = card["call_id"]
    if staged is None:
        return call.arguments
    updated = dict(call.arguments, program=staged)
    if source_id:
        updated["preview_call_id"] = source_id
    return updated
