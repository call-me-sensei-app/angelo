# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Foot orientation, connected-component isolation, and multi-island companion merging (NO_NUMPY_OK)."""

from collections import deque
import math

from ...char_measure_math import infer_landmarks

CARDINAL_FRAMES = {
    "-Y": ((0.0, -1.0), (1.0, 0.0)),
    "+Y": ((0.0, 1.0), (-1.0, 0.0)),
    "+X": ((1.0, 0.0), (0.0, 1.0)),
    "-X": ((-1.0, 0.0), (0.0, -1.0)),
}


def _unit2(vec, fallback=(0.0, -1.0)):
    import numpy as np

    a = np.asarray(vec, dtype=np.float64).reshape(2)
    n = float(np.linalg.norm(a))
    if n < 1e-8 or not math.isfinite(n):
        return np.asarray(fallback, dtype=np.float64)
    return a / n


def _snap_cardinal_if_close(fwd, tol_deg=12.0):
    """Snap near-cardinal unit vectors to exact cardinal axes; preserve oblique yaw (30°/45°)."""
    import numpy as np

    f = _unit2(fwd)
    cos_tol = math.cos(math.radians(float(tol_deg)))
    best_lbl, best_dot = None, -2.0
    for lbl, (cf, _) in CARDINAL_FRAMES.items():
        d = float(f[0] * cf[0] + f[1] * cf[1])
        if d > best_dot:
            best_dot, best_lbl = d, lbl
    if best_dot >= cos_tol and best_lbl is not None:
        cf, cl = CARDINAL_FRAMES[best_lbl]
        return np.asarray(cf, dtype=np.float64), np.asarray(cl, dtype=np.float64), best_lbl
    left = np.array([-f[1], f[0]], dtype=np.float64)
    return f, left, "CUSTOM"


def _pca_major_xy(pts):
    """Return unit 2D major principal axis of ``pts[:, :2]`` oriented toward the lower-Z (toe) end."""
    import numpy as np

    xy = np.asarray(pts[:, :2], dtype=np.float64)
    if len(xy) < 4:
        return np.array([0.0, -1.0], dtype=np.float64), 0.0
    centered = xy - np.mean(xy, axis=0, keepdims=True)
    cov = (centered.T @ centered) / max(1, len(xy))
    eigvals, eigvecs = np.linalg.eigh(cov)
    idx = int(np.argmax(eigvals))
    axis = _unit2(eigvecs[:, idx])
    ratio = float(eigvals[idx] / max(1e-12, float(eigvals[1 - idx]))) if eigvals[idx] > 1e-12 else 1.0

    proj = centered @ axis
    neg_m, pos_m = proj < 0.0, proj >= 0.0
    if np.any(neg_m) and np.any(pos_m):
        z_neg = float(np.percentile(pts[neg_m, 2], 90))
        z_pos = float(np.percentile(pts[pos_m, 2], 90))
        if z_neg < z_pos - 0.002:
            axis = -axis
        elif abs(z_neg - z_pos) <= 0.002:
            z0 = float(np.min(pts[:, 2]))
            zh = max(0.02, float(np.ptp(pts[:, 2])))
            hi = pts[pts[:, 2] >= z0 + 0.65 * zh]
            lo = pts[pts[:, 2] <= z0 + 0.30 * zh]
            if len(hi) >= 2 and len(lo) >= 2:
                d_xy = np.median(lo[:, :2], axis=0) - np.median(hi[:, :2], axis=0)
                if float(d_xy[0] * axis[0] + d_xy[1] * axis[1]) < 0.0:
                    axis = -axis
    return axis, ratio


def _connected_components_subset(n_verts, edges, subset_mask):
    """Return connected vertex-index arrays inside ``subset_mask`` ordered largest-first."""
    import numpy as np

    subset_idx = np.flatnonzero(subset_mask)
    if len(subset_idx) == 0:
        return []
    in_sub = np.zeros(n_verts, dtype=bool)
    in_sub[subset_idx] = True
    adj = [[] for _ in range(n_verts)]
    if edges is not None and len(edges) > 0:
        e_arr = np.asarray(edges, dtype=np.int64)
        valid = (
            (e_arr[:, 0] >= 0) & (e_arr[:, 0] < n_verts)
            & (e_arr[:, 1] >= 0) & (e_arr[:, 1] < n_verts)
        )
        e_arr = e_arr[valid]
        keep = in_sub[e_arr[:, 0]] & in_sub[e_arr[:, 1]]
        for a, b in e_arr[keep]:
            ia, ib = int(a), int(b)
            adj[ia].append(ib)
            adj[ib].append(ia)

    visited = np.zeros(n_verts, dtype=bool)
    comps = []
    for start in subset_idx:
        s = int(start)
        if visited[s]:
            continue
        q = deque([s])
        visited[s] = True
        comp = []
        while q:
            u = q.popleft()
            comp.append(u)
            for nb in adj[u]:
                if not visited[nb]:
                    visited[nb] = True
                    q.append(nb)
        comps.append(np.asarray(comp, dtype=np.int64))
    comps.sort(key=len, reverse=True)
    return comps


def _extract_3d_anchor(bone_anchors, *keys):
    import numpy as np

    if not isinstance(bone_anchors, dict):
        return None
    for k in keys:
        val = bone_anchors.get(k)
        if isinstance(val, (list, tuple)) and len(val) >= 3:
            return np.asarray(val[:3], dtype=np.float64)
    return None


def _is_standalone_foot_mesh(v, h):
    """Distinguish a standalone foot/shoe/pair mesh from an upright figurine or full humanoid."""
    import numpy as np

    if len(v) < 6 or h <= 1e-6 or h >= 0.45:
        return False
    z0 = float(np.min(v[:, 2]))
    xy_max = max(float(np.ptp(v[:, 0])), float(np.ptp(v[:, 1])))
    upper = v[v[:, 2] >= z0 + 0.55 * h]
    lower = v[v[:, 2] <= z0 + 0.35 * h]
    if len(upper) >= 6 and len(lower) >= 6:
        up_span = max(float(np.ptp(upper[:, 0])), float(np.ptp(upper[:, 1])))
        lo_span = max(float(np.ptp(lower[:, 0])), float(np.ptp(lower[:, 1])))
        if up_span > lo_span * 1.35 and h > lo_span * 1.4:
            return False
    return xy_max > 0.85 * h


def _are_laterally_separated_pair(v, c0, c1, left_axis):
    """True iff ``c0`` and ``c1`` are genuinely separated Left/Right feet rather than stacked upper+sole or tiny trinkets (B4/R4)."""
    import numpy as np

    if len(c1) < 6:
        return False
    fwd_axis = np.array([float(left_axis[1]), -float(left_axis[0])], dtype=np.float64)
    p0 = v[c0, 0] * left_axis[0] + v[c0, 1] * left_axis[1]
    p1 = v[c1, 0] * left_axis[0] + v[c1, 1] * left_axis[1]
    f0 = v[c0, 0] * fwd_axis[0] + v[c0, 1] * fwd_axis[1]
    f1 = v[c1, 0] * fwd_axis[0] + v[c1, 1] * fwd_axis[1]
    lo0, hi0 = float(np.min(p0)), float(np.max(p0))
    lo1, hi1 = float(np.min(p1)), float(np.max(p1))
    w0, w1 = max(1e-4, hi0 - lo0), max(1e-4, hi1 - lo1)
    l0, l1 = max(1e-4, float(np.ptp(f0))), max(1e-4, float(np.ptp(f1)))
    if min(w0, w1) < 0.40 * max(w0, w1) or min(l0, l1) < 0.45 * max(l0, l1):
        return False
    overlap = max(0.0, min(hi0, hi1) - max(lo0, lo1))
    sep = abs(float(np.median(p0)) - float(np.median(p1)))
    return overlap <= 0.25 * min(w0, w1) and sep >= 0.70 * max(0.04, w0, w1)


def _merge_companion_islands(v, primary, all_comps, *, pad_xy=0.025, left_axis=None, mid_xy=None, side_sign=None):
    """Merge companion islands (toenails, shoe soles, laces) whose centroids fall inside ``primary``'s foot bounds (B4)."""
    import numpy as np

    p_pts = v[primary]
    x_lo, x_hi = float(np.min(p_pts[:, 0])) - pad_xy, float(np.max(p_pts[:, 0])) + pad_xy
    y_lo, y_hi = float(np.min(p_pts[:, 1])) - pad_xy, float(np.max(p_pts[:, 1])) + pad_xy
    mask = np.zeros(len(v), dtype=bool)
    mask[primary] = True
    for c in all_comps:
        if len(c) == 0:
            continue
        med = np.median(v[c, :2], axis=0)
        if not (x_lo <= float(med[0]) <= x_hi and y_lo <= float(med[1]) <= y_hi):
            continue
        if left_axis is not None and mid_xy is not None and side_sign is not None:
            proj = (float(med[0]) - float(mid_xy[0])) * float(left_axis[0]) + (float(med[1]) - float(mid_xy[1])) * float(left_axis[1])
            if proj * float(side_sign) < -0.005:
                continue
        mask[c] = True
    return mask


def _infer_single_foot_side(pts, fwd, left_axis):
    """Infer LEFT (+1) vs RIGHT (-1) on a standalone foot from medial-hallux distal length asymmetry."""
    import numpy as np

    proj_f = pts[:, 0] * fwd[0] + pts[:, 1] * fwd[1]
    proj_l = pts[:, 0] * left_axis[0] + pts[:, 1] * left_axis[1]
    l_mid = float(np.median(proj_l))
    hw = max(0.015, 0.5 * float(np.ptp(proj_l)))
    u_left = (proj_l - l_mid) / hw
    neg_side = proj_f[u_left < -0.22]
    pos_side = proj_f[u_left > 0.22]
    if len(neg_side) >= 3 and len(pos_side) >= 3:
        if float(np.percentile(pos_side, 96)) > float(np.percentile(neg_side, 96)) + 0.004:
            return "RIGHT", -1.0
    return "LEFT", 1.0


def resolve_facing_frame(verts, edges=None, *, is_standalone=False, facing_axis="AUTO", bone_anchors=None):
    """Resolve continuous ``(fwd_xy, left_xy, axis_label)`` for a standalone foot or upright humanoid."""
    import numpy as np

    axis = str(facing_axis or "AUTO").upper()
    if axis in CARDINAL_FRAMES:
        cf, cl = CARDINAL_FRAMES[axis]
        return np.asarray(cf, dtype=np.float64), np.asarray(cl, dtype=np.float64), axis

    v = np.asarray(verts, dtype=np.float64)
    if len(v) < 4:
        cf, cl = CARDINAL_FRAMES["-Y"]
        return np.asarray(cf, dtype=np.float64), np.asarray(cl, dtype=np.float64), "-Y"

    if is_standalone:
        comps = [c for c in _connected_components_subset(len(v), edges, np.ones(len(v), dtype=bool)) if len(c) >= 6]
        if len(comps) >= 2:
            f0, _ = _pca_major_xy(v[comps[0]])
            # R4: Search comps[1:] for the largest laterally separated partner (handles unequal multi-part shoe pairs!).
            for cand in comps[1:]:
                f1, _ = _pca_major_xy(v[cand])
                if float(np.dot(f0, f1)) < 0.0:
                    f1 = -f1
                fwd_avg = _unit2(f0 + f1, fallback=f0)
                left_cand = np.array([-fwd_avg[1], fwd_avg[0]], dtype=np.float64)
                if _are_laterally_separated_pair(v, comps[0], cand, left_cand):
                    return _snap_cardinal_if_close(fwd_avg)
        fwd_pca, _ = _pca_major_xy(v)
        return _snap_cardinal_if_close(fwd_pca)

    fl = _extract_3d_anchor(bone_anchors, "foot_l", "ankle_l")
    fr = _extract_3d_anchor(bone_anchors, "foot_r", "ankle_r")
    tl = _extract_3d_anchor(bone_anchors, "toe_l")
    tr = _extract_3d_anchor(bone_anchors, "toe_r")
    if fl is not None and fr is not None:
        lv = fl[:2] - fr[:2]
        if float(np.linalg.norm(lv)) > 0.02:
            left = _unit2(lv)
            fwd = np.array([left[1], -left[0]], dtype=np.float64)
            ft_vecs = []
            if tl is not None and float(np.linalg.norm(tl[:2] - fl[:2])) > 0.015:
                ft_vecs.append(_unit2(tl[:2] - fl[:2]))
            if tr is not None and float(np.linalg.norm(tr[:2] - fr[:2])) > 0.015:
                ft_vecs.append(_unit2(tr[:2] - fr[:2]))
            if ft_vecs and float(np.dot(_unit2(np.mean(ft_vecs, axis=0), fallback=fwd), fwd)) < 0.0:
                fwd = -fwd
            return _snap_cardinal_if_close(fwd)

    z0 = float(np.min(v[:, 2]))
    h = max(0.05, float(np.ptp(v[:, 2])))
    low_mask = v[:, 2] <= z0 + 0.14 * h
    comps = [c for c in _connected_components_subset(len(v), edges, low_mask) if len(c) >= 6]
    max_foot_span = max(0.28, 0.30 * h)
    compact = [c for c in comps if max(float(np.ptp(v[c, 0])), float(np.ptp(v[c, 1]))) <= max_foot_span][:2]
    per_foot_dirs = []
    for c in compact:
        sub = v[c]
        ank = sub[sub[:, 2] >= z0 + 0.055 * h]
        sol = sub[sub[:, 2] <= z0 + 0.032 * h]
        if len(ank) >= 3 and len(sol) >= 3:
            d_xy = np.median(sol[:, :2], axis=0) - np.median(ank[:, :2], axis=0)
            if float(np.linalg.norm(d_xy)) > 0.010:
                per_foot_dirs.append(_unit2(d_xy))
                continue
        pca_dir, ratio = _pca_major_xy(sub)
        if ratio > 1.3:
            per_foot_dirs.append(pca_dir)

    if per_foot_dirs:
        ref = per_foot_dirs[0]
        aligned = [d if float(np.dot(d, ref)) >= 0.0 else -d for d in per_foot_dirs]
        return _snap_cardinal_if_close(_unit2(np.mean(aligned, axis=0), fallback=ref))

    ankle = v[(v[:, 2] >= z0 + 0.055 * h) & (v[:, 2] <= z0 + 0.13 * h)]
    sole = v[v[:, 2] <= z0 + 0.03 * h]
    if len(ankle) >= 4 and len(sole) >= 4:
        d_xy = np.median(sole[:, :2], axis=0) - np.median(ankle[:, :2], axis=0)
        if float(np.linalg.norm(d_xy)) > 0.012:
            return _snap_cardinal_if_close(d_xy)

    upper = v[v[:, 2] >= z0 + 0.50 * h]
    ref = upper if len(upper) >= 8 else v
    lbl = "+X" if float(np.ptp(ref[:, 1])) > float(np.ptp(ref[:, 0])) * 1.15 else "-Y"
    cf, cl = CARDINAL_FRAMES[lbl]
    return np.asarray(cf, dtype=np.float64), np.asarray(cl, dtype=np.float64), lbl


def resolve_facing_axis(verts, *, is_standalone=False, facing_axis="AUTO", bone_anchors=None, edges=None):
    """Resolve facing axis label (``-Y``, ``+Y``, ``+X``, ``-X``, or ``CUSTOM`` for oblique yaw)."""
    _fwd, _left, lbl = resolve_facing_frame(
        verts, edges=edges, is_standalone=is_standalone, facing_axis=facing_axis, bone_anchors=bone_anchors,
    )
    return lbl


def detect_foot_masks(verts, edges, *, side="BOTH", facing_axis="AUTO", bone_anchors=None):
    """Identify standalone, paired-feet, or bilateral humanoid foot masks (merging toenail/shoe islands, B4)."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    if len(v) < 6:
        return [], 0.0, False

    lm = infer_landmarks(v, edges, bone_anchors=bone_anchors)
    h = lm["height_m"]
    z0 = float(lm["z_min"])
    side_u = str(side or "BOTH").upper()

    is_standalone = _is_standalone_foot_mesh(v, h)
    fwd, left_axis, _ = resolve_facing_frame(
        v, edges=edges, is_standalone=is_standalone, facing_axis=facing_axis, bone_anchors=bone_anchors,
    )

    if is_standalone:
        comps = _connected_components_subset(len(v), edges, np.ones(len(v), dtype=bool))
        major = [c for c in comps if len(c) >= 6]
        # Find the largest island genuinely laterally separated from major[0] (handles both single stacked shoe
        # and unequal-density multi-part shoe pairs where the 2 largest islands belong to one shoe, B4/Low).
        partner = next(
            (c for c in major[1:] if _are_laterally_separated_pair(v, major[0], c, left_axis)),
            None,
        )
        if partner is not None:
            c0, c1 = major[0], partner
            p0 = float(np.median(v[c0, 0] * left_axis[0] + v[c0, 1] * left_axis[1]))
            p1 = float(np.median(v[c1, 0] * left_axis[0] + v[c1, 1] * left_axis[1]))
            left_c, right_c = (c0, c1) if p0 >= p1 else (c1, c0)
            mid_xy = 0.5 * (np.median(v[left_c, :2], axis=0) + np.median(v[right_c, :2], axis=0))
            out = []
            if side_u in ("BOTH", "LEFT"):
                out.append(("LEFT", 1.0, _merge_companion_islands(v, left_c, comps, left_axis=left_axis, mid_xy=mid_xy, side_sign=1.0)))
            if side_u in ("BOTH", "RIGHT"):
                out.append(("RIGHT", -1.0, _merge_companion_islands(v, right_c, comps, left_axis=left_axis, mid_xy=mid_xy, side_sign=-1.0)))
            return out, z0, True

        # Single standalone foot or shoe (all islands — upper, sole, laces, toenails — deform together!).
        if side_u == "RIGHT":
            return [("RIGHT", -1.0, np.ones(len(v), dtype=bool))], z0, True
        if side_u == "LEFT":
            return [("LEFT", 1.0, np.ones(len(v), dtype=bool))], z0, True
        s_name, s_sign = _infer_single_foot_side(v, fwd, left_axis)
        return [(s_name, s_sign, np.ones(len(v), dtype=bool))], z0, True

    # Bilateral upright humanoid: find one primary foot island per side, then merge companion toenail/shoe islands (B4)!
    foot_cut = z0 + max(0.075 * h, float(lm["ankle_z"]) - z0)
    low_mask = v[:, 2] <= foot_cut
    fl_anc = _extract_3d_anchor(bone_anchors, "foot_l", "ankle_l")
    fr_anc = _extract_3d_anchor(bone_anchors, "foot_r", "ankle_r")

    merge_left_axis = left_axis
    if fl_anc is not None and fr_anc is not None:
        mid_xy = 0.5 * (fl_anc[:2] + fr_anc[:2])
        lr_vec = fl_anc[:2] - fr_anc[:2]
        lr_len = float(np.linalg.norm(lr_vec))
        if lr_len > 1e-4:
            merge_left_axis = lr_vec / lr_len
    else:
        pelvis = v[(v[:, 2] >= z0 + 0.42 * h) & (v[:, 2] <= z0 + 0.58 * h)]
        mid_xy = np.median(pelvis[:, :2], axis=0) if len(pelvis) >= 6 else np.median(v[low_mask, :2], axis=0)

    all_low_comps = _connected_components_subset(len(v), edges, low_mask)
    max_foot_span = max(0.32, 0.30 * h)
    compact = [
        c for c in all_low_comps
        if max(float(np.ptp(v[c, 0])), float(np.ptp(v[c, 1]))) <= max_foot_span
    ]
    major_compact = [c for c in compact if len(c) >= 6]

    left_primary = right_primary = None
    if len(major_compact) >= 2:
        if fl_anc is not None and fr_anc is not None:
            # N1: Partition islands strictly by the ankle midline (nearest-ankle Voronoi half-plane)
            # before picking the primary foot per side, so close-stance / small characters can never swap L/R!
            left_pool = []
            right_pool = []
            for c in major_compact:
                med = np.median(v[c, :2], axis=0)
                dl = float(np.linalg.norm(med - fl_anc[:2]))
                dr = float(np.linalg.norm(med - fr_anc[:2]))
                if dl <= dr:
                    left_pool.append((dl, c))
                else:
                    right_pool.append((dr, c))

            def _pick_side(pool):
                if not pool:
                    return None
                near = [(d, c) for d, c in pool if d <= 0.16]
                if near:
                    near.sort(key=lambda item: (-len(item[1]), item[0]))
                    return near[0][1]
                return min(pool, key=lambda item: item[0])[1]

            left_primary = _pick_side(left_pool)
            right_primary = _pick_side(right_pool)
        else:
            # Partition compact islands strictly into Left (>0) vs Right (<0) of pelvis midline (B4: never both on one side!).
            left_cands = []
            right_cands = []
            for c in major_compact:
                med = np.median(v[c, :2], axis=0)
                proj = (float(med[0]) - float(mid_xy[0])) * float(left_axis[0]) + (float(med[1]) - float(mid_xy[1])) * float(left_axis[1])
                if proj >= 0.0:
                    left_cands.append(c)
                else:
                    right_cands.append(c)
            if left_cands:
                left_primary = max(left_cands, key=len)
            if right_cands:
                right_primary = max(right_cands, key=len)

    if left_primary is not None or right_primary is not None:
        out = []
        if side_u in ("BOTH", "LEFT") and left_primary is not None:
            out.append(("LEFT", 1.0, _merge_companion_islands(v, left_primary, compact, left_axis=merge_left_axis, mid_xy=mid_xy, side_sign=1.0)))
        if side_u in ("BOTH", "RIGHT") and right_primary is not None:
            out.append(("RIGHT", -1.0, _merge_companion_islands(v, right_primary, compact, left_axis=merge_left_axis, mid_xy=mid_xy, side_sign=-1.0)))
        if out:
            return out, z0, False

    # Fallback (single merged lower-body component or edgeless point cloud): split around pelvis midline.
    proj_left = (v[:, 0] - mid_xy[0]) * left_axis[0] + (v[:, 1] - mid_xy[1]) * left_axis[1]
    sides = (("LEFT", 1.0), ("RIGHT", -1.0)) if side_u == "BOTH" else ((side_u, 1.0 if side_u == "LEFT" else -1.0),)
    out = []
    for s_name, s_sign in sides:
        mask = low_mask & (proj_left * s_sign > 0.001)
        if np.count_nonzero(mask) >= 6:
            out.append((s_name, s_sign, mask))
    return out, z0, False
