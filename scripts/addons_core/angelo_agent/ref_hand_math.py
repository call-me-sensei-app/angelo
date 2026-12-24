# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy procedural rigged Reference Hand (Realistic / BJD / Planar) & pose resolver.

Builds an anatomically proportioned 17-bone hand (Forearm + Hand + Thumb CMC/MCP/IP +
4 fingers MCP/PIP/DIP) with sculpted BJD ball-joint cups, Loomis/Bridgman planar wedges,
and clean skinning so ``hand_rig.find_hands`` detects every digit and palm normal cleanly.
"""

import math
import numpy as np

from .hand_rig import DEFAULT_LIMITS, DIP_RATIO, clamp
from .ref_sandbox_spec import HAND_FINGERS, HAND_JOINT_INDEX, HAND_POSE_PRESETS


def resolve_hand_preset_angles(preset_id="RELAXED", *, finger_overrides=None, curl_scale=1.0, spread_scale=1.0):
    """Return clamped anatomical ``{digit_role: [(flex, spread, twist), ...]}`` for all 5 digits."""
    key = str(preset_id or "RELAXED").upper()
    entry = HAND_POSE_PRESETS.get(key)
    if entry is None:
        raise ValueError(f"Unknown hand pose preset {preset_id!r}")
    cs = max(0.0, min(1.5, float(curl_scale)))
    ss = max(0.0, min(1.5, float(spread_scale)))
    out = {}
    for digit in HAND_FINGERS:
        raw = entry["digits"][digit]
        joints = []
        for ji in range(3):
            f, s, t = raw[ji]
            lim = DEFAULT_LIMITS[digit][ji]
            joints.append(clamp((f * cs, s * ss, t), lim))
        out[digit] = joints
    for ov in (finger_overrides or ()):
        digit = str(ov.get("finger", "")).lower()
        jname = str(ov.get("joint", "MCP")).upper()
        if digit not in out or jname not in HAND_JOINT_INDEX:
            continue
        ji = HAND_JOINT_INDEX[jname]
        lim = DEFAULT_LIMITS[digit][ji]
        f = float(ov.get("flex", out[digit][ji][0]))
        s = float(ov.get("spread", out[digit][ji][1]))
        t = float(ov.get("twist", out[digit][ji][2]))
        out[digit][ji] = clamp((f, s, t), lim)
        if digit != "thumb" and ji == 1:
            dip_lim = DEFAULT_LIMITS[digit][2]
            out[digit][2] = clamp((f * DIP_RATIO, out[digit][2][1], out[digit][2][2]), dip_lim)
    return out


def _tapered_wedge(p0, p1, r0_x, r0_y, r1_x, r1_y, *, mat_idx=0, w0=None, w1=None):
    """Build a tapered 6-face planar study prism from ``p0`` to ``p1`` (Loomis/Bridgman style)."""
    a = np.asarray(p0, dtype=np.float64)
    b = np.asarray(p1, dtype=np.float64)
    d = b - a
    length = max(float(np.linalg.norm(d)), 1e-5)
    t = d / length
    ref = np.array([0.0, 1.0, 0.0]) if abs(t[1]) < 0.85 else np.array([1.0, 0.0, 0.0])
    u = np.cross(ref, t)
    u /= max(float(np.linalg.norm(u)), 1e-8)
    v = np.cross(t, u)
    # 4 beveled-aspect corners per end ring.
    sq = ((-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0))
    verts = []
    weights = []
    for c, rx, ry, bw in ((a, r0_x, r0_y, w0), (b, r1_x, r1_y, w1 or w0)):
        for sx, sy in sq:
            verts.append(c + (sx * rx) * u + (sy * ry) * v)
            weights.append(dict(bw or {"Hand": 1.0}))
    verts = np.vstack(verts)
    faces = [
        (0, 3, 2, 1), (4, 5, 6, 7),
        (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7),
    ]
    return verts, faces, [int(mat_idx)] * len(faces), weights


def _uv_sphere(center, radius, *, u_seg=14, v_seg=8, mat_idx=0, bone_w=None):
    verts = [np.asarray(center, dtype=np.float64) + np.array([0.0, 0.0, radius])]
    for j in range(1, v_seg):
        phi = math.pi * j / v_seg
        sp, cp = math.sin(phi), math.cos(phi)
        for i in range(u_seg):
            th = math.tau * i / u_seg
            verts.append(np.asarray(center, dtype=np.float64) + radius * np.array([sp * math.cos(th), sp * math.sin(th), cp]))
    verts.append(np.asarray(center, dtype=np.float64) + np.array([0.0, 0.0, -radius]))
    verts = np.vstack(verts)
    faces = []
    bot = len(verts) - 1
    for i in range(u_seg):
        i2 = (i + 1) % u_seg
        faces.append((0, 1 + i, 1 + i2))
    for j in range(v_seg - 2):
        r0 = 1 + j * u_seg
        r1 = r0 + u_seg
        for i in range(u_seg):
            i2 = (i + 1) % u_seg
            faces.append((r0 + i, r1 + i, r1 + i2, r0 + i2))
    r_last = 1 + (v_seg - 2) * u_seg
    for i in range(u_seg):
        i2 = (i + 1) % u_seg
        faces.append((r_last + i, bot, r_last + i2))
    mats = [int(mat_idx)] * len(faces)
    weights = [dict(bone_w or {"Hand": 1.0}) for _ in range(len(verts))]
    return verts, faces, mats, weights


def _segment_tube(p0, p1, r0, r1, *, segs=14, flat_ratio=0.84, mat_idx=0, w0=None, w1=None, super_exp=1.0):
    """Build a smoothly sculpted rounded phalanx / palm segment with anatomical superellipse cross-section."""
    a = np.asarray(p0, dtype=np.float64)
    b = np.asarray(p1, dtype=np.float64)
    d = b - a
    length = max(float(np.linalg.norm(d)), 1e-5)
    t = d / length
    ref = np.array([0.0, 1.0, 0.0]) if abs(t[1]) < 0.85 else np.array([1.0, 0.0, 0.0])
    u = np.cross(ref, t)
    u /= max(float(np.linalg.norm(u)), 1e-8)
    v = np.cross(t, u)
    ang = np.linspace(0.0, math.tau, segs, endpoint=False)
    ca = np.sign(np.cos(ang)) * (np.abs(np.cos(ang)) ** super_exp)
    sa = np.sign(np.sin(ang)) * (np.abs(np.sin(ang)) ** super_exp)
    fracs = (0.0, 0.14, 0.50, 0.86, 1.0)
    r_scales = (0.78, 1.0, 0.98, 0.96, 0.76)
    verts, weights = [], []
    for frac, rs in zip(fracs, r_scales):
        c = a + d * frac
        r = (r0 * (1.0 - frac) + r1 * frac) * rs
        ring = c[None, :] + (r * ca)[:, None] * u[None, :] + (r * flat_ratio * sa)[:, None] * v[None, :]
        verts.append(ring)
        bw = w0 if frac < 0.5 else (w1 or w0)
        weights.extend([dict(bw or {"Hand": 1.0}) for _ in range(segs)])
    verts = np.vstack(verts)
    faces = []
    for ri in range(len(fracs) - 1):
        b0, b1 = ri * segs, (ri + 1) * segs
        for si in range(segs):
            s2 = (si + 1) % segs
            faces.append((b0 + si, b0 + s2, b1 + s2, b1 + si))
    c0, c1 = len(verts), len(verts) + 1
    verts = np.vstack([verts, a[None, :], b[None, :]])
    weights.append(dict(w0 or {"Hand": 1.0}))
    weights.append(dict(w1 or w0 or {"Hand": 1.0}))
    r_end = (len(fracs) - 1) * segs
    for si in range(segs):
        s2 = (si + 1) % segs
        faces.append((c0, s2, si))
        faces.append((c1, r_end + si, r_end + s2))
    return verts, faces, [int(mat_idx)] * len(faces), weights


def _merge_hand_parts(parts):
    all_v, all_f, all_m, all_w = [], [], [], []
    off = 0
    for v, f, m, w in parts:
        all_v.append(v)
        all_f.extend(tuple(int(idx) + off for idx in poly) for poly in f)
        all_m.extend(m)
        all_w.extend(w)
        off += len(v)
    return np.vstack(all_v), all_f, all_m, all_w


def build_reference_hand_data(*, side="RIGHT", style="REALISTIC", offset_x=0.0):
    """Build a rigged 17-bone artist reference hand standing upright (+Z fingers, -Y palm normal)."""
    is_left = str(side or "RIGHT").upper() == "LEFT"
    sgn = -1.0 if is_left else 1.0
    sfx = ".L" if is_left else ".R"
    st = str(style or "REALISTIC").upper()

    wrist = np.array([offset_x, 0.0, 0.062], dtype=np.float64)
    forearm_h = np.array([offset_x, 0.0, 0.0], dtype=np.float64)
    palm_top = np.array([offset_x, 0.0, 0.152], dtype=np.float64)

    bones = [
        (f"Forearm{sfx}", tuple(forearm_h), tuple(wrist), None),
        (f"Hand{sfx}", tuple(wrist), tuple(palm_top), f"Forearm{sfx}"),
    ]

    # Natural knuckle arch: middle highest, slight dorsal arch, 6° natural palmward (-Y) curl.
    finger_specs = (
        ("index", 0.030, 0.150, 0.041, 0.025, 0.019, 0.0098),
        ("middle", 0.009, 0.155, 0.045, 0.028, 0.020, 0.0102),
        ("ring", -0.012, 0.150, 0.041, 0.025, 0.019, 0.0094),
        ("little", -0.032, 0.141, 0.033, 0.020, 0.016, 0.0082),
    )
    digit_chains = {}
    for role, x_off, z_k, l1, l2, l3, rad in finger_specs:
        p0 = np.array([offset_x + sgn * x_off, 0.0, z_k], dtype=np.float64)
        p1 = p0 + np.array([0.0, -0.002, l1])
        p2 = p1 + np.array([0.0, -0.005, l2])
        p3 = p2 + np.array([0.0, -0.006, l3])
        b1 = f"{role.title()}_MCP{sfx}"
        b2 = f"{role.title()}_PIP{sfx}"
        b3 = f"{role.title()}_DIP{sfx}"
        bones.extend([
            (b1, tuple(p0), tuple(p1), f"Hand{sfx}"),
            (b2, tuple(p1), tuple(p2), b1),
            (b3, tuple(p2), tuple(p3), b2),
        ])
        digit_chains[role] = [
            (b1, p0, p1, rad, rad * 0.88),
            (b2, p1, p2, rad * 0.86, rad * 0.76),
            (b3, p2, p3, rad * 0.74, rad * 0.56),
        ]

    t0 = np.array([offset_x + sgn * 0.026, -0.008, 0.086], dtype=np.float64)
    t1 = t0 + np.array([sgn * 0.024, -0.008, 0.024])
    t2 = t1 + np.array([sgn * 0.018, -0.006, 0.026])
    t3 = t2 + np.array([sgn * 0.011, -0.006, 0.021])
    tb1, tb2, tb3 = f"Thumb_CMC{sfx}", f"Thumb_MCP{sfx}", f"Thumb_IP{sfx}"
    bones.extend([
        (tb1, tuple(t0), tuple(t1), f"Hand{sfx}"),
        (tb2, tuple(t1), tuple(t2), tb1),
        (tb3, tuple(t2), tuple(t3), tb2),
    ])
    digit_chains["thumb"] = [
        (tb1, t0, t1, 0.0132, 0.0115),
        (tb2, t1, t2, 0.0110, 0.0098),
        (tb3, t2, t3, 0.0094, 0.0072),
    ]

    parts = []
    hand_b, fore_b = f"Hand{sfx}", f"Forearm{sfx}"
    if st == "PLANAR":
        # Loomis/Bridgman tapered planar wedges: 0=Wrist, 1=Palm, 2=Thenar/Thumb, 3=Fingers.
        parts.append(_tapered_wedge(forearm_h, wrist - np.array([0.0, 0.0, 0.005]), 0.026, 0.018, 0.029, 0.017,
                                    mat_idx=0, w0={fore_b: 1.0}, w1={fore_b: 0.65, hand_b: 0.35}))
        # Tapered trapezoidal palm wedge (narrower at wrist, wider at metacarpal knuckle bridge).
        parts.append(_tapered_wedge(wrist + np.array([0.0, 0.0, 0.004]), palm_top - np.array([0.0, 0.0, 0.004]),
                                    0.032, 0.015, 0.043, 0.012, mat_idx=1, w0={hand_b: 1.0}, w1={hand_b: 1.0}))
        # Sculpted angled thenar wedge bridging wrist-palm into thumb CMC.
        parts.append(_tapered_wedge(wrist + np.array([sgn * 0.016, -0.006, 0.008]), t1,
                                    0.016, 0.014, 0.013, 0.011, mat_idx=2,
                                    w0={hand_b: 0.6, tb1: 0.4}, w1={tb1: 1.0}))
        for role, segs_info in digit_chains.items():
            for idx_s, (bname, p0, p1, r0, r1) in enumerate(segs_info):
                parent_b = hand_b if idx_s == 0 else segs_info[idx_s - 1][0]
                d = p1 - p0
                # Slight overlap + faceted knuckle cap eliminates air gaps at tight bends (Pinch/Fist).
                q0, q1 = p0 - d * 0.03, p1 + d * (0.02 if idx_s < 2 else 0.0)
                parts.append(_tapered_wedge(
                    p0 - d * 0.12, p0 + d * 0.12, r0 * 0.80, r0 * 0.72, r0 * 0.80, r0 * 0.72,
                    mat_idx=2 if role == "thumb" else 3, w0={parent_b: 0.5, bname: 0.5}, w1={parent_b: 0.5, bname: 0.5},
                ))
                parts.append(_tapered_wedge(
                    q0, q1, r0 * 0.90, r0 * 0.78, r1 * 0.88, r1 * 0.72,
                    mat_idx=2 if role == "thumb" else 3, w0={bname: 1.0}, w1={bname: 1.0},
                ))
    elif st == "BJD":
        # Sculpted porcelain artist mannequin hand with recessed articulated ball joints.
        parts.append(_segment_tube(forearm_h, wrist - np.array([0.0, 0.0, 0.014]), 0.027, 0.024,
                                   segs=16, flat_ratio=0.70, mat_idx=0, w0={fore_b: 1.0}, w1={fore_b: 1.0}))
        parts.append(_uv_sphere(wrist, 0.0180, u_seg=16, v_seg=10, mat_idx=1,
                                bone_w={fore_b: 0.4, hand_b: 0.6}))
        # Slimmer contoured superellipse metacarpal palm arch.
        parts.append(_segment_tube(wrist + np.array([0.0, 0.0, 0.012]), palm_top - np.array([0.0, 0.0, 0.004]),
                                   0.029, 0.040, segs=18, flat_ratio=0.34, mat_idx=0,
                                   w0={hand_b: 1.0}, w1={hand_b: 1.0}, super_exp=0.78))
        parts.append(_segment_tube(wrist + np.array([sgn * 0.018, -0.008, 0.016]), t1 - np.array([0.0, 0.0, 0.003]),
                                   0.018, 0.013, segs=12, flat_ratio=0.78, mat_idx=0,
                                   w0={hand_b: 0.65, tb1: 0.35}, w1={tb1: 1.0}))
        for _role, segs_info in digit_chains.items():
            for idx_s, (bname, p0, p1, r0, r1) in enumerate(segs_info):
                parent_b = hand_b if idx_s == 0 else segs_info[idx_s - 1][0]
                d = p1 - p0
                q0, q1 = p0 + d * 0.16, p1 - d * (0.04 if idx_s == 2 else 0.10)
                parts.append(_uv_sphere(p0, r0 * 0.84, u_seg=14, v_seg=8, mat_idx=1,
                                        bone_w={bname: 0.5, parent_b: 0.5}))
                parts.append(_segment_tube(q0, q1, r0 * 0.90, r1 * 0.88, segs=14, flat_ratio=0.86,
                                           mat_idx=0, w0={bname: 1.0}, w1={bname: 1.0}))
                if idx_s == 2:
                    parts.append(_uv_sphere(q1, r1 * 0.72, u_seg=12, v_seg=6, mat_idx=0, bone_w={bname: 1.0}))
    else:
        # Procedural fallback REALISTIC hand (used only in pure-NumPy host tests; Blender loads CC0 hand_realistic).
        parts.append(_segment_tube(forearm_h, wrist, 0.028, 0.026, segs=14, flat_ratio=0.72, mat_idx=0,
                                   w0={fore_b: 1.0}, w1={fore_b: 0.4, hand_b: 0.6}))
        parts.append(_segment_tube(wrist, palm_top, 0.035, 0.043, segs=16, flat_ratio=0.38, mat_idx=0,
                                   w0={hand_b: 1.0}, w1={hand_b: 1.0}, super_exp=0.75))
        parts.append(_segment_tube(wrist + np.array([sgn * 0.018, -0.008, 0.012]), t1, 0.019, 0.013,
                                   segs=12, flat_ratio=0.80, mat_idx=0, w0={hand_b: 0.65, tb1: 0.35}, w1={tb1: 1.0}))
        for _role, segs_info in digit_chains.items():
            for idx_s, (bname, p0, p1, r0, r1) in enumerate(segs_info):
                parent_b = hand_b if idx_s == 0 else segs_info[idx_s - 1][0]
                parts.append(_segment_tube(p0, p1, r0, r1, segs=12, flat_ratio=0.86,
                                           mat_idx=0, w0={parent_b: 0.25, bname: 0.75}, w1={bname: 1.0}))
                parts.append(_uv_sphere(p1, r1 * 0.78, u_seg=10, v_seg=6, mat_idx=0, bone_w={bname: 1.0}))

    verts, faces, mats, weights = _merge_hand_parts(parts)
    norm_w = []
    for bw in weights:
        items = sorted(bw.items(), key=lambda kv: -kv[1])[:4]
        tot = sum(v for _, v in items) or 1.0
        norm_w.append({k: v / tot for k, v in items})

    return {
        "verts": verts,
        "faces": faces,
        "mat_indices": mats,
        "weights": norm_w,
        "bones": bones,
        "side": "LEFT" if is_left else "RIGHT",
        "style": st,
    }
