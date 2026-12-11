# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sculpted bangs, side locks, cohesive back cape, gathered ponytails & ahoge for ``anime_char_hair``.

Split from ``anime_char_hair.py`` so every module remains comfortably below 500 lines.
"""

import math

from mathutils import Vector

from .anime_char_common import _clamp, _lerp, _smoothstep


def head_shell_point(hc, rx, ry, rz, th, phi, radial_pad):
    cp = math.cos(phi)
    return Vector((
        hc.x + (rx + radial_pad) * cp * math.sin(th),
        hc.y - (ry + radial_pad) * cp * math.cos(th),
        hc.z + (rz + radial_pad) * math.sin(phi),
    ))


def smooth_drape_point(hc, rx, ry, rz, th, z_i, pad, flare_below, forward_shift=0.0):
    """C2-continuous head-to-drape point transitioning seamlessly from skull curvature to hanging hair."""
    dz = (z_i - hc.z) / max(rz, 1e-4)
    drape_w = 1.0 - _smoothstep(-0.75, 0.18, dz)
    phi_clamped = math.asin(_clamp(dz, -0.82, 0.96))
    lat_scale = _lerp(math.cos(phi_clamped), 1.05, drape_w)
    r_x = rx * lat_scale + pad + flare_below * drape_w
    r_y = ry * lat_scale + pad + flare_below * drape_w
    return Vector((
        hc.x + r_x * math.sin(th),
        hc.y - r_y * math.cos(th) + forward_shift * drape_w,
        z_i,
    ))


def crown_origin(hc, rx, ry, rz, pad, bangs_style, th_hint=0.0):
    """Return natural crown whorl or parting-line root point seated flush on the upper scalp."""
    if bangs_style in ('CENTER_PART', 'CURTAIN'):
        # Front-to-back center parting line on upper crown
        y_off = _lerp(-0.26, 0.16, _clamp(abs(th_hint) / math.pi, 0.0, 1.0)) * ry
        z_cap = math.sqrt(max(0.15, 1.0 - (y_off / max(ry, 1e-4)) ** 2))
        return Vector((hc.x, hc.y + y_off, hc.z + (rz + pad) * z_cap))
    if bangs_style == 'SIDE_SWEEP':
        x_off = -0.22 * rx
        y_off = _lerp(-0.20, 0.16, _clamp(abs(th_hint) / math.pi, 0.0, 1.0)) * ry
        z_cap = math.sqrt(max(0.15, 1.0 - (x_off / max(rx, 1e-4)) ** 2 - (y_off / max(ry, 1e-4)) ** 2))
        return Vector((hc.x + x_off, hc.y + y_off, hc.z + (rz + pad) * z_cap))
    # Classic slightly back-of-center crown whorl point (zero bald tonsure crater!)
    y_whorl = 0.10 * ry
    z_cap = math.sqrt(max(0.20, 1.0 - (y_whorl / max(ry, 1e-4)) ** 2))
    return Vector((hc.x, hc.y + y_whorl, hc.z + (rz + pad) * z_cap))


def _crown_to_target_spine(root_pt, hc, rx, ry, rz, pad_root, target_pts, n_crown=4):
    """Smoothly arch from crown whorl/parting ``root_pt`` over the scalp dome into ``target_pts``."""
    out = [root_pt.copy()]
    p_join = target_pts[0]
    for i in range(1, n_crown):
        f = i / float(n_crown)
        p = root_pt.lerp(p_join, f)
        # Lift intermediate crown points smoothly onto the ellipsoid dome so strands hug the scalp!
        rel = Vector(((p.x - hc.x) / max(rx + pad_root, 1e-4),
                      (p.y - hc.y) / max(ry + pad_root, 1e-4),
                      (p.z - hc.z) / max(rz + pad_root, 1e-4)))
        if rel.length > 1e-4:
            rel.normalize()
            p_dome = Vector((hc.x + rel.x * (rx + pad_root),
                             hc.y + rel.y * (ry + pad_root),
                             hc.z + rel.z * (rz + pad_root)))
            p = p.lerp(p_dome, 0.85 * math.sin(math.pi * f))
        out.append(p)
    out.extend(target_pts)
    return out


def build_crown_whorl_cover(bm, lm, params, rng, uv_layer, add_strand_fn, clear_fn, target_bvh, ring_list):
    """Add flush radial crown ribbons from whorl/parting so top-down views have zero crater and zero top spikes."""
    hc = Vector(lm['head_center'])
    rx, ry, rz = [float(v) for v in lm.get('head_radii', [0.10, 0.11, 0.12])]
    vol = float(params['volume'])
    clearance_m = float(params['clearance_mm']) * 0.001
    pad = clearance_m + 0.0052 * vol
    bangs_style = params['bangs']
    root = crown_origin(hc, rx, ry, rz, clearance_m + 0.0038 * vol, bangs_style, 0.5)

    n_rad = 12
    for i in range(n_rad):
        th = -math.pi + (2.0 * math.pi * (i + 0.5) / n_rad) + rng.uniform(-0.04, 0.04)
        # Flush dome ribbons hugging the upper skull smoothly into bangs/back transition
        phi_end = 0.62 if abs(th) < 1.1 else 0.26
        pts = [root.copy()]
        for s_i in range(1, 7):
            f = s_i / 6.0
            phi_i = _lerp(1.46, phi_end, f)
            p = head_shell_point(hc, rx, ry, rz, th, phi_i, pad)
            pts.append(p)
        spine = clear_fn(pts, target_bvh, hc, clearance_m + 0.0025, pin_root=True)
        add_strand_fn(
            bm, spine, rx * 0.44 * vol, ry * 0.048 * vol, uv_layer, 0, 0.0, 0.36,
            root_taper=0.14, tip_taper=0.20, ref_center=hc, ring_list=ring_list,
        )


def build_bangs(bm, lm, params, rng, uv_layer, bone_groups, add_strand_fn, clear_fn, target_bvh, ring_list):
    """Layer 2: depth-staggered sculptural anime front bangs rooted cleanly at the crown whorl/part."""
    hc = Vector(lm['head_center'])
    rx, ry, rz = [float(v) for v in lm.get('head_radii', [0.10, 0.11, 0.12])]
    style, vol, curl = params['bangs'], float(params['volume']), float(params['curl'])
    clearance_m = float(params['clearance_mm']) * 0.001
    pad = clearance_m + 0.0115 * vol
    eye_z, eye_h, brow_z = float(lm['eye_l'][2]), float(lm['eye_size'][1]), float(lm['brow_l'][2])

    # Tuple: (th_mid, th_tip, z_tip, w_mul, loft_mul, sway, depth_tier)
    specs = []
    if style == 'M_BANGS':
        specs = [
            (-0.04, 0.04, eye_z + 0.22 * eye_h, 0.86, 1.32, 0.045, 2),   # Hero center M-lock
            (0.14, 0.20, brow_z + 0.04 * eye_h, 0.56, 1.24, 0.030, 1),   # Delicate accent wisp
            (-0.18, -0.34, brow_z - 0.05 * eye_h, 0.82, 1.22, -0.040, 1),
            (0.28, 0.44, brow_z - 0.02 * eye_h, 0.88, 1.22, 0.045, 1),
            (-0.42, -0.58, eye_z + 0.02 * eye_h, 0.96, 1.18, -0.035, 0),
            (0.48, 0.64, eye_z - 0.08 * eye_h, 0.94, 1.18, 0.040, 0),
            (-0.66, -0.78, eye_z - 0.78 * eye_h, 0.96, 1.12, 0.055, 2),  # Cheek framing lock L
            (0.70, 0.82, eye_z - 0.72 * eye_h, 0.96, 1.12, -0.055, 2),   # Cheek framing lock R
        ]
    elif style == 'SIDE_SWEEP':
        for i in range(8):
            f = i / 7.0
            th0 = _lerp(-0.64, 0.72, f)
            z_t = _lerp(eye_z - 0.12 * eye_h, brow_z + 0.06 * eye_h, abs(f - 0.30))
            specs.append((th0, th0 + 0.28 * (1.0 - 0.35 * f), z_t, 0.88 - 0.10 * (i % 2), 1.18, 0.04, i % 3))
    elif style == 'STRAIGHT_HIME':
        # Softly curved cohesive hime bangs (overlapping wide locks with subtle feather tips, zero shark teeth!)
        for i in range(7):
            f = i / 6.0
            th = _lerp(-0.70, 0.70, f)
            arch_z = brow_z - 0.05 * eye_h - 0.08 * eye_h * ((2.0 * f - 1.0) ** 2)
            specs.append((th, th * 1.02, arch_z, 1.12 if i % 2 == 0 else 0.94, 1.14, 0.0, i % 2))
    elif style in ('CENTER_PART', 'CURTAIN'):
        spread = 0.28 if style == 'CENTER_PART' else 0.38
        for side in (1, -1):
            for k in range(3):
                specs.append((
                    side * (0.06 + 0.22 * k), side * (0.34 + spread + 0.16 * k),
                    eye_z + (0.14 - 0.44 * k) * eye_h, 0.98 - 0.08 * k, 1.22, -side * 0.055, 2 - k,
                ))
    else:  # SPIKY — lively varied shonen locks (not uniform triangles!)
        offsets = (-0.74, -0.52, -0.32, -0.11, 0.08, 0.28, 0.50, 0.72)
        z_vars = (-0.32, 0.08, -0.18, 0.14, -0.26, 0.04, -0.22, -0.38)
        w_vars = (0.82, 0.68, 0.88, 0.72, 0.92, 0.66, 0.84, 0.76)
        for i, (th0, zv, wm) in enumerate(zip(offsets, z_vars, w_vars)):
            specs.append((th0, th0 + rng.uniform(-0.10, 0.10), brow_z + zv * eye_h, wm, 1.30, 0.03 * (1 if i % 2 else -1), i % 3))

    base_w, base_th = rx * 0.46 * vol, ry * 0.125 * vol
    for th0, th1, z_tip, w_mul, loft_mul, sway, tier in specs:
        jitter = rng.uniform(-0.012, 0.012)
        tier_pad = pad + tier * 0.0038 * vol
        root = crown_origin(hc, rx, ry, rz, clearance_m + 0.004 * vol + tier * 0.002, style, th0)
        z_fore = hc.z + rz * 0.76
        drape_pts = []
        for i in range(10):
            t = i / 9.0
            th = _lerp(th0, th1, t ** 0.88) + sway * math.sin(math.pi * (t ** 1.15)) + jitter * t
            z_i = _lerp(z_fore, z_tip, t ** 1.04)
            phi_i = math.asin(_clamp((z_i - hc.z) / max(rz, 1e-4), -0.88, 0.92))
            loft = (0.013 * loft_mul * vol) * math.sin(math.pi * (t ** 0.85))
            p = head_shell_point(hc, rx, ry, rz, th, phi_i, tier_pad + loft)
            p.y += curl * 0.009 * (t ** 2.0)
            drape_pts.append(p)
        spine = _crown_to_target_spine(root, hc, rx, ry, rz, tier_pad, drape_pts, n_crown=3)
        spine = clear_fn(spine, target_bvh, hc, clearance_m + base_th * 0.45, pin_root=True)
        tip_t = 0.06 if style == 'STRAIGHT_HIME' else 0.032
        add_strand_fn(
            bm, spine, base_w * w_mul, base_th, uv_layer, 0, 0.02, 0.78,
            root_taper=0.22, tip_taper=tip_t, bone_vset=bone_groups['bangs'], ref_center=hc, ring_list=ring_list,
        )


def build_side_locks(bm, lm, params, rng, uv_layer, bone_groups, add_strand_fn, clear_fn, target_bvh, ring_list):
    """Layer 3: silky C2-continuous cheek & ear-framing side locks rooted cleanly at the crown."""
    sl = params['side_locks']
    if sl == 'NONE':
        return
    hc = Vector(lm['head_center'])
    rx, ry, rz = [float(v) for v in lm.get('head_radii', [0.10, 0.11, 0.12])]
    head_h, vol, curl = float(lm['head_height']), float(params['volume']), float(params['curl'])
    clearance_m = float(params['clearance_mm']) * 0.001
    pad = clearance_m + 0.014 * vol
    drop = head_h * {'SHORT': 0.86, 'MEDIUM': 1.34, 'LONG': 1.88}[sl] * float(params['length']) * 0.88
    z_top = hc.z + rz * 0.74

    for side in (1, -1):
        bkey = 'side_l' if side == 1 else 'side_r'
        root = crown_origin(hc, rx, ry, rz, clearance_m + 0.004 * vol, params['bangs'], side * 1.1)
        for idx_l, (th_a, len_s, w_s, l_pad) in enumerate(((0.98, 1.0, 0.96, 0.003), (1.24, 0.90, 0.88, 0.0))):
            th_base = side * (th_a + rng.uniform(-0.02, 0.02))
            z_end = z_top - drop * len_s
            drape_pts = []
            for i in range(13):
                t = i / 12.0
                z_i = _lerp(z_top, z_end, t)
                th = th_base - side * 0.16 * _smoothstep(0.32, 1.0, t)
                flare = (0.010 + 0.006 * idx_l) * vol - 0.016 * curl * _smoothstep(0.55, 1.0, t)
                p = smooth_drape_point(hc, rx, ry, rz, th, z_i, pad + l_pad + 0.005 * math.sin(math.pi * t),
                                       flare, forward_shift=-0.022 * (1.0 - 0.30 * idx_l))
                drape_pts.append(p)
            spine = _crown_to_target_spine(root, hc, rx, ry, rz, pad + l_pad, drape_pts, n_crown=3)
            th_s = ry * 0.145 * vol
            spine = clear_fn(spine, target_bvh, hc, clearance_m + th_s * 0.55, pin_root=True)
            add_strand_fn(
                bm, spine, rx * 0.42 * vol * w_s, th_s, uv_layer, 0, 0.04, 0.96,
                root_taper=0.22, tip_taper=0.032, bone_vset=bone_groups[bkey], ref_center=hc, ring_list=ring_list,
            )


def _add_back_hair_cape(bm, lm, params, drop, uv_layer, bone_groups, clear_fn, target_bvh, ring_list):
    """Continuous thick all-quad inner back-hair cape closing all vertical tentacle trenches."""
    hc = Vector(lm['head_center'])
    rx, ry, rz = [float(v) for v in lm.get('head_radii', [0.10, 0.11, 0.12])]
    vol, curl, style = float(params['volume']), float(params['curl']), params['back_style']
    clearance_m = float(params['clearance_mm']) * 0.001
    pad = clearance_m + 0.011 * vol
    n_u, n_v = 18, 15
    z_start = hc.z + rz * 0.72

    cols = []
    for iu in range(n_u):
        f_arc = iu / float(n_u - 1)
        # Strictly behind the ears/shoulders so the inner cape never peeks past the front armpits!
        th = _lerp(1.42, 2.0 * math.pi - 1.42, f_arc)
        if th > math.pi:
            th -= 2.0 * math.pi
        center_w = 1.0 - min(1.0, abs(abs(th) - math.pi) / 1.72)
        scallop = 0.93 + 0.07 * math.sin(f_arc * 5.0 * math.pi)
        crescent = (0.78 + 0.22 * (center_w ** 1.35)) * scallop
        s_len = drop * 0.88 * crescent
        z_end = z_start - s_len
        spine = []
        for iv in range(n_v):
            t = iv / float(n_v - 1)
            z_i = _lerp(z_start, z_end, t)
            flare = 0.008 * vol + 0.018 * (t ** 1.2)
            if style == 'SHORT_BOB':
                flare -= 0.024 * (t ** 1.9)
            elif style == 'WOLF_CUT':
                flare += 0.020 * math.sin(t * math.pi)
            p = smooth_drape_point(hc, rx, ry, rz, th, z_i, pad + 0.004 * vol * math.sin(math.pi * t),
                                   flare, forward_shift=0.016 * _smoothstep(0.32, 1.0, t))
            p.x += curl * 0.008 * math.sin(t * 1.4 * math.pi) * math.cos(th) * _smoothstep(0.3, 1.0, t)
            spine.append(p)
        spine = clear_fn(spine, target_bvh, hc, clearance_m + 0.009, pin_root=True)
        cols.append((th, spine))

    # Build front & back surfaces of the cape as a closed all-quad shell!
    front_grid, back_grid = [], []
    for iv in range(n_v):
        t = iv / float(n_v - 1)
        th_i = _lerp(0.011, 0.0035, t ** 1.2) * vol
        f_row, b_row = [], []
        for iu, (th, spine) in enumerate(cols):
            p = spine[iv]
            out_dir = Vector((math.sin(th), -math.cos(th), 0.0)).normalized()
            # Gently bevel side edges so cape tucks cleanly behind side locks
            edge_s = math.sin(math.pi * (iu / float(n_u - 1))) ** 0.45
            vf = bm.verts.new(p + out_dir * (th_i * (0.25 + 0.75 * edge_s)))
            vb = bm.verts.new(p - out_dir * (th_i * 0.25))
            bone_groups['back'].append((vf, t))
            bone_groups['back'].append((vb, t))
            f_row.append(vf)
            b_row.append(vb)
        front_grid.append(f_row)
        back_grid.append(b_row)
        ring_list.append(f_row + list(reversed(b_row)))

    for iv in range(n_v - 1):
        v0, v1 = 0.08 + 0.90 * (iv / float(n_v - 1)), 0.08 + 0.90 * ((iv + 1) / float(n_v - 1))
        for iu in range(n_u - 1):
            u0, u1 = iu / float(n_u - 1), (iu + 1) / float(n_u - 1)
            f_out = bm.faces.new((front_grid[iv][iu], front_grid[iv][iu + 1], front_grid[iv + 1][iu + 1], front_grid[iv + 1][iu]))
            f_in = bm.faces.new((back_grid[iv][iu + 1], back_grid[iv][iu], back_grid[iv + 1][iu], back_grid[iv + 1][iu + 1]))
            for face in (f_out, f_in):
                face.material_index = 0
                for lp, uv in zip(face.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                    lp[uv_layer].uv = uv
        # Left & right side edge closures
        for q in ((back_grid[iv][0], front_grid[iv][0], front_grid[iv + 1][0], back_grid[iv + 1][0]),
                  (front_grid[iv][-1], back_grid[iv][-1], back_grid[iv + 1][-1], front_grid[iv + 1][-1])):
            f_s = bm.faces.new(q)
            f_s.material_index = 0
            for lp in f_s.loops:
                lp[uv_layer].uv = (0.5, v0)
    for iu in range(n_u - 1):
        for q, v_uv in (((front_grid[0][iu], back_grid[0][iu], back_grid[0][iu + 1], front_grid[0][iu + 1]), 0.06),
                        ((front_grid[-1][iu], front_grid[-1][iu + 1], back_grid[-1][iu + 1], back_grid[-1][iu]), 0.99)):
            f_c = bm.faces.new(q)
            f_c.material_index = 0
            for lp in f_c.loops:
                lp[uv_layer].uv = (iu / float(n_u - 1), v_uv)


def _add_gathered_scalp_sweep(bm, lm, params, anchors, uv_layer, add_strand_fn, clear_fn, target_bvh, ring_list):
    """Sweep back & nape hair smoothly UPWARD along the skull right INTO the ponytail/twintail ties."""
    hc = Vector(lm['head_center'])
    rx, ry, rz = [float(v) for v in lm.get('head_radii', [0.10, 0.11, 0.12])]
    vol = float(params['volume'])
    clearance_m = float(params['clearance_mm']) * 0.001
    pad = clearance_m + 0.0115 * vol

    n_sweep = 16
    for i in range(n_sweep):
        f_arc = (i + 0.5) / n_sweep
        th = _lerp(1.12, 2.0 * math.pi - 1.12, f_arc)
        if th > math.pi:
            th -= 2.0 * math.pi
        # Pick nearest gather anchor (left vs right for TWINTAILS, single back for HIGH_PONYTAIL)
        p_nape = head_shell_point(hc, rx, ry, rz, th, -0.42, pad)
        anchor = min((a[0] for a in anchors), key=lambda a: (a - p_nape).length)
        spine = []
        for s_i in range(9):
            t = s_i / 8.0
            p = p_nape.lerp(anchor, t)
            # Hug skull ellipsoid cleanly outside the scalp cap on the way up into the hair tie!
            if t < 0.90:
                rel = Vector(((p.x - hc.x) / max(rx + pad, 1e-4),
                              (p.y - hc.y) / max(ry + pad, 1e-4),
                              (p.z - hc.z) / max(rz + pad, 1e-4)))
                if rel.length > 1e-4:
                    rel.normalize()
                    p_shell = Vector((hc.x + rel.x * (rx + pad), hc.y + rel.y * (ry + pad), hc.z + rel.z * (rz + pad)))
                    p = p.lerp(p_shell, 0.95 * (1.0 - t * 0.45))
            spine.append(p)
        spine = clear_fn(spine, target_bvh, hc, clearance_m + 0.006, pin_root=False)
        add_strand_fn(
            bm, spine, rx * 0.42 * vol, ry * 0.090 * vol, uv_layer, 0, 0.02, 0.50,
            root_taper=0.28, tip_taper=0.35, ref_center=hc, ring_list=ring_list,
        )


def build_back_hair(bm, lm, params, rng, uv_layer, bone_groups, add_strand_fn, add_tie_fn, clear_fn, target_bvh, ring_list):
    """Layer 4: cohesive 2-tier back hair OR cleanly gathered ponytail/twintails + anchored ahoge."""
    hc = Vector(lm['head_center'])
    rx, ry, rz = [float(v) for v in lm.get('head_radii', [0.10, 0.11, 0.12])]
    head_h = float(lm['head_height'])
    style, length, vol, curl = params['back_style'], float(params['length']), float(params['volume']), float(params['curl'])
    n_strands = int(params['strand_count'])
    clearance_m = float(params['clearance_mm']) * 0.001
    pad = clearance_m + 0.015 * vol

    drop = head_h * {
        'SHORT_BOB': 1.04, 'MEDIUM_LAYERED': 1.54, 'LONG_STRAIGHT': 2.48,
        'HIGH_PONYTAIL': 2.20, 'TWINTAILS': 2.35, 'SPIKY_SHONEN': 0.94,
        'HIME_CUT': 2.38, 'WOLF_CUT': 1.72, 'HALF_UP': 2.10,
    }[style] * length

    anchors = []
    if style == 'HIGH_PONYTAIL':
        anchors = [(Vector((hc.x, hc.y + ry * 1.06 + pad, hc.z + rz * 0.44)), Vector((0.0, 0.78, 0.62)), 'back', max(9, n_strands // 2))]
    elif style == 'HALF_UP':
        anchors = [(Vector((hc.x, hc.y + ry * 1.08 + pad, hc.z + rz * 0.28)), Vector((0.0, 0.85, 0.45)), 'back', max(7, n_strands // 3))]
    elif style == 'TWINTAILS':
        n_each = max(8, n_strands // 3)
        anchors = [
            (Vector((hc.x + rx * 0.92 + pad, hc.y + ry * 0.40, hc.z + rz * 0.34)), Vector((0.72, 0.42, 0.55)), 'side_l', n_each),
            (Vector((hc.x - rx * 0.92 - pad, hc.y + ry * 0.40, hc.z + rz * 0.34)), Vector((-0.72, 0.42, 0.55)), 'side_r', n_each),
        ]

    is_gathered = style in ('HIGH_PONYTAIL', 'TWINTAILS')
    if is_gathered:
        # Sweep all back/nape scalp hair cleanly UP into the hair tie(s) — zero dangling bob beneath ponytail!
        _add_gathered_scalp_sweep(bm, lm, params, anchors, uv_layer, add_strand_fn, clear_fn, target_bvh, ring_list)
    else:
        # Tier A: smooth continuous inner hair cape (eliminates tentacle trenches!)
        if style != 'SPIKY_SHONEN':
            _add_back_hair_cape(bm, lm, params, drop, uv_layer, bone_groups, clear_fn, target_bvh, ring_list)
        # Tier B: varied-width depth-staggered sculpted outer hero locks rooted at the crown whorl!
        n_back = max(12, min(18, n_strands))
        for i in range(n_back):
            f_arc = (i + 0.5) / n_back
            th = _lerp(1.20, 2.0 * math.pi - 1.20, f_arc)
            if th > math.pi:
                th -= 2.0 * math.pi
            layer = i % 2
            center_w = 1.0 - min(1.0, abs(abs(th) - math.pi) / 1.95)
            crescent = 0.85 + 0.17 * (center_w ** 1.35)
            layer_len = (0.86 + 0.10 * rng.random()) if (layer == 1 and style in ('MEDIUM_LAYERED', 'WOLF_CUT')) else 1.0
            s_len = drop * crescent * layer_len * rng.uniform(0.96, 1.04)
            z_start = hc.z + rz * 0.72
            z_end = z_start - s_len
            tier_pad = pad + (0.008 + 0.005 * layer) * vol
            drape_pts = []
            for s_i in range(13):
                t = s_i / 12.0
                z_i = _lerp(z_start, z_end, t)
                flare = (0.015 + 0.008 * layer) * vol + 0.024 * (t ** 1.25)
                if style == 'SHORT_BOB':
                    flare -= 0.028 * (t ** 1.95)
                elif style == 'SPIKY_SHONEN':
                    flare += 0.036 * (t ** 1.35) * (1.2 if layer else 0.7)
                elif style == 'WOLF_CUT':
                    flare += 0.024 * math.sin(t * math.pi)
                p = smooth_drape_point(hc, rx, ry, rz, th, z_i, tier_pad + 0.005 * vol * math.sin(math.pi * t),
                                       flare, forward_shift=0.024 * _smoothstep(0.32, 1.0, t))
                curl_wave = curl * 0.012 * math.sin(t * 1.5 * math.pi + i * 0.35) * _smoothstep(0.25, 1.0, t)
                p.x += curl_wave * math.cos(th)
                p.y += abs(curl_wave) * 0.35
                drape_pts.append(p)
            root = crown_origin(hc, rx, ry, rz, clearance_m + 0.005 * vol + 0.002 * layer, params['bangs'], th)
            spine = _crown_to_target_spine(root, hc, rx, ry, rz, tier_pad, drape_pts, n_crown=3)
            th_s = ry * (0.15 if layer == 0 else 0.13) * vol
            spine = clear_fn(spine, target_bvh, hc, clearance_m + th_s * 0.55, pin_root=True)
            w_str = rx * (0.64 if layer == 0 else 0.44) * vol
            add_strand_fn(
                bm, spine, w_str, th_s, uv_layer, 0, 0.02, 1.0,
                root_taper=0.20, tip_taper=0.04 if style != 'HIME_CUT' else 0.08,
                bone_vset=bone_groups['back'], ref_center=hc, ring_list=ring_list,
            )

    # Cohesive voluminous ponytail / twintail plumes wrapped snugly by sculpted hair ties!
    for anchor, init_dir, bkey, cnt in anchors:
        add_tie_fn(bm, anchor, init_dir, rx * 0.21 * vol, rx * 0.068, uv_layer, mat_idx=1)
        d0 = init_dir.normalized()
        # Inner solid volume core plume (3 plump nested S-curved ribbons -> zero broom-bristle needles!)
        for core_i in range(3):
            c_ang = 2.0 * math.pi * core_i / 3.0
            c_len = drop * 0.94
            spine = []
            for s_i in range(15):
                t = s_i / 14.0
                out_step = d0 * (c_len * 0.24 * math.sin(min(0.5 * math.pi, t * 1.85)))
                grav = Vector((0.0, 0.05 * c_len * (t ** 1.15), -c_len * (t ** 1.32)))
                # Tight at tie (t=0), lush mid-belly (sin(pi*t)), coalescing toward lush tip!
                belly = rx * 0.16 * vol * math.sin(math.pi * (t ** 0.72))
                fan = Vector((math.cos(c_ang) * belly, math.sin(c_ang) * belly * 0.7, 0.0))
                spine.append(anchor + out_step + grav + fan)
            spine = clear_fn(spine, target_bvh, hc, clearance_m + 0.014, pin_root=True)
            add_strand_fn(
                bm, spine, rx * 0.56 * vol, ry * 0.24 * vol, uv_layer, 0, 0.04, 1.0,
                root_taper=0.42, tip_taper=0.05, bone_vset=bone_groups[bkey], ref_center=anchor, ring_list=ring_list,
            )
        # Sculptural layered outer wisps draping smoothly around the core plume
        for k in range(cnt):
            ang = 2.0 * math.pi * k / cnt
            s_len = drop * rng.uniform(0.88, 1.05)
            spread = rx * 0.26 * vol * (0.65 + 0.35 * (k % 2))
            spine = []
            for s_i in range(15):
                t = s_i / 14.0
                out_step = d0 * (s_len * 0.26 * math.sin(min(0.5 * math.pi, t * 1.80)))
                grav = Vector((0.0, 0.06 * s_len * (t ** 1.18), -s_len * (t ** 1.34)))
                # Bell-shaped plume envelope: sleek out of tie -> lush mid-volume -> curved together at tips!
                env_fan = math.sin(math.pi * min(0.92, t ** 0.70)) * 0.85 + 0.22 * t
                fan = Vector((math.cos(ang) * spread * env_fan, math.sin(ang) * spread * 0.72 * env_fan, 0.0))
                swirl = curl * 0.024 * (t ** 1.45) * Vector((math.cos(ang + t * 2.0), math.sin(ang + t * 2.0), 0.0))
                spine.append(anchor + out_step + grav + fan + swirl)
            spine = clear_fn(spine, target_bvh, hc, clearance_m + 0.010, pin_root=True)
            add_strand_fn(
                bm, spine, rx * 0.36 * vol, ry * 0.14 * vol, uv_layer, 0, 0.05, 1.0,
                root_taper=0.35, tip_taper=0.032, bone_vset=bone_groups[bkey], ref_center=anchor, ring_list=ring_list,
            )

    if params['ahoge']:
        # Anchor directly INTO the crown whorl surface (ZERO mid-air floating!).
        root = crown_origin(hc, rx, ry, rz, clearance_m + 0.002, params['bangs'], 0.0)
        ah_h = head_h * 0.26 * vol
        spine = [Vector((
            root.x + ah_h * 0.36 * (1.0 - math.cos(i / 10.0 * 0.92 * math.pi)),
            root.y - ah_h * 0.08 * math.sin(i / 10.0 * 0.92 * math.pi),
            root.z - 0.001 + ah_h * 0.68 * math.sin(min(0.76 * math.pi, i / 10.0 * 0.95 * math.pi)),
        )) for i in range(11)]
        add_strand_fn(
            bm, spine, rx * 0.16 * vol, ry * 0.085 * vol, uv_layer, 0, 0.0, 0.85,
            root_taper=0.55, tip_taper=0.035, bone_vset=bone_groups['bangs'], ref_center=hc, ring_list=ring_list,
        )
