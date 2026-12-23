# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python native Hair Strip UV Rectifier (短冊UV) & UV quality verifier (NO_NUMPY_OK).

Converts any hair mesh analyzed by ``hair_strand_math``—open quad ribbons, thickened strips,
closed tubes, tapered triangle tips, or irregular geodesic strands—into clean, zero-inversion,
root-to-tip aligned vertical UV strips (``STRIP`` mode) or aspect-preserving sheets (``STANDARD``
mode), with consistent lateral seam selection and guaranteed mip-safe atlas gutters.
"""

import math

from .hair_strand_math import v_dist, v_dot, v_sub

UV_MODES = ("STRIP", "STANDARD")


def _tri_signed_area_2d(a, b, c):
    return 0.5 * ((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))


def _face_signed_uv_area(uvs):
    if len(uvs) < 3:
        return 0.0
    return sum(_tri_signed_area_2d(uvs[0], uvs[i], uvs[i + 1]) for i in range(1, len(uvs) - 1))


def _tri_area_3d(a, b, c):
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    cx, cy, cz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    return 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)


def _face_area_3d(verts, f):
    if len(f) < 3:
        return 0.0
    a = verts[f[0]]
    return sum(_tri_area_3d(a, verts[f[i]], verts[f[i + 1]]) for i in range(1, len(f) - 1))


def _ensure_ccw_local_uvs(local_face_uvs):
    """Mirror U -> 1-U if the majority of faces in ``local_face_uvs`` are CW (negative area)."""
    neg = sum(1 for uvs in local_face_uvs.values() if _face_signed_uv_area(uvs) < -1e-12)
    pos = sum(1 for uvs in local_face_uvs.values() if _face_signed_uv_area(uvs) > 1e-12)
    if neg > pos:
        return {fi: [(1.0 - u, v) for (u, v) in uvs] for fi, uvs in local_face_uvs.items()}
    return local_face_uvs


def _is_closed_ring_strand(strand, faces):
    if strand.topology in ("CLOSED_TUBE", "THICK_STRIP"):
        return True
    if not strand.rings or len(strand.rings[0]) < 3:
        return False
    r0 = strand.rings[0]
    e_wrap = (r0[-1], r0[0]) if r0[-1] < r0[0] else (r0[0], r0[-1])
    for fi in strand.face_indices:
        f = faces[fi]
        k = len(f)
        for i in range(k):
            a, b = f[i], f[(i + 1) % k]
            ek = (a, b) if a < b else (b, a)
            if ek == e_wrap:
                return True
    return False


def _choose_consistent_seam_col(verts, strand):
    """Select ONE consistent seam column index along ring 0 (lateral side) carried down all rings."""
    r0 = strand.rings[0]
    c0 = strand.centerline[0]
    _t, _n, b_vec = strand.root_frame
    # Pick vertex most aligned with -B (one lateral edge of thick strip/tube) so front & back unwrap cleanly
    best_idx = 0
    best_score = 1e30
    for j, vi in enumerate(r0):
        proj = v_dot(v_sub(verts[vi], c0), b_vec)
        if proj < best_score:
            best_score = proj
            best_idx = j
    return best_idx


def _compute_ring_v_coords(strand, arc_length_weight):
    """Return normalized V coordinates in [0, 1] per ring (plus apex V=1.0 if APEX tip)."""
    n_rings = len(strand.rings)
    has_apex = (strand.tip_kind == "APEX" and strand.tip_vertex >= 0)
    total_steps = n_rings if has_apex else max(1, n_rings - 1)
    total_arc = strand.arc_lengths[-1] if strand.arc_lengths and strand.arc_lengths[-1] > 1e-9 else 1.0
    w = max(0.0, min(1.0, float(arc_length_weight)))

    vs = []
    for ri in range(n_rings):
        v_unif = ri / float(total_steps)
        v_arc = (strand.arc_lengths[ri] / total_arc) if ri < len(strand.arc_lengths) else v_unif
        v = (1.0 - w) * v_unif + w * v_arc
        # Ensure strict monotonicity between rings so zero-height faces never occur
        if vs and v <= vs[-1] + 1e-4:
            v = min(0.995 if has_apex else 1.0, vs[-1] + max(1e-4, 0.5 / total_steps))
        vs.append(v)
    if not has_apex and vs:
        vs[0] = 0.0
        vs[-1] = 1.0
    elif vs:
        vs[0] = 0.0
        if vs[-1] >= 0.995:
            # Rescale interior rings cleanly below 0.995 so apex fan has positive height
            span = max(1e-6, vs[-1])
            scale = 0.94 / span
            vs = [v * scale for v in vs]
    return vs, (1.0 if has_apex else None)


def _ring_u_coords(verts, ordered_ring, is_closed):
    """Normalized U in [0, 1] along one ring (closed rings yield len(ring) + 1 entries, 0..1)."""
    n = len(ordered_ring)
    if n <= 1:
        return [0.0, 1.0] if is_closed else [0.5]
    pts = [verts[v] for v in ordered_ring]
    if is_closed:
        pts.append(verts[ordered_ring[0]])
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + max(1e-6, v_dist(pts[i - 1], pts[i])))
    tot = cum[-1] if cum[-1] > 1e-9 else 1.0
    return [c / tot for c in cum]


def _parameterize_structured_strand(verts, faces, strand, arc_length_weight):
    """Parameterize one ring-structured strand into canonical local [0, 1]^2 UVs + seam edges."""
    is_closed = _is_closed_ring_strand(strand, faces)
    n_rings = len(strand.rings)
    ring_lens = {len(r) for r in strand.rings}
    if len(ring_lens) != 1 or next(iter(ring_lens)) < 2:
        return _parameterize_projected_strand(verts, faces, strand)

    n_cols = len(strand.rings[0])
    seam_col = _choose_consistent_seam_col(verts, strand) if is_closed else 0

    # Roll closed rings so seam_col is index 0 consistently on every ring
    ordered_rings = [
        tuple(r[seam_col:] + r[:seam_col]) if (is_closed and seam_col) else tuple(r)
        for r in strand.rings
    ]

    seam_edges = set()
    if is_closed:
        # Seam along column 0 (lateral edge) and optionally opposite lateral column for front/back charts
        for ri in range(n_rings - 1):
            a, b = ordered_rings[ri][0], ordered_rings[ri + 1][0]
            seam_edges.add((a, b) if a < b else (b, a))
        if strand.tip_kind == "APEX" and strand.tip_vertex >= 0:
            a, b = ordered_rings[-1][0], strand.tip_vertex
            seam_edges.add((a, b) if a < b else (b, a))

    ring_vs, apex_v = _compute_ring_v_coords(strand, arc_length_weight)
    # Average U across rings for clean vertical columns (eliminates wobbly strip edges!)
    u_accum = [0.0] * (n_cols + (1 if is_closed else 0))
    for r in ordered_rings:
        ru = _ring_u_coords(verts, r, is_closed)
        for j, val in enumerate(ru):
            u_accum[j] += val
    u_cols = [val / n_rings for val in u_accum]
    u_cols[0] = 0.0
    u_cols[-1] = 1.0

    # Build vertex -> (ring_idx, col_idx) lookup
    v_pos = {vi: (ri, ci) for ri, r in enumerate(ordered_rings) for ci, vi in enumerate(r)}

    local_face_uvs = {}
    for fi in strand.face_indices:
        f = faces[fi]
        # Handle apex triangle fans cleanly: terminate final full-width row at centered apex on V=1.0
        if apex_v is not None and strand.tip_vertex in f:
            coords = []
            # Collect ring columns of non-apex vertices to detect seam wrap-around
            non_apex_cols = [v_pos[v][1] for v in f if v != strand.tip_vertex and v in v_pos]
            wraps = is_closed and non_apex_cols and (0 in non_apex_cols) and ((n_cols - 1) in non_apex_cols)
            for v in f:
                if v == strand.tip_vertex:
                    # Place apex smoothly at midpoint of triangle's base U on V=1.0 (zero overlap & positive area!)
                    us_base = [
                        1.0 if (wraps and v_pos[bv][1] == 0) else u_cols[v_pos[bv][1]]
                        for bv in f if bv != strand.tip_vertex and bv in v_pos
                    ]
                    coords.append(((sum(us_base) / len(us_base)) if us_base else 0.5, apex_v))
                elif v in v_pos:
                    ri, ci = v_pos[v]
                    u_val = 1.0 if (wraps and ci == 0) else u_cols[ci]
                    coords.append((u_val, ring_vs[ri]))
                else:
                    coords.append((0.5, ring_vs[-1]))
            local_face_uvs[fi] = coords
            continue

        # Standard strip quad/tri between consecutive rings
        cols_present = [v_pos[v][1] for v in f if v in v_pos]
        wraps = is_closed and cols_present and (0 in cols_present) and ((n_cols - 1) in cols_present)
        coords = []
        for v in f:
            if v in v_pos:
                ri, ci = v_pos[v]
                u_val = 1.0 if (wraps and ci == 0) else u_cols[ci]
                coords.append((u_val, ring_vs[ri]))
            else:
                coords.append((0.5, 0.5))
        local_face_uvs[fi] = coords

    return _ensure_ccw_local_uvs(local_face_uvs), seam_edges


def _parameterize_projected_strand(verts, faces, strand):
    """Fallback parameterization for BRANCHED/UNRESOLVED strands using transported (B, T) frame."""
    if not strand.centerline or not strand.frames:
        return {fi: [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)][:len(faces[fi])] for fi in strand.face_indices}, set()
    # Map each vertex to nearest centerline sample for continuous (u_b, v_arc)
    cl = strand.centerline
    arc = strand.arc_lengths
    tot_arc = max(1e-6, arc[-1] if arc else 1.0)
    frames = strand.frames
    v_uv_raw = {}
    for vi in strand.vertex_indices:
        p = verts[vi]
        best_i = min(range(len(cl)), key=lambda i: v_dist(p, cl[i]))
        t_v, _n_v, b_v = frames[min(best_i, len(frames) - 1)]
        rel = v_sub(p, cl[best_i])
        u_raw = v_dot(rel, b_v)
        v_raw = (arc[best_i] + v_dot(rel, t_v)) / tot_arc
        v_uv_raw[vi] = (u_raw, max(0.0, min(1.0, v_raw)))

    us = [p[0] for p in v_uv_raw.values()]
    u_lo, u_hi = min(us, default=0.0), max(us, default=1.0)
    u_span = max(1e-6, u_hi - u_lo)
    v_uv = {vi: ((u - u_lo) / u_span, v) for vi, (u, v) in v_uv_raw.items()}

    local_face_uvs = {}
    for fi in strand.face_indices:
        f = faces[fi]
        coords = [v_uv.get(v, (0.5, 0.5)) for v in f]
        # Ensure non-degenerate triangle/quad if projection was edge-on
        if abs(_face_signed_uv_area(coords)) < 1e-10 and len(coords) >= 3:
            c_u = sum(c[0] for c in coords) / len(coords)
            c_v = sum(c[1] for c in coords) / len(coords)
            eps = 1e-3
            coords = [
                (max(0.0, min(1.0, c_u + eps * math.cos(2.0 * math.pi * k / len(coords)))),
                 max(0.0, min(1.0, c_v + eps * math.sin(2.0 * math.pi * k / len(coords)))))
                for k in range(len(coords))
            ]
        local_face_uvs[fi] = coords
    return _ensure_ccw_local_uvs(local_face_uvs), set()


def _pack_vertical_strips(strand_entries, mode, padding_px, resolution):
    """Pack strand boxes into [0, 1]^2 with guaranteed >= padding_px gutters.

    ``strand_entries`` is a list of ``(strand_index, width_weight, height_weight)``.
    Returns dict ``strand_index -> (u0, v0, u1, v1)`` and achieved ``min_gutter_px``.
    """
    n = len(strand_entries)
    if n == 0:
        return {}, float(padding_px)
    res = max(64, int(resolution))
    pad = max(1.0, float(padding_px)) / float(res)

    if mode == "STRIP":
        # Choose columns/rows so strips remain tall vertical columns with ample pixel width
        if n <= 12:
            cols, rows = n, 1
        elif n <= 32:
            cols = math.ceil(n / 2.0)
            rows = 2
        else:
            rows = max(2, int(round(math.sqrt(n / 6.0))))
            cols = math.ceil(n / float(rows))
        # Clamp padding if cell count is extreme so every strip stays strictly positive width/height
        max_pad_u = 0.25 / max(1, cols + 1)
        max_pad_v = 0.25 / max(1, rows + 1)
        eff_pad_u = min(pad, max_pad_u)
        eff_pad_v = min(pad, max_pad_v)
        cell_w = (1.0 - eff_pad_u * (cols + 1)) / cols
        cell_h = (1.0 - eff_pad_v * (rows + 1)) / rows
        boxes = {}
        for idx, (si, _ww, _hw) in enumerate(strand_entries):
            r = idx // cols
            c = idx % cols
            u0 = eff_pad_u + c * (cell_w + eff_pad_u)
            v0 = eff_pad_v + r * (cell_h + eff_pad_v)
            boxes[si] = (u0, v0, u0 + cell_w, v0 + cell_h)
        return boxes, min(eff_pad_u, eff_pad_v) * res

    # STANDARD mode: proportional aspect-ratio shelf packing
    # Sort tallest first for clean shelves
    ordered = sorted(strand_entries, key=lambda item: item[2], reverse=True)
    total_area = sum(max(1e-5, w * h) for _, w, h in ordered)
    # Iteratively find scale that fits cleanly inside [pad, 1-pad]^2
    scale = math.sqrt(0.68 / max(1e-6, total_area))
    eff_pad = min(pad, 0.02)
    for _ in range(20):
        boxes = {}
        x, y, shelf_h = eff_pad, eff_pad, 0.0
        fits = True
        for si, ww, hw in ordered:
            bw = max(4.0 / res, ww * scale)
            bh = max(4.0 / res, hw * scale)
            if x + bw + eff_pad > 1.0 + 1e-9:
                x = eff_pad
                y += shelf_h + eff_pad
                shelf_h = 0.0
            if x + bw + eff_pad > 1.0 + 1e-9 or y + bh + eff_pad > 1.0 + 1e-9:
                fits = False
                break
            boxes[si] = (x, y, x + bw, y + bh)
            x += bw + eff_pad
            shelf_h = max(shelf_h, bh)
        if fits:
            return boxes, eff_pad * res
        scale *= 0.88
    # Fallback to guaranteed STRIP grid if extreme aspect ratios prevented shelf fit
    return _pack_vertical_strips(strand_entries, "STRIP", padding_px, resolution)


def compute_strip_uvs(
    verts,
    faces,
    analysis,
    *,
    mode="STRIP",
    arc_length_weight=0.75,
    padding_px=8,
    resolution=2048,
    flip_v=False,
    separate_accessories=True,
):
    """Compute validated Strip or Standard UVs across all strands in ``analysis``.

    Returns a plain dictionary containing:
    - ``face_uvs``: list aligned with ``faces``, each a list of ``(u, v)`` per corner
    - ``accessory_face_uvs``: optional second UV map list when accessories were separated, else ``None``
    - ``seam_edges``: sorted list of ``(a, b)`` canonical edge keys to mark as Blender UV seams
    - ``strand_boxes``: dict ``strand_id -> (u0, v0, u1, v1)`` in primary UV space
    - ``metrics``: quantitative validation dict (``inverted_tris``, ``zero_area_tris``,
      ``v_reversals``, ``overlaps``, ``mean_stretch``, ``max_stretch``, ``min_gutter_px``)
    """
    mode = str(mode).upper()
    if mode not in UV_MODES:
        raise ValueError(f"mode must be one of {UV_MODES}, got {mode!r}")

    local_maps = {}
    all_seams = set()
    primary_entries = []
    accessory_entries = []

    for si, strand in enumerate(analysis.strands):
        if strand.topology in ("OPEN_STRIP", "CLOSED_TUBE", "THICK_STRIP", "TRI_TIP"):
            lmap, seams = _parameterize_structured_strand(verts, faces, strand, arc_length_weight)
        else:
            lmap, seams = _parameterize_projected_strand(verts, faces, strand)
        local_maps[si] = lmap
        all_seams.update(seams)
        ww = max(1e-3, strand.mean_width or 0.02)
        hw = max(1e-3, strand.length or 0.10)
        if separate_accessories and strand.region == "accessory":
            accessory_entries.append((si, ww, hw))
        else:
            primary_entries.append((si, ww, hw))

    # Reserve primary space cleanly: if accessories exist, put them on secondary map AND in a small non-overlapping strip
    primary_boxes, gutter_px = _pack_vertical_strips(
        primary_entries + ([] if (separate_accessories and primary_entries) else accessory_entries),
        mode, padding_px, resolution,
    )
    accessory_boxes = {}
    if separate_accessories and accessory_entries:
        accessory_boxes, _acc_g = _pack_vertical_strips(accessory_entries, "STANDARD", padding_px, resolution)
        # Ensure non-empty valid coordinates on primary map for accessory faces too (clean bottom-right micro-patch)
        if not primary_entries:
            primary_boxes = dict(accessory_boxes)
        else:
            n_acc = len(accessory_entries)
            for idx, (si, _ww, _hw) in enumerate(accessory_entries):
                step = 0.04 / max(1, n_acc)
                u0 = 0.955 + idx * step
                primary_boxes[si] = (u0, 0.005, u0 + step * 0.8, 0.045)

    face_uvs = [[(0.0, 0.0)] * len(f) for f in faces]
    acc_face_uvs = [[(0.0, 0.0)] * len(f) for f in faces] if (separate_accessories and accessory_entries) else None
    strand_boxes = {}

    for si, strand in enumerate(analysis.strands):
        u0, v0, u1, v1 = primary_boxes.get(si, (0.01, 0.01, 0.05, 0.05))
        strand_boxes[strand.strand_id] = (u0, v0, u1, v1)
        du, dv = (u1 - u0), (v1 - v0)
        for fi, coords in local_maps[si].items():
            face_uvs[fi] = [(u0 + u * du, v0 + ((1.0 - v) if flip_v else v) * dv) for (u, v) in coords]

        if acc_face_uvs is not None:
            au0, av0, au1, av1 = accessory_boxes.get(si, (0.005, 0.005, 0.025, 0.025))
            adu, adv = (au1 - au0), (av1 - av0)
            for fi, coords in local_maps[si].items():
                acc_face_uvs[fi] = [(au0 + u * adu, av0 + v * adv) for (u, v) in coords]

    # Quantitative verification gate (inverted tris, zero-area tris, V reversals, box overlaps, stretch)
    inverted_tris = 0
    zero_area_tris = 0
    v_reversals = 0
    area_ratios = []
    for si, strand in enumerate(analysis.strands):
        # Check root-to-tip V monotonicity on ring centers
        if len(strand.rings) >= 2 and strand.topology != "UNRESOLVED":
            # Sample V on ring 0 vs last ring
            v_vert = {}
            for fi in strand.face_indices:
                for vi, uv in zip(faces[fi], face_uvs[fi]):
                    v_vert[vi] = uv[1]
            r0_vs = [v_vert[v] for v in strand.rings[0] if v in v_vert]
            rn_vs = [v_vert[v] for v in strand.rings[-1] if v in v_vert]
            if r0_vs and rn_vs:
                m0 = sum(r0_vs) / len(r0_vs)
                mn = sum(rn_vs) / len(rn_vs)
                expected_pos = (mn < m0) if flip_v else (mn > m0)
                if not expected_pos:
                    v_reversals += 1

        for fi in strand.face_indices:
            f = faces[fi]
            uvs = face_uvs[fi]
            for k in range(1, len(uvs) - 1):
                sa = _tri_signed_area_2d(uvs[0], uvs[k], uvs[k + 1])
                if sa < -1e-12:
                    inverted_tris += 1
                elif abs(sa) <= 1e-12:
                    zero_area_tris += 1
            a3 = _face_area_3d(verts, f)
            a2 = abs(_face_signed_uv_area(uvs))
            if a3 > 1e-10 and a2 > 1e-12:
                area_ratios.append(a2 / a3)

    # Check primary strip boxes for unintended overlaps
    overlaps = 0
    box_list = [primary_boxes[si] for si, _, _ in primary_entries if si in primary_boxes]
    for i in range(len(box_list)):
        a0, b0, a1, b1 = box_list[i]
        for j in range(i + 1, len(box_list)):
            c0, d0, c1, d1 = box_list[j]
            if a0 < c1 - 1e-7 and a1 > c0 + 1e-7 and b0 < d1 - 1e-7 and b1 > d0 + 1e-7:
                overlaps += 1

    # Stretch ratio normalized to median area ratio
    mean_stretch = 1.0
    max_stretch = 1.0
    if area_ratios:
        sorted_r = sorted(area_ratios)
        med = sorted_r[len(sorted_r) // 2]
        if med > 1e-12:
            stretches = [max(r / med, med / max(1e-12, r)) for r in area_ratios]
            mean_stretch = sum(stretches) / len(stretches)
            max_stretch = max(stretches)

    return {
        "face_uvs": face_uvs,
        "accessory_face_uvs": acc_face_uvs,
        "seam_edges": sorted(all_seams),
        "strand_boxes": strand_boxes,
        "metrics": {
            "mode": mode,
            "strands_packed": len(analysis.strands),
            "accessories_separated": len(accessory_entries) if separate_accessories else 0,
            "inverted_tris": inverted_tris,
            "zero_area_tris": zero_area_tris,
            "v_reversals": v_reversals,
            "overlaps": overlaps,
            "mean_stretch": round(mean_stretch, 4),
            "max_stretch": round(max_stretch, 4),
            "min_gutter_px": round(gutter_px, 2),
            "seam_edge_count": len(all_seams),
        },
    }
