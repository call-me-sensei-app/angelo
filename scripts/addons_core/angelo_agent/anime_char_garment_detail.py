# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sculpted collar/bow, shoulder-strap, and toe-safe boot helpers for ``anime_char_garment_presets``."""

import math

import bmesh
from mathutils import Vector

from .anime_char_common import _clamp, _lerp


def add_dress_shoulder_straps(bm, torso_bvh, lm, clearance_m, z_top, uv_layer, mat_idx=1):
    """Add smooth sculpted left/right shoulder straps connecting front bodice to back bodice."""
    sh_l = Vector(lm['shoulder_l'])
    sh_w = abs(sh_l.x)
    z_sh = sh_l.z
    cy = float(lm['hip_center'][1])
    head_h = float(lm['head_height'])
    strap_w = max(0.012, head_h * 0.085)
    pad = clearance_m + 0.0085
    n_arc = 14

    for side in (1, -1):
        cx = side * sh_w * 0.54
        rows = []
        for i in range(n_arc + 1):
            t = i / n_arc
            # Arch smoothly from front bodice (ang=0) over shoulder top (ang=pi/2) to back bodice (ang=pi)
            ang = math.pi * t
            z_span = max(0.05, (z_sh + 0.05 * head_h) - z_top)
            z_i = z_top + z_span * math.sin(ang)
            y_dir = -math.cos(ang)  # -1 front, 0 top, +1 back
            # Raycast inward onto torso/shoulder surface to hug anatomy cleanly
            probe_dir = Vector((0.0, y_dir, math.sin(ang))).normalized()
            probe_orig = Vector((cx, cy, z_top)) + probe_dir * 0.35
            hit, norm, _idx, _d = torso_bvh.ray_cast(probe_orig, -probe_dir, 0.50)
            if hit is not None:
                c_pt = hit + (norm * 0.65 + probe_dir * 0.35).normalized() * pad
            else:
                c_pt = Vector((cx, cy + y_dir * 0.085, z_i)) + probe_dir * pad
            c_pt.x = cx + side * 0.008 * math.sin(ang)
            hw = 0.5 * strap_w * (1.0 - 0.16 * math.sin(ang))
            v_in = bm.verts.new(Vector((c_pt.x - side * hw, c_pt.y, c_pt.z)))
            v_out = bm.verts.new(Vector((c_pt.x + side * hw, c_pt.y, c_pt.z)))
            rows.append((v_in, v_out))
        for i in range(n_arc):
            a0, b0 = rows[i]
            a1, b1 = rows[i + 1]
            q = (a0, b0, b1, a1) if side == 1 else (b0, a0, a1, b1)
            f = bm.faces.new(q)
            f.material_index = mat_idx
            v0, v1 = i / n_arc, (i + 1) / n_arc
            for lp, uv in zip(f.loops, ((0.0, v0), (1.0, v0), (1.0, v1), (0.0, v1))):
                lp[uv_layer].uv = uv


def _add_sculpted_bow(bm, torso_bvh, bow_c, head_h, clearance_m, uv_layer):
    """Build a smooth all-quad 3D ribbon bow (pillow knot + curved teardrop loops + swallowtails)."""
    bw, bh = head_h * 0.25, head_h * 0.105

    # 1. Rounded pillowed center knot (smooth 5-ring oval wrap, zero raw cube edges!)
    n_u, n_v = 10, 6
    knot_rings = []
    for j in range(n_v + 1):
        vf = -1.0 + 2.0 * (j / n_v)  # left-to-right across knot width
        pinch = 0.72 + 0.28 * math.cos(0.5 * math.pi * vf)
        kx = bow_c.x + vf * bh * 0.28
        ring = []
        for k in range(n_u):
            a = 2.0 * math.pi * k / n_u
            ky = bow_c.y - math.cos(a) * bh * 0.22 * pinch
            kz = bow_c.z + math.sin(a) * bh * 0.34 * pinch
            ring.append(bm.verts.new(Vector((kx, ky, kz))))
        knot_rings.append(ring)
    for j in range(n_v):
        for k in range(n_u):
            kn = (k + 1) % n_u
            f = bm.faces.new((knot_rings[j][k], knot_rings[j + 1][k], knot_rings[j + 1][kn], knot_rings[j][kn]))
            f.material_index = 1
            for lp in f.loops:
                lp[uv_layer].uv = (0.5, 0.5)

    # 2. Curved pinched left & right ribbon bow loops (smooth 8-ring sculpted teardrop ribbons!)
    n_s, n_p = 8, 8
    for side in (1, -1):
        w_rings = []
        for j in range(n_s + 1):
            t = j / n_s  # 0 at knot -> 1 at outer loop tip
            flare = 0.26 + 0.74 * math.sin(math.pi * (t ** 0.72))
            arch_y = -0.008 * math.sin(math.pi * t) + 0.004 * (t ** 2)
            cx = bow_c.x + side * (bh * 0.18 + bw * 0.62 * (t ** 0.90))
            cz = bow_c.z + bh * 0.08 * math.sin(math.pi * t) - bh * 0.06 * (t ** 1.4)
            rx_t = max(0.0025, bh * 0.20 * (0.45 + 0.55 * flare))
            rz_t = max(0.0030, bh * 0.48 * flare)
            ring = []
            for k in range(n_p):
                a = 2.0 * math.pi * k / n_p
                # Subtle horizontal ribbon fold dimple along mid-loop
                dimple = 1.0 - 0.14 * (math.cos(2.0 * a) ** 2) * math.sin(math.pi * t)
                py = bow_c.y + arch_y - math.cos(a) * rx_t * dimple
                pz = cz + math.sin(a) * rz_t
                ring.append(bm.verts.new(Vector((cx, py, pz))))
            w_rings.append(ring)
        for j in range(n_s):
            for k in range(n_p):
                kn = (k + 1) % n_p
                q = ((w_rings[j][k], w_rings[j + 1][k], w_rings[j + 1][kn], w_rings[j][kn]) if side == 1
                     else (w_rings[j][kn], w_rings[j + 1][kn], w_rings[j + 1][k], w_rings[j][k]))
                f = bm.faces.new(q)
                f.material_index = 0
                for lp in f.loops:
                    lp[uv_layer].uv = (0.5, j / n_s)
        # Close outer wing tip cleanly with 2 quads
        tr = w_rings[-1]
        for q_idx in ((0, 1, 2, 7), (2, 3, 6, 7), (3, 4, 5, 6)):
            q = tuple(tr[idx] for idx in (q_idx if side == 1 else reversed(q_idx)))
            f = bm.faces.new(q)
            f.material_index = 0
            for lp in f.loops:
                lp[uv_layer].uv = (0.5, 1.0)

        # 3. Flowing curved twin ribbon tails conforming smoothly outside chest/bust
        t_rows = []
        for j in range(7):
            tf = j / 6.0
            cx_t = bow_c.x + side * (bh * 0.14 + bw * 0.36 * (tf ** 0.92))
            cz_t = bow_c.z - bh * 0.18 - bw * 0.92 * tf
            # Probe chest surface so tails drape outside tunic & bust with zero clipping
            hit, norm, _idx, _d = torso_bvh.ray_cast(Vector((cx_t, bow_c.y - 0.35, cz_t)), Vector((0.0, 1.0, 0.0)), 0.6)
            base_y = (hit.y - (clearance_m + 0.020)) if hit is not None else bow_c.y
            cy_t = min(bow_c.y - 0.004 * math.sin(math.pi * tf), base_y)
            hw = bh * _lerp(0.20, 0.34, tf)
            notch = -bh * 0.12 if j == 6 else 0.0
            v_l = bm.verts.new(Vector((cx_t - hw, cy_t, cz_t)))
            v_m = bm.verts.new(Vector((cx_t, cy_t - 0.0025, cz_t - notch)))
            v_r = bm.verts.new(Vector((cx_t + hw, cy_t, cz_t)))
            t_rows.append((v_l, v_m, v_r))
        for j in range(6):
            r0, r1 = t_rows[j], t_rows[j + 1]
            for seg in (0, 1):
                f = bm.faces.new((r0[seg], r0[seg + 1], r1[seg + 1], r1[seg]))
                f.material_index = 0
                for lp in f.loops:
                    lp[uv_layer].uv = (0.5, j / 6.0)


def build_collar_ribbon(bm, torso_bvh, lm, params, uv_layer, sample_ring_fn, loft_fn):
    """Build crisp outer anime sailor collar (zero tunic slicing!) + sculpted 3D ribbon bow."""
    clearance_m = float(params['clearance_mm']) * 0.001
    head_h = float(lm['head_height'])
    z_neck = float(lm['neck_base'][2])
    z_sh = float(lm['shoulder_l'][2])
    z_bust = float(lm['bust_z'])
    sh_w = abs(float(lm['shoulder_l'][0]))
    cy = float(lm['neck_base'][1])
    n_seg = 36

    # Outer offset clears TUNIC_TOP (+0.005m) cleanly by +11mm so collar never slices through shirt!
    collar_ease = clearance_m + 0.016
    rings = []
    n_rows = 7
    for i in range(n_rows + 1):
        t = i / n_rows
        # Authentic sailor collar silhouette: front V-lapel dipping to chest bow, sleek shoulder drape,
        # and square-draped back sailor flap extending gracefully down the upper back!
        z_front_end = _lerp(z_neck, z_bust, 0.44)
        z_side_end = z_sh - 0.06 * head_h
        z_back_end = z_sh - 0.24 * head_h
        z_sample = _lerp(z_neck + 0.006 * head_h, z_back_end, t)
        r_lim = _lerp(sh_w * 0.44, sh_w * 0.96, t)
        radii = sample_ring_fn(torso_bvh, 0.0, cy, z_sample, n_seg, r_lim * 1.45, r_lim * 0.80, r_lim * 0.65)
        ring = []
        for k in range(n_seg):
            th = 2.0 * math.pi * k / n_seg
            ct = math.cos(th)  # +1 front, -1 back
            if ct >= 0.0:
                z_end = _lerp(z_side_end, z_front_end, ct ** 1.35)
                # Slightly tighter V-opening near center front neckline
                extra_r = collar_ease + 0.004 * (t ** 0.8)
            else:
                z_end = _lerp(z_side_end, z_back_end, (-ct) ** 0.75)
                extra_r = collar_ease + 0.008 * (t ** 1.1)
            z_k = _lerp(z_neck + 0.006 * head_h - 0.018 * head_h * max(0.0, ct) ** 1.6, z_end, t)
            r_k = radii[k] + extra_r
            ring.append(bm.verts.new(Vector((r_k * math.sin(th), cy - r_k * math.cos(th), z_k))))
        rings.append(ring)
    loft_fn(bm, rings, uv_layer, lambda i, tot: 1 if i >= tot - 1 else 0)

    z_bow = _lerp(z_neck, z_bust, 0.42)
    hit, norm, _idx, _d = torso_bvh.ray_cast(Vector((0.0, cy - 0.5, z_bow)), Vector((0.0, 1.0, 0.0)), 1.0)
    bow_c = (hit + norm * (collar_ease + 0.008)) if hit is not None else Vector((0.0, cy - 0.12, z_bow))
    _add_sculpted_bow(bm, torso_bvh, bow_c, head_h, clearance_m, uv_layer)
    bm.normal_update()
    return z_sh - 0.36 * head_h, z_neck + 0.02 * head_h


def build_boots(bm, torso_bvh, lm, params, uv_layer, sample_ring_fn, loft_fn, body_verts=None):
    """Build sleek knee/calf-high anime boots with guaranteed full vamp & toe-box clearance."""
    clearance_m = float(params['clearance_mm']) * 0.001
    hem_len = float(params['hem_length'])
    knee_z, ankle_z = float(lm['knee_z']), float(lm['ankle_z'])
    cy = float(lm['hip_center'][1])
    hrx = float(lm.get('hip_radii', [0.14, 0.10])[0])
    leg_x_fb = hrx * 0.52

    z_top = _lerp(ankle_z * 1.4, knee_z * 0.96, _clamp(hem_len * 0.78, 0.15, 1.12))
    n_seg = 24
    n_rows = 14
    # Shaft ease sits cleanly OUTSIDE FITTED_PANTS (+0.005) to eliminate mid-calf z-fighting!
    shaft_pad = clearance_m + 0.0095
    toe_pad = clearance_m + 0.0145

    for side in (1, -1):
        side_foot = ([v for v in body_verts if v.z <= ankle_z * 1.15 and v.x * side > 0.002]
                     if body_verts else [])
        side_calf = ([v for v in body_verts if ankle_z * 0.9 <= v.z <= z_top and v.x * side > 0.002]
                     if body_verts else [])

        if side_foot:
            f_xmin, f_xmax = min(v.x for v in side_foot), max(v.x for v in side_foot)
            f_ymin, f_ymax = min(v.y for v in side_foot), max(v.y for v in side_foot)
            z_sole = max(0.0, min(v.z for v in side_foot))
            foot_cx = 0.5 * (f_xmin + f_xmax)
            foot_cy = 0.5 * (f_ymin + f_ymax)
            foot_rx = max(0.022, 0.5 * (f_xmax - f_xmin))
            foot_ry_front = max(0.035, foot_cy - f_ymin)
            foot_ry_back = max(0.024, f_ymax - foot_cy)
        else:
            z_sole = 0.0
            foot_cx = side * leg_x_fb
            foot_cy = cy - 0.030
            foot_rx = hrx * 0.24
            foot_ry_front = hrx * 0.56
            foot_ry_back = hrx * 0.34

        calf_cx = (0.5 * (min(v.x for v in side_calf) + max(v.x for v in side_calf))
                   if side_calf else foot_cx)
        calf_cy = (0.5 * (min(v.y for v in side_calf) + max(v.y for v in side_calf))
                   if side_calf else cy)

        # Build non-uniform Z stops concentrating extra resolution on instep, vamp & 4mm rubber sole!
        z_stops = [
            _lerp(z_top, ankle_z, i / 7.0) for i in range(7)
        ] + [
            ankle_z, ankle_z * 0.72, ankle_z * 0.46, ankle_z * 0.28,
            max(z_sole + 0.020, ankle_z * 0.16), z_sole + 0.006, z_sole - 0.004,
        ]
        rings = []
        for idx_z, z_i in enumerate(z_stops):
            in_foot = z_i < ankle_z * 0.98
            foot_t = _clamp(1.0 - (z_i - z_sole) / max(ankle_z * 0.98 - z_sole, 1e-4), 0.0, 1.0) if in_foot else 0.0
            ft_s = foot_t * foot_t * (3.0 - 2.0 * foot_t)
            cx_i = _lerp(calf_cx, foot_cx, ft_s)
            cy_i = _lerp(calf_cy, foot_cy, ft_s)
            z_probe = max(z_sole + 0.003, z_i)
            r_list = sample_ring_fn(
                torso_bvh, cx_i, cy_i, z_probe, n_seg,
                max(hrx * 1.35, foot_ry_front * 2.2), foot_rx, foot_ry_front,
                z_filter=lambda h, _s=side: h.x * _s > 0.002,
            )
            is_sole = idx_z >= len(z_stops) - 2
            pad = shaft_pad + (0.0025 if idx_z == 0 else (0.0020 if is_sole else 0.0))
            ring = []
            for k in range(n_seg):
                th = 2.0 * math.pi * k / n_seg
                st, ct = math.sin(th), math.cos(th)
                r_k = r_list[k] + pad
                if in_foot:
                    # Smooth anatomical boot vamp & heel envelope (no sharp diamond bump, zero poking toes!)
                    ry_env = foot_ry_front if ct >= 0.0 else foot_ry_back
                    toe_extra = (toe_pad if ct > 0.15 else shaft_pad * 0.85) + (0.002 if is_sole else 0.0)
                    denom = math.hypot(st / max(foot_rx + shaft_pad * 0.9, 1e-4),
                                       ct / max(ry_env + toe_extra, 1e-4))
                    # Gradual smooth ramp down from ankle shaft into full toe-box (eliminates mid-instep flare!)
                    env_scale = _lerp(0.76, 1.10, ft_s ** 0.70) if ct >= 0.0 else _lerp(0.74, 1.00, ft_s)
                    r_env = (1.0 / max(denom, 1e-4)) * env_scale
                    r_k = max(r_k, r_env)
                ring.append(bm.verts.new(Vector((cx_i + r_k * st, cy_i - r_k * ct, z_i))))
            rings.append(ring)

        loft_fn(bm, rings, uv_layer, lambda i, tot: 1 if (i == 0 or i >= tot - 2) else 0)
        sole = rings[-1]
        for k in range(n_seg // 4):
            a, b, c, d = sole[k], sole[k + 1], sole[n_seg - 1 - k], sole[(n_seg - k) % n_seg]
            if len({a, b, c, d}) == 4:
                f = bm.faces.new((d, c, b, a))
                f.material_index = 1
                for lp in f.loops:
                    lp[uv_layer].uv = (0.5, 0.02)
    return 0.0, z_top
