# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The + menu's shapes, strokes and glyphs as drawn, judged in the finished frame (``qa_plus_menu``'s compositor,
split from it: 500-line rule; it re-exports these names). ``recorded_shapes`` runs inside Blender; ``invisible`` and
``blank_hits``' compositing are pure given their arguments."""

import math


GLYPH = 32   # A tile's glyph slot, layout pixels (chat_add_draw._cells: upright(x + 4, 32)); a backing fills it.
LAST = {"matrix": None, "viewport": (0, 0)}   # The menu draw's own matrix and viewport (``recorded_shapes``).


def _framebuffer(matrix, viewport, x, y):
    from mathutils import Vector
    point = matrix @ Vector((x, y, 0.0, 1.0))
    return point[0] + viewport[0], point[1] + viewport[1]


def to_framebuffer(rect, matrix=None, viewport=None):
    """A layout rect (x, y, w, h) of the menu in the region's frame-buffer pixels, through the menu draw's matrix
    (scale and right-to-left mirror) and viewport, as ``recorded_shapes`` keeps them."""
    matrix = LAST["matrix"] if matrix is None else matrix
    viewport = LAST["viewport"] if viewport is None else viewport
    corners = [_framebuffer(matrix, viewport, px, py) for px in (rect[0], rect[0] + rect[2])
               for py in (rect[1], rect[1] + rect[3])]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def recorded_shapes(redraw, glyphs=None):
    """Run ``redraw()`` and return every filled shape and stroke the + menu drew, in order: (kind, geometry, colour,
    radius, clip), all in the region's frame-buffer pixels, the space the GPU scissor is in: each through the
    model-view matrix in force as it drew (the chat's scale, the right-to-left mirror, an upright glyph's own
    transform) plus the viewport's origin (the review of aa21d6542bd: grid and glyphs were recorded in different
    spaces). A shape's geometry is its box (x, y, w, h); a stroke's is its segment and drawn thickness (x1, y1, x2,
    y2, thickness: ``chat_view.stroke`` paints a quad without caps, at least a pixel thick); clip is the scissor in
    force while the test is on (``qa_text_draws.track``), else None. Records only while ``chat_add_menu.draw``
    runs; ``LAST`` keeps that draw's matrix for its hits (``to_framebuffer``). ``glyphs``: an entered
    ``qa_text_draws.Recorder`` that records the menu's own text in the same draw."""
    import gpu
    import qa_text_draws
    from angelo_agent import canvas_pixels, chat_add_menu, chat_view
    qa_text_draws.track()
    shapes, live = [], {"drawing": False}
    shape, stroke, draw = chat_view.shape, chat_view.stroke, chat_add_menu.draw

    def clip():
        tracked = qa_text_draws.TRACKED
        return tuple(tracked["scissor"]) if tracked["test"] and tracked["scissor"] else None

    def recording_shape(x, y, width, height, color, radius=0):
        if live["drawing"] and width > 0 and height > 0:
            matrix, viewport = gpu.matrix.get_model_view_matrix(), gpu.state.viewport_get()[:2]
            box = to_framebuffer((x, y, width, height), matrix, viewport)
            factor = box[2] / width
            shapes.append(("shape", box, tuple(color), (radius or 0) * factor, clip()))
        return shape(x, y, width, height, color, radius)

    def recording_stroke(x1, y1, x2, y2, color=None, thickness=1.2):
        if live["drawing"] and (x1, y1) != (x2, y2):   # A zero-length stroke draws nothing.
            matrix, viewport = gpu.matrix.get_model_view_matrix(), gpu.state.viewport_get()[:2]
            drawn = canvas_pixels.thick(thickness, matrix)
            (a, b), (c, d) = _framebuffer(matrix, viewport, x1, y1), _framebuffer(matrix, viewport, x2, y2)
            factor = abs(matrix[0][0] * matrix[1][1] - matrix[0][1] * matrix[1][0]) ** 0.5
            shapes.append(("stroke", (a, b, c, d, drawn * factor),
                           tuple(chat_view.MUTED if color is None else color), 0.0, clip()))
        return stroke(x1, y1, x2, y2, color, thickness)

    def recording_draw(*args, **kwargs):
        live["drawing"] = True
        if glyphs is not None:
            glyphs.recording = True
        LAST.update(matrix=gpu.matrix.get_model_view_matrix().copy(), viewport=tuple(gpu.state.viewport_get()[:2]))
        try:
            return draw(*args, **kwargs)
        finally:
            live["drawing"] = False
            if glyphs is not None:
                glyphs.recording = False
    chat_view.shape, chat_view.stroke, chat_add_menu.draw = recording_shape, recording_stroke, recording_draw
    try:
        redraw()
    finally:
        chat_view.shape, chat_view.stroke, chat_add_menu.draw = shape, stroke, draw
    return shapes


def _segment(kind, geometry):
    """A stroke's (x1, y1, x2, y2, thickness); a box given for one (x, y, w, h) is the segment along its long side
    through its middle, as thick as its short side."""
    if kind != "stroke" or len(geometry) == 5:
        return tuple(geometry)
    x, y, w, h = geometry
    if w >= h:
        return (x, y + h / 2, x + w, y + h / 2, h)
    return (x + w / 2, y, x + w / 2, y + h, w)


def _box(kind, geometry):
    if kind != "stroke":
        return tuple(geometry)
    x1, y1, x2, y2, t = geometry
    return (min(x1, x2) - t / 2, min(y1, y2) - t / 2, abs(x2 - x1) + t, abs(y2 - y1) + t)


def _painted(kind, geometry):
    """The box a shape or stroke actually paints (``chat_view.stroke``: a quad without caps), in the same frame-buffer
    pixels as its scissor; ``_box`` pads a stroke along its length too, for touching tests."""
    if kind != "stroke":
        return tuple(geometry)
    x1, y1, x2, y2, t = geometry
    length = math.hypot(x2 - x1, y2 - y1)
    if not length:
        return (x1, y1, 0.0, 0.0)
    dx, dy = -(y2 - y1) * t / length / 2, (x2 - x1) * t / length / 2
    xs = (x1 + dx, x2 + dx, x2 - dx, x1 - dx)
    ys = (y1 + dy, y2 + dy, y2 - dy, y1 - dy)
    return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


RULE_HEIGHT = 2.0   # A list's boundary rule: at most this tall (one layout line at scale 2), in frame-buffer pixels.


def _boundary_rules(items, index, clip):
    """The indexes of the rules drawn after item ``index`` over ``clip``'s top or bottom edge (a scrolled list's own line, such as the
    + menu's footer line at ``footer_top``): opaque shapes at most ``RULE_HEIGHT`` tall, within a pixel of the edge,
    spanning the clip's width. Rows scroll under them by design."""
    rules = []
    for offset, later in enumerate(items[index + 1:], index + 1):
        kind, geometry, color = later[:3]
        if kind != "shape" or (len(color) > 3 and color[3] < 1):
            continue
        x, y, w, h = geometry
        if h > RULE_HEIGHT or x > clip[0] + 1 or x + w < clip[0] + clip[2] - 1:
            continue
        if abs(y - clip[1]) <= 1 or abs(y + h - (clip[1] + clip[3])) <= 1:
            rules.append(offset)
    return rules


def invisible(shapes, ground, threshold=0.03, samples=6, judged=False, explain=False):
    """Shapes and strokes that cannot be seen in the finished frame: (kind, geometry, colour[, radius[, clip]]) in
    drawing order (``recorded_shapes``). At points inside each one (a shape: a grid over its rounded box and a ring
    just inside its edges, so a one-pixel border shows; a stroke: along its length, on and either side of its centre
    line), inside its clip, the frame is composited twice from ``ground`` up through every shape and stroke whose
    actual geometry covers the point (each inside its own clip, each with its alpha), once with this one and once
    without; it is invisible when no point differs by ``threshold`` in some channel. Only whole items are judged:
    one its scissor cuts (an icon at a scrolled list's edge) may show a faded sliver or none (recheck 4). An item
    hidden only by its list's boundary rule (``_boundary_rules``: it is seen once that line is left out) is not
    reported either: rows scroll under the line by design. The 2.2.0 F4 Mac round: Insert Detail's arc at the Model list's bottom; its apex strokes' points inside the
    scissor were under the footer's line and the glyph's own block, and without the line they show. So a cut-
    out is seen only where it changes the final pixels: not where a later opaque shape or stroke covers it, not
    where an earlier mask already matched it, not outside its scissor (the reviews of a8e4be4adc2 and f4a849770ff);
    a translucent cut-out over a teal rim and a teal stroke on a teal disc stay caught (1.0.8: web, link, feedback
    and bake maps glyphs read as solid blocks). Returns [(kind, box, colour)]; ``judged``: every item with points
    inside its clip, as (kind, box, colour, seen). ``explain``: each finding gets a fourth element saying what was
    looked at (a failed check says why, for a diagnosis without a rerun): its clip, the points inside it, and every
    other layer under or over those points (kind, box, colour, clip, drawn before or after it). With ``judged`` the
    explanation is not added (``judged`` keeps its four fields)."""
    items = []
    for item in shapes:
        kind, geometry, color = item[:3]
        radius = item[3] if kind == "shape" and len(item) > 3 else 0.0
        clip = item[4] if len(item) > 4 else None
        items.append((kind, _segment(kind, geometry), tuple(color), radius or 0.0, clip))

    def holds(item, x, y):
        kind, geometry, _color, radius, clip = item
        if clip is not None and not (clip[0] <= x <= clip[0] + clip[2] and clip[1] <= y <= clip[1] + clip[3]):
            return False
        if kind == "stroke":
            x1, y1, x2, y2, t = geometry
            length = math.hypot(x2 - x1, y2 - y1)
            if not length:
                return False
            along = ((x - x1) * (x2 - x1) + (y - y1) * (y2 - y1)) / length
            across = abs((x - x1) * (y2 - y1) - (y - y1) * (x2 - x1)) / length
            return 0 <= along <= length and across <= t / 2
        rect = geometry
        if not (rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]):
            return False
        r = min(radius, rect[2] / 2, rect[3] / 2)
        if r <= 0:
            return True
        cx = min(max(x, rect[0] + r), rect[0] + rect[2] - r)
        cy = min(max(y, rect[1] + r), rect[1] + rect[3] - r)
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r

    def points(item):
        kind, geometry = item[0], item[1]
        steps = [(i + 0.5) / samples for i in range(samples)]
        if kind == "stroke":
            x1, y1, x2, y2, t = geometry
            length = math.hypot(x2 - x1, y2 - y1)
            nx, ny = -(y2 - y1) / length, (x2 - x1) / length
            return [(x1 + (x2 - x1) * u + nx * k * t / 2, y1 + (y2 - y1) * u + ny * k * t / 2)
                    for u in steps for k in (-0.6, 0.0, 0.6)]
        x, y, w, h = geometry
        inset = min(0.5, w / 4, h / 4)
        ring = [(x + w * u, y + inset) for u in steps] + [(x + w * u, y + h - inset) for u in steps] + \
            [(x + inset, y + h * u) for u in steps] + [(x + w - inset, y + h * u) for u in steps]
        return [(x + w * u, y + h * v) for u in steps for v in steps] + ring

    def frame(x, y, layers, skip):
        colour = tuple(ground[:3])
        for index, layer in layers:
            if index != skip and holds(layer, x, y):
                color = layer[2]
                alpha = color[3] if len(color) > 3 else 1.0
                colour = tuple(c * alpha + b * (1 - alpha) for c, b in zip(color[:3], colour))
        return colour

    found = []
    for index, item in enumerate(items):
        kind, geometry, color = item[:3]
        box = _box(kind, geometry)
        if box[2] <= 0 or box[3] <= 0 or box[2] * box[3] < 4:
            continue
        clip = item[4]
        if clip is not None and not (clip[0] - 0.5 <= box[0] and box[0] + box[2] <= clip[0] + clip[2] + 0.5
                                     and clip[1] - 0.5 <= box[1] and box[1] + box[3] <= clip[1] + clip[3] + 0.5):
            continue   # Cut by its list's scissor: a sliver at a scrolled edge may be faded or hidden by design.
        inside = [point for point in points(item) if holds(item, *point)]
        layers = [(i, layer) for i, layer in enumerate(items) if _touches(_box(layer[0], layer[1]), box)]
        seen = any(max(abs(a - b) for a, b in zip(frame(x, y, layers, None), frame(x, y, layers, index))) >= threshold
                   for x, y in inside)
        if not seen and clip is not None and inside:
            rules = set(_boundary_rules(items, index, clip))
            if rules:   # Hidden only by its list's own boundary rule: it scrolls under that line by design.
                bare = [(i, layer) for i, layer in layers if i not in rules]
                if any(max(abs(a - b) for a, b in zip(frame(x, y, bare, None), frame(x, y, bare, index))) >= threshold
                       for x, y in inside):
                    continue
        if inside:
            entry = (kind, [round(v, 1) for v in box], [round(c, 3) for c in color], seen)
            if explain and not seen and not judged:
                entry += ({"clip": [round(v, 2) for v in clip] if clip is not None else None,
                           "painted": [round(v, 2) for v in _painted(kind, item[1])],
                           "points": [[round(x, 2), round(y, 2)] for x, y in inside],
                           "layers": [{"order": "before" if i < index else "after", "kind": layer[0],
                                       "box": [round(v, 2) for v in _box(layer[0], layer[1])],
                                       "colour": [round(c, 3) for c in layer[2]],
                                       "clip": [round(v, 2) for v in layer[4]] if layer[4] is not None else None}
                                      for i, layer in layers if i != index
                                      and any(holds(layer, x, y) for x, y in inside)]},)
            found.append(entry)
    if judged:
        return found
    return [entry[:3] + entry[4:] for entry in found if not entry[3]]


def blank_hits(hits, shapes, ground, draws, tiles=()):
    """The hits (``(rect, action, value)``, layout pixels of the menu, already cut to what the list shows) the last
    draw shows nothing in: no shape or stroke seen in the finished frame and no glyph inked inside its scissor that is
    the hit's own (within its frame-buffer rect's width, ``to_framebuffer``, and sharing height with it: the popup's
    rim or a wider band never counts; ``draws``: ``qa_text_draws`` of the same draw), so a row the list cuts is
    judged on the part it exposes, once the list shows at least half of it (recheck 4: rows cut to 1-16 px of
    padding at a scrolled edge). A hit that is a whole tile (``tiles``: the layout's full cell rects wholly inside
    the list) needs both: a glyph in its leading icon area (the layout's columns before its title,
    ``chat_add_layout.TITLE_X``, mirrored with the tile: never the group's trailing chevron or a chosen tool's check),
    two or more seen shapes no larger than its slot (``GLYPH``: a backing alone, filling the slot or inset, is not the
    glyph, reviews 8 and 9), and an inked title. A grid whose scissor shrank to a pixel, a tile whose title or glyph is gone,
    fails (reviews of aa21d6542bd, 3ebfb6d2fba, a428a4e5999; review 7 of 556aedb8eaa: the chevron stood in for a
    missing glyph)."""
    from angelo_agent.chat_add_layout import TITLE_X
    seen = [entry[1] for entry in invisible(shapes, ground, judged=True) if entry[3]]
    glyphs = [(d.box[0], d.box[1], d.box[2] - d.box[0], d.box[3] - d.box[1]) for d in draws if d.inked and d.shown()]

    def meets(box, rect, slack=1.0):   # Its own: within the hit's width, sharing height with what it exposes.
        return rect[0] - slack <= box[0] and box[0] + box[2] <= rect[0] + rect[2] + slack and \
            min(box[1] + box[3], rect[1] + rect[3]) > max(box[1], rect[1])

    def whole(rect):
        return any(all(abs(a - b) <= 1.0 for a, b in zip(rect, tile)) for tile in tiles)
    columns = {}
    for rect, _action, _value in hits:   # A row's full height: the tallest hit of its column (same x and width).
        key = (round(rect[0]), round(rect[2]))
        columns[key] = max(columns.get(key, 0.0), rect[3])
    found = []
    for rect, action, value in hits:
        if rect[3] < 0.5 * columns[(round(rect[0]), round(rect[2]))]:
            continue   # Mostly scrolled out of its list: what it exposes may be its padding alone.
        place = to_framebuffer(rect)
        shaped, inked = any(meets(box, place) for box in seen), any(meets(box, place) for box in glyphs)
        if whole(rect):   # Its glyph in its icon area (the hover fill spans the tile; the chevron trails); its title.
            icon, slot = to_framebuffer((rect[0], rect[1], TITLE_X, rect[3])), to_framebuffer((0, 0, GLYPH, GLYPH))[2]
            # The glyph: more than one seen shape in its slot, so a backing alone (filling it or inset) is no glyph
            # (reviews 8 and 9); every tile glyph draws a backing and its marks, or several strokes (chat_add_menu).
            shaped = len([box for box in seen if meets(box, icon) and box[2] <= slot + 1 and box[3] <= slot + 1]) >= 2
        if (shaped and inked) if whole(rect) else (shaped or inked):
            continue
        found.append([action, value, [round(v, 1) for v in place], {"shape": shaped, "glyph": inked}])
    return found


def _touches(a, b):
    """Whether two (x, y, w, h) boxes share some area or an edge (a point on an edge is in both: ``invisible``)."""
    return min(a[0] + a[2], b[0] + b[2]) >= max(a[0], b[0]) and min(a[1] + a[3], b[1] + b[3]) >= max(a[1], b[1])
