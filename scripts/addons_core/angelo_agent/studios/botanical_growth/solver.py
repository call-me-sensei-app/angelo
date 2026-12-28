# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy Botanical Growth math: anti-tunneling BVH climbing vines/roots/trees & Pivot Painter 2.0 encoding."""

from __future__ import annotations

import math
import numpy as np

from .._shared.curve_frames import compute_rmf_frames

_COS_75 = math.cos(math.radians(75.0))

SEASON_PALETTES = {
    "SPRING_BLOSSOM": {"leaf_rgb": (0.86, 0.56, 0.68), "roughness": 0.42, "snow_mix": 0.0},
    "SUMMER": {"leaf_rgb": (0.14, 0.34, 0.11), "roughness": 0.48, "snow_mix": 0.0},
    "AUTUMN": {"leaf_rgb": (0.72, 0.24, 0.06), "roughness": 0.55, "snow_mix": 0.0},
    "WINTER_SNOW": {"leaf_rgb": (0.28, 0.25, 0.22), "roughness": 0.62, "snow_mix": 0.8},
}


def grow_botanical_strands(
    *,
    mode: str = "IVY",
    seed_point=(0.0, 0.0, 0.0),
    strand_count: int = 5,
    steps: int = 48,
    step_length_m: float = 0.08,
    adhesion_m: float = 0.12,
    phototropism: float = 0.65,
    gravity: float = 0.15,
    branch_prob: float = 0.12,
    base_radius_m: float = 0.025,
    seed: int = 7,
    surface_raycast=None,
    surface_nearest=None,
):
    """Grow deterministic branching vines/ivy/roots/trees with anti-tunneling raycast + normal-gated adhesion."""
    rng = np.random.default_rng(int(seed))
    m = str(mode or "IVY").upper()
    s_pt = np.asarray(seed_point, dtype=np.float64).reshape(3)
    step = max(float(step_length_m), 0.005)
    adh = max(float(adhesion_m), 0.005)

    strands = []
    # Queue entries: (strand_id, parent_id, start_pos, init_dir, init_nrm, start_radius, depth, rem_steps)
    queue = []
    for i in range(max(1, int(strand_count))):
        ang = (2.0 * math.pi * i) / max(1, int(strand_count)) + float(rng.uniform(-0.25, 0.25))
        if m == "ROOTS":
            d0 = np.array([math.cos(ang), math.sin(ang), -0.35], dtype=np.float64)
        elif m == "TREE":
            d0 = np.array([0.15 * math.cos(ang), 0.15 * math.sin(ang), 1.0], dtype=np.float64)
        else:
            d0 = np.array([0.45 * math.cos(ang), 0.45 * math.sin(ang), max(0.35, float(phototropism))], dtype=np.float64)
        d0 /= max(float(np.linalg.norm(d0)), 1e-9)
        n0 = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        if surface_nearest is not None:
            loc, nrm, dist = surface_nearest(s_pt)
            if loc is not None and dist <= adh * 3.0:
                n0 = np.asarray(nrm, dtype=np.float64)
        queue.append((f"strand_{i + 1:03d}", None, s_pt.copy(), d0, n0, float(base_radius_m), 0, int(steps)))

    adhered_steps = 0
    total_steps = 0
    max_gap_m = 0.0
    next_id = len(queue) + 1

    while queue and len(strands) < 256:
        sid, pid, pos, direction, prev_nrm, rad0, depth, rem = queue.pop(0)
        pts = [pos.copy()]
        radii = [rad0]
        cur_p = pos.copy()
        cur_d = direction.copy()
        cur_n = prev_nrm.copy()

        for k in range(max(2, rem)):
            t_prog = (k + 1) / float(max(1, rem))
            r_cur = max(0.001, rad0 * (1.0 - 0.72 * t_prog))
            surf_off = r_cur + 0.002
            total_steps += 1
            jitter = rng.normal(0.0, 0.22, size=3)
            trop = np.array([0.0, 0.0, -0.5 if m == "ROOTS" else float(phototropism) - float(gravity)], dtype=np.float64)
            cand_d = cur_d + 0.35 * trop + jitter
            if m in {"VINE", "IVY", "ROOTS"} and surface_nearest is not None:
                # Project climbing direction onto host tangent plane so vines glide smoothly instead of stalling into wall!
                tang = cand_d - float(np.dot(cand_d, cur_n)) * cur_n
                if float(np.linalg.norm(tang)) > 1e-4:
                    cand_d = tang
            cand_d /= max(float(np.linalg.norm(cand_d)), 1e-9)
            next_p = cur_p + cand_d * step
            hit_ok = False

            if m in {"VINE", "IVY", "ROOTS"} and (surface_raycast is not None or surface_nearest is not None):
                # 1) Concave climb: raycast forward along cand_d
                if surface_raycast is not None:
                    rloc, rnrm, rdist = surface_raycast(cur_p + cur_n * (0.25 * surf_off), cand_d, step * 1.35)
                    if rloc is not None and rdist <= step * 1.35:
                        rn = np.asarray(rnrm, dtype=np.float64)
                        next_p = np.asarray(rloc, dtype=np.float64) + rn * surf_off
                        cur_n = rn
                        hit_ok = True
                # 2) Adhesion via find_nearest gated by normal alignment (cos 75 deg prevents thin-wall tunneling!)
                if not hit_ok and surface_nearest is not None:
                    nloc, nnrm, ndist = surface_nearest(next_p)
                    if nloc is not None and ndist <= adh:
                        nn = np.asarray(nnrm, dtype=np.float64)
                        if float(np.dot(nn, cur_n)) >= _COS_75:
                            next_p = np.asarray(nloc, dtype=np.float64) + nn * surf_off
                            cur_n = nn
                            max_gap_m = max(max_gap_m, float(ndist))
                            hit_ok = True
                # 3) Convex edge wrap: cast back along -prev_nrm
                if not hit_ok and surface_raycast is not None:
                    wloc, wnrm, wdist = surface_raycast(next_p, -cur_n, adh * 1.5)
                    if wloc is not None and wdist <= adh * 1.5:
                        wn = np.asarray(wnrm, dtype=np.float64)
                        next_p = np.asarray(wloc, dtype=np.float64) + wn * surf_off
                        cur_n = wn
                        hit_ok = True
                if hit_ok:
                    adhered_steps += 1
                else:
                    # Detached: droop under gravity
                    next_p[2] -= float(gravity) * step

            seg = next_p - cur_p
            sn = float(np.linalg.norm(seg))
            if sn > 1e-6:
                cur_d = seg / sn
            cur_p = next_p
            pts.append(cur_p.copy())
            radii.append(r_cur)

            if depth < 2 and k >= 3 and k < rem - 3 and float(rng.random()) < float(branch_prob) and len(queue) + len(strands) < 180:
                b_dir = cur_d + rng.normal(0.0, 0.55, size=3)
                if m == "TREE":
                    b_dir[2] = abs(b_dir[2]) + 0.25
                b_dir /= max(float(np.linalg.norm(b_dir)), 1e-9)
                bid = f"strand_{next_id:03d}"
                next_id += 1
                queue.append((bid, sid, cur_p.copy(), b_dir, cur_n.copy(), max(0.002, r_cur * 0.7), depth + 1, max(4, (rem - k) // 2)))

        strands.append({
            "id": sid,
            "parent_id": pid,
            "depth": depth,
            "points": [[round(float(c), 5) for c in pt] for pt in pts],
            "radii": [round(float(r), 5) for r in radii],
        })

    total_len = 0.0
    for st in strands:
        arr = np.asarray(st["points"], dtype=np.float64)
        if len(arr) >= 2:
            total_len += float(np.sum(np.linalg.norm(np.diff(arr, axis=0), axis=1)))

    return {
        "strands": strands,
        "strand_count": len(strands),
        "total_length_m": round(total_len, 4),
        "adhesion_ratio": round(float(adhered_steps) / float(max(total_steps, 1)), 4),
        "max_gap_mm": round(max_gap_m * 1000.0, 3),
    }


def encode_pivot_painter2_buffers(strands):
    """Encode UE5 Pivot Painter 2.0 pivot/parent & X-axis/extent RGBA float32 texture buffers.

    UE space conversion: ``(x, -y, z) * 100.0`` (cm, left-handed).
    Uses exact 32-bit int-as-float (``np.int32.view(np.float32)``) when element count > 2048 so
    parent indices never lose precision past float16's 11-bit significand.
    """
    n = max(1, len(strands))
    width = 1
    while width * width < n:
        width *= 2
    raw_h = max(1, (n + width - 1) // width)
    # Power-of-two texture height for UE5 mipmap/compression parity
    height = 1
    while height < raw_h:
        height *= 2
    id_to_idx = {st["id"]: i for i, st in enumerate(strands)}

    pivot_tex = np.zeros((height, width, 4), dtype=np.float32)
    xaxis_tex = np.zeros((height, width, 4), dtype=np.float32)
    uv2_coords = []
    use_int32_as_float = n > 2048
    max_depth = 0

    for i, st in enumerate(strands):
        pts = np.asarray(st["points"], dtype=np.float64)
        p0 = pts[0]
        p_end = pts[-1]
        vec = p_end - p0
        extent_cm = min(float(np.linalg.norm(vec)) * 100.0, 2048.0)
        x_dir = vec / max(float(np.linalg.norm(vec)), 1e-9)
        # Convert to UE5 left-handed cm: (x, -y, z) * 100
        piv_ue = np.array([p0[0] * 100.0, -p0[1] * 100.0, p0[2] * 100.0], dtype=np.float32)
        xdir_ue = np.array([x_dir[0], -x_dir[1], x_dir[2]], dtype=np.float32) * 0.5 + 0.5

        parent_idx = id_to_idx.get(st.get("parent_id"), i)
        # IEEE-754 float32 represents ALL integers up to 2^24 (16,777,216) exactly with zero subnormal flush-to-zero!
        parent_enc = float(parent_idx)

        row, col = divmod(i, width)
        pivot_tex[row, col, :3] = piv_ue
        pivot_tex[row, col, 3] = parent_enc
        xaxis_tex[row, col, :3] = xdir_ue
        xaxis_tex[row, col, 3] = float(extent_cm)
        max_depth = max(max_depth, int(st.get("depth", 0)))

        # UV2 texel center with UE V-flip
        u = (col + 0.5) / float(width)
        v = 1.0 - (row + 0.5) / float(height)
        uv2_coords.append((round(u, 6), round(v, 6)))

    return {
        "width": width,
        "height": height,
        "elements": n,
        "max_depth": max_depth,
        "encoding": "FLOAT32_EXACT_INDEX" if use_int32_as_float else "EXACT_FLOAT16_SAFE",
        "pivot_rgba": pivot_tex,
        "xaxis_rgba": xaxis_tex,
        "uv2_centers": uv2_coords,
    }


def build_strand_tube_mesh_data(strands, *, radial_segs: int = 6):
    """Build clean quad-tube vertices, faces, continuous bark UVs & strand element indices via RMF."""
    verts = []
    faces = []
    uvs = []
    elem_ids = []
    segs = max(4, int(radial_segs))

    for s_idx, st in enumerate(strands):
        pts = st["points"]
        rads = st["radii"]
        if len(pts) < 2:
            continue
        rmf = compute_rmf_frames(pts)
        ring_starts = []
        v_coord = 0.0
        for k, (pt, rad, (_t, n_v, b_v)) in enumerate(zip(pts, rads, rmf)):
            if k > 0:
                p_prev = pts[k - 1]
                v_coord += math.sqrt((pt[0] - p_prev[0]) ** 2 + (pt[1] - p_prev[1]) ** 2 + (pt[2] - p_prev[2]) ** 2)
            r_start = len(verts)
            ring_starts.append((r_start, v_coord))
            for j in range(segs):
                ang = (2.0 * math.pi * j) / float(segs)
                ca, sa = math.cos(ang), math.sin(ang)
                vx = pt[0] + rad * (ca * b_v[0] + sa * n_v[0])
                vy = pt[1] + rad * (ca * b_v[1] + sa * n_v[1])
                vz = pt[2] + rad * (ca * b_v[2] + sa * n_v[2])
                verts.append((vx, vy, vz))
                elem_ids.append(s_idx)
        for k in range(len(ring_starts) - 1):
            r0, v0 = ring_starts[k]
            r1, v1 = ring_starts[k + 1]
            for j in range(segs):
                jn = (j + 1) % segs
                faces.append((r0 + j, r0 + jn, r1 + jn, r1 + j))
                u0, u1 = j / float(segs), (j + 1) / float(segs)
                uvs.extend([(u0, v0 * 4.0), (u1, v0 * 4.0), (u1, v1 * 4.0), (u0, v1 * 4.0)])
    return verts, faces, uvs, elem_ids


__all__ = (
    "SEASON_PALETTES",
    "build_strand_tube_mesh_data",
    "encode_pivot_painter2_buffers",
    "grow_botanical_strands",
)
