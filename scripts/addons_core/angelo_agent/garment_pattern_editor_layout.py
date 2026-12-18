# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python layout, geometry, triangulation & localized UI constants for Angelo's 2D Pattern CAD Editor (``NO_NUMPY_OK``)."""

import math

from .ui_text import n_

TOOLS = ("SELECT", "DRAW_PANEL", "SEW_EDGES", "INTERNAL_LINE")
TOOL_LABELS = {
    "SELECT": n_("Select"),
    "DRAW_PANEL": n_("Draw"),
    "SEW_EDGES": n_("Sew"),
    "INTERNAL_LINE": n_("Line"),
}
TOOL_HINTS = {
    "SELECT": n_("Drag vert/panel · RMB edge: +Vert · X: Del · Click seam + R/K/X · Space: Sim · Ctrl+Z: Undo"),
    "DRAW_PANEL": n_("Click to place corners · Click start or RMB/Enter to close panel · Esc: Cancel draft"),
    "SEW_EDGES": n_("Click 1st edge then 2nd edge to sew · R: Reverse · K: Kind (Stitch/Zip/Btn/Fold) · X: Delete"),
    "INTERNAL_LINE": n_("Click 2+ points inside active panel · RMB/Enter to finish stitch/fold line"),
}
SNAP_KEYS = ("POINT", "EDGE", "GUIDE", "GRID")
SNAP_LABELS = {"POINT": n_("Pt"), "EDGE": n_("Ed"), "GUIDE": n_("Gd"), "GRID": n_("Gr")}
SNAP_TOOLTIPS = {
    "POINT": n_("Snap to pattern vertices (hold Shift to bypass)"),
    "EDGE": n_("Snap to pattern boundary edges"),
    "GUIDE": n_("Snap to axis alignment guides & centerline"),
    "GRID": n_("Snap to 10 mm drafting grid"),
}
OVERLAY_KEYS = ("DIMS", "GRAIN", "SEAMS", "SILHOUETTE")
OVERLAY_LABELS = {"DIMS": n_("mm"), "GRAIN": n_("Grain"), "SEAMS": n_("Seams"), "SILHOUETTE": n_("Body")}
TEMPLATE_LABELS = {
    "PULLOVER_HOODIE": n_("Hoodie"),
    "TAILORED_JACKET": n_("Jacket"),
    "PLEATED_DRESS": n_("Dress"),
    "CARGO_PANTS": n_("Pants"),
}
PATTERN_TEMPLATE_CHOICES = (
    ("PULLOVER_HOODIE", n_("Pullover Hoodie (11 Panels)")),
    ("TAILORED_JACKET", n_("Tailored Jacket (6 Panels)")),
    ("PLEATED_DRESS", n_("Pleated Dress (4 Panels)")),
    ("CARGO_PANTS", n_("Cargo Trousers (6 Panels)")),
)

# Parametric KES-inspired fabric controls: (key, label, step, fmt, log_scale).
FABRIC_PARAMS = (
    ("gsm", n_("Weight (g/m²)"), 15.0, "{:.0f}", False),
    ("thickness_mm", n_("Thickness (mm)"), 0.15, "{:.2f}", False),
    ("stretch_warp_nm", n_("Warp (N/m)"), 50.0, "{:.0f}", True),
    ("stretch_weft_nm", n_("Weft (N/m)"), 50.0, "{:.0f}", True),
    ("shear_nm", n_("Shear (N/m)"), 25.0, "{:.0f}", True),
    ("bend_warp_unm", n_("Bend (µN·m)"), 10.0, "{:.1f}", True),
    ("puckering", n_("Puckering"), 0.08, "{:.2f}", False),
    ("elastic_shrink", n_("Elastic"), 0.02, "{:.2f}", False),
)

SEAM_PALETTE = (
    (0.95, 0.36, 0.36, 0.95), (0.28, 0.82, 0.95, 0.95), (0.98, 0.72, 0.24, 0.95),
    (0.42, 0.90, 0.48, 0.95), (0.86, 0.45, 0.96, 0.95), (0.98, 0.52, 0.22, 0.95),
    (0.32, 0.62, 0.98, 0.95), (0.96, 0.40, 0.72, 0.95), (0.64, 0.92, 0.32, 0.95),
    (0.38, 0.92, 0.76, 0.95),
)

DEFAULT_SILHOUETTE_MM = (
    (0.0, 620.0), (58.0, 608.0), (72.0, 560.0), (54.0, 500.0), (195.0, 465.0),
    (255.0, 395.0), (355.0, 210.0), (380.0, 90.0), (335.0, 72.0), (240.0, 240.0),
    (175.0, 325.0), (155.0, 145.0), (140.0, 0.0), (175.0, -145.0), (155.0, -480.0),
    (95.0, -760.0), (38.0, -760.0), (22.0, -210.0), (0.0, -195.0),
    (-22.0, -210.0), (-38.0, -760.0), (-95.0, -760.0), (-155.0, -480.0),
    (-175.0, -145.0), (-140.0, 0.0), (-155.0, 145.0), (-175.0, 325.0),
    (-240.0, 240.0), (-335.0, 72.0), (-380.0, 90.0), (-355.0, 210.0),
    (-255.0, 395.0), (-195.0, 465.0), (-54.0, 500.0), (-72.0, 560.0),
    (-58.0, 608.0),
)


def clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)


def in_rect(rect, x, y):
    rx, ry, rw, rh = rect
    return rx <= x <= rx + rw and ry <= y <= ry + rh


def panel_bounds_mm(outline_mm):
    xs, ys = [float(p[0]) for p in outline_mm], [float(p[1]) for p in outline_mm]
    return (min(xs), min(ys), max(xs), max(ys))


def auto_canvas_positions(panels):
    """Assign neat, guaranteed non-overlapping 2D drafting sheet positions (mm)."""
    slots = {
        "TORSO_FRONT": (0.0, 60.0), "WAIST_FRONT": (0.0, -355.0),
        "POCKET_FRONT": (-580.0, 505.0),
        "TORSO_BACK": (660.0, 60.0), "WAIST_BACK": (660.0, -355.0),
        "HOOD_L": (-145.0, 575.0), "HOOD_R": (165.0, 575.0),
        "ARM_L": (-580.0, 45.0), "ARM_R": (1240.0, 45.0),
        "CUFF_L": (-580.0, -355.0), "CUFF_R": (1240.0, -355.0),
        "LEG_L": (-320.0, -20.0), "LEG_R": (320.0, -20.0),
        "POCKET_LEG_L": (-760.0, -40.0), "POCKET_LEG_R": (760.0, -40.0),
    }
    used = {}
    for idx, p in enumerate(panels):
        if isinstance(p.get("canvas_pos_mm"), (list, tuple)) and len(p["canvas_pos_mm"]) == 2:
            continue
        pl = str(p.get("placement") or "CUSTOM").upper()
        base = slots.get(pl) or ((idx % 3) * 560.0 - 560.0, 340.0 - (idx // 3) * 520.0)
        count = used.get(pl, 0)
        used[pl] = count + 1
        x0, y0, x1, y1 = panel_bounds_mm(p["outline_mm"])
        cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        dx = count * (max(x1 - x0, 200.0) + 80.0)
        p["canvas_pos_mm"] = [round(base[0] - cx + dx, 1), round(base[1] - cy, 1)]


def dist_pt_seg(px, py, ax, ay, bx, by):
    vx, vy = bx - ax, by - ay
    d2 = vx * vx + vy * vy
    if d2 <= 1e-12:
        return math.hypot(px - ax, py - ay), (ax, ay)
    t = clamp(((px - ax) * vx + (py - ay) * vy) / d2, 0.0, 1.0)
    qx, qy = ax + t * vx, ay + t * vy
    return math.hypot(px - qx, py - qy), (qx, qy)


def point_in_poly(x, y, poly):
    inside, n = False, len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1 + 1e-12):
            inside = not inside
    return inside


def snap_point_2d(outlines_mm, wx, wy, snap_flags, grid_mm, zoom, *, ignore_vert=None, bypass=False, scale=1.0):
    """Pixel-space 2D pattern snapping (Point -> Edge -> Axis/Center Guide -> Grid) with Shift bypass."""
    if bypass:
        return (round(wx, 2), round(wy, 2)), False
    tol = (10.0 * float(scale)) / max(float(zoom), 0.08)
    if snap_flags.get("POINT"):
        best, best_d = None, tol
        for pi, poly in enumerate(outlines_mm):
            if ignore_vert is not None and ignore_vert[0] == pi:
                continue
            for vx, vy in poly:
                d = math.hypot(wx - vx, wy - vy)
                if d < best_d:
                    best_d, best = d, (vx, vy)
        if best is not None:
            return best, True
    if snap_flags.get("EDGE"):
        best, best_d = None, tol * 0.85
        for pi, poly in enumerate(outlines_mm):
            if ignore_vert is not None and ignore_vert[0] == pi:
                continue
            n = len(poly)
            for ei in range(n):
                d, qp = dist_pt_seg(wx, wy, poly[ei][0], poly[ei][1], poly[(ei + 1) % n][0], poly[(ei + 1) % n][1])
                if d < best_d:
                    best_d, best = d, qp
        if best is not None:
            return best, True
    sx, sy, hit = wx, wy, False
    if snap_flags.get("GUIDE"):
        gx_d = gy_d = tol * 0.75
        if abs(wx) < gx_d:
            sx, gx_d, hit = 0.0, abs(wx), True
        for pi, poly in enumerate(outlines_mm):
            for vi, (vx, vy) in enumerate(poly):
                if ignore_vert == (pi, vi):
                    continue
                if abs(wx - vx) < gx_d:
                    sx, gx_d, hit = vx, abs(wx - vx), True
                if abs(wy - vy) < gy_d:
                    sy, gy_d, hit = vy, abs(wy - vy), True
    if snap_flags.get("GRID") and grid_mm > 0.0:
        if sx == wx:
            sx, hit = round(wx / grid_mm) * grid_mm, True
        if sy == wy:
            sy, hit = round(wy / grid_mm) * grid_mm, True
    return (round(sx, 2), round(sy, 2)), hit


def remap_seams_on_insert(seams, panel_id, insert_idx):
    """Shift seam edge indices atomically when a vertex is inserted at ``insert_idx``."""
    for s in seams:
        for pkey, ekey, ikey in (("panel_a", "edge_a", "internal_line_a"), ("panel_b", "edge_b", "internal_line_b")):
            if str(s.get(pkey)) == panel_id and not s.get(ikey) and s.get(ekey) is not None:
                i0, i1 = int(s[ekey][0]), int(s[ekey][1])
                s[ekey] = [i0 + (1 if i0 >= insert_idx else 0), i1 + (1 if i1 >= insert_idx else 0)]


def remap_seams_on_delete(seams, panel_id, del_vi, old_n):
    """Shift seam edge indices when vertex ``del_vi`` is deleted; drop seams whose endpoints collapsed."""
    new_n = old_n - 1
    kept = []
    for s in seams:
        drop = False
        for pkey, ekey, ikey in (("panel_a", "edge_a", "internal_line_a"), ("panel_b", "edge_b", "internal_line_b")):
            if str(s.get(pkey)) == panel_id and not s.get(ikey) and s.get(ekey) is not None:
                i0, i1 = int(s[ekey][0]), int(s[ekey][1])
                if i0 == del_vi and i1 == del_vi:
                    drop = True
                    break
                n0 = (i0 - 1) if i0 > del_vi else (i0 % new_n)
                n1 = (i1 - 1) if i1 > del_vi else (i1 % new_n)
                if n0 == n1:
                    drop = True
                    break
                s[ekey] = [n0, n1]
        if not drop:
            kept.append(s)
    seams[:] = kept


def seam_edge_polyline_indices(n, edge_spec):
    """Return the explicit forward CCW vertex index sequence along a panel outline seam."""
    if n < 2 or not edge_spec:
        return []
    i0, i1 = int(edge_spec[0]) % n, int(edge_spec[-1]) % n
    out = [i0]
    cur = i0
    for _ in range(n):
        if cur == i1 and len(out) >= 2:
            break
        cur = (cur + 1) % n
        out.append(cur)
        if cur == i1:
            break
    return out


def _cross2(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _pt_in_tri(p, a, b, c):
    c1, c2, c3 = _cross2(a, b, p), _cross2(b, c, p), _cross2(c, a, p)
    return (c1 >= -1e-7 and c2 >= -1e-7 and c3 >= -1e-7) or (c1 <= 1e-7 and c2 <= 1e-7 and c3 <= 1e-7)


def triangulate_polygon_2d(pts):
    """Ear-clipping triangulation for arbitrary simple concave 2D polygons (returns flat vertex list for TRIS)."""
    n = len(pts)
    if n < 3:
        return []
    if n == 3:
        return [pts[0], pts[1], pts[2]]
    area2 = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
    ring = list(range(n)) if area2 >= 0.0 else list(reversed(range(n)))
    tris = []
    guard = n * n + 8
    while len(ring) > 3 and guard > 0:
        guard -= 1
        clipped = False
        m = len(ring)
        for k in range(m):
            ia, ib, ic = ring[(k - 1) % m], ring[k], ring[(k + 1) % m]
            a, b, c = pts[ia], pts[ib], pts[ic]
            if _cross2(a, b, c) <= 1e-7:
                continue
            if any(_pt_in_tri(pts[j], a, b, c) for j in ring if j not in (ia, ib, ic)):
                continue
            tris.extend((a, b, c))
            ring.pop(k)
            clipped = True
            break
        if not clipped:
            break
    if len(ring) == 3:
        tris.extend((pts[ring[0]], pts[ring[1]], pts[ring[2]]))
    elif len(ring) > 3:
        p0 = pts[ring[0]]
        for k in range(1, len(ring) - 1):
            tris.extend((p0, pts[ring[k]], pts[ring[k + 1]]))
    return tris


def editor_layout(region_w, region_h, scale=1.0, rtl=False):
    """Compute bounded, HiDPI-safe split-pane 2D Pattern CAD Editor rects (right in LTR, left in RTL)."""
    s = max(0.75, min(2.0, float(scale)))
    margin = 10.0 * s
    top_clearance = 44.0 * s
    avail_w = max(240.0, float(region_w) - 2.0 * margin)
    avail_h = max(240.0, float(region_h) - margin - top_clearance)
    pane_w = min(avail_w, max(min(avail_w, 420.0 * s), min(float(region_w) * 0.50, float(region_w) - 240.0 * s)))
    pane_h = avail_h
    pane_x = margin if rtl else (float(region_w) - pane_w - margin)
    pane_y = margin

    compact = pane_h < 420.0 * s
    top_h = (28.0 if compact else 32.0) * s
    sub_h = (24.0 if compact else 26.0) * s
    foot_h = (20.0 if compact else 22.0) * s
    insp_h = min(pane_h * 0.42, (132.0 if compact else 154.0) * s)
    pane = (pane_x, pane_y, pane_w, pane_h)
    pad = 8.0 * s
    inner_x, inner_w = pane_x + pad, max(120.0, pane_w - 2.0 * pad)

    top_y = pane_y + pane_h - pad - top_h
    sub_y = top_y - 4.0 * s - sub_h
    foot_y = pane_y + pad
    insp_y = foot_y + foot_h + 5.0 * s
    canvas_y = insp_y + insp_h + 5.0 * s
    canvas_h = max(72.0, sub_y - 5.0 * s - canvas_y)
    canvas = (inner_x, canvas_y, inner_w, canvas_h)
    inspector = (inner_x, insp_y, inner_w, insp_h)
    footer = (inner_x, foot_y, inner_w, foot_h)

    btn_h, by, gap = max(20.0, top_h - 6.0 * s), top_y + 3.0 * s, 4.0 * s
    end_w = min(68.0 * s, inner_w * 0.14)
    apply_btn = (inner_x, by, end_w, btn_h) if rtl else (inner_x + inner_w - end_w, by, end_w, btn_h)
    cancel_btn = (inner_x + end_w + gap, by, end_w, btn_h) if rtl else (apply_btn[0] - end_w - gap, by, end_w, btn_h)
    left_lim = (cancel_btn[0] - gap - inner_x) if not rtl else (inner_x + inner_w - (cancel_btn[0] + end_w + gap))
    start_x = (cancel_btn[0] + end_w + gap) if rtl else inner_x
    unit_w = max(32.0, (left_lim - gap * len(TOOLS)) / (len(TOOLS) + 1.25))
    tw = min(60.0 * s, unit_w)
    tools = {}
    cur_x = start_x
    for k in TOOLS:
        tools[k] = (cur_x, by, tw, btn_h)
        cur_x += tw + gap
    tmpl_w = max(36.0, min(84.0 * s, left_lim - (cur_x - start_x)))
    template_btn = (cur_x, by, tmpl_w, btn_h)

    sy, sh = sub_y + 2.0 * s, max(18.0, sub_h - 4.0 * s)
    fit_w = min(48.0 * s, inner_w * 0.10)
    fit_btn = (inner_x + inner_w - fit_w, sy, fit_w, sh)
    avail_sub = max(100.0, inner_w - fit_w - 8.0 * s)
    sw = min(36.0 * s, avail_sub * 0.085)
    ow = min(48.0 * s, avail_sub * 0.125)
    snaps, overlays = {}, {}
    sx = inner_x
    for k in SNAP_KEYS:
        snaps[k] = (sx, sy, sw, sh)
        sx += sw + 3.0 * s
    sx += 6.0 * s
    for k in OVERLAY_KEYS:
        overlays[k] = (sx, sy, ow, sh)
        sx += ow + 3.0 * s

    row_h = max(20.0, min(24.0 * s, insp_h * 0.165))
    row1_y = insp_y + insp_h - row_h - 4.0 * s
    sim_keys = ("SIMULATE", "RESET", "SNAP_SAVE", "SNAP_RESTORE", "THICKEN_COL")
    cw = (inner_w - gap * (len(sim_keys) - 1)) / len(sim_keys)
    sim_btns = {k: (inner_x + i * (cw + gap), row1_y, cw, row_h) for i, k in enumerate(sim_keys)}

    row2_y = row1_y - row_h - 4.0 * s
    panel_w, fab_w = inner_w * 0.30, inner_w * 0.42
    beh_w = max(40.0, inner_w - panel_w - fab_w - 2.0 * gap)
    panel_nav = (inner_x, row2_y, panel_w, row_h)
    fabric_nav = (inner_x + panel_w + gap, row2_y, fab_w, row_h)
    beh_x = inner_x + panel_w + fab_w + 2.0 * gap
    beh_half = (beh_w - 2.0 * s) * 0.5
    behavior_btns = {
        "LINEAR": (beh_x, row2_y, beh_half, row_h),
        "NON_LINEAR": (beh_x + beh_half + 2.0 * s, row2_y, beh_half, row_h),
    }

    param_cells = {}
    cols = 4
    grid_h = max(40.0, row2_y - insp_y - 6.0 * s)
    cell_h = max(22.0, (grid_h - 4.0 * s) * 0.5)
    cell_w = (inner_w - gap * (cols - 1)) / cols
    for idx, pspec in enumerate(FABRIC_PARAMS):
        pkey = pspec[0]
        r, c = idx // cols, idx % cols
        cx = inner_x + c * (cell_w + gap)
        cy = row2_y - (r + 1) * (cell_h + 3.0 * s) - 1.0 * s
        btn_w = max(15.0 * s, cell_w * 0.20)
        bh_btn = min(17.0 * s, cell_h * 0.52)
        param_cells[pkey] = {
            "box": (cx, cy, cell_w, cell_h),
            "minus": (cx + 2.0 * s, cy + 2.0 * s, btn_w, bh_btn),
            "plus": (cx + cell_w - btn_w - 2.0 * s, cy + 2.0 * s, btn_w, bh_btn),
        }

    return {
        "pane": pane, "canvas": canvas, "inspector": inspector, "footer": footer,
        "tools": tools, "template_btn": template_btn, "apply_btn": apply_btn, "cancel_btn": cancel_btn,
        "snaps": snaps, "overlays": overlays, "fit_btn": fit_btn,
        "sim_btns": sim_btns, "panel_nav": panel_nav, "fabric_nav": fabric_nav,
        "behavior_btns": behavior_btns, "param_cells": param_cells,
        "rtl": bool(rtl), "scale": s,
    }
