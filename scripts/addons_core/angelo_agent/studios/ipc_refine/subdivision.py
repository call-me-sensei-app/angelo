# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy temporal fold-curvature indicator & conforming red-green marked-edge subdivision.

Guarantees: oriented 2-manifold triangulation (zero T-junctions), original vertex indices 0..N-1 preserved,
strict IPC min-edge/clearance/f32 guards across start & flat-rest meshes, transitive multi-panel seam
closure, single-hop green-triangle red promotion, and deterministic ranking/tie-breaking.
"""

from collections import deque
import numpy as np

from .clearance import (
    build_tri_aabb_cache, check_candidate_clearance, check_intra_tri_children_clearance,
    invert_affine_3x3, quantize_child_tris_f32_valid, quantize_world_points_f32,
)

_FOLD_DIHEDRAL_FLOOR_RAD = 0.05  # ~2.86 deg physical floor prevents normalizing flat-mesh FP noise to 1.0


def _build_edge_adjacency(tris):
    """Map undirected edge (min, max) -> list of (tri_idx, opposite_vert)."""
    edge_tris = {}
    for ti, (a, b, c) in enumerate(tris):
        ia, ib, ic = int(a), int(b), int(c)
        for u, v, opp in ((ia, ib, ic), (ib, ic, ia), (ic, ia, ib)):
            ek = (u, v) if u < v else (v, u)
            edge_tris.setdefault(ek, []).append((ti, opp))
    return edge_tris


def _dihedral_angles_for_edges(verts, interior_edges):
    """Compute unsigned fold dihedral angles in radians [0, pi] for interior edges."""
    if not interior_edges:
        return np.zeros(0, dtype=np.float64)
    arr = np.asarray(interior_edges, dtype=np.int32)
    pa, pb, pc, pd = verts[arr[:, 0]], verts[arr[:, 1]], verts[arr[:, 2]], verts[arr[:, 3]]
    e = pb - pa
    n1 = np.cross(e, pc - pa)
    n2 = np.cross(pd - pa, e)
    l1 = np.linalg.norm(n1, axis=1)
    l2 = np.linalg.norm(n2, axis=1)
    valid = (l1 > 1e-12) & (l2 > 1e-12)
    cos_t = np.ones(len(arr), dtype=np.float64)
    cos_t[valid] = np.clip(
        np.sum(n1[valid] * n2[valid], axis=1) / (l1[valid] * l2[valid]), -1.0, 1.0,
    )
    return np.arccos(cos_t)


def compute_fold_indicators(frames_pos, tris, *, rest_verts=None, seam_pairs=()):
    """Compute deterministic per-edge fold energy + curvature indicator across solved frames.

    Scores interior edges directly from temporal dihedral fold change/curvature AND propagates
    incident fold energy onto open panel-border edges participating in ``seam_pairs`` so sewn
    garment seams refine cleanly in lockstep with adjacent folds.
    """
    t_arr = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    if len(t_arr) == 0 or not frames_pos:
        return {}
    edge_tris = _build_edge_adjacency(t_arr)
    keys, quads = [], []
    for ek in sorted(edge_tris.keys()):
        inc = edge_tris[ek]
        if len(inc) == 2:
            keys.append(ek)
            quads.append((ek[0], ek[1], inc[0][1], inc[1][1]))
    if not keys:
        return {}

    ref = np.asarray(rest_verts if rest_verts is not None else frames_pos[0], dtype=np.float64).reshape(-1, 3)
    rest_ang = _dihedral_angles_for_edges(ref, quads)
    n_f, n_e = len(frames_pos), len(keys)
    store_dt = np.float32 if (n_f * n_e > 1_000_000) else np.float64
    deltas = np.zeros((n_f, n_e), dtype=store_dt)
    curvs = np.zeros((n_f, n_e), dtype=store_dt)
    for fi, fp in enumerate(frames_pos):
        v = np.asarray(fp, dtype=np.float64).reshape(-1, 3)
        ang = _dihedral_angles_for_edges(v, quads)
        deltas[fi] = np.abs(ang - rest_ang)
        curvs[fi] = ang

    p95_delta = np.percentile(deltas, 95, axis=0)
    p95_curv = np.percentile(curvs, 95, axis=0)
    peak_delta = np.max(deltas, axis=0)

    q_arr = np.asarray(quads, dtype=np.int32)
    elens = np.linalg.norm(ref[q_arr[:, 1]] - ref[q_arr[:, 0]], axis=1)
    d_eff = np.where(p95_delta >= _FOLD_DIHEDRAL_FLOOR_RAD, p95_delta, 0.0)
    c_eff = np.where(p95_curv >= _FOLD_DIHEDRAL_FLOOR_RAD, p95_curv, 0.0)
    p_eff = np.where(peak_delta >= _FOLD_DIHEDRAL_FLOOR_RAD, peak_delta, 0.0)
    d_scale = max(_FOLD_DIHEDRAL_FLOOR_RAD, float(np.max(d_eff)))
    c_scale = max(_FOLD_DIHEDRAL_FLOOR_RAD, float(np.max(c_eff)))
    p_scale = max(_FOLD_DIHEDRAL_FLOOR_RAD, float(np.max(p_eff)))
    raw = (0.55 * (d_eff / d_scale) + 0.25 * (c_eff / c_scale) + 0.20 * (p_eff / p_scale)) * elens
    scores = {ek: round(float(raw[i]), 6) for i, ek in enumerate(keys)}

    # Propagate adjacent fold scores onto open boundary edges belonging to seam_pairs.
    if seam_pairs:
        seam_vs = set()
        for pair in seam_pairs:
            if len(pair) >= 2:
                seam_vs.add(int(pair[0]))
                seam_vs.add(int(pair[1]))
        if seam_vs:
            vert_max = {}
            for ek, sc in scores.items():
                if sc > 0.0:
                    vert_max[ek[0]] = max(vert_max.get(ek[0], 0.0), sc)
                    vert_max[ek[1]] = max(vert_max.get(ek[1], 0.0), sc)
            for ek in sorted(edge_tris.keys()):
                inc = edge_tris[ek]
                if len(inc) != 1 or ek[0] not in seam_vs or ek[1] not in seam_vs:
                    continue
                ti = inc[0][0]
                a, b, c = int(t_arr[ti, 0]), int(t_arr[ti, 1]), int(t_arr[ti, 2])
                nb_sc = 0.0
                for u, v in ((a, b), (b, c), (c, a)):
                    cek = (u, v) if u < v else (v, u)
                    if cek != ek:
                        nb_sc = max(nb_sc, scores.get(cek, 0.0))
                if nb_sc <= 0.0:
                    nb_sc = max(vert_max.get(a, 0.0), vert_max.get(b, 0.0), vert_max.get(c, 0.0))
                if nb_sc > 0.0:
                    scores[ek] = round(float(nb_sc), 6)
    return scores


def _tri_min_angle_score(pa, pb, pc):
    e0, e1, e2 = pb - pa, pc - pb, pa - pc
    l0, l1, l2 = float(np.linalg.norm(e0)), float(np.linalg.norm(e1)), float(np.linalg.norm(e2))
    area2 = float(np.linalg.norm(np.cross(e0, pc - pa)))
    return -1.0 if (l0 < 1e-12 or l1 < 1e-12 or l2 < 1e-12 or area2 < 1e-14) else area2 / max(1e-18, l0 * l1 + l1 * l2 + l2 * l0)


def _child_new_edges_ok(child_tris, n_orig, coords_a, coords_b, min_len):
    """Verify EVERY newly created child edge (touching any midpoint >= n_orig) is >= min_len on BOTH meshes."""
    eps = float(min_len) - 1e-12
    for i0, i1, i2 in child_tris:
        for u, v in ((i0, i1), (i1, i2), (i2, i0)):
            if (u >= n_orig or v >= n_orig) and (float(np.linalg.norm(coords_a[u] - coords_a[v])) < eps or float(np.linalg.norm(coords_b[u] - coords_b[v])) < eps):
                return False
    return True


def _subdivide_tri_template(tri, marked_edges, edge_to_mid, v_start, v_rest=None, min_edge_len_m=0.0):
    """Apply exact 0/1/2/3-edge conforming red-green subdivision preserving outward orientation."""
    a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
    e_ab = (a, b) if a < b else (b, a)
    e_bc = (b, c) if b < c else (c, b)
    e_ca = (c, a) if c < a else (a, c)
    m_ab = edge_to_mid[e_ab] if e_ab in marked_edges else -1
    m_bc = edge_to_mid[e_bc] if e_bc in marked_edges else -1
    m_ca = edge_to_mid[e_ca] if e_ca in marked_edges else -1
    cnt = int(m_ab >= 0) + int(m_bc >= 0) + int(m_ca >= 0)

    if cnt == 0:
        return [(a, b, c)]
    if cnt == 3:
        return [(a, m_ab, m_ca), (m_ab, b, m_bc), (m_ca, m_bc, c), (m_ab, m_bc, m_ca)]
    if cnt == 1:
        if m_ab >= 0:
            return [(a, m_ab, c), (m_ab, b, c)]
        if m_bc >= 0:
            return [(a, b, m_bc), (a, m_bc, c)]
        return [(a, b, m_ca), (m_ca, b, c)]

    # 2 marked edges: rotate triangle so unmarked edge is (v1, v2) and apex is v0.
    if m_bc < 0:
        v0, v1, v2, m01, m20 = a, b, c, m_ab, m_ca
    elif m_ca < 0:
        v0, v1, v2, m01, m20 = b, c, a, m_bc, m_ab
    else:
        v0, v1, v2, m01, m20 = c, a, b, m_ca, m_bc

    opt1 = [(v0, m01, m20), (m01, v1, v2), (m01, v2, m20)]
    opt2 = [(v0, m01, m20), (m01, v1, m20), (m20, v1, v2)]
    q1 = min(_tri_min_angle_score(v_start[m01], v_start[v1], v_start[v2]),
             _tri_min_angle_score(v_start[m01], v_start[v2], v_start[m20]))
    q2 = min(_tri_min_angle_score(v_start[m01], v_start[v1], v_start[m20]),
             _tri_min_angle_score(v_start[m20], v_start[v1], v_start[v2]))

    if min_edge_len_m > 0.0 and v_rest is not None:
        eps = float(min_edge_len_m) - 1e-12
        d1_ok = (float(np.linalg.norm(v_start[m01] - v_start[v2])) >= eps
                 and float(np.linalg.norm(v_rest[m01] - v_rest[v2])) >= eps)
        d2_ok = (float(np.linalg.norm(v_start[m20] - v_start[v1])) >= eps
                 and float(np.linalg.norm(v_rest[m20] - v_rest[v1])) >= eps)
        if d1_ok and not d2_ok:
            return opt1
        if d2_ok and not d1_ok:
            return opt2
    return opt1 if q1 >= q2 else opt2


def _eval_tri_candidate_ok(tri, tri_idx, marked_set, v_start, v_rest, min_len, *, local_from_world=None, world_from_local=None, vert_class=None, closure_set=None, clearance_m=0.0):
    """Evaluate exact child triangles (edges, post-f32 quantization & candidate segs) for a single parent tri."""
    a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
    edges = ((a, b) if a < b else (b, a), (b, c) if b < c else (c, b), (c, a) if c < a else (a, c))
    loc_s, loc_r = np.zeros((6, 3), dtype=np.float64), np.zeros((6, 3), dtype=np.float64)
    loc_s[0], loc_s[1], loc_s[2] = v_start[a], v_start[b], v_start[c]
    loc_r[0], loc_r[1], loc_r[2] = v_rest[a], v_rest[b], v_rest[c]
    loc_marked, loc_e2m, local_pairs, orig_ids = set(), {}, ((0, 1), (1, 2), (0, 2)), (a, b, c)
    for k, ek in enumerate(edges):
        if ek in marked_set:
            u_l, v_l = local_pairs[k]
            loc_ek, mid_idx = ((u_l, v_l) if u_l < v_l else (v_l, u_l)), 3 + k
            loc_s[mid_idx], loc_r[mid_idx] = 0.5 * (loc_s[u_l] + loc_s[v_l]), 0.5 * (loc_r[u_l] + loc_r[v_l])
            loc_marked.add(loc_ek); loc_e2m[loc_ek] = mid_idx
    if not loc_marked:
        return True, "", ()
    sub_ts = _subdivide_tri_template((0, 1, 2), loc_marked, loc_e2m, loc_s, loc_r, min_len)
    if not _child_new_edges_ok(sub_ts, 3, loc_s, loc_r, min_len):
        return False, "min_edge", ()
    par_n = np.cross(loc_s[1] - loc_s[0], loc_s[2] - loc_s[0])
    if (not quantize_child_tris_f32_valid(sub_ts, loc_s, parent_normal=par_n, local_from_world=local_from_world)
            or not quantize_child_tris_f32_valid(sub_ts, loc_r, parent_normal=np.cross(loc_r[1] - loc_r[0], loc_r[2] - loc_r[0]), local_from_world=None)):
        return False, "f32", ()
    loc_s_q = quantize_world_points_f32(loc_s, local_from_world=local_from_world, world_from_local=world_from_local)
    if not _child_new_edges_ok(sub_ts, 3, loc_s_q, loc_r.astype(np.float32).astype(np.float64), min_len):
        return False, "f32", ()
    if clearance_m > 1e-9 and not check_intra_tri_children_clearance(sub_ts, loc_s_q, clearance_m):
        return False, "clearance", ()
    new_segs, seen_s, skip_t, vc = [], set(), frozenset((int(tri_idx),)), (vert_class or {})
    for i0, i1, i2 in sub_ts:
        for u, w in ((i0, i1), (i1, i2), (i2, i0)):
            if u < 3 and w < 3: continue
            sk = (u, w) if u < w else (w, u)
            if sk in seen_s: continue
            seen_s.add(sk)
            skip_v, skip_e = set(), set()
            for idx_p in (u, w):
                if idx_p < 3:
                    ov = orig_ids[idx_p]
                    skip_v.add(ov)
                    if ov in vc: skip_v.update(vc[ov])
                else:
                    ek_m = edges[idx_p - 3]
                    skip_e.add(ek_m)
                    ca, cb = vc.get(ek_m[0]), vc.get(ek_m[1])
                    if ca and cb and closure_set:
                        for ce2 in closure_set:
                            if (ce2[0] in ca and ce2[1] in cb) or (ce2[0] in cb and ce2[1] in ca): skip_e.add(ce2)
            new_segs.append((loc_s_q[u], loc_s_q[w], skip_v, skip_t, skip_e))
    return True, "ok", new_segs


def _build_transitive_vert_classes(seam_pairs):
    """Build full transitive vertex equivalence classes across multi-panel seam chains."""
    adj = {}
    for pair in (seam_pairs or ()):
        if len(pair) < 2:
            continue
        ia, ib = int(pair[0]), int(pair[1])
        if ia == ib:
            continue
        adj.setdefault(ia, set()).add(ib)
        adj.setdefault(ib, set()).add(ia)
    vert_class = {}
    for v in adj:
        if v in vert_class:
            continue
        comp = set()
        q = deque([v])
        while q:
            cur = q.popleft()
            if cur in comp:
                continue
            comp.add(cur)
            for nb in adj.get(cur, ()):
                if nb not in comp:
                    q.append(nb)
        frozen = frozenset(comp)
        for u in comp:
            vert_class[u] = frozen
    return vert_class


def _compute_new_seam_pairs(seam_pairs, edge_to_mid):
    """Emit deduplicated midpoint seam pairs for every pair of mated split edges."""
    if not seam_pairs or not edge_to_mid:
        return []
    vert_mates = {}
    for pair in seam_pairs:
        if len(pair) < 2:
            continue
        ia, ib = int(pair[0]), int(pair[1])
        if ia != ib:
            vert_mates.setdefault(ia, set()).add(ib)
            vert_mates.setdefault(ib, set()).add(ia)
    out = set()
    for (u, v), m_uv in edge_to_mid.items():
        mu = vert_mates.get(u, ())
        mv = vert_mates.get(v, ())
        if not mu or not mv:
            continue
        for xu in mu:
            for xv in mv:
                if xu == xv:
                    continue
                ek2 = (xu, xv) if xu < xv else (xv, xu)
                if ek2 != (u, v) and ek2 in edge_to_mid:
                    m2 = edge_to_mid[ek2]
                    if m_uv != m2:
                        out.add((m_uv, m2) if m_uv < m2 else (m2, m_uv))
    return sorted(out)


def subdivide_conforming_red_green(
    verts, tris, edge_scores, *, rest_verts=None, max_tris=None, min_edge_len_m=0.0035,
    seam_pairs=(), clearance_m=None, collider_tris_world=None, local_from_world=None, green_parent_tris=None,
):
    """Perform budget-capped conforming red-green subdivision preserving original vertex indices & IPC clearance."""
    v_start = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    v_rest = np.asarray(rest_verts if rest_verts is not None else v_start, dtype=np.float64).reshape(-1, 3)
    t_arr = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    n_v0, n_t0 = len(v_start), len(t_arr)
    cap_tris = int(max_tris) if max_tris is not None else int(n_t0 * 2)
    if n_t0 == 0 or cap_tris <= n_t0 or not edge_scores:
        return {
            "refined": False, "reason": "no_budget_or_scores",
            "verts": v_start.copy(), "rest_verts": v_rest.copy(), "tris": t_arr.copy(),
            "midpoints": [], "parent_tri": np.arange(n_t0, dtype=np.int32), "green_tris": [],
            "new_seam_pairs": [], "edges_split": 0, "skipped_min_edge": 0, "skipped_clearance": 0, "skipped_f32": 0,
        }

    vert_class = _build_transitive_vert_classes(seam_pairs)
    edge_tris = _build_edge_adjacency(t_arr)
    all_edges = set(edge_tris.keys())
    min_len = max(0.0, float(min_edge_len_m))
    eff_clear = float(clearance_m) if clearance_m is not None else (min_len / 2.3 if min_len > 0.0 else 0.0)
    cloth_cache = build_tri_aabb_cache(v_start, t_arr) if eff_clear > 1e-9 else None
    col_cache = None
    if eff_clear > 1e-9 and collider_tris_world is not None:
        cv_raw, ct_raw = collider_tris_world
        if len(ct_raw) > 0:
            col_cache = build_tri_aabb_cache(cv_raw, ct_raw)
    green_set = set(int(x) for x in (green_parent_tris or ()))
    wfl = invert_affine_3x3(local_from_world)

    def _edge_halves_ok(ek):
        la = float(np.linalg.norm(v_start[ek[1]] - v_start[ek[0]]))
        lr = float(np.linalg.norm(v_rest[ek[1]] - v_rest[ek[0]]))
        return (la >= 2.0 * min_len - 1e-12) and (lr >= 2.0 * min_len - 1e-12)

    def _transitive_seam_closure(ek, *, promote_green=True):
        def _seam_close(seeds):
            res, seen, q = [], set(), deque(seeds)
            while q:
                cur = q.popleft()
                if cur in seen:
                    continue
                seen.add(cur)
                res.append(cur)
                ca, cb = vert_class.get(cur[0]), vert_class.get(cur[1])
                if not ca or not cb:
                    continue
                for xa in ca:
                    for xb in cb:
                        if xa == xb:
                            continue
                        cand = (xa, xb) if xa < xb else (xb, xa)
                        if cand in all_edges and cand not in seen:
                            q.append(cand)
            return res

        base = _seam_close([ek])
        if not (promote_green and green_set):
            return base
        # Single-hop promotion: upgrade ONLY directly incident green triangles to 1-to-4 red splits
        # (never recursively wave-flood across neighboring green triangles!).
        extra = list(base)
        seen_e = set(base)
        for cur in base:
            for ti, _opp in edge_tris.get(cur, ()):
                if ti in green_set:
                    ia, ib, ic = int(t_arr[ti, 0]), int(t_arr[ti, 1]), int(t_arr[ti, 2])
                    for u, v in ((ia, ib), (ib, ic), (ic, ia)):
                        tek = (u, v) if u < v else (v, u)
                        if tek not in seen_e and tek in all_edges:
                            seen_e.add(tek)
                            extra.append(tek)
        return _seam_close(extra) if len(extra) > len(base) else base

    ranked = sorted(
        ((score, ek) for ek, score in edge_scores.items() if ek in all_edges and score > 0.0),
        key=lambda item: (-item[0], item[1][0], item[1][1]),
    )

    marked = set()
    tri_mark_cnt = np.zeros(n_t0, dtype=np.int32)
    cur_tri_est, skipped_min, skipped_clear, skipped_f32 = n_t0, 0, 0, 0

    def _touched_delta(cl):
        td = {}
        for ce in cl:
            for ti, _opp in edge_tris.get(ce, ()):
                td[ti] = td.get(ti, 0) + 1
        return td, sum(min(3, int(tri_mark_cnt[ti]) + add_m) - int(tri_mark_cnt[ti]) for ti, add_m in td.items())

    for _score, ek in ranked:
        if ek in marked:
            continue
        closure = [ce for ce in _transitive_seam_closure(ek, promote_green=True) if ce not in marked]
        if not closure:
            continue
        touched, delta_t = _touched_delta(closure)
        if green_set and cur_tri_est + delta_t > cap_tris:
            closure = [ce for ce in _transitive_seam_closure(ek, promote_green=False) if ce not in marked]
            touched, delta_t = _touched_delta(closure)
        if not closure or cur_tri_est + delta_t > cap_tris:
            continue
        if not all(_edge_halves_ok(e) for e in closure):
            skipped_min += 1
            continue
        # O(|closure|) in-place speculative mark with instant rollback on rejection!
        marked.update(closure)
        ok_cand, fail_why, cand_segs = True, "ok", []
        for ti in touched:
            t_ok, t_why, t_segs = _eval_tri_candidate_ok(
                t_arr[ti], ti, marked, v_start, v_rest, min_len,
                local_from_world=local_from_world, world_from_local=wfl, vert_class=vert_class, closure_set=closure, clearance_m=eff_clear,
            )
            if not t_ok:
                ok_cand, fail_why = False, t_why; break
            if eff_clear > 1e-9: cand_segs.extend(t_segs)
        if ok_cand and eff_clear > 1e-9:
            cand_pts = []
            for ce in closure:
                q_mid = quantize_world_points_f32(
                    (0.5 * (v_start[ce[0]] + v_start[ce[1]])).reshape(1, 3),
                    local_from_world=local_from_world, world_from_local=wfl,
                )[0]
                pt_skip_t = {ti for ti, _ in edge_tris.get(ce, ())}
                ca, cb = vert_class.get(ce[0]), vert_class.get(ce[1])
                if ca and cb:
                    for ce2 in closure:
                        if ce2 != ce and ((ce2[0] in ca and ce2[1] in cb) or (ce2[0] in cb and ce2[1] in ca)):
                            pt_skip_t.update(ti for ti, _ in edge_tris.get(ce2, ()))
                cand_pts.append((q_mid, pt_skip_t))
            if not check_candidate_clearance(
                cand_pts, cand_segs, cloth_cache=cloth_cache, min_clearance_m=eff_clear, collider_cache=col_cache,
            ):
                ok_cand, fail_why = False, "clearance"
        if not ok_cand:
            for ce in closure:
                marked.remove(ce)
            if fail_why == "clearance": skipped_clear += 1
            elif fail_why == "f32": skipped_f32 += 1
            else: skipped_min += 1
            continue
        for ti, add_m in touched.items():
            tri_mark_cnt[ti] = min(3, int(tri_mark_cnt[ti]) + add_m)
        cur_tri_est += delta_t
        if cur_tri_est >= cap_tris:
            break

    if not marked:
        return {
            "refined": False, "reason": "all_edges_blocked_by_min_edge_or_budget",
            "verts": v_start.copy(), "rest_verts": v_rest.copy(), "tris": t_arr.copy(),
            "midpoints": [], "parent_tri": np.arange(n_t0, dtype=np.int32), "green_tris": [],
            "new_seam_pairs": [], "edges_split": 0, "skipped_min_edge": skipped_min,
            "skipped_clearance": skipped_clear, "skipped_f32": skipped_f32,
        }

    sorted_marked = sorted(marked)
    edge_to_mid, mid_start, mid_rest, midpoints = {}, [], [], []
    for offset, ek in enumerate(sorted_marked):
        new_vi = n_v0 + offset
        edge_to_mid[ek] = new_vi
        mid_start.append(0.5 * (v_start[ek[0]] + v_start[ek[1]]))
        mid_rest.append(0.5 * (v_rest[ek[0]] + v_rest[ek[1]]))
        midpoints.append((new_vi, ek[0], ek[1]))

    new_v_start = np.vstack([v_start, np.asarray(mid_start, dtype=np.float64)])
    new_v_rest = np.vstack([v_rest, np.asarray(mid_rest, dtype=np.float64)])

    new_tris, parent_tri, green_tris = [], [], []
    for ti in range(n_t0):
        sub_ts = _subdivide_tri_template(t_arr[ti], marked, edge_to_mid, new_v_start, new_v_rest, min_len)
        is_green = (len(sub_ts) in (2, 3))
        for st in sub_ts:
            if is_green:
                green_tris.append(len(new_tris))
            new_tris.append(st)
            parent_tri.append(ti)

    new_t_arr = np.asarray(new_tris, dtype=np.int32)
    return {
        "refined": True, "reason": "ok",
        "verts": new_v_start, "rest_verts": new_v_rest, "tris": new_t_arr,
        "midpoints": midpoints, "parent_tri": np.asarray(parent_tri, dtype=np.int32),
        "green_tris": green_tris,
        "new_seam_pairs": _compute_new_seam_pairs(seam_pairs, edge_to_mid),
        "edges_split": len(sorted_marked), "skipped_min_edge": skipped_min,
        "skipped_clearance": skipped_clear, "skipped_f32": skipped_f32,
        "orig_verts": n_v0, "orig_tris": n_t0, "new_verts": len(new_v_start), "new_tris": len(new_t_arr),
    }
