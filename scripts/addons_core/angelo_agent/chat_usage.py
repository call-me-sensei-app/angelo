# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The usage meter on the chat canvas: the sticky bar along the chat's top and its detail card (popover ``"usage"``).

Contract: doc/angelo/agent_chat.rst, "Usage meter". ``usage_meter`` keeps the numbers, ``usage_windows`` a
plan's windows, ``usage_view`` the words; this module lays them out and draws them in the chat's palette
with the kit's segmented control. ``chat_view`` owns opening, closing, Esc and outside clicks.

The bar shows the chat's total tokens and, beside them, the estimate (API keys, teams) or the plan's busiest
window as a ring and "Included in your … plan" (subscriptions, never a dollar figure). It stays put while the
transcript scrolls under it (``chat_view`` reserves ``BAR_HEIGHT`` from the chat's first counted or running request
on, and in a fresh chat with a connection selected, where it is the zero bar); a click opens the card.

Cost on the chat path: the bar's parts are computed when their inputs change (the ledger's revision, the chat's
connection, the plan windows' report, the request in progress), not per frame; the card is computed only while
it is open. No I/O and no network here.
"""

import math

from . import ui_kit_controls, ui_text, ui_tokens, usage_meter, usage_view, usage_windows
from . import scissor_rect
from .ui_text import iface_

WIDTH, PAD = 340, 14
BAR_HEIGHT = 30
_SERIES_ROLES = {"cache_read": "CHART_A", "cache_write": "CHART_B", "input": "CHART_C", "output": "CHART_D"}
_cache = {}  # Chat id -> (signature, bar parts): recomputed only when the bar's inputs change.


def _series_color(key):
    return getattr(ui_tokens, _SERIES_ROLES[key])


def __getattr__(name):
    if name == "BAR_HOVER":
        return ui_tokens.CANVAS_HOVER
    if name == "TRACK":
        return ui_tokens.WELL
    if name == "COLORS":
        return {k: _series_color(k) for k in _SERIES_ROLES}
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def fresh(controller, connected):
    """A chat that has sent nothing yet (no message from the person or the agent; host notices do not count) and has
    a connection selected: its bar is the zero bar, so the plan's window or the estimate shows before the first send."""
    return bool(connected) and not any(message.get("role") in ("user", "assistant", "activity")
                                       for message in controller.state.get("messages", ()))


def _mode(controller, new):
    """The connection the bar speaks for: the chat's own; a fresh chat's selected one (``selection_*``)."""
    if new:
        mode = getattr(controller, "selection_provider", None) or controller.state["provider"]
        key = getattr(controller, "selection_connection_id", None) or usage_windows.connection_key(controller) or mode
        return mode, key
    return controller.state["provider"], usage_windows.connection_key(controller)


def _inputs(controller, new=False):
    ledger = usage_meter.UsageLedger.shared(controller.telemetry.directory)
    mode, key = _mode(controller, new)
    windows = usage_windows.current(key) if usage_view.billing(mode) == usage_view.PLAN else None
    live = usage_meter.in_progress(getattr(controller, "_request_metrics", None), controller.state["provider"]) \
        if controller.busy else None
    return ledger, windows, live


def bar_parts(controller, connected=False):
    """The bar's ``usage_view.bar`` for this chat, cached by its inputs (the ledger's revision, the chat's
    connection, the plan windows' report, the request in progress, whether it is still fresh)."""
    new = fresh(controller, connected)
    ledger, windows, live = _inputs(controller, new)
    chat_id, mode = controller.state["id"], _mode(controller, new)[0]
    signature = (ui_text.language(), ledger.revision, mode, new, windows and windows["at"],
                 windows and tuple(w["used"] for w in windows["windows"]), windows and windows["limited"],
                 windows and windows["overage"],
                 live and tuple(sorted((key, bucket["input"] + bucket["cache_read"] + bucket["cache_write"],
                                        bucket["output"], round(bucket["usd"], 4)) for key, bucket in live.items())))
    cached = _cache.get(chat_id)
    if cached and cached[0] == signature:
        return cached[1]
    record = ledger.chat(chat_id) or {}
    value = usage_view.bar(usage_meter.combined([record.get("modes"), live]), mode, windows, live=bool(live),
                           fresh=new and not record)
    _cache.clear()  # Only the drawn chat's bar is worth keeping.
    _cache[chat_id] = (signature, value)
    return value


def bar_items(parts, width, measure):
    """``[(kind, text)]`` that fit in ``width``: tokens first, then the estimate or the plan's window and name.

    The least important part goes first when the chat is narrow: the plan's name, then the Estimate label, then
    the window text, then the cached share. The tokens and a dollar figure (which keeps its "≈") always stay.
    """
    items = [("tokens", parts["tokens"])]
    if parts.get("cached"):
        items.append(("cached", parts["cached"]))
    if parts["money"]:
        items += [("money", parts["money"]), ("estimate", iface_("Estimate"))]
    if parts["window"]:
        items.append(("window", parts["window"]))
    if parts["plan"]:
        items.append(("plan", parts["plan"]))
    room = width - 2 * PAD - 24  # The chevron at the end.

    def needed(chosen):
        return sum(measure(text) + (22 if kind in ("window", "estimate", "plan") else 14) for kind, text in chosen)
    for kind in ("plan", "estimate", "window", "cached"):
        if needed(items) <= room:
            break
        items = [item for item in items if item[0] != kind]
    return items


def bar_height(controller, blocks, connected=False):
    """The usage bar's height from the chat's first counted or running request, or in a fresh chat with a
    connection selected (the zero bar), else 0 (0 too when it fails)."""
    try:
        return BAR_HEIGHT if (blocks or connected) and bar_parts(controller, connected) else 0
    except Exception:  # noqa: BLE001 - a broken meter is left out.
        return 0


def draw_bar_safely(view, state, controller, width, height, connected=False):
    """``draw_bar``; a failure leaves its strip empty, and the transcript and composer are unaffected."""
    try:
        draw_bar(view, state, controller, width, height, connected)
    except Exception as error:  # noqa: BLE001 - noted: the draw's failure (chat_view.last_error), logged once.
        from . import chat_guard
        chat_guard.note("The usage bar", error)   # i18n: a log line, never drawn


def draw_bar(view, state, controller, width, height, connected=False):
    """The sticky bar along the top of the chat; registers its hit and the card's anchor. Returns its height."""
    parts = bar_parts(controller, connected)
    y = height - BAR_HEIGHT
    open_ = (state.get("popover") or {}).get("kind") == "usage"
    hovered = state.get("hover") == ("usage", None)
    view.shape(0, y, width, BAR_HEIGHT, ui_tokens.CANVAS_HOVER if open_ or hovered else view.BG)
    view.shape(0, y, width, 1, view.LINE)

    def measure(text, size=12):
        return view.measure(text, size)  # As the chat draws it (chat_view.measure).
    x, cy = PAD, y + BAR_HEIGHT / 2
    for index, (kind, text) in enumerate(bar_items(parts, width, measure)):
        if index:
            view.text("·", x, cy - 4, 12, view.MUTED)
            x += 10
        if kind == "window":
            ring(view, x + 6, cy, parts["ring"], parts["warn"])
            x += 16
        if kind in ("estimate", "plan"):
            label_w = _badge(view, x, cy - 8, text, *((ui_tokens.AMBER, ui_tokens.AMBER_SOFT) if kind == "estimate"
                                                    else (ui_tokens.TEAL, ui_tokens.TEAL_SOFT)))
            x += label_w + 8
            continue
        color = (ui_tokens.AMBER if kind == "window" and parts["warn"] else view.MUTED if kind in ("window", "cached")
                 else view.TEXT)
        view.text(text, x, cy - 4, 12, color)
        x += measure(text) + 6
    view.icon("chevron", width - PAD - 4, cy, view.MUTED)
    state["usage_anchor"] = (0, y, width, BAR_HEIGHT)
    state["usage_bar"] = parts["tokens"]  # For window fixtures.
    state["hits"].append((state["usage_anchor"], "usage", None))
    return BAR_HEIGHT


def ring_triangles(cx, cy, used, radius=5.5, width=1.8, steps=32):
    """Triangles of a clockwise annulus arc from twelve o'clock covering ``used`` (0-1) of the circle."""
    count = max(1, round(steps * min(1.0, used)))
    inner, outer, end = radius - width / 2, radius + width / 2, 2 * math.pi * min(1.0, used)
    points = []
    for i in range(count + 1):
        angle = end * i / count
        points += [(cx + inner * math.sin(angle), cy + inner * math.cos(angle), 0),
                   (cx + outer * math.sin(angle), cy + outer * math.cos(angle), 0)]
    return points, [(2 * i, 2 * i + 1, 2 * i + 2) for i in range(count)] + \
        [(2 * i + 1, 2 * i + 3, 2 * i + 2) for i in range(count)]


def ring(view, cx, cy, used, warn):
    """A plan window's share as a ring (teal, amber from ``usage_view.WARN_AT``): one batch per arc."""
    from gpu_extras.batch import batch_for_shader
    for share, color in ((1.0, ui_tokens.CONTROL_OFF), (used or 0, ui_tokens.AMBER if warn else ui_tokens.TEAL)):
        if share <= 0:
            continue
        points, triangles = ring_triangles(cx, cy, share)
        batch = batch_for_shader(view._shader, 'TRIS', {"pos": points}, indices=triangles)
        view._shader.bind()
        view._shader.uniform_float("color", color)
        batch.draw(view._shader)


def card_content(controller, scope):
    """The open card's ``usage_view.card`` for ``"chat"`` or ``"since"``, with the plan windows of the chat's connection."""
    ledger, windows, live = _inputs(controller)
    if scope == "since":
        since = ledger.since_started()
        live_chats = 1 if live and controller.state["id"] not in ledger.chats_since_start else 0
        return usage_view.card(usage_meter.combined([since["modes"], live]), windows=windows,
                               chats=since["chats"] + live_chats)
    record = ledger.chat(controller.state["id"]) or {}
    return usage_view.card(usage_meter.combined([record.get("modes"), live]), last=record.get("last"), windows=windows)


def _pad(width):
    return PAD if width >= 140 else max(6, int(width // 10))


def _stacked_row(label, value, inner, wrap, measure, compact):
    if compact or (measure is not None and measure(label, 12) + 8 + measure(value, 12) > inner):
        label_lines = wrap(label, inner, 11.5) or [label]
        value_lines = wrap(value, inner, 12) or [value]
        return ("stacked_row", 14 * len(label_lines) + 15 * len(value_lines) + 6, (label_lines, value_lines))
    return ("row", 18, (label, value))


def blocks(content, width, wrap, measure=None):
    """``[(kind, height, data)]`` top to bottom for the card's content; ``wrap(text, width, size)`` -> lines."""
    inner = max(24, width - 2 * _pad(width))
    compact = width < 220
    output = [("scope", 26, None), ("gap", 12, None), ("headline", 30, None)]
    if content["badge"] == "plan":
        output.append(("badge", 22, None))
    elif content["badge"] == "estimate" and (compact or (
            measure is not None and measure(content["headline"], 22) + 8 + measure(content["badge_text"], 10.5) + 14 > inner)):
        output.append(("badge_estimate", 22, None))
    if compact or (measure is not None and measure(content["summary"], 12) > inner):
        summary_lines = wrap(content["summary"], inner, 12) or [content["summary"]]
        output.append(("summary", 15 * len(summary_lines) + 4, summary_lines))
    else:
        output.append(("summary", 18, None))
    output.append(("bar", 20, None))
    for segment in content["segments"]:
        key, label, count, _ = segment
        value = usage_view.tokens(count)
        if compact or (measure is not None and 15 + measure(label, 12) + 6 + measure(value, 12) > inner):
            label_lines = wrap(label, max(16, inner - 15), 12) or [label]
            output.append(("stacked_segment", 15 * len(label_lines) + 17, (key, label_lines, value)))
        else:
            output.append(("segment", 17, segment))
    if content["rows"] or content["last"]:
        output.append(("rule", 13, None))
    output += [_stacked_row(label, value, inner, wrap, measure, compact) for label, value in content["rows"][:4]]
    if content["last"]:
        output.append(_stacked_row(iface_("Last request"), content["last"], inner, wrap, measure, compact))
    if content["windows"]:
        output.append(("rule", 13, None))
        for window in content["windows"]:
            label, used, detail, warn = window
            if compact or (measure is not None and (measure(label, 12) > inner or measure(detail, 11) > inner)):
                l_lines = wrap(label, inner, 12) or [label]
                d_lines = wrap(detail, inner, 11) or [detail]
                output.append(("stacked_window", 15 * len(l_lines) + 14 + 14 * len(d_lines) + 4,
                               (l_lines, used, d_lines, warn)))
            else:
                output.append(("window", 40, window))
    if content["notes"]:
        output.append(("gap", 6, None))
        for note in content["notes"]:
            lines = wrap(note, inner, 11)
            output.append(("note", 15 * len(lines) + 4, lines))
    return output


def layout(width, height, anchor, total):
    """The card's rect: hanging from the bar (``anchor``), at its right end, fitted inside the chat."""
    margin = 12 if width >= 244 and height >= 160 else 4
    w = max(1, min(WIDTH, width - 2 * margin))
    pad = _pad(w)
    room_h = max(1, height - (BAR_HEIGHT if anchor else 0) - 2 * margin)
    h = max(1, min(total + 2 * pad, room_h))
    if anchor:
        ax, ay, aw, _ah = anchor
        x = max(margin, min(ax + aw - margin - w, width - margin - w))
        y = max(margin, min(ay - 6 - h, height - margin - h))
    else:
        x = max(margin, width - margin - w)
        y = max(margin, height - margin - h)
    return x, y, w, h


def draw(view, state, controller, width, height):
    """The open card (``chat_view.draw_popover``, kind ``"usage"``)."""
    from .chat_hit_testing import clip_rect
    popup = state["popover"]
    scope = popup.setdefault("scope", "chat")
    content = card_content(controller, scope)
    wrap = lambda value, w, size: [line[0] if isinstance(line, tuple) else line
                                   for line in view._flow_wrap(value, w, size)]
    anchor = state.get("usage_anchor")
    card_w = layout(width, height, anchor, 0)[2]
    items = blocks(content, card_w, wrap, measure=view.measure)
    total = sum(item[1] for item in items)
    x, y, w, h = layout(width, height, anchor, total)
    pad = _pad(w)
    list_rect = (x + 1, y + 1, max(0, w - 2), max(0, h - 2))
    max_scroll = max(0, total - max(1, h - 2 * pad))
    scroll = max(0, min(max_scroll, popup.get("scroll", 0)))
    popup.update(scroll=scroll, layout={"rect": (x, y, w, h), "list_rect": list_rect,
                                        "max_scroll": max_scroll, "scroll": scroll})
    state["popup_rect"] = (x, y, w, h)
    view.shape(x, y, w, h, view.LINE, 15)
    view.shape(x + 1, y + 1, w - 2, h - 2, view.POPOVER, 14)
    with scissor_rect.clip(*view._scissor(*list_rect)):   # The caller's scissor back after.
        left, inner, top = x + pad, max(16, w - 2 * pad), y + h - pad + scroll
        for kind, block_height, data in items:
            bottom = top - block_height
            if top >= list_rect[1] and bottom <= list_rect[1] + list_rect[3]:
                _draw_block(view, state, kind, data, content, scope, left, inner, top, bottom, list_rect, width, height)
            top = bottom
    if max_scroll > 0 and list_rect[3] > 8:
        content_h = list_rect[3] + max_scroll
        thumb_h = max(16, list_rect[3] * list_rect[3] / content_h)
        thumb_y = list_rect[1] + list_rect[3] - thumb_h - (list_rect[3] - thumb_h) * scroll / max_scroll
        view.shape(x + w - 4, thumb_y, 2, thumb_h, view.MUTED, 1)


def _draw_block(view, state, kind, data, content, scope, left, inner, top, bottom, clip, width, height):
    from .chat_hit_testing import clip_rect
    if kind == "scope":
        segments = [("chat", iface_("This chat")), ("since", iface_("Since Angelo started"))]
        seg_w = min(inner, ui_kit_controls.segmented_width(view, 1.0, segments))
        rect = (left, bottom, seg_w, top - bottom)
        ui_kit_controls.draw_segmented(view, rect, 1.0, None, segments, scope, "popup_usage_scope")
        for hit_rect, action, value in ui_kit_controls.segmented_hits(rect, segments, "popup_usage_scope", view, 1.0):
            visible = clip_rect(hit_rect, clip)
            visible = clip_rect(visible, (0, 0, width, height)) if visible else None
            if visible:
                state["popup_hits"].append((visible, action, value))
    elif kind == "headline":
        headline = view.elide(content["headline"], inner, 22)
        view.text(headline, left, bottom + 6, 22)
        if content["badge"] == "estimate":
            bx = left + view.measure(headline, 22) + 8
            if bx + view.measure(content["badge_text"], 10.5) + 14 <= left + inner:
                _badge(view, bx, bottom + 8, content["badge_text"], ui_tokens.AMBER, ui_tokens.AMBER_SOFT, inner)
    elif kind == "badge":
        _badge(view, left, bottom + 4, content["badge_text"], ui_tokens.TEAL, ui_tokens.TEAL_SOFT, inner)
    elif kind == "badge_estimate":
        _badge(view, left, bottom + 4, content["badge_text"], ui_tokens.AMBER, ui_tokens.AMBER_SOFT, inner)
    elif kind == "summary":
        if isinstance(data, list):
            for index, line in enumerate(data):
                view.text(view.elide(line.rstrip(), inner, 12), left, top - 13 - index * 15, 12, view.MUTED)
        else:
            view.text(view.elide(content["summary"], inner, 12), left, bottom + 4, 12, view.MUTED)
    elif kind == "bar":
        view.shape(left, bottom + 8, inner, 8, ui_tokens.WELL, 4)
        x = left
        for key, _, _, share in content["segments"]:
            if share > 0:
                part = max(2, inner * share)
                view.shape(x, bottom + 8, min(part, left + inner - x), 8, _series_color(key), 2)
                x += part
    elif kind == "segment":
        key, label, count, _ = data
        value = usage_view.tokens(count)
        value_w = view.measure(value, 12)
        view.shape(left, bottom + 5, 8, 8, _series_color(key), 2)
        view.text(view.elide(label, max(12, inner - 15 - value_w - 6), 12), left + 15, bottom + 3, 12, view.MUTED)
        _right(view, value, left + inner, bottom + 3, 12, view.TEXT)
    elif kind == "stacked_segment":
        key, label_lines, value = data
        view.shape(left, top - 11, 8, 8, _series_color(key), 2)
        room = max(16, inner - 15)
        y = top - 13
        for line in label_lines:
            view.text(view.elide(line.rstrip(), room, 12), left + 15, y, 12, view.MUTED)
            y -= 15
        view.text(view.elide(value, room, 12), left + 15, y, 12, view.TEXT)
    elif kind == "rule":
        view.shape(left, bottom + 6, inner, 1, view.LINE)
    elif kind == "row":
        label, value = data
        value_w = view.measure(value, 12)
        view.text(view.elide(label, max(12, inner - value_w - 8), 12), left, bottom + 4, 12)
        _right(view, value, left + inner, bottom + 4, 12, view.TEXT)
    elif kind == "stacked_row":
        label_lines, value_lines = data
        y = top - 13
        for line in label_lines:
            view.text(view.elide(line.rstrip(), inner, 11.5), left, y, 11.5, view.MUTED)
            y -= 14
        for line in value_lines:
            view.text(view.elide(line.rstrip(), inner, 12), left, y, 12, view.TEXT)
            y -= 15
    elif kind == "window":
        label, used, detail, warn = data
        view.text(view.elide(label, inner, 12), left, bottom + 24, 12)
        view.shape(left, bottom + 14, inner, 6, ui_tokens.WELL, 3)
        if used > 0:
            view.shape(left, bottom + 14, max(6, inner * used), 6, ui_tokens.AMBER if warn else ui_tokens.TEAL, 3)
        view.text(view.elide(detail, inner, 11), left, bottom + 1, 11, view.MUTED)
    elif kind == "stacked_window":
        label_lines, used, detail_lines, warn = data
        y = top - 13
        for line in label_lines:
            view.text(view.elide(line.rstrip(), inner, 12), left, y, 12)
            y -= 15
        view.shape(left, y + 4, inner, 6, ui_tokens.WELL, 3)
        if used > 0:
            view.shape(left, y + 4, max(6, inner * used), 6, ui_tokens.AMBER if warn else ui_tokens.TEAL, 3)
        y -= 10
        for line in detail_lines:
            view.text(view.elide(line.rstrip(), inner, 11), left, y, 11, view.MUTED)
            y -= 14
    elif kind == "note":
        for index, line in enumerate(data):
            view.text(view.elide(line.rstrip(), inner, 11), left, top - 13 - index * 15, 11, view.MUTED)


def _badge(view, x, y, label, color, fill, inner=None):
    """A small pill (Estimate, Included in your plan); returns its width."""
    if inner is not None:
        label = view.elide(label, max(12, inner - 14), 10.5)
    w = min(inner, view.measure(label, 10.5) + 14) if inner is not None else view.measure(label, 10.5) + 14
    view.shape(x, y, w, 17, fill, 8.5)
    view.text(label, x + 7, y + 5, 10.5, color)
    return w


def _right(view, value, right, y, size, color):
    view.text(value, right - view.measure(value, size), y, size, color)


def dispatch(context, controller, state, action, value):
    """A click on the card's scope control."""
    popup = state.get("popover") or {}
    if action == "popup_usage_scope" and value in ("chat", "since"):
        popup["scope"] = value
    if context.area:
        context.area.tag_redraw()
