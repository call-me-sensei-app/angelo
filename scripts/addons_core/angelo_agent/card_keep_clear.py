# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a card that acts on objects stands, so it hides neither them nor Angelo's overlays (doc/angelo/ui_kit.rst,
"Cards that act on objects"; 2.2.0 UI/UX audit CK-1).

A card about objects in the 3D view (the Pixel Art card on the model it converted, Flesh on the posed body) must
leave them in view: the person judges the result on the model, not on the card. ``view_screen`` reads, while the
card draws, what it keeps clear of (the asset shelf's pills, the navigation gizmo, Angelo in the corner, the
library's bar or panel) and the objects' screen rect. The pure rules take those rects:

- ``place_corner``: a non-modal card in the corner that covers none of the overlays and least of the objects,
  bottom-right first, inside the toolbar, the sidebar and the headers drawn over the view (``edges``); a bottom
  corner stands above the asset shelf (``UiState.bottom_inset``) and above a pill under it. It keeps its corner
  through small orbits (``previous``) so it never hops.
- ``place_beside``: a modal card, centred in the room above the shelf, moved to one side when that hides less of
  the objects (a modal card's scrim covers the overlays anyway).
- ``covered``: the share of the objects' rect a card hides; a card with a compact layout uses it when its full
  layout would hide more than ``COVER_LIMIT`` in every corner.

``target`` is one screen rect or several: the main objects' first (a posed body), then others the card should also
leave in view (what presses on it, the rest of the selection); a card covers least of them all, and ``covered``
measures the first. Region pixels, y up.

A card stands where its layout puts it in every language: a right-to-left language mirrors it about its own
rectangle (``card_room.axis``), never across the view, so the overlays, the objects and the side strips are compared
where they are on screen, in every language (``rtl`` is accepted and changes nothing). The corners start inside the
free span between the toolbar and the sidebar (``UiState.room``, ``card_room``), and what ``card_room`` lifts a card
over (``UiState.covers``: Adjust Last Operation, the shelf's pills) is kept clear like the other overlays, so the
corner chosen is one ``Builder.place`` leaves where it is.
"""

from . import card_room

COVER_LIMIT = 0.15   # Share of the objects' screen rect a placed card may hide before a compact layout is tried.


def overlap(a, b):
    """The area two ``(x, y, w, h)`` rects share."""
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def targets_of(target):
    """``target`` as a list of rects: one rect, several, or none."""
    if not target:
        return []
    return [rect for rect in target if rect] if isinstance(target[0], (tuple, list)) else [target]


def covered(card, target):
    """The share (0..1) of ``target`` (of its first rect when it has several) that ``card`` hides; 0 without one."""
    target = (targets_of(target) or [None])[0]
    if not target or target[2] <= 0 or target[3] <= 0:
        return 0.0
    return overlap(card, target) / (target[2] * target[3])


def canvas(rect, region_w, rtl):
    """``rect`` where the card's own space sees it: as it is, in every language (a card mirrors about itself)."""
    return tuple(rect)


def _edges(edges, rtl):
    """``(left, right, top)`` side strips and headers as they are on screen, in every language."""
    left, right, top = edges or (0, 0, 0)
    return (left, right, top)


def _room_edges(builder, region_w, edges):
    """``edges`` widened to the free span ``card_room`` measured (``UiState.room``), whichever covers more."""
    left, right, top = edges or (0, 0, 0)
    room_left, room_right = card_room.insets(builder.ui, region_w, builder.s)
    return (max(left, room_left), max(right, room_right), top)


def _overlays(builder, keep_clear):
    """What a card keeps clear of: the rects given, and the covers ``card_room`` lifts cards over."""
    return list(keep_clear) + [tuple(rect) for rect in (getattr(builder.ui, "covers", ()) or ())]


def corner_options(builder, region_w, region_h, keep_clear=(), edges=(0, 0, 0)):
    """The card's four corners as ``(x, top)``: bottom-right, bottom-left, top-right, top-left, inside ``edges``
    (``(left, right, top)`` pixels the toolbar, the sidebar and the headers cover). A bottom corner stands above the
    asset shelf and above any rect in the view's lower half under it."""
    s, width, height, margin = builder.s, builder.width, builder.height(), 20 * builder.s
    shelf = getattr(builder.ui, "bottom_inset", 0.0)
    left, right, top_edge = edges
    xs = (max(left + margin, region_w - right - width - margin), left + margin)
    options = []
    for x in xs:
        bottom = shelf + margin
        for px, py, pw, ph in keep_clear:
            if px < x + width and px + pw > x and py < region_h / 2:
                bottom = max(bottom, py + ph + 8 * s)
        options.append((x, bottom + height))
    options += [(x, region_h - top_edge - margin) for x in xs]
    # A card that cannot fit keeps its heading in view.
    return [(x, min(top, region_h - 10 * s)) for x, top in options]


def score_corners(builder, region_w, region_h, keep_clear=(), target=None, rtl=False, edges=(0, 0, 0)):
    """Each corner as ``((overlays hidden, objects hidden, order), x, top)``; the rects in canvas space."""
    clear = [canvas(rect, region_w, rtl) for rect in _overlays(builder, keep_clear)]
    targets = [canvas(rect, region_w, rtl) for rect in targets_of(target)]
    width, height = builder.width, builder.height()
    scored = []
    for order, (x, top) in enumerate(corner_options(builder, region_w, region_h, clear,
                                                    _room_edges(builder, region_w, _edges(edges, rtl)))):
        rect = (x, top - height, width, height)
        scored.append(((sum(overlap(rect, other) for other in clear), sum(overlap(rect, t) for t in targets),
                        order), x, top))
    return scored


def best_corner(scored, width, height, previous=None, target_area=None):
    """The index of the corner to use: the least overlay, then object, cover; ``previous`` stays unless it now covers
    more of an overlay or clearly more of the objects than the best: a quarter of the card, or of the objects
    (``target_area``) when they are smaller. Measured against the card alone, a target smaller than a quarter of it (a
    light, a small prop) could never move the card off it (2.2.0 UI/UX audit, CK-1 on the Lights card)."""
    best = min(range(len(scored)), key=lambda i: scored[i][0])
    if previous is not None and 0 <= previous < len(scored):
        kept, top = scored[previous][0], scored[best][0]
        slack = 0.25 * min(width * height, target_area if target_area else width * height)
        if kept[0] <= top[0] and kept[1] <= top[1] + slack:
            return previous
    return best


def place_corner(builder, region_w, region_h, keep_clear=(), target=None, rtl=False, previous=None, edges=(0, 0, 0)):
    """The card in its keep-clear corner: ``(plan, corner index, share of the target hidden)``."""
    scored = score_corners(builder, region_w, region_h, keep_clear, target, rtl, edges)
    width, height = builder.width, builder.height()
    area = sum(rect[2] * rect[3] for rect in targets_of(target))
    index = best_corner(scored, width, height, previous, area)
    _key, x, top = scored[index]
    plan = builder.place(x, top, False, (region_w, region_h))
    main = (targets_of(target) or [None])[0]
    return plan, index, covered(plan.card, canvas(main, region_w, rtl) if main else None)


def place_beside(builder, region_w, region_h, target=None, rtl=False, edges=(0, 0, 0)):
    """A modal card in the room above the asset shelf, vertically centred, at the horizontal place (centred, then
    the side away from the objects, then the other side, inside the toolbar and the sidebar) that hides least of
    ``target``: ``(plan, share hidden)``."""
    s, width, height, margin = builder.s, builder.width, builder.height(), 20 * builder.s
    inset = getattr(builder.ui, "bottom_inset", 0.0)
    room = region_h - inset
    top = inset + min(room - 16 * s, (room + height) / 2)
    target = (targets_of(target) or [None])[0]
    target = canvas(target, region_w, rtl) if target else None
    left, right, _top = _room_edges(builder, region_w, _edges(edges, rtl))
    centred = left + (region_w - left - right - width) / 2
    sides = [left + margin, region_w - right - width - margin]
    if target and target[0] + target[2] / 2 < region_w / 2:
        sides.reverse()   # The objects stand left of centre: try the right side first.
    options = [centred] + [x for x in sides if left <= x and x + width <= region_w - right]
    best = min(range(len(options)), key=lambda i: (round(overlap((options[i], top - height, width, height), target)
                                                         if target else 0.0), i))
    plan = builder.place(options[best], top, True, (region_w, region_h))
    return plan, covered(plan.card, target)


NOTHING = ((), None, (0, 0, 0))


def view_screen(object_names, others=(), most=8):
    """``(keep_clear, target, edges)`` for the 3D view being drawn: the overlays a card keeps clear of, the screen
    rect of ``object_names``' bounding boxes (None when none shows) and the ``(left, right, top)`` pixels the toolbar,
    the sidebar and the headers cover, region pixels rounded so a small orbit does not lay the card out again. With
    ``others`` (names: what presses on the objects, the rest of the selection; up to ``most``), ``target`` is the
    objects' rect then one per other that shows. Read while the card draws (its ``version``): ``NOTHING`` outside a
    3D view's main region."""
    import bpy
    context = bpy.context
    window, area, region = context.window, context.area, context.region
    if window is None or area is None or region is None or area.type != 'VIEW_3D' or region.type != 'WINDOW':
        return NOTHING
    from . import chat_launcher, library_overlay, session_rail, session_rail_place
    import sys
    library = library_overlay.state_for(area).get("rects") or {}
    library = tuple(library[key] for key in ("panel", "pill") if library.get(key))[:1]
    lesson_rects = ()
    vg_mod = sys.modules.get(__package__ + ".learn_viewport_guide")
    if vg_mod is not None and hasattr(vg_mod, "lesson_bar_rect"):
        lrect = vg_mod.lesson_bar_rect(area, region)
        if lrect is not None:
            lesson_rects = (lrect,)
    clear = tuple(tuple(round(v / 8) * 8 for v in rect) for rect in
                  tuple(session_rail_place.pill_rects(window, area, region))
                  + tuple(session_rail_place.corners(window, area, region)) + library + lesson_rects)
    space = getattr(context, "space_data", None)
    rv3d = getattr(space, "region_3d", None)
    viewport = space if getattr(space, "type", None) == "VIEW_3D" else None
    # Blocks, or names read now (a card that holds its objects by identity passes the blocks: card_identity).
    objects = [bpy.data.objects.get(name) if isinstance(name, str) else name for name in object_names]
    layer = getattr(context, "view_layer", None)   # This view's scene only: never another scene's rects.
    objects = [obj for obj in objects if obj is not None and _shows(layer, obj, viewport)]
    target = screen_rect(region, rv3d, objects)
    left, right, _bottom = chat_launcher.insets(area.regions, region)
    edges = (int(left), int(right), int(session_rail.top_inset(area.regions, region)))

    def rounded(rect):
        return tuple(round(v / 16) * 16 for v in rect) if rect else None
    if not others:
        return (clear, rounded(target), edges)
    extra = [bpy.data.objects.get(name) for name in dict.fromkeys(others)]
    extra = [obj for obj in extra if obj is not None and _shows(layer, obj, viewport) and obj not in objects][:most]
    rects = [rounded(target)] + [rounded(screen_rect(region, rv3d, [obj])) for obj in extra]
    rects = tuple(rect for rect in rects if rect)
    return (clear, rects or None, edges)


def _shows(layer, obj, viewport=None):
    """Whether ``layer`` (and ``viewport``, when given) shows ``obj``, by identity in O(1) without scanning the
    layer's objects: Blender's ``obj.visible_get(view_layer=layer, viewport=viewport)`` hashes ``obj``'s pointer into
    the view layer (immune to same-name linked shadowing and aware of hidden/Local View state); host stand-ins without
    ``visible_get`` fall back to ``layer.objects.get(obj.name) == obj``."""
    if layer is None:
        return True
    visible = getattr(obj, "visible_get", None)
    if callable(visible):
        try:
            return bool(visible(view_layer=layer) if viewport is None else visible(view_layer=layer, viewport=viewport))
        except TypeError:
            return bool(visible(view_layer=layer))
    return layer.objects.get(obj.name) == obj


MIN_TARGET = 48   # Pixels: the least size of an object's rect, so a point-sized one (a light, an empty) is a target.


def screen_rect(region, rv3d, objects):
    """The region rect (clipped to the region) of ``objects``' world bounding boxes, at least ``MIN_TARGET`` pixels a
    side around their middle (a light's or an empty's box is a point), or None when none shows."""
    if rv3d is None or not objects:
        return None
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    from mathutils import Vector
    points = []
    for obj in objects:
        for corner in obj.bound_box:
            point = location_3d_to_region_2d(region, rv3d, obj.matrix_world @ Vector(corner))
            if point is not None:
                points.append(point)
    if not points:
        return None
    x0, y0 = min(p.x for p in points), min(p.y for p in points)
    x1, y1 = max(p.x for p in points), max(p.y for p in points)
    grow_x, grow_y = max(0.0, MIN_TARGET - (x1 - x0)) / 2, max(0.0, MIN_TARGET - (y1 - y0)) / 2
    x0, y0 = max(x0 - grow_x, 0), max(y0 - grow_y, 0)
    x1, y1 = min(x1 + grow_x, region.width), min(y1 + grow_y, region.height)
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1 - x0, y1 - y0)
