# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy facial open-loop classification, corner-anchored arc matching, 9-view cavities, and dense landmarks.

Zero ``bpy`` and zero SciPy dependencies. Works uniformly across open-loop heads, closed-socket
watertight heads, and the head sub-region of full-body character meshes.
"""

import numpy as np

from . import face_rig_mesh

_VIEW_DIRS_9 = np.array([
    [0.0, 1.0, 0.0], [0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [-1.0, 0.0, 0.0],
    [0.0, 0.0, 1.0], [0.0, 0.0, -1.0], [0.70710678, 0.70710678, 0.0],
    [-0.70710678, 0.70710678, 0.0], [0.0, 0.70710678, -0.70710678],
], dtype=np.float64)


def _lm_dict(lm):
    if not isinstance(lm, dict):
        return {}
    return {k: a for k, p in lm.get("points", lm).items()
            for a in (np.asarray(p, dtype=np.float64).reshape(-1),) if len(a) == 3 and np.all(np.isfinite(a))}


def build_head_frame(verts, lm_pts=None, forward=None):
    """Build orthonormal head frame ``(lat, fwd, up)`` and scalar spans from vertices & landmarks."""
    v, pts, up = np.asarray(verts, dtype=np.float64).reshape(-1, 3), _lm_dict(lm_pts), np.array([0.0, 0.0, 1.0])
    fwd = None
    if forward is not None:
        f = np.asarray(forward, dtype=np.float64).reshape(3); f = f - float(np.dot(f, up)) * up
        if float(np.linalg.norm(f)) > 1e-8: fwd = f / float(np.linalg.norm(f))
    if fwd is None and "NOSE_TIP" in pts:
        ref = pts.get("occiput")
        if ref is None and "EYE_L" in pts and "EYE_R" in pts: ref = 0.5 * (pts["EYE_L"] + pts["EYE_R"])
        elif ref is None and len(v): ref = np.mean(v, axis=0)
        if ref is not None:
            f = pts["NOSE_TIP"] - ref; f = f - float(np.dot(f, up)) * up
            if float(np.linalg.norm(f)) > 1e-8: fwd = f / float(np.linalg.norm(f))
    fwd = np.array([0.0, -1.0, 0.0]) if fwd is None else fwd
    lat = np.cross(up, fwd); lat /= max(float(np.linalg.norm(lat)), 1e-12)
    if not len(v):
        return {"lat": lat, "fwd": fwd, "up": up, "mid_lat": 0.0, "b_lo": 0.0, "b_hi": 1.0,
                "c_lo": 0.0, "c_hi": 1.0, "head_w": 1.0, "head_h": 1.0, "head_d": 1.0, "diag": 1.0}
    a, b, c = v @ lat, v @ up, v @ fwd
    a_lo, a_hi, b_lo, b_hi, c_lo, c_hi = float(a.min()), float(a.max()), float(b.min()), float(b.max()), float(c.min()), float(c.max())
    mid_a = (0.5 * float((pts["EYE_L"] + pts["EYE_R"]) @ lat) if ("EYE_L" in pts and "EYE_R" in pts)
             else (float(pts["NOSE_TIP"] @ lat) if "NOSE_TIP" in pts else 0.5 * (a_lo + a_hi)))
    return {"lat": lat, "fwd": fwd, "up": up, "mid_lat": mid_a, "b_lo": b_lo, "b_hi": b_hi, "c_lo": c_lo, "c_hi": c_hi,
            "head_w": max(a_hi - a_lo, 1e-6), "head_h": max(b_hi - b_lo, 1e-6), "head_d": max(c_hi - c_lo, 1e-6),
            "diag": max(float(np.linalg.norm(v.max(axis=0) - v.min(axis=0))), 1e-6)}


def _head_vnormals(v, t):
    n = np.zeros_like(v)
    if len(v) and len(t):
        fn = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
        for ax in range(3):
            w = fn[:, ax]
            n[:, ax] = np.bincount(t[:, 0], weights=w, minlength=len(v)) + np.bincount(t[:, 1], weights=w, minlength=len(v)) + np.bincount(t[:, 2], weights=w, minlength=len(v))
    lens = np.linalg.norm(n, axis=1); gd = lens > 1e-12
    n[gd] /= lens[gd, None]; n[~gd] = (0.0, 0.0, 1.0)
    return n


def classify_face_cavities(verts, tris, v_normals=None, matched_loops=None, head_frame=None, *, erode=True):
    """Classify interior face cavities (eye/mouth bags, behind open rims) via 9-view ortho Z-buffers (<5 ms)."""
    v, t = np.asarray(verts, dtype=np.float64).reshape(-1, 3), np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    n = len(v)
    if n < 16 or len(t) < 8:
        return np.zeros(n, dtype=bool)
    vn = _head_vnormals(v, t) if v_normals is None else np.asarray(v_normals, dtype=np.float64).reshape(n, 3)
    fr = head_frame if isinstance(head_frame, dict) else build_head_frame(v)
    basis, diag, res = np.stack([fr["lat"], fr["fwd"], fr["up"]], axis=0), fr["diag"], 96
    tau, tc = 0.018 * diag, v[t].mean(axis=1)
    cloud = (np.vstack([v, tc, 0.5 * (v[t[:, 0]] + v[t[:, 1]]), 0.5 * (v[t[:, 1]] + v[t[:, 2]]), 0.5 * (v[t[:, 2]] + v[t[:, 0]])])
             if len(t) <= 30000 else np.vstack([v, tc]))

    vis_cnt, zbuf = np.zeros(n, dtype=np.int32), np.empty((res, res), dtype=np.float64)
    for d_loc in _VIEW_DIRS_9:
        d = d_loc @ basis; d /= max(float(np.linalg.norm(d)), 1e-12)
        ref = fr["up"] if abs(float(np.dot(d, fr["up"]))) < 0.9 else fr["fwd"]
        rx = np.cross(ref, d); rx /= max(float(np.linalg.norm(rx)), 1e-12); ux = np.cross(d, rx)
        cu, cv, cz = cloud @ rx, cloud @ ux, cloud @ d
        u0, v0 = float(cu.min()), float(cv.min())
        inv_sp = float(res - 1) / max(float(cu.max()) - u0, float(cv.max()) - v0, 1e-6)
        ix, iy = np.clip(((cu - u0) * inv_sp).astype(np.int32), 0, res - 1), np.clip(((cv - v0) * inv_sp).astype(np.int32), 0, res - 1)
        zbuf.fill(-1e9); np.maximum.at(zbuf, (iy, ix), cz)
        vis_cnt += (((vn @ d) > 0.15) & (cz[:n] >= zbuf[iy[:n], ix[:n]] - tau)).astype(np.int32)

    cav = vis_cnt == 0
    same = face_rig_mesh.weld(v); wt = same[t]
    skin_parts = face_rig_mesh.parts(n, wt)
    if skin_parts and len(skin_parts[0]) >= 32:
        main_m = np.zeros(n, dtype=bool); main_m[skin_parts[0]] = True
        ext_t = wt[main_m[wt].all(axis=1) & (~cav[wt].any(axis=1))]
        if len(ext_t):
            ext_p = face_rig_mesh.parts(n, ext_t)
            if ext_p and len(ext_p[0]) >= int(0.45 * len(skin_parts[0])):
                keep_e = np.zeros(n, dtype=bool); keep_e[ext_p[0]] = True
                for isl in ext_p[1:]:
                    if len(isl) >= int(0.25 * len(skin_parts[0])): keep_e[isl] = True
                cav[main_m] |= ~keep_e[main_m]; cav = cav[same]
    cav[np.abs((v @ fr["lat"]) - fr["mid_lat"]) > 0.36 * fr["head_w"]] = False
    # Erode 1 topological ring so exterior eyelid/lip margins conform cleanly while deep bags stay protected.
    if erode:
        t_mix = cav[t].any(axis=1) & (~cav[t].all(axis=1))
        if np.any(t_mix):
            cav[t[t_mix].ravel()] = False

    if isinstance(matched_loops, dict):
        loop_all, fwd = np.zeros(n, dtype=bool), fr["fwd"]
        for key in ("EYE_LOOP_L", "EYE_LOOP_R", "MOUTH_LOOP"):
            lp = matched_loops.get(key)
            if lp is None or len(lp) < 3: continue
            lp_a = np.asarray(lp, dtype=np.int64); loop_all[lp_a] = True
            in_lp = np.zeros(n, dtype=bool); in_lp[lp_a] = True
            nb = np.zeros(n, dtype=bool); nb[t[in_lp[t].any(axis=1)].ravel()] = True
            cav |= nb & (~in_lp) & (((v - np.mean(v[lp_a], axis=0)[None, :]) @ fwd) < -0.002 * diag)
        cav[loop_all] = False
    return cav


def _classify_open_loops(loops, v, fr, pts, *, min_len=4):
    a, b, c = v @ fr["lat"], v @ fr["up"], v @ fr["fwd"]
    mid_a, hw, hh, hd, b_lo, b_hi, c_lo = fr["mid_lat"], fr["head_w"], fr["head_h"], fr["head_d"], fr["b_lo"], fr["b_hi"], fr["c_lo"]
    out, eye_l_r, eye_r_r, cands = {}, pts.get("EYE_L"), pts.get("EYE_R"), []
    for lp in loops:
        if len(lp) < min_len: continue
        la, lb, lc, ea, eb = float(a[lp].mean()), float(b[lp].mean()), float(c[lp].mean()), float(a[lp].max() - a[lp].min()), float(b[lp].max() - b[lp].min())
        if b_lo + 0.28 * hh < lb < b_hi - 0.16 * hh and lc > c_lo + 0.45 * hd and 0.04 * hw < ea < 0.44 * hw and eb < 0.34 * hh and abs(la - mid_a) > 0.04 * hw:
            cands.append((lp, la, lb, lc, ea))
    best_e = None
    for left in [e for e in cands if e[1] > mid_a]:
        for right in [e for e in cands if e[1] < mid_a]:
            sp = left[1] - right[1]
            if sp < 0.12 * hw or abs(left[1] + right[1] - 2.0 * mid_a) > 0.28 * sp or abs(left[2] - right[2]) > 0.22 * sp: continue
            if max(left[4], right[4]) > 1.75 * max(min(left[4], right[4]), 1e-6): continue
            sc = left[4] + right[4]
            if eye_l_r is not None and eye_r_r is not None:
                sc -= 2.5 * (float(np.linalg.norm(v[left[0]].mean(axis=0) - eye_l_r)) + float(np.linalg.norm(v[right[0]].mean(axis=0) - eye_r_r)))
            if best_e is None or sc > best_e[0]: best_e = (sc, left[0], right[0])
    if best_e is not None: out["EYE_LOOP_L"], out["EYE_LOOP_R"] = best_e[1], best_e[2]
    eye_b = (0.5 * (float(b[out["EYE_LOOP_L"]].mean()) + float(b[out["EYE_LOOP_R"]].mean())) if "EYE_LOOP_L" in out
             else (0.5 * float((eye_l_r + eye_r_r) @ fr["up"]) if (eye_l_r is not None and eye_r_r is not None) else None))
    used, best_m = {id(out[k]) for k in out}, None
    for lp in loops:
        if id(lp) in used or len(lp) < min_len: continue
        la, lb, lc, ea = float(a[lp].mean()), float(b[lp].mean()), float(c[lp].mean()), float(a[lp].max() - a[lp].min())
        if abs(la - mid_a) > 0.14 * hw or not (0.05 * hw < ea < 0.56 * hw) or lc < c_lo + 0.52 * hd or lb < b_lo + 0.06 * hh: continue
        if (eye_b is not None and lb >= eye_b - 0.04 * hh) or ("CHIN" in pts and lb < float(pts["CHIN"] @ fr["up"]) - 0.03 * hh): continue
        if best_m is None or lc > best_m[0]: best_m = (lc, lp)
    if best_m is not None: out["MOUTH_LOOP"] = best_m[1]
    used, best_n = {id(out[k]) for k in out}, None
    for lp in loops:
        if id(lp) in used or len(lp) < 6 or float(b[lp].mean()) > b_lo + 0.25 * hh: continue
        sp = float(a[lp].max() - a[lp].min()) + float(c[lp].max() - c[lp].min())
        if best_n is None or sp > best_n[0]: best_n = (sp, lp)
    if best_n is not None: out["NECK_OPENING"] = best_n[1]
    return out


def detect_face_loops(verts, tris, lm_pts, head_frame=None):
    """Identify semantic open-boundary loops (EYE_LOOP_L, EYE_LOOP_R, MOUTH_LOOP, NECK_OPENING) on welded skin."""
    v, t, pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3), np.asarray(tris, dtype=np.int64).reshape(-1, 3), _lm_dict(lm_pts)
    fr = head_frame if isinstance(head_frame, dict) else build_head_frame(v, pts)
    res = {"head_frame": fr, "same": np.arange(len(v), dtype=np.int64)}
    if len(v) < 12 or len(t) < 6:
        return res
    same = face_rig_mesh.weld(v); wt = same[t]; res["same"] = same
    skin_parts = face_rig_mesh.parts(len(v), wt)
    if skin_parts:
        sm = np.zeros(len(v), dtype=bool); sm[skin_parts[0]] = True
        open_lps = [lp for lp in face_rig_mesh.open_loops(wt) if sm[lp].all()]
    else:
        open_lps = face_rig_mesh.open_loops(wt)
    res.update(_classify_open_loops(open_lps, v, fr, pts, min_len=4))
    return res


def _split_upper_lower_arcs(pts_3d, lat_ax, up_ax):
    m, la, ub = len(pts_3d), pts_3d @ lat_ax, pts_3d @ up_ax
    i_min, i_max = int(np.argmin(la)), int(np.argmax(la))
    if i_min == i_max:
        idx = np.arange(m, dtype=np.int64); return idx, idx
    fwd_p, rev_p, cur = [i_min], [i_min], i_min
    while cur != i_max and len(fwd_p) <= m: cur = (cur + 1) % m; fwd_p.append(cur)
    cur = i_min
    while cur != i_max and len(rev_p) <= m: cur = (cur - 1) % m; rev_p.append(cur)
    a_i, b_i = np.array(fwd_p, dtype=np.int64), np.array(rev_p, dtype=np.int64)
    return (a_i, b_i) if float(ub[a_i].mean()) >= float(ub[b_i].mean()) else (b_i, a_i)


def _arc_params(arc_pts):
    if len(arc_pts) <= 1: return np.zeros(len(arc_pts), dtype=np.float64)
    cum = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(arc_pts, axis=0), axis=1))])
    return cum / float(cum[-1]) if float(cum[-1]) > 1e-9 else np.linspace(0.0, 1.0, len(arc_pts))


def _arc_sample_3d(arc_pts, s_query):
    if len(arc_pts) == 1: return np.repeat(arc_pts, len(s_query), axis=0)
    s_arc = _arc_params(arc_pts)
    return np.column_stack([np.interp(s_query, s_arc, arc_pts[:, ax]) for ax in range(3)])


def _extract_lip_seam_polyline(tgt_verts, fr, tgt_lm):
    pts = _lm_dict(tgt_lm)
    if "MOUTH_L" not in pts or "MOUTH_R" not in pts: return None
    lat, up, fwd = fr["lat"], fr["up"], fr["fwd"]
    pl, pr = pts["MOUTH_L"], pts["MOUTH_R"]
    al, ar = float(pl @ lat), float(pr @ lat); a_lo, a_hi = min(al, ar), max(al, ar); span = a_hi - a_lo
    if span < 1e-4: return None
    b_mid = 0.5 * float((pl + pr) @ up)
    b_up = float(pts["LIP_UPPER"] @ up) if "LIP_UPPER" in pts else (b_mid + 0.25 * span)
    b_dn = float(pts["LIP_LOWER"] @ up) if "LIP_LOWER" in pts else (b_mid - 0.25 * span)
    bm = max(0.35 * abs(b_up - b_dn), 0.14 * span)
    va, vb, vc = tgt_verts @ lat, tgt_verts @ up, tgt_verts @ fwd
    band = (vb >= min(b_up, b_dn) - bm) & (vb <= max(b_up, b_dn) + bm) & (vc >= fr["c_lo"] + 0.62 * fr["head_d"])
    if int(np.count_nonzero(band)) < 12: return None
    ba, bb, bc, bv = va[band], vb[band], vc[band], tgt_verts[band]
    edges, hsl, poly = np.linspace(a_lo, a_hi, 17), max(0.65 * span / 16.0, 0.04 * span), [pr if ar <= al else pl]
    for ai in edges[1:-1]:
        sl = np.abs(ba - ai) <= hsl
        if int(np.count_nonzero(sl)) < 3: continue
        sb, sc, sv_s = bb[sl], bc[sl], bv[sl]; um, dm = sb >= b_mid, sb <= b_mid
        if np.any(um) and np.any(dm):
            b_hi, b_lo = float(sb[um][int(np.argmax(sc[um]))]), float(sb[dm][int(np.argmax(sc[dm]))])
            bt = (sb >= min(b_lo, b_hi)) & (sb <= max(b_lo, b_hi))
            if np.any(bt): poly.append(sv_s[bt][int(np.argmin(sc[bt]))]); continue
        poly.append(sv_s[int(np.argmin(np.abs(sb - b_mid)))])
    poly.append(pl if ar <= al else pr); arr = np.stack(poly, axis=0)
    if len(arr) >= 4: arr[1:-1] = 0.25 * arr[:-2] + 0.5 * arr[1:-1] + 0.25 * arr[2:]
    return arr if len(arr) >= 3 else None


def match_face_loops(src_verts, src_loops, tgt_verts, tgt_loops, head_frame, *, tgt_lm=None, return_weights=False):
    """Corner-anchored upper/lower arc-length loop correspondence for open eyes and mouth."""
    sv, tv = np.asarray(src_verts, dtype=np.float64).reshape(-1, 3), np.asarray(tgt_verts, dtype=np.float64).reshape(-1, 3)
    fr = head_frame if isinstance(head_frame, dict) else build_head_frame(sv)
    lat, up = fr["lat"], fr["up"]
    s_same = src_loops.get("same") if isinstance(src_loops, dict) else None
    t_same = tgt_loops.get("same") if isinstance(tgt_loops, dict) else None
    acc_t, acc_w, matched_tgt_set, eye_s, eye_t = {}, {}, set(), [], []

    def _add(vi, pt, wv):
        vi = int(vi)
        acc_t[vi] = (acc_t[vi] + wv * pt) if vi in acc_t else (wv * pt)
        acc_w[vi] = (acc_w[vi] + wv) if vi in acc_w else wv

    for key in ("EYE_LOOP_L", "EYE_LOOP_R", "MOUTH_LOOP"):
        s_lp = src_loops.get(key) if isinstance(src_loops, dict) else None
        t_lp = tgt_loops.get(key) if isinstance(tgt_loops, dict) else None
        if s_lp is None or len(s_lp) < 4: continue
        s_pts = sv[s_lp]; su, sl = _split_upper_lower_arcs(s_pts, lat, up)
        if t_lp is not None and len(t_lp) >= 4:
            matched_tgt_set.update(int(x) for x in t_lp.tolist())
            if t_same is not None and len(t_same) == len(tv):
                matched_tgt_set.update(int(x) for x in np.flatnonzero(np.isin(t_same, t_lp)).tolist())
            t_pts = tv[t_lp]; tu, tl = _split_upper_lower_arcs(t_pts, lat, up)
            for si, ti in ((su, tu), (sl, tl)):
                for lk, qp in zip(si, _arc_sample_3d(t_pts[ti], _arc_params(s_pts[si]))):
                    _add(s_lp[lk], qp, 3.5)
            if key in ("EYE_LOOP_L", "EYE_LOOP_R"):
                for sp_p, tp_p in ((s_pts[su[0]], t_pts[tu[0]]), (s_pts[su[-1]], t_pts[tu[-1]]),
                                   (_arc_sample_3d(s_pts[su], np.array([0.5]))[0], _arc_sample_3d(t_pts[tu], np.array([0.5]))[0]),
                                   (_arc_sample_3d(s_pts[sl], np.array([0.5]))[0], _arc_sample_3d(t_pts[tl], np.array([0.5]))[0])):
                    eye_s.append(sp_p); eye_t.append(tp_p)
        elif key == "MOUTH_LOOP":
            seam = _extract_lip_seam_polyline(tv, fr, tgt_lm)
            if seam is not None:
                for si in (su, sl):
                    for lk, qp in zip(si, _arc_sample_3d(seam, _arc_params(s_pts[si]))):
                        _add(s_lp[lk], qp, 1.5)

    if s_same is not None and len(s_same) == len(sv) and acc_t:
        for vi in np.flatnonzero(np.isin(s_same, list(acc_t.keys()))):
            wid = int(s_same[vi])
            if int(vi) not in acc_t and wid in acc_t: acc_t[int(vi)], acc_w[int(vi)] = acc_t[wid].copy(), acc_w[wid]
    if acc_t:
        vidx = np.array(sorted(acc_t.keys()), dtype=np.int64)
        tgts, w_arr = np.stack([acc_t[int(i)] / acc_w[int(i)] for i in vidx], axis=0), np.array([min(acc_w[int(i)], 3.5) for i in vidx])
    else:
        vidx, tgts, w_arr = np.zeros(0, dtype=np.int64), np.zeros((0, 3)), np.zeros(0)
    es, et = (np.stack(eye_s, axis=0) if eye_s else np.zeros((0, 3))), (np.stack(eye_t, axis=0) if eye_t else np.zeros((0, 3)))
    return (vidx, tgts, matched_tgt_set, es, et, w_arr) if return_weights else (vidx, tgts, matched_tgt_set, es, et)


def _front_profile_dip(a, b, c, v, mid_a, half_a, b0, b1, front_cut):
    """Find deepest concave dip along the front-most exterior sagittal profile (immune to interior cavities)."""
    if b1 <= b0 + 1e-5:
        return None
    base = (np.abs(a - mid_a) <= half_a) & (b >= b0) & (b <= b1) & (c >= front_cut)
    if int(np.count_nonzero(base)) < 4:
        base = (np.abs(a - mid_a) <= 2.2 * half_a) & (b >= b0) & (b <= b1) & (c >= front_cut)
    if int(np.count_nonzero(base)) < 2:
        return None
    n_bins = min(6, max(3, int(np.count_nonzero(base)) // 2))
    edges, front_pts, front_c = np.linspace(b0, b1, n_bins + 1), [], []
    for bi in range(n_bins):
        sl = base & (b >= edges[bi]) & (b <= edges[bi + 1])
        if np.any(sl):
            k = int(np.argmax(c[sl]))
            front_pts.append(v[sl][k]); front_c.append(float(c[sl][k]))
    if not front_pts:
        return None
    fc = np.array(front_c, dtype=np.float64)
    keep = fc >= float(fc.max()) - max(0.35 * (b1 - b0), 3.0 * half_a)
    if np.any(keep):
        idx = np.flatnonzero(keep)
        return front_pts[int(idx[int(np.argmin(fc[idx]))])].copy()
    return front_pts[int(np.argmin(fc))].copy()


def extract_dense_face_landmarks(verts, tris, base_lm, head_frame=None, *, forward=None):
    """Extract dense character-agnostic facial landmarks (open eye corners/lids, nasion, subnasale, nose wings, jaw, ears)."""
    v, t, pts = np.asarray(verts, dtype=np.float64).reshape(-1, 3), np.asarray(tris, dtype=np.int64).reshape(-1, 3), _lm_dict(base_lm)
    out_pts, out_src = {}, {}
    if len(v) < 24 or not {"EYE_L", "EYE_R", "NOSE_TIP"} <= pts.keys():
        return out_pts, out_src
    fr = head_frame if isinstance(head_frame, dict) else build_head_frame(v, pts, forward=forward)
    lat, up, fwd = fr["lat"], fr["up"], fr["fwd"]
    a, b, c = v @ lat, v @ up, v @ fwd
    mid_a, hw, hd, c_lo = fr["mid_lat"], fr["head_w"], fr["head_d"], fr["c_lo"]
    eye_l, eye_r, nose = pts["EYE_L"], pts["EYE_R"], pts["NOSE_TIP"]
    eye_sp, eye_b, nose_b = max(float(np.linalg.norm(eye_l - eye_r)), 1e-4), 0.5 * float((eye_l + eye_r) @ up), float(nose @ up)
    chin_b = float(pts["CHIN"] @ up) if "CHIN" in pts else (nose_b - 1.05 * eye_sp)
    face_h, front_cut = max(eye_b - chin_b, 0.35 * eye_sp), c_lo + 0.55 * hd

    lps = detect_face_loops(v, t, pts, head_frame=fr) if len(t) >= 8 else {}
    for tag, key in (("L", "EYE_LOOP_L"), ("R", "EYE_LOOP_R")):
        lp = lps.get(key)
        if lp is not None and len(lp) >= 4:
            lp_p = v[lp]; ui, li = _split_upper_lower_arcs(lp_p, lat, up)
            p_in, p_out = (lp_p[ui[0]], lp_p[ui[-1]]) if tag == "L" else (lp_p[ui[-1]], lp_p[ui[0]])
            for k, val in (("EYE_IN_", p_in), ("EYE_OUT_", p_out),
                           ("EYE_TOP_", _arc_sample_3d(lp_p[ui], np.array([0.5]))[0]),
                           ("EYE_BOT_", _arc_sample_3d(lp_p[li], np.array([0.5]))[0])):
                out_pts[k + tag], out_src[k + tag] = val, "FOUND"

    eye_c, nose_c = min(float(eye_l @ fwd), float(eye_r @ fwd)), float(nose @ fwd)
    # Refine closed-mouth corners from topological mouth-cavity front rim when present (prevents chin-crease confusion).
    if "MOUTH_LOOP" not in lps and len(t) >= 24 and (nose_b - chin_b) > 0.20 * eye_sp:
        cav = classify_face_cavities(v, t, head_frame=fr)
        t_mix = cav[t].any(axis=1) & (~cav[t].all(axis=1))
        if np.any(t_mix):
            rim = np.zeros(len(v), dtype=bool); rim[t[t_mix].ravel()] = True; rim &= ~cav
            nc_h = nose_b - chin_b
            mr = rim & (b >= chin_b + 0.18 * nc_h) & (b <= min(nose_b - 0.24 * nc_h, nose_b - 0.18 * eye_sp)) & (c >= nose_c - 0.50 * eye_sp) & (np.abs(a - mid_a) <= 0.65 * eye_sp)
            if int(np.count_nonzero(mr)) >= 6 and float(a[mr].max() - a[mr].min()) >= 0.34 * eye_sp:
                rv, ra = v[mr], a[mr]
                out_pts["MOUTH_L"], out_src["MOUTH_L"] = rv[int(np.argmax(ra))].copy(), "FOUND"
                out_pts["MOUTH_R"], out_src["MOUTH_R"] = rv[int(np.argmin(ra))].copy(), "FOUND"
                pts["MOUTH_L"], pts["MOUTH_R"] = out_pts["MOUTH_L"], out_pts["MOUTH_R"]

    mouth_b = 0.5 * float((pts["MOUTH_L"] + pts["MOUTH_R"]) @ up) if ("MOUTH_L" in pts and "MOUTH_R" in pts) else (chin_b + 0.38 * face_h)
    nas = _front_profile_dip(a, b, c, v, mid_a, 0.06 * eye_sp, nose_b + 0.08 * eye_sp, eye_b + 0.25 * eye_sp, max(front_cut, eye_c - 0.20 * eye_sp))
    if nas is not None: out_pts["NASION"], out_src["NASION"] = nas, "FOUND"
    sub_lo = max(mouth_b + 0.20 * max(nose_b - mouth_b, 0.1 * eye_sp), nose_b - 0.34 * eye_sp)
    sub = _front_profile_dip(a, b, c, v, mid_a, 0.06 * eye_sp, sub_lo, nose_b - 0.03 * eye_sp, max(front_cut, nose_c - 0.32 * eye_sp))
    if sub is not None: out_pts["SUBNASALE"], out_src["SUBNASALE"] = sub, "FOUND"
    sub_b = float(out_pts["SUBNASALE"] @ up) if "SUBNASALE" in out_pts else (nose_b - 0.16 * eye_sp)
    # Anchor ear search strictly to head anatomy (chin..brow), never down on a clavicle bust!
    ear_band = (b >= chin_b + 0.15 * face_h) & (b <= eye_b + 0.60 * face_h) & (c >= c_lo + 0.15 * hd) & (c <= eye_c - 0.05 * eye_sp)
    for tag, side in (("L", 1.0), ("R", -1.0)):
        nw_m = ((a - mid_a) * side >= 0.12 * eye_sp) & ((a - mid_a) * side <= 0.30 * eye_sp) & (b >= sub_b - 0.04 * eye_sp) & (b <= nose_b + 0.04 * eye_sp) & (c >= front_cut)
        if int(np.count_nonzero(nw_m)) >= 3:
            out_pts["NOSE_WING_" + tag], out_src["NOSE_WING_" + tag] = v[nw_m][int(np.argmax(c[nw_m]))].copy(), "FOUND"
        jw_m = (b >= chin_b + 0.08 * max(mouth_b - chin_b, 0.1 * eye_sp)) & (b <= mouth_b + 0.08 * eye_sp) & (c >= c_lo + 0.35 * hd) & (c <= c_lo + 0.72 * hd) & ((a - mid_a) * side > 0.15 * hw)
        if int(np.count_nonzero(jw_m)) >= 3:
            out_pts["JAW_" + tag], out_src["JAW_" + tag] = v[jw_m][int(np.argmax(a[jw_m]) if side > 0 else np.argmin(a[jw_m]))].copy(), "FOUND"
        em = ear_band & ((a - mid_a) * side > 0.45 * eye_sp)
        if int(np.count_nonzero(em)) >= 6:
            ea, eb, ev = (a[em] - mid_a) * side, b[em], v[em]
            tip_i = int(np.argmax(ea))
            out_pts["EAR_TIP_" + tag], out_src["EAR_TIP_" + tag] = ev[tip_i].copy(), "FOUND"
            outer = ea >= 0.86 * float(ea[tip_i])
            if int(np.count_nonzero(outer)) >= 3:
                out_pts["EAR_TOP_" + tag], out_pts["EAR_BOT_" + tag] = ev[outer][int(np.argmax(eb[outer]))].copy(), ev[outer][int(np.argmin(eb[outer]))].copy()
                out_src["EAR_TOP_" + tag] = out_src["EAR_BOT_" + tag] = "FOUND"
    return out_pts, out_src


def fit_neck_cut_plane(tv, tt, tgt_loops):
    """Fit an upward-oriented sloped neck-cut plane ``(center, normal)`` for bust->head tapering."""
    lp = tgt_loops.get("NECK_OPENING") if isinstance(tgt_loops, dict) else None
    pts = tv[lp] if (lp is not None and len(lp) >= 6) else None
    z_lo, z_h = float(tv[:, 2].min()), max(float(np.ptp(tv[:, 2])), 1e-6)
    if pts is None or len(pts) < 6:
        cap = (tv[:, 2] <= z_lo + 0.08 * z_h) & (_head_vnormals(tv, tt)[:, 2] < -0.55)
        pts = tv[cap] if int(np.count_nonzero(cap)) >= 6 else None
    if pts is not None and len(pts) >= 6:
        c = np.mean(pts, axis=0)
        _, _, vt = np.linalg.svd(pts - c[None, :], full_matrices=False)
        n = -vt[-1] if vt[-1][2] < 0.0 else vt[-1]
        if n[2] >= 0.85:
            return c, n / max(float(np.linalg.norm(n)), 1e-12)
    return np.array([float(np.mean(tv[:, 0])), float(np.mean(tv[:, 1])), z_lo]), np.array([0.0, 0.0, 1.0])


def extract_face_guidance(verts_al, st, tv, tt, aligned_src_lm, tgt_lm, resolved):
    """Extract head cavity mask, open-loop constraints, eye RBF anchors, and target loops on HEAD or FULL_BODY."""
    n_s = len(verts_al)
    empty = (np.zeros(n_s, dtype=bool), np.zeros(0, dtype=np.int64), np.zeros((0, 3)), np.zeros(0),
             set(), np.zeros((0, 3)), np.zeros((0, 3)), np.zeros(0, dtype=bool), {})
    if resolved not in ("HEAD", "FULL_BODY") or n_s < 24 or len(st) < 12 or len(tv) < 24 or len(tt) < 12:
        return empty

    def _crop(v, t, lmp):
        if resolved == "HEAD": return v, t, np.arange(len(v), dtype=np.int64)
        hz = max(float(np.ptp(v[:, 2])), 1e-4)
        nz = float(lmp["NECK"][2]) if "NECK" in lmp else float(v[:, 2].min() + 0.80 * hz)
        keep = v[:, 2] >= nz - 0.03 * hz
        if int(np.count_nonzero(keep)) < 24: return v, t, np.arange(len(v), dtype=np.int64)
        idx = np.flatnonzero(keep); rm = np.full(len(v), -1, dtype=np.int64); rm[idx] = np.arange(len(idx), dtype=np.int64)
        sub_t = rm[t[keep[t].all(axis=1)]]
        return (v[idx], sub_t, idx) if len(sub_t) >= 12 else (v, t, np.arange(len(v), dtype=np.int64))

    s_pts, t_pts = aligned_src_lm.get("points", {}), tgt_lm.get("points", {})
    sv_h, st_h, s_map = _crop(verts_al, st, s_pts); tv_h, tt_h, t_map = _crop(tv, tt, t_pts)
    fr_s, fr_t = build_head_frame(sv_h, s_pts), build_head_frame(tv_h, t_pts)
    s_lps, t_lps = detect_face_loops(sv_h, st_h, s_pts, head_frame=fr_s), detect_face_loops(tv_h, tt_h, t_pts, head_frame=fr_t)
    s_cav_h = classify_face_cavities(sv_h, st_h, _head_vnormals(sv_h, st_h), matched_loops=s_lps, head_frame=fr_s)
    m_vi_h, m_tgts, m_tgt_h, er_s, er_t, m_w = match_face_loops(sv_h, s_lps, tv_h, t_lps, fr_t, tgt_lm=t_pts, return_weights=True)
    cav_full = np.zeros(n_s, dtype=bool); cav_full[s_map] = s_cav_h
    m_vi = s_map[m_vi_h] if len(m_vi_h) else np.zeros(0, dtype=np.int64)
    m_tgt_full = {int(t_map[i]) for i in m_tgt_h if 0 <= i < len(t_map)}
    for ek in ("EYE_LOOP_L", "EYE_LOOP_R"):
        tlp = t_lps.get(ek)
        if tlp is not None and len(tlp):
            m_tgt_full.update(int(t_map[i]) for i in tlp.tolist() if 0 <= i < len(t_map))
    eye_s = {int(s_map[i]) for ek in ("EYE_LOOP_L", "EYE_LOOP_R") if ek in s_lps and ek in t_lps for i in s_lps[ek].tolist()}
    eye_m = np.array([int(i) in eye_s for i in m_vi.tolist()], dtype=bool) if len(m_vi) else np.zeros(0, dtype=bool)
    t_lps_f = {k: (t_map[lp] if isinstance(lp, np.ndarray) and lp.ndim == 1 and k.endswith(("L", "R", "LOOP", "OPENING")) else lp) for k, lp in t_lps.items()}
    return cav_full, m_vi, m_tgts, m_w, m_tgt_full, er_s, er_t, eye_m, t_lps_f
