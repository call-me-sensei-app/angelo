# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reusable studio artist widgets for card_kit/ui_kit: Slider, Reorderable Stack Row, Swatch Strip & Progress Bar (NO_NUMPY_OK)."""

from . import ui_kit as kit, ui_tokens as tk
from .ui_text import iface_, n_

STOP_LABEL = n_("Stop")


def _clamp01(v):
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else float(v))


@kit.blending
def draw_slider(view, rect, scale, ui, *, label, value, lo, hi, unit="", action="slider", key="", enabled=True, **_extra):
    """Draw a studio numeric parameter slider with active teal fill, thumb, value readout & -/+ nudge pills."""
    x, y, w, h = rect
    s = scale
    frac = _clamp01((float(value) - float(lo)) / max(1e-6, float(hi) - float(lo)))
    lbl_sz = 11.5 * s
    fval = float(value)
    is_int_slider = (
        isinstance(value, int) and not isinstance(value, bool)
        and isinstance(lo, int) and not isinstance(lo, bool)
        and isinstance(hi, int) and not isinstance(hi, bool)
    )
    dec = (not is_int_slider) and (
        abs(float(hi) - float(lo)) <= 10.0
        or unit.strip() in ("mm", "ct", "cm", "m")
        or abs(fval - round(fval)) > 1e-4
    )
    val_txt = f"{fval:.2f}{unit}" if dec else f"{fval:.0f}{unit}"

    # Top row: label left, numeric readout right
    top_y = y + h - 14.5 * s
    kit.text(view, label, x, top_y, lbl_sz, tk.TEXT if enabled else tk.MUTED)
    vw = kit.measure(view, val_txt, lbl_sz, mono=True)
    kit.text(view, val_txt, x + w - vw, top_y, lbl_sz, tk.TEAL if enabled else tk.MUTED, font=view._mono)

    # Bottom row: [-] [====O----] [+]
    btn_w = 20.0 * s
    track_h = 8.0 * s
    bar_y = y + 3.0 * s
    bar_h = 18.0 * s
    st_m = kit.state_for(ui, f"{action}_dec", key, enabled)
    st_p = kit.state_for(ui, f"{action}_inc", key, enabled)
    st_t = kit.state_for(ui, action, key, enabled)
    hov = getattr(ui, "hover", None)
    track_hov = st_t.hover or (isinstance(hov, tuple) and len(hov) == 2 and hov[0] == f"{action}_set"
                               and isinstance(hov[1], tuple) and hov[1][0] == key)

    # Decrement pill
    c_m = tk.LINE_HOVER if st_m.hover else tk.LINE
    view.shape(x, bar_y, btn_w, bar_h, c_m, 4.0 * s)
    kit.text(view, "-", x + 7.0 * s, bar_y + 3.5 * s, 12.0 * s, tk.TEXT if enabled else tk.MUTED)

    # Increment pill
    px = x + w - btn_w
    c_p = tk.LINE_HOVER if st_p.hover else tk.LINE
    view.shape(px, bar_y, btn_w, bar_h, c_p, 4.0 * s)
    kit.text(view, "+", px + 6.0 * s, bar_y + 3.5 * s, 12.0 * s, tk.TEXT if enabled else tk.MUTED)

    # Center track + teal fill + thumb
    tx = x + btn_w + 6.0 * s
    tw = max(24.0 * s, w - 2.0 * btn_w - 12.0 * s)
    ty = bar_y + (bar_h - track_h) * 0.5
    view.shape(tx, ty, tw, track_h, tk.LINE_HOVER if track_hov else tk.LINE, track_h * 0.5)
    fill_w = max(track_h, tw * frac)
    view.shape(tx, ty, fill_w, track_h, tk.TEAL if enabled else tk.MUTED, track_h * 0.5)
    thumb_r = 6.0 * s
    thumb_cx = tx + tw * frac
    view.shape(thumb_cx - thumb_r, ty + track_h * 0.5 - thumb_r, thumb_r * 2.0, thumb_r * 2.0,
               tk.TEXT if (track_hov or st_t.pressed) else tk.INK, thumb_r)
    if st_t.focus:
        kit.focus_ring(view, (tx, bar_y, tw, bar_h), 4.0 * s, s)


@kit.blending
def draw_stack_row(view, rect, scale, ui, *, key, title, subtitle="", visible=True, blend_label="",
                   opacity=1.0, selected=False, **_extra):
    """Draw a studio layer/stack row with visibility toggle, blend pill, inline opacity bar & reorder/delete buttons."""
    x, y, w, h = rect
    s = scale
    bg = tk.TEAL_SOFT if selected else tk.LINE
    view.shape(x, y, w, h, bg, 6.0 * s)

    # Visibility dot/pill on left (with hover/pressed feedback)
    vis_w = 22.0 * s
    st_v = kit.state_for(ui, "layer_vis", key, True)
    vis_col = tk.TEAL if visible else tk.MUTED
    vis_bg = tk.alpha(vis_col, 0.42 if (st_v.hover or st_v.pressed) else 0.25)
    view.shape(x + 5.0 * s, y + 6.0 * s, vis_w, h - 12.0 * s, vis_bg, 4.0 * s)
    kit.text(view, "O" if visible else "-", x + 12.0 * s, y + 8.0 * s, 10.5 * s, vis_col, font=view._mono)

    # Title + blend badge
    tx = x + vis_w + 11.0 * s
    kit.text(view, title, tx, y + h - 15.0 * s, 11.5 * s, tk.TEXT if visible else tk.MUTED)
    sub_line = f"{blend_label}  {int(round(_clamp01(opacity) * 100))}%" if blend_label else subtitle
    if sub_line:
        kit.text(view, sub_line, tx, y + 4.0 * s, 9.8 * s, tk.MUTED)

    # Action mini-buttons on right: Up, Down, Delete (each with hover/pressed state)
    bw = 18.0 * s
    gap = 3.0 * s
    bx = x + w - (bw * 3.0 + gap * 2.0 + 6.0 * s)
    for idx, (sym, act_n) in enumerate((("^", "layer_up"), ("v", "layer_down"), ("x", "layer_remove"))):
        rx = bx + idx * (bw + gap)
        st_b = kit.state_for(ui, act_n, key, True)
        b_col = tk.TEAL_SOFT if st_b.pressed else (tk.LINE_HOVER if st_b.hover else tk.LINE)
        view.shape(rx, y + 6.0 * s, bw, h - 12.0 * s, b_col, 3.0 * s)
        kit.text(view, sym, rx + 5.5 * s, y + 8.0 * s, 10.0 * s, tk.CORAL if sym == "x" else tk.TEXT, font=view._mono)


@kit.blending
def draw_swatch_strip(view, rect, scale, ui, *, items, selected, action="swatch", **_extra):
    """Draw a horizontal row of clickable color/material swatches with active teal ring."""
    x, y, w, h = rect
    s = scale
    n = max(1, len(items))
    gap = 6.0 * s
    sw = max(24.0 * s, (w - gap * (n - 1)) / n)
    for idx, item in enumerate(items):
        val, lbl, rgba = item
        sx = x + idx * (sw + gap)
        is_sel = (val == selected)
        st = kit.state_for(ui, action, val, True)
        if is_sel:
            kit.focus_ring(view, (sx, y, sw, h), 4.0 * s, s)
        elif st.hover:
            view.shape(sx, y, sw, h, tk.LINE_HOVER, 4.0 * s)
        col = (float(rgba[0]), float(rgba[1]), float(rgba[2]), 1.0)
        view.shape(sx + 2.0 * s, y + 12.0 * s, max(8.0 * s, sw - 4.0 * s), max(10.0 * s, h - 14.0 * s), col, 3.0 * s)
        max_tw = max(12.0 * s, sw - 4.0 * s)
        disp = lbl
        while len(disp) > 2 and kit.measure(view, disp, 9.5 * s) > max_tw:
            disp = disp[:-2] + "…"
        kit.text(view, disp, sx + 2.0 * s, y + 1.0 * s, 9.5 * s, tk.TEXT if is_sel else tk.MUTED)


@kit.blending
def draw_progress_bar(view, rect, scale, ui, *, label, fraction, cancel_action=None, **_extra):
    """Draw a non-blocking progress bar with % indicator and optional Cancel hit."""
    x, y, w, h = rect
    s = scale
    frac = _clamp01(fraction)
    pct = f"{int(round(frac * 100))}%"
    kit.text(view, label, x, y + h - 13.0 * s, 11.0 * s, tk.TEXT)
    pw = kit.measure(view, pct, 11.0 * s, mono=True)
    kit.text(view, pct, x + w - pw, y + h - 13.0 * s, 11.0 * s, tk.TEAL, font=view._mono)
    bar_w = w - (54.0 * s if cancel_action else 0.0)
    view.shape(x, y + 3.0 * s, bar_w, 8.0 * s, tk.LINE, 4.0 * s)
    view.shape(x, y + 3.0 * s, max(8.0 * s, bar_w * frac), 8.0 * s, tk.TEAL, 4.0 * s)
    if cancel_action:
        cx = x + bar_w + 6.0 * s
        st_c = kit.state_for(ui, cancel_action, None, True)
        c_col = tk.alpha(tk.CORAL, 0.8 if st_c.pressed else 1.0) if (st_c.hover or st_c.pressed) else tk.alpha(tk.CORAL, 0.88)
        view.shape(cx, y, 48.0 * s, 16.0 * s, c_col, 4.0 * s)
        kit.text(view, iface_(STOP_LABEL), cx + 10.0 * s, y + 2.5 * s, 10.0 * s, tk.INK)


def register_studio_widgets():
    """Register all 4 reusable artist widgets into ui_kit."""
    kit.register_component("slider", draw_slider)
    kit.register_component("stack_row", draw_stack_row)
    kit.register_component("swatch_strip", draw_swatch_strip)
    kit.register_component("progress_bar", draw_progress_bar)


register_studio_widgets()
