# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy barycentric Darboux surface-anchor math (cross-platform, lazy numpy)."""

import hashlib


def _topology_fingerprint(n_verts, tris):
    """Deterministic topology hash covering vertex count + triangle connectivity."""
    import numpy as np

    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    h = hashlib.sha256()
    h.update(f"{int(n_verts)}:{len(t)}:".encode("ascii"))
    if len(t) > 0:
        step = max(1, len(t) // 256)
        h.update(np.ascontiguousarray(t[::step], dtype=np.int32).tobytes())
        h.update(np.ascontiguousarray(t[-1:], dtype=np.int32).tobytes())
    return h.hexdigest()[:16]


def _signed_vol_sign(hv, sample_tris):
    """Return +1/-1/0 orientation parity of ``sample_tris`` around centroid (flips under reflection)."""
    import numpy as np

    if len(sample_tris) == 0 or len(hv) < 4:
        return 0
    st = np.asarray(sample_tris, dtype=np.int32)
    if int(st.max()) >= len(hv) or int(st.min()) < 0:
        return 0
    c = hv.mean(axis=0)
    a = hv[st[:, 0]] - c
    b = hv[st[:, 1]] - c
    d = hv[st[:, 2]] - c
    vol = float(np.sum(np.einsum("ij,ij->i", a, np.cross(b, d))))
    scale = float(np.max(np.abs(hv - c))) ** 3
    if abs(vol) <= max(scale * 1e-10, 1e-24):
        return 0
    return 1 if vol > 0.0 else -1


def _darboux_frame_np(v0, v1, v2, *, flip_normal=False):
    """Return orthonormal Darboux basis ``(T, B, N)`` for triangle ``(v0, v1, v2)``."""
    import numpy as np

    e1 = v1 - v0
    e2 = v2 - v0
    e1_n = float(np.linalg.norm(e1))
    e2_n = float(np.linalg.norm(e2))
    scale = max(e1_n, e2_n, 1e-15)
    if e1_n < 1e-10 * scale:
        t_vec = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    else:
        t_vec = e1 / e1_n
    n_raw = np.cross(e1, e2)
    n_len = float(np.linalg.norm(n_raw))
    if n_len < 1e-10 * (scale * scale):
        ref = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        if abs(float(np.dot(t_vec, ref))) > 0.9:
            ref = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        n_vec = np.cross(t_vec, ref)
        n_vec /= max(float(np.linalg.norm(n_vec)), 1e-15)
    else:
        n_vec = n_raw / n_len
    if flip_normal:
        n_vec = -n_vec
    b_vec = np.cross(n_vec, t_vec)
    b_len = float(np.linalg.norm(b_vec))
    if b_len > 1e-15:
        b_vec /= b_len
    return t_vec, b_vec, n_vec


def _closest_point_on_triangle(p, a, b, c):
    """Scale-invariant exact closest point and barycentric weights ``(u, v, w)`` on triangle ``(a, b, c)``."""
    import numpy as np

    ab = b - a
    ac = c - a
    scale = max(float(np.linalg.norm(ab)), float(np.linalg.norm(ac)), 1e-15)
    inv_s = 1.0 / scale
    ab_s = ab * inv_s
    ac_s = ac * inv_s
    ap_s = (p - a) * inv_s

    d1 = float(np.dot(ab_s, ap_s))
    d2 = float(np.dot(ac_s, ap_s))
    if d1 <= 0.0 and d2 <= 0.0:
        return a.copy(), (1.0, 0.0, 0.0)
    bp_s = (p - b) * inv_s
    d3 = float(np.dot(ab_s, bp_s))
    d4 = float(np.dot(ac_s, bp_s))
    if d3 >= 0.0 and d4 <= d3:
        return b.copy(), (0.0, 1.0, 0.0)
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        denom_e = d1 - d3
        v = d1 / denom_e if abs(denom_e) > 1e-15 else 0.0
        v = max(0.0, min(1.0, v))
        return a + v * ab, (1.0 - v, v, 0.0)
    cp_s = (p - c) * inv_s
    d5 = float(np.dot(ab_s, cp_s))
    d6 = float(np.dot(ac_s, cp_s))
    if d6 >= 0.0 and d5 <= d6:
        return c.copy(), (0.0, 0.0, 1.0)
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        denom_e = d2 - d6
        w = d2 / denom_e if abs(denom_e) > 1e-15 else 0.0
        w = max(0.0, min(1.0, w))
        return a + w * ac, (1.0 - w, 0.0, w)
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        denom_e = (d4 - d3) + (d5 - d6)
        w = (d4 - d3) / denom_e if abs(denom_e) > 1e-15 else 0.0
        w = max(0.0, min(1.0, w))
        return b + w * (c - b), (0.0, 1.0 - w, w)
    sum_v = va + vb + vc
    if abs(sum_v) <= 1e-15:
        return a.copy(), (1.0, 0.0, 0.0)
    inv_sum = 1.0 / sum_v
    v = vb * inv_sum
    w = vc * inv_sum
    u = 1.0 - v - w
    return a + ab * v + ac * w, (u, v, w)


def compute_barycentric_anchor_records(
    host_verts,
    host_tris,
    sample_points,
    *,
    rigid_group=False,
    host_handedness=1,
):
    """Bind ``sample_points`` ``(M, 3)`` to exact nearest non-degenerate host triangles."""
    import numpy as np

    hv = np.asarray(host_verts, dtype=np.float64)
    ht = np.asarray(host_tris, dtype=np.int32).reshape(-1, 3)
    pts = np.asarray(sample_points, dtype=np.float64).reshape(-1, 3)
    if len(hv) < 3 or len(ht) == 0 or len(pts) == 0:
        return {"version": 2, "rigid_group": bool(rigid_group), "records": []}

    tri_pts = hv[ht]
    e1 = tri_pts[:, 1] - tri_pts[:, 0]
    e2 = tri_pts[:, 2] - tri_pts[:, 0]
    area2 = np.linalg.norm(np.cross(e1, e2), axis=1)
    mesh_scale = max(float(np.max(np.ptp(hv, axis=0))), 1e-9)
    valid_mask = area2 > (mesh_scale * mesh_scale) * 1e-14
    valid_ids = np.flatnonzero(valid_mask)
    if len(valid_ids) == 0:
        valid_ids = np.arange(len(ht), dtype=np.int32)
    ht_v = ht[valid_ids]
    tp_v = hv[ht_v]
    tri_min = tp_v.min(axis=1)
    tri_max = tp_v.max(axis=1)
    tri_centers = tp_v.mean(axis=1)
    n_t = len(ht_v)
    n_seed = min(64, n_t)

    vol_step = max(1, n_t // 64)
    vol_tris = ht_v[::vol_step][:64].tolist()
    vol_sign = _signed_vol_sign(hv, vol_tris)
    flip_bind = int(host_handedness) < 0

    def _bind_point(pt):
        d2_c = np.sum((tri_centers - pt) ** 2, axis=1)
        if n_seed < n_t:
            seed_idx = np.argpartition(d2_c, n_seed - 1)[:n_seed]
        else:
            seed_idx = np.arange(n_t)
        best_dist2 = float("inf")
        best_t = int(seed_idx[0])
        best_cp = hv[ht_v[best_t, 0]]
        best_uvw = (1.0, 0.0, 0.0)
        tested = set()
        for ti in seed_idx:
            t_int = int(ti)
            tested.add(t_int)
            i0, i1, i2 = int(ht_v[t_int, 0]), int(ht_v[t_int, 1]), int(ht_v[t_int, 2])
            cp, uvw = _closest_point_on_triangle(pt, hv[i0], hv[i1], hv[i2])
            dd = float(np.dot(pt - cp, pt - cp))
            if dd < best_dist2:
                best_dist2, best_t, best_cp, best_uvw = dd, t_int, cp, uvw
        if n_seed < n_t:
            clamped = np.maximum(0.0, np.maximum(tri_min - pt, pt - tri_max))
            aabb_d2 = np.sum(clamped * clamped, axis=1)
            extra = np.flatnonzero(aabb_d2 <= best_dist2 + 1e-18)
            for ti in extra:
                t_int = int(ti)
                if t_int in tested:
                    continue
                i0, i1, i2 = int(ht_v[t_int, 0]), int(ht_v[t_int, 1]), int(ht_v[t_int, 2])
                cp, uvw = _closest_point_on_triangle(pt, hv[i0], hv[i1], hv[i2])
                dd = float(np.dot(pt - cp, pt - cp))
                if dd < best_dist2:
                    best_dist2, best_t, best_cp, best_uvw = dd, t_int, cp, uvw

        i0, i1, i2 = int(ht_v[best_t, 0]), int(ht_v[best_t, 1]), int(ht_v[best_t, 2])
        t_vec, b_vec, n_vec = _darboux_frame_np(hv[i0], hv[i1], hv[i2], flip_normal=flip_bind)
        diff = pt - best_cp
        local_off = (
            float(np.dot(diff, t_vec)),
            float(np.dot(diff, b_vec)),
            float(np.dot(diff, n_vec)),
        )
        return (i0, i1, i2), best_uvw, local_off, best_cp, (t_vec, b_vec, n_vec)

    meta_common = {
        "version": 2,
        "host_handedness": -1 if flip_bind else 1,
        "vol_sign": int(vol_sign),
        "vol_tris": vol_tris,
        "host_tri_hash": _topology_fingerprint(len(hv), ht),
    }

    if rigid_group:
        centroid = pts.mean(axis=0)
        v_ids, uvw, _off, closest, (t_vec, b_vec, n_vec) = _bind_point(centroid)
        rels = pts - closest
        local_coords = np.column_stack([rels @ t_vec, rels @ b_vec, rels @ n_vec])
        return {
            **meta_common,
            "rigid_group": True,
            "tri_verts": [int(v_ids[0]), int(v_ids[1]), int(v_ids[2])],
            "uvw": [round(float(x), 10) for x in uvw],
            "local_offsets": [[round(float(c), 9) for c in row] for row in local_coords],
        }

    records = []
    for pt in pts:
        v_ids, uvw, local_off, _cp, _frame = _bind_point(pt)
        records.append([
            int(v_ids[0]), int(v_ids[1]), int(v_ids[2]),
            round(float(uvw[0]), 10), round(float(uvw[1]), 10), round(float(uvw[2]), 10),
            round(float(local_off[0]), 9), round(float(local_off[1]), 9), round(float(local_off[2]), 9),
        ])
    return {**meta_common, "rigid_group": False, "records": records}


def _norm_uvw(u, v, w):
    s = float(u) + float(v) + float(w)
    if abs(s) > 1e-12:
        return float(u) / s, float(v) / s, float(w) / s
    return 1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0


def evaluate_barycentric_anchors(host_verts, anchor_data, *, host_handedness=None):
    """Evaluate new world positions ``(M, 3)`` from deformed ``host_verts`` and ``anchor_data``."""
    import numpy as np

    hv = np.asarray(host_verts, dtype=np.float64)
    n_h = len(hv)
    if not isinstance(anchor_data, dict) or n_h < 3:
        return None

    bind_h = int(anchor_data.get("host_handedness", 1))
    flip_n = False
    if host_handedness is not None:
        flip_n = (int(host_handedness) < 0)
    else:
        bind_vs = int(anchor_data.get("vol_sign", 0))
        vol_tris = anchor_data.get("vol_tris") or ()
        if bind_vs != 0 and vol_tris:
            cur_vs = _signed_vol_sign(hv, vol_tris)
            if cur_vs != 0 and cur_vs != bind_vs:
                flip_n = (bind_h >= 0)
            else:
                flip_n = (bind_h < 0)
        else:
            flip_n = (bind_h < 0)

    if anchor_data.get("rigid_group"):
        tri = anchor_data.get("tri_verts") or ()
        uvw = anchor_data.get("uvw") or ()
        offs = anchor_data.get("local_offsets") or ()
        if len(tri) != 3 or len(uvw) != 3 or not offs or max(tri) >= n_h or min(tri) < 0:
            return None
        u, v, w = _norm_uvw(uvw[0], uvw[1], uvw[2])
        v0, v1, v2 = hv[tri[0]], hv[tri[1]], hv[tri[2]]
        base = u * v0 + v * v1 + w * v2
        t_vec, b_vec, n_vec = _darboux_frame_np(v0, v1, v2, flip_normal=flip_n)
        loc = np.asarray(offs, dtype=np.float64)
        return base[None, :] + loc[:, 0:1] * t_vec[None, :] + loc[:, 1:2] * b_vec[None, :] + loc[:, 2:3] * n_vec[None, :]

    recs = anchor_data.get("records") or ()
    if not recs:
        return None
    out = np.zeros((len(recs), 3), dtype=np.float64)
    for idx, r in enumerate(recs):
        i0, i1, i2 = int(r[0]), int(r[1]), int(r[2])
        if max(i0, i1, i2) >= n_h or min(i0, i1, i2) < 0:
            return None
        u, v, w = _norm_uvw(r[3], r[4], r[5])
        v0, v1, v2 = hv[i0], hv[i1], hv[i2]
        base = u * v0 + v * v1 + w * v2
        t_vec, b_vec, n_vec = _darboux_frame_np(v0, v1, v2, flip_normal=flip_n)
        out[idx] = base + float(r[6]) * t_vec + float(r[7]) * b_vec + float(r[8]) * n_vec
    return out
