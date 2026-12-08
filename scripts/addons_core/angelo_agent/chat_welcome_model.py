# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The empty chat's model notice: the current connection's status and its available actions."""

from . import ui_tokens as tk, welcome_fit
from .ui_text import iface_


def model_card(ui, controller, state):
    """The welcome's model card (``chat_start_states.model_card``), or None when the chat has a model."""
    from . import chat_start_states as states
    from .chat_settings import clean_options, selected_model
    options = clean_options(controller.state.get("options"))
    model = selected_model(controller)
    record = ui.connection_record(controller) if not (model or options["model"]) else None
    if not states.needs_model(model, options["model"], bool(record and record.get("method") == "TEAM")):
        return None
    expanded = states.EXPANDED in state.get("expanded", ())
    own = own_catalog_refusal(ui.catalogs(), controller)
    if own:   # The chat's own connection refused its models: say why, whole, whatever other connections offer.
        return states.model_card(states.FAILED, own, expanded)
    loading, error = ui.model_catalog_notice(controller)
    problem = states.model_problem(controller.selection_models, ui.model_choices(controller), loading, error,
                                   own_loading=states.own_models_loading(controller, ui.catalogs().loading))
    return states.model_card(problem, error, expanded) if problem else None


def own_catalog_refusal(catalog, controller):
    """The chat's own connection's refusal of its model list (``gemini_subscription.own_refusal``: an Angelo sentence
    the person must read whole, such as ``NO_CARBON`` or ``REVOKE_NOT_SAVED``), or None.

    Read from that connection's raw catalog error (else the chat's own list error), never from
    ``ui.model_catalog_notice``, which joins every connection's errors under their names: no sentence survives that
    whole, and another connection's models would otherwise hide it behind "Choose a model"."""
    from .gemini_subscription import own_refusal
    connection_id = controller.selection_connection_id
    raw = catalog.errors.get(connection_id) if connection_id else None
    from .chat_start_states import own_models_loading, route_error
    if own_models_loading(controller, catalog.loading):   # A new attempt (Retry) decides: not the last one's (r11).
        return None
    for error in (raw, route_error(controller, catalog.loading)):
        if error and own_refusal(str(error).strip()):
            return own_refusal(str(error).strip())
    return None


def notice(view, card, x, top, width, state, draw):
    """Lay out (``draw``: and draw) a kit notice on the chat canvas; its Details is the chat's expand action."""
    from . import chat_start_states as states
    from . import ui_kit_status
    pointer = dict(state)
    for name in ("hover", "pressed", "focus"):
        if pointer.get(name) == ("expand", states.EXPANDED):
            pointer[name] = (states.DETAILS, None)
    # The wide notice reserves 56 units for its mark and margins. Below the kit's 40-unit text floor,
    # use a full-width column so its copy and actions can still be read.
    if width < 56 + 40:
        height, hits = _stacked_notice(view, card, x, top, width, pointer, draw)
    else:
        height, hits = ui_kit_status.notice(view, x, top, width, 1.0, pointer if draw else None, draw, **card)
    if draw:
        state["hits"].extend((rect, "expand", states.EXPANDED) if action == states.DETAILS else (rect, action, value)
                             for rect, action, value in hits)
    return height, hits


def _stacked_notice(view, card, x, top, width, state, draw):
    from . import canvas_controls, ui_kit_status

    pad = welcome_fit.inset(width, 12, welcome_fit.word_width(view, card["title"], 14), 4)
    tx, inner = x + pad, width - 2 * pad
    y, text, buttons = top - pad, [], []

    def paragraph(value, size, colour):
        nonlocal y
        for line in welcome_fit.lines(view, value, inner, size):
            y -= size + 3
            text.append((line, tx, y + 3, size, colour))
        y -= 4

    paragraph(card["title"], 14, tk.TEXT)
    paragraph(card.get("body", ""), 13, tk.SUBTITLE)
    actions = list(card.get("actions", ()))
    if card.get("details"):
        actions.append((card["details_action"], card.get("details_value"), iface_(ui_kit_status.DETAILS), "secondary"))
    for action, value, label, style in actions:
        rows = welcome_fit.lines(view, label, inner - 8, 12)
        height = max(28, len(rows) * 15 + 8)
        rect = (tx, y - height, inner, height)
        buttons.append((rect, action, value, style, rows))
        y -= height + 6
    if card.get("expanded"):
        paragraph(card["details"], 11, tk.MUTED)
    height = top - y + pad
    if draw:
        view.shape(x, top - height, width, height, ui_kit_status.NOTICE_FILL, 10)
        for args in text:
            view.text(*args)
        for rect, action, value, style, rows in buttons:
            bx, by, bw, bh = rect
            primary = style == "primary"
            lit = canvas_controls.state_of(state, action, value) in {"hover", "pressed"}
            view.shape(*rect, tk.TEAL if primary else tk.PANEL_HOVER if lit else tk.HIGHLIGHT, 7)
            for i, line in enumerate(rows):
                view.text(line, bx + (bw - view.measure(line, 12)) / 2, by + bh - 14 - i * 15, 12,
                          tk.INK if primary else tk.TEXT)
    return height, [(rect, action, value) for rect, action, value, _, _ in buttons]
