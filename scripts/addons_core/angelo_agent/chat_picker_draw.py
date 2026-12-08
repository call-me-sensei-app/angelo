# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Draw the composer pickers from chat_popovers' layout. Hidden rows are Tab stops, never pointer hits."""

import time

from . import canvas_controls, canvas_rtl, chat_cover_input, chat_fast_confirm, scissor_rect, ui_tokens as tk
from . import chat_popovers as picker
from .chat_hit_testing import clip_rect
from .chat_settings import APPROVALS, adaptive_enabled, clean_options, last_turn_effort, selected_model
from .ui_text import iface_, join


def draw(view, state, controller, width, height, ui, context):
    """Lay out and paint the native picker, then register the cover of any tooltip drawn over it."""
    popup = state["popover"]
    kind = popup["kind"]
    options = clean_options(controller.state.get("options"))
    model = selected_model(controller)
    fast_supported = picker.supports_fast(model)
    if kind == "fast_confirm" and (not fast_supported or model["id"] != popup.get("confirm_model")):
        kind = popup["kind"] = "controls"
    claude = controller.selection_provider.startswith("claude_")
    rows, model_footer, footer_size = None, None, None
    approval_rows, approval_heights, rule = (), (), ()
    if kind == "models":
        choices = ui.model_choices(controller)
        loading, error = ui.model_catalog_notice(controller)
        notice = error or (iface_("Loading connected models…") if loading else
                           iface_("No models available. Refresh to retry.") if not choices else "")
        model_footer = model_footer_content(view, notice, claude, loading, controller.busy, width, height)
        footer_size = model_footer_size(model_footer)
        rows = picker.model_rows(choices, options["model"], controller.selection_connection_id, popup.get("query", ""),
                                 popup.get("collapsed", ()))
        popup["cursor"] = picker.keep_cursor(popup, rows)
    elif kind == "approval":
        approval_rows, approval_heights, rule = approval_content(view, controller, options["approval"], width)
    # The control's own anchor, or + when the toolbar folded it.
    anchor = state.get(picker.POPOVER_ANCHORS.get(kind, "picker_anchor")) or state.get(
        "picker_anchor", (width - 210, 28, 130, 28))

    def wrap_warning(value, room):
        return view.wrap(value, room, 12, view._font)

    explanation, needed = chat_fast_confirm.measured(kind, claude, width, wrap_warning, controller.busy)
    geometry = picker.popup_layout(kind, width, height, anchor, scroll=popup.get("scroll", 0), busy=controller.busy,
                                   claude=claude, rows=rows, search=True, floor=state.get("add_bottom"), needed=needed,
                                   approval_heights=approval_heights, approval_footer=len(rule) * 15 + 12,
                                   model_footer=footer_size)
    rect = geometry["rect"]
    if popup.get("drawn_rect") not in (None, rect):
        popup.pop("pending", None)   # A press made on the old layout releases on nothing.
    popup.update(layout=geometry, drawn_rect=rect, scroll=geometry.get("scroll", 0))
    region = context.region
    popup["drawn_region"] = (region.width, region.height, view.ui_scale()) if region is not None else None
    state["popup_rect"] = rect
    x, y, w, h = rect
    view.shape(*rect, tk.HIGHLIGHT, 15)
    view.shape(x + 1, y + 1, w - 2, h - 2, tk.MENU, 14)
    tip = None
    with scissor_rect.clip(*view._scissor(x + 1, y + 1, w - 2, h - 2)) as clipping:
        shown = canvas_rtl.drawn(tuple(value / view._scale for value in clipping.rect))

        def hit(rect, action, value=None):
            visible = clip_rect(rect, shown)
            visible = clip_rect(visible, (0, 0, width, height)) if visible else None
            if visible:
                state["popup_hits"].append((visible, action, value))

        def centered(value, cx, baseline, size=13, color=None):
            view.text(value, cx - view.measure(value, size) / 2, baseline, size, color)

        if kind == "models":
            tip = models(view, popup, rows, model_footer, hit)
        elif kind == "controls":
            reduce_motion = getattr(context.preferences.view, "use_reduce_motion", False)
            reasoning(view, popup, controller, model, options, hit, reduce_motion)
        elif kind == "fast_confirm":
            chat_fast_confirm.draw(popup, geometry, explanation, rect, view.text, view.shape, centered, hit, wrap_warning)
        elif kind == "approval":
            approvals(view, popup, options["approval"], approval_rows, rule, hit)
    if tip:   # A model row's tip shows for keyboard focus too: never handed to the pointer's window tooltip then.
        _cover_tip(view, state, *tip, width, height, keyboard=bool(popup.get("keyboard")))
    if (kind == "controls" and fast_supported and popup.get("hover") == ("popup_fast", None)
            and time.monotonic() - popup.get("hover_time", 0) > 0.45):
        anchor = next((rect for rect, action, _ in state["popup_hits"] if action == "popup_fast"), None)
        popup["tooltip_shown"] = True
        if anchor:
            label = iface_("Fast mode · On") if options["fast"] else iface_("Fast mode · Off")
            hint = join((label, iface_("Priority tier · may cost more")), "\n")
            _cover_tip(view, state, anchor, hint, width, height)


def _cover_tip(view, state, anchor, message, width, height, keyboard=False):
    """Paint ``message`` beside ``anchor`` and cover what it painted. A tip the keyboard asked for stays in the picker
    (the window's tooltip follows the pointer, which may rest on another row); one the window took covers nothing
    here (``tip`` returns None; window tooltip r7, MUST 3)."""
    if rect := canvas_controls.tip(view, anchor, message, 1.0, width, height, keep_anchor=True,
                                   allow_window=not keyboard):
        chat_cover_input.popover_tip(state, rect)


def _lines(view, value, width, size):
    return [view.elide(line.rstrip(), width, size)
            for line, _ in view.wrap(value, max(1, width), size, view._font)]


def approval_content(view, controller, approval, width):
    """Measure every choice and the current policy at the popover's own width."""
    from .chat_cards import script_rule

    w = picker.popup_width(width)
    choices = [(mode, _lines(view, iface_(name), w - 36, 13)) for mode, (name, _) in APPROVALS.items()]
    rule = _lines(view, script_rule(controller, approval), w - 26, 11)
    if controller.busy:
        rule = _lines(view, iface_("Applies to queued / future changes"), w - 26, 11) + rule
    return choices, tuple(max(picker.APPROVAL_ROW, len(lines) * 15 + 10) for _, lines in choices), rule


def model_footer_content(view, notice, claude, loading, busy, width, height):
    """Measure the footer actions so the compact viewport can show a complete label at once."""
    w = picker.popup_width(width)
    labels = []
    if claude:
        labels.append(("popup_custom_model", iface_("Enter native model ID…"), None))
    labels.append(("popup_refresh", iface_("Refreshing…") if loading else iface_("Refresh models"), "reset"))
    actions = []
    line_cap = max(1, int((height - 16 - 2 * picker.PICKER_INSET - 8) / 12))
    for action, label, icon in labels:
        icon = icon if view.measure(label, 12) <= w - 40 else None
        lines = _lines(view, label, w - 22 - (18 if icon else 0), 11)
        actions.append((action, lines[:line_cap], icon, max(28, min(len(lines), line_cap) * 12 + 8)))
    notes = _lines(view, str(notice), w - 24, 11)[:2] if notice else []
    if busy:
        notes = _lines(view, iface_("Applies to your next message"), w - 24, 11) + notes
    return actions, notes


def model_footer_size(footer):
    actions, notes = footer
    return picker.FOOTER_PAD + 2 + sum(item[3] for item in actions) + 15 * len(notes), max(item[3] for item in actions)


class Controls:
    """Register actions in reading order, and paint only the part that is on screen."""

    def __init__(self, view, popup, hit):
        self.view, self.popup, self.hit = view, popup, hit
        self.focus = picker.key_focus({"popover": popup}) if popup.get("keyboard") else None
        self.stops, self.tip = [], None

    def control(self, rect, action, value=None, *, scrolls=False, highlight=True):
        target = (action, value)
        self.stops.append((target, rect, scrolls))
        area = self.popup["layout"]["list_rect"] if scrolls else self.popup["layout"]["rect"]
        visible = clip_rect(rect, area)
        if visible is None:
            return None
        self.hit(visible, action, value)
        if highlight and (self.popup.get("hover") == target or self.focus == target):
            self.view.shape(*rect, tk.HIGHLIGHT, 8)
        return visible

    def finish(self):
        self.popup["picker_stops"] = self.stops
        focus = self.popup.get("tab_focus")
        if focus is not None and not any(target == focus for target, _, _ in self.stops):
            self.popup.pop("tab_focus", None)
            if self.popup["kind"] == "models":
                self.popup.update(cursor=None, cursor_key=None)


def models(view, popup, rows, footer, hit):
    geometry = popup["layout"]
    x, y, w, h = geometry["rect"]
    popup["rows"] = rows
    popup["names"] = {("popup_select_model", row["value"]): " · ".join(filter(None, (row["name"], row["account"])))
                      for row in rows if row["kind"] in {"model", "default"}}
    controls = Controls(view, popup, hit)
    if geometry["heading_shown"]:
        view.text(view.elide(iface_("Select model"), w - 24, 13), x + 12, y + h - 22, 13, tk.MUTED)
    if not geometry["search_scrolls"]:
        _search(view, popup, controls)
    with scissor_rect.clip(*view._scissor(*geometry["list_rect"])):
        if geometry["search_scrolls"]:
            _search(view, popup, controls)
        for index, row in enumerate(rows):
            _model_row(view, controls, geometry, index, row)
        if geometry["footer_scrolls"]:
            _model_footer(view, controls, geometry, footer)
    if not geometry["footer_scrolls"]:
        _model_footer(view, controls, geometry, footer)
    controls.finish()
    _scrollbar(view, geometry)
    return controls.tip


def _search(view, popup, controls):
    geometry = popup["layout"]
    rect = geometry["search_rect"]
    if controls.control(rect, "popup_search", scrolls=geometry["search_scrolls"], highlight=False):
        x, y, w, h = rect
        focused = popup.get("tab_focus") == ("popup_search", None)
        view.shape(x, y, w, h, tk.TEAL if focused else tk.HIGHLIGHT, 7)
        view.shape(x + 1, y + 1, w - 2, h - 2, tk.CANVAS, 6)
        query = popup.get("query", "")
        label = query or iface_("Search models or providers")
        view.text(view.elide(label, w - 12, 12), x + 6, y + 9, 12, tk.TEXT if query else tk.MUTED)


def _model_row(view, controls, geometry, index, row):
    x, y, w, height = rect = picker.model_row_rect(geometry, index)
    kind = row["kind"]
    if kind == "empty":
        if not clip_rect(rect, geometry["list_rect"]):
            return
    else:
        target = ("popup_group" if kind == "provider" else "popup_select_model", row["value"])
        visible = controls.control(rect, *target, scrolls=True)
        if visible is None:
            return
    if kind == "provider":
        view.icon("chevron", x + 10, y + height / 2, tk.MUTED)
        count = str(row["count"])
        count_width = view.measure(count, 11) + 10
        name_width = w - 24
        if view.measure(row["name"], 12) + count_width <= name_width:
            name_width -= count_width
            view.text(count, x + w - count_width, y + height / 2 - 5, 11, tk.MUTED)
        view.text(view.elide(row["name"], name_width, 12), x + 18, y + height / 2 - 5, 12, tk.MUTED)
        return
    subtitle = view.elide(row["subtitle"], w - 16, 12) if height >= 40 and row["subtitle"] else ""
    baseline = y + height / 2 + (3 if subtitle else -5)
    reserve = 24 if row["selected"] else 8
    view.text(view.elide(row["name"], w - 8 - reserve, 13), x + 8, baseline, 13)
    if subtitle:
        view.text(subtitle, x + 8, baseline - 17, 12, tk.MUTED)
    if kind != "empty" and row["account"] and subtitle != row["subtitle"]:
        if target == (controls.focus or controls.popup.get("hover")):
            controls.tip = visible, row["account"]
    if row["selected"]:
        view.icon("check", x + w - 13, baseline + 5, tk.TEXT)


def _model_footer(view, controls, geometry, footer):
    x, _, w, _ = geometry["rect"]
    top = geometry["footer_bottom"] + geometry["footer_height"]
    scrolls = geometry["footer_scrolls"]
    actions, notes = footer
    for line in notes:
        view.text(line, x + 12, top - 12, 11, tk.MUTED)
        top -= 15
    for action, lines, icon, height in actions:
        top -= height
        rect = (x + 5, top, w - 10, height - 2)
        if controls.control(rect, action, scrolls=scrolls):
            if icon:
                view.icon(icon, x + 17, top + height / 2, tk.MUTED)
            for i, line in enumerate(lines):
                view.text(line, x + (29 if icon else 11), top + (height + len(lines) * 12) / 2 - 12 - i * 12,
                          11, tk.MUTED)


def approvals(view, popup, chosen, rows, rule, hit):
    geometry = popup["layout"]
    x, y, w, h = geometry["rect"]
    controls = Controls(view, popup, hit)
    if geometry["heading_shown"]:
        view.text(view.elide(iface_("Approvals"), w - 24, 13), x + 12, y + h - 25, 13, tk.MUTED)

    def footer():
        top = geometry["footer_bottom"] + geometry["footer_height"]
        for i, line in enumerate(rule):
            view.text(line, x + 13, top - 13 - i * 15, 11, tk.MUTED)

    with scissor_rect.clip(*view._scissor(*geometry["list_rect"])):
        for i, (mode, lines) in enumerate(rows):
            rx, ry, rw, rh = rect = picker.model_row_rect(geometry, i)
            if not controls.control(rect, "popup_approval", mode, scrolls=True):
                continue
            shown = lines[:max(1, int((rh - 8) / 15))]
            for n, line in enumerate(shown):
                view.text(line, rx + 8, ry + rh / 2 + (len(shown) - 1) * 7.5 - 5 - n * 15, 13)
            if mode == chosen:
                view.icon("check", rx + rw - 14, ry + rh / 2, tk.TEXT)
        if geometry["footer_scrolls"]:
            footer()
    if not geometry["footer_scrolls"]:
        footer()
    controls.finish()
    _scrollbar(view, geometry)


def reasoning(view, popup, controller, model, options, hit, reduce_motion):
    geometry = popup["layout"]
    x, _, w, _ = geometry["rect"]
    top = geometry["controls_top"]
    stacked = geometry["controls_stacked"]
    drop = picker.CONTROL_SLOT if stacked else 0
    choices = picker.effort_choices(model)
    current = picker.effective_effort(model, options["effort"])
    title = (picker.effort_title(model, current, adaptive=adaptive_enabled(controller, options),
                                 resolved=last_turn_effort(controller)) if choices else iface_("Reasoning"))
    controls = Controls(view, popup, hit)

    def center(value, baseline, size, color, room):
        label = view.elide(value, room, size)
        view.text(label, x + (w - view.measure(label, size)) / 2, baseline, size, color)

    with scissor_rect.clip(*view._scissor(*geometry["list_rect"])):
        fast = picker.supports_fast(model)
        center(title, top - 26, 14, tk.TEAL if choices else tk.MUTED,
               w - (16 if stacked else 2 * 38))
        action_y = top - 34 - drop
        if fast:
            rect = (x + 8, action_y, min(28, (w - 16) / 2), 28)
            if controls.control(rect, "popup_fast", scrolls=True):
                view.icon("fast", rect[0] + rect[2] / 2, action_y + 14, tk.TEAL if options["fast"] else tk.MUTED)
        if choices:
            action_w = min(28, (w - 16) / 2)
            rect = (x + w - 8 - action_w, action_y, action_w, 28)
            if controls.control(rect, "popup_reset", scrolls=True):
                view.icon("reset", rect[0] + action_w / 2, action_y + 14, tk.MUTED)
        rect = (x + 6, top - 56 - drop, w - 12, 22)
        if controls.control(rect, "popup_models", scrolls=True):
            label = picker.model_name(model) if model else options["model"] or iface_("Select model")
            label = view.elide(label, w - 34, 12)
            label_width = view.measure(label, 12)
            view.text(label, x + (w - label_width - 10) / 2, top - 45 - drop, 12, tk.MUTED)
            view.icon("next", x + (w + label_width) / 2 + 3, top - 41 - drop, tk.MUTED)
        if geometry["busy_height"]:
            center(iface_("Applies to your next message"), top - 67 - drop, 11, tk.MUTED, w - 16)
        track = geometry["slider"]
        popup["animated"] = False
        if choices:
            if controls.control(track, "popup_slider", scrolls=True, highlight=False):
                picker.draw_slider(popup, track, choices, current, reduce_motion, view.shape, view.stroke, tk)
                if popup.get("tab_focus") == ("popup_slider", None):
                    from . import ui_kit
                    ui_kit.focus_ring(view, track, 14, 1.0)
        else:
            center(iface_("Managed by this provider"), track[1] + 9, 12, tk.MUTED, w - 16)
    controls.finish()
    _scrollbar(view, geometry)


def _scrollbar(view, geometry):
    if geometry["max_scroll"]:
        _, y, _, h = geometry["list_rect"]
        x, _, w, _ = geometry["rect"]
        thumb = min(h, max(12, h * h / geometry["content_height"]))
        top = y + h - (h - thumb) * geometry["scroll"] / geometry["max_scroll"]
        view.shape(x + w - 4, top - thumb, 2, thumb, tk.MUTED, 1)
