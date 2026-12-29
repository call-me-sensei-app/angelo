# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dropdown / select (``ui_kit``): a closed control showing the choice, and an anchored popover list.

The popover opens below its control (above when the region has no room below), is drawn last so it covers
the content under it, and is keyboard navigable for every card: ``list_key`` (routed by ``card_list_input`` in each
host) moves one live lit option with the arrows, Home and End (the pointer resting on a row moves it too), acts on it
with Return or Space, and closes the list with Escape or Tab, keeping the lit option per list in
``UiState.list_keys``. A card that lights its own row (``highlighted``) keeps its own keys. The caller keeps ``open``
and applies a choice in its action handler.

API (rects are region pixels ``(x, y, w, h)``, y up; ``ui`` as in ``ui_kit``; options ``[(value, label)]``):

    draw_select(view, rect, scale, ui=None, text="", placeholder="", open=False, action="select", value=None,
                enabled=True)                                     the closed control: choice + chevron
    popover_rects(anchor, count, scale, region_h=None, flip=True, first=0, band=None) -> (panel, [row rects])
    popover_hits(anchor, options, scale, action="option", region_h=None, flip=True, first=0, band=None)
        -> [(rect, action, value)]            band: (bottom, top) the list fits in, the view less its overlays
    draw_popover(view, anchor, scale, ui=None, options=(), selected=None, highlighted=None, action="option",
                 region_h=None, flip=True, first=0, band=None)   anchor: the closed control's rect; drawn last
    rows_shown(count, scale, region_h, band=None) -> how many rows a list shows (all, unless taller than the band)

A list taller than its region shows the rows that fit from ``first`` (``card_kit_fit.place_overlays`` keeps it as a
scroll box the wheel turns, ``card_kit.turn``, and keeps the highlighted row in it) with a scroll bar, so no option is
placed outside the region (2.2.0: a long list at a large interface scale ran off the window, its first rows out of
reach).
    select_key(options, highlighted, kind) -> (highlighted, chosen_value_or_None, close)
    list_key(plan, ui, kind) -> None, or (target to act on or None, lit option): a card's open list's keys
"""

import weakref

from . import ui_kit
from . import ui_tokens as tk
from .ui_kit import dim, register_component, state_for, text_middle

ROW_HEIGHT = 32
__getattr__ = tk.forward({"FIELD_FILL": "INSET", "POPOVER": "POPOVER"}, __name__)


@ui_kit.blending
def draw_select(view, rect, scale, ui=None, text="", placeholder="", open=False, action="select", value=None,
                enabled=True, list=None, card_open=False):
    del list, card_open   # Input metadata the kit's keys read (list_key, card_list_input.acted): nothing to draw.
    x, y, w, h = rect
    s = scale
    st = state_for(ui, action, value, enabled)
    radius = tk.RADIUS_CONTROL * s
    if st.focus:
        ui_kit.focus_ring(view, rect, radius, s)
    fill = tk.INSET_RAISED if st.hover or open else tk.INSET
    view.shape(*rect, fill if enabled else dim(fill, 0.5), radius)
    ui_kit.outline(rect, radius, max(1.0, s), tk.TEAL if open else (tk.HAIRLINE_HOVER if st.hover else tk.HAIRLINE))
    size = tk.TYPE_BODY * s
    shown = text or placeholder
    color = (tk.TEXT if text else dim(tk.MUTED, 0.8)) if enabled else dim(tk.TEXT)
    text_middle(view, ui_kit_elide(view, shown, w - 44 * s, size), x + 12 * s, y - (1 if st.pressed else 0), h, size,
                color)
    cx, cy = x + w - 18 * s, y + h / 2
    chevron = tk.TEXT if st.hover or open else tk.MUTED
    d = 4 * s
    if open:   # Points up while the list is open.
        view.stroke(cx - d, cy - d / 2, cx, cy + d / 2, chevron, 1.6 * s)
        view.stroke(cx, cy + d / 2, cx + d, cy - d / 2, chevron, 1.6 * s)
    else:
        view.stroke(cx - d, cy + d / 2, cx, cy - d / 2, chevron, 1.6 * s)
        view.stroke(cx, cy - d / 2, cx + d, cy + d / 2, chevron, 1.6 * s)


def ui_kit_elide(view, text, width, size):
    from . import canvas_rtl
    return canvas_rtl.elide(text, lambda part: ui_kit.measure(view, part, size), width)


def _band(region_h, band, scale=1.0):
    """The span (bottom, top) a list fits in: ``band`` (``card_kit_fit.list_band``), else the whole region. A ``band``
    narrower than one padded row falls back to the region; strict callers pass ``bounds`` instead."""
    if band is not None:
        low, high = float(band[0]), float(band[1])
        if high - low >= ROW_HEIGHT * scale + 16 * scale or region_h is None:
            return low, high
    return (0.0, float(region_h)) if region_h is not None else (0.0, None)


def _viewport_bounds(region_h, band=None, bounds=None, scale=1.0):
    """Vertical unobscured viewport band ``(low, high)`` in region pixels, or None when unbounded."""
    if bounds is not None:
        lo, hi = float(bounds[0]), float(bounds[1])
        return lo, max(lo, hi)
    lo, hi = _band(region_h, band, scale)
    return None if hi is None else (lo, hi)


def rows_shown(count, scale, region_h, band=None, bounds=None):
    """How many of ``count`` rows a list shows inside ``band`` / strict ``bounds`` (or ``(0, region_h)``).
    Returns 0 when explicit ``bounds`` leave less room than one whole row."""
    if count <= 0:
        return 0
    span = _viewport_bounds(region_h, band=band, bounds=bounds, scale=scale)
    if span is None:
        return count
    avail = span[1] - span[0]
    pad, row = 4 * scale, ROW_HEIGHT * scale
    if bounds is not None and avail < row + 2 * pad - 1e-6:
        return 0
    fit = int((avail - 8 * scale - 2 * pad) // row)
    if fit >= 1:
        return min(count, fit)
    return 1 if (bounds is None or avail >= row + 2 * pad - 1e-6) else 0


def popover_rects(anchor, count, scale, region_h=None, flip=True, first=0, band=None, bounds=None):
    """The panel below ``anchor`` (above it when ``flip`` and there is no room below), and the rects of the rows it
    shows: rows ``first`` on, as many as fit in ``band`` / ``bounds`` (``rows_shown``). When scrollable, rows leave a
    right-side gutter clear of the scrollbar track so drawing and hit testing share one geometry and the gutter stays
    inert."""
    x, y, w, h = anchor
    pad, row = 4 * scale, ROW_HEIGHT * scale
    total = count
    span = _viewport_bounds(region_h, band=band, bounds=bounds, scale=scale)
    shown = rows_shown(count, scale, region_h, band=band, bounds=bounds) if flip else count
    if shown <= 0:
        return (x, y, w, 0.0), []
    height = shown * row + 2 * pad
    below, above = y - 4 * scale - height, y + h + 4 * scale
    top = below
    lo = span[0] if span is not None else 0.0
    hi = span[1] if span is not None else None
    if flip and below < lo + 4 * scale:
        if hi is None or above + height <= hi - 4 * scale:
            top = above
        else:   # Neither side holds it whole: the roomier side, inside the unobscured band.
            top = below if (y - lo) > (hi - y - h) else above
    if flip and hi is not None:   # Both panel edges stay inside the band, whichever side it opened on.
        margin = min(4 * scale, max(0.0, (hi - lo - height) / 2))
        top = max(lo + margin, min(top, max(lo, hi - margin - height)))
    panel = (x, top, w, height)
    gutter = 6 * scale if shown < total else 0.0
    row_w = max(0.0, w - 2 * pad - gutter)
    rows = [(x + pad, top + height - pad - (index + 1) * row, row_w, row) for index in range(shown)]
    return panel, rows


def popover_hits(anchor, options, scale, action="option", region_h=None, flip=True, first=0, band=None, bounds=None):
    _, rows = popover_rects(anchor, len(options), scale, region_h, flip, band=band, bounds=bounds)
    first = _clamp_first(first, len(options), len(rows))
    return [(rect, action, option[0]) for rect, option in zip(rows, options[first:])]


@ui_kit.blending
def draw_popover(view, anchor, scale, ui=None, options=(), selected=None, highlighted=None, action="option",
                 region_h=None, flip=True, first=0, band=None, bounds=None, opener=None, list=None,
                 kit_keys=False, has_lit=True):
    del opener, list   # Input metadata the kit's keys read (list_key): nothing to draw.
    s = scale
    panel, rows = popover_rects(anchor, len(options), s, region_h, flip, band=band, bounds=bounds)
    if not rows:
        return
    first = _clamp_first(first, len(options), len(rows))
    for depth, alpha in ((8, 0.06), (4, 0.10), (2, 0.14)):   # Lifted above the card.
        d = depth * s
        view.shape(panel[0] - d, panel[1] - d - 2 * s, panel[2] + 2 * d, panel[3] + 2 * d, tk.shade(alpha),
                   tk.RADIUS_CONTROL * s + d)
    view.shape(*panel, tk.POPOVER, tk.RADIUS_CONTROL * s)
    ui_kit.outline(panel, tk.RADIUS_CONTROL * s, max(1.0, s), tk.HAIRLINE)
    size = tk.TYPE_BODY * s
    visible = options[first:first + len(rows)]
    pointer_on_row = not kit_keys and bool(ui) and any(state_for(ui, action, option[0]).hover for option in visible)
    scrollable = len(rows) < len(options)
    for row_rect, (value, label) in zip(rows, visible):
        st = state_for(ui, action, value)
        # One lit row. A list the kit's keys drive draws the row they act on (real motion moves it: card_list_input.moved).
        lit = (has_lit and value == highlighted) if kit_keys else (st.hover or (value == highlighted and not pointer_on_row))
        if lit or st.pressed:
            view.shape(*row_rect, tk.veil(0.10 if st.pressed else 0.055), 6 * s)
        chosen = value == selected
        room = max(0.0, row_rect[2] - (36 if chosen else 18) * s)
        shown = ui_kit_elide(view, label, room, size) if room > 0 else label
        text_middle(view, shown, row_rect[0] + 10 * s, row_rect[1], row_rect[3], size,
                    tk.TEXT if chosen or lit else tk.SUBTITLE)
        if chosen:   # A teal check at the end of the chosen row.
            cx, cy = row_rect[0] + row_rect[2] - 16 * s, row_rect[1] + row_rect[3] / 2
            ui_kit.check(view, cx, cy, s, tk.TEAL, 1.7 * s)
    if scrollable:   # Drawn after rows so a highlighted row never covers the scroll bar.
        track = (panel[0] + panel[2] - 6 * s, panel[1] + 4 * s, 3 * s, panel[3] - 8 * s)
        thumb_h = max(12 * s, track[3] * len(rows) / len(options))
        thumb_y = track[1] + (track[3] - thumb_h) * (1 - first / max(1, len(options) - len(rows)))
        view.shape(*track, tk.SCROLL_TRACK, 2 * s)
        view.shape(track[0], thumb_y, track[2], thumb_h, tk.SCROLL_THUMB, 2 * s)


_NAV_KEYS = frozenset({'UP_ARROW', 'DOWN_ARROW', 'PAGE_UP', 'PAGE_DOWN', 'HOME', 'END'})
_CLOSE_KEYS = frozenset({'ESC', 'TAB'})
_COMMIT_KEYS = frozenset({'RET', 'NUMPAD_ENTER', 'SPACE'})
SELECT_KEYS = _NAV_KEYS | _CLOSE_KEYS | _COMMIT_KEYS
_NON_KEY = frozenset({'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE', 'LEFTMOUSE', 'RIGHTMOUSE', 'MIDDLEMOUSE',
                      'BUTTON4MOUSE', 'BUTTON5MOUSE', 'BUTTON6MOUSE', 'BUTTON7MOUSE', 'WHEELUPMOUSE',
                      'WHEELDOWNMOUSE', 'WHEELINMOUSE', 'WHEELOUTMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM',
                      'MOUSEROTATE', 'MOUSESMARTZOOM', 'NONE', 'WINDOW_DEACTIVATE'})


from .ui_kit_select_state import (_clamp_first, _find_index, _option_index, _painted_range,  # noqa: E402,F401
                                  _row_unobscured, _scroll_range, dismiss_popover, has_live_popover,
                                  invalidate_popover, live_specs as _live_specs, painted_for as _painted_for,
                                  sync_plan_selects)


def _active_option(info, ui):
    """Option highlighted on the painted frame: painted pointer hover first, else live keyboard highlight."""
    hover = getattr(ui, "hover", None) if ui is not None else None
    if hover is not None and hover[0] == info["option_action"]:
        lo, hi = _painted_range(info)
        if any(opt[0] == hover[1] for opt in info["options"][lo:hi]):
            return hover[1]
    highlights = getattr(ui, "list_highlights", None) if ui is not None else None
    if highlights and info["key"] in highlights:
        return highlights[info["key"]]
    lit = getattr(ui, "list_keys", None) if ui is not None else None
    if lit and info["key"] in lit:
        return lit[info["key"]]
    return info["highlighted"]


def _focus_option(info, ui, target, index=None):
    """Move live highlight to ``target``, update pending ``ui.scroll``, and take visual focus from hover.

    Leaves ``info["first"]`` untouched so the painted frame range stays distinct from pending scroll until redraw."""
    info["highlighted"] = target
    if ui is None:
        return
    key = info["key"]
    highlights = dict(getattr(ui, "list_highlights", None) or {})
    highlights[key] = target
    ui.list_highlights = highlights
    if getattr(ui, "list_keys", None) is not None:
        ui.list_keys[key] = target
    if getattr(ui, "hover", None) is not None and ui.hover[0] == info["option_action"]:
        ui.hover = None
        if hasattr(ui, "hover_hit"):
            ui.hover_hit = None
        if getattr(ui, "pointer", None) is not None:
            ui.list_hover_muted = ui.pointer
    if getattr(ui, "lists_followed", None) is not None:
        ui.lists_followed.pop(key, None)
    total, shown = len(info["options"]), info["shown"]
    if shown < total:
        idx = _option_index(info["options"], target) if index is None else index
        if 0 <= idx < total:
            lo, hi = _scroll_range(info, ui)
            first = idx if idx < lo else (idx - shown + 1 if idx >= hi else lo)
            first = _clamp_first(first, total, shown)
            if getattr(ui, "scroll", None) is not None:
                ui.scroll[key] = first * (info.get("row_h") or 1.0)


def popover_key(plan, ui, event, act, end_editing=None, lands=None, refused=None):
    """Keyboard input while a picker is live (painted, scroll/bounds-hidden, or opened before first draw) or finishing
    its close/reveal gesture. Returns True when the event was consumed."""
    kind = getattr(event, "type", "")
    if not kind or kind in _NON_KEY or kind.startswith(("TIMER", "NDOF_")):
        return False
    value = getattr(event, "value", 'PRESS')
    swallow = getattr(ui, "popover_swallow", None) if ui is not None else None
    if swallow is not None:
        if kind == swallow:
            if value == 'RELEASE':
                ui.popover_swallow = None
                return True
            if value == 'PRESS' and getattr(event, "is_repeat", False):
                return True
            ui.popover_swallow = None   # Fresh non-repeat press starts a new gesture.
        elif value == 'PRESS':
            ui.popover_swallow = None
    live = _live_specs(plan, ui)
    if not live:
        return False
    top = live[-1]
    info = _painted_for(plan, top["key"])
    if info is None:
        if value != 'PRESS':
            return False
        if end_editing is not None:
            end_editing()
        if kind == 'ESC':
            dismiss_popover(plan, ui, act, swallow=kind)
            return True
        is_hidden = any(s["key"] == top["key"] for s in getattr(plan, "hidden_selects", ()) or ())
        if (not is_hidden and plan is not None and top.get("option_action") is not None
                and any(getattr(h, "select_key", None) == top["key"] and h[1] == top["option_action"]
                        for h in getattr(plan, "hits", ()))):
            return False   # Painted custom picker (e.g. Setup's language grid): Tab/Return stay with card_input.key.
        if kind in _CLOSE_KEYS:
            dismiss_popover(plan, ui, act, swallow=kind)
            return True
        return kind in _NAV_KEYS or kind in _COMMIT_KEYS
    if value != 'PRESS':
        return True
    if end_editing is not None:
        end_editing()
    if kind not in SELECT_KEYS:
        return True   # Discard typing/Backspace/Delete/paste without scanning options.
    if kind in _CLOSE_KEYS:
        dismiss_popover(plan, ui, act, swallow=kind)
        return True
    if kind in _COMMIT_KEYS and getattr(event, "is_repeat", False):
        return True   # Activation requires a fresh press, never a key repeat (discard before scanning).
    options = info["options"]
    active = None if kind in {'HOME', 'END'} else _active_option(info, ui)
    highlighted, chosen, _close, idx = _step_option(
        options, active, kind, page=info["shown"], selected=info["selected"])
    if kind in _COMMIT_KEYS:
        if idx < 0:
            dismiss_popover(plan, ui, act, swallow=kind)
            return True
        p_lo, p_hi = _painted_range(info)
        s_lo, s_hi = _scroll_range(info, ui)
        if not (p_lo <= idx < p_hi and s_lo <= idx < s_hi and _row_unobscured(info, idx - p_lo)):
            _focus_option(info, ui, chosen, index=idx)   # Reveal offscreen/wheeled row; require redraw + fresh press.
            if ui is not None:
                ui.popover_swallow = kind
            return True
        target = (info["option_action"], chosen)
        if lands is not None and not lands(target):
            if refused is not None:
                refused(target)
            return True
        invalidate_popover(plan, ui, swallow=kind, key=info["key"])
        act(target[0], target[1])
        return True
    _focus_option(info, ui, highlighted, index=idx)
    return True


def _step_option(options, highlighted, kind, page=None, selected=None):
    """Single-scan step for ``select_key`` and ``popover_key``: ``(highlighted, chosen, close, index)``."""
    total = len(options)
    if not total:
        return highlighted, None, kind in _CLOSE_KEYS, -1
    if kind in {'HOME', 'END'}:
        index = 0 if kind == 'HOME' else total - 1
        return options[index][0], None, False, index
    if kind in _CLOSE_KEYS:
        return highlighted, None, True, -1
    if kind not in SELECT_KEYS:
        return highlighted, None, False, -1
    index = _find_index(options, highlighted, selected)
    if kind in {'DOWN_ARROW', 'UP_ARROW'}:
        step = 1 if kind == 'DOWN_ARROW' else -1
        index = (index + step) % total if index >= 0 else (0 if step > 0 else total - 1)
        return options[index][0], None, False, index
    if kind in {'PAGE_DOWN', 'PAGE_UP'}:
        jump = max(1, int(page) if page else 1)
        if index < 0:
            index = 0 if kind == 'PAGE_DOWN' else total - 1
        else:
            index = max(0, min(total - 1, index + (jump if kind == 'PAGE_DOWN' else -jump)))
        return options[index][0], None, False, index
    return (options[index][0], options[index][0], True, index) if index >= 0 else (highlighted, None, True, -1)


def select_key(options, highlighted, kind, page=None, selected=None):
    """Move highlight (arrows, PageUp/PageDown, Home/End), choose (Return/Space) or close (Escape/Tab)."""
    return _step_option(options, highlighted, kind, page=page, selected=selected)[:3]


LIST_KEYS = frozenset({'UP_ARROW', 'DOWN_ARROW', 'HOME', 'END', 'RET', 'NUMPAD_ENTER', 'SPACE', 'ESC', 'TAB'})


def list_id(option_action, opener_value=None):
    """The key an open list keeps its offset (``ui.scroll``) and lit option (``ui.list_keys``) by: its option action,
    and the value of the control that opens it when it has one, so sibling selects sharing an option action (Bake
    Maps' four channels) each keep their own."""
    return "list:%s" % option_action if opener_value is None else "list:%s:%s" % (option_action, opener_value)


def popover_ops(plan):
    """Params dicts of painted ``select_popover`` ops on ``plan`` (keeps raw op-name checks inside ``ui_kit_select``)."""
    return [op[3] for op in getattr(plan, "ops", ()) or () if op[0] == "kit" and op[1] == "select_popover"]


def open_list(plan, ui=None):
    """The params of the open list the keyboard drives, or None: of the lists the kit routes keys for, the one the
    person opened last (``ui.list_keys["active"]``, set when its control is pressed: a card may keep two lists open,
    Sky and Sun's When and Until), else the topmost."""
    lists = [params for params in popover_ops(plan) if params.get("kit_keys", True) and params.get("opener")]
    active = (getattr(ui, "list_keys", None) or {}).get("active")
    return next((params for params in lists if params.get("list") == active), lists[-1] if lists else None)


def list_key(plan, ui, kind):
    """A key pressed while a card shows an open list the kit drives (``open_list``): None when the list does not take
    ``kind``; else ``(target, lit)``. One live lit option is drawn, scrolled into view and acted on: kept per list in
    ``ui.list_keys`` (``list_id``), moved by the keys and by the pointer resting on a row (``card_list_input.moved``),
    else the chosen one. Read live, never from the last drawn plan: keys queued before a redraw (End then Return)
    act on the option the keys reached. The arrows, Home and End move it (``target`` None); Return and Space act on it
    as its click does, only while it is drawn in the list's view (else the next layout scrolls to it and nothing
    acts); Escape, Tab, or Return in an empty list close the list through the control that opened it (``target`` =
    that control). A plan a close or a pointer action already acted on takes no more keys (``closed``): queued keys
    never replay a toggle on a list that is no longer open. Every card's open list, in the kit."""
    if kind not in LIST_KEYS or plan is None or ui is None:
        return None
    params = open_list(plan, ui)
    if params is None:
        return None
    action, key = params.get("action"), params.get("list") or list_id(params.get("action"))
    lit = getattr(ui, "list_keys", None)
    if lit is None:
        lit = ui.list_keys = {}
    closed = lit.get("closed")
    if closed is not None and closed[0]() is plan:
        return None if kind == 'TAB' else (None, None)   # A stale list: Tab moves the focus; nothing else acts.
    values = [option[0] for option in params.get("options") or ()]
    current = lit[key] if key in lit and lit[key] in values else params.get("selected")   # Nothing lit: the choice.
    if kind in {'RET', 'NUMPAD_ENTER', 'SPACE'} and current not in values:
        kind = 'ESC'   # Nothing to choose (an empty list, nothing lit): Return closes the list.
    current, chosen, close = select_key(params.get("options") or (), current, kind)
    if kind in {'RET', 'NUMPAD_ENTER', 'SPACE'}:   # A lit option is chosen even when its value is None.
        if not any(a == action and v == chosen for _rect, a, v in getattr(plan, "hits", ())):
            lit[key] = chosen   # Not drawn in the list's view: the next layout scrolls to it; nothing acts on it.
            lit["follow"] = lit.get("follow", 0) + 1   # A new layout (card_host's cache key) ...
            if getattr(ui, "lists_followed", None):
                ui.lists_followed.pop(key, None)   # ... that brings it into view again (card_kit_fit._list_first).
            return None, chosen
        stale(plan, ui)
        lit.pop(key, None)
        return (action, chosen), None
    if close:
        stale(plan, ui)
        lit.pop(key, None)
        return params["opener"], None
    lit[key] = current
    return None, current


def stale(plan, ui):
    """``plan``'s open list takes no more keys: a key or a pointer action acted on it, and keys queued before the next
    layout must not act on that list again (a second Escape reopening it; a Return choosing in Red's list after a
    click opened Green's)."""
    if plan is not None and ui is not None and open_list(plan, ui) is not None:
        lit = getattr(ui, "list_keys", None)
        if lit is None:
            lit = ui.list_keys = {}
        lit["closed"] = (weakref.ref(plan), open_list(plan, ui).get("list"))
        lit["layouts"] = lit.get("layouts", 0) + 1   # The host lays the card out again (its plan key), never reusing
                                                       # the stale plan: a press that left the list open keeps its keys.


def _draw_select_component(view, rect, scale, ui, **params):
    draw_select(view, rect, scale, ui, **params)


def _draw_popover_component(view, rect, scale, ui, **params):
    draw_popover(view, rect, scale, ui, **params)


register_component("select", _draw_select_component)
register_component("select_popover", _draw_popover_component)
