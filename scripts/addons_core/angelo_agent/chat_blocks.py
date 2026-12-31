# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The chat transcript and the cards after it as blocks to draw, one per row or card, each built on its own
(``chat_guard``): one that raises is a plain row (an approval a plain card that still answers), every other is built as
designed. Moved out of ``chat_view._draw_chat`` (its size pin)."""

from . import chat_guard, chat_history, chat_selection, turn_tail


def build(controller, ui, expanded, state, width, size, line_height, bubble_max_width):
    """``(role, message, rows, height, identity, bubble_width)`` for each shown message, in order."""
    from . import learn_rows, reply_overlay
    learn_rows.begin(controller, state)   # Teach me as you work, read once per draw: off, nothing of learn runs below.
    blocks = []
    messages = controller.state["messages"]
    shown = chat_guard.call("The shown rows", reply_overlay.shown, controller, messages) or messages
    page = chat_history.page(shown, state, controller.state["id"])
    dimmed, latest = _before_stopped(page), turn_tail.last_row(messages)
    from . import step_rows   # Show Report's one form for every row at this width (step_rows).
    state["step_report_form"] = chat_guard.call("Show Report's form", step_rows.form, page, width, size,
                                                default=step_rows.TEXT)   # i18n: a log line, never drawn
    for index, message in enumerate(page, state["history_range"][0]):
        identity = ((controller.state["id"], id(messages[index])) if index < len(messages)
                    else (controller.state["id"], message.get("_display_identity", id(message))))
        try:   # Everything a row's own fields decide stays inside the guard: a message that is no record is a row.
            if id(message) in dimmed:   # The model's last words before a stopped request read as done: muted.
                message = dict(message, _superseded=True)
            elif isinstance(message.get("stopped_request"), dict) and message is not latest:   # Its ways out are gone.
                message = dict(message, _past=True, _row=id(message))
            identity = message.get("call_id") or identity
            block = _block(controller, ui, message, identity, expanded, state, width, size, line_height,
                           bubble_max_width, messages, index)
        except Exception as error:   # noqa: BLE001 - one row never stops the chat (chat_guard).
            block = chat_guard.fallback_block(message, identity, error, width, size, line_height)
        if block is not None:
            blocks.append(block)
    return chat_guard.checked(blocks, width, size, line_height)   # Before grouping, which unpacks them (N7).


def _before_stopped(rows):
    """The model's last reply before each request the host stopped (``stopped_request``): its words were written
    before the failure, so they can read as done (UI/UX audit 2.2.0 AC-3); progress and notice rows between count not."""
    found = set()
    for index, row in enumerate(rows):
        if isinstance(row, dict) and isinstance(row.get("stopped_request"), dict):
            for earlier in reversed(rows[:index]):
                role = earlier.get("role") if isinstance(earlier, dict) else None
                if role == "assistant":
                    found.add(id(earlier))
                if role not in ("activity", "thinking", "system", "tool"):
                    break
    return found


def _block(controller, ui, message, identity, expanded, state, width, size, line_height, bubble_max_width,
           messages=None, row_index=None):
    from . import chat_notices, chat_replies, chat_rows, chat_view, console
    if message.get("withdrawn") is True:
        return None   # A steer no round answered: it is back in the tray (steering).
    from .request_rows import drawn_as_notice
    role = "system" if drawn_as_notice(message) else message["role"]   # Angelo's: a notice, with its Restore.
    if role == "tool" and message["text"].startswith("Approval required"):
        return None
    if role == "user":
        message, rows = _text_block(message, max(40, bubble_max_width - 32), size, line_height, chat_view, console)
        rendered_width = max(chat_view.measure(row.value + row.trailing_glyphs, size, shaped=False) for row in rows)
        bubble_width = min(bubble_max_width, rendered_width + 32)
        return ("user", message, rows, len(rows) * line_height + 24 + 40, identity, bubble_width)
    if role in {"activity", "thinking"}:  # Progress rows and work groups: chat_rows.
        from .approval_wait import awaiting
        waiting = awaiting(controller)   # The card is the truth (approval_wait): its step's row says it waits too.
        if waiting is not None and message.get("call_id") == waiting.id:
            message = dict(message, awaiting=True)
        return chat_rows.activity_block(message, role, identity, expanded, width, size, line_height, state,
                                        messages=messages, row_index=row_index)
    if role in {"system", "tool"} and (block := chat_rows.notice_block(message, identity, expanded, width, size,
                                                                       line_height)):
        return block
    if role == "system" and chat_notices.is_own_card(message):   # A state with a way out: a card with its pill.
        if chat_notices.closed(message, controller):
            return None   # The person closed it (chat_notices._CLOSABLE); the stored row is unchanged.
        return chat_notices.block(message, identity, message is turn_tail.last_row(controller.state["messages"]), ui, controller,
                                  width, size, line_height, expanded)
    if role in {"system", "tool"}:
        # Native notices and legacy tools share Codex's quiet activity rows.
        message, rows = _text_block(message, max(40, width - 60), size, line_height, chat_view, console)
        return ("notice", message, rows, len(rows) * line_height + 24, identity, 0)
    if role == "assistant" and not message.get("text"):
        return None   # Nothing to draw (a streamed reply held back so far, reply_overlay).
    if role == "error":  # A notice card, never a reply (chat_notices).
        return chat_notices.block(message, identity, message is turn_tail.last_row(controller.state["messages"]), ui, controller,
                                  width, size, line_height, expanded)
    # Markdown laid out once per reply text and width (chat_replies).
    return chat_replies.block(message, identity, console.display_text(message), width, size, line_height)


def _text_block(message, width, size, line_height, view, console):
    source = console.display_text(message)
    wrap_inputs = (width, size, view._font, view._scale)
    rows = chat_selection.wrap(source, *wrap_inputs)
    return dict(message, _transcript_text=source, _transcript_layout=(*wrap_inputs, line_height)), rows


def cards(controller, area, workspace_cards, expanded, state, width, size, line_height, flow_wrap, preview_available):
    """The blocks after the transcript: a pending approval (else the live progress row while it works) and the
    workspace's preview and job cards, each built on its own (REVIEW-CHAT-GUARD M2)."""
    from . import approval_wait, chat_card_draw, chat_rows, flow_chat, review_again
    blocks = []
    pending = approval_wait.awaiting(controller)   # The one call a card waits on; never also the live row.

    def approval():
        if flow_chat.is_run_review(pending):
            details = ("approval", pending.id) in expanded
            note = "\n".join(filter(None, (review_again.note(pending),   # Asked again: what changed,
                                            approval_wait.reason_text(controller, pending),   # why it asks in Auto,
                                            approval_wait.until_text(pending))))   # then until when it waits.
            ops, card_height = flow_chat.approval_layout(pending, 16, 0, width - 32, flow_wrap, line_height, details,
                                                         note, view=state)
            # Its action row's bottom above the block's (drawn from the block's top; 12 under the card): the pill
            # judges it as painted (approval_wait.action_under).
            row = next((op[1][1] for op in ops if op[0] == "hit" and op[2] == "decline"), None)
            return ("flow_approval", {"call": pending, "details": details, "note": note,
                                      "action_under": None if row is None else 12 + row + card_height},
                    (), card_height + 12, pending.id, 0)
        return chat_card_draw.approval_block(controller, pending, area, width, size, line_height, expanded, state)
    if pending is not None:
        blocks.append(chat_guard.card("An approval card", approval,   # i18n: a log line, never drawn
                                      lambda error: chat_guard.approval_block(pending, width, size, line_height,
                                                                              error)))
    elif controller.busy and not any(card.get("state") != "PREVIEW" for card in workspace_cards):
        blocks.append(chat_guard.card("The progress row",   # i18n: a log line, never drawn
                                      lambda: chat_rows.live_block(controller, width, size)))
    for card in workspace_cards:
        key = ("native_preview", card.get("preview_id")) if card.get("state") == "PREVIEW" else ("native_job", id(card))
        build = ((lambda card=card, key=key: chat_card_draw.preview_block(card, key, width, size, line_height, expanded,
                                                                         preview_available(card)))
                 if card.get("state") == "PREVIEW" else
                 (lambda card=card: chat_card_draw.job_block(card, width, size, line_height)))
        blocks.append(chat_guard.card("A workspace card", build, lambda error, card=card, key=key:   # i18n: a log line
                                      chat_guard.fallback_block(card, key, error, width, size, line_height)))
    from . import session_inherit_ui
    if getattr(controller, "awaited_file", None) is not None or getattr(controller, "document_invalid", False):
        blocks.append(chat_guard.card(
            "The recovery banner",   # i18n: a log line, never drawn
            lambda: session_inherit_ui.recovery_banner_block(controller, width, size, line_height, expanded),
            lambda _error: None))
    return [block for block in blocks if block is not None]
