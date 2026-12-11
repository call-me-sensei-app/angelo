# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python link-based braid sweep & exact 4x4 LBS skinning algebra (no bpy, no numpy)."""

import math


def _v_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _v_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _v_scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _v_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _v_cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _v_len(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def _v_norm(a, fallback=(0.0, 0.0, 1.0)):
    length = _v_len(a)
    if length <= 1e-12:
        return fallback
    inv = 1.0 / length
    return (a[0] * inv, a[1] * inv, a[2] * inv)


def _v_lerp(a, b, t):
    om = 1.0 - t
    return (a[0] * om + b[0] * t, a[1] * om + b[1] * t, a[2] * om + b[2] * t)


def _clamp(val, lo, hi):
    return lo if val < lo else hi if val > hi else val


def _braid_link_profile(profile):
    """Normalized 2D cross-section ring + all-quad cap indices for each woven braid strand."""
    if profile == "DIAMOND":
        return [(-0.50, 0.00), (0.00, 0.54), (0.50, 0.00), (0.00, -0.42)], ((0, 1, 2, 3),)
    if profile == "FLAT_RIBBON":
        return [(-0.50, 0.34), (0.50, 0.34), (0.50, -0.34), (-0.50, -0.34)], ((0, 1, 2, 3),)
    if profile == "CRESCENT":
        pts = [
            (-0.50, -0.08), (-0.34, 0.26), (-0.14, 0.48), (0.00, 0.56),
            (0.14, 0.48), (0.34, 0.26), (0.50, -0.08), (0.00, -0.22),
        ]
        return pts, ((0, 1, 2, 7), (2, 3, 4, 7), (4, 5, 6, 7))
    pts = [
        (-0.50, 0.00), (-0.35, 0.34), (0.00, 0.48), (0.35, 0.34),
        (0.50, 0.00), (0.35, -0.34), (0.00, -0.46), (-0.35, -0.34),
    ]
    return pts, ((0, 1, 6, 7), (1, 2, 5, 6), (2, 3, 4, 5))


def _parallel_transport_frames(pts, ref_center=None):
    """Twist-free Bishop frames ``(tangent, side, normal)`` along a 3D polyline."""
    n = len(pts)
    tangents = [
        _v_norm(_v_sub(pts[1], pts[0]) if i == 0 else
                _v_sub(pts[-1], pts[-2]) if i == n - 1 else
                _v_sub(pts[i + 1], pts[i - 1]), (0.0, 0.0, -1.0))
        for i in range(n)
    ]
    seed = _v_sub(pts[0], ref_center) if ref_center is not None else (0.0, -1.0, 0.0)
    n0 = _v_sub(seed, _v_scale(tangents[0], _v_dot(seed, tangents[0])))
    if _v_len(n0) <= 1e-5:
        fb = (1.0, 0.0, 0.0) if abs(tangents[0][0]) < 0.9 else (0.0, 1.0, 0.0)
        n0 = _v_cross(tangents[0], fb)
    cur_n = _v_norm(n0, (0.0, -1.0, 0.0))
    cur_s = _v_norm(_v_cross(tangents[0], cur_n), (1.0, 0.0, 0.0))
    frames = [(tangents[0], cur_s, cur_n)]
    for i in range(1, n):
        t_prev, t_cur = tangents[i - 1], tangents[i]
        axis = _v_cross(t_prev, t_cur)
        sin_a = _v_len(axis)
        cos_a = _clamp(_v_dot(t_prev, t_cur), -1.0, 1.0)
        if sin_a > 1e-7:
            k = _v_scale(axis, 1.0 / sin_a)
            cur_n = _v_add(
                _v_add(_v_scale(cur_n, cos_a), _v_scale(_v_cross(k, cur_n), sin_a)),
                _v_scale(k, _v_dot(k, cur_n) * (1.0 - cos_a)),
            )
        cur_n = _v_norm(_v_sub(cur_n, _v_scale(t_cur, _v_dot(cur_n, t_cur))), cur_n)
        cur_s = _v_norm(_v_cross(t_cur, cur_n), cur_s)
        frames.append((t_cur, cur_s, cur_n))
    return frames


def _sample_frame(pts, frames, t):
    n = len(pts)
    f = _clamp(t, 0.0, 1.0) * (n - 1)
    i0 = min(n - 2, int(f))
    frac = f - i0
    pos = _v_lerp(pts[i0], pts[i0 + 1], frac)
    tang = _v_norm(_v_lerp(frames[i0][0], frames[i0 + 1][0], frac), frames[i0][0])
    side = _v_norm(_v_lerp(frames[i0][1], frames[i0 + 1][1], frac), frames[i0][1])
    norm = _v_norm(_v_cross(side, tang), frames[i0][2])
    side = _v_norm(_v_cross(tang, norm), side)
    return pos, tang, side, norm


def _smoothstep(edge0, edge1, x):
    t = _clamp((x - edge0) / max(edge1 - edge0, 1e-8), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def build_braid_link_data(
    spine, resample_fn, taper_fn, *, link_count=14, strands=3, width=0.06, thickness=0.032,
    twist_deg=0.0, weave_tightness=0.85, root_taper=0.85, tip_taper=0.14,
    profile="OVAL", ref_center=None,
):
    """Sweep true continuous interlocking woven 2/3/4-strand all-quad braids along ``spine``.

    Uses exact phase-shifted over-under Lissajous/helical weave curves so every crossing separates
    cleanly front-to-back with zero disconnected pasta-elbow gaps, smooth root/tip tapering,
    continuous V-aligned UVs [0..1], and strict directed half-edge manifoldness.
    """
    n_links, n_strands = int(link_count), int(strands)
    if n_links < 2:
        raise ValueError("build_braid_link_data requires link_count >= 2")
    if n_strands not in (2, 3, 4):
        raise ValueError("build_braid_link_data requires strands in (2, 3, 4)")
    w, th = float(width), float(thickness)
    if w <= 1e-5 or th <= 1e-5:
        raise ValueError("build_braid_link_data requires positive width and thickness")

    n_steps = max(20, min(180, n_links * 5))
    pts = resample_fn(spine, n_steps + 1, cyclic=False)
    frames = _parallel_transport_frames(pts, ref_center=ref_center)
    prof_pts, cap_quads = _braid_link_profile(profile)
    n_ring = len(prof_pts)
    twist_rad = math.radians(float(twist_deg))
    tight = _clamp(float(weave_tightness), 0.25, 1.50)

    # Strand cross-section ratios sized for a lush, tight, gap-free interlocking plait.
    w_mul = 0.56 if n_strands == 2 else (0.50 if n_strands == 3 else 0.40)
    th_mul = 0.66 if n_strands == 2 else (0.62 if n_strands == 3 else 0.54)

    verts, faces, face_uvs = [], [], []
    for s_idx in range(n_strands):
        phase = (2.0 * math.pi * s_idx) / float(n_strands)
        strand_pts = []
        for i in range(n_steps + 1):
            t = i / float(n_steps)
            pos, _tang, side, norm = _sample_frame(pts, frames, t)
            ca, sa = math.cos(twist_rad * t), math.sin(twist_rad * t)
            r_side = _v_add(_v_scale(side, ca), _v_scale(norm, sa))
            r_norm = _v_add(_v_scale(side, -sa), _v_scale(norm, ca))
            env = taper_fn(t, root_taper=root_taper, tip_taper=tip_taper)
            # Gather weave smoothly at the very root and taper cleanly together into a pointed tip!
            weave_env = env * (0.58 + 0.42 * _smoothstep(0.0, 0.08, t)) * (1.0 - 0.52 * _smoothstep(0.84, 1.0, t))
            u = math.pi * float(n_links) * t + phase
            if n_strands == 2:
                lat = 0.28 * w * weave_env * math.cos(u)
                dep = 0.34 * th * weave_env * tight * math.sin(u)
            elif n_strands == 3:
                # Exact figure-8 Lissajous over-under 3-strand plait: at every x-crossing sin(2u) = +/-0.866!
                lat = 0.34 * w * weave_env * math.sin(u)
                dep = 0.36 * th * weave_env * tight * math.sin(2.0 * u)
            else:
                # Exact 4-strand harmonic weave: every crossing pair separates cleanly in depth!
                lat = 0.38 * w * weave_env * math.sin(u)
                dep = th * weave_env * tight * (0.26 * math.sin(2.0 * u) + 0.22 * math.cos(u))
            p = _v_add(pos, _v_add(_v_scale(r_side, lat), _v_scale(r_norm, dep)))
            # Subtle plumpness swell as a strand crests over the front of the plait!
            crest_swell = 1.0 + 0.12 * max(0.0, dep / max(0.35 * th * max(weave_env, 1e-4), 1e-4))
            strand_pts.append((p, r_side, r_norm, env, crest_swell, t))

        rings = []
        for i, (p, r_side, r_norm, env, swell, t) in enumerate(strand_pts):
            lt = (_v_sub(strand_pts[1][0], strand_pts[0][0]) if i == 0 else
                  _v_sub(strand_pts[-1][0], strand_pts[-2][0]) if i == n_steps else
                  _v_sub(strand_pts[i + 1][0], strand_pts[i - 1][0]))
            lt = _v_norm(lt, (0.0, 0.0, -1.0))
            ln = _v_norm(_v_sub(r_norm, _v_scale(lt, _v_dot(r_norm, lt))), r_norm)
            ls = _v_norm(_v_cross(lt, ln), r_side)
            # Soft end bevel at root & crisp tapered tail point at tip (zero exposed boxy flat caps!)
            end_pinch = (0.72 + 0.28 * _smoothstep(0.0, 0.05, t)) * (1.0 - 0.62 * _smoothstep(0.90, 1.0, t))
            lw = w * w_mul * env * swell * end_pinch
            lth = th * th_mul * env * end_pinch
            ring_ids = []
            for px, py in prof_pts:
                ring_ids.append(len(verts))
                verts.append(_v_add(p, _v_add(_v_scale(ls, px * lw), _v_scale(ln, py * lth))))
            rings.append(ring_ids)

        u_band = 1.0 / float(n_strands)
        u_base = s_idx * u_band
        for i in range(n_steps):
            v0, v1 = strand_pts[i][5], strand_pts[i + 1][5]
            for r in range(n_ring):
                rn = (r + 1) % n_ring
                u0 = u_base + u_band * (r / float(n_ring))
                u1 = u_base + u_band * ((r + 1) / float(n_ring))
                faces.append((rings[i][r], rings[i][rn], rings[i + 1][rn], rings[i + 1][r]))
                face_uvs.append(((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
        for quad in cap_quads:
            faces.append(tuple(rings[0][r] for r in reversed(quad)))
            face_uvs.append(((u_base + 0.5 * u_band, 0.0),) * 4)
            faces.append(tuple(rings[-1][r] for r in quad))
            face_uvs.append(((u_base + 0.5 * u_band, 1.0),) * 4)

    return {
        "verts": verts, "faces": faces, "face_uvs": face_uvs,
        "link_count": n_links, "strands": n_strands, "profile": profile,
    }


def mat4_identity():
    return (
        (1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0),
        (0.0, 0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0),
    )


def mat4_mul(a, b):
    return tuple(tuple(sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)) for r in range(4))


def mat3_det(m):
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


def mat4_inv(m, eps=1e-12):
    """Exact 4x4 matrix inverse via Gauss-Jordan elimination with partial pivoting."""
    aug = [list(map(float, m[r])) + [1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]
    for col in range(4):
        pivot_row = max(range(col, 4), key=lambda r: abs(aug[r][col]))
        pivot = aug[pivot_row][col]
        if abs(pivot) < eps or not math.isfinite(pivot):
            raise ValueError("Singular or non-finite 4x4 skinning matrix cannot be inverted")
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]
        inv_p = 1.0 / pivot
        aug[col] = [val * inv_p for val in aug[col]]
        for r in range(4):
            if r != col and aug[r][col] != 0.0:
                factor = aug[r][col]
                aug[r] = [aug[r][c] - factor * aug[col][c] for c in range(8)]
    return tuple(tuple(row[4:]) for row in aug)


def mat4_transform_point(m, p):
    x, y, z = float(p[0]), float(p[1]), float(p[2])
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
        m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
        m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3],
    )


def lbs_compose_matrix(weighted_matrices):
    """Compute exact normalized linear-blend skinning matrix ``sum(w_i * M_i)``."""
    items = [(float(w), m) for w, m in weighted_matrices if float(w) > 0.0]
    if not items:
        raise ValueError("Pose Lock LBS requires at least one positive bone weight")
    w_sum = sum(w for w, _m in items)
    if w_sum <= 1e-8 or not math.isfinite(w_sum):
        raise ValueError("Pose Lock LBS bone weights sum to zero")
    inv_sum = 1.0 / w_sum
    rows = [[0.0, 0.0, 0.0, 0.0] for _ in range(3)]
    for w, m in items:
        wn = w * inv_sum
        for r in range(3):
            for c in range(4):
                rows[r][c] += wn * float(m[r][c])
    return (tuple(rows[0]), tuple(rows[1]), tuple(rows[2]), (0.0, 0.0, 0.0, 1.0))


def lbs_invert_matrix(weighted_matrices, det_eps=1e-6):
    """Return ``(m_lbs, m_inv)`` for exact LBS inversion, enforcing ``|det(m_lbs)| >= det_eps``."""
    m_lbs = lbs_compose_matrix(weighted_matrices)
    det = mat3_det(m_lbs)
    if not math.isfinite(det) or abs(det) < det_eps:
        raise ValueError("Pose Lock LBS skinning matrix is singular or collapsed (|det| < %g)" % det_eps)
    return m_lbs, mat4_inv(m_lbs)


def lbs_invert_point(p_posed, weighted_matrices, det_eps=1e-6):
    """Map a posed-space point back to exact rest-bind space via inverse LBS matrix."""
    _m_lbs, m_inv = lbs_invert_matrix(weighted_matrices, det_eps=det_eps)
    return mat4_transform_point(m_inv, p_posed)
