# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python 3D vector primitives, parallel-transport frames, and strand geometry helpers (NO_NUMPY_OK)."""

from collections import defaultdict
import math

_EPS = 1e-12


# ---------------------------------------------------------------------------
# Pure-Python 3D vector primitives (zero NumPy / mathutils requirement)
# ---------------------------------------------------------------------------

def v_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def v_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def v_scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def v_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def v_len(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def v_norm(a, fallback=(0.0, 0.0, -1.0)):
    n = v_len(a)
    if n <= 1e-9:
        return fallback
    inv = 1.0 / n
    return (a[0] * inv, a[1] * inv, a[2] * inv)


def v_dist(a, b):
    dx = a[0] - b[0]
    dy = a[1] - b[1]
    dz = a[2] - b[2]
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def v_mean(pts):
    if not pts:
        return (0.0, 0.0, 0.0)
    inv = 1.0 / len(pts)
    return (
        sum(p[0] for p in pts) * inv,
        sum(p[1] for p in pts) * inv,
        sum(p[2] for p in pts) * inv,
    )


def _rodrigues(vec, axis, cos_a, sin_a):
    k_dot_v = v_dot(axis, vec)
    k_x_v = v_cross(axis, vec)
    one_m = 1.0 - cos_a
    return (
        vec[0] * cos_a + k_x_v[0] * sin_a + axis[0] * k_dot_v * one_m,
        vec[1] * cos_a + k_x_v[1] * sin_a + axis[1] * k_dot_v * one_m,
        vec[2] * cos_a + k_x_v[2] * sin_a + axis[2] * k_dot_v * one_m,
    )


def parallel_transport_frames(centerline, outward_hint):
    """Build flip-free right-handed orthonormal frames ``(T, N, B)`` along ``centerline``.

    * ``T``: unit tangent along root -> tip.
    * ``N``: unit outward normal transported via minimum rotation (never Frenet!).
    * ``B``: ``T x N`` (right-handed: ``det([B, T, N]) == +1`` and ``det([T, N, B]) == +1``).
    Handles collinear/straight segments and near-antiparallel tangents explicitly.
    """
    n_pts = len(centerline)
    if n_pts == 0:
        return ()
    if n_pts == 1:
        t0 = (0.0, 0.0, -1.0)
        n0 = _project_normal(outward_hint, t0)
        b0 = v_norm(v_cross(t0, n0), (1.0, 0.0, 0.0))
        return ((t0, n0, b0),)

    tangents = []
    for i in range(n_pts):
        if i == 0:
            d = v_sub(centerline[1], centerline[0])
        elif i == n_pts - 1:
            d = v_sub(centerline[-1], centerline[-2])
        else:
            d1 = v_norm(v_sub(centerline[i], centerline[i - 1]), (0.0, 0.0, -1.0))
            d2 = v_norm(v_sub(centerline[i + 1], centerline[i]), d1)
            d = v_add(d1, d2)
            if v_len(d) < 1e-6:
                d = d2
        fb = tangents[-1] if tangents else (0.0, 0.0, -1.0)
        tangents.append(v_norm(d, fb))

    t0 = tangents[0]
    n_cur = _project_normal(outward_hint, t0)
    b_cur = v_norm(v_cross(t0, n_cur), (1.0, 0.0, 0.0))
    # Re-orthogonalize N = B x T to enforce exact right-handed basis (T, N, B)
    n_cur = v_norm(v_cross(b_cur, t0), n_cur)
    frames = [(t0, n_cur, b_cur)]

    for i in range(1, n_pts):
        t_prev = tangents[i - 1]
        t_next = tangents[i]
        dot = max(-1.0, min(1.0, v_dot(t_prev, t_next)))
        if dot > 1.0 - 1e-7:
            n_next = n_cur
        elif dot < -1.0 + 1e-5:
            # Explicit 180-degree reversal guard: rotate around current binormal B
            n_next = v_scale(n_cur, -1.0)
        else:
            axis = v_cross(t_prev, t_next)
            sin_a = v_len(axis)
            if sin_a > 1e-8:
                axis_u = v_scale(axis, 1.0 / sin_a)
                n_next = _rodrigues(n_cur, axis_u, dot, sin_a)
            else:
                n_next = n_cur
        # Gram-Schmidt re-orthogonalization & handedness guarantee
        n_next = _project_normal(n_next, t_next)
        b_next = v_norm(v_cross(t_next, n_next), b_cur)
        n_next = v_norm(v_cross(b_next, t_next), n_next)
        frames.append((t_next, n_next, b_next))
        n_cur, b_cur = n_next, b_next
    return tuple(frames)


def _project_normal(hint, tangent):
    proj = v_sub(hint, v_scale(tangent, v_dot(hint, tangent)))
    if v_len(proj) > 1e-5:
        return v_norm(proj)
    # Stable deterministic fallback orthogonal to tangent
    for cand in ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)):
        p = v_sub(cand, v_scale(tangent, v_dot(cand, tangent)))
        if v_len(p) > 1e-5:
            return v_norm(p)
    return (1.0, 0.0, 0.0)


# ---------------------------------------------------------------------------
# Head frame inference & semantic region classification
# ---------------------------------------------------------------------------

def infer_head_frame(verts, head_center=None, head_radii=None):
    """Infer ``(center, radii)`` from hair bounds when no explicit head reference is provided."""
    if head_center is not None and head_radii is not None:
        return (
            (float(head_center[0]), float(head_center[1]), float(head_center[2])),
            (max(1e-3, float(head_radii[0])), max(1e-3, float(head_radii[1])), max(1e-3, float(head_radii[2]))),
        )
    if not verts:
        return ((0.0, 0.0, 0.0), (0.10, 0.11, 0.12))
    xs = [p[0] for p in verts]
    ys = [p[1] for p in verts]
    zs = [p[2] for p in verts]
    cx = 0.5 * (min(xs) + max(xs))
    cy = 0.5 * (min(ys) + max(ys))
    z_top = max(zs)
    z_bot = min(zs)
    rx = max(0.05, 0.42 * (max(xs) - min(xs)))
    ry = max(0.05, 0.42 * (max(ys) - min(ys)))
    rz = max(0.06, min(0.55 * (z_top - z_bot), 1.15 * max(rx, ry)))
    # Head center sits ~1 radius below crown top (long back hair extends far below head).
    cz = z_top - rz
    if head_center is not None:
        cx, cy, cz = float(head_center[0]), float(head_center[1]), float(head_center[2])
    if head_radii is not None:
        rx, ry, rz = (max(1e-3, float(head_radii[i])) for i in range(3))
    return ((cx, cy, cz), (rx, ry, rz))


def classify_strand_region(root_pt, mid_pt, tip_pt, length, mean_width, head_center, head_radii):
    """Classify strand into semantic hair region using head-normalized coordinates.

    Convention (matches Angelo anime_toolkit / Blender humanoid):
    +X = wearer's left, -Y = front (face), +Z = up.
    """
    rx, ry, rz = head_radii
    r_ref = max(1e-3, (rx + ry + rz) / 3.0)
    # Small compact isolated pieces (clips, flowers, droplets) -> accessory heuristic
    aspect = length / max(1e-4, mean_width)
    if length < 0.25 * r_ref and aspect < 2.6:
        return "accessory"

    def _norm(pt):
        return (
            (pt[0] - head_center[0]) / rx,
            (pt[1] - head_center[1]) / ry,
            (pt[2] - head_center[2]) / rz,
        )

    rn = _norm(root_pt)
    mn = _norm(mid_pt)
    tn = _norm(tip_pt)
    # Lateral twintail detection: root clearly off-center behind ear line & hanging long
    if abs(rn[0]) > 0.72 and rn[1] >= -0.10 and length > 1.85 * rz and (abs(mn[0]) > 0.90 or abs(tn[0]) > 1.00):
        return "twintail_l" if rn[0] >= 0.0 else "twintail_r"
    # Front bangs: mid/tip sits in front of face (-Y) and mostly centered
    if mn[1] < -0.45 and abs(mn[0]) < 0.78:
        return "bangs"
    # Side locks: clearly to left/right near front/mid Y
    if abs(mn[0]) >= 0.55 and mn[1] < 0.45:
        return "side_l" if mn[0] >= 0.0 else "side_r"
    # Back hair: behind head center (+Y)
    if mn[1] >= 0.25 or tn[1] >= 0.35:
        return "back"
    # Crown / top ahoge or cap
    if rn[2] > 0.65 and mn[2] > 0.45:
        return "crown"
    if mn[1] < 0.0:
        return "bangs" if abs(mn[0]) < 0.55 else ("side_l" if mn[0] >= 0.0 else "side_r")
    return "back"


def _ring_width_thickness(verts, ring, center, frame):
    """Measure cross-section width (along B) and thickness (along N) in the transported frame."""
    _t, n_vec, b_vec = frame
    bs = [v_dot(v_sub(verts[v], center), b_vec) for v in ring]
    ns = [v_dot(v_sub(verts[v], center), n_vec) for v in ring]
    w = (max(bs) - min(bs)) if bs else 0.0
    th = (max(ns) - min(ns)) if ns else 0.0
    return w, th


def _classify_topology(rings, is_closed, tip_kind, thickness_profile, width_profile, coverage):
    if not rings or len(rings) < 2:
        return "UNRESOLVED"
    if coverage < 0.72:
        return "BRANCHED"
    if tip_kind == "APEX" and not is_closed:
        return "TRI_TIP"
    if not is_closed:
        return "OPEN_STRIP"
    # Closed cross-section: distinguish THICK_STRIP (flattened diamond/ribbon) vs CLOSED_TUBE via rotation-invariant aspect
    mean_w = sum(width_profile) / max(1, len(width_profile))
    mean_t = sum(thickness_profile) / max(1, len(thickness_profile))
    minor = min(mean_w, mean_t)
    major = max(1e-5, max(mean_w, mean_t))
    if minor < 0.62 * major:
        return "THICK_STRIP"
    return "CLOSED_TUBE"


def _verify_root_tip_direction(verts, rings, head_center, head_radii, scalp_points=None,
                               face_indices=(), faces=(), face_uvs=None):
    """Ensure ring[0] is at the root and ring[-1] is at the tip (reversing if UV or scalp proves inverted)."""
    if len(rings) < 2:
        return rings
    # If UVs exist and show clear monotonic V gradient, honor V=0 root -> V=1 tip unless scalp contradicts strongly
    if face_uvs and face_indices:
        v_uvs = defaultdict(list)
        for fi in face_indices:
            if fi < len(face_uvs) and face_uvs[fi]:
                for vi, uv in zip(faces[fi], face_uvs[fi]):
                    v_uvs[vi].append(uv[1])
        r0_v = [sum(v_uvs[v]) / len(v_uvs[v]) for v in rings[0] if v in v_uvs]
        rn_v = [sum(v_uvs[v]) / len(v_uvs[v]) for v in rings[-1] if v in v_uvs]
        if r0_v and rn_v:
            v0 = sum(r0_v) / len(r0_v)
            vn = sum(rn_v) / len(rn_v)
            if abs(vn - v0) > 0.35:
                if v0 > vn:
                    return tuple(reversed(rings))
                return rings

    c0 = v_mean([verts[v] for v in rings[0]])
    cn = v_mean([verts[v] for v in rings[-1]])
    if scalp_points:
        d0 = min(v_dist(c0, sp) for sp in scalp_points)
        dn = min(v_dist(cn, sp) for sp in scalp_points)
        if dn + 1e-4 < d0:
            return tuple(reversed(rings))
        return rings
    # Fallback: root is closer to head center / higher Z / wider than tip
    s0 = -v_dist(c0, head_center) + 0.8 * (c0[2] - head_center[2])
    sn = -v_dist(cn, head_center) + 0.8 * (cn[2] - head_center[2])
    if sn > s0 + 1e-4:
        return tuple(reversed(rings))
    return rings
