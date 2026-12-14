# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy geometry solvers for Rig & Skinning Transfer: canonical frame, roll transport, pivots, and joint refit.

Zero ``bpy`` and zero SciPy dependencies. All algorithms are 100% character-agnostic and rig-agnostic.
"""

import math
import numpy as np

from . import char_conform_body3d as body3d, char_conform_landmarks as lm_mod
from .rig_transfer_digits import (  # noqa: F401  re-exported for callers
    DIGIT_NAMES,
    build_digit_landmark_pairs,
    detect_hand_digits,
)

_CENTER_JOINTS = (
    ("SHOULDER_L", 0.45, 0.11, body3d.PART_ARM_L), ("SHOULDER_R", 0.45, 0.11, body3d.PART_ARM_R),
    ("ELBOW_L", 0.70, 0.09, body3d.PART_ARM_L), ("ELBOW_R", 0.70, 0.09, body3d.PART_ARM_R),
    ("WRIST_L", 0.65, 0.07, body3d.PART_ARM_L), ("WRIST_R", 0.65, 0.07, body3d.PART_ARM_R),
    ("HIP_L", 0.45, 0.12, body3d.PART_LEG_L), ("HIP_R", 0.45, 0.12, body3d.PART_LEG_R),
    ("KNEE_L", 0.72, 0.10, body3d.PART_LEG_L), ("KNEE_R", 0.72, 0.10, body3d.PART_LEG_R),
    ("ANKLE_L", 0.65, 0.08, body3d.PART_LEG_L), ("ANKLE_R", 0.65, 0.08, body3d.PART_LEG_R),
)


def _rot_z(angle_rad):
    c, s = math.cos(float(angle_rad)), math.sin(float(angle_rad))
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


def compute_character_frame(verts, tris=None, *, yaw_rad=None, region="AUTO"):
    """Estimate a canonical ``-Y``-facing character frame centered at bilateral symmetry plane ``x == 0``."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    if len(v) == 0:
        return {
            "yaw_rad": 0.0, "origin": np.zeros(3), "right": np.array([1.0, 0.0, 0.0]),
            "forward": np.array([0.0, -1.0, 0.0]), "pivot_x": 0.0, "asym_scale": 1.0,
            "r_to_can": np.eye(3), "r_from_can": np.eye(3), "rot": np.eye(3),
        }
    if yaw_rad is None:
        if tris is not None and len(tris) >= 4 and len(v) >= 24:
            yaw_rad = float(lm_mod.estimate_character_yaw(v, np.asarray(tris, dtype=np.int64)))
        else:
            yaw_rad = 0.0
    else:
        yaw_rad = float(yaw_rad)
    r_to_can = _rot_z(-yaw_rad)
    r_from_can = r_to_can.T
    rot = r_to_can.T  # Row-vector matrix: p_can = (p_world - origin) @ rot; p_world = p_can @ rot.T + origin
    vc = v @ rot
    if len(vc) >= 32:
        px, _sym_err, asym_scale = body3d.find_bilateral_plane_x(vc)
    else:
        px, asym_scale = float(np.median(vc[:, 0])), 1.0
    origin_can = np.array([float(px), float(np.median(vc[:, 1])), float(vc[:, 2].min())], dtype=np.float64)
    origin_w = origin_can @ rot.T
    return {
        "yaw_rad": yaw_rad, "origin": origin_w,
        "right": np.array([1.0, 0.0, 0.0]) @ rot.T,
        "forward": np.array([0.0, -1.0, 0.0]) @ rot.T,
        "pivot_x": 0.0, "asym_scale": float(asym_scale),
        "r_to_can": r_to_can, "r_from_can": r_from_can, "rot": rot,
    }


def to_canonical(pts, frame):
    arr = np.asarray(pts, dtype=np.float64)
    return (arr - frame["origin"]) @ frame["rot"]


def from_canonical(pts, frame):
    arr = np.asarray(pts, dtype=np.float64)
    return arr @ frame["rot"].T + frame["origin"]


def reflect_across_frame(pt, frame):
    """Reflect world point ``pt`` across the character's bilateral symmetry plane."""
    p = np.asarray(pt, dtype=np.float64).reshape(3)
    r = np.asarray(frame["right"], dtype=np.float64).reshape(3)
    o = np.asarray(frame["origin"], dtype=np.float64).reshape(3)
    return p - 2.0 * float(np.dot(p - o, r)) * r


def project_to_symmetry_plane(pt, frame):
    """Project a midline point onto the character's bilateral symmetry plane."""
    p = np.asarray(pt, dtype=np.float64).reshape(3)
    r = np.asarray(frame["right"], dtype=np.float64).reshape(3)
    o = np.asarray(frame["origin"], dtype=np.float64).reshape(3)
    return p - float(np.dot(p - o, r)) * r


def minimal_arc_rot(u_from, u_to):
    """Return proper 3x3 rotation matrix mapping unit vector ``u_from`` to ``u_to`` with zero extraneous twist."""
    a = np.asarray(u_from, dtype=np.float64).reshape(3)
    b = np.asarray(u_to, dtype=np.float64).reshape(3)
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if na < 1e-12 or nb < 1e-12:
        return np.eye(3, dtype=np.float64)
    a, b = a / na, b / nb
    c = float(np.clip(np.dot(a, b), -1.0, 1.0))
    if c > 1.0 - 1e-9:
        return np.eye(3, dtype=np.float64)
    if c < -1.0 + 1e-9:
        ref = np.array([1.0, 0.0, 0.0]) if abs(a[0]) < 0.85 else np.array([0.0, 1.0, 0.0])
        ax = np.cross(a, ref)
        ax /= max(float(np.linalg.norm(ax)), 1e-12)
        return 2.0 * np.outer(ax, ax) - np.eye(3, dtype=np.float64)
    v = np.cross(a, b)
    s2 = float(np.dot(v, v))
    k = np.array([[0.0, -v[2], v[1]], [v[2], 0.0, -v[0]], [-v[1], v[0], 0.0]], dtype=np.float64)
    return np.eye(3, dtype=np.float64) + k + (k @ k) * ((1.0 - c) / max(s2, 1e-18))


def compute_parallel_transport_z(oh, ot, nh, nt, orig_z_w, *, jacobian_rots=None, symmetry_pairs=(), frame=None):
    """Transport bone rest Z-axes accurately along actual endpoint swing ``(oh,ot)->(nh,nt)`` with optional L/R mirror."""
    nb = len(oh)
    out = np.empty((nb, 3), dtype=np.float64)
    for i in range(nb):
        u0, u1 = ot[i] - oh[i], nt[i] - nh[i]
        n1 = float(np.linalg.norm(u1))
        u1n = (u1 / n1) if n1 > 1e-9 else np.array([0.0, 0.0, 1.0])
        z_arc = minimal_arc_rot(u0, u1) @ orig_z_w[i]
        z_cand = z_arc
        if jacobian_rots is not None:
            zj = jacobian_rots[i] @ orig_z_w[i]
            zj_perp = zj - float(np.dot(zj, u1n)) * u1n
            zjn = float(np.linalg.norm(zj_perp))
            if zjn > 0.35 and float(np.dot(zj_perp, z_arc)) > 0.0:
                z_cand = zj_perp / zjn
        z_perp = z_cand - float(np.dot(z_cand, u1n)) * u1n
        zn = float(np.linalg.norm(z_perp))
        if zn < 1e-6:
            z_perp = z_arc - float(np.dot(z_arc, u1n)) * u1n
            zn = float(np.linalg.norm(z_perp))
        out[i] = (z_perp / zn) if zn > 1e-6 else orig_z_w[i]
    if symmetry_pairs:
        r_ax = np.asarray(frame["right"], dtype=np.float64).reshape(3) if frame is not None else np.array([1.0, 0.0, 0.0])
        for il, ir in symmetry_pairs:
            if not (0 <= il < nb and 0 <= ir < nb) or il == ir:
                continue
            zr_m = out[il] - 2.0 * float(np.dot(out[il], r_ax)) * r_ax
            if float(np.dot(zr_m, out[ir])) > 0.25:
                zm = out[ir] + zr_m
                zn = float(np.linalg.norm(zm))
                if zn > 1e-6:
                    out[ir] = zm / zn
                    zl_m = out[ir] - 2.0 * float(np.dot(out[ir], r_ax)) * r_ax
                    out[il] = zl_m / max(float(np.linalg.norm(zl_m)), 1e-12)
    return out


def _slice_cross_section_center(verts, pivot, axis, slab_half, max_r, side_x=0.0, mid_x=0.0, part_mask=None):
    """Compute consensus interior centroid of an orthogonal mesh cross-section around ``pivot``."""
    u = axis / max(float(np.linalg.norm(axis)), 1e-12)
    rel = verts - pivot[None, :]
    al = rel @ u
    perp = rel - al[:, None] * u[None, :]
    rp = np.linalg.norm(perp, axis=1)
    sel = (np.abs(al) <= slab_half) & (rp <= max_r)
    if abs(side_x) > 0.5:
        sel &= ((verts[:, 0] - mid_x) * side_x > -0.01 * max_r)
    if part_mask is not None:
        sel_p = sel & part_mask
        if int(np.count_nonzero(sel_p)) >= 12:
            sel = sel_p
    idx = np.flatnonzero(sel)
    if len(idx) < 12:
        return None
    r_p_med = max(float(np.median(rp[idx])), 1e-5)
    tight = rp[idx] <= min(max_r, 1.85 * r_p_med)
    if int(np.count_nonzero(tight)) >= 12:
        idx = idx[tight]
    p_s = perp[idx]
    ref = np.array([1.0, 0.0, 0.0] if abs(float(u[0])) <= 0.85 else [0.0, 1.0, 0.0], dtype=np.float64)
    e1 = ref - float(np.dot(ref, u)) * u
    e1 /= max(float(np.linalg.norm(e1)), 1e-12)
    e2 = np.cross(u, e1)
    c12 = np.column_stack([p_s @ e1, p_s @ e2])
    c0 = 0.5 * (np.percentile(c12, 5, axis=0) + np.percentile(c12, 95, axis=0))
    rc_vec = c12 - c0[None, :]
    r_c = np.linalg.norm(rc_vec, axis=1)
    sectors = np.floor(((np.arctan2(rc_vec[:, 1], rc_vec[:, 0]) + math.pi) / (2.0 * math.pi)) * 6.0).astype(np.int32) % 6
    if len(np.unique(sectors)) < 4:
        return None
    r_med = max(float(np.median(r_c)), 1e-5)
    core = r_c <= 1.35 * r_med
    if int(np.count_nonzero(core)) < 8:
        return None
    c_fin = 0.5 * (np.mean(c12[core], axis=0) + np.median(c12[core], axis=0))
    offset = c_fin[0] * e1 + c_fin[1] * e2
    off_len = float(np.linalg.norm(offset))
    if off_len > 0.55 * r_med:
        offset *= (0.55 * r_med) / off_len
    return pivot + offset, r_med


def enforce_bone_symmetry(nh, nt, symmetry_pairs, pivot_x=0.0, *, midline_mask=None, names=None):
    """Enforce exact canonical-X bilateral symmetry on ``symmetry_pairs`` and optionally snap midline bones."""
    nb, px = len(nh), float(pivot_x)
    paired = set()
    for pair in (symmetry_pairs or ()):
        il, ir = int(pair[0]), int(pair[1])
        if not (0 <= il < nb and 0 <= ir < nb) or il == ir:
            continue
        paired.add(il)
        paired.add(ir)
        for arr in (nh, nt):
            xl = px + 0.5 * ((arr[il, 0] - px) - (arr[ir, 0] - px))
            xr = 2.0 * px - xl
            ym, zm = 0.5 * (arr[il, 1] + arr[ir, 1]), 0.5 * (arr[il, 2] + arr[ir, 2])
            arr[il], arr[ir] = (xl, ym, zm), (xr, ym, zm)
    if midline_mask is not None:
        for bi in np.flatnonzero(midline_mask):
            nh[bi, 0] = px
            nt[bi, 0] = px
    elif names is not None and nb > 0:
        span = max(float(np.ptp(nh[:, 2])) if nb > 1 else 1.0, 0.25)
        for bi in range(nb):
            if bi not in paired and abs(float(nh[bi, 0]) - px) < 0.025 * span and abs(float(nt[bi, 0]) - px) < 0.025 * span:
                nh[bi, 0] = px
                nt[bi, 0] = px
    return nh, nt


def center_joint_pivots_cross_section(
    bone_heads, bone_tails, parent_indices, tgt_verts, tgt_lm,
    *, symmetry_pairs=(), pivot_x=None, min_length=1e-3, part_tags=None, midline_mask=None, bone_names=None,
):
    """Center refitted limb joint pivots inside canonical-space mesh cross-sections and shift helpers coherently."""
    nh = np.asarray(bone_heads, dtype=np.float64).reshape(-1, 3).copy()
    nt = np.asarray(bone_tails, dtype=np.float64).reshape(-1, 3).copy()
    tv = np.asarray(tgt_verts, dtype=np.float64).reshape(-1, 3)
    nb = len(nh)
    if nb == 0 or len(tv) < 32:
        return nh, nt, {"joints_centered": 0, "mean_shift_mm": 0.0}
    tp = body3d._pts_map(tgt_lm)[0]
    if not tp:
        return nh, nt, {"joints_centered": 0, "mean_shift_mm": 0.0}

    h_span = max(float(np.ptp(tv[:, 2])), 1e-4)
    mid_x = float(np.median(tv[:, 0])) if pivot_x is None else float(pivot_x)
    blens = np.linalg.norm(nt - nh, axis=1)
    shifts, joint_deltas = [], []

    for j_name, blend, r_frac, part_id in _CENTER_JOINTS:
        if j_name not in tp:
            continue
        anchor = tp[j_name]
        side_x = 1.0 if j_name.endswith("_L") else (-1.0 if j_name.endswith("_R") else 0.0)
        dh = np.linalg.norm(nh - anchor[None, :], axis=1)
        dt = np.linalg.norm(nt - anchor[None, :], axis=1)
        near_r = 0.055 * h_span
        near_h, near_t = np.flatnonzero(dh <= near_r), np.flatnonzero(dt <= near_r)
        if not len(near_h) and not len(near_t):
            continue
        cands = np.unique(np.concatenate([near_h, near_t]))
        prim = cands[blens[cands] >= 0.04 * h_span]
        if not len(prim):
            prim = cands
        best_b = int(prim[int(np.argmax(blens[prim]))])
        axis_v = nt[best_b] - nh[best_b]
        if float(np.linalg.norm(axis_v)) < 1e-6:
            axis_v = np.array([0.0, 0.0, -1.0], dtype=np.float64)
        pivot = nh[best_b].copy() if dh[best_b] <= dt[best_b] else nt[best_b].copy()
        pmask = (part_tags == part_id) if (part_tags is not None and len(part_tags) == len(tv)) else None
        res = _slice_cross_section_center(
            tv, pivot, axis_v, slab_half=0.018 * h_span, max_r=float(r_frac) * h_span,
            side_x=side_x, mid_x=mid_x, part_mask=pmask,
        )
        if res is None:
            continue
        centered, r_med = res
        delta = (centered - pivot) * float(blend)
        shift_m = float(np.linalg.norm(delta))
        if shift_m < 1e-6:
            continue
        shifts.append(shift_m * 1000.0)
        joint_deltas.append((pivot, delta, max(r_med * 1.5, 0.042 * h_span)))

    if not joint_deltas:
        return nh, nt, {"joints_centered": 0, "mean_shift_mm": 0.0}

    oh, ot = nh.copy(), nt.copy()
    for pivot, delta, sigma in joint_deltas:
        inv2s2 = 0.5 / max(sigma * sigma, 1e-12)
        wh = np.exp(-np.sum((oh - pivot[None, :]) ** 2, axis=1) * inv2s2)
        wt = np.exp(-np.sum((ot - pivot[None, :]) ** 2, axis=1) * inv2s2)
        wh[wh < 0.08] = 0.0
        wt[wt < 0.08] = 0.0
        nh += wh[:, None] * delta[None, :]
        nt += wt[:, None] * delta[None, :]

    enforce_bone_symmetry(nh, nt, symmetry_pairs, mid_x, midline_mask=midline_mask)
    vec = nt - nh
    lens = np.linalg.norm(vec, axis=1)
    for bi in np.flatnonzero(lens < float(min_length)):
        od = ot[bi] - oh[bi]
        ol = float(np.linalg.norm(od))
        d = (vec[bi] / lens[bi]) if lens[bi] > 1e-9 else ((od / ol) if ol > 1e-9 else np.array([0.0, 0.0, 1.0]))
        nt[bi] = nh[bi] + d * float(min_length)
    return nh, nt, {"joints_centered": len(shifts), "mean_shift_mm": round(float(np.mean(shifts)), 3) if shifts else 0.0}


def eval_joint_override_field(pts, auto_joints, joint_overrides):
    """Evaluate smooth localized Shepard displacement field at arbitrary 3D points ``pts (N, 3)``."""
    p = np.asarray(pts, dtype=np.float64).reshape(-1, 3)
    if len(p) == 0 or not auto_joints or not joint_overrides:
        return np.zeros_like(p), 0, 0.0
    anchors, deltas, moved = [], [], 0
    for j_name, pt in auto_joints.items():
        a = np.asarray(pt, dtype=np.float64).reshape(3)
        if j_name in joint_overrides and joint_overrides[j_name] is not None:
            o = np.asarray(joint_overrides[j_name], dtype=np.float64).reshape(3)
            d = o - a
            if float(np.linalg.norm(d)) > 1e-6:
                moved += 1
        else:
            d = np.zeros(3, dtype=np.float64)
        anchors.append(a)
        deltas.append(d)
    if moved == 0:
        return np.zeros_like(p), 0, 0.0
    anc, dlt = np.asarray(anchors, dtype=np.float64), np.asarray(deltas, dtype=np.float64)
    span = max(float(np.linalg.norm(anc.max(axis=0) - anc.min(axis=0))), 1e-4)
    if len(anc) >= 2:
        ad = np.linalg.norm(anc[:, None, :] - anc[None, :, :], axis=2)
        np.fill_diagonal(ad, np.inf)
        eps = np.minimum(0.008 * span, np.maximum(0.32 * np.min(ad, axis=1), 1e-4))
    else:
        eps = np.full(len(anc), 0.008 * span, dtype=np.float64)
    eps2 = (eps * eps)[None, :]
    max_r = 0.24 * span
    moved_m = np.linalg.norm(dlt, axis=1) > 1e-6
    out = np.empty_like(p)
    for s0 in range(0, len(p), 4096):
        sub = p[s0:s0 + 4096]
        diff = sub[:, None, :] - anc[None, :, :]
        d2 = np.sum(diff * diff, axis=2)
        w = 1.0 / ((d2 + eps2) ** 2)
        min_d_moved = np.sqrt(np.min(d2[:, moved_m], axis=1))
        far_gate = 1.0 - body3d.smoothstep(min_d_moved, 0.55 * max_r, max_r)
        out[s0:s0 + 4096] = ((w @ dlt) / np.maximum(np.sum(w, axis=1, keepdims=True), 1e-18)) * far_gate[:, None]
    return out, moved, float(np.max(np.linalg.norm(dlt, axis=1))) * 1000.0


def apply_joint_overrides_to_bones(
    base_heads, base_tails, auto_joints, joint_overrides,
    *, symmetry_pairs=(), pivot_x=0.0, min_length=1e-3,
):
    """Apply smooth localized joint-nudge deltas to base + COR/helper bones with zero drift at unmoved joints."""
    bh = np.asarray(base_heads, dtype=np.float64).reshape(-1, 3)
    bt = np.asarray(base_tails, dtype=np.float64).reshape(-1, 3)
    nb = len(bh)
    if nb == 0 or not auto_joints or not joint_overrides:
        return bh.copy(), bt.copy(), {"moved_joints": 0, "max_delta_mm": 0.0, "moved_bones": 0}
    dh, moved, max_mm = eval_joint_override_field(bh, auto_joints, joint_overrides)
    if moved == 0:
        return bh.copy(), bt.copy(), {"moved_joints": 0, "max_delta_mm": 0.0, "moved_bones": 0}
    dt, _, _ = eval_joint_override_field(bt, auto_joints, joint_overrides)
    nh, nt = bh + dh, bt + dt

    px = float(pivot_x)
    for pair in (symmetry_pairs or ()):
        il, ir = int(pair[0]), int(pair[1])
        if not (0 <= il < nb and 0 <= ir < nb) or il == ir:
            continue
        if (float(np.linalg.norm(dh[il])) > 1e-6 or float(np.linalg.norm(dt[il])) > 1e-6) and (
                float(np.linalg.norm(dh[ir])) > 1e-6 or float(np.linalg.norm(dt[ir])) > 1e-6):
            for arr in (nh, nt):
                xl = px + 0.5 * ((arr[il, 0] - px) - (arr[ir, 0] - px))
                xr = 2.0 * px - xl
                ym, zm = 0.5 * (arr[il, 1] + arr[ir, 1]), 0.5 * (arr[il, 2] + arr[ir, 2])
                arr[il], arr[ir] = (xl, ym, zm), (xr, ym, zm)

    vec = nt - nh
    lens = np.linalg.norm(vec, axis=1)
    for bi in np.flatnonzero(lens < float(min_length)):
        od = bt[bi] - bh[bi]
        ol = float(np.linalg.norm(od))
        d = (vec[bi] / lens[bi]) if lens[bi] > 1e-9 else ((od / ol) if ol > 1e-9 else np.array([0.0, 0.0, 1.0]))
        nt[bi] = nh[bi] + d * float(min_length)
    moved_bones = int(np.count_nonzero((np.linalg.norm(nh - bh, axis=1) > 1e-5) | (np.linalg.norm(nt - bt, axis=1) > 1e-5)))
    return nh, nt, {"moved_joints": moved, "max_delta_mm": round(max_mm, 3), "moved_bones": moved_bones}
