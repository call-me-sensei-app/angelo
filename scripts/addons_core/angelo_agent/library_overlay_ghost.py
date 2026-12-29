# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The drag ghost of an Angelo Library item over a 3D view, with its licence drawn whole (disclosure_gate).

It draws wherever the pointer is over a view, also where the library panel itself has no room (a narrow split view),
and keeps its licence rows inside the view's visible span: clear of the toolbar, a sidebar drawn over the view and
the headers. A drop adds the item only after a pass of that view drew its licence so for this drag (``disclosed``:
item, view, drag); a pass that cannot clears it (review e2ccbef71c4 MUST 7 and 8).
"""

from . import canvas_rtl, disclosure_gate, hidden_text, library_overlay_draw as look
from .ui_text import iface_, n_

# What stands over the library panel and must move first (orchestrator ruling on Codex 34086d5bd1e): the Fab footer's
# actions and the Library's direct add are withheld while it overlaps the panel, and the panel says which.
CARD_OVER = n_("Move or close the card over this panel to add this asset.")
SHELF_OVER = n_("Collapse the Asset Shelf to add this asset.")


def forget(drag, area, region):
    """A pass of the region that left the proof (also one that draws nothing) ends it; another region of the same
    view (a Quad View quadrant) never does (review a2ced042bb9 MUST 4)."""
    if drag and (drag.get("disclosed") or (None, None, None))[1:3] == (area.session_uid, region.session_uid):
        drag["disclosed"] = None


OPAQUE = ('HUD', 'UI', 'ASSET_SHELF', 'ASSET_SHELF_HEADER')   # Its tab strip's buttons paint too (r9 #3).
STRIPS = ('HEADER', 'TOOL_HEADER', 'FOOTER')   # Headers docked at the view's bottom: their buttons paint (r10 #1).


def _low(kind, rect, region):
    """Whether the region over the view is one the library stays above: the shelf, or a header in its lower half."""
    return kind in ('ASSET_SHELF', 'ASSET_SHELF_HEADER') or (kind in STRIPS and rect[1] + rect[3] <= region.height / 2)


def shelf_top(area, region):
    """The top of what is docked over the view's bottom (0 without it): an expanded Asset Shelf and its tab strip, a
    header or tool header moved to the bottom. The library panel and its notes stay above it."""
    from . import view_overlap
    return max((y + h for kind, (x, y, w, h) in view_overlap.over(area, region) if _low(kind, (x, y, w, h), region)),
               default=0.0)


def covers(area, region, mirror):
    """What hides drawing in this view, in the layout's (maybe mirrored) pixels: regions Blender draws over it (the
    Adjust Last Operation HUD, a sidebar, the shelf, a header docked at the bottom). Angelo's card is not one: the
    panel withholds while a card meets it at all (``blocker``), and a drag's ghost keeps clear of it (``draw``)."""
    from . import view_overlap
    # Only regions that hide what lies under them: the HUD, a sidebar and an expanded Asset Shelf draw an opaque
    # background there (review cdf40b7dbfb MUST 1). A top header and the toolbar's empty column show the view through,
    # and the layout keeps clear of them already (``free_span``).
    found = [rect for kind, rect in view_overlap.over(area, region) if kind in OPAQUE or _low(kind, rect, region)]
    return [_mirrored(rect, mirror) for rect in found]


def _mirrored(rect, mirror):
    x, y, w, h = rect
    return (mirror - x - w if mirror is not None else x, y, w, h)


def card_rect(area, region):
    """Angelo's card drawn in this view's region (only the first main region of its view: Quad View), else None."""
    from . import card_host
    state = card_host._active
    first = next((r for r in area.regions if r.type == 'WINDOW'), None)
    if (state is not None and state.plan is not None and state.area == area.session_uid and first is not None
            and first.session_uid == region.session_uid):
        return tuple(state.plan.card)   # On screen as placed: a card mirrors about itself (r9 #1).
    return None


TILES = ('tile', 'fab_lookup')   # Results: a row drawn over them leaves them as they were (select, open, drag).


def banner(window, area, region, state, scale):
    """What to move, also drawn in the panel where nothing stands over it (Codex r11 #4, r12 #1, r13 #1 and #2): the
    footer line can sit under the very card or shelf it names. The highest row, scanning the whole panel below its
    pill, across its width or beside the card, that the card or shelf leaves clear and that covers none of the panel's
    controls (Back, chips, versions, the footer); results under it keep their hits."""
    rects, paint, line = state.get("rects") or {}, state.get("paint"), state.get("blocked")
    if not (line and paint and rects.get("panel")):
        return
    s, (x, y, w, h) = scale, rects["panel"]
    top = (rects.get("pill") or (0, y + h - 8 * s, 0, 0))[1] - 4 * s
    _line, over = _blocking(window, area, region, rects["panel"], state.get("mirror"))
    avoid = [hit[0] for hit in state.get("hits", ()) if hit[1] not in TILES] + list(state.get("covers", ()))
    if over is not None:   # In the layout's pixels.
        avoid.append(_mirrored((over[0] - region.x, over[1] - region.y, over[2], over[3]), state.get("mirror")))
        bx, bw = avoid[-1][0], avoid[-1][2]
        spans = [(x + 8 * s, w - 16 * s), (x + 8 * s, bx - x - 12 * s), (bx + bw + 4 * s, x + w - bx - bw - 12 * s)]
    else:
        spans = [(x + 8 * s, w - 16 * s)]
    for left, width in (span for span in spans if span[1] >= 80 * s):
        rows = disclosure_gate.rows(line, lambda part: paint.measure(part, 11), width - 16 * s)
        if not rows:
            continue
        tall, t = (10 + 15 * len(rows)) * s, top
        while t - tall >= y:
            rect = (left, t - tall, width, tall)
            if disclosure_gate.clear_of(rect, avoid):
                paint.shape(rect, look.kit.SCRIM, 8 * s)
                for index, row in enumerate(rows):
                    paint.text(row, left + 8 * s, t - (17 + 15 * index) * s, 11, look.kit.TIP_TEXT, width - 16 * s)
                return
            t -= 6 * s
    rows = disclosure_gate.rows(line, lambda part: paint.measure(part, 11), w - 32 * s) or [line]
    rect = (x + 8 * s, y + h - (14 + 15 * len(rows)) * s, w - 16 * s, (10 + 15 * len(rows)) * s)   # No clear row: over
    paint.shape(rect, look.kit.SCRIM, 8 * s)   # the search pill, the panel's top, still readable (Codex r14 #1).
    for index, row in enumerate(rows):
        paint.text(row, rect[0] + 8 * s, rect[1] + rect[3] - (17 + 15 * index) * s, 11, look.kit.TIP_TEXT, w - 32 * s)


def draw(drag, window, area, region, state, scale):
    banner(window, area, region, state, scale)   # Each pass with a panel ends here (library_overlay._draw).
    if not drag or drag.get("window") != window.session_uid:
        return
    forget(drag, area, region)   # This region's proof is only ever this pass's.
    if not (region.x <= drag["x"] < region.x + region.width and region.y <= drag["y"] < region.y + region.height):
        return
    import gpu
    from . import library_host
    gpu.state.blend_set('ALPHA')
    mirror = state.get("mirror")
    top, left, right = look.free_span(area, region, mirror)
    item = drag["item"]
    paint = state.get("paint") if state.get("rects") else None
    paint = paint or look.Painter(scale)
    card = card_rect(area, region)   # The ghost keeps clear of a card in this view, licence and all.
    hidden = list(state.get("covers", ())) + ([_mirrored(card, mirror)] if card is not None else [])
    licence = item.get("license") if hidden_text.visible(item.get("license")) else None   # Readable, or none (r14 #2).
    shown = look.draw_ghost(paint, canvas_rtl.layout_x(drag["x"] - region.x, mirror), drag["y"] - region.y,
                            library_host.library().texture(item), item["title"], licence,
                            (left, 0.0, right, top), hidden)   # HUD, sidebar, card: placed clear or refused.
    if shown is not None:
        drag["disclosed"] = (item["id"], area.session_uid, region.session_uid, drag.get("started"))


_card = {}   # window session number -> (host token, region session number, rectangle)


def card_placed(window_uid, token, region, card):
    """Angelo's ``card`` (in its ``region``'s pixels) took a new place in a window: its first frame, a card shown again,
    another card at the same bounds (``token``: the live card host's token). Every Library panel in that window
    that it meets draws its proofs again before an add (its footer proof, its Fab Add hit); a panel it
    does not meet keeps them (r10 #3), and a drag in that window draws its ghost again (orchestrator ruling on Codex
    34086d5bd1e MUST 2 and 5)."""
    x, y, w, h = card
    screen = (region.x + x, region.y + y, w, h)   # The card in window pixels, in its region now (r11 #1).
    key = (token, region.session_uid, screen)
    if _card.get(window_uid) == key:
        return
    _card[window_uid] = key
    from . import library_overlay
    for view in library_overlay._views.values():
        if view.get("window") == window_uid and not disclosure_gate.clear_of(screen, [_panel(view)]):
            view["disclosed"] = None
            view["hits"] = [hit for hit in view.get("hits", ()) if hit[1] != "fab_add_scene"]
    drag = library_overlay._drag
    if drag and drag.get("window") == window_uid:
        drag["disclosed"] = None
    try:   # Each panel says whether the card stands over it: after this draw (a tag inside it is lost, r11 #3).
        import bpy
        from . import edit_tool_hold   # Through the one choke point for Angelo's main-thread timers.
        bpy.app.timers.register(edit_tool_hold.guarded(lambda: library_overlay.redraw_all()), first_interval=0.0)
    except (ImportError, AttributeError, RuntimeError):
        pass


def _panel(view):
    """A view's library panel in window pixels; a view with no panel drawn yet counts as the whole window."""
    panel = (view.get("rects") or {}).get("panel")
    if panel is None:
        return (-1e9, -1e9, 2e9, 2e9)
    x, y, w, h = _mirrored(panel, view.get("mirror"))
    return (view.get("region_x", 0) + x, view.get("region_y", 0) + y, w, h)


def held(window, area, region, state):
    """At a press: the line saying what stands over this view's panel now, else None. Set on the view too, so the
    next pass draws it. An add never trusts a proof drawn before a card arrived (Codex r11 #1 and #3)."""
    line = blocker(window, area, region, (state.get("rects") or {}).get("panel"), state.get("mirror"))
    if line:
        state["blocked"], state["disclosed"] = line, None
    return line


def blocker(window, area, region, panel, mirror):
    """The line saying what stands over the library ``panel`` (layout pixels) and must move before an add, or None."""
    return _blocking(window, area, region, panel, mirror)[0]


def _blocking(window, area, region, panel, mirror):
    """``(line, its rect in window pixels)`` for an Angelo card in the same window, or the Asset Shelf's body or tab
    strip, whose rect meets the panel's: compared in window pixels, each surface mirrored once (its own way)."""
    if panel is None:
        return None, None
    from . import card_host, live_windows, view_overlap
    x, y, w, h = panel
    screen = (region.x + (mirror - x - w if mirror is not None else x), region.y + y, w, h)   # The panel, in the window.
    for kind, (cx, cy, cw, ch) in view_overlap.over(area, region):
        over = (region.x + cx, region.y + cy, cw, ch)
        if kind in ('ASSET_SHELF', 'ASSET_SHELF_HEADER') and not disclosure_gate.clear_of(over, [screen]):
            return iface_(SHELF_OVER), over
    state = card_host._active
    if state is None or state.plan is None or state.window != window.session_uid:
        return None, None
    host = next((a for a in live_windows.areas(window) if a.session_uid == state.area), None)
    first = next((r for r in host.regions if r.type == 'WINDOW'), None) if host is not None else None
    if first is None:
        return None, None
    cx, cy, cw, ch = state.plan.card   # A card mirrors about itself: its rect is where it is drawn in its region.
    over = (first.x + cx, first.y + cy, cw, ch)
    return (None, None) if disclosure_gate.clear_of(over, [screen]) else (iface_(CARD_OVER), over)
