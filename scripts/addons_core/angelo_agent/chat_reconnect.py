# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Connect options between the composer and the transcript in a disconnected saved chat."""

from typing import NamedTuple

from . import chat_welcome, chat_welcome_scroll, quick_connect, ui_tokens as tk
from .display_text import shown
from .ui_text import iface_


class Plan(NamedTuple):
    options: list
    buttons: list
    working: tuple | None
    height: float


def plan(view, ui, width, size):
    options = chat_welcome._options(ui)
    items = [(shown(option["label"]), option["action"], option["value"]) for option in options]
    buttons, height = chat_welcome._flow(view, items, width, size, x0=24)
    working = next(((mode, item) for mode, item in quick_connect._flows.items()
                    if item["phase"] not in {"failed", "done"}), None)
    button_height = height + 12 if buttons else 0
    return Plan(options, buttons, working, 44 if working else button_height)


def compact_height(size):
    return size + 4   # The least whole option row chat_welcome._option_blocks can draw.


def actions(layout):
    """The same Connect or Cancel actions when the saved chat needs to fold this row into +."""
    for option in layout.options:
        item, working, cancel = chat_welcome._option_status(option)
        value = option["value"]
        if cancel:
            yield iface_("Cancel"), cancel, (value, item["token"]) if cancel == "welcome_cancel" else value
        elif not working:
            yield shown(option["label"]), option["action"], value


def draw(view, state, layout, width, floor, room, size):
    if room < compact_height(size):
        state.pop("welcome_plan", None)
        state.update(welcome_offset=0, welcome_overflow=0)
        return
    if room < layout.height or (layout.working and width < 160):
        _draw_compact(view, state, layout.options, width, floor, room, size)
        return
    viewport = state["welcome_viewport"] = (0, floor, width, room)
    state.update(welcome_offset=0, welcome_overflow=0)
    hits, first = state["hits"], len(state["hits"])
    y = floor + 8
    view.shape(0, y - 4, width, layout.height - 8, tk.CANVAS)
    if layout.working:
        mode, item = layout.working
        chat_welcome.spinner(view, 32, y + 16)
        label = view.elide(quick_connect.feedback(mode, item), width - 160, size - 1)
        view.text(label, 48, y + 12, size - 1, tk.MUTED)
        cancel = iface_("Cancel")
        x = width - 48 - view.measure(cancel, size - 3)
        chat_welcome.pill_button(view, hits, cancel, x, y + 4, size - 3, "welcome_cancel", (mode, item["token"]))
    else:
        chat_welcome._draw_flow(view, hits, layout.buttons, y + layout.height - 12, size)
    hits[first:] = chat_welcome_scroll.keep(state, hits[first:], viewport, 0)


def _draw_compact(view, state, options, width, floor, room, size):
    viewport = state["welcome_viewport"] = (0, floor, width, room)
    inset, gap = 4, 10
    column = width - 2 * inset
    blocks, heights = chat_welcome._option_blocks(view, options, column, size, room)
    overflow = max(0, sum(heights) + max(0, len(heights) - 1) * gap - room)
    content = ("reconnect", state.get("scroll_key"))
    offset = chat_welcome_scroll.revealed(state, min(overflow, state.get("welcome_offset", 0)), overflow, viewport,
                                          content, edge=0)
    state.update(welcome_offset=offset, welcome_overflow=overflow)
    hits, y = state["hits"], floor + room + offset
    first = len(hits)
    with chat_welcome_scroll.clip(view, viewport):
        for (kind, value, lines), height in zip(blocks, heights):
            chat_welcome._draw_connect_block(view, state, kind, value, lines, (inset, y - height, column, height), size)
            y -= height + gap
        if overflow:
            from . import ui_kit_rows
            ui_kit_rows.draw_scrollbar(view, viewport, 1.0, room + overflow, room, offset)
    hits[first:] = chat_welcome_scroll.keep(state, hits[first:], viewport, offset)
