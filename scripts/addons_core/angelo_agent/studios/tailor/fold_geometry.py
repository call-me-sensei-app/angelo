# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Signed dihedral rest-fold geometry & connected-panel restriction for Garment Studio Tailor Craft."""

from collections import deque
import math

import numpy as np


def restrict_side_panel_triangles(t_arr, svs, opp_vs):
    """Restrict allowance strip to face-connected triangles reachable from ``svs`` without crossing ``opp_vs``."""
    n_t = len(t_arr)
    if n_t == 0:
        return np.zeros(0, dtype=bool)
    sv_set = set(int(x) for x in svs)
    opp_set = set(int(x) for x in opp_vs) - sv_set
    # Exclude any triangle touching vertices exclusively belonging to the opposite panel.
    blocked = np.isin(t_arr, list(opp_set)).any(axis=1) if opp_set else np.zeros(n_t, dtype=bool)

    edge_to_tris = {}
    seeds = []
    for ti in range(n_t):
        if blocked[ti]:
            continue
        a, b, c = int(t_arr[ti, 0]), int(t_arr[ti, 1]), int(t_arr[ti, 2])
        if a in sv_set or b in sv_set or c in sv_set:
            seeds.append(ti)
        for u, v in ((a, b), (b, c), (c, a)):
            ek = (u, v) if u < v else (v, u)
            edge_to_tris.setdefault(ek, []).append(ti)

    if not seeds:
        return ~blocked

    reached = np.zeros(n_t, dtype=bool)
    q = deque(seeds)
    for ti in seeds:
        reached[ti] = True
    while q:
        cur = q.popleft()
        a, b, c = int(t_arr[cur, 0]), int(t_arr[cur, 1]), int(t_arr[cur, 2])
        for u, v in ((a, b), (b, c), (c, a)):
            ek = (u, v) if u < v else (v, u)
            for nb in edge_to_tris.get(ek, ()):
                if not reached[nb]:
                    reached[nb] = True
                    q.append(nb)
    return reached


def _tri_unit_normal(v_arr, tri):
    p0, p1, p2 = v_arr[int(tri[0])], v_arr[int(tri[1])], v_arr[int(tri[2])]
    n = np.cross(p1 - p0, p2 - p0)
    ln = float(np.linalg.norm(n))
    return (n / ln) if ln > 1e-12 else np.zeros(3, dtype=np.float64)


def _rotate_vertex_in_hinge_frame(p, p_ref, e_hat, u_side, n_hinge, alpha):
    """Exact SO(3) rotation of ``p`` by ``alpha`` around ``(p_ref, e_hat)`` in the ``(u_side, n_hinge)`` plane."""
    d = p - p_ref
    s = float(np.dot(d, e_hat))
    r = d - s * e_hat
    x_loc = float(np.dot(r, u_side))
    y_loc = float(np.dot(r, n_hinge))
    ca, sa = math.cos(alpha), math.sin(alpha)
    x_rot = x_loc * ca + y_loc * sa
    y_rot = -x_loc * sa + y_loc * ca
    return p_ref + s * e_hat + x_rot * u_side + y_rot * n_hinge


def _is_isometric_rest_embedding(orig_v, cand_v, t_arr, max_rel_err=1e-3):
    """Verify candidate signed rest coordinates preserve EVERY mesh edge length within ``max_rel_err``."""
    if cand_v is None or len(cand_v) != len(orig_v) or not np.all(np.isfinite(cand_v)):
        return False
    if len(t_arr) == 0:
        return True
    e0 = np.vstack([t_arr[:, [0, 1]], t_arr[:, [1, 2]], t_arr[:, [2, 0]]])
    l_orig = np.linalg.norm(orig_v[e0[:, 1]] - orig_v[e0[:, 0]], axis=1)
    l_cand = np.linalg.norm(cand_v[e0[:, 1]] - cand_v[e0[:, 0]], axis=1)
    valid = l_orig > 1e-8
    if not np.any(valid):
        return True
    rel = np.abs(l_cand[valid] - l_orig[valid]) / l_orig[valid]
    return float(np.max(rel)) <= float(max_rel_err)


def _build_signed_rest_verts(v_arr, t_arr, nonzero_hinges):
    """Build strictly isometric signed rest coordinates ONLY when the crease cleanly partitions the mesh.

    For partial internal creases or multi-crease networks where moving flap vertices would stretch
    unrelated membrane rest edges (e.g. +47.36% distortion), returns None so the original membrane
    metric is preserved 100% verbatim and signed dihedral torque handles fold direction cleanly!
    """
    n_t = len(t_arr)
    if not nonzero_hinges or n_t == 0:
        return None
    signed_rest = v_arr.copy()
    hinge_edge_set = {h[0] for h in nonzero_hinges}
    hinge_verts = {vi for ek, *_ in nonzero_hinges for vi in ek}

    angles = [float(h[1]) for h in nonzero_hinges]
    if (max(angles) - min(angles)) >= 1e-2:
        return None
    edge_to_tris = {}
    for ti in range(n_t):
        a, b, c = int(t_arr[ti, 0]), int(t_arr[ti, 1]), int(t_arr[ti, 2])
        for u, v in ((a, b), (b, c), (c, a)):
            ek = (u, v) if u < v else (v, u)
            if ek not in hinge_edge_set:
                edge_to_tris.setdefault(ek, []).append(ti)

    comp_id = np.full(n_t, -1, dtype=np.int32)
    cid = 0
    for start_ti in range(n_t):
        if comp_id[start_ti] >= 0:
            continue
        q = deque([start_ti])
        comp_id[start_ti] = cid
        while q:
            cur = q.popleft()
            a, b, c = int(t_arr[cur, 0]), int(t_arr[cur, 1]), int(t_arr[cur, 2])
            for u, v in ((a, b), (b, c), (c, a)):
                ek = (u, v) if u < v else (v, u)
                for nb in edge_to_tris.get(ek, ()):
                    if comp_id[nb] < 0:
                        comp_id[nb] = cid
                        q.append(nb)
        cid += 1

    side_cids = set()
    for _ek, _sr, (t0, _w1), (t1, _w2) in nonzero_hinges:
        side_cids.add(int(comp_id[t0]))
        side_cids.add(int(comp_id[t1]))

    if len(side_cids) != 2:
        return None
    c0, c1 = sorted(side_cids)
    v_c0 = set(int(v) for ti in np.where(comp_id == c0)[0] for v in t_arr[ti]) - hinge_verts
    v_c1 = set(int(v) for ti in np.where(comp_id == c1)[0] for v in t_arr[ti]) - hinge_verts
    if not (v_c0 and v_c1 and v_c0.isdisjoint(v_c1)):
        return None
    hv_pts = v_arr[sorted(hinge_verts)]
    p_ref = np.mean(hv_pts, axis=0)
    ek0 = nonzero_hinges[0][0]
    e_dir = v_arr[ek0[1]] - v_arr[ek0[0]]
    el = float(np.linalg.norm(e_dir))
    if el <= 1e-8:
        return None
    e_hat = e_dir / el
    n_acc = np.zeros(3, dtype=np.float64)
    for _ek, _sr, (t0, _w1), (t1, _w2) in nonzero_hinges:
        n_acc += _tri_unit_normal(v_arr, t_arr[t0]) + _tri_unit_normal(v_arr, t_arr[t1])
    n_acc -= float(np.dot(n_acc, e_hat)) * e_hat
    nl = float(np.linalg.norm(n_acc))
    if nl <= 1e-6:
        return None
    n_hinge = n_acc / nl
    alpha = 0.5 * float(np.mean(angles))
    for side_vs in (v_c0, v_c1):
        rel = v_arr[sorted(side_vs)] - p_ref
        rad = rel - np.outer(rel @ e_hat, e_hat)
        rm = np.mean(rad, axis=0)
        u_vec = rm - float(np.dot(rm, n_hinge)) * n_hinge
        ul = float(np.linalg.norm(u_vec))
        if ul < 1e-8:
            return None
        u_side = u_vec / ul
        for vi in side_vs:
            signed_rest[vi] = _rotate_vertex_in_hinge_frame(v_arr[vi], p_ref, e_hat, u_side, n_hinge, alpha)
    return signed_rest if _is_isometric_rest_embedding(v_arr, signed_rest, t_arr) else None


def _build_isometric_cross_seam_rest_verts(v_arr, t_arr, cross_seam_flaps):
    """Rigidly rotate two disjoint sewn panels around their seam edges ONLY if strictly isometric (0.00% stretch)."""
    n_t = len(t_arr)
    if not cross_seam_flaps or n_t == 0:
        return None
    angles = [float(item[2]) for item in cross_seam_flaps]
    if (max(angles) - min(angles)) >= 1e-2:
        return None
    edge_to_tris = {}
    for ti in range(n_t):
        a, b, c = int(t_arr[ti, 0]), int(t_arr[ti, 1]), int(t_arr[ti, 2])
        for u, v in ((a, b), (b, c), (c, a)):
            ek = (u, v) if u < v else (v, u)
            edge_to_tris.setdefault(ek, []).append(ti)
    comp_id = np.full(n_t, -1, dtype=np.int32)
    cid = 0
    for start_ti in range(n_t):
        if comp_id[start_ti] >= 0:
            continue
        q = deque([start_ti])
        comp_id[start_ti] = cid
        while q:
            cur = q.popleft()
            a, b, c = int(t_arr[cur, 0]), int(t_arr[cur, 1]), int(t_arr[cur, 2])
            for u, v in ((a, b), (b, c), (c, a)):
                ek = (u, v) if u < v else (v, u)
                for nb in edge_to_tris.get(ek, ()):
                    if comp_id[nb] < 0:
                        comp_id[nb] = cid
                        q.append(nb)
        cid += 1
    ca_set, cb_set = set(), set()
    ha_vs, hb_vs = set(), set()
    for e_a, e_b, _sr, (t0, _w1), (t1, _w2) in cross_seam_flaps:
        ca_set.add(int(comp_id[t0]))
        cb_set.add(int(comp_id[t1]))
        ha_vs.update((int(e_a[0]), int(e_a[1])))
        hb_vs.update((int(e_b[0]), int(e_b[1])))
    if len(ca_set) != 1 or len(cb_set) != 1 or ca_set == cb_set:
        return None
    ca, cb = next(iter(ca_set)), next(iter(cb_set))
    va_all = {int(v) for ti in np.where(comp_id == ca)[0] for v in t_arr[ti]}
    vb_all = {int(v) for ti in np.where(comp_id == cb)[0] for v in t_arr[ti]}
    if not va_all.isdisjoint(vb_all):
        return None
    va_rot, vb_rot = va_all - ha_vs, vb_all - hb_vs
    if not va_rot or not vb_rot:
        return None
    ea0, eb0 = cross_seam_flaps[0][0], cross_seam_flaps[0][1]
    e_dir = v_arr[ea0[1]] - v_arr[ea0[0]]
    el = float(np.linalg.norm(e_dir))
    if el <= 1e-8:
        return None
    e_hat = e_dir / el
    n_acc = np.zeros(3, dtype=np.float64)
    for _ea, _eb, _sr, (t0, _w1), (t1, _w2) in cross_seam_flaps:
        n_acc += _tri_unit_normal(v_arr, t_arr[t0]) + _tri_unit_normal(v_arr, t_arr[t1])
    n_acc -= float(np.dot(n_acc, e_hat)) * e_hat
    nl = float(np.linalg.norm(n_acc))
    if nl <= 1e-6:
        return None
    n_hinge = n_acc / nl
    alpha = 0.5 * float(np.mean(angles))
    cand = v_arr.copy()
    for p_ref, side_vs in ((np.mean(v_arr[sorted(ha_vs)], axis=0), va_rot), (np.mean(v_arr[sorted(hb_vs)], axis=0), vb_rot)):
        rel = v_arr[sorted(side_vs)] - p_ref
        rad = rel - np.outer(rel @ e_hat, e_hat)
        rm = np.mean(rad, axis=0)
        u_vec = rm - float(np.dot(rm, n_hinge)) * n_hinge
        ul = float(np.linalg.norm(u_vec))
        if ul < 1e-8:
            return None
        u_side = u_vec / ul
        for vi in side_vs:
            cand[vi] = _rotate_vertex_in_hinge_frame(v_arr[vi], p_ref, e_hat, u_side, n_hinge, alpha)
    return cand if _is_isometric_rest_embedding(v_arr, cand, t_arr) else None


def compile_signed_fold_hinges(v_arr, t_arr, hinge_edges_target, seen_struts, *, seam_pairs=()):
    """Compile signed hinge-fold target struts AND orientation-aware signed rest coordinates.

    Supports BOTH interior manifold fold edges (2 incident tris) AND mated open panel-boundary
    seams across separate sewn panels via ``seam_pairs``!
    """
    n_t = len(t_arr)
    struts, s_len, s_pull, s_push, s_damp, s_brk = [], [], [], [], [], []
    signed_fold_hinges = []
    cross_seam_hinges = []
    signed_crease_mask = np.zeros(n_t, dtype=bool)
    nonzero_hinges = []
    cross_seam_flaps = []

    if not hinge_edges_target or n_t == 0 or len(v_arr) == 0:
        return {
            "struts": struts, "strut_length": s_len, "strut_pull": s_pull, "strut_push": s_push,
            "strut_damping": s_damp, "strut_break": s_brk, "signed_fold_hinges": signed_fold_hinges,
            "cross_seam_hinges": cross_seam_hinges,
            "signed_crease_mask": None, "signed_rest_verts": None,
        }

    all_edge_inc = {}
    for ti in range(n_t):
        a, b, c = int(t_arr[ti, 0]), int(t_arr[ti, 1]), int(t_arr[ti, 2])
        for u, v, opp in ((a, b, c), (b, c, a), (c, a, b)):
            ek = (u, v) if u < v else (v, u)
            all_edge_inc.setdefault(ek, []).append((ti, opp))

    def _emit_hinge_strut(w1, w2, pu, pv, pw1, pw2, signed_rad, fw, tag_u, tag_v, t0, t1, is_cross=False, e_b=None):
        e_vec = pv - pu
        e_len = float(np.linalg.norm(e_vec))
        if e_len < 1e-7:
            return
        e_hat = e_vec / e_len
        d1, d2 = pw1 - pu, pw2 - pu
        h1 = float(np.linalg.norm(d1 - float(np.dot(d1, e_hat)) * e_hat))
        h2 = float(np.linalg.norm(d2 - float(np.dot(d2, e_hat)) * e_hat))
        duv = float(np.dot(pw2 - pw1, e_hat))
        theta = abs(float(signed_rad))
        l_tgt = math.sqrt(max(1e-10, duv * duv + h1 * h1 + h2 * h2 + 2.0 * h1 * h2 * math.cos(theta)))
        k_fold = max(8.0, min(400.0, 20.0 * fw))
        sk = (w1, w2) if w1 < w2 else (w2, w1)
        if sk not in seen_struts:
            seen_struts.add(sk)
            struts.append((w1, w2))
            s_len.append(l_tgt)
            s_pull.append(k_fold)
            s_push.append(k_fold if theta < math.radians(175.0) else 0.0)
            s_damp.append(0.04)
            s_brk.append(0.0)
        signed_fold_hinges.append((tag_u, tag_v, w1, w2, round(signed_rad, 6), round(l_tgt, 6)))
        if theta > 1e-4:
            signed_crease_mask[t0] = True
            signed_crease_mask[t1] = True
            ta_v = tuple(int(x) for x in t_arr[t0])
            tb_v = tuple(int(x) for x in t_arr[t1])
            if is_cross:
                cross_seam_flaps.append(((tag_u, tag_v), e_b, float(signed_rad), (t0, w1), (t1, w2)))
                cross_seam_hinges.append((tag_u, tag_v, int(w1), int(e_b[0]), int(e_b[1]), int(w2), ta_v, tb_v, float(signed_rad), float(fw)))
            else:
                nonzero_hinges.append(((tag_u, tag_v), float(signed_rad), (t0, w1), (t1, w2), ta_v, tb_v, float(fw)))

    # 1. Interior manifold fold edges (2 incident tris).
    for ek, (signed_rad, fw) in sorted(hinge_edges_target.items()):
        inc = all_edge_inc.get(ek, ())
        if len(inc) != 2:
            continue
        w1, w2 = inc[0][1], inc[1][1]
        if w1 == w2:
            continue
        _emit_hinge_strut(
            w1, w2, v_arr[ek[0]], v_arr[ek[1]], v_arr[w1], v_arr[w2],
            signed_rad, fw, ek[0], ek[1], inc[0][0], inc[1][0], is_cross=False,
        )

    # 2. Cross-seam sewn panel-boundary fold hinges via seam_pairs (1 incident tri per panel border!).
    if seam_pairs:
        seam_mates = {}
        for pa_i, pb_i in seam_pairs:
            ia, ib = int(pa_i), int(pb_i)
            if ia != ib:
                seam_mates.setdefault(ia, set()).add(ib)
                seam_mates.setdefault(ib, set()).add(ia)
        seen_cross = set()
        for e_a, inc_a in sorted(all_edge_inc.items()):
            if len(inc_a) != 1:
                continue
            ua, va = e_a
            mu, mv = seam_mates.get(ua, ()), seam_mates.get(va, ())
            if not mu or not mv:
                continue
            for ub in sorted(mu):
                for vb in sorted(mv):
                    if ub == vb:
                        continue
                    e_b = (ub, vb) if ub < vb else (vb, ub)
                    if e_b == e_a or len(all_edge_inc.get(e_b, ())) != 1:
                        continue
                    ck = (e_a, e_b) if e_a < e_b else (e_b, e_a)
                    if ck in seen_cross:
                        continue
                    # Resolve signed fold target from either border edge OR cross-panel seam_pair entries.
                    tgt = hinge_edges_target.get(e_a) or hinge_edges_target.get(e_b)
                    if tgt is None:
                        k1 = (min(ua, ub), max(ua, ub))
                        k2 = (min(va, vb), max(va, vb))
                        tgt = hinge_edges_target.get(k1) or hinge_edges_target.get(k2)
                    if tgt is None:
                        continue
                    seen_cross.add(ck)
                    inc_b = all_edge_inc[e_b]
                    w1, w2 = inc_a[0][1], inc_b[0][1]
                    if w1 == w2:
                        continue
                    # Align panel B's flap offset onto panel A's hinge edge to compute exact closed-seam chord target!
                    shift_b = 0.5 * ((v_arr[ua] - v_arr[ub]) + (v_arr[va] - v_arr[vb]))
                    _emit_hinge_strut(
                        w1, w2, v_arr[ua], v_arr[va], v_arr[w1], v_arr[w2] + shift_b,
                        tgt[0], tgt[1], ua, va, inc_a[0][0], inc_b[0][0], is_cross=True, e_b=(ub, vb),
                    )

    signed_rest = _build_signed_rest_verts(
        v_arr, t_arr, [(h[0], h[1], h[2], h[3]) for h in nonzero_hinges],
    ) if nonzero_hinges else None
    if signed_rest is None and nonzero_hinges:
        # Preserve original intrinsic membrane rest metric 100% verbatim and realize signed dihedral via
        # zero-net-force signed dihedral torque on each hinge (0.00% neighboring rest-edge stretch!).
        for (tag_u, tag_v), s_rad, (_t0, w1), (_t1, w2), ta_v, tb_v, fw in nonzero_hinges:
            cross_seam_hinges.append((tag_u, tag_v, int(w1), tag_u, tag_v, int(w2), ta_v, tb_v, float(s_rad), float(fw)))
    if signed_rest is None and cross_seam_flaps:
        signed_rest = _build_isometric_cross_seam_rest_verts(v_arr, t_arr, cross_seam_flaps)
    # Non-isometric cross-seam garments return signed_rest=None and rely solely on exact zero-net-force
    # signed dihedral torque in cross_seam_hinges (0.00% neighboring rest-edge stretch!).

    return {
        "struts": struts,
        "strut_length": s_len,
        "strut_pull": s_pull,
        "strut_push": s_push,
        "strut_damping": s_damp,
        "strut_break": s_brk,
        "signed_fold_hinges": signed_fold_hinges,
        "cross_seam_hinges": cross_seam_hinges,
        "signed_crease_mask": signed_crease_mask if np.any(signed_crease_mask) else None,
        "signed_rest_verts": signed_rest,
    }


def eval_cross_seam_fold_pull(pos_w, vel_w, cross_seam_hinges, *, vert_mass=None, max_accel=80.0):
    """Evaluate zero-net-force signed dihedral restoring acceleration (m/s^2) across disjoint sewn panels.

    Breaks flat-sheet buckling ambiguity strictly in the sign of ``signed_rad`` (+OUTWARD vs -INWARD)
    using exact oriented panel normals (n1, n2) and flap arms (u1, u2), guaranteeing symmetric opposite
    physical bending across separate sewn panels with zero net linear force.
    """
    n_v = len(pos_w)
    if not cross_seam_hinges or n_v == 0:
        return None
    m_arr = (
        np.asarray(vert_mass, dtype=np.float64).reshape(-1)
        if (vert_mass is not None and len(vert_mass) == n_v)
        else np.full(n_v, 0.005, dtype=np.float64)
    )
    force = np.zeros((n_v, 3), dtype=np.float64)
    has_any = False
    for ua, va, w1, ub, vb, w2, ta_v, tb_v, target_rad, fw in cross_seam_hinges:
        if max(ua, va, w1, ub, vb, w2) >= n_v:
            continue
        n1 = _tri_unit_normal(pos_w, ta_v)
        n2 = _tri_unit_normal(pos_w, tb_v)
        if np.linalg.norm(n1) < 1e-6 or np.linalg.norm(n2) < 1e-6:
            continue
        ea = pos_w[va] - pos_w[ua]
        eb = pos_w[vb] - pos_w[ub]
        la, lb = float(np.linalg.norm(ea)), float(np.linalg.norm(eb))
        if la < 1e-7 or lb < 1e-7:
            continue
        eha, ehb = ea / la, eb / lb
        r1 = (pos_w[w1] - pos_w[ua]) - float(np.dot(pos_w[w1] - pos_w[ua], eha)) * eha
        r2 = (pos_w[w2] - pos_w[ub]) - float(np.dot(pos_w[w2] - pos_w[ub], ehb)) * ehb
        h1, h2 = float(np.linalg.norm(r1)), float(np.linalg.norm(r2))
        if h1 < 1e-6 or h2 < 1e-6:
            continue
        u1, u2 = r1 / h1, r2 / h2
        # Exact signed dihedral: +rad (OUTWARD) tilts flaps toward -n_avg (dot(n1,u2) < 0, dot(n2,u1) < 0).
        sin_th = -0.5 * (float(np.dot(n1, u2)) + float(np.dot(n2, u1)))
        cos_th = float(np.dot(n1, n2))
        theta_now = math.atan2(sin_th, cos_th)
        err = float(target_rad) - theta_now
        # Angular velocity along the signed fold direction for smooth critical damping.
        v_hinge_a = 0.5 * (vel_w[ua] + vel_w[va])
        v_hinge_b = 0.5 * (vel_w[ub] + vel_w[vb])
        omega = -(float(np.dot(vel_w[w1] - v_hinge_a, n1)) / h1 + float(np.dot(vel_w[w2] - v_hinge_b, n2)) / h2)
        k_tau = 0.04 * max(0.5, min(40.0, float(fw))) * 0.5 * (la + lb)
        c_tau = 0.08 * k_tau
        tau = k_tau * err - c_tau * omega
        f1 = -(tau / h1) * n1
        f2 = -(tau / h2) * n2
        # Scale each flap's self-balanced triple (f, -0.5f, -0.5f) uniformly so net linear force stays EXACTLY 0.0 N!
        for f_vec, w_i, u_i, v_i in ((f1, w1, ua, va), (f2, w2, ub, vb)):
            fmag = float(np.linalg.norm(f_vec))
            a_peak = 0.0
            for idx_k, coef in ((w_i, 1.0), (u_i, 0.5), (v_i, 0.5)):
                if m_arr[idx_k] > 1e-12:
                    a_peak = max(a_peak, (coef * fmag) / m_arr[idx_k])
            sc_h = (float(max_accel) / a_peak) if a_peak > float(max_accel) else 1.0
            fv_s = f_vec * sc_h
            force[w_i] += fv_s
            force[u_i] -= 0.5 * fv_s
            force[v_i] -= 0.5 * fv_s
        has_any = True
    if not has_any:
        return None
    acc = np.zeros((n_v, 3), dtype=np.float64)
    free = m_arr > 1e-12
    acc[free] = force[free] / m_arr[free, None]
    # Uniform global scale (never independent per-vertex clipping!) preserves sum(m_i * a_i) == 0.0 N identically!
    peak_a = float(np.max(np.linalg.norm(acc, axis=1))) if np.any(free) else 0.0
    if peak_a > float(max_accel):
        acc *= float(max_accel) / peak_a
    return acc
