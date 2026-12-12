# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy body symmetry, articulated limb/hand/foot posing, ARAP pre-relaxation, and digit guards.

Zero ``bpy`` and zero SciPy dependencies. All heuristics are 100% character-agnostic.
"""

import math
import numpy as np

from . import char_conform_hand3d as hand3d

PART_TORSO, PART_ARM_L, PART_ARM_R, PART_LEG_L, PART_LEG_R, PART_HEAD = 0, 1, 2, 3, 4, 5
_MIN_POSE_RAD, _MAX_ROLL_RAD = math.radians(4.0), math.radians(115.0)
_BILAT_PAIRS = (
    ("EYE_L", "EYE_R"), ("ear_l", "ear_r"), ("SHOULDER_L", "SHOULDER_R"), ("HIP_L", "HIP_R"),
    ("CHEST_L", "CHEST_R"), ("WAIST_L", "WAIST_R"), ("HIP_OUT_L", "HIP_OUT_R"),
    ("KNEE_L", "KNEE_R"), ("ANKLE_L", "ANKLE_R"), ("MOUTH_L", "MOUTH_R"), ("cheek_l", "cheek_r"),
)
_LIMB_CHAINS = (
    ("SHOULDER_L", "ELBOW_L", "WRIST_L", "HAND_TIP_L"), ("SHOULDER_R", "ELBOW_R", "WRIST_R", "HAND_TIP_R"),
    ("HIP_L", "KNEE_L", "ANKLE_L", "TOE_L"), ("HIP_R", "KNEE_R", "ANKLE_R", "TOE_R"),
)


def smoothstep(x, e0, e1):
    """Vectorized cubic Hermite smoothstep in ``[0, 1]``."""
    t = np.clip((x - e0) / max(float(e1) - float(e0), 1e-9), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _pts_map(lm):
    if not isinstance(lm, dict):
        return {}, {}
    pts, src = lm.get("points", lm), lm.get("sources", {})
    return ({k: a.copy() for k, p in pts.items()
             for a in (np.asarray(p, dtype=np.float64).reshape(-1),) if len(a) == 3 and np.all(np.isfinite(a))},
            src if isinstance(src, dict) else {})


def _stratified_z_subsample(pts, max_count=256):
    n = len(pts)
    if n <= max_count:
        return pts.copy()
    z = pts[:, 2]
    z_lo, z_hi = float(z.min()), float(z.max())
    if z_hi - z_lo < 1e-6:
        return pts[np.linspace(0, n - 1, max_count).astype(np.int64)].copy()
    edges, per_bin, chosen = np.linspace(z_lo, z_hi, 33), max(1, max_count // 32), []
    for bi in range(32):
        in_b = np.flatnonzero((z >= edges[bi]) & (z <= edges[bi + 1] if bi == 31 else z < edges[bi + 1]))
        if not len(in_b):
            continue
        if len(in_b) <= per_bin:
            chosen.append(in_b)
        else:
            ox = in_b[np.argsort(pts[in_b, 0], kind="stable")]
            chosen.append(ox[np.linspace(0, len(ox) - 1, per_bin).astype(np.int64)])
    idx = np.unique(np.concatenate(chosen)) if chosen else np.linspace(0, n - 1, max_count).astype(np.int64)
    return pts[idx[np.linspace(0, len(idx) - 1, max_count).astype(np.int64)] if len(idx) > max_count else idx].copy()


def _nearest_dist_cloud(query_pts, ref_pts):
    out = np.empty(len(query_pts), dtype=np.float64)
    for i0 in range(0, len(query_pts), 128):
        qc = query_pts[i0:i0 + 128]
        out[i0:i0 + 128] = np.sqrt(np.maximum(np.min(np.sum((qc[:, None, :] - ref_pts[None, :, :]) ** 2, axis=2), axis=1), 0.0))
    return out


def find_bilateral_plane_x(tv, tgt_lm=None, query_fn=None):
    """Find exact bilateral symmetry plane ``x_sym`` via landmark seed + coarse-to-fine 1D search.

    Returns ``(x_sym, sym_err_mm, asym_strength_scale)``. Asymmetric targets
    (``sym_err > 0.0025 * t_diag``) smoothly attenuate symmetry via
    ``exp(-(sym_err / (0.004 * t_diag))**2)``.
    """
    pts = np.asarray(tv, dtype=np.float64).reshape(-1, 3)
    if len(pts) < 4:
        return (float(np.mean(pts[:, 0])) if len(pts) else 0.0), 0.0, 1.0
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    t_diag, t_span_x = max(float(np.linalg.norm(hi - lo)), 1e-6), max(float(hi[0] - lo[0]), 1e-6)
    p1_99 = 0.5 * (float(np.percentile(pts[:, 0], 1)) + float(np.percentile(pts[:, 0], 99)))
    lm_pts, lm_src = _pts_map(tgt_lm)
    found_m = [0.5 * float(lm_pts[a][0] + lm_pts[b][0]) for a, b in _BILAT_PAIRS
               if a in lm_pts and b in lm_pts and lm_src.get(a) == "FOUND" and lm_src.get(b) == "FOUND"]
    any_m = [0.5 * float(lm_pts[a][0] + lm_pts[b][0]) for a, b in _BILAT_PAIRS if a in lm_pts and b in lm_pts]
    x_lm = float(np.median(found_m)) if found_m else (float(np.median(any_m)) if any_m else p1_99)

    sub = _stratified_z_subsample(pts, max_count=256)
    ref_cloud = None if callable(query_fn) else _stratified_z_subsample(pts, max_count=2048)
    cap_d = 0.025 * t_diag

    def _eval(xv):
        mir = sub.copy(); mir[:, 0] = 2.0 * float(xv) - mir[:, 0]
        d = (np.linalg.norm(np.asarray(query_fn(mir)[0], dtype=np.float64).reshape(-1, 3) - mir, axis=1)
             if callable(query_fn) else _nearest_dist_cloud(mir, ref_cloud))
        return float(np.mean(np.minimum(d, cap_d))), float(np.median(d)), float(np.percentile(d, 90))

    best_x, (best_obj, best_med, best_p90) = x_lm, _eval(x_lm)
    if abs(p1_99 - x_lm) > 1e-6:
        o2, m2, p2 = _eval(p1_99)
        if o2 < best_obj - 1e-12:
            best_x, best_obj, best_med, best_p90 = p1_99, o2, m2, p2

    r_cur = min(0.05 * t_span_x, 0.025 * t_diag)
    for n_pts in (9, 5, 5):
        cx = best_x
        for xv in np.linspace(cx - r_cur, cx + r_cur, n_pts):
            if abs(float(xv) - cx) < 1e-12:
                continue
            o_e, m_e, p_e = _eval(xv)
            if o_e < best_obj - 1e-12 or (abs(o_e - best_obj) <= 1e-12 and m_e < best_med - 1e-12):
                best_x, best_obj, best_med, best_p90 = float(xv), o_e, m_e, p_e
        r_cur *= 0.25

    sym_err = max(best_med, 0.50 * best_p90)
    asym_scale = 1.0 if sym_err <= 0.0025 * t_diag else float(math.exp(-((sym_err / (0.004 * t_diag)) ** 2)))
    return float(best_x), float(sym_err * 1000.0), float(np.clip(asym_scale, 0.0, 1.0))


def build_mirror_map(rest_verts, pivot_x=None):
    """Precompute exact rest-pose bilateral mirror partner map once for O(N) reuse."""
    rest = np.asarray(rest_verts, dtype=np.float64).reshape(-1, 3)
    n = len(rest)
    if n == 0:
        return {"partner": np.zeros(0, dtype=np.int64), "dist": np.zeros(0), "midline": np.zeros(0, dtype=bool),
                "paired": np.zeros(0, dtype=bool), "rest_px": 0.0, "diag": 1.0}
    diag = max(float(np.linalg.norm(rest.max(axis=0) - rest.min(axis=0))), 1e-6)
    rest_px = float(pivot_x) if pivot_x is not None else 0.5 * (float(np.percentile(rest[:, 0], 1)) + float(np.percentile(rest[:, 0], 99)))
    mir = rest.copy(); mir[:, 0] = 2.0 * rest_px - mir[:, 0]
    partner, best_d2 = np.empty(n, dtype=np.int64), np.empty(n, dtype=np.float64)
    if n <= 1024:
        for i0 in range(0, n, 256):
            mc = mir[i0:i0 + 256]
            d2 = np.sum((mc[:, None, :] - rest[None, :, :]) ** 2, axis=2)
            idx = np.argmin(d2, axis=1)
            partner[i0:i0 + 256], best_d2[i0:i0 + 256] = idx, d2[np.arange(len(mc)), idx]
    else:
        order = np.argsort(rest[:, 2], kind="stable")
        r_sort, z_sort, slab, z_pad = rest[order], rest[order, 2], max(128, min(256, n // 16)), 0.03 * diag
        for s0 in range(0, n, slab):
            s1 = min(n, s0 + slab); q_idx = order[s0:s1]
            c0 = min(max(0, s0 - slab), int(np.searchsorted(z_sort, float(z_sort[s0]) - z_pad, side="left")))
            c1 = max(min(n, s1 + slab), int(np.searchsorted(z_sort, float(z_sort[s1 - 1]) + z_pad, side="right")))
            if c1 - c0 > 2048: c0, c1 = max(0, s0 - 512), min(n, s1 + 512)
            d2 = np.sum((mir[q_idx][:, None, :] - r_sort[c0:c1][None, :, :]) ** 2, axis=2)
            loc = np.argmin(d2, axis=1)
            partner[q_idx], best_d2[q_idx] = order[c0 + loc], d2[np.arange(len(q_idx)), loc]
    dist = np.sqrt(np.maximum(best_d2, 0.0))
    mid = (partner == np.arange(n)) | (np.abs(rest[:, 0] - rest_px) <= 1e-4 * diag)
    return {"partner": partner, "dist": dist, "midline": mid, "paired": (~mid) & (dist <= 0.04 * diag), "rest_px": rest_px, "diag": diag}


def apply_mirror_map(verts, mirror_map, pivot_x, strength=1.0, lock_weights=None):
    """Apply a cached mirror map across ``x = pivot_x`` with optional per-vertex lock attenuation."""
    v, s_b = np.asarray(verts, dtype=np.float64).reshape(-1, 3), float(np.clip(strength, 0.0, 1.0))
    n = len(v)
    if n == 0 or s_b <= 0.0 or len(mirror_map["partner"]) != n:
        return v.copy()
    out, px = v.copy(), float(pivot_x)
    s_a = np.full(n, s_b) if lock_weights is None else s_b * (1.0 - np.clip(np.asarray(lock_weights, dtype=np.float64).reshape(n), 0.0, 1.0))
    mid, paired = mirror_map["midline"], mirror_map["paired"]
    if np.any(mid):
        out[mid, 0] = (1.0 - s_a[mid]) * v[mid, 0] + s_a[mid] * px
    if np.any(paired):
        idx = np.flatnonzero(paired); pj, sp = mirror_map["partner"][idx], s_a[idx]
        sym = np.column_stack([px + 0.5 * ((v[idx, 0] - px) - (v[pj, 0] - px)), 0.5 * (v[idx, 1] + v[pj, 1]), 0.5 * (v[idx, 2] + v[pj, 2])])
        out[idx] = (1.0 - sp)[:, None] * v[idx] + sp[:, None] * sym
    return out


def _polyline_distance(pts, chain_pts):
    best = np.full(len(pts), np.inf, dtype=np.float64)
    for a, b in zip(chain_pts[:-1], chain_pts[1:]):
        ab = b - a; l2 = float(np.dot(ab, ab))
        d = (np.linalg.norm(pts - a[None, :], axis=1) if l2 < 1e-12
             else np.linalg.norm(pts - (a[None, :] + np.clip(((pts - a[None, :]) @ ab) / l2, 0.0, 1.0)[:, None] * ab[None, :]), axis=1))
        best = np.minimum(best, d)
    return best


def _rodrigues_weighted(pts, pivot, axis, angles):
    rel, c, s = pts - pivot[None, :], np.cos(angles)[:, None], np.sin(angles)[:, None]
    return pivot[None, :] + rel * c + np.cross(axis[None, :], rel) * s + axis[None, :] * ((rel @ axis)[:, None] * (1.0 - c))


def _min_arc_axis_angle(u_src, u_tgt):
    angle = math.acos(float(np.clip(np.dot(u_src, u_tgt), -1.0, 1.0)))
    if angle < 1e-8:
        return np.array([0.0, 0.0, 1.0]), 0.0
    cross = np.cross(u_src, u_tgt); cn = float(np.linalg.norm(cross))
    if cn > 1e-8:
        return cross / cn, angle
    orth = np.cross(u_src, np.array([0.0, 1.0, 0.0]) if abs(u_src[1]) < 0.9 else np.array([1.0, 0.0, 0.0]))
    return orth / max(float(np.linalg.norm(orth)), 1e-12), angle


def _diffuse_weights(w, edges, steps=8):
    if edges is None or not len(edges) or steps <= 0:
        return w
    out, n, u, v = w.copy(), len(w), edges[:, 0], edges[:, 1]
    deg = np.bincount(u, minlength=n).astype(np.float64) + np.bincount(v, minlength=n).astype(np.float64)
    has_nb = deg > 0.0
    if not np.any(has_nb):
        return out
    for _ in range(int(steps)):
        out[has_nb] = 0.5 * out[has_nb] + 0.5 * ((np.bincount(u, weights=out[v], minlength=n) + np.bincount(v, weights=out[u], minlength=n))[has_nb] / deg[has_nb])
    return np.clip(out, 0.0, 1.0)


def _estimate_arm_radius(v, p0, u_src, len_s, mid_x, side):
    rel = v - p0[None, :]; al = rel @ u_src
    rp = np.linalg.norm(rel - al[:, None] * u_src[None, :], axis=1)
    sel = (al >= 0.28 * len_s) & (al <= 0.72 * len_s) & (rp <= 0.45 * len_s) & ((v[:, 0] - mid_x) * side > 0.0)
    return float(np.clip(np.percentile(rp[sel], 75), 0.10 * len_s, 0.26 * len_s)) if int(np.count_nonzero(sel)) >= 8 else 0.18 * len_s


def _limb_mask(v, sub_pts, other_chains, sp, mid_x, side, len_s, *, r_in=None, r_out=None):
    ext = sub_pts[-1] - sub_pts[-2]; en = float(np.linalg.norm(ext))
    tail = 0.25 * len_s if r_out is None else min(0.30 * len_s, 0.45 * r_out)
    r_l = _polyline_distance(v, sub_pts + ([sub_pts[-1] + (ext / en) * tail] if en > 1e-6 else []))
    ri, ro = (0.42 * len_s if r_in is None else float(r_in)), (0.85 * len_s if r_out is None else float(r_out))
    w = (1.0 - smoothstep(r_l, ri, ro)) * smoothstep((v[:, 0] - mid_x) * side, -0.05 * len_s, 0.05 * len_s)
    d_o = np.full(len(v), np.inf, dtype=np.float64)
    for oc in other_chains:
        op = [sp[k] for k in oc if k in sp]
        if len(op) >= 2: d_o = np.minimum(d_o, _polyline_distance(v, op))
    return w * smoothstep(d_o - r_l, -0.05 * len_s, 0.05 * len_s) if np.any(np.isfinite(d_o)) else w


def align_limb_poses(verts, src_lm, tgt_lm, edges=None, *, tgt_verts=None, return_limb_weight=False):
    """Articulated upper/lower limb + hand/foot posing with forearm palm-roll and diffused weights."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3).copy()
    sp, tp = _pts_map(src_lm)[0], _pts_map(tgt_lm)[0]
    max_w = np.zeros(len(v), dtype=np.float64)
    if not len(v) or not sp or not tp:
        return (v, max_w) if return_limb_weight else v
    tv = np.asarray(tgt_verts, dtype=np.float64).reshape(-1, 3) if tgt_verts is not None and len(tgt_verts) else None
    e_arr = np.asarray(edges, dtype=np.int64).reshape(-1, 2) if edges is not None and len(edges) else None
    mid_x = float(np.median(v[:, 0]))
    for ci, chain in enumerate(_LIMB_CHAINS):
        is_arm, side, others = chain[0].startswith("SHOULDER_"), (1.0 if chain[0].endswith("_L") else -1.0), [c for j, c in enumerate(_LIMB_CHAINS) if j != ci]
        for seg_idx in (0, 1, 2):
            a_n, b_n = chain[seg_idx], chain[seg_idx + 1]
            if not ({a_n, b_n} <= sp.keys() and {a_n, b_n} <= tp.keys()):
                continue
            p0, vs, vt = sp[a_n], sp[b_n] - sp[a_n], tp[b_n] - tp[a_n]
            len_s, len_t = float(np.linalg.norm(vs)), float(np.linalg.norm(vt))
            if len_s < 1e-4 or len_t < 1e-4:
                continue
            u_s, u_t = vs / len_s, vt / len_t
            axis, angle = _min_arc_axis_angle(u_s, u_t)
            ratio = float(np.clip(len_t / len_s, 0.75 if seg_idx == 2 else 0.55, 1.35 if seg_idx == 2 else 1.85))
            r_in = r_out = None
            if is_arm and seg_idx == 0:
                r_arm = _estimate_arm_radius(v, p0, u_s, len_s, mid_x, side); r_in, r_out = 1.35 * r_arm, 2.35 * r_arm
            elif seg_idx == 2:
                r_in, r_out = (0.48 * len_s, 0.68 * len_s) if is_arm else (0.35 * len_s, 0.55 * len_s)
            if angle > _MIN_POSE_RAD:
                sub = [sp[k] for k in chain[seg_idx:] if k in sp]
                if len(sub) >= 2:
                    e0 = -0.08 if (is_arm and seg_idx == 0) else (-0.12 if seg_idx == 2 else -0.15)
                    w = smoothstep(((v - p0[None, :]) @ u_s) / len_s, e0, 0.24) * _limb_mask(v, sub, others, sp, mid_x, side, len_s, r_in=r_in, r_out=r_out)
                    if is_arm and seg_idx == 0: w *= smoothstep((v[:, 0] - p0[0]) * side, -0.5 * (r_in / 1.35), 0.25 * (r_in / 1.35))
                    if e_arr is not None: w = _diffuse_weights(w, e_arr, steps=8)
                    max_w = np.maximum(max_w, w); act = w > 1e-4
                    if np.any(act): v[act] = _rodrigues_weighted(v[act], p0, axis, w[act] * angle)
                    for ch in chain[seg_idx + 1:]:
                        if ch in sp: sp[ch] = _rodrigues_weighted(sp[ch][None, :], p0, axis, np.array([angle]))[0]
            if abs(ratio - 1.0) > 0.04:
                u_c, sub = (sp[b_n] - p0) / max(float(np.linalg.norm(sp[b_n] - p0)), 1e-9), [sp[k] for k in chain[seg_idx:] if k in sp]
                if len(sub) >= 2:
                    m_lim = _limb_mask(v, sub, others, sp, mid_x, side, len_s, r_in=r_in, r_out=r_out)
                    if is_arm and seg_idx == 2:
                        w_iso = smoothstep(((v - p0[None, :]) @ u_c) / len_s, -0.08, 0.22) * m_lim
                        if e_arr is not None: w_iso = _diffuse_weights(w_iso, e_arr, steps=5)
                        act = w_iso > 1e-4
                        if np.any(act): v[act] = p0[None, :] + (1.0 + w_iso[act] * (ratio - 1.0))[:, None] * (v[act] - p0[None, :])
                    else:
                        w_sc = np.clip(((v - p0[None, :]) @ u_c) / len_s, 0.0, 1.0) * m_lim
                        if e_arr is not None: w_sc = _diffuse_weights(w_sc, e_arr, steps=6)
                        dlen, act = (ratio - 1.0) * len_s, w_sc > 1e-4
                        if np.any(act): v[act] += (w_sc[act] * dlen)[:, None] * u_c[None, :]
                    dlen = (ratio - 1.0) * len_s
                    for ch in chain[seg_idx + 1:]:
                        if ch in sp: sp[ch] = sp[ch] + dlen * u_c
        if is_arm and tv is not None and all(k in sp and k in tp for k in chain[1:]):
            el_s, wr_s, tip_s, wr_t, tip_t = sp[chain[1]], sp[chain[2]], sp[chain[3]], tp[chain[2]], tp[chain[3]]
            lh_s, lh_t, l_fa = float(np.linalg.norm(tip_s - wr_s)), float(np.linalg.norm(tip_t - wr_t)), float(np.linalg.norm(wr_s - el_s))
            if lh_s > 1e-4 and lh_t > 1e-4 and l_fa > 1e-4 and float(np.dot((tip_s - wr_s) / lh_s, (tip_t - wr_t) / lh_t)) > 0.70:
                u_fa = (wr_s - el_s) / l_fa
                roll = hand3d.compute_forearm_roll(v, tv, wr_s, tip_s, wr_t, tip_t, u_fa, side=side)
                if abs(roll) > _MIN_POSE_RAD:
                    w_tw = smoothstep(((v - el_s[None, :]) @ u_fa) / l_fa, 0.25, 0.95) * _limb_mask(v, [el_s, wr_s, tip_s], others, sp, mid_x, side, l_fa, r_in=0.35 * l_fa, r_out=0.60 * l_fa)
                    if e_arr is not None: w_tw = _diffuse_weights(w_tw, e_arr, steps=4)
                    max_w = np.maximum(max_w, w_tw); act = w_tw > 1e-4
                    if np.any(act): v[act] = _rodrigues_weighted(v[act], wr_s, u_fa, w_tw[act] * roll)
                    sp[chain[3]] = _rodrigues_weighted(tip_s[None, :], wr_s, u_fa, np.array([roll]))[0]
    return (v, max_w) if return_limb_weight else v


def prerelax_limb_transitions(umeyama_v, posed_v, limb_w, edges, solve_cg_fn, arap_rhs_fn):
    """Run 1 fast ARAP solve pinning ``w < 0.05`` and ``w > 0.95`` so shoulder/armpit creases never bake in."""
    pv, uv, w = np.asarray(posed_v, dtype=np.float64).reshape(-1, 3), np.asarray(umeyama_v, dtype=np.float64).reshape(-1, 3), np.asarray(limb_w, dtype=np.float64).reshape(-1)
    n = len(pv)
    if n == 0 or len(uv) != n or len(w) != n or edges is None or not len(edges):
        return pv.copy()
    pinned = (w < 0.05) | (w > 0.95)
    if int(np.count_nonzero(~pinned)) < 4:
        return pv.copy()
    ew = np.full(len(edges), 1.0 / max(2.0 * float(len(edges)) / float(max(n, 1)), 1.0), dtype=np.float64)
    out = pv + solve_cg_fn(n, edges, 4.0 * arap_rhs_fn(uv, pv, edges, ew), np.where(pinned, 1e3, 0.02), 4.0, edge_weights=ew, max_iter=35)
    out[pinned] = pv[pinned]
    return out


def classify_body_parts_and_digits(verts, src_lm):
    """Segment body into part tags plus hand, finger (``>0.38*L_hand``), foot, and toe (``>0.55*L_foot``) masks."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n, sp = len(v), _pts_map(src_lm)[0]
    tags = np.full(n, PART_TORSO, dtype=np.int8)
    m = {k: np.zeros(n, dtype=bool) for k in ("hand_l", "hand_r", "finger_l", "finger_r", "foot_l", "foot_r", "toe_l", "toe_r")}
    if n == 0 or not sp:
        z = np.zeros(n, dtype=bool)
        return {**m, "hand_mask": z, "finger_mask": z, "foot_mask": z, "toe_mask": z, "digit_mask": z, "part_tags": tags}
    mid_x, h_sp = float(np.median(v[:, 0])), max(float(np.ptp(v[:, 2])), 1e-4)
    groin_z = float(sp["GROIN"][2]) if "GROIN" in sp else float(v[:, 2].min() + 0.47 * h_sp)
    neck_z = float(sp["NECK"][2]) if "NECK" in sp else float(v[:, 2].min() + 0.82 * h_sp)
    tags[(v[:, 2] >= neck_z) & (np.abs(v[:, 0] - mid_x) <= 0.22 * h_sp)] = PART_HEAD
    tags[(v[:, 2] < groin_z) & (v[:, 0] >= mid_x)] = PART_LEG_L; tags[(v[:, 2] < groin_z) & (v[:, 0] < mid_x)] = PART_LEG_R
    for side, ts, pid in ((1.0, "l", PART_ARM_L), (-1.0, "r", PART_ARM_R)):
        suf = "_" + ts.upper()
        pts_arm = [sp[k + suf] for k in ("SHOULDER", "ELBOW", "WRIST", "HAND_TIP") if (k + suf) in sp]
        leg_pts = [sp[k + suf] for k in ("HIP", "KNEE", "ANKLE") if (k + suf) in sp]
        d_leg = _polyline_distance(v, leg_pts) if len(leg_pts) >= 2 else np.full(n, np.inf)
        if len(pts_arm) >= 2:
            sh, el = pts_arm[0], pts_arm[1]; lu = max(float(np.linalg.norm(el - sh)), 1e-4); u_up = (el - sh) / lu
            r_arm, rp = _estimate_arm_radius(v, sh, u_up, lu, mid_x, side), _polyline_distance(v, pts_arm)
            tags[(rp <= 1.85 * r_arm) & (((v - sh[None, :]) @ u_up) >= 0.05 * lu) & ((v[:, 0] - mid_x) * side > 0.0) & (rp < d_leg)] = pid
        if ("WRIST" + suf) in sp and ("HAND_TIP" + suf) in sp:
            wr, tip = sp["WRIST" + suf], sp["HAND_TIP" + suf]; lh = float(np.linalg.norm(tip - wr))
            if lh > 1e-4:
                uh, rel = (tip - wr) / lh, v - wr[None, :]; al = rel @ uh
                hm = (al >= -0.08 * lh) & (al <= 1.25 * lh) & (np.linalg.norm(rel - al[:, None] * uh[None, :], axis=1) <= 0.65 * lh) & ((v[:, 0] - mid_x) * side > 0.0) & (_polyline_distance(v, [wr, tip]) < d_leg)
                m["hand_" + ts], m["finger_" + ts] = hm, hm & (al >= 0.38 * lh); tags[hm] = pid
        if ("ANKLE" + suf) in sp and ("TOE" + suf) in sp:
            ank, toe = sp["ANKLE" + suf], sp["TOE" + suf]; lf = float(np.linalg.norm(toe - ank))
            if lf > 1e-4:
                uf, rel = (toe - ank) / lf, v - ank[None, :]; al = rel @ uf
                fm = (v[:, 2] <= float(ank[2]) + 0.18 * lf) & (al >= -0.45 * lf) & (al <= 1.25 * lf) & (np.linalg.norm(rel - al[:, None] * uf[None, :], axis=1) <= 0.72 * lf) & ((v[:, 0] - mid_x) * side > -0.02 * h_sp)
                m["foot_" + ts], m["toe_" + ts] = fm, fm & (al >= 0.55 * lf)
    fm_all, tm_all = m["finger_l"] | m["finger_r"], m["toe_l"] | m["toe_r"]
    return {**m, "hand_mask": m["hand_l"] | m["hand_r"], "finger_mask": fm_all, "foot_mask": m["foot_l"] | m["foot_r"],
            "toe_mask": tm_all, "digit_mask": fm_all | tm_all, "part_tags": tags}


def filter_digit_and_axillary_corresp(verts, q_pts, w_data, parts_info, edges, tgt_lm=None, t_diag=1.0):
    """Guard against axillary arm<->torso cross-snaps and filter incoherent digit correspondences."""
    w = np.asarray(w_data, dtype=np.float64).copy()
    if not len(w) or not parts_info:
        return w
    tags, tp = parts_info.get("part_tags"), _pts_map(tgt_lm)[0]
    if tags is not None and tp:
        mid_x, torso_seg = float(np.median(verts[:, 0])), [tp[k] for k in ("GROIN", "NECK") if k in tp]
        if len(torso_seg) == 2:
            d_qt = _polyline_distance(q_pts, torso_seg)
            hws = [0.5 * abs(float(tp[a][0] - tp[b][0])) for a, b in (("CHEST_L", "CHEST_R"), ("WAIST_L", "WAIST_R"), ("HIP_OUT_L", "HIP_OUT_R")) if a in tp and b in tp]
            thw = float(np.median(hws)) if hws else 0.09 * t_diag
            for side, suf, aid in ((1.0, "_L", PART_ARM_L), (-1.0, "_R", PART_ARM_R)):
                ap = [tp[k + suf] for k in ("SHOULDER", "ELBOW", "WRIST", "HAND_TIP") if (k + suf) in tp]
                lp = [tp[k + suf] for k in ("HIP", "KNEE", "ANKLE") if (k + suf) in tp]
                if len(ap) >= 2:
                    d_qa, sh_z, is_a = _polyline_distance(q_pts, ap), float(ap[0][2]), tags == aid
                    w[is_a & (verts[:, 2] < sh_z - 0.015 * t_diag) & (d_qt < 0.85 * d_qa) & ((q_pts[:, 0] - mid_x) * side < 0.92 * thw)] = 0.0
                    if len(lp) >= 2:
                        w[is_a & (verts[:, 2] < float(torso_seg[0][2]) + 0.04 * t_diag) & (_polyline_distance(q_pts, lp) < 0.85 * d_qa)] = 0.0
                    w[(tags == PART_TORSO) & (verts[:, 2] < sh_z) & ((q_pts[:, 0] - mid_x) * side > thw + 0.018 * t_diag) & (d_qa < 0.75 * d_qt)] = 0.0
    d_ids, d_polys = parts_info.get("digit_ids"), parts_info.get("tgt_digit_polylines")
    if d_ids is not None and d_polys:
        for base_g in (1, 6):
            gids = [g for g in range(base_g, base_g + 5) if g in d_polys]
            if len(gids) < 2: continue
            sel = np.flatnonzero(np.isin(d_ids, gids) & (w > 1e-6))
            if not len(sel): continue
            dmat = np.column_stack([_polyline_distance(q_pts[sel], d_polys[g]) for g in gids])
            own = np.array([gids.index(int(g)) for g in d_ids[sel]], dtype=np.int64)
            d_own = dmat[np.arange(len(sel)), own]; dmat[np.arange(len(sel)), own] = np.inf
            w[sel[np.min(dmat, axis=1) < 0.92 * d_own]] = 0.0
    dm = parts_info.get("digit_mask")
    if dm is not None and np.any(dm) and edges is not None and len(edges):
        n, u, v, disp = len(verts), edges[:, 0], edges[:, 1], q_pts - verts
        deg = np.maximum(np.bincount(u, minlength=n) + np.bincount(v, minlength=n), 1)
        w_cur, d_sm = w.copy(), disp.copy()
        for _ in range(2):
            w_nb = np.bincount(u, weights=w_cur[v], minlength=n) + np.bincount(v, weights=w_cur[u], minlength=n)
            ok = w_nb > 1e-8
            if not np.any(ok): break
            nxt = d_sm.copy()
            for ax in range(3):
                nxt[ok, ax] = (np.bincount(u, weights=w_cur[v] * d_sm[v, ax], minlength=n) + np.bincount(v, weights=w_cur[u] * d_sm[u, ax], minlength=n))[ok] / w_nb[ok]
            d_sm, w_cur = nxt, np.maximum(w_cur, np.where(ok, 0.5 * w_nb / deg, 0.0))
        dev, d_act = np.linalg.norm(disp - d_sm, axis=1), dm & (w > 1e-4)
        if np.any(d_act):
            tol = max(0.008 * float(t_diag), 2.2 * float(np.median(dev[d_act])))
            w[d_act & ((dev > tol) | (np.sum(disp * d_sm, axis=1) < -1e-6 * (t_diag * t_diag)))] *= 0.10
    return w


def lock_digit_arap_scales(scale, parts_info):
    """Lock finger and toe ARAP scales to their hand/foot median so digits never collapse into thin spikes."""
    if not parts_info:
        return scale
    out = np.asarray(scale, dtype=np.float64).copy()
    for bk, dk in (("hand_l", "finger_l"), ("hand_r", "finger_r"), ("foot_l", "toe_l"), ("foot_r", "toe_r")):
        bm, dm = parts_info.get(bk), parts_info.get(dk)
        if bm is None or dm is None or not np.any(dm):
            continue
        ref = (bm & (~dm)) if int(np.count_nonzero(bm & (~dm))) >= 8 else bm
        if np.any(ref):
            sm = float(np.median(out[ref]))
            out[dm] = 0.80 * sm + 0.20 * np.clip(out[dm], 0.88 * sm, 1.12 * sm)
    return out


def compute_hand_blend_weights(verts, joints, edges=None):
    """Return ``(hand_mask, [(idx, weights), ...])`` for L/R hands with smooth wrist-collar falloff."""
    v, sp, n = np.asarray(verts, dtype=np.float64).reshape(-1, 3), _pts_map(joints)[0], len(verts)
    h_all, groups = np.zeros(n, dtype=bool), []
    if n == 0 or not sp:
        return h_all, groups
    mid_x = float(np.median(v[:, 0]))
    e_arr = np.asarray(edges, dtype=np.int64).reshape(-1, 2) if edges is not None and len(edges) else None
    for side, suf in ((1.0, "_L"), (-1.0, "_R")):
        if not ("WRIST" + suf in sp and "HAND_TIP" + suf in sp):
            continue
        wr, tip = sp["WRIST" + suf], sp["HAND_TIP" + suf]
        lh = float(np.linalg.norm(tip - wr))
        if lh < 1e-4:
            continue
        uh, rel = (tip - wr) / lh, v - wr[None, :]
        al = rel @ uh
        rp = np.linalg.norm(rel - al[:, None] * uh[None, :], axis=1)
        side_ok = (v[:, 0] - mid_x) * side > 0.0
        w = smoothstep(al / lh, -0.06, 0.16) * (1.0 - smoothstep(rp / lh, 0.48, 0.68)) * (1.0 - smoothstep(al / lh, 1.15, 1.32)) * side_ok
        if e_arr is not None:
            w = _diffuse_weights(w, e_arr, steps=3)
        hm = w > 0.12
        if int(np.count_nonzero(hm)) >= 12:
            h_all |= hm
            idx = np.flatnonzero(w > 0.02)
            groups.append((idx, w[idx]))
    return h_all, groups


def preserve_hands_similarity(v_cur, v_ref, hand_groups, umeyama_fn, apply_sim_fn):
    """Remove non-rigid shear/stretch from L/R hands after RBF by projecting onto nearest 3D similarity."""
    if not hand_groups:
        return v_cur
    out = v_cur.copy()
    for idx, hw in hand_groups:
        if len(idx) < 12:
            continue
        wn = hw / max(float(hw.sum()), 1e-12)
        s_h, r_h, t_h = umeyama_fn(v_ref[idx], v_cur[idx], weights=wn)
        s_h = float(np.clip(s_h, 0.72, 1.35))
        if float(np.linalg.det(r_h)) < 0.0:
            r_h = np.eye(3, dtype=np.float64)
        mu_r, mu_c = np.sum(wn[:, None] * v_ref[idx], axis=0), np.sum(wn[:, None] * v_cur[idx], axis=0)
        v_sim = apply_sim_fn(v_ref[idx], s_h, r_h, mu_c - s_h * (r_h @ mu_r))
        out[idx] = (1.0 - hw)[:, None] * v_cur[idx] + hw[:, None] * v_sim
    return out


def add_hand_similarity_terms(H, rhs, verts, aligned_ref, hand_groups, lam, umeyama_fn, apply_sim_fn, *, strength=0.85, lock_w=None):
    """Add per-hand 3D similarity anchor terms to block-SPD ``(H, rhs)`` so 2D SDF poses hands without crushing fingers."""
    for idx, hw in hand_groups:
        if len(idx) < 12:
            continue
        w_eff = hw if lock_w is None else hw * (1.0 - lock_w[idx])
        w_sum = float(w_eff.sum())
        if w_sum <= 1e-8:
            continue
        wn = w_eff / w_sum
        s_h, r_h, _t = umeyama_fn(aligned_ref[idx], verts[idx], weights=wn)
        s_h = float(np.clip(s_h, 0.68, 1.40))
        if float(np.linalg.det(r_h)) < 0.0:
            r_h = np.eye(3, dtype=np.float64)
        mu_r, mu_c = np.sum(wn[:, None] * aligned_ref[idx], axis=0), np.sum(wn[:, None] * verts[idx], axis=0)
        v_sim = apply_sim_fn(aligned_ref[idx], s_h, r_h, mu_c - s_h * (r_h @ mu_r))
        w_a = (float(strength) * float(lam)) * w_eff
        H[idx, 0, 0] += w_a; H[idx, 1, 1] += w_a; H[idx, 2, 2] += w_a
        rhs[idx] += w_a[:, None] * (v_sim - verts[idx])
