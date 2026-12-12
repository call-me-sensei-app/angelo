# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy character-agnostic 3D hand frame, thumb-signed forearm roll, and 1-to-1 5-digit pre-alignment.

Zero ``bpy`` and zero SciPy dependencies. Prevents 180-degree palm PCA flips, uncurls and aligns individual
fingers (thumb, index, middle, ring, pinky) before surface ICP, and gates cross-finger correspondences.
"""

import math
import numpy as np

from . import face_rig_mesh

_MAX_ROLL_RAD = math.radians(115.0)
_DIGIT_ORDER = ("THUMB", "INDEX", "MIDDLE", "RING", "PINKY")


def _smoothstep(x, e0, e1):
    t = np.clip((x - e0) / max(float(e1) - float(e0), 1e-9), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _min_arc_rot(u_s, u_t):
    """3x3 Rodrigues rotation aligning unit vector ``u_s`` onto ``u_t`` (shortest arc)."""
    dot = float(np.clip(np.dot(u_s, u_t), -1.0, 1.0))
    if dot > 1.0 - 1e-10:
        return np.eye(3, dtype=np.float64)
    c = np.cross(u_s, u_t)
    cn = float(np.linalg.norm(c))
    if cn < 1e-9:
        ref = np.array([0.0, 0.0, 1.0]) if abs(u_s[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
        ax = np.cross(u_s, ref); ax /= max(float(np.linalg.norm(ax)), 1e-12)
        ang = math.pi
    else:
        ax, ang = c / cn, math.acos(dot)
    K = np.array([[0.0, -ax[2], ax[1]], [ax[2], 0.0, -ax[0]], [-ax[1], ax[0], 0.0]], dtype=np.float64)
    return np.eye(3, dtype=np.float64) + math.sin(ang) * K + (1.0 - math.cos(ang)) * (K @ K)


def extract_hand_frame(verts, wrist, tip, side=1.0):
    """Compute thumb-signed orthonormal hand frame ``(u_h, e_w, e_n, lh, hand_mask)``.

    ``u_h`` points wrist->tip, ``e_w`` points across the palm toward the thumb (disambiguated via the
    anatomical lateral thumb bulge at ``along in [0.28, 0.58]`` vs distal 4 fingers ``[0.72, 0.98]``),
    and ``e_n`` completes a consistent anatomical palmar/dorsal normal.
    """
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    wr, tp = np.asarray(wrist, dtype=np.float64).reshape(3), np.asarray(tip, dtype=np.float64).reshape(3)
    lh = float(np.linalg.norm(tp - wr))
    if len(v) < 12 or lh < 1e-4:
        return None
    u_h = (tp - wr) / lh
    rel = v - wr[None, :]
    al = rel @ u_h
    rp = np.linalg.norm(rel - al[:, None] * u_h[None, :], axis=1)
    hm = (al >= -0.05 * lh) & (al <= 1.25 * lh) & (rp <= 0.65 * lh)
    pm = hm & (al >= 0.14 * lh) & (al <= 0.54 * lh)
    if int(np.count_nonzero(pm)) < 12:
        pm = hm & (al >= 0.10 * lh) & (al <= 0.85 * lh)
    if int(np.count_nonzero(pm)) < 12:
        return None
    ref = np.array([0.0, 0.0, 1.0]) if abs(u_h[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    e1 = np.cross(ref, u_h); e1 /= max(float(np.linalg.norm(e1)), 1e-12)
    e2 = np.cross(u_h, e1)
    q = np.column_stack([rel[pm] @ e1, rel[pm] @ e2])
    q -= np.mean(q, axis=0, keepdims=True)
    vals, vecs = np.linalg.eigh((q.T @ q) / float(len(q)))
    if vals[1] <= 1e-12 or vals[1] / max(vals[0], 1e-12) < 1.6:
        return None
    e_w = vecs[0, 1] * e1 + vecs[1, 1] * e2
    e_w /= max(float(np.linalg.norm(e_w)), 1e-12)
    w_all, a_all = rel @ e_w, al / lh
    lo_m = hm & (a_all >= 0.26) & (a_all <= 0.60)
    hi_m = hm & (a_all >= 0.72) & (a_all <= 0.98)
    signed = False
    if int(np.count_nonzero(lo_m)) >= 8 and int(np.count_nonzero(hi_m)) >= 8:
        bp = float(np.percentile(w_all[lo_m], 98)) - float(np.percentile(w_all[hi_m], 98))
        bn = float(-np.percentile(w_all[lo_m], 2)) - float(-np.percentile(w_all[hi_m], 2))
        if abs(bp - bn) >= 0.03 * lh:
            if bn > bp:
                e_w = -e_w
            signed = True
    e_n = np.cross(u_h, e_w) * (1.0 if float(side) >= 0.0 else -1.0)
    e_n /= max(float(np.linalg.norm(e_n)), 1e-12)
    return {"u_h": u_h, "e_w": e_w, "e_n": e_n, "lh": lh, "hm": hm, "signed": signed}


def compute_forearm_roll(v_src, v_tgt, wr_s, tip_s, wr_t, tip_t, u_fa, side=1.0):
    """Compute signed anatomical forearm roll angle (rad, up to ``±115°``) aligning palm width & thumb side."""
    fs = extract_hand_frame(v_src, wr_s, tip_s, side=side)
    ft = extract_hand_frame(v_tgt, wr_t, tip_t, side=side)
    if fs is None or ft is None:
        return 0.0
    u = np.asarray(u_fa, dtype=np.float64).reshape(3)
    un = float(np.linalg.norm(u))
    if un < 1e-9:
        return 0.0
    u = u / un
    # Project both thumb-signed palm width axes onto the plane perpendicular to forearm axis u
    ps = fs["e_w"] - float(np.dot(fs["e_w"], u)) * u
    pt = ft["e_w"] - float(np.dot(ft["e_w"], u)) * u
    ns, nt = float(np.linalg.norm(ps)), float(np.linalg.norm(pt))
    if ns < 1e-4 or nt < 1e-4:
        return 0.0
    ps, pt = ps / ns, pt / nt
    if not (fs["signed"] and ft["signed"]) and float(np.dot(ps, pt)) < 0.0:
        pt = -pt
    sin_a = float(np.dot(u, np.cross(ps, pt)))
    cos_a = float(np.clip(np.dot(ps, pt), -1.0, 1.0))
    return float(np.clip(math.atan2(sin_a, cos_a), -_MAX_ROLL_RAD, _MAX_ROLL_RAD))


def _expand_digit_labels(n_sub, wt, seed_lists, allow_mask, max_hops=18):
    """Multi-source simultaneous BFS growing 5 disjoint distal finger seeds back to their knuckle webs."""
    labels = np.zeros(n_sub, dtype=np.int8)
    frontier = []
    for did, comp in enumerate(seed_lists, start=1):
        if comp is None or not len(comp):
            continue
        labels[comp] = did
        frontier.append((did, np.asarray(comp, dtype=np.int64)))
    if not frontier or not len(wt):
        return labels
    # Build CSR-like adjacency lists on allowed submesh vertices
    adj = [[] for _ in range(n_sub)]
    for a, b, c in wt.tolist():
        if allow_mask[a] and allow_mask[b]:
            adj[a].append(b); adj[b].append(a)
        if allow_mask[b] and allow_mask[c]:
            adj[b].append(c); adj[c].append(b)
        if allow_mask[c] and allow_mask[a]:
            adj[c].append(a); adj[a].append(c)
    cur = {did: lst.tolist() for did, lst in frontier}
    for _ in range(int(max_hops)):
        claimed = {}
        any_new = False
        for did, nodes in cur.items():
            for u in nodes:
                for nb in adj[u]:
                    if labels[nb] == 0 and allow_mask[nb]:
                        prev = claimed.get(nb)
                        if prev is None:
                            claimed[nb] = did
                        elif prev != did:
                            claimed[nb] = -1   # Web meeting point between two fingers -> stop!
        nxt = {did: [] for did in cur}
        for nb, did in claimed.items():
            if did > 0:
                labels[nb] = did
                nxt[did].append(nb)
                any_new = True
        if not any_new:
            break
        cur = nxt
    return labels


def _digit_skeleton(pts, axis_hint):
    """Extract 3-point centerline ``(base, mid, tip)`` and local radius along a segmented digit."""
    p = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
    if len(p) < 6:
        return None
    u0 = np.asarray(axis_hint, dtype=np.float64).reshape(3)
    u0 /= max(float(np.linalg.norm(u0)), 1e-12)
    s = p @ u0
    s_lo, s_hi = float(np.percentile(s, 4)), float(np.percentile(s, 98))
    span = s_hi - s_lo
    if span < 1e-4:
        return None
    def _band(f0, f1):
        m = (s >= s_lo + f0 * span) & (s <= s_lo + f1 * span)
        return np.mean(p[m], axis=0) if int(np.count_nonzero(m)) >= 2 else np.mean(p, axis=0)
    base, mid, tip = _band(0.0, 0.22), _band(0.42, 0.62), _band(0.84, 1.0)
    # Refine tip to actual distal extremity along (tip - base)
    d = tip - base; dn = float(np.linalg.norm(d))
    if dn < 1e-4:
        return None
    du = d / dn
    sa = (p - base[None, :]) @ du
    tip_m = sa >= float(np.percentile(sa, 94))
    if np.any(tip_m):
        tip = np.mean(p[tip_m], axis=0)
    base_m = sa <= float(np.percentile(sa, 12))
    if np.any(base_m):
        base = np.mean(p[base_m], axis=0)
    d = tip - base; dn = max(float(np.linalg.norm(d)), 1e-6); du = d / dn
    sa = (p - base[None, :]) @ du
    mid_m = (sa >= 0.42 * dn) & (sa <= 0.62 * dn)
    if np.any(mid_m):
        mid = np.mean(p[mid_m], axis=0)
    rad = float(np.median(np.linalg.norm((p - base[None, :]) - sa[:, None] * du[None, :], axis=1)))
    return {"base": base, "mid": mid, "tip": tip, "length": dn, "radius": max(rad, 1e-4)}


def segment_hand_digits(verts, tris, wrist, tip, side=1.0):
    """Segment a 3D hand into up to 5 anatomical digits (1:THUMB, 2:INDEX, 3:MIDDLE, 4:RING, 5:PINKY)."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    fr = extract_hand_frame(v, wrist, tip, side=side)
    if fr is None or not len(t):
        return None
    u_h, e_w, lh, hm = fr["u_h"], fr["e_w"], fr["lh"], fr["hm"]
    h_idx = np.flatnonzero(hm)
    if len(h_idx) < 40:
        return None
    rm = np.full(len(v), -1, dtype=np.int64); rm[h_idx] = np.arange(len(h_idx), dtype=np.int64)
    ht = rm[t[hm[t].all(axis=1)]]
    if len(ht) < 24:
        return None
    hv = v[h_idx]
    wr = np.asarray(wrist, dtype=np.float64).reshape(3)
    rel = hv - wr[None, :]
    ha = (rel @ u_h) / lh
    hw = rel @ e_w
    same = face_rig_mesh.weld(hv)
    wt = same[ht]
    min_c = max(4, int(0.002 * len(hv)))

    # 1. Sweep distal slice cut (fine 0.02 steps) to find the 4 separated non-thumb fingers (reach >= 0.78*lh)
    four_seeds, fc_sep = None, 0.72
    for fc in (0.58, 0.60, 0.62, 0.64, 0.66, 0.68, 0.70, 0.72, 0.74, 0.76, 0.78, 0.80, 0.82, 0.84):
        dm = ha >= fc
        st = wt[dm[ht].all(axis=1)]
        if not len(st):
            continue
        comps = [c for c in face_rig_mesh.parts(len(hv), st)
                 if len(c) >= min_c and float(np.max(ha[c])) >= 0.78]
        if len(comps) >= 4:
            comps.sort(key=len, reverse=True)
            top4 = comps[:4]
            top4.sort(key=lambda c: float(np.median(hw[c])), reverse=True)
            four_seeds, fc_sep = top4, fc
            break
    if four_seeds is None:
        return None

    # 2. Grow ONLY the 4 main fingers slightly back to their knuckle webs (strictly bounded near fc_sep)
    idx_w_mid = float(np.median(hw[four_seeds[0]]))
    idx_w_hi = float(np.percentile(hw[four_seeds[0]], 95))
    allow_4 = (ha >= max(0.50, fc_sep - 0.05)) & (hw <= idx_w_hi + 0.03 * lh)
    sub_lbl = _expand_digit_labels(len(hv), wt, [None, *four_seeds], allow_4, max_hops=80)

    # 3. Extract strictly isolated thumb along diagonal thumb ray (min hw >= idx_w_mid guarantees zero palm merge!)
    t_axis = 0.78 * e_w + 0.62 * u_h
    t_proj = (rel @ t_axis) / lh
    thumb_seed, tc_sep = None, 0.50
    for tc in (0.36, 0.38, 0.40, 0.42, 0.44, 0.46, 0.48, 0.50, 0.52, 0.54, 0.56, 0.58, 0.60):
        tm = (ha >= 0.18) & (ha <= 0.78) & (t_proj >= tc)
        stt = wt[tm[ht].all(axis=1)]
        if not len(stt):
            continue
        tcs = [c for c in face_rig_mesh.parts(len(hv), stt) if len(c) >= min_c]
        if not tcs:
            continue
        best_t = max(tcs, key=lambda c: float(np.median(hw[c])))
        if float(np.max(hw[best_t])) > idx_w_hi + 0.025 * lh and float(np.min(hw[best_t])) >= idx_w_mid:
            thumb_seed, tc_sep = best_t, tc
            break
    if thumb_seed is not None:
        allow_t = (sub_lbl == 0) & (ha >= 0.22) & (ha <= 0.76) & (t_proj >= tc_sep - 0.02) & (hw >= idx_w_mid)
        t_lbl = _expand_digit_labels(len(hv), wt, [thumb_seed], allow_t, max_hops=24)
        sub_lbl[(t_lbl == 1) & (sub_lbl == 0)] = 1
    # Propagate welded vertex labels to all coincident seam copies
    sub_lbl = sub_lbl[same]
    full_lbl = np.zeros(len(v), dtype=np.int8)
    full_lbl[h_idx] = sub_lbl

    digits = {}
    for did, dname in enumerate(_DIGIT_ORDER, start=1):
        di = h_idx[sub_lbl == did]
        if len(di) < 6:
            continue
        ax_hint = t_axis if did == 1 else u_h
        sk = _digit_skeleton(v[di], ax_hint)
        if sk is not None:
            digits[did] = {"name": dname, "vidx": di, **sk}
    return {"frame": fr, "labels": full_lbl, "digits": digits}


def _pose_single_digit(pts, sk_s, sk_t, knuckle_w):
    """Articulate a single finger (2-segment base->mid->tip bend + length match) smoothly from knuckle to tip."""
    bs, ms, ts = sk_s["base"], sk_s["mid"], sk_s["tip"]
    bt, mt, tt = sk_t["base"], sk_t["mid"], sk_t["tip"]
    s1, t1 = ms - bs, mt - bt
    s2, t2 = ts - ms, tt - mt
    l1s, l1t = float(np.linalg.norm(s1)), float(np.linalg.norm(t1))
    l2s, l2t = float(np.linalg.norm(s2)), float(np.linalg.norm(t2))
    if min(l1s, l1t, l2s, l2t) < 1e-4:
        return pts.copy()

    # Segment 1 (proximal phalanx): align base -> mid
    u1s, u1t = s1 / l1s, t1 / l1t
    r1 = _min_arc_rot(u1s, u1t)
    sc1 = float(np.clip(l1t / l1s, 0.55, 1.75))
    rel = pts - bs[None, :]
    along1 = np.clip((rel @ u1s) / l1s, 0.0, 1.0)
    # Rigidly rotate & scale proximal segment; translate entire finger to target base
    p1 = bt[None, :] + (rel @ r1.T) + ((sc1 - 1.0) * l1s * along1)[:, None] * u1t[None, :]
    ms_p = bt + (ms - bs) @ r1.T + (sc1 - 1.0) * l1s * u1t
    ts_p = bt + (ts - bs) @ r1.T + (sc1 - 1.0) * l1s * u1t

    # Segment 2 (distal phalanges): uncurl / align mid -> tip
    s2p = ts_p - ms_p
    l2p = max(float(np.linalg.norm(s2p)), 1e-6)
    u2p, u2t = s2p / l2p, t2 / l2t
    r2 = _min_arc_rot(u2p, u2t)
    sc2 = float(np.clip(l2t / l2p, 0.55, 1.75))
    rel2 = p1 - ms_p[None, :]
    al2 = (rel2 @ u2p) / l2p
    w2 = _smoothstep(al2, -0.10, 0.25)
    p2_full = ms_p[None, :] + (rel2 @ r2.T) + ((sc2 - 1.0) * l2p * np.clip(al2, 0.0, 1.15))[:, None] * u2t[None, :]
    # Subtle cross-section thickness scaling toward target finger radius
    r_sc = float(np.clip(sk_t["radius"] / max(sk_s["radius"], 1e-4), 0.55, 1.55))
    p_art = (1.0 - w2)[:, None] * p1 + w2[:, None] * p2_full
    # Apply gentle cross-section match around the posed centerline (bt -> mt -> tt)
    seg_all = tt - bt; la = max(float(np.linalg.norm(seg_all)), 1e-6); ua = seg_all / la
    fa = np.clip(((p_art - bt[None, :]) @ ua) / la, 0.0, 1.0)
    c_line = np.where((fa <= 0.5)[:, None],
                      bt[None, :] + (2.0 * fa)[:, None] * (mt - bt)[None, :],
                      mt[None, :] + (2.0 * (fa - 0.5))[:, None] * (tt - mt)[None, :])
    p_final = c_line + (1.0 + (r_sc - 1.0) * knuckle_w)[:, None] * (p_art - c_line)
    return (1.0 - knuckle_w)[:, None] * pts + knuckle_w[:, None] * p_final


def _fit_similarity(src_pts, tgt_pts, weights=None):
    """Weighted 3D Umeyama similarity ``(scale, R, t)`` mapping ``src_pts`` -> ``tgt_pts``."""
    p = np.asarray(src_pts, dtype=np.float64).reshape(-1, 3)
    q = np.asarray(tgt_pts, dtype=np.float64).reshape(-1, 3)
    if len(p) < 3:
        return 1.0, np.eye(3, dtype=np.float64), np.zeros(3, dtype=np.float64)
    w = np.ones(len(p), dtype=np.float64) if weights is None else np.asarray(weights, dtype=np.float64).reshape(-1)
    w = np.maximum(w, 0.0); ws = max(float(w.sum()), 1e-12); wn = w / ws
    mu_p, mu_q = np.sum(wn[:, None] * p, axis=0), np.sum(wn[:, None] * q, axis=0)
    dp, dq = p - mu_p[None, :], q - mu_q[None, :]
    var_p = float(np.sum(wn * np.sum(dp * dp, axis=1)))
    if var_p < 1e-12:
        return 1.0, np.eye(3, dtype=np.float64), mu_q - mu_p
    cov = (dq * wn[:, None]).T @ dp
    U, S, Vt = np.linalg.svd(cov)
    d = np.ones(3, dtype=np.float64)
    if float(np.linalg.det(U) * np.linalg.det(Vt)) < 0.0:
        d[2] = -1.0
    R = U @ np.diag(d) @ Vt
    sc = float(np.clip(float(np.sum(S * d)) / var_p, 0.68, 1.48))
    return sc, R, mu_q - sc * (R @ mu_p)


def _diffuse_scalar(w, edges, steps=4):
    if edges is None or not len(edges) or steps <= 0:
        return w
    out, n, eu, ev = w.copy(), len(w), edges[:, 0], edges[:, 1]
    deg = np.bincount(eu, minlength=n).astype(np.float64) + np.bincount(ev, minlength=n).astype(np.float64)
    ok = deg > 0.0
    if not np.any(ok):
        return out
    for _ in range(int(steps)):
        out[ok] = 0.5 * out[ok] + 0.5 * ((np.bincount(eu, weights=out[ev], minlength=n) + np.bincount(ev, weights=out[eu], minlength=n))[ok] / deg[ok])
    return np.clip(out, 0.0, 1.0)


def prealign_hand_digits(verts, tris, edges, tgt_verts, tgt_tris, src_lm, tgt_lm, *, lock_w=None):
    """Align L/R whole palm+knuckles cleanly across wrist, articulate each finger 1-to-1, and return digit-gating info."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3).copy()
    tv = np.asarray(tgt_verts, dtype=np.float64).reshape(-1, 3)
    sp = src_lm.get("points", src_lm) if isinstance(src_lm, dict) else {}
    tp = tgt_lm.get("points", tgt_lm) if isinstance(tgt_lm, dict) else {}
    n = len(v)
    digit_ids = np.zeros(n, dtype=np.int8)
    digit_rest_m = np.zeros(n, dtype=bool)
    tgt_polylines = {}   # gid (1..10) -> [base, mid, tip]
    lw = np.zeros(n, dtype=np.float64) if lock_w is None else np.clip(np.asarray(lock_w, dtype=np.float64).reshape(n), 0.0, 1.0)
    e_arr = np.asarray(edges, dtype=np.int64).reshape(-1, 2) if edges is not None and len(edges) else None
    mid_x = float(np.median(v[:, 0])) if n else 0.0

    for s_idx, (side, suf) in enumerate(((1.0, "_L"), (-1.0, "_R"))):
        if not ({f"WRIST{suf}", f"HAND_TIP{suf}"} <= sp.keys() and {f"WRIST{suf}", f"HAND_TIP{suf}"} <= tp.keys()):
            continue
        wr_s, tip_s = np.asarray(sp["WRIST" + suf], dtype=np.float64), np.asarray(sp["HAND_TIP" + suf], dtype=np.float64)
        wr_t, tip_t = np.asarray(tp["WRIST" + suf], dtype=np.float64), np.asarray(tp["HAND_TIP" + suf], dtype=np.float64)
        seg_s = segment_hand_digits(v, tris, wr_s, tip_s, side=side)
        seg_t = segment_hand_digits(tv, tgt_tris, wr_t, tip_t, side=side)
        if seg_s is None or seg_t is None:
            continue
        shared_f = [d for d in (2, 3, 4, 5) if d in seg_s["digits"] and d in seg_t["digits"]]
        if len(shared_f) < 4:
            continue

        # Stage A: Whole-hand similarity alignment onto target palm + knuckle webs, blended smoothly across the wrist
        fr_s = seg_s["frame"]
        u_h, e_w, lh_s = fr_s["u_h"], fr_s["e_w"], fr_s["lh"]
        src_c, tgt_c, w_c = [wr_s], [wr_t], [0.35]
        for did in (1, 2, 3, 4, 5):
            if did in seg_s["digits"] and did in seg_t["digits"]:
                src_c.append(seg_s["digits"][did]["base"]); tgt_c.append(seg_t["digits"][did]["base"]); w_c.append(1.0)
                src_c.append(seg_s["digits"][did]["tip"]); tgt_c.append(seg_t["digits"][did]["tip"]); w_c.append(0.35)
        sc_h, R_h, t_h = _fit_similarity(src_c, tgt_c, w_c)
        rel_h = v - wr_s[None, :]
        ha_s = (rel_h @ u_h) / max(lh_s, 1e-6)
        rp_s = np.linalg.norm(rel_h - (rel_h @ u_h)[:, None] * u_h[None, :], axis=1)
        side_ok = ((v[:, 0] - mid_x) * side > 0.0).astype(np.float64)
        w_hand = (_smoothstep(ha_s, -0.22, 0.14) * (1.0 - _smoothstep(rp_s / max(lh_s, 1e-6), 0.54, 0.78))
                  * (1.0 - _smoothstep(ha_s, 1.18, 1.38)) * side_ok)
        if e_arr is not None:
            w_hand = _diffuse_scalar(w_hand, e_arr, steps=4)
        w_hand *= (1.0 - lw)
        act_h = w_hand > 1e-4
        if np.any(act_h):
            v_h = sc_h * (v[act_h] @ R_h.T) + t_h[None, :]
            v[act_h] = (1.0 - w_hand[act_h])[:, None] * v[act_h] + w_hand[act_h, None] * v_h
        digit_rest_m |= (w_hand > 0.25)

        # Stage B: Per-finger uncurl + splay + length + radius from the already-aligned palm & knuckles
        u_h_new = R_h @ u_h
        t_axis_new = R_h @ (0.78 * e_w + 0.62 * u_h)
        for did in (1, 2, 3, 4, 5):
            if did not in seg_s["digits"] or did not in seg_t["digits"]:
                continue
            vi = seg_s["digits"][did]["vidx"]
            sk_s = _digit_skeleton(v[vi], t_axis_new if did == 1 else u_h_new)
            if sk_s is None:
                continue
            sk_t = seg_t["digits"][did]
            u_s = (sk_s["tip"] - sk_s["base"]) / max(sk_s["length"], 1e-6)
            fa = ((v[vi] - sk_s["base"][None, :]) @ u_s) / max(sk_s["length"], 1e-6)
            kw = _smoothstep(fa, 0.0, 0.34) * (1.0 - lw[vi])
            v[vi] = _pose_single_digit(v[vi], sk_s, sk_t, kw)
            gid = int(s_idx * 5 + did)
            digit_ids[vi] = gid
            digit_rest_m[vi] |= (kw > 0.10)
            tgt_polylines[gid] = [sk_t["base"].copy(), sk_t["mid"].copy(), sk_t["tip"].copy()]

    # Smooth 3-pass knuckle-web boundary transition (around digit borders & inter-digital webs)
    if np.any(digit_ids > 0) and e_arr is not None:
        eu, ev = e_arr[:, 0], e_arr[:, 1]
        bnd_e = ((digit_ids[eu] > 0) | (digit_ids[ev] > 0)) & (digit_ids[eu] != digit_ids[ev])
        if np.any(bnd_e):
            ring = np.zeros(n, dtype=bool)
            ring[eu[bnd_e]] = True; ring[ev[bnd_e]] = True
            # Expand 1 ring into the knuckle collar for C1 smoothness
            e_r = ring[eu] | ring[ev]
            ring[eu[e_r]] = True; ring[ev[e_r]] = True
            ring &= (lw < 0.5)
            deg = np.maximum(np.bincount(eu, minlength=n) + np.bincount(ev, minlength=n), 1)
            for _ in range(3):
                nb = np.zeros_like(v)
                for ax in range(3):
                    nb[:, ax] = (np.bincount(eu, weights=v[ev, ax], minlength=n) + np.bincount(ev, weights=v[eu, ax], minlength=n)) / deg
                v[ring] = 0.60 * v[ring] + 0.40 * nb[ring]
    return v, digit_rest_m, digit_ids, tgt_polylines
