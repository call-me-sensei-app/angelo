# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python organic & scatter procedural kit builders (NO_NUMPY_OK): ROCK, TREE_SIMPLE, SCATTER."""

import math

from . import safe_math_noise as _noise
from .generate_kit_arch_math import MeshBuilder, _vadd, _vlen, _vnorm, _vscale


def _unit_icosphere(subdivisions):
    """Build a closed outward-wound unit icosphere with ``subdivisions`` in [0..4]."""
    phi = 0.5 * (1.0 + math.sqrt(5.0))
    raw_v = [
        (-1, phi, 0), (1, phi, 0), (-1, -phi, 0), (1, -phi, 0),
        (0, -1, phi), (0, 1, phi), (0, -1, -phi), (0, 1, -phi),
        (phi, 0, -1), (phi, 0, 1), (-phi, 0, -1), (-phi, 0, 1),
    ]
    verts = [_vnorm((float(x), float(y), float(z))) for x, y, z in raw_v]
    faces = [
        (0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11),
        (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
        (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9),
        (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1),
    ]
    for _ in range(max(0, min(4, int(subdivisions)))):
        mid_cache = {}
        new_faces = []

        def _mid(i, j):
            key = (i, j) if i < j else (j, i)
            if key in mid_cache:
                return mid_cache[key]
            a, b = verts[i], verts[j]
            m = _vnorm((0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]), 0.5 * (a[2] + b[2])))
            idx = len(verts)
            verts.append(m)
            mid_cache[key] = idx
            return idx

        for a, b, c in faces:
            ab, bc, ca = _mid(a, b), _mid(b, c), _mid(c, a)
            new_faces.extend([(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)])
        faces = new_faces
    return verts, faces


def _spherical_uv(p):
    r = _vlen(p)
    if r < 1e-9:
        return (0.5, 0.5)
    u = 0.5 + math.atan2(p[1], p[0]) / (2.0 * math.pi)
    v = 0.5 + math.asin(max(-1.0, min(1.0, p[2] / r))) / math.pi
    return (u, v)


def _add_displaced_blob(mb, center, radius, subdivisions, roughness, flatness, seed, seat_z=False):
    """Add a closed watertight noise-displaced icosphere blob to ``mb``."""
    uverts, ufaces = _unit_icosphere(subdivisions)
    pts = []
    for nx, ny, nz in uverts:
        n1 = _noise.noise3(nx * 1.75 + 3.1, ny * 1.75 - 1.7, nz * 1.75 + 0.9, seed)
        n2 = _noise.noise3(nx * 3.8 - 2.3, ny * 3.8 + 4.1, nz * 3.8 - 0.5, seed + 101)
        n3 = _noise.noise3(nx * 7.2 + 0.7, ny * 7.2 - 3.3, nz * 7.2 + 2.2, seed + 257)
        # Subtle faceted rock ridge modulation
        disp = 1.0 + roughness * (0.55 * n1 + 0.30 * n2 + 0.15 * n3)
        disp = max(0.32, min(1.9, disp))
        px = nx * radius * disp
        py = ny * radius * disp
        pz = nz * radius * disp * (1.0 - flatness)
        pts.append((px, py, pz))
    z_shift = -min(p[2] for p in pts) if seat_z else 0.0
    v_idx = [mb.add_vert((center[0] + p[0], center[1] + p[1], center[2] + p[2] + z_shift)) for p in pts]
    for a, b, c in ufaces:
        mb.add_face(
            (v_idx[a], v_idx[b], v_idx[c]),
            [_spherical_uv(uverts[a]), _spherical_uv(uverts[b]), _spherical_uv(uverts[c])],
        )


def build_rock(params, seed=42):
    """Build deterministic watertight procedural rock using ``safe_math_noise``."""
    mb = MeshBuilder()
    radius = float(params.get("radius", 0.8))
    sub = int(params.get("subdivisions", 2))
    roughness = float(params.get("roughness", 0.35))
    flatness = float(params.get("flatness", 0.25))
    eff_seed = int(params.get("seed", seed))
    _add_displaced_blob(mb, (0.0, 0.0, 0.0), radius, sub, roughness, flatness, eff_seed, seat_z=True)
    return mb.finalize("ROCK", subdivisions=sub, roughness=roughness, flatness=flatness, seed=eff_seed)


def _add_cone_tier(mb, center_xy, z0, z1, r_bot, r_top=0.0, segs=12):
    cx, cy = center_xy
    bot_c = mb.add_vert((cx, cy, z0))
    rb = [mb.add_vert((cx + r_bot * math.cos(2.0 * math.pi * i / segs),
                       cy + r_bot * math.sin(2.0 * math.pi * i / segs), z0)) for i in range(segs)]
    if r_top <= 1e-5:
        apex = mb.add_vert((cx, cy, z1))
        for i in range(segs):
            j = (i + 1) % segs
            mb.add_face((bot_c, rb[j], rb[i]))
            mb.add_face((rb[i], rb[j], apex))
    else:
        top_c = mb.add_vert((cx, cy, z1))
        rt = [mb.add_vert((cx + r_top * math.cos(2.0 * math.pi * i / segs),
                           cy + r_top * math.sin(2.0 * math.pi * i / segs), z1)) for i in range(segs)]
        for i in range(segs):
            j = (i + 1) % segs
            mb.add_face((bot_c, rb[j], rb[i]))
            mb.add_face((rb[i], rb[j], rt[j], rt[i]))
            mb.add_face((top_c, rt[i], rt[j]))


def build_tree_simple(params, seed=42):
    """Build deterministic watertight stylized/simple tree with trunk, branches, and crown."""
    mb = MeshBuilder()
    height = float(params.get("height", 4.5))
    trunk_r = float(params.get("trunk_radius", 0.18))
    style = str(params.get("crown_style", "SPHERE")).upper()
    branches = int(params.get("branches", 4))
    eff_seed = int(params.get("seed", seed))

    trunk_h = height * (0.28 if style in ("CONE", "LAYERED") else 0.48)
    lean_x = (_noise.hash1(1, eff_seed) - 0.5) * 0.08 * height
    lean_y = (_noise.hash1(2, eff_seed) - 0.5) * 0.08 * height
    mid_p = (0.45 * lean_x, 0.45 * lean_y, 0.5 * trunk_h)
    top_p = (lean_x, lean_y, trunk_h)
    mb.add_cylinder((0.0, 0.0, 0.0), mid_p, trunk_r * 1.15, trunk_r * 0.85, segs=10)
    mb.add_cylinder(mid_p, top_p, trunk_r * 0.85, trunk_r * 0.55, segs=10)

    branch_tips = []
    golden = 2.399963229728653
    for bi in range(branches):
        az = bi * golden + _noise.hash1(10 + bi, eff_seed) * 0.6
        frac = 0.58 + 0.36 * (bi / float(max(1, branches)))
        start = _vscale(top_p, frac)
        blen = height * (0.18 + 0.10 * _noise.hash1(30 + bi, eff_seed))
        pitch = 0.45 + 0.35 * _noise.hash1(50 + bi, eff_seed)
        tip = _vadd(start, (blen * math.cos(az) * math.cos(pitch),
                            blen * math.sin(az) * math.cos(pitch),
                            blen * math.sin(pitch)))
        br0 = max(0.015, trunk_r * 0.42)
        mb.add_cylinder(start, tip, br0, br0 * 0.45, segs=7)
        branch_tips.append(tip)

    if style == "SPHERE":
        cr = height * 0.31
        _add_displaced_blob(mb, (top_p[0], top_p[1], trunk_h + cr * 0.72), cr, 2, 0.18, 0.08, eff_seed + 7)
    elif style == "CONE":
        _add_cone_tier(mb, (top_p[0], top_p[1]), trunk_h * 0.85, height, height * 0.28, 0.0, segs=12)
    elif style == "LAYERED":
        tiers = 4
        z_start = trunk_h * 0.75
        span = height - z_start
        for ti in range(tiers):
            f0 = ti / float(tiers)
            f1 = min(1.0, f0 + 0.42)
            rad = height * 0.30 * (1.0 - 0.68 * f0)
            _add_cone_tier(mb, (top_p[0], top_p[1]), z_start + f0 * span, z_start + f1 * span, rad, 0.0, segs=12)
    else:  # CANOPY
        main_r = height * 0.25
        _add_displaced_blob(mb, (top_p[0], top_p[1], trunk_h + main_r * 0.85), main_r, 2, 0.20, 0.22, eff_seed + 13)
        clusters = branch_tips[:6] if branch_tips else [
            (top_p[0] + main_r * 0.7 * math.cos(k * golden),
             top_p[1] + main_r * 0.7 * math.sin(k * golden),
             trunk_h + main_r * 0.55) for k in range(4)
        ]
        for ci, tip in enumerate(clusters):
            r_sub = height * (0.14 + 0.05 * _noise.hash1(80 + ci, eff_seed))
            _add_displaced_blob(mb, (tip[0], tip[1], tip[2] + r_sub * 0.3), r_sub, 1, 0.22, 0.18, eff_seed + 41 + ci)

    return mb.finalize("TREE_SIMPLE", crown_style=style, branches=branches, trunk_height=round(trunk_h, 6), seed=eff_seed)


def build_scatter(params, seed=42):
    """Generate deterministic Poisson-spaced scatter placements + lightweight proxy mesh."""
    bmin = [float(x) for x in (params.get("bounds_min") or [-5.0, -5.0, 0.0])]
    bmax = [float(x) for x in (params.get("bounds_max") or [5.0, 5.0, 0.0])]
    count = max(1, min(512, int(params.get("count", 24))))
    min_dist = max(0.0, float(params.get("min_distance", 0.5)))
    s_range = params.get("scale_range") or [0.8, 1.2]
    s_lo, s_hi = float(s_range[0]), float(s_range[1])
    yaw_rand = bool(params.get("yaw_random", True))
    align_n = bool(params.get("align_normal", False))
    eff_seed = int(params.get("seed", seed))

    placements = []
    min_d2 = min_dist * min_dist
    max_attempts = max(count * 32, 512)
    for attempt in range(max_attempts):
        if len(placements) >= count:
            break
        rx = _noise.hash1(attempt * 5 + 0, eff_seed)
        ry = _noise.hash1(attempt * 5 + 1, eff_seed)
        rz = _noise.hash1(attempt * 5 + 2, eff_seed)
        px = bmin[0] + (bmax[0] - bmin[0]) * rx
        py = bmin[1] + (bmax[1] - bmin[1]) * ry
        pz = bmin[2] + (bmax[2] - bmin[2]) * rz
        if min_dist > 1e-7:
            too_close = False
            for prev in placements:
                pl = prev["location"]
                dx, dy, dz = px - pl[0], py - pl[1], pz - pl[2]
                if dx * dx + dy * dy + dz * dz < min_d2:
                    too_close = True
                    break
            if too_close:
                continue
        sc = s_lo + (s_hi - s_lo) * _noise.hash1(attempt * 5 + 3, eff_seed)
        yaw = 360.0 * _noise.hash1(attempt * 5 + 4, eff_seed) if yaw_rand else 0.0
        placements.append({
            "index": len(placements),
            "location": [round(px, 6), round(py, 6), round(pz, 6)],
            "rotation_deg": [0.0, 0.0, round(yaw, 4)],
            "scale": [round(sc, 6), round(sc, 6), round(sc, 6)],
            "normal": [0.0, 0.0, 1.0],
        })

    # Lightweight watertight proxy pebbles/markers at every placement for standalone mesh mode
    mb = MeshBuilder()
    marker_r = max(0.05, min(0.25, (min_dist * 0.25) if min_dist > 0.0 else 0.12))
    for pl in placements:
        loc = pl["location"]
        r = marker_r * pl["scale"][0]
        _add_displaced_blob(mb, loc, r, 1, 0.18, 0.25, eff_seed + pl["index"] * 17, seat_z=True)

    return mb.finalize(
        "SCATTER",
        requested_count=count,
        placed_count=len(placements),
        min_distance=min_dist,
        align_normal=align_n,
        seed=eff_seed,
        placements=placements,
    )
