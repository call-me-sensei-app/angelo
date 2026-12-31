# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A 3D view that hides Blender's info text says when its render engine is still preparing its preview
(doc/angelo/render_engines.rst, "While the engine prepares the preview").

Until EEVEE has compiled its engine shaders, a Material Preview (or EEVEE Rendered) view is cleared and only the
overlays draw: objects vanish and only selection outlines are left, for seconds on a first switch (longer on a slow
driver). Blender explains it with "Compiling EEVEE engine shaders" in the view's info text, but Director hides that
text (``director_layout.configure``: ``overlay.show_text`` off) and so does any view with overlays or text info turned
off. The UI/UX audit (DC-3, 2026-11-27) saw the decals hand tool's first Material Preview this way: the crate it was
about to place on had gone.

* **When**: the view does not show Blender's info text, and its last draw showed a stand-in while the engine
  prepares what it needs (``Region.angelo_engine_preparing``, set by the draw manager from the engine: EEVEE's
  engine shaders, which clear the view, and its material shaders, which draw as default materials meanwhile; the
  same cases its info text reports as "Compiling …"; and Cycles until its viewport's first result, while its info
  text says "Loading render kernels" or "Updating …"). Background shader work that
  leaves the picture as it is does not count (on Metal the optimized variants of a material with texture samplers and
  Angelo's warm-up of them; on Vulkan the pipelines compiled in the last frame): the 2026-11-27 Windows T4 run (PN-1)
  caught the first version, which read
  all of it as ``bpy.app.is_job_running('SHADER_COMPILATION')``, still saying "Preparing the preview…" over the
  finished material. It shows on the first frame
  that sees the view preparing: where compiling happens inside the draw (Vulkan compiles a pipeline in the frame that
  first needs it, as on the Linux test VM; OpenGL without parallel compilation compiles its shaders there), that frame
  is the one left on screen while the window waits, so a delay before showing
  would leave exactly the blank view this exists for. Once shown it stays ``MIN_SHOWN`` seconds, so a quick
  material compile reads as a note, not a flicker; one module timer (``_redraw_due``) redraws each view whose
  note has stayed that long, through ``live_windows`` and holding no window, and waits again for the next. EEVEE
  asks for a redraw on every frame while it prepares, so otherwise the note goes on the first frame after it is
  ready.
* **Where**: centred under the Library's search pill (``library_overlay_draw``), where a person looks first; between the
  toolbar and sidebar drawn over the view, and below any header there. It never covers what the Library drew in this
  frame (its open search or browse panel, a download's progress bar under the pill; the shapes ``Painter`` recorded,
  clipped to the grid, the drag ghost left out; the 2026-11-27 break-its' S2): the first clear spot below, right of or
  left of what it would cover, then the same along the bottom of the view; where none is clear (a narrow or short view
  with a panel open) it is not drawn, since the open panel already shows the view is busy. The Library's handler is
  registered first, so it draws before the note in each frame (pinned by ``test_native_own_addon_register``).
* **What**: a card-kit ``PANEL`` pill with a 1 px ``LINE`` border and "Preparing the preview…" in ``TEXT``.
* Drawing only: no operator, no input, no state a file keeps. Its state is per region (a quad view's four views each
  have their own) and a file load clears it, so a view at a freed one's address starts afresh. ``shown`` records each
  view's last decision for the GUI suite (``test_blender_preview_preparing``).
"""

import time

import bpy

from . import card_kit as kit, library_overlay_draw as lod, live_windows, ui_kit
from .ui_text import iface_, n_

MESSAGE = n_("Preparing the preview…")
MIN_SHOWN = 0.6      # Seconds a shown note stays, so a quick compile never flickers it.
PRUNE = 1.0          # Seconds between the timer's checks for freed views while a note shows.
SHOW_DELAY = 0.25    # Seconds an engine that prepares outside the draw (Cycles) waits before the note shows.
EEVEE_ENGINES = {"BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"}
SIZE, PAD, HEIGHT, GAP = 12.5, 14.0, 28.0, 10.0
shown = {}           # Region session number -> True while the note is drawn there (read by the GUI suite).
_since = {}          # Region session number -> time.monotonic() when the note was first drawn there.
_tagged = set()      # Region pointers the timer already asked to redraw for this note (once each: a hidden view).
_seen = {}           # Region number -> time.monotonic() of its first preparing frame while the note waits to show.
_handlers = []
_view = {"view": None}


def hides_info_text(space):
    """Blender's own "Compiling …" line is not drawn: overlays off, or text info off (Director turns it off)."""
    overlay = space.overlay
    return not (overlay.show_overlays and overlay.show_text)


def wanted(space, preparing, shown_for):
    """Whether the note draws: a view without its info text whose last draw showed a stand-in while the engine
    prepares (``preparing``), or a note shown ``shown_for`` seconds ago (None: not shown) that has not yet stayed
    ``MIN_SHOWN``."""
    if not hides_info_text(space):
        return False
    return preparing or (shown_for is not None and shown_for < MIN_SHOWN)


def shows_at_once(space, engine):
    """Whether the note shows on the view's first preparing frame. EEVEE (Material Preview, or Rendered with EEVEE)
    can compile inside the draw (Vulkan's pipelines, OpenGL without parallel compilation), and then that first frame is
    the one left on screen while the window waits: any delay would leave the blank view without a word. An engine
    drawn through ``draw::external`` (Cycles) prepares outside the draw, so its note waits ``SHOW_DELAY``: a first
    result that comes in a frame or two never flashes it (the 2026-11-27 break-it of the Cycles note, N2)."""
    return space.shading.type != 'RENDERED' or engine in EEVEE_ENGINES


def overlaps(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def place(region_w, region_h, top, left, right, width, scale, avoid=()):
    """``(x, y, w, h)`` of the pill in region pixels: centred in the free span, under the Library's search pill. Where
    that covers a rectangle of ``avoid`` (what the Library drew this frame), the first spot inside the view and clear of
    all of them: below one of them, else right of or left of one at that height, else the same at the bottom of the
    view. None when no spot is clear (a narrow or short view with a Library panel open): the note never covers the
    Library, whose open panel already says the view is busy."""
    height, gap = HEIGHT * scale, GAP * scale

    def centred(low, high, y):
        return low + max(0.0, (high - low - width) / 2), y, width, height

    first = centred(left, right, top - (lod.MARGIN + lod.PILL_H) * scale - gap - height)
    first = (first[0], max(0.0, first[1]), width, height)
    avoid = list(dict.fromkeys(tuple(rect) for rect in avoid))
    if not any(overlaps(first, rect) for rect in avoid):
        return first
    bottom = lod.MARGIN * scale
    spots = [centred(left, right, y - gap - height) for _x, y, _w, _h in avoid]
    for level in (first[1], bottom):
        spots += [centred(left, right, level)]
        spots += [centred(x + w + gap, right, level) for x, _y, w, _h in avoid]
        spots += [centred(left, x - gap, level) for x, _y, _w, _h in avoid]
    for spot in spots:
        inside = spot[1] >= 0.0 and spot[1] + height <= top and spot[0] >= left and spot[0] + width <= right
        if inside and not any(overlaps(spot, rect) for rect in avoid):
            return spot
    return None


def library_drawn(area, region):
    """The rectangles the Library drew over this view in this frame (it draws before the note), or none."""
    from . import library_overlay
    state = library_overlay._views.get(area.session_uid)
    if not state or not state.get("rects") or (state.get("region_x"), state.get("region_y")) != (region.x, region.y):
        return ()
    return getattr(state.get("paint"), "drawn", ())


def due(since, now, limit=MIN_SHOWN):
    """``(pointers, wait)``: the views whose time in ``since`` has reached ``limit`` by ``now`` (a note that stayed
    ``MIN_SHOWN``, or a waiting one whose ``SHOW_DELAY`` is up), and the seconds until the next one does (None: no
    other)."""
    pointers = {pointer for pointer, first in since.items() if now - first >= limit}
    waits = [limit - (now - first) for pointer, first in since.items() if pointer not in pointers]
    return pointers, (max(0.01, min(waits)) if waits else None)


def _redraw_due():
    """Timer: redraw each view whose note has stayed its minimum, so its next draw can take the note away when nothing
    else redraws the view, and forget every view that no longer exists (a maximized or closed area, a quad view
    toggled: a new view at a freed one's address must not inherit its time); then come back for the next note that
    falls due, or in ``PRUNE`` seconds while any note shows, so a view freed later is forgotten too. Drawing only, so
    it lands nothing."""
    if not _since and not _seen:
        return None
    now = time.monotonic()
    pointers, wait = due(_since, now)
    waiting, wait_seen = due(_seen, now, SHOW_DELAY)
    pointers |= waiting
    wait = min([w for w in (wait, wait_seen) if w is not None], default=None)
    live = set()
    for _window, area in live_windows.window_areas(bpy.context.window_manager):
        for region in area.regions:
            live.add(region.session_uid)
            if region.session_uid in pointers and region.session_uid not in _tagged:
                _tagged.add(region.session_uid)
                region.tag_redraw()
    for gone in (set(_since) | set(_seen)) - live:
        _forget(gone)
    if not _since and not _seen:
        return None
    return PRUNE if wait is None else min(wait, PRUNE)


def _forget(pointer):
    _seen.pop(pointer, None)
    _since.pop(pointer, None)
    shown.pop(pointer, None)
    _tagged.discard(pointer)


def _arm(delay=MIN_SHOWN, sooner=False):
    """The timer, if it is not waiting already; ``sooner``: start it again at ``delay`` (it may be waiting ``PRUNE``)."""
    if sooner and bpy.app.timers.is_registered(_redraw_due):
        bpy.app.timers.unregister(_redraw_due)
    if not bpy.app.timers.is_registered(_redraw_due):
        bpy.app.timers.register(_redraw_due, first_interval=delay)


def _draw():
    context = bpy.context
    area, region, space = context.area, context.region, context.space_data
    if area is None or region is None or region.type != 'WINDOW' or space is None or space.type != 'VIEW_3D':
        return
    pointer = region.session_uid
    now = time.monotonic()
    first = _since.get(pointer)
    shown_for = None if first is None else now - first
    preparing = region.angelo_engine_preparing
    if first is None and preparing and hides_info_text(space) and not shows_at_once(space, context.scene.render.engine):
        seen = _seen.get(pointer)
        if seen is None:
            _seen[pointer] = now
            _arm(SHOW_DELAY, sooner=True)   # Shows it then, if nothing else redraws the view.
            return
        if now - seen < SHOW_DELAY:
            return
    _seen.pop(pointer, None)
    if not wanted(space, preparing, shown_for):
        _forget(pointer)
        return
    if first is None:
        _since[pointer] = now
        _tagged.discard(pointer)   # Its wait's redraw, if any, was another one: the minimum's is still owed.
    if first is None or not preparing:
        _arm()   # Takes the note away once its minimum is up, if nothing else redraws the view.
    if _view["view"] is None:
        from .card_view import View
        _view["view"] = View()
    from . import ui_tokens
    from .library_overlay_draw import free_span
    view, scale = _view["view"], context.preferences.system.ui_scale
    top, left, right = free_span(area, region)   # The note is drawn unmirrored: the span as on screen.
    text = iface_(MESSAGE)
    width = view.measure(text, SIZE * scale, view._font) + 2 * PAD * scale
    spot = place(region.width, region.height, top, left, right, width, scale, library_drawn(area, region))
    if spot is None:          # A Library panel covers every spot: it shows the view is busy; the note waits.
        shown.pop(pointer, None)
        return
    x, y, w, h = spot
    with ui_tokens.themed():
        view.shape(x, y, w, h, kit.PANEL, h / 2)
        ui_kit.outline((x, y, w, h), h / 2, max(1.0, scale), kit.LINE)
        view.text(text, x + PAD * scale, y + (h - SIZE * scale) / 2 + 2 * scale, SIZE * scale, kit.TEXT)
    shown[pointer] = True


def _load_pre(*_args):
    """A file load frees every view: their notes go with them."""
    shown.clear()
    _since.clear()
    _tagged.clear()
    _seen.clear()


def register():
    if not bpy.app.background:
        space = bpy.types.SpaceView3D
        _handlers.append((space, space.draw_handler_add(_draw, (), 'WINDOW', 'POST_PIXEL')))
        bpy.app.handlers.load_pre.append(bpy.app.handlers.persistent(_load_pre))


def unregister():
    for space, handler in _handlers:
        space.draw_handler_remove(handler, 'WINDOW')
    _handlers.clear()
    if not bpy.app.background:
        if _load_pre in bpy.app.handlers.load_pre:
            bpy.app.handlers.load_pre.remove(_load_pre)
        if bpy.app.timers.is_registered(_redraw_due):
            bpy.app.timers.unregister(_redraw_due)
    shown.clear()
    _since.clear()
    _tagged.clear()
    _seen.clear()
