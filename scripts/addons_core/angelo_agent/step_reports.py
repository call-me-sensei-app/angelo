# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A finished step whose tool has a report card of its own (a check's or an export's verdict) opens it again from
its row: Show Report, a text link before the row's chip, opens the card from the step's result. Without it the
person's way back to what went wrong, once the card is closed or in a later session, was the step's raw details.

Each such tool names its card module in ``CARDS``; the module has ``KIND`` and ``from_step(result, context,
controller)`` (the step's chat), which returns the card, or None when the result can't make one. A tool without a
card shows no link, and a step that has not finished, or whose result carries no verdict, shows none either.
``chat_rows`` draws the link and ``chat_view`` dispatches its click. doc/angelo/agent_chat.rst, "Transcript
activity".
"""

from . import activity_text
from .legacy_names import current_tool_name
from .ui_text import iface_, n_

ACTION = "step_report"
LABEL = n_("Show Report")
CARDS = {"angelo_skeleton_check": "skeleton_report_card",   # tool -> card module (KIND, from_step)
         "angelo_engine_export": "engine_export_card"}


def card_name(message):
    """The card module's name of ``message``'s tool when its step finished with a verdict, else None. Imports
    nothing, so drawing a row never loads a card."""
    name = CARDS.get(current_tool_name(message.get("tool") or ""))
    result = message.get("result")
    if (name is None or not message.get("call_id") or not isinstance(result, dict)
            or not isinstance(result.get("verdict"), str)
            or activity_text.step_status(message) not in activity_text.FINISHED):
        return None
    return name


def link_width(view, size, form):
    """How wide Show Report is drawn in ``form`` (``step_rows.TEXT`` or ``ICON``) at the chat's text ``size``."""
    return 20 * size / 14 if form == "icon" else view.measure(iface_(LABEL), size - 1)


def link(view, state, message, right, centre, size):
    """Draw Show Report ending at ``right`` on a step that has a report; returns the right edge left for the title.
    Its form is the chat's (``state["step_report_form"]``, ``step_rows.form``): the words, or a page icon with the
    same words as its tooltip on every row of a chat too narrow for them. Its hit goes before the row's own (the
    first hit under the pointer takes the click)."""
    if card_name(message) is None:
        return right
    from . import canvas_controls, ui_tokens as tk
    call, scale, form = message["call_id"], size / 14, state.get("step_report_form", "text")
    width = link_width(view, size, form)
    lit = canvas_controls.state_of(state, ACTION, call) in {"hover", "pressed"}
    colour = tk.LINK_HOVER if lit else tk.LINK
    drawn = state.setdefault("step_report_links", {})   # Read by the GUI fixtures only.
    if form == "icon":
        _page(view, right - width / 2, centre, scale, colour)
        state["hits"].append(((right - width - 2, centre - 12, width + 4, 24), ACTION, call))
        canvas_controls.label(state, ACTION, call, LABEL)
        drawn[call] = "icon"
        return right - width - 10
    label, text_size = iface_(LABEL), size - 1
    x, baseline = right - width, centre - text_size * 0.36
    view.text(label, x, baseline, text_size, colour)
    view.stroke(x, baseline - 3, right, baseline - 3, colour, 1)
    state["hits"].append(((x - 4, centre - 12, width + 8, 24), ACTION, call))
    canvas_controls.style(state, ACTION, call, "link")
    drawn[call] = label
    return x - 12


def _page(view, x, y, scale, colour):
    """A report page centred on (``x``, ``y``): its outline with a folded corner and three lines of text."""
    w, h, fold = 10 * scale, 13 * scale, 3.5 * scale
    left, right, top, bottom = x - w / 2, x + w / 2, y + h / 2, y - h / 2
    corners = ((left, bottom), (left, top), (right - fold, top), (right, top - fold), (right, bottom), (left, bottom))
    for a, b in zip(corners, corners[1:]):
        view.stroke(a[0], a[1], b[0], b[1], colour, 1.2)
    for row in range(3):
        line_y = top - (5 + row * 2.6) * scale
        view.stroke(left + 2.2 * scale, line_y, right - 2.2 * scale, line_y, colour, 1)


def open_card(controller, call_id, context=None):
    """Open the report card of the step ``call_id`` in ``controller``'s chat; a card of the same kind is replaced.
    Returns whether a card opened."""
    import bpy
    from . import card_host
    context = context or bpy.context
    message = next((m for m in reversed(controller.state["messages"]) if m.get("call_id") == call_id
                    and m.get("role") == "activity"), None)
    name = card_name(message) if message is not None else None
    if name is None:
        return False
    import importlib
    module = importlib.import_module("." + name, __package__)
    card = module.from_step(message["result"], context, controller)
    if card is None:
        return False
    if card_host.is_active(module.KIND):
        card_host.close("replaced")
    from . import card_scene
    card_host.request(card, scope=card_scene.resolve(context))   # The scene its report reads (W-20).
    card_host.pump(lambda: True)
    return True
