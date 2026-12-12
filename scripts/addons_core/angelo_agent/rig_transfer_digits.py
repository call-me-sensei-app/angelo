# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 5-finger per-digit detection, NMS clustering, and correspondence pairing (canonical -Y space)."""

import numpy as np

from . import char_conform_body3d as body3d

DIGIT_NAMES = ("THUMB", "INDEX", "MIDDLE", "RING", "PINKY")
_DEFAULT_DIGIT_RATIOS = {
    "THUMB": (0.48, 0.42, -0.06), "INDEX": (0.94, 0.22, 0.0),
    "MIDDLE": (1.00, 0.02, 0.0), "RING": (0.93, -0.17, 0.0), "PINKY": (0.78, -0.34, 0.0),
}


def _connected_components_subset(n_verts, edges, mask):
    active = np.flatnonzero(mask)
    if len(active) == 0:
        return []
    if edges is None or len(edges) == 0:
        return [active]
    e = np.asarray(edges, dtype=np.int64).reshape(-1, 2)
    e = e[mask[e[:, 0]] & mask[e[:, 1]]]
    parent = np.arange(n_verts, dtype=np.int64)

    def _find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in e:
        ra, rb = _find(int(a)), _find(int(b))
        if ra != rb:
            parent[rb] = ra
    groups = {}
    for vi in active:
        groups.setdefault(_find(int(vi)), []).append(int(vi))
    return [np.array(idxs, dtype=np.int64) for idxs in groups.values()]


def _hand_local_frame(verts, wrist, tip, elbow=None, side=1.0):
    """Build right-handed hand basis ``(u_len, u_rad, u_pal)`` in canonical -Y-facing space (``u_rad`` toward thumb)."""
    hv = tip - wrist
    lh = float(np.linalg.norm(hv))
    if lh < 1e-5:
        return None
    u_len = hv / lh
    rel = verts - wrist[None, :]
    al = rel @ u_len
    perp = rel - al[:, None] * u_len[None, :]
    rp = np.linalg.norm(perp, axis=1)
    palm_sel = (al >= 0.12 * lh) & (al <= 0.78 * lh) & (rp <= 0.62 * lh)

    ref = np.array([0.0, -1.0, 0.0], dtype=np.float64)
    if abs(float(np.dot(ref, u_len))) > 0.88:
        ref = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    e1 = ref - float(np.dot(ref, u_len)) * u_len
    e1 /= max(float(np.linalg.norm(e1)), 1e-12)
    e2 = np.cross(u_len, e1)

    u_rad, u_pal = e1, e2
    if int(np.count_nonzero(palm_sel)) >= 12:
        q = np.column_stack([perp[palm_sel] @ e1, perp[palm_sel] @ e2])
        q -= np.mean(q, axis=0, keepdims=True)
        vals, vecs = np.linalg.eigh((q.T @ q) / float(len(q)))
        if vals[1] > 1.35 * max(vals[0], 1e-12):
            maj = vecs[0, 1] * e1 + vecs[1, 1] * e2
            mn = np.linalg.norm(maj)
            if mn > 1e-8:
                u_rad = maj / mn
                u_pal = np.cross(u_len, u_rad)

    if float(u_rad[1]) > 0.15 or (abs(float(u_rad[1])) <= 0.15 and elbow is not None and float(u_rad[2]) < 0.0):
        u_rad = -u_rad
    u_pal = np.cross(u_len, u_rad)
    pn = float(np.linalg.norm(u_pal))
    if pn > 1e-8:
        u_pal /= pn
    return lh, u_len, u_rad, u_pal


def _cluster_finger_peaks(pts, al, rad, lh, hand_mask=None):
    """1D peak clustering along radial width ``rad`` with greedy prominence NMS (min sep ``>= 0.11 * lh``)."""
    distal = (al >= 0.50 * lh) & (al <= 1.25 * lh) & (np.abs(rad) <= 0.65 * lh)
    if hand_mask is not None:
        distal &= hand_mask
    idx = np.flatnonzero(distal)
    if len(idx) < 8:
        return []
    r_vals, a_vals = rad[idx], al[idx]
    order = np.argsort(r_vals, kind="stable")
    r_s, a_s, i_s = r_vals[order], a_vals[order], idx[order]
    n_bins = 28
    lo, hi = float(r_s[0]), float(r_s[-1])
    if hi - lo < 0.08 * lh:
        return []
    edges_b = np.linspace(lo, hi, n_bins + 1)
    max_a = np.full(n_bins, -1.0, dtype=np.float64)
    best_v = np.full(n_bins, -1, dtype=np.int64)
    for bi in range(n_bins):
        m = (r_s >= edges_b[bi]) & (r_s <= edges_b[bi + 1] if bi == n_bins - 1 else r_s < edges_b[bi + 1])
        if np.any(m):
            loc = int(np.argmax(a_s[m]))
            max_a[bi], best_v[bi] = float(a_s[m][loc]), int(i_s[m][loc])
    raw = []
    for bi in range(n_bins):
        if max_a[bi] > 0.0 and max_a[bi] >= (max_a[bi - 1] if bi > 0 else -1.0) and max_a[bi] >= (max_a[bi + 1] if bi < n_bins - 1 else -1.0):
            raw.append((float(rad[best_v[bi]]), float(al[best_v[bi]]), pts[best_v[bi]].copy()))
    raw.sort(key=lambda item: -item[1])
    kept, min_sep = [], 0.11 * lh
    for item in raw:
        if all(abs(item[0] - k[0]) >= min_sep for k in kept):
            kept.append(item)
        if len(kept) == 4:
            break
    kept.sort(key=lambda item: -item[0])
    return kept


def detect_hand_digits(verts, edges, landmarks, *, override_tips=None):
    """Detect per-finger tips/knuckles and per-vertex digit IDs (``0=non-digit, 1..5=L, 6..10=R``) in canonical space.

    Only tags per-vertex ``digit_ids`` on hands with genuinely separated digits (``>= 4`` FOUND/OVERRIDE)
    so 3-finger cartoon hands, mittens, and fused fingers are never sliced with false seams.
    """
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n = len(v)
    digit_ids = np.zeros(n, dtype=np.int8)
    points, knuckles, sources = {}, {}, {}
    sp = body3d._pts_map(landmarks)[0]
    overrides = override_tips if isinstance(override_tips, dict) else {}
    if n == 0 or not sp:
        return {"points": points, "knuckles": knuckles, "sources": sources, "digit_ids": digit_ids}

    h_span = max(float(np.ptp(v[:, 2])), 0.1)
    mid_x = float(np.median(v[:, 0]))
    for side, tag, base_id in ((1.0, "L", 1), (-1.0, "R", 6)):
        wk, tk, ek = "WRIST_" + tag, "HAND_TIP_" + tag, "ELBOW_" + tag
        if wk not in sp or tk not in sp:
            continue
        wrist, tip = sp[wk].copy(), sp[tk].copy()
        lh_raw = float(np.linalg.norm(tip - wrist))
        if lh_raw < 0.03 * h_span or lh_raw > 0.24 * h_span:
            el = sp.get(ek)
            if el is None:
                continue
            fd = wrist - el
            fn = float(np.linalg.norm(fd))
            if fn < 1e-5:
                continue
            fd /= fn
            rel_w = v - wrist[None, :]
            al_w = rel_w @ fd
            rp_w = np.linalg.norm(rel_w - al_w[:, None] * fd[None, :], axis=1)
            loc_m = (al_w >= 0.02 * h_span) & (al_w <= 0.18 * h_span) & (rp_w <= 0.08 * h_span)
            if not np.any(loc_m):
                continue
            loc_idx = np.flatnonzero(loc_m)
            tip = v[loc_idx[int(np.argmax(al_w[loc_idx]))]].copy()
        frame = _hand_local_frame(v, wrist, tip, elbow=sp.get(ek), side=side)
        if frame is None:
            continue
        lh, u_len, u_rad, u_pal = frame
        if lh < 0.025 * h_span or lh > 0.24 * h_span:
            continue
        rel = v - wrist[None, :]
        al, rad, pal = rel @ u_len, rel @ u_rad, rel @ u_pal
        hand_m = (
            ((v[:, 0] - mid_x) * side > -0.02 * lh)
            & (al >= 0.04 * lh)
            & (al <= 1.25 * lh)
            & (np.hypot(rad, pal) <= 0.72 * lh)
            & (np.linalg.norm(rel, axis=1) <= 1.38 * lh)
        )
        # Isolate the wrist-connected hand component(s) so nearby thigh/torso vertices never bleed into hanging A-pose hands.
        if edges is not None and len(edges) > 0 and np.any(hand_m):
            h_comps = _connected_components_subset(n, edges, hand_m)
            if len(h_comps) > 1:
                palm_c = wrist + (0.35 * lh) * u_len
                c_wrist = min(h_comps, key=lambda c: float(np.min(np.linalg.norm(v[c] - palm_c[None, :], axis=1))))
                keep_m = np.zeros(n, dtype=bool)
                keep_m[c_wrist] = True
                for c in h_comps:
                    if c is c_wrist:
                        continue
                    d_palm = float(np.min(np.linalg.norm(v[c] - palm_c[None, :], axis=1)))
                    if d_palm <= 0.55 * lh and float(np.max(np.linalg.norm(v[c] - wrist[None, :], axis=1))) <= 1.35 * lh:
                        keep_m[c] = True
                hand_m = keep_m
        comps = [
            c for c in _connected_components_subset(n, edges, hand_m & (al >= 0.46 * lh))
            if len(c) >= 4 and float(np.max(al[c])) >= 0.62 * lh and float(np.ptp(al[c])) >= 0.14 * lh
        ]
        comp_stats = []
        for c in comps:
            a_max = float(np.max(al[c]))
            cap = c[al[c] >= a_max - 0.03 * lh]
            tip_pt = np.mean(v[cap], axis=0) if len(cap) else v[c[int(np.argmax(al[c]))]]
            comp_stats.append((float(np.mean(rad[c])), a_max, tip_pt.copy(), c))
        comp_stats.sort(key=lambda it: -it[0])
        thumb_comps = [
            c for c in _connected_components_subset(n, edges, hand_m & (al >= 0.14 * lh) & (al <= 0.78 * lh) & (rad >= 0.22 * lh))
            if len(c) >= 4 and float(np.max(rad[c])) >= 0.26 * lh and float(np.ptp(al[c]) + np.ptp(rad[c])) >= 0.10 * lh
        ]
        found_tips = {}

        if len(comp_stats) >= 5:
            comp_stats.sort(key=lambda it: -len(it[3]))
            for d_name, item in zip(DIGIT_NAMES, sorted(comp_stats[:5], key=lambda it: -it[0])):
                found_tips[d_name] = (item[2], "FOUND")
        elif len(comp_stats) == 4:
            for d_name, item in zip(DIGIT_NAMES[1:], comp_stats):
                found_tips[d_name] = (item[2], "FOUND")
            if thumb_comps:
                t_best = max(thumb_comps, key=lambda c: float(np.max(rad[c])))
                ti = t_best[int(np.argmax(rad[t_best] + 0.6 * al[t_best]))]
                found_tips["THUMB"] = (v[ti].copy(), "FOUND")
        else:
            peaks = _cluster_finger_peaks(v, al, rad, lh, hand_mask=hand_m)
            if len(peaks) >= 4:
                for d_name, pk in zip(DIGIT_NAMES[1:], peaks[:4]):
                    found_tips[d_name] = (pk[2], "FOUND")
            if thumb_comps:
                t_best = max(thumb_comps, key=lambda c: float(np.max(rad[c])))
                ti = t_best[int(np.argmax(rad[t_best] + 0.6 * al[t_best]))]
                found_tips["THUMB"] = (v[ti].copy(), "FOUND")
        found_tips = {k: val for k, val in found_tips.items() if float(np.linalg.norm(val[0] - wrist)) <= 1.38 * lh}

        n_real = 0
        for d_name in DIGIT_NAMES:
            key = f"{d_name}_TIP_{tag}"
            if key in overrides and overrides[key] is not None:
                points[key], sources[key] = np.asarray(overrides[key], dtype=np.float64).reshape(3), "OVERRIDE"
                n_real += 1
            elif d_name in found_tips:
                points[key], sources[key] = found_tips[d_name]
                n_real += 1
            else:
                ra, rw, rp_o = _DEFAULT_DIGIT_RATIOS[d_name]
                points[key] = wrist + (ra * lh) * u_len + (rw * lh) * u_rad + (rp_o * lh) * u_pal
                sources[key] = "GUESSED"
            k_frac = 0.22 if d_name == "THUMB" else 0.42
            knuckles[f"{d_name}_KNUCKLE_{tag}"] = wrist + k_frac * (points[key] - wrist)

        if n_real >= 4:
            cand_m = hand_m & ((al >= 0.34 * lh) | ((al >= 0.14 * lh) & (rad >= 0.20 * lh)))
            cand_idx = np.flatnonzero(cand_m)
            if len(cand_idx):
                c_pts = v[cand_idx]
                dists = np.empty((len(cand_idx), 5), dtype=np.float64)
                for di, d_name in enumerate(DIGIT_NAMES):
                    a, b = knuckles[f"{d_name}_KNUCKLE_{tag}"], points[f"{d_name}_TIP_{tag}"]
                    ab = b - a
                    l2 = max(float(np.dot(ab, ab)), 1e-12)
                    t_seg = np.clip(((c_pts - a[None, :]) @ ab) / l2, 0.0, 1.12)
                    proj = a[None, :] + t_seg[:, None] * ab[None, :]
                    dists[:, di] = np.linalg.norm(c_pts - proj, axis=1)
                best_d = np.argmin(dists, axis=1)
                min_dist = dists[np.arange(len(cand_idx)), best_d]
                keep = min_dist <= 0.24 * lh
                digit_ids[cand_idx[keep]] = (base_id + best_d[keep]).astype(np.int8)

    return {"points": points, "knuckles": knuckles, "sources": sources, "digit_ids": digit_ids}


def build_digit_landmark_pairs(src_digits, tgt_digits, *, weight=1.6):
    """Build matched source->target finger correspondence pairs for 3D conform guidance."""
    sp, ss = src_digits.get("points", {}), src_digits.get("sources", {})
    tp, ts = tgt_digits.get("points", {}), tgt_digits.get("sources", {})
    pairs = []
    for key in sorted(set(sp) & set(tp)):
        if ss.get(key) in ("FOUND", "OVERRIDE") and ts.get(key) in ("FOUND", "OVERRIDE"):
            pairs.append({
                "name": "digit_" + key.lower(),
                "source": [float(c) for c in sp[key]], "target": [float(c) for c in tp[key]],
                "weight": float(weight),
            })
    return pairs
