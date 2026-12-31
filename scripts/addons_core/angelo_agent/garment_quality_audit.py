# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Truthful cloth quality audits: per-seam closure, spike detection, UV stretch/shear & tight seam welding.

Lazy-imports ``numpy`` and ``bpy``/``bmesh`` so pure-Python callers stay dependency-free.
"""

import math


def audit_seam_closure(verts, seam_pairs, *, seam_ids=None, stitch_scale=None, stitch_rest=None, max_allowed_mm=8.0):
    """Measure per-seam active gap (mm) and flag every unclosed seam by name and gap."""
    import numpy as np

    if seam_pairs is None or len(seam_pairs) == 0:
        return {
            "all_closed": True, "active_pairs": 0, "max_seam_gap_mm": 0.0,
            "mean_seam_gap_mm": 0.0, "per_seam": [], "unclosed_seams": [],
        }
    v = np.asarray(verts, dtype=np.float64)
    st = np.asarray(seam_pairs, dtype=np.int32).reshape(-1, 2)
    n_v = len(v)
    valid = (st[:, 0] >= 0) & (st[:, 0] < n_v) & (st[:, 1] >= 0) & (st[:, 1] < n_v) & (st[:, 0] != st[:, 1])
    if stitch_scale is not None and len(stitch_scale) >= len(st):
        valid &= np.asarray(stitch_scale[:len(st)], dtype=np.float64) > 0.0
    if not np.any(valid):
        return {
            "all_closed": True, "active_pairs": 0, "max_seam_gap_mm": 0.0,
            "mean_seam_gap_mm": 0.0, "per_seam": [], "unclosed_seams": [],
        }

    idx = np.flatnonzero(valid)
    gaps = np.linalg.norm(v[st[idx, 0]] - v[st[idx, 1]], axis=1)
    if stitch_rest is not None and len(stitch_rest) >= len(st):
        rest = np.asarray(stitch_rest[:len(st)], dtype=np.float64)[idx]
        gaps = np.maximum(0.0, gaps - rest)
    gaps_mm = gaps * 1000.0

    grouped = {}
    has_ids = seam_ids is not None and len(seam_ids) >= len(st)
    for k, pi in enumerate(idx):
        sid = str(seam_ids[int(pi)]) if has_ids else "seam"
        grouped.setdefault(sid, []).append(float(gaps_mm[k]))

    tol = max(0.5, float(max_allowed_mm))
    per_seam, unclosed = [], []
    for sid, vals in grouped.items():
        mx = round(max(vals), 2)
        mn = round(sum(vals) / len(vals), 2)
        entry = {"id": sid, "pair_count": len(vals), "max_gap_mm": mx, "mean_gap_mm": mn, "closed": mx <= tol}
        per_seam.append(entry)
        if mx > tol:
            unclosed.append({"id": sid, "max_gap_mm": mx, "mean_gap_mm": mn, "pair_count": len(vals)})
    unclosed.sort(key=lambda item: -item["max_gap_mm"])
    per_seam.sort(key=lambda item: -item["max_gap_mm"])
    return {
        "all_closed": len(unclosed) == 0,
        "active_pairs": int(len(idx)),
        "max_seam_gap_mm": round(float(gaps_mm.max()), 2),
        "mean_seam_gap_mm": round(float(gaps_mm.mean()), 2),
        "per_seam": per_seam,
        "unclosed_seams": unclosed,
    }


def detect_mesh_spikes(verts, edges, *, rest_lens=None, edge_ratio_thresh=2.6, local_ratio_thresh=3.2):
    """Detect popped vertices / spikes via rest-length stretch ratio AND 1-ring geometric excursion."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    n_v = len(v)
    if n_v == 0 or edges is None or len(edges) == 0:
        return {"spike_count": 0, "spike_verts": [], "max_edge_ratio": 1.0, "max_spike_mm": 0.0}
    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    ok = (e[:, 0] >= 0) & (e[:, 0] < n_v) & (e[:, 1] >= 0) & (e[:, 1] < n_v) & (e[:, 0] != e[:, 1])
    e = e[ok]
    if len(e) == 0:
        return {"spike_count": 0, "spike_verts": [], "max_edge_ratio": 1.0, "max_spike_mm": 0.0}

    cur_l = np.linalg.norm(v[e[:, 1]] - v[e[:, 0]], axis=1)
    med_e = float(np.median(cur_l[cur_l > 1e-6])) if np.any(cur_l > 1e-6) else 0.01
    spike_mask = np.zeros(n_v, dtype=bool)
    max_ratio = 1.0

    # 1. Rest-length ratio check (exact when rest edge lengths are known).
    if rest_lens is not None and len(rest_lens) == len(edges):
        rl = np.asarray(rest_lens, dtype=np.float64)[ok]
        valid_r = rl > 1e-4
        if np.any(valid_r):
            ratios = np.ones(len(e), dtype=np.float64)
            ratios[valid_r] = cur_l[valid_r] / rl[valid_r]
            max_ratio = float(ratios.max())
            bad_e = ratios > float(edge_ratio_thresh)
            if np.any(bad_e):
                # Attribute each severely stretched edge to the endpoint farthest from its neighbor centroid.
                deg = np.zeros(n_v, dtype=np.float64)
                nbr_sum = np.zeros((n_v, 3), dtype=np.float64)
                np.add.at(nbr_sum, e[:, 0], v[e[:, 1]])
                np.add.at(nbr_sum, e[:, 1], v[e[:, 0]])
                np.add.at(deg, e[:, 0], 1.0)
                np.add.at(deg, e[:, 1], 1.0)
                cent = np.where(deg[:, None] > 0.5, nbr_sum / np.maximum(deg[:, None], 1.0), v)
                exc = np.linalg.norm(v - cent, axis=1)
                for a, b in e[bad_e]:
                    ia, ib = int(a), int(b)
                    spike_mask[ia if exc[ia] >= exc[ib] else ib] = True

    # 2. Rest-free 1-ring excursion check (catches popped vertices even on finalized meshes).
    deg = np.zeros(n_v, dtype=np.float64)
    nbr_sum = np.zeros((n_v, 3), dtype=np.float64)
    v_max_e = np.zeros(n_v, dtype=np.float64)
    v_min_e = np.full(n_v, 1e9, dtype=np.float64)
    np.add.at(nbr_sum, e[:, 0], v[e[:, 1]])
    np.add.at(nbr_sum, e[:, 1], v[e[:, 0]])
    np.add.at(deg, e[:, 0], 1.0)
    np.add.at(deg, e[:, 1], 1.0)
    np.maximum.at(v_max_e, e[:, 0], cur_l)
    np.maximum.at(v_max_e, e[:, 1], cur_l)
    np.minimum.at(v_min_e, e[:, 0], cur_l)
    np.minimum.at(v_min_e, e[:, 1], cur_l)
    cent = np.where(deg[:, None] > 0.5, nbr_sum / np.maximum(deg[:, None], 1.0), v)
    exc = np.linalg.norm(v - cent, axis=1)
    # A popped vertex sticks out sharply from ALL its neighbors (high excursion AND high min/max incident edge).
    geom_spike = (deg >= 3.0) & (exc > max(0.020, 2.3 * med_e)) & (v_max_e > float(local_ratio_thresh) * med_e)
    spike_mask |= geom_spike
    max_ratio = max(max_ratio, float((v_max_e.max() / max(med_e, 1e-5)) if n_v else 1.0))

    sp_idx = np.flatnonzero(spike_mask)
    max_spike_mm = round(float(exc[sp_idx].max()) * 1000.0, 2) if len(sp_idx) else 0.0
    return {
        "spike_count": int(len(sp_idx)),
        "spike_verts": [int(i) for i in sp_idx[:32]],
        "max_edge_ratio": round(float(max_ratio), 3),
        "max_spike_mm": max_spike_mm,
    }


def relax_post_pushout_spikes(verts, edges, rest_lens, *, body_query=None, clearance_m=0.002, max_edge_ratio=2.2, iters=3):
    """Smooth isolated post-pushout vertex spikes while preserving strict body clearance."""
    import numpy as np

    x = np.asarray(verts, dtype=np.float64).copy()
    n_v = len(x)
    if n_v == 0 or edges is None or len(edges) == 0 or rest_lens is None or len(rest_lens) != len(edges):
        return x, 0
    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    rl = np.maximum(np.asarray(rest_lens, dtype=np.float64), 1e-4)
    fixed_total = 0
    for _ in range(max(1, int(iters))):
        cur_l = np.linalg.norm(x[e[:, 1]] - x[e[:, 0]], axis=1)
        bad = cur_l > float(max_edge_ratio) * rl
        if not np.any(bad):
            break
        deg = np.zeros(n_v, dtype=np.float64)
        nbr_sum = np.zeros((n_v, 3), dtype=np.float64)
        np.add.at(nbr_sum, e[:, 0], x[e[:, 1]])
        np.add.at(nbr_sum, e[:, 1], x[e[:, 0]])
        np.add.at(deg, e[:, 0], 1.0)
        np.add.at(deg, e[:, 1], 1.0)
        cent = np.where(deg[:, None] > 0.5, nbr_sum / np.maximum(deg[:, None], 1.0), x)
        exc = np.linalg.norm(x - cent, axis=1)
        move = np.zeros(n_v, dtype=bool)
        for a, b in e[bad]:
            ia, ib = int(a), int(b)
            move[ia if exc[ia] >= exc[ib] else ib] = True
        idx = np.flatnonzero(move)
        if not len(idx):
            break
        fixed_total += len(idx)
        x[idx] = 0.45 * x[idx] + 0.55 * cent[idx]
        if body_query is not None:
            near, nrm, sd = body_query(x[idx])
            hit = sd < float(clearance_m)
            if np.any(hit):
                x[idx[hit]] = near[hit] + nrm[hit] * float(clearance_m)
    return x, fixed_total


def audit_mesh_damage(
    verts, tris, edges, *, rest_lens=None, uv_2d_m=None, uv_tris_m=None, seam_pairs=None, seam_ids=None,
    stitch_scale=None, stitch_rest=None, max_seam_gap_mm=8.0,
    max_stretch_pct=25.0, max_shear_deg=25.0, crossing_count=None,
):
    """Comprehensive post-drape/finalize damage audit: open seams, spikes, UV stretch/shear, self-crossings."""
    import numpy as np
    from .cloth_pattern_checks import count_mesh_self_crossings, measure_paper_uv_stretch, summarize_paper_uv_stretch

    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if (tris is not None and len(tris)) else np.zeros((0, 3), dtype=np.int32)
    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2) if (edges is not None and len(edges)) else np.zeros((0, 2), dtype=np.int32)

    seam_audit = audit_seam_closure(
        v, seam_pairs, seam_ids=seam_ids, stitch_scale=stitch_scale, stitch_rest=stitch_rest,
        max_allowed_mm=max_seam_gap_mm,
    )
    spikes = detect_mesh_spikes(v, e, rest_lens=rest_lens)

    stretch_shear = None
    uv_t = None
    if uv_tris_m is not None and len(uv_tris_m) == len(t) and len(t) > 0:
        uv_t = np.asarray(uv_tris_m, dtype=np.float64) * 1000.0
    elif uv_2d_m is not None and len(uv_2d_m) == len(v) and len(t) > 0:
        uv_t = np.asarray(uv_2d_m, dtype=np.float64)[t] * 1000.0
    if uv_t is not None and len(t) > 0:
        xyz_t = v[t] * 1000.0
        # Filter out degenerate paper/3D triangles cleanly so audit reports real damage instead of raising.
        p1, p2 = uv_t[:, 1] - uv_t[:, 0], uv_t[:, 2] - uv_t[:, 0]
        det = np.abs(p1[:, 0] * p2[:, 1] - p1[:, 1] * p2[:, 0])
        a3 = np.linalg.norm(np.cross(xyz_t[:, 1] - xyz_t[:, 0], xyz_t[:, 2] - xyz_t[:, 0]), axis=1)
        valid_t = (det > 1e-4) & (a3 > 1e-4)
        if np.any(valid_t):
            try:
                axial, shear = measure_paper_uv_stretch(uv_t[valid_t], xyz_t[valid_t])
                summ = summarize_paper_uv_stretch(axial, shear)
                max_st = float(np.max(np.abs(axial))) * 100.0
                p95_st = float(np.percentile(np.max(np.abs(axial), axis=1), 95)) * 100.0
                max_sh = float(np.max(np.abs(shear)))
                stretch_shear = {
                    "max_stretch_pct": round(max_st, 2),
                    "p95_stretch_pct": round(p95_st, 2),
                    "max_shear_deg": round(max_sh, 2),
                    "collapsed_tris": int(np.count_nonzero(~valid_t)),
                    "summary": summ,
                }
            except ValueError:
                stretch_shear = None

    if crossing_count is None:
        c_res = count_mesh_self_crossings(v, t, max_pairs=32) if len(t) else {"crossing_count": 0}
        c_cnt = int(c_res["crossing_count"])
    else:
        c_cnt = int(crossing_count)

    issues = []
    for us in seam_audit["unclosed_seams"]:
        issues.append({
            "code": "UNCLOSED_SEAM", "seam": us["id"], "max_gap_mm": us["max_gap_mm"],
            "message": f"Seam {us['id']!r} remained open (max gap {us['max_gap_mm']:.1f} mm > {max_seam_gap_mm:.1f} mm)",
        })
    if spikes["spike_count"] > 0:
        issues.append({
            "code": "SPIKE_DETECTED", "spike_count": spikes["spike_count"],
            "max_spike_mm": spikes["max_spike_mm"], "max_edge_ratio": spikes["max_edge_ratio"],
            "message": f"Detected {spikes['spike_count']} vertex spike(s) (max {spikes['max_spike_mm']:.1f} mm, ratio {spikes['max_edge_ratio']:.2f}x)",
        })
    if stretch_shear is not None:
        if stretch_shear["max_stretch_pct"] > float(max_stretch_pct):
            issues.append({
                "code": "EXCESSIVE_STRETCH", "max_stretch_pct": stretch_shear["max_stretch_pct"],
                "message": f"Cloth stretch {stretch_shear['max_stretch_pct']:.1f}% exceeds {max_stretch_pct:.1f}% limit",
            })
        if stretch_shear["max_shear_deg"] > float(max_shear_deg):
            issues.append({
                "code": "EXCESSIVE_SHEAR", "max_shear_deg": stretch_shear["max_shear_deg"],
                "message": f"Cloth shear {stretch_shear['max_shear_deg']:.1f} deg exceeds {max_shear_deg:.1f} deg limit",
            })
    if c_cnt > 0:
        issues.append({
            "code": "SELF_INTERSECTION", "crossing_count": c_cnt,
            "message": f"Detected {c_cnt} cloth self-intersection pair(s)",
        })
    return {
        "ok": len(issues) == 0,
        "issues": issues,
        "seam_audit": seam_audit,
        "spikes": spikes,
        "stretch_shear": stretch_shear,
        "crossing_count": c_cnt,
    }


def weld_closed_seam_pairs_detailed(garment_obj, seam_pairs, *, merge_dist_m=0.008, seam_ids=None):
    """Merge ONLY genuinely closed seam vertex pairs (tight gate <= max(merge_dist_m, 8 mm); never teleports holes)."""
    import bmesh
    from mathutils import Vector

    n_orig = len(garment_obj.data.vertices)
    if seam_pairs is None or len(seam_pairs) == 0 or n_orig == 0:
        return {
            "welded_verts": 0, "welded_pairs": 0, "skipped_pairs": 0, "preserved_gather_groups": 0,
            "max_skipped_gap_mm": 0.0, "unclosed_seams": [], "remaining_pairs": [],
            "old_to_new": list(range(n_orig)),
        }
    bm = bmesh.new()
    bm.from_mesh(garment_obj.data)
    bm.verts.ensure_lookup_table()
    n = len(bm.verts)
    parent = {}

    def _find(i):
        while parent.get(i, i) != i:
            parent[i] = parent.get(parent[i], parent[i])
            i = parent[i]
        return i

    # Tight physical seam weld gate (default 8 mm, clamped to [1, 14] mm — NEVER 65 mm!).
    gate = min(max(float(merge_dist_m), 0.001), 0.014)
    candidate_pairs = []
    skipped = {}
    remaining_raw = []
    max_skip_m = 0.0
    has_ids = seam_ids is not None and len(seam_ids) >= len(seam_pairs)
    mw = getattr(garment_obj, "matrix_world", None)
    for pi, pair in enumerate(seam_pairs):
        a, b = int(pair[0]), int(pair[1])
        if 0 <= a < n and 0 <= b < n and a != b:
            pa_w = (mw @ bm.verts[a].co) if mw is not None else bm.verts[a].co
            pb_w = (mw @ bm.verts[b].co) if mw is not None else bm.verts[b].co
            dist_m = float((pa_w - pb_w).length)
            if dist_m <= gate:
                ra, rb = _find(a), _find(b)
                if ra != rb:
                    parent[rb] = ra
                candidate_pairs.append((a, b))
            else:
                max_skip_m = max(max_skip_m, dist_m)
                sid = str(seam_ids[pi]) if has_ids else "seam"
                skipped.setdefault(sid, []).append(dist_m * 1000.0)
                remaining_raw.append((a, b))

    groups = {}
    for idx in parent:
        r = _find(idx)
        groups.setdefault(r, []).append(idx)
    for r in list(groups.keys()):
        if r not in groups[r]:
            groups[r].append(r)

    from .garment_sewing_folds import filter_gather_safe_weld_groups
    groups, preserved_gather = filter_gather_safe_weld_groups(bm, groups)
    surviving_roots = set(groups.keys())
    welded_pairs = 0
    for a, b in candidate_pairs:
        if _find(a) in surviving_roots:
            welded_pairs += 1
        else:
            remaining_raw.append((a, b))

    orig_layer = None
    if groups:
        orig_layer = bm.verts.layers.int.new("_angelo_orig_vid")
        bm.verts.ensure_lookup_table()
        for i, v in enumerate(bm.verts):
            v[orig_layer] = i

    shape_layers = list(bm.verts.layers.shape.values())
    deform_layer = bm.verts.layers.deform.active
    tag_gids = {
        vg.index for vg in garment_obj.vertex_groups
        if vg.name.startswith("angelo_")
    }
    targetmap = {}
    welded_v = 0
    for root, members in groups.items():
        if len(members) < 2:
            continue
        centroid = sum((bm.verts[m].co for m in members), Vector((0.0, 0.0, 0.0))) / float(len(members))
        v_root = bm.verts[root]
        v_root.co = centroid
        for sk in shape_layers:
            v_root[sk] = sum((bm.verts[m][sk] for m in members), Vector((0.0, 0.0, 0.0))) / float(len(members))
        if deform_layer is not None:
            tag_max, bone_sum = {}, {}
            for m in members:
                for gid, w in bm.verts[m][deform_layer].items():
                    if gid in tag_gids:
                        tag_max[gid] = max(tag_max.get(gid, 0.0), float(w))
                    else:
                        bone_sum[gid] = bone_sum.get(gid, 0.0) + float(w)
            d_root = v_root[deform_layer]
            d_root.clear()
            for gid, w in tag_max.items():
                d_root[gid] = w
            inv_m = 1.0 / float(len(members))
            for gid, w in bone_sum.items():
                d_root[gid] = w * inv_m
        for m in members:
            if m != root:
                vm = bm.verts[m]
                vm.co = centroid
                targetmap[vm] = v_root
                welded_v += 1

    if targetmap:
        merged_to_root = {m: root for root, members in groups.items() if len(members) >= 2 for m in members}
        bmesh.ops.weld_verts(bm, targetmap=targetmap)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.verts.index_update()
        root_to_new = {int(v[orig_layer]): int(v.index) for v in bm.verts}
        bm.verts.layers.int.remove(orig_layer)
        bm.to_mesh(garment_obj.data)
        garment_obj.data.update()
        old_to_new = [root_to_new.get(merged_to_root.get(i, i), -1) for i in range(n)]
    else:
        old_to_new = list(range(n))
    bm.free()

    # Remap any skipped seam pairs to exact post-weld vertex indices so indices never drift!
    remaining = []
    for a, b in remaining_raw:
        na, nb = old_to_new[a], old_to_new[b]
        if na >= 0 and nb >= 0 and na != nb:
            remaining.append([na, nb])

    unclosed = sorted(
        [{"id": sid, "max_gap_mm": round(max(vals), 2), "mean_gap_mm": round(sum(vals) / len(vals), 2), "pair_count": len(vals)}
         for sid, vals in skipped.items()],
        key=lambda item: -item["max_gap_mm"],
    )
    return {
        "welded_verts": welded_v,
        "welded_pairs": welded_pairs,
        "skipped_pairs": len(remaining),
        "preserved_gather_groups": preserved_gather,
        "max_skipped_gap_mm": round(max_skip_m * 1000.0, 2),
        "unclosed_seams": unclosed,
        "remaining_pairs": remaining,
        "old_to_new": old_to_new,
    }
