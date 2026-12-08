# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""7 parametric BVH-sampled anime garment preset geometry builders.

Every preset samples the target body's actual cross-sections via part-filtered BVH ray-casts
(torso+legs BVH excluding arms for skirts/tops/dresses/pants/collars; arm-aligned tubes for
sleeves) so every garment drapes naturally across all 5 presets (including CHIBI) and sliders.
"""

import math

import bmesh
from mathutils import Vector

from .anime_char_common import _clamp, _lerp


def _sample_ring_radii(bvh, cx, cy, z_val, n_seg, max_r, fallback_rx, fallback_ry, z_filter=None):
    """Sample bilateral-symmetric radial distances around ``(cx, cy, z_val)`` by ray-casting inward."""
    raw = []
    for k in range(n_seg):
        th = 2.0 * math.pi * k / n_seg  # 0 = front (-Y), pi/2 = +X, pi = back (+Y)
        dir_out = Vector((math.sin(th), -math.cos(th), 0.0))
        origin = Vector((cx, cy, z_val)) + dir_out * max_r
        hit, _norm, _idx, _dist = bvh.ray_cast(origin, -dir_out, max_r * 1.15)
        if hit is not None and (z_filter is None or z_filter(hit)):
            r = _clamp((Vector((hit.x - cx, hit.y - cy, 0.0))).dot(dir_out), 0.015, max_r * 0.96)
        else:
            r = math.hypot(fallback_rx * math.sin(th), fallback_ry * math.cos(th))
        raw.append(r)

    sym = list(raw)
    if abs(cx) < 1e-4:
        for k in range(n_seg):
            km = (n_seg - k) % n_seg
            m = max(raw[k], raw[km])
            sym[k] = m
    return [0.22 * sym[(k - 1) % n_seg] + 0.56 * sym[k] + 0.22 * sym[(k + 1) % n_seg] for k in range(n_seg)]


def _loft_closed_rings(bm, rings, uv_layer, mat_fn, v_flip=False):
    """Connect a sequence of equal-length rings with clean quads and outward normals."""
    n_rings = len(rings)
    n_seg = len(rings[0])
    for i in range(n_rings - 1):
        r0, r1 = rings[i], rings[i + 1]
        v0 = (1.0 - i / (n_rings - 1)) if v_flip else (i / (n_rings - 1))
        v1 = (1.0 - (i + 1) / (n_rings - 1)) if v_flip else ((i + 1) / (n_rings - 1))
        mat_idx = mat_fn(i, n_rings - 1)
        for k in range(n_seg):
            kn = (k + 1) % n_seg
            f = bm.faces.new((r1[k], r1[kn], r0[kn], r0[k]))
            f.material_index = mat_idx
            for lp, uv in zip(f.loops, ((k / n_seg, v1), ((k + 1) / n_seg, v1), ((k + 1) / n_seg, v0), (k / n_seg, v0))):
                lp[uv_layer].uv = uv


def _add_sleeve_pair(bm, full_bvh, lm, clearance_m, length_frac, cuff_mat, uv_layer):
    """Build smooth tailored anime sleeves aligned cleanly along left & right upper-arm axes."""
    sh_l = Vector(lm.get('shoulder_l', [0.16, 0.01, 1.20]))
    el_l = Vector(lm.get('elbow_l', [0.28, 0.01, 1.00]))
    wr_l = Vector(lm.get('wrist_l', [0.38, 0.01, 0.80]))
    arm_r = float(lm.get('arm_radius', 0.036)) + clearance_m + 0.0045
    n_seg = 16
    segs = 8

    for side in (1, -1):
        p0 = Vector((side * abs(sh_l.x), sh_l.y, sh_l.z))
        p1 = Vector((side * abs(el_l.x), el_l.y, el_l.z))
        p2 = Vector((side * abs(wr_l.x), wr_l.y, wr_l.z))
        axis = p2 - p0
        total_l = max(axis.length, 0.08)
        ax = axis.normalized()
        fwd = Vector((0.0, -1.0, 0.0))
        up = ax.cross(fwd)
        if up.length < 1e-4:
            up = Vector((0.0, 0.0, 1.0))
        up.normalize()
        if up.z < 0:
            up = -up
        fwd = up.cross(ax).normalized()

        sl_len = total_l * _clamp(length_frac, 0.16, 0.90)
        start_offset = 0.015  # Begin cleanly at deltoid socket without intersecting ribcage
        rings = []
        for i in range(segs + 1):
            t = i / segs
            c = p0 + ax * (start_offset + sl_len * t)
            # Tailored fitted anime sleeve: gentle rounded shoulder puff tapering cleanly INWARD to cuff!
            if length_frac > 0.5:
                r_rad = arm_r * _lerp(1.04, 0.82, t)
            else:
                puff = 0.10 * math.sin(math.pi * (t ** 0.85))
                r_rad = arm_r * (_lerp(1.00, 0.84, t) + puff)
            ring = []
            for k in range(n_seg):
                a = 2.0 * math.pi * k / n_seg
                dir_v = fwd * math.cos(a) + up * math.sin(a)
                pt = c + dir_v * r_rad
                ring.append(bm.verts.new(pt))
            rings.append(ring)

        for i in range(segs):
            ra, rb = rings[i], rings[i + 1]
            m_idx = cuff_mat if i >= segs - 1 else 0
            for k in range(n_seg):
                kn = (k + 1) % n_seg
                q = (ra[k], ra[kn], rb[kn], rb[k]) if side == 1 else (ra[kn], ra[k], rb[k], rb[kn])
                f = bm.faces.new(q)
                f.material_index = m_idx
                for lp, uv in zip(f.loops, ((k / n_seg, i / segs), ((k + 1) / n_seg, i / segs),
                                            ((k + 1) / n_seg, (i + 1) / segs), (k / n_seg, (i + 1) / segs))):
                    lp[uv_layer].uv = uv


def _build_pleated_skirt(bm, torso_bvh, lm, params, uv_layer):
    """Fitted A-line anime pleated academy skirt with snug waistband & crisp contrast hem stripe."""
    clearance_m = float(params['clearance_mm']) * 0.001
    hem_len = float(params['hem_length'])
    pleats = int(params['pleat_count'])
    n_seg = max(36, pleats * 4)
    head_h = float(lm['head_height'])
    waist_z = float(lm['waist_z'])
    hip_z = float(lm['hip_center'][2])
    knee_z = float(lm['knee_z'])
    ankle_z = float(lm['ankle_z'])
    cy = float(lm['hip_center'][1])
    wrx, wry = [float(v) for v in lm.get('torso_radii', [0.09, 0.07])]
    hrx, hry = [float(v) for v in lm.get('hip_radii', [0.14, 0.10])]

    z_top = waist_z + 0.05 * head_h
    z_band = waist_z - 0.07 * head_h
    z_bot = max(ankle_z + 0.04, waist_z - max(waist_z - knee_z, 0.22 * head_h) * 0.62 * hem_len)
    n_rows = 14
    max_scan = max(hrx, 0.14) * 1.85
    # Sample ONLY torso+legs BVH (never hanging A-pose arms!)
    r_waist = _sample_ring_radii(torso_bvh, 0.0, cy, z_top, n_seg, max_scan, wrx, wry)
    r_hip = _sample_ring_radii(torso_bvh, 0.0, cy, hip_z, n_seg, max_scan, hrx, hry)

    rings = []
    for i in range(n_rows + 1):
        t = i / n_rows
        z_i = _lerp(z_top, z_bot, t)
        in_band = z_i >= z_band
        flare_t = 0.0 if in_band else _clamp((z_band - z_i) / max(z_band - z_bot, 1e-4), 0.0, 1.0)
        # Smooth hip interpolation from snug waist -> hip curve -> graceful A-line hem flare
        hip_t = _clamp((z_top - z_i) / max(z_top - hip_z, 1e-4), 0.0, 1.0)
        hip_s = hip_t * hip_t * (3.0 - 2.0 * hip_t)
        pleat_amp = (0.0085 + 0.0085 * flare_t) * (0.0 if in_band else (flare_t ** 0.75))
        ring = []
        for k in range(n_seg):
            th = 2.0 * math.pi * k / n_seg
            base_r = _lerp(r_waist[k], max(r_waist[k] * 1.06, r_hip[k]), hip_s) + clearance_m + 0.005
            # Classic anime A-line flare (~5-7 cm at hem, sleek and proportional!)
            a_flare = base_r + (0.046 * (0.65 + 0.35 * hem_len)) * (flare_t ** 1.15)
            # Crisp smooth knife-pleat fold (rounded ridge to stay Solidify-outline safe)
            pleat = math.sin(2.0 * math.pi * pleats * (k / n_seg)) * pleat_amp
            r = a_flare + pleat
            ring.append(bm.verts.new(Vector((r * math.sin(th), cy - r * math.cos(th), z_i))))
        rings.append(ring)

    _loft_closed_rings(bm, rings, uv_layer, lambda i, total: 1 if (i == 0 or i == total - 2) else 0)
    return z_bot, z_top


def _build_torso_garment(bm, torso_bvh, full_bvh, lm, params, uv_layer, style):
    """Build TUNIC_TOP, JACKET_COAT, or SLEEVELESS_DRESS conformed to torso cross-sections."""
    clearance_m = float(params['clearance_mm']) * 0.001
    hem_len = float(params['hem_length'])
    head_h = float(lm['head_height'])
    n_seg = 36
    cy = float(lm['hip_center'][1])
    z_top = float(lm['neck_base'][2]) - (0.02 if style == 'SLEEVELESS_DRESS' else 0.015) * head_h
    if style == 'SLEEVELESS_DRESS':
        z_top = _lerp(float(lm['bust_z']), float(lm['shoulder_l'][2]), 0.42)
        z_bot = max(float(lm['ankle_z']) + 0.04, float(lm['waist_z']) - max(float(lm['waist_z']) - float(lm['knee_z']), 0.22 * head_h) * 0.68 * hem_len)
    elif style == 'JACKET_COAT':
        z_bot = max(float(lm['knee_z']), float(lm['crotch_z']) - 0.30 * head_h * hem_len)
    else:  # TUNIC_TOP — sits cleanly right past waist_z to meet/overlap skirt waistband
        z_bot = max(float(lm['crotch_z']) + 0.06 * head_h, float(lm['waist_z']) - 0.14 * head_h * hem_len)

    waist_z = float(lm['waist_z'])
    hrx, hry = [float(v) for v in lm.get('hip_radii', [0.14, 0.10])]
    sh_w = abs(float(lm['shoulder_l'][0]))
    n_rows = 14
    rings = []
    for i in range(n_rows + 1):
        t = i / n_rows
        z_i = _lerp(z_top, z_bot, t)
        r_limit = sh_w * 0.94 if z_i > float(lm['bust_z']) - 0.08 * head_h else max(hrx, sh_w) * 1.10
        radii = _sample_ring_radii(torso_bvh, 0.0, cy, z_i, n_seg, r_limit * 1.45, r_limit * 0.72, hry)
        ease = clearance_m + (0.011 if style == 'JACKET_COAT' else 0.005)
        if style == 'SLEEVELESS_DRESS' and z_i < waist_z:
            below = (waist_z - z_i) / max(waist_z - z_bot, 1e-4)
            ease += 0.065 * (below ** 1.15)
        elif style == 'JACKET_COAT' and z_i < waist_z:
            below = (waist_z - z_i) / max(waist_z - z_bot, 1e-4)
            ease += 0.028 * below
        ring = []
        for k in range(n_seg):
            th = 2.0 * math.pi * k / n_seg
            r = radii[k] + ease
            # Gentle front V-scoop neckline on top rings
            z_adj = z_i - (0.022 * head_h * max(0.0, math.cos(th)) ** 2 if i == 0 and style != 'SLEEVELESS_DRESS' else 0.0)
            ring.append(bm.verts.new(Vector((r * math.sin(th), cy - r * math.cos(th), z_adj))))
        rings.append(ring)

    def _mat_fn(i, total):
        if style == 'SLEEVELESS_DRESS':
            z_mid = _lerp(z_top, z_bot, (i + 0.5) / total)
            return 1 if (abs(z_mid - waist_z) < 0.03 * head_h or i >= total - 1) else 0
        return 1 if (i == 0 or i >= total - 1) else 0

    _loft_closed_rings(bm, rings, uv_layer, _mat_fn)
    if style == 'TUNIC_TOP':
        _add_sleeve_pair(bm, full_bvh, lm, clearance_m, 0.30, 1, uv_layer)
    elif style == 'JACKET_COAT':
        _add_sleeve_pair(bm, full_bvh, lm, clearance_m + 0.003, 0.82, 1, uv_layer)
    return z_bot, z_top


def _build_fitted_pants(bm, torso_bvh, lm, params, uv_layer):
    """Build tailored waist-to-crotch pelvis band + left/right tapered leg tubes."""
    clearance_m = float(params['clearance_mm']) * 0.001
    hem_len = float(params['hem_length'])
    head_h = float(lm['head_height'])
    waist_z, crotch_z = float(lm['waist_z']), float(lm['crotch_z'])
    knee_z, ankle_z = float(lm['knee_z']), float(lm['ankle_z'])
    cy = float(lm['hip_center'][1])
    hrx, hry = [float(v) for v in lm.get('hip_radii', [0.14, 0.10])]

    z_top = waist_z + 0.05 * head_h
    n_seg = 32
    pelv_rings = []
    for i in range(6):
        z_i = _lerp(z_top, crotch_z, i / 5.0)
        radii = _sample_ring_radii(torso_bvh, 0.0, cy, z_i, n_seg, hrx * 1.85, hrx, hry)
        pelv_rings.append([bm.verts.new(Vector(((radii[k] + clearance_m + 0.005) * math.sin(2.0 * math.pi * k / n_seg),
                                                cy - (radii[k] + clearance_m + 0.005) * math.cos(2.0 * math.pi * k / n_seg), z_i)))
                           for k in range(n_seg)])
    _loft_closed_rings(bm, pelv_rings, uv_layer, lambda i, _tot: 1 if i == 0 else 0)

    z_bot = _lerp(knee_z, ankle_z + 0.015, _clamp(hem_len, 0.35, 1.0))
    n_leg = 18
    for side in (1, -1):
        rings = []
        for i in range(11):
            t = i / 10.0
            z_i = _lerp(crotch_z + 0.02 * head_h, z_bot, t)
            cx = side * hrx * _lerp(0.49, 0.55, t)
            radii = _sample_ring_radii(
                torso_bvh, cx, cy, z_i, n_leg, hrx * 0.95, hrx * 0.42, hry * 0.70,
                z_filter=lambda h, _s=side: h.x * _s > -0.004,
            )
            rings.append([bm.verts.new(Vector((cx + (radii[k] + clearance_m + 0.005) * math.sin(2.0 * math.pi * k / n_leg),
                                               cy - (radii[k] + clearance_m + 0.005) * math.cos(2.0 * math.pi * k / n_leg), z_i)))
                          for k in range(n_leg)])
        _loft_closed_rings(bm, rings, uv_layer, lambda i, tot: 1 if i >= tot - 1 else 0)
    return z_bot, z_top


def _build_collar_ribbon(bm, torso_bvh, lm, params, uv_layer):
    """Build draped anime sailor collar over collarbone + sculpted 3D chest bowknot & twin tails."""
    clearance_m = float(params['clearance_mm']) * 0.001
    head_h = float(lm['head_height'])
    z_neck = float(lm['neck_base'][2])
    z_sh = float(lm['shoulder_l'][2])
    sh_w = abs(float(lm['shoulder_l'][0]))
    cy = float(lm['neck_base'][1])
    n_seg = 28

    rings = []
    for i in range(6):
        t = i / 5.0
        z_i = _lerp(z_neck + 0.005 * head_h, z_sh - 0.16 * head_h, t)
        r_lim = _lerp(sh_w * 0.44, sh_w * 0.92, t)
        radii = _sample_ring_radii(torso_bvh, 0.0, cy, z_i, n_seg, r_lim * 1.4, r_lim * 0.80, r_lim * 0.62)
        rings.append([bm.verts.new(Vector(((radii[k] + clearance_m + 0.009) * math.sin(2.0 * math.pi * k / n_seg),
                                           cy - (radii[k] + clearance_m + 0.009) * math.cos(2.0 * math.pi * k / n_seg), z_i)))
                      for k in range(n_seg)])
    _loft_closed_rings(bm, rings, uv_layer, lambda i, tot: 1 if i >= tot - 1 else 0)

    z_bow = _lerp(z_neck, float(lm['bust_z']), 0.42)
    hit, norm, _idx, _d = torso_bvh.ray_cast(Vector((0.0, cy - 0.5, z_bow)), Vector((0.0, 1.0, 0.0)), 1.0)
    bow_c = (hit + norm * (clearance_m + 0.015)) if hit is not None else Vector((0.0, cy - 0.11, z_bow))
    bw, bh = head_h * 0.24, head_h * 0.105

    cube_res = bmesh.ops.create_cube(bm, size=bh * 0.55)
    cube_verts = set(cube_res['verts'])
    for v in cube_verts:
        v.co += bow_c
    for f in {f for v in cube_verts for f in v.link_faces}:
        f.material_index = 1
        for lp in f.loops:
            lp[uv_layer].uv = (0.5, 0.5)
    for side in (1, -1):
        wing_res = bmesh.ops.create_cube(bm, size=1.0)
        w_verts = set(wing_res['verts'])
        for v in w_verts:
            u_x = v.co.x + 0.5
            v.co = Vector((
                bow_c.x + side * (bh * 0.22 + u_x * bw * 0.58),
                bow_c.y + v.co.y * bh * 0.32 - 0.004,
                bow_c.z + v.co.z * bh * (0.42 + 0.50 * u_x),
            ))
        for f in {f for v in w_verts for f in v.link_faces}:
            f.material_index = 0
            for lp in f.loops:
                lp[uv_layer].uv = (0.5, 0.5)
        t_rows = []
        for j in range(5):
            tf = j / 4.0
            cx_t = bow_c.x + side * (0.010 + bw * 0.34 * tf)
            cz_t = bow_c.z - bh * 0.28 - bw * 0.92 * tf
            cy_t = bow_c.y - 0.006 * math.sin(math.pi * tf)
            hw = bh * _lerp(0.24, 0.38, tf)
            t_rows.append((bm.verts.new(Vector((cx_t - hw, cy_t, cz_t))), bm.verts.new(Vector((cx_t + hw, cy_t, cz_t)))))
        for j in range(4):
            f = bm.faces.new((t_rows[j][0], t_rows[j][1], t_rows[j + 1][1], t_rows[j + 1][0]))
            f.material_index = 0
            for lp in f.loops:
                lp[uv_layer].uv = (0.5, j / 4.0)
    bm.normal_update()
    return z_sh - 0.38 * head_h, z_neck + 0.02 * head_h


def _build_boots(bm, torso_bvh, lm, params, uv_layer):
    """Build sleek symmetric knee-high / calf-high anime boots hugging calves, ankles & feet."""
    clearance_m = float(params['clearance_mm']) * 0.001
    hem_len = float(params['hem_length'])
    knee_z, ankle_z = float(lm['knee_z']), float(lm['ankle_z'])
    cy = float(lm['hip_center'][1])
    hrx = float(lm.get('hip_radii', [0.14, 0.10])[0])
    leg_x = hrx * 0.54

    z_top = _lerp(ankle_z * 1.4, knee_z * 0.96, _clamp(hem_len * 0.78, 0.15, 1.12))
    n_seg = 20
    for side in (1, -1):
        cx = side * leg_x
        rings = []
        for i in range(13):
            t = i / 12.0
            z_i = _lerp(z_top, 0.002, t)
            in_foot = z_i < ankle_z * 0.95
            foot_t = _clamp(1.0 - z_i / max(ankle_z * 0.95, 1e-4), 0.0, 1.0) if in_foot else 0.0
            yc = cy - 0.026 * (foot_t ** 1.1)
            r_list = _sample_ring_radii(
                torso_bvh, cx, yc, z_i, n_seg,
                hrx * 1.10, hrx * 0.28, hrx * 0.42,
                z_filter=lambda h, _s=side: h.x * _s > 0.002,
            )
            pad = clearance_m + (0.0055 if i == 0 else 0.0038)
            ring = []
            for k in range(n_seg):
                th = 2.0 * math.pi * k / n_seg
                # Taper almond toe smoothly on lower boot vamp so boots look sleek & fitted
                toe_taper = (1.0 - 0.16 * foot_t * max(0.0, math.cos(th) - 0.25)) if in_foot else 1.0
                r_k = (r_list[k] + pad) * toe_taper
                ring.append(bm.verts.new(Vector((cx + r_k * math.sin(th), yc - r_k * math.cos(th), z_i))))
            rings.append(ring)
        _loft_closed_rings(bm, rings, uv_layer, lambda i, tot: 1 if (i == 0 or i >= tot - 1) else 0)
        sole = rings[-1]
        for k in range(n_seg // 4):
            a, b, c, d = sole[k], sole[k + 1], sole[n_seg - 1 - k], sole[(n_seg - k) % n_seg]
            if len({a, b, c, d}) == 4:
                f = bm.faces.new((d, c, b, a))
                f.material_index = 1
                for lp in f.loops:
                    lp[uv_layer].uv = (0.5, 0.02)
    return 0.0, z_top


def build_garment_preset_bmesh(bm, torso_bvh, full_bvh, lm, params, uv_layer):
    """Dispatch to the requested starter anime garment preset; return ``(z_min, z_max)`` coverage."""
    preset = params['garment_preset']
    if preset == 'PLEATED_SKIRT':
        return _build_pleated_skirt(bm, torso_bvh, lm, params, uv_layer)
    if preset in ('TUNIC_TOP', 'JACKET_COAT', 'SLEEVELESS_DRESS'):
        return _build_torso_garment(bm, torso_bvh, full_bvh, lm, params, uv_layer, preset)
    if preset == 'FITTED_PANTS':
        return _build_fitted_pants(bm, torso_bvh, lm, params, uv_layer)
    if preset == 'COLLAR_RIBBON':
        return _build_collar_ribbon(bm, torso_bvh, lm, params, uv_layer)
    if preset == 'BOOTS':
        return _build_boots(bm, torso_bvh, lm, params, uv_layer)
    raise ValueError(f'Unsupported garment_preset: {preset!r}')
