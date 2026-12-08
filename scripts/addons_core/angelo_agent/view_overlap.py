# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What Blender draws over an editor's main region, and so who owns a press there (doc/angelo/ui_kit.rst, "Cards over
the 3D view"). Pure but for the regions it is handed: no ``bpy``.

With Region Overlap (Blender's default), the toolbar, the sidebar, the tool header, the footer, the asset shelf and,
in the 3D view, the header whenever the theme gives it any transparency (``ED_region_is_overlap``) are drawn over the
main (``WINDOW``) region, inside its rectangle; Adjust Last Operation (``HUD``) floats over it too. Each region says
so itself (``Region.is_overlapping``, Angelo's RNA for Blender's own flag); ``OVERLAPPING`` lists the types for
stand-ins without it. ``over`` clips each to the main region, so a region beside it (Region Overlap off, an opaque
header) covers nothing either way: placement keeps clear of these whole rectangles, conservatively. Who takes a
press is Blender's own answer (``owns``): an overlapping region takes only presses on what it draws.

Cards keep clear of these rectangles (``card_host_input.measure``), and a card's input takes a press only where
Blender gives it to the card's region (``owns``): before, the card's modal took presses Blender gave the sidebar, so a
covered button acted without C's ticket and the sidebar's own widgets under it were dead (2.2.0 card-rtl-corner
reviews of 1d7aaec and e7d89c4).
"""

OVERLAPPING = frozenset({'TOOLS', 'UI', 'HUD', 'TOOL_PROPS', 'TOOL_HEADER', 'HEADER', 'FOOTER', 'ASSET_SHELF',
                         'ASSET_SHELF_HEADER'})


def shown(region):
    return region is not None and region.width > 1 and region.height > 1


def overlapping(other):
    """Whether Blender draws ``other`` over its area's main region: its own flag (``Region.is_overlapping``, Angelo's
    RNA for ``ED_region_is_overlap``: the theme's header alpha and the Region Overlap preference included), else, on
    a stand-in without it, the type list."""
    flag = getattr(other, "is_overlapping", None)
    return other.type in OVERLAPPING if flag is None else bool(flag) or other.type == 'HUD'


def over(area, region):
    """``[(type, (x, y, w, h))]``: the area's regions drawn over ``region``, in ``region``'s pixels, clipped to it."""
    found = []
    for other in area.regions:
        if other is region or not overlapping(other) or not shown(other):
            continue
        x0, y0 = max(other.x, region.x), max(other.y, region.y)
        x1 = min(other.x + other.width, region.x + region.width)
        y1 = min(other.y + other.height, region.y + region.height)
        if x1 > x0 and y1 > y0:
            found.append((other.type, (x0 - region.x, y0 - region.y, x1 - x0, y1 - y0)))
    return found


def owns(area, region, x, y):
    """Whether the window point (``x``, ``y``) is ``region``'s own: where Blender gives a press to it, the way its event
    routing and C's guard decide (``Area.region_at``, Angelo's RNA for ``ED_area_find_region_xy_visual``). An
    overlapping region owns only what it draws: a transparent header's empty middle, a toolbar's column below its
    tools and a sidebar below its panels are the main region's (2.2.0 card-rtl-corner review of e7d89c4, SHOULD-1:
    taking a region's whole rectangle let a modal card pass presses and keys there to the view behind its scrim).
    A stand-in without it (host tests) falls back to the regions' rectangles."""
    if not (region.x <= x < region.x + region.width and region.y <= y < region.y + region.height):
        return False
    routed = getattr(area, "region_at", None)
    if routed is not None:
        hit = routed(int(x), int(y))
        return hit is not None and hit.session_uid == region.session_uid
    rx, ry = x - region.x, y - region.y
    return not any(left <= rx < left + w and bottom <= ry < bottom + h for _type, (left, bottom, w, h)
                   in over(area, region))
