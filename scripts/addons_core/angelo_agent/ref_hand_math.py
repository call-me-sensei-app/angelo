# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy procedural rigged Reference Hand (Realistic / BJD / Planar) & pose resolver.

Builds an anatomically proportioned 16-bone hand (Wrist/Hand + Thumb CMC/MCP/IP +
4 fingers MCP/PIP/DIP) with clean skinning and exact anatomical geometry so ``hand_rig.find_hands``
detects every digit and palm normal automatically with zero roll ambiguity.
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
        # Keep natural DIP follow when user tweaks PIP explicitly without overriding DIP.
        if digit != "thumb" and ji == 1:
            dip_lim = DEFAULT_LIMITS[digit][2]
            out[digit][2] = clamp((f * DIP_RATIO, out[digit][2][1], out[digit][2][2]), dip_lim)
    return out


def _box_mesh(center, half_extents, *, rot=None, mat_idx=0, bone_w=None):
    """Create a beveled-friendly 8-vert box centered at ``center`` with local half extents."""
    hx, hy, hz = half_extents
    corners = np.array([
        [-hx, -hy, -hz], [hx, -hy, -hz], [hx, hy, -hz], [-hx, hy, -hz],
        [-hx, -hy, hz], [hx, -hy, hz], [hx, hy, hz], [-hx, hy, hz],
    ], dtype=np.float64)
    if rot is not None:
        corners = corners @ rot.T
    verts = corners + np.asarray(center, dtype=np.float64)[None, :]
    faces = [
        (0, 3, 2, 1), (4, 5, 6, 7),
        (0, 1, 5, 4), (2, 3, 7, 6),
        (1, 2, 6, 5), (0, 4, 7, 3),
    ]
    mats = [int(mat_idx)] * len(faces)
    weights = [dict(bone_w or {"Hand": 1.0}) for _ in range(len(verts))]
    return verts, faces, mats, weights


def _uv_sphere(center, radius, *, u_seg=10, v_seg=6, mat_idx=0, bone_w=None):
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


def _segment_tube(p0, p1, r0, r1, *, segs=10, flat_ratio=0.86, mat_idx=0, w0=None, w1=None):
    """Build a tapered rounded phalanx segment from ``p0`` to ``p1`` with smooth endpoint caps."""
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
    ca, sa = np.cos(ang), np.sin(ang)
    # 4 rings: base bevel, lower mid, upper mid, tip bevel.
    fracs = (0.0, 0.16, 0.84, 1.0)
    r_scales = (0.84, 1.0, 0.96, 0.80)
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
    """Build a rigged 16-bone artist reference hand standing upright (+Z fingers, -Y palm normal).

    Orientation: wrist at ``(offset_x, 0, 0.05)``, fingers pointing ``+Z`` with slight natural
    palm-side curl (toward ``-Y``) so ``hand_rig.find_hands`` & ``set_palm_normals`` resolve
    every digit and palm normal deterministically for both LEFT and RIGHT hands.
    """
    is_left = str(side or "RIGHT").upper() == "LEFT"
    sgn = -1.0 if is_left else 1.0  # Thumb on +X for Right hand (palm facing -Y), -X for Left hand.
    sfx = ".L" if is_left else ".R"
    st = str(style or "REALISTIC").upper()

    # Forearm stub + Hand bone + 5 digits x 3 phalanges (17 bones total; 16 hand bones + Forearm).
    wrist = np.array([offset_x, 0.0, 0.055], dtype=np.float64)
    forearm_h = np.array([offset_x, 0.0, 0.0], dtype=np.float64)
    palm_top = np.array([offset_x, 0.0, 0.145], dtype=np.float64)

    bones = [
        (f"Forearm{sfx}", tuple(forearm_h), tuple(wrist), None),
        (f"Hand{sfx}", tuple(wrist), tuple(palm_top), f"Forearm{sfx}"),
    ]

    # Finger specs: (role, x_off_from_center, z_knuckle, len1, len2, len3, base_radius)
    # Slight palmward (-Y) natural rest curl (6 deg) guarantees unambiguous curl_direction in hand_rig!
    finger_specs = (
        ("index", 0.0285, 0.146, 0.042, 0.026, 0.019, 0.0102),
        ("middle", 0.0085, 0.150, 0.046, 0.029, 0.021, 0.0106),
        ("ring", -0.0125, 0.146, 0.042, 0.026, 0.019, 0.0098),
        ("little", -0.0325, 0.138, 0.034, 0.021, 0.017, 0.0086),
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
        digit_chains[role] = [(b1, p0, p1, rad, rad * 0.88), (b2, p1, p2, rad * 0.86, rad * 0.76), (b3, p2, p3, rad * 0.74, rad * 0.58)]

    # Thumb: based lower and splayed outward at ~38 deg from hand axis so hand_rig finds thumb unambiguously.
    t0 = np.array([offset_x + sgn * 0.026, -0.008, 0.082], dtype=np.float64)
    t1 = t0 + np.array([sgn * 0.024, -0.008, 0.024])
    t2 = t1 + np.array([sgn * 0.018, -0.006, 0.026])
    t3 = t2 + np.array([sgn * 0.011, -0.006, 0.021])
    tb1, tb2, tb3 = f"Thumb_CMC{sfx}", f"Thumb_MCP{sfx}", f"Thumb_IP{sfx}"
    bones.extend([
        (tb1, tuple(t0), tuple(t1), f"Hand{sfx}"),
        (tb2, tuple(t1), tuple(t2), tb1),
        (tb3, tuple(t2), tuple(t3), tb2),
    ])
    digit_chains["thumb"] = [(tb1, t0, t1, 0.0135, 0.0118), (tb2, t1, t2, 0.0112, 0.0102), (tb3, t2, t3, 0.0098, 0.0076)]

    parts = []
    # Wrist cuff + palm volume (style-aware).
    hand_b, fore_b = f"Hand{sfx}", f"Forearm{sfx}"
    if st == "PLANAR":
        # Color-coded planar study blocks: 0=Wrist(cream), 1=Palm(cool slate), 2=Thenar(pink), 3=Fingers(warm tan).
        parts.append(_box_mesh((offset_x, 0.0, 0.028), (0.027, 0.018, 0.022), mat_idx=0, bone_w={fore_b: 0.7, hand_b: 0.3}))
        parts.append(_box_mesh((offset_x, 0.0, 0.100), (0.042, 0.015, 0.044), mat_idx=1, bone_w={hand_b: 1.0}))
        parts.append(_box_mesh((offset_x + sgn * 0.026, -0.010, 0.088), (0.018, 0.014, 0.024), mat_idx=2, bone_w={hand_b: 0.4, tb1: 0.6}))
        for role, segs_info in digit_chains.items():
            for bname, p0, p1, r0, r1 in segs_info:
                d = p1 - p0
                l = max(float(np.linalg.norm(d)), 1e-5)
                z_ax = d / l
                ref = np.array([0.0, 1.0, 0.0]) if abs(z_ax[1]) < 0.85 else np.array([1.0, 0.0, 0.0])
                x_ax = np.cross(ref, z_ax); x_ax /= max(float(np.linalg.norm(x_ax)), 1e-8)
                y_ax = np.cross(z_ax, x_ax)
                rot = np.column_stack([x_ax, y_ax, z_ax])
                r_avg = 0.5 * (r0 + r1)
                parts.append(_box_mesh(0.5 * (p0 + p1), (r_avg * 0.92, r_avg * 0.78, l * 0.45),
                                       rot=rot, mat_idx=3 if role != "thumb" else 2, bone_w={bname: 1.0}))
    else:
        # REALISTIC or BJD smooth palm + tapered segments (+ spherical BJD joints when style == "BJD").
        parts.append(_segment_tube(forearm_h, wrist, 0.028, 0.026, segs=12, flat_ratio=0.72, mat_idx=0,
                                   w0={fore_b: 1.0}, w1={fore_b: 0.4, hand_b: 0.6}))
        parts.append(_segment_tube(wrist, palm_top, 0.036, 0.043, segs=14, flat_ratio=0.38, mat_idx=0,
                                   w0={hand_b: 1.0}, w1={hand_b: 1.0}))
        # Thenar muscle pad bridging palm to thumb base.
        parts.append(_segment_tube(wrist + np.array([sgn * 0.018, -0.008, 0.012]), t1, 0.019, 0.013,
                                   segs=10, flat_ratio=0.80, mat_idx=0, w0={hand_b: 0.65, tb1: 0.35}, w1={tb1: 1.0}))
        if st == "BJD":
            parts.append(_uv_sphere(wrist, 0.021, u_seg=10, v_seg=6, mat_idx=1, bone_w={hand_b: 1.0}))
        for _role, segs_info in digit_chains.items():
            for idx_s, (bname, p0, p1, r0, r1) in enumerate(segs_info):
                parent_b = hand_b if idx_s == 0 else segs_info[idx_s - 1][0]
                if st == "BJD":
                    # Shorten phalanx shell slightly so spherical joint ball reads cleanly.
                    d = p1 - p0
                    q0, q1 = p0 + d * 0.12, p1 - d * 0.08
                    parts.append(_uv_sphere(p0, r0 * 0.86, u_seg=10, v_seg=6, mat_idx=1, bone_w={bname: 0.5, parent_b: 0.5}))
                    parts.append(_segment_tube(q0, q1, r0 * 0.92, r1 * 0.90, segs=10, flat_ratio=0.88,
                                               mat_idx=0, w0={bname: 1.0}, w1={bname: 1.0}))
                else:
                    parts.append(_segment_tube(p0, p1, r0, r1, segs=10, flat_ratio=0.86,
                                               mat_idx=0, w0={parent_b: 0.25, bname: 0.75}, w1={bname: 1.0}))
                    parts.append(_uv_sphere(p1, r1 * 0.80, u_seg=8, v_seg=5, mat_idx=0, bone_w={bname: 1.0}))

    verts, faces, mats, weights = _merge_hand_parts(parts)
    # Normalize weights cleanly.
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
