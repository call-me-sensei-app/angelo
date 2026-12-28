# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Profile-free humanoid body frame & bone-role inference from raw geometry and optional armature bones.

Zero conversion profiles: derives vertical cross-sections, anatomical landmarks (crotch, hip, waist,
chest, shoulder, neck), A-pose/T-pose arm angles, and semantic bone roles purely from 3D geometry.
Lazy-imports ``numpy``.
"""

from dataclasses import dataclass
import math

from .cloth_arm_profile import measure_arms
from .cloth_refit_orient import _split_side_base, identity_orient, infer_avatar_orientation, skeleton_vertical_bounds


N_SLICES = 48


@dataclass
class BodyFrame:
    """Profile-free spatial summary of a humanoid body mesh + optional armature."""

    z_min: float
    z_max: float
    height: float
    center_x: float
    center_y: float
    z_crotch: float
    z_hip: float
    z_waist: float
    z_chest: float
    z_shoulder: float
    z_neck: float
    shoulder_half_x: float
    arm_angle_l: float      # Radians below horizontal (0 = T-pose, ~0.75 = A-pose)
    arm_angle_r: float
    slice_z: object         # np.ndarray (N_SLICES,)
    slice_cx: object        # np.ndarray (N_SLICES,)
    slice_cy: object        # np.ndarray (N_SLICES,)
    slice_rx: object        # np.ndarray (N_SLICES,) trunk/leg half-width
    slice_ry: object        # np.ndarray (N_SLICES,) trunk/leg half-depth
    slice_full_rx: object   # np.ndarray (N_SLICES,) including arms
    bone_roles: dict        # semantic role -> bone name
    arm_y_l: float = 0.0    # Mean Y of left arm centerline
    arm_y_r: float = 0.0    # Mean Y of right arm centerline
    orient: object = None   # AvatarOrient mapping world <-> canonical (-Y fwd, +X left)
    elbow_info: dict = None  # side -> (x, y, z, forearm_angle_rad, wrist_y)
    arm_paths: dict = None   # side -> canonical shoulder, elbow and wrist positions
    arm_radii: dict = None   # side -> measured bicep, elbow and wrist radii

    def sample_slice(self, z_vals):
        """Interpolate (cx, cy, rx, ry) at array of heights ``z_vals``."""
        import numpy as np
        z = np.asarray(z_vals, dtype=np.float64)
        return (
            np.interp(z, self.slice_z, self.slice_cx),
            np.interp(z, self.slice_z, self.slice_cy),
            np.interp(z, self.slice_z, self.slice_rx),
            np.interp(z, self.slice_z, self.slice_ry),
        )


def _name_side(name):
    return _split_side_base(name)[0]


def _name_hint_score(name, role):
    """Gentle tie-breaker score from bone name; geometry remains primary so unnamed bones still resolve."""
    low = name.lower()
    hints = {
        "hips": ("hip", "pelvis", "root"), "spine": ("spine", "waist", "abdomen"),
        "chest": ("chest", "upper_chest", "thorax", "spine.002", "spine2", "spine1"),
        "neck": ("neck",), "head": ("head",), "clavicle": ("clavicle", "collar", "shoulder"),
        "upper_arm": ("upper_arm", "upperarm", "arm_upper", "arm", "bicep", "humerus"),
        "forearm": ("forearm", "lower_arm", "lowerarm", "elbow", "ulna"),
        "thigh": ("thigh", "upper_leg", "upleg", "femur", "leg_upper"),
        "shin": ("shin", "calf", "lower_leg", "lowleg", "leg_lower", "knee"),
    }
    base = role[:-2] if role.endswith(("_l", "_r")) else role
    return 0.35 if any(tok in low for tok in hints.get(base, ())) else 0.0


def infer_bone_roles(bones, z_min, z_max, center_x, center_y):
    """Profile-free humanoid bone role resolver from 3D bone geometry + hierarchy (optional name tie-breakers).

    ``bones`` is a sequence of dicts: ``{name, head, tail, parent, deform}`` in world space.
    """
    if not bones:
        return {}
    height = max(float(z_max - z_min), 1e-4)
    by_name = {b["name"]: b for b in bones}
    children = {b["name"]: [] for b in bones}
    for b in bones:
        p = b.get("parent")
        if p in children:
            children[p].append(b["name"])

    def _norm_z(pt): return (float(pt[2]) - z_min) / height
    def _norm_x(pt): return (float(pt[0]) - center_x) / height
    def _blen(b):
        h, t = b["head"], b["tail"]
        return math.sqrt((t[0] - h[0]) ** 2 + (t[1] - h[1]) ** 2 + (t[2] - h[2]) ** 2)
    def _is_helper(name):
        low = name.lower()
        return low.startswith(("cor_", "cor.", "mch-", "mch_", "org-", "org_")) or any(
            t in low for t in ("helper", "corrective", "twist")
        )

    all_deform = [b for b in bones if b.get("deform", True)] or list(bones)
    deform_bones = [b for b in all_deform if not _is_helper(b["name"])] or all_deform
    roles = {}

    # 1. Central trunk bones: unsided, near midline, and non-downward (never legs or COR helpers).
    trunk = [
        b for b in deform_bones
        if (not _name_side(b["name"])) and abs(_norm_x(b["head"])) < 0.055 and abs(_norm_x(b["tail"])) < 0.055
        and _blen(b) > 0.015 * height and _norm_z(b["tail"]) >= _norm_z(b["head"]) - 0.02
    ] or [
        b for b in deform_bones
        if abs(_norm_x(b["head"])) < 0.055 and abs(_norm_x(b["tail"])) < 0.055 and _blen(b) > 0.015 * height
    ]
    trunk_sorted = sorted(trunk, key=lambda b: (_norm_z(b["head"]) + _norm_z(b["tail"])) * 0.5)
    hips_cands = [b for b in trunk_sorted if 0.30 <= _norm_z(b["head"]) <= 0.65]
    if hips_cands:
        roles["hips"] = max(
            hips_cands,
            key=lambda b: _name_hint_score(b["name"], "hips") - abs(_norm_z(b["head"]) - 0.48),
        )["name"]
    elif trunk_sorted:
        roles["hips"] = trunk_sorted[0]["name"]

    upper_trunk = [b for b in trunk_sorted if b["name"] != roles.get("hips") and _norm_z(b["head"]) >= 0.42]
    torso_mid = [b for b in upper_trunk if _norm_z(b["head"]) <= 0.78]
    if torso_mid:
        roles["spine"] = min(torso_mid, key=lambda b: _norm_z(b["head"]) - 0.1 * _name_hint_score(b["name"], "spine"))["name"]
        chest_cands = [b for b in torso_mid if b["name"] != roles["spine"]]
        if chest_cands:
            roles["chest"] = max(chest_cands, key=lambda b: _norm_z(b["tail"]) + _name_hint_score(b["name"], "chest"))["name"]
        else:
            roles["chest"] = roles["spine"]
    assigned_mid = {roles.get("hips"), roles.get("spine"), roles.get("chest")}
    trunk_set = {b["name"] for b in trunk}
    high_cands = []
    chest_name = roles.get("chest") or roles.get("spine")
    if chest_name in children:
        stack, seen_c = list(children[chest_name]), set()
        while stack:
            cname = stack.pop(0)
            if cname in seen_c or cname in assigned_mid:
                continue
            seen_c.add(cname)
            cb = by_name.get(cname)
            if cb is not None and cname in trunk_set and _norm_z(cb["head"]) >= 0.60:
                high_cands.append(cb)
            stack.extend(children.get(cname, ()))
    if not high_cands:
        high_cands = [b for b in upper_trunk if _norm_z(b["head"]) >= 0.64 and b["name"] not in assigned_mid]
    if high_cands:
        neck_b = min(high_cands, key=lambda b: _norm_z(b["head"]) - 0.25 * _name_hint_score(b["name"], "neck"))
        rest_high = [b for b in high_cands if b["name"] != neck_b["name"]]
        if not rest_high and _name_hint_score(neck_b["name"], "head") > 0.0 and _name_hint_score(neck_b["name"], "neck") == 0.0:
            roles["head"] = neck_b["name"]
        else:
            roles["neck"] = neck_b["name"]
            if rest_high:
                roles["head"] = max(rest_high, key=lambda b: _norm_z(b["tail"]) + _name_hint_score(b["name"], "head"))["name"]

    # 2. Lateral limbs per side: L (+X in Blender -Y forward) and R (-X)
    for side, sign in (("l", 1.0), ("r", -1.0)):
        side_bones = [
            b for b in deform_bones
            if _blen(b) > 0.025 * height and (
                (0.5 * (_norm_x(b["head"]) + _norm_x(b["tail"])) * sign > 0.022)
                or (_name_side(b["name"]) == side.upper() and 0.5 * (_norm_x(b["head"]) + _norm_x(b["tail"])) * sign >= -0.01)
            )
        ]

        arm_cands = [
            b for b in side_bones
            if 0.52 <= _norm_z(b["head"]) <= 0.90
            and (_norm_x(b["tail"]) - _norm_x(b["head"])) * sign > 0.015
        ]
        if not arm_cands:
            arm_cands = [
                b for b in side_bones
                if 0.56 <= _norm_z(b["head"]) <= 0.90
                and abs(_norm_x(b["head"])) >= 0.06
                and (_norm_z(b["head"]) - _norm_z(b["tail"])) > 0.05
            ]
        clav_cands = [b for b in arm_cands if abs(_norm_x(b["head"])) < 0.095 and abs(_norm_x(b["tail"])) < 0.19]
        if clav_cands:
            clav = max(
                clav_cands,
                key=lambda b: _name_hint_score(b["name"], "clavicle") + (0.2 if children.get(b["name"]) else 0.0) - abs(_norm_x(b["head"])),
            )
            roles["clavicle_" + side] = clav["name"]

        ua_cands = [
            b for b in arm_cands
            if b["name"] != roles.get("clavicle_" + side) and 0.05 <= abs(_norm_x(b["head"])) <= 0.28
        ]
        if ua_cands:
            clav_name = roles.get("clavicle_" + side)
            ua = max(
                ua_cands,
                key=lambda b: (
                    (0.6 if b.get("parent") == clav_name else 0.0)
                    + _name_hint_score(b["name"], "upper_arm")
                    + 1.5 * (_blen(b) / height)
                    - abs(_norm_x(b["head"]) * sign - 0.11)
                ),
            )
            roles["upper_arm_" + side] = ua["name"]
            fa_cands = [by_name[c] for c in children.get(ua["name"], ()) if c in by_name and _blen(by_name[c]) > 0.03 * height]
            if fa_cands:
                roles["forearm_" + side] = max(
                    fa_cands,
                    key=lambda b: _name_hint_score(b["name"], "forearm") + _blen(b) / height,
                )["name"]

        leg_cands = [
            b for b in side_bones
            if 0.18 <= _norm_z(b["head"]) <= 0.65
            and (_norm_z(b["head"]) - _norm_z(b["tail"])) > 0.05
            and abs(_norm_x(b["head"])) < 0.22
        ]
        if leg_cands:
            thigh = max(
                leg_cands,
                key=lambda b: _norm_z(b["head"]) + _name_hint_score(b["name"], "thigh") + 0.5 * (_blen(b) / height),
            )
            roles["thigh_" + side] = thigh["name"]
            shin_cands = [
                by_name[c] for c in children.get(thigh["name"], ())
                if c in by_name and (_norm_z(by_name[c]["head"]) - _norm_z(by_name[c]["tail"])) > 0.04
            ]
            if shin_cands:
                roles["shin_" + side] = max(
                    shin_cands,
                    key=lambda b: _name_hint_score(b["name"], "shin") + _blen(b) / height,
                )["name"]
    return roles


def _estimate_arm_angle_from_bones(bones, roles, side):
    b = bones.get(roles.get("upper_arm_" + side))
    if b is None:
        return None, None, None
    dx, dz = abs(float(b["tail"][0]) - float(b["head"][0])), float(b["head"][2]) - float(b["tail"][2])
    el = None
    fb = bones.get(roles.get("forearm_" + side))
    if fb is not None:
        fdx, fdz = abs(float(fb["tail"][0]) - float(fb["head"][0])), float(fb["head"][2]) - float(fb["tail"][2])
        el = (float(fb["head"][0]), float(fb["head"][1]), float(fb["head"][2]), math.atan2(fdz, max(fdx, 1e-5)), float(fb["tail"][1]))
    return math.atan2(dz, max(dx, 1e-5)), b["head"], el


def _arm_vertex_mask_from_bones(verts, bones, bone_roles, center_x, height):
    """Identify arm/hand vertices via bone-segment proximity so hanging arms never contaminate trunk slices."""
    import numpy as np

    n = len(verts)
    if not bones or not bone_roles or n == 0:
        return np.zeros(n, dtype=bool)
    by_name = {b["name"]: b for b in bones}
    children = {b["name"]: [] for b in bones}
    for b in bones:
        if b.get("parent") in children:
            children[b["parent"]].append(b["name"])
    arm_names = set()
    for role in ("upper_arm_l", "upper_arm_r", "forearm_l", "forearm_r", "hand_l", "hand_r"):
        q = [bone_roles[role]] if bone_roles.get(role) in by_name else []
        while q:
            cur = q.pop(0)
            if cur not in arm_names and cur in by_name:
                arm_names.add(cur)
                q.extend(children.get(cur, ()))
    if not arm_names:
        return np.zeros(n, dtype=bool)

    arm_segs, upper_arm_set = [], {bone_roles.get("upper_arm_l"), bone_roles.get("upper_arm_r")}
    for name in arm_names:
        h, t = np.asarray(by_name[name]["head"], dtype=np.float64), np.asarray(by_name[name]["tail"], dtype=np.float64)
        if name in upper_arm_set: h = h + 0.12 * (t - h)
        if not any(c in arm_names for c in children.get(name, ())):
            d, dl = t - h, float(np.linalg.norm(t - h))
            if dl > 1e-5: t = t + (d / dl) * (0.09 * height)
        arm_segs.append((h, t))
    clav = {bone_roles.get("clavicle_l"), bone_roles.get("clavicle_r")}
    core_segs = [(np.asarray(b["head"], dtype=np.float64), np.asarray(b["tail"], dtype=np.float64))
                 for b in bones if b["name"] not in arm_names and b["name"] not in clav and b.get("deform", True)]
    for cname in clav:
        if cname in by_name:
            ch, ct = np.asarray(by_name[cname]["head"], dtype=np.float64), np.asarray(by_name[cname]["tail"], dtype=np.float64)
            core_segs.append((ch, ch + 0.78 * (ct - ch)))
    if not core_segs:
        return np.zeros(n, dtype=bool)

    def _min_seg_d2(segs):
        best = np.full(n, np.inf, dtype=np.float64)
        for h, t in segs:
            ab = t - h
            u = np.clip(((verts - h) @ ab) / max(float(np.dot(ab, ab)), 1e-10), 0.0, 1.0)
            np.minimum(best, np.sum((verts - (h[None, :] + u[:, None] * ab[None, :])) ** 2, axis=1), out=best)
        return best

    sh_z = max(float(by_name[bone_roles[r]]["head"][2]) for r in ("upper_arm_l", "upper_arm_r") if r in bone_roles and bone_roles[r] in by_name)
    return (_min_seg_d2(arm_segs) < _min_seg_d2(core_segs) * 0.88) & (np.abs(verts[:, 0] - center_x) > 0.060 * height) & (verts[:, 2] <= sh_z + 0.04 * height)


def _extract_trunk_pts(pts, center_x, height, t_s):
    """Separate central trunk/leg vertices from laterally hanging arms via 1D |x - center_x| gap clustering."""
    import numpy as np

    if len(pts) < 4 or not (0.24 <= t_s <= 0.78):
        return pts
    adx = np.abs(pts[:, 0] - center_x)
    order = np.argsort(adx, kind="stable")
    sa = adx[order]
    gaps = np.diff(sa)
    # Keep inner-thigh crotch gap (< 0.048 * H) intact; split on the clear torso-to-arm gap outside it
    gap_thr = max(0.015 * height, 0.020) if len(pts) >= 40 else max(0.030 * height, 0.036)
    for j in range(2, len(gaps)):
        if sa[j] >= 0.048 * height and gaps[j] > gap_thr:
            cutoff = sa[j] + 0.5 * gaps[j]
            kept = pts[adx <= cutoff]
            if len(kept) >= 3:
                return kept
            break
    return pts


def _smooth_profile_1d(arr):
    import numpy as np

    out = arr.copy()
    if len(arr) >= 3:
        out[1:-1] = 0.2 * arr[:-2] + 0.6 * arr[1:-1] + 0.2 * arr[2:]
    return out


def infer_body_frame(body_verts, bones=None):
    """Infer profile-free ``BodyFrame`` directly from target body vertex array ``(M, 3)`` + optional bones."""
    import numpy as np

    raw_verts = np.asarray(body_verts, dtype=np.float64)
    if raw_verts.ndim != 2 or raw_verts.shape[0] < 4 or raw_verts.shape[1] != 3:
        raise ValueError("Target body requires at least 4 3D vertices")
    orient = infer_avatar_orientation(raw_verts, bones)
    verts = orient.to_canonical(raw_verts)
    bones_c = orient.bones_to_canonical(bones or [])

    z = verts[:, 2]
    z_min, z_max, is_partial = skeleton_vertical_bounds(verts, bones_c)
    height = max(z_max - z_min, 1e-4)

    t_all = (z - z_min) / height
    mid_mask = (t_all >= 0.45) & (t_all <= 0.68)
    mid_pts = verts[mid_mask] if np.count_nonzero(mid_mask) >= 8 else verts
    center_x = float(np.median(mid_pts[:, 0]))
    center_y = float(np.median(mid_pts[:, 1]))

    bone_roles = infer_bone_roles(bones_c, z_min, z_max, center_x, center_y)
    by_name = {b["name"]: b for b in bones_c}
    arm_vert_mask = _arm_vertex_mask_from_bones(verts, bones_c, bone_roles, center_x, height)

    edges_z = np.linspace(z_min, z_max, N_SLICES + 1)
    slice_z = 0.5 * (edges_z[:-1] + edges_z[1:])
    slice_cx, slice_cy = np.full(N_SLICES, center_x, dtype=np.float64), np.full(N_SLICES, center_y, dtype=np.float64)
    slice_rx, slice_ry = np.full(N_SLICES, 0.11 * height, dtype=np.float64), np.full(N_SLICES, 0.08 * height, dtype=np.float64)
    slice_full_rx = np.full(N_SLICES, 0.11 * height, dtype=np.float64)
    valid, bifurcated = np.zeros(N_SLICES, dtype=bool), np.zeros(N_SLICES, dtype=bool)
    has_l, has_r = bool(np.any(arm_vert_mask & (verts[:, 0] > center_x))), bool(np.any(arm_vert_mask & (verts[:, 0] < center_x)))
    for s in range(N_SLICES):
        lo, hi = edges_z[s], edges_z[s + 1]
        in_s = (z >= lo) & (z <= hi if s == N_SLICES - 1 else z < hi)
        pts = verts[in_s]
        if len(pts) < 3:
            continue
        t_s = (slice_z[s] - z_min) / height
        slice_full_rx[s] = float(np.percentile(np.abs(pts[:, 0] - center_x), 97))
        if has_l and has_r:
            trunk_pts = verts[in_s & (~arm_vert_mask)]
            if len(trunk_pts) < 3:
                continue
        else:
            cand_pts = verts[in_s & (~arm_vert_mask)] if (has_l or has_r) else pts
            trunk_pts = _extract_trunk_pts(cand_pts if len(cand_pts) >= 3 else pts, center_x, height, t_s)
        valid[s] = True
        slice_cx[s], slice_cy[s] = float(np.median(trunk_pts[:, 0])), float(np.median(trunk_pts[:, 1]))
        slice_rx[s] = max(float(np.percentile(np.abs(trunk_pts[:, 0] - slice_cx[s]), 95)), 0.015 * height)
        slice_ry[s] = max(float(np.percentile(np.abs(trunk_pts[:, 1] - slice_cy[s]), 95)), 0.015 * height)
        if 0.12 <= t_s <= 0.54:
            left_n = int(np.count_nonzero(trunk_pts[:, 0] > center_x + 0.012 * height))
            right_n = int(np.count_nonzero(trunk_pts[:, 0] < center_x - 0.012 * height))
            mid_n = int(np.count_nonzero(np.abs(trunk_pts[:, 0] - center_x) <= 0.010 * height))
            if left_n >= 2 and right_n >= 2 and mid_n <= max(1, int(0.08 * len(trunk_pts))):
                bifurcated[s] = True

    if np.any(valid) and not np.all(valid):
        idx = np.arange(N_SLICES)
        for arr in (slice_cx, slice_cy, slice_rx, slice_ry, slice_full_rx):
            arr[~valid] = np.interp(idx[~valid], idx[valid], arr[valid])

    # Cap armpit/deltoid/shoulder-join slices (0.64..0.86) against arm-free torso width so rear delts never shift cy.
    torso_band = (slice_z >= z_min + 0.52 * height) & (slice_z <= z_min + 0.68 * height) & valid
    base_rx = float(np.median(slice_rx[torso_band])) if np.any(torso_band) else 0.10 * height
    base_rx = max(0.045 * height, min(0.15 * height, base_rx))
    sh_cap_rx = min(0.145 * height, max(base_rx * 1.30, 0.105 * height))
    for s in range(N_SLICES):
        t_s = (slice_z[s] - z_min) / height
        if 0.64 <= t_s <= 0.86 and slice_rx[s] > sh_cap_rx:
            lo, hi = edges_z[s], edges_z[s + 1]
            in_s = (z >= lo) & (z <= hi if s == N_SLICES - 1 else z < hi)
            pts = verts[in_s & (~arm_vert_mask)] if np.any(in_s & (~arm_vert_mask)) else verts[in_s]
            capped = pts[np.abs(pts[:, 0] - center_x) <= sh_cap_rx]
            if len(capped) >= 3:
                slice_cx[s], slice_cy[s] = float(np.median(capped[:, 0])), float(np.median(capped[:, 1]))
                slice_rx[s] = max(float(np.percentile(np.abs(capped[:, 0] - slice_cx[s]), 95)), 0.015 * height)
                slice_ry[s] = max(float(np.percentile(np.abs(capped[:, 1] - slice_cy[s]), 95)), 0.015 * height)

    for _ in range(2):
        slice_cx, slice_cy = _smooth_profile_1d(slice_cx), _smooth_profile_1d(slice_cy)
        slice_rx, slice_ry = _smooth_profile_1d(slice_rx), _smooth_profile_1d(slice_ry)

    bif_idx = np.flatnonzero(bifurcated)
    z_crotch = float(slice_z[bif_idx[-1]]) if len(bif_idx) else (z_min + 0.45 * height)
    th_zs = [float(by_name[bone_roles[r]]["head"][2]) for r in ("thigh_l", "thigh_r") if r in bone_roles and bone_roles[r] in by_name]
    if th_zs:
        z_crotch = max(z_min + 0.25 * height, min(z_max - 0.25 * height, sum(th_zs) / len(th_zs) - 0.025 * height))

    arm_l_ang, sh_l, el_l = _estimate_arm_angle_from_bones(by_name, bone_roles, "l")
    arm_r_ang, sh_r, el_r = _estimate_arm_angle_from_bones(by_name, bone_roles, "r")
    nk_idx = np.flatnonzero((slice_z >= z_min + 0.76 * height) & (slice_z <= z_min + 0.90 * height))
    neck_s = int(nk_idx[np.argmin(slice_rx[nk_idx])]) if len(nk_idx) else int(0.84 * N_SLICES)
    geom_z_neck, neck_rx = float(slice_z[neck_s]), float(slice_rx[neck_s])
    ch_band = (slice_z >= z_min + 0.62 * height) & (slice_z <= z_min + 0.74 * height)
    chest_rx = float(np.median(slice_rx[ch_band])) if np.any(ch_band) else base_rx
    sh_thr = max(neck_rx * 2.05, min(chest_rx * 1.12, 0.105 * height), 0.095 * height)
    sh_s = next((s for s in range(neck_s - 1, -1, -1) if (slice_z[s] - z_min) / height >= 0.72 and slice_full_rx[s] >= sh_thr), None)
    if sh_s is None:
        up_idx = np.flatnonzero((slice_z >= z_min + 0.74 * height) & (slice_z <= z_min + 0.85 * height))
        sh_s = int(up_idx[np.argmax(slice_rx[up_idx])]) if len(up_idx) else int(0.80 * N_SLICES)
    geom_z_shoulder, geom_sh_hx = float(slice_z[sh_s]), min(max(float(slice_rx[sh_s]), chest_rx * 1.08), 0.165 * height)
    if sh_l is not None and sh_r is not None:
        bone_z_sh, bone_sh_hx = 0.5 * (float(sh_l[2]) + float(sh_r[2])), max(0.5 * abs(float(sh_l[0]) - float(sh_r[0])), 0.055 * height)
        if (not is_partial) and (bone_z_sh < geom_z_shoulder - 0.045 * height or (neck_rx < 0.85 * chest_rx and bone_z_sh > geom_z_neck)):
            z_shoulder, shoulder_half_x = geom_z_shoulder, min(bone_sh_hx, geom_sh_hx)
        else:
            z_shoulder, shoulder_half_x = bone_z_sh, min(bone_sh_hx, 0.17 * height)
    else:
        z_shoulder, shoulder_half_x = geom_z_shoulder, geom_sh_hx

    hip_hi = min(z_shoulder - 0.16 * height, z_crotch + 0.14 * height)
    hip_idx = np.flatnonzero((slice_z >= z_crotch) & (slice_z <= max(z_crotch + 0.03 * height, hip_hi)) & (valid if is_partial else True))
    z_hip = float(slice_z[hip_idx[np.argmax(slice_rx[hip_idx])]]) if len(hip_idx) else (z_crotch + 0.06 * height)
    waist_idx = np.flatnonzero((slice_z >= z_hip + 0.03 * height) & (slice_z <= z_shoulder - 0.09 * height) & (valid if is_partial else True))
    z_waist = float(slice_z[waist_idx[np.argmin(slice_rx[waist_idx])]]) if len(waist_idx) else (0.5 * (z_hip + z_shoulder))
    chest_idx = np.flatnonzero((slice_z >= z_waist + 0.03 * height) & (slice_z <= z_shoulder - 0.01 * height) & (valid if is_partial else True))
    z_chest = float(slice_z[chest_idx[np.argmax(slice_ry[chest_idx])]]) if len(chest_idx) else (0.5 * (z_waist + z_shoulder))
    neck_idx = np.flatnonzero((slice_z >= z_shoulder + 0.015 * height) & (slice_z <= min(z_max, z_shoulder + 0.13 * height)) & (valid if is_partial else True))
    z_neck = float(slice_z[neck_idx[np.argmin(slice_rx[neck_idx])]]) if len(neck_idx) else min(z_max, z_shoulder + 0.05 * height)
    if "neck" in bone_roles and bone_roles["neck"] in by_name:
        nk_z = float(by_name[bone_roles["neck"]]["head"][2])
        if z_shoulder + 0.005 * height <= nk_z <= z_max - 0.04 * height and (is_partial or abs(nk_z - geom_z_neck) <= 0.06 * height):
            z_neck = nk_z

    arm_band = (z >= z_crotch - 0.08 * height) & (z <= z_shoulder + 0.06 * height)
    up_arm_lo = z_shoulder - 0.24 * height
    arm_y = {"l": center_y, "r": center_y}
    for is_left, side in ((True, "l"), (False, "r")):
        side_m = arm_band & ((verts[:, 0] > center_x + shoulder_half_x * 1.15) if is_left else (verts[:, 0] < center_x - shoulder_half_x * 1.15))
        pts = verts[side_m]
        if len(pts) >= 4:
            # Geometric midpoint of upper/mid arm Y (excludes bent elbow bias & forward-curled fingers).
            up_pts = pts[(pts[:, 2] >= up_arm_lo) & (np.abs(pts[:, 0] - center_x) <= shoulder_half_x + 0.24 * height)]
            ref_y = up_pts[:, 1] if len(up_pts) >= 4 else pts[:, 1]
            arm_y[side] = 0.5 * (float(np.percentile(ref_y, 10)) + float(np.percentile(ref_y, 90)))
            dx, dz = np.maximum(np.abs(pts[:, 0] - center_x) - shoulder_half_x, 0.0), z_shoulder - pts[:, 2]
            r_arm = np.hypot(dx, np.maximum(dz, 0.0))
            dm = (r_arm >= float(np.percentile(r_arm, 15))) & (r_arm <= float(np.percentile(r_arm, 65)))
            ang = max(-0.4, min(1.35, float(math.atan2(float(np.mean(dz[dm] if np.any(dm) else dz)), max(float(np.mean(dx[dm] if np.any(dm) else dx)), 1e-5)))))
        else:
            ang = 0.65
        if is_left and arm_l_ang is None: arm_l_ang = ang
        if (not is_left) and arm_r_ang is None: arm_r_ang = ang
    frame = BodyFrame(
        z_min=z_min, z_max=z_max, height=height, center_x=center_x, center_y=center_y,
        z_crotch=z_crotch, z_hip=z_hip, z_waist=z_waist, z_chest=z_chest, z_shoulder=z_shoulder, z_neck=z_neck,
        shoulder_half_x=shoulder_half_x, arm_angle_l=float(arm_l_ang), arm_angle_r=float(arm_r_ang),
        slice_z=slice_z, slice_cx=slice_cx, slice_cy=slice_cy, slice_rx=slice_rx, slice_ry=slice_ry,
        slice_full_rx=slice_full_rx, bone_roles=bone_roles, arm_y_l=arm_y["l"], arm_y_r=arm_y["r"],
        orient=orient if orient is not None else identity_orient((center_x, center_y)),
        elbow_info={k: v for k, v in (("l", el_l), ("r", el_r)) if v is not None},
    )
    frame.arm_paths, frame.arm_radii = measure_arms(frame, verts, by_name)
    return frame
