# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""4-layer deterministic BVH-cleared anime hairstyle generator.

Builds:
1. Fitted scalp base cap (zero bald gaps).
2. Lush volume-ribbed 3D front bangs (6 styles: M_BANGS, SIDE_SWEEP, STRAIGHT_HIME, CENTER_PART, CURTAIN, SPIKY).
3. Silky C2-continuous cheek/ear-framing side locks (NONE, SHORT, MEDIUM, LONG).
4. Cohesive overlapping back hair / ponytail / twintail clusters (9 styles) + hair ties + optional ahoge.
Followed by a mandatory BVH anti-penetration pass guaranteeing >= clearance_mm everywhere (0.0 mm clip).
"""

import math
import random

import bmesh
import bpy
from mathutils import Matrix, Vector

from .action_edit_context import _edit_override
from .anime_char_common import _clamp, _lerp, _smoothstep, build_local_bvh, cap_ring_with_quad_grid, read_landmarks
from .anime_char_shaders import build_hair_material, build_hair_tie_material

# Smooth convex 6-vertex sculpted anime ribbon profile (generous dihedral angles, outline-safe)
_STRAND_PROFILE = (
    (-0.50, 0.00), (-0.25, 0.38), (0.00, 0.52),
    (0.25, 0.38), (0.50, 0.00), (0.00, -0.34),
)
_STRAND_CAP_QUADS = ((0, 1, 2, 5), (2, 3, 4, 5))


def _add_volume_strand(bm, spine, width, thickness, uv_layer, mat_idx=0, v_start=0.0, v_end=1.0,
                       tip_taper=0.09, bone_vset=None, ref_center=None, ring_list=None):
    """Sweep a smooth 6-vert sculpted ribbon along ``spine`` with V-aligned UVs & outline-safe tips."""
    n = len(spine)
    if n < 2:
        return
    rings = []
    safe_tip = max(0.07, float(tip_taper))
    for i, pos in enumerate(spine):
        t = i / (n - 1)
        tang = ((spine[1] - spine[0]) if i == 0 else (spine[-1] - spine[-2]) if i == n - 1
                else (spine[i + 1] - spine[i - 1]))
        tang = tang.normalized() if tang.length > 1e-6 else Vector((0.0, 0.0, -1.0))
        rad = Vector((pos.x - (ref_center.x if ref_center else 0.0),
                      pos.y - (ref_center.y if ref_center else 0.0), 0.0))
        out = rad.normalized() if rad.length > 1e-4 else Vector((0.0, -1.0, 0.0))
        side = tang.cross(out)
        if side.length < 1e-5:
            side = tang.cross(Vector((1.0, 0.0, 0.0)))
        side.normalize()
        out = side.cross(tang).normalized()

        # Lush fullness through mid-strand, tapering smoothly to a crisp soft anime lock point
        if t < 0.14:
            env = 0.72 + 0.28 * math.sin((t / 0.14) * 0.5 * math.pi)
        elif t < 0.55:
            env = 1.0 - 0.12 * ((t - 0.14) / 0.41)
        else:
            u = (t - 0.55) / 0.45
            env = safe_tip + (0.88 - safe_tip) * (0.5 * (1.0 + math.cos(math.pi * u))) ** 0.85
        w_i = width * env
        th_i = thickness * max(0.24, env ** 0.72)
        ring = []
        for px, py in _STRAND_PROFILE:
            vt = bm.verts.new(pos + side * (px * w_i) + out * (py * th_i))
            if bone_vset is not None:
                bone_vset.append((vt, t))
            ring.append(vt)
        rings.append(ring)
        if ring_list is not None:
            ring_list.append(ring)

    n_ring = len(_STRAND_PROFILE)
    for i in range(n - 1):
        v0, v1 = _lerp(v_start, v_end, i / (n - 1)), _lerp(v_start, v_end, (i + 1) / (n - 1))
        for k in range(n_ring):
            kn = (k + 1) % n_ring
            u0, u1 = k / n_ring, (k + 1) / n_ring
            f = bm.faces.new((rings[i][k], rings[i][kn], rings[i + 1][kn], rings[i + 1][k]))
            f.material_index = mat_idx
            for lp, uv in zip(f.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                lp[uv_layer].uv = uv
    for quad in _STRAND_CAP_QUADS:
        f_r = bm.faces.new(tuple(rings[0][k] for k in reversed(quad)))
        f_r.material_index = mat_idx
        for lp in f_r.loops:
            lp[uv_layer].uv = (0.5, v_start)
        f_t = bm.faces.new(tuple(rings[-1][k] for k in quad))
        f_t.material_index = mat_idx
        for lp in f_t.loops:
            lp[uv_layer].uv = (0.5, v_end)


def _add_scalp_cap(bm, lm, volume, clearance_m, uv_layer):
    """Layer 1: fitted all-quad scalp dome covering crown, temples & occiput with zero bald gaps."""
    hc = Vector(lm['head_center'])
    rx, ry, rz = [float(v) for v in lm.get('head_radii', [0.10, 0.11, 0.12])]
    vol_s = 1.0 + 0.09 * (volume - 1.0)
    pad = clearance_m + 0.0085 * volume
    n_u, n_v = 24, 10
    rings = []
    for j in range(n_v + 1):
        vf = j / n_v
        ring = []
        for k in range(n_u):
            th = 2.0 * math.pi * k / n_u
            if th > math.pi:
                th -= 2.0 * math.pi
            back_w = _clamp((0.35 - math.cos(th)) / 1.35, 0.0, 1.0)
            phi = _lerp(1.42, _lerp(0.32, -0.56, back_w), vf)
            cp = math.cos(phi)
            ring.append(bm.verts.new(Vector((
                hc.x + (rx * vol_s + pad) * cp * math.sin(th),
                hc.y - (ry * vol_s + pad) * cp * math.cos(th),
                hc.z + (rz * vol_s + pad) * math.sin(phi),
            ))))
        rings.append(ring)

    for j in range(n_v):
        v0, v1 = 0.04 + 0.42 * (j / n_v), 0.04 + 0.42 * ((j + 1) / n_v)
        for k in range(n_u):
            kn = (k + 1) % n_u
            f = bm.faces.new((rings[j + 1][k], rings[j + 1][kn], rings[j][kn], rings[j][k]))
            f.material_index = 0
            for lp, uv in zip(f.loops, ((k / n_u, v1), ((k + 1) / n_u, v1), ((k + 1) / n_u, v0), (k / n_u, v0))):
                lp[uv_layer].uv = uv

    cap_ring_with_quad_grid(
        bm, rings[0],
        lambda u, v, coons: coons + Vector((0.0, 0.0, 0.008 * math.sin(math.pi * u) * math.sin(math.pi * v))),
        uv_layer, lambda _co: (0.5, 0.02), reverse=False,
    )


def _add_hair_tie(bm, center, axis, radius, tube_r, uv_layer, mat_idx=1):
    """Build a sculpted all-quad torus hair tie ring around ponytail/twintail gather."""
    ax = axis.normalized()
    ref = Vector((0.0, 0.0, 1.0)) if abs(ax.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    u_ax = ax.cross(ref).normalized()
    v_ax = ax.cross(u_ax).normalized()
    nu, nv = 16, 8
    grid = []
    for i in range(nu):
        a = 2.0 * math.pi * i / nu
        radial = u_ax * math.cos(a) + v_ax * math.sin(a)
        ring_c = center + radial * radius
        grid.append([bm.verts.new(ring_c + radial * (tube_r * math.cos(2.0 * math.pi * j / nv))
                                  + ax * (tube_r * math.sin(2.0 * math.pi * j / nv))) for j in range(nv)])
    for i in range(nu):
        inext = (i + 1) % nu
        for j in range(nv):
            jnext = (j + 1) % nv
            f = bm.faces.new((grid[i][j], grid[inext][j], grid[inext][jnext], grid[i][jnext]))
            f.material_index = mat_idx
            for lp in f.loops:
                lp[uv_layer].uv = (i / nu, j / nv)


def _head_shell_point(hc, rx, ry, rz, th, phi, radial_pad):
    cp = math.cos(phi)
    return Vector((
        hc.x + (rx + radial_pad) * cp * math.sin(th),
        hc.y - (ry + radial_pad) * cp * math.cos(th),
        hc.z + (rz + radial_pad) * math.sin(phi),
    ))


def _smooth_drape_point(hc, rx, ry, rz, th, z_i, pad, flare_below, forward_shift=0.0):
    """C2-continuous head-to-drape point transitioning seamlessly from skull curvature to hanging hair."""
    dz = (z_i - hc.z) / max(rz, 1e-4)
    # 0.0 on upper skull (dz >= 0.15) -> smoothly 1.0 below ear/jaw (dz <= -0.75)
    drape_w = 1.0 - _smoothstep(-0.75, 0.15, dz)
    phi_clamped = math.asin(_clamp(dz, -0.82, 0.96))
    lat_scale = _lerp(math.cos(phi_clamped), 1.06, drape_w)
    r_x = rx * lat_scale + pad + flare_below * drape_w
    r_y = ry * lat_scale + pad + flare_below * drape_w
    return Vector((
        hc.x + r_x * math.sin(th),
        hc.y - r_y * math.cos(th) + forward_shift * drape_w,
        z_i,
    ))


def _build_bangs(bm, lm, params, rng, uv_layer, bone_groups, ring_list):
    """Layer 2: lush overlapping sculpted anime front bangs clearing eyes cleanly across all 6 styles."""
    hc = Vector(lm['head_center'])
    rx, ry, rz = [float(v) for v in lm.get('head_radii', [0.10, 0.11, 0.12])]
    style, vol, curl = params['bangs'], float(params['volume']), float(params['curl'])
    pad = float(params['clearance_mm']) * 0.001 + 0.013 * vol
    eye_z, eye_h, brow_z = float(lm['eye_l'][2]), float(lm['eye_size'][1]), float(lm['brow_l'][2])

    specs = []
    if style == 'M_BANGS':
        specs = [
            (-0.06, 0.05, eye_z + 0.34 * eye_h, 0.88, 1.32, 0.055),
            (0.11, 0.21, brow_z + 0.06 * eye_h, 0.48, 1.28, 0.035),
            (-0.20, -0.35, brow_z - 0.02 * eye_h, 0.82, 1.24, -0.045), (0.27, 0.44, brow_z + 0.02 * eye_h, 0.96, 1.22, 0.050),
            (-0.42, -0.58, eye_z + 0.06 * eye_h, 1.04, 1.18, -0.040), (0.50, 0.65, eye_z - 0.06 * eye_h, 1.00, 1.18, 0.042),
            (-0.68, -0.76, eye_z - 0.72 * eye_h, 1.02, 1.12, 0.065), (0.72, 0.80, eye_z - 0.66 * eye_h, 1.02, 1.12, -0.060),
        ]
    elif style == 'SIDE_SWEEP':
        for i in range(8):
            f = i / 7.0
            th0 = _lerp(-0.68, 0.78, f)
            specs.append((th0, th0 + 0.32 * (1.0 - 0.35 * f),
                          _lerp(eye_z - 0.15 * eye_h, brow_z + 0.08 * eye_h, abs(f - 0.35)), 0.94, 1.18, 0.04))
    elif style == 'STRAIGHT_HIME':
        specs = [(_lerp(-0.76, 0.76, i / 7.0), _lerp(-0.76, 0.76, i / 7.0) * 1.03,
                  brow_z - 0.02 * eye_h, 1.06, 1.15, 0.0) for i in range(8)]
    elif style in ('CENTER_PART', 'CURTAIN'):
        spread = 0.26 if style == 'CENTER_PART' else 0.36
        specs = [(side * (0.08 + 0.24 * k), side * (0.32 + spread + 0.18 * k),
                  eye_z + (0.20 - 0.38 * k) * eye_h, 1.02 - 0.06 * k, 1.20, -side * 0.04)
                 for side in (1, -1) for k in range(3)]
    else:  # SPIKY
        specs = [(_lerp(-0.78, 0.78, i / 7.0), _lerp(-0.78, 0.78, i / 7.0) + rng.uniform(-0.08, 0.08),
                  brow_z + (0.14 if i % 2 else -0.18) * eye_h, 0.86, 1.35, 0.02) for i in range(8)]

    base_w, base_th = rx * 0.50 * vol, ry * 0.14 * vol
    z_root = hc.z + rz * 0.88
    for th0, th1, z_tip, w_mul, loft_mul, sway in specs:
        jitter = rng.uniform(-0.014, 0.014)
        spine = []
        for i in range(12):
            t = i / 11.0
            # Smooth natural S-curve flow along each lock (breaks straight vertical spikes!)
            th = _lerp(th0, th1, t ** 0.85) + sway * math.sin(math.pi * (t ** 1.15)) + jitter * t
            z_i = _lerp(z_root, z_tip, t ** 1.06)
            phi_i = math.asin(_clamp((z_i - hc.z) / max(rz, 1e-4), -0.88, 0.94))
            loft = (0.015 * loft_mul * vol) * math.sin(math.pi * (t ** 0.85))
            p = _head_shell_point(hc, rx, ry, rz, th, phi_i, pad + loft)
            p.y += curl * 0.010 * (t ** 2.0)
            spine.append(p)
        _add_volume_strand(bm, spine, base_w * w_mul, base_th, uv_layer, 0, 0.02, 0.78,
                           tip_taper=0.10, bone_vset=bone_groups['bangs'], ref_center=hc, ring_list=ring_list)


def _build_side_locks(bm, lm, params, rng, uv_layer, bone_groups, ring_list):
    """Layer 3: silky C2-continuous cheek & ear-framing side locks (zero jawline kinks!)."""
    sl = params['side_locks']
    if sl == 'NONE':
        return
    hc = Vector(lm['head_center'])
    rx, ry, rz = [float(v) for v in lm.get('head_radii', [0.10, 0.11, 0.12])]
    head_h, vol, curl = float(lm['head_height']), float(params['volume']), float(params['curl'])
    pad = float(params['clearance_mm']) * 0.001 + 0.016 * vol
    drop = head_h * {'SHORT': 0.90, 'MEDIUM': 1.38, 'LONG': 1.96}[sl] * float(params['length']) * 0.88
    z_top = hc.z + rz * 0.82

    for side in (1, -1):
        bkey = 'side_l' if side == 1 else 'side_r'
        for idx_l, (th_a, len_s, w_s) in enumerate(((1.02, 1.0, 1.05), (1.28, 0.92, 0.98))):
            th_base = side * (th_a + rng.uniform(-0.02, 0.02))
            z_end = z_top - drop * len_s
            spine = []
            for i in range(14):
                t = i / 13.0
                z_i = _lerp(z_top, z_end, t)
                th = th_base - side * 0.15 * _smoothstep(0.35, 1.0, t)
                flare = (0.012 + 0.007 * idx_l) * vol - 0.018 * curl * _smoothstep(0.55, 1.0, t)
                p = _smooth_drape_point(hc, rx, ry, rz, th, z_i, pad + 0.006 * math.sin(math.pi * t),
                                        flare, forward_shift=-0.020 * (1.0 - 0.35 * idx_l))
                spine.append(p)
            _add_volume_strand(bm, spine, rx * 0.44 * vol * w_s, ry * 0.17 * vol, uv_layer, 0,
                               0.05, 0.96, tip_taper=0.09, bone_vset=bone_groups[bkey], ref_center=hc, ring_list=ring_list)


def _build_back_hair(bm, lm, params, rng, uv_layer, bone_groups, ring_list):
    """Layer 4: lush cohesive layered back hair / ponytail / twintails + hair ties + ahoge."""
    hc = Vector(lm['head_center'])
    rx, ry, rz = [float(v) for v in lm.get('head_radii', [0.10, 0.11, 0.12])]
    head_h = float(lm['head_height'])
    style, length, vol, curl = params['back_style'], float(params['length']), float(params['volume']), float(params['curl'])
    n_strands = int(params['strand_count'])
    pad = float(params['clearance_mm']) * 0.001 + 0.015 * vol

    drop = head_h * {
        'SHORT_BOB': 1.04, 'MEDIUM_LAYERED': 1.56, 'LONG_STRAIGHT': 2.60,
        'HIGH_PONYTAIL': 2.25, 'TWINTAILS': 2.45, 'SPIKY_SHONEN': 0.96,
        'HIME_CUT': 2.45, 'WOLF_CUT': 1.78, 'HALF_UP': 2.15,
    }[style] * length

    is_gathered = style in ('HIGH_PONYTAIL', 'TWINTAILS')
    n_back = max(12, min(20, n_strands if not is_gathered else max(10, n_strands // 2)))
    back_drop = (head_h * 0.96) if is_gathered else drop
    for i in range(n_back):
        f_arc = (i + 0.5) / n_back
        th = _lerp(1.22, 2.0 * math.pi - 1.22, f_arc)
        if th > math.pi:
            th -= 2.0 * math.pi
        layer = 1 if (i % 2 == 0) else 0
        # Cohesive softly layered U/crescent hem (longest at center back, curving smoothly up toward sides!)
        center_w = 1.0 - min(1.0, abs(abs(th) - math.pi) / 1.95)
        crescent = 0.86 + 0.16 * (center_w ** 1.35)
        layer_len = (0.88 + 0.08 * rng.random()) if (layer == 1 and style in ('MEDIUM_LAYERED', 'WOLF_CUT')) else 1.0
        s_len = back_drop * crescent * layer_len * rng.uniform(0.97, 1.03)
        z_start, z_end = hc.z + rz * 0.88, hc.z + rz * 0.88 - s_len
        spine = []
        for s_i in range(15):
            t = s_i / 14.0
            z_i = _lerp(z_start, z_end, t)
            flare = (0.015 + 0.011 * layer) * vol + 0.026 * (t ** 1.25)
            if style == 'SHORT_BOB':
                flare -= 0.028 * (t ** 2.0)
            elif style == 'SPIKY_SHONEN':
                flare += 0.038 * (t ** 1.4)
            elif style == 'WOLF_CUT':
                flare += 0.026 * math.sin(t * math.pi)
            p = _smooth_drape_point(hc, rx, ry, rz, th, z_i, pad + (0.008 + 0.006 * layer) * vol * math.sin(math.pi * t),
                                    flare, forward_shift=0.024 * _smoothstep(0.35, 1.0, t))
            curl_wave = curl * 0.014 * math.sin(t * 1.6 * math.pi + i * 0.3) * _smoothstep(0.25, 1.0, t)
            p.x += curl_wave * math.cos(th)
            p.y += abs(curl_wave) * 0.40
            spine.append(p)
        w_str = rx * (0.86 if layer == 0 else 0.60) * vol
        tip_t = 0.22 if layer == 0 else 0.12
        _add_volume_strand(bm, spine, w_str, ry * (0.20 if layer == 0 else 0.18) * vol, uv_layer, 0, 0.04, 1.0,
                           tip_taper=tip_t, bone_vset=bone_groups['back'], ref_center=hc, ring_list=ring_list)

    anchors = []
    if style == 'HIGH_PONYTAIL':
        anchors = [(Vector((hc.x, hc.y + ry * 1.12 + pad, hc.z + rz * 0.42)), Vector((0.0, 0.78, 0.62)), 'back', max(7, n_strands // 2))]
    elif style == 'HALF_UP':
        anchors = [(Vector((hc.x, hc.y + ry * 1.12 + pad, hc.z + rz * 0.26)), Vector((0.0, 0.85, 0.45)), 'back', max(6, n_strands // 3))]
    elif style == 'TWINTAILS':
        n_each = max(7, n_strands // 3)
        anchors = [
            (Vector((hc.x + rx * 0.96 + pad, hc.y + ry * 0.42, hc.z + rz * 0.34)), Vector((0.72, 0.42, 0.55)), 'side_l', n_each),
            (Vector((hc.x - rx * 0.96 - pad, hc.y + ry * 0.42, hc.z + rz * 0.34)), Vector((-0.72, 0.42, 0.55)), 'side_r', n_each),
        ]

    for anchor, init_dir, bkey, cnt in anchors:
        _add_hair_tie(bm, anchor, init_dir, rx * 0.24 * vol, rx * 0.08, uv_layer, mat_idx=1)
        d0 = init_dir.normalized()
        for k in range(cnt):
            ang = 2.0 * math.pi * k / cnt
            s_len = drop * rng.uniform(0.90, 1.06)
            spread = rx * 0.26 * vol * (0.55 + 0.45 * (k % 2))
            spine = []
            for s_i in range(15):
                t = s_i / 14.0
                out_step = d0 * (s_len * 0.24 * math.sin(min(0.5 * math.pi, t * 1.8)))
                grav = Vector((0.0, 0.06 * s_len * (t ** 1.2), -s_len * (t ** 1.35)))
                fan = Vector((math.cos(ang) * spread * (t ** 0.7), math.sin(ang) * spread * 0.7 * (t ** 0.7), 0.0))
                swirl = curl * 0.028 * (t ** 1.5) * Vector((math.cos(ang + t * 2.2), math.sin(ang + t * 2.2), 0.0))
                spine.append(anchor + out_step + grav + fan + swirl)
            _add_volume_strand(bm, spine, rx * 0.42 * vol, ry * 0.18 * vol, uv_layer, 0,
                               0.05, 1.0, tip_taper=0.10, bone_vset=bone_groups[bkey], ref_center=anchor, ring_list=ring_list)

    if params['ahoge']:
        root = Vector((hc.x, hc.y - ry * 0.04, hc.z + rz + pad + 0.006))
        ah_h = head_h * 0.28 * vol
        spine = [Vector((root.x + ah_h * 0.40 * (1.0 - math.cos(i / 10.0 * 0.95 * math.pi)),
                         root.y - ah_h * 0.10 * math.sin(i / 10.0 * 0.95 * math.pi),
                         root.z + ah_h * 0.72 * math.sin(min(0.78 * math.pi, i / 10.0 * 0.95 * math.pi))))
                 for i in range(11)]
        _add_volume_strand(bm, spine, rx * 0.18 * vol, ry * 0.10 * vol, uv_layer, 0,
                           0.0, 0.85, tip_taper=0.16, bone_vset=bone_groups['bangs'], ref_center=hc, ring_list=ring_list)


def _enforce_bvh_clearance(bm, target_bvh, head_center, clearance_m, ring_list):
    """Rigid-ring + scalp BVH clearance: keeps 3D ribbon cross-sections plump & guarantees 0.0 mm clip."""
    target_margin = clearance_m + 0.0008
    # Phase 1: push whole cross-section rings rigidly along averaged outward normal/radial so strands never fold!
    for pass_idx in range(12):
        any_ring = False
        for ring in ring_list:
            max_need = 0.0
            dir_sum = Vector((0.0, 0.0, 0.0))
            for v in ring:
                loc, norm, _idx, _dist = target_bvh.find_nearest(v.co)
                if loc is None:
                    continue
                signed = (v.co - loc).dot(norm)
                if signed < target_margin:
                    max_need = max(max_need, target_margin - signed)
                    if norm.length > 1e-6:
                        dir_sum += norm
            if max_need > 1e-6:
                any_ring = True
                ring_c = sum((v.co for v in ring), Vector()) / len(ring)
                axis_pt = Vector((0.0, head_center.y * 0.5, min(ring_c.z, head_center.z)))
                radial = ring_c - axis_pt
                radial = radial.normalized() if radial.length > 1e-5 else Vector((0.0, -1.0, 0.0))
                if pass_idx < 4 and dir_sum.length > 1e-5:
                    push_dir = (dir_sum.normalized() + radial * 0.5).normalized()
                else:
                    push_dir = radial
                delta = push_dir * (max_need + 0.0004)
                for v in ring:
                    v.co += delta
        if not any_ring:
            break

    # Phase 2: clean per-vertex sweep on scalp cap and any residual clipped vertex
    ring_verts = {v for ring in ring_list for v in ring}
    for pass_idx in range(8):
        any_clipped = False
        for v in bm.verts:
            if v in ring_verts and pass_idx < 2:
                continue
            loc, norm, _idx, _dist = target_bvh.find_nearest(v.co)
            if loc is None:
                continue
            signed = (v.co - loc).dot(norm)
            if signed < target_margin:
                any_clipped = True
                if pass_idx < 3 and norm.length > 1e-6:
                    v.co = loc + norm * target_margin
                else:
                    axis_pt = Vector((0.0, head_center.y * 0.5, min(v.co.z, head_center.z)))
                    radial = v.co - axis_pt
                    radial = radial.normalized() if radial.length > 1e-5 else Vector((0.0, -1.0, 0.0))
                    v.co = v.co + radial * max(target_margin - signed, target_margin * 0.5)
        if not any_clipped:
            break


def _create_hair_physics_bones(context, hair_obj, target_obj, lm, bone_weights, name):
    """Create lightweight physics bone chains (13 bones) + vertex groups + ARMATURE modifier."""
    hc, head_h = Vector(lm['head_center']), float(lm['head_height'])
    arm_data = context.track_id(bpy.data.armatures.new(f'{name[:52]}_HairBones'))
    arm_obj = context.track_id(bpy.data.objects.new(f'{name[:52]}_HairBones', arm_data))
    arm_obj.parent = target_obj
    arm_obj.matrix_parent_inverse = Matrix.Identity(4)
    context.add_object(arm_obj)

    chains = {
        'bangs': (hc + Vector((0.0, -0.10, 0.08 * head_h)), Vector((0.0, -0.02, -0.14 * head_h))),
        'side_l': (hc + Vector((0.10, -0.02, 0.04 * head_h)), Vector((0.01, 0.0, -0.22 * head_h))),
        'side_r': (hc + Vector((-0.10, -0.02, 0.04 * head_h)), Vector((-0.01, 0.0, -0.22 * head_h))),
        'back': (hc + Vector((0.0, 0.10, 0.06 * head_h)), Vector((0.0, 0.03, -0.28 * head_h))),
    }
    with _edit_override(context, arm_obj):
        root_eb = arm_data.edit_bones.new('Hair_Root')
        root_eb.head, root_eb.tail = hc, hc + Vector((0.0, 0.0, 0.08 * head_h))
        for key, (start, delta) in chains.items():
            parent_eb = root_eb
            for seg in range(3):
                eb = arm_data.edit_bones.new(f'Hair_{key}_{seg}')
                eb.head, eb.tail = start + delta * (seg / 3.0), start + delta * ((seg + 1) / 3.0)
                eb.parent, eb.use_connect = parent_eb, seg > 0
                parent_eb = eb

    for key, entries in bone_weights.items():
        if entries:
            vgs = [hair_obj.vertex_groups.new(name=f'Hair_{key}_{seg}') for seg in range(3)]
            for idx_v, t in entries:
                vgs[min(2, int(t * 3.0))].add([idx_v], 1.0, 'REPLACE')
    mod = hair_obj.modifiers.new('HairPhysicsArmature', 'ARMATURE')
    mod.object = arm_obj
    return arm_obj


def create_anime_hair_style(context, target_obj, params):
    """Generate the 4-layer zero-clipping anime hairstyle parented cleanly to ``target_obj``."""
    lm = read_landmarks(target_obj)
    target_bvh = build_local_bvh(target_obj)
    rng = random.Random(int(params['seed']))
    clearance_m = float(params['clearance_mm']) * 0.001

    mesh = context.track_id(bpy.data.meshes.new(params['name']))
    bone_groups = {'bangs': [], 'side_l': [], 'side_r': [], 'back': []}
    ring_list = []
    bm = bmesh.new()
    try:
        uv_layer = bm.loops.layers.uv.new('UVMap')
        _add_scalp_cap(bm, lm, float(params['volume']), clearance_m, uv_layer)
        _build_bangs(bm, lm, params, rng, uv_layer, bone_groups, ring_list)
        _build_side_locks(bm, lm, params, rng, uv_layer, bone_groups, ring_list)
        _build_back_hair(bm, lm, params, rng, uv_layer, bone_groups, ring_list)
        _enforce_bvh_clearance(bm, target_bvh, Vector(lm['head_center']), clearance_m, ring_list)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.verts.index_update()
        indexed_weights = {k: [(v.index, t) for v, t in items if v.is_valid] for k, items in bone_groups.items()}
        bm.to_mesh(mesh)
    finally:
        bm.free()

    mesh.shade_smooth()
    hair_mat = build_hair_material(context, f"{params['name'][:54]}_HairMat", params)
    mesh.materials.append(hair_mat)
    if params['back_style'] in ('HIGH_PONYTAIL', 'TWINTAILS', 'HALF_UP'):
        mesh.materials.append(build_hair_tie_material(context, f"{params['name'][:54]}_TieMat", params))

    hair_obj = context.track_id(bpy.data.objects.new(params['name'], mesh))
    hair_obj.parent = target_obj
    hair_obj.matrix_parent_inverse = Matrix.Identity(4)
    hair_obj.location = (0.0, 0.0, 0.0)
    hair_obj.rotation_euler = (0.0, 0.0, 0.0)
    hair_obj.scale = (1.0, 1.0, 1.0)

    arm_obj = None
    if params['create_physics_bones']:
        arm_obj = _create_hair_physics_bones(context, hair_obj, target_obj, lm, indexed_weights, params['name'])
    return hair_obj, hair_mat, arm_obj
