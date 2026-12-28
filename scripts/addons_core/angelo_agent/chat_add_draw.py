# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Draws the composer's + menu, the launcher (``chat_add_layout`` places it, ``chat_add_nav`` holds its view).

The bar (search field, Attach), then the top level's grid of tiles, a group's page (Back and the group's rows, drawn by
``chat_add_menu.draw_rows`` as the Flows popup draws them) or the search results, then the footer: the strip that
describes the pointed-at tile, and the footer's text buttons (Learn, Report a bug, Request a feature). Every clickable
thing records its hit (action, value) and, for the keyboard, its stop (row, column) in reading order. Tiles are
pictures: in a right-to-left language the canvas mirrors the grid and ``canvas_rtl.upright`` keeps each tile unmirrored.
"""

import functools
import math
from contextlib import nullcontext
from itertools import islice

from . import canvas_rtl, chat_add_layout as layout, chat_add_menu as menu, chat_add_nav as nav
from . import scissor_rect
from . import chat_band_overflow, chat_destinations, plus_glyphs, rtl_layout, rtl_text, ui_tokens
from .ui_shell.navigation import organize_group_page_rows
from .ui_text import iface_, join, n_, plural_

CHOOSING = ("popup_add_pick", "popup_add_choose", "popup_add_fit")   # Rows that choose a tool Angelo adds at Send.


@functools.lru_cache(maxsize=4096)
def _width(view, glyphs, size, scale, font, probe):
    """Cache the width of the glyphs Blender draws at this size, scale and font."""
    return view.measure(glyphs, size, shaped=False)


PROBE = "Mg0 · あ"   # Measured uncached once per layout: a reloaded font (same id, other metrics) changes the key.


def _measure(view):
    key = (getattr(view, "_scale", 1.0), getattr(view, "_font", 0), view.measure(PROBE, layout.TITLE))

    def measure(text, size):
        # Raw RTL and draw-ready text can compare equal before shaping and draw different glyphs.
        glyphs = canvas_rtl.visual(text, remember=False)
        return _width(view, str(glyphs), size, *key)

    return measure


def _lines(view, text, width, size):
    """Wrap outside the shared row cache so layout probes cannot cache the proposed rows."""
    if not (canvas_rtl.has_rtl(text) or rtl_text.strip_isolates(text) != text):
        from . import canvas_wrap
        yield from (line.rstrip() for line, _ in canvas_wrap.iter_wrap(text, width, size, view._font, scale=view._scale))
        return
    with rtl_text.probing():
        logical, spans = rtl_text.logical_for_cut(text)

    def measure(part):
        return view.measure(part, size, shaped=False)

    for row, offset, carry, _ in rtl_layout.source_rows(logical, spans, measure, width):
        yield rtl_text.cut_visual(row, spans, offset, carried=carry)


def _whole_visible(rect, clip, width, height):
    from .chat_hit_testing import clip_rect
    bounds = clip_rect(clip, (0, 0, width, height)) if clip else (0, 0, width, height)
    if bounds is None:
        return False
    rx, ry, rw, rh = rect
    bx, by, bw, bh = bounds
    return rx >= bx - 0.5 and ry >= by - 0.5 and rx + rw <= bx + bw + 0.5 and ry + rh <= by + bh + 0.5


def row_identified(row, rect, area, width, height):
    """Whether an identifying list row (pending Remove/Send/etc.) shows its title and complete queue id inside ``area``."""
    tag = row.get("identify")
    rx, ry, rw, rh = rect
    lines, titles = row.get("subtitle_lines") or (), row.get("title_lines") or ()
    if not titles:
        return False
    id_ok = (chat_band_overflow.has_identifier(titles[0], tag) if row.get("inline_identify")
             else bool(lines) and any(chat_band_overflow.has_identifier(line, tag) for line in lines))
    if not id_ok:
        return False
    _, _, text_top, text_bottom = chat_band_overflow.row_text_y(rh, len(titles), len(lines), menu.TITLE_LINE, menu.LINE)
    return _whole_visible((rx, ry + text_bottom, rw, max(1, text_top - text_bottom)), area, width, height)


def _hit(view, state, rect, action, value, clip, width, height):
    from .chat_hit_testing import clip_rect
    visible = clip_rect(rect, clip) if clip else rect
    visible = clip_rect(visible, (0, 0, width, height)) if visible else None
    if visible:
        state["popup_hits"].append((visible, action, value))
        return visible
    return None


def _focused(popup, action, value):
    stops, cursor = popup.get("stops") or [], popup.get("cursor")
    return (popup.get("keyboard") and cursor is not None and cursor < len(stops)
            and stops[cursor][:2] == (action, value))


def _highlight(view, popup, rect, action, value, radius=9):
    x, y, w, h = rect
    if popup.get("hover") == (action, value) or _focused(popup, action, value):
        view.shape(x, y, w, h, ui_tokens.HIGHLIGHT, radius)
    if _focused(popup, action, value):   # The keyboard's place: the shared ring, so it reads without colour.
        from . import ui_kit
        ui_kit.focus_ring(view, rect, radius, 1.0)


def _magnifier(view, x, y, color):
    points = [(x + 4.8 * math.cos(math.radians(i * 30)), y + 4.8 * math.sin(math.radians(i * 30))) for i in range(13)]
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        view.stroke(ax, ay, bx, by, color, 1.4)
    view.stroke(x + 3.6, y - 3.6, x + 7.5, y - 7.5, color, 1.6)


def placeholder(view, room):
    """The search field's placeholder that fits ``room`` whole: "Search Angelo", else "Search", else none (the
    magnifier alone says what the field is): never a cut word."""
    for message in (nav.SEARCH, nav.SEARCH_SHORT):
        if view.measure(iface_(message), 12.5) <= room:
            return iface_(message)
    return ""


def _bar(view, state, popup, geometry, items, width, height):
    sx, sy, sw, sh = geometry["search"]
    query = popup.get("query", "")
    view.shape(sx, sy, sw, sh, ui_tokens.TEAL if query else ui_tokens.HIGHLIGHT, 9)
    view.shape(sx + 1, sy + 1, sw - 2, sh - 2, ui_tokens.WELL, 8)
    _magnifier(view, sx + 16, sy + sh / 2 + 1, ui_tokens.MUTED)
    compact_notice = popup.get("notice") if not geometry.get("strip_lines") else ""
    shown = compact_notice or query or placeholder(view, sw - 44)
    color = ui_tokens.AMBER if compact_notice else (ui_tokens.TEXT if query else ui_tokens.MUTED)
    view.text(view.elide(shown, sw - 44, 12.5), sx + 30, sy + 12, 12.5, color)
    if query and not compact_notice:   # The caret after the typed text: typing always goes here.
        cx = sx + 30 + min(view.measure(shown, 12.5), sw - 44) + 2
        if canvas_rtl.mirrored() and not canvas_rtl.has_rtl(shown):   # Latin typed in a mirrored field reads
            cx = sx + 30 - 4                                            # left to right: its end is the field's start.
        view.shape(cx, sy + 9, 1.5, 16, ui_tokens.TEAL)
    _hit(view, state, geometry["search"], "popup_add_search", None, None, width, height)
    stops = []
    for index, rect in geometry["attach"]:
        item = items[index]
        active_learn = item.get("feature") == "learn" and state.get("learn_mode") not in (None, "", "OFF")
        _highlight(view, popup, rect, item["action"], item["value"])
        if popup.get("hover") != (item["action"], item["value"]) and not _focused(popup, item["action"], item["value"]):
            view.shape(*rect, ui_tokens.TEAL_SOFT if active_learn else ui_tokens.HIGHLIGHT, 9)
        compact = geometry.get("attach_compact")
        cx, cy = rect[0] + (rect[2] / 2 if compact else 17), rect[1] + rect[3] / 2
        paper = ui_tokens.over(ui_tokens.TEAL_SOFT, ui_tokens.MENU) if active_learn else ui_tokens.HIGHLIGHT
        plus_glyphs.small(view, item.get("glyph"), cx - plus_glyphs.SMALL / 2, cy - plus_glyphs.SMALL / 2,
                          paper)   # Its own mark (test_native_plus_menu_glyphs: none borrowed).
        if not compact:   # Icon-only when the field needs the room; the hover strip still names the button.
            view.text(item["title"], rect[0] + 30, rect[1] + 12, layout.TITLE)
        _hit(view, state, rect, item["action"], item["value"], None, width, height)
        stops.append((item["action"], item["value"], -1, 1 + len(stops)))
    return stops


def _cells(view, state, popup, geometry, items, chosen, width, height):
    lx, ly, lw, lh = clip = geometry["list_rect"]
    with scissor_rect.clip(*view._scissor(lx, ly, lw, lh)):   # Inside the popup's chrome, put back after.
        for heading, (hx, hy, hw, hh) in geometry["headings"]:
            view.text(heading, hx + 6, hy + 5, 11, ui_tokens.MUTED)   # As translated: never upper-cased
        picked = {choice["tool"] for choice in chosen}
        rows, stops = sorted({round(cell["rect"][1], 1) for cell in geometry["cells"]}, reverse=True), []
        names, tip = popup.setdefault("names", {}), None
        titles = popup.setdefault("titles", {})   # Each tile's title alone, as its lines show it (qa_plus_menu.words_whole).
        for cell in geometry["cells"]:
            item, (x, y, w, h) = items[cell["index"]], cell["rect"]
            _highlight(view, popup, cell["rect"], item["action"], item["value"])
            if not geometry.get("bare"):   # A one-column menu too narrow for a word beside it: the title alone.
                with canvas_rtl.upright(x + 4, 32) as gx:
                    menu.draw_glyph(view, item.get("glyph") or "dot", gx, y + (h - 32) / 2)
            lines, title_x = cell["lines"], geometry.get("title_x", layout.TITLE_X)
            top = y + (h + (len(lines) + bool(cell.get("choice"))) * layout.TITLE_LINE) / 2
            for n, line in enumerate(lines):
                view.text(line, x + title_x, top - (n + 1) * layout.TITLE_LINE + 3.5, layout.TITLE)
            if cell.get("choice"):   # A folded composer control's current choice (chat_destinations.folded_rows).
                view.text(cell["choice"], x + title_x, top - (len(lines) + 1) * layout.TITLE_LINE + 4, layout.WHY,
                          ui_tokens.MUTED)
            if cell.get("spans") and item.get("collapsed") and len(lines) == 1:   # A row to itself: what it holds.
                start = x + title_x + view.measure(lines[0], layout.TITLE) + 12
                end = x + w - layout._end(item["kind"] == "group", title_x) - 6
                held = contents(item.get("member_titles", ()), lambda text: view.measure(text, layout.WHY), end - start,
                                lambda count: iface_(MORE_COUNT, count=count))
                if held:
                    view.text(held, start, top - layout.TITLE_LINE + 3.5, layout.WHY, ui_tokens.MUTED)
            if item["kind"] == "group" and not geometry.get("bare"):
                view.icon("next", x + w - 10, y + h / 2, ui_tokens.MUTED)
            if item["feature"] in picked:   # A chosen tool (a base mesh, the hands): a teal check on its tile.
                from . import ui_kit
                ui_kit.check(view, x + w - (24 if item["kind"] == "group" else 12), y + h / 2, 1.0, ui_tokens.TEAL, 1.6)
            if tag := item.get("identify"):
                text_h = (len(lines) + bool(cell.get("choice"))) * layout.TITLE_LINE
                text_rect = (x + title_x, top - text_h,
                             max(1, w - title_x - layout._end(item["kind"] == "group", title_x)), text_h)
                id_text = cell.get("choice") or (lines[0] if cell.get("inline_identify") and lines else "")
                shown_ok = (bool(lines) and chat_band_overflow.has_identifier(id_text, tag)
                            and _whole_visible(text_rect, clip, width, height))
            else:
                shown_ok = True
            visible = (_hit(view, state, cell["rect"], item["action"], item["value"], clip, width, height)
                       if shown_ok else None)
            whole = join([item["title"], item["why"]]) if "value_line" in item and item["why"] else item["title"]
            names[(item["action"], item["value"])] = whole   # Each tile's accessible name: its whole title (and value).
            titles[(item["action"], item["value"])] = item["title"]
            if visible and cell.get("elided") and (popup.get("hover") == (item["action"], item["value"])
                                                   or _focused(popup, item["action"], item["value"])):
                tip = (visible, whole)
            column = 0 if x <= lx + 1 else 1   # Every tile is a stop, in view or not (a narrow chat's grid scrolls).
            stops.append((item["action"], item["value"], rows.index(round(y, 1)), column, cell["rect"]))
    popup["tip_due"] = tip   # Drawn last, outside the popup's clip, over the footer and scrollbar too (draw; CW-11).
    return stops


def _footer(view, state, popup, geometry, items, text, width, height, name="", color=None):
    """The strip (``text``; its leading ``name``, the pointed-at tile's title, in the brighter text colour) and the
    footer's text buttons."""
    x, _, w, _ = geometry["rect"]
    view.shape(x + 1, geometry["footer_top"], w - 2, 1, ui_tokens.HIGHLIGHT)
    sx, sy, sw, sh = geometry["strip"]
    for n, line in enumerate(islice(_lines(view, text, sw - 28, layout.WHY), geometry["strip_lines"])):
        baseline = sy + sh - layout.STRIP_PAD / 2 - (n + 1) * layout.WHY_LINE + 3.5
        view.text(line, sx + 14, baseline, layout.WHY, color or ui_tokens.MUTED, shaped=False)
        if not n and name and line.startswith(name) and not canvas_rtl.mirrored() and not canvas_rtl.has_rtl(line):
            view.text(name, sx + 14, baseline, layout.WHY, ui_tokens.TEXT)
    stops = []
    if geometry["links"]:
        view.shape(x + 1, sy, w - 2, 1, ui_tokens.HIGHLIGHT)
    for index, (lx, ly, lw, lh) in geometry["links"]:
        item = items[index]
        lit = popup.get("hover") == (item["action"], item["value"]) or _focused(popup, item["action"], item["value"])
        _highlight(view, popup, (lx - 4, ly + 3, lw + 8, lh - 6), item["action"], item["value"], 7)
        ly += (lh - layout.LINK) / 2   # Centred in a wrapped footer's lower row (layout.LINK_WRAPPED).
        plus_glyphs.small(view, item.get("glyph"), lx, ly + 5, ui_tokens.MENU)   # Its own mark, as on its tile.
        view.text(item["title"], lx + layout.LINK_ICON + 6, ly + 10, layout.WHY,
                  ui_tokens.TEXT if lit else ui_tokens.MUTED)
        ly -= (lh - layout.LINK) / 2
        _hit(view, state, (lx - 4, ly, lw + 8, lh), item["action"], item["value"], None, width, height)
        stops.append((item["action"], item["value"], 10 ** 6, len(stops)))
    return stops


def _list(view, state, popup, geometry, rows, header, width, height):
    """A group's page or the search results: rows as the Flows popup draws them, scrolling inside the list area. A
    page's leading toggles (the base meshes' "Match the size of …") are pinned under its header: they apply to the
    chosen row, so scrolling to that row never hides them."""
    area = geometry.get("page_rect", geometry["list_rect"])   # The list's room before the grid's own cue band.
    menu.wrap_subtitles(view, rows, area[2], whole=True, max_height=area[3])   # Never cut: rows grow (identifying rows compact to fit).
    heights = [menu.row_height(row) for row in rows]
    pinned = 0
    while header and pinned < len(rows) and rows[pinned]["kind"] == "toggle":
        pinned += 1
    titles, header_height = _page_header(view, popup, area[2]) if header else ([], 0)
    top = header_height + sum(heights[:pinned])
    placed = layout.stack(heights[pinned:], area, popup.get("scroll", 0), top)
    chosen = next((i for i, row in enumerate(rows[pinned:]) if row.get("selected")), None)
    if popup.pop("reveal_selected", False) and chosen is not None:   # Centred in the page's list.
        above = sum(heights[pinned:][:chosen])
        target = above - (placed["area"][3] - heights[pinned + chosen]) / 2
        placed = layout.stack(heights[pinned:], area, target, top)
    popup["scroll"] = placed["scroll"]
    stops = []
    clipped = bool(header and placed["header_scrolls"])   # Too little room to pin it: it scrolls, clipped to the list.
    with scissor_rect.clip(*view._scissor(*placed["area"])) if clipped else nullcontext():
        if header:
            hx, hy, hw, hh = placed["header"]
            hy = hy + hh - layout.PAGE_HEADER   # The Back row at the header's top, pinned toggles under it.
            back = (hx, hy + 5, 26, 26)
            target = ("popup_add_back", popup["page"])
            _highlight(view, popup, back, *target, 7)
            if popup.get("hover") != target and not _focused(popup, *target):
                view.shape(*back, ui_tokens.HIGHLIGHT, 7)
            view.stroke(hx + 15, hy + 23, hx + 10, hy + 18, ui_tokens.TEXT, 1.6)
            view.stroke(hx + 10, hy + 18, hx + 15, hy + 13, ui_tokens.TEXT, 1.6)
            for n, line in enumerate(titles):   # Whole, on as many lines as the header's width takes (page_header).
                view.text(line, hx + 36, hy + 13 - n * layout.PAGE_TITLE_LINE, 13)
            _hit(view, state, back, "popup_add_back", popup["page"], placed["area"] if clipped else None, width, height)
            stops.append(("popup_add_back", popup["page"], -1, 0))
            rects, below = [], hy - layout.PAGE_TITLE_LINE * (len(titles) - 1)   # Under the title's last line.
            for rh in heights[:pinned]:
                below -= rh
                rects.append((hx, below, hw, rh))
            if pinned:
                stops += menu.draw_rows(view, state, popup, rows[:pinned], rects,
                                        placed["area"] if clipped else (hx, below, hw, hy - below), width, height,
                                        pinned=not clipped)
    stops += menu.draw_rows(view, state, popup, rows[pinned:], placed["rows"], placed["area"], width, height,
                            first=pinned)
    if header and not placed["header_scrolls"]:   # The list scrolls under this line: a row cut at the top is cut by
        # a rule, not by the header.
        ax, ay, aw, ah = placed["area"]
        view.shape(ax, ay + ah, aw, 1, ui_tokens.HIGHLIGHT)
    return placed, stops


def _rows(popup, current, chosen, fit_target, worker, folded=(), overflow=()):
    """The rows of the open page, or the search results (a note when nothing matches)."""
    if current == "page":
        rows = chat_destinations.group_rows(popup["page"], chosen, fit_target, worker, folded)
        rows = organize_group_page_rows(popup["page"], rows)
    else:
        key = (popup["query"], fit_target, worker, repr(chosen), overflow)   # Searched once per change.
        if popup.get("results_for") != key:
            popup["results"] = nav.search(popup["query"], chosen, fit_target, worker, menu._shown, overflow=overflow)
            popup["results_for"] = key
        rows = [dict(row) for row in popup["results"]] or [
            {"kind": "note", "label": (nav.NO_MATCH, {"query": popup["query"]})}]
    for row in rows:
        if row["kind"] == "toggle":
            row["on"] = bool(popup.get("fit"))
    return rows


def _need(view, popup, rows, width, page):
    """The list room a page needs for its header (with its pinned toggles) and its tallest row, or the results for
    their tallest row: the menu is placed again with it when the top level left less (2.2.0: at 1024 x 700 and 2
    Generation Flows' page showed its header and part of a row)."""
    menu.wrap_subtitles(view, rows, width, whole=True)
    heights = [menu.row_height(row) for row in rows]
    pinned = 0
    while page and pinned < len(rows) and rows[pinned]["kind"] == "toggle":
        pinned += 1
    header = _page_header(view, popup, width)[1] if page else 0
    return header + sum(heights[:pinned]) + max(heights[pinned:], default=0)


def _page_header(view, popup, width):
    title = menu._label(chat_destinations.page_title(popup["page"]))
    return layout.page_header(title, view.measure, width)


def top_level(view, width, height, bottom, worker=False, scroll=0, page_least=0, folded=(), *,
              probe_grid=False, send_value=None, overflow=()):
    """The menu's entries, their shown text (``items``) and the top level's geometry for a chat of ``width`` x
    ``height`` whose composer's top is ``bottom``, measured with the canvas's fonts in the current language: what
    ``draw`` places, and what the GUI fold suite checks at other window sizes. ``folded``: the composer controls its
    chat has no room for (``chat_destinations.folded_rows``)."""
    entries = [*overflow, *chat_destinations.entries(worker, folded, send_value=send_value)]
    from . import chosen_tools

    def shown(entry):
        with rtl_text.probing() if probe_grid and entry.get("placement", "grid") == "grid" else nullcontext():
            return dict(entry, title=menu._shown(entry, "label"), why=menu._shown(entry, "subtitle"),
                        section=menu._label(entry["section"]), section_id=entry["section"])

    items = [shown(entry) for entry in entries]
    with rtl_text.probing() if probe_grid else nullcontext():
        items, geometry = layout.fit(items, _measure(view), lambda text, w, size: _lines(view, text, w, size), width,
                                     height, bottom, collapsed_tile, hint=iface_(nav.HINT), scroll=scroll,
                                     notes=(iface_(chosen_tools.FOOTER),), search_label=iface_(nav.SEARCH),
                                     search_short=iface_(nav.SEARCH_SHORT), page_least=page_least)
    return entries, items, geometry


def collapsed_tile(section, members):
    """The one tile of a section the window has no room for (``chat_add_layout.fit``): the section's name, how many
    features it holds, and its first tile's picture; it opens the section as a page. ``section`` None: the footer's
    links as one More link, opening their page."""
    if section is None:
        page = chat_destinations.MORE_PAGE
        return {"kind": "group", "action": "popup_add_group", "value": page, "feature": page,
                "title": iface_(chat_destinations.MORE), "why": "", "glyph": "more", "section": "",
                "section_id": "", "placement": "footer", "collapsed": True,
                "members": tuple(member["feature"] for member in members),
                "member_titles": tuple(member.get("title", "") for member in members)}
    page = chat_destinations.section_page(section)
    return {"kind": "group", "action": "popup_add_group", "value": page, "feature": page, "title": iface_(section),
            "why": plural_(len(members), "{count} feature", "{count} features"), "glyph": members[0].get("glyph") or "dot",
            "section": "", "section_id": "", "placement": "grid", "collapsed": True,
            "members": tuple(member["feature"] for member in members),
            "member_titles": tuple(member.get("title", "") for member in members)}


MORE_COUNT = n_("+{count}")   # A collapsed tile's line: how many of its tiles' titles did not fit.


def contents(titles, measure, room, more=lambda count: "+%d" % count):
    """A collapsed tile's one line of what it holds: its tiles' titles, whole, as many as ``room`` takes, then how
    many are left out (``more``: "+5"; an ellipsis read as a cut title, qa's cut check); "" when not even the first
    fits."""
    titles = [title for title in titles if title]
    for count in range(len(titles), 0, -1):
        text = join(list(titles[:count]) + ([] if count == len(titles) else [more(len(titles) - count)]))
        if measure(text) <= room:
            return text
    return ""


def draw(view, state, controller, width, height, fit_target):
    """Draw the open menu; ``fit_target`` is the selected mesh's shown name or ''. Everything is clipped: the chrome to
    the popup, and each list (the grid, a page's pinned rows, its scrolling rows) to its own area, so no row ever draws
    over the bar, a page's header, the strip or the footer (1.0.8 cut 03cb462ddb5: the scissor was set but its test was
    off, and a scrolled page's rows ran over the header and the hint)."""
    with scissor_rect.scope() as clipping:   # The caller's scissor put back after: no popup rectangle left behind.
        _draw(view, state, controller, width, height, fit_target, clipping)
    tip = state["popover"].pop("tip_due", None)
    if tip:   # A shortened tile's or row's whole text: after the popup's clip and chrome, so nothing cuts or covers it
        from . import canvas_controls, chat_cover_input, chat_covers   # (2.2.0 review: a row's tooltip ran past the list's
        # clip under the footer). Too big for the menu it is the window's own tooltip (window_tips), never while the
        # keyboard drives the menu; painted here, it owns every pixel it paints: the rows under it and, past the
        # panel, the canvas.
        rect = canvas_controls.tip(view, tip[0], tip[1], 1.0, width, height, keep_anchor=True,
                                   allow_window=not state["popover"].get("keyboard"))
        if rect:
            chat_cover_input.popover_tip(state, rect)
            chat_covers.cover(state, rect, tip=True)


def _draw(view, state, controller, width, height, fit_target, clipping):
    from .worker_routing import worker_snapshots   # A worker's chat is offered only what its Send runs.
    popup = state["popover"]
    chosen = list(getattr(controller, "chosen_tools", ()) or ())
    worker = bool(worker_snapshots(controller))
    if not popup.get("launcher"):   # A new menu: no keyboard stop yet (the popover's cursor was another list's).
        popup.update(launcher=True, cursor=None, cursor_key=None, keyboard=False)
    popup["esc_back"] = bool(popup.get("query") or popup.get("page"))
    if not fit_target:
        popup["fit"] = False
    current = nav.mode(popup)
    folded = state.get("composer_folded", ())   # The composer's controls this chat has no room for (chat_composer).
    send_value = state.get("composer_send_value")
    overflow = chat_band_overflow.rows(view, state, controller, width)
    entries, items, geometry = top_level(view, width, height, state.get("add_bottom", 120), worker,
                                         popup.get("scroll", 0) if current == "top" else 0, folded=folded,
                                         probe_grid=current != "top", send_value=send_value, overflow=overflow)
    rows = None if current == "top" else _rows(popup, current, chosen, fit_target, worker, folded, overflow)
    if rows is not None:   # A page or the results: room for their header and tallest row, as for the grid's.
        with rtl_text.probing():
            need = _need(view, popup, rows, geometry["page_rect"][2], current == "page")
        if need > geometry["page_rect"][3] + 0.5:
            entries, items, geometry = top_level(view, width, height, state.get("add_bottom", 120), worker, 0, need,
                                                 folded, probe_grid=True, send_value=send_value, overflow=overflow)
    popup["entries"] = entries
    popup["names"] = {}   # (action, value) -> the whole title of each tile and row drawn (shortened or not).
    popup["titles"] = {}
    popup["drawn_page"] = popup.get("page") if current == "page" else None   # Its Back may be scrolled out of view.
    for cell in geometry["cells"]:   # What each tile opens, laid out even when scrolled out of view (qa_plus_menu.step).
        cell["action"], cell["value"] = items[cell["index"]]["action"], items[cell["index"]]["value"]
    # What a collapsed tile or the More link holds (chat_add_layout.fit), for the fold audits and the keyboard's reveal.
    popup["collapsed"] = {item["value"]: list(item["members"]) for item in items if item.get("collapsed")}
    hint = iface_(nav.HINT)
    x, y, w, h = geometry["rect"]
    state["popup_rect"] = geometry["rect"]
    clipping.narrow(*view._scissor(x, y, w, h))   # The chrome: the popup; each list clips to its own area inside it.
    view.shape(x, y, w, h, ui_tokens.HIGHLIGHT, 15)
    view.shape(x + 1, y + 1, w - 2, h - 2, ui_tokens.MENU, 14)
    stops = _bar(view, state, popup, geometry, items, width, height)
    strip, description = hint, None
    if current == "top":
        popup["rows"] = entries
        popup["scroll"] = geometry["scroll"]
        stops += _cells(view, state, popup, geometry, items, chosen, width, height)
        scroll = {"max_scroll": geometry["max_scroll"], "area": geometry["list_rect"], "cue": geometry["cue"]}
        lookup = {(item["action"], item["value"]): item for item in items}
    else:
        popup["rows"] = rows
        placed, list_stops = _list(view, state, popup, geometry, rows, current == "page", width, height)
        stops += list_stops
        scroll = {"max_scroll": placed["max_scroll"], "area": placed["area"], "cue": placed["cue"]}
        # A page's or a result's rows say what they do on their own lines; the strip describes the page itself: what
        # a chosen tool does (Angelo adds it at Send) on a page of choices, else the group's own description.
        lookup = {(item["action"], item["value"]): item for item in items}
        if current == "page":
            from . import chosen_tools
            group = lookup.get(("popup_add_group", popup["page"]))
            if any(row.get("action") in CHOOSING for row in rows):
                strip = iface_(chosen_tools.FOOTER)
            elif group and group.get("why"):
                description = group
    pointed = popup.get("hover")
    if popup.get("keyboard") and popup.get("cursor") is not None and popup["cursor"] < len(popup.get("stops") or []):
        pointed = tuple(popup["stops"][popup["cursor"]][:2])
    item, name = lookup.get(pointed), ""
    if item and item.get("why"):
        description, name = item, item["title"]
    if description is not None:
        strip = layout.describe(description, logical=True)
    notice = popup.get("notice")
    if notice:
        strip, name = notice, ""
    stops += _footer(view, state, popup, geometry, items, strip, width, height, name,
                     ui_tokens.AMBER if notice else None)
    keep = popup.get("cursor_key")
    if keep is not None and popup.get("cursor") is not None:   # The keyboard cursor stays on its row when rows that
        popup["cursor"] = next((i for i, stop in enumerate(stops) if tuple(stop[:2]) == keep), None)   # arrive move it.
    popup["stops"] = stops
    popup["layout"] = dict(geometry, drawn_scroll=popup.get("scroll", 0), **scroll)
    menu.draw_scrollbar(view, popup, scroll["area"])

