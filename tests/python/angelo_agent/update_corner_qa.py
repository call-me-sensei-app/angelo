# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where the update notice should stand, measured from what Blender draws over the 3D view (``update_crash_scenes``'
notice scene; split from it, 500-line rule). Runs inside Blender."""

import qa_hit


def corner(plan, area, region):
    """The notice's corner judged from what is drawn there, never from the card host's own measurements or the
    placement's result (the reviews of a8e4be4adc2, f4a849770ff and bcf643173f3, MUST 5): the shelf and every region
    Blender draws over the view from ``area.regions``, the shelf's pills where they were drawn
    (``asset_shelf_add.places``). The notice stands 20 px (times the scale) from the right edge the sidebar leaves
    free and above the shelf (``update_card.corner_plan``), lifted ``card_room.GAP`` above each cover in its column
    it would meet, again and again, and clear of every one. Returns the record, ``ok`` whether the notice is there,
    and ``nominal``, where it would stand with no cover, with ``pills_in_the_way`` the pills that rect meets."""
    from angelo_agent import asset_shelf_add, card_room
    cx, cy, cw, ch = plan.card
    s = plan.scale
    over = [r for r in area.regions if r.type != 'WINDOW' and r.width > 1 and r.height > 1
            and r.x < region.x + region.width and r.x + r.width > region.x
            and r.y < region.y + region.height and r.y + r.height > region.y]
    shelf = max([0.0] + [float(r.y + r.height - region.y) for r in over
                         if r.type in {'ASSET_SHELF', 'ASSET_SHELF_HEADER'} and r.y <= region.y + 1])
    right = min([float(region.width)] + [float(r.x - region.x) for r in over
                                         if r.type == 'UI' and r.x > region.x + region.width / 2])
    covers = [(float(r.x - region.x), float(r.y - region.y), float(r.width), float(r.height)) for r in over
              if r.type not in {'ASSET_SHELF', 'ASSET_SHELF_HEADER', 'HEADER', 'TOOL_HEADER', 'UI', 'TOOLS'}]
    pills = []
    placed = asset_shelf_add.places.get(area.session_uid)
    for x, y, w, h in ([rect for _action, rect in placed[1]] if placed else []):   # Window pixels: to the region.
        x0, y0 = max(x, region.x), max(y, region.y)
        x1, y1 = min(x + w, region.x + region.width), min(y + h, region.y + region.height)
        if x1 > x0 and y1 > y0:   # Into the region's own pixels, unscaled and unmirrored, as the covers are.
            visible = qa_hit.from_window_rect(qa_hit.RAW, region, (x0, y0, x1 - x0, y1 - y0))
            pills.append(tuple(float(v) for v in visible))
    covers += pills
    nominal = (right - 20 * s - cw, shelf + 20 * s, cw, ch)

    def meets(a, b):
        return a[0] < b[0] + b[2] and a[0] + a[2] > b[0] and a[1] < b[1] + b[3] and a[1] + a[3] > b[1]
    column = [c for c in covers if c[0] < cx + cw and c[0] + c[2] > cx]
    bottom = shelf + 20 * s
    while (met := [c for c in column if c[1] < bottom + ch and c[1] + c[3] > bottom]):   # A cover in the way: above it.
        bottom = max(c[1] + c[3] for c in met) + card_room.GAP * s
    clear = cy >= shelf - 0.5 and not any(meets((cx, cy, cw, ch), c) for c in covers)
    ok = abs(cx + cw - (right - 20 * s)) < 6 and abs(cy - bottom) < 6 and clear
    return {"card": list(plan.card), "shelf": shelf, "right": right, "covers": covers, "expected_bottom": bottom,
            "region": [region.width, region.height], "nominal": [round(v, 1) for v in nominal],
            "pills_in_the_way": [list(p) for p in pills if meets(nominal, p)], "ok": ok}
