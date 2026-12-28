# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Codex-style picker geometry/data. No Blender, GPU or provider requests here."""

import math
import re

from .chat_settings import EFFORTS, chat_effort
from .ui_text import iface_, n_

MODEL_ROW = 29
DEFAULT_ROW = 54
FOOTER_PAD = 6   # Under the picker's last footer row (Refresh models), as above its first list row.
PICKER_HEADER, PICKER_INSET, SEARCH_SLOT = 36, 3, 38
APPROVAL_ROW = 34
CONTROL_SLOT = 34
EFFORT_NAMES = {"none": n_("None"), "minimal": n_("Minimal"), "low": n_("Low"), "medium": n_("Medium"), "high": n_("High"),
                "xhigh": n_("Extra high"), "max": n_("Max"), "ultra": n_("Ultra"), "persistent": n_("Persistent")}


def effort_name(value):
    if value == "auto":
        return iface_("Auto")
    return iface_(EFFORT_NAMES[value]) if value in EFFORT_NAMES else value.title()


PROVIDER_DEFAULT = n_("Provider default")


def model_name(model):
    # Some runtime catalogs hyphenate the family in displayName whereas Codex
    # shows a space. Presentation only: never change the real provider ID.
    if model.get("id") and default_alias(model):
        # The runtime's own "use your default" entry: its displayName is the provider's English ("Default
        # (recommended)"), so Angelo names it itself, translated, the same in the list, the chip and the header.
        return iface_(PROVIDER_DEFAULT)
    name = re.sub(r"^(GPT-\d+(?:\.\d+)*)-(Sol|Astra|Luna|Terra)$", r"\1 \2", model["name"])
    if model.get("untested"):   # A custom endpoint's model mapped to no Angelo model (endpoint_connections).
        from .endpoint_connections import MODEL_UNRATED
        return iface_(MODEL_UNRATED, model=name)
    if model.get("connection_name") and name.casefold() in _default_names():
        # A real model named like a default (a person's server can serve one called "Default") would read as the
        # chip's nothing-chosen "Default" or the runtime's default entry: its server names it apart (review N2).
        return "%s · %s" % (name, model["connection_name"])
    return name


def _default_names():
    """The names Angelo gives a default (``compact_name``, ``default_label``, ``model_name``), as shown and in English."""
    return {value.casefold() for value in ("Default", PROVIDER_DEFAULT, iface_("Default"), iface_(PROVIDER_DEFAULT))}


def compact_name(model):
    """A shorter name for the same entry, for a chip with no room for ``model_name`` whole, else None.

    The runtime's own default entry is "Default", as the chip says when nothing is chosen: the same model runs.
    uiux-audit-220 CM-1: hinted glyph metrics (Windows, Linux) cut "Provider default" in Japanese at 1024 x 700."""
    return iface_("Default") if model and model.get("id") and default_alias(model) else None


def supports_fast(model):
    return bool(model and model.get("fast_tier"))


def slider_geometry(rect, choices, current, ratio=None):
    """Blue stops underneath the thumb, never in the unselected right track."""
    x, y, w, h = rect
    index = choices.index(current) if current in choices else 0
    target = index / (len(choices) - 1) if len(choices) > 1 else 0.5
    ratio = target if ratio is None else max(0, min(1, ratio))
    thumb_x = x + h / 2 + ratio * max(0, w - h)
    return {"target": target, "thumb_x": thumb_x, "fill": (x, y, thumb_x - x + h / 2, h),
            "thumb": (thumb_x - h / 2, y, h, h), "unselected_start": thumb_x + h / 2}


def slider_motion(previous, target, elapsed, reduce_motion=False):
    if previous is None or reduce_motion or abs(previous - target) < 0.001:
        return target
    return previous + (target - previous) * (1 - math.exp(-max(0, elapsed) / 0.045))


def sparkles(rect, fill_width, phase):
    """Decorative, time-varying glints confined to the selected blue track."""
    x, y, _, h = rect
    span = max(0, fill_width - 24)
    return [(x + 12 + ((phase * 0.11 + i * 0.137) % 1) * span,
             y + h / 2 + math.sin(phase * 1.5 + i * 2.1) * (h / 2 - 6),
             0.25 + 0.6 * (0.5 + 0.5 * math.sin(phase * 2.8 + i * 1.7)))
            for i in range(9)]


def effort_choices(model):
    # Never invent effort levels for a runtime/model that doesn't advertise any.
    advertised = model.get("efforts", ()) if model else ()
    return [value for value in EFFORTS if value in advertised]


def effective_effort(model, value):
    """The effort shown for a chat whose effort option is ``value`` ("" is no choice): the one its request sends."""
    return chat_effort({"effort": value}, model)


def effort_title(model, value, *, adaptive=False, resolved=None):
    """Popover title: displays Adaptive (plus last resolved effort when known) when unpinned, else pinned effort."""
    current = effective_effort(model, value)
    if adaptive:
        level = resolved if resolved in EFFORT_NAMES else current
        return "%s (%s)" % (iface_("Auto"), effort_name(level)) if level else iface_("Auto")
    return effort_name(current)


def provider_group(model):
    """Use catalog metadata, never model-name prefixes or hard-coded row slots."""
    identity = model.get("provider_id")
    if identity:
        return str(identity), str(model.get("provider_name") or identity)
    mode = model.get("provider", "")
    if mode.startswith("codex_"):
        return "openai", "OpenAI"
    if mode.startswith("claude_"):
        return "anthropic", "Anthropic"
    return (str(mode), str(model.get("provider_name") or mode)) if mode else ("", "")


def default_alias(model):
    return bool(model.get("runtime_default_alias")) or (model.get("id") == "default" and model.get("default") and provider_group(model)[0] == "anthropic")


def model_rows(models, explicit_model, connection_id=None, query="", collapsed=()):
    """Single scoped default + generic provider sections. Account IDs remain exact."""
    multiple = len({m.get("connection_id") for m in models}) > 1
    current = next((m for m in models if m.get("connection_id") == connection_id), {})
    selected_alias = any(m["id"] == explicit_model and m.get("connection_id") == connection_id and default_alias(m) for m in models)
    grouped = any(provider_group(m)[0] for m in models)
    query = query.strip().casefold()
    concrete_connections = {m.get("connection_id") for m in models if not default_alias(m)}
    subtitle = (current.get("connection_name", "") + " · " + current.get("billing", "") if current else iface_("Current connection's native default")) if grouped else iface_("Recommended set of models")
    output = [{"kind": "default", "id": "", "name": iface_("Default"), "subtitle": subtitle,
             "account": current.get("connection_name", ""),
             "value": (connection_id, "") if connection_id else "",
             "selected": not explicit_model or selected_alias, "height": DEFAULT_ROW}]
    if query and query not in ("default", "native default"):
        output = []
    groups = {}
    for model in models:
        # Alias-only connections still need an explicit selectable route. Don't
        # show the redundant alias when real model choices exist on that account.
        alias = default_alias(model)
        concrete = model.get("connection_id") in concrete_connections if alias else False
        if alias and concrete:
            continue
        key, name = provider_group(model)
        haystack = " ".join(str(model.get(k, "")) for k in ("id", "name", "connection_name", "billing", "description")) + " " + key + " " + name
        if key == "anthropic":
            haystack += " Claude"
        elif key == "openai":
            haystack += " ChatGPT Codex"  # i18n: search keywords, product names
        if query and not all(word in haystack.casefold() for word in query.split()):
            continue
        groups.setdefault(key, {"name": name, "models": []})["models"].append(model)
    for key, group in groups.items():
        if key:
            output.append({"kind": "provider", "id": "provider/" + key, "name": group["name"], "value": key,
                           "count": len(group["models"]), "collapsed": key in collapsed and not query,
                           "subtitle": "", "selected": False, "height": 28})
            if key in collapsed and not query:
                continue
        for model in group["models"]:
            output.append({"kind": "model", "id": model["id"], "name": model_name(model),
         "value": (model["connection_id"], model["id"]) if model.get("connection_id") else model["id"],
         "subtitle": model.get("connection_name", "") + " · " + model.get("billing", "") if multiple or grouped else "",
         "account": model.get("connection_name", ""),
         "selected": not selected_alias and model["id"] == explicit_model and (not model.get("connection_id") or model["connection_id"] == connection_id),
         "height": 46 if multiple or grouped else MODEL_ROW})
    if not output:
        output = [{"kind": "empty", "id": "", "name": iface_("No models match"), "subtitle": iface_("Try a provider, model or account name"),
                   "value": None, "selected": False, "height": 54}]
    return output


POPOVER_ANCHORS = {"approval": "approval_anchor"}   # A popover kind -> the chat state key of the control opening it.


FAST_TITLE, FAST_ROW, FAST_BUTTONS, FAST_BUSY = 50, 18, 50, 71   # fast_confirm: first row's drop, row pitch, room
# under the last row for the buttons (and for the busy note above them): ``chat_view``'s draw of that popover.
FAST_TALLER = n_("Make the chat taller to read what Fast mode costs.")


def popup_width(width):
    """A popover's width in a chat ``width`` wide: the one ``popup_layout`` gives it."""
    return min(256, max(1, width - 16))


def fast_confirm_text(claude):
    """What Enable Fast commits the person to, as the fast_confirm popover says it."""
    return (iface_("Claude Fast uses paid usage credits, not your subscription's included usage. Reasoning effort stays the same.") if claude
            else iface_("Fast uses your connection's priority tier. Costs or quota usage can be higher. Reasoning effort stays the same."))


def fast_confirm_height(rows, busy):
    """The height the fast_confirm popover needs to draw its ``rows`` (the wrapped ``fast_confirm_text``) whole,
    clear of its buttons and the busy note."""
    return FAST_TITLE + FAST_ROW * (max(1, rows) - 1) + 4 + (FAST_BUSY if busy else FAST_BUTTONS)


def popup_layout(kind, width, height, anchor, model_count=0, scroll=0, busy=False, notice=False, claude=False, rows=None,
                 search=False, floor=None, needed=None, approval_heights=(), approval_footer=0, model_footer=None):
    """Bottom-up rectangles inside the chat editor. The popover opens above ``floor`` (the composer's top plus
    a gap) when the space there holds the picker. In less room it can use the editor's full inner height and cover
    the composer. ``needed``: the height
    a confirmation's text needs (``fast_confirm_height``); the popover takes it when the region has the room, and
    ``"whole"`` says whether it got it (2.2.0 audit of F5final16: at 120 px Enable Fast's controls overlapped the
    charge warning while it stayed enabled)."""
    margin = min(8, max(0, (height - MODEL_ROW - 2 * PICKER_INSET) / 2))
    popup_w = popup_width(width)
    extra = 22 if busy else 0
    if kind == "models":
        row_heights = [row["height"] for row in rows] if rows else [DEFAULT_ROW] + [MODEL_ROW] * model_count
        footer_height, footer_least = (model_footer if model_footer is not None else
                                       (30 + FOOTER_PAD + (28 if claude else 0) + (34 if notice else 0), 0))
        heading = PICKER_HEADER + (extra if model_footer is None else 0)
        desired = min(382, heading + (SEARCH_SLOT if search else 0) + sum(row_heights) + footer_height)
    elif kind == "approval":
        row_heights = approval_heights or (APPROVAL_ROW,) * 3
        footer_height, footer_least, heading = approval_footer, 0, PICKER_HEADER
        desired = max(210, PICKER_HEADER + sum(row_heights) + footer_height + PICKER_INSET)
    elif kind == "controls":
        controls_stacked = popup_w < 3 * CONTROL_SLOT
        desired = 100 + extra + (CONTROL_SLOT if controls_stacked else 0)
    else:
        desired = (204 if claude else 182) + extra if kind == "fast_confirm" else 100 + extra
        desired = max(desired, needed or 0)
    base = max(margin, anchor[1] + anchor[3] + 8, floor or 0)
    room = height - margin - base
    popup_height = min(desired, max(1, room if room >= min(desired, 120) else height - margin * 2))
    # Above the control that opened it (``anchor``), from its nearer edge: a control in the left half opens it
    # rightward from its left edge, one in the right half leftward from its right edge (the model chip), then clamped
    # inside the region. In a right-to-left language the canvas mirrors the whole layout (canvas_rtl), so the rule
    # holds there unchanged.
    start = anchor[0] if anchor[0] + anchor[2] / 2 < width / 2 else anchor[0] + anchor[2] - popup_w
    x = max(margin, min(start, width - margin - popup_w))
    y = max(margin, min(base, height - margin - popup_height))
    output = {"rect": (x, y, popup_w, popup_height), "busy_height": extra,
              "whole": needed is None or popup_height >= needed - 0.5}
    if kind in ("models", "approval"):
        _picker_list(output, row_heights, footer_height, scroll, search=kind == "models" and search,
                     heading=heading, footer_least=footer_least)
    elif kind == "controls":
        _scroll_list(output, (x + 1, y + 1, popup_w - 2, max(0, popup_height - 2)), desired - 2, scroll)
        top = y + popup_height + output["scroll"]
        offset = CONTROL_SLOT if controls_stacked else 0
        output.update(controls_top=top, controls_stacked=controls_stacked,
                      slider=(x + 14, top - 86 - extra - offset, popup_w - 28, 28))
    return output


def _scroll_list(layout, area, content, scroll):
    maximum = max(0, content - area[3])
    layout.update(list_rect=area, list_top=area[1] + area[3], content_height=content,
                  max_scroll=maximum, scroll=max(0, min(scroll, maximum)))


def _picker_list(layout, heights, footer, scroll, *, search, heading, footer_least):
    """Give up pinned chrome before it takes the last whole choice out of the viewport."""
    x, y, w, h = layout["rect"]
    inner = max(0, h - 2 * PICKER_INSET)
    search_slot = SEARCH_SLOT if search else 0
    tallest = max(max(heights), footer_least)
    pinned_heading = h - PICKER_INSET - heading - search_slot >= tallest
    top_inset = heading if pinned_heading else PICKER_INSET
    pinned_footer = h - top_inset - search_slot - max(footer, PICKER_INSET) >= tallest
    bottom_inset = max(footer, PICKER_INSET) if pinned_footer else PICKER_INSET
    keep_search = h - top_inset - bottom_inset - search_slot >= tallest
    top = y + h - top_inset
    bottom = y + bottom_inset
    area = (x + 5, bottom, w - 10, max(0, top - bottom - (search_slot if keep_search else 0)))
    # At the last step, even search may scroll. A dense row can give up its subtitle if the entire viewport is short.
    leading = search_slot if not keep_search else 0
    offsets, total = [], leading
    heights = [min(height, inner) for height in heights]
    for height in heights:
        offsets.append(total)
        total += height
    tail = 0 if pinned_footer else footer
    _scroll_list(layout, area, total + tail, scroll)
    if search:
        search_top = top if keep_search else top + layout["scroll"]
        layout["search_rect"] = (x + 9, search_top - 30, w - 18, 28)
    layout.update(row_heights=heights, row_offsets=offsets, heading_shown=pinned_heading,
                  search_scrolls=search and not keep_search, footer_scrolls=not pinned_footer,
                  footer_bottom=layout["list_top"] + layout["scroll"] - total - tail if tail else y,
                  footer_height=footer)


def model_row_rect(layout, index):
    x, _, width, _ = layout["list_rect"]
    heights = layout.get("row_heights")
    row_height = heights[index] if heights else DEFAULT_ROW if index == 0 else MODEL_ROW
    offset = layout.get("row_offsets", [])[index] if layout.get("row_offsets") else sum(heights[:index]) if heights else 0 if index == 0 else DEFAULT_ROW + (index - 1) * MODEL_ROW
    top = layout["list_top"] + layout["scroll"] - offset
    return x, top - row_height, width, row_height


def reveal_model(layout, index, scroll=None):
    """Bring a keyboard-selected row into view without scrolling the transcript."""
    return reveal(layout, model_row_rect(layout, index), scroll)


def reveal(layout, rect, scroll=None):
    _, y, _, h = rect
    _, bottom, _, visible = layout["list_rect"]
    scroll = layout["scroll"] if scroll is None else scroll
    y += scroll - layout["scroll"]
    if y < bottom:
        scroll += bottom - y
    elif y + h > bottom + visible:
        scroll -= y + h - bottom - visible
    return max(0, min(scroll, layout["max_scroll"]))


def tab(popup, backwards=False):
    """Move among the last layout's complete controls and reveal a scrolling stop before the next draw."""
    stops = popup.get("picker_stops", ())
    if not stops:
        return
    current = popup.get("tab_focus")
    index = next((i for i, (target, _, _) in enumerate(stops) if target == current), 0 if backwards else -1)
    target, rect, scrolls = stops[(index + (-1 if backwards else 1)) % len(stops)]
    popup.update(tab_focus=target, keyboard=True, hover=None, pending=None)
    if scrolls:
        popup["scroll"] = reveal(popup["layout"], rect, popup["scroll"])


def _scroll_rects(popup, geometry):
    """Scrollable item rects placed in ``geometry``'s viewport at ``drawn_scroll``."""
    if popup.get("picker_stops"):
        return [rect for _, rect, scrolls in popup["picker_stops"] if scrolls]
    if popup.get("stops"):
        return [stop[4] for stop in popup["stops"] if len(stop) >= 5]
    rows = geometry.get("rows")
    if rows and isinstance(rows[0], (tuple, list)) and len(rows[0]) == 4:
        return rows
    return ()


def wheel_scroll(popup, delta, discrete=True):
    """Advance ``popup``'s scroll by ``delta`` without jumping over any row that fits the viewport.

    A fittable row (``rh <= ah``) sits wholly in view across ``[lo, hi]`` in scroll space. When a discrete wheel
    notch would step strictly across ``[lo, hi]`` (including zero-width ``lo == hi`` when ``rh == ah``), snap to the
    first skipped row's edge so every fittable row stays reachable by wheel while taller viewports keep full steps.
    """
    geometry = popup["layout"]
    max_scroll = geometry["max_scroll"]
    old = popup.get("scroll", 0)
    if discrete and popup.get("picker_stops"):
        # Even the shortest list shows each row's centre on a wheel stop.
        delta = math.copysign(min(abs(delta), max(1, geometry["list_rect"][3] / 2)), delta)
    target = max(0, min(max_scroll, old + delta))
    if not discrete or not delta or not max_scroll:
        return target
    area = geometry.get("area") or geometry.get("list_rect")
    if not area:
        return target
    _, ay, _, ah = area
    drawn = geometry.get("drawn_scroll", geometry.get("scroll", old))
    eps = 1e-6
    snapped = target
    for rect in _scroll_rects(popup, geometry):
        _, ry, _, rh = rect
        if rh > ah + 0.5:
            continue
        raw_lo = drawn + ay - ry
        raw_hi = drawn + (ay + ah) - (ry + rh)
        if raw_lo > raw_hi:
            raw_lo = raw_hi = (raw_lo + raw_hi) / 2.0
        if raw_hi < -0.5 or raw_lo > max_scroll + 0.5:
            continue
        lo = max(0.0, min(max_scroll, raw_lo))
        hi = max(0.0, min(max_scroll, raw_hi))
        if delta > 0:
            if old < lo - eps and target > hi + eps and lo < snapped:
                snapped = lo
        elif target < lo - eps and old > hi + eps and hi > snapped:
            snapped = hi
    return snapped


def slider_value(rect, x, choices):
    if not choices:
        return None
    # Keep each end knob within the track, including for a single-level model.
    start, end = rect[0] + 14, rect[0] + rect[2] - 14
    ratio = max(0, min(1, (x - start) / max(1, end - start)))
    return choices[min(len(choices) - 1, int(ratio * (len(choices) - 1) + 0.5))]


def keep_cursor(popup, rows):
    """The model list's cursor row by identity across a rebuild (rows come and go while models load): the row it was
    on if still listed; if that model went away, no cursor at all (None) until the person's next key, never another
    model under their Return (the reviews of c846441acc8, SA, and 395860caf94, N3). Without a row chosen by a key yet,
    the same place. conversations_popover keeps its cursor the same way."""
    key, cursor = popup.get("cursor_key"), popup.get("cursor", 0)
    found = next((i for i, row in enumerate(rows) if (row["kind"], row.get("value")) == key), None) if key else None
    if found is None and (key is not None or cursor is None):
        popup["cursor_key"] = None
        return None
    cursor = found if found is not None else max(0, min(cursor, len(rows) - 1))
    popup["cursor_key"] = (rows[cursor]["kind"], rows[cursor].get("value")) if rows else None
    return cursor


def by_key(context, focus, dispatch, controller, state, action, value):
    """A key on the open popover's cursor (``focus``, the chat's reported focus) runs ``dispatch(context, controller,
    state, action, value)`` as its click does (``grant_guard.by_click``); when C no longer holds that focus (the window
    left and come back to, an agent's run), a grant it reaches refuses quietly with a click hint on it, never "Only
    your own click…" (Claude review of 50c4356acce, MUST-2). A popover's Tab does not reach its rows: the click hint."""
    from . import grant_guard, grant_hints
    grant_hints.key_answer(context.window, "chat:%d" % context.area.session_uid, "canvas." + focus[0], focus[1],
                           grant_guard.by_click, *focus, dispatch, context, controller, state, action, value, hint=None)


def key_focus(state):
    """The chat's focus report to C (``(action, value)``): the open popover's control (the effort slider, the model
    list's or the + menu's cursor row), else the canvas focus the person put there (``reported_focus``: one a draw
    moved reports none, though the ring shows it); ``("", None)``: none."""
    popup = state.get("popover")
    if not popup:   # A focus a draw moved (canvas_focus.refollow) is never reported as the person's.
        from .canvas_focus import reported_focus
        return reported_focus(state) or ("", None)
    if popup.get("tab_focus"):
        return popup["tab_focus"]
    kind, cursor = popup.get("kind"), popup.get("cursor")
    if kind == "controls":
        return next(((a, v) for _r, a, v in state.get("popup_hits", ()) if a == "popup_slider"), ("", None))
    if kind == "models":
        rows = popup.get("rows") or []
        row = rows[cursor] if isinstance(cursor, int) and 0 <= cursor < len(rows) else None
        if row is None or row["kind"] == "empty":
            return ("", None)
        return ("popup_group" if row["kind"] == "provider" else "popup_select_model", row["value"])
    if kind == "add":
        stops = popup.get("stops") or []
        if popup.get("keyboard") and isinstance(cursor, int) and 0 <= cursor < len(stops):
            return (stops[cursor][0], stops[cursor][1])
        return ("", None)
    rows = popup.get("rows") or []   # A plain list (the Flows popup): its cursor row.
    row = rows[cursor] if isinstance(cursor, int) and 0 <= cursor < len(rows) else None
    return (row.get("action"), row.get("value")) if isinstance(row, dict) and row.get("action") else ("", None)


def reveal_focused(state):
    """An activation key on an off-screen picker stop scrolls it into view for the next gesture."""
    popup = state["popover"]
    if popup["kind"] == "add":
        from . import chat_add_nav
        chat_add_nav.reveal(popup)
    elif layout := popup.get("layout"):
        focus = key_focus(state)
        stop = next((rect for target, rect, scrolls in popup.get("picker_stops", ()) if target == focus and scrolls),
                    None)
        if stop is not None:
            popup["scroll"] = reveal(layout, stop, popup["scroll"])


def draw_slider(popup, track, choices, current, reduce_motion, shape, stroke, tk):
    """Draw the reasoning effort slider."""
    import time
    tx, ty, tw, th = track
    now = time.monotonic()
    slider = slider_geometry(track, choices, current)
    ratio = slider_motion(popup.get("slider_ratio"), slider["target"], now - popup.get("slider_time", now),
                          reduce_motion or popup.get("drag_slider", False))
    popup.update(slider_ratio=ratio, slider_time=now, animated=not reduce_motion)
    slider = slider_geometry(track, choices, current, ratio)
    popup["slider_draw"] = slider
    shape(*track, tk.HIGHLIGHT, th / 2)
    shape(*slider["fill"], tk.TEAL, th / 2)
    start, length = tx + 14, tw - 28
    for i, _ in enumerate(choices):
        point = start + (i / (len(choices) - 1) if len(choices) > 1 else 0.5) * length
        color = tk.alpha(tk.ACCENT_MARK, 0.8) if point < slider["thumb_x"] else tk.MUTED
        shape(point - 1, ty + th / 2 - 1, 2, 2, color, 1)
    for sx, sy, alpha in sparkles(track, slider["fill"][2], 0 if reduce_motion else now):
        color = tk.alpha(tk.ACCENT_MARK, alpha)
        stroke(sx - 1.2, sy, sx + 1.2, sy, color, 1.1)
        stroke(sx, sy - 1.2, sx, sy + 1.2, color, 1.1)
    shape(*slider["thumb"], tk.TEXT, th / 2)
