# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy character region detection, landmark extraction, pose alignment, and 3D RBF warp.

Zero ``bpy`` and zero SciPy dependencies. Reuses Angelo's existing body and face landmark detectors
with graceful fallbacks for simple or partial meshes.
"""

import math
import numpy as np

from . import char_conform_body3d as body3d, char_conform_face3d as face3d, face_rig_landmarks, face_rig_mesh, rig_auto_body, rig_auto_landmarks
from .char_conform_spec import validate_landmark_pairs


def _as_mesh(verts, tris):
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3) if tris is not None and len(tris) else np.zeros((0, 3), dtype=np.int64)
    return v, t


def _has_two_legs(pts, z_lo, dz):
    band = pts[(pts[:, 2] >= z_lo + 0.14 * dz) & (pts[:, 2] <= z_lo + 0.28 * dz)]
    return len(band) >= 16 and rig_auto_body._sections(band[:, :2], dz) == 2 and rig_auto_body._two_legs(band[:, :2]) is not None


def _has_head_above_neck(pts, z_lo, dz, lat_coord):
    med = float(np.median(lat_coord))
    sel = np.abs(lat_coord - med) < 0.22 * dz
    c_lat, c_z = (lat_coord[sel], pts[sel, 2]) if int(np.count_nonzero(sel)) >= 32 else (lat_coord, pts[:, 2])
    widths = [(float(frac), float(np.percentile(c_lat[m], 98) - np.percentile(c_lat[m], 2)))
              for frac in np.linspace(0.62, 0.97, 28)
              for m in (np.abs(c_z - (z_lo + float(frac) * dz)) < 0.016 * dz,) if int(np.count_nonzero(m)) >= 6]
    sh_band = [it for it in widths if 0.66 <= it[0] <= 0.90]
    if len(widths) < 8 or not sh_band: return False
    sh_f, sh_w = max(sh_band, key=lambda it: it[1])
    neck_cand = [it for it in widths if sh_f < it[0] <= 0.92]
    if not neck_cand: return False
    neck_f, neck_w = min(neck_cand, key=lambda it: it[1])
    above = [w for f, w in widths if f >= neck_f + 0.03]
    return neck_w < 0.78 * max(sh_w, 1e-6) and bool(above) and (1.0 - neck_f) >= 0.07 and max(above) > 1.18 * max(neck_w, 1e-6)


def detect_region(verts, tris):
    """Classify a mesh as ``HEAD``, ``BODY``, or ``FULL_BODY`` from proportions, limbs, and loops."""
    v, t = _as_mesh(verts, tris)
    if len(v) < 4: return "HEAD"
    lo, hi = v.min(axis=0), v.max(axis=0)
    dx, dy, dz = float(hi[0] - lo[0]), float(hi[1] - lo[1]), float(hi[2] - lo[2])
    if dz < 1e-6: return "HEAD"
    pts = rig_auto_body.sample_surface(v, t, count=min(8000, max(1000, len(t) * 4)), seed=0) if len(t) else v
    xy_c = pts[:, :2] - np.mean(pts[:, :2], axis=0, keepdims=True)
    _, ev = np.linalg.eigh((xy_c.T @ xy_c) / float(max(len(xy_c), 1)))
    minor_xy, lat_xy = max(float(np.ptp(xy_c @ ev[:, 0])), 1e-6), xy_c @ ev[:, 1]
    two_legs = _has_two_legs(pts, float(lo[2]), dz)
    head_bulge = _has_head_above_neck(pts, float(lo[2]), dz, lat_xy)
    welded_t = face_rig_mesh.weld(v)[t] if len(t) else t
    top_neck_hole = any(
        float(np.mean(v[lp, 2])) > float(lo[2]) + 0.88 * dz and float(np.ptp((v[lp, :2] - np.mean(pts[:, :2], axis=0)) @ ev[:, 1])) < 0.55 * max(float(np.ptp(lat_xy)), 1e-6)
        for lp in (face_rig_mesh.open_loops(welded_t) if len(welded_t) else ())
    )
    if not (two_legs or dz / min(max(dy, 1e-6), minor_xy) >= 2.35 or (dz / max(dx, 1e-6) >= 2.35 and dz >= 0.6)):
        return "HEAD"
    return "BODY" if (top_neck_hole and not head_bulge) else ("FULL_BODY" if head_bulge else "BODY")


def _central_x_run(sl, gap):
    if len(sl) < 6: return sl
    xs = np.sort(sl[:, 0]); cuts = np.flatnonzero(np.diff(xs) > gap)
    if not len(cuts): return sl
    starts, ends = np.concatenate([[0], cuts + 1]), np.concatenate([cuts, [len(xs) - 1]])
    best = min(range(len(starts)), key=lambda i: max(0.0, float(xs[starts[i]]), float(-xs[ends[i]])))
    core = sl[(sl[:, 0] >= xs[starts[best]]) & (sl[:, 0] <= xs[ends[best]])]
    return core if len(core) >= 4 else sl


def _add_torso_anchors(body, body_pts, points, sources):
    h, pts = max(float(body.height), 1e-6), body.points
    groin_z = float(body_pts["GROIN"][2]) if "GROIN" in body_pts else 0.47 * h
    neck_z = float(body_pts["NECK"][2]) if "NECK" in body_pts else 0.83 * h
    torso_h, half_z, core_x = max(neck_z - groin_z, 0.15 * h), 0.014 * h, 0.22 * h
    for prefix, z_val, include_fb in (("CHEST", groin_z + 0.58 * torso_h, True),
                                      ("WAIST", groin_z + 0.32 * torso_h, False),
                                      ("HIP_OUT", groin_z + 0.06 * h, False)):
        sl = _central_x_run(pts[(np.abs(pts[:, 2] - z_val) <= half_z) & (np.abs(pts[:, 0]) <= core_x)], 0.012 * h)
        if len(sl) < 6:
            sl = _central_x_run(pts[np.abs(pts[:, 2] - z_val) <= 2.5 * half_z], 0.012 * h)
        status = "FOUND" if len(sl) >= 8 else "GUESSED"
        if len(sl) >= 4:
            x_hi, x_lo = float(np.percentile(sl[:, 0], 98)), float(np.percentile(sl[:, 0], 2))
            y_med, y_front, y_back = float(np.median(sl[:, 1])), float(np.percentile(sl[:, 1], 2)), float(np.percentile(sl[:, 1], 98))
        else:
            x_hi, x_lo, y_med, y_front, y_back = 0.11 * h, -0.11 * h, 0.0, -0.07 * h, 0.07 * h
        points[prefix + "_L"], points[prefix + "_R"] = body.to_world(np.array([x_hi, y_med, z_val])), body.to_world(np.array([x_lo, y_med, z_val]))
        sources[prefix + "_L"] = sources[prefix + "_R"] = status
        if include_fb:
            points[prefix + "_F"], points[prefix + "_B"] = body.to_world(np.array([0.0, y_front, z_val])), body.to_world(np.array([0.0, y_back, z_val]))
            sources[prefix + "_F"] = sources[prefix + "_B"] = status


def _sanitize_body_joints(body, body_pts):
    h, pts = max(float(body.height), 1e-6), body.points
    groin_z = float(body_pts["GROIN"][2]) if "GROIN" in body_pts else 0.47 * h
    for tag, side in (("L", 1.0), ("R", -1.0)):
        hk, kk, ek, wk, tk = "HIP_" + tag, "KNEE_" + tag, "ELBOW_" + tag, "WRIST_" + tag, "HAND_TIP_" + tag
        if hk in body_pts and kk in body_pts and body_pts[hk][0] * side > max(abs(body_pts[kk][0]), 0.06 * h) + 0.06 * h:
            kn = body_pts[kk]
            sel = pts[(pts[:, 2] >= groin_z - 0.07 * h) & (pts[:, 2] <= groin_z - 0.01 * h) & (pts[:, 0] * side > 0.0)
                      & (np.hypot(pts[:, 0] - kn[0], pts[:, 1] - kn[1]) <= 0.075 * h)]
            if len(sel) >= 4:
                body_pts[hk] = np.array([float(np.median(sel[:, 0])), float(np.median(sel[:, 1])), float(body_pts[hk][2])])
        if {ek, wk, tk} <= body_pts.keys():
            fa = body_pts[wk] - body_pts[ek]
            fa_l = float(np.linalg.norm(fa))
            if fa_l > 1e-4:
                u, rel = fa / fa_l, body_pts[tk] - body_pts[wk]
                along = float(np.dot(rel, u))
                if along <= 0.01 * h or float(np.linalg.norm(rel - along * u)) > 0.055 * h:
                    rp = pts - body_pts[wk][None, :]
                    al = rp @ u
                    sel = pts[(al >= 0.02 * h) & (al <= 0.16 * h) & (np.linalg.norm(rp - al[:, None] * u[None, :], axis=1) <= 0.045 * h)]
                    if len(sel) >= 4:
                        sa = (sel - body_pts[wk][None, :]) @ u
                        body_pts[tk] = np.median(sel[sa >= float(np.percentile(sa, 90))], axis=0)
                    else:
                        body_pts[tk] = body_pts[wk] + (0.45 * fa_l) * u


def _add_limb_mid_landmarks(v, points, sources):
    mid_x = float(np.median(v[:, 0])) if len(v) else 0.0
    segs = (("HIP_L", "KNEE_L", "THIGH_MID_L", 0.36), ("HIP_R", "KNEE_R", "THIGH_MID_R", 0.36),
            ("KNEE_L", "ANKLE_L", "CALF_MID_L", 0.30), ("KNEE_R", "ANKLE_R", "CALF_MID_R", 0.30),
            ("SHOULDER_L", "ELBOW_L", "UPPER_ARM_MID_L", 0.32), ("SHOULDER_R", "ELBOW_R", "UPPER_ARM_MID_R", 0.32),
            ("ELBOW_L", "WRIST_L", "FOREARM_MID_L", 0.28), ("ELBOW_R", "WRIST_R", "FOREARM_MID_R", 0.28))
    for a_name, b_name, mid_name, r_frac in segs:
        if a_name not in points or b_name not in points:
            continue
        seg = points[b_name] - points[a_name]
        seg_l = float(np.linalg.norm(seg))
        if seg_l < 1e-4:
            continue
        u, mid = seg / seg_l, 0.5 * (points[a_name] + points[b_name])
        rel = v - mid[None, :]
        along = rel @ u
        mask = (np.abs(along) <= 0.16 * seg_l) & (np.linalg.norm(rel - along[:, None] * u[None, :], axis=1) <= r_frac * seg_l)
        if abs(float(mid[0]) - mid_x) > 0.02 * seg_l:
            mask &= (v[:, 0] - mid_x) * (1.0 if a_name.endswith("_L") else -1.0) > 0.0
        points[mid_name], sources[mid_name] = (np.mean(v[mask], axis=0), "FOUND") if int(np.count_nonzero(mask)) >= 4 else (mid.copy(), "GUESSED")


def _extract_body_landmarks(v, t, points, sources):
    try:
        lm = rig_auto_landmarks.find(v, t)
        body_pts = {k: np.asarray(p, dtype=np.float64).reshape(3).copy() for k, p in lm.points.items()}
        _sanitize_body_joints(lm.body, body_pts)
        notes_low = " ".join(lm.notes).lower()
        for name, pt in body_pts.items():
            arr = np.asarray(lm.body.to_world(pt), dtype=np.float64).reshape(3)
            if not np.all(np.isfinite(arr)):
                continue
            nl = name.lower()
            guessed = (("groin" in nl and "groin placed at" in notes_low)
                       or ("ankle" in nl and "ankle is placed by proportion" in notes_low)
                       or ("wrist" in nl and "wrist is placed by proportion" in notes_low)
                       or (any(k in nl for k in ("heel", "ball", "toe")) and "placed by proportion" in notes_low)
                       or nl == "chin")
            points[name], sources[name] = arr, ("GUESSED" if guessed else "FOUND")
        _add_torso_anchors(lm.body, body_pts, points, sources)
        _add_limb_mid_landmarks(v, points, sources)
        neck_w = points.get("NECK")
        neck_z = float(neck_w[2]) if neck_w is not None else float(v[:, 2].min() + 0.80 * np.ptp(v[:, 2]))
        return lm.body, neck_z, lm.body.direction_to_world(np.array([0.0, -1.0, 0.0]))
    except Exception:
        lo, hi = v.min(axis=0), v.max(axis=0)
        mid, dx, dy, dz = 0.5 * (lo + hi), float(hi[0] - lo[0]), float(hi[1] - lo[1]), max(float(hi[2] - lo[2]), 1e-6)
        fallback = {
            "HEAD_TOP": [mid[0], mid[1], hi[2]], "NECK": [mid[0], mid[1], lo[2] + 0.82 * dz], "GROIN": [mid[0], mid[1], lo[2] + 0.47 * dz],
            "CHEST_L": [mid[0] + 0.35 * dx, mid[1], lo[2] + 0.72 * dz], "CHEST_R": [mid[0] - 0.35 * dx, mid[1], lo[2] + 0.72 * dz],
            "WAIST_L": [mid[0] + 0.28 * dx, mid[1], lo[2] + 0.60 * dz], "WAIST_R": [mid[0] - 0.28 * dx, mid[1], lo[2] + 0.60 * dz],
            "HIP_OUT_L": [mid[0] + 0.34 * dx, mid[1], lo[2] + 0.52 * dz], "HIP_OUT_R": [mid[0] - 0.34 * dx, mid[1], lo[2] + 0.52 * dz],
            "CHEST_F": [mid[0], lo[1] + 0.1 * dy, lo[2] + 0.72 * dz], "CHEST_B": [mid[0], hi[1] - 0.1 * dy, lo[2] + 0.72 * dz],
        }
        for name, coords in fallback.items():
            points[name], sources[name] = np.array(coords, dtype=np.float64), "GUESSED"
        return None, float(lo[2] + 0.80 * dz), np.array([0.0, -1.0, 0.0])


def _crop_head_mesh(v, t, z_cut):
    keep_v = v[:, 2] >= z_cut
    if int(np.count_nonzero(keep_v)) < 12: return v, t
    idx, remap = np.flatnonzero(keep_v), np.full(len(v), -1, dtype=np.int64); remap[idx] = np.arange(len(idx), dtype=np.int64)
    sub_t = remap[t[keep_v[t].all(axis=1)]] if len(t) else t
    return (v[idx], sub_t) if len(sub_t) >= 8 else (v, t)


def _add_head_surface_landmarks(head_v, forward, points, sources, span=None):
    up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    fwd = np.asarray(forward, dtype=np.float64).reshape(3)
    fwd = fwd - float(np.dot(fwd, up)) * up
    fwd = fwd / float(np.linalg.norm(fwd)) if float(np.linalg.norm(fwd)) > 1e-8 else np.array([0.0, -1.0, 0.0])
    lat = np.cross(up, fwd)
    a, b, c = head_v @ lat, head_v @ up, head_v @ fwd
    b_all_lo, b_hi = float(b.min()), float(b.max())
    full_h = max(b_hi - b_all_lo, 1e-6)
    if {"EYE_L", "EYE_R"} <= points.keys():
        eye_mid_a = 0.5 * float((points["EYE_L"] + points["EYE_R"]) @ lat)
        eye_b = 0.5 * float((points["EYE_L"] + points["EYE_R"]) @ up)
        eye_c = 0.5 * float((points["EYE_L"] + points["EYE_R"]) @ fwd)
        eye_sp = max(float(np.linalg.norm(points["EYE_L"] - points["EYE_R"])), 1e-4)
        if sources.get("NOSE_TIP") != "FOUND" or "NOSE_TIP" not in points or float(points["NOSE_TIP"] @ fwd) < eye_c:
            nm = (np.abs(a - eye_mid_a) <= 0.14 * eye_sp) & (b >= eye_b - 0.80 * eye_sp) & (b <= eye_b - 0.12 * eye_sp)
            if int(np.count_nonzero(nm)) >= 3:
                points["NOSE_TIP"], sources["NOSE_TIP"] = head_v[nm][int(np.argmax(c[nm]))].copy(), "FOUND"
        if "NOSE_TIP" in points:
            nose_b, nose_c = float(points["NOSE_TIP"] @ up), float(points["NOSE_TIP"] @ fwd)
            for mk in ("MOUTH_L", "MOUTH_R"):
                if mk in points and sources.get(mk) != "FOUND" and float(points[mk] @ fwd) < nose_c - 0.45 * eye_sp:
                    ma, mb = float(points[mk] @ lat), float(points[mk] @ up)
                    ms = (np.abs(a - ma) <= 0.14 * eye_sp) & (np.abs(b - mb) <= 0.14 * eye_sp)
                    if int(np.count_nonzero(ms)) >= 3:
                        points[mk] = head_v[ms][int(np.argmax(c[ms]))].copy()
            mouth_b = (0.5 * float((points["MOUTH_L"] + points["MOUTH_R"]) @ up)
                       if ("MOUTH_L" in points and "MOUTH_R" in points) else (nose_b - 0.42 * eye_sp))
            if "LIP_UPPER" in points:
                lub = float(points["LIP_UPPER"] @ up)
                if lub > nose_b - 0.08 * eye_sp or abs(lub - mouth_b) > 0.28 * eye_sp:
                    points.pop("LIP_UPPER", None); sources.pop("LIP_UPPER", None)
            if "LIP_LOWER" in points:
                llb = float(points["LIP_LOWER"] @ up)
                if llb > mouth_b + 0.06 * eye_sp or (mouth_b - llb) > 0.28 * eye_sp:
                    points.pop("LIP_LOWER", None); sources.pop("LIP_LOWER", None)
            if "LIP_UPPER" in points and "LIP_LOWER" in points:
                l_span = float((points["LIP_UPPER"] - points["LIP_LOWER"]) @ up)
                if l_span > 0.42 * eye_sp or l_span < -0.02 * eye_sp:
                    for lk in ("LIP_UPPER", "LIP_LOWER"): points.pop(lk, None); sources.pop(lk, None)
            if sources.get("CHIN") != "FOUND":
                m_ref = points.get("LIP_LOWER", points.get("MOUTH_L", points["NOSE_TIP"]))
                ref_b, ref_c = float(m_ref @ up), float(m_ref @ fwd)
                if ("CHIN" not in points or float(points["CHIN"] @ fwd) < ref_c - 0.35 * eye_sp
                        or float(points["CHIN"] @ up) > mouth_b - 0.14 * eye_sp):
                    cm = (np.abs(a - eye_mid_a) <= 0.16 * eye_sp) & (b <= mouth_b - 0.18 * eye_sp) & (b >= mouth_b - 0.72 * eye_sp) & (c >= ref_c - 0.40 * eye_sp)
                    if int(np.count_nonzero(cm)) >= 3:
                        points["CHIN"] = head_v[cm][int(np.argmax(c[cm]))].copy()
    has_face = {"EYE_L", "EYE_R", "NOSE_TIP"} <= points.keys()
    eye_sp = max(float(np.linalg.norm(points["EYE_L"] - points["EYE_R"])), 1e-4) if has_face else 0.0
    b_lo = max(b_all_lo, float(span[0])) if (span is not None and np.isfinite(span[0]) and span[0] < b_hi - 1e-4) else b_all_lo
    chin_b = float(points["CHIN"] @ up) if "CHIN" in points else None
    head_h = max((b_hi - chin_b) if chin_b is not None else (b_hi - b_lo), 0.35 * full_h, 1e-6)
    b_lo = max(b_lo, chin_b - 0.08 * head_h) if chin_b is not None else b_lo
    hv = head_v[b >= b_lo] if int(np.count_nonzero(b >= b_lo)) >= 16 else head_v
    ac, bc, cc = hv @ lat, hv @ up, hv @ fwd
    c_lo, c_hi = float(cc.min()), float(cc.max())
    hh, cd = max(b_hi - float(bc.min()), 1e-6), max(c_hi - c_lo, 1e-6)
    mid_a, hw = 0.5 * (float(ac.min()) + float(ac.max())), max(0.5 * float(ac.max() - ac.min()), 1e-6)
    pt = lambda ai, bi, ci: ai * lat + bi * up + ci * fwd
    pick_fn = {"max_b": lambda m: np.argmax(bc[m]), "min_c": lambda m: np.argmin(cc[m]),
               "max_a": lambda m: np.argmax(ac[m]), "min_a": lambda m: np.argmin(ac[m]), "max_c": lambda m: np.argmax(cc[m])}
    _pick = lambda mask, fb, mode="mean": (fb, "GUESSED") if len(hv[mask]) < 3 else (
        (hv[mask][pick_fn[mode](mask)].copy() if mode in pick_fn else np.mean(hv[mask], axis=0)), "FOUND")
    ear_b = (bc >= b_lo + 0.30 * hh) & (bc <= b_lo + 0.68 * hh) & (cc >= c_lo + 0.20 * cd) & (cc <= c_lo + 0.68 * cd)
    if has_face:
        chk_hi = 0.5 * float((points["EYE_L"] + points["EYE_R"]) @ up) - 0.15 * eye_sp
        chk_b = (bc >= min(float(points["NOSE_TIP"] @ up), chk_hi) - 0.30 * eye_sp) & (bc <= chk_hi) & (cc >= c_lo + 0.55 * cd)
    else:
        chk_b = (bc >= b_lo + 0.25 * hh) & (bc <= b_lo + 0.55 * hh) & (cc >= c_lo + 0.55 * cd)
    nb_b = float(np.clip((chin_b - 0.18 * head_h) if chin_b is not None else (b_lo + 0.04 * hh), b_all_lo + 0.02 * full_h, b_hi - 0.10 * head_h))
    nb_sel = head_v[(np.abs(b - nb_b) <= 0.06 * head_h) & (np.abs(a - mid_a) <= 0.65 * hw)]
    nb_item = ((pt(float(np.median(nb_sel @ lat)), nb_b, 0.5 * (float((nb_sel @ fwd).min()) + float((nb_sel @ fwd).max()))), "FOUND")
               if len(nb_sel) >= 3 else (pt(mid_a, nb_b, 0.5 * (c_lo + c_hi)), "GUESSED"))
    for name, (coords, status) in (
        ("crown", _pick(bc >= b_hi - 0.05 * hh, pt(mid_a, b_hi, 0.5 * (c_lo + c_hi)), "max_b")),
        ("occiput", _pick((bc >= b_lo + 0.35 * hh) & (bc <= b_lo + 0.80 * hh) & (np.abs(ac - mid_a) <= 0.25 * hw), pt(mid_a, b_lo + 0.60 * hh, c_lo), "min_c")),
        ("ear_l", _pick(ear_b & (ac >= mid_a), pt(mid_a + hw, b_lo + 0.50 * hh, 0.5 * (c_lo + c_hi)), "max_a")),
        ("ear_r", _pick(ear_b & (ac <= mid_a), pt(mid_a - hw, b_lo + 0.50 * hh, 0.5 * (c_lo + c_hi)), "min_a")),
        ("cheek_l", _pick(chk_b & (ac >= mid_a + 0.25 * hw) & (ac <= mid_a + 0.85 * hw), pt(mid_a + 0.55 * hw, b_lo + 0.42 * hh, c_lo + 0.80 * cd), "max_c")),
        ("cheek_r", _pick(chk_b & (ac <= mid_a - 0.25 * hw) & (ac >= mid_a - 0.85 * hw), pt(mid_a - 0.55 * hw, b_lo + 0.42 * hh, c_lo + 0.80 * cd), "max_c")),
        ("neck_base", nb_item),
    ):
        points[name], sources[name] = np.asarray(coords, dtype=np.float64).reshape(3), status


def _extract_head_landmarks(head_v, head_t, forward_hint, points, sources, eyeballs=None):
    fwd = np.array([0.0, -1.0, 0.0]) if forward_hint is None else np.asarray(forward_hint, dtype=np.float64)
    span = None
    try:
        prop = face_rig_landmarks.propose(head_v, head_t, forward=forward_hint)
        span = getattr(prop, "span", None)
        if prop.forward is not None and np.all(np.isfinite(prop.forward)):
            fwd = np.asarray(prop.forward, dtype=np.float64)
        for name, pt in prop.landmarks.items():
            arr = np.asarray(pt, dtype=np.float64).reshape(3)
            if not np.all(np.isfinite(arr)):
                continue
            status = "FOUND" if prop.status.get(name) == "FOUND" else "GUESSED"
            if not (name in points and sources.get(name) == "FOUND" and status != "FOUND"):
                points[name], sources[name] = arr, status
    except Exception:
        lo, hi = head_v.min(axis=0), head_v.max(axis=0)
        mid, dx, dz = 0.5 * (lo + hi), max(float(hi[0] - lo[0]), 1e-6), max(float(hi[2] - lo[2]), 1e-6)
        for name, coords in (("EYE_L", [mid[0] + 0.22 * dx, lo[1], lo[2] + 0.55 * dz]),
                             ("EYE_R", [mid[0] - 0.22 * dx, lo[1], lo[2] + 0.55 * dz]),
                             ("NOSE_TIP", [mid[0], lo[1], lo[2] + 0.42 * dz]),
                             ("CHIN", [mid[0], lo[1] + 0.1 * (hi[1] - lo[1]), lo[2] + 0.15 * dz])):
            if name not in points:
                points[name], sources[name] = np.array(coords, dtype=np.float64), "GUESSED"
    if isinstance(eyeballs, dict):
        for ek in ("L", "R"):
            if eyeballs.get(ek) is not None: points["EYE_" + ek], sources["EYE_" + ek] = np.asarray(eyeballs[ek][0], dtype=np.float64).reshape(3).copy(), "FOUND"
    _add_head_surface_landmarks(head_v, fwd, points, sources, span=span)
    try:
        d_pts, d_src = face3d.extract_dense_face_landmarks(head_v, head_t, points, forward=fwd)
        for name, arr in d_pts.items():
            status = d_src.get(name, "FOUND")
            if not (name in points and sources.get(name) == "FOUND" and status != "FOUND"):
                points[name], sources[name] = arr, status
        if {"MOUTH_L", "MOUTH_R", "EYE_L", "EYE_R"} <= points.keys():
            es = max(float(np.linalg.norm(points["EYE_L"] - points["EYE_R"])), 1e-4)
            mb = 0.5 * float(points["MOUTH_L"][2] + points["MOUTH_R"][2])
            for lk in ("LIP_UPPER", "LIP_LOWER"):
                if lk in points and abs(float(points[lk][2]) - mb) > 0.24 * es:
                    points.pop(lk, None); sources.pop(lk, None)
    except Exception:
        pass


def yaw_rotation_z(angle_rad):
    """Return ``(3, 3)`` rotation matrix around ``+Z`` by ``angle_rad``."""
    c, s = math.cos(float(angle_rad)), math.sin(float(angle_rad))
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


def estimate_character_yaw(verts, tris, region="AUTO"):
    """Estimate facing yaw ``rad`` from canonical ``-Y`` forward (so ``RotZ(-yaw)`` aligns front to ``-Y``)."""
    v, t = _as_mesh(verts, tris)
    if len(v) < 64 or len(t) < 64: return 0.0
    req = str(region or "AUTO").upper()
    resolved = detect_region(v, t) if req == "AUTO" else (req if req in ("HEAD", "BODY", "FULL_BODY") else "FULL_BODY")
    try:
        if resolved == "HEAD":
            prop = face_rig_landmarks.propose(v, t)
            fwd = np.asarray(prop.forward, dtype=np.float64).reshape(3) if prop.forward is not None else np.zeros(3)
            yaw = math.atan2(float(fwd[0]), -float(fwd[1])) if math.hypot(float(fwd[0]), float(fwd[1])) > 1e-4 else 0.0
            return 0.0 if abs(yaw) < math.radians(1.5) else yaw
        fwd0 = np.asarray(rig_auto_landmarks.find(v, t).body.direction_to_world(np.array([0.0, -1.0, 0.0])), dtype=np.float64).reshape(3)
        yaw0 = math.atan2(float(fwd0[0]), -float(fwd0[1])) if math.hypot(float(fwd0[0]), float(fwd0[1])) > 1e-4 else 0.0
    except Exception:
        return 0.0
    sc, rc = body3d._stratified_z_subsample(v, max_count=256), body3d._stratified_z_subsample(v, max_count=1536)
    cxy = np.median(sc[:, :2], axis=0); sc[:, :2] -= cxy; rc[:, :2] -= cxy
    diag = max(float(np.linalg.norm(v.max(axis=0) - v.min(axis=0))), 1e-6)

    def _score(ang):
        ca, sa = math.cos(-ang), math.sin(-ang)
        sx, sy = sc[:, 0] * ca - sc[:, 1] * sa, sc[:, 0] * sa + sc[:, 1] * ca
        rx, ry = rc[:, 0] * ca - rc[:, 1] * sa, rc[:, 0] * sa + rc[:, 1] * ca
        x_lo, x_hi, y_sp = float(np.percentile(sx, 1)), float(np.percentile(sx, 99)), float(np.percentile(sy, 99) - np.percentile(sy, 1))
        if y_sp > 1.05 * max(x_hi - x_lo, 1e-6): return 1e6 + y_sp
        px = 0.5 * (x_lo + x_hi)
        d = body3d._nearest_dist_cloud(np.column_stack([2.0 * px - sx, sy, sc[:, 2]]), np.column_stack([rx, ry, rc[:, 2]]))
        return float(np.median(d)) + 0.25 * float(np.mean(np.minimum(d, 0.03 * diag)))

    s0 = _score(yaw0); best_a, best_s, span = yaw0, s0, math.radians(52.0)
    for n_grid in (13, 7, 5):
        cen = best_a
        for a in np.linspace(cen - span, cen + span, n_grid):
            sa = _score(float(a))
            if sa < best_s: best_s, best_a = sa, float(a)
        span *= 0.28
    if abs(best_a - yaw0) >= math.radians(1.5) and best_s > 0.72 * s0: best_a = yaw0
    yaw = math.atan2(math.sin(best_a), math.cos(best_a))
    return 0.0 if abs(yaw) < math.radians(1.5) else yaw


def extract_mesh_landmarks(verts, tris, region="AUTO", *, canonicalize_yaw=True, eyeballs=None):
    """Extract body and/or head landmarks with ``FOUND``/``GUESSED`` provenance tags."""
    v, t = _as_mesh(verts, tris)
    req = str(region or "AUTO").upper()
    resolved = detect_region(v, t) if req == "AUTO" else (req if req in ("HEAD", "BODY", "FULL_BODY") else "FULL_BODY")
    points, sources = {}, {}
    if len(v) == 0: return {"region": resolved, "points": points, "sources": sources, "found_count": 0, "guessed_count": 0}
    yaw = estimate_character_yaw(v, t, region=resolved) if canonicalize_yaw else 0.0
    c_rot, r_rot = (v.mean(axis=0), yaw_rotation_z(-yaw)) if abs(yaw) >= math.radians(1.5) else (None, None)
    vw, neck_z, fwd_hint = ((v - c_rot) @ r_rot.T + c_rot if r_rot is not None else v), None, None
    eb_w = ({k: (((np.asarray(val[0], dtype=np.float64).reshape(3) - c_rot) @ r_rot.T + c_rot), float(val[1])) for k, val in eyeballs.items()} if (isinstance(eyeballs, dict) and r_rot is not None) else eyeballs)
    if resolved in ("BODY", "FULL_BODY"): _body, neck_z, fwd_hint = _extract_body_landmarks(vw, t, points, sources)
    if resolved in ("HEAD", "FULL_BODY"):
        hv, ht = (_crop_head_mesh(vw, t, neck_z - 0.03 * max(float(vw[:, 2].max() - vw[:, 2].min()), 1e-6))
                  if (resolved == "FULL_BODY" and neck_z is not None) else (vw, t))
        _extract_head_landmarks(hv, ht, fwd_hint if resolved == "FULL_BODY" else None, points, sources, eyeballs=eb_w)
    clean_pts, clean_src = {}, {}
    for name, arr in points.items():
        a = np.asarray(arr, dtype=np.float64).reshape(3)
        if np.all(np.isfinite(a)):
            clean_pts[name] = ((a - c_rot) @ r_rot + c_rot) if r_rot is not None else a
            clean_src[name] = "FOUND" if sources.get(name) == "FOUND" else "GUESSED"
    found_n = sum(1 for s in clean_src.values() if s == "FOUND")
    return {"region": resolved, "points": clean_pts, "sources": clean_src, "found_count": found_n, "guessed_count": len(clean_src) - found_n}


def match_landmarks(src_lm, tgt_lm, custom_pairs=()):
    """Intersect auto landmarks and merge custom override pairs into weighted ``(K, 3)`` arrays."""
    s_map, t_map = (src_lm.get("points", src_lm) if isinstance(src_lm, dict) else {}), (tgt_lm.get("points", tgt_lm) if isinstance(tgt_lm, dict) else {})
    s_src, t_src = (src_lm.get("sources", {}) if isinstance(src_lm, dict) else {}), (tgt_lm.get("sources", {}) if isinstance(tgt_lm, dict) else {})
    merged = {}
    for name in sorted(set(s_map) & set(t_map)):
        sp, tp = np.asarray(s_map[name], dtype=np.float64).reshape(3), np.asarray(t_map[name], dtype=np.float64).reshape(3)
        if np.all(np.isfinite(sp)) and np.all(np.isfinite(tp)):
            merged[name] = (sp, tp, 1.2 if (s_src.get(name) == "FOUND" and t_src.get(name) == "FOUND") else 0.5)
    for pair in validate_landmark_pairs(custom_pairs or ()):
        merged[pair["name"]] = (np.asarray(pair["source"], dtype=np.float64), np.asarray(pair["target"], dtype=np.float64), 3.0 * float(pair["weight"]))
    if not merged:
        return np.zeros((0, 3)), np.zeros((0, 3)), np.zeros((0,)), []
    names = list(merged.keys())
    return (np.stack([merged[n][0] for n in names], axis=0), np.stack([merged[n][1] for n in names], axis=0),
            np.array([merged[n][2] for n in names], dtype=np.float64), names)


def umeyama_similarity(src_pts, tgt_pts, weights=None):
    """Exact weighted Umeyama similarity transform ``(scale, R(3,3), t(3,))`` with ``det(R) = +1``."""
    x, y = np.asarray(src_pts, dtype=np.float64).reshape(-1, 3), np.asarray(tgt_pts, dtype=np.float64).reshape(-1, 3)
    n = len(x)
    if n == 0 or len(y) != n:
        return 1.0, np.eye(3, dtype=np.float64), np.zeros(3, dtype=np.float64)
    w = np.full(n, 1.0 / float(n), dtype=np.float64) if weights is None else np.maximum(np.asarray(weights, dtype=np.float64).reshape(n), 0.0)
    ws = float(w.sum())
    w = (w / ws) if ws > 1e-12 else np.full(n, 1.0 / float(n), dtype=np.float64)
    if n == 1:
        return 1.0, np.eye(3, dtype=np.float64), (y[0] - x[0]).copy()
    mu_x, mu_y = np.sum(w[:, None] * x, axis=0), np.sum(w[:, None] * y, axis=0)
    xc, yc = x - mu_x[None, :], y - mu_y[None, :]
    var_x = float(np.sum(w * np.sum(xc * xc, axis=1)))
    if var_x < 1e-12:
        return 1.0, np.eye(3, dtype=np.float64), mu_y - mu_x
    u, d, vt = np.linalg.svd((yc * w[:, None]).T @ xc)
    s_diag = np.ones(3, dtype=np.float64)
    if float(np.linalg.det(u) * np.linalg.det(vt)) < 0.0:
        s_diag[2] = -1.0
    rot = (u * s_diag[None, :]) @ vt
    scale = float(np.sum(d * s_diag) / var_x)
    scale = scale if (math.isfinite(scale) and scale > 1e-4) else 1.0
    return scale, rot, mu_y - scale * (rot @ mu_x)


def apply_similarity(verts, scale, R, t):
    """Apply similarity transform ``scale * (verts @ R.T) + t``."""
    return (np.asarray(verts, dtype=np.float64).reshape(-1, 3) @ np.asarray(R, dtype=np.float64).reshape(3, 3).T) * float(scale) + np.asarray(t, dtype=np.float64).reshape(1, 3)


_smoothstep = body3d.smoothstep


def align_limb_poses(verts, src_lm, tgt_lm, edges=None, **kwargs):
    """Smoothly pre-align upper/lower arms, legs, hands, and feet with forearm palm-roll alignment."""
    return body3d.align_limb_poses(verts, src_lm, tgt_lm, edges=edges, **kwargs)


def fit_rbf_warp(src_pts, tgt_pts, reg=1e-3, weights=None):
    """Fit 3D polyharmonic spline (``phi(r) = r`` + affine polynomial) with local 3-NN regularization."""
    x, y = np.asarray(src_pts, dtype=np.float64).reshape(-1, 3), np.asarray(tgt_pts, dtype=np.float64).reshape(-1, 3)
    k = len(x)
    if k == 0 or len(y) != k:
        return {"anchors": np.zeros((0, 3)), "coeffs": np.zeros((0, 3)), "affine": np.vstack([np.zeros((1, 3)), np.eye(3)]), "identity": True}
    if k == 1:
        return {"anchors": x.copy(), "coeffs": np.zeros((1, 3)), "affine": np.vstack([(y[0] - x[0])[None, :], np.eye(3)]), "identity": False}
    phi = np.sqrt(np.sum((x[:, None, :] - x[None, :, :]) ** 2, axis=2))
    mean_d = max(float(np.mean(phi)), 1e-4)
    w = np.ones(k) if weights is None else np.maximum(np.asarray(weights, dtype=np.float64).reshape(k), 1e-3)
    if k >= 4:
        phi_ns = phi + np.diag(np.full(k, np.inf))
        d_loc = np.median(np.partition(phi_ns, 2, axis=1)[:, :3], axis=1)
        reg_scale = np.maximum(np.minimum(d_loc, 0.35 * mean_d), 1e-4 * mean_d)
    else:
        reg_scale = np.full(k, mean_d, dtype=np.float64)
    p_mat, lhs, rhs = np.hstack([np.ones((k, 1), dtype=np.float64), x]), np.zeros((k + 4, k + 4), dtype=np.float64), np.zeros((k + 4, 3), dtype=np.float64)
    lhs[:k, :k] = -phi + np.diag(max(float(reg), 0.0) * reg_scale / w)
    lhs[:k, k:], lhs[k:, :k], lhs[k:, k:], rhs[:k, :] = p_mat, p_mat.T, -1e-8 * np.eye(4, dtype=np.float64), y - x
    try:
        sol = np.linalg.solve(lhs, rhs)
        if not np.all(np.isfinite(sol)):
            raise np.linalg.LinAlgError("non-finite RBF solution")
    except np.linalg.LinAlgError:
        sol, *_ = np.linalg.lstsq(lhs, rhs, rcond=None)
    affine = sol[k:, :].copy()
    affine[1:, :] += np.eye(3, dtype=np.float64)
    return {"anchors": x.copy(), "coeffs": (-sol[:k, :]).copy(), "affine": affine, "identity": False}


def eval_rbf_warp(warp, query_pts):
    """Evaluate a fitted 3D polyharmonic spline warp on ``query_pts (M, 3)``."""
    q = np.asarray(query_pts, dtype=np.float64).reshape(-1, 3)
    if len(q) == 0 or warp.get("identity"):
        return q.copy()
    anchors, coeffs, affine, out = warp["anchors"], warp["coeffs"], warp["affine"], np.empty_like(q)
    for i0 in range(0, len(q), 2048):
        qc = q[i0:i0 + 2048]
        nonlin = np.sqrt(np.sum((qc[:, None, :] - anchors[None, :, :]) ** 2, axis=2)) @ coeffs if len(anchors) else 0.0
        out[i0:i0 + 2048] = nonlin + affine[0][None, :] + qc @ affine[1:, :]
    return out
