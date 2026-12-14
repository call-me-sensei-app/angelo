# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Draft access without activating or reconstructing an editor buffer.

A draft is ``(body, caret)`` with the caret a character index into ``body``, as ``ConsoleLine.current_character``
reads and writes it (RNA converts to and from the native UTF-8 byte offset). Only the ``console.history_append``
operator takes its ``current_character`` as a byte offset: ``console_byte_offset`` converts for it.
"""


def console_byte_offset(body, caret):
    """The UTF-8 byte offset ``console.history_append(current_character=...)`` expects for a character caret."""
    return len(body[:max(0, caret)].encode("utf-8"))


def space_key(space):
    """A console ``space``'s key in the saved buffers: its own session number (Space.session_uid), never given to
    another editor in this session."""
    return space.session_uid if space is not None else None


def chat_draft_line(space):
    """The chat's draft line in a Console ``space``, or None: its agent input in the native build
    (``SpaceConsole.coding_agent_input``, also while the space shows Python); without it (a stock binary), the last
    line while the space shows the chat."""
    if hasattr(space, "coding_agent_input"):
        return space.coding_agent_input
    return space.history[-1] if space.language == "angelo" and space.history else None


def read_chat_draft(space, buffers):
    line = chat_draft_line(space)
    if line is not None:
        return line.body, line.current_character
    if hasattr(space, "coding_agent_input") or space.language == "angelo":
        return None
    saved = buffers.get(space_key(space), {}).get("angelo") if buffers else None
    return saved["history"][-1] if saved and saved["history"] else None


def write_chat_draft(space, draft, buffers):
    line = chat_draft_line(space)
    if line is None and hasattr(space, "coding_agent_input"):
        return
    if line is not None:
        line.body, line.current_character = draft
        return
    saved = buffers.get(space_key(space), {}).get("angelo") if buffers else None
    if saved and saved["history"]:
        saved["history"][-1] = draft


def restore_unsent(controller, *, active, spaces, saved, read, write):
    """Put a message that never reached the agent back where the person types; True when it was put back.

    ``controller.unsent_draft`` is set by ``pump_events`` and consumed here once.
    A draft the person has already started is never overwritten: their
    message stays in the transcript and the notice asks them to send it again.
    """
    text, controller.unsent_draft = controller.unsent_draft, None
    text, mark = _resolved_draft(controller, text)   # An unsent Go: only the person's notes go back (plan_mode.rst, N2).
    if not text:
        return False
    draft = (text, len(text))  # The caret after the text (a character index, as ConsoleLine.current_character).
    if not active:
        if saved.get(controller.state["id"], ("", 0))[0]:
            return False
        saved[controller.state["id"]] = draft
        _apply_draft_mark(controller, mark, "", text)
        return True
    restored = False
    for space in spaces:
        current = read(space)
        if current is not None and not current[0]:
            write(space, draft)
            restored = True
    if restored:
        _apply_draft_mark(controller, mark, "", text)
    return restored


def failed_request(controller, message=None):
    """``(text, references)`` of the person's own request whose turn failed, while that failure is the chat's latest
    row (``turn_tail``: past what the turn's end added; ``message``, when given, must be that row) and it was not put back yet; else None. A turn the person stopped,
    a message that never left (``restore_unsent`` puts that back by itself), an error after the turn ended (a refused
    send keeps its draft) or Angelo's own request has nothing to put back; nor has one sent again (``chat_resend``)."""
    rows = controller.state.get("messages") or []
    recovery = getattr(controller, "_resend_recovery", None)
    if recovery is not None:
        found = recovery.request(controller, message)
        if found is not None:
            return found
    outcome = getattr(controller, "turn_outcome", None)
    from .turn_tail import last   # Its error, past what the turn's end added after it (review of 04c159c S5).
    from .write_refusal_notice import is_write_notice
    index = last(rows)
    error = rows[index] if index is not None else None
    if (error is None or error.get("role") != "error" or (message is not None and error is not message)
            or any(error is vars(controller).get(name) for name in ("_put_back_row", "_resent_row"))
            or not outcome or outcome[0] != "failed"
            or outcome[1] or outcome[2] or outcome[3] > len(rows) or index >= outcome[3]
            or any(not is_write_notice(row) for row in rows[outcome[3]:])):
        return None
    return request_before_error(rows, index)


def request_row_before_error(rows, index):
    """The person's own request row preceding error ``rows[index]``, or None."""
    from .request_rows import own_words, starts_request
    if not 0 <= index < len(rows) or rows[index].get("role") != "error":
        return None
    # Rebuild the relationship from the history BEFORE this error. The controller's current
    # index may already name a later request; a steer belongs to its original request instead.
    # Stop at the first request start, even when it is a host/worker/external request.
    request = next((row for row in reversed(rows[:index]) if starts_request(row)), None)
    return request if own_words(request) else None


def request_before_error(rows, index):
    """Rebuild one error's request owner from retained history, never a mutable current-controller index."""
    from .request_rows import IMAGE_ONLY_TEXT
    request = request_row_before_error(rows, index)
    if request is None:
        return None
    text = str(request.get("text") or "")
    return ("" if text == IMAGE_ONLY_TEXT else text), [dict(r) for r in request.get("references") or () if isinstance(r, dict)]


def _failed_request_row(controller, message=None):
    rows = controller.state.get("messages") or []
    from .turn_tail import last
    index = last(rows)
    if index is None or (message is not None and rows[index] is not message):
        return None
    return request_row_before_error(rows, index)


def failed_request_from_plan(controller, message=None):
    """Whether the failed request for ``message`` originated from a Plan Edit draft (``from_plan``)."""
    recovery = getattr(controller, "_resend_recovery", None)
    if recovery is not None and recovery.request(controller, message) is not None:
        return bool(getattr(recovery, "from_plan", False))
    request = _failed_request_row(controller, message)
    return bool(request is not None and request.get("from_plan") is True)


def _resolved_draft(controller, text, *, from_plan=False, request_row=None):
    """Pure lookup of ``(text, mark)`` to restore without mutating ``options['plan_draft']``."""
    from .planning_state import draft_for
    state = getattr(controller, "state", None) if isinstance(getattr(controller, "state", None), dict) else {}
    return draft_for(state.get("messages"), text, from_plan=from_plan, request=request_row)


def _apply_draft_mark(controller, mark, current_text, final_text):
    """Bind a restored Plan Edit ``mark`` to ``final_text`` only when notes actually went back into the composer."""
    if not final_text or not hasattr(controller, "set_options"):
        return
    from .planning_state import marked, merge_marks
    state = getattr(controller, "state", None) if isinstance(getattr(controller, "state", None), dict) else {}
    existing = (state.get("options") or {}).get("plan_draft") if isinstance(state.get("options"), dict) else None
    prior = existing if (current_text.strip() and marked(existing, current_text)) else None
    if mark is None:
        if existing is not None and prior is None:
            controller.set_options(plan_draft=None)
        return
    bound = merge_marks(prior, mark, draft=final_text)
    if bound is not None:
        controller.set_options(plan_draft=bound)


def _appended(current, text):
    """``text`` after a draft the person has typed, on its own line; never in place of it."""
    body = (current.rstrip("\n") + "\n" + text) if current and text else (current or text)
    return body[:32000], min(len(body), 32000)


def put_back(controller, *, active, spaces, saved, read, write):
    """The person's "Put message back" on a failed turn's notice (``chat_notices``): its words go after whatever is in
    the composer now (never over it) and its attachments back beside any there now, up to the per-message limit. Never
    sends anything. True when something was put back."""
    found = failed_request(controller)
    if found is None:
        return False
    text, references = found
    request_row = _failed_request_row(controller)
    if request_row is not None:
        from .request_rows import IMAGE_ONLY_TEXT
        row_text = str(request_row.get("text") or "")
        if row_text != (IMAGE_ONLY_TEXT if not text else text):
            request_row = None
    text, mark = _resolved_draft(controller, text, from_plan=failed_request_from_plan(controller),
                                 request_row=request_row)
    from .turn_tail import last_row
    controller._put_back_row = last_row(controller.state["messages"])   # Its pill goes: once is what was asked.
    from .references import MAX_IMAGES
    held = {reference.get("id") for reference in controller.attachments}
    for reference in references:
        if len(controller.attachments) < MAX_IMAGES and reference.get("id") not in held:
            controller.attachments.append(reference)
            held.add(reference.get("id"))
    if hasattr(controller, "version"):
        controller.version += 1
    if not text:
        return True
    if not active:
        current_text = saved.get(controller.state["id"], ("", 0))[0]
        new_draft = _appended(current_text, text)
        saved[controller.state["id"]] = new_draft
        _apply_draft_mark(controller, mark, current_text, new_draft[0])
        return True
    restored = False
    applied_pair = None
    for space in spaces:
        current = read(space)
        if current is not None:
            new_draft = _appended(current[0], text)
            write(space, new_draft)
            if applied_pair is None:
                applied_pair = (current[0], new_draft[0])
            restored = True
    if restored and applied_pair is not None:
        _apply_draft_mark(controller, mark, applied_pair[0], applied_pair[1])
    return restored or bool(references)
