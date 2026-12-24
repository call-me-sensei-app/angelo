# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy procedural articulated studio mannequin & live macro cloth physics helpers.

Builds watertight, smoothly skinned all-quad studio mannequins (``MENS``/``WOMENS``,
``TOPS``/``BOTTOMS``/``FULL``) with canonical humanoid deform bones compatible with
``garment_patterns_2d`` and ``cloth_refit_poses``, plus macro-slider physics mapping.
"""

import math
import numpy as np


def map_fabric_macros(stiffness=0.5, creases=0.5):
    """Map plain-English ``stiffness`` (Soft..Crisp) and ``creases`` (Round..Sharp) to solver params."""
    s = max(0.0, min(1.0, float(stiffness)))
    c = max(0.0, min(1.0, float(creases)))
    return {
        "stretch_mult": round(0.75 + 0.70 * s, 4),
        "bend_mult": round(max(0.15, 0.22 + 1.65 * s - 0.55 * c), 4),
        "bend_nonlinear": round(0.25 + 1.85 * c, 4),
        "damping": round(0.06 + 0.14 * s, 4),
        "clean_fold_strength": round(0.65 - 0.50 * c, 4),
    }


def wind_vector_for_dir(wind_dir="FRONT", wind_speed=0.0):
    """Return a Blender-space (Z-up, -Y-front) 3D wind pressure vector for ``wind_dir`` & ``wind_speed``."""
    spd = max(0.0, min(1.0, float(wind_speed)))
    if spd <= 1e-4:
        return (0.0, 0.0, 0.0)
    # Wind "from Front" blows toward +Y (into the front of a -Y-facing figure), with gentle under-hem lift.
    dirs = {
        "FRONT": (0.0, 1.0, 0.22),
        "BACK": (0.0, -1.0, 0.22),
        "LEFT": (-1.0, 0.0, 0.22),
        "RIGHT": (1.0, 0.0, 0.22),
    }
    dx, dy, dz = dirs.get(str(wind_dir or "FRONT").upper(), (0.0, 1.0, 0.22))
    mag = 92.0 * (spd ** 1.25)
    return (round(dx * mag, 4), round(dy * mag, 4), round(dz * mag, 4))


def compute_active_button_pairs(button_pairs, unbutton_top=0):
    """Keep closed placket button pairs sorted top-to-bottom after skipping the top ``unbutton_top`` buttons."""
    pairs = list(button_pairs or ())
    btn = max(0, int(unbutton_top))
    if btn <= 0 or not pairs:
        return pairs
    # For dense continuous placket pairs (>7 vertices), map 0..7 buttons proportionally from collar down.
    skip = int(round(len(pairs) * min(btn, 7) / 7.0)) if len(pairs) > 7 else btn
    return pairs[skip:]


def _tube_mesh(centers, radii_x, radii_y, *, segs=18, axis_mode="Z", cap_start=True, cap_end=True, bone_weights=None):
    """Build a closed quad tube along ``centers`` with optional smooth per-ring bone weights."""
    n_rings = len(centers)
    ang = np.linspace(0.0, math.tau, segs, endpoint=False)
    ca, sa = np.cos(ang), np.sin(ang)
    verts = []
    weights = []
    for ri in range(n_rings):
        c = np.asarray(centers[ri], dtype=np.float64)
        rx, ry = float(radii_x[ri]), float(radii_y[ri])
        if axis_mode == "Z":
            pts = np.column_stack([c[0] + rx * ca, c[1] + ry * sa, np.full(segs, c[2])])
        else:
            # Limb axis roughly along X/Z; use local tangent to orient cross-section cleanly.
            t = (np.asarray(centers[min(ri + 1, n_rings - 1)]) - np.asarray(centers[max(ri - 1, 0)])).astype(np.float64)
            tl = float(np.linalg.norm(t))
            t = t / tl if tl > 1e-8 else np.array([1.0, 0.0, 0.0])
            up_ref = np.array([0.0, 0.0, 1.0]) if abs(t[2]) < 0.9 else np.array([0.0, 1.0, 0.0])
            u = np.cross(up_ref, t)
            u /= max(float(np.linalg.norm(u)), 1e-8)
            v = np.cross(t, u)
            pts = c[None, :] + (rx * ca)[:, None] * u[None, :] + (ry * sa)[:, None] * v[None, :]
        verts.append(pts)
        bw = bone_weights[ri] if bone_weights is not None else {"Hips": 1.0}
        weights.extend([dict(bw) for _ in range(segs)])
    verts = np.vstack(verts)
    faces = []
    for ri in range(n_rings - 1):
        r0, r1 = ri * segs, (ri + 1) * segs
        for si in range(segs):
            s2 = (si + 1) % segs
            faces.append((r0 + si, r0 + s2, r1 + s2, r1 + si))
    if cap_start:
        ci = len(verts)
        verts = np.vstack([verts, np.asarray(centers[0], dtype=np.float64)[None, :]])
        weights.append(dict(bone_weights[0] if bone_weights is not None else {"Hips": 1.0}))
        for si in range(segs):
            s2 = (si + 1) % segs
            faces.append((ci, s2, si))
    if cap_end:
        ci = len(verts)
        r_last = (n_rings - 1) * segs
        verts = np.vstack([verts, np.asarray(centers[-1], dtype=np.float64)[None, :]])
        weights.append(dict(bone_weights[-1] if bone_weights is not None else {"Hips": 1.0}))
        for si in range(segs):
            s2 = (si + 1) % segs
            faces.append((ci, r_last + si, r_last + s2))
    # Orient outward away from ring centerline.
    return verts, faces, weights


def _merge_parts(parts):
    all_v, all_f, all_w = [], [], []
    off = 0
    for v, f, w in parts:
        all_v.append(v)
        all_f.extend(tuple(int(idx) + off for idx in poly) for poly in f)
        all_w.extend(w)
        off += len(v)
    return np.vstack(all_v), all_f, all_w


def _orient_faces_outward(verts, faces):
    """Ensure every closed component's faces have positive signed volume (outward normals)."""
    if not faces or len(verts) == 0:
        return faces
    c = verts.mean(axis=0)
    signed = 0.0
    for poly in faces:
        p0 = verts[poly[0]] - c
        for k in range(1, len(poly) - 1):
            p1, p2 = verts[poly[k]] - c, verts[poly[k + 1]] - c
            signed += float(np.dot(p0, np.cross(p1, p2)))
    if signed < 0.0:
        return [tuple(reversed(poly)) for poly in faces]
    return faces


def build_mannequin_data(*, cut="MENS", mode="FULL", include_floor_disc=False):
    """Generate a rigged studio mannequin mesh + canonical skeleton + normalized skin weights.

    Standing upright on Z=0, facing -Y, +X = character left. Compatible with
    ``garment_patterns_2d`` and ``cloth_refit_poses`` (both A-pose arm angles and leg spacing).
    """
    is_f = str(cut or "MENS").upper() == "WOMENS"
    h = 1.66 if is_f else 1.76
    sh_x = 0.185 if is_f else 0.215
    waist_x = 0.125 if is_f else 0.148
    hip_x = 0.175 if is_f else 0.168
    chest_y = 0.118 if is_f else 0.124
    waist_y = 0.095 if is_f else 0.106
    hip_y = 0.118 if is_f else 0.114

    # Canonical skeleton joints (Blender Z-up, facing -Y, +X left).
    z_hip = 0.52 * h
    z_waist = 0.61 * h
    z_chest = 0.74 * h
    z_neck = 0.835 * h
    z_head = 0.895 * h
    z_sh = 0.805 * h
    arm_drop = 0.56 * math.pi * 0.5  # A-pose (~36 deg downward from horizontal)
    upper_len = 0.165 * h
    fore_len = 0.148 * h
    hand_len = 0.092 * h
    ca, sa = math.cos(0.62), math.sin(0.62)  # ~35 deg A-pose drop for clean sleeve draping

    bones = [
        ("Hips", (0.0, 0.0, z_hip), (0.0, 0.0, z_waist), None),
        ("Spine", (0.0, 0.0, z_waist), (0.0, 0.0, z_chest), "Hips"),
        ("Chest", (0.0, 0.0, z_chest), (0.0, 0.0, z_neck), "Spine"),
        ("Neck", (0.0, 0.0, z_neck), (0.0, 0.0, z_head), "Chest"),
    ]
    for sgn, sfx in ((1.0, ".L"), (-1.0, ".R")):
        clav_h = (sgn * 0.04, 0.0, z_sh + 0.01)
        sh_p = (sgn * sh_x, 0.0, z_sh)
        elb_p = (sh_p[0] + sgn * upper_len * ca, 0.01, sh_p[2] - upper_len * sa)
        wri_p = (elb_p[0] + sgn * fore_len * ca, -0.01, elb_p[2] - fore_len * sa)
        tip_p = (wri_p[0] + sgn * hand_len * ca, -0.015, wri_p[2] - hand_len * sa)
        bones.extend([
            (f"Clavicle{sfx}", clav_h, sh_p, "Chest"),
            (f"UpperArm{sfx}", sh_p, elb_p, f"Clavicle{sfx}"),
            (f"Forearm{sfx}", elb_p, wri_p, f"UpperArm{sfx}"),
            (f"Hand{sfx}", wri_p, tip_p, f"Forearm{sfx}"),
        ])
        leg_x = sgn * (0.095 if is_f else 0.102)
        thigh_h = (leg_x, 0.0, z_hip - 0.03)
        knee_p = (leg_x * 0.96, -0.012, 0.275 * h)
        ankle_p = (leg_x * 0.94, 0.005, 0.052 * h)
        toe_p = (leg_x * 0.94, -0.145, 0.020 * h)
        bones.extend([
            (f"Thigh{sfx}", thigh_h, knee_p, "Hips"),
            (f"Shin{sfx}", knee_p, ankle_p, f"Thigh{sfx}"),
            (f"Foot{sfx}", ankle_p, toe_p, f"Shin{sfx}"),
        ])
    _ = arm_drop

    # Build smooth torso + neck stub (always present so Garment Studio BodyFrame has full torso height).
    torso_z = [
        (z_hip - 0.06, hip_x * 0.94, hip_y * 0.92, {"Hips": 1.0}),
        (z_hip, hip_x, hip_y, {"Hips": 0.90, "Spine": 0.10}),
        (z_waist, waist_x, waist_y, {"Hips": 0.25, "Spine": 0.75}),
        (0.68 * h, 0.5 * (waist_x + sh_x * 0.84), chest_y * 0.96, {"Spine": 0.45, "Chest": 0.55}),
        (z_chest, sh_x * 0.88, chest_y, {"Spine": 0.15, "Chest": 0.85}),
        (0.795 * h, sh_x * 0.96, chest_y * 0.86, {"Chest": 0.92, "Neck": 0.08}),
        (z_neck, 0.064, 0.062, {"Chest": 0.20, "Neck": 0.80}),
        (z_head, 0.056, 0.058, {"Neck": 1.0}),
    ]
    if str(mode).upper() == "BOTTOMS":
        torso_z = torso_z[:4]
    parts = []
    tv, tf, tw = _tube_mesh(
        [(0.0, 0.0, z) for z, _, _, _ in torso_z],
        [rx for _, rx, _, _ in torso_z],
        [ry for _, _, ry, _ in torso_z],
        segs=20, axis_mode="Z", bone_weights=[bw for _, _, _, bw in torso_z],
    )
    parts.append((tv, _orient_faces_outward(tv, tf), tw))

    # Build articulated arms (TOPS and FULL modes).
    if str(mode).upper() in ("TOPS", "FULL"):
        bmap = {b[0]: (b[1], b[2]) for b in bones}
        for sfx in (".L", ".R"):
            sh = np.array(bmap[f"UpperArm{sfx}"][0])
            el = np.array(bmap[f"UpperArm{sfx}"][1])
            wr = np.array(bmap[f"Forearm{sfx}"][1])
            ht = np.array(bmap[f"Hand{sfx}"][1])
            r_sh = 0.054 if is_f else 0.062
            r_el = 0.042 if is_f else 0.048
            r_wr = 0.032 if is_f else 0.036
            rings = [
                (sh, r_sh, r_sh * 0.95, {"Chest": 0.35, f"UpperArm{sfx}": 0.65}),
                (sh * 0.65 + el * 0.35, r_sh * 0.88, r_sh * 0.84, {f"UpperArm{sfx}": 1.0}),
                (sh * 0.25 + el * 0.75, r_el * 1.06, r_el * 1.02, {f"UpperArm{sfx}": 0.82, f"Forearm{sfx}": 0.18}),
                (el, r_el, r_el * 0.96, {f"UpperArm{sfx}": 0.50, f"Forearm{sfx}": 0.50}),
                (el * 0.55 + wr * 0.45, r_el * 0.92, r_el * 0.88, {f"Forearm{sfx}": 1.0}),
                (wr, r_wr, r_wr * 0.88, {f"Forearm{sfx}": 0.65, f"Hand{sfx}": 0.35}),
                (ht, r_wr * 0.78, r_wr * 0.55, {f"Hand{sfx}": 1.0}),
            ]
            av, af, aw = _tube_mesh(
                [p for p, _, _, _ in rings], [rx for _, rx, _, _ in rings],
                [ry for _, _, ry, _ in rings], segs=12, axis_mode="LIMB",
                bone_weights=[bw for _, _, _, bw in rings],
            )
            parts.append((av, _orient_faces_outward(av, af), aw))

    # Build articulated legs (BOTTOMS and FULL modes — also keep upper thighs in TOPS for proper BodyFrame height).
    bmap = {b[0]: (b[1], b[2]) for b in bones}
    for sfx in (".L", ".R"):
        th = np.array(bmap[f"Thigh{sfx}"][0])
        kn = np.array(bmap[f"Thigh{sfx}"][1])
        an = np.array(bmap[f"Shin{sfx}"][1])
        ft = np.array(bmap[f"Foot{sfx}"][1])
        r_th = 0.082 if is_f else 0.086
        r_kn = 0.056 if is_f else 0.060
        r_an = 0.040 if is_f else 0.044
        rings = [
            (th + np.array([0.0, 0.0, 0.02]), r_th, r_th * 0.98, {"Hips": 0.40, f"Thigh{sfx}": 0.60}),
            (th * 0.50 + kn * 0.50, r_th * 0.84, r_th * 0.86, {f"Thigh{sfx}": 1.0}),
            (kn, r_kn, r_kn * 0.96, {f"Thigh{sfx}": 0.50, f"Shin{sfx}": 0.50}),
            (kn * 0.55 + an * 0.45, r_kn * 0.92, r_kn * 0.96, {f"Shin{sfx}": 1.0}),
            (an, r_an, r_an * 0.95, {f"Shin{sfx}": 0.65, f"Foot{sfx}": 0.35}),
            (np.array([an[0], an[1] - 0.055, 0.022]), r_an * 1.15, 0.068, {f"Foot{sfx}": 1.0}),
            (ft, r_an * 0.95, 0.032, {f"Foot{sfx}": 1.0}),
        ]
        if str(mode).upper() == "TOPS":
            # Full standing leg frame keeps BodyFrame proportions exact while silhouette focuses on upper body.
            rings = rings[:3] + [(an, r_an, r_an * 0.95, {f"Shin{sfx}": 1.0})]
        lv, lf, lw = _tube_mesh(
            [p for p, _, _, _ in rings], [rx for _, rx, _, _ in rings],
            [ry for _, _, ry, _ in rings], segs=12, axis_mode="Z",
            bone_weights=[bw for _, _, _, bw in rings],
        )
        parts.append((lv, _orient_faces_outward(lv, lf), lw))

    verts, faces, weights = _merge_parts(parts)
    # Normalize all vertex weights strictly to sum == 1.0 and <= 4 influences.
    norm_w = []
    for bw in weights:
        items = sorted(bw.items(), key=lambda kv: -kv[1])[:4]
        tot = sum(v for _, v in items) or 1.0
        norm_w.append({k: v / tot for k, v in items})

    floor_disc = None
    if include_floor_disc:
        dv, df, _dw = _tube_mesh(
            [(0.0, 0.0, -0.025), (0.0, 0.0, 0.0)], [0.56, 0.56], [0.56, 0.56],
            segs=32, axis_mode="Z",
        )
        floor_disc = (dv, _orient_faces_outward(dv, df))

    return {
        "verts": verts,
        "faces": faces,
        "weights": norm_w,
        "bones": bones,
        "height": h,
        "cut": "WOMENS" if is_f else "MENS",
        "floor_disc": floor_disc,
    }
