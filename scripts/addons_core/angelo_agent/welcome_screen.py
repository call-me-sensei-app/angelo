# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's welcome screen, custom-drawn over the 3D view: not Blender's splash and not a stock dialog.

A banner (``assets/welcome-banner.png``, made by
``release/branding/angelo/welcome_banner.py``) carries the live title. Below
it: the two ways to work, each with a small diagram of its layout (Director is
marked as the current one), how to switch (the Director / Manual menu and the
shortcut as keycaps), demo tiles (``first_run.DEMOS``) and one primary button.

This module only lays out and draws; ``intro.py`` owns opening, input and the
saved state. Layout is measured with the chat's font and translated text, wraps
instead of truncating, and is drawn at the interface scale, never smaller: folded or scrolling when the 3D view is
small (``layout``).
Drawing touches no files and no Blender data: the banner is read outside
drawing (``BANNER_PICTURE``, a ``brand_picture.Picture``: on the GPU while a
surface shows it, its float copy dropped at the first draw).
"""

import math
import sys
from pathlib import Path

from . import brand_picture, canvas_rtl, first_run, ui_tokens as tk, welcome_fit, welcome_slides
from .ui_text import iface_, join

__getattr__ = tk.forward({
    "CARD": "CARD", "PANEL": "PANEL", "PANEL_HOVER": "PANEL_HOVER", "LINE": "LINE", "TEXT": "TEXT",
    "MUTED": "MUTED", "TEAL": "TEAL", "TEAL_SOFT": "TEAL_SOFT", "INK": "INK", "SCRIM": "SCRIM",
}, __name__)
BANNER_ASPECT = 480 / 1520
BANNER = Path(__file__).resolve().parent / "assets" / "welcome-banner.png"

# The welcome screen, the About card, the first-launch cards and the AI Providers page all draw this one picture.
BANNER_PICTURE = brand_picture.Picture(BANNER)
_shader = None


def prepare_banner():
    """Read the banner outside drawing, unless it is held (a missing or undownloaded asset: a plain banner)."""
    BANNER_PICTURE.prepare()


def banner_ready():
    """The banner can be drawn (read, or on the GPU); its surfaces draw their plain stand-in otherwise."""
    return BANNER_PICTURE.ready


def release():
    BANNER_PICTURE.release()


def shortcut_keys():
    """The Director / Manual toggle as the person has it bound now (``shortcuts.DIRECTOR`` by default), as this
    platform labels it: macOS's modifier symbols in its order, else the key names."""
    from . import shortcuts
    chord = shortcuts.bound(shortcuts.DIRECTOR[0]) or {**shortcuts.DIRECTOR[1], "name": shortcuts.DIRECTOR[1]["type"]}
    return key_caps(chord, sys.platform == "darwin")


def key_caps(chord, mac):
    """A chord's key caps: ``("⌃", "⌥", "⇧", "D")`` on macOS, ``("Ctrl", "Alt", "Shift", "D")`` elsewhere."""
    names = (("ctrl", "⌃", "Ctrl"), ("alt", "⌥", "Alt"), ("shift", "⇧", "Shift"), ("oskey", "⌘", "Win"))
    caps = [symbol if mac else word for key, symbol, word in names if chord.get(key)]
    key = chord.get("type", "")
    return tuple(caps + [key if len(key) == 1 else chord.get("name") or key])


def _text_width(view, text, size):
    from .ui_kit import measure
    return measure(view, text, size)  # As ``view.text`` draws it.


def _wrap(view, text, width, size):
    return welcome_fit.lines(view, text, width, size)


def layout(view, width, height, scale, hover=None, here="director", slide=0, fade=1.0, pressed=None, scroll=0.0,
           follow=None):
    """Every rectangle and line of the screen, in region pixels, plus clickable areas. ``here``: the mode the window
    is in ("director" or "standard"), which the screen marks *You're here*; opened from Help in Manual mode it said
    Director before 1.0.4, and offered Manual to a person already in it. ``slide`` is the slideshow's current slide,
    ``fade`` how far it has faded in, ``pressed`` the control under a held button (``welcome_slides``). ``scroll``
    and ``follow``: see ``_scrolled``.

    Drawn at the interface scale, never smaller (the person chose it to read by; the cards' rule, FR-12): as it is
    when it fits the 3D view less its ``MARGIN``; else folded, the slideshow without its picture, when that fits; else
    as it is, scrolling. 2.2.0: the screen shrank to fit, German at the default window to 0.844 of the person's scale."""
    plan = _plan(view, width, height, scale, hover, here, slide, fade, pressed)
    return _scrolled(plan, height, scroll, follow)


MARGIN = 32   # The room the welcome keeps around itself in the 3D view, at the interface scale.
EDGE = MARGIN / 2   # Pixels (times the scale) the screen keeps from the view's top and bottom when it scrolls.


def _scrolled(plan, region_h, scroll, follow):
    """The screen moved up ``scroll`` pixels when it is taller than the view even at its smallest scale (2.2.0: at
    800 x 600 Start creating sat below the view, out of reach; every Angelo surface taller than its view scrolls):
    ``plan["shift"]`` is how far ``draw`` moves it, ``plan["scroll"]`` its offset and most, ``hits`` what is in view
    (what a click reaches, each cut to the view) and ``focus_hits`` every control (what Tab walks). ``follow``, a control Tab just moved
    to, is brought whole into view."""
    s, (x, y, w, h) = plan["scale"], plan["card"]
    # In whole pixels, rounded up: the last scroll shows the bottom whole (offsets snap to the pixel grid below, so a
    # fractional most rounded down left it under the edge: 2.2.0 review, 15.63 px against 16 at 1024 x 700).
    most = float(math.ceil(max(0.0, EDGE * s - y) - 1e-6))
    offset = max(0.0, min(float(scroll or 0.0), most))
    rect = next((r for r, action, value in plan["hits"] if (action, value) == follow), None) if most else None
    if rect is not None:
        if rect[1] + offset < EDGE * s:
            offset = EDGE * s - rect[1]
        elif rect[1] + rect[3] + offset > region_h - EDGE * s:
            offset = region_h - EDGE * s - rect[1] - rect[3]
        offset = max(0.0, min(offset, most))
    offset = float(round(offset))   # Whole pixels: text stays on the pixel grid.
    hits = [((rx, ry + offset, rw, rh), action, value) for (rx, ry, rw, rh), action, value in plan["hits"]]
    shown = []   # What a click reaches: each control cut to the view, as the kit cuts one to its window.
    for (rx, ry, rw, rh), action, value in hits:
        y0, y1 = max(ry, 0.0), min(ry + rh, float(region_h))
        if y1 - y0 > 0.5:
            shown.append(((rx, y0, rw, y1 - y0), action, value))
    plan.update(shift=offset, scroll={"offset": offset, "most": most}, card=(x, y + offset, w, h), focus_hits=hits,
                hits=shown)
    if plan.get("slides"):
        sx, sy, sw, sh = plan["slides"]
        plan["slides"] = (sx, sy + offset, sw, sh)
    if plan.get("ops"):
        visible_try = next((rect for rect, action, _ in shown if action == "slide_try"), None)
        plan["ops"] = [(op[0], visible_try, op[2]) if op[0] == "slide_tip" else op
                       for op in plan["ops"] if op[0] != "slide_tip" or visible_try]
    return plan


def _plan(view, region_w, region_h, s, hover, here, slide, fade, pressed):
    start = iface_("Start creating")
    slides = welcome_slides.slides()
    headline_width = welcome_slides.headline_width(view, s, slides)
    headlines = (slides, headline_width)
    least = max(_text_width(view, start, 15 * s) + 44 * s, headline_width + 8 * s, 140 * s)
    W = min(780 * s, region_w - 2 * welcome_fit.inset(region_w, 20 * s, least, 2 * s))
    pad, gap = welcome_fit.inset(W, 30 * s, least, 4 * s), 14 * s
    inner = W - 2 * pad
    ops, hits = [], []
    title_text = iface_("Welcome to Angelo")
    subtitle_text = iface_("Describe what you want to make, and Angelo builds it with you.")
    banner_x = pad + 8 * s
    banner_room = W - banner_x - 46 * s   # The close button's column stays free.
    title = _wrap(view, title_text, min(banner_room, max(W * 0.52, welcome_fit.word_width(view, title_text, 30 * s))), 30 * s)
    subtitle = _wrap(view, subtitle_text, min(banner_room, max(W * 0.50, welcome_fit.word_width(view, subtitle_text, 15 * s))), 15 * s)
    banner_h = max(W * BANNER_ASPECT, (len(title) * 38 + len(subtitle) * 21 + 26) * s)
    side_by_side = W >= 600 * s
    card_w = (inner - gap) / 2 if side_by_side else inner
    # The second mode has one name everywhere: Manual, as the mode menu, the hint and the guide call it (1.0.3 and
    # earlier said "Standard editor" here only). Director's card says the menus are still there (1.0.4: Save and
    # Undo were thought to be Manual-only).
    modes = (("director", iface_("Director"), iface_("Just the 3D view and the chat, with Angelo's menus at the top. "
                                                     "Orbit, select and move things as usual, and ask Angelo for "
                                                     "everything else.")),
             ("standard", iface_("Manual", "Angelo"), join([iface_("All of Angelo: Properties, Outliner, Timeline and "
                                                                   "toolbars, with the chat docked beside the 3D view."),
                                                            # Corner Angelo (chat_launcher), the same in both modes.
                                                            iface_("Hide the chat and Angelo waits in the 3D view's "
                                                                   "corner; click him to bring it back.")], " ")))
    badge = iface_("You're here")
    badge_w = _text_width(view, badge, 11.5 * s) + 18 * s
    mode_blocks = []
    for key, name, body in modes:
        mode_pad = welcome_fit.inset(card_w, 18 * s, welcome_fit.word_width(view, body, 13.5 * s), 4 * s)
        mode_room = card_w - 2 * mode_pad
        dedicated_badge = key == here and _text_width(view, name, 17 * s) + badge_w + 8 * s > mode_room
        lines = _wrap(view, body, mode_room, 13.5 * s)
        block_h = 18 * s + 58 * s + 14 * s + (19 * s) + len(lines) * 19 * s + (44 * s if key == "standard" != here else 0) + 14 * s
        block_h += 28 * s if dedicated_badge else 0
        mode_blocks.append((key, name, lines, block_h, mode_pad, dedicated_badge))
    # The switch line spans the card. Media Studio, Generation Flows and the rest are the slideshow's (1.0.5,
    # ``welcome_slides``), which replaced the single Media Studio card that sat beside this line.
    switch_lines = _wrap(view, iface_("Switch any time from the Director / Manual menu in the top-right corner, "
                                      "or with this shortcut:"), inner, 14 * s)
    caps = _keycap_rows(view, inner, s)
    row2_h = len(switch_lines) * 21 * s + 40 * s + max(0, len(caps) - 1) * 34 * s
    columns, tile_w, tile_h, tile_pad, tile_stacked, tiles = welcome_fit.demo_tiles(
        view, [iface_(title_) for title_, _ in first_run.DEMOS], inner, gap, s)
    tile_rows = math.ceil(len(tiles) / columns)
    start_w = min(inner, _text_width(view, start, 15 * s) + 44 * s)
    note_text = iface_("Open this again from Help or the Director / Manual menu.")
    note_room = inner - pad - start_w
    note_beside = note_room >= welcome_fit.word_width(view, note_text, 12 * s)
    note = _wrap(view, note_text, note_room if note_beside else inner, 12 * s)
    note_h = len(note) * 17 * s
    footer_h = max(46 * s, note_h) if note_beside else 46 * s + 8 * s + note_h
    rows_h = max(b[3] for b in mode_blocks) if side_by_side else sum(b[3] for b in mode_blocks) + gap
    body_h = (26 * s + 22 * s + rows_h + 36 * s + row2_h + 36 * s + 36 * s + 22 * s
              + tile_rows * tile_h + (tile_rows - 1) * gap + 30 * s + footer_h + pad)
    slide_room = region_h - MARGIN * s - banner_h - body_h
    compact = False

    def slide_layout(compact):
        return welcome_slides.layout(view, _wrap, 0, 0, inner, s, slide, hover, fade, compact, pressed, here,
                                     headlines=headlines)

    slide_plan = slide_layout(compact)
    if not welcome_slides.picture_free(inner, s) and 0 < slide_room < slide_plan[3]:
        small = slide_layout(True)
        if small[3] <= slide_room:
            slide_plan, compact = small, True
    H = banner_h + body_h + slide_plan[3]
    x0 = (region_w - W) / 2
    top = min(region_h - EDGE * s, (region_h + H) / 2)   # Taller than the view: its top at the edge (``_scrolled``).
    on_banner = banner_ready()
    ops.append(("scrim", (0, 0, region_w, region_h)))
    ops.append(("shape", (x0, top - H, W, H), tk.CARD, W * 0.0237))
    ops.append(("banner", (x0, top - banner_h, W, banner_h)))
    y = max(top - banner_h * 0.40 + (len(title) - 1) * 18 * s,
            top - banner_h + (len(title) * 38 + len(subtitle) * 21) * s)
    y = min(top - 30 * s, y)
    for line in title:
        ops.append(("text", line, x0 + pad + 8 * s, y, 30 * s, tk.OVERLAY_TEXT if on_banner else tk.TEXT))
        y -= 38 * s
    y -= 4 * s
    for line in subtitle:
        ops.append(("text", line, x0 + pad + 8 * s, y, 15 * s, tk.OVERLAY_SUBTITLE if on_banner else tk.SUBTITLE))
        y -= 21 * s
    close = (x0 + W - 46 * s, top - 46 * s, 32 * s, 32 * s)
    ops.append(("close", close, hover == ("close", None), on_banner))
    hits.append((close, "close", None))
    y = top - banner_h - 26 * s
    ops.append(("text", _bounded(view, iface_("Two ways to work"), inner, 12.5 * s), x0 + pad, y, 12.5 * s, tk.MUTED))
    y -= 22 * s
    row_top = y
    for index, (key, name, lines, block_h, mode_pad, dedicated_badge) in enumerate(mode_blocks):
        cx = x0 + pad + (index * (card_w + gap) if side_by_side else 0)
        cy_top = row_top if side_by_side else row_top - sum(b[3] + gap for b in mode_blocks[:index])
        card_h = rows_h if side_by_side else block_h
        rect = (cx, cy_top - card_h, card_w, card_h)
        if key == here:
            ops.append(("shape", rect, tk.TEAL, 12 * s))
            ops.append(("shape", (rect[0] + 1.5 * s, rect[1] + 1.5 * s, rect[2] - 3 * s, rect[3] - 3 * s), tk.PANEL, 11 * s))
        else:
            ops.append(("shape", rect, tk.PANEL, 12 * s))
        room = card_w - 2 * mode_pad
        if room >= 104 * s:
            ops.append(("diagram", key, (cx + mode_pad, cy_top - 18 * s - 58 * s, 104 * s, 58 * s)))
        ty = cy_top - 18 * s - 58 * s - 14 * s - 13 * s
        ops.append(("text", _bounded(view, name, room, 17 * s), cx + mode_pad, ty, 17 * s, tk.TEXT))
        if key == here:
            shown = _bounded(view, badge, room - 18 * s, 11.5 * s)
            bw = min(room, _text_width(view, shown, 11.5 * s) + 18 * s)
            bx = cx + mode_pad if dedicated_badge else cx + card_w - mode_pad - bw
            ty -= 28 * s if dedicated_badge else 0
            ops.append(("shape", (bx, ty - 5 * s, bw, 22 * s), tk.TEAL_SOFT, 11 * s))
            ops.append(("text", shown, bx + 9 * s, ty + 1.5 * s, 11.5 * s, tk.TEAL))
        ly = ty - 26 * s
        for line in lines:
            ops.append(("text", line, cx + mode_pad, ly, 13.5 * s, tk.MUTED))
            ly -= 19 * s
        if key == "standard" != here:
            label = _bounded(view, iface_("Try Manual mode"), room - 28 * s, 13 * s)
            button = (cx + mode_pad, cy_top - card_h + 16 * s, min(room, _text_width(view, label, 13 * s) + 28 * s), 30 * s)
            ops.append(("shape", button, tk.LINE_HOVER if hover == ("standard", None) else tk.LINE, 15 * s))
            ops.append(("text", label, button[0] + 14 * s, button[1] + 10 * s, 13 * s, tk.TEXT))
            hits.append((button, "standard", None))
    y = row_top - rows_h - 36 * s
    row2_top = y + 14 * s   # The switch line's cap height above its baseline.
    for line in switch_lines:
        ops.append(("text", line, x0 + pad, y, 14 * s, tk.TEXT))
        y -= 21 * s
    for index, row in enumerate(caps):
        kx = x0 + pad
        for key, key_w in row:
            ops.append(("keycap", (kx, y - (22 + 34 * index) * s, key_w, 28 * s), key))
            kx += key_w + 6 * s
    y = row2_top - 14 * s - row2_h - 36 * s
    slide_ops, slide_hits, slides_rect, slides_h = welcome_slides.place(slide_plan, x0 + pad, y + 18 * s)
    ops += slide_ops
    hits += slide_hits
    y -= slides_h + 36 * s
    ops.append(("text", _bounded(view, iface_("See it in action"), inner, 12.5 * s), x0 + pad, y + 18 * s, 12.5 * s, tk.MUTED))
    y -= 4 * s
    for index, lines in enumerate(tiles):
        column, row = index % columns, index // columns
        rect = (x0 + pad + column * (tile_w + gap), y - (row + 1) * tile_h - row * gap, tile_w, tile_h)
        ops.append(("tile", rect, lines, hover == ("demo", index), tile_pad, tile_stacked))
        hits.append((rect, "demo", index))
    y -= tile_rows * tile_h + (tile_rows - 1) * gap + 30 * s
    button = (x0 + W - pad - start_w, y - 46 * s, start_w, 46 * s)
    ops.append(("shape", button, tk.TEAL_HOVER if hover == ("start", None) else tk.TEAL, 23 * s))
    start = _bounded(view, start, start_w - 16 * s, 15 * s)
    ops.append(("text", start, button[0] + (start_w - _text_width(view, start, 15 * s)) / 2, button[1] + 17 * s, 15 * s, tk.INK))
    hits.append((button, "start", None))
    ny = y - (footer_h - note_h) / 2 - 13 * s if note_beside else button[1] - 20 * s
    for line in note:
        ops.append(("text", line, x0 + pad, ny, 12 * s, tk.MUTED))
        ny -= 17 * s
    ops = [op for op in ops if op[0] != "slide_tip"] + [op for op in ops if op[0] == "slide_tip"]   # Tips on top.
    return {"ops": ops, "hits": hits, "card": (x0, top - H, W, H), "height": H, "scale": s, "slides": slides_rect,
            "slide": slide, "compact": compact}


def _bounded(view, value, room, size):
    return canvas_rtl.elide(value, lambda text: _text_width(view, text, size), room)


def _keycap_rows(view, width, s):
    rows, occupied = [[]], 0
    for key in shortcut_keys():
        key = _bounded(view, key, width - 18 * s, 13 * s)
        w = min(width, max(30 * s, _text_width(view, key, 13 * s) + 18 * s))
        if rows[-1] and occupied + w > width:
            rows.append([])
            occupied = 0
        rows[-1].append((key, w))
        occupied += w + 6 * s
    return rows


def draw(view, plan):
    """Run the planned operations; GPU only, inside the 3D view's POST_PIXEL callback. A scrolled screen is drawn
    moved up by ``plan["shift"]`` (the scrim stays over the whole view) with a scroll bar at its right."""
    import gpu
    shift, moved = plan.get("shift", 0.0), False
    try:
        for op in plan["ops"]:
            if op[0] == "slide_tip":
                continue
            if shift and not moved and op[0] != "scrim":
                gpu.matrix.push()
                gpu.matrix.translate((0.0, shift))
                moved = True
            _draw_op(view, plan, op, gpu)
    finally:
        if moved:
            gpu.matrix.pop()
    scroll = plan.get("scroll") or {}
    if scroll.get("most"):
        from . import ui_tokens as tk
        s, (x, y, w, h) = plan["scale"], plan["card"]
        top, bottom = min(y + h, view_top(plan)), max(y, 0.0)
        track = (x + w - 8 * s, bottom + 8 * s, 3 * s, max(0.0, top - bottom - 16 * s))
        thumb_h = max(16 * s, track[3] * track[3] / max(1.0, h))
        thumb_y = track[1] + (track[3] - thumb_h) * (1 - scroll["offset"] / scroll["most"])
        view.shape(*track, tk.SCROLL_TRACK, 2 * s)
        view.shape(track[0], thumb_y, track[2], thumb_h, tk.SCROLL_THUMB, 2 * s)
    for op in plan["ops"]:
        if op[0] == "slide_tip":
            welcome_slides.draw(view, op, plan["scale"], viewport=(plan["ops"][0][1][2], view_top(plan)))


def view_top(plan):
    """The view's top, from the scrim the screen lays over all of it."""
    scrim = next((op[1] for op in plan["ops"] if op[0] == "scrim"), None)
    return scrim[1] + scrim[3] if scrim else plan["card"][1] + plan["card"][3]


def _draw_op(view, plan, op, gpu):
    """One planned operation (``draw``)."""
    kind = op[0]
    if kind != "text":
        gpu.state.blend_set('ALPHA')  # Text drawing resets blending; translucent shapes need it back.
    if kind == "scrim":
        view.shape(*op[1], tk.SCRIM)
    elif kind == "shape":
        view.shape(*op[1], op[2], op[3])
    elif kind == "text":
        view.text(op[1], op[2], op[3], op[4], op[5])
    elif kind == "banner":  # Text-free art: mirrored with the layout in a right-to-left language.
        _draw_banner(gpu, op[1])
    elif kind == "close":
        x, y, w, h = op[1]
        on_banner = op[3] if len(op) > 3 else True
        disc = (1, 1, 1, 0.16 if op[2] else 0.08) if on_banner else tk.veil(0.14 if op[2] else 0.08)
        stroke_col = tk.OVERLAY_TEXT if on_banner else tk.TEXT
        view.shape(x, y, w, h, disc, w / 2)
        m = w * 0.34
        view.stroke(x + m, y + m, x + w - m, y + h - m, stroke_col, 1.6)
        view.stroke(x + m, y + h - m, x + w - m, y + m, stroke_col, 1.6)
    elif kind == "keycap":  # A shortcut reads left to right in every language: the row is placed, not mirrored.
        x, y, w, h = op[1]
        s = plan["scale"]
        row = [o[1] for o in plan["ops"] if o[0] == "keycap" and o[1][1] == y]
        start, end = min(r[0] for r in row), max(r[0] + r[2] for r in row)
        with canvas_rtl.upright(start, end - start) as left:
            x = x - start + left
            view.shape(x, y - 2 * s, w, h, tk.LINE_PRESSED, 6 * s)
            view.shape(x, y, w, h, tk.LINE, 6 * s)
            view.text(op[2], x + (w - _text_width(view, op[2], 13 * s)) / 2, y + 9 * s, 13 * s, tk.TEXT)
    elif kind == "tile":
        _draw_tile(view, *op[1:], plan["scale"])
    elif kind.startswith("slide_"):
        welcome_slides.draw(view, op, plan["scale"])
    elif kind == "diagram":  # Blender's real screen, which is not mirrored, so neither is its picture.
        with canvas_rtl.upright(op[2][0], op[2][2]) as x:
            _draw_diagram(view, op[1], (x,) + tuple(op[2][1:]))


def _draw_banner(gpu, rect):
    global _shader
    from gpu_extras.batch import batch_for_shader
    texture = BANNER_PICTURE.texture(gpu)   # Made from the read pixels at the first draw, which drops them.
    if texture is None:
        return
    if _shader is None:
        _shader = gpu.shader.from_builtin('IMAGE')
    x, y, w, h = rect
    batch = batch_for_shader(_shader, 'TRIS', {"pos": [(x, y), (x + w, y), (x + w, y + h), (x, y + h)],
                                               "texCoord": [(0, 0), (1, 0), (1, 1), (0, 1)]}, indices=[(0, 1, 2), (0, 2, 3)])
    _shader.bind()
    _shader.uniform_sampler("image", texture)
    batch.draw(_shader)


def _draw_tile(view, rect, lines, hovered, pad, stacked, s):
    x, y, w, h = rect
    view.shape(x, y, w, h, tk.PANEL_HOVER if hovered else tk.PANEL, 12 * s)
    r = min(w / 2, welcome_fit.PLAY_DIAMETER * s / 2)
    cx, cy = (x + w / 2, y + h - r - 8 * s) if stacked else (x + 28 * s, y + h / 2)
    view.shape(cx - r, cy - r, 2 * r, 2 * r, tk.TEAL, r)
    # Play triangle drawn as three strokes: no glyph or icon font needed. It points right in every language.
    with canvas_rtl.upright(cx - r, 2 * r) as left:
        cx = left + r
        for a, b in (((cx - 4 * s, cy - 6 * s), (cx - 4 * s, cy + 6 * s)), ((cx - 4 * s, cy + 6 * s), (cx + 6 * s, cy)),
                     ((cx + 6 * s, cy), (cx - 4 * s, cy - 6 * s))):
            view.stroke(a[0], a[1], b[0], b[1], tk.INK, 2.2 * s)
    ty = cy - r - 18 * s if stacked else y + h / 2 + (len(lines) - 1) * 8 * s - 4 * s
    for line in lines:
        view.text(line, x + pad, ty, 13 * s, tk.TEXT)
        ty -= 17 * s


def _draw_diagram(view, key, rect):
    """A small picture of each layout: the chat column is teal in both (miniature dark viewport)."""
    x, y, w, h = rect
    d_line, d_teal, d_teal_soft = tk.DARK["LINE"], tk.DARK["TEAL"], tk.DARK["TEAL_SOFT"]
    view.shape(x, y, w, h, (0.06, 0.068, 0.082, 1), 6)
    chat = (x + w * 0.72, y + 4, w * 0.28 - 4, h - 8)
    if key == "director":
        view.shape(x + 4, y + 4, w * 0.72 - 7, h - 8, (0.20, 0.22, 0.26, 1), 4)
        cube = min(w, h) * 0.22
        view.shape(x + w * 0.36 - cube / 2, y + h / 2 - cube / 2, cube, cube, (0.55, 0.58, 0.62, 1), 2)
    else:
        view.shape(x + 4, y + h - 9, w * 0.72 - 7, 5, d_line, 2)          # Top bar
        view.shape(x + 4, y + 4, 6, h - 15, d_line, 2)                    # Toolbar
        view.shape(x + 13, y + 14, w * 0.40, h - 26, (0.20, 0.22, 0.26, 1), 3)  # 3D view
        view.shape(x + 16 + w * 0.40, y + h * 0.45, w * 0.72 - w * 0.40 - 23, h * 0.55 - 12, d_line, 2)  # Outliner
        view.shape(x + 16 + w * 0.40, y + 14, w * 0.72 - w * 0.40 - 23, h * 0.45 - 17, d_line, 2)  # Properties
        view.shape(x + 13, y + 4, w * 0.72 - 16, 7, d_line, 2)            # Timeline
    view.shape(*chat, d_teal_soft, 4)
    for index in range(3):
        bubble_w = chat[2] * (0.62 if index % 2 else 0.80)
        bx = chat[0] + (chat[2] - bubble_w - 4 if index % 2 else 4)
        view.shape(bx, chat[1] + chat[3] - 12 - index * 11, bubble_w, 6, d_teal, 3)


def hit(plan, x, y):
    """The action under a point, ("outside", None) beyond the card, or None inside it."""
    for (rx, ry, rw, rh), action, value in plan["hits"]:
        if rx <= x <= rx + rw and ry <= y <= ry + rh:
            return action, value
    cx, cy, cw, ch = plan["card"]
    return None if cx <= x <= cx + cw and cy <= y <= cy + ch else ("outside", None)
