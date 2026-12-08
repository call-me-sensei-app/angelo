# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The composer's + menu (the launcher, 1.0.8) as the GUI suites drive it: reads of a chat's canvas state, no Blender.

The menu's top level is a grid of tiles that never scrolls; a group (Generation Flows, the base meshes, Video, Render,
the engines) opens as a page of its own in the same popup, with a Back button, and only a page's rows may scroll;
nothing is remembered between openings. A suite reaches a row inside a group as a person does: it clicks the group's
tile, then, once the page is drawn, the row, wheel-scrolling the page while the row is below its fold. ``step`` says
which of those comes next from the last draw; each suite sends the click or wheel with its own input
(``event_simulate``, ``qa_input.press`` or the chat operator's modal), so one plan serves every suite. ``fold`` is the
launcher's promise as a record: every top-level feature has a hit wholly inside the popup, which fits its region and
does not scroll.

``view`` is a chat's canvas state (``chat_view._views[area]``): ``popover`` (kind ``"add"``: ``page``, ``query``,
``rows``, ``scroll``, ``layout`` with ``rect`` and ``max_scroll``), ``popup_hits`` [(rect, action, value)] and
``popup_rect``, all in chat layout units, y up: a click goes where ``qa_hit.point(qa_hit.LAYOUT, ...)`` puts it
(scaled, mirrored right to left). Other popovers (the model list) have no pages: ``step`` treats them as a plain
list, so a suite uses one click helper for every popup.
"""

import time

from qa_plus_menu_shapes import LAST, blank_hits, invisible, recorded_shapes, to_framebuffer  # noqa: F401

KIND = "add"
GROUP, BACK = "popup_add_group", "popup_add_back"
SETTLE = 1.5   # Seconds a sent tile or Back click has to draw its page before it is sent again.
_sent = {}     # ("open" | "back", group) -> when it was sent.


def popup(view):
    return (view or {}).get("popover") or {}


def drawn(view):
    """Whether the menu's last draw shows its current scroll: its hits are what is on screen. After a wheel step the
    scroll moves at once and the hits only at the next draw, which a slow draw (right-to-left text under software GL)
    can leave for longer than a suite's tick; a step read in between aims at the rows of the scroll before."""
    menu = popup(view)
    layout = menu.get("layout")
    return not layout or abs(layout.get("drawn_scroll", menu.get("scroll", 0)) - menu.get("scroll", 0)) < 0.5


def is_open(view):
    return popup(view).get("kind") == KIND


def page(view):
    """The group page the menu is on (``popover["page"]``), or None at the top level."""
    return popup(view).get("page") or None


def hits(view):
    return list((view or {}).get("popup_hits") or ())


def _matcher(matches):
    if matches is None:
        return lambda value: True
    if callable(matches):
        return matches
    return lambda value: value == matches


def hit(view, action, matches=None):
    """The rect of the drawn popup hit (action, value) whose value ``matches`` (a value or a test), else None."""
    test = _matcher(matches)
    return next((rect for rect, found, value in hits(view) if found == action and test(value)), None)


def drawn_page(view):
    """The page the last draw showed (``popover["drawn_page"]``; else the group whose Back it registered), else None:
    the top level or search. 2.2.0: in a list too short to pin its header, Back scrolls out of view with it."""
    state = popup(view)
    if "drawn_page" in state:
        return state["drawn_page"]
    return next((value for _, found, value in hits(view) if found == BACK), None)


def at_top(view):
    """The menu is open and its last draw was the top level: no page, no search, a tile of its grid drawn (any tile:
    in a small chat the composer's folded controls lead the grid, and no group tile need be in view)."""
    cells = {(cell.get("action"), cell.get("value")) for cell in (popup(view).get("layout") or {}).get("cells") or ()}
    return (is_open(view) and page(view) is None and not popup(view).get("query") and drawn_page(view) is None
            and any((found, value) in cells for _, found, value in hits(view)))


def on_page(view, group):
    """The menu is on ``group``'s page and its last draw showed it."""
    return is_open(view) and page(view) == group and drawn_page(view) == group


def tiles(view):
    """The (action, value) of every hit the last draw registered, in order: what a person can click."""
    return [(found, value) for _, found, value in hits(view)]


def group_of(matches):
    """The built-in group whose page lists the feature ``matches`` names (``chat_destinations.PARENTS``), else None."""
    if not isinstance(matches, str):
        return None
    from angelo_agent import chat_destinations
    return chat_destinations.PARENTS.get(matches)


def holder(view, action=None, matches=None, group=None):
    """The page of the collapsed tile (a section folded by ``chat_add_layout.fit``, or the More link) that holds
    ``group``, else the feature (``action``, ``matches``), when the last draw folded it; else None. 2.2.0: at a small
    window or a large Resolution Scale a feature inside a collapsed section has no tile of its own, and suites that
    only clicked or scrolled reported it missing."""
    state = popup(view)
    collapsed = state.get("collapsed") or {}
    if not collapsed:
        return None
    key = group
    if key is None and action is not None:
        test = _matcher(matches)
        key = next((entry.get("feature") for entry in state.get("entries") or ()
                    if entry.get("action") == action and test(entry.get("value"))), None)
    return next((tile for tile, members in collapsed.items() if key is not None and key in members), None)


def toward(view, action, value):
    """The wheel step that brings the top level's tile (``action``, ``value``) into view, from where the last draw laid
    it out (``layout["cells"]``): ``"scroll_up"`` when it lies above the list, ``"scroll"`` below; ``"missing"`` when
    no tile opens it."""
    geometry = popup(view).get("layout") or {}
    cell = next((cell for cell in geometry.get("cells") or () if cell.get("action") == action
                 and cell.get("value") == value), None)
    area, box = geometry.get("list_rect"), geometry.get("rect") or (view or {}).get("popup_rect")
    if cell is None or not area:
        return "missing", None
    return ("scroll_up" if cell["rect"][1] + cell["rect"][3] > area[1] + area[3] else "scroll"), box


def _recent(key, now):
    return now - _sent.get(key, -SETTLE) < SETTLE


def _send(key, now, kind, rect):
    if rect is None:
        return "missing", None
    _sent[key] = now
    return kind, rect


def step(view, action=None, matches=None, group=None, now=None):
    """A person's next step towards the popup row (``action``, ``matches``), or towards ``group``'s page with no
    ``action``. ``group`` is the page the row is on (default: the feature's built-in group, ``group_of``; None for a
    top-level row). Returns (kind, rect):

    A feature or group inside a collapsed tile (``holder``) is reached through that tile's page first.

    ``"click"`` the row's rect; ``"there"`` (no ``action``: the page is drawn); ``"open"`` the group's tile and
    ``"back"`` another page's Back button, to click; ``"scroll"`` / ``"scroll_up"`` the popup's rect, to wheel down or up
    over (up when the row is listed above what is drawn); ``"wait"`` while
    the last draw is not yet the one a sent click asked for; ``"missing"`` when the menu does not offer it, even
    scrolled to its end."""
    now = time.monotonic() if now is None else now
    if not hits(view) or not drawn(view):
        return "wait", None
    menu = is_open(view)
    group = group if group is not None else (group_of(matches) if menu else None)
    shown = drawn_page(view) if menu else None
    via = holder(view, action, matches, group) if menu else None   # A collapsed section's page on the way.
    _sent.pop(("open", shown), None)   # What was clicked is drawn: a later click may be sent again.
    for key in [key for key in _sent if key[0] == "back" and key[1] != shown]:
        _sent.pop(key)
    if menu and shown is not None and shown not in (group, via):   # Another page (or a top-level row): Back first.
        if _recent(("back", shown), now):
            return "wait", None
        return _send(("back", shown), now, "back", hit(view, BACK, shown))
    if menu and via and shown is None and (hit(view, GROUP, group) if group else hit(view, action, matches)) is None:
        if page(view) == via or _recent(("open", via), now):   # The collapsed tile's page first.
            return "wait", None
        if hit(view, GROUP, via) is None:   # Scrolled out of view: wheel towards where it is laid out.
            return toward(view, GROUP, via)
        return _send(("open", via), now, "open", hit(view, GROUP, via))
    if menu and group and shown != group:
        if page(view) == group or _recent(("open", group), now):   # Clicked: its page is not drawn yet.
            return "wait", None
        tile = hit(view, GROUP, group)
        if tile is None:   # Its tile is scrolled out of what is drawn (a short window): wheel to it first.
            return _toward(view, GROUP, group)
        return _send(("open", group), now, "open", tile)
    if action is None:
        return "there", None
    rect = hit(view, action, matches)
    if rect is not None:
        return "click", rect
    if menu and shown is None and not popup(view).get("query") and not callable(matches) and matches is not None:
        kind, box = toward(view, action, matches)   # A top-level tile scrolled out of view: towards it.
        if kind != "missing":
            return kind, box
    return _toward(view, action, matches)


def _toward(view, action, matches):
    """The wheel step towards a row the popup lists but does not draw: up when it is above what is drawn, else down
    while the list goes on; ``"missing"`` at its end."""
    state, geometry = popup(view), popup(view).get("layout") or {}
    box = geometry.get("rect") or (view or {}).get("popup_rect")
    rows, test = state.get("rows") or [], _matcher(matches)
    target = next((i for i, row in enumerate(rows) if row.get("action") == action and test(row.get("value"))), None)
    drawn = [i for i, row in enumerate(rows) if row.get("action") and hit(view, row["action"], row.get("value"))]
    if target is not None and drawn and target < min(drawn) and state.get("scroll", 0) > 0:
        return "scroll_up", box
    if state.get("scroll", 0) < geometry.get("max_scroll", 0):
        return "scroll", box
    return "missing", None


def miss(view, action, matches=None, group=None):
    """What a suite records when ``step`` says missing: what the menu offered, where, and how far it scrolled."""
    state = popup(view)
    return {"action": action, "matches": repr(matches), "group": group, "page": page(view),
            "drawn_page": drawn_page(view), "offered": [[found, repr(value)] for found, value in tiles(view)],
            "rows": [repr(row.get("value")) for row in state.get("rows") or ()], "scroll": state.get("scroll"),
            "max_scroll": (state.get("layout") or {}).get("max_scroll")}


def reach(view_fn, act, action=None, matches=None, group=None, tries=40):
    """``step`` until the row is clicked (or the page is drawn), for a suite whose input and redraw are synchronous:
    ``act(kind, rect)`` sends the click ("click", "open", "back") or one wheel step ("scroll" down, "scroll_up") and
    redraws, and does
    nothing but redraw on "wait". Returns the kinds taken; raises with what the menu offered when it is missing."""
    taken = []
    for _ in range(tries):
        kind, rect = step(view_fn(), action, matches, group)
        taken.append(kind)
        if kind == "missing":
            raise AssertionError("the + menu offers no %s %r: %r" % (action or "page", matches if action else group,
                                                                    miss(view_fn(), action, matches, group)))
        if kind == "there":
            return taken
        act(kind, rect)
        if kind == "click":
            return taken
    raise AssertionError("the + menu never reached %s %r in %d steps: %r" % (action or "page", matches or group, tries,
                                                                           taken))


def words_whole(lines, title):
    """Do ``lines`` show ``title`` broken only where a line may break (a space, a ZERO WIDTH SPACE, after a hyphen,
    beside a Chinese or Japanese character), never inside a word? A line may end in a word shortened with "…" (only
    a word wider than its tile is: ``text_layout.word_lines``), which must start that word. Right-to-left titles are
    stored visual: their lines' words must be the title's words, or a shortened one. 2.2.0: "Anhäng|en" at
    Resolution Scale 4."""
    from angelo_agent import rtl_text, text_layout
    ellipsis, gaps = text_layout.ELLIPSIS, (" ", text_layout.BREAK)
    if rtl_text.has_rtl(title):   # Compared in reading order: shaping changes a shortened word's last letter.
        def logical(text):
            return rtl_text.to_logical(text) if rtl_text.is_visual(text) else text
        words = [word.replace(ellipsis, "") for word in logical(title).split()]
        for line in lines:
            for token in logical(line).split():
                stem = token.replace(ellipsis, "")
                if stem not in words and not (ellipsis in token and any(word.startswith(stem) for word in words)):
                    return False
        return True
    whole, at = title.strip(" " + text_layout.BREAK), 0
    for n, line in enumerate(lines):
        while at < len(whole) and whole[at] in gaps:
            at += 1
        shortened = line.endswith(ellipsis) and not whole[at:].startswith(line)
        stem = line[:-1] if shortened else line
        if not whole.startswith(stem, at):
            return False
        at += len(stem)
        if shortened:   # The rest of the shortened word is not shown: on to the next break.
            if at >= len(whole) or whole[at] in gaps:
                return False   # "…" after a whole word is no shortening.
            while at < len(whole) and whole[at] not in gaps and not text_layout.breaks_anywhere(whole[at]):
                at += 1
            continue
        if at < len(whole) and n < len(lines) - 1:
            before, after = whole[at - 1], whole[at]
            if not (after in gaps or before == "-" or text_layout.breaks_anywhere(before)
                    or text_layout.breaks_anywhere(after)):
                return False
    return at >= len(whole.rstrip(" " + text_layout.BREAK))


def inside(rect, box, slack=0.5):
    """``rect`` (x, y, w, h) is non-empty and lies wholly inside ``box``, to ``slack`` px."""
    x, y, w, h = rect
    bx, by, bw, bh = box
    return (w > 0 and h > 0 and x >= bx - slack and y >= by - slack and x + w <= bx + bw + slack
            and y + h <= by + bh + slack)


def fold(view, region_size):
    """Every feature the top level shows (``chat_destinations.shown()``) in view at once, as the last draw left the menu: a hit with its
    entry's action and the feature's id lying wholly inside the popup, the popup wholly inside its region
    (``region_size``: width, height) and its layout's ``max_scroll`` 0 (nothing below a fold), on the top level. A
    feature whose section the window had no room for (``chat_add_layout.fit``) is reached ``through`` its section's
    tile (or the More link), which must be in view the same way. A record for the suite's JSON; ``ok`` is the verdict.
    A feature the menu does not list (unregistered, or offered under another action) is ``missing``."""
    from angelo_agent import chat_destinations
    state, box = popup(view), (view or {}).get("popup_rect")
    geometry = state.get("layout") or {}
    offered = {entry["value"]: entry["action"] for entry in chat_destinations.entries()}
    features, missing, outside = {}, [], []
    holders = {member: page for page, members in (state.get("collapsed") or {}).items() for member in members}
    for feature_id in chat_destinations.shown():
        action, through = offered.get(feature_id), holders.get(feature_id)
        rect = hit(view, action, feature_id) if action and not through else None
        if through:
            rect = hit(view, "popup_add_group", through)
        within = bool(rect and box and inside(rect, box))
        features[feature_id] = {"action": action, "rect": [round(v, 1) for v in rect] if rect else None,
                                "inside": within, "through": through}
        if rect is None:
            missing.append(feature_id)
        elif not within:
            outside.append(feature_id)
    width, height = region_size
    fits = bool(box) and inside(box, (0, 0, width, height))
    try:
        from angelo_agent import chat_add_layout
        two_columns = chat_add_layout.columns(width) == 2
    except (ImportError, AttributeError):
        two_columns = None
    record = {"region": [int(width), int(height)], "popup_rect": [round(v, 1) for v in box] if box else None,
              "popup_inside_region": fits, "two_columns": two_columns, "page": page(view),
              "drawn_page": drawn_page(view), "query": state.get("query") or "", "scroll": state.get("scroll", 0),
              "max_scroll": geometry.get("max_scroll"), "collapsed": geometry.get("collapsed") or [],
              "features": features, "missing": missing, "outside": outside}
    # Two columns wherever the full grid shows; a window that collapsed sections may lay them in one (2.2.0).
    record["ok"] = (at_top(view) and fits and geometry.get("max_scroll") == 0 and not missing and not outside
                    and (two_columns is not False or bool(record["collapsed"])))
    return record


def recorded_draw(redraw):
    """Run ``redraw()`` and return every text the + menu drew: (text, rect, clip), rect in the canvas's units (x, the
    baseline's descent below to the cap height above) and clip the scissor rect in force while the test was on, else
    None. Records only while ``chat_add_menu.draw`` runs, so the chat behind the menu is not counted."""
    import gpu
    from angelo_agent import chat_add_menu, chat_view
    records, live = [], {"on": False, "clip": None, "drawing": False}
    text, scissor_set, test_set, draw = chat_view.text, gpu.state.scissor_set, gpu.state.scissor_test_set, \
        chat_add_menu.draw

    def recording_text(value, x, y, size=14, *args, **kwargs):
        if live["drawing"] and str(value).strip():
            width = chat_view.measure(str(value), size)
            records.append((str(value), (x, y - 0.25 * size, width, 1.05 * size), live["clip"] if live["on"] else None))
        return text(value, x, y, size, *args, **kwargs)

    def recording_scissor(x, y, w, h):
        scale = chat_view._scale or 1.0
        live["clip"] = (x / scale, y / scale, w / scale, h / scale)
        return scissor_set(x, y, w, h)

    def recording_test(on):
        live["on"] = bool(on)
        return test_set(on)

    def recording_draw(*args, **kwargs):
        live["drawing"] = True
        try:
            return draw(*args, **kwargs)
        finally:
            live["drawing"] = False
    chat_view.text, chat_add_menu.draw = recording_text, recording_draw
    gpu.state.scissor_set, gpu.state.scissor_test_set = recording_scissor, recording_test
    try:
        redraw()
    finally:
        chat_view.text, chat_add_menu.draw = text, draw
        gpu.state.scissor_set, gpu.state.scissor_test_set = scissor_set, test_set
    return records


def _overlap(a, b):
    x, y = max(a[0], b[0]), max(a[1], b[1])
    right, top = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return (x, y, right - x, top - y) if right > x and top > y else None


def crossings(view, records, slack=1.0):
    """Texts whose visible part (their rect, clipped while a clip was on) is not inside one band of the menu: the bar,
    a page's header (Back and its pinned toggles), the list, the strip or the footer's links. A row drawn over the
    header or the hint crosses a band; one clipped to its list does not. Returns [(text, visible rect)]."""
    geometry = popup(view).get("layout") or {}
    x, y, w, h = geometry["rect"]
    lx, ly, lw, lh = geometry.get("page_rect") or geometry["list_rect"]   # A page's room (2.2.0: the grid keeps a
    area = geometry.get("area") or geometry["list_rect"]                  # cue band under its rows; a page its own).
    sx, sy, sw, sh = geometry["strip"]
    search = geometry["search"]
    bands = [(search[1], search[1] + search[3]),            # the bar
             (area[1] + area[3], ly + lh),                  # a page's header (empty on the top level)
             (area[1], area[1] + area[3]),                  # the list
             (sy, sy + sh),                                 # the strip
             (y, sy)]                                       # the footer's links
    found = []
    for value, rect, clip in records:
        visible = _overlap(rect, clip) if clip else rect
        if visible is None or _overlap(visible, (x, y, w, h)) is None:
            continue
        bottom, top = visible[1], visible[1] + visible[3]
        if not any(low - slack <= bottom and top <= high + slack for low, high in bands if high > low):
            found.append((value, [round(v, 1) for v in visible]))
    return found


def overflowing(view, records, slack=1.0):
    """Texts whose drawn extent (before any clip) runs past the popup's sides: a clip would hide the cut silently."""
    x, _, w, _ = popup(view).get("layout", {}).get("rect") or (view or {}).get("popup_rect") or (0, 0, 0, 0)
    return [(value, [round(v, 1) for v in rect]) for value, rect, _ in records
            if rect[0] < x - slack or rect[0] + rect[2] > x + w + slack]
