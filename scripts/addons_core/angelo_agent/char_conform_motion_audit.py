# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dynamic facial-likeness & aperture verification under motion (low/med/full intensities and compound products).

Extends rest-pose aperture alignment (`char_conform_aperture3d`) to sweep lid closures, gaze, mouth shapes,
and bilinear control products on both L/R sides and both L/R profiles. Pure NumPy; no Blender dependency.
"""

import numpy as np

from . import char_conform_aperture3d as ap3d
from . import char_conform_face3d as face3d

DEFAULT_INTENSITIES = (0.25, 0.5, 1.0)
DEFAULT_SINGLE_KEYS = (
    "eyeBlinkLeft", "eyeBlinkRight", "eyeWideLeft", "eyeWideRight",
    "eyeSquintLeft", "eyeSquintRight",
    "eyeLookUpLeft", "eyeLookUpRight", "eyeLookDownLeft", "eyeLookDownRight",
    "eyeLookInLeft", "eyeLookInRight", "eyeLookOutLeft", "eyeLookOutRight",
    "cheekSquintLeft", "cheekSquintRight",
    "jawOpen", "mouthSmileLeft", "mouthSmileRight", "mouthFrownLeft", "mouthFrownRight",
    "mouthPucker", "mouthFunnel", "mouthClose",
)
DEFAULT_PRODUCT_PAIRS = (
    ("cheekSquintLeft", "eyeBlinkLeft"),
    ("cheekSquintRight", "eyeBlinkRight"),
    ("mouthSmileLeft", "eyeBlinkLeft"),
    ("mouthSmileRight", "eyeBlinkRight"),
    ("eyeLookUpLeft", "eyeBlinkLeft"),
    ("eyeLookUpRight", "eyeBlinkRight"),
    ("eyeLookDownLeft", "eyeBlinkLeft"),
    ("eyeLookDownRight", "eyeBlinkRight"),
    ("jawOpen", "mouthSmileLeft"),
    ("jawOpen", "mouthSmileRight"),
    ("jawOpen", "mouthPucker"),
)


def _tri_normals(verts, tris):
    v = verts[tris]
    return np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])


def _arc_chord_inward_pinch_mm(arc_pts, up_axis, lat_axis, *, is_upper=True):
    """Detect sharp inward indentation (pinch) relative to local chord along an eyelid arc (mm)."""
    pts = np.asarray(arc_pts, dtype=np.float64)
    if len(pts) < 5:
        return 0.0
    u = pts @ lat_axis
    v = pts @ up_axis
    # Check local 3-point chord concavity near inner corner (first 35% of arc) and full span.
    max_pinch_m = 0.0
    for i in range(1, len(pts) - 1):
        span_u = u[i + 1] - u[i - 1]
        if abs(span_u) < 1e-7:
            continue
        t = (u[i] - u[i - 1]) / span_u
        if not (0.05 <= t <= 0.95):
            continue
        v_chord = v[i - 1] + t * (v[i + 1] - v[i - 1])
        # Upper arc should arch upward (v >= v_chord); lower arc downward (v <= v_chord).
        inward = (v_chord - v[i]) if is_upper else (v[i] - v_chord)
        if inward > max_pinch_m:
            max_pinch_m = float(inward)
    return round(max_pinch_m * 1000.0, 3)


def _arc_curve_reversals(arc_pts, lat_axis):
    """Count non-monotonic lateral foldbacks along an eyelid or lip arc."""
    pts = np.asarray(arc_pts, dtype=np.float64)
    if len(pts) < 4:
        return 0
    du = np.diff(pts @ lat_axis)
    sign = 1.0 if float(np.sum(du)) >= 0.0 else -1.0
    tol = max(1e-5, 0.02 * abs(float(np.sum(du))) / max(len(du), 1))
    return int(np.count_nonzero(du * sign < -tol))


def _apply_pose_weights(rest_verts, shapes, weights):
    """Evaluate linear blendshapes plus any explicit bilinear product correctives (``a*b`` or ``a_b``)."""
    v = rest_verts.copy()
    active = {k: float(w) for k, w in weights.items() if k in shapes and abs(float(w)) > 1e-9}
    for k, w in active.items():
        v += w * np.asarray(shapes[k], dtype=np.float64)
    keys = sorted(active)
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            a, b = keys[i], keys[j]
            prod = active[a] * active[b]
            for cname in (f"{a}*{b}", f"{b}*{a}", f"{a}_{b}", f"{b}_{a}"):
                if cname in shapes:
                    v += prod * np.asarray(shapes[cname], dtype=np.float64)
                    break
    return v


def _chunked_min_pair_dist(a, b, chunk=128):
    min_d2 = float("inf")
    for c0 in range(0, len(a), chunk):
        diff = a[c0:c0 + chunk, None, :] - b[None, :, :]
        d2 = float(np.min(np.einsum("ijk,ijk->ij", diff, diff)))
        if d2 < min_d2:
            min_d2 = d2
    return (min_d2 ** 0.5) if np.isfinite(min_d2) else 0.0


def _resampled_lid_gap_mm(u_pts, l_pts, lat_axis, up_axis, samples=16):
    """Resample upper and lower eyelid arcs onto a common [0, 1] lateral grid before measuring vertical gap."""
    if not len(u_pts) or not len(l_pts):
        return 0.0
    uu, uv = u_pts @ lat_axis, u_pts @ up_axis
    lu, lv = l_pts @ lat_axis, l_pts @ up_axis
    uo, lo = np.argsort(uu), np.argsort(lu)
    uu_s, uv_s = uu[uo], uv[uo]
    lu_s, lv_s = lu[lo], lv[lo]
    u_lo = max(float(uu_s[0]), float(lu_s[0]))
    u_hi = min(float(uu_s[-1]), float(lu_s[-1]))
    if u_hi <= u_lo + 1e-7:
        return round(float(np.mean(uv) - np.mean(lv)) * 1000.0, 3)
    grid = np.linspace(u_lo, u_hi, max(4, int(samples)), dtype=np.float64)
    return round(float(np.mean(np.interp(grid, uu_s, uv_s) - np.interp(grid, lu_s, lv_s))) * 1000.0, 3)


def _both_profile_jaw_neck_gap_mm(rest_verts, posed_verts, frame, jaw_idx, neck_idx, *, rest_cache=None):
    """Measure rest-relative jaw-to-neck contour separation & backward shear on both L/R profiles (mm)."""
    if jaw_idx is None or neck_idx is None or not len(jaw_idx) or not len(neck_idx):
        return {"L": 0.0, "R": 0.0}
    lat, fwd, up = frame["lat"], frame["fwd"], frame["up"]
    mid_lat = float(np.median(rest_verts @ lat))
    out = {}
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        if rest_cache is not None and side in rest_cache:
            ji, ni, rest_dist, rest_vgap, rest_fgap = rest_cache[side]
        else:
            j_mask = ((rest_verts[jaw_idx] @ lat) - mid_lat) * sgn >= -1e-4
            n_mask = ((rest_verts[neck_idx] @ lat) - mid_lat) * sgn >= -1e-4
            ji = jaw_idx[j_mask] if np.any(j_mask) else jaw_idx
            ni = neck_idx[n_mask] if np.any(n_mask) else neck_idx
            rest_dist = _chunked_min_pair_dist(rest_verts[ji], rest_verts[ni])
            rest_vgap = float(np.min(rest_verts[ji] @ up)) - float(np.max(rest_verts[ni] @ up))
            rest_fgap = float(np.min(rest_verts[ji] @ fwd)) - float(np.max(rest_verts[ni] @ fwd))
            if rest_cache is not None:
                rest_cache[side] = (ji, ni, rest_dist, rest_vgap, rest_fgap)
        posed_dist = _chunked_min_pair_dist(posed_verts[ji], posed_verts[ni])
        posed_vgap = float(np.min(posed_verts[ji] @ up)) - float(np.max(posed_verts[ni] @ up))
        posed_fgap = float(np.min(posed_verts[ji] @ fwd)) - float(np.max(posed_verts[ni] @ fwd))
        vert_delta = max(0.0, posed_vgap - rest_vgap)
        back_shear = max(0.0, rest_fgap - posed_fgap)
        overhang = max(0.0, -posed_vgap) if rest_vgap >= 0.0 else max(0.0, rest_vgap - posed_vgap)
        sep = max(0.0, posed_dist - rest_dist, vert_delta + back_shear, overhang)
        out[side] = round(sep * 1000.0, 3)
    return out


def _check_eyeball_penetration_mm(verts, eye_spheres, frame, *, cand_masks=None):
    """Return worst front-hemisphere penetration depth (mm) into eye_spheres per side."""
    if not eye_spheres:
        return {}
    fwd = frame["fwd"]
    items = eye_spheres.items() if isinstance(eye_spheres, dict) else enumerate(eye_spheres)
    out = {}
    for key, raw in items:
        sp = ap3d._unpack_sphere(raw)
        if sp is None:
            continue
        c_e, r_e = sp
        sub = verts[cand_masks[str(key)]] if (cand_masks is not None and str(key) in cand_masks) else verts
        if not len(sub):
            out[str(key)] = 0.0
            continue
        rel = sub - c_e[None, :]
        dist = np.linalg.norm(rel, axis=1)
        f_proj = rel @ fwd
        pen = np.where((f_proj > -0.2 * r_e) & (dist < r_e), r_e - dist, 0.0)
        out[str(key)] = round(float(np.max(pen)) * 1000.0, 3) if len(pen) else 0.0
    return out


def _auto_detect_eye_arcs(rv, t, landmarks, fr, eye_spheres):
    if landmarks is None or not len(t):
        return None
    try:
        aps = ap3d.detect_eye_apertures(rv, t, landmarks, eye_spheres=eye_spheres, head_frame=fr)
    except Exception:  # noqa: BLE001
        return None
    arcs = {}
    for side in ("L", "R"):
        ap = aps.get(side) if isinstance(aps, dict) else None
        if not isinstance(ap, dict):
            continue
        rim = ap.get("rim_indices") or ap.get("loop_indices")
        if rim is not None and len(rim) >= 6:
            r_arr = np.asarray(rim, dtype=np.int32)
            v_h = rv[r_arr] @ fr["up"]
            mid_v = float(np.median(v_h))
            u_idx = r_arr[v_h >= mid_v]
            l_idx = r_arr[v_h < mid_v]
            if len(u_idx) >= 3 and len(l_idx) >= 3:
                u_idx = u_idx[np.argsort(rv[u_idx] @ fr["lat"])]
                l_idx = l_idx[np.argsort(rv[l_idx] @ fr["lat"])]
                arcs[side] = {"upper": u_idx, "lower": l_idx}
    return arcs or None


def _profile_socket_backfaces(verts, tris, base_normals, frame, *, tri_subset=None, mid_lat=None):
    """Count flipped/leaking front+L/R profile triangles relative to rest normals (sparse subset fast path)."""
    if not len(tris):
        return {"L": 0, "R": 0, "flipped_total": 0}
    if tri_subset is not None:
        if not len(tri_subset):
            return {"L": 0, "R": 0, "flipped_total": 0}
        sub_t = tris[tri_subset]
        after = _tri_normals(verts, sub_t)
        flipped = (after * base_normals[tri_subset]).sum(axis=1) < 0.0
        if not np.any(flipped):
            return {"L": 0, "R": 0, "flipped_total": 0}
        f_tris = sub_t[flipped]
    else:
        after = _tri_normals(verts, tris)
        flipped = (after * base_normals).sum(axis=1) < 0.0
        if not np.any(flipped):
            return {"L": 0, "R": 0, "flipped_total": 0}
        f_tris = tris[flipped]
    lat = frame["lat"]
    mid = float(np.median(verts @ lat)) if mid_lat is None else float(mid_lat)
    cents = verts[f_tris].mean(axis=1) @ lat
    return {
        "L": int(np.count_nonzero(cents >= mid)),
        "R": int(np.count_nonzero(cents < mid)),
        "flipped_total": int(len(f_tris)),
    }


def sweep_facial_motion(
    rest_verts,
    tris,
    shapes,
    landmarks=None,
    *,
    eye_spheres=None,
    eye_arcs=None,
    jaw_indices=None,
    neck_indices=None,
    intensities=DEFAULT_INTENSITIES,
    product_pairs=None,
    head_frame=None,
    pinch_limit_mm=0.35,
    lid_gap_limit_mm=1.2,
    jaw_sep_limit_mm=6.0,
    flip_limit_ratio=0.002,
):
    """Sweep low/medium/full expression intensities and bilinear products on both L/R sides and profiles.

    ``shapes``: ``{name: (N, 3) delta array}`` (deltas relative to ``rest_verts``).
    ``eye_arcs``: optional ``{'L': {'upper': idx_array, 'lower': idx_array}, 'R': ...}``; if omitted and
    ``landmarks`` are supplied, attempts rest-pose detection via ``char_conform_aperture3d.detect_eye_apertures``.
    Returns ``{ok, poses_tested, issues, profile_summary, per_pose}``.
    """
    rv = np.asarray(rest_verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    fr = head_frame if isinstance(head_frame, dict) else face3d.build_head_frame(rv, landmarks)
    base_n = _tri_normals(rv, t) if len(t) else np.zeros((0, 3), dtype=np.float64)
    mid_lat = float(np.median(rv @ fr["lat"])) if len(rv) else 0.0
    max_flips = max(1, int(round(flip_limit_ratio * max(len(t), 1))))

    if eye_arcs is None and landmarks is not None:
        eye_arcs = _auto_detect_eye_arcs(rv, t, landmarks, fr, eye_spheres)

    # Pre-extract sparse active vertex indices & incident triangles per shape key for O(active) sweeps.
    sparse_shapes, shape_tris, max_reach = {}, {}, 0.0
    for k, raw_d in (shapes or {}).items():
        d_arr = np.asarray(raw_d, dtype=np.float64)
        mag2 = np.einsum("ij,ij->i", d_arr, d_arr)
        act = np.flatnonzero(mag2 > 1e-14)
        sparse_shapes[k] = (act, d_arr[act])
        if len(act):
            max_reach = max(max_reach, float(np.sqrt(np.max(mag2[act]))))
            if len(t):
                mask_v = np.zeros(len(rv), dtype=bool)
                mask_v[act] = True
                shape_tris[k] = np.flatnonzero(mask_v[t[:, 0]] | mask_v[t[:, 1]] | mask_v[t[:, 2]])
            else:
                shape_tris[k] = np.empty(0, dtype=np.int32)
        else:
            shape_tris[k] = np.empty(0, dtype=np.int32)

    eye_cand_masks = None
    if eye_spheres:
        eye_cand_masks = {}
        items_e = eye_spheres.items() if isinstance(eye_spheres, dict) else enumerate(eye_spheres)
        for key, raw in items_e:
            sp = ap3d._unpack_sphere(raw)
            if sp is not None:
                c_e, r_e = sp
                eye_cand_masks[str(key)] = np.flatnonzero(np.linalg.norm(rv - c_e[None, :], axis=1) <= r_e + max_reach * 2.0 + 0.02)

    jaw_i = np.asarray(jaw_indices, dtype=np.int32) if jaw_indices is not None else None
    neck_i = np.asarray(neck_indices, dtype=np.int32) if neck_indices is not None else None
    jaw_cache = {}

    schedule = []
    present = set(sparse_shapes.keys())
    single_names = [k for k in DEFAULT_SINGLE_KEYS if k in present] or sorted(k for k in present if "*" not in k)
    for k in single_names:
        for w in intensities:
            schedule.append((f"{k}@{w:g}", {k: float(w)}))
    pairs = list(product_pairs) if product_pairs is not None else [
        (a, b) for (a, b) in DEFAULT_PRODUCT_PAIRS if a in present and b in present
    ]
    for a, b in pairs:
        for w in (0.5, 1.0):
            schedule.append((f"{a}+{b}@{w:g}", {a: float(w), b: float(w)}))

    rest_eye_mid_z = {}
    if isinstance(eye_arcs, dict):
        for side in ("L", "R"):
            ea = eye_arcs.get(side)
            if ea and len(ea.get("upper", ())) and len(ea.get("lower", ())):
                rest_eye_mid_z[side] = (float(np.mean(rv[ea["lower"]] @ fr["up"])), float(np.mean(rv[ea["upper"]] @ fr["up"])))

    issues, per_pose, profile_issues = [], [], {"L": 0, "R": 0}
    pv = rv.copy()

    for pose_id, weights in schedule:
        active_w = {k: float(w) for k, w in weights.items() if k in sparse_shapes and abs(float(w)) > 1e-9}
        touched_chunks, tri_chunks = [], []
        for k, w in active_w.items():
            idx_k, d_k = sparse_shapes[k]
            if len(idx_k):
                pv[idx_k] += w * d_k
                touched_chunks.append(idx_k)
                tri_chunks.append(shape_tris[k])
        ak = sorted(active_w)
        for i in range(len(ak)):
            for j in range(i + 1, len(ak)):
                a, b = ak[i], ak[j]
                prod = active_w[a] * active_w[b]
                for cname in (f"{a}*{b}", f"{b}*{a}", f"{a}_{b}", f"{b}_{a}"):
                    if cname in sparse_shapes:
                        idx_c, d_c = sparse_shapes[cname]
                        if len(idx_c):
                            pv[idx_c] += prod * d_c
                            touched_chunks.append(idx_c)
                            tri_chunks.append(shape_tris[cname])
                        break
        tri_sub = np.unique(np.concatenate(tri_chunks)) if tri_chunks else np.empty(0, dtype=np.int32)
        flips = _profile_socket_backfaces(pv, t, base_n, fr, tri_subset=tri_sub, mid_lat=mid_lat)
        pose_rec = {
            "pose": pose_id, "weights": dict(weights),
            "flipped_L": flips["L"], "flipped_R": flips["R"], "sides": {},
            "jaw_neck_sep_mm": _both_profile_jaw_neck_gap_mm(rv, pv, fr, jaw_i, neck_i, rest_cache=jaw_cache),
            "eyeball_pen_mm": _check_eyeball_penetration_mm(pv, eye_spheres, fr, cand_masks=eye_cand_masks),
        }
        if flips["flipped_total"] > max_flips:
            bad_sides = [s for s in ("L", "R") if flips[s] > 0]
            for s in bad_sides:
                profile_issues[s] += 1
            issues.append({
                "pose": pose_id, "weights": dict(weights), "code": "SURFACE_FOLDOVER",
                "sides": bad_sides, "flipped_L": flips["L"], "flipped_R": flips["R"],
                "limit": max_flips, "fix": "Smooth or clamp foldover vertices in this expression shape key",
            })
        for side_k, pen_mm in pose_rec["eyeball_pen_mm"].items():
            if pen_mm > 0.25:
                issues.append({
                    "pose": pose_id, "weights": dict(weights), "code": "EYEBALL_PENETRATION",
                    "side": side_k, "penetration_mm": pen_mm, "limit_mm": 0.25,
                    "fix": "Push eyelid vertices outward along eyeball radial normal during blink/squint",
                })
        for side in ("L", "R"):
            if pose_rec["jaw_neck_sep_mm"][side] > float(jaw_sep_limit_mm):
                profile_issues[side] += 1
                issues.append({
                    "pose": pose_id, "weights": dict(weights), "code": "JAW_NECK_SEPARATION",
                    "side": side, "profile": side, "separation_mm": pose_rec["jaw_neck_sep_mm"][side],
                    "limit_mm": float(jaw_sep_limit_mm),
                    "fix": "Blend jaw-to-neck transition weights smoothly on both L and R profiles",
                })
            if isinstance(eye_arcs, dict) and side in eye_arcs:
                ea = eye_arcs[side]
                u_pts = pv[np.asarray(ea["upper"], dtype=np.int32)]
                l_pts = pv[np.asarray(ea["lower"], dtype=np.int32)]
                u_pinch = _arc_chord_inward_pinch_mm(u_pts, fr["up"], fr["lat"], is_upper=True)
                l_pinch = _arc_chord_inward_pinch_mm(l_pts, fr["up"], fr["lat"], is_upper=False)
                u_rev = _arc_curve_reversals(u_pts, fr["lat"])
                l_rev = _arc_curve_reversals(l_pts, fr["lat"])
                mid_gap_mm = _resampled_lid_gap_mm(u_pts, l_pts, fr["lat"], fr["up"])
                pose_rec["sides"][side] = {
                    "upper_pinch_mm": u_pinch, "lower_pinch_mm": l_pinch,
                    "upper_reversals": u_rev, "lower_reversals": l_rev, "lid_gap_mm": mid_gap_mm,
                }
                if max(u_pinch, l_pinch) > float(pinch_limit_mm):
                    profile_issues[side] += 1
                    issues.append({
                        "pose": pose_id, "weights": dict(weights), "code": "EYE_CORNER_PINCH",
                        "side": side, "pinch_mm": max(u_pinch, l_pinch), "limit_mm": float(pinch_limit_mm),
                        "fix": "Relax inner-corner eyelid arc displacement to remove concave pinch",
                    })
                if u_rev > 0 or l_rev > 0:
                    profile_issues[side] += 1
                    issues.append({
                        "pose": pose_id, "weights": dict(weights), "code": "LID_CURVE_REVERSAL",
                        "side": side, "upper_reversals": u_rev, "lower_reversals": l_rev,
                        "fix": "Reorder or smooth lid vertices so the eyelid arc stays laterally monotonic",
                    })
                blink_key = "eyeBlinkLeft" if side == "L" else "eyeBlinkRight"
                if float(weights.get(blink_key, 0.0)) >= 0.99:
                    if abs(mid_gap_mm) > float(lid_gap_limit_mm):
                        profile_issues[side] += 1
                        issues.append({
                            "pose": pose_id, "weights": dict(weights), "code": "BLINK_LID_GAP",
                            "side": side, "lid_gap_mm": mid_gap_mm, "limit_mm": float(lid_gap_limit_mm),
                            "fix": "Adjust blink closure target so upper and lower lids meet without a visible gap",
                        })
                    if side in rest_eye_mid_z:
                        lo_z, up_z = rest_eye_mid_z[side]
                        closed_z = float(np.mean(u_pts @ fr["up"]))
                        frac = (closed_z - lo_z) / max(up_z - lo_z, 1e-4)
                        if frac > 0.72:
                            profile_issues[side] += 1
                            issues.append({
                                "pose": pose_id, "weights": dict(weights), "code": "BLINK_TOO_HIGH",
                                "side": side, "closure_height_frac": round(frac, 3), "limit_frac": 0.72,
                                "fix": "Add cheekSquint*eyeBlink bilinear corrective so blink closes near the lower lid",
                            })
        if touched_chunks:
            t_all = np.unique(np.concatenate(touched_chunks))
            pv[t_all] = rv[t_all]
        per_pose.append(pose_rec)

    return {
        "ok": len(issues) == 0,
        "poses_tested": len(schedule),
        "issue_count": len(issues),
        "issues": issues,
        "profile_issues": profile_issues,
        "per_pose": per_pose,
    }
