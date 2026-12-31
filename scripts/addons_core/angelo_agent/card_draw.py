# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Draws a ``card_kit.Plan`` with the chat canvas's shape and text primitives.

GPU only, inside a 3D view's POST_PIXEL callback: no file, no network and no
Blender data. Every control has the same four looks: normal, hover (lighter),
pressed (darker, label one pixel down) and focus (a ring, shown only when the
keyboard moved the focus). A disabled control is dimmed and never highlighted.
An icon control's name is ``card_tips``' (drawn by the host after the plan).
``view`` is ``chat_view`` (``shape``, ``text``, ``stroke``, ``_font``, ``_mono``).
"""

import math
from contextlib import ExitStack

import gpu

from . import canvas_rtl, card_kit as kit, ui_tokens as tk
from . import scissor_rect

GHOST_HOVER, GHOST_PRESSED = 0.08, 0.14


def button_fill():
    """Each style's (rest, hover, pressed) fill in the variant being drawn (ui_tokens.themed)."""
    return {"primary": (tk.TEAL, tk.TEAL_HOVER, tk.TEAL_PRESSED),
            "secondary": (tk.LINE, tk.LINE_HOVER, tk.LINE_PRESSED),
            "ghost": (tk.alpha(tk.VEIL, 0), tk.veil(GHOST_HOVER), tk.veil(GHOST_PRESSED)),
            "destructive": (tk.CORAL, tk.CORAL_HOVER, tk.CORAL_PRESSED),
            # One choice of a few, chosen (a preset chip): the soft accent, so it reads as a state, not a call to act.
            "selected": (tk.TEAL_SOFT, tk.alpha(tk.TEAL, 0.32), tk.alpha(tk.TEAL, 0.40))}


def button_text():
    """Each style's label colour in the variant being drawn."""
    return {"primary": tk.INK, "secondary": tk.TEXT, "ghost": tk.MUTED, "destructive": tk.INK, "selected": tk.TEAL}


def __getattr__(name):
    """``BUTTON_FILL`` and ``BUTTON_TEXT`` by their old names (providers_page_draw reads them), as drawn."""
    if name in ("BUTTON_FILL", "BUTTON_TEXT"):
        return button_fill() if name == "BUTTON_FILL" else button_text()
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def draw(view, plan):
    gpu.state.blend_set('ALPHA')
    if peeking(plan):
        view = Faded(view, PEEK_ALPHA)
    clips = []   # [(scissor, exits)]: open clips, innermost last; each cut to the one it is inside.
    hits = tuple(rect for rect, _action, _value in getattr(plan, "hits", ()))
    # Blender's scissor as this draw finds it (scissor_rect.host): nothing more clipped until a clip op, and no
    # rectangle of this draw or an earlier one (this card's own last, scrolled layout) read as a clip by a component.
    clip_host = scissor_rect.host().begin()
    try:
        for index, op in enumerate(plan.ops):
            _op(view, plan.ops, index, op, clips, hits)
    finally:   # Closed on the way out too, if a draw fails; Blender's scissor and masks put back as found.
        while clips:
            clips.pop()[1].close()
        clip_host.end()


PEEK_ALPHA = 0.3   # How solid a card that hides its objects is drawn while the pointer is elsewhere (card_fold).


def peeking(plan):
    """True while a card that hides too much of its objects (``Plan.peek``, card_fold) is drawn see-through: the
    pointer is not on it, so the person is looking at the objects."""
    ui = getattr(plan, "peek", None)
    if ui is None:
        return False
    pointer = getattr(ui, "pointer", None)
    return not (pointer and kit.inside(plan.card, *pointer))


class Faded:
    """A view whose fills, strokes and text are drawn at ``alpha`` of their own opacity."""

    __slots__ = ("_view", "_alpha")

    def __init__(self, view, alpha):
        self._view, self._alpha = view, alpha

    def __getattr__(self, name):
        return getattr(self._view, name)

    def _fade(self, color):
        color = tk.MUTED if color is None else color
        return (color[0], color[1], color[2], color[3] * self._alpha)

    def shape(self, x, y, width, height, color, radius=0):
        gpu.state.blend_set('ALPHA')
        self._view.shape(x, y, width, height, self._fade(color), radius)

    def stroke(self, x1, y1, x2, y2, color=None, thickness=1.2):
        gpu.state.blend_set('ALPHA')
        self._view.stroke(x1, y1, x2, y2, self._fade(color), thickness)

    def text(self, value, x, y, size=14, color=None, font=None, shaped=True):
        self._view.text(value, x, y, size, self._fade(tk.TEXT if color is None else color), font, shaped)


def _op(view, ops, index, op, clips, hits=()):
    kind = op[0]
    if kind != "text" and kind != "mono":
        gpu.state.blend_set('ALPHA')  # Text drawing resets blending.
    if kind == "scrim":   # The whole view, wherever the card's own mirror is (card_room).
        with canvas_rtl.unmirrored():
            view.shape(0, 0, op[1][2], op[1][3], op[2] if len(op) > 2 else kit.SCRIM)
    elif kind == "screen":   # An anchor outside the card (an arrow, a marker) where it is laid out: never mirrored.
        with canvas_rtl.unmirrored():
            _op(view, ops, index, op[1], clips, hits)
    elif kind == "shape":
        view.shape(*op[1], op[2], op[3])
    elif kind in {"text", "mono"}:
        view.text(op[1], op[2], op[3], op[4], op[5], view._mono if kind == "mono" else view._font)
    elif kind == "button":
        _button(view, *op[1:])
    elif kind == "checkbox":
        _checkbox(view, *op[1:])
    elif kind == "disclosure":
        _disclosure(view, *op[1:])
    elif kind == "icon":
        _icon(view, op[1], op[2])
    elif kind == "closebtn":
        _close_button(view, *op[1:])
    elif kind == "spinner":
        _spinner(view, *op[1:])
    elif kind == "kit":
        from . import ui_kit
        ui_kit.draw_op(view, op, op[5] if len(op) > 5 else 1.0)
    elif kind == "paint":   # A card's own picture (the About card's brand banner): ``op[1](rect)``, GPU only.
        op[1](op[2])
    elif kind == "clip":
        exits = ExitStack()
        if canvas_rtl.mirrored() and unmirrors(ops, index, hits):
            # Left-to-right content in a right-to-left interface (the English crash report, release notes) keeps
            # its reading layout inside its box. Boxes are centred in their card, so the box itself is unmoved.
            exits.enter_context(canvas_rtl.unmirrored())
        # A scroll box inside a scrolled card is drawn only where both show it (card_kit_fit): the clip is cut to
        # the one it is inside, empty when they do not meet (``scissor_rect``).
        clipping = exits.enter_context(scissor_rect.clip(*canvas_rtl.scissor(*op[1])))
        clips.append((clipping.rect, exits))
    elif kind == "unclip":   # The clip's scope closes: the scissor of the one it was inside (or none) is back.
        if clips:
            clips.pop()[1].close()


PLAIN = frozenset({"shape", "text", "mono", "icon", "spinner"})   # Drawn only: nothing in them takes a press.


def unmirrors(ops, start, hits=()):
    """Whether the box ``clip``ped at ``start`` keeps a left-to-right reading layout in a right-to-left draw: only a
    box of plain drawing (``PLAIN``) with no right-to-left text and no hit in it, such as the English crash report.
    The card's hits, its pointer and C's consent regions are all mirrored about the card's axis
    (``card_host_input.drawn_hits``), so a box with a control or a hit in it stays mirrored with them, and so does a
    scrolled card's own section (``("clip", rect, "section")``: the card's layout; 2.2.0 card-rtl-corner review
    SHOULD-1, the skeleton report's findings; card kit review SHOULD-2). A box nested inside it is judged alone."""
    if len(ops[start]) > 2 and ops[start][2] == "section":
        return False
    x, y, width, height = ops[start][1]
    for left, bottom, w, h in hits:
        if left < x + width and left + w > x and bottom < y + height and bottom + h > y:
            return False
    depth = 0
    for op in ops[start + 1:]:
        if op[0] == "clip":
            depth += 1
        elif op[0] == "unclip":
            if not depth:
                return True
            depth -= 1
        elif op[0] not in PLAIN or (op[0] in {"text", "mono"} and canvas_rtl.has_rtl(op[1])):
            return False
    return True


def _ring(view, rect, radius, scale):
    x, y, w, h = rect
    d = 3 * scale
    view.shape(x - d, y - d, w + 2 * d, h + 2 * d, kit.FOCUS, radius + d)
    view.shape(x - d + 2 * scale, y - d + 2 * scale, w + 2 * d - 4 * scale, h + 2 * d - 4 * scale, kit.CARD, radius + d - 2 * scale)


def _button(view, rect, label, style, state, size):
    hover, pressed, focus, enabled = state
    x, y, w, h = rect
    scale = size / 13.5
    radius = h / 2
    if focus:
        _ring(view, rect, radius, max(0.6, scale))
    normal, over, down = button_fill()[style]
    fill = down if pressed else over if hover else normal
    if not enabled:
        fill = (fill[0], fill[1], fill[2], fill[3] * 0.35)
    if fill[3]:
        view.shape(x, y, w, h, fill, radius)
    color = button_text()[style]
    if style == "ghost" and (hover or pressed or focus):
        color = kit.TEXT
    if not enabled:   # MUTED on every style's dimmed fill: 3.4:1 or more in both variants (the dark primary label
        color = kit.MUTED   # vanished on dim teal; light text at 42% fell to 2.3:1 on the light variant's).
    lines, line_h = label.split("\n"), size * 1.35   # A label wrapped to the card's width (card_kit.buttons).
    first = y + (h + (len(lines) - 1) * line_h - size * 0.72) / 2 - (1 if pressed else 0)
    for index, line in enumerate(lines):
        tw = view.measure(line, size, view._font)  # As drawn.
        view.text(line, x + (w - tw) / 2, first - index * line_h, size, color)


def _checkbox(view, rect, checked, state):
    hover, pressed, focus, enabled = state
    x, y, w, h = rect
    s = w / 20
    if focus:
        _ring(view, rect, 6 * s, s)
    if not enabled:   # Not available now (a licence not wholly in view): flat and muted, never a live-looking box.
        view.shape(x, y, w, h, kit.LINE, 6 * s)
        view.shape(x + 1.5 * s, y + 1.5 * s, w - 3 * s, h - 3 * s, kit.MUTED if checked else kit.PANEL, 5 * s)
        return
    if checked:
        view.shape(x, y, w, h, kit.TEAL_PRESSED if pressed else kit.TEAL_HOVER if hover else kit.TEAL, 6 * s)
        view.stroke(x + 5 * s, y + 10 * s, x + 8.5 * s, y + 6 * s, kit.INK, 2.2 * s)
        view.stroke(x + 8.5 * s, y + 6 * s, x + 15 * s, y + 14.5 * s, kit.INK, 2.2 * s)
    else:
        edge = kit.MUTED if hover else kit.LINE_HOVER
        view.shape(x, y, w, h, edge, 6 * s)
        view.shape(x + 1.5 * s, y + 1.5 * s, w - 3 * s, h - 3 * s, kit.LINE_PRESSED if pressed else kit.CARD, 5 * s)


def _disclosure(view, rect, label, expanded, state, size):
    hover, pressed, focus, enabled = state
    x, y, w, h = rect
    s = size / 13.5
    if focus:
        _ring(view, (x - 6 * s, y, w + 12 * s, h), h / 2, s)
    color = kit.TEXT if hover or pressed or focus else kit.MUTED
    cx, cy = x + 7 * s, y + h / 2
    if expanded:
        points = ((cx - 4.5 * s, cy + 2.5 * s), (cx, cy - 2.5 * s), (cx + 4.5 * s, cy + 2.5 * s))
    else:
        points = ((cx - 2.5 * s, cy + 4.5 * s), (cx + 2.5 * s, cy), (cx - 2.5 * s, cy - 4.5 * s))
    view.stroke(*points[0], *points[1], color, 1.8 * s)
    view.stroke(*points[1], *points[2], color, 1.8 * s)
    view.text(label, x + 22 * s, y + (h - size * 0.72) / 2, size, color)
    if hover:
        view.shape(x + 22 * s, y + (h - size * 0.72) / 2 - 3 * s, w - 22 * s, 1 * s, color, 0)


def _icon(view, name, rect):
    x, y, w, h = rect
    s = w / 40
    cx, cy, r = x + w / 2, y + h / 2, w / 2
    if name == "update":
        view.shape(x, y, w, h, kit.TEAL_SOFT, r)
        view.stroke(cx, cy - 9 * s, cx, cy + 9 * s, kit.TEAL, 3 * s)
        view.stroke(cx - 8 * s, cy + 1 * s, cx, cy + 9.5 * s, kit.TEAL, 3 * s)
        view.stroke(cx + 8 * s, cy + 1 * s, cx, cy + 9.5 * s, kit.TEAL, 3 * s)
    elif name == "alert":
        view.shape(x, y, w, h, kit.AMBER_SOFT, r)
        view.shape(cx - 2.2 * s, cy - 2.5 * s, 4.4 * s, 14 * s, kit.AMBER, 2.2 * s)   # The bar, rounded.
        view.shape(cx - 2.6 * s, cy - 11 * s, 5.2 * s, 5.2 * s, kit.AMBER, 2.6 * s)   # The dot.
    elif name == "spark":
        view.shape(x, y, w, h, kit.TEAL_SOFT, r)
        for (dx1, dy1, dx2, dy2, thick) in ((0, -11, 0, 11, 3.2), (-11, 0, 11, 0, 3.2), (-6, -6, 6, 6, 2.0), (-6, 6, 6, -6, 2.0)):
            view.stroke(cx + dx1 * s, cy + dy1 * s, cx + dx2 * s, cy + dy2 * s, kit.TEAL, thick * s)
    elif name == "chat":   # The top bar toggle's speech bubble (chat_toggle.bubble), in the kit's teal.
        view.shape(x, y, w, h, kit.TEAL_SOFT, r)
        view.shape(cx - 10 * s, cy - 4 * s, 20 * s, 14 * s, kit.TEAL, 4.5 * s)
        view.stroke(cx - 6 * s, cy - 3 * s, cx - 8 * s, cy - 9 * s, kit.TEAL, 2.6 * s)
        view.stroke(cx - 8 * s, cy - 9 * s, cx - 1 * s, cy - 3 * s, kit.TEAL, 2.6 * s)
        for dx in (-5, 0, 5):
            view.shape(cx + (dx - 1.6) * s, cy + 1.4 * s, 3.2 * s, 3.2 * s, kit.CARD, 1.6 * s)
    elif name == "link":   # Two chain links, the Godot live link's card: rims first, then both openings.
        view.shape(x, y, w, h, kit.TEAL_SOFT, r)
        for dx, dy in ((-5, 3), (5, -3)):
            view.shape(cx + (dx - 8) * s, cy + (dy - 5) * s, 16 * s, 10 * s, kit.TEAL, 5 * s)
        for dx, dy in ((-5, 3), (5, -3)):
            view.shape(cx + (dx - 5) * s, cy + (dy - 2) * s, 10 * s, 4 * s, kit.TEAL_SOFT, 2 * s)
    elif name == "maps":   # A texture set (the Bake Maps card): four maps in a 2 x 2 grid, one of them solid.
        view.shape(x, y, w, h, kit.TEAL_SOFT, r)
        for n, (dx, dy) in enumerate(((-9, -9), (1, -9), (-9, 1), (1, 1))):
            view.shape(cx + dx * s, cy + dy * s, 8 * s, 8 * s, kit.TEAL, 2 * s)
            if n:
                view.shape(cx + (dx + 1.8) * s, cy + (dy + 1.8) * s, 4.4 * s, 4.4 * s, kit.TEAL_SOFT, 1.2 * s)
    elif name == "uv_checker":   # The UV checker's card: a 2 x 2 checker in a frame (render_glyphs' uv_checker).
        view.shape(x, y, w, h, kit.TEAL_SOFT, r)
        side = 18 * s
        left, bottom = cx - side / 2, cy - side / 2
        view.shape(left, cy, side / 2, side / 2, kit.TEAL, 2 * s)
        view.shape(cx, bottom, side / 2, side / 2, kit.TEAL, 2 * s)
        for ax, ay, bx, by in ((0, 0, 1, 0), (1, 0, 1, 1), (1, 1, 0, 1), (0, 1, 0, 0)):
            view.stroke(left + ax * side, bottom + ay * side, left + bx * side, bottom + by * side, kit.TEAL, 1.6 * s)
    elif name == "skeleton":   # The rig check's card: the + menu tile's figure (skeleton_menu.draw_glyph).
        from .skeleton_menu import draw_glyph
        view.shape(x, y, w, h, kit.TEAL_SOFT, r)
        draw_glyph(view, x + 4 * s, y + 4 * s, 32 * s, kit.TEAL)
    elif name == "engine_export":   # The engine export's card: the + menu tile's crate (engine_export_menu).
        from .engine_export_menu import draw_glyph
        view.shape(x, y, w, h, kit.TEAL_SOFT, r)
        draw_glyph(view, x + 4 * s, y + 4 * s, 32 * s, kit.TEAL)
    elif name in ("scatter", "look", "sky", "light_place", "light_list", "motion", "pixel_art",
                  "anime_style", "hand_grab", "shape_keys", "stylized_hair", "cloth_refit",
                  "garment_studio", "char_precision", "char_conform", "rig_transfer", "takes", "light_mixer",
                  "animator_pack", "volume_array", "shelves_migrator",
                  "blockout_video", "pbr_paint", "image_to_pbr", "char_studio", "fracture_damage", "openpbr_fx", "mograph_fields", "pro_scene",
                  "skin_voxel", "v27_physics", "v27_char", "v30_fluids", "v30_pipeline", "jewelry_studio"):
        # The + menu tile's glyph (chat_add_menu.draw_glyph), scaled inside the disc and upright in RTL.
        from .chat_add_menu import draw_glyph
        view.shape(x, y, w, h, kit.TEAL_SOFT, r)
        glyph_size = w - 4 * s
        with canvas_rtl.upright(x + 2 * s, glyph_size) as gx:
            draw_glyph(view, name, gx, y + 2 * s, size=glyph_size, tile=False)
    elif name == "face":   # Face Expressions' card: two eyes and a smile in the disc.
        view.shape(x, y, w, h, kit.TEAL_SOFT, r)
        for dx in (-6, 6):
            view.shape(cx + (dx - 2.2) * s, cy + 1.8 * s, 4.4 * s, 4.4 * s, kit.TEAL, 2.2 * s)
        arc = [(cx + 8.5 * s * math.cos(a), cy - 2 * s - 6 * s * math.sin(a))
               for a in (0.25, 0.9, 1.57, 2.24, 2.89)]
        for (ax, ay), (bx, by) in zip(arc, arc[1:]):
            view.stroke(ax, ay, bx, by, kit.TEAL, 2.6 * s)
    elif name == "check":
        view.shape(x, y, w, h, kit.TEAL_SOFT, r)
        view.stroke(cx - 9 * s, cy, cx - 3 * s, cy - 7 * s, kit.TEAL, 3.2 * s)
        view.stroke(cx - 3 * s, cy - 7 * s, cx + 9.5 * s, cy + 8 * s, kit.TEAL, 3.2 * s)
    elif name == "cross":   # A failed check: the check's circle in coral with an x.
        view.shape(x, y, w, h, kit.CORAL_SOFT, r)
        view.stroke(cx - 7.5 * s, cy - 7.5 * s, cx + 7.5 * s, cy + 7.5 * s, kit.CORAL, 3.2 * s)
        view.stroke(cx - 7.5 * s, cy + 7.5 * s, cx + 7.5 * s, cy - 7.5 * s, kit.CORAL, 3.2 * s)


def _close_button(view, rect, state, glyph="x", on_dark=False):
    """A round header button (card_kit_header): the x, or a chevron pointing up (collapse) or down (expand)."""
    hover, pressed, focus, enabled = state
    x, y, w, h = rect
    s = w / 28
    if focus:
        _ring(view, rect, w / 2, s)
    alpha_ = 0.22 if pressed else 0.14 if hover else 0.0
    view.shape(x, y, w, h, tk.untinted(alpha_) if on_dark else tk.veil(alpha_), w / 2)
    color = ((tk.OVERLAY_TEXT if hover or pressed or focus else tk.OVERLAY_SUBTITLE) if on_dark
             else (kit.TEXT if hover or pressed or focus else kit.MUTED))
    m = w * 0.33
    if glyph in ("collapse", "expand"):
        cx, cy, d = x + w / 2, y + h / 2, (2.5 if glyph == "collapse" else -2.5) * s   # y up: + is up.
        view.stroke(cx - 5 * s, cy - d, cx, cy + d, color, 1.8 * s)
        view.stroke(cx, cy + d, cx + 5 * s, cy - d, color, 1.8 * s)
        return
    view.stroke(x + m, y + m, x + w - m, y + h - m, color, 1.7 * s)
    view.stroke(x + m, y + h - m, x + w - m, y + m, color, 1.7 * s)


def _spinner(view, cx, cy, radius, now):
    for index in range(10):
        angle = now * 6.0 - index * 0.5
        alpha = 1.0 - index / 10
        px, py = cx + radius * math.cos(angle), cy + radius * math.sin(angle)
        r = radius * (0.22 - 0.014 * index)
        view.shape(px - r, py - r, 2 * r, 2 * r, (kit.TEAL[0], kit.TEAL[1], kit.TEAL[2], alpha), r)


def _spotlight_section_clip(plan):
    """Return the visible scrolled section clip rect ``(x, y, w, h)`` on ``plan``, or None."""
    for op in getattr(plan, "ops", ()):
        if len(op) >= 3 and op[0] == "clip" and op[2] == "section":
            return op[1]
    return None


def _draw_spotlight_overlay(view, plan, spotlight, scale, now=0.0, region_w=0, region_h=0):
    """Draw a scroll-safe external glowing focus ring and wrapped hint around a spotlighted card control."""
    if not spotlight or plan is None:
        return
    target_action = spotlight.get("action")
    target_value = spotlight.get("value")
    rect = None
    for hit_rect, action, value in getattr(plan, "hits", ()):
        if action != target_action:
            continue
        if target_value is None or str(value) == str(target_value):
            rect = hit_rect
            break
    if rect is None:
        return
    x, y, w, h = rect
    s = max(0.5, float(scale or 1.0))
    card_r = getattr(plan, "card", None)
    clip_r = _spotlight_section_clip(plan)
    pulse = 0.5 + 0.5 * math.sin(float(now or 0.0) * 5.0)
    edge = tk.alpha(tk.FOCUS, 0.94)
    gpu.state.blend_set("ALPHA")

    # Guard against spotlighting a control scrolled outside the card's visible clip viewport
    if clip_r is not None:
        cx0, cy0, cw0, ch0 = clip_r
        if y + h <= cy0 + 2.0 * s or y >= cy0 + ch0 - 2.0 * s:
            from .ui_text import iface_, n_
            arrow_txt = iface_(n_("↓ Scroll down for highlighted control")) if (y + h <= cy0 + 2.0 * s) else iface_(n_("↑ Scroll up for highlighted control"))
            fsize = 11.0 * s
            tw = view.measure(arrow_txt, fsize, view._font)
            pw = min(cw0 - 12.0 * s, tw + 16.0 * s)
            ph = fsize * 1.45 + 8.0 * s
            ix = cx0 + (cw0 - pw) * 0.5
            iy = (cy0 + 6.0 * s) if (y + h <= cy0 + 2.0 * s) else (cy0 + ch0 - ph - 6.0 * s)
            view.shape(ix, iy, pw, ph, tk.OVERLAY_FILL, 6.0 * s)
            view.stroke(ix, iy, ix + pw, iy, edge, max(1.2, 1.4 * s))
            view.stroke(ix, iy + ph, ix + pw, iy + ph, edge, max(1.2, 1.4 * s))
            view.text(arrow_txt, ix + 8.0 * s, iy + (ph - fsize * 0.72) * 0.5, fsize, tk.OVERLAY_TEXT, view._font)
            return

    # External rounded halo (leaves button interior label at 100% contrast)
    pad = (3.5 + 1.8 * pulse) * s
    halo = tk.alpha(tk.FOCUS, 0.22 + 0.14 * pulse)
    outer_pad = pad + 3.0 * s
    view.shape(x - outer_pad, y - outer_pad, w + 2.0 * outer_pad, h + 2.0 * outer_pad, halo, min(h * 0.5, 10.0 * s) + outer_pad)
    x0, y0, x1, y1 = x - pad, y - pad, x + w + pad, y + h + pad
    lw = max(1.8, 2.2 * s)
    view.stroke(x0, y0, x1, y0, edge, lw)
    view.stroke(x1, y0, x1, y1, edge, lw)
    view.stroke(x1, y1, x0, y1, edge, lw)
    view.stroke(x0, y1, x0, y0, edge, lw)

    hint = str(spotlight.get("hint") or "").strip()
    if hint:
        fsize = 11.5 * s
        max_pill_w = min(280.0 * s, (card_r[2] - 12.0 * s) if card_r is not None else 280.0 * s)
        if region_w and region_w > 0:
            max_pill_w = min(max_pill_w, float(region_w) - 16.0 * s)
        max_text_w = max(80.0 * s, max_pill_w - 16.0 * s)
        words = hint.split()
        lines, cur = [], ""
        for word in words:
            cand = f"{cur} {word}".strip()
            if cur and view.measure(cand, fsize, view._font) > max_text_w:
                lines.append(cur)
                cur = word
                if len(lines) >= 2:
                    break
            else:
                cur = cand
        if cur and len(lines) < 2:
            lines.append(cur)
        if not lines:
            lines = [hint]
        # Elide final line if still too wide
        while len(lines[-1]) > 4 and view.measure(lines[-1], fsize, view._font) > max_text_w:
            lines[-1] = lines[-1][:-2].rstrip() + "…"
        line_h = fsize * 1.38
        tw = max(view.measure(ln, fsize, view._font) for ln in lines)
        pw = min(max_pill_w, tw + 16.0 * s)
        ph = len(lines) * line_h + 8.0 * s
        px = x + w * 0.5 - pw * 0.5
        if card_r is not None:
            px = max(card_r[0] + 6.0 * s, min(px, card_r[0] + card_r[2] - pw - 6.0 * s))
        if region_w and region_w > 0:
            px = max(8.0 * s, min(px, float(region_w) - pw - 8.0 * s))
        py = y + h + pad + 6.0 * s
        if region_h and region_h > 0 and py + ph > float(region_h) - 8.0 * s:
            py = max(8.0 * s, y - pad - 6.0 * s - ph)
        view.shape(px, py, pw, ph, tk.OVERLAY_FILL, 6.0 * s)
        view.stroke(px, py, px + pw, py, edge, max(1.0, 1.2 * s))
        view.stroke(px, py + ph, px + pw, py + ph, edge, max(1.0, 1.2 * s))
        for idx, ln in enumerate(lines):
            ly = py + ph - 4.0 * s - (idx + 1) * line_h + line_h * 0.22
            view.text(ln, px + 8.0 * s, ly, fsize, tk.OVERLAY_TEXT, view._font)


# Public names for ``ui_kit`` components that embed the card's own controls.
button, disclosure, ring, close_button, draw_spotlight = _button, _disclosure, _ring, _close_button, _draw_spotlight_overlay
