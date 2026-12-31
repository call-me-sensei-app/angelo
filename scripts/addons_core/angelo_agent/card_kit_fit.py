# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How a card fits its view at the person's interface scale (Preferences > Interface > Resolution Scale): split from
``card_kit`` (500-line rule), which forwards ``fit`` and calls ``auto_scroll`` from ``Builder.place``.

A card is laid out at the interface scale and never shrinks below it for height, so its text stays in step with the
menus and panels around it (2.2.0 UI/UX audit FR-2 / PE-11: at 4x, cards shrank to about 1x to fit; FR-12: at
1024 x 700 a list shrunk to 60% read at 9 px). A card taller than its view folds (a card that acts on objects:
``card_fold``) or scrolls inside itself below its heading: its own scroll section when it has one (``Builder.limit``), else everything under the heading
(``auto_scroll``), so every control stays reachable and the title stays in view. A scroll box inside that section (the
review card's list, the crash report) scrolls inside it: drawn only where both show it (``card_draw``'s nested clips),
and the wheel over it turns it first (``scroll_box_at``). Tab to a control scrolled out of the window scrolls it into
view (``follow_focus``)."""

from . import ui_tokens as tk

FLOOR = 1.0         # The share of the interface scale a card keeps for height: it scrolls or folds, never shrinks.
EDGE = 8            # Pixels (times the scale) a card keeps from the view's bottom edge when it scrolls.
MARGIN_X = 40       # Pixels (times the scale) a card keeps from the view's sides in all (a corner card: 20 a side).


def fit(plan_builder, region_w, region_h, scale, minimum=FLOOR):
    """The plan at the interface ``scale``, never smaller (UI/UX audit FR-12): taller than its view it scrolls below
    its title (``auto_scroll``, in ``Builder.place``) or folds (``card_fold``); for width ``card_room.width`` keeps it
    inside the free span between the side strips, never narrower than the narrowest card, and a view narrower than
    that hands it to the window's area with room (``card_host_area``). ``minimum`` is accepted from older callers and
    changes nothing: one rule for every card."""
    return plan_builder(scale)


MIN_WINDOW = 24     # Pixels (times the scale): the least window a scrolled card keeps, about a row.


def auto_scroll(builder, kinds, room):
    """Gives a card with no scroll section of its own one under its heading when taller than ``room``; keeps a
    trailing action row as a pinned footer unless the view is too short. Returns whether it scrolls."""
    if builder.section is not None or builder.height() <= room:
        return False
    if any(kinds.get(item[0]) is None for item in builder.items):
        return False
    items, hits, bottom = list(builder.items), list(builder.hits), builder.y
    followed, scroll = getattr(builder.ui, "followed", None), dict(builder.ui.scroll)
    title = _header_extent(builder, builder.header_bottom if builder.header_bottom is not None
                           else _title_bottom(builder, room))
    footer = _footer_top(builder, kinds, title)
    tries = ([(title, footer)] if footer is not None else [(title, None)]) + [(builder.pad, None)]
    controls = {tuple(entry[:2]) for entry in builder.focus}
    clear = min(tk.GAP_ROW * builder.s, max(0.0, getattr(builder, "_above", 0.0)))   # Authored above the last emitter.

    def attempt(top, foot):
        end = bottom if foot is None else foot - clear   # The room above the footer stays: rows never scroll onto it.
        builder.items, builder.hits, builder.y, builder.section = list(items), list(hits), bottom, None
        builder.ui.followed, builder.ui.scroll = followed, dict(scroll)   # Each try follows Tab as the first did.
        pinned = [item for item in items if item[kinds[item[0]]] < top]
        moving = [item for item in items if top <= item[kinds[item[0]]] < end]
        after = [item for item in items if item[kinds[item[0]]] >= end]
        if not moving:
            return None
        # A pinned hit that draws nothing ends where the window starts: a title bar's drag handle reaching down into it
        # (the Sky card's whole heading scrolls in a 2x view crowded by a side strip) would take presses meant for
        # scrolled controls. A pinned control (a header button, drawn whole over the window's top in the fallback at
        # the card's padding) keeps its whole hit, as drawn (review of d8fad66c626, SHOULD-5).
        hits_pinned = [hit if (hit[4], hit[5]) in controls else hit[:3] + (min(hit[3], top - hit[1]),) + hit[4:]
                       for hit in hits if hit[1] < top]
        hits_moving = [hit for hit in hits if top <= hit[1] < end]
        builder.items = pinned + moving + after
        builder.hits = hits_pinned + hits_moving + [hit for hit in hits if hit[1] >= end]
        builder.section = {"key": "card", "items": len(pinned), "hits": len(hits_pinned), "top": top,
                           "items_end": len(pinned) + len(moving), "hits_end": len(hits_pinned) + len(hits_moving),
                           "bottom": end, "shown": None}
        builder.limit(room, minimum=MIN_WINDOW)
        return builder.height() <= room + 0.5

    def groups_whole():   # Every licence group (whole-only control) fits the window: it can be accepted here.
        from . import card_kit_section
        section, whole_only = builder.section, getattr(builder, "whole_only", ())
        shown = section.get("shown") if section else None
        return shown is None or not any(card_kit_section.extent(builder, a, v, h) > shown + 0.5 for _x, _y, _w, h, a, v
                                        in builder.hits[section["hits"]:section["hits_end"]] if (a, v) in whole_only)

    # The first layout that fits and leaves every licence group acceptable; else the first that fits (a pinned action
    # row never makes a licence unreachable that scrolling actions would hold: review 3910131d48d MUST 9).
    fallback = None
    for top, foot in dict.fromkeys(tries):
        fits = attempt(top, foot)
        if fits and groups_whole():
            fallback = None
            break
        if fits and fallback is None:
            fallback = (top, foot)
    if fallback is not None:
        attempt(*fallback)
    return builder.section is not None and builder.section.get("shown") is not None


def _footer_top(builder, kinds, title):
    """The top of a card's trailing action row: the buttons of its last ``Builder.buttons`` call (wrapped rows
    included, ``Builder.actions``) while nothing else of the card lies at or below them (a header x added after them
    sits in the heading); None for a card that ends in anything else, or whose actions start in its heading."""
    actions = {id(item) for item in getattr(builder, "actions", ())}
    row = [item for item in builder.items if id(item) in actions]
    if not row or len(row) != len(actions):
        return None
    top = min(item[kinds[item[0]]] for item in row)   # Each item's own top: a footer may lead with its disclosure.
    if top <= title or any(item[kinds[item[0]]] >= top for item in builder.items if id(item) not in actions):
        return None
    return top


def relimit(builder, room):
    """Shrinks a card's own scroll section to fit ``room`` below headers/covers; never grows it."""
    section = builder.section
    if section is None or builder.height() <= room + 0.5:
        return
    from . import card_kit_section
    content = section["bottom"] - section["top"]
    current = content if section.get("shown") is None else section["shown"]
    # Whole rows when the card limited by rows (a list's ``step``): a second, smaller window never cuts one either.
    whole = card_kit_section.whole_floor(builder, section)   # A licence group whole, where the room holds it.
    floor = max(MIN_WINDOW * builder.s, whole if whole <= current - (builder.height() - room) else 0.0)
    shown = card_kit_section.whole_steps(section, max(min(current, floor), current - (builder.height() - room)))
    if shown >= current:
        return
    builder.y -= current - shown
    section["shown"] = shown
    if section.get("followed"):   # The card followed Tab in its own, larger window this layout: follow it in this one.
        builder.ui.followed = None
    card_kit_section.settle_offset(builder, section, content - shown)


def unsection(builder, room):
    """Drops a card's own scroll section when still taller than ``room`` so ``auto_scroll`` takes over."""
    section = builder.section
    if section is None or builder.height() <= room + 0.5:
        return
    if section.get("shown") is not None:
        builder.y += section["bottom"] - section["top"] - section["shown"]
    builder.section = None


def picture(builder, painter, x, top, w, h, first=False):
    """``Builder.picture``: ``painter(rect)`` draws a picture at a card-relative rect (GPU only: the About card's
    banner, the photo drop's thumbnail), an item of the card, so it moves and clips with the card's scroll section.
    ``first``: drawn before everything else of the card (a banner beneath the text)."""
    item = ("paint", painter, x, top, w, h)
    if first:
        builder.items.insert(0, item)
    else:
        builder.items.append(item)


def _title_bottom(builder, room):
    """Where a card's title ends when it has no ``heading``: the first run of text lines one under another at one x
    (a title and its subtitle beside an icon, as the update, look and about cards draw them), or only its first line
    when that run would take more than half the room; the card's padding without text (2.2.0 card kit review, N7)."""
    texts = [item for item in builder.items if item[0] == "text"]
    if not texts:
        return builder.pad
    first = texts[0]
    bottom = first[3] + first[5]
    for item in texts[1:]:
        if abs(item[2] - first[2]) > 0.5 or abs(item[3] - bottom) > 0.5:
            break
        bottom = item[3] + item[5]
    return bottom if bottom <= room / 2 else first[3] + first[5]


def _header_extent(builder, bottom):
    """``bottom`` (where the title's text ends) lowered to the end of every header icon and x that starts above it:
    a card's icon beside its title is often taller than the title's lines (Sky, Lights, the update card), and the
    pinned header must hold all of it, or the scrolled body runs into the icon (light-sky review, narrow and 4x)."""
    extents = {"icon": (3, 4), "closebtn": (2, 3)}   # kind -> (index of top, index of height)
    grown = True
    while grown:
        grown = False
        for item in builder.items:
            if item[0] in extents:
                at, size = extents[item[0]]
                if item[at] < bottom - 0.5 and item[at] + item[size] > bottom + 0.5:
                    bottom, grown = item[at] + item[size], True
    return bottom


def place_scrollbox(builder, plan, item, rect):
    """A ``scrollbox`` item (``Builder.scrollbox``: the crash report as it will be sent, the full release notes) as
    drawing ops: its panel, its clipped rows from the scroll offset and its scroll bar when the text is longer."""
    from . import ui_tokens as tk
    s = builder.s
    _, key, x, top, w, h, rows, line_h, offset, size, mono, pad = item
    box = rect(x, top, w, h)
    plan.ops.append(("shape", box, tk.PANEL, 10 * s))
    plan.ops.append(("clip", (box[0] + 1, box[1] + 1, box[2] - 2, box[3] - 2)))
    first = max(0, int((offset - pad) // line_h))
    last = min(len(rows), int((offset + h - pad) // line_h) + 2)
    for index in range(first, last):
        line, indent, color, dot = rows[index]
        middle = box[1] + h - pad - index * line_h + offset - line_h / 2
        if dot:
            r = 2.6 * s
            plan.ops.append(("shape", (box[0] + pad + 4 * s - r, middle - r, 2 * r, 2 * r), tk.TEAL, r))
        if line:
            plan.ops.append(("mono" if mono else "text", line, box[0] + pad + indent, middle - 0.36 * size, size, color))
    plan.ops.append(("unclip",))
    content = len(rows) * line_h + 2 * pad
    plan.scroll[key] = {"rect": _shown(builder, box, rect), "content": content, "visible": h, "offset": offset}
    if content > h:
        track = (box[0] + w - 9 * s, box[1] + 6 * s, 4 * s, h - 12 * s)
        thumb_h = max(24 * s, track[3] * h / content)
        thumb_y = track[1] + (track[3] - thumb_h) * (1 - offset / max(1.0, content - h))
        plan.ops.append(("shape", track, tk.SCROLL_TRACK, 2 * s))
        plan.ops.append(("shape", (track[0], thumb_y, track[2], thumb_h), tk.SCROLL_THUMB, 2 * s))


def list_key(option_action, open_value=None, open_action=None):
    """Order-independent scroll, highlight and identity key for a picker."""
    return f"list:{option_action}" + ("" if open_action is None else f"@{open_action}") + ("" if open_value is None else f"={open_value}")


def list_band(builder, anchor, region, rect, *, fallback=True):
    """Unobscured ``(bottom, top)`` gap in the list's drawn column (mirrored in RTL), clear of ``bottom_inset``,
    ``top_inset`` and ``covers``; picks the gap by ``anchor``'s middle holding a padded row, else ``(0, height)``
    (or ``None`` when ``fallback=False``)."""
    from . import ui_kit_select
    from .ui_text import is_rtl
    ui, height = builder.ui, float(region[1])
    blocked = [(0.0, float(getattr(ui, "bottom_inset", 0.0) or 0.0)),
               (height - float(getattr(ui, "top_inset", 0.0) or 0.0), height)]
    x0, x1 = anchor[0], anchor[0] + anchor[2]
    if is_rtl():
        axis = rect(0, 0, 0, 0)[0] + builder.width / 2
        x0, x1 = 2 * axis - x1, 2 * axis - x0
    for cx, cy, cw, ch in getattr(ui, "covers", ()) or ():
        start, end = max(0.0, float(cy)), min(height, float(cy + ch))
        if cw > 0 and end > start and cx < x1 and cx + cw > x0:
            blocked.append((start, end))
    gaps, low = [], 0.0
    for start, end in sorted(blocked):
        if start > low:
            gaps.append((low, start))
        low = max(low, end)
    if low < height:
        gaps.append((low, height))
    need = ui_kit_select.ROW_HEIGHT * builder.s + (16 if fallback else 8) * builder.s
    usable = [gap for gap in gaps if gap[1] - gap[0] >= need - 1e-6]
    if not usable:
        return (0.0, height) if fallback else None
    middle = anchor[1] + anchor[3] / 2
    return min(usable, key=lambda g: (0.0 if g[0] <= middle <= g[1] else min(abs(g[0] - middle), abs(g[1] - middle)),
                                      -(g[1] - g[0])))


_NOTHING = object()   # No lit option: distinct from an option whose value is None.


def place_overlays(builder, rect, region):
    """Open popovers (``KitBuilder.kit_overlays``) as ``[(name, anchor, params, hits)]``, region pixels: anchored where
    their control is drawn, left out when scrolled/covered out of view, fitted inside the unobscured band."""
    section = builder.section
    scrolling = section is not None and section.get("shown") is not None
    highlights = getattr(builder.ui, "list_highlights", None) or {}
    list_keys = getattr(builder.ui, "list_keys", None) or {}
    builder._hidden_selects, placed = [], []
    for (_kind, name, x, top, w, h, params), extra in getattr(builder, "_overlays", ()):
        dy, vis_top, vis_h = 0.0, top, h
        if scrolling and section["top"] <= top < section["bottom"]:
            dy = -section["offset"]
            cut_top, cut_bottom = max(top + dy, section["top"]), min(top + dy + h, section["top"] + section["shown"])
            if cut_bottom - cut_top <= 0.5:
                if name == "select_popover":
                    open_value = params.get("open_value")
                    key = params.get("list_key") or list_key(params.get("action"), open_value, params.get("open_action"))
                    builder._hidden_selects.append({
                        "key": key, "open_action": params.get("open_action"), "open_value": open_value,
                        "close_action": params.get("close_action"), "close_value": params.get("close_value"),
                        "option_action": params.get("action"), "is_open": params.get("is_open"),
                        "available": params.get("available")})
                continue
            if name == "select_popover":
                vis_top, vis_h = cut_top - dy, cut_bottom - cut_top
        elif scrolling and top >= section["bottom"]:
            dy = -(section["bottom"] - section["top"] - section["shown"])
        if name != "select_popover" and x == 0 and top == 0 and h > builder.height():
            vis_h = builder.height()   # Full-card click-away catcher stays within the scrolled card's height.
        anchor, params = rect(x, vis_top + dy, w, vis_h), dict(params)
        if name == "select_popover":
            from . import canvas_focus, ui_kit_select
            open_action, open_value = params.pop("open_action", None), params.pop("open_value", None)
            close_action, close_value = params.pop("close_action", None), params.pop("close_value", None)
            is_open, is_avail = params.pop("is_open", None), params.pop("available", None)
            key = params.pop("list_key", None) or list_key(params.get("action"), open_value, open_action)
            if key in highlights:   # Host-driven keyboard highlight wins while open (cleared on close).
                params["highlighted"], params["has_lit"] = highlights[key], True
            elif params.get("kit_keys", True) and key in list_keys:
                params["highlighted"], params["has_lit"] = list_keys[key], True
            region_h, row_h = (region[1] if region is not None else None), ui_kit_select.ROW_HEIGHT * builder.s
            band = list_band(builder, anchor, region, rect, fallback=False) if region is not None else None
            if region is not None:
                shown = 0 if band is None else ui_kit_select.rows_shown(len(params["options"]), builder.s, region_h, bounds=band)
                if shown <= 0:
                    builder._hidden_selects.append({
                        "key": key, "open_action": open_action, "open_value": open_value,
                        "close_action": close_action, "close_value": close_value,
                        "option_action": params["action"], "is_open": is_open, "available": is_avail})
                    continue
                first = _list_first(builder, params, region_h, key=key, bounds=band)
                panel, rows = ui_kit_select.popover_rects(anchor, len(params["options"]), builder.s, region_h, True, bounds=band)
                first = ui_kit_select._clamp_first(first, len(params["options"]), len(rows))
                params.update(flip=True, region_h=region_h, band=band, bounds=band, first=first)
                hits = [canvas_focus.tag_select((row_rect, params["action"], opt[0]), key)
                        for row_rect, opt in zip(rows, params["options"][first:])]
                if len(hits) < len(params["options"]):   # A list taller than the unobscured band: a scroll box.
                    params["scroll_box"] = (key, {"rect": panel, "content": len(params["options"]) * row_h,
                                                  "visible": len(hits) * row_h,
                                                  "offset": builder.ui.scroll.get(key, first * row_h), "over": True})
            else:
                panel, rows = ui_kit_select.popover_rects(anchor, len(params["options"]), builder.s, None, False)
                hits = [canvas_focus.tag_select((rect(hx, htop + dy, hw, hh), action, value), key)
                        for hx, htop, hw, hh, action, value in extra]
            params["select_info"] = {
                "key": key, "open_action": open_action, "open_value": open_value, "close_action": close_action,
                "close_value": close_value, "is_open": is_open, "available": is_avail,
                "option_action": params["action"], "options": params["options"], "selected": params.get("selected"),
                "highlighted": params.get("highlighted"), "shown": max(1, len(rows)), "first": params.get("first", 0),
                "row_h": row_h, "panel": panel, "rows": tuple(rows), "bounds": band}
        else:
            skey = params.pop("select_key", None)
            hits = [(rect(hx, htop + dy, hw, min(hh, vis_h) if (hx == 0 and htop == 0 and hh > vis_h) else hh),
                     action, value) for hx, htop, hw, hh, action, value in extra]
            if skey is not None:
                from . import canvas_focus
                hits = [canvas_focus.tag_select(h, skey) for h in hits]
                params["_custom_select_key"] = skey
        placed.append((name, anchor, params, hits))
    return placed


def _list_first(builder, params, region_h, key=None, band=None, bounds=None):
    """First row shown in an open list (pixel scroll in ``ui.scroll`` rounded to whole rows; follows highlight)."""
    from . import ui_kit_select
    ui, options = builder.ui, params.get("options") or ()
    key = key or params.get("list") or list_key(params.get("action"))
    shown = ui_kit_select.rows_shown(len(options), builder.s, region_h, band=band, bounds=bounds)
    most = len(options) - shown
    seen = ui.lists_followed if ui.lists_followed is not None else {}
    ui.lists_followed = seen
    if most <= 0:
        ui.scroll.pop(key, None)
        return 0
    row = ui_kit_select.ROW_HEIGHT * builder.s
    values = [option[0] for option in options]

    def show(value, first):   # The first row that shows ``value``, moved as little as it must be.
        index = values.index(value)
        if first <= index < first + shown:
            return first
        return max(0, min(most, index - (0 if index < first else shown - 1)))
    if key not in ui.scroll:   # Just opened (``KitBuilder.select`` forgets a closed list's offset).
        chosen = params.get("selected")
        ui.scroll[key] = show(chosen, 0) * row if chosen in values else 0.0
    ui.scroll[key] = max(0.0, min(ui.scroll[key], most * row))
    first = int(round(ui.scroll[key] / row))
    lit = params.get("highlighted") if params.get("has_lit", True) else _NOTHING   # Nothing lit, never the None row.
    moved, seen[key] = seen.get(key, _NOTHING) != lit, lit   # Once per highlight: the wheel may scroll it away again.
    if moved and lit in values and show(lit, first) != first:
        first = show(lit, first)
        ui.scroll[key] = first * row
    return first


def apply_overlays(builder, plan, rect, region, hits, copy_rects, snapshot):
    """Place open popovers, resolve icon tip bounds before occlusion, occlude beneath covers in paint order, and settle
    ``plan.focus_order``, ``plan.focus_copies`` and ``plan.focus_rect`` (unioning split fragments of a kit control)."""
    from . import canvas_focus, card_kit_focus as focus_by_place, ui_kit_select
    s, ui = builder.s, builder.ui
    plan.selects = dict(getattr(builder, "_selects", None) or {})
    overlays = place_overlays(builder, rect, region)   # Open popovers: drawn last, hit first.
    painted_at = []
    for idx, (name, anchor, params, _hits) in enumerate(overlays):
        if "scroll_box" in params:   # An open list taller than the region scrolls (card_kit_fit._list_first).
            key, box = params.pop("scroll_box")
            plan.scroll[key] = box
        if "select_info" in params:
            info = params.pop("select_info")
            plan.open_selects.append(info)
            painted_at.append((idx, info))
        elif (sk := params.pop("_custom_select_key", None)) and sk in plan.selects:
            plan.selects[sk] = dict(plan.selects[sk], custom_open=True)
        plan.ops.append(("kit", name, anchor, params, snapshot(ui), s))
    plan.open_select = plan.open_selects[-1] if plan.open_selects else None
    plan.hidden_selects = list(getattr(builder, "_hidden_selects", None) or ())
    plan.hidden_select = plan.hidden_selects[-1] if (plan.open_select is None and plan.hidden_selects) else None
    ui_kit_select.sync_plan_selects(plan, ui)
    from . import card_kit_section as section
    section.withheld_hint(builder, plan, rect)   # Also under a side strip; a licence it cannot accept: make room.
    for x, top, w, h, action, value in hits:
        if (action, value) not in plan.withheld:   # A licence it cannot accept here: no hit, no Tab stop.
            plan.hits.append((rect(x, top, w, h), action, value))
    # Resolve each icon tip's exact region rect before covers split hits into fragments (card_tips._at).
    plan.tips, plan.tip_places = dict(builder.tips), {}
    for key, place in builder.tip_places.items():
        x, w, h = place
        exact = next((r for r, a, v in plan.hits if (a, v) == key and abs(r[0] - plan.card[0] - x) < 0.5
                      and abs(r[2] - w) < 0.5 and abs(r[3] - h) < 0.5), None)
        plan.tip_places[key] = exact if exact is not None else place
    # In paint order: each popover takes what it paints over from the card and from the popovers drawn before it.
    plan.covers = [overlay_cover(name, anchor, params, s) for name, anchor, params, _h in overlays]
    for idx, info in painted_at:
        info["above_covers"] = tuple(plan.covers[idx + 1:])
    covered = []
    for cover, (*_rest, extra) in zip(plan.covers, overlays):
        kept = canvas_focus.occlude(plan.hits, cover)
        covered += [hit for hit in plan.hits if (hit[1], hit[2]) not in [(h[1], h[2]) for h in kept]]
        plan.hits = kept + list(extra)
    focus = [stop for stop in builder.focus if stop not in plan.withheld]   # No dead Tab stop.
    lost = set(focus) - set(canvas_focus.uncovered(list(focus), covered, plan.hits))
    stops = focus_by_place.uncovered(list(focus), copy_rects, plan.covers, lost)   # By place.
    plan.focus_order, plan.focus_copies = stops
    ui.focus_stops, ui.focus_at = tuple(focus), focus_by_place.place_of(*stops[:1], ui, stops[1])
    if ui.focus is not None and plan.focus_rect is None:   # A kit component's own control: union only its own fragments.
        matched = [hit for hit in plan.hits if (hit[1], hit[2]) == ui.focus]
        plan.focus_rect = canvas_focus.control_rect(matched, getattr(ui, "focus_k", None) or 0)


def popover_key(plan, ui, event, act):
    """Forwarded to ``ui_kit_select.popover_key``."""
    from . import ui_kit_select
    return ui_kit_select.popover_key(plan, ui, event, act)


def overlay_cover(name, anchor, params, scale):
    """Region rect an open popover paints over the card (used by ``canvas_focus.occlude``)."""
    if name == "select_popover":
        from . import ui_kit_select
        return ui_kit_select.popover_rects(anchor, len(params.get("options", ())), scale, params.get("region_h"),
                                           params.get("flip", True), band=params.get("band"),
                                           bounds=params.get("bounds"))[0]
    return anchor


def _shown(builder, box, rect):
    """``box`` cut to the window of the scroll section it is in (the part the wheel can reach), else as it is."""
    section = builder.section
    if section is None or section.get("shown") is None:
        return box
    window = rect(0, section["top"], builder.width, section["shown"])
    y0, y1 = max(box[1], window[1]), min(box[1] + box[3], window[1] + window[3])
    return (box[0], y0, box[2], max(0.0, y1 - y0))


def scroll_box_at(plan, x, y, delta=0.0):
    """The scroll box under ``(x, y)`` a wheel turn of ``delta`` (pixels down) moves: the innermost first (a scroll box
    inside a scrolled card), then the one around it once the inner one is at its end that way; None when none
    moves (``delta`` 0: the innermost under the point). Over an open popover (``plan.covers``) the wheel is the
    popover's, never the card's beneath it: only an open list's own box (``"over"``: a list taller than the region)
    takes it there."""
    covered = any(c[0] <= x <= c[0] + c[2] and c[1] <= y <= c[1] + c[3] for c in getattr(plan, "covers", ()))
    under = sorted((not box.get("over"), box["rect"][2] * box["rect"][3], key) for key, box in plan.scroll.items()
                   if (box.get("over") or not covered) and box["rect"][3] > 0 and box["rect"][0] <= x <= box["rect"][0] + box["rect"][2]
                   and box["rect"][1] <= y <= box["rect"][1] + box["rect"][3])
    for _over, _area, key in under:
        box = plan.scroll[key]
        offset, most = box.get("offset", 0.0), max(0.0, box["content"] - box["visible"])
        if not delta or (delta > 0 and offset < most) or (delta < 0 and offset > 0):
            return key
    return None


def follow_focus(builder, section, most):
    """The section's offset, moved to bring the focused control whole into its window when the keyboard focus has
    just moved to it (Tab; ``UiState.followed`` remembers it, so the wheel may scroll it away again), and written back
    to the card's scroll state; else as it was (2.2.0 card kit review, SHOULD-3: Return acted on a control out of
    view). Once per (focus, size, section key): a card that builds twice at one size in one layout (a list section,
    then the whole card rebuilt) gives each build its own section key."""
    ui, offset = builder.ui, section["offset"]
    focus = getattr(ui, "focus", None)
    seen = None if focus is None else (focus, getattr(ui, "focus_k", None) or 0, round(builder.s, 4),
                                       section["key"])   # Once per control copy, size and section.
    if seen is None or getattr(ui, "followed", None) == seen:
        ui.followed = seen
        return offset
    ui.followed, section["followed"] = seen, True   # This layout follows it (relimit follows again in its window).
    from . import card_kit_section
    copies = getattr(builder, "hit_copy", {})   # The focused copy's own hit (card_kit_focus), not another copy's.
    for hit in builder.hits[section["hits"]:section["hits_end"]]:
        _x, top, _w, h, action, value = hit
        if (action, value) != focus or copies.get(id(hit), 0) != (getattr(ui, "focus_k", None) or 0):
            continue
        h = card_kit_section.extent(builder, action, value, h)   # A licence's whole group comes into view (r9 #9).
        visible = section["shown"]
        margin = max(0.0, min(6 * builder.s, (visible - h) / 2))   # The focus ring's room, when there is.
        if h > visible:   # Taller than the window: its top, where a checkbox's box and its words begin.
            offset = top - section["top"]
        elif top - margin - offset < section["top"]:
            offset = top - margin - section["top"]
        elif top + h + margin - offset > section["top"] + visible:
            offset = top + h + margin - section["top"] - visible
        offset = max(0.0, min(offset, most))
        ui.scroll[section["key"]] = offset
        break
    return offset
