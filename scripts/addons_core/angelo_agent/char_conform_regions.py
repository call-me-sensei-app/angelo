# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy anatomical region locks, per-part error breakdown, heatmap RGBA, and island grouping.

Zero ``bpy``, zero SciPy, and zero ``ui_text`` dependencies.
"""

import numpy as np

LOCK_REGIONS = ("FACE", "HANDS", "FEET", "EARS", "NECK_SEAM")
LOCK_BEHAVIORS = ("PRESERVE_SHAPE", "PIN_WORLD")
REGION_BUCKETS = (
    "head", "cranium", "eyes", "nose", "mouth", "cheeks_jaw",
    "ears", "neck", "torso", "arms", "hands", "legs", "feet",
)


def _lm_points(landmarks):
    raw = landmarks.get("points", landmarks) if isinstance(landmarks, dict) else {}
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, val in raw.items():
        arr = np.asarray(val, dtype=np.float64).reshape(-1)
        if len(arr) == 3 and np.all(np.isfinite(arr)):
            out[str(k)] = arr.copy()
    return out


def _smoothstep(x, e0, e1):
    t = np.clip((np.asarray(x, dtype=np.float64) - float(e0)) / max(float(e1) - float(e0), 1e-9), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _sphere_mask(v, center, r_in, r_out):
    d = np.linalg.norm(v - np.asarray(center, dtype=np.float64)[None, :], axis=1)
    return 1.0 - _smoothstep(d, r_in, max(r_out, r_in + 1e-6))


def _segment_dist(v, a, b):
    pa, pb = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    ab = pb - pa
    l2 = float(np.dot(ab, ab))
    if l2 < 1e-12:
        return np.linalg.norm(v - pa[None, :], axis=1)
    t = np.clip(((v - pa[None, :]) @ ab) / l2, 0.0, 1.0)
    return np.linalg.norm(v - (pa[None, :] + t[:, None] * ab[None, :]), axis=1)


def _polyline_dist(v, pts):
    best = np.full(len(v), np.inf, dtype=np.float64)
    for a, b in zip(pts[:-1], pts[1:]):
        best = np.minimum(best, _segment_dist(v, a, b))
    return best


def _head_metrics(v, pts, region):
    lo, hi = v.min(axis=0), v.max(axis=0)
    dz = max(float(hi[2] - lo[2]), 1e-6)
    is_head = str(region or "").upper() == "HEAD" or ("GROIN" not in pts and "ANKLE_L" not in pts and "KNEE_L" not in pts and dz < 0.55)
    crown_z = float(pts["crown"][2]) if "crown" in pts else (float(pts["HEAD_TOP"][2]) if "HEAD_TOP" in pts else float(hi[2]))
    chin_z, neck_pt, floor_h = (float(pts["CHIN"][2]) if "CHIN" in pts else None), pts.get("neck_base", pts.get("NECK")), (0.45 if is_head else 0.08) * dz
    if chin_z is not None and crown_z > chin_z + 1e-4:
        head_h = max(crown_z - chin_z, floor_h)
    elif neck_pt is not None and crown_z > float(neck_pt[2]) + 1e-4:
        head_h = max((crown_z - float(neck_pt[2])) * 0.85, floor_h)
    else:
        head_h = dz if is_head else 0.135 * dz
    hxy = v[v[:, 2] >= crown_z - 1.05 * head_h]
    hxy = hxy if len(hxy) >= 8 else v
    head_c = np.array([float(np.median(hxy[:, 0])), float(np.median(hxy[:, 1])), crown_z - 0.50 * head_h], dtype=np.float64)
    fwd = np.array([0.0, -1.0, 0.0], dtype=np.float64)
    if "NOSE_TIP" in pts:
        cand = pts["NOSE_TIP"] - head_c; cand[2] = 0.0
        cn = float(np.linalg.norm(cand))
        if cn > 1e-4: fwd = cand / cn
    return head_c, head_h, crown_z, is_head, fwd


def _mask_face(v, pts, head_c, head_h, fwd):
    found = [pts[k] for k in ("EYE_L", "EYE_R", "NOSE_TIP", "CHIN", "MOUTH_L", "MOUTH_R", "LIP_UPPER", "LIP_LOWER", "cheek_l", "cheek_r") if k in pts]
    if found:
        arr = np.stack(found, axis=0)
        fc, span = np.mean(arr, axis=0), np.maximum(arr.max(axis=0) - arr.min(axis=0), 0.25 * head_h)
        rel = v - fc[None, :]
        ed = np.sqrt((rel[:, 0] / max(0.58 * float(span[0]), 0.34 * head_h)) ** 2
                     + (rel[:, 1] / max(0.75 * float(span[1]), 0.36 * head_h)) ** 2
                     + (rel[:, 2] / max(0.62 * float(span[2]), 0.38 * head_h)) ** 2)
        w = 1.0 - _smoothstep(ed, 0.85, 1.25)
    else:
        rel = v - head_c[None, :]
        w = 1.0 - _smoothstep(np.hypot(rel[:, 0] / (0.42 * head_h), rel[:, 2] / (0.46 * head_h)), 0.80, 1.20)
    return np.clip(w * _smoothstep((v - head_c[None, :]) @ fwd, -0.05 * head_h, 0.14 * head_h), 0.0, 1.0)


def _mask_hands(v, pts, body_h, mid_x):
    w, used = np.zeros(len(v), dtype=np.float64), False
    for tag in ("L", "R"):
        wk, tk, ek = f"WRIST_{tag}", f"HAND_TIP_{tag}", f"ELBOW_{tag}"
        if wk not in pts or (tk not in pts and ek not in pts): continue
        wrist = pts[wk]
        tip = pts[tk] if tk in pts else (wrist + 0.48 * (wrist - pts[ek]))
        seg = tip - wrist
        hlen, u = max(float(np.linalg.norm(seg)), 0.06 * body_h), seg / max(float(np.linalg.norm(seg)), 1e-8)
        d_rad, along = _segment_dist(v, wrist, wrist + u * (hlen * 1.25)), (v - wrist[None, :]) @ u
        w_a = _smoothstep(along, -0.18 * hlen, 0.10 * hlen) * (1.0 - _smoothstep(along, 1.20 * hlen, 1.55 * hlen))
        w_r = 1.0 - _smoothstep(d_rad, max(0.55 * hlen, 0.045 * body_h), max(0.95 * hlen, 0.08 * body_h))
        w, used = np.maximum(w, w_a * w_r), True
    if not used:
        lo, hi = v.min(axis=0), v.max(axis=0)
        dx = max(float(hi[0] - lo[0]), 1e-6)
        if dx > 0.45 * body_h:
            w_x = _smoothstep(np.abs(v[:, 0] - mid_x), 0.36 * dx, 0.43 * dx)
            w_z = _smoothstep(v[:, 2], lo[2] + 0.34 * body_h, lo[2] + 0.40 * body_h) * (1.0 - _smoothstep(v[:, 2], lo[2] + 0.84 * body_h, lo[2] + 0.90 * body_h))
            w = np.maximum(w, w_x * w_z)
    return np.clip(w, 0.0, 1.0)


def _mask_feet(v, pts, body_h, mid_x):
    lo, w, used = v.min(axis=0), np.zeros(len(v), dtype=np.float64), False
    for tag, sign in (("L", 1.0), ("R", -1.0)):
        ak = f"ANKLE_{tag}"
        if ak not in pts: continue
        ankle = pts[ak]
        w_z = 1.0 - _smoothstep(v[:, 2], float(ankle[2]) - 0.008 * body_h, float(ankle[2]) + 0.036 * body_h)
        side_ok = _smoothstep((v[:, 0] - mid_x) * sign, -0.02 * body_h, 0.015 * body_h)
        fpts = [pts[k] for k in (ak, f"HEEL_{tag}", f"BALL_{tag}", f"TOE_{tag}") if k in pts]
        w_r = (1.0 - _smoothstep(_polyline_dist(v, fpts), 0.065 * body_h, 0.115 * body_h)) if len(fpts) >= 2 else (
            1.0 - _smoothstep(np.hypot(v[:, 0] - ankle[0], v[:, 1] - ankle[1]), 0.11 * body_h, 0.17 * body_h)
        )
        w, used = np.maximum(w, w_z * side_ok * w_r), True
    if not used and body_h > 0.55:
        w = 1.0 - _smoothstep(v[:, 2], float(lo[2]) + 0.055 * body_h, float(lo[2]) + 0.095 * body_h)
    return np.clip(w, 0.0, 1.0)


def _mask_ears(v, pts, head_c, head_h):
    w = np.zeros(len(v), dtype=np.float64)
    for ek, sign in (("ear_l", 1.0), ("ear_r", -1.0)):
        pt = pts.get(ek, head_c + np.array([sign * 0.44 * head_h, 0.02 * head_h, 0.02 * head_h]))
        w = np.maximum(w, _sphere_mask(v, pt, 0.14 * head_h, 0.28 * head_h))
    return np.clip(w, 0.0, 1.0)


def _mask_neck_seam(v, pts, head_c, head_h, is_head):
    lo, hi = v.min(axis=0), v.max(axis=0)
    dz = max(float(hi[2] - lo[2]), 1e-6)
    npt = pts.get("neck_base", pts.get("NECK"))
    if npt is None:
        npt = np.array([head_c[0], head_c[1], float(lo[2]) + (0.08 if is_head else 0.82) * dz], dtype=np.float64)
    w_z = 1.0 - _smoothstep(np.abs(v[:, 2] - float(npt[2])), 0.12 * head_h, 0.28 * head_h)
    w_r = 1.0 - _smoothstep(np.hypot(v[:, 0] - float(npt[0]), v[:, 1] - float(npt[1])), 0.45 * head_h, 0.72 * head_h)
    return np.clip(w_z * w_r, 0.0, 1.0)


def compute_lock_region_mask(verts, landmarks, lock_regions):
    """Build smooth ``[0, 1]`` per-vertex lock weights from extracted landmarks with soft blend collars."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    wanted = {str(r).strip().upper() for r in (lock_regions or ()) if r} & set(LOCK_REGIONS)
    if len(v) == 0 or not wanted:
        return np.zeros(len(v), dtype=np.float64)
    pts = _lm_points(landmarks)
    reg_hint = landmarks.get("region", "AUTO") if isinstance(landmarks, dict) else "AUTO"
    lo, hi = v.min(axis=0), v.max(axis=0)
    body_h, mid_x = max(float(hi[2] - lo[2]), 1e-6), float(np.median(v[:, 0]))
    head_c, head_h, _cz, is_head, fwd = _head_metrics(v, pts, reg_hint)
    w = np.zeros(len(v), dtype=np.float64)
    if "FACE" in wanted: w = np.maximum(w, _mask_face(v, pts, head_c, head_h, fwd))
    if "HANDS" in wanted: w = np.maximum(w, _mask_hands(v, pts, body_h, mid_x))
    if "FEET" in wanted: w = np.maximum(w, _mask_feet(v, pts, body_h, mid_x))
    if "EARS" in wanted: w = np.maximum(w, _mask_ears(v, pts, head_c, head_h))
    if "NECK_SEAM" in wanted: w = np.maximum(w, _mask_neck_seam(v, pts, head_c, head_h, is_head))
    return np.clip(w, 0.0, 1.0)


def _classify_vertex_buckets(v, pts, region):
    n, reg_u = len(v), str(region or "FULL_BODY").upper()
    lo, hi = v.min(axis=0), v.max(axis=0)
    dz, mid_x = max(float(hi[2] - lo[2]), 1e-6), float(np.median(v[:, 0]))
    head_c, head_h, crown_z, is_head, fwd = _head_metrics(v, pts, reg_u)
    reg_u = ("HEAD" if is_head else "FULL_BODY") if reg_u == "AUTO" else reg_u
    labels = np.full(n, "cranium" if reg_u == "HEAD" else "torso", dtype=object)
    neck_pt = pts.get("neck_base", pts.get("NECK"))
    neck_z = float(neck_pt[2]) if neck_pt is not None else float(lo[2]) + (0.12 if reg_u == "HEAD" else 0.82) * dz
    groin_z = float(pts["GROIN"][2]) if "GROIN" in pts else float(lo[2]) + 0.47 * dz
    if reg_u in ("FULL_BODY", "BODY"):
        labels[v[:, 2] < groin_z] = "legs"
        labels[_mask_feet(v, pts, dz, mid_x) >= 0.5] = "feet"
        arm_m = np.zeros(n, dtype=bool)
        for tag, sign in (("L", 1.0), ("R", -1.0)):
            chain = [pts[k] for k in (f"SHOULDER_{tag}", f"ELBOW_{tag}", f"WRIST_{tag}") if k in pts]
            if len(chain) >= 2:
                sh_x = abs(float(pts[f"SHOULDER_{tag}"][0]) - mid_x)
                arm_m |= (_polyline_dist(v, chain) <= 0.09 * dz) & (((v[:, 0] - mid_x) * sign) >= max(0.75 * sh_x, 0.05 * dz))
        if not np.any(arm_m) and float(hi[0] - lo[0]) > 0.42 * dz:
            arm_m = (np.abs(v[:, 0] - mid_x) > 0.24 * float(hi[0] - lo[0])) & (v[:, 2] >= groin_z - 0.10 * dz) & (v[:, 2] <= neck_z + 0.02 * dz)
        labels[arm_m] = "arms"
        labels[_mask_hands(v, pts, dz, mid_x) >= 0.5] = "hands"
    labels[_mask_neck_seam(v, pts, head_c, head_h, reg_u == "HEAD") >= 0.45] = "neck"
    if reg_u in ("FULL_BODY", "HEAD"):
        in_h = v[:, 2] >= ((float(lo[2]) + 0.14 * dz) if reg_u == "HEAD" else (neck_z + 0.14 * head_h))
        labels[in_h] = "head" if reg_u == "FULL_BODY" else "cranium"
        front_m = in_h & (((v - head_c[None, :]) @ fwd) > 0.02 * head_h)
        chin_z = float(pts["CHIN"][2]) if "CHIN" in pts else (crown_z - 0.95 * head_h)
        eye_z = float(0.5 * (pts["EYE_L"][2] + pts["EYE_R"][2])) if ("EYE_L" in pts and "EYE_R" in pts) else (crown_z - 0.46 * head_h)
        labels[front_m & (v[:, 2] >= chin_z - 0.08 * head_h) & (v[:, 2] <= eye_z - 0.04 * head_h)] = "cheeks_jaw"
        labels[in_h & (_mask_ears(v, pts, head_c, head_h) >= 0.45)] = "ears"
        for ek in ("EYE_L", "EYE_R"):
            if ek in pts: labels[front_m & (np.linalg.norm(v - pts[ek][None, :], axis=1) <= 0.18 * head_h)] = "eyes"
        m_pts = [pts[k] for k in ("MOUTH_L", "MOUTH_R", "LIP_UPPER", "LIP_LOWER") if k in pts]
        if m_pts: labels[front_m & (np.linalg.norm(v - np.mean(np.stack(m_pts), axis=0)[None, :], axis=1) <= 0.17 * head_h)] = "mouth"
        if "NOSE_TIP" in pts: labels[front_m & (np.linalg.norm(v - pts["NOSE_TIP"][None, :], axis=1) <= 0.15 * head_h)] = "nose"
    return labels


def compute_region_errors(verts, per_vert_mm, landmarks, region="FULL_BODY"):
    """Partition per-vertex errors into semantic body/face buckets and extract top hotspots."""
    v, err = np.asarray(verts, dtype=np.float64).reshape(-1, 3), np.asarray(per_vert_mm, dtype=np.float64).reshape(-1)
    if len(v) == 0 or len(err) != len(v):
        return {"region_errors": {}, "worst_region": "", "top_hotspots": []}
    err = np.where(np.isfinite(err), np.maximum(err, 0.0), 0.0)
    labels, region_errors = _classify_vertex_buckets(v, _lm_points(landmarks), region), {}
    for part in REGION_BUCKETS:
        idx = np.flatnonzero(labels == part)
        if len(idx) == 0: continue
        vals = err[idx]; w_vi = int(idx[int(np.argmax(vals))])
        region_errors[part] = {
            "mean_mm": round(float(np.mean(vals)), 3), "p95_mm": round(float(np.percentile(vals, 95)), 3),
            "max_mm": round(float(np.max(vals)), 3), "vertex_count": int(len(idx)),
            "worst_point": [round(float(c), 5) for c in v[w_vi]],
        }
    worst = max(region_errors, key=lambda p: (region_errors[p]["p95_mm"], region_errors[p]["mean_mm"], region_errors[p]["max_mm"])) if region_errors else ""
    diag = max(float(np.linalg.norm(v.max(axis=0) - v.min(axis=0))), 1e-4)
    min_sep2, hotspots, kept = (0.04 * diag) ** 2, [], []
    for vi in np.argsort(-err, kind="stable"):
        mm = float(err[vi])
        if mm <= 1e-4 or len(hotspots) >= 8: break
        pt = v[vi]
        if any(float(np.sum((pt - prev) ** 2)) < min_sep2 for prev in kept): continue
        kept.append(pt)
        hotspots.append({"region": str(labels[vi]), "mm": round(mm, 3), "point": [round(float(c), 5) for c in pt]})
    return {"region_errors": region_errors, "worst_region": worst, "top_hotspots": hotspots}


def error_mm_to_rgba(per_vert_mm, lock_weights=None):
    """Map per-vertex surface errors (mm) and optional lock weights to ``(N, 4)`` float32 RGBA."""
    err = np.asarray(per_vert_mm, dtype=np.float64).reshape(-1)
    n = len(err)
    if n == 0:
        return np.zeros((0, 4), dtype=np.float32)
    e = np.where(np.isfinite(err), np.maximum(err, 0.0), 0.0)
    c0, c1, c2, c3, c_lk = (np.array([0.12, 0.78, 0.36]), np.array([0.52, 0.85, 0.24]),
                            np.array([0.98, 0.62, 0.14]), np.array([0.92, 0.14, 0.14]), np.array([0.20, 0.58, 0.96]))
    t0, t1, t2 = np.clip(e, 0.0, 1.0), np.clip((e - 1.0) * 0.5, 0.0, 1.0), np.clip((e - 3.0) * 0.5, 0.0, 1.0)
    rgb = np.where((e < 1.0)[:, None], c0 + (c1 - c0) * t0[:, None],
                   np.where((e < 3.0)[:, None], c1 + (c2 - c1) * t1[:, None], c2 + (c3 - c2) * t2[:, None]))
    if lock_weights is not None:
        lw = np.clip(np.asarray(lock_weights, dtype=np.float64).reshape(-1), 0.0, 1.0)
        if len(lw) == n: rgb = rgb * (1.0 - lw[:, None]) + c_lk[None, :] * lw[:, None]
    rgba = np.ones((n, 4), dtype=np.float32)
    rgba[:, :3] = np.clip(rgb, 0.0, 1.0).astype(np.float32)
    return rgba


def group_rigid_islands(verts, edges, *, is_teeth=False, overlap_eps=0.002):
    """Split rigid attachment verts into connected units (merging concentric overlapping shells; jaw Z-split for teeth)."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    n = len(v)
    if n == 0 or edges is None or len(edges) == 0:
        return [np.arange(n, dtype=np.int64)]
    parent = list(range(n))

    def _find(uf, x):
        while uf[x] != x:
            uf[x] = uf[uf[x]]; x = uf[x]
        return x

    for a, b in np.asarray(edges, dtype=np.int64).reshape(-1, 2):
        ra, rb = _find(parent, int(a)), _find(parent, int(b))
        if ra != rb: parent[rb] = ra
    comp = {}
    for i in range(n): comp.setdefault(_find(parent, i), []).append(i)
    islands = [np.array(g, dtype=np.int64) for g in comp.values()]
    if len(islands) <= 1:
        return islands
    if is_teeth:
        cz = np.array([float(v[u, 2].mean()) for u in islands], dtype=np.float64)
        if float(np.ptp(cz)) > 0.006:
            order = np.argsort(cz, kind="stable")
            cut = int(np.argmax(np.diff(cz[order]))) + 1
            return [np.concatenate([islands[i] for i in order[:cut]]), np.concatenate([islands[i] for i in order[cut:]])]
        return [np.arange(n, dtype=np.int64)]
    k = len(islands)
    los = [v[idx].min(axis=0) - float(overlap_eps) for idx in islands]
    his = [v[idx].max(axis=0) + float(overlap_eps) for idx in islands]
    uf = list(range(k))
    for i in range(k):
        for j in range(i + 1, k):
            if np.all(los[i] <= his[j]) and np.all(los[j] <= his[i]):
                ri, rj = _find(uf, i), _find(uf, j)
                if ri != rj: uf[rj] = ri
    merged = {}
    for i in range(k): merged.setdefault(_find(uf, i), []).append(islands[i])
    return [np.concatenate(parts) for parts in merged.values()]
