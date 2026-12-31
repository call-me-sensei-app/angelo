# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""World-space sewing-bridge, skirt-gather panel & surface-tuck BMesh builders (``NO_NUMPY_OK``).

Split cleanly from ``garment_sewing_folds.py`` so every module stays strictly under the 500-line ceiling.
"""

from .garment_sewing_geom import (
    cumulative_loop_arc,
    orient_loop_ccw,
    orthonormal_plane,
    resample_closed_loop,
    select_tuck_ring,
    world_axis_for_loop,
)
from .garment_sewing_helpers import SEW_REST_ATTR, SEW_SCALE_ATTR, SEW_THREAD_ATTR


def align_wide_loop_phase(loop_tight, loop_wide, closed=True, *, matrix_world=None):
    """Choose winding and starting shift of ``loop_wide`` minimizing world-space chord length to ``loop_tight``."""
    from mathutils import Matrix

    nt, nw = len(loop_tight), len(loop_wide)
    if nt < 2 or nw < 2:
        return list(loop_wide)
    mw = matrix_world if matrix_world is not None else Matrix.Identity(4)
    t_pts = [mw @ v.co for v in loop_tight]
    w_pts_fwd = [mw @ v.co for v in loop_wide]
    best_cost, best_seq = float("inf"), list(loop_wide)
    candidates = ((list(loop_wide), w_pts_fwd), (list(reversed(loop_wide)), list(reversed(w_pts_fwd))))
    n_probe = min(16, nt)
    probe_i = [int(round(k * (nt - 1) / max(1, n_probe - 1))) for k in range(n_probe)]
    for cand, c_pts in candidates:
        shifts = range(nw) if closed else (0,)
        for sh in shifts:
            cost = 0.0
            for pi in probe_i:
                wi = (sh + int(round((pi / float(nt)) * nw))) % nw
                cost += (t_pts[pi] - c_pts[wi]).length
            if cost < best_cost:
                best_cost = cost
                best_seq = cand[sh:] + cand[:sh] if closed else cand
    return best_seq


def create_sewing_bridges(
    bm, loop_tight, loop_wide, *, closed=True, tuck_pattern="STAGGERED_TUCKS", tuck_bias=0.35, matrix_world=None,
):
    """Create tagged 0-face sewing edges (primary + non-conflicting secondary tucks) and return ``(count, aligned_wide, primary_map)``."""
    from mathutils import Matrix

    mw = matrix_world if matrix_world is not None else Matrix.Identity(4)
    aligned_wide = align_wide_loop_phase(loop_tight, loop_wide, closed=closed, matrix_world=mw)
    cum_t = cumulative_loop_arc(loop_tight, closed=closed, matrix_world=mw)
    cum_w = cumulative_loop_arc(aligned_wide, closed=closed, matrix_world=mw)
    tot_t = max(cum_t[-1], 1e-8)
    tot_w = max(cum_w[-1], 1e-8)
    nt, nw = len(loop_tight), len(aligned_wide)
    pat = str(tuck_pattern or "STAGGERED_TUCKS").upper()
    bias = max(0.0, min(1.0, float(tuck_bias)))

    tag_l = bm.edges.layers.int.get(SEW_THREAD_ATTR) or bm.edges.layers.int.new(SEW_THREAD_ATTR)
    rest_l = bm.edges.layers.float.get(SEW_REST_ATTR) or bm.edges.layers.float.new(SEW_REST_ATTR)
    scale_l = bm.edges.layers.float.get(SEW_SCALE_ATTR) or bm.edges.layers.float.new(SEW_SCALE_ATTR)

    def _nearest_t_idx(frac):
        target = max(0.0, min(tot_t, frac * tot_t))
        best_i, best_d = 0, float("inf")
        for idx in range(nt):
            d = abs(cum_t[idx] - target)
            if closed:
                d = min(d, abs(tot_t - d))
            if d < best_d:
                best_d, best_i = d, idx
        return best_i

    created = 0
    seen_pairs = set()

    def _add_loose(va, vb, *, tag=1, rest_m=0.0, scale=1.0):
        nonlocal created
        if va == vb:
            return
        k = (va.index, vb.index) if va.index < vb.index else (vb.index, va.index)
        if k in seen_pairs or bm.edges.get((va, vb)) is not None:
            return
        seen_pairs.add(k)
        ed = bm.edges.new((va, vb))
        ed[tag_l] = int(tag)
        ed[rest_l] = float(max(0.0, rest_m))
        ed[scale_l] = float(max(0.05, scale))
        created += 1

    bm.verts.index_update()
    primary_map = []
    for wi in range(nw):
        frac = (cum_w[wi] / tot_w) if closed else (wi / float(max(1, nw - 1)))
        ti = _nearest_t_idx(frac)
        primary_map.append((wi, ti))
        _add_loose(aligned_wide[wi], loop_tight[ti], tag=1, rest_m=0.0, scale=1.0)

    # Non-conflicting secondary tuck/pleat springs use soft scale and non-zero rest length so primary seam closes tightly.
    avg_t_step = tot_t / float(max(1, nt))
    if pat == "STAGGERED_TUCKS" and bias > 0.05 and nw >= 6 and nt >= 4:
        stride = max(2, int(round(5.0 - 3.0 * bias)))
        sec_scale = 0.20 + 0.25 * bias
        sec_rest = max(0.004, avg_t_step * (0.55 - 0.15 * bias))
        for idx, (wi, ti) in enumerate(primary_map):
            if (idx % stride) != 0:
                continue
            step_dir = 1 if ((idx // stride) & 1) == 0 else -1
            ti_alt = (ti + step_dir) % nt if closed else max(0, min(nt - 1, ti + step_dir))
            _add_loose(aligned_wide[wi], loop_tight[ti_alt], tag=2, rest_m=sec_rest, scale=sec_scale)
    elif pat == "DIRECTIONAL_PLEATS" and bias > 0.05 and nw >= 6:
        step = max(3, int(round(4.0 - bias)))
        sec_scale = 0.30 + 0.35 * bias
        for wi in range(0, nw - 2, step):
            va, vb = aligned_wide[wi], aligned_wide[(wi + 2) % nw]
            if closed or wi + 2 < nw:
                chord_w = float(((mw @ vb.co) - (mw @ va.co)).length)
                _add_loose(va, vb, tag=2, rest_m=max(0.004, chord_w * (0.42 - 0.18 * bias)), scale=sec_scale)
    return created, aligned_wide, primary_map


def build_skirt_gather_geometry(
    bm, loop, *, obj, opening, gather_ratio, panel_length_m, panel_resolution_mm,
    radial_scale, iterations, tuck_pattern, tuck_bias,
):
    """Build detached wider gathered panel in world space, copy rim weights, write dual UVs & tagged sewing threads."""
    import bmesh
    from .garment_studio_spec import UV_METRIC_NAME, UV_PACKED_NAME

    mw = obj.matrix_world
    mw_inv = mw.inverted_safe()
    axis_w = world_axis_for_loop(opening, loop)
    closed = bool(loop["closed"])
    tight_verts = orient_loop_ccw(loop["verts"], loop["center_w"], axis_w, matrix_world=mw) if closed else list(loop["verts"])
    nt = len(tight_verts)
    if nt < 3:
        raise ValueError("SKIRT_GATHER requires an open boundary loop with at least 3 vertices")

    ratio = max(1.05, min(3.0, float(gather_ratio)))
    r_flare = max(0.75, min(1.8, float(radial_scale)))
    length_w = max(0.03, float(panel_length_m))
    if panel_resolution_mm is not None and float(panel_resolution_mm) > 0.0:
        res_m = max(0.008, min(0.060, float(panel_resolution_mm) * 0.001))
        n_rings = max(4, min(28, int(round(length_w / res_m))))
    else:
        n_rings = max(4, min(28, int(iterations)))
    nw = max(nt + 2, min(192, int(round(nt * ratio))))
    if not closed:
        nw = max(nt + 1, min(192, int(round((nt - 1) * ratio)) + 1))

    ctr_w = loop["center_w"]
    pts_t_w = [mw @ v.co for v in tight_verts]
    base_pts_w = resample_closed_loop(pts_t_w, nw, closed=closed)
    gap_w = max(0.014, min(0.032, length_w * 0.06))
    u_ax, _v_ax = orthonormal_plane(axis_w)

    wide_top_w, wide_dirs_w, wide_rads = [], [], []
    for p_w in base_pts_w:
        rel = p_w - ctr_w
        ax_comp = axis_w * rel.dot(axis_w)
        rad_v = rel - ax_comp
        r_len = rad_v.length
        if r_len < 1e-5:
            rad_v = u_ax * 0.05
            r_len = 0.05
        out_dir = rad_v / r_len
        wide_dirs_w.append(out_dir)
        wide_rads.append(r_len)
        wide_top_w.append(ctr_w + ax_comp + out_dir * (r_len * ratio) + axis_w * gap_w)

    deform = bm.verts.layers.deform.active
    tight_weights = [{gid: float(w) for gid, w in tv[deform].items()} for tv in tight_verts] if deform is not None else []

    ring_grid = []
    for r_idx in range(n_rings + 1):
        t = r_idx / float(n_rings)
        row = []
        for wi in range(nw):
            flare = 1.0 + (r_flare - 1.0) * t
            p_w = wide_top_w[wi] + axis_w * (length_w * t) + wide_dirs_w[wi] * (wide_rads[wi] * ratio * (flare - 1.0))
            nv = bm.verts.new(mw_inv @ p_w)
            if deform is not None and tight_weights:
                denom_w = float(max(1, nw - (0 if closed else 1)))
                src_ti = min(nt - 1, int(round((wi / denom_w) * (nt - (0 if closed else 1)))) % nt)
                for gid, w in tight_weights[src_ti].items():
                    if w > 1e-4:
                        nv[deform][gid] = w
            row.append(nv)
        ring_grid.append(row)

    # Write BOTH metric UVs (UVMap in meters) AND packed UVs (UVMap_Packed in [0..1]) so KES & textures both work.
    uv_metric = bm.loops.layers.uv.get(UV_METRIC_NAME) or bm.loops.layers.uv.new(UV_METRIC_NAME)
    uv_packed = bm.loops.layers.uv.get(UV_PACKED_NAME) or bm.loops.layers.uv.new(UV_PACKED_NAME)
    circ_w = max(loop["circumference"] * ratio, 0.05)

    added_faces = []
    n_cols = nw if closed else (nw - 1)
    for r_idx in range(n_rings):
        v0_f, v1_f = r_idx / float(n_rings), (r_idx + 1) / float(n_rings)
        for ci in range(n_cols):
            cn = (ci + 1) % nw
            u0_f, u1_f = ci / float(n_cols), (ci + 1) / float(n_cols)
            try:
                f = bm.faces.new((ring_grid[r_idx][ci], ring_grid[r_idx][cn], ring_grid[r_idx + 1][cn], ring_grid[r_idx + 1][ci]))
            except ValueError:
                continue
            f.smooth = True
            for lp, (uf, vf) in zip(f.loops, ((u0_f, v0_f), (u1_f, v0_f), (u1_f, v1_f), (u0_f, v1_f))):
                if uv_metric is not None:
                    lp[uv_metric].uv = (uf * circ_w, vf * length_w)
                if uv_packed is not None:
                    lp[uv_packed].uv = (0.02 + 0.96 * uf, 0.02 + 0.96 * vf)
            added_faces.append(f)

    if added_faces:
        bm.normal_update()
        out_score = sum(
            float(((mw.to_3x3() @ f.normal).normalized()).dot(((mw @ f.calc_center_median()) - ctr_w) - axis_w * ((mw @ f.calc_center_median()) - ctr_w).dot(axis_w)))
            for f in added_faces
        )
        if out_score < 0.0:
            bmesh.ops.reverse_faces(bm, faces=added_faces)

    actual_wide_circ = cumulative_loop_arc(ring_grid[0], closed=closed, matrix_world=mw)[-1]
    actual_ratio = round(actual_wide_circ / max(loop["circumference"], 1e-5), 3)
    loose_created, aligned_wide, primary_map = create_sewing_bridges(
        bm, tight_verts, ring_grid[0], closed=closed, tuck_pattern=tuck_pattern, tuck_bias=tuck_bias, matrix_world=mw,
    )
    return (
        [v for row in ring_grid for v in row], list(ring_grid[-1]),
        tight_verts, aligned_wide, primary_map, closed, len(added_faces), loose_created, actual_ratio, axis_w,
    )


def build_surface_tucks_geometry(bm, loops, *, obj, opening, gather_ratio, tuck_pattern, tuck_bias, tuck_target, tuck_vertex_group):
    """Insert tagged non-overlapping pinch-tuck sewing threads across a targeted topological ring/band."""
    mw = obj.matrix_world
    ring, closed = select_tuck_ring(
        bm, loops, opening=opening, tuck_target=tuck_target, tuck_vertex_group=tuck_vertex_group, obj=obj, matrix_world=mw,
    )
    n = len(ring)
    if n < 4:
        raise ValueError("SURFACE_TUCKS requires a target ring with at least 4 vertices")
    ratio = max(1.05, min(3.0, float(gather_ratio)))
    bias = max(0.0, min(1.0, float(tuck_bias)))
    span = max(2, min(max(2, n // 4), int(round(1.0 + (ratio - 1.0) * 2.0))))
    # Strictly non-overlapping pitch matching target gather ratio (never stride == span!).
    stride = max(span + 1, int(round(span * ratio / max(ratio - 1.0, 0.08))))
    pat = str(tuck_pattern or "STAGGERED_TUCKS").upper()

    tag_l = bm.edges.layers.int.get(SEW_THREAD_ATTR) or bm.edges.layers.int.new(SEW_THREAD_ATTR)
    rest_l = bm.edges.layers.float.get(SEW_REST_ATTR) or bm.edges.layers.float.new(SEW_REST_ATTR)
    scale_l = bm.edges.layers.float.get(SEW_SCALE_ATTR) or bm.edges.layers.float.new(SEW_SCALE_ATTR)

    ring_set = set(ring)
    created, tucked_len = 0, 0.0
    seen = set()
    bm.verts.index_update()
    tot_arc = max(cumulative_loop_arc(ring, closed=closed, matrix_world=mw)[-1], 1e-6)
    for i in range(0, max(1, n - span), stride):
        j = i + span
        if j >= n:
            break
        va, vb = ring[i], ring[j]
        if va == vb or bm.edges.get((va, vb)) is not None:
            continue
        k = (va.index, vb.index) if va.index < vb.index else (vb.index, va.index)
        if k not in seen:
            seen.add(k)
            ed = bm.edges.new((va, vb))
            ed[tag_l] = 1
            ed[rest_l] = 0.0
            ed[scale_l] = 1.0
            created += 1
            for s in range(i, j):
                tucked_len += float(((mw @ ring[s + 1].co) - (mw @ ring[s].co)).length)
        if pat == "STAGGERED_TUCKS" and bias > 0.25 and n >= 8:
            nb_a = next((e.other_vert(va) for e in va.link_edges if len(e.link_faces) > 0 and e.other_vert(va) not in ring_set), None)
            if nb_a is not None and nb_a != vb and bm.edges.get((nb_a, vb)) is None:
                k2 = (nb_a.index, vb.index) if nb_a.index < vb.index else (vb.index, nb_a.index)
                if k2 not in seen:
                    seen.add(k2)
                    ed2 = bm.edges.new((nb_a, vb))
                    ed2[tag_l] = 2
                    ed2[rest_l] = max(0.004, float(((mw @ nb_a.co) - (mw @ va.co)).length) * 0.5)
                    ed2[scale_l] = 0.25 + 0.25 * bias
                    created += 1
    rem_arc = max(tot_arc - tucked_len, tot_arc * 0.25)
    actual_ratio = round(tot_arc / rem_arc, 3)
    return ring, created, actual_ratio
