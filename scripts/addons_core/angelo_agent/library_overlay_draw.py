# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Angelo Library overlay's layout and drawing in a 3D view (``library_overlay`` owns state and input).

Three shapes of one surface, drawn over the view's main region in card-kit colours:

* **Pill** (closed): a search pill at the top centre of the view, "Search the library", below any header drawn over
  the view.
* **Search** (open): the pill widens into a field and a results panel opens under it: kind chips, a thumbnail grid,
  and a footer with the selected item's source, licence and size (and its resolutions for texture sets and HDRIs).
* **Browse**: the same panel docked along the view's left edge at full height, with more columns.

Layout is pure (``layout``) so it is tested without Blender; every hit rectangle is in region pixels and recorded in
``state["hits"]`` as ``(rect, action, value)`` for the input handler.
"""

import contextlib
import math

from . import card_kit as kit, disclosure_gate, library_fetch, library_overlay_footer, scissor_rect
from .team_errors import UNTRUSTED_LINE
from .ui_text import iface_, n_

PILL_W, PILL_H, MARGIN = 236.0, 34.0, 14.0
SEARCH_W, PANEL_MAX_H = 640.0, 500.0
BROWSE_MIN, BROWSE_MAX = 380.0, 680.0
TILE, TITLE_H, GAP, PAD = 112.0, 30.0, 10.0, 12.0
CHIPS_H, FOOTER_H = 28.0, 52.0
KIND_CHIPS = ((None, n_("All")), ("model", n_("Models")), ("texture", n_("Materials")), ("hdri", n_("HDRIs")),
              ("vfx", n_("VFX")))
KIND_NAMES = {"model": n_("Model"), "texture": n_("Material"), "hdri": n_("HDRI"), "vfx": n_("VFX")}
# Where items are used (library_catalog.CATEGORIES), as the second row of chips once a kind is chosen.
CATEGORY_LABELS = {
    "model": {"science": n_("Science & nature studies"), "vehicles": n_("Vehicles"), "characters": n_("Characters"),
              "furniture": n_("Furniture"), "food": n_("Food & tableware"), "tools": n_("Tools & weapons"),
              "architecture": n_("Architecture"), "nature": n_("Nature & rocks"), "history": n_("History & art"),
              "props": n_("Props")},
    "texture": {"fabric": n_("Fabric"), "metal": n_("Metal"), "wood": n_("Wood"), "brick": n_("Brick"),
                "tiles": n_("Tiles"), "paving": n_("Roads & paving"), "concrete": n_("Concrete & plaster"),
                "ground": n_("Ground"), "stone": n_("Stone"), "other": n_("Other")},
    "hdri": {"studio": n_("Studio"), "night": n_("Night"), "sunset": n_("Sunrise & sunset"), "indoor": n_("Indoor"),
             "skies": n_("Skies"), "urban": n_("City"), "nature": n_("Nature")},
    "vfx": {"fire": n_("Fire & explosions"), "smoke": n_("Smoke & dust"), "magic": n_("Magic & energy"),
            "impacts": n_("Impacts & shots"), "other": n_("Other")}}
ALL_OF = {"model": n_("All models"), "texture": n_("All materials"), "hdri": n_("All HDRIs"), "vfx": n_("All VFX")}


def kind_chips(lock):
    """The kind chips a surface shows: every kind in the 3D view, only its own where a surface locks one (the
    Material properties show materials, the World properties HDRIs)."""
    return [(kind, label) for kind, label in KIND_CHIPS if lock is None or kind == lock]


def active_kind(state):
    """The kind the results are of: a surface's lock wins over the chips."""
    return state.get("lock") or state.get("kind")
SHADOW = (0.0, 0.0, 0.0, 0.32)


def layout(region_w, region_h, top, left, right, mode, scale, bottom=0.0):
    """``{"pill", "panel", "grid", "chips", "footer"}`` rectangles (x, y, w, h) in region pixels, or None where the
    view is too small. ``top``: the highest usable y (below headers drawn over the view); ``left`` and ``right``: the
    free span between a toolbar and a sidebar drawn over it; ``bottom``: the lowest usable y (above the shelf's
    pills where the panel would cover them, ``clear_of``). Pure."""
    s = scale
    span = right - left
    if span < 420 * s or top - bottom < 260 * s:
        return None
    if mode == "browse":
        width = max(BROWSE_MIN * s, min(BROWSE_MAX * s, span * 0.45, span - 2 * MARGIN * s))
        panel = (left + MARGIN * s, bottom + MARGIN * s, width, top - bottom - 2 * MARGIN * s)
        pill = (panel[0] + PAD * s, panel[1] + panel[3] - PAD * s - PILL_H * s, width - 2 * PAD * s, PILL_H * s)
        chips = (pill[0], pill[1] - 8 * s - CHIPS_H * s, pill[2], CHIPS_H * s)
    else:
        width = PILL_W * s if mode is None else min(SEARCH_W * s, span - 2 * MARGIN * s)
        pill = (left + (span - width) / 2, top - MARGIN * s - PILL_H * s, width, PILL_H * s)
        if mode is None:
            return {"pill": pill}
        height = min(PANEL_MAX_H * s, pill[1] - bottom - 2 * MARGIN * s)
        panel = (pill[0], pill[1] - 6 * s - height, width, height)
        chips = (panel[0] + PAD * s, panel[1] + panel[3] - PAD * s - CHIPS_H * s, width - 2 * PAD * s, CHIPS_H * s)
    footer = (panel[0], panel[1], panel[2], FOOTER_H * s)
    grid_top = chips[1] - 8 * s
    grid = (panel[0] + PAD * s, footer[1] + footer[3], panel[2] - 2 * PAD * s, grid_top - footer[1] - footer[3])
    return {"pill": pill, "panel": panel, "chips": chips, "grid": grid, "footer": footer}


def pills(window, area, region, mirror=None):
    """The Asset Shelf's pills over this view (Media Studio, Generation Flows; ``asset_shelf_add`` records them as it
    draws them) as region rects the layout sees: mirrored about ``mirror`` in a mirrored draw."""
    from . import session_rail_place
    found = session_rail_place.pill_rects(window, area, region)
    return [(mirror - x - w, y, w, h) if mirror is not None else (x, y, w, h) for x, y, w, h in found]


def clear_of(rects, pills, scale):
    """The ``bottom`` that keeps ``rects``' panel above every one of ``pills`` (region rects of the shelf's pills, as
    the layout sees them) it would cover, else 0.0: the panel never hides a pill (the FL-4 keep-clear rule)."""
    panel = (rects or {}).get("panel")
    if panel is None:
        return 0.0
    under = [y + h for x, y, w, h in pills
             if x < panel[0] + panel[2] and panel[0] < x + w and y < panel[1] + panel[3] and panel[1] < y + h]
    return max(under) + 4 * scale if under else 0.0


def free_span(area, region, mirror=None):
    """``(top, left, right)`` in region pixels: below headers and between toolbar and sidebar drawn over the view.
    ``mirror``: the axis of a mirrored draw (``canvas_rtl.axis()``): the span as that layout sees it, so a panel
    docked at the layout's left lands beside the sidebar's other side, never under it, in a right-to-left language."""
    top, left, right = region.height, 0.0, float(region.width)
    for other in area.regions:
        if other.width <= 1 or other.height <= 1 or other == region:
            continue
        overlaps_y = other.y < region.y + region.height and other.y + other.height > region.y
        if other.type in {'HEADER', 'TOOL_HEADER'} and overlaps_y and other.y >= region.y + region.height / 2:
            top = min(top, other.y - region.y)
        elif other.type == 'TOOLS' and overlaps_y and other.x <= region.x + 4:
            left = max(left, other.x + other.width - region.x)
        elif other.type == 'UI' and overlaps_y and other.x + other.width >= region.x + region.width - 4:
            right = min(right, other.x - region.x)
    return (top, left, right) if mirror is None else (top, mirror - right, mirror - left)


def columns(grid_w, scale):
    return max(1, int((grid_w + GAP * scale) // ((TILE + GAP) * scale)))


def tile_rects(grid, count, scroll, scale):
    """``[(index, rect of the thumbnail and title)]`` of the tiles visible in ``grid`` scrolled by ``scroll``."""
    s = scale
    cols = columns(grid[2], s)
    tile_w = (grid[2] - (cols - 1) * GAP * s) / cols
    tile_h = tile_w + TITLE_H * s
    first = max(0, int(scroll // (tile_h + GAP * s)) * cols)
    found = []
    for index in range(first, count):
        row, col = divmod(index, cols)
        y = grid[1] + grid[3] - (row + 1) * tile_h - row * GAP * s + scroll
        if y + tile_h < grid[1]:
            break
        if y > grid[1] + grid[3]:
            continue
        found.append((index, (grid[0] + col * (tile_w + GAP * s), y, tile_w, tile_h)))
    return found


def content_height(grid_w, count, scale):
    s = scale
    cols = columns(grid_w, s)
    tile_w = (grid_w - (cols - 1) * GAP * s) / cols
    rows = math.ceil(count / cols)
    return rows * (tile_w + TITLE_H * s) + max(0, rows - 1) * GAP * s


def human_bytes(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return ("%d %s" if unit == "B" else "%.1f %s") % (size, unit)
        size /= 1024.0


# -- drawing --------------------------------------------------------------------------------------------------

class Painter:
    """Text and shapes in region pixels at one interface scale. In a right-to-left language the overlay's draw is
    mirrored (``canvas_rtl.begin``): shapes follow the mirror, text and pictures are drawn upright at their mirrored
    place (``text``, ``picture``) and scissors are mirrored with it (``clip``)."""

    def __init__(self, scale):
        from . import chat_view
        self.s, self.canvas, self.font = scale, chat_view, chat_view._font
        self.drawn = []   # Every shape's (x, y, w, h) on screen: what this frame covers (preview_preparing avoids it).
        self.clipped = None   # The scissor shapes are drawn under (``clip``), so a scrolled tile counts only where it shows.

    def shape(self, rect, color, radius=0.0):
        from . import canvas_rtl
        x, y, w, h = rect[:4]
        if self.clipped is not None:
            cx, cy, cw, ch = self.clipped
            x, y = max(x, cx), max(y, cy)
            w, h = min(rect[0] + w, cx + cw) - x, min(rect[1] + h, cy + ch) - y
        if w > 0 and h > 0:   # Kept as on screen: a mirrored draw's layout x is the region's width less its right edge.
            axis = canvas_rtl.axis()
            self.drawn.append((x if axis is None else axis - x - w, y, w, h))
        self.canvas.shape(rect[0], rect[1], rect[2], rect[3], color, radius)

    def measure(self, value, size):
        return self.canvas.measure(value, size, scale=self.s) * self.s

    def text(self, value, x, y, size, color=None, width=None):
        import blf
        from . import canvas_rtl
        color = kit.TEXT if color is None else color
        if width is not None:
            value = canvas_rtl.elide(value, lambda part: self.measure(part, size), width)
        shown = canvas_rtl.visual(value)
        blf.size(self.font, size * self.s)
        blf.color(self.font, *color)
        with canvas_rtl.upright(x, self.measure(shown, size) if canvas_rtl.mirrored() else 0.0) as left:
            blf.position(self.font, left, y, 0)
            blf.draw(self.font, shown)

    def picture(self, texture, x, y, width, height):
        """A thumbnail or preview: never mirrored, at its (mirrored) place in the layout."""
        import gpu
        from gpu_extras.presets import draw_texture_2d
        from . import canvas_rtl
        gpu.state.blend_set('ALPHA')
        with canvas_rtl.upright(x, width) as left:
            draw_texture_2d(texture, (left, y), width, height)

    @contextlib.contextmanager
    def clip(self, state, rect):
        """``with paint.clip(state, rect):`` scissored to ``rect`` (region pixels of the layout), mirrored like the
        drawing around it; after it, however its draw ends, the scissor is the caller's again (``scissor_rect``: no
        rectangle left behind to read as a clip to a later field, Markup's on this 3D view) and the shapes after it
        count whole again. A region draws into its own frame-buffer (``wm_subwindow.cc``: the scissor is the draw rect
        less the region's origin), so the scissor is region-local: offset by the region's place in the window, it cut
        thumbnails away in any 3D view not at the window's corner (the review of bcf643173f3)."""
        from . import canvas_rtl
        before = self.clipped
        try:
            with scissor_rect.clip(*canvas_rtl.scissor(*rect)) as clipping:
                # What shows, in the layout (cut to any clip around it, empty when nothing does): the shapes drawn
                # here count only there (``drawn``, which the preview-preparing note avoids).
                self.clipped = canvas_rtl.drawn(clipping.rect)
                yield
        finally:
            self.clipped = before

    def magnifier(self, x, y, color):
        s = self.s
        for i in range(20):
            a, b = math.radians(i * 18), math.radians((i + 1) * 18)
            self.canvas.stroke(x + 5 * s * math.cos(a), y + 5 * s * math.sin(a), x + 5 * s * math.cos(b),
                               y + 5 * s * math.sin(b), color, 1.5 * s)
        self.canvas.stroke(x + 3.6 * s, y - 3.6 * s, x + 8 * s, y - 8 * s, color, 1.7 * s)


def hit(state, rect, action, value=None):
    state["hits"].append((rect, action, value))


def draw_pill(paint, state, rect, focused, count):
    s = paint.s
    hovered = state.get("hover") == ("pill", None)
    paint.shape((rect[0], rect[1] - 2 * s, rect[2], rect[3]), SHADOW, rect[3] / 2)
    paint.shape(rect, kit.FOCUS if focused else kit.LINE, rect[3] / 2)
    paint.shape((rect[0] + s, rect[1] + s, rect[2] - 2 * s, rect[3] - 2 * s), kit.PANEL_HOVER if hovered else kit.PANEL,
                rect[3] / 2 - s)
    paint.magnifier(rect[0] + 20 * s, rect[1] + rect[3] / 2 + 1 * s, kit.TEXT if focused else kit.MUTED)
    x, baseline = rect[0] + 36 * s, rect[1] + rect[3] / 2 - 4.5 * s
    query = state.get("query", "")
    room = rect[2] - 50 * s
    if query:
        paint.text(query, x, baseline, 13, kit.TEXT, room)
    else:
        hint = iface_("Search the library") if not focused else iface_("Try “studio HDRI”, “oak chair”, “brick”")
        paint.text(hint, x, baseline, 13, kit.MUTED, room)
    if focused:   # The caret follows the text's reading direction, also in a mirrored draw (canvas_rtl.caret_offset).
        from . import canvas_rtl
        before = paint.measure(query[:state.get("caret", len(query))], 13)
        caret_x = x + min(room, canvas_rtl.caret_offset(query, before, min(room, paint.measure(query, 13))))
        paint.shape((caret_x + 1 * s, rect[1] + 9 * s, 1.5 * s, rect[3] - 18 * s), kit.TEAL)
        if count is not None and query:
            label = iface_("{count} found", count="{:,}".format(count))
            paint.text(label, rect[0] + rect[2] - 16 * s - paint.measure(label, 11), baseline + 1 * s, 11, kit.MUTED)
    hit(state, rect, "pill")


def draw_frame(paint, panel):
    s = paint.s
    paint.shape((panel[0], panel[1] - 3 * s, panel[2], panel[3]), SHADOW, 14 * s)
    paint.shape(panel, kit.LINE, 14 * s)
    paint.shape((panel[0] + s, panel[1] + s, panel[2] - 2 * s, panel[3] - 2 * s), kit.CARD, 13 * s)


def draw_panel(paint, state, rects, library, results, total, status=None):
    import gpu
    s = paint.s
    panel = rects["panel"]
    draw_frame(paint, rects["panel"])
    _chips(paint, state, rects["chips"])
    grid = rects["grid"]
    credits_w = paint.measure(iface_("Credits"), 11) + 22 * s
    extra = 15 * s if footer_rows(paint, state, rects["footer"], library, status) else library_overlay_footer.extra(
        paint, state, rects["footer"], library, PAD, credits_w)   # The hint's second line, or the item's licence rows.
    if extra:
        footer = rects["footer"]
        rects["footer"] = state["rects"]["footer"] = (footer[0], footer[1], footer[2], footer[3] + extra)
        grid = (grid[0], grid[1] + extra, grid[2], max(0.0, grid[3] - extra))
        state["rects"]["grid"] = grid
    if active_kind(state) and library.catalog is not None:
        used = _categories(paint, state, rects["chips"], library.catalog.categories(active_kind(state)))
        grid = (grid[0], grid[1], grid[2], max(0.0, grid[3] - used))
        state["rects"]["grid"] = grid
    loading = library.status == "loading" or (library.catalog is None and library.status == "idle")
    if library.catalog is None or not results:
        if loading:
            message = iface_("Loading the library…")
        elif library.catalog is None:   # Its certificate, when that was the failure: the network is fine then.
            message = (iface_(UNTRUSTED_LINE) if isinstance(library.error, library_fetch.Untrusted) else
                       iface_("The library is offline. Check your network and try again."))
            retry = (grid[0] + grid[2] / 2 - 50 * s, grid[1] + grid[3] / 2 - 46 * s, 100 * s, 30 * s)
            _button(paint, state, retry, iface_("Try again"), "retry")
        else:
            message = iface_("No matches. Try fewer or different words.")
        width = paint.measure(message, 13)
        paint.text(message, grid[0] + max(0, (grid[2] - width) / 2), grid[1] + grid[3] / 2, 13, kit.MUTED, grid[2])
    else:
        with paint.clip(state, grid):
            selected = state.get("selected")
            for index, rect in tile_rects(grid, len(results), state.get("scroll", 0.0), s):
                item = results[index]
                hovered = state.get("hover") == ("tile", item["id"])
                chosen = selected == item["id"]
                image = (rect[0], rect[1] + TITLE_H * s, rect[2], rect[3] - TITLE_H * s)
                paint.shape(image, kit.FOCUS if chosen else kit.LINE_HOVER if hovered else kit.LINE, 9 * s)
                inner = (image[0] + 2 * s, image[1] + 2 * s, image[2] - 4 * s, image[3] - 4 * s) if chosen else \
                    (image[0] + s, image[1] + s, image[2] - 2 * s, image[3] - 2 * s)
                paint.shape(inner, kit.PANEL_HOVER if hovered else kit.PANEL, 8 * s)
                texture = library.texture(item)
                if texture is not None:
                    tw, th = texture.width, texture.height
                    fit = min(inner[2] / tw, inner[3] / th)
                    w, h = tw * fit, th * fit
                    paint.picture(texture, inner[0] + (inner[2] - w) / 2, inner[1] + (inner[3] - h) / 2, w, h)
                badge = ("Fab · " + (iface_("Free") if item.get("price") == "Free" else item["price"]) if item.get("price")
                         else "Fab") if item.get("source") == "fab" else iface_(KIND_NAMES[item["kind"]])   # i18n: Fab is a name.
                bw = paint.measure(badge, 9) + 10 * s
                paint.shape((inner[0] + 5 * s, inner[1] + inner[3] - 21 * s, bw, 16 * s), kit.SCRIM, 5 * s)
                paint.text(badge, inner[0] + 10 * s, inner[1] + inner[3] - 17 * s, 9, kit.TIP_TEXT)
                paint.text(item["title"], rect[0] + 2 * s, rect[1] + 10 * s, 11, kit.TEXT if chosen else kit.MUTED,
                           rect[2] - 4 * s)
                hit(state, (rect[0], max(rect[1], grid[1]), rect[2], min(rect[1] + rect[3], grid[1] + grid[3]) - max(rect[1], grid[1])),
                    "tile", item["id"])
    _footer(paint, state, rects["footer"], library, total, status)


def _chips(paint, state, rect):
    s = paint.s
    x = rect[0]
    for kind, label in kind_chips(state.get("lock")):
        text = iface_(label)
        width = paint.measure(text, 11) + 22 * s
        active = active_kind(state) == kind
        chip = (x, rect[1], width, rect[3])
        hovered = state.get("hover") == ("kind", kind)
        paint.shape(chip, kit.TEAL_SOFT if active else kit.PANEL_HOVER if hovered else kit.PANEL, rect[3] / 2)
        paint.text(text, x + 11 * s, rect[1] + rect[3] / 2 - 4 * s, 11, kit.TEXT if active else kit.MUTED)
        hit(state, chip, "kind", kind)
        x += width + 6 * s
    label = iface_("Close") if state.get("mode") == "browse" else iface_("Browse")
    width = paint.measure(label, 11) + 22 * s
    if x + width <= rect[0] + rect[2]:
        _button(paint, state, (rect[0] + rect[2] - width, rect[1], width, rect[3]), label, "browse")


def _categories(paint, state, chips, counts):
    """The kind's categories as chips under the kind chips, wrapped onto rows; returns the height they take."""
    s = paint.s
    kind = active_kind(state)
    entries = [(None, iface_(ALL_OF[kind]))] + [(c, iface_(CATEGORY_LABELS[kind][c])) for c, _n in counts]
    height, gap = 24 * s, 6 * s
    x, y, rows = chips[0], chips[1] - gap - height, 1
    for category, text in entries:
        width = paint.measure(text, 10) + 18 * s
        if x + width > chips[0] + chips[2] and x > chips[0]:
            x, y, rows = chips[0], y - gap - height, rows + 1
        chip = (x, y, width, height)
        active = state.get("category") == category
        hovered = state.get("hover") == ("category", category)
        paint.shape(chip, kit.TEAL_SOFT if active else kit.PANEL_HOVER if hovered else kit.CARD, height / 2)
        paint.shape((chip[0] + s, chip[1] + s, chip[2] - 2 * s, chip[3] - 2 * s),
                    kit.TEAL_SOFT if active else kit.PANEL_HOVER if hovered else kit.PANEL, height / 2 - s)
        paint.text(text, x + 9 * s, y + height / 2 - 3.5 * s, 10, kit.TEXT if active else kit.MUTED)
        hit(state, chip, "category", category)
        x += width + gap
    return rows * (height + gap)


def _button(paint, state, rect, label, action, value=None):
    s = paint.s
    hovered = state.get("hover") == (action, value)
    paint.shape(rect, kit.LINE_HOVER if hovered else kit.LINE, rect[3] / 2)
    paint.shape((rect[0] + s, rect[1] + s, rect[2] - 2 * s, rect[3] - 2 * s), kit.PANEL_HOVER if hovered else kit.PANEL,
                rect[3] / 2 - s)
    paint.text(label, rect[0] + (rect[2] - paint.measure(label, 11)) / 2, rect[1] + rect[3] / 2 - 4 * s, 11, kit.TEXT)
    hit(state, rect, action, value)


def _hint(library):
    count = library.catalog and len(library.catalog.items)
    return iface_("{count} free assets. Drag one into the scene, or double-click to add it.",
                  count="{:,}".format(count)) if count else iface_("Free models, materials and HDRIs")


def footer_rows(paint, state, rect, library, status=None):
    """The footer's hint as it is drawn: one row, or two where one doesn't fit its width (``canvas_rtl.rows``, in
    reading order); a selected item or a status shows other things on one row each."""
    from . import canvas_rtl
    if status or library_overlay_footer.subject(state, library) is not None:
        return None
    s = paint.s
    credits = paint.measure(iface_("Credits"), 11) + 22 * s
    width = rect[2] - 2 * PAD * s - credits - 8 * s
    rows = canvas_rtl.rows(_hint(library), lambda part: paint.measure(part, 11), width)
    return rows[:2] if len(rows) > 1 else None


def _footer(paint, state, rect, library, total, status=None):
    """``status``: ``(fraction, label)`` of a download or a notice, shown in place of the footer's text (beside
    Credits) so it never covers the chips or the grid; with an item selected, in its title's row, its licence below."""
    s, state["disclosed"] = paint.s, None   # Set again only by a pass that draws the selected item's licence whole.
    paint.shape((rect[0] + PAD * s, rect[1] + rect[3] - s, rect[2] - 2 * PAD * s, s), kit.LINE)
    item = library_overlay_footer.subject(state, library)   # The selected item, else Return's: the first result.
    x, top = rect[0] + PAD * s, rect[1] + rect[3] - 20 * s
    right = rect[0] + rect[2] - PAD * s
    credits = iface_("Credits")
    cw = paint.measure(credits, 11) + 22 * s
    _button(paint, state, (right - cw, rect[1] + (rect[3] - 26 * s) / 2, cw, 26 * s), credits, "credits")
    right -= cw + 8 * s
    if status and item is None:
        draw_progress(paint, (x, rect[1] + (rect[3] - 24 * s) / 2, right - x, 24 * s), *status)
        return
    if item is None:
        paint.text(iface_("Angelo Library, powered by ToonLab"), x, top, 12, kit.TEXT, right - x)
        rows = footer_rows(paint, state, rect, library, status)
        if rows:   # Two lines in a narrow window; each row is already visual (canvas_rtl.rows).
            for index, row in enumerate(rows):
                paint.text(row, x, top - (18 + 15 * index) * s, 11, kit.MUTED, right - x)
            return
        paint.text(_hint(library), x, top - 18 * s, 11, kit.MUTED, right - x)
        return
    library_overlay_footer.draw(paint, state, rect, library, status, x, top, right, PAD, cw, hit, draw_progress)


def progress_rect(pill, scale):
    """Where a download or notice shows when only the pill is open: just under it."""
    return (pill[0], pill[1] - 30 * scale, pill[2], 24 * scale)


def draw_progress(paint, rect, fraction, label):
    """A labelled progress bar filling ``rect`` (24 px high)."""
    s = paint.s
    paint.shape(rect, kit.SCRIM, 8 * s)
    paint.shape((rect[0] + 8 * s, rect[1] + 3 * s, (rect[2] - 16 * s) * max(0.02, min(1.0, fraction)), 3 * s), kit.PICTURE_ACCENT, 1.5 * s)
    paint.text(label, rect[0] + 8 * s, rect[1] + 9 * s, 10, kit.TIP_TEXT, rect[2] - 16 * s)


def draw_ghost(paint, x, y, texture, title, licence=None, bounds=None, covers=()):   # bounds: (x0, y0, x1, y1).
    """What follows the pointer during a drag: the thumbnail and the title (``x`` in the layout's, maybe mirrored, pixels).
    It moves every frame, so it is not part of what the frame keeps covered (``Painter.drawn``): the preview note would
    jump with it. ``licence``: drawn whole under the title, the ghost kept inside ``bounds`` (the region's width and
    height) so every row shows; returns whether it did (a drop adds the item only then: disclosure_gate)."""
    s = paint.s
    mark = len(paint.drawn)
    size = 72 * s
    text_w = min(220 * s, bounds[2] - bounds[0] - 8 * s) if bounds is not None else 220 * s   # A narrow view wraps it.
    rows = disclosure_gate.rows(licence, lambda part: paint.measure(part, 10), text_w) if licence else None
    box = (x + 12 * s, y - size - 12 * s, size, size)
    lowest = (34 + 13 * (len(rows or [None]) - 1)) * s
    if bounds is not None:   # Its lowest licence row and its right edge stay inside the visible span.
        box = (max(bounds[0] + 4 * s, min(box[0], bounds[2] - text_w - 4 * s)), max(box[1], bounds[1] + lowest), size, size)
    if not disclosure_gate.clear_of((box[0], box[1] - lowest, text_w, size + lowest), covers):
        box = (box[0], y + 12 * s + lowest, size, size)   # Over a HUD below the pointer: above it, licence and all.
    paint.shape((box[0], box[1] - 2 * s, box[2], box[3]), SHADOW, 9 * s)
    paint.shape(box, kit.TEAL, 9 * s)
    paint.shape((box[0] + 2 * s, box[1] + 2 * s, box[2] - 4 * s, box[3] - 4 * s), kit.PANEL, 8 * s)
    if texture is not None:
        fit = min((size - 6 * s) / texture.width, (size - 6 * s) / texture.height)
        w, h = texture.width * fit, texture.height * fit
        paint.picture(texture, box[0] + (size - w) / 2, box[1] + (size - h) / 2, w, h)
    label_w = max(size, disclosure_gate.wide([title] + list(rows or ()), lambda part: paint.measure(part, 11), text_w))
    pad = 6 * s
    paint.shape((box[0] - pad, box[1] - lowest - 2 * s, min(text_w, label_w) + 2 * pad, lowest), kit.OVERLAY_FILL, 6 * s)
    paint.text(title, box[0], box[1] - 16 * s, 11, kit.OVERLAY_TEXT, text_w)
    for index, row in enumerate(rows or ()):   # A drop adds it: its licence travels with it, whole.
        paint.text(row, box[0], box[1] - (30 + 13 * index) * s, 10, kit.OVERLAY_MUTED)
    del paint.drawn[mark:]
    low = box[1] - lowest   # Its extent: picture, title and licence rows as drawn, clear of every region over the view.
    drawn_w = label_w
    whole = rows is not None and disclosure_gate.clear_of((box[0], low, drawn_w, size + lowest), covers) and (
        bounds is None or (bounds[0] <= box[0] and box[0] + text_w <= bounds[2] + 0.5 and box[1] + size <= bounds[3] + 0.5))
    return (box[0], low, drawn_w, box[1] + size - low) if whole else None
