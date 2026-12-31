# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy planner & exact normalized <=4-influence weight solver for Secondary Spring Chains."""

import hashlib
import math

from .spec import SECONDARY_CHAIN_BONE_PREFIX, SECONDARY_CHAIN_LAYOUTS


def _target_slug(obj_name):
    """Short deterministic 5-char slug so multiple garments/ribbons on one rig never collide."""
    raw = str(obj_name or "Mesh")
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:5]


def _infer_layout(obj_name, mesh_verts, *, meta_hint=""):
    """Classify AUTO layout prioritizing structured metadata & ribbon/coat tokens before generic 'tail'."""
    import numpy as np

    mh = str(meta_hint or "").lower()
    if "multitier_skirt" in mh or "pleated_skirt" in mh:
        return "RADIAL_SKIRT"
    if "ribbon_bow" in mh or "costume_trim" in mh:
        return "RIBBON_TAILS"
    if "angelo_hair" in mh:
        return "HAIR_PONYTAIL"

    low = (str(obj_name or "") + " " + mh).lower()
    if "ribbon" in low or "bow" in low or "sash" in low:
        return "RIBBON_TAILS"
    if "coat" in low or "cape" in low or "cloak" in low or "coattail" in low:
        return "COAT_TAIL"
    if "hair" in low or "ponytail" in low or "twintail" in low or "bangs" in low:
        return "HAIR_PONYTAIL"
    if "skirt" in low or "dress" in low or "petticoat" in low or "multitier" in low:
        return "RADIAL_SKIRT"
    v = np.asarray(mesh_verts, dtype=np.float64)
    if len(v) >= 8 and float(np.ptp(v[:, 0])) > 0.14 and float(np.ptp(v[:, 1])) > 0.12:
        return "RADIAL_SKIRT"
    return "RIBBON_TAILS"


def _rear_arc_center_deg(facing_axis):
    ax = str(facing_axis or "-Y").strip().upper()
    if ax == "+Y":
        return -90.0
    if ax == "+X":
        return 180.0
    if ax == "-X":
        return 0.0
    return 90.0  # -Y front -> +Y rear (90 deg)


def plan_secondary_chains(
    mesh_verts,
    *,
    layout="AUTO",
    chain_count=8,
    segments_per_chain=4,
    obj_name="",
    meta_hint="",
    facing_axis="-Y",
):
    """Plan deterministic per-target namespaced world-space secondary bone chains."""
    import numpy as np

    v = np.asarray(mesh_verts, dtype=np.float64)
    if len(v) < 4:
        raise ValueError("Secondary chain planning requires a mesh with at least 4 vertices")

    lay = str(layout or "AUTO").strip().upper()
    if lay not in SECONDARY_CHAIN_LAYOUTS:
        raise ValueError(f"Unknown chain_layout {layout!r}; expected one of {', '.join(SECONDARY_CHAIN_LAYOUTS)}")
    if lay == "AUTO":
        lay = _infer_layout(obj_name, v, meta_hint=meta_hint)

    n_seg = max(2, min(8, int(segments_per_chain or 4)))
    slug = _target_slug(obj_name) if obj_name else "00000"
    z_min, z_max = float(v[:, 2].min()), float(v[:, 2].max())
    z_span = max(z_max - z_min, 0.04)
    cx, cy = float(np.median(v[:, 0])), float(np.median(v[:, 1]))
    z_levels = np.linspace(z_max - 0.06 * z_span, z_min + 0.02 * z_span, n_seg + 1)

    chains = []
    if lay in ("RADIAL_SKIRT", "COAT_TAIL"):
        n_ch = max(4 if lay == "RADIAL_SKIRT" else 3, min(16, int(chain_count or (8 if lay == "RADIAL_SKIRT" else 5))))
        if lay == "RADIAL_SKIRT":
            angles = [(-math.pi + (2.0 * math.pi * i) / float(n_ch)) for i in range(n_ch)]
        else:
            c_deg = _rear_arc_center_deg(facing_axis)
            angles = [math.radians((c_deg - 55.0) + (110.0 * i) / float(max(1, n_ch - 1))) for i in range(n_ch)]
        ang_v = np.arctan2(v[:, 1] - cy, v[:, 0] - cx)
        rad_v = np.hypot(v[:, 0] - cx, v[:, 1] - cy)
        band_z = max(0.08 * z_span, 0.02)
        ang_tol = max(0.38, (1.35 * math.pi) / float(n_ch))
        tag = "Skirt" if lay == "RADIAL_SKIRT" else "Coat"

        for ci, ang in enumerate(angles):
            pts = []
            d_ang = np.abs(np.arctan2(np.sin(ang_v - ang), np.cos(ang_v - ang)))
            for zc in z_levels:
                sel = (np.abs(v[:, 2] - zc) <= band_z) & (d_ang <= ang_tol)
                if np.count_nonzero(sel) >= 2:
                    r_use = float(np.median(rad_v[sel]))
                else:
                    row_sel = np.abs(v[:, 2] - zc) <= band_z * 1.8
                    r_use = float(np.median(rad_v[row_sel])) if np.any(row_sel) else 0.14
                pts.append((round(cx + r_use * math.cos(ang), 6), round(cy + r_use * math.sin(ang), 6), round(float(zc), 6)))
            prefix = f"{SECONDARY_CHAIN_BONE_PREFIX}{tag}_{slug}_{ci + 1:02d}"
            chains.append({
                "name": prefix,
                "angle_rad": round(float(ang), 5),
                "points": pts,
                "bones": [f"{prefix}_{s + 1:02d}" for s in range(n_seg)],
            })
    else:
        is_hair = lay == "HAIR_PONYTAIL"
        n_ch = max(1, min(8 if is_hair else 6, int(chain_count or (3 if is_hair else 2))))
        lo_x = float(np.percentile(v[:, 0], 22)) if is_hair else float(v[:, 0].min()) + 0.18 * max(float(np.ptp(v[:, 0])), 0.02)
        hi_x = float(np.percentile(v[:, 0], 78)) if is_hair else float(v[:, 0].max()) - 0.18 * max(float(np.ptp(v[:, 0])), 0.02)
        xs = np.linspace(lo_x, hi_x, n_ch) if n_ch > 1 else [cx]
        tag = "Hair" if is_hair else "Rib"
        for ci, x_col in enumerate(xs):
            pts = []
            for zc in z_levels:
                band = v[np.abs(v[:, 2] - zc) <= max(0.10 * z_span, 0.015)]
                if len(band) >= 2:
                    near = band[np.argsort(np.abs(band[:, 0] - x_col))[:min(8, len(band))]]
                    px, py = float(np.median(near[:, 0])), float(np.median(near[:, 1]))
                else:
                    px, py = float(x_col), cy
                pts.append((round(px, 6), round(py, 6), round(float(zc), 6)))
            prefix = f"{SECONDARY_CHAIN_BONE_PREFIX}{tag}_{slug}_{ci + 1:02d}"
            chains.append({
                "name": prefix,
                "angle_rad": 0.0,
                "points": pts,
                "bones": [f"{prefix}_{s + 1:02d}" for s in range(n_seg)],
            })
    return lay, chains


def compute_secondary_chain_weights(mesh_verts, chains, root_bone_name, *, max_influences=4, root_pin_band=0.12):
    """Compute smooth exact-normalized <=4-influence bone weights per vertex across planned chains."""
    import numpy as np

    v = np.asarray(mesh_verts, dtype=np.float64)
    n_v = len(v)
    if n_v == 0 or not chains:
        return {}, {"max_influences": 0, "normalized_ok": True, "max_norm_error": 0.0}

    bone_names, seg_a, seg_b = [], [], []
    for ch in chains:
        pts = ch["points"]
        for s_i, bname in enumerate(ch["bones"]):
            bone_names.append(bname)
            seg_a.append(pts[s_i])
            seg_b.append(pts[s_i + 1])

    a_arr = np.asarray(seg_a, dtype=np.float64)
    b_arr = np.asarray(seg_b, dtype=np.float64)
    ab = b_arr - a_arr
    ab_len2 = np.maximum(np.sum(ab * ab, axis=1), 1e-8)
    sigma = max(0.035, float(np.mean(np.sqrt(ab_len2))) * 1.15)
    inv_2sig2 = 0.5 / (sigma * sigma)

    z_min, z_max = float(v[:, 2].min()), float(v[:, 2].max())
    z_span = max(z_max - z_min, 1e-4)
    pin_z = z_max - max(0.02, min(0.35, float(root_pin_band))) * z_span
    cap = max(1, min(4, int(max_influences or 4)))

    weights_by_bone = {root_bone_name: [], **{bn: [] for bn in bone_names}}
    max_inf_seen = 0
    norm_err_max = 0.0

    for vi in range(n_v):
        p = v[vi]
        ap = p[None, :] - a_arr
        t = np.clip(np.sum(ap * ab, axis=1) / ab_len2, 0.0, 1.0)
        closest = a_arr + ab * t[:, None]
        d2 = np.sum((p[None, :] - closest) ** 2, axis=1)
        raw_w = np.exp(-d2 * inv_2sig2)

        root_w = float(np.clip((p[2] - pin_z) / max(z_max - pin_z, 1e-5), 0.0, 1.0)) if p[2] >= pin_z else 0.0
        if root_w >= 0.98:
            weights_by_bone[root_bone_name].append((vi, 1.0))
            max_inf_seen = max(max_inf_seen, 1)
            continue

        slots = cap - (1 if root_w > 0.02 else 0)
        top_k = np.argsort(raw_w)[::-1][:max(1, slots)]
        vals = raw_w[top_k]
        s_val = float(np.sum(vals))
        if s_val < 1e-12:
            vals = np.zeros_like(vals)
            vals[0] = 1.0
            s_val = 1.0
        rem = 1.0 - (root_w if root_w > 0.02 else 0.0)
        surviving = []
        if root_w > 0.02:
            surviving.append((root_bone_name, root_w))
        for bi, wv in zip(top_k, vals):
            ww = float(wv / s_val) * rem
            if ww > 1e-5:
                surviving.append((bone_names[int(bi)], ww))
        # Re-normalize surviving weights so tiny drops never break exact sum == 1.0!
        s_surv = sum(w for _, w in surviving)
        if s_surv <= 1e-12:
            surviving = [(root_bone_name, 1.0)]
            s_surv = 1.0
        tot = 0.0
        for bn, w in surviving:
            wn = w / s_surv
            weights_by_bone[bn].append((vi, round(wn, 6)))
            tot += wn
        max_inf_seen = max(max_inf_seen, len(surviving))
        norm_err_max = max(norm_err_max, abs(tot - 1.0))

    return weights_by_bone, {
        "max_influences": int(max_inf_seen),
        "normalized_ok": bool(norm_err_max <= 1e-3),
        "max_norm_error": round(norm_err_max, 6),
        "pinned_waist_verts": len(weights_by_bone[root_bone_name]),
    }
