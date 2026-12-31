# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy UV-space 3D yarn weave, knit loop & micro-fuzz geometry compiler.

Generates physically calibrated warp/weft woven or knitted yarn polylines segmented strictly per
connected UV chart (never bridging separate UV islands across gutters), with exact alternating
interlacing crimp waves, true 4-harness crowfoot satin and interlocking Ω-loop knits, per-yarn slub
variation, hem-edge-aware woven stripes / plaid coloring, surface-frame-anchored backlit micro-fuzz
fibers, strict hard point caps, and viewport LOD decimation masks.

Lazy-imports ``numpy`` inside functions so module import stays ``NO_NUMPY_OK``.
"""

import math

from .spec import (
    DEFAULT_YARN_MAX_POINTS,
    DEFAULT_YARN_SEED,
    HARD_YARN_MAX_POINTS,
    MAX_YARN_SPACING_MM,
    MIN_YARN_SPACING_MM,
    YARN_WEAVE_PATTERNS,
    YARN_WEAVE_PRESETS,
)

# Valid 4-harness crowfoot / broken-twill satin shift: every warp & weft thread binds exactly once per 4-thread repeat.
_SATIN4_SHIFT = (0, 1, 3, 2)


def calibrate_uv_meters_per_unit(verts_3d, tri_verts, tri_uvs):
    """Estimate median physical meters per 1.0 UV unit from non-degenerate mesh triangles."""
    import numpy as np

    if len(tri_verts) == 0 or len(tri_uvs) == 0:
        return 1.0
    p0 = verts_3d[tri_verts[:, 0]]
    p1 = verts_3d[tri_verts[:, 1]]
    p2 = verts_3d[tri_verts[:, 2]]
    u0 = tri_uvs[:, 0]
    u1 = tri_uvs[:, 1]
    u2 = tri_uvs[:, 2]
    d3 = np.concatenate([
        np.linalg.norm(p1 - p0, axis=1),
        np.linalg.norm(p2 - p1, axis=1),
        np.linalg.norm(p0 - p2, axis=1),
    ])
    du = np.concatenate([
        np.linalg.norm(u1 - u0, axis=1),
        np.linalg.norm(u2 - u1, axis=1),
        np.linalg.norm(u0 - u2, axis=1),
    ])
    valid = (du > 1e-7) & (d3 > 1e-7)
    if not np.any(valid):
        return 1.0
    ratio = float(np.median(d3[valid] / du[valid]))
    return max(0.001, min(1000.0, ratio))


def _compute_uv_charts(tri_uvs):
    """Assign each UV triangle a connected-component chart ID via shared quantized UV vertices."""
    import numpy as np

    n_t = len(tri_uvs)
    if n_t == 0:
        return np.zeros(0, dtype=np.int32), 0

    # Quantize UV coordinates to 1e-5 so split seams with even tiny gutters stay distinct charts.
    q = np.round(tri_uvs * 100000.0).astype(np.int64)
    parent = list(range(n_t))

    def _find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a, b):
        ra, rb = _find(a), _find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    uv_owner = {}
    for ti in range(n_t):
        for ci in range(3):
            key = (int(q[ti, ci, 0]), int(q[ti, ci, 1]))
            prev = uv_owner.get(key)
            if prev is None:
                uv_owner[key] = ti
            else:
                _union(prev, ti)

    remap = {}
    chart_ids = np.empty(n_t, dtype=np.int32)
    next_id = 0
    for ti in range(n_t):
        r = _find(ti)
        cid = remap.get(r)
        if cid is None:
            cid = next_id
            remap[r] = cid
            next_id += 1
        chart_ids[ti] = cid
    return chart_ids, next_id


def _rasterize_uv_chart_mask(tri_uvs, tri_charts, u_min, u_max, v_min, v_max, grid_res=256):
    """Rasterize 2D UV triangles into an int32 chart-ID bitmap (``-1`` = empty, ``>=0`` = chart ID)."""
    import numpy as np

    du = max(1e-6, float(u_max - u_min))
    dv = max(1e-6, float(v_max - v_min))
    aspect = du / dv
    if aspect >= 1.0:
        nx = max(32, min(512, int(grid_res)))
        ny = max(32, min(512, int(round(nx / max(1.0, aspect)))))
    else:
        ny = max(32, min(512, int(grid_res)))
        nx = max(32, min(512, int(round(ny * max(0.05, aspect)))))

    chart_map = np.full((ny, nx), -1, dtype=np.int32)
    sx = (nx - 1) / du
    sy = (ny - 1) / dv

    tx = (tri_uvs[:, :, 0] - u_min) * sx
    ty = (tri_uvs[:, :, 1] - v_min) * sy

    x0s = np.clip(np.floor(np.min(tx, axis=1)).astype(np.int32), 0, nx - 1)
    x1s = np.clip(np.ceil(np.max(tx, axis=1)).astype(np.int32), 0, nx - 1)
    y0s = np.clip(np.floor(np.min(ty, axis=1)).astype(np.int32), 0, ny - 1)
    y1s = np.clip(np.ceil(np.max(ty, axis=1)).astype(np.int32), 0, ny - 1)

    for ti in range(len(tri_uvs)):
        # Skip triangles completely outside the ROI window.
        if (
            float(np.max(tri_uvs[ti, :, 0])) < u_min
            or float(np.min(tri_uvs[ti, :, 0])) > u_max
            or float(np.max(tri_uvs[ti, :, 1])) < v_min
            or float(np.min(tri_uvs[ti, :, 1])) > v_max
        ):
            continue
        x0, x1 = int(x0s[ti]), int(x1s[ti])
        y0, y1 = int(y0s[ti]), int(y1s[ti])
        if x1 < x0 or y1 < y0:
            continue
        ax, ay = float(tx[ti, 0]), float(ty[ti, 0])
        bx, by = float(tx[ti, 1]), float(ty[ti, 1])
        cx, cy = float(tx[ti, 2]), float(ty[ti, 2])
        denom = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(denom) < 1e-10:
            continue
        inv_d = 1.0 / denom
        gx = np.arange(x0, x1 + 1, dtype=np.float32)[None, :]
        gy = np.arange(y0, y1 + 1, dtype=np.float32)[:, None]
        w0 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) * inv_d
        w1 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) * inv_d
        w2 = 1.0 - w0 - w1
        # Exact tight tolerance prevents bleeding across narrow UV gutters between separate charts.
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        sub = chart_map[y0:y1 + 1, x0:x1 + 1]
        sub[inside] = int(tri_charts[ti])

    return chart_map, nx, ny


def _weave_phase_sign(pattern, i_idx, j_idx):
    """Return ``+1.0`` (warp over weft) or ``-1.0`` (weft over warp) for weave pattern at integer crossing."""
    import numpy as np

    if pattern == "PLAIN":
        return np.where(((i_idx + j_idx) & 1) == 0, 1.0, -1.0)
    if pattern == "TWILL_2_2":
        return np.where(((i_idx + j_idx) % 4) < 2, 1.0, -1.0)
    if pattern == "TWILL_3_1":
        return np.where(((i_idx + j_idx) % 4) < 3, 1.0, -1.0)
    if pattern == "SATIN_4":
        # 4-harness crowfoot / broken-twill satin: every warp and every weft binds once per 4-thread repeat.
        shift_lut = np.array(_SATIN4_SHIFT, dtype=np.int32)
        sh = shift_lut[np.mod(i_idx, 4)]
        return np.where(np.mod(j_idx - sh, 4) == 0, 1.0, -1.0)
    if pattern == "BASKET_2_2":
        return np.where((((i_idx // 2) + (j_idx // 2)) & 1) == 0, 1.0, -1.0)
    return np.where(((i_idx + j_idx) & 1) == 0, 1.0, -1.0)


def _sample_crimp_along_axis(pattern, fixed_idx, coord_f, *, is_warp):
    """Evaluate smooth cosine-interpolated interlacing wave in ``[-1, +1]`` along a single yarn."""
    import numpy as np

    k0 = np.floor(coord_f).astype(np.int32)
    frac = coord_f - k0
    blend = 0.5 - 0.5 * np.cos(math.pi * frac)
    if is_warp:
        s0 = _weave_phase_sign(pattern, fixed_idx, k0)
        s1 = _weave_phase_sign(pattern, fixed_idx, k0 + 1)
    else:
        s0 = -_weave_phase_sign(pattern, k0, fixed_idx)
        s1 = -_weave_phase_sign(pattern, k0 + 1, fixed_idx)
    return s0 * (1.0 - blend) + s1 * blend


def _hem_stripe_mask(v_mm_arr, *, hem_stripes=0, stripe_width_mm=8.0, stripe_offset_mm=18.0):
    """Return boolean mask of points falling inside horizontal hem stripe bands measured from hem edge."""
    import numpy as np

    count = int(hem_stripes or 0)
    if count <= 0:
        return np.zeros(len(v_mm_arr), dtype=bool)
    w_mm = max(0.5, float(stripe_width_mm))
    off_mm = max(0.0, float(stripe_offset_mm))
    gap_mm = w_mm * 0.85
    hit = np.zeros(len(v_mm_arr), dtype=bool)
    for idx in range(count):
        lo = off_mm + idx * (w_mm + gap_mm)
        hi = lo + w_mm
        hit |= (v_mm_arr >= lo) & (v_mm_arr <= hi)
    return hit


def _extract_chart_runs(chart_ids):
    """Yield ``(start, end)`` slices of contiguous length >= 2 belonging to the EXACT same UV chart ID (>= 0)."""
    import numpy as np

    n = len(chart_ids)
    if n < 2:
        return []
    runs = []
    start = -1
    cur = -1
    for idx in range(n):
        cid = int(chart_ids[idx])
        if cid < 0:
            if start >= 0 and (idx - start) >= 2:
                runs.append((start, idx))
            start = -1
            cur = -1
        elif cid != cur:
            if start >= 0 and (idx - start) >= 2:
                runs.append((start, idx))
            start = idx
            cur = cid
    if start >= 0 and (n - start) >= 2:
        runs.append((start, n))
    return runs


def _resolve_hem_from_max_v(full_v_min, full_v_max, hem_v_coords=None, hem_v_edge="AUTO"):
    """Determine whether hem stripes measure down from ``full_v_max`` instead of up from ``full_v_min``."""
    import numpy as np

    mode = str(hem_v_edge or "AUTO").strip().upper()
    if mode == "MAX_V":
        return True
    if mode == "MIN_V":
        return False
    if hem_v_coords is not None and len(hem_v_coords) > 0:
        hv = np.asarray(hem_v_coords, dtype=np.float64)
        med = float(np.median(hv))
        mid = 0.5 * (full_v_min + full_v_max)
        return med > mid
    return False


def build_yarn_weave_geometry(
    verts_3d,
    tri_verts,
    tri_uvs,
    *,
    weave_pattern="TWILL_2_2",
    warp_spacing_mm=None,
    weft_spacing_mm=None,
    yarn_radius_mm=None,
    crimp_mm=None,
    ply_twist=0.25,
    slub_variation=0.12,
    coverage="FULL",
    roi_uv_center=None,
    roi_size_mm=80.0,
    warp_color=(0.07, 0.10, 0.22, 1.0),
    weft_color=(0.09, 0.12, 0.26, 1.0),
    hem_stripes=0,
    stripe_width_mm=8.0,
    stripe_offset_mm=18.0,
    stripe_color=(0.94, 0.94, 0.96, 1.0),
    hem_v_coords=None,
    hem_v_edge="AUTO",
    plaid_pitch_mm=0.0,
    fuzz_density=0.0,
    fuzz_length_mm=1.2,
    render_mode="CURVES",
    tube_sides=6,
    viewport_preview_stride=2,
    max_points=DEFAULT_YARN_MAX_POINTS,
    seed=DEFAULT_YARN_SEED,
):
    """Compile UV-chart-isolated 3D woven/knitted yarn polylines & attributes ready for Blender GN binding.

    Enforces a strict hard ceiling ``total_points <= max_points`` (and accounts for ``tube_sides`` in
    ``TUBE_MESH`` mode), refuses out-of-bounds explicit ROI patches with actionable UV bounds instead
    of silently expanding to FULL, segments all polylines strictly by connected UV chart ID, and anchors
    micro-fuzz in a 3D surface tangent+normal frame so tips never jump across UV island gutters.
    """
    import numpy as np

    pattern = str(weave_pattern or "TWILL_2_2").strip().upper()
    if pattern not in YARN_WEAVE_PATTERNS:
        raise ValueError(f"Unknown weave_pattern {weave_pattern!r}; expected one of {', '.join(YARN_WEAVE_PATTERNS)}")
    preset = YARN_WEAVE_PRESETS[pattern]

    cov_u = str(coverage or "FULL").strip().upper()
    if cov_u not in ("FULL", "ROI_PATCH"):
        raise ValueError(f"Unknown coverage {coverage!r}; expected FULL or ROI_PATCH")

    rmode = str(render_mode or "CURVES").strip().upper()
    tsides = max(3, min(12, int(tube_sides or 6)))

    req_dx_mm = max(MIN_YARN_SPACING_MM, min(MAX_YARN_SPACING_MM, float(preset["warp_spacing_mm"] if warp_spacing_mm is None else warp_spacing_mm)))
    req_dy_mm = max(MIN_YARN_SPACING_MM, min(MAX_YARN_SPACING_MM, float(preset["weft_spacing_mm"] if weft_spacing_mm is None else weft_spacing_mm)))
    req_rad_mm = max(0.05, min(6.0, float(preset["yarn_radius_mm"] if yarn_radius_mm is None else yarn_radius_mm)))
    req_crimp_mm = max(0.0, min(5.0, float(preset["crimp_mm"] if crimp_mm is None else crimp_mm)))
    raw_budget = max(500, min(HARD_YARN_MAX_POINTS, int(max_points or DEFAULT_YARN_MAX_POINTS)))
    # In TUBE_MESH mode keep evaluated mesh vertices bounded inside HARD_YARN_MAX_POINTS as well.
    pt_budget = min(raw_budget, max(500, HARD_YARN_MAX_POINTS // tsides)) if rmode == "TUBE_MESH" else raw_budget
    vp_stride = max(1, min(8, int(viewport_preview_stride or 1)))
    ply = max(0.0, min(1.0, float(ply_twist)))
    slub = max(0.0, min(0.5, float(slub_variation)))
    fuzz_d = max(0.0, min(1.0, float(fuzz_density)))
    fuzz_len_m = max(0.2, min(8.0, float(fuzz_length_mm))) * 0.001

    verts_arr = np.asarray(verts_3d, dtype=np.float64)
    tris_arr = np.asarray(tri_verts, dtype=np.int32).reshape(-1, 3)
    uvs_arr = np.asarray(tri_uvs, dtype=np.float64).reshape(-1, 3, 2)
    if len(tris_arr) == 0 or len(uvs_arr) == 0:
        raise ValueError("3D yarn weave requires a mesh with at least one UV-mapped triangle")

    m_per_uv = calibrate_uv_meters_per_unit(verts_arr, tris_arr, uvs_arr)
    uv_per_mm = 0.001 / m_per_uv

    all_u = uvs_arr[:, :, 0]
    all_v = uvs_arr[:, :, 1]
    full_u_min, full_u_max = float(all_u.min()), float(all_u.max())
    full_v_min, full_v_max = float(all_v.min()), float(all_v.max())
    if (full_u_max - full_u_min) < 1e-6 or (full_v_max - full_v_min) < 1e-6:
        raise ValueError("Mesh UV map is degenerate (zero U or V span); unwrap or create metric UVs first")

    tri_charts, n_charts = _compute_uv_charts(uvs_arr)
    hem_from_max_v = _resolve_hem_from_max_v(full_v_min, full_v_max, hem_v_coords=hem_v_coords, hem_v_edge=hem_v_edge)

    tri_c = np.mean(uvs_arr, axis=1)
    if cov_u == "ROI_PATCH":
        roi_uv_span = max(0.01, float(roi_size_mm)) * uv_per_mm
        if roi_uv_center is not None and len(roi_uv_center) == 2:
            cu, cv = float(roi_uv_center[0]), float(roi_uv_center[1])
            u_min = cu - 0.5 * roi_uv_span
            u_max = cu + 0.5 * roi_uv_span
            v_min = cv - 0.5 * roi_uv_span
            v_max = cv + 0.5 * roi_uv_span
            # Strict ROI validation: never silently expand an out-of-bounds ROI to FULL.
            if u_max < full_u_min or u_min > full_u_max or v_max < full_v_min or v_min > full_v_max:
                near_idx = int(np.argmin(np.hypot(tri_c[:, 0] - cu, tri_c[:, 1] - cv)))
                sug_u, sug_v = round(float(tri_c[near_idx, 0]), 4), round(float(tri_c[near_idx, 1]), 4)
                raise ValueError(
                    f"ROI_PATCH center ({cu:.4f}, {cv:.4f}) (size {roi_size_mm:g} mm) lies outside mesh UV bounds "
                    f"U=[{full_u_min:.4f}..{full_u_max:.4f}], V=[{full_v_min:.4f}..{full_v_max:.4f}]. "
                    f"Use a valid center such as [{sug_u}, {sug_v}] or set coverage='FULL'."
                )
            u_min = max(full_u_min, u_min)
            u_max = min(full_u_max, u_max)
            v_min = max(full_v_min, v_min)
            v_max = min(full_v_max, v_max)
            chart_map, nx, ny = _rasterize_uv_chart_mask(uvs_arr, tri_charts, u_min, u_max, v_min, v_max, grid_res=256)
            if not np.any(chart_map >= 0):
                near_idx = int(np.argmin(np.hypot(tri_c[:, 0] - cu, tri_c[:, 1] - cv)))
                sug_u, sug_v = round(float(tri_c[near_idx, 0]), 4), round(float(tri_c[near_idx, 1]), 4)
                raise ValueError(
                    f"ROI_PATCH at ({cu:.4f}, {cv:.4f}) contains no UV triangles (landed inside empty UV gutter). "
                    f"Use nearest covered UV center [{sug_u}, {sug_v}] or increase roi_size_mm."
                )
        else:
            if int(hem_stripes or 0) > 0:
                hem_band_uv = max(0.5 * roi_uv_span, (float(stripe_offset_mm) + 12.0) * uv_per_mm)
                if hem_from_max_v:
                    cv_pref = max(full_v_min + 0.5 * roi_uv_span, full_v_max - hem_band_uv)
                else:
                    cv_pref = min(full_v_max - 0.5 * roi_uv_span, full_v_min + hem_band_uv)
            else:
                cv_pref = 0.5 * (full_v_min + full_v_max)
            cv_pref = max(full_v_min, min(full_v_max, cv_pref))
            u_span = full_u_max - full_u_min
            cands = [(full_u_min + frac * u_span, cv_pref) for frac in (0.50, 0.25, 0.75, 0.15, 0.85)]
            near_idx = int(np.argmin(np.hypot(tri_c[:, 0] - (full_u_min + 0.5 * u_span), tri_c[:, 1] - cv_pref)))
            cands.append((float(tri_c[near_idx, 0]), float(tri_c[near_idx, 1])))
            best = None
            best_cov = -1.0
            for cu, cv in cands:
                um0 = max(full_u_min, cu - 0.5 * roi_uv_span)
                um1 = min(full_u_max, cu + 0.5 * roi_uv_span)
                vm0 = max(full_v_min, cv - 0.5 * roi_uv_span)
                vm1 = min(full_v_max, cv + 0.5 * roi_uv_span)
                if (um1 - um0) < 1e-6 or (vm1 - vm0) < 1e-6:
                    continue
                m_try, nx_t, ny_t = _rasterize_uv_chart_mask(uvs_arr, tri_charts, um0, um1, vm0, vm1, grid_res=256)
                c_try = float(np.mean(m_try >= 0))
                if c_try > best_cov:
                    best_cov = c_try
                    best = (um0, um1, vm0, vm1, m_try, nx_t, ny_t)
                if c_try >= 0.45:
                    break
            if best is not None and best_cov > 1e-4:
                u_min, u_max, v_min, v_max, chart_map, nx, ny = best
            else:
                near_u, near_v = float(tri_c[0, 0]), float(tri_c[0, 1])
                u_min = max(full_u_min, near_u - 0.5 * roi_uv_span)
                u_max = min(full_u_max, near_u + 0.5 * roi_uv_span)
                v_min = max(full_v_min, near_v - 0.5 * roi_uv_span)
                v_max = min(full_v_max, near_v + 0.5 * roi_uv_span)
                chart_map, nx, ny = _rasterize_uv_chart_mask(uvs_arr, tri_charts, u_min, u_max, v_min, v_max, grid_res=256)
    else:
        u_min, u_max, v_min, v_max = full_u_min, full_u_max, full_v_min, full_v_max
        chart_map, nx, ny = _rasterize_uv_chart_mask(uvs_arr, tri_charts, u_min, u_max, v_min, v_max, grid_res=256)

    cov_frac = max(0.08, float(np.mean(chart_map >= 0)))

    span_u_mm = (u_max - u_min) / uv_per_mm
    span_v_mm = (v_max - v_min) / uv_per_mm
    is_knit = pattern in ("JERSEY_KNIT", "RIB_KNIT")
    # Knit uses 8 sub-samples per loop period so sin(2*phase) hits +-1.0 and forms true interlocking Ω loops.
    sub_per_cross = 8 if is_knit else 2

    def _estimate_pts(dx_mm, dy_mm):
        nw = max(2, int(math.floor(span_u_mm / dx_mm)) + 1)
        nf = max(2, int(math.floor(span_v_mm / dy_mm)) + 1)
        if is_knit:
            return int(math.ceil(nf * ((nw - 1) * sub_per_cross + 1) * cov_frac))
        n_sv = max(3, (nf - 1) * sub_per_cross + 1)
        n_su = max(3, (nw - 1) * sub_per_cross + 1)
        return int(math.ceil((nw * n_sv + nf * n_su) * cov_frac))

    eff_dx_mm, eff_dy_mm = req_dx_mm, req_dy_mm
    yarn_budget = max(200, int(pt_budget * (0.85 if fuzz_d > 0.0 else 1.0)))
    pitch_clamped = False

    # Iteratively scale spacing upward (without artificial ceiling below what budget requires) so actual points
    # stay strictly within yarn_budget even on very large (e.g. 10m x 10m) meshes or small max_points caps.
    for _ in range(12):
        est_pts = _estimate_pts(eff_dx_mm, eff_dy_mm)
        if est_pts <= yarn_budget:
            break
        scale_up = max(1.08, math.sqrt(float(est_pts) / float(max(200, yarn_budget))) * 1.06)
        eff_dx_mm *= scale_up
        eff_dy_mm *= scale_up
        pitch_clamped = True

    pitch_ratio = eff_dx_mm / max(1e-6, req_dx_mm)
    eff_rad_m = (req_rad_mm * min(3.5, pitch_ratio if pitch_clamped else 1.0)) * 0.001
    eff_crimp_m = (req_crimp_mm * min(3.0, pitch_ratio if pitch_clamped else 1.0)) * 0.001

    dx_uv = eff_dx_mm * uv_per_mm
    dy_uv = eff_dy_mm * uv_per_mm
    n_warp = max(2, int(math.floor((u_max - u_min) / max(1e-9, dx_uv))) + 1)
    n_weft = max(2, int(math.floor((v_max - v_min) / max(1e-9, dy_uv))) + 1)

    warp_col = np.asarray(warp_color, dtype=np.float32)[:4]
    weft_col = np.asarray(weft_color, dtype=np.float32)[:4]
    stripe_col = np.asarray(stripe_color, dtype=np.float32)[:4]
    rng = np.random.default_rng(int(seed))

    sx = (nx - 1) / max(1e-6, u_max - u_min)
    sy = (ny - 1) / max(1e-6, v_max - v_min)

    def _chart_lookup(u_arr, v_arr):
        in_box = (u_arr >= u_min) & (u_arr <= u_max) & (v_arr >= v_min) & (v_arr <= v_max)
        ix = np.clip(np.round((u_arr - u_min) * sx).astype(np.int32), 0, nx - 1)
        iy = np.clip(np.round((v_arr - v_min) * sy).astype(np.int32), 0, ny - 1)
        cids = chart_map[iy, ix].copy()
        cids[~in_box] = -1
        return cids

    def _hem_dist_mm(v_val):
        if hem_from_max_v:
            return (full_v_max - v_val) / uv_per_mm
        return (v_val - full_v_min) / uv_per_mm

    uv_chunks, crimp_chunks, rad_chunks, col_chunks = [], [], [], []
    lod_chunks, kind_chunks, fuzz_off_chunks, edge_chunks = [], [], [], []
    pt_offset = 0
    warp_strands = 0
    weft_strands = 0
    knit_courses = 0
    fuzz_strands = 0
    hard_cap_hit = False

    def _append_strand(u_s, v_s, cr_s, r_s, c_s, keep_vp, kind_val):
        nonlocal pt_offset, hard_cap_hit
        rem = yarn_budget - pt_offset
        if rem < 2:
            hard_cap_hit = True
            return False
        n_p = len(u_s)
        if n_p < 2:
            return False
        if n_p > rem:
            u_s, v_s, cr_s, r_s, c_s = u_s[:rem], v_s[:rem], cr_s[:rem], r_s[:rem], c_s[:rem]
            n_p = rem
            hard_cap_hit = True
        uv_chunks.append(np.column_stack([u_s, v_s]).astype(np.float32))
        crimp_chunks.append(cr_s.astype(np.float32))
        rad_chunks.append(r_s.astype(np.float32))
        col_chunks.append(c_s.astype(np.float32))
        lod_chunks.append(np.full(n_p, bool(keep_vp), dtype=bool))
        kind_chunks.append(np.full(n_p, int(kind_val), dtype=np.int32))
        fuzz_off_chunks.append(np.zeros((n_p, 3), dtype=np.float32))
        idx = np.arange(pt_offset, pt_offset + n_p - 1, dtype=np.int32)
        edge_chunks.append(np.column_stack([idx, idx + 1]))
        pt_offset += n_p
        return True

    plaid_mm = max(0.0, float(plaid_pitch_mm or 0.0))

    if is_knit:
        n_samples = max(8, (n_warp - 1) * sub_per_cross + 1)
        t_course = np.linspace(0.0, float(n_warp - 1), n_samples, dtype=np.float64)
        phase = 2.0 * math.pi * t_course
        is_rib = (pattern == "RIB_KNIT")
        for j in range(n_weft):
            if pt_offset >= yarn_budget - 1:
                hard_cap_hit = True
                break
            v_base = v_min + j * dy_uv
            v_mm_row = _hem_dist_mm(v_base)
            in_stripe = bool(_hem_stripe_mask(
                np.array([v_mm_row], dtype=np.float64),
                hem_stripes=hem_stripes, stripe_width_mm=stripe_width_mm, stripe_offset_mm=stripe_offset_mm,
            )[0])
            # True interlocking Ω-loop geometry: non-zero lateral loop neck (0.24*sin(2*phase)) + interlocking vertical crown.
            u_line = u_min + (t_course + 0.24 * np.sin(2.0 * phase)) * dx_uv
            v_line = v_base + (0.58 * np.sin(phase) - 0.14 * np.cos(2.0 * phase)) * dy_uv
            cids = _chart_lookup(u_line, v_line)
            runs = _extract_chart_runs(cids)
            if not runs:
                continue
            cr_line = eff_crimp_m * (
                np.cos(phase)
                + (0.55 * np.where((np.floor(t_course).astype(np.int32) & 1) == 0, 1.0, -1.0) if is_rib else 0.0)
            )
            slub_j = 1.0 + slub * (float(rng.random()) - 0.5) * 2.0
            r_line = np.full(n_samples, eff_rad_m * slub_j, dtype=np.float64) * (1.0 + 0.15 * slub * np.sin(3.0 * phase + j))
            shade = 1.0 + slub * 0.45 * (float(rng.random()) - 0.5)
            base_c = stripe_col if in_stripe else np.clip(weft_col * np.array([shade, shade, shade, 1.0], dtype=np.float32), 0.0, 1.0)
            keep_vp = (j % vp_stride) == 0
            for s, e in runs:
                c_seg = np.broadcast_to(base_c, (e - s, 4)).copy()
                if _append_strand(u_line[s:e], v_line[s:e], cr_line[s:e], r_line[s:e], c_seg, keep_vp, 0):
                    knit_courses += 1
    else:
        # 1. Warp threads (vertical along V, indexed by i along U).
        n_samp_v = max(3, (n_weft - 1) * sub_per_cross + 1)
        j_coord = np.linspace(0.0, float(n_weft - 1), n_samp_v, dtype=np.float64)
        v_line = v_min + j_coord * dy_uv
        v_mm_line = _hem_dist_mm(v_line)
        hem_mask_v = _hem_stripe_mask(
            v_mm_line, hem_stripes=hem_stripes, stripe_width_mm=stripe_width_mm, stripe_offset_mm=stripe_offset_mm,
        )
        warp_budget = yarn_budget // 2
        for i in range(n_warp):
            if pt_offset >= warp_budget - 1:
                hard_cap_hit = True
                break
            u_base = u_min + i * dx_uv
            u_mm = (u_base - full_u_min) / uv_per_mm
            in_plaid_u = (plaid_mm > 1.0) and ((u_mm % plaid_mm) < (0.18 * plaid_mm))
            wobble = (ply * 0.14 * eff_rad_m / m_per_uv) * np.sin(math.pi * j_coord + i * 0.7)
            u_line = u_base + wobble
            cids = _chart_lookup(u_line, v_line)
            runs = _extract_chart_runs(cids)
            if not runs:
                continue
            cr_line = eff_crimp_m * _sample_crimp_along_axis(pattern, i, j_coord, is_warp=True)
            slub_i = 1.0 + slub * (float(rng.random()) - 0.5) * 2.0
            r_line = np.full(n_samp_v, eff_rad_m * slub_i, dtype=np.float64) * (1.0 + 0.12 * slub * np.cos(1.7 * j_coord + i))
            shade = 1.0 + slub * 0.45 * (float(rng.random()) - 0.5)
            base_c = stripe_col if in_plaid_u else np.clip(warp_col * np.array([shade, shade, shade, 1.0], dtype=np.float32), 0.0, 1.0)
            keep_vp = (i % vp_stride) == 0
            for s, e in runs:
                c_seg = np.broadcast_to(base_c, (e - s, 4)).copy()
                if int(hem_stripes or 0) > 0:
                    hm = hem_mask_v[s:e]
                    if np.any(hm):
                        c_seg[hm] = 0.65 * stripe_col + 0.35 * c_seg[hm]
                if _append_strand(u_line[s:e], v_line[s:e], cr_line[s:e], r_line[s:e], c_seg, keep_vp, 0):
                    warp_strands += 1

        # 2. Weft threads (horizontal along U, indexed by j along V).
        n_samp_u = max(3, (n_warp - 1) * sub_per_cross + 1)
        i_coord = np.linspace(0.0, float(n_warp - 1), n_samp_u, dtype=np.float64)
        u_line = u_min + i_coord * dx_uv
        for j in range(n_weft):
            if pt_offset >= yarn_budget - 1:
                hard_cap_hit = True
                break
            v_base = v_min + j * dy_uv
            v_mm_row = _hem_dist_mm(v_base)
            in_hem = bool(_hem_stripe_mask(
                np.array([v_mm_row], dtype=np.float64),
                hem_stripes=hem_stripes, stripe_width_mm=stripe_width_mm, stripe_offset_mm=stripe_offset_mm,
            )[0])
            in_plaid_v = (plaid_mm > 1.0) and ((v_mm_row % plaid_mm) < (0.18 * plaid_mm))
            wobble = (ply * 0.14 * eff_rad_m / m_per_uv) * np.cos(math.pi * i_coord + j * 0.9)
            v_line_j = v_base + wobble
            cids = _chart_lookup(u_line, v_line_j)
            runs = _extract_chart_runs(cids)
            if not runs:
                continue
            cr_line = eff_crimp_m * _sample_crimp_along_axis(pattern, j, i_coord, is_warp=False)
            slub_j = 1.0 + slub * (float(rng.random()) - 0.5) * 2.0
            r_line = np.full(n_samp_u, eff_rad_m * slub_j, dtype=np.float64) * (1.0 + 0.12 * slub * np.sin(1.9 * i_coord + j))
            shade = 1.0 + slub * 0.45 * (float(rng.random()) - 0.5)
            base_c = stripe_col if (in_hem or in_plaid_v) else np.clip(weft_col * np.array([shade, shade, shade, 1.0], dtype=np.float32), 0.0, 1.0)
            keep_vp = (j % vp_stride) == 0
            for s, e in runs:
                c_seg = np.broadcast_to(base_c, (e - s, 4)).copy()
                if _append_strand(u_line[s:e], v_line_j[s:e], cr_line[s:e], r_line[s:e], c_seg, keep_vp, 1):
                    weft_strands += 1

    # 3. Optional backlit micro-fuzz fibers anchored in 3D surface tangent+normal frame (zero UV gutter crossing!).
    if fuzz_d > 0.0 and uv_chunks and pt_offset <= pt_budget - 3:
        all_uv_so_far = np.vstack(uv_chunks)
        all_cr_so_far = np.concatenate(crimp_chunks)
        all_col_so_far = np.vstack(col_chunks)
        crest_ids = np.nonzero(all_cr_so_far > 0.25 * eff_crimp_m)[0]
        if len(crest_ids) > 0:
            rem_pts = max(0, pt_budget - pt_offset)
            n_fuzz = min(rem_pts // 3, max(16, int(len(crest_ids) * 0.08 * fuzz_d)))
            if n_fuzz > 0:
                pick = rng.choice(crest_ids, size=n_fuzz, replace=(n_fuzz > len(crest_ids)))
                ang = rng.uniform(0.0, math.tau, size=n_fuzz)
                tang_m = fuzz_len_m * rng.uniform(0.45, 1.05, size=n_fuzz)
                lift_m = fuzz_len_m * rng.uniform(0.45, 1.0, size=n_fuzz)
                tx_m = np.cos(ang) * tang_m
                ty_m = np.sin(ang) * tang_m
                base_uv = all_uv_so_far[pick].astype(np.float32)
                base_cr = all_cr_so_far[pick].astype(np.float64)
                base_cl = np.clip(all_col_so_far[pick] * np.array([1.18, 1.18, 1.18, 1.0], dtype=np.float32), 0.0, 1.0)
                # All 3 fuzz points sample the EXACT valid root UV; 3D tangent/normal offset happens in GN!
                f_uv = np.repeat(base_uv, 3, axis=0)
                f_cr = np.repeat(base_cr + 0.25 * eff_rad_m, 3).astype(np.float32)
                f_off = np.zeros((n_fuzz * 3, 3), dtype=np.float32)
                f_off[1::3, 0] = (0.45 * tx_m).astype(np.float32)
                f_off[1::3, 1] = (0.45 * ty_m).astype(np.float32)
                f_off[1::3, 2] = (0.60 * lift_m).astype(np.float32)
                f_off[2::3, 0] = tx_m.astype(np.float32)
                f_off[2::3, 1] = ty_m.astype(np.float32)
                f_off[2::3, 2] = lift_m.astype(np.float32)
                f_r = np.empty(n_fuzz * 3, dtype=np.float32)
                f_r[0::3] = eff_rad_m * 0.24
                f_r[1::3] = eff_rad_m * 0.14
                f_r[2::3] = eff_rad_m * 0.04
                f_c = np.repeat(base_cl, 3, axis=0)
                # Show micro-fuzz in full-quality viewport mode (stride==1); hide in fast preview (stride>1).
                f_lod = np.full(n_fuzz * 3, bool(vp_stride == 1), dtype=bool)
                f_kind = np.full(n_fuzz * 3, 2, dtype=np.int32)
                e0 = np.arange(pt_offset, pt_offset + n_fuzz * 3, 3, dtype=np.int32)
                f_edges = np.vstack([
                    np.column_stack([e0, e0 + 1]),
                    np.column_stack([e0 + 1, e0 + 2]),
                ])
                uv_chunks.append(f_uv)
                crimp_chunks.append(f_cr)
                rad_chunks.append(f_r)
                col_chunks.append(f_c)
                lod_chunks.append(f_lod)
                kind_chunks.append(f_kind)
                fuzz_off_chunks.append(f_off)
                edge_chunks.append(f_edges)
                pt_offset += n_fuzz * 3
                fuzz_strands = int(n_fuzz)

    if not uv_chunks:
        raise ValueError("No UV-covered yarn strands could be generated inside the selected coverage region")

    uv_points = np.vstack(uv_chunks)
    edges = np.vstack(edge_chunks)
    crimp_arr = np.concatenate(crimp_chunks)
    rad_arr = np.concatenate(rad_chunks)
    col_arr = np.vstack(col_chunks)
    lod_arr = np.concatenate(lod_chunks)
    kind_arr = np.concatenate(kind_chunks)
    fuzz_off_arr = np.vstack(fuzz_off_chunks)

    return {
        "uv_points": uv_points,
        "edges": edges,
        "crimp_m": crimp_arr,
        "radius_m": rad_arr,
        "color_rgba": col_arr,
        "lod_keep": lod_arr,
        "yarn_kind": kind_arr,
        "fuzz_off_m": fuzz_off_arr,
        "stats": {
            "weave_pattern": pattern,
            "coverage": cov_u,
            "uv_charts": int(n_charts),
            "hem_v_edge": "MAX_V" if hem_from_max_v else "MIN_V",
            "uv_meters_per_unit": round(m_per_uv, 4),
            "requested_warp_spacing_mm": round(req_dx_mm, 3),
            "requested_weft_spacing_mm": round(req_dy_mm, 3),
            "effective_warp_spacing_mm": round(eff_dx_mm, 3),
            "effective_weft_spacing_mm": round(eff_dy_mm, 3),
            "effective_yarn_radius_mm": round(eff_rad_m * 1000.0, 3),
            "effective_crimp_mm": round(eff_crimp_m * 1000.0, 3),
            "pitch_clamped": bool(pitch_clamped or hard_cap_hit),
            "point_budget": int(pt_budget),
            "warp_strands": int(warp_strands),
            "weft_strands": int(weft_strands),
            "knit_courses": int(knit_courses),
            "fuzz_strands": int(fuzz_strands),
            "total_strands": int(warp_strands + weft_strands + knit_courses + fuzz_strands),
            "total_points": int(len(uv_points)),
            "total_edges": int(len(edges)),
            "viewport_kept_points": int(np.sum(lod_arr)),
            "viewport_preview_stride": int(vp_stride),
            "hem_stripes": int(hem_stripes or 0),
        },
    }
