# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""General character-agnostic reference-map lock extractor, ID-matte fragment audit, and 2D-edge spline helpers.

Pure Python + NumPy (zero ``bpy`` import at module load) so every helper is fast and host-tested:
1. ``rails_px_to_center_widths``: converts traced 2D ``left_px`` + ``right_px`` borders into smooth ``center_px``
   and ``widths_px`` profiles for ``mode="spline_3d"`` without blind 3D coordinate guesswork.
2. ``audit_id_matte_fragments``: inspects rendered multi-view Lock-ID mattes and flags any lock sliced into 2+
   disconnected visible fragments by a neighboring hair lock (catching unintended mid-lock crossings automatically).
3. ``extract_map_lock_guides``: segments any character's matched multicolor hair map into per-lock 2D rails,
   widths, sweep angles, and T-junction over/under neighbor hints.
"""

from collections import deque
import math


def rails_px_to_center_widths(left_px, right_px, samples_v, *, tip_bias=0.0, curvature_adapt=0.0, centripetal=False):
    """Convert 2D reference edge rails ``(left_px, right_px)`` into smooth ``(center_px, widths_px)``."""
    from . import hair_sculpt_spec_runner as runner

    sv = max(3, int(samples_v))
    tb = max(0.0, min(0.85, float(tip_bias)))
    ca = max(0.0, min(2.5, float(curvature_adapt)))
    lp = runner.catmull_rom_2d(left_px, sv, tip_bias=tb, curvature_adapt=ca, centripetal=centripetal)
    rp = runner.catmull_rom_2d(right_px, sv, tip_bias=tb, curvature_adapt=ca, centripetal=centripetal)
    c_px = [(0.5 * (l[0] + r[0]), 0.5 * (l[1] + r[1])) for l, r in zip(lp, rp)]
    w_px = [math.hypot(r[0] - l[0], r[1] - l[1]) for l, r in zip(lp, rp)]
    if w_px:
        w_px[-1] = 0.0
    return c_px, w_px, lp, rp


def apply_radial_depth_profile(spine_3d, depths_mm, ref_center, *, tip_bias=0.0, sample_us=None, smooth_pchip=False):
    """Offset a 3D spline smoothly along crown-spherical / hanging-cylindrical outward normals."""
    if not depths_mm or not spine_3d or ref_center is None:
        return list(spine_3d)
    from . import hair_sculpt_math as hmath, hair_sculpt_spec_spline3d as s3d

    n = len(spine_3d)
    ds = s3d.sample_scalar_profile(depths_mm, n, tip_bias=tip_bias, tip_zero=False, sample_us=sample_us, smooth_pchip=smooth_pchip)
    rc = tuple(map(float, ref_center))
    out = []
    for p, d_mm in zip(spine_3d, ds):
        d_m = float(d_mm) * 0.001
        if abs(d_m) < 1e-7:
            out.append(tuple(p))
            continue
        oz = rc[2] if p[2] > rc[2] else p[2]
        rv = (p[0] - rc[0], p[1] - rc[1], p[2] - oz)
        rl = math.sqrt(rv[0] * rv[0] + rv[1] * rv[1] + rv[2] * rv[2])
        if rl < 1e-6:
            out.append(tuple(p))
        else:
            out.append(hmath.v_add(p, hmath.v_scale((rv[0] / rl, rv[1] / rl, rv[2] / rl), d_m)))
    return out


def _connected_components_bool(mask, min_area=1):
    """4-connected component labeling on a 2D boolean numpy array; returns list of ``(area, ys, xs)``."""
    import numpy as np

    h, w = mask.shape
    ys_all, xs_all = np.nonzero(mask)
    if len(ys_all) < min_area:
        return []
    visited = np.zeros((h, w), dtype=np.bool_)
    comps = []
    for y0, x0 in zip(ys_all.tolist(), xs_all.tolist()):
        if visited[y0, x0]:
            continue
        q = deque([(y0, x0)])
        visited[y0, x0] = True
        cys, cxs = [], []
        while q:
            y, x = q.popleft()
            cys.append(y)
            cxs.append(x)
            if y > 0 and mask[y - 1, x] and not visited[y - 1, x]:
                visited[y - 1, x] = True; q.append((y - 1, x))
            if y + 1 < h and mask[y + 1, x] and not visited[y + 1, x]:
                visited[y + 1, x] = True; q.append((y + 1, x))
            if x > 0 and mask[y, x - 1] and not visited[y, x - 1]:
                visited[y, x - 1] = True; q.append((y, x - 1))
            if x + 1 < w and mask[y, x + 1] and not visited[y, x + 1]:
                visited[y, x + 1] = True; q.append((y, x + 1))
        if len(cys) >= min_area:
            comps.append((len(cys), np.asarray(cys, dtype=np.int32), np.asarray(cxs, dtype=np.int32)))
    comps.sort(key=lambda item: item[0], reverse=True)
    return comps


def _linear_to_srgb_255(rgb255):
    """Convert linear 0..255 RGB triplet to IEC sRGB 0..255 (matching Blender Cycles Standard view transform)."""
    out = []
    for v in rgb255[:3]:
        c = max(0.0, min(1.0, float(v) / 255.0))
        s = 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055
        out.append(int(round(max(0.0, min(1.0, s)) * 255.0)))
    return tuple(out)


def audit_id_matte_fragments(
    view_id_rgbas, id_legend, *, allows_crossing_ids=(), under_shell_ids=(), min_fragment_px=60, min_bridge_px=3, color_tol=3,
):
    """Detect locks sliced into 2+ disconnected visible fragments by another hair lock in ID-matte views.

    Auto-detects whether rendered ID pixels match linear ``rgb_255`` or Blender Standard sRGB ``srgb_255``.
    Separates unintended slices (``sliced_locks``) from intentional crossings (``allows_crossing_ids``) and
    base ``sculpted_sheet`` under-shells (``under_shell_ids`` or ``meta['mode'] == 'sculpted_sheet'``).
    """
    import numpy as np

    allowed = set(allows_crossing_ids or ())
    shells = set(under_shell_ids or ())
    # Build both linear and sRGB lookup tables (excluding scalp cap).
    lin_colors, srgb_colors = {}, {}
    for name, meta in (id_legend or {}).items():
        if str(meta.get('layer', '')) == 'L1_Scalp':
            continue
        if str(meta.get('mode', '')) == 'sculpted_sheet':
            shells.add(name)
        rgb = tuple(int(c) for c in (meta.get('rgb_255') or (0, 0, 0))[:3])
        srgb = tuple(int(c) for c in (meta.get('srgb_255') or _linear_to_srgb_255(rgb))[:3])
        lin_colors[name] = rgb
        srgb_colors[name] = srgb

    # Auto-detect linear vs sRGB pixel space from rendered view pixels.
    lin_hits, srgb_hits = 0, 0
    for rgba in (view_id_rgbas or {}).values():
        arr = np.asarray(rgba)
        rgb255 = np.clip(np.rint(arr[:, :, :3] * 255.0), 0, 255).astype(np.int16) if arr.dtype.kind == 'f' else arr[:, :, :3].astype(np.int16)
        sub = rgb255[::4, ::4, :]
        for col in lin_colors.values():
            lin_hits += int(((np.abs(sub[:, :, 0] - col[0]) <= color_tol) & (np.abs(sub[:, :, 1] - col[1]) <= color_tol) & (np.abs(sub[:, :, 2] - col[2]) <= color_tol)).sum())
        for col in srgb_colors.values():
            srgb_hits += int(((np.abs(sub[:, :, 0] - col[0]) <= color_tol) & (np.abs(sub[:, :, 1] - col[1]) <= color_tol) & (np.abs(sub[:, :, 2] - col[2]) <= color_tol)).sum())
        if lin_hits or srgb_hits:
            break
    color_space = 'srgb' if srgb_hits > lin_hits else 'linear'
    lock_colors = srgb_colors if color_space == 'srgb' else lin_colors
    rgb_to_name = {rgb: name for name, rgb in lock_colors.items()}

    unexpected_slices = []
    expected_crossings = []
    under_shell_occlusions = []
    per_view_counts = {}

    def _nearest_legend_name(rgb_tuple):
        if rgb_tuple in rgb_to_name:
            return rgb_to_name[rgb_tuple]
        best_n, best_d = None, color_tol * 3 + 1
        for k_rgb, k_name in rgb_to_name.items():
            d = abs(k_rgb[0] - rgb_tuple[0]) + abs(k_rgb[1] - rgb_tuple[1]) + abs(k_rgb[2] - rgb_tuple[2])
            if d < best_d:
                best_d, best_n = d, k_name
        return best_n

    for vk, rgba in (view_id_rgbas or {}).items():
        arr = np.asarray(rgba)
        if arr.dtype.kind == 'f':
            rgb255 = np.clip(np.rint(arr[:, :, :3] * 255.0), 0, 255).astype(np.int16)
        else:
            rgb255 = arr[:, :, :3].astype(np.int16)
        h, w = rgb255.shape[:2]
        bg_mask = (rgb255[:, :, 0] >= 250) & (rgb255[:, :, 1] >= 250) & (rgb255[:, :, 2] >= 250)
        view_hits = 0

        for lname, col in lock_colors.items():
            m = (
                (np.abs(rgb255[:, :, 0] - col[0]) <= color_tol)
                & (np.abs(rgb255[:, :, 1] - col[1]) <= color_tol)
                & (np.abs(rgb255[:, :, 2] - col[2]) <= color_tol)
            )
            if int(m.sum()) < min_fragment_px * 2:
                continue
            comps = _connected_components_bool(m, min_area=min_fragment_px)
            if len(comps) < 2:
                continue
            # Connect fragments along their spatial minimum spanning tree so >2 fragments test true adjacent crossings.
            n_c = len(comps)
            sampled = []
            for _, ys_c, xs_c in comps:
                step = max(1, len(ys_c) // 160)
                sampled.append(np.stack([ys_c[::step], xs_c[::step]], axis=1).astype(np.float32))
            pair_cache = {}

            def _closest_pts(i, j):
                key = (i, j) if i < j else (j, i)
                if key not in pair_cache:
                    p0, p1 = sampled[key[0]], sampled[key[1]]
                    diff = p0[:, None, :] - p1[None, :, :]
                    d2 = (diff[:, :, 0] ** 2) + (diff[:, :, 1] ** 2)
                    fi = int(np.argmin(d2))
                    i0, i1 = divmod(fi, len(p1))
                    ya, xa = float(p0[i0, 0]), float(p0[i0, 1])
                    yb, xb = float(p1[i1, 0]), float(p1[i1, 1])
                    pair_cache[key] = (math.hypot(yb - ya, xb - xa), ya, xa, yb, xb)
                return pair_cache[key]

            in_tree = {0}
            mst_edges = []
            while len(in_tree) < n_c:
                best_e = None
                for u in in_tree:
                    for v in range(n_c):
                        if v in in_tree:
                            continue
                        info = _closest_pts(u, v)
                        if best_e is None or info[0] < best_e[0]:
                            best_e = (info[0], u, v, info)
                if best_e is None:
                    break
                in_tree.add(best_e[2])
                mst_edges.append(best_e[3])

            slicers = {}
            crossing_pairs = []
            max_bridge_px = 0.0
            for dist_px, y_a, x_a, y_b, x_b in mst_edges:
                if dist_px < float(min_bridge_px):
                    continue
                steps = max(4, int(math.ceil(dist_px * 1.5)))
                pair_slicers = {}
                bg_hits = 0
                for k in range(1, steps):
                    t = k / float(steps)
                    yi = max(0, min(h - 1, int(round(y_a + (y_b - y_a) * t))))
                    xi = max(0, min(w - 1, int(round(x_a + (x_b - x_a) * t))))
                    if m[yi, xi]:
                        continue
                    if bg_mask[yi, xi]:
                        bg_hits += 1
                        continue
                    other = _nearest_legend_name((int(rgb255[yi, xi, 0]), int(rgb255[yi, xi, 1]), int(rgb255[yi, xi, 2])))
                    if other and other != lname:
                        pair_slicers[other] = pair_slicers.get(other, 0) + 1
                pair_total = sum(pair_slicers.values())
                if pair_total < min_bridge_px or pair_total < bg_hits:
                    continue
                max_bridge_px = max(max_bridge_px, dist_px)
                for k_o, cnt_o in pair_slicers.items():
                    slicers[k_o] = slicers.get(k_o, 0) + cnt_o
                crossing_pairs.append({
                    'over_lock': max(pair_slicers.items(), key=lambda kv: kv[1])[0],
                    'under_lock': lname,
                    'bridge_dist_px': round(dist_px, 1),
                })
            if not slicers:
                continue
            top_slicer = max(slicers.items(), key=lambda kv: kv[1])[0]
            rec = {
                'view': str(vk),
                'lock': lname,
                'layer': str((id_legend.get(lname) or {}).get('layer', '')),
                'fragments': len(comps),
                'fragment_areas_px': [int(c[0]) for c in comps[:6]],
                'bridge_dist_px': round(max_bridge_px, 1),
                'sliced_by': top_slicer,
                'all_slicers': sorted(slicers.keys()),
                'crossings': crossing_pairs,
            }
            if lname in shells:
                under_shell_occlusions.append(rec)
            elif lname in allowed:
                expected_crossings.append(rec)
            else:
                unexpected_slices.append(rec)
                view_hits += 1
        per_view_counts[str(vk)] = view_hits

    unexpected_slices.sort(key=lambda r: min(r['fragment_areas_px'][:2]), reverse=True)
    return {
        'color_space': color_space,
        'sliced_lock_count': len(unexpected_slices),
        'expected_crossing_count': len(expected_crossings),
        'under_shell_occlusion_count': len(under_shell_occlusions),
        'per_view_sliced': per_view_counts,
        'sliced_locks': unexpected_slices,
        'expected_crossings': expected_crossings,
    }


def extract_map_lock_guides(
    map_rgba, *, min_area_px=140, samples=12, color_quant=24, min_saturation=0.18, min_value=0.14,
):
    """Deterministically segment any matched multicolor hair map PNG into 2D lock splines & T-junction overlap hints.

    Returns ``{'width', 'height', 'regions': [...], 'overlap_edges': [...]}`` where each region includes
    ``left_px``, ``right_px``, ``center_px``, ``widths_px``, ``sweep_deg``, ``area_px``, and ``rgb_255``.
    """
    import numpy as np

    arr = np.asarray(map_rgba)
    rgb = (arr[:, :, :3] * 255.0 if arr.dtype.kind == 'f' else arr[:, :, :3]).astype(np.float32)
    h, w = rgb.shape[:2]
    mx = rgb.max(axis=2) / 255.0
    mn = rgb.min(axis=2) / 255.0
    sat = np.where(mx > 1e-4, (mx - mn) / np.maximum(mx, 1e-4), 0.0)
    # Exclude white background, neutral grey face/neck, and dark black ink borders.
    valid = (sat >= float(min_saturation)) & (mx >= float(min_value))
    if arr.shape[2] >= 4:
        alpha = arr[:, :, 3] if arr.dtype.kind == 'f' else arr[:, :, 3].astype(np.float32) / 255.0
        valid &= alpha > 0.5

    q = max(8, int(color_quant))
    qr = (rgb[:, :, 0] // q).astype(np.int32)
    qg = (rgb[:, :, 1] // q).astype(np.int32)
    qb = (rgb[:, :, 2] // q).astype(np.int32)
    bucket_id = np.where(valid, (qr << 12) | (qg << 6) | qb, -1)

    # Label 4-connected regions of identical quantized color buckets.
    reg_map = np.full((h, w), -1, dtype=np.int32)
    raw_regions = []
    ys_v, xs_v = np.nonzero(valid)
    for y0, x0 in zip(ys_v.tolist(), xs_v.tolist()):
        if reg_map[y0, x0] != -1:
            continue
        bid = int(bucket_id[y0, x0])
        rid = len(raw_regions)
        q_bfs = deque([(y0, x0)])
        reg_map[y0, x0] = rid
        cys, cxs = [], []
        while q_bfs:
            y, x = q_bfs.popleft()
            cys.append(y); cxs.append(x)
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < h and 0 <= nx < w and reg_map[ny, nx] == -1 and bucket_id[ny, nx] == bid:
                    reg_map[ny, nx] = rid
                    q_bfs.append((ny, nx))
        raw_regions.append((len(cys), np.asarray(cys, dtype=np.int32), np.asarray(cxs, dtype=np.int32), bid))

    # Keep significant lock regions and compute per-region medial rails + widths.
    kept_ids = {}
    regions = []
    for old_rid, (area, rys, rxs, _bid) in enumerate(raw_regions):
        if area < int(min_area_px):
            reg_map[rys, rxs] = -1
            continue
        new_rid = len(regions)
        kept_ids[old_rid] = new_rid
        reg_map[rys, rxs] = new_rid
        pts = np.stack([rxs.astype(np.float64), rys.astype(np.float64)], axis=1)
        mean_pt = pts.mean(axis=0)
        cov = np.cov((pts - mean_pt).T) if len(pts) >= 3 else np.eye(2)
        eigvals, eigvecs = np.linalg.eigh(cov)
        axis = eigvecs[:, int(np.argmax(eigvals))]
        # Orient axis downward (+Y in image space) from crown root toward tip.
        if axis[1] < 0.0:
            axis = -axis
        perp = np.array([-axis[1], axis[0]], dtype=np.float64)
        proj_u = (pts - mean_pt) @ axis
        proj_v = (pts - mean_pt) @ perp
        u_min, u_max = float(proj_u.min()), float(proj_u.max())
        length_px = max(1.0, u_max - u_min)
        n_s = max(4, int(samples))
        c_px, l_px, r_px, w_px = [], [], [], []
        band = max(2.0, length_px / float(n_s))
        for si in range(n_s):
            u_t = u_min + (si / float(n_s - 1)) * length_px
            in_b = np.abs(proj_u - u_t) <= band
            if not np.any(in_b):
                idx_near = int(np.argmin(np.abs(proj_u - u_t)))
                vmin = vmax = float(proj_v[idx_near])
            else:
                vs = proj_v[in_b]
                vmin, vmax = float(np.percentile(vs, 4)), float(np.percentile(vs, 96))
            vmid = 0.5 * (vmin + vmax)
            lp = mean_pt + axis * u_t + perp * vmin
            rp = mean_pt + axis * u_t + perp * vmax
            cp = mean_pt + axis * u_t + perp * vmid
            l_px.append([round(float(lp[0]), 1), round(float(lp[1]), 1)])
            r_px.append([round(float(rp[0]), 1), round(float(rp[1]), 1)])
            c_px.append([round(float(cp[0]), 1), round(float(cp[1]), 1)])
            w_px.append(round(max(0.0, vmax - vmin), 1))
        mean_rgb = [int(round(float(rgb[rys, rxs, c].mean()))) for c in range(3)]
        sweep_deg = round(math.degrees(math.atan2(float(axis[0]), max(float(axis[1]), 1e-6))), 1)
        regions.append({
            'id': f'map_lock_{new_rid:02d}',
            'area_px': int(area),
            'rgb_255': mean_rgb,
            'bbox_px': [int(rxs.min()), int(rys.min()), int(rxs.max()), int(rys.max())],
            'length_px': round(length_px, 1),
            'median_width_px': round(float(np.median(w_px)), 1),
            'max_width_px': round(float(max(w_px)), 1),
            'sweep_deg': sweep_deg,
            'center_px': c_px,
            'left_px': l_px,
            'right_px': r_px,
            'widths_px': w_px,
        })

    # Detect neighbor pairs across ink gaps (<= 4 px) and T-junction continuity hints.
    frontier = {}
    step_d = 4
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            ra = int(reg_map[y, x])
            if ra < 0:
                continue
            for dy, dx in ((0, step_d), (step_d, 0), (step_d, step_d), (step_d, -step_d)):
                ny, nx = y + dy, x + dx
                if 0 <= ny < h and 0 <= nx < w:
                    rb = int(reg_map[ny, nx])
                    if rb >= 0 and rb != ra:
                        key = (min(ra, rb), max(ra, rb))
                        frontier.setdefault(key, []).append((y, x))

    overlap_edges = []
    for (ra, rb), fpts in sorted(frontier.items(), key=lambda kv: len(kv[1]), reverse=True):
        if len(fpts) < 5:
            continue
        fys = [p[0] for p in fpts]
        f_ymin, f_ymax = min(fys), max(fys)
        ba, bb = regions[ra]['bbox_px'], regions[rb]['bbox_px']
        # A region whose vertical span extends cleanly past BOTH ends of the shared frontier continues unbroken (OVER).
        a_cont = (ba[1] + 6 < f_ymin) and (ba[3] - 6 > f_ymax)
        b_cont = (bb[1] + 6 < f_ymin) and (bb[3] - 6 > f_ymax)
        if a_cont and not b_cont:
            overlap_edges.append({'over': regions[ra]['id'], 'under': regions[rb]['id'], 'shared_samples': len(fpts), 'kind': 't_junction'})
        elif b_cont and not a_cont:
            overlap_edges.append({'over': regions[rb]['id'], 'under': regions[ra]['id'], 'shared_samples': len(fpts), 'kind': 't_junction'})
    return {'width': int(w), 'height': int(h), 'region_count': len(regions), 'regions': regions, 'overlap_edges': overlap_edges}


from .hair_sculpt_spec_map_audit import (  # noqa: E402,F401
    audit_map_structure_fidelity,
    pair_cross_view_map_locks,
    render_id_mattes_standard,
    run_review_id_audits,
)
