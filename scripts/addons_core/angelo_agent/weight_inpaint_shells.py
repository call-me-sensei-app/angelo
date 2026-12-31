# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Explicit double-wall shell pairing, logical normal orientation, hard ties & cross-shell bridges.

Pure-NumPy (zero ``bpy``). Separates double-sided cloth inner linings (which face opposite the body
and must follow the outer shell coherently rather than sampling noisy inner-wall weights) from
globally inverted single-sided meshes, and builds degree-budgeted positive barycentric bridges for
``POINT`` mode across disconnected garment shells (e.g. fur trim, lapels, layered collars) without
ever bridging incompatible anatomical domains.
"""

from collections import deque

import numpy as np

from .weight_inpaint_spec import (
    SHELL_DETACHED_TRIM,
    SHELL_INNER_FOLLOWER,
    SHELL_OUTER_DRIVER,
    SHELL_SINGLE,
)


def compute_vertex_normals_and_areas(verts, tris):
    """Area-weighted unit vertex normals ``(N, 3)`` and barycentric vertex areas ``(N,)``."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    n = len(v)
    nrm = np.zeros((n, 3), dtype=np.float64)
    area = np.zeros(n, dtype=np.float64)
    if n == 0 or len(t) == 0:
        nrm[:, 2] = 1.0
        return nrm, area
    fn = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
    fa = 0.5 * np.linalg.norm(fn, axis=1)
    t0, t1, t2 = t[:, 0], t[:, 1], t[:, 2]
    for ax in range(3):
        w = fn[:, ax]
        nrm[:, ax] = (
            np.bincount(t0, weights=w, minlength=n)
            + np.bincount(t1, weights=w, minlength=n)
            + np.bincount(t2, weights=w, minlength=n)
        )
    ta = fa / 3.0
    area = (
        np.bincount(t0, weights=ta, minlength=n)
        + np.bincount(t1, weights=ta, minlength=n)
        + np.bincount(t2, weights=ta, minlength=n)
    )
    lens = np.linalg.norm(nrm, axis=1)
    good = lens > 1e-12
    nrm[good] /= lens[good, None]
    nrm[~good] = (0.0, 0.0, 1.0)
    return nrm, area


def connected_components_from_edges(n_verts, edges):
    """Deterministic vertex connected components from undirected edges."""
    n = int(n_verts)
    comp_id = np.full(n, -1, dtype=np.int32)
    comps = []
    if n == 0:
        return comp_id, comps
    adj = [[] for _ in range(n)]
    if edges is not None and len(edges):
        e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
        for a, b in e:
            ia, ib = int(a), int(b)
            if 0 <= ia < n and 0 <= ib < n and ia != ib:
                adj[ia].append(ib)
                adj[ib].append(ia)
    cid = 0
    for i in range(n):
        if comp_id[i] >= 0:
            continue
        q = deque([i])
        comp_id[i] = cid
        members = []
        while q:
            u = q.popleft()
            members.append(u)
            for nb in adj[u]:
                if comp_id[nb] < 0:
                    comp_id[nb] = cid
                    q.append(nb)
        comps.append(np.asarray(members, dtype=np.int32))
        cid += 1
    return comp_id, comps


class _SpatialIndex:
    """Fast cross-platform radius search: C++ ``mathutils.kdtree`` in Blender, bounded grid in host Python."""

    def __init__(self, pts, cell_size, *, max_per_cell=64):
        self._pts = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
        self._n = len(self._pts)
        self._kd = None
        try:
            from mathutils.kdtree import KDTree  # type: ignore

            kd = KDTree(self._n)
            for i in range(self._n):
                p = self._pts[i]
                kd.insert((float(p[0]), float(p[1]), float(p[2])), i)
            kd.balance()
            self._kd = kd
        except Exception:
            self._kd = None
        if self._kd is None:
            inv = 1.0 / max(float(cell_size), 1e-6)
            self._coords = np.floor(self._pts * inv).astype(np.int64)
            grid = {}
            for i in range(self._n):
                key = (int(self._coords[i, 0]), int(self._coords[i, 1]), int(self._coords[i, 2]))
                bucket = grid.setdefault(key, [])
                if len(bucket) < max_per_cell:
                    bucket.append(i)
            self._grid = grid

    def range_query(self, idx, radius):
        """Yield ``(neighbor_idx, dist)`` within ``radius`` (excluding ``idx``)."""
        pi = self._pts[idx]
        if self._kd is not None:
            hits = self._kd.find_range((float(pi[0]), float(pi[1]), float(pi[2])), float(radius))
            return [(int(j), float(d)) for (_co, j, d) in hits if int(j) != idx and float(d) > 1e-12]
        cx, cy, cz = int(self._coords[idx, 0]), int(self._coords[idx, 1]), int(self._coords[idx, 2])
        r2 = float(radius) * float(radius)
        out = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    bucket = self._grid.get((cx + dx, cy + dy, cz + dz))
                    if not bucket:
                        continue
                    for j in bucket:
                        if j == idx:
                            continue
                        diff = self._pts[j] - pi
                        d2 = float(diff[0] * diff[0] + diff[1] * diff[1] + diff[2] * diff[2])
                        if 1e-12 < d2 <= r2:
                            out.append((j, float(np.sqrt(d2))))
        return out


def _parts_bridge_compatible(p_a, p_b):
    """True when anatomical part IDs may safely share a cross-shell bridge."""
    if p_a is None or p_b is None:
        return True
    ia, ib = int(p_a), int(p_b)
    if ia == ib:
        return True
    # Allow trunk<->arm or trunk<->leg only via mesh edges, never arbitrary spatial bridges across limbs!
    return False


def detect_double_walls_and_orientation(
    verts,
    tris,
    edges,
    v_normals,
    v_areas,
    hit_pts,
    hit_normals,
    hit_valid,
    *,
    part_tags=None,
    detect_double_walls=True,
):
    """Classify double-sided walls (``OUTER_DRIVER`` vs ``INNER_FOLLOWER``) & detect globally inverted patches.

    Returns dict with:
    - ``logical_normals``: ``(N, 3)`` normals to use for body correspondence (never flips Blender faces!)
    - ``shell_roles``: ``(N,)`` int8 (``SHELL_SINGLE``, ``SHELL_OUTER_DRIVER``, ``SHELL_INNER_FOLLOWER``)
    - ``hard_ties``: list of ``(inner_v, outer_v)`` unambiguous 1-to-1 wall pairs for DSU collapse
    - ``lining_bridges``: list of ``(inner_v, outer_v, weight)`` soft wall couplings for non-1-to-1 walls
    - ``flipped_components``: int count of unpaired components whose logical normal was inverted
    """
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n = len(v)
    logical_n = np.asarray(v_normals, dtype=np.float64).copy()
    roles = np.full(n, SHELL_SINGLE, dtype=np.int8)
    hard_ties = []
    lining_bridges = []
    if n == 0:
        return {
            "logical_normals": logical_n, "shell_roles": roles,
            "hard_ties": hard_ties, "lining_bridges": lining_bridges,
            "flipped_components": 0, "wall_thickness_m": 0.0,
        }

    diag = max(float(np.linalg.norm(v.max(axis=0) - v.min(axis=0))), 1e-6)
    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2) if (edges is not None and len(edges)) else np.zeros((0, 2), dtype=np.int32)
    med_edge = float(np.median(np.linalg.norm(v[e[:, 1]] - v[e[:, 0]], axis=1))) if len(e) else 0.01 * diag

    # Signed outward offset from source body along source normal.
    signed_h = np.zeros(n, dtype=np.float64)
    src_ndot = np.zeros(n, dtype=np.float64)
    if np.any(hit_valid):
        hv = np.asarray(hit_valid, dtype=bool)
        signed_h[hv] = np.sum((v[hv] - hit_pts[hv]) * hit_normals[hv], axis=1)
        src_ndot[hv] = np.sum(logical_n[hv] * hit_normals[hv], axis=1)

    wall_thickness = 0.0
    _comp_id, comps = connected_components_from_edges(n, e)
    flipped_components = 0
    if detect_double_walls and n >= 6:
        # Build 1-ring + 2-ring adjacency so we NEVER pair adjacent vertices on the same sheet/rim.
        adj = [set() for _ in range(n)]
        for a, b in e:
            ia, ib = int(a), int(b)
            if 0 <= ia < n and 0 <= ib < n and ia != ib:
                adj[ia].add(ib)
                adj[ib].add(ia)

        # Scale-relative double-wall search envelope & tolerances (works on miniatures & cm/m scales).
        wall_max = min(0.035 * diag, max(0.012 * diag, 2.8 * med_edge))
        h_tol_lo = max(1e-5, 0.0003 * diag)
        h_tol_hi = max(1e-4, 0.0012 * diag)
        sidx = _SpatialIndex(v, wall_max)

        def _collect_wall_cands(sign_align):
            bp = np.full(n, -1, dtype=np.int32)
            bd = np.full(n, np.inf, dtype=np.float64)
            sec = {}
            for i in range(n):
                pi, ni = v[i], logical_n[i]
                pt_i = part_tags[i] if part_tags is not None else None
                nb1 = adj[i]
                cands = []
                for j, d in sidx.range_query(i, wall_max):
                    if j in nb1:
                        continue
                    if part_tags is not None and not _parts_bridge_compatible(pt_i, part_tags[j]):
                        continue
                    if float(np.dot(ni, logical_n[j])) > -0.55:
                        continue
                    diff = v[j] - pi
                    align = float(np.dot(diff, ni)) / d
                    if sign_align < 0.0 and align > -0.58:
                        continue
                    if sign_align > 0.0 and align < 0.58:
                        continue
                    if nb1 & adj[j]:
                        continue
                    cands.append((d, j))
                if cands:
                    cands.sort(key=lambda kv: (kv[0], kv[1]))
                    bd[i], bp[i] = cands[0][0], cands[0][1]
                    if len(cands) > 1:
                        sec[i] = cands[:3]
            return bp, bd, sec

        best_partner, best_dist, second_candidates = _collect_wall_cands(-1.0)
        # Reversed-winding double wall recovery (P1 #16): only consider vertices NOT already std-paired.
        inv_bp, _inv_bd, _ = _collect_wall_cands(+1.0)
        std_recip = np.zeros(n, dtype=bool)
        std_votes = np.zeros(len(comps), dtype=np.int32)
        for i in range(n):
            j = int(best_partner[i])
            if j > i and int(best_partner[j]) == i:
                std_recip[i] = True
                std_recip[j] = True
                std_votes[int(_comp_id[i])] += 1
                std_votes[int(_comp_id[j])] += 1
        inv_votes = np.zeros(len(comps), dtype=np.int32)
        for i in range(n):
            if std_recip[i]:
                continue
            k = int(inv_bp[i])
            if k > i and not std_recip[k] and int(inv_bp[k]) == i and bool(hit_valid[i]) and bool(hit_valid[k]):
                hi, hk = signed_h[i], signed_h[k]
                ni_s, nk_s = src_ndot[i], src_ndot[k]
                if (hi > hk + h_tol_lo and ni_s <= -0.15 and nk_s >= 0.15) or (
                    hk > hi + h_tol_lo and nk_s <= -0.15 and ni_s >= 0.15
                ):
                    inv_votes[int(_comp_id[i])] += 1
                    inv_votes[int(_comp_id[k])] += 1
        flipped_any_dw = False
        for cid_i, members in enumerate(comps):
            if inv_votes[cid_i] >= max(3, len(members) // 4) and inv_votes[cid_i] > std_votes[cid_i]:
                logical_n[members] = -logical_n[members]
                src_ndot[members] = -src_ndot[members]
                flipped_components += 1
                flipped_any_dw = True
        if flipped_any_dw:
            best_partner, best_dist, second_candidates = _collect_wall_cands(-1.0)

        recip_dists = [
            best_dist[i] for i in range(n)
            if best_partner[i] > i and best_partner[best_partner[i]] == i
        ]
        if recip_dists:
            rd_arr = np.asarray(recip_dists, dtype=np.float64)
            med_t = float(np.median(rd_arr))
            mad_t = float(np.median(np.abs(rd_arr - med_t)))
            wall_thickness = med_t
            t_cap = min(wall_max, max(med_t * 2.2, med_t + 3.5 * 1.4826 * mad_t, 0.0025 * diag))
        else:
            t_cap = wall_max

        def _is_inner_vs_outer(a, b):
            ha, hb = signed_h[a], signed_h[b]
            na_s, nb_s = src_ndot[a], src_ndot[b]
            if bool(hit_valid[a]) and bool(hit_valid[b]):
                if na_s >= 0.15 and nb_s <= -0.15 and ha >= hb - h_tol_hi:
                    return b, a
                if nb_s >= 0.15 and na_s <= -0.15 and hb >= ha - h_tol_hi:
                    return a, b
                if ha > hb + h_tol_lo and na_s > nb_s + 0.25:
                    return b, a
                if hb > ha + h_tol_lo and nb_s > na_s + 0.25:
                    return a, b
            return None

        paired_inner = set()
        for i in range(n):
            j = int(best_partner[i])
            if j <= i or best_dist[i] > t_cap:
                continue
            if int(best_partner[j]) == i:
                # Require unambiguous reciprocal nearest match (avoid index-dependent ties on equidistant grids).
                ci2 = second_candidates.get(i)
                cj2 = second_candidates.get(j)
                amb_i = bool(ci2 and len(ci2) > 1 and ci2[1][0] <= 1.05 * ci2[0][0])
                amb_j = bool(cj2 and len(cj2) > 1 and cj2[1][0] <= 1.05 * cj2[0][0])
                if amb_i or amb_j:
                    continue
                res = _is_inner_vs_outer(i, j)
                if res is not None:
                    inn, out = res
                    roles[inn] = SHELL_INNER_FOLLOWER
                    roles[out] = SHELL_OUTER_DRIVER
                    hard_ties.append((int(inn), int(out)))
                    paired_inner.add(int(inn))

        # Non-1-to-1 or equidistant linings: validate every retained soft candidate against orientation & driver role.
        for i in range(n):
            if i in paired_inner or roles[i] == SHELL_OUTER_DRIVER:
                continue
            j = int(best_partner[i])
            if j < 0 or best_dist[i] > t_cap:
                continue
            res = _is_inner_vs_outer(i, j)
            if res is not None and res[0] == i:
                cands = second_candidates.get(i, [(best_dist[i], j)])
                kept = []
                for d, k in cands:
                    if d <= t_cap and roles[k] != SHELL_INNER_FOLLOWER:
                        rk = _is_inner_vs_outer(i, k)
                        if rk is not None and rk[0] == i:
                            kept.append((d, k))
                if not kept:
                    continue
                roles[i] = SHELL_INNER_FOLLOWER
                for _d, k in kept:
                    if roles[k] == SHELL_SINGLE:
                        roles[k] = SHELL_OUTER_DRIVER
                inv_sum = sum(1.0 / max(d, 1e-5) for d, _ in kept)
                for d, k in kept:
                    lining_bridges.append((int(i), int(k), (1.0 / max(d, 1e-5)) / max(inv_sum, 1e-12)))

    # Step 2: Globally inverted single-sided components (ONLY components with zero inner-wall pairings!).
    for members in comps:
        if np.any(roles[members] == SHELL_INNER_FOLLOWER) or np.any(roles[members] == SHELL_OUTER_DRIVER):
            continue
        hv_m = members[hit_valid[members]]
        if len(hv_m) < 3:
            continue
        w_area = np.maximum(v_areas[hv_m], 1e-10)
        vote = float(np.sum(w_area * src_ndot[hv_m]) / np.sum(w_area))
        if vote < -0.45:
            logical_n[members] = -logical_n[members]
            flipped_components += 1

    return {
        "logical_normals": logical_n,
        "shell_roles": roles,
        "hard_ties": hard_ties,
        "lining_bridges": lining_bridges,
        "flipped_components": flipped_components,
        "wall_thickness_m": round(float(wall_thickness), 6),
    }


def build_cross_shell_bridges(*args, **kwargs):
    """Re-exported from ``weight_inpaint_bridges`` for backwards compatibility."""
    from .weight_inpaint_bridges import build_cross_shell_bridges as _impl
    return _impl(*args, **kwargs)
