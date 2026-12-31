# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared viewport modal HUD & navigation helpers for Angelo v2.5.0 interactive tools.

Draws theme-aware translucent glass HUD pills and on-viewport slider bars using
``ui_tokens`` (never hardcoded RGB tuples), scaled cleanly by Blender's UI scale,
positioned clear of Blender's top-left viewport statistics overlay and right-edge
cards, and mirrors hotkey legends to ``workspace.status_text_set(...)``.
"""

import math

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import canvas_rtl, ui_tokens as tk
from .ui_text import is_rtl

NAV_EVENTS = frozenset({
    "MIDDLEMOUSE",
    "WHEELUPMOUSE",
    "WHEELDOWNMOUSE",
    "TRACKPADPAN",
    "TRACKPADZOOM",
    "MOUSEROTATE",
    "NDOF_MOTION",
    "NUMPAD_1",
    "NUMPAD_2",
    "NUMPAD_3",
    "NUMPAD_4",
    "NUMPAD_5",
    "NUMPAD_6",
    "NUMPAD_7",
    "NUMPAD_8",
    "NUMPAD_9",
    "NUMPAD_0",
    "NUMPAD_PERIOD",
    "NUMPAD_PLUS",
    "NUMPAD_MINUS",
    "HOME",
    "ACCENT_GRAVE",
})


def ui_scale(context=None):
    """Return active Blender UI scale safely (defaults to 1.0)."""
    try:
        ctx = context or bpy.context
        return max(0.5, float(ctx.preferences.system.ui_scale))
    except Exception:
        return 1.0


def set_status(context, text):
    """Mirror active modal hotkeys into Blender's workspace status bar."""
    try:
        ws = getattr(context, "workspace", None)
        if ws is not None:
            ws.status_text_set(str(text) if text else None)
    except Exception:
        pass


def clear_status(context):
    """Restore Blender's workspace status bar after a modal finishes or cancels."""
    set_status(context, None)


def tag_3d_redraw(context=None):
    """Tag all 3D Viewport areas for redraw safely."""
    try:
        import angelo_live_windows as live_windows
        ctx = context or bpy.context
        window = getattr(ctx, "window", None)
        for area in live_windows.areas(window):
            if area.type == "VIEW_3D":
                area.tag_redraw()
    except Exception:
        pass


def _rounded_rect_verts(x, y, w, h, radius, steps=6):
    r = max(0.0, min(radius, w * 0.5, h * 0.5))
    if r <= 0.5:
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    corners = (
        (x + w - r, y + h - r, 0.0, math.pi * 0.5),
        (x + r, y + h - r, math.pi * 0.5, math.pi),
        (x + r, y + r, math.pi, math.pi * 1.5),
        (x + w - r, y + r, math.pi * 1.5, math.pi * 2.0),
    )
    pts = []
    for cx, cy, a0, a1 in corners:
        for i in range(steps + 1):
            a = a0 + (a1 - a0) * (i / steps)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _draw_rounded_box(shader, x, y, w, h, radius, fill_rgba, border_rgba=None):
    gpu.state.blend_set("ALPHA")  # Text drawing (blf.draw) can reset blend state between badges.
    pts = _rounded_rect_verts(x, y, w, h, radius)
    cx, cy = x + w * 0.5, y + h * 0.5
    fan = [(cx, cy)] + pts + [pts[0]]
    shader.bind()
    shader.uniform_float("color", fill_rgba)
    batch_for_shader(shader, "TRI_FAN", {"pos": fan}).draw(shader)
    if border_rgba is not None:
        loop = pts + [pts[0]]
        gpu.state.line_width_set(1.0)
        shader.uniform_float("color", border_rgba)
        batch_for_shader(shader, "LINE_STRIP", {"pos": loop}).draw(shader)


def _wrap_line(font_id, text, max_w, *, rtl=False):
    """Wrap one logical text string to fit within ``max_w`` pixels."""
    if not text:
        return []
    meas = (lambda s: blf.dimensions(font_id, canvas_rtl.visual(s))[0]) if rtl else (lambda s: blf.dimensions(font_id, s)[0])
    if meas(text) <= max_w:
        return [text]
    sep = " · " if " · " in text else (" | " if " | " in text else " ")
    tokens = text.split(sep)
    lines, current = [], ""
    for tok in tokens:
        cand = tok if not current else (current + sep + tok)
        if meas(cand) <= max_w or not current:
            current = cand
        else:
            lines.append(current)
            current = tok
    if current:
        lines.append(current)
    return lines


def draw_hud_pill(region, title, hint="", *, position="top_center", accent_warn=False):
    """Draw a theme-aware translucent HUD pill clear of Blender's top-left stats (LTR & RTL safe)."""
    if region is None or region.width < 120 or region.height < 80:
        return
    scale = ui_scale()
    rtl = is_rtl()
    font_id = 0
    title_sz = max(11, int(round(13.0 * scale)))
    hint_sz = max(10, int(round(11.0 * scale)))
    pad_x = 14.0 * scale
    pad_y = 10.0 * scale
    line_gap = 5.0 * scale
    max_pill_w = max(180.0, min(region.width - 36.0 * scale, 720.0 * scale))
    max_text_w = max(120.0, max_pill_w - pad_x * 2.0 - 6.0 * scale)

    blf.size(font_id, title_sz)
    title_raw = _wrap_line(font_id, str(title or ""), max_text_w, rtl=rtl)
    title_lines = [canvas_rtl.visual(ln) for ln in title_raw] if rtl else title_raw
    title_h = max(title_sz * 1.25, blf.dimensions(font_id, "Ag")[1] + 2.0)
    max_w = max((blf.dimensions(font_id, ln)[0] for ln in title_lines), default=0.0)

    blf.size(font_id, hint_sz)
    hint_raw = _wrap_line(font_id, str(hint or ""), max_text_w, rtl=rtl) if hint else []
    hint_lines = [canvas_rtl.visual(ln) for ln in hint_raw] if rtl else hint_raw
    hint_h = max(hint_sz * 1.25, blf.dimensions(font_id, "Ag")[1] + 2.0)
    max_w = max(max_w, max((blf.dimensions(font_id, ln)[0] for ln in hint_lines), default=0.0))

    total_lines = len(title_lines) + len(hint_lines)
    if total_lines == 0:
        return
    pill_w = min(max_pill_w, max_w + pad_x * 2.0 + 8.0 * scale)
    content_h = len(title_lines) * title_h + len(hint_lines) * hint_h + max(0, total_lines - 1) * line_gap
    pill_h = content_h + pad_y * 2.0

    x = max(16.0 * scale, (region.width - pill_w) * 0.5)
    if position == "bottom_center":
        y = max(18.0 * scale, 22.0 * scale)
    else:
        y = max(16.0 * scale, region.height - pill_h - 16.0 * scale)

    prev_blend = gpu.state.blend_get()
    prev_depth = gpu.state.depth_test_get()
    try:
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        with tk.themed():
            _draw_rounded_box(
                shader, x, y, pill_w, pill_h, 9.0 * scale,
                tk.alpha(tk.CARD, 0.90), tk.alpha(tk.LINE, 0.85),
            )
            accent = tk.AMBER if accent_warn else tk.TEAL
            bar_x = (x + pill_w - 8.0 * scale) if rtl else (x + 5.0 * scale)
            _draw_rounded_box(
                shader, bar_x, y + 6.0 * scale, 3.0 * scale, max(8.0, pill_h - 12.0 * scale),
                1.5 * scale, accent,
            )
            left_x = x + pad_x + (0.0 if rtl else 4.0 * scale)
            right_x = x + pill_w - pad_x - (4.0 * scale if rtl else 0.0)
            cur_y = y + pill_h - pad_y
            blf.size(font_id, title_sz)
            blf.color(font_id, *tk.TEXT)
            for ln in title_lines:
                cur_y -= title_h
                lw = blf.dimensions(font_id, ln)[0] if rtl else 0.0
                blf.position(font_id, (right_x - lw) if rtl else left_x, cur_y + 2.0 * scale, 0)
                blf.draw(font_id, ln)
                cur_y -= line_gap
            blf.size(font_id, hint_sz)
            blf.color(font_id, *tk.SUBTITLE)
            for ln in hint_lines:
                cur_y -= hint_h
                lw = blf.dimensions(font_id, ln)[0] if rtl else 0.0
                blf.position(font_id, (right_x - lw) if rtl else left_x, cur_y + 2.0 * scale, 0)
                blf.draw(font_id, ln)
                cur_y -= line_gap
    finally:
        gpu.state.blend_set(prev_blend)
        gpu.state.depth_test_set(prev_depth)


def draw_slider_bar(region, title, hint, value, lo, hi, *, overshoot=False, left_label="", right_label=""):
    """Draw a visual on-viewport horizontal slider track inside a glass HUD pill."""
    if region is None or region.width < 160 or region.height < 110:
        return
    scale = ui_scale()
    font_id = 0
    title_sz = max(11, int(round(13.0 * scale)))
    hint_sz = max(10, int(round(11.0 * scale)))
    pad_x = 16.0 * scale
    pad_y = 12.0 * scale
    pill_w = max(260.0 * scale, min(region.width - 36.0 * scale, 520.0 * scale))
    track_h = 8.0 * scale
    blf.size(font_id, title_sz)
    title_h = max(title_sz * 1.25, blf.dimensions(font_id, "Ag")[1] + 2.0)
    blf.size(font_id, hint_sz)
    hint_lines = _wrap_line(font_id, str(hint or ""), pill_w - pad_x * 2.0)
    hint_h = max(hint_sz * 1.25, blf.dimensions(font_id, "Ag")[1] + 2.0)
    slider_block_h = 34.0 * scale
    pill_h = pad_y * 2.0 + title_h + 8.0 * scale + slider_block_h + len(hint_lines) * (hint_h + 3.0 * scale)

    x = max(16.0 * scale, (region.width - pill_w) * 0.5)
    y = max(16.0 * scale, region.height - pill_h - 18.0 * scale)

    span = max(1e-6, float(hi - lo))
    t_val = max(0.0, min(1.0, (float(value) - float(lo)) / span))
    t_zero = max(0.0, min(1.0, (0.0 - float(lo)) / span))
    t_one = max(0.0, min(1.0, (1.0 - float(lo)) / span))
    t_mid = max(0.0, min(1.0, (0.5 - float(lo)) / span))

    prev_blend = gpu.state.blend_get()
    prev_depth = gpu.state.depth_test_get()
    try:
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        with tk.themed():
            is_over = overshoot and (value < 0.0 or value > 1.0)
            _draw_rounded_box(
                shader, x, y, pill_w, pill_h, 10.0 * scale,
                tk.alpha(tk.CARD, 0.92), tk.alpha(tk.LINE, 0.90),
            )
            tx = x + pad_x
            tw = pill_w - pad_x * 2.0
            cur_y = y + pill_h - pad_y - title_h
            blf.size(font_id, title_sz)
            blf.color(font_id, *tk.TEXT)
            blf.position(font_id, tx, cur_y + 2.0 * scale, 0)
            blf.draw(font_id, str(title))

            track_y = cur_y - 16.0 * scale
            _draw_rounded_box(shader, tx, track_y, tw, track_h, track_h * 0.5, tk.INSET, tk.alpha(tk.LINE, 0.7))
            # Overshoot zones (amber tint outside 0..100%)
            if overshoot:
                if t_zero > 0.0:
                    _draw_rounded_box(shader, tx, track_y, tw * t_zero, track_h, track_h * 0.5, tk.alpha(tk.AMBER, 0.25))
                if t_one < 1.0:
                    _draw_rounded_box(
                        shader, tx + tw * t_one, track_y, tw * (1.0 - t_one), track_h,
                        track_h * 0.5, tk.alpha(tk.AMBER, 0.25),
                    )
            # Active fill from 0% (or center 50%) to current cursor
            fill_a = min(t_zero, t_val)
            fill_b = max(t_zero, t_val)
            fill_col = tk.AMBER if is_over else tk.TEAL
            if fill_b - fill_a > 1e-4:
                _draw_rounded_box(
                    shader, tx + tw * fill_a, track_y, tw * (fill_b - fill_a), track_h, track_h * 0.5, fill_col,
                )
            # Ticks at 0%, 50%, 100%
            shader.bind()
            shader.uniform_float("color", tk.alpha(tk.SUBTITLE, 0.75))
            gpu.state.line_width_set(1.5)
            ticks = []
            for tt in (t_zero, t_mid, t_one):
                px = tx + tw * tt
                ticks.extend([(px, track_y - 4.0 * scale), (px, track_y + track_h + 4.0 * scale)])
            batch_for_shader(shader, "LINES", {"pos": ticks}).draw(shader)
            # Knob
            kx = tx + tw * t_val
            kr = 7.0 * scale
            _draw_rounded_box(
                shader, kx - kr, track_y + track_h * 0.5 - kr, kr * 2.0, kr * 2.0, kr, fill_col, tk.TEXT,
            )
            # Left/right frame labels under track
            lbl_y = track_y - 14.0 * scale
            blf.size(font_id, max(9, int(round(10.0 * scale))))
            blf.color(font_id, *tk.MUTED)
            if left_label:
                blf.position(font_id, tx, lbl_y, 0)
                blf.draw(font_id, str(left_label))
            if right_label:
                rw = blf.dimensions(font_id, str(right_label))[0]
                blf.position(font_id, tx + tw - rw, lbl_y, 0)
                blf.draw(font_id, str(right_label))
            # Hint lines
            blf.size(font_id, hint_sz)
            blf.color(font_id, *tk.SUBTITLE)
            hy = lbl_y - 4.0 * scale
            for ln in hint_lines:
                hy -= hint_h
                blf.position(font_id, tx, hy, 0)
                blf.draw(font_id, ln)
                hy -= 3.0 * scale
    finally:
        gpu.state.blend_set(prev_blend)
        gpu.state.depth_test_set(prev_depth)
