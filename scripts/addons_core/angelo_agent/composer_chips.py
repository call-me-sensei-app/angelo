# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Retained composer rows and their scroll band, above the draft or the waiting toolbar.

At or above ``MIN_CHIP_HEIGHT`` (16 layout units), goal/plan status rows and attachment/tool chips compact to fit
the scrollable tray while keeping every drawn control reachable by pointer, wheel and Tab; controls that still
cannot fit horizontally (or any row when the band drops below ``MIN_CHIP_HEIGHT``) overflow into **+ > This chat**
via ``chat_band_overflow``.
"""

import math

from . import canvas_controls, chat_goal, chat_guard, chat_layout, chat_welcome_scroll, chosen_tools
from . import learn_chip, planning_card, scroll_input, ui_tokens as tk
from .ui_text import iface_


COMPACT_HEIGHT, COMPACT_GAP, EDGE, TOOLBAR_GAP = 24, 6, 2, 4
LABEL_SIZE, LABEL_BASELINE = 12, 4
MIN_CHIP_HEIGHT = 2 * (LABEL_SIZE - LABEL_BASELINE)  # The label's ascent fits above its compact baseline.
TIGHT_DRAFT_PAD = 3


def status_rows(controller):
    return tuple(module for label, module in (("The goal chip", chat_goal), ("The plan chip", planning_card),
                                              ("The learn chip", learn_chip))
                 if chat_guard.call(label, module.chip_shown, controller, default=False))


def count(controller, width):
    _, columns, _ = chat_layout.chip_columns(width)
    chips = len(controller.attachments) + len(getattr(controller, "chosen_tools", ()) or ())
    return len(status_rows(controller)) + math.ceil(chips / columns)


def compact_height(controller, height, geometry, rows):
    """Keep a complete chip above the toolbar before reserving any additional rows."""
    toolbar = chat_welcome_scroll.COMPOSER_TOOLBAR
    if not rows:
        return toolbar
    _, bottom, _, _ = geometry["rect"]
    row_height = COMPACT_HEIGHT
    least = tray_bottom(geometry) - bottom + row_height + EDGE
    whole = max(toolbar, least) + (rows - 1) * (row_height + COMPACT_GAP)
    room = height - bottom - 8 - chat_welcome_scroll.MIN_ROOM
    return min(whole, max(toolbar, least, room), max(toolbar, height - bottom))


def minimum_top(rows, line_height):
    """Top of a composer with tight margins, one draft row and room to use a retained chip."""
    return (2 * EDGE + chat_layout.BUTTON + TOOLBAR_GAP + line_height + TIGHT_DRAFT_PAD
            + (MIN_CHIP_HEIGHT + EDGE if rows else 0))


def fit_height(controller, geometry, height, natural, rows, draft_rows, line_height, header, waiting):
    """Fit the composer below the shared header and transcript budget, keeping retained rows in their own band."""
    bottom = geometry["rect"][1]
    if waiting and chat_welcome_scroll.composer_gives_way(height - header, bottom + natural + 8):
        geometry["compact"] = True
        return compact_height(controller, height - header, geometry, rows)
    room = height - header - bottom
    if natural <= room:
        return natural

    field = natural - rows * chat_layout.CHIP_PITCH
    compact = bool(rows) and room - field < chat_layout.CHIP_HEIGHT + EDGE
    row_height = COMPACT_HEIGHT if compact else chat_layout.CHIP_HEIGHT
    one_row = row_height + EDGE if rows else 0
    if room - field < one_row:
        least_field = tray_bottom(geometry) - bottom + draft_rows * line_height + TIGHT_DRAFT_PAD
        chip_min = MIN_CHIP_HEIGHT + EDGE if rows else 0
        shortfall = max(0, least_field + chip_min - room)
        # Spend the decorative bottom margins before cutting the draft or its chip controls.
        x, _, width, h = geometry["rect"]
        shift = min(shortfall, max(0, bottom - EDGE))
        geometry["rect"] = x, bottom - shift, width, h
        geometry["toolbar_y"] -= shift
        room += shift
        inset = geometry["toolbar_y"] - (bottom - shift) - chat_layout.BUTTON / 2
        shrink = min(max(0, inset - EDGE), shortfall - shift)
        geometry["toolbar_y"] -= shrink
        least_field -= shrink
        field = min(max(0, room), max(least_field, min(field, room - one_row)))
        geometry["tight_field"] = True
    pitch = row_height + (COMPACT_GAP if compact else chat_layout.CHIP_PITCH - chat_layout.CHIP_HEIGHT)
    reserve = max(0, min(room - field, (rows - 1) * pitch + one_row)) if rows else 0
    geometry.update(chip_height=reserve, chip_compact=compact)
    return field + reserve


def tray_bottom(geometry):
    return geometry["toolbar_y"] + chat_layout.BUTTON / 2 + TOOLBAR_GAP


def draw(view, state, controller, geometry, height, width, rows):
    state.pop("chip_hits", None)
    status = status_rows(controller) if rows else ()
    refs = controller.attachments
    choices = list(getattr(controller, "chosen_tools", ()) or ())
    if not rows:
        state.pop("chip_tray", None)
        return
    inset, columns, chip_width = chat_layout.chip_columns(width)
    cx, bottom, cw, _ = geometry["rect"]
    top = bottom + height - EDGE
    first = len(state["hits"])
    waiting = geometry.get("compact")
    reserve = geometry.get("chip_height")
    if not waiting and reserve is None:
        state.pop("chip_tray", None)
        _draw_rows(view, state, controller, refs, choices, status, inset, columns, chip_width, width, top - 6,
                   chat_layout.CHIP_HEIGHT, chat_layout.CHIP_PITCH, compact=False)
        state["chip_hits"] = state["hits"][first:]
        return
    tray_floor = tray_bottom(geometry) if waiting else bottom + height - reserve
    band = (cx, tray_floor, cw, max(0, top - tray_floor))
    # Below MIN_CHIP_HEIGHT (16 units), labels and close targets no longer fit cleanly: omit the tray and let
    # chat_band_overflow expose every retained status, attachment and chosen-tool control in + > This chat.
    if band[3] < MIN_CHIP_HEIGHT:
        state.pop("chip_tray", None)
        return
    compact = bool(waiting or geometry.get("chip_compact"))
    row_height = min(COMPACT_HEIGHT, band[3]) if compact else min(chat_layout.CHIP_HEIGHT, band[3])
    compact = compact or row_height < chat_layout.CHIP_HEIGHT
    gap = COMPACT_GAP if compact else chat_layout.CHIP_PITCH - chat_layout.CHIP_HEIGHT
    pitch = row_height + gap
    maximum = max(0, rows * pitch - gap - band[3])
    previous = state.get("chip_tray") or {}
    focus = state.get("focus")
    session = controller.state["id"]
    scroll = 0
    if previous.get("session") == session:
        scroll = min(previous["scroll"], maximum)
        if focus and (previous.get("reveal") == focus or previous["focus"] != focus or previous["rect"] != band):
            plan = dict(previous, scroll=previous["drawn_scroll"])
            scroll = chat_welcome_scroll.band_scroll(plan, focus, scroll, maximum, band[3], 0)
    with chat_welcome_scroll.clip(view, band):
        _draw_rows(view, state, controller, refs, choices, status, inset, columns, chip_width, width, top + scroll,
                   row_height, pitch, compact=compact)
        if maximum:
            from . import ui_kit_rows
            ui_kit_rows.draw_scrollbar(view, band, 1.0, band[3] + maximum, band[3], scroll)
    hits = state["hits"]
    hits[first:] = chat_welcome_scroll.keep(state, hits[first:], band, scroll, plan_key="chip_tray")
    state["chip_tray"].update(drawn_scroll=scroll, max_scroll=maximum, session=session)


def wheel(event, state, area, x, y, scale):
    tray = state.get("chip_tray")
    if not tray or not tray["max_scroll"] or event.type not in scroll_input.SCROLL_EVENTS:
        return False
    rx, ry, w, h = tray["rect"]
    if h <= 0 or not (rx <= x <= rx + w and ry <= y <= ry + h):
        return False
    delta = scroll_input.view_up(event, min(h, chat_layout.CHIP_PITCH), scale)
    tray.pop("reveal", None)
    old = tray["scroll"]
    tray["scroll"] = max(0, min(tray["max_scroll"], old - delta))
    if tray["scroll"] != old:
        state["chip_scroll_gen"] = state.get("chip_scroll_gen", 0) + 1
        chat_welcome_scroll.cancel_band_arm(state, "chip_tray")
    area.tag_redraw()
    return True


def reachable(state, width, height):
    """Controls the drawn chip tray keeps reachable by pointer, wheel or Tab."""
    tray = state.get("chip_tray")
    if tray is not None:
        bx, _, bw, bh = tray["rect"]
        if bh < MIN_CHIP_HEIGHT or bw <= 0:
            return frozenset()
        return frozenset((action, value) for rect, action, value in tray["hits"]
                         if rect[3] > 0 and rect[0] + rect[2] > max(0, bx) and rect[0] < min(width, bx + bw))
    chip_hits = state.get("chip_hits")
    if not chip_hits:
        return frozenset()
    drawn = {(action, value): rect for rect, action, value in chip_hits}
    return frozenset((action, value) for rect, action, value in state.get("hits", ())
                     if (action, value) in drawn and rect == drawn[(action, value)])


def _draw_rows(view, state, controller, refs, choices, status, inset, columns, w, width, top, h, pitch, compact):
    from .chat_composer import LABELS

    for module in status:
        module.draw_chip(view, state, controller, inset, top - h, width - 2 * inset, height=h)
        top -= pitch
    store = getattr(controller, "references", None)
    for index, item in enumerate([*refs, *choices]):
        row, column = divmod(index, columns)
        x = inset + column * (w + chat_layout.CHIP_GAP)
        y = top - h - row * pitch
        is_ref = index < len(refs)
        shape = (x, y, w, h)
        view.shape(*shape, tk.BUBBLE if is_ref else tk.TEAL, 9)
        if not is_ref:
            view.shape(x + 1, y + 1, w - 2, h - 2, tk.TEAL_TINT, 8)
        action = "remove_reference" if is_ref else "remove_chosen"
        value = index if is_ref else index - len(refs)
        name, meta, problem = _copy(item, is_ref, store)
        tx = x + 8
        if is_ref and not compact and w >= chat_layout.CHIP_MIN_WIDTH:
            _picture(view, item, x + 4, y + 4)
            tx = x + 4 + chat_layout.CHIP_PICTURE + 8
        room = x + w - chat_layout.CHIP_CLOSE - tx
        view.text(view.elide(name, room, LABEL_SIZE), tx, y + (h / 2 - LABEL_BASELINE if compact else 23), LABEL_SIZE)
        if not compact:
            view.text(view.elide(meta, x + w - 10 - tx, tk.TYPE_MICRO), tx, y + 8, tk.TYPE_MICRO,
                      tk.WARNING if problem else tk.MUTED if is_ref else tk.TEAL)
        close_h = min(h, 27)
        close_bottom = y + h - close_h
        view.icon("close", x + w - 12, close_bottom + close_h / 2)
        if problem or is_ref and str(item.get("mime", "")).startswith("image/"):
            target = (canvas_controls.INFO, problem) if problem else ("open_reference", value)
            state["hits"].append(((x, y, w - chat_layout.CHIP_CLOSE, h), *target))
            if not problem:
                canvas_controls.label(state, *target, LABELS["open_reference"])
        state["hits"].append(((x + w - chat_layout.CHIP_CLOSE, close_bottom, chat_layout.CHIP_CLOSE, close_h),
                              action, value))
        canvas_controls.label(state, action, value, LABELS[action])


def _copy(item, is_ref, store):
    from .chat_composer import CHIP_META, UNREADABLE, kind_label, size_text

    if not is_ref:
        label, kind = chosen_tools.chip(item)
        return label, iface_(kind), None
    problem = store.problem(item) if store is not None and hasattr(store, "problem") else None
    meta = (iface_(UNREADABLE) if problem
            else iface_(CHIP_META, kind=iface_(kind_label(item.get("kind"))), size=size_text(item["bytes"])))
    return item["name"], meta, problem


def _picture(view, reference, x, y):
    from .chat_rows import kind_icon
    from .studio_media_tiles import picture

    size = chat_layout.CHIP_PICTURE
    view.shape(x, y, size, size, tk.PANEL_HOVER, 6)
    image = str(reference.get("mime", "")).startswith("image/")
    if not (image and reference.get("path") and picture(reference["path"], (x + 1, y + 1, size - 2, size - 2))):
        kind = "look" if image else "create" if reference.get("kind") == "asset" else "file"
        kind_icon(kind, x + size / 2, y + size / 2, tk.MUTED)
