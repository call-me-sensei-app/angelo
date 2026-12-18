# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pre-sim pattern seam/notch audits, metric paper-UV grain stretch, boundary fit, and solver-vs-display crossings.

Pure Python + lazy NumPy (and lazy bpy only inside Blender scene readers) so host tests stay dependency-free.
"""

from math import dist, fsum, isfinite


# -- 1. Open stitch-line & notch interval checks (millimetres) ----------------------------------------------------

def chain_open_stitch_line(points, edges):
    """Order one open connected stitch chain by topology. Return ``(ordered_keys, ordered_points)``."""
    graph = {}
    for a, b in edges:
        if a == b or b in graph.get(a, ()):
            raise ValueError("Degenerate or repeated stitch edge")
        for u, v in ((a, b), (b, a)):
            graph.setdefault(u, []).append(v)
    if any(len(adj) > 2 for adj in graph.values()):
        raise ValueError("Branched selection. Select a single stitch line.")
    ends = [key for key, adj in graph.items() if len(adj) == 1]
    if len(ends) != 2:
        raise ValueError("Select an open line with two ends.")
    order = [min(ends)]
    while len(order) < len(graph):
        choices = [v for v in graph[order[-1]] if len(order) == 1 or v != order[-2]]
        if not choices:
            raise ValueError("Disconnected stitch edges")
        order.append(choices[0])
    if order[-1] not in ends:
        raise ValueError("Broken stitch line")
    return order, [points[k] for k in order]


def walk_stitch_line(line, notches=()):
    """Measure edge lengths and interior notch spans (mm) along an ordered 2D or 3D polyline."""
    if len(line) < 2:
        raise ValueError("A stitch line needs at least two points")
    dim = len(line[0])
    if dim not in (2, 3) or any(len(p) != dim or not all(isfinite(float(c)) for c in p) for p in line):
        raise ValueError("Provide finite 2D or 3D points in mm")
    pts = [tuple(float(c) for c in p) for p in line]
    seg_lens = [dist(a, b) for a, b in zip(pts, pts[1:])]
    if not all(x > 0.0 and isfinite(x) for x in seg_lens):
        raise ValueError("Invalid zero or non-finite stitch edge length")
    keys = (0, *notches, len(seg_lens))
    spans = []
    for a, b in zip(keys, keys[1:]):
        if type(b) is not int or b <= a or b > len(seg_lens):
            raise ValueError("Use strictly ascending interior notch indices")
        spans.append(fsum(seg_lens[a:b]))
    return {"edges": len(seg_lens), "mm": fsum(seg_lens), "spans": spans}


def compare_stitch_lines(line_a, line_b, ratio=1.0):
    """Compare paired stitch lines A and B against planned ``ratio = B / A``, including cumulative notch drift."""
    if not isfinite(float(ratio)) or float(ratio) <= 0.0:
        raise ValueError("Planned B/A ratio must be positive and finite")
    r = float(ratio)
    if len(line_a["spans"]) != len(line_b["spans"]):
        raise ValueError("Stitch lines have different notch counts")
    intervals = [v - r * u for u, v in zip(line_a["spans"], line_b["spans"])]
    drift, acc = [], 0.0
    for iv in intervals:
        acc += iv
        drift.append(acc)
    return {
        "a": line_a,
        "b": line_b,
        "target_ba": r,
        "measured_ba": line_b["mm"] / line_a["mm"],
        "residual_mm": line_b["mm"] - line_a["mm"] * r,
        "interval_mm": intervals,
        "drift_mm": drift,
        "max_abs_drift_mm": max(abs(x) for x in drift),
    }


def extract_chart_edge(flat, chart, *, fixed, level, lower, upper, tolerance=1e-7):
    """Read a contiguous isoparametric boundary from matching triangles (rejecting chart gaps or folds)."""
    if fixed not in (0, 1) or not (lower < upper) or tolerance < 0.0:
        raise ValueError("Invalid chart bounds")
    if len(flat) != len(chart):
        raise ValueError("Chart and pattern disagree")
    tol = max(float(tolerance), 1e-12)
    points, key_x, edges = {}, {}, []
    for face, uv in zip(flat, chart):
        if len(face) != 3 or len(uv) != 3:
            raise ValueError("Expected indexed triangles expanded per face")
        for j in range(3):
            keys = []
            for k in (j, (j + 1) % 3):
                x, y = float(uv[k][1 - fixed]), float(uv[k][fixed])
                if abs(y - level) <= tolerance and lower - tolerance <= x <= upper + tolerance:
                    qk = round(x / tol)
                    keys.append((qk, x, tuple(float(c) for c in face[k])))
            if len(keys) != 2:
                continue
            for qk, x, p in keys:
                if qk in points and dist(p, points[qk]) > tolerance:
                    raise ValueError("Disconnected chart at a stitch point")
                points[qk] = p
                key_x.setdefault(qk, x)
            edges.append((keys[0][0], keys[1][0]))
    q_order, result = chain_open_stitch_line(points, edges)
    axis = [key_x[q] for q in q_order]
    if axis != sorted(axis) or abs(axis[0] - lower) > tolerance or abs(axis[-1] - upper) > tolerance:
        raise ValueError("Incomplete stitch line or missing notch")
    return result


# -- 2. Metric paper-UV grain stretch & KES range validation ------------------------------------------------------

def compute_paper_uv_gradients(pattern_mm, draped_mm):
    """Compute exact 3D deformation gradients (dX/dU, dX/dV) from unstretched millimeter paper triangles."""
    import numpy as np
    uv = np.asarray(pattern_mm, dtype=np.float64)
    xyz = np.asarray(draped_mm, dtype=np.float64)
    if uv.ndim != 3 or uv.shape[1:] != (3, 2) or not len(uv):
        raise ValueError("Use a triangular paper cut in millimetres.")
    if xyz.shape != (len(uv), 3, 3):
        raise ValueError("Supply a 3D draped position for each paper corner.")
    if not np.isfinite(uv).all() or not np.isfinite(xyz).all():
        raise ValueError("Non-finite cloth or paper positions.")
    paper = uv[:, 1:] - uv[:, :1]
    space = xyz[:, 1:] - xyz[:, :1]
    p00, p01 = paper[:, 0, 0], paper[:, 0, 1]
    p10, p11 = paper[:, 1, 0], paper[:, 1, 1]
    det = p00 * p11 - p01 * p10
    area = np.linalg.norm(np.cross(space[:, 0], space[:, 1]), axis=1)
    eps = np.finfo(np.float64).eps
    for field, size, name in ((paper, np.abs(det), "paper"), (space, area, "cloth")):
        sq = np.einsum("ijk,ijk->i", field, field)
        bad = np.flatnonzero(size <= eps * sq)
        if len(bad):
            raise ValueError(f"Collapsed {name} triangle {int(bad[0])}.")
    inv_det = (1.0 / det)[:, None]
    axes = np.empty((len(uv), 2, 3), dtype=np.float64)
    axes[:, 0, :] = (p11[:, None] * space[:, 0, :] - p01[:, None] * space[:, 1, :]) * inv_det
    axes[:, 1, :] = (-p10[:, None] * space[:, 0, :] + p00[:, None] * space[:, 1, :]) * inv_det
    if not np.isfinite(axes).all():
        raise ValueError("Invalid material gradient.")
    return axes


def measure_paper_uv_stretch(pattern_mm, draped_mm):
    """Return ``(axial_strain [T, 2], shear_degrees [T])`` on the true millimeter paper cut."""
    import numpy as np
    axes = compute_paper_uv_gradients(pattern_mm, draped_mm)
    lengths = np.linalg.norm(axes, axis=2)
    axial = lengths - 1.0
    cos_ang = (axes[:, 0] * axes[:, 1]).sum(axis=1) / np.maximum(np.prod(lengths, axis=1), 1e-12)
    angle = np.degrees(np.arcsin(np.clip(cos_ang, -1.0, 1.0)))
    return axial, angle


def summarize_paper_uv_stretch(axial, angle):
    """Summarize min/max U & V axial extensions and peak shear with exact triangle indices."""
    import numpy as np

    def _peak(vals, idx):
        return {"triangle": int(idx), "value": float(vals[idx]), "pct": round(float(vals[idx]) * 100.0, 3)}

    rows = []
    for axis_name, vals in zip(("U_weft", "V_warp"), axial.T):
        rows.append({
            "axis": axis_name,
            "low": _peak(vals, int(np.argmin(vals))),
            "high": _peak(vals, int(np.argmax(vals))),
        })
    s_idx = int(np.argmax(np.abs(angle)))
    return {
        "triangles": int(len(axial)),
        "axes": rows,
        "shear_degrees": {"triangle": s_idx, "value": round(float(angle[s_idx]), 3)},
    }


def check_stretch_against_kes(axial, panel_fabric, *, tri_mask=None):
    """Compare simulated U (weft) and V (warp) extensions against a fabric's measured KES test extension range."""
    import numpy as np
    if tri_mask is None:
        sub, orig_idx = axial, None
    else:
        mask_arr = np.asarray(tri_mask)
        orig_idx = np.flatnonzero(mask_arr) if mask_arr.dtype == bool else mask_arr.astype(np.int64)
        sub = axial[orig_idx]
    if len(sub) == 0:
        return {"ok": True, "extrapolated_faces": 0, "max_ratio_vs_test": 0.0}
    lim_u = max(1e-4, float(panel_fabric.get("measured_extension_weft_pct", 10.0)) * 0.01)
    lim_v = max(1e-4, float(panel_fabric.get("measured_extension_warp_pct", 8.0)) * 0.01)
    ext_u = np.maximum(0.0, sub[:, 0])
    ext_v = np.maximum(0.0, sub[:, 1])
    ratio_u = ext_u / lim_u
    ratio_v = ext_v / lim_v
    worst_ratio = np.maximum(ratio_u, ratio_v)
    exceeded = np.flatnonzero(worst_ratio > 1.0)
    worst_local = int(np.argmax(worst_ratio))
    worst_i = int(orig_idx[worst_local]) if orig_idx is not None else worst_local
    return {
        "ok": len(exceeded) == 0,
        "extrapolated_faces": int(len(exceeded)),
        "max_weft_u_pct": round(float(np.max(ext_u)) * 100.0, 3),
        "max_warp_v_pct": round(float(np.max(ext_v)) * 100.0, 3),
        "measured_weft_u_pct": round(lim_u * 100.0, 3),
        "measured_warp_v_pct": round(lim_v * 100.0, 3),
        "max_ratio_vs_test": round(float(worst_ratio[worst_local]), 4),
        "worst_triangle": worst_i,
        "citation": panel_fabric.get("citation", ""),
    }


# -- 3. Paired seam & free-edge fit sampling + negative controls --------------------------------------------------

def evaluate_fit_boundaries(verts, boundary_groups, body_query, *, pose="rest", ply_stack=None,
                            max_gap_mm=12.0, stretch_vs_kes_ratio=None, open_rim_controls=None):
    """Evaluate stitched seams and free edges separately per side/region against the wearer body.

    ``boundary_groups``: list of dicts ``{region, kind ('seam'|'free_edge'), side ('L'|'R'|'front'|'back'),
    opposite_region (optional), vertex_indices, max_gap_mm (optional)}``.
    ``open_rim_controls``: optional dict ``{region: {'min_opening_mm': float, 'max_opening_mm': float|None}}``
    acting as negative controls (e.g., a loose sleeve cuff that MUST remain open rather than flush on skin).
    """
    import numpy as np
    v = np.asarray(verts, dtype=np.float64)
    open_ctrls = open_rim_controls or {}
    raw_findings = {}
    ordered = []

    for grp in boundary_groups:
        region = str(grp["region"])
        kind = str(grp.get("kind", "free_edge"))
        side = str(grp.get("side", "center"))
        idx = np.asarray(grp["vertex_indices"], dtype=np.int32)
        if len(idx) == 0:
            continue
        pts = v[idx]
        nearest, _normals, signed = body_query(pts)
        dists = np.linalg.norm(pts - nearest, axis=1)
        # Positive gap (lift) vs negative signed contact (penetration) tracked explicitly.
        worst_pen_i = int(np.argmin(signed))
        worst_lift_i = int(np.argmax(signed))
        min_signed_mm = float(signed[worst_pen_i]) * 1000.0
        max_signed_mm = float(signed[worst_lift_i]) * 1000.0
        pen_flag = min_signed_mm < -0.5
        worst_local = worst_pen_i if pen_flag else worst_lift_i
        worst_vi = int(idx[worst_local])
        ctrl = open_ctrls.get(region)
        limit_mm = float(grp.get("max_gap_mm", max_gap_mm))
        if ctrl is not None:
            # Negative control: chunked exact opening diameter (avoids O(K^2) memory blowup).
            max_d2 = 0.0
            for c0 in range(0, len(pts), 128):
                diff = pts[c0:c0 + 128, None, :] - pts[None, :, :]
                d2 = float(np.max(np.einsum("ijk,ijk->ij", diff, diff)))
                if d2 > max_d2:
                    max_d2 = d2
            diam_mm = (max_d2 ** 0.5) * 1000.0
            min_open = float(ctrl.get("min_opening_mm", 0.0))
            max_open = ctrl.get("max_opening_mm")
            ok = (not pen_flag) and (diam_mm >= min_open) and (max_open is None or diam_mm <= float(max_open))
            extra = {"negative_control": True, "measured_opening_mm": round(diam_mm, 3), "min_opening_mm": min_open}
        else:
            ok = (not pen_flag) and (max_signed_mm <= limit_mm)
            extra = {"negative_control": False, "max_gap_limit_mm": limit_mm}
        entry = {
            "region": region,
            "kind": kind,
            "side": side,
            "pose": str(pose),
            "opposite_region": grp.get("opposite_region"),
            "opposite_side_mm": None,
            "worst_vertex_index": worst_vi,
            "worst_point_xyz": tuple(round(float(c), 5) for c in pts[worst_local]),
            "signed_contact_mm": round(float(signed[worst_local]) * 1000.0, 3),
            "min_signed_mm": round(min_signed_mm, 3),
            "max_lift_mm": round(max_signed_mm, 3),
            "distance_mm": round(float(dists[worst_local]) * 1000.0, 3),
            "ply_stack": list(ply_stack) if ply_stack else [],
            "stretch_vs_kes_ratio": stretch_vs_kes_ratio,
            "ok": ok,
            **extra,
        }
        raw_findings[region] = entry
        ordered.append(entry)

    for entry in ordered:
        opp = entry.get("opposite_region")
        if opp and opp in raw_findings:
            entry["opposite_side_mm"] = raw_findings[opp]["signed_contact_mm"]
    return {
        "ok": all(e["ok"] for e in ordered),
        "pose": str(pose),
        "regions": ordered,
        "failing_regions": [e["region"] for e in ordered if not e["ok"]],
    }


# -- 4. Exact non-incident edge-triangle self-crossing check (solver vs displayed surface) ------------------------

def count_mesh_self_crossings(verts, tris, *, max_pairs=256):
    """Exact non-incident edge-triangle self-intersection count (C++ meshlet fast path + O(T log T) SAP fallback)."""
    import numpy as np
    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    if len(v) == 0 or len(t) == 0:
        return {"crossing_count": 0, "pairs": []}
    try:
        from .deformable_bvh_bridge import try_count_mesh_crossings
        native_res = try_count_mesh_crossings(v, t, max_pairs=max_pairs)
        if native_res is not None:
            return native_res
    except Exception:  # noqa: BLE001
        pass

    e_raw = np.vstack([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    edges = np.unique(np.sort(e_raw, axis=1), axis=0)
    p0, p1, p2 = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    e1, e2 = p1 - p0, p2 - p0
    tri_min, tri_max = np.minimum(np.minimum(p0, p1), p2), np.maximum(np.maximum(p0, p1), p2)
    tri_scale = np.einsum("ij,ij->i", e1, e1) + np.einsum("ij,ij->i", e2, e2)
    order = np.argsort(tri_min[:, 0], kind="mergesort")
    t_s, p0_s, e1_s, e2_s = t[order], p0[order], e1[order], e2[order]
    tmin_s, tmax_s, tscl_s = tri_min[order], tri_max[order], tri_scale[order]
    min_x, prefix_max_x = tmin_s[:, 0], np.maximum.accumulate(tmax_s[:, 0])
    eps_b, pairs, total = 1e-7, [], 0
    for ei, (u, w) in enumerate(edges):
        orig, end = v[u], v[w]
        d = end - orig
        d_len2 = float(np.dot(d, d))
        if d_len2 <= 1e-24:
            continue
        pad = 1e-7 * max(1.0, d_len2 ** 0.5)
        ex0, ex1 = min(orig[0], end[0]) - pad, max(orig[0], end[0]) + pad
        hi = int(np.searchsorted(min_x, ex1, side="right"))
        lo = int(np.searchsorted(prefix_max_x[:hi], ex0, side="left")) if hi else 0
        if lo >= hi:
            continue
        sl = slice(lo, hi)
        ey0, ey1 = min(orig[1], end[1]) - pad, max(orig[1], end[1]) + pad
        ez0, ez1 = min(orig[2], end[2]) - pad, max(orig[2], end[2]) + pad
        cand_rel = np.flatnonzero(
            (tmax_s[sl, 0] >= ex0) & (tmax_s[sl, 1] >= ey0) & (tmin_s[sl, 1] <= ey1) &
            (tmax_s[sl, 2] >= ez0) & (tmin_s[sl, 2] <= ez1) &
            (t_s[sl, 0] != u) & (t_s[sl, 1] != u) & (t_s[sl, 2] != u) &
            (t_s[sl, 0] != w) & (t_s[sl, 1] != w) & (t_s[sl, 2] != w)
        )
        if not len(cand_rel):
            continue
        cand = cand_rel + lo
        ce1, ce2 = e1_s[cand], e2_s[cand]
        h = np.cross(d[None, :], ce2)
        det = np.einsum("ij,ij->i", ce1, h)
        valid = (det * det) > (1e-18 * np.maximum(d_len2 * tscl_s[cand], 1e-24))
        if not np.any(valid):
            continue
        cand, det, ce1, ce2, h = cand[valid], det[valid], ce1[valid], ce2[valid], h[valid]
        inv_det, s = 1.0 / det, orig[None, :] - p0_s[cand]
        u_b, q = np.einsum("ij,ij->i", s, h) * inv_det, np.cross(s, ce1)
        v_b, t_ray = np.einsum("j,ij->i", d, q) * inv_det, np.einsum("ij,ij->i", ce2, q) * inv_det
        hit_tris = order[cand[(u_b >= -eps_b) & (v_b >= -eps_b) & (u_b + v_b <= 1.0 + eps_b) & (t_ray > 1e-6) & (t_ray < 1.0 - 1e-6)]]
        if len(hit_tris):
            total += int(len(hit_tris))
            for ti in hit_tris[:max(0, max_pairs - len(pairs))]:
                pairs.append((int(ei), int(ti)))
    return {"crossing_count": total, "pairs": pairs}


def compare_solver_and_display_surfaces(solver_frames, display_frames, *, max_pairs=64):
    """Compare self-crossing counts across time on both coarse solver and subdivided/displayed surfaces."""
    if len(solver_frames) != len(display_frames):
        raise ValueError("Solver and display frame sequences must have equal length")
    solver_total = display_total = 0
    solver_fail, display_fail = [], []
    per_frame = []
    for idx, ((sv, st), (dv, dt)) in enumerate(zip(solver_frames, display_frames)):
        sr = count_mesh_self_crossings(sv, st, max_pairs=max_pairs)
        dr = count_mesh_self_crossings(dv, dt, max_pairs=max_pairs)
        sc, dc = sr["crossing_count"], dr["crossing_count"]
        solver_total += sc
        display_total += dc
        if sc > 0:
            solver_fail.append(idx)
        if dc > 0:
            display_fail.append(idx)
        per_frame.append({"frame": idx, "solver_crossings": sc, "display_crossings": dc})
    return {
        "ok": solver_total == 0 and display_total == 0,
        "frames": len(solver_frames),
        "solver_crossings": solver_total,
        "display_crossings": display_total,
        "failing_solver_frames": solver_fail,
        "failing_display_frames": display_fail,
        "display_only_regression": solver_total == 0 and display_total > 0,
        "per_frame": per_frame,
    }


def verify_wind_motion_parity(wind_meta, motion_meta):
    """Verify wind cache and full motion cache share direction, speed, rest geometry, and contact state."""
    mismatches = []
    for key in ("bearing_deg", "elevation_deg", "speed_mps"):
        a, b = wind_meta.get(key), motion_meta.get(key)
        if a is None or b is None or abs(float(a) - float(b)) > 1e-4:
            mismatches.append(f"{key}: {a} vs {b}")
    for key in ("geometry_digest", "contact_state_digest"):
        a, b = wind_meta.get(key), motion_meta.get(key)
        if not a or a != b:
            mismatches.append(f"{key}: {a} vs {b}")
    return {"ok": len(mismatches) == 0, "mismatches": mismatches}


# -- 5. Blender scene helpers (lazy bpy/bmesh imports) ------------------------------------------------------------

def read_draped_grain_stretch(obj, *, paper_uv_name="Paper_mm", scene=None, depsgraph=None):
    """Read true metric paper-UV grain stretch & shear from an evaluated Blender cloth mesh object."""
    import bpy
    import numpy as np
    if obj is None or obj.type != "MESH":
        raise ValueError("Choose a garment mesh object.")
    sc = scene or bpy.context.scene
    dg = depsgraph or bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(dg)
    mesh = evaluated.to_mesh()
    try:
        layer = mesh.uv_layers.get(paper_uv_name)
        if layer is None:
            raise ValueError(f"Missing metric paper UV layer {paper_uv_name!r}. Do not use decorative color UVs.")
        mesh.calc_loop_triangles()
        if not len(mesh.loop_triangles):
            raise ValueError("Garment mesh has no triangles.")
        unit_mm = float(sc.unit_settings.scale_length) * 1000.0
        if not isfinite(unit_mm) or unit_mm <= 0.0:
            raise ValueError("Check scene length units.")
        nt = len(mesh.loop_triangles)
        coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", coords)
        world = np.asarray(evaluated.matrix_world, dtype=np.float64)[:3, :3]
        pos_mm = (coords.reshape(-1, 3) @ world.T) * unit_mm
        tl_buf = np.empty(nt * 3, dtype=np.int32)
        tv_buf = np.empty(nt * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("loops", tl_buf)
        mesh.loop_triangles.foreach_get("vertices", tv_buf)
        all_uv = np.empty(len(mesh.loops) * 2, dtype=np.float32)
        layer.uv.foreach_get("vector", all_uv)
        uv_tri = all_uv.reshape(-1, 2)[tl_buf.reshape(nt, 3)].astype(np.float64)
        draped_tri = pos_mm[tv_buf.reshape(nt, 3)]
        # Skip zero-area paper UV triangles (e.g. SOLIDIFY rim faces) instead of crashing.
        pe = uv_tri[:, 1:] - uv_tri[:, :1]
        p_det = np.abs(pe[:, 0, 0] * pe[:, 1, 1] - pe[:, 0, 1] * pe[:, 1, 0])
        se = draped_tri[:, 1:] - draped_tri[:, :1]
        s_area = np.linalg.norm(np.cross(se[:, 0], se[:, 1]), axis=1)
        valid_t = (p_det > 1e-12) & (s_area > 1e-12)
        skipped_deg = int(nt - np.count_nonzero(valid_t))
        if not np.any(valid_t):
            raise ValueError("All garment triangles have collapsed paper UV or cloth area.")
        axial, shear = measure_paper_uv_stretch(uv_tri[valid_t], draped_tri[valid_t])
        rep = summarize_paper_uv_stretch(axial, shear)
        rep.update({
            "object": obj.name, "field": paper_uv_name, "unit_mm": unit_mm,
            "frame": float(sc.frame_current_final), "skipped_degenerate_uv_tris": skipped_deg,
        })
        return rep, axial, shear
    finally:
        evaluated.to_mesh_clear()


def evaluate_displayed_surface_crossings(obj, *, depsgraph=None, max_pairs=64):
    """Evaluate self-intersections on ``obj``'s final modifier-evaluated (subdivided/solidified) display mesh."""
    import bpy
    import numpy as np
    dg = depsgraph or bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        me.calc_loop_triangles()
        nt = len(me.loop_triangles)
        if not nt:
            return {"crossing_count": 0, "pairs": [], "triangles": 0}
        co = np.empty(len(me.vertices) * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        mw = np.asarray(ev.matrix_world, dtype=np.float64)
        verts = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
        t_buf = np.empty(nt * 3, dtype=np.int32)
        me.loop_triangles.foreach_get("vertices", t_buf)
        tris = t_buf.reshape(nt, 3)
        res = count_mesh_self_crossings(verts, tris, max_pairs=max_pairs)
        res["triangles"] = int(nt)
        return res
    finally:
        ev.to_mesh_clear()
