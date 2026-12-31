# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python math kernels for Angelo v4.1.0 Stylized Hair Artist Ergonomics (NO_NUMPY_OK, no bpy).

Clean-room GPL-2.0-or-later implementation covering:
1. Soft-falloff Drawing Panel lattice shaping (smooth C1 radial falloff + live X-symmetry).
2. Panel-UV surface evaluation & closest-point projection for live curved guide panels.
3. Panel Marker strand painting (root-to-tip strokes, closed outline + interior flood-fill,
   eraser carving, live symmetry mirroring, rainbow per-lock ID colors, and Trunk/Branch/Twig
   tree hierarchy).
4. 3D hair reference sketch presets & orthographic silhouette rasterization.
5. Head proxy ellipsoid surface-patch overlap matching ("patches show through each other").
6. Clean-room procedural reusable hair/tail sub-assembly cards for 1-click project migration.
"""

import math

from . import hair_sculpt_math as hmath, read_only

PANEL_STRANDS_PROP = "angelo_hair_panel_strands"
SKETCH_TAG = "angelo_hair_sketch"
HEAD_PROXY_TAG = "angelo_hair_head_proxy"
SUBASSEMBLY_TAG = "angelo_hair_subassembly"

STRAND_TIERS = ("TRUNK", "BRANCH", "TWIG")
TIER_RADIAL_OFFSET_M = read_only.frozen({"TRUNK": 0.001, "BRANCH": 0.0035, "TWIG": 0.006})
TIER_THICKNESS_SCALE = read_only.frozen({"TRUNK": 1.0, "BRANCH": 0.78, "TWIG": 0.55})

SKETCH_PRESETS = ("ANIME_BOB", "LONG_STRAIGHT", "TWIN_TAILS", "SHORT_LAYERED")
SUBASSEMBLY_PRESETS = ("FLUFFY_TAIL", "TWIN_TAILS", "ANIME_BANGS", "SIDE_BRAID_ACCENT", "AHOGE_CREST")
HEAD_PROXY_SHAPES = ("ANIME_HEAD", "REALISTIC_HEAD", "CHIBI_HEAD")

# High-contrast vivid/pastel Lock-ID palette for live panel marker preview & silhouette review
LOCK_ID_PALETTE = read_only.frozen((
    (0.98, 0.42, 0.62, 0.88),  # Rose Pink
    (0.30, 0.86, 0.76, 0.88),  # Mint Aqua
    (0.98, 0.78, 0.26, 0.88),  # Sunny Gold
    (0.56, 0.64, 0.98, 0.88),  # Periwinkle
    (0.46, 0.92, 0.44, 0.88),  # Spring Green
    (0.98, 0.54, 0.32, 0.88),  # Peach Coral
    (0.76, 0.46, 0.96, 0.88),  # Lavender
    (0.26, 0.78, 0.98, 0.88),  # Sky Cyan
    (0.96, 0.66, 0.82, 0.88),  # Blossom
    (0.74, 0.92, 0.36, 0.88),  # Lime
    (0.96, 0.44, 0.44, 0.88),  # Crimson Pastel
    (0.44, 0.88, 0.92, 0.88),  # Ice Teal
))

HEAD_PROXY_PROPORTIONS = read_only.frozen({
    "ANIME_HEAD": {"scale": (0.94, 1.04, 1.14), "chin_taper": 0.42, "jaw_z": -0.15},
    "REALISTIC_HEAD": {"scale": (0.92, 1.08, 1.18), "chin_taper": 0.56, "jaw_z": -0.22},
    "CHIBI_HEAD": {"scale": (1.08, 1.04, 1.02), "chin_taper": 0.68, "jaw_z": -0.28},
})


def lock_color_for_index(index):
    """Return a deterministic RGBA tuple from ``LOCK_ID_PALETTE`` for strand ``index``."""
    return tuple(LOCK_ID_PALETTE[int(index) % len(LOCK_ID_PALETTE)])


# ---------------------------------------------------------------------------
# 1. Soft-Falloff Drawing Panel Lattice Shaping
# ---------------------------------------------------------------------------

def soft_falloff_weight(dist, radius):
    """Smooth C1 Wendland-like bell falloff in ``[0, 1]`` (1 at center, 0 at ``dist >= radius``)."""
    r = max(1e-5, float(radius))
    if dist >= r:
        return 0.0
    u = dist / r
    t = 1.0 - u * u
    return t * t


def soft_falloff_displace(
    verts_xyz, anchor_xyz, delta_xyz, soft_radius_m=0.055, *,
    mirror_x=False, mirror_cx=0.0, mirror_origin=None, mirror_axis=None, pinned_indices=(),
):
    """Pull vertices around ``anchor_xyz`` with smooth radial falloff and optional head-local or world X-symmetry.

    Returns ``(new_verts, moved_count, affected_indices)``.
    """
    ax, ay, az = (float(anchor_xyz[0]), float(anchor_xyz[1]), float(anchor_xyz[2]))
    dx, dy, dz = (float(delta_xyz[0]), float(delta_xyz[1]), float(delta_xyz[2]))
    r = max(1e-4, float(soft_radius_m))
    pinned = set(pinned_indices or ())
    sym_orig = tuple(float(c) for c in mirror_origin) if mirror_origin is not None else (float(mirror_cx), 0.0, 0.0)
    sym_axis = hmath.v_norm(tuple(float(c) for c in mirror_axis), (1.0, 0.0, 0.0)) if mirror_axis is not None else (1.0, 0.0, 0.0)
    anchor_signed = hmath.v_dot(hmath.v_sub((ax, ay, az), sym_orig), sym_axis)
    m_anchor = hmath.v_sub((ax, ay, az), hmath.v_scale(sym_axis, 2.0 * anchor_signed))
    d_dot_n = hmath.v_dot((dx, dy, dz), sym_axis)
    m_delta = hmath.v_sub((dx, dy, dz), hmath.v_scale(sym_axis, 2.0 * d_dot_n))
    mirror_distinct = bool(mirror_x) and abs(anchor_signed) > 1e-4

    out = []
    affected = []
    for idx, co in enumerate(verts_xyz):
        vx, vy, vz = float(co[0]), float(co[1]), float(co[2])
        if idx in pinned:
            out.append((vx, vy, vz))
            continue
        d1 = math.dist((vx, vy, vz), (ax, ay, az))
        w1 = soft_falloff_weight(d1, r)
        ox, oy, oz = dx * w1, dy * w1, dz * w1
        if mirror_distinct:
            d2 = math.dist((vx, vy, vz), m_anchor)
            w2 = soft_falloff_weight(d2, r)
            if w2 > 0.0:
                if w1 > 0.0:
                    w_sum = w1 + w2
                    # Symmetric blend: cancel normal-to-plane clash, keep tangential pull smooth
                    d1_n = hmath.v_scale(sym_axis, d_dot_n)
                    d_tan = hmath.v_sub((dx, dy, dz), d1_n)
                    n_part = hmath.v_scale(d1_n, (w1 - w2) / max(1.0, w_sum))
                    t_part = hmath.v_scale(d_tan, max(w1, w2))
                    ox, oy, oz = hmath.v_add(n_part, t_part)
                else:
                    ox += m_delta[0] * w2
                    oy += m_delta[1] * w2
                    oz += m_delta[2] * w2
        elif mirror_x and w1 > 0.0:
            # Anchor lies on symmetry plane: project out displacement along symmetry normal
            d_tan = hmath.v_sub((dx, dy, dz), hmath.v_scale(sym_axis, d_dot_n))
            ox, oy, oz = d_tan[0] * w1, d_tan[1] * w1, d_tan[2] * w1
        if math.sqrt(ox * ox + oy * oy + oz * oz) > 1e-7:
            out.append((vx + ox, vy + oy, vz + oz))
            affected.append(idx)
        else:
            out.append((vx, vy, vz))
    return out, len(affected), affected


# ---------------------------------------------------------------------------
# 2. Panel Grid Surface Evaluation & World -> UV Projection
# ---------------------------------------------------------------------------

def reshape_panel_grid(verts_xyz, su, sv, *, start=0):
    """Unflatten ``(sv + 1) * (su + 1)`` panel vertices starting at ``start`` into a 2D ``[iv][iu]`` grid."""
    nu, nv = int(su) + 1, int(sv) + 1
    expected = nu * nv
    s0 = max(0, int(start))
    if len(verts_xyz) < s0 + expected:
        raise ValueError(
            f"Panel grid expects at least {s0 + expected} vertices for ({su}x{sv}) at offset {s0}, got {len(verts_xyz)}"
        )
    return [
        [tuple(float(c) for c in verts_xyz[s0 + iv * nu + iu]) for iu in range(nu)]
        for iv in range(nv)
    ]


def reshape_panel_islands(verts_xyz, su, sv, *, islands_meta=None):
    """Build structured island descriptors ``[{index, grid, outward_sign, mirror_island, mirror_flip_u, ...}]``.

    Supports both single-sheet panels and two-island ``SIDE_LOCKS (side='BOTH')`` meshes without dropping vertices.
    """
    nu, nv = int(su) + 1, int(sv) + 1
    per = nu * nv
    if islands_meta:
        islands = []
        for idx, im in enumerate(islands_meta):
            isu = int(im.get("segments_u", su))
            isv = int(im.get("segments_v", sv))
            vs = int(im.get("vert_start", idx * (isu + 1) * (isv + 1)))
            vc = int(im.get("vert_count", (isu + 1) * (isv + 1)))
            if vs + vc > len(verts_xyz):
                raise ValueError(f"Panel island {idx} expects vertices [{vs}:{vs + vc}], got {len(verts_xyz)}")
            islands.append({
                "index": int(im.get("index", idx)),
                "grid": reshape_panel_grid(verts_xyz, isu, isv, start=vs),
                "outward_sign": float(im.get("outward_sign", 1.0)),
                "mirror_island": int(im.get("mirror_island", idx)),
                "mirror_flip_u": bool(im.get("mirror_flip_u", True)),
                "vert_start": vs,
                "vert_count": vc,
                "face_start": int(im.get("face_start", 0)),
                "face_count": int(im.get("face_count", isu * isv)),
            })
        return islands
    if len(verts_xyz) == per * 2:
        return [
            {
                "index": 0, "grid": reshape_panel_grid(verts_xyz, su, sv, start=0),
                "outward_sign": 1.0, "mirror_island": 1, "mirror_flip_u": False,
                "vert_start": 0, "vert_count": per, "face_start": 0, "face_count": int(su) * int(sv),
            },
            {
                "index": 1, "grid": reshape_panel_grid(verts_xyz, su, sv, start=per),
                "outward_sign": -1.0, "mirror_island": 0, "mirror_flip_u": False,
                "vert_start": per, "vert_count": per,
                "face_start": int(su) * int(sv), "face_count": int(su) * int(sv),
            },
        ]
    return [{
        "index": 0, "grid": reshape_panel_grid(verts_xyz, su, sv, start=0),
        "outward_sign": 1.0, "mirror_island": 0, "mirror_flip_u": True,
        "vert_start": 0, "vert_count": per, "face_start": 0, "face_count": int(su) * int(sv),
    }]


def evaluate_panel_uv(grid, u, v, *, outward_sign=1.0):
    """Evaluate bilinear surface ``(position, normal, tangent_u, tangent_v)`` at ``(u, v) in [0, 1]^2``."""
    nv = len(grid)
    nu = len(grid[0]) if nv else 0
    if nv < 2 or nu < 2:
        raise ValueError("Panel grid requires at least 2x2 vertices")
    uc = hmath.clamp(float(u), 0.0, 1.0) * (nu - 1)
    vc = hmath.clamp(float(v), 0.0, 1.0) * (nv - 1)
    iu = min(nu - 2, int(uc))
    iv = min(nv - 2, int(vc))
    fu = uc - iu
    fv = vc - iv

    p00 = grid[iv][iu]
    p10 = grid[iv][iu + 1]
    p01 = grid[iv + 1][iu]
    p11 = grid[iv + 1][iu + 1]

    top = hmath.v_lerp(p00, p10, fu)
    bot = hmath.v_lerp(p01, p11, fu)
    pos = hmath.v_lerp(top, bot, fv)

    tu = hmath.v_lerp(hmath.v_sub(p10, p00), hmath.v_sub(p11, p01), fv)
    tv = hmath.v_lerp(hmath.v_sub(p01, p00), hmath.v_sub(p11, p10), fu)
    raw_n = hmath.v_cross(tv, tu)
    if float(outward_sign) < 0.0:
        raw_n = (-raw_n[0], -raw_n[1], -raw_n[2])
    nrm = hmath.v_norm(raw_n, (0.0, -1.0, 0.0))
    return pos, nrm, hmath.v_norm(tu, (1.0, 0.0, 0.0)), hmath.v_norm(tv, (0.0, 0.0, -1.0))


def _closest_point_on_triangle_bary(pt, a, b, c):
    """Exact closest point on triangle (a, b, c), returning ``(dist_sq, w_a, w_b, w_c)``."""
    ab = hmath.v_sub(b, a)
    ac = hmath.v_sub(c, a)
    ap = hmath.v_sub(pt, a)
    d1, d2 = hmath.v_dot(ab, ap), hmath.v_dot(ac, ap)
    if d1 <= 0.0 and d2 <= 0.0:
        return hmath.v_dot(ap, ap), 1.0, 0.0, 0.0
    bp = hmath.v_sub(pt, b)
    d3, d4 = hmath.v_dot(ab, bp), hmath.v_dot(ac, bp)
    if d3 >= 0.0 and d4 <= d3:
        return hmath.v_dot(bp, bp), 0.0, 1.0, 0.0
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / max(d1 - d3, 1e-12)
        q = hmath.v_add(a, hmath.v_scale(ab, v))
        diff = hmath.v_sub(pt, q)
        return hmath.v_dot(diff, diff), 1.0 - v, v, 0.0
    cp = hmath.v_sub(pt, c)
    d5, d6 = hmath.v_dot(ab, cp), hmath.v_dot(ac, cp)
    if d6 >= 0.0 and d5 <= d6:
        return hmath.v_dot(cp, cp), 0.0, 0.0, 1.0
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / max(d2 - d6, 1e-12)
        q = hmath.v_add(a, hmath.v_scale(ac, w))
        diff = hmath.v_sub(pt, q)
        return hmath.v_dot(diff, diff), 1.0 - w, 0.0, w
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / max((d4 - d3) + (d5 - d6), 1e-12)
        q = hmath.v_add(b, hmath.v_scale(hmath.v_sub(c, b), w))
        diff = hmath.v_sub(pt, q)
        return hmath.v_dot(diff, diff), 0.0, 1.0 - w, w
    denom = 1.0 / max(va + vb + vc, 1e-12)
    v, w = vb * denom, vc * denom
    u = 1.0 - v - w
    q = (
        a[0] * u + b[0] * v + c[0] * w,
        a[1] * u + b[1] * v + c[1] * w,
        a[2] * u + b[2] * v + c[2] * w,
    )
    diff = hmath.v_sub(pt, q)
    return hmath.v_dot(diff, diff), u, v, w


def _project_pt_to_quad_bilinear(pt, p00, p10, p01, p11):
    """Exact closest-point bilinear inverse ``(fu, fv, dist)`` on a potentially skewed/warped quad."""
    d_a, wa0, wa1, wa2 = _closest_point_on_triangle_bary(pt, p00, p10, p11)
    d_b, wb0, wb1, wb2 = _closest_point_on_triangle_bary(pt, p00, p11, p01)
    if d_a <= d_b:
        fu = wa1 + wa2
        fv = wa2
    else:
        fu = wb1
        fv = wb1 + wb2
    fu = hmath.clamp(fu, 0.0, 1.0)
    fv = hmath.clamp(fv, 0.0, 1.0)
    for _ in range(4):
        pos = hmath.v_lerp(hmath.v_lerp(p00, p10, fu), hmath.v_lerp(p01, p11, fu), fv)
        r = hmath.v_sub(pt, pos)
        du = hmath.v_lerp(hmath.v_sub(p10, p00), hmath.v_sub(p11, p01), fv)
        dv = hmath.v_lerp(hmath.v_sub(p01, p00), hmath.v_sub(p11, p10), fu)
        a11 = hmath.v_dot(du, du)
        a12 = hmath.v_dot(du, dv)
        a22 = hmath.v_dot(dv, dv)
        det = a11 * a22 - a12 * a12
        if det <= 1e-14:
            break
        b1 = hmath.v_dot(r, du)
        b2 = hmath.v_dot(r, dv)
        step_u = (a22 * b1 - a12 * b2) / det
        step_v = (a11 * b2 - a12 * b1) / det
        n_fu = hmath.clamp(fu + step_u, 0.0, 1.0)
        n_fv = hmath.clamp(fv + step_v, 0.0, 1.0)
        if abs(n_fu - fu) < 1e-7 and abs(n_fv - fv) < 1e-7:
            fu, fv = n_fu, n_fv
            break
        fu, fv = n_fu, n_fv
    cand = hmath.v_lerp(hmath.v_lerp(p00, p10, fu), hmath.v_lerp(p01, p11, fu), fv)
    return fu, fv, hmath.v_dist(pt, cand)


def project_world_to_panel_uv(grid, pt_xyz):
    """Project a 3D world point onto the nearest panel ``(u, v)`` cell via exact barycentric + bilinear Newton."""
    nv = len(grid)
    nu = len(grid[0]) if nv else 0
    if nv < 2 or nu < 2:
        return (0.5, 0.5), float("inf")
    pt = (float(pt_xyz[0]), float(pt_xyz[1]), float(pt_xyz[2]))
    best_dist = float("inf")
    best_uv = (0.5, 0.5)
    for iv in range(nv - 1):
        for iu in range(nu - 1):
            p00, p10 = grid[iv][iu], grid[iv][iu + 1]
            p01, p11 = grid[iv + 1][iu], grid[iv + 1][iu + 1]
            fu, fv, d = _project_pt_to_quad_bilinear(pt, p00, p10, p01, p11)
            if d < best_dist:
                best_dist = d
                best_uv = ((iu + fu) / float(nu - 1), (iv + fv) / float(nv - 1))
    return best_uv, best_dist


def project_world_to_panel_islands(islands, pt_xyz):
    """Project a 3D world point onto the nearest panel island, returning ``(island_idx, (u, v), dist)``."""
    best = (0, (0.5, 0.5), float("inf"))
    for isl in islands or ():
        uv, d = project_world_to_panel_uv(isl["grid"], pt_xyz)
        if d < best[2]:
            best = (int(isl["index"]), uv, d)
    return best


# ---------------------------------------------------------------------------
# 3. Panel Marker Strand Canvas (Stroke, Outline+Fill, Erase, Symmetry, Tree)
# ---------------------------------------------------------------------------

def empty_strand_canvas():
    return {"version": 1, "next_id": 1, "strands": []}


def _resample_uv(pts, count):
    if len(pts) < 2:
        return list(pts)
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    total = cum[-1]
    if total < 1e-8:
        return [pts[0]] * count
    out = []
    for k in range(count):
        target = total * (k / float(max(1, count - 1)))
        idx = 0
        while idx + 1 < len(cum) - 1 and cum[idx + 1] < target:
            idx += 1
        span = max(cum[idx + 1] - cum[idx], 1e-9)
        t = hmath.clamp((target - cum[idx]) / span, 0.0, 1.0)
        out.append((
            pts[idx][0] + (pts[idx + 1][0] - pts[idx][0]) * t,
            pts[idx][1] + (pts[idx + 1][1] - pts[idx][1]) * t,
        ))
    return out


def point_in_polygon_2d(pt, polygon):
    """Exact ray-casting point-in-polygon test in 2D panel ``(u, v)`` space."""
    if len(polygon) < 3:
        return False
    px, py = float(pt[0]), float(pt[1])
    inside = False
    n = len(polygon)
    for i in range(n):
        x1, y1 = float(polygon[i][0]), float(polygon[i][1])
        x2, y2 = float(polygon[(i + 1) % n][0]), float(polygon[(i + 1) % n][1])
        if ((y1 > py) != (y2 > py)) and (px < (x2 - x1) * (py - y1) / (y2 - y1 + 1e-12) + x1):
            inside = not inside
    return inside


def _build_strand_record(
    strand_id, color_idx, center_uv, left_uv, right_uv, *,
    tier="TRUNK", parent_id="", mirrored_from="", kind="STROKE", island=0,
):
    tier_norm = str(tier or "TRUNK").strip().upper()
    if tier_norm not in STRAND_TIERS:
        tier_norm = "TRUNK"
    return {
        "id": str(strand_id),
        "kind": kind,
        "island": int(island),
        "tier": tier_norm,
        "parent_id": str(parent_id or ""),
        "mirrored_from": str(mirrored_from or ""),
        "color_rgba": [round(c, 4) for c in lock_color_for_index(color_idx)],
        "center_uv": [[round(float(u), 5), round(float(v), 5)] for u, v in center_uv],
        "left_uv": [[round(float(u), 5), round(float(v), 5)] for u, v in left_uv],
        "right_uv": [[round(float(u), 5), round(float(v), 5)] for u, v in right_uv],
    }


def _stroke_to_rails(uv_pts, width_u=0.10, root_taper=0.78, tip_taper=0.06, samples=12):
    pts = [(hmath.clamp(float(p[0]), 0.0, 1.0), hmath.clamp(float(p[1]), 0.0, 1.0)) for p in uv_pts]
    if len(pts) < 2:
        raise ValueError("Strand stroke requires at least 2 (u, v) points")
    # Ensure root -> tip ordering (v increasing downward along the panel)
    if pts[-1][1] < pts[0][1]:
        pts = list(reversed(pts))
    center = _resample_uv(pts, max(4, int(samples)))
    hw = max(0.008, min(0.45, float(width_u))) * 0.5
    left, right = [], []
    n = len(center)
    for i, (u, v) in enumerate(center):
        t = i / float(max(1, n - 1))
        # Taper profile: full body through mid-lock, tapering toward root and razor tip
        env = (root_taper + (1.0 - root_taper) * math.sin(min(1.0, t * 2.5) * math.pi * 0.5))
        tip_env = max(tip_taper, 1.0 - (t ** 1.65) * (1.0 - tip_taper))
        w_i = hw * min(env, tip_env)
        p_prev = center[max(0, i - 1)]
        p_next = center[min(n - 1, i + 1)]
        tu_i, tv_i = p_next[0] - p_prev[0], p_next[1] - p_prev[1]
        t_len = math.hypot(tu_i, tv_i)
        if t_len > 1e-7:
            # Right-hand perpendicular in UV space (when moving downward +v, perp points +u)
            pu_i, pv_i = tv_i / t_len, -tu_i / t_len
        else:
            pu_i, pv_i = 1.0, 0.0
        left.append((hmath.clamp(u - pu_i * w_i, 0.0, 1.0), hmath.clamp(v - pv_i * w_i, 0.0, 1.0)))
        right.append((hmath.clamp(u + pu_i * w_i, 0.0, 1.0), hmath.clamp(v + pv_i * w_i, 0.0, 1.0)))
    return center, left, right


def _mirror_strand_rails(center, left, right, *, flip_u=True):
    if not flip_u:
        return list(center), list(left), list(right)
    m_center = [(1.0 - u, v) for u, v in center]
    m_left = [(1.0 - u, v) for u, v in right]
    m_right = [(1.0 - u, v) for u, v in left]
    return m_center, m_left, m_right


def add_stroke_strand(
    canvas, stroke_uv, *, width_u=0.11, root_taper=0.78, tip_taper=0.06,
    samples=12, tier="TRUNK", parent_id="", mirror_x=False,
    island=0, mirror_island=None, mirror_flip_u=True,
):
    """Paint a tapered strand stroke in panel ``(u, v)`` space with optional live X-symmetry."""
    if not isinstance(canvas, dict) or "strands" not in canvas:
        canvas = empty_strand_canvas()
    center, left, right = _stroke_to_rails(
        stroke_uv, width_u=width_u, root_taper=root_taper, tip_taper=tip_taper, samples=samples,
    )
    nid = int(canvas.get("next_id", len(canvas["strands"]) + 1))
    sid = f"strand_{nid:03d}"
    rec = _build_strand_record(
        sid, nid - 1, center, left, right, tier=tier, parent_id=parent_id, kind="STROKE", island=island,
    )
    canvas["strands"].append(rec)
    added = [rec]
    nid += 1

    if mirror_x:
        dst_island = int(island) if mirror_island is None else int(mirror_island)
        cross_island = dst_island != int(island)
        mean_u = sum(p[0] for p in center) / float(len(center))
        if cross_island or abs(mean_u - 0.5) >= 0.035:
            m_center, m_left, m_right = _mirror_strand_rails(center, left, right, flip_u=bool(mirror_flip_u))
            msid = f"strand_{nid:03d}"
            mrec = _build_strand_record(
                msid, nid - 1, m_center, m_left, m_right,
                tier=tier, parent_id=parent_id, mirrored_from=sid, kind="STROKE", island=dst_island,
            )
            canvas["strands"].append(mrec)
            added.append(mrec)
            nid += 1

    canvas["next_id"] = nid
    return added


def add_outline_fill_strand(
    canvas, outline_uv, fill_seed_uv=None, *, samples=14, tier="TRUNK", parent_id="", mirror_x=False,
    island=0, mirror_island=None, mirror_flip_u=True,
):
    """Outline a wide custom strand contour in ``(u, v)`` and flood-fill inside (Right-click fill)."""
    if not isinstance(canvas, dict) or "strands" not in canvas:
        canvas = empty_strand_canvas()
    poly = [(hmath.clamp(float(p[0]), 0.0, 1.0), hmath.clamp(float(p[1]), 0.0, 1.0)) for p in outline_uv]
    if len(poly) < 3:
        raise ValueError("Outline fill requires at least 3 contour points")
    seed = None
    if fill_seed_uv is not None:
        seed = (hmath.clamp(float(fill_seed_uv[0]), 0.0, 1.0), hmath.clamp(float(fill_seed_uv[1]), 0.0, 1.0))
        if not point_in_polygon_2d(seed, poly):
            raise ValueError("Right-click fill point lies outside the outlined strand contour")

    vs = [p[1] for p in poly]
    v_min, v_max = min(vs), max(vs)
    if v_max - v_min < 1e-4:
        raise ValueError("Outlined strand contour has zero vertical height")

    n_rows = max(5, int(samples))
    n_poly = len(poly)
    scan_rows = []
    for k in range(n_rows):
        t = k / float(n_rows - 1)
        v_scan = v_min + (v_max - v_min) * (0.02 + 0.96 * t)
        xs = []
        for i in range(n_poly):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % n_poly]
            if (y1 <= v_scan < y2) or (y2 <= v_scan < y1):
                frac = (v_scan - y1) / (y2 - y1)
                xs.append(x1 + frac * (x2 - x1))
        xs.sort()
        spans = [(xs[i], xs[i + 1]) for i in range(0, len(xs) - 1, 2)]
        scan_rows.append((v_scan, spans))

    # Pick the connected span containing fill_seed_uv (or widest span) and track smoothly across concave arms
    if seed is not None:
        seed_row = min(range(n_rows), key=lambda idx: abs(scan_rows[idx][0] - seed[1]))
        anchor_u = seed[0]
    else:
        seed_row = n_rows // 2
        best_span = max(scan_rows[seed_row][1], key=lambda ab: ab[1] - ab[0]) if scan_rows[seed_row][1] else None
        anchor_u = 0.5 * (best_span[0] + best_span[1]) if best_span else sum(p[0] for p in poly) / float(n_poly)

    chosen = [None] * n_rows

    def _pick_span(spans, ref_u):
        if not spans:
            return None
        for a, b in spans:
            if a - 1e-6 <= ref_u <= b + 1e-6:
                return (a, b)
        return min(spans, key=lambda ab: min(abs(ref_u - ab[0]), abs(ref_u - ab[1]), abs(ref_u - 0.5 * (ab[0] + ab[1]))))

    # Propagate outward from seed_row so concave C/U arms never jump across empty space
    cur_u = anchor_u
    for k in range(seed_row, n_rows):
        sp = _pick_span(scan_rows[k][1], cur_u)
        if sp is not None:
            chosen[k] = sp
            cur_u = 0.5 * (sp[0] + sp[1])
    cur_u = 0.5 * (chosen[seed_row][0] + chosen[seed_row][1]) if chosen[seed_row] is not None else anchor_u
    for k in range(seed_row - 1, -1, -1):
        sp = _pick_span(scan_rows[k][1], cur_u)
        if sp is not None:
            chosen[k] = sp
            cur_u = 0.5 * (sp[0] + sp[1])

    center, left, right = [], [], []
    for k in range(n_rows):
        v_scan = scan_rows[k][0]
        sp = chosen[k]
        if sp is not None:
            u_lo, u_hi = sp
        else:
            nearest = min(poly, key=lambda p: abs(p[1] - v_scan))
            u_lo = u_hi = nearest[0]
        if k == n_rows - 1:
            u_mid = 0.5 * (u_lo + u_hi)
            half = (u_hi - u_lo) * 0.08
            u_lo = u_mid - half
            u_hi = u_mid + half
        center.append((0.5 * (u_lo + u_hi), v_scan))
        left.append((u_lo, v_scan))
        right.append((u_hi, v_scan))

    nid = int(canvas.get("next_id", len(canvas["strands"]) + 1))
    sid = f"strand_{nid:03d}"
    rec = _build_strand_record(
        sid, nid - 1, center, left, right, tier=tier, parent_id=parent_id, kind="OUTLINE_FILL", island=island,
    )
    canvas["strands"].append(rec)
    added = [rec]
    nid += 1

    if mirror_x:
        dst_island = int(island) if mirror_island is None else int(mirror_island)
        cross_island = dst_island != int(island)
        mean_u = sum(p[0] for p in center) / float(len(center))
        if cross_island or abs(mean_u - 0.5) >= 0.035:
            m_center, m_left, m_right = _mirror_strand_rails(center, left, right, flip_u=bool(mirror_flip_u))
            msid = f"strand_{nid:03d}"
            mrec = _build_strand_record(
                msid, nid - 1, m_center, m_left, m_right,
                tier=tier, parent_id=parent_id, mirrored_from=sid, kind="OUTLINE_FILL", island=dst_island,
            )
            canvas["strands"].append(mrec)
            added.append(mrec)
            nid += 1

    canvas["next_id"] = nid
    return added


def _contiguous_runs(indices):
    if not indices:
        return []
    runs = [[indices[0]]]
    for idx in indices[1:]:
        if idx == runs[-1][-1] + 1:
            runs[-1].append(idx)
        else:
            runs.append([idx])
    return runs


def erase_strands_at(
    canvas, erase_uv_pts, radius_u=0.06, *, mirror_x=False, strand_id="",
    island=None, mirror_island=None, mirror_flip_u=True,
):
    """Erase painted strands by ``strand_id`` or by ``(u, v)`` brush stroke, splitting gaps cleanly."""
    if not isinstance(canvas, dict) or not canvas.get("strands"):
        return {"removed": [], "trimmed": [], "split_created": []}
    if strand_id:
        before = len(canvas["strands"])
        canvas["strands"] = [s for s in canvas["strands"] if s.get("id") != strand_id]
        removed = [strand_id] if len(canvas["strands"]) < before else []
        if removed:
            for s in canvas["strands"]:
                if s.get("parent_id") == strand_id:
                    s["parent_id"] = ""
        return {"removed": removed, "trimmed": [], "split_created": []}

    raw_probes = [(float(p[0]), float(p[1])) for p in (erase_uv_pts or ())]
    if not raw_probes:
        return {"removed": [], "trimmed": [], "split_created": []}
    probes_by_island = {}
    base_isl = 0 if island is None else int(island)
    probes_by_island.setdefault(base_isl, []).extend(raw_probes)
    if mirror_x:
        dst_isl = base_isl if mirror_island is None else int(mirror_island)
        m_probes = [(1.0 - u, v) for u, v in raw_probes] if mirror_flip_u else list(raw_probes)
        probes_by_island.setdefault(dst_isl, []).extend(m_probes)

    rad = max(0.005, float(radius_u))
    nid = int(canvas.get("next_id", len(canvas["strands"]) + 1))
    kept, removed, trimmed, split_created = [], [], [], []
    for st in canvas["strands"]:
        st_isl = int(st.get("island", 0))
        probes = probes_by_island.get(st_isl) if island is not None else [
            pt for pts in probes_by_island.values() for pt in pts
        ]
        if not probes:
            kept.append(st)
            continue
        c_uv = st.get("center_uv") or ()
        l_uv = st.get("left_uv") or ()
        r_uv = st.get("right_uv") or ()
        surviving = [
            i for i, (u, v) in enumerate(c_uv)
            if all(math.hypot(u - pu, v - pv) > rad for pu, pv in probes)
        ]
        if len(surviving) == len(c_uv):
            kept.append(st)
            continue
        valid_runs = [run for run in _contiguous_runs(surviving) if len(run) >= 3]
        if not valid_runs:
            removed.append(st.get("id", ""))
            continue
        # Longest run keeps original ID; extra separated pieces become clean new strands (never bridge gaps!)
        valid_runs.sort(key=len, reverse=True)
        for r_i, run in enumerate(valid_runs):
            new_st = dict(st)
            if r_i > 0:
                new_id = f"strand_{nid:03d}"
                nid += 1
                new_st["id"] = new_id
                split_created.append(new_id)
            else:
                trimmed.append(st.get("id", ""))
            new_st["center_uv"] = [c_uv[i] for i in run]
            new_st["left_uv"] = [l_uv[i] for i in run]
            new_st["right_uv"] = [r_uv[i] for i in run]
            kept.append(new_st)
    removed_set = set(removed)
    if removed_set:
        for s in kept:
            if s.get("parent_id") in removed_set:
                s["parent_id"] = ""
    canvas["strands"] = kept
    canvas["next_id"] = nid
    return {"removed": removed, "trimmed": trimmed, "split_created": split_created}


def strand_to_3d_rails(grid, strand, *, normal_offset_m=0.0, outward_sign=1.0):
    """Project a painted panel strand onto the shaped 3D panel grid.

    Returns ``{"id", "island", "tier", "parent_id", "color_rgba", "left_3d", "center_3d", "right_3d", "widths_mm"}``.
    """
    tier = str(strand.get("tier", "TRUNK")).upper()
    off = float(normal_offset_m) + float(TIER_RADIAL_OFFSET_M.get(tier, 0.001))
    left_3d, center_3d, right_3d, widths_mm = [], [], [], []
    for lu, cu, ru in zip(strand["left_uv"], strand["center_uv"], strand["right_uv"]):
        pl, nl, _, _ = evaluate_panel_uv(grid, lu[0], lu[1], outward_sign=outward_sign)
        pc, nc, _, _ = evaluate_panel_uv(grid, cu[0], cu[1], outward_sign=outward_sign)
        pr, nr, _, _ = evaluate_panel_uv(grid, ru[0], ru[1], outward_sign=outward_sign)
        pl_o = hmath.v_add(pl, hmath.v_scale(nl, off))
        pc_o = hmath.v_add(pc, hmath.v_scale(nc, off + 0.0025))
        pr_o = hmath.v_add(pr, hmath.v_scale(nr, off))
        left_3d.append(pl_o)
        center_3d.append(pc_o)
        right_3d.append(pr_o)
        widths_mm.append(round(max(2.0, hmath.v_dist(pl_o, pr_o) * 1000.0), 3))
    return {
        "id": strand["id"],
        "island": int(strand.get("island", 0)),
        "tier": tier,
        "parent_id": strand.get("parent_id", ""),
        "color_rgba": tuple(strand.get("color_rgba", (0.5, 0.8, 0.9, 1.0))),
        "left_3d": left_3d,
        "center_3d": center_3d,
        "right_3d": right_3d,
        "widths_mm": widths_mm,
        "thickness_scale": float(TIER_THICKNESS_SCALE.get(tier, 1.0)),
    }


def strand_polygon_3d(grid, strand, *, normal_offset_m=0.002, outward_sign=1.0):
    """Build 3D vertices and triangle indices for live viewport rainbow preview of a painted strand."""
    rails = strand_to_3d_rails(grid, strand, normal_offset_m=normal_offset_m, outward_sign=outward_sign)
    l3, r3 = rails["left_3d"], rails["right_3d"]
    n = min(len(l3), len(r3))
    if n < 2:
        return [], []
    verts = []
    for i in range(n):
        verts.append(l3[i])
        verts.append(r3[i])
    tris = []
    for i in range(n - 1):
        a, b, c, d = 2 * i, 2 * i + 1, 2 * (i + 1) + 1, 2 * (i + 1)
        tris.append((a, b, c))
        tris.append((a, c, d))
    return verts, tris


# ---------------------------------------------------------------------------
# 4. 3D Hair Reference Sketching & Silhouette Rasterization
# ---------------------------------------------------------------------------

def build_sketch_preset_strokes(center, radii, preset="ANIME_BOB"):
    """Build clean head-fitted 3D white planning guide strokes (front bangs, sides, and back profile)."""
    cx, cy, cz = (float(center[0]), float(center[1]), float(center[2]))
    rx, ry, rz = (max(0.03, float(radii[0])), max(0.03, float(radii[1])), max(0.03, float(radii[2])))
    key = str(preset or "ANIME_BOB").strip().upper()
    back_drop = {"ANIME_BOB": 1.35, "LONG_STRAIGHT": 2.65, "TWIN_TAILS": 2.35, "SHORT_LAYERED": 0.95}.get(key, 1.35)
    strokes = []
    # Front bangs flow lines
    for th in (-0.42, -0.14, 0.14, 0.42):
        pts = []
        for k in range(8):
            vf = k / 7.0
            z = cz + rz * (0.96 - 0.92 * vf)
            loft = 0.016 + 0.012 * math.sin(math.pi * vf)
            cp = math.cos(math.asin(hmath.clamp((z - cz) / max(rz, 1e-4), -0.85, 0.94)))
            pts.append((cx + (rx + loft) * cp * math.sin(th), cy - (ry + loft) * cp * math.cos(th), z))
        strokes.append(pts)
    # Side framing strokes (left & right)
    for sgn in (-1.0, 1.0):
        pts = []
        for k in range(10):
            vf = k / 9.0
            z = cz + rz * (0.82 - (1.05 + 0.45 * min(back_drop, 2.0)) * vf)
            flare = 0.018 + 0.022 * math.sin(math.pi * vf)
            inward = 0.024 * (vf ** 1.8) if key == "ANIME_BOB" else -0.010 * vf
            pts.append((cx + sgn * (rx + flare - inward), cy - ry * (0.38 - 0.18 * vf), z))
        strokes.append(pts)
    # Back crown-to-nape profile sweep
    for th in (-2.45, math.pi, 2.45):
        pts = []
        for k in range(10):
            vf = k / 9.0
            z = cz + rz * (0.95 - back_drop * vf)
            flare = 0.022 + 0.030 * math.sin(math.pi * min(1.0, vf * 0.9))
            tuck = -0.028 * (vf ** 2.2) if key == "ANIME_BOB" else 0.015 * vf
            pts.append((cx + (rx + flare) * math.sin(th) * 0.85, cy - (ry + flare + tuck) * math.cos(th), z))
        strokes.append(pts)
    if key == "TWIN_TAILS":
        for sgn in (-1.0, 1.0):
            pts = [
                (cx + sgn * (rx * 1.05 + 0.11 * (k / 9.0)), cy + ry * (0.35 + 0.35 * (k / 9.0)),
                 cz + rz * (0.55 - 2.30 * (k / 9.0)))
                for k in range(10)
            ]
            strokes.append(pts)
    return strokes


def rasterize_sketch_silhouette(strokes_world, center, half_ext=0.22, res=64, view="FRONT"):
    """Rasterize 3D sketch curves into a ``res x res`` boolean mask (list of lists) for silhouette comparison."""
    n = max(16, int(res))
    grid = [[False] * n for _ in range(n)]
    cx, cy, cz = (float(center[0]), float(center[1]), float(center[2]))
    he = max(0.05, float(half_ext))
    vkey = str(view or "FRONT").upper()
    for stroke in strokes_world or ():
        if len(stroke) < 2:
            continue
        dense = hmath.resample_polyline(stroke, max(24, len(stroke) * 4), cyclic=False)
        for p in dense:
            hx = (p[0] - cx) if vkey == "FRONT" else (p[1] - cy)
            hz = p[2] - cz
            ix = int(round(((hx / he) * 0.5 + 0.5) * (n - 1)))
            iy = int(round((0.5 - (hz / he) * 0.5) * (n - 1)))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    px, py = ix + dx, iy + dy
                    if 0 <= px < n and 0 <= py < n:
                        grid[py][px] = True
    return grid


# ---------------------------------------------------------------------------
# 5. Head Proxy Ellipsoid Patch-Overlap Alignment Metric
# ---------------------------------------------------------------------------

def build_head_proxy_mesh_data(center, radii, shape="ANIME_HEAD", u_segs=20, v_segs=14):
    """Build vertices and quad faces for a stylized head proxy centered at ``X=0`` (or ``center``)."""
    cfg = HEAD_PROXY_PROPORTIONS.get(str(shape or "ANIME_HEAD").upper(), HEAD_PROXY_PROPORTIONS["ANIME_HEAD"])
    sx, sy, sz = cfg["scale"]
    chin_taper, jaw_z = cfg["chin_taper"], cfg["jaw_z"]
    cx, cy, cz = (float(center[0]), float(center[1]), float(center[2]))
    rx, ry, rz = (max(0.02, float(radii[0])), max(0.02, float(radii[1])), max(0.02, float(radii[2])))

    verts = []
    for iv in range(v_segs + 1):
        phi = 0.5 * math.pi - math.pi * (iv / float(v_segs))
        sp, cp = math.sin(phi), math.cos(phi)
        taper = 1.0
        if sp < jaw_z:
            frac = hmath.clamp((jaw_z - sp) / max(1e-4, 1.0 + jaw_z), 0.0, 1.0)
            taper = 1.0 - (1.0 - chin_taper) * (frac ** 1.35)
        for iu in range(u_segs):
            th = 2.0 * math.pi * (iu / float(u_segs))
            x = cx + rx * sx * cp * math.sin(th) * taper
            y = cy - ry * sy * cp * math.cos(th) * (0.88 + 0.12 * taper)
            z = cz + rz * sz * sp
            verts.append((x, y, z))
    faces = []
    for iv in range(v_segs):
        for iu in range(u_segs):
            iu_next = (iu + 1) % u_segs
            a = iv * u_segs + iu
            b = iv * u_segs + iu_next
            c = (iv + 1) * u_segs + iu_next
            d = (iv + 1) * u_segs + iu
            faces.append((a, b, c, d))
    return verts, faces


def compute_proxy_patch_match(
    head_verts_world, proxy_center, proxy_radii, *, shape=None, tolerance_mm=4.5,
):
    """Quantify surface-patch overlap between a character head and the shaped head proxy."""
    if not head_verts_world:
        return {"patch_match_ratio": 0.0, "mean_abs_error_mm": 999.0, "x_centered": True, "verdict": "NO_VERTICES"}
    cx, cy, cz = (float(proxy_center[0]), float(proxy_center[1]), float(proxy_center[2]))
    rx, ry, rz = (max(0.02, float(proxy_radii[0])), max(0.02, float(proxy_radii[1])), max(0.02, float(proxy_radii[2])))
    if shape is not None:
        cfg = HEAD_PROXY_PROPORTIONS.get(str(shape).upper(), HEAD_PROXY_PROPORTIONS["ANIME_HEAD"])
        sx, sy, sz = cfg["scale"]
        chin_taper, jaw_z = cfg["chin_taper"], cfg["jaw_z"]
        rx, ry, rz = rx * sx, ry * sy, rz * sz
    else:
        chin_taper, jaw_z = 1.0, -1.0
    tol_m = max(0.001, float(tolerance_mm) * 0.001)
    r_mean = (rx + ry + rz) / 3.0

    near_count, inside_count, outside_count = 0, 0, 0
    abs_errs, signed_errs, dz_sum = [], [], 0.0
    for vx, vy, vz in head_verts_world:
        nz = hmath.clamp((vz - cz) / rz, -1.0, 1.0)
        taper = 1.0
        if chin_taper < 1.0 and nz < jaw_z:
            frac = hmath.clamp((jaw_z - nz) / max(1e-4, 1.0 + jaw_z), 0.0, 1.0)
            taper = 1.0 - (1.0 - chin_taper) * (frac ** 1.35)
        rx_eff = max(0.005, rx * taper)
        ry_eff = max(0.005, ry * (0.88 + 0.12 * taper) if chin_taper < 1.0 else ry)
        nx, ny, nz_u = (vx - cx) / rx_eff, (vy - cy) / ry_eff, (vz - cz) / rz
        norm = math.sqrt(nx * nx + ny * ny + nz_u * nz_u)
        signed_m = (norm - 1.0) * r_mean
        abs_errs.append(abs(signed_m))
        signed_errs.append(signed_m)
        dz_sum += (vz - cz)
        if abs(signed_m) <= tol_m:
            near_count += 1
        if signed_m < -1e-6:
            inside_count += 1
        elif signed_m > 1e-6:
            outside_count += 1

    n = float(len(head_verts_world))
    ratio = near_count / n
    mean_err_mm = (sum(abs_errs) / n) * 1000.0
    mean_signed_mm = (sum(signed_errs) / n) * 1000.0
    x_centered = abs(cx) <= 0.0025
    patches_interleaving = (inside_count > 0 and outside_count > 0) or (ratio >= 0.85 and mean_err_mm <= 1.2)
    if not x_centered:
        verdict = "CENTER_X"
    elif ratio >= 0.45 and patches_interleaving:
        verdict = "MATCHED"
    elif mean_signed_mm > 6.0:
        verdict = "SCALE_UP"
    elif mean_signed_mm < -6.0:
        verdict = "SCALE_DOWN"
    elif (dz_sum / n) > 0.015:
        verdict = "SHIFT_UP"
    elif (dz_sum / n) < -0.015:
        verdict = "SHIFT_DOWN"
    else:
        verdict = "CLOSE"
    return {
        "patch_match_ratio": round(ratio, 3),
        "mean_abs_error_mm": round(mean_err_mm, 2),
        "mean_signed_error_mm": round(mean_signed_mm, 2),
        "patches_interleaving": patches_interleaving,
        "x_centered": x_centered,
        "verdict": verdict,
    }


# ---------------------------------------------------------------------------
# 6. Clean-Room Reusable Hair/Tail Sub-Assembly Cards
# ---------------------------------------------------------------------------

def build_subassembly_curves(preset, head_center, head_radii):
    """Build multi-lock 3D curves & metadata for a reusable hair/tail sub-assembly card."""
    key = str(preset or "FLUFFY_TAIL").strip().upper()
    if key not in SUBASSEMBLY_PRESETS:
        raise ValueError(f"Unknown sub-assembly preset {preset!r}; choose from {', '.join(SUBASSEMBLY_PRESETS)}")
    cx, cy, cz = (float(head_center[0]), float(head_center[1]), float(head_center[2]))
    rx, ry, rz = (max(0.03, float(head_radii[0])), max(0.03, float(head_radii[1])), max(0.03, float(head_radii[2])))
    locks = []

    if key == "FLUFFY_TAIL":
        # Stylized multi-lock curled fox/squirrel tail anchored behind the torso/pelvis (relative to head frame)
        base_z = cz - rz * 5.2
        base_y = cy + ry * 1.1
        for idx, (ang, flare, thick, tier) in enumerate((
            (0.0, 0.065, 0.038, "TRUNK"),
            (-0.42, 0.052, 0.028, "BRANCH"),
            (0.42, 0.052, 0.028, "BRANCH"),
            (-0.78, 0.038, 0.020, "TWIG"),
            (0.78, 0.038, 0.020, "TWIG"),
        )):
            c_pts = []
            for k in range(10):
                t = k / 9.0
                sway = math.sin(t * math.pi * 1.15) * 0.16
                lift = math.sin(t * math.pi * 0.85) * 0.28 + (t ** 1.4) * 0.18
                lat = math.sin(ang) * flare * (0.35 + 0.95 * math.sin(t * math.pi))
                c_pts.append((cx + lat, base_y + 0.06 + t * 0.42 + sway * 0.35, base_z + lift))
            locks.append({
                "id": f"fluffy_tail_{idx + 1}",
                "tier": tier,
                "parent_id": "" if idx == 0 else "fluffy_tail_1",
                "center_3d": c_pts,
                "width_m": flare * 1.35,
                "thickness_m": thick,
                "color_rgba": lock_color_for_index(idx),
            })
    elif key == "TWIN_TAILS":
        for side_i, sgn in enumerate((-1.0, 1.0)):
            for j, (spread, width_m, tier) in enumerate(((0.0, 0.044, "TRUNK"), (0.022, 0.028, "BRANCH"))):
                pts = [
                    (
                        cx + sgn * (rx * 1.08 + 0.095 * (k / 9.0) + spread * math.sin(k / 9.0 * math.pi)),
                        cy + ry * (0.28 + 0.32 * (k / 9.0)) + spread * 0.5,
                        cz + rz * (0.48 - 2.45 * (k / 9.0)),
                    )
                    for k in range(10)
                ]
                locks.append({
                    "id": f"twintail_{'L' if sgn < 0 else 'R'}_{j + 1}",
                    "tier": tier,
                    "parent_id": "" if j == 0 else f"twintail_{'L' if sgn < 0 else 'R'}_1",
                    "center_3d": pts,
                    "width_m": width_m,
                    "thickness_m": width_m * 0.48,
                    "color_rgba": lock_color_for_index(side_i * 2 + j),
                })
    elif key == "ANIME_BANGS":
        for idx, (th, width_m, drop, tier) in enumerate((
            (0.0, 0.036, 0.92, "TRUNK"),
            (-0.26, 0.030, 0.88, "BRANCH"),
            (0.26, 0.030, 0.88, "BRANCH"),
            (-0.52, 0.024, 1.02, "TWIG"),
            (0.52, 0.024, 1.02, "TWIG"),
        )):
            pts = []
            for k in range(9):
                t = k / 8.0
                z = cz + rz * (0.92 - drop * t)
                loft = 0.012 + 0.014 * math.sin(math.pi * t)
                cp = math.cos(math.asin(hmath.clamp((z - cz) / max(rz, 1e-4), -0.82, 0.94)))
                pts.append((cx + (rx + loft) * cp * math.sin(th), cy - (ry + loft) * cp * math.cos(th), z))
            locks.append({
                "id": f"anime_bang_{idx + 1}",
                "tier": tier,
                "parent_id": "" if idx == 0 else "anime_bang_1",
                "center_3d": pts,
                "width_m": width_m,
                "thickness_m": width_m * 0.42,
                "color_rgba": lock_color_for_index(idx),
            })
    elif key == "SIDE_BRAID_ACCENT":
        pts = [
            (
                cx + rx * (0.95 - 0.30 * (k / 11.0)),
                cy + ry * (0.45 - 1.35 * (k / 11.0)),
                cz + rz * (0.45 - 2.15 * (k / 11.0)),
            )
            for k in range(12)
        ]
        locks.append({
            "id": "side_braid_1",
            "tier": "TRUNK",
            "parent_id": "",
            "center_3d": pts,
            "width_m": 0.038,
            "thickness_m": 0.024,
            "braid": True,
            "color_rgba": lock_color_for_index(3),
        })
    else:  # AHOGE_CREST
        pts = [
            (
                cx + 0.012 * math.sin(k / 7.0 * math.pi),
                cy - 0.024 * (k / 7.0) ** 1.4,
                cz + rz * (0.96 + 0.72 * math.sin((k / 7.0) * math.pi * 0.78)),
            )
            for k in range(8)
        ]
        locks.append({
            "id": "ahoge_crest_1",
            "tier": "TWIG",
            "parent_id": "",
            "center_3d": pts,
            "width_m": 0.022,
            "thickness_m": 0.012,
            "color_rgba": lock_color_for_index(0),
        })

    return {"preset": key, "locks": locks}
