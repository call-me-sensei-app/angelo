# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy FEFCO/ECMA crease-tree dieline definitions, staggered fold schedule, pouch inflate & bottle lathe (zero bpy)."""

from __future__ import annotations

import math
import numpy as np

TEMPLATE_CATALOG = {
    "FEFCO_0201_RSC": {
        "label": "FEFCO 0201 Regular Slotted Container (Shipping Box)",
        "kind": "RIGID_CREASE_RIG",
        "default_inner_mm": [220.0, 150.0, 120.0],
        "default_board_mm": 3.0,
    },
    "FEFCO_0427_MAILER": {
        "label": "FEFCO 0427 Roll-End Tuck-Front Mailer",
        "kind": "RIGID_CREASE_RIG",
        "default_inner_mm": [240.0, 170.0, 70.0],
        "default_board_mm": 2.0,
    },
    "TUCK_END_CARTON": {
        "label": "ECMA A20.20 Reverse Tuck-End Retail Carton",
        "kind": "RIGID_CREASE_RIG",
        "default_inner_mm": [90.0, 65.0, 150.0],
        "default_board_mm": 0.6,
    },
    "STANDUP_POUCH": {
        "label": "Doypack Stand-Up Flexible Pouch (Parametric Inflate)",
        "kind": "PARAMETRIC_INFLATE",
        "default_inner_mm": [140.0, 70.0, 210.0],
        "default_board_mm": 0.25,
    },
    "BOTTLE_LATHE": {
        "label": "Parametric Bottle Lathe + Cylindrical Label Wrap",
        "kind": "LATHE_LABEL",
        "default_inner_mm": [72.0, 72.0, 215.0],
        "default_board_mm": 2.0,
    },
}


def compute_crease_fold_angle(fold_u, t_start, t_end, target_deg):
    """Smoothly interpolate a crease bone's fold angle in radians inside its non-colliding time window ``[t_start, t_end]``."""
    u = max(0.0, min(1.0, float(fold_u)))
    if u <= t_start:
        s = 0.0
    elif u >= t_end:
        s = 1.0
    else:
        x = (u - t_start) / max(1e-6, t_end - t_start)
        s = x * x * (3.0 - 2.0 * x)
    return math.radians(float(target_deg)) * s


def build_box_dieline_panels(template, inner_mm, board_mm):
    """Define flat 2D dieline panels + parent crease hierarchy + non-colliding fold windows (in meters)."""
    L = max(0.01, float(inner_mm[0]) * 1e-3)
    W = max(0.01, float(inner_mm[1]) * 1e-3)
    H = max(0.01, float(inner_mm[2]) * 1e-3)
    t = max(0.0002, float(board_mm) * 1e-3)
    tpl = str(template or "FEFCO_0201_RSC").upper()

    if tpl == "FEFCO_0427_MAILER":
        # Flat base + front/back walls + ear dust tabs + roll-end double side walls + lid + tuck front
        ear_w = min(0.38 * W, 0.85 * H)
        return [
            {"id": "Base", "parent": None, "rect": (-0.5 * L, -0.5 * W, 0.5 * L, 0.5 * W),
             "hinge": (0.0, 0.0), "axis": "X", "t0": 0.0, "t1": 0.01, "deg": 0.0},
            {"id": "Wall_Front", "parent": "Base", "rect": (-0.5 * L + t, -0.5 * W - H, 0.5 * L - t, -0.5 * W),
             "hinge": (0.0, -0.5 * W), "axis": "X", "t0": 0.04, "t1": 0.25, "deg": -90.0},
            {"id": "Ear_Front_L", "parent": "Wall_Front", "rect": (-0.5 * L + t - ear_w, -0.5 * W - H + t, -0.5 * L + t, -0.5 * W - t),
             "hinge": (-0.5 * L + t, -0.5 * W - 0.5 * H), "axis": "Y", "t0": 0.20, "t1": 0.36, "deg": 90.0},
            {"id": "Ear_Front_R", "parent": "Wall_Front", "rect": (0.5 * L - t, -0.5 * W - H + t, 0.5 * L - t + ear_w, -0.5 * W - t),
             "hinge": (0.5 * L - t, -0.5 * W - 0.5 * H), "axis": "Y", "t0": 0.20, "t1": 0.36, "deg": -90.0},
            {"id": "Wall_Back", "parent": "Base", "rect": (-0.5 * L + t, 0.5 * W, 0.5 * L - t, 0.5 * W + H),
             "hinge": (0.0, 0.5 * W), "axis": "X", "t0": 0.04, "t1": 0.25, "deg": 90.0},
            {"id": "Ear_Back_L", "parent": "Wall_Back", "rect": (-0.5 * L + t - ear_w, 0.5 * W + t, -0.5 * L + t, 0.5 * W + H - t),
             "hinge": (-0.5 * L + t, 0.5 * W + 0.5 * H), "axis": "Y", "t0": 0.20, "t1": 0.36, "deg": 90.0},
            {"id": "Ear_Back_R", "parent": "Wall_Back", "rect": (0.5 * L - t, 0.5 * W + t, 0.5 * L - t + ear_w, 0.5 * W + H - t),
             "hinge": (0.5 * L - t, 0.5 * W + 0.5 * H), "axis": "Y", "t0": 0.20, "t1": 0.36, "deg": -90.0},
            {"id": "Wall_Left", "parent": "Base", "rect": (-0.5 * L - H, -0.5 * W, -0.5 * L, 0.5 * W),
             "hinge": (-0.5 * L, 0.0), "axis": "Y", "t0": 0.34, "t1": 0.54, "deg": 90.0},
            {"id": "Roll_Left_Lock", "parent": "Wall_Left", "rect": (-0.5 * L - 2.0 * H + t, -0.5 * W + t, -0.5 * L - H - t, 0.5 * W - t),
             "hinge": (-0.5 * L - H - t, 0.0), "axis": "Y", "t0": 0.50, "t1": 0.66, "deg": 180.0},
            {"id": "Wall_Right", "parent": "Base", "rect": (0.5 * L, -0.5 * W, 0.5 * L + H, 0.5 * W),
             "hinge": (0.5 * L, 0.0), "axis": "Y", "t0": 0.34, "t1": 0.54, "deg": -90.0},
            {"id": "Roll_Right_Lock", "parent": "Wall_Right", "rect": (0.5 * L + H + t, -0.5 * W + t, 0.5 * L + 2.0 * H - t, 0.5 * W - t),
             "hinge": (0.5 * L + H + t, 0.0), "axis": "Y", "t0": 0.50, "t1": 0.66, "deg": -180.0},
            {"id": "Lid_Top", "parent": "Wall_Back", "rect": (-0.5 * L + t, 0.5 * W + H, 0.5 * L - t, 0.5 * W + H + W + t),
             "hinge": (0.0, 0.5 * W + H), "axis": "X", "t0": 0.66, "t1": 0.86, "deg": 90.0},
            {"id": "Tuck_Front", "parent": "Lid_Top", "rect": (-0.5 * L + 2 * t, 0.5 * W + H + W + t, 0.5 * L - 2 * t, 0.5 * W + H + W + t + 0.85 * H),
             "hinge": (0.0, 0.5 * W + H + W + t), "axis": "X", "t0": 0.86, "t1": 1.0, "deg": 90.0},
        ]

    glue_w = min(0.025, 0.25 * W)
    x0 = 0.0
    x1 = L
    x2 = L + W
    x3 = 2.0 * L + W
    x4 = 2.0 * L + 2.0 * W

    wrap_panels = [
        {"id": "Panel_Front", "parent": None, "rect": (x0, 0.0, x1, H),
         "hinge": (0.0, 0.0), "axis": "Y", "t0": 0.0, "t1": 0.01, "deg": 0.0},
        {"id": "Glue_Tab", "parent": "Panel_Front", "rect": (-glue_w, 0.002, 0.0, H - 0.002),
         "hinge": (0.0, 0.5 * H), "axis": "Y", "t0": 0.30, "t1": 0.45, "deg": 90.0},
        {"id": "Panel_Right", "parent": "Panel_Front", "rect": (x1, 0.0, x2, H),
         "hinge": (x1, 0.5 * H), "axis": "Y", "t0": 0.0, "t1": 0.35, "deg": -90.0},
        {"id": "Panel_Back", "parent": "Panel_Right", "rect": (x2, 0.0, x3, H),
         "hinge": (x2, 0.5 * H), "axis": "Y", "t0": 0.05, "t1": 0.38, "deg": -90.0},
        {"id": "Panel_Left", "parent": "Panel_Back", "rect": (x3, 0.0, x4, H),
         "hinge": (x3, 0.5 * H), "axis": "Y", "t0": 0.10, "t1": 0.40, "deg": -90.0},
    ]

    if tpl == "TUCK_END_CARTON":
        # ECMA A20.20 Reverse Tuck-End Retail Carton:
        # Dust flaps (0.45*W) fold first, single full-depth top lid on Panel_Back + Tuck_Tongue folds over,
        # single reverse bottom lid on Panel_Front + Bot_Tuck_Tongue closes bottom cleanly with zero overlap!
        dust_w = 0.45 * W
        tuck_d = min(0.018, 0.35 * H)
        return wrap_panels + [
            {"id": "Bot_Dust_R", "parent": "Panel_Right", "rect": (x1 + t, -dust_w, x2 - t, 0.0),
             "hinge": (0.5 * (x1 + x2), 0.0), "axis": "X", "t0": 0.45, "t1": 0.65, "deg": -90.0},
            {"id": "Bot_Dust_L", "parent": "Panel_Left", "rect": (x3 + t, -dust_w, x4 - t, 0.0),
             "hinge": (0.5 * (x3 + x4), 0.0), "axis": "X", "t0": 0.45, "t1": 0.65, "deg": -90.0},
            {"id": "Bot_Lid", "parent": "Panel_Front", "rect": (x0 + t, -t - W, x1 - t, -t),
             "hinge": (0.5 * (x0 + x1), -t), "axis": "X", "t0": 0.66, "t1": 0.84, "deg": -90.0},
            {"id": "Bot_Tuck_Tongue", "parent": "Bot_Lid", "rect": (x0 + 2 * t, -t - W - tuck_d, x1 - 2 * t, -t - W),
             "hinge": (0.5 * (x0 + x1), -t - W), "axis": "X", "t0": 0.84, "t1": 0.96, "deg": -90.0},
            {"id": "Top_Dust_R", "parent": "Panel_Right", "rect": (x1 + t, H, x2 - t, H + dust_w),
             "hinge": (0.5 * (x1 + x2), H), "axis": "X", "t0": 0.50, "t1": 0.70, "deg": 90.0},
            {"id": "Top_Dust_L", "parent": "Panel_Left", "rect": (x3 + t, H, x4 - t, H + dust_w),
             "hinge": (0.5 * (x3 + x4), H), "axis": "X", "t0": 0.50, "t1": 0.70, "deg": 90.0},
            {"id": "Top_Lid", "parent": "Panel_Back", "rect": (x2 + t, H + t, x3 - t, H + t + W),
             "hinge": (0.5 * (x2 + x3), H + t), "axis": "X", "t0": 0.72, "t1": 0.88, "deg": 90.0},
            {"id": "Top_Tuck_Tongue", "parent": "Top_Lid", "rect": (x2 + 2 * t, H + t + W, x3 - 2 * t, H + t + W + tuck_d),
             "hinge": (0.5 * (x2 + x3), H + t + W), "axis": "X", "t0": 0.88, "t1": 1.00, "deg": 90.0},
        ]

    # FEFCO 0201 RSC: major flaps start cleanly at their hinge line (-t / H + t) so no strip detaches on fold!
    flap_w = 0.5 * W
    flap_minor = 0.48 * W
    return wrap_panels + [
        {"id": "Bot_Minor_R", "parent": "Panel_Right", "rect": (x1 + t, -flap_minor, x2 - t, 0.0),
         "hinge": (0.5 * (x1 + x2), 0.0), "axis": "X", "t0": 0.46, "t1": 0.64, "deg": -90.0},
        {"id": "Bot_Minor_L", "parent": "Panel_Left", "rect": (x3 + t, -flap_minor, x4 - t, 0.0),
         "hinge": (0.5 * (x3 + x4), 0.0), "axis": "X", "t0": 0.46, "t1": 0.64, "deg": -90.0},
        {"id": "Bot_Major_F", "parent": "Panel_Front", "rect": (x0 + t, -flap_w - t, x1 - t, -t),
         "hinge": (0.5 * (x0 + x1), -t), "axis": "X", "t0": 0.64, "t1": 0.80, "deg": -90.0},
        {"id": "Bot_Major_B", "parent": "Panel_Back", "rect": (x2 + t, -flap_w - t, x3 - t, -t),
         "hinge": (0.5 * (x2 + x3), -t), "axis": "X", "t0": 0.64, "t1": 0.80, "deg": -90.0},
        {"id": "Top_Minor_R", "parent": "Panel_Right", "rect": (x1 + t, H, x2 - t, H + flap_minor),
         "hinge": (0.5 * (x1 + x2), H), "axis": "X", "t0": 0.76, "t1": 0.90, "deg": 90.0},
        {"id": "Top_Minor_L", "parent": "Panel_Left", "rect": (x3 + t, H, x4 - t, H + flap_minor),
         "hinge": (0.5 * (x3 + x4), H), "axis": "X", "t0": 0.76, "t1": 0.90, "deg": 90.0},
        {"id": "Top_Major_F", "parent": "Panel_Front", "rect": (x0 + t, H + t, x1 - t, H + flap_w + t),
         "hinge": (0.5 * (x0 + x1), H + t), "axis": "X", "t0": 0.88, "t1": 1.00, "deg": 90.0},
        {"id": "Top_Major_B", "parent": "Panel_Back", "rect": (x2 + t, H + t, x3 - t, H + flap_w + t),
         "hinge": (0.5 * (x2 + x3), H + t), "axis": "X", "t0": 0.88, "t1": 1.00, "deg": 90.0},
    ]


def build_pouch_mesh_data(inner_mm, fold_inflate=1.0, nx=16, nz=20):
    """Parametric stand-up Doypack pouch with bottom gusset fullness, outward normals & unmirrored front/back UVs."""
    W = max(0.03, float(inner_mm[0]) * 1e-3)
    D = max(0.015, float(inner_mm[1]) * 1e-3)
    H = max(0.05, float(inner_mm[2]) * 1e-3)
    inf = max(0.0, min(1.0, float(fold_inflate)))

    us = np.linspace(-1.0, 1.0, nx + 1)
    vs = np.linspace(0.0, 1.0, nz + 1)
    verts = []
    uvs = []
    # Front sheet (+Y) and Back sheet (-Y) with stand-up bottom gusset width at v=0 tapering to heat seal at v=1
    for side in (1.0, -1.0):
        for v in vs:
            # Stand-up bottom gusset remains open at v=0 (0.85*D), swells softly at v~0.2, seals flat at v=1
            gusset = 0.85 * ((1.0 - v) ** 1.45) + 0.35 * math.sin(math.pi * v) * (1.0 - v)
            z_bulge = max(0.0, min(1.0, gusset)) * (1.0 - v ** 6)
            for u in us:
                x_bulge = math.cos(0.5 * math.pi * u) ** 0.75
                y = side * (0.5 * D * inf * z_bulge * x_bulge + 0.0005)
                x = 0.5 * W * u * (1.0 - 0.05 * inf * z_bulge)
                z = H * v
                verts.append([float(x), float(y), float(z)])
                u01 = 0.5 * (u + 1.0)
                # Front (+Y) viewed from +Y has +X on viewer's left -> flip U so artwork text is unmirrored!
                if side > 0:
                    uvs.append((0.5 * (1.0 - u01), float(v)))
                else:
                    uvs.append((0.5 + 0.5 * u01, float(v)))

    faces = []
    stride = nx + 1
    off_b = (nx + 1) * (nz + 1)
    for j in range(nz):
        for i in range(nx):
            # Front (+Y): outward normal +Y
            a = j * stride + i
            faces.append((a, a + stride, a + stride + 1, a + 1))
            # Back (-Y): outward normal -Y
            b = off_b + j * stride + i
            faces.append((b, b + 1, b + stride + 1, b + stride))
    # Stitch perimeter edges with outward normals (-X left, +X right, +Z top, -Z bottom)
    for j in range(nz):
        al, ar = j * stride, j * stride + nx
        bl, br = off_b + j * stride, off_b + j * stride + nx
        faces.append((al, bl, bl + stride, al + stride))
        faces.append((ar, ar + stride, br + stride, br))
    for i in range(nx):
        at, ab = nz * stride + i, i
        bt, bb = off_b + nz * stride + i, off_b + i
        faces.append((at, bt, bt + 1, at + 1))
        faces.append((ab, ab + 1, bb + 1, bb))
    return verts, faces, uvs


def build_bottle_lathe_mesh_data(inner_mm, radial_segs=36):
    """Build watertight cosmetic/beverage bottle lathe + dedicated seam-free cylindrical label UV band."""
    diam = max(0.025, float(inner_mm[0]) * 1e-3)
    H = max(0.06, float(inner_mm[2]) * 1e-3)
    R = 0.5 * diam
    neck_r = R * 0.34
    profile = [
        (R * 0.86, 0.00), (R * 0.98, 0.04), (R, 0.12),
        (R, 0.64),        # cylindrical label zone [0.12 .. 0.64] (ring 2 -> ring 3)
        (R * 0.92, 0.72), (R * 0.62, 0.80), (neck_r, 0.86),
        (neck_r, 0.95), (neck_r * 1.12, 0.96), (neck_r * 1.12, 1.00),
    ]
    n_th = max(18, int(radial_segs))
    thetas = np.linspace(0.0, 2.0 * math.pi, n_th, endpoint=False)
    verts = [[0.0, 0.0, 0.0]]
    for rad, zf in profile:
        z = zf * H
        for th in thetas:
            verts.append([float(rad * math.cos(th)), float(rad * math.sin(th)), float(z)])
    top_idx = len(verts)
    verts.append([0.0, 0.0, float(H)])

    faces = []
    face_uvs = []
    label_face_indices = []
    z_lo, z_hi = 0.12 * H, 0.64 * H
    z_span = max(1e-5, z_hi - z_lo)

    for ti in range(n_th):
        tn = (ti + 1) % n_th
        faces.append((0, 1 + tn, 1 + ti))
        face_uvs.append([(0.5, 0.0), ((ti + 1) / n_th, 0.0), (ti / n_th, 0.0)])

    for ri in range(len(profile) - 1):
        b0 = 1 + ri * n_th
        b1 = 1 + (ri + 1) * n_th
        v0 = max(0.0, min(1.0, (profile[ri][1] * H - z_lo) / z_span))
        v1 = max(0.0, min(1.0, (profile[ri + 1][1] * H - z_lo) / z_span))
        is_label_band = (ri == 2)
        for ti in range(n_th):
            tn = (ti + 1) % n_th
            u0 = float(ti) / float(n_th)
            u1 = float(ti + 1) / float(n_th)  # Closing seam reaches exact 1.0 (zero backward wrap!)
            if is_label_band:
                label_face_indices.append(len(faces))
            faces.append((b0 + ti, b0 + tn, b1 + tn, b1 + ti))
            face_uvs.append([(u0, v0), (u1, v0), (u1, v1), (u0, v1)])

    last_b = 1 + (len(profile) - 1) * n_th
    for ti in range(n_th):
        tn = (ti + 1) % n_th
        faces.append((top_idx, last_b + ti, last_b + tn))
        face_uvs.append([(0.5, 1.0), (ti / n_th, 1.0), ((ti + 1) / n_th, 1.0)])

    return verts, faces, {
        "label_z_range_m": [round(z_lo, 4), round(z_hi, 4)],
        "radius_m": round(R, 4),
        "height_m": round(H, 4),
        "radial_segs": n_th,
        "face_uvs": face_uvs,
        "label_face_indices": label_face_indices,
    }


def compute_exploded_offsets(centers_n3, *, mode="RADIAL", distance_m=0.35, factor=1.0, depths=None):
    """Pure-NumPy exploded assembly offsets supporting RADIAL, AXIS_X/Y/Z, and true tree-depth HIERARCHICAL mode."""
    C = np.asarray(centers_n3, dtype=np.float64)
    n = len(C)
    if n == 0:
        return np.zeros((0, 3), dtype=np.float64)
    centroid = np.mean(C, axis=0)
    dist = float(distance_m) * float(factor)
    m = str(mode or "RADIAL").upper()
    out = np.zeros((n, 3), dtype=np.float64)
    axis_map = {"AXIS_X": np.array([1.0, 0.0, 0.0]), "AXIS_Y": np.array([0.0, 1.0, 0.0]), "AXIS_Z": np.array([0.0, 0.0, 1.0])}
    if m in axis_map:
        ax = axis_map[m]
        order = np.argsort(C @ ax)
        for rank, idx in enumerate(order):
            shift = (float(rank) - 0.5 * float(n - 1)) * dist
            out[idx] = ax * shift
        return out

    depth_arr = np.asarray(depths, dtype=np.float64) if depths is not None and len(depths) == n else np.zeros(n, dtype=np.float64)
    concentric_rank = 0
    for i in range(n):
        vec = C[i] - centroid
        norm = float(np.linalg.norm(vec))
        depth_mult = (1.0 + float(depth_arr[i])) if m == "HIERARCHICAL" else 1.0
        if norm < 1e-3:
            concentric_rank += 1
            out[i] = np.array([0.0, 0.0, float(concentric_rank) * dist * depth_mult])
        else:
            out[i] = (vec / norm) * (dist * depth_mult)
    return out
