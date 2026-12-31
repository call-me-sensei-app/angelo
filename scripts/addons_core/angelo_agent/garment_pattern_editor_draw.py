# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""GPU 2D Liquid-Glass renderer for Angelo's Split-Pane 2D Pattern CAD Editor."""

import math
import time

from .cloth_fabric_library import FABRIC_LIBRARY
from .garment_pattern_editor_layout import (
    FABRIC_PARAMS,
    OVERLAY_KEYS,
    OVERLAY_LABELS,
    SEAM_PALETTE,
    SNAP_KEYS,
    SNAP_LABELS,
    TEMPLATE_LABELS,
    TOOL_HINTS,
    TOOL_LABELS,
    TOOLS,
    editor_layout,
    seam_edge_polyline_indices,
    triangulate_polygon_2d,
)
from .garment_pattern_editor_audit import cached_canvas_audit, is_error_notice
from .garment_pattern_templates import PATTERN_TEMPLATES, edge_length_mm
from .ui_text import iface_, is_rtl, n_

SIM_BTN_LABELS = {
    "SIMULATE": n_("Simulate"),
    "PAUSE": n_("Pause"),
    "RESET": n_("Reset"),
    "SNAP_SAVE": n_("Snapshot"),
    "SNAP_RESTORE": n_("Restore"),
    "THICKEN_COL": n_("Thicken Col"),
}
BEH_LABELS = {"LINEAR": n_("Linear"), "NON_LINEAR": n_("KES NL")}
BTN_APPLY = n_("Apply")
BTN_CANCEL = n_("Cancel")
BTN_FIT = n_("Fit")
BTN_CONFIRM_TEMPLATE = n_("Switch?")
FOOTER_FMT = n_("{backend} · {panels}p · {seams}s · {verts}v · {stretch:.1f}% stretch · {ms:.1f} ms")
GRAB_BADGE_FMT = n_("{cur:.2f} / {cap:.1f} N")


def _fit_text(txt, max_w, font_sz):
    from . import chat_view

    tw = chat_view.measure(txt, font_sz, font=0, scale=1.0)
    while tw > max_w and len(txt) > 3:
        txt = txt[:-2] + "…"
        tw = chat_view.measure(txt, font_sz, font=0, scale=1.0)
    return txt, tw


def _draw_btn(rect, label, fill_col, text_col, font_sz, radius, border_col=None):
    from . import chat_view, ui_kit

    chat_view.shape(*rect, fill_col, radius)
    if border_col is not None:
        ui_kit.outline(rect, radius, 1.0, border_col)
    txt, tw = _fit_text(label, max(rect[2] - 8.0, 12.0), font_sz)
    chat_view.text(txt, rect[0] + 0.5 * (rect[2] - tw), rect[1] + 0.30 * rect[3], font_sz, text_col, font=0)


def _quad_tris(cx, cy, r):
    return [
        (cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r),
        (cx - r, cy - r), (cx + r, cy + r), (cx - r, cy + r),
    ]


def _draw_grid(crect, st, tk, poly_sh):
    from gpu_extras.batch import batch_for_shader

    rx, ry, rw, rh = crect
    wx0, wy0 = st.canvas_to_world_mm(rx, ry, crect)
    wx1, wy1 = st.canvas_to_world_mm(rx + rw, ry + rh, crect)
    step = 50.0 if st.zoom < 0.22 else (20.0 if st.zoom < 0.5 else 10.0)
    major = step * 5.0
    minor_pts, major_pts = [], []

    gx = math.floor(wx0 / step) * step
    while gx <= wx1:
        p0, p1 = st.world_mm_to_canvas((gx, wy0), crect), st.world_mm_to_canvas((gx, wy1), crect)
        (major_pts if (abs(gx % major) < 1e-3 or abs(gx) < 1e-3) else minor_pts).extend((p0, p1))
        gx += step

    gy = math.floor(wy0 / step) * step
    while gy <= wy1:
        p0, p1 = st.world_mm_to_canvas((wx0, gy), crect), st.world_mm_to_canvas((wx1, gy), crect)
        (major_pts if (abs(gy % major) < 1e-3 or abs(gy) < 1e-3) else minor_pts).extend((p0, p1))
        gy += step

    if minor_pts:
        poly_sh.uniform_float("lineWidth", 1.0)
        poly_sh.uniform_float("color", tk.alpha(tk.MUTED, 0.11))
        batch_for_shader(poly_sh, "LINES", {"pos": minor_pts}).draw(poly_sh)
    if major_pts:
        poly_sh.uniform_float("lineWidth", 1.1)
        poly_sh.uniform_float("color", tk.alpha(tk.MUTED, 0.24))
        batch_for_shader(poly_sh, "LINES", {"pos": major_pts}).draw(poly_sh)

    c0, c1 = st.world_mm_to_canvas((0.0, wy0), crect), st.world_mm_to_canvas((0.0, wy1), crect)
    poly_sh.uniform_float("lineWidth", 1.2)
    poly_sh.uniform_float("color", tk.alpha(tk.TEAL, 0.26))
    batch_for_shader(poly_sh, "LINES", {"pos": [c0, c1]}).draw(poly_sh)


def _draw_silhouette(crect, st, tk, poly_sh):
    from gpu_extras.batch import batch_for_shader

    if not st.overlays.get("SILHOUETTE") or len(st.silhouette_mm) < 3:
        return
    pts = [st.world_mm_to_canvas(p, crect) for p in st.silhouette_mm]
    poly_sh.uniform_float("lineWidth", 1.4)
    poly_sh.uniform_float("color", tk.alpha(tk.TEXT, 0.16))
    batch_for_shader(poly_sh, "LINE_STRIP", {"pos": pts + [pts[0]]}).draw(poly_sh)


def _draw_panels(crect, st, tk, flat_sh, poly_sh, scale):
    from gpu_extras.batch import batch_for_shader
    from . import chat_view

    ps = st.panels()
    audit = cached_canvas_audit(st)
    inv_panels = audit["inverted_panels"]
    handle_bg, handle_fg, handle_hi = [], [], []
    for pi, p in enumerate(ps):
        poly_mm = st.panel_world_outline_mm(pi)
        if len(poly_mm) < 3:
            continue
        spts = [st.world_mm_to_canvas(pt, crect) for pt in poly_mm]
        fab = st.panel_fabrics.get(str(p["id"])) or {}
        fc = fab.get("color") or (0.35, 0.45, 0.65, 1.0)
        is_act, is_inv = (pi == st.active_panel_idx), (str(p["id"]) in inv_panels)
        cx, cy, n = sum(q[0] for q in spts) / len(spts), sum(q[1] for q in spts) / len(spts), len(spts)

        # Ear-clipped concave fill prevents visual spillover across armhole / collar / L-notches.
        tris = triangulate_polygon_2d(spts)
        if tris:
            flat_sh.uniform_float("color", (0.95, 0.25, 0.25, 0.30) if is_inv else (fc[0], fc[1], fc[2], 0.34 if is_act else 0.22))
            batch_for_shader(flat_sh, "TRIS", {"pos": tris}).draw(flat_sh)

        poly_sh.uniform_float("lineWidth", 2.4 if (is_act or is_inv) else 1.4)
        poly_sh.uniform_float("color", tk.CORAL if is_inv else (tk.TEAL if is_act else (min(1.0, fc[0] + 0.35), min(1.0, fc[1] + 0.35), min(1.0, fc[2] + 0.35), 0.90)))
        batch_for_shader(poly_sh, "LINE_STRIP", {"pos": spts + [spts[0]]}).draw(poly_sh)

        if st.overlays.get("GRAIN"):
            ang = math.radians(float(p.get("grain_angle_deg") or 0.0))
            dx, dy = -math.sin(ang), math.cos(ang)
            alen = max(14.0 * scale, min(30.0 * scale, st.zoom * 85.0))
            p0, p1 = (cx - dx * alen * 0.5, cy - dy * alen * 0.5), (cx + dx * alen * 0.5, cy + dy * alen * 0.5)
            h_sz = 4.5 * scale
            hl = (p1[0] - (dx + dy * 0.65) * h_sz, p1[1] - (dy - dx * 0.65) * h_sz)
            hr = (p1[0] - (dx - dy * 0.65) * h_sz, p1[1] - (dy + dx * 0.65) * h_sz)
            poly_sh.uniform_float("lineWidth", 1.3)
            poly_sh.uniform_float("color", tk.alpha(tk.TEXT, 0.58))
            batch_for_shader(poly_sh, "LINES", {"pos": [p0, p1, p1, hl, p1, hr]}).draw(poly_sh)

        ox, oy = p.get("canvas_pos_mm") or (0.0, 0.0)
        for il in p.get("internal_lines") or ():
            lpts = [st.world_mm_to_canvas((float(q[0]) + float(ox), float(q[1]) + float(oy)), crect)
                    for q in il.get("points_mm") or ()]
            if len(lpts) >= 2:
                poly_sh.uniform_float("lineWidth", 1.6)
                poly_sh.uniform_float("color", tk.AMBER)
                batch_for_shader(poly_sh, "LINE_STRIP", {"pos": lpts}).draw(poly_sh)

        lbl = str(p["id"])
        tw = chat_view.measure(lbl, 10.0 * scale, font=0, scale=1.0)
        chat_view.text(lbl, cx - 0.5 * tw, cy + (10.0 * scale if st.overlays.get("GRAIN") else -4.0 * scale),
                       10.0 * scale, tk.TEXT if is_act else tk.alpha(tk.TEXT, 0.78), font=0)

        if st.overlays.get("DIMS") and (is_act or st.zoom >= 0.30):
            for ei in range(n):
                a_mm, b_mm = poly_mm[ei], poly_mm[(ei + 1) % n]
                a_px, b_px = spts[ei], spts[(ei + 1) % n]
                if math.hypot(b_px[0] - a_px[0], b_px[1] - a_px[1]) < 26.0 * scale:
                    continue
                d_mm = edge_length_mm(a_mm, b_mm)
                mx, my = 0.5 * (a_px[0] + b_px[0]), 0.5 * (a_px[1] + b_px[1])
                chat_view.text("%.0f" % d_mm, mx - 8.0 * scale, my + 2.0 * scale, 8.8 * scale, tk.alpha(tk.MUTED, 0.92), font=0)

        # Crisp 2D quad vertex handles (Apple Metal safe, Retina sharp).
        for vi, (sx, sy) in enumerate(spts):
            is_hi = (st.selected_vert == (pi, vi) or st.hover_vert == (pi, vi))
            if is_act or is_hi:
                r = (4.5 if is_hi else 2.8) * scale
                handle_bg.extend(_quad_tris(sx, sy, r + 1.2 * scale))
                (handle_hi if is_hi else handle_fg).extend(_quad_tris(sx, sy, r))

    if handle_bg:
        flat_sh.uniform_float("color", tk.alpha(tk.INK, 0.85))
        batch_for_shader(flat_sh, "TRIS", {"pos": handle_bg}).draw(flat_sh)
    if handle_fg:
        flat_sh.uniform_float("color", tk.TEAL)
        batch_for_shader(flat_sh, "TRIS", {"pos": handle_fg}).draw(flat_sh)
    if handle_hi:
        flat_sh.uniform_float("color", tk.AMBER)
        batch_for_shader(flat_sh, "TRIS", {"pos": handle_hi}).draw(flat_sh)


def _seam_side_polyline_px(st, panel_idx, edge_spec, internal_name, crect):
    if panel_idx is None:
        return None
    p = st.panels()[panel_idx]
    if internal_name:
        ox, oy = p.get("canvas_pos_mm") or (0.0, 0.0)
        for il in p.get("internal_lines") or ():
            if str(il.get("name")) == str(internal_name):
                pts = [st.world_mm_to_canvas((float(q[0]) + float(ox), float(q[1]) + float(oy)), crect)
                       for q in il.get("points_mm") or ()]
                return pts if len(pts) >= 2 else None
        return None
    poly = st.panel_world_outline_mm(panel_idx)
    idxs = seam_edge_polyline_indices(len(poly), edge_spec)
    return [st.world_mm_to_canvas(poly[i], crect) for i in idxs] if len(idxs) >= 2 else None


def _polyline_mid_and_dir(pts):
    segs = [math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1)]
    tot = sum(segs)
    if tot <= 1e-6:
        return pts[0], (1.0, 0.0)
    half, acc = 0.5 * tot, 0.0
    for i, sl in enumerate(segs):
        if acc + sl >= half or i == len(segs) - 1:
            t = (half - acc) / max(sl, 1e-6)
            mx = pts[i][0] + t * (pts[i + 1][0] - pts[i][0])
            my = pts[i][1] + t * (pts[i + 1][1] - pts[i][1])
            dx, dy = (pts[i + 1][0] - pts[i][0]) / max(sl, 1e-6), (pts[i + 1][1] - pts[i][1]) / max(sl, 1e-6)
            return (mx, my), (dx, dy)
        acc += sl
    return pts[0], (1.0, 0.0)


def _chevron_lines(mid, tangent, sign, sz):
    dx, dy = tangent[0] * sign, tangent[1] * sign
    nx, ny = -dy, dx
    tip = (mid[0] + dx * sz * 0.65, mid[1] + dy * sz * 0.65)
    b1 = (mid[0] - dx * sz * 0.45 + nx * sz * 0.55, mid[1] - dy * sz * 0.45 + ny * sz * 0.55)
    b2 = (mid[0] - dx * sz * 0.45 - nx * sz * 0.55, mid[1] - dy * sz * 0.45 - ny * sz * 0.55)
    return [tip, b1, tip, b2]


def _draw_seams(crect, st, tk, poly_sh, scale):
    from gpu_extras.batch import batch_for_shader
    from . import chat_view

    if not st.overlays.get("SEAMS"):
        return
    id_to_idx = {str(p["id"]): i for i, p in enumerate(st.panels())}
    bad_seams = cached_canvas_audit(st)["mismatched_seams"]
    for si, seam in enumerate(st.seams()):
        sid = str(seam.get("id") or f"seam_{si}")
        is_sel, bad_mm = (si == st.selected_seam_idx), bad_seams.get(sid)
        col = tk.CORAL if bad_mm is not None else (tk.AMBER if is_sel else SEAM_PALETTE[si % len(SEAM_PALETTE)])
        ia = id_to_idx.get(str(seam.get("panel_a")))
        ib = id_to_idx.get(str(seam.get("panel_b")))
        pa = _seam_side_polyline_px(st, ia, seam.get("edge_a"), seam.get("internal_line_a"), crect)
        pb = _seam_side_polyline_px(st, ib, seam.get("edge_b"), seam.get("internal_line_b"), crect)
        lw = 3.6 if (is_sel or bad_mm is not None) else 2.5
        poly_sh.uniform_float("lineWidth", lw)
        poly_sh.uniform_float("color", col)
        ma = mb = None
        if pa is not None:
            batch_for_shader(poly_sh, "LINE_STRIP", {"pos": pa}).draw(poly_sh)
            ma, ta = _polyline_mid_and_dir(pa)
            batch_for_shader(poly_sh, "LINES", {"pos": _chevron_lines(ma, ta, 1.0, 5.5 * scale)}).draw(poly_sh)
        if pb is not None:
            batch_for_shader(poly_sh, "LINE_STRIP", {"pos": pb}).draw(poly_sh)
            mb, tb = _polyline_mid_and_dir(pb)
            rev_sign = -1.0 if seam.get("reversed") is True else 1.0
            batch_for_shader(poly_sh, "LINES", {"pos": _chevron_lines(mb, tb, rev_sign, 5.5 * scale)}).draw(poly_sh)
        if ma is not None and mb is not None:
            poly_sh.uniform_float("lineWidth", 1.8 if is_sel else 1.0)
            poly_sh.uniform_float("color", (col[0], col[1], col[2], 0.72 if is_sel else 0.34))
            batch_for_shader(poly_sh, "LINES", {"pos": [ma, mb]}).draw(poly_sh)
            if is_sel or bad_mm is not None:
                kx, ky = 0.5 * (ma[0] + mb[0]), 0.5 * (ma[1] + mb[1])
                tag = ("%s Δ%.1fmm" % (sid, bad_mm)) if bad_mm is not None else ("%s · %s" % (sid, str(seam.get("seam_kind", "STITCH"))))
                tw = chat_view.measure(tag, 9.0 * scale, font=0, scale=1.0) + 10.0 * scale
                chat_view.shape(kx - 0.5 * tw, ky - 8.0 * scale, tw, 16.0 * scale, tk.CARD, 4.0 * scale)
                chat_view.text(tag, kx - 0.5 * tw + 5.0 * scale, ky - 4.0 * scale, 9.0 * scale, tk.CORAL if bad_mm is not None else tk.AMBER, font=0)

    for tag, edge_ref, col in (("SEW", st.sew_first, tk.AMBER), ("HOV", st.hover_edge, tk.TEAL)):
        if edge_ref is None:
            continue
        pi, ei = edge_ref
        if pi < len(st.panels()):
            n = len(st.panels()[pi]["outline_mm"])
            ep = _seam_side_polyline_px(st, pi, (ei % n, (ei + 1) % n), None, crect)
            if ep is not None:
                poly_sh.uniform_float("lineWidth", 3.5 if tag == "SEW" else 2.4)
                poly_sh.uniform_float("color", col)
                batch_for_shader(poly_sh, "LINE_STRIP", {"pos": ep}).draw(poly_sh)


def _draw_draft_and_snap(crect, st, tk, flat_sh, poly_sh, scale):
    from gpu_extras.batch import batch_for_shader

    if st.draft_pts_mm:
        pts = [st.world_mm_to_canvas(p, crect) for p in st.draft_pts_mm]
        if len(pts) >= 2:
            poly_sh.uniform_float("lineWidth", 2.2)
            poly_sh.uniform_float("color", tk.AMBER)
            batch_for_shader(poly_sh, "LINE_STRIP", {"pos": pts}).draw(poly_sh)
        if st.cursor_mm is not None:
            cur_px = st.world_mm_to_canvas(st.cursor_mm, crect)
            poly_sh.uniform_float("lineWidth", 1.5)
            poly_sh.uniform_float("color", tk.alpha(tk.AMBER, 0.70))
            batch_for_shader(poly_sh, "LINES", {"pos": [pts[-1], cur_px]}).draw(poly_sh)
            if st.tool == "DRAW_PANEL" and len(pts) >= 3 and math.hypot(cur_px[0] - pts[0][0], cur_px[1] - pts[0][1]) <= 14.0 * scale:
                poly_sh.uniform_float("color", tk.TEAL)
                batch_for_shader(poly_sh, "LINES", {"pos": [cur_px, pts[0]]}).draw(poly_sh)
        tris = [v for (px, py) in pts for v in _quad_tris(px, py, 3.2 * scale)]
        flat_sh.uniform_float("color", tk.AMBER)
        batch_for_shader(flat_sh, "TRIS", {"pos": tris}).draw(flat_sh)

    if st.snap_target_mm is not None and (st.dragging == "VERT" or st.tool in ("DRAW_PANEL", "INTERNAL_LINE")):
        sx, sy = st.world_mm_to_canvas(st.snap_target_mm, crect)
        r = 6.5 * scale
        poly_sh.uniform_float("lineWidth", 1.5)
        poly_sh.uniform_float("color", tk.TEAL)
        batch_for_shader(poly_sh, "LINES", {"pos": [(sx - r, sy), (sx + r, sy), (sx, sy - r), (sx, sy + r)]}).draw(poly_sh)


def _draw_inspector(ly, st, tk, scale):
    from . import chat_view, ui_kit

    chat_view.shape(*ly["inspector"], tk.PANEL, 8.0 * scale)
    ui_kit.outline(ly["inspector"], 8.0 * scale, 1.0, tk.EDGE)
    fs = 10.5 * scale

    for key, rect in ly["sim_btns"].items():
        if key == "SIMULATE":
            lbl = iface_(SIM_BTN_LABELS["PAUSE" if st.sim_running else "SIMULATE"])
            fill, tc = (tk.AMBER if st.sim_running else tk.TEAL), tk.INK
        elif key == "THICKEN_COL":
            lbl = iface_(SIM_BTN_LABELS[key])
            fill = tk.TEAL_SOFT if st.thicken_collision_only else tk.LINE
            tc = tk.TEAL if st.thicken_collision_only else tk.TEXT
        else:
            lbl = iface_(SIM_BTN_LABELS[key])
            fill, tc = tk.LINE, tk.TEXT
        _draw_btn(rect, lbl, fill, tc, fs, 5.0 * scale)

    ap, fab = st.active_panel(), st.active_fabric()
    p_lbl = ("< %s >" % ap["id"]) if ap is not None else "—"
    fspec = FABRIC_LIBRARY.get(fab["fabric_preset"])
    f_name = iface_(fspec.label) if fspec is not None else fab["fabric_preset"].replace("_", " ").title()
    _draw_btn(ly["panel_nav"], p_lbl, tk.LINE, tk.TEXT, fs, 5.0 * scale)
    _draw_btn(ly["fabric_nav"], "< %s >" % f_name, tk.LINE, tk.TEXT, fs, 5.0 * scale)

    for bkey, rect in ly["behavior_btns"].items():
        act = (fab.get("behavior") == bkey)
        _draw_btn(rect, iface_(BEH_LABELS[bkey]), tk.TEAL_SOFT if act else tk.LINE,
                  tk.TEAL if act else tk.TEXT, 10.0 * scale, 5.0 * scale)

    for pspec in FABRIC_PARAMS:
        pkey, plbl, _step, fmt = pspec[0], pspec[1], pspec[2], pspec[3]
        cell = ly["param_cells"][pkey]
        bx, by, bw, bh = cell["box"]
        is_scrub = (st.dragging == "SCRUB" and st.scrub_param == pkey)
        chat_view.shape(bx, by, bw, bh, tk.TEAL_SOFT if is_scrub else tk.alpha(tk.LINE, 0.65), 5.0 * scale)
        if is_scrub:
            ui_kit.outline((bx, by, bw, bh), 5.0 * scale, 1.2, tk.TEAL)
        lbl_txt, _ = _fit_text(iface_(plbl), max(bw - 8.0 * scale, 20.0), 8.6 * scale)
        chat_view.text(lbl_txt, bx + 4.0 * scale, by + bh - 12.5 * scale, 8.6 * scale, tk.TEXT if is_scrub else tk.MUTED, font=0)
        val_txt = fmt.format(float(fab.get(pkey, 0.0)))
        tw = chat_view.measure(val_txt, 10.0 * scale, font=0, scale=1.0)
        chat_view.text(val_txt, bx + 0.5 * (bw - tw), by + 5.0 * scale, 10.0 * scale, tk.TEXT, font=0)
        _draw_btn(cell["minus"], "-", tk.LINE, tk.TEXT, 10.0 * scale, 4.0 * scale)
        _draw_btn(cell["plus"], "+", tk.LINE, tk.TEXT, 10.0 * scale, 4.0 * scale)


def draw_pattern_editor_overlay(op, context):
    """SpaceView3D POST_PIXEL draw handler for Angelo's Split-Pane 2D Pattern CAD Editor."""
    import bpy
    import gpu
    from . import chat_view, ui_kit, ui_tokens as tk

    if bpy.app.background or context.region is None or context.region.session_uid != op._region_uid:
        return
    region = context.region
    scale = float(getattr(getattr(getattr(context, "preferences", None), "system", None), "ui_scale", 1.0) or 1.0)
    ly = editor_layout(region.width, region.height, scale, rtl=is_rtl())
    op._layout, st = ly, op._state
    if not op._fitted:
        st.fit_view(ly["canvas"])
        op._fitted = True

    with tk.themed():
        gpu.state.blend_set("ALPHA")
        try:
            chat_view.shape(*ly["pane"], tk.CARD, 12.0 * scale)
            ui_kit.outline(ly["pane"], 12.0 * scale, 1.2, tk.EDGE)

            for k in TOOLS:
                act = (st.tool == k)
                _draw_btn(ly["tools"][k], iface_(TOOL_LABELS[k]), tk.TEAL_SOFT if act else tk.LINE,
                          tk.TEAL if act else tk.TEXT, 10.6 * scale, 6.0 * scale)
            tkey = PATTERN_TEMPLATES[st.template_idx % len(PATTERN_TEMPLATES)]
            armed = time.monotonic() < float(st.template_confirm_until)
            _draw_btn(ly["template_btn"], iface_(BTN_CONFIRM_TEMPLATE if armed else TEMPLATE_LABELS[tkey]),
                      tk.AMBER if armed else tk.LINE, tk.INK if armed else tk.TEXT, 10.4 * scale, 6.0 * scale)
            _draw_btn(ly["cancel_btn"], iface_(BTN_CANCEL), tk.LINE, tk.TEXT, 10.6 * scale, 6.0 * scale)
            _draw_btn(ly["apply_btn"], iface_(BTN_APPLY), tk.TEAL, tk.INK, 10.6 * scale, 6.0 * scale)

            for k in SNAP_KEYS:
                on = bool(st.snap_flags.get(k))
                _draw_btn(ly["snaps"][k], iface_(SNAP_LABELS[k]), tk.TEAL_SOFT if on else tk.LINE,
                          tk.TEAL if on else tk.MUTED, 9.5 * scale, 5.0 * scale)
            for k in OVERLAY_KEYS:
                on = bool(st.overlays.get(k))
                _draw_btn(ly["overlays"][k], iface_(OVERLAY_LABELS[k]), tk.TEAL_SOFT if on else tk.LINE,
                          tk.TEAL if on else tk.MUTED, 9.5 * scale, 5.0 * scale)
            _draw_btn(ly["fit_btn"], iface_(BTN_FIT), tk.LINE, tk.TEXT, 9.5 * scale, 5.0 * scale)

            crect = ly["canvas"]
            chat_view.shape(*crect, tk.PANEL, 8.0 * scale)
            ui_kit.outline(crect, 8.0 * scale, 1.0, tk.EDGE)
            vp = gpu.state.viewport_get()
            gpu.state.scissor_test_set(True)
            gpu.state.scissor_set(int(crect[0]) + 1, int(crect[1]) + 1, max(1, int(crect[2]) - 2), max(1, int(crect[3]) - 2))
            try:
                flat_sh = gpu.shader.from_builtin("UNIFORM_COLOR")
                poly_sh = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
                poly_sh.uniform_float("viewportSize", vp[2:])
                _draw_grid(crect, st, tk, poly_sh)
                _draw_silhouette(crect, st, tk, poly_sh)
                _draw_panels(crect, st, tk, flat_sh, poly_sh, scale)
                _draw_seams(crect, st, tk, poly_sh, scale)
                _draw_draft_and_snap(crect, st, tk, flat_sh, poly_sh, scale)
            finally:
                gpu.state.scissor_test_set(False)

            # Contextual tool hint / hover tooltip at top of 2D canvas.
            hint_raw = st.hover_tooltip or iface_(TOOL_HINTS[st.tool])
            hint_txt, _ = _fit_text(hint_raw, max(crect[2] - 16.0 * scale, 40.0), 9.0 * scale)
            chat_view.text(hint_txt, crect[0] + 8.0 * scale, crect[1] + crect[3] - 14.0 * scale, 9.0 * scale, tk.alpha(tk.MUTED, 0.90), font=0)

            # Separate floating transient toast inside canvas bottom-left so telemetry never vanishes!
            toast = st.active_notice()
            if toast:
                is_err = is_error_notice(toast)
                t_txt, t_w = _fit_text(toast, max(crect[2] - 28.0 * scale, 40.0), 9.6 * scale)
                bx, by = crect[0] + 8.0 * scale, crect[1] + 8.0 * scale
                chat_view.shape(bx, by, t_w + 14.0 * scale, 20.0 * scale, tk.CARD, 5.0 * scale)
                ui_kit.outline((bx, by, t_w + 14.0 * scale, 20.0 * scale), 5.0 * scale, 1.0, tk.CORAL if is_err else tk.TEAL)
                chat_view.text(t_txt, bx + 7.0 * scale, by + 5.0 * scale, 9.6 * scale, tk.CORAL if is_err else tk.TEXT, font=0)

            _draw_inspector(ly, st, tk, scale)

            st_info, audit = st.sim_stats, cached_canvas_audit(st)
            stretch_pct = max(0.0, (float(st_info.get("p95_stretch", 1.0)) - 1.0) * 100.0)
            foot_raw = iface_(
                FOOTER_FMT, backend=st_info.get("backend", "CPU"), panels=len(st.panels()),
                seams=len(st.seams()), verts=int(st_info.get("verts", 0)),
                stretch=stretch_pct, ms=float(st_info.get("step_ms", 0.0)),
            )
            if audit["warning_count"] or audit["error_count"] or st_info.get("crossings") or st_info.get("kes_extrap"):
                foot_raw += " · !%dw/%dx/%dkes" % (audit["warning_count"] + audit["error_count"], int(st_info.get("crossings", 0)), int(st_info.get("kes_extrap", 0)))  # i18n: compact telemetry counter suffix
            foot_txt, _ = _fit_text(foot_raw, max(ly["footer"][2] - 8.0 * scale, 40.0), 9.8 * scale)
            chat_view.text(foot_txt, ly["footer"][0] + 4.0 * scale, ly["footer"][1] + 6.0 * scale, 9.8 * scale, tk.MUTED, font=0)

            # 3D force-limited grab visual marker (projected into the 3D preview pane).
            if st.grab_active and st.grab_point is not None and context.region_data is not None:
                from bpy_extras import view3d_utils
                from gpu_extras.batch import batch_for_shader
                from mathutils import Vector

                p2 = view3d_utils.location_3d_to_region_2d(region, context.region_data, Vector(st.grab_point))
                t_pt = st.grab_target if st.grab_target is not None else st.grab_point
                t2 = view3d_utils.location_3d_to_region_2d(region, context.region_data, Vector(t_pt))
                if p2 is not None and t2 is not None:
                    sat = bool(st.grab_saturated)
                    col_mag = (0.96, 0.24, 0.74, 0.96)
                    poly_sh = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
                    poly_sh.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
                    poly_sh.uniform_float("lineWidth", 2.4 if sat else 1.8)
                    poly_sh.uniform_float("color", col_mag if sat else tk.TEAL)
                    batch_for_shader(poly_sh, "LINES", {"pos": [(float(p2.x), float(p2.y)), (float(t2.x), float(t2.y))]}).draw(poly_sh)
                    r_dot, r_cur = 5.5 * scale, 3.5 * scale
                    chat_view.shape(float(p2.x) - r_dot, float(p2.y) - r_dot, 2.0 * r_dot, 2.0 * r_dot, col_mag, r_dot)
                    chat_view.shape(float(t2.x) - r_cur, float(t2.y) - r_cur, 2.0 * r_cur, 2.0 * r_cur, (0.96, 0.98, 1.0, 0.95), r_cur)
                    badge = iface_(GRAB_BADGE_FMT, cur=float(st.grab_force_n), cap=float(st.grab_max_force_n))
                    bw = chat_view.measure(badge, 9.5 * scale, font=0, scale=1.0) + 12.0 * scale
                    bh = 18.0 * scale
                    bx, by = float(t2.x) + 10.0 * scale, float(t2.y) + 8.0 * scale
                    chat_view.shape(bx, by, bw, bh, tk.CARD, 5.0 * scale)
                    ui_kit.outline((bx, by, bw, bh), 5.0 * scale, 1.0, tk.CORAL if sat else tk.TEAL)
                    chat_view.text(badge, bx + 6.0 * scale, by + 4.0 * scale, 9.5 * scale, tk.CORAL if sat else tk.TEXT, font=0)
        finally:
            gpu.state.blend_set("NONE")
