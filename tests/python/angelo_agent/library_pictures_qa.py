# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Library GUI suite's thumbnail recorder (``test_blender_library``'s stream phase), split from it (500-line rule).
Runs inside Blender."""

PAINTED = {}   # id(texture) -> every layout rect the last whole frame drew it at on screen (stream phase).
SCISSORS = {"checked": 0, "wrong": [], "origins": set(), "last_frame": None}   # Pictures' scissors vs the grid's.
SIZES = {}     # id(texture) -> (interface scale, texture width, height): to place its expected picture (``expected``).


def watch():
    """Record, for each frame of the Library overlay (``draw_panel``), the thumbnails it really drew: a
    ``draw_texture_2d`` call made by ``Painter.picture`` for that very texture whose drawn rectangle shares area with
    the GPU scissor in force (the region's frame-buffer pixels; the grid's clip), keyed by texture with the quad it
    really drew, back in layout pixels, so a picture sent to another tile is judged there. A picture skipped, drawn
    elsewhere or wholly outside the scissor is not recorded, and each frame replaces the last (the reviews of
    bcf643173f3 and aa21d6542bd). ``SCISSORS``: each picture's scissor against its grid's clip
    (``canvas_rtl.scissor``: region-local, as Blender draws a region in its own frame-buffer) and the region origins
    seen, so a scissor offset by the region's place in the window fails where the view is not at the window's corner.
    Returns the restore function."""
    import gpu
    import gpu_extras.presets as presets
    from angelo_agent import canvas_rtl, library_overlay_draw as look

    def submitted(position, width, height):
        """The quad ``draw_texture_2d`` draws, in the region's frame-buffer pixels (the scissor's space): through
        the model-view matrix, plus the viewport's origin."""
        m, (vx, vy) = gpu.matrix.get_model_view_matrix(), gpu.state.viewport_get()[:2]   # No allocation per draw:
        a, b, c, e, f, g = m[0][0], m[0][1], m[0][3], m[1][0], m[1][1], m[1][3]   # the stream is timed meanwhile.
        xs, ys = [], []
        for px in (position[0], position[0] + width):
            for py in (position[1], position[1] + height):
                xs.append(a * px + b * py + c + vx)
                ys.append(e * px + f * py + g + vy)
        return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
    picture, draw_texture, draw_panel, test_set = look.Painter.picture, presets.draw_texture_2d, look.draw_panel, \
        gpu.state.scissor_test_set
    live = {"test": False, "call": None, "frame": None, "stats": None}

    def panel(*args, **kwargs):
        live["frame"], live["stats"], live["state"] = {}, {"pictures": 0, "checked": 0, "wrong": 0, "origin": None}, \
            args[1] if len(args) > 1 else kwargs.get("state")
        try:
            return draw_panel(*args, **kwargs)
        finally:
            PAINTED.clear()
            PAINTED.update(live["frame"])
            SCISSORS["last_frame"] = live["stats"]
            live["frame"] = None

    def painted(painter, texture, x, y, width, height):
        # The grid's own clip as this picture's scissor should be (region-local), and the mirror outside the upright
        # draw the texture goes through (canvas_rtl.upright clears it there), both read before the picture draws.
        grid = ((live.get("state") or {}).get("rects") or {}).get("grid")   # From the layout, not the painter's own.
        wanted = tuple(canvas_rtl.scissor(*grid)) if grid else None
        SIZES[id(texture)] = (painter.s, texture.width, texture.height)
        live["call"] = (texture, (x, y, width, height), wanted, canvas_rtl._width)
        try:
            return picture(painter, texture, x, y, width, height)
        finally:
            live["call"] = None

    def drawn(texture, position, width, height, *args, **kwargs):
        call = live["call"]
        if call is not None and call[0] is texture and live["frame"] is not None:
            import bpy
            quad, (_texture, _rect, wanted, mirror) = submitted(position, width, height), call
            actual = tuple(gpu.state.scissor_get()) if live["test"] else None
            stats = live["stats"]
            stats["pictures"] += 1
            if wanted is not None:   # At the submission itself: a scissor dropped or moved before it fails.
                region = bpy.context.region
                SCISSORS["checked"] += 1
                stats["checked"] += 1
                SCISSORS["origins"].add((region.x, region.y) if region is not None else None)
                stats["origin"] = (region.x, region.y) if region is not None else None
                if actual != wanted:
                    stats["wrong"] += 1
                    if len(SCISSORS["wrong"]) < 8:
                        SCISSORS["wrong"].append({"wanted": list(wanted), "actual": actual and list(actual)})
            if actual is not None:
                sx, sy, sw, sh = actual
                inside = (min(quad[0] + quad[2], sx + sw) - max(quad[0], sx)) > 0 and \
                    (min(quad[1] + quad[3], sy + sh) - max(quad[1], sy)) > 0
            else:
                inside = quad[2] > 0 and quad[3] > 0
            if inside:   # Where it really went, back in the layout's space through the outer mirror.
                x = mirror - quad[0] - quad[2] if mirror is not None else quad[0]
                # Every submission kept: a second, correct quad never hides a first one drawn elsewhere (review 9).
                live["frame"].setdefault(id(texture), []).append((x, quad[1], quad[2], quad[3]))
        return draw_texture(texture, position, width, height, *args, **kwargs)

    def test(on):
        live["test"] = bool(on)
        return test_set(on)
    look.Painter.picture, presets.draw_texture_2d, look.draw_panel, gpu.state.scissor_test_set = \
        painted, drawn, panel, test

    def restore():
        look.Painter.picture, presets.draw_texture_2d, look.draw_panel, gpu.state.scissor_test_set = \
            picture, draw_texture, draw_panel, test_set
    return restore


def expected(tile, texture_id, title_h):
    """Where a picture belongs in a whole tile (``tile``: its full rect, layout pixels): aspect-fit in its image well,
    above the title, inset a pixel (two when chosen) times the scale, as ``library_overlay_draw.draw_panel`` lays it
    out; both insets, or None without its size."""
    if texture_id not in SIZES:
        return None
    s, tw, th = SIZES[texture_id]
    image = (tile[0], tile[1] + title_h * s, tile[2], tile[3] - title_h * s)
    found = []
    for inset in (1, 2):
        inner = (image[0] + inset * s, image[1] + inset * s, image[2] - 2 * inset * s, image[3] - 2 * inset * s)
        fit = min(inner[2] / tw, inner[3] / th)
        w, h = tw * fit, th * fit
        found.append((inner[0] + (inner[2] - w) / 2, inner[1] + (inner[3] - h) / 2, w, h))
    return found


def full_tile(hit, full_height, grid):
    """A tile's whole rect from its hit, which the layout cuts to the grid (``grid``: its clip, layout pixels): a hit
    shorter than a whole tile lost its lower part at the grid's bottom or its upper part at its top."""
    if hit[3] >= full_height - 0.5:
        return tuple(hit)
    if hit[1] <= grid[1] + 0.5:   # Cut at the bottom: its top is where the tile's is.
        return (hit[0], hit[1] + hit[3] - full_height, hit[2], full_height)
    return (hit[0], hit[1], hit[2], full_height)


def visible(rect, clip):
    """Whether ``rect`` keeps a whole pixel of area inside ``clip`` (layout pixels)."""
    w = min(rect[0] + rect[2], clip[0] + clip[2]) - max(rect[0], clip[0])
    h = min(rect[1] + rect[3], clip[1] + clip[3]) - max(rect[1], clip[1])
    return w >= 1.0 and h >= 1.0


def in_tile(spots, hit, full_height, grid, texture_id, title_h):
    """Whether a tile shows its picture as laid out: ``spots`` (every quad its texture was drawn at in the last
    frame, ``PAINTED``; a single quad or None also taken) each where ``expected`` puts it in the WHOLE tile
    (``full_tile``: a row the grid cuts is drawn at its full place and clipped), within a pixel on both axes. One is
    required only where that place keeps a visible pixel inside the grid's clip; a cut tile showing only its border
    needs no picture and may show none elsewhere. A picture moved within its cut tile (review 7 of 556aedb8eaa), or
    a second quad drawn over the row above beside a correct one (review 9 of 8c77be0322c), fails. False while its
    size is unknown (its texture never drawn)."""
    places = expected(full_tile(hit, full_height, grid), texture_id, title_h)
    if places is None:
        return False
    spots = [spots] if spots and not isinstance(spots[0], (tuple, list)) else list(spots or ())

    def at_place(spot):
        return any(all(abs(a - b) <= 1.0 for a, b in zip(spot, place)) for place in places)
    shown = [spot for spot in spots if visible(spot, grid)]   # Every submission seen in the grid, each judged.
    if not any(visible(place, grid) for place in places):   # Nothing of it should show: nothing elsewhere either
        return all(at_place(spot) for spot in shown)          # (review 8: moved onto the row above's title).
    return bool(shown) and all(at_place(spot) for spot in shown)
