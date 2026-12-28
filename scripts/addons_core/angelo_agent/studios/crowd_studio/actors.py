# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy built-in articulated human actors, 2-bone IK foot-locked clips & 3-tier LODs.

Zero external asset files, zero Armature evaluation overhead, commercial-safe clean-room geometry.
"""

from __future__ import annotations

import math
import numpy as np

from .spec import CLIP_POSE_COUNTS

# 6 distinct stylized human builds + headwear variants (material slots: 0=Skin, 1=Top, 2=Bottom, 3=Shoes, 4=HairHat).
BUILTIN_VARIANTS = (
    {"name": "Casual_A", "height": 1.75, "shoulder": 1.00, "hip": 0.96, "torso_d": 1.00, "headwear": "HAIR_SHORT"},
    {"name": "Casual_B", "height": 1.66, "shoulder": 0.88, "hip": 1.04, "torso_d": 0.94, "headwear": "HAIR_BOB"},
    {"name": "Cap_C", "height": 1.80, "shoulder": 1.08, "hip": 0.98, "torso_d": 1.04, "headwear": "CAP"},
    {"name": "Beanie_D", "height": 1.71, "shoulder": 0.94, "hip": 1.00, "torso_d": 0.98, "headwear": "BEANIE"},
    {"name": "SunHat_E", "height": 1.63, "shoulder": 0.86, "hip": 1.02, "torso_d": 0.92, "headwear": "SUN_HAT"},
    {"name": "Jacket_F", "height": 1.84, "shoulder": 1.14, "hip": 1.02, "torso_d": 1.10, "headwear": "HOOD"},
)

# Joint indices (15-joint articulated skeleton).
J_PELVIS = 0
J_SPINE = 1
J_CHEST = 2
J_HEAD = 3
J_L_HIP = 4
J_L_KNEE = 5
J_L_ANKLE = 6
J_R_HIP = 7
J_R_KNEE = 8
J_R_ANKLE = 9
J_L_SHOULDER = 10
J_L_ELBOW = 11
J_L_WRIST = 12
J_R_SHOULDER = 13
J_R_ELBOW = 14
J_R_WRIST = 15
NUM_JOINTS = 16

# Cycle specs: (duration_s, stride_m). stride_m > 0 locks gait to world travel distance!
CLIP_SPECS = {
    "WALK": (1.05, 1.42),
    "RUN": (0.68, 2.40),
    "CHEER": (1.20, 0.0),
    "IDLE": (2.40, 0.0),
    "SEATED": (2.40, 0.0),
}


def _rot_x(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]], dtype=np.float32)


def _rot_y(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=np.float32)


def _rot_z(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)


def _frame_from_bone(p0, p1, ref_forward=(0.0, 1.0, 0.0)):
    """Build right-handed orthonormal frame whose -Z axis points along p0 -> p1 (down-limb)."""
    d = np.asarray(p1, dtype=np.float64) - np.asarray(p0, dtype=np.float64)
    ln = float(np.linalg.norm(d))
    if ln < 1e-6:
        return np.eye(3, dtype=np.float32)
    z_neg = d / ln  # bone direction = -Z
    z_axis = -z_neg
    fwd = np.asarray(ref_forward, dtype=np.float64)
    x_axis = np.cross(fwd, z_axis)
    xn = float(np.linalg.norm(x_axis))
    if xn < 1e-5:
        x_axis = np.cross(np.array([1.0, 0.0, 0.0]), z_axis)
        xn = float(np.linalg.norm(x_axis)) or 1.0
    x_axis /= xn
    y_axis = np.cross(z_axis, x_axis)
    return np.column_stack((x_axis, y_axis, z_axis)).astype(np.float32)


def solve_two_bone_ik(hip, target, l1, l2, pole_dir=(0.0, 1.0, 0.0)):
    """Analytic 2-bone IK returning exact ``(knee_pos, ankle_pos)`` in +Y forward / +Z up coordinates."""
    h = np.asarray(hip, dtype=np.float64)
    t = np.asarray(target, dtype=np.float64)
    diff = t - h
    dist = float(np.linalg.norm(diff))
    max_d = max(1e-4, (l1 + l2) * 0.999)
    min_d = abs(l1 - l2) + 1e-3
    d_clamped = max(min_d, min(max_d, dist))
    if dist < 1e-6:
        dir_v = np.array([0.0, 0.0, -1.0], dtype=np.float64)
    else:
        dir_v = diff / dist
    eff_target = h + dir_v * d_clamped

    cos_a = max(-1.0, min(1.0, (l1 * l1 + d_clamped * d_clamped - l2 * l2) / (2.0 * l1 * d_clamped)))
    sin_a = math.sqrt(max(0.0, 1.0 - cos_a * cos_a))

    pole = np.asarray(pole_dir, dtype=np.float64)
    perp = pole - dir_v * float(np.dot(pole, dir_v))
    pn = float(np.linalg.norm(perp))
    if pn < 1e-6:
        perp = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    else:
        perp /= pn

    knee = h + dir_v * (l1 * cos_a) + perp * (l1 * sin_a)
    return knee.astype(np.float32), eff_target.astype(np.float32)


def _rest_joints(variant):
    """Return rest joint positions (16, 3) for a human of height ``variant['height']`` facing +Y."""
    s = float(variant["height"]) / 1.75
    sh = float(variant["shoulder"])
    hp = float(variant["hip"])
    j = np.zeros((NUM_JOINTS, 3), dtype=np.float32)
    j[J_PELVIS] = (0.0, 0.0, 0.93 * s)
    j[J_SPINE] = (0.0, 0.0, 1.15 * s)
    j[J_CHEST] = (0.0, 0.0, 1.41 * s)
    j[J_HEAD] = (0.0, 0.0, 1.56 * s)
    hx = 0.098 * hp * s
    j[J_L_HIP] = (-hx, 0.0, 0.90 * s)
    j[J_L_KNEE] = (-hx, 0.01 * s, 0.48 * s)
    j[J_L_ANKLE] = (-hx, 0.0, 0.06 * s)
    j[J_R_HIP] = (hx, 0.0, 0.90 * s)
    j[J_R_KNEE] = (hx, 0.01 * s, 0.48 * s)
    j[J_R_ANKLE] = (hx, 0.0, 0.06 * s)
    sx = 0.195 * sh * s
    j[J_L_SHOULDER] = (-sx, 0.0, 1.40 * s)
    j[J_L_ELBOW] = (-sx - 0.03 * s, -0.01 * s, 1.12 * s)
    j[J_L_WRIST] = (-sx - 0.04 * s, 0.01 * s, 0.86 * s)
    j[J_R_SHOULDER] = (sx, 0.0, 1.40 * s)
    j[J_R_ELBOW] = (sx + 0.03 * s, -0.01 * s, 1.12 * s)
    j[J_R_WRIST] = (sx + 0.04 * s, 0.01 * s, 0.86 * s)
    return j


def _add_loft(verts, faces, mats, uvs, weights, rings, segs, mat_idx, cap_bot=False, cap_top=False):
    """Append a lofted elliptical tube with per-ring joint weights (ring: (cx,cy,cz,rx,ry,j0,w0,j1,w1))."""
    base = len(verts)
    n_rings = len(rings)
    angles = np.linspace(0.0, 2.0 * math.pi, segs, endpoint=False)
    ca = np.cos(angles)
    sa = np.sin(angles)
    for ri, ring in enumerate(rings):
        cx, cy, cz, rx, ry, j0, w0, j1, w1 = ring
        v_coord = ri / max(1, n_rings - 1)
        for si in range(segs):
            verts.append((cx + rx * ca[si], cy + ry * sa[si], cz))
            uvs.append((si / float(segs), v_coord))
            weights.append((int(j0), float(w0), int(j1), float(w1)))
    for ri in range(n_rings - 1):
        r0 = base + ri * segs
        r1 = base + (ri + 1) * segs
        for si in range(segs):
            sn = (si + 1) % segs
            faces.append((r0 + si, r0 + sn, r1 + sn, r1 + si))
            mats.append(mat_idx)
    if cap_bot and segs >= 3:
        c_idx = len(verts)
        cx, cy, cz, _rx, _ry, j0, w0, j1, w1 = rings[0]
        verts.append((cx, cy, cz))
        uvs.append((0.5, 0.0))
        weights.append((int(j0), float(w0), int(j1), float(w1)))
        for si in range(segs):
            sn = (si + 1) % segs
            faces.append((c_idx, base + sn, base + si))
            mats.append(mat_idx)
    if cap_top and segs >= 3:
        c_idx = len(verts)
        cx, cy, cz, _rx, _ry, j0, w0, j1, w1 = rings[-1]
        verts.append((cx, cy, cz))
        uvs.append((0.5, 1.0))
        weights.append((int(j0), float(w0), int(j1), float(w1)))
        top_r = base + (n_rings - 1) * segs
        for si in range(segs):
            sn = (si + 1) % segs
            faces.append((c_idx, top_r + si, top_r + sn))
            mats.append(mat_idx)


def _add_box_shoe(verts, faces, mats, uvs, weights, cx, cy, z0, z1, hx, hy_back, hy_front, j_idx):
    base = len(verts)
    pts = (
        (cx - hx, cy - hy_back, z0), (cx + hx, cy - hy_back, z0),
        (cx + hx, cy + hy_front, z0), (cx - hx, cy + hy_front, z0),
        (cx - hx * 0.9, cy - hy_back * 0.9, z1), (cx + hx * 0.9, cy - hy_back * 0.9, z1),
        (cx + hx * 0.85, cy + hy_front * 0.92, z1 * 0.82), (cx - hx * 0.85, cy + hy_front * 0.92, z1 * 0.82),
    )
    for idx_p, pt in enumerate(pts):
        verts.append(pt)
        uvs.append(((idx_p & 1) * 0.5, (idx_p >> 2) * 0.5))
        weights.append((j_idx, 1.0, j_idx, 0.0))
    for q in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
        faces.append(tuple(base + k for k in q))
        mats.append(3)  # Shoes


def _build_rest_mesh(variant, lod=0):
    """Build rest mesh (verts, faces, mat_indices, uvs, skin_weights, rest_joints) for variant & LOD."""
    s = float(variant["height"]) / 1.75
    sh = float(variant["shoulder"])
    hp = float(variant["hip"])
    td = float(variant["torso_d"])
    hw = variant["headwear"]
    rj = _rest_joints(variant)

    segs_body = (12, 8, 6)[min(2, max(0, int(lod)))]
    segs_limb = (8, 6, 4)[min(2, max(0, int(lod)))]
    segs_head = (10, 6, 5)[min(2, max(0, int(lod)))]

    verts, faces, mats, uvs, weights = [], [], [], [], []

    # Pelvis / waist (Bottom material = 2)
    _add_loft(verts, faces, mats, uvs, weights, [
        (0.0, 0.0, 0.86 * s, 0.165 * hp * s, 0.115 * td * s, J_PELVIS, 1.0, J_SPINE, 0.0),
        (0.0, 0.0, 0.97 * s, 0.160 * hp * s, 0.112 * td * s, J_PELVIS, 0.75, J_SPINE, 0.25),
        (0.0, 0.0, 1.05 * s, 0.148 * hp * s, 0.104 * td * s, J_PELVIS, 0.35, J_SPINE, 0.65),
    ], segs_body, mat_idx=2, cap_bot=True)

    # Torso / shirt (Top material = 1)
    _add_loft(verts, faces, mats, uvs, weights, [
        (0.0, 0.0, 1.04 * s, 0.152 * hp * s, 0.108 * td * s, J_SPINE, 0.85, J_PELVIS, 0.15),
        (0.0, 0.0, 1.18 * s, 0.166 * sh * s, 0.114 * td * s, J_SPINE, 0.6, J_CHEST, 0.4),
        (0.0, 0.0, 1.33 * s, 0.190 * sh * s, 0.122 * td * s, J_CHEST, 0.9, J_SPINE, 0.1),
        (0.0, 0.0, 1.44 * s, 0.178 * sh * s, 0.104 * td * s, J_CHEST, 1.0, J_HEAD, 0.0),
        (0.0, 0.0, 1.47 * s, 0.072 * s, 0.068 * s, J_CHEST, 0.65, J_HEAD, 0.35),
    ], segs_body, mat_idx=1, cap_bot=True, cap_top=True)

    # Neck & Head (Skin material = 0)
    _add_loft(verts, faces, mats, uvs, weights, [
        (0.0, 0.0, 1.45 * s, 0.052 * s, 0.052 * s, J_CHEST, 0.45, J_HEAD, 0.55),
        (0.0, 0.0, 1.53 * s, 0.048 * s, 0.050 * s, J_HEAD, 0.9, J_CHEST, 0.1),
        (0.0, 0.008 * s, 1.59 * s, 0.078 * s, 0.088 * s, J_HEAD, 1.0, J_HEAD, 0.0),
        (0.0, 0.012 * s, 1.66 * s, 0.084 * s, 0.095 * s, J_HEAD, 1.0, J_HEAD, 0.0),
        (0.0, 0.004 * s, 1.72 * s, 0.074 * s, 0.082 * s, J_HEAD, 1.0, J_HEAD, 0.0),
        (0.0, 0.0, 1.75 * s, 0.032 * s, 0.036 * s, J_HEAD, 1.0, J_HEAD, 0.0),
    ], segs_head, mat_idx=0, cap_top=True)

    # Hair / Headwear variant (HairHat material = 4)
    if hw == "CAP":
        _add_loft(verts, faces, mats, uvs, weights, [
            (0.0, 0.004 * s, 1.67 * s, 0.088 * s, 0.099 * s, J_HEAD, 1.0, J_HEAD, 0.0),
            (0.0, 0.002 * s, 1.735 * s, 0.082 * s, 0.090 * s, J_HEAD, 1.0, J_HEAD, 0.0),
            (0.0, 0.0, 1.765 * s, 0.040 * s, 0.044 * s, J_HEAD, 1.0, J_HEAD, 0.0),
        ], segs_head, mat_idx=4, cap_top=True)
        # Front cap visor
        _add_loft(verts, faces, mats, uvs, weights, [
            (0.0, 0.065 * s, 1.675 * s, 0.075 * s, 0.052 * s, J_HEAD, 1.0, J_HEAD, 0.0),
            (0.0, 0.115 * s, 1.668 * s, 0.068 * s, 0.042 * s, J_HEAD, 1.0, J_HEAD, 0.0),
        ], max(5, segs_head - 2), mat_idx=4, cap_top=True)
    elif hw == "SUN_HAT":
        _add_loft(verts, faces, mats, uvs, weights, [
            (0.0, 0.0, 1.675 * s, 0.165 * s, 0.165 * s, J_HEAD, 1.0, J_HEAD, 0.0),
            (0.0, 0.0, 1.685 * s, 0.092 * s, 0.096 * s, J_HEAD, 1.0, J_HEAD, 0.0),
            (0.0, 0.0, 1.755 * s, 0.078 * s, 0.082 * s, J_HEAD, 1.0, J_HEAD, 0.0),
        ], segs_head, mat_idx=4, cap_bot=True, cap_top=True)
    elif hw == "BEANIE":
        _add_loft(verts, faces, mats, uvs, weights, [
            (0.0, -0.002 * s, 1.665 * s, 0.091 * s, 0.100 * s, J_HEAD, 1.0, J_HEAD, 0.0),
            (0.0, -0.008 * s, 1.735 * s, 0.086 * s, 0.095 * s, J_HEAD, 1.0, J_HEAD, 0.0),
            (0.0, -0.015 * s, 1.785 * s, 0.045 * s, 0.050 * s, J_HEAD, 1.0, J_HEAD, 0.0),
        ], segs_head, mat_idx=4, cap_top=True)
    elif hw == "HAIR_BOB":
        _add_loft(verts, faces, mats, uvs, weights, [
            (0.0, -0.020 * s, 1.57 * s, 0.096 * s, 0.094 * s, J_HEAD, 1.0, J_HEAD, 0.0),
            (0.0, -0.010 * s, 1.68 * s, 0.094 * s, 0.102 * s, J_HEAD, 1.0, J_HEAD, 0.0),
            (0.0, -0.004 * s, 1.76 * s, 0.058 * s, 0.064 * s, J_HEAD, 1.0, J_HEAD, 0.0),
        ], segs_head, mat_idx=4, cap_top=True)
    elif hw == "HOOD":
        _add_loft(verts, faces, mats, uvs, weights, [
            (0.0, -0.025 * s, 1.46 * s, 0.115 * s, 0.105 * s, J_CHEST, 0.7, J_HEAD, 0.3),
            (0.0, -0.028 * s, 1.54 * s, 0.105 * s, 0.095 * s, J_HEAD, 0.6, J_CHEST, 0.4),
        ], segs_head, mat_idx=1, cap_top=True)
        _add_loft(verts, faces, mats, uvs, weights, [
            (0.0, -0.005 * s, 1.675 * s, 0.087 * s, 0.096 * s, J_HEAD, 1.0, J_HEAD, 0.0),
            (0.0, -0.004 * s, 1.755 * s, 0.052 * s, 0.058 * s, J_HEAD, 1.0, J_HEAD, 0.0),
        ], segs_head, mat_idx=4, cap_top=True)
    else:  # HAIR_SHORT
        _add_loft(verts, faces, mats, uvs, weights, [
            (0.0, -0.006 * s, 1.668 * s, 0.087 * s, 0.097 * s, J_HEAD, 1.0, J_HEAD, 0.0),
            (0.0, -0.004 * s, 1.735 * s, 0.079 * s, 0.088 * s, J_HEAD, 1.0, J_HEAD, 0.0),
            (0.0, 0.0, 1.760 * s, 0.038 * s, 0.042 * s, J_HEAD, 1.0, J_HEAD, 0.0),
        ], segs_head, mat_idx=4, cap_top=True)

    # Legs (Bottom material = 2) + Shoes (material = 3)
    for j_hip, j_knee, j_ank in ((J_L_HIP, J_L_KNEE, J_L_ANKLE), (J_R_HIP, J_R_KNEE, J_R_ANKLE)):
        hx, _hy, hz = rj[j_hip]
        kx, ky, kz = rj[j_knee]
        ax, ay, az = rj[j_ank]
        _add_loft(verts, faces, mats, uvs, weights, [
            (ax, ay, az, 0.046 * s, 0.048 * s, j_knee, 0.92, j_ank, 0.08),
            (ax, ay, az + 0.21 * s, 0.056 * s, 0.058 * s, j_knee, 1.0, j_hip, 0.0),
            (kx, ky, kz, 0.064 * s, 0.066 * s, j_knee, 0.5, j_hip, 0.5),
            (hx, 0.0, 0.5 * (kz + hz), 0.078 * hp * s, 0.080 * s, j_hip, 1.0, j_knee, 0.0),
            (hx, 0.0, hz, 0.086 * hp * s, 0.088 * s, j_hip, 0.85, J_PELVIS, 0.15),
        ], segs_limb, mat_idx=2, cap_bot=True, cap_top=True)
        _add_box_shoe(verts, faces, mats, uvs, weights, ax, ay, 0.0, az + 0.02 * s, 0.048 * s, 0.055 * s, 0.155 * s, j_ank)

    # Arms (Upper sleeve = Top mat 1, Forearm & hand = Skin mat 0)
    for j_sh, j_el, j_wr in ((J_L_SHOULDER, J_L_ELBOW, J_L_WRIST), (J_R_SHOULDER, J_R_ELBOW, J_R_WRIST)):
        sx, sy, sz = rj[j_sh]
        ex, ey, ez = rj[j_el]
        wx, wy, wz = rj[j_wr]
        mid_x, mid_y, mid_z = 0.5 * (sx + ex), 0.5 * (sy + ey), 0.5 * (sz + ez)
        _add_loft(verts, faces, mats, uvs, weights, [
            (ex, ey, ez, 0.044 * s, 0.044 * s, j_sh, 0.55, j_el, 0.45),
            (mid_x, mid_y, mid_z, 0.052 * s, 0.052 * s, j_sh, 1.0, j_el, 0.0),
            (sx, sy, sz, 0.058 * sh * s, 0.058 * s, j_sh, 0.85, J_CHEST, 0.15),
        ], segs_limb, mat_idx=1, cap_top=True)
        _add_loft(verts, faces, mats, uvs, weights, [
            (wx, wy, wz - 0.07 * s, 0.032 * s, 0.040 * s, j_el, 1.0, j_wr, 0.0),
            (wx, wy, wz, 0.036 * s, 0.036 * s, j_el, 1.0, j_sh, 0.0),
            (ex, ey, ez, 0.043 * s, 0.043 * s, j_el, 0.55, j_sh, 0.45),
        ], segs_limb, mat_idx=0, cap_bot=True)

    v_arr = np.asarray(verts, dtype=np.float32)
    w_arr = np.asarray(weights, dtype=np.float32)
    return v_arr, faces, mats, uvs, w_arr, rj


def _pose_skeleton(rj, variant, clip_name, phase01):
    """Compute posed joint positions (16, 3) and orientations (16, 3, 3) for ``clip_name`` at phase in [0, 1)."""
    s = float(variant["height"]) / 1.75
    clip = str(clip_name or "IDLE").upper()
    ang = 2.0 * math.pi * float(phase01 % 1.0)
    pj = rj.copy()
    rots = np.repeat(np.eye(3, dtype=np.float32)[None, :, :], NUM_JOINTS, axis=0)

    l_thigh = float(np.linalg.norm(rj[J_L_KNEE] - rj[J_L_HIP]))
    l_shin = float(np.linalg.norm(rj[J_L_ANKLE] - rj[J_L_KNEE]))
    l_uarm = float(np.linalg.norm(rj[J_L_ELBOW] - rj[J_L_SHOULDER]))
    l_farm = float(np.linalg.norm(rj[J_L_WRIST] - rj[J_L_ELBOW]))
    ank_z0 = float(rj[J_L_ANKLE, 2])
    hip_x = float(abs(rj[J_L_HIP, 0]))

    if clip in ("WALK", "RUN"):
        is_run = (clip == "RUN")
        stride = CLIP_SPECS[clip][1] * s
        stance_frac = 0.34 if is_run else 0.56
        half_stance = 0.5 * stride * stance_frac
        lift_h = (0.19 if is_run else 0.085) * s
        # Compute exact reachable pelvis height at full stance extension so 2-bone IK NEVER clamps during stance!
        l_leg = (l_thigh + l_shin) * 0.988
        max_hip_dz = math.sqrt(max(0.04, l_leg * l_leg - half_stance * half_stance))
        rest_hip_dz = float(rj[J_L_HIP, 2] - ank_z0)
        base_drop = max(0.015 * s, rest_hip_dz - max_hip_dz + 0.012 * s)
        # Double-support dips lowest at heel-strike/toe-off and rises smoothly over mid-stance (exact human gait!)
        bob_amp = min((0.032 if is_run else 0.022) * s, max(0.005 * s, 0.5 * (rest_hip_dz - max_hip_dz)))
        # At u=0 and u=0.5 (extreme foot extension), -cos(2*ang) = -1 (lowest); at mid-stance u=0.25/0.75, +1 (highest).
        bob = bob_amp * (0.5 * (-math.cos(2.0 * ang)) - 0.5)
        sway_x = -(0.016 if is_run else 0.020) * s * math.sin(ang)
        lean_x = -0.14 if is_run else -0.04
        twist_z = (0.14 if is_run else 0.10) * math.cos(ang)

        pelvis_shift = np.array([sway_x, 0.0, -base_drop + bob], dtype=np.float32)
        pj[J_PELVIS] = rj[J_PELVIS] + pelvis_shift
        r_pelv = _rot_z(-twist_z * 0.5) @ _rot_x(lean_x * 0.4)
        r_spine = _rot_z(twist_z * 0.4) @ _rot_x(lean_x * 0.7)
        r_chest = _rot_z(twist_z) @ _rot_x(lean_x)
        r_head = _rot_z(-twist_z * 0.3) @ _rot_x(-lean_x * 0.3)
        rots[J_PELVIS], rots[J_SPINE], rots[J_CHEST], rots[J_HEAD] = r_pelv, r_spine, r_chest, r_head

        pj[J_SPINE] = pj[J_PELVIS] + r_pelv @ (rj[J_SPINE] - rj[J_PELVIS])
        pj[J_CHEST] = pj[J_SPINE] + r_spine @ (rj[J_CHEST] - rj[J_SPINE])
        pj[J_HEAD] = pj[J_CHEST] + r_chest @ (rj[J_HEAD] - rj[J_CHEST])

        # Exact foot-locked stance path: during stance u in [0, stance_frac], foot moves backward at -stride * u
        # (matching root velocity +stride per cycle -> zero stance foot slide in world space!).
        for side_idx, (jh, jk, ja, sign_x, offset) in enumerate((
            (J_L_HIP, J_L_KNEE, J_L_ANKLE, -1.0, 0.0),
            (J_R_HIP, J_R_KNEE, J_R_ANKLE, 1.0, 0.5),
        )):
            pj[jh] = pj[J_PELVIS] + r_pelv @ (rj[jh] - rj[J_PELVIS])
            u = (phase01 + offset) % 1.0
            if u < stance_frac:
                # Stance: exact constant velocity -stride in local Y (0 slide when root moves +stride!)
                fy = half_stance - stride * u
                fz = ank_z0
                foot_pitch = 0.0
            else:
                # Swing: smooth cubic return from -half_stance to +half_stance with clearance arc
                v = (u - stance_frac) / max(1e-5, 1.0 - stance_frac)
                smooth = 3.0 * v * v - 2.0 * v * v * v
                fy = -half_stance + (2.0 * half_stance) * smooth
                fz = ank_z0 + lift_h * math.sin(math.pi * v)
                foot_pitch = 0.25 * math.sin(math.pi * v)
            target = np.array([sign_x * hip_x, fy, fz], dtype=np.float32)
            knee, ank = solve_two_bone_ik(pj[jh], target, l_thigh, l_shin, pole_dir=(0.0, 1.0, 0.0))
            pj[jk], pj[ja] = knee, ank
            rots[jh] = _frame_from_bone(pj[jh], pj[jk], (0.0, 1.0, 0.0))
            rots[jk] = _frame_from_bone(pj[jk], pj[ja], (0.0, 1.0, 0.0))
            rots[ja] = _rot_x(foot_pitch)

        # Counter-swinging arms
        arm_amp = 0.62 if is_run else 0.36
        elbow_base = 1.15 if is_run else 0.28
        for js, je, jw, sign_x, phase_sign in (
            (J_L_SHOULDER, J_L_ELBOW, J_L_WRIST, -1.0, -1.0),
            (J_R_SHOULDER, J_R_ELBOW, J_R_WRIST, 1.0, 1.0),
        ):
            pj[js] = pj[J_CHEST] + r_chest @ (rj[js] - rj[J_CHEST])
            sw = phase_sign * arm_amp * math.cos(ang)
            r_sh = r_chest @ _rot_x(sw) @ _rot_y(sign_x * 0.08)
            r_el = r_sh @ _rot_x(elbow_base + max(0.0, sw) * 0.45)
            pj[je] = pj[js] + r_sh @ np.array([0.0, 0.0, -l_uarm], dtype=np.float32)
            pj[jw] = pj[je] + r_el @ np.array([0.0, 0.0, -l_farm], dtype=np.float32)
            rots[js], rots[je], rots[jw] = r_sh, r_el, r_el

    elif clip == "CHEER":
        bounce = 0.045 * s * abs(math.sin(ang))
        pj[J_PELVIS] = rj[J_PELVIS] + np.array([0.02 * s * math.sin(ang), 0.0, bounce - 0.02 * s], dtype=np.float32)
        r_chest = _rot_x(0.08 + 0.06 * math.sin(2.0 * ang)) @ _rot_z(0.10 * math.sin(ang))
        rots[J_CHEST] = r_chest
        rots[J_HEAD] = _rot_x(0.12) @ _rot_z(0.12 * math.sin(ang))
        pj[J_SPINE] = pj[J_PELVIS] + (rj[J_SPINE] - rj[J_PELVIS])
        pj[J_CHEST] = pj[J_SPINE] + r_chest @ (rj[J_CHEST] - rj[J_SPINE])
        pj[J_HEAD] = pj[J_CHEST] + r_chest @ (rj[J_HEAD] - rj[J_CHEST])
        for jh, jk, ja, sign_x in ((J_L_HIP, J_L_KNEE, J_L_ANKLE, -1.0), (J_R_HIP, J_R_KNEE, J_R_ANKLE, 1.0)):
            pj[jh] = pj[J_PELVIS] + (rj[jh] - rj[J_PELVIS])
            target = np.array([sign_x * hip_x * 1.15, 0.0, ank_z0], dtype=np.float32)
            pj[jk], pj[ja] = solve_two_bone_ik(pj[jh], target, l_thigh, l_shin)
            rots[jh] = _frame_from_bone(pj[jh], pj[jk])
            rots[jk] = _frame_from_bone(pj[jk], pj[ja])
        for js, je, jw, sign_x, off in (
            (J_L_SHOULDER, J_L_ELBOW, J_L_WRIST, -1.0, 0.0),
            (J_R_SHOULDER, J_R_ELBOW, J_R_WRIST, 1.0, 0.35),
        ):
            pj[js] = pj[J_CHEST] + r_chest @ (rj[js] - rj[J_CHEST])
            pump = 0.35 * math.sin(2.0 * ang + off)
            r_sh = r_chest @ _rot_x(2.45 + pump) @ _rot_y(-sign_x * 0.25)
            r_el = r_sh @ _rot_x(0.35 - pump * 0.4)
            pj[je] = pj[js] + r_sh @ np.array([0.0, 0.0, -l_uarm], dtype=np.float32)
            pj[jw] = pj[je] + r_el @ np.array([0.0, 0.0, -l_farm], dtype=np.float32)
            rots[js], rots[je], rots[jw] = r_sh, r_el, r_el

    elif clip == "SEATED":
        # Seated posture: pelvis lowered to chair height (~0.48m), thighs forward, shins down, gentle clap/sway
        sway = 0.02 * s * math.sin(ang)
        pj[J_PELVIS] = np.array([sway, -0.05 * s, 0.48 * s], dtype=np.float32)
        r_chest = _rot_x(-0.06 + 0.04 * math.sin(ang)) @ _rot_z(0.06 * math.sin(ang))
        rots[J_CHEST] = r_chest
        rots[J_HEAD] = _rot_z(0.14 * math.sin(ang))
        pj[J_SPINE] = pj[J_PELVIS] + (rj[J_SPINE] - rj[J_PELVIS])
        pj[J_CHEST] = pj[J_SPINE] + r_chest @ (rj[J_CHEST] - rj[J_SPINE])
        pj[J_HEAD] = pj[J_CHEST] + r_chest @ (rj[J_HEAD] - rj[J_CHEST])
        for jh, jk, ja, sign_x in ((J_L_HIP, J_L_KNEE, J_L_ANKLE, -1.0), (J_R_HIP, J_R_KNEE, J_R_ANKLE, 1.0)):
            pj[jh] = pj[J_PELVIS] + (rj[jh] - rj[J_PELVIS])
            target = np.array([sign_x * hip_x * 1.1, 0.38 * s, ank_z0], dtype=np.float32)
            pj[jk], pj[ja] = solve_two_bone_ik(pj[jh], target, l_thigh, l_shin)
            rots[jh] = _frame_from_bone(pj[jh], pj[jk])
            rots[jk] = _frame_from_bone(pj[jk], pj[ja])
        for js, je, jw, sign_x in ((J_L_SHOULDER, J_L_ELBOW, J_L_WRIST, -1.0), (J_R_SHOULDER, J_R_ELBOW, J_R_WRIST, 1.0)):
            pj[js] = pj[J_CHEST] + r_chest @ (rj[js] - rj[J_CHEST])
            clap = 0.18 * math.sin(2.0 * ang)
            r_sh = r_chest @ _rot_x(0.45) @ _rot_y(sign_x * (-0.25 + clap * 0.35))
            r_el = r_sh @ _rot_x(1.05 + clap * 0.25)
            pj[je] = pj[js] + r_sh @ np.array([0.0, 0.0, -l_uarm], dtype=np.float32)
            pj[jw] = pj[je] + r_el @ np.array([0.0, 0.0, -l_farm], dtype=np.float32)
            rots[js], rots[je], rots[jw] = r_sh, r_el, r_el

    else:  # IDLE
        sway_x = 0.022 * s * math.sin(ang)
        breath = 0.008 * s * math.sin(2.0 * ang)
        pj[J_PELVIS] = rj[J_PELVIS] + np.array([sway_x, 0.0, breath - 0.005 * s], dtype=np.float32)
        r_chest = _rot_x(0.025 * math.sin(2.0 * ang)) @ _rot_z(0.04 * math.sin(ang))
        rots[J_CHEST] = r_chest
        rots[J_HEAD] = _rot_z(0.18 * math.sin(ang)) @ _rot_x(0.04 * math.cos(ang))
        pj[J_SPINE] = pj[J_PELVIS] + (rj[J_SPINE] - rj[J_PELVIS])
        pj[J_CHEST] = pj[J_SPINE] + r_chest @ (rj[J_CHEST] - rj[J_SPINE])
        pj[J_HEAD] = pj[J_CHEST] + r_chest @ (rj[J_HEAD] - rj[J_CHEST])
        for jh, jk, ja, sign_x in ((J_L_HIP, J_L_KNEE, J_L_ANKLE, -1.0), (J_R_HIP, J_R_KNEE, J_R_ANKLE, 1.0)):
            pj[jh] = pj[J_PELVIS] + (rj[jh] - rj[J_PELVIS])
            target = np.array([sign_x * hip_x * 1.05, 0.0, ank_z0], dtype=np.float32)
            pj[jk], pj[ja] = solve_two_bone_ik(pj[jh], target, l_thigh, l_shin)
            rots[jh] = _frame_from_bone(pj[jh], pj[jk])
            rots[jk] = _frame_from_bone(pj[jk], pj[ja])
        for js, je, jw, sign_x in ((J_L_SHOULDER, J_L_ELBOW, J_L_WRIST, -1.0), (J_R_SHOULDER, J_R_ELBOW, J_R_WRIST, 1.0)):
            pj[js] = pj[J_CHEST] + r_chest @ (rj[js] - rj[J_CHEST])
            r_sh = r_chest @ _rot_x(0.05 * math.sin(ang)) @ _rot_y(sign_x * 0.07)
            r_el = r_sh @ _rot_x(0.18 + 0.05 * math.sin(2.0 * ang))
            pj[je] = pj[js] + r_sh @ np.array([0.0, 0.0, -l_uarm], dtype=np.float32)
            pj[jw] = pj[je] + r_el @ np.array([0.0, 0.0, -l_farm], dtype=np.float32)
            rots[js], rots[je], rots[jw] = r_sh, r_el, r_el

    return pj, rots


def _rest_joint_frames(rj):
    """Rest orientation matrices for all 16 joints matching _pose_skeleton conventions."""
    rots = np.repeat(np.eye(3, dtype=np.float32)[None, :, :], NUM_JOINTS, axis=0)
    for jh, jk, ja in ((J_L_HIP, J_L_KNEE, J_L_ANKLE), (J_R_HIP, J_R_KNEE, J_R_ANKLE)):
        rots[jh] = _frame_from_bone(rj[jh], rj[jk])
        rots[jk] = _frame_from_bone(rj[jk], rj[ja])
    for js, je, jw in ((J_L_SHOULDER, J_L_ELBOW, J_L_WRIST), (J_R_SHOULDER, J_R_ELBOW, J_R_WRIST)):
        rots[js] = _frame_from_bone(rj[js], rj[je])
        rots[je] = _frame_from_bone(rj[je], rj[jw])
        rots[jw] = rots[je]
    return rots


def _skin_pose(rest_v, weights, rj, r_rest, pj, r_pose):
    """Linear-blend skinning (2 influences per vertex) purely in NumPy."""
    # Relative joint transform: p' = pj[j] + (r_pose[j] @ r_rest[j].T) @ (v - rj[j])
    rel_r = np.einsum("jik,jlk->jil", r_pose, r_rest)  # (16, 3, 3)
    j0 = weights[:, 0].astype(np.int32)
    w0 = weights[:, 1:2]
    j1 = weights[:, 2].astype(np.int32)
    w1 = weights[:, 3:4]

    d0 = rest_v - rj[j0]
    p0 = pj[j0] + np.einsum("vij,vj->vi", rel_r[j0], d0)
    d1 = rest_v - rj[j1]
    p1 = pj[j1] + np.einsum("vij,vj->vi", rel_r[j1], d1)
    out = w0 * p0 + w1 * p1
    # Keep soles cleanly above z=0 without distorting stance contact.
    min_z = float(out[:, 2].min())
    if min_z < 0.0:
        out[:, 2] -= min_z
    return out.astype(np.float32)


def generate_builtin_actor_poses(variant_idx, clip_name, lod=0, *, pose_count=None):
    """Generate ``(poses_K_V_3, faces, mat_indices, uvs, stride_m, rate_hz, reach_m)`` in pure NumPy."""
    v_spec = BUILTIN_VARIANTS[int(variant_idx) % len(BUILTIN_VARIANTS)]
    clip = str(clip_name or "IDLE").upper()
    if clip not in CLIP_SPECS:
        clip = "IDLE"
    dur_s, base_stride = CLIP_SPECS[clip]
    k_poses = int(pose_count or CLIP_POSE_COUNTS[clip])
    s = float(v_spec["height"]) / 1.75
    stride_m = float(base_stride * s)
    rate_hz = 1.0 / max(1e-4, float(dur_s))

    rest_v, faces, mats, uvs, weights, rj = _build_rest_mesh(v_spec, lod=lod)
    r_rest = _rest_joint_frames(rj)

    poses = np.empty((k_poses, len(rest_v), 3), dtype=np.float32)
    for k in range(k_poses):
        ph = float(k) / float(k_poses)  # j / K (omitting endpoint avoids loop hitch)
        pj, r_pose = _pose_skeleton(rj, v_spec, clip, ph)
        poses[k] = _skin_pose(rest_v, weights, rj, r_rest, pj, r_pose)

    reach_m = float(np.linalg.norm(poses, axis=2).max()) if poses.size else 1.8
    return {
        "name": v_spec["name"],
        "clip": clip,
        "lod": int(lod),
        "poses": poses,
        "faces": faces,
        "mat_indices": mats,
        "uvs": uvs,
        "stride_m": stride_m,
        "rate_hz": rate_hz,
        "reach_m": reach_m,
        "constant_topology": True,
    }


def measure_stance_foot_slide(variant_idx=0, clip_name="WALK"):
    """Diagnostic helper proving stance-foot world-space slide over stance phase (returns meters)."""
    v_spec = BUILTIN_VARIANTS[int(variant_idx) % len(BUILTIN_VARIANTS)]
    rj = _rest_joints(v_spec)
    s = float(v_spec["height"]) / 1.75
    stride_m = CLIP_SPECS[clip_name][1] * s
    stance_frac = 0.34 if clip_name == "RUN" else 0.56
    k_poses = CLIP_POSE_COUNTS[clip_name]
    world_y = []
    for k in range(k_poses):
        ph = float(k) / float(k_poses)
        if ph < stance_frac - 1e-4:
            pj, _ = _pose_skeleton(rj, v_spec, clip_name, ph)
            world_y.append(float(pj[J_L_ANKLE, 1]) + stride_m * ph)
    if len(world_y) < 2:
        return 0.0
    return float(max(world_y) - min(world_y))
