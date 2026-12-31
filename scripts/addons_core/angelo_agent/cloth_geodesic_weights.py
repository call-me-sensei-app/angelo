# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Anti-leak part-isolated geodesic weight transfer and spring-bone overhang tagging for garments.

Partitions garment vertices by single-pass multi-label geodesic Voronoi distance along mesh topology
from anatomical seed anchors (trunk, left/right arms, left/right legs) inferred from ``BodyFrame``.
Single-tube skirts/dresses stay continuous across the center seam; hanging I-pose sleeves use bone
proximity; all-banned vertices never fail open to disallowed limbs. Lazy-imports ``numpy``.
"""

import heapq
import math

from .cloth_geodesic_seeds import (  # noqa: F401
    PART_ARM_L,
    PART_ARM_R,
    PART_LEG_L,
    PART_LEG_R,
    PART_NAMES,
    PART_TRUNK,
    part_seeds_from_frame,
    single_pass_voronoi_geodesic,
)
from .cloth_refit_align import detect_rigid_islands
from .cloth_refit_weight_math import (
    _knn_idw_weights_numpy,
    prune_and_normalize_weights,
    smooth_weights_topology,
    unify_rigid_island_weights,
)

SPRING_HEM_GROUP = "angelo_spring_hem"


def _build_weighted_graph(verts, edges, cloth_mask=None):
    """Adjacency list ``[(neighbor, edge_length), ...]`` restricted to ``cloth_mask``."""
    import numpy as np

    n = len(verts)
    adj = [[] for _ in range(n)]
    if len(edges) == 0 or n == 0:
        return adj
    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    valid = (e[:, 0] >= 0) & (e[:, 0] < n) & (e[:, 1] >= 0) & (e[:, 1] < n) & (e[:, 0] != e[:, 1])
    if cloth_mask is not None:
        cm = np.asarray(cloth_mask, dtype=bool)
        valid &= cm[e[:, 0]] & cm[e[:, 1]]
    e = e[valid]
    if len(e) == 0:
        return adj
    lens = np.linalg.norm(verts[e[:, 1]] - verts[e[:, 0]], axis=1)
    for k in range(len(e)):
        a, b = int(e[k, 0]), int(e[k, 1])
        w = max(1e-6, float(lens[k]))
        adj[a].append((b, w))
        adj[b].append((a, w))
    return adj


def multi_source_geodesic(adj, seed_indices):
    """Exact Dijkstra shortest geodesic edge-length distance from ``seed_indices`` to every vertex."""
    import numpy as np

    n = len(adj)
    dist = np.full(n, math.inf, dtype=np.float64)
    heap = []
    for s in seed_indices:
        si = int(s)
        if 0 <= si < n and dist[si] > 0.0:
            dist[si] = 0.0
            heap.append((0.0, si))
    heapq.heapify(heap)
    while heap:
        d, u = heapq.heappop(heap)
        if d > dist[u]:
            continue
        for v, w in adj[u]:
            nd = d + w
            if nd < dist[v]:
                dist[v] = nd
                heapq.heappush(heap, (nd, v))
    return dist


def classify_garment_parts_geodesic(g_verts, g_edges, body_frame, *, cloth_mask=None, garment_region=None, bones=None):
    """Assign each garment vertex an anatomical part ID via single-pass multi-label geodesic Voronoi.

    Returns ``(part_ids_int8, part_dists_Nx5)``.
    """
    import numpy as np

    gv = np.asarray(g_verts, dtype=np.float64)
    n = len(gv)
    parts = np.zeros(n, dtype=np.int8)
    dists = np.full((n, 5), math.inf, dtype=np.float64)
    if n == 0 or body_frame is None:
        return parts, dists

    cm = np.ones(n, dtype=bool) if cloth_mask is None else np.asarray(cloth_mask, dtype=bool)
    adj = _build_weighted_graph(gv, g_edges, cloth_mask=cm)
    seeds = part_seeds_from_frame(gv, g_edges, body_frame, cm, garment_region=garment_region, bones=bones)
    if not seeds:
        return parts, dists

    owner, min_d = single_pass_voronoi_geodesic(adj, seeds, n)
    reached = owner >= 0
    if np.any(reached):
        ri = np.flatnonzero(reached)
        parts[ri] = owner[ri]
        dists[ri, owner[ri]] = min_d[ri]

    # Disconnected components (e.g. detached sleeve or strap) fall back to canonical frame proximity.
    unreached = np.flatnonzero(~reached)
    if len(unreached):
        orient = getattr(body_frame, "orient", None)
        vc = orient.to_canonical(gv[unreached]) if (orient is not None and not orient.is_canonical) else gv[unreached]
        dx = vc[:, 0] - float(body_frame.center_x)
        z = vc[:, 2]
        sh_x = float(body_frame.shoulder_half_x)
        z_cr = float(body_frame.z_crotch)
        for k, vi in enumerate(unreached):
            if PART_ARM_L in seeds and dx[k] > sh_x * 0.95 and z[k] >= z_cr:
                parts[vi] = PART_ARM_L
            elif PART_ARM_R in seeds and dx[k] < -sh_x * 0.95 and z[k] >= z_cr:
                parts[vi] = PART_ARM_R
            elif PART_LEG_L in seeds and z[k] < z_cr and dx[k] > 0.0:
                parts[vi] = PART_LEG_L
            elif PART_LEG_R in seeds and z[k] < z_cr and dx[k] < 0.0:
                parts[vi] = PART_LEG_R
            else:
                parts[vi] = PART_TRUNK
    return parts, dists


def part_isolated_edges(g_edges, g_parts, g_verts=None, body_frame=None):
    """Filter mesh edges to block cross-part weight smoothing leaks while keeping shoulder/waist seams smooth."""
    import numpy as np

    if len(g_edges) == 0:
        return np.zeros((0, 2), dtype=np.int32), 0
    e = np.asarray(g_edges, dtype=np.int32).reshape(-1, 2)
    p0 = g_parts[e[:, 0]]
    p1 = g_parts[e[:, 1]]
    keep = np.ones(len(e), dtype=bool)
    for a, b in (
        (PART_ARM_L, PART_ARM_R),
        (PART_ARM_L, PART_LEG_L), (PART_ARM_L, PART_LEG_R),
        (PART_ARM_R, PART_LEG_L), (PART_ARM_R, PART_LEG_R),
        (PART_LEG_L, PART_LEG_R),
    ):
        cross = ((p0 == a) & (p1 == b)) | ((p0 == b) & (p1 == a))
        keep &= ~cross

    if g_verts is not None and body_frame is not None:
        orient = getattr(body_frame, "orient", None)
        gv_c = orient.to_canonical(g_verts) if (orient is not None and not orient.is_canonical) else g_verts
        z_armpit = float(body_frame.z_shoulder) - 0.13 * float(body_frame.height)
        z_mid = 0.5 * (gv_c[e[:, 0], 2] + gv_c[e[:, 1], 2])
        for arm_p in (PART_ARM_L, PART_ARM_R):
            arm_trunk = (((p0 == PART_TRUNK) & (p1 == arm_p)) | ((p0 == arm_p) & (p1 == PART_TRUNK))) & (z_mid < z_armpit)
            keep &= ~arm_trunk

    blocked = int(np.count_nonzero(~keep))
    return e[keep], blocked


def banned_bone_cols_for_part(part_id, chains, *, is_lower=False, is_sleeveless=False):
    """Return bone column indices disallowed for a garment vertex in ``part_id``."""
    if not chains:
        return set()
    banned = set()
    if is_lower:
        banned |= chains.get("arm_all", set())
    elif is_sleeveless:
        banned |= chains.get("arm_limb", set())

    if part_id == PART_TRUNK:
        banned |= chains.get("arm_limb", set())
    elif part_id == PART_ARM_L:
        banned |= chains.get("arm_r", set()) | chains.get("leg_l", set()) | chains.get("leg_r", set())
    elif part_id == PART_ARM_R:
        banned |= chains.get("arm_l", set()) | chains.get("leg_l", set()) | chains.get("leg_r", set())
    elif part_id == PART_LEG_L:
        banned |= chains.get("arm_all", set()) | chains.get("leg_r", set())
    elif part_id == PART_LEG_R:
        banned |= chains.get("arm_all", set()) | chains.get("leg_l", set())
    return banned


def compatible_body_tag(part_id, body_tag_val):
    """Whether a body vertex with ``body_tag_val`` (0..4) may contribute weights to garment ``part_id``."""
    if part_id == PART_TRUNK:
        return body_tag_val not in (PART_ARM_L, PART_ARM_R)
    if part_id == PART_ARM_L:
        return body_tag_val in (PART_TRUNK, PART_ARM_L)
    if part_id == PART_ARM_R:
        return body_tag_val in (PART_TRUNK, PART_ARM_R)
    if part_id == PART_LEG_L:
        return body_tag_val in (PART_TRUNK, PART_LEG_L)
    if part_id == PART_LEG_R:
        return body_tag_val in (PART_TRUNK, PART_LEG_R)
    return True


def _fallback_col_for_part(pid, chains, banned, n_bones=None):
    """Choose a guaranteed non-banned fallback bone column so all-banned rows never fail open."""
    pref_keys = {
        PART_ARM_L: ("arm_l", "trunk"),
        PART_ARM_R: ("arm_r", "trunk"),
        PART_LEG_L: ("leg_l", "trunk"),
        PART_LEG_R: ("leg_r", "trunk"),
        PART_TRUNK: ("trunk",),
    }.get(pid, ("trunk",))
    for k in pref_keys:
        cands = [c for c in sorted(chains.get(k, ())) if c not in banned and (n_bones is None or 0 <= c < n_bones)]
        if cands:
            return cands[0]
    if n_bones is not None:
        for c in range(n_bones):
            if c not in banned:
                return c
    return None


def enforce_part_isolation_dense(weights, g_verts, g_parts, chains, body_frame, *, is_lower=False, is_sleeveless=False):
    """Zero cross-limb weights diffused by smoothing and renormalize (never fails open on all-banned rows)."""
    import numpy as np

    if not chains or len(weights) == 0:
        return weights
    w = weights.copy()
    n_g, n_bones = w.shape
    orient = getattr(body_frame, "orient", None) if body_frame is not None else None
    gv_c = orient.to_canonical(g_verts) if (orient is not None and not orient.is_canonical) else g_verts
    z_armpit = (float(body_frame.z_shoulder) - 0.12 * float(body_frame.height)) if body_frame is not None else -math.inf
    empty_rows = []
    for vi in range(n_g):
        pid = int(g_parts[vi])
        if pid == PART_TRUNK and (not is_lower) and (not is_sleeveless) and float(gv_c[vi, 2]) >= z_armpit:
            continue
        banned = banned_bone_cols_for_part(pid, chains, is_lower=is_lower, is_sleeveless=is_sleeveless)
        if not banned:
            continue
        changed = False
        for c in banned:
            if 0 <= c < n_bones and w[vi, c] > 0.0:
                w[vi, c] = 0.0
                changed = True
        if changed:
            s = float(np.sum(w[vi]))
            if s > 1e-12:
                w[vi] /= s
            else:
                empty_rows.append((vi, pid, banned))
    if empty_rows:
        valid_rows = np.sum(w, axis=1) > 1e-9
        for vi, pid, banned in empty_rows:
            same_ok = np.flatnonzero(valid_rows & (g_parts == pid))
            if len(same_ok):
                d2 = np.sum((g_verts[same_ok] - g_verts[vi][None, :]) ** 2, axis=1)
                w[vi] = w[same_ok[int(np.argmin(d2))]]
            else:
                fb = _fallback_col_for_part(pid, chains, banned, n_bones=n_bones)
                if fb is not None:
                    w[vi, fb] = 1.0
    return w


def enforce_part_isolation_sparse(g_idx, g_val, g_verts, g_parts, chains, body_frame, *, is_lower=False, is_sleeveless=False):
    """Sparse ``(N, K)`` post-smooth cross-limb isolation guard (never fails open on all-banned rows)."""
    import numpy as np

    if not chains or len(g_idx) == 0:
        return g_idx, g_val
    out_i, out_v = g_idx.copy(), g_val.copy()
    z_armpit = (float(body_frame.z_shoulder) - 0.12 * float(body_frame.height)) if body_frame is not None else -math.inf
    k_cap = out_i.shape[1]
    empty_rows = []
    for vi in range(len(out_i)):
        pid = int(g_parts[vi])
        if pid == PART_TRUNK and (not is_lower) and (not is_sleeveless) and float(g_verts[vi, 2]) >= z_armpit:
            continue
        banned = banned_bone_cols_for_part(pid, chains, is_lower=is_lower, is_sleeveless=is_sleeveless)
        if not banned:
            continue
        orig_cnt = 0
        kept = []
        for j in range(k_cap):
            c = int(out_i[vi, j])
            wv = float(out_v[vi, j])
            if c >= 0 and wv > 1e-6:
                orig_cnt += 1
                if c not in banned:
                    kept.append((c, wv))
        if len(kept) == orig_cnt:
            continue
        out_i[vi, :] = -1
        out_v[vi, :] = 0.0
        total = sum(wv for _, wv in kept)
        if kept and total > 1e-12:
            for j, (c, wv) in enumerate(kept):
                out_i[vi, j], out_v[vi, j] = c, wv / total
        else:
            empty_rows.append((vi, pid, banned))
    if empty_rows:
        valid_rows = out_i[:, 0] >= 0
        for vi, pid, banned in empty_rows:
            same_ok = np.flatnonzero(valid_rows & (g_parts == pid))
            if len(same_ok):
                d2 = np.sum((g_verts[same_ok] - g_verts[vi][None, :]) ** 2, axis=1)
                src = same_ok[int(np.argmin(d2))]
                out_i[vi] = out_i[src]
                out_v[vi] = out_v[src]
            else:
                fb = _fallback_col_for_part(pid, chains, banned)
                if fb is not None:
                    out_i[vi, 0], out_v[vi, 0] = fb, 1.0
    return out_i, out_v


def transfer_weights_geodesic_arrays(
    garment_verts,
    garment_edges,
    body_verts,
    body_weights,
    body_part_tags,
    chains,
    body_frame,
    *,
    cloth_mask=None,
    rigid_islands=None,
    preserve_rigid_islands=True,
    smooth_iters=4,
    max_influences=4,
    k_neighbors=6,
    garment_region=None,
    bones=None,
):
    """Pure-NumPy anti-leak part-isolated geodesic weight transfer pipeline (host-testable, zero Blender)."""
    import numpy as np

    gv = np.asarray(garment_verts, dtype=np.float64)
    ge = np.asarray(garment_edges, dtype=np.int32).reshape(-1, 2) if len(garment_edges) else np.zeros((0, 2), dtype=np.int32)
    bv = np.asarray(body_verts, dtype=np.float64)
    bw = np.asarray(body_weights, dtype=np.float64)
    b_tags = np.asarray(body_part_tags, dtype=np.int8)
    n_g, n_bones = len(gv), (bw.shape[1] if bw.ndim == 2 else 0)

    if n_g == 0 or len(bv) == 0 or n_bones == 0:
        return np.zeros((n_g, n_bones), dtype=np.float64), {
            "part_counts": {}, "blocked_cross_edges": 0, "cross_limb_leak_verts": 0, "rigid_islands_unified": 0,
        }

    if cloth_mask is None or rigid_islands is None:
        if preserve_rigid_islands:
            cloth_mask, rigid_islands = detect_rigid_islands(gv, ge)
        else:
            cloth_mask, rigid_islands = np.ones(n_g, dtype=bool), []

    g_parts, _dists = classify_garment_parts_geodesic(
        gv, ge, body_frame, cloth_mask=cloth_mask, garment_region=garment_region, bones=bones,
    )
    is_lower = garment_region in ("SKIRT", "PANTS")
    is_sleeveless = garment_region in ("TORSO_TOP", "DRESS")

    raw_w = np.zeros((n_g, n_bones), dtype=np.float64)
    for p_id in range(5):
        p_idx = np.flatnonzero(g_parts == p_id)
        if len(p_idx) == 0:
            continue
        compat_b = np.array([compatible_body_tag(p_id, int(bt)) for bt in b_tags], dtype=bool)
        if not np.any(compat_b):
            compat_b = np.ones(len(bv), dtype=bool)
        b_sub_v = bv[compat_b]
        b_sub_w = bw[compat_b].copy()
        banned = banned_bone_cols_for_part(p_id, chains, is_lower=is_lower, is_sleeveless=is_sleeveless)
        if banned:
            for col in banned:
                if 0 <= col < n_bones:
                    b_sub_w[:, col] = 0.0
        # Keep only compatible body vertices that still carry non-banned weights so k-NN never returns zero rows.
        non_zero_b = np.sum(b_sub_w, axis=1) > 1e-9
        if np.any(non_zero_b):
            b_nz_v, b_nz_w = b_sub_v[non_zero_b], b_sub_w[non_zero_b]
            sampled = _knn_idw_weights_numpy(gv[p_idx], b_nz_v, b_nz_w, k=min(k_neighbors, len(b_nz_v)))
        else:
            sampled = _knn_idw_weights_numpy(gv[p_idx], b_sub_v, b_sub_w, k=min(k_neighbors, len(b_sub_v)))
        raw_w[p_idx] = sampled

    iso_edges, blocked = part_isolated_edges(ge, g_parts, g_verts=gv, body_frame=body_frame)
    smoothed = smooth_weights_topology(raw_w, iso_edges, cloth_mask=cloth_mask, iterations=smooth_iters)
    smoothed = enforce_part_isolation_dense(
        smoothed, gv, g_parts, chains, body_frame, is_lower=is_lower, is_sleeveless=is_sleeveless,
    )
    if preserve_rigid_islands and rigid_islands:
        smoothed = unify_rigid_island_weights(smoothed, gv, rigid_islands)
    final_w = prune_and_normalize_weights(smoothed, max_influences=max_influences)

    leak_verts = 0
    z_armpit = (float(body_frame.z_shoulder) - 0.12 * float(body_frame.height)) if body_frame is not None else -math.inf
    if chains:
        for vi in range(n_g):
            pid = int(g_parts[vi])
            if pid == PART_TRUNK and (not is_lower) and (not is_sleeveless) and float(gv[vi, 2]) >= z_armpit:
                continue
            banned = banned_bone_cols_for_part(pid, chains, is_lower=is_lower, is_sleeveless=is_sleeveless)
            if banned and any(final_w[vi, c] > 0.02 for c in banned if 0 <= c < n_bones):
                leak_verts += 1

    part_counts = {PART_NAMES[p]: int(np.count_nonzero(g_parts == p)) for p in range(5) if np.any(g_parts == p)}
    return final_w, {
        "part_counts": part_counts,
        "blocked_cross_edges": blocked,
        "cross_limb_leak_verts": leak_verts,
        "rigid_islands_unified": len(rigid_islands) if preserve_rigid_islands else 0,
    }


def compute_spring_bone_overhang(g_verts, g_edges, body_signed_dist, *, cloth_mask=None, anchor_dist_m=0.014, overhang_span_m=0.14):
    """Compute smooth ``0..1`` secondary-motion spring weights along hanging hems, tails, scarves, and ribbons."""
    import numpy as np

    gv = np.asarray(g_verts, dtype=np.float64)
    sd = np.asarray(body_signed_dist, dtype=np.float64)
    n = len(gv)
    if n == 0 or len(sd) != n:
        return np.zeros(n, dtype=np.float64), {"spring_verts": 0, "max_overhang_mm": 0.0}

    cm = np.ones(n, dtype=bool) if cloth_mask is None else np.asarray(cloth_mask, dtype=bool)
    anchors = np.flatnonzero(cm & (sd <= float(anchor_dist_m)))
    if len(anchors) == 0:
        ci = np.flatnonzero(cm)
        if len(ci) == 0:
            return np.zeros(n, dtype=np.float64), {"spring_verts": 0, "max_overhang_mm": 0.0}
        z_hi = float(gv[ci, 2].max())
        anchors = ci[gv[ci, 2] >= z_hi - 0.025]

    adj = _build_weighted_graph(gv, g_edges, cloth_mask=cm)
    gdist = multi_source_geodesic(adj, anchors)
    span = max(0.015, float(overhang_span_m))
    finite = np.isfinite(gdist)
    weights = np.zeros(n, dtype=np.float64)
    t = np.clip((np.where(finite, gdist, span) - 0.015) / span, 0.0, 1.0)
    weights[cm] = (t[cm] * t[cm] * (3.0 - 2.0 * t[cm]))
    max_oh = float(np.max(gdist[finite & cm])) * 1000.0 if np.any(finite & cm) else 0.0
    return weights, {
        "spring_verts": int(np.count_nonzero(weights > 0.05)),
        "max_overhang_mm": round(max_oh, 2),
    }


def write_spring_hem_group(garment_obj, spring_weights, group_name=SPRING_HEM_GROUP):
    """Write ``0..1`` spring-bone overhang weights into a utility vertex group using bucketed batch ``vg.add``."""
    vg = garment_obj.vertex_groups.get(group_name) or garment_obj.vertex_groups.new(name=group_name)
    n = len(garment_obj.data.vertices)
    if n > 0:
        vg.remove(list(range(n)))
    buckets = {}
    count = 0
    for i in range(min(n, len(spring_weights))):
        w = float(spring_weights[i])
        if w > 1e-4:
            buckets.setdefault(round(min(1.0, w), 4), []).append(i)
            count += 1
    for wv, vlist in buckets.items():
        vg.add(vlist, wv, "REPLACE")
    return {"spring_group": group_name, "spring_verts_written": count}
