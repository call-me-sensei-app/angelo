# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The composer's + menu: Angelo's main navigation (attach a file, open Media Studio or a Generation Flow, choose a
tool Angelo performs before the agent starts, and whatever else registers in ``chat_destinations``).

Drawn on the chat canvas as the chat's popover kind ``"add"`` (``chat_view`` owns opening, closing, outside clicks and
the Esc that closes it): the launcher, placed by ``chat_add_layout``, drawn by ``chat_add_draw``, its view and keys in
``chat_add_nav`` (1.0.8). This module keeps what the + menu shares with Angelo's Flows popup (``flow_menu``) and the
flow start page: the tiles (``draw_glyph``), a list row (``draw_row``, ``draw_rows``), why lines that wrap before they
are elided, and the list's arrow keys. Strings are translated here, at display time.
"""

import math

from . import chat_add_layout, chat_band_overflow, scissor_rect, ui_tokens
from .ui_text import iface_

HEIGHTS = {"section": 28, "note": 22, "toggle": 36, "row": 46, "group": 46}
LINE = 14   # A why line too long for one line wraps to a second, and its row grows by this much.
INDENT = 14   # A row inside a group, in a list that shows the group's header above it.
TEXT_X = 50   # A row's title column, beside its tile; a row with no glyph (a template, a flow) keeps the column, no tile.
BARE_TEXT_X = 12   # The title column of a row in a list too narrow for a word beside its picture (wrap_subtitles).
ACTIONABLE = ("row", "toggle", "group")
# The composer controls a narrow chat folds into the menu (chat_destinations.folded_rows), drawn with their own icons.
COMPOSER_ICONS = {"composer_approval": "approval", "composer_voice": "mic", "composer_model": "model",
                  "composer_send": "arrow"}   # The model's spark, as on its chip (a bare chevron read as expand).
TOKEN_NAMES = {"TILE_FILL": "HIGHLIGHT"}   # The + tile's fill, by its old name (base_mesh_thumbs reads it).
__getattr__ = ui_tokens.forward(TOKEN_NAMES, __name__)


def opening():
    """A glyph's cut-out (the inside of a ring, a link's opening): the tile's own colour, TEAL_SOFT over the menu,
    made opaque. TEAL_SOFT is translucent, so drawn over a teal rim it left the rim solid (a filled disc, a flat
    block). Read as it draws, in the theme's variant."""
    return ui_tokens.over(ui_tokens.TEAL_SOFT, ui_tokens.MENU)


def _label(value):
    if not value:
        return ""
    return iface_(value[0], **value[1]) if isinstance(value, tuple) else iface_(value)


def _shown(row, key):
    """A row's label or subtitle as drawn: a label that is a name (an asset's, a flow's: ``translate`` False) as it
    is; everything else translated."""
    value = row.get(key, "")
    if key == "subtitle" and row.get("shown_subtitle"):   # Already as shown (a search result's place and why).
        return value
    return value if key == "label" and row.get("translate") is False else _label(value)


def draw_glyph(view, glyph, tx, ty):
    """A row's 32 px tile: attach (+), base_mesh (a head on shoulders), studio (a framed spark), flow (three linked
    nodes), new (+ in teal), web (a globe), region (a frame with a teal quarter), link (two chain links), apps (a
    plug), video (a film frame around a play mark), library (a magnifier over tiles), bake_maps (a 2 x 2 grid of
    maps), tension (a spring), feedback (a speech bubble), select (a dashed marquee), goal (a target), plan (a
    checklist), scatter (three trees), look (a lens), bevel (a rounded corner), detail (a block set into an arc),
    shape_cut (a block with a bite), uv_layout (packed islands),
    retopology (a quad grid), splat_mesh (splats to a triangle), collision_hulls (a U in three convex pieces),
    rig_check (a figure and a check), hand (a hand), decal (a sticker on a curve), helpers (a wheel), pixel_art (a sprite of
    square texels), layers (three stacked sheets), more (three dots), a folded composer control (its toolbar icon,
    COMPOSER_ICONS); scene_glyphs draws sky, light_place, light_list, autofocus and decal; plus_glyphs draws markup, photo_3d, workflow,
    web_preview, folder, rules, bug and idea; anything else a dot. Shapes and strokes only: no icon font, nothing
    mirrored."""
    from . import plus_glyphs, render_glyphs, scene_glyphs, w3_card_glyphs
    if render_glyphs.draw_tile(view, glyph, tx, ty) or w3_card_glyphs.draw_tile(view, glyph, tx, ty):
        return
    if scene_glyphs.draw_tile(view, glyph, tx, ty):   # Sky and Sun, the light tools, Autofocus, Decals.
        return
    if plus_glyphs.draw_tile(view, glyph, tx, ty):   # Drawn at both sizes: the bar's and footer's marks too.
        return
    if glyph == "add":   # New Flow: a 16 px ADD glyph, no tile (studio_entry_points.rst, section 2).
        view.stroke(tx + 9, ty + 16, tx + 23, ty + 16, ui_tokens.TEAL, 1.8)
        view.stroke(tx + 16, ty + 9, tx + 16, ty + 23, ui_tokens.TEAL, 1.8)
        return
    if glyph == "attach":
        view.shape(tx, ty, 32, 32, ui_tokens.HIGHLIGHT, 8)
        view.icon("plus", tx + 16, ty + 16, ui_tokens.TEXT)
        return
    if glyph in COMPOSER_ICONS:   # A composer control folded into the menu: its toolbar icon on a plain tile.
        view.shape(tx, ty, 32, 32, ui_tokens.HIGHLIGHT, 8)
        view.icon(COMPOSER_ICONS[glyph], tx + 16, ty + 16, ui_tokens.TEXT)
        return
    view.shape(tx, ty, 32, 32, ui_tokens.TEAL_SOFT, 8)
    teal = ui_tokens.TEAL
    if glyph == "base_mesh":
        view.shape(tx + 11, ty + 13, 10, 12, teal, 5)
        view.shape(tx + 7, ty + 5, 18, 7, teal, 3)
    elif glyph == "studio":
        for a, b in (((8, 8), (24, 8)), ((24, 8), (24, 21)), ((24, 21), (8, 21)), ((8, 21), (8, 8))):
            view.stroke(tx + a[0], ty + a[1], tx + b[0], ty + b[1], teal, 1.6)
        for dx, dy in ((0, 5), (5, 0), (0, -5), (-5, 0)):
            view.stroke(tx + 22, ty + 22, tx + 22 + dx, ty + 22 + dy, teal, 1.8)
    elif glyph in {"flow", "new"}:
        for (ax, ay), (bx, by) in (((10, 16), (22, 22)), ((10, 16), (22, 10))):
            view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.4)
        for cx, cy in ((10, 16), (22, 22), (22, 10)):
            view.shape(tx + cx - 3.5, ty + cy - 3.5, 7, 7, teal, 2)
        if glyph == "new":
            view.shape(tx + 20, ty + 1, 11, 11, ui_tokens.INK, 5.5)
            view.icon("plus", tx + 25.5, ty + 6.5, teal)
    elif glyph == "goal":   # A target: two rings and a centre.
        view.shape(tx + 7, ty + 7, 18, 18, teal, 9)
        view.shape(tx + 8.8, ty + 8.8, 14.4, 14.4, opening(), 7.2)
        view.shape(tx + 11, ty + 11, 10, 10, teal, 5)
        view.shape(tx + 12.6, ty + 12.6, 6.8, 6.8, opening(), 3.4)
        view.shape(tx + 14.5, ty + 14.5, 3, 3, teal, 1.5)
    elif glyph == "plan":   # Plan first: a short checklist, as its chip's.
        for row in range(3):
            view.shape(tx + 8, ty + 9 + row * 6, 4, 4, teal, 2)
            view.shape(tx + 15, ty + 10 + row * 6, 10, 2, teal, 1)
    elif glyph == "web":
        view.shape(tx + 7, ty + 7, 18, 18, teal, 9)
        view.shape(tx + 8.6, ty + 8.6, 14.8, 14.8, opening(), 7.4)
        view.stroke(tx + 8, ty + 16, tx + 24, ty + 16, teal, 1.4)
        for (ax, ay), (bx, by) in (((16, 8), (12.5, 16)), ((12.5, 16), (16, 24)), ((16, 8), (19.5, 16)),
                                   ((19.5, 16), (16, 24))):
            view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.3)
    elif glyph == "video":   # A film frame (two sprocket rows) around a play triangle, drawn in strokes.
        for a, b in (((7, 9), (25, 9)), ((25, 9), (25, 23)), ((25, 23), (7, 23)), ((7, 23), (7, 9))):
            view.stroke(tx + a[0], ty + a[1], tx + b[0], ty + b[1], teal, 1.6)
        for x in (10, 14, 18, 22):
            view.shape(tx + x - 1, ty + 5, 2, 2, teal, 1)
            view.shape(tx + x - 1, ty + 25, 2, 2, teal, 1)
        for (ax, ay), (bx, by) in (((13.5, 12), (13.5, 20)), ((13.5, 12), (20, 16)), ((13.5, 20), (20, 16))):
            view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.6)
    elif glyph == "library":   # A magnifier over a shelf of tiles: the Angelo Library.
        for dx in (7, 14, 21):
            view.shape(tx + dx - 2, ty + 6, 6, 6, teal, 1.5)
        for i in range(16):
            a, b = math.radians(i * 22.5), math.radians((i + 1) * 22.5)
            view.stroke(tx + 15 + 5.5 * math.cos(a), ty + 20 + 5.5 * math.sin(a), tx + 15 + 5.5 * math.cos(b),
                        ty + 20 + 5.5 * math.sin(b), teal, 1.5)
        view.stroke(tx + 19, ty + 16, tx + 24, ty + 11, teal, 1.7)
    elif glyph == "bake_maps":   # A texture set: four maps in a 2 x 2 grid, one of them solid.
        for n, (dx, dy) in enumerate(((7, 7), (17, 7), (7, 17), (17, 17))):
            view.shape(tx + dx, ty + dy, 8, 8, teal, 2)
            if n:
                view.shape(tx + dx + 1.6, ty + dy + 1.6, 4.8, 4.8, opening(), 1.2)
    elif glyph == "region":   # A frame with one teal quarter: a region of the render rendered again.
        for (ax, ay), (bx, by) in (((8, 8), (24, 8)), ((24, 8), (24, 24)), ((24, 24), (8, 24)), ((8, 24), (8, 8))):
            view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.4)
        view.shape(tx + 16, ty + 16, 8, 8, teal, 1.5)
    elif glyph == "motion":   # A figure mid-stride with speed lines behind it: Motion from Words (motion_card).
        view.shape(tx + 17, ty + 22, 4.4, 4.4, teal, 2.2)
        for (ax, ay), (bx, by) in (((18.6, 21), (16.6, 14)), ((16.6, 14), (20.5, 7.5)), ((16.6, 14), (12.8, 8.2)),
                                   ((18, 19), (22.4, 15.6)), ((18, 19), (13.8, 16.8))):
            view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.8)
        for x0, x1, y in ((5, 10, 18), (6, 11, 14), (5, 9, 10)):
            view.stroke(tx + x0, ty + y, tx + x1, ty + y, teal, 1.4)
    elif glyph == "skeleton":   # A figure of joints and bones: the rig check for game engines.
        from .skeleton_menu import draw_glyph as skeleton
        skeleton(view, tx, ty, 32, teal)
    elif glyph == "engine_export":   # A crate with an arrow leaving it: the export for a game engine.
        from .engine_export_menu import draw_glyph as engine_export
        engine_export(view, tx, ty, 32, teal)
    elif glyph == "learn":   # An open book, two pages at the spine with their lines: Learn.
        for x in (6, 16.8):
            view.shape(tx + x, ty + 9, 9.2, 14, teal, 2)
        for x in (8, 18.8):
            for y in (13, 16.5, 20):
                view.shape(tx + x, ty + y, 5.2, 1.4, opening(), 0.7)
    elif glyph == "tension":   # A spring, tight (compressed) on the left and open (stretched) on the right.
        xs = (6, 8, 10, 12.5, 15.5, 19.5, 26)
        points = [(x, 11 if index % 2 else 21) for index, x in enumerate(xs)]
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.5)
    elif glyph == "link":   # Two chain links: the Godot live link (rims first, then both openings).
        for dx, dy in ((-4, 2.5), (4, -2.5)):
            view.shape(tx + 16 + dx - 6.5, ty + 16 + dy - 4, 13, 8, teal, 4)
        for dx, dy in ((-4, 2.5), (4, -2.5)):
            view.shape(tx + 16 + dx - 4, ty + 16 + dy - 1.6, 8, 3.2, opening(), 1.6)
    elif glyph == "apps":   # A plug, prongs up and its cable down: Apps and settings (connecting other apps).
        view.shape(tx + 10.5, ty + 19, 3, 7, teal, 1.5)
        view.shape(tx + 18.5, ty + 19, 3, 7, teal, 1.5)
        view.shape(tx + 8, ty + 11, 16, 9, teal, 3)
        view.stroke(tx + 16, ty + 11, tx + 16, ty + 5, teal, 2)
    elif glyph == "feedback":   # A speech bubble with its tail at the lower left: Report a bug, Request a feature.
        view.shape(tx + 6, ty + 10, 20, 15, teal, 5)
        view.shape(tx + 7.6, ty + 11.6, 16.8, 11.8, opening(), 3.6)
        for (ax, ay), (bx, by) in (((10, 11), (8, 6)), ((8, 6), (15, 11))):
            view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.5)
        for x in (11.5, 16, 20.5):
            view.shape(tx + x - 1.2, ty + 16.3, 2.4, 2.4, teal, 1.2)
    elif glyph == "select":   # A dashed marquee around a solid square: selection that reaches what is hidden.
        for start in range(8, 24, 4):
            for (ax, ay), (bx, by) in (((start, 8), (start + 2, 8)), ((start, 24), (start + 2, 24)),
                                       ((8, start), (8, start + 2)), ((24, start), (24, start + 2))):
                view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.4)
        view.shape(tx + 12.5, ty + 12.5, 7, 7, teal, 1.5)
    elif glyph == "scatter":   # Three trees of different sizes on the ground, apart from each other: Scatter.
        view.stroke(tx + 5, ty + 8, tx + 27, ty + 8, teal, 1.5)
        for x, top, radius in ((9.5, 15, 3), (16.5, 19.5, 4.5), (23.5, 16, 3.5)):
            view.stroke(tx + x, ty + 8, tx + x, ty + top - radius, teal, 1.5)
            view.shape(tx + x - radius, ty + top - radius, radius * 2, radius * 2, teal, radius)
    elif glyph == "bevel":   # A corner rounded off, the sharp corner it replaced a dot: Edit Bevels.
        view.stroke(tx + 8, ty + 25, tx + 8, ty + 16, teal, 1.8)
        for step in range(8):
            a0, a1 = math.pi * (1.0 + 0.5 * step / 8), math.pi * (1.0 + 0.5 * (step + 1) / 8)
            view.stroke(tx + 17 + 9 * math.cos(a0), ty + 16 + 9 * math.sin(a0), tx + 17 + 9 * math.cos(a1),
                        ty + 16 + 9 * math.sin(a1), teal, 1.8)
        view.stroke(tx + 17, ty + 7, tx + 25, ty + 7, teal, 1.8)
        view.shape(tx + 6.5, ty + 5.5, 3, 3, ui_tokens.TEXT, 1.5)
    elif glyph == "detail":   # A detail set into a curved surface: an arc with a small block standing on it.
        for step in range(10):
            a0, a1 = math.pi * (0.15 + 0.7 * step / 10), math.pi * (0.15 + 0.7 * (step + 1) / 10)
            view.stroke(tx + 16 + 14 * math.cos(a0), ty - 2 + 14 * math.sin(a0), tx + 16 + 14 * math.cos(a1),
                        ty - 2 + 14 * math.sin(a1), teal, 1.8)
        view.shape(tx + 12, ty + 12, 8, 7, teal, 2)
    elif glyph == "look":   # A lens: its rim, the glass and a highlight across it: Camera Look.
        view.shape(tx + 6, ty + 6, 20, 20, teal, 10)
        view.shape(tx + 9, ty + 9, 14, 14, opening(), 7)
        view.shape(tx + 12, ty + 12, 8, 8, teal, 4)
        view.stroke(tx + 11, ty + 20, tx + 15, ty + 23, ui_tokens.TEXT, 1.4)
    elif glyph == "shape_cut":   # A block with a round cut at its corner, the cutter's ring in it: Shape Cut. The cut
        view.shape(tx + 5, ty + 5, 22, 22, teal, 3)   # stays inside the block (2.2.0: half of it lay on the tile and
        view.shape(tx + 15, ty + 15, 12, 12, opening(), 6)   # drew nothing; qa_plus_menu.invisible).
        for step in range(20):
            a0, a1 = math.tau * step / 20, math.tau * (step + 1) / 20
            view.stroke(tx + 21 + 3.8 * math.cos(a0), ty + 21 + 3.8 * math.sin(a0), tx + 21 + 3.8 * math.cos(a1),
                        ty + 21 + 3.8 * math.sin(a1), teal, 1.4)
    elif glyph == "uv_layout":   # Islands packed in a square, one of each size: UV Layout.
        for (ax, ay), (bx, by) in (((6, 6), (26, 6)), ((26, 6), (26, 26)), ((26, 26), (6, 26)), ((6, 26), (6, 6))):
            view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.4)
        for x, y, w, h in ((8.5, 8.5, 9, 6), (19.5, 8.5, 4.5, 9.5), (8.5, 16.5, 9, 7), (19.5, 19.5, 4.5, 4.5)):
            view.shape(tx + x, ty + y, w, h, teal, 1.2)
    elif glyph == "uv_inspect":   # Two islands in a tile overlapping, their overlap filled: UV Inspection.
        for (ax, ay), (bx, by) in (((6, 6), (26, 6)), ((26, 6), (26, 26)), ((26, 26), (6, 26)), ((6, 26), (6, 6))):
            view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.4)
        for x, y in ((9, 9), (15, 15)):
            for (ax, ay), (bx, by) in (((0, 0), (8, 0)), ((8, 0), (8, 8)), ((8, 8), (0, 8)), ((0, 8), (0, 0))):
                view.stroke(tx + x + ax, ty + y + ay, tx + x + bx, ty + y + by, teal, 1.2)
        view.shape(tx + 15, ty + 15, 2, 2, ui_tokens.TEXT, 0.5)
    elif glyph == "retopology":   # A clean quad grid with one quad filled: even, flowing quads.
        view.shape(tx + 16.7, ty + 16.7, 6.6, 6.6, teal, 1)
        for k in (8, 16, 24):
            view.stroke(tx + 8, ty + k, tx + 24, ty + k, teal, 1.4)
            view.stroke(tx + k, ty + 8, tx + k, ty + 24, teal, 1.4)
    elif glyph == "detail_kit":   # Two raised panels joined by a hanging cable.
        for x in (6, 18):
            view.shape(tx + x, ty + 13, 8, 11, teal, 2)
            view.shape(tx + x + 2, ty + 18, 4, 3, opening(), 1)
        cable = ((10, 14), (12, 9), (16, 7), (20, 9), (22, 14))
        for (ax, ay), (bx, by) in zip(cable, cable[1:]):
            view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.6)
    elif glyph == "splat_mesh":   # Soft splats on the left become a triangle on the right: Splats to mesh.
        for x, y, r in ((9, 20, 3.6), (12.5, 12, 2.8), (6.5, 12.5, 1.8)):
            view.shape(tx + x - r, ty + y - r, 2 * r, 2 * r, teal, r)
        for (ax, ay), (bx, by) in (((17, 9), (27, 9)), ((27, 9), (22, 23)), ((22, 23), (17, 9))):
            view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.6)
    elif glyph == "collision_hulls":   # A U split into three convex pieces, its hollow kept open: Collision hulls.
        view.shape(tx + 7, ty + 13.5, 5, 11.5, teal, 1.5)
        view.shape(tx + 20, ty + 13.5, 5, 11.5, teal, 1.5)
        view.shape(tx + 7, ty + 7, 18, 5, teal, 1.5)
    elif glyph == "rig_check":   # The rig's figure with a check beside it: a rig checked for a game engine.
        from .skeleton_menu import draw_glyph as skeleton
        skeleton(view, tx - 0.5, ty + 3, 24, teal)
        view.stroke(tx + 18.5, ty + 10, tx + 21.5, ty + 7, teal, 2.0)
        view.stroke(tx + 21.5, ty + 7, tx + 27, ty + 13, teal, 2.0)
    elif glyph == "hand":   # A hand: the palm, four fingers and the thumb: Work on hands.
        view.shape(tx + 9.5, ty + 6, 12, 11, teal, 3)
        for x, top in ((11, 24), (14.5, 26), (18, 25), (21, 22)):
            view.stroke(tx + x, ty + 15, tx + x, ty + top, teal, 2.4)
        view.stroke(tx + 10, ty + 11, tx + 6, ty + 16, teal, 2.4)
    elif glyph == "more":   # Three dots in a row: More, the footer's links as a tile (chat_add_layout.fit).
        for dx in (8, 14.5, 21):
            view.shape(tx + dx, ty + 14, 4, 4, teal, 2)
    else:
        view.shape(tx + 12, ty + 12, 8, 8, teal, 4)


TITLE_LINE = 15   # A row title's second line, when it takes two (the + menu's pages: never cut).


def wrap_subtitles(view, rows, list_width, whole=False, max_height=None):
    """Each row's why line as drawn (``subtitle_lines``) and the row's height to hold it: a why line wraps to a second
    line before it is elided. ``whole`` (the + menu's pages and search results): nothing is cut; the title takes
    two balanced lines when it must (``title_lines``) and the why line every line it needs. In a list too narrow for
    some title's word beside its picture, the rows drop their pictures (``bare``: the title at ``BARE_TEXT_X``)."""
    from . import text_layout
    listed = [row for row in rows if row["kind"] in {"row", "group"}]
    bare = whole and any(text_layout.longest_word(_shown(row, "label"), lambda part: view.measure(part, 13))
                         > list_width - (INDENT if row.get("depth") else 0) - TEXT_X - 24 for row in listed)
    for row in rows:
        if row["kind"] in {"row", "group"}:
            row.pop("inline_identify", None)
            text_x = BARE_TEXT_X if bare else TEXT_X
            end = 24 if not bare or row["kind"] == "group" or row.get("selected") else 8
            row["text_x"], row["bare"] = text_x, bare
            avail = list_width - (INDENT if row.get("depth") else 0) - text_x - end
            text = _shown(row, "subtitle")
            if whole:   # Broken between words only; a word wider than the row shortened (text_layout.word_lines).
                measure_sub = lambda part: view.measure(part, 11.5)   # noqa: E731
                row["subtitle_lines"], row["subtitle_elided"] = text_layout.word_lines(
                    text, measure_sub, avail) if text else ([], False)
                title = _shown(row, "label")
                measure = lambda part: view.measure(part, 13)   # noqa: E731
                lines = text_layout.two_lines(title, measure, avail)
                row["title_lines"], row["elided"] = (lines, False) if lines else text_layout.word_lines(title, measure, avail)
            else:
                row["subtitle_lines"] = subtitle_lines(view, text, avail)
            extra = TITLE_LINE * max(0, len(row.get("title_lines") or [1]) - 1)
            row["height"] = HEIGHTS[row["kind"]] + LINE * max(0, len(row["subtitle_lines"]) - 1) + extra
            if whole and max_height is not None and row.get("identify") and row["height"] > max_height + 0.5:
                chat_band_overflow.compact_search_row(row, title, text, measure, measure_sub, avail, max_height, HEIGHTS[row["kind"]])


def draw_row(view, row, rect, glyphs=None):
    """A row's tile (``glyphs``, default ``draw_glyph``; none for a row without a glyph), title and why lines, and its
    chevron (a group) or check (a chosen option), inside ``rect``. Angelo's Flows popup (``flow_menu``) draws its rows
    with it too, so the two menus' rows never drift apart."""
    rx, ry, rw, rh = rect
    glyph, thumbnail = row.get("glyph", "dot"), row.get("thumbnail")
    tx = rx + row.get("text_x", TEXT_X)
    if (glyph or thumbnail) and not row.get("bare"):   # A list too narrow for a word beside it: the title alone.   # A tile is a picture: never mirrored in a right-to-left language, only placed (P7).
        from . import base_mesh_thumbs, canvas_rtl
        with canvas_rtl.upright(rx + 8, 32) as gx:
            # A row with its own picture (a base mesh's preview, SD3) shows it; else its drawn glyph.
            if not (thumbnail and base_mesh_thumbs.draw(view, thumbnail, gx, ry + (rh - 32) / 2)) and glyph:
                (glyphs or draw_glyph)(view, glyph, gx, ry + (rh - 32) / 2)
    lines, titles = row.get("subtitle_lines", []), row.get("title_lines")
    title_top, sub_top, *_ = chat_band_overflow.row_text_y(rh, len(titles) if titles else 1, len(lines), TITLE_LINE, LINE)
    if titles:   # Wrapped whole (wrap_subtitles' ``whole``): the title's lines, then the why lines under them.
        for n, line in enumerate(titles):
            view.text(line, tx, ry + title_top - TITLE_LINE * n, 13)
    else:
        view.text(view.elide(_shown(row, "label"), rx + rw - 24 - tx, 13), tx, ry + (title_top if lines else 17), 13)
    for n, line in enumerate(lines):
        view.text(line, tx, ry + sub_top - LINE * n, 11.5, ui_tokens.MUTED)
    if row["kind"] == "group":   # Open: the chevron points down at its rows; closed: it points on.
        view.icon("chevron" if row.get("open") else "next", rx + rw - 16, ry + rh / 2, ui_tokens.MUTED)
    elif row.get("selected"):   # The shared check: a symbol, so it reads the same in a mirrored (right-to-left) draw.
        from . import ui_kit
        ui_kit.check(view, rx + rw - 16, ry + rh / 2, 1.0, ui_tokens.TEAL, 1.6)


def row_height(row):
    return row.get("height") or HEIGHTS[row["kind"]]


def subtitle_lines(view, text, width):
    """A why line as drawn: one line, or two when it is longer (the second elided if it is longer still)."""
    if not text:
        return []
    lines = [(line[0] if isinstance(line, tuple) else line).rstrip() for line in view._flow_wrap(text, width, 11.5)]
    if len(lines) <= 2:
        return lines or [text]
    first = lines[0]
    rest = text[len(first):].lstrip() if text.startswith(first) else " ".join(lines[1:])
    return [first, view.elide(rest, width, 11.5)]


def actionable(rows):
    return [i for i, row in enumerate(rows) if row["kind"] in ACTIONABLE]


def draw_rows(view, state, popup, rows, rects, area, width, height, first=0, pinned=False):
    """A list's rows (a + menu group's page, its search results): sections, notes, the fit toggle and rows with their
    hover or keyboard highlight and hits, clipped to ``area``. Returns the keyboard's stops, in order: ``first`` is
    the first row's index in the whole list; a ``pinned`` row's stop has no rect (it never scrolls into view)."""
    with scissor_rect.clip(*view._scissor(*area)):   # Inside the popup's chrome; its scissor put back after.
        found, tip = _rows(view, state, popup, rows, rects, area, width, height, first, pinned)
    if tip:   # A shortened row's whole title: drawn last of all, outside every clip (chat_add_draw.draw).
        popup["tip_due"] = tip
    return found


def _rows(view, state, popup, rows, rects, area, width, height, first, pinned):
    from . import chat_add_draw
    lx, ly, lw, lh = area
    stops = popup.get("stops") or []
    cursor = popup.get("cursor") if popup.get("keyboard") else None
    pointed = tuple(stops[cursor][:2]) if cursor is not None and cursor < len(stops) else None
    found, tip = [], None
    for i, (row, rect) in enumerate(zip(rows, rects), first):
        rx, ry, rw, rh = rect
        if ry + rh <= ly or ry >= ly + lh:   # Out of view: not drawn, still a keyboard stop (the list scrolls to it).
            if row["kind"] in ACTIONABLE:
                found.append((row["action"], row["value"], i, 0, rect))
            continue
        if row.get("depth"):
            rx, rw = rx + INDENT, rw - INDENT
        kind = row["kind"]
        if kind == "section":
            view.text(view.elide(_label(row["label"]), rw - 16, 11), rx + 8, ry + 8, 11, ui_tokens.MUTED)   # As translated
            continue
        if kind == "note":
            view.text(view.elide(_label(row["label"]), rw - 16, 11.5), rx + 8, ry + 6, 11.5, ui_tokens.MUTED)
            continue
        target = (row["action"], row["value"])
        if popup.get("hover") == target or pointed == target:
            view.shape(rx, ry + 1, rw, rh - 2, ui_tokens.HIGHLIGHT, 9)
        if pointed == target:   # The keyboard's place: the shared ring.
            from . import ui_kit
            ui_kit.focus_ring(view, (rx, ry + 1, rw, rh - 2), 9, 1.0)
        if kind == "toggle":
            track = (rx + 8, ry + 9, 30, 17)
            view.shape(*track, ui_tokens.TEAL if row["on"] else ui_tokens.CONTROL_OFF, 8)
            view.shape(track[0] + (15 if row["on"] else 2), track[1] + 2, 13, 13,
                       ui_tokens.INK if row["on"] else ui_tokens.TEXT, 6)
            view.text(view.elide(_label(row["label"]), rw - 56, 12), rx + 48, ry + 13, 12)
        else:
            draw_row(view, row, (rx, ry, rw, rh))
        bottom_y, top_y = max(ly, ry), min(ly + lh, ry + rh)
        shown = not row.get("identify") or chat_add_draw.row_identified(row, (rx, ry, rw, rh), area, width, height)
        if shown:
            _hit(view, state, (rx, bottom_y, rw, top_y - bottom_y), row["action"], row["value"], width, height)
        popup.setdefault("names", {})[target] = _shown(row, "label")   # Its accessible name: the whole title.
        if shown and (row.get("elided") or row.get("subtitle_elided")) and (popup.get("hover") == target or pointed == target):
            title = _shown(row, "label")
            tip = ((rx, bottom_y, rw, top_y - bottom_y), chat_add_layout.joined(title, _shown(row, "subtitle"))
                   if row.get("subtitle_elided") else title)
        found.append((row["action"], row["value"], i, 0) if pinned else (row["action"], row["value"], i, 0, rect))
    return found, tip


def draw_scrollbar(view, popup, area):
    """The thin thumb beside a list that scrolls (``popup["layout"]["max_scroll"]``), and its fold cue: a badge on the
    edge with more beyond it, its chevron pointing that way (``chat_add_layout.fold_cue``; 2.2.0: a top level too big
    for its window scrolls, and the thumb alone did not say so)."""
    geometry = popup.get("layout") or {}
    if not geometry.get("max_scroll"):
        return
    from . import chat_add_layout
    cues = chat_add_layout.fold_cue(area, popup.get("scroll", 0), geometry["max_scroll"])
    for side, rect in cues.items() if geometry.get("cue", True) else ():   # No band kept (too little room): the thumb.
        if rect is None:
            continue
        cx, cy, cw, ch = rect
        view.shape(cx, cy, cw, ch, ui_tokens.HIGHLIGHT, ch / 2)
        mx, my, dy = cx + cw / 2, cy + ch / 2, (-4 if side == "below" else 4)
        view.stroke(mx - 5, my - dy / 2, mx, my + dy / 2, ui_tokens.TEXT, 1.6)
        view.stroke(mx, my + dy / 2, mx + 5, my - dy / 2, ui_tokens.TEXT, 1.6)
    lx, ly, lw, lh = area
    content = lh + geometry["max_scroll"]
    thumb_h = max(22, lh * lh / content)
    thumb_y = ly + lh - thumb_h - (lh - thumb_h) * popup.get("scroll", 0) / geometry["max_scroll"]
    view.shape(lx + lw + 2, thumb_y, 2, thumb_h, ui_tokens.MUTED, 1)


def _hit(view, state, rect, action, value, width, height):
    from .chat_hit_testing import clip_rect
    visible = clip_rect(rect, (0, 0, width, height))
    if visible:
        state["popup_hits"].append((visible, action, value))


def draw(view, state, controller, width, height, window_fit_target):
    """The open + menu (``chat_add_draw``); ``window_fit_target`` is the selected mesh's shown name or ''."""
    from . import chat_add_draw
    chat_add_draw.draw(view, state, controller, width, height, window_fit_target)

def dispatch(context, controller, state, action, value):
    """A click (or Return) on one of the + menu's tiles, rows, buttons or links (``chat_add_nav``)."""
    from . import chat_add_nav
    chat_add_nav.dispatch(context, controller, state, action, value)

def key(popup, event):
    """A key press in an open menu. The + menu (``kind`` "add") is the launcher's (``chat_add_nav.key``: typing
    searches, arrows move in the grid). A plain list (the Flows popup): the arrow keys move over the actionable rows;
    returns the row to activate on Return, else None."""
    if popup.get("kind") == "add":
        from . import chat_add_nav, composer_keys
        clipboard = ""
        if composer_keys.clipboard_action(event) == "paste":
            try:
                import bpy
                clipboard = bpy.context.window_manager.clipboard
            except (ImportError, AttributeError):
                pass
        from .ui_text import is_rtl
        return chat_add_nav.key(popup, event, clipboard, rtl=is_rtl())
    rows = popup.get("rows") or []
    stops = actionable(rows)
    if not stops:
        return None
    cursor = popup.get("cursor") if popup.get("cursor") in stops else None
    if event.type in {'UP_ARROW', 'DOWN_ARROW', 'HOME', 'END'}:
        if event.type == 'HOME' or (cursor is None and event.type == 'DOWN_ARROW'):
            cursor = stops[0]
        elif event.type == 'END' or cursor is None:
            cursor = stops[-1]
        else:
            index = stops.index(cursor) + (-1 if event.type == 'UP_ARROW' else 1)
            cursor = stops[max(0, min(len(stops) - 1, index))]
        popup.update(cursor=cursor, keyboard=True, hover=None, cursor_key=None)   # Its own row numbers (not chat_add_nav's).
        geometry = popup.get("layout")
        if geometry:   # Keep the cursor's row in view.
            _, ry, _, rh = geometry["rows"][cursor]
            _, ly, _, lh = geometry["list_rect"]
            if ry < ly:
                popup["scroll"] = geometry["scroll"] + (ly - ry)
            elif ry + rh > ly + lh:
                popup["scroll"] = max(0, geometry["scroll"] - (ry + rh - ly - lh))
        return None
    if event.type in {'RET', 'NUMPAD_ENTER'} and cursor is not None:
        return rows[cursor]
    return None
