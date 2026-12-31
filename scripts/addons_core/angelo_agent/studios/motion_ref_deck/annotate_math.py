# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python frame-bound draw-over annotation geometry & onion-skin alpha math (NO_NUMPY_OK).

All points are stored in normalized ``[0, 1]`` **unflipped** picture space so toggling H/V flip
or resizing/zooming the deck keeps annotations locked pixel-accurately onto the reference clip.
"""

import math

from .layout_math import unflipped_norm_to_pixel

# Single source of truth for Rec.709 grayscale luma (shared by GPU shader and CPU contact sheets).
REC709_LUMA_WEIGHTS = (0.2126, 0.7152, 0.0722)
GUIDE_MODES = ("NONE", "THIRDS", "CENTER_CROSS", "DYNAMIC_SYMMETRY", "PLUMB_LINE")


def normalize_points(points):
    out = []
    for pt in (points or ()):
        if len(pt) >= 2:
            out.append([
                round(max(0.0, min(1.0, float(pt[0]))), 5),
                round(max(0.0, min(1.0, float(pt[1]))), 5),
            ])
    return out


def annotation_visibility_alpha(annot, current_frame, *, onion_before=2, onion_after=2):
    """Return ``(visible, alpha_scale, tint_mode)`` for ``annot`` at ``current_frame``.

    ``tint_mode`` is ``'ACTIVE'`` (inside ``[frame, frame + hold_frames - 1]``), ``'PAST'``
    (onion-skin before), or ``'FUTURE'`` (onion-skin after).
    """
    f0 = int(annot.get("frame", 0))
    hold = max(1, int(annot.get("hold_frames", 1)))
    f1 = f0 + hold - 1
    cf = int(current_frame)
    if f0 <= cf <= f1:
        return True, 1.0, "ACTIVE"
    ob = max(0, int(annot.get("onion_before", onion_before)))
    oa = max(0, int(annot.get("onion_after", onion_after)))
    if cf > f1 and ob > 0 and (cf - f1) <= ob:
        fade = 1.0 - (cf - f1) / float(ob + 1)
        return True, 0.55 * fade, "PAST"
    if cf < f0 and oa > 0 and (f0 - cf) <= oa:
        fade = 1.0 - (f0 - cf) / float(oa + 1)
        return True, 0.55 * fade, "FUTURE"
    return False, 0.0, "HIDDEN"


def _sample_quadratic_arc(p0, p1, p2, steps=16):
    pts = []
    for i in range(steps + 1):
        t = i / float(steps)
        u = 1.0 - t
        pts.append((
            u * u * p0[0] + 2.0 * u * t * p1[0] + t * t * p2[0],
            u * u * p0[1] + 2.0 * u * t * p1[1] + t * t * p2[1],
        ))
    return pts


def _arrow_head_segments(p_tail, p_tip, head_len=12.0, angle_deg=26.0):
    dx = p_tip[0] - p_tail[0]
    dy = p_tip[1] - p_tail[1]
    dist = math.hypot(dx, dy)
    if dist <= 1e-4:
        return []
    ux, uy = dx / dist, dy / dist
    ang = math.radians(angle_deg)
    ca, sa = math.cos(ang), math.sin(ang)
    hlen = min(head_len, dist * 0.45)
    left = (p_tip[0] - hlen * (ux * ca - uy * sa), p_tip[1] - hlen * (ux * sa + uy * ca))
    right = (p_tip[0] - hlen * (ux * ca + uy * sa), p_tip[1] - hlen * (-ux * sa + uy * ca))
    return [(p_tip, left), (p_tip, right)]


def build_annotation_segments(annot, pic_rect, *, flip_h=False, flip_v=False, head_len=12.0):
    """Expand an annotation into screen-space line segments ``[((x0, y0), (x1, y1)), ...]`` + bead dots."""
    raw_pts = annot.get("points") or ()
    if not raw_pts:
        return [], []
    pts = [unflipped_norm_to_pixel(p[0], p[1], pic_rect, flip_h=flip_h, flip_v=flip_v) for p in raw_pts]
    tool = str(annot.get("tool") or "FREEHAND").upper()
    segs = []
    beads = []

    if tool == "LINE" and len(pts) >= 2:
        segs.append((pts[0], pts[-1]))
    elif tool == "ARROW" and len(pts) >= 2:
        segs.append((pts[0], pts[-1]))
        segs.extend(_arrow_head_segments(pts[0], pts[-1], head_len=head_len))
    elif tool == "ARC":
        if len(pts) >= 3:
            curve = _sample_quadratic_arc(pts[0], pts[len(pts) // 2], pts[-1], steps=18)
        else:
            curve = pts
        for i in range(len(curve) - 1):
            segs.append((curve[i], curve[i + 1]))
    elif tool == "TRAJECTORY":
        for i in range(len(pts) - 1):
            segs.append((pts[i], pts[i + 1]))
        beads = list(pts)
        if len(pts) >= 2:
            segs.extend(_arrow_head_segments(pts[-2], pts[-1], head_len=head_len * 0.85))
    elif tool == "TEXT":
        beads = [pts[0]]
    else:  # FREEHAND
        for i in range(len(pts) - 1):
            segs.append((pts[i], pts[i + 1]))
        if len(pts) == 1:
            beads = [pts[0]]
    return segs, beads


def build_guide_segments(guide_mode, pic_rect, *, plumb_x=0.5, flip_h=False):
    """Build screen-space composition/balance guide segments ``[((x0, y0), (x1, y1)), ...]`` inside ``pic_rect``."""
    mode = str(guide_mode or "NONE").upper()
    if mode == "NONE":
        return []
    px, py, pw, ph = (float(v) for v in pic_rect)
    if pw <= 1.0 or ph <= 1.0:
        return []

    if mode == "THIRDS":
        x1, x2 = px + pw / 3.0, px + 2.0 * pw / 3.0
        y1, y2 = py + ph / 3.0, py + 2.0 * ph / 3.0
        return [
            ((x1, py), (x1, py + ph)),
            ((x2, py), (x2, py + ph)),
            ((px, y1), (px + pw, y1)),
            ((px, y2), (px + pw, y2)),
        ]

    if mode == "CENTER_CROSS":
        cx, cy = px + 0.5 * pw, py + 0.5 * ph
        return [
            ((cx, py), (cx, py + ph)),
            ((px, cy), (px + pw, cy)),
        ]

    if mode == "DYNAMIC_SYMMETRY":
        # Main baroque/sinister diagonals plus reciprocal perpendiculars from corners.
        bl, br = (px, py), (px + pw, py)
        tl, tr = (px, py + ph), (px + pw, py + ph)
        segs = [(bl, tr), (tl, br)]
        # Project corners onto opposite diagonals for exact Hambidge reciprocals.
        d2 = pw * pw + ph * ph
        if d2 > 1e-6:
            t_br = (pw * pw) / d2
            foot_br = (px + t_br * pw, py + t_br * ph)
            t_tl = (ph * ph) / d2
            foot_tl = (px + t_tl * pw, py + t_tl * ph)
            segs.append((br, foot_br))
            segs.append((tl, foot_tl))
            foot_tr = (px + t_br * pw, py + ph - t_br * ph)
            foot_bl = (px + t_tl * pw, py + ph - t_tl * ph)
            segs.append((tr, foot_tr))
            segs.append((bl, foot_bl))
        return segs

    if mode == "PLUMB_LINE":
        u = max(0.0, min(1.0, float(plumb_x)))
        uu = (1.0 - u) if flip_h else u
        gx = px + uu * pw
        tick = min(10.0, pw * 0.04)
        return [
            ((gx, py), (gx, py + ph)),
            ((gx - tick, py + 2.0), (gx + tick, py + 2.0)),
            ((gx - tick, py + ph - 2.0), (gx + tick, py + ph - 2.0)),
        ]

    return []


def tinted_annotation_color(annot, alpha_scale, tint_mode):
    col = annot.get("color_rgba") or (1.0, 0.85, 0.15, 1.0)
    r, g, b, a = float(col[0]), float(col[1]), float(col[2]), float(col[3])
    if tint_mode == "PAST":
        return (0.35 * r + 0.65 * 0.95, 0.35 * g + 0.65 * 0.35, 0.35 * b + 0.65 * 0.25, a * alpha_scale)
    if tint_mode == "FUTURE":
        return (0.35 * r + 0.65 * 0.25, 0.35 * g + 0.65 * 0.72, 0.35 * b + 0.65 * 0.98, a * alpha_scale)
    return (r, g, b, a * alpha_scale)
