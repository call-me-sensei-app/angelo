# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python/lazy-NumPy anthropometric plane-slicing, extremity audit & canonical cameras (NO_NUMPY_OK).

Works on any upright humanoid character mesh (no fixed topology or proprietary base required).
Uses 2D Andrew monotone-chain convex hulls on topological triangle-plane contour loops so hanging
or flush arms and touching legs stay isolated, with canonical facing normalization for -Y/+Y/+X/-X.
"""

import math

from .char_slice_math import (
    convex_hull_2d,
    hull_perimeter_and_spans,
    isolate_x_cluster,
    select_slice_contour,
    slice_edges_at_z,
    slice_loops_at_z,
)

# Standard anatomical height fractions relative to total character height (0 = sole, 1 = crown).
ANAT_FRACS = {
    "ankle": 0.055, "calf": 0.215, "knee": 0.285, "thigh": 0.415, "crotch": 0.465,
    "hip": 0.515, "waist": 0.615, "underbust": 0.695, "bust": 0.735,
    "shoulder": 0.820, "neck": 0.855, "chin": 0.875, "mouth": 0.905, "eyes": 0.942,
}

# Rotation angle around +Z (radians) to map a character facing `axis` into canonical `-Y` facing.
_FACING_TO_CANON_RAD = {"-Y": 0.0, "+Y": math.pi, "+X": -0.5 * math.pi, "-X": 0.5 * math.pi}


def resolve_facing_axis(verts, facing_axis="AUTO"):
    """Resolve ``facing_axis`` to one of ``('-Y', '+Y', '+X', '-X')`` (auto-detecting foot/chest asymmetry)."""
    import numpy as np

    req = str(facing_axis or "AUTO").upper()
    if req in _FACING_TO_CANON_RAD:
        return req
    v = np.asarray(verts, dtype=np.float64)
    if len(v) < 8:
        return "-Y"
    z0, h = float(np.min(v[:, 2])), float(np.ptp(v[:, 2]))
    if h < 1e-4:
        return "-Y"
    # Standalone foot or full body: toes protrude forward away from ankle/body median in the bottom 8% band.
    low = v[v[:, 2] <= z0 + (h if h < 0.45 else 0.08 * h)]
    if len(low) >= 6:
        mid_y = 0.5 * (float(np.min(low[:, 1])) + float(np.max(low[:, 1])))
        med_y = float(np.median(low[:, 1]))
        mid_x = 0.5 * (float(np.min(low[:, 0])) + float(np.max(low[:, 0])))
        med_x = float(np.median(low[:, 0]))
        span_y, span_x = float(np.ptp(low[:, 1])), float(np.ptp(low[:, 0]))
        # Heel/ankle carries denser mass near back; toes pull bbox midpoint toward the front.
        asy_y = (mid_y - med_y) / max(1e-4, span_y)
        asy_x = (mid_x - med_x) / max(1e-4, span_x)
        if abs(asy_x) > max(0.08, abs(asy_y) * 1.4) and span_x > span_y * 1.15:
            return "+X" if asy_x > 0.0 else "-X"
        if abs(asy_y) > 0.05:
            return "+Y" if asy_y > 0.0 else "-Y"
    return "-Y"


def rotate_xy_around(pts, pivot_xy, angle_rad):
    """Rotate 3D point array or 3-tuple around vertical axis through ``pivot_xy`` by ``angle_rad``."""
    import numpy as np

    if abs(angle_rad) < 1e-12:
        return np.asarray(pts, dtype=np.float64).copy()
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    arr = np.asarray(pts, dtype=np.float64).copy()
    single = arr.ndim == 1
    if single:
        arr = arr[None, :]
    dx = arr[:, 0] - pivot_xy[0]
    dy = arr[:, 1] - pivot_xy[1]
    arr[:, 0] = pivot_xy[0] + dx * c - dy * s
    arr[:, 1] = pivot_xy[1] + dx * s + dy * c
    return arr[0] if single else arr


def infer_landmarks(verts, edges, bone_anchors=None, tris=None):
    """Infer anatomical Z levels and key 3D landmarks from canonical -Y-facing geometry + optional anchors."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    if len(v) == 0:
        raise ValueError("Cannot measure an empty mesh")
    lo, hi = np.min(v, axis=0), np.max(v, axis=0)
    height = float(hi[2] - lo[2])
    if height < 1e-4:
        raise ValueError("Mesh has near-zero vertical extent")
    cx, cy, z0 = float(0.5 * (lo[0] + hi[0])), float(0.5 * (lo[1] + hi[1])), float(lo[2])
    ba = bone_anchors or {}

    # Detect actual crotch height via topological 2-leg -> 1-pelvis transition (works even with touching thighs).
    crotch_z = ba.get("crotch_z")
    if crotch_z is None:
        crotch_z = z0 + ANAT_FRACS["crotch"] * height
        saw_two_legs = False
        for frac in np.linspace(0.32, 0.56, 25):
            z = z0 + float(frac) * height
            if tris is not None and len(tris) > 0:
                loops = []
                for lp in slice_loops_at_z(v, edges, z, tris=tris):
                    g, _w, _d, lcx, _lcy = hull_perimeter_and_spans(lp)
                    if g >= 0.08 * height:
                        loops.append((lp, g, lcx, float(np.min(lp[:, 0])), float(np.max(lp[:, 0]))))
                has_pelvis = any(
                    mn < cx - 0.03 * height and mx > cx + 0.03 * height and g >= 0.30 * height
                    for _lp, g, _lcx, mn, mx in loops
                )
                n_near = sum(1 for _lp, _g, lcx, _mn, _mx in loops if abs(lcx - cx) < 0.22 * height)
                if not has_pelvis and n_near >= 2:
                    saw_two_legs = True
                    crotch_z = z + 0.01 * height
                elif saw_two_legs and has_pelvis and frac > 0.34:
                    crotch_z = z
                    break
            else:
                xy = slice_edges_at_z(v, edges, z)
                if len(xy) >= 6:
                    xs = np.sort(xy[:, 0])
                    near_mid = np.abs(xs - cx) < 0.008 * height
                    left_side = xs[xs > cx + 0.004 * height]
                    right_side = xs[xs < cx - 0.004 * height]
                    inner_gap = (float(left_side[0]) - float(right_side[-1])) if (len(left_side) and len(right_side)) else 0.0
                    if not np.any(near_mid) and inner_gap > 0.015 * height:
                        saw_two_legs = True
                        crotch_z = z + 0.01 * height
                    elif saw_two_legs and np.any(near_mid) and frac > 0.34:
                        crotch_z = z
                        break

    # Detect neck constriction across 0.70H..0.89H (handles both realistic 1:7.5 and stylized big-head characters).
    neck_z = ba.get("neck_z")
    if neck_z is None:
        samples = []
        for frac in np.linspace(0.70, 0.89, 20):
            z = z0 + float(frac) * height
            xy = select_slice_contour(v, edges, z, cx, "CENTER", tris=tris)
            g = hull_perimeter_and_spans(xy)[0]
            if g > 0.05:
                samples.append((z, g))
        best_g, best_z = 1e9, z0 + ANAT_FRACS["neck"] * height
        for idx, (z, g) in enumerate(samples):
            has_head_above = any(g2 > g * 1.12 for z2, g2 in samples[idx + 1:] if z2 >= z + 0.025 * height)
            if has_head_above and g < best_g:
                best_g, best_z = g, z
        if best_g >= 1e8 and samples:
            best_z = min(samples, key=lambda item: item[1])[0]
        neck_z = best_z

    # Place shoulder_z at the widest connected deltoid contour below neck_z (excludes detached arms).
    shoulder_z = ba.get("shoulder_z")
    shoulder_w = 0.0
    if shoulder_z is None:
        sh_lo = max(crotch_z + 0.14 * height, neck_z - 0.12 * height)
        sh_hi = max(sh_lo + 0.01 * height, neck_z - 0.018 * height)
        best_w, best_sh = -1.0, min(z0 + ANAT_FRACS["shoulder"] * height, sh_hi)
        for z in np.linspace(sh_lo, sh_hi, 10):
            xy = select_slice_contour(v, edges, float(z), cx, "CENTER", tris=tris)
            if len(xy) >= 4:
                band = xy[np.abs(xy[:, 0] - cx) <= 0.24 * height]
                w = float(np.ptp(band[:, 0])) if len(band) >= 2 else float(np.ptp(xy[:, 0]))
                if w > best_w:
                    best_w, best_sh = w, float(z)
        shoulder_z = best_sh
        shoulder_w = max(0.0, best_w)

    torso_span = max(0.10 * height, shoulder_z - crotch_z)
    head_span = max(0.05 * height, float(hi[2]) - neck_z)
    leg_span = max(0.05 * height, crotch_z - z0)

    # Locate anatomical waist (narrowest torso), bust (fullest chest below armpit merge), and hip.
    waist_z = ba.get("waist_z")
    if waist_z is None:
        w_lo, w_hi = crotch_z + 0.28 * torso_span, shoulder_z - 0.22 * torso_span
        best_g, best_w_z = 1e9, crotch_z + 0.48 * torso_span
        for z in np.linspace(w_lo, max(w_lo + 0.01 * height, w_hi), 9):
            g = hull_perimeter_and_spans(select_slice_contour(v, edges, float(z), cx, "CENTER", tris=tris))[0]
            if 0.08 * height < g < best_g:
                best_g, best_w_z = g, float(z)
        waist_z = best_w_z

    bust_z = ba.get("bust_z")
    if bust_z is None:
        b_lo = min(shoulder_z - 0.015 * height, waist_z + 0.18 * (shoulder_z - waist_z))
        b_hi = max(b_lo, shoulder_z - 0.015 * height)
        best_g, best_b_z = -1.0, waist_z + 0.65 * (shoulder_z - waist_z)
        armpit_w = (shoulder_w * 0.86) if shoulder_w > 0.05 else 1e9
        for z in np.linspace(b_lo, b_hi, 8):
            g, bw, _d, _, _ = hull_perimeter_and_spans(select_slice_contour(v, edges, float(z), cx, "CENTER", tris=tris))
            if bw <= armpit_w and g > best_g:
                best_g, best_b_z = g, float(z)
        bust_z = best_b_z

    hip_z = ba.get("hip_z")
    if hip_z is None:
        h_lo = crotch_z + 0.012 * height
        h_hi = max(h_lo + 0.01 * height, crotch_z + 0.42 * max(0.04 * height, waist_z - crotch_z))
        best_g, best_h_z = -1.0, crotch_z + 0.16 * torso_span
        for z in np.linspace(h_lo, h_hi, 6):
            g = hull_perimeter_and_spans(select_slice_contour(v, edges, float(z), cx, "CENTER", tris=tris))[0]
            if g > best_g:
                best_g, best_h_z = g, float(z)
        hip_z = best_h_z

    derived_z = {
        "ankle": z0 + 0.12 * leg_span,
        "calf": z0 + 0.46 * leg_span,
        "knee": z0 + 0.61 * leg_span,
        "thigh": z0 + 0.88 * leg_span,
        "crotch": crotch_z,
        "hip": hip_z,
        "waist": waist_z,
        "underbust": waist_z + 0.52 * max(0.02 * height, bust_z - waist_z),
        "bust": bust_z,
        "shoulder": shoulder_z,
        "neck": neck_z,
        "chin": neck_z + 0.14 * head_span,
        "mouth": neck_z + 0.34 * head_span,
        "eyes": neck_z + 0.60 * head_span,
    }

    lm = {
        "z_min": z0, "z_max": float(hi[2]), "height_m": height, "center_x": cx, "center_y": cy,
        "bounds_min": [float(lo[0]), float(lo[1]), float(lo[2])],
        "bounds_max": [float(hi[0]), float(hi[1]), float(hi[2])],
    }
    for key in ANAT_FRACS:
        lm[key + "_z"] = float(ba[key + "_z"]) if ba.get(key + "_z") is not None else float(derived_z[key])

    waist_xy = select_slice_contour(v, edges, lm["waist_z"], cx, "CENTER", tris=tris)
    lm["torso_y"] = float(np.median(waist_xy[:, 1])) if len(waist_xy) >= 3 else cy
    head_pts = v[v[:, 2] >= lm["neck_z"]]
    if len(head_pts) >= 4:
        lm["head_center"] = [float(np.mean(head_pts[:, 0])), float(np.mean(head_pts[:, 1])), 0.5 * (lm["neck_z"] + lm["z_max"])]
        lm["head_height_m"] = float(lm["z_max"] - lm["neck_z"])
    else:
        lm["head_center"] = [cx, lm["torso_y"], z0 + 0.93 * height]
        lm["head_height_m"] = 0.13 * height
    return lm


def measure_bilateral_symmetry_mm(verts, center_x=0.0, max_samples=2500):
    """Compute mean & 95th-percentile bilateral X-mirror symmetry error in mm (query sampled vs full opposite)."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    if len(v) < 4:
        return {"mean_mm": 0.0, "p95_mm": 0.0, "max_mm": 0.0}
    left = v[v[:, 0] > center_x + 1e-4]
    right = v[v[:, 0] < center_x - 1e-4]
    if len(left) == 0 or len(right) == 0:
        return {"mean_mm": 0.0, "p95_mm": 0.0, "max_mm": 0.0}
    # Subsample ONLY the query side so every exact mirrored counterpart on the opposite side stays present.
    step_l = max(1, len(left) // max_samples)
    ls = left[::step_l]
    rs = right.copy()
    rs[:, 0] = 2.0 * center_x - rs[:, 0]
    dists = np.empty(len(ls), dtype=np.float64)
    chunk = 128
    r_chunk = 4096
    for i in range(0, len(ls), chunk):
        sub = ls[i:i + chunk]
        best_d2 = np.full(len(sub), np.inf, dtype=np.float64)
        for j in range(0, len(rs), r_chunk):
            rsub = rs[j:j + r_chunk]
            d2 = np.sum((sub[:, None, :] - rsub[None, :, :]) ** 2, axis=2)
            np.minimum(best_d2, np.min(d2, axis=1), out=best_d2)
        dists[i:i + chunk] = np.sqrt(best_d2)
    mm = dists * 1000.0
    return {
        "mean_mm": round(float(np.mean(mm)), 3),
        "p95_mm": round(float(np.percentile(mm, 95)), 3),
        "max_mm": round(float(np.max(mm)), 3),
    }


def measure_extremities(verts, lm):
    """Measure left/right foot and hand dimensions (mm) from canonical -Y-facing mesh geometry."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    h, z0, cx = lm["height_m"], lm["z_min"], lm["center_x"]
    out = {"feet": {}, "hands": {}}

    is_standalone_foot = h < 0.45 and (float(np.ptp(v[:, 1])) > 0.85 * h or float(np.ptp(v[:, 0])) > 0.85 * h)
    foot_cut = z0 + (h if is_standalone_foot else max(0.065 * h, lm["ankle_z"] - z0))
    foot_band = v[v[:, 2] <= foot_cut]
    for side, sign in (("left", 1.0), ("right", -1.0)):
        if is_standalone_foot:
            pts = foot_band if side == "left" else np.zeros((0, 3))
        else:
            pts = foot_band[(foot_band[:, 0] - cx) * sign > 0.002]
        if len(pts) < 6:
            continue
        fwd = -(pts[:, 1] - float(np.mean(pts[:, 1])))  # canonical -Y = toe direction
        f_min, f_max = float(np.min(fwd)), float(np.max(fwd))
        length_m = max(1e-5, f_max - f_min)
        t = (fwd - f_min) / length_m
        ball_pts = pts[(t >= 0.58) & (t <= 0.78)]
        heel_pts = pts[t <= 0.25]
        mid_pts = pts[(t >= 0.30) & (t <= 0.58)]
        ball_w = float(np.ptp(ball_pts[:, 0])) if len(ball_pts) >= 3 else float(np.ptp(pts[:, 0]))
        heel_w = float(np.ptp(heel_pts[:, 0])) if len(heel_pts) >= 3 else 0.65 * ball_w
        instep_h = float(np.percentile(mid_pts[:, 2], 95) - z0) if len(mid_pts) >= 3 else float(np.ptp(pts[:, 2]))
        if len(mid_pts) >= 4:
            mx = float(np.median(mid_pts[:, 0]))
            medial = mid_pts[(mid_pts[:, 0] - mx) * sign <= 0.0]
            arch_h = float(np.percentile(medial[:, 2], 10) - z0) if len(medial) >= 2 else 0.0
        else:
            arch_h = 0.0
        out["feet"][side] = {
            "length_mm": round(length_m * 1000.0, 2),
            "forefoot_width_mm": round(ball_w * 1000.0, 2),
            "heel_width_mm": round(heel_w * 1000.0, 2),
            "instep_height_mm": round(max(0.0, instep_h) * 1000.0, 2),
            "arch_height_mm": round(max(0.0, arch_h) * 1000.0, 2),
            "ground_clearance_mm": round((float(np.min(pts[:, 2])) - z0) * 1000.0, 2),
            "center": [round(float(x), 5) for x in np.mean(pts, axis=0)],
            "bounds_size_mm": [round(float(x) * 1000.0, 2) for x in (np.max(pts, axis=0) - np.min(pts, axis=0))],
        }

    upper = v[(v[:, 2] >= lm["thigh_z"] - 0.05 * h) & (v[:, 2] <= lm["shoulder_z"] + 0.12 * h)]
    if len(upper) >= 12 and not is_standalone_foot:
        max_abs_x = float(np.max(np.abs(upper[:, 0] - cx)))
        if max_abs_x > 0.16 * h:
            for side, sign in (("left", 1.0), ("right", -1.0)):
                side_pts = upper[(upper[:, 0] - cx) * sign > 0.72 * max_abs_x]
                if len(side_pts) < 6:
                    continue
                span = np.max(side_pts, axis=0) - np.min(side_pts, axis=0)
                dims_sorted = sorted(float(d) * 1000.0 for d in span)
                out["hands"][side] = {
                    "length_mm": round(dims_sorted[2], 2),
                    "palm_width_mm": round(dims_sorted[1], 2),
                    "thickness_mm": round(dims_sorted[0], 2),
                    "center": [round(float(x), 5) for x in np.mean(side_pts, axis=0)],
                }
    return out


def compute_canonical_cameras(lm, extremities=None, lens_mm=50.0):
    """Compute canonical ``angelo_view`` free-camera presets ``{location, look_at, lens}`` in -Y frame."""
    h = max(0.05, lm["height_m"])
    cx, cy = lm["center_x"], lm["torso_y"]
    z0, z1 = lm["z_min"], lm["z_max"]
    fov = 2.0 * math.atan(18.0 / max(10.0, float(lens_mm)))
    tan_half = math.tan(0.5 * fov)

    def _cam(look_at, size_m, yaw_rad, pitch_rad, margin=1.28):
        dist = max(0.08, (max(0.04, size_m) * margin) / (2.0 * tan_half))
        cp, sp = math.cos(pitch_rad), math.sin(pitch_rad)
        dx, dy, dz = math.sin(yaw_rad) * cp, -math.cos(yaw_rad) * cp, sp
        loc = [round(look_at[0] + dx * dist, 5), round(look_at[1] + dy * dist, 5), round(look_at[2] + dz * dist, 5)]
        return {"location": loc, "look_at": [round(c, 5) for c in look_at], "lens": round(float(lens_mm), 2)}

    full_c = [cx, cy, 0.5 * (z0 + z1)]
    head_c = lm["head_center"]
    head_h = max(0.12, lm["head_height_m"])
    cams = {
        "FULL_FRONT": _cam(full_c, h, 0.0, 0.03),
        "FULL_THREE_QUARTER": _cam(full_c, h, 0.65, 0.072),
        "FULL_LEFT": _cam(full_c, h, math.pi * 0.5, 0.02),
        "FULL_BACK": _cam(full_c, h, math.pi, 0.03),
        "HEAD": _cam(head_c, head_h * 1.35, 0.18, 0.04),
        "EYES": _cam([head_c[0], head_c[1] - 0.35 * head_h, lm["eyes_z"]], head_h * 0.62, 0.0, 0.02),
        "MOUTH": _cam([head_c[0], head_c[1] - 0.35 * head_h, lm["mouth_z"]], head_h * 0.55, 0.08, -0.02),
        "TORSO": _cam([cx, cy, 0.5 * (lm["waist_z"] + lm["shoulder_z"])], 0.36 * h, 0.25, 0.05),
        "HIPS": _cam([cx, cy, lm["hip_z"]], 0.32 * h, 0.45, 0.04),
    }
    ext = extremities or {}
    feet, hands = ext.get("feet") or {}, ext.get("hands") or {}
    for side, key, sign in (("left", "FOOT_L", 1.0), ("right", "FOOT_R", -1.0)):
        info = feet.get(side)
        fc = info["center"] if info else [cx + sign * 0.06 * h, cy - 0.04 * h, z0 + 0.03 * h]
        fsize = max(0.16, (info["length_mm"] / 1000.0) * 1.45) if info else 0.18 * h
        # Keep foot pitch >= 0.41 rad so sole, arch, and toes stay clearly separated from the floor plane.
        cams[key] = _cam(fc, fsize, sign * 0.58, 0.46, margin=1.35)
    for side, key, sign in (("left", "HAND_L", 1.0), ("right", "HAND_R", -1.0)):
        info = hands.get(side)
        hc = info["center"] if info else [cx + sign * 0.28 * h, cy, lm["hip_z"]]
        hsize = max(0.14, (info["length_mm"] / 1000.0) * 1.45) if info else 0.14 * h
        cams[key] = _cam(hc, hsize, sign * 0.42, 0.22, margin=1.35)
    return cams


def compute_anthropometric_report(verts, edges, *, tris=None, bone_anchors=None, facing_axis="AUTO",
                                  include_extremities=True, include_cameras=True, camera_lens_mm=50.0):
    """Compute full anthropometric tape report, symmetry error, extremity metrics, and canonical cameras."""
    import numpy as np

    v_raw = np.asarray(verts, dtype=np.float64)
    if len(v_raw) == 0:
        raise ValueError("Cannot measure an empty mesh")
    resolved_facing = resolve_facing_axis(v_raw, facing_axis)
    rot_rad = _FACING_TO_CANON_RAD[resolved_facing]
    pivot = (0.5 * (float(np.min(v_raw[:, 0])) + float(np.max(v_raw[:, 0]))),
             0.5 * (float(np.min(v_raw[:, 1])) + float(np.max(v_raw[:, 1]))))
    v = rotate_xy_around(v_raw, pivot, rot_rad)

    lm = infer_landmarks(v, edges, bone_anchors=bone_anchors, tris=tris)
    cx = lm["center_x"]

    def _tape(z_val, mode="CENTER", gaussian_levels=False):
        if gaussian_levels:
            dz = 0.008 * lm["height_m"]
            vals = []
            for w, off in zip((0.25, 0.50, 0.25), (-dz, 0.0, dz)):
                xy = select_slice_contour(v, edges, z_val + off, cx, mode, tris=tris)
                g, bw, dp, _, _ = hull_perimeter_and_spans(xy)
                if g > 1e-5:
                    vals.append((w, g, bw, dp))
            if not vals:
                return {"girth_cm": 0.0, "width_cm": 0.0, "depth_cm": 0.0}
            sw = sum(x[0] for x in vals)
            return {
                "girth_cm": round(100.0 * sum(x[0] * x[1] for x in vals) / sw, 2),
                "width_cm": round(100.0 * sum(x[0] * x[2] for x in vals) / sw, 2),
                "depth_cm": round(100.0 * sum(x[0] * x[3] for x in vals) / sw, 2),
            }
        xy = select_slice_contour(v, edges, z_val, cx, mode, tris=tris)
        g, bw, dp, _, _ = hull_perimeter_and_spans(xy)
        return {"girth_cm": round(100.0 * g, 2), "width_cm": round(100.0 * bw, 2), "depth_cm": round(100.0 * dp, 2)}

    sh_xy = select_slice_contour(v, edges, lm["shoulder_z"], cx, "CENTER", tris=tris)
    if len(sh_xy) >= 4:
        sh_band = sh_xy[np.abs(sh_xy[:, 0] - cx) <= 0.24 * lm["height_m"]]
        shoulder_cm = round(100.0 * float(np.ptp(sh_band[:, 0])), 2) if len(sh_band) >= 2 else round(100.0 * float(np.ptp(sh_xy[:, 0])), 2)
    else:
        shoulder_cm = 0.0

    bust, underbust, waist = _tape(lm["bust_z"]), _tape(lm["underbust_z"]), _tape(lm["waist_z"])
    hip = _tape(lm["hip_z"], "CENTER", gaussian_levels=True)
    neck = _tape(lm["neck_z"])
    thigh_l, thigh_r = _tape(lm["thigh_z"], "LEFT", gaussian_levels=True), _tape(lm["thigh_z"], "RIGHT", gaussian_levels=True)
    calf_l, calf_r = _tape(lm["calf_z"], "LEFT"), _tape(lm["calf_z"], "RIGHT")
    ankle_l, ankle_r = _tape(lm["ankle_z"], "LEFT"), _tape(lm["ankle_z"], "RIGHT")

    measures = {
        "height_cm": round(lm["height_m"] * 100.0, 2),
        "head_height_cm": round(lm["head_height_m"] * 100.0, 2),
        "head_ratio": round(lm["height_m"] / max(1e-4, lm["head_height_m"]), 2),
        "inseam_cm": round((lm["crotch_z"] - lm["z_min"]) * 100.0, 2),
        "shoulder_cm": shoulder_cm, "neck_cm": neck["girth_cm"],
        "bust_cm": bust["girth_cm"], "bust_width_cm": bust["width_cm"], "bust_depth_cm": bust["depth_cm"],
        "underbust_cm": underbust["girth_cm"],
        "waist_cm": waist["girth_cm"], "waist_width_cm": waist["width_cm"], "waist_depth_cm": waist["depth_cm"],
        "hip_cm": hip["girth_cm"], "hip_width_cm": hip["width_cm"], "hip_depth_cm": hip["depth_cm"],
        "thigh_cm": round(0.5 * (thigh_l["girth_cm"] + thigh_r["girth_cm"]), 2),
        "calf_cm": round(0.5 * (calf_l["girth_cm"] + calf_r["girth_cm"]), 2),
        "ankle_cm": round(0.5 * (ankle_l["girth_cm"] + ankle_r["girth_cm"]), 2),
        "waist_to_hip_ratio": round(waist["girth_cm"] / max(1e-3, hip["girth_cm"]), 3),
    }

    def _back(pt3):
        out_p = rotate_xy_around(pt3, pivot, -rot_rad)
        return [round(float(x), 5) for x in out_p]

    report = {
        "unit": "cm", "facing_axis": resolved_facing, "measurements": measures,
        "symmetry": measure_bilateral_symmetry_mm(v, cx),
        "landmarks": {k: round(lm[k], 5) for k in ("z_min", "z_max", "crotch_z", "hip_z", "waist_z", "bust_z", "shoulder_z", "neck_z")}
        | {"head_center": _back(lm["head_center"])},
    }
    ext = measure_extremities(v, lm) if (include_extremities or include_cameras) else None
    if include_cameras:
        cams = compute_canonical_cameras(lm, ext, lens_mm=camera_lens_mm)
        if abs(rot_rad) > 1e-12:
            for c in cams.values():
                c["location"] = _back(c["location"])
                c["look_at"] = _back(c["look_at"])
        report["camera_presets"] = cams
    if include_extremities and ext is not None:
        if abs(rot_rad) > 1e-12:
            for grp in ("feet", "hands"):
                for info in (ext.get(grp) or {}).values():
                    info["center"] = _back(info["center"])
        report["extremities"] = ext
    return report
