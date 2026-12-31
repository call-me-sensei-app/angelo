# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Safe session inheritance: carry sanitized goals and progress into a new chat bound to the open file.

Payload extraction, audience filtering, redaction, and priority budgeting live in
``session_inherit_payload.py``; artist-facing recovery banners and disclosure formatting live in
``session_inherit_ui.py``. This module owns eligibility, durable ``state["session_handoff"]``
validation, persistent ``RecoveryBarrier.arm_inherit`` enforcement, narrow-setting preservation,
and creating the inherited chat. Main thread. No ``bpy`` at import.
"""

import copy
import json

from . import (
    approval_modes,
    chat_settings,
    conversation_title,
    document_identity,
    document_work,
    memory_spec,
    session_inherit_payload as payload,
    session_inherit_ui,
)
from .ui_text import UNTITLED, iface_, model_notice, n_

CONTINUED_FROM = n_("Continued from “{title}”. Context carried over; Angelo will inspect this file before editing.")
CONTINUED_TITLE = n_("Continued: {title}")
CONTINUED_UNTITLED = n_("Continued chat")
NOTHING_TO_INHERIT = n_("This chat has no conversation to continue yet.")
BUSY_TO_INHERIT = n_("Wait for the current turn to finish or stop it before continuing in a new chat.")
UNKNOWN_SOURCE = n_("That chat could not be found to continue from.")

MAX_TITLE_CHARS = payload.MAX_TITLE_CHARS
MAX_HANDOFF_CHARS = payload.MAX_HANDOFF_CHARS
_HANDOFF_HEADER = payload.HANDOFF_HEADER
_BARRIER_FACTS = ("This chat continued an earlier conversation with untrusted background history. Inspect the live "  # i18n: model-facing recovery barrier facts for inherited chat
                  "scene with a read tool before editing.")
_NARROW_MODES = frozenset({"READ_ONLY", "ASK"})


def _snapshot_if_eligible(source):
    """Atomically check eligibility and copy ``source.state`` under ``source.lock`` to avoid TOCTOU races."""
    lock = getattr(source, "lock", None)
    if lock is not None:
        with lock:
            err = inherit_error(source)
            if err is not None:
                return err, None
            return None, copy.deepcopy(getattr(source, "state", None) or {})
    err = inherit_error(source)
    if err is not None:
        return err, None
    return None, copy.deepcopy(getattr(source, "state", None) or {})


def _external_label_checked(state_dir, session_id):
    """Single atomic read of ``cli/clients.json``; fail closed on unreadable, corrupt, blank-key, or invalid entries."""
    import uuid
    from . import external_requests, kept_state
    fn = external_requests.external_label
    if getattr(fn, "__module__", "") != external_requests.__name__:
        try:
            return fn(state_dir, session_id) or ""
        except OSError:
            return "external"
    raw, reg_state = kept_state.read(external_requests.ClientRegistry(state_dir).path)
    if reg_state == kept_state.NONE:
        return ""
    if reg_state != kept_state.OK or not (isinstance(raw, dict) and isinstance(raw.get("clients"), dict)):
        return "external"
    matched = ""
    for label, entry in raw["clients"].items():
        if not (isinstance(label, str) and label.strip()) or not (isinstance(entry, dict) and isinstance(entry.get("session_id"), str)):
            return "external"
        try:
            if str(uuid.UUID(entry["session_id"])) == session_id:
                matched = label
        except (TypeError, ValueError):
            return "external"
    return matched


def _is_excluded_chat(controller):
    """Worker, hosted, or external MCP chats stay inside their own ownership boundaries."""
    if controller is None:
        return True
    if (getattr(controller, "remote_executor", None) is not None
            or getattr(controller, "hosted_in_worker", False) is True
            or getattr(controller, "chat_host", None) is not None
            or bool(getattr(controller, "external_client", ""))):
        return True
    state = getattr(controller, "state", None) or {}
    if state.get("external_app"):
        return True
    # Only query disk registry for unloaded/from-disk sources (avoiding disk I/O during live popover/banner redraws).
    if getattr(controller, "_from_disk", False) or not hasattr(controller, "external_client"):
        state_dir = getattr(getattr(controller, "telemetry", None), "directory", None)
        sid = state.get("id")
        if state_dir and isinstance(sid, str) and sid and _external_label_checked(state_dir, sid):
            return True
    msgs = state.get("messages") or ()
    return any(isinstance(m, dict) and m.get("request_kind") == "external_session" for m in msgs[:2])


def inherit_error(controller):
    """None when ``controller`` can be inherited now, else a translatable refusal message id."""
    if _is_excluded_chat(controller):
        return NOTHING_TO_INHERIT
    if getattr(controller, "busy", False) or bool(getattr(controller, "pending", None)):
        return BUSY_TO_INHERIT
    return None if document_work.holds_document_work(controller) else NOTHING_TO_INHERIT


def can_inherit(controller):
    """Whether ``controller`` is idle and holds conversation context eligible for Continue in New Chat."""
    return inherit_error(controller) is None


def _memory_scope_check(source, state, ui, state_dir):
    """Return ``(doc_key, profile_id, memory_mismatch)`` verifying both loaded and unloaded ``task_memory`` scope."""
    from pathlib import Path
    from . import memory_evidence, task_memory
    from_disk = bool(getattr(source, "_from_disk", False))
    doc_key = getattr(source, "document", None)
    if doc_key is None and ui is not None and callable(getattr(ui, "document_key", None)):
        doc_key = ui.document_key()
    directory = (getattr(getattr(source, "store", None), "directory", None)
                 or state_dir or getattr(getattr(source, "telemetry", None), "directory", None))
    profile_id = str(Path(directory).resolve()) if directory else None
    raw_mem = state.get("task_memory")
    if doc_key is None:
        return None, profile_id, from_disk
    if not (isinstance(raw_mem, dict) and raw_mem):
        return doc_key, profile_id, from_disk
    scoped = task_memory.read_memory(state, doc_key, profile_id=profile_id)
    if scoped.get("scope_mismatch"):
        return doc_key, profile_id, True
    if from_disk and str(scoped.get("stale_reason") or "").startswith("Document changed"):
        return doc_key, profile_id, True
    raw_proj = (raw_mem.get("scope") or {}).get("project") if isinstance(raw_mem.get("scope"), dict) else None
    scoped_proj = (scoped.get("scope") or {}).get("project")
    if raw_proj is not None or scoped_proj is not None:
        open_path = document_identity.document_path(ui) if ui is not None else ""
        expected = (memory_evidence.scope_token(["saved-project-path", str(Path(open_path).resolve())])
                    if open_path else None)
        if (raw_proj is not None and raw_proj != expected) or (scoped_proj is not None and scoped_proj != expected):
            return doc_key, profile_id, True
    return doc_key, profile_id, False


def build_handoff(source, ui=None, *, state=None, include_brief=True, state_dir=None, extra_dropped=()):
    """Return ``(title, model_text, summary_dict, brief_for_memory, steps_for_memory, crash_info, details)``."""
    if state is None:
        lock = getattr(source, "lock", None)
        if lock is not None:
            with lock:
                state = copy.deepcopy(getattr(source, "state", None) or {})
        else:
            state = copy.deepcopy(getattr(source, "state", None) or {})
    messages = state.get("messages") or []
    title = payload.source_title(source, state, ui)
    requests, omitted, reply = payload.extract_requests_and_reply(source, messages)
    doc_key, profile_id, memory_mismatch = _memory_scope_check(source, state, ui, state_dir)
    brief, steps = (({}, []) if memory_mismatch
                    else payload.public_memory_summary(source, state, doc_key=doc_key, profile_id=profile_id))
    effective_include_brief = bool(include_brief) and not memory_mismatch
    scoped_brief = brief if effective_include_brief else {}
    goal = payload.active_goal_objective(source, state, state_dir=state_dir)
    crash = payload.crash_summary(source, state)
    dropped = list(dict.fromkeys(list(payload.dropped_access_categories(source, state)) + list(extra_dropped)))
    summary = {}
    for k, v in (("user_requests_newest_first", requests), ("older_requests_omitted", omitted),
                 ("interrupted_turn", crash), ("project_brief", scoped_brief), ("active_goal", goal),
                 ("planned_steps", steps), ("last_assistant_reply", reply), ("dropped_access", dropped)):
        if v:
            summary[k] = v
    prior = state.get("session_handoff")
    if isinstance(prior, dict):
        summary = payload.merge_prior_handoff(
            summary, prior.get("summary"), source, include_brief=effective_include_brief,
            include_steps=not memory_mismatch, include_crash=bool(prior.get("inspection_required")))
    budget = MAX_HANDOFF_CHARS - len(_HANDOFF_HEADER)
    fitted, encoded = payload.fit_summary_json(summary, budget)
    return title, _HANDOFF_HEADER + encoded, fitted, scoped_brief, steps, crash, session_inherit_ui.details_text(fitted)


def build_handoff_payload(source, ui=None):
    """Backward-compatible ``(title, model_text)`` helper."""
    title, model_text, *_ = build_handoff(source, ui)
    return title, model_text


def clean_handoff(value):
    """Validate and re-sanitize a persisted ``state["session_handoff"]`` dict for ``SessionStore``."""
    if not isinstance(value, dict) or value.get("version") != 1:
        return None
    raw_summary = value.get("summary")
    if not isinstance(raw_summary, dict):
        return None
    summary = payload.sanitize_summary(None, raw_summary)
    if not isinstance(summary, dict):
        return None
    try:
        encoded = json.dumps(summary, ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None
    if len(encoded) > MAX_HANDOFF_CHARS:
        return None
    out = {
        "version": 1,
        "inspection_required": bool(value.get("inspection_required", False)),
        "had_crash": bool(value.get("had_crash", False)),
        "summary": summary,
    }
    if isinstance(value.get("source_title"), str) and len(value["source_title"]) <= MAX_TITLE_CHARS:
        out["source_title"] = conversation_title.clean_name(value["source_title"]) or UNTITLED
    if isinstance(value.get("may_have_applied"), list):
        out["may_have_applied"] = [s for x in value["may_have_applied"][:payload.MAX_CRASH_ITEMS]
                                   if isinstance(x, str) and (s := payload.sanitize_public(None, x, 160))]
    if isinstance(value.get("details_text"), str) and len(value["details_text"]) <= 4000:
        out["details_text"] = value["details_text"]
    return out


def arm_barrier(controller):
    """Arm ``RecoveryBarrier.arm_inherit`` on ``controller`` when ``inspection_required`` is still True."""
    handoff = (getattr(controller, "state", None) or {}).get("session_handoff")
    if not isinstance(handoff, dict) or handoff.get("inspection_required") is not True:
        return False
    barrier = getattr(controller, "recovery_barrier", None)
    if barrier is None:
        return False

    def mark_inspected():
        lock = getattr(controller, "lock", None)
        if lock is not None:
            with lock:
                h = controller.state.get("session_handoff")
                if isinstance(h, dict) and h.get("inspection_required"):
                    h["inspection_required"] = False
        else:
            h = controller.state.get("session_handoff")
            if isinstance(h, dict) and h.get("inspection_required"):
                h["inspection_required"] = False
        document_work.save_quietly(controller)

    maybe = handoff.get("may_have_applied") if handoff.get("had_crash") else None
    if hasattr(barrier, "arm_inherit"):
        barrier.arm_inherit(_BARRIER_FACTS, may_have_applied=maybe, on_cleared=mark_inspected)
    elif hasattr(barrier, "arm_continue"):
        barrier.arm_continue(_BARRIER_FACTS)
    return True


def ensure_barrier(controller):
    """Re-arm the inherited inspection barrier at request start if no scene read has cleared it yet."""
    barrier = getattr(controller, "recovery_barrier", None)
    if barrier is None or getattr(barrier, "_continue", None) is not None:
        return False
    return arm_barrier(controller)


def _same_document_scope(source_state, ui, source=None):
    """True only when ``source_state`` and the open document provably refer to the same document."""
    src_doc = document_identity.clean_record(source_state.get("document_file"))
    if src_doc is None:
        return False
    open_id, open_path, open_file = document_identity.open_document(ui)
    ctx = document_identity._open_context(ui)
    if ctx.get("conflicting"):
        return False
    src_path = src_doc.get("path") or ""
    if not src_path:
        if open_path or not (src_doc.get("id") and open_id and src_doc["id"] == open_id):
            return False
        same_live = (source is not None and not getattr(source, "_from_disk", False)
                     and getattr(source, "document", None) == ui.document_key())
        return bool(ctx.get("recovered_unsaved") or same_live)
    if not open_path or document_identity._canonical(src_path) != document_identity._canonical(open_path):
        return False
    return document_identity.same_document(
        src_doc["id"], src_path, open_id, open_path, src_doc["file"], open_file,
        **ctx, recorded_stamped=src_doc.get("stamped"), recorded_gen=src_doc.get("gen"))


def _preserve_narrow_settings(source_state, created, *, from_disk=False):
    """Keep narrow approval mode (READ_ONLY / ASK / Plan Mode) and effort/fast using canonical ``chat_settings`` & ``approval_modes``."""
    src_opts = (chat_settings.stored_options(source_state.get("options"))
                if from_disk else approval_modes.as_held(source_state))
    dst_opts = dict(chat_settings.stored_options(created.state.get("options")))
    if src_opts.get("approval") in _NARROW_MODES:
        dst_opts["approval"] = src_opts["approval"]
        if src_opts.get("planning") is True and src_opts["approval"] == "READ_ONLY":
            dst_opts["planning"] = True
            # Clamp plan_return conservatively to ASK across both loaded and unloaded Plan chats.
            dst_opts["plan_return"] = "ASK"
        else:
            dst_opts.pop("planning", None)
            dst_opts.pop("plan_return", None)
    if src_opts.get("effort"):
        dst_opts["effort"] = src_opts["effort"]
    if src_opts.get("fast") is True:
        dst_opts["fast"] = True
    if src_opts.get("model") and not dst_opts.get("model"):
        dst_opts["model"] = src_opts["model"]
    created.state["options"] = chat_settings.stored_options(dst_opts)
    approval_modes.held(created.state)


def _seed_task_memory(created, brief, steps):
    if not (brief or steps):
        return
    memory = created.state.get("task_memory")
    if not isinstance(memory, dict):
        return
    # Install a brand-new dict object so SessionStore._cleaned_memory()'s object-identity cache persists it.
    updated = copy.deepcopy(memory)
    mem_brief = dict(updated.get("brief") or {})
    for key in ("objective", "style", "units", "dimensions", "constraints"):
        if key in brief:
            mem_brief[key] = copy.deepcopy(brief[key])
    updated["brief"] = mem_brief
    if steps:
        updated["planned_steps"] = list(steps)[:memory_spec.MAX_STEPS]
    updated["stale"] = True
    updated["stale_reason"] = "inherited_chat"
    updated["verified_results"] = []
    created.state["task_memory"] = updated


def _lease_held_elsewhere(chat_path):
    """True when another live Angelo process holds the cross-platform OS lease for ``chat_path`` (strictly non-creating)."""
    from . import session_lease
    return session_lease.held_elsewhere(chat_path)


def _read_only_load(directory, session_id):
    """Read an unloaded chat file strictly read-only without mutating disk, leases, or C approval authority."""
    from pathlib import Path
    from . import session_journal, session_validation
    path = Path(directory) / "sessions" / f"{session_id}.json"
    if not path.is_file():
        return None, False
    if _lease_held_elsewhere(path):
        return None, True
    try:
        raw, _info = session_journal.read(path)
    except (OSError, ValueError):
        return None, False
    if not isinstance(raw, dict):
        return None, False
    state = {"version": 1, "id": session_id, "provider": "codex_subscription", "native_id": None,
             "context_slot": None, "connection_id": None, "model": "", "options": chat_settings.stored_options({}),
             "messages": [], "results": {}, "task_memory": {}, "document_file": None, "updated": 0}
    session_validation.header(raw, state, session_id=session_id)
    if isinstance(raw.get("title"), str):
        conversation_title.set_name(state, raw["title"])
    msgs, _ok = session_validation.messages(raw.get("messages", []))
    state["messages"] = msgs
    if isinstance(raw.get("results"), dict):
        state["results"] = copy.deepcopy(raw["results"])
    if isinstance(raw.get("task_memory"), dict):
        state["task_memory"] = copy.deepcopy(raw["task_memory"])
    if isinstance(raw.get("document_file"), dict):
        doc = document_identity.clean_record(raw["document_file"])
        if doc is not None:
            state["document_file"] = doc
    handoff = clean_handoff(raw.get("session_handoff"))
    if handoff is not None:
        state["session_handoff"] = handoff
    if isinstance(raw.get("options"), dict):
        state["options"] = chat_settings.stored_options(raw["options"])
    if isinstance(raw.get("connection_id"), str):
        state["connection_id"] = raw["connection_id"]
    if raw.get("external_app"):
        state["external_app"] = raw["external_app"]
    return state, False


def load_source_by_id(ui, session_id):
    """Resolve an explicit ``session_id`` from loaded controllers or strictly read-only from disk."""
    if not session_id:
        return ui.get_controller()
    loaded = getattr(ui, "_controllers", {}).get(session_id)
    if loaded is not None:
        return loaded
    sessions = getattr(ui, "_sessions", None)
    if sessions is None or session_id not in getattr(sessions, "records", {}):
        from .display_text import Text
        raise ValueError(Text(UNKNOWN_SOURCE))
    state_dir = ui.state_directory()
    state, leased_elsewhere = _read_only_load(state_dir, session_id)
    if leased_elsewhere:
        from .display_text import Text
        raise ValueError(Text(BUSY_TO_INHERIT))
    if state is None:
        from .display_text import Text
        raise ValueError(Text(UNKNOWN_SOURCE))
    from types import SimpleNamespace
    from . import activity_rows
    ext_client = _external_label_checked(state_dir, session_id)
    secrets = [v for v in (getattr(ui, "_memory_keys", None) or {}).values() if isinstance(v, str) and v]
    for ctrl in (getattr(ui, "_controllers", None) or {}).values():
        for key in activity_rows.redaction_keys(ctrl):
            if key not in secrets:
                secrets.append(key)

    def redact_fn(value):
        text = str(value)
        for key in secrets:
            text = text.replace(key, "[REDACTED]")
        return text

    return SimpleNamespace(state=state, busy=False, pending={}, _native_preview_cards=(),
                           remote_executor=None, hosted_in_worker=False, chat_host=None,
                           external_client=ext_client, attachments=(), context_folders=(),
                           _script_consent=None, telemetry=SimpleNamespace(directory=state_dir),
                           lock=None, redact=redact_fn if secrets else None, _from_disk=True)


def _inherited_title(title):
    """Build a canonical persisted chat title without stacking LTR prefixes or RTL/Arabic suffixes."""
    if not title or title == UNTITLED:
        return conversation_title.clean_name(iface_(CONTINUED_UNTITLED)) or UNTITLED
    # Strip any already-applied prefix or suffix from localized CONTINUED_TITLE (handles LTR and visual Arabic).
    prefix, _sep, suffix = iface_(CONTINUED_TITLE, title="\x00").partition("\x00")
    base = title
    p_clean, s_clean = prefix.strip(), suffix.strip()
    if p_clean and base.startswith(p_clean):
        base = base[len(p_clean):].strip()
    if s_clean and base.endswith(s_clean):
        base = base[:-len(s_clean)].strip()
    base = base or title
    formatted = iface_(CONTINUED_TITLE, title=base)
    return conversation_title.clean_name(formatted) or UNTITLED


def inherit_into_new_chat(source, ui):
    """Create a new chat bound to the open document carrying bounded, audience-safe context from ``source``."""
    refusal, src_state = _snapshot_if_eligible(source)
    if refusal is not None:
        from .display_text import Text
        raise ValueError(Text(refusal))
    same_doc = _same_document_scope(src_state, ui, source=source)
    state_dir = ui.state_directory() if callable(getattr(ui, "state_directory", None)) else None
    src_conn = src_state.get("connection_id")
    create_kwargs, switched_conn = {}, False
    if src_conn and callable(getattr(ui, "find_connection", None)) and callable(getattr(ui, "connection_ready", None)):
        rec = ui.find_connection(src_conn)
        if rec and ui.connection_ready(rec):
            create_kwargs["connection_id"] = src_conn
        else:
            switched_conn = True
    extra_dropped = ("connection_switched",) if switched_conn else ()
    title, handoff_text, summary, brief, steps, crash, details = build_handoff(
        source, ui, state=src_state, include_brief=same_doc, state_dir=state_dir, extra_dropped=extra_dropped)
    try:
        created = ui.create_session(**create_kwargs) if create_kwargs else ui.create_session()
    except TypeError:
        created = ui.create_session()
    _preserve_narrow_settings(src_state, created, from_disk=bool(getattr(source, "_from_disk", False)))
    created.set_document(ui.document_key())
    if same_doc:
        _seed_task_memory(created, brief, steps)
    prior_handoff = src_state.get("session_handoff") if isinstance(src_state.get("session_handoff"), dict) else None
    had_crash = bool(crash) or bool(prior_handoff and prior_handoff.get("had_crash") and prior_handoff.get("inspection_required"))
    maybe_items = list((crash or {}).get("may_have_applied") or ())
    if not maybe_items and prior_handoff and prior_handoff.get("had_crash") and prior_handoff.get("inspection_required"):
        maybe_items = list(prior_handoff.get("may_have_applied") or ())
    created.state["session_handoff"] = clean_handoff({
        "version": 1,
        "source_title": title,
        "inspection_required": True,
        "had_crash": had_crash,
        "may_have_applied": maybe_items,
        "summary": summary,
        "details_text": details,
    })
    from .display_text import Text
    title_field = Text(UNTITLED) if title == UNTITLED else title
    conversation_title.set_name(created.state, _inherited_title(title))
    document_identity.remember(created, ui, persist=False)
    safe_handoff = payload.redact_fail_closed(created, handoff_text) or _HANDOFF_HEADER + "{}"
    row = {"role": "system", **model_notice(safe_handoff, CONTINUED_FROM, title=title_field)}
    created.emit("message", row)
    created.pump_events()
    arm_barrier(created)
    sessions = getattr(ui, "_sessions", None)
    if sessions is not None and created.state.get("id") in getattr(sessions, "records", {}):
        sessions.update(created.state)
        sessions.save()
    document_work.save_quietly(created)
    session_inherit_ui.focus_composer()
    return created
