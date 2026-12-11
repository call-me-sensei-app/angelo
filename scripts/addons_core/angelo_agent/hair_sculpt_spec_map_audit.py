# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whole-head reference-map structural fidelity & oversized-slab auditor (pure Python + NumPy).

Catches structural defects that outer silhouette IoU and fragment-slice checks miss:
1. Oversized slab merges: any single built lock or exposed under-shell swallowing >=2 distinct major
   reference lock regions without internal lock separation.
2. Left-vs-right articulation asymmetry: compares internal lock-to-lock seam recall separately across
   the left and right halves of every cardinal view (000/090/180/270) so fixing only one side is
   flagged immediately.
3. Sweep-angle parity: reports reference lock counts, built major lock counts per half, and dominant
   swallowed reference sweep angles across every view.
"""

import numpy as np


def _resize_nn(arr, new_h, new_w):
    h, w = arr.shape[:2]
    if h == new_h and w == new_w:
        return arr
    ys = np.clip(np.round(np.linspace(0, h - 1, new_h)).astype(np.int32), 0, h - 1)
    xs = np.clip(np.round(np.linspace(0, w - 1, new_w)).astype(np.int32), 0, w - 1)
    return arr[ys][:, xs]


def _dilate_bool_box(mask, radius):
    """Fast separable 1D box dilation on a 2D boolean mask (O(H*W), pure NumPy)."""
    r = max(0, int(radius))
    if r == 0 or not np.any(mask):
        return mask.copy()
    h, w = mask.shape
    # Horizontal prefix-sum pass
    pad_x = np.pad(mask.astype(np.int32), ((0, 0), (r + 1, r)), mode='constant')
    csx = np.cumsum(pad_x, axis=1)
    hor = (csx[:, 2 * r + 1:2 * r + 1 + w] - csx[:, :w]) > 0
    # Vertical prefix-sum pass
    pad_y = np.pad(hor.astype(np.int32), ((r + 1, r), (0, 0)), mode='constant')
    csy = np.cumsum(pad_y, axis=0)
    return (csy[2 * r + 1:2 * r + 1 + h, :] - csy[:h, :]) > 0


def _erode_bool_box(mask, radius):
    r = max(0, int(radius))
    if r == 0:
        return mask.copy()
    return ~_dilate_bool_box(~mask, r)


def _label_id_matte(rgba, id_legend, color_tol=4):
    """Map every hair pixel in ``rgba`` to its built lock index (``-1`` for background/unmatched)."""
    from .hair_sculpt_spec_map import _linear_to_srgb_255

    arr = np.asarray(rgba)
    rgb255 = np.clip(np.rint(arr[:, :, :3] * 255.0), 0, 255).astype(np.int16) if arr.dtype.kind == 'f' else arr[:, :, :3].astype(np.int16)
    names, lin_cols, srgb_cols = [], [], []
    for name, meta in (id_legend or {}).items():
        if str(meta.get('layer', '')) == 'L1_Scalp':
            continue
        rgb = tuple(int(c) for c in (meta.get('rgb_255') or (0, 0, 0))[:3])
        srgb = tuple(int(c) for c in (meta.get('srgb_255') or _linear_to_srgb_255(rgb))[:3])
        names.append(name)
        lin_cols.append(rgb)
        srgb_cols.append(srgb)

    sub = rgb255[::4, ::4, :]
    lin_hits = sum(int(((np.abs(sub[:, :, 0] - c[0]) <= color_tol) & (np.abs(sub[:, :, 1] - c[1]) <= color_tol) & (np.abs(sub[:, :, 2] - c[2]) <= color_tol)).sum()) for c in lin_cols)
    srgb_hits = sum(int(((np.abs(sub[:, :, 0] - c[0]) <= color_tol) & (np.abs(sub[:, :, 1] - c[1]) <= color_tol) & (np.abs(sub[:, :, 2] - c[2]) <= color_tol)).sum()) for c in srgb_cols)
    cols = srgb_cols if srgb_hits > lin_hits else lin_cols
    color_space = 'srgb' if srgb_hits > lin_hits else 'linear'

    h, w = rgb255.shape[:2]
    labels = np.full((h, w), -1, dtype=np.int32)
    bg = (rgb255[:, :, 0] >= 248) & (rgb255[:, :, 1] >= 248) & (rgb255[:, :, 2] >= 248)
    for idx, col in enumerate(cols):
        m = (
            (~bg)
            & (np.abs(rgb255[:, :, 0] - col[0]) <= color_tol)
            & (np.abs(rgb255[:, :, 1] - col[1]) <= color_tol)
            & (np.abs(rgb255[:, :, 2] - col[2]) <= color_tol)
        )
        labels[m] = idx
    return labels, names, ~bg, color_space


def _segment_ref_regions(ref_rgba, *, min_area_px=900, color_quant=24, min_saturation=0.16, min_value=0.14):
    """Segment multicolor reference map into labeled region map + major region metadata."""
    from collections import deque
    import math

    arr = np.asarray(ref_rgba)
    rgb = (arr[:, :, :3] * 255.0 if arr.dtype.kind == 'f' else arr[:, :, :3]).astype(np.float32)
    h, w = rgb.shape[:2]
    mx = rgb.max(axis=2) / 255.0
    mn = rgb.min(axis=2) / 255.0
    sat = np.where(mx > 1e-4, (mx - mn) / np.maximum(mx, 1e-4), 0.0)
    valid = (sat >= float(min_saturation)) & (mx >= float(min_value))
    if arr.shape[2] >= 4:
        alpha = arr[:, :, 3] if arr.dtype.kind == 'f' else arr[:, :, 3].astype(np.float32) / 255.0
        valid &= alpha > 0.5

    q = max(8, int(color_quant))
    qr = (rgb[:, :, 0] // q).astype(np.int32)
    qg = (rgb[:, :, 1] // q).astype(np.int32)
    qb = (rgb[:, :, 2] // q).astype(np.int32)
    bid_map = np.where(valid, (qr << 12) | (qg << 6) | qb, -1)

    reg_map = np.full((h, w), -1, dtype=np.int32)
    regions = []
    ys_v, xs_v = np.nonzero(valid)
    for y0, x0 in zip(ys_v.tolist(), xs_v.tolist()):
        if reg_map[y0, x0] != -1:
            continue
        bid = int(bid_map[y0, x0])
        q_bfs = deque([(y0, x0)])
        reg_map[y0, x0] = -2
        cys, cxs = [], []
        while q_bfs:
            y, x = q_bfs.popleft()
            cys.append(y); cxs.append(x)
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < h and 0 <= nx < w and reg_map[ny, nx] == -1 and bid_map[ny, nx] == bid:
                    reg_map[ny, nx] = -2
                    q_bfs.append((ny, nx))
        area = len(cys)
        rys = np.asarray(cys, dtype=np.int32)
        rxs = np.asarray(cxs, dtype=np.int32)
        if area < int(min_area_px):
            reg_map[rys, rxs] = -3
            continue
        rid = len(regions)
        reg_map[rys, rxs] = rid
        pts = np.stack([rxs.astype(np.float64), rys.astype(np.float64)], axis=1)
        mean_pt = pts.mean(axis=0)
        cov = np.cov((pts - mean_pt).T) if len(pts) >= 3 else np.eye(2)
        eigvals, eigvecs = np.linalg.eigh(cov)
        axis = eigvecs[:, int(np.argmax(eigvals))]
        if axis[1] < 0.0:
            axis = -axis
        sweep = round(math.degrees(math.atan2(float(axis[0]), max(float(axis[1]), 1e-6))), 1)
        regions.append({
            'id': f'ref_lock_{rid:02d}',
            'area_px': int(area),
            'cx': round(float(mean_pt[0]), 1),
            'cy': round(float(mean_pt[1]), 1),
            'bbox_px': [int(rxs.min()), int(rys.min()), int(rxs.max()), int(rys.max())],
            'sweep_deg': sweep,
            'ys': rys,
            'xs': rxs,
        })
    return reg_map, regions, valid


def audit_map_structure_fidelity(
    view_id_rgbas, view_map_rgbas, id_legend, *, min_ref_region_px=900, edge_tol_px=8, slab_cover_min_frac=0.45,
):
    """Compare built Lock-ID mattes against multicolor reference maps across every view and left/right half.

    Flags:
    - ``slab_merges``: single built locks or exposed sculpted sheets swallowing >=2 major reference regions.
    - ``left_recall`` vs ``right_recall`` & ``asymmetry_gap``: internal lock-seam recall per half of each view.
    - ``built_major_locks_left`` vs ``built_major_locks_right``: active distinct built locks on each half.
    """
    per_view = {}
    all_slabs = []
    recalls = []
    worst_asym = 0.0
    color_space = 'linear'

    for vk, id_rgba in (view_id_rgbas or {}).items():
        ref_raw = (view_map_rgbas or {}).get(vk)
        if ref_raw is None:
            continue
        id_arr = np.asarray(id_rgba)
        h, w = id_arr.shape[:2]
        # Scale min_ref_region_px cleanly with image area relative to 512x512.
        scale_a = (float(h) * float(w)) / (512.0 * 512.0)
        eff_min_px = max(120, int(round(float(min_ref_region_px) * scale_a)))
        eff_tol_px = max(3, int(round(float(edge_tol_px) * (float(w) / 512.0))))

        ref_arr = _resize_nn(np.asarray(ref_raw), h, w)
        labels, names, b_hair, color_space = _label_id_matte(id_arr, id_legend)
        reg_map, regions, ref_valid = _segment_ref_regions(ref_arr, min_area_px=eff_min_px)

        # Hair horizontal split center (X centroid of reference hair mask) so left/right halves stay balanced.
        ref_xs = np.nonzero(ref_valid)[1]
        cx = float(ref_xs.mean()) if len(ref_xs) else (0.5 * w)
        left_mask = np.broadcast_to(np.arange(w)[None, :] < cx, (h, w))
        right_mask = ~left_mask

        # Internal lock-to-lock boundary seams (exclude outer silhouette border via erosion).
        ref_rgb = ref_arr[:, :, :3].astype(np.float32)
        if ref_rgb.max() > 1.5:
            ref_rgb = ref_rgb / 255.0
        ref_interior = _erode_bool_box(_dilate_bool_box(ref_valid, 2), 4)
        ref_seam = np.zeros((h, w), dtype=bool)
        ref_seam[:, :-1] |= (np.max(np.abs(ref_rgb[:, 1:] - ref_rgb[:, :-1]), axis=2) > 0.16) & ref_interior[:, :-1] & ref_interior[:, 1:]
        ref_seam[:-1, :] |= (np.max(np.abs(ref_rgb[1:, :] - ref_rgb[:-1, :]), axis=2) > 0.16) & ref_interior[:-1, :] & ref_interior[1:, :]

        b_interior = _erode_bool_box(b_hair, 3)
        b_seam = np.zeros((h, w), dtype=bool)
        b_seam[:, :-1] |= (labels[:, 1:] != labels[:, :-1]) & (labels[:, 1:] >= 0) & (labels[:, :-1] >= 0) & b_interior[:, :-1] & b_interior[:, 1:]
        b_seam[:-1, :] |= (labels[1:, :] != labels[:-1, :]) & (labels[1:, :] >= 0) & (labels[:-1, :] >= 0) & b_interior[:-1, :] & b_interior[1:, :]
        b_seam_dil = _dilate_bool_box(b_seam, eff_tol_px)

        def _recall(region_mask):
            rs = ref_seam & region_mask
            n_ref = int(rs.sum())
            if n_ref < 10:
                return 1.0
            return round(float((rs & b_seam_dil).sum()) / float(n_ref), 3)

        l_rec = _recall(left_mask)
        r_rec = _recall(right_mask)
        tot_rec = _recall(np.ones((h, w), dtype=bool))
        asym = round(abs(l_rec - r_rec), 3)
        recalls.append(tot_rec)
        worst_asym = max(worst_asym, asym)

        # Oversized slab-merge detector: group major reference regions by their dominant covering built lock.
        by_built = {}
        for r in regions:
            cov_labs = labels[r['ys'], r['xs']]
            valid_c = cov_labs[cov_labs >= 0]
            if len(valid_c) < max(30, int(0.25 * r['area_px'])):
                continue
            vals, cnts = np.unique(valid_c, return_counts=True)
            top_i = int(np.argmax(cnts))
            dom_idx = int(vals[top_i])
            dom_frac = float(cnts[top_i]) / float(len(valid_c))
            if dom_frac >= float(slab_cover_min_frac):
                bname = names[dom_idx]
                by_built.setdefault(bname, []).append({
                    'ref_id': r['id'], 'area_px': r['area_px'], 'sweep_deg': r['sweep_deg'],
                    'half': 'left' if r['cx'] < cx else 'right', 'cover_frac': round(dom_frac, 2),
                })

        view_slabs = []
        for bname, regs in by_built.items():
            if len(regs) < 2:
                continue
            meta = (id_legend or {}).get(bname) or {}
            halves = sorted({x['half'] for x in regs})
            b_idx = names.index(bname)
            vis_px = int((labels == b_idx).sum())
            rec = {
                'view': str(vk),
                'half': halves[0] if len(halves) == 1 else 'both',
                'built_lock': bname,
                'layer': str(meta.get('layer', '')),
                'mode': str(meta.get('mode', '')),
                'built_visible_px': vis_px,
                'swallowed_ref_count': len(regs),
                'swallowed_total_px': sum(x['area_px'] for x in regs),
                'swallowed_ref_sweeps': [x['sweep_deg'] for x in regs[:6]],
                'swallowed_refs': [x['ref_id'] for x in regs[:6]],
            }
            view_slabs.append(rec)
            all_slabs.append(rec)
        view_slabs.sort(key=lambda s: s['swallowed_total_px'], reverse=True)

        # Count distinct significant built locks (>= eff_min_px) and exposed sculpted_sheet share on left vs right halves.
        shell_idxs = {i for i, n in enumerate(names) if str(((id_legend or {}).get(n) or {}).get('mode', '')) == 'sculpted_sheet'}
        shell_mask = np.isin(labels, list(shell_idxs)) if shell_idxs else np.zeros((h, w), dtype=bool)

        def _major_built_count(half_m):
            sub = labels[half_m & (labels >= 0)]
            if len(sub) == 0:
                return 0
            _, cnts = np.unique(sub, return_counts=True)
            return int((cnts >= eff_min_px).sum())

        def _shell_pct(half_m):
            tot = int((half_m & (labels >= 0)).sum())
            return round(100.0 * int((half_m & shell_mask).sum()) / float(max(tot, 1)), 1)

        per_view[str(vk)] = {
            'split_x_px': round(cx, 1),
            'boundary_recall': tot_rec,
            'left_boundary_recall': l_rec,
            'right_boundary_recall': r_rec,
            'asymmetry_gap': asym,
            'exposed_shell_pct': _shell_pct(np.ones((h, w), dtype=bool)),
            'exposed_shell_left_pct': _shell_pct(left_mask),
            'exposed_shell_right_pct': _shell_pct(right_mask),
            'ref_major_locks_left': sum(1 for r in regions if r['cx'] < cx),
            'ref_major_locks_right': sum(1 for r in regions if r['cx'] >= cx),
            'built_major_locks_left': _major_built_count(left_mask),
            'built_major_locks_right': _major_built_count(right_mask),
            'slab_merge_count': len(view_slabs),
            'slab_merges': view_slabs,
        }

    all_slabs.sort(key=lambda s: s['swallowed_total_px'], reverse=True)
    return {
        'color_space': color_space,
        'checked_views': sorted(per_view.keys()),
        'mean_boundary_recall': round(sum(recalls) / float(len(recalls)), 3) if recalls else 0.0,
        'worst_asymmetry_gap': round(worst_asym, 3),
        'total_slab_merges': len(all_slabs),
        'slab_merges': all_slabs[:12],
        'per_view': per_view,
    }


def run_review_id_audits(id_raw, id_legend, spec, base_dir, load_rgba_fn):
    """Run both ID-matte fragment slicing audit and whole-head map-structure fidelity audit."""
    from pathlib import Path
    from . import hair_sculpt_spec_map as smap

    allow_x = [lk['id'] for lay in spec.get('layers', ()) for lk in lay.get('locks', ()) if lk.get('allows_crossing')]
    shells = [lk['id'] for lay in spec.get('layers', ()) for lk in lay.get('locks', ()) if lk.get('mode') == 'sculpted_sheet' or lk.get('strands')]
    frag = smap.audit_id_matte_fragments(id_raw, id_legend, allows_crossing_ids=allow_x, under_shell_ids=shells)
    refs = (spec or {}).get('review_references') or {}
    map_refs = refs.get('map_views') or {}
    base = Path(base_dir)
    map_rgbas = {}
    for vk in id_raw:
        mp = map_refs.get(vk)
        cand = (base / mp) if mp else (base / 'plates' / f'map_unified_{vk}.png')
        if cand.exists():
            map_rgbas[vk] = load_rgba_fn(cand)
    struct = audit_map_structure_fidelity(id_raw, map_rgbas, id_legend) if map_rgbas else None
    return frag, struct


def render_id_mattes_standard(scene, cams, views, tmp_dir, render_fn, over_white_fn):
    """Render flat 1-sample per-lock ID mattes under an untonemapped view transform (safe for AgX/Filmic scenes)."""
    from . import color_spaces
    vs = scene.view_settings
    prev = (scene.cycles.samples, scene.cycles.use_denoising, vs.view_transform, vs.look, vs.exposure, vs.gamma)
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    color_spaces.view_untonemapped(vs)
    vs.exposure = 0.0
    vs.gamma = 1.0
    try:
        return {v: over_white_fn(render_fn(scene, cams[v], tmp_dir / f'id_{v}.png')) for v in views}
    finally:
        scene.cycles.samples, scene.cycles.use_denoising, vs.view_transform, vs.look, vs.exposure, vs.gamma = prev


def pair_cross_view_map_locks(view_guides, *, max_rgb_dist=32, min_y_overlap=0.40, min_area_px=350):
    """Pair same-color clumps across orthogonal views (000/180 <-> 090/270) and infer topological layer ranks.

    Designed for pixel-locked cross-view-consistent Color-ID clump maps (such as 8K Nano Banana 3 ``edit_mode``
    maps). Returns ready-to-author multi-view ``spline_3d`` blueprints with ``left_px``, ``right_px``, matched
    ``side_view`` + ``side_profile_px``, and topological ``suggested_layer_rank`` (supporting 6-8 layers).
    """
    ortho_map = {'000': ('090', '270'), '180': ('090', '270'), '090': ('000', '180'), '270': ('000', '180')}
    # Compute topological layer rank per view from T-junction over/under edges (0 = undermost, higher = over).
    view_ranks = {}
    for vk, gd in (view_guides or {}).items():
        regs = [r for r in (gd.get('regions') or ()) if int(r.get('area_px', 0)) >= int(min_area_px)]
        ids = {r['id'] for r in regs}
        under_of = {rid: set() for rid in ids}
        over_of = {rid: set() for rid in ids}
        for e in (gd.get('overlap_edges') or ()):
            ov, un = e.get('over'), e.get('under')
            if ov in ids and un in ids and ov != un:
                under_of[ov].add(un)
                over_of[un].add(ov)
        ranks = {rid: 0 for rid in ids}
        for _ in range(min(8, len(ids))):
            changed = False
            for rid in ids:
                if under_of[rid]:
                    nxt = min(4, max(ranks[u] for u in under_of[rid]) + 1)
                    if nxt > ranks[rid]:
                        ranks[rid] = nxt
                        changed = True
            if not changed:
                break
        view_ranks[vk] = (ranks, over_of, under_of)

    def _y_ov(ba, bb):
        inter = max(0, min(ba[3], bb[3]) - max(ba[1], bb[1]))
        shorter = max(1, min(ba[3] - ba[1], bb[3] - bb[1]))
        return inter / float(shorter)

    blueprints = []
    paired_count = 0
    for vk in ('000', '180', '090', '270'):
        gd = (view_guides or {}).get(vk)
        if not gd:
            continue
        ranks, over_of, under_of = view_ranks.get(vk, ({}, {}, {}))
        for r in (gd.get('regions') or ()):
            if int(r.get('area_px', 0)) < int(min_area_px):
                continue
            rc = r.get('rgb_255') or [0, 0, 0]
            rb = r.get('bbox_px') or [0, 0, 1, 1]
            best = None
            for sv in ortho_map.get(vk, ()):
                sgd = (view_guides or {}).get(sv)
                if not sgd:
                    continue
                for sr in (sgd.get('regions') or ()):
                    if int(sr.get('area_px', 0)) < int(min_area_px):
                        continue
                    sc = sr.get('rgb_255') or [0, 0, 0]
                    d_rgb = abs(rc[0] - sc[0]) + abs(rc[1] - sc[1]) + abs(rc[2] - sc[2])
                    if d_rgb > int(max_rgb_dist) * 3:
                        continue
                    if max(abs(rc[0] - sc[0]), abs(rc[1] - sc[1]), abs(rc[2] - sc[2])) > int(max_rgb_dist):
                        continue
                    yov = _y_ov(rb, sr.get('bbox_px') or [0, 0, 1, 1])
                    if yov < float(min_y_overlap):
                        continue
                    score = d_rgb - 40.0 * yov
                    if best is None or score < best[0]:
                        best = (score, sv, sr, d_rgb, round(yov, 3))
            bp = {
                'primary_view': vk,
                'ref_id': r['id'],
                'rgb_255': list(rc),
                'area_px': int(r['area_px']),
                'sweep_deg': r.get('sweep_deg', 0.0),
                'median_width_px': r.get('median_width_px', 0.0),
                'left_px': r.get('left_px') or [],
                'right_px': r.get('right_px') or [],
                'center_px': r.get('center_px') or [],
                'suggested_layer_rank': int(ranks.get(r['id'], 0)),
                'over_neighbors': sorted(under_of.get(r['id'], ())),
                'under_neighbors': sorted(over_of.get(r['id'], ())),
            }
            if best is not None:
                _, sv, sr, d_rgb, yov = best
                bp['side_view'] = sv
                bp['side_ref_id'] = sr['id']
                bp['side_profile_px'] = sr.get('center_px') or []
                bp['rgb_match_l1'] = int(d_rgb)
                bp['y_overlap'] = yov
                paired_count += 1
            blueprints.append(bp)
    return {
        'total_clumps': len(blueprints),
        'paired_multiview_clumps': paired_count,
        'max_layer_rank': max((b['suggested_layer_rank'] for b in blueprints), default=0),
        'blueprints': blueprints,
    }
