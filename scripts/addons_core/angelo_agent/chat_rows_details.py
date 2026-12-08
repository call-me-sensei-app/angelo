# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded LRU-cached technical details text for opened chat activity and thinking rows."""

from collections import OrderedDict
import hashlib
import json
import sys

from . import activity_text
from .legacy_names import current_tool_name
from .ui_text import iface_, language


def _locale():
    return language() if "bpy" in sys.modules else "en"

_DELEGATE = "angelo_delegate"
_APPROVAL_TOOLS = frozenset({
    "angelo_scene_program", "angelo_apply_recipe", "angelo_expand_recipe",
    "angelo_accept_preview", "angelo_discard_preview", "angelo_memory_update",
})
_DETAILS_CACHE_LIMIT = 256
_MAX_FINGERPRINT_BYTES = 65536
_details_cache = OrderedDict()


def clear_cache():
    """Drop cached detail text (called on redaction, session disposal, and add-on unregister)."""
    _details_cache.clear()


def _digest(value):
    """Compact content digest for cache keying without retaining references to ``value`` (None if uncacheable)."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > _MAX_FINGERPRINT_BYTES:
            return None
        return hashlib.blake2b(value.encode("utf-8", errors="replace"), digest_size=16).digest()
    try:
        raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        return None
    if len(raw) > _MAX_FINGERPRINT_BYTES:
        return None
    return hashlib.blake2b(raw.encode("utf-8", errors="replace"), digest_size=16).digest()


def _activity_body(tool, arguments, result):
    if tool == _DELEGATE:
        res = result or {}
        detail = iface_("Read-only question") + "\n" + arguments.get("task", "")
        return detail + "\n\n" + (res.get("reply") or res.get("error") or iface_("Waiting for the collaborator…"))
    if tool in _APPROVAL_TOOLS:
        from .agent_workspace_ui import control_lines
        from .approvals import approval_details
        detail = approval_details(tool, arguments)
        if result:
            detail += "\n\n" + iface_("Result read back from Angelo:") + "\n" + "\n".join(control_lines(result))
        return detail
    if tool == "StructuredOutput":  # A plan: its operations, never the reply it carries.
        planned = arguments.get("operations", {key: value for key, value in arguments.items() if key != "reply"})
        return iface_("Planned operations:") + "\n" + json.dumps(planned, indent=2, ensure_ascii=False)[:12000]
    detail = tool + "\n" + (arguments.get("code") or json.dumps(arguments, indent=2, ensure_ascii=False))
    if result:
        detail += "\n\n" + iface_("Result:") + "\n" + json.dumps(result, indent=2, ensure_ascii=False)[:12000]
    return detail


def _store(key, value):
    _details_cache[key] = value
    if len(_details_cache) > _DETAILS_CACHE_LIMIT:
        _details_cache.popitem(last=False)


def details(message, role, following=()):
    """The exact technical text behind a step (tool, arguments, result): shown only once it is opened.

    A thinking row shows its summary, or what the model's time led to when the runtime sent none
    (``live_progress.thinking_detail``; ``following`` are the rows after it). Cache entries store only
    rendered text keyed by content digest so superseded arguments/results are never retained."""
    running = message.get("status") == "running"
    if role != "activity":
        from .live_progress import thinking_detail
        if running:
            return thinking_detail(message, following)
        msg_text = message.get("text") or ""
        msg_sig = _digest(msg_text)
        nxt = next((row for row in following if row.get("role") != "thinking"), None)
        if isinstance(nxt, dict):
            nxt_args = nxt.get("arguments")
            nxt_args_sig = _digest(nxt_args) if nxt_args else ()
            nxt_ops = nxt_args.get("operations") if isinstance(nxt_args, dict) else None
            nxt_sig = (nxt.get("role"), nxt.get("tool"), bool(nxt.get("text")),
                       len(nxt_ops) if isinstance(nxt_ops, list) else None, nxt_args_sig)
        else:
            nxt_args_sig = ()
            nxt_sig = None
        if msg_sig is None or nxt_args_sig is None:
            return thinking_detail(message, following)
        key = ("thinking", msg_sig, message.get("duration_ms"), nxt_sig, _locale())
        cached = _details_cache.get(key)
        if cached is not None:
            _details_cache.move_to_end(key)
            return cached
        text = thinking_detail(message, following)
        _store(key, text)
        return text
    ended = activity_text.call_ended.detail(message) if message.get("ended") else ""   # Why a step the host ended did not run.
    arguments = message.get("arguments", {})
    result = message.get("result")
    tool = current_tool_name(message.get("tool", ""))
    if running:
        body = _activity_body(tool, arguments, result)
        return (ended + "\n\n" + body) if ended else body
    arg_sig = _digest(arguments)
    res_sig = _digest(result)
    if arg_sig is None or (result is not None and res_sig is None):
        body = _activity_body(tool, arguments, result)
        return (ended + "\n\n" + body) if ended else body
    key = ("activity", tool, arg_sig, res_sig, ended, _locale())
    cached = _details_cache.get(key)
    if cached is not None:
        _details_cache.move_to_end(key)
        return cached
    body = _activity_body(tool, arguments, result)
    text = (ended + "\n\n" + body) if ended else body
    _store(key, text)
    return text
