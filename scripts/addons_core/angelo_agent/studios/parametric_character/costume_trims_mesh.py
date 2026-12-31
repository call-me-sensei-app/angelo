# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy watertight all-quad local geometry builders for Track 3B Costume Trims."""

import math

from .spec import COSTUME_TRIM_KINDS


def _frame_from_normal(out_n):
    import numpy as np

    n = np.asarray(out_n, dtype=np.float64)
    n /= max(float(np.linalg.norm(n)), 1e-9)
    up_ref = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    if abs(float(np.dot(n, up_ref))) > 0.92:
        up_ref = np.array([0.0, -1.0, 0.0], dtype=np.float64)
    t = np.cross(up_ref, n)
    t /= max(float(np.linalg.norm(t)), 1e-9)
    b = np.cross(n, t)
    b /= max(float(np.linalg.norm(b)), 1e-9)
    return t, b, n


def _cap_even_ring(verts, faces, uvs, mat_ids, ring_ids, mat_idx, *, reverse=False):
    """Close an even-vertex loop with clean quads (zero boundary edges, 100% quads)."""
    import numpy as np

    ids = list(reversed(ring_ids)) if reverse else list(ring_ids)
    n = len(ids)
    if n == 4:
        faces.append((ids[0], ids[1], ids[2], ids[3]))
        uvs.append(((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)))
        mat_ids.append(mat_idx)
        return
    c_idx = len(verts)
    verts.append(np.mean([verts[i] for i in ids], axis=0))
    half = n // 2
    for k in range(half):
        i0, i1, i2 = ids[2 * k], ids[2 * k + 1], ids[(2 * k + 2) % n]
        faces.append((c_idx, i0, i1, i2))
        a0, a1, a2 = (2.0 * math.pi * (2 * k)) / n, (2.0 * math.pi * (2 * k + 1)) / n, (2.0 * math.pi * (2 * k + 2)) / n
        uvs.append((
            (0.5, 0.5),
            (0.5 + 0.4 * math.cos(a0), 0.5 + 0.4 * math.sin(a0)),
            (0.5 + 0.4 * math.cos(a1), 0.5 + 0.4 * math.sin(a1)),
            (0.5 + 0.4 * math.cos(a2), 0.5 + 0.4 * math.sin(a2)),
        ))
        mat_ids.append(mat_idx)


def _append_tube(verts, faces, uvs, mat_ids, centers, radius, n_sides=8, mat_idx=0):
    import numpy as np

    n_c = len(centers)
    if n_c < 2:
        return
    n_sides = max(4, n_sides + (n_sides % 2))
    base = len(verts)
    for i, c in enumerate(centers):
        tang = centers[min(n_c - 1, i + 1)] - centers[max(0, i - 1)]
        tang /= max(float(np.linalg.norm(tang)), 1e-9)
        ref = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        if abs(float(np.dot(tang, ref))) > 0.9:
            ref = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        u_ax = np.cross(tang, ref)
        u_ax /= max(float(np.linalg.norm(u_ax)), 1e-9)
        v_ax = np.cross(tang, u_ax)
        rad = radius[i] if isinstance(radius, (list, tuple)) else float(radius)
        for s in range(n_sides):
            ang = (2.0 * math.pi * s) / n_sides
            verts.append(c + rad * (math.cos(ang) * u_ax + math.sin(ang) * v_ax))
    for i in range(n_c - 1):
        v0, v1 = i / float(n_c - 1), (i + 1) / float(n_c - 1)
        for s in range(n_sides):
            sn = (s + 1) % n_sides
            u0, u1 = s / float(n_sides), (s + 1) / float(n_sides)
            faces.append((base + i * n_sides + s, base + i * n_sides + sn, base + (i + 1) * n_sides + sn, base + (i + 1) * n_sides + s))
            uvs.append(((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
            mat_ids.append(mat_idx)
    _cap_even_ring(verts, faces, uvs, mat_ids, [base + s for s in range(n_sides)], mat_idx, reverse=True)
    _cap_even_ring(verts, faces, uvs, mat_ids, [base + (n_c - 1) * n_sides + s for s in range(n_sides)], mat_idx, reverse=False)


def _append_ribbon_strip(verts, faces, uvs, mat_ids, centers, side_vecs, widths, thickness, mat_idx=0):
    import numpy as np

    n_c = len(centers)
    if n_c < 2:
        return
    base = len(verts)
    for i, (c, sv, w) in enumerate(zip(centers, side_vecs, widths)):
        tang = centers[min(n_c - 1, i + 1)] - centers[max(0, i - 1)]
        tang /= max(float(np.linalg.norm(tang)), 1e-9)
        nrm = np.cross(sv, tang)
        nrm /= max(float(np.linalg.norm(nrm)), 1e-9)
        hw, ht = 0.5 * float(w), 0.5 * float(thickness)
        verts.append(c - sv * hw + nrm * ht)
        verts.append(c + sv * hw + nrm * ht)
        verts.append(c + sv * hw - nrm * ht)
        verts.append(c - sv * hw - nrm * ht)
    for i in range(n_c - 1):
        v0, v1 = i / float(n_c - 1), (i + 1) / float(n_c - 1)
        r0, r1 = base + i * 4, base + (i + 1) * 4
        for side_i in range(4):
            sn = (side_i + 1) % 4
            faces.append((r0 + side_i, r0 + sn, r1 + sn, r1 + side_i))
            uvs.append(((0.0, v0), (1.0, v0), (1.0, v1), (0.0, v1)))
            mat_ids.append(mat_idx)
    _cap_even_ring(verts, faces, uvs, mat_ids, [base, base + 1, base + 2, base + 3], mat_idx, reverse=True)
    end = base + (n_c - 1) * 4
    _cap_even_ring(verts, faces, uvs, mat_ids, [end, end + 1, end + 2, end + 3], mat_idx, reverse=False)


def generate_trim_local_mesh(kind, *, scale_m=0.08, count=3):
    """Build closed watertight local-space all-quad trim geometry centered at origin with ``+Z`` outward."""
    import numpy as np

    k = str(kind or "RIBBON_BOW").strip().upper()
    if k not in COSTUME_TRIM_KINDS:
        raise ValueError(f"Unknown costume trim kind {kind!r}; expected one of {', '.join(COSTUME_TRIM_KINDS)}")
    s = max(0.015, min(0.50, float(scale_m or 0.08)))
    cnt = max(1, min(12, int(count or 3)))
    verts, faces, uvs, mat_ids = [], [], [], []

    if k == "RIBBON_BOW":
        knot_c = [np.array([0.0, (-0.12 + 0.24 * i / 4.0) * s, 0.14 * s]) for i in range(5)]
        _append_tube(verts, faces, uvs, mat_ids, knot_c, 0.12 * s, n_sides=8, mat_idx=1)
        for sgn in (-1.0, 1.0):
            loop_c, loop_sv, loop_w = [], [], []
            for i in range(13):
                th = (2.0 * math.pi * i) / 12.0
                loop_c.append(np.array([
                    sgn * (0.08 + 0.42 * (0.5 - 0.5 * math.cos(th))) * s,
                    0.26 * math.sin(th) * s,
                    (0.12 + 0.12 * math.sin(0.5 * th)) * s,
                ]))
                loop_sv.append(np.array([0.0, 1.0, 0.0]))
                loop_w.append((0.14 + 0.12 * math.sin(0.5 * th)) * s)
            _append_ribbon_strip(verts, faces, uvs, mat_ids, loop_c, loop_sv, loop_w, 0.025 * s, mat_idx=0)
            tail_c, tail_sv, tail_w = [], [], []
            for i in range(9):
                t = i / 8.0
                tail_c.append(np.array([
                    sgn * (0.08 + 0.28 * t + 0.04 * math.sin(t * math.pi)) * s,
                    (-0.08 - 0.85 * t) * s,
                    (0.10 + 0.06 * math.sin(t * math.pi)) * s,
                ]))
                tail_sv.append(np.array([1.0, 0.0, 0.0]))
                tail_w.append((0.14 + 0.10 * t) * s)
            _append_ribbon_strip(verts, faces, uvs, mat_ids, tail_c, tail_sv, tail_w, 0.020 * s, mat_idx=0)

    elif k == "BRAIDED_CORD":
        for row in range(cnt):
            y_off = ((row - 0.5 * (cnt - 1)) * 0.42) * s
            for strand in (0, 1):
                phase = strand * math.pi
                pts = [
                    np.array([
                        (-0.55 + 1.10 * (i / 16.0)) * s,
                        y_off + 0.032 * s * math.cos((i / 16.0) * 6.0 * math.pi + phase),
                        0.05 * s + 0.032 * s * math.sin((i / 16.0) * 6.0 * math.pi + phase) + 0.03 * s * math.sin(math.pi * i / 16.0),
                    ])
                    for i in range(17)
                ]
                _append_tube(verts, faces, uvs, mat_ids, pts, 0.026 * s, n_sides=6, mat_idx=0)
            for sgn in (-1.0, 1.0):
                b_pts = [np.array([sgn * 0.56 * s, y_off, (0.02 + 0.08 * j / 3.0) * s]) for j in range(4)]
                _append_tube(verts, faces, uvs, mat_ids, b_pts, [0.065 * s, 0.075 * s, 0.070 * s, 0.035 * s], n_sides=8, mat_idx=1)

    elif k == "EPAULETTE_FRINGE":
        pad_c = [np.array([(-0.48 + 0.96 * i / 8.0) * s, 0.0, (0.04 + 0.06 * math.sin(math.pi * i / 8.0)) * s]) for i in range(9)]
        pad_sv = [np.array([0.0, 1.0, 0.0]) for _ in range(9)]
        pad_w = [(0.34 + 0.08 * math.sin(math.pi * i / 8.0)) * s for i in range(9)]
        _append_ribbon_strip(verts, faces, uvs, mat_ids, pad_c, pad_sv, pad_w, 0.05 * s, mat_idx=0)
        n_tassels = max(5, min(14, cnt * 3))
        for ti in range(n_tassels):
            u = (ti / float(max(1, n_tassels - 1))) - 0.5
            t_pts = [np.array([0.46 * s + 0.06 * s * (j / 4.0), u * 0.36 * s, (0.04 - 0.42 * (j / 4.0)) * s]) for j in range(5)]
            _append_tube(verts, faces, uvs, mat_ids, t_pts, 0.022 * s, n_sides=6, mat_idx=1)

    elif k == "LACE_RUFFLE":
        n_seg = max(16, cnt * 10)
        rc, rsv, rw = [], [], []
        for i in range(n_seg + 1):
            t = i / float(n_seg)
            ang = 2.0 * math.pi * t * (cnt * 2)
            rc.append(np.array([(-0.75 + 1.50 * t) * s, 0.0, (0.05 + 0.055 * math.sin(ang)) * s]))
            rsv.append(np.array([0.0, 1.0, 0.0]))
            rw.append((0.22 + 0.04 * math.cos(ang)) * s)
        _append_ribbon_strip(verts, faces, uvs, mat_ids, rc, rsv, rw, 0.016 * s, mat_idx=0)

    else:  # STAR_ORNAMENT
        n_pts = 10
        r_out, r_in = 0.52 * s, 0.22 * s
        z_front, z_mid, z_back = 0.14 * s, 0.06 * s, 0.01 * s
        ring_mid, ring_in = [], []
        for i in range(n_pts):
            ang = math.pi * 0.5 + (2.0 * math.pi * i) / n_pts
            rad = r_out if (i % 2 == 0) else r_in
            ring_mid.append(np.array([rad * math.cos(ang), rad * math.sin(ang), z_mid]))
            ring_in.append(np.array([0.28 * rad * math.cos(ang), 0.28 * rad * math.sin(ang), z_front]))
        ring_back = [np.array([p[0] * 0.72, p[1] * 0.72, z_back]) for p in ring_mid]
        base = len(verts)
        verts.extend(ring_in)
        verts.extend(ring_mid)
        verts.extend(ring_back)

        def _star_uv(pt):
            return (0.5 + 0.45 * float(pt[0]) / max(r_out, 1e-5), 0.5 + 0.45 * float(pt[1]) / max(r_out, 1e-5))

        for i in range(n_pts):
            inext = (i + 1) % n_pts
            faces.append((base + i, base + inext, base + n_pts + inext, base + n_pts + i))
            uvs.append((_star_uv(ring_in[i]), _star_uv(ring_in[inext]), _star_uv(ring_mid[inext]), _star_uv(ring_mid[i])))
            mat_ids.append(1)
            faces.append((base + n_pts + i, base + n_pts + inext, base + 2 * n_pts + inext, base + 2 * n_pts + i))
            uvs.append(((i / float(n_pts), 0.0), ((i + 1) / float(n_pts), 0.0), ((i + 1) / float(n_pts), 0.25), (i / float(n_pts), 0.25)))
            mat_ids.append(0)
        _cap_even_ring(verts, faces, uvs, mat_ids, [base + i for i in range(n_pts)], 1, reverse=False)
        _cap_even_ring(verts, faces, uvs, mat_ids, [base + 2 * n_pts + i for i in range(n_pts)], 0, reverse=True)

    return {
        "verts": np.asarray(verts, dtype=np.float64),
        "faces": faces,
        "face_uvs": uvs,
        "face_mat_indices": mat_ids,
    }
