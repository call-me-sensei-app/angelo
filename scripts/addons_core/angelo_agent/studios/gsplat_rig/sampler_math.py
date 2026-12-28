# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy math for adaptive silhouette-clean Mesh-to-3DGS, triangle binding, L1 SH rotation & optimization.

Zero ``bpy`` imports — runs identically in host unit tests and inside Blender across macOS, Windows, and Linux.
"""

import math
import numpy as np

SH_C0 = 0.28209479177387814
_EPS = 1e-12


# ---------------------------------------------------------------------------
# Color space conversion (Cycles evaluates gsplat radiance:base as sRGB!)
# ---------------------------------------------------------------------------

def linear_to_srgb(rgb):
    """Convert scene-linear RGB in ``[0, 1]`` to IEC 61966-2-1 sRGB in ``[0, 1]``."""
    x = np.clip(np.asarray(rgb, dtype=np.float32), 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(np.maximum(x, 0.0031308), 1.0 / 2.4) - 0.055).astype(np.float32)


def srgb_to_linear(rgb):
    """Convert IEC 61966-2-1 sRGB in ``[0, 1]`` to scene-linear RGB in ``[0, 1]``."""
    x = np.clip(np.asarray(rgb, dtype=np.float32), 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, np.power((x + 0.055) / 1.055, 2.4)).astype(np.float32)


# ---------------------------------------------------------------------------
# Quaternion & orthonormal triangle frame helpers (exact match to Blender
# FunctionNodeAxesToRotation(primary='Z', secondary='X') & RotateRotation).
# ---------------------------------------------------------------------------

def mat3_batch_to_quat_wxyz(R):
    """Convert ``(N, 3, 3)`` proper rotation matrices (columns = local X, Y, Z) to unit ``(N, 4)`` ``(w, x, y, z)``."""
    m = np.asarray(R, dtype=np.float64)
    n = len(m)
    if n == 0:
        return np.zeros((0, 4), dtype=np.float32)
    m00, m01, m02 = m[:, 0, 0], m[:, 0, 1], m[:, 0, 2]
    m10, m11, m12 = m[:, 1, 0], m[:, 1, 1], m[:, 1, 2]
    m20, m21, m22 = m[:, 2, 0], m[:, 2, 1], m[:, 2, 2]
    tr = m00 + m11 + m22
    q = np.empty((n, 4), dtype=np.float64)
    c0 = tr > 0.0
    c1 = (~c0) & (m00 > m11) & (m00 > m22)
    c2 = (~c0) & (~c1) & (m11 > m22)
    c3 = (~c0) & (~c1) & (~c2)
    if c0.any():
        s = np.sqrt(np.maximum(tr[c0] + 1.0, 1e-18)) * 2.0
        q[c0] = np.column_stack([
            0.25 * s,
            (m21[c0] - m12[c0]) / s,
            (m02[c0] - m20[c0]) / s,
            (m10[c0] - m01[c0]) / s,
        ])
    if c1.any():
        s = np.sqrt(np.maximum(1.0 + m00[c1] - m11[c1] - m22[c1], 1e-18)) * 2.0
        q[c1] = np.column_stack([
            (m21[c1] - m12[c1]) / s,
            0.25 * s,
            (m01[c1] + m10[c1]) / s,
            (m02[c1] + m20[c1]) / s,
        ])
    if c2.any():
        s = np.sqrt(np.maximum(1.0 + m11[c2] - m00[c2] - m22[c2], 1e-18)) * 2.0
        q[c2] = np.column_stack([
            (m02[c2] - m20[c2]) / s,
            (m01[c2] + m10[c2]) / s,
            0.25 * s,
            (m12[c2] + m21[c2]) / s,
        ])
    if c3.any():
        s = np.sqrt(np.maximum(1.0 + m22[c3] - m00[c3] - m11[c3], 1e-18)) * 2.0
        q[c3] = np.column_stack([
            (m10[c3] - m01[c3]) / s,
            (m02[c3] + m20[c3]) / s,
            (m12[c3] + m21[c3]) / s,
            0.25 * s,
        ])
    q /= np.maximum(np.linalg.norm(q, axis=1, keepdims=True), 1e-18)
    # Canonical hemisphere (w >= 0) matching Blender BLI_math_matrix.hh
    neg = q[:, 0] < 0.0
    if neg.any():
        q[neg] *= -1.0
    return q.astype(np.float32)


def quat_to_mat3_batch(q):
    """Convert ``(N, 4)`` unit ``(w, x, y, z)`` quaternions into ``(N, 3, 3)`` rotation matrices."""
    qn = np.asarray(q, dtype=np.float64)
    if len(qn) == 0:
        return np.zeros((0, 3, 3), dtype=np.float64)
    qn = qn / np.maximum(np.linalg.norm(qn, axis=1, keepdims=True), 1e-18)
    w, x, y, z = qn[:, 0], qn[:, 1], qn[:, 2], qn[:, 3]
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    R = np.empty((len(qn), 3, 3), dtype=np.float64)
    R[:, 0, 0] = 1.0 - 2.0 * (yy + zz)
    R[:, 0, 1] = 2.0 * (xy - wz)
    R[:, 0, 2] = 2.0 * (xz + wy)
    R[:, 1, 0] = 2.0 * (xy + wz)
    R[:, 1, 1] = 1.0 - 2.0 * (xx + zz)
    R[:, 1, 2] = 2.0 * (yz - wx)
    R[:, 2, 0] = 2.0 * (xz - wy)
    R[:, 2, 1] = 2.0 * (yz + wx)
    R[:, 2, 2] = 1.0 - 2.0 * (xx + yy)
    return R


def quat_conj_wxyz(q):
    """Conjugate (inverse for unit quaternions) of ``(N, 4)`` ``(w, x, y, z)`` quaternions."""
    arr = np.asarray(q, dtype=np.float64).copy()
    arr[:, 1:] *= -1.0
    nrm = np.maximum(np.linalg.norm(arr, axis=1, keepdims=True), 1e-18)
    return (arr / nrm).astype(np.float32)


def quat_mul_batch_wxyz(q1, q2):
    """Element-wise Hamilton product of two ``(N, 4)`` ``(w, x, y, z)`` quaternion arrays."""
    a = np.asarray(q1, dtype=np.float64)
    b = np.asarray(q2, dtype=np.float64)
    w1, x1, y1, z1 = a[:, 0], a[:, 1], a[:, 2], a[:, 3]
    w2, x2, y2, z2 = b[:, 0], b[:, 1], b[:, 2], b[:, 3]
    out = np.column_stack([
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
    ])
    out /= np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-18)
    return out.astype(np.float32)


def quat_rotate_vec_batch(q, v):
    """Rotate ``(N, 3)`` vectors ``v`` by ``(N, 4)`` unit ``(w, x, y, z)`` quaternions."""
    R = quat_to_mat3_batch(q)
    return np.einsum("nij,nj->ni", R, np.asarray(v, dtype=np.float64)).astype(np.float32)


def rotate_sh_band1_batch(sh0, sh1, sh2, dR_quat):
    """Apply exact per-splat Wigner-D L1 real SH rotation using per-splat relative quaternions ``dR_quat``.

    Matches the exact 3-channel RotateVector identity used in compiled Geometry Nodes:
    ``P = [[0, -1, 0], [0, 0, 1], [-1, 0, 0]]`` so for each RGB channel ``c``:
    ``v_c = P^T [sh0_c, sh1_c, sh2_c] = (-sh2_c, -sh0_c, +sh1_c)``,
    ``w_c = dR @ v_c``, and ``[sh0'_c, sh1'_c, sh2'_c] = P @ w_c = (-w_y, +w_z, -w_x)``.
    """
    R = quat_to_mat3_batch(dR_quat)  # (N, 3, 3)
    s0 = np.asarray(sh0, dtype=np.float64)
    s1 = np.asarray(sh1, dtype=np.float64)
    s2 = np.asarray(sh2, dtype=np.float64)
    out0 = np.empty_like(s0)
    out1 = np.empty_like(s1)
    out2 = np.empty_like(s2)
    for c in range(3):
        vc = np.column_stack([-s2[:, c], -s0[:, c], s1[:, c]])
        wc = np.einsum("nij,nj->ni", R, vc)
        out0[:, c] = -wc[:, 1]
        out1[:, c] = wc[:, 2]
        out2[:, c] = -wc[:, 0]
    return out0.astype(np.float32), out1.astype(np.float32), out2.astype(np.float32)


def triangle_frames(p0, p1, p2):
    """Compute orthonormal tangent frames ``[t, b, n]``, unit quaternions, areas, and metrics ``(L1, h2, sqrt_area)``.

    Uses scale-relative degeneracy guards so sub-millimeter face triangles never prematurely collapse
    to identity frames, matching Blender's ``FunctionNodeAxesToRotation(primary='Z', secondary='X')``.
    """
    e1 = np.asarray(p1, dtype=np.float64) - np.asarray(p0, dtype=np.float64)
    e2 = np.asarray(p2, dtype=np.float64) - np.asarray(p0, dtype=np.float64)
    l1 = np.linalg.norm(e1, axis=1)
    l2 = np.linalg.norm(e2, axis=1)
    cross = np.cross(e1, e2)
    area2 = np.linalg.norm(cross, axis=1)
    areas = 0.5 * area2

    # Scale-relative guards (work down to ~1e-7 m triangles without losing frame fidelity)
    safe_l1 = np.maximum(l1, _EPS)
    area_scale = np.maximum(l1 * l2, _EPS * _EPS)
    safe_area2 = np.maximum(area2, _EPS * _EPS)
    t = e1 / safe_l1[:, None]
    n = cross / safe_area2[:, None]

    degen = (l1 <= _EPS) | (area2 <= 1e-10 * area_scale)
    if degen.any():
        t[degen] = np.array([1.0, 0.0, 0.0])
        n[degen] = np.array([0.0, 0.0, 1.0])
    b = np.cross(n, t)
    b_len = np.linalg.norm(b, axis=1, keepdims=True)
    b = b / np.maximum(b_len, _EPS)
    t = np.cross(b, n)

    R = np.stack([t, b, n], axis=2)  # (N, 3, 3) with columns [t, b, n]
    quats = mat3_batch_to_quat_wxyz(R)
    h2 = area2 / safe_l1
    metrics = np.column_stack([
        safe_l1,
        np.maximum(h2, _EPS),
        np.sqrt(np.maximum(areas, _EPS * _EPS)),
    ]).astype(np.float32)
    return R, quats, areas, metrics, n.astype(np.float32)


# ---------------------------------------------------------------------------
# Topology curvature, boundary/ridge edge detection & memory-lean Sobel maps
# ---------------------------------------------------------------------------

def compute_triangle_curvature_and_boundary(verts, tris):
    """Compute per-triangle curvature ``[0, 1]``, boundary/ridge score ``[0, 1]``, smooth vertex normals,
    and per-triangle per-edge ridge flags ``(T, 3)`` bool (for edges `(v0,v1), (v1,v2), (v2,v0)`).

    Uses an absolute physical dihedral angle scale so smooth spheres stay low-curvature while genuine
    creases, open borders, eyelids, and lips attract dense, silhouette-clamped splats.
    """
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int64)
    nt = len(t)
    if nt == 0:
        return (
            np.zeros(0, dtype=np.float32),
            np.zeros(0, dtype=np.float32),
            np.zeros((0, 3), dtype=np.float32),
            np.zeros((0, 3), dtype=bool),
        )

    p0, p1, p2 = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    cross = np.cross(p1 - p0, p2 - p0)
    norms = np.linalg.norm(cross, axis=1, keepdims=True)
    fn = cross / np.maximum(norms, _EPS * _EPS)

    # Undirected edge grouping: slot 0=(v0,v1), slot 1=(v1,v2), slot 2=(v2,v0)
    e_a = np.concatenate([t[:, 0], t[:, 1], t[:, 2]])
    e_b = np.concatenate([t[:, 1], t[:, 2], t[:, 0]])
    tri_id = np.tile(np.arange(nt, dtype=np.int64), 3)
    slot_id = np.repeat(np.arange(3, dtype=np.int64), nt)
    lo = np.minimum(e_a, e_b)
    hi = np.maximum(e_a, e_b)
    nv = max(1, len(v))
    edge_key = lo * nv + hi

    order = np.argsort(edge_key, kind="mergesort")
    sk = edge_key[order]
    st = tri_id[order]
    ss = slot_id[order]

    change = np.empty(len(sk) + 1, dtype=bool)
    change[0] = True
    change[-1] = True
    change[1:-1] = sk[1:] != sk[:-1]
    starts = np.flatnonzero(change[:-1])
    ends = np.flatnonzero(change[1:]) + 1
    counts = ends - starts

    curv_accum = np.zeros(nt, dtype=np.float64)
    curv_hits = np.zeros(nt, dtype=np.float64)
    boundary = np.zeros(nt, dtype=np.float64)
    ridge_edges = np.zeros((nt, 3), dtype=bool)

    # Open boundary edges (count == 1) -> strong silhouette boost & silhouette clamping edge
    b_edges = starts[counts == 1]
    if len(b_edges):
        np.add.at(boundary, st[b_edges], 1.0)
        ridge_edges[st[b_edges], ss[b_edges]] = True

    # Manifold interior edges (count == 2) -> sin(dihedral / 2) in [0, 1]
    m_starts = starts[counts == 2]
    if len(m_starts):
        ta = st[m_starts]
        tb = st[m_starts + 1]
        sa = ss[m_starts]
        sb = ss[m_starts + 1]
        dots = np.clip(np.sum(fn[ta] * fn[tb], axis=1), -1.0, 1.0)
        ang_score = np.sqrt(np.maximum(0.0, 0.5 * (1.0 - dots)))  # sin(theta/2): 30deg=0.259, 60deg=0.5, 90deg=0.707
        np.add.at(curv_accum, ta, ang_score)
        np.add.at(curv_accum, tb, ang_score)
        np.add.at(curv_hits, ta, 1.0)
        np.add.at(curv_hits, tb, 1.0)
        sharp = ang_score > 0.30  # > ~35 deg crease marks a silhouette/ridge edge
        if sharp.any():
            np.add.at(boundary, ta[sharp], ang_score[sharp])
            np.add.at(boundary, tb[sharp], ang_score[sharp])
            ridge_edges[ta[sharp], sa[sharp]] = True
            ridge_edges[tb[sharp], sb[sharp]] = True

    # Non-manifold edges (count > 2) -> treat as high-curvature silhouette ridge
    nm_mask = counts > 2
    if nm_mask.any():
        for s_i, e_i in zip(starts[nm_mask], ends[nm_mask]):
            t_group = st[s_i:e_i]
            s_group = ss[s_i:e_i]
            boundary[t_group] += 1.0
            curv_accum[t_group] += 1.0
            curv_hits[t_group] += 1.0
            ridge_edges[t_group, s_group] = True

    raw_curv = np.where(curv_hits > 0.0, curv_accum / np.maximum(curv_hits, 1.0), 0.0)
    # Physical dihedral scale: 60 deg (sin 30 = 0.5) maps to ~1.0; smooth spheres (~0.08) stay low (~0.16)
    curv = np.clip(raw_curv / 0.5, 0.0, 1.0)
    boundary = np.clip(boundary / 1.25, 0.0, 1.0)

    # Smooth area-weighted vertex normals for clean PGSR shading
    v_nrm = np.zeros((len(v), 3), dtype=np.float64)
    w_fn = cross
    for k in range(3):
        np.add.at(v_nrm, t[:, k], w_fn)
    vn_len = np.linalg.norm(v_nrm, axis=1, keepdims=True)
    v_nrm = np.where(vn_len > _EPS * _EPS, v_nrm / np.maximum(vn_len, _EPS * _EPS), np.array([0.0, 0.0, 1.0]))

    return curv.astype(np.float32), boundary.astype(np.float32), v_nrm.astype(np.float32), ridge_edges


def compute_image_detail_map(rgba):
    """Compute normalized ``(H, W)`` float32 texture-detail importance map in ``[0, 1]`` using chunked Sobel.

    Processes rows in strips (<= 512 rows at a time) so 4K/8K textures use ~25 MiB scratch instead of ~1 GiB,
    while capturing both luminance and chromatic RGB gradients for brows, freckles, text, and seams.
    """
    arr = np.asarray(rgba, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[0] < 2 or arr.shape[1] < 2:
        return np.zeros((max(1, arr.shape[0] if arr.ndim >= 1 else 1),
                         max(1, arr.shape[1] if arr.ndim >= 2 else 1)), dtype=np.float32)
    h, w = arr.shape[0], arr.shape[1]
    rgb = arr[:, :, :3]
    mag = np.empty((h, w), dtype=np.float32)

    strip = 512
    for y0 in range(0, h, strip):
        y1 = min(h, y0 + strip)
        # Gather strip with 1-row top/bottom edge replication
        top_idx = max(0, y0 - 1)
        bot_idx = min(h - 1, y1)
        rows = [rgb[top_idx:top_idx + 1] if y0 == 0 else rgb[y0 - 1:y0], rgb[y0:y1],
                rgb[bot_idx:bot_idx + 1] if y1 == h else rgb[y1:y1 + 1]]
        block = np.concatenate(rows, axis=0)
        p = np.pad(block, ((0, 0), (1, 1), (0, 0)), mode="edge")
        gx = (
            -p[:-2, :-2] + p[:-2, 2:]
            - 2.0 * p[1:-1, :-2] + 2.0 * p[1:-1, 2:]
            - p[2:, :-2] + p[2:, 2:]
        )
        gy = (
            -p[:-2, :-2] - 2.0 * p[:-2, 1:-1] - p[:-2, 2:]
            + p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:]
        )
        mag[y0:y1] = np.sqrt(np.sum(gx * gx + gy * gy, axis=2))

    # Row-chunked 3x3 box dilation spreads importance smoothly across thin 1-px brows/freckles
    smooth = np.empty((h, w), dtype=np.float32)
    for y0 in range(0, h, strip):
        y1 = min(h, y0 + strip)
        top_idx = max(0, y0 - 1)
        bot_idx = min(h - 1, y1)
        rows = [mag[top_idx:top_idx + 1] if y0 == 0 else mag[y0 - 1:y0], mag[y0:y1],
                mag[bot_idx:bot_idx + 1] if y1 == h else mag[y1:y1 + 1]]
        mp = np.pad(np.concatenate(rows, axis=0), ((0, 0), (1, 1)), mode="edge")
        smooth[y0:y1] = (
            mp[:-2, :-2] + mp[:-2, 1:-1] + mp[:-2, 2:]
            + mp[1:-1, :-2] + 2.0 * mp[1:-1, 1:-1] + mp[1:-1, 2:]
            + mp[2:, :-2] + mp[2:, 1:-1] + mp[2:, 2:]
        ) * 0.1

    # Fast strided percentile estimate on huge images keeps 4K/8K sub-50ms
    stride = max(1, int(math.sqrt(smooth.size / 262144))) if smooth.size > 262144 else 1
    p98 = float(np.percentile(smooth[::stride, ::stride], 98)) if smooth.size else 1.0
    if p98 <= 1e-6:
        return np.zeros_like(smooth, dtype=np.float32)
    np.divide(smooth, p98, out=smooth)
    np.clip(smooth, 0.0, 1.0, out=smooth)
    return smooth


def sample_image_bilinear(img, uv, *, extension="REPEAT"):
    """Vectorized bilinear lookup of ``(H, W, C)`` or ``(H, W)`` float32 array at ``(N, 2)`` UVs.

    Preserves ``UV == 1.0`` cleanly without wrapping to ``0.0`` and supports ``REPEAT``, ``EXTEND``, and ``CLIP``.
    """
    arr = np.asarray(img, dtype=np.float32)
    h, w = arr.shape[0], arr.shape[1]
    raw_u = np.asarray(uv[:, 0], dtype=np.float64)
    raw_v = np.asarray(uv[:, 1], dtype=np.float64)
    ext = str(extension or "REPEAT").upper()
    clipped = None
    if ext == "EXTEND":
        u = np.clip(raw_u, 0.0, 1.0)
        v = np.clip(raw_v, 0.0, 1.0)
    elif ext == "CLIP":
        clipped = (raw_u < 0.0) | (raw_u > 1.0) | (raw_v < 0.0) | (raw_v > 1.0)
        u = np.clip(raw_u, 0.0, 1.0)
        v = np.clip(raw_v, 0.0, 1.0)
    else:
        # REPEAT: keep in-unit [0, 1] exact so UV=1.0 hits the right/top edge instead of wrapping to 0.0
        u = np.where((raw_u >= 0.0) & (raw_u <= 1.0), raw_u, np.mod(raw_u, 1.0))
        v = np.where((raw_v >= 0.0) & (raw_v <= 1.0), raw_v, np.mod(raw_v, 1.0))

    fx = u * max(0, w - 1)
    fy = v * max(0, h - 1)
    x0 = np.clip(np.floor(fx).astype(np.int64), 0, max(0, w - 1))
    y0 = np.clip(np.floor(fy).astype(np.int64), 0, max(0, h - 1))
    x1 = np.minimum(x0 + 1, max(0, w - 1))
    y1 = np.minimum(y0 + 1, max(0, h - 1))
    tx = (fx - x0).astype(np.float32)
    ty = (fy - y0).astype(np.float32)
    if arr.ndim == 3:
        tx = tx[:, None]
        ty = ty[:, None]
    c00 = arr[y0, x0]
    c10 = arr[y0, x1]
    c01 = arr[y1, x0]
    c11 = arr[y1, x1]
    top = c00 * (1.0 - tx) + c10 * tx
    bot = c01 * (1.0 - tx) + c11 * tx
    out = (top * (1.0 - ty) + bot * ty).astype(np.float32)
    if clipped is not None and clipped.any():
        out[clipped] = 0.0
    return out


# ---------------------------------------------------------------------------
# Adaptive silhouette-clean Mesh-to-3DGS sampler
# ---------------------------------------------------------------------------

def sample_mesh_to_animated_splats(
    verts,
    tris,
    *,
    tri_colors_fn=None,
    tri_detail_scores=None,
    vertex_colors=None,
    target_splats=35000,
    sampling_mode="ADAPTIVE",
    texture_detail_weight=3.0,
    curvature_weight=2.0,
    boundary_weight=2.5,
    silhouette_sharpness=0.75,
    flatness=0.12,
    overlap_factor=1.35,
    opacity=0.96,
    seed=42,
):
    """Sample a triangle mesh into adaptive, clean-silhouette, triangle-bound 3D Gaussian Splats."""
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    if len(v) == 0 or len(t) == 0:
        raise ValueError("Mesh has no triangles to convert to Gaussian Splats.")

    p0, p1, p2 = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    R_tri, tri_quats, areas, tri_metrics, tri_normals = triangle_frames(p0, p1, p2)
    total_area = float(areas.sum())
    if total_area <= 1e-12:
        raise ValueError("Mesh has zero surface area.")

    curv, boundary, smooth_vn, ridge_edges = compute_triangle_curvature_and_boundary(v, t)
    if tri_detail_scores is not None and len(tri_detail_scores) == len(t):
        tex_det = np.clip(np.asarray(tri_detail_scores, dtype=np.float64), 0.0, 1.0)
    else:
        tex_det = np.zeros(len(t), dtype=np.float64)

    mode = str(sampling_mode or "ADAPTIVE").upper()
    if mode == "UNIFORM":
        importance = np.ones(len(t), dtype=np.float64)
    elif mode == "CURVATURE_ONLY":
        importance = 1.0 + float(curvature_weight) * curv + float(boundary_weight) * boundary
    elif mode == "TEXTURE_ONLY":
        importance = 1.0 + float(texture_detail_weight) * tex_det
    else:  # ADAPTIVE
        importance = (
            1.0
            + float(texture_detail_weight) * tex_det
            + float(curvature_weight) * curv
            + float(boundary_weight) * boundary
        )

    weights = areas * importance
    w_sum = float(weights.sum())
    if w_sum <= 1e-12:
        weights = areas
        w_sum = total_area
    probs = weights / w_sum

    n = max(16, int(target_splats))
    rng = np.random.default_rng(int(seed))

    # Oversample & resample when texture detail callback refines sub-triangle placement
    sub_refine = (
        tri_colors_fn is not None
        and mode in {"ADAPTIVE", "TEXTURE_ONLY"}
        and float(texture_detail_weight) > 0.05
    )
    n_cand = min(n * 2, 1_500_000) if sub_refine else n

    # Low-variance systematic stratified triangle allocation + random remainder
    expected = probs * n_cand
    floor_counts = np.floor(expected).astype(np.int64)
    rem = n_cand - int(floor_counts.sum())
    if rem > 0:
        frac = expected - floor_counts
        frac_sum = float(frac.sum())
        if frac_sum > 1e-12:
            extra_idx = rng.choice(len(t), size=rem, p=frac / frac_sum)
        else:
            extra_idx = rng.choice(len(t), size=rem, p=probs)
        np.add.at(floor_counts, extra_idx, 1)
    chosen = np.repeat(np.arange(len(t), dtype=np.int64), floor_counts)
    rng.shuffle(chosen)

    r1 = rng.random(len(chosen))
    r2 = rng.random(len(chosen))
    flip = (r1 + r2) > 1.0
    u_b = np.where(flip, 1.0 - r1, r1)
    v_b = np.where(flip, 1.0 - r2, r2)
    a_b = 1.0 - u_b - v_b

    if tri_colors_fn is not None:
        cand_rgb, cand_det = tri_colors_fn(chosen, a_b, u_b, v_b)
        cand_rgb = np.clip(np.asarray(cand_rgb, dtype=np.float32), 0.0, 1.0)
        cand_det = np.clip(np.asarray(cand_det, dtype=np.float64), 0.0, 1.0)
    else:
        cand_det = tex_det[chosen]
        if vertex_colors is not None and len(vertex_colors) == len(v):
            vc = np.asarray(vertex_colors, dtype=np.float32)
            c_idx_tmp = t[chosen]
            cand_rgb = np.clip(
                a_b[:, None] * vc[c_idx_tmp[:, 0], :3]
                + u_b[:, None] * vc[c_idx_tmp[:, 1], :3]
                + v_b[:, None] * vc[c_idx_tmp[:, 2], :3],
                0.0, 1.0,
            ).astype(np.float32)
        else:
            cand_rgb = np.full((len(chosen), 3), 0.72, dtype=np.float32)

    # Exact effective sampling density accounting for BOTH pass-1 triangle weight and pass-2 sub-triangle resampling!
    # Pass-1 density at candidate i: rho_1(i) = (n_cand * importance[tri_i]) / w_sum.
    # Pass-2 keeps candidate i with probability proportional to sub_w(i) / mean(sub_w), so:
    # rho_eff(i) = (n / w_sum) * importance[tri_i] * (sub_w(i) / mean(sub_w)).
    if sub_refine and len(chosen) > n:
        sub_w = 1.0 + float(texture_detail_weight) * cand_det + 0.5 * float(curvature_weight) * curv[chosen]
        mean_sub_w = max(float(np.mean(sub_w)), 1e-6)
        sub_p = sub_w / np.maximum(float(sub_w.sum()), 1e-12)
        keep_idx = rng.choice(len(chosen), size=n, replace=False, p=sub_p)
        chosen = chosen[keep_idx]
        a_b, u_b, v_b = a_b[keep_idx], u_b[keep_idx], v_b[keep_idx]
        rgb = cand_rgb[keep_idx]
        sample_det = cand_det[keep_idx]
        local_density = (n / w_sum) * importance[chosen] * (sub_w[keep_idx] / mean_sub_w)
    else:
        rgb = cand_rgb
        sample_det = cand_det
        local_density = (len(chosen) / w_sum) * importance[chosen]

    n_out = len(chosen)
    c_tris = t[chosen]
    v0_idx = c_tris[:, 0].astype(np.int32)
    v1_idx = c_tris[:, 1].astype(np.int32)
    v2_idx = c_tris[:, 2].astype(np.int32)

    pos = (
        a_b[:, None] * v[v0_idx]
        + u_b[:, None] * v[v1_idx]
        + v_b[:, None] * v[v2_idx]
    ).astype(np.float32)

    # Compute exact surfel radius from true effective local density: pi * r^2 ~ overlap^2 / local_density
    ov = float(max(0.5, overlap_factor))
    r_base = np.sqrt(1.0 / np.maximum(math.pi * local_density, 1e-12)) * ov

    # Silhouette edge-clearance clamping ONLY against true boundary / sharp-crease edges
    # (never artificially shrinking splats against flat coplanar interior triangulation diagonals!)
    sp0, sp1, sp2 = v[v0_idx], v[v1_idx], v[v2_idx]
    edge01 = np.linalg.norm(sp1 - sp0, axis=1)
    edge12 = np.linalg.norm(sp2 - sp1, axis=1)
    edge20 = np.linalg.norm(sp0 - sp2, axis=1)
    tri_a = np.maximum(areas[chosen], 1e-18)
    # Distances to edges 0=(v0,v1), 1=(v1,v2), 2=(v2,v0)
    d_e01 = v_b * (2.0 * tri_a / np.maximum(edge01, _EPS))
    d_e12 = a_b * (2.0 * tri_a / np.maximum(edge12, _EPS))
    d_e20 = u_b * (2.0 * tri_a / np.maximum(edge20, _EPS))
    re = ridge_edges[chosen]  # (N, 3) bool
    big = r_base * 10.0
    ridge_clear = np.minimum(
        np.minimum(np.where(re[:, 0], d_e01, big), np.where(re[:, 1], d_e12, big)),
        np.where(re[:, 2], d_e20, big),
    )
    has_ridge = re.any(axis=1)

    sharp = float(np.clip(silhouette_sharpness, 0.0, 1.0))
    sil_weight = np.where(has_ridge, np.clip(np.maximum(boundary[chosen], 0.85 * curv[chosen]), 0.35, 1.0), 0.0)
    edge_cap = np.maximum(ridge_clear * (1.25 - 0.55 * sharp) + 0.30 * r_base, 0.28 * r_base)
    clamp_blend = sharp * sil_weight
    r_clamped = r_base * (1.0 - clamp_blend) + np.minimum(r_base, edge_cap) * clamp_blend

    # Mild anisotropy aligned with local triangle aspect ratio
    l1_s = tri_metrics[chosen, 0].astype(np.float64)
    h2_s = tri_metrics[chosen, 1].astype(np.float64)
    aspect = np.clip(np.sqrt(l1_s / np.maximum(h2_s, _EPS)), 0.75, 1.35)
    r_u = np.maximum(r_clamped * aspect, 1e-6)
    r_v = np.maximum(r_clamped / aspect, 1e-6)
    r_n = np.maximum(np.minimum(r_u, r_v) * float(max(0.02, flatness)), 1e-6)
    scales = np.column_stack([r_u, r_v, r_n]).astype(np.float32)

    # Interpolate smooth vertex shading normals & store in triangle's local orthonormal frame
    world_nrm = (
        a_b[:, None] * smooth_vn[v0_idx]
        + u_b[:, None] * smooth_vn[v1_idx]
        + v_b[:, None] * smooth_vn[v2_idx]
    )
    wn_len = np.linalg.norm(world_nrm, axis=1, keepdims=True)
    world_nrm = np.where(wn_len > _EPS, world_nrm / np.maximum(wn_len, _EPS), tri_normals[chosen])
    R_chosen = R_tri[chosen]
    local_normal = np.einsum("nji,nj->ni", R_chosen, world_nrm).astype(np.float32)
    ln_len = np.linalg.norm(local_normal, axis=1, keepdims=True)
    local_normal = np.where(ln_len > _EPS, local_normal / np.maximum(ln_len, _EPS), np.array([0.0, 0.0, 1.0], dtype=np.float32))

    # Orientation: rest splat quaternion == triangle frame quaternion -> local_rot = identity
    quats = tri_quats[chosen].astype(np.float32)
    local_rot = np.tile(np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32), (n_out, 1))
    rest_tri_rot_inv = quat_conj_wxyz(quats)

    # Normalized density heatmap score in [0, 1] from effective local density ratio vs uniform mean
    rel_dens = local_density / max(n_out / total_area, 1e-12)
    log_d = np.log1p(np.maximum(rel_dens - 0.5, 0.0))
    d_max = float(np.percentile(log_d, 98)) if n_out else 1.0
    density_heat = np.clip(log_d / max(d_max, 1e-4), 0.0, 1.0).astype(np.float32)

    sh0 = ((np.clip(rgb, 0.0, 1.0) - 0.5) / SH_C0).astype(np.float32)
    rad_base = np.column_stack([sh0, np.full(n_out, float(np.clip(opacity, 0.05, 1.0)), dtype=np.float32)]).astype(np.float32)

    bary = np.column_stack([u_b, v_b, np.zeros(n_out, dtype=np.float64)]).astype(np.float32)
    local_offset = np.zeros((n_out, 3), dtype=np.float32)

    return {
        "positions": pos,
        "radiance_base": rad_base,
        "scales": scales,
        "rotations": quats,
        "normals": world_nrm.astype(np.float32),
        "v0": v0_idx,
        "v1": v1_idx,
        "v2": v2_idx,
        "bary": bary,
        "local_offset": local_offset,
        "local_rot": local_rot,
        "rest_scale": scales.copy(),
        "rest_metric": tri_metrics[chosen].astype(np.float32),
        "local_normal": local_normal.astype(np.float32),
        "rest_tri_rot_inv": rest_tri_rot_inv.astype(np.float32),
        "density_heat": density_heat,
        "bound_mask": np.ones(n_out, dtype=bool),
        "stats": {
            "splat_count": n_out,
            "triangle_count": len(t),
            "total_area": round(total_area, 6),
            "median_radius": round(float(np.median(0.5 * (r_u + r_v))), 6),
            "min_radius": round(float(np.min(0.5 * (r_u + r_v))), 6),
            "max_radius": round(float(np.max(0.5 * (r_u + r_v))), 6),
            "high_density_share": round(float(np.mean(density_heat >= 0.5)), 4),
            "sampling_mode": mode,
        },
    }


# ---------------------------------------------------------------------------
# Scale-invariant exact point-to-triangle projection for captured 3DGS binding
# ---------------------------------------------------------------------------

def closest_point_on_triangles(pts, p0, p1, p2):
    """Scale-invariant vectorized exact closest point & barycentric ``(u, v)`` onto paired triangles.

    Normalizes each triangle by its max edge length before Christer Ericson Voronoi classification so
    dots and ``va/vb/vc`` (which scale as ``L^4``) stay O(1) across sub-millimeter facial triangles
    and huge environments alike. Returns ``(closest (N, 3), u (N,), v (N,), dist (N,))``.
    """
    p = np.asarray(pts, dtype=np.float64)
    a = np.asarray(p0, dtype=np.float64)
    b = np.asarray(p1, dtype=np.float64)
    c = np.asarray(p2, dtype=np.float64)

    ab_raw = b - a
    ac_raw = c - a
    # Normalize each triangle into dimensionless O(1) coordinates so L^4 terms never underflow!
    len_ab = np.linalg.norm(ab_raw, axis=1)
    len_ac = np.linalg.norm(ac_raw, axis=1)
    scale = np.maximum(np.maximum(len_ab, len_ac), 1e-15)
    inv_s = 1.0 / scale

    ab = ab_raw * inv_s[:, None]
    ac = ac_raw * inv_s[:, None]
    ap = (p - a) * inv_s[:, None]
    bp = (p - b) * inv_s[:, None]
    cp = (p - c) * inv_s[:, None]

    d1 = np.sum(ab * ap, axis=1)
    d2 = np.sum(ac * ap, axis=1)
    d3 = np.sum(ab * bp, axis=1)
    d4 = np.sum(ac * bp, axis=1)
    d5 = np.sum(ab * cp, axis=1)
    d6 = np.sum(ac * cp, axis=1)

    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4

    n = len(p)
    u = np.zeros(n, dtype=np.float64)
    v = np.zeros(n, dtype=np.float64)
    assigned = np.zeros(n, dtype=bool)
    eps_u = 1e-18

    # Region A (vertex a): u=0, v=0
    m = (d1 <= 0.0) & (d2 <= 0.0)
    assigned |= m

    # Region B (vertex b): u=1, v=0
    m = (~assigned) & (d3 >= 0.0) & (d4 <= d3)
    u[m] = 1.0
    assigned |= m

    # Region AB (edge ab)
    m = (~assigned) & (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    u[m] = d1[m] / np.maximum(d1[m] - d3[m], eps_u)
    assigned |= m

    # Region C (vertex c): u=0, v=1
    m = (~assigned) & (d6 >= 0.0) & (d5 <= d6)
    v[m] = 1.0
    assigned |= m

    # Region AC (edge ac)
    m = (~assigned) & (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    v[m] = d2[m] / np.maximum(d2[m] - d6[m], eps_u)
    assigned |= m

    # Region BC (edge bc)
    m = (~assigned) & (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    denom_bc = (d4[m] - d3[m]) + (d5[m] - d6[m])
    w = (d4[m] - d3[m]) / np.maximum(denom_bc, eps_u)
    u[m] = 1.0 - w
    v[m] = w
    assigned |= m

    # Interior face region
    m = ~assigned
    if m.any():
        denom = np.maximum(va[m] + vb[m] + vc[m], eps_u)
        u[m] = vb[m] / denom
        v[m] = vc[m] / denom

    u = np.clip(u, 0.0, 1.0)
    v = np.clip(v, 0.0, 1.0 - u)
    closest = a + u[:, None] * ab_raw + v[:, None] * ac_raw
    dist = np.linalg.norm(p - closest, axis=1)
    return closest.astype(np.float32), u.astype(np.float32), v.astype(np.float32), dist.astype(np.float32)


def bind_captured_splats_to_mesh(
    splat_pos,
    splat_rot,
    splat_scale,
    verts,
    tris,
    *,
    nearest_tri_indices=None,
    splat_normals=None,
    max_bind_distance=None,
    prune_unbound=False,
):
    """Bind an existing captured 3DGS cloud onto a triangle mesh in rest pose."""
    sp = np.asarray(splat_pos, dtype=np.float64)
    sr = np.asarray(splat_rot, dtype=np.float64)
    ss = np.asarray(splat_scale, dtype=np.float64)
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    if len(sp) == 0 or len(t) == 0:
        raise ValueError("Cannot bind empty splat cloud or empty mesh.")

    p0_all, p1_all, p2_all = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    R_all, q_all, _areas, metrics_all, _nrm_all = triangle_frames(p0_all, p1_all, p2_all)

    if nearest_tri_indices is not None:
        tri_idx = np.clip(np.asarray(nearest_tri_indices, dtype=np.int64), 0, len(t) - 1)
    else:
        centroids = (p0_all + p1_all + p2_all) / 3.0
        k_cand = min(8, len(t))
        c32 = centroids.astype(np.float32)
        c_norm2 = np.sum(c32 * c32, axis=1)
        sp32 = sp.astype(np.float32)
        tri_idx = np.empty(len(sp), dtype=np.int64)
        chunk = 1024
        for i0 in range(0, len(sp), chunk):
            sub = sp32[i0:i0 + chunk]
            d2 = c_norm2[None, :] - 2.0 * (sub @ c32.T)
            if k_cand == len(t):
                cand = np.broadcast_to(np.arange(len(t), dtype=np.int64)[None, :], (len(sub), len(t)))
            else:
                cand = np.argpartition(d2, k_cand - 1, axis=1)[:, :k_cand]
            best_d = np.full(len(sub), np.inf, dtype=np.float64)
            best_t = np.zeros(len(sub), dtype=np.int64)
            sub64 = sp[i0:i0 + chunk]
            for j in range(k_cand):
                cj = cand[:, j]
                _, _, _, dj = closest_point_on_triangles(sub64, p0_all[cj], p1_all[cj], p2_all[cj])
                better = dj < best_d
                best_d[better] = dj[better]
                best_t[better] = cj[better]
            tri_idx[i0:i0 + chunk] = best_t

    closest, u_b, v_b, dist = closest_point_on_triangles(sp, p0_all[tri_idx], p1_all[tri_idx], p2_all[tri_idx])

    keep_mask = np.ones(len(sp), dtype=bool)
    bound_mask = np.ones(len(sp), dtype=bool)
    if max_bind_distance is not None:
        bound_mask = dist <= float(max_bind_distance)
        if prune_unbound:
            keep_mask = bound_mask

    tri_idx_k = tri_idx[keep_mask]
    sp_k = sp[keep_mask]
    sr_k = sr[keep_mask]
    ss_k = ss[keep_mask]
    closest_k = closest[keep_mask]
    u_k = u_b[keep_mask]
    v_k = v_b[keep_mask]
    dist_k = dist[keep_mask]
    bound_k = bound_mask[keep_mask]

    R_k = R_all[tri_idx_k]
    q_tri_k = q_all[tri_idx_k]
    q_tri_inv_k = quat_conj_wxyz(q_tri_k)

    delta_w = sp_k - closest_k.astype(np.float64)
    local_offset = np.einsum("nji,nj->ni", R_k, delta_w).astype(np.float32)

    local_rot = quat_mul_batch_wxyz(q_tri_inv_k, sr_k)

    if splat_normals is not None and len(splat_normals) == len(sp):
        sn_k = np.asarray(splat_normals, dtype=np.float64)[keep_mask]
    else:
        R_sp = quat_to_mat3_batch(sr_k)
        min_ax = np.argmin(ss_k, axis=1)
        sn_k = R_sp[np.arange(len(ss_k)), :, min_ax]
    local_nrm = np.einsum("nji,nj->ni", R_k, sn_k).astype(np.float32)
    ln_l = np.linalg.norm(local_nrm, axis=1, keepdims=True)
    local_nrm = np.where(ln_l > _EPS, local_nrm / np.maximum(ln_l, _EPS), np.array([0.0, 0.0, 1.0], dtype=np.float32))

    tri_counts = np.bincount(tri_idx_k, minlength=len(t)).astype(np.float64)
    tri_a = np.maximum(0.5 * np.linalg.norm(np.cross(p1_all - p0_all, p2_all - p0_all), axis=1), 1e-18)
    tri_dens = tri_counts / tri_a
    s_dens = np.log1p(tri_dens[tri_idx_k])
    p98 = float(np.percentile(s_dens, 98)) if len(s_dens) else 1.0
    density_heat = np.clip(s_dens / max(p98, 1e-4), 0.0, 1.0).astype(np.float32)

    c_tris = t[tri_idx_k]
    bary = np.column_stack([u_k, v_k, np.zeros(len(u_k), dtype=np.float32)]).astype(np.float32)

    return {
        "keep_mask": keep_mask,
        "bound_mask": bound_k,
        "bound_count": int(bound_mask.sum()),
        "unbound_count": int((~bound_mask).sum()),
        "v0": c_tris[:, 0].astype(np.int32),
        "v1": c_tris[:, 1].astype(np.int32),
        "v2": c_tris[:, 2].astype(np.int32),
        "bary": bary,
        "local_offset": local_offset,
        "local_rot": local_rot,
        "rest_scale": ss_k.astype(np.float32),
        "rest_metric": metrics_all[tri_idx_k].astype(np.float32),
        "local_normal": local_nrm,
        "rest_tri_rot_inv": q_tri_inv_k,
        "density_heat": density_heat,
        "mean_bind_distance": round(float(np.mean(dist_k)) if len(dist_k) else 0.0, 6),
        "max_bind_distance_seen": round(float(np.max(dist_k)) if len(dist_k) else 0.0, 6),
    }


# ---------------------------------------------------------------------------
# Reference NumPy forward evaluator (exact parity target for Blender GN rig)
# ---------------------------------------------------------------------------

def evaluate_triangle_bound_splats(
    deformed_verts,
    v0,
    v1,
    v2,
    bary,
    local_offset,
    local_rot,
    rest_scale,
    rest_metric,
    local_normal,
    *,
    rest_tri_rot_inv=None,
    rest_sh_bands=None,
    bound_mask=None,
    rest_positions=None,
    rest_rotations=None,
    rest_normals=None,
    deform_scale_mode="ANISOTROPIC",
    min_stretch=0.45,
    max_stretch=2.2,
    splat_scale_mult=1.0,
    rotate_sh_l1=True,
):
    """Exact NumPy reference implementation of the ``ANGELO_GSPLAT_RIG`` Geometry Nodes deformation graph."""
    dv = np.asarray(deformed_verts, dtype=np.float64)
    p0 = dv[np.asarray(v0, dtype=np.int64)]
    p1 = dv[np.asarray(v1, dtype=np.int64)]
    p2 = dv[np.asarray(v2, dtype=np.int64)]

    _R_curr, q_curr, _areas, curr_metric, _n_curr = triangle_frames(p0, p1, p2)

    u = np.asarray(bary, dtype=np.float64)[:, 0]
    v_w = np.asarray(bary, dtype=np.float64)[:, 1]
    a = 1.0 - u - v_w
    p_surf = a[:, None] * p0 + u[:, None] * p1 + v_w[:, None] * p2

    rm = np.asarray(rest_metric, dtype=np.float64)
    cm = curr_metric.astype(np.float64)
    min_s = float(min_stretch)
    max_s = max(min_s, float(max_stretch))
    st = np.clip(cm[:, 0] / np.maximum(rm[:, 0], _EPS), min_s, max_s)
    sb = np.clip(cm[:, 1] / np.maximum(rm[:, 1], _EPS), min_s, max_s)
    sn = np.clip(np.sqrt(st * sb), min_s, max_s)
    s_iso = np.clip(cm[:, 2] / np.maximum(rm[:, 2], _EPS), min_s, max_s)

    mode = str(deform_scale_mode or "ANISOTROPIC").upper()
    if mode == "RIGID":
        s_fac_tri = np.ones((len(p0), 3), dtype=np.float64)
        off_scale = np.ones((len(p0), 1), dtype=np.float64)
    elif mode == "ISOTROPIC":
        s_fac_tri = np.column_stack([s_iso, s_iso, s_iso])
        off_scale = s_iso[:, None]
    else:
        s_fac_tri = np.column_stack([st, sb, sn])
        off_scale = sn[:, None]

    # Project anisotropic triangle stretch into each splat's own local axes via R_local:
    # For splat local axis k in {X, Y, Z}, stretched length = ||diag(s_fac_tri) @ (R_local e_k)||.
    # For Mesh-to-3DGS (R_local == I) this reduces identically to s_fac_tri; for rotated captures
    # it stretches along the exact physical axes aligned with the triangle's deformation!
    R_loc = quat_to_mat3_batch(local_rot)  # (N, 3, 3), columns are rotated basis vectors
    sx_loc = np.linalg.norm(R_loc[:, :, 0] * s_fac_tri, axis=1)
    sy_loc = np.linalg.norm(R_loc[:, :, 1] * s_fac_tri, axis=1)
    sz_loc = np.linalg.norm(R_loc[:, :, 2] * s_fac_tri, axis=1)
    s_fac_splat = np.column_stack([sx_loc, sy_loc, sz_loc])

    lo = np.asarray(local_offset, dtype=np.float64)
    world_off = quat_rotate_vec_batch(q_curr, lo * off_scale).astype(np.float64)
    pos_new = (p_surf + world_off).astype(np.float32)

    rot_new = quat_mul_batch_wxyz(q_curr, local_rot)
    scale_new = (np.asarray(rest_scale, dtype=np.float64) * s_fac_splat * float(splat_scale_mult)).astype(np.float32)
    nrm_new = quat_rotate_vec_batch(q_curr, local_normal)

    # Collapsed-triangle opacity fade: area ratio < 0.05 fades smoothly to 0
    area_ratio = (cm[:, 2] / np.maximum(rm[:, 2], _EPS)) ** 2
    area_fade = np.clip(area_ratio / 0.05, 0.0, 1.0).astype(np.float32)

    bm = np.asarray(bound_mask, dtype=bool) if bound_mask is not None else None
    if bm is not None and not bm.all():
        unb = ~bm
        if rest_positions is not None:
            pos_new[unb] = np.asarray(rest_positions, dtype=np.float32)[unb]
        if rest_rotations is not None:
            rot_new[unb] = np.asarray(rest_rotations, dtype=np.float32)[unb]
        scale_new[unb] = (np.asarray(rest_scale, dtype=np.float32)[unb] * float(splat_scale_mult)).astype(np.float32)
        if rest_normals is not None:
            nrm_new[unb] = np.asarray(rest_normals, dtype=np.float32)[unb]
        area_fade[unb] = 1.0

    out = {
        "positions": pos_new,
        "rotations": rot_new,
        "scales": scale_new,
        "normals": nrm_new,
        "area_fade": area_fade,
    }
    if rotate_sh_l1 and rest_tri_rot_inv is not None and rest_sh_bands is not None and len(rest_sh_bands) >= 3:
        dR_q = quat_mul_batch_wxyz(q_curr, rest_tri_rot_inv)
        sh0_r, sh1_r, sh2_r = rotate_sh_band1_batch(rest_sh_bands[0], rest_sh_bands[1], rest_sh_bands[2], dR_q)
        if bm is not None and not bm.all():
            unb = ~bm
            sh0_r[unb] = np.asarray(rest_sh_bands[0], dtype=np.float32)[unb]
            sh1_r[unb] = np.asarray(rest_sh_bands[1], dtype=np.float32)[unb]
            sh2_r[unb] = np.asarray(rest_sh_bands[2], dtype=np.float32)[unb]
        out["sh_l1"] = (sh0_r, sh1_r, sh2_r)
    return out


# ---------------------------------------------------------------------------
# Detail-preserving Splat Optimization (thins redundant flat-region splats)
# ---------------------------------------------------------------------------

def optimize_splat_indices(
    positions,
    opacities,
    scales,
    *,
    density_heat=None,
    target_splats=None,
    reduction_ratio=None,
    preserve_detail_weight=0.85,
    min_opacity=0.03,
    dilate_survivors=True,
    seed=42,
):
    """Select surviving splat indices and per-splat radius dilation factors to cut splat count cleanly."""
    pos = np.asarray(positions, dtype=np.float64)
    op = np.asarray(opacities, dtype=np.float64)
    sc = np.asarray(scales, dtype=np.float64)
    n = len(pos)
    if n == 0:
        return np.zeros(0, dtype=np.int64), np.ones(0, dtype=np.float32)

    valid = (
        np.isfinite(pos).all(axis=1)
        & np.isfinite(op)
        & np.isfinite(sc).all(axis=1)
        & (op >= float(min_opacity))
        & (sc.max(axis=1) > 1e-7)
    )
    valid_idx = np.flatnonzero(valid)
    if len(valid_idx) == 0:
        return np.zeros(0, dtype=np.int64), np.ones(0, dtype=np.float32)

    if reduction_ratio is not None:
        k_target = max(16, int(round(len(valid_idx) * float(np.clip(reduction_ratio, 0.05, 0.98)))))
    elif target_splats is not None:
        k_target = max(16, min(len(valid_idx), int(target_splats)))
    else:
        k_target = max(16, int(round(len(valid_idx) * 0.5)))

    if k_target >= len(valid_idx):
        return valid_idx.astype(np.int64), np.ones(len(valid_idx), dtype=np.float32)

    if density_heat is not None and len(density_heat) == n:
        heat = np.clip(np.asarray(density_heat, dtype=np.float64)[valid_idx], 0.0, 1.0)
    else:
        # Geometric mean of the two largest axes (orientation-independent surfel radius)
        s_sorted = np.sort(sc[valid_idx], axis=1)
        rad = np.sqrt(np.maximum(s_sorted[:, 1] * s_sorted[:, 2], 1e-12))
        med = max(float(np.median(rad)), 1e-6)
        heat = np.clip(1.0 - (rad / (2.0 * med)), 0.0, 1.0)

    r_med = max(float(np.median(sc[valid_idx].max(axis=1))), 1e-5)
    cell = max(r_med * 1.5, 1e-5)
    vp = pos[valid_idx]
    keys = np.floor((vp - vp.min(axis=0)) / cell).astype(np.int64)
    dims = keys.max(axis=0) + 2
    if float(np.prod(dims, dtype=np.float64)) < 2.0 ** 60:
        code = (keys[:, 0] * dims[1] + keys[:, 1]) * dims[2] + keys[:, 2]
        _u, inv, cnts = np.unique(code, return_inverse=True, return_counts=True)
        local_crowd = cnts[inv].astype(np.float64)
    else:
        local_crowd = np.ones(len(valid_idx), dtype=np.float64)

    pw = float(np.clip(preserve_detail_weight, 0.0, 1.0))
    rng = np.random.default_rng(int(seed))
    jitter = rng.random(len(valid_idx)) * 0.15
    score = (
        pw * (1.25 * heat)
        + (1.0 - pw) * 0.35
        + 0.30 * op[valid_idx]
        - 0.45 * np.log1p(np.maximum(local_crowd - 1.0, 0.0)) * (1.0 - 0.85 * pw * heat)
        + jitter
    )

    keep_local = np.argpartition(score, len(valid_idx) - k_target)[len(valid_idx) - k_target:]
    keep_local = np.sort(keep_local)
    kept_idx = valid_idx[keep_local]

    if dilate_survivors:
        overall_ratio = len(valid_idx) / max(float(k_target), 1.0)
        flatness_fac = 1.0 - 0.85 * pw * heat[keep_local]
        dilate = np.sqrt(1.0 + (overall_ratio - 1.0) * flatness_fac)
        dilate = np.clip(dilate, 1.0, 1.85).astype(np.float32)
    else:
        dilate = np.ones(len(kept_idx), dtype=np.float32)

    return kept_idx.astype(np.int64), dilate


def dilate_two_largest_axes(scales, dilate_factors):
    """Apply per-splat ``dilate_factors`` only to each splat's two largest axes, preserving pancake thickness."""
    sc = np.asarray(scales, dtype=np.float32)
    d = np.asarray(dilate_factors, dtype=np.float32).reshape(-1)
    if len(sc) == 0:
        return sc.copy()
    thin_ax = np.argmin(sc, axis=1)
    mul = np.repeat(d[:, None], 3, axis=1)
    mul[np.arange(len(sc)), thin_ax] = 1.0
    return (sc * mul).astype(np.float32)
